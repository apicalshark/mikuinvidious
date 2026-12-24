# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared singleflight stale-while-revalidate cache helpers for HTML views."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from quart import Response

import miku.state as shared
from miku.core.singleflight import SingleflightGroup


def is_entry_within_ttl(entry: Any, max_age_seconds: float, *, now: float | None = None) -> bool:
    if not isinstance(entry, dict):
        return False
    fetched_at = entry.get("fetched_at")
    if fetched_at is None:
        return True
    if isinstance(fetched_at, bool):
        return False
    current_time = time.time() if now is None else now
    try:
        age = current_time - float(fetched_at)
    except TypeError, ValueError:
        return False
    return 0 <= age <= max_age_seconds


def is_nonempty_list_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and isinstance(payload.get("list"), list) and bool(payload["list"])


def html_cache_response(
    html: str,
    cache_ttl: int,
    cache_hit: bool | str,
    *,
    degraded: bool = False,
    always_response: bool = False,
) -> Response | str:
    headers: dict[str, str] = {}
    if cache_ttl > 0:
        headers["X-Cache"] = "STALE" if cache_hit == "STALE" else ("HIT" if cache_hit else "MISS")
    if degraded:
        headers["X-Degraded"] = "risk-control"
    if headers or always_response:
        return Response(html, status=200, content_type="text/html", headers=headers)
    return html


async def cached_singleflight_load(
    sf: SingleflightGroup[Any],
    cache_key: str,
    cache_ttl: int,
    fetch: Callable[[], Awaitable[Any]],
    *,
    is_valid_cached: Callable[[Any], bool],
    is_valid_fresh: Callable[[Any], bool] | None = None,
    fallback_on_unhealthy: bool = False,
    on_error: Callable[[Exception], Any] | None = None,
    normalize_loaded: Callable[[Any], Any] | None = None,
    cache_get_fn: Callable[[str, float], Awaitable[Any]] | None = None,
    cache_get_stale_fn: Callable[[str, float], Awaitable[tuple[Any, bool]]] | None = None,
    cache_set_fn: Callable[[str, dict[str, Any], int], Awaitable[None]] | None = None,
) -> tuple[Any, bool | str]:
    get_fn = shared.cache_get if cache_get_fn is None else cache_get_fn
    get_stale_fn = shared.cache_get_stale if cache_get_stale_fn is None else cache_get_stale_fn
    set_fn = shared.cache_set if cache_set_fn is None else cache_set_fn
    fresh_validator = is_valid_cached if is_valid_fresh is None else is_valid_fresh

    if cache_ttl > 0:
        cached = await get_fn(cache_key, cache_ttl)
        if isinstance(cached, dict) and is_valid_cached(cached.get("payload")):
            return cached["payload"], True

    async def _try_stale() -> tuple[Any, bool | str] | None:
        if cache_ttl > 0:
            stale_data, is_stale = await get_stale_fn(cache_key, cache_ttl)
            if isinstance(stale_data, dict) and is_valid_cached(stale_data.get("payload")):
                return stale_data["payload"], ("STALE" if is_stale else True)
        return None

    async def _load() -> tuple[Any, bool | str]:
        try:
            res = await fetch()
        except Exception as exc:
            stale_fallback = await _try_stale()
            if stale_fallback is not None:
                return stale_fallback
            if on_error is not None:
                return on_error(exc), False
            raise
        if fresh_validator(res):
            if cache_ttl > 0:
                await set_fn(cache_key, {"payload": res}, cache_ttl)
            return res, False
        if fallback_on_unhealthy:
            stale_fallback = await _try_stale()
            if stale_fallback is not None:
                return stale_fallback
        if normalize_loaded is not None:
            return normalize_loaded(res), False
        return res, False

    return await sf.do(cache_key, _load)
