# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared Redis-backed user profile cache service with singleflight coalescing."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from miku.api import user
from miku.api.exceptions import ArgsException, is_risk_error
from miku.api.validation import parse_positive_id
from miku.core.singleflight import BoundedNegativeCache, SingleflightGroup
from miku.state import appcred, cache_get_stale, cache_minutes, cache_set

_user_profile_sf: SingleflightGroup[UserProfileFetchResult] = SingleflightGroup()
_user_profile_neg_cache = BoundedNegativeCache(ttl_seconds=60.0)


@dataclass(slots=True)
class UserProfileFetchResult:
    """Structured result for cached or live user profile lookups."""

    data: dict[str, Any] | None
    from_cache: bool = False
    stale: bool = False
    degraded: bool = False
    risk_controlled: bool = False
    error: Exception | None = None


def user_profile_cache_key(mid: int | str) -> str:
    return f"user:profile:v1:{str(mid).strip()}"


def is_cacheable_user_profile(uinfo: Any) -> bool:
    return isinstance(uinfo, dict) and bool(uinfo.get("name") or uinfo.get("face"))


def _default_profile_ttl_seconds() -> int:
    return max(0, cache_minutes("space_minutes", 5)) * 60


async def get_user_profile_cached(
    mid: int | str,
    *,
    credential: Any = None,
    cache_ttl: int | None = None,
    timeout: float | None = None,
    allow_negative_cache: bool = True,
) -> UserProfileFetchResult:
    """Fetch a user profile with per-mid Redis caching, stale fallback, and singleflight."""
    if mid is None:
        return UserProfileFetchResult(data=None)
    if isinstance(mid, str):
        mid_trimmed = mid.strip()
        if not mid_trimmed:
            return UserProfileFetchResult(data=None)
        mid_input: int | str = mid_trimmed
    else:
        mid_input = mid

    try:
        mid_int = parse_positive_id(mid_input, "uid")
    except ArgsException as exc:
        return UserProfileFetchResult(data=None, error=exc)
    mid_str = str(mid_int)

    ttl_seconds = _default_profile_ttl_seconds() if cache_ttl is None else max(0, int(cache_ttl))
    cache_key = user_profile_cache_key(mid_str)
    cred = appcred if credential is None else credential

    stale_profile: dict[str, Any] | None = None
    if ttl_seconds > 0 and allow_negative_cache:
        neg = _user_profile_neg_cache.get(mid_str)
        if isinstance(neg, dict):
            cached_stale = neg.get("stale_profile")
            if is_cacheable_user_profile(cached_stale):
                return UserProfileFetchResult(
                    data=cached_stale,
                    from_cache=True,
                    stale=True,
                    degraded=True,
                    risk_controlled=bool(neg.get("risk_controlled")),
                )
            return UserProfileFetchResult(
                data=None,
                from_cache=False,
                stale=False,
                degraded=bool(neg.get("degraded")),
                risk_controlled=bool(neg.get("risk_controlled")),
            )

    if ttl_seconds > 0:
        cached_raw, is_stale = await cache_get_stale(cache_key, ttl_seconds)
        if is_cacheable_user_profile(cached_raw):
            if not is_stale:
                return UserProfileFetchResult(data=cached_raw, from_cache=True, stale=False)
            stale_profile = cached_raw

    async def _load() -> UserProfileFetchResult:
        if ttl_seconds > 0 and allow_negative_cache:
            neg_inner = _user_profile_neg_cache.get(mid_str)
            if isinstance(neg_inner, dict):
                cached_stale = neg_inner.get("stale_profile")
                if is_cacheable_user_profile(cached_stale):
                    return UserProfileFetchResult(
                        data=cached_stale,
                        from_cache=True,
                        stale=True,
                        degraded=True,
                        risk_controlled=bool(neg_inner.get("risk_controlled")),
                    )
                return UserProfileFetchResult(
                    data=None,
                    from_cache=False,
                    stale=False,
                    degraded=bool(neg_inner.get("degraded")),
                    risk_controlled=bool(neg_inner.get("risk_controlled")),
                )

        try:
            u = user.User(mid_int, credential=cred)
            uinfo = await u.get_user_info()
        except Exception as exc:
            risk_ctrl = is_risk_error(exc)
            if (
                ttl_seconds > 0
                and allow_negative_cache
                and (stale_profile is not None or not isinstance(exc, TimeoutError))
            ):
                _user_profile_neg_cache.set(
                    mid_str,
                    {
                        "stale_profile": stale_profile,
                        "degraded": True if stale_profile else risk_ctrl,
                        "risk_controlled": risk_ctrl,
                    },
                )
            if stale_profile is not None:
                return UserProfileFetchResult(
                    data=stale_profile,
                    from_cache=True,
                    stale=True,
                    degraded=True,
                    risk_controlled=risk_ctrl,
                    error=exc,
                )
            return UserProfileFetchResult(
                data=None,
                from_cache=False,
                stale=False,
                degraded=risk_ctrl,
                risk_controlled=risk_ctrl,
                error=exc,
            )

        local_degraded = bool(getattr(u, "_degraded", False))
        if is_cacheable_user_profile(uinfo):
            _user_profile_neg_cache.delete(mid_str)
            if ttl_seconds > 0:
                await cache_set(cache_key, uinfo, ttl_seconds)
            return UserProfileFetchResult(
                data=uinfo,
                from_cache=False,
                stale=False,
                degraded=local_degraded,
                risk_controlled=local_degraded,
            )

        if stale_profile is not None:
            if ttl_seconds > 0 and allow_negative_cache:
                _user_profile_neg_cache.set(
                    mid_str,
                    {"stale_profile": stale_profile, "degraded": True, "risk_controlled": local_degraded},
                )
            return UserProfileFetchResult(
                data=stale_profile,
                from_cache=True,
                stale=True,
                degraded=True,
                risk_controlled=local_degraded,
            )

        if ttl_seconds > 0 and allow_negative_cache:
            _user_profile_neg_cache.set(
                mid_str,
                {"stale_profile": None, "degraded": local_degraded, "risk_controlled": local_degraded},
            )
        valid_fallback = uinfo if isinstance(uinfo, dict) and uinfo else None
        return UserProfileFetchResult(
            data=valid_fallback,
            from_cache=False,
            stale=False,
            degraded=local_degraded,
            risk_controlled=local_degraded,
        )

    try:
        if timeout is not None:
            async with asyncio.timeout(timeout):
                return await _user_profile_sf.do(mid_str, _load)
        return await _user_profile_sf.do(mid_str, _load)
    except TimeoutError as exc:
        if stale_profile is not None:
            if ttl_seconds > 0 and allow_negative_cache:
                _user_profile_neg_cache.set(
                    mid_str,
                    {
                        "stale_profile": stale_profile,
                        "degraded": True,
                        "risk_controlled": False,
                    },
                )
            return UserProfileFetchResult(
                data=stale_profile,
                from_cache=True,
                stale=True,
                degraded=True,
                risk_controlled=False,
                error=exc,
            )
        return UserProfileFetchResult(
            data=None,
            from_cache=False,
            stale=False,
            degraded=False,
            risk_controlled=False,
            error=exc,
        )


def clear_user_profile_cache() -> None:
    """Clear in-flight singleflight entries and negative cache for user profiles."""
    _user_profile_sf.clear()
    _user_profile_neg_cache.clear()
