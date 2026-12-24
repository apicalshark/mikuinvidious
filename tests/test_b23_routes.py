# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import AsyncMock, patch

from miku.api import search as search_api
from miku.app import app


class TestSearchAutoJump(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = app.test_client()

    async def test_search_b23_url_redirects_to_video(self):
        with patch(
            "miku.views.home.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/video/BV1xx411c7xx"}),
        ) as mock_resolve:
            resp = await self.client.get("/search?q=https://b23.tv/abc123")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/video/BV1xx411c7xx")
            mock_resolve.assert_awaited_once_with("https://b23.tv/abc123")

    async def test_search_acg_tv_and_b22_top_shortlinks_redirect(self):
        for short_url, expected_loc in (
            ("https://acg.tv/u12345", "/video/BV1acg411c7xx"),
            ("https://b22.top/xyz999", "/video/BV1b22411c7yy"),
        ):
            with (
                self.subTest(short_url=short_url),
                patch(
                    "miku.views.home.resolve_b23_target",
                    new=AsyncMock(return_value={"status": "ok", "local_path": expected_loc}),
                ) as mock_resolve,
            ):
                resp = await self.client.get("/search", query_string={"q": short_url})
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), expected_loc)
                mock_resolve.assert_awaited_once_with(short_url)

    async def test_search_b23_url_redirects_to_bangumi(self):
        with patch(
            "miku.views.home.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/bangumi/play/ep12345"}),
        ):
            resp = await self.client.get("/search?q=https://b23.tv/ep12345")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/bangumi/play/ep12345")

    async def test_search_b23_url_with_share_text_redirects(self):
        with patch(
            "miku.views.home.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/video/BV1yy411c7yy"}),
        ):
            resp = await self.client.get(
                "/search",
                query_string={"q": "【2026最新混剪】 https://b23.tv/xyz789 赶紧来看！"},
            )
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/video/BV1yy411c7yy")

    async def test_search_normal_keyword_falls_through_to_search(self):
        mock_search_result = {
            "result": [],
            "numResults": 0,
            "numPages": 0,
        }
        with patch("miku.api.search.search_by_type", new=AsyncMock(return_value=mock_search_result)):
            resp = await self.client.get("/search?q=normal_keyword")
            self.assertEqual(resp.status_code, 200)

    async def test_search_id_substrings_are_not_hijacked(self):
        mock_search_result = {
            "result": [],
            "numResults": 0,
            "numPages": 0,
        }
        for query in ("AV1 codec", "OpenCV2", "BV1xx411c7mD tutorial", "opus12345 review"):
            with self.subTest(query=query):
                with patch(
                    "miku.api.search.search_by_type", new=AsyncMock(return_value=mock_search_result)
                ) as mock_search:
                    resp = await self.client.get("/search", query_string={"q": query})
                    self.assertEqual(resp.status_code, 200)
                    mock_search.assert_awaited_once()

    async def test_search_exact_id_shortcuts_normalize_prefix_casing(self):
        cases = (
            ("bv1xx411c7mD", "/video/BV1xx411c7mD/"),
            ("  BV1xx411c7mD  ", "/video/BV1xx411c7mD/"),
            ("AV170001", "/video/av170001/"),
            ("  av170001 ", "/video/av170001/"),
            ("CV12345", "/read/cv12345"),
            ("OPUS987654", "/opus/987654"),
        )
        for query, expected_location in cases:
            with self.subTest(query=query):
                resp = await self.client.get("/search", query_string={"q": query})
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), expected_location)

    async def test_search_bilibili_multipart_url_redirects_to_zero_based_index(self):
        resp = await self.client.get(
            "/search",
            query_string={"q": "https://www.bilibili.com/video/BV1xx411c7mD?p=2"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/video/BV1xx411c7mD:1")

    async def test_search_b23_failure_renders_error_instead_of_searching(self):
        with (
            patch(
                "miku.views.home.resolve_b23_target",
                new=AsyncMock(
                    return_value={
                        "status": "error",
                        "error": "Failed to resolve shortlink: HTTP 200",
                        "error_code": "not_found",
                        "upstream_status": 200,
                    }
                ),
            ),
            patch("miku.api.search.search_by_type", new=AsyncMock()) as mock_search,
        ):
            resp = await self.client.get("/search?q=https://b23.tv/pSfYMgs")
            self.assertEqual(resp.status_code, 404)
            mock_search.assert_not_awaited()
            body = await resp.get_data(as_text=True)
            self.assertIn("Not found", body)

    async def test_search_b23_upstream_error_renders_error_page(self):
        with (
            patch(
                "miku.views.home.resolve_b23_target",
                new=AsyncMock(
                    return_value={
                        "status": "error",
                        "error": "Failed to reach b23.tv. Please try again later.",
                        "error_code": "network_error",
                        "upstream_status": None,
                    }
                ),
            ),
            patch("miku.api.search.search_by_type", new=AsyncMock()) as mock_search,
        ):
            resp = await self.client.get("/search?q=https://b23.tv/pSfYMgs")
            self.assertEqual(resp.status_code, 500)
            mock_search.assert_not_awaited()
            body = await resp.get_data(as_text=True)
            self.assertIn("Resolution error", body)


class TestB23Redirect(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = app.test_client()

    async def test_b23_redirect_video(self):
        with patch(
            "miku.app.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/video/BV1xx411c7xx"}),
        ) as mock_resolve:
            resp = await self.client.get("/b23/abc123")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/video/BV1xx411c7xx")
            mock_resolve.assert_awaited_once_with("https://b23.tv/abc123")

    async def test_b23_redirect_bangumi_ep(self):
        with patch(
            "miku.app.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/bangumi/play/ep1234"}),
        ):
            resp = await self.client.get("/b23/ep1234")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/bangumi/play/ep1234")

    async def test_b23_redirect_bangumi_ss(self):
        with patch(
            "miku.app.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/bangumi/play/ss5678"}),
        ):
            resp = await self.client.get("/b23/ss5678")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/bangumi/play/ss5678")

    async def test_b23_redirect_live(self):
        with patch(
            "miku.app.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/live/12345"}),
        ):
            resp = await self.client.get("/b23/live99")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/live/12345")

    async def test_b23_redirect_opus(self):
        with patch(
            "miku.app.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/opus/12345"}),
        ):
            resp = await self.client.get("/b23/opus99")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/opus/12345")

    async def test_b23_redirect_read_cv(self):
        with patch(
            "miku.app.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/read/cv12345"}),
        ):
            resp = await self.client.get("/b23/cv9999")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/read/cv12345")

    async def test_b23_redirect_space(self):
        with patch(
            "miku.app.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": "/space/123456"}),
        ):
            resp = await self.client.get("/b23/sp1234")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/space/123456")

    async def test_b23_redirect_not_found_returns_404(self):
        for upstream_status in (200, 404):
            with patch(
                "miku.app.resolve_b23_target",
                new=AsyncMock(
                    return_value={
                        "status": "error",
                        "error": f"Failed to resolve shortlink: HTTP {upstream_status}",
                        "error_code": "not_found",
                        "upstream_status": upstream_status,
                    }
                ),
            ):
                resp = await self.client.get("/b23/notfnd")
                self.assertEqual(resp.status_code, 404)
                body = await resp.get_data(as_text=True)
                self.assertIn("Not found", body)

    async def test_b23_redirect_empty_local_path_returns_404(self):
        with patch(
            "miku.app.resolve_b23_target",
            new=AsyncMock(return_value={"status": "ok", "local_path": ""}),
        ):
            resp = await self.client.get("/b23/empty1")
            self.assertEqual(resp.status_code, 404)

    async def test_b23_redirect_upstream_rate_limit_and_risk_control(self):
        cases = [
            (429, 429),
            (412, 503),
            (403, 503),
        ]
        for upstream_status, expected_status in cases:
            with patch(
                "miku.app.resolve_b23_target",
                new=AsyncMock(
                    return_value={
                        "status": "error",
                        "error": f"Failed to resolve shortlink: HTTP {upstream_status}",
                        "error_code": "upstream_error",
                        "upstream_status": upstream_status,
                    }
                ),
            ):
                resp = await self.client.get("/b23/abcdefg")
                self.assertEqual(resp.status_code, expected_status)

    async def test_b23_redirect_upstream_5xx_or_network_error_returns_500(self):
        cases = [
            {
                "status": "error",
                "error": "Failed to resolve shortlink: HTTP 502",
                "error_code": "upstream_error",
                "upstream_status": 502,
            },
            {
                "status": "error",
                "error": "Failed to reach b23.tv. Please try again later.",
                "error_code": "network_error",
                "upstream_status": None,
            },
            {
                "status": "error",
                "error": "Redirect response missing Location header",
                "error_code": "invalid_redirect",
                "upstream_status": 302,
            },
        ]
        for payload in cases:
            with patch("miku.app.resolve_b23_target", new=AsyncMock(return_value=payload)):
                resp = await self.client.get("/b23/abcdefg")
                self.assertEqual(resp.status_code, 500)

    async def test_b23_redirect_invalid_format(self):
        resp = await self.client.get("/b23/bad!chars")
        self.assertEqual(resp.status_code, 404)

    async def test_b23_redirect_host_query_param_allowlist(self):
        for host, expected_url in (
            ("acg.tv", "https://acg.tv/abc123"),
            ("b22.top", "https://b22.top/abc123"),
            ("b23.tv", "https://b23.tv/abc123"),
        ):
            with (
                self.subTest(host=host),
                patch(
                    "miku.app.resolve_b23_target",
                    new=AsyncMock(return_value={"status": "ok", "local_path": "/video/BV1xx411c7xx"}),
                ) as mock_resolve,
            ):
                resp = await self.client.get(f"/b23/abc123?host={host}")
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), "/video/BV1xx411c7xx")
                mock_resolve.assert_awaited_once_with(expected_url)

        with patch("miku.app.resolve_b23_target", new=AsyncMock()) as mock_resolve:
            resp_bad = await self.client.get("/b23/abc123?host=evil.com")
            self.assertEqual(resp_bad.status_code, 404)
            mock_resolve.assert_not_awaited()

    async def test_search_redirects_article_and_opus_urls_to_read_path(self):
        cases = [
            ("https://www.bilibili.com/read/cv7376731/", "/read/cv7376731"),
            ("CV7376731", "/read/cv7376731"),
            ("https://www.bilibili.com/read/mobile/7376731", "/read/cv7376731"),
            ("opus733063343227535376", "/opus/733063343227535376"),
            ("https://www.bilibili.com/opus/448554062135640432", "/opus/448554062135640432"),
        ]
        for query, expected_location in cases:
            resp = await self.client.get("/search", query_string={"q": query})
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), expected_location)

    async def test_search_article_uses_cached_opus_id_when_available(self):
        sinfo = {
            "page": 1,
            "numPages": 1,
            "numResults": 1,
            "result": [
                {
                    "id": 7376731,
                    "title": "Sample",
                    "image_urls": ["https://i0.hdslb.com/bfs/article/a.png"],
                    "mid": 519487206,
                    "author": "Tester",
                    "pub_time": 1600000000,
                    "view": 100,
                }
            ],
        }
        with (
            patch("miku.views.home.search.search_by_type", AsyncMock(return_value=sinfo)),
            patch("miku.views.home.cache_minutes", return_value=10),
            patch("miku.views.home.cache_get", AsyncMock(return_value=None)),
            patch("miku.views.home.cache_set", AsyncMock()),
            patch("miku.views.home.cache_mget", AsyncMock(return_value=[{"opus_id": "428546721494533554"}])),
        ):
            resp = await self.client.get("/search", query_string={"q": "Sample", "t": "article"})

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("/opus/428546721494533554", body)
        self.assertNotIn("/read/opus", body)
        self.assertNotIn("/read/cv7376731", body)

    async def test_search_redirects_all_supported_bilibili_urls(self):
        cases = [
            ("https://www.bilibili.com/video/BV1xx411c7xx?p=2&vd_source=track", "/video/BV1xx411c7xx:1"),
            ("https://www.bilibili.com/video/BV1xx411c7xx?p=1&spm_id_from=333", "/video/BV1xx411c7xx"),
            ("https://www.bilibili.com/video/av170001?p=3", "/video/av170001:2"),
            ("https://www.bilibili.com/bangumi/play/ep123456?from_spmid=666", "/bangumi/play/ep123456"),
            ("https://www.bilibili.com/bangumi/play/ss789012", "/bangumi/play/ss789012"),
            ("https://www.bilibili.com/read/cv7376731/?from=search", "/read/cv7376731"),
            ("https://www.bilibili.com/read/mobile/7376731", "/read/cv7376731"),
            ("https://www.bilibili.com/opus/448554062135640432", "/opus/448554062135640432"),
            ("https://live.bilibili.com/21452505?broadcast_type=0", "/live/21452505"),
            ("https://space.bilibili.com/946974/video", "/space/946974"),
            ("https://www.bilibili.com/audio/au123456", "/audio/au123456"),
            ("https://www.bilibili.com/audio/am654321", "/audio_list/am654321"),
            ("Check this out https://www.bilibili.com/bangumi/play/ep99999!", "/bangumi/play/ep99999"),
        ]
        for query, expected_location in cases:
            with self.subTest(query=query):
                resp = await self.client.get("/search", query_string={"q": query})
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), expected_location)

    async def test_search_bare_id_fallbacks_still_redirect(self):
        cases = [
            ("BV1xx411c7xx", "/video/BV1xx411c7xx/"),
            ("av170001", "/video/av170001/"),
            ("cv7376731", "/read/cv7376731"),
            ("opus733063343227535376", "/opus/733063343227535376"),
        ]
        for query, expected_location in cases:
            with self.subTest(query=query):
                resp = await self.client.get("/search", query_string={"q": query})
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), expected_location)

    async def test_search_unknown_and_non_bilibili_urls_fall_through_to_keyword_search(self):
        mock_search_result = {"page": 1, "numPages": 0, "numResults": 0, "result": []}
        queries = [
            "https://www.bilibili.com/blackboard/activity-xyz.html",
            "https://evil-bilibili.com/video/BV1xx411c7xx",
            "https://example.com/cv12345",
        ]
        for query in queries:
            with (
                self.subTest(query=query),
                patch(
                    "miku.views.home.search.search_by_type", new=AsyncMock(return_value=mock_search_result)
                ) as mock_s,
                patch("miku.views.home.cache_minutes", return_value=0),
            ):
                resp = await self.client.get("/search", query_string={"q": query})
                self.assertEqual(resp.status_code, 200)
                mock_s.assert_awaited_once()

    async def test_live_search_sort_options_and_cross_tab_filtering(self):
        live_payload = {
            "page": 1,
            "numPages": 1,
            "numResults": 1,
            "result": {
                "live_room": [
                    {
                        "roomid": 12345,
                        "title": "Vocaloid Live",
                        "uname": "MikuStreamer",
                        "uid": 39,
                        "online": 1420,
                        "user_cover": "https://i0.hdslb.com/bfs/live/a.jpg",
                    }
                ]
            },
        }
        cases = [
            ({"q": "vocaloid", "t": "live"}, search_api.OrderLiveRoom.ONLINE),
            ({"q": "vocaloid", "t": "live", "sort": "online"}, search_api.OrderLiveRoom.ONLINE),
            ({"q": "vocaloid", "t": "live", "sort": "live_time"}, search_api.OrderLiveRoom.NEWLIVE),
            ({"q": "vocaloid", "t": "live", "sort": "dm"}, search_api.OrderLiveRoom.ONLINE),
        ]
        for query_string, expected_order in cases:
            with (
                self.subTest(query_string=query_string),
                patch("miku.views.home.search.search_by_type", new=AsyncMock(return_value=live_payload)) as mock_search,
                patch("miku.views.home.cache_minutes", return_value=0),
            ):
                resp = await self.client.get(
                    "/search",
                    query_string=query_string,
                    headers={"Accept-Language": "en"},
                )
                self.assertEqual(resp.status_code, 200)
                mock_search.assert_awaited_once()
                _, kwargs = mock_search.await_args
                self.assertEqual(kwargs["search_type"], search_api.SearchObjectType.LIVE)
                self.assertEqual(kwargs["order_type"], expected_order)
                body = await resp.get_data(as_text=True)
                self.assertIn("Online", body)
                self.assertIn("Newest live", body)
                self.assertNotIn("Most danmaku", body)

    async def test_video_and_article_search_ignore_cross_tab_sort_params(self):
        empty_payload = {"page": 1, "numPages": 0, "numResults": 0, "result": []}
        cases = [
            ({"q": "vocaloid", "t": "video", "sort": "live_time"}, search_api.SearchObjectType.VIDEO, None),
            ({"q": "vocaloid", "t": "video", "sort": "fans"}, search_api.SearchObjectType.VIDEO, None),
            ({"q": "vocaloid", "t": "article", "sort": "dm"}, search_api.SearchObjectType.ARTICLE, None),
            ({"q": "vocaloid", "t": "user", "sort": "online"}, search_api.SearchObjectType.USER, None),
        ]
        for query_string, expected_type, expected_order in cases:
            with (
                self.subTest(query_string=query_string),
                patch(
                    "miku.views.home.search.search_by_type", new=AsyncMock(return_value=empty_payload)
                ) as mock_search,
                patch("miku.views.home.cache_minutes", return_value=0),
            ):
                resp = await self.client.get("/search", query_string=query_string)
                self.assertEqual(resp.status_code, 200)
                _, kwargs = mock_search.await_args
                self.assertEqual(kwargs["search_type"], expected_type)
                self.assertEqual(kwargs["order_type"], expected_order)
