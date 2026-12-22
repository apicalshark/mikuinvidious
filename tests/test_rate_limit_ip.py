# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for trusted proxy CIDR parsing and client-IP traversal."""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import miku.core.rate_limit as rate_limit
from miku.app import app
from miku.core.config import get_default_config
from miku.core.csrf import CSRF_TOKEN_KEY
from werkzeug.datastructures import Headers


def _req(remote_addr: str | None, headers: Headers | dict[str, str] | None = None, *, is_secure: bool = False):
    return SimpleNamespace(
        remote_addr=remote_addr,
        headers=headers if headers is not None else {},
        is_secure=is_secure,
    )


class TestRateLimitClientIP(unittest.TestCase):
    def test_default_trusted_proxies_is_loopback_only(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TRUSTED_PROXIES", None)
            conf = get_default_config()
            self.assertEqual(conf["rate_limit"]["trusted_proxies"], "127.0.0.1/8,::1/128")

            os.environ["TRUSTED_PROXIES"] = ""
            conf_empty = get_default_config()
            self.assertEqual(conf_empty["rate_limit"]["trusted_proxies"], "")

    def test_untrusted_private_and_public_peers_ignore_forwarded_headers(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8,::1/128"}):
            for peer in ("10.0.0.5", "172.17.0.2", "192.168.1.10", "198.51.100.25"):
                req = _req(peer, {"X-Forwarded-For": "203.0.113.99", "X-Real-IP": "203.0.113.88"})
                self.assertEqual(rate_limit.get_client_ip(req), peer)

    def test_configured_cidr_trusts_dual_stack_ipv4_mapped_peer(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.0/8"}):
            req = _req("::ffff:10.0.0.5", {"X-Forwarded-For": "203.0.113.42"})
            self.assertEqual(rate_limit.get_client_ip(req), "203.0.113.42")

            untrusted_req = _req("::ffff:192.168.1.2", {"X-Forwarded-For": "203.0.113.42"})
            self.assertEqual(rate_limit.get_client_ip(untrusted_req), "192.168.1.2")

    def test_right_to_left_xff_ignores_spoofed_left_prefix(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8"}):
            req = _req("127.0.0.1", {"X-Forwarded-For": "1.2.3.4, 203.0.113.7"})
            self.assertEqual(rate_limit.get_client_ip(req), "203.0.113.7")

    def test_multi_hop_trusted_chain_unwraps_to_first_untrusted_client(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8,10.20.0.0/16"}):
            req = _req("127.0.0.1", {"X-Forwarded-For": "8.8.8.8, 198.51.100.12, 10.20.1.5"})
            self.assertEqual(rate_limit.get_client_ip(req), "198.51.100.12")

            all_trusted = _req("127.0.0.1", {"X-Forwarded-For": "10.20.1.1, 10.20.1.2"})
            self.assertEqual(rate_limit.get_client_ip(all_trusted), "10.20.1.1")

    def test_malformed_rightmost_xff_stops_traversal(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8"}):
            req = _req("127.0.0.1", {"X-Forwarded-For": "203.0.113.9, not-an-ip"})
            self.assertEqual(rate_limit.get_client_ip(req), "127.0.0.1")

            # Trusted rightmost hop followed by malformed entry stops and returns last trusted hop.
            req2 = _req("127.0.0.1", {"X-Forwarded-For": "203.0.113.9, bad, 127.0.0.2"})
            self.assertEqual(rate_limit.get_client_ip(req2), "127.0.0.2")

    def test_multiple_xff_headers_folded_right_to_left(self):
        headers = Headers([("X-Forwarded-For", "198.51.100.1"), ("X-Forwarded-For", "203.0.113.5, 10.0.0.2")])
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8,10.0.0.0/8"}):
            req = _req("127.0.0.1", headers)
            self.assertEqual(rate_limit.get_client_ip(req), "203.0.113.5")

    def test_x_real_ip_fallback_when_xff_absent(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8"}):
            req = _req("127.0.0.1", {"X-Real-IP": "::ffff:198.51.100.44"})
            self.assertEqual(rate_limit.get_client_ip(req), "198.51.100.44")

            bad_real_ip = _req("127.0.0.1", {"X-Real-IP": "garbage"})
            self.assertEqual(rate_limit.get_client_ip(bad_real_ip), "127.0.0.1")


class TestMappedTrustedNetworks(unittest.TestCase):
    def test_mapped_prefixes_preserve_range(self):
        nets = rate_limit._parse_trusted_networks(
            "::ffff:10.0.0.5/128,::ffff:192.168.1.5/120,::ffff:0:0/96,::/80,::1/128,127.0.0.0/8"
        )
        self.assertEqual(
            tuple(map(str, nets)), ("10.0.0.5/32", "192.168.1.0/24", "0.0.0.0/0", "::/80", "::1/128", "127.0.0.0/8")
        )


class TestIsRequestSecure(unittest.TestCase):
    def test_direct_https_returns_true_even_for_untrusted_peer(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            req = _req("198.51.100.25", {}, is_secure=True)
            self.assertTrue(rate_limit.is_request_secure(req))

    def test_direct_http_from_untrusted_peer_ignores_x_forwarded_proto(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            for peer in ("127.0.0.1", "198.51.100.25", "192.168.1.10", None, ""):
                req = _req(peer, {"X-Forwarded-Proto": "https"})
                self.assertFalse(rate_limit.is_request_secure(req))

    def test_proxied_https_from_trusted_peer_returns_true(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8,10.0.0.0/8"}):
            self.assertTrue(rate_limit.is_request_secure(_req("127.0.0.1", {"X-Forwarded-Proto": "https"})))
            self.assertTrue(rate_limit.is_request_secure(_req("::ffff:10.0.0.5", {"X-Forwarded-Proto": "https"})))
            self.assertFalse(rate_limit.is_request_secure(_req("127.0.0.1", {"X-Forwarded-Proto": "http"})))
            self.assertFalse(rate_limit.is_request_secure(_req("127.0.0.1", {})))

    def test_uppercase_x_forwarded_proto_from_trusted_peer(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8"}):
            self.assertTrue(rate_limit.is_request_secure(_req("127.0.0.1", {"X-Forwarded-Proto": "HTTPS"})))
            self.assertTrue(rate_limit.is_request_secure(_req("127.0.0.1", {"X-Forwarded-Proto": " HtTpS "})))

    def test_comma_separated_x_forwarded_proto_uses_rightmost_non_empty_token(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8"}):
            self.assertTrue(rate_limit.is_request_secure(_req("127.0.0.1", {"X-Forwarded-Proto": "http, https"})))
            self.assertFalse(rate_limit.is_request_secure(_req("127.0.0.1", {"X-Forwarded-Proto": "https, http"})))
            self.assertTrue(rate_limit.is_request_secure(_req("127.0.0.1", {"X-Forwarded-Proto": "http, HTTPS, , "})))
            self.assertFalse(rate_limit.is_request_secure(_req("127.0.0.1", {"X-Forwarded-Proto": " , , "})))

            headers_spoofed = Headers([("X-Forwarded-Proto", "https"), ("X-Forwarded-Proto", "http")])
            self.assertFalse(rate_limit.is_request_secure(_req("127.0.0.1", headers_spoofed)))

            headers_proxied = Headers([("X-Forwarded-Proto", "http"), ("X-Forwarded-Proto", "https")])
            self.assertTrue(rate_limit.is_request_secure(_req("127.0.0.1", headers_proxied)))


class TestTrustedProxyHttpsEndpoints(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _lang_cookie_header(resp) -> str:
        cookies = resp.headers.getlist("Set-Cookie")
        lang_cookies = [c for c in cookies if c.startswith("lang=")]
        assert lang_cookies, f"Expected lang Set-Cookie header, got {cookies!r}"
        return lang_cookies[-1]

    async def test_untrusted_peer_spoofed_proto_omits_hsts_and_secure_cookie(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "10.0.0.1/32"}):
            client = app.test_client()
            scope_base = {"client": ("127.0.0.1", 12345)}
            resp = await client.get(
                "/preferences?lang=zh-CN",
                headers={"X-Forwarded-Proto": "https"},
                scope_base=scope_base,
            )
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("Strict-Transport-Security", resp.headers)
            lang_cookie = self._lang_cookie_header(resp)
            self.assertNotIn("; Secure", lang_cookie)
            self.assertIn("SameSite=Lax", lang_cookie)
            self.assertIn("Path=/", lang_cookie)
            self.assertIn("Max-Age=2592000", lang_cookie)

            tok = "e" * 64
            async with client.session_transaction() as sess:
                sess[CSRF_TOKEN_KEY] = tok
            post_resp = await client.post(
                "/set_lang",
                headers={"X-Forwarded-Proto": "https", "X-CSRF-Token": tok},
                form={"lang": "zh-CN"},
                scope_base=scope_base,
            )
            self.assertEqual(post_resp.status_code, 302)
            self.assertNotIn("Strict-Transport-Security", post_resp.headers)
            post_cookie = self._lang_cookie_header(post_resp)
            self.assertNotIn("; Secure", post_cookie)
            self.assertIn("SameSite=Lax", post_cookie)
            self.assertIn("Path=/", post_cookie)
            self.assertIn("Max-Age=2592000", post_cookie)

    async def test_trusted_peer_https_proto_sets_hsts_and_secure_cookie(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"trusted_proxies": "127.0.0.1/8"}):
            client = app.test_client()
            scope_base = {"client": ("127.0.0.1", 12345)}
            resp = await client.get(
                "/preferences?lang=zh-CN",
                headers={"X-Forwarded-Proto": "http, HTTPS"},
                scope_base=scope_base,
            )
            self.assertEqual(resp.status_code, 200)
            self.assertIn("Strict-Transport-Security", resp.headers)
            lang_cookie = self._lang_cookie_header(resp)
            self.assertIn("; Secure", lang_cookie)
            self.assertIn("SameSite=Lax", lang_cookie)
            self.assertIn("Path=/", lang_cookie)

            tok = "f" * 64
            async with client.session_transaction() as sess:
                sess[CSRF_TOKEN_KEY] = tok
            post_resp = await client.post(
                "/set_lang",
                headers={"X-Forwarded-Proto": "http, HTTPS", "X-CSRF-Token": tok},
                form={"lang": "zh-CN"},
                scope_base=scope_base,
            )
            self.assertEqual(post_resp.status_code, 302)
            self.assertIn("Strict-Transport-Security", post_resp.headers)
            post_cookie = self._lang_cookie_header(post_resp)
            self.assertIn("; Secure", post_cookie)
            self.assertIn("SameSite=Lax", post_cookie)
            self.assertIn("Path=/", post_cookie)


if __name__ == "__main__":
    unittest.main()
