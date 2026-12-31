# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

# transformers.py

import html
import re
from urllib.parse import urlparse

from miku.core.coercion import parse_optional_int
from miku.core.dns_cache import ALLOWED_PROXY_DOMAINS, is_allowed_url_host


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


def format_optional_duration(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return ""
        if ":" in stripped:
            return stripped
        value = stripped
    try:
        seconds = int(value)
    except TypeError, ValueError:
        return ""
    if seconds <= 0:
        return ""
    return format_duration(seconds)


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


def _linkify_plain_segment(escaped_text: str, *, linkify_timestamps: bool = True) -> str:
    if linkify_timestamps:
        escaped_text = _linkify_timestamps(escaped_text)
    return _linkify_video_ids(escaped_text)


def format_description(raw_desc):
    """Escapes HTML and formats newlines into paragraphs/breaks."""
    if not isinstance(raw_desc, str) or not raw_desc:
        return ""
    normalized = raw_desc.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = re.split(r"\n\s*\n", normalized)
    formatted_paragraphs = []
    for p in paragraphs:
        if p.strip():
            safe_text = _render_plain_segment(p.strip(), linkify_timestamps=True)
            inner = safe_text.replace("\n", "<br>")
            formatted_paragraphs.append(f"<p>{inner}</p>")

    return "".join(formatted_paragraphs)


def transform_video_card(data):
    """Standardizes video objects for grid displays."""
    try:
        from miku.api.bvid import is_valid_vid

        # Search API uses 'bvid', timeline uses 'bvid', some use 'aid'
        bvid = None
        raw_bvid = data.get("bvid")
        if isinstance(raw_bvid, str):
            candidate = raw_bvid.strip()
            if is_valid_vid(candidate):
                bvid = candidate
        if not bvid:
            raw_id = data.get("id")
            if isinstance(raw_id, str):
                candidate = raw_id.strip()
                if is_valid_vid(candidate):
                    bvid = candidate
                else:
                    aid = parse_optional_int(candidate, min_value=1)
                    if aid is not None:
                        bvid = f"av{aid}"
            else:
                aid = parse_optional_int(raw_id, min_value=1)
                if aid is not None:
                    bvid = f"av{aid}"
        if not bvid:
            aid = parse_optional_int(data.get("aid"), min_value=1)
            if aid is None:
                return None
            bvid = f"av{aid}"

        owner = data.get("owner") if isinstance(data.get("owner"), dict) else {}
        stat = data.get("stat") if isinstance(data.get("stat"), dict) else {}

        return {
            "bvid": bvid,
            "title": strip_search_highlight(data.get("translated_title") or data.get("title", "")),
            "pic": data.get("pic", "") or data.get("cover", ""),
            "duration": format_duration(data.get("duration") or data.get("length")),
            "author": strip_search_highlight(owner.get("name") or data.get("author") or data.get("upname", "Unknown")),
            "author_id": owner.get("mid") or data.get("mid") or data.get("upmid", 0),
            "views": stat.get("view") or data.get("play") or 0,
            "danmaku": stat.get("danmaku") or data.get("video_review") or 0,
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


def transform_live_card(data):
    """Standardizes live room cards."""
    try:
        # Normalize keys
        room_id = parse_optional_int(data.get("roomid"), min_value=1)
        if room_id is None:
            room_id = parse_optional_int(data.get("room_id"), min_value=1)
        if room_id is None:
            return None
        title = strip_search_highlight(data.get("title", ""))
        pic = data.get("cover") or data.get("user_cover") or data.get("system_cover")
        uname = strip_search_highlight(data.get("uname") or data.get("name") or "")
        face = data.get("face") or data.get("uface")
        uid = data.get("uid") or data.get("mid")
        watched_show = data.get("watched_show") if isinstance(data.get("watched_show"), dict) else {}
        online = data.get("online") or watched_show.get("num") or 0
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
    raw_room_info = data.get("room_info")
    room_info = raw_room_info if isinstance(raw_room_info, dict) else {}
    raw_anchor_info = data.get("anchor_info")
    anchor_info = raw_anchor_info if isinstance(raw_anchor_info, dict) else {}
    raw_base_info = anchor_info.get("base_info")
    base_info = raw_base_info if isinstance(raw_base_info, dict) else {}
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
        pic = "https:" + pic[5:]
    if isinstance(face, str) and face.startswith("http:"):
        face = "https:" + face[5:]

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
        article_id = parse_optional_int(data.get("id"), min_value=1)
        if article_id is None:
            return None
        title = strip_search_highlight(data.get("title", ""))
        raw_images = data.get("image_urls")
        if isinstance(raw_images, str):
            stripped = raw_images.strip()
            image_urls = [stripped] if stripped else []
        elif isinstance(raw_images, (list, tuple)):
            image_urls = [img.strip() for img in raw_images if isinstance(img, str) and img.strip()]
        else:
            image_urls = []
        return {
            "id": article_id,
            "title": title,
            "image_urls": image_urls,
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
        mid = parse_optional_int(data.get("mid"), min_value=1)
        if mid is None:
            return None
        uname = strip_search_highlight(data.get("uname", ""))
        return {
            "mid": mid,
            "uname": uname,
            "upic": data.get("upic"),
            "usign": data.get("usign"),
            "level": data.get("level"),
            "fans": data.get("fans", 0),
            "videos": data.get("videos", 0),
        }
    except Exception:
        return None


def transform_bangumi_card(data):
    """Standardizes bangumi and film/TV search results."""
    try:
        season_id = parse_optional_int(data.get("season_id"), min_value=1)
        if season_id is None:
            return None
        title = strip_search_highlight(data.get("title", ""))
        org_title = strip_search_highlight(data.get("org_title", ""))
        styles = strip_search_highlight(data.get("styles", ""))
        areas = strip_search_highlight(data.get("areas", ""))
        index_show = strip_search_highlight(data.get("index_show", ""))
        season_type_name = strip_search_highlight(data.get("season_type_name", ""))
        desc = strip_search_highlight(data.get("desc", ""))
        media_score = data.get("media_score") if isinstance(data.get("media_score"), dict) else {}
        score = media_score.get("score")
        user_count = media_score.get("user_count") or 0
        cover = data.get("cover") or data.get("pic") or ""
        return {
            "season_id": season_id,
            "url": f"/bangumi/view/{season_id}",
            "title": title,
            "org_title": org_title,
            "cover": cover,
            "pic": cover,
            "styles": styles,
            "areas": areas,
            "index_show": index_show,
            "season_type_name": season_type_name,
            "desc": desc,
            "score": score,
            "user_count": user_count,
            "pubtime": data.get("pubtime") or 0,
            "ep_size": data.get("ep_size") or 0,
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
    host = is_allowed_url_host(url, ALLOWED_PROXY_DOMAINS)
    if host is None:
        return None
    try:
        parts = urlparse(url)
    except ValueError:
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
        if "@" in path:
            thumb = src
        else:
            thumb = sign_pic_target(full_target + thumb_suffix)
        pictures.append(
            {
                "src": src,
                "thumb": thumb,
                "width": parse_optional_int(entry.get("img_width"), min_value=1),
                "height": parse_optional_int(entry.get("img_height"), min_value=1),
                "is_gif": is_gif,
            }
        )
    return pictures


_REPLY_URL_RE = re.compile(r"https?://[^\s<>'\"()\[\]]+", re.IGNORECASE)
_URL_TRAILING_PUNCT = ".,;!?)]。，！？）】、；："


def _build_mention_map(members) -> dict[str, str]:
    if not isinstance(members, list):
        return {}
    mapping: dict[str, str] = {}
    for entry in members:
        if not isinstance(entry, dict):
            continue
        uname = entry.get("uname")
        mid = entry.get("mid")
        if not isinstance(uname, str) or not uname.strip() or isinstance(mid, bool) or mid is None:
            continue
        try:
            mid_int = int(mid)
        except TypeError, ValueError:
            continue
        if mid_int > 0:
            mapping.setdefault(uname.casefold(), str(mid_int))
    return mapping


def _rewrite_bilibili_url(raw_url: str) -> str | None:
    parsed = urlparse(raw_url)
    from miku.media.b23_resolver import clean_bilibili_url, is_bilibili_domain, rewrite_parsed_shortlink

    is_shortlink, shortlink_path = rewrite_parsed_shortlink(parsed)
    if is_shortlink:
        return shortlink_path

    if not is_bilibili_domain(parsed.hostname or ""):
        return None

    info = clean_bilibili_url(raw_url)
    local_path = info.get("local_path") if isinstance(info, dict) else ""
    if isinstance(local_path, str) and local_path.startswith("/") and not local_path.startswith("//"):
        return local_path
    return None


def _render_plain_segment(
    raw_text: str,
    *,
    linkify_timestamps: bool = True,
    mention_map: dict[str, str] | None = None,
    mention_re: re.Pattern | None = None,
) -> str:
    if not raw_text:
        return ""

    # Combine URL and @mention matching on raw text so URLs containing BV/av IDs or timestamps
    # are rewritten once and never double-wrapped, and all text is escaped before HTML insertion.
    if mention_re is not None:
        combined_re = re.compile(f"(?P<url>{_REPLY_URL_RE.pattern})|(?P<mention>{mention_re.pattern})", re.IGNORECASE)
    else:
        combined_re = re.compile(f"(?P<url>{_REPLY_URL_RE.pattern})", re.IGNORECASE)

    out: list[str] = []
    pos = 0
    for m in combined_re.finditer(raw_text):
        if m.start() > pos:
            out.append(
                _linkify_plain_segment(html.escape(raw_text[pos : m.start()]), linkify_timestamps=linkify_timestamps)
            )
        url_token = m.group("url")
        if url_token is not None:
            core = url_token.rstrip(_URL_TRAILING_PUNCT)
            trailing = url_token[len(core) :]
            local_path = _rewrite_bilibili_url(core) if core else None
            if local_path:
                href = html.escape(local_path, quote=True)
                label = html.escape(core)
                out.append(f'<a href="{href}" class="text-primary hover:underline break-all">{label}</a>')
            else:
                out.append(html.escape(core))
            if trailing:
                out.append(html.escape(trailing))
        else:
            mention_token = m.group("mention")
            uname = mention_token[1:] if mention_token.startswith("@") else mention_token
            mid = (mention_map.get(uname) or mention_map.get(uname.casefold())) if mention_map else None
            if mid:
                out.append(f'<a href="/space/{mid}" class="text-primary hover:underline">@{html.escape(uname)}</a>')
            else:
                out.append(html.escape(mention_token))
        pos = m.end()

    if pos < len(raw_text):
        out.append(_linkify_plain_segment(html.escape(raw_text[pos:]), linkify_timestamps=linkify_timestamps))
    return "".join(out)


def _compile_mention_re(mention_map: dict[str, str]) -> re.Pattern | None:
    if not mention_map:
        return None
    names = sorted(mention_map.keys(), key=len, reverse=True)
    escaped = "|".join(re.escape(name) for name in names)
    return re.compile(rf"(?<![A-Za-z0-9_])@(?:{escaped})")


def _render_reply_content_py(
    message,
    emote,
    *,
    linkify_timestamps: bool = True,
    mention_map: dict[str, str] | None = None,
):
    mention_re = _compile_mention_re(mention_map or {})

    def _replace(match):
        token = match.group(0)
        entry = emote.get(token)
        if not isinstance(entry, dict):
            return html.escape(token)
        raw = entry.get("webp_url") or entry.get("gif_url") or entry.get("url")
        src = _proxied_emote_src(raw)
        if not src:
            return html.escape(token)
        meta = entry.get("meta")
        try:
            size = int(meta.get("size", 1)) if isinstance(meta, dict) else 1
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
        out.append(
            _render_plain_segment(
                message[pos : m.start()],
                linkify_timestamps=linkify_timestamps,
                mention_map=mention_map,
                mention_re=mention_re,
            )
        )
        out.append(_replace(m))
        pos = m.end()
    out.append(
        _render_plain_segment(
            message[pos:],
            linkify_timestamps=linkify_timestamps,
            mention_map=mention_map,
            mention_re=mention_re,
        )
    )
    return "".join(out)


def render_reply_content(content, *, linkify_timestamps: bool = True):
    """Render a comment content dict to safe HTML with proxied emoji, mentions, and local links.

    Returns an escaped-text string with [...] emote placeholders replaced by
    same-origin <img> tags, @mentions linked to /space/<mid>, and recognized
    bilibili.com URLs rewritten to local routes. Unknown/blocked tokens stay
    as plain text.
    """
    if isinstance(content, str):
        return _render_plain_segment(content, linkify_timestamps=linkify_timestamps)
    if not isinstance(content, dict):
        return ""
    message = content.get("message") or ""
    if not isinstance(message, str):
        message = str(message)
    mention_map = _build_mention_map(content.get("members"))
    emote = content.get("emote")
    if not isinstance(emote, dict) or not emote:
        mention_re = _compile_mention_re(mention_map)
        return _render_plain_segment(
            message,
            linkify_timestamps=linkify_timestamps,
            mention_map=mention_map,
            mention_re=mention_re,
        )

    return _render_reply_content_py(
        message,
        emote,
        linkify_timestamps=linkify_timestamps,
        mention_map=mention_map,
    )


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
