# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Redis-backed application caching with stale-while-revalidate support."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import time
import weakref
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any

import pydantic_core
import redis.exceptions as redis_exceptions

from miku.core.config import CACHE_SCHEMA_VERSION, CACHE_STALE_GRACE_SECONDS

_log = logging.getLogger(__name__)
_monotonic = time.monotonic

DEFAULT_CACHE_COOLDOWN_SECONDS = 30.0

_CONNECTIVITY_ERRORS: tuple[type[BaseException], ...] = (
    ConnectionError,
    TimeoutError,
    OSError,
    redis_exceptions.ConnectionError,
    redis_exceptions.TimeoutError,
    redis_exceptions.BusyLoadingError,
    redis_exceptions.MaxConnectionsError,
)


class CircuitState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


def _parse_cooldown(raw: Any, default: float = DEFAULT_CACHE_COOLDOWN_SECONDS) -> float:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        val = float(raw)
    except TypeError, ValueError:
        return default
    if not math.isfinite(val) or val < 0:
        return default
    return val


def _env_cooldown_seconds() -> float:
    raw = os.environ.get("REDIS_CACHE_COOLDOWN_SECONDS")
    if raw is None:
        return DEFAULT_CACHE_COOLDOWN_SECONDS
    return _parse_cooldown(raw, DEFAULT_CACHE_COOLDOWN_SECONDS)


class _CacheCircuitBreaker:
    __slots__ = ("cooldown_seconds", "open_until", "probe_in_flight", "state")

    def __init__(self, cooldown_seconds: float | None = None) -> None:
        self.state: CircuitState = CircuitState.CLOSED
        self.open_until: float = 0.0
        self.probe_in_flight: bool = False
        self.cooldown_seconds: float | None = cooldown_seconds

    def effective_cooldown(self) -> float:
        if self.cooldown_seconds is not None:
            return self.cooldown_seconds
        return _env_cooldown_seconds()

    def allow_request(self) -> tuple[bool, bool]:
        if self.effective_cooldown() <= 0.0:
            if self.state is not CircuitState.CLOSED:
                self.state = CircuitState.CLOSED
                self.open_until = 0.0
                self.probe_in_flight = False
            return True, False

        if self.state is CircuitState.CLOSED:
            return True, False

        if self.state is CircuitState.OPEN:
            if _monotonic() < self.open_until:
                return False, False
            self.state = CircuitState.HALF_OPEN
            self.probe_in_flight = True
            return True, True

        if self.probe_in_flight:
            return False, False
        self.probe_in_flight = True
        return True, True

    def on_success(self, is_probe: bool) -> None:
        if is_probe and self.state is CircuitState.HALF_OPEN:
            self.state = CircuitState.CLOSED
            self.open_until = 0.0
            self.probe_in_flight = False
            _log.info("[Cache] Redis circuit breaker CLOSED; caching resumed.")

    def on_connectivity_error(self, exc: BaseException, is_probe: bool) -> None:
        cooldown = self.effective_cooldown()
        if cooldown <= 0.0:
            if is_probe:
                self.state = CircuitState.CLOSED
                self.open_until = 0.0
                self.probe_in_flight = False
            return

        prev_state = self.state
        self.state = CircuitState.OPEN
        self.open_until = _monotonic() + cooldown
        self.probe_in_flight = False
        if prev_state is CircuitState.CLOSED:
            _log.warning(
                "[Cache] Redis circuit breaker OPEN (%s); skipping cache for %gs.",
                type(exc).__name__,
                cooldown,
            )

    def on_probe_cancelled(self) -> None:
        cooldown = self.effective_cooldown()
        self.probe_in_flight = False
        if cooldown <= 0.0:
            self.state = CircuitState.CLOSED
            self.open_until = 0.0
            return
        self.state = CircuitState.OPEN
        self.open_until = _monotonic() + cooldown

    def on_non_connectivity_error(self, is_probe: bool) -> None:
        if is_probe:
            self.probe_in_flight = False


_breakers: weakref.WeakKeyDictionary[Any, _CacheCircuitBreaker] = weakref.WeakKeyDictionary()


def _get_breaker(redis_client: Any) -> _CacheCircuitBreaker | None:
    if redis_client is None:
        return None
    try:
        breaker = _breakers.get(redis_client)
        if breaker is None:
            breaker = _CacheCircuitBreaker()
            _breakers[redis_client] = breaker
        return breaker
    except TypeError:
        return None


def configure_cache_cooldown(redis_client: Any, cooldown_seconds: float | None) -> None:
    """Bind a per-client outage cooldown (in seconds; 0 disables the breaker)."""
    breaker = _get_breaker(redis_client)
    if breaker is None:
        return
    breaker.cooldown_seconds = None if cooldown_seconds is None else _parse_cooldown(cooldown_seconds)


def _allow_cache_call(redis_client: Any) -> tuple[_CacheCircuitBreaker | None, bool, bool]:
    breaker = _get_breaker(redis_client)
    if breaker is None:
        return None, True, False
    allowed, is_probe = breaker.allow_request()
    return breaker, allowed, is_probe


def _record_cache_error(breaker: _CacheCircuitBreaker | None, exc: Exception, is_probe: bool) -> None:
    if breaker is None:
        return
    if isinstance(exc, _CONNECTIVITY_ERRORS):
        breaker.on_connectivity_error(exc, is_probe)
    else:
        breaker.on_non_connectivity_error(is_probe)


def _record_probe_cancelled(breaker: _CacheCircuitBreaker | None, is_probe: bool) -> None:
    if is_probe and breaker is not None:
        breaker.on_probe_cancelled()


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
    breaker, allowed, is_probe = _allow_cache_call(redis_client)
    if not allowed:
        return None
    try:
        raw = await redis_client.get(versioned_key(key))
    except asyncio.CancelledError:
        _record_probe_cancelled(breaker, is_probe)
        raise
    except Exception as exc:
        _record_cache_error(breaker, exc, is_probe)
        return None
    if breaker is not None:
        breaker.on_success(is_probe)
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
    breaker, allowed, is_probe = _allow_cache_call(redis_client)
    if not allowed:
        return [None] * len(key_list)
    try:
        raws = await redis_client.mget([versioned_key(k) for k in key_list])
    except asyncio.CancelledError:
        _record_probe_cancelled(breaker, is_probe)
        raise
    except Exception as exc:
        _record_cache_error(breaker, exc, is_probe)
        return [None] * len(key_list)
    if breaker is not None:
        breaker.on_success(is_probe)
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
    breaker, allowed, is_probe = _allow_cache_call(redis_client)
    if not allowed:
        return None, False
    try:
        raw = await redis_client.get(versioned_key(key))
    except asyncio.CancelledError:
        _record_probe_cancelled(breaker, is_probe)
        raise
    except Exception as exc:
        _record_cache_error(breaker, exc, is_probe)
        return None, False
    if breaker is not None:
        breaker.on_success(is_probe)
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
    breaker, allowed, is_probe = _allow_cache_call(redis_client)
    if not allowed:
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
    except asyncio.CancelledError:
        _record_probe_cancelled(breaker, is_probe)
        raise
    except Exception as exc:
        _record_cache_error(breaker, exc, is_probe)
        return
    if breaker is not None:
        breaker.on_success(is_probe)


async def cache_mset(
    redis_client,
    items: Mapping[str, dict[str, Any]],
    ttl_seconds: int,
) -> None:
    """Store multiple payload dicts in one non-transactional Redis pipeline; failures are silent."""
    if ttl_seconds <= 0 or not isinstance(items, Mapping) or not items:
        return
    if not any(isinstance(payload, dict) for payload in items.values()):
        return
    breaker, allowed, is_probe = _allow_cache_call(redis_client)
    if not allowed:
        return
    try:
        now = time.time()
        expiry = ttl_seconds + CACHE_STALE_GRACE_SECONDS
        encoded: list[tuple[str, str]] = []
        for entry_key, payload in items.items():
            if not isinstance(payload, dict):
                continue
            stamped = dict(payload)
            stamped["fetched_at"] = now
            raw = pydantic_core.to_json(stamped, inf_nan_mode="null")
            encoded.append(
                (
                    versioned_key(entry_key),
                    raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw),
                )
            )
        if not encoded:
            if breaker is not None and is_probe:
                breaker.on_non_connectivity_error(is_probe)
            return
        if hasattr(redis_client, "pipeline"):
            pipe = redis_client.pipeline(transaction=False)
            for vkey, value in encoded:
                pipe.set(vkey, value, ex=expiry)
            await pipe.execute()
        else:
            for vkey, value in encoded:
                await redis_client.set(vkey, value, ex=expiry)
    except asyncio.CancelledError:
        _record_probe_cancelled(breaker, is_probe)
        raise
    except Exception as exc:
        _record_cache_error(breaker, exc, is_probe)
        return
    if breaker is not None:
        breaker.on_success(is_probe)


async def cache_set_many(
    redis_client,
    entries: Mapping[str, dict[str, Any]],
    ttl_seconds: int,
) -> None:
    """Store multiple payload dicts with a fetched_at stamp in one Redis pipeline."""
    await cache_mset(redis_client, entries, ttl_seconds)
