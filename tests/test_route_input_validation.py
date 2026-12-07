# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for route input validation against malformed URLs and query parameters."""

import unittest
from unittest.mock import AsyncMock, patch

import miku.app
import miku.views.audio as views_audio
import miku.views.bangumi as views_bangumi
import miku.views.home as views_home
import miku.views.live as views_live
import miku.views.video as views_video
from miku.api.exceptions import ResponseCodeException


class ZoneRouteValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_zone_id_returns_404(self):
        client = miku.app.app.test_client()
        for url in ("/vv/abc", "/vv/0", "/vv/-1", "/vv/²"):
            with self.subTest(url=url):
                resp = await client.get(url)
                self.assertEqual(resp.status_code, 404)

    async def test_zone_empty_archives_returns_404_and_invalid_page_defaults_to_1(self):
        mock_zone = AsyncMock(return_value={"archives": [], "page": {"num": 1, "size": 10, "count": 0}})
        client = miku.app.app.test_client()
        with patch.object(views_home.video_zone, "get_zone_new_videos", mock_zone):
            resp = await client.get("/vv/999999?i=abc")
        self.assertEqual(resp.status_code, 404)
        mock_zone.assert_awaited_once_with(999999, 1)


class SpaceAndAuthorValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_mid_returns_404_across_space_and_author_routes(self):
        client = miku.app.app.test_client()
        for url in (
            "/space/abc",
            "/space/0",
            "/space/²",
            "/space/abc/json",
            "/space/0/json",
            "/space/0/video",
            "/space/²/video",
            "/author/abc",
            "/author/0",
            "/opus/²",
            "/read/cv²",
        ):
            with self.subTest(url=url):
                resp = await client.get(url)
                self.assertEqual(resp.status_code, 404)


class BangumiQueryValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_bangumi_malformed_filter_and_order_do_not_500(self):
        class FakeApi:
            def __init__(self, *args, **kwargs):
                pass

            def update_params(self, **kwargs):
                return self

            @property
            def result(self):
                return AsyncMock(return_value={"list": [], "has_next": 0})()

        client = miku.app.app.test_client()
        with (
            patch("miku.api.client.Api", FakeApi),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            for url in (
                "/bangumi/?season_status=--1",
                "/bangumi/?season_status=%C2%B2",
                "/bangumi/?order=%C2%B2",
                "/bangumi/?order=--3",
            ):
                with self.subTest(url=url):
                    resp = await client.get(url)
                    self.assertEqual(resp.status_code, 200)


class SearchAndLivePageValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_invalid_page_defaults_to_1(self):
        mock_search = AsyncMock(return_value={"result": [], "page": 1, "numPages": 0, "numResults": 0})
        client = miku.app.app.test_client()
        with (
            patch.object(views_home.search, "search_by_type", mock_search),
            patch.object(views_home, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            resp = await client.get("/search?q=miku&i=abc")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_search.await_args.kwargs["page"], 1)

    async def test_live_list_invalid_page_defaults_to_1(self):
        mock_live = AsyncMock(return_value={"list": []})
        client = miku.app.app.test_client()
        with (
            patch.object(views_live.live_area, "get_list_by_area", mock_live),
            patch.object(views_live, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            resp = await client.get("/live?i=abc")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_live.await_args.kwargs["page"], 1)


class AudioAndPlayerValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_audio_zero_id_returns_400(self):
        client = miku.app.app.test_client()
        for url in ("/audio/au0", "/audio_list/am0"):
            with self.subTest(url=url):
                resp = await client.get(url)
                self.assertEqual(resp.status_code, 400)

    async def test_audio_list_upstream_error_returns_404(self):
        class FakeAudioList:
            def __init__(self, *args, **kwargs):
                pass

            async def get_song_list(self):
                raise ResponseCodeException(-404, "not found")

        client = miku.app.app.test_client()
        with (
            patch.object(views_audio.audio, "AudioList", FakeAudioList),
            patch.object(views_audio, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/audio_list/am999999999")
        self.assertEqual(resp.status_code, 404)

    async def test_player_component_unicode_ep_id_does_not_500(self):
        client = miku.app.app.test_client()
        with (
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="ok")),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "_resolve_progressive_sources", AsyncMock(return_value=[])),
            patch("miku.dash.video_get_dash_for_qn", AsyncMock(return_value={})),
        ):
            resp = await client.get("/api/component/player/BV17x411w7KC/0?ep_id=%C2%B2")
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
