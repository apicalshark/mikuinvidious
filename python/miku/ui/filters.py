# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

from datetime import datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

from jinja2 import Undefined, UndefinedError
from markupsafe import Markup

import miku.media.transformers as transformers
from miku.core.dns_cache import ALLOWED_PROXY_DOMAINS, is_allowed_url_host
from miku.core.url_signing import (
    _PIC_RAW_PREFIX,
    _SIG_RE,
    build_signed_pic_url,
    sign_danmaku_url,
    sign_subtitle_vtt_url,
)
from miku.state import app

_PIC_POSTER_SUFFIX = "@360w_480h_1c.webp"
_PIC_THUMB_SM_SUFFIX = "@192w.webp"
_PIC_AVATAR_SUFFIX = "@160w_160h_1c.webp"
_PIC_PENDANT_SUFFIX = "@144w_144h.webp"
_PIC_BACKDROP_SUFFIX = "@160w.webp"


def _append_bili_resize_suffix(url, suffix: str):
    """Insert a Bilibili ``@...`` resize suffix before query/fragment when safe."""
    if not url or not isinstance(url, str) or not suffix:
        return url
    trimmed = url.strip()
    if not trimmed:
        return url
    probe_url = "https:" + trimmed if trimmed.startswith("//") else trimmed
    if is_allowed_url_host(probe_url, ALLOWED_PROXY_DOMAINS) is None:
        return url
    try:
        parts = urlsplit(trimmed)
    except ValueError:
        return url
    path = parts.path or ""
    if not path or "@" in path or path.lower().endswith(".gif"):
        return url
    return urlunsplit((parts.scheme, parts.netloc, path + suffix, parts.query, parts.fragment))


def _unwrap_proxy_pic_url(url):
    """Unwrap ``/proxy/pic/s/<sig>/<target>`` or ``/proxy/pic/<target>`` to ``https://<target>``."""
    if not isinstance(url, str) or not url:
        return url
    trimmed = url.strip()
    if not trimmed.startswith(_PIC_RAW_PREFIX):
        return url
    rest = trimmed[len(_PIC_RAW_PREFIX) :]
    if rest.startswith("s/"):
        slash = rest.find("/", 2)
        if slash != -1 and _SIG_RE.fullmatch(rest[2:slash]):
            rest = rest[slash + 1 :]
    rest = rest.lstrip("/")
    if not rest:
        return url
    return f"https://{rest}"


def _build_pic_resize_suffix(width, height=None, crop: bool = False) -> str:
    try:
        w = int(width)
    except TypeError, ValueError:
        return ""
    if w <= 0:
        return ""
    parts = [f"{w}w"]
    if height is not None:
        try:
            h = int(height)
        except TypeError, ValueError:
            h = 0
        if h > 0:
            parts.append(f"{h}h")
    if crop:
        parts.append("1c")
    return f"@{'_'.join(parts)}.webp"


def _signed_resized_pic_url(url, suffix: str) -> str:
    if not isinstance(url, str) or not url:
        return ""
    unwrapped = _unwrap_proxy_pic_url(url)
    resized = _append_bili_resize_suffix(unwrapped, suffix)
    if unwrapped != url and resized == unwrapped and is_allowed_url_host(unwrapped, ALLOWED_PROXY_DOMAINS) is None:
        return url
    return build_signed_pic_url(resized)


# Convert a timestamp to a humand readable date format.
# NOTE: locale-aware formatting comes later; ISO-like default keeps PO msgids stable.
@app.template_filter("date")
def _jinja2_filter_datetime(ts, fmt="%Y-%m-%d %H:%M"):
    # Live rooms (offline / risk-controlled) and other endpoints can yield
    # None/0/"" for timestamps. Never 500 the page on a bad date — render
    # an empty string instead (e.g. /live/1838245893 with no live_start_time).
    if ts is None or isinstance(ts, (Undefined, bool)) or ts == "" or ts == 0:
        return ""
    try:
        return datetime.fromtimestamp(float(ts)).strftime(fmt)
    except ValueError, TypeError, OverflowError, OSError, UndefinedError:
        return ""


# Convert a integer to the one with separator like 1,000,000.
@app.template_filter("intsep")
def _jinja2_filter_intsep(i):
    if i is None or isinstance(i, Undefined):
        return "0"
    try:
        return f"{int(i):,}"
    except ValueError, TypeError, OverflowError, UndefinedError:
        return "0"


# Convert a duration in seconds to human readable duration.
@app.template_filter("secdur")
def __jinja2_filter_secdur(delta_t):
    if delta_t is None or isinstance(delta_t, Undefined):
        return "0:00:00"
    try:
        return str(timedelta(seconds=int(delta_t)))
    except ValueError, TypeError, OverflowError, UndefinedError:
        return "0:00:00"


# Convert a url of a photo asset to MikuInvidious proxy url.
@app.template_filter("pic")
def __jinja2_filter_pic(url):
    return build_signed_pic_url(url)


@app.template_filter("pic_poster")
def __jinja2_filter_pic_poster(url):
    return _signed_resized_pic_url(url, _PIC_POSTER_SUFFIX)


@app.template_filter("pic_thumb_sm")
def __jinja2_filter_pic_thumb_sm(url):
    return _signed_resized_pic_url(url, _PIC_THUMB_SM_SUFFIX)


@app.template_filter("pic_avatar")
def __jinja2_filter_pic_avatar(url):
    return _signed_resized_pic_url(url, _PIC_AVATAR_SUFFIX)


@app.template_filter("pic_pendant")
def __jinja2_filter_pic_pendant(url):
    return _signed_resized_pic_url(url, _PIC_PENDANT_SUFFIX)


@app.template_filter("pic_backdrop")
def __jinja2_filter_pic_backdrop(url):
    return _signed_resized_pic_url(url, _PIC_BACKDROP_SUFFIX)


@app.template_filter("pic_resized")
def __jinja2_filter_pic_resized(url, width, height=None, crop=False):
    suffix = _build_pic_resize_suffix(width, height=height, crop=bool(crop))
    if not suffix:
        return build_signed_pic_url(url)
    return _signed_resized_pic_url(url, suffix)


@app.template_filter("danmaku_url")
def __jinja2_filter_danmaku_url(target):
    if not target or not isinstance(target, str):
        return ""
    if ":" in target:
        vid, raw_idx = target.split(":", 1)
        try:
            idx = int(raw_idx)
        except ValueError:
            idx = 0
    else:
        vid, idx = target, 0
    return sign_danmaku_url(vid, idx)


@app.template_filter("subtitle_url")
def __jinja2_filter_subtitle_url(target):
    if not target or not isinstance(target, str):
        return ""
    parts = target.split(":", 2)
    if len(parts) != 3:
        return ""
    vid, raw_idx, lan = parts
    try:
        idx = int(raw_idx)
    except ValueError:
        return ""
    return sign_subtitle_vtt_url(vid, idx, lan)


# Safely format descriptions with paragraphs and breaks.
@app.template_filter("format_desc")
def __jinja2_filter_format_desc(desc):
    return Markup(transformers.format_description(desc))  # nosec B704


# Render a comment content dict: escaped text with Bilibili [emote]
# placeholders replaced by same-origin proxied <img> tags. Output is fully
# sanitized by transformers.render_reply_content (no upstream HTML/JS/URLs
# reach the client), so Markup is safe here.
@app.template_filter("reply_content")
def __jinja2_filter_reply_content(content, linkify_timestamps=True):
    return Markup(transformers.render_reply_content(content, linkify_timestamps=bool(linkify_timestamps)))  # nosec B704


@app.template_filter("reply_pictures")
def __jinja2_filter_reply_pictures(content):
    return transformers.extract_reply_pictures(content)


@app.template_filter("ugc_season")
def __jinja2_filter_ugc_season(vinfo):
    return transformers.extract_ugc_season(vinfo)
