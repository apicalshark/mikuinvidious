# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Bilibili live area module.

Minimal drop-in for ``bilibili_api.live_area`` covering get_list_by_area as
used by MikuInvidious.
"""

import json
import re
import time
from urllib.parse import unquote

from miku.core.singleflight import SingleflightGroup

from .client import (
    Api,
    _build_cookie_header,
    _get_anonymous_cookies,
    build_chrome_headers,
    get_bili_client,
    request_raw,
)
from .credential import Credential
from .exceptions import ResponseCodeException

__all__ = ["get_list_by_area"]

_AREA_TAGS_URL = "https://live.bilibili.com/p/eden/area-tags"
_SECOND_GET_LIST_URL = "https://api.live.bilibili.com/xlive/web-interface/v1/second/getList"
_FALLBACK_REC_LIST_URL = "https://api.live.bilibili.com/xlive/web-interface/v1/webMain/getMoreRecList"
_RENDER_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__RENDER_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_WINDOW_RENDER_DATA_RE = re.compile(r"\bwindow\._render_data_\s*=\s*")
_WEBID_TTL = 1800.0

_webid_value: str = ""
_webid_expires: float = 0.0
_webid_sf: SingleflightGroup[str | None] = SingleflightGroup()

# Parent id mapping for common live areas (id -> parent_area_id). When the id
# is itself a main area it maps to itself; unknown ids fall back to themselves.
_PARENT_AREA = {
    1: 1,
    2: 2,
    3: 3,
    6: 6,
    9: 9,
    13: 3,
    7: 3,
    8: 3,
    10: 3,
    11: 3,
    12: 3,
    14: 3,
    15: 3,
    16: 3,
    17: 3,
    19: 3,
    20: 3,
    28: 1,
    33: 2,
    35: 2,
    38: 2,
    39: 2,
    92: 3,
    145: 3,
    178: 3,
    223: 1,
    224: 1,
    228: 3,
    229: 3,
    240: 6,
    262: 6,
    280: 6,
    282: 2,
    283: 2,
    332: 2,
    366: 3,
    369: 3,
    372: 3,
    374: 3,
    375: 3,
    378: 3,
    381: 3,
    518: 3,
}


def _extract_access_id_from_data(data: object) -> str | None:
    if not isinstance(data, dict):
        return None
    access_id = data.get("access_id")
    if isinstance(access_id, str):
        access_id = access_id.strip()
        if access_id:
            return access_id
    return None


def _decode_json_object(raw: str) -> dict | None:
    raw = raw.strip()
    if not raw:
        return None
    candidates = (raw, unquote(raw)) if raw.startswith("{") else (unquote(raw), raw)
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _decode_window_render_data(html: str, start: int) -> dict | None:
    if start >= len(html):
        return None
    decoder = json.JSONDecoder()
    try:
        parsed, _ = decoder.raw_decode(html, start)
    except json.JSONDecodeError:
        if html[start] != "%":
            return None
        script_end = html.find("</script>", start)
        snippet = html[start:script_end] if script_end != -1 else html[start:]
        unquoted = unquote(snippet).lstrip()
        if not unquoted:
            return None
        try:
            parsed, _ = decoder.raw_decode(unquoted)
        except json.JSONDecodeError:
            return None
    if isinstance(parsed, dict):
        return parsed
    if isinstance(parsed, str):
        return _decode_json_object(parsed)
    return None


def _extract_access_id(html: str) -> str | None:
    for match in _RENDER_DATA_RE.finditer(html):
        access_id = _extract_access_id_from_data(_decode_json_object(match.group(1)))
        if access_id:
            return access_id
    for match in _WINDOW_RENDER_DATA_RE.finditer(html):
        access_id = _extract_access_id_from_data(_decode_window_render_data(html, match.end()))
        if access_id:
            return access_id
    return None


async def _fetch_w_webid(credential: Credential) -> str | None:
    client = await get_bili_client()
    anon_cookies = await _get_anonymous_cookies()
    cookie_str = _build_cookie_header(anon_cookies, credential.get_cookies(), {"opus-goback": "1"})
    headers = build_chrome_headers(
        origin="https://live.bilibili.com",
        referer="https://live.bilibili.com/",
        accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    )
    if cookie_str:
        headers["Cookie"] = cookie_str
    resp = await request_raw("GET", _AREA_TAGS_URL, client=client, headers=headers)
    if getattr(resp, "status_code", None) != 200:
        return None
    html = getattr(resp, "text", None)
    if not isinstance(html, str):
        return None
    return _extract_access_id(html)


async def _get_w_webid(
    *,
    credential: Credential,
    force_refresh: bool = False,
    stale_webid: str | None = None,
) -> str | None:
    global _webid_value, _webid_expires
    now = time.monotonic()
    if not force_refresh and _webid_value and now < _webid_expires:
        return _webid_value
    if force_refresh:
        if stale_webid is not None and _webid_value and _webid_value != stale_webid and now < _webid_expires:
            return _webid_value
        if stale_webid is None or _webid_value == stale_webid:
            _webid_value = ""
            _webid_expires = 0.0

    async def _load() -> str | None:
        global _webid_value, _webid_expires
        load_now = time.monotonic()
        if not force_refresh and _webid_value and load_now < _webid_expires:
            return _webid_value
        if (
            force_refresh
            and stale_webid is not None
            and _webid_value
            and _webid_value != stale_webid
            and load_now < _webid_expires
        ):
            return _webid_value
        access_id = await _fetch_w_webid(credential)
        if access_id:
            _webid_value = access_id
            _webid_expires = time.monotonic() + _WEBID_TTL
            return access_id
        return None

    return await _webid_sf.do("w_webid", _load)


async def _fetch_second_get_list(params: dict, *, w_webid: str, credential: Credential) -> dict:
    api = {
        "url": _SECOND_GET_LIST_URL,
        "method": "GET",
        "verify": False,
        "headers": build_chrome_headers(
            origin="https://live.bilibili.com",
            referer="https://live.bilibili.com/",
        ),
        "curl": True,
    }
    return await Api(**api, credential=credential, wbi=True).update_params(**params, w_webid=w_webid).result


async def _get_fallback_rec_list(*, page: int, credential: Credential) -> dict:
    api = {
        "url": _FALLBACK_REC_LIST_URL,
        "method": "GET",
        "verify": False,
        "headers": build_chrome_headers(
            origin="https://live.bilibili.com",
            referer="https://live.bilibili.com/",
        ),
        "curl": True,
    }
    data = await Api(**api, credential=credential).update_params(platform="web", page=page).result
    raw_rooms = data.get("recommend_room_list") if isinstance(data, dict) else None
    rooms = raw_rooms if isinstance(raw_rooms, list) else []
    return {"list": rooms, "has_more": 1 if rooms else 0}


async def get_list_by_area(area_id, page=1, order="", credential=None) -> dict:
    credential = credential if credential is not None else Credential()
    parent_area_id = _PARENT_AREA.get(area_id, area_id)
    area_id_param = 0 if parent_area_id == area_id else area_id
    params = {
        "platform": "web",
        "parent_area_id": parent_area_id,
        "area_id": area_id_param,
        "page": page,
        "sort_type": order,
        "web_location": "444.253",
    }
    try:
        w_webid = await _get_w_webid(credential=credential)
    except Exception:
        w_webid = None

    if not w_webid:
        return await _get_fallback_rec_list(page=page, credential=credential)

    try:
        return await _fetch_second_get_list(params, w_webid=w_webid, credential=credential)
    except ResponseCodeException as exc:
        if exc.code != -352:
            raise
        try:
            refreshed_webid = await _get_w_webid(
                credential=credential,
                force_refresh=True,
                stale_webid=w_webid,
            )
        except Exception:
            refreshed_webid = None
        if not refreshed_webid:
            return await _get_fallback_rec_list(page=page, credential=credential)
        try:
            return await _fetch_second_get_list(params, w_webid=refreshed_webid, credential=credential)
        except ResponseCodeException as retry_exc:
            if retry_exc.code != -352:
                raise
            return await _get_fallback_rec_list(page=page, credential=credential)
