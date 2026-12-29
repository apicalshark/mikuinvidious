# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlparse

from quart import Response, request

from miku.core.dns_cache import get_pinned_ips
from miku.core.fingerprints import apply_forwarded_client_headers
from miku.core.ip_slots import PerIpSlotLimiter
from miku.core.rate_limit import get_client_ip, ip_family_key, rate_limits
from miku.core.url_signing import verify_dash_track_sig
from miku.dash.common import (
    _CONTENT_RANGE_RE,
    _HOST_LOCK_MIN_REWRITE_403,
    _MIRROR_403_COOLDOWN,
    _SAME_MIRROR_MAX_RESUMES,
    DASH_ATTEMPT_TIMEOUT,
    DASH_BODY_FLOOR_KBPS,
    DASH_BODY_GRACE,
    DASH_BODY_IDLE_TIMEOUT,
    DASH_MAX_CONCURRENT_PER_IP,
    DASH_MAX_FRAGMENT_BYTES,
    DASH_PLAYBACK_ATTEMPT_TIMEOUT,
    DASH_PLAYBACK_MIN_MIRRORS,
    DASH_PLAYBACK_MIRROR_BUDGET,
    _build_dash_cdn_headers,
    _dash_host_pool,
    _expected_resume_start,
    _get_dash_cdn_config_snapshot,
    _get_dash_cdn_region,
    _get_dash_cdn_tiers,
    _get_dash_hedge_delay,
    _get_dash_overlap_verify_bytes,
    _get_dash_warmup_enabled,
    _host_lock_key,
    _interleave_by_pool,
    _is_dead_dash_url,
    _is_host_lock_key_active,
    _is_safe_dash_url,
    _is_safe_dash_url_async,
    _is_tier1_direct_dash_url,
    _is_tier2_dash_url,
    _is_valid_vid,
    _mirror_range_shy_at,
    _note_host_locked,
    _note_mirror_bad,
    _note_mirror_latency,
    _note_mirror_ok,
    _note_mirror_range_shy,
    _order_urls_by_health,
    _parse_416_total,
    _parse_bounded_dash_range,
    _parse_byte_range,
    _parse_content_range_full,
    _pick_stable_dash_url,
    _resolve_safe_dash_ips,
    _shard_dash_urls,
    _shift_dash_range,
    _shift_dash_range_with_overlap,
    _synthesize_dash_mirrors,
    dash_proxy_bp,
)
from miku.dash.fetch import (
    _CompiledDashEntry,
    _dash_cache_key,
    _dash_mem_get_entry_for_data,
    _load_dash_data,
    _lookup_track,
    _playurl_url_expiry,
    _refresh_dash_data,
    has_valid_dash_tracks,
)
from miku.dash.probe import (
    _is_valid_extra_probe_url,
    _is_valid_probe_sample,
    is_dash_probe_eligible,
    maybe_schedule_dash_probe,
)
from miku.dash.warmup import dash_warmup_cache, schedule_next_segment_prefetch
from miku.media.cdn import is_mcdn_url, is_rewritable_bilivideo_host
from miku.media.stream import (
    CdnConnectError,
    CdnConnection,
    CdnKeepAlivePool,
    CdnProtocolError,
    CdnTimeoutError,
    cdn_conn_is_live,
    discard_close_tasks,
    finalize_stream_generator,
    origin_pool_key,
    quiet_close_conn,
    schedule_discarded_conn_close,
    url_request_path,
)
from miku.state import UPSTREAM_RESPONSE_BLACKLIST, Network, TicketManager


def _extract_dash_track_urls(track: dict) -> tuple[str | None, list[str]]:
    primary = track.get("base_url") or track.get("baseUrl")
    if not isinstance(primary, str) or not primary:
        primary = None
    backups = track.get("backup_url") or track.get("backupUrl") or []
    if isinstance(backups, str):
        backups = [backups]
    if not isinstance(backups, list):
        backups = []
    backup_list = [u for u in backups if isinstance(u, str) and u]
    return primary, backup_list


def _resolve_dash_raw_urls_and_seed(track: dict) -> tuple[list[str], str | None]:
    primary, backups = _extract_dash_track_urls(track)
    raw_urls: list[str] = []
    stable = _pick_stable_dash_url(primary, backups)
    if stable:
        raw_urls.append(stable)
    for url in [primary, *backups]:
        if isinstance(url, str) and url and url not in raw_urls:
            raw_urls.append(url)
    seed_url = next(
        (
            u
            for u in raw_urls
            if is_rewritable_bilivideo_host(urlparse(u).hostname)
            and not is_mcdn_url(u)
            and not _is_dead_dash_url(u)
            and _is_safe_dash_url(u)
        ),
        None,
    )
    return raw_urls, seed_url


def _dash_upstream_urls(track: dict) -> frozenset[str]:
    primary, backups = _extract_dash_track_urls(track)
    return frozenset([primary, *backups] if primary else backups)


def _has_safe_dash_candidate_url(track: dict) -> bool:
    raw_urls, seed_url = _resolve_dash_raw_urls_and_seed(track)
    for url in raw_urls:
        if isinstance(url, str) and url and _is_safe_dash_url(url):
            return True
    if seed_url:
        tier1_syn, tier2_syn = _synthesize_dash_mirrors(seed_url)
        for url in (*tier1_syn, *tier2_syn):
            if isinstance(url, str) and url and _is_safe_dash_url(url):
                return True
    return False


def _dash_candidate_urls(track: dict) -> list:
    """Primary + backup + sharded Tier 1/Tier 2 CDN URLs for a DASH track.

    Bilibili serves every track from ``base_url`` with 2-3 mirrors in
    ``backup_url``. We expand rewritable ``bilivideo`` tracks with verified
    Tier 1 overseas/HK mirrors (sharded deterministically per track path so
    video/audio/concurrent tracks spread load while keeping keep-alive sockets
    hot) and Tier 2 mainland fallbacks behind Akamai. M-CDN (PCDN) edges stay
    last-resort.
    """
    raw_urls, seed_url = _resolve_dash_raw_urls_and_seed(track)
    tier1_syn, tier2_syn = _synthesize_dash_mirrors(seed_url) if seed_url else ([], [])
    region = _get_dash_cdn_region()
    _, tier2_hosts = _get_dash_cdn_tiers()
    tier2_host_set = frozenset(tier2_hosts)

    tier1_direct, tier1_other, tier2_urls, dead_urls, mcdn_urls = [], [], [], [], []
    seen = set()
    raw_direct_set = set()
    for url in raw_urls:
        if (
            isinstance(url, str)
            and url
            and _is_tier1_direct_dash_url(url, region=region)
            and not is_mcdn_url(url)
            and not _is_dead_dash_url(url)
        ):
            raw_direct_set.add(url)
    for url in [*raw_urls, *tier1_syn, *tier2_syn]:
        if not isinstance(url, str) or not url or url in seen or not _is_safe_dash_url(url):
            continue
        seen.add(url)
        if is_mcdn_url(url):
            mcdn_urls.append(url)
        elif _is_dead_dash_url(url):
            dead_urls.append(url)
        elif _is_tier2_dash_url(url, tier2_hosts=tier2_host_set):
            tier2_urls.append(url)
        elif _is_tier1_direct_dash_url(url, region=region):
            tier1_direct.append(url)
        else:
            tier1_other.append(url)

    if len(tier1_direct) > 1:
        pool_counts: dict[str, int] = {}
        capped_direct: list[str] = []
        for u in tier1_direct:
            pool = _dash_host_pool(urlparse(u).hostname)
            if u not in raw_direct_set and pool_counts.get(pool, 0) >= 2:
                continue
            pool_counts[pool] = pool_counts.get(pool, 0) + 1
            capped_direct.append(u)
        tier1_direct = _interleave_by_pool(capped_direct)
    if seed_url and len(tier1_direct) > 1:
        tier1_direct = _shard_dash_urls(tier1_direct, seed_url)
    if len(tier2_urls) > 1:
        tier2_urls = _interleave_by_pool(tier2_urls)

    return [*tier1_direct, *tier1_other, *tier2_urls, *dead_urls, *mcdn_urls]


@dataclass(slots=True, frozen=True)
class _StaticCandidatePlan:
    config_key: tuple[str, tuple[str, ...]]
    host_lock_key: str
    host_locked: bool
    upstream_urls: frozenset[str]
    candidate_pairs: tuple[tuple[str, str], ...]
    url_hosts: dict[str, str]


_DEFAULT_LOOKUP_TRACK = _lookup_track
_DEFAULT_DASH_CANDIDATE_URLS = _dash_candidate_urls


def _find_track_host_lock_key(track: dict) -> str:
    _, seed_url = _resolve_dash_raw_urls_and_seed(track)
    return _host_lock_key(seed_url) if seed_url else ""


def _build_static_candidate_plan(
    track: dict,
    *,
    config_key: tuple[str, tuple[str, ...]],
) -> _StaticCandidatePlan:
    upstream_urls = _dash_upstream_urls(track)
    candidates = _dash_candidate_urls(track)
    candidate_pairs = tuple((u, urlparse(u).hostname or "") for u in candidates)
    url_hosts = dict(candidate_pairs)
    lock_key = _find_track_host_lock_key(track)
    return _StaticCandidatePlan(
        config_key=config_key,
        host_lock_key=lock_key,
        host_locked=_is_host_lock_key_active(lock_key),
        upstream_urls=upstream_urls,
        candidate_pairs=candidate_pairs,
        url_hosts=url_hosts,
    )


def _get_or_build_candidate_plan(
    entry: _CompiledDashEntry,
    media_type: str,
    qn: int,
    cid: int,
    track: dict,
) -> _StaticCandidatePlan:
    plan_key = (media_type, str(qn), str(cid))
    config_key = _get_dash_cdn_config_snapshot()
    cached = entry.candidate_plans.get(plan_key)
    if (
        isinstance(cached, _StaticCandidatePlan)
        and cached.config_key == config_key
        and _is_host_lock_key_active(cached.host_lock_key) == cached.host_locked
    ):
        return cached
    plan = _build_static_candidate_plan(track, config_key=config_key)
    entry.candidate_plans[plan_key] = plan
    return plan


def _prepare_dash_candidates(
    track: dict,
    *,
    compiled_entry: _CompiledDashEntry | None = None,
    media_type: str | None = None,
    qn: int | None = None,
    cid: int | None = None,
    range_start: int | None = None,
) -> tuple[list[str], frozenset[str], dict[str, str] | None]:
    """Resolve and health-order DASH candidate URLs, optionally partitioning range-shy mirrors."""
    plan: _StaticCandidatePlan | None = None
    if (
        compiled_entry is not None
        and media_type is not None
        and qn is not None
        and cid is not None
        and _dash_candidate_urls is _DEFAULT_DASH_CANDIDATE_URLS
    ):
        plan = _get_or_build_candidate_plan(compiled_entry, media_type, qn, cid, track)
        upstream_urls = plan.upstream_urls
        if not plan.candidate_pairs:
            return [], upstream_urls, plan.url_hosts
        ordered_candidates = _order_urls_by_health(plan.candidate_pairs)
        url_hosts: dict[str, str] | None = plan.url_hosts
    else:
        upstream_urls = _dash_upstream_urls(track)
        raw_candidates = _dash_candidate_urls(track)
        if not raw_candidates:
            return [], upstream_urls, None
        ordered_candidates = _order_urls_by_health(raw_candidates)
        url_hosts = None

    has_pairs = bool(ordered_candidates and isinstance(ordered_candidates[0], tuple))
    if range_start is None:
        urls = [u for u, _ in ordered_candidates] if has_pairs else list(ordered_candidates)
        return urls, upstream_urls, url_hosts

    non_shy: list[str] = []
    shy: list[str] = []
    if has_pairs:
        for u, cand_host in ordered_candidates:
            if _mirror_range_shy_at(cand_host, range_start):
                shy.append(u)
            else:
                non_shy.append(u)
    else:
        for u in ordered_candidates:
            if _mirror_range_shy_at(urlparse(u).hostname or "", range_start):
                shy.append(u)
            else:
                non_shy.append(u)
    return non_shy + shy, upstream_urls, url_hosts


# ---------------------------------------------------------------------------
# Playback keep-alive pool
# ---------------------------------------------------------------------------
#
# Every fragment is its own HTTP request, and each one used to open a fresh
# TCP+TLS connection to the same CDN edge: measured 45-51 ms of connect on a
# 256 KiB fragment whose body moved in 44 ms, so roughly 70% of the upstream
# time was connection setup. Banking the socket after an exactly-consumed
# length-framed body — the same rule the download path uses — makes the next
# fragment of the rendition skip the handshake and the slow-start ramp.
#
# Keyed by (proxy, url): all fragments of one rendition share the same signed
# URL, and ``send_request`` always reuses the path the connection was built
# with, so the key must pin the full URL. Bookkeeping is synchronous (single
# event-loop thread, like ``dns_cache``); only the close() calls are awaited.
#
# A stale socket is never fatal: the write may be accepted and then fail on
# the response read, which the caller treats as a failed reuse and retries
# with a fresh connection (mirror health is untouched — a closed idle socket
# says nothing about the edge).

_POOL_MAX_PER_ORIGIN = 4
_POOL_MAX_IDLE = 32
_POOL_IDLE_TTL = 30.0

playback_pool = CdnKeepAlivePool(
    key_fn=origin_pool_key,
    max_per_key=_POOL_MAX_PER_ORIGIN,
    max_total=_POOL_MAX_IDLE,
    ttl=_POOL_IDLE_TTL,
)


def _unwrap_dash_conn(conn):
    if isinstance(conn, _PeekedDashConn):
        return conn._conn
    return conn


def _dash_conn_bankable(conn, resp_headers, served: int) -> bool:
    """True when *conn* sits exactly at the next request boundary.

    Same bar as the download path: a ``206`` whose body was length-framed and
    consumed in full on this very connection. Salvaged bodies
    (``_ResumedDashConn``) can leave queued bytes behind, close-delimited
    bodies end at EOF, and a ``Connection: close`` response ends the socket —
    none of them can host another request.
    """
    if resp_headers is None or resp_headers.status_code != 206:
        return False
    if isinstance(conn, _PeekedDashConn):
        if conn._prefix:
            return False
        conn = conn._conn
    if isinstance(conn, _ResumedDashConn):
        return False
    if not cdn_conn_is_live(conn):
        return False
    http_version = (getattr(resp_headers, "http_version", "") or "").upper()
    if http_version and http_version != "HTTP/1.1":
        return False
    headers = resp_headers.headers or {}
    if any(str(k).lower() == "transfer-encoding" for k in headers):
        return False
    conn_tokens = {tok.strip().lower() for tok in str(headers.get("connection") or "").split(",") if tok.strip()}
    if "close" in conn_tokens:
        return False
    try:
        announced = int(str(headers.get("content-length") or "").strip())
    except TypeError, ValueError:
        return False
    return announced == served


_DEFAULT_IS_SAFE_DASH_URL_ASYNC = _is_safe_dash_url_async


async def _fetch_dash_attempt(url: str, headers: dict, proxy_url: str, timeout: float = DASH_ATTEMPT_TIMEOUT):
    """Connect + request + read headers for one candidate URL.

    Bounded by ``timeout`` so a stalled edge fails fast and
    the caller can try the next mirror. Returns ``(conn, resp_headers)``;
    the caller owns ``conn.close()``. Raises ``TimeoutError`` on stall
    (closed connection included) and propagates other errors.
    """
    if proxy_url:
        if _is_safe_dash_url_async is _DEFAULT_IS_SAFE_DASH_URL_ASYNC:
            resolved = await _resolve_safe_dash_ips(url, proxy_url=proxy_url)
            if resolved is None:
                raise CdnConnectError("Unsafe DASH target URL")
        pinned_ips = None
    else:
        pinned_ips = get_pinned_ips(urlparse(url).hostname)
        if pinned_ips is None and _is_safe_dash_url_async is _DEFAULT_IS_SAFE_DASH_URL_ASYNC:
            resolved = await _resolve_safe_dash_ips(url, proxy_url=None)
            if resolved is None or not resolved[1]:
                raise CdnConnectError("Unsafe DASH target URL")
            pinned_ips = resolved[1]
    conn = CdnConnection(
        url,
        headers=headers,
        proxy_url=proxy_url,
        connect_timeout=timeout,
        pinned_ips=pinned_ips,
    )
    try:
        async with asyncio.timeout(timeout):
            resp_headers = await _dash_handshake(conn)
        return conn, resp_headers
    except BaseException:
        schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
        raise


async def _dash_handshake(conn: CdnConnection):
    """One connect + request + header-read sequence (deadline applied by caller)."""
    await conn.connect()
    await conn.send_request()
    return await conn.read_response_headers()


async def _refresh_dash_ticket(headers: dict) -> dict:
    """Refresh the bili ticket after a 403-class response. Returns updated headers."""
    return await TicketManager.refresh_cdn_headers(headers, copy=True)


class _DashUpstreamError(Exception):
    """All candidate mirrors failed for a DASH track.

    ``forbidden`` is True when at least one mirror answered 403/412/514
    (signature/risk-control rejection — the URL set itself is likely dead,
    not just a sick edge, so callers may try a fresh playurl instead of
    merely another mirror).
    """

    def __init__(self, message="", *, forbidden=False, all_unsafe=False):
        super().__init__(message)
        self.forbidden = forbidden
        self.all_unsafe = all_unsafe


def _dash_response_lengths(resp_headers) -> tuple[str | None, str | None]:
    """Derive guaranteed ``(Content-Length, Content-Range)`` for a track response.

    dash.js measures throughput and drives its ABR/abandon decisions from XHR
    progress events. When the response carries no computable length
    (``lengthComputable`` false), ``bytesTotal`` stays NaN, the
    abandon-requests rule can never trigger, and a slow fragment hangs until
    the XHR timeout fires as "Request timeout: non-computable download size"
    (dash.js#4716) with ABR stuck on the top rendition.

    Returns ``(content_length, content_range)`` with ``content_range`` None
    for ``200`` responses. Returns ``(None, None)`` when a ``200``/``206``
    response cannot provide computable lengths (missing/invalid headers) —
    the caller must treat that mirror as unusable and try the next one
    instead of serving a lengthless stream. Error statuses also return
    ``(None, None)`` (lengths irrelevant there).
    """
    status = resp_headers.status_code
    if status not in (200, 206):
        return None, None
    headers = resp_headers.headers or {}

    cl: int | None = None
    cl_raw = headers.get("content-length")
    if cl_raw is not None:
        try:
            cl = int(str(cl_raw).strip())
        except TypeError, ValueError:
            cl = None
        if cl is not None and cl < 0:
            cl = None

    content_range: str | None = None
    if status == 206:
        cr_raw = (headers.get("content-range") or "").strip()
        m = _CONTENT_RANGE_RE.match(cr_raw)
        if not m:
            return None, None
        try:
            start, end = int(m.group(1)), int(m.group(2))
        except ValueError:
            return None, None
        if end < start:
            return None, None
        total = m.group(3) or "*"
        content_range = f"bytes {start}-{end}/{total}"
        # A 206 length must equal the range span; prefer the range-derived
        # value so a mismatched/odd upstream Content-Length cannot desync
        # the byte count dash.js expects.
        cl = end - start + 1

    if cl is None:
        return None, None
    return str(cl), content_range


class _SlowDashBody(Exception):
    """Upstream body trickling below the watchdog floor (retryable on next mirror)."""


async def _yield_dash_body(conn, floor_watchdog: bool = True):
    """Yield upstream body chunks with a throughput watchdog.

    Past ``DASH_BODY_GRACE`` seconds, a cumulative average under
    ``DASH_BODY_FLOOR_KBPS`` raises ``_SlowDashBody`` so the caller retries the
    remaining Range on the next mirror instead of tarpitting until dash.js
    abandons the request. Small (sidx/init) responses finish inside the grace
    period and never trip.

    Separately, no bytes at all for ``DASH_BODY_IDLE_TIMEOUT`` raises too: a
    wedged edge that idles (then dribbles) is invisible to the cumulative
    average until far too late.

    ``floor_watchdog=False`` disables the speed trip (keeps the idle trip).
    Slow is not failure: like Bilibili's own player (backup URLs only on
    failure), the playback proxy must not switch mirrors merely because an
    edge is slow — dash.js owns slowness (abandon + ABR). Speed trips stay on
    for downloads, where no client exists to catch them.
    """
    got = 0
    t0 = time.monotonic()
    resumed = isinstance(conn, _ResumedDashConn)
    if resumed and conn._prefix:
        prefix = conn._prefix
        conn._prefix = b""
        if conn._limit is not None:
            if conn._limit <= 0:
                return
            if len(prefix) > conn._limit:
                prefix = prefix[: conn._limit]
            conn._limit -= len(prefix)
        if prefix:
            got += len(prefix)
            yield prefix
        if conn._limit is not None and conn._limit <= 0:
            return
    raw_conn = conn._conn if resumed else conn
    iterator = conn._iterator if (resumed and conn._iterator is not None) else raw_conn.iter_chunks()
    while True:
        try:
            async with asyncio.timeout(DASH_BODY_IDLE_TIMEOUT):
                chunk = await iterator.__anext__()
        except StopAsyncIteration:
            return
        except TimeoutError as e:
            raise _SlowDashBody(f"no data for {DASH_BODY_IDLE_TIMEOUT:.0f}s (idle stall)") from e
        got += len(chunk)
        el = time.monotonic() - t0
        if floor_watchdog and el > DASH_BODY_GRACE and got / el < DASH_BODY_FLOOR_KBPS * 1024:
            raise _SlowDashBody(f"{got / el / 1024:.0f} KB/s < {DASH_BODY_FLOOR_KBPS} KB/s after {el:.1f}s")
        if resumed:
            if conn._skip > 0:
                if len(chunk) <= conn._skip:
                    conn._skip -= len(chunk)
                    continue
                chunk = chunk[conn._skip :]
                conn._skip = 0
            if conn._limit is not None:
                if conn._limit <= 0:
                    return
                if len(chunk) > conn._limit:
                    chunk = chunk[: conn._limit]
                conn._limit -= len(chunk)
                yield chunk
                if conn._limit <= 0:
                    return
                continue
        yield chunk


class _PeekedDashConn:
    def __init__(self, conn, prefix: bytes, iterator):
        self._conn = conn
        self._prefix = bytes(prefix) if prefix else b""
        self._iterator = iterator

    @property
    def _writer(self):
        return getattr(self._conn, "_writer", None)

    async def iter_chunks(self):
        if self._prefix:
            chunk = self._prefix
            self._prefix = b""
            yield chunk
        source = self._iterator
        self._iterator = None
        if source is not None:
            async for chunk in source:
                yield chunk

    async def close(self):
        self._prefix = b""
        self._iterator = None
        try:
            await self._conn.close()
        except Exception:
            pass


class _ResumedDashConn:
    """Wrap a mirror that did not resume contiguously (Range ignored / offset).

    Skips ``skip`` prefix bytes of the upstream body and caps output at
    ``limit`` bytes so the byte sequence stays contiguous with what was
    already sent downstream (downstream headers were emitted from the first
    mirror and cannot change). ``limit`` None means unbounded.
    """

    def __init__(self, conn, skip: int, limit: int | None, prefix: bytes = b"", iterator=None):
        self._conn = conn
        self._skip = max(int(skip or 0), 0)
        self._limit = limit
        self._prefix = bytes(prefix) if prefix else b""
        self._iterator = iterator

    async def iter_chunks(self):
        skip = self._skip
        limit = self._limit
        if self._prefix:
            chunk = self._prefix
            self._prefix = b""
            if limit is not None:
                if limit <= 0:
                    return
                if len(chunk) > limit:
                    chunk = chunk[:limit]
                limit -= len(chunk)
                yield chunk
                if limit <= 0:
                    return
            else:
                yield chunk
        source = self._iterator if self._iterator is not None else self._conn.iter_chunks()
        async for chunk in source:
            if skip > 0:
                if len(chunk) <= skip:
                    skip -= len(chunk)
                    continue
                chunk = chunk[skip:]
                skip = 0
            if limit is not None:
                if limit <= 0:
                    break
                if len(chunk) > limit:
                    chunk = chunk[:limit]
                limit -= len(chunk)
                yield chunk
                if limit <= 0:
                    break
            else:
                yield chunk

    async def close(self):
        try:
            await self._conn.close()
        except Exception:
            pass


_DASH_SALVAGE_MAX_DISCARD_BYTES = 8 * 1024 * 1024


_DASH_EAGER_SSRF_LIMIT = 6


async def _filter_eager_safe_dash_urls(
    urls: list[str],
    *,
    upstream_urls: frozenset[str] = frozenset(),
    limit: int = _DASH_EAGER_SSRF_LIMIT,
    check_url=None,
) -> tuple[list[str], set[str]]:
    """SSRF-check only the leading candidates (plus raw upstream URLs) upfront.

    Checking dozens of Tier 2 mainland mirrors concurrently on every cold
    fragment blocks the first request behind the slowest DNS lookup. Remaining
    candidates stay in the list and are validated lazily inside
    ``_fetch_dash_track`` if all leading mirrors fail.
    """
    checker = _is_safe_dash_url_async if check_url is None else check_url
    remaining = list(urls)
    verified_safe: set[str] = set()
    while remaining:
        batch = remaining[:limit]
        batch_set = set(batch)
        for u in remaining[limit:]:
            if u in upstream_urls and u not in batch_set:
                batch.append(u)
                batch_set.add(u)
        verdicts = await asyncio.gather(*(checker(u) for u in batch))
        rejected = {u for u, ok in zip(batch, verdicts, strict=False) if not ok}
        verified_safe.update(u for u, ok in zip(batch, verdicts, strict=False) if ok)
        if rejected:
            remaining = [u for u in remaining if u not in rejected]
        if verified_safe:
            return remaining, verified_safe
    return [], set()


async def _read_and_verify_overlap(
    conn,
    pre_skip: int,
    expected_tail: bytes,
    timeout: float,
    *,
    floor_watchdog: bool = True,
) -> tuple[bool, bytes, object | None]:
    need_overlap = len(expected_tail)
    if need_overlap <= 0:
        return True, b"", None
    skip_left = max(int(pre_skip or 0), 0)
    discard_rate_bps = (DASH_BODY_FLOOR_KBPS if floor_watchdog else 16) * 1024
    overall_budget = max(timeout, min(15.0, timeout + skip_left / discard_rate_bps))
    started = time.monotonic()
    deadline = started + overall_budget
    total_read = 0
    overlap_buf = bytearray()
    leftover = b""
    iterator = conn.iter_chunks()
    try:
        while len(overlap_buf) < need_overlap:
            remaining_overall = deadline - time.monotonic()
            if remaining_overall <= 0:
                return False, b"", None
            async with asyncio.timeout(min(timeout, remaining_overall)):
                chunk = await iterator.__anext__()
            if not chunk:
                continue
            total_read += len(chunk)
            elapsed = time.monotonic() - started
            if floor_watchdog and elapsed > DASH_BODY_GRACE and total_read / elapsed < DASH_BODY_FLOOR_KBPS * 1024:
                return False, b"", None
            if skip_left > 0:
                if len(chunk) <= skip_left:
                    skip_left -= len(chunk)
                    continue
                chunk = chunk[skip_left:]
                skip_left = 0
            want = need_overlap - len(overlap_buf)
            if len(chunk) <= want:
                overlap_buf.extend(chunk)
            else:
                overlap_buf.extend(chunk[:want])
                leftover = chunk[want:]
                break
    except StopAsyncIteration, CdnConnectError, CdnProtocolError, CdnTimeoutError, OSError, TimeoutError:
        return False, b"", None
    if len(overlap_buf) != need_overlap or bytes(overlap_buf) != expected_tail:
        return False, b"", None
    return True, leftover, iterator


async def _salvage_dash_overlap(
    conn,
    *,
    used: str,
    used_host: str,
    label: str,
    skip: int,
    limit: int | None,
    expected: int,
    verify_tail: bytes,
    verify_timeout: float,
    floor_watchdog: bool,
    salvage_log: str,
    short_overlap_log: str | None = None,
    mismatch_prefix: str = "",
) -> tuple[_ResumedDashConn | None, RuntimeError | None]:
    if verify_tail:
        if skip < len(verify_tail):
            if short_overlap_log:
                print(short_overlap_log)
            await quiet_close_conn(conn)
            return None, RuntimeError(f"resume overlap too short ({skip} bytes) on {used}")
        pre_skip = skip - len(verify_tail)
        try:
            ok, leftover, it = await _read_and_verify_overlap(
                conn,
                pre_skip,
                verify_tail,
                verify_timeout,
                floor_watchdog=floor_watchdog,
            )
        except BaseException:
            await quiet_close_conn(conn)
            raise
        if not ok:
            _note_mirror_bad(used_host)
            await quiet_close_conn(conn)
            print(
                f"[DashProxy] {label} {used_host} {mismatch_prefix}resume overlap byte mismatch "
                f"({len(verify_tail)}B at {expected}), trying next mirror"
            )
            return None, RuntimeError(f"resume overlap byte mismatch on {used}")
        return _ResumedDashConn(conn, 0, limit, prefix=leftover, iterator=it), None
    print(salvage_log)
    return _ResumedDashConn(conn, skip, limit), None


async def _failover_dash_conn(
    pending: list,
    headers: dict,
    proxy_url: str,
    label: str,
    orig_range,
    yielded: int,
    downstream_total: int | None = None,
    attempt_timeout: float | None = None,
    retry_url: str | None = None,
    retry_served: int = 0,
    retry_budget: int = 0,
    *,
    forbidden_403_hosts: set[str] | None = None,
    verified_safe_urls: set[str] | None = None,
    tail: bytes = b"",
    floor_watchdog: bool = True,
    require_full_coverage: bool = False,
):
    headers = dict(headers)
    overlap_cap = _get_dash_overlap_verify_bytes()
    verify_tail = tail[-overlap_cap:] if (yielded and tail and overlap_cap > 0) else b""
    if yielded:
        for cond_hdr in ("if-range", "if-modified-since", "if-none-match"):
            headers.pop(cond_hdr, None)
        if verify_tail:
            shifted, req_overlap = _shift_dash_range_with_overlap(orig_range, yielded, len(verify_tail))
            verify_tail = verify_tail[-req_overlap:] if req_overlap > 0 else b""
        else:
            shifted = _shift_dash_range(orig_range, yielded)
        if shifted is None:
            raise _DashUpstreamError(f"resume range exhausted after {yielded} bytes for {label}")
        headers["range"] = shifted
    expected = _expected_resume_start(orig_range, yielded) if yielded else None
    remaining = downstream_total - yielded if downstream_total is not None and yielded else None
    if remaining is not None and remaining < 0:
        remaining = 0
    verify_timeout = attempt_timeout or DASH_BODY_IDLE_TIMEOUT
    orig_pending = list(pending)
    candidates = list(pending)
    can_retry_same = (
        bool(retry_url)
        and retry_budget > 0
        and retry_served > 0
        and expected is not None
        and orig_pending
        and retry_url not in candidates
    )
    retry_added = False
    if can_retry_same and all(_mirror_range_shy_at(urlparse(u).hostname or "", expected) for u in orig_pending):
        candidates.append(retry_url)
        retry_added = True
    last_error: Exception | None = None
    seen_403_hosts = forbidden_403_hosts if forbidden_403_hosts is not None else set()
    forbidden_seen = bool(seen_403_hosts)

    def _take(used: str):
        if used in candidates:
            candidates.remove(used)
        if used in pending:
            pending.remove(used)

    while candidates:
        failed_urls: set[str] = set()
        range_shy_urls: set[str] = set()
        try:
            conn, resp_headers, used, _, _ = await _fetch_dash_track(
                candidates,
                headers,
                proxy_url,
                label,
                attempt_timeout=attempt_timeout,
                failed_urls=failed_urls,
                range_shy_urls=range_shy_urls,
                forbidden_403_hosts=seen_403_hosts,
                verified_safe_urls=verified_safe_urls,
                allow_earlier_206_start=True,
            )
        except _DashUpstreamError as exc:
            for bad_url in failed_urls:
                _take(bad_url)
            for shy_url in range_shy_urls:
                if shy_url in candidates:
                    candidates.remove(shy_url)
            if (
                can_retry_same
                and not retry_added
                and all(_mirror_range_shy_at(urlparse(u).hostname or "", expected) for u in orig_pending)
            ):
                candidates = [retry_url]
                retry_added = True
                continue
            raise exc
        for bad_url in failed_urls:
            _take(bad_url)
        for shy_url in range_shy_urls:
            if shy_url in candidates:
                candidates.remove(shy_url)
        if seen_403_hosts or resp_headers.status_code in (403, 412, 514):
            forbidden_seen = True
        if yielded:
            status = resp_headers.status_code
            used_host = urlparse(used).hostname or ""
            mismatch_log: str | None = None
            if status == 206:
                start, end, _ = _parse_content_range_full(resp_headers.headers.get("content-range"))
                required_end = (
                    expected + remaining - 1
                    if require_full_coverage and expected is not None and remaining is not None and remaining > 0
                    else None
                )
                if required_end is not None and (end is None or end < required_end):
                    print(
                        f"[DashProxy] {label} {used_host} resume range too short "
                        f"(got {start}-{end}, need through {required_end}), trying next mirror"
                    )
                    _take(used)
                    schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                    last_error = RuntimeError(f"resume range too short on {used}")
                    continue
                if expected is None or (start == expected and not verify_tail):
                    _take(used)
                    return conn, used, resp_headers
                if start is not None and end is not None and expected is not None and start < expected <= end:
                    skip = expected - start
                    if skip <= _DASH_SALVAGE_MAX_DISCARD_BYTES:
                        resumed, err = await _salvage_dash_overlap(
                            conn,
                            used=used,
                            used_host=used_host,
                            label=label,
                            skip=skip,
                            limit=remaining,
                            expected=expected,
                            verify_tail=verify_tail,
                            verify_timeout=verify_timeout,
                            floor_watchdog=floor_watchdog,
                            salvage_log=(
                                f"[DashProxy] {label} {used_host} resume overlap "
                                f"(got {start}-{end}, want {expected}, skipping {skip}), salvaging"
                            ),
                            short_overlap_log=(
                                f"[DashProxy] {label} {used_host} resume overlap too short "
                                f"(got {start}-{end}, want {len(verify_tail)}B before {expected}), trying next mirror"
                            ),
                        )
                        _take(used)
                        if resumed is not None:
                            return resumed, used, resp_headers
                        last_error = err
                        continue
                    print(
                        f"[DashProxy] {label} {used_host} resume overlap too large "
                        f"(got {start}-{end}, want {expected}, skip {skip} > {_DASH_SALVAGE_MAX_DISCARD_BYTES}), "
                        f"trying next mirror"
                    )
                    _take(used)
                    schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                    last_error = RuntimeError(f"resume overlap too large ({skip} bytes) on {used}")
                    continue
            elif status == 416:
                total = _parse_416_total(resp_headers.headers.get("content-range"))
                _take(used)
                schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                if expected is not None and total is not None and expected >= total:
                    raise _DashUpstreamError(
                        f"resume offset {expected} past EOF (total {total}) for {label}",
                    )
                if expected is not None:
                    _note_mirror_range_shy(used_host, expected)
                print(
                    f"[DashProxy] {label} {used_host} range rejected "
                    f"(want start={expected}, total={total}), trying next mirror"
                )
                last_error = RuntimeError(f"range rejected (416) on {used}")
                continue
            elif status == 200 and expected is not None:
                try:
                    total = int(str(resp_headers.headers.get("content-length") or "").strip())
                except TypeError, ValueError:
                    total = None
                if total is not None and total > expected and expected <= _DASH_SALVAGE_MAX_DISCARD_BYTES:
                    limit = total - expected if remaining is None else min(remaining, total - expected)
                    resumed, err = await _salvage_dash_overlap(
                        conn,
                        used=used,
                        used_host=used_host,
                        label=label,
                        skip=expected,
                        limit=limit,
                        expected=expected,
                        verify_tail=verify_tail,
                        verify_timeout=verify_timeout,
                        floor_watchdog=floor_watchdog,
                        salvage_log=(
                            f"[DashProxy] {label} {used_host} ignored resume Range "
                            f"(200 full body, discarding {expected} prefix), salvaging"
                        ),
                        mismatch_prefix="200 ",
                    )
                    _take(used)
                    if resumed is not None:
                        return resumed, used, resp_headers
                    last_error = err
                    continue
                if total is not None and total > expected:
                    mismatch_log = (
                        f"[DashProxy] {label} {used_host} ignored resume Range "
                        f"(200 full body, prefix {expected} > {_DASH_SALVAGE_MAX_DISCARD_BYTES}), trying next mirror"
                    )
            print(
                mismatch_log
                or (
                    f"[DashProxy] {label} {used_host} resume mismatch "
                    f"(want start={expected}, got status={status} "
                    f"range={resp_headers.headers.get('content-range')}), trying next mirror"
                )
            )
            _take(used)
            await quiet_close_conn(conn)
            last_error = RuntimeError(f"resume offset mismatch on {used}")
            continue
        _take(used)
        return conn, used, resp_headers
    raise _DashUpstreamError(
        f"all mirrors failed for {label}: {last_error}",
        forbidden=forbidden_seen or getattr(last_error, "forbidden", False),
    )


# Cross-request sick-mirror memory. Per-request failover always restarts at
# the primary, so one sick edge poisons every fragment (each burns seconds
# failing over) while the player sees only slowness. These marks make the
# *next* request start on a healthy mirror instead.
#
# Only transport health is tracked: handshake stalls, connection/protocol
# errors, mid-body cuts, slow bodies, unusable responses. 403/412/514 are
# auth-level (dead signatures — handled by the ticket/playurl refresh paths)
# and never mark a mirror sick. Success clears immediately; failures expire
# after _MIRROR_SICK_COOLDOWN so recovered edges rejoin automatically.


def _dash_206_matches_requested_range(
    content_range: str | None,
    headers: dict,
    *,
    allow_earlier_start: bool = False,
) -> bool:
    req_range = _parse_byte_range(headers.get("range"))
    if req_range is None:
        return True
    cr_start, cr_end, cr_total = _parse_content_range_full(content_range)
    if cr_start is None or cr_end is None or cr_end < cr_start:
        return False
    if cr_total is not None and cr_end >= cr_total:
        return False
    req_start, req_end = req_range
    if req_end is not None and cr_end > req_end:
        return False
    if allow_earlier_start:
        return cr_start <= req_start <= cr_end
    if cr_start != req_start:
        return False
    if req_end is not None and cr_end < req_end:
        return cr_total is not None and cr_end == cr_total - 1 and req_end >= cr_total - 1
    return True


_NON_MEDIA_EXACT_CONTENT_TYPES = frozenset(
    {
        "application/json",
        "application/problem+json",
        "application/xml",
        "application/xhtml+xml",
        "application/javascript",
        "application/x-javascript",
        "application/ecmascript",
    }
)

_ISOBMFF_BOX_TYPES = frozenset(
    {
        b"ftyp",
        b"styp",
        b"sidx",
        b"moov",
        b"moof",
        b"mdat",
        b"free",
        b"skip",
        b"emsg",
        b"prft",
        b"pdin",
        b"meta",
        b"udta",
        b"mfra",
        b"ssix",
    }
)

_MARKUP_ERROR_PREFIXES = (
    b"<!doctype",
    b"<html",
    b"<head",
    b"<body",
    b"<title",
    b"<script",
    b"<?xml",
    b"<xml",
    b"<error",
    b"<response",
)

_DASH_SNIFF_MIN_BYTES = 64
_DASH_SNIFF_SAMPLE_BYTES = 512


def _extract_media_type(headers: dict | None) -> str:
    if not headers:
        return ""
    raw = None
    for k, v in headers.items():
        if str(k).lower() == "content-type":
            raw = v
            break
    if not raw:
        return ""
    return str(raw).split(";", 1)[0].strip().lower()


def _is_non_media_content_type(headers: dict | None) -> bool:
    media_type = _extract_media_type(headers)
    if not media_type:
        return False
    if media_type.startswith(("text/", "image/", "font/")):
        return True
    return media_type in _NON_MEDIA_EXACT_CONTENT_TYPES or media_type.endswith(("+xml", "+json"))


def _is_sniffable_non_media_content_type(headers: dict | None) -> bool:
    media_type = _extract_media_type(headers)
    if not media_type:
        return False
    if media_type.startswith("text/"):
        return True
    return media_type in _NON_MEDIA_EXACT_CONTENT_TYPES or media_type.endswith(("+xml", "+json"))


def _looks_like_isobmff_box(sample: bytes) -> bool:
    if len(sample) < 8:
        return False
    box_type = sample[4:8]
    if box_type not in _ISOBMFF_BOX_TYPES:
        return False
    box_size = int.from_bytes(sample[:4], "big")
    return box_size in (0, 1) or 8 <= box_size < 0x20000000


def _is_markup_error_payload(sample: bytes) -> bool:
    if not sample:
        return False
    stripped = sample.removeprefix(b"\xef\xbb\xbf").lstrip(b" \t\r\n")
    return stripped[:32].lower().startswith(_MARKUP_ERROR_PREFIXES)


def _is_valid_utf8_prefix(sample: bytes) -> bool:
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError as exc:
        if exc.start >= len(sample) - 3 and exc.start > 0:
            try:
                sample[: exc.start].decode("utf-8")
                return True
            except UnicodeDecodeError:
                return False
        return False


def _is_non_media_payload(sample: bytes) -> bool:
    if not sample:
        return True
    if _looks_like_isobmff_box(sample):
        return False
    if _is_markup_error_payload(sample):
        return True
    for byte in sample:
        if byte == 0x7F or (byte < 0x20 and byte not in (0x09, 0x0A, 0x0D)):
            return False
    return _is_valid_utf8_prefix(sample)


async def _peek_dash_media_payload(conn, timeout: float) -> tuple[bool, bytes, object | None]:
    buf = bytearray()
    try:
        iterator = conn.iter_chunks()
        if not hasattr(iterator, "__anext__"):
            return False, b"", None
    except Exception:
        return False, b"", None
    try:
        async with asyncio.timeout(timeout):
            while len(buf) < _DASH_SNIFF_MIN_BYTES:
                try:
                    chunk = await iterator.__anext__()
                except StopAsyncIteration:
                    iterator = None
                    break
                if chunk:
                    buf.extend(chunk)
    except (
        CdnConnectError,
        CdnProtocolError,
        CdnTimeoutError,
        OSError,
        TimeoutError,
        TypeError,
        AttributeError,
    ):
        return False, b"", None
    peeked = bytes(buf)
    if _is_non_media_payload(peeked[:_DASH_SNIFF_SAMPLE_BYTES]):
        return False, b"", None
    return True, peeked, iterator


def _is_usable_dash_response(resp_headers, headers: dict, *, allow_earlier_start: bool = False) -> bool:
    if resp_headers is None:
        return False
    status = resp_headers.status_code
    if status in (200, 206) and _is_non_media_content_type(resp_headers.headers):
        return False
    if status == 200:
        content_length, _ = _dash_response_lengths(resp_headers)
        if content_length is None:
            return False
        if not allow_earlier_start and headers.get("range") and int(content_length) > DASH_MAX_FRAGMENT_BYTES:
            return False
        return True
    if status == 206:
        content_length, content_range = _dash_response_lengths(resp_headers)
        return content_length is not None and _dash_206_matches_requested_range(
            content_range,
            headers,
            allow_earlier_start=allow_earlier_start,
        )
    return status == 304 and bool(headers.get("if-modified-since") or headers.get("if-none-match"))


def _pick_hedge_candidate(
    remaining_urls: list[str],
    primary_host: str,
    seen_403_hosts: set[str],
    hedged_urls: set[str],
    verified_safe_urls: set[str] | None,
    url_hosts: Mapping[str, str] | None = None,
) -> str | None:
    primary_pool = _dash_host_pool(primary_host)
    for cand in remaining_urls:
        if cand in hedged_urls:
            continue
        if verified_safe_urls is not None and cand not in verified_safe_urls:
            continue
        cand_host = (url_hosts.get(cand) if url_hosts is not None else None) or urlparse(cand).hostname or cand
        if cand_host in seen_403_hosts or cand_host == primary_host:
            continue
        cand_pool = _dash_host_pool(cand_host)
        if primary_pool and cand_pool and cand_pool != primary_pool:
            return cand
    return None


async def _run_dash_attempt_outcome(url: str, headers: dict, proxy_url: str, timeout: float):
    attempt_started = time.monotonic()
    try:
        conn, resp_headers = await _fetch_dash_attempt(url, headers, proxy_url, timeout=timeout)
        elapsed_ms = (time.monotonic() - attempt_started) * 1000.0
        return url, conn, resp_headers, None, elapsed_ms
    except (TimeoutError, CdnConnectError, CdnProtocolError, CdnTimeoutError, OSError) as exc:
        return url, None, None, exc, 0.0


async def _collect_and_close_dash_tasks(tasks: set[asyncio.Task]) -> None:
    if not tasks:
        return
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for res in results:
        if isinstance(res, tuple) and len(res) >= 2 and res[1] is not None:
            await quiet_close_conn(res[1])


async def _cancel_and_close_dash_tasks(tasks: set[asyncio.Task]) -> None:
    for t in tasks:
        if not t.done():
            t.cancel()
    await _collect_and_close_dash_tasks(tasks)


def _schedule_cancel_and_close_dash_tasks(tasks: set[asyncio.Task]) -> None:
    if not tasks:
        return
    for t in tasks:
        if not t.done():
            t.cancel()
    cleanup = asyncio.get_running_loop().create_task(_collect_and_close_dash_tasks(set(tasks)))
    discard_close_tasks.add(cleanup)
    cleanup.add_done_callback(discard_close_tasks.discard)


async def _race_dash_pair(
    primary_url: str,
    hedge_url: str,
    headers: dict,
    proxy_url: str,
    *,
    timeout: float,
    hedge_delay: float,
    allow_earlier_206_start: bool = False,
) -> tuple[list[tuple], bool]:
    done_order: list[asyncio.Task] = []
    primary_task = asyncio.create_task(_run_dash_attempt_outcome(primary_url, headers, proxy_url, timeout))
    primary_task.add_done_callback(done_order.append)
    hedge_task: asyncio.Task | None = None
    transferred: set[asyncio.Task] = set()
    try:
        done, pending = await asyncio.wait({primary_task}, timeout=hedge_delay)
        if done:
            return [primary_task.result()], False

        hedge_task = asyncio.create_task(_run_dash_attempt_outcome(hedge_url, headers, proxy_url, timeout))
        hedge_task.add_done_callback(done_order.append)
        done, pending = await asyncio.wait({primary_task, hedge_task}, return_when=asyncio.FIRST_COMPLETED)

        ordered_done = [t for t in done_order if t in done] + [
            t for t in (primary_task, hedge_task) if t in done and t not in done_order
        ]
        non_usable: list[tuple] = []
        extra_usable: list[tuple] = []
        winner: tuple | None = None
        for task in ordered_done:
            outcome = task.result()
            if outcome[3] is None and _is_usable_dash_response(
                outcome[2],
                headers,
                allow_earlier_start=allow_earlier_206_start,
            ):
                if winner is None:
                    winner = outcome
                else:
                    extra_usable.append(outcome)
            else:
                non_usable.append(outcome)

        if winner is not None:
            if pending:
                transferred.update(pending)
                _schedule_cancel_and_close_dash_tasks(pending)
                await asyncio.sleep(0)
            return [*non_usable, winner, *extra_usable], True

        if pending:
            more_done, _ = await asyncio.wait(pending)
            for task in more_done:
                non_usable.append(task.result())
        return non_usable, True
    except BaseException:
        active = {primary_task}
        if hedge_task is not None:
            active.add(hedge_task)
        active -= transferred
        await _cancel_and_close_dash_tasks(active)
        raise


async def _fetch_dash_track(
    urls: list,
    headers: dict,
    proxy_url: str,
    label: str,
    attempt_timeout: float | None = None,
    reuse_pool=None,
    mirror_budget: float | None = None,
    *,
    failed_urls: set[str] | None = None,
    range_shy_urls: set[str] | None = None,
    forbidden_403_hosts: set[str] | None = None,
    upstream_urls: frozenset[str] | None = None,
    verified_safe_urls: set[str] | None = None,
    hedge_delay: float = 0.0,
    allow_earlier_206_start: bool = False,
    preordered: bool = False,
    url_hosts: Mapping[str, str] | None = None,
):
    ticket_refreshed = False
    last_error: Exception | None = None
    seen_403_hosts = forbidden_403_hosts if forbidden_403_hosts is not None else set()
    seen_403_pools: set[str] = {p for h in seen_403_hosts if (p := _dash_host_pool(h))}
    rewrite_403_pools: set[str] = set()
    forbidden_seen = bool(seen_403_hosts)
    hedged_used = False
    hedged_urls: set[str] = set()
    handshake_timeout = attempt_timeout or DASH_ATTEMPT_TIMEOUT
    started = time.monotonic()

    def _host_of(target_url: str) -> str:
        if url_hosts is not None:
            cached_host = url_hosts.get(target_url)
            if cached_host is not None:
                return cached_host
        return urlparse(target_url).hostname or ""

    parsed_range = _parse_byte_range(headers.get("range"))
    want = parsed_range[0] if parsed_range is not None else None
    if not preordered:
        urls = _order_urls_by_health(urls)
        if want is not None:
            urls = [u for u in urls if not _mirror_range_shy_at(_host_of(u), want)] + [
                u for u in urls if _mirror_range_shy_at(_host_of(u), want)
            ]
    tried = 0
    unsafe_rejected = 0
    deferred_eof_416: tuple | None = None
    try:
        for index, url in enumerate(urls):
            budget_spent = (
                mirror_budget is not None
                and tried >= DASH_PLAYBACK_MIN_MIRRORS
                and time.monotonic() - started >= mirror_budget
            )
            if url in hedged_urls:
                if deferred_eof_416 is not None and deferred_eof_416[2] == url:
                    if budget_spent:
                        print(
                            f"[DashProxy] {label} mirror budget {mirror_budget:.1f}s spent,"
                            f" {len(urls) - index} mirror(s) left untried"
                        )
                        break
                    eof_conn, eof_resp, eof_url = deferred_eof_416
                    deferred_eof_416 = None
                    return eof_conn, eof_resp, eof_url, None, None
                continue
            host = _host_of(url) or url
            if host in seen_403_hosts:
                if failed_urls is not None:
                    failed_urls.add(url)
                continue
            if budget_spent:
                print(
                    f"[DashProxy] {label} mirror budget {mirror_budget:.1f}s spent,"
                    f" {len(urls) - index} mirror(s) left untried"
                )
                break
            if verified_safe_urls is not None and url not in verified_safe_urls:
                if not await _is_safe_dash_url_async(url):
                    unsafe_rejected += 1
                    if failed_urls is not None:
                        failed_urls.add(url)
                    continue
                verified_safe_urls.add(url)
            tried += 1
            conn = resp_headers = None
            if reuse_pool is not None:
                reused = await reuse_pool.take(url, proxy_url)
                if reused is not None:
                    try:
                        async with asyncio.timeout(handshake_timeout):
                            resp_headers = await reused.next_request(headers, path=url_request_path(url))
                        conn = reused
                    except (CdnConnectError, CdnProtocolError, CdnTimeoutError, OSError, TimeoutError) as exc:
                        reason = str(exc) or type(exc).__name__
                        print(f"[DashProxy] {label} {host} kept-alive reuse failed ({reason}), reconnecting")
                        schedule_discarded_conn_close(asyncio.get_running_loop(), reused)
                        conn = resp_headers = None
                    except BaseException:
                        schedule_discarded_conn_close(asyncio.get_running_loop(), reused)
                        raise

            outcomes: list[tuple] = []
            hedge_url = None
            hedge_started = False
            hedge_skipped_mirror = False
            hedge_counted_in_tried = False
            if conn is not None:
                outcomes = [(url, conn, resp_headers, None, 0.0)]
            else:
                if hedge_delay > 0 and not hedged_used:
                    hedge_url = _pick_hedge_candidate(
                        urls[index + 1 :],
                        host,
                        seen_403_hosts,
                        hedged_urls,
                        verified_safe_urls,
                        url_hosts=url_hosts,
                    )
                    if hedge_url is None and verified_safe_urls is not None:
                        cand_hedge = _pick_hedge_candidate(
                            urls[index + 1 :],
                            host,
                            seen_403_hosts,
                            hedged_urls,
                            None,
                            url_hosts=url_hosts,
                        )
                        if cand_hedge is not None:
                            if await _is_safe_dash_url_async(cand_hedge):
                                verified_safe_urls.add(cand_hedge)
                                hedge_url = cand_hedge
                            else:
                                unsafe_rejected += 1
                                if failed_urls is not None:
                                    failed_urls.add(cand_hedge)
                                hedged_urls.add(cand_hedge)
                if hedge_url is not None:
                    outcomes, hedge_started = await _race_dash_pair(
                        url,
                        hedge_url,
                        headers,
                        proxy_url,
                        timeout=handshake_timeout,
                        hedge_delay=hedge_delay,
                        allow_earlier_206_start=allow_earlier_206_start,
                    )
                    if hedge_started:
                        hedge_index = urls.index(hedge_url, index + 1)
                        hedge_skipped_mirror = any(
                            u not in hedged_urls and (_host_of(u) or u) not in seen_403_hosts
                            for u in urls[index + 1 : hedge_index]
                        )
                        hedged_used = True
                        hedged_urls.add(hedge_url)
                        if not hedge_skipped_mirror:
                            tried += 1
                            hedge_counted_in_tried = True
                else:
                    outcomes = [await _run_dash_attempt_outcome(url, headers, proxy_url, handshake_timeout)]

            ticket_was_refreshed = ticket_refreshed
            prev_403_hosts = set(seen_403_hosts) if hedge_started else None
            prev_rewrite_403_pools = set(rewrite_403_pools) if hedge_started else None
            hedge_got_forbidden = False
            unclaimed_conns = {out_idx: o[1] for out_idx, o in enumerate(outcomes) if o[1] is not None}
            defer_loser_close = False

            try:
                has_usable_outcome = any(
                    o[3] is None
                    and _is_usable_dash_response(o[2], headers, allow_earlier_start=allow_earlier_206_start)
                    for o in outcomes
                )
                defer_loser_close = has_usable_outcome

                async def _close_loser(loser_conn, *, defer: bool = has_usable_outcome) -> None:
                    if defer:
                        schedule_discarded_conn_close(asyncio.get_running_loop(), loser_conn)
                    else:
                        await quiet_close_conn(loser_conn)

                for out_idx, (cand_url, cand_conn, cand_resp, cand_exc, fresh_handshake_ms) in enumerate(outcomes):
                    cand_hostname = _host_of(cand_url)
                    cand_host = cand_hostname or cand_url
                    if cand_exc is not None:
                        if isinstance(cand_exc, TimeoutError):
                            last_error = cand_exc if str(cand_exc) else TimeoutError(f"{cand_host} stalled")
                            _note_mirror_bad(cand_hostname)
                            if failed_urls is not None:
                                failed_urls.add(cand_url)
                            print(f"[DashProxy] {label} {cand_host} stalled, trying next mirror")
                        else:
                            last_error = cand_exc
                            _note_mirror_bad(cand_hostname)
                            if failed_urls is not None:
                                failed_urls.add(cand_url)
                            print(f"[DashProxy] {label} {cand_host} failed ({cand_exc}), trying next mirror")
                        continue
                    if cand_resp.status_code in [403, 412, 514, 567, 959]:
                        unclaimed_conns.pop(out_idx, None)
                        await _close_loser(cand_conn)
                        forbidden_seen = True
                        if hedge_started and cand_url == hedge_url:
                            hedge_got_forbidden = True
                        if failed_urls is not None:
                            failed_urls.add(cand_url)
                        if cand_resp.status_code == 403:
                            seen_403_hosts.add(cand_host)
                            pool = _dash_host_pool(cand_host)
                            if pool:
                                seen_403_pools.add(pool)
                            if upstream_urls is not None and cand_url not in upstream_urls:
                                if pool and pool != "akamai":
                                    rewrite_403_pools.add(pool)
                        elif cand_resp.status_code in (514, 959):
                            _note_mirror_bad(cand_host, cooldown=300.0)
                        last_error = RuntimeError(f"CDN returned {cand_resp.status_code}")
                        is_synthesized_403 = (
                            cand_resp.status_code == 403 and upstream_urls is not None and cand_url not in upstream_urls
                        )
                        has_untried_candidates = any(
                            u not in hedged_urls and (_host_of(u) or u) not in seen_403_hosts for u in urls[index + 1 :]
                        )
                        skip_ticket_refresh = is_synthesized_403 and len(seen_403_pools) < 2 and has_untried_candidates
                        if not ticket_refreshed and not has_usable_outcome and not skip_ticket_refresh:
                            headers = await _refresh_dash_ticket(headers)
                            ticket_refreshed = True
                        print(f"[DashProxy] {label} {cand_host} -> {cand_resp.status_code}, trying next mirror")
                        continue
                    if cand_resp.status_code == 416:
                        total = _parse_416_total(cand_resp.headers.get("content-range"))
                        if want is not None and total is not None and want >= total:
                            unclaimed_conns.pop(out_idx, None)
                            if has_usable_outcome:
                                await _close_loser(cand_conn)
                                continue
                            if hedge_started and hedge_skipped_mirror and cand_url == hedge_url:
                                if deferred_eof_416 is None:
                                    deferred_eof_416 = (cand_conn, cand_resp, cand_url)
                                else:
                                    await _close_loser(cand_conn)
                                continue
                            return cand_conn, cand_resp, cand_url, None, None
                        if want is not None:
                            _note_mirror_range_shy(cand_hostname, want)
                            print(
                                f"[DashProxy] {label} {cand_host} lacks range at {want} (416, total={total}), trying next mirror"
                            )
                        else:
                            print(f"[DashProxy] {label} {cand_host} -> 416, trying next mirror")
                        unclaimed_conns.pop(out_idx, None)
                        await _close_loser(cand_conn)
                        if range_shy_urls is not None:
                            range_shy_urls.add(cand_url)
                        last_error = RuntimeError(f"CDN returned 416 for {cand_url}")
                        continue
                    if cand_resp.status_code in (200, 206):
                        content_length, content_range = _dash_response_lengths(cand_resp)
                        if content_length is None:
                            unclaimed_conns.pop(out_idx, None)
                            await _close_loser(cand_conn)
                            _note_mirror_bad(cand_hostname)
                            if failed_urls is not None:
                                failed_urls.add(cand_url)
                            last_error = RuntimeError("CDN response has no computable length")
                            print(f"[DashProxy] {label} {cand_host} has no computable length, trying next mirror")
                            continue
                        if (
                            cand_resp.status_code == 200
                            and not allow_earlier_206_start
                            and headers.get("range")
                            and int(content_length) > DASH_MAX_FRAGMENT_BYTES
                        ):
                            unclaimed_conns.pop(out_idx, None)
                            await _close_loser(cand_conn)
                            _note_mirror_bad(cand_hostname)
                            if failed_urls is not None:
                                failed_urls.add(cand_url)
                            last_error = RuntimeError(
                                f"CDN returned oversized 200 response ({content_length} > {DASH_MAX_FRAGMENT_BYTES})"
                            )
                            print(
                                f"[DashProxy] {label} {cand_host} returned oversized 200 "
                                f"({content_length}B > {DASH_MAX_FRAGMENT_BYTES}B for {headers.get('range')}), "
                                f"trying next mirror"
                            )
                            continue
                        if cand_resp.status_code == 206 and not _dash_206_matches_requested_range(
                            content_range,
                            headers,
                            allow_earlier_start=allow_earlier_206_start,
                        ):
                            unclaimed_conns.pop(out_idx, None)
                            await _close_loser(cand_conn)
                            _note_mirror_bad(cand_hostname)
                            if failed_urls is not None:
                                failed_urls.add(cand_url)
                            last_error = RuntimeError(f"CDN returned mismatched 206 range ({content_range})")
                            print(
                                f"[DashProxy] {label} {cand_host} returned mismatched 206 range "
                                f"({content_range} for {headers.get('range')}), trying next mirror"
                            )
                            continue
                        if _is_non_media_content_type(cand_resp.headers):
                            is_media = False
                            peeked_bytes = b""
                            peeked_iter = None
                            if _is_sniffable_non_media_content_type(cand_resp.headers):
                                is_media, peeked_bytes, peeked_iter = await _peek_dash_media_payload(
                                    cand_conn, handshake_timeout
                                )
                            if not is_media:
                                unclaimed_conns.pop(out_idx, None)
                                await _close_loser(cand_conn)
                                _note_mirror_bad(cand_hostname)
                                if failed_urls is not None:
                                    failed_urls.add(cand_url)
                                last_error = RuntimeError("CDN returned non-media content-type")
                                print(
                                    f"[DashProxy] {label} {cand_host} returned non-media content-type, trying next mirror"
                                )
                                continue
                            cand_conn = _PeekedDashConn(cand_conn, peeked_bytes, peeked_iter)
                        if seen_403_hosts:
                            if (
                                upstream_urls is not None
                                and cand_url in upstream_urls
                                and cand_host not in seen_403_hosts
                                and len(rewrite_403_pools) >= _HOST_LOCK_MIN_REWRITE_403
                            ):
                                _note_host_locked(cand_url)
                            for bad_host in seen_403_hosts:
                                if bad_host != cand_host:
                                    _note_mirror_bad(bad_host, cooldown=_MIRROR_403_COOLDOWN)
                        if fresh_handshake_ms > 0:
                            _note_mirror_latency(cand_host, fresh_handshake_ms)
                    elif cand_resp.status_code == 304 and (
                        headers.get("if-modified-since") or headers.get("if-none-match")
                    ):
                        content_length, content_range = None, None
                    else:
                        unclaimed_conns.pop(out_idx, None)
                        await _close_loser(cand_conn)
                        _note_mirror_bad(cand_hostname)
                        if failed_urls is not None:
                            failed_urls.add(cand_url)
                        last_error = RuntimeError(f"CDN returned {cand_resp.status_code}")
                        print(f"[DashProxy] {label} {cand_host} -> {cand_resp.status_code}, trying next mirror")
                        continue
                    unclaimed_conns.pop(out_idx, None)
                    return cand_conn, cand_resp, cand_url, content_length, content_range
            finally:
                for leftover_conn in unclaimed_conns.values():
                    if defer_loser_close:
                        schedule_discarded_conn_close(asyncio.get_running_loop(), leftover_conn)
                    else:
                        await quiet_close_conn(leftover_conn)

            if (
                hedge_started
                and hedge_url is not None
                and not ticket_was_refreshed
                and ticket_refreshed
                and hedge_got_forbidden
            ):
                hedge_host = _host_of(hedge_url) or hedge_url
                hedged_urls.discard(hedge_url)
                if hedge_counted_in_tried:
                    tried = max(tried - 1, 0)
                if failed_urls is not None:
                    failed_urls.discard(hedge_url)
                if prev_403_hosts is not None and hedge_host not in prev_403_hosts:
                    seen_403_hosts.discard(hedge_host)
                hedge_pool = _dash_host_pool(hedge_host)
                primary_pool = _dash_host_pool(host)
                if (
                    prev_rewrite_403_pools is not None
                    and hedge_pool
                    and hedge_pool != primary_pool
                    and hedge_pool not in prev_rewrite_403_pools
                ):
                    rewrite_403_pools.discard(hedge_pool)
    finally:
        if deferred_eof_416 is not None:
            schedule_discarded_conn_close(asyncio.get_running_loop(), deferred_eof_416[0])
    if tried == 0 and unsafe_rejected > 0 and last_error is None:
        raise _DashUpstreamError(
            f"all mirrors failed SSRF validation for {label}",
            forbidden=False,
            all_unsafe=True,
        )
    raise _DashUpstreamError(
        f"all mirrors failed for {label}: {last_error}",
        forbidden=forbidden_seen,
    )


async def _retry_proxy_with_fresh_playurl(
    vid,
    idx,
    media_type,
    qn,
    cid,
    old_urls,
    headers,
    proxy_url,
    label,
    attempt_timeout=None,
    mirror_budget=None,
    *,
    forbidden_403_hosts: set[str] | None = None,
    range_start: int | None = None,
):
    """One fresh-playurl retry for a 403-swept track (official player recovery).

    Drops the cached playurl (whose signatures likely expired — all mirrors
    of one response share the expiry window), re-fetches, and retries the
    request on the new mirror set. Returns ``((conn, resp_headers, used_url,
    content_length, content_range), urls)`` or None when there is nothing
    usable to retry with. The caller owns ``conn.close()`` on success.

    Never loops: at most one refresh per call, and a refresh that yields the
    same expiry stamp as the dead set (the player's same-stamp dedup) is
    declined — retrying identical signatures cannot succeed.
    """
    fresh_data = await _refresh_dash_data(vid, idx)
    if not has_valid_dash_tracks(fresh_data):
        return None
    fresh_entry = _dash_mem_get_entry_for_data(_dash_cache_key(vid, idx), fresh_data)
    if fresh_entry is not None and _lookup_track is _DEFAULT_LOOKUP_TRACK:
        track = fresh_entry.lookup_track(media_type, qn, cid)
    else:
        track = _lookup_track(fresh_data, media_type, qn, cid)
    if not track:
        return None
    new_urls, new_upstream_urls, url_hosts = _prepare_dash_candidates(
        track,
        compiled_entry=fresh_entry,
        media_type=media_type,
        qn=qn,
        cid=cid,
        range_start=range_start,
    )
    if not new_urls:
        return None
    old_stamp = _playurl_url_expiry(old_urls[0]) if old_urls else None
    new_stamp = _playurl_url_expiry(new_urls[0])
    if old_stamp is not None and new_stamp == old_stamp:
        print(f"[DashProxy] {label} refresh returned same URL stamp ({new_stamp}), not retrying")
        return None
    print(f"[DashProxy] {label} refreshed playurl (stamp {old_stamp} -> {new_stamp}), retrying request")
    try:
        fetched = await _fetch_dash_track(
            new_urls,
            headers,
            proxy_url,
            label,
            attempt_timeout=attempt_timeout,
            reuse_pool=playback_pool,
            mirror_budget=mirror_budget,
            forbidden_403_hosts=forbidden_403_hosts,
            upstream_urls=new_upstream_urls,
            verified_safe_urls=set(),
            hedge_delay=_get_dash_hedge_delay(),
            preordered=True,
            url_hosts=url_hosts,
        )
    except _DashUpstreamError as exc:
        print(f"[DashProxy] {label} fresh playurl also failed: {exc}")
        return None
    return fetched, new_urls, track


async def _dash_frag_key(req) -> str:
    """Per-fragment rate-limit bucket: path + Range header.

    Every fragment of a rendition shares one route path (the byte range rides
    in a header), so the default ``{ip}:{path}`` key lumps the whole stream
    into a single bucket — seeks, 2x playback, and abandon re-requests then
    429 legitimate burst traffic and dash.js stalls on our own 429s. Keying on
    the requested Range gives each fragment its own bucket while identical
    retries still share one.
    """
    rng = (req.headers.get("Range") or req.headers.get("range") or "").strip()
    return f"{get_client_ip(req)}:{req.path}:{rng}"


class _DashConcurrencyLimiter(PerIpSlotLimiter):
    """Cap simultaneous in-flight DASH streams per client IP.

    Legitimate dash.js playback fetches 1 video + 1 audio fragment at a time
    (~2-4 concurrent requests even during ABR switch/seek). Multi-rendition
    scrapers open 15-20+ simultaneous connections across every Representation
    in ``manifest.mpd`` at once, saturating WARP SOCKS5 and the host NIC.

    Strictly per-IP, no global ceiling: a shared ceiling would let a
    distributed scraper fill it and lock out every legitimate viewer.
    """

    def __init__(self, max_per_ip: int = DASH_MAX_CONCURRENT_PER_IP):
        super().__init__(max_per_ip)


dash_concurrency = _DashConcurrencyLimiter()


@dash_proxy_bp.route("/proxy/dash/s/<sig>/<vid>/<int:idx>/<media_type>/<int:qn>/<int:cid>")
@dash_proxy_bp.route("/proxy/dash/<vid>/<int:idx>/<media_type>/<int:qn>/<int:cid>")
async def proxy_dash(vid, idx, media_type, qn, cid, sig=None):
    """Range-capable DASH track proxy through the WARP SOCKS5 tunnel.

    Resolves the track URL from the cached dash JSON, validates it, and proxies
    the client's Range request upstream, faithfully emitting ``206 Partial
    Content`` with ``Content-Range``/``Content-Length``/``ETag`` so the sidx
    (SegmentBase indexRange) can drive byte-range seeking in dash.js.

    Each track is tried on at most two mirrors (healthy-first): dash.js
    abandons slow fragments itself and retries with ABR downshift, so deeper
    per-request sweeps only outlive client patience. Individual objects
    sometimes stall on one edge while siblings serve in milliseconds — the
    sick-mirror memory routes the next fragment straight to a healthy one.
    """
    if not verify_dash_track_sig(sig, vid, idx, media_type, qn, cid):
        return Response("Forbidden", status=403)
    return await _proxy_dash_impl(vid, idx, media_type, qn, cid)


@rate_limits(
    {"limit": 600, "window": 60, "key_func": ip_family_key("dash")},
    {"limit": 100, "window": 60, "key_func": _dash_frag_key},
)
async def _proxy_dash_impl(vid, idx, media_type, qn, cid):
    started = time.monotonic()
    host = "-"
    conn = None
    if media_type not in ("video", "audio") or not _is_valid_vid(vid) or idx < 0 or qn <= 0 or cid < 0:
        return Response("Bad Request", status=400)

    raw_range = (request.headers.get("Range") or request.headers.get("range") or "").strip()
    parsed_range = _parse_bounded_dash_range(raw_range, max_span=DASH_MAX_FRAGMENT_BYTES)
    if parsed_range is None:
        return Response(
            "Range Not Satisfiable: explicit bounded Range header required",
            status=416,
            headers={"Accept-Ranges": "bytes", "Access-Control-Allow-Origin": "*"},
        )

    client_ip = get_client_ip(request)
    slot = dash_concurrency.try_acquire(client_ip)
    if slot is None:
        return Response(
            "Too Many Requests",
            status=429,
            headers={"Retry-After": "1", "Access-Control-Allow-Origin": "*"},
        )
    stream_handed_off = False

    try:
        dash_data = await _load_dash_data(vid, idx)
        if not dash_data:
            return Response("Not Found", status=404)
        compiled_entry = _dash_mem_get_entry_for_data(_dash_cache_key(vid, idx), dash_data)
        if compiled_entry is not None and _lookup_track is _DEFAULT_LOOKUP_TRACK:
            track = compiled_entry.lookup_track(media_type, qn, cid)
        else:
            track = _lookup_track(dash_data, media_type, qn, cid)
        if not track:
            return Response("Not Found", status=404)

        if _get_dash_warmup_enabled():
            track_key = (str(vid), int(idx), str(media_type), int(qn), int(cid))
            warm_hit = await dash_warmup_cache.get_or_wait(track_key, parsed_range[0], parsed_range[1])
            if warm_hit is not None:
                payload, total_size = warm_hit
                schedule_next_segment_prefetch(vid, idx, media_type, qn, cid, track, parsed_range[0])
                cr_total = str(total_size) if total_size is not None else "*"
                warm_resp = Response(payload, status=206)
                warm_resp.headers["Access-Control-Allow-Origin"] = "*"
                warm_resp.headers["Accept-Ranges"] = "bytes"
                warm_resp.headers["Content-Type"] = "video/mp4" if media_type == "video" else "audio/mp4"
                warm_resp.headers["Content-Length"] = str(len(payload))
                warm_resp.headers["Content-Range"] = f"bytes {parsed_range[0]}-{parsed_range[1]}/{cr_total}"
                warm_resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                warm_resp.headers["X-Dash-Warmup"] = "HIT"
                return warm_resp

        urls, upstream_urls, url_hosts = _prepare_dash_candidates(
            track,
            compiled_entry=compiled_entry,
            media_type=media_type,
            qn=qn,
            cid=cid,
            range_start=parsed_range[0],
        )
        if not urls:
            return Response("Not Found: track has no URL", status=404)
        proxy_url = Network.get_media_proxy()
        verified_safe_urls: set[str] = set()
        probe_sample = None
        probe_extra_urls: tuple[str, ...] = ()
        if is_dash_probe_eligible(proxy_url=proxy_url):
            raw_probe_sample = next((u for u in upstream_urls if _is_valid_probe_sample(u)), None)
            raw_probe_extras = [u for u in urls if u in upstream_urls and _is_valid_extra_probe_url(u)]
            probe_candidates: list[str] = []
            if raw_probe_sample is not None:
                probe_candidates.append(raw_probe_sample)
            for u in raw_probe_extras:
                if u not in probe_candidates:
                    probe_candidates.append(u)
            if probe_candidates:
                verdicts = await asyncio.gather(*(_is_safe_dash_url_async(u) for u in probe_candidates))
                rejected_probe = {u for u, ok in zip(probe_candidates, verdicts, strict=False) if not ok}
                verified_safe_urls.update(u for u, ok in zip(probe_candidates, verdicts, strict=False) if ok)
                if rejected_probe:
                    urls = [u for u in urls if u not in rejected_probe]
                    if not urls:
                        return Response("Forbidden: Invalid proxy target", status=403)
                if raw_probe_sample is not None and raw_probe_sample in verified_safe_urls:
                    probe_sample = raw_probe_sample
                probe_extra_urls = tuple(u for u in raw_probe_extras if u in verified_safe_urls)

        headers = await _build_dash_cdn_headers()

        apply_forwarded_client_headers(headers, request.headers, "dash_track")

        headers["range"] = f"bytes={parsed_range[0]}-{parsed_range[1]}"

        if probe_sample is not None or probe_extra_urls:
            if probe_extra_urls:
                maybe_schedule_dash_probe(probe_sample, proxy_url=proxy_url, extra_urls=probe_extra_urls)
            else:
                maybe_schedule_dash_probe(probe_sample, proxy_url=proxy_url)
        label = f"{vid}:{idx} {media_type}/{qn}/{cid}"
        seen_403_hosts: set[str] = set()
        try:
            conn, resp_headers, used_url, content_length, content_range = await _fetch_dash_track(
                urls,
                headers,
                proxy_url,
                label,
                attempt_timeout=DASH_PLAYBACK_ATTEMPT_TIMEOUT,
                reuse_pool=playback_pool,
                mirror_budget=DASH_PLAYBACK_MIRROR_BUDGET,
                forbidden_403_hosts=seen_403_hosts,
                upstream_urls=upstream_urls,
                verified_safe_urls=verified_safe_urls,
                hedge_delay=_get_dash_hedge_delay(),
                preordered=True,
                url_hosts=url_hosts,
            )
        except _DashUpstreamError as exc:
            if exc.all_unsafe:
                return Response("Forbidden: Invalid proxy target", status=403)
            old_stamp = _playurl_url_expiry(urls[0]) if urls else None
            provably_expired = old_stamp is not None and time.time() > old_stamp
            if not exc.forbidden and not provably_expired:
                print(f"[DashProxy] proxy_dash error: {exc}")
                return Response("Upstream error", status=502)
            # Every mirror rejected the signature (expired playurl): fetch a
            # fresh playurl once and retry, like the official player's
            # backup-URL-then-prefetchPlayUrl recovery. Gated on 403-class or
            # provably-past signatures so ordinary dead videos and slow edges
            # don't amplify upstream playurl calls.
            reason = "forbidden" if exc.forbidden else "expired"
            print(f"[DashProxy] {label} URLs {reason} ({exc}), refreshing playurl once")
            seen_403_hosts = set()
            retry = await _retry_proxy_with_fresh_playurl(
                vid,
                idx,
                media_type,
                qn,
                cid,
                urls,
                headers,
                proxy_url,
                label,
                attempt_timeout=DASH_PLAYBACK_ATTEMPT_TIMEOUT,
                mirror_budget=DASH_PLAYBACK_MIRROR_BUDGET,
                forbidden_403_hosts=seen_403_hosts,
                range_start=parsed_range[0],
            )
            if retry is None:
                return Response("Upstream error", status=502)
            (conn, resp_headers, used_url, content_length, content_range), urls, track = retry

        host = (url_hosts.get(used_url) if url_hosts is not None else None) or urlparse(used_url).hostname or "-"
        pending = [u for u in urls if u != used_url]
        if resp_headers.status_code == 200:
            orig_range = None
        else:
            cr_start, cr_end, _ = _parse_content_range_full(content_range)
            orig_range = (
                f"bytes={cr_start}-{cr_end}" if cr_start is not None and cr_end is not None else headers.get("range")
            )
        yielded = 0
        try:
            downstream_total = int(str(content_length).strip()) if content_length is not None else None
        except TypeError, ValueError:
            downstream_total = None

        schedule_next_segment_prefetch(vid, idx, media_type, qn, cid, track, parsed_range[0])
        gen_started = False

        async def generate():
            nonlocal conn, host, yielded, used_url, gen_started
            gen_started = True
            same_resumes = 0
            clean = True
            body_started = time.monotonic()
            overlap_cap = _get_dash_overlap_verify_bytes()
            tail = bytearray()
            try:
                while True:
                    attempt_base = yielded
                    try:
                        async for chunk in _yield_dash_body(conn, floor_watchdog=(media_type == "video")):
                            yielded += len(chunk)
                            if overlap_cap > 0 and chunk:
                                if len(chunk) >= overlap_cap:
                                    tail[:] = chunk[-overlap_cap:]
                                else:
                                    tail.extend(chunk)
                                    if len(tail) > overlap_cap:
                                        del tail[: len(tail) - overlap_cap]
                            yield chunk
                    except asyncio.CancelledError, GeneratorExit:
                        schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                        print(f"[DashProxy] {label} {host} client disconnected after {yielded} bytes")
                        raise
                    except (
                        _SlowDashBody,
                        CdnProtocolError,
                        CdnTimeoutError,
                        CdnConnectError,
                        OSError,
                        TimeoutError,
                    ) as exc:
                        schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                        _note_mirror_bad(host)
                        kind = "body too slow" if isinstance(exc, _SlowDashBody) else "mid-body cut"
                        if not pending:
                            print(
                                f"[DashProxy] {label} {host} {kind} after {yielded} bytes ({exc}); mirrors exhausted, truncating"
                            )
                            return
                        print(f"[DashProxy] {label} {host} {kind} after {yielded} bytes ({exc}), trying next mirror")
                        prev_url = used_url
                        served = yielded - attempt_base
                        try:
                            conn, used, _ = await _failover_dash_conn(
                                pending,
                                headers,
                                proxy_url,
                                label,
                                orig_range,
                                yielded,
                                downstream_total,
                                attempt_timeout=DASH_PLAYBACK_ATTEMPT_TIMEOUT,
                                retry_url=prev_url,
                                retry_served=served,
                                retry_budget=_SAME_MIRROR_MAX_RESUMES - same_resumes,
                                forbidden_403_hosts=seen_403_hosts,
                                verified_safe_urls=verified_safe_urls,
                                tail=bytes(tail),
                                floor_watchdog=(media_type == "video"),
                                require_full_coverage=True,
                            )
                        except _DashUpstreamError as exc2:
                            print(f"[DashProxy] {label} body failover failed: {exc2}")
                            return
                        if used == prev_url:
                            same_resumes += 1
                        clean = False
                        used_url = used
                        host = urlparse(used).hostname or "-"
                        continue
                    _note_mirror_ok(host, yielded, time.monotonic() - body_started)
                    if clean and _dash_conn_bankable(conn, resp_headers, yielded):
                        # Socket sits exactly at the next boundary: hand it to the
                        # next fragment instead of paying another handshake.
                        await playback_pool.give(used_url, proxy_url, _unwrap_dash_conn(conn))
                    else:
                        schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
                    return
            finally:
                slot.release()

        gen = generate()
        finalize_stream_generator(gen, conn, slot, lambda: gen_started)
        stream_handed_off = True
        proxy_resp = Response(gen, status=resp_headers.status_code)
        proxy_resp.headers["Access-Control-Allow-Origin"] = "*"
        proxy_resp.headers["X-Accel-Buffering"] = "no"
        proxy_resp.headers["Accept-Ranges"] = "bytes"

        for k, v in resp_headers.headers.items():
            if k.lower() in UPSTREAM_RESPONSE_BLACKLIST:
                continue
            if k in [
                "content-type",
                "cache-control",
            ]:
                proxy_resp.headers[k] = v

        # Computable lengths are load-bearing for dash.js (throughput, ABR,
        # abandon rule): always emit the validated/derived values instead of
        # blindly forwarding upstream, which may omit or mismatch them.
        if content_length is not None:
            proxy_resp.headers["Content-Length"] = content_length
        if content_range is not None:
            proxy_resp.headers["Content-Range"] = content_range

        if resp_headers.status_code == 206:
            proxy_resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            proxy_resp.headers["Cache-Control"] = "no-store"

        if resp_headers.status_code in [200, 206]:
            proxy_resp.headers["Content-Type"] = "video/mp4" if media_type == "video" else "audio/mp4"
        return proxy_resp
    except asyncio.CancelledError:
        elapsed = time.monotonic() - started
        if elapsed >= 1.0:
            host_part = f" {host}" if host != "-" else ""
            print(f"[DashProxy] {vid}:{idx} {media_type}/{qn}/{cid}{host_part} abandoned after {elapsed:.1f}s")
        if conn is not None:
            schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
        raise
    except Exception as exc:
        print(
            f"[DashProxy] proxy_dash error: {vid}:{idx} {media_type}/{qn}/{cid} {host} "
            f"after {time.monotonic() - started:.1f}s: {exc}"
        )
        if conn is not None:
            schedule_discarded_conn_close(asyncio.get_running_loop(), conn)
        return Response("Upstream error", status=502)
    finally:
        if not stream_handed_off:
            slot.release()
