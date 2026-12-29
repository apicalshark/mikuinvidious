# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for the centralized safe error catalog and view error boundaries."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import miku.app as miku_app
import miku.state as shared
import miku.views.space as views_space
import miku.views.video as views_video
from miku.ui.errors import ERROR_CATALOG, json_error_response, render_error_page

ROOT = Path(__file__).resolve().parent.parent


class TestUiErrorsCatalog(unittest.IsolatedAsyncioTestCase):
    async def test_render_error_page_hides_raw_detail_in_safe_mode_and_logs(self):
        render_mock = AsyncMock(return_value="safe-html")
        with (
            patch.dict(shared.appconf["site"], {"site_show_unsafe_error_response": False}),
            patch("builtins.print") as print_mock,
        ):
            html, status = await render_error_page(
                "video_load_failed",
                http_status=500,
                detail=RuntimeError("https://api.bilibili.com/secret?token=abc"),
                log_context="Video",
                render_fn=render_mock,
            )

        self.assertEqual(html, "safe-html")
        self.assertEqual(status, 500)
        kwargs = render_mock.await_args.kwargs
        self.assertEqual(kwargs["status"], ERROR_CATALOG["video_load_failed"].status)
        self.assertEqual(kwargs["desc"], ERROR_CATALOG["video_load_failed"].desc)
        self.assertEqual(kwargs["suggest"], ERROR_CATALOG["video_load_failed"].suggest)
        self.assertNotIn("api.bilibili.com", kwargs["status"])
        self.assertNotIn("api.bilibili.com", kwargs["desc"])
        print_mock.assert_called_once()
        self.assertIn("api.bilibili.com/secret?token=abc", print_mock.call_args.args[0])

    async def test_render_error_page_exposes_detail_when_unsafe_mode_enabled(self):
        render_mock = AsyncMock(return_value="unsafe-html")
        with (
            patch.dict(shared.appconf["site"], {"site_show_unsafe_error_response": True}),
            patch("builtins.print"),
        ):
            html, status = await render_error_page(
                "video_load_failed",
                http_status=500,
                detail="RAW_DIAGNOSTIC_ERROR",
                render_fn=render_mock,
            )

        self.assertEqual(html, "unsafe-html")
        self.assertEqual(status, 500)
        kwargs = render_mock.await_args.kwargs
        self.assertEqual(kwargs["status"], "RAW_DIAGNOSTIC_ERROR")
        self.assertEqual(kwargs["desc"], "RAW_DIAGNOSTIC_ERROR")

    async def test_json_error_response_hides_raw_detail_and_localizes(self):
        with (
            patch.dict(shared.appconf["site"], {"site_show_unsafe_error_response": False}),
            patch("builtins.print") as print_mock,
        ):
            async with miku_app.app.test_request_context("/space/123/json?lang=zh-CN"):
                resp = json_error_response(
                    "space_feed_unavailable",
                    http_status=502,
                    detail=RuntimeError("https://internal.upstream/secret"),
                    log_context="Space:123",
                )

        self.assertEqual(resp.status_code, 502)
        payload = json.loads(await resp.get_data(as_text=True))
        self.assertNotIn("internal.upstream", payload["error"])
        self.assertNotIn("secret", payload["error"])
        self.assertEqual(payload["error"], "暂时无法加载该 UP 主的投稿列表，请稍后再试。")
        print_mock.assert_called_once()
        self.assertIn("internal.upstream/secret", print_mock.call_args.args[0])

    async def test_json_error_response_exposes_detail_in_unsafe_mode(self):
        with (
            patch.dict(shared.appconf["site"], {"site_show_unsafe_error_response": True}),
            patch("builtins.print"),
        ):
            async with miku_app.app.test_request_context("/space/123/json"):
                resp = json_error_response(
                    "space_feed_unavailable",
                    http_status=502,
                    detail=RuntimeError("RAW_JSON_DIAGNOSTIC"),
                    log_context="Space:123",
                )

        self.assertEqual(resp.status_code, 502)
        payload = json.loads(await resp.get_data(as_text=True))
        self.assertEqual(payload["error"], "RAW_JSON_DIAGNOSTIC")


class TestViewErrorBoundaries(unittest.IsolatedAsyncioTestCase):
    async def test_video_view_hides_minus_404_and_raw_err_msg(self):
        render_mock = AsyncMock(return_value="rendered-error")
        with (
            patch.object(views_video, "render_template_with_theme", render_mock),
            patch.dict(shared.appconf["site"], {"site_show_unsafe_error_response": False}),
            patch("builtins.print"),
        ):
            with patch.object(
                views_video._video_sf,
                "do",
                AsyncMock(return_value={"error": "Bilibili error -404: 啥都木有"}),
            ):
                async with miku_app.app.test_request_context("/video/BV17x411w7KC"):
                    _, status_404 = await views_video.video_view("BV17x411w7KC")
            self.assertEqual(status_404, 404)
            kwargs_404 = render_mock.await_args.kwargs
            self.assertEqual(kwargs_404["status"], "Video unavailable")
            self.assertNotIn("-404", kwargs_404["desc"])
            self.assertNotIn("啥都木有", kwargs_404["desc"])

            render_mock.reset_mock()
            with patch.object(
                views_video._video_sf,
                "do",
                AsyncMock(return_value={"error": "https://api.bilibili.com/x/web-interface/view failed"}),
            ):
                async with miku_app.app.test_request_context("/video/BV17x411w7KC"):
                    _, status_500 = await views_video.video_view("BV17x411w7KC")
            self.assertEqual(status_500, 500)
            kwargs_500 = render_mock.await_args.kwargs
            self.assertEqual(kwargs_500["status"], "Video load failed")
            self.assertNotIn("api.bilibili.com", kwargs_500["desc"])

    async def test_space_json_feed_never_leaks_raw_exception(self):
        with (
            patch.object(
                views_space,
                "_fetch_space_feed_data",
                AsyncMock(side_effect=RuntimeError("https://api.bilibili.com/internal-trace")),
            ),
            patch.dict(shared.appconf["site"], {"site_show_unsafe_error_response": False}),
            patch("builtins.print"),
        ):
            async with miku_app.app.test_request_context("/space/12345/json"):
                resp = await views_space.space_json_feed("12345")

        self.assertEqual(resp.status_code, 502)
        payload = json.loads(await resp.get_data(as_text=True))
        self.assertNotIn("api.bilibili.com", payload["error"])
        self.assertNotIn("internal-trace", payload["error"])

    async def test_read_view_uses_plain_error_copy_for_invalid_opus_and_parse_errors(self):
        render_mock = AsyncMock(return_value="article-error")
        with (
            patch.object(views_space, "render_template_with_theme", render_mock),
            patch.dict(shared.appconf["site"], {"site_show_unsafe_error_response": False}),
        ):
            async with miku_app.app.test_request_context("/opus/not-a-number"):
                _, status_invalid = await views_space.read_view("not-a-number")
            self.assertEqual(status_invalid, 404)
            kwargs_invalid = render_mock.await_args.kwargs
            self.assertNotIn("opus", kwargs_invalid["desc"].lower())
            self.assertEqual(kwargs_invalid["desc"], "This article link is not valid.")

            render_mock.reset_mock()
            with (
                patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
                patch.object(
                    views_space._article_sf,
                    "do",
                    AsyncMock(return_value={"error_status": 404}),
                ),
            ):
                async with miku_app.app.test_request_context("/read/cv12345"):
                    _, status_parse = await views_space.read_view("cv12345")
            self.assertEqual(status_parse, 404)
            kwargs_parse = render_mock.await_args.kwargs
            self.assertNotIn("parse error", kwargs_parse["desc"].lower())
            self.assertEqual(kwargs_parse["desc"], "This article is unavailable or could not be displayed.")


class TestPlainLanguageTemplates(unittest.TestCase):
    def test_no_jargon_in_preferences_cards_or_history_js(self):
        pref_html = (ROOT / "templates/themes/modern/pref.html").read_text(encoding="utf-8")
        for forbidden in ("OpenCC", "mpegts.js", "hls.js", "IndexedDB"):
            self.assertNotIn(forbidden, pref_html)

        bangumi_html = (ROOT / "templates/themes/modern/bangumi_view.html").read_text(encoding="utf-8")
        self.assertNotIn("BVID:", bangumi_html)

        creator_html = (ROOT / "templates/themes/modern/components/creator_profile.html").read_text(encoding="utf-8")
        self.assertNotIn("MID:", creator_html)
        self.assertIn("Creator ID: %(id)s", creator_html)

        search_user_html = (ROOT / "templates/themes/modern/search_user.html").read_text(encoding="utf-8")
        self.assertNotIn("MID:", search_user_html)
        self.assertIn("Creator ID: %(id)s", search_user_html)

        history_js = (ROOT / "static/themes/modern/js/history_page.js").read_text(encoding="utf-8")
        self.assertNotIn("IndexedDB", history_js)

        licenses_html = (ROOT / "templates/themes/modern/licenses.html").read_text(encoding="utf-8")
        self.assertIn("hls.js", licenses_html)
        self.assertIn("mpegts.js", licenses_html)


if __name__ == "__main__":
    unittest.main()
