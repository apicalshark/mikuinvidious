# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import AsyncMock, patch

from miku.app import app


class TestRoute404(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = app.test_client()

    async def test_nonexistent_root_routes_return_404_without_shortlink_lookup(self):
        with patch("miku.app.resolve_b23_target", new_callable=AsyncMock) as mock_resolve:
            for path in ("/history", "/abcdefg", "/settings", "/foo", "/admin.php", "/no/such/route"):
                resp = await self.client.get(path)
                self.assertEqual(resp.status_code, 404, f"Expected 404 for {path}")
            mock_resolve.assert_not_awaited()

    async def test_b23_nonexistent_shortlink_returns_404(self):
        for err in ("Failed to resolve shortlink: HTTP 200", "Failed to resolve shortlink: HTTP 404"):
            with patch(
                "miku.app.resolve_b23_target",
                new_callable=AsyncMock,
                return_value={"status": "error", "error": err},
            ):
                resp = await self.client.get("/b23/abcdefg")
                self.assertEqual(resp.status_code, 404)

    async def test_b23_upstream_5xx_or_network_failure_returns_500(self):
        for err in ("Failed to reach b23.tv. Please try again later.", "Failed to resolve shortlink: HTTP 502"):
            with patch(
                "miku.app.resolve_b23_target",
                new_callable=AsyncMock,
                return_value={"status": "error", "error": err},
            ):
                resp = await self.client.get("/b23/abcdefg")
                self.assertEqual(resp.status_code, 500)

    async def test_b23_valid_shortlink_redirects(self):
        with patch(
            "miku.app.resolve_b23_target",
            new_callable=AsyncMock,
            return_value={"status": "ok", "local_path": "/video/BV1xx411c7mD"},
        ):
            resp = await self.client.get("/b23/a1B2c3D")
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp.headers.get("Location"), "/video/BV1xx411c7mD")
