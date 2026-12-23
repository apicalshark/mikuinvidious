# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for atomic multi-bucket Redis Lua rate limiting and round-trip guarantees."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.core.rate_limit as rate_limit
from miku.core.rate_limit import RateLimiter
from redis.asyncio import Redis


class _CountingRedisProxy:
    """Wraps a real redis.asyncio.Redis client to count network round-trips."""

    def __init__(self, client: Redis, rtt_seconds: float = 0.0):
        self._client = client
        self._rtt = rtt_seconds
        self.round_trips = 0
        self.script_calls = 0
        self.pipeline_calls = 0
        self.zrem_calls = 0
        self.zrange_calls = 0
        self.zremrangebyscore_calls = 0
        self.zcard_calls = 0

    def reset_counts(self) -> None:
        self.round_trips = 0
        self.script_calls = 0
        self.pipeline_calls = 0
        self.zrem_calls = 0
        self.zrange_calls = 0
        self.zremrangebyscore_calls = 0
        self.zcard_calls = 0

    def register_script(self, script: str):
        real_script = self._client.register_script(script)

        async def wrapped_script(*args, **kwargs):
            if self._rtt > 0:
                await asyncio.sleep(self._rtt)
            self.round_trips += 1
            self.script_calls += 1
            return await real_script(*args, **kwargs)

        return wrapped_script

    def pipeline(self, *args, **kwargs):
        real_pipe = self._client.pipeline(*args, **kwargs)
        proxy = self

        class _CountingPipeline:
            def __getattr__(self, name):
                return getattr(real_pipe, name)

            async def execute(self, *e_args, **e_kwargs):
                if proxy._rtt > 0:
                    await asyncio.sleep(proxy._rtt)
                proxy.round_trips += 1
                proxy.pipeline_calls += 1
                return await real_pipe.execute(*e_args, **e_kwargs)

        return _CountingPipeline()

    async def zrem(self, *args, **kwargs):
        self.round_trips += 1
        self.zrem_calls += 1
        return await self._client.zrem(*args, **kwargs)

    async def zrange(self, *args, **kwargs):
        self.round_trips += 1
        self.zrange_calls += 1
        return await self._client.zrange(*args, **kwargs)

    async def zremrangebyscore(self, *args, **kwargs):
        self.round_trips += 1
        self.zremrangebyscore_calls += 1
        return await self._client.zremrangebyscore(*args, **kwargs)

    async def zcard(self, *args, **kwargs):
        self.round_trips += 1
        self.zcard_calls += 1
        return await self._client.zcard(*args, **kwargs)


class TestRateLimitMultiBucketMemory(unittest.IsolatedAsyncioTestCase):
    async def test_in_memory_inner_rejection_preserves_outer_quota(self):
        limiter = RateLimiter(None)

        for _ in range(2):
            allowed, info = await limiter.is_allowed_many([("ip:outer", 10, 60), ("ip:inner", 2, 60)])
            self.assertTrue(allowed)
            self.assertEqual(info["limit"], 2)

        allowed, info = await limiter.is_allowed_many([("ip:outer", 10, 60), ("ip:inner", 2, 60)])
        self.assertFalse(allowed)
        self.assertEqual(info["limit"], 2)
        self.assertEqual(info["remaining"], 0)
        self.assertGreaterEqual(info["retry_after"], 1)

        self.assertEqual(await limiter.get_current_usage("ip:outer", 60), 2)
        self.assertEqual(await limiter.get_current_usage("ip:inner", 60), 2)

    async def test_custom_limiter_without_batch_method_falls_back_to_is_allowed(self):
        from quart import Quart

        class _SingleOnlyLimiter:
            def __init__(self):
                self.calls = []

            async def is_allowed(self, bucket_id, limit, window):
                self.calls.append((bucket_id, limit, window))
                return True, {"remaining": limit - 1, "reset": 123, "limit": limit}

        app = Quart("test_custom_limiter_fallback")
        app.after_request(rate_limit.add_rate_limit_headers)

        async def _outer(req):
            return "outer-bucket"

        async def _inner(req):
            return "inner-bucket"

        @app.route("/multi")
        @rate_limit.rate_limits(
            {"limit": 300, "window": 60, "key_func": _outer},
            {"limit": 100, "window": 60, "key_func": _inner},
        )
        async def multi():
            return "ok"

        custom = _SingleOnlyLimiter()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": True}),
            patch.object(rate_limit, "get_rate_limiter", return_value=custom),
        ):
            client = app.test_client()
            resp = await client.get("/multi")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers["X-RateLimit-Limit"], "100")
            self.assertEqual(resp.headers["X-RateLimit-Remaining"], "99")
            self.assertEqual(custom.calls, [("outer-bucket", 300, 60), ("inner-bucket", 100, 60)])

    async def test_get_current_usage_uses_single_pipeline(self):
        mock_redis = MagicMock()
        mock_pipe = MagicMock()
        mock_pipe.execute = AsyncMock(return_value=[0, 7])
        mock_redis.pipeline.return_value = mock_pipe
        mock_redis.zremrangebyscore = AsyncMock()
        mock_redis.zcard = AsyncMock()

        limiter = RateLimiter(mock_redis)
        usage = await limiter.get_current_usage("127.0.0.1:/usage", 60)

        self.assertEqual(usage, 7)
        mock_redis.pipeline.assert_called_once_with()
        mock_pipe.zremrangebyscore.assert_called_once()
        mock_pipe.zcard.assert_called_once()
        mock_pipe.execute.assert_awaited_once()
        mock_redis.zremrangebyscore.assert_not_awaited()
        mock_redis.zcard.assert_not_awaited()


@unittest.skipUnless(shutil.which("redis-server"), "redis-server required")
class TestRateLimitRedisLua(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = f"{self.tmp.name}/redis.sock"
        self.proc = subprocess.Popen(
            ["redis-server", "--port", "0", "--unixsocket", self.sock, "--save", "", "--appendonly", "no"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.redis = Redis(unix_socket_path=self.sock, decode_responses=True)

        for _ in range(100):
            try:
                await self.redis.ping()
                break
            except OSError:
                await asyncio.sleep(0.01)
        else:
            self.fail("Redis did not start")

    async def asyncTearDown(self):
        await self.redis.aclose()
        self.proc.terminate()
        self.proc.wait(timeout=5)
        self.tmp.cleanup()

    async def test_single_bucket_allowed_and_rejected_use_one_round_trip_and_zero_writes_on_reject(self):
        proxy = _CountingRedisProxy(self.redis)
        limiter = RateLimiter(proxy)

        for idx in range(2):
            proxy.reset_counts()
            allowed, info = await limiter.is_allowed("10.0.0.1:/single", limit=2, window=60)
            self.assertTrue(allowed)
            self.assertEqual(info["limit"], 2)
            self.assertEqual(info["remaining"], 1 - idx)
            self.assertEqual(proxy.round_trips, 1)
            self.assertEqual(proxy.script_calls, 1)
            self.assertEqual(proxy.zrem_calls, 0)
            self.assertEqual(proxy.zrange_calls, 0)

        await self.redis.config_resetstat()
        proxy.reset_counts()
        allowed, info = await limiter.is_allowed("10.0.0.1:/single", limit=2, window=60)
        self.assertFalse(allowed)
        self.assertEqual(info["limit"], 2)
        self.assertEqual(info["remaining"], 0)
        self.assertGreaterEqual(info["retry_after"], 1)
        self.assertEqual(proxy.round_trips, 1)
        self.assertEqual(proxy.script_calls, 1)
        self.assertEqual(proxy.zrem_calls, 0)
        self.assertEqual(proxy.zrange_calls, 0)

        stats = await self.redis.info("commandstats")
        self.assertNotIn("cmdstat_zadd", stats)
        self.assertNotIn("cmdstat_zrem", stats)

    async def test_multi_bucket_inner_rejection_uses_one_round_trip_and_preserves_outer_quota(self):
        proxy = _CountingRedisProxy(self.redis)
        limiter = RateLimiter(proxy)

        for idx in range(2):
            proxy.reset_counts()
            allowed, info = await limiter.is_allowed_many([("10.0.0.2:outer", 10, 60), ("10.0.0.2:inner", 2, 60)])
            self.assertTrue(allowed)
            self.assertEqual(info["limit"], 2)
            self.assertEqual(info["remaining"], 1 - idx)
            self.assertEqual(proxy.round_trips, 1)

        await self.redis.config_resetstat()
        proxy.reset_counts()
        allowed, info = await limiter.is_allowed_many([("10.0.0.2:outer", 10, 60), ("10.0.0.2:inner", 2, 60)])
        self.assertFalse(allowed)
        self.assertEqual(info["limit"], 2)
        self.assertEqual(info["remaining"], 0)
        self.assertGreaterEqual(info["retry_after"], 1)
        self.assertEqual(proxy.round_trips, 1)
        self.assertEqual(proxy.script_calls, 1)

        stats = await self.redis.info("commandstats")
        self.assertNotIn("cmdstat_zadd", stats)
        self.assertNotIn("cmdstat_zrem", stats)

        proxy.reset_counts()
        self.assertEqual(await limiter.get_current_usage("10.0.0.2:outer", 60), 2)
        self.assertEqual(proxy.round_trips, 1)
        self.assertEqual(proxy.pipeline_calls, 1)
        self.assertEqual(proxy.zremrangebyscore_calls, 0)
        self.assertEqual(proxy.zcard_calls, 0)
        self.assertEqual(await limiter.get_current_usage("10.0.0.2:inner", 60), 2)

    async def test_high_frequency_media_routes_execute_one_redis_round_trip(self):
        import miku.dash.stream as dash_stream
        from miku.app import app

        proxy = _CountingRedisProxy(self.redis)
        limiter = RateLimiter(proxy)
        now = int(time.time())

        with (
            patch.dict(
                rate_limit.appconf["rate_limit"],
                {"enabled": True, "limits": {"proxy": {"limit": 1, "window": 60}}},
            ),
            patch.object(rate_limit, "get_rate_limiter", return_value=limiter),
            patch.object(rate_limit, "_peer_is_trusted_proxy", return_value=True),
        ):
            client = app.test_client()

            proxy.reset_counts()
            resp_dash_unsigned = await client.get(
                "/proxy/dash/invalid!/0/video/80/1",
                headers={"X-Real-IP": "198.51.100.10"},
            )
            self.assertEqual(resp_dash_unsigned.status_code, 403)
            self.assertEqual(proxy.round_trips, 0)

            async with app.test_request_context(
                "/proxy/dash/invalid!/0/video/80/1",
                headers={"X-Real-IP": "198.51.100.10", "Range": "bytes=0-100"},
            ):
                proxy.reset_counts()
                resp = await dash_stream._proxy_dash_impl("invalid!", 0, "video", 80, 1)
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(proxy.round_trips, 1)

            dash_inner_redis_key = f"{limiter.prefix}198.51.100.10:/proxy/dash/invalid!/0/video/80/1:bytes=0-100"
            await self.redis.zadd(dash_inner_redis_key, {f"seed:{i}": now for i in range(99)})
            async with app.test_request_context(
                "/proxy/dash/invalid!/0/video/80/1",
                headers={"X-Real-IP": "198.51.100.10", "Range": "bytes=0-100"},
            ):
                proxy.reset_counts()
                resp_dash_429 = await dash_stream._proxy_dash_impl("invalid!", 0, "video", 80, 1)
                self.assertEqual(resp_dash_429.status_code, 429)
                self.assertEqual(proxy.round_trips, 1)
                self.assertIn("Retry-After", resp_dash_429.headers)
            self.assertEqual(await limiter.get_current_usage("198.51.100.10:dash", 60), 1)

            proxy.reset_counts()
            resp_hls = await client.get(
                "/proxy/live_hls?sig=bad&u=https://example.com/a.m3u8",
                headers={"X-Real-IP": "198.51.100.11"},
            )
            self.assertEqual(resp_hls.status_code, 403)
            self.assertEqual(proxy.round_trips, 1)
            self.assertEqual(resp_hls.headers["X-RateLimit-Limit"], "120")
            self.assertEqual(resp_hls.headers["X-RateLimit-Remaining"], "119")

            hls_inner_redis_key = f"{limiter.prefix}198.51.100.11:live_hls:bad"
            await self.redis.zadd(hls_inner_redis_key, {f"seed:{i}": now for i in range(119)})
            proxy.reset_counts()
            resp_hls_429 = await client.get(
                "/proxy/live_hls?sig=bad&u=https://example.com/a.m3u8",
                headers={"X-Real-IP": "198.51.100.11"},
            )
            self.assertEqual(resp_hls_429.status_code, 429)
            self.assertEqual(proxy.round_trips, 1)
            self.assertIn("Retry-After", resp_hls_429.headers)
            self.assertEqual(await limiter.get_current_usage("198.51.100.11:live_hls", 60), 1)

            proxy.reset_counts()
            resp_main_1 = await client.get(
                "/proxy/unknown/item",
                headers={"X-Real-IP": "198.51.100.12"},
            )
            self.assertEqual(resp_main_1.status_code, 418)
            self.assertEqual(proxy.round_trips, 1)
            self.assertEqual(resp_main_1.headers["X-RateLimit-Limit"], "1")
            self.assertEqual(resp_main_1.headers["X-RateLimit-Remaining"], "0")

            proxy.reset_counts()
            resp_main_2 = await client.get(
                "/proxy/unknown/item",
                headers={"X-Real-IP": "198.51.100.12"},
            )
            self.assertEqual(resp_main_2.status_code, 429)
            self.assertEqual(proxy.round_trips, 1)
            self.assertIn("Retry-After", resp_main_2.headers)
            self.assertEqual(resp_main_2.headers["X-RateLimit-Limit"], "1")
            self.assertEqual(resp_main_2.headers["X-RateLimit-Remaining"], "0")
            self.assertEqual(await limiter.get_current_usage("198.51.100.12:proxy", 60), 1)

    async def test_simulated_latency_benchmark_reduces_round_trips_to_one(self):
        rtt = 0.005
        proxy = _CountingRedisProxy(self.redis, rtt_seconds=rtt)
        limiter = RateLimiter(proxy)

        async def legacy_stacked_check(outer_id: str, outer_limit: int, inner_id: str, inner_limit: int):
            now = int(time.time())
            window = 60
            for bucket_id, limit in ((outer_id, outer_limit), (inner_id, inner_limit)):
                redis_key = f"legacy:{bucket_id}"
                member = f"{now}:{time.time_ns()}"
                pipe = proxy.pipeline()
                pipe.zadd(redis_key, {member: now})
                pipe.zremrangebyscore(redis_key, 0, now - window)
                pipe.zcard(redis_key)
                pipe.expire(redis_key, window + 1)
                results = await pipe.execute()
                if results[2] > limit:
                    await asyncio.sleep(rtt)
                    await proxy.zrem(redis_key, member)
                    await asyncio.sleep(rtt)
                    await proxy.zrange(redis_key, 0, 0, withscores=True)
                    return False
            return True

        proxy.reset_counts()
        t0 = time.perf_counter()
        self.assertTrue(await legacy_stacked_check("bench:o", 10, "bench:i", 1))
        legacy_allowed_rtts = proxy.round_trips
        self.assertFalse(await legacy_stacked_check("bench:o", 10, "bench:i", 1))
        legacy_total_rtts = proxy.round_trips
        legacy_elapsed = time.perf_counter() - t0

        proxy.reset_counts()
        t1 = time.perf_counter()
        allowed_1, _ = await limiter.is_allowed_many([("bench2:o", 10, 60), ("bench2:i", 1, 60)])
        self.assertTrue(allowed_1)
        lua_allowed_rtts = proxy.round_trips
        allowed_2, _ = await limiter.is_allowed_many([("bench2:o", 10, 60), ("bench2:i", 1, 60)])
        self.assertFalse(allowed_2)
        lua_total_rtts = proxy.round_trips
        lua_elapsed = time.perf_counter() - t1

        self.assertEqual(legacy_allowed_rtts, 2)
        self.assertEqual(legacy_total_rtts, 6)
        self.assertEqual(lua_allowed_rtts, 1)
        self.assertEqual(lua_total_rtts, 2)
        self.assertLess(lua_elapsed, legacy_elapsed * 0.6)


if __name__ == "__main__":
    unittest.main()
