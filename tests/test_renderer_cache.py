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


if __name__ == "__main__":
    unittest.main()
