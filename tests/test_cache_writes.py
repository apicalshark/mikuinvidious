# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for cache write integrity, scan limits, and transaction bounds."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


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

        store: dict[str, str] = {}

        class FakeRedis:
            async def set(self, key: str, value: str, ex: int | None = None) -> None:
                store[key] = value

            async def get(self, key: str) -> str | None:
                return store.get(key)

        redis_client = FakeRedis()
        await cache_set(redis_client, "video:test", {"title": "初音ミク", "items": [1, 2]}, ttl_seconds=60)
        loaded = await cache_get(redis_client, "video:test", max_age_seconds=60)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded["title"], "初音ミク")
        self.assertEqual(loaded["items"], [1, 2])
        self.assertIn("fetched_at", loaded)

    async def test_cache_get_rejects_nonfinite_fetched_at(self):
        from miku.services.cache import cache_get, cache_get_stale

        class CorruptRedis:
            async def get(self, key: str) -> str:
                return '{"fetched_at":NaN,"title":"cached"}'

        redis_client = CorruptRedis()
        self.assertIsNone(await cache_get(redis_client, "video:corrupt", max_age_seconds=60))
        self.assertEqual(await cache_get_stale(redis_client, "video:corrupt", max_age_seconds=60), (None, False))

    async def test_cache_set_and_get_roundtrip_with_nonfinite_floats(self):
        from miku.services.cache import cache_get, cache_get_stale, cache_set

        store: dict[str, str] = {}

        class FakeRedis:
            async def set(self, key: str, value: str, ex: int | None = None) -> None:
                store[key] = value

            async def get(self, key: str) -> str | None:
                return store.get(key)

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
        stored_raw = next(iter(store.values()))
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

        store: dict[str, tuple[str, int | None]] = {}

        class FakePipeline:
            def __init__(self) -> None:
                self.commands: list[tuple[str, str, int | None]] = []
                self.executed = 0

            def set(self, cache_name: str, value: str, ex: int | None = None):
                self.commands.append((cache_name, value, ex))
                return self

            async def execute(self):
                self.executed += 1
                for cache_name, value, ex in self.commands:
                    store[cache_name] = (value, ex)
                return [True] * len(self.commands)

        pipes: list[FakePipeline] = []
        pipeline_flags: list[bool] = []

        class FakeRedis:
            def pipeline(self, *, transaction: bool = True):
                pipeline_flags.append(transaction)
                pipe = FakePipeline()
                pipes.append(pipe)
                return pipe

            async def mget(self, names):
                return [store[n][0] if n in store else None for n in names]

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
        self.assertEqual(pipeline_flags, [False])
        self.assertEqual(len(pipes), 1)
        self.assertEqual(pipes[0].executed, 1)
        self.assertEqual(len(pipes[0].commands), 2)
        for cache_name, raw_val, ex in pipes[0].commands:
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
        get = AsyncMock(return_value=None)
        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "get", get):
            self.assertIsNone(await proxy._first_live_quality_url("123"))
        self.assertEqual(scan.await_count, 8)
        self.assertEqual(scan.await_args.kwargs, {"cursor": 7, "match": "miku_live_123_*", "count": 100})
        self.assertEqual(get.await_count, len(proxy.ScreenResolution))
        scan = AsyncMock(side_effect=[(2, []), (0, [b"key"])])
        with (
            patch.object(proxy.appredis, "scan", scan),
            patch.object(proxy.appredis, "get", AsyncMock(return_value="url")),
        ):
            self.assertEqual(await proxy._first_live_quality_url("123"), "url")
            self.assertEqual(scan.await_count, 2)

    async def test_known_quality_is_found_after_scan_budget(self):
        import miku.media.proxy as proxy

        scan = AsyncMock(side_effect=[(n, []) for n in range(1, 9)])
        get = AsyncMock(side_effect=lambda key: b"url" if key == "miku_live_123_250" else None)
        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "get", get):
            self.assertEqual(await proxy._first_live_quality_url("123"), b"url")
        self.assertEqual(scan.await_count, 8)
        self.assertLessEqual(get.await_count, len(proxy.ScreenResolution))

    async def test_scan_result_cannot_trigger_unbounded_gets(self):
        import miku.media.proxy as proxy

        scan = AsyncMock(return_value=(0, [f"key{i}" for i in range(500)]))
        get = AsyncMock(return_value=None)
        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "get", get):
            self.assertIsNone(await proxy._first_live_quality_url("123"))
        self.assertEqual(get.await_count, 100 + len(proxy.ScreenResolution))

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

    async def test_first_live_quality_url_scopes_scan_by_format(self):
        import miku.media.proxy as proxy

        scan = AsyncMock(return_value=(0, [b"miku_live_hls_123_10000"]))
        get = AsyncMock(return_value=b"https://hls.example.com/live.m3u8")
        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "get", get):
            result = await proxy._first_live_quality_url("123", fmt="hls")
        self.assertEqual(result, b"https://hls.example.com/live.m3u8")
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

        bg = MagicMock()
        bg.get_meta = AsyncMock(return_value={"media": {"title": "Anime"}})
        torrent = SimpleNamespace(title="[CHS] Anime", magnet_url="magnet", seeders=1, leechers=0, size="1G")
        search = AsyncMock(return_value=[])
        cache = AsyncMock()
        with (
            patch.object(b.bangumi, "Bangumi", return_value=bg),
            patch.object(b, "search_nyaa", search),
            patch.object(b.shared, "render_template_with_theme", AsyncMock(return_value="sidebar")),
            patch.object(b.shared, "cache_set", cache),
        ):
            _, cacheable = await b._build_nyaa_payload(1, "nyaa:v2:1:modern:en")
            self.assertFalse(cacheable)
            cache.assert_not_awaited()
            search.return_value = [torrent]
            _, cacheable = await b._build_nyaa_payload(1, "nyaa:v2:1:modern:en")
            self.assertTrue(cacheable)
            self.assertEqual(cache.await_args.args[0], "nyaa:v2:1:modern:en")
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


if __name__ == "__main__":
    unittest.main()
