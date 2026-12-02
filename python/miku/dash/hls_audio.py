# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import math
import struct
import time

from quart import Response, request

from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.url_signing import sign_dash_track_url, verify_dash_manifest_sig
from miku.dash.common import (
    DASH_PLAYBACK_ATTEMPT_TIMEOUT,
    DASH_PLAYBACK_MIRROR_BUDGET,
    _build_dash_cdn_headers,
    _is_safe_dash_url_async,
    _is_valid_vid,
    _order_urls_by_health,
)
from miku.dash.fetch import _load_dash_data, _normalize_track_urls, _refresh_dash_data
from miku.dash.mpd import _coerce_nonneg_int, _sb_initialization_range
from miku.dash.stream import (
    _dash_candidate_urls,
    _DashUpstreamError,
    _fetch_dash_track,
    _quiet_close,
    playback_pool,
)
from miku.state import Network, app

_HLS_MIME = "application/vnd.apple.mpegurl"
_MAX_SIDX_FETCH_BYTES = 2 * 1024 * 1024
_HLS_AUDIO_FRESH_COOLDOWN = 30.0
_hls_fresh_at: dict[str, float] = {}


def _parse_range_end(raw: str | None) -> int | None:
    if not raw or "-" not in str(raw):
        return None
    left, right = str(raw).split("-", 1)
    try:
        start = int(left.strip())
        end = int(right.strip())
    except ValueError:
        return None
    if start < 0 or end < start:
        return None
    return end


def _parse_range_bounds(raw: str | None) -> tuple[int, int] | None:
    if not raw or "-" not in str(raw):
        return None
    left, right = str(raw).split("-", 1)
    try:
        start = int(left.strip())
        end = int(right.strip())
    except ValueError:
        return None
    if start < 0 or end < start:
        return None
    return start, end


def parse_sidx_segments(buf: bytes, index_start: int) -> list[tuple[int, int, float]] | None:
    if not buf or index_start < 0 or index_start + 8 > len(buf):
        return None
    box_size, box_type = struct.unpack_from(">I4s", buf, index_start)
    if box_type != b"sidx":
        return None
    header_len = 8
    if box_size == 1:
        if index_start + 16 > len(buf):
            return None
        box_size = struct.unpack_from(">Q", buf, index_start + 8)[0]
        header_len = 16
    elif box_size == 0:
        box_size = len(buf) - index_start
    box_end = index_start + box_size
    if box_end > len(buf) or index_start + header_len + 12 > box_end:
        return None
    offset = index_start + header_len
    version = buf[offset]
    offset += 4
    _ref_id, timescale = struct.unpack_from(">II", buf, offset)
    offset += 8
    if timescale <= 0:
        return None
    if version == 0:
        if offset + 8 > box_end:
            return None
        _ept, first_offset = struct.unpack_from(">II", buf, offset)
        offset += 8
    elif version == 1:
        if offset + 16 > box_end:
            return None
        _ept, first_offset = struct.unpack_from(">QQ", buf, offset)
        offset += 16
    else:
        return None
    if offset + 4 > box_end:
        return None
    _reserved, ref_count = struct.unpack_from(">HH", buf, offset)
    offset += 4
    if ref_count <= 0 or offset + ref_count * 12 > box_end:
        return None
    cursor = box_end + first_offset
    segments: list[tuple[int, int, float]] = []
    for _ in range(ref_count):
        ref_word, subseg_dur, _sap = struct.unpack_from(">III", buf, offset)
        offset += 12
        ref_type = (ref_word >> 31) & 1
        ref_size = ref_word & 0x7FFFFFFF
        if ref_type != 0 or ref_size <= 0 or subseg_dur <= 0:
            return None
        seg_start = cursor
        seg_end = cursor + ref_size - 1
        segments.append((seg_start, seg_end, subseg_dur / timescale))
        cursor += ref_size
    return segments if segments else None


def generate_audio_hls_playlist(track_url: str, init_end: int, segments: list[tuple[int, int, float]]) -> str:
    target = 1
    for _, _, dur in segments:
        target = max(target, int(math.ceil(dur)))
    sep = "&" if "?" in track_url else "?"
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        f"#EXT-X-TARGETDURATION:{target}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        "#EXT-X-INDEPENDENT-SEGMENTS",
        f'#EXT-X-MAP:URI="{track_url}",BYTERANGE="{init_end + 1}@0"',
    ]
    for idx, (seg_start, seg_end, dur) in enumerate(segments):
        lines.append(f"#EXTINF:{dur:.3f},")
        lines.append(f"#EXT-X-BYTERANGE:{seg_end - seg_start + 1}@{seg_start}")
        lines.append(f"{track_url}{sep}seg={idx}")
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def _select_hls_audio_track(dash_data: dict) -> dict | None:
    dash = (dash_data or {}).get("dash") or {}
    audios = _normalize_track_urls(dash.get("audio", []))
    if not audios:
        audios = _normalize_track_urls((dash.get("dolby") or {}).get("audio", []))
    if not audios:
        audios = _normalize_track_urls((dash.get("flac") or {}).get("audio", []))
    valid = []
    for track in audios:
        if not isinstance(track, dict):
            continue
        qn = _coerce_nonneg_int(track.get("id"))
        cid = _coerce_nonneg_int(track.get("codecid", 0))
        sb = track.get("SegmentBase")
        if qn is None or qn <= 0 or cid is None or not isinstance(sb, dict):
            continue
        if not sb.get("indexRange"):
            continue
        valid.append(track)
    if not valid:
        return None
    valid.sort(key=lambda t: int(t.get("bandwidth", 0) or 0), reverse=True)
    return valid[0]


async def _fetch_sidx_bytes(urls: list[str], index_end: int, label: str) -> bytes | None:
    import asyncio

    verdicts = await asyncio.gather(*(_is_safe_dash_url_async(u) for u in urls))
    safe_urls = _order_urls_by_health([u for u, ok in zip(urls, verdicts, strict=False) if ok])
    if not safe_urls:
        return None
    headers = await _build_dash_cdn_headers()
    headers["range"] = f"bytes=0-{index_end}"
    proxy_url = Network.get_proxy()
    try:
        conn, _resp_headers, _used_url, _cl, _cr = await _fetch_dash_track(
            safe_urls,
            headers,
            proxy_url,
            label,
            attempt_timeout=DASH_PLAYBACK_ATTEMPT_TIMEOUT,
            reuse_pool=playback_pool,
            mirror_budget=DASH_PLAYBACK_MIRROR_BUDGET,
        )
    except _DashUpstreamError:
        return None
    buf = bytearray()
    try:
        async for chunk in conn.iter_chunks():
            if not chunk:
                continue
            buf.extend(chunk)
            if len(buf) > _MAX_SIDX_FETCH_BYTES:
                return None
    except Exception as exc:
        print(f"[DashProxy] {label} sidx read error: {exc}")
        return None
    finally:
        await _quiet_close(conn)
    return bytes(buf)


@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("dash_manifest"))
async def _video_audio_hls_impl(vid: str, idx: int):
    if not _is_valid_vid(vid) or idx < 0:
        return Response("Bad Request", status=400)
    dash_data = None
    if request.args.get("fresh") == "1":
        key = f"{vid}_{idx}"
        now = time.monotonic()
        last = _hls_fresh_at.get(key)
        if last is None or now - last >= _HLS_AUDIO_FRESH_COOLDOWN:
            _hls_fresh_at[key] = now
            dash_data = await _refresh_dash_data(vid, idx)
    if dash_data is None:
        dash_data = await _load_dash_data(vid, idx)
    track = _select_hls_audio_track(dash_data) if dash_data else None
    if not track:
        return Response("Not Found", status=404)
    qn = _coerce_nonneg_int(track.get("id"))
    cid = _coerce_nonneg_int(track.get("codecid", 0))
    sb = track["SegmentBase"]
    init_end = _parse_range_end(_sb_initialization_range(sb))
    idx_bounds = _parse_range_bounds(sb.get("indexRange"))
    if qn is None or cid is None or init_end is None or idx_bounds is None:
        return Response("Not Found", status=404)
    index_start, index_end = idx_bounds
    if index_end >= _MAX_SIDX_FETCH_BYTES:
        return Response("Not Found", status=404)
    urls = _dash_candidate_urls(track)
    if not urls:
        return Response("Not Found", status=404)
    sidx_buf = await _fetch_sidx_bytes(urls, index_end, f"{vid}:{idx} audio-hls/{qn}/{cid}")
    if not sidx_buf:
        return Response("Upstream error", status=502)
    segments = parse_sidx_segments(sidx_buf, index_start)
    if not segments:
        return Response("Not Found", status=404)
    track_url = f"{sign_dash_track_url(vid, idx, 'audio', qn, cid)}.m4s"
    playlist = generate_audio_hls_playlist(track_url, init_end, segments)
    resp = Response(playlist, content_type=_HLS_MIME)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/video/dash/s/<sig>/<vid>/<int:idx>/audio.m3u8")
@app.route("/video/dash/<vid>/<int:idx>/audio.m3u8")
async def video_audio_hls_view(vid, idx, sig=None):
    if not verify_dash_manifest_sig(sig, vid, idx):
        return Response("Forbidden", status=403)
    return await _video_audio_hls_impl(vid, idx)
