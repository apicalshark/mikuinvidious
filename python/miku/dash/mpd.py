# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later


import time
from collections import OrderedDict
from xml.sax.saxutils import escape

from quart import Response, request

from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.url_signing import sign_dash_track_url, verify_dash_manifest_sig
from miku.dash.common import _is_valid_vid
from miku.dash.fetch import _load_dash_data, _normalize_track_urls, _refresh_dash_data
from miku.dash.warmup import dash_warmup_cache, schedule_dash_warmup
from miku.state import app


def _sb_initialization_range(sb: dict) -> str:
    """Extract the ``Initialization`` byte range from a SegmentBase node.

    Bilibili returns ``Initialization`` either as a plain string (``"0-123"``)
    or as an object (``{"range": "0-123"}``). Handle both.
    """
    init = sb.get("Initialization") or sb.get("initialization")
    if isinstance(init, dict):
        return str(init.get("range") or init.get("indexRange") or "0-999")
    if isinstance(init, str) and init:
        return init
    return "0-999"


def _xml_attr(val) -> str:
    return escape(str(val), {'"': "&quot;", "'": "&apos;"})


def _xml_text(val) -> str:
    return escape(str(val))


def _coerce_nonneg_int(val) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = int(val)
    except TypeError, ValueError:
        return None
    return num if num >= 0 else None


_VIDEO_CODEC_PRIORITIES: dict[str, dict[int, int]] = {
    "auto": {13: 0, 12: 1, 7: 2},
    "av1": {13: 0, 12: 1, 7: 2},
    "hevc": {12: 0, 7: 1, 13: 2},
    "avc": {7: 0, 12: 1, 13: 2},
}


def generate_vod_mpd(vid, idx, dash_data, *, audio_only: bool = False, preferred_codec: str = "auto") -> str | None:
    """Generate an ``isoff-on-demand`` MPD for dash.js playback."""
    if not dash_data or not isinstance(dash_data, dict):
        return None
    dash = dash_data.get("dash") or {}
    if not dash:
        return None

    duration = dash.get("duration", 0) or 0
    min_buffer = dash.get("minBufferTime", 1.5)
    period_dur = f' mediaPresentationDuration="PT{_xml_attr(duration)}S"' if duration else ""

    mpd = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" profiles="urn:mpeg:dash:profile:isoff-on-demand:2011" type="static"{period_dur} minBufferTime="PT{_xml_attr(min_buffer)}S">',
        '  <Period id="1" start="PT0S">',
    ]

    total_reps = 0
    as_id = 1

    # --- Video adaptation sets (one per codec) ---
    videos = [] if audio_only else _normalize_track_urls(dash.get("video", []))
    if videos:
        codec_groups: OrderedDict[int, list[tuple[int, int, dict]]] = OrderedDict()
        for video_track in videos:
            if not isinstance(video_track, dict):
                continue
            qn = _coerce_nonneg_int(video_track.get("id"))
            codecid = _coerce_nonneg_int(video_track.get("codecid", 0))
            if qn is None or qn <= 0 or codecid is None:
                continue
            codec_groups.setdefault(codecid, []).append((qn, codecid, video_track))
        priority = _VIDEO_CODEC_PRIORITIES.get((preferred_codec or "auto").lower(), _VIDEO_CODEC_PRIORITIES["auto"])
        for _codecid, tracks in sorted(
            codec_groups.items(),
            key=lambda pair: (priority.get(pair[0], 99), pair[0]),
        ):
            codecs_str = tracks[0][2].get("codecs") or "avc1.64001F"
            rep_lines: list[str] = []
            for qn, cid, video_track in tracks:
                bandwidth = video_track.get("bandwidth", 0)
                width = video_track.get("width", 0)
                height = video_track.get("height", 0)
                frame_rate = video_track.get("frameRate") or video_track.get("frame_rate") or "24"
                if not isinstance(video_track.get("SegmentBase"), dict):
                    continue
                sb = video_track["SegmentBase"]
                init_range = _sb_initialization_range(sb)
                index_range = sb.get("indexRange", "")
                if not index_range:
                    continue
                track_codecs = video_track.get("codecs") or codecs_str
                rep_lines.append(
                    f'      <Representation id="video_{_xml_attr(qn)}_{_xml_attr(cid)}" codecs="{_xml_attr(track_codecs)}" bandwidth="{_xml_attr(bandwidth)}" width="{_xml_attr(width)}" height="{_xml_attr(height)}" frameRate="{_xml_attr(frame_rate)}">'
                )
                rep_lines.append(
                    f"        <BaseURL>{_xml_text(sign_dash_track_url(vid, idx, 'video', qn, cid))}</BaseURL>"
                )
                rep_lines.append(f'        <SegmentBase indexRange="{_xml_attr(index_range)}" indexRangeExact="true">')
                rep_lines.append(f'          <Initialization range="{_xml_attr(init_range)}"/>')
                rep_lines.append("        </SegmentBase>")
                rep_lines.append("      </Representation>")
            if rep_lines:
                mpd.append(
                    f'    <AdaptationSet id="{as_id}" contentType="video" mimeType="video/mp4"'
                    f' codecs="{_xml_attr(codecs_str)}" segmentAlignment="true"'
                    f' subsegmentAlignment="true" startWithSAP="1">'
                )
                mpd.extend(rep_lines)
                mpd.append("    </AdaptationSet>")
                as_id += 1
                total_reps += len(rep_lines)

    # --- Audio adaptation set ---
    audios = _normalize_track_urls(dash.get("audio", []))
    if not audios:
        audios = _normalize_track_urls((dash.get("dolby") or {}).get("audio", []))
    if not audios:
        audios = _normalize_track_urls((dash.get("flac") or {}).get("audio", []))
    if audios:
        audios = sorted(
            audios,
            key=lambda a: int(a.get("bandwidth", 0) or 0) if isinstance(a, dict) else 0,
            reverse=True,
        )
        rep_lines = []
        for audio_track in audios:
            if not isinstance(audio_track, dict):
                continue
            qn = _coerce_nonneg_int(audio_track.get("id"))
            cid = _coerce_nonneg_int(audio_track.get("codecid", 0))
            bandwidth = audio_track.get("bandwidth", 0)
            codecs = audio_track.get("codecs") or "mp4a.40.2"
            if qn is None or qn <= 0 or cid is None or not isinstance(audio_track.get("SegmentBase"), dict):
                continue
            sb = audio_track["SegmentBase"]
            init_range = _sb_initialization_range(sb)
            index_range = sb.get("indexRange", "")
            if not index_range:
                continue
            rep_lines.append(
                f'      <Representation id="audio_{_xml_attr(qn)}_{_xml_attr(cid)}" codecs="{_xml_attr(codecs)}" bandwidth="{_xml_attr(bandwidth)}">'
            )
            rep_lines.append(f"        <BaseURL>{_xml_text(sign_dash_track_url(vid, idx, 'audio', qn, cid))}</BaseURL>")
            rep_lines.append(f'        <SegmentBase indexRange="{_xml_attr(index_range)}" indexRangeExact="true">')
            rep_lines.append(f'          <Initialization range="{_xml_attr(init_range)}"/>')
            rep_lines.append("        </SegmentBase>")
            rep_lines.append("      </Representation>")
        if rep_lines:
            mpd.append(
                f'    <AdaptationSet id="{as_id}" contentType="audio" mimeType="audio/mp4" segmentAlignment="true" subsegmentAlignment="true" startWithSAP="1">'
            )
            mpd.extend(rep_lines)
            mpd.append("    </AdaptationSet>")
            total_reps += len(rep_lines)

    if total_reps == 0:
        return None

    mpd.append("  </Period>")
    mpd.append("</MPD>")
    return "\n".join(mpd)


_generate_vod_mpd_py = generate_vod_mpd


# ---------------------------------------------------------------------------


# Cooldown for ``?fresh=1`` manifest cache-busting per (vid, idx) so a crawler
# or abusive client cannot force an upstream Bilibili WBI playurl fetch on
# every request. Legitimate player recovery fires at most once per 10 minutes.
_DASH_MANIFEST_FRESH_COOLDOWN = 30.0
_MANIFEST_FRESH_MAX = 1024
_MANIFEST_FAILURE_COOLDOWN = 5.0
_manifest_fresh_at: dict[str, float] = {}
_manifest_failed_at: dict[str, float] = {}
_manifest_refreshing: set[str] = set()
_manifest_new_refreshing: set[str] = set()
_manifest_next_sweep = 0.0


@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("dash_manifest"))
async def _video_dash_manifest_impl(vid, idx):
    if not _is_valid_vid(vid) or idx < 0:
        return Response("Bad Request", status=400)
    dash_data = None
    if request.args.get("fresh") == "1":
        key = f"{vid}_{idx}"
        now = time.monotonic()
        global _manifest_next_sweep
        last_fresh = _manifest_fresh_at.get(key)
        last_failure = _manifest_failed_at.get(key)
        eligible = (
            key not in _manifest_refreshing
            and (last_fresh is None or now - last_fresh >= _DASH_MANIFEST_FRESH_COOLDOWN)
            and (last_failure is None or now - last_failure >= _MANIFEST_FAILURE_COOLDOWN)
        )
        if eligible:
            known = key in _manifest_fresh_at or key in _manifest_failed_at
            occupied = len(_manifest_fresh_at) + len(_manifest_failed_at) + len(_manifest_new_refreshing)
            if not known and occupied >= _MANIFEST_FRESH_MAX and now >= _manifest_next_sweep:
                for k, ts in list(_manifest_fresh_at.items()):
                    if now - ts >= _DASH_MANIFEST_FRESH_COOLDOWN and k not in _manifest_refreshing:
                        del _manifest_fresh_at[k]
                for k, ts in list(_manifest_failed_at.items()):
                    if now - ts >= _MANIFEST_FAILURE_COOLDOWN and k not in _manifest_refreshing:
                        del _manifest_failed_at[k]
                _manifest_next_sweep = now + _MANIFEST_FAILURE_COOLDOWN
                occupied = len(_manifest_fresh_at) + len(_manifest_failed_at) + len(_manifest_new_refreshing)
            if known or occupied < _MANIFEST_FRESH_MAX:
                _manifest_refreshing.add(key)
                if not known:
                    _manifest_new_refreshing.add(key)
                try:
                    dash_data = await _refresh_dash_data(vid, idx)
                    if dash_data:
                        dash_warmup_cache.invalidate_video(vid, idx)
                        _manifest_fresh_at[key] = time.monotonic()
                        _manifest_failed_at.pop(key, None)
                    else:
                        _manifest_fresh_at.pop(key, None)
                        _manifest_failed_at[key] = time.monotonic()
                finally:
                    _manifest_refreshing.discard(key)
                    _manifest_new_refreshing.discard(key)
    if dash_data is None:
        dash_data = await _load_dash_data(vid, idx)
    audio_only = request.args.get("audio_only") == "1"
    preferred_codec = (request.cookies.get("preferred_codec") or "auto").strip().lower()
    mpd_content = (
        generate_vod_mpd(vid, idx, dash_data, audio_only=audio_only, preferred_codec=preferred_codec)
        if dash_data
        else None
    )
    if not mpd_content:
        return Response("Not Found", status=404, headers={"Cache-Control": "no-store"})
    schedule_dash_warmup(vid, idx, dash_data, audio_only=audio_only, preferred_codec=preferred_codec)
    return Response(mpd_content, content_type="application/dash+xml", headers={"Cache-Control": "no-store"})


@app.route("/video/dash/s/<sig>/<vid>/<int:idx>/manifest.mpd")
@app.route("/video/dash/<vid>/<int:idx>/manifest.mpd")
async def video_dash_manifest_view(vid, idx, sig=None):
    """Serve the isoff-on-demand MPD manifest for a video part.

    ``?fresh=1`` drops the cached playurl first so the manifest is built
    from freshly re-fetched CDN URLs — the player recovery path for expired
    signatures (backend half of the official player's ``prefetchPlayUrl``).
    Throttled per video by ``_DASH_MANIFEST_FRESH_COOLDOWN`` so repeated
    ``?fresh=1`` hits cannot stampede the upstream playurl API.
    """
    if not verify_dash_manifest_sig(sig, vid, idx):
        return Response("Forbidden", status=403, headers={"Cache-Control": "no-store"})
    return await _video_dash_manifest_impl(vid, idx)
