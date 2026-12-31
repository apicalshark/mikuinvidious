# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Bilibili comment module.

Minimal drop-in for ``bilibili_api.comment`` covering get_comments and its
enums as used by MikuInvidious.
"""

import asyncio
import json as _json
import sys
import time
from enum import Enum

from miku.core.bili_locale import build_bili_locale_params
from miku.core.coercion import clamp_int

from .bvid import _MAX_AID, bv2av
from .client import (
    Api,
    build_chrome_headers,
)
from .cooldown import SURFACE_REPLY_WBI_MAIN, RiskCooldownTracker
from .exceptions import ArgsException, ResponseCodeException, is_risk_error
from .validation import parse_positive_id


def _debug(*args):
    print("[comments]", *args, file=sys.stderr, flush=True)


__all__ = ["CommentResourceType", "OrderType", "get_comments", "get_sub_comments", "reset_risk_cooldowns"]

_risk_cooldowns = RiskCooldownTracker()


def reset_risk_cooldowns() -> None:
    """Clear all process-local comment API risk-control cooldown state."""
    _risk_cooldowns.reset()


# Terminal reply-zone code: the uploader closed the comment section.
# Retrying unsigned cannot clear it (and currently just eats a -352), so the
# wbi attempt re-raises immediately instead of falling through to plain.
COMMENTS_CLOSED_CODES = frozenset({12002, 12061})


def _is_terminal_comment_error(exc: Exception) -> bool:
    """True when no retry (e.g. the unsigned fallback) can clear the error."""
    return isinstance(exc, ResponseCodeException) and exc.code in COMMENTS_CLOSED_CODES


class CommentResourceType(Enum):
    VIDEO = 1
    ARTICLE = 12
    DYNAMIC_DRAW = 11
    DYNAMIC = 17
    AUDIO = 14
    AUDIO_LIST = 19
    CHEESE = 33
    BLACK_ROOM = 6
    MANGA = 22
    ACTIVITY = 4


class OrderType(Enum):
    TIME = 0
    LIKE = 2


# curl_cffi impersonates a real browser TLS/HTTP2 fingerprint. Bilibili's risk
# control truncates comment responses (to ~3) for Python's default TLS stack,
# but serves full 20-item pages to a genuine browser fingerprint -- this is what
# PipePipe gets via OkHttp. We use a Chrome impersonation so comments paginate.
# Headers are the full ordered Chrome set (see .client.build_chrome_headers);
# UA/client-hints match the impersonation target (chrome152) by construction.
_MAIN_ORIGIN = "https://www.bilibili.com"


async def _ensure_numeric_oid(oid) -> int:
    """Resolve a real numeric oid (aid).

    Uses PipePipe's bv2av (the current algorithm bilibili uses), which correctly
    decodes both legacy and new-format bvids into the true aid.
    """
    if isinstance(oid, str) and oid.startswith("BV"):
        return bv2av(oid)
    if isinstance(oid, str) and oid.strip().lower().startswith("av"):
        return parse_positive_id(
            oid,
            "oid",
            prefixes=("av",),
            case_insensitive_prefixes=True,
            max_exclusive=_MAX_AID,
        )
    return parse_positive_id(oid, "oid", prefixes=("av", "au"), case_insensitive_prefixes=True)


def _validate_page_index(page_index) -> int:
    if isinstance(page_index, bool) or not isinstance(page_index, int) or page_index <= 0:
        raise ArgsException("page_index must be greater than or equal to 1")
    return page_index


async def _fetch_comment_page(
    oid_numeric: int,
    type_value: int,
    mode: int,
    next_offset: str,
    headers: dict,
    credential,
    extra_params: dict | None = None,
) -> dict:
    params = {
        "oid": oid_numeric,
        "type": type_value,
        "mode": mode,
        "pagination_str": _json.dumps({"offset": next_offset}),
        "plat": 1,
        "web_location": 1315875,
    }
    if extra_params:
        params.update(extra_params)
    data = None
    last_exc = None
    lease = _risk_cooldowns.acquire(SURFACE_REPLY_WBI_MAIN, credential, use_credential=False)
    try:
        if lease is not None:
            try:
                data = await (
                    Api(
                        url="https://api.bilibili.com/x/v2/reply/wbi/main",
                        method="GET",
                        verify=False,
                        wbi=True,
                        curl=True,
                        send_cookies=False,
                        timeout=10.0,
                        headers=headers,
                        credential=credential,
                    )
                    .update_params(**params)
                    .result
                )
                lease.record_success()
            except Exception as exc:
                _debug(f"get_comments oid={oid_numeric} wbi=True failed: {type(exc).__name__}: {exc}")
                if _is_terminal_comment_error(exc):
                    raise
                if is_risk_error(exc):
                    lease.record_failure()
                else:
                    lease.release()
                last_exc = exc

        if data is None:
            try:
                data = await (
                    Api(
                        url="https://api.bilibili.com/x/v2/reply/main",
                        method="GET",
                        verify=False,
                        wbi=False,
                        curl=True,
                        send_cookies=False,
                        timeout=10.0,
                        headers=headers,
                        credential=credential,
                    )
                    .update_params(**params)
                    .result
                )
            except Exception as exc:
                _debug(f"get_comments oid={oid_numeric} wbi=False failed: {type(exc).__name__}: {exc}")
                if _is_terminal_comment_error(exc):
                    raise
                last_exc = exc
    finally:
        if lease is not None:
            lease.release()
    if data is None:
        raise last_exc or ResponseCodeException(-1, "Comment API request failed")
    return data if isinstance(data, dict) else {}


def _apply_translated_comment(reply: dict) -> None:
    tc = reply.get("translated_content")
    if isinstance(tc, dict) and tc.get("message"):
        content = reply.get("content")
        if isinstance(content, dict):
            content["message"] = tc["message"]
    for sub in reply.get("replies") or ():
        if isinstance(sub, dict):
            _apply_translated_comment(sub)


def _extract_upper(data: dict) -> dict:
    raw_upper = data.get("upper")
    if not isinstance(raw_upper, dict):
        return {}
    mid = raw_upper.get("mid")
    if isinstance(mid, bool) or mid is None:
        return {}
    try:
        mid_int = int(mid)
    except TypeError, ValueError:
        return {}
    if mid_int <= 0:
        return {}
    return {"mid": mid_int}


async def get_comments(
    oid,
    type_,
    page_index=1,
    order=OrderType.TIME,
    credential=None,
    next_offset="",
    timeout: float | None = None,
    bili_locale: str | None = None,
) -> dict:
    deadline = time.monotonic() + timeout if timeout is not None else None
    page_index = _validate_page_index(page_index)
    type_value = type_.value if isinstance(type_, Enum) else type_
    order_value = order.value if isinstance(order, Enum) else order
    oid_numeric = await _ensure_numeric_oid(oid)
    mode = 2 if order_value == OrderType.TIME.value else 3

    # Main comment endpoint is wbi-signed. Prefer the wbi variant (matching
    # PipePipe); fall back to the plain variant only if it fails — except for
    # terminal codes like a closed comment section, which no retry can clear.
    # Cookies are deliberately omitted (send_cookies=False) so generated
    # device cookies don't trigger ~3-item risk-control truncation.
    headers = build_chrome_headers(origin=_MAIN_ORIGIN, referer=_MAIN_ORIGIN + "/")
    locale_params = build_bili_locale_params(bili_locale)
    first_budget = max(0.0, deadline - time.monotonic()) if deadline is not None else None
    async with asyncio.timeout(first_budget):
        data = await _fetch_comment_page(
            oid_numeric,
            type_value,
            mode,
            next_offset,
            headers,
            credential,
            extra_params=locale_params or None,
        )

    raw_cursor = data.get("cursor")
    cursor = raw_cursor if isinstance(raw_cursor, dict) else {}
    retry_budget = deadline - time.monotonic() if deadline is not None else None
    raw_top_for_check = data.get("top_replies")
    top_count = len(raw_top_for_check) if isinstance(raw_top_for_check, list) else 0
    if (
        not next_offset
        and mode == 3
        and not (data.get("replies") or [])
        and clamp_int(cursor.get("all_count"), 0, min_value=0) > top_count
        and (retry_budget is None or retry_budget > 0.05)
    ):
        try:
            web_guest_params = {
                "seek_rpid": "",
                "extra": _json.dumps({"spmid": "333.788.0.0"}, separators=(",", ":")),
                "x-bili-device-req-json": _json.dumps(
                    {"platform": "web", "device": "pc", "spmid": "333.788", "mobi_app": "web_i"},
                    separators=(",", ":"),
                ),
            }
            if locale_params:
                web_guest_params.update(locale_params)
            async with asyncio.timeout(retry_budget):
                guest_data = await _fetch_comment_page(
                    oid_numeric, type_value, mode, next_offset, headers, credential, extra_params=web_guest_params
                )
            if guest_data.get("replies"):
                data = guest_data
                raw_guest_cursor = data.get("cursor")
                cursor = raw_guest_cursor if isinstance(raw_guest_cursor, dict) else {}
        except Exception:
            pass

    # Merge top_replies (pinned) + replies, matching PipePipe's behavior
    raw_top = data.get("top_replies")
    raw_replies = data.get("replies")
    top = [t for t in raw_top if isinstance(t, dict)] if isinstance(raw_top, list) else []
    replies = [r for r in raw_replies if isinstance(r, dict)] if isinstance(raw_replies, list) else []
    for t in top:
        t["isTop"] = True
    merged = []
    seen_rpids: set[int | str] = set()
    for reply in top + replies:
        rpid = reply.get("rpid")
        valid_rpid = (
            rpid if (isinstance(rpid, int) and not isinstance(rpid, bool)) or (isinstance(rpid, str) and rpid) else None
        )
        if valid_rpid is not None:
            if valid_rpid in seen_rpids:
                continue
            seen_rpids.add(valid_rpid)
        if locale_params:
            _apply_translated_comment(reply)
        merged.append(reply)

    # Extract next cursor for pagination
    raw_pagination = cursor.get("pagination_reply")
    pagination = raw_pagination if isinstance(raw_pagination, dict) else {}
    raw_next_offset = pagination.get("next_offset", "")
    new_next_offset = raw_next_offset if isinstance(raw_next_offset, str) else ""

    return {
        "page": {
            "count": clamp_int(cursor.get("all_count"), 0, min_value=0),
            "num": page_index,
            "size": 20,
        },
        "replies": merged,
        "upper": _extract_upper(data),
        "next_offset": new_next_offset,
        "is_end": cursor.get("is_end", True),
        "mode": mode,
    }


async def get_sub_comments(
    oid, root_rpid, type_=1, page_index=1, credential=None, bili_locale: str | None = None
) -> dict:
    """Fetch sub-comments (replies to a specific comment).

    Uses /x/v2/reply/reply which returns paginated sub-comments.
    """
    page_index = _validate_page_index(page_index)
    type_value = type_.value if isinstance(type_, Enum) else type_
    oid_numeric = await _ensure_numeric_oid(oid)
    params = {
        "oid": oid_numeric,
        "type": type_value,
        "root": root_rpid,
        "pn": page_index,
        "ps": 20,
        "web_location": 333.788,
    }
    locale_params = build_bili_locale_params(bili_locale)
    if locale_params:
        params.update(locale_params)
    headers = build_chrome_headers(origin=_MAIN_ORIGIN, referer=_MAIN_ORIGIN + "/")
    data = await (
        Api(
            url="https://api.bilibili.com/x/v2/reply/reply",
            method="GET",
            verify=False,
            wbi=False,
            curl=True,
            send_cookies=False,
            timeout=10.0,
            headers=headers,
            credential=credential,
        )
        .update_params(**params)
        .result
    )
    data = data if isinstance(data, dict) else {}
    raw_page = data.get("page")
    page_info = raw_page if isinstance(raw_page, dict) else {}
    raw_replies = data.get("replies")
    sub_replies = [r for r in raw_replies if isinstance(r, dict)] if isinstance(raw_replies, list) else []
    if locale_params:
        for reply in sub_replies:
            _apply_translated_comment(reply)
    return {
        "page": {
            "count": clamp_int(page_info.get("count"), 0, min_value=0),
            "num": clamp_int(page_info.get("num"), page_index, min_value=1),
            "size": clamp_int(page_info.get("size"), 20, min_value=1),
        },
        "replies": sub_replies,
        "upper": _extract_upper(data),
    }
