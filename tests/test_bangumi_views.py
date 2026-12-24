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
            patch.object(views_bangumi.bangumi, "Bangumi", FailingBangumi),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/bangumi/view/12348")

        self.assertEqual(resp.status_code, 500)
        body = await resp.get_data(as_text=True)
        self.assertIn("Bangumi load failed", body)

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
            "meta": {"title": "Miku Chronicles"},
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
        self.assertEqual(mget_keys, ("nyaa:data:v1:42001", "bangumi:data:42001"))
        self.assertGreaterEqual(search_mock.await_count, 1)


if __name__ == "__main__":
    unittest.main()
