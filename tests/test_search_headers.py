# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import AsyncMock, patch

from miku.api.search import _headers_for
from miku.app import app


class SearchHeaders(unittest.TestCase):
    def test_keyword_search_uses_search_page_headers(self):
        for param in ("keyword", "term"):
            with self.subTest(param=param):
                headers = _headers_for("https://api.bilibili.com/x/web-interface/wbi/search/type", {param: "a b&c"})
                self.assertEqual(headers["origin"], "https://search.bilibili.com")
                self.assertEqual(headers["referer"], "https://search.bilibili.com/all?keyword=a%20b%26c")

    def test_other_requests_use_main_page_headers(self):
        for url, params in (
            ("https://api.bilibili.com/x/web-interface/nav", {}),
            ("https://example.com/", {"keyword": "test"}),
        ):
            with self.subTest(url=url):
                headers = _headers_for(url, params)
                self.assertEqual(headers["origin"], "https://www.bilibili.com")
                self.assertEqual(headers["referer"], "https://www.bilibili.com/")


class SearchTabEncodingTests(unittest.IsolatedAsyncioTestCase):
    async def test_modern_search_tabs_urlencode_special_characters(self):
        client = app.test_client()
        mock_search_result = {
            "result": [],
            "page": 1,
            "numResults": 0,
            "numPages": 0,
        }
        cases = (
            ("C#", "C%23"),
            ("C++", "C%2B%2B"),
            ("A&B", "A%26B"),
        )
        for query, encoded in cases:
            for search_type in ("video", "live", "article", "user"):
                with self.subTest(query=query, search_type=search_type):
                    mock_result = (
                        {"result": {"live_room": []}, "page": 1, "numResults": 0, "numPages": 0}
                        if search_type == "live"
                        else mock_search_result
                    )
                    with patch("miku.api.search.search_by_type", new=AsyncMock(return_value=mock_result)):
                        resp = await client.get("/search", query_string={"q": query, "t": search_type})
                    self.assertEqual(resp.status_code, 200)
                    body = await resp.get_data(as_text=True)
                    self.assertIn(f'href="/search?q={encoded}&t=video"', body)
                    self.assertIn(f'href="/search?q={encoded}&t=live"', body)
                    self.assertIn(f'href="/search?q={encoded}&t=article"', body)
                    self.assertIn(f'href="/search?q={encoded}&t=user"', body)
                    self.assertNotIn(f'href="/search?q={query}&', body)


class SearchAndHomeNullPayloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_home_view_handles_null_item_payload(self):
        import miku.views.home as views_home

        client = app.test_client()
        cache_set_mock = AsyncMock()
        with (
            patch.object(views_home.homepage, "get_videos", AsyncMock(return_value={"item": None})),
            patch.object(views_home, "cache_minutes", return_value=5),
            patch.object(views_home, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_home, "cache_set", cache_set_mock),
        ):
            resp = await client.get("/")

        self.assertEqual(resp.status_code, 200)
        cache_set_mock.assert_not_awaited()

    async def test_search_view_handles_null_results_and_skips_caching(self):
        import miku.views.home as views_home

        client = app.test_client()
        cases = (
            ("video", {"result": None, "page": 1, "numPages": 0, "numResults": 0}),
            ("article", {"result": None, "page": 1, "numPages": 0, "numResults": 0}),
            ("user", {"result": None, "page": 1, "numPages": 0, "numResults": 0}),
            ("live", {"result": None, "page": 1, "numPages": 0, "numResults": 0}),
            ("live", {"result": {"live_room": None}, "page": 1, "numPages": 0, "numResults": 0}),
            ("video", {"result": [], "page": True, "numPages": 0, "numResults": 0}),
        )
        for search_type, payload in cases:
            with self.subTest(search_type=search_type, payload=payload):
                cache_set_mock = AsyncMock()
                with (
                    patch.object(views_home.search, "search_by_type", AsyncMock(return_value=payload)),
                    patch.object(views_home, "cache_minutes", return_value=5),
                    patch.object(views_home, "cache_get", AsyncMock(return_value=None)),
                    patch.object(views_home, "cache_get_stale", AsyncMock(return_value=(None, False))),
                    patch.object(views_home, "cache_set", cache_set_mock),
                ):
                    resp = await client.get("/search", query_string={"q": "miku", "t": search_type})

                self.assertEqual(resp.status_code, 200)
                cache_set_mock.assert_not_awaited()

    async def test_search_rejects_invalid_numpages_across_tabs_and_uses_stale_fallback(self):
        import miku.views.home as views_home

        client = app.test_client()
        for search_type in ("video", "live", "article", "user"):
            base_result = {"live_room": []} if search_type == "live" else []
            for bad_payload in (
                {"result": base_result, "page": 1, "numResults": 0},
                {"result": base_result, "page": 1, "numPages": None, "numResults": 0},
                {"result": base_result, "page": 1, "numPages": True, "numResults": 0},
                {"result": base_result, "page": 1, "numPages": "3", "numResults": 0},
            ):
                with self.subTest(search_type=search_type, bad_payload=bad_payload):
                    cache_set_mock = AsyncMock()
                    with (
                        patch.object(views_home.search, "search_by_type", AsyncMock(return_value=bad_payload)),
                        patch.object(views_home, "cache_minutes", return_value=5),
                        patch.object(views_home, "cache_get", AsyncMock(return_value=None)),
                        patch.object(views_home, "cache_get_stale", AsyncMock(return_value=(None, False))),
                        patch.object(views_home, "cache_set", cache_set_mock),
                    ):
                        resp = await client.get("/search", query_string={"q": "miku", "t": search_type})

                    self.assertEqual(resp.status_code, 200)
                    cache_set_mock.assert_not_awaited()

        stale_video = {
            "result": [
                {
                    "bvid": "BV1xx411c7mD",
                    "title": "Stale Search Result",
                    "pic": "",
                    "duration": "1:00",
                    "author": "Miku",
                    "mid": 1,
                    "play": 100,
                }
            ],
            "page": 1,
            "numPages": 2,
            "numResults": 1,
        }
        cache_set_mock = AsyncMock()
        with (
            patch.object(
                views_home.search,
                "search_by_type",
                AsyncMock(return_value={"result": [], "page": 1, "numPages": None, "numResults": 0}),
            ),
            patch.object(views_home, "cache_minutes", return_value=5),
            patch.object(views_home, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_home, "cache_get_stale", AsyncMock(return_value=({"payload": stale_video}, True))),
            patch.object(views_home, "cache_set", cache_set_mock),
        ):
            resp = await client.get("/search", query_string={"q": "miku", "t": "video"})

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("Stale Search Result", body)
        cache_set_mock.assert_not_awaited()

    async def test_search_rejects_empty_and_whitespace_queries_locally_and_strips_valid_queries(self):
        import miku.views.home as views_home

        client = app.test_client()
        for raw_q in (None, "", "   ", "\t\n ", "\u3000  \u3000"):
            with self.subTest(raw_q=raw_q):
                search_mock = AsyncMock(side_effect=AssertionError("upstream search must not be called"))
                with patch.object(views_home.search, "search_by_type", search_mock):
                    qs = {} if raw_q is None else {"q": raw_q}
                    resp = await client.get("/search", query_string=qs)
                self.assertEqual(resp.status_code, 400)
                search_mock.assert_not_awaited()

        captured_keywords: list[str] = []

        async def fake_search(keyword, **_kwargs):
            captured_keywords.append(keyword)
            return {"result": [], "page": 1, "numPages": 0, "numResults": 0}

        with (
            patch.object(views_home.search, "search_by_type", AsyncMock(side_effect=fake_search)),
            patch.object(views_home, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/search", query_string={"q": "  hatsune miku  ", "t": "video"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured_keywords, ["hatsune miku"])
