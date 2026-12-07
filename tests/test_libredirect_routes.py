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


if __name__ == "__main__":
    unittest.main()
