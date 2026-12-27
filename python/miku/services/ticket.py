# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bilibili ticket management for API and CDN stream requests.

Guarantees ticket isolation invariant: bili_ticket is never attached to web
API cookies and is provided exclusively as x-bili-ticket on raw CDN proxy streams.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from miku.api.client import get_bili_ticket
from miku.core.coercion import coerce_int
from miku.services.cache import run_with_breaker


class TicketManager:
    """Manages Bilibili's x-bili-ticket (JWT) for API and CDN requests."""

    _ticket: str | None = None
    _expiry: int = 0
    _lock = asyncio.Lock()
    _redis_lock = asyncio.Lock()
    _inflight: asyncio.Task[str | None] | None = None
    _generation: int = 0
    _inflight_gen: int = 0
    _redis_seq: int = 0
    _redis_applied_seq: int = 0
    _fail_until: float = 0.0
    TICKET_FAIL_COOLDOWN: float = 30.0
    _bg_tasks: set[asyncio.Task] = set()

    @classmethod
    def _next_redis_seq(cls) -> int:
        cls._redis_seq += 1
        return cls._redis_seq

    @classmethod
    def _track_task(cls, task: asyncio.Task) -> asyncio.Task:
        cls._bg_tasks.add(task)
        task.add_done_callback(cls._bg_tasks.discard)
        return task

    @classmethod
    def _spawn_redis_task(cls, coro) -> asyncio.Task:
        return cls._track_task(asyncio.create_task(coro))

    @classmethod
    async def _delete_ticket_in_redis(
        cls,
        redis_client: Any,
        expected_gen: int,
        expected_seq: int | None = None,
    ) -> None:
        async with cls._redis_lock:
            if expected_gen != cls._generation:
                return
            if expected_seq is not None:
                if expected_seq <= cls._redis_applied_seq:
                    return
                cls._redis_applied_seq = expected_seq
            await run_with_breaker(
                redis_client,
                lambda: redis_client.delete("miku_bili_ticket", "miku_bili_ticket_expiry"),
            )

    @classmethod
    async def _cache_ticket_in_redis(
        cls,
        redis_client: Any,
        ticket: str,
        expiry_ts: int,
        expected_gen: int,
        expected_seq: int | None = None,
    ) -> None:
        async with cls._redis_lock:
            if expected_gen != cls._generation:
                return
            if expected_seq is not None:
                if expected_seq <= cls._redis_applied_seq:
                    return
                cls._redis_applied_seq = expected_seq
            real_ttl = expiry_ts - int(time.time())
            if real_ttl <= 0:
                return

            async def _write() -> None:
                pipe = redis_client.pipeline(transaction=False)
                pipe.setex("miku_bili_ticket", real_ttl, ticket)
                pipe.setex("miku_bili_ticket_expiry", real_ttl, str(expiry_ts))
                await pipe.execute()

            await run_with_breaker(redis_client, _write)

    @classmethod
    def _generate_trace_id(cls) -> str:
        """Generate a random x-bili-trace-id (Base64 hex string)."""
        return os.urandom(32).hex()

    @classmethod
    def _generate_session_id(cls) -> str:
        """Generate a random session_id (32-character hex)."""
        return os.urandom(16).hex()

    @classmethod
    async def _fetch_new_ticket(cls, cred: Any = None) -> tuple[str | None, int]:
        """Fetch a fresh ticket; publication is guarded by get_ticket's generation."""
        del cred
        try:
            import miku.state as shared

            fetch_fn = getattr(shared, "get_bili_ticket", get_bili_ticket)
            ticket, expiry_ts = await fetch_fn(None)
        except Exception as e:
            print(f"[Ticket] Error fetching ticket from upstream: {e}")
            return None, 0

        if not ticket:
            return None, 0

        return ticket, expiry_ts

    @classmethod
    async def _run_fetch(
        cls,
        force_refresh: bool,
        redis_client: Any,
        fetch_gen: int,
    ) -> str | None:
        ticket: str | None = None
        expiry_ts: int = 0
        cached = False
        task_cancelled = False
        try:
            if force_refresh:
                if redis_client:
                    delete_seq = cls._next_redis_seq()
                    cls._spawn_redis_task(cls._delete_ticket_in_redis(redis_client, fetch_gen, delete_seq))
            else:
                cached_ticket, cached_expiry = None, None
                if redis_client:
                    pair = await run_with_breaker(
                        redis_client,
                        lambda: redis_client.mget("miku_bili_ticket", "miku_bili_ticket_expiry"),
                    )
                    if isinstance(pair, (list, tuple)) and len(pair) == 2:
                        cached_ticket, cached_expiry = pair

                cached_expiry_int = coerce_int(cached_expiry, default=0)
                if cached_ticket and cached_expiry_int and int(time.time()) < cached_expiry_int - 60:
                    cached = True
                    ticket, expiry_ts = cached_ticket, cached_expiry_int
                    return ticket

            ticket, raw_expiry = await cls._fetch_new_ticket(None)
            expiry_ts = coerce_int(raw_expiry, default=0)
            return ticket
        except asyncio.CancelledError:
            task_cancelled = True
            raise
        finally:
            if cls._inflight is asyncio.current_task():
                cls._inflight = None
            if fetch_gen == cls._generation:
                if ticket:
                    cls._ticket = ticket
                    cls._expiry = expiry_ts
                    cls._fail_until = 0.0
                elif not task_cancelled:
                    cls._fail_until = time.time() + cls.TICKET_FAIL_COOLDOWN

            if ticket and not cached and redis_client and fetch_gen == cls._generation:
                write_seq = cls._next_redis_seq()
                cls._spawn_redis_task(cls._cache_ticket_in_redis(redis_client, ticket, expiry_ts, fetch_gen, write_seq))

    @classmethod
    async def get_ticket(
        cls,
        force_refresh: bool = False,
        cred: Any = None,
        redis_client: Any = None,
    ) -> str | None:
        """Retrieve the active bili_ticket, using local memory, Redis, or upstream refresh."""
        del cred
        if redis_client is None:
            import miku.state as shared

            redis_client = shared.appredis

        async with cls._lock:
            now = int(time.time())
            if not force_refresh:
                if cls._ticket and now < cls._expiry - 60:
                    return cls._ticket

                if time.time() < cls._fail_until:
                    return None

            else:
                from miku.api.client import refresh_bili_ticket

                refresh_bili_ticket()
                cls._generation += 1
                cls._ticket = None
                cls._expiry = 0

            current_gen = cls._generation
            inflight_gen = cls._inflight_gen
            if cls._inflight is None or cls._inflight.done() or inflight_gen != current_gen:
                task = cls._track_task(asyncio.create_task(cls._run_fetch(force_refresh, redis_client, current_gen)))
                cls._inflight = task
                cls._inflight_gen = current_gen
            else:
                task = cls._inflight

        return await asyncio.shield(task)

    @classmethod
    async def attach_cdn_headers(
        cls,
        headers: dict[str, str],
        cred: Any = None,
        *,
        conf: dict[str, Any] | None = None,
        copy: bool = False,
    ) -> dict[str, str]:
        """Attach x-bili-ticket, session/trace IDs, and CDN credential headers (never Cookie)."""
        from miku.services.credential import apply_cdn_cred_headers

        target = dict(headers) if copy else headers
        ticket = await cls.get_ticket()
        target["session_id"] = cls._generate_session_id()
        target["x-bili-trace-id"] = cls._generate_trace_id()
        apply_cdn_cred_headers(target, cred, ticket, conf=conf)
        return target

    @classmethod
    async def refresh_cdn_headers(
        cls,
        headers: dict[str, str],
        *,
        copy: bool = False,
    ) -> dict[str, str]:
        """Force-refresh x-bili-ticket and rotate session/trace IDs on CDN headers."""
        target = dict(headers) if copy else headers
        target.pop("cookie", None)
        target.pop("Cookie", None)
        ticket = await cls.get_ticket(force_refresh=True)
        if ticket:
            target["x-bili-ticket"] = ticket
        else:
            target.pop("x-bili-ticket", None)
        target["session_id"] = cls._generate_session_id()
        target["x-bili-trace-id"] = cls._generate_trace_id()
        return target
