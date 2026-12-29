# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import builtins
import gzip
import http.server
import json
import os
import socket
import sys
import threading
import time
import unittest
import zlib
from collections.abc import Callable
from compression import zstd
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import brotli
import miku.api as bili_api
from curl_cffi import CurlOpt
from curl_cffi.requests import AsyncSession
from curl_cffi.requests import exceptions as curl_exceptions
from miku.api import client as bili_client
from miku.api import comment, live, search
from miku.api import video as video_module
from miku.api.credential import Credential
from miku.api.exceptions import CookiesRefreshException, NetworkException, ResponseCodeException
from miku.api.video import Video
from miku.api.wbi import _WBI_FALLBACK_TTL
from miku.core.fingerprints import FIXED_CHROME_UA, get_browser_headers
from miku.services.credential import apply_cdn_cred_headers, is_cred_active


class _CaseInsensitiveHeaders(dict):
    """Minimal case-insensitive header mapping matching curl_cffi Response.headers."""

    def __init__(self, initial=None):
        super().__init__()
        if initial:
            for k, v in dict(initial).items():
                self[k] = v

    def __setitem__(self, key, value):
        super().__setitem__(key.lower(), value)

    def get(self, key, default=None):
        return super().get(key.lower(), default)

    def __contains__(self, key):
        return super().__contains__(key.lower()) if isinstance(key, str) else False


class _FakeResponse:
    """Lightweight response object matching curl_cffi Response attributes."""

    def __init__(
        self,
        status_code: int = 200,
        *,
        json_data=None,
        text: str | None = None,
        content: bytes | None = None,
        headers=None,
        cookies: dict[str, str] | None = None,
    ):
        self.status_code = status_code
        self.headers = _CaseInsensitiveHeaders(headers)
        self.cookies = dict(cookies or {})
        self._json_data = json_data
        if content is not None:
            self.content = content
            self.text = text if text is not None else content.decode("utf-8", errors="replace")
        elif json_data is not None:
            raw = json.dumps(json_data)
            self.text = raw if text is None else text
            self.content = self.text.encode("utf-8")
        else:
            self.text = text or ""
            self.content = self.text.encode("utf-8")

    def json(self):
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.text)


class _FakeAsyncSession:
    """Minimal AsyncSession double accepting curl_cffi request keyword args."""

    def __init__(self, handler: Callable):
        self._handler = handler
        self._closed = False

    async def request(
        self,
        method: str,
        url: str,
        *,
        params=None,
        data=None,
        json=None,
        headers=None,
        quote=True,
        timeout=None,
        **kwargs,
    ):
        return self._handler(
            method=method,
            url=url,
            params=params,
            data=data,
            json=json,
            headers=headers,
            quote=quote,
            timeout=timeout,
        )

    async def get(self, url: str, *, params=None, headers=None, **kwargs):
        return await self.request("GET", url, params=params, headers=headers, **kwargs)

    async def post(self, url: str, *, params=None, data=None, json=None, headers=None, **kwargs):
        return await self.request("POST", url, params=params, data=data, json=json, headers=headers, **kwargs)

    async def close(self):
        self._closed = True


class _LoopbackHttpServer:
    """Local loopback HTTP/1.1 test server recording wire paths, headers, and bodies."""

    def __init__(
        self, handler: Callable[[str, str, list[tuple[str, str]], bytes], tuple[int, list[tuple[str, str]], bytes]]
    ):
        self._handler = handler
        outer = self

        class _RequestHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def _handle(self):
                def _sanitize_header_name(name):
                    return str(name).replace("\r", "").replace("\n", "").replace(":", "")

                def _sanitize_header_value(value):
                    return str(value).replace("\r", "").replace("\n", "")

                length = int(self.headers.get("Content-Length") or "0")
                body = self.rfile.read(length) if length > 0 else b""
                req_headers = list(self.headers.items())
                status, resp_headers, resp_body = outer._handler(self.command, self.path, req_headers, body)
                try:
                    self.send_response(status)
                    has_len = any(_sanitize_header_name(k).lower() == "content-length" for k, _ in resp_headers)
                    for k, v in resp_headers:
                        self.send_header(_sanitize_header_name(k), _sanitize_header_value(v))
                    if not has_len:
                        self.send_header("Content-Length", str(len(resp_body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if resp_body:
                        self.wfile.write(resp_body)
                except OSError:
                    pass

            def do_GET(self):
                self._handle()

            def do_POST(self):
                self._handle()

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RequestHandler)
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


class TestPerLoopClientRegistry(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await bili_client.close_bili_client()

    async def test_per_loop_clients_and_closed_loop_pruning(self):
        c1 = await bili_client.get_bili_client()
        self.assertIsInstance(c1, AsyncSession)
        c1_again = await bili_client.get_bili_client()
        self.assertIs(c1, c1_again)

        def run_in_second_loop():
            async def inner():
                c2 = await bili_client.get_bili_client()
                self.assertIsInstance(c2, AsyncSession)
                self.assertIsNot(c2, c1)
                return c2

            lp = asyncio.new_event_loop()
            try:
                c2 = lp.run_until_complete(inner())
                return c2, lp
            finally:
                lp.close()

        c2, lp2 = await asyncio.to_thread(run_in_second_loop)
        self.assertTrue(lp2.is_closed())
        self.assertIsNot(c2, c1)

        c1_third = await bili_client.get_bili_client()
        self.assertIs(c1_third, c1)
        with bili_client._registry_lock:
            self.assertNotIn(lp2, bili_client._loop_clients)

        await bili_api.close_bili_client()
        self.assertTrue(bili_client._is_client_closed(c1))
        with bili_client._registry_lock:
            self.assertNotIn(asyncio.get_running_loop(), bili_client._loop_clients)
        await bili_api.close_bili_client()

    async def test_proxy_change_recreates_session_and_closes_previous(self):
        prev_proxy = bili_client.request_settings.get_proxy()
        try:
            bili_client.request_settings.set_proxy("")
            c1 = await bili_client.get_bili_client()
            self.assertIsInstance(c1, AsyncSession)

            bili_client.request_settings.set_proxy("http://127.0.0.1:18080")
            c2 = await bili_client.get_bili_client()
            self.assertIsInstance(c2, AsyncSession)
            self.assertIsNot(c2, c1)
            self.assertTrue(bili_client._is_client_closed(c1))
            self.assertFalse(bili_client._is_client_closed(c2))
            with bili_client._registry_lock:
                entry = bili_client._loop_clients.get(asyncio.get_running_loop())
            self.assertIsNotNone(entry)
            self.assertEqual(entry.proxy, "http://127.0.0.1:18080")

            bili_client.request_settings.set_proxy("")
            c3 = await bili_client.get_bili_client()
            self.assertIsNot(c3, c2)
            self.assertTrue(bili_client._is_client_closed(c2))
        finally:
            bili_client.request_settings.set_proxy(prev_proxy)
            await bili_client.close_bili_client()

    async def test_trust_env_false_ignores_env_proxy(self):
        seen_paths: list[str] = []

        def handler(method, path, headers, body):
            seen_paths.append(path)
            return 200, [("Content-Type", "application/json")], b'{"code": 0, "data": {"direct": true}}'

        with (
            _LoopbackHttpServer(handler) as srv,
            patch.dict(
                os.environ,
                {
                    "HTTP_PROXY": "http://127.0.0.1:1",
                    "http_proxy": "http://127.0.0.1:1",
                    "ALL_PROXY": "http://127.0.0.1:1",
                },
            ),
        ):
            res = await bili_client.Api(f"{srv.base_url}/env-check", "GET", send_cookies=False).result

        self.assertEqual(res, {"direct": True})
        self.assertEqual(seen_paths, ["/env-check"])

    async def test_discard_cookies_keeps_resp_cookies_intact_without_leaking(self):
        seen_cookie_headers: list[str | None] = []
        call_count = 0

        def handler(method, path, headers, body):
            nonlocal call_count
            call_count += 1
            cookie_val = next((v for k, v in headers if k.lower() == "cookie"), None)
            seen_cookie_headers.append(cookie_val)
            if call_count == 1:
                return (
                    200,
                    [
                        ("Content-Type", "application/json"),
                        ("Set-Cookie", "SESSDATA=secret; Path=/"),
                        ("Set-Cookie", "bili_jct=csrf123; Path=/"),
                    ],
                    b'{"code": 0}',
                )
            return 200, [("Content-Type", "application/json")], b'{"code": 0}'

        with _LoopbackHttpServer(handler) as srv:
            client = await bili_client.get_bili_client()
            resp = await client.get(f"{srv.base_url}/cookie-first")
            self.assertEqual(resp.cookies.get("SESSDATA"), "secret")
            self.assertEqual(resp.cookies.get("bili_jct"), "csrf123")
            self.assertEqual(len(client.cookies), 0)

            await client.get(f"{srv.base_url}/cookie-second")
            self.assertEqual(seen_cookie_headers, [None, None])
            await bili_client.close_bili_client()


class TestApiRequestBehavior(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bili_client.recalculate_wbi()
        bili_client.refresh_bili_ticket()

    async def asyncTearDown(self):
        bili_client.recalculate_wbi()
        bili_client.refresh_bili_ticket()
        await bili_client.close_bili_client()

    async def test_json_body_single_encoded(self):
        captured_bodies: list[bytes] = []
        captured_ctypes: list[str | None] = []

        def handler(method, path, headers, body):
            captured_bodies.append(body)
            captured_ctypes.append(next((v for k, v in headers if k.lower() == "content-type"), None))
            return 200, [("Content-Type", "application/json")], b'{"code": 0, "data": {"ok": true}}'

        with (
            _LoopbackHttpServer(handler) as srv,
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
        ):
            res = await bili_client.Api(
                f"{srv.base_url}/x/test",
                "POST",
                data={"hello": "world", "count": 2},
                no_csrf=True,
                json_body=True,
            ).result
        self.assertEqual(res, {"ok": True})
        self.assertIn("application/json", (captured_ctypes[0] or "").lower())
        parsed = json.loads(captured_bodies[0].decode("utf-8"))
        self.assertIsInstance(parsed, dict)
        self.assertEqual(parsed, {"hello": "world", "count": 2})

    async def test_wbi_wire_percent20_and_url_query_folding(self):
        raw_paths: list[str] = []

        def handler(method, path, headers, body):
            raw_paths.append(path)
            return 200, [("Content-Type", "application/json")], b'{"code": 0, "data": {"items": []}}'

        with (
            _LoopbackHttpServer(handler) as srv,
            patch.object(bili_client, "get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
            patch("miku.api.wbi.time.time", return_value=1700000000),
        ):
            res = await (
                bili_client.Api(
                    f"{srv.base_url}/x/web-interface/wbi/search/type?existing=hello%20there",
                    "GET",
                    wbi=True,
                    curl=True,
                    send_cookies=False,
                )
                .update_params(keyword="miku !'()* live")
                .result
            )
        self.assertEqual(res, {"items": []})
        raw_query = raw_paths[0].split("?", 1)[1]
        self.assertIn("existing=hello%20there", raw_query)
        self.assertIn("keyword=miku%20%20live", raw_query)
        self.assertIn("w_rid=", raw_query)
        self.assertNotIn("+", raw_query)

    async def test_real_async_session_header_order_and_no_unwanted_defaults(self):
        captured_headers: list[list[tuple[str, str]]] = []

        def handler(method, path, headers, body):
            captured_headers.append(headers)
            return 200, [("Content-Type", "application/json")], b'{"code": 0, "data": {"ok": true}}'

        with (
            _LoopbackHttpServer(handler) as srv,
            patch.object(
                bili_client,
                "_get_anonymous_cookies",
                AsyncMock(return_value={"buvid3": "anon_b3", "bili_ticket": "should_not_leak"}),
            ),
        ):
            res_web = await bili_client.Api(
                f"{srv.base_url}/x/player/wbi/playurl",
                "GET",
                wbi=False,
                curl=False,
            ).result
            custom = get_browser_headers(origin="https://space.bilibili.com", referer="https://space.bilibili.com/1")
            custom["Cookie"] = "DedeUserID=1"
            res_curl = await bili_client.Api(
                f"{srv.base_url}/x/space/wbi/acc/info",
                "GET",
                headers=custom,
                curl=True,
            ).result

        self.assertEqual(res_web, {"ok": True})
        self.assertEqual(res_curl, {"ok": True})

        for hdrs in captured_headers:
            for k, v in hdrs:
                if k.lower() == "connection":
                    self.assertNotIn("keep-alive", v.lower())
            ua = next((v for k, v in hdrs if k.lower() == "user-agent"), "")
            self.assertEqual(ua, FIXED_CHROME_UA)
            ae = next((v for k, v in hdrs if k.lower() == "accept-encoding"), "")
            self.assertEqual(ae, "gzip, deflate, br, zstd")

        web_names = [k.lower() for k, _ in captured_headers[0]]
        self.assertIn("x-bili-device-req-json", web_names)
        self.assertLess(web_names.index("user-agent"), web_names.index("accept"))
        self.assertLess(web_names.index("accept"), web_names.index("referer"))
        self.assertLess(web_names.index("referer"), web_names.index("accept-encoding"))
        self.assertLess(web_names.index("accept-encoding"), web_names.index("cookie"))
        self.assertLess(web_names.index("cookie"), web_names.index("x-bili-device-req-json"))

        web_cookie = next(v for k, v in captured_headers[0] if k.lower() == "cookie")
        self.assertIn("buvid3=anon_b3", web_cookie)
        self.assertNotIn("bili_ticket", web_cookie)

        curl_names = [k.lower() for k, _ in captured_headers[1]]
        self.assertNotIn("x-bili-device-req-json", curl_names)
        self.assertLess(curl_names.index("sec-ch-ua"), curl_names.index("user-agent"))
        self.assertLess(curl_names.index("user-agent"), curl_names.index("accept"))
        self.assertLess(curl_names.index("accept"), curl_names.index("referer"))
        self.assertLess(curl_names.index("referer"), curl_names.index("accept-encoding"))

    async def test_real_async_session_timeout_raises_curl_timeout(self):
        release = threading.Event()

        def slow_handler(method, path, headers, body):
            release.wait(timeout=2.0)
            return 200, [("Content-Type", "application/json")], b'{"code": 0}'

        try:
            with _LoopbackHttpServer(slow_handler) as srv:
                with self.assertRaises(curl_exceptions.Timeout):
                    await bili_client.Api(
                        f"{srv.base_url}/slow",
                        "GET",
                        send_cookies=False,
                        timeout=0.1,
                        retries=0,
                    ).result
        finally:
            release.set()

    async def test_wbi_signing_failure_fails_loudly(self):
        mock_client = MagicMock()
        mock_client.request = AsyncMock()
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=mock_client)),
            patch.object(bili_client, "get_wbi_mixin_key", AsyncMock(return_value="")),
        ):
            with self.assertRaises(ValueError):
                await bili_client.Api("https://api.bilibili.com/x/test", "GET", wbi=True).result
        mock_client.request.assert_not_awaited()

    async def test_wbi_fallback_ttl_and_status_checks(self):
        def handler(method, path, headers, body):
            if path.startswith("/nav"):
                return 502, [("Content-Type", "text/plain")], b"bad gateway"
            if path.startswith("/ticket"):
                return 412, [("Content-Type", "text/plain")], b"banned"
            return 404, [], b""

        with (
            _LoopbackHttpServer(handler) as srv,
            patch.object(bili_client, "_NAV_URL", f"{srv.base_url}/nav"),
            patch.object(bili_client, "_TICKET_URL", f"{srv.base_url}/ticket"),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch("miku.api.client.time.time", return_value=1000.0),
        ):
            with self.assertRaises(NetworkException) as ctx:
                await bili_client._get_mixin_key()
            self.assertEqual(ctx.exception.code, 502)

            key = await bili_client.get_wbi_mixin_key()
            self.assertEqual(len(key), 32)
            self.assertEqual(getattr(bili_client, "__wbi_mixin_key_expires"), 1000.0 + _WBI_FALLBACK_TTL)

            with self.assertRaises(NetworkException) as ticket_ctx:
                await bili_client._get_bili_ticket()
            self.assertEqual(ticket_ctx.exception.code, 412)

    async def test_get_bili_ticket_uses_single_timestamp_across_second_boundary(self):
        captured_params: list[dict[str, str]] = []

        def handler(*, params=None, **kwargs):
            captured_params.append(dict(params or {}))
            return _FakeResponse(
                200,
                json_data={
                    "code": 0,
                    "message": "",
                    "data": {"ticket": "jwt_ticket_1", "created_at": 1700000000, "ttl": 259200},
                },
            )

        fake_client = _FakeAsyncSession(handler)
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch("miku.api.client.time.time", side_effect=[1700000000.99, 1700000001.01]),
        ):
            ticket, expires_ts = await bili_client._get_bili_ticket()

        self.assertEqual(ticket, "jwt_ticket_1")
        self.assertEqual(expires_ts, 1700000000 + 259200)
        self.assertIsInstance(expires_ts, int)
        self.assertEqual(len(captured_params), 1)
        params = captured_params[0]
        self.assertEqual(params["context[ts]"], "1700000000")
        self.assertEqual(params["hexsign"], bili_client._hmac_sha256("XgwSnGZ1p", "ts1700000000"))

    async def test_get_bili_ticket_validates_response_code_and_payload(self):
        cases = [
            (
                "code_-400",
                _FakeResponse(200, json_data={"code": -400, "message": "invalid sign", "ttl": 1}),
                ResponseCodeException,
                -400,
            ),
            (
                "missing_code",
                _FakeResponse(200, json_data={"data": {"ticket": "abc", "ttl": 60}}),
                ResponseCodeException,
                -1,
            ),
            (
                "bool_code",
                _FakeResponse(200, json_data={"code": False, "data": {"ticket": "abc", "ttl": 60}}),
                ResponseCodeException,
                -1,
            ),
            (
                "non_dict_root",
                _FakeResponse(200, json_data=["unexpected"]),
                ResponseCodeException,
                -1,
            ),
            (
                "non_dict_data",
                _FakeResponse(200, json_data={"code": 0, "data": "not-a-dict"}),
                ResponseCodeException,
                -1,
            ),
            (
                "empty_ticket",
                _FakeResponse(200, json_data={"code": 0, "data": {"ticket": "", "ttl": 60}}),
                ResponseCodeException,
                -1,
            ),
            (
                "missing_ticket",
                _FakeResponse(200, json_data={"code": 0, "data": {"ttl": 60}}),
                ResponseCodeException,
                -1,
            ),
            (
                "non_json_body",
                _FakeResponse(200, text="<html>not json</html>"),
                NetworkException,
                200,
            ),
        ]

        for label, resp, expected_exc, expected_code in cases:
            with self.subTest(case=label):
                fake_client = _FakeAsyncSession(lambda _resp=resp, **kwargs: _resp)
                with (
                    patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
                    patch("miku.api.client.time.time", return_value=1700000000.0),
                ):
                    with self.assertRaises(expected_exc) as ctx:
                        await bili_client._get_bili_ticket()
                self.assertEqual(ctx.exception.code, expected_code)

    async def test_get_bili_ticket_honors_upstream_ttl_and_caches_integer_expiry(self):
        call_count = 0

        def handler(**kwargs):
            nonlocal call_count
            call_count += 1
            return _FakeResponse(
                200,
                json_data={
                    "code": 0,
                    "data": {"ticket": f"ticket_{call_count}", "ttl": 3600},
                },
            )

        fake_client = _FakeAsyncSession(handler)
        with patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)):
            with patch("miku.api.client.time.time", return_value=1700000000.0):
                ticket1, expires1 = await bili_client.get_bili_ticket()
            self.assertEqual(ticket1, "ticket_1")
            self.assertEqual(expires1, 1700003600)
            self.assertIsInstance(expires1, int)
            self.assertEqual(call_count, 1)

            with patch("miku.api.client.time.time", return_value=1700001800.0):
                ticket2, expires2 = await bili_client.get_bili_ticket()
            self.assertEqual(ticket2, "ticket_1")
            self.assertEqual(expires2, 1700003600)
            self.assertIsInstance(expires2, int)
            self.assertEqual(call_count, 1)

            with patch("miku.api.client.time.time", return_value=1700003601.0):
                ticket3, expires3 = await bili_client.get_bili_ticket()
            self.assertEqual(ticket3, "ticket_2")
            self.assertEqual(expires3, 1700007201)
            self.assertIsInstance(expires3, int)
            self.assertEqual(call_count, 2)

    async def test_get_bili_ticket_invalid_ttl_falls_back_to_default(self):
        invalid_ttls = [None, True, False, 0, -10, "-5", "not-a-number", [], {}]

        for raw_ttl in invalid_ttls:
            with self.subTest(ttl=raw_ttl):
                bili_client.refresh_bili_ticket()
                data = {"ticket": "fallback_ticket"}
                if raw_ttl is not None:
                    data["ttl"] = raw_ttl
                fake_client = _FakeAsyncSession(
                    lambda _data=data, **kwargs: _FakeResponse(200, json_data={"code": 0, "data": _data})
                )
                with (
                    patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
                    patch("miku.api.client.time.time", return_value=1700000000.0),
                ):
                    ticket, expires_ts = await bili_client.get_bili_ticket()
                self.assertEqual(ticket, "fallback_ticket")
                self.assertEqual(expires_ts, 1700000000 + 259200)
                self.assertIsInstance(expires_ts, int)

    async def test_get_mixin_key_fetches_anon_cookies_when_cred_empty(self):
        seen_cookie_headers: list[str | None] = []

        def handler(method, path, headers, body):
            seen_cookie_headers.append(next((v for k, v in headers if k.lower() == "cookie"), None))
            payload = {
                "code": 0,
                "data": {
                    "wbi_img": {
                        "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084481368485c8e428b3d1f3db9ed.png",
                        "sub_url": "https://i0.hdslb.com/bfs/wbi/411145e16d424f39af363d595240d7e3.png",
                    }
                },
            }
            return 200, [("Content-Type", "application/json")], json.dumps(payload).encode("utf-8")

        anon_mock = AsyncMock(return_value={"buvid3": "anon_b3", "bili_ticket": "blocked"})
        with (
            _LoopbackHttpServer(handler) as srv,
            patch.object(bili_client, "_NAV_URL", f"{srv.base_url}/nav"),
            patch.object(bili_client, "_get_anonymous_cookies", anon_mock),
        ):
            key = await bili_client._get_mixin_key(Credential())
        self.assertEqual(len(key), 32)
        anon_mock.assert_awaited_once()
        self.assertIn("buvid3=anon_b3", seen_cookie_headers[0] or "")
        self.assertNotIn("bili_ticket", seen_cookie_headers[0] or "")

    async def test_bili_ticket_never_stored_or_sent_as_web_cookie(self):
        cred = Credential(
            sessdata="s1",
            buvid3="b3",
            bili_ticket="should_not_store",
            bili_ticket_expires="999999",
        )
        cookies = cred.get_cookies()
        self.assertNotIn("bili_ticket", cookies)
        self.assertNotIn("bili_ticket_expires", cookies)

        cred2 = Credential(sessdata="s1", bili_ticket="nope", bili_ticket_expires="123")
        self.assertNotIn("bili_ticket", cred2.get_cookies())

        seen_cookies: list[str] = []

        def loopback_handler(method, path, headers, body):
            seen_cookies.append(next((v for k, v in headers if k.lower() == "cookie"), ""))
            return 200, [("Content-Type", "application/json")], b'{"code": 0, "data": {}}'

        def fake_video_handler(*, headers=None, **kwargs):
            seen_cookies.append((headers or {}).get("Cookie", (headers or {}).get("cookie", "")))
            return _FakeResponse(200, json_data={"code": 0, "data": {}})

        fake_video_client = _FakeAsyncSession(fake_video_handler)
        anon_cookies = AsyncMock(return_value={"buvid3": "b3", "bili_ticket": "leak"})
        with (
            _LoopbackHttpServer(loopback_handler) as srv,
            patch.object(bili_client, "_get_anonymous_cookies", anon_cookies),
            patch.object(video_module, "get_bili_client", AsyncMock(return_value=fake_video_client)),
            patch.object(video_module, "_get_anonymous_cookies", anon_cookies),
        ):
            await bili_client.Api(
                f"{srv.base_url}/x/test",
                "GET",
                headers={"Cookie": "bili_ticket=hdr_leak; foo=bar"},
                credential=cred,
                use_credential=True,
            ).result
            await Video(bvid="BV17x411w7KC", credential=cred).get_danmaku_xml(cid=12345)
        self.assertEqual(len(seen_cookies), 2)
        for hdr in seen_cookies:
            self.assertNotIn("bili_ticket", hdr)
        self.assertIn("foo=bar", seen_cookies[0])
        self.assertIn("SESSDATA=s1", seen_cookies[0])
        self.assertNotIn("SESSDATA=s1", seen_cookies[1])
        self.assertIn("buvid3=b3", seen_cookies[1])

    async def test_search_live_comment_raise_network_exception_412(self):
        seen_cookies: list[str | None] = []

        def handler(*, headers=None, **kwargs):
            hdrs = headers or {}
            seen_cookies.append(hdrs.get("Cookie", hdrs.get("cookie")))
            return _FakeResponse(412, text="Precondition Failed")

        fake_client = _FakeAsyncSession(handler)
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
        ):
            with self.assertRaises(NetworkException) as ctx1:
                await search.search_by_type("miku", search_type=search.SearchObjectType.VIDEO)
            self.assertEqual(ctx1.exception.code, 412)

            with self.assertRaises(NetworkException) as ctx2:
                await live.LiveRoom(12345).get_room_info()
            self.assertEqual(ctx2.exception.code, 412)

            self.addCleanup(comment.reset_risk_cooldowns)
            with self.assertRaises(NetworkException) as ctx3:
                await comment.get_comments(170001, comment.CommentResourceType.VIDEO)
            self.assertEqual(ctx3.exception.code, 412)

        self.assertTrue(all(c is None for c in seen_cookies))

    async def test_get_retries_once_on_transient_transport_errors(self):
        for exc_cls in (curl_exceptions.Timeout, curl_exceptions.ConnectionError):
            with self.subTest(exc=exc_cls.__name__):
                calls = 0

                def handler(exc_cls=exc_cls, **kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        raise exc_cls("transient failure")
                    return _FakeResponse(200, json_data={"code": 0, "data": {"recovered": True}})

                fake_client = _FakeAsyncSession(handler)
                sleep_mock = AsyncMock()
                with (
                    patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
                    patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
                    patch.object(bili_client.asyncio, "sleep", sleep_mock),
                ):
                    res = await bili_client.Api("https://api.bilibili.com/x/web-interface/view", "GET").result

                self.assertEqual(res, {"recovered": True})
                self.assertEqual(calls, 2)
                sleep_mock.assert_awaited_once()

    async def test_get_raises_after_exhausting_transient_retries(self):
        calls = 0

        def handler(**kwargs):
            nonlocal calls
            calls += 1
            raise curl_exceptions.Timeout("still timed out")

        fake_client = _FakeAsyncSession(handler)
        sleep_mock = AsyncMock()
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(bili_client.asyncio, "sleep", sleep_mock),
        ):
            with self.assertRaises(curl_exceptions.Timeout):
                await bili_client.Api("https://api.bilibili.com/x/web-interface/view", "GET").result

        self.assertEqual(calls, 2)
        sleep_mock.assert_awaited_once()

    async def test_post_does_not_retry_on_transient_transport_errors(self):
        for exc_cls in (curl_exceptions.Timeout, curl_exceptions.ConnectionError):
            with self.subTest(exc=exc_cls.__name__):
                calls = 0

                def handler(exc_cls=exc_cls, **kwargs):
                    nonlocal calls
                    calls += 1
                    raise exc_cls("post failure")

                fake_client = _FakeAsyncSession(handler)
                sleep_mock = AsyncMock()
                with (
                    patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
                    patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
                    patch.object(bili_client.asyncio, "sleep", sleep_mock),
                ):
                    with self.assertRaises(exc_cls):
                        await bili_client.Api(
                            "https://api.bilibili.com/x/test",
                            "POST",
                            no_csrf=True,
                        ).result

                self.assertEqual(calls, 1)
                sleep_mock.assert_not_awaited()

    async def test_http_risk_control_and_non_403_response_code_do_not_retry(self):
        for status in (412, 429):
            with self.subTest(status=status):
                calls = 0

                def handler(status=status, **kwargs):
                    nonlocal calls
                    calls += 1
                    return _FakeResponse(status, text="risk control")

                fake_client = _FakeAsyncSession(handler)
                sleep_mock = AsyncMock()
                with (
                    patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
                    patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
                    patch.object(bili_client.asyncio, "sleep", sleep_mock),
                ):
                    with self.assertRaises(NetworkException) as ctx:
                        await bili_client.Api("https://api.bilibili.com/x/test", "GET").result

                self.assertEqual(ctx.exception.code, status)
                self.assertEqual(calls, 1)
                sleep_mock.assert_not_awaited()

        code_calls = 0

        def code_handler(**kwargs):
            nonlocal code_calls
            code_calls += 1
            return _FakeResponse(200, json_data={"code": -404, "message": "not found"})

        fake_client = _FakeAsyncSession(code_handler)
        sleep_mock = AsyncMock()
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(bili_client.asyncio, "sleep", sleep_mock),
        ):
            with self.assertRaises(ResponseCodeException) as ctx:
                await bili_client.Api("https://api.bilibili.com/x/test", "GET").result

        self.assertEqual(ctx.exception.code, -404)
        self.assertEqual(code_calls, 1)
        sleep_mock.assert_not_awaited()


class TestCredentialRefresh(unittest.IsolatedAsyncioTestCase):
    async def test_missing_pycryptodome_raises_cookies_refresh_exception(self):
        cred = Credential(sessdata="orig_sess", bili_jct="orig_jct", dedeuserid="42", ac_time_value="orig_ac")
        orig_import = builtins.__import__

        def blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name.startswith("Crypto"):
                raise ImportError("No module named 'Crypto'")
            return orig_import(name, globals, locals, fromlist, level)

        with (
            patch.dict(
                sys.modules, {"Crypto": None, "Crypto.Cipher": None, "Crypto.Hash": None, "Crypto.PublicKey": None}
            ),
            patch("builtins.__import__", side_effect=blocked_import),
        ):
            with self.assertRaises(CookiesRefreshException):
                await cred.refresh()

        self.assertEqual(cred.sessdata, "orig_sess")
        self.assertEqual(cred.bili_jct, "orig_jct")
        self.assertEqual(cred.dedeuserid, "42")
        self.assertEqual(cred.ac_time_value, "orig_ac")

    async def test_step3_failure_leaves_credential_unchanged(self, outcome="rejected"):
        cred = Credential(
            sessdata="orig_sess",
            bili_jct="orig_jct",
            buvid3="orig_b3",
            buvid4="orig_b4",
            dedeuserid="42",
            ac_time_value="orig_ac",
        )

        fake_crypto_publickey = SimpleNamespace(RSA=SimpleNamespace(importKey=lambda key: object()))
        fake_crypto_cipher = SimpleNamespace(
            PKCS1_OAEP=SimpleNamespace(new=lambda rsa, sha: SimpleNamespace(encrypt=lambda b: b"cipher"))
        )
        fake_crypto_hash = SimpleNamespace(SHA256=object())

        def handler(*, url, **kwargs):
            if "/correspond/1/" in url:
                return _FakeResponse(200, text='<div id="1-name">csrf_tok</div>')
            if url.endswith("/cookie/refresh"):
                return _FakeResponse(
                    200,
                    cookies={"SESSDATA": "new_sess", "bili_jct": "new_jct", "DedeUserID": "99"},
                    json_data={"code": 0, "data": {"refresh_token": "new_ac"}},
                )
            if url.endswith("/confirm/refresh"):
                if outcome == "transport":
                    raise curl_exceptions.ConnectionError("connection lost")
                if outcome == "http":
                    return _FakeResponse(502)
                if outcome == "json":
                    return _FakeResponse(200, text="invalid")
                if outcome == "missing":
                    return _FakeResponse(200, json_data={})
                return _FakeResponse(200, json_data={"code": -101, "message": "confirm failed"})
            raise AssertionError(f"Unexpected URL: {url}")

        mock_client = _FakeAsyncSession(handler)
        with (
            patch.dict(
                sys.modules,
                {
                    "Crypto": SimpleNamespace(),
                    "Crypto.PublicKey": fake_crypto_publickey,
                    "Crypto.Cipher": fake_crypto_cipher,
                    "Crypto.Hash": fake_crypto_hash,
                },
            ),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=mock_client)),
        ):
            with self.assertRaises(CookiesRefreshException) as caught:
                await cred.refresh()
            if outcome != "rejected":
                self.assertEqual(caught.exception.credential.sessdata, "new_sess")
                self.assertEqual(caught.exception.credential.ac_time_value, "new_ac")

        # Must remain completely unchanged after Step 3 failure.
        self.assertEqual(cred.sessdata, "orig_sess")
        self.assertEqual(cred.bili_jct, "orig_jct")
        self.assertEqual(cred.dedeuserid, "42")
        self.assertEqual(cred.ac_time_value, "orig_ac")

    async def test_unknown_confirmation_retains_candidate(self):
        for outcome in ("transport", "http", "json", "missing"):
            with self.subTest(outcome=outcome):
                await self.test_step3_failure_leaves_credential_unchanged(outcome)

    async def test_check_refresh_status_and_code_checks(self):
        cred = Credential(sessdata="s1")

        mock_client = _FakeAsyncSession(
            lambda **kwargs: _FakeResponse(200, json_data={"code": -101, "message": "not logged in"})
        )
        with patch.object(bili_client, "get_bili_client", AsyncMock(return_value=mock_client)):
            with self.assertRaises(ResponseCodeException) as ctx:
                await cred.check_refresh()
            self.assertEqual(ctx.exception.code, -101)

    def test_response_code_exception_str_is_single_line(self):
        raw = {"code": -404, "message": "啥都木有", "ttl": 1}
        exc = ResponseCodeException(-404, "啥都木有", raw)
        text = str(exc)
        self.assertEqual(text, "API returned error code: -404, message: 啥都木有")
        self.assertEqual(exc.raw, raw)

        multiline = ResponseCodeException(-400, "line one\r\nline two\nline three", raw)
        self.assertNotIn("\n", str(multiline))
        self.assertNotIn("\r", str(multiline))
        self.assertEqual(str(multiline), "API returned error code: -400, message: line one line two line three")
        self.assertEqual(multiline.msg, "line one\r\nline two\nline three")


class TestCredentialHelpers(unittest.TestCase):
    def test_credential_helpers_ticket_isolation_and_use_cred_guard(self):
        cred = Credential(
            sessdata="sess%20val",
            bili_jct="jct_val",
            buvid3="b3_val",
            buvid4="b4_val",
            dedeuserid="12345",
            ac_time_value="ac_val",
            bili_ticket="leak_ticket",
            bili_ticket_expires="9999999999",
        )
        disabled_conf = {"credential": {"use_cred": False}}
        enabled_conf = {"credential": {"use_cred": True}}

        self.assertFalse(is_cred_active(None, conf=enabled_conf))
        self.assertFalse(is_cred_active(cred, conf=disabled_conf))
        self.assertTrue(is_cred_active(cred, conf=enabled_conf))

        headers = {"User-Agent": "Chrome", "cookie": "stale=1", "Cookie": "SESSDATA=old"}
        apply_cdn_cred_headers(headers, cred, ticket="jwt_ticket", conf=enabled_conf)
        self.assertEqual(headers["x-bili-ticket"], "jwt_ticket")
        self.assertEqual(headers["buvid"], "b3_val")
        self.assertEqual(headers["buvid4"], "b4_val")
        self.assertNotIn("cookie", headers)
        self.assertNotIn("Cookie", headers)

        inactive_headers = {"User-Agent": "Chrome", "cookie": "stale=1", "Cookie": "SESSDATA=old"}
        apply_cdn_cred_headers(inactive_headers, cred, ticket="jwt_ticket", conf=disabled_conf)
        self.assertEqual(inactive_headers["x-bili-ticket"], "jwt_ticket")
        self.assertNotIn("cookie", inactive_headers)
        self.assertNotIn("Cookie", inactive_headers)
        self.assertNotIn("buvid", inactive_headers)
        self.assertNotIn("buvid4", inactive_headers)

    def test_init_credentials_requires_explicit_use_cred_and_does_not_mutate_config(self):
        from miku.services.credential import init_credentials

        conf = {
            "credential": {
                "use_cred": False,
                "sessdata": "secret_sess",
                "bili_jct": "jct",
                "buvid3": "b3",
                "dedeuserid": "42",
                "ac_time_value": "",
            }
        }
        cred = init_credentials(conf)
        self.assertIsNone(cred)
        self.assertIs(conf["credential"]["use_cred"], False)

        conf_enabled = {
            "credential": {
                "use_cred": True,
                "sessdata": "secret_sess",
                "bili_jct": "jct",
                "buvid3": "b3",
                "dedeuserid": "42",
                "ac_time_value": "",
            }
        }
        cred_enabled = init_credentials(conf_enabled)
        self.assertIsNotNone(cred_enabled)
        self.assertEqual(cred_enabled.sessdata, "secret_sess")

    def test_load_config_honors_use_cred_env_override_and_privacy_ttls(self):
        import os
        import tempfile
        from pathlib import Path

        from miku.core.config import load_config

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.toml"
            cfg_path.write_text(
                '[credential]\nuse_cred = true\nsessdata = "s1"\n'
                "[privacy]\nanonymous_cookie_ttl_seconds = 1800\nanonymous_session_ttl_seconds = 300\n",
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {
                    "USE_CRED": "false",
                    "PRIVACY_ANONYMOUS_COOKIE_TTL_SECONDS": "120",
                    "PRIVACY_ANONYMOUS_SESSION_TTL_SECONDS": "45",
                },
                clear=False,
            ):
                loaded = load_config(str(cfg_path))
            self.assertIs(loaded["credential"]["use_cred"], False)
            self.assertEqual(loaded["privacy"]["anonymous_cookie_ttl_seconds"], 120)
            self.assertEqual(loaded["privacy"]["anonymous_session_ttl_seconds"], 45)

            with patch.dict(os.environ, {"USE_CRED": "true"}, clear=False):
                loaded_true = load_config(str(cfg_path))
            self.assertIs(loaded_true["credential"]["use_cred"], True)


class TestSyncCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_owned_loop_closes_on_success_and_failure_in_both_contexts(self):
        def run():
            for fails in (False, True):
                seen = []

                async def operation(seen=seen, fails=fails):
                    seen.append(asyncio.get_running_loop())
                    if fails:
                        raise ValueError("test")
                    return 42

                async def close(seen=seen):
                    self.assertIs(asyncio.get_running_loop(), seen[0])

                with patch.object(bili_client, "close_bili_client", AsyncMock(side_effect=close)) as cleanup:
                    if fails:
                        with self.assertRaises(ValueError):
                            bili_api.sync(operation())
                    else:
                        self.assertEqual(bili_api.sync(operation()), 42)
                    cleanup.assert_awaited_once()
                self.assertTrue(seen[0].is_closed())

        await asyncio.to_thread(run)
        run()


class TestAdvertisedEncodingsDecode(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await bili_client.close_bili_client()

    async def test_every_advertised_accept_encoding_is_decoded_by_bili_session(self):
        payload = json.dumps({"code": 0, "data": {"title": "初音ミク"}}).encode()
        encoders = {
            "gzip": gzip.compress,
            "deflate": zlib.compress,
            "br": brotli.compress,
            "zstd": zstd.compress,
        }
        advertised = get_browser_headers(origin="https://www.bilibili.com", referer="https://www.bilibili.com/")[
            "accept-encoding"
        ]
        encodings = [e.strip() for e in advertised.split(",")]
        self.assertTrue(encodings)

        def handler(method, path, headers, body):
            encoding = path.lstrip("/")
            compressed = encoders[encoding](payload)
            return 200, [("Content-Type", "application/json"), ("Content-Encoding", encoding)], compressed

        with _LoopbackHttpServer(handler) as srv:
            client = await bili_client.get_bili_client()
            for encoding in encodings:
                with self.subTest(encoding=encoding):
                    self.assertIn(encoding, encoders)
                    resp = await client.get(f"{srv.base_url}/{encoding}", headers={"Accept-Encoding": advertised})
                    self.assertEqual(resp.content, payload)
                    self.assertEqual(resp.json()["data"]["title"], "初音ミク")


class TestCurlDnsFallback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._prev_proxy = bili_client.request_settings.get_proxy()
        bili_client.request_settings.set_proxy("")
        bili_client.recalculate_wbi()
        bili_client.refresh_bili_ticket()

    async def asyncTearDown(self):
        bili_client.request_settings.set_proxy(self._prev_proxy)
        bili_client.recalculate_wbi()
        bili_client.refresh_bili_ticket()
        await bili_client.close_bili_client()

    def test_parse_resolve_target_ports_and_ip_literals(self):
        self.assertEqual(
            bili_client._parse_resolve_target("https://api.bilibili.com/x/web-interface/nav"),
            ("api.bilibili.com", 443),
        )
        self.assertEqual(
            bili_client._parse_resolve_target("http://api.bilibili.com/test"),
            ("api.bilibili.com", 80),
        )
        self.assertEqual(
            bili_client._parse_resolve_target("https://API.BILIBILI.COM.:8443/test"),
            ("api.bilibili.com", 8443),
        )
        self.assertIsNone(bili_client._parse_resolve_target("http://127.0.0.1:8080/test"))
        self.assertIsNone(bili_client._parse_resolve_target("http://[::1]:8080/test"))
        self.assertIsNone(bili_client._parse_resolve_target("ftp://api.bilibili.com/file"))

    def test_format_curl_resolve_entry_ipv4_ipv6_dedup_and_scope(self):
        infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.2.3.4", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.2.3.4", 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 0, 0, 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fe80::1%eth0", 0, 0, 0)),
        ]
        self.assertEqual(
            bili_client._format_curl_resolve_entry("api.bilibili.com", 443, infos),
            "api.bilibili.com:443:1.2.3.4,[2001:db8::1],[fe80::1]",
        )
        self.assertEqual(
            bili_client._format_curl_resolve_entry(
                "api.bilibili.com",
                80,
                [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:0db8::0001", 0, 0, 0))],
            ),
            "api.bilibili.com:80:[2001:db8::1]",
        )
        self.assertIsNone(bili_client._format_curl_resolve_entry("api.bilibili.com", 443, []))
        self.assertIsNone(
            bili_client._format_curl_resolve_entry(
                "api.bilibili.com",
                443,
                [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-ip", 0))],
            )
        )

    async def test_api_request_dns_error_falls_back_to_system_dns_loopback(self):
        seen_hosts: list[str | None] = []

        def handler(method, path, headers, body):
            seen_hosts.append(next((v for k, v in headers if k.lower() == "host"), None))
            return 200, [("Content-Type", "application/json")], b'{"code": 0, "data": {"resolved": true}}'

        loopback_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        resolve_mock = AsyncMock(return_value=loopback_info)
        with (
            _LoopbackHttpServer(handler) as srv,
            patch.object(bili_client.dns_cache, "resolve_host", resolve_mock),
        ):
            res = await bili_client.Api(
                f"http://bili-dns-fallback.invalid:{srv.port}/x/test",
                "GET",
                send_cookies=False,
                retries=0,
            ).result

        self.assertEqual(res, {"resolved": True})
        resolve_mock.assert_awaited_once_with("bili-dns-fallback.invalid")
        self.assertEqual(seen_hosts, [f"bili-dns-fallback.invalid:{srv.port}"])

    async def test_dns_fallback_ipv6_and_default_ports_passed_to_curl_options(self):
        cases = [
            (
                "https://api.bilibili.com/x/test",
                [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.10", 0))],
                "api.bilibili.com:443:203.0.113.10",
            ),
            (
                "http://api.bilibili.com/x/test",
                [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::42", 0, 0, 0))],
                "api.bilibili.com:80:[2001:db8::42]",
            ),
            (
                "https://api.bilibili.com:8443/x/test",
                [
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.10", 0)),
                    (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::42", 0, 0, 0)),
                ],
                "api.bilibili.com:8443:203.0.113.10,[2001:db8::42]",
            ),
        ]

        for url, addr_infos, expected_resolve in cases:
            with self.subTest(url=url):
                captured_curl_options: list[dict | None] = []

                class _FallbackSession(_FakeAsyncSession):
                    async def __aenter__(self):
                        return self

                    async def __aexit__(self, exc_type, exc, tb):
                        await self.close()

                def build_fallback(
                    proxy,
                    loop=None,
                    *,
                    curl_options=None,
                    max_clients=50,
                    _captured=captured_curl_options,
                ):
                    _captured.append(curl_options)
                    return _FallbackSession(
                        lambda **kwargs: _FakeResponse(200, json_data={"code": 0, "data": {"ok": True}})
                    )

                failing_client = _FakeAsyncSession(
                    lambda **kwargs: (_ for _ in ()).throw(
                        curl_exceptions.DNSError(
                            "Failed to perform, curl: (6) Could not resolve host: api.bilibili.com"
                        )
                    )
                )
                with (
                    patch.object(bili_client, "get_bili_client", AsyncMock(return_value=failing_client)),
                    patch.object(bili_client.dns_cache, "resolve_host", AsyncMock(return_value=addr_infos)),
                    patch.object(bili_client, "_build_bili_session", side_effect=build_fallback),
                ):
                    res = await bili_client.Api(url, "GET", send_cookies=False, retries=0).result

                self.assertEqual(res, {"ok": True})
                self.assertEqual(captured_curl_options, [{CurlOpt.RESOLVE: [expected_resolve]}])

    async def test_dns_fallback_covers_mixin_key_bili_ticket_and_anonymous_cookies(self):
        captured_urls: list[str] = []

        class _FallbackSession(_FakeAsyncSession):
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                await self.close()

        def fallback_handler(*, url, **kwargs):
            captured_urls.append(url)
            if url == bili_client._NAV_URL:
                return _FakeResponse(
                    200,
                    json_data={
                        "code": 0,
                        "data": {
                            "wbi_img": {
                                "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084481368485c8e428b3d1f3db9ed.png",
                                "sub_url": "https://i0.hdslb.com/bfs/wbi/411145e16d424f39af363d595240d7e3.png",
                            }
                        },
                    },
                )
            if url == bili_client._SPI_URL:
                return _FakeResponse(200, json_data={"code": 0, "data": {"b_3": "spi_b3", "b_4": "spi_b4"}})
            if url == bili_client._TICKET_URL:
                return _FakeResponse(
                    200,
                    json_data={"code": 0, "data": {"ticket": "fallback_ticket", "ttl": 3600}},
                )
            raise AssertionError(f"Unexpected URL: {url}")

        failing_client = _FakeAsyncSession(
            lambda **kwargs: (_ for _ in ()).throw(
                curl_exceptions.DNSError("Failed to perform, curl: (6) Could not resolve host: api.bilibili.com")
            )
        )
        addr_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.20", 0))]
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=failing_client)),
            patch.object(bili_client.dns_cache, "resolve_host", AsyncMock(return_value=addr_infos)),
            patch.object(
                bili_client,
                "_build_bili_session",
                side_effect=lambda *a, **kw: _FallbackSession(fallback_handler),
            ),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
        ):
            mixin = await bili_client._get_mixin_key(Credential())
            ticket, _ = await bili_client._get_bili_ticket(Credential())
            anon_cookies, expires = await bili_client._fetch_anonymous_cookies(1700000000.0)

        self.assertEqual(len(mixin), 32)
        self.assertEqual(ticket, "fallback_ticket")
        self.assertEqual(anon_cookies["buvid3"], "spi_b3")
        self.assertEqual(anon_cookies["buvid4"], "spi_b4")
        self.assertEqual(expires, 1700000000.0 + bili_client._ANONYMOUS_COOKIE_TTL)
        self.assertEqual(
            captured_urls,
            [
                bili_client._NAV_URL,
                bili_client._TICKET_URL,
                bili_client._SPI_URL,
            ],
        )

    async def test_fetch_anonymous_cookies_skips_gen_web_ticket_and_sets_ttl(self):
        now = 1700000000.25
        seen_urls: list[str] = []

        def handler(*, method, url, **kwargs):
            seen_urls.append(url)
            if url == bili_client._SPI_URL:
                return _FakeResponse(status_code=200, json_data={"code": 0, "data": {"b_3": "b3", "b_4": "b4"}})
            raise AssertionError(f"Unexpected URL: {url}")

        fake_client = _FakeAsyncSession(handler)
        with patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)):
            cookies, expires = await bili_client._fetch_anonymous_cookies(now)

        self.assertEqual(seen_urls, [bili_client._SPI_URL])
        self.assertEqual(expires, now + bili_client._ANONYMOUS_COOKIE_TTL)
        self.assertNotIn("bili_ticket", cookies)
        self.assertEqual(cookies["buvid3"], "b3")
        self.assertEqual(cookies["buvid4"], "b4")

    async def test_dns_fallback_skipped_when_proxy_configured(self):
        bili_client.request_settings.set_proxy("http://127.0.0.1:18080")
        failing_client = _FakeAsyncSession(
            lambda **kwargs: (_ for _ in ()).throw(
                curl_exceptions.DNSError("Failed to perform, curl: (6) Could not resolve host: api.bilibili.com")
            )
        )
        resolve_mock = AsyncMock()
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=failing_client)),
            patch.object(bili_client.dns_cache, "resolve_host", resolve_mock),
        ):
            with self.assertRaises(curl_exceptions.DNSError):
                await bili_client.Api("https://api.bilibili.com/x/test", "GET", send_cookies=False, retries=0).result

        resolve_mock.assert_not_awaited()

    async def test_dns_fallback_propagates_original_dns_error_when_system_dns_fails(self):
        for label, side_effect in (
            ("gaierror", socket.gaierror("Name or service not known")),
            ("empty_result", []),
        ):
            with self.subTest(case=label):
                orig_err = curl_exceptions.DNSError(
                    "Failed to perform, curl: (6) Could not resolve host: api.bilibili.com"
                )
                failing_client = _FakeAsyncSession(lambda _err=orig_err, **kwargs: (_ for _ in ()).throw(_err))
                resolve_mock = (
                    AsyncMock(side_effect=side_effect)
                    if isinstance(side_effect, BaseException)
                    else AsyncMock(return_value=side_effect)
                )
                with (
                    patch.object(bili_client, "get_bili_client", AsyncMock(return_value=failing_client)),
                    patch.object(bili_client.dns_cache, "resolve_host", resolve_mock),
                ):
                    with self.assertRaises(curl_exceptions.DNSError) as ctx:
                        await bili_client.Api(
                            "https://api.bilibili.com/x/test",
                            "GET",
                            send_cookies=False,
                            retries=0,
                        ).result
                self.assertIs(ctx.exception, orig_err)

    async def test_video_resolve_cid_and_prepare_danmaku_request(self):
        from miku.api import video as video_module
        from miku.api.credential import Credential
        from miku.api.exceptions import ArgsException
        from miku.api.video import Video

        v = Video(bvid="BV17x411w7KC", credential=Credential(sessdata="s1", bili_ticket="secret_tkt"))
        with self.assertRaises(ArgsException):
            await v._resolve_cid(None, None)

        # Explicit falsy cid=0 must not trigger _get_cid_by_index
        with patch.object(v, "_get_cid_by_index", AsyncMock(side_effect=AssertionError("should not lookup"))):
            self.assertEqual(await v._resolve_cid(None, 0), 0)
            self.assertEqual(await v._resolve_cid(0, 999), 999)

        with patch.object(v, "_get_cid_by_index", AsyncMock(return_value=12345)) as lookup:
            self.assertEqual(await v._resolve_cid(2, None), 12345)
            lookup.assert_awaited_once_with(2)

        fake_client = object()
        with (
            patch.object(video_module, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(
                video_module,
                "_get_anonymous_cookies",
                AsyncMock(return_value={"buvid3": "b3", "bili_ticket": "anon_tkt"}),
            ),
        ):
            client, headers = await v._prepare_danmaku_request()

        self.assertIs(client, fake_client)
        self.assertEqual(headers["Referer"], "https://www.bilibili.com/video/BV17x411w7KC")
        self.assertNotIn("SESSDATA=s1", headers["Cookie"])
        self.assertIn("buvid3=b3", headers["Cookie"])
        self.assertIn("opus-goback=1", headers["Cookie"])
        self.assertNotIn("bili_ticket", headers["Cookie"])

    async def test_get_danmaku_pb_duration_lookup_respects_initial_cid(self):
        from miku.api.video import Video

        v = Video(bvid="BV17x411w7KC")
        v._info = {"pages": [{"cid": 555, "duration": 120}], "duration": 120}

        with (
            patch.object(v, "_get_cid_by_index", AsyncMock(side_effect=AssertionError("should not lookup"))),
            patch.object(v, "_prepare_danmaku_request", AsyncMock(side_effect=RuntimeError("reached_fetch"))),
        ):
            with self.assertRaisesRegex(RuntimeError, "reached_fetch"):
                await v.get_danmaku_pb(cid=555)

        with (
            patch.object(v, "_get_cid_by_index", AsyncMock(return_value=555)),
            patch.object(v, "_prepare_danmaku_request", AsyncMock(side_effect=RuntimeError("reached_fetch"))),
        ):
            with self.assertRaisesRegex(RuntimeError, "reached_fetch"):
                await v.get_danmaku_pb(page_index=0, cid=None)

    async def test_get_danmaku_pb_explicit_cid_resolves_multipart_fallback_and_uncached_info(self):
        from miku.api.video import Video

        v_multi = Video(bvid="BV17x411w7KC")
        v_multi._info = {
            "pages": [
                {"cid": 111, "duration": 100},
                {"cid": 222, "duration": 750},
            ],
            "duration": 850,
        }
        seen_segments = []

        async def fake_wbi_raw(_url, *, params, headers, client):
            seen_segments.append((params["oid"], params["segment_index"]))
            return _FakeResponse(200, content=f"seg-{params['segment_index']}".encode())

        with (
            patch.object(v_multi, "_get_cid_by_index", AsyncMock(side_effect=AssertionError("should not lookup"))),
            patch.object(v_multi, "_prepare_danmaku_request", AsyncMock(return_value=(MagicMock(), {}))),
            patch("miku.api.video.request_wbi_raw", side_effect=fake_wbi_raw),
        ):
            segs = await v_multi.get_danmaku_pb(cid=222)
        self.assertEqual(len(segs), 3)
        self.assertFalse(v_multi._danmaku_pb_incomplete)
        self.assertEqual(seen_segments, [(222, 1), (222, 2), (222, 3)])

        v_fallback = Video(bvid="BV17x411w7KC")
        v_fallback._info = {"pages": [{"cid": 111, "duration": 100}], "duration": 400}
        seen_fallback = []

        async def fake_wbi_fallback(_url, *, params, headers, client):
            seen_fallback.append((params["oid"], params["segment_index"]))
            return _FakeResponse(200, content=b"ok")

        with (
            patch.object(v_fallback, "_prepare_danmaku_request", AsyncMock(return_value=(MagicMock(), {}))),
            patch("miku.api.video.request_wbi_raw", side_effect=fake_wbi_fallback),
        ):
            segs_fb = await v_fallback.get_danmaku_pb(cid=999)
        self.assertEqual(len(segs_fb), 2)
        self.assertEqual(seen_fallback, [(999, 1), (999, 2)])

        v_uncached = Video(bvid="BV17x411w7KC")
        get_info_mock = AsyncMock(return_value={"pages": [{"cid": 333, "duration": 360}], "duration": 360})
        with (
            patch.object(v_uncached, "get_info_cached", get_info_mock),
            patch.object(v_uncached, "_prepare_danmaku_request", AsyncMock(return_value=(MagicMock(), {}))),
            patch("miku.api.video.request_wbi_raw", AsyncMock(return_value=_FakeResponse(200, content=b"seg"))),
        ):
            segs_uncached = await v_uncached.get_danmaku_pb(cid=333)
        get_info_mock.assert_awaited_once()
        self.assertEqual(segs_uncached, [b"seg"])

        v_missing = Video(bvid="BV17x411w7KC")
        v_missing._info = {"pages": [{"cid": 444, "duration": 0}], "duration": 0}
        res_missing = await v_missing.get_danmaku_pb(cid=444)
        self.assertEqual(res_missing, [])
        self.assertTrue(v_missing._danmaku_pb_incomplete)


class TestAnonCookieRotationAndSharedRawHelpers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bili_client._anonymous_cookies = {}
        bili_client._anonymous_cookies_expires = 0.0
        bili_client._anonymous_cookies_last_rotated = 0.0
        bili_client.recalculate_wbi()

    def tearDown(self):
        bili_client._anonymous_cookies = {}
        bili_client._anonymous_cookies_expires = 0.0
        bili_client._anonymous_cookies_last_rotated = 0.0
        bili_client.recalculate_wbi()

    async def test_fetch_anonymous_cookies_caps_expiry_to_60s_when_spi_fails_or_empty(self):
        now = 1_700_000_000.0
        for label, spi_result in (
            ("spi_exception", RuntimeError("spi blocked")),
            ("empty_b3", _FakeResponse(200, json_data={"code": 0, "data": {"b_3": "", "b_4": "b4_ok"}})),
            ("empty_b4", _FakeResponse(200, json_data={"code": 0, "data": {"b_3": "b3_ok", "b_4": ""}})),
            ("valid_spi", _FakeResponse(200, json_data={"code": 0, "data": {"b_3": "b3_ok", "b_4": "b4_ok"}})),
        ):
            with self.subTest(case=label):

                def handler(*, url, _spi=spi_result, **kwargs):
                    if url == bili_client._SPI_URL:
                        if isinstance(_spi, Exception):
                            raise _spi
                        return _spi
                    raise AssertionError(f"Unexpected URL: {url}")

                fake_client = _FakeAsyncSession(handler)
                with patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)):
                    cookies, expires = await bili_client._fetch_anonymous_cookies(now)

                self.assertNotIn("bili_ticket", cookies)
                self.assertTrue(cookies.get("buvid3"))
                self.assertTrue(cookies.get("buvid4"))
                if label == "valid_spi":
                    self.assertEqual(expires, now + bili_client._ANONYMOUS_COOKIE_TTL)
                else:
                    self.assertEqual(expires, now + 60)

    async def test_rotate_anonymous_cookies_throttles_and_coalesces(self):
        fetch_calls = 0
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake_fetch(now):
            nonlocal fetch_calls
            fetch_calls += 1
            started.set()
            await release.wait()
            return {"buvid3": f"b3_{fetch_calls}", "buvid4": f"b4_{fetch_calls}"}, now + 3600

        mono_now = 100.0
        with (
            patch.object(bili_client, "_fetch_anonymous_cookies", side_effect=fake_fetch),
            patch.object(bili_client.time, "monotonic", side_effect=lambda: mono_now),
        ):
            t1 = asyncio.create_task(bili_client.rotate_anonymous_cookies())
            await started.wait()
            t2 = asyncio.create_task(bili_client.rotate_anonymous_cookies())
            release.set()
            r1, r2 = await asyncio.gather(t1, t2)
            self.assertEqual(fetch_calls, 1)
            self.assertEqual(r1["buvid3"], "b3_1")
            self.assertEqual(r2["buvid3"], "b3_1")

            # Inside 30s cooldown -> skipped
            mono_now = 115.0
            r3 = await bili_client.rotate_anonymous_cookies()
            self.assertIsNone(r3)
            self.assertEqual(fetch_calls, 1)

            # After 30s cooldown -> rotates again
            mono_now = 135.0
            r4 = await bili_client.rotate_anonymous_cookies()
            self.assertEqual(fetch_calls, 2)
            self.assertEqual(r4["buvid3"], "b3_2")

    async def test_playurl_gaia_retry_rotates_anon_cookies_only_when_unauthenticated(self):
        from miku.api.video import Video

        api_spec = {
            "url": "https://api.bilibili.com/x/player/wbi/playurl",
            "method": "GET",
            "verify": False,
            "wbi": True,
        }

        # Anonymous -352 triggers rotation before single retry
        attempts = 0

        class FakePlayApi:
            def __init__(self, *args, **kwargs):
                pass

            def update_params(self, **kwargs):
                return self

            @property
            async def result(self):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise ResponseCodeException(-352, "risk")
                return {"dash": {"video": []}}

        rotate_mock = AsyncMock(return_value={"buvid3": "new_b3"})
        v_anon = Video(bvid="BV17x411w7KC")
        with (
            patch.object(video_module, "Api", FakePlayApi),
            patch.object(video_module, "rotate_anonymous_cookies", rotate_mock),
        ):
            res = await v_anon._request_playurl(api_spec, {"cid": 1}, "test")
        self.assertEqual(res, {"dash": {"video": []}})
        rotate_mock.assert_awaited_once()

        # Anonymous v_voucher triggers rotation before single retry
        attempts = 0

        class FakeVoucherApi:
            def __init__(self, *args, **kwargs):
                pass

            def update_params(self, **kwargs):
                return self

            @property
            async def result(self):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    return {"v_voucher": "voucher_tok"}
                return {"dash": {"video": [{"id": 80}]}}

        rotate_mock2 = AsyncMock(return_value={"buvid3": "new_b3_2"})
        with (
            patch.object(video_module, "Api", FakeVoucherApi),
            patch.object(video_module, "rotate_anonymous_cookies", rotate_mock2),
        ):
            res2 = await v_anon._request_playurl(api_spec, {"cid": 1}, "test")
        self.assertEqual(res2, {"dash": {"video": [{"id": 80}]}})
        rotate_mock2.assert_awaited_once()

        # Authenticated credential skips anonymous rotation when api_spec opts into use_credential
        attempts = 0
        rotate_mock3 = AsyncMock()
        v_auth = Video(bvid="BV17x411w7KC", credential=Credential(sessdata="auth_sess"))
        with (
            patch.object(video_module, "Api", FakeVoucherApi),
            patch.object(video_module, "rotate_anonymous_cookies", rotate_mock3),
        ):
            res3 = await v_auth._request_playurl({**api_spec, "use_credential": True}, {"cid": 1}, "test")
        self.assertEqual(res3, {"dash": {"video": [{"id": 80}]}})
        rotate_mock3.assert_not_awaited()

    async def test_request_raw_retries_get_only_and_uses_dns_fallback(self):
        get_calls = 0

        def get_handler(**kwargs):
            nonlocal get_calls
            get_calls += 1
            if get_calls == 1:
                raise curl_exceptions.Timeout("transient get timeout")
            return _FakeResponse(200, text="ok")

        sleep_mock = AsyncMock()
        with patch.object(bili_client.asyncio, "sleep", sleep_mock):
            resp = await bili_client.request_raw(
                "GET",
                "https://api.bilibili.com/x/v1/dm/list.so?oid=1",
                client=_FakeAsyncSession(get_handler),
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(get_calls, 2)
        sleep_mock.assert_awaited_once()

        post_calls = 0

        def post_handler(**kwargs):
            nonlocal post_calls
            post_calls += 1
            raise curl_exceptions.ConnectionError("post drop")

        sleep_mock2 = AsyncMock()
        with patch.object(bili_client.asyncio, "sleep", sleep_mock2):
            with self.assertRaises(curl_exceptions.ConnectionError):
                await bili_client.request_raw(
                    "POST",
                    "https://passport.bilibili.com/x/passport-login/web/cookie/refresh",
                    client=_FakeAsyncSession(post_handler),
                )
        self.assertEqual(post_calls, 1)
        sleep_mock2.assert_not_awaited()

    async def test_request_wbi_raw_only_recalculates_when_key_matches_cached(self):
        import time

        old_key = "11111111111111111111111111111111"
        new_key = "22222222222222222222222222222222"
        recalc_calls = 0
        orig_recalc = bili_client.recalculate_wbi

        def tracked_recalc():
            nonlocal recalc_calls
            recalc_calls += 1
            orig_recalc()

        call_num = 0

        def handler(*, url, **kwargs):
            nonlocal call_num
            call_num += 1
            if call_num == 1:
                # Simulate another task already rotating the cached WBI key before this -403 returns
                bili_client.__dict__["__wbi_mixin_key"] = new_key
                return SimpleNamespace(
                    status_code=200,
                    headers={"content-type": "application/json"},
                    content=b'{"code":-403}',
                    json=lambda: {"code": -403, "message": "wbi expired"},
                )
            return SimpleNamespace(
                status_code=200,
                headers={"content-type": "application/octet-stream"},
                content=b"OK",
                json=lambda: None,
            )

        bili_client.__dict__["__wbi_mixin_key"] = old_key
        bili_client.__dict__["__wbi_mixin_key_expires"] = time.time() + 3600
        with patch.object(bili_client, "recalculate_wbi", side_effect=tracked_recalc):
            resp = await bili_client.request_wbi_raw(
                "https://api.bilibili.com/x/v2/dm/wbi/web/seg.so",
                params={"oid": 1, "segment_index": 1},
                client=_FakeAsyncSession(handler),
            )
        self.assertEqual(resp.content, b"OK")
        self.assertEqual(call_num, 2)
        self.assertEqual(recalc_calls, 0)

    async def test_dns_fallback_session_pooled_reused_refreshed_and_closed(self):
        import socket

        from miku.core import dns_cache

        bili_client.request_settings.set_proxy("")
        await bili_client.close_bili_client()
        dns_cache.clear_cache()

        built_sessions: list[dict] = []
        closed_sessions: list[int] = []
        fail_next_fb = False

        class _PooledFakeSession:
            def __init__(self, idx: int, curl_options, max_clients: int):
                self.idx = idx
                self.curl_options = curl_options
                self.max_clients = max_clients
                self._closed = False
                self.requests = 0

            async def request(self, *, method, url, **kwargs):
                nonlocal fail_next_fb
                self.requests += 1
                if fail_next_fb:
                    fail_next_fb = False
                    raise curl_exceptions.ConnectionError("stale edge")
                return _FakeResponse(200, json_data={"code": 0, "data": {"session": self.idx}})

            async def close(self):
                self._closed = True
                closed_sessions.append(self.idx)

        def fake_build_session(proxy, loop=None, *, curl_options=None, max_clients=50):
            sess = _PooledFakeSession(len(built_sessions) + 1, curl_options, max_clients)
            built_sessions.append({"session": sess, "curl_options": curl_options, "max_clients": max_clients})
            return sess

        primary_calls = 0

        def primary_handler(**kwargs):
            nonlocal primary_calls
            primary_calls += 1
            raise curl_exceptions.DNSError("curl dns fail")

        primary_client = _FakeAsyncSession(primary_handler)
        resolved_ips = ["1.1.1.1"]

        async def fake_resolve_host(host):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in resolved_ips]

        now = 1000.0
        with (
            patch.object(bili_client, "_build_bili_session", side_effect=fake_build_session),
            patch.object(bili_client.dns_cache, "resolve_host", AsyncMock(side_effect=fake_resolve_host)),
            patch.object(bili_client.time, "monotonic", side_effect=lambda: now),
        ):
            # 1. First request hits DNSError -> creates pooled max_clients=50 fallback session
            r1 = await bili_client._request_with_dns_fallback(primary_client, "GET", "https://api.bilibili.com/x/test")
            self.assertEqual(r1.json()["data"]["session"], 1)
            self.assertEqual(primary_calls, 1)
            self.assertEqual(len(built_sessions), 1)
            self.assertEqual(built_sessions[0]["max_clients"], 50)

            # 2. Second request reuses live unexpired fallback session directly (skips primary)
            r2 = await bili_client._request_with_dns_fallback(primary_client, "GET", "https://api.bilibili.com/x/test2")
            self.assertEqual(r2.json()["data"]["session"], 1)
            self.assertEqual(primary_calls, 1)
            self.assertEqual(len(built_sessions), 1)

            # 3. Transport failure on pooled fallback evicts, closes, re-resolves, and retries once
            fail_next_fb = True
            resolved_ips = ["2.2.2.2"]
            r3 = await bili_client._request_with_dns_fallback(primary_client, "GET", "https://api.bilibili.com/x/test3")
            self.assertEqual(r3.json()["data"]["session"], 2)
            self.assertEqual(closed_sessions, [1])
            self.assertEqual(len(built_sessions), 2)

            # 4. After TTL expiry, IP rotation replaces and closes session 2
            now += dns_cache.DNS_CACHE_TTL + 5.0
            resolved_ips = ["3.3.3.3"]
            r4 = await bili_client._request_with_dns_fallback(primary_client, "GET", "https://api.bilibili.com/x/test4")
            self.assertEqual(r4.json()["data"]["session"], 3)
            self.assertEqual(closed_sessions, [1, 2])

            # 5. close_bili_client closes remaining cached fallback sessions
            await bili_client.close_bili_client()
            self.assertEqual(closed_sessions, [1, 2, 3])


class TestApiClientCodeHealth(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bili_client.recalculate_wbi()

    def tearDown(self):
        bili_client.recalculate_wbi()

    def test_api_init_rejects_removed_parameters_and_omits_dead_attributes(self):
        api = bili_client.Api("https://api.bilibili.com/x/test", "GET")
        for removed_attr in ("dm", "sign", "files"):
            self.assertFalse(hasattr(api, removed_attr))
        for removed_kwarg in (
            {"comment": "unused"},
            {"dm": True},
            {"sign": True},
            {"files": {}},
            {"unknown_extra": 1},
        ):
            with self.subTest(kwarg=removed_kwarg), self.assertRaises(TypeError):
                bili_client.Api("https://api.bilibili.com/x/test", "GET", **removed_kwarg)

    def test_coerce_request_mapping_drops_none_and_converts_booleans(self):
        self.assertEqual(
            bili_client._coerce_request_mapping({"a": None, "b": True, "c": False, "d": 42, "e": "ok"}),
            {"b": 1, "c": 0, "d": 42, "e": "ok"},
        )
        self.assertEqual(bili_client._coerce_request_mapping(None), {})

    async def test_api_request_guards_403_recalculate_wbi_when_mixin_already_changed(self):
        old_mixin = "11111111111111111111111111111111"
        new_mixin = "22222222222222222222222222222222"
        calls = 0

        def handler(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                # Simulate another coroutine rotating the mixin key while this request was in flight
                setattr(bili_client, "__wbi_mixin_key", new_mixin)
                return _FakeResponse(200, json_data={"code": -403, "message": "wbi mismatch"})
            return _FakeResponse(200, json_data={"code": 0, "data": {"ok": True}})

        fake_client = _FakeAsyncSession(handler)
        setattr(bili_client, "__wbi_mixin_key", old_mixin)
        setattr(bili_client, "__wbi_mixin_key_expires", time.time() + 3600)
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(
                bili_client,
                "get_wbi_mixin_key",
                AsyncMock(side_effect=[old_mixin, new_mixin]),
            ),
            patch.object(bili_client, "recalculate_wbi") as recalc_mock,
        ):
            res = await bili_client.Api("https://api.bilibili.com/x/test", "GET", wbi=True).result

        self.assertEqual(res, {"ok": True})
        self.assertEqual(calls, 2)
        recalc_mock.assert_not_called()

    async def test_api_request_shares_transport_retry_budget_across_wbi_attempts(self):
        old_mixin = "11111111111111111111111111111111"
        new_mixin = "22222222222222222222222222222222"
        calls = 0

        def handler(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise curl_exceptions.Timeout("first transient")
            if calls == 2:
                return _FakeResponse(200, json_data={"code": -403, "message": "wbi mismatch"})
            raise curl_exceptions.Timeout("second transient exhausts shared budget")

        fake_client = _FakeAsyncSession(handler)
        sleep_mock = AsyncMock()
        setattr(bili_client, "__wbi_mixin_key", old_mixin)
        setattr(bili_client, "__wbi_mixin_key_expires", time.time() + 3600)
        setattr(bili_client, "__wbi_risk_refresh_after", 0.0)
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(
                bili_client,
                "get_wbi_mixin_key",
                AsyncMock(side_effect=[old_mixin, new_mixin, new_mixin]),
            ),
            patch.object(bili_client.asyncio, "sleep", sleep_mock),
        ):
            with self.assertRaises(curl_exceptions.Timeout):
                await bili_client.Api("https://api.bilibili.com/x/test", "GET", wbi=True, retries=1).result

        self.assertEqual(calls, 3)
        sleep_mock.assert_awaited_once()

    async def test_request_wbi_raw_keeps_per_call_transport_retry_budget(self):
        old_mixin = "11111111111111111111111111111111"
        new_mixin = "22222222222222222222222222222222"
        calls = 0

        def handler(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise curl_exceptions.Timeout("first attempt transient")
            if calls == 2:
                return _FakeResponse(
                    200,
                    json_data={"code": -403, "message": "wbi mismatch"},
                    headers={"content-type": "application/json"},
                )
            if calls == 3:
                raise curl_exceptions.Timeout("second attempt gets fresh retry budget")
            return _FakeResponse(
                200,
                json_data={"code": 0, "data": {"ok": True}},
                headers={"content-type": "application/json"},
            )

        fake_client = _FakeAsyncSession(handler)
        sleep_mock = AsyncMock()
        setattr(bili_client, "__wbi_mixin_key", old_mixin)
        setattr(bili_client, "__wbi_mixin_key_expires", time.time() + 3600)
        setattr(bili_client, "__wbi_risk_refresh_after", 0.0)
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(
                bili_client,
                "get_wbi_mixin_key",
                AsyncMock(side_effect=[old_mixin, new_mixin, new_mixin]),
            ),
            patch.object(bili_client.asyncio, "sleep", sleep_mock),
        ):
            resp = await bili_client.request_wbi_raw("https://api.bilibili.com/x/test", retries=1)

        self.assertEqual(resp.json(), {"code": 0, "data": {"ok": True}})
        self.assertEqual(calls, 4)
        self.assertEqual(sleep_mock.await_count, 2)

    async def test_cached_dns_fallback_replay_restricted_to_safe_methods_and_evicts_refreshed(self):
        loop = asyncio.get_running_loop()
        target = ("api.bilibili.com", 443)
        url = "https://api.bilibili.com/x/test"

        # 1. POST on cached fallback fails -> evicts cached entry, does NOT replay
        cached_post_client = _FakeAsyncSession(lambda **kwargs: (_ for _ in ()).throw(curl_exceptions.Timeout("boom")))
        cached_post_entry = bili_client._FallbackClientEntry(
            client=cached_post_client, resolve_entry="api.bilibili.com:443:1.2.3.4", expires_at=float("inf")
        )
        resolve_mock = AsyncMock()
        evict_mock = AsyncMock()
        with (
            patch.object(bili_client.request_settings, "get_proxy", return_value=""),
            patch.object(bili_client, "_get_live_fallback_entry", return_value=cached_post_entry),
            patch.object(bili_client, "_evict_fallback_client", evict_mock),
            patch.object(bili_client, "_resolve_fallback_entry_for_target", resolve_mock),
        ):
            with self.assertRaises(curl_exceptions.Timeout):
                await bili_client._request_with_dns_fallback(_FakeAsyncSession(lambda **kw: None), "POST", url)
        evict_mock.assert_awaited_once_with(loop, target, cached_post_entry)
        resolve_mock.assert_not_awaited()

        # 2. GET on cached fallback fails -> replays on refreshed entry; refreshed failure evicts refreshed entry
        cached_get_client = _FakeAsyncSession(lambda **kwargs: (_ for _ in ()).throw(curl_exceptions.Timeout("first")))
        refreshed_client = _FakeAsyncSession(lambda **kwargs: (_ for _ in ()).throw(curl_exceptions.Timeout("second")))
        cached_get_entry = bili_client._FallbackClientEntry(
            client=cached_get_client, resolve_entry="api.bilibili.com:443:1.2.3.4", expires_at=float("inf")
        )
        refreshed_entry = bili_client._FallbackClientEntry(
            client=refreshed_client, resolve_entry="api.bilibili.com:443:5.6.7.8", expires_at=float("inf")
        )
        evict_mock2 = AsyncMock()
        with (
            patch.object(bili_client.request_settings, "get_proxy", return_value=""),
            patch.object(bili_client, "_get_live_fallback_entry", return_value=cached_get_entry),
            patch.object(bili_client, "_evict_fallback_client", evict_mock2),
            patch.object(bili_client, "_resolve_fallback_entry_for_target", AsyncMock(return_value=refreshed_entry)),
        ):
            with self.assertRaises(curl_exceptions.Timeout):
                await bili_client._request_with_dns_fallback(_FakeAsyncSession(lambda **kw: None), "get", url)
        self.assertEqual(evict_mock2.await_count, 2)
        self.assertEqual(evict_mock2.await_args_list[0].args, (loop, target, cached_get_entry))
        self.assertEqual(evict_mock2.await_args_list[1].args, (loop, target, refreshed_entry))

        # 3. Direct primary-client DNSError fallback remains active for POST
        primary_client = _FakeAsyncSession(lambda **kwargs: (_ for _ in ()).throw(curl_exceptions.DNSError("dns")))
        fb_ok_resp = _FakeResponse(200, json_data={"code": 0})
        fb_ok_client = _FakeAsyncSession(lambda **kwargs: fb_ok_resp)
        fb_ok_entry = bili_client._FallbackClientEntry(
            client=fb_ok_client, resolve_entry="api.bilibili.com:443:1.2.3.4", expires_at=float("inf")
        )
        with (
            patch.object(bili_client.request_settings, "get_proxy", return_value=""),
            patch.object(bili_client, "_get_live_fallback_entry", return_value=None),
            patch.object(bili_client, "_resolve_fallback_entry_for_target", AsyncMock(return_value=fb_ok_entry)),
        ):
            res = await bili_client._request_with_dns_fallback(primary_client, "POST", url)
        self.assertIs(res, fb_ok_resp)

    async def test_curl_resolving_timeout_triggers_dns_fallback_for_get_and_post_while_connect_timeout_does_not(self):
        url = "https://api.bilibili.com/x/web-interface/view"
        resolve_timeout = curl_exceptions.Timeout("Resolving timed out after 5000 milliseconds", code=28)
        connect_timeout = curl_exceptions.Timeout("Connection timed out after 5000 milliseconds", code=28)
        self.assertTrue(bili_client._is_curl_dns_timeout(resolve_timeout))
        self.assertFalse(bili_client._is_curl_dns_timeout(connect_timeout))

        fb_ok_resp = _FakeResponse(200, json_data={"code": 0})
        fb_ok_client = _FakeAsyncSession(lambda **kwargs: fb_ok_resp)
        fb_ok_entry = bili_client._FallbackClientEntry(
            client=fb_ok_client, resolve_entry="api.bilibili.com:443:1.2.3.4", expires_at=float("inf")
        )

        # 1. GET & POST resolving timeout falls back on direct primary failure
        for method in ("GET", "POST"):
            primary_client = _FakeAsyncSession(lambda **kwargs: (_ for _ in ()).throw(resolve_timeout))
            with (
                patch.object(bili_client.request_settings, "get_proxy", return_value=""),
                patch.object(bili_client, "_get_live_fallback_entry", return_value=None),
                patch.object(bili_client, "_resolve_fallback_entry_for_target", AsyncMock(return_value=fb_ok_entry)),
            ):
                res = await bili_client._request_with_dns_fallback(primary_client, method, url)
            self.assertIs(res, fb_ok_resp)

        # 2. Connect/read timeout does NOT route to DNS fallback
        primary_connect = _FakeAsyncSession(lambda **kwargs: (_ for _ in ()).throw(connect_timeout))
        resolve_mock = AsyncMock(return_value=fb_ok_entry)
        with (
            patch.object(bili_client.request_settings, "get_proxy", return_value=""),
            patch.object(bili_client, "_get_live_fallback_entry", return_value=None),
            patch.object(bili_client, "_resolve_fallback_entry_for_target", resolve_mock),
        ):
            with self.assertRaises(curl_exceptions.Timeout):
                await bili_client._request_with_dns_fallback(primary_connect, "GET", url)
        resolve_mock.assert_not_awaited()

        # 3. Proxy bypass preserved on resolving timeout
        primary_proxy = _FakeAsyncSession(lambda **kwargs: (_ for _ in ()).throw(resolve_timeout))
        with (
            patch.object(bili_client.request_settings, "get_proxy", return_value="socks5://127.0.0.1:1080"),
            patch.object(bili_client, "_resolve_fallback_entry_for_target", resolve_mock),
        ):
            with self.assertRaises(curl_exceptions.Timeout):
                await bili_client._request_with_dns_fallback(primary_proxy, "GET", url)
        resolve_mock.assert_not_awaited()

        # 4. Evicted cached fallback refresh passes force_refresh=True for GET
        stale_fb = bili_client._FallbackClientEntry(
            client=_FakeAsyncSession(lambda **kwargs: (_ for _ in ()).throw(resolve_timeout)),
            resolve_entry="api.bilibili.com:443:1.1.1.1",
            expires_at=float("inf"),
        )
        refresh_spy = AsyncMock(return_value=fb_ok_entry)
        with (
            patch.object(bili_client.request_settings, "get_proxy", return_value=""),
            patch.object(bili_client, "_get_live_fallback_entry", return_value=stale_fb),
            patch.object(bili_client, "_evict_fallback_client", AsyncMock()),
            patch.object(bili_client, "_resolve_fallback_entry_for_target", refresh_spy),
        ):
            res = await bili_client._request_with_dns_fallback(primary_connect, "GET", url)
        self.assertIs(res, fb_ok_resp)
        refresh_spy.assert_awaited_once()
        self.assertTrue(refresh_spy.await_args.kwargs.get("force_refresh"))

    async def test_wbi_risk_352_recovery_fallback_bypass_cooldown_and_unchanged_short_circuit(self):
        from miku.views import space as space_view

        bili_client.recalculate_wbi()
        self.addCleanup(bili_client.recalculate_wbi)

        live_stale = "a" * 32
        live_fresh = "b" * 32
        live_third = "c" * 32

        # 1. Stale live mixin recovers on -352 with 1 re-sign attempt in Api.request
        nav_mixins = iter([live_stale, live_fresh])
        seen_urls: list[str] = []

        def api_handler(**kwargs):
            seen_urls.append(kwargs["url"])
            if len(seen_urls) == 1:
                return _FakeResponse(200, json_data={"code": -352, "message": "risk"})
            return _FakeResponse(200, json_data={"code": 0, "data": {"ok": True}})

        fake_session = _FakeAsyncSession(api_handler)
        with (
            patch.object(bili_client, "_get_mixin_key", AsyncMock(side_effect=lambda *a, **kw: next(nav_mixins))),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_session)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={})),
        ):
            data = await bili_client.Api("https://api.bilibili.com/x/test", "GET", wbi=True).result
        self.assertEqual(data, {"ok": True})
        self.assertEqual(len(seen_urls), 2)

        # 2. Live-key cooldown throttles immediate second -352 invalidation
        nav_mock = AsyncMock(return_value=live_third)
        seen_urls.clear()
        risk_session = _FakeAsyncSession(
            lambda **kwargs: (seen_urls.append(kwargs["url"]), _FakeResponse(200, json_data={"code": -352}))[1]
        )
        with (
            patch.object(bili_client, "_get_mixin_key", nav_mock),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=risk_session)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={})),
        ):
            with self.assertRaises(bili_client.ResponseCodeException) as cm:
                await bili_client.Api("https://api.bilibili.com/x/test", "GET", wbi=True).result
        self.assertEqual(cm.exception.code, -352)
        self.assertEqual(len(seen_urls), 1)
        nav_mock.assert_not_awaited()

        # 3. Static fallback mixin bypasses cooldown immediately and recovers in request_wbi_raw
        bili_client.recalculate_wbi()
        nav_calls = 0

        async def nav_fallback_then_live(*_args, **_kwargs):
            nonlocal nav_calls
            nav_calls += 1
            if nav_calls == 1:
                raise RuntimeError("nav offline")
            return live_fresh

        raw_calls = 0

        def raw_handler(**kwargs):
            nonlocal raw_calls
            raw_calls += 1
            if raw_calls == 1:
                return _FakeResponse(
                    200,
                    json_data={"code": -352},
                    headers={"content-type": "application/json"},
                )
            return _FakeResponse(
                200,
                json_data={"code": 0, "data": {"ok": 1}},
                headers={"content-type": "application/json"},
            )

        with (
            patch.object(bili_client, "_get_mixin_key", side_effect=nav_fallback_then_live),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=_FakeAsyncSession(raw_handler))),
        ):
            resp = await bili_client.request_wbi_raw("https://api.bilibili.com/x/test", {"a": 1})
        self.assertEqual(resp.json()["code"], 0)
        self.assertEqual(raw_calls, 2)
        self.assertEqual(nav_calls, 2)

        # 4. Unchanged refreshed mixin short-circuits retry without re-sending identical request
        bili_client.recalculate_wbi()
        same_calls = 0

        def same_handler(**kwargs):
            nonlocal same_calls
            same_calls += 1
            return _FakeResponse(200, json_data={"code": -352}, headers={"content-type": "application/json"})

        with (
            patch.object(bili_client, "_get_mixin_key", AsyncMock(return_value=live_stale)),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=_FakeAsyncSession(same_handler))),
        ):
            resp_same = await bili_client.request_wbi_raw("https://api.bilibili.com/x/test", {"a": 1})
        self.assertEqual(resp_same.json()["code"], -352)
        self.assertEqual(same_calls, 1)

        # 5. -403 uses cooldown-guarded refresh_wbi_on_risk with max 1 retry and short-circuits when unchanged/cooled
        bili_client.recalculate_wbi()
        setattr(bili_client, "__wbi_mixin_key", live_stale)
        setattr(bili_client, "__wbi_mixin_key_expires", time.time() + 3600)
        setattr(bili_client, "__wbi_mixin_key_is_fallback", False)
        forbidden_calls = 0

        def forbidden_handler(**kwargs):
            nonlocal forbidden_calls
            forbidden_calls += 1
            return _FakeResponse(
                200,
                json_data={"code": -403, "message": "forbidden"},
                headers={"content-type": "application/json"},
            )

        forbidden_client = _FakeAsyncSession(forbidden_handler)
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=forbidden_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(bili_client, "_get_mixin_key", AsyncMock(return_value=live_stale)) as nav_403,
            patch.object(bili_client, "recalculate_wbi") as recalc_403,
        ):
            with self.assertRaises(bili_client.ResponseCodeException) as ctx_403:
                await bili_client.Api("https://api.bilibili.com/x/test", "GET", wbi=True).result
            self.assertEqual(ctx_403.exception.code, -403)
            self.assertEqual(forbidden_calls, 1)
            nav_403.assert_awaited_once()
            recalc_403.assert_not_called()

            # Second -403 within cooldown short-circuits without hitting /nav again
            resp_raw_403 = await bili_client.request_wbi_raw("https://api.bilibili.com/x/test")
            self.assertEqual(resp_raw_403.json()["code"], -403)
            self.assertEqual(forbidden_calls, 2)
            nav_403.assert_awaited_once()
            recalc_403.assert_not_called()

        # 6. _resolve_cv_opus_id re-signs URL on -352 when refresh_wbi_on_risk yields a new mixin
        cv_urls: list[str] = []

        class _FakeCvResp:
            def __init__(self, text):
                self.status_code = 200
                self.text = text

            async def aclose(self):
                return None

        class _FakeCvClient:
            def build_request(self, method, url, headers=None):
                return (method, url, headers)

            async def send(self, req):
                cv_urls.append(req[1])
                if len(cv_urls) == 1:
                    return _FakeCvResp('{"code": -352}')
                return _FakeCvResp('{"code": 0, "data": {"dyn_id_str": "987654"}}')

        with (
            patch.object(space_view, "get_wbi_mixin_key", AsyncMock(return_value=live_stale)),
            patch.object(space_view, "refresh_wbi_on_risk", AsyncMock(return_value=live_fresh)),
        ):
            opus_id = await space_view._resolve_cv_opus_id(_FakeCvClient(), "12345", "buvid3=test")
        self.assertEqual(opus_id, "987654")
        self.assertEqual(len(cv_urls), 2)
        self.assertNotEqual(cv_urls[0], cv_urls[1])


class TestCredentialScopingAndCookieTtl(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bili_client._anonymous_cookies = {}
        bili_client._anonymous_cookies_expires = 0.0
        bili_client._anonymous_session_cookies = {}
        bili_client._anonymous_session_expires = 0.0
        bili_client._anonymous_cookies_last_rotated = 0.0
        bili_client.recalculate_wbi()

    def tearDown(self):
        bili_client._anonymous_cookies = {}
        bili_client._anonymous_cookies_expires = 0.0
        bili_client._anonymous_session_cookies = {}
        bili_client._anonymous_session_expires = 0.0
        bili_client._anonymous_cookies_last_rotated = 0.0
        bili_client.request_settings.set_anonymous_cookie_ttl(bili_client._DEFAULT_ANONYMOUS_COOKIE_TTL)
        bili_client.request_settings.set_anonymous_session_ttl(bili_client._DEFAULT_ANONYMOUS_SESSION_TTL)
        bili_client.recalculate_wbi()

    async def test_opt_in_credential_scoping_across_api_and_endpoints(self):
        from miku.api import audio as audio_module
        from miku.api import user as user_module
        from miku.api.video import Video
        from miku.services import pgc as pgc_service

        cred = Credential(sessdata="op_sess", dedeuserid="99", buvid3="op_b3", bili_jct="op_jct")
        seen_cookies: list[str] = []

        def handler(*, headers=None, **kwargs):
            seen_cookies.append((headers or {}).get("Cookie", (headers or {}).get("cookie", "")))
            return _FakeResponse(
                200,
                json_data={
                    "code": 0,
                    "data": {"durl": [], "dash": {}, "subtitle": {}, "token": "t", "host_list": []},
                    "result": {"season_id": 1, "title": "Season", "episodes": []},
                },
            )

        fake_client = _FakeAsyncSession(handler)
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
            patch.object(bili_client, "get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
        ):
            anon_calls = [
                (
                    "Api default",
                    lambda: bili_client.Api("https://api.bilibili.com/x/public", "GET", credential=cred).result,
                ),
                ("Video.get_info", lambda: Video(bvid="BV17x411w7KC", credential=cred).get_info()),
                ("Video.get_view_points", lambda: Video(bvid="BV17x411w7KC", credential=cred).get_view_points(cid=123)),
                ("User.get_user_info", lambda: user_module.User(uid=100, credential=cred).get_user_info()),
                ("Audio.get_info", lambda: audio_module.Audio(auid=100, credential=cred).get_info()),
                ("LiveRoom.get_room_info", lambda: live.LiveRoom(12345, credential=cred).get_room_info()),
                (
                    "LiveRoom.get_danmu_info",
                    lambda: live.LiveRoom(12345, credential=cred, real_room_id=12345).get_danmu_info(),
                ),
                (
                    "PGC._fetch_season_upstream(ep_id)",
                    lambda: pgc_service._fetch_season_upstream(ep_id=1001, credential=cred),
                ),
                (
                    "PGC._fetch_season_upstream(season_id)",
                    lambda: pgc_service._fetch_season_upstream(season_id=42001, credential=cred),
                ),
            ]
            for label, fn in anon_calls:
                seen_cookies.clear()
                await fn()
                self.assertTrue(seen_cookies, f"No request made for {label}")
                for hdr in seen_cookies:
                    self.assertNotIn("SESSDATA=op_sess", hdr, label)
                    self.assertNotIn("DedeUserID=99", hdr, label)
                    if hdr:
                        self.assertIn("buvid3=anon_b3", hdr, label)

            auth_calls = [
                (
                    "Api verify=True",
                    lambda: (
                        bili_client.Api("https://api.bilibili.com/x/auth1", "GET", verify=True, credential=cred).result
                    ),
                ),
                (
                    "Api use_credential=True",
                    lambda: (
                        bili_client.Api(
                            "https://api.bilibili.com/x/auth2", "GET", use_credential=True, credential=cred
                        ).result
                    ),
                ),
                (
                    "Video.get_dash_playurl",
                    lambda: Video(bvid="BV17x411w7KC", credential=cred).get_dash_playurl(cid=123),
                ),
                ("Video.get_player_v2", lambda: Video(bvid="BV17x411w7KC", credential=cred).get_player_v2(cid=123)),
                ("LiveRoom.get_room_play_url", lambda: live.LiveRoom(12345, credential=cred).get_room_play_url()),
                (
                    "LiveRoom.get_room_play_info_v2",
                    lambda: live.LiveRoom(12345, credential=cred).get_room_play_info_v2(),
                ),
                ("Audio.get_download_url", lambda: audio_module.Audio(auid=100, credential=cred).get_download_url()),
            ]
            for label, fn in auth_calls:
                seen_cookies.clear()
                await fn()
                self.assertTrue(seen_cookies, f"No request made for {label}")
                self.assertTrue(any("SESSDATA=op_sess" in hdr for hdr in seen_cookies), f"{label}: {seen_cookies}")

    async def test_ephemeral_session_tokens_rotate_locally_without_spi_call(self):
        spi_calls = 0

        def spi_handler(*, url, **kwargs):
            nonlocal spi_calls
            if url == bili_client._SPI_URL:
                spi_calls += 1
                return _FakeResponse(
                    200, json_data={"code": 0, "data": {"b_3": f"b3_{spi_calls}", "b_4": f"b4_{spi_calls}"}}
                )
            raise AssertionError(f"Unexpected URL: {url}")

        bili_client.request_settings.set_anonymous_cookie_ttl(3600)
        bili_client.request_settings.set_anonymous_session_ttl(60)
        fake_client = _FakeAsyncSession(spi_handler)
        now = 1_700_000_000.0
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client.time, "time", side_effect=lambda: now),
        ):
            c1 = await bili_client._get_anonymous_cookies()
            self.assertEqual(spi_calls, 1)
            self.assertEqual(c1["buvid3"], "b3_1")
            self.assertTrue(c1.get("b_lsid"))
            self.assertTrue(c1.get("sid"))
            self.assertNotIn("bili_ticket", c1)

            # Advance past session TTL (60s) but well before device TTL (3600s)
            now += 120.0
            c2 = await bili_client._get_anonymous_cookies()
            self.assertEqual(spi_calls, 1, "Ephemeral session rotation must not re-call /spi")
            self.assertEqual(c2["buvid3"], "b3_1")
            self.assertEqual(c2["buvid4"], "b4_1")
            self.assertNotEqual(c2["b_lsid"], c1["b_lsid"])
            self.assertNotEqual(c2["sid"], c1["sid"])

            # Advance past device TTL (3600s) -> refreshes device tokens via /spi
            now += 3600.0
            c3 = await bili_client._get_anonymous_cookies()
            self.assertEqual(spi_calls, 2)
            self.assertEqual(c3["buvid3"], "b3_2")

    def test_request_settings_clamps_cookie_and_session_ttls(self):
        bili_client.request_settings.set_anonymous_cookie_ttl(5)
        self.assertEqual(bili_client.request_settings.get_anonymous_cookie_ttl(), 60)
        bili_client.request_settings.set_anonymous_session_ttl(5)
        self.assertEqual(bili_client.request_settings.get_anonymous_session_ttl(), 30)

    async def test_ticket_and_wbi_helpers_never_send_operator_cookies(self):
        import miku.state as shared
        from miku.api import video as bili_video
        from miku.services.ticket import TicketManager

        cred = Credential(sessdata="op_sess", dedeuserid="99", buvid3="op_b3", bili_jct="op_jct")
        seen_requests: list[tuple[str, str | None]] = []

        def handler(*, url, headers=None, **kwargs):
            cookie_hdr = (headers or {}).get("Cookie", (headers or {}).get("cookie"))
            seen_requests.append((url, cookie_hdr))
            if url == bili_client._TICKET_URL:
                return _FakeResponse(200, json_data={"code": 0, "data": {"ticket": "t_anon", "ttl": 3600}})
            if url == bili_client._NAV_URL:
                return _FakeResponse(
                    200,
                    json_data={
                        "code": 0,
                        "data": {
                            "wbi_img": {
                                "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084481368485c8e428b3d1f3db9ed.png",
                                "sub_url": "https://i0.hdslb.com/bfs/wbi/411145e16d424f39af363d595240d7e3.png",
                            }
                        },
                    },
                )
            return _FakeResponse(200, json_data={"code": 0, "data": {"ok": 1}})

        fake_client = _FakeAsyncSession(handler)
        bili_client.refresh_bili_ticket()
        bili_client.recalculate_wbi()

        # 1. _get_bili_ticket omits Cookie header even when given operator credential
        with patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)):
            ticket_val, _ = await bili_client._get_bili_ticket(cred)
        self.assertEqual(ticket_val, "t_anon")
        self.assertEqual(seen_requests[-1][0], bili_client._TICKET_URL)
        self.assertIsNone(seen_requests[-1][1])

        # 2. _get_mixin_key ignores operator credential and uses anonymous cookies
        seen_requests.clear()
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
        ):
            mixin_val = await bili_client._get_mixin_key(cred)
        self.assertEqual(len(mixin_val), 32)
        self.assertEqual(seen_requests[-1][0], bili_client._NAV_URL)
        self.assertIn("buvid3=anon_b3", seen_requests[-1][1] or "")
        self.assertNotIn("SESSDATA=op_sess", seen_requests[-1][1] or "")
        self.assertNotIn("op_b3", seen_requests[-1][1] or "")

        # 3. _get_mixin_key falls back to no Cookie header when _get_anonymous_cookies fails
        seen_requests.clear()
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(side_effect=RuntimeError("spi down"))),
        ):
            mixin_val_no_cookie = await bili_client._get_mixin_key(cred)
        self.assertEqual(len(mixin_val_no_cookie), 32)
        self.assertIsNone(seen_requests[-1][1])

        # 4. Authenticated WBI Api.request keeps /nav anonymous while sending operator cookies to target endpoint
        seen_requests.clear()
        bili_client.recalculate_wbi()
        with (
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
        ):
            res = await bili_client.Api(
                "https://api.bilibili.com/x/player/wbi/playurl",
                "GET",
                wbi=True,
                use_credential=True,
                credential=cred,
            ).result
        self.assertEqual(res, {"ok": 1})
        nav_reqs = [c for u, c in seen_requests if u == bili_client._NAV_URL]
        play_reqs = [c for u, c in seen_requests if u.startswith("https://api.bilibili.com/x/player/wbi/playurl")]
        self.assertEqual(len(nav_reqs), 1)
        self.assertNotIn("SESSDATA=op_sess", nav_reqs[0] or "")
        self.assertEqual(len(play_reqs), 1)
        self.assertIn("SESSDATA=op_sess", play_reqs[0] or "")

        # 5. TicketManager._fetch_new_ticket calls fetch_fn(None) without shared.appcred fallback
        seen_fetch_args: list[object] = []

        async def fake_ticket_fn(arg):
            seen_fetch_args.append(arg)
            return "t_mgr", int(bili_client.time.time()) + 3600

        with (
            patch.object(shared, "appcred", cred),
            patch.object(shared, "get_bili_ticket", fake_ticket_fn),
        ):
            t_val, _ = await TicketManager._fetch_new_ticket(cred)
            self.assertEqual(t_val, "t_mgr")
            t_val2, _ = await TicketManager._fetch_new_ticket()
            self.assertEqual(t_val2, "t_mgr")
        self.assertEqual(seen_fetch_args, [None, None])

        # 6. Video.get_danmaku_pb does not pass operator credentials to WBI helpers
        v = bili_video.Video(bvid="BV17x411w7KC", credential=cred)
        v._info = {"duration": 100, "pages": [{"cid": 777, "duration": 100}]}
        wbi_raw_spy = AsyncMock(
            return_value=_FakeResponse(200, content=b"pb", headers={"content-type": "application/octet-stream"})
        )
        with (
            patch.object(bili_video, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(bili_video, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
            patch.object(bili_video, "request_wbi_raw", wbi_raw_spy),
        ):
            segs = await v.get_danmaku_pb(0)
        self.assertEqual(segs, [b"pb"])
        self.assertNotIn("credential", wbi_raw_spy.await_args.kwargs)


if __name__ == "__main__":
    unittest.main()
