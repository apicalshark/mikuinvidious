# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import AsyncMock, patch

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
