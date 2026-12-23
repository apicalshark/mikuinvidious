# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import miku.core.config as config_mod
import miku.state as shared
import miku.ui.renderer as renderer_mod
from miku.app import app
from miku.core.config import PRIVACY_STATUS_TTL_SECONDS, clear_privacy_cache, load_privacy_paragraphs
from miku.state import appconf, detect_theme, render_template_with_theme
from miku.ui.renderer import clear_theme_cache


class TestRendererAndPrivacyCaching(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        clear_theme_cache()
        clear_privacy_cache()

    async def asyncTearDown(self):
        clear_theme_cache()
        clear_privacy_cache()

    async def test_detect_theme_caches_installed_themes_without_per_call_isdir(self):
        async with app.test_request_context("/?theme=modern"):
            self.assertEqual(detect_theme(), "modern")

        with (
            patch("os.path.isdir", side_effect=AssertionError("os.path.isdir should not be called")),
            patch("os.scandir", side_effect=AssertionError("os.scandir should not be called after initial scan")),
            patch.object(shared, "render_template", new=AsyncMock(return_value="ok")),
        ):
            for query in ("/?theme=modern", "/?theme=nonexistent", "/?theme=../etc", "/"):
                async with app.test_request_context(query):
                    self.assertEqual(detect_theme(), "modern")
                    await render_template_with_theme("components/player_part.html")

    async def test_detect_theme_supports_explicit_root_path_and_cache_clear(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root_path = Path(tmpdir) / "python"
            root_path.mkdir()
            custom_theme_dir = Path(tmpdir) / "templates" / "themes" / "custom_theme"
            custom_theme_dir.mkdir(parents=True)

            async with app.test_request_context("/"):
                self.assertEqual(detect_theme(root_path=str(root_path), theme_override="custom_theme"), "custom_theme")
                self.assertEqual(detect_theme(root_path=str(root_path), theme_override="missing"), "modern")
                self.assertEqual(detect_theme(root_path=str(root_path), theme_override="../custom_theme"), "modern")

                with (
                    patch("os.path.isdir", side_effect=AssertionError("os.path.isdir should not be called")),
                    patch("os.scandir", side_effect=AssertionError("os.scandir should not be called when cached")),
                ):
                    self.assertEqual(
                        detect_theme(root_path=str(root_path), theme_override="custom_theme"),
                        "custom_theme",
                    )

                second_theme_dir = Path(tmpdir) / "templates" / "themes" / "second_theme"
                second_theme_dir.mkdir()
                self.assertEqual(detect_theme(root_path=str(root_path), theme_override="second_theme"), "modern")

                clear_theme_cache()
                self.assertEqual(detect_theme(root_path=str(root_path), theme_override="second_theme"), "second_theme")

    async def test_render_template_with_theme_caches_privacy_state_within_ttl(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            policy_path.write_text("Privacy policy content.", encoding="utf-8")
            captured = []

            async def fake_render(template_name, **kwargs):
                captured.append((template_name, kwargs.get("privacy_enabled")))
                return "ok"

            with (
                patch.dict(appconf, {"privacy": {"custom_file": str(policy_path)}}, clear=False),
                patch.object(shared, "render_template", side_effect=fake_render),
            ):
                async with app.test_request_context("/licenses?lang=en"):
                    await render_template_with_theme("licenses.html")

                with (
                    patch.object(Path, "is_file", side_effect=AssertionError("Path.is_file called within TTL")),
                    patch.object(Path, "resolve", side_effect=AssertionError("Path.resolve called within TTL")),
                    patch.object(Path, "stat", side_effect=AssertionError("Path.stat called within TTL")),
                ):
                    for _ in range(5):
                        async with app.test_request_context("/licenses?lang=en"):
                            await render_template_with_theme("licenses.html")

            self.assertEqual(len(captured), 6)
            self.assertTrue(all(enabled is True for _, enabled in captured))

    async def test_component_fragments_skip_privacy_checks_even_when_cache_cold(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            policy_path.write_text("Privacy policy content.", encoding="utf-8")
            fragments = (
                "components/player_part.html",
                "components/meta_part.html",
                "components/comment_items.html",
                "components/sub_comments.html",
                "components/nyaa_sidebar.html",
            )

            with (
                patch.dict(appconf, {"privacy": {"custom_file": str(policy_path)}}, clear=False),
                patch.object(shared, "render_template", new=AsyncMock(return_value="<div>fragment</div>")),
            ):
                async with app.test_request_context("/video/BV1xx411c7mD"):
                    detect_theme()

                with (
                    patch.object(Path, "is_file", side_effect=AssertionError("Path.is_file called for fragment")),
                    patch.object(Path, "resolve", side_effect=AssertionError("Path.resolve called for fragment")),
                    patch.object(Path, "stat", side_effect=AssertionError("Path.stat called for fragment")),
                ):
                    for fragment in fragments:
                        async with app.test_request_context("/video/BV1xx411c7mD"):
                            await render_template_with_theme(fragment)

    async def test_privacy_ttl_expiry_offloads_revalidation_to_worker_thread(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            policy_path.write_text("Initial privacy text.", encoding="utf-8")
            main_thread_id = threading.get_ident()
            worker_thread_ids = []
            current_time = [100.0]
            captured = []

            real_load = config_mod.load_privacy_paragraphs
            real_to_thread = asyncio.to_thread

            def tracking_load(conf):
                worker_thread_ids.append(threading.get_ident())
                return real_load(conf)

            async def tracking_to_thread(func, /, *args, **kwargs):
                return await real_to_thread(func, *args, **kwargs)

            async def fake_render(template_name, **kwargs):
                captured.append(kwargs.get("privacy_enabled"))
                return "ok"

            with (
                patch.dict(appconf, {"privacy": {"custom_file": str(policy_path)}}, clear=False),
                patch.object(config_mod, "monotonic", side_effect=lambda: current_time[0]),
                patch.object(config_mod, "load_privacy_paragraphs", side_effect=tracking_load),
                patch.object(config_mod.asyncio, "to_thread", side_effect=tracking_to_thread) as mock_to_thread,
                patch.object(shared, "render_template", side_effect=fake_render),
            ):
                async with app.test_request_context("/licenses"):
                    await render_template_with_theme("licenses.html")
                self.assertEqual(captured[-1], True)
                self.assertEqual(mock_to_thread.await_count, 1)
                self.assertNotEqual(worker_thread_ids[-1], main_thread_id)

                policy_path.unlink()
                current_time[0] += PRIVACY_STATUS_TTL_SECONDS / 2
                async with app.test_request_context("/licenses"):
                    await render_template_with_theme("licenses.html")
                self.assertEqual(captured[-1], True)
                self.assertEqual(mock_to_thread.await_count, 1)

                current_time[0] += PRIVACY_STATUS_TTL_SECONDS + 1.0
                async with app.test_request_context("/licenses"):
                    await render_template_with_theme("licenses.html")
                self.assertEqual(captured[-1], False)
                self.assertEqual(mock_to_thread.await_count, 2)
                self.assertNotEqual(worker_thread_ids[-1], main_thread_id)

                policy_path.write_text("Restored privacy text.", encoding="utf-8")
                current_time[0] += PRIVACY_STATUS_TTL_SECONDS + 1.0
                async with app.test_request_context("/licenses"):
                    await render_template_with_theme("licenses.html")
                self.assertEqual(captured[-1], True)
                self.assertEqual(mock_to_thread.await_count, 3)

    async def test_privacy_cache_isolated_across_config_mutations_and_sync_loader(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            valid_path = Path(tmpdir) / "valid.txt"
            valid_path.write_text("Valid policy.", encoding="utf-8")
            blank_path = Path(tmpdir) / "blank.txt"
            blank_path.write_text("   \n\t ", encoding="utf-8")
            captured = []

            async def fake_render(template_name, **kwargs):
                captured.append(kwargs.get("privacy_enabled"))
                return "ok"

            with patch.object(shared, "render_template", side_effect=fake_render):
                with patch.dict(appconf, {"privacy": {"custom_file": str(valid_path)}}, clear=False):
                    async with app.test_request_context("/licenses"):
                        await render_template_with_theme("licenses.html")
                with patch.dict(appconf, {"privacy": {"custom_file": str(blank_path)}}, clear=False):
                    async with app.test_request_context("/licenses"):
                        await render_template_with_theme("licenses.html")
                with patch.dict(appconf, {"privacy": {"custom_file": ""}}, clear=False):
                    async with app.test_request_context("/licenses"):
                        await render_template_with_theme("licenses.html")
                with patch.dict(appconf, {"privacy": {"custom_file": str(valid_path)}}, clear=False):
                    async with app.test_request_context("/licenses"):
                        await render_template_with_theme("licenses.html")

            self.assertEqual(captured, [True, False, False, True])

            conf = {"privacy": {"custom_file": str(valid_path)}}
            self.assertEqual(load_privacy_paragraphs(conf), ["Valid policy."])
            valid_path.write_text("Updated immediately.", encoding="utf-8")
            self.assertEqual(load_privacy_paragraphs(conf), ["Updated immediately."])

    def test_renderer_module_exposes_clear_theme_cache(self):
        self.assertTrue(callable(renderer_mod.clear_theme_cache))
        self.assertIsNotNone(os.path.isdir)


class TestLazyRequestAccessorsAndPreboundI18n(unittest.IsolatedAsyncioTestCase):
    async def test_non_html_routes_skip_nonce_generation_and_accept_language_parsing(self):
        import miku.core.rate_limit as rate_limit_mod
        from miku.ui import i18n

        headers = {"Accept-Language": "ja,zh-CN;q=0.9,en;q=0.8"}
        with (
            patch.dict(rate_limit_mod.appconf["rate_limit"], {"enabled": False}),
            patch("miku.app.secrets.token_urlsafe", side_effect=AssertionError("token_urlsafe called")),
            patch.object(i18n, "parse_accept_language", side_effect=AssertionError("parse_accept_language called")),
        ):
            client = app.test_client()
            for path in (
                "/static/favicon.ico",
                "/robots.txt",
                "/proxy/pic/not-a-valid-host/a.jpg",
                "/proxy/dash/invalid-id/0/0",
            ):
                with self.subTest(path=path):
                    resp = await client.get(path, headers=headers)
                    self.assertNotIn("nonce-", resp.headers.get("Content-Security-Policy", ""))

    async def test_preferences_and_video_resolve_locale_once_with_matching_csp_nonce(self):
        import re
        from unittest.mock import MagicMock

        import miku.core.rate_limit as rate_limit_mod
        import miku.views.video as views_video
        from miku.ui import i18n

        real_detect = i18n.detect_locale
        real_norm = i18n.normalize_supported
        detect_calls = 0
        norm_calls = 0

        def counting_detect(*args, **kwargs):
            nonlocal detect_calls
            detect_calls += 1
            return real_detect(*args, **kwargs)

        def counting_norm(*args, **kwargs):
            nonlocal norm_calls
            norm_calls += 1
            return real_norm(*args, **kwargs)

        with (
            patch.dict(rate_limit_mod.appconf["rate_limit"], {"enabled": False}),
            patch.object(i18n, "detect_locale", side_effect=counting_detect),
            patch.object(i18n, "normalize_supported", side_effect=counting_norm),
        ):
            client = app.test_client()
            resp = await client.get("/preferences", headers={"Accept-Language": "ja,en;q=0.8"})
            self.assertEqual(resp.status_code, 200)
            body = await resp.get_data(as_text=True)

            self.assertEqual(detect_calls, 1)
            self.assertLessEqual(norm_calls, 3)

            csp = resp.headers.get("Content-Security-Policy", "")
            m = re.search(r"'nonce-([A-Za-z0-9_-]+)'", csp)
            self.assertIsNotNone(m)
            nonce = m.group(1)
            self.assertIn(f'<meta name="csp-nonce" content="{nonce}"', body)
            self.assertIn(f'<script nonce="{nonce}">', body)

        fake_vinfo = {
            "bvid": "BV1xx411c7mD",
            "aid": 170001,
            "title": "Test Video",
            "pic": "https://i0.hdslb.com/bfs/archive/a.jpg",
            "desc": "desc",
            "owner": {"name": "Up", "mid": 1, "face": "https://i0.hdslb.com/bfs/face/a.jpg"},
            "stat": {"view": 1, "like": 1, "coin": 1, "favorite": 1, "share": 1, "danmaku": 1, "reply": 0},
            "pubdate": 1700000000,
            "duration": 60,
        }
        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(return_value=dict(fake_vinfo))
        fake_video.get_tags = AsyncMock(return_value=[])
        fake_video.get_related = AsyncMock(return_value=[])
        fake_video.get_pages = AsyncMock(return_value=[{"page": 1, "part": "P1", "cid": 100, "duration": 60}])

        detect_calls = 0
        norm_calls = 0
        with (
            patch.dict(rate_limit_mod.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
            patch.object(i18n, "detect_locale", side_effect=counting_detect),
            patch.object(i18n, "normalize_supported", side_effect=counting_norm),
        ):
            client = app.test_client()
            resp = await client.get("/video/BV1xx411c7mD", headers={"Accept-Language": "ja,en;q=0.8"})
            self.assertEqual(resp.status_code, 200)
            body = await resp.get_data(as_text=True)

            self.assertEqual(detect_calls, 1)
            self.assertLessEqual(norm_calls, 3)

            csp = resp.headers.get("Content-Security-Policy", "")
            m = re.search(r"'nonce-([A-Za-z0-9_-]+)'", csp)
            self.assertIsNotNone(m)
            nonce = m.group(1)
            self.assertIn(f'<script nonce="{nonce}">', body)

    async def test_component_fragment_reuses_x_csp_nonce_without_generating_nonce(self):
        import miku.core.rate_limit as rate_limit_mod
        import miku.views.video as views_video

        passed_nonce = "AbCdEfGhIjKlMnOpQrStUv"
        fake_comments = {"page": {"count": 0}, "replies": [], "next_offset": "", "is_end": True}

        with (
            patch.dict(rate_limit_mod.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video.comment, "get_comments", AsyncMock(return_value=fake_comments)),
            patch("miku.app.secrets.token_urlsafe", side_effect=AssertionError("token_urlsafe called")),
        ):
            client = app.test_client()
            resp = await client.get(
                "/api/component/comments/BV1xx411c7mD/0/more",
                headers={"X-CSP-Nonce": passed_nonce},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("Content-Security-Policy", resp.headers)

    async def test_query_lang_cookie_persistence_and_unsupported_values(self):
        import miku.core.rate_limit as rate_limit_mod

        with patch.dict(rate_limit_mod.appconf["rate_limit"], {"enabled": False}):
            client = app.test_client()

            resp = await client.get("/preferences?lang=ja")
            self.assertEqual(resp.status_code, 200)
            set_cookies = resp.headers.getlist("Set-Cookie")
            self.assertTrue(any(c.startswith("lang=ja;") for c in set_cookies), set_cookies)
            body = await resp.get_data(as_text=True)
            self.assertIn('locale:"ja"', body)

            resp_same = await client.get("/preferences?lang=ja", headers={"Cookie": "lang=ja"})
            self.assertEqual(resp_same.status_code, 200)
            self.assertFalse(any(c.startswith("lang=") for c in resp_same.headers.getlist("Set-Cookie")))

            resp_invalid = await client.get("/preferences?lang=xx-INVALID")
            self.assertEqual(resp_invalid.status_code, 200)
            self.assertFalse(any(c.startswith("lang=") for c in resp_invalid.headers.getlist("Set-Cookie")))

    async def test_comment_items_render_normalizes_locale_o1_regardless_of_comment_count(self):
        from miku.ui import i18n

        def make_comments(count: int) -> dict:
            return {
                "page": {"count": count},
                "replies": [
                    {
                        "rpid": i,
                        "member": {
                            "mid": i,
                            "uname": f"User{i}",
                            "avatar": "https://i0.hdslb.com/a.jpg",
                            "level_info": {"current_level": 5},
                        },
                        "content": {"message": f"Comment {i}"},
                        "ctime": 1700000000 + i,
                        "like": i,
                        "rcount": (i % 5) + 1,
                    }
                    for i in range(1, count + 1)
                ],
                "next_offset": "",
                "is_end": True,
            }

        real_norm = i18n.normalize_supported
        norm_calls = 0

        def counting_norm(*args, **kwargs):
            nonlocal norm_calls
            norm_calls += 1
            return real_norm(*args, **kwargs)

        with patch.object(i18n, "normalize_supported", side_effect=counting_norm):
            async with app.test_request_context("/api/component/comments/BV1xx411c7mD/0/more?lang=uk"):
                await render_template_with_theme(
                    "components/comment_items.html",
                    vid="BV1xx411c7mD",
                    vcomments=make_comments(5),
                    comment_type=1,
                    is_live=False,
                )
            calls_for_5 = norm_calls

            norm_calls = 0
            async with app.test_request_context("/api/component/comments/BV1xx411c7mD/0/more?lang=uk"):
                html = await render_template_with_theme(
                    "components/comment_items.html",
                    vid="BV1xx411c7mD",
                    vcomments=make_comments(50),
                    comment_type=1,
                    is_live=False,
                )
            calls_for_50 = norm_calls

        self.assertIn("відповідь", html)
        self.assertIn("відповіді", html)
        self.assertLessEqual(calls_for_5, 2)
        self.assertEqual(calls_for_50, 1)

    async def test_detect_locale_cached_on_g_within_request(self):
        from miku.ui import i18n
        from quart import g

        real_detect = i18n.detect_locale
        calls = 0

        def counting_detect(*args, **kwargs):
            nonlocal calls
            calls += 1
            return real_detect(*args, **kwargs)

        with patch.object(i18n, "detect_locale", side_effect=counting_detect):
            async with app.test_request_context("/", headers={"Accept-Language": "de,en;q=0.8"}):
                first = renderer_mod.detect_locale()
                second = renderer_mod.detect_locale()
                self.assertEqual(first, "de")
                self.assertEqual(second, "de")
                self.assertEqual(g.locale, "de")
                self.assertEqual(calls, 1)

    async def test_component_endpoints_validate_passed_csp_nonce(self):
        import miku.views.video as views_video
        from quart import g

        valid_nonce = "AbCdEf0123456789_-ab"
        malformed_nonce = "bad<script>nonce"

        async with app.test_request_context(
            "/api/component/related/BV1xx411c7mD/0",
            headers={"X-CSP-Nonce": valid_nonce},
        ):
            views_video._apply_passed_csp_nonce()
            self.assertEqual(g.csp_nonce, valid_nonce)

        async with app.test_request_context(
            "/api/component/related/BV1xx411c7mD/0",
            headers={"X-CSP-Nonce": malformed_nonce},
        ):
            views_video._apply_passed_csp_nonce()
            self.assertFalse(hasattr(g, "csp_nonce"))

        async with app.test_request_context(
            "/api/component/related/BV1xx411c7mD/0",
            headers={"X-CSP-Nonce": "a" * 65},
        ):
            views_video._apply_passed_csp_nonce()
            self.assertFalse(hasattr(g, "csp_nonce"))


if __name__ == "__main__":
    unittest.main()
