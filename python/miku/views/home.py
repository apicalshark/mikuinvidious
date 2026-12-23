# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import hashlib
import json
import re
from urllib.parse import urlparse

from quart import Response, abort, jsonify, redirect, request, url_for

import miku.media.transformers as transformers
from miku.api import ResponseCodeException, homepage, search
from miku.api.exceptions import NetworkException, is_risk_error
from miku.core.bili_locale import BILIBILI_LOCALE_URL_SEGMENTS, get_request_bili_locale
from miku.core.config import load_privacy_paragraphs
from miku.core.csrf import csrf_protect
from miku.core.rate_limit import RATE_LIMITS, rate_limit
from miku.core.singleflight import SingleflightGroup
from miku.media.b23_resolver import (
    _is_valid_domain,
    clean_bilibili_url,
    extract_b23_or_bili_url,
    resolve_b23_target,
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

_home_sf = SingleflightGroup()
_search_sf = SingleflightGroup()


def _search_cache_key(
    search_type: search.SearchObjectType,
    q: str,
    page: int,
    order_type,
    bili_locale: str,
) -> str:
    canonical = json.dumps(
        [
            search_type.value,
            q.strip(),
            page,
            order_type.value if order_type is not None else "",
            bili_locale or "",
        ],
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
    result = payload.get("result")
    if search_type == search.SearchObjectType.LIVE:
        return isinstance(result, dict) and isinstance(result.get("live_room"), list)
    return isinstance(result, list)


@app.route("/licenses")
async def static_licenses_view():
    return await render_template_with_theme("licenses.html")


@app.route("/privacy")
async def static_privacy_view():
    paragraphs = load_privacy_paragraphs(appconf)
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
    cache_hit = False
    api_res = None
    if cache_ttl > 0:
        data = await cache_get(cache_key, cache_ttl)
        if isinstance(data, dict) and isinstance(data.get("payload"), (dict, list)):
            api_res = data["payload"]
            cache_hit = True
    if not cache_hit:

        async def _load_home():
            if cache_ttl > 0:
                cached = await cache_get(cache_key, cache_ttl)
                if isinstance(cached, dict) and isinstance(cached.get("payload"), (dict, list)):
                    return cached["payload"], True
            try:
                res = await (homepage.get_videos(bili_locale=bili_locale) if bili_locale else homepage.get_videos())
            except Exception:
                if cache_ttl > 0:
                    stale_data, is_stale = await cache_get_stale(cache_key, cache_ttl)
                    if (
                        is_stale
                        and isinstance(stale_data, dict)
                        and isinstance(stale_data.get("payload"), (dict, list))
                    ):
                        return stale_data["payload"], "STALE"
                raise
            if cache_ttl > 0 and isinstance(res, (dict, list)):
                raw_probe = res.get("item") if isinstance(res, dict) else res
                if isinstance(raw_probe, list) and raw_probe:
                    await cache_set(cache_key, {"payload": res}, cache_ttl)
            return res, False

        api_res, cache_hit = await _home_sf.do(cache_key, _load_home)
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
    if cache_ttl > 0:
        return Response(
            html,
            status=200,
            content_type="text/html",
            headers={"X-Cache": "STALE" if cache_hit == "STALE" else ("HIT" if cache_hit else "MISS")},
        )
    return html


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
    if _is_valid_domain(extracted_host, "b23.tv"):
        res = await resolve_b23_target(q)
        if res.get("status") == "ok" and res.get("local_path"):
            return redirect(res["local_path"])
        return await render_b23_error_response(res)
    if _is_valid_domain(extracted_host, "bilibili.com"):
        cleaned = clean_bilibili_url(extracted_url)
        if cleaned.get("type") != "unknown" and cleaned.get("local_path"):
            return redirect(cleaned["local_path"])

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
    }
    if request.args.get("t") == "article":
        search_type, tmpl = search.SearchObjectType.ARTICLE, "search_article.html"
    elif request.args.get("t") == "user":
        search_type, tmpl = search.SearchObjectType.USER, "search_user.html"
    elif request.args.get("t") == "live":
        search_type, tmpl = search.SearchObjectType.LIVE, "search.html"
    else:
        search_type, tmpl = search.SearchObjectType.VIDEO, "search.html"

    sort_param = request.args.get("sort")
    type_order_map = order_maps[search_type]
    active_sort = sort_param if sort_param in type_order_map else None
    default_order = search.OrderLiveRoom.ONLINE if search_type == search.SearchObjectType.LIVE else None
    order_type = type_order_map.get(active_sort, default_order)
    bili_locale = get_request_bili_locale(request.cookies)
    cache_key = _search_cache_key(search_type, q, i, order_type, bili_locale)
    cache_ttl = cache_minutes("search_minutes") * 60
    cache_hit: bool | str = False
    sinfo = None
    if cache_ttl > 0:
        data = await cache_get(cache_key, cache_ttl)
        if isinstance(data, dict) and _is_healthy_search_payload(data.get("payload"), search_type):
            sinfo = data["payload"]
            cache_hit = True
    if not cache_hit:

        async def _try_stale():
            if cache_ttl > 0:
                stale_data, is_stale = await cache_get_stale(cache_key, cache_ttl)
                if isinstance(stale_data, dict) and _is_healthy_search_payload(stale_data.get("payload"), search_type):
                    return stale_data["payload"], ("STALE" if is_stale else True)
            return None

        async def _load_search():
            if cache_ttl > 0:
                cached = await cache_get(cache_key, cache_ttl)
                if isinstance(cached, dict) and _is_healthy_search_payload(cached.get("payload"), search_type):
                    return cached["payload"], True
            search_kwargs = {
                "page": i,
                "search_type": search_type,
                "order_type": order_type,
            }
            if bili_locale:
                search_kwargs["bili_locale"] = bili_locale
            try:
                res = await search.search_by_type(q, **search_kwargs)
            except (NetworkException, ResponseCodeException) as exc:
                stale_fallback = await _try_stale()
                if stale_fallback is not None:
                    return stale_fallback
                if not is_risk_error(exc) and getattr(exc, "code", None) != 412:
                    raise
                return None, False
            except Exception:
                stale_fallback = await _try_stale()
                if stale_fallback is not None:
                    return stale_fallback
                raise
            if _is_healthy_search_payload(res, search_type):
                if cache_ttl > 0:
                    await cache_set(cache_key, {"payload": res}, cache_ttl)
                return res, False
            stale_fallback = await _try_stale()
            if stale_fallback is not None:
                return stale_fallback
            return res, False

        sinfo, cache_hit = await _search_sf.do(cache_key, _load_search)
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
    else:
        raw_result = sinfo.get("result")
        results = raw_result if isinstance(raw_result, list) else []
    html = await render_template_with_theme(tmpl, q=q, sinfo=sinfo, rs=results, sort=active_sort)
    if cache_ttl > 0:
        return Response(
            html,
            status=200,
            content_type="text/html",
            headers={"X-Cache": "STALE" if cache_hit == "STALE" else ("HIT" if cache_hit else "MISS")},
        )
    return html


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
        include_csrf=True,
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
