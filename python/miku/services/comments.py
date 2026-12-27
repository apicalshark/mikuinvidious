# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared Redis-backed comment cache service with singleflight coalescing."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from miku.api import comment
from miku.core.bili_locale import normalize_bili_locale
from miku.core.singleflight import SingleflightGroup
from miku.state import cache_get_stale, cache_minutes, cache_set

_comments_sf: SingleflightGroup[CommentFetchResult] = SingleflightGroup()
_sub_comments_sf: SingleflightGroup[dict[str, Any]] = SingleflightGroup()


@dataclass(slots=True)
class CommentFetchResult:
    """Structured result for cached or live top-level comment fetches."""

    data: dict[str, Any]
    comments_closed: bool = False
    closed_code: int | None = None
    from_cache: bool = False
    stale: bool = False


def empty_comments_payload() -> dict[str, Any]:
    return {"page": {"count": 0}, "replies": [], "next_offset": "", "is_end": True}


def _coerce_non_negative_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = int(value)
    except TypeError, ValueError:
        return default
    return max(0, parsed)


def normalize_main_comments_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return empty_comments_payload()
    raw_page = payload.get("page")
    page_info = dict(raw_page) if isinstance(raw_page, dict) else {}
    page_info["count"] = _coerce_non_negative_int(page_info.get("count"), 0)

    raw_replies = payload.get("replies")
    replies: list[dict[str, Any]] = []
    if isinstance(raw_replies, list):
        for item in raw_replies:
            if not isinstance(item, dict):
                continue
            if "rcount" in item:
                replies.append({**item, "rcount": _coerce_non_negative_int(item.get("rcount"), 0)})
            else:
                replies.append(dict(item))

    normalized: dict[str, Any] = {
        **payload,
        "page": page_info,
        "replies": replies,
    }
    if "next_offset" in payload:
        raw_offset = payload.get("next_offset")
        normalized["next_offset"] = raw_offset if isinstance(raw_offset, str) else ""
    if "is_end" in payload:
        normalized["is_end"] = bool(payload.get("is_end", True))
    if "mode" in payload:
        raw_mode = payload.get("mode")
        normalized["mode"] = raw_mode if isinstance(raw_mode, int) and not isinstance(raw_mode, bool) else 3
    return normalized


def _comment_cache_ttl_seconds() -> int:
    return max(0, cache_minutes("comment_minutes", 5)) * 60


def _resolve_type_value(type_: Any) -> int:
    return int(type_.value) if isinstance(type_, Enum) else int(type_)


def _resolve_mode_value(order: Any) -> int:
    order_value = order.value if isinstance(order, Enum) else order
    return 2 if order_value == comment.OrderType.TIME.value else 3


def _build_main_cache_key(
    oid_numeric: int,
    type_value: int,
    mode: int,
    locale_norm: str | None,
    next_offset: str,
) -> str:
    locale_key = locale_norm or "default"
    offset_hash = hashlib.sha256(next_offset.encode("utf-8")).hexdigest()
    return f"comments:main:{oid_numeric}:{type_value}:{mode}:{locale_key}:{offset_hash}"


def _build_sub_cache_key(
    oid_numeric: int,
    type_value: int,
    root_rpid: int,
    page_index: int,
    locale_norm: str | None,
) -> str:
    locale_key = locale_norm or "default"
    return f"comments:sub:{oid_numeric}:{type_value}:{root_rpid}:{page_index}:{locale_key}"


def _is_cacheable_comments_payload(payload: Any, *, first_page: bool) -> bool:
    if not isinstance(payload, dict):
        return False
    replies = payload.get("replies")
    page = payload.get("page")
    if not isinstance(replies, list) or not isinstance(page, dict):
        return False
    count = page.get("count", 0)
    if first_page and isinstance(count, int) and count > 0 and not replies:
        return False
    return True


def _parse_cached_main_entry(entry: Any, *, stale: bool = False) -> CommentFetchResult | None:
    if not isinstance(entry, dict):
        return None
    comments_data = entry.get("comments")
    if not isinstance(comments_data, dict):
        return None
    closed = bool(entry.get("comments_closed", False))
    closed_code = entry.get("closed_code")
    if not isinstance(closed_code, int):
        closed_code = None
    return CommentFetchResult(
        data=normalize_main_comments_payload(comments_data),
        comments_closed=closed,
        closed_code=closed_code,
        from_cache=True,
        stale=stale,
    )


def _parse_cached_sub_entry(entry: Any, *, stale: bool = False) -> dict[str, Any] | None:
    del stale
    if not isinstance(entry, dict):
        return None
    comments_data = entry.get("comments")
    return comments_data if isinstance(comments_data, dict) else None


async def _lookup_cached_entry[T](
    cache_key: str,
    ttl_seconds: int,
    parser: Callable[..., T | None],
) -> tuple[T | None, T | None]:
    if ttl_seconds <= 0:
        return None, None
    cached_raw, is_stale = await cache_get_stale(cache_key, ttl_seconds)
    parsed = parser(cached_raw, stale=is_stale)
    if parsed is None:
        return None, None
    if not is_stale:
        return parsed, None
    return None, parsed


async def _run_comment_singleflight[T](
    sf: SingleflightGroup[T],
    cache_key: str,
    loader: Callable[[], Awaitable[T]],
    *,
    timeout: float | None,
    stale_fallback: T | None,
) -> T:
    try:
        if timeout is not None:
            async with asyncio.timeout(timeout):
                return await sf.do(cache_key, loader)
        return await sf.do(cache_key, loader)
    except Exception:
        if stale_fallback is not None:
            return stale_fallback
        raise


async def get_comments_cached(
    oid: Any,
    type_: Any,
    page_index: int = 1,
    order: Any = comment.OrderType.TIME,
    *,
    credential: Any = None,
    next_offset: str = "",
    timeout: float | None = None,
    bili_locale: str | None = None,
) -> CommentFetchResult:
    """Fetch top-level comments with Redis caching, stale fallback, and singleflight."""
    oid_numeric = await comment._ensure_numeric_oid(oid)
    type_value = _resolve_type_value(type_)
    mode = _resolve_mode_value(order)
    locale_norm = normalize_bili_locale(bili_locale)
    offset_str = next_offset if isinstance(next_offset, str) else ""
    cache_key = _build_main_cache_key(oid_numeric, type_value, mode, locale_norm, offset_str)
    ttl_seconds = _comment_cache_ttl_seconds()

    fresh_result, stale_result = await _lookup_cached_entry(cache_key, ttl_seconds, _parse_cached_main_entry)
    if fresh_result is not None:
        return fresh_result

    async def _load() -> CommentFetchResult:
        kwargs: dict[str, Any] = {}
        if offset_str:
            kwargs["next_offset"] = offset_str
        if locale_norm:
            kwargs["bili_locale"] = locale_norm
        if credential is not None:
            kwargs["credential"] = credential

        try:
            raw = await comment.get_comments(oid_numeric, type_, page_index, order, **kwargs)
            if not isinstance(raw, dict):
                raise ValueError("Invalid comment payload")
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code in comment.COMMENTS_CLOSED_CODES:
                closed_payload = empty_comments_payload()
                if ttl_seconds > 0:
                    await cache_set(
                        cache_key,
                        {
                            "comments": closed_payload,
                            "comments_closed": True,
                            "closed_code": int(code),
                        },
                        ttl_seconds,
                    )
                return CommentFetchResult(
                    data=closed_payload,
                    comments_closed=True,
                    closed_code=int(code),
                    from_cache=False,
                    stale=False,
                )
            raise

        normalized = normalize_main_comments_payload(raw)
        if (
            ttl_seconds > 0
            and isinstance(raw.get("page"), dict)
            and isinstance(raw.get("replies"), list)
            and _is_cacheable_comments_payload(normalized, first_page=not offset_str)
        ):
            await cache_set(
                cache_key,
                {"comments": normalized, "comments_closed": False},
                ttl_seconds,
            )
        return CommentFetchResult(
            data=normalized,
            comments_closed=False,
            closed_code=None,
            from_cache=False,
            stale=False,
        )

    return await _run_comment_singleflight(
        _comments_sf,
        cache_key,
        _load,
        timeout=timeout,
        stale_fallback=stale_result,
    )


async def get_sub_comments_cached(
    oid: Any,
    root_rpid: int,
    type_: Any = 1,
    page_index: int = 1,
    *,
    credential: Any = None,
    timeout: float | None = None,
    bili_locale: str | None = None,
) -> dict[str, Any]:
    """Fetch sub-comments with Redis caching, stale fallback, and singleflight."""
    page_num = comment._validate_page_index(page_index)
    oid_numeric = await comment._ensure_numeric_oid(oid)
    type_value = _resolve_type_value(type_)
    root_int = int(root_rpid)
    locale_norm = normalize_bili_locale(bili_locale)
    cache_key = _build_sub_cache_key(oid_numeric, type_value, root_int, page_num, locale_norm)
    ttl_seconds = _comment_cache_ttl_seconds()

    fresh_data, stale_data = await _lookup_cached_entry(cache_key, ttl_seconds, _parse_cached_sub_entry)
    if fresh_data is not None:
        return fresh_data

    async def _load() -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if locale_norm:
            kwargs["bili_locale"] = locale_norm
        if credential is not None:
            kwargs["credential"] = credential

        raw = await comment.get_sub_comments(oid_numeric, root_int, type_value, page_num, **kwargs)
        if not isinstance(raw, dict):
            raise ValueError("Invalid sub-comment payload")

        if ttl_seconds > 0 and _is_cacheable_comments_payload(raw, first_page=page_num == 1):
            await cache_set(cache_key, {"comments": raw}, ttl_seconds)
        return raw

    return await _run_comment_singleflight(
        _sub_comments_sf,
        cache_key,
        _load,
        timeout=timeout,
        stale_fallback=stale_data,
    )


def clear_comment_singleflight() -> None:
    """Clear in-flight singleflight entries for comment fetches."""
    _comments_sf.clear()
    _sub_comments_sf.clear()
