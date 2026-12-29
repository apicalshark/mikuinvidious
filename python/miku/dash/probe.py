# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Self-calibrating pool-aware DASH CDN prober."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from urllib.parse import urlparse, urlunparse

from miku.core.dns_cache import UNSET_PROXY, pinned_dns_context, resolve_safe_url_ips
from miku.dash.common import (
    _ALLOWED_DASH_DOMAINS,
    _DASH_CDN_PRESETS,
    _DASH_SNIFF_SAMPLE_BYTES,
    _build_dash_cdn_headers,
    _dash_host_pool,
    _get_dash_cdn_region,
    _get_dash_cdn_tiers,
    _is_dead_dash_url,
    _is_host_locked_url,
    _is_markup_error_payload,
    _is_non_media_content_type,
    _is_non_media_payload,
    _is_safe_dash_url,
    _is_safe_dash_url_async,
    _is_sniffable_non_media_content_type,
    _note_mirror_bad,
    _note_mirror_calibrated,
    _note_mirror_ok,
)
from miku.dash.fetch import _playurl_url_expiry
from miku.media.cdn import is_mcdn_url, is_rewritable_bilivideo_host
from miku.media.stream import (
    CdnConnectError,
    CdnConnection,
    CdnProtocolError,
    CdnTimeoutError,
    schedule_discarded_conn_close,
)

_PROBE_RANGE_BYTES = 262144
_PROBE_TIMEOUT_SEC = 2.5
_PROBE_CONCURRENCY = 4
_PROBE_COOLDOWN_SEC = 1800.0
_PROBE_RETRY_COOLDOWN_SEC = 60.0

_probe_task: asyncio.Task | None = None
_last_probe_at: float = 0.0
_last_probe_proxy: object = UNSET_PROXY


def reset_probe_state() -> None:
    global _probe_task, _last_probe_at, _last_probe_proxy
    if _probe_task is not None and not _probe_task.done():
        _probe_task.cancel()
    _probe_task = None
    _last_probe_at = 0.0
    _last_probe_proxy = UNSET_PROXY


def _is_valid_probe_sample(sample_url: str | None) -> bool:
    if not sample_url or not isinstance(sample_url, str):
        return False
    if is_mcdn_url(sample_url) or _is_host_locked_url(sample_url):
        return False
    try:
        parsed = urlparse(sample_url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not is_rewritable_bilivideo_host(host):
        return False
    expiry = _playurl_url_expiry(sample_url)
    if expiry is not None and time.time() > expiry - 10:
        return False
    return True


def _pick_pool_representatives(sample_url: str, hosts: Sequence[str] | None = None) -> list[str]:
    if hosts is None:
        tier1, tier2 = _get_dash_cdn_tiers()
        catalog = [*tier1, *tier2]
        if not catalog:
            auto_t1, auto_t2 = _DASH_CDN_PRESETS["auto"]
            catalog = [*auto_t1, *auto_t2]
    else:
        catalog = list(hosts)

    try:
        sample_host = (urlparse(sample_url).hostname or "").lower()
    except ValueError:
        sample_host = ""

    reps: list[str] = []
    seen_pools: set[str] = set()
    for raw_host in [*catalog, *([sample_host] if sample_host else [])]:
        host = (raw_host or "").strip().lower()
        if not is_rewritable_bilivideo_host(host):
            continue
        pool = _dash_host_pool(host)
        if not pool or pool in seen_pools:
            continue
        seen_pools.add(pool)
        reps.append(host)
    return reps


def _is_valid_extra_probe_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    if is_mcdn_url(url) or _is_dead_dash_url(url):
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not host or is_rewritable_bilivideo_host(host):
        return False
    if not _is_safe_dash_url(url):
        return False
    expiry = _playurl_url_expiry(url)
    if expiry is not None and time.time() > expiry - 10:
        return False
    return True


def _pick_extra_probe_urls(
    extra_urls: Sequence[str] | None,
    *,
    seen_pools: set[str] | None = None,
) -> list[tuple[str, str]]:
    if not extra_urls:
        return []
    pools = set(seen_pools) if seen_pools is not None else set()
    picked: list[tuple[str, str]] = []
    for url in extra_urls:
        if not _is_valid_extra_probe_url(url):
            continue
        host = (urlparse(url).hostname or "").lower()
        pool = _dash_host_pool(host)
        if not pool or pool in pools:
            continue
        pools.add(pool)
        picked.append((host, url))
    return picked


_DEFAULT_IS_SAFE_DASH_URL_ASYNC = _is_safe_dash_url_async


async def _resolve_probe_url_ips(
    url: str,
    *,
    proxy_url: str | None = None,
) -> tuple[bool, str | None, tuple[str, ...] | None]:
    return await resolve_safe_url_ips(
        url,
        _ALLOWED_DASH_DOMAINS,
        active_checker=_is_safe_dash_url_async,
        default_checker=_DEFAULT_IS_SAFE_DASH_URL_ASYNC,
        use_dns_cache=True,
        resolve_dns=not bool(proxy_url),
    )


async def _probe_single_url(
    host: str,
    probe_url: str,
    base_headers: dict,
    proxy_url: str,
    range_bytes: int,
    timeout: float,
    sem: asyncio.Semaphore,
) -> tuple[str, dict]:
    if _is_dead_dash_url(probe_url):
        return host, {"skipped": True}
    ok, pinned_host, pinned_ips = await _resolve_probe_url_ips(probe_url, proxy_url=proxy_url)
    if not ok:
        return host, {"skipped": True}

    host_headers = dict(base_headers)
    host_headers["range"] = f"bytes=0-{max(range_bytes - 1, 0)}"
    pool = _dash_host_pool(host)

    async with sem:
        expiry = _playurl_url_expiry(probe_url)
        if expiry is not None and time.time() > expiry - 10:
            return host, {"skipped": True}
        conn = None
        t0 = time.monotonic()
        try:
            with pinned_dns_context(pinned_host, pinned_ips):
                conn = CdnConnection(
                    probe_url,
                    headers=host_headers,
                    proxy_url=proxy_url,
                    connect_timeout=timeout,
                    read_timeout=timeout,
                )
            async with asyncio.timeout(timeout):
                await conn.connect()
                await conn.send_request()
                resp = await conn.read_response_headers()
                t_hdr = time.monotonic()
                latency_ms = max((t_hdr - t0) * 1000.0, 1.0)
                status = int(getattr(resp, "status_code", 0) or 0)
                if status not in (200, 206):
                    return host, {
                        "pool": pool,
                        "status": status,
                        "latency_ms": latency_ms,
                        "bytes": 0,
                        "bps": 0.0,
                        "error": f"HTTP {status}",
                    }
                resp_headers = getattr(resp, "headers", None)
                suspicious_ct = _is_non_media_content_type(resp_headers)
                if suspicious_ct and not _is_sniffable_non_media_content_type(resp_headers):
                    return host, {
                        "pool": pool,
                        "status": status,
                        "latency_ms": latency_ms,
                        "bytes": 0,
                        "bps": 0.0,
                        "error": "non-media content-type",
                    }
                total_bytes = 0
                sniff_buf = bytearray()
                async for chunk in conn.iter_chunks():
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if len(sniff_buf) < _DASH_SNIFF_SAMPLE_BYTES:
                        sniff_buf.extend(chunk[: _DASH_SNIFF_SAMPLE_BYTES - len(sniff_buf)])
                    if total_bytes >= range_bytes:
                        break
                elapsed_body = max(time.monotonic() - t_hdr, 0.01)
                if total_bytes <= 0:
                    return host, {
                        "pool": pool,
                        "status": status,
                        "latency_ms": latency_ms,
                        "bytes": 0,
                        "bps": 0.0,
                        "error": "empty body",
                    }
                sample = bytes(sniff_buf)
                if (suspicious_ct and _is_non_media_payload(sample)) or (
                    not suspicious_ct and _is_markup_error_payload(sample)
                ):
                    return host, {
                        "pool": pool,
                        "status": status,
                        "latency_ms": latency_ms,
                        "bytes": 0,
                        "bps": 0.0,
                        "error": "non-media payload",
                    }
                return host, {
                    "pool": pool,
                    "status": status,
                    "latency_ms": latency_ms,
                    "bytes": total_bytes,
                    "elapsed_body": elapsed_body,
                    "bps": total_bytes / elapsed_body,
                    "error": None,
                }
        except (TimeoutError, CdnConnectError, CdnProtocolError, CdnTimeoutError, OSError) as exc:
            return host, {
                "pool": pool,
                "status": None,
                "latency_ms": None,
                "bytes": 0,
                "bps": 0.0,
                "error": str(exc) or type(exc).__name__,
            }
        finally:
            if conn is not None:
                schedule_discarded_conn_close(asyncio.get_running_loop(), conn)


async def _probe_single_host(
    host: str,
    parsed_sample,
    base_headers: dict,
    proxy_url: str,
    range_bytes: int,
    timeout: float,
    sem: asyncio.Semaphore,
) -> tuple[str, dict]:
    if not is_rewritable_bilivideo_host(host):
        return host, {"skipped": True}
    probe_url = urlunparse(parsed_sample._replace(netloc=host))
    return await _probe_single_url(host, probe_url, base_headers, proxy_url, range_bytes, timeout, sem)


async def probe_dash_pools(
    sample_url: str | None,
    *,
    extra_urls: Sequence[str] | None = None,
    proxy_url: str | None = None,
    hosts: Sequence[str] | None = None,
    range_bytes: int = _PROBE_RANGE_BYTES,
    timeout: float = _PROBE_TIMEOUT_SEC,
    concurrency: int = _PROBE_CONCURRENCY,
) -> dict[str, dict]:
    """Probe one representative host per CDN pool and feed calibrated scores."""
    parsed = None
    sample_host = ""
    reps: list[str] = []
    if _is_valid_probe_sample(sample_url):
        parsed = urlparse(sample_url)
        sample_host = (parsed.hostname or "").lower()
        reps = _pick_pool_representatives(sample_url, hosts=hosts)

    seen_pools = {_dash_host_pool(h) for h in reps if _dash_host_pool(h)}
    extra_targets = _pick_extra_probe_urls(extra_urls, seen_pools=seen_pools)
    if not reps and not extra_targets:
        return {}

    headers = await _build_dash_cdn_headers()
    sem = asyncio.Semaphore(max(1, int(concurrency)))
    probe_coros = []
    rewritten_flags: list[bool] = []
    for host in reps:
        probe_coros.append(_probe_single_host(host, parsed, headers, proxy_url or "", range_bytes, timeout, sem))
        rewritten_flags.append(host != sample_host)
    for host, extra_url in extra_targets:
        probe_coros.append(_probe_single_url(host, extra_url, headers, proxy_url or "", range_bytes, timeout, sem))
        rewritten_flags.append(False)

    raw_results = await asyncio.gather(*probe_coros)

    results: dict[str, dict] = {}
    rewritten_ok_hosts: list[str] = []
    forbidden_hosts: list[str] = []
    transport_or_5xx_hosts: list[str] = []

    for (host, info), is_rewritten in zip(raw_results, rewritten_flags, strict=True):
        if info.get("skipped"):
            continue
        results[host] = info
        status = info.get("status")
        if status in (200, 206) and info.get("bytes", 0) > 0 and not info.get("error"):
            if is_rewritten:
                rewritten_ok_hosts.append(host)
            _note_mirror_calibrated(host, info["latency_ms"])
            _note_mirror_ok(host, info["bytes"], info["elapsed_body"], latency_ms=info["latency_ms"])
        elif status in (403, 412):
            forbidden_hosts.append(host)
        else:
            transport_or_5xx_hosts.append(host)

    for host in transport_or_5xx_hosts:
        _note_mirror_bad(host)

    has_rewritten_ok = bool(rewritten_ok_hosts)
    if has_rewritten_ok:
        for host in forbidden_hosts:
            _note_mirror_bad(host)

    return results


async def _run_background_probe(
    sample_url: str | None,
    proxy_url: str | None,
    *,
    extra_urls: Sequence[str] | None = None,
) -> None:
    global _last_probe_at
    try:
        if extra_urls:
            results = await probe_dash_pools(sample_url, extra_urls=extra_urls, proxy_url=proxy_url)
        else:
            results = await probe_dash_pools(sample_url, proxy_url=proxy_url)
        has_ok = any(
            r.get("status") in (200, 206) and r.get("bytes", 0) > 0 and not r.get("error") for r in results.values()
        )
        if not has_ok:
            _last_probe_at = time.monotonic() - _PROBE_COOLDOWN_SEC + _PROBE_RETRY_COOLDOWN_SEC
    except asyncio.CancelledError:
        raise
    except Exception:
        _last_probe_at = time.monotonic() - _PROBE_COOLDOWN_SEC + _PROBE_RETRY_COOLDOWN_SEC


def is_dash_probe_eligible(proxy_url: str | None = None) -> bool:
    """Return True when a background DASH calibration probe could be scheduled."""
    if _get_dash_cdn_region() != "auto":
        return False

    norm_proxy = proxy_url or None
    if _probe_task is not None and not _probe_task.done():
        return norm_proxy != _last_probe_proxy

    if _last_probe_proxy is not UNSET_PROXY and norm_proxy == _last_probe_proxy:
        if _last_probe_at > 0 and (time.monotonic() - _last_probe_at) < _PROBE_COOLDOWN_SEC:
            return False

    return True


def maybe_schedule_dash_probe(
    sample_url: str | None,
    proxy_url: str | None = None,
    *,
    extra_urls: Sequence[str] | None = None,
) -> asyncio.Task | None:
    """Schedule a coalesced background calibration probe when cdn_region == 'auto'."""
    global _probe_task, _last_probe_at, _last_probe_proxy

    if _get_dash_cdn_region() != "auto":
        return None

    norm_proxy = proxy_url or None
    now = time.monotonic()

    if _probe_task is not None and not _probe_task.done():
        if norm_proxy == _last_probe_proxy:
            return _probe_task
    elif _last_probe_proxy is not UNSET_PROXY and norm_proxy == _last_probe_proxy:
        if _last_probe_at > 0 and (now - _last_probe_at) < _PROBE_COOLDOWN_SEC:
            return None

    valid_sample = sample_url if _is_valid_probe_sample(sample_url) else None
    valid_extras = tuple(url for _, url in _pick_extra_probe_urls(extra_urls))
    if valid_sample is None and not valid_extras:
        return None

    if _probe_task is not None and not _probe_task.done():
        _probe_task.cancel()
        _probe_task = None

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    _last_probe_proxy = norm_proxy
    _last_probe_at = now
    task = loop.create_task(_run_background_probe(valid_sample, norm_proxy, extra_urls=valid_extras))
    _probe_task = task

    def _on_done(done_task: asyncio.Task) -> None:
        global _probe_task
        if _probe_task is done_task:
            _probe_task = None
        if not done_task.cancelled():
            done_task.exception()

    task.add_done_callback(_on_done)
    return task
