# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from miku.app import app
from miku.core.config import MAX_PRIVACY_FILE_BYTES, load_config
from miku.state import appconf


class TestPrivacyView(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = app.test_client()

    async def test_unconfigured_privacy_returns_404_and_hides_footer_link(self):
        with patch.dict(
            appconf,
            {
                "site": {"site_name": "MikuInvidious"},
                "privacy": {"custom_file": ""},
            },
            clear=False,
        ):
            resp = await self.client.get("/privacy")
            self.assertEqual(resp.status_code, 404)

            licenses_resp = await self.client.get("/licenses")
            self.assertEqual(licenses_resp.status_code, 200)
            licenses_html = await licenses_resp.get_data(as_text=True)
            self.assertNotIn('href="/privacy"', licenses_html)

    async def test_custom_file_renders_escaped_paragraphs_and_shows_footer_link(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            policy_path.write_text("Custom policy line 1.\n\n<script>bad()</script> line 2.", encoding="utf-8")
            with patch.dict(
                appconf,
                {
                    "site": {"site_name": "CustomInstance"},
                    "privacy": {"custom_file": str(policy_path)},
                },
                clear=False,
            ):
                resp = await self.client.get("/privacy?lang=en")
                self.assertEqual(resp.status_code, 200)
                text = await resp.get_data(as_text=True)
                self.assertIn("Privacy policy", text)
                self.assertIn("Custom policy line 1.", text)
                self.assertIn("&lt;script&gt;bad()&lt;/script&gt; line 2.", text)
                self.assertNotIn("<script>bad()</script>", text)
                self.assertIn('href="/privacy"', text)

    async def test_load_privacy_paragraphs_async_offloads_to_thread_and_short_circuits_empty(self):
        from unittest.mock import AsyncMock

        import miku.core.config as cfg

        to_thread_mock = AsyncMock(return_value=["Loaded via thread"])
        with patch.object(cfg.asyncio, "to_thread", to_thread_mock):
            empty_res = await cfg.load_privacy_paragraphs_async({"privacy": {"custom_file": ""}})
            self.assertEqual(empty_res, [])
            to_thread_mock.assert_not_awaited()

            conf = {"privacy": {"custom_file": "/tmp/custom-privacy.txt"}}
            loaded = await cfg.load_privacy_paragraphs_async(conf)
            self.assertEqual(loaded, ["Loaded via thread"])
            to_thread_mock.assert_awaited_once_with(cfg.load_privacy_paragraphs, conf)

    async def test_missing_custom_file_returns_404(self):
        with patch.dict(
            appconf,
            {
                "site": {"site_name": "FallbackInstance"},
                "privacy": {"custom_file": "/nonexistent/path/privacy.txt"},
            },
            clear=False,
        ):
            resp = await self.client.get("/privacy")
            self.assertEqual(resp.status_code, 404)

    async def test_blank_custom_file_returns_404_and_hides_footer_link(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            policy_path.write_text("   \n\t\r\n  ", encoding="utf-8")
            with patch.dict(
                appconf,
                {
                    "site": {"site_name": "BlankInstance"},
                    "privacy": {"custom_file": str(policy_path)},
                },
                clear=False,
            ):
                resp = await self.client.get("/privacy")
                self.assertEqual(resp.status_code, 404)

                licenses_resp = await self.client.get("/licenses")
                self.assertEqual(licenses_resp.status_code, 200)
                licenses_html = await licenses_resp.get_data(as_text=True)
                self.assertNotIn('href="/privacy"', licenses_html)

    async def test_unreadable_custom_file_returns_404_and_hides_footer_link(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            policy_path.write_text("Readable text.", encoding="utf-8")
            with (
                patch.dict(
                    appconf,
                    {
                        "site": {"site_name": "UnreadableInstance"},
                        "privacy": {"custom_file": str(policy_path)},
                    },
                    clear=False,
                ),
                patch.object(Path, "open", side_effect=PermissionError("denied")),
            ):
                resp = await self.client.get("/privacy")
                self.assertEqual(resp.status_code, 404)

                licenses_resp = await self.client.get("/licenses")
                self.assertEqual(licenses_resp.status_code, 200)
                licenses_html = await licenses_resp.get_data(as_text=True)
                self.assertNotIn('href="/privacy"', licenses_html)

    async def test_oversized_custom_file_rejected_with_warning_and_hides_footer_link(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            policy_path.write_bytes(b"a" * (MAX_PRIVACY_FILE_BYTES + 1))
            with patch.dict(
                appconf,
                {
                    "site": {"site_name": "OversizedInstance"},
                    "privacy": {"custom_file": str(policy_path)},
                },
                clear=False,
            ):
                with self.assertLogs("miku.core.config", level="WARNING") as logs:
                    resp = await self.client.get("/privacy")
                self.assertEqual(resp.status_code, 404)
                self.assertTrue(any("exceeds" in msg for msg in logs.output))

                licenses_resp = await self.client.get("/licenses")
                self.assertEqual(licenses_resp.status_code, 200)
                licenses_html = await licenses_resp.get_data(as_text=True)
                self.assertNotIn('href="/privacy"', licenses_html)

    async def test_exact_limit_custom_file_renders_completely(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            tail = "END-MARKER"
            content = ("a" * (MAX_PRIVACY_FILE_BYTES - len(tail))) + tail
            policy_path.write_text(content, encoding="utf-8")
            with patch.dict(
                appconf,
                {
                    "site": {"site_name": "LimitInstance"},
                    "privacy": {"custom_file": str(policy_path)},
                },
                clear=False,
            ):
                resp = await self.client.get("/privacy?lang=en")
                self.assertEqual(resp.status_code, 200)
                text = await resp.get_data(as_text=True)
                self.assertIn(tail, text)
                self.assertIn('href="/privacy"', text)

    def test_load_config_privacy_env_var(self):
        with patch.dict(os.environ, {"PRIVACY_CUSTOM_FILE": "/tmp/custom_privacy.txt"}, clear=False):
            conf = load_config(config_path="/nonexistent/config.toml")
            self.assertEqual(conf["privacy"]["custom_file"], "/tmp/custom_privacy.txt")

    def test_load_config_handles_non_dict_privacy_section_with_env_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.toml"
            cfg_path.write_text('privacy = "invalid"\n', encoding="utf-8")
            with patch.dict(os.environ, {"PRIVACY_CUSTOM_FILE": "/tmp/override.txt"}, clear=False):
                conf = load_config(config_path=cfg_path)
            self.assertEqual(
                conf["privacy"],
                {
                    "custom_file": "/tmp/override.txt",
                    "anonymous_cookie_ttl_seconds": 3600,
                    "anonymous_session_ttl_seconds": 900,
                },
            )

    def test_load_privacy_paragraphs_caches_until_file_changes_or_removed(self):
        from miku.core.config import load_privacy_paragraphs

        with tempfile.TemporaryDirectory() as tmpdir:
            policy_path = Path(tmpdir) / "privacy.txt"
            policy_path.write_text("First version.", encoding="utf-8")
            conf = {"privacy": {"custom_file": str(policy_path)}}

            real_open = Path.open
            open_count = 0

            def counting_open(self_path, mode="r", *args, **kwargs):
                nonlocal open_count
                if "r" in mode:
                    open_count += 1
                return real_open(self_path, mode, *args, **kwargs)

            with patch.object(Path, "open", counting_open):
                self.assertEqual(load_privacy_paragraphs(conf), ["First version."])
                self.assertEqual(load_privacy_paragraphs(conf), ["First version."])
                self.assertEqual(open_count, 1)

                policy_path.write_text("Second version.\n\nMore text.", encoding="utf-8")
                self.assertEqual(load_privacy_paragraphs(conf), ["Second version.", "More text."])
                self.assertEqual(open_count, 2)

                policy_path.unlink()
                self.assertEqual(load_privacy_paragraphs(conf), [])


if __name__ == "__main__":
    unittest.main()
