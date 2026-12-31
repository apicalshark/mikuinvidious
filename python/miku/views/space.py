# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import base64
import datetime
import re
import urllib.parse
import uuid

import pydantic_core
from quart import Response, redirect, request, url_for

from miku.api import article, comment, opus, user
from miku.api.client import (
    _build_cookie_header,
    _get_anonymous_cookies,
    get_wbi_mixin_key,
    refresh_wbi_on_risk,
)
from miku.api.exceptions import is_risk_error
from miku.api.wbi import enc_wbi
from miku.core.bili_locale import get_request_bili_locale, normalize_bili_locale
from miku.core.coercion import clamp_int
from miku.core.fingerprints import CHROME_UA, get_article_scrape_headers
from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.singleflight import BoundedNegativeCache, SingleflightGroup
from miku.core.url_signing import get_signing_key_fingerprint, resign_pic_url, resign_pic_urls_in_html
from miku.media.extra import (
    article_to_any,
    article_to_html,
    get_article_info,
    get_pandoc_format_meta,
    merge_article_viewinfo,
    merge_opus_modules_info,
    opus_detail_to_arinfo,
    opus_modules_to_html,
)
from miku.media.transformers import format_optional_duration
from miku.services.comments import empty_comments_payload, get_comments_cached
from miku.services.user_profile import get_user_profile_cached
from miku.state import (
    Network,
    app,
    appconf,
    appcred,
    cache_get,
    cache_get_stale,
    cache_mget,
    cache_minutes,
    cache_mset,
    cache_set,
    render_template_with_theme,
)
from miku.views.cache_helpers import html_cache_response

_DEFAULT_CACHE_GET = cache_get
_DEFAULT_CACHE_MGET = cache_mget
_DEFAULT_ARTICLE_TO_ANY = article_to_any


_SPACE_ORDER_MAP = {
    "pubdate": user.VideoOrder.PUBDATE,
    "click": user.VideoOrder.CLICK,
    "stow": user.VideoOrder.STOW,
}
_AUTHOR_SORT_MAP = {
    "publish_time": user.ArticleOrder.PUBDATE,
    "view": user.ArticleOrder.VIEW,
    "favorite": user.ArticleOrder.FAVORITE,
}


def _space_data_key(mid, pn=1, bili_locale=None, order="pubdate", tid=0):
    base = f"space:data:{mid}" if pn == 1 else f"space:data:{mid}:{pn}"
    if bili_locale:
        base = f"{base}:{bili_locale}"
    if order != "pubdate" or tid:
        base = f"{base}:o={order}:t={tid}"
    return base


def _is_good_space_data(uinfo, uvids, *, allow_empty_with_tlist: bool = False):
    """Only healthy payloads may be cached: valid profile + non-empty vlist
    (or valid empty filtered payload with non-empty tlist).

    Transient upstream failures surface as exceptions (handled by callers) or
    as valid-looking but empty vlists; caching those would stick the channel
    on "0 videos" until expiry, so they are served live and never stored.
    """
    if not isinstance(uinfo, dict) or not (uinfo.get("name") or uinfo.get("face")):
        return False
    if not isinstance(uvids, dict) or uvids.get("v_voucher"):
        return False
    lst = uvids.get("list")
    if not isinstance(lst, dict):
        return False
    vlist = lst.get("vlist", [])
    if isinstance(vlist, list) and any(isinstance(v, dict) for v in vlist):
        return True
    if allow_empty_with_tlist and isinstance(vlist, list) and not vlist:
        tlist = lst.get("tlist")
        return isinstance(tlist, dict) and bool(tlist)
    return False


def _max_space_ttl():
    """Redis expiry for the shared key: the longest interested route policy."""
    return max(max(cache_minutes("space_minutes"), cache_minutes("space_json_minutes")), 0) * 60


async def _read_space_data(mid, max_age_seconds, pn=1, bili_locale=None, order="pubdate", tid=0):
    data = await cache_get(_space_data_key(mid, pn, bili_locale, order=order, tid=tid), max_age_seconds)
    if not isinstance(data, dict):
        return None, None
    uinfo, uvids = data.get("uinfo"), data.get("uvids")
    if not _is_good_space_data(uinfo, uvids, allow_empty_with_tlist=bool(tid) or order != "pubdate"):
        return None, None
    return uinfo, uvids


async def _read_space_data_stale(mid, max_age_seconds, pn=1, bili_locale=None, order="pubdate", tid=0):
    data, is_stale = await cache_get_stale(_space_data_key(mid, pn, bili_locale, order=order, tid=tid), max_age_seconds)
    if not isinstance(data, dict):
        return None, None, False
    uinfo, uvids = data.get("uinfo"), data.get("uvids")
    if not _is_good_space_data(uinfo, uvids, allow_empty_with_tlist=bool(tid) or order != "pubdate"):
        return None, None, False
    return uinfo, uvids, is_stale


async def _write_space_data(mid, uinfo, uvids, pn=1, ttl=None, bili_locale=None, order="pubdate", tid=0):
    if not _is_good_space_data(uinfo, uvids, allow_empty_with_tlist=bool(tid) or order != "pubdate"):
        return
    if ttl is None:
        ttl = _max_space_ttl()
    await cache_set(
        _space_data_key(mid, pn, bili_locale, order=order, tid=tid),
        {"uinfo": uinfo, "uvids": uvids},
        ttl,
    )


_space_sf = SingleflightGroup()
_space_profile_sf = SingleflightGroup()
_author_sf = SingleflightGroup()
_author_opus_sf = SingleflightGroup()
_article_sf = SingleflightGroup()
_article_neg_cache = BoundedNegativeCache(ttl_seconds=60.0)
_article_export_sf: SingleflightGroup[str | bytes] = SingleflightGroup()
_background_tasks: set[asyncio.Task] = set()
_AUTHOR_OPUS_BG_TIMEOUT = 20.0


def _spawn_background_task(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def _fetch_space_upstream(
    mid,
    *,
    pn: int,
    ps: int,
    cache_ttl: int,
    keyword: str = "",
    bili_locale=None,
    order: str = "pubdate",
    tid: int = 0,
):
    u = user.User(mid, credential=appcred)
    videos_kwargs: dict[str, object] = {"pn": pn, "ps": ps}
    if keyword or pn != 1:
        videos_kwargs["keyword"] = keyword
    if order != "pubdate":
        videos_kwargs["order"] = _SPACE_ORDER_MAP[order]
    if tid:
        videos_kwargs["tid"] = tid
    if bili_locale:
        videos_kwargs["bili_locale"] = bili_locale
    profile_res, uvids_res = await asyncio.gather(
        get_user_profile_cached(mid, credential=appcred, cache_ttl=cache_ttl, allow_negative_cache=False),
        u.get_videos(**videos_kwargs),
        return_exceptions=True,
    )
    if isinstance(profile_res, BaseException):
        uinfo_res: object = profile_res
        profile_degraded = is_risk_error(profile_res)
    else:
        uinfo_res = profile_res.data if profile_res.data is not None else profile_res.error
        profile_degraded = bool(profile_res.degraded or profile_res.risk_controlled)
    local_degraded = bool(getattr(u, "_degraded", False)) or profile_degraded
    local_load_failed = bool(getattr(u, "_videos_load_failed", False))
    is_filtered = bool(tid) or order != "pubdate"
    if (
        cache_ttl > 0
        and isinstance(uinfo_res, dict)
        and isinstance(uvids_res, dict)
        and not (is_filtered and (local_degraded or local_load_failed))
        and _is_good_space_data(uinfo_res, uvids_res, allow_empty_with_tlist=is_filtered)
    ):
        await _write_space_data(mid, uinfo_res, uvids_res, pn, cache_ttl, bili_locale=bili_locale, order=order, tid=tid)
    return uinfo_res, uvids_res, local_degraded, local_load_failed


async def _load_space_page1_shared(mid, bili_locale=None):
    return await _fetch_space_upstream(mid, pn=1, ps=30, cache_ttl=_max_space_ttl(), bili_locale=bili_locale)


async def _recover_space_profile(mid):
    res = await get_user_profile_cached(
        mid,
        credential=appcred,
        cache_ttl=_max_space_ttl(),
        allow_negative_cache=False,
    )
    return res.data


async def _ensure_valid_creator_profile(mid, uinfo):
    if isinstance(uinfo, dict) and uinfo:
        return uinfo
    recovered = await _space_profile_sf.do(str(mid), lambda: _recover_space_profile(mid))
    return recovered if isinstance(recovered, dict) and recovered else None


async def _resolve_space_html_result(
    mid,
    pn: int,
    uinfo_res,
    uvids_res,
    degraded: bool,
    load_failed: bool,
    *,
    use_cache: bool,
    cache_ttl: int,
    bili_locale=None,
    order: str = "pubdate",
    tid: int = 0,
):
    uinfo = uinfo_res if isinstance(uinfo_res, dict) else None
    uvids = uvids_res if isinstance(uvids_res, dict) else {}
    exc = (
        uinfo_res
        if isinstance(uinfo_res, BaseException)
        else (uvids_res if isinstance(uvids_res, BaseException) else None)
    )
    if exc is not None:
        if is_risk_error(exc):
            degraded = True
        else:
            load_failed = True
        uvids = {}
    uinfo = await _ensure_valid_creator_profile(mid, uinfo)
    stale = False
    if (not isinstance(uinfo, dict) or not uinfo) and use_cache:
        suinfo, suvids, is_stale = await _read_space_data_stale(
            mid, cache_ttl, pn, bili_locale=bili_locale, order=order, tid=tid
        )
        if is_stale and isinstance(suinfo, dict) and suinfo:
            uinfo = suinfo
            uvids = suvids if isinstance(suvids, dict) else {}
            stale = True
            degraded = True
    return uinfo, uvids, degraded, load_failed, stale


def _is_valid_mid(mid: str) -> bool:
    return bool(mid and len(mid) <= 20 and mid.isascii() and mid.isdigit() and int(mid) > 0)


@app.route("/space/<mid>")
@app.route("/space/<mid>/")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("space"))
async def space_view(mid):
    if not _is_valid_mid(mid):
        return await render_template_with_theme(
            "error.html",
            status="User not found",
            desc="Invalid user ID.",
            suggest="Please check the space URL and try again.",
        ), 404
    try:
        pn = int(request.args.get("i") or 1)
    except TypeError, ValueError:
        pn = 1
    pn = max(pn, 1)
    search_query = (request.args.get("q") or "").strip()[:100]
    raw_order = (request.args.get("order") or "").strip().lower()
    order = raw_order if raw_order in _SPACE_ORDER_MAP else "pubdate"
    try:
        raw_tid = int(request.args.get("tid") or 0)
    except TypeError, ValueError:
        raw_tid = 0
    tid = raw_tid if raw_tid > 0 else 0
    is_default_filter = order == "pubdate" and tid == 0
    bili_locale = get_request_bili_locale(request.cookies)
    cache_ttl = cache_minutes("space_minutes") * 60
    use_cache = cache_ttl > 0 and not search_query
    cache_hit = False
    degraded = False
    load_failed = False
    stale = False
    uinfo = None
    uvids = {}
    if use_cache:
        uinfo, uvids = await _read_space_data(mid, cache_ttl, pn, bili_locale=bili_locale, order=order, tid=tid)
        cache_hit = uinfo is not None
    if not cache_hit:
        if pn == 1 and not search_query and is_default_filter:
            sf_key = f"{mid}:1:{bili_locale}" if bili_locale else f"{mid}:1"
            uinfo_res, uvids_res, degraded, load_failed = await _space_sf.do(
                sf_key, lambda: _load_space_page1_shared(mid, bili_locale=bili_locale)
            )
        else:
            sf_parts: list[object] = [mid, pn, search_query, bili_locale]
            if not is_default_filter:
                sf_parts.extend([order, tid])
            sf_key = pydantic_core.to_json(sf_parts).decode()
            uinfo_res, uvids_res, degraded, load_failed = await _space_sf.do(
                sf_key,
                lambda: _fetch_space_upstream(
                    mid,
                    pn=pn,
                    ps=28,
                    cache_ttl=cache_ttl if use_cache else 0,
                    keyword=search_query,
                    bili_locale=bili_locale,
                    order=order,
                    tid=tid,
                ),
            )
        uinfo, uvids, degraded, load_failed, stale = await _resolve_space_html_result(
            mid,
            pn,
            uinfo_res,
            uvids_res,
            degraded,
            load_failed,
            use_cache=use_cache,
            cache_ttl=cache_ttl,
            bili_locale=bili_locale,
            order=order,
            tid=tid,
        )
    if not isinstance(uinfo, dict) or not uinfo:
        return await render_template_with_theme(
            "error.html",
            status="Space load failed",
            desc="Failed to fetch this user's profile. Please try again later.",
            suggest="Please check your network connection or proxy settings.",
        ), 500
    if not isinstance(uvids, dict):
        uvids = {}
    else:
        uvids = dict(uvids)
    raw_list = uvids.get("list")
    list_obj = dict(raw_list) if isinstance(raw_list, dict) else {}
    raw_vlist = list_obj.get("vlist")
    dict_vlist = [v for v in raw_vlist if isinstance(v, dict)] if isinstance(raw_vlist, list) else []
    vlist = dict_vlist[:28] if pn == 1 else dict_vlist
    uname = uinfo.get("name", "")
    normalized_vlist = []
    for v in vlist:
        formatted_dur = format_optional_duration(v.get("duration") or v.get("length"))
        need_author = bool(uname and not v.get("author"))
        need_duration = v.get("duration", "") != formatted_dur
        if need_author or need_duration:
            updated = dict(v)
            if need_author:
                updated["author"] = uname
            if need_duration:
                updated["duration"] = formatted_dur
            normalized_vlist.append(updated)
        else:
            normalized_vlist.append(v)
    vlist = normalized_vlist
    list_obj["vlist"] = vlist
    uvids["list"] = list_obj

    raw_page = uvids.get("page")
    page = dict(raw_page) if isinstance(raw_page, dict) else {"count": 0, "pn": pn, "ps": 28}
    try:
        page["pn"] = int(page.get("pn", pn))
    except TypeError, ValueError:
        page["pn"] = pn
    try:
        page["ps"] = int(page.get("ps", 28))
    except TypeError, ValueError:
        page["ps"] = 28
    try:
        page["count"] = int(page.get("count", 0))
    except TypeError, ValueError:
        page["count"] = 0
    if pn == 1 and page["ps"] > 28:
        page["ps"] = 28
    uvids["page"] = page
    # Warn only when content is actually missing: a throttle blip that the
    # fallback covered (full list) needs no banner; an empty list after risk
    # control is "throttled", not "this channel has no videos".
    degraded = degraded and not vlist
    load_failed = load_failed and not vlist and not degraded
    if stale:
        # Stale-served data may be outdated: keep the banner on even when
        # the cached list is non-empty so the age is visible to the user.
        degraded = True
    raw_tlist = list_obj.get("tlist")
    categories = []
    if isinstance(raw_tlist, dict):
        for entry in raw_tlist.values():
            if not isinstance(entry, dict):
                continue
            try:
                entry_tid = int(entry.get("tid") or 0)
            except TypeError, ValueError:
                continue
            entry_name = str(entry.get("name") or "").strip()
            try:
                entry_count = int(entry.get("count") or 0)
            except TypeError, ValueError:
                entry_count = 0
            if entry_tid > 0 and entry_name:
                categories.append({"tid": entry_tid, "name": entry_name, "count": entry_count})
        categories.sort(key=lambda item: (-item["count"], item["tid"]))
    html = await render_template_with_theme(
        "space.html",
        uinfo=uinfo,
        uvids=uvids,
        degraded=degraded,
        load_failed=load_failed,
        search_query=search_query,
        order=order,
        tid=tid,
        categories=categories,
    )
    return html_cache_response(
        html,
        cache_ttl if use_cache else 0,
        "STALE" if stale else cache_hit,
        degraded=degraded,
        always_response=True,
    )


@app.route("/space/<mid>/<path:tab>")
async def space_tab_redirect(mid, tab):
    if normalize_bili_locale(mid) is not None:
        stripped = tab.strip("/")
        parts = stripped.split("/", 1)
        mid = parts[0]
        tab = parts[1] if len(parts) > 1 else ""
    if not _is_valid_mid(mid):
        return Response("Not Found", status=404)
    normalized = tab.strip("/").lower()
    if normalized in ("article", "upload/article"):
        return redirect(url_for("author_view", mid=mid))
    keyword = (request.args.get("keyword") or request.args.get("q") or "").strip()[:100]
    if keyword:
        return redirect(url_for("space_view", mid=mid, q=keyword))
    return redirect(url_for("space_view", mid=mid))


def _iso_utc_from_ts(ts) -> str:
    try:
        numeric = float(ts) if ts not in (None, "") else 0.0
        return datetime.datetime.fromtimestamp(numeric, tz=datetime.UTC).isoformat()
    except TypeError, ValueError, OverflowError, OSError:
        return datetime.datetime.fromtimestamp(0.0, tz=datetime.UTC).isoformat()


async def _fetch_space_feed_data(mid: str):
    cache_ttl = cache_minutes("space_json_minutes") * 60
    cache_hit = False
    degraded = False
    stale = False
    uinfo = uvids = None
    if cache_ttl > 0:
        uinfo, uvids = await _read_space_data(mid, cache_ttl)
        cache_hit = uinfo is not None
    if not cache_hit:
        try:
            uinfo_res, uvids_res, degraded, _load_failed = await _space_sf.do(
                f"{mid}:1", lambda: _load_space_page1_shared(mid)
            )
            for res_val in (uinfo_res, uvids_res):
                if isinstance(res_val, BaseException):
                    raise res_val
            uinfo, uvids = uinfo_res, uvids_res
        except Exception:
            if cache_ttl > 0:
                suinfo, suvids, is_stale = await _read_space_data_stale(mid, cache_ttl)
                if is_stale and isinstance(suinfo, dict) and isinstance(suvids, dict):
                    return suinfo, suvids, cache_ttl, False, True, True
            raise
    return uinfo, uvids, cache_ttl, cache_hit, degraded, stale


@app.route("/space/<mid>/json")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("space_json"))
async def space_json_feed(mid):
    from miku.ui.errors import json_error_response

    if not _is_valid_mid(mid):
        return json_error_response("space_invalid_user", http_status=404, log_context="Space")
    try:
        uinfo, uvids, cache_ttl, cache_hit, degraded, stale = await _fetch_space_feed_data(mid)
    except Exception as e:
        return json_error_response(
            "space_feed_unavailable",
            http_status=502,
            detail=e,
            log_context=f"Space:{mid}",
        )
    if not isinstance(uinfo, dict) or not isinstance(uvids, dict):
        return json_error_response(
            "space_feed_unavailable",
            http_status=502,
            detail="Unexpected response format from Bilibili API",
            log_context=f"Space:{mid}",
        )

    site_url = appconf["site"]["site_url"].rstrip("/")
    feed_url = f"{site_url}/space/{mid}/json"
    home_url = f"{site_url}/space/{mid}"

    items = []
    list_obj = uvids.get("list")
    raw_vlist = list_obj.get("vlist") if isinstance(list_obj, dict) else None
    vlist = raw_vlist if isinstance(raw_vlist, list) else []
    for v in vlist:
        if not isinstance(v, dict):
            continue
        bvid = v.get("bvid", "")
        title = v.get("title", "")
        items.append(
            {
                "id": bvid,
                "url": f"{site_url}/video/{bvid}",
                "external_url": f"https://www.bilibili.com/video/{bvid}",
                "title": title,
                "content_text": title,
                "date_published": _iso_utc_from_ts(v.get("created", 0)),
                "_duration": format_optional_duration(v.get("duration") or v.get("length")),
                "_views": v.get("play", 0),
                "_created": v.get("created", 0),
            }
        )

    is_degraded_response = (degraded and not items) or stale
    feed = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": f"{uinfo.get('name', 'Unknown')}",
        "home_page_url": home_url,
        "feed_url": feed_url,
        "_mid": str(mid),
        "description": uinfo.get("sign", ""),
        "items": items,
    }
    if is_degraded_response:
        feed["_degraded"] = "risk-control"

    raw = pydantic_core.to_json(feed)
    feed_headers = {"X-Degraded": "risk-control"} if is_degraded_response else {}
    if cache_ttl > 0:
        feed_headers["X-Cache"] = "STALE" if stale else ("HIT" if cache_hit else "MISS")
    return Response(raw, status=200, content_type="application/feed+json", headers=feed_headers)


@app.route("/subscriptions")
@app.route("/subscriptions/")
@rate_limit(**RATE_LIMITS["normal"])
async def subscriptions_view():
    return await render_template_with_theme("history.html", active_tab="subscriptions")


def _unique_title_opus_map(items: list) -> dict[str, str]:
    title_to_opus: dict[str, str] = {}
    ambiguous_titles: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        oid = str(item.get("opus_id") or "").strip()
        title = str(item.get("content") or "").strip()
        if oid.isdigit() and title:
            if title in title_to_opus and title_to_opus[title] != oid:
                ambiguous_titles.add(title)
            else:
                title_to_opus.setdefault(title, oid)
    for title in ambiguous_titles:
        title_to_opus.pop(title, None)
    return title_to_opus


_AUTHOR_OPUS_MAX_PAGES = 5


def _author_opus_cache_key(mid) -> str:
    return f"author:opus:v1:{mid}"


def _compact_opus_items(raw_items) -> list[dict[str, str]]:
    if not isinstance(raw_items, list):
        return []
    compact: list[dict[str, str]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        oid = str(item.get("opus_id") or "").strip()
        content = str(item.get("content") or "").strip()
        if oid.isdigit() and content:
            compact.append({"opus_id": oid, "content": content})
    return compact


def _parse_opus_cursor_state(data) -> dict | None:
    if not isinstance(data, dict):
        return None
    items = data.get("items")
    pages_fetched = data.get("pages_fetched")
    if (
        not isinstance(items, list)
        or not isinstance(pages_fetched, int)
        or isinstance(pages_fetched, bool)
        or pages_fetched < 1
    ):
        return None
    return {
        "items": _compact_opus_items(items),
        "pages_fetched": pages_fetched,
        "offset": str(data.get("offset") or ""),
        "has_more": bool(data.get("has_more")),
    }


async def _load_author_opus_items(u, mid, target_pages: int, author_ttl: int) -> list[dict[str, str]]:
    """Load accumulated opus items up to target_pages using cached cursor state and per-author singleflight."""
    depth = min(max(int(target_pages), 0), _AUTHOR_OPUS_MAX_PAGES)
    if depth <= 0:
        return []
    opus_cache_key = _author_opus_cache_key(mid)
    state: dict | None = None
    if author_ttl > 0:
        state = _parse_opus_cursor_state(await cache_get(opus_cache_key, author_ttl))
        if state is not None and (state["pages_fetched"] >= depth or not state["has_more"] or not state["offset"]):
            return state["items"]

    first_iter = True
    while True:
        if state is not None and (state["pages_fetched"] >= depth or not state["has_more"] or not state["offset"]):
            return state["items"]
        prev_pages = state["pages_fetched"] if state is not None else 0
        seed_state = state
        check_cache = not first_iter

        async def _fetch_delta(seed=seed_state, recheck=check_cache) -> tuple[dict | None, bool]:
            base = seed
            if recheck and author_ttl > 0:
                fresh = _parse_opus_cursor_state(await cache_get(opus_cache_key, author_ttl))
                if fresh is not None and (base is None or fresh["pages_fetched"] > base["pages_fetched"]):
                    base = fresh
            if base is not None and (base["pages_fetched"] >= depth or not base["has_more"] or not base["offset"]):
                return base, False

            items = list(base["items"]) if base is not None else []
            pages_fetched = base["pages_fetched"] if base is not None else 0
            offset = base["offset"] if base is not None else ""
            has_more = base["has_more"] if base is not None else True
            failed = False

            while pages_fetched < depth:
                if pages_fetched > 0 and (not has_more or not offset):
                    break
                try:
                    cur = await u.get_opus_articles(offset=offset) if pages_fetched > 0 else await u.get_opus_articles()
                except Exception:
                    failed = True
                    break
                if not isinstance(cur, dict):
                    failed = True
                    break
                items.extend(_compact_opus_items(cur.get("items") or []))
                pages_fetched += 1
                offset = str(cur.get("offset") or "")
                has_more = bool(cur.get("has_more"))

            if pages_fetched == 0:
                return base, failed

            new_state = {
                "items": items,
                "pages_fetched": pages_fetched,
                "offset": offset,
                "has_more": has_more,
            }
            if author_ttl > 0 and (base is None or pages_fetched > base["pages_fetched"]):
                await cache_set(opus_cache_key, new_state, author_ttl)
            return new_state, failed

        state, failed = await _author_opus_sf.do(str(mid), _fetch_delta)
        first_iter = False
        if failed or state is None or state["pages_fetched"] <= prev_pages:
            return state["items"] if state is not None else []


def _collect_author_opus_warm_entries(
    uarticles: dict,
    opus_items,
    article_ttl: int,
) -> dict[str, dict[str, str]]:
    """Attach opus_id to creator space articles and return cv->opus cache entries to warm."""
    articles = uarticles.get("articles") if isinstance(uarticles, dict) else None
    if not isinstance(articles, list) or not articles:
        return {}
    if isinstance(opus_items, dict):
        resolved_items = opus_items.get("items") or []
    elif isinstance(opus_items, list):
        resolved_items = opus_items
    else:
        return {}
    if not resolved_items:
        return {}

    title_to_opus = _unique_title_opus_map(resolved_items)
    article_title_counts: dict[str, int] = {}
    for art in articles:
        if isinstance(art, dict):
            t = str(art.get("title") or "").strip()
            if t:
                article_title_counts[t] = article_title_counts.get(t, 0) + 1

    warm_entries: dict[str, dict[str, str]] = {}
    for art in articles:
        if not isinstance(art, dict):
            continue
        t = str(art.get("title") or "").strip()
        if article_title_counts.get(t, 0) != 1:
            continue
        matched = title_to_opus.get(t)
        if matched:
            art["opus_id"] = matched
            if article_ttl > 0 and art.get("id"):
                warm_entries[f"cv:opus:{art['id']}"] = {"opus_id": matched}
    return warm_entries


async def _enrich_author_articles_with_opus(uarticles: dict, opus_items, article_ttl: int) -> None:
    """Attach opus_id to creator space articles and warm cv->opus cache entries."""
    warm_entries = _collect_author_opus_warm_entries(uarticles, opus_items, article_ttl)
    if warm_entries:
        await cache_mset(warm_entries, article_ttl)


def _normalize_author_articles(uarticles, pn, ps: int = 20, uinfo=None) -> dict:
    payload = uarticles if isinstance(uarticles, dict) else {}
    norm_pn = clamp_int(payload.get("pn"), clamp_int(pn, 1, min_value=1), min_value=1)
    norm_ps = clamp_int(payload.get("ps"), clamp_int(ps, 20, min_value=1), min_value=1)
    norm_count = clamp_int(payload.get("count"), 0, min_value=0)
    uinfo_dict = uinfo if isinstance(uinfo, dict) else {}
    fallback_name = uinfo_dict.get("name") if isinstance(uinfo_dict.get("name"), str) else ""
    fallback_mid = uinfo_dict.get("mid") if uinfo_dict.get("mid") is not None else ""

    raw_articles = payload.get("articles")
    normalized_articles: list[dict] = []
    if isinstance(raw_articles, list):
        for item in raw_articles:
            if not isinstance(item, dict):
                continue
            raw_title = item.get("title")
            title = raw_title if isinstance(raw_title, str) else ""
            raw_id = item.get("id")
            art_id = "" if raw_id is None else raw_id
            raw_pub = item.get("publish_time")
            publish_time = "" if raw_pub is None else raw_pub
            raw_imgs = item.get("image_urls")
            image_urls = [u for u in raw_imgs if isinstance(u, str) and u] if isinstance(raw_imgs, list) else []
            raw_author = item.get("author")
            author_dict = dict(raw_author) if isinstance(raw_author, dict) else {}
            if not isinstance(author_dict.get("name"), str) or not author_dict.get("name"):
                author_dict["name"] = fallback_name
            if author_dict.get("mid") is None or author_dict.get("mid") == "":
                author_dict["mid"] = fallback_mid
            raw_stats = item.get("stats")
            stats_dict = dict(raw_stats) if isinstance(raw_stats, dict) else {}
            if stats_dict.get("view") is None:
                stats_dict["view"] = ""
            normalized_articles.append(
                {
                    **item,
                    "title": title,
                    "id": art_id,
                    "publish_time": publish_time,
                    "image_urls": image_urls,
                    "author": author_dict,
                    "stats": stats_dict,
                }
            )
    return {
        **payload,
        "pn": norm_pn,
        "ps": norm_ps,
        "count": norm_count,
        "articles": normalized_articles,
    }


def _is_opus_cursor_sufficient(state: dict | None, target_pages: int) -> bool:
    depth = min(max(int(target_pages), 0), _AUTHOR_OPUS_MAX_PAGES)
    if depth <= 0:
        return True
    return state is not None and (state["pages_fetched"] >= depth or not state["has_more"] or not state["offset"])


async def _write_author_cache_payload(
    cache_key: str,
    author_payload: dict,
    warm_entries: dict[str, dict[str, str]],
    *,
    can_cache_author: bool,
    cache_ttl: int,
    article_ttl: int,
) -> None:
    if can_cache_author and warm_entries:
        if article_ttl == cache_ttl:
            await cache_mset({**warm_entries, cache_key: author_payload}, cache_ttl)
        else:
            await asyncio.gather(
                cache_mset(warm_entries, article_ttl),
                cache_set(cache_key, author_payload, cache_ttl),
            )
    elif can_cache_author:
        await cache_set(cache_key, author_payload, cache_ttl)
    elif warm_entries:
        await cache_mset(warm_entries, article_ttl)


@app.route("/author/<mid>")
@app.route("/author/<mid>/")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("author"))
async def author_view(mid):
    if not _is_valid_mid(mid):
        return await render_template_with_theme(
            "error.html",
            status="User not found",
            desc="Invalid user ID.",
            suggest="Please check the author URL and try again.",
        ), 404
    try:
        pn = int(request.args.get("i") or 1)
    except TypeError, ValueError:
        pn = 1
    pn = max(pn, 1)
    raw_sort = (request.args.get("sort") or "").strip().lower()
    sort = raw_sort if raw_sort in _AUTHOR_SORT_MAP else "publish_time"
    # Page-1 default sort uses the base key; deeper pages or non-default sort get scoped keys.
    cache_ttl = cache_minutes("author_minutes") * 60
    use_cache = cache_ttl > 0
    cache_key = f"author:data:v2:{mid}" if pn == 1 else f"author:data:v2:{mid}:{pn}"
    if sort != "publish_time":
        cache_key = f"{cache_key}:s={sort}"
    cache_hit = False
    uinfo = uarticles = None
    if use_cache:
        data = await cache_get(cache_key, cache_ttl)
        if isinstance(data, dict):
            uinfo, uarticles = data.get("uinfo"), data.get("uarticles")
            cache_hit = isinstance(uinfo, dict) and bool(uinfo) and isinstance(uarticles, dict)
            if not cache_hit:
                uinfo = uarticles = None
    upstream_failed = False
    if not cache_hit:

        async def _load_author():
            u = user.User(mid, credential=appcred)
            opus_cache_coro = (
                cache_get(_author_opus_cache_key(mid), cache_ttl)
                if pn <= _AUTHOR_OPUS_MAX_PAGES and use_cache
                else asyncio.sleep(0, result=None)
            )
            articles_kwargs: dict[str, object] = {"pn": pn, "ps": 20}
            if sort != "publish_time":
                articles_kwargs["order"] = _AUTHOR_SORT_MAP[sort]
            profile_res, loaded_uarticles, raw_opus_state = await asyncio.gather(
                get_user_profile_cached(mid, credential=appcred, cache_ttl=cache_ttl, allow_negative_cache=False),
                u.get_articles(**articles_kwargs),
                opus_cache_coro,
                return_exceptions=True,
            )
            if isinstance(profile_res, BaseException):
                raise profile_res
            if profile_res.data is None and profile_res.error is not None:
                raise profile_res.error
            loaded_uinfo = profile_res.data
            if isinstance(loaded_uarticles, BaseException):
                raise loaded_uarticles
            cached_opus_state = (
                _parse_opus_cursor_state(raw_opus_state) if not isinstance(raw_opus_state, BaseException) else None
            )
            cached_opus_items = cached_opus_state["items"] if cached_opus_state is not None else None
            article_ttl = cache_minutes("article_minutes") * 60
            warm_entries = _collect_author_opus_warm_entries(loaded_uarticles, cached_opus_items, article_ttl)
            loaded_uarticles = _normalize_author_articles(loaded_uarticles, pn=pn, ps=20, uinfo=loaded_uinfo)
            can_cache_author = (
                use_cache
                and isinstance(loaded_uinfo, dict)
                and bool(loaded_uinfo)
                and isinstance(loaded_uarticles, dict)
            )
            author_payload = {"uinfo": loaded_uinfo, "uarticles": loaded_uarticles}
            await _write_author_cache_payload(
                cache_key,
                author_payload,
                warm_entries,
                can_cache_author=can_cache_author,
                cache_ttl=cache_ttl,
                article_ttl=article_ttl,
            )
            if (
                pn <= _AUTHOR_OPUS_MAX_PAGES
                and (use_cache or article_ttl > 0)
                and not _is_opus_cursor_sufficient(cached_opus_state, pn)
            ):
                bg_uarticles = {
                    **loaded_uarticles,
                    "articles": [dict(a) for a in loaded_uarticles.get("articles", []) if isinstance(a, dict)],
                }

                async def _warm_author_opus_bg() -> None:
                    try:
                        async with asyncio.timeout(_AUTHOR_OPUS_BG_TIMEOUT):
                            opus_items = await _load_author_opus_items(u, mid, pn, cache_ttl)
                            if not opus_items:
                                return
                            bg_warm_entries = _collect_author_opus_warm_entries(bg_uarticles, opus_items, article_ttl)
                            if not bg_warm_entries and not can_cache_author:
                                return
                            enriched_uarticles = _normalize_author_articles(
                                bg_uarticles, pn=pn, ps=20, uinfo=loaded_uinfo
                            )
                            await _write_author_cache_payload(
                                cache_key,
                                {"uinfo": loaded_uinfo, "uarticles": enriched_uarticles},
                                bg_warm_entries,
                                can_cache_author=can_cache_author,
                                cache_ttl=cache_ttl,
                                article_ttl=article_ttl,
                            )
                    except Exception:
                        pass

                _spawn_background_task(_warm_author_opus_bg())
            return loaded_uinfo, loaded_uarticles, False

        sf_key = f"{mid}:{pn}" if sort == "publish_time" else f"{mid}:{pn}:{sort}"
        try:
            uinfo, uarticles, cache_hit = await _author_sf.do(sf_key, _load_author)
        except Exception:
            uinfo = None
            uarticles = None
            cache_hit = False
            upstream_failed = True
    stale = False
    degraded = False
    if not cache_hit:
        if not upstream_failed:
            uinfo = await _ensure_valid_creator_profile(mid, uinfo)
        if uinfo is None and use_cache:
            stale_data, is_stale = await cache_get_stale(cache_key, cache_ttl)
            if is_stale and isinstance(stale_data, dict):
                suinfo = stale_data.get("uinfo")
                suarticles = stale_data.get("uarticles")
                if isinstance(suinfo, dict) and suinfo:
                    uinfo = suinfo
                    uarticles = suarticles if isinstance(suarticles, dict) else {}
                    stale = True
                    degraded = True
    if not isinstance(uinfo, dict) or not uinfo:
        return await render_template_with_theme(
            "error.html",
            status="Space load failed",
            desc="Failed to fetch this user's profile. Please try again later.",
            suggest="Please check your network connection or proxy settings.",
        ), 500
    uarticles = _normalize_author_articles(uarticles, pn=pn, ps=20, uinfo=uinfo)
    html = await render_template_with_theme("author.html", uinfo=uinfo, uarts=uarticles, sort=sort)
    return html_cache_response(
        html,
        cache_ttl if use_cache else 0,
        "STALE" if stale else cache_hit,
        degraded=degraded,
    )


async def _fetch_article_comments(
    arinfo: dict, cvid: str, is_opus: bool, *, bili_locale: str | None = None
) -> tuple[dict, str, int, bool, bool]:
    comment_oid = str(arinfo.get("comment_id") or cvid)
    default_type = (
        comment.CommentResourceType.DYNAMIC_DRAW.value if is_opus else comment.CommentResourceType.ARTICLE.value
    )
    comment_type = arinfo.get("comment_type") or default_type
    comments_closed = False
    comments_failed = False
    raw = None
    try:
        res = await get_comments_cached(
            comment_oid,
            comment_type,
            1,
            comment.OrderType.LIKE,
            timeout=3.5,
            bili_locale=bili_locale,
        )
        raw = res.data
        comments_closed = res.comments_closed
    except Exception as exc:
        comments_closed = getattr(exc, "code", None) in comment.COMMENTS_CLOSED_CODES
        comments_failed = not comments_closed
    if isinstance(raw, dict):
        vcomments = raw
    else:
        if not comments_closed:
            comments_failed = True
        vcomments = empty_comments_payload()
    return vcomments, comment_oid, comment_type, comments_closed, comments_failed


async def _resolve_cv_opus_id(client, cvid: str, cookie_header: str) -> str | None:
    api_headers = {
        "User-Agent": CHROME_UA,
        "Referer": f"https://www.bilibili.com/read/cv{cvid}/",
        "Origin": "https://www.bilibili.com",
        "Cookie": cookie_header,
    }
    base_params: dict[str, object] = {"id": cvid, "gaia_source": "main_web", "web_location": "333.976"}
    override_mixin: str | None = None
    saw_throttle = False
    for attempt in range(2):
        mixin = ""
        try:
            mixin = override_mixin if override_mixin is not None else await get_wbi_mixin_key()
            override_mixin = None
            params = enc_wbi(dict(base_params), mixin) if mixin else dict(base_params)
        except Exception:
            params = {"id": cvid}
        target_url = f"https://api.bilibili.com/x/article/view?{urllib.parse.urlencode(params)}"
        try:
            api_req = await client.send(client.build_request("GET", target_url, headers=api_headers))
            api_json = pydantic_core.from_json(api_req.text) if api_req.status_code == 200 else None
            await api_req.aclose()
            if isinstance(api_json, dict):
                data = api_json.get("data")
                if isinstance(data, dict):
                    dyn_id = data.get("dyn_id_str") or (data.get("opus") or {}).get("opus_id")
                    if dyn_id is not None and str(dyn_id).isdigit():
                        return str(dyn_id)
                resp_code = api_json.get("code")
                if resp_code == -352:
                    saw_throttle = True
                    if attempt == 0 and mixin:
                        refreshed = await refresh_wbi_on_risk(mixin)
                        if refreshed is not None:
                            override_mixin = refreshed
                            continue
                    break
                if resp_code == -509:
                    saw_throttle = True
                    if attempt == 0:
                        await asyncio.sleep(0.35)
                        continue
            break
        except Exception:
            break

    if saw_throttle:
        try:
            vinfo = await article.Article(int(cvid)).get_info()
            mid = vinfo.get("mid") if isinstance(vinfo, dict) else None
            title = str(vinfo.get("title") or "").strip() if isinstance(vinfo, dict) else ""
            if mid and title:
                opus_res = await user.User(mid, credential=appcred).get_opus_articles()
                return _unique_title_opus_map((opus_res or {}).get("items") or []).get(title)
        except Exception:
            pass
    return None


def _extract_mapped_opus_id(cached_opus) -> str | None:
    mapped_opus = cached_opus.get("opus_id") if isinstance(cached_opus, dict) else None
    if isinstance(mapped_opus, str) and mapped_opus.isdigit():
        return mapped_opus
    return None


async def _get_mapped_opus_id(opus_map_key: str, cache_ttl: int) -> str | None:
    if cache_ttl <= 0:
        return None
    cached_opus = await cache_get(opus_map_key, cache_ttl)
    return _extract_mapped_opus_id(cached_opus)


def _parse_cached_article(data, resolved_opus_id: str | None) -> dict | None:
    if (
        isinstance(data, dict)
        and isinstance(data.get("arinfo"), dict)
        and data.get("arinfo")
        and isinstance(data.get("content"), str)
        and data.get("content")
        and "Failed to parse article content" not in data.get("content")
    ):
        sig_key_fp = data.get("sig_key_fp")
        return {
            "arinfo": data["arinfo"],
            "content": data["content"],
            "resolved_opus_id": resolved_opus_id,
            "cache_hit": True,
            "sig_key_fp": sig_key_fp if isinstance(sig_key_fp, str) and sig_key_fp else None,
        }
    return None


async def _read_cached_article(cache_key: str, cache_ttl: int, resolved_opus_id: str | None) -> dict | None:
    if cache_ttl <= 0:
        return None
    data = await cache_get(cache_key, cache_ttl)
    return _parse_cached_article(data, resolved_opus_id)


def _decode_cached_export(cached_entry, is_binary: bool):
    if not isinstance(cached_entry, dict):
        return None
    if is_binary:
        raw_b64 = cached_entry.get("data_b64")
        if isinstance(raw_b64, str) and raw_b64:
            try:
                decoded = base64.b64decode(raw_b64.encode("ascii"))
                return decoded if decoded else None
            except Exception:
                return None
        return None
    raw_text = cached_entry.get("data_text")
    return raw_text if isinstance(raw_text, str) and raw_text else None


async def _export_article_cached(
    article_key: str,
    article_html: str,
    output_format: str,
    cache_ttl: int,
):
    _content_type, _ext, is_binary = get_pandoc_format_meta(output_format)
    export_cache_key = f"read:export:v1:{article_key}:{output_format}"
    max_bytes = int(appconf.get("render", {}).get("pandoc_export_cache_max_bytes", 2 * 1024 * 1024))
    if cache_ttl > 0:
        cached = _decode_cached_export(await cache_get(export_cache_key, cache_ttl), is_binary)
        if cached is not None:
            return cached

    async def _convert_and_cache():
        if cache_ttl > 0:
            cached_inner = _decode_cached_export(await cache_get(export_cache_key, cache_ttl), is_binary)
            if cached_inner is not None:
                return cached_inner
        if article_to_any is _DEFAULT_ARTICLE_TO_ANY:
            exported = await article_to_any("", output_format, pre_parsed_html=article_html)
        else:
            exported = await article_to_any(article_html, output_format)
        if exported and cache_ttl > 0 and max_bytes > 0:
            if isinstance(exported, bytes):
                if len(exported) <= max_bytes:
                    await cache_set(
                        export_cache_key,
                        {"data_b64": base64.b64encode(exported).decode("ascii")},
                        cache_ttl,
                    )
            elif isinstance(exported, str):
                if len(exported.encode("utf-8")) <= max_bytes:
                    await cache_set(export_cache_key, {"data_text": exported}, cache_ttl)
        return exported

    return await _article_export_sf.do(f"{article_key}:{output_format}", _convert_and_cache)


async def _scrape_article_outcome(
    cid: str,
    cvid: str,
    url: str,
    is_opus: bool,
    want_format: str | None,
    use_cache: bool,
    cache_ttl: int,
    cache_key: str,
    opus_map_key: str,
    scrape_headers: dict,
    *,
    prechecked_cache: bool = False,
) -> dict:
    resolved_opus_id = cvid if is_opus else None
    neg_key = f"{'opus' if is_opus else 'cv'}:{cvid}"
    if not is_opus and not prechecked_cache:
        mapped_opus = await _get_mapped_opus_id(opus_map_key, cache_ttl)
        if mapped_opus is not None:
            if want_format is None:
                return {"redirect_opus_id": mapped_opus}
            resolved_opus_id = mapped_opus
            is_opus = True
            url = f"https://www.bilibili.com/opus/{mapped_opus}"
            cache_key = f"read:data:v2:{mapped_opus}:opus"
            neg_key = f"opus:{mapped_opus}"

    if _article_neg_cache.get(neg_key) is not None:
        return {"error_status": 404}

    if use_cache and not prechecked_cache:
        cached = await _read_cached_article(cache_key, cache_ttl, resolved_opus_id)
        if cached is not None:
            return cached

    arinfo = None
    text = None
    content = None
    last_status = 0
    last_error = None
    attempts_made = 0
    max_attempts = 5
    client = await Network.get_async_client()
    if not is_opus and not resolved_opus_id:
        dyn_id = await _resolve_cv_opus_id(client, cvid, scrape_headers["Cookie"])
        if dyn_id:
            if cache_ttl > 0:
                await cache_set(opus_map_key, {"opus_id": dyn_id}, cache_ttl)
            if want_format is None:
                return {"redirect_opus_id": dyn_id}
            resolved_opus_id = dyn_id
            is_opus = True
            url = f"https://www.bilibili.com/opus/{dyn_id}"
            cache_key = f"read:data:v2:{dyn_id}:opus"
            neg_key = f"opus:{dyn_id}"
            if _article_neg_cache.get(neg_key) is not None:
                return {"error_status": 404}
            if use_cache:
                cached = await _read_cached_article(cache_key, cache_ttl, resolved_opus_id)
                if cached is not None:
                    return cached

    for attempt in range(max_attempts):
        attempts_made = attempt + 1
        try:
            req = await client.send(
                client.build_request("GET", url, headers=scrape_headers),
                follow_redirects=True,
            )
            status, body = req.status_code, req.text
            await req.aclose()
            last_status = status
            if status == 404:
                last_error = "HTTP 404 Not Found"
                print(f"[Article] {cid} ({url}) returned HTTP 404 Not Found")
                break
            if status != 200:
                last_error = f"HTTP {status}"
                print(f"[Article] Attempt {attempts_made}/{max_attempts} for {cid} ({url}) returned HTTP {status}")
                if attempt < max_attempts - 1:
                    await asyncio.sleep(0.6 * (attempt + 1))
                continue
            if not is_opus:
                if m_opus := re.search(r"/opus/(\d+)", str(getattr(req, "url", ""))):
                    resolved_opus_id = m_opus.group(1)
                    is_opus = True
                    url = f"https://www.bilibili.com/opus/{resolved_opus_id}"
                    cache_key = f"read:data:v2:{resolved_opus_id}:opus"
                    neg_key = f"opus:{resolved_opus_id}"
                    if cache_ttl > 0:
                        await cache_set(opus_map_key, {"opus_id": resolved_opus_id}, cache_ttl)
                    if want_format is None:
                        return {"redirect_opus_id": resolved_opus_id}
            try:
                parsed = await asyncio.to_thread(article_to_html, body)
            except Exception as e:
                parsed = "<p>Failed to parse article content.</p>"
                last_error = f"Parse exception: {e}"
                print(f"[Article] Attempt {attempts_made}/{max_attempts} for {cid} parse failed: {e}")
            if "Failed to parse article content" not in parsed:
                text, content = body, parsed
                break
            last_error = "Content module missing or unparseable"
            print(
                f"[Article] Attempt {attempts_made}/{max_attempts} for {cid} ({url}) stripped or unparseable content (length={len(body)})"
            )
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
            print(f"[Article] Attempt {attempts_made}/{max_attempts} for {cid} ({url}) network error: {e}")
        if attempt < max_attempts - 1:
            await asyncio.sleep(0.6 * (attempt + 1))

    opus_target_id = str(resolved_opus_id or cvid)
    if text is None and is_opus and last_status != 404 and opus_target_id.isascii() and opus_target_id.isdigit():
        try:
            o = opus.Opus(int(opus_target_id), credential=appcred)
            api_info = await o.get_info()
            item = api_info.get("item") if isinstance(api_info, dict) else None
            if isinstance(item, dict):
                json_html = opus_modules_to_html(item.get("modules") or [])
                if json_html:
                    arinfo = opus_detail_to_arinfo(item)
                    content = json_html
                    rid_str = str((item.get("basic") or {}).get("rid_str") or "")
                    if rid_str.isdigit():
                        try:
                            view_info = await article.Article(int(rid_str)).get_info()
                            merge_article_viewinfo(arinfo, view_info)
                        except Exception:
                            pass
        except Exception as e:
            print(f"[Article] Opus JSON API fallback failed for {cid}: {e}")

    if content is None:
        print(
            f"[Article] Failed to fetch article {cid} ({url}) after {attempts_made} attempt(s) "
            f"(last_status={last_status}, last_error={last_error})"
        )
        if last_status == 404:
            _article_neg_cache.set(neg_key, 404)
            return {"error_status": 404}
        return {"error_status": 502}

    try:
        if arinfo is None:
            arinfo = get_article_info(text)
            try:
                if is_opus:
                    if opus_target_id.isascii() and opus_target_id.isdigit():
                        o = opus.Opus(int(opus_target_id), credential=appcred)
                        api_info = await o.get_info()
                        merge_opus_modules_info(arinfo, api_info.get("item", {}).get("modules", []))
                else:
                    ar = article.Article(int(cvid))
                    api_info = await ar.get_info()
                    merge_article_viewinfo(arinfo, api_info)
            except Exception as e:
                print(f"[Article] Supplementary metadata lookup failed for {cid}: {e}")
        author_mid = (arinfo.get("author") or {}).get("mid") if isinstance(arinfo, dict) else None
        if author_mid:
            try:
                profile_ttl = max(cache_minutes("space_minutes"), 30) * 60
                profile_res = await get_user_profile_cached(
                    author_mid,
                    credential=appcred,
                    cache_ttl=profile_ttl,
                    timeout=2.5,
                )
                uinfo = profile_res.data
                if isinstance(uinfo, dict) and uinfo:
                    arinfo["author"].setdefault("pendant", uinfo.get("pendant"))
                    arinfo["author"].setdefault("vip", uinfo.get("vip"))
                    if uinfo.get("level") is not None:
                        arinfo["author"]["level"] = uinfo.get("level")
                    elif isinstance(uinfo.get("level_info"), dict):
                        arinfo["author"].setdefault("level_info", uinfo.get("level_info"))
                    if uinfo.get("is_senior_member"):
                        arinfo["author"]["is_senior_member"] = uinfo.get("is_senior_member")
                    if uinfo.get("ip_location"):
                        arinfo["author"]["ip_location"] = uinfo.get("ip_location")
            except Exception:
                pass
        if resolved_opus_id and isinstance(arinfo, dict):
            arinfo["opus_id"] = resolved_opus_id
        if (
            use_cache
            and isinstance(arinfo, dict)
            and arinfo
            and isinstance(content, str)
            and content
            and "Failed to parse article content" not in content
        ):
            await cache_set(
                cache_key,
                {"arinfo": arinfo, "content": content, "sig_key_fp": get_signing_key_fingerprint()},
                cache_ttl,
            )
        return {
            "arinfo": arinfo,
            "content": content,
            "resolved_opus_id": resolved_opus_id,
            "cache_hit": False,
        }
    except Exception as e:
        import traceback

        traceback.print_exc()
        print(f"[Article] Error processing {cid}: {e}")
        return {"error_status": 404}


@app.route("/opus/<cid>/", endpoint="opus_view_slash")
@app.route("/opus/<cid>", endpoint="opus_view")
@app.route("/read/mobile/<cid>/", endpoint="read_mobile_view_slash")
@app.route("/read/mobile/<cid>", endpoint="read_mobile_view")
@app.route("/read/<cid>/")
@app.route("/read/<cid>")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("article"))
async def read_view(cid):
    from miku.ui.errors import render_error_page

    is_opus = request.path.lower().startswith("/opus/")
    if is_opus:
        if not (cid.isascii() and cid.isdigit()) or int(cid) <= 0:
            return await render_error_page(
                "article_invalid_link",
                http_status=404,
                render_fn=render_template_with_theme,
            )
        cvid = cid
        url = f"https://www.bilibili.com/opus/{cvid}"
    else:
        norm_cid = cid.lower()
        if norm_cid.startswith("cv"):
            cvid = norm_cid[2:]
        elif request.path.lower().startswith("/read/mobile/") and norm_cid.isascii() and norm_cid.isdigit():
            cvid = norm_cid
        else:
            cvid = ""
        if not (cvid.isascii() and cvid.isdigit()) or int(cvid) <= 0:
            return await render_error_page(
                "article_invalid_link",
                http_status=404,
                render_fn=render_template_with_theme,
            )
        cid = f"cv{cvid}"
        url = f"https://www.bilibili.com/read/{cid}/"
    neg_key = f"{'opus' if is_opus else 'cv'}:{cvid}"
    want_format = (
        request.args.get("format")
        if (
            appconf["render"]["use_pandoc"]
            and request.args.get("format") in appconf["render"]["article_allowed_formats"]
        )
        else None
    )
    cache_ttl = cache_minutes("article_minutes") * 60
    use_cache = cache_ttl > 0
    cache_key = f"read:data:v2:{cid}:{'opus' if is_opus else 'cv'}"
    opus_map_key = f"cv:opus:{cvid}"
    resolved_opus_id = cvid if is_opus else None

    outcome = None
    prechecked_cache = False
    if not is_opus and use_cache and (cache_mget is not _DEFAULT_CACHE_MGET or cache_get is _DEFAULT_CACHE_GET):
        raw_opus_map, raw_article = await cache_mget((opus_map_key, cache_key), cache_ttl)
        prechecked_cache = True
        mapped_opus = _extract_mapped_opus_id(raw_opus_map)
        if mapped_opus is not None:
            if want_format is None:
                return redirect(url_for("opus_view", cid=mapped_opus))
            resolved_opus_id = mapped_opus
            url = f"https://www.bilibili.com/opus/{mapped_opus}"
            cache_key = f"read:data:v2:{mapped_opus}:opus"
            neg_key = f"opus:{mapped_opus}"
            raw_article = None
            prechecked_cache = False
        if _article_neg_cache.get(neg_key) is not None:
            return await render_error_page(
                "article_unavailable",
                http_status=404,
                render_fn=render_template_with_theme,
            )
        if prechecked_cache:
            outcome = _parse_cached_article(raw_article, resolved_opus_id)
        else:
            outcome = await _read_cached_article(cache_key, cache_ttl, resolved_opus_id)
            prechecked_cache = True
    else:
        if not is_opus:
            mapped_opus = await _get_mapped_opus_id(opus_map_key, cache_ttl)
            if mapped_opus is not None:
                if want_format is None:
                    return redirect(url_for("opus_view", cid=mapped_opus))
                resolved_opus_id = mapped_opus
                url = f"https://www.bilibili.com/opus/{mapped_opus}"
                cache_key = f"read:data:v2:{mapped_opus}:opus"
                neg_key = f"opus:{mapped_opus}"

        if _article_neg_cache.get(neg_key) is not None:
            return await render_error_page(
                "article_unavailable",
                http_status=404,
                render_fn=render_template_with_theme,
            )

        if use_cache:
            outcome = await _read_cached_article(cache_key, cache_ttl, resolved_opus_id)
            prechecked_cache = True

    if outcome is None:
        scrape_headers = dict(get_article_scrape_headers(appconf.get("bili")))
        scrape_headers["User-Agent"] = CHROME_UA
        scrape_headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        scrape_headers["Accept-Language"] = "zh-CN,zh;q=0.9,en;q=0.8"
        cookie_parts = {}
        try:
            anon = await _get_anonymous_cookies()
            if isinstance(anon, dict):
                cookie_parts.update({k: v for k, v in anon.items() if v})
        except Exception:
            pass
        if not cookie_parts.get("buvid3"):
            cookie_parts["buvid3"] = f"{str(uuid.uuid4()).upper()}infoc"
        scrape_headers["Cookie"] = _build_cookie_header(cookie_parts)

        async def _run_scrape():
            scrape_cid = resolved_opus_id or cid
            scrape_cvid = resolved_opus_id or cvid
            scrape_is_opus = is_opus or bool(resolved_opus_id)
            return await _scrape_article_outcome(
                scrape_cid,
                scrape_cvid,
                url,
                scrape_is_opus,
                want_format,
                use_cache,
                cache_ttl,
                cache_key,
                opus_map_key,
                scrape_headers,
                prechecked_cache=prechecked_cache,
            )

        outcome = await _article_sf.do(neg_key, _run_scrape)
        if want_format is not None and "redirect_opus_id" in outcome:
            mapped_opus = outcome["redirect_opus_id"]
            resolved_opus_id = mapped_opus
            url = f"https://www.bilibili.com/opus/{mapped_opus}"
            cache_key = f"read:data:v2:{mapped_opus}:opus"
            neg_key = f"opus:{mapped_opus}"

            async def _run_opus_scrape():
                return await _scrape_article_outcome(
                    mapped_opus,
                    mapped_opus,
                    url,
                    True,
                    want_format,
                    use_cache,
                    cache_ttl,
                    cache_key,
                    opus_map_key,
                    scrape_headers,
                    prechecked_cache=False,
                )

            outcome = await _article_sf.do(neg_key, _run_opus_scrape)

    if "redirect_opus_id" in outcome:
        return redirect(url_for("opus_view", cid=outcome["redirect_opus_id"]))
    if want_format is None and not is_opus and outcome.get("resolved_opus_id"):
        return redirect(url_for("opus_view", cid=outcome["resolved_opus_id"]))
    if "error_status" in outcome:
        err_status = outcome["error_status"]
        return await render_error_page(
            "article_unavailable" if err_status == 404 else "article_load_failed",
            http_status=err_status,
            render_fn=render_template_with_theme,
        )

    arinfo_out = dict(outcome["arinfo"])
    article_html = outcome["content"]
    cache_hit = outcome.get("cache_hit", False)
    if cache_hit and outcome.get("sig_key_fp") != get_signing_key_fingerprint():
        if isinstance(arinfo_out.get("covers"), list):
            arinfo_out["covers"] = [resign_pic_url(c) if isinstance(c, str) else c for c in arinfo_out["covers"]]
        article_html = resign_pic_urls_in_html(article_html)
    resolved_opus_id = outcome.get("resolved_opus_id")
    opus_id_out = (arinfo_out.get("opus_id") or resolved_opus_id) if cache_hit else resolved_opus_id
    if want_format is not None:
        export_key = f"opus:{opus_id_out}" if opus_id_out else neg_key
        try:
            exported = await _export_article_cached(export_key, article_html, want_format, cache_ttl)
        except ValueError:
            return await render_error_page(
                "article_export_invalid_format",
                http_status=400,
                render_fn=render_template_with_theme,
            )
        if not exported:
            return await render_error_page(
                "article_export_failed",
                http_status=502,
                render_fn=render_template_with_theme,
            )
        content_type, ext, _is_binary = get_pandoc_format_meta(want_format)
        response = Response(exported, content_type=content_type)
        response.headers["Content-Disposition"] = f'attachment; filename="article-{cvid}.{ext}"'
        response.headers["Content-Security-Policy"] = "sandbox"
        return response
    vcomments, comment_oid, comment_type, comments_closed, comments_failed = await _fetch_article_comments(
        arinfo_out, cvid, is_opus, bili_locale=get_request_bili_locale(request.cookies)
    )
    html = await render_template_with_theme(
        "read.html",
        cid=cid,
        arinfo=arinfo_out,
        article_content=article_html,
        is_opus=is_opus,
        opus_id=opus_id_out,
        vcomments=vcomments,
        comment_oid=comment_oid,
        comment_type=comment_type,
        comments_closed=comments_closed,
        comments_failed=comments_failed,
    )
    return html_cache_response(html, cache_ttl if (use_cache or cache_hit) else 0, cache_hit)
