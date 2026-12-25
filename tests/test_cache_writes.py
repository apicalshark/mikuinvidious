# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for cache write integrity, scan limits, and transaction bounds."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fake_redis import FakeRedis


class CacheKeyNamespace(unittest.TestCase):
    def test_only_complete_version_prefixes_are_preserved(self):
        from miku.services.cache import versioned_key

        for key in ("miku_video_42", "miku_v1", "miku_v:42", "miku_v1oops:42"):
            with self.subTest(key=key):
                self.assertEqual(versioned_key(key, version=2), f"miku_v2:{key}")
        for key in ("miku_v1:video_42", "miku_v12:video_42"):
            with self.subTest(key=key):
                self.assertEqual(versioned_key(key, version=2), key)


class CacheJsonSerialization(unittest.IsolatedAsyncioTestCase):
    def test_safe_json_loads_valid_and_malformed(self):
        from miku.services.cache import safe_json_loads

        self.assertEqual(safe_json_loads('{"k": "値"}'), {"k": "値"})
        self.assertEqual(safe_json_loads(b"[1, 2, 3]"), [1, 2, 3])
        self.assertEqual(safe_json_loads("{bad json", default={"fallback": True}), {"fallback": True})
        self.assertIsNone(safe_json_loads('{"fetched_at":NaN,"title":"cached"}'))
        self.assertIsNone(safe_json_loads('{"fetched_at":Infinity}'))
        self.assertIsNone(safe_json_loads('"scalar"'))
        self.assertIsNone(safe_json_loads(b"123"))
        self.assertIsNone(safe_json_loads(""))

    async def test_cache_set_and_get_roundtrip(self):
        from miku.services.cache import cache_get, cache_set

        redis_client = FakeRedis()
        await cache_set(redis_client, "video:test", {"title": "初音ミク", "items": [1, 2]}, ttl_seconds=60)
        loaded = await cache_get(redis_client, "video:test", max_age_seconds=60)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded["title"], "初音ミク")
        self.assertEqual(loaded["items"], [1, 2])
        self.assertIn("fetched_at", loaded)

    async def test_cache_get_rejects_nonfinite_fetched_at(self):
        from miku.services.cache import cache_get, cache_get_stale, versioned_key

        redis_client = FakeRedis(initial_store={versioned_key("video:corrupt"): '{"fetched_at":NaN,"title":"cached"}'})
        self.assertIsNone(await cache_get(redis_client, "video:corrupt", max_age_seconds=60))
        self.assertEqual(await cache_get_stale(redis_client, "video:corrupt", max_age_seconds=60), (None, False))

    async def test_cache_set_and_get_roundtrip_with_nonfinite_floats(self):
        from miku.services.cache import cache_get, cache_get_stale, cache_set

        redis_client = FakeRedis()
        await cache_set(
            redis_client,
            "space:nonfinite",
            {
                "pos_inf": float("inf"),
                "neg_inf": float("-inf"),
                "nan": float("nan"),
                "finite": 1.5,
            },
            ttl_seconds=60,
        )
        stored_raw = next(iter(redis_client.store.values()))
        self.assertNotIn("Infinity", stored_raw)
        self.assertNotIn("NaN", stored_raw)

        loaded = await cache_get(redis_client, "space:nonfinite", max_age_seconds=60)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertIsNone(loaded["pos_inf"])
        self.assertIsNone(loaded["neg_inf"])
        self.assertIsNone(loaded["nan"])
        self.assertEqual(loaded["finite"], 1.5)

        stale_loaded, is_stale = await cache_get_stale(redis_client, "space:nonfinite", max_age_seconds=60)
        self.assertIsNotNone(stale_loaded)
        self.assertFalse(is_stale)

    async def test_cache_mget_batches_reads_filters_invalid_and_handles_errors(self):
        import json
        import os
        import time

        from miku.core.config import get_default_config
        from miku.services.cache import cache_mget, versioned_key

        now = time.time()
        mget_mock = AsyncMock(
            return_value=[
                json.dumps({"opus_id": "111", "fetched_at": now}),
                json.dumps({"opus_id": "222", "fetched_at": now - 120}),
                "{corrupt json",
                json.dumps([1, 2, 3]),
                None,
            ]
        )
        fake_redis = MagicMock()
        fake_redis.mget = mget_mock

        keys = ["cv:opus:1", "cv:opus:2", "cv:opus:3", "cv:opus:4", "cv:opus:5"]
        result = await cache_mget(fake_redis, keys, max_age_seconds=60)
        mget_mock.assert_awaited_once_with([versioned_key(k) for k in keys])
        self.assertEqual(len(result), 5)
        self.assertIsNotNone(result[0])
        assert result[0] is not None
        self.assertEqual(result[0]["opus_id"], "111")
        self.assertIsNone(result[1])
        self.assertIsNone(result[2])
        self.assertIsNone(result[3])
        self.assertIsNone(result[4])

        empty_redis = MagicMock()
        empty_redis.mget = AsyncMock()
        self.assertEqual(await cache_mget(empty_redis, [], max_age_seconds=60), [])
        empty_redis.mget.assert_not_awaited()

        failing_redis = MagicMock()
        failing_redis.mget = AsyncMock(side_effect=ConnectionError("redis down"))
        self.assertEqual(await cache_mget(failing_redis, ["a", "b"], max_age_seconds=60), [None, None])

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SEARCH_CACHE_MINUTES", None)
            os.environ.pop("BANGUMI_INDEX_CACHE_MINUTES", None)
            os.environ.pop("LIVE_LIST_CACHE_MINUTES", None)
            cache_cfg = get_default_config()["cache"]
            self.assertEqual(cache_cfg["search_minutes"], 5)
            self.assertEqual(cache_cfg["bangumi_index_minutes"], 15)
            self.assertEqual(cache_cfg["live_list_minutes"], 2)
        with patch.dict(
            os.environ,
            {
                "SEARCH_CACHE_MINUTES": "12",
                "BANGUMI_INDEX_CACHE_MINUTES": "0",
                "LIVE_LIST_CACHE_MINUTES": "7",
            },
        ):
            cache_cfg = get_default_config()["cache"]
            self.assertEqual(cache_cfg["search_minutes"], 12)
            self.assertEqual(cache_cfg["bangumi_index_minutes"], 0)
            self.assertEqual(cache_cfg["live_list_minutes"], 7)

    async def test_cache_mset_batches_writes_and_handles_invalid_inputs_and_errors(self):
        from miku.core.config import CACHE_STALE_GRACE_SECONDS
        from miku.services.cache import cache_mget, cache_mset, versioned_key

        redis_client = FakeRedis()
        await cache_mset(
            redis_client,
            {
                "cv:opus:1": {"opus_id": "111"},
                "cv:opus:2": {"opus_id": "222", "bad_float": float("nan")},
                "cv:opus:bad": "not-a-dict",  # type: ignore[dict-item]
            },
            ttl_seconds=60,
        )
        self.assertEqual(redis_client.pipeline_flags, [False])
        self.assertEqual(len(redis_client.pipelines), 1)
        self.assertTrue(redis_client.pipelines[0].executed)
        self.assertEqual(redis_client.pipeline_executes, 1)
        self.assertEqual(len(redis_client.pipelines[0].commands), 2)
        for _op, cache_name, raw_val, ex in redis_client.pipelines[0].commands:
            self.assertEqual(ex, 60 + CACHE_STALE_GRACE_SECONDS)
            self.assertNotIn("NaN", raw_val)
            self.assertNotIn("Infinity", raw_val)
            self.assertIn(cache_name, {versioned_key("cv:opus:1"), versioned_key("cv:opus:2")})

        loaded = await cache_mget(redis_client, ["cv:opus:1", "cv:opus:2", "cv:opus:bad"], max_age_seconds=60)
        self.assertIsNotNone(loaded[0])
        self.assertIsNotNone(loaded[1])
        assert loaded[0] is not None and loaded[1] is not None
        self.assertEqual(loaded[0]["opus_id"], "111")
        self.assertEqual(loaded[1]["opus_id"], "222")
        self.assertIsNone(loaded[1]["bad_float"])
        self.assertIsNone(loaded[2])

        noop_redis = MagicMock()
        noop_redis.pipeline = MagicMock()
        await cache_mset(noop_redis, {"cv:opus:1": {"opus_id": "111"}}, ttl_seconds=0)
        await cache_mset(noop_redis, {"cv:opus:1": {"opus_id": "111"}}, ttl_seconds=-10)
        await cache_mset(noop_redis, {}, ttl_seconds=60)
        await cache_mset(noop_redis, {"cv:opus:1": "invalid"}, ttl_seconds=60)  # type: ignore[dict-item]
        noop_redis.pipeline.assert_not_called()

        failing_pipe = MagicMock()
        failing_pipe.set = MagicMock(return_value=failing_pipe)
        failing_pipe.execute = AsyncMock(side_effect=ConnectionError("redis down"))
        failing_redis = MagicMock()
        failing_redis.pipeline = MagicMock(return_value=failing_pipe)
        await cache_mset(failing_redis, {"cv:opus:1": {"opus_id": "111"}}, ttl_seconds=60)
        failing_pipe.execute.assert_awaited_once()


class BoundedScan(unittest.IsolatedAsyncioTestCase):
    async def test_limits_empty_scan_rounds_and_finds_urls(self):
        import miku.media.proxy as proxy

        scan = AsyncMock(side_effect=[(n, []) for n in range(1, 9)])
        mget = AsyncMock(side_effect=lambda keys: [None] * len(keys))
        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "mget", mget):
            url, bak_key, prefetched_bak = await proxy._first_live_quality_entry("123")
            self.assertIsNone(url)
            self.assertIsNone(bak_key)
            self.assertIs(prefetched_bak, proxy._UNSET)
        self.assertEqual(scan.await_count, 8)
        self.assertEqual(scan.await_args.kwargs, {"cursor": 7, "match": "miku_live_123_*", "count": 100})
        self.assertEqual(mget.await_count, 1)

        scan = AsyncMock(side_effect=[(2, []), (0, [b"miku_live_123_custom"])])

        async def fake_mget(keys):
            return ["url" if k == "miku_live_123_custom" else None for k in keys]

        with (
            patch.object(proxy.appredis, "scan", scan),
            patch.object(proxy.appredis, "mget", side_effect=fake_mget),
        ):
            url, bak_key, prefetched_bak = await proxy._first_live_quality_entry("123")
            self.assertEqual(url, "url")
            self.assertEqual(bak_key, "miku_live_123_custom_bak")
            self.assertIsNone(prefetched_bak)
            self.assertEqual(scan.await_count, 2)

    async def test_known_quality_is_found_without_scanning(self):
        import miku.media.proxy as proxy

        scan = AsyncMock(side_effect=AssertionError("SCAN should not run when known ScreenResolution matches"))
        mget = AsyncMock(side_effect=lambda keys: [b"url" if k == "miku_live_123_250" else None for k in keys])
        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "mget", mget):
            url, bak_key, prefetched_bak = await proxy._first_live_quality_entry("123")
            self.assertEqual(url, b"url")
            self.assertEqual(bak_key, "miku_live_123_250_bak")
            self.assertIsNone(prefetched_bak)
        scan.assert_not_awaited()
        self.assertEqual(mget.await_count, 1)

    async def test_scan_result_cannot_trigger_unbounded_gets(self):
        import miku.media.proxy as proxy

        scan = AsyncMock(return_value=(0, [f"key{i}" for i in range(500)]))
        seen_batch_sizes = []

        async def fake_mget(keys):
            seen_batch_sizes.append(len(keys))
            return [None] * len(keys)

        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "mget", side_effect=fake_mget):
            url, bak_key, prefetched_bak = await proxy._first_live_quality_entry("123")
            self.assertIsNone(url)
            self.assertIsNone(bak_key)
            self.assertIs(prefetched_bak, proxy._UNSET)
        self.assertEqual(seen_batch_sizes, [2 * len(proxy.ScreenResolution), 200])

    async def test_quality_write_keeps_default_in_same_transaction(self):
        import miku.views.live as views_live

        pipe = MagicMock()
        pipe.execute = AsyncMock()
        with patch.object(views_live.appredis, "pipeline", return_value=pipe) as pipeline:
            await views_live._cache_live_quality(123, 987, "quality-url", "default-url")
        pipeline.assert_called_once_with(transaction=True)
        self.assertEqual(
            [call.args for call in pipe.setex.call_args_list],
            [
                ("miku_live_123_987", 1800, "quality-url"),
                ("miku_live_123", 1800, "default-url"),
                ("miku_live_123_987_bak", 1800, "[]"),
                ("miku_live_123_bak", 1800, "[]"),
            ],
        )
        pipe.execute.assert_awaited_once()

    async def test_quality_write_scopes_by_live_format(self):
        import miku.views.live as views_live

        pipe = MagicMock()
        pipe.execute = AsyncMock()
        with patch.object(views_live.appredis, "pipeline", return_value=pipe) as pipeline:
            await views_live._cache_live_quality(
                123, 987, "quality-url", "default-url", live_format="hls", backup_urls=[]
            )
        pipeline.assert_called_once_with(transaction=True)
        self.assertEqual(
            [call.args for call in pipe.setex.call_args_list],
            [
                ("miku_live_hls_123_987", 1800, "quality-url"),
                ("miku_live_hls_123", 1800, "default-url"),
                ("miku_live_hls_123_987_bak", 1800, "[]"),
                ("miku_live_hls_123_bak", 1800, "[]"),
            ],
        )
        pipe.execute.assert_awaited_once()

    async def test_first_live_quality_entry_scopes_scan_by_format(self):
        import miku.media.proxy as proxy

        scan = AsyncMock(return_value=(0, [b"miku_live_hls_123_custom"]))

        async def fake_mget(keys):
            return [b"https://hls.example.com/live.m3u8" if k == "miku_live_hls_123_custom" else None for k in keys]

        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "mget", side_effect=fake_mget):
            url, bak_key, prefetched_bak = await proxy._first_live_quality_entry("123", fmt="hls")
        self.assertEqual(url, b"https://hls.example.com/live.m3u8")
        self.assertEqual(bak_key, "miku_live_hls_123_custom_bak")
        self.assertIsNone(prefetched_bak)
        self.assertEqual(scan.await_args.kwargs, {"cursor": 0, "match": "miku_live_hls_123_*", "count": 100})


class CacheWrites(unittest.IsolatedAsyncioTestCase):
    async def test_danmaku_only_caches_xml_like_body(self):
        import miku.media.res as res
        from miku.app import app
        from miku.core.url_signing import sign_danmaku_url

        get_xml = AsyncMock(side_effect=["  upstream error", "  <i></i>"])
        cache_write = AsyncMock()
        with (
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "setex", cache_write),
            patch.object(res.video.Video, "get_danmaku_xml", get_xml),
        ):
            client = app.test_client()
            dm_url = sign_danmaku_url("BV1xx411c7mD", 0)
            await client.get(dm_url)
            cache_write.assert_not_awaited()
            await client.get(dm_url)
            cache_write.assert_awaited_once_with("miku_danmaku_json_BV1xx411c7mD_0", res.DANMAKU_CACHE_TTL, b"[]")

    async def test_nyaa_caches_only_present_results(self):
        import miku.views.bangumi as b
        from miku.media.nyaa import NyaaFetchError

        bg = MagicMock()
        bg.get_meta = AsyncMock(return_value={"media": {"title": "Anime"}})
        torrent = SimpleNamespace(title="[CHS] Anime", magnet_url="magnet", seeders=1, leechers=0, size="1G")
        search = AsyncMock(side_effect=NyaaFetchError("upstream 503"))
        cache = AsyncMock()
        with (
            patch.object(b.bangumi, "Bangumi", return_value=bg),
            patch.object(b, "search_nyaa", search),
            patch.object(b.shared, "cache_get", AsyncMock(return_value=None)),
            patch.object(b.shared, "cache_set", cache),
        ):
            _, cacheable = await b._build_nyaa_data(1, "nyaa:data:v1:1")
            self.assertFalse(cacheable)
            cache.assert_not_awaited()

            search.side_effect = None
            search.return_value = []
            _, cacheable = await b._build_nyaa_data(1, "nyaa:data:v1:1")
            self.assertTrue(cacheable)
            self.assertEqual(cache.await_args.args[0], "nyaa:data:v1:1")
            self.assertEqual(cache.await_args.args[2], b.NYAA_EMPTY_CACHE_TTL)

            search.return_value = [torrent]
            _, cacheable = await b._build_nyaa_data(1, "nyaa:data:v1:1")
            self.assertTrue(cacheable)
            self.assertEqual(cache.await_args.args[0], "nyaa:data:v1:1")
            self.assertEqual(cache.await_args.args[2], b.NYAA_CACHE_TTL)

    async def test_listen_does_not_cache_fallback_pages(self):
        import miku.views.video as v
        from miku.app import app

        inst = MagicMock()
        inst.get_info = AsyncMock(return_value={"bvid": "BV1xx411c7mD", "title": "Video"})
        inst.get_tags = AsyncMock(return_value=[])
        inst.get_related = AsyncMock(return_value=[])
        inst.get_pages = AsyncMock(side_effect=[RuntimeError("offline"), [{"page": 1, "part": "real"}]])
        cache = AsyncMock()
        with (
            patch.object(v.video, "Video", return_value=inst),
            patch.object(v, "cache_minutes", return_value=15),
            patch.object(v, "cache_get", AsyncMock(return_value=None)),
            patch.object(v, "cache_set", cache),
            patch.object(v.comment, "get_comments", AsyncMock(return_value={})),
            patch.object(v, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            client = app.test_client()
            response = await client.get("/video_listen/BV1xx411c7mD")
            self.assertEqual(response.status_code, 200)
            cache.assert_not_awaited()
            await client.get("/video_listen/BV1xx411c7mD")
            self.assertEqual(cache.await_args.args[1]["vset"], [{"page": 1, "part": "real"}])

    async def test_listen_cache_requires_complete_upstream_lists(self):
        import miku.views.video as v
        from miku.app import app

        inst = MagicMock()
        inst.get_info = AsyncMock(return_value={"bvid": "BV1xx411c7mD"})
        inst.get_tags = AsyncMock(return_value=[])
        inst.get_related = AsyncMock(return_value=[])
        inst.get_pages = AsyncMock(return_value=[{"page": 1, "part": "real"}])
        cache = AsyncMock()
        with (
            patch.object(v.video, "Video", return_value=inst),
            patch.object(v, "cache_minutes", return_value=15),
            patch.object(v, "cache_get", AsyncMock(return_value=None)),
            patch.object(v, "cache_set", cache),
            patch.object(v.comment, "get_comments", AsyncMock(return_value={})),
            patch.object(v, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            client = app.test_client()
            for method, bad_value in (
                (inst.get_tags, RuntimeError("tags")),
                (inst.get_related, None),
                (inst.get_pages, []),
            ):
                old_value = method.return_value
                method.return_value = bad_value
                response = await client.get("/video_listen/BV1xx411c7mD")
                self.assertEqual(response.status_code, 200)
                cache.assert_not_awaited()
                method.return_value = old_value
            await client.get("/video_listen/BV1xx411c7mD")
            cache.assert_awaited_once()


class CacheCircuitBreaker(unittest.IsolatedAsyncioTestCase):
    async def test_trip_and_skip_across_all_cache_helpers(self):
        import redis.exceptions as redis_exc
        from miku.services.cache import cache_get, cache_get_stale, cache_mget, cache_set

        fake_redis = MagicMock()
        fake_redis.get = AsyncMock(side_effect=redis_exc.TimeoutError("timed out"))
        fake_redis.mget = AsyncMock(return_value=[None])
        fake_redis.set = AsyncMock()

        with self.assertLogs("miku.services.cache", level="INFO") as logs:
            self.assertIsNone(await cache_get(fake_redis, "video:1", max_age_seconds=60))
            self.assertIsNone(await cache_get(fake_redis, "video:2", max_age_seconds=60))
            self.assertEqual(await cache_mget(fake_redis, ["a", "b"], max_age_seconds=60), [None, None])
            self.assertEqual(await cache_get_stale(fake_redis, "video:3", max_age_seconds=60), (None, False))
            with patch("miku.services.cache.pydantic_core.to_json") as to_json_mock:
                await cache_set(fake_redis, "video:4", {"title": "skip"}, ttl_seconds=60)
                to_json_mock.assert_not_called()

        self.assertEqual(fake_redis.get.await_count, 1)
        fake_redis.mget.assert_not_awaited()
        fake_redis.set.assert_not_awaited()
        self.assertEqual(len(logs.output), 1)
        self.assertIn("OPEN", logs.output[0])

    async def test_all_connectivity_errors_trip_breaker(self):
        import redis.exceptions as redis_exc
        from miku.services.cache import cache_get

        connectivity_errors = (
            ConnectionError("conn"),
            TimeoutError("timeout"),
            OSError("os"),
            redis_exc.ConnectionError("redis conn"),
            redis_exc.TimeoutError("redis timeout"),
            redis_exc.BusyLoadingError("loading"),
            redis_exc.MaxConnectionsError("pool full"),
        )
        for exc in connectivity_errors:
            with self.subTest(exc=type(exc).__name__):
                client = MagicMock()
                client.get = AsyncMock(side_effect=exc)
                self.assertIsNone(await cache_get(client, "k:1", max_age_seconds=60))
                self.assertIsNone(await cache_get(client, "k:2", max_age_seconds=60))
                self.assertEqual(client.get.await_count, 1)

    async def test_non_connectivity_errors_do_not_trip_breaker(self):
        import redis.exceptions as redis_exc
        from miku.services.cache import cache_get, cache_set

        non_connectivity_errors = (
            ValueError("bad value"),
            TypeError("bad type"),
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid"),
            redis_exc.ResponseError("WRONGTYPE"),
            redis_exc.DataError("bad data"),
        )
        for exc in non_connectivity_errors:
            with self.subTest(exc=type(exc).__name__):
                client = MagicMock()
                client.get = AsyncMock(side_effect=exc)
                self.assertIsNone(await cache_get(client, "k:1", max_age_seconds=60))
                self.assertIsNone(await cache_get(client, "k:2", max_age_seconds=60))
                self.assertEqual(client.get.await_count, 2)

        set_client = MagicMock()
        set_client.set = AsyncMock()
        await cache_set(set_client, "k:bad-json", {"bad": object()}, ttl_seconds=60)
        await cache_set(set_client, "k:good-json", {"ok": True}, ttl_seconds=60)
        self.assertEqual(set_client.set.await_count, 1)

    async def test_half_open_single_flight_probe_and_recovery(self):
        import asyncio
        import json
        import time

        from miku.services.cache import cache_get

        now_mono = [100.0]
        probe_started = asyncio.Event()
        release_probe = asyncio.Event()
        call_count = 0

        async def fake_get(_cache_name: str):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise TimeoutError("initial outage")
            probe_started.set()
            await release_probe.wait()
            return json.dumps({"title": "recovered", "fetched_at": time.time()})

        client = MagicMock()
        client.get = AsyncMock(side_effect=fake_get)

        with patch("miku.services.cache._monotonic", side_effect=lambda: now_mono[0]):
            with self.assertLogs("miku.services.cache", level="INFO") as logs:
                self.assertIsNone(await cache_get(client, "video:1", max_age_seconds=60))
                self.assertEqual(call_count, 1)

                now_mono[0] = 101.5
                self.assertIsNone(await cache_get(client, "video:1", max_age_seconds=60))
                self.assertEqual(call_count, 1)

                now_mono[0] = 103.5
                probe_task = asyncio.create_task(cache_get(client, "video:1", max_age_seconds=60))
                await probe_started.wait()

                concurrent_results = await asyncio.gather(
                    cache_get(client, "video:2", max_age_seconds=60),
                    cache_get(client, "video:3", max_age_seconds=60),
                    cache_get(client, "video:4", max_age_seconds=60),
                )
                self.assertEqual(concurrent_results, [None, None, None])
                self.assertEqual(call_count, 2)

                release_probe.set()
                probe_result = await probe_task
                self.assertIsNotNone(probe_result)
                assert probe_result is not None
                self.assertEqual(probe_result["title"], "recovered")

                after_result = await cache_get(client, "video:5", max_age_seconds=60)
                self.assertIsNotNone(after_result)
                self.assertEqual(call_count, 3)

        self.assertEqual(len(logs.output), 2)
        self.assertIn("OPEN", logs.output[0])
        self.assertIn("CLOSED", logs.output[1])

    async def test_half_open_probe_failure_and_cancellation_reopen_breaker(self):
        import asyncio

        from miku.services.cache import cache_get

        now_mono = [200.0]
        probe_started = asyncio.Event()
        call_count = 0

        async def fake_get(_cache_name: str):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("down")
            if call_count == 2:
                raise TimeoutError("still down")
            probe_started.set()
            await asyncio.Future()

        client = MagicMock()
        client.get = AsyncMock(side_effect=fake_get)

        with patch("miku.services.cache._monotonic", side_effect=lambda: now_mono[0]):
            self.assertIsNone(await cache_get(client, "k:1", max_age_seconds=60))
            self.assertEqual(client.get.await_count, 1)

            now_mono[0] = 204.0
            self.assertIsNone(await cache_get(client, "k:2", max_age_seconds=60))
            self.assertEqual(client.get.await_count, 2)

            now_mono[0] = 205.0
            self.assertIsNone(await cache_get(client, "k:3", max_age_seconds=60))
            self.assertEqual(client.get.await_count, 2)

            now_mono[0] = 208.0
            probe_task = asyncio.create_task(cache_get(client, "k:4", max_age_seconds=60))
            await probe_started.wait()
            probe_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await probe_task

            now_mono[0] = 209.0
            self.assertIsNone(await cache_get(client, "k:5", max_age_seconds=60))
            self.assertEqual(client.get.await_count, 3)

    async def test_multi_client_isolation_and_weakref_cleanup(self):
        import gc
        import json
        import time

        from miku.services.cache import _breakers, cache_get

        client_a = MagicMock()
        client_a.get = AsyncMock(side_effect=ConnectionError("a down"))
        client_b = MagicMock()
        client_b.get = AsyncMock(return_value=json.dumps({"ok": True, "fetched_at": time.time()}))

        self.assertIsNone(await cache_get(client_a, "k:a", max_age_seconds=60))
        self.assertIsNone(await cache_get(client_a, "k:a2", max_age_seconds=60))
        self.assertEqual(client_a.get.await_count, 1)

        result_b = await cache_get(client_b, "k:b", max_age_seconds=60)
        self.assertIsNotNone(result_b)
        assert result_b is not None
        self.assertTrue(result_b["ok"])
        self.assertEqual(client_b.get.await_count, 1)

        ephemeral = MagicMock()
        ephemeral.get = AsyncMock(side_effect=TimeoutError("gone"))
        await cache_get(ephemeral, "k:eph", max_age_seconds=60)
        self.assertIn(ephemeral, _breakers)
        del ephemeral
        gc.collect()
        self.assertNotIn(None, _breakers)

    async def test_cooldown_configuration_override_and_disable(self):
        import os

        from miku.core.config import get_default_config, load_config
        from miku.services.cache import DEFAULT_CACHE_COOLDOWN_SECONDS, cache_get
        from miku.services.redis import create_redis_client

        self.assertEqual(DEFAULT_CACHE_COOLDOWN_SECONDS, 3.0)

        with patch.dict(os.environ, {"REDIS_CACHE_COOLDOWN_SECONDS": "0"}):
            self.assertEqual(get_default_config()["redis"]["cache_cooldown_seconds"], 0.0)
            disabled_client = MagicMock()
            disabled_client.get = AsyncMock(side_effect=TimeoutError("slow"))
            await cache_get(disabled_client, "k:1", max_age_seconds=60)
            await cache_get(disabled_client, "k:2", max_age_seconds=60)
            self.assertEqual(disabled_client.get.await_count, 2)

        with patch.dict(os.environ, {"REDIS_CACHE_COOLDOWN_SECONDS": "not-a-number"}):
            self.assertEqual(get_default_config()["redis"]["cache_cooldown_seconds"], 3.0)
            self.assertEqual(
                load_config(config_path="/nonexistent/config.toml")["redis"]["cache_cooldown_seconds"], 3.0
            )
            fallback_client = MagicMock()
            fallback_client.get = AsyncMock(side_effect=TimeoutError("slow"))
            await cache_get(fallback_client, "k:1", max_age_seconds=60)
            await cache_get(fallback_client, "k:2", max_age_seconds=60)
            self.assertEqual(fallback_client.get.await_count, 1)

        now_mono = [500.0]
        configured_client = create_redis_client({"redis": {"cache_cooldown_seconds": 5.0}})
        try:
            with (
                patch.object(configured_client, "get", AsyncMock(side_effect=TimeoutError("down"))) as mock_get,
                patch("miku.services.cache._monotonic", side_effect=lambda: now_mono[0]),
            ):
                await cache_get(configured_client, "k:1", max_age_seconds=60)
                now_mono[0] = 504.0
                await cache_get(configured_client, "k:2", max_age_seconds=60)
                self.assertEqual(mock_get.await_count, 1)
                now_mono[0] = 506.0
                await cache_get(configured_client, "k:3", max_age_seconds=60)
                self.assertEqual(mock_get.await_count, 2)
        finally:
            await configured_client.aclose()

    async def test_cache_mset_respects_circuit_breaker(self):
        from miku.services.cache import CircuitState, _get_breaker, cache_mset

        now_mono = [600.0]
        pipe = MagicMock()
        pipe.set = MagicMock(return_value=pipe)
        pipe.execute = AsyncMock(side_effect=[ConnectionError("redis down"), [True]])

        client = MagicMock()
        client.pipeline = MagicMock(return_value=pipe)

        with patch("miku.services.cache._monotonic", side_effect=lambda: now_mono[0]):
            await cache_mset(client, {"k:1": {"v": 1}}, ttl_seconds=60)
            self.assertEqual(pipe.execute.await_count, 1)
            breaker = _get_breaker(client)
            assert breaker is not None
            self.assertIs(breaker.state, CircuitState.OPEN)

            with patch("miku.services.cache.pydantic_core.to_json") as mock_to_json:
                await cache_mset(client, {"k:2": {"v": 2}}, ttl_seconds=60)
                await cache_mset(client, {"k:3": {"v": 3}}, ttl_seconds=60)
                mock_to_json.assert_not_called()
            self.assertEqual(client.pipeline.call_count, 1)

            now_mono[0] = 602.0
            await cache_mset(client, {"k:3b": {"v": 3}}, ttl_seconds=60)
            self.assertEqual(client.pipeline.call_count, 1)

            now_mono[0] = 604.0
            await cache_mset(client, {"k:4": {"v": 4}}, ttl_seconds=60)
            self.assertEqual(pipe.execute.await_count, 2)
            self.assertIs(breaker.state, CircuitState.CLOSED)


if __name__ == "__main__":
    unittest.main()
