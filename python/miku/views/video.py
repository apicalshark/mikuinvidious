# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import re
import sys
import time

import pydantic_core
from curl_cffi.requests import exceptions as curl_exceptions
from quart import Response, g, request

from miku.api import comment, user, video
from miku.api.bvid import av2bv
from miku.core.bili_locale import get_request_bili_locale
from miku.core.coercion import clamp_int
from miku.core.rate_limit import RATE_LIMITS, get_client_ip, ip_family_key, rate_limit
from miku.core.singleflight import BoundedNegativeCache, SingleflightGroup
from miku.core.url_signing import build_signed_pic_url, resign_pic_url, sign_dash_manifest_url
from miku.dash.common import _is_valid_vid
from miku.services.comments import (
    empty_comments_payload,
    get_comments_cached,
    get_sub_comments_cached,
    normalize_main_comments_payload,
)
from miku.state import (
    app,
    appcred,
    cache_get,
    cache_get_stale,
    cache_mget,
    cache_minutes,
    cache_set,
    render_template_with_theme,
)
from miku.views.cache_helpers import html_cache_response

_DEFAULT_CACHE_GET = cache_get
_DEFAULT_CACHE_MGET = cache_mget

_background_tasks = set()
_video_sf = SingleflightGroup()
_timeline_sf = SingleflightGroup()
_owner_meta_sf = SingleflightGroup()
_owner_meta_neg_cache = BoundedNegativeCache(ttl_seconds=60.0)
_TIMELINE_EMPTY_CACHE_TTL = 300
_VIDEO_INFO_TRANSIENT_ERRORS = (TimeoutError, curl_exceptions.Timeout, curl_exceptions.ConnectionError)
_VIDEO_INFO_RETRY_BACKOFF = 0.15


async def _fetch_owner_meta(vinfo: dict) -> dict:
    owner = vinfo.get("owner") if isinstance(vinfo, dict) else None
    mid = owner.get("mid") if isinstance(owner, dict) else None
    if not mid:
        return {}
    mid_key = str(mid)
    neg_cached = _owner_meta_neg_cache.get(mid_key)
    if neg_cached is not None:
        return neg_cached
    cache_key = f"owner:meta:{mid_key}"
    ttl = max(cache_minutes("space_minutes"), 30) * 60
    cached = await cache_get(cache_key, ttl)
    if isinstance(cached, dict) and cached:
        return cached

    async def _load_owner_meta() -> dict:
        neg_inner = _owner_meta_neg_cache.get(mid_key)
        if neg_inner is not None:
            return neg_inner
        uinfo = None
        try:
            async with asyncio.timeout(2.5):
                uinfo = await user.User(mid, credential=appcred).get_user_info()
        except Exception:
            uinfo = None
        if not isinstance(uinfo, dict) or not uinfo:
            stale_cached, _ = await cache_get_stale(cache_key, ttl)
            if isinstance(stale_cached, dict) and stale_cached:
                return _owner_meta_neg_cache.set(mid_key, stale_cached)
            return _owner_meta_neg_cache.set(mid_key, {})
        raw_level_info = uinfo.get("level_info")
        meta = {
            "pendant": uinfo.get("pendant"),
            "level": uinfo.get("level"),
            "level_info": raw_level_info if isinstance(raw_level_info, dict) else {},
            "is_senior_member": uinfo.get("is_senior_member"),
            "vip": uinfo.get("vip"),
            "ip_location": uinfo.get("ip_location"),
        }
        await cache_set(cache_key, meta, ttl)
        return meta

    return await _owner_meta_sf.do(mid_key, _load_owner_meta)


async def _component_ip_key(req) -> str:
    """One coarse bucket per client IP across all ``/api/component/*`` routes.

    The default ``ip:path`` key embeds the vid, so a crawler walking video
    ids got a fresh allowance per video; this caps the IP as a whole while
    the per-path limit keeps throttling repeat hits on one video.
    """
    return f"{get_client_ip(req)}:component"


# Comment routes are also reached from video_listen.html, which serves audio
# pages too (au/am ids, or bare digits) — accept those shapes as well.
_COMMENT_OID_RE = re.compile(r"^(BV[A-Za-z0-9]{10}|(?:av|au|am)?\d{1,20})$")
_CSP_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,40}$")


def _apply_passed_csp_nonce() -> None:
    passed_nonce = request.headers.get("X-CSP-Nonce")
    if passed_nonce and _CSP_NONCE_RE.match(passed_nonce):
        g.csp_nonce = passed_nonce


def _is_valid_comment_oid(vid: str) -> bool:
    return bool(vid) and bool(_COMMENT_OID_RE.match(vid))


_ALLOWED_COMMENT_TYPES = frozenset(t.value for t in comment.CommentResourceType)


def _parse_comment_type() -> int:
    raw = request.args.get("type", comment.CommentResourceType.VIDEO.value, type=int)
    return raw if raw in _ALLOWED_COMMENT_TYPES else comment.CommentResourceType.VIDEO.value


def _bad_vid_response() -> Response:
    return Response("Bad Request: invalid video ID", status=400)


def _parse_video_index(idx) -> int | None:
    if idx is None:
        p_raw = request.args.get("p")
        if p_raw:
            try:
                p = int(p_raw)
            except TypeError, ValueError:
                return 0
            return max(p - 1, 0)
        return 0
    try:
        parsed = int(idx)
    except TypeError, ValueError:
        return None
    return parsed if parsed >= 0 else None


@app.route("/video_listen/<vid>")
@app.route("/video_listen/<vid>:<idx>")
@app.route("/video_listen/<vid>/")
@app.route("/video_listen/<vid>:<idx>/")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("video_listen"))
async def video_listen_view(vid, idx=None):
    if not _is_valid_vid(vid):
        return Response("Invalid video ID format", status=400)
    parsed_idx = _parse_video_index(idx)
    if parsed_idx is None:
        return Response("Invalid video index", status=400)
    return await _render_video_page(vid, parsed_idx, is_audio=True)


# --- ASYNC COMPONENT API ---


async def _resolve_progressive_sources(v, vid, idx, dash_data, ep_id, paywall, cid=None) -> list:
    """Progressive fallback list; [] for paywalled content (gated on every endpoint)."""
    if paywall:
        return []
    try:
        from miku.dash.fetch import fetch_durl_supported_src

        async with asyncio.timeout(20.0):
            return await fetch_durl_supported_src(v, vid, idx, play_data=dash_data, ep_id=ep_id, cid=cid)
    except Exception as e:
        print(f"[Player] durl fallback failed for {vid}:{idx}: {e}")
        return []


def _video_data_cache_key(canonical_vid: str, bili_locale: str | None = None) -> str:
    return f"video:data:{canonical_vid}:0:{bili_locale}" if bili_locale else f"video:data:{canonical_vid}:0"


@app.route("/api/component/player/<vid>/<int:idx>")
@rate_limit(**RATE_LIMITS["loose"], key_func=_component_ip_key)
async def api_component_player(vid, idx):
    if not _is_valid_vid(vid):
        return _bad_vid_response()
    _apply_passed_csp_nonce()
    v = video.make_video(vid, credential=appcred)
    ep_id = request.args.get("ep_id")
    if ep_id and ep_id.isascii() and ep_id.isdigit():
        ep_id = int(ep_id)
    else:
        ep_id = None

    pgc_cid = None
    bili_locale = get_request_bili_locale(request.cookies)
    cache_vid = av2bv(vid[2:]) if vid.startswith("av") else vid

    async def _get_ugc_vinfo() -> dict:
        video_ttl = cache_minutes("video_minutes") * 60
        if video_ttl > 0:
            try:
                cached = await cache_get(_video_data_cache_key(cache_vid, bili_locale), video_ttl)
            except Exception:
                cached = None
            if (
                isinstance(cached, dict)
                and isinstance(cached.get("vinfo"), dict)
                and (cached["vinfo"].get("bvid") or cached["vinfo"].get("title"))
            ):
                return cached["vinfo"]
        try:
            return await v.get_info()
        except Exception:
            return {"pic": ""}

    from miku.dash.download_track import extract_download_options
    from miku.dash.fetch import _load_dash_data, has_valid_dash_tracks

    if ep_id:
        from miku.services.pgc import get_pgc_episode_meta

        try:
            ep_meta = await get_pgc_episode_meta(ep_id, credential=appcred)
        except Exception:
            vinfo = {"pic": ""}
        else:
            if ep_meta is not None:
                vinfo = {
                    "pic": ep_meta.get("pic") or "",
                    "title": ep_meta.get("title") or "",
                }
                pgc_cid = ep_meta.get("cid")
            else:
                vinfo = await _get_ugc_vinfo()

        dash_data, subtitles = await asyncio.gather(
            _load_dash_data(vid, idx, ep_id=ep_id, cid=pgc_cid, include_non_dash=True),
            _get_subtitles(v, idx, vid=vid),
        )
    else:
        vinfo, dash_data, subtitles = await asyncio.gather(
            _get_ugc_vinfo(),
            _load_dash_data(vid, idx, ep_id=ep_id, cid=pgc_cid, include_non_dash=True),
            _get_subtitles(v, idx, vid=vid),
        )

    audio_only = request.args.get("audio_only") == "1"
    force_progressive = request.args.get("progressive") == "1"
    paywall = bool(dash_data.get("paywall")) if isinstance(dash_data, dict) else False
    is_dash = False if force_progressive else has_valid_dash_tracks(dash_data)
    dash_url = sign_dash_manifest_url(vid, idx, audio_only=audio_only) if is_dash else ""
    if is_dash:
        dash = dash_data.get("dash") if isinstance(dash_data, dict) else None
        dash_video_tracks = dash.get("video") if isinstance(dash, dict) else None
        if not isinstance(dash_video_tracks, list):
            dash_video_tracks = []
        dash_tracks_by_quality = {}
        for track in dash_video_tracks:
            if not isinstance(track, dict):
                continue
            quality = track.get("id")
            segment_base = track.get("SegmentBase")
            if quality is not None and isinstance(segment_base, dict) and segment_base.get("indexRange"):
                dash_tracks_by_quality.setdefault(str(quality), track)
        support_formats = dash_data.get("support_formats") if isinstance(dash_data, dict) else None
        if not isinstance(support_formats, list):
            support_formats = []
        # Only offer qualities backed by an actual track in the manifest.
        # support_formats advertises every quality (e.g. 4K) even when the
        # playurl response carries no playable track for it (anonymous
        # sessions top out at qn 80); listing those would highlight a
        # quality the player can never render.
        supported_src = [
            {
                "quality": f.get("quality"),
                "new_description": f.get("new_description") or f.get("display_desc") or "",
                "bandwidth": (dash_tracks_by_quality.get(str(f.get("quality"))) or {}).get("bandwidth"),
            }
            for f in support_formats
            if isinstance(f, dict) and f.get("quality") is not None and str(f.get("quality")) in dash_tracks_by_quality
        ]
        download_options = extract_download_options(dash_data)
    else:
        # Progressive (durl) fallback: some UGC uploads return no DASH
        # ``dash`` node at all — only a progressive
        # MP4 ``durl``. Serve those through the native /proxy/video/ path.
        supported_src = await _resolve_progressive_sources(v, vid, idx, dash_data, ep_id, paywall, cid=pgc_cid)
        download_options = {"videos": [], "audios": [], "progressive": supported_src}

    ato = request.args.get("ato") == "1"
    return await render_template_with_theme(
        "components/player_part.html",
        vid=vid,
        vinfo=vinfo,
        idx=idx,
        supported_src=supported_src,
        is_live=False,
        is_dash=is_dash,
        dash_url=dash_url,
        subtitles=subtitles,
        paywall=paywall,
        is_audio=audio_only,
        download_options=download_options,
        ato=ato,
        ep_id=ep_id,
    )


async def _get_subtitles(v, idx, vid: str | None = None) -> list:
    """Best-effort subtitle list for the player (never delays rendering).

    Login-gated like PipePipe's ``ai_subtitle`` cookie function: anonymous
    sessions get []. Failures/timeouts degrade to no tracks.
    """
    try:
        from miku.state import appcred as _cred

        if not (_cred and _cred.sessdata):
            return []
        resolved_vid = vid
        if not resolved_vid:
            get_bvid = getattr(v, "get_bvid", None)
            candidate = get_bvid() if callable(get_bvid) else None
            if isinstance(candidate, str) and candidate:
                resolved_vid = candidate
            else:
                for attr in ("_bvid", "bvid"):
                    val = getattr(v, attr, None)
                    if isinstance(val, str) and val:
                        resolved_vid = val
                        break
        from miku.media.res import get_cached_subtitle_entries

        async with asyncio.timeout(6.0):
            return await get_cached_subtitle_entries(resolved_vid or "", idx, video_obj=v)
    except Exception as e:
        print(f"[Player] subtitle list failed: {e}")
        return []


def _normalize_storyboard(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    raw_images = raw.get("image")
    if not isinstance(raw_images, list) or not raw_images:
        return None
    images = [build_signed_pic_url(u) for u in raw_images if isinstance(u, str) and u.strip()]
    images = [u for u in images if u]
    if not images:
        return None
    raw_index = raw.get("index")
    index = (
        [int(t) for t in raw_index if isinstance(t, (int, float)) and not isinstance(t, bool) and t >= 0]
        if isinstance(raw_index, list)
        else []
    )
    img_x_len = raw.get("img_x_len")
    img_y_len = raw.get("img_y_len")
    img_x_size = raw.get("img_x_size")
    img_y_size = raw.get("img_y_size")
    x_len = int(img_x_len) if isinstance(img_x_len, int) and not isinstance(img_x_len, bool) and img_x_len > 0 else 10
    y_len = int(img_y_len) if isinstance(img_y_len, int) and not isinstance(img_y_len, bool) and img_y_len > 0 else 10
    x_size = (
        int(img_x_size) if isinstance(img_x_size, int) and not isinstance(img_x_size, bool) and img_x_size > 0 else 160
    )
    y_size = (
        int(img_y_size) if isinstance(img_y_size, int) and not isinstance(img_y_size, bool) and img_y_size > 0 else 90
    )
    return {
        "images": images,
        "index": index,
        "img_x_len": x_len,
        "img_y_len": y_len,
        "img_x_size": x_size,
        "img_y_size": y_size,
    }


def _normalize_chapters(raw_points) -> list[dict]:
    if not isinstance(raw_points, list):
        return []
    chapters = []
    for vp in raw_points:
        if not isinstance(vp, dict):
            continue
        start = vp.get("from")
        end = vp.get("to")
        title = vp.get("content")
        if (
            not isinstance(start, (int, float))
            or isinstance(start, bool)
            or not isinstance(end, (int, float))
            or isinstance(end, bool)
            or end <= start
            or start < 0
            or not isinstance(title, str)
            or not title.strip()
        ):
            continue
        chapters.append({"from": float(start), "to": float(end), "title": title.strip()})
    chapters.sort(key=lambda c: c["from"])
    return chapters


def _resign_timeline_payload(payload: dict) -> dict:
    storyboard = payload.get("storyboard")
    if isinstance(storyboard, dict) and isinstance(storyboard.get("images"), list):
        storyboard = dict(storyboard)
        storyboard["images"] = [resign_pic_url(u) for u in storyboard["images"] if isinstance(u, str) and u]
        return {"storyboard": storyboard, "chapters": payload.get("chapters") or []}
    return {"storyboard": None, "chapters": payload.get("chapters") or []}


def _valid_cid(val) -> int | None:
    if isinstance(val, int) and not isinstance(val, bool) and val > 0:
        return val
    return None


def _extract_cached_cid(cached, idx: int) -> int | None:
    if not isinstance(cached, dict) or idx < 0:
        return None
    vset = cached.get("vset")
    if isinstance(vset, list) and idx < len(vset):
        part = vset[idx]
        if isinstance(part, dict):
            cid = _valid_cid(part.get("cid"))
            if cid is not None:
                return cid
    vinfo = cached.get("vinfo")
    if isinstance(vinfo, dict):
        pages = vinfo.get("pages")
        if isinstance(pages, list) and idx < len(pages):
            page = pages[idx]
            if isinstance(page, dict):
                cid = _valid_cid(page.get("cid"))
                if cid is not None:
                    return cid
        if idx == 0:
            cid = _valid_cid(vinfo.get("cid"))
            if cid is not None:
                return cid
    return None


def _is_entry_within_ttl(entry, max_age_seconds: float, *, now: float) -> bool:
    if not isinstance(entry, dict):
        return False
    fetched_at = entry.get("fetched_at")
    if fetched_at is None:
        return True
    if isinstance(fetched_at, bool):
        return False
    try:
        age = now - float(fetched_at)
    except TypeError, ValueError:
        return False
    return 0 <= age <= max_age_seconds


async def _batch_cache_get(keys: tuple[str, ...], max_age_seconds: float) -> list[dict | None]:
    if not keys:
        return []
    if cache_mget is not _DEFAULT_CACHE_MGET or cache_get is _DEFAULT_CACHE_GET:
        try:
            res = await cache_mget(keys, max_age_seconds)
            if isinstance(res, list) and len(res) == len(keys):
                return res
        except Exception:
            return [None] * len(keys)
        return [None] * len(keys)
    results: list[dict | None] = []
    for k in keys:
        try:
            results.append(await cache_get(k, max_age_seconds))
        except Exception:
            results.append(None)
    return results


async def _get_cached_cid(
    canonical_vid: str,
    idx: int,
    bili_locale: str | None = None,
    *,
    prefetched_entries: list[dict | None] | None = None,
) -> int | None:
    if idx < 0:
        return None
    if prefetched_entries is not None:
        for cached in prefetched_entries:
            cid = _extract_cached_cid(cached, idx)
            if cid is not None:
                return cid
        return None
    video_ttl = cache_minutes("video_minutes") * 60
    if video_ttl <= 0:
        return None
    keys = (
        (_video_data_cache_key(canonical_vid, bili_locale), _video_data_cache_key(canonical_vid))
        if bili_locale
        else (_video_data_cache_key(canonical_vid),)
    )
    if cache_mget is not _DEFAULT_CACHE_MGET or cache_get is _DEFAULT_CACHE_GET:
        entries = await _batch_cache_get(keys, video_ttl)
        for cached in entries:
            cid = _extract_cached_cid(cached, idx)
            if cid is not None:
                return cid
        return None
    for key in keys:
        try:
            cached = await cache_get(key, video_ttl)
        except Exception:
            cached = None
        cid = _extract_cached_cid(cached, idx)
        if cid is not None:
            return cid
    return None


def _is_fresh_timeline_cache(cached, empty_ttl: int) -> bool:
    if not isinstance(cached, dict) or "chapters" not in cached:
        return False
    if cached.get("storyboard") is not None or cached.get("chapters"):
        return True
    fetched_at = cached.get("fetched_at")
    if fetched_at is None:
        return True
    if isinstance(fetched_at, bool):
        return False
    try:
        age = time.time() - float(fetched_at)
    except TypeError, ValueError:
        return False
    return 0 <= age <= empty_ttl


@app.route("/api/component/timeline/<vid>/<int:idx>")
@rate_limit(**RATE_LIMITS["loose"], key_func=_component_ip_key)
async def api_component_timeline(vid, idx):
    if not _is_valid_vid(vid):
        return _bad_vid_response()
    audio_only = request.args.get("audio_only") == "1"
    canonical_vid = av2bv(int(vid[2:])) if vid.lower().startswith("av") and vid[2:].isdigit() else vid
    bili_locale = get_request_bili_locale(request.cookies)
    full_cache_key = f"video:timeline:{canonical_vid}:{idx}"
    audio_cache_key = f"video:timeline:audio:{canonical_vid}:{idx}"
    cache_key = audio_cache_key if audio_only else full_cache_key
    video_ttl = cache_minutes("video_minutes") * 60
    ttl = max(video_ttl, 30 * 60)
    empty_ttl = min(ttl, _TIMELINE_EMPTY_CACHE_TTL)
    prefetched_video_entries: list[dict | None] | None = None
    if video_ttl > 0 and (cache_mget is not _DEFAULT_CACHE_MGET or cache_get is _DEFAULT_CACHE_GET):
        video_keys = (
            (_video_data_cache_key(canonical_vid, bili_locale), _video_data_cache_key(canonical_vid))
            if bili_locale
            else (_video_data_cache_key(canonical_vid),)
        )
        timeline_keys = (full_cache_key, audio_cache_key) if audio_only else (full_cache_key,)
        batch = await _batch_cache_get((*timeline_keys, *video_keys), max(ttl, video_ttl))
        now = time.time()
        cached = None
        for raw_timeline in batch[: len(timeline_keys)]:
            candidate = raw_timeline if _is_entry_within_ttl(raw_timeline, ttl, now=now) else None
            if _is_fresh_timeline_cache(candidate, empty_ttl):
                cached = candidate
                break
        prefetched_video_entries = [
            entry if _is_entry_within_ttl(entry, video_ttl, now=now) else None for entry in batch[len(timeline_keys) :]
        ]
    else:
        cached = await cache_get(full_cache_key, ttl)
        if audio_only and not _is_fresh_timeline_cache(cached, empty_ttl):
            cached = await cache_get(audio_cache_key, ttl)
    if _is_fresh_timeline_cache(cached, empty_ttl):
        response_payload = (
            {"storyboard": None, "chapters": cached.get("chapters") or []}
            if audio_only
            else _resign_timeline_payload(cached)
        )
        body = pydantic_core.to_json(response_payload)
        return Response(
            body,
            status=200,
            content_type="application/json",
            headers={"Cache-Control": "private, max-age=300", "X-Cache": "HIT"},
        )

    async def _fetch_timeline():
        v = video.make_video(vid, credential=appcred)
        cid = await _get_cached_cid(
            canonical_vid,
            idx,
            bili_locale=bili_locale,
            prefetched_entries=prefetched_video_entries,
        )
        if not cid:
            try:
                async with asyncio.timeout(4.0):
                    cid = await v.get_cid(page_index=idx)
            except Exception:
                cid = None

        if not cid:
            return {"storyboard": None, "chapters": []}, False

        async def _safe_fetch(coro):
            try:
                async with asyncio.timeout(4.0):
                    return await coro
            except Exception:
                return None

        if audio_only:
            raw_shot = None
            raw_points = await _safe_fetch(v.get_view_points(cid=cid))
        else:
            raw_shot, raw_points = await asyncio.gather(
                _safe_fetch(v.get_videoshot(cid=cid)),
                _safe_fetch(v.get_view_points(cid=cid)),
            )
        payload = {
            "storyboard": None if audio_only else _normalize_storyboard(raw_shot),
            "chapters": _normalize_chapters(raw_points),
        }
        has_data = payload["storyboard"] is not None or bool(payload["chapters"])
        if has_data:
            try:
                await cache_set(cache_key, payload, ttl)
            except Exception:
                pass
        elif (raw_points is not None) if audio_only else (raw_shot is not None and raw_points is not None):
            try:
                await cache_set(cache_key, payload, empty_ttl)
            except Exception:
                pass
        return payload, True

    payload, has_cid = await _timeline_sf.do(cache_key, _fetch_timeline)
    if not has_cid:
        return Response(
            pydantic_core.to_json(payload),
            status=200,
            content_type="application/json",
            headers={"Cache-Control": "private, max-age=60"},
        )
    return Response(
        pydantic_core.to_json(payload),
        status=200,
        content_type="application/json",
        headers={"Cache-Control": "private, max-age=300", "X-Cache": "MISS"},
    )


@app.route("/api/component/meta/<vid>/<int:idx>")
@rate_limit(**RATE_LIMITS["loose"], key_func=_component_ip_key)
async def api_component_meta(vid, idx):
    if not _is_valid_vid(vid):
        return _bad_vid_response()
    _apply_passed_csp_nonce()

    def debug(*args):
        print("[comments]", *args, file=sys.stderr, flush=True)

    comments_closed = False
    comments_failed = False
    bili_locale = get_request_bili_locale(request.cookies)
    try:
        res = await get_comments_cached(
            vid,
            comment.CommentResourceType.VIDEO,
            1,
            comment.OrderType.LIKE,
            timeout=4.0,
            bili_locale=bili_locale,
        )
        vcomments = normalize_main_comments_payload(res.data)
        comments_closed = res.comments_closed
    except Exception as exc:
        debug(f"safe_api exception for vid={vid}: {type(exc).__name__}: {exc}")
        comments_closed = getattr(exc, "code", None) in comment.COMMENTS_CLOSED_CODES
        comments_failed = not comments_closed
        vcomments = empty_comments_payload()

    upper_mid = request.args.get("upper_mid", type=int)
    if upper_mid is not None and upper_mid <= 0:
        upper_mid = None

    return await render_template_with_theme(
        "components/meta_part.html",
        vid=vid,
        idx=idx,
        vcomments=vcomments,
        upper_mid=upper_mid,
        is_live=False,
        comments_closed=comments_closed,
        comments_failed=comments_failed,
    )


@app.route("/api/component/comments/<vid>/<int:idx>/more")
@rate_limit(**RATE_LIMITS["loose"], key_func=_component_ip_key)
async def api_component_meta_more(vid, idx):
    """Fetch the next page of top-level comments (infinite scroll, matching PipePipe)."""
    if not _is_valid_comment_oid(vid):
        return _bad_vid_response()
    _apply_passed_csp_nonce()

    next_offset = request.args.get("next", "")
    if not isinstance(next_offset, str) or len(next_offset) > 512:
        next_offset = ""
    comment_type = _parse_comment_type()
    order = comment.OrderType.TIME if request.args.get("mode", type=int) == 2 else comment.OrderType.LIKE

    bili_locale = get_request_bili_locale(request.cookies)
    try:
        res = await get_comments_cached(
            vid,
            comment_type,
            1,
            order,
            next_offset=next_offset,
            timeout=4.0,
            bili_locale=bili_locale,
        )
        raw = res.data
    except Exception:
        raw = None
    failed = not isinstance(raw, dict)
    vcomments = empty_comments_payload() if failed else normalize_main_comments_payload(raw)

    upper_mid = request.args.get("upper_mid", type=int)
    if upper_mid is not None and upper_mid <= 0:
        upper_mid = None

    body = await render_template_with_theme(
        "components/comment_items.html",
        vid=vid,
        vcomments=vcomments,
        upper_mid=upper_mid,
        comment_type=comment_type,
        is_live=False,
    )
    return (body, 503) if failed else body


def _normalize_sub_comments(payload: dict, *, default_page: int = 1) -> dict:
    raw_page = payload.get("page")
    page_info = raw_page if isinstance(raw_page, dict) else {}
    raw_replies = payload.get("replies")
    replies = [r for r in raw_replies if isinstance(r, dict)] if isinstance(raw_replies, list) else []
    raw_upper = payload.get("upper")
    upper: dict = {}
    if isinstance(raw_upper, dict):
        mid = raw_upper.get("mid")
        if not isinstance(mid, bool) and mid is not None:
            try:
                mid_int = int(mid)
            except TypeError, ValueError:
                mid_int = 0
            if mid_int > 0:
                upper = {"mid": mid_int}
    return {
        "page": {
            "count": clamp_int(page_info.get("count"), 0, min_value=0),
            "num": clamp_int(page_info.get("num"), default_page, min_value=1),
            "size": clamp_int(page_info.get("size"), 20, min_value=1),
        },
        "replies": replies,
        "upper": upper,
    }


@app.route("/api/component/comments/<vid>/<int:rpid>")
@rate_limit(**RATE_LIMITS["loose"], key_func=_component_ip_key)
async def api_component_sub_comments(vid, rpid):
    """Return rendered sub-comment HTML for a given parent comment."""
    if not _is_valid_comment_oid(vid):
        return _bad_vid_response()
    _apply_passed_csp_nonce()

    page = request.args.get("page", 1, type=int)
    if page is None or page < 1:
        page = 1
    comment_type = _parse_comment_type()

    bili_locale = get_request_bili_locale(request.cookies)
    try:
        result = await get_sub_comments_cached(
            vid,
            rpid,
            comment_type,
            page,
            timeout=4.0,
            bili_locale=bili_locale,
        )
    except Exception:
        result = None
    if not isinstance(result, dict):
        return Response("Failed to load replies", status=502)

    upper_mid = request.args.get("upper_mid", type=int)
    if upper_mid is not None and upper_mid <= 0:
        upper_mid = None

    return await render_template_with_theme(
        "components/sub_comments.html",
        sub_comments=_normalize_sub_comments(result, default_page=page),
        upper_mid=upper_mid,
        parent_rpid=rpid,
        comment_type=comment_type,
    )


@app.route("/video/<vid>")
@app.route("/video/<vid>/")
@app.route("/video/<vid>:<idx>")
@app.route("/video/<vid>:<idx>/")
@rate_limit(**RATE_LIMITS["normal"])
async def video_view(vid, idx=None):
    if not _is_valid_vid(vid):
        return Response("Invalid video ID format", status=400)
    parsed_idx = _parse_video_index(idx)
    if parsed_idx is None:
        return Response("Invalid video index", status=400)
    is_audio = request.args.get("listen") == "1"
    return await _render_video_page(vid, parsed_idx, is_audio=is_audio)


_VIDEO_RELATED_LIMIT = 15


def _normalize_related_videos(
    raw_related,
    *,
    bili_locale: str | None = None,
    limit: int = _VIDEO_RELATED_LIMIT,
) -> list[dict]:
    if not isinstance(raw_related, list) or limit <= 0:
        return []
    normalized: list[dict] = []
    for item in raw_related:
        if len(normalized) >= limit:
            break
        if not isinstance(item, dict):
            continue
        raw_bvid = item.get("bvid")
        if not isinstance(raw_bvid, str):
            continue
        bvid = raw_bvid.strip()
        if not bvid:
            continue
        translated = item.get("translated_title") if bili_locale else None
        raw_title = translated if isinstance(translated, str) and translated else item.get("title")
        title = raw_title if isinstance(raw_title, str) else ""
        raw_pic = item.get("pic")
        pic = raw_pic if isinstance(raw_pic, str) else ""
        duration = item.get("duration")
        if duration is None:
            duration = 0
        raw_owner = item.get("owner")
        owner_name = (
            raw_owner.get("name") if isinstance(raw_owner, dict) and isinstance(raw_owner.get("name"), str) else ""
        )
        raw_stat = item.get("stat")
        stat = {"view": raw_stat["view"]} if isinstance(raw_stat, dict) and "view" in raw_stat else {}
        normalized.append(
            {
                "bvid": bvid,
                "title": title,
                "pic": pic,
                "duration": duration,
                "owner": {"name": owner_name},
                "stat": stat,
            }
        )
    return normalized


def _normalize_video_tags(raw_tags) -> list[dict]:
    if not isinstance(raw_tags, list):
        return []
    normalized: list[dict] = []
    for item in raw_tags:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("tag_name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        normalized.append({**item, "tag_name": raw_name})
    return normalized


def _normalize_video_pages(raw_pages, fallback_vid: str) -> list[dict]:
    normalized: list[dict] = []
    if isinstance(raw_pages, list):
        for item in raw_pages:
            if not isinstance(item, dict):
                continue
            raw_page = item.get("page")
            if isinstance(raw_page, bool) or raw_page is None:
                continue
            try:
                page_num = int(raw_page)
            except TypeError, ValueError:
                continue
            if page_num < 1:
                continue
            raw_part = item.get("part")
            part = raw_part if isinstance(raw_part, str) else ""
            normalized.append({**item, "page": page_num, "part": part})
    if not normalized:
        return [{"page": 1, "part": fallback_vid}]
    return normalized


async def _render_video_page(vid: str, idx: int, *, is_audio: bool):
    ato = request.args.get("ato") == "1"
    bili_locale = get_request_bili_locale(request.cookies)
    vid = av2bv(vid[2:]) if vid.startswith("av") else vid
    v = video.Video(bvid=vid, credential=appcred)

    def _is_valid_vinfo(vinfo) -> bool:
        return isinstance(vinfo, dict) and bool(vinfo.get("bvid") or vinfo.get("title"))

    def _is_valid_video_cache(data) -> bool:
        return (
            isinstance(data, dict)
            and _is_valid_vinfo(data.get("vinfo"))
            and isinstance(data.get("vtags"), list)
            and isinstance(data.get("vrelated"), list)
            and isinstance(data.get("vset"), list)
            and bool(data.get("vset"))
        )

    cache_ttl = cache_minutes("video_minutes") * 60
    cache_key = _video_data_cache_key(vid, bili_locale)
    sf_key = f"{vid}:0:{bili_locale}" if bili_locale else f"{vid}:0"

    async def _read_video_cache(stale: bool = False):
        if stale:
            data, is_stale = await cache_get_stale(cache_key, cache_ttl)
            if _is_valid_video_cache(data):
                return {
                    **data,
                    "vtags": _normalize_video_tags(data.get("vtags")),
                    "vrelated": _normalize_related_videos(data.get("vrelated")),
                    "vset": _normalize_video_pages(data.get("vset"), vid),
                }, is_stale
            return None, False
        data = await cache_get(cache_key, cache_ttl)
        if _is_valid_video_cache(data):
            return {
                **data,
                "vtags": _normalize_video_tags(data.get("vtags")),
                "vrelated": _normalize_related_videos(data.get("vrelated")),
                "vset": _normalize_video_pages(data.get("vset"), vid),
            }, False
        return None, False

    async def _load_video():
        if cache_ttl > 0:
            cached, _ = await _read_video_cache(stale=False)
            if cached is not None:
                result = {
                    "vinfo": cached["vinfo"],
                    "vtags": cached["vtags"],
                    "vrelated": cached["vrelated"],
                    "vset": cached["vset"],
                    "cache_hit": True,
                    "stale": False,
                }
                cached_owner = cached.get("owner_info")
                if isinstance(cached_owner, dict):
                    result["owner_info"] = cached_owner
                return result

        async def fetch_info_timeout(timeout=4.0, retries=1):
            for attempt in range(retries + 1):
                try:
                    async with asyncio.timeout(timeout):
                        return await (v.get_info(bili_locale=bili_locale) if bili_locale else v.get_info())
                except _VIDEO_INFO_TRANSIENT_ERRORS:
                    if attempt >= retries:
                        raise
                    await asyncio.sleep(_VIDEO_INFO_RETRY_BACKOFF)

        async def fetch_related():
            return await (v.get_related(bili_locale=bili_locale) if bili_locale else v.get_related())

        async def safe_api(fn, *args, timeout=4.0):
            try:
                async with asyncio.timeout(timeout):
                    return await fn(*args)
            except Exception:
                return None

        async def cancel_task(t: asyncio.Task) -> None:
            t.cancel()
            try:
                await t
            except BaseException:
                pass

        related_task = asyncio.create_task(safe_api(fetch_related, timeout=5.0))
        info_error: BaseException | None = None
        loaded_vinfo = None
        try:
            loaded_vinfo = await fetch_info_timeout(timeout=4.0)
        except asyncio.CancelledError:
            await cancel_task(related_task)
            raise
        except BaseException as exc:
            info_error = exc

        if info_error is not None or not _is_valid_vinfo(loaded_vinfo):
            await cancel_task(related_task)
            err_msg = (
                (str(info_error) or type(info_error).__name__)
                if info_error is not None
                else (
                    (str(loaded_vinfo) or type(loaded_vinfo).__name__)
                    if loaded_vinfo
                    else "Bilibili returned empty data (possibly region-restricted)"
                )
            )
            print(f"[Video] Error fetching info for {vid}: {err_msg}")
            if cache_ttl > 0:
                stale_data, is_stale = await _read_video_cache(stale=True)
                if stale_data is not None:
                    result = {
                        "vinfo": stale_data["vinfo"],
                        "vtags": stale_data["vtags"],
                        "vrelated": stale_data["vrelated"],
                        "vset": stale_data["vset"],
                        "cache_hit": not is_stale,
                        "stale": is_stale,
                    }
                    stale_owner = stale_data.get("owner_info")
                    if isinstance(stale_owner, dict):
                        result["owner_info"] = stale_owner
                    return result
            return {"error": err_msg}

        if bili_locale and loaded_vinfo.get("translated_title"):
            loaded_vinfo = dict(loaded_vinfo)
            loaded_vinfo["title"] = loaded_vinfo["translated_title"]

        raw_info_pages = loaded_vinfo.get("pages")
        info_pages = raw_info_pages if isinstance(raw_info_pages, list) and bool(raw_info_pages) else None

        if info_pages is not None:
            tags_res, related_res, owner_res = await asyncio.gather(
                safe_api(v.get_tags, 0, timeout=2.0),
                related_task,
                _fetch_owner_meta(loaded_vinfo),
                return_exceptions=True,
            )
            pages_res = info_pages
        else:
            tags_res, related_res, owner_res, pages_res = await asyncio.gather(
                safe_api(v.get_tags, 0, timeout=2.0),
                related_task,
                _fetch_owner_meta(loaded_vinfo),
                safe_api(v.get_pages, timeout=4.0),
                return_exceptions=True,
            )

        owner_info = owner_res if isinstance(owner_res, dict) else {}

        tags_ok = isinstance(tags_res, list)
        related_ok = isinstance(related_res, list)
        pages_ok = isinstance(pages_res, list) and bool(pages_res)
        loaded_vtags = _normalize_video_tags(tags_res if tags_ok else [])
        loaded_vrelated = _normalize_related_videos(related_res if related_ok else [], bili_locale=bili_locale)
        loaded_vset = _normalize_video_pages(pages_res if pages_ok else [], vid)
        if bili_locale and isinstance(loaded_vinfo.get("pages"), list):
            translated_parts = {}
            for p in loaded_vinfo["pages"]:
                if not isinstance(p, dict) or not p.get("translated_part"):
                    continue
                raw_p = p.get("page")
                if isinstance(raw_p, bool) or raw_p is None:
                    continue
                try:
                    p_num = int(raw_p)
                except TypeError, ValueError:
                    continue
                if p_num >= 1:
                    translated_parts[p_num] = p["translated_part"]
            if translated_parts:
                loaded_vset = [
                    {**item, "part": translated_parts[item["page"]]} if item["page"] in translated_parts else item
                    for item in loaded_vset
                ]
        effective_idx = idx if 0 <= idx < len(loaded_vset) else 0

        if cache_ttl > 0 and _is_valid_vinfo(loaded_vinfo) and tags_ok and related_ok and pages_ok:
            video_cache_payload = {
                "vinfo": loaded_vinfo,
                "vtags": loaded_vtags,
                "vrelated": loaded_vrelated,
                "vset": loaded_vset,
            }
            if isinstance(owner_info, dict):
                video_cache_payload["owner_info"] = owner_info
            await cache_set(
                cache_key,
                video_cache_payload,
                cache_ttl,
            )

        async def precache_dash():
            try:
                from miku.dash.fetch import (
                    _load_dash_data,
                    fetch_durl_supported_src,
                    has_valid_dash_tracks,
                )

                async with asyncio.timeout(8.0):
                    data = await _load_dash_data(vid, effective_idx, include_non_dash=True)
                if data and not has_valid_dash_tracks(data) and (data.get("durl") or data.get("durls")):
                    try:
                        async with asyncio.timeout(25.0):
                            await fetch_durl_supported_src(v, vid, effective_idx, play_data=data)
                    except Exception as e:
                        print(f"[Video] Pre-cache durl fallback failed for {vid}: {e}")
            except Exception as e:
                print(f"[Video] Pre-cache playurl failed for {vid}: {e}")

        task = asyncio.create_task(precache_dash())
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)

        return {
            "vinfo": loaded_vinfo,
            "vtags": loaded_vtags,
            "vrelated": loaded_vrelated,
            "vset": loaded_vset,
            "owner_info": owner_info,
            "cache_hit": False,
            "stale": False,
        }

    outcome = await _video_sf.do(sf_key, _load_video)
    if "error" in outcome:
        from miku.ui.errors import render_error_page

        err_msg = str(outcome["error"] or "")
        if "啥都木有" in err_msg or "-404" in err_msg:
            return await render_error_page(
                "video_unavailable",
                http_status=404,
                detail=err_msg,
                log_context="Video",
                render_fn=render_template_with_theme,
            )
        return await render_error_page(
            "video_load_failed",
            http_status=500,
            detail=err_msg,
            log_context="Video",
            render_fn=render_template_with_theme,
        )

    vinfo, vtags, vrelated, vset = (
        outcome["vinfo"],
        _normalize_video_tags(outcome["vtags"]),
        outcome["vrelated"],
        _normalize_video_pages(outcome["vset"], vid),
    )
    if not (0 <= idx < len(vset)):
        idx = 0
    vcomments = {"page": {"count": 0}, "replies": []}
    supported_src = []
    owner_info = outcome["owner_info"] if "owner_info" in outcome else await _fetch_owner_meta(vinfo)
    html = await render_template_with_theme(
        "video.html",
        vid=vid,
        vinfo=vinfo,
        owner_info=owner_info,
        vcomments=vcomments,
        vrelated=vrelated,
        keywords=",".join(x["tag_name"] for x in vtags),
        vtags=vtags,
        supported_src=supported_src,
        ato=ato,
        idx=idx,
        vset=vset,
        is_audio=is_audio,
        is_progressive_audio=False,
        comment_type=comment.CommentResourceType.VIDEO.value,
    )
    if outcome["stale"]:
        return html_cache_response(html, max(cache_ttl, 1), "STALE", degraded=True)
    return html_cache_response(html, cache_ttl, outcome["cache_hit"])
