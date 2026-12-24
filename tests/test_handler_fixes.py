# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import miku.media.proxy as proxy
from miku.api.live import LiveDanmaku
from miku.app import app
from miku.core.url_signing import sign_pic_target
from miku.dash.download_job import create_download_job
from miku.state import Network, appconf, detect_theme


class TestThemeSecurity(unittest.IsolatedAsyncioTestCase):
    async def test_theme_directory_traversal_prevention(self):
        """Verify that directory traversal strings in theme parameters fall back to 'modern'."""
        async with app.test_request_context("/?theme=.."):
            self.assertEqual(detect_theme(), "modern")

        async with app.test_request_context("/?theme=../themes/modern"):
            self.assertEqual(detect_theme(), "modern")

        async with app.test_request_context("/?theme=.%2e"):
            self.assertEqual(detect_theme(), "modern")

        async with app.test_request_context("/?theme=modern"):
            self.assertEqual(detect_theme(), "modern")

    async def test_general_exception_view_fallback(self):
        """Verify that general_exception_view recovers cleanly without recursive crash."""
        import miku.views.home as views_home
        from miku.app import general_exception_view

        client = app.test_client()
        with (
            patch.object(views_home, "cache_get", new=AsyncMock(return_value=None)),
            patch.object(views_home, "cache_get_stale", new=AsyncMock(return_value=(None, False))),
            patch.object(views_home.homepage, "get_videos", new=AsyncMock(side_effect=RuntimeError("offline"))),
        ):
            resp = await client.get("/?theme=..")
        self.assertIn(resp.status_code, (200, 403, 500, 502, 503))

        async with app.test_request_context("/?theme=.."):
            _body, status = await general_exception_view(RuntimeError("simulated crash"))
        self.assertEqual(status, 500)


class TestProxyRedirectSecurity(unittest.IsolatedAsyncioTestCase):
    async def test_redirect_to_loopback_blocked(self):
        """Verify that image proxy redirects to loopback addresses are blocked with 403."""
        import socket

        seen_hosts = []

        def mock_handler(request: httpx.Request):
            seen_hosts.append(request.url.host)
            if request.url.host.endswith((".hdslb.com", ".biliimg.com")):
                return httpx.Response(302, headers={"Location": "http://127.0.0.1:8080/internal.png"})
            elif request.url.host == "127.0.0.1":
                return httpx.Response(200, headers={"Content-Type": "image/png"}, content=b"\x89PNGfake")
            return httpx.Response(404)

        def fake_getaddrinfo(host, port, *args, **kwargs):
            if host == "i0.hdslb.com":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

        transport = httpx.MockTransport(mock_handler)
        mock_client = httpx.AsyncClient(transport=transport)
        with (
            patch.object(Network, "get_image_client", AsyncMock(return_value=mock_client)),
            patch("miku.core.dns_cache.socket.getaddrinfo", side_effect=fake_getaddrinfo),
        ):
            resp = await proxy.render_proxy_pic(sign_pic_target("i0.hdslb.com/bfs/face/test.jpg"))
            self.assertEqual(resp.status_code, 403)
            body = await resp.get_data()
            self.assertIn(b"Invalid redirect target", body)
        self.assertEqual(seen_hosts, ["i0.hdslb.com"])
        await mock_client.aclose()

    async def test_redirect_exceeding_max_hops_blocked(self):
        """Verify that redirect loops exceeding 3 hops are rejected with 403."""

        def mock_loop(request: httpx.Request):
            # Infinite redirect loop
            return httpx.Response(
                302, headers={"Location": f"{request.url.scheme}://{request.url.host}{request.url.path}1"}
            )

        transport = httpx.MockTransport(mock_loop)
        mock_client = httpx.AsyncClient(transport=transport)
        with (
            patch.object(Network, "get_image_client", AsyncMock(return_value=mock_client)),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
        ):
            resp = await proxy.render_proxy_pic(sign_pic_target("i0.hdslb.com/bfs/face/loop.jpg"))
            self.assertEqual(resp.status_code, 403)
            body = await resp.get_data()
            self.assertIn(b"Too many redirects", body)
        await mock_client.aclose()


class TestLiveDanmakuTaskLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_danmaku_tasks_pruned_on_completion(self):
        """Verify that LiveDanmaku task references are pruned when handlers complete."""
        dm = LiveDanmaku(99999)
        self.assertIsInstance(dm._tasks, set)

        @dm.on("MSG")
        async def handler(data):
            await asyncio.sleep(0.01)

        for i in range(5):
            dm.dispatch("MSG", {"i": i})

        self.assertEqual(len(dm._tasks), 5)
        await asyncio.sleep(0.05)
        self.assertEqual(len(dm._tasks), 0)

    async def test_danmaku_cleanup_cancels_pending_tasks(self):
        """Verify that LiveDanmaku._cleanup cancels any running tasks and empties the set."""
        dm = LiveDanmaku(99999)

        @dm.on("SLOW")
        async def slow_handler(data):
            await asyncio.sleep(10)

        dm.dispatch("SLOW", {})
        self.assertEqual(len(dm._tasks), 1)
        await dm._cleanup()
        self.assertEqual(len(dm._tasks), 0)


class TestDownloadAccessControl(unittest.IsolatedAsyncioTestCase):
    async def test_site_allow_download_enforced(self):
        """Verify that site_allow_download=False rejects download requests across all entrypoints."""
        client = app.test_client()

        orig_site_conf = appconf["site"].get("site_allow_download", True)
        try:
            appconf["site"]["site_allow_download"] = False

            # 1. POST /download
            resp = await client.post(
                "/download",
                headers={"Sec-Fetch-Site": "same-origin"},
                form={"id": "BV1xx411c7mD", "cvid": "1", "qual": "80"},
            )
            self.assertEqual(resp.status_code, 403)

            # 2. GET /proxy/download/...
            resp2 = await client.get("/proxy/download/BV1xx411c7mD/1/80")
            self.assertEqual(resp2.status_code, 403)
            self.assertIn("downloads are disabled", await resp2.get_data(as_text=True))

            # 3. Direct create_download_job
            with self.assertRaises(RuntimeError) as ctx:
                await create_download_job("BV1xx411c7mD", 1, 80)
            self.assertIn("Downloads are disabled", str(ctx.exception))
        finally:
            appconf["site"]["site_allow_download"] = orig_site_conf

    async def test_proxy_download_blocks_cross_origin_get_and_accepts_signed_redirect(self):
        import miku.dash.download_job as download_job

        cross_origin_headers = {
            "Origin": "https://untrusted.example",
            "Referer": "https://untrusted.example/page",
            "Sec-Fetch-Site": "cross-site",
        }
        load_dash = AsyncMock(return_value=None)
        dl_track = AsyncMock()
        mux_tracks = AsyncMock()
        durl_fallback = AsyncMock(return_value=("ok", 200))

        with (
            patch.dict(appconf["site"], {"site_allow_download": True}),
            patch.dict(appconf["rate_limit"], {"enabled": False}),
            patch.object(download_job, "_load_dash_data", load_dash),
            patch.object(download_job, "_download_track_file", dl_track),
            patch.object(download_job, "_mux_tracks", mux_tracks),
            patch.object(download_job, "_proxy_download_durl_fallback", durl_fallback),
        ):
            client = app.test_client()
            post_resp = await client.post(
                "/download",
                headers=cross_origin_headers,
                form={"id": "BV1xx411c7mD", "cvid": "0", "qual": "80"},
            )
            self.assertEqual(post_resp.status_code, 403)

            get_resp = await client.get(
                "/proxy/download/BV1xx411c7mD/0/80",
                headers=cross_origin_headers,
            )
            self.assertEqual(get_resp.status_code, 403)
            load_dash.assert_not_awaited()
            dl_track.assert_not_awaited()
            mux_tracks.assert_not_awaited()

            signed_post = await client.post(
                "/download",
                headers={"Sec-Fetch-Site": "same-origin"},
                form={"id": "BV1xx411c7mD", "cvid": "0", "qual": "80", "title": "Sample Video"},
            )
            self.assertEqual(signed_post.status_code, 302)
            location = signed_post.headers.get("Location") or ""
            self.assertTrue(location.startswith("/proxy/download/BV1xx411c7mD/0/80?"))
            self.assertIn("exp=", location)
            self.assertIn("sig=", location)

            signed_get = await client.get(location)
            self.assertEqual(signed_get.status_code, 200)
            load_dash.assert_awaited_once_with("BV1xx411c7mD", 0)


class TestSetLangRedirectSanitization(unittest.IsolatedAsyncioTestCase):
    async def test_external_referer_redirects_to_preferences(self):
        """Verify that external referers are sanitized to safe relative paths."""
        client = app.test_client()

        # External referer
        resp = await client.post(
            "/set_lang",
            headers={
                "Referer": "https://evil.attacker.com/phish?lang=zh-CN",
                "Sec-Fetch-Site": "same-origin",
            },
            form={"lang": "zh-CN"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/preferences")

        # Scheme-relative referer
        resp2 = await client.post(
            "/set_lang",
            headers={
                "Referer": "//evil.attacker.com/phish?lang=zh-CN",
                "Sec-Fetch-Site": "same-origin",
            },
            form={"lang": "zh-CN"},
        )
        self.assertEqual(resp2.status_code, 302)
        self.assertEqual(resp2.headers.get("Location"), "/preferences")

        # Legitimate relative referer
        resp3 = await client.post(
            "/set_lang",
            headers={
                "Referer": "/video/BV1xx411c7mD?param=test&lang=zh-CN",
                "Sec-Fetch-Site": "same-origin",
            },
            form={"lang": "zh-CN"},
        )
        self.assertEqual(resp3.status_code, 302)
        self.assertEqual(resp3.headers.get("Location"), "/video/BV1xx411c7mD?param=test")

    async def test_backslash_and_non_slash_referers_redirect_to_preferences(self):
        client = app.test_client()

        unsafe_referers = [
            r"\\example.invalid/canary",
            r"\/example.invalid/canary",
            r"/\example.invalid/canary",
            r"/\example.invalid/canary?foo=bar",
            r"///example.invalid/canary",
            r"/video\evil",
            "",
            "relative/path",
            "example.invalid/canary",
            " /video/BV1xx411c7mD",
            "\t/video/BV1xx411c7mD",
            "/\x00/example.invalid",
            "/\t/example.invalid",
            "https://localhost//evil.com",
            "javascript:/preferences",
        ]

        for referer in unsafe_referers:
            with self.subTest(referer=referer):
                resp = await client.post(
                    "/set_lang",
                    headers={"Host": "localhost", "Referer": referer, "Sec-Fetch-Site": "same-origin"},
                    form={"lang": "en"},
                )
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), "/preferences")

        resp_no_referer = await client.post(
            "/set_lang",
            headers={"Sec-Fetch-Site": "same-origin"},
            form={"lang": "en"},
        )
        self.assertEqual(resp_no_referer.status_code, 302)
        self.assertEqual(resp_no_referer.headers.get("Location"), "/preferences")

    async def test_same_origin_full_referer_preserves_path_and_strips_lang(self):
        client = app.test_client()

        resp = await client.post(
            "/set_lang",
            headers={
                "Host": "localhost",
                "Referer": "https://localhost/video/BV1xx411c7mD?param=test&lang=zh-CN",
                "Sec-Fetch-Site": "same-origin",
            },
            form={"lang": "en"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/video/BV1xx411c7mD?param=test")

    async def test_malformed_referer_falls_back_to_preferences_and_sets_cookie(self):
        client = app.test_client()

        for headers in (
            {"Origin": "http://localhost", "Referer": "http://[invalid"},
            {"Sec-Fetch-Site": "same-origin", "Referer": "http://[::1]:bad/video"},
        ):
            with self.subTest(headers=headers):
                resp = await client.post("/set_lang", headers=headers, form={"lang": "en"})
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), "/preferences")
                self.assertIn("lang=en", resp.headers.get("Set-Cookie", ""))


class TestPlayerComponentMalformedDash(unittest.IsolatedAsyncioTestCase):
    async def test_malformed_dash_falls_back_to_progressive_with_http_200(self):
        import miku.dash.fetch as dash_fetch
        import miku.views.video as views_video
        from miku.api import video as video_api

        client = app.test_client()
        malformed_payloads = [
            {"dash": ["bad"]},
            {"dash": {"video": 123, "audio": "bad"}},
            {"dash": {"video": [{"id": 80, "SegmentBase": ["bad"]}]}},
            "not-a-dict",
        ]
        fake_vinfo = {"title": "Test Video", "pic": "", "pages": [{"cid": 111, "part": "P1"}]}
        fake_progressive = [{"quality": 64, "new_description": "720P", "ext": ".mp4"}]

        for payload in malformed_payloads:
            for query in ("", "?progressive=1"):
                with self.subTest(payload=payload, query=query):
                    with (
                        patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
                        patch.object(video_api.Video, "get_info", AsyncMock(return_value=fake_vinfo)),
                        patch.object(dash_fetch, "_load_dash_data", AsyncMock(return_value=payload)),
                        patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
                        patch.object(
                            views_video, "_resolve_progressive_sources", AsyncMock(return_value=fake_progressive)
                        ),
                    ):
                        resp = await client.get(f"/api/component/player/BV1xx411c7mD/0{query}")
                    self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
