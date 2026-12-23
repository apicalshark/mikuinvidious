# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import re
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from miku.app import app
from miku.core.csrf import get_csrf_token, validate_csrf_token
from miku.state import appconf
from quart.sessions import SecureCookieSessionInterface


def _vary_contains_cookie(resp) -> bool:
    vary_headers = resp.headers.getlist("Vary")
    tokens = [token.strip().lower() for header in vary_headers for token in header.split(",")]
    return "cookie" in tokens


class TestCsrfSession(unittest.IsolatedAsyncioTestCase):
    async def test_session_interface_is_secure_cookie(self):
        """Verify that the default session interface is SecureCookieSessionInterface."""
        self.assertIsInstance(app.session_interface, SecureCookieSessionInterface)
        self.assertEqual(app.config.get("SESSION_COOKIE_SAMESITE"), "Lax")
        self.assertTrue(app.config.get("SESSION_COOKIE_HTTPONLY"))

    async def test_csrf_token_lifecycle_with_secure_cookie(self):
        """Verify CSRF token generation and validation across secure cookie session."""
        async with app.test_request_context("/"):
            token = await get_csrf_token()
            self.assertTrue(bool(token))
            self.assertEqual(len(token), 64)
            self.assertTrue(await validate_csrf_token(token))
            self.assertFalse(await validate_csrf_token("invalid_token"))
            self.assertFalse(await validate_csrf_token(""))

    async def test_readonly_pages_and_404_emit_no_session_cookie_or_vary(self):
        for path, expected_status in (
            ("/licenses", 200),
            ("/history", 200),
            ("/preferences", 200),
            ("/nonexistent-page-404", 404),
        ):
            with self.subTest(path=path):
                client = app.test_client()
                resp = await client.get(path)
                self.assertEqual(resp.status_code, expected_status)
                self.assertEqual(resp.headers.getlist("Set-Cookie"), [])
                self.assertFalse(_vary_contains_cookie(resp), f"Unexpected Vary: Cookie on {path}")
                html = await resp.get_data(as_text=True)
                self.assertNotIn('name="csrf-token"', html)

    async def test_readonly_page_with_existing_session_cookie_omits_vary_cookie(self):
        client = app.test_client()
        convert_resp = await client.get("/convert")
        self.assertEqual(convert_resp.status_code, 200)
        self.assertTrue(any("session=" in c for c in convert_resp.headers.getlist("Set-Cookie")))

        licenses_resp = await client.get("/licenses")
        self.assertEqual(licenses_resp.status_code, 200)
        self.assertEqual(licenses_resp.headers.getlist("Set-Cookie"), [])
        self.assertFalse(_vary_contains_cookie(licenses_resp))

    async def test_ajax_fragment_routes_emit_no_session_cookie_or_vary(self):
        empty_comments = SimpleNamespace(data={"page": {"count": 0}, "replies": []}, comments_closed=False)
        fake_torrent = SimpleNamespace(
            title="[Sub] Test Show - 01 [1080p][CHS]",
            magnet_url="magnet:?xt=urn:btih:1234",
            seeders=10,
            leechers=2,
            size="500 MiB",
        )
        fake_video = SimpleNamespace(get_info=AsyncMock(return_value={"pic": "", "title": "Test"}))

        with (
            patch("miku.views.video.video.make_video", return_value=fake_video),
            patch("miku.views.video.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.video.cache_set", new=AsyncMock(return_value=None)),
            patch("miku.dash.fetch._load_dash_data", new=AsyncMock(return_value=None)),
            patch("miku.views.video.get_comments_cached", new=AsyncMock(return_value=empty_comments)),
            patch(
                "miku.views.video.get_sub_comments_cached",
                new=AsyncMock(return_value={"page": {"count": 0, "num": 1, "size": 10}, "replies": []}),
            ),
            patch("miku.views.video._get_cached_cid", new=AsyncMock(return_value=None)),
            patch.dict(appconf["site"], {"nyaa_bangumi": True}),
            patch("miku.state.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.state.cache_set", new=AsyncMock(return_value=None)),
            patch(
                "miku.views.bangumi.bangumi.Bangumi.get_meta",
                new=AsyncMock(return_value={"media": {"title": "Test Show"}}),
            ),
            patch("miku.views.bangumi.search_nyaa", new=AsyncMock(return_value=[fake_torrent])),
        ):
            for path in (
                "/api/component/player/BV1xx411c7mD/0",
                "/api/component/timeline/BV1xx411c7mD/0",
                "/api/component/meta/BV1xx411c7mD/0",
                "/api/component/comments/BV1xx411c7mD/0/more",
                "/api/component/comments/BV1xx411c7mD/12345",
                "/bangumi/api/nyaa/12345",
            ):
                with self.subTest(path=path):
                    client = app.test_client()
                    resp = await client.get(path)
                    self.assertEqual(resp.status_code, 200)
                    self.assertEqual(resp.headers.getlist("Set-Cookie"), [])
                    self.assertFalse(_vary_contains_cookie(resp), f"Unexpected Vary: Cookie on {path}")

    async def test_convert_page_emits_csrf_meta_and_hidden_input(self):
        client = app.test_client()
        resp = await client.get("/convert")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(any("session=" in c for c in resp.headers.getlist("Set-Cookie")))
        self.assertTrue(_vary_contains_cookie(resp))

        html = await resp.get_data(as_text=True)
        meta_match = re.search(r'<meta\s+name="csrf-token"\s+content="([0-9a-f]{64})"', html)
        input_match = re.search(r'<input\s+type="hidden"\s+name="csrf_token"\s+value="([0-9a-f]{64})"', html)
        self.assertIsNotNone(meta_match)
        self.assertIsNotNone(input_match)
        assert meta_match is not None and input_match is not None
        self.assertEqual(meta_match.group(1), input_match.group(1))

    async def test_video_page_csrf_scoped_by_downloads_allowed(self):
        fake_outcome = {
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Sample Video",
                "pic": "",
                "desc": "",
                "pubdate": 1700000000,
                "owner": {"mid": 1, "name": "Author", "face": ""},
                "stat": {"view": 100, "like": 10, "coin": 2, "favorite": 3, "share": 1, "danmaku": 5, "reply": 0},
                "pages": [{"page": 1, "part": "P1", "cid": 101, "duration": 60}],
            },
            "vtags": [],
            "vrelated": [],
            "vset": [{"page": 1, "part": "P1", "cid": 101, "duration": 60}],
            "owner_info": {},
            "cache_hit": True,
            "stale": False,
        }

        with patch("miku.views.video._video_sf.do", new=AsyncMock(return_value=fake_outcome)):
            with patch.dict(appconf["site"], {"site_allow_download": True}):
                client = app.test_client()
                resp = await client.get("/video/BV1xx411c7mD")
                self.assertEqual(resp.status_code, 200)
                self.assertTrue(any("session=" in c for c in resp.headers.getlist("Set-Cookie")))
                self.assertTrue(_vary_contains_cookie(resp))
                html = await resp.get_data(as_text=True)
                self.assertRegex(html, r'<meta\s+name="csrf-token"\s+content="[0-9a-f]{64}"')
                self.assertRegex(html, r'<input\s+type="hidden"\s+name="csrf_token"\s+value="[0-9a-f]{64}"')

            with patch.dict(appconf["site"], {"site_allow_download": False}):
                client = app.test_client()
                resp = await client.get("/video/BV1xx411c7mD")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.getlist("Set-Cookie"), [])
                self.assertFalse(_vary_contains_cookie(resp))
                html = await resp.get_data(as_text=True)
                self.assertNotIn('name="csrf-token"', html)
                self.assertNotIn('name="csrf_token"', html)

    async def test_live_page_emits_csrf_token_even_when_downloads_disabled(self):
        cached_live = {
            "vinfo": {
                "bvid": "12345",
                "title": "Live Room",
                "pic": "",
                "desc": "",
                "pubdate": 0,
                "owner": {"mid": 1, "name": "Streamer", "face": ""},
                "stat": {"view": 42, "like": 0, "coin": 0, "favorite": 0, "share": 0},
            },
            "supported_src": [{"quality": 10000, "new_description": "Original"}],
            "live_format": "flv",
        }

        with (
            patch.dict(appconf["site"], {"site_allow_download": False}),
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=cached_live)),
        ):
            client = app.test_client()
            resp = await client.get("/live/12345")
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(any("session=" in c for c in resp.headers.getlist("Set-Cookie")))
            self.assertTrue(_vary_contains_cookie(resp))
            html = await resp.get_data(as_text=True)
            self.assertRegex(html, r'<meta\s+name="csrf-token"\s+content="[0-9a-f]{64}"')

    async def test_all_csrf_protected_post_routes_reject_missing_token(self):
        client = app.test_client()
        for path, kwargs in (
            ("/set_lang", {"form": {"lang": "en"}}),
            ("/download", {"form": {"id": "BV1xx411c7mD", "cvid": "0", "qual": "80"}}),
            ("/convert", {"form": {"url": "https://b23.tv/abc123"}}),
            ("/api/convert", {"json": {"url": "https://b23.tv/abc123"}}),
            ("/download/cancel/testjob", {}),
            ("/proxy/live/disconnect", {"form": {}}),
        ):
            with self.subTest(path=path):
                resp = await client.post(path, **kwargs)
                self.assertEqual(resp.status_code, 403)

    async def test_validate_csrf_token_rejects_non_ascii_and_non_string_tokens(self):
        async with app.test_request_context("/"):
            await get_csrf_token()
            for bad_token in ("你好", "tok\u00e9n", "\ud800", None, 12345, b"bytes-token"):
                with self.subTest(bad_token=bad_token):
                    self.assertFalse(await validate_csrf_token(bad_token))

    async def test_non_ascii_csrf_token_returns_403_not_500(self):
        client = app.test_client()
        init_resp = await client.get("/convert")
        self.assertEqual(init_resp.status_code, 200)

        resp_lang = await client.post("/set_lang", form={"lang": "en", "csrf_token": "你好"})
        self.assertEqual(resp_lang.status_code, 403)

        resp_disconnect = await client.post("/proxy/live/disconnect", form={"csrf_token": "你好"})
        self.assertEqual(resp_disconnect.status_code, 403)
