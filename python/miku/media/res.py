# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import math
import re

import pydantic_core
from quart import Response, jsonify, request

from miku import state as shared
from miku.api import video
from miku.core.bili_locale import get_request_bili_locale
from miku.core.dns_cache import (
    BILIBILI_AKAMAI_HOSTS,
    UNSET_PROXY,
    is_safe_public_url,
    pinned_dns_context,
    resolve_safe_url_ips,
)
from miku.core.fingerprints import FIXED_CHROME_UA
from miku.core.rate_limit import RATE_LIMITS, ip_family_key, rate_limit
from miku.core.singleflight import BoundedNegativeCache, SingleflightGroup
from miku.core.url_signing import (
    verify_danmaku_sig,
    verify_subtitle_list_sig,
    verify_subtitle_vtt_sig,
)
from miku.dash.common import _is_valid_vid
from miku.media.danmaku import parse_danmaku, parse_danmaku_pb
from miku.services.cache import run_with_breaker
from miku.state import app, appredis

# L2: strict route-param validation so subtitle cache keys cannot be
# polluted with separators/wildcards and only real Bilibili IDs reach
# the upstream API.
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


make_video = video.make_video


async def _is_safe_subtitle_url(url: str) -> bool:
    return await is_safe_public_url(
        url,
        _ALLOWED_SUBTITLE_SUFFIXES,
        allowed_schemes=frozenset({"https"}),
        use_dns_cache=True,
        resolve_dns=not bool(shared.Network.get_media_proxy()),
    )


_DEFAULT_IS_SAFE_SUBTITLE_URL = _is_safe_subtitle_url


async def _resolve_safe_subtitle_ips(
    url: str,
    *,
    proxy_url: object = UNSET_PROXY,
) -> tuple[bool, str | None, tuple[str, ...] | None]:
    effective_proxy = shared.Network.get_media_proxy() if proxy_url is UNSET_PROXY else proxy_url
    return await resolve_safe_url_ips(
        url,
        _ALLOWED_SUBTITLE_SUFFIXES,
        active_checker=_is_safe_subtitle_url,
        default_checker=_DEFAULT_IS_SAFE_SUBTITLE_URL,
        allowed_schemes=frozenset({"https"}),
        use_dns_cache=True,
        resolve_dns=not bool(effective_proxy),
    )


DANMAKU_CACHE_TTL = 900
_DANMAKU_PARSE_CONCURRENCY = 2
_SUBTITLE_PARSE_CONCURRENCY = 2

_danmaku_sf = SingleflightGroup()
_danmaku_neg_cache = BoundedNegativeCache(ttl_seconds=30.0)
_danmaku_parse_semaphore = asyncio.Semaphore(_DANMAKU_PARSE_CONCURRENCY)
_subtitle_parse_semaphore = asyncio.Semaphore(_SUBTITLE_PARSE_CONCURRENCY)
_subtitle_list_sf = SingleflightGroup()
_subtitle_vtt_sf = SingleflightGroup()
_subtitle_neg_cache = BoundedNegativeCache(ttl_seconds=60.0)


def _parse_danmaku_pb_segments_json(segments: list[bytes]) -> bytes | None:
    parsed: list[dict] = []
    for seg in segments:
        parsed.extend(parse_danmaku_pb(seg))
    if not parsed:
        return None
    return pydantic_core.to_json(parsed)


def _parse_danmaku_xml_json(xml: str) -> tuple[bytes, bool]:
    parsed = parse_danmaku(xml)
    return pydantic_core.to_json(parsed), bool(parsed)


async def _run_danmaku_parse(fn, *args):
    async with _danmaku_parse_semaphore:
        return await asyncio.to_thread(fn, *args)


def _parse_subtitle_bcc_to_vtt(raw: bytes) -> str:
    return bcc_to_vtt(pydantic_core.from_json(raw))


async def _run_subtitle_parse(fn, *args):
    async with _subtitle_parse_semaphore:
        return await asyncio.to_thread(fn, *args)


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


def _parse_cached_danmaku_value(cached) -> bytes | str | None:
    if isinstance(cached, bytes):
        stripped = cached.strip()
        if stripped.startswith(b"[") and stripped.endswith(b"]"):
            return stripped
    elif isinstance(cached, str):
        stripped = cached.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            return stripped
    return None


async def _read_cached_danmaku_json(cache_key: str) -> bytes | str | None:
    cached = await run_with_breaker(appredis, lambda: appredis.get(cache_key))
    return _parse_cached_danmaku_value(cached)


async def _read_cached_danmaku_pair(
    pb_cache_key: str,
    default_cache_key: str,
) -> tuple[bytes | str | None, bytes | str | None]:
    mget_fn = getattr(appredis, "mget", None)
    if callable(mget_fn):
        values = await run_with_breaker(appredis, lambda: mget_fn([pb_cache_key, default_cache_key]))
        if isinstance(values, (list, tuple)) and len(values) == 2:
            return _parse_cached_danmaku_value(values[0]), _parse_cached_danmaku_value(values[1])
        return None, None
    return (
        await _read_cached_danmaku_json(pb_cache_key),
        await _read_cached_danmaku_json(default_cache_key),
    )


async def _fetch_default_danmaku_xml_outcome(
    vid: str,
    idx: int,
    default_cache_key: str,
    default_sf_key: str,
    *,
    video_obj=None,
) -> tuple[bytes | str, bool, bool, bool]:
    """Fetch, HTML-guard, parse, and cache default XML danmaku.

    Returns ``(payload, has_items, upstream_error, should_neg_cache)``.
    """
    try:
        v = video_obj if video_obj is not None else make_video(vid, shared.appcred)
        xml = await v.get_danmaku_xml(idx)
        upstream_error = bool(getattr(v, "_danmaku_upstream_error", False))
        if not xml or not isinstance(xml, str):
            if not upstream_error:
                _danmaku_neg_cache.set(default_sf_key, True)
            return b"[]", False, upstream_error, not upstream_error
        if _looks_like_html_text(xml):
            return b"[]", False, upstream_error, False
        payload, has_items = await _run_danmaku_parse(_parse_danmaku_xml_json, xml)
        is_xml_like = xml.lstrip("\ufeff").lstrip().startswith("<")
        should_cache_xml = is_xml_like and (has_items or "<d " not in xml)
        if should_cache_xml:
            await run_with_breaker(appredis, lambda: appredis.setex(default_cache_key, DANMAKU_CACHE_TTL, payload))
        return payload, has_items, upstream_error, (not has_items and not upstream_error and should_cache_xml)
    except Exception as e:
        print(f"Danmaku error for {vid}:{idx}: {e}")
        return b"[]", False, True, False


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
    default_sf_key = f"{vid}:{idx}"
    sf_key = f"{default_sf_key}:{bili_locale}" if bili_locale else default_sf_key
    if _danmaku_neg_cache.get(sf_key) is not None:
        return _danmaku_json_response(b"[]")

    default_cache_key = f"miku_danmaku_json_{vid}_{idx}"

    if bili_locale:
        pb_cache_key = f"miku_danmaku_json_{vid}_{idx}_{bili_locale}"
        cached_json, prefetched_default = await _read_cached_danmaku_pair(pb_cache_key, default_cache_key)
        if cached_json is not None:
            return _danmaku_json_response(cached_json)

        async def _fetch_danmaku_locale() -> bytes | str:
            v = make_video(vid, shared.appcred)
            pb_complete = False
            try:
                segments = await v.get_danmaku_pb(idx, bili_locale=bili_locale)
                if not getattr(v, "_danmaku_pb_incomplete", False):
                    payload = await _run_danmaku_parse(_parse_danmaku_pb_segments_json, segments)
                    pb_complete = True
                    if payload is not None:
                        await run_with_breaker(
                            appredis,
                            lambda: appredis.setex(pb_cache_key, DANMAKU_CACHE_TTL, payload),
                        )
                        return payload
            except Exception as e:
                print(f"Danmaku pb error for {vid}:{idx} ({bili_locale}): {e}")

            cache_xml_under_pb = pb_complete or bool(getattr(v, "_danmaku_pb_exceeded_limit", False))
            cached_default_json = prefetched_default
            if cached_default_json is not None:
                is_empty = _is_empty_danmaku_json(cached_default_json)
                if cache_xml_under_pb and not is_empty:
                    await run_with_breaker(
                        appredis,
                        lambda: appredis.setex(pb_cache_key, DANMAKU_CACHE_TTL, cached_default_json),
                    )
                elif pb_complete and is_empty:
                    _danmaku_neg_cache.set(sf_key, True)
                return cached_default_json

            if _danmaku_neg_cache.get(default_sf_key) is not None:
                if pb_complete:
                    _danmaku_neg_cache.set(sf_key, True)
                return b"[]"

            payload, has_items, _upstream_error, should_neg_cache = await _danmaku_sf.do(
                default_sf_key,
                lambda: _fetch_default_danmaku_xml_outcome(vid, idx, default_cache_key, default_sf_key, video_obj=v),
            )
            if cache_xml_under_pb and has_items:
                await run_with_breaker(
                    appredis,
                    lambda: appredis.setex(pb_cache_key, DANMAKU_CACHE_TTL, payload),
                )
            elif pb_complete and should_neg_cache:
                _danmaku_neg_cache.set(sf_key, True)
            return payload

        payload = await _danmaku_sf.do(sf_key, _fetch_danmaku_locale)
        return _danmaku_json_response(payload)

    cached_json = await _read_cached_danmaku_json(default_cache_key)
    if cached_json is not None:
        return _danmaku_json_response(cached_json)

    payload, _, _, _ = await _danmaku_sf.do(
        default_sf_key,
        lambda: _fetch_default_danmaku_xml_outcome(vid, idx, default_cache_key, default_sf_key),
    )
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
    if not isinstance(bcc, dict):
        return "WEBVTT\n"
    body = bcc.get("body")
    if not isinstance(body, list):
        return "WEBVTT\n"
    lines = ["WEBVTT", ""]
    cue_index = 0
    for cue in body:
        try:
            start = float(cue.get("from", 0))
            end = float(cue.get("to", 0))
            if not (math.isfinite(start) and math.isfinite(end)) or end < max(0.0, start):
                continue
            raw_content = cue.get("content")
            if not isinstance(raw_content, str):
                continue
            normalized = raw_content.replace("\r\n", "\n").replace("\r", "\n")
            text_lines = [line.replace("-->", "--&gt;") for line in normalized.split("\n") if line.strip()]
            if not text_lines:
                continue
            ts_line = f"{_vtt_ts(start)} --> {_vtt_ts(end)}"
            text = "\n".join(text_lines)
        except TypeError, ValueError, AttributeError, OverflowError:
            continue
        cue_index += 1
        lines.append(str(cue_index))
        lines.append(ts_line)
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def _vtt_ts(sec: float) -> str:
    total_ms = max(0, int(sec * 1000))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


SUBTITLE_META_CACHE_TTL = 1800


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
        lan = s.get("lan")
        url = s.get("subtitle_url")
        if not isinstance(lan, str) or not isinstance(url, str) or not lan or not url:
            continue
        auto = bool(s.get("ai_status"))
        lan_doc = s.get("lan_doc")
        label = lan_doc if isinstance(lan_doc, str) and lan_doc else lan
        out.append(
            {
                "lan": lan,
                "srclang": lan[3:] if lan.startswith("ai-") else lan,
                "label": f"{label} (AI)" if auto and "AI" not in label.upper() else label,
                "auto_generated": auto,
            }
        )
    return out


def _subtitle_url_map(subs: list) -> dict[str, str]:
    out: dict[str, str] = {}
    for s in subs or []:
        if not isinstance(s, dict):
            continue
        lan = s.get("lan") or ""
        url = s.get("subtitle_url") or ""
        if not isinstance(lan, str) or not isinstance(url, str) or not lan or not url:
            continue
        out.setdefault(lan, url)
    return out


def _normalize_subtitle_url(url: str) -> str:
    return "https:" + url if url.startswith("//") else url


async def _redis_mget(keys: list[str]) -> list:
    if not keys:
        return []
    values = await run_with_breaker(appredis, lambda: appredis.mget(keys))
    if isinstance(values, (list, tuple)) and len(values) == len(keys):
        return list(values)
    return [None] * len(keys)


async def _redis_setex_many(
    items: list[tuple[str, int, str | bytes]],
    *,
    log_prefix: str | None = None,
) -> None:
    if not items:
        return

    async def _write() -> None:
        pipe = appredis.pipeline(transaction=False)
        for cache_key, ttl, value in items:
            pipe.setex(cache_key, ttl, value)
        await pipe.execute()

    await run_with_breaker(appredis, _write)


def _parse_cached_sublist(cached) -> list | None:
    if not cached:
        return None
    from miku.state import safe_json_loads

    data = safe_json_loads(cached)
    if isinstance(data, list):
        return data
    return None


def _parse_cached_suburls(cached) -> dict[str, str] | None:
    if not cached:
        return None
    from miku.state import safe_json_loads

    data = safe_json_loads(cached)
    if isinstance(data, dict):
        return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and k and v}
    return None


async def _read_cached_sublist(cache_key: str) -> list | None:
    cached = await run_with_breaker(appredis, lambda: appredis.get(cache_key))
    return _parse_cached_sublist(cached)


def _subtitle_meta_write_items(
    vid: str,
    idx_int: int,
    entries: list[dict],
    url_map: dict[str, str],
) -> list[tuple[str, int, str]]:
    return [
        (f"miku_sublist_{vid}_{idx_int}", SUBTITLE_META_CACHE_TTL, pydantic_core.to_json(entries).decode()),
        (f"miku_suburls_{vid}_{idx_int}", SUBTITLE_META_CACHE_TTL, pydantic_core.to_json(url_map).decode()),
    ]


async def _cache_subtitle_meta(vid: str, idx_int: int, entries: list[dict], url_map: dict[str, str]) -> None:
    await _redis_setex_many(_subtitle_meta_write_items(vid, idx_int, entries, url_map))


async def _load_subtitle_meta(
    vid: str,
    idx_int: int,
    cred,
    *,
    video_obj=None,
    force_refresh: bool = False,
    persist: bool = True,
    check_cache: bool = True,
) -> tuple[list[dict], dict[str, str]]:
    list_key = f"miku_sublist_{vid}_{idx_int}"
    urls_key = f"miku_suburls_{vid}_{idx_int}"
    sf_key = f"{vid}:{idx_int}:refresh" if force_refresh else f"{vid}:{idx_int}"

    async def _fetch() -> tuple[list[dict], dict[str, str]]:
        if not force_refresh and check_cache:
            raw_list, raw_urls = await _redis_mget([list_key, urls_key])
            cached_list = _parse_cached_sublist(raw_list)
            cached_urls = _parse_cached_suburls(raw_urls)
            if cached_list is not None and cached_urls is not None:
                return cached_list, cached_urls
        v = video_obj if video_obj is not None else make_video(vid, cred)
        subs = await v.get_subtitle_meta(page_index=idx_int)
        entries = _subtitle_entries(subs)
        url_map = _subtitle_url_map(subs)
        if persist:
            await _cache_subtitle_meta(vid, idx_int, entries, url_map)
        return entries, url_map

    return await _subtitle_list_sf.do(sf_key, _fetch)


async def _fetch_subtitle_bcc(bcc_url: str):
    normalized_url = _normalize_subtitle_url(bcc_url)
    ok, pinned_host, pinned_ips = await _resolve_safe_subtitle_ips(normalized_url)
    if not ok:
        return None
    client = await shared.Network.get_media_async_client()
    with pinned_dns_context(pinned_host, pinned_ips):
        return await client.get(
            normalized_url,
            headers={
                "Referer": "https://www.bilibili.com",
                "User-Agent": FIXED_CHROME_UA,
            },
            timeout=15.0,
            follow_redirects=False,
        )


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

    list_key = f"miku_sublist_{vid}_{idx_int}"
    cached = await _read_cached_sublist(list_key)
    if cached is not None:
        return cached

    try:
        entries, _ = await _load_subtitle_meta(vid, idx_int, cred, video_obj=video_obj, check_cache=False)
        return entries
    except Exception as e:
        print(f"Subtitle list error for {vid}:{idx}: {e}")
        return []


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

    vtt_key = f"miku_sub_{vid}_{idx_int}_{lan}"
    urls_key = f"miku_suburls_{vid}_{idx_int}"
    cached_vtt, raw_urls = await _redis_mget([vtt_key, urls_key])
    if cached_vtt:
        return Response(cached_vtt, status=200, content_type="text/vtt; charset=utf-8")
    prefetched_urls = _parse_cached_suburls(raw_urls)

    async def _fetch_vtt() -> tuple[int, str | bytes]:
        pending_meta: tuple[list[dict], dict[str, str]] | None = None
        try:
            url_map = prefetched_urls
            from_cache = url_map is not None
            if url_map is None:
                entries, url_map = await _load_subtitle_meta(vid, idx_int, cred, persist=False, check_cache=False)
                pending_meta = (entries, url_map)
            bcc_url = url_map.get(lan)
            if not bcc_url:
                _subtitle_neg_cache.set(neg_key, 404)
                return 404, ""

            resp = await _fetch_subtitle_bcc(bcc_url)
            if resp is None:
                return 404, ""

            if from_cache and resp.status_code in (403, 404, 410) and not _is_html_block_response(resp):
                refreshed_entries, refreshed_map = await _load_subtitle_meta(
                    vid, idx_int, cred, force_refresh=True, persist=False
                )
                pending_meta = (refreshed_entries, refreshed_map)
                refreshed_url = refreshed_map.get(lan)
                if not refreshed_url:
                    _subtitle_neg_cache.set(neg_key, 404)
                    return 404, ""
                if _normalize_subtitle_url(refreshed_url) != _normalize_subtitle_url(bcc_url):
                    resp = await _fetch_subtitle_bcc(refreshed_url)
                    if resp is None:
                        return 404, ""

            if resp.status_code in (404, 410):
                if _is_html_block_response(resp):
                    return 502, ""
                _subtitle_neg_cache.set(neg_key, 404)
                return 404, ""
            if resp.status_code != 200:
                return 502, ""
            vtt = await _run_subtitle_parse(_parse_subtitle_bcc_to_vtt, resp.content)
            writes: list[tuple[str, int, str | bytes]] = [(vtt_key, 86400, vtt)]
            if pending_meta is not None:
                writes.extend(_subtitle_meta_write_items(vid, idx_int, pending_meta[0], pending_meta[1]))
                pending_meta = None
            await _redis_setex_many(
                writes,
                log_prefix=f"Subtitle VTT cache write error for {vid}:{idx}:{lan}",
            )
            return 200, vtt
        except Exception as e:
            print(f"Subtitle VTT error for {vid}:{idx}:{lan}: {e}")
            return 502, ""
        finally:
            if pending_meta is not None:
                await _cache_subtitle_meta(vid, idx_int, pending_meta[0], pending_meta[1])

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
