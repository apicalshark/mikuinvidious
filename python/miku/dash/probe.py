# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Self-calibrating pool-aware DASH CDN prober."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from urllib.parse import urlparse, urlunparse

from miku.core.dns_cache import pinned_dns_context
from miku.dash.common import (
    _DASH_CDN_PRESETS,
    _build_dash_cdn_headers,
    _dash_host_pool,
    _get_dash_cdn_region,
    _get_dash_cdn_tiers,
    _is_dead_dash_url,
    _is_host_locked_url,
    _is_mcdn_url,
    _is_rewritable_bilivideo_host,
    _is_safe_dash_url_async,
    _note_mirror_bad,
    _note_mirror_calibrated,
    _note_mirror_ok,
    _resolve_safe_dash_ips,
)
from miku.dash.fetch import _playurl_url_expiry
from miku.media.stream import CdnConnectError, CdnConnection, CdnProtocolError, CdnTimeoutError

_PROBE_RANGE_BYTES = 262144
_PROBE_TIMEOUT_SEC = 2.5
_PROBE_CONCURRENCY = 4
_PROBE_COOLDOWN_SEC = 1800.0
_PROBE_RETRY_COOLDOWN_SEC = 60.0

_UNSET_PROXY = object()
_probe_task: asyncio.Task | None = None
_last_probe_at: float = 0.0
_last_probe_proxy: object = _UNSET_PROXY


def reset_probe_state() -> None:
    global _probe_task, _last_probe_at, _last_probe_proxy
    if _probe_task is not None and not _probe_task.done():
        _probe_task.cancel()
    _probe_task = None
    _last_probe_at = 0.0
    _last_probe_proxy = _UNSET_PROXY


def _is_valid_probe_sample(sample_url: str | None) -> bool:
    if not sample_url or not isinstance(sample_url, str):
        return False
    if _is_mcdn_url(sample_url) or _is_host_locked_url(sample_url):
        return False
    try:
        parsed = urlparse(sample_url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not _is_rewritable_bilivideo_host(host):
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
        if not _is_rewritable_bilivideo_host(host):
            continue
        pool = _dash_host_pool(host)
        if not pool or pool in seen_pools:
            continue
        seen_pools.add(pool)
        reps.append(host)
    return reps


_DEFAULT_IS_SAFE_DASH_URL_ASYNC = _is_safe_dash_url_async


async def _resolve_probe_url_ips(url: str) -> tuple[bool, str | None, tuple[str, ...] | None]:
    if _is_safe_dash_url_async is _DEFAULT_IS_SAFE_DASH_URL_ASYNC:
        resolved = await _resolve_safe_dash_ips(url)
        if resolved is None:
            return False, None, None
        return True, resolved[0], resolved[1]
    return bool(await _is_safe_dash_url_async(url)), None, None


async def _probe_single_host(
    host: str,
    parsed_sample,
    base_headers: dict,
    proxy_url: str,
    range_bytes: int,
    timeout: float,
    sem: asyncio.Semaphore,
) -> tuple[str, dict]:
    probe_url = urlunparse(parsed_sample._replace(netloc=host))
    if _is_dead_dash_url(probe_url):
        return host, {"skipped": True}
    ok, pinned_host, pinned_ips = await _resolve_probe_url_ips(probe_url)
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
                total_bytes = 0
                async for chunk in conn.iter_chunks():
                    total_bytes += len(chunk)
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
                try:
                    await conn.close()
                except Exception:
                    pass


async def probe_dash_pools(
    sample_url: str,
    *,
    proxy_url: str | None = None,
    hosts: Sequence[str] | None = None,
    range_bytes: int = _PROBE_RANGE_BYTES,
    timeout: float = _PROBE_TIMEOUT_SEC,
    concurrency: int = _PROBE_CONCURRENCY,
) -> dict[str, dict]:
    """Probe one representative host per CDN pool and feed calibrated scores."""
    if not _is_valid_probe_sample(sample_url):
        return {}
    parsed = urlparse(sample_url)
    sample_host = (parsed.hostname or "").lower()
    reps = _pick_pool_representatives(sample_url, hosts=hosts)
    if not reps:
        return {}

    headers = await _build_dash_cdn_headers()
    sem = asyncio.Semaphore(max(1, int(concurrency)))
    raw_results = await asyncio.gather(
        *(_probe_single_host(host, parsed, headers, proxy_url or "", range_bytes, timeout, sem) for host in reps)
    )

    results: dict[str, dict] = {}
    ok_hosts: list[str] = []
    forbidden_hosts: list[str] = []
    transport_or_5xx_hosts: list[str] = []

    for host, info in raw_results:
        if info.get("skipped"):
            continue
        results[host] = info
        status = info.get("status")
        if status in (200, 206) and info.get("bytes", 0) > 0:
            ok_hosts.append(host)
            _note_mirror_calibrated(host, info["latency_ms"])
            _note_mirror_ok(host, info["bytes"], info["elapsed_body"], latency_ms=info["latency_ms"])
        elif status in (403, 412):
            forbidden_hosts.append(host)
        else:
            transport_or_5xx_hosts.append(host)

    for host in transport_or_5xx_hosts:
        _note_mirror_bad(host)

    has_rewritten_ok = any(h != sample_host for h in ok_hosts)
    if has_rewritten_ok or len(ok_hosts) >= 2:
        for host in forbidden_hosts:
            _note_mirror_bad(host)

    return results


async def _run_background_probe(sample_url: str, proxy_url: str | None) -> None:
    global _last_probe_at
    try:
        results = await probe_dash_pools(sample_url, proxy_url=proxy_url)
        has_ok = any(r.get("status") in (200, 206) and r.get("bytes", 0) > 0 for r in results.values())
        if not has_ok:
            _last_probe_at = time.monotonic() - _PROBE_COOLDOWN_SEC + _PROBE_RETRY_COOLDOWN_SEC
    except asyncio.CancelledError:
        raise
    except Exception:
        _last_probe_at = time.monotonic() - _PROBE_COOLDOWN_SEC + _PROBE_RETRY_COOLDOWN_SEC


def maybe_schedule_dash_probe(sample_url: str, proxy_url: str | None = None) -> asyncio.Task | None:
    """Schedule a coalesced background calibration probe when cdn_region == 'auto'."""
    global _probe_task, _last_probe_at, _last_probe_proxy

    if _get_dash_cdn_region() != "auto":
        return None
    if not _is_valid_probe_sample(sample_url):
        return None

    norm_proxy = proxy_url or None
    now = time.monotonic()

    if _probe_task is not None and not _probe_task.done():
        if norm_proxy == _last_probe_proxy:
            return _probe_task
        _probe_task.cancel()
        _probe_task = None

    if _last_probe_proxy is not _UNSET_PROXY and norm_proxy == _last_probe_proxy:
        if _last_probe_at > 0 and (now - _last_probe_at) < _PROBE_COOLDOWN_SEC:
            return None

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    _last_probe_proxy = norm_proxy
    _last_probe_at = now
    task = loop.create_task(_run_background_probe(sample_url, norm_proxy))
    _probe_task = task

    def _on_done(done_task: asyncio.Task) -> None:
        global _probe_task
        if _probe_task is done_task:
            _probe_task = None
        if not done_task.cancelled():
            done_task.exception()

    task.add_done_callback(_on_done)
    return task
