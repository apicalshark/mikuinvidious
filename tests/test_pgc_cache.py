# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for the shared Redis PGC season cache service and singleflight coalescing."""

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.core.rate_limit as rate_limit
import miku.dash.fetch as dash_fetch
import miku.services.cache as svc_cache
import miku.services.pgc as svc_pgc
import miku.state as shared_state
import miku.views.bangumi as views_bangumi
import miku.views.video as views_video
from fake_api import FakeApi
from fake_redis import FakeRedis
from miku.app import app
from miku.core.config import CACHE_STALE_GRACE_SECONDS
from miku.services.cache import cache_mset, versioned_key


class _FakeClock:
    def __init__(self, initial: float = 10_000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _sample_season_response() -> dict:
    return {
        "result": {
            "season_id": 42001,
            "title": "Miku Chronicles",
            "evaluate": "A test anime series.",
            "cover": "https://i0.hdslb.com/season.jpg",
            "publish": {"pub_time": "2025-04-01 12:00:00", "is_finish": 1},
            "stat": {
                "views": 123456,
                "likes": 7890,
                "coins": 456,
                "favorites": 3210,
                "share": 111,
                "danmakus": 99999,
            },
            "actors": "Very long unused actors blob",
            "areas": [{"id": 2, "name": "Japan"}],
            "rights": {"allow_bp": 0},
            "episodes": [
                {
                    "id": 1001,
                    "bvid": "BV1xx411c7mD",
                    "cid": 5001,
                    "title": "1",
                    "long_title": "First Song",
                    "cover": "https://i0.hdslb.com/ep1.jpg",
                    "duration": 1440,
                    "badge": "VIP",
                    "share_url": "https://b23.tv/ep1001",
                },
                {
                    "id": 1002,
                    "bvid": "BV1xx411c7mE",
                    "cid": 5002,
                    "title": "2",
                    "long_title": "Second Song",
                    "cover": "https://i0.hdslb.com/ep2.jpg",
                    "duration": 1420,
                    "badge": "VIP",
                },
            ],
            "section": [
                {
                    "id": 99,
                    "title": "PV",
                    "episodes": [
                        {
                            "id": 2001,
                            "bvid": "BV1xx411c7mF",
                            "cid": 6001,
                            "title": "PV1",
                            "long_title": "Trailer",
                            "cover": "https://i0.hdslb.com/pv1.jpg",
                            "duration": 90,
                            "extra_unused": True,
                        }
                    ],
                }
            ],
        }
    }


def _sample_dash() -> dict:
    return {
        "dash": {
            "video": [
                {"id": 80, "bandwidth": 1500000, "SegmentBase": {"indexRange": "0-100"}},
            ],
            "audio": [{"id": 30280, "bandwidth": 192000}],
        },
        "support_formats": [{"quality": 80, "new_description": "1080P"}],
    }


class TestPgcSeasonCacheAndSingleflight(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        svc_pgc.clear_pgc_singleflight()
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_inflight.clear()

    async def asyncTearDown(self) -> None:
        svc_pgc.clear_pgc_singleflight()
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_inflight.clear()

    async def test_sequential_episodes_and_sibling_player_hydration_reuse_single_upstream_fetch(self):
        fake_redis = FakeRedis()
        clock = _FakeClock()
        season_request = AsyncMock(side_effect=lambda: _sample_season_response())
        render_bangumi = AsyncMock(return_value="<html>bangumi</html>")
        render_player = AsyncMock(return_value="<html>player</html>")
        seen_dash_calls: list[tuple[int | None, int | None]] = []

        async def fake_dash_fetch(_v, _idx, ep_id=None, cid=None):
            seen_dash_calls.append((ep_id, cid))
            return _sample_dash()

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch("miku.api.client.Api", FakeApi.factory(handler=lambda _api: season_request())),
            patch.object(svc_cache.time, "time", clock),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "appcred", None),
            patch.object(views_bangumi.shared, "render_template_with_theme", render_bangumi),
            patch.object(views_video, "render_template_with_theme", render_player),
            patch.object(dash_fetch.appredis, "get", AsyncMock(return_value=None)),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(return_value=True)),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(side_effect=fake_dash_fetch)),
        ):
            client = app.test_client()

            resp_ep1 = await client.get("/bangumi/play/ep1001")
            self.assertEqual(resp_ep1.status_code, 200)
            self.assertEqual(season_request.await_count, 1)

            ep1_ctx = render_bangumi.await_args.kwargs
            self.assertEqual(ep1_ctx["vid"], "BV1xx411c7mD")
            self.assertEqual(ep1_ctx["ssid"], 42001)
            self.assertEqual(ep1_ctx["vinfo"]["title"], "Miku Chronicles - 1")
            self.assertEqual(ep1_ctx["vinfo"]["desc"], "A test anime series.")
            self.assertEqual(ep1_ctx["vinfo"]["stat"]["view"], 123456)
            self.assertEqual(ep1_ctx["vset"], [{"page": 1, "part": "First Song"}])
            self.assertEqual(ep1_ctx["vrelated"], [])
            ep1_season = ep1_ctx["bangumi_season"]
            self.assertEqual(ep1_season["ssid"], 42001)
            self.assertEqual(ep1_season["ep_count"], 3)
            self.assertEqual(ep1_season["current_ep_id"], 1001)
            self.assertIsNone(ep1_season["prev_ep_id"])
            self.assertEqual(ep1_season["next_ep_id"], 1002)
            self.assertEqual(len(ep1_season["sections"]), 2)
            self.assertEqual(ep1_season["sections"][1]["title"], "PV")

            resp_ep2 = await client.get("/bangumi/play/ep1002")
            self.assertEqual(resp_ep2.status_code, 200)
            self.assertEqual(season_request.await_count, 1)

            ep2_ctx = render_bangumi.await_args.kwargs
            self.assertEqual(ep2_ctx["vid"], "BV1xx411c7mE")
            self.assertEqual(ep2_ctx["vinfo"]["title"], "Miku Chronicles - 2")
            self.assertEqual(ep2_ctx["vset"], [{"page": 1, "part": "Second Song"}])
            self.assertEqual(ep2_ctx["vrelated"], [])
            ep2_season = ep2_ctx["bangumi_season"]
            self.assertEqual(ep2_season["current_ep_id"], 1002)
            self.assertEqual(ep2_season["prev_ep_id"], 1001)
            self.assertEqual(ep2_season["next_ep_id"], 2001)

            resp_player_ep2 = await client.get("/api/component/player/BV1xx411c7mE/0?ep_id=1002")
            self.assertEqual(resp_player_ep2.status_code, 200)
            resp_player_pv = await client.get("/api/component/player/BV1xx411c7mF/0?ep_id=2001")
            self.assertEqual(resp_player_pv.status_code, 200)
            self.assertEqual(season_request.await_count, 1)
            self.assertEqual(seen_dash_calls, [(1002, 5002), (2001, 6001)])
            self.assertEqual(render_player.await_args.kwargs["vinfo"]["title"], "Miku Chronicles - PV1")

        self.assertEqual(fake_redis.pipeline_executes, 1)
        self.assertEqual(fake_redis.pipeline_batch_sizes, [4])

        season_key = versioned_key("pgc:season:42001")
        self.assertIn(season_key, fake_redis.store)
        stored_season = json.loads(fake_redis.store[season_key])
        self.assertEqual(
            set(stored_season.keys()),
            {
                "season_id",
                "title",
                "evaluate",
                "cover",
                "pub_time",
                "stat",
                "episodes",
                "section",
                "seasons",
                "areas",
                "styles",
                "new_ep",
                "rating",
                "fetched_at",
            },
        )
        self.assertNotIn("actors", stored_season)
        self.assertEqual(stored_season["areas"], [{"id": 2, "name": "Japan"}])
        self.assertNotIn("rights", stored_season)
        self.assertNotIn("danmakus", stored_season["stat"])
        self.assertEqual(
            set(stored_season["episodes"][0].keys()),
            {"id", "bvid", "cid", "title", "long_title", "cover", "duration"},
        )
        self.assertEqual(
            set(stored_season["section"][0]["episodes"][0].keys()),
            {"id", "bvid", "cid", "title", "long_title", "cover", "duration"},
        )

        for eid, expected_cid in ((1001, 5001), (1002, 5002), (2001, 6001)):
            ep_key = versioned_key(f"pgc:ep:{eid}")
            self.assertIn(ep_key, fake_redis.store)
            ep_doc = json.loads(fake_redis.store[ep_key])
            self.assertEqual(set(ep_doc.keys()), {"pic", "title", "cid", "season_id", "fetched_at"})
            self.assertEqual(ep_doc["cid"], expected_cid)
            self.assertEqual(ep_doc["season_id"], 42001)

    def test_normalize_episode_preserves_aid_when_present(self):
        with_aid = svc_pgc._normalize_episode(
            {
                "id": 99999,
                "aid": 170001,
                "cid": 5001,
                "title": "1",
                "long_title": "Ep 1",
                "cover": "https://i0.hdslb.com/ep.jpg",
                "duration": 1440000,
                "extra_dropped": "ignored",
            }
        )
        self.assertEqual(with_aid["aid"], 170001)
        self.assertNotIn("extra_dropped", with_aid)
        without_aid = svc_pgc._normalize_episode({"id": 99998, "bvid": "BV1xx411c7mD"})
        self.assertNotIn("aid", without_aid)

    def test_iter_season_episodes_and_parse_cached_season_guard_malformed_containers(self):
        self.assertEqual(svc_pgc.iter_season_episodes(None), [])
        self.assertEqual(svc_pgc.iter_season_episodes({"episodes": 123, "section": 456}), [])
        self.assertEqual(svc_pgc.iter_season_episodes({"episodes": "bad", "section": {"episodes": [{"id": 1}]}}), [])
        self.assertEqual(
            svc_pgc.iter_season_episodes(
                {
                    "episodes": [{"id": 1}],
                    "section": [
                        {"episodes": 999},
                        {"episodes": "not-a-list"},
                        {"episodes": [{"id": 2}]},
                    ],
                }
            ),
            [{"id": 1}, {"id": 2}],
        )

        self.assertIsNone(svc_pgc._parse_cached_season({"title": "S", "episodes": [], "section": 123}))
        self.assertIsNone(svc_pgc._parse_cached_season({"title": "S", "episodes": [], "section": "bad"}))
        self.assertIsNotNone(svc_pgc._parse_cached_season({"title": "S", "episodes": [], "section": None}))
        self.assertIsNotNone(svc_pgc._parse_cached_season({"title": "S", "episodes": []}))

    async def test_concurrent_cold_requests_coalesce_across_bangumi_play_and_player_component(self):
        fake_redis = FakeRedis()
        started = asyncio.Event()
        release = asyncio.Event()
        upstream_calls = 0

        async def slow_season(_api):
            nonlocal upstream_calls
            upstream_calls += 1
            started.set()
            await release.wait()
            return _sample_season_response()

        render_bangumi = AsyncMock(return_value="<html>bangumi</html>")
        render_player = AsyncMock(return_value="<html>player</html>")

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch("miku.api.client.Api", FakeApi.factory(handler=slow_season)),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "appcred", None),
            patch.object(views_bangumi.shared, "render_template_with_theme", render_bangumi),
            patch.object(views_video, "render_template_with_theme", render_player),
            patch.object(dash_fetch.appredis, "get", AsyncMock(return_value=None)),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(return_value=True)),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=_sample_dash())),
        ):

            async def hit_play():
                async with app.test_request_context("/bangumi/play/ep1001"):
                    return await views_bangumi.bangumi_play(1001)

            async def hit_player():
                async with app.test_request_context("/api/component/player/BV1xx411c7mD/0?ep_id=1001"):
                    return await views_video.api_component_player("BV1xx411c7mD", 0)

            tasks = [
                asyncio.create_task(hit_play()),
                asyncio.create_task(hit_play()),
                asyncio.create_task(hit_player()),
                asyncio.create_task(hit_player()),
            ]

            await asyncio.wait_for(started.wait(), timeout=2.0)
            loop = asyncio.get_running_loop()
            sf_key = "pgc:ep:1001"
            while True:
                entry = svc_pgc._pgc_season_sf._loops.get(loop, {}).get(sf_key)
                if entry is not None and entry.waiters >= len(tasks):
                    break
                await asyncio.sleep(0)

            release.set()
            results = await asyncio.wait_for(asyncio.gather(*tasks), timeout=2.0)

        self.assertEqual(upstream_calls, 1)
        self.assertEqual(results[:2], ["<html>bangumi</html>", "<html>bangumi</html>"])
        self.assertEqual(results[2:], ["<html>player</html>", "<html>player</html>"])

    async def test_stale_season_served_when_upstream_refresh_fails_within_grace_window(self):
        fake_redis = FakeRedis()
        clock = _FakeClock()
        should_fail = False
        upstream_calls = 0

        async def season_handler(_api):
            nonlocal upstream_calls
            upstream_calls += 1
            if should_fail:
                raise RuntimeError("upstream 412")
            return _sample_season_response()

        render_bangumi = AsyncMock(return_value="<html>bangumi</html>")
        render_player = AsyncMock(return_value="<html>player</html>")

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch("miku.api.client.Api", FakeApi.factory(handler=season_handler)),
            patch.object(svc_cache.time, "time", clock),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "appcred", None),
            patch.object(views_bangumi.shared, "render_template_with_theme", render_bangumi),
            patch.object(views_video, "render_template_with_theme", render_player),
            patch.object(dash_fetch.appredis, "get", AsyncMock(return_value=None)),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(return_value=True)),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=_sample_dash())),
        ):
            client = app.test_client()
            resp_warm = await client.get("/bangumi/play/ep1001")
            self.assertEqual(resp_warm.status_code, 200)
            self.assertEqual(upstream_calls, 1)

            should_fail = True
            clock.advance(60 * 60 + 30)

            resp_stale_play = await client.get("/bangumi/play/ep1002")
            self.assertEqual(resp_stale_play.status_code, 200)
            self.assertEqual(render_bangumi.await_args.args[0], "video.html")
            self.assertEqual(render_bangumi.await_args.kwargs["vinfo"]["title"], "Miku Chronicles - 2")

            resp_stale_player = await client.get("/api/component/player/BV1xx411c7mE/0?ep_id=1002")
            self.assertEqual(resp_stale_player.status_code, 200)
            self.assertEqual(render_player.await_args.kwargs["vinfo"]["title"], "Miku Chronicles - 2")

            clock.advance(CACHE_STALE_GRACE_SECONDS + 10)
            resp_expired = await client.get("/bangumi/play/ep1002")
            self.assertEqual(resp_expired.status_code, 500)
            self.assertEqual(render_bangumi.await_args.args[0], "error.html")

    async def test_zero_ttl_bypasses_redis_reads_and_writes(self):
        fake_redis = FakeRedis()
        season_request = AsyncMock(side_effect=lambda: _sample_season_response())
        render_bangumi = AsyncMock(return_value="<html>bangumi</html>")

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch("miku.api.client.Api", FakeApi.factory(handler=lambda _api: season_request())),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=0),
            patch.object(shared_state, "appcred", None),
            patch.object(views_bangumi.shared, "render_template_with_theme", render_bangumi),
        ):
            client = app.test_client()
            resp1 = await client.get("/bangumi/play/ep1001")
            resp2 = await client.get("/bangumi/play/ep1001")

        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(season_request.await_count, 2)
        self.assertEqual(fake_redis.get_calls, 0)
        self.assertEqual(fake_redis.set_calls, 0)
        self.assertEqual(fake_redis.pipeline_calls, 0)

    async def test_redis_failures_fall_back_cleanly_to_live_fetch(self):
        broken_redis = FakeRedis(error=ConnectionError("redis down"))
        season_request = AsyncMock(side_effect=lambda: _sample_season_response())
        render_bangumi = AsyncMock(return_value="<html>bangumi</html>")
        render_player = AsyncMock(return_value="<html>player</html>")

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch("miku.api.client.Api", FakeApi.factory(handler=lambda _api: season_request())),
            patch.object(shared_state, "appredis", broken_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "appcred", None),
            patch.object(views_bangumi.shared, "render_template_with_theme", render_bangumi),
            patch.object(views_video, "render_template_with_theme", render_player),
            patch.object(dash_fetch.appredis, "get", AsyncMock(return_value=None)),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(return_value=True)),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=_sample_dash())),
        ):
            client = app.test_client()
            resp_play = await client.get("/bangumi/play/ep1001")
            resp_player = await client.get("/api/component/player/BV1xx411c7mD/0?ep_id=1001")

        self.assertEqual(resp_play.status_code, 200)
        self.assertEqual(render_bangumi.await_args.args[0], "video.html")
        self.assertEqual(resp_player.status_code, 200)
        self.assertEqual(render_player.await_args.kwargs["vinfo"]["title"], "Miku Chronicles - 1")
        self.assertGreaterEqual(broken_redis.get_calls, 1)

    async def test_cache_mset_batches_writes_and_fails_silently(self):
        fake_redis = FakeRedis()
        await cache_mset(
            fake_redis,
            {
                "pgc:ep:1": {"pic": "a.jpg", "title": "A", "cid": 1, "season_id": 9},
                "pgc:ep:2": {"pic": "b.jpg", "title": "B", "cid": 2, "season_id": 9},
            },
            ttl_seconds=120,
        )
        self.assertEqual(fake_redis.pipeline_calls, 1)
        self.assertEqual(fake_redis.pipeline_executes, 1)
        self.assertEqual(fake_redis.pipeline_batch_sizes, [2])
        self.assertIn(versioned_key("pgc:ep:1"), fake_redis.store)
        self.assertIn(versioned_key("pgc:ep:2"), fake_redis.store)

        failing_pipe = MagicMock()
        failing_pipe.set = MagicMock()
        failing_pipe.execute = AsyncMock(side_effect=ConnectionError("pipe failed"))
        failing_redis = MagicMock()
        failing_redis.pipeline = MagicMock(return_value=failing_pipe)
        await cache_mset(failing_redis, {"pgc:ep:3": {"cid": 3}}, ttl_seconds=60)
        failing_pipe.execute.assert_awaited_once()

    async def test_concurrent_singleflight_error_falls_back_to_caller_stale_cache(self):
        started = asyncio.Event()
        release = asyncio.Event()
        stale_season = {
            "season_id": 42001,
            "title": "Stale Miku",
            "evaluate": "Stale desc",
            "cover": "https://i0.hdslb.com/cover.jpg",
            "pub_time": "",
            "stat": {},
            "episodes": [{"id": 1001, "bvid": "BV1xx411c7mD", "cid": 5001, "title": "1"}],
            "section": [],
        }
        stale_res = svc_pgc.PgcSeasonResult(
            season=stale_season,
            episode=stale_season["episodes"][0],
            from_cache=True,
            stale=True,
        )

        async def failing_upstream(*, ep_id=None, season_id=None, credential=None):
            started.set()
            await release.wait()
            raise RuntimeError("upstream boom")

        async def fake_lookup(_ep_id, _ttl):
            return None, stale_res

        with (
            patch.object(svc_pgc, "_pgc_cache_ttl_seconds", return_value=60),
            patch.object(svc_pgc, "_lookup_cached_season", side_effect=fake_lookup),
            patch.object(svc_pgc, "_fetch_season_upstream", side_effect=failing_upstream),
        ):
            # Leader skips cache read (like get_pgc_episode_meta), so leader's stale_result is None.
            # Follower has local stale_result and joins leader's in-flight singleflight call.
            leader_task = asyncio.create_task(svc_pgc.get_pgc_season_by_ep(1001, _skip_cache_read=True))
            await asyncio.wait_for(started.wait(), timeout=2.0)
            follower_task = asyncio.create_task(svc_pgc.get_pgc_season_by_ep(1001))
            await asyncio.sleep(0.02)
            release.set()

            with self.assertRaises(RuntimeError):
                await leader_task
            follower_res = await follower_task

        self.assertIs(follower_res, stale_res)
        self.assertTrue(follower_res.stale)
        self.assertTrue(follower_res.from_cache)

    async def test_singleflight_cancelled_error_propagates_even_with_stale_cache(self):
        stale_season = {
            "season_id": 42001,
            "title": "Stale Miku",
            "evaluate": "",
            "cover": "",
            "pub_time": "",
            "stat": {},
            "episodes": [{"id": 1001, "bvid": "BV1xx411c7mD", "cid": 5001, "title": "1"}],
            "section": [],
        }
        stale_res = svc_pgc.PgcSeasonResult(
            season=stale_season,
            episode=stale_season["episodes"][0],
            from_cache=True,
            stale=True,
        )

        async def cancel_do(_key, _fn):
            raise asyncio.CancelledError()

        with (
            patch.object(svc_pgc, "_pgc_cache_ttl_seconds", return_value=60),
            patch.object(svc_pgc, "_lookup_cached_season", AsyncMock(return_value=(None, stale_res))),
            patch.object(svc_pgc._pgc_season_sf, "do", side_effect=cancel_do),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await svc_pgc.get_pgc_season_by_ep(1001)

    async def test_empty_pgc_season_skips_redis_write_and_uses_stale_or_raises(self):
        fake_redis = FakeRedis()
        clock = _FakeClock()

        with (
            patch.object(svc_cache.time, "time", clock),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(svc_pgc, "_fetch_season_upstream", AsyncMock(return_value={})),
        ):
            with self.assertRaises(ValueError):
                await svc_pgc.get_pgc_season_by_ssid(99901)
            self.assertEqual(fake_redis.set_calls, 0)
            self.assertEqual(fake_redis.pipeline_calls, 0)

        # Poisoned empty stub in Redis is rejected on read as a cache miss
        with (
            patch.object(svc_cache.time, "time", clock),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
        ):
            await shared_state.cache_set("pgc:season:99902", {"season_id": 99902, "title": "  ", "episodes": []}, 3600)
            fresh, stale = await svc_pgc._lookup_cached_season_by_ssid(99902, 3600)
            self.assertIsNone(fresh)
            self.assertIsNone(stale)

        # Valid zero-episode season with non-empty title caches normally; stale entry preserved if upstream later returns {}
        valid_zero_ep = {"season_id": 99903, "title": "Upcoming Anime", "episodes": [], "section": []}
        with (
            patch.object(svc_cache.time, "time", clock),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(svc_pgc, "_fetch_season_upstream", AsyncMock(return_value=valid_zero_ep)),
        ):
            res_ok = await svc_pgc.get_pgc_season_by_ssid(99903)
        self.assertEqual(res_ok.season["title"], "Upcoming Anime")
        self.assertFalse(res_ok.from_cache)

        writes_before_stale = fake_redis.pipeline_calls
        clock.advance(60 * 60 + 30)
        with (
            patch.object(svc_cache.time, "time", clock),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(svc_pgc, "_fetch_season_upstream", AsyncMock(return_value={})),
        ):
            res_stale = await svc_pgc.get_pgc_season_by_ssid(99903)
        self.assertTrue(res_stale.stale)
        self.assertEqual(res_stale.season["title"], "Upcoming Anime")
        self.assertEqual(fake_redis.pipeline_calls, writes_before_stale)

    async def test_pgc_season_upstream_fetches_do_not_send_operator_session_cookies(self):
        from miku.api.credential import Credential

        cred = Credential(sessdata="op_sess", dedeuserid="99", buvid3="op_b3", bili_jct="op_jct")
        captured: list[tuple[bool, bool, dict]] = []

        async def record_api(api_inst):
            captured.append(
                (api_inst.kwargs.get("verify"), api_inst.kwargs.get("use_credential"), dict(api_inst.params))
            )
            return _sample_season_response()

        with patch("miku.api.client.Api", FakeApi.factory(handler=record_api)):
            ep_res = await svc_pgc._fetch_season_upstream(ep_id=1001, credential=cred)
            ssid_res = await svc_pgc._fetch_season_upstream(season_id=42001, credential=cred)

        self.assertEqual(ep_res["season_id"], 42001)
        self.assertEqual(ssid_res["season_id"], 42001)
        self.assertEqual(
            captured,
            [
                (False, False, {"ep_id": 1001}),
                (False, False, {"season_id": 42001}),
            ],
        )

    async def test_ep_season_lru_index_short_circuits_to_single_redis_get_and_falls_back_on_mismatch(self):
        fake_redis = FakeRedis()
        clock = _FakeClock()

        with (
            patch.object(svc_cache.time, "time", clock),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(
                svc_pgc, "_fetch_season_upstream", AsyncMock(return_value=_sample_season_response()["result"])
            ),
        ):
            # Cold fetch writes season + episodes and populates _ep_season_index
            cold = await svc_pgc.get_pgc_season_by_ep(1001)
            self.assertFalse(cold.from_cache)
            self.assertEqual(svc_pgc._ep_season_index.get(1002), 42001)

            # Warm episode playback for sibling ep 1002 must do exactly 1 Redis GET (pgc:season:42001)
            gets_before = fake_redis.get_calls
            warm = await svc_pgc.get_pgc_season_by_ep(1002)
            self.assertTrue(warm.from_cache)
            self.assertEqual(warm.episode["id"], 1002)
            self.assertEqual(fake_redis.get_calls - gets_before, 1)

            # Corrupting the LRU index to a missing season evicts the stale entry and falls back to pgc:ep -> pgc:season
            svc_pgc._ep_season_index[1002] = 999999
            recovered = await svc_pgc.get_pgc_season_by_ep(1002)
            self.assertTrue(recovered.from_cache)
            self.assertEqual(recovered.season["season_id"], 42001)
            self.assertEqual(svc_pgc._ep_season_index.get(1002), 42001)

            # clear_pgc_singleflight clears the LRU index too
            svc_pgc.clear_pgc_singleflight()
            self.assertEqual(len(svc_pgc._ep_season_index), 0)
