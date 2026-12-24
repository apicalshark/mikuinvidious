# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import datetime
import hashlib
import json
import re
from urllib.parse import urlparse

from quart import abort, jsonify, redirect, request, url_for

import miku.media.transformers as transformers
from miku.api import ResponseCodeException, homepage, search
from miku.api.exceptions import NetworkException, is_risk_error
from miku.core.bili_locale import BILIBILI_LOCALE_URL_SEGMENTS, get_request_bili_locale
from miku.core.config import load_privacy_paragraphs_async
from miku.core.csrf import csrf_protect
from miku.core.rate_limit import RATE_LIMITS, rate_limit
from miku.core.singleflight import SingleflightGroup
from miku.media.b23_resolver import (
    _is_valid_domain,
    clean_bilibili_url,
    extract_b23_or_bili_url,
    is_shortlink_domain,
    resolve_b23_target,
    strip_bilibili_tracking_params,
)
from miku.state import (
    app,
    appconf,
    cache_get,
    cache_get_stale,
    cache_mget,
    cache_minutes,
    cache_set,
    render_template_with_theme,
)
from miku.views.cache_helpers import cached_singleflight_load, html_cache_response

_home_sf = SingleflightGroup()
_search_sf = SingleflightGroup()


_SEARCH_DURATION_MINUTES = {
    1: 10,
    2: 30,
    3: 60,
    4: 61,
}
_SEARCH_PUBTIME_DAYS = {
    "1d": 1,
    "7d": 7,
    "30d": 30,
    "1y": 365,
}
_SEARCH_ARTICLE_CATEGORIES = {cat.value: cat for cat in search.CategoryTypeArticle}


def _search_cache_key(
    search_type: search.SearchObjectType,
    q: str,
    page: int,
    order_type,
    bili_locale: str,
    *,
    duration: int = 0,
    pubtime: str = "",
    tids: int = 0,
    category_id: int = 0,
) -> str:
    parts: list[object] = [
        search_type.value,
        q.strip(),
        page,
        order_type.value if order_type is not None else "",
        bili_locale or "",
    ]
    if duration or pubtime or tids or category_id:
        parts.extend([duration, pubtime, tids, category_id])
    canonical = json.dumps(
        parts,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"search:data:{digest}"


def _is_healthy_search_payload(payload, search_type=None) -> bool:
    if not isinstance(payload, dict) or "v_voucher" in payload:
        return False
    page = payload.get("page")
    if not isinstance(page, int) or isinstance(page, bool):
        return False
    num_pages = payload.get("numPages")
    if not isinstance(num_pages, int) or isinstance(num_pages, bool):
        return False
    result = payload.get("result")
    if search_type == search.SearchObjectType.LIVE:
        return isinstance(result, dict) and isinstance(result.get("live_room"), list)
    return isinstance(result, list)


def _is_valid_home_cached_payload(payload) -> bool:
    return isinstance(payload, (dict, list))


def _is_healthy_home_payload(payload) -> bool:
    if not isinstance(payload, (dict, list)):
        return False
    raw_probe = payload.get("item") if isinstance(payload, dict) else payload
    return isinstance(raw_probe, list) and bool(raw_probe)


@app.route("/licenses")
async def static_licenses_view():
    return await render_template_with_theme("licenses.html")


@app.route("/privacy")
async def static_privacy_view():
    paragraphs = await load_privacy_paragraphs_async(appconf)
    if not paragraphs:
        abort(404)
    return await render_template_with_theme("privacy.html", paragraphs=paragraphs)


_LOCALE_ANY_RULE = ",".join(repr(seg) for seg in BILIBILI_LOCALE_URL_SEGMENTS)


def _has_control_chars(value: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in value)


@app.route(f"/<any({_LOCALE_ANY_RULE}):locale>")
@app.route(f"/<any({_LOCALE_ANY_RULE}):locale>/")
@app.route(f"/<any({_LOCALE_ANY_RULE}):locale>/<path:rest>")
async def bili_locale_redirect(locale, rest=""):
    if _has_control_chars(rest) or (rest and rest[0].isspace()):
        return redirect("/")
    cleaned = rest.lstrip("/\\")
    if cleaned and cleaned[0].isspace():
        return redirect("/")
    target = f"/{cleaned}" if cleaned else "/"
    if cleaned and request.query_string:
        qs = request.query_string.decode("utf-8", errors="ignore")
        if _has_control_chars(qs):
            return redirect("/")
        qs = strip_bilibili_tracking_params(qs, path=target)
        if qs:
            target = f"{target}?{qs}"
    parsed = urlparse(target)
    if (
        parsed.scheme
        or parsed.netloc
        or not target.startswith("/")
        or target.startswith("//")
        or "\\" in target.split("?", 1)[0]
    ):
        return redirect("/")
    return redirect(target)


@app.route("/")
@rate_limit(**RATE_LIMITS["normal"])
async def home_view():
    bili_locale = get_request_bili_locale(request.cookies)
    cache_key = f"home:data:{bili_locale}" if bili_locale else "home:data"
    cache_ttl = cache_minutes("home_minutes") * 60
    api_res, cache_hit = await cached_singleflight_load(
        _home_sf,
        cache_key,
        cache_ttl,
        lambda: homepage.get_videos(bili_locale=bili_locale) if bili_locale else homepage.get_videos(),
        is_valid_cached=_is_valid_home_cached_payload,
        is_valid_fresh=_is_healthy_home_payload,
        cache_get_fn=cache_get,
        cache_get_stale_fn=cache_get_stale,
        cache_set_fn=cache_set,
    )
    processed_videos = []
    raw_list = []
    if isinstance(api_res, dict) and isinstance(api_res.get("item"), list):
        raw_list = api_res["item"]
    elif isinstance(api_res, list):
        raw_list = api_res
    for v in raw_list:
        card = transformers.transform_video_card(v)
        if card:
            processed_videos.append(card)
    html = await render_template_with_theme("home.html", videos=processed_videos)
    return html_cache_response(html, cache_ttl, cache_hit)


async def render_b23_error_response(res: dict):
    if res.get("status") == "ok" or res.get("error_code") in ("not_found", "invalid_input"):
        abort(404)
    err_desc = res.get("error") or "Failed to resolve the short link."
    error_code = res.get("error_code")
    upstream_status = res.get("upstream_status")
    if error_code == "upstream_error" and upstream_status == 429:
        status_code = 429
    elif error_code == "upstream_error" and upstream_status in (403, 412):
        status_code = 503
    else:
        status_code = 500
    return await render_template_with_theme(
        "error.html",
        status="Resolution error",
        desc=err_desc,
        suggest="Please check your request and try again.",
    ), status_code


@app.route("/search")
@rate_limit(**RATE_LIMITS["search"])
async def search_view():
    q = request.args.get("q")
    try:
        i = max(int(request.args.get("i") or 1), 1)
    except TypeError, ValueError:
        i = 1
    if not q:
        return await render_template_with_theme(
            "error.html",
            status="Search failed",
            desc="No search keyword provided.",
            suggest="Please enter a search keyword and try again.",
        ), 400

    extracted_url = extract_b23_or_bili_url(q)
    extracted_host = (urlparse(extracted_url).hostname or "").lower() if extracted_url else ""
    if is_shortlink_domain(extracted_host):
        res = await resolve_b23_target(q)
        if res.get("status") == "ok" and res.get("local_path"):
            return redirect(res["local_path"])
        return await render_b23_error_response(res)
    if _is_valid_domain(extracted_host, "bilibili.com"):
        cleaned = clean_bilibili_url(extracted_url)
        if cleaned.get("type") != "unknown" and cleaned.get("local_path"):
            return redirect(cleaned["local_path"])
        if cleaned.get("clean_url"):
            q = q.replace(extracted_url, cleaned["clean_url"], 1)

    if not extracted_url and not re.search(r"https?://", q, re.I):
        q_stripped = q.strip()
        m = re.fullmatch(r"(?:(bv)([a-zA-Z0-9]{10})|(av)(\d+))", q_stripped, re.I)
        if m:
            vid = f"BV{m.group(2)}" if m.group(1) else f"av{m.group(4)}"
            return redirect(url_for("video_view", vid=vid))

        m = re.fullmatch(r"cv(\d+)", q_stripped, re.I)
        if m:
            return redirect(url_for("read_view", cid=f"cv{m.group(1)}"))

        m = re.fullmatch(r"opus(\d+)", q_stripped, re.I)
        if m:
            return redirect(url_for("opus_view", cid=m.group(1)))

    order_maps = {
        search.SearchObjectType.VIDEO: {
            "rank": search.OrderVideo.TOTALRANK,
            "click": search.OrderVideo.CLICK,
            "pubdate": search.OrderVideo.PUBDATE,
            "dm": search.OrderVideo.DM,
            "stow": search.OrderVideo.STOW,
            "scores": search.OrderVideo.SCORES,
        },
        search.SearchObjectType.LIVE: {
            "online": search.OrderLiveRoom.ONLINE,
            "live_time": search.OrderLiveRoom.NEWLIVE,
        },
        search.SearchObjectType.ARTICLE: {
            "rank": search.OrderArticle.TOTALRANK,
            "click": search.OrderArticle.CLICK,
            "pubdate": search.OrderArticle.PUBDATE,
            "attention": search.OrderArticle.ATTENTION,
            "scores": search.OrderArticle.SCORES,
        },
        search.SearchObjectType.USER: {
            "fans": search.OrderUser.FANS,
            "level": search.OrderUser.LEVEL,
        },
        search.SearchObjectType.BANGUMI: {},
        search.SearchObjectType.FT: {},
    }
    raw_t = (request.args.get("t") or "").strip().lower()
    if raw_t == "article":
        search_type, tmpl, search_type_key = search.SearchObjectType.ARTICLE, "search_article.html", "article"
    elif raw_t == "user":
        search_type, tmpl, search_type_key = search.SearchObjectType.USER, "search_user.html", "user"
    elif raw_t == "live":
        search_type, tmpl, search_type_key = search.SearchObjectType.LIVE, "search.html", "live"
    elif raw_t == "bangumi":
        search_type, tmpl, search_type_key = search.SearchObjectType.BANGUMI, "search.html", "bangumi"
    elif raw_t == "ft":
        search_type, tmpl, search_type_key = search.SearchObjectType.FT, "search.html", "ft"
    else:
        search_type, tmpl, search_type_key = search.SearchObjectType.VIDEO, "search.html", "video"

    duration = 0
    pubtime = ""
    tids = 0
    category_id = 0
    if search_type == search.SearchObjectType.VIDEO:
        try:
            raw_dur = int(request.args.get("duration") or 0)
        except TypeError, ValueError:
            raw_dur = 0
        if raw_dur in _SEARCH_DURATION_MINUTES:
            duration = raw_dur
        raw_pubtime = (request.args.get("pubtime") or "").strip().lower()
        if raw_pubtime in _SEARCH_PUBTIME_DAYS:
            pubtime = raw_pubtime
        try:
            raw_tids = int(request.args.get("tids") or 0)
        except TypeError, ValueError:
            raw_tids = 0
        if raw_tids > 0:
            tids = raw_tids
    elif search_type == search.SearchObjectType.ARTICLE:
        try:
            raw_cat = int(request.args.get("category_id") or 0)
        except TypeError, ValueError:
            raw_cat = 0
        if raw_cat in _SEARCH_ARTICLE_CATEGORIES and raw_cat != 0:
            category_id = raw_cat

    active_filter_count = sum(1 for val in (duration, pubtime, tids, category_id) if val)

    sort_param = request.args.get("sort")
    type_order_map = order_maps[search_type]
    active_sort = sort_param if sort_param in type_order_map else None
    default_order = search.OrderLiveRoom.ONLINE if search_type == search.SearchObjectType.LIVE else None
    order_type = type_order_map.get(active_sort, default_order)
    bili_locale = get_request_bili_locale(request.cookies)
    cache_key = _search_cache_key(
        search_type,
        q,
        i,
        order_type,
        bili_locale,
        duration=duration,
        pubtime=pubtime,
        tids=tids,
        category_id=category_id,
    )
    cache_ttl = cache_minutes("search_minutes") * 60
    search_kwargs: dict[str, object] = {
        "page": i,
        "search_type": search_type,
        "order_type": order_type,
    }
    if duration:
        search_kwargs["time_range"] = _SEARCH_DURATION_MINUTES[duration]
    if tids:
        search_kwargs["video_zone_type"] = tids
    if pubtime:
        today = datetime.datetime.now(tz=datetime.UTC).date()
        start_date = today - datetime.timedelta(days=_SEARCH_PUBTIME_DAYS[pubtime])
        end_date = today + datetime.timedelta(days=1)
        search_kwargs["time_start"] = start_date.strftime("%Y-%m-%d")
        search_kwargs["time_end"] = end_date.strftime("%Y-%m-%d")
    if category_id:
        search_kwargs["category_id"] = _SEARCH_ARTICLE_CATEGORIES[category_id]
    if bili_locale:
        search_kwargs["bili_locale"] = bili_locale

    def _on_search_error(exc: Exception):
        if isinstance(exc, (NetworkException, ResponseCodeException)) and (
            is_risk_error(exc) or getattr(exc, "code", None) == 412
        ):
            return None
        raise exc

    sinfo, cache_hit = await cached_singleflight_load(
        _search_sf,
        cache_key,
        cache_ttl,
        lambda: search.search_by_type(q, **search_kwargs),
        is_valid_cached=lambda payload: _is_healthy_search_payload(payload, search_type),
        fallback_on_unhealthy=True,
        on_error=_on_search_error,
        cache_get_fn=cache_get,
        cache_get_stale_fn=cache_get_stale,
        cache_set_fn=cache_set,
    )
    if not _is_healthy_search_payload(sinfo, search_type):
        _try_page = sinfo.get("page") if isinstance(sinfo, dict) else None
        sinfo = {
            "result": {"live_room": []} if search_type == search.SearchObjectType.LIVE else [],
            "page": _try_page if isinstance(_try_page, int) and not isinstance(_try_page, bool) else 0,
            "numPages": 0,
            "numResults": 0,
        }
    results = []
    if search_type == search.SearchObjectType.VIDEO:
        raw_result = sinfo.get("result")
        for item in raw_result if isinstance(raw_result, list) else []:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "")
            if item_type in ("ketang", "pugv") or item_type.startswith("video_ad") or not item.get("bvid"):
                continue
            card = transformers.transform_video_card(item)
            if card:
                results.append(card)
    elif search_type == search.SearchObjectType.LIVE:
        raw_result = sinfo.get("result")
        live_rooms = raw_result.get("live_room") if isinstance(raw_result, dict) else None
        for item in live_rooms if isinstance(live_rooms, list) else []:
            if not isinstance(item, dict):
                continue
            card = transformers.transform_live_card(item)
            if card:
                results.append(card)
    elif search_type == search.SearchObjectType.ARTICLE:
        raw_result = sinfo.get("result")
        for item in raw_result if isinstance(raw_result, list) else []:
            if not isinstance(item, dict):
                continue
            card = transformers.transform_article_card(item)
            if card:
                results.append(card)
        art_ttl = cache_minutes("article_minutes") * 60
        if art_ttl > 0 and results:
            cards_with_id = [card for card in results if card.get("id")]
            if cards_with_id:
                cached_maps = await cache_mget(
                    [f"cv:opus:{card['id']}" for card in cards_with_id],
                    art_ttl,
                )
                for card, cached_map in zip(cards_with_id, cached_maps, strict=True):
                    mapped = cached_map.get("opus_id") if isinstance(cached_map, dict) else None
                    if isinstance(mapped, str) and mapped.isdigit():
                        card["opus_id"] = mapped
    elif search_type == search.SearchObjectType.USER:
        raw_result = sinfo.get("result")
        for item in raw_result if isinstance(raw_result, list) else []:
            if not isinstance(item, dict):
                continue
            card = transformers.transform_user_card(item)
            if card:
                results.append(card)
    elif search_type in (search.SearchObjectType.BANGUMI, search.SearchObjectType.FT):
        raw_result = sinfo.get("result")
        for item in raw_result if isinstance(raw_result, list) else []:
            if not isinstance(item, dict):
                continue
            card = transformers.transform_bangumi_card(item)
            if card:
                results.append(card)
    else:
        raw_result = sinfo.get("result")
        results = raw_result if isinstance(raw_result, list) else []
    html = await render_template_with_theme(
        tmpl,
        q=q,
        sinfo=sinfo,
        rs=results,
        sort=active_sort,
        search_type_key=search_type_key,
        duration=duration,
        pubtime=pubtime,
        tids=tids,
        category_id=category_id,
        active_filter_count=active_filter_count,
    )
    return html_cache_response(html, cache_ttl, cache_hit)


@app.route("/convert", methods=["GET", "POST"])
@rate_limit(**RATE_LIMITS["normal"])
@csrf_protect()
async def convert_view():
    url = request.args.get("url") or request.args.get("q") or ""
    result = None
    error = None

    if request.method == "POST":
        form = await request.form
        url = form.get("url", "").strip()
        if not url:
            error = "Please provide a Bilibili or b23.tv link"
        else:
            result = await resolve_b23_target(url)
            if result.get("status") == "error":
                error = result.get("error", "Failed to resolve URL")

    return await render_template_with_theme(
        "convert.html",
        url=url,
        result=result,
        error=error,
    )


@app.route("/api/convert", methods=["POST"])
@rate_limit(**RATE_LIMITS["normal"])
@csrf_protect()
async def api_convert():
    try:
        data = await request.get_json()
    except Exception:
        data = None

    if not isinstance(data, dict) or not str(data.get("url", "")).strip():
        return (
            jsonify(
                {
                    "status": "error",
                    "original": "",
                    "target_url": "",
                    "clean_url": "",
                    "local_path": "",
                    "type": "",
                    "id": "",
                    "error": "Missing or invalid 'url' parameter",
                }
            ),
            400,
        )

    url = str(data.get("url", "")).strip()
    result = await resolve_b23_target(url)
    if result.get("status") == "error":
        return jsonify(result), 400

    return jsonify(result), 200


__all__ = [
    "home_view",
    "search_view",
    "convert_view",
    "api_convert",
    "static_licenses_view",
    "static_privacy_view",
    "resolve_b23_target",
    "render_b23_error_response",
]
