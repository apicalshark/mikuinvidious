# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import contextlib
import inspect
import math
import re
import time
import uuid
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import ParseResult, urljoin, urlparse, urlunparse

import httpcore
import httpx
import pydantic_core
from quart import Blueprint, Response, has_request_context, request

from miku import state as shared
from miku.api.live import ScreenResolution
from miku.core.csrf import csrf_protect
from miku.core.dns_cache import (
    ALLOWED_PROXY_DOMAINS,
    UNSET_PROXY,
    is_allowed_url_host,
    is_safe_public_url,
    pinned_dns_context,
    resolve_safe_url_ips,
)
from miku.core.fingerprints import apply_forwarded_client_headers
from miku.core.ip_slots import PerIpSlotLimiter
from miku.core.rate_limit import RATE_LIMITS, get_client_ip, ip_family_key, rate_limit, rate_limits
from miku.core.singleflight import BoundedNegativeCache, SingleflightGroup
from miku.core.url_signing import sign_live_hls_url, verify_live_hls_url, verify_signed_pic_subpath
from miku.dash.fetch import _durl_mem_delete, _durl_mem_get, _durl_mem_put
from miku.media.cdn import is_mcdn_url, is_rewritable_bilivideo_host, synthesize_bilivideo_mirrors
from miku.media.image_cache import image_cache
from miku.media.live_manager import (
    expand_live_url_candidates,
    has_gotcha_backups,
    live_manager,
    normalize_live_cdn_route,
    synthesize_gotcha_urls,
)
from miku.media.stream import (
    CdnConnection,
    CdnKeepAlivePool,
    CdnProtocolError,
    CdnTimeoutError,
    cdn_conn_is_live,
    finalize_stream_generator,
    is_supported_chunked_transfer,
    origin_pool_key,
    parse_transfer_encodings,
    quiet_close_conn,
    schedule_discarded_conn_close,
    url_request_path,
)
from miku.services.cache import run_with_breaker
from miku.state import (
    UPSTREAM_RESPONSE_BLACKLIST,
    Network,
    TicketManager,
    appconf,
    appredis,
    get_common_headers,
    image_limiter,
)

proxy_bp = Blueprint("proxy", __name__)

MAX_IMAGE_SIZE = 15 * 1024 * 1024  # 15 MB maximum proxy image size
PROXY_READ_TIMEOUT = 30.0

_HLS_SUB_ALLOWED_HEADERS = frozenset(
    {
        "content-length",
        "content-range",
        "accept-ranges",
        "cache-control",
    }
)
_PROXY_MAIN_ALLOWED_HEADERS = frozenset(
    {
        "content-length",
        "content-range",
        "accept-ranges",
        "cache-control",
    }
)


_HLS_POOL_MAX_PER_ORIGIN = 4
_HLS_POOL_MAX_TOTAL = 16
_HLS_POOL_IDLE_TTL = 25.0
_PROGRESSIVE_POOL_MAX_PER_ORIGIN = 4
_PROGRESSIVE_POOL_MAX_TOTAL = 16
_PROGRESSIVE_POOL_IDLE_TTL = 25.0


_url_request_path = url_request_path


def _hls_conn_reusable(conn, resp_headers) -> bool:
    """True when *conn* can safely host another HTTP/1.1 keep-alive request."""
    if resp_headers is None or not callable(getattr(conn, "next_request", None)):
        return False
    if not cdn_conn_is_live(conn):
        return False
    http_version = (getattr(resp_headers, "http_version", "") or "").upper()
    if http_version and http_version != "HTTP/1.1":
        return False
    hdrs = getattr(resp_headers, "headers", None) or {}
    conn_hdr = str(hdrs.get("connection", "")).lower()
    if any(tok.strip() == "close" for tok in conn_hdr.split(",")):
        return False
    status_code = getattr(resp_headers, "status_code", 0)
    if status_code in (204, 304):
        return True
    has_cl = _has_declared_content_length(hdrs)
    if "transfer-encoding" in hdrs:
        if has_cl:
            return False
        codings = parse_transfer_encodings(hdrs.get("transfer-encoding"))
        return is_supported_chunked_transfer(codings)
    return has_cl


hls_keepalive_pool = CdnKeepAlivePool(
    key_fn=origin_pool_key,
    max_per_key=_HLS_POOL_MAX_PER_ORIGIN,
    max_total=_HLS_POOL_MAX_TOTAL,
    ttl=_HLS_POOL_IDLE_TTL,
)
progressive_keepalive_pool = CdnKeepAlivePool(
    key_fn=origin_pool_key,
    max_per_key=_PROGRESSIVE_POOL_MAX_PER_ORIGIN,
    max_total=_PROGRESSIVE_POOL_MAX_TOTAL,
    ttl=_PROGRESSIVE_POOL_IDLE_TTL,
)


def _has_declared_content_length(headers: dict) -> bool:
    cl = headers.get("content-length")
    if cl is not None and str(cl).strip():
        try:
            return int(str(cl).strip()) >= 0
        except ValueError:
            return False
    return False


async def _build_hls_playlist_response(
    conn,
    target_url: str,
    *,
    resp_headers=None,
    proxy_url: str | None = None,
    reuse_pool: CdnKeepAlivePool | None = None,
) -> Response:
    completed = False
    try:
        playlist_text = await _read_hls_playlist(conn)
        completed = True
        rewritten = await _rewrite_hls_playlist(playlist_text, target_url, strict=True)
    except ValueError as exc:
        return Response(str(exc) or "Invalid upstream HLS playlist", status=502)
    finally:
        if completed and reuse_pool is not None and _hls_conn_reusable(conn, resp_headers):
            await reuse_pool.give(target_url, proxy_url, conn)
        else:
            schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
    return Response(
        rewritten,
        status=200,
        headers={
            "Content-Type": "application/vnd.apple.mpegurl",
            "Cache-Control": "no-store",
            "Access-Control-Allow-Origin": "*",
        },
    )


def _build_streaming_proxy_response(
    conn,
    resp_headers,
    slot,
    *,
    allowed_headers: frozenset[str],
    extra_headers: dict[str, str] | None = None,
    sanitize_content_type_url: str | None = None,
    log_url: str | None = None,
    reuse_pool: CdnKeepAlivePool | None = None,
    reuse_url: str | None = None,
    reuse_proxy_url: str | None = None,
) -> Response:
    gen_started = False

    async def generate():
        nonlocal gen_started
        gen_started = True
        completed = False
        try:
            async for chunk in conn.iter_chunks():
                yield chunk
            completed = True
        except asyncio.CancelledError, GeneratorExit:
            raise
        except (CdnProtocolError, CdnTimeoutError, TimeoutError, OSError) as e:
            if not _has_declared_content_length(resp_headers.headers):
                raise
            if log_url:
                print(f"[Proxy] Mid-body cut for {log_url[:80]}...: {e}")
            return
        finally:
            try:
                if (
                    completed
                    and reuse_pool is not None
                    and reuse_url is not None
                    and _hls_conn_reusable(conn, resp_headers)
                ):
                    await reuse_pool.give(reuse_url, reuse_proxy_url, conn)
                else:
                    schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
            finally:
                slot.release()

    gen = generate()
    finalize_stream_generator(gen, conn, slot, lambda: gen_started)

    proxy_resp = Response(gen, status=resp_headers.status_code)
    proxy_resp.headers["Access-Control-Allow-Origin"] = "*"
    proxy_resp.headers["X-Accel-Buffering"] = "no"
    if extra_headers:
        for k, v in extra_headers.items():
            proxy_resp.headers[k] = v

    raw_ct = None
    for k, v in resp_headers.headers.items():
        k_lower = k.lower()
        if k_lower in UPSTREAM_RESPONSE_BLACKLIST:
            continue
        if k_lower == "content-type":
            raw_ct = v
            continue
        if k_lower in allowed_headers:
            proxy_resp.headers[k] = v

    if sanitize_content_type_url is not None:
        proxy_resp.headers["Content-Type"] = _sanitize_media_content_type(
            raw_ct, sanitize_content_type_url, resp_headers.status_code
        )

    return proxy_resp


_REDIS_GET_ERROR = object()
_UNSET = object()


async def _safe_redis_get(key: str, *, default=None):
    return await run_with_breaker(appredis, lambda: appredis.get(key), default=default)


async def _safe_redis_ttl(key: str) -> float | None:
    ttl_fn = getattr(appredis, "ttl", None)
    if ttl_fn is None:
        return None
    if getattr(ttl_fn, "__self__", None) is appredis:
        if getattr(getattr(appredis, "get", None), "__self__", None) is not appredis:
            return None
        pool = getattr(appredis, "connection_pool", None)
        if pool is not None:
            avail = getattr(pool, "_available_connections", None)
            in_use = getattr(pool, "_in_use_connections", None)
            if avail is not None or in_use is not None:
                if not avail and not in_use:
                    return None
            elif getattr(pool, "_created_connections", 1) == 0:
                return None
    try:
        raw_ttl = await ttl_fn(key)
    except Exception:
        return None
    if isinstance(raw_ttl, (int, float)) and raw_ttl > 0:
        return float(raw_ttl)
    return None


async def _safe_redis_mget(keys, *, default=_REDIS_GET_ERROR):
    if not keys:
        return []
    values = await run_with_breaker(appredis, lambda: appredis.mget(keys), default=_REDIS_GET_ERROR)
    if values is _REDIS_GET_ERROR or not isinstance(values, (list, tuple)) or len(values) != len(keys):
        return default
    return list(values)


async def _safe_redis_delete(key: str) -> bool:
    async def _delete() -> bool:
        await appredis.delete(key)
        return True

    return bool(await run_with_breaker(appredis, _delete, default=False))


_FAILOVER_HANDSHAKE_TIMEOUT = 6.0
_FAILOVER_TOTAL_BUDGET_SEC = 18.0
_DEBUG_BODY_READ_TIMEOUT = 0.5
_PROXY_HOST_COOLDOWN_SEC = 45.0
_PROXY_HOST_HEALTH_MAX = 256
_proxy_host_health: dict[str, float] = {}


def _proxy_url_host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _note_proxy_host_bad(host: str, *, cooldown: float = _PROXY_HOST_COOLDOWN_SEC) -> None:
    h = (host or "").strip().lower()
    if not h or cooldown <= 0:
        return
    now = time.monotonic()
    _proxy_host_health[h] = now + cooldown
    if len(_proxy_host_health) > _PROXY_HOST_HEALTH_MAX:
        expired = [k for k, exp in _proxy_host_health.items() if exp <= now]
        for k in expired:
            _proxy_host_health.pop(k, None)
        while len(_proxy_host_health) > _PROXY_HOST_HEALTH_MAX:
            oldest = min(_proxy_host_health, key=_proxy_host_health.__getitem__)
            _proxy_host_health.pop(oldest, None)


def _note_proxy_host_ok(host: str) -> None:
    h = (host or "").strip().lower()
    if h:
        _proxy_host_health.pop(h, None)


def _is_proxy_host_cooled_down(host: str, *, now: float | None = None) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return False
    exp = _proxy_host_health.get(h)
    if exp is None:
        return False
    ts = time.monotonic() if now is None else now
    if exp <= ts:
        _proxy_host_health.pop(h, None)
        return False
    return True


def _order_proxy_candidates_by_health(urls: list[str]) -> list[str]:
    if len(urls) <= 1 or not _proxy_host_health:
        return list(urls)
    now = time.monotonic()
    healthy: list[str] = []
    cooled: list[str] = []
    for u in urls:
        if _is_proxy_host_cooled_down(_proxy_url_host(u), now=now):
            cooled.append(u)
        else:
            healthy.append(u)
    return healthy + cooled


async def _cdn_handshake(target_url: str, headers: dict, proxy_url: str | None, label: str):
    """Connect + send request + read headers; (conn, headers) or (None, None)."""
    c = CdnConnection(target_url, headers=headers, proxy_url=proxy_url, read_timeout=PROXY_READ_TIMEOUT)
    try:
        await c.connect()
        await c.send_request()
        rh = await c.read_response_headers()
        return c, rh
    except asyncio.CancelledError:
        await c.close()
        raise
    except Exception as e:
        print(f"[Proxy] {label} handshake failed: {e}")
        schedule_discarded_conn_close(asyncio.get_running_loop(), c)
        return None, None


async def _establish_cdn_connection(
    url: str,
    headers: dict,
    proxy_url: str | None,
    *,
    max_attempts: int = 3,
    retry_backoff: bool = True,
):
    """Handshake with retries: up to max_attempts with optional backoff. (conn, headers) or (None, None).

    A single WARP/SOCKS blip must not 502 the request.
    """
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        conn, resp_headers = await _cdn_handshake(url, headers, proxy_url, f"primary attempt {attempt + 1}/{attempts}")
        if conn is not None:
            return conn, resp_headers
        if retry_backoff and attempt < attempts - 1:
            await asyncio.sleep(0.5 * (attempt + 1))
    return None, None


_DEFAULT_ESTABLISH_CDN_CONNECTION = _establish_cdn_connection


async def _call_cdn_handshake_with_timeout(
    target_url: str,
    headers: dict[str, str],
    proxy_url: str | None,
    label: str,
    *,
    timeout: float = _FAILOVER_HANDSHAKE_TIMEOUT,
):
    if timeout <= 0:
        print(f"[Proxy] {label} handshake timed out after {timeout:.1f}s")
        return None, None
    try:
        async with asyncio.timeout(timeout):
            return await _cdn_handshake(target_url, headers, proxy_url, label)
    except TimeoutError:
        print(f"[Proxy] {label} handshake timed out after {timeout:.1f}s")
        return None, None


_PROGRESSIVE_MIRROR_HOSTS = (
    "cn-hk-eq-01-03.bilivideo.com",
    "cn-hk-eq-01-05.bilivideo.com",
    "cn-hk-eq-01-01.bilivideo.com",
    "upos-sz-mirrorcosov.bilivideo.com",
    "upos-sz-mirror08h.bilivideo.com",
    "upos-sz-mirrorali.bilivideo.com",
    "upos-sz-mirrorcos.bilivideo.com",
    "upos-sz-mirrorbos.bilivideo.com",
)

_PROGRESSIVE_FAILOVER_STATUSES = frozenset((301, 302, 303, 307, 308, 403, 404, 410, 412, 514))


def _is_progressive_failover_status(status_code: int) -> bool:
    return status_code in _PROGRESSIVE_FAILOVER_STATUSES or status_code >= 500


def _is_progressive_pool_retryable_status(status_code: int) -> bool:
    return _is_progressive_failover_status(status_code) or status_code in (400, 408)


async def _pooled_cdn_handshake(
    target_url: str,
    headers: dict[str, str],
    proxy_url: str | None,
    label: str,
    *,
    pool,
    accept_status,
    use_pool: bool = True,
    establish: bool = False,
    timeout: float | None = None,
    has_failover: bool = False,
):
    loop = asyncio.get_running_loop()
    deadline: float | None = None
    if timeout is not None:
        if timeout <= 0:
            print(f"[Proxy] {label} handshake timed out after {timeout:.1f}s")
            return None, None
        deadline = loop.time() + timeout
    if use_pool:
        pooled = await pool.take(target_url, proxy_url)
        if pooled is not None:
            try:
                if deadline is not None:
                    async with asyncio.timeout_at(deadline):
                        rh = await pooled.next_request(headers, path=_url_request_path(target_url))
                else:
                    rh = await pooled.next_request(headers, path=_url_request_path(target_url))
                if accept_status(rh.status_code):
                    return pooled, rh
                schedule_discarded_conn_close(loop, pooled)
            except asyncio.CancelledError:
                await quiet_close_conn(pooled)
                raise
            except TimeoutError:
                schedule_discarded_conn_close(loop, pooled)
                print(f"[Proxy] {label} handshake timed out after {timeout:.1f}s")
                return None, None
            except Exception:
                schedule_discarded_conn_close(loop, pooled)

    async def _dial_fresh():
        if establish:
            if has_failover and _establish_cdn_connection is _DEFAULT_ESTABLISH_CDN_CONNECTION:
                return await _establish_cdn_connection(
                    target_url, headers, proxy_url, max_attempts=1, retry_backoff=False
                )
            return await _establish_cdn_connection(target_url, headers, proxy_url)
        return await _cdn_handshake(target_url, headers, proxy_url, label)

    if deadline is not None:
        if loop.time() >= deadline:
            print(f"[Proxy] {label} handshake timed out after {timeout:.1f}s")
            return None, None
        try:
            async with asyncio.timeout_at(deadline):
                return await _dial_fresh()
        except TimeoutError:
            print(f"[Proxy] {label} handshake timed out after {timeout:.1f}s")
            return None, None
    return await _dial_fresh()


_DEFAULT_POOLED_CDN_HANDSHAKE = _pooled_cdn_handshake


async def _call_pooled_handshake_with_timeout(
    target_url: str,
    headers: dict[str, str],
    proxy_url: str | None,
    label: str,
    *,
    pool,
    accept_status,
    use_pool: bool,
    establish: bool,
    timeout: float,
    has_failover: bool = False,
):
    if _pooled_cdn_handshake is _DEFAULT_POOLED_CDN_HANDSHAKE:
        return await _pooled_cdn_handshake(
            target_url,
            headers,
            proxy_url,
            label,
            pool=pool,
            accept_status=accept_status,
            use_pool=use_pool,
            establish=establish,
            timeout=timeout,
            has_failover=has_failover,
        )
    try:
        async with asyncio.timeout(timeout):
            return await _pooled_cdn_handshake(
                target_url,
                headers,
                proxy_url,
                label,
                pool=pool,
                accept_status=accept_status,
                use_pool=use_pool,
                establish=establish,
            )
    except TimeoutError:
        return None, None


_FAILOVER_STRIP_HEADERS = frozenset({"if-range", "if-none-match", "if-modified-since"})


def _sanitize_failover_headers(headers: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in headers.items() if k.lower() not in _FAILOVER_STRIP_HEADERS}


def _is_midstream_range_request(req_headers: dict | None) -> bool:
    if not req_headers:
        return False
    range_val = ""
    for k, v in req_headers.items():
        if k.lower() == "range" and v:
            range_val = str(v).strip()
            break
    if not range_val:
        return False
    if not range_val.lower().startswith("bytes="):
        return True
    spec = range_val[6:].strip()
    if not spec or "," in spec or spec.startswith("-"):
        return True
    start_str = spec.split("-", 1)[0].strip()
    try:
        return int(start_str) != 0
    except ValueError:
        return True


def _is_acceptable_progressive_status(status_code: int, req_headers: dict | None) -> bool:
    if status_code == 206:
        return True
    if status_code == 200:
        return not _is_midstream_range_request(req_headers)
    if status_code == 304 and req_headers:
        return any(k.lower() in ("if-modified-since", "if-none-match") and v for k, v in req_headers.items())
    return False


def _synthesize_progressive_mirrors(url: str) -> list[str]:
    """Generate .bilivideo.{com,cn} mirrors for progressive VOD, never akamaized/mcdn."""
    return synthesize_bilivideo_mirrors(url, _PROGRESSIVE_MIRROR_HOSTS)


def _has_progressive_mirrors(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        return False
    if is_mcdn_url(url):
        return False
    host = (parsed.hostname or "").lower()
    if not is_rewritable_bilivideo_host(host):
        return False
    return any(
        (cdn := (raw_cdn or "").strip().lower()) and cdn != host and is_rewritable_bilivideo_host(cdn)
        for raw_cdn in _PROGRESSIVE_MIRROR_HOSTS
    )


async def _try_backup_url(vid, vidx, vqn, headers: dict, proxy_url: str | None, *, primary_url: str | None = None):
    """Try the cached backup CDN URL, then synthesized .bilivideo mirrors; (conn, headers, url) or (None, None, None)."""
    deadline = time.monotonic() + _FAILOVER_TOTAL_BUDGET_SEC
    bak_url = await _safe_redis_get(f"mikuinv_{vid}_{vidx}_{vqn}_bak")
    if isinstance(bak_url, bytes):
        bak_url = bak_url.decode()

    candidates: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    if bak_url:
        seen_urls.add(bak_url)
        candidates.append((bak_url, f"progressive backup qn={vqn}"))
    if primary_url:
        for mirror_url in _synthesize_progressive_mirrors(primary_url):
            if mirror_url not in seen_urls:
                seen_urls.add(mirror_url)
                candidates.append((mirror_url, f"progressive mirror qn={vqn}"))

    if not candidates:
        return None, None, None

    label_by_url = dict(candidates)
    ordered_urls = _order_proxy_candidates_by_health([u for u, _ in candidates])
    failover_headers = _sanitize_failover_headers(headers)
    loop = asyncio.get_running_loop()
    for cand_url in ordered_urls:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        ok, cand_host, cand_ips = await _resolve_safe_proxy_ips(cand_url, use_dns_cache=True)
        if not ok:
            continue
        attempt_timeout = min(_FAILOVER_HANDSHAKE_TIMEOUT, remaining)
        with pinned_dns_context(cand_host, cand_ips):
            conn, rh = await _call_pooled_handshake_with_timeout(
                cand_url,
                failover_headers,
                proxy_url,
                label_by_url[cand_url],
                pool=progressive_keepalive_pool,
                accept_status=lambda code: not _is_progressive_pool_retryable_status(code),
                use_pool=True,
                establish=False,
                timeout=attempt_timeout,
            )
        host_key = _proxy_url_host(cand_url)
        if conn is not None:
            if _is_acceptable_progressive_status(rh.status_code, failover_headers):
                _note_proxy_host_ok(host_key)
                return conn, rh, cand_url
            _note_proxy_host_bad(host_key)
            schedule_discarded_conn_close(loop, conn)
        else:
            _note_proxy_host_bad(host_key)
    return None, None, None


# Verified fast HTTP/2 BFS image CDN mirrors (~290-540ms p50 on 30-image bursts):
#   i0.hdslb.com   - Baidu (bdydns.com) / Wangsu (cdn20.com), HTTP/2
#   i1.hdslb.com   - Wangsu (cdn20.com), HTTP/2
#   i2.hdslb.com   - Wangsu (cdn20.com) / Baidu (bdydns.com), HTTP/2
#   s2.hdslb.com   - Alibaba (kunlunar.com), HTTP/2
#   i2.biliimg.com - Tencent Overseas (ovscdns.com) / Baidu (bdydns.com), HTTP/2
#
# Other working BFS mirrors (excluded from shard pool due to higher latency):
#   s1.hdslb.com        - Alibaba (kunlunar.com), HTTP/2 (~1.2-1.4s p50)
#   s3.hdslb.com        - Alibaba (kunlunar.com), HTTP/2 (IPv6-only)
#   i0.biliimg.com      - Tencent Overseas / Baidu, HTTP/2 (~2.2s p50, 4-5.5s max)
#   i1.biliimg.com      - Zenlayer, HTTP/1.1 only (~1.6-1.7s p50, 3.2-4.9s max)
#   i3.biliimg.com      - Zenlayer, HTTP/1.1 only
#   archive.biliimg.com - Baidu (bdydns.com), HTTP/2 (spikes to 5.5s on cold URLs)
#
# Broken / non-existent hosts (do not use):
#   i3.hdslb.com (kunlunpi.com, ReadTimeout), i4.hdslb.com (kunlunhuf.com, 403 HTML),
#   bstatic.hdslb.com (TLS handshake failure), i5-i9/s0/s4.hdslb.com (NXDOMAIN).
_BFS_IMAGE_CDNS = (
    "i0.hdslb.com",
    "i2.biliimg.com",
    "i1.hdslb.com",
    "s2.hdslb.com",
    "i2.hdslb.com",
)
_BARE_IMAGE_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "bmp": "image/bmp",
    "avif": "image/avif",
}
_ALLOWED_IMAGE_TYPES = frozenset(
    {
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/gif",
        "image/webp",
        "image/bmp",
        "image/avif",
    }
)
_ALLOWED_MEDIA_TYPES = frozenset(
    {
        "video/mp4",
        "video/mp2t",
        "video/x-flv",
        "video/webm",
        "audio/mp4",
        "audio/x-m4a",
        "audio/mpeg",
        "audio/aac",
        "audio/flac",
        "audio/x-flac",
        "audio/webm",
        "audio/ogg",
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "application/octet-stream",
    }
)


def _sanitize_media_content_type(raw_content_type: str | None, url: str, status_code: int) -> str:
    base_ct = (raw_content_type or "").split(";", 1)[0].strip().lower()
    if base_ct in ("", "application/octet-stream"):
        if status_code in (200, 206):
            path_lower = urlparse(url).path.lower()
            if path_lower.endswith((".m4s", ".mp4")):
                return "video/mp4"
            if path_lower.endswith(".m4a"):
                return "audio/mp4"
            if path_lower.endswith(".flac"):
                return "audio/flac"
            if path_lower.endswith(".ts"):
                return "video/mp2t"
            if path_lower.endswith(".flv"):
                return "video/x-flv"
        return "application/octet-stream"
    if base_ct in _ALLOWED_MEDIA_TYPES:
        return base_ct
    return "application/octet-stream"


_NEGATIVE_CACHE_TTL_SECONDS = 60.0
_NEGATIVE_CACHE_MAX_ENTRIES = 4096
_DEFINITIVE_MISSING_STATUSES = frozenset({404, 410})
_DEFINITIVE_CLIENT_STATUSES = frozenset({400, 413, 414, 451})
_WAVE_COALESCE_SECONDS = 0.04
_MAX_FALLBACK_WAVES = 2
_FALLBACK_MIRROR_ORDER = (
    "i2.biliimg.com",
    "i1.hdslb.com",
    "s2.hdslb.com",
    "i2.hdslb.com",
    "i0.hdslb.com",
)
_NON_BFS_MAX_RETRIES = 2
_NON_BFS_RETRY_BACKOFF_SECONDS = (0.15, 0.4)
_SAME_URL_RETRYABLE_STATUSES = frozenset({500, 502, 503, 504})
_SAME_URL_RETRYABLE_ERRORS = (
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.ReadTimeout,
    httpcore.RemoteProtocolError,
    httpcore.ReadError,
    httpcore.WriteError,
    httpcore.ReadTimeout,
)


@dataclass(frozen=True, slots=True)
class _ImageResult:
    status: int
    body: bytes
    content_type: str
    cache_control: str | None = None
    x_cache: str | None = None
    neg_expires_at: float | None = None

    def to_response(self, x_cache_override: str | None = None) -> Response:
        resp = Response(self.body, status=self.status, content_type=self.content_type)
        if self.neg_expires_at is not None:
            remaining = math.ceil(self.neg_expires_at - time.monotonic())
            ttl_cap = int(_NEGATIVE_CACHE_TTL_SECONDS)
            if remaining > 0:
                resp.headers["Cache-Control"] = f"public, max-age={min(ttl_cap, remaining)}"
            else:
                resp.headers["Cache-Control"] = "no-store"
        elif self.cache_control:
            resp.headers["Cache-Control"] = self.cache_control
        x_cache = x_cache_override if x_cache_override is not None else self.x_cache
        if x_cache:
            resp.headers["X-Cache"] = x_cache
        return resp


@dataclass(slots=True)
class _RetryItem:
    original_url: str
    parsed: ParseResult
    headers: dict
    client: object
    tried_hosts: set[str]
    future: asyncio.Future[_ImageResult]


@dataclass(slots=True)
class _WaveBucket:
    items: list[_RetryItem] = field(default_factory=list)
    timer: asyncio.TimerHandle | None = None
    active_batches: int = 0


def _select_client_transport(client, target_url: str):
    url_obj = httpx.URL(target_url)
    selector = getattr(client, "_transport_for_url", None)
    if callable(selector) and not inspect.iscoroutinefunction(selector):
        try:
            selected = selector(url_obj)
            if inspect.iscoroutine(selected):
                selected.close()
                return getattr(client, "_transport", None)
            if selected is not None:
                return selected
        except Exception:
            pass
    mounts = getattr(client, "_mounts", None)
    if isinstance(mounts, dict):
        for pattern, transport in mounts.items():
            if transport is None:
                continue
            matches = getattr(pattern, "matches", None)
            if pattern is None or not callable(matches) or matches(url_obj):
                return transport
    return getattr(client, "_transport", None)


def _has_ready_h2_connection(client, target_url: str) -> bool:
    """Return True if the pool already has a warm connection (or no pool exists to guard)."""
    pool = getattr(_select_client_transport(client, target_url), "_pool", None)
    if pool is None or not hasattr(pool, "_connections"):
        return True

    parsed = urlparse(target_url)
    host = (parsed.hostname or "").lower()
    if not host:
        return True
    scheme = parsed.scheme.lower() or "https"
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        return True
    origin = httpcore.Origin(scheme.encode("ascii"), host.encode("ascii"), port)

    for conn in list(getattr(pool, "_connections", ())):
        if not conn.can_handle_request(origin) or conn.is_closed():
            continue
        if hasattr(conn, "has_expired") and conn.has_expired():
            continue
        if hasattr(conn, "_connected") and not getattr(conn, "_connected", False):
            continue
        inner = getattr(conn, "_connection", None)
        if inner is None:
            continue
        # If the origin negotiated HTTP/1.1, don't serialize requests behind one socket.
        if not hasattr(inner, "_h2_state"):
            return True
        if conn.is_available():
            return True
    return False


def _select_wave_assignments(items: list[_RetryItem]) -> dict[str, list[_RetryItem]]:
    """Assign a unified mirror host for the wave batch, grouping outliers onto a shared fallback."""
    remaining = list(items)
    groups: dict[str, list[_RetryItem]] = {}
    while remaining:
        best_host = None
        best_score = -1
        for candidate in _FALLBACK_MIRROR_ORDER:
            score = sum(1 for item in remaining if candidate not in item.tried_hosts)
            if score > best_score:
                best_score = score
                best_host = candidate
        if best_host is None or best_score <= 0:
            for item in remaining:
                if not item.future.done():
                    item.future.set_result(_ImageResult(502, b"Upstream error", "text/plain; charset=utf-8"))
            break
        matched = [item for item in remaining if best_host not in item.tried_hosts]
        remaining = [item for item in remaining if best_host in item.tried_hosts]
        groups.setdefault(best_host, []).extend(matched)
    return groups


class _WaveRetryCoordinator:
    """Groups retryable image failures into synchronized mirror waves over shared H2 connections."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        origin_locks: weakref.WeakKeyDictionary[object, dict[str, asyncio.Lock]],
        window_seconds: float = _WAVE_COALESCE_SECONDS,
        max_waves: int = _MAX_FALLBACK_WAVES,
    ):
        self.loop = loop
        self._origin_locks = origin_locks
        self.window_seconds = window_seconds
        self.max_waves = max_waves
        self.active_primary = 0
        self._buckets: dict[int, _WaveBucket] = {}
        self._wave_tasks: set[asyncio.Task] = set()
        self._closed = False

    def _bucket(self, wave_idx: int) -> _WaveBucket:
        bucket = self._buckets.get(wave_idx)
        if bucket is None:
            bucket = _WaveBucket()
            self._buckets[wave_idx] = bucket
        return bucket

    def _prev_round_active(self, wave_idx: int) -> int:
        if wave_idx <= 1:
            return self.active_primary
        prev = self._buckets.get(wave_idx - 1)
        if prev is None:
            return 0
        return len(prev.items) + prev.active_batches

    def enter_primary(self) -> None:
        self.active_primary += 1

    def leave_primary(self) -> None:
        if self.active_primary > 0:
            self.active_primary -= 1
        if self.active_primary == 0:
            bucket = self._buckets.get(1)
            if bucket is not None and bucket.items:
                self._schedule_immediate_flush(1)

    def submit(self, wave_idx: int, item: _RetryItem) -> None:
        if self._closed:
            if not item.future.done():
                item.future.set_result(_ImageResult(502, b"Upstream error", "text/plain; charset=utf-8"))
            return
        if wave_idx > self.max_waves:
            if not item.future.done():
                item.future.set_result(_ImageResult(502, b"Upstream error", "text/plain; charset=utf-8"))
            return

        bucket = self._bucket(wave_idx)
        bucket.items.append(item)

        if self._prev_round_active(wave_idx) == 0:
            self._schedule_immediate_flush(wave_idx)
        elif bucket.timer is None:
            bucket.timer = self.loop.call_later(self.window_seconds, self._flush_wave, wave_idx)

    def _schedule_immediate_flush(self, wave_idx: int) -> None:
        bucket = self._buckets.get(wave_idx)
        if bucket is None or not bucket.items:
            return
        if bucket.timer is not None:
            bucket.timer.cancel()
            bucket.timer = None
        # Defer to next tick so synchronous gather siblings can finish entering primary/submitting.
        bucket.timer = self.loop.call_soon(self._flush_wave, wave_idx)

    def _flush_wave(self, wave_idx: int) -> None:
        bucket = self._buckets.get(wave_idx)
        if bucket is None:
            return
        bucket.timer = None
        if not bucket.items:
            return
        batch = [item for item in bucket.items if not item.future.done()]
        bucket.items.clear()
        if not batch:
            return
        task = self.loop.create_task(self._dispatch_wave(wave_idx, batch))
        self._wave_tasks.add(task)
        task.add_done_callback(self._wave_tasks.discard)

    async def _attempt_item(self, wave_idx: int, item: _RetryItem, target_host: str) -> None:
        if item.future.done():
            return
        candidate_url = urlunparse(item.parsed._replace(netloc=target_host))
        item.tried_hosts.add(target_host)
        has_more_mirrors = wave_idx < self.max_waves and any(
            cdn not in item.tried_hosts for cdn in _FALLBACK_MIRROR_ORDER
        )
        ok, cand_host, cand_ips = await _resolve_safe_proxy_ips(candidate_url, use_dns_cache=True)
        if not ok:
            result, should_retry = None, has_more_mirrors
        else:
            with pinned_dns_context(cand_host, cand_ips):
                result, should_retry = await _fetch_with_origin_guard(
                    item.client,
                    candidate_url,
                    item.original_url,
                    item.headers,
                    can_retry=has_more_mirrors,
                    origin_locks=self._origin_locks,
                )
        if not should_retry and result is not None:
            if not item.future.done():
                item.future.set_result(result)
            return
        if has_more_mirrors:
            self.submit(wave_idx + 1, item)
        elif not item.future.done():
            item.future.set_result(_ImageResult(502, b"Upstream error", "text/plain; charset=utf-8"))

    async def _dispatch_wave(self, wave_idx: int, batch: list[_RetryItem]) -> None:
        bucket = self._bucket(wave_idx)
        bucket.active_batches += 1
        try:
            groups = _select_wave_assignments(batch)
            attempts = [
                self._attempt_item(wave_idx, item, target_host)
                for target_host, group_items in groups.items()
                for item in group_items
            ]
            if attempts:
                await asyncio.gather(*attempts, return_exceptions=False)
        except asyncio.CancelledError:
            for item in batch:
                if not item.future.done():
                    item.future.cancel()
            raise
        except Exception as exc:
            for item in batch:
                if not item.future.done():
                    item.future.set_exception(exc)
        finally:
            bucket.active_batches -= 1
            if bucket.active_batches == 0 and not bucket.items:
                next_bucket = self._buckets.get(wave_idx + 1)
                if next_bucket is not None and next_bucket.items:
                    self._schedule_immediate_flush(wave_idx + 1)

    async def close(self) -> None:
        self._closed = True
        for bucket in self._buckets.values():
            if bucket.timer is not None:
                bucket.timer.cancel()
                bucket.timer = None
            for item in bucket.items:
                if not item.future.done():
                    item.future.cancel()
            bucket.items.clear()
        tasks = list(self._wave_tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._wave_tasks.clear()


@dataclass(slots=True)
class _LoopImageState:
    origin_locks: weakref.WeakKeyDictionary[object, dict[str, asyncio.Lock]]
    coordinator: _WaveRetryCoordinator


_negative_cache: BoundedNegativeCache[_ImageResult] = BoundedNegativeCache(
    max_entries=_NEGATIVE_CACHE_MAX_ENTRIES,
    ttl_seconds=_NEGATIVE_CACHE_TTL_SECONDS,
)
_pic_singleflight: SingleflightGroup[_ImageResult] = SingleflightGroup()
_loop_states: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopImageState] = weakref.WeakKeyDictionary()


def _get_loop_state() -> _LoopImageState:
    for lp in [k for k in list(_loop_states) if k.is_closed()]:
        _loop_states.pop(lp, None)
    loop = asyncio.get_running_loop()
    state = _loop_states.get(loop)
    if state is None:
        origin_locks: weakref.WeakKeyDictionary[object, dict[str, asyncio.Lock]] = weakref.WeakKeyDictionary()
        state = _LoopImageState(
            origin_locks=origin_locks,
            coordinator=_WaveRetryCoordinator(loop, origin_locks),
        )
        _loop_states[loop] = state
    return state


async def close_pic_proxy() -> None:
    """Cancel and drain any pending wave retry tasks on application shutdown."""
    running_loop = asyncio.get_running_loop()
    state = _loop_states.pop(running_loop, None)
    if state is not None:
        await state.coordinator.close()
    await _pic_singleflight.drain_current_loop()


async def is_safe_proxy_url(url: str) -> bool:
    """Validate that a URL is safe to proxy (not pointing to internal/private IPs)."""
    return await is_safe_public_url(
        url,
        ALLOWED_PROXY_DOMAINS,
        use_dns_cache=False,
        resolve_dns=not bool(Network.get_media_proxy()),
    )


_DEFAULT_IS_SAFE_PROXY_URL = is_safe_proxy_url


async def _resolve_safe_proxy_ips(
    url: str,
    *,
    proxy_url: object = UNSET_PROXY,
    use_dns_cache: bool = False,
) -> tuple[bool, str | None, tuple[str, ...] | None]:
    effective_proxy = Network.get_media_proxy() if proxy_url is UNSET_PROXY else proxy_url
    return await resolve_safe_url_ips(
        url,
        ALLOWED_PROXY_DOMAINS,
        active_checker=is_safe_proxy_url,
        default_checker=_DEFAULT_IS_SAFE_PROXY_URL,
        use_dns_cache=use_dns_cache,
        resolve_dns=not bool(effective_proxy),
    )


async def _fetch_with_origin_guard(
    client,
    target_url: str,
    original_url: str,
    headers: dict,
    *,
    can_retry: bool,
    origin_locks: weakref.WeakKeyDictionary[object, dict[str, asyncio.Lock]],
    same_url_retry: bool = False,
) -> tuple[_ImageResult | None, bool]:
    """Fetch an image while serializing only cold-origin H2 handshake setup."""
    parsed = urlparse(target_url)
    try:
        _ = parsed.port
    except ValueError:
        return _ImageResult(502, b"Upstream error", "text/plain; charset=utf-8"), False

    origin_key = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"

    handshake_lock: asyncio.Lock | None = None
    if not _has_ready_h2_connection(client, target_url):
        client_locks = origin_locks.get(client)
        if client_locks is None:
            client_locks = {}
            with contextlib.suppress(TypeError):
                origin_locks[client] = client_locks
        handshake_lock = client_locks.get(origin_key)
        if handshake_lock is None:
            handshake_lock = asyncio.Lock()
            client_locks[origin_key] = handshake_lock

    locked = False

    def release_handshake() -> None:
        nonlocal locked
        if locked and handshake_lock is not None:
            locked = False
            handshake_lock.release()

    if handshake_lock is not None:
        await handshake_lock.acquire()
        if _has_ready_h2_connection(client, target_url):
            handshake_lock.release()
        else:
            locked = True

    try:
        async with image_limiter:
            return await _fetch_image_once(
                client,
                target_url,
                original_url,
                headers,
                can_retry=can_retry,
                release_handshake=release_handshake if locked else None,
                same_url_retry=same_url_retry,
            )
    finally:
        release_handshake()


async def _fetch_image_once(
    client,
    target_url: str,
    original_url: str,
    headers: dict,
    *,
    can_retry: bool,
    release_handshake: Callable[[], None] | None = None,
    same_url_retry: bool = False,
) -> tuple[_ImageResult | None, bool]:
    """Fetch an image from one mirror. Returns (result_or_none, should_retry)."""
    resp = None
    current_url = target_url
    hop_host: str | None = None
    hop_ips: tuple[str, ...] | None = None
    redirect_count = 0
    MAX_REDIRECTS = 3
    try:
        while True:
            req = client.build_request("GET", current_url, headers=headers)
            # Headers are validated before reading body; release handshake_lock
            # immediately once the initial connection/TLS/H2 handshake finishes.
            try:
                with pinned_dns_context(hop_host, hop_ips):
                    resp = await client.send(req, stream=True, follow_redirects=False)
            finally:
                if release_handshake is not None:
                    release_handshake()
                    release_handshake = None

            if resp.is_redirect and "location" in resp.headers:
                if redirect_count >= MAX_REDIRECTS:
                    await resp.aclose()
                    return _ImageResult(403, b"Forbidden: Too many redirects", "text/plain; charset=utf-8"), False
                redirect_count += 1
                loc = resp.headers["location"]
                await resp.aclose()
                next_url = urljoin(current_url, loc)
                ok, next_host, next_ips = await _resolve_safe_proxy_ips(next_url, use_dns_cache=True)
                if not ok:
                    print(f"[Proxy] Forbidden redirect destination: {next_url}")
                    return _ImageResult(403, b"Forbidden: Invalid redirect target", "text/plain; charset=utf-8"), False
                current_url = next_url
                hop_host, hop_ips = next_host, next_ips
                continue
            break

        if resp.status_code in _DEFINITIVE_MISSING_STATUSES:
            status_code = resp.status_code
            await resp.aclose()
            neg_result = _ImageResult(
                status=status_code,
                body=b"Not Found" if status_code == 404 else b"Gone",
                content_type="text/plain; charset=utf-8",
                x_cache="MISS",
                neg_expires_at=time.monotonic() + _NEGATIVE_CACHE_TTL_SECONDS,
            )
            return _negative_cache.set(original_url, neg_result), False

        if resp.status_code in _DEFINITIVE_CLIENT_STATUSES:
            status_code = resp.status_code
            await resp.aclose()
            msg = b"Payload Too Large" if status_code == 413 else b"Bad Request"
            return _ImageResult(status_code, msg, "text/plain; charset=utf-8"), False

        if resp.status_code != 200:
            status_code = resp.status_code
            await resp.aclose()
            if can_retry and (not same_url_retry or status_code in _SAME_URL_RETRYABLE_STATUSES):
                retry_target = "same URL" if same_url_retry else "alternate mirror"
                print(f"[Proxy] Image upstream returned {status_code} from {current_url}, retrying {retry_target}")
                return None, True
            final_status = 502 if status_code >= 500 else status_code
            return _ImageResult(final_status, b"Upstream error", "text/plain; charset=utf-8"), False

        content_type = resp.headers.get("content-type", "").lower().split(";")[0].strip()
        # Bilibili's image CDN sometimes returns a bare extension
        # ("jpg") instead of a MIME type. Normalize those so covers
        # load; anything else non-image is still rejected below.
        content_type = _BARE_IMAGE_TYPES.get(content_type, content_type)
        if content_type not in _ALLOWED_IMAGE_TYPES:
            await resp.aclose()
            if can_retry and not same_url_retry:
                print(f"[Proxy] Invalid Content-Type ({content_type}) from {current_url}, retrying alternate mirror")
                return None, True
            print(f"[Proxy] Invalid Content-Type for image: {content_type}")
            return _ImageResult(403, b"Forbidden: Invalid content type", "text/plain; charset=utf-8"), False

        # Reject oversized payloads early if declared
        cl_header = resp.headers.get("content-length")
        if cl_header and cl_header.isdigit() and int(cl_header) > MAX_IMAGE_SIZE:
            await resp.aclose()
            return _ImageResult(413, b"Payload Too Large", "text/plain; charset=utf-8"), False

        # Read the image content into memory and immediately close the upstream
        # connection, returning it to the HTTPX connection pool while still inside
        # the image_limiter semaphore. Streaming the response to slow client
        # browsers held pool connections open indefinitely, causing PoolTimeout (502)
        # when concurrent client requests exceeded max_connections.
        chunks = []
        total_size = 0
        try:
            async for chunk in resp.aiter_bytes(65536):
                total_size += len(chunk)
                if total_size > MAX_IMAGE_SIZE:
                    return _ImageResult(413, b"Payload Too Large", "text/plain; charset=utf-8"), False
                chunks.append(chunk)
        finally:
            await resp.aclose()

        content = b"".join(chunks)
        if not content:
            raise httpx.RemoteProtocolError("Upstream returned empty image body")

        # Store to disk cache under the original request URL key
        image_cache.schedule_set(original_url, content, content_type)

        return (
            _ImageResult(
                status=200,
                body=content,
                content_type=content_type,
                cache_control="public, max-age=86400",
                x_cache="MISS",
            ),
            False,
        )
    except Exception as e:
        if release_handshake is not None:
            release_handshake()
            release_handshake = None
        if resp is not None:
            with contextlib.suppress(Exception):
                await resp.aclose()
        err = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
        if can_retry and (not same_url_retry or isinstance(e, _SAME_URL_RETRYABLE_ERRORS)):
            retry_target = "same URL" if same_url_retry else "alternate mirror"
            print(f"[Proxy] Image fetch error from {current_url} ({err}), retrying {retry_target}")
            return None, True
        print(f"[Proxy] Error in render_proxy_pic for {original_url}: {err}")
        return _ImageResult(502, b"Upstream error", "text/plain; charset=utf-8"), False


async def _run_singleflight_fetch(url: str, state: _LoopImageState) -> _ImageResult:
    ok, pinned_host, pinned_ips = await _resolve_safe_proxy_ips(url, use_dns_cache=True)
    if not ok:
        return _ImageResult(403, b"Forbidden", "text/plain; charset=utf-8")

    headers = get_common_headers(appconf["bili"]).copy()
    client = await Network.get_image_client()
    parsed = urlparse(url)
    primary_host = parsed.netloc.lower()
    bfs_eligible = primary_host in _BFS_IMAGE_CDNS and parsed.path.startswith("/bfs/")

    if not bfs_eligible:
        max_attempts = 1 + _NON_BFS_MAX_RETRIES
        for attempt in range(max_attempts):
            has_more = attempt < max_attempts - 1
            with pinned_dns_context(pinned_host, pinned_ips):
                result, should_retry = await _fetch_with_origin_guard(
                    client,
                    url,
                    url,
                    headers,
                    can_retry=has_more,
                    origin_locks=state.origin_locks,
                    same_url_retry=True,
                )
            if not should_retry and result is not None:
                return result
            if not has_more:
                break
            backoff = _NON_BFS_RETRY_BACKOFF_SECONDS[min(attempt, len(_NON_BFS_RETRY_BACKOFF_SECONDS) - 1)]
            if backoff > 0:
                await asyncio.sleep(backoff)
        return _ImageResult(502, b"Upstream error", "text/plain; charset=utf-8")

    coordinator = state.coordinator
    coordinator.enter_primary()
    try:
        with pinned_dns_context(pinned_host, pinned_ips):
            result, should_retry = await _fetch_with_origin_guard(
                client,
                url,
                url,
                headers,
                can_retry=True,
                origin_locks=state.origin_locks,
            )
    finally:
        coordinator.leave_primary()

    if not should_retry and result is not None:
        return result

    retry_future = coordinator.loop.create_future()
    item = _RetryItem(
        original_url=url,
        parsed=parsed,
        headers=headers,
        client=client,
        tried_hosts={primary_host},
        future=retry_future,
    )
    coordinator.submit(1, item)
    try:
        return await retry_future
    except BaseException:
        if not retry_future.done():
            retry_future.cancel()
        raise


def _verify_pic_request_url(req_path: str) -> str | None:
    if not req_path.startswith("/proxy/pic/"):
        return None
    subpath = req_path[11:]

    if has_request_context():
        qs = request.query_string.decode("latin-1") if request.query_string else ""
    elif "?" in subpath:
        subpath, qs = subpath.split("?", 1)
    else:
        qs = ""

    verified_target = verify_signed_pic_subpath(subpath, qs)
    if verified_target is None:
        return None

    if ".." in verified_target or verified_target.startswith("/"):
        return None

    url = f"https://{verified_target}"
    if qs:
        url = f"{url}?{qs}"
    if any(ch in url for ch in ("\r", "\n", "\x00")):
        return None
    return url


async def _serve_verified_pic(url: str):
    if is_allowed_url_host(url, ALLOWED_PROXY_DOMAINS) is None:
        return Response("Forbidden", status=403)

    # 1. Check local disk cache (fast path, bypasses semaphore and network)
    cached = await image_cache.get(url)
    if cached is not None:
        content, content_type = cached
        proxy_resp = Response(content, status=200, content_type=content_type)
        proxy_resp.headers["Cache-Control"] = "public, max-age=86400"
        proxy_resp.headers["X-Cache"] = "HIT"
        return proxy_resp

    neg = _negative_cache.get(url)
    if neg is not None:
        return neg.to_response(x_cache_override="NEGATIVE-HIT")

    state = _get_loop_state()
    result = await _pic_singleflight.do(url, lambda: _run_singleflight_fetch(url, state))
    return result.to_response()


async def render_proxy_pic(req_path):
    url = _verify_pic_request_url(req_path)
    if url is None:
        return Response("Forbidden", status=403)
    return await _serve_verified_pic(url)


@rate_limit(**RATE_LIMITS["loose"], key_func=ip_family_key("image"))
async def _serve_verified_pic_limited(url: str):
    return await _serve_verified_pic(url)


@proxy_bp.route("/proxy/pic/<path:subpath>")
async def proxy_pic(subpath):
    raw_path = request.scope.get("raw_path")
    req_path = raw_path.decode("latin-1") if isinstance(raw_path, (bytes, bytearray)) else ""
    if not req_path.startswith("/proxy/pic/"):
        req_path = f"/proxy/pic/{subpath}"
    url = _verify_pic_request_url(req_path)
    if url is None:
        return Response("Forbidden", status=403)
    return await _serve_verified_pic_limited(url)


# Concurrently open streams per client IP — strictly per-IP, no global
# ceiling (see ip_slots.py). A browser tab plays one progressive stream
# (two briefly while a seek replaces the old request); HLS playlist polls
# are short-lived. Live FLV holds one long connection per watched room.
PROXY_MAX_DIRECT_STREAMS_PER_IP = 6
PROXY_MAX_LIVE_STREAMS_PER_IP = 4
direct_stream_slots = PerIpSlotLimiter(PROXY_MAX_DIRECT_STREAMS_PER_IP)
live_stream_slots = PerIpSlotLimiter(PROXY_MAX_LIVE_STREAMS_PER_IP)

# /proxy/video/<vid>_<idx>_<qn>[.ext] — vid is a BV/av id, or an audio
# au/am id (bare digits too: views_audio keys raw route params).
_PROGRESSIVE_PATH_RE = re.compile(
    r"^(BV[A-Za-z0-9]{10}|(?:av|au|am)?\d{1,20})_(\d{1,4})_(\d{1,6})(?:\.[A-Za-z0-9]{1,5})?$"
)
# /proxy/live/<room_id>[_<qn>] — digits only (or "_default"). room_id used to
# reach an appredis.keys() glob unvalidated ("*" scanned the whole keyspace).
_LIVE_PATH_RE = re.compile(r"^(\d{1,20})(?:_(\d{1,6}|default))?$")
# Exactly one byte-range: ``bytes=N-``, ``bytes=N-M`` or suffix ``bytes=-N``.
# Multi-range lists are the CVE-2011-3192 ("Apache Killer") amplification
# shape and no player sends them. Open-ended ranges stay legal: native
# <video> opens progressive files with ``bytes=0-``.
_SINGLE_RANGE_RE = re.compile(r"^bytes=(?:(\d{1,19})-(\d{0,19})|-(\d{1,19}))$")


def _is_acceptable_progressive_range(raw: str | None) -> bool:
    raw = (raw or "").strip()
    if not raw:
        return True
    m = _SINGLE_RANGE_RE.match(raw)
    if not m:
        return False
    start, end = m.group(1), m.group(2)
    return not (start is not None and end and int(end) < int(start))


def _too_many_streams() -> Response:
    return Response(
        "Too Many Requests: too many concurrent streams from this address",
        status=429,
        headers={"Retry-After": "1", "Access-Control-Allow-Origin": "*"},
    )


async def _first_live_quality_entry(room_id: str, fmt: str | None = None):
    """Fallback lookup for ``/proxy/live/<room>`` without a quality.

    Checks all known ``ScreenResolution`` keys + ``_bak`` keys in one ``MGET``
    first, then falls back to bounded ``SCAN`` (batching each page with ``MGET``).
    Returns ``(url_or_sentinel, bak_key_or_none, prefetched_bak_or_unset)``.
    """
    prefix = f"miku_live_{fmt}_{room_id}" if fmt in ("flv", "hls") else f"miku_live_{room_id}"
    known_keys = [f"{prefix}_{quality.value}" for quality in ScreenResolution]
    known_mget_keys: list[str] = []
    for k in known_keys:
        known_mget_keys.extend((k, f"{k}_bak"))
    known_vals = await _safe_redis_mget(known_mget_keys, default=_REDIS_GET_ERROR)
    if known_vals is _REDIS_GET_ERROR:
        return _REDIS_GET_ERROR, None, _UNSET
    for i, k in enumerate(known_keys):
        url = known_vals[2 * i]
        if url:
            return url, f"{k}_bak", known_vals[2 * i + 1]

    cursor = 0
    for _ in range(8):
        scan_res = await run_with_breaker(
            appredis,
            lambda c=cursor: appredis.scan(cursor=c, match=f"{prefix}_*", count=100),
            default=_REDIS_GET_ERROR,
        )
        if scan_res is _REDIS_GET_ERROR:
            return _REDIS_GET_ERROR, None, _UNSET
        cursor, keys = scan_res
        page_keys: list[str] = []
        for key in keys[:100]:
            key_str = key.decode() if isinstance(key, bytes) else str(key)
            if not key_str.endswith("_bak"):
                page_keys.append(key_str)
        if page_keys:
            page_mget_keys: list[str] = []
            for k in page_keys:
                page_mget_keys.extend((k, f"{k}_bak"))
            page_vals = await _safe_redis_mget(page_mget_keys, default=_REDIS_GET_ERROR)
            if page_vals is _REDIS_GET_ERROR:
                return _REDIS_GET_ERROR, None, _UNSET
            for i, k in enumerate(page_keys):
                url = page_vals[2 * i]
                if url:
                    return url, f"{k}_bak", page_vals[2 * i + 1]
        if not cursor:
            break
    return None, None, _UNSET


def _is_live_hls_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    if ".m3u8" in path:
        return True
    if ".flv" in path:
        return False
    return "master" in path or "hls" in path


_HLS_SEGMENT_EXTS = (".ts", ".m4s", ".mp4", ".m4a", ".aac", ".cmfv", ".cmfa")


def _is_hls_playlist_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    if ".m3u8" in path:
        return True
    if path.endswith(_HLS_SEGMENT_EXTS) or ".flv" in path:
        return False
    return "master" in path or "hls" in path


_MAX_HLS_PLAYLIST_BYTES = 2 * 1024 * 1024
_HLS_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')


_HLS_BINARY_SEGMENT_EXTS = _HLS_SEGMENT_EXTS + (".key",)


def _is_hls_playlist_response(final_url: str, resp_headers) -> bool:
    path = urlparse(final_url).path.lower()
    if ".m3u8" in path:
        return True
    ct = (resp_headers.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if "mpegurl" in ct:
        return True
    if not _is_hls_playlist_url(final_url):
        return False
    if path.endswith(_HLS_BINARY_SEGMENT_EXTS) or ".flv" in path:
        return False
    if ct and (ct.startswith(("video/", "audio/", "image/")) or ct == "application/json"):
        return False
    return True


async def _follow_hls_redirects(conn, resp_headers, current_url: str, headers: dict[str, str], proxy_url: str | None):
    loop = asyncio.get_running_loop()
    for _ in range(5):
        if resp_headers.status_code not in (301, 302, 303, 307, 308):
            return conn, resp_headers, current_url, None
        schedule_discarded_conn_close(loop, conn)
        location = resp_headers.headers.get("location")
        if not location:
            return None, None, current_url, Response("Upstream redirect missing Location", status=502)
        try:
            target_url = urljoin(current_url, location)
        except ValueError:
            return None, None, current_url, Response("Forbidden: Invalid redirect target", status=403)
        ok, redir_host, redir_ips = await _resolve_safe_proxy_ips(target_url, use_dns_cache=True)
        if not ok:
            return None, None, current_url, Response("Forbidden: Invalid redirect target", status=403)
        with pinned_dns_context(redir_host, redir_ips):
            next_conn, next_headers = await _cdn_handshake(target_url, headers, proxy_url, "hls redirect")
        if next_conn is None:
            return None, None, target_url, Response("Upstream error", status=502)
        conn, resp_headers, current_url = next_conn, next_headers, target_url
    schedule_discarded_conn_close(loop, conn)
    return None, None, current_url, Response("Forbidden: Too many redirects", status=403)


async def _read_hls_playlist(conn) -> str:
    buf = bytearray()
    async for chunk in conn.iter_chunks():
        buf.extend(chunk)
        if len(buf) > _MAX_HLS_PLAYLIST_BYTES:
            raise ValueError("HLS playlist too large")
    return buf.decode("utf-8", errors="replace")


_HLS_ENTRY_DESCRIPTOR_PREFIXES = (
    "#EXTINF:",
    "#EXT-X-STREAM-INF:",
    "#EXT-X-BYTERANGE:",
    "#EXT-X-PROGRAM-DATE-TIME:",
)
_HLS_CRITICAL_URI_TAG_PREFIXES = (
    "#EXT-X-MAP:",
    "#EXT-X-KEY:",
)


def _rewrite_hls_playlist_checked(playlist_text: str, base_url: str) -> tuple[str, bool, int, bool, bool, bool]:
    rewritten: list[str] = []
    dropped_critical = False
    playable_count = 0
    has_extm3u = False
    has_endlist = False
    dropped_entry = False

    for raw_line in playlist_text.splitlines():
        line = raw_line.rstrip("\r")
        stripped = line.strip()
        if not stripped:
            rewritten.append(line)
            continue
        if stripped.startswith("#"):
            if stripped == "#EXTM3U":
                has_extm3u = True
            elif stripped == "#EXT-X-ENDLIST":
                has_endlist = True
            if 'URI="' in line:
                is_content_steering = stripped.startswith("#EXT-X-CONTENT-STEERING:")
                is_part = stripped.startswith("#EXT-X-PART:")
                parts: list[str] = []
                last_end = 0
                line_invalid = False
                rewritten_uri_count = 0
                for match in _HLS_URI_ATTR_RE.finditer(line):
                    parts.append(line[last_end : match.start(1)])
                    raw_uri = match.group(1)
                    if is_content_steering and raw_uri.strip().lower() == "reserved":
                        parts.append(raw_uri)
                    else:
                        try:
                            abs_uri = urljoin(base_url, raw_uri)
                        except ValueError:
                            line_invalid = True
                            break
                        host = is_allowed_url_host(abs_uri, ALLOWED_PROXY_DOMAINS)
                        if host is None:
                            line_invalid = True
                            break
                        parts.append(sign_live_hls_url(abs_uri))
                        rewritten_uri_count += 1
                    last_end = match.end(1)
                if line_invalid:
                    if stripped.startswith(_HLS_CRITICAL_URI_TAG_PREFIXES):
                        dropped_critical = True
                    if is_part:
                        dropped_entry = True
                    continue
                if is_part and rewritten_uri_count > 0:
                    playable_count += 1
                parts.append(line[last_end:])
                rewritten.append("".join(parts))
            else:
                rewritten.append(line)
            continue

        try:
            abs_uri = urljoin(base_url, stripped)
        except ValueError:
            dropped_entry = True
            while rewritten and rewritten[-1].strip().startswith(_HLS_ENTRY_DESCRIPTOR_PREFIXES):
                rewritten.pop()
            continue
        host = is_allowed_url_host(abs_uri, ALLOWED_PROXY_DOMAINS)
        if host is None:
            dropped_entry = True
            while rewritten and rewritten[-1].strip().startswith(_HLS_ENTRY_DESCRIPTOR_PREFIXES):
                rewritten.pop()
            continue
        rewritten.append(sign_live_hls_url(abs_uri))
        playable_count += 1

    return "\n".join(rewritten) + "\n", dropped_critical, playable_count, has_extm3u, has_endlist, dropped_entry


async def _rewrite_hls_playlist(playlist_text: str, base_url: str, *, strict: bool = False) -> str:
    rewritten, dropped_critical, playable_count, has_extm3u, has_endlist, dropped_entry = _rewrite_hls_playlist_checked(
        playlist_text, base_url
    )
    if strict:
        is_clean_endlist = has_extm3u and has_endlist and not dropped_entry
        if dropped_critical or (playable_count == 0 and not is_clean_endlist):
            raise ValueError("Upstream playlist contains no valid playable entries")
    return rewritten


async def _live_hls_target_key(req) -> str:
    sig = req.args.get("sig") or ""
    return f"{get_client_ip(req)}:live_hls:{sig[:16]}"


async def _load_live_backup_urls(bak_key: str | None, primary_url: str, *, prefetched_raw=_UNSET) -> list[str]:
    parsed_bak: list[str] = []
    if prefetched_raw is not _UNSET:
        raw_bak = None if prefetched_raw is _REDIS_GET_ERROR else prefetched_raw
    elif bak_key:
        raw_bak = await _safe_redis_get(bak_key)
    else:
        raw_bak = None
    if raw_bak:
        if isinstance(raw_bak, bytes):
            raw_bak = raw_bak.decode("utf-8", errors="ignore")
        raw_str = raw_bak.strip()
        if raw_str.startswith("["):
            try:
                loaded = pydantic_core.from_json(raw_str)
                if isinstance(loaded, list):
                    parsed_bak = [u for u in loaded if isinstance(u, str) and u]
            except Exception:
                parsed_bak = []
        elif raw_str:
            parsed_bak = [raw_str]
    live_conf = appconf.get("live") if isinstance(appconf, dict) else None
    cdn_route = normalize_live_cdn_route(live_conf.get("cdn_route")) if isinstance(live_conf, dict) else "auto"
    expanded = expand_live_url_candidates([primary_url, *parsed_bak], preferred_route=cdn_route)
    return [u for u in expanded if u != primary_url]


def _is_hls_retryable_status(status_code: int) -> bool:
    return status_code in (400, 403, 404, 408, 412, 514) or status_code >= 500


async def _connect_hls_with_failover(
    primary_url: str,
    backup_urls: list[str],
    headers: dict[str, str],
    proxy_url: str | None,
    *,
    use_pool: bool = False,
    backup_urls_factory=None,
    has_failover: bool | None = None,
):
    """Connect to an HLS live URL, rotating backup URLs on failure or 400/403/404/412/514/5xx."""
    final_url = primary_url
    primary_host = _proxy_url_host(primary_url)
    resolved_backups: list[str] | None = None

    def _get_backups() -> list[str]:
        nonlocal resolved_backups
        if resolved_backups is None:
            resolved_backups = list(backup_urls)
            if backup_urls_factory is not None:
                resolved_backups.extend(backup_urls_factory())
        return resolved_backups

    skip_primary = False
    if _is_proxy_host_cooled_down(primary_host):
        has_healthy_backup = any(
            u and u != primary_url and not _is_proxy_host_cooled_down(_proxy_url_host(u)) for u in _get_backups()
        )
        skip_primary = has_healthy_backup
    tried: set[str] = set() if skip_primary else {primary_url}
    effective_has_failover = bool(backup_urls) if has_failover is None else bool(has_failover or backup_urls)

    if not skip_primary:
        conn, resp_headers = await _call_pooled_handshake_with_timeout(
            primary_url,
            headers,
            proxy_url,
            "live-hls primary",
            pool=hls_keepalive_pool,
            accept_status=lambda code: not _is_hls_retryable_status(code),
            use_pool=use_pool,
            establish=True,
            timeout=_FAILOVER_HANDSHAKE_TIMEOUT,
            has_failover=effective_has_failover,
        )

        if conn is not None:
            if resp_headers.status_code in [403, 412, 514]:
                schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                await TicketManager.refresh_cdn_headers(headers)
                conn, resp_headers = await _call_cdn_handshake_with_timeout(
                    primary_url,
                    headers,
                    proxy_url,
                    "live-hls ticket retry",
                    timeout=_FAILOVER_HANDSHAKE_TIMEOUT,
                )

            if conn is not None and resp_headers.status_code in (301, 302, 303, 307, 308):
                conn, resp_headers, final_url, err_resp = await _follow_hls_redirects(
                    conn, resp_headers, primary_url, headers, proxy_url
                )
                tried.add(final_url)
                if err_resp is not None:
                    if err_resp.status_code == 403:
                        return None, None, final_url, err_resp
                    body = await err_resp.get_data()
                    if body == b"Upstream redirect missing Location":
                        return None, None, final_url, err_resp
                    conn = None

            if conn is not None:
                if not _is_hls_retryable_status(resp_headers.status_code):
                    _note_proxy_host_ok(_proxy_url_host(final_url))
                    return conn, resp_headers, final_url, None
                _note_proxy_host_bad(_proxy_url_host(final_url))
                schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                conn = None
            else:
                _note_proxy_host_bad(_proxy_url_host(final_url))
        else:
            _note_proxy_host_bad(primary_host)

    candidates = list(_get_backups())
    if skip_primary and primary_url not in candidates:
        candidates.append(primary_url)
    if final_url != primary_url:
        candidates.extend(synthesize_gotcha_urls(final_url))

    failover_deadline = time.monotonic() + _FAILOVER_TOTAL_BUDGET_SEC
    ordered_candidates = _order_proxy_candidates_by_health(candidates)
    backup_headers = _sanitize_failover_headers(headers)
    loop = asyncio.get_running_loop()
    for bak_url in ordered_candidates:
        if not bak_url or bak_url in tried:
            continue
        remaining = failover_deadline - time.monotonic()
        if remaining <= 0:
            break
        tried.add(bak_url)
        ok, bak_host, bak_ips = await _resolve_safe_proxy_ips(bak_url, use_dns_cache=True)
        if not ok:
            continue
        attempt_timeout = min(_FAILOVER_HANDSHAKE_TIMEOUT, remaining)
        with pinned_dns_context(bak_host, bak_ips):
            b_conn, b_rh = await _call_pooled_handshake_with_timeout(
                bak_url,
                backup_headers,
                proxy_url,
                "live-hls backup",
                pool=hls_keepalive_pool,
                accept_status=lambda code: not _is_hls_retryable_status(code),
                use_pool=use_pool,
                establish=False,
                timeout=attempt_timeout,
            )
        if b_conn is None:
            _note_proxy_host_bad(_proxy_url_host(bak_url))
            continue
        b_final = bak_url
        if b_rh.status_code in (301, 302, 303, 307, 308):
            b_conn, b_rh, b_final, err_resp = await _follow_hls_redirects(
                b_conn, b_rh, bak_url, backup_headers, proxy_url
            )
            tried.add(b_final)
            if err_resp is not None:
                if err_resp.status_code == 403:
                    return None, None, b_final, err_resp
                _note_proxy_host_bad(_proxy_url_host(b_final))
                continue
        if not _is_hls_retryable_status(b_rh.status_code):
            _note_proxy_host_ok(_proxy_url_host(b_final))
            return b_conn, b_rh, b_final, None
        _note_proxy_host_bad(_proxy_url_host(b_final))
        schedule_discarded_conn_close(loop, b_conn)

    return None, None, primary_url, Response("Upstream error", status=502)


@proxy_bp.route("/proxy/live_hls")
@rate_limits(
    {"limit": 600, "window": 60, "key_func": ip_family_key("live_hls")},
    {"limit": 120, "window": 60, "key_func": _live_hls_target_key},
)
async def proxy_live_hls():
    sig = request.args.get("sig")
    target_url = request.args.get("u")
    if not verify_live_hls_url(sig, target_url):
        return Response("Forbidden: Invalid signature", status=403)
    ok, pinned_host, pinned_ips = await _resolve_safe_proxy_ips(target_url, use_dns_cache=True)
    if not ok:
        return Response("Forbidden: Invalid proxy target", status=403)

    slot = direct_stream_slots.try_acquire(get_client_ip(request))
    if slot is None:
        return _too_many_streams()
    handed_off = False
    conn = None
    try:
        headers = get_common_headers(appconf["bili"]).copy()
        await TicketManager.attach_cdn_headers(headers, shared.appcred)

        apply_forwarded_client_headers(
            headers,
            request.headers,
            "live_hls_playlist" if _is_hls_playlist_url(target_url) else "live_hls_segment",
        )

        proxy_url = Network.get_media_proxy()
        live_conf = appconf.get("live") if isinstance(appconf, dict) else None
        cdn_route = normalize_live_cdn_route(live_conf.get("cdn_route")) if isinstance(live_conf, dict) else "auto"
        initial_target = target_url
        with pinned_dns_context(pinned_host, pinned_ips):
            conn, resp_headers, target_url, err_resp = await _connect_hls_with_failover(
                initial_target,
                [],
                headers,
                proxy_url,
                use_pool=True,
                backup_urls_factory=lambda: [
                    u for u in synthesize_gotcha_urls(initial_target, preferred_route=cdn_route) if u != initial_target
                ],
                has_failover=has_gotcha_backups(initial_target),
            )
        if err_resp is not None:
            return err_resp

        try:
            if resp_headers.status_code == 200 and _is_hls_playlist_response(target_url, resp_headers):
                playlist_conn = conn
                conn = None
                return await _build_hls_playlist_response(
                    playlist_conn,
                    target_url,
                    resp_headers=resp_headers,
                    proxy_url=proxy_url,
                    reuse_pool=hls_keepalive_pool,
                )

            stream_conn = conn
            conn = None
            proxy_resp = _build_streaming_proxy_response(
                stream_conn,
                resp_headers,
                slot,
                allowed_headers=_HLS_SUB_ALLOWED_HEADERS,
                sanitize_content_type_url=target_url,
                reuse_pool=hls_keepalive_pool,
                reuse_url=target_url,
                reuse_proxy_url=proxy_url,
            )
            handed_off = True
            return proxy_resp
        except Exception:
            return Response("Upstream error", status=502)
    finally:
        if not handed_off:
            slot.release()
        if conn is not None:
            schedule_discarded_conn_close(asyncio.get_running_loop(), conn)


@proxy_bp.route("/proxy/<path:subpath>")
@rate_limits(
    {"limit": 300, "window": 60, "key_func": ip_family_key("proxy")},
    RATE_LIMITS["proxy"],
)
async def proxy_main(subpath):
    req_path = f"/proxy/{subpath}"

    if req_path.startswith("/proxy/video/") or req_path.startswith("/proxy/live/"):
        is_live = "/proxy/live/" in req_path
        if is_live:
            m = _LIVE_PATH_RE.match(req_path.removeprefix("/proxy/live/"))
            if not m:
                return Response("Bad Request", status=400)
            room_id = m.group(1)
            vqn = m.group(2) or "default"
        else:
            m = _PROGRESSIVE_PATH_RE.match(req_path.removeprefix("/proxy/video/"))
            if not m:
                return Response("Bad Request", status=400)
            vid, vidx, vqn = m.group(1), m.group(2), m.group(3)
            if not _is_acceptable_progressive_range(request.headers.get("Range")):
                return Response(
                    "Range Not Satisfiable: a single byte range is required",
                    status=416,
                    headers={"Accept-Ranges": "bytes", "Access-Control-Allow-Origin": "*"},
                )

        matched_bak_key = None
        prefetched_bak = _UNSET
        if is_live:
            req_fmt = (request.args.get("format") or "").strip().lower()
            live_fmt = req_fmt if req_fmt in ("flv", "hls") else None
            url = None
            legacy_key = f"miku_live_{room_id}_{vqn}" if vqn != "default" else f"miku_live_{room_id}"
            if live_fmt:
                scoped_key = (
                    f"miku_live_{live_fmt}_{room_id}_{vqn}" if vqn != "default" else f"miku_live_{live_fmt}_{room_id}"
                )
                candidates: list[tuple[str | None, str]] = [(live_fmt, scoped_key), (None, legacy_key)]
            else:
                fmt_order = ("hls", "flv") if appconf["live"]["prefer_hls"] else ("flv", "hls")
                candidates = [
                    (
                        cf,
                        f"miku_live_{cf}_{room_id}_{vqn}" if vqn != "default" else f"miku_live_{cf}_{room_id}",
                    )
                    for cf in fmt_order
                ]
                candidates.append((None, legacy_key))

            live_mget_keys: list[str] = []
            for _, cand_key in candidates:
                live_mget_keys.extend((cand_key, f"{cand_key}_bak"))
            live_vals = await _safe_redis_mget(live_mget_keys, default=_REDIS_GET_ERROR)
            if live_vals is _REDIS_GET_ERROR:
                url = _REDIS_GET_ERROR
            else:
                for i, (cand_fmt, cand_key) in enumerate(candidates):
                    cand_url = live_vals[2 * i]
                    if cand_url:
                        url = cand_url
                        matched_bak_key = f"{cand_key}_bak"
                        prefetched_bak = live_vals[2 * i + 1]
                        break
                    if vqn == "default":
                        fb_url, fb_bak_key, fb_bak_raw = await _first_live_quality_entry(room_id, cand_fmt)
                        if fb_url is _REDIS_GET_ERROR:
                            url = _REDIS_GET_ERROR
                            break
                        if fb_url:
                            url = fb_url
                            matched_bak_key = fb_bak_key
                            prefetched_bak = fb_bak_raw
                            break
        else:
            durl_key = f"mikuinv_{vid}_{vidx}_{vqn}"
            if isinstance(vid, str) and vid.startswith("am"):
                url = await _safe_redis_get(durl_key, default=_REDIS_GET_ERROR)
                if url is _REDIS_GET_ERROR:
                    mem_url = _durl_mem_get(durl_key)
                    if mem_url:
                        url = mem_url
                else:
                    if isinstance(url, bytes):
                        url = url.decode()
                    if isinstance(url, str) and url:
                        rem_ttl = await _safe_redis_ttl(durl_key)
                        _durl_mem_put(durl_key, url, ttl=rem_ttl)
            else:
                url = _durl_mem_get(durl_key)
                if not url:
                    url = await _safe_redis_get(durl_key, default=_REDIS_GET_ERROR)
                    if isinstance(url, bytes):
                        url = url.decode()
                    if isinstance(url, str) and url:
                        rem_ttl = await _safe_redis_ttl(durl_key)
                        _durl_mem_put(durl_key, url, ttl=rem_ttl)

        if url is _REDIS_GET_ERROR:
            return Response("Service Unavailable", status=503)

        if not url:
            return Response("Not Found", status=404)

        if isinstance(url, bytes):
            url = url.decode()

        ok, pinned_host, pinned_ips = await _resolve_safe_proxy_ips(url, use_dns_cache=True)
        if not ok:
            return Response("Forbidden: Invalid proxy target", status=403)

        live_backup_urls = (
            await _load_live_backup_urls(matched_bak_key, url, prefetched_raw=prefetched_bak) if is_live else []
        )

        if is_live:
            headers = get_common_headers(appconf["bili"]).copy()
        else:
            # VOD progressive must use the web-Chrome CDN set, NOT the
            # Android app UA in get_common_headers(): Bilibili's CDN edge
            # (upos mirrors, akamaized, .bilivideo.com) 403s the BiliDroid
            # UA — same verified gotcha the DASH path already handles via
            # _build_dash_cdn_headers(). Sent the wrong UA, every durl-only
            # video 403s on primary+backup, keys get deleted, and all later
            # hits 404 (e.g. bangumi ep98604).
            from miku.core.fingerprints import get_cdn_headers

            headers = get_cdn_headers(referer=appconf["bili"].get("referer", "https://www.bilibili.com"))

        # Add Bili-Ticket, dynamic session/trace IDs, and active credentials
        await TicketManager.attach_cdn_headers(headers, shared.appcred)

        is_hls_live = is_live and (_is_live_hls_url(url) or request.args.get("format") == "hls")

        if is_hls_live:
            forward_profile = "live_hls_playlist"
        elif is_live:
            forward_profile = "live_flv"
        else:
            forward_profile = "progressive_vod"
        apply_forwarded_client_headers(headers, request.headers, forward_profile)

        if is_live and not is_hls_live:
            live_slot = live_stream_slots.try_acquire(get_client_ip(request))
            if live_slot is None:
                return _too_many_streams()
            client_id = request.args.get("cid") or str(uuid.uuid4())
            try:
                with pinned_dns_context(pinned_host, pinned_ips):
                    if live_backup_urls:
                        stream, q = await live_manager.subscribe(
                            url, headers, {}, client_id, backup_urls=live_backup_urls
                        )
                    else:
                        stream, q = await live_manager.subscribe(url, headers, {}, client_id)
            except BaseException:
                live_slot.release()
                raise
            if not q or (
                stream is not None and (stream.status_code or 0) >= 400 and not getattr(stream, "chunk_buffer", None)
            ):
                if q is not None and stream is not None:
                    stream.remove_client(client_id, reason="Upstream error status", expected_queue=q)
                live_slot.release()
                err_status = stream.status_code if (stream and (stream.status_code or 0) >= 400) else 502
                return Response("Upstream Error", status=err_status)

            started = False

            async def generate_from_manager():
                nonlocal started
                started = True
                sent_any = False
                reason = "Stream ended"
                try:
                    while True:
                        try:
                            # Use a reasonable timeout (15s) for keep-alive
                            async with asyncio.timeout(15.0):
                                chunk = await q.get()
                            if chunk is None:
                                break
                            sent_any = True
                            yield chunk
                        except TimeoutError:
                            # Send a minimal valid FLV Script Data tag if we have already sent headers
                            if sent_any and stream.header_ready.is_set():
                                # Type 18, Size 0, Time 0, PrevSize 11
                                yield b"\x12\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x0b"
                            else:
                                # Still waiting for upstream? Send nothing to avoid corruption
                                continue
                except asyncio.CancelledError, GeneratorExit:
                    reason = "Client disconnected"
                    raise
                except Exception as e:
                    reason = f"Generator error: {e}"
                finally:
                    stream.remove_client(client_id, reason=reason, expected_queue=q)
                    live_slot.release()

            live_gen = generate_from_manager()
            # A body that is never iterated never runs its finally: free the
            # slot (and the subscriber) when the generator is collected.
            weakref.finalize(live_gen, live_slot.release)

            def _discard_cleanup():
                if not started:
                    stream.remove_client(client_id, "Response discarded", expected_queue=q)

            weakref.finalize(live_gen, _discard_cleanup)
            resp_status = stream.status_code if (stream.status_code and 200 <= stream.status_code < 400) else 200
            proxy_resp = Response(live_gen, status=resp_status)
            proxy_resp.headers["Access-Control-Allow-Origin"] = "*"
            proxy_resp.headers["Content-Type"] = "video/x-flv"
            proxy_resp.headers["X-Miku-Proxy"] = "LiveManager"
            proxy_resp.headers["X-Accel-Buffering"] = "no"
            return proxy_resp

        # DIRECT PROXY FOR VOD AND HLS LIVE (via raw socket CdnConnection)
        slot = direct_stream_slots.try_acquire(get_client_ip(request))
        if slot is None:
            return _too_many_streams()
        handed_off = False
        conn = None
        try:
            proxy_url = Network.get_media_proxy()

            used_url = url
            if is_hls_live:
                with pinned_dns_context(pinned_host, pinned_ips):
                    conn, resp_headers, url, err_resp = await _connect_hls_with_failover(
                        url, live_backup_urls, headers, proxy_url, use_pool=True
                    )
                if err_resp is not None:
                    return err_resp
                used_url = url
            else:
                primary_host = _proxy_url_host(url)
                primary_cooled = _is_proxy_host_cooled_down(primary_host)
                skip_primary = False
                if primary_cooled:
                    synthesized_mirrors = _synthesize_progressive_mirrors(url)
                    has_healthy_mirror = any(
                        not _is_proxy_host_cooled_down(_proxy_url_host(m_url)) for m_url in synthesized_mirrors
                    )
                    if has_healthy_mirror:
                        skip_primary = True
                    else:
                        bak_probe = await _safe_redis_get(f"mikuinv_{vid}_{vidx}_{vqn}_bak")
                        if isinstance(bak_probe, bytes):
                            bak_probe = bak_probe.decode()
                        if (
                            isinstance(bak_probe, str)
                            and bak_probe
                            and not _is_proxy_host_cooled_down(_proxy_url_host(bak_probe))
                        ):
                            skip_primary = True

                if skip_primary:
                    conn, resp_headers, bak_used_url = await _try_backup_url(
                        vid, vidx, vqn, headers, proxy_url, primary_url=url
                    )
                    if bak_used_url is not None:
                        used_url = bak_used_url
                    if conn is None:
                        # Last-resort fallback to cooled-down primary when all healthy backups/mirrors failed.
                        with pinned_dns_context(pinned_host, pinned_ips):
                            conn, resp_headers = await _call_pooled_handshake_with_timeout(
                                url,
                                headers,
                                proxy_url,
                                "primary",
                                pool=progressive_keepalive_pool,
                                accept_status=lambda code: not _is_progressive_pool_retryable_status(code),
                                use_pool=True,
                                establish=True,
                                timeout=_FAILOVER_HANDSHAKE_TIMEOUT,
                                has_failover=True,
                            )
                        if conn is None:
                            _note_proxy_host_bad(primary_host)
                else:
                    with pinned_dns_context(pinned_host, pinned_ips):
                        conn, resp_headers = await _call_pooled_handshake_with_timeout(
                            url,
                            headers,
                            proxy_url,
                            "primary",
                            pool=progressive_keepalive_pool,
                            accept_status=lambda code: not _is_progressive_pool_retryable_status(code),
                            use_pool=True,
                            establish=True,
                            timeout=_FAILOVER_HANDSHAKE_TIMEOUT,
                            has_failover=_has_progressive_mirrors(url),
                        )
                    if conn is None:
                        _note_proxy_host_bad(primary_host)
                        # Primary unreachable (transport-level, not URL staleness — so the
                        # backup key is kept) — try the backup URL and mirrors before 502.
                        conn, resp_headers, bak_used_url = await _try_backup_url(
                            vid, vidx, vqn, headers, proxy_url, primary_url=url
                        )
                        if bak_used_url is not None:
                            used_url = bak_used_url
                if conn is None:
                    return Response("Upstream error", status=502)
                if resp_headers is not None and not _is_progressive_failover_status(resp_headers.status_code):
                    _note_proxy_host_ok(_proxy_url_host(used_url))

            try:
                print(f"[Proxy] Connected: {used_url[:50]}... Status: {resp_headers.status_code}")

                if not is_hls_live and resp_headers.status_code in [403, 412, 514]:
                    # Read response body for debugging (capped so slow error bodies do not stall failover)
                    try:
                        async with asyncio.timeout(_DEBUG_BODY_READ_TIMEOUT):
                            debug_body = await conn.read_debug_body()
                        print(f"[Proxy] CDN {resp_headers.status_code} body: {debug_body[:500]}")
                    except Exception:
                        pass
                    print(f"[Proxy] CDN returned {resp_headers.status_code}. Refreshing ticket and retrying...")
                    schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                    await TicketManager.refresh_cdn_headers(headers)
                    if used_url == url:
                        retry_ok, retry_host, retry_ips = True, pinned_host, pinned_ips
                    else:
                        retry_ok, retry_host, retry_ips = await _resolve_safe_proxy_ips(used_url, use_dns_cache=True)
                    if retry_ok:
                        with pinned_dns_context(retry_host, retry_ips):
                            conn, resp_headers = await _call_cdn_handshake_with_timeout(
                                used_url,
                                headers,
                                proxy_url,
                                "ticket-refresh retry",
                                timeout=_FAILOVER_HANDSHAKE_TIMEOUT,
                            )
                    else:
                        print("[Proxy] Ticket-refresh retry rejected unsafe URL")
                        conn, resp_headers = None, None
                    if resp_headers is not None:
                        print(f"[Proxy] Retry status: {resp_headers.status_code}")
                    else:
                        print("[Proxy] Retry handshake failed; falling back to mirrors/backups")

                # If still failing after retry, redirected, 404/410, or 5xx on VOD, try backup URL, mirrors, then lower qualities
                if not is_live and (
                    conn is None or resp_headers is None or _is_progressive_failover_status(resp_headers.status_code)
                ):
                    _note_proxy_host_bad(_proxy_url_host(used_url))
                    should_delete_primary = (
                        conn is None
                        or resp_headers is None
                        or resp_headers.status_code in _PROGRESSIVE_FAILOVER_STATUSES
                    )
                    if conn is not None:
                        schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                        conn = None

                    failover_deadline = time.monotonic() + _FAILOVER_TOTAL_BUDGET_SEC
                    failover_headers = _sanitize_failover_headers(headers)
                    loop = asyncio.get_running_loop()

                    async def try_url(target_url: str, label: str) -> tuple:
                        remaining = failover_deadline - time.monotonic()
                        if remaining <= 0:
                            return None, None, None
                        ok_fb, fb_host, fb_ips = await _resolve_safe_proxy_ips(target_url, use_dns_cache=True)
                        if not ok_fb:
                            print(f"[Proxy] {label} rejected unsafe fallback URL")
                            return None, None, None
                        attempt_timeout = min(_FAILOVER_HANDSHAKE_TIMEOUT, remaining)
                        with pinned_dns_context(fb_host, fb_ips):
                            c, rh = await _call_pooled_handshake_with_timeout(
                                target_url,
                                failover_headers,
                                proxy_url,
                                label,
                                pool=progressive_keepalive_pool,
                                accept_status=lambda code: _is_acceptable_progressive_status(code, failover_headers),
                                use_pool=True,
                                establish=False,
                                timeout=attempt_timeout,
                            )
                        host_key = _proxy_url_host(target_url)
                        if c is not None:
                            if _is_acceptable_progressive_status(rh.status_code, failover_headers):
                                _note_proxy_host_ok(host_key)
                                print(f"[Proxy] {label} succeeded ({rh.status_code})")
                                return c, rh, target_url
                            _note_proxy_host_bad(host_key)
                            schedule_discarded_conn_close(loop, c)
                        else:
                            _note_proxy_host_bad(host_key)
                        return None, None, None

                    # Only delete cached primary URL for stale-URL statuses or ticket-refresh retry failures,
                    # not transient edge 5xx errors.
                    if should_delete_primary:
                        primary_cache_key = f"mikuinv_{vid}_{vidx}_{vqn}"
                        await _safe_redis_delete(primary_cache_key)
                        _durl_mem_delete(primary_cache_key)
                        print(f"[Proxy] Deleted stale CDN URL for qn={vqn}")

                    # 1) Try backup URL for current quality
                    bak_key = f"mikuinv_{vid}_{vidx}_{vqn}_bak"
                    bak_url = await _safe_redis_get(bak_key, default=_REDIS_GET_ERROR)
                    if bak_url is _REDIS_GET_ERROR:
                        bak_url = None
                    if bak_url:
                        bak_url = bak_url.decode() if isinstance(bak_url, bytes) else bak_url
                        bak_conn, bak_rh, bak_used = await try_url(bak_url, f"backup qn={vqn}")
                        if bak_conn:
                            conn, resp_headers, used_url = bak_conn, bak_rh, bak_used
                        else:
                            await _safe_redis_delete(bak_key)

                    # 1b) Try synthesized .bilivideo.{com,cn} mirrors before lowering quality
                    if (
                        conn is None
                        or resp_headers is None
                        or _is_progressive_failover_status(resp_headers.status_code)
                    ):
                        mirror_candidates = [
                            m_url for m_url in _synthesize_progressive_mirrors(url) if m_url != bak_url
                        ]
                        for mirror_url in _order_proxy_candidates_by_health(mirror_candidates):
                            if failover_deadline - time.monotonic() <= 0:
                                break
                            m_conn, m_rh, m_used = await try_url(mirror_url, f"mirror qn={vqn}")
                            if m_conn:
                                conn, resp_headers, used_url = m_conn, m_rh, m_used
                                break

                    # 2) If backup and mirrors also failed, try lower quality URLs from Redis
                    if (
                        conn is None
                        or resp_headers is None
                        or _is_progressive_failover_status(resp_headers.status_code)
                    ):
                        if _is_midstream_range_request(headers):
                            print(f"[Proxy] Skipping lower-quality fallback for mid-stream Range on {vid}_{vidx}")
                            status_desc = resp_headers.status_code if resp_headers is not None else "connection error"
                            return Response(f"Upstream returned {status_desc} and no fallback available", status=502)
                        print("[Proxy] Backup also failed, trying lower qualities...")
                        QUALITY_ORDER = [64, 32, 16]
                        try:
                            current_qn = int(vqn)
                        except ValueError, TypeError:
                            print(f"[Proxy] Bad vqn: {vqn!r}")
                            return Response("Bad quality parameter", status=502)
                        eligible_qualities = [fq for fq in QUALITY_ORDER if fq < current_qn]
                        fallback_url = None
                        if eligible_qualities:
                            fq_mget_keys: list[str] = []
                            for fq in eligible_qualities:
                                fq_mget_keys.extend((f"mikuinv_{vid}_{vidx}_{fq}", f"mikuinv_{vid}_{vidx}_{fq}_bak"))
                            fq_vals = await _safe_redis_mget(fq_mget_keys, default=_REDIS_GET_ERROR)
                            if fq_vals is not _REDIS_GET_ERROR:
                                for i, fq in enumerate(eligible_qualities):
                                    fu = fq_vals[2 * i]
                                    if not fu:
                                        continue
                                    fu = fu.decode() if isinstance(fu, bytes) else fu
                                    fq_conn, fq_rh, fq_used = await try_url(fu, f"qn={fq} primary")
                                    if fq_conn:
                                        conn, resp_headers, used_url = fq_conn, fq_rh, fq_used
                                        fallback_url = fu
                                        break
                                    fq_bak = fq_vals[2 * i + 1]
                                    if fq_bak:
                                        fq_bak = fq_bak.decode() if isinstance(fq_bak, bytes) else fq_bak
                                        fq_conn2, fq_rh2, fq_used2 = await try_url(fq_bak, f"qn={fq} backup")
                                        if fq_conn2:
                                            conn, resp_headers, used_url = fq_conn2, fq_rh2, fq_used2
                                            fallback_url = fq_bak
                                            break
                        if not fallback_url:
                            print(f"[Proxy] All quality fallbacks failed for {vid}_{vidx}")
                            status_desc = resp_headers.status_code if resp_headers is not None else "connection error"
                            return Response(f"Upstream returned {status_desc} and no fallback available", status=502)

                if is_hls_live and resp_headers.status_code == 200:
                    playlist_conn = conn
                    conn = None
                    return await _build_hls_playlist_response(
                        playlist_conn,
                        used_url or url,
                        resp_headers=resp_headers,
                        proxy_url=proxy_url,
                        reuse_pool=hls_keepalive_pool,
                    )

                extra_headers: dict[str, str] = {}
                if request.args.get("dl") == "1" and not is_live:
                    safe_vid = "".join(c for c in vid if c.isalnum() or c == "_")
                    extra_headers["Content-Disposition"] = f'attachment; filename="miku_{safe_vid}_p{vidx}_{vqn}.mp4"'

                allowed_headers = _PROXY_MAIN_ALLOWED_HEADERS
                if is_hls_live:
                    extra_headers["Content-Type"] = "application/vnd.apple.mpegurl"
                    extra_headers["Cache-Control"] = "no-store"
                    allowed_headers = allowed_headers - {"cache-control"}

                reuse_pool = hls_keepalive_pool if is_hls_live else progressive_keepalive_pool
                stream_conn = conn
                conn = None
                proxy_resp = _build_streaming_proxy_response(
                    stream_conn,
                    resp_headers,
                    slot,
                    allowed_headers=allowed_headers,
                    extra_headers=extra_headers,
                    sanitize_content_type_url=None if is_live else used_url,
                    log_url=used_url,
                    reuse_pool=reuse_pool,
                    reuse_url=used_url,
                    reuse_proxy_url=proxy_url,
                )
                handed_off = True
                return proxy_resp
            except Exception as e:
                print(f"[Proxy] Error proxying {used_url}: {e}")
                return Response("Upstream error", status=502)
        finally:
            if not handed_off:
                slot.release()
            if conn is not None:
                schedule_discarded_conn_close(asyncio.get_running_loop(), conn)

    else:
        return Response("I'm a teapot", status=418)


@proxy_bp.route("/proxy/live/disconnect", methods=["POST"])
@csrf_protect()
@rate_limit(**RATE_LIMITS["strict"])
async def proxy_live_disconnect():
    """Manual disconnect ping for live streams to clean up resources immediately."""
    room_id = request.args.get("room_id")
    client_id = request.args.get("cid")

    if not room_id or not client_id:
        return Response("Missing room_id or cid", status=400)

    if live_manager.disconnect_client(client_id, reason="Client Ping"):
        return Response("OK", status=200)

    return Response("Stream not found", status=404)
