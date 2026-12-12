# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import time
import weakref
from urllib.parse import urlparse

from quart import Response, request

from miku.core.ip_slots import PerIpSlotLimiter
from miku.core.rate_limit import get_client_ip, rate_limit
from miku.core.url_signing import verify_dash_track_sig
from miku.dash.common import (
    _CONTENT_RANGE_RE,
    _HOST_LOCK_MIN_REWRITE_403,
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
    _interleave_by_pool,
    _is_dead_dash_url,
    _is_direct_cdn_url,
    _is_mcdn_url,
    _is_safe_dash_url,
    _is_safe_dash_url_async,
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
    _parse_content_range_full,
    _parse_range_start,
    _pick_stable_dash_url,
    _shard_dash_urls,
    _shift_dash_range,
    _synthesize_dash_mirrors,
    dash_proxy_bp,
)
from miku.dash.fetch import (
    _load_dash_data,
    _lookup_track,
    _playurl_url_expiry,
    _refresh_dash_data,
    has_valid_dash_tracks,
)
from miku.dash.probe import _is_valid_probe_sample, maybe_schedule_dash_probe
from miku.media.stream import CdnConnectError, CdnConnection, CdnProtocolError, CdnTimeoutError
from miku.state import UPSTREAM_RESPONSE_BLACKLIST, Network, TicketManager


def _dash_upstream_urls(track: dict) -> frozenset[str]:
    urls: list[str] = []
    primary = track.get("base_url") or track.get("baseUrl")
    if isinstance(primary, str) and primary:
        urls.append(primary)
    backups = track.get("backup_url") or track.get("backupUrl") or []
    if isinstance(backups, str):
        backups = [backups]
    if isinstance(backups, list):
        urls.extend(u for u in backups if isinstance(u, str) and u)
    return frozenset(urls)


def _dash_candidate_urls(track: dict) -> list:
    """Primary + backup + sharded Tier 1/Tier 2 CDN URLs for a DASH track.

    Bilibili serves every track from ``base_url`` with 2-3 mirrors in
    ``backup_url``. We expand rewritable ``bilivideo`` tracks with verified
    Tier 1 overseas/HK mirrors (sharded deterministically per track path so
    video/audio/concurrent tracks spread load while keeping keep-alive sockets
    hot) and Tier 2 mainland fallbacks behind Akamai. M-CDN (PCDN) edges stay
    last-resort.
    """
    primary = track.get("base_url") or track.get("baseUrl")
    backups = track.get("backup_url") or track.get("backupUrl") or []
    if isinstance(backups, str):
        backups = [backups]
    if not isinstance(backups, list):
        backups = []

    raw_urls = []
    stable = _pick_stable_dash_url(primary, backups)
    if stable:
        raw_urls.append(stable)
    for url in [primary, *backups]:
        if isinstance(url, str) and url and url not in raw_urls:
            raw_urls.append(url)

    seed_url = next(
        (u for u in raw_urls if _is_direct_cdn_url(u) and not _is_dead_dash_url(u) and _is_safe_dash_url(u)),
        None,
    )
    tier1_syn, tier2_syn = _synthesize_dash_mirrors(seed_url) if seed_url else ([], [])

    tier1_direct, tier1_other, tier2_urls, dead_urls, mcdn_urls = [], [], [], [], []
    seen = set()
    raw_direct_set = set()
    for url in raw_urls:
        if (
            isinstance(url, str)
            and url
            and _is_direct_cdn_url(url)
            and not _is_mcdn_url(url)
            and not _is_dead_dash_url(url)
        ):
            raw_direct_set.add(url)
    for url in [*raw_urls, *tier1_syn, *tier2_syn]:
        if not isinstance(url, str) or not url or url in seen or not _is_safe_dash_url(url):
            continue
        seen.add(url)
        if _is_mcdn_url(url):
            mcdn_urls.append(url)
        elif _is_dead_dash_url(url):
            dead_urls.append(url)
        elif _is_tier2_dash_url(url):
            tier2_urls.append(url)
        elif _is_direct_cdn_url(url):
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

_POOL_MAX_IDLE = 8
_POOL_IDLE_TTL = 30.0


async def _quiet_close(conn) -> None:
    try:
        await conn.close()
    except Exception:
        pass


_discard_close_tasks: set[asyncio.Task] = set()


def _schedule_discarded_conn_close(loop: asyncio.AbstractEventLoop, conn) -> None:
    if conn is None:
        return
    if loop.is_closed():
        writer = getattr(conn, "writer", None)
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass
        return
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        task = loop.create_task(_quiet_close(conn))
        _discard_close_tasks.add(task)
        task.add_done_callback(_discard_close_tasks.discard)
    else:
        try:
            loop.call_soon_threadsafe(_schedule_discarded_conn_close, loop, conn)
        except RuntimeError:
            pass


class _PlaybackKeepAlivePool:
    """Idle, boundary-exact CDN connections reused by playback fragments."""

    def __init__(self, max_idle: int = _POOL_MAX_IDLE, ttl: float = _POOL_IDLE_TTL):
        self._max_idle = max_idle
        self._ttl = ttl
        self._idle: dict[tuple[str, str], tuple[float, CdnConnection]] = {}
        self._expiring: list[CdnConnection] = []
        self._reaper: asyncio.Task | None = None
        self._closed = False

    async def take(self, url: str, proxy_url: str):
        """Return a banked connection for *url*, or None when there is none."""
        if self._closed:
            return None
        entry = self._idle.pop((proxy_url or "", url), None)
        if entry is None:
            return None
        banked_at, conn = entry
        if time.monotonic() - banked_at > self._ttl:
            await _quiet_close(conn)
            return None
        return conn

    async def give(self, url: str, proxy_url: str, conn) -> None:
        """Bank *conn* for the next fragment of *url*."""
        if self._closed or self._max_idle <= 0:
            await _quiet_close(conn)
            return
        key = (proxy_url or "", url)
        to_close = []
        stale = self._idle.pop(key, None)
        if stale is not None:
            # One socket per URL: a second banked socket for the same object
            # only burns an FD and an upstream slot.
            to_close.append(stale[1])
        while len(self._idle) >= self._max_idle:
            oldest = min(self._idle, key=lambda k: self._idle[k][0])
            to_close.append(self._idle.pop(oldest)[1])
        self._idle[key] = (time.monotonic(), conn)
        if self._reaper is None or self._reaper.done():
            self._reaper = asyncio.get_running_loop().create_task(self._reap())
        for old_conn in to_close:
            await _quiet_close(old_conn)

    async def _reap(self) -> None:
        """Close sockets that idled past the TTL, then stop when the pool empties."""
        while self._idle and not self._closed:
            try:
                await asyncio.sleep(self._ttl)
            except asyncio.CancelledError:
                # Interpreter/test shutdown: sockets are closed by close_all().
                return
            cutoff = time.monotonic() - self._ttl
            expired = [self._idle.pop(k)[1] for k in list(self._idle) if self._idle[k][0] < cutoff]
            self._expiring.extend(expired)
            for old_conn in expired:
                await _quiet_close(old_conn)
                self._expiring.remove(old_conn)

    async def close_all(self) -> None:
        self._closed = True
        reaper = self._reaper
        self._reaper = None
        if reaper is not None and not reaper.done():
            reaper.cancel()
            try:
                await reaper
            except asyncio.CancelledError:
                pass
        conns = [c for _, c in self._idle.values()] + self._expiring
        self._expiring = []
        self._idle.clear()
        for conn in conns:
            await _quiet_close(conn)


playback_pool = _PlaybackKeepAlivePool()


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
    if isinstance(conn, _ResumedDashConn):
        return False
    headers = resp_headers.headers or {}
    if str(headers.get("connection") or "").strip().lower() == "close":
        return False
    try:
        announced = int(str(headers.get("content-length") or "").strip())
    except TypeError, ValueError:
        return False
    return announced == served


async def _fetch_dash_attempt(url: str, headers: dict, proxy_url: str, timeout: float = DASH_ATTEMPT_TIMEOUT):
    """Connect + request + read headers for one candidate URL.

    Bounded by ``timeout`` so a stalled edge fails fast and
    the caller can try the next mirror. Returns ``(conn, resp_headers)``;
    the caller owns ``conn.close()``. Raises ``TimeoutError`` on stall
    (closed connection included) and propagates other errors.
    """
    conn = CdnConnection(url, headers=headers, proxy_url=proxy_url)
    try:
        async with asyncio.timeout(timeout):
            resp_headers = await _dash_handshake(conn)
        return conn, resp_headers
    except BaseException:
        await conn.close()
        raise


async def _dash_handshake(conn: CdnConnection):
    """One connect + request + header-read sequence (deadline applied by caller)."""
    await conn.connect()
    await conn.send_request()
    return await conn.read_response_headers()


async def _refresh_dash_ticket(headers: dict) -> dict:
    """Refresh the bili ticket after a 403-class response. Returns updated headers."""
    headers = dict(headers)
    ticket = await TicketManager.get_ticket(force_refresh=True)
    if ticket:
        headers["x-bili-ticket"] = ticket
    else:
        headers.pop("x-bili-ticket", None)
    headers["session_id"] = TicketManager._generate_session_id()
    headers["x-bili-trace-id"] = TicketManager._generate_trace_id()
    return headers


class _DashUpstreamError(Exception):
    """All candidate mirrors failed for a DASH track.

    ``forbidden`` is True when at least one mirror answered 403/412/514
    (signature/risk-control rejection — the URL set itself is likely dead,
    not just a sick edge, so callers may try a fresh playurl instead of
    merely another mirror).
    """

    def __init__(self, message="", *, forbidden=False):
        super().__init__(message)
        self.forbidden = forbidden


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
        start, end = int(m.group(1)), int(m.group(2))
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


async def _yield_dash_body(conn, label: str, floor_watchdog: bool = True):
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
    raw_conn = conn._conn if resumed else conn
    iterator = raw_conn.iter_chunks()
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


class _ResumedDashConn:
    """Wrap a mirror that did not resume contiguously (Range ignored / offset).

    Skips ``skip`` prefix bytes of the upstream body and caps output at
    ``limit`` bytes so the byte sequence stays contiguous with what was
    already sent downstream (downstream headers were emitted from the first
    mirror and cannot change). ``limit`` None means unbounded.
    """

    def __init__(self, conn, skip: int, limit: int | None):
        self._conn = conn
        self._skip = max(int(skip or 0), 0)
        self._limit = limit

    async def iter_chunks(self):
        skip = self._skip
        limit = self._limit
        async for chunk in self._conn.iter_chunks():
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
) -> tuple[list[str], set[str]]:
    """SSRF-check only the leading candidates (plus raw upstream URLs) upfront.

    Checking dozens of Tier 2 mainland mirrors concurrently on every cold
    fragment blocks the first request behind the slowest DNS lookup. Remaining
    candidates stay in the list and are validated lazily inside
    ``_fetch_dash_track`` if all leading mirrors fail.
    """
    remaining = list(urls)
    verified_safe: set[str] = set()
    while remaining:
        batch = remaining[:limit]
        batch_set = set(batch)
        for u in remaining[limit:]:
            if u in upstream_urls and u not in batch_set:
                batch.append(u)
                batch_set.add(u)
        verdicts = await asyncio.gather(*(_is_safe_dash_url_async(u) for u in batch))
        rejected = {u for u, ok in zip(batch, verdicts, strict=False) if not ok}
        verified_safe.update(u for u, ok in zip(batch, verdicts, strict=False) if ok)
        if rejected:
            remaining = [u for u in remaining if u not in rejected]
        if verified_safe:
            return remaining, verified_safe
    return [], set()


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
):
    """Fail over a cut/slow body to the next mirror.

    Shifts ``headers["range"]`` when bytes were already sent, then walks
    ``pending`` until a mirror answers with a byte-contiguous resume point.
    Mirrors that answer 206 at the expected offset are used directly.
    Mirrors that ignore the resume Range (200 full body) or answer 206 at an
    earlier offset that still covers the resume point are salvaged by
    skipping the already-sent prefix (capped to the downstream remainder),
    because re-requesting cannot change bytes already flushed to the player.
    Mirrors that start past the resume point (gap) or whose body is shorter
    than the resume point are skipped. Removes the used URL from ``pending`` and
    returns ``(conn, used_url, resp_headers)``; raises ``_DashUpstreamError``
    when no mirror is usable. The caller owns ``conn.close()`` (wrapper or raw).

    ``retry_url`` is the just-cut mirror: when it served bytes right up to
    the cut (``retry_served > 0``) but every remaining candidate is
    range-shy at the resume offset (certain 416), it is appended as a
    last-before-doomed candidate — proven partial progress beats certain
    failure. Bounded by the caller's ``retry_budget`` (each use consumes one;
    the caller tracks it by comparing the returned URL).
    """
    if yielded:
        shifted = _shift_dash_range(orig_range, yielded)
        if shifted is None:
            raise _DashUpstreamError(f"resume range exhausted after {yielded} bytes for {label}")
        headers["range"] = shifted
    expected = _expected_resume_start(orig_range, yielded) if yielded else None
    remaining = downstream_total - yielded if downstream_total is not None and yielded else None
    if remaining is not None and remaining < 0:
        remaining = 0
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
        # Every remaining mirror will 416 this offset; the cutting mirror
        # just proved it can serve bytes. Health ordering inside
        # _fetch_dash_track keeps capable mirrors first anyway — this only
        # outranks the doomed ones via the range-shy partition.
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
            if status == 206:
                start, end, _ = _parse_content_range_full(resp_headers.headers.get("content-range"))
                if expected is None or start == expected:
                    _take(used)
                    return conn, used, resp_headers
                if start is not None and end is not None and expected is not None and start < expected <= end:
                    skip = expected - start
                    if skip <= _DASH_SALVAGE_MAX_DISCARD_BYTES:
                        _take(used)
                        print(
                            f"[DashProxy] {label} {urlparse(used).hostname} resume overlap "
                            f"(got {start}-{end}, want {expected}, skipping {skip}), salvaging"
                        )
                        return _ResumedDashConn(conn, skip, remaining), used, resp_headers
                    print(
                        f"[DashProxy] {label} {urlparse(used).hostname} resume overlap too large "
                        f"(got {start}-{end}, want {expected}, skip {skip} > {_DASH_SALVAGE_MAX_DISCARD_BYTES}), "
                        f"trying next mirror"
                    )
                    _take(used)
                    try:
                        await conn.close()
                    except Exception:
                        pass
                    last_error = RuntimeError(f"resume overlap too large ({skip} bytes) on {used}")
                    continue
                print(
                    f"[DashProxy] {label} {urlparse(used).hostname} resume mismatch "
                    f"(want start={expected}, got status={status} "
                    f"range={resp_headers.headers.get('content-range')}), trying next mirror"
                )
                _take(used)
                try:
                    await conn.close()
                except Exception:
                    pass
                last_error = RuntimeError(f"resume offset mismatch on {used}")
                continue
            if status == 416:
                total = _parse_416_total(resp_headers.headers.get("content-range"))
                _take(used)
                try:
                    await conn.close()
                except Exception:
                    pass
                if expected is not None and total is not None and expected >= total:
                    raise _DashUpstreamError(
                        f"resume offset {expected} past EOF (total {total}) for {label}",
                    )
                if expected is not None:
                    _note_mirror_range_shy(urlparse(used).hostname or "", expected)
                print(
                    f"[DashProxy] {label} {urlparse(used).hostname} range rejected "
                    f"(want start={expected}, total={total}), trying next mirror"
                )
                last_error = RuntimeError(f"range rejected (416) on {used}")
                continue
            if status == 200 and expected is not None:
                try:
                    total = int(str(resp_headers.headers.get("content-length") or "").strip())
                except TypeError, ValueError:
                    total = None
                if total is not None and total > expected and expected <= _DASH_SALVAGE_MAX_DISCARD_BYTES:
                    limit = total - expected if remaining is None else min(remaining, total - expected)
                    _take(used)
                    print(
                        f"[DashProxy] {label} {urlparse(used).hostname} ignored resume Range "
                        f"(200 full body, discarding {expected} prefix), salvaging"
                    )
                    return _ResumedDashConn(conn, expected, limit), used, resp_headers
                if total is not None and total > expected:
                    print(
                        f"[DashProxy] {label} {urlparse(used).hostname} ignored resume Range "
                        f"(200 full body, prefix {expected} > {_DASH_SALVAGE_MAX_DISCARD_BYTES}), trying next mirror"
                    )
                else:
                    print(
                        f"[DashProxy] {label} {urlparse(used).hostname} resume mismatch "
                        f"(want start={expected}, got status={status} "
                        f"range={resp_headers.headers.get('content-range')}), trying next mirror"
                    )
                _take(used)
                try:
                    await conn.close()
                except Exception:
                    pass
                last_error = RuntimeError(f"resume offset mismatch on {used}")
                continue
            print(
                f"[DashProxy] {label} {urlparse(used).hostname} resume mismatch "
                f"(want start={expected}, got status={resp_headers.status_code} "
                f"range={resp_headers.headers.get('content-range')}), trying next mirror"
            )
            _take(used)
            try:
                await conn.close()
            except Exception:
                pass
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
):
    """Try each candidate mirror in order; return ``(conn, resp_headers, used_url, content_length, content_range)``.
    Stalled edges fail fast (``DASH_ATTEMPT_TIMEOUT``) so playback falls over
    to the next mirror instead of hanging until dash.js abandons the request
    (which used to surface as a bare 500 with no app-side log). Mirrors whose
    ``200``/``206`` response cannot provide computable lengths (see
    ``_dash_response_lengths``) are likewise skipped: serving them would leave
    dash.js with non-computable progress events, breaking throughput/ABR and
    ending in "Request timeout: non-computable download size".     Raises
    ``_DashUpstreamError`` when every mirror fails; the caller owns
    ``conn.close()`` on success.

    Recently-failed mirrors are tried last (see sick-mirror memory): every
    fragment otherwise restarts at a sick primary and burns seconds before
    failing over.

    ``reuse_pool`` (playback only) is consulted once, for the healthiest
    candidate: a banked keep-alive socket saves the TCP+TLS handshake and the
    slow-start ramp of that fragment. Failed reuses fall back to a fresh
    connect and never mark the mirror sick.

    ``mirror_budget`` (playback only) is the wall-clock allowance for
    *starting* a mirror beyond the first ``DASH_PLAYBACK_MIN_MIRRORS``. Fast
    failures (refused, reset, 403) cost ~100ms and sweep the whole candidate
    list inside it; a stalled edge spends its handshake, then only the
    mandatory failover still runs, so a sweep cannot stack timeouts past
    dash.js' abandonment window.

    ``upstream_urls`` (playback only) is the set of original playurl URLs so
    host-locking only triggers when an original URL succeeds after multiple
    distinct synthesized mirrors return 403.
    """
    ticket_refreshed = False
    last_error: Exception | None = None
    seen_403_hosts = forbidden_403_hosts if forbidden_403_hosts is not None else set()
    rewrite_403_pools: set[str] = set()
    forbidden_seen = bool(seen_403_hosts)
    pooled_checked = False
    handshake_timeout = attempt_timeout or DASH_ATTEMPT_TIMEOUT
    started = time.monotonic()
    urls = _order_urls_by_health(urls)
    want = _parse_range_start(headers.get("range"))
    if want is not None:
        # Range-shy mirrors (416'd this offset before) go last: they will
        # 416 again instead of serving. Capable mirrors first.
        urls = [u for u in urls if not _mirror_range_shy_at(urlparse(u).hostname or "", want)] + [
            u for u in urls if _mirror_range_shy_at(urlparse(u).hostname or "", want)
        ]
    tried = 0
    for index, url in enumerate(urls):
        host = urlparse(url).hostname or url
        if host in seen_403_hosts:
            if failed_urls is not None:
                failed_urls.add(url)
            continue
        if (
            mirror_budget is not None
            and tried >= DASH_PLAYBACK_MIN_MIRRORS
            and time.monotonic() - started >= mirror_budget
        ):
            print(
                f"[DashProxy] {label} mirror budget {mirror_budget:.1f}s spent,"
                f" {len(urls) - index} mirror(s) left untried"
            )
            break
        if verified_safe_urls is not None and url not in verified_safe_urls:
            if not await _is_safe_dash_url_async(url):
                if failed_urls is not None:
                    failed_urls.add(url)
                continue
            verified_safe_urls.add(url)
        tried += 1
        conn = resp_headers = None
        if reuse_pool is not None and not pooled_checked:
            # Only the healthiest candidate is tried on a banked socket: the
            # pool must never resurrect a mirror that health ordering just
            # demoted. A failed reuse falls through to a fresh connect on the
            # same URL and is not held against the mirror (an idle socket may
            # simply have been closed upstream).
            pooled_checked = True
            reused = await reuse_pool.take(url, proxy_url)
            if reused is not None:
                try:
                    async with asyncio.timeout(handshake_timeout):
                        resp_headers = await reused.next_request(headers)
                    conn = reused
                except (CdnConnectError, CdnProtocolError, CdnTimeoutError, OSError, TimeoutError) as exc:
                    reason = str(exc) or type(exc).__name__
                    print(f"[DashProxy] {label} {host} kept-alive reuse failed ({reason}), reconnecting")
                    await _quiet_close(reused)
                    conn = resp_headers = None
        fresh_handshake_ms = 0.0
        if conn is None:
            attempt_started = time.monotonic()
            try:
                conn, resp_headers = await _fetch_dash_attempt(url, headers, proxy_url, timeout=handshake_timeout)
                fresh_handshake_ms = (time.monotonic() - attempt_started) * 1000.0
            except TimeoutError as exc:
                last_error = exc if str(exc) else TimeoutError(f"{host} stalled")
                _note_mirror_bad(urlparse(url).hostname or "")
                if failed_urls is not None:
                    failed_urls.add(url)
                print(f"[DashProxy] {label} {host} stalled, trying next mirror")
                continue
            except (CdnConnectError, CdnProtocolError, CdnTimeoutError, OSError) as exc:
                last_error = exc
                _note_mirror_bad(urlparse(url).hostname or "")
                if failed_urls is not None:
                    failed_urls.add(url)
                print(f"[DashProxy] {label} {host} failed ({exc}), trying next mirror")
                continue
        if resp_headers.status_code in [403, 412, 514, 567, 959]:
            await conn.close()
            forbidden_seen = True
            if failed_urls is not None:
                failed_urls.add(url)
            if resp_headers.status_code == 403:
                seen_403_hosts.add(host)
                if upstream_urls is not None and url not in upstream_urls:
                    pool = _dash_host_pool(host)
                    if pool and pool != "akamai":
                        rewrite_403_pools.add(pool)
            elif resp_headers.status_code in (514, 959):
                _note_mirror_bad(host, cooldown=300.0)
            last_error = RuntimeError(f"CDN returned {resp_headers.status_code}")
            if not ticket_refreshed:
                headers = await _refresh_dash_ticket(headers)
                ticket_refreshed = True
            print(f"[DashProxy] {label} {host} -> {resp_headers.status_code}, trying next mirror")
            continue
        if resp_headers.status_code == 416:
            total = _parse_416_total(resp_headers.headers.get("content-range"))
            if want is not None and total is not None and want >= total:
                return conn, resp_headers, url, None, None
            if want is not None:
                _note_mirror_range_shy(urlparse(url).hostname or "", want)
                print(f"[DashProxy] {label} {host} lacks range at {want} (416, total={total}), trying next mirror")
            else:
                print(f"[DashProxy] {label} {host} -> 416, trying next mirror")
            try:
                await conn.close()
            except Exception:
                pass
            if range_shy_urls is not None:
                range_shy_urls.add(url)
            last_error = RuntimeError(f"CDN returned 416 for {url}")
            continue
        if resp_headers.status_code in (200, 206):
            content_length, content_range = _dash_response_lengths(resp_headers)
            if content_length is None:
                await conn.close()
                _note_mirror_bad(urlparse(url).hostname or "")
                if failed_urls is not None:
                    failed_urls.add(url)
                last_error = RuntimeError("CDN response has no computable length")
                print(f"[DashProxy] {label} {host} has no computable length, trying next mirror")
                continue
            if seen_403_hosts:
                if (
                    upstream_urls is not None
                    and url in upstream_urls
                    and host not in seen_403_hosts
                    and len(rewrite_403_pools) >= _HOST_LOCK_MIN_REWRITE_403
                ):
                    _note_host_locked(url)
                for bad_host in seen_403_hosts:
                    if bad_host != host:
                        _note_mirror_bad(bad_host)
            if fresh_handshake_ms > 0:
                _note_mirror_latency(host, fresh_handshake_ms)
        elif resp_headers.status_code == 304 and (headers.get("if-modified-since") or headers.get("if-none-match")):
            content_length, content_range = None, None
        else:
            await conn.close()
            _note_mirror_bad(urlparse(url).hostname or "")
            if failed_urls is not None:
                failed_urls.add(url)
            last_error = RuntimeError(f"CDN returned {resp_headers.status_code}")
            print(f"[DashProxy] {label} {host} -> {resp_headers.status_code}, trying next mirror")
            continue
        return conn, resp_headers, url, content_length, content_range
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
    track = _lookup_track(fresh_data, media_type, qn, cid)
    if not track:
        return None
    new_upstream_urls = _dash_upstream_urls(track)
    new_urls = _order_urls_by_health(_dash_candidate_urls(track))
    new_urls, verified_safe = await _filter_eager_safe_dash_urls(new_urls, upstream_urls=new_upstream_urls)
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
            mirror_budget=mirror_budget,
            forbidden_403_hosts=forbidden_403_hosts,
            upstream_urls=new_upstream_urls,
            verified_safe_urls=verified_safe,
        )
    except _DashUpstreamError as exc:
        print(f"[DashProxy] {label} fresh playurl also failed: {exc}")
        return None
    return fetched, new_urls


async def _dash_ip_key(req) -> str:
    """Coarse per-IP bucket across all DASH fragment requests (abuse guard)."""
    return f"{get_client_ip(req)}:dash"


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


@rate_limit(limit=600, window=60, key_func=_dash_ip_key)
@rate_limit(limit=100, window=60, key_func=_dash_frag_key)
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
        track = _lookup_track(dash_data, media_type, qn, cid)
        if not track:
            return Response("Not Found", status=404)

        upstream_urls = _dash_upstream_urls(track)
        urls = _dash_candidate_urls(track)
        if not urls:
            return Response("Not Found: track has no URL", status=404)

        # Order healthy/non-range-shy candidates before slicing the eager SSRF
        # check batch so Tier 2 DNS lookups never block the first fragment.
        urls = _order_urls_by_health(urls)
        want = parsed_range[0]
        urls = [u for u in urls if not _mirror_range_shy_at(urlparse(u).hostname or "", want)] + [
            u for u in urls if _mirror_range_shy_at(urlparse(u).hostname or "", want)
        ]
        urls, verified_safe_urls = await _filter_eager_safe_dash_urls(urls, upstream_urls=upstream_urls)
        if not urls:
            return Response("Forbidden: Invalid proxy target", status=403)
        probe_sample = next(
            (u for u in upstream_urls.intersection(verified_safe_urls) if _is_valid_probe_sample(u)),
            None,
        )

        headers = await _build_dash_cdn_headers()

        # Forward runtime conditional headers from the browser player
        for k, v in request.headers.items():
            if k.lower() in ["if-range", "x-playback-session-id", "if-modified-since", "if-none-match"]:
                headers[k.lower()] = v

        headers["range"] = f"bytes={parsed_range[0]}-{parsed_range[1]}"

        proxy_url = Network.get_media_proxy()
        if probe_sample is not None:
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
            )
        except _DashUpstreamError as exc:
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
            )
            if retry is None:
                return Response("Upstream error", status=502)
            (conn, resp_headers, used_url, content_length, content_range), urls = retry

        host = urlparse(used_url).hostname or "-"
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

        gen_started = False

        async def generate():
            nonlocal conn, host, yielded, used_url, gen_started
            gen_started = True
            same_resumes = 0
            clean = True  # this connection served the whole fragment, start to end
            body_started = time.monotonic()
            try:
                while True:
                    attempt_base = yielded
                    try:
                        # Floor watchdog stays on for video: genuine tarpits (<100KB/s
                        # past grace) fail over to the next mirror transparently.
                        # Audio bitrates are far lower (6-15 KB/s) than the 100 KB/s floor,
                        # so its speed watchdog is disabled (DASH_BODY_IDLE_TIMEOUT 5s
                        # idle stall watchdog still guards dead stalls for both).
                        async for chunk in _yield_dash_body(conn, label, floor_watchdog=(media_type == "video")):
                            yielded += len(chunk)
                            yield chunk
                    except asyncio.CancelledError, GeneratorExit:
                        # Client went away mid-stream: just close upstream.
                        try:
                            await conn.close()
                        except Exception:
                            pass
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
                        try:
                            await conn.close()
                        except Exception:
                            pass
                        _note_mirror_bad(host)
                        kind = "body too slow" if isinstance(exc, _SlowDashBody) else "mid-body cut"
                        if not pending:
                            # No mirrors left: end the stream early WITHOUT
                            # raising. Downstream Content-Length was already
                            # emitted, so the short body surfaces as a length
                            # mismatch and dash.js retries the Range — instead
                            # of a 500 + TaskGroup traceback from re-raising
                            # inside the generator.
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
                        await playback_pool.give(used_url, proxy_url, conn)
                    else:
                        await _quiet_close(conn)
                    return
            finally:
                slot.release()

        gen = generate()
        loop = asyncio.get_running_loop()

        def _on_gen_discard(c=conn, s=slot, lp=loop):
            s.release()
            if not gen_started:
                _schedule_discarded_conn_close(lp, c)

        weakref.finalize(gen, _on_gen_discard)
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
                "etag",
                "last-modified",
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

        # Segments are immutable for a given track+Range, so let the browser
        # cache them aggressively: ABR flapping between renditions then
        # re-requests identical ranges, which become instant cache hits
        # instead of fresh trips over a shaky uplink.
        proxy_resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"

        if resp_headers.status_code in [200, 206]:
            proxy_resp.headers["Content-Type"] = "video/mp4" if media_type == "video" else "audio/mp4"
        return proxy_resp
    except asyncio.CancelledError:
        elapsed = time.monotonic() - started
        if elapsed >= 1.0:
            host_part = f" {host}" if host != "-" else ""
            print(f"[DashProxy] {vid}:{idx} {media_type}/{qn}/{cid}{host_part} abandoned after {elapsed:.1f}s")
        if conn is not None:
            await conn.close()
        raise
    except Exception as exc:
        print(
            f"[DashProxy] proxy_dash error: {vid}:{idx} {media_type}/{qn}/{cid} {host} "
            f"after {time.monotonic() - started:.1f}s: {exc}"
        )
        if conn is not None:
            await conn.close()
        return Response("Upstream error", status=502)
    finally:
        if not stream_handed_off:
            slot.release()
