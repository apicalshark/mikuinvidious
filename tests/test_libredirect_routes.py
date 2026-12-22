# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for LibRedirect-compatible Bilibili route aliases."""

import unittest
from unittest.mock import AsyncMock, patch

import miku.app
import miku.views.bangumi as views_bangumi
import miku.views.video as views_video
from quart import Response


class VideoPageQueryTests(unittest.IsolatedAsyncioTestCase):
    async def test_video_p_query_maps_to_zero_based_index(self):
        cases = [
            ("/video/BV17x411w7KC?p=1", 0, False),
            ("/video/BV17x411w7KC?p=2", 1, False),
            ("/video/BV17x411w7KC/?p=3", 2, False),
            ("/video/BV17x411w7KC?p=0", 0, False),
            ("/video/BV17x411w7KC?p=-5", 0, False),
            ("/video/BV17x411w7KC?p=invalid", 0, False),
            ("/video/BV17x411w7KC:4?p=2", 4, False),
            ("/video_listen/BV17x411w7KC?p=2", 1, True),
        ]
        client = miku.app.app.test_client()
        for url, expected_idx, expected_audio in cases:
            with self.subTest(url=url):
                mock_render = AsyncMock(return_value=Response("ok", status=200))
                with patch.object(views_video, "_render_video_page", mock_render):
                    resp = await client.get(url)
                self.assertEqual(resp.status_code, 200)
                mock_render.assert_awaited_once_with(
                    "BV17x411w7KC",
                    expected_idx,
                    is_audio=expected_audio,
                )

    async def test_out_of_range_video_index_falls_back_to_first_part(self):
        fake_vinfo = {
            "bvid": "BV17x411w7KC",
            "title": "Test Video",
            "owner": {"mid": 1, "name": "UP", "face": ""},
            "stat": {"view": 10, "like": 1, "coin": 1, "favorite": 1, "share": 1},
            "tid": 1,
            "tname": "Test",
            "desc": "",
            "pubdate": 1700000000,
            "duration": 60,
        }
        fake_vset = [
            {"page": 1, "part": "Part 1"},
            {"page": 2, "part": "Part 2"},
        ]

        class FakeVideo:
            def __init__(self, *args, **kwargs):
                pass

            async def get_info(self):
                return fake_vinfo

            async def get_tags(self, page_index=0):
                return []

            async def get_related(self):
                return []

            async def get_pages(self):
                return fake_vset

        captured_ctx = {}
        mock_cache_set = AsyncMock()
        mock_precache_dash = AsyncMock(return_value={})

        async def fake_render(template, **kwargs):
            captured_ctx.update(kwargs)
            _ = kwargs["vset"][kwargs["idx"]]
            return "ok"

        client = miku.app.app.test_client()
        with (
            patch.object(views_video.video, "Video", FakeVideo),
            patch.object(views_video, "cache_minutes", return_value=5),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", mock_cache_set),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", fake_render),
            patch("miku.dash.fetch.video_get_dash_for_qn", mock_precache_dash),
        ):
            resp = await client.get("/video/BV17x411w7KC?p=909090")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured_ctx["idx"], 0)
        for call in mock_cache_set.await_args_list:
            self.assertNotIn("909089", call.args[0])


class BangumiPlaySeasonRedirectTests(unittest.IsolatedAsyncioTestCase):
    async def test_bangumi_play_ss_redirects_to_view(self):
        client = miku.app.app.test_client()
        for url in ("/bangumi/play/ss12345", "/bangumi/play/ss12345/"):
            with self.subTest(url=url):
                resp = await client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), "/bangumi/view/12345")

    async def test_bangumi_play_ep_trailing_slash_matches(self):
        with patch.object(
            views_bangumi,
            "bangumi_play",
            wraps=views_bangumi.bangumi_play,
        ):
            adapter = miku.app.app.url_map.bind("localhost")
            endpoint, values = adapter.match("/bangumi/play/ep98765/")
            self.assertEqual(endpoint, "bangumi.bangumi_play")
            self.assertEqual(values, {"ep_id": 98765})


class SpaceTabRedirectTests(unittest.IsolatedAsyncioTestCase):
    async def test_space_subpaths_redirect_appropriately(self):
        cases = [
            ("/space/12345/video", "/space/12345/"),
            ("/space/12345/video/", "/space/12345/"),
            ("/space/12345/upload/video", "/space/12345/"),
            ("/space/12345/dynamic", "/space/12345/"),
            ("/space/12345/lists", "/space/12345/"),
            ("/space/12345/article", "/author/12345/"),
            ("/space/12345/upload/article/", "/author/12345/"),
            ("/space/12345/search/video?keyword=miku", "/space/12345/?q=miku"),
        ]
        client = miku.app.app.test_client()
        for url, expected_location in cases:
            with self.subTest(url=url):
                resp = await client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), expected_location)

    async def test_space_subpath_rejects_non_numeric_mid(self):
        client = miku.app.app.test_client()
        resp = await client.get("/space/notanumber/video")
        self.assertEqual(resp.status_code, 404)

    async def test_space_json_route_is_not_shadowed(self):
        adapter = miku.app.app.url_map.bind("localhost")
        endpoint, values = adapter.match("/space/12345/json")
        self.assertEqual(endpoint, "space_json_feed")
        self.assertEqual(values, {"mid": "12345"})

    async def test_space_atom_route_is_not_shadowed(self):
        adapter = miku.app.app.url_map.bind("localhost")
        endpoint, values = adapter.match("/space/12345/atom")
        self.assertEqual(endpoint, "space_atom_feed")
        self.assertEqual(values, {"mid": "12345"})


if __name__ == "__main__":
    unittest.main()
