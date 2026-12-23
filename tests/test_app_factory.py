# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
import unittest
from decimal import Decimal

from miku.core.app import PydanticCoreJSONProvider, _BodySizeLimitMiddleware, create_app
from miku.core.config import get_default_config
from quart import jsonify, request
from quart.sessions import SecureCookieSessionInterface


class TestAppFactory(unittest.TestCase):
    def test_default_app_creation(self):
        conf = get_default_config()
        app = create_app(conf)
        self.assertIsNotNone(app)
        self.assertEqual(app.name, "miku")
        self.assertIsInstance(app.json, PydanticCoreJSONProvider)
        self.assertIsInstance(app.session_interface, SecureCookieSessionInterface)
        self.assertTrue(len(app.secret_key) > 0)
        self.assertEqual(app.config["RESPONSE_TIMEOUT"], 10800)
        self.assertEqual(app.config["BODY_TIMEOUT"], 30)
        self.assertEqual(app.config["MAX_CONTENT_LENGTH"], 1 * 1024 * 1024)
        self.assertTrue(app.config["SESSION_COOKIE_HTTPONLY"])
        import os

        self.assertTrue(os.path.isdir(app.template_folder))
        self.assertTrue(os.path.isdir(app.static_folder))
        self.assertTrue(os.path.isdir(os.path.join(app.template_folder, "themes", "modern")))

    def test_custom_config_override(self):
        conf = get_default_config()
        conf["server"]["debug"] = True
        conf["server"]["secret_key"] = "test_custom_secret"
        conf["quart"]["CUSTOM_SETTING"] = "hello_world"

        app = create_app(conf)
        self.assertTrue(app.debug)
        self.assertEqual(app.secret_key, "test_custom_secret")
        self.assertEqual(app.config["CUSTOM_SETTING"], "hello_world")

    def test_session_cookie_secure_https(self):
        conf = get_default_config()
        conf["site"]["site_url"] = "https://example.com"
        app = create_app(conf)
        self.assertTrue(app.config["SESSION_COOKIE_SECURE"])

        conf["site"]["site_url"] = "http://example.com"
        app_http = create_app(conf)
        self.assertFalse(app_http.config["SESSION_COOKIE_SECURE"])


class TestSecurityHeaders(unittest.IsolatedAsyncioTestCase):
    async def test_csp_and_coop_headers(self):
        from miku.app import app

        client = app.test_client()
        resp = await client.get("/preferences")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Cross-Origin-Opener-Policy"), "same-origin")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
        csp = resp.headers.get("Content-Security-Policy", "")
        self.assertIn("connect-src 'self' blob:", csp)
        self.assertNotIn("wss:", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)

    async def test_chunked_multipart_exceeding_max_content_length_returns_413(self):
        from quart import request

        conf = get_default_config()
        conf["quart"] = {"MAX_CONTENT_LENGTH": 256}
        app = create_app(conf)

        @app.route("/upload", methods=["POST"])
        async def upload():
            await request.form
            return "ok"

        boundary = "----mikuBoundary"
        payload = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="big.bin"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n" + ("A" * 1024) + f"\r\n--{boundary}--\r\n"
        ).encode()

        chunks = [payload[i : i + 128] for i in range(0, len(payload), 128)]
        sent: list[dict] = []

        async def receive():
            if chunks:
                body = chunks.pop(0)
                return {"type": "http.request", "body": body, "more_body": bool(chunks)}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/upload",
            "raw_path": b"/upload",
            "query_string": b"",
            "headers": [
                (b"host", b"localhost"),
                (b"content-type", f"multipart/form-data; boundary={boundary}".encode()),
                (b"transfer-encoding", b"chunked"),
            ],
            "client": ("127.0.0.1", 12345),
            "server": ("localhost", 80),
        }

        await app.asgi_app(scope, receive, send)
        start = next(m for m in sent if m["type"] == "http.response.start")
        self.assertEqual(start["status"], 413)


class TestPydanticCoreJSONProvider(unittest.IsolatedAsyncioTestCase):
    async def test_jsonify_and_get_json_roundtrip(self):
        class HtmlBox:
            def __html__(self) -> str:
                return "<span>safe</span>"

        app = create_app(get_default_config())

        @app.route("/echo", methods=["POST"])
        async def echo():
            payload = await request.get_json()
            return jsonify(
                {
                    "received": payload,
                    "price": Decimal("12.34"),
                    "html": HtmlBox(),
                }
            )

        client = app.test_client()
        resp = await client.post("/echo", json={"title": "初音ミク", "count": 3})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, "application/json")
        data = await resp.get_json()
        self.assertEqual(
            data,
            {
                "received": {"title": "初音ミク", "count": 3},
                "price": "12.34",
                "html": "<span>safe</span>",
            },
        )

    async def test_get_json_malformed_handling(self):
        app = create_app(get_default_config())

        @app.route("/strict", methods=["POST"])
        async def strict_json():
            data = await request.get_json()
            return jsonify(data)

        @app.route("/silent", methods=["POST"])
        async def silent_json():
            data = await request.get_json(silent=True)
            return jsonify({"data": data})

        client = app.test_client()
        bad_resp = await client.post(
            "/strict",
            data=b"{not valid json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(bad_resp.status_code, 400)

        silent_resp = await client.post(
            "/silent",
            data=b"{not valid json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(silent_resp.status_code, 200)
        self.assertEqual(await silent_resp.get_json(), {"data": None})

    def test_dumps_ignores_jinja_sort_keys_kwarg(self):
        app = create_app(get_default_config())
        rendered = app.json.dumps({"b": 1, "a": 2}, sort_keys=True, indent=2)
        self.assertEqual(app.json.loads(rendered), {"a": 2, "b": 1})

    async def test_jsonify_serializes_nonfinite_floats_as_null(self):
        app = create_app(get_default_config())

        @app.route("/floats")
        async def floats():
            return jsonify(
                {
                    "pos_inf": float("inf"),
                    "neg_inf": float("-inf"),
                    "nan": float("nan"),
                    "finite": 1.5,
                }
            )

        client = app.test_client()
        resp = await client.get("/floats")
        self.assertEqual(resp.status_code, 200)
        raw = await resp.get_data(as_text=True)
        self.assertNotIn("Infinity", raw)
        self.assertNotIn("NaN", raw)
        self.assertEqual(
            await resp.get_json(),
            {"pos_inf": None, "neg_inf": None, "nan": None, "finite": 1.5},
        )


class TestBodySizeLimitMiddleware(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _make_scope(method: str, headers: list[tuple[bytes, bytes]] | None = None) -> dict:
        return {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": "/test",
            "raw_path": b"/test",
            "query_string": b"",
            "headers": headers if headers is not None else [(b"host", b"localhost")],
            "client": ("127.0.0.1", 12345),
            "server": ("localhost", 80),
        }

    async def _run_body_limit_case(
        self,
        app,
        method: str,
        headers: list[tuple[bytes, bytes]] | None,
        chunks: list[bytes],
    ) -> tuple[bool, bool, list[dict]]:
        captured: dict = {}

        async def inner(scope, receive, send):
            captured["receive"] = receive
            captured["send"] = send
            while True:
                msg = await receive()
                if not msg.get("more_body", False):
                    break

        middleware = _BodySizeLimitMiddleware(inner, app)
        remaining = list(chunks)
        sent: list[dict] = []

        async def receive():
            if remaining:
                body = remaining.pop(0)
                return {"type": "http.request", "body": body, "more_body": bool(remaining)}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await middleware(self._make_scope(method, headers), receive, send)
        return captured["receive"] is receive, captured["send"] is send, sent

    async def test_bodyless_methods_pass_original_receive_and_send(self):
        conf = get_default_config()
        conf["quart"] = {"MAX_CONTENT_LENGTH": 256}
        app = create_app(conf)

        for method in ("GET", "HEAD", "OPTIONS"):
            with self.subTest(method=method):
                orig_receive, orig_send, _ = await self._run_body_limit_case(app, method, None, [])
                self.assertTrue(orig_receive)
                self.assertTrue(orig_send)

    async def test_bodyless_method_with_oversized_content_length_returns_413(self):
        conf = get_default_config()
        conf["quart"] = {"MAX_CONTENT_LENGTH": 256}
        app = create_app(conf)
        called = False

        async def inner(scope, receive, send):
            nonlocal called
            called = True

        middleware = _BodySizeLimitMiddleware(inner, app)
        sent: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = self._make_scope("GET", [(b"host", b"localhost"), (b"content-length", b"512")])
        await middleware(scope, receive, send)
        self.assertFalse(called)
        start = next(m for m in sent if m["type"] == "http.response.start")
        self.assertEqual(start["status"], 413)

    async def test_bodyless_method_with_duplicate_content_length_returns_413(self):
        conf = get_default_config()
        conf["quart"] = {"MAX_CONTENT_LENGTH": 256}
        app = create_app(conf)
        called = False

        async def inner(scope, receive, send):
            nonlocal called
            called = True

        middleware = _BodySizeLimitMiddleware(inner, app)
        sent: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = self._make_scope(
            "GET",
            [(b"host", b"localhost"), (b"content-length", b"0"), (b"content-length", b"1024")],
        )
        await middleware(scope, receive, send)
        self.assertFalse(called)
        start = next(m for m in sent if m["type"] == "http.response.start")
        self.assertEqual(start["status"], 413)

    async def test_bodyless_method_with_content_length_or_chunked_enforces_limit(self):
        conf = get_default_config()
        conf["quart"] = {"MAX_CONTENT_LENGTH": 256}
        app = create_app(conf)

        cases = [
            ("small_content_length", [(b"host", b"localhost"), (b"content-length", b"0")]),
            ("malformed_content_length", [(b"host", b"localhost"), (b"content-length", b"not-a-number")]),
            ("chunked_transfer_encoding", [(b"host", b"localhost"), (b"transfer-encoding", b"chunked")]),
        ]

        for label, headers in cases:
            with self.subTest(case=label):
                orig_receive, orig_send, sent = await self._run_body_limit_case(
                    app, "GET", headers, [b"A" * 160, b"B" * 160]
                )
                self.assertFalse(orig_receive)
                self.assertFalse(orig_send)
                start = next(m for m in sent if m["type"] == "http.response.start")
                self.assertEqual(start["status"], 413)

    async def test_non_bodyless_method_without_headers_still_wraps_and_enforces_limit(self):
        conf = get_default_config()
        conf["quart"] = {"MAX_CONTENT_LENGTH": 256}
        app = create_app(conf)

        orig_receive, orig_send, sent = await self._run_body_limit_case(app, "POST", None, [b"A" * 200, b"B" * 200])
        self.assertFalse(orig_receive)
        self.assertFalse(orig_send)
        start = next(m for m in sent if m["type"] == "http.response.start")
        self.assertEqual(start["status"], 413)


if __name__ == "__main__":
    unittest.main()
