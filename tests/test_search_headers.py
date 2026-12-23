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
