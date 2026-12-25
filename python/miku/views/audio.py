# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later


import asyncio

from quart import Response, request

from miku.api import ResponseCodeException, audio, comment
from miku.core.bili_locale import get_request_bili_locale
from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.singleflight import SingleflightGroup
from miku.dash.fetch import _durl_mem_delete, _durl_mem_put
from miku.services.cache import run_with_breaker
from miku.services.comments import get_comments_cached
from miku.state import (
    app,
    appcred,
    appredis,
    cache_get,
    cache_minutes,
    cache_set,
    render_template_with_theme,
)

_audio_sf = SingleflightGroup()
_audiolist_songs_sf = SingleflightGroup()
_audiolist_sf = SingleflightGroup()
_audio_stream_sf = SingleflightGroup()
_DEFAULT_AUDIO_STREAM_TTL = 1800


_AUDIO_PAIR_SET = """
if not redis.acl_check_cmd('EXPIRE', KEYS[1], 1800)
    or not redis.acl_check_cmd('EXPIRE', KEYS[2], 1800) then
    return redis.error_reply('Cache expiry permission denied')
end
redis.call('MSET', KEYS[1], ARGV[1], KEYS[2], ARGV[2])
redis.call('EXPIRE', KEYS[1], 1800)
redis.call('EXPIRE', KEYS[2], 1800)
return 1
"""
_AUDIO_PAIR_DELETE = """
if redis.call('GET', KEYS[1]) == ARGV[1]
    and (redis.call('GET', KEYS[2]) or '') == ARGV[2] then
    return redis.call('DEL', KEYS[1], KEYS[2])
end
return 0
"""


async def _fetch_audio_comments_safe(auid_int: int, *, bili_locale: str | None = None) -> dict:
    try:
        res = await get_comments_cached(
            auid_int,
            comment.CommentResourceType.AUDIO,
            1,
            comment.OrderType.LIKE,
            bili_locale=bili_locale,
        )
        return res.data
    except Exception:
        return {"page": {"count": 0}, "replies": []}


def _normalize_audio_stat(ainfo: dict) -> dict:
    raw_stat = ainfo.get("statistic") if isinstance(ainfo, dict) else None
    stat = raw_stat if isinstance(raw_stat, dict) else {}

    def _count(key: str):
        val = stat.get(key)
        return 0 if val is None else val

    return {
        "view": _count("play"),
        "like": _count("collect"),
        "coin": _count("coin"),
        "favorite": _count("collect"),
        "share": _count("share"),
    }


def _audio_stream_ttl(cache_ttl: int) -> int:
    if cache_ttl > 0:
        return min(_DEFAULT_AUDIO_STREAM_TTL, cache_ttl)
    return _DEFAULT_AUDIO_STREAM_TTL


def _extract_audio_download_url(asrc) -> str | None:
    if not isinstance(asrc, dict):
        return None
    cdns = asrc.get("cdns")
    if isinstance(cdns, (list, tuple)):
        for entry in cdns:
            if isinstance(entry, str):
                stripped = entry.strip()
                if stripped:
                    return stripped
    fallback = asrc.get("url")
    if isinstance(fallback, str):
        stripped = fallback.strip()
        if stripped:
            return stripped
    return None


async def _redis_remaining_ttl(key: str, *, max_ttl: float | None = None) -> float | None:
    ttl_fn = getattr(appredis, "ttl", None)
    if ttl_fn is None:
        return max_ttl
    if getattr(ttl_fn, "__self__", None) is appredis:
        if getattr(getattr(appredis, "get", None), "__self__", None) is not appredis:
            return max_ttl
        pool = getattr(appredis, "connection_pool", None)
        if pool is not None:
            avail = getattr(pool, "_available_connections", None)
            in_use = getattr(pool, "_in_use_connections", None)
            if avail is not None or in_use is not None:
                if not avail and not in_use:
                    return max_ttl
            elif getattr(pool, "_created_connections", 1) == 0:
                return max_ttl
    try:
        raw_ttl = await ttl_fn(key)
    except Exception:
        return max_ttl
    if isinstance(raw_ttl, (int, float)) and raw_ttl > 0:
        rem = float(raw_ttl)
        return min(rem, max_ttl) if max_ttl is not None else rem
    return max_ttl


async def _ensure_single_audio_stream_url(
    auid: str,
    auid_int: int,
    *,
    stream_ttl: int = _DEFAULT_AUDIO_STREAM_TTL,
    audio_obj=None,
) -> None:
    proxy_key = f"mikuinv_{auid}_0_0"

    async def _ensure() -> None:
        raw_cached = await run_with_breaker(appredis, lambda: appredis.get(proxy_key), default=None)
        if raw_cached:
            cached_url = raw_cached.decode() if isinstance(raw_cached, bytes) else raw_cached
            if isinstance(cached_url, str) and cached_url:
                rem_ttl = await _redis_remaining_ttl(proxy_key, max_ttl=float(stream_ttl))
                _durl_mem_put(proxy_key, cached_url, ttl=rem_ttl)
                return
        track = audio_obj if audio_obj is not None else audio.Audio(auid_int, credential=appcred)
        try:
            asrc = await track.get_download_url()
            url = _extract_audio_download_url(asrc)
        except Exception:
            _durl_mem_delete(proxy_key)
            return
        if url:
            await run_with_breaker(appredis, lambda: appredis.setex(proxy_key, stream_ttl, url))
            _durl_mem_put(proxy_key, url, ttl=float(stream_ttl))
        else:
            _durl_mem_delete(proxy_key)

    await _audio_stream_sf.do(proxy_key, _ensure)


async def _ensure_playlist_audio_stream_url(
    amid: str,
    idx: int,
    song_id,
    *,
    audio_obj=None,
) -> None:
    proxy_key = f"mikuinv_{amid}_{idx}_0"
    song_key = f"mikuinv_{amid}_{idx}_0_song"
    expected_song = str(song_id)

    async def _ensure() -> None:
        exists = False
        cached_url = None
        raw_song = None
        cached_song = None
        pair = await run_with_breaker(appredis, lambda: appredis.mget(proxy_key, song_key))
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            cached_url, raw_song = pair
            exists = cached_url is not None
            cached_song = raw_song.decode() if isinstance(raw_song, bytes) else raw_song
        if exists and cached_song == expected_song:
            decoded_url = cached_url.decode() if isinstance(cached_url, bytes) else cached_url
            if isinstance(decoded_url, str) and decoded_url:
                rem_ttl = await _redis_remaining_ttl(proxy_key)
                _durl_mem_put(proxy_key, decoded_url, ttl=rem_ttl)
            return
        track = audio_obj if audio_obj is not None else audio.Audio(song_id, credential=appcred)
        url = None
        try:
            asrc = await track.get_download_url()
            url = _extract_audio_download_url(asrc)
        except Exception:
            url = None
        if url:
            await run_with_breaker(
                appredis,
                lambda: appredis.eval(_AUDIO_PAIR_SET, 2, proxy_key, song_key, url, expected_song),
            )
            _durl_mem_put(proxy_key, url, ttl=float(_DEFAULT_AUDIO_STREAM_TTL))
        else:
            if exists:
                await run_with_breaker(
                    appredis,
                    lambda: appredis.eval(_AUDIO_PAIR_DELETE, 2, proxy_key, song_key, cached_url, raw_song or ""),
                )
            _durl_mem_delete(proxy_key)

    await _audio_stream_sf.do(f"{proxy_key}:{expected_song}", _ensure)


@app.route("/audio/<auid>")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("audio"))
async def audio_view(auid):
    ato = request.args.get("ato") == "1"
    auid_str = auid[2:] if auid.startswith("au") else auid
    if not (1 <= len(auid_str) <= 20 and auid_str.isascii() and auid_str.isdecimal()):
        return Response("Invalid audio ID format", status=400)
    auid_int = int(auid_str)
    if auid_int <= 0:
        return Response("Invalid audio ID format", status=400)

    cache_ttl = cache_minutes("audio_minutes") * 60
    cache_key = f"audio:data:{auid}"
    bili_locale = get_request_bili_locale(request.cookies)
    stream_ttl = _audio_stream_ttl(cache_ttl)

    async def _load_audio_meta():
        if cache_ttl > 0:
            data = await cache_get(cache_key, cache_ttl)
            if isinstance(data, dict) and isinstance(data.get("ainfo"), dict) and data.get("ainfo"):
                await _ensure_single_audio_stream_url(auid, auid_int, stream_ttl=stream_ttl)
                return data["ainfo"], True

        async def _load_audio():
            a = audio.Audio(auid_int, credential=appcred)
            results = await asyncio.gather(
                a.get_info(),
                _ensure_single_audio_stream_url(auid, auid_int, stream_ttl=stream_ttl, audio_obj=a),
                return_exceptions=True,
            )
            loaded_info = results[0] if isinstance(results[0], dict) else {}
            if cache_ttl > 0 and isinstance(loaded_info, dict) and loaded_info:
                await cache_set(cache_key, {"ainfo": loaded_info}, cache_ttl)
            return loaded_info, False

        return await _audio_sf.do(str(auid), _load_audio)

    audio_res, comments_res = await asyncio.gather(
        _load_audio_meta(),
        _fetch_audio_comments_safe(auid_int, bili_locale=bili_locale),
        return_exceptions=True,
    )
    if isinstance(audio_res, BaseException):
        raise audio_res
    ainfo, cache_hit = audio_res
    acomments = comments_res if isinstance(comments_res, dict) else {"page": {"count": 0}, "replies": []}
    vinfo = {
        "title": ainfo.get("title", auid),
        "pic": ainfo.get("cover", ""),
        "desc": ainfo.get("intro", ""),
        "owner": {"name": ainfo.get("author", "Unknown"), "mid": ainfo.get("mid", 0), "face": ""},
        "stat": _normalize_audio_stat(ainfo),
        "pubdate": ainfo.get("passtime", 0),
        "bvid": auid,
        "tid": 0,
        "tname": "Audio",
    }
    html = await render_template_with_theme(
        "video.html",
        vid=auid,
        comment_vid=auid,
        vinfo=vinfo,
        vrelated=[],
        vcomments=acomments,
        keywords="",
        supported_src=[{"quality": 0, "new_description": "Audio", "ext": ""}],
        ato=ato,
        idx=0,
        vset=[{"page": 1, "part": auid}],
        is_live=False,
        is_audio=True,
        is_progressive_audio=True,
        comment_type=comment.CommentResourceType.AUDIO.value,
        direct_download_url=f"/proxy/video/{auid}_0_0?dl=1",
    )
    if cache_ttl > 0:
        return Response(html, status=200, content_type="text/html", headers={"X-Cache": "HIT" if cache_hit else "MISS"})
    return html


@app.route("/audio_list/<amid>")
@app.route("/audio_list/<amid>:<idx>")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("audio_list"))
async def audio_list_view(amid, idx=0):
    try:
        idx = int(idx)
        if idx < 0:
            return Response("Invalid index", status=400)
    except TypeError, ValueError:
        return Response("Invalid index", status=400)
    ato = request.args.get("ato") == "1"
    amid_str = amid[2:] if amid.startswith("am") else amid
    if not (1 <= len(amid_str) <= 20 and amid_str.isascii() and amid_str.isdecimal()):
        return Response("Invalid audio list ID format", status=400)
    amid_int = int(amid_str)
    if amid_int <= 0:
        return Response("Invalid audio list ID format", status=400)
    cache_ttl = cache_minutes("audio_minutes") * 60
    cache_key = f"audiolist:data:{amid}:{idx}"
    cache_hit = False
    songs = ainfo = list_info = None
    acomments = {"page": {"count": 0}, "replies": []}

    def _is_valid_song_list(items) -> bool:
        return (
            isinstance(items, list)
            and bool(items)
            and all(isinstance(s, dict) and s.get("id") is not None for s in items)
        )

    if cache_ttl > 0:
        data = await cache_get(cache_key, cache_ttl)
        cached_songs = data.get("songs") if isinstance(data, dict) else None
        if (
            isinstance(data, dict)
            and _is_valid_song_list(cached_songs)
            and isinstance(data.get("ainfo"), dict)
            and data.get("ainfo")
            and isinstance(data.get("list_info"), dict)
        ):
            songs, ainfo, list_info = cached_songs, data["ainfo"], data["list_info"]
            cache_hit = True
    bili_locale = get_request_bili_locale(request.cookies)
    if cache_hit:
        if idx >= len(songs):
            return await render_template_with_theme("error.html", status="Playlist empty", desc="No songs found"), 404
        current_song = songs[idx]
        comments_res, _ = await asyncio.gather(
            _fetch_audio_comments_safe(current_song["id"], bili_locale=bili_locale),
            _ensure_playlist_audio_stream_url(amid, idx, current_song["id"]),
            return_exceptions=True,
        )
        acomments = comments_res if isinstance(comments_res, dict) else {"page": {"count": 0}, "replies": []}
        auid = f"au{current_song['id']}"
    else:

        async def _load_song_list():
            al = audio.AudioList(amid_int, credential=appcred)
            try:
                songs_res = await al.get_song_list()
            except ResponseCodeException as e:
                if e.code in (-404, -400, 72010017, 72000000):
                    return []
                raise
            raw_songs = songs_res.get("data") if isinstance(songs_res, dict) else None
            return raw_songs if _is_valid_song_list(raw_songs) else []

        loaded_songs = await _audiolist_songs_sf.do(str(amid_int), _load_song_list)
        if not loaded_songs or idx >= len(loaded_songs):
            return await render_template_with_theme("error.html", status="Playlist empty", desc="No songs found"), 404
        current_song = loaded_songs[idx]
        song_id = current_song["id"]

        async def _load_audiolist():
            al = audio.AudioList(amid_int, credential=appcred)
            a = audio.Audio(song_id, credential=appcred)
            results = await asyncio.gather(
                a.get_info(),
                al.get_info(),
                _ensure_playlist_audio_stream_url(amid, idx, song_id, audio_obj=a),
                return_exceptions=True,
            )
            loaded_ainfo, loaded_list_info = (
                results[0] if isinstance(results[0], dict) else {},
                results[1] if isinstance(results[1], dict) else {},
            )
            if cache_ttl > 0 and loaded_songs and isinstance(loaded_ainfo, dict) and loaded_ainfo:
                await cache_set(
                    cache_key,
                    {"songs": loaded_songs, "ainfo": loaded_ainfo, "list_info": loaded_list_info},
                    cache_ttl,
                )
            return loaded_songs, loaded_ainfo, loaded_list_info, False

        track_res, acomments = await asyncio.gather(
            _audiolist_sf.do(f"{amid}:{idx}:{song_id}", _load_audiolist),
            _fetch_audio_comments_safe(song_id, bili_locale=bili_locale),
            return_exceptions=True,
        )
        if isinstance(track_res, BaseException):
            raise track_res
        songs, ainfo, list_info, cache_hit = track_res
        if isinstance(acomments, BaseException):
            acomments = {"page": {"count": 0}, "replies": []}
        current_song = songs[idx]
        auid = f"au{current_song['id']}"
    vinfo = {
        "title": ainfo.get("title", auid),
        "pic": ainfo.get("cover", ""),
        "desc": ainfo.get("intro", ""),
        "owner": {"name": ainfo.get("author", "Unknown"), "mid": ainfo.get("mid", 0), "face": ""},
        "stat": _normalize_audio_stat(ainfo),
        "pubdate": ainfo.get("passtime", 0),
        "bvid": auid,
        "tid": 0,
        "tname": list_info.get("title", "Audio List"),
    }
    vset = [
        {
            "page": i + 1,
            "part": s.get("title", f"Song {i + 1}"),
            "duration": s.get("duration", 0),
            "first_frame": s.get("cover", ""),
        }
        for i, s in enumerate(songs)
        if isinstance(s, dict)
    ]
    html = await render_template_with_theme(
        "video.html",
        vid=amid,
        comment_vid=auid,
        vinfo=vinfo,
        vrelated=[],
        vcomments=acomments,
        keywords="",
        supported_src=[{"quality": 0, "new_description": "Audio", "ext": ""}],
        ato=ato,
        idx=idx,
        vset=vset,
        is_live=False,
        is_audio=True,
        is_progressive_audio=True,
        comment_type=comment.CommentResourceType.AUDIO.value,
        direct_download_url=f"/proxy/video/{amid}_{idx}_0?dl=1",
    )
    if cache_ttl > 0:
        return Response(html, status=200, content_type="text/html", headers={"X-Cache": "HIT" if cache_hit else "MISS"})
    return html
