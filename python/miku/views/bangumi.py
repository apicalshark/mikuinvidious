# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path

from quart import Blueprint, jsonify, redirect, request, url_for
from zhconv_rs import zhconv

import miku.state as shared
from miku.api import bangumi
from miku.api.bvid import av2bv, is_valid_bvid
from miku.api.exceptions import ArgsException
from miku.core.coercion import parse_optional_int
from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.singleflight import SingleflightGroup
from miku.media.nyaa import NyaaFetchError, search_nyaa
from miku.services.pgc import (
    get_pgc_season_by_ep,
    get_pgc_season_by_ssid,
    is_usable_pgc_season,
    normalize_pgc_seasons,
    season_cache_key,
)
from miku.views.cache_helpers import (
    cached_singleflight_load,
    html_cache_response,
    is_entry_within_ttl,
    is_nonempty_list_payload,
)

bangumi_bp = Blueprint("bangumi", __name__, url_prefix="/bangumi")
_bangumi_sf = SingleflightGroup()

# Load filter configuration
params_path = Path(bangumi.__file__).parent / "data" / "bangumi_index_params.json"
try:
    with open(params_path, encoding="utf-8") as f:
        INDEX_PARAMS = json.load(f)
except Exception:
    INDEX_PARAMS = {}


def _bangumi_index_cache_key(stype: str, order_int: int, pn: int, filters: dict) -> str:
    sorted_filters = sorted((str(k), str(v)) for k, v in filters.items())
    canonical = json.dumps(
        [stype, order_int, pn, sorted_filters],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"bangumi:index:{digest}"


@bangumi_bp.route("/")
@rate_limit(**RATE_LIMITS["normal"])
async def bangumi_home():
    stype = request.args.get("type", "anime")
    if stype not in INDEX_PARAMS:
        stype = "anime"

    current_params = INDEX_PARAMS.get(stype, {})
    filters = {}

    for f_item in current_params.get("filters", []):
        allowed = {str(opt["value"]): opt["value"] for opt in f_item.get("list", []) if "value" in opt}
        val = request.args.get(f_item["key"], "-1")
        if val in allowed:
            filters[f_item["key"]] = allowed[val]
        else:
            filters[f_item["key"]] = allowed.get("-1", -1)

    order_meta = current_params.get("orders", [])
    valid_orders = {str(o["key"]) for o in order_meta if "key" in o}
    raw_order = request.args.get("order", "3")
    if raw_order in valid_orders:
        order = raw_order
    elif "3" in valid_orders or not valid_orders:
        order = "3"
    else:
        order = str(order_meta[0]["key"])
    try:
        order_int = int(order)
    except TypeError, ValueError:
        order = "3"
        order_int = 3

    try:
        pn = max(int(request.args.get("page", 1)), 1)
    except TypeError, ValueError:
        pn = 1

    from miku.api.client import Api

    api_info = bangumi.API["info"]["index"]

    ss_type = int(current_params.get("ssType", 1))

    query_params = {
        "type": ss_type,
        "season_type": ss_type,
        "order": order_int,
        "sort": 0,
        "page": pn,
        "pagesize": 20,
    }
    query_params.update(filters)

    cache_key = _bangumi_index_cache_key(stype, order_int, pn, filters)
    cache_ttl = shared.cache_minutes("bangumi_index_minutes", 15) * 60

    def _on_bangumi_error(exc: Exception):
        print(f"[Bangumi] Index API Error: {exc}")
        return {"list": [], "has_next": 0}

    def _normalize_bangumi_index(loaded):
        if not isinstance(loaded, dict):
            return {"list": [], "has_next": 0}
        raw_list = loaded.get("list")
        if not isinstance(raw_list, list):
            return {**loaded, "list": []}
        return {**loaded, "list": [item for item in raw_list if isinstance(item, dict)]}

    res, cache_hit = await cached_singleflight_load(
        _bangumi_sf,
        cache_key,
        cache_ttl,
        lambda: Api(**api_info, credential=shared.appcred).update_params(**query_params).result,
        is_valid_cached=is_nonempty_list_payload,
        on_error=_on_bangumi_error,
        normalize_loaded=_normalize_bangumi_index,
        cache_get_fn=shared.cache_get,
        cache_get_stale_fn=shared.cache_get_stale,
        cache_set_fn=shared.cache_set,
    )

    bangumi_list = res.get("list") if isinstance(res, dict) else None
    html = await shared.render_template_with_theme(
        "bangumi_index.html",
        bangumi_list=bangumi_list if isinstance(bangumi_list, list) else [],
        has_next=res.get("has_next", 0) if isinstance(res, dict) else 0,
        filter_meta=current_params.get("filters", []),
        order_meta=order_meta,
        current_filters={k: str(v) for k, v in filters.items()},
        current_order=order,
        current_type=stype,
        page=pn,
    )
    return html_cache_response(html, cache_ttl, cache_hit)


def _normalize_hub_episode(ep_item: dict) -> dict | None:
    ep_id = parse_optional_int(ep_item.get("id"), min_value=1)
    if ep_id is None:
        ep_id = parse_optional_int(ep_item.get("ep_id"), min_value=1)
    if ep_id is None:
        return None
    aid = ep_item.get("aid")
    return {
        "title": str(ep_item.get("title") or "").strip(),
        "long_title": str(ep_item.get("long_title") or "").strip(),
        "bvid": _resolve_episode_bvid(ep_item),
        "aid": aid,
        "ep_id": ep_id,
        "cover": _normalize_pic_url(ep_item.get("cover")),
        "duration": _pgc_duration_to_seconds(ep_item.get("duration")),
    }


def _collect_hub_sections(main_raw, extra_raw) -> tuple[list[dict], list[dict]]:
    sections: list[dict] = []
    flat_episodes: list[dict] = []

    if isinstance(main_raw, list):
        main_eps = [
            norm for ep in main_raw if isinstance(ep, dict) and (norm := _normalize_hub_episode(ep)) is not None
        ]
        if main_eps:
            sections.append({"id": "main", "title": "", "is_main": True, "episodes": main_eps})
            flat_episodes.extend(main_eps)

    if isinstance(extra_raw, list):
        for idx, sec in enumerate(extra_raw):
            if not isinstance(sec, dict):
                continue
            raw_sec_eps = sec.get("episodes")
            if not isinstance(raw_sec_eps, list):
                continue
            sec_eps = [
                norm for ep in raw_sec_eps if isinstance(ep, dict) and (norm := _normalize_hub_episode(ep)) is not None
            ]
            if sec_eps:
                sections.append(
                    {
                        "id": f"sec-{idx}",
                        "title": str(sec.get("title") or "").strip(),
                        "is_main": False,
                        "episodes": sec_eps,
                    }
                )
                flat_episodes.extend(sec_eps)

    return sections, flat_episodes


def _season_missing_hub_metadata(season: dict) -> bool:
    if not isinstance(season, dict) or not season.get("title"):
        return True
    return not any(k in season for k in ("areas", "styles", "new_ep", "rating", "seasons"))


def _meta_from_season(season: dict) -> dict:
    return {
        "title": season.get("title") or "",
        "cover": _normalize_pic_url(season.get("cover")),
        "evaluate": season.get("evaluate") or "",
        "areas": season.get("areas") if isinstance(season.get("areas"), list) else [],
        "styles": season.get("styles") if isinstance(season.get("styles"), list) else [],
        "new_ep": season.get("new_ep") if isinstance(season.get("new_ep"), dict) else {},
        "rating": season.get("rating") if isinstance(season.get("rating"), dict) else None,
        "stat": season.get("stat") if isinstance(season.get("stat"), dict) else {},
        "seasons": normalize_pgc_seasons(season.get("seasons")),
    }


def _merge_legacy_meta(meta: dict, raw_media: dict) -> dict:
    merged = dict(meta)
    if not merged.get("title") and raw_media.get("title"):
        merged["title"] = raw_media["title"]
    if not merged.get("cover"):
        legacy_cover = _normalize_pic_url(raw_media.get("cover"))
        if legacy_cover:
            merged["cover"] = legacy_cover
    if not merged.get("evaluate") and raw_media.get("evaluate"):
        merged["evaluate"] = raw_media["evaluate"]
    if not merged.get("areas") and isinstance(raw_media.get("areas"), list):
        merged["areas"] = raw_media["areas"]
    if not merged.get("styles") and isinstance(raw_media.get("styles"), list):
        merged["styles"] = raw_media["styles"]
    if not merged.get("new_ep") and isinstance(raw_media.get("new_ep"), dict):
        merged["new_ep"] = raw_media["new_ep"]
    if not merged.get("rating") and isinstance(raw_media.get("rating"), dict):
        merged["rating"] = raw_media["rating"]
    if not merged.get("stat") and isinstance(raw_media.get("stat"), dict):
        merged["stat"] = raw_media["stat"]
    if not merged.get("seasons") and isinstance(raw_media.get("seasons"), list):
        merged["seasons"] = normalize_pgc_seasons(raw_media["seasons"])
    return merged


@bangumi_bp.route("/view/<int(min=1):ssid>")
async def bangumi_view(ssid):
    cache_ttl = shared.cache_minutes("bangumi_minutes", 60) * 60
    cache_hit = False
    meta = None
    episodes: list[dict] = []
    sections: list[dict] = []
    seasons: list[dict] = []

    pgc_result = None
    try:
        async with asyncio.timeout(10.0):
            pgc_result = await get_pgc_season_by_ssid(ssid, credential=shared.appcred)
    except Exception as e_pgc:
        print(f"[Bangumi] PGC season lookup fallback for ssid {ssid}: {e_pgc}")

    if pgc_result is not None and is_usable_pgc_season(pgc_result.season):
        season = pgc_result.season
        cache_hit = bool(pgc_result.from_cache)
        meta = _meta_from_season(season)
        sections, episodes = _collect_hub_sections(season.get("episodes"), season.get("section"))
        seasons = meta.get("seasons") or []
        if _season_missing_hub_metadata(season):
            try:
                b = bangumi.Bangumi(ssid=ssid, credential=shared.appcred)
                async with asyncio.timeout(10.0):
                    meta_data = await b.get_meta()
                raw_media = meta_data.get("media") if isinstance(meta_data, dict) else None
                if isinstance(raw_media, dict):
                    meta = _merge_legacy_meta(meta, raw_media)
                    seasons = meta.get("seasons") or []
            except Exception as e_meta:
                print(f"[Bangumi] Warning: Legacy meta enrichment failed for ssid {ssid}: {e_meta}")
    else:

        async def _load_bangumi_fallback():
            b = bangumi.Bangumi(ssid=ssid, credential=shared.appcred)
            try:
                async with asyncio.timeout(10.0):
                    meta_data = await b.get_meta()
                if not meta_data:
                    raise Exception("Bilibili returned no valid bangumi metadata")

                raw_media = meta_data.get("media") if isinstance(meta_data, dict) else None
                raw_media_dict = raw_media if isinstance(raw_media, dict) else {}
                main_raw = []
                extra_raw = []

                try:
                    eps_data = await b.get_episode_list()
                    if isinstance(eps_data, dict):
                        main_section = eps_data.get("main_section")
                        main_eps = main_section.get("episodes") if isinstance(main_section, dict) else None
                        if isinstance(main_eps, list):
                            main_raw = list(main_eps)
                        raw_sections = eps_data.get("section")
                        if isinstance(raw_sections, list):
                            extra_raw = list(raw_sections)
                except Exception as e_eps:
                    print(f"[Bangumi] Warning: Could not fetch episodes for ssid {ssid}: {e_eps}")

                if not main_raw and not extra_raw and raw_media_dict:
                    meta_eps = raw_media_dict.get("episodes")
                    main_raw = list(meta_eps) if isinstance(meta_eps, list) else []

                if not main_raw and not extra_raw and not raw_media_dict:
                    raise Exception(
                        "Bilibili returned empty bangumi data; the content may be removed or region-restricted."
                    )

                loaded_meta = _meta_from_season(raw_media_dict)
                loaded_sections, loaded_eps = _collect_hub_sections(main_raw, extra_raw)
                loaded_seasons = loaded_meta["seasons"]
                return loaded_meta, loaded_eps, loaded_sections, loaded_seasons, None
            except Exception as e:
                print(f"[Bangumi] Error fetching ssid {ssid}: {e}")
                return None, None, None, None, e

        meta, episodes, sections, seasons, err = await _bangumi_sf.do(str(ssid), _load_bangumi_fallback)
        if err is not None:
            return (
                await shared.render_template_with_theme(
                    "error.html",
                    status="Bangumi load failed",
                    desc="Backend server sent an invalid response",
                    suggest="This content is usually unavailable in your region or has been removed by Bilibili. Please try again later.",
                ),
                500,
            )

    html = await shared.render_template_with_theme(
        "bangumi_view.html",
        meta=meta,
        episodes=episodes or [],
        sections=sections or [],
        seasons=seasons or [],
        ssid=ssid,
        nyaa_enabled=shared.appconf["site"]["nyaa_bangumi"],
    )
    return html_cache_response(html, cache_ttl, cache_hit)


@bangumi_bp.route("/play/ss<int(min=1):ssid>")
@bangumi_bp.route("/play/ss<int(min=1):ssid>/")
async def bangumi_play_season(ssid):
    return redirect(url_for("bangumi.bangumi_view", ssid=ssid))


def _safe_int(v, default=0) -> int:
    try:
        if v == "--" or v is None:
            return default
        return int(v)
    except ValueError, TypeError:
        return default


def _pgc_duration_to_seconds(value) -> int:
    if isinstance(value, bool):
        return 0
    ms = _safe_int(value, 0)
    if ms <= 0:
        return 0
    return ms // 1000


def _resolve_episode_bvid(ep: dict) -> str | None:
    bvid = ep.get("bvid")
    if isinstance(bvid, str):
        bvid = bvid.strip()
        if is_valid_bvid(bvid):
            return bvid
    aid = ep.get("aid")
    if aid and not isinstance(aid, bool):
        try:
            resolved = av2bv(aid)
        except ArgsException, TypeError, ValueError:
            return None
        if is_valid_bvid(resolved):
            return resolved
    return None


def _normalize_pic_url(url) -> str:
    if not isinstance(url, str):
        return ""
    if url.startswith("http:"):
        return "https:" + url[5:]
    return url


def _format_bangumi_ep_title(ep: dict, eid: int) -> str:
    ep_title = str(ep.get("title") or "").strip()
    long_title = str(ep.get("long_title") or "").strip()
    if ep_title and long_title and long_title != ep_title:
        return f"{ep_title}. {long_title}"
    return ep_title or long_title or f"ep{eid}"


def _build_bangumi_season(res: dict, ep_id: int, current_ep: dict) -> dict:
    season_cover = _normalize_pic_url(res.get("cover"))
    sections: list[dict] = []
    flat_ep_ids: list[int] = []

    def _collect_section_eps(raw_eps) -> list[dict]:
        items: list[dict] = []
        if not isinstance(raw_eps, list):
            return items
        for ep in raw_eps:
            if not isinstance(ep, dict):
                continue
            eid = ep.get("id")
            if eid is None:
                continue
            eid_int = _safe_int(eid, -1)
            if eid_int <= 0:
                continue
            pic = _normalize_pic_url(ep.get("cover")) or season_cover
            items.append(
                {
                    "ep_id": eid_int,
                    "bvid": _resolve_episode_bvid(ep) or "",
                    "title": _format_bangumi_ep_title(ep, eid_int),
                    "short_title": str(ep.get("title") or "").strip(),
                    "long_title": str(ep.get("long_title") or "").strip(),
                    "pic": pic,
                    "duration": _pgc_duration_to_seconds(ep.get("duration")),
                }
            )
            flat_ep_ids.append(eid_int)
        return items

    main_eps = _collect_section_eps(res.get("episodes"))
    if main_eps:
        sections.append({"title": "", "is_main": True, "episodes": main_eps})

    for sec in res.get("section") or []:
        if not isinstance(sec, dict):
            continue
        sec_eps = _collect_section_eps(sec.get("episodes"))
        if sec_eps:
            sections.append(
                {
                    "title": str(sec.get("title") or "").strip(),
                    "is_main": False,
                    "episodes": sec_eps,
                }
            )

    prev_ep_id = None
    next_ep_id = None
    if ep_id in flat_ep_ids:
        pos = flat_ep_ids.index(ep_id)
        if pos > 0:
            prev_ep_id = flat_ep_ids[pos - 1]
        if pos + 1 < len(flat_ep_ids):
            next_ep_id = flat_ep_ids[pos + 1]

    return {
        "ssid": res.get("season_id"),
        "title": res.get("title") or "",
        "cover": season_cover,
        "ep_count": len(flat_ep_ids),
        "sections": sections,
        "seasons": normalize_pgc_seasons(res.get("seasons")),
        "current_ep_id": ep_id,
        "current_ep_label": _format_bangumi_ep_title(current_ep, ep_id),
        "prev_ep_id": prev_ep_id,
        "next_ep_id": next_ep_id,
    }


@bangumi_bp.route("/play/ep<int(min=1):ep_id>")
@bangumi_bp.route("/play/ep<int(min=1):ep_id>/")
@rate_limit(**RATE_LIMITS["normal"])
async def bangumi_play(ep_id):
    ato = request.args.get("ato") == "1"
    is_audio = request.args.get("listen") == "1"
    try:
        pgc_result = await get_pgc_season_by_ep(ep_id, credential=shared.appcred)
        res = pgc_result.season
        current_ep = pgc_result.episode
        if not current_ep:
            raise Exception("Episode not found in season data")

        bvid = _resolve_episode_bvid(current_ep)
        if not bvid:
            raise ValueError(f"Episode {ep_id} has no valid bvid or aid")
        cid = current_ep.get("cid")
        ssid = res.get("season_id")

        pub_time_str = res.get("pub_time", "")
        pub_ts = 0
        if pub_time_str:
            try:
                dt = datetime.strptime(pub_time_str, "%Y-%m-%d %H:%M:%S")
                pub_ts = int(dt.timestamp())
            except Exception:
                pub_ts = 0

        raw_stat = res.get("stat")
        stat = raw_stat if isinstance(raw_stat, dict) else {}
        vinfo = {
            "title": f"{res.get('title', '')} - {current_ep.get('title', '')}",
            "desc": res.get("evaluate", "No description"),
            "pic": _normalize_pic_url(current_ep.get("cover")) or _normalize_pic_url(res.get("cover")),
            "owner": {"name": "Bangumi (Official)", "mid": 0, "face": ""},
            "stat": {
                "view": _safe_int(stat.get("views")),
                "like": _safe_int(stat.get("likes")),
                "coin": _safe_int(stat.get("coins")),
                "favorite": _safe_int(stat.get("favorites")),
                "share": _safe_int(stat.get("share")),
            },
            "pubdate": pub_ts,
            "bvid": bvid,
            "cid": cid,
            "duration": _pgc_duration_to_seconds(current_ep.get("duration")),
        }

        vset = [{"page": 1, "part": current_ep.get("long_title", current_ep.get("title"))}]
        bangumi_season = _build_bangumi_season(res, ep_id, current_ep)

    except Exception as e:
        import traceback

        traceback.print_exc()
        print(f"[Bangumi] Play Error: {e}")
        return (
            await shared.render_template_with_theme(
                "error.html",
                status="Bangumi load failed",
                desc="Failed to load bangumi info. Please check your network or try again later.",
                suggest="Please check your network or try again later.",
            ),
            500,
        )

    return await shared.render_template_with_theme(
        "video.html",
        vid=bvid,
        vinfo=vinfo,
        vcomments={"page": {"count": 0}, "replies": []},
        vrelated=[],
        keywords="",
        supported_src=[],
        ato=ato,
        is_audio=is_audio,
        idx=0,
        vset=vset,
        is_live=False,
        ep_id=ep_id,
        ssid=ssid,
        bangumi_season=bangumi_season,
    )


# One nyaa lookup fans out to a Bilibili meta call plus up to 9 nyaa.si page
# scrapes, so structured results are cached by season and concurrent misses
# share one in-flight build (singleflight); sidebar HTML is rendered per request.
NYAA_CACHE_TTL = 3600
NYAA_EMPTY_CACHE_TTL = 300
_nyaa_sf: SingleflightGroup[tuple[dict | None, bool]] = SingleflightGroup(cancel_on_empty=False)


def _empty_nyaa_payload() -> dict:
    return {"sidebar_html": "", "ep_torrents": {}}


def _is_valid_nyaa_data(data) -> bool:
    return (
        isinstance(data, dict)
        and isinstance(data.get("collection_torrents"), list)
        and isinstance(data.get("ep_torrents"), dict)
        and isinstance(data.get("search_query"), str)
        and isinstance(data.get("is_fallback"), bool)
    )


def _is_fresh_nyaa_cache(data, *, now: float | None = None) -> bool:
    if not _is_valid_nyaa_data(data):
        return False
    is_empty = not data["collection_torrents"] and not data["ep_torrents"]
    max_age = NYAA_EMPTY_CACHE_TTL if is_empty else NYAA_CACHE_TTL
    return is_entry_within_ttl(data, max_age, now=now)


async def _render_nyaa_response_payload(data: dict) -> dict:
    sidebar_html = await shared.render_template_with_theme(
        "components/nyaa_sidebar.html",
        collection_torrents=data["collection_torrents"],
        search_query=data["search_query"],
        is_fallback=data["is_fallback"],
    )
    return {"sidebar_html": sidebar_html, "ep_torrents": data["ep_torrents"]}


_UNSET = object()


@bangumi_bp.route("/api/nyaa/<int(min=1):ssid>")
@rate_limit(**RATE_LIMITS["search"], key_func=ip_family_key("nyaa"))
async def bangumi_nyaa_api(ssid):
    if not shared.appconf["site"]["nyaa_bangumi"]:
        return jsonify(_empty_nyaa_payload())

    cache_key = f"nyaa:data:v1:{ssid}"
    bangumi_ttl = shared.cache_minutes("bangumi_minutes", 60) * 60
    prefetched_bg = _UNSET
    if bangumi_ttl > 0:
        raw_nyaa, raw_bg = await shared.cache_mget(
            (cache_key, season_cache_key(ssid)),
            max(NYAA_CACHE_TTL, bangumi_ttl),
        )
        now = time.time()
        cached = raw_nyaa if _is_fresh_nyaa_cache(raw_nyaa, now=now) else None
        prefetched_bg = raw_bg if is_entry_within_ttl(raw_bg, bangumi_ttl, now=now) else None
    else:
        raw_nyaa = await shared.cache_get(cache_key, NYAA_CACHE_TTL)
        cached = raw_nyaa if _is_fresh_nyaa_cache(raw_nyaa) else None
    if cached is not None:
        return jsonify(await _render_nyaa_response_payload(cached))

    try:
        data, _cacheable = await _nyaa_sf.do(
            str(ssid), lambda: _build_nyaa_data(ssid, cache_key, prefetched_bg=prefetched_bg)
        )
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print(f"[Bangumi] nyaa lookup failed for ss{ssid}: {type(e).__name__}: {e}")
        return jsonify(_empty_nyaa_payload())
    if not _is_valid_nyaa_data(data):
        return jsonify(_empty_nyaa_payload())
    return jsonify(await _render_nyaa_response_payload(data))


async def _build_nyaa_data(ssid, cache_key, *, prefetched_bg=_UNSET) -> tuple[dict | None, bool]:
    """Return ``(structured_data, cacheable)``; the owner build also writes the cache."""
    # 1. Get the title (reuse cached pgc:season:{ssid} before calling upstream)
    raw_title = ""
    if prefetched_bg is not _UNSET:
        cached_bg = prefetched_bg
    else:
        bangumi_ttl = shared.cache_minutes("bangumi_minutes", 60) * 60
        cached_bg = await shared.cache_get(season_cache_key(ssid), bangumi_ttl) if bangumi_ttl > 0 else None
    if isinstance(cached_bg, dict) and isinstance(cached_bg.get("title"), str):
        raw_title = cached_bg["title"]
    if not raw_title:
        b = bangumi.Bangumi(ssid=ssid, credential=shared.appcred)
        try:
            async with asyncio.timeout(5.0):
                meta_data = await b.get_meta()
        except Exception as e:
            print(f"[Bangumi] nyaa meta lookup failed for ss{ssid}: {type(e).__name__}: {e}")
            return None, False
        raw_media = meta_data.get("media") if isinstance(meta_data, dict) else None
        title = raw_media.get("title") if isinstance(raw_media, dict) else None
        raw_title = title if isinstance(title, str) else ""

    if not raw_title:
        return None, False

    # 2. Clean up the search query
    # Strip bracketed content (e.g. region-only tags, season suffixes)
    search_query = re.sub(r"[\(（].*?[\)）]", " ", raw_title)
    # Strip special punctuation, keep spaces
    search_query = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9\s]", " ", search_query)
    # Collapse whitespace
    search_query = re.sub(r"\s+", " ", search_query).strip()

    # If the title is too long (over 30 chars), truncate to the first 30 chars to improve match rate
    if len(search_query) > 30:
        simplified_query = search_query[:30].strip()
    else:
        simplified_query = search_query

    # Build Simplified/Traditional Chinese variants
    simplified_query = f"({zhconv(simplified_query, 'zh-hans')})|({zhconv(simplified_query, 'zh-hant')})"
    print(f"[Bangumi] Search Query: {simplified_query}")

    # Build a query with Chinese tags (Nyaa supports parenthesized union search)
    # Add common Chinese tags and well-known Chinese sub groups to ensure Chinese results
    cn_tags = "(CHT|CHS|繁|简|BIG5|喵萌|VCB|LoliHouse|JasinChen|Raws)"
    final_query = f"{simplified_query} {cn_tags}"

    # 3. Run the search
    had_upstream_error = False

    async def _run_search(query: str, *, trusted_only: bool) -> list:
        nonlocal had_upstream_error
        try:
            return await search_nyaa(query, trusted_only=trusted_only, max_pages=3, raise_on_error=True)
        except NyaaFetchError as exc:
            had_upstream_error = True
            print(f"[Bangumi] nyaa search error for ss{ssid}: {exc}")
            return []

    # First attempt: simplified title + Chinese tags + trusted-only results
    torrents = await _run_search(final_query, trusted_only=True)
    is_fallback = False

    if not torrents:
        # Second attempt: include untrusted results (many sub groups are not Trusted)
        torrents = await _run_search(final_query, trusted_only=False)
        is_fallback = True

    if not torrents and simplified_query != search_query:
        # Third attempt: full title without tags (last-resort fallback)
        torrents = await _run_search(search_query, trusted_only=False)

    # 4. Classification and filtering logic
    def is_chinese_resource(title):
        # 1. Titles containing CJK characters are very likely Chinese resources
        if re.search(r"[\u4e00-\u9fa5]", title):
            return True
        # 2. Check common Chinese tags
        if re.search(r"CHT|CHS|繁|简|BIG5|GB|CHT&CHS|CHS&CHT", title, re.I):
            return True
        # 3. Well-known Chinese sub groups or keywords
        chinese_keywords = [
            "喵萌",
            "VCB",
            "LoliHouse",
            "抽風",
            "千夏",
            "極影",
            "動漫國",
            "漫遊",
            "幻櫻",
            "悠哈",
            "豌豆",
            "風之聖殿",
            "BeanSub",
            "Lilith",
            "ANi",
        ]
        for kw in chinese_keywords:
            if kw.lower() in title.lower():
                return True
        return False

    def extract_episode(title):
        clean_title = re.sub(
            r"10-?bit|Hi10[Pp]?|1080[Pp]|720[Pp]|4[Kk]|2[Kk]|[Hh][. ]?26[45]|[Xx]26[45]|[Vv][Cc][Bb]-?[Ss]tudio|"
            r"[Bb][Dd][Rr]ip|[Ww][Ee][Bb]-?[Dd][Ll]|[Bb]lu-?ray|[Rr]eseed|[Mm]ulti-?[Aa]udio|"
            r"\d{4}年|\d{1,2}月(?:新番|番)|[Hh][Cc]|"
            r"\[\d{4}[.\-/]\d{2}[.\-/]\d{2}\]",
            " ",
            title,
            flags=re.I,
        )
        if re.search(
            r"\[Fin\]|Complete|全[集部]|合集|剧[场場]版|Movie|OVA|SP|\d{1,3}[-~]\d{1,3}|TV\+Movie|TV\+OVA",
            clean_title,
            re.I,
        ):
            if not re.search(r"[Ee](\d{1,3})|第\s?(\d{1,3})\s?[話话]", clean_title):
                return None
        patterns = [
            r"[Ee](\d{1,3})",
            r"第\s?(\d{1,3})\s?[話话]",
            r"\[(\d{1,3})(?:[vV]?\d?.*?|)\]",
            r"\s(\d{1,3})\s",
            r"-\s(\d{1,3})(?!\d)",
            r"(\d{1,3})\.mp4",
        ]
        for p in patterns:
            match = re.search(p, clean_title)
            if match:
                return int(match.group(1))
        return None

    ep_torrents = {}
    collection_torrents = []
    for t in torrents:
        # Filter out non-Chinese resources
        if not is_chinese_resource(t.title):
            continue

        ep_num = extract_episode(t.title)
        if ep_num is not None:
            if ep_num not in ep_torrents:
                ep_torrents[ep_num] = []
            ep_torrents[ep_num].append(t)
        else:
            collection_torrents.append(t)

    serializable_collection = [
        {"title": t.title, "magnet_url": t.magnet_url, "seeders": t.seeders, "leechers": t.leechers, "size": t.size}
        for t in collection_torrents
    ]

    # Format ep_torrents for JSON serialization (Torrent objects to dicts)
    serializable_ep_torrents = {}
    for ep_num, ep_list in ep_torrents.items():
        # String keys: identical to what jsonify emitted, and JSON-cacheable.
        serializable_ep_torrents[str(ep_num)] = [
            {"title": t.title, "magnet": t.magnet_url, "seeders": t.seeders, "leechers": t.leechers, "size": t.size}
            for t in ep_list
        ]

    nyaa_data = {
        "collection_torrents": serializable_collection,
        "ep_torrents": serializable_ep_torrents,
        "search_query": search_query,
        "is_fallback": is_fallback,
    }
    cacheable = bool(torrents) or not had_upstream_error
    if cacheable:
        ttl = NYAA_CACHE_TTL if torrents else NYAA_EMPTY_CACHE_TTL
        await shared.cache_set(cache_key, nyaa_data, ttl)
    return nyaa_data, cacheable
