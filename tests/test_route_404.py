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
            for path in ("/nonexistent-history", "/abcdefg", "/settings", "/foo", "/admin.php", "/no/such/route"):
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

    async def test_404_falls_back_to_modern_theme_when_detected_theme_fails(self):
        import miku.state as shared
        import miku.ui.renderer as renderer

        real_detect = renderer.detect_theme
        real_render = getattr(shared, "render_template", renderer.render_template)
        attempted_templates = []

        def fake_detect(default_theme="modern", root_path=None, theme_override=None):
            if theme_override is not None:
                return real_detect(default_theme=default_theme, root_path=root_path, theme_override=theme_override)
            return "broken_theme"

        async def tracking_render(template_name, **kwargs):
            attempted_templates.append(template_name)
            return await real_render(template_name, **kwargs)

        with (
            patch.object(renderer, "detect_theme", side_effect=fake_detect),
            patch.object(shared, "render_template", side_effect=tracking_render),
        ):
            resp = await self.client.get("/no/such/page")
            self.assertEqual(resp.status_code, 404)
            self.assertIn("text/html", resp.content_type)
            body = await resp.get_data(as_text=True)
            self.assertIn("Not found", body)

        self.assertEqual(attempted_templates, ["themes/broken_theme/error.html", "themes/modern/error.html"])
