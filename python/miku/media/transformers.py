# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

# transformers.py

import html
import re
from urllib.parse import urlparse


def format_duration(seconds):
    if not seconds:
        return "00:00"
    if isinstance(seconds, str) and ":" in seconds:
        return seconds
    try:
        seconds = int(seconds)
        m, s = divmod(seconds, 60)
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
    except Exception:
        return "00:00"


def strip_search_highlight(text):
    """Remove Bilibili search keyword highlight tags.

    The search API wraps matched keywords in ``<em class="keyword">…</em>``,
    with quote/attribute variants seen in the wild (single quotes, extra
    attrs). Exact-string replaces miss those and the raw tag leaks into
    cards (e.g. live search for 原神 showing ``<em class="keyword">原神</em>``).
    Strip any ``<em …>`` / ``</em>`` robustly; non-strings pass through as "".

    The search API also returns fields already HTML-entity-encoded
    (``&amp;``, ``&lt;``, ``&quot;``). Decode once here so Jinja2's autoescape
    encodes exactly once (otherwise users see a literal ``&lt;``); the output
    is plain text and must never be marked ``|safe``.
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return ""
    return html.unescape(re.sub(r"</?em[^>]*>", "", text))


_TIMESTAMP_RE = re.compile(r"(?<![:\d/])(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)(?![:\d])")
_VIDEO_ID_RE = re.compile(r"(?<![A-Za-z0-9_/])(BV[A-Za-z0-9]{10}|[aA][vV]\d{2,16})(?![A-Za-z0-9_])")


def _linkify_timestamps(escaped_text: str) -> str:
    def _replace(match):
        hours = int(match.group(1) or 0)
        minutes = int(match.group(2))
        secs = int(match.group(3))
        total_seconds = hours * 3600 + minutes * 60 + secs
        label = match.group(0)
        return (
            f'<button type="button" class="comment-timestamp text-primary hover:underline '
            f'cursor-pointer font-mono" data-seek="{total_seconds}">{label}</button>'
        )

    return _TIMESTAMP_RE.sub(_replace, escaped_text)


def _linkify_video_ids(escaped_text: str) -> str:
    def _replace(match):
        raw = match.group(1)
        target = raw if raw.startswith("BV") else raw.lower()
        return f'<a href="/video/{target}" class="text-primary hover:underline font-mono">{raw}</a>'

    return _VIDEO_ID_RE.sub(_replace, escaped_text)


def _linkify_plain_segment(escaped_text: str) -> str:
    return _linkify_video_ids(_linkify_timestamps(escaped_text))


def format_description(raw_desc):
    """Escapes HTML and formats newlines into paragraphs/breaks."""
    if not raw_desc:
        return ""
    normalized = raw_desc.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = re.split(r"\n\s*\n", normalized)
    formatted_paragraphs = []
    for p in paragraphs:
        if p.strip():
            safe_text = _linkify_plain_segment(html.escape(p.strip()))
            inner = safe_text.replace("\n", "<br>")
            formatted_paragraphs.append(f"<p>{inner}</p>")

    return "".join(formatted_paragraphs)


def transform_video_card(data):
    """Standardizes video objects for grid displays."""
    try:
        # Search API uses 'bvid', timeline uses 'bvid', some use 'aid'
        bvid = data.get("bvid") or data.get("id")
        if not bvid and "aid" in data:
            bvid = f"av{data['aid']}"
        if not bvid:
            return None

        return {
            "bvid": bvid,
            "title": strip_search_highlight(data.get("translated_title") or data.get("title", "")),
            "pic": data.get("pic", "") or data.get("cover", ""),
            "duration": format_duration(data.get("duration") or data.get("length")),
            "author": strip_search_highlight(
                data.get("owner", {}).get("name") or data.get("author") or data.get("upname", "Unknown")
            ),
            "author_id": data.get("owner", {}).get("mid") or data.get("mid") or data.get("upmid", 0),
            "views": data.get("stat", {}).get("view") or data.get("play") or 0,
            "danmaku": data.get("stat", {}).get("danmaku") or data.get("video_review") or 0,
            "published": data.get("pubdate") or data.get("created") or 0,
            # Category label (mirrors live cards' area_name) + raw tag list
            # from the video search API (`typename` e.g. 手机游戏, `tag` is a
            # comma-separated string e.g. "原神,二次元,...").
            "typename": strip_search_highlight(data.get("typename") or data.get("tname") or ""),
            "tags": [
                t for t in (strip_search_highlight(x.strip()) for x in str(data.get("tag") or "").split(",")) if t
            ],
        }
    except Exception:
        return None


def transform_user_info(uinfo):
    """Standardizes user profile data."""
    return {
        "mid": uinfo.get("mid"),
        "name": uinfo.get("name"),
        "face": uinfo.get("face"),
        "sign": uinfo.get("sign"),
        "level": uinfo.get("level"),
        "fans": uinfo.get("follower") or 0,
        "following": uinfo.get("following") or 0,
    }


def transform_video_detail(vinfo):
    """Standardizes detailed video metadata."""
    stat = vinfo.get("stat", {})
    return {
        "bvid": vinfo.get("bvid"),
        "title": vinfo.get("title"),
        "desc": vinfo.get("desc"),
        "pic": vinfo.get("pic"),
        "pubdate": vinfo.get("pubdate"),
        "author": vinfo.get("owner", {}).get("name"),
        "author_id": vinfo.get("owner", {}).get("mid"),
        "author_face": vinfo.get("owner", {}).get("face"),
        "views": stat.get("view", 0),
        "likes": stat.get("like", 0),
        "coins": stat.get("coin", 0),
        "favorites": stat.get("favorite", 0),
        "shares": stat.get("share", 0),
        "danmaku_count": stat.get("danmaku", 0),
    }


def transform_live_card(data):
    """Standardizes live room cards."""
    try:
        # Normalize keys
        room_id = data.get("roomid") or data.get("room_id")
        title = strip_search_highlight(data.get("title", ""))
        pic = data.get("cover") or data.get("user_cover") or data.get("system_cover")
        uname = strip_search_highlight(data.get("uname") or data.get("name") or "")
        face = data.get("face") or data.get("uface")
        uid = data.get("uid") or data.get("mid")
        online = data.get("online") or data.get("watched_show", {}).get("num") or 0
        area_name = strip_search_highlight(data.get("area_name") or data.get("cate_name") or "")

        return {
            "bvid": room_id,  # Compatibility with home.html
            "room_id": room_id,
            "title": title,
            "pic": pic,
            "uname": uname,
            "author": uname,  # Compatibility with home.html
            "author_id": uid,  # Compatibility with home.html
            "online": online,
            "views": online,  # Compatibility with home.html
            "area_name": area_name,
            "face": face,
            "uid": uid,
            "duration": "LIVE",
            "published": 0,
        }
    except Exception:
        return None


def transform_live_room(data):
    """Standardizes detailed live room info."""
    # Supports both getInfoByRoom (room_info/anchor_info) and the
    # getRoomBaseInfo fallback (flat by_room_ids entry — PipePipe 1e330b87).
    if not isinstance(data, dict):
        data = {}
    room_info = data.get("room_info", {}) or {}
    anchor_info = data.get("anchor_info", {}) or {}
    base_info = anchor_info.get("base_info", {}) or {}
    if not room_info and ("room_id" in data or "title" in data):
        room_info = data

    raw_desc = room_info.get("description", "") or ""

    face = base_info.get("face") or data.get("face") or room_info.get("face") or ""
    # live_start_time / live_time may be None (offline room), 0, or a
    # numeric string — normalize to int/None so the `date` filter never 500s.
    _raw_start = room_info.get("live_start_time") or room_info.get("live_time")
    try:
        start_time = int(_raw_start) if _raw_start else None
    except ValueError, TypeError:
        start_time = None
    pic = room_info.get("cover") or room_info.get("cover_from_user") or data.get("cover") or ""
    if isinstance(pic, str) and pic.startswith("http:"):
        pic = "https:" + pic[4:]
    if isinstance(face, str) and face.startswith("http:"):
        face = "https:" + face[4:]

    return {
        "room_id": room_info.get("room_id"),
        "title": room_info.get("title"),
        "pic": pic,
        "online": room_info.get("online"),
        "description": raw_desc,
        "area_name": room_info.get("area_name"),
        "parent_area_name": room_info.get("parent_area_name"),
        "live_status": room_info.get("live_status"),  # 1: Live, 0: Offline
        "start_time": start_time,
        "uname": base_info.get("uname") or room_info.get("uname"),
        "face": face,
        "uid": room_info.get("uid"),
    }


def transform_article_card(data):
    """Standardizes article objects for grid displays."""
    try:
        title = strip_search_highlight(data.get("title", ""))
        return {
            "id": data.get("id"),
            "title": title,
            "image_urls": data.get("image_urls", []),
            "mid": data.get("mid"),
            "author": data.get("author"),
            "pub_time": data.get("pub_time"),
            "view": data.get("view", 0),
        }
    except Exception:
        return None


def transform_user_card(data):
    """Standardizes user search results."""
    try:
        uname = strip_search_highlight(data.get("uname", ""))
        return {
            "mid": data.get("mid"),
            "uname": uname,
            "upic": data.get("upic"),
            "usign": data.get("usign"),
            "level": data.get("level"),
            "fans": data.get("fans", 0),
            "videos": data.get("videos", 0),
        }
    except Exception:
        return None


# Reply emoji (Bilibili comment emotes) — safe server-side renderer.
#
# Bilibili's web client (seed/jinkela/commentpc/bili-comments.js) tokenizes
# content.message on [...] placeholders and replaces exact matches from
# content.emote with <img src=webp_url||gif_url||url>. All image hosts are
# *.hdslb.com, so the existing /proxy/pic/ route proxies them with zero
# client contact to Bilibili (and same-origin satisfies CSP img-src 'self').
#
# Privacy/safety rules (no tracking or injection from upstream data):
# - message text is HTML-escaped first; only our own <img> tags are emitted.
# - upstream URLs are re-validated against the proxy domain allowlist (mirror
#   of proxy.is_safe_proxy_url, syntactic only — no DNS here) and rewritten
#   to same-origin /proxy/pic/<host><path>; query/fragment are DROPPED so
#   tracking params never reach the CDN fetch nor the client.
# - size-2 sticker data-* attrs (emoji-jump-url etc.) are deliberately NOT
#   rendered: our frontend has no consumer, and jump_url is arbitrary upstream.
# - styles are fixed constants; alt text is escaped; no inline JS anywhere.
_REPLY_EMOTE_DOMAINS = (
    ".hdslb.com",
    ".biliimg.com",
    ".bilivideo.com",
    ".bilivideo.cn",
    ".bilibili.com",
    ".acgvideo.com",
    ".akamaized.net",
)

_REPLY_EMOTE_SIZE1_STYLE = "display:inline-block;width:1.4em;height:1.4em;vertical-align:text-bottom;"
_REPLY_EMOTE_SIZE2_STYLE = "display:inline-block;width:50px;height:50px;vertical-align:middle;"

# Linear, bracket-balanced token scan (mirrors the [...] tokenizer upstream).
_REPLY_EMOTE_TOKEN_RE = re.compile(r"\[[^\[\]\n\r]{1,50}\]")


_REPLY_PIC_MAX_COUNT = 9
_REPLY_PIC_SINGLE_SUFFIX = "@480w.webp"
_REPLY_PIC_GRID_SUFFIX = "@240w_240h_1c.webp"


def _parse_reply_media_target(raw_url):
    if not raw_url or not isinstance(raw_url, str):
        return None
    url = raw_url.strip()
    if url.startswith("//"):
        url = "https:" + url
    try:
        parts = urlparse(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    if not host or not any(host == d.lstrip(".") or host.endswith(d) for d in _REPLY_EMOTE_DOMAINS):
        return None
    path = parts.path or "/"
    if re.search(r"[\s\"'<>\\^`{|}]", path):
        return None
    if ".." in path.split("/"):
        return None
    return host, path


def _proxied_emote_src(raw_url):
    parsed = _parse_reply_media_target(raw_url)
    if not parsed:
        return None
    from miku.core.url_signing import sign_pic_target

    host, path = parsed
    return sign_pic_target(host + path)


def _positive_int(value):
    if isinstance(value, bool):
        return None
    try:
        num = int(value)
    except TypeError, ValueError:
        return None
    return num if num > 0 else None


def extract_reply_pictures(content):
    if not isinstance(content, dict):
        return []
    raw_pictures = content.get("pictures")
    if not isinstance(raw_pictures, list) or not raw_pictures:
        return []

    parsed_entries = []
    for entry in raw_pictures:
        if len(parsed_entries) >= _REPLY_PIC_MAX_COUNT:
            break
        if not isinstance(entry, dict):
            continue
        parsed = _parse_reply_media_target(entry.get("img_src"))
        if not parsed:
            continue
        parsed_entries.append((entry, parsed[0], parsed[1]))

    if not parsed_entries:
        return []

    from miku.core.url_signing import sign_pic_target

    is_multi = len(parsed_entries) > 1
    thumb_suffix = _REPLY_PIC_GRID_SUFFIX if is_multi else _REPLY_PIC_SINGLE_SUFFIX
    pictures = []
    for entry, host, path in parsed_entries:
        full_target = host + path
        src = sign_pic_target(full_target)
        is_gif = path.lower().endswith(".gif") or bool(entry.get("play_gif_thumbnail"))
        if is_gif or "@" in path:
            thumb = src
        else:
            thumb = sign_pic_target(full_target + thumb_suffix)
        pictures.append(
            {
                "src": src,
                "thumb": thumb,
                "width": _positive_int(entry.get("img_width")),
                "height": _positive_int(entry.get("img_height")),
                "is_gif": is_gif,
            }
        )
    return pictures


def _render_reply_content_py(message, emote):
    def _replace(match):
        token = match.group(0)
        entry = emote.get(token)
        if not isinstance(entry, dict):
            return html.escape(token)
        raw = entry.get("webp_url") or entry.get("gif_url") or entry.get("url")
        src = _proxied_emote_src(raw)
        if not src:
            return html.escape(token)
        try:
            size = int((entry.get("meta") or {}).get("size", 1))
        except TypeError, ValueError:
            size = 1
        style = _REPLY_EMOTE_SIZE2_STYLE if size == 2 else _REPLY_EMOTE_SIZE1_STYLE
        escaped_src = html.escape(src, quote=True)
        alt = html.escape(token, quote=True)
        return f'<img src="{escaped_src}" alt="{alt}" loading="lazy" style="{style}">'

    # Match tokens against the RAW message: substituting on the escaped
    # string would double-escape fallback tokens and miss emote keys
    # containing &<>"'. Each plain segment / fallback is escaped exactly once.
    out = []
    pos = 0
    for m in _REPLY_EMOTE_TOKEN_RE.finditer(message):
        out.append(_linkify_plain_segment(html.escape(message[pos : m.start()])))
        out.append(_replace(m))
        pos = m.end()
    out.append(_linkify_plain_segment(html.escape(message[pos:])))
    return "".join(out)


def render_reply_content(content):
    """Render a comment content dict to safe HTML with proxied emoji.

    Returns an escaped-text string with [...] emote placeholders replaced by
    same-origin <img> tags. Unknown/blocked placeholders stay as plain text.
    """
    if isinstance(content, str):
        return _linkify_plain_segment(html.escape(content))
    if not isinstance(content, dict):
        return ""
    message = content.get("message") or ""
    if not isinstance(message, str):
        message = str(message)
    emote = content.get("emote")
    if not isinstance(emote, dict) or not emote:
        return _linkify_plain_segment(html.escape(message))

    return _render_reply_content_py(message, emote)


_UGC_SEASON_BVID_RE = re.compile(r"^BV[A-Za-z0-9]+$")


def extract_ugc_season(vinfo):
    if not isinstance(vinfo, dict):
        return None
    season = vinfo.get("ugc_season")
    if not isinstance(season, dict):
        return None
    raw_sections = season.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        return None

    sections = []
    flat_bvids = []
    for sec in raw_sections:
        if not isinstance(sec, dict):
            continue
        raw_eps = sec.get("episodes")
        if not isinstance(raw_eps, list) or not raw_eps:
            continue
        episodes = []
        for ep in raw_eps:
            if not isinstance(ep, dict):
                continue
            bvid = ep.get("bvid")
            if not isinstance(bvid, str) or not _UGC_SEASON_BVID_RE.fullmatch(bvid):
                continue
            arc = ep.get("arc") if isinstance(ep.get("arc"), dict) else {}
            pic = arc.get("pic") or ep.get("pic") or ""
            if isinstance(pic, str) and pic.startswith("http:"):
                pic = "https:" + pic[5:]
            page = ep.get("page") if isinstance(ep.get("page"), dict) else {}
            duration = arc.get("duration") if arc.get("duration") is not None else page.get("duration")
            if duration is None:
                duration = ep.get("duration", 0)
            episodes.append(
                {
                    "bvid": bvid,
                    "title": ep.get("title") or arc.get("title") or bvid,
                    "pic": pic if isinstance(pic, str) else "",
                    "duration": duration or 0,
                }
            )
            flat_bvids.append(bvid)
        if episodes:
            sections.append({"title": sec.get("title") or "", "episodes": episodes})

    if not sections:
        return None

    current_bvid = vinfo.get("bvid")
    prev_bvid = None
    next_bvid = None
    if isinstance(current_bvid, str) and current_bvid in flat_bvids:
        idx = flat_bvids.index(current_bvid)
        if idx > 0:
            prev_bvid = flat_bvids[idx - 1]
        if idx + 1 < len(flat_bvids):
            next_bvid = flat_bvids[idx + 1]

    return {
        "title": season.get("title") or "",
        "ep_count": len(flat_bvids),
        "sections": sections,
        "prev_bvid": prev_bvid,
        "next_bvid": next_bvid,
    }
