# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import AsyncMock, patch

import miku.app
import miku.views.bangumi as views_bangumi
from fake_api import FakeApi


class BangumiNullFieldTests(unittest.IsolatedAsyncioTestCase):
    async def test_bangumi_home_handles_null_list(self):
        client = miku.app.app.test_client()
        with (
            patch("miku.api.client.Api", FakeApi.factory(response={"list": None, "has_next": 0})),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/bangumi/")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertNotIn("bangumi.min.js", body)

    async def test_bangumi_view_falls_back_to_section_when_main_section_is_null(self):
        class FakeBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {
                    "media": {
                        "title": "Test Season",
                        "cover": "http://i0.hdslb.com/bfs/bangumi/cover.jpg",
                        "evaluate": "Desc",
                        "areas": [],
                        "styles": [],
                        "new_ep": {"index_show": "1 ep"},
                        "rating": {"score": 9.5, "count": 100},
                        "stat": {"views": 1000, "favorites": 50},
                    }
                }

            async def get_episode_list(self):
                return {
                    "main_section": None,
                    "section": [
                        None,
                        {
                            "episodes": [
                                {
                                    "id": 999,
                                    "title": "1",
                                    "long_title": "Fallback Episode",
                                    "bvid": "BV1xx411c7mD",
                                    "aid": 170001,
                                }
                            ]
                        },
                    ],
                }

        client = miku.app.app.test_client()
        with (
            patch.object(views_bangumi, "get_pgc_season_by_ssid", AsyncMock(side_effect=ValueError("empty"))),
            patch.object(views_bangumi.bangumi, "Bangumi", FakeBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/bangumi/view/12345")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("Test Season", body)
        self.assertIn("Fallback Episode", body)
        self.assertNotIn("player.css", body)
        self.assertIn("bangumi.min.js", body)

    async def test_bangumi_view_handles_null_media_episodes(self):
        class FakeBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {
                    "media": {
                        "title": "Season With Null Episodes",
                        "cover": "http://i0.hdslb.com/bfs/bangumi/cover.jpg",
                        "evaluate": "Desc",
                        "episodes": None,
                        "areas": [],
                        "styles": [],
                        "new_ep": {"index_show": "0 eps"},
                        "rating": {"score": 9.0, "count": 10},
                        "stat": {"views": 500, "favorites": 20},
                    }
                }

            async def get_episode_list(self):
                return {"main_section": None, "section": None}

        client = miku.app.app.test_client()
        with (
            patch.object(views_bangumi, "get_pgc_season_by_ssid", AsyncMock(side_effect=ValueError("empty"))),
            patch.object(views_bangumi.bangumi, "Bangumi", FakeBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
            patch.object(views_bangumi.shared, "cache_set", AsyncMock()),
        ):
            resp = await client.get("/bangumi/view/12346")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        main_body = body.split("<main", 1)[1]
        self.assertIn("Season With Null Episodes", main_body)
        self.assertNotIn("Bangumi load failed", main_body)

    async def test_bangumi_view_handles_null_areas(self):
        class FakeBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {
                    "media": {
                        "title": "Season With Null Areas",
                        "cover": "http://i0.hdslb.com/bfs/bangumi/cover.jpg",
                        "evaluate": "Desc",
                        "areas": None,
                        "rating": None,
                    }
                }

            async def get_episode_list(self):
                return {"main_section": {"episodes": []}}

        client = miku.app.app.test_client()
        with (
            patch.object(views_bangumi, "get_pgc_season_by_ssid", AsyncMock(side_effect=ValueError("empty"))),
            patch.object(views_bangumi.bangumi, "Bangumi", FakeBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
            patch.object(views_bangumi.shared, "cache_set", AsyncMock()),
        ):
            resp = await client.get("/bangumi/view/12347")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("Season With Null Areas", body)

    async def test_bangumi_view_returns_500_on_error(self):
        class FailingBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                raise RuntimeError("upstream error")

        client = miku.app.app.test_client()
        with (
            patch.object(views_bangumi, "get_pgc_season_by_ssid", AsyncMock(side_effect=ValueError("empty"))),
            patch.object(views_bangumi.bangumi, "Bangumi", FailingBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/bangumi/view/12348")

        self.assertEqual(resp.status_code, 500)
        body = await resp.get_data(as_text=True)
        self.assertIn("Bangumi load failed", body)

    async def test_bangumi_fallback_normalizes_malformed_seasons_and_areas(self):
        class MalformedFallbackBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {
                    "media": {
                        "title": "Malformed Fallback Season",
                        "cover": "http://i0.hdslb.com/bfs/bangumi/cover.jpg",
                        "evaluate": "Synopsis",
                        "seasons": [None, "corrupt_entry", {"season_id": 12350, "season_title": "S1"}],
                        "areas": 123,
                    }
                }

            async def get_episode_list(self):
                return {"main_section": {"episodes": []}}

        client = miku.app.app.test_client()
        with (
            patch.object(views_bangumi, "get_pgc_season_by_ssid", AsyncMock(side_effect=ValueError("empty"))),
            patch.object(views_bangumi.bangumi, "Bangumi", MalformedFallbackBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
            patch.object(views_bangumi.shared, "cache_set", AsyncMock()),
        ):
            resp = await client.get("/bangumi/view/12350")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("Malformed Fallback Season", body)
        self.assertNotIn("bangumi-season-switcher", body)

    async def test_bangumi_view_template_guards_empty_seasons_and_malformed_areas(self):
        async with miku.app.app.test_request_context("/bangumi/view/12351"):
            html = await views_bangumi.shared.render_template_with_theme(
                "bangumi_view.html",
                meta={
                    "title": "Direct Template Season",
                    "cover": "",
                    "evaluate": "",
                    "seasons": [None, "corrupt"],
                    "areas": 999,
                },
                episodes=[],
                sections=[],
                seasons=[],
                ssid=12351,
                nyaa_enabled=False,
            )

        self.assertIn("Direct Template Season", html)
        self.assertNotIn("bangumi-season-switcher", html)

    async def test_bangumi_view_falls_back_when_pgc_season_unusable(self):
        from types import SimpleNamespace

        empty_pgc = SimpleNamespace(
            season={"season_id": 12352, "title": "", "episodes": [], "section": []},
            episode=None,
            from_cache=False,
            stale=False,
        )

        class LegacyFallbackBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {"media": {"title": "Recovered Legacy Season", "cover": "", "evaluate": ""}}

            async def get_episode_list(self):
                return {"main_section": {"episodes": []}}

        client = miku.app.app.test_client()
        with (
            patch.object(views_bangumi, "get_pgc_season_by_ssid", AsyncMock(return_value=empty_pgc)),
            patch.object(views_bangumi.bangumi, "Bangumi", LegacyFallbackBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/bangumi/view/12352")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("Recovered Legacy Season", body)

    async def test_normalize_hub_episode_and_views_tolerate_invalid_aid(self):
        from types import SimpleNamespace

        for bad_aid in (-1, 0, True, "--", "abc", 1 << 51, [], {}):
            with self.subTest(bad_aid=bad_aid):
                ep = views_bangumi._normalize_hub_episode({"id": 501, "title": "1", "bvid": "", "aid": bad_aid})
                self.assertIsNone(ep["bvid"])
                self.assertEqual(ep["ep_id"], 501)

        ep_valid_int = views_bangumi._normalize_hub_episode({"id": 502, "title": "2", "bvid": "", "aid": 170001})
        ep_valid_str = views_bangumi._normalize_hub_episode({"id": 503, "title": "3", "bvid": "", "aid": "170001"})
        self.assertTrue(ep_valid_int["bvid"].startswith("BV"))
        self.assertEqual(ep_valid_int["bvid"], ep_valid_str["bvid"])

        pgc_with_bad_aid = SimpleNamespace(
            season={
                "season_id": 12353,
                "title": "PGC Bad Aid Season",
                "cover": "",
                "evaluate": "",
                "areas": [],
                "episodes": [
                    {"id": 601, "title": "1", "long_title": "Ep 1", "bvid": "", "aid": -1},
                    {"id": 603, "title": "2", "long_title": "Ep 2", "bvid": "BV17x411w7KC", "aid": 170001},
                ],
            },
            episode=None,
            from_cache=False,
            stale=False,
        )
        client = miku.app.app.test_client()
        with patch.object(views_bangumi, "get_pgc_season_by_ssid", AsyncMock(return_value=pgc_with_bad_aid)):
            resp_pgc = await client.get("/bangumi/view/12353")
        self.assertEqual(resp_pgc.status_code, 200)
        pgc_body = await resp_pgc.get_data(as_text=True)
        self.assertIn("PGC Bad Aid Season", pgc_body)
        self.assertIn('data-bvid=""', pgc_body)
        self.assertIn('data-bvid="BV17x411w7KC"', pgc_body)
        self.assertNotIn('data-bvid="None"', pgc_body)

        class FallbackBadAidBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {"media": {"title": "Fallback Bad Aid Season", "cover": "", "evaluate": ""}}

            async def get_episode_list(self):
                return {"main_section": {"episodes": [{"id": 602, "title": "1", "bvid": "", "aid": -1}]}}

        with (
            patch.object(views_bangumi, "get_pgc_season_by_ssid", AsyncMock(side_effect=ValueError("empty"))),
            patch.object(views_bangumi.bangumi, "Bangumi", FallbackBadAidBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
        ):
            resp_fb = await client.get("/bangumi/view/12354")
        self.assertEqual(resp_fb.status_code, 200)
        fb_body = await resp_fb.get_data(as_text=True)
        self.assertIn("Fallback Bad Aid Season", fb_body)
        self.assertIn('data-bvid=""', fb_body)
        self.assertNotIn('data-bvid="None"', fb_body)

    async def test_bangumi_play_handles_null_stat_and_returns_500_on_error(self):
        from types import SimpleNamespace

        pgc_result = SimpleNamespace(
            season={
                "season_id": 123,
                "title": "Null Stat Season",
                "evaluate": "Desc",
                "cover": "https://i0.hdslb.com/bfs/bangumi/cover.jpg",
                "stat": None,
                "episodes": [
                    {
                        "id": 456,
                        "bvid": "BV1xx411c7mD",
                        "cid": 789,
                        "title": "1",
                        "long_title": "Ep 1",
                        "duration": 1440,
                    }
                ],
            },
            episode={
                "id": 456,
                "bvid": "BV1xx411c7mD",
                "cid": 789,
                "title": "1",
                "long_title": "Ep 1",
                "duration": 1440,
            },
        )
        client = miku.app.app.test_client()
        with patch.object(views_bangumi, "get_pgc_season_by_ep", AsyncMock(return_value=pgc_result)):
            resp = await client.get("/bangumi/play/ep456")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("Null Stat Season", body)

        with patch.object(views_bangumi, "get_pgc_season_by_ep", AsyncMock(side_effect=RuntimeError("boom"))):
            err_resp = await client.get("/bangumi/play/ep456")

        self.assertEqual(err_resp.status_code, 500)
        err_body = await err_resp.get_data(as_text=True)
        self.assertIn("Bangumi load failed", err_body)

    def test_pgc_duration_to_seconds_converts_ms_and_clamps_invalid(self):
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(1440000), 1440)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(2874000), 2874)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(8000), 8)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(500), 0)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(0), 0)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(-5000), 0)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(True), 0)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(False), 0)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds(None), 0)
        self.assertEqual(views_bangumi._pgc_duration_to_seconds("not-a-number"), 0)

    async def test_bangumi_play_renders_episode_durations_in_seconds_and_video_meta(self):
        from types import SimpleNamespace

        pgc_result = SimpleNamespace(
            season={
                "season_id": 124,
                "title": "Duration Season",
                "evaluate": "Desc",
                "cover": "https://i0.hdslb.com/bfs/bangumi/cover.jpg",
                "stat": {},
                "episodes": [
                    {
                        "id": 99991,
                        "bvid": "BV1xx411c7mD",
                        "cid": 701,
                        "title": "1",
                        "long_title": "Ep 1",
                        "duration": 1440000,
                    },
                    {
                        "id": 99992,
                        "bvid": "BV1xx411c7mD",
                        "cid": 702,
                        "title": "2",
                        "long_title": "Ep 2",
                        "duration": 2874000,
                    },
                ],
            },
            episode={
                "id": 99991,
                "bvid": "BV1xx411c7mD",
                "cid": 701,
                "title": "1",
                "long_title": "Ep 1",
                "duration": 1440000,
            },
        )
        client = miku.app.app.test_client()
        with patch.object(views_bangumi, "get_pgc_season_by_ep", AsyncMock(return_value=pgc_result)):
            resp = await client.get("/bangumi/play/ep99991")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("0:24:00", body)
        self.assertIn("0:47:54", body)
        self.assertNotIn("days,", body)
        self.assertRegex(body, r'"?duration"?:\s*1440\b')

    async def test_bangumi_play_resolves_bvid_from_aid_and_rejects_unresolvable_episode(self):
        from types import SimpleNamespace

        from miku.api.bvid import av2bv

        expected_bvid = av2bv(170001)
        pgc_with_aid = SimpleNamespace(
            season={
                "season_id": 125,
                "title": "Aid Fallback Season",
                "evaluate": "Desc",
                "cover": "https://i0.hdslb.com/bfs/bangumi/cover.jpg",
                "stat": {},
                "episodes": [
                    {
                        "id": 88881,
                        "aid": 170001,
                        "cid": 801,
                        "title": "1",
                        "long_title": "Ep 1",
                        "duration": 1440000,
                    }
                ],
            },
            episode={
                "id": 88881,
                "aid": 170001,
                "cid": 801,
                "title": "1",
                "long_title": "Ep 1",
                "duration": 1440000,
            },
        )
        client = miku.app.app.test_client()
        with patch.object(views_bangumi, "get_pgc_season_by_ep", AsyncMock(return_value=pgc_with_aid)):
            resp = await client.get("/bangumi/play/ep88881")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn(expected_bvid, body)
        self.assertNotIn("/video/None", body)
        self.assertNotIn("current_vid = 'None'", body)

        pgc_unresolvable = SimpleNamespace(
            season={
                "season_id": 126,
                "title": "Broken Season",
                "evaluate": "Desc",
                "cover": "https://i0.hdslb.com/bfs/bangumi/cover.jpg",
                "stat": {},
                "episodes": [{"id": 88882, "cid": 802, "title": "1"}],
            },
            episode={"id": 88882, "cid": 802, "title": "1"},
        )
        with patch.object(views_bangumi, "get_pgc_season_by_ep", AsyncMock(return_value=pgc_unresolvable)):
            err_resp = await client.get("/bangumi/play/ep88882")

        self.assertEqual(err_resp.status_code, 500)
        err_body = await err_resp.get_data(as_text=True)
        self.assertIn("Bangumi load failed", err_body)
        self.assertNotIn("/video/None", err_body)

    async def test_api_component_player_bangumi_audio_mode_links_back_to_ep_id(self):
        import miku.dash.fetch as dash_fetch
        import miku.services.pgc as pgc_service
        import miku.views.video as views_video

        dash_payload = {
            "dash": {
                "video": [{"id": 80, "bandwidth": 1000, "SegmentBase": {"indexRange": "0-10"}}],
                "audio": [{"id": 30280, "bandwidth": 192000, "SegmentBase": {"indexRange": "0-10"}}],
            },
            "support_formats": [{"quality": 80, "new_description": "1080P"}],
        }
        client = miku.app.app.test_client()
        with (
            patch.object(
                pgc_service,
                "get_pgc_episode_meta",
                AsyncMock(return_value={"title": "Ep 1", "pic": "", "cid": 789}),
            ),
            patch.object(dash_fetch, "_load_dash_data", AsyncMock(return_value=dash_payload)),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video.video, "make_video") as mock_make_video,
        ):
            mock_make_video.return_value.get_info = AsyncMock(return_value={"title": "UGC", "pic": ""})

            resp_ep = await client.get("/api/component/player/BV1xx411c7mD/0?audio_only=1&ep_id=12345")
            self.assertEqual(resp_ep.status_code, 200)
            body_ep = await resp_ep.get_data(as_text=True)
            self.assertIn('href="/bangumi/play/ep12345?listen=0"', body_ep)

            resp_ep_ato = await client.get("/api/component/player/BV1xx411c7mD/0?audio_only=1&ep_id=12345&ato=1")
            self.assertEqual(resp_ep_ato.status_code, 200)
            body_ep_ato = await resp_ep_ato.get_data(as_text=True)
            self.assertIn('href="/bangumi/play/ep12345?listen=0&amp;ato=1"', body_ep_ato)

            resp_ugc = await client.get("/api/component/player/BV1xx411c7mD/0?audio_only=1")
            self.assertEqual(resp_ugc.status_code, 200)
            body_ugc = await resp_ugc.get_data(as_text=True)
            self.assertIn('href="/video/BV1xx411c7mD?listen=0"', body_ugc)

    async def test_bangumi_nyaa_api_batches_mget_and_enforces_per_key_ttl(self):
        import time

        now = time.time()
        # Nyaa entry is older than NYAA_CACHE_TTL (expired), while bangumi meta is fresh within bangumi_ttl
        expired_nyaa = {
            "collection_torrents": [],
            "ep_torrents": {},
            "search_query": "old",
            "is_fallback": False,
            "fetched_at": now - (views_bangumi.NYAA_CACHE_TTL + 60),
        }
        fresh_bg = {
            "season_id": 42001,
            "title": "Miku Chronicles",
            "fetched_at": now - 10,
        }
        mget_mock = AsyncMock(return_value=[expired_nyaa, fresh_bg])
        get_mock = AsyncMock(side_effect=AssertionError("cache_get should not be called when bangumi_ttl > 0"))
        set_mock = AsyncMock()
        search_mock = AsyncMock(return_value=[])
        get_meta_mock = AsyncMock(side_effect=AssertionError("upstream get_meta should not be called"))

        client = miku.app.app.test_client()
        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=24 * 60),
            patch.object(views_bangumi.shared, "cache_mget", mget_mock),
            patch.object(views_bangumi.shared, "cache_get", get_mock),
            patch.object(views_bangumi.shared, "cache_set", set_mock),
            patch.object(views_bangumi, "search_nyaa", search_mock),
            patch.object(views_bangumi.bangumi.Bangumi, "get_meta", get_meta_mock),
        ):
            resp = await client.get("/bangumi/api/nyaa/42001")

        self.assertEqual(resp.status_code, 200)
        mget_mock.assert_awaited_once()
        mget_keys = mget_mock.await_args.args[0]
        self.assertEqual(mget_keys, ("nyaa:data:v1:42001", "pgc:season:42001"))
        self.assertGreaterEqual(search_mock.await_count, 1)

    async def test_build_nyaa_data_reads_pgc_season_cache_and_falls_back_to_get_meta(self):
        # Direct cache_get hit on pgc:season:{ssid} skips b.get_meta()
        get_hit = AsyncMock(return_value={"season_id": 42002, "title": "Cached Season Title"})
        set_mock = AsyncMock()
        search_mock = AsyncMock(return_value=[])
        get_meta_fail = AsyncMock(side_effect=AssertionError("should not call get_meta on cache hit"))

        with (
            patch.object(views_bangumi.shared, "cache_minutes", return_value=60),
            patch.object(views_bangumi.shared, "cache_get", get_hit),
            patch.object(views_bangumi.shared, "cache_set", set_mock),
            patch.object(views_bangumi, "search_nyaa", search_mock),
            patch.object(views_bangumi.bangumi.Bangumi, "get_meta", get_meta_fail),
        ):
            data, _ = await views_bangumi._build_nyaa_data(42002, "nyaa:data:v1:42002")

        self.assertIsNotNone(data)
        get_hit.assert_awaited_once_with("pgc:season:42002", 3600)
        self.assertEqual(data["search_query"], "Cached Season Title")

        # Missing or empty-title cache entry falls back to b.get_meta()
        for cached_val in (None, {"season_id": 42003, "title": ""}, {"season_id": 42003, "title": 123}):
            with self.subTest(cached_val=cached_val):
                get_miss = AsyncMock(return_value=cached_val)
                get_meta_ok = AsyncMock(return_value={"media": {"title": "Upstream Fallback Title"}})
                with (
                    patch.object(views_bangumi.shared, "cache_minutes", return_value=60),
                    patch.object(views_bangumi.shared, "cache_get", get_miss),
                    patch.object(views_bangumi.shared, "cache_set", AsyncMock()),
                    patch.object(views_bangumi, "search_nyaa", AsyncMock(return_value=[])),
                    patch.object(views_bangumi.bangumi.Bangumi, "get_meta", get_meta_ok),
                ):
                    data_fb, _ = await views_bangumi._build_nyaa_data(42003, "nyaa:data:v1:42003")
                self.assertIsNotNone(data_fb)
                get_meta_ok.assert_awaited_once()
                self.assertEqual(data_fb["search_query"], "Upstream Fallback Title")

    async def test_build_nyaa_data_handles_null_or_malformed_media_metadata(self):
        for payload in (
            {"media": None},
            None,
            ["not-a-dict"],
            "not-a-dict",
            {"media": "not-a-dict"},
            {"media": {"title": None}},
            {"media": {"title": 123}},
        ):
            with self.subTest(payload=payload):
                get_meta_mock = AsyncMock(return_value=payload)
                search_mock = AsyncMock(side_effect=AssertionError("should not call search_nyaa"))
                with (
                    patch.object(views_bangumi.shared, "cache_minutes", return_value=60),
                    patch.object(views_bangumi.shared, "cache_get", AsyncMock(return_value=None)),
                    patch.object(views_bangumi.shared, "cache_set", AsyncMock()),
                    patch.object(views_bangumi, "search_nyaa", search_mock),
                    patch.object(views_bangumi.bangumi.Bangumi, "get_meta", get_meta_mock),
                ):
                    data, cacheable = await views_bangumi._build_nyaa_data(42004, "nyaa:data:v1:42004")
                self.assertIsNone(data)
                self.assertFalse(cacheable)
                search_mock.assert_not_awaited()

    async def test_bangumi_nyaa_api_returns_200_empty_payload_when_media_is_null(self):
        client = miku.app.app.test_client()
        get_meta_mock = AsyncMock(return_value={"media": None})
        search_mock = AsyncMock(side_effect=AssertionError("should not call search_nyaa"))
        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=60),
            patch.object(views_bangumi.shared, "cache_mget", AsyncMock(return_value=(None, None))),
            patch.object(views_bangumi.shared, "cache_set", AsyncMock()),
            patch.object(views_bangumi, "search_nyaa", search_mock),
            patch.object(views_bangumi.bangumi.Bangumi, "get_meta", get_meta_mock),
        ):
            resp = await client.get("/bangumi/api/nyaa/42005")
        self.assertEqual(resp.status_code, 200)
        body = await resp.get_json()
        self.assertEqual(body, views_bangumi._empty_nyaa_payload())
        search_mock.assert_not_awaited()

    async def test_bangumi_zero_id_routes_return_404_without_upstream_calls(self):
        client = miku.app.app.test_client()
        ep_mock = AsyncMock(side_effect=AssertionError("get_pgc_season_by_ep must not be called for id 0"))
        ss_mock = AsyncMock(side_effect=AssertionError("get_pgc_season_by_ssid must not be called for id 0"))
        search_mock = AsyncMock(side_effect=AssertionError("search_nyaa must not be called for id 0"))
        with (
            patch.object(views_bangumi, "get_pgc_season_by_ep", ep_mock),
            patch.object(views_bangumi, "get_pgc_season_by_ssid", ss_mock),
            patch.object(views_bangumi, "search_nyaa", search_mock),
        ):
            for path in (
                "/bangumi/play/ep0",
                "/bangumi/play/ep0/",
                "/bangumi/view/0",
                "/bangumi/play/ss0",
                "/bangumi/play/ss0/",
                "/bangumi/api/nyaa/0",
            ):
                with self.subTest(path=path):
                    resp = await client.get(path)
                    self.assertEqual(resp.status_code, 404)
        ep_mock.assert_not_awaited()
        ss_mock.assert_not_awaited()
        search_mock.assert_not_awaited()

    def test_collect_hub_sections_drops_episodes_with_missing_or_invalid_ids(self):
        main_raw = [
            {"id": None, "title": "Null ID"},
            {"id": 0, "ep_id": -1, "title": "Non-positive"},
            {"id": True, "ep_id": "bad", "title": "Bool/Bad"},
            {"id": "bad", "ep_id": "1002", "title": "Fallback ep_id"},
            {"id": 1001, "title": "Valid int"},
        ]
        extra_raw = [
            {"title": "All Bad", "episodes": [{"id": None}, {"id": ""}]},
            {"title": "Mixed", "episodes": [{"id": False}, {"id": "2001", "title": "SP1"}]},
        ]
        sections, flat = views_bangumi._collect_hub_sections(main_raw, extra_raw)
        self.assertEqual([ep["ep_id"] for ep in flat], [1002, 1001, 2001])
        self.assertEqual([s["title"] for s in sections], ["", "Mixed"])
        self.assertEqual([ep["ep_id"] for ep in sections[0]["episodes"]], [1002, 1001])
        self.assertEqual([ep["ep_id"] for ep in sections[1]["episodes"]], [2001])

    async def test_bangumi_index_handles_non_string_cover_and_non_dict_entries(self):
        payload = {
            "list": [
                None,
                "bad-entry",
                123,
                {"season_id": 1001, "title": "Non-String Cover", "cover": ["not-a-string"]},
                {"season_id": 1002, "title": "Valid Show", "cover": "http://i0.hdslb.com/bfs/bangumi/ok.jpg"},
            ],
            "has_next": 0,
        }
        client = miku.app.app.test_client()
        with patch.object(views_bangumi, "cached_singleflight_load", AsyncMock(return_value=(payload, False))):
            resp = await client.get("/bangumi/")
            body = await resp.get_data(as_text=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn("Non-String Cover", body)
        self.assertIn("Valid Show", body)
        self.assertNotIn("/bangumi/view/None", body)

        meta = views_bangumi._meta_from_season({"title": "Show", "cover": ["bad"]})
        self.assertEqual(meta["cover"], "")
        merged = views_bangumi._merge_legacy_meta(meta, {"cover": "http://i0.hdslb.com/bfs/bangumi/legacy.jpg"})
        self.assertEqual(merged["cover"], "https://i0.hdslb.com/bfs/bangumi/legacy.jpg")
        merged_bad = views_bangumi._merge_legacy_meta({"title": "Show", "cover": ""}, {"cover": {"bad": 1}})
        self.assertEqual(merged_bad["cover"], "")


if __name__ == "__main__":
    unittest.main()
