# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import patch

import miku.app as miku_app
from miku.app import app, general_exception_view
from miku.state import appconf
from werkzeug.exceptions import (
    BadGateway,
    BadRequest,
    Forbidden,
    ImATeapot,
    InternalServerError,
    MethodNotAllowed,
    ServiceUnavailable,
    TooManyRequests,
)


class _RetryAfterServiceUnavailable(ServiceUnavailable):
    def get_headers(self, environ=None, scope=None):
        headers = list(super().get_headers(environ, scope))
        headers.append(("Retry-After", "45"))
        return headers


class _RetryAfterTooManyRequests(TooManyRequests):
    def get_headers(self, environ=None, scope=None):
        headers = list(super().get_headers(environ, scope))
        headers.append(("Retry-After", "120"))
        return headers


class TestHttpErrorNegotiation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._orig_unsafe = appconf["site"].get("site_show_unsafe_error_response", False)
        appconf["site"]["site_show_unsafe_error_response"] = False

    def tearDown(self):
        appconf["site"]["site_show_unsafe_error_response"] = self._orig_unsafe

    def test_duplicate_not_found_error_handler_removed(self):
        self.assertFalse(hasattr(miku_app, "not_found_error"))

    async def test_browser_http_exceptions_render_themed_error_page(self):
        cases = [
            (BadRequest("secret bad request detail"), 400, "Bad request"),
            (Forbidden("secret forbidden detail"), 403, "Access denied"),
            (MethodNotAllowed(valid_methods=["GET", "HEAD"]), 405, "Method not allowed"),
            (_RetryAfterTooManyRequests("secret rate detail"), 429, "Too many requests"),
            (BadGateway("secret gateway detail"), 502, "Bad gateway"),
            (_RetryAfterServiceUnavailable("secret unavailable detail"), 503, "Service unavailable"),
            (ImATeapot("secret teapot detail"), 418, "Request error"),
            (InternalServerError("secret internal detail"), 500, "Server error"),
        ]
        for exc, expected_status, expected_title in cases:
            with self.subTest(status=expected_status):
                async with app.test_request_context("/watch", headers={"Accept": "text/html"}):
                    result = await general_exception_view(exc)
                    response = await app.make_response(result)

                self.assertEqual(response.status_code, expected_status)
                self.assertIn("text/html", response.content_type)
                body = await response.get_data(as_text=True)
                self.assertIn(expected_title, body)
                self.assertIn('data-error-action="retry"', body)
                self.assertIn('data-error-action="back"', body)
                self.assertIn('href="/"', body)
                if exc.description:
                    self.assertNotIn("secret ", body)

    async def test_api_and_json_accept_return_json_without_html(self):
        for path, headers in (
            ("/api/video/123", {}),
            ("/api", {}),
            ("/watch", {"Accept": "application/json"}),
        ):
            with self.subTest(path=path, headers=headers):
                exc = Forbidden("internal acl detail")
                async with app.test_request_context(path, headers=headers):
                    result = await general_exception_view(exc)
                    response = await app.make_response(result)

                self.assertEqual(response.status_code, 403)
                self.assertIn("application/json", response.content_type)
                data = await response.get_json()
                self.assertEqual(data, {"error": "Access denied"})
                raw_body = await response.get_data(as_text=True)
                self.assertNotIn("<html", raw_body.lower())
                self.assertNotIn("internal acl detail", raw_body)

    async def test_proxy_dash_static_and_ajax_return_plain_text_no_store(self):
        cases = [
            ("/proxy/pic/test", {}),
            ("/proxy", {}),
            ("/dash/123", {}),
            ("/dash", {}),
            ("/video/dash/BV1xx/track.m4s", {}),
            ("/static/app.js", {}),
            ("/static", {}),
            ("/comments/fragment", {"X-Requested-With": "XMLHttpRequest"}),
            ("/comments/fragment", {"Sec-Fetch-Mode": "fetch"}),
            ("/comments/fragment", {"HX-Request": "true"}),
        ]
        for path, headers in cases:
            with self.subTest(path=path, headers=headers):
                exc = ServiceUnavailable("backend node down")
                async with app.test_request_context(path, headers=headers):
                    result = await general_exception_view(exc)
                    response = await app.make_response(result)

                self.assertEqual(response.status_code, 503)
                self.assertIn("text/plain", response.content_type)
                self.assertEqual(response.headers.get("Cache-Control"), "no-store")
                body = await response.get_data(as_text=True)
                self.assertEqual(body, "503 Service Unavailable")
                self.assertNotIn("backend node down", body)

    async def test_safe_headers_preserved_without_overriding_content_type(self):
        async with app.test_request_context("/space/123", headers={"Accept": "text/html"}):
            resp_405 = await app.make_response(
                await general_exception_view(MethodNotAllowed(valid_methods=["GET", "POST"]))
            )
        self.assertEqual(resp_405.status_code, 405)
        self.assertIn("text/html", resp_405.content_type)
        self.assertIn("GET", resp_405.headers.get("Allow", ""))
        self.assertIn("POST", resp_405.headers.get("Allow", ""))

        async with app.test_request_context("/api/test"):
            resp_429 = await app.make_response(await general_exception_view(_RetryAfterTooManyRequests()))
        self.assertEqual(resp_429.status_code, 429)
        self.assertIn("application/json", resp_429.content_type)
        self.assertEqual(resp_429.headers.get("Retry-After"), "120")

        async with app.test_request_context("/proxy/video/1"):
            resp_503 = await app.make_response(await general_exception_view(_RetryAfterServiceUnavailable()))
        self.assertEqual(resp_503.status_code, 503)
        self.assertIn("text/plain", resp_503.content_type)
        self.assertEqual(resp_503.headers.get("Retry-After"), "45")
        self.assertEqual(resp_503.headers.get("Cache-Control"), "no-store")

    async def test_unsafe_error_response_flag_controls_detail_exposure(self):
        secret = "sensitive upstream token leak"
        exc = BadGateway(secret)

        appconf["site"]["site_show_unsafe_error_response"] = False
        async with app.test_request_context("/video/BV1xx", headers={"Accept": "text/html"}):
            resp_safe = await app.make_response(await general_exception_view(exc))
        self.assertNotIn(secret, await resp_safe.get_data(as_text=True))

        appconf["site"]["site_show_unsafe_error_response"] = True
        async with app.test_request_context("/video/BV1xx", headers={"Accept": "text/html"}):
            resp_unsafe_html = await app.make_response(await general_exception_view(exc))
        self.assertIn(secret, await resp_unsafe_html.get_data(as_text=True))

        async with app.test_request_context("/api/video/BV1xx"):
            resp_unsafe_json = await app.make_response(await general_exception_view(exc))
        self.assertEqual(await resp_unsafe_json.get_json(), {"error": "Bad gateway", "detail": secret})

        async with app.test_request_context("/proxy/video/1"):
            resp_unsafe_text = await app.make_response(await general_exception_view(exc))
        self.assertEqual(await resp_unsafe_text.get_data(as_text=True), f"502 Bad Gateway: {secret}")

    async def test_http_error_theme_fallback_and_plain_text_fallback(self):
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
            async with app.test_request_context("/watch", headers={"Accept": "text/html"}):
                resp = await app.make_response(await general_exception_view(BadRequest()))
            self.assertEqual(resp.status_code, 400)
            self.assertIn("text/html", resp.content_type)
            self.assertIn("Bad request", await resp.get_data(as_text=True))
        self.assertEqual(attempted_templates, ["themes/broken_theme/error.html", "themes/modern/error.html"])

        with patch.object(miku_app, "render_template_with_theme", side_effect=RuntimeError("render boom")):
            async with app.test_request_context("/watch", headers={"Accept": "text/html"}):
                resp_fallback = await app.make_response(await general_exception_view(BadGateway()))
            self.assertEqual(resp_fallback.status_code, 502)
            self.assertIn("text/plain", resp_fallback.content_type)
            self.assertEqual(await resp_fallback.get_data(as_text=True), "502 Bad Gateway")

    async def test_http_error_page_localized_in_non_english_locale(self):
        async with app.test_request_context("/watch?lang=ja", headers={"Accept": "text/html"}):
            resp = await app.make_response(await general_exception_view(Forbidden()))
        self.assertEqual(resp.status_code, 403)
        body = await resp.get_data(as_text=True)
        self.assertIn("アクセスが拒否されました", body)
        self.assertIn("このリソースにアクセスする権限がありません。", body)
