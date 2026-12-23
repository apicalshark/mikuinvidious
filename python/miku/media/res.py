# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import re

import pydantic_core
from quart import Response, jsonify, request

from miku import state as shared
from miku.api import video
from miku.core.bili_locale import get_request_bili_locale
from miku.core.dns_cache import (
    BILIBILI_AKAMAI_HOSTS,
    is_safe_public_url,
    pinned_dns_context,
    resolve_safe_public_ips,
)
from miku.core.fingerprints import FIXED_CHROME_UA
from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.singleflight import BoundedNegativeCache, SingleflightGroup
from miku.core.url_signing import (
    verify_danmaku_sig,
    verify_subtitle_list_sig,
    verify_subtitle_vtt_sig,
)
from miku.media.danmaku import parse_danmaku, parse_danmaku_pb
from miku.state import app, appredis

# L2: strict route-param validation so subtitle cache keys cannot be
# polluted with separators/wildcards and only real Bilibili IDs reach
# the upstream API.
_VID_RE = re.compile(r"^(BV[a-zA-Z0-9]{10}|av\d{1,20})$")
_LAN_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")

# L2: BCC subtitle files are fetched server-side; only Bilibili CDN/API
# hosts are allowed (same allowlist family as the DASH track proxy).
_ALLOWED_SUBTITLE_SUFFIXES = (
    ".bilivideo.com",
    ".bilivideo.cn",
    ".hdslb.com",
    ".bilibili.com",
    ".biliapi.net",
    ".acgvideo.com",
    *BILIBILI_AKAMAI_HOSTS,
)


def _is_valid_vid(vid: str) -> bool:
    return bool(vid) and bool(_VID_RE.match(vid))


make_video = video.make_video


_UNSET_PROXY = object()


async def _is_safe_subtitle_url(url: str) -> bool:
    return await is_safe_public_url(
        url,
        _ALLOWED_SUBTITLE_SUFFIXES,
        allowed_schemes=frozenset({"https"}),
        use_dns_cache=False,
        resolve_dns=not bool(shared.Network.get_media_proxy()),
    )


_DEFAULT_IS_SAFE_SUBTITLE_URL = _is_safe_subtitle_url


async def _resolve_safe_subtitle_ips(
    url: str,
    *,
    proxy_url: object = _UNSET_PROXY,
) -> tuple[bool, str | None, tuple[str, ...] | None]:
    if _is_safe_subtitle_url is _DEFAULT_IS_SAFE_SUBTITLE_URL:
        effective_proxy = shared.Network.get_media_proxy() if proxy_url is _UNSET_PROXY else proxy_url
        resolved = await resolve_safe_public_ips(
            url,
            _ALLOWED_SUBTITLE_SUFFIXES,
            allowed_schemes=frozenset({"https"}),
            use_dns_cache=False,
            resolve_dns=not bool(effective_proxy),
        )
        if resolved is None:
            return False, None, None
        return True, resolved[0], resolved[1] or None
    return bool(await _is_safe_subtitle_url(url)), None, None


DANMAKU_CACHE_TTL = 900

_danmaku_sf = SingleflightGroup()
_danmaku_neg_cache = BoundedNegativeCache(ttl_seconds=30.0)
_subtitle_list_sf = SingleflightGroup()
_subtitle_vtt_sf = SingleflightGroup()
_subtitle_neg_cache = BoundedNegativeCache(ttl_seconds=60.0)


def _looks_like_html_text(text: str) -> bool:
    stripped = text.lstrip("\ufeff").lstrip().lower()
    return stripped.startswith(("<!doctype", "<html"))


def _danmaku_json_response(payload: bytes | str) -> Response:
    return Response(payload, status=200, mimetype="application/json")


def _is_empty_danmaku_json(payload: bytes | str) -> bool:
    if payload in (b"[]", "[]"):
        return True
    if len(payload) < 16:
        return not payload[1:-1].strip()
    return False


async def _read_cached_danmaku_json(cache_key: str) -> bytes | str | None:
    try:
        cached = await appredis.get(cache_key)
        if isinstance(cached, bytes):
            stripped = cached.strip()
            if stripped.startswith(b"[") and stripped.endswith(b"]"):
                return stripped
        elif isinstance(cached, str):
            stripped = cached.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                return stripped
    except Exception:
        pass
    return None


@rate_limit(**RATE_LIMITS["normal"], key_func=ip_family_key("danmaku"))
async def _danmaku_res_impl(vid, idx=0):
    if vid.isdigit() or not _is_valid_vid(vid):
        return _danmaku_json_response(b"[]")

    try:
        idx = int(idx)
    except TypeError, ValueError:
        return _danmaku_json_response(b"[]")
    if idx < 0:
        return _danmaku_json_response(b"[]")

    bili_locale = get_request_bili_locale(request.cookies)
    sf_key = f"{vid}:{idx}:{bili_locale}" if bili_locale else f"{vid}:{idx}"
    if _danmaku_neg_cache.get(sf_key) is not None:
        return _danmaku_json_response(b"[]")

    default_cache_key = f"miku_danmaku_json_{vid}_{idx}"

    if bili_locale:
        pb_cache_key = f"miku_danmaku_json_{vid}_{idx}_{bili_locale}"
        cached_json = await _read_cached_danmaku_json(pb_cache_key)
        if cached_json is not None:
            return _danmaku_json_response(cached_json)

        async def _fetch_danmaku_locale() -> bytes | str:
            v = make_video(vid, shared.appcred)
            pb_complete = False
            try:
                segments = await v.get_danmaku_pb(idx, bili_locale=bili_locale)
                if not getattr(v, "_danmaku_pb_incomplete", False):
                    parsed: list[dict] = []
                    for seg in segments:
                        parsed.extend(parse_danmaku_pb(seg))
                    pb_complete = True
                    if parsed:
                        payload = pydantic_core.to_json(parsed)
                        try:
                            await appredis.setex(pb_cache_key, DANMAKU_CACHE_TTL, payload)
                        except Exception:
                            pass
                        return payload
            except Exception as e:
                print(f"Danmaku pb error for {vid}:{idx} ({bili_locale}): {e}")

            cache_xml_under_pb = pb_complete or bool(getattr(v, "_danmaku_pb_exceeded_limit", False))
            cached_default_json = await _read_cached_danmaku_json(default_cache_key)
            if cached_default_json is not None:
                is_empty = _is_empty_danmaku_json(cached_default_json)
                if cache_xml_under_pb and not is_empty:
                    try:
                        await appredis.setex(pb_cache_key, DANMAKU_CACHE_TTL, cached_default_json)
                    except Exception:
                        pass
                elif pb_complete and is_empty:
                    _danmaku_neg_cache.set(sf_key, True)
                return cached_default_json

            try:
                xml = await v.get_danmaku_xml(idx)
                upstream_error = bool(getattr(v, "_danmaku_upstream_error", False))
                if xml and isinstance(xml, str) and not _looks_like_html_text(xml):
                    parsed_xml = parse_danmaku(xml)
                    payload = pydantic_core.to_json(parsed_xml)
                    is_xml_like = xml.lstrip("\ufeff").lstrip().startswith("<")
                    if is_xml_like:
                        try:
                            await appredis.setex(default_cache_key, DANMAKU_CACHE_TTL, payload)
                        except Exception:
                            pass
                    if cache_xml_under_pb and parsed_xml:
                        try:
                            await appredis.setex(pb_cache_key, DANMAKU_CACHE_TTL, payload)
                        except Exception:
                            pass
                    elif pb_complete and not parsed_xml and not upstream_error and is_xml_like:
                        _danmaku_neg_cache.set(sf_key, True)
                    return payload
                if pb_complete and not upstream_error and not (isinstance(xml, str) and _looks_like_html_text(xml)):
                    _danmaku_neg_cache.set(sf_key, True)
                return b"[]"
            except Exception as e:
                print(f"Danmaku error for {vid}:{idx} ({bili_locale}): {e}")
                return b"[]"

        payload = await _danmaku_sf.do(sf_key, _fetch_danmaku_locale)
        return _danmaku_json_response(payload)

    cached_json = await _read_cached_danmaku_json(default_cache_key)
    if cached_json is not None:
        return _danmaku_json_response(cached_json)

    async def _fetch_danmaku() -> bytes | str:
        if _danmaku_neg_cache.get(sf_key) is not None:
            return b"[]"
        cached_inside = await _read_cached_danmaku_json(default_cache_key)
        if cached_inside is not None:
            return cached_inside
        try:
            v = make_video(vid, shared.appcred)
            xml = await v.get_danmaku_xml(idx)
            upstream_error = bool(getattr(v, "_danmaku_upstream_error", False))
            if not xml or not isinstance(xml, str):
                if not upstream_error:
                    _danmaku_neg_cache.set(sf_key, True)
                return b"[]"
            if _looks_like_html_text(xml):
                return b"[]"
            parsed = parse_danmaku(xml)
            payload = pydantic_core.to_json(parsed)
            if xml.lstrip("\ufeff").lstrip().startswith("<"):
                try:
                    await appredis.setex(default_cache_key, DANMAKU_CACHE_TTL, payload)
                except Exception:
                    pass
            return payload
        except Exception as e:
            print(f"Danmaku error for {vid}:{idx}: {e}")
            return b"[]"

    payload = await _danmaku_sf.do(sf_key, _fetch_danmaku)
    return _danmaku_json_response(payload)


@app.route("/res/danmaku/s/<sig>/<vid>")
@app.route("/res/danmaku/s/<sig>/<vid>:<idx>")
@app.route("/res/danmaku/<vid>")
@app.route("/res/danmaku/<vid>:<idx>")
async def danmaku_res(vid, idx=0, sig=None):
    if not verify_danmaku_sig(sig, vid, idx):
        return Response("Forbidden", status=403)
    return await _danmaku_res_impl(vid, idx)


def bcc_to_vtt(bcc: dict) -> str:
    """Convert Bilibili BCC subtitle JSON to WebVTT (PipePipe ``bcc2srt``).

    BCC ``body[]`` holds ``{from, to, content}`` in float seconds; VTT uses
    the same cue layout with ``.`` millisecond separators plus a header.
    """
    lines = ["WEBVTT", ""]
    body = (bcc or {}).get("body") or []
    for i, cue in enumerate(body):
        try:
            start = float(cue.get("from", 0))
            end = float(cue.get("to", 0))
            text = (cue.get("content") or "").replace("\r", "")
        except TypeError, ValueError, AttributeError:
            continue
        lines.append(str(i + 1))
        lines.append(f"{_vtt_ts(start)} --> {_vtt_ts(end)}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def _vtt_ts(sec: float) -> str:
    total_ms = max(0, int(sec * 1000))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _subtitle_entries(subs: list) -> list:
    """Normalize raw subtitle meta to player-ready entries.

    Keeps the original ``lan`` for URL lookup (PipePipe matches on it) while
    exposing a display ``srclang`` with the ``ai-`` prefix stripped and an
    auto-generated flag (``ai_status != 0``).
    """
    out = []
    for s in subs or []:
        if not isinstance(s, dict):
            continue
        lan = s.get("lan") or ""
        url = s.get("subtitle_url") or ""
        if not lan or not url:
            continue
        auto = bool(s.get("ai_status"))
        label = s.get("lan_doc") or lan
        out.append(
            {
                "lan": lan,
                "srclang": lan[3:] if lan.startswith("ai-") else lan,
                "label": f"{label} (AI)" if auto and "AI" not in label.upper() else label,
                "auto_generated": auto,
            }
        )
    return out


async def _read_cached_sublist(key: str) -> list | None:
    try:
        cached = await appredis.get(key)
        if cached:
            from miku.state import safe_json_loads

            data = safe_json_loads(cached)
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return None


async def _read_cached_vtt(key: str):
    try:
        cached = await appredis.get(key)
        if cached:
            return cached
    except Exception:
        pass
    return None


def _is_html_block_response(resp) -> bool:
    headers = getattr(resp, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        ctype = headers.get("content-type", "")
        if isinstance(ctype, str) and "html" in ctype.lower():
            return True
    raw = getattr(resp, "content", b"")
    if isinstance(raw, (bytes, bytearray)):
        head = bytes(raw[:256]).removeprefix(b"\xef\xbb\xbf").lstrip().lower()
        return head.startswith((b"<!doctype", b"<html"))
    if isinstance(raw, str):
        return _looks_like_html_text(raw[:256])
    return False


async def get_cached_subtitle_entries(vid: str, idx=0, *, video_obj=None) -> list[dict]:
    cred = shared.appcred
    if not vid or vid.isdigit() or not (cred and cred.sessdata):
        return []
    if not _is_valid_vid(vid):
        return []
    try:
        idx_int = int(idx)
    except TypeError, ValueError:
        return []
    if idx_int < 0:
        return []

    key = f"miku_sublist_{vid}_{idx_int}"
    cached = await _read_cached_sublist(key)
    if cached is not None:
        return cached

    async def _fetch_entries() -> list[dict]:
        cached_inside = await _read_cached_sublist(key)
        if cached_inside is not None:
            return cached_inside
        try:
            v = video_obj if video_obj is not None else make_video(vid, cred)
            subs = await v.get_subtitle_meta(page_index=idx_int)
            entries = _subtitle_entries(subs)
            try:
                await appredis.setex(key, 1800, pydantic_core.to_json(entries).decode())
            except Exception:
                pass
            return entries
        except Exception as e:
            print(f"Subtitle list error for {vid}:{idx}: {e}")
            return []

    return await _subtitle_list_sf.do(f"{vid}:{idx_int}", _fetch_entries)


@rate_limit(**RATE_LIMITS["normal"])
async def _subtitle_list_res_impl(vid, idx=0):
    entries = await get_cached_subtitle_entries(vid, idx)
    return jsonify(entries)


@app.route("/res/subtitle/s/<sig>/<vid>")
@app.route("/res/subtitle/s/<sig>/<vid>:<idx>")
@app.route("/res/subtitle/<vid>")
@app.route("/res/subtitle/<vid>:<idx>")
async def subtitle_list_res(vid, idx=0, sig=None):
    """List available subtitles for a video part (login-gated like PipePipe)."""
    if not verify_subtitle_list_sig(sig, vid, idx):
        return Response("Forbidden", status=403)
    return await _subtitle_list_res_impl(vid, idx)


@rate_limit(**RATE_LIMITS["normal"])
async def _subtitle_vtt_res_impl(vid, idx, lan):
    cred = shared.appcred
    if vid.isdigit() or not (cred and cred.sessdata):
        return Response("Not Found", status=404)
    if not _is_valid_vid(vid) or not _LAN_RE.match(lan or ""):
        return Response("Not Found", status=404)
    try:
        idx_int = int(idx)
    except TypeError, ValueError:
        return Response("Not Found", status=404)
    if idx_int < 0:
        return Response("Not Found", status=404)

    neg_key = f"{vid}:{idx_int}:{lan}"
    if _subtitle_neg_cache.get(neg_key) is not None:
        return Response("Not Found", status=404)

    key = f"miku_sub_{vid}_{idx_int}_{lan}"
    cached = await _read_cached_vtt(key)
    if cached:
        return Response(cached, status=200, content_type="text/vtt; charset=utf-8")

    async def _fetch_vtt() -> tuple[int, str | bytes]:
        if _subtitle_neg_cache.get(neg_key) is not None:
            return 404, ""
        cached_inside = await _read_cached_vtt(key)
        if cached_inside:
            return 200, cached_inside
        try:
            v = make_video(vid, cred)
            subs = await v.get_subtitle_meta(page_index=idx_int)
            bcc_url = next(
                (s.get("subtitle_url") for s in subs if isinstance(s, dict) and s.get("lan") == lan),
                None,
            )
            if not bcc_url:
                _subtitle_neg_cache.set(neg_key, 404)
                return 404, ""
            if bcc_url.startswith("//"):
                bcc_url = "https:" + bcc_url
            ok, pinned_host, pinned_ips = await _resolve_safe_subtitle_ips(bcc_url)
            if not ok:
                return 404, ""

            client = await shared.Network.get_media_async_client()
            with pinned_dns_context(pinned_host, pinned_ips):
                resp = await client.get(
                    bcc_url,
                    headers={
                        "Referer": "https://www.bilibili.com",
                        "User-Agent": FIXED_CHROME_UA,
                    },
                    timeout=15.0,
                    follow_redirects=False,
                )
            if resp.status_code in (404, 410):
                if _is_html_block_response(resp):
                    return 502, ""
                _subtitle_neg_cache.set(neg_key, 404)
                return 404, ""
            if resp.status_code != 200:
                return 502, ""
            vtt = bcc_to_vtt(pydantic_core.from_json(resp.content))
            await appredis.setex(key, 86400, vtt)
            return 200, vtt
        except Exception as e:
            print(f"Subtitle VTT error for {vid}:{idx}:{lan}: {e}")
            return 502, ""

    status, vtt = await _subtitle_vtt_sf.do(neg_key, _fetch_vtt)
    if status == 200:
        return Response(vtt, status=200, content_type="text/vtt; charset=utf-8")
    if status == 404:
        return Response("Not Found", status=404)
    return Response("Upstream error", status=502)


@app.route("/res/subtitle/s/<sig>/<vid>:<idx>:<lan>")
@app.route("/res/subtitle/<vid>:<idx>:<lan>")
async def subtitle_vtt_res(vid, idx, lan, sig=None):
    """Serve one subtitle track as WebVTT (cached; login-gated)."""
    if not verify_subtitle_vtt_sig(sig, vid, idx, lan):
        return Response("Forbidden", status=403)
    return await _subtitle_vtt_res_impl(vid, idx, lan)
