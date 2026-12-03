# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import AsyncMock, patch

from miku.app import app


class TestRoute404(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = app.test_client()

    async def test_nonexistent_root_routes_return_themed_404_without_shortlink_lookup(self):
        with patch("miku.app.resolve_b23_target", new_callable=AsyncMock) as mock_resolve:
            for path in ("/history", "/abcdefg", "/settings", "/foo", "/admin.php", "/no/such/route"):
                resp = await self.client.get(path)
                self.assertEqual(resp.status_code, 404, f"Expected 404 for {path}")
                self.assertIn("text/html", resp.content_type)
                body = await resp.get_data(as_text=True)
                self.assertIn("Not found", body)
            mock_resolve.assert_not_awaited()

    async def test_api_404_returns_json(self):
        resp = await self.client.get("/api/nonexistent")
        self.assertEqual(resp.status_code, 404)
        self.assertIn("application/json", resp.content_type)
        data = await resp.get_json()
        self.assertEqual(data, {"error": "Not found"})

    async def test_json_accept_header_404_returns_json(self):
        resp = await self.client.get("/nonexistent", headers={"Accept": "application/json"})
        self.assertEqual(resp.status_code, 404)
        self.assertIn("application/json", resp.content_type)
        data = await resp.get_json()
        self.assertEqual(data, {"error": "Not found"})

    async def test_proxy_dash_and_static_404_return_plain_text(self):
        for path in ("/proxy", "/dash/nonexistent", "/static/nonexistent.txt"):
            resp = await self.client.get(path)
            self.assertEqual(resp.status_code, 404, f"Expected 404 for {path}")
            self.assertIn("text/plain", resp.content_type)
            body = await resp.get_data(as_text=True)
            self.assertEqual(body, "404 Not Found")
