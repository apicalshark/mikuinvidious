# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from miku.app import app
from miku.core.csrf import is_same_origin_request
from miku.state import appconf
from quart.sessions import SecureCookieSessionInterface


def _session_was_accessed_tracker():
    """Wrap SecureCookieSessionInterface.save_session to record whether session was accessed/modified."""
    orig_save = app.session_interface.save_session
    records: list[tuple[bool, bool]] = []

    async def tracked_save(app_inst, session, response):
        records.append((bool(getattr(session, "accessed", False)), bool(getattr(session, "modified", False))))
        return await orig_save(app_inst, session, response)

    return tracked_save, records


class TestStatelessCsrf(unittest.IsolatedAsyncioTestCase):
    async def test_session_interface_is_secure_cookie(self):
        """Verify that the default session interface is SecureCookieSessionInterface."""
        self.assertIsInstance(app.session_interface, SecureCookieSessionInterface)
        self.assertEqual(app.config.get("SESSION_COOKIE_SAMESITE"), "Lax")
        self.assertTrue(app.config.get("SESSION_COOKIE_HTTPONLY"))

    async def test_is_same_origin_request_fetch_metadata_and_origin_fallback(self):
        # 1. Sec-Fetch-Site: same-origin succeeds
        async with app.test_request_context("/set_lang", method="POST", headers={"Sec-Fetch-Site": "same-origin"}):
            self.assertTrue(is_same_origin_request())

        # 2. Cross-site / same-site / none Sec-Fetch-Site fails even if Origin matches
        for bad_sfs in ("cross-site", "same-site", "none", "invalid"):
            with self.subTest(sec_fetch_site=bad_sfs):
                async with app.test_request_context(
                    "/set_lang",
                    method="POST",
                    headers={"Sec-Fetch-Site": bad_sfs, "Origin": "http://localhost"},
                ):
                    self.assertFalse(is_same_origin_request())

        # 3. Absent Sec-Fetch-Site: matching Origin succeeds
        async with app.test_request_context(
            "/set_lang",
            method="POST",
            scheme="https",
            headers={"Host": "miku.example", "Origin": "https://miku.example"},
        ):
            self.assertTrue(is_same_origin_request())

        # 4. Absent Sec-Fetch-Site: mismatched scheme/host/port or null Origin fails
        for bad_origin in (
            "http://miku.example",
            "https://evil.example",
            "https://miku.example:8443",
            "null",
            "not-a-url",
        ):
            with self.subTest(origin=bad_origin):
                async with app.test_request_context(
                    "/set_lang",
                    method="POST",
                    scheme="https",
                    headers={"Host": "miku.example", "Origin": bad_origin},
                ):
                    self.assertFalse(is_same_origin_request())

        # 5. Absent Sec-Fetch-Site & Origin: matching Referer succeeds, mismatched fails
        async with app.test_request_context(
            "/set_lang",
            method="POST",
            scheme="https",
            headers={"Host": "miku.example", "Referer": "https://miku.example/preferences"},
        ):
            self.assertTrue(is_same_origin_request())

        async with app.test_request_context(
            "/set_lang",
            method="POST",
            scheme="https",
            headers={"Host": "miku.example", "Referer": "https://evil.example/preferences"},
        ):
            self.assertFalse(is_same_origin_request())

        # 6. All three headers absent: fail closed
        async with app.test_request_context("/set_lang", method="POST"):
            self.assertFalse(is_same_origin_request())

    async def test_readonly_and_form_pages_emit_no_session_cookie(self):
        tracked_save, session_records = _session_was_accessed_tracker()
        with patch.object(app.session_interface, "save_session", side_effect=tracked_save):
            for path, expected_status in (
                ("/licenses", 200),
                ("/history", 200),
                ("/preferences", 200),
                ("/convert", 200),
                ("/nonexistent-page-404", 404),
            ):
                with self.subTest(path=path):
                    session_records.clear()
                    client = app.test_client()
                    resp = await client.get(path)
                    self.assertEqual(resp.status_code, expected_status)
                    self.assertEqual(resp.headers.getlist("Set-Cookie"), [])
                    self.assertEqual(session_records, [(False, False)], f"Session was unexpectedly used on {path}")
                    html = await resp.get_data(as_text=True)
                    self.assertNotIn('name="csrf-token"', html)
                    self.assertNotIn('name="csrf_token"', html)

    async def test_ajax_fragment_routes_emit_no_session_cookie(self):
        empty_comments = SimpleNamespace(data={"page": {"count": 0}, "replies": []}, comments_closed=False)
        fake_torrent = SimpleNamespace(
            title="[Sub] Test Show - 01 [1080p][CHS]",
            magnet_url="magnet:?xt=urn:btih:1234",
            seeders=10,
            leechers=2,
            size="500 MiB",
        )
        fake_video = SimpleNamespace(get_info=AsyncMock(return_value={"pic": "", "title": "Test"}))
        tracked_save, session_records = _session_was_accessed_tracker()

        with (
            patch.object(app.session_interface, "save_session", side_effect=tracked_save),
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
                    session_records.clear()
                    client = app.test_client()
                    resp = await client.get(path)
                    self.assertEqual(resp.status_code, 200)
                    self.assertEqual(resp.headers.getlist("Set-Cookie"), [])
                    self.assertEqual(session_records, [(False, False)], f"Session was unexpectedly used on {path}")

    async def test_video_page_emits_no_session_cookie_or_csrf_markup(self):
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

        tracked_save, session_records = _session_was_accessed_tracker()
        with (
            patch.object(app.session_interface, "save_session", side_effect=tracked_save),
            patch("miku.views.video._video_sf.do", new=AsyncMock(return_value=fake_outcome)),
        ):
            for allow_dl in (True, False):
                with self.subTest(site_allow_download=allow_dl):
                    with patch.dict(appconf["site"], {"site_allow_download": allow_dl}):
                        session_records.clear()
                        client = app.test_client()
                        resp = await client.get("/video/BV1xx411c7mD")
                        self.assertEqual(resp.status_code, 200)
                        self.assertEqual(resp.headers.getlist("Set-Cookie"), [])
                        self.assertEqual(session_records, [(False, False)])
                        html = await resp.get_data(as_text=True)
                        self.assertNotIn('name="csrf-token"', html)
                        self.assertNotIn('name="csrf_token"', html)

    async def test_live_page_emits_no_session_cookie_or_csrf_markup(self):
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

        tracked_save, session_records = _session_was_accessed_tracker()
        with (
            patch.object(app.session_interface, "save_session", side_effect=tracked_save),
            patch.dict(appconf["site"], {"site_allow_download": False}),
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=cached_live)),
        ):
            client = app.test_client()
            resp = await client.get("/live/12345")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.getlist("Set-Cookie"), [])
            self.assertEqual(session_records, [(False, False)])
            html = await resp.get_data(as_text=True)
            self.assertNotIn('name="csrf-token"', html)

    async def test_all_csrf_protected_post_routes_reject_missing_and_cross_site_headers(self):
        client = app.test_client()
        routes = (
            ("/set_lang", {"form": {"lang": "en"}}),
            ("/download", {"form": {"id": "BV1xx411c7mD", "cvid": "0", "qual": "80"}}),
            ("/convert", {"form": {"url": "https://b23.tv/abc123"}}),
            ("/api/convert", {"json": {"url": "https://b23.tv/abc123"}}),
            ("/download/cancel/testjob", {}),
            ("/proxy/live/disconnect", {"form": {}}),
        )
        for path, kwargs in routes:
            with self.subTest(path=path, case="missing_headers"):
                resp = await client.post(path, **kwargs)
                self.assertEqual(resp.status_code, 403)
            with self.subTest(path=path, case="cross_site"):
                resp = await client.post(
                    path,
                    headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
                    **kwargs,
                )
                self.assertEqual(resp.status_code, 403)

    async def test_same_origin_post_routes_succeed_without_session_cookie(self):
        client = app.test_client()
        resp_lang = await client.post(
            "/set_lang",
            headers={"Sec-Fetch-Site": "same-origin"},
            form={"lang": "en"},
        )
        self.assertEqual(resp_lang.status_code, 302)
        self.assertFalse(any("session=" in c for c in resp_lang.headers.getlist("Set-Cookie")))

        with patch("miku.media.proxy.appredis.get", new=AsyncMock(return_value=None)):
            resp_disconnect = await client.post(
                "/proxy/live/disconnect?room_id=12345&cid=test-cid",
                headers={"Sec-Fetch-Site": "same-origin"},
                form={},
            )
        self.assertEqual(resp_disconnect.status_code, 404)
        self.assertEqual(resp_disconnect.headers.getlist("Set-Cookie"), [])
