# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Bilibili extra apis"""

import asyncio
import html as html_lib
import json
import re
import weakref
from urllib.parse import parse_qs, urlencode, urlparse

from bs4 import BeautifulSoup

from miku.core.url_signing import sign_pic_target
from miku.media.b23_resolver import (
    clean_bilibili_url,
    is_bilibili_domain,
    rewrite_parsed_shortlink,
    strip_bilibili_tracking_params,
)
from miku.ui.sanitizer import sanitize_html

_SAFE_COLOR_RE = re.compile(r"^(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,24})$")
_CSS_VAR_FALLBACK_RE = re.compile(r"^var\(\s*--[a-zA-Z0-9_-]+\s*,\s*([^)]+?)\s*\)$")
_SAFE_LANG_RE = re.compile(r"^[a-zA-Z0-9_+-]+$")
_PANDOC_TIMEOUT = 30.0
_pandoc_semaphores: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]] = (
    weakref.WeakKeyDictionary()
)


def _get_pandoc_semaphore() -> asyncio.Semaphore:
    from miku.state import appconf

    render_conf = appconf.get("render") if isinstance(appconf, dict) else None
    raw_limit = render_conf.get("pandoc_max_concurrent", 2) if isinstance(render_conf, dict) else 2
    try:
        limit = max(1, int(raw_limit))
    except TypeError, ValueError:
        limit = 2
    loop = asyncio.get_running_loop()
    entry = _pandoc_semaphores.get(loop)
    if entry is None or entry[0] != limit:
        sem = asyncio.Semaphore(limit)
        _pandoc_semaphores[loop] = (limit, sem)
        return sem
    return entry[1]


def _rewrite_bilibili_link(raw_url: str) -> str | None:
    """Rewrite bilibili.com links to tracking-free local paths while preserving fragments."""
    if not raw_url:
        return raw_url
    url_str = str(raw_url).strip()
    if not url_str:
        return raw_url
    candidate = f"https:{url_str}" if url_str.startswith("//") else url_str
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return raw_url
    is_shortlink, shortlink_path = rewrite_parsed_shortlink(parsed)
    if is_shortlink:
        return shortlink_path
    if not is_bilibili_domain(parsed.hostname or ""):
        return raw_url

    cleaned = clean_bilibili_url(candidate)
    res_type = cleaned.get("type") or "unknown"
    local_path = cleaned.get("local_path") or ""
    if res_type != "unknown" and local_path:
        rewritten = local_path
        clean_qs = strip_bilibili_tracking_params(parsed.query, resource_type=res_type)
        if clean_qs and res_type == "video" and ":" in local_path:
            q_dict = parse_qs(clean_qs, keep_blank_values=False)
            q_dict.pop("p", None)
            clean_qs = urlencode(q_dict, doseq=True)
    else:
        normalized_path = "/" + (parsed.path or "").lstrip("/\\")
        rewritten = normalized_path
        clean_qs = strip_bilibili_tracking_params(parsed.query, path=normalized_path)

    if clean_qs:
        rewritten = f"{rewritten}?{clean_qs}"
    if parsed.fragment:
        rewritten = f"{rewritten}#{parsed.fragment}"
    return rewritten


def _normalize_safe_color(raw_color):
    """Extract and validate a safe CSS color (supporting ``var(--x, #HEX)``)."""
    if not raw_color:
        return None
    color_str = str(raw_color).strip()
    var_match = _CSS_VAR_FALLBACK_RE.fullmatch(color_str)
    if var_match:
        color_str = var_match.group(1).strip()
    if not color_str.startswith("#") and re.fullmatch(r"[0-9a-fA-F]{6}|[0-9a-fA-F]{8}", color_str):
        color_str = f"#{color_str}"
    if _SAFE_COLOR_RE.fullmatch(color_str):
        return color_str
    return None


def _is_divider_pic(width, height):
    """Return True when an image's dimensions match a decorative divider strip."""
    return 0 < height <= 64 and 0 < width <= 400


def _to_int(value, default=0):
    """Coerce a value to int without raising (Bilibili sometimes sends numeric
    fields as strings, e.g. ``pub_ts`` on opus pages)."""
    if value is None:
        return default
    try:
        return int(value)
    except TypeError, ValueError:
        return default


def _proxied_pic_url(raw_url):
    """Rewrite an upstream image URL to the local ``/proxy/pic/`` path.

    Returns None when the value is not a valid absolute http(s) URL, so
    callers skip the node instead of raising IndexError on unexpected
    upstream shapes (old code assumed ``scheme://host`` via split).
    """
    if not raw_url or not isinstance(raw_url, str):
        return None
    normalized = "https:" + raw_url if raw_url.startswith("//") else raw_url
    try:
        parts = urlparse(normalized)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    proxied = parts.hostname + (parts.path or "/")
    if parts.query:
        proxied += "?" + parts.query
    return sign_pic_target(proxied)


def merge_opus_modules_info(arinfo, modules):
    """Populate article metadata fields from Opus module entries."""
    arinfo.setdefault("covers", [])
    arinfo.setdefault("tags", [])
    arinfo.setdefault("copyright", {})
    arinfo.setdefault("title", "")
    arinfo.setdefault("publish_time", 0)
    arinfo.setdefault("author", {})
    arinfo.setdefault("stats", {"view": 0, "like": 0, "coin": 0, "favorite": 0, "share": 0})
    for module in modules or []:
        if not isinstance(module, dict):
            continue
        m_type = module.get("module_type")

        if m_type == "MODULE_TYPE_TOP" or module.get("module_top"):
            top = module.get("module_top") or {}
            album = (top.get("display") or {}).get("album") or {}
            for pic in album.get("pics") or []:
                proxied = _proxied_pic_url(pic.get("url") if isinstance(pic, dict) else None)
                if proxied and proxied not in arinfo["covers"]:
                    arinfo["covers"].append(proxied)

        elif m_type == "MODULE_TYPE_TITLE" or module.get("module_title"):
            title_obj = module.get("module_title") or {}
            if not arinfo["title"] and title_obj.get("text"):
                arinfo["title"] = title_obj.get("text", "")
            for tag_item in title_obj.get("tags") or []:
                tag_name = tag_item.get("name") if isinstance(tag_item, dict) else str(tag_item or "")
                tag_name = str(tag_name or "").strip()
                if tag_name and tag_name not in arinfo["tags"]:
                    arinfo["tags"].append(tag_name)

        elif m_type == "MODULE_TYPE_AUTHOR" or module.get("module_author"):
            author = module.get("module_author") or {}
            if not arinfo["author"].get("mid"):
                arinfo["author"]["mid"] = author.get("mid")
            if not arinfo["author"].get("name"):
                arinfo["author"]["name"] = author.get("name")
            if not arinfo["author"].get("face"):
                arinfo["author"]["face"] = author.get("face")
            if isinstance(author.get("pendant"), dict) and "pendant" not in arinfo["author"]:
                arinfo["author"]["pendant"] = author.get("pendant")
            if isinstance(author.get("vip"), dict) and "vip" not in arinfo["author"]:
                arinfo["author"]["vip"] = author.get("vip")
            if isinstance(author.get("level_info"), dict) and "level_info" not in arinfo["author"]:
                arinfo["author"]["level_info"] = author.get("level_info")
            if not arinfo["publish_time"]:
                arinfo["publish_time"] = author.get("pub_ts", 0)

        elif m_type == "MODULE_TYPE_EXTEND" or module.get("module_extend"):
            extend = module.get("module_extend") or {}
            for item in extend.get("items") or []:
                tag_text = str(item.get("text") or "").strip() if isinstance(item, dict) else ""
                if tag_text and tag_text not in arinfo["tags"]:
                    arinfo["tags"].append(tag_text)

        elif m_type == "MODULE_TYPE_TOPIC" or module.get("module_topic"):
            topic = module.get("module_topic") or {}
            topic_name = str(topic.get("name") or "").strip()
            if topic_name and topic_name not in arinfo["tags"]:
                arinfo["tags"].append(topic_name)

        elif m_type == "MODULE_TYPE_COPYRIGHT" or module.get("module_copyright"):
            if not arinfo["copyright"]:
                cpr = module.get("module_copyright") or {}
                left_text = str(cpr.get("left_text") or cpr.get("text") or "").strip()
                right_text = str(cpr.get("right_text") or "").strip()
                if left_text or right_text:
                    arinfo["copyright"] = {"left_text": left_text, "right_text": right_text}

        elif m_type == "MODULE_TYPE_STAT" or module.get("module_stat"):
            raw_stat = module.get("module_stat")
            stat = raw_stat if isinstance(raw_stat, dict) else {}
            for src_key, dst_key in (
                ("like", "like"),
                ("coin", "coin"),
                ("favorite", "favorite"),
                ("forward", "share"),
            ):
                entry = stat.get(src_key)
                if isinstance(entry, dict):
                    arinfo["stats"][dst_key] = entry.get("count", arinfo["stats"][dst_key])
            view_entry = stat.get("view")
            if isinstance(view_entry, dict):
                arinfo["stats"]["view"] = view_entry.get("count", arinfo["stats"]["view"])


def merge_article_viewinfo(arinfo, api_info):
    """Merge supplementary fields from Bilibili's article viewinfo API."""
    if not isinstance(api_info, dict):
        return
    arinfo.setdefault("covers", [])
    if api_info.get("stats"):
        arinfo["stats"].update(api_info["stats"])
    if api_info.get("title") and not arinfo.get("title"):
        arinfo["title"] = api_info["title"]
    if not arinfo["covers"]:
        cover_candidates = []
        if isinstance(api_info.get("image_urls"), list):
            cover_candidates.extend(api_info["image_urls"][:1])
        cover_candidates.append(api_info.get("banner_url"))
        for raw_cover in cover_candidates:
            proxied = _proxied_pic_url(raw_cover)
            if proxied and proxied not in arinfo["covers"]:
                arinfo["covers"].append(proxied)
                break


def opus_detail_to_arinfo(detail):
    """Build normalized article info dict from an Opus detail or item payload."""
    arinfo = {
        "title": "",
        "author": {"mid": 0, "face": "", "name": ""},
        "publish_time": 0,
        "stats": {"view": 0, "like": 0, "coin": 0, "favorite": 0, "share": 0},
        "covers": [],
        "tags": [],
        "copyright": {},
    }
    if not isinstance(detail, dict):
        return arinfo

    modules = detail.get("modules", [])
    if not modules and isinstance(detail.get("item"), dict):
        modules = detail["item"].get("modules", [])

    merge_opus_modules_info(arinfo, modules)

    basic = detail.get("basic")
    if not isinstance(basic, dict) and isinstance(detail.get("item"), dict):
        basic = detail["item"].get("basic")
    if isinstance(basic, dict):
        if not arinfo["title"] and basic.get("title"):
            arinfo["title"] = str(basic.get("title", "")).replace(" - 哔哩哔哩", "")
        if not arinfo["author"]["mid"] and basic.get("uid"):
            arinfo["author"]["mid"] = basic.get("uid", 0)
        if not arinfo["stats"]["view"] and basic.get("view_count"):
            arinfo["stats"]["view"] = basic.get("view_count", 0)
        cid_str = basic.get("comment_id_str")
        ctype = basic.get("comment_type")
        if cid_str:
            arinfo["comment_id"] = str(cid_str)
        if ctype is not None:
            arinfo["comment_type"] = _to_int(ctype)

    arinfo["publish_time"] = _to_int(arinfo["publish_time"])
    arinfo["author"]["mid"] = _to_int(arinfo["author"]["mid"])
    for _k in arinfo["stats"]:
        arinfo["stats"][_k] = _to_int(arinfo["stats"][_k])
    return arinfo


_INITIAL_STATE_ASSIGN_RE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*")


def _extract_initial_state(article_text):
    if not isinstance(article_text, str):
        return None
    match = _INITIAL_STATE_ASSIGN_RE.search(article_text)
    if not match:
        return None
    start = match.end()
    if start >= len(article_text) or article_text[start] != "{":
        return None
    try:
        state, _ = json.JSONDecoder().raw_decode(article_text, start)
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


def get_article_info(article_text):
    """Extract article info from INITIAL_STATE in HTML."""
    state = _extract_initial_state(article_text)
    if state is not None:
        detail = state.get("detail")
        return opus_detail_to_arinfo(detail if isinstance(detail, dict) else {})
    return opus_detail_to_arinfo({})


"""Format the result returned by cv link."""


def opus_modules_to_html(modules):
    """Render sanitized HTML from Opus ``MODULE_TYPE_CONTENT`` module list."""
    content_html = ""
    for module in modules or []:
        if not isinstance(module, dict):
            continue
        if module.get("module_type") == "MODULE_TYPE_CONTENT" or module.get("module_content"):
            module_content = module.get("module_content")
            raw_paragraphs = module_content.get("paragraphs") if isinstance(module_content, dict) else None
            paragraphs = raw_paragraphs if isinstance(raw_paragraphs, list) else []
            for p in paragraphs:
                if not isinstance(p, dict):
                    continue
                p_type = p.get("para_type")
                if p_type == 1:
                    text_obj = p.get("text")
                    raw_nodes = text_obj.get("nodes") if isinstance(text_obj, dict) else None
                    text_nodes = raw_nodes if isinstance(raw_nodes, list) else []
                    p_content = ""
                    for node in text_nodes:
                        if not isinstance(node, dict):
                            continue
                        text_html = ""
                        url = None
                        is_bold = False
                        is_italic = False
                        is_underline = False
                        is_strikethrough = False
                        color = None

                        rich = node.get("rich")
                        word = node.get("word")
                        if isinstance(rich, dict) and rich:
                            raw_text = str(rich.get("text") or "")
                            url = rich.get("jump_url")
                            rich_style = rich.get("style") if isinstance(rich.get("style"), dict) else {}
                            color = rich.get("color") or rich_style.get("color")
                            emoji = rich.get("emoji")
                            if isinstance(emoji, dict) and emoji:
                                emoji_url = emoji.get("icon_url")
                                proxied_emoji = _proxied_pic_url(emoji_url)
                                if proxied_emoji:
                                    emoji_style = (
                                        "width: 1.2em; height: 1.2em; display: inline-block; vertical-align: middle;"
                                    )
                                    text_html = (
                                        f'<img src="{html_lib.escape(proxied_emoji, quote=True)}" '
                                        f'style="{emoji_style}" '
                                        f'alt="{html_lib.escape(raw_text, quote=True)}">'
                                    )
                                else:
                                    text_html = html_lib.escape(raw_text, quote=True)
                            else:
                                text_html = html_lib.escape(raw_text, quote=True)
                        elif isinstance(word, dict) and word:
                            text_html = html_lib.escape(str(word.get("words") or ""), quote=True)
                            style_obj = word.get("style") if isinstance(word.get("style"), dict) else {}
                            is_bold = bool(style_obj.get("bold") or word.get("bold"))
                            is_italic = bool(style_obj.get("italic") or word.get("italic"))
                            is_underline = bool(style_obj.get("underline") or word.get("underline"))
                            is_strikethrough = bool(style_obj.get("strikethrough") or word.get("strikethrough"))
                            color = word.get("color") or style_obj.get("color")
                            if node.get("type") == "TEXT_NODE_TYPE_HYPERLINK" and not url:
                                link = node.get("link")
                                url = link.get("url") if isinstance(link, dict) else None

                        safe_color = _normalize_safe_color(color)
                        if safe_color:
                            text_html = (
                                f'<span style="color: {html_lib.escape(safe_color, quote=True)};">{text_html}</span>'
                            )
                        if is_bold:
                            text_html = f"<strong>{text_html}</strong>"
                        if is_italic:
                            text_html = f"<em>{text_html}</em>"
                        if is_underline:
                            text_html = f"<u>{text_html}</u>"
                        if is_strikethrough:
                            text_html = f"<del>{text_html}</del>"

                        if url:
                            rewritten_url = _rewrite_bilibili_link(str(url))
                            if rewritten_url:
                                text_html = f'<a href="{html_lib.escape(rewritten_url, quote=True)}">{text_html}</a>'

                        p_content += text_html

                    align_style = ""
                    align = p.get("align")
                    if align is None and isinstance(p.get("format"), dict):
                        align = p["format"].get("align")
                    if align == 1:
                        align_style = ' style="text-align: center;"'
                    elif align == 2:
                        align_style = ' style="text-align: right;"'

                    if p_content.strip():
                        content_html += f"<p{align_style}>{p_content}</p>"
                    else:
                        content_html += f"<p{align_style}><br></p>"
                elif p_type == 2:
                    pic_obj = p.get("pic")
                    raw_pics = pic_obj.get("pics") if isinstance(pic_obj, dict) else None
                    pics = raw_pics if isinstance(raw_pics, list) else []
                    for pic in pics:
                        if not isinstance(pic, dict):
                            continue
                        proxied_url = _proxied_pic_url(pic.get("url"))
                        if proxied_url:
                            w = _to_int(pic.get("width"))
                            h = _to_int(pic.get("height"))
                            img_class = "mx-auto" if _is_divider_pic(w, h) else "mx-auto rounded-xl"
                            size_attrs = f' width="{w}" height="{h}"' if w > 0 and h > 0 else ""
                            img_html = (
                                f'<img src="{html_lib.escape(proxied_url, quote=True)}"'
                                f'{size_attrs} class="{img_class}">'
                            )
                            content_html += f'<figure style="text-align: center;">{img_html}</figure>'
                elif p_type == 7:
                    raw_code = p.get("code")
                    code = raw_code if isinstance(raw_code, dict) else {}
                    raw_lang = str(code.get("lang") or "").replace("language-", "").strip()
                    lang = raw_lang if _SAFE_LANG_RE.fullmatch(raw_lang) else "text"
                    content = html_lib.escape(str(code.get("content") or ""), quote=True)
                    content_html += (
                        f'<pre><code class="language-{html_lib.escape(lang, quote=True)}">{content}</code></pre>'
                    )
    if content_html:
        return sanitize_html(f'<div id="main-article">{content_html}</div>')
    return ""


def article_to_html(article_text):
    article_soup = BeautifulSoup(article_text, features="lxml")
    article_body = article_soup.find("div", id="read-article-holder")

    if not article_body:
        state = _extract_initial_state(article_text)
        if state is not None:
            try:
                detail = state.get("detail")
                if isinstance(detail, dict):
                    modules = detail.get("modules")
                    if not isinstance(modules, list) or not modules:
                        item = detail.get("item")
                        modules = item.get("modules") if isinstance(item, dict) else []
                    rendered = opus_modules_to_html(modules if isinstance(modules, list) else [])
                    if rendered:
                        return rendered
            except Exception as e:
                print(f"Error parsing opus INITIAL_STATE: {e}")
        return "<p>Failed to parse article content.</p>"

    article_body.attrs = {}
    article_body["id"] = "main-article"

    for child in article_body.find_all(True):  # find_all(True) gets all tags
        # Handle headers
        if child.name.startswith("h") and len(child.name) == 2:
            try:
                level = int(child.name[1:])
                child.name = f"h{min(level + 1, 6)}"
            except ValueError:
                pass

        # Handle images
        if child.name == "img":
            raw_src = child.get("data-src") if child.has_attr("data-src") else child.get("src", "")
            raw_src_str = raw_src.strip() if isinstance(raw_src, str) else ""
            if raw_src_str.startswith("/proxy/pic/"):
                src = raw_src_str
            else:
                src = _proxied_pic_url(raw_src_str) or ""

            w = _to_int(child.get("width"))
            h = _to_int(child.get("height"))
            img_class = "mx-auto" if _is_divider_pic(w, h) else "mx-auto rounded-xl"
            new_img_attrs = {"class": img_class}
            if src:
                new_img_attrs["src"] = src
            if w > 0 and h > 0:
                new_img_attrs["width"] = str(w)
                new_img_attrs["height"] = str(h)
            child.attrs = new_img_attrs
            continue

        # Handle links
        if child.name == "a":
            if child.has_attr("href"):
                rewritten_href = _rewrite_bilibili_link(child["href"])
                if rewritten_href is None:
                    child.unwrap()
                    continue
                child["href"] = rewritten_href
            # Keep only href
            href = child.get("href", "#")
            child.attrs = {"href": href}
            continue

        # Preserve some styles like alignment and color
        new_style = []
        if child.has_attr("style"):
            style = child["style"]
            # Preserve text-align
            match_align = re.search(r"(?:^|[;\s])text-align\s*:\s*([^;]+)", style)
            if match_align:
                new_style.append(f"text-align: {match_align.group(1).strip()}")

            # Preserve color
            match_color = re.search(r"(?:^|[;\s])color\s*:\s*([^;]+)", style)
            if match_color:
                safe_color = _normalize_safe_color(match_color.group(1).strip())
                if safe_color:
                    new_style.append(f"color: {safe_color}")

            # Preserve font-weight
            match_weight = re.search(r"(?:^|[;\s])font-weight\s*:\s*([^;]+)", style)
            if match_weight:
                new_style.append(f"font-weight: {match_weight.group(1).strip()}")

        new_attrs = {}
        if new_style:
            new_attrs["style"] = "; ".join(new_style) + ";"

        # Keep classes for some elements if they look useful, but mostly clear them
        # Bilibili uses a lot of specific classes for layout.

        child.attrs = new_attrs

        if (
            child.name == "p"
            and not child.find(["img", "br", "hr", "video", "iframe"])
            and not child.get_text(strip=True)
        ):
            child.clear()
            child.append(article_soup.new_tag("br"))

    # Sanitize the final HTML to prevent XSS
    return sanitize_html(str(article_body))


"""Convert the article to any file."""


PANDOC_FORMAT_META = {
    "markdown": ("text/markdown; charset=utf-8", "md", False),
    "markdown_github": ("text/markdown; charset=utf-8", "md", False),
    "markdown_mmd": ("text/markdown; charset=utf-8", "md", False),
    "markdown_phpextra": ("text/markdown; charset=utf-8", "md", False),
    "markdown_strict": ("text/markdown; charset=utf-8", "md", False),
    "commonmark": ("text/markdown; charset=utf-8", "md", False),
    "gfm": ("text/markdown; charset=utf-8", "md", False),
    "plain": ("text/plain; charset=utf-8", "txt", False),
    "html": ("text/html; charset=utf-8", "html", False),
    "html5": ("text/html; charset=utf-8", "html", False),
    "docx": ("application/octet-stream", "docx", True),
    "odt": ("application/octet-stream", "odt", True),
    "epub": ("application/octet-stream", "epub", True),
    "epub3": ("application/octet-stream", "epub", True),
    "latex": ("text/plain; charset=utf-8", "tex", False),
    "beamer": ("text/plain; charset=utf-8", "tex", False),
    "pdf": ("application/octet-stream", "pdf", True),
    "rtf": ("text/plain; charset=utf-8", "rtf", False),
    "texinfo": ("text/plain; charset=utf-8", "texi", False),
    "man": ("text/plain; charset=utf-8", "man", False),
    "asciidoc": ("text/plain; charset=utf-8", "adoc", False),
    "asciidoctor": ("text/plain; charset=utf-8", "adoc", False),
    "org": ("text/plain; charset=utf-8", "org", False),
    "jira": ("text/plain; charset=utf-8", "txt", False),
    "mediawiki": ("text/plain; charset=utf-8", "wiki", False),
    "dokuwiki": ("text/plain; charset=utf-8", "txt", False),
    "textile": ("text/plain; charset=utf-8", "textile", False),
    "opml": ("text/plain; charset=utf-8", "opml", False),
    "tei": ("text/plain; charset=utf-8", "tei", False),
    "fb2": ("text/plain; charset=utf-8", "fb2", False),
    "haddock": ("text/plain; charset=utf-8", "txt", False),
    "ipynb": ("application/json; charset=utf-8", "ipynb", False),
    "json": ("application/json; charset=utf-8", "json", False),
    "typst": ("text/plain; charset=utf-8", "typ", False),
}

ALLOWED_PANDOC_FORMATS = set(PANDOC_FORMAT_META)

_DEFAULT_PANDOC_FORMAT_META = ("application/octet-stream", "bin", True)


def get_pandoc_format_meta(dest_fmt: str) -> tuple[str, str, bool]:
    return PANDOC_FORMAT_META.get(dest_fmt, _DEFAULT_PANDOC_FORMAT_META)


async def article_to_any(article_text, dest_fmt, *, pre_parsed_html: str | None = None):
    if dest_fmt not in ALLOWED_PANDOC_FORMATS:
        raise ValueError(f"Unsupported output format: {dest_fmt}")

    _content_type, _ext, is_binary = get_pandoc_format_meta(dest_fmt)
    empty_result = b"" if is_binary else ""

    html_input = (
        pre_parsed_html if pre_parsed_html is not None else await asyncio.to_thread(article_to_html, article_text)
    )
    encoded_input = html_input.encode("utf-8")

    cmd = ["pandoc", "-f", "html", "-t", dest_fmt, "-"]
    p = None
    try:
        async with _get_pandoc_semaphore():
            p = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            async with asyncio.timeout(_PANDOC_TIMEOUT):
                stdout, stderr = await p.communicate(input=encoded_input)
        if p.returncode != 0:
            print(f"[Pandoc] Error converting article: {stderr.decode('utf-8', errors='replace')}")
            return empty_result
        if is_binary:
            return stdout
        text = stdout.decode("utf-8")
        if dest_fmt in {"html", "html5"}:
            return sanitize_html(text)
        return text
    except Exception as e:
        print(f"[Pandoc] Exception in article_to_any: {e}")
        return empty_result
    finally:
        if p and p.returncode is None:
            try:
                p.terminate()
                try:
                    async with asyncio.timeout(2.0):
                        await p.wait()
                except TimeoutError:
                    p.kill()
                    await p.wait()
            except Exception:
                pass
