# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for trusted-proxy ASGI scheme normalization, HSTS, and Secure cookie flags."""

from __future__ import annotations

import asyncio
import re
import unittest
from http.cookies import SimpleCookie
from unittest.mock import patch
from urllib.parse import urlencode

import miku.core.rate_limit as rate_limit
from miku.app import app as miku_app
from miku.core.app import create_app
from miku.core.config import get_default_config
from quart import jsonify, request


async def _call_asgi(
    asgi_app,
    method: str,
    path: str,
    *,
    query_string: bytes = b"",
    scheme: str = "http",
    headers: list[tuple[bytes, bytes]] | None = None,
    client: tuple[str, int] | None = ("127.0.0.1", 12345),
    body: bytes = b"",
) -> tuple[int, list[tuple[bytes, bytes]], bytes]:
    sent: list[dict] = []
    body_sent = False
    response_done = asyncio.Event()

    async def receive():
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await response_done.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message.get("type") == "http.response.body" and not message.get("more_body", False):
            response_done.set()

    scope_headers = [(b"host", b"localhost")]
    if headers:
        scope_headers.extend(headers)

    scope: dict = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": scheme,
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string,
        "headers": scope_headers,
        "server": ("localhost", 80),
    }
    if client is not None:
        scope["client"] = client

    await asgi_app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    response_body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], list(start.get("headers", [])), response_body


def _header_values(headers: list[tuple[bytes, bytes]], name: str) -> list[str]:
    target = name.lower().encode("latin-1")
    return [v.decode("latin-1") for k, v in headers if k.lower() == target]


class TestTrustedProxySchemeMiddleware(unittest.IsolatedAsyncioTestCase):
    def _make_probe_app(self):
        app = create_app(get_default_config())

        @app.route("/probe")
        async def probe():
            return jsonify({"scheme": request.scheme, "is_secure": request.is_secure})

        return app

    async def test_trusted_peer_rewrites_scheme_from_rightmost_header(self):
        app = self._make_probe_app()
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            status, _, body = await _call_asgi(
                app.asgi_app,
                "GET",
                "/probe",
                client=("10.0.0.1", 50000),
                headers=[(b"x-forwarded-proto", b"http, HTTPS")],
            )
            self.assertEqual(status, 200)
            self.assertEqual(app.json.loads(body), {"scheme": "https", "is_secure": True})

            status, _, body = await _call_asgi(
                app.asgi_app,
                "GET",
                "/probe",
                scheme="https",
                client=("10.0.0.1", 50000),
                headers=[(b"x-forwarded-proto", b"https, http")],
            )
            self.assertEqual(status, 200)
            self.assertEqual(app.json.loads(body), {"scheme": "http", "is_secure": False})

    async def test_trusted_peer_multiple_headers_uses_rightmost_non_empty(self):
        app = self._make_probe_app()
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.0/8"}):
            status, _, body = await _call_asgi(
                app.asgi_app,
                "GET",
                "/probe",
                client=("::ffff:10.0.0.5", 50000),
                headers=[
                    (b"x-forwarded-proto", b"https"),
                    (b"x-forwarded-proto", b"http, "),
                ],
            )
            self.assertEqual(status, 200)
            self.assertEqual(app.json.loads(body), {"scheme": "http", "is_secure": False})

    async def test_trusted_peer_ignores_invalid_scheme_values(self):
        app = self._make_probe_app()
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            for bad_header in (b"ftp", b"ws", b"https, javascript", b" , "):
                status, _, body = await _call_asgi(
                    app.asgi_app,
                    "GET",
                    "/probe",
                    scheme="http",
                    client=("10.0.0.1", 50000),
                    headers=[(b"x-forwarded-proto", bad_header)],
                )
                self.assertEqual(status, 200)
                self.assertEqual(app.json.loads(body), {"scheme": "http", "is_secure": False})

    async def test_untrusted_peer_ignores_x_forwarded_proto(self):
        app = self._make_probe_app()
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            for peer in ("127.0.0.1", "198.51.100.25", "::1"):
                status, _, body = await _call_asgi(
                    app.asgi_app,
                    "GET",
                    "/probe",
                    scheme="http",
                    client=(peer, 50000),
                    headers=[(b"x-forwarded-proto", b"https")],
                )
                self.assertEqual(status, 200)
                self.assertEqual(app.json.loads(body), {"scheme": "http", "is_secure": False})

    async def test_test_client_absent_client_scope_compatibility(self):
        app = self._make_probe_app()
        client = app.test_client()
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8,::1/128"}):
            resp_http = await client.get("/probe", headers={"X-Forwarded-Proto": "https"})
            self.assertEqual(resp_http.status_code, 200)
            self.assertEqual(await resp_http.get_json(), {"scheme": "http", "is_secure": False})

            resp_https = await client.get("/probe", scheme="https")
            self.assertEqual(resp_https.status_code, 200)
            self.assertEqual(await resp_https.get_json(), {"scheme": "https", "is_secure": True})

    async def test_non_http_scope_passes_through_unchanged(self):
        from miku.core.app import _TrustedProxySchemeMiddleware

        seen: list[dict] = []

        async def inner(scope, receive, send):
            seen.append(scope)

        mw = _TrustedProxySchemeMiddleware(inner)
        lifespan_scope = {"type": "lifespan", "asgi": {"version": "3.0"}}
        await mw(lifespan_scope, None, None)
        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0], lifespan_scope)

    async def test_trusted_proxies_list_config_rewrites_scheme_without_crashing(self):
        app = self._make_probe_app()
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": ["10.0.0.1/32", "::1/128"]}):
            status, _, body = await _call_asgi(
                app.asgi_app,
                "GET",
                "/probe",
                client=("10.0.0.1", 50000),
                headers=[(b"x-forwarded-proto", b"https")],
            )
            self.assertEqual(status, 200)
            self.assertEqual(app.json.loads(body), {"scheme": "https", "is_secure": True})

    async def test_trusted_peer_applies_sanitized_x_forwarded_prefix(self):
        from quart import url_for

        app = create_app(get_default_config())

        @app.route("/probe")
        async def probe():
            return jsonify({"root_path": request.root_path, "path": request.path, "url": url_for("probe")})

        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            status, _, body = await _call_asgi(
                app.asgi_app,
                "GET",
                "/probe",
                client=("10.0.0.1", 50000),
                headers=[(b"x-forwarded-prefix", b"/old, /miku/")],
            )
            self.assertEqual(status, 200)
            self.assertEqual(
                app.json.loads(body),
                {"root_path": "/miku", "path": "/probe", "url": "/miku/probe"},
            )

            status_unstripped, _, body_unstripped = await _call_asgi(
                app.asgi_app,
                "GET",
                "/miku/probe",
                client=("10.0.0.1", 50000),
                headers=[(b"x-forwarded-prefix", b"/miku")],
            )
            self.assertEqual(status_unstripped, 200)
            self.assertEqual(
                app.json.loads(body_unstripped),
                {"root_path": "/miku", "path": "/probe", "url": "/miku/probe"},
            )

            for ignored_prefix in (b"/", b"//evil.com", b"/a/../b", b"/bad?q=1", b"no-leading-slash"):
                status_ign, _, body_ign = await _call_asgi(
                    app.asgi_app,
                    "GET",
                    "/probe",
                    client=("10.0.0.1", 50000),
                    headers=[(b"x-forwarded-prefix", ignored_prefix)],
                )
                self.assertEqual(status_ign, 200)
                self.assertEqual(
                    app.json.loads(body_ign),
                    {"root_path": "", "path": "/probe", "url": "/probe"},
                )

            status_untrusted, _, body_untrusted = await _call_asgi(
                app.asgi_app,
                "GET",
                "/probe",
                client=("198.51.100.25", 50000),
                headers=[(b"x-forwarded-prefix", b"/spoofed")],
            )
            self.assertEqual(status_untrusted, 200)
            self.assertEqual(
                app.json.loads(body_untrusted),
                {"root_path": "", "path": "/probe", "url": "/probe"},
            )


class TestAppSchemeSecurityHeadersAndCookies(unittest.IsolatedAsyncioTestCase):
    async def _fetch_csrf_and_session(
        self,
        *,
        client: tuple[str, int],
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> tuple[str, str]:
        status, headers, body = await _call_asgi(
            miku_app.asgi_app,
            "GET",
            "/convert",
            client=client,
            headers=extra_headers,
        )
        self.assertEqual(status, 200)
        html = body.decode("utf-8", errors="replace")
        match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html)
        self.assertIsNotNone(match, "Expected csrf-token meta tag on /convert")
        assert match is not None
        csrf_token = match.group(1)

        cookie_pairs: list[str] = []
        for raw_cookie in _header_values(headers, "set-cookie"):
            parsed = SimpleCookie()
            parsed.load(raw_cookie)
            for name, morsel in parsed.items():
                cookie_pairs.append(f"{name}={morsel.value}")
        return csrf_token, "; ".join(cookie_pairs)

    def _assert_lang_cookie_secure(self, headers: list[tuple[bytes, bytes]], expected_secure: bool) -> None:
        lang_cookies = [c for c in _header_values(headers, "set-cookie") if c.startswith("lang=")]
        self.assertTrue(lang_cookies, f"Expected lang Set-Cookie header, got {_header_values(headers, 'set-cookie')}")
        for cookie_header in lang_cookies:
            has_secure = "; secure" in cookie_header.lower()
            self.assertEqual(has_secure, expected_secure, f"Unexpected Secure flag in {cookie_header!r}")

    async def test_untrusted_peer_cannot_spoof_https_on_preferences_or_set_lang(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            status, headers, _ = await _call_asgi(
                miku_app.asgi_app,
                "GET",
                "/preferences",
                query_string=b"lang=zh-CN",
                client=("127.0.0.1", 43210),
                headers=[(b"x-forwarded-proto", b"https")],
            )
            self.assertEqual(status, 200)
            self.assertEqual(_header_values(headers, "strict-transport-security"), [])
            self._assert_lang_cookie_secure(headers, expected_secure=False)

            csrf_token, cookie_header = await self._fetch_csrf_and_session(client=("127.0.0.1", 43210))
            form_body = urlencode({"lang": "zh-CN", "csrf_token": csrf_token}).encode("utf-8")
            post_status, post_headers, _ = await _call_asgi(
                miku_app.asgi_app,
                "POST",
                "/set_lang",
                client=("127.0.0.1", 43210),
                headers=[
                    (b"content-type", b"application/x-www-form-urlencoded"),
                    (b"content-length", str(len(form_body)).encode("ascii")),
                    (b"cookie", cookie_header.encode("latin-1")),
                    (b"x-forwarded-proto", b"https"),
                ],
                body=form_body,
            )
            self.assertEqual(post_status, 302)
            self.assertEqual(_header_values(post_headers, "strict-transport-security"), [])
            self._assert_lang_cookie_secure(post_headers, expected_secure=False)

    async def test_trusted_peer_enables_hsts_and_secure_lang_cookie(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            status, headers, _ = await _call_asgi(
                miku_app.asgi_app,
                "GET",
                "/preferences",
                query_string=b"lang=zh-CN",
                client=("10.0.0.1", 43210),
                headers=[(b"x-forwarded-proto", b"https")],
            )
            self.assertEqual(status, 200)
            self.assertEqual(
                _header_values(headers, "strict-transport-security"),
                ["max-age=31536000; includeSubDomains; preload"],
            )
            self._assert_lang_cookie_secure(headers, expected_secure=True)

            csrf_token, cookie_header = await self._fetch_csrf_and_session(
                client=("10.0.0.1", 43210),
                extra_headers=[(b"x-forwarded-proto", b"https")],
            )
            form_body = urlencode({"lang": "zh-CN", "csrf_token": csrf_token}).encode("utf-8")
            post_status, post_headers, _ = await _call_asgi(
                miku_app.asgi_app,
                "POST",
                "/set_lang",
                client=("10.0.0.1", 43210),
                headers=[
                    (b"content-type", b"application/x-www-form-urlencoded"),
                    (b"content-length", str(len(form_body)).encode("ascii")),
                    (b"cookie", cookie_header.encode("latin-1")),
                    (b"x-forwarded-proto", b"https"),
                ],
                body=form_body,
            )
            self.assertEqual(post_status, 302)
            self.assertEqual(
                _header_values(post_headers, "strict-transport-security"),
                ["max-age=31536000; includeSubDomains; preload"],
            )
            self._assert_lang_cookie_secure(post_headers, expected_secure=True)

    async def test_test_client_hsts_and_lang_cookie_follow_scheme(self):
        client = miku_app.test_client()
        resp_http = await client.get("/preferences?lang=zh-CN", headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(resp_http.status_code, 200)
        self.assertIsNone(resp_http.headers.get("Strict-Transport-Security"))
        http_lang = [c for c in resp_http.headers.getlist("Set-Cookie") if c.startswith("lang=")]
        self.assertTrue(http_lang)
        self.assertNotIn("; secure", http_lang[0].lower())

        resp_https = await client.get("/preferences?lang=ja", scheme="https")
        self.assertEqual(resp_https.status_code, 200)
        self.assertEqual(
            resp_https.headers.get("Strict-Transport-Security"),
            "max-age=31536000; includeSubDomains; preload",
        )
        https_lang = [c for c in resp_https.headers.getlist("Set-Cookie") if c.startswith("lang=")]
        self.assertTrue(https_lang)
        self.assertIn("; secure", https_lang[0].lower())


if __name__ == "__main__":
    unittest.main()
