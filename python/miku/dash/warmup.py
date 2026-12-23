from __future__ import annotations

import asyncio
import contextlib
import struct
import time
from collections import OrderedDict
from weakref import WeakKeyDictionary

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
from miku.services.network import Network

TrackKey = tuple[str, int, str, int, int]
RangeKey = tuple[TrackKey, int, int]

_WARMUP_VIDEO_CODEC_PRIORITIES: dict[str, dict[int, int]] = {
    "auto": {13: 0, 12: 1, 7: 2},
    "av1": {13: 0, 12: 1, 7: 2},
    "hevc": {12: 0, 7: 1, 13: 2},
    "avc": {7: 0, 12: 1, 13: 2},
}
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


def _coerce_nonneg_int(val) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = int(val)
    except TypeError, ValueError:
        return None
    return num if num >= 0 else None


def _parse_index_range(track: dict) -> tuple[int, int] | None:
    sb = track.get("SegmentBase")
    if not isinstance(sb, dict):
        return None
    raw = str(sb.get("indexRange") or "").strip()
    if "-" not in raw:
        return None
    parts = raw.split("-", 1)
    start = _coerce_nonneg_int(parts[0].strip())
    end = _coerce_nonneg_int(parts[1].strip())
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
            qn = _coerce_nonneg_int(track.get("id"))
            cid = _coerce_nonneg_int(track.get("codecid", 0))
            if qn is None or qn <= 0 or qn > _WARMUP_MAX_VIDEO_QN or cid is None or _parse_index_range(track) is None:
                continue
            bw = _coerce_nonneg_int(track.get("bandwidth", 0)) or 0
            codec_groups.setdefault(cid, []).append((qn, cid, bw, track))

        priority = _WARMUP_VIDEO_CODEC_PRIORITIES.get(
            (preferred_codec or "auto").lower(),
            _WARMUP_VIDEO_CODEC_PRIORITIES["auto"],
        )
        for _cid, tracks in sorted(
            codec_groups.items(),
            key=lambda pair: (priority.get(pair[0], 99), pair[0]),
        ):
            best = max(tracks, key=lambda t: (t[0], t[2]))
            selected.append(("video", best[0], best[1], best[3]))
            break

    audios = _normalize_track_urls(dash.get("audio", []))
    if not audios:
        audios = _normalize_track_urls((dash.get("dolby") or {}).get("audio", []))
    if not audios:
        audios = _normalize_track_urls((dash.get("flac") or {}).get("audio", []))

    audio_candidates: list[tuple[int, int, int, dict]] = []
    for track in audios:
        if not isinstance(track, dict):
            continue
        qn = _coerce_nonneg_int(track.get("id"))
        cid = _coerce_nonneg_int(track.get("codecid", 0))
        if qn is None or qn <= 0 or cid is None or _parse_index_range(track) is None:
            continue
        bw = _coerce_nonneg_int(track.get("bandwidth", 0)) or 0
        audio_candidates.append((bw, qn, cid, track))

    if audio_candidates:
        best_audio = max(audio_candidates, key=lambda t: (t[0], t[1]))
        selected.append(("audio", best_audio[1], best_audio[2], best_audio[3]))

    return selected


class DashWarmupCache:
    def __init__(self) -> None:
        self._entries: OrderedDict[RangeKey, tuple[bytes, int | None, float]] = OrderedDict()
        self._total_bytes: int = 0
        self._pending: dict[RangeKey, tuple[asyncio.Event, list[bool]]] = {}
        self._sidx_tables: OrderedDict[TrackKey, tuple[list[tuple[int, int]], float]] = OrderedDict()
        self._tasks: dict[asyncio.Task, tuple[str, int]] = {}

    @property
    def total_bytes(self) -> int:
        return self._total_bytes

    def _evict_expired(self, now: float) -> None:
        expired_keys = [k for k, v in self._entries.items() if v[2] <= now]
        for k in expired_keys:
            data, _, _ = self._entries.pop(k)
            self._total_bytes -= len(data)
        expired_sidx = [k for k, v in self._sidx_tables.items() if v[1] <= now]
        for k in expired_sidx:
            self._sidx_tables.pop(k, None)

    def _enforce_budget(self, max_bytes: int) -> None:
        while self._entries and self._total_bytes > max_bytes:
            _, (data, _, _) = self._entries.popitem(last=False)
            self._total_bytes -= len(data)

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
        self._evict_expired(now)
        key: RangeKey = (track_key, start, end)
        existing = self._entries.pop(key, None)
        if existing is not None:
            self._total_bytes -= len(existing[0])
        self._entries[key] = (data, total_size, now + ttl)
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
                self._entries.pop(exact_key, None)
                self._total_bytes -= len(entry[0])
            else:
                self._entries.move_to_end(exact_key)
                return entry[0], entry[1]

        expired: list[RangeKey] = []
        matched_key: RangeKey | None = None
        matched_val: tuple[bytes, int | None] | None = None
        for key, (data, total_size, exp) in self._entries.items():
            if exp <= now:
                expired.append(key)
                continue
            k_track, c_start, c_end = key
            if k_track == track_key and c_start <= req_start and req_end <= c_end:
                rel_start = req_start - c_start
                rel_end = req_end - c_start + 1
                if rel_end <= len(data):
                    matched_key = key
                    matched_val = (data[rel_start:rel_end], total_size)
                    break

        for key in expired:
            old = self._entries.pop(key, None)
            if old is not None:
                self._total_bytes -= len(old[0])

        if matched_key is not None and matched_val is not None:
            self._entries.move_to_end(matched_key)
            return matched_val
        return None

    def is_cached_or_pending(self, track_key: TrackKey, start: int, end: int) -> bool:
        if self.get(track_key, start, end) is not None:
            return True
        for p_track, p_start, p_end in self._pending:
            if p_track == track_key and p_start <= start and end <= p_end:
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
        self._pending[(track_key, start, end)] = (ev, [active])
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
            self._pending.pop(key, None)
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
        for (p_track, p_start, p_end), (ev, active) in self._pending.items():
            if p_track == track_key and p_start <= req_start and req_end <= p_end:
                if active[0]:
                    wait_ev = ev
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
        for key in [k for k in self._entries if k[0][:2] == target]:
            data, _, _ = self._entries.pop(key)
            self._total_bytes -= len(data)
        for key in [k for k in self._sidx_tables if k[:2] == target]:
            self._sidx_tables.pop(key, None)
        for key in [k for k in self._pending if k[0][:2] == target]:
            ev, _ = self._pending.pop(key)
            ev.set()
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
        self._entries.clear()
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

            from miku.dash.stream import (
                _dash_candidate_urls,
                _dash_conn_bankable,
                _dash_upstream_urls,
                _fetch_dash_track,
                _filter_eager_safe_dash_urls,
                _is_non_media_content_type,
                playback_pool,
            )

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
