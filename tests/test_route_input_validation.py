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
from fake_api import FakeApi
from miku.api.exceptions import NetworkException, ResponseCodeException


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
        client = miku.app.app.test_client()
        with (
            patch("miku.api.client.Api", FakeApi.factory(response={"list": [], "has_next": 0})),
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

    async def test_bangumi_unconfigured_filters_and_order_fall_back_to_canonical_cache_key(self):
        client = miku.app.app.test_client()
        seen_keys: list[str] = []
        render_mock = AsyncMock(return_value="ok")

        async def recording_cache_get(key, ttl):
            seen_keys.append(key)
            return None

        with (
            patch("miku.api.client.Api", FakeApi.factory(response={"list": [], "has_next": 0})),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=15),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(side_effect=recording_cache_get)),
            patch.object(views_bangumi.shared, "cache_set", AsyncMock()),
            patch.object(views_bangumi.shared, "render_template_with_theme", render_mock),
        ):
            r_default = await client.get("/bangumi/")
            r_invalid = await client.get(
                "/bangumi/?season_status=arbitrary-injection&year=9999&order=999&unknown_param=foo"
            )

        self.assertEqual(r_default.status_code, 200)
        self.assertEqual(r_invalid.status_code, 200)
        self.assertEqual(len(set(seen_keys)), 1)
        self.assertTrue(seen_keys[0].startswith("bangumi:index:"))
        self.assertEqual(render_mock.await_args_list[-1].kwargs["current_filters"]["season_status"], "-1")
        self.assertEqual(render_mock.await_args_list[-1].kwargs["current_filters"]["year"], "-1")
        self.assertEqual(render_mock.await_args_list[-1].kwargs["current_order"], "3")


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

    async def test_audio_list_transient_network_error_preserves_503(self):
        class FakeAudioList:
            def __init__(self, *args, **kwargs):
                pass

            async def get_song_list(self):
                raise NetworkException(503, "service unavailable")

        client = miku.app.app.test_client()
        with (
            patch.object(views_audio.audio, "AudioList", FakeAudioList),
            patch.object(views_audio, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/audio_list/am999999999")
        self.assertEqual(resp.status_code, 503)

    async def test_player_component_unicode_ep_id_does_not_500(self):
        client = miku.app.app.test_client()
        with (
            patch.object(views_video.video.Video, "get_info", AsyncMock(return_value={"pic": ""})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="ok")),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "_resolve_progressive_sources", AsyncMock(return_value=[])),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value={})),
        ):
            resp = await client.get("/api/component/player/BV17x411w7KC/0?ep_id=%C2%B2")
        self.assertEqual(resp.status_code, 200)

    async def test_video_out_of_range_page_retries_tags_and_uses_canonical_cache(self):
        cache_store = {}
        tag_indices = []
        render_mock = AsyncMock(return_value="ok")

        async def fake_cache_get(key, ttl):
            return cache_store.get(key)

        async def fake_cache_set(key, val, ttl):
            cache_store[key] = val

        class FakeVideo:
            def __init__(self, *args, **kwargs):
                pass

            async def get_info(self, **kwargs):
                return {"bvid": "BV17x411w7KC", "title": "Test", "owner": {"mid": 1, "name": "UP"}}

            async def get_tags(self, idx):
                tag_indices.append(idx)
                if idx != 0:
                    raise ValueError("invalid page index")
                return [{"tag_name": "miku"}]

            async def get_related(self, **kwargs):
                return []

            async def get_pages(self):
                return [{"page": 1, "part": "P1"}, {"page": 2, "part": "P2"}]

        client = miku.app.app.test_client()
        with (
            patch.object(views_video.video, "Video", FakeVideo),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(side_effect=fake_cache_get)),
            patch.object(views_video, "cache_set", AsyncMock(side_effect=fake_cache_set)),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", render_mock),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value={})),
        ):
            resp1 = await client.get("/video/BV17x411w7KC?p=999")
            resp2 = await client.get("/video/BV17x411w7KC?p=888")
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(tag_indices, [0])
        self.assertIn("video:data:BV17x411w7KC:0", cache_store)
        self.assertEqual(render_mock.await_args_list[0].kwargs["vtags"], [{"tag_name": "miku"}])
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.headers.get("X-Cache"), "HIT")
        self.assertEqual(tag_indices, [0])

    async def test_audio_and_audio_list_handle_null_statistic(self):
        class FakeAudio:
            def __init__(self, *args, **kwargs):
                pass

            async def get_info(self):
                return {
                    "title": "Null Stat Song",
                    "cover": "http://i0.hdslb.com/bfs/music/cover.jpg",
                    "intro": "desc",
                    "author": "Artist",
                    "mid": 123,
                    "passtime": 1700000000,
                    "statistic": None,
                }

            async def get_download_url(self):
                return {"cdns": ["https://upos-sz-mirrorcos.bilivideo.com/audio.m4a"]}

        class FakeAudioList:
            def __init__(self, *args, **kwargs):
                pass

            async def get_song_list(self):
                return {"data": [{"id": 12345, "title": "Song 1", "duration": 180, "cover": ""}]}

            async def get_info(self):
                return {"title": "My Playlist"}

        client = miku.app.app.test_client()
        with (
            patch.object(views_audio.audio, "Audio", FakeAudio),
            patch.object(views_audio.audio, "AudioList", FakeAudioList),
            patch.object(views_audio, "cache_minutes", return_value=0),
            patch.object(
                views_audio, "_fetch_audio_comments_safe", AsyncMock(return_value={"page": {"count": 0}, "replies": []})
            ),
            patch.object(views_audio.appredis, "exists", AsyncMock(return_value=True)),
            patch.object(views_audio.appredis, "mget", AsyncMock(return_value=(b"https://cdn/a.m4a", b"12345"))),
        ):
            r_audio = await client.get("/audio/au12345")
            r_list = await client.get("/audio_list/am12345")

        self.assertEqual(r_audio.status_code, 200)
        self.assertIn("Null Stat Song", await r_audio.get_data(as_text=True))
        self.assertEqual(r_list.status_code, 200)
        self.assertIn("Null Stat Song", await r_list.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
