# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Degraded-dependency behaviour on the playback path.

Three failures used to turn a 120ms fragment into seconds of stall:

* a Redis GET against an unreachable server cost the client's full retry
  budget (measured 3.7s) because redis-py defaults to 10 exponential retries;
* the dash payload lived only in Redis, so every fragment paid that budget and
  the manifest route raised (measured 7054ms/fragment, 4708ms -> 500);
* a failed ticket refresh had no cooldown, so each fragment retried the
  upstream POST (measured 93ms).

These tests pin the fixes: a bounded client, a process-memory payload copy with
a Redis failure cooldown, a ticket failure cooldown, and stale-while-revalidate
DNS so a cold lookup never sits inline on a fragment.
"""

import asyncio
import contextlib
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.core.dns_cache as dns_cache
import miku.dash.fetch as dash_fetch
import miku.services.cache as svc_cache
import miku.state as shared


def _payload(expiry_offset: int = 7200, host: str = "upos-sz-mirrorcosov") -> dict:
    """Minimal playurl payload with a signature stamp *expiry_offset* away."""
    stamp = int(time.time()) + expiry_offset
    url = f"https://{host}.bilivideo.com/x.m4s?deadline={stamp}"
    return {"dash": {"video": [{"id": 32, "base_url": url, "backup_url": []}]}}


class _DashCase(unittest.IsolatedAsyncioTestCase):
    """Shared harness: stub the video client and count Redis/upstream calls."""

    async def asyncSetUp(self):
        svc_cache._breakers.clear()
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        self.redis_gets = 0
        self.fetches = 0

    async def asyncTearDown(self):
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        svc_cache._breakers.clear()

    def _redis(self, value=None, error=None):
        async def get(key):
            self.redis_gets += 1
            if error is not None:
                raise error
            return value

        async def mget(keys):
            self.redis_gets += 1
            if error is not None:
                raise error
            return [value for _ in keys]

        redis = AsyncMock()
        redis.get = AsyncMock(side_effect=get)
        redis.mget = AsyncMock(side_effect=mget)
        redis.setex = AsyncMock()
        redis.delete = AsyncMock()
        return patch.object(dash_fetch, "appredis", redis)

    def _upstream(self, payload):
        async def fetch(_v, _idx):
            self.fetches += 1
            return payload

        @contextlib.contextmanager
        def ctx():
            # Video() validates the BV id and would build a real client: stub it.
            with (
                patch.object(dash_fetch, "video_get_dash_for_qn", fetch),
                patch.object(dash_fetch.video, "Video", lambda **_kw: object()),
            ):
                yield

        return ctx()


class DashMemoryCacheTests(_DashCase):
    async def test_second_fragment_is_served_from_memory(self):
        payload = _payload()
        with self._redis(), self._upstream(payload):
            first = await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)
            gets_after_first = self.redis_gets
            second = await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)

        self.assertEqual(first, payload)
        self.assertEqual(second, payload)
        self.assertEqual(self.fetches, 1, "second fragment must not refetch playurl")
        self.assertEqual(self.redis_gets, gets_after_first, "second fragment must not touch Redis")

    async def test_unreachable_redis_does_not_raise_and_fetches_playurl(self):
        payload = _payload()
        with self._redis(error=ConnectionError("redis down")), self._upstream(payload):
            data = await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)

        self.assertEqual(data, payload)
        self.assertEqual(self.fetches, 1)

    async def test_redis_failure_opens_a_cooldown_window(self):
        from miku.services import cache as svc_cache

        self.assertEqual(svc_cache.DEFAULT_CACHE_COOLDOWN_SECONDS, 3.0)
        payload = _payload()
        with self._redis(error=ConnectionError("redis down")), self._upstream(payload):
            await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)
            after_failure = self.redis_gets
            breaker = svc_cache._get_breaker(dash_fetch.appredis)
            self.assertIsNotNone(breaker)
            self.assertEqual(breaker.state, svc_cache.CircuitState.OPEN)
            dash_fetch._dash_mem.clear()  # force the Redis path again
            await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)

        self.assertEqual(self.redis_gets, after_failure, "a miss inside the cooldown must not call Redis again")
        self.assertEqual(self.fetches, 2, "the payload is still refetched, just without Redis")

    async def test_successful_redis_call_clears_the_cooldown(self):
        from miku.services import cache as svc_cache

        with self._redis(), self._upstream(_payload()):
            breaker = svc_cache._get_breaker(dash_fetch.appredis)
            assert breaker is not None
            breaker.state = svc_cache.CircuitState.OPEN
            breaker.open_until = time.monotonic() + 60
            await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)
            self.assertEqual(self.redis_gets, 0, "cooldown must skip Redis")

            await dash_fetch._dash_redis_get("probe")  # inside the window: skipped
            self.assertEqual(self.redis_gets, 0)

            breaker.open_until = 0.0
            await dash_fetch._load_dash_data("BV1TxxC6vEo5", 0)
            self.assertEqual(breaker.state, svc_cache.CircuitState.CLOSED)
        self.assertEqual(self.redis_gets, 1, "a live Redis is used again via a single batched MGET")

    async def test_ticket_manager_get_ticket_does_not_block_on_redis_writes(self):
        from miku.services.ticket import TicketManager

        saved = (
            TicketManager._ticket,
            TicketManager._expiry,
            TicketManager._inflight,
            TicketManager._generation,
            TicketManager._inflight_gen,
            TicketManager._fail_until,
        )
        TicketManager._ticket = None
        TicketManager._expiry = 0
        TicketManager._inflight = None
        TicketManager._fail_until = 0.0

        release_write = asyncio.Event()
        delete_started = asyncio.Event()
        write_started = asyncio.Event()

        class _SlowWritePipe:
            def setex(self, *args, **kwargs):
                return self

            async def execute(self):
                write_started.set()
                await release_write.wait()
                return [True, True]

        slow_redis = AsyncMock()
        slow_redis.mget = AsyncMock(return_value=[None, None])

        async def _slow_delete(*args, **kwargs):
            delete_started.set()
            await release_write.wait()
            return 2

        slow_redis.delete = AsyncMock(side_effect=_slow_delete)
        slow_redis.pipeline = MagicMock(return_value=_SlowWritePipe())

        try:
            with patch.object(
                TicketManager,
                "_fetch_new_ticket",
                AsyncMock(return_value=("fresh_jwt", int(time.time()) + 3600)),
            ):
                t1 = await asyncio.wait_for(
                    TicketManager.get_ticket(force_refresh=True, redis_client=slow_redis),
                    timeout=0.5,
                )
            self.assertEqual(t1, "fresh_jwt")
            await asyncio.wait_for(delete_started.wait(), timeout=0.5)
            release_write.set()
            if TicketManager._bg_tasks:
                await asyncio.gather(*list(TicketManager._bg_tasks))
            self.assertTrue(write_started.is_set())
        finally:
            release_write.set()
            if TicketManager._bg_tasks:
                await asyncio.gather(*list(TicketManager._bg_tasks), return_exceptions=True)
            (
                TicketManager._ticket,
                TicketManager._expiry,
                TicketManager._inflight,
                TicketManager._generation,
                TicketManager._inflight_gen,
                TicketManager._fail_until,
            ) = saved

    async def test_refresh_drops_the_memory_copy(self):
        old = _payload()
        new = _payload(host="upos-sz-mirrorhw")
        with self._redis(), self._upstream(old):
            self.assertEqual(await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0), old)
        with self._redis(), self._upstream(new):
            refreshed = await dash_fetch._refresh_dash_data("BV1TxxC6vEo4", 0)
        self.assertEqual(refreshed, new)

    async def test_expired_signature_is_not_served_from_memory(self):
        stale = _payload(expiry_offset=-3600)
        fresh = _payload()
        with self._redis(), self._upstream(stale):
            await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)
        with self._redis(), self._upstream(fresh):
            data = await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)
        self.assertEqual(data["dash"]["video"][0]["base_url"], fresh["dash"]["video"][0]["base_url"])
        self.assertEqual(self.fetches, 2)

    async def test_cache_write_failure_still_returns_the_payload(self):
        payload = _payload()

        async def down(*_a, **_k):
            raise ConnectionError("redis down")

        redis = AsyncMock()
        redis.get = AsyncMock(side_effect=down)
        redis.setex = AsyncMock(side_effect=down)
        with patch.object(dash_fetch, "appredis", redis), self._upstream(payload):
            data = await dash_fetch._load_dash_data("BV1TxxC6vEo4", 0)
        self.assertEqual(data, payload)


class RedisClientBoundTests(unittest.TestCase):
    def test_client_has_a_bounded_retry_budget(self):
        import redis.asyncio as aredis
        from miku.services.redis import (
            REDIS_HEALTH_CHECK_INTERVAL,
            REDIS_POOL_MAX_CONNECTIONS,
            REDIS_POOL_TIMEOUT,
        )

        pool = shared.appredis.connection_pool
        self.assertIsInstance(pool, aredis.BlockingConnectionPool)
        self.assertEqual(pool.max_connections, REDIS_POOL_MAX_CONNECTIONS)
        self.assertEqual(pool.timeout, REDIS_POOL_TIMEOUT)
        kwargs = pool.connection_kwargs
        self.assertEqual(kwargs["socket_timeout"], shared.REDIS_SOCKET_TIMEOUT)
        self.assertEqual(kwargs["socket_connect_timeout"], shared.REDIS_SOCKET_TIMEOUT)
        self.assertLessEqual(shared.REDIS_SOCKET_TIMEOUT, 2.0)
        self.assertEqual(kwargs["health_check_interval"], REDIS_HEALTH_CHECK_INTERVAL)
        self.assertIsNone(kwargs["driver_info"])
        self.assertEqual(kwargs["retry"]._retries, 0, "redis-py would retry 10x by default")

    def test_from_url_enforces_fast_fail_and_blocking_pool_settings(self):
        import redis.asyncio as aredis
        from miku.services.redis import (
            REDIS_HEALTH_CHECK_INTERVAL,
            REDIS_POOL_MAX_CONNECTIONS,
            REDIS_POOL_TIMEOUT,
            create_redis_client,
        )

        client = create_redis_client(
            {
                "redis": {
                    "redis_url": "redis://:pw@redis:6379/0?socket_timeout=30&socket_connect_timeout=30",
                }
            }
        )
        pool = client.connection_pool
        self.assertIsInstance(pool, aredis.BlockingConnectionPool)
        self.assertEqual(pool.max_connections, REDIS_POOL_MAX_CONNECTIONS)
        self.assertEqual(pool.timeout, REDIS_POOL_TIMEOUT)
        kwargs = pool.connection_kwargs
        self.assertEqual(kwargs["socket_timeout"], shared.REDIS_SOCKET_TIMEOUT)
        self.assertEqual(kwargs["socket_connect_timeout"], shared.REDIS_SOCKET_TIMEOUT)
        self.assertEqual(kwargs["health_check_interval"], REDIS_HEALTH_CHECK_INTERVAL)
        self.assertIsNone(kwargs["driver_info"])
        self.assertEqual(kwargs["retry"]._retries, 0)


class TicketCooldownTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        shared.TicketManager._ticket = None
        shared.TicketManager._expiry = 0
        shared.TicketManager._lock = asyncio.Lock()
        shared.TicketManager._redis_lock = asyncio.Lock()
        shared.TicketManager._inflight = None
        shared.TicketManager._generation = 0
        shared.TicketManager._inflight_gen = 0
        shared.TicketManager._fail_until = 0.0

    async def asyncTearDown(self):
        shared.TicketManager._fail_until = 0.0

    async def test_concurrent_callers_share_redis_lookup(self):
        manager = shared.TicketManager
        for cached in (False, True):
            with self.subTest(cached=cached):
                manager._lock = asyncio.Lock()
                manager._ticket = None
                started = asyncio.Event()
                release = asyncio.Event()
                expiry = int(time.time()) + 3600

                async def mget(
                    *_args,
                    started=started,
                    release=release,
                    expiry=expiry,
                    cached=cached,
                ):
                    started.set()
                    await release.wait()
                    return ("ticket", str(expiry)) if cached else (None, None)

                pipe = MagicMock()
                pipe.execute = AsyncMock()
                with (
                    patch.object(shared.appredis, "mget", AsyncMock(side_effect=mget)) as lookup,
                    patch.object(manager, "_fetch_new_ticket", AsyncMock(return_value=("ticket", expiry))) as fetch,
                    patch.object(shared.appredis, "pipeline", return_value=pipe),
                ):
                    owner = asyncio.create_task(manager.get_ticket())
                    await asyncio.wait_for(started.wait(), 1)
                    joiners = [asyncio.create_task(manager.get_ticket()) for _ in range(10)]
                    await asyncio.sleep(0)
                    self.assertIsNotNone(manager._inflight)
                    self.assertFalse(manager._lock.locked())
                    release.set()
                    results = await asyncio.wait_for(asyncio.gather(owner, *joiners), 1)
                    self.assertEqual(results, ["ticket"] * 11)
                    lookup.assert_awaited_once()
                    self.assertEqual(fetch.await_count, 0 if cached else 1)

    async def test_redis_publication_does_not_hold_state_lock(self):
        manager = shared.TicketManager
        manager._lock = asyncio.Lock()
        started = asyncio.Event()
        release = asyncio.Event()

        async def execute():
            started.set()
            await release.wait()

        pipe = MagicMock()
        pipe.execute = AsyncMock(side_effect=execute)
        with (
            patch.object(shared.appredis, "mget", AsyncMock(return_value=(None, None))),
            patch.object(manager, "_fetch_new_ticket", AsyncMock(return_value=("ticket", int(time.time()) + 3600))),
            patch.object(shared.appredis, "pipeline", return_value=pipe),
        ):
            owner = asyncio.create_task(manager.get_ticket())
            await asyncio.wait_for(started.wait(), 1)
            try:
                self.assertFalse(manager._lock.locked())
                self.assertEqual(await asyncio.wait_for(manager.get_ticket(), 1), "ticket")
            finally:
                release.set()
                await asyncio.wait_for(owner, 1)

    async def test_forced_refresh_does_not_publish_stale_fetch(self):
        manager = shared.TicketManager
        manager._lock = asyncio.Lock()
        manager._generation = 0
        manager._inflight_gen = 0
        started = [asyncio.Event(), asyncio.Event()]
        release = [asyncio.Event(), asyncio.Event()]
        calls = 0

        async def fetch(*_args):
            nonlocal calls
            index = calls
            calls += 1
            started[index].set()
            await release[index].wait()
            return ("old", "new")[index], int(time.time()) + 3600

        pipe = MagicMock()
        pipe.execute = AsyncMock()
        with (
            patch.object(shared, "get_bili_ticket", fetch),
            patch.object(shared.appredis, "mget", AsyncMock(return_value=(None, None))),
            patch.object(shared.appredis, "delete", AsyncMock()),
            patch.object(shared.appredis, "pipeline", return_value=pipe),
        ):
            old = asyncio.create_task(manager.get_ticket())
            await asyncio.wait_for(started[0].wait(), 1)
            new = asyncio.create_task(manager.get_ticket(force_refresh=True))
            await asyncio.wait_for(started[1].wait(), 1)
            joiner = asyncio.create_task(manager.get_ticket())
            await asyncio.sleep(0)
            release[0].set()
            self.assertEqual(await asyncio.wait_for(old, 1), "old")
            self.assertIsNone(manager._ticket)
            pipe.execute.assert_not_awaited()
            release[1].set()
            self.assertEqual(await asyncio.wait_for(new, 1), "new")
            self.assertEqual(await asyncio.wait_for(joiner, 1), "new")
        self.assertEqual(manager._ticket, "new")
        self.assertEqual(pipe.setex.call_args_list[0].args[2], "new")
        pipe.execute.assert_awaited_once()

    async def test_forced_refresh_fences_inflight_redis_publication(self):
        manager = shared.TicketManager
        store: dict[str, str] = {}
        old_publish_started = asyncio.Event()
        old_publish_release = asyncio.Event()
        calls = 0

        async def fetch(*_args):
            nonlocal calls
            ticket = ("old", "new")[calls]
            calls += 1
            return ticket, int(time.time()) + 3600

        async def delete(*keys):
            for k in keys:
                store.pop(k, None)

        def make_pipeline(**_kw):
            ops: list[tuple[str, str]] = []
            pipe = MagicMock()

            def setex(key, _ttl, val):
                ops.append((key, val))

            async def execute():
                if ops and ops[0][1] == "old":
                    old_publish_started.set()
                    await old_publish_release.wait()
                for key, val in ops:
                    store[key] = val

            pipe.setex = MagicMock(side_effect=setex)
            pipe.execute = AsyncMock(side_effect=execute)
            return pipe

        with (
            patch.object(shared, "get_bili_ticket", fetch),
            patch.object(shared.appredis, "mget", AsyncMock(return_value=(None, None))),
            patch.object(shared.appredis, "delete", AsyncMock(side_effect=delete)),
            patch.object(shared.appredis, "pipeline", side_effect=make_pipeline),
        ):
            old = asyncio.create_task(manager.get_ticket())
            await asyncio.wait_for(old_publish_started.wait(), 1)
            new = asyncio.create_task(manager.get_ticket(force_refresh=True))
            await asyncio.sleep(0)
            self.assertFalse(manager._lock.locked())
            self.assertEqual(await asyncio.wait_for(new, 1), "new")
            old_publish_release.set()
            self.assertEqual(await asyncio.wait_for(old, 1), "old")
            if manager._bg_tasks:
                await asyncio.wait_for(asyncio.gather(*list(manager._bg_tasks)), 1)

        self.assertEqual(manager._ticket, "new")
        self.assertEqual(store["miku_bili_ticket"], "new")

    async def test_forced_refresh_fences_queued_redis_publication(self):
        manager = shared.TicketManager
        store: dict[str, str] = {}
        calls = 0

        async def fetch(*_args):
            nonlocal calls
            ticket = ("old", "new")[calls]
            calls += 1
            return ticket, int(time.time()) + 3600

        async def delete(*keys):
            for k in keys:
                store.pop(k, None)

        def make_pipeline(**_kw):
            ops: list[tuple[str, str]] = []
            pipe = MagicMock()
            pipe.setex = MagicMock(side_effect=lambda k, _ttl, v: ops.append((k, v)))

            async def execute():
                for k, v in ops:
                    store[k] = v

            pipe.execute = AsyncMock(side_effect=execute)
            return pipe

        with (
            patch.object(shared, "get_bili_ticket", fetch),
            patch.object(shared.appredis, "mget", AsyncMock(return_value=(None, None))),
            patch.object(shared.appredis, "delete", AsyncMock(side_effect=delete)),
            patch.object(shared.appredis, "pipeline", side_effect=make_pipeline),
        ):
            await manager._redis_lock.acquire()
            try:
                old = asyncio.create_task(manager.get_ticket())
                await asyncio.sleep(0)
                new = asyncio.create_task(manager.get_ticket(force_refresh=True))
                await asyncio.sleep(0)
            finally:
                manager._redis_lock.release()

            self.assertEqual(await asyncio.wait_for(old, 1), "old")
            self.assertEqual(await asyncio.wait_for(new, 1), "new")
            if manager._bg_tasks:
                await asyncio.wait_for(asyncio.gather(*list(manager._bg_tasks)), 1)

        self.assertEqual(manager._ticket, "new")
        self.assertEqual(store["miku_bili_ticket"], "new")

    async def test_failed_refresh_is_not_retried_inside_the_window(self):
        attempts = 0

        async def failing(*_a, **_k):
            nonlocal attempts
            attempts += 1
            raise RuntimeError("ticket service down")

        with (
            patch.object(shared, "get_bili_ticket", failing),
            patch.object(shared.appredis, "mget", AsyncMock(return_value=(None, None))),
        ):
            for _ in range(3):
                self.assertIsNone(await shared.TicketManager.get_ticket())

        self.assertEqual(attempts, 1, "one upstream attempt per cooldown window")

    async def test_cooldown_expires(self):
        attempts = 0

        async def failing(*_a, **_k):
            nonlocal attempts
            attempts += 1
            raise RuntimeError("down")

        with (
            patch.object(shared, "get_bili_ticket", failing),
            patch.object(shared.appredis, "mget", AsyncMock(return_value=(None, None))),
        ):
            await shared.TicketManager.get_ticket()
            shared.TicketManager._fail_until = 0.0  # window elapsed
            await shared.TicketManager.get_ticket()

        self.assertEqual(attempts, 2)

    async def test_success_clears_the_cooldown(self):
        async def ok(*_a, **_k):
            return "ticket-value", int(time.time()) + 3600

        pipe = MagicMock()
        pipe.execute = AsyncMock(return_value=[True, True])
        with (
            patch.object(shared, "get_bili_ticket", ok),
            patch.object(shared.appredis, "mget", AsyncMock(return_value=(None, None))),
            patch.object(shared.appredis, "pipeline", lambda **_k: pipe),
        ):
            ticket = await shared.TicketManager.get_ticket()

        self.assertEqual(ticket, "ticket-value")
        self.assertEqual(shared.TicketManager._fail_until, 0.0)

    async def test_owner_cancellation_delivers_ticket_to_surviving_waiters(self):
        manager = shared.TicketManager
        started = asyncio.Event()
        release = asyncio.Event()
        attempts = 0

        async def fetch(*_args):
            nonlocal attempts
            attempts += 1
            started.set()
            await release.wait()
            return "recovered-ticket", int(time.time()) + 3600

        pipe = MagicMock()
        pipe.execute = AsyncMock()
        with (
            patch.object(shared, "get_bili_ticket", fetch),
            patch.object(shared.appredis, "mget", AsyncMock(return_value=(None, None))),
            patch.object(shared.appredis, "pipeline", return_value=pipe),
        ):
            owner = asyncio.create_task(manager.get_ticket())
            await asyncio.wait_for(started.wait(), 1)
            joiner = asyncio.create_task(manager.get_ticket())
            await asyncio.sleep(0)

            owner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await owner

            release.set()
            self.assertEqual(await asyncio.wait_for(joiner, 1), "recovered-ticket")
            self.assertIsNone(manager._inflight)
            self.assertEqual(manager._fail_until, 0.0)
            self.assertEqual(attempts, 1)

            ticket = await asyncio.wait_for(manager.get_ticket(), 1)
            self.assertEqual(ticket, "recovered-ticket")
            self.assertEqual(attempts, 1)

    async def test_force_refresh_delayed_delete_does_not_erase_fresh_redis_write(self):
        manager = shared.TicketManager
        redis_store: dict[str, str] = {
            "miku_bili_ticket": "stale-ticket",
            "miku_bili_ticket_expiry": str(int(time.time()) + 100),
        }
        delayed_coros: list = []

        class FakeRedis:
            async def delete(self, *keys):
                for k in keys:
                    redis_store.pop(k, None)

            def pipeline(self, transaction=False):
                del transaction
                ops: list[tuple[str, str]] = []

                class Pipe:
                    def setex(self, key, _ttl, value):
                        ops.append((key, value))

                    async def execute(self):
                        for k, v in ops:
                            redis_store[k] = v
                        return [True] * len(ops)

                return Pipe()

        def capture_spawn(coro):
            delayed_coros.append(coro)
            return asyncio.create_task(asyncio.sleep(0))

        fresh_expiry = int(time.time()) + 3600
        with (
            patch.object(manager, "_spawn_redis_task", side_effect=capture_spawn),
            patch.object(manager, "_fetch_new_ticket", AsyncMock(return_value=("fresh-ticket", fresh_expiry))),
        ):
            ticket = await manager.get_ticket(force_refresh=True, redis_client=FakeRedis())

        self.assertEqual(ticket, "fresh-ticket")
        self.assertEqual(len(delayed_coros), 2)
        await delayed_coros[1]
        await delayed_coros[0]
        self.assertEqual(redis_store.get("miku_bili_ticket"), "fresh-ticket")
        self.assertEqual(redis_store.get("miku_bili_ticket_expiry"), str(fresh_expiry))

    async def test_corrupt_cached_expiry_falls_through_to_upstream_fetch(self):
        manager = shared.TicketManager
        pipe = MagicMock()
        pipe.execute = AsyncMock()
        expiry = int(time.time()) + 3600
        with (
            patch.object(shared.appredis, "mget", AsyncMock(return_value=("stale", "bad"))),
            patch.object(manager, "_fetch_new_ticket", AsyncMock(return_value=("fresh-ticket", expiry))) as fetch,
            patch.object(shared.appredis, "pipeline", return_value=pipe),
        ):
            ticket = await manager.get_ticket()

        self.assertEqual(ticket, "fresh-ticket")
        fetch.assert_awaited_once()


class DnsStaleWhileRevalidateTests(unittest.IsolatedAsyncioTestCase):
    HOST = "upos-sz-mirrorcosov.bilivideo.com"

    async def asyncSetUp(self):
        dns_cache.clear_cache()
        self.lookups = 0
        self.info = [(2, 1, 6, "", ("203.0.113.7", 0))]

    async def asyncTearDown(self):
        dns_cache.clear_cache()

    def _lookup(self, fail_after=None):
        def blocking(hostname, *a, **k):
            self.lookups += 1
            if fail_after is not None and self.lookups > fail_after:
                raise OSError("resolver down")
            return self.info

        return blocking

    async def _settle_refresh(self):
        """Wait (bounded, no fixed sleep) for the background task to finish."""
        task = dns_cache._refreshing.get(self.HOST)
        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), 2.0)

    async def test_stale_entry_is_served_then_revalidated(self):
        clock = [1000.0]
        with (
            patch.object(dns_cache.time, "monotonic", lambda: clock[0]),
            patch.object(dns_cache.socket, "getaddrinfo", self._lookup()),
        ):
            first = await dns_cache.resolve_host(self.HOST)
            self.assertEqual(self.lookups, 1)

            clock[0] += dns_cache.DNS_CACHE_TTL - 1
            self.assertEqual(await dns_cache.resolve_host(self.HOST), first)
            self.assertEqual(self.lookups, 1, "inside the TTL must not resolve again")

            clock[0] += 2  # expired, still inside the grace window
            self.assertEqual(await dns_cache.resolve_host(self.HOST), first)
            await self._settle_refresh()

        self.assertEqual(self.lookups, 2, "background revalidation must run")

    async def test_entry_past_the_grace_blocks_on_a_lookup(self):
        clock = [2000.0]
        with (
            patch.object(dns_cache.time, "monotonic", lambda: clock[0]),
            patch.object(dns_cache.socket, "getaddrinfo", self._lookup()),
        ):
            await dns_cache.resolve_host(self.HOST)
            clock[0] += dns_cache.DNS_CACHE_TTL + dns_cache.DNS_STALE_GRACE + 1
            await dns_cache.resolve_host(self.HOST)
        self.assertEqual(self.lookups, 2, "a too-stale entry must be resolved again inline")

    async def test_failed_revalidation_keeps_the_previous_answer(self):
        clock = [3000.0]
        with (
            patch.object(dns_cache.time, "monotonic", lambda: clock[0]),
            patch.object(dns_cache.socket, "getaddrinfo", self._lookup(fail_after=1)),
        ):
            first = await dns_cache.resolve_host(self.HOST)
            clock[0] += dns_cache.DNS_CACHE_TTL + 1
            self.assertEqual(await dns_cache.resolve_host(self.HOST), first)
            await self._settle_refresh()
        self.assertEqual(self.lookups, 2)

    async def test_owner_cancellation_preserves_joiner_and_clears_inflight(self):
        import threading

        thread_started = threading.Event()
        thread_release = threading.Event()

        def slow_lookup(*_a, **_k):
            thread_started.set()
            thread_release.wait(timeout=2.0)
            return self.info

        with patch.object(dns_cache.socket, "getaddrinfo", slow_lookup):
            owner = asyncio.create_task(dns_cache.resolve_host(self.HOST))
            while not thread_started.is_set():
                await asyncio.sleep(0.005)
            joiner = asyncio.create_task(dns_cache.resolve_host(self.HOST))
            await asyncio.sleep(0)

            owner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await owner
            self.assertTrue(dns_cache._dns_sf.is_in_flight(self.HOST))
            thread_release.set()
            self.assertEqual(await asyncio.wait_for(joiner, 1), self.info)
            self.assertFalse(dns_cache._dns_sf.is_in_flight(self.HOST))

    async def test_clear_cache_cancels_pending_inflight_and_skips_stale_store(self):
        import threading

        thread_started = threading.Event()
        thread_release = threading.Event()

        def slow_lookup(*_a, **_k):
            thread_started.set()
            thread_release.wait(timeout=2.0)
            return self.info

        with patch.object(dns_cache.socket, "getaddrinfo", slow_lookup):
            owner = asyncio.create_task(dns_cache.resolve_host(self.HOST))
            while not thread_started.is_set():
                await asyncio.sleep(0.005)
            joiner = asyncio.create_task(dns_cache.resolve_host(self.HOST))
            await asyncio.sleep(0)

            dns_cache.clear_cache()
            self.assertEqual(dns_cache._dns_sf.in_flight_count, 0)
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(joiner, 1)
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(owner, 1)
            thread_release.set()
            await asyncio.sleep(0)
            self.assertNotIn(self.HOST, dns_cache._cache)


class TestSSRFHelpers(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dns_cache.clear_cache()

    async def asyncTearDown(self):
        dns_cache.clear_cache()

    def test_is_public_ip_rejects_private_special_multicast_and_mapped(self):
        blocked = [
            "127.0.0.1",
            "10.0.0.1",
            "172.16.0.1",
            "192.168.1.1",
            "169.254.169.254",
            "100.64.0.1",
            "0.0.0.0",
            "224.0.0.1",
            "::1",
            "::",
            "fe80::1",
            "fc00::1",
            "ff02::1",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "::ffff:10.0.0.1",
            "::ffff:224.0.0.1",
            "not-an-ip",
        ]
        for addr in blocked:
            self.assertFalse(dns_cache.is_public_ip(addr), f"expected {addr} to be blocked")

        for addr in ("1.1.1.1", "8.8.8.8", "2606:4700:4700::1111"):
            self.assertTrue(dns_cache.is_public_ip(addr), f"expected {addr} to be public")

    def test_is_allowed_url_host(self):
        domains = (".hdslb.com", "bilivideo.com")
        self.assertEqual(dns_cache.is_allowed_url_host("https://i0.hdslb.com./pic.jpg", domains), "i0.hdslb.com")
        self.assertEqual(dns_cache.is_allowed_url_host("http://bilivideo.com/a.m4s", domains), "bilivideo.com")

        for bad in (
            "ftp://i0.hdslb.com/x",
            "file:///etc/passwd",
            "https://user@i0.hdslb.com/x",
            "https://user:pass@i0.hdslb.com/x",
            "https://i0.hdslb.com/a\r\nb",
            "https://evil.com/x",
            "https://hdslb.com.evil.com/x",
            "",
        ):
            self.assertIsNone(dns_cache.is_allowed_url_host(bad, domains), f"expected {bad!r} to fail")

    async def test_is_safe_public_url_cached_and_uncached(self):
        domains = (".bilivideo.com",)
        public_info = [(2, 1, 6, "", ("1.1.1.1", 0))]
        private_info = [(2, 1, 6, "", ("::ffff:127.0.0.1", 0))]

        with patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info) as mock_gai:
            self.assertTrue(
                await dns_cache.is_safe_public_url("https://upos-sz.bilivideo.com/x.m4s", domains, use_dns_cache=True)
            )
            self.assertTrue(
                await dns_cache.is_safe_public_url("https://upos-sz.bilivideo.com/x.m4s", domains, use_dns_cache=True)
            )
            self.assertEqual(mock_gai.call_count, 1)

            self.assertTrue(
                await dns_cache.is_safe_public_url("https://upos-sz.bilivideo.com/x.m4s", domains, use_dns_cache=False)
            )
            self.assertEqual(mock_gai.call_count, 2)

        with patch.object(dns_cache.socket, "getaddrinfo", return_value=private_info):
            self.assertFalse(
                await dns_cache.is_safe_public_url("https://upos-sz.bilivideo.com/x.m4s", domains, use_dns_cache=False)
            )


class TestDNSClearOwnership(unittest.IsolatedAsyncioTestCase):
    async def test_cleared_lookup_cannot_overwrite_replacement(self):
        dns_cache.clear_cache()
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def lookup(*args):
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                await release.wait()
                return ["old"]
            return ["new"]

        try:
            with patch.object(dns_cache.asyncio, "to_thread", side_effect=lookup):
                old = asyncio.create_task(dns_cache.resolve_host("test.example"))
                await started.wait()
                dns_cache.clear_cache()
                self.assertEqual(await dns_cache.resolve_host("test.example"), ["new"])
                stamp = dns_cache._cache["test.example"][0]
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await old
                self.assertEqual(dns_cache._cache["test.example"], (stamp, ["new"]))
        finally:
            dns_cache.clear_cache()


class TestProxyLiveDisconnectRedisOutage(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        svc_cache._breakers.clear()

    async def asyncTearDown(self):
        svc_cache._breakers.clear()

    async def test_proxy_live_disconnect_cleans_in_memory_stream_when_redis_errors(self):
        import miku.media.proxy as proxy
        import redis.exceptions
        from miku.app import app

        removed = []

        class FakeStream:
            def __init__(self):
                self.clients = {"cid-outage-1": object()}

            def remove_client(self, cid, reason=""):
                removed.append((cid, reason))
                self.clients.pop(cid, None)

        fake_stream = FakeStream()
        redis_get = AsyncMock(side_effect=redis.exceptions.ConnectionError("redis down"))
        client = app.test_client()

        with (
            patch.object(proxy.appredis, "get", redis_get),
            patch.dict(proxy.live_manager.streams, {"https://live.example/s.flv": fake_stream}, clear=True),
        ):
            resp = await client.post(
                "/proxy/live/disconnect?room_id=100&cid=cid-outage-1",
                headers={"Sec-Fetch-Site": "same-origin"},
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0][0], "cid-outage-1")
        self.assertEqual(redis_get.await_count, 0)


class ProgressiveDurlRedisOutageTests(_DashCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        dash_fetch._durl_mem.clear()

    async def asyncTearDown(self):
        dash_fetch._durl_mem.clear()
        await super().asyncTearDown()

    async def test_durl_cache_and_resolve_survive_redis_outage(self):
        import redis.exceptions

        redis_err = redis.exceptions.ConnectionError("Redis down")
        down_redis = AsyncMock()
        down_redis.get = AsyncMock(side_effect=redis_err)
        down_redis.setex = AsyncMock(side_effect=redis_err)

        play_data = {
            "quality": 64,
            "support_formats": [{"quality": 64, "new_description": "720P"}],
            "durl": [
                {"url": "https://upos-sz-mirrorcos.bilivideo.com/v64.mp4?e=1", "backup_url": ["https://bak/v64.mp4"]}
            ],
        }

        async def fake_fetch_single(_v, _idx, qn, **_kw):
            return {
                "quality": qn,
                "durl": [{"url": f"https://upos-sz-mirrorcos.bilivideo.com/v{qn}.mp4?e=1", "backup_url": []}],
            }

        with (
            patch.object(dash_fetch, "appredis", down_redis),
            patch.object(dash_fetch, "_fetch_single_durl", side_effect=fake_fetch_single),
        ):
            entry = await dash_fetch._cache_durl_entry("BV1durlTest1", 0, 64, "720P", play_data)
            self.assertEqual(entry, {"quality": 64, "new_description": "720P", "ext": ".mp4"})

            supported = await dash_fetch.fetch_durl_supported_src(object(), "BV1durlTest1", 0, play_data=play_data)
            self.assertEqual(len(supported), 1)
            self.assertEqual(supported[0]["quality"], 64)

            url, qn, ext = await dash_fetch._resolve_durl_download(object(), "BV1durlTest1", 0, 64, play_data=play_data)
            self.assertEqual(url, "https://upos-sz-mirrorcos.bilivideo.com/v64.mp4?e=1")
            self.assertEqual(qn, 64)
            self.assertEqual(ext, ".mp4")

    async def test_resolve_durl_download_refreshes_stale_key_when_redis_is_healthy(self):
        import json

        stale_url = "https://upos-sz-mirrorcos.bilivideo.com/stale64.mp4?e=1"
        fresh_url = "https://upos-sz-mirrorcos.bilivideo.com/fresh64.mp4?e=2"
        store: dict[str, bytes] = {
            "mikuinv_BV1durlTest2_0": json.dumps([{"quality": 64, "new_description": "720P", "ext": ".mp4"}]).encode(),
        }
        dash_fetch._durl_mem_put("mikuinv_BV1durlTest2_0_64", stale_url)

        async def fake_get(cache_key):
            return store.get(cache_key)

        async def fake_setex(cache_key, _ttl, value):
            store[cache_key] = value.encode() if isinstance(value, str) else value

        healthy_redis = AsyncMock()
        healthy_redis.get = AsyncMock(side_effect=fake_get)
        healthy_redis.setex = AsyncMock(side_effect=fake_setex)

        fetch_calls = 0

        async def fake_fetch_single(_v, _idx, qn, **_kw):
            nonlocal fetch_calls
            fetch_calls += 1
            return {"quality": qn, "durl": [{"url": fresh_url, "backup_url": []}]}

        play_data = {
            "quality": 64,
            "support_formats": [{"quality": 64, "new_description": "720P"}],
            "durl": [{"url": stale_url, "backup_url": []}],
        }

        with (
            patch.object(dash_fetch, "appredis", healthy_redis),
            patch.object(dash_fetch, "_fetch_single_durl", side_effect=fake_fetch_single),
        ):
            url, qn, ext = await dash_fetch._resolve_durl_download(object(), "BV1durlTest2", 0, 64, play_data=play_data)

        self.assertEqual(url, fresh_url)
        self.assertEqual(qn, 64)
        self.assertEqual(ext, ".mp4")
        self.assertEqual(fetch_calls, 1)

    async def test_dns_cache_force_refresh_skips_cached_entry_and_coalesces_singleflight(self):
        import asyncio
        import socket
        import threading

        from miku.core import dns_cache

        dns_cache.clear_cache()
        self.addCleanup(dns_cache.clear_cache)

        old_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))]
        new_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("2.2.2.2", 0))]
        dns_cache._cache["refresh-test.example"] = (dns_cache.time.monotonic(), old_info)

        calls = 0
        started = threading.Event()
        release = threading.Event()

        def fake_getaddrinfo(host, port, family, socktype):
            nonlocal calls
            calls += 1
            started.set()
            release.wait(timeout=2.0)
            return new_info

        with patch.object(dns_cache.socket, "getaddrinfo", side_effect=fake_getaddrinfo):
            # Normal resolve hits warm cache
            cached = await dns_cache.resolve_host("refresh-test.example")
            self.assertEqual(cached, old_info)
            self.assertEqual(calls, 0)

            # Concurrent force_refresh=True bypasses warm cache and coalesces into 1 lookup
            t1 = asyncio.create_task(dns_cache.resolve_host("refresh-test.example", force_refresh=True))
            t2 = asyncio.create_task(dns_cache.resolve_host("refresh-test.example", force_refresh=True))
            await asyncio.to_thread(started.wait, 1.0)
            release.set()
            r1, r2 = await asyncio.gather(t1, t2)

        self.assertEqual(r1, new_info)
        self.assertEqual(r2, new_info)
        self.assertEqual(calls, 1)


if __name__ == "__main__":
    unittest.main()
