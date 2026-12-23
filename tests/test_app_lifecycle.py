# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for Wave 2 app lifecycle shutdown hooks and upstream exception HTTP mapping."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.api.client as api_client
import miku.app as miku_app
import miku.core.dns_cache as dns_cache
import miku.dash.download_job as download_job
import miku.dash.stream as dash_stream
import miku.media.image_cache as image_cache_mod
import miku.media.proxy as media_proxy
import miku.state as shared
from miku.api import exceptions
from miku.services.network import Network, close_global_client


class TestUpstreamExceptionHandlers(unittest.IsolatedAsyncioTestCase):
    async def test_response_code_exception_http_mapping_and_sanitization(self):
        cases = [
            (-404, 404),
            (62002, 404),
            (-403, 403),
            (-400, 400),
            (-352, 503),
            (412, 503),
            (-509, 429),
            (429, 429),
            (-1, 502),
            (99999, 502),
            (True, 502),
            (None, 502),
        ]
        render_mock = AsyncMock(return_value="rendered")
        with (
            patch.object(miku_app, "render_template_with_theme", render_mock),
            patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": False}),
        ):
            for code, expected_http in cases:
                render_mock.reset_mock()
                exc = exceptions.ResponseCodeException(code, "SECRET_RAW_UPSTREAM_MSG")
                async with miku_app.app.test_request_context("/"):
                    body, status_code = await miku_app.resp_exception_view(exc)
                self.assertEqual(body, "rendered")
                self.assertEqual(status_code, expected_http, f"code={code!r}")
                kwargs = render_mock.await_args.kwargs
                self.assertNotIn("SECRET_RAW_UPSTREAM_MSG", kwargs["status"])
                self.assertNotIn("SECRET_RAW_UPSTREAM_MSG", kwargs["desc"])
                self.assertIsNotNone(kwargs["suggest"])
                if code in (-404, 62002):
                    self.assertEqual(kwargs["status"], "Content unavailable")
                else:
                    self.assertEqual(kwargs["status"], "Could not load content")

        with (
            patch.object(miku_app, "render_template_with_theme", render_mock),
            patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": True}),
        ):
            render_mock.reset_mock()
            exc = exceptions.ResponseCodeException(-403, "RAW_MSG_VISIBLE")
            async with miku_app.app.test_request_context("/"):
                _, status_code = await miku_app.resp_exception_view(exc)
            self.assertEqual(status_code, 403)
            kwargs = render_mock.await_args.kwargs
            self.assertEqual(kwargs["status"], "RAW_MSG_VISIBLE")
            self.assertIn("RAW_MSG_VISIBLE", kwargs["desc"])

    async def test_network_exception_http_mapping_and_sanitization(self):
        cases = [
            (412, 503),
            (503, 503),
            (429, 429),
            (400, 400),
            (401, 401),
            (403, 403),
            (404, 404),
            (500, 502),
            (999, 502),
        ]
        render_mock = AsyncMock(return_value="net-err")
        with (
            patch.object(miku_app, "render_template_with_theme", render_mock),
            patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": False}),
        ):
            for code, expected_http in cases:
                render_mock.reset_mock()
                exc = exceptions.NetworkException(code, "SENSITIVE_UPSTREAM_BODY")
                async with miku_app.app.test_request_context("/"):
                    body, status_code = await miku_app.network_exception_view(exc)
                self.assertEqual(body, "net-err")
                self.assertEqual(status_code, expected_http, f"code={code!r}")
                kwargs = render_mock.await_args.kwargs
                self.assertNotIn("SENSITIVE_UPSTREAM_BODY", kwargs["status"])
                self.assertNotIn("SENSITIVE_UPSTREAM_BODY", kwargs["desc"])

        with (
            patch.object(miku_app, "render_template_with_theme", render_mock),
            patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": True}),
        ):
            render_mock.reset_mock()
            exc = exceptions.NetworkException(412, "RAW_412_BODY")
            async with miku_app.app.test_request_context("/"):
                _, status_code = await miku_app.network_exception_view(exc)
            self.assertEqual(status_code, 503)
            kwargs = render_mock.await_args.kwargs
            self.assertEqual(kwargs["status"], "RAW_412_BODY")
            self.assertIn("RAW_412_BODY", kwargs["desc"])

    async def test_upstream_timeout_view_sanitization_and_504(self):
        import curl_cffi.requests.exceptions as curl_exceptions
        import httpx

        render_mock = AsyncMock(return_value="timeout-err")
        with (
            patch.object(miku_app, "render_template_with_theme", render_mock),
            patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": False}),
        ):
            for exc in (
                curl_exceptions.Timeout("Failed to perform, curl: (28) Operation timed out"),
                httpx.ReadTimeout("curl: (28) Operation too slow"),
                TimeoutError("timed out"),
            ):
                render_mock.reset_mock()
                async with miku_app.app.test_request_context("/search?q=test"):
                    body, status_code = await miku_app.upstream_timeout_view(exc)
                self.assertEqual(body, "timeout-err")
                self.assertEqual(status_code, 504)
                kwargs = render_mock.await_args.kwargs
                self.assertEqual(kwargs["status"], "Request timed out")
                self.assertNotIn("curl: (28)", kwargs["desc"])
                self.assertNotIn("Upstream", kwargs["status"])
                self.assertNotIn("Upstream", kwargs["desc"])

        with (
            patch.object(miku_app, "render_template_with_theme", render_mock),
            patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": True}),
        ):
            for exc in (
                curl_exceptions.Timeout("curl: (28) Operation timed out"),
                httpx.ReadTimeout("curl: (28) Operation too slow"),
            ):
                render_mock.reset_mock()
                async with miku_app.app.test_request_context("/search?q=test"):
                    _, status_code = await miku_app.upstream_timeout_view(exc)
                self.assertEqual(status_code, 504)
                kwargs = render_mock.await_args.kwargs
                self.assertEqual(kwargs["status"], str(exc))
                self.assertIn(str(exc), kwargs["desc"])

    async def test_upstream_network_view_sanitization_and_502(self):
        import curl_cffi.requests.exceptions as curl_exceptions
        import httpx

        render_mock = AsyncMock(return_value="net-err")
        cases = (
            curl_exceptions.DNSError(
                "Failed to perform, curl: (6) Could not resolve host: api.bilibili.com (DNS server returned general failure)"
            ),
            curl_exceptions.ConnectionError("Failed to perform, curl: (7) Failed to connect to api.bilibili.com"),
            httpx.ConnectError("All connection attempts failed"),
        )
        with (
            patch.object(miku_app, "render_template_with_theme", render_mock),
            patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": False}),
            patch("builtins.print") as print_mock,
        ):
            for exc in cases:
                render_mock.reset_mock()
                print_mock.reset_mock()
                async with miku_app.app.test_request_context("/search?q=test"):
                    body, status_code = await miku_app.upstream_network_view(exc)
                self.assertEqual(body, "net-err")
                self.assertEqual(status_code, 502)
                kwargs = render_mock.await_args.kwargs
                self.assertEqual(kwargs["status"], "Connection problem")
                self.assertNotIn("curl:", kwargs["status"])
                self.assertNotIn("curl:", kwargs["desc"])
                self.assertNotIn("api.bilibili.com", kwargs["desc"])
                self.assertNotIn("All connection attempts failed", kwargs["desc"])
                print_mock.assert_called_once()
                self.assertIn("[Network] upstream_network (502):", print_mock.call_args.args[0])

            # JSON request also sanitizes raw curl error strings
            async with miku_app.app.test_request_context(
                "/api/convert",
                headers={"Accept": "application/json"},
            ):
                resp = await miku_app.upstream_network_view(cases[0])
            self.assertEqual(resp.status_code, 502)
            payload = await resp.get_json()
            self.assertNotIn("curl: (6)", payload["error"])
            self.assertNotIn("api.bilibili.com", payload["error"])

            # Media proxy paths return concise plain text
            async with miku_app.app.test_request_context("/proxy/pic/example"):
                resp = await miku_app.upstream_network_view(cases[0])
            self.assertEqual(resp.status_code, 502)
            self.assertEqual(await resp.get_data(as_text=True), "Upstream network error (502)")

        with (
            patch.object(miku_app, "render_template_with_theme", render_mock),
            patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": True}),
        ):
            for exc in cases:
                render_mock.reset_mock()
                async with miku_app.app.test_request_context("/search?q=test"):
                    _, status_code = await miku_app.upstream_network_view(exc)
                self.assertEqual(status_code, 502)
                kwargs = render_mock.await_args.kwargs
                self.assertEqual(kwargs["status"], str(exc))
                self.assertIn(str(exc), kwargs["desc"])

    async def test_search_view_network_and_dns_errors_return_502_while_timeout_returns_504(self):
        import curl_cffi.requests.exceptions as curl_exceptions
        import httpx

        client = miku_app.app.test_client()
        network_cases = (
            (
                curl_exceptions.DNSError(
                    "Failed to perform, curl: (6) Could not resolve host: api.bilibili.com (DNS server returned general failure)"
                ),
                "curl: (6)",
            ),
            (
                curl_exceptions.ConnectionError("Failed to perform, curl: (7) Failed to connect"),
                "curl: (7)",
            ),
            (
                httpx.ConnectError("All connection attempts failed"),
                "All connection attempts failed",
            ),
        )
        with patch.dict(miku_app.appconf["site"], {"site_show_unsafe_error_response": False}):
            for exc, leaked_token in network_cases:
                with patch(
                    "miku.views.home.search.search_by_type",
                    AsyncMock(side_effect=exc),
                ):
                    resp = await client.get("/search", query_string={"q": "miku"})
                self.assertEqual(resp.status_code, 502)
                body = await resp.get_data(as_text=True)
                self.assertNotIn(leaked_token, body)

            # Timeout exceptions must still route to 504 (not shadowed by ConnectionError / NetworkError)
            for exc in (
                curl_exceptions.Timeout("curl: (28) Operation timed out"),
                httpx.ReadTimeout("read timed out"),
            ):
                with patch(
                    "miku.views.home.search.search_by_type",
                    AsyncMock(side_effect=exc),
                ):
                    resp = await client.get("/search", query_string={"q": "miku"})
                self.assertEqual(resp.status_code, 504)

    async def test_search_view_timeout_returns_504_instead_of_500(self):
        import curl_cffi.requests.exceptions as curl_exceptions
        import httpx

        client = miku_app.app.test_client()
        for exc in (
            curl_exceptions.Timeout("curl: (28) Operation timed out"),
            httpx.ReadTimeout("curl: (28) Operation too slow"),
        ):
            with patch(
                "miku.views.home.search.search_by_type",
                AsyncMock(side_effect=exc),
            ):
                resp = await client.get("/search", query_string={"q": "miku"})
            self.assertEqual(resp.status_code, 504)

    async def test_real_async_session_timeout_in_route_returns_504(self):
        import http.server
        import threading

        release = threading.Event()

        class _SlowHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                release.wait(timeout=2.0)
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", "11")
                    self.end_headers()
                    self.wfile.write(b'{"code": 0}')
                except OSError:
                    pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        async def slow_search(*args, **kwargs):
            return await api_client.Api(
                f"http://127.0.0.1:{port}/slow-search",
                "GET",
                send_cookies=False,
                timeout=0.1,
            ).result

        client = miku_app.app.test_client()
        try:
            with patch("miku.views.home.search.search_by_type", side_effect=slow_search):
                resp = await client.get("/search", query_string={"q": "miku"})
            self.assertEqual(resp.status_code, 504)
        finally:
            release.set()
            await api_client.close_bili_client()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class TestShutdownCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_shutdown_cleanup_runs_all_seven_hooks_even_on_failures(self):
        close_hls_pool = AsyncMock(side_effect=RuntimeError("hls pool boom"))
        close_prog_pool = AsyncMock(side_effect=RuntimeError("progressive pool boom"))
        close_global = AsyncMock(side_effect=RuntimeError("global client boom"))
        close_bili = AsyncMock(side_effect=RuntimeError("bili client boom"))
        close_pool = AsyncMock(side_effect=RuntimeError("pool boom"))
        stop_jobs = AsyncMock(side_effect=RuntimeError("jobs boom"))
        close_img = AsyncMock(side_effect=RuntimeError("img boom"))
        clear_dns = MagicMock(side_effect=RuntimeError("dns boom"))
        fake_redis = MagicMock()
        fake_redis.aclose = AsyncMock(side_effect=RuntimeError("redis boom"))

        with (
            patch.object(media_proxy.hls_keepalive_pool, "close_all", close_hls_pool),
            patch.object(media_proxy.progressive_keepalive_pool, "close_all", close_prog_pool),
            patch.object(miku_app, "close_global_client", close_global),
            patch.object(api_client, "close_bili_client", close_bili),
            patch.object(dash_stream.playback_pool, "close_all", close_pool),
            patch.object(download_job, "shutdown_download_jobs", stop_jobs),
            patch.object(image_cache_mod.image_cache, "close", close_img),
            patch.object(dns_cache, "clear_cache", clear_dns),
            patch.object(shared, "appredis", fake_redis),
        ):
            await miku_app.shutdown_cleanup()

        close_hls_pool.assert_awaited_once()
        close_prog_pool.assert_awaited_once()
        close_global.assert_awaited_once()
        close_bili.assert_awaited_once()
        close_pool.assert_awaited_once()
        stop_jobs.assert_awaited_once()
        close_img.assert_awaited_once()
        clear_dns.assert_called_once()
        fake_redis.aclose.assert_awaited_once()

    async def test_shutdown_cleanup_handles_none_redis(self):
        close_hls_pool = AsyncMock()
        close_prog_pool = AsyncMock()
        close_global = AsyncMock()
        close_bili = AsyncMock()
        close_pool = AsyncMock()
        stop_jobs = AsyncMock()
        close_img = AsyncMock()
        clear_dns = MagicMock()

        with (
            patch.object(media_proxy.hls_keepalive_pool, "close_all", close_hls_pool),
            patch.object(media_proxy.progressive_keepalive_pool, "close_all", close_prog_pool),
            patch.object(miku_app, "close_global_client", close_global),
            patch.object(api_client, "close_bili_client", close_bili),
            patch.object(dash_stream.playback_pool, "close_all", close_pool),
            patch.object(download_job, "shutdown_download_jobs", stop_jobs),
            patch.object(image_cache_mod.image_cache, "close", close_img),
            patch.object(dns_cache, "clear_cache", clear_dns),
            patch.object(shared, "appredis", None),
        ):
            await miku_app.shutdown_cleanup()

        close_hls_pool.assert_awaited_once()
        close_prog_pool.assert_awaited_once()
        close_global.assert_awaited_once()
        close_bili.assert_awaited_once()
        close_pool.assert_awaited_once()
        stop_jobs.assert_awaited_once()
        close_img.assert_awaited_once()
        clear_dns.assert_called_once()


class TestNetworkClientCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_close_global_client_closes_all_clients_and_resets_none(self):
        async_client = MagicMock()
        async_client.is_closed = False
        async_client.aclose = AsyncMock(side_effect=RuntimeError("async close failed"))

        image_client = MagicMock()
        image_client.is_closed = False
        image_client.aclose = AsyncMock()

        Network._async_client = async_client
        Network._image_client = image_client
        try:
            await close_global_client()
            async_client.aclose.assert_awaited_once()
            image_client.aclose.assert_awaited_once()
            self.assertIsNone(Network._async_client)
            self.assertIsNone(Network._image_client)

            # Second invocation is a safe no-op
            await close_global_client()
            image_client.aclose.assert_awaited_once()
        finally:
            Network._async_client = None
            Network._image_client = None


if __name__ == "__main__":
    unittest.main()
