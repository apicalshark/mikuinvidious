# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import copy
import datetime
import html
import re
import urllib.parse
import uuid
import xml.etree.ElementTree as ET

import pydantic_core
from quart import Response, redirect, request, url_for

from miku.api import article, comment, opus, user
from miku.api.client import _get_anonymous_cookies, get_wbi_mixin_key
from miku.api.exceptions import is_risk_error
from miku.api.wbi import enc_wbi
from miku.core.bili_locale import get_request_bili_locale, normalize_bili_locale
from miku.core.fingerprints import CHROME_UA, get_article_scrape_headers
from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.singleflight import BoundedNegativeCache, SingleflightGroup
from miku.core.url_signing import build_signed_pic_url, resign_pic_url, resign_pic_urls_in_html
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
from miku.state import (
    Network,
    app,
    appconf,
    appcred,
    cache_get,
    cache_get_stale,
    cache_minutes,
    cache_set,
    render_template_with_theme,
)


def _space_data_key(mid, pn=1, bili_locale=None):
    base = f"space:data:{mid}" if pn == 1 else f"space:data:{mid}:{pn}"
    return f"{base}:{bili_locale}" if bili_locale else base


def _is_good_space_data(uinfo, uvids):
    """Only healthy payloads may be cached: valid profile + non-empty vlist.

    Transient upstream failures surface as exceptions (handled by callers) or
    as valid-looking but empty vlists; caching those would stick the channel
    on "0 videos" until expiry, so they are served live and never stored.
    """
    if not isinstance(uinfo, dict) or not (uinfo.get("name") or uinfo.get("face")):
        return False
    if not isinstance(uvids, dict):
        return False
    lst = uvids.get("list")
    vlist = lst.get("vlist", []) if isinstance(lst, dict) else []
    return isinstance(vlist, list) and len(vlist) > 0


def _max_space_ttl():
    """Redis expiry for the shared key: the longest interested route policy."""
    return max(max(cache_minutes("space_minutes"), cache_minutes("space_json_minutes")), 0) * 60


async def _read_space_data(mid, max_age_seconds, pn=1, bili_locale=None):
    data = await cache_get(_space_data_key(mid, pn, bili_locale), max_age_seconds)
    if not isinstance(data, dict):
        return None, None
    uinfo, uvids = data.get("uinfo"), data.get("uvids")
    if not _is_good_space_data(uinfo, uvids):
        return None, None
    return uinfo, uvids


async def _read_space_data_stale(mid, max_age_seconds, pn=1, bili_locale=None):
    data, is_stale = await cache_get_stale(_space_data_key(mid, pn, bili_locale), max_age_seconds)
    if not isinstance(data, dict):
        return None, None, False
    uinfo, uvids = data.get("uinfo"), data.get("uvids")
    if not _is_good_space_data(uinfo, uvids):
        return None, None, False
    return uinfo, uvids, is_stale


async def _write_space_data(mid, uinfo, uvids, pn=1, ttl=None, bili_locale=None):
    if not _is_good_space_data(uinfo, uvids):
        return
    if ttl is None:
        ttl = _max_space_ttl()
    await cache_set(_space_data_key(mid, pn, bili_locale), {"uinfo": uinfo, "uvids": uvids}, ttl)


_space_sf = SingleflightGroup()
_space_profile_sf = SingleflightGroup()
_author_sf = SingleflightGroup()
_article_sf = SingleflightGroup()
_article_neg_cache = BoundedNegativeCache(ttl_seconds=60.0)


async def _load_space_page1_shared(mid, bili_locale=None):
    u = user.User(mid, credential=appcred)
    videos_coro = u.get_videos(pn=1, ps=30, bili_locale=bili_locale) if bili_locale else u.get_videos(pn=1, ps=30)
    uinfo_res, uvids_res = await asyncio.gather(u.get_user_info(), videos_coro, return_exceptions=True)
    local_degraded = bool(getattr(u, "_degraded", False))
    local_load_failed = bool(getattr(u, "_videos_load_failed", False))
    max_ttl = _max_space_ttl()
    if max_ttl > 0 and isinstance(uinfo_res, dict) and isinstance(uvids_res, dict):
        await _write_space_data(mid, uinfo_res, uvids_res, 1, max_ttl, bili_locale=bili_locale)
    return uinfo_res, uvids_res, local_degraded, local_load_failed


async def _recover_space_profile(mid):
    try:
        return await user.User(mid, credential=appcred).get_user_info()
    except Exception:
        return None


def _space_html_response(html, *, use_cache, cache_hit, degraded, stale=False):
    """200 HTML response for space pages with observability headers."""
    headers = {}
    if use_cache:
        headers["X-Cache"] = "STALE" if stale else ("HIT" if cache_hit else "MISS")
    if degraded:
        headers["X-Degraded"] = "risk-control"
    return Response(html, status=200, content_type="text/html", headers=headers)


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
        uinfo, uvids = await _read_space_data(mid, cache_ttl, pn, bili_locale=bili_locale)
        cache_hit = uinfo is not None
    if not cache_hit:
        if pn == 1 and not search_query:
            sf_key = f"{mid}:1:{bili_locale}" if bili_locale else f"{mid}:1"
            uinfo_res, uvids_res, degraded, load_failed = await _space_sf.do(
                sf_key, lambda: _load_space_page1_shared(mid, bili_locale=bili_locale)
            )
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
            if not isinstance(uinfo, dict) or not uinfo:
                uinfo = await _space_profile_sf.do(str(mid), lambda: _recover_space_profile(mid))
            if (not isinstance(uinfo, dict) or not uinfo) and use_cache:
                suinfo, suvids, is_stale = await _read_space_data_stale(mid, cache_ttl, pn, bili_locale=bili_locale)
                if is_stale and isinstance(suinfo, dict) and suinfo:
                    uinfo = suinfo
                    uvids = suvids if isinstance(suvids, dict) else {}
                    stale = True
                    degraded = True
        else:

            async def _load_space_page():
                if use_cache:
                    cached_uinfo, cached_uvids = await _read_space_data(mid, cache_ttl, pn, bili_locale=bili_locale)
                    if cached_uinfo is not None:
                        return cached_uinfo, cached_uvids, True, False, False, False
                u = user.User(mid, credential=appcred)
                local_degraded = False
                local_load_failed = False
                local_uinfo = None
                local_uvids = {}
                try:
                    videos_coro = (
                        u.get_videos(pn=pn, ps=28, keyword=search_query, bili_locale=bili_locale)
                        if bili_locale
                        else u.get_videos(pn=pn, ps=28, keyword=search_query)
                    )
                    local_uinfo, local_uvids = await asyncio.gather(u.get_user_info(), videos_coro)
                except Exception as e:
                    if is_risk_error(e):
                        local_degraded = True
                    else:
                        local_load_failed = True
                    local_uvids = {}
                    if not isinstance(local_uinfo, dict) or not local_uinfo:
                        try:
                            local_uinfo = await u.get_user_info()
                        except Exception:
                            local_uinfo = None
                local_degraded = local_degraded or bool(getattr(u, "_degraded", False))
                local_load_failed = local_load_failed or bool(getattr(u, "_videos_load_failed", False))
                if use_cache:
                    await _write_space_data(mid, local_uinfo, local_uvids, pn, cache_ttl, bili_locale=bili_locale)
                local_stale = False
                if (not isinstance(local_uinfo, dict) or not local_uinfo) and use_cache:
                    suinfo, suvids, is_stale = await _read_space_data_stale(mid, cache_ttl, pn, bili_locale=bili_locale)
                    if is_stale and isinstance(suinfo, dict) and suinfo:
                        local_uinfo = suinfo
                        local_uvids = suvids if isinstance(suvids, dict) else {}
                        local_stale = True
                        local_degraded = True
                return local_uinfo, local_uvids, False, local_degraded, local_load_failed, local_stale

            sf_key = pydantic_core.to_json([mid, pn, search_query, bili_locale]).decode()
            uinfo, uvids, cache_hit, degraded, load_failed, stale = await _space_sf.do(sf_key, _load_space_page)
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
        uvids = copy.deepcopy(uvids)
    uvids.setdefault("list", {}).setdefault("vlist", [])
    uvids.setdefault("page", {"count": 0, "pn": pn, "ps": 28})
    # Coerce numeric page fields to int so the template's arithmetic/comparisons
    # (e.g. `pn > 1`) never hit str-vs-int errors.
    page = uvids.get("page") or {}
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
    vlist = uvids.get("list", {}).get("vlist", [])
    if pn == 1:
        if isinstance(vlist, list) and len(vlist) > 28:
            uvids["list"]["vlist"] = vlist = vlist[:28]
        if isinstance(page, dict) and page.get("ps", 28) > 28:
            page["ps"] = 28
    # The fallback recArchivesByKeywords endpoint has no author/owner name; since
    # this is the user's own space, stamp it from the profile.
    uname = uinfo.get("name", "")
    for v in vlist:
        if not v.get("author") and uname:
            v["author"] = uname
    # Warn only when content is actually missing: a throttle blip that the
    # fallback covered (full list) needs no banner; an empty list after risk
    # control is "throttled", not "this channel has no videos".
    degraded = degraded and not vlist
    load_failed = load_failed and not vlist and not degraded
    if stale:
        # Stale-served data may be outdated: keep the banner on even when
        # the cached list is non-empty so the age is visible to the user.
        degraded = True
    html = await render_template_with_theme(
        "space.html",
        uinfo=uinfo,
        uvids=uvids,
        degraded=degraded,
        load_failed=load_failed,
        search_query=search_query,
    )
    return _space_html_response(html, use_cache=use_cache, cache_hit=cache_hit, degraded=degraded, stale=stale)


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


_XML_ILLEGAL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_ATOM_NS = "http://www.w3.org/2005/Atom"


def _xml_safe(value) -> str:
    if value is None:
        return ""
    return _XML_ILLEGAL_CHARS_RE.sub("", str(value))


def _iso_utc_from_ts(ts) -> str:
    try:
        numeric = float(ts) if ts not in (None, "") else 0.0
    except TypeError, ValueError:
        numeric = 0.0
    return datetime.datetime.fromtimestamp(numeric, tz=datetime.UTC).isoformat()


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


def _build_space_atom_xml(mid: str, uinfo: dict, uvids: dict, site_url: str) -> bytes:
    base_url = site_url.rstrip("/")
    feed_url = f"{base_url}/space/{mid}/atom"
    home_url = f"{base_url}/space/{mid}"
    creator_name = _xml_safe(uinfo.get("name") or "Unknown")
    sign = _xml_safe(uinfo.get("sign") or "")
    face_url = _xml_safe(uinfo.get("face") or "")
    vlist = uvids.get("list", {}).get("vlist", [])
    if not isinstance(vlist, list):
        vlist = []

    latest_ts = 0.0
    for v in vlist:
        if not isinstance(v, dict):
            continue
        try:
            ts = float(v.get("created") or 0)
        except TypeError, ValueError:
            ts = 0.0
        if ts > latest_ts:
            latest_ts = ts
    feed_updated = (
        datetime.datetime.fromtimestamp(latest_ts, tz=datetime.UTC).isoformat()
        if latest_ts > 0
        else datetime.datetime.now(datetime.UTC).isoformat()
    )

    feed_el = ET.Element("feed", {"xmlns": _ATOM_NS})
    ET.SubElement(feed_el, "id").text = feed_url
    ET.SubElement(feed_el, "title").text = creator_name
    if sign:
        ET.SubElement(feed_el, "subtitle").text = sign
    ET.SubElement(feed_el, "link", {"rel": "alternate", "type": "text/html", "href": home_url})
    ET.SubElement(feed_el, "link", {"rel": "self", "type": "application/atom+xml", "href": feed_url})
    ET.SubElement(feed_el, "updated").text = feed_updated
    author_el = ET.SubElement(feed_el, "author")
    ET.SubElement(author_el, "name").text = creator_name
    ET.SubElement(author_el, "uri").text = home_url
    if face_url:
        ET.SubElement(feed_el, "icon").text = face_url
    ET.SubElement(feed_el, "generator").text = "MikuInvidious"

    for v in vlist:
        if not isinstance(v, dict):
            continue
        bvid = _xml_safe(v.get("bvid") or "")
        if not bvid:
            continue
        title = _xml_safe(v.get("title") or bvid)
        desc = _xml_safe(v.get("description") or title)
        pic = _xml_safe(v.get("pic") or "")
        entry_author = _xml_safe(v.get("author") or creator_name)
        entry_url = f"{base_url}/video/{bvid}"
        external_url = f"https://www.bilibili.com/video/{bvid}"
        published = _iso_utc_from_ts(v.get("created", 0))

        entry_el = ET.SubElement(feed_el, "entry")
        ET.SubElement(entry_el, "id").text = entry_url
        ET.SubElement(entry_el, "title").text = title
        ET.SubElement(entry_el, "link", {"rel": "alternate", "type": "text/html", "href": entry_url})
        ET.SubElement(entry_el, "link", {"rel": "related", "type": "text/html", "href": external_url})
        ET.SubElement(entry_el, "published").text = published
        ET.SubElement(entry_el, "updated").text = published
        e_author = ET.SubElement(entry_el, "author")
        ET.SubElement(e_author, "name").text = entry_author
        ET.SubElement(e_author, "uri").text = home_url
        ET.SubElement(entry_el, "summary").text = desc
        content_parts = []
        if pic:
            content_parts.append(
                f'<p><img src="{html.escape(pic, quote=True)}" alt="{html.escape(title, quote=True)}"/></p>'
            )
        content_parts.append(f'<p><a href="{html.escape(entry_url, quote=True)}">{html.escape(title)}</a></p>')
        if desc and desc != title:
            content_parts.append(f"<p>{html.escape(desc)}</p>")
        content_el = ET.SubElement(entry_el, "content", {"type": "html"})
        content_el.text = "".join(content_parts)

    return ET.tostring(feed_el, encoding="utf-8", xml_declaration=True)


@app.route("/space/<mid>/json")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("space_json"))
async def space_json_feed(mid):
    if not _is_valid_mid(mid):
        return Response(
            pydantic_core.to_json({"error": "Invalid user ID"}),
            status=404,
            content_type="application/json",
        )
    try:
        uinfo, uvids, cache_ttl, cache_hit, degraded, stale = await _fetch_space_feed_data(mid)
    except Exception as e:
        print(f"[Space] Error fetching space data for {mid}: {e}")
        return Response(
            pydantic_core.to_json({"error": str(e)}),
            status=502,
            content_type="application/json",
        )
    if not isinstance(uinfo, dict) or not isinstance(uvids, dict):
        return Response(
            pydantic_core.to_json({"error": "Unexpected response format from Bilibili API"}),
            status=502,
            content_type="application/json",
        )

    site_url = appconf["site"]["site_url"].rstrip("/")
    feed_url = f"{site_url}/space/{mid}/json"
    home_url = f"{site_url}/space/{mid}"
    face_url = uinfo.get("face", "")

    items = []
    for v in uvids.get("list", {}).get("vlist", []):
        bvid = v.get("bvid", "")
        title = v.get("title", "")
        pic = v.get("pic", "")
        items.append(
            {
                "id": bvid,
                "url": f"{site_url}/video/{bvid}",
                "external_url": f"https://www.bilibili.com/video/{bvid}",
                "title": title,
                "content_text": title,
                "date_published": _iso_utc_from_ts(v.get("created", 0)),
                "image": pic,
                "_pic_proxy": build_signed_pic_url(f"{pic}@320w") if pic else "",
                "_duration": v.get("duration", ""),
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
        "favicon": face_url,
        "_mid": str(mid),
        "_favicon_proxy": build_signed_pic_url(f"{face_url}@64w_64h.webp") if face_url else "",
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


@app.route("/space/<mid>/atom")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("space_atom"))
async def space_atom_feed(mid):
    if not _is_valid_mid(mid):
        return Response("Invalid user ID", status=404, content_type="text/plain; charset=utf-8")
    try:
        uinfo, uvids, cache_ttl, cache_hit, degraded, stale = await _fetch_space_feed_data(mid)
    except Exception as e:
        print(f"[Space] Error fetching space atom feed for {mid}: {e}")
        return Response("Failed to fetch channel feed", status=502, content_type="text/plain; charset=utf-8")
    if not isinstance(uinfo, dict) or not isinstance(uvids, dict):
        return Response(
            "Unexpected response format from Bilibili API",
            status=502,
            content_type="text/plain; charset=utf-8",
        )

    site_url = appconf["site"]["site_url"]
    vlist = uvids.get("list", {}).get("vlist", [])
    is_degraded_response = (degraded and not vlist) or stale
    raw = _build_space_atom_xml(mid, uinfo, uvids, site_url)
    feed_headers = {"X-Degraded": "risk-control"} if is_degraded_response else {}
    if cache_ttl > 0:
        feed_headers["X-Cache"] = "STALE" if stale else ("HIT" if cache_hit else "MISS")
    return Response(raw, status=200, content_type="application/atom+xml; charset=utf-8", headers=feed_headers)


@app.route("/subscriptions")
@app.route("/subscriptions/")
@rate_limit(**RATE_LIMITS["normal"])
async def subscriptions_view():
    return await render_template_with_theme("subscriptions.html")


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


async def _enrich_author_articles_with_opus(u, uarticles: dict, pn: int, first_opus_res, article_ttl: int) -> None:
    """Attach opus_id to creator space articles and warm cv->opus cache entries."""
    articles = uarticles.get("articles") if isinstance(uarticles, dict) else None
    if not isinstance(articles, list) or not articles:
        return
    opus_items = []
    cur = first_opus_res
    if isinstance(cur, dict):
        opus_items.extend(cur.get("items") or [])
        for _ in range(1, min(pn, 5)):
            if not cur.get("has_more") or not cur.get("offset"):
                break
            try:
                cur = await u.get_opus_articles(offset=cur["offset"])
            except Exception:
                break
            if not isinstance(cur, dict):
                break
            opus_items.extend(cur.get("items") or [])

    title_to_opus = _unique_title_opus_map(opus_items)
    article_title_counts: dict[str, int] = {}
    for art in articles:
        if isinstance(art, dict):
            t = str(art.get("title") or "").strip()
            if t:
                article_title_counts[t] = article_title_counts.get(t, 0) + 1

    warm_tasks = []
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
                warm_tasks.append(cache_set(f"cv:opus:{art['id']}", {"opus_id": matched}, article_ttl))
    if warm_tasks:
        await asyncio.gather(*warm_tasks, return_exceptions=True)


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
    # Page-1 payload uses the base key; deeper pages get per-page keys.
    cache_ttl = cache_minutes("author_minutes") * 60
    use_cache = cache_ttl > 0
    cache_key = f"author:data:v2:{mid}" if pn == 1 else f"author:data:v2:{mid}:{pn}"
    cache_hit = False
    uinfo = uarticles = None
    if use_cache:
        data = await cache_get(cache_key, cache_ttl)
        if isinstance(data, dict):
            uinfo, uarticles = data.get("uinfo"), data.get("uarticles")
            cache_hit = isinstance(uinfo, dict) and bool(uinfo) and isinstance(uarticles, dict)
            if not cache_hit:
                uinfo = uarticles = None
    if not cache_hit:

        async def _load_author():
            if use_cache:
                cached = await cache_get(cache_key, cache_ttl)
                if isinstance(cached, dict):
                    cuinfo, cuarticles = cached.get("uinfo"), cached.get("uarticles")
                    if isinstance(cuinfo, dict) and bool(cuinfo) and isinstance(cuarticles, dict):
                        return cuinfo, cuarticles, True
            u = user.User(mid, credential=appcred)
            opus_coro = u.get_opus_articles() if pn <= 5 else asyncio.sleep(0, result=None)
            loaded_uinfo, loaded_uarticles, first_opus = await asyncio.gather(
                u.get_user_info(),
                u.get_articles(pn=pn, ps=20),
                opus_coro,
                return_exceptions=True,
            )
            if isinstance(loaded_uinfo, BaseException):
                raise loaded_uinfo
            if isinstance(loaded_uarticles, BaseException):
                raise loaded_uarticles
            article_ttl = cache_minutes("article_minutes") * 60
            await _enrich_author_articles_with_opus(u, loaded_uarticles, pn, first_opus, article_ttl)
            if use_cache and isinstance(loaded_uinfo, dict) and loaded_uinfo and isinstance(loaded_uarticles, dict):
                await cache_set(cache_key, {"uinfo": loaded_uinfo, "uarticles": loaded_uarticles}, cache_ttl)
            return loaded_uinfo, loaded_uarticles, False

        uinfo, uarticles, cache_hit = await _author_sf.do(f"{mid}:{pn}", _load_author)
    html = await render_template_with_theme("author.html", uinfo=uinfo, uarts=uarticles)
    if use_cache:
        return Response(
            html,
            status=200,
            content_type="text/html",
            headers={"X-Cache": "HIT" if cache_hit else "MISS"},
        )
    return html


async def _fetch_article_comments(arinfo: dict, cvid: str, is_opus: bool) -> tuple[dict, str, int, bool]:
    comment_oid = str(arinfo.get("comment_id") or cvid)
    default_type = (
        comment.CommentResourceType.DYNAMIC_DRAW.value if is_opus else comment.CommentResourceType.ARTICLE.value
    )
    comment_type = arinfo.get("comment_type") or default_type
    comments_closed = False
    raw = None
    try:
        raw = await comment.get_comments(comment_oid, comment_type, 1, comment.OrderType.LIKE, timeout=3.5)
    except Exception as exc:
        comments_closed = getattr(exc, "code", None) in comment.COMMENTS_CLOSED_CODES
    empty = {"page": {"count": 0}, "replies": [], "next_offset": "", "is_end": True}
    vcomments = raw if isinstance(raw, dict) else empty
    return vcomments, comment_oid, comment_type, comments_closed


async def _resolve_cv_opus_id(client, cvid: str, cookie_header: str) -> str | None:
    api_headers = {
        "User-Agent": CHROME_UA,
        "Referer": f"https://www.bilibili.com/read/cv{cvid}/",
        "Origin": "https://www.bilibili.com",
        "Cookie": cookie_header,
    }
    params: dict[str, object] = {"id": cvid, "gaia_source": "main_web", "web_location": "333.976"}
    try:
        mixin = await get_wbi_mixin_key()
        if mixin:
            params = enc_wbi(params, mixin)
    except Exception:
        params = {"id": cvid}
    target_url = f"https://api.bilibili.com/x/article/view?{urllib.parse.urlencode(params)}"

    saw_throttle = False
    for attempt in range(2):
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
                if api_json.get("code") in (-509, -352):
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


async def _get_mapped_opus_id(opus_map_key: str, cache_ttl: int) -> str | None:
    if cache_ttl <= 0:
        return None
    cached_opus = await cache_get(opus_map_key, cache_ttl)
    mapped_opus = cached_opus.get("opus_id") if isinstance(cached_opus, dict) else None
    if isinstance(mapped_opus, str) and mapped_opus.isdigit():
        return mapped_opus
    return None


async def _read_cached_article(cache_key: str, cache_ttl: int, resolved_opus_id: str | None) -> dict | None:
    if cache_ttl <= 0:
        return None
    data = await cache_get(cache_key, cache_ttl)
    if (
        isinstance(data, dict)
        and isinstance(data.get("arinfo"), dict)
        and data.get("arinfo")
        and isinstance(data.get("content"), str)
        and data.get("content")
        and "Failed to parse article content" not in data.get("content")
    ):
        return {
            "arinfo": data["arinfo"],
            "content": data["content"],
            "resolved_opus_id": resolved_opus_id,
            "cache_hit": True,
        }
    return None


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
) -> dict:
    resolved_opus_id = cvid if is_opus else None
    neg_key = f"{'opus' if is_opus else 'cv'}:{cvid}"
    if not is_opus:
        mapped_opus = await _get_mapped_opus_id(opus_map_key, cache_ttl)
        if mapped_opus is not None:
            if want_format is None:
                return {"redirect_opus_id": mapped_opus}
            resolved_opus_id = mapped_opus
            url = f"https://www.bilibili.com/opus/{mapped_opus}"

    if want_format is None and _article_neg_cache.get(neg_key) is not None:
        return {"error_status": 404}

    if use_cache:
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
    opus_lookup_done = False
    if not is_opus and not resolved_opus_id:
        opus_lookup_done = True
        dyn_id = await _resolve_cv_opus_id(client, cvid, scrape_headers["Cookie"])
        if dyn_id:
            if cache_ttl > 0:
                await cache_set(opus_map_key, {"opus_id": dyn_id}, cache_ttl)
            if want_format is None:
                return {"redirect_opus_id": dyn_id}
            resolved_opus_id = dyn_id
            url = f"https://www.bilibili.com/opus/{dyn_id}"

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
            try:
                parsed = article_to_html(body)
            except Exception as e:
                parsed = "<p>Failed to parse article content.</p>"
                last_error = f"Parse exception: {e}"
                print(f"[Article] Attempt {attempts_made}/{max_attempts} for {cid} parse failed: {e}")
            if want_format is not None or "Failed to parse article content" not in parsed:
                text, content = body, parsed
                if not is_opus:
                    if m_opus := re.search(r"/opus/(\d+)", str(getattr(req, "url", ""))):
                        resolved_opus_id = m_opus.group(1)
                        if cache_ttl > 0:
                            await cache_set(opus_map_key, {"opus_id": resolved_opus_id}, cache_ttl)
                        if want_format is None:
                            return {"redirect_opus_id": resolved_opus_id}
                break
            last_error = "Content module missing or unparseable"
            print(
                f"[Article] Attempt {attempts_made}/{max_attempts} for {cid} ({url}) stripped or unparseable content (length={len(body)})"
            )
            if not is_opus and not opus_lookup_done and "article-web-app" in body:
                opus_lookup_done = True
                dyn_id = await _resolve_cv_opus_id(client, cvid, scrape_headers["Cookie"])
                if dyn_id:
                    if cache_ttl > 0:
                        await cache_set(opus_map_key, {"opus_id": dyn_id}, cache_ttl)
                    if want_format is None:
                        return {"redirect_opus_id": dyn_id}
                    resolved_opus_id = dyn_id
                    url = f"https://www.bilibili.com/opus/{dyn_id}"
                    opus_req = await client.send(
                        client.build_request("GET", url, headers=scrape_headers),
                        follow_redirects=True,
                    )
                    opus_status, opus_body = opus_req.status_code, opus_req.text
                    await opus_req.aclose()
                    last_status = opus_status
                    if opus_status == 200:
                        try:
                            opus_parsed = article_to_html(opus_body)
                        except Exception as e:
                            opus_parsed = "<p>Failed to parse article content.</p>"
                            last_error = f"Parse exception: {e}"
                        if want_format is not None or "Failed to parse article content" not in opus_parsed:
                            text, content = opus_body, opus_parsed
                            break
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
            print(f"[Article] Attempt {attempts_made}/{max_attempts} for {cid} ({url}) network error: {e}")
        if attempt < max_attempts - 1:
            await asyncio.sleep(0.6 * (attempt + 1))

    if text is None and is_opus and want_format is None and last_status != 404:
        try:
            o = opus.Opus(int(cvid), credential=appcred)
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
            if want_format is None:
                _article_neg_cache.set(neg_key, 404)
            return {"error_status": 404}
        return {"error_status": 502}

    if want_format is not None:
        return {"export_text": text}

    try:
        if arinfo is None:
            arinfo = get_article_info(text, cid)
            try:
                if is_opus:
                    o = opus.Opus(int(cvid), credential=appcred)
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
                async with asyncio.timeout(2.5):
                    uinfo = await user.User(author_mid, credential=appcred).get_user_info()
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
            await cache_set(cache_key, {"arinfo": arinfo, "content": content}, cache_ttl)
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
        return {"error_status": 404, "parse_error": True}


@app.route("/opus/<cid>/", endpoint="opus_view_slash")
@app.route("/opus/<cid>", endpoint="opus_view")
@app.route("/read/mobile/<cid>/", endpoint="read_mobile_view_slash")
@app.route("/read/mobile/<cid>", endpoint="read_mobile_view")
@app.route("/read/<cid>/")
@app.route("/read/<cid>")
@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("article"))
async def read_view(cid):
    is_opus = request.path.lower().startswith("/opus/")
    if is_opus:
        if not (cid.isascii() and cid.isdigit()):
            return await render_template_with_theme(
                "error.html",
                status="Article not found",
                desc="Invalid opus ID",
                suggest="Please check the opus URL and try again.",
            ), 404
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
        if not (cvid.isascii() and cvid.isdigit()):
            return await render_template_with_theme(
                "error.html",
                status="Article not found",
                desc="Invalid article ID",
                suggest="Please check the article URL and try again.",
            ), 404
        url = f"https://www.bilibili.com/read/cv{cvid}/"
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
    use_cache = want_format is None and cache_ttl > 0
    cache_key = f"read:data:v2:{cid}:{'opus' if is_opus else 'cv'}"
    opus_map_key = f"cv:opus:{cvid}"
    resolved_opus_id = cvid if is_opus else None

    if not is_opus and want_format is None:
        mapped_opus = await _get_mapped_opus_id(opus_map_key, cache_ttl)
        if mapped_opus is not None:
            return redirect(url_for("opus_view", cid=mapped_opus))

    if want_format is None and _article_neg_cache.get(neg_key) is not None:
        return await render_template_with_theme(
            "error.html",
            status="Article not found",
            desc="Backend server sent an invalid response",
            suggest="The article you requested most likely does not exist. Please check your request.",
        ), 404

    outcome = await _read_cached_article(cache_key, cache_ttl, resolved_opus_id) if use_cache else None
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
        if getattr(appcred, "buvid3", None):
            cookie_parts["buvid3"] = appcred.buvid3
        if not cookie_parts.get("buvid3"):
            cookie_parts["buvid3"] = f"{str(uuid.uuid4()).upper()}infoc"
        scrape_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookie_parts.items())

        async def _run_scrape():
            return await _scrape_article_outcome(
                cid,
                cvid,
                url,
                is_opus,
                want_format,
                use_cache,
                cache_ttl,
                cache_key,
                opus_map_key,
                scrape_headers,
            )

        outcome = await _article_sf.do(neg_key, _run_scrape) if want_format is None else await _run_scrape()

    if "redirect_opus_id" in outcome:
        return redirect(url_for("opus_view", cid=outcome["redirect_opus_id"]))
    if "export_text" in outcome:
        try:
            exported = await article_to_any(outcome["export_text"], want_format)
        except ValueError:
            return await render_template_with_theme(
                "error.html",
                status="Invalid format",
                desc="Unsupported export format",
                suggest=None,
            ), 400
        if not exported:
            return await render_template_with_theme(
                "error.html",
                status="Server error",
                desc="Failed to export article",
                suggest=None,
            ), 502
        content_type, ext, _is_binary = get_pandoc_format_meta(want_format)
        response = Response(exported, content_type=content_type)
        response.headers["Content-Disposition"] = f'attachment; filename="article-{cvid}.{ext}"'
        response.headers["Content-Security-Policy"] = "sandbox"
        return response
    if "error_status" in outcome:
        err_status = outcome["error_status"]
        if outcome.get("parse_error"):
            return await render_template_with_theme(
                "error.html",
                status="Article not found",
                desc="Article does not exist or parse error",
                suggest="The article you requested most likely does not exist. Please check your request.",
            ), 404
        return await render_template_with_theme(
            "error.html",
            status="Article not found" if err_status == 404 else "Server error",
            desc="Backend server sent an invalid response",
            suggest="The article you requested most likely does not exist. Please check your request."
            if err_status == 404
            else None,
        ), err_status

    arinfo_out = dict(outcome["arinfo"])
    article_html = outcome["content"]
    cache_hit = outcome.get("cache_hit", False)
    if cache_hit:
        if isinstance(arinfo_out.get("covers"), list):
            arinfo_out["covers"] = [resign_pic_url(c) if isinstance(c, str) else c for c in arinfo_out["covers"]]
        article_html = resign_pic_urls_in_html(article_html)
    resolved_opus_id = outcome.get("resolved_opus_id")
    opus_id_out = (arinfo_out.get("opus_id") or resolved_opus_id) if cache_hit else resolved_opus_id
    vcomments, comment_oid, comment_type, comments_closed = await _fetch_article_comments(arinfo_out, cvid, is_opus)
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
    )
    if cache_hit:
        return Response(html, status=200, content_type="text/html", headers={"X-Cache": "HIT"})
    if use_cache:
        return Response(html, status=200, content_type="text/html", headers={"X-Cache": "MISS"})
    return html
