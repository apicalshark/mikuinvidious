# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from quart import Blueprint, Response, jsonify, redirect, request, url_for
from zhconv_rs import zhconv

import miku.state as shared
from miku.api import bangumi
from miku.api.bvid import av2bv
from miku.core.rate_limit import RATE_LIMITS, get_client_ip, rate_limit
from miku.core.singleflight import SingleflightGroup
from miku.media.nyaa import search_nyaa
from miku.services.pgc import get_pgc_season_by_ep

bangumi_bp = Blueprint("bangumi", __name__, url_prefix="/bangumi")
_bangumi_sf = SingleflightGroup()

# Load filter configuration
params_path = Path(bangumi.__file__).parent / "data" / "bangumi_index_params.json"
try:
    with open(params_path, encoding="utf-8") as f:
        INDEX_PARAMS = json.load(f)
except Exception:
    INDEX_PARAMS = {}


def _is_healthy_bangumi_index_payload(payload) -> bool:
    return isinstance(payload, dict) and isinstance(payload.get("list"), list) and bool(payload["list"])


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
    cache_hit: bool | str = False
    res = None

    if cache_ttl > 0:
        cached = await shared.cache_get(cache_key, cache_ttl)
        if isinstance(cached, dict) and _is_healthy_bangumi_index_payload(cached.get("payload")):
            res = cached["payload"]
            cache_hit = True

    if not cache_hit:

        async def _load_bangumi_index():
            if cache_ttl > 0:
                cached = await shared.cache_get(cache_key, cache_ttl)
                if isinstance(cached, dict) and _is_healthy_bangumi_index_payload(cached.get("payload")):
                    return cached["payload"], True
            try:
                loaded = await Api(**api_info, credential=shared.appcred).update_params(**query_params).result
            except Exception as e:
                if cache_ttl > 0:
                    stale_data, is_stale = await shared.cache_get_stale(cache_key, cache_ttl)
                    if isinstance(stale_data, dict) and _is_healthy_bangumi_index_payload(stale_data.get("payload")):
                        return stale_data["payload"], "STALE" if is_stale else True
                print(f"[Bangumi] Index API Error: {e}")
                return {"list": [], "has_next": 0}, False
            if cache_ttl > 0 and _is_healthy_bangumi_index_payload(loaded):
                await shared.cache_set(cache_key, {"payload": loaded}, cache_ttl)
            if not isinstance(loaded, dict):
                return {"list": [], "has_next": 0}, False
            if not isinstance(loaded.get("list"), list):
                loaded = {**loaded, "list": []}
            return loaded, False

        res, cache_hit = await _bangumi_sf.do(cache_key, _load_bangumi_index)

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
    if cache_ttl > 0:
        return Response(
            html,
            status=200,
            content_type="text/html",
            headers={"X-Cache": "STALE" if cache_hit == "STALE" else ("HIT" if cache_hit else "MISS")},
        )
    return html


@bangumi_bp.route("/view/<int:ssid>")
async def bangumi_view(ssid):
    cache_ttl = shared.cache_minutes("bangumi_minutes", 60) * 60
    cache_key = f"bangumi:data:{ssid}"
    cache_hit = False
    meta = episodes = None
    if cache_ttl > 0:
        data = await shared.cache_get(cache_key, cache_ttl)
        if (
            isinstance(data, dict)
            and isinstance(data.get("meta"), dict)
            and data.get("meta")
            and isinstance(data.get("episodes"), list)
        ):
            meta, episodes = data["meta"], data["episodes"]
            cache_hit = True
    if cache_hit:
        html = await shared.render_template_with_theme(
            "bangumi_view.html",
            meta=meta,
            episodes=episodes,
            ssid=ssid,
            nyaa_enabled=shared.appconf["site"]["nyaa_bangumi"],
        )
        return Response(html, status=200, content_type="text/html", headers={"X-Cache": "HIT"})

    async def _load_bangumi():
        if cache_ttl > 0:
            cached = await shared.cache_get(cache_key, cache_ttl)
            if (
                isinstance(cached, dict)
                and isinstance(cached.get("meta"), dict)
                and cached.get("meta")
                and isinstance(cached.get("episodes"), list)
            ):
                return cached["meta"], cached["episodes"], True, None
        b = bangumi.Bangumi(ssid=ssid, credential=shared.appcred)
        try:
            async with asyncio.timeout(10.0):
                meta_data = await b.get_meta()
            if not meta_data:
                raise Exception("Bilibili returned no valid bangumi metadata")

            raw_media = meta_data.get("media") if isinstance(meta_data, dict) else None
            loaded_meta = raw_media if isinstance(raw_media, dict) else {}
            raw_eps = []

            try:
                eps_data = await b.get_episode_list()
                if isinstance(eps_data, dict):
                    main_section = eps_data.get("main_section")
                    main_eps = main_section.get("episodes") if isinstance(main_section, dict) else None
                    if isinstance(main_eps, list):
                        raw_eps = list(main_eps)
                    if not raw_eps:
                        sections = eps_data.get("section")
                        if isinstance(sections, list):
                            for section in sections:
                                if not isinstance(section, dict):
                                    continue
                                sec_eps = section.get("episodes")
                                if isinstance(sec_eps, list):
                                    raw_eps.extend(sec_eps)
            except Exception as e_eps:
                print(f"[Bangumi] Warning: Could not fetch episodes for ssid {ssid}: {e_eps}")

            if not raw_eps and loaded_meta:
                meta_eps = loaded_meta.get("episodes")
                raw_eps = list(meta_eps) if isinstance(meta_eps, list) else []

            if not raw_eps and not loaded_meta:
                raise Exception(
                    "Bilibili returned empty bangumi data; the content may be removed or region-restricted."
                )

            loaded_eps = []
            for ep_item in raw_eps:
                if not isinstance(ep_item, dict):
                    continue
                loaded_eps.append(
                    {
                        "title": ep_item.get("title"),
                        "long_title": ep_item.get("long_title"),
                        "bvid": ep_item.get("bvid") or (av2bv(ep_item.get("aid")) if ep_item.get("aid") else None),
                        "aid": ep_item.get("aid"),
                        "ep_id": ep_item.get("id"),
                    }
                )
        except Exception as e:
            print(f"[Bangumi] Error fetching ssid {ssid}: {e}")
            return None, None, False, e

        if cache_ttl > 0 and isinstance(loaded_meta, dict) and loaded_meta:
            await shared.cache_set(cache_key, {"meta": loaded_meta, "episodes": loaded_eps}, cache_ttl)
        return loaded_meta, loaded_eps, False, None

    meta, episodes, cache_hit, err = await _bangumi_sf.do(str(ssid), _load_bangumi)
    if err is not None:
        return await shared.render_template_with_theme(
            "error.html",
            status="Bangumi load failed",
            desc="Backend server sent an invalid response",
            suggest="This content is usually unavailable in your region or has been removed by Bilibili. Please try again later.",
        )

    html = await shared.render_template_with_theme(
        "bangumi_view.html",
        meta=meta,
        episodes=episodes,
        ssid=ssid,
        nyaa_enabled=shared.appconf["site"]["nyaa_bangumi"],
    )
    if cache_ttl > 0 and cache_hit:
        return Response(html, status=200, content_type="text/html", headers={"X-Cache": "HIT"})
    if cache_ttl > 0:
        return Response(html, status=200, content_type="text/html", headers={"X-Cache": "MISS"})
    return html


@bangumi_bp.route("/play/ss<int:ssid>")
@bangumi_bp.route("/play/ss<int:ssid>/")
async def bangumi_play_season(ssid):
    return redirect(url_for("bangumi.bangumi_view", ssid=ssid))


def _safe_int(v, default=0) -> int:
    try:
        if v == "--" or v is None:
            return default
        return int(v)
    except ValueError, TypeError:
        return default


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
                    "bvid": ep.get("bvid") or "",
                    "title": _format_bangumi_ep_title(ep, eid_int),
                    "short_title": str(ep.get("title") or "").strip(),
                    "long_title": str(ep.get("long_title") or "").strip(),
                    "pic": pic,
                    "duration": _safe_int(ep.get("duration")),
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
        "current_ep_id": ep_id,
        "current_ep_label": _format_bangumi_ep_title(current_ep, ep_id),
        "prev_ep_id": prev_ep_id,
        "next_ep_id": next_ep_id,
    }


@bangumi_bp.route("/play/ep<int:ep_id>")
@bangumi_bp.route("/play/ep<int:ep_id>/")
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

        bvid = current_ep.get("bvid")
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

        vinfo = {
            "title": f"{res.get('title', '')} - {current_ep.get('title', '')}",
            "desc": res.get("evaluate", "No description"),
            "pic": current_ep.get("cover") or res.get("cover"),
            "owner": {"name": "Bangumi (Official)", "mid": 0, "face": ""},
            "stat": {
                "view": _safe_int(res.get("stat", {}).get("views")),
                "like": _safe_int(res.get("stat", {}).get("likes")),
                "coin": _safe_int(res.get("stat", {}).get("coins")),
                "favorite": _safe_int(res.get("stat", {}).get("favorites")),
                "share": _safe_int(res.get("stat", {}).get("share")),
            },
            "pubdate": pub_ts,
            "bvid": bvid,
            "cid": cid,
            "duration": _safe_int(current_ep.get("duration")),
        }

        vset = [{"page": 1, "part": current_ep.get("long_title", current_ep.get("title"))}]
        bangumi_season = _build_bangumi_season(res, ep_id, current_ep)

    except Exception as e:
        import traceback

        traceback.print_exc()
        print(f"[Bangumi] Play Error: {e}")
        return await shared.render_template_with_theme(
            "error.html",
            status="Bangumi load failed",
            desc="Failed to load bangumi info. Please check your network or try again later.",
            suggest="Please check your network or try again later.",
        )

    return await shared.render_template_with_theme(
        "video.html",
        include_csrf=shared.downloads_allowed(),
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
# scrapes, so results are cached by season, theme and locale and concurrent
# misses for the same variant share one in-flight build (singleflight).
NYAA_CACHE_TTL = 3600
_nyaa_sf: SingleflightGroup[tuple[dict, bool]] = SingleflightGroup(cancel_on_empty=False)


def _empty_nyaa_payload() -> dict:
    return {"sidebar_html": "", "ep_torrents": {}}


async def _nyaa_ip_key(req) -> str:
    """One bucket per client IP across every season (path embeds ssid)."""
    return f"{get_client_ip(req)}:nyaa"


@bangumi_bp.route("/api/nyaa/<int:ssid>")
@rate_limit(**RATE_LIMITS["search"], key_func=_nyaa_ip_key)
async def bangumi_nyaa_api(ssid):
    if not shared.appconf["site"]["nyaa_bangumi"]:
        return jsonify(_empty_nyaa_payload())

    cache_key = f"nyaa:v2:{ssid}:{shared.detect_theme()}:{shared.detect_locale()}"
    cached = await shared.cache_get(cache_key, NYAA_CACHE_TTL)
    if isinstance(cached, dict) and "sidebar_html" in cached and "ep_torrents" in cached:
        return jsonify({"sidebar_html": cached["sidebar_html"], "ep_torrents": cached["ep_torrents"]})

    try:
        payload, _cacheable = await _nyaa_sf.do(cache_key, lambda: _build_nyaa_payload(ssid, cache_key))
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print(f"[Bangumi] nyaa lookup failed for ss{ssid}: {type(e).__name__}: {e}")
        return jsonify(_empty_nyaa_payload())
    return jsonify(payload)


async def _build_nyaa_payload(ssid, cache_key) -> tuple[dict, bool]:
    """Return ``(payload, cacheable)``; the owner build also writes the cache."""
    # 1. Get the title
    b = bangumi.Bangumi(ssid=ssid, credential=shared.appcred)
    try:
        async with asyncio.timeout(5.0):
            meta_data = await b.get_meta()
    except Exception as e:
        print(f"[Bangumi] nyaa meta lookup failed for ss{ssid}: {type(e).__name__}: {e}")
        return _empty_nyaa_payload(), False
    meta = meta_data.get("media", {}) if meta_data else {}
    raw_title = meta.get("title", "")

    if not raw_title:
        return _empty_nyaa_payload(), False

    # 2. Clean up the search query
    raw_title = meta.get("title", "")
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
    # First attempt: simplified title + Chinese tags + trusted-only results
    torrents = await search_nyaa(final_query, trusted_only=True, max_pages=3)
    is_fallback = False

    if not torrents:
        # Second attempt: include untrusted results (many sub groups are not Trusted)
        torrents = await search_nyaa(final_query, trusted_only=False, max_pages=3)
        is_fallback = True

    if not torrents and simplified_query != search_query:
        # Third attempt: full title without tags (last-resort fallback)
        torrents = await search_nyaa(search_query, trusted_only=False, max_pages=3)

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
        # 4. Exclude resources explicitly tagged as other languages with no Chinese (e.g. Erai-raws multi-language packs)
        # Titles containing [POR-BR], [SPA-LA], [RUS], etc. that failed the checks above count as non-Chinese
        if re.search(r"\[POR-BR\]|\[SPA-LA\]|\[RUS\]|\[FRA\]|\[GER\]", title, re.I):
            return False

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

    sidebar_html = await shared.render_template_with_theme(
        "components/nyaa_sidebar.html",
        collection_torrents=collection_torrents,
        search_query=search_query,
        is_fallback=is_fallback,
    )

    # Format ep_torrents for JSON serialization (Torrent objects to dicts)
    serializable_ep_torrents = {}
    for ep_num, torrents in ep_torrents.items():
        # String keys: identical to what jsonify emitted, and JSON-cacheable.
        serializable_ep_torrents[str(ep_num)] = [
            {"title": t.title, "magnet": t.magnet_url, "seeders": t.seeders, "leechers": t.leechers, "size": t.size}
            for t in torrents
        ]

    payload = {"sidebar_html": sidebar_html, "ep_torrents": serializable_ep_torrents}
    cacheable = bool(torrents)
    if cacheable:
        await shared.cache_set(cache_key, payload, NYAA_CACHE_TTL)
    return payload, cacheable
