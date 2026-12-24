from __future__ import annotations

import asyncio
import contextlib
import heapq
import struct
import time
from collections import OrderedDict
from weakref import WeakKeyDictionary

from miku.core.coercion import parse_optional_int
from miku.dash.common import (
    DASH_BODY_IDLE_TIMEOUT,
    DASH_PLAYBACK_ATTEMPT_TIMEOUT,
    DASH_PLAYBACK_MIRROR_BUDGET,
    DASH_WARMUP_MAX_HEADER_BYTES,
    DASH_WARMUP_MAX_SEGMENT_BYTES,
    DASH_WARMUP_TTL_SEC,
    _build_dash_cdn_headers,
    _get_dash_warmup_cache_bytes,
    _get_dash_warmup_enabled,
    _get_dash_warmup_max_concurrent,
    _order_urls_by_health,
    _parse_content_range_full,
)
from miku.dash.fetch import _normalize_track_urls
from miku.dash.tracks import select_playback_audio_tracks, sort_video_codec_groups
from miku.services.network import Network

TrackKey = tuple[str, int, str, int, int]
RangeKey = tuple[TrackKey, int, int]

_WARMUP_MAX_VIDEO_QN = 80
_WARMUP_SIDX_TABLE_MAX = 256
_WARMUP_WAIT_TIMEOUT = 1.5
_WARMUP_ACQUIRE_TIMEOUT = 1.0
_WARMUP_FILL_TIMEOUT = 12.0

_loop_semaphores: WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]] = WeakKeyDictionary()


def _get_warmup_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    limit = _get_dash_warmup_max_concurrent()
    entry = _loop_semaphores.get(loop)
    if entry is not None and entry[0] == limit:
        return entry[1]
    sem = asyncio.Semaphore(limit)
    _loop_semaphores[loop] = (limit, sem)
    return sem


def _parse_index_range(track: dict) -> tuple[int, int] | None:
    sb = track.get("SegmentBase")
    if not isinstance(sb, dict):
        return None
    raw = str(sb.get("indexRange") or "").strip()
    if "-" not in raw:
        return None
    parts = raw.split("-", 1)
    start = parse_optional_int(parts[0].strip(), min_value=0)
    end = parse_optional_int(parts[1].strip(), min_value=0)
    if start is None or end is None or end < start:
        return None
    return start, end


def parse_sidx_segments(
    buf: bytes,
    index_start: int,
    *,
    buf_offset: int = 0,
) -> list[tuple[int, int]] | None:
    if not buf or index_start < buf_offset:
        return None
    rel_start = index_start - buf_offset
    if rel_start + 8 > len(buf):
        return None

    box_size, box_type = struct.unpack_from(">I4s", buf, rel_start)
    if box_type != b"sidx":
        return None

    header_len = 8
    if box_size == 1:
        if rel_start + 16 > len(buf):
            return None
        box_size = struct.unpack_from(">Q", buf, rel_start + 8)[0]
        header_len = 16
    elif box_size == 0:
        box_size = len(buf) - rel_start

    box_end = rel_start + box_size
    if box_size < header_len + 16 or box_end > len(buf):
        return None

    cursor = rel_start + header_len
    version = buf[cursor]
    cursor += 4

    if cursor + 8 > box_end:
        return None
    cursor += 8

    if version == 0:
        if cursor + 8 > box_end:
            return None
        first_offset = struct.unpack_from(">I", buf, cursor + 4)[0]
        cursor += 8
    elif version == 1:
        if cursor + 16 > box_end:
            return None
        first_offset = struct.unpack_from(">Q", buf, cursor + 8)[0]
        cursor += 16
    else:
        return None

    if cursor + 4 > box_end:
        return None
    ref_count = struct.unpack_from(">H", buf, cursor + 2)[0]
    cursor += 4

    if ref_count == 0 or cursor + ref_count * 12 > box_end:
        return None

    segments: list[tuple[int, int]] = []
    offset = index_start + box_size + first_offset
    for _ in range(ref_count):
        word0 = struct.unpack_from(">I", buf, cursor)[0]
        ref_type = (word0 >> 31) & 1
        ref_size = word0 & 0x7FFFFFFF
        cursor += 12
        if ref_size == 0:
            return None
        seg_end = offset + ref_size - 1
        if ref_type == 0:
            segments.append((offset, seg_end))
        offset = seg_end + 1

    return segments or None


def select_warmup_tracks(
    dash_data: dict,
    *,
    audio_only: bool = False,
    preferred_codec: str = "auto",
) -> list[tuple[str, int, int, dict]]:
    if not isinstance(dash_data, dict):
        return []
    dash = dash_data.get("dash")
    if not isinstance(dash, dict):
        return []

    selected: list[tuple[str, int, int, dict]] = []

    if not audio_only:
        videos = _normalize_track_urls(dash.get("video", []))
        codec_groups: dict[int, list[tuple[int, int, int, dict]]] = {}
        for track in videos:
            if not isinstance(track, dict):
                continue
            qn = parse_optional_int(track.get("id"), min_value=0)
            cid = parse_optional_int(track.get("codecid", 0), min_value=0)
            if qn is None or qn <= 0 or qn > _WARMUP_MAX_VIDEO_QN or cid is None or _parse_index_range(track) is None:
                continue
            bw = parse_optional_int(track.get("bandwidth", 0), min_value=0) or 0
            codec_groups.setdefault(cid, []).append((qn, cid, bw, track))

        for _cid, tracks in sort_video_codec_groups(codec_groups, preferred_codec):
            best = max(tracks, key=lambda t: (t[0], t[2]))
            selected.append(("video", best[0], best[1], best[3]))
            break

    audios = select_playback_audio_tracks(dash)

    audio_candidates: list[tuple[int, int, int, dict]] = []
    for track in audios:
        if not isinstance(track, dict):
            continue
        qn = parse_optional_int(track.get("id"), min_value=0)
        cid = parse_optional_int(track.get("codecid", 0), min_value=0)
        if qn is None or qn <= 0 or cid is None or _parse_index_range(track) is None:
            continue
        bw = parse_optional_int(track.get("bandwidth", 0), min_value=0) or 0
        audio_candidates.append((bw, qn, cid, track))

    if audio_candidates:
        best_audio = max(audio_candidates, key=lambda t: (t[0], t[1]))
        selected.append(("audio", best_audio[1], best_audio[2], best_audio[3]))

    return selected


class DashWarmupCache:
    def __init__(self) -> None:
        self._entries: OrderedDict[RangeKey, tuple[bytes, int | None, float]] = OrderedDict()
        self._entries_by_track: dict[TrackKey, set[RangeKey]] = {}
        self._expiry_heap: list[tuple[float, RangeKey]] = []
        self._total_bytes: int = 0
        self._pending: dict[RangeKey, tuple[asyncio.Event, list[bool]]] = {}
        self._pending_by_track: dict[TrackKey, set[RangeKey]] = {}
        self._sidx_tables: OrderedDict[TrackKey, tuple[list[tuple[int, int]], float]] = OrderedDict()
        self._tasks: dict[asyncio.Task, tuple[str, int]] = {}

    @property
    def total_bytes(self) -> int:
        return self._total_bytes

    def _remove_entry(self, key: RangeKey) -> tuple[bytes, int | None, float] | None:
        old = self._entries.pop(key, None)
        if old is None:
            return None
        self._total_bytes -= len(old[0])
        bucket = self._entries_by_track.get(key[0])
        if bucket is not None:
            bucket.discard(key)
            if not bucket:
                del self._entries_by_track[key[0]]
        return old

    def _remove_pending(self, key: RangeKey) -> tuple[asyncio.Event, list[bool]] | None:
        old = self._pending.pop(key, None)
        if old is None:
            return None
        bucket = self._pending_by_track.get(key[0])
        if bucket is not None:
            bucket.discard(key)
            if not bucket:
                del self._pending_by_track[key[0]]
        return old

    def _evict_expired_bounded(self, now: float, *, max_steps: int = 16) -> None:
        steps = 0
        while self._expiry_heap and steps < max_steps and self._expiry_heap[0][0] <= now:
            _, key = heapq.heappop(self._expiry_heap)
            steps += 1
            cur = self._entries.get(key)
            if cur is not None and cur[2] <= now:
                self._remove_entry(key)
        if len(self._expiry_heap) > max(64, len(self._entries) * 4):
            self._expiry_heap = [(entry[2], key) for key, entry in self._entries.items()]
            heapq.heapify(self._expiry_heap)

    def _enforce_budget(self, max_bytes: int) -> None:
        while self._entries and self._total_bytes > max_bytes:
            oldest_key, (data, _, _) = self._entries.popitem(last=False)
            self._total_bytes -= len(data)
            bucket = self._entries_by_track.get(oldest_key[0])
            if bucket is not None:
                bucket.discard(oldest_key)
                if not bucket:
                    del self._entries_by_track[oldest_key[0]]

    def put(
        self,
        track_key: TrackKey,
        start: int,
        end: int,
        data: bytes,
        *,
        total_size: int | None = None,
        ttl: float = DASH_WARMUP_TTL_SEC,
        max_bytes: int | None = None,
    ) -> bool:
        budget = _get_dash_warmup_cache_bytes() if max_bytes is None else max_bytes
        if budget <= 0 or not data or len(data) > budget:
            return False
        now = time.monotonic()
        self._evict_expired_bounded(now)
        key: RangeKey = (track_key, start, end)
        self._remove_entry(key)
        expires_at = now + ttl
        self._entries[key] = (data, total_size, expires_at)
        self._entries_by_track.setdefault(track_key, set()).add(key)
        heapq.heappush(self._expiry_heap, (expires_at, key))
        self._total_bytes += len(data)
        self._enforce_budget(budget)
        return True

    def get(
        self,
        track_key: TrackKey,
        req_start: int,
        req_end: int,
    ) -> tuple[bytes, int | None] | None:
        if req_start < 0 or req_end < req_start:
            return None
        now = time.monotonic()
        exact_key: RangeKey = (track_key, req_start, req_end)
        entry = self._entries.get(exact_key)
        if entry is not None:
            if entry[2] <= now:
                self._remove_entry(exact_key)
            else:
                self._entries.move_to_end(exact_key)
                return entry[0], entry[1]

        bucket = self._entries_by_track.get(track_key)
        if not bucket:
            return None

        expired: list[RangeKey] = []
        matched_key: RangeKey | None = None
        matched_val: tuple[bytes, int | None] | None = None
        for key in list(bucket):
            item = self._entries.get(key)
            if item is None:
                expired.append(key)
                continue
            data, total_size, exp = item
            if exp <= now:
                expired.append(key)
                continue
            _, c_start, c_end = key
            if c_start <= req_start and req_end <= c_end:
                rel_start = req_start - c_start
                rel_end = req_end - c_start + 1
                if rel_end <= len(data):
                    matched_key = key
                    matched_val = (data[rel_start:rel_end], total_size)
                    break

        for key in expired:
            self._remove_entry(key)

        if matched_key is not None and matched_val is not None:
            self._entries.move_to_end(matched_key)
            return matched_val
        return None

    def is_cached_or_pending(self, track_key: TrackKey, start: int, end: int) -> bool:
        if self.get(track_key, start, end) is not None:
            return True
        bucket = self._pending_by_track.get(track_key)
        if not bucket:
            return False
        for _, p_start, p_end in bucket:
            if p_start <= start and end <= p_end:
                return True
        return False

    def begin_pending(
        self,
        track_key: TrackKey,
        start: int,
        end: int,
        *,
        active: bool = True,
    ) -> asyncio.Event | None:
        if self.is_cached_or_pending(track_key, start, end):
            return None
        ev = asyncio.Event()
        key: RangeKey = (track_key, start, end)
        self._pending[key] = (ev, [active])
        self._pending_by_track.setdefault(track_key, set()).add(key)
        return ev

    def mark_pending_active(self, track_key: TrackKey, start: int, end: int, token: asyncio.Event) -> None:
        entry = self._pending.get((track_key, start, end))
        if entry is not None and entry[0] is token:
            entry[1][0] = True

    def end_pending(
        self,
        track_key: TrackKey,
        start: int,
        end: int,
        *,
        token: asyncio.Event | None = None,
    ) -> None:
        key: RangeKey = (track_key, start, end)
        entry = self._pending.get(key)
        if entry is not None and (token is None or entry[0] is token):
            self._remove_pending(key)
            entry[0].set()
        elif token is not None:
            token.set()

    async def get_or_wait(
        self,
        track_key: TrackKey,
        req_start: int,
        req_end: int,
        *,
        wait_timeout: float = _WARMUP_WAIT_TIMEOUT,
    ) -> tuple[bytes, int | None] | None:
        hit = self.get(track_key, req_start, req_end)
        if hit is not None:
            return hit

        wait_ev: asyncio.Event | None = None
        bucket = self._pending_by_track.get(track_key)
        if bucket:
            for key in bucket:
                _, p_start, p_end = key
                if p_start <= req_start and req_end <= p_end:
                    pending_entry = self._pending.get(key)
                    if pending_entry is not None and pending_entry[1][0]:
                        wait_ev = pending_entry[0]
                    break
        if wait_ev is None or wait_timeout <= 0:
            return None

        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wait_ev.wait(), timeout=wait_timeout)
        return self.get(track_key, req_start, req_end)

    def put_sidx(
        self,
        track_key: TrackKey,
        segments: list[tuple[int, int]],
        *,
        ttl: float = DASH_WARMUP_TTL_SEC,
    ) -> None:
        if not segments:
            return
        now = time.monotonic()
        self._sidx_tables[track_key] = (segments, now + ttl)
        self._sidx_tables.move_to_end(track_key)
        while len(self._sidx_tables) > _WARMUP_SIDX_TABLE_MAX:
            self._sidx_tables.popitem(last=False)

    def get_sidx(self, track_key: TrackKey) -> list[tuple[int, int]] | None:
        entry = self._sidx_tables.get(track_key)
        if entry is None:
            return None
        if entry[1] <= time.monotonic():
            self._sidx_tables.pop(track_key, None)
            return None
        self._sidx_tables.move_to_end(track_key)
        return entry[0]

    def track_task(self, task: asyncio.Task, vid: str, idx: int) -> None:
        self._tasks[task] = (str(vid), int(idx))
        task.add_done_callback(self._tasks.pop)

    def invalidate_video(self, vid: str, idx: int) -> None:
        target = (str(vid), int(idx))
        for track_key in [tk for tk in self._entries_by_track if tk[:2] == target]:
            for key in list(self._entries_by_track.get(track_key) or ()):
                self._remove_entry(key)
        for key in [k for k in self._sidx_tables if k[:2] == target]:
            self._sidx_tables.pop(key, None)
        for track_key in [tk for tk in self._pending_by_track if tk[:2] == target]:
            for key in list(self._pending_by_track.get(track_key) or ()):
                removed = self._remove_pending(key)
                if removed is not None:
                    removed[0].set()
        for task, task_target in list(self._tasks.items()):
            if task_target == target and not task.done():
                task.cancel()

    async def close(self) -> None:
        tasks = list(self._tasks.keys())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        for ev, _ in list(self._pending.values()):
            ev.set()
        self._pending.clear()
        self._pending_by_track.clear()
        self._entries.clear()
        self._entries_by_track.clear()
        self._expiry_heap.clear()
        self._sidx_tables.clear()
        self._total_bytes = 0


dash_warmup_cache = DashWarmupCache()


async def _fetch_range_into_cache(
    track_key: TrackKey,
    track: dict,
    start: int,
    end: int,
    *,
    allow_wait: bool = True,
) -> bytes | None:
    expected_len = end - start + 1
    if expected_len <= 0:
        return None
    token = dash_warmup_cache.begin_pending(track_key, start, end, active=False)
    if token is None:
        return None

    sem = _get_warmup_semaphore()
    acquired = False
    conn = None
    try:
        async with asyncio.timeout(_WARMUP_FILL_TIMEOUT):
            if not allow_wait and sem.locked():
                return None
            async with asyncio.timeout(_WARMUP_ACQUIRE_TIMEOUT):
                await sem.acquire()
            acquired = True
            dash_warmup_cache.mark_pending_active(track_key, start, end, token)

            from miku.dash import fetch as dash_fetch
            from miku.dash import stream as dash_stream
            from miku.dash.stream import (
                _dash_candidate_urls,
                _dash_conn_bankable,
                _dash_upstream_urls,
                _fetch_dash_track,
                _filter_eager_safe_dash_urls,
                _get_or_build_candidate_plan,
                _is_non_media_content_type,
                playback_pool,
            )

            vid_key, idx_key, media_type_key, qn_key, cid_key = track_key
            compiled_entry = dash_fetch._dash_mem.get(dash_fetch._dash_cache_key(vid_key, idx_key))
            if (
                compiled_entry is not None
                and dash_stream._dash_candidate_urls is dash_stream._DEFAULT_DASH_CANDIDATE_URLS
            ):
                plan = _get_or_build_candidate_plan(compiled_entry, media_type_key, qn_key, cid_key, track)
                upstream_urls = plan.upstream_urls
                ordered = _order_urls_by_health(plan.candidate_pairs)
                candidate_urls = [u for u, _ in ordered] if ordered and isinstance(ordered[0], tuple) else list(ordered)
            else:
                upstream_urls = _dash_upstream_urls(track)
                candidate_urls = _order_urls_by_health(_dash_candidate_urls(track))
            urls, verified_safe = await _filter_eager_safe_dash_urls(candidate_urls, upstream_urls=upstream_urls)
            if not urls:
                return None

            headers = await _build_dash_cdn_headers()
            headers["range"] = f"bytes={start}-{end}"
            proxy_url = Network.get_media_proxy()
            label = f"warmup:{track_key[0]}:{track_key[1]} {track_key[2]}/{track_key[3]}/{track_key[4]}"

            conn, resp_headers, used_url, _, content_range = await _fetch_dash_track(
                urls,
                headers,
                proxy_url,
                label,
                attempt_timeout=DASH_PLAYBACK_ATTEMPT_TIMEOUT,
                reuse_pool=playback_pool,
                mirror_budget=DASH_PLAYBACK_MIRROR_BUDGET,
                upstream_urls=upstream_urls,
                verified_safe_urls=verified_safe,
                hedge_delay=0.0,
            )
            if (
                conn is None
                or resp_headers.status_code not in (200, 206)
                or _is_non_media_content_type(resp_headers.headers)
            ):
                return None

            cr_start, cr_end, cr_total = _parse_content_range_full(
                content_range or resp_headers.headers.get("content-range")
            )
            if resp_headers.status_code == 206:
                if cr_start is not None and cr_start != start:
                    return None
                if cr_end is not None and cr_end < end:
                    return None
            if resp_headers.status_code == 200 and start != 0:
                return None
            if cr_total is not None and cr_total <= end:
                return None

            buf = bytearray()
            chunks = conn.iter_chunks()
            while len(buf) < expected_len:
                try:
                    chunk = await asyncio.wait_for(chunks.__anext__(), timeout=DASH_BODY_IDLE_TIMEOUT)
                except StopAsyncIteration:
                    break
                if not chunk:
                    continue
                remaining = expected_len - len(buf)
                if len(chunk) > remaining:
                    buf.extend(chunk[:remaining])
                    break
                buf.extend(chunk)

            if len(buf) != expected_len:
                return None

            head = bytes(buf[:32]).lstrip().lower()
            if head.startswith((b"<!doctype", b"<html", b"<?xml")):
                return None

            if _dash_conn_bankable(conn, resp_headers, len(buf)):
                handed_off = conn
                conn = None
                await playback_pool.give(used_url, proxy_url, handed_off)

            payload = bytes(buf)
            dash_warmup_cache.put(track_key, start, end, payload, total_size=cr_total)
            return payload
    except asyncio.CancelledError:
        raise
    except Exception:
        return None
    finally:
        try:
            if conn is not None:
                with contextlib.suppress(Exception):
                    await conn.close()
        finally:
            if acquired:
                sem.release()
            dash_warmup_cache.end_pending(track_key, start, end, token=token)


async def _warmup_track_worker(track_key: TrackKey, track: dict) -> None:
    index_bounds = _parse_index_range(track)
    if index_bounds is None:
        return
    index_start, index_end = index_bounds
    if index_end + 1 > DASH_WARMUP_MAX_HEADER_BYTES:
        return

    header_bytes = await _fetch_range_into_cache(track_key, track, 0, index_end, allow_wait=True)
    if not header_bytes:
        return

    segments = parse_sidx_segments(header_bytes, index_start)
    if not segments:
        return
    dash_warmup_cache.put_sidx(track_key, segments)

    seg0_start, seg0_end = segments[0]
    if seg0_end - seg0_start + 1 > DASH_WARMUP_MAX_SEGMENT_BYTES:
        return
    await _fetch_range_into_cache(track_key, track, seg0_start, seg0_end, allow_wait=True)


def schedule_dash_warmup(
    vid: str,
    idx: int,
    dash_data: dict,
    *,
    audio_only: bool = False,
    preferred_codec: str = "auto",
) -> None:
    if not _get_dash_warmup_enabled() or _get_dash_warmup_cache_bytes() <= 0:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    tracks = select_warmup_tracks(dash_data, audio_only=audio_only, preferred_codec=preferred_codec)
    for media_type, qn, cid, track in tracks:
        track_key: TrackKey = (str(vid), int(idx), media_type, qn, cid)
        index_bounds = _parse_index_range(track)
        if index_bounds is None:
            continue
        if dash_warmup_cache.is_cached_or_pending(track_key, 0, index_bounds[1]):
            continue
        task = loop.create_task(_warmup_track_worker(track_key, track))
        dash_warmup_cache.track_task(task, str(vid), int(idx))


def schedule_next_segment_prefetch(
    vid: str,
    idx: int,
    media_type: str,
    qn: int,
    cid: int,
    track: dict,
    requested_start: int,
) -> None:
    if not _get_dash_warmup_enabled() or _get_dash_warmup_cache_bytes() <= 0:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    track_key: TrackKey = (str(vid), int(idx), str(media_type), int(qn), int(cid))
    segments = dash_warmup_cache.get_sidx(track_key)
    if not segments:
        return

    next_seg: tuple[int, int] | None = None
    for i, (seg_start, seg_end) in enumerate(segments):
        if seg_start <= requested_start <= seg_end:
            if i + 1 < len(segments):
                next_seg = segments[i + 1]
            break
    if next_seg is None:
        return

    next_start, next_end = next_seg
    if next_end - next_start + 1 > DASH_WARMUP_MAX_SEGMENT_BYTES:
        return
    if dash_warmup_cache.is_cached_or_pending(track_key, next_start, next_end):
        return

    sem = _get_warmup_semaphore()
    if sem.locked():
        return

    task = loop.create_task(_fetch_range_into_cache(track_key, track, next_start, next_end, allow_wait=False))
    dash_warmup_cache.track_task(task, str(vid), int(idx))
