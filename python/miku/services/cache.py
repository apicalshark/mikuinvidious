# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Redis-backed application caching with stale-while-revalidate support."""

from __future__ import annotations

import functools
import re
import time
from collections.abc import Sequence
from typing import Any

import pydantic_core
from quart import request

from miku.core.config import CACHE_SCHEMA_VERSION, CACHE_STALE_GRACE_SECONDS
from miku.core.singleflight import Singleflight


def safe_json_loads(data: str | bytes, default: Any = None) -> Any:
    """Safely parse JSON with validation for dict or list."""
    if not data:
        return default
    try:
        parsed = pydantic_core.from_json(data, allow_inf_nan=False)
        if not isinstance(parsed, (dict, list)):
            return default
        return parsed
    except UnicodeDecodeError, ValueError:
        return default


def versioned_key(key: str, version: int = CACHE_SCHEMA_VERSION) -> str:
    """Namespace a cache key with the payload-schema version."""
    if re.match(r"miku_v[0-9]+:", key):
        return key
    return f"miku_v{version}:{key}"


async def cache_get(redis_client, key: str, max_age_seconds: float) -> dict[str, Any] | None:
    """Return the cached payload dict if fresh, else None.

    Entries carry a ``fetched_at`` stamp; readers older than their own
    max-age treat the entry as expired. Anything unreadable (Redis down,
    corrupt JSON, legacy entries without a stamp, pre-versioning keys) is
    a silent miss so the caller falls back to live data instead of 500ing.
    """
    try:
        raw = await redis_client.get(versioned_key(key))
    except Exception:
        return None
    data = safe_json_loads(raw, default=None)
    if not isinstance(data, dict):
        return None
    try:
        age = time.time() - float(data.get("fetched_at", 0))
    except TypeError, ValueError:
        return None
    if age < 0 or age > max_age_seconds:
        return None
    return data


async def cache_mget(
    redis_client,
    keys: Sequence[str],
    max_age_seconds: float,
) -> list[dict[str, Any] | None]:
    """Return fresh cached payload dicts for keys in a single Redis MGET call."""
    key_list = list(keys)
    if not key_list:
        return []
    try:
        raws = await redis_client.mget([versioned_key(k) for k in key_list])
    except Exception:
        return [None] * len(key_list)
    if not isinstance(raws, (list, tuple)) or len(raws) != len(key_list):
        return [None] * len(key_list)
    now = time.time()
    results: list[dict[str, Any] | None] = []
    for raw in raws:
        data = safe_json_loads(raw, default=None) if raw is not None else None
        if not isinstance(data, dict):
            results.append(None)
            continue
        try:
            age = now - float(data.get("fetched_at", 0))
        except TypeError, ValueError:
            results.append(None)
            continue
        if not (0 <= age <= max_age_seconds):
            results.append(None)
            continue
        results.append(data)
    return results


async def cache_get_stale(
    redis_client,
    key: str,
    max_age_seconds: float,
    stale_window_seconds: float = CACHE_STALE_GRACE_SECONDS,
) -> tuple[dict[str, Any] | None, bool]:
    """Return ``(payload, is_stale)`` for fresh-or-expired entries.

    Fresh entries (age <= max_age) come back with ``is_stale=False``;
    expired-but-intact entries within the stale window come back with
    ``is_stale=True`` for degraded serving when upstream fails; anything
    older/unreadable returns ``(None, False)``.
    """
    try:
        raw = await redis_client.get(versioned_key(key))
    except Exception:
        return None, False
    data = safe_json_loads(raw, default=None)
    if not isinstance(data, dict):
        return None, False
    try:
        age = time.time() - float(data.get("fetched_at", 0))
    except TypeError, ValueError:
        return None, False
    if age < 0 or age > max_age_seconds + stale_window_seconds:
        return None, False
    return data, age > max_age_seconds


async def cache_set(redis_client, key: str, payload: dict[str, Any], ttl_seconds: int) -> None:
    """Store a payload dict with a fetched_at stamp; failures are silent.

    Redis expiry is freshness TTL plus the stale-serve grace window so
    expired entries remain available to cache_get_stale.
    """
    if ttl_seconds <= 0 or not isinstance(payload, dict):
        return
    try:
        payload = dict(payload)
        payload["fetched_at"] = time.time()
        raw = pydantic_core.to_json(payload, inf_nan_mode="null")
        await redis_client.set(
            versioned_key(key),
            raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw),
            ex=ttl_seconds + CACHE_STALE_GRACE_SECONDS,
        )
    except Exception:
        pass


class SimpleCache:
    """View-level cache decorator with singleflight coalescing."""

    def __init__(self, redis_client=None) -> None:
        self._redis = redis_client
        self._singleflight: Singleflight[Any] = Singleflight()

    @property
    def redis(self):
        if self._redis is not None:
            return self._redis
        import miku.state as shared

        return shared.appredis

    def cached(self, timeout: int = 300, key_prefix: str = "view/%s"):
        """Decorator to serve cached HTML or render once across concurrent misses."""

        def decorator(f):
            @functools.wraps(f)
            async def decorated_function(*args, **kwargs):
                cache_key = versioned_key(key_prefix % request.full_path)

                try:
                    cached_val = await self.redis.get(cache_key)
                    if cached_val:
                        return cached_val
                except Exception:
                    pass

                async def _render():
                    response = await f(*args, **kwargs)
                    if isinstance(response, str):
                        try:
                            await self.redis.setex(cache_key, timeout, response)
                        except Exception:
                            pass
                    return response

                return await self._singleflight.execute(cache_key, _render)

            return decorated_function

        return decorator
