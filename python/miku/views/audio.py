# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later


import asyncio

from quart import Response, request

from miku.api import ResponseCodeException, audio, comment
from miku.core.bili_locale import get_request_bili_locale
from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.singleflight import SingleflightGroup
from miku.services.comments import get_comments_cached
from miku.state import (
    app,
    appcred,
    appredis,
    cache_get,
    cache_minutes,
    cache_set,
    downloads_allowed,
    render_template_with_theme,
)

_audio_sf = SingleflightGroup()
_audiolist_songs_sf = SingleflightGroup()
_audiolist_sf = SingleflightGroup()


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
    cache_hit = False
    ainfo = None
    acomments = {"page": {"count": 0}, "replies": []}
    if cache_ttl > 0:
        data = await cache_get(cache_key, cache_ttl)
        if isinstance(data, dict) and isinstance(data.get("ainfo"), dict) and data.get("ainfo"):
            ainfo = data["ainfo"]
            cache_hit = True
    bili_locale = get_request_bili_locale(request.cookies)
    if cache_hit:
        acomments = await _fetch_audio_comments_safe(auid_int, bili_locale=bili_locale)
    else:

        async def _load_audio():
            if cache_ttl > 0:
                cached = await cache_get(cache_key, cache_ttl)
                if isinstance(cached, dict) and isinstance(cached.get("ainfo"), dict) and cached.get("ainfo"):
                    return cached["ainfo"], True
            a = audio.Audio(auid_int, credential=appcred)

            async def get_audio_url():
                try:
                    exists = await appredis.exists(f"mikuinv_{auid}_{0}_0")
                except Exception:
                    exists = False
                if not exists:
                    try:
                        asrc = await a.get_download_url()
                    except Exception:
                        return
                    url = None
                    if "cdns" in asrc and asrc["cdns"]:
                        url = asrc["cdns"][0]
                    elif "url" in asrc:
                        url = asrc["url"]
                    if url:
                        try:
                            await appredis.setex(f"mikuinv_{auid}_{0}_0", 1800, url)
                        except Exception:
                            pass

            results = await asyncio.gather(
                a.get_info(),
                get_audio_url(),
                return_exceptions=True,
            )
            loaded_info = results[0] if isinstance(results[0], dict) else {}
            if cache_ttl > 0 and isinstance(loaded_info, dict) and loaded_info:
                await cache_set(cache_key, {"ainfo": loaded_info}, cache_ttl)
            return loaded_info, False

        audio_res, acomments = await asyncio.gather(
            _audio_sf.do(str(auid), _load_audio),
            _fetch_audio_comments_safe(auid_int, bili_locale=bili_locale),
            return_exceptions=True,
        )
        if isinstance(audio_res, BaseException):
            raise audio_res
        ainfo, cache_hit = audio_res
        if isinstance(acomments, BaseException):
            acomments = {"page": {"count": 0}, "replies": []}
    vinfo = {
        "title": ainfo.get("title", auid),
        "pic": ainfo.get("cover", ""),
        "desc": ainfo.get("intro", ""),
        "owner": {"name": ainfo.get("author", "Unknown"), "mid": ainfo.get("mid", 0), "face": ""},
        "stat": {
            "view": ainfo.get("statistic", {}).get("play", 0),
            "like": ainfo.get("statistic", {}).get("collect", 0),
            "coin": ainfo.get("statistic", {}).get("coin", 0),
            "favorite": ainfo.get("statistic", {}).get("collect", 0),
            "share": ainfo.get("statistic", {}).get("share", 0),
        },
        "pubdate": ainfo.get("passtime", 0),
        "bvid": auid,
        "tid": 0,
        "tname": "Audio",
    }
    html = await render_template_with_theme(
        "video.html",
        include_csrf=downloads_allowed(),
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
    if cache_ttl > 0:
        data = await cache_get(cache_key, cache_ttl)
        cached_songs = data.get("songs") if isinstance(data, dict) else None
        if (
            isinstance(data, dict)
            and isinstance(cached_songs, list)
            and cached_songs
            and all(isinstance(s, dict) and "id" in s for s in cached_songs)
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
        acomments = await _fetch_audio_comments_safe(current_song["id"], bili_locale=bili_locale)
        auid = f"au{current_song['id']}"
    else:

        async def _load_song_list():
            if cache_ttl > 0:
                cached = await cache_get(cache_key, cache_ttl)
                cached_list = cached.get("songs") if isinstance(cached, dict) else None
                if (
                    isinstance(cached_list, list)
                    and cached_list
                    and all(isinstance(s, dict) and "id" in s for s in cached_list)
                ):
                    return cached_list
            al = audio.AudioList(amid_int, credential=appcred)
            try:
                songs_res = await al.get_song_list()
            except ResponseCodeException as e:
                if e.code in (-404, -400, 72010017, 72000000):
                    return []
                raise
            return songs_res.get("data", []) if isinstance(songs_res, dict) else []

        loaded_songs = await _audiolist_songs_sf.do(str(amid_int), _load_song_list)
        if not loaded_songs or idx >= len(loaded_songs):
            return await render_template_with_theme("error.html", status="Playlist empty", desc="No songs found"), 404
        current_song = loaded_songs[idx]
        song_id = current_song["id"]

        async def _load_audiolist():
            if cache_ttl > 0:
                cached = await cache_get(cache_key, cache_ttl)
                cached_list = cached.get("songs") if isinstance(cached, dict) else None
                if (
                    isinstance(cached, dict)
                    and isinstance(cached_list, list)
                    and cached_list
                    and idx < len(cached_list)
                    and all(isinstance(s, dict) and "id" in s for s in cached_list)
                    and cached_list[idx].get("id") == song_id
                    and isinstance(cached.get("ainfo"), dict)
                    and cached.get("ainfo")
                    and isinstance(cached.get("list_info"), dict)
                ):
                    return cached_list, cached["ainfo"], cached["list_info"], True
            al = audio.AudioList(amid_int, credential=appcred)
            a = audio.Audio(song_id, credential=appcred)

            async def get_audio_url():
                proxy_key = f"mikuinv_{amid}_{idx}_0"
                song_key = f"mikuinv_{amid}_{idx}_0_song"
                exists = False
                cached_song = None
                try:
                    cached_url, raw_song = await appredis.mget(proxy_key, song_key)
                    exists = cached_url is not None
                    cached_song = raw_song.decode() if isinstance(raw_song, bytes) else raw_song
                except Exception:
                    exists = False
                    cached_song = None
                if exists and cached_song == str(song_id):
                    return
                url = None
                try:
                    asrc = await a.get_download_url()
                    if "cdns" in asrc and asrc["cdns"]:
                        url = asrc["cdns"][0]
                    elif "url" in asrc:
                        url = asrc["url"]
                except Exception:
                    url = None
                if url:
                    try:
                        await appredis.eval(_AUDIO_PAIR_SET, 2, proxy_key, song_key, url, str(song_id))
                    except Exception:
                        pass
                elif exists:
                    try:
                        await appredis.eval(_AUDIO_PAIR_DELETE, 2, proxy_key, song_key, cached_url, raw_song or "")
                    except Exception:
                        pass

            results = await asyncio.gather(
                a.get_info(),
                al.get_info(),
                get_audio_url(),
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
        "stat": {
            "view": ainfo.get("statistic", {}).get("play", 0),
            "like": ainfo.get("statistic", {}).get("collect", 0),
            "coin": ainfo.get("statistic", {}).get("coin", 0),
            "favorite": ainfo.get("statistic", {}).get("collect", 0),
            "share": ainfo.get("statistic", {}).get("share", 0),
        },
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
        include_csrf=downloads_allowed(),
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
