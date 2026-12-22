# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import socket
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from miku.app import app
from miku.core import dns_cache
from miku.core.url_signing import sign_dash_track_url, sign_live_hls_url
from miku.dash import common as dash_common
from miku.dash import stream as dash_stream
from miku.media import proxy as media_proxy
from miku.media import res as media_res
from miku.media import transformers as media_transformers
from miku.media.stream import CdnConnectError, CdnConnection


async def _start_loopback_canary():
    hits: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        data = await reader.read(4096)
        hits.append(data)
        body = b"CANARY_SECRET_BODY"
        resp = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: application/octet-stream\r\n"
            + f"Content-Length: {len(body)}\r\n".encode()
            + b"Connection: close\r\n\r\n"
            + body
        )
        writer.write(resp)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port, hits


class TestAkamaiAllowlists(unittest.TestCase):
    def test_all_four_allowlists_reject_unrelated_akamai_and_accept_bilibili_mirrors(self):
        allowed_hosts = (
            "upos-hz-mirrorakam.akamaized.net",
            "upos-sz-mirrorakam.akamaized.net",
        )
        blocked_hosts = (
            "unrelated-tenant.akamaized.net",
            "akamaized.net",
            "evil-upos-hz-mirrorakam.akamaized.net",
            "sub.upos-hz-mirrorakam.akamaized.net",
        )

        allowlists = {
            "proxy": media_proxy._ALLOWED_PROXY_DOMAINS,
            "dash": dash_common._ALLOWED_DASH_DOMAINS,
            "subtitle": media_res._ALLOWED_SUBTITLE_SUFFIXES,
            "reply_emote": media_transformers._REPLY_EMOTE_DOMAINS,
        }

        for name, allowlist in allowlists.items():
            for host in allowed_hosts:
                with self.subTest(allowlist=name, host=host):
                    self.assertEqual(
                        dns_cache.is_allowed_url_host(f"https://{host}/x", allowlist),
                        host,
                    )
            for host in blocked_hosts:
                with self.subTest(allowlist=name, host=host):
                    self.assertIsNone(
                        dns_cache.is_allowed_url_host(f"https://{host}/x", allowlist),
                    )

        for host in allowed_hosts:
            self.assertEqual(
                media_transformers._parse_reply_media_target(f"https://{host}/emote.png"),
                (host, "/emote.png"),
            )
        for host in blocked_hosts:
            self.assertIsNone(
                media_transformers._parse_reply_media_target(f"https://{host}/emote.png"),
            )


class TestResolveSafePublicIps(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dns_cache.clear_cache()

    def tearDown(self):
        dns_cache.clear_cache()

    async def test_returns_deduplicated_ipv4_and_ipv6_ips(self):
        addr_infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:220:1:248:1893:25c8:1946", 0, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
        ]
        with patch.object(dns_cache.socket, "getaddrinfo", return_value=addr_infos):
            ips = await dns_cache.resolve_safe_public_ips(
                "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
                media_proxy._ALLOWED_PROXY_DOMAINS,
                use_dns_cache=False,
            )
        self.assertEqual(ips, ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"))

    async def test_rejects_mixed_public_and_private_ips(self):
        addr_infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
        ]
        with patch.object(dns_cache.socket, "getaddrinfo", return_value=addr_infos):
            ips = await dns_cache.resolve_safe_public_ips(
                "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
                media_proxy._ALLOWED_PROXY_DOMAINS,
                use_dns_cache=False,
            )
        self.assertIsNone(ips)


class TestCdnConnectionPinning(unittest.IsolatedAsyncioTestCase):
    async def test_pinned_direct_connect_falls_back_across_ips_and_preserves_host(self):
        server, port, hits = await _start_loopback_canary()
        try:
            loop = asyncio.get_running_loop()
            orig_sock_connect = loop.sock_connect
            attempted_addrs: list[tuple] = []

            async def fake_sock_connect(sock, address):
                attempted_addrs.append(address)
                if address[0] == "203.0.113.1":
                    raise ConnectionRefusedError("first pinned IP unreachable")
                return await orig_sock_connect(sock, address)

            with (
                patch.object(
                    socket,
                    "getaddrinfo",
                    side_effect=AssertionError("getaddrinfo must not be called when pinned_ips are provided"),
                ),
                patch.object(loop, "sock_connect", side_effect=fake_sock_connect),
            ):
                conn = CdnConnection(
                    f"http://upos-sz-mirrorali.bilivideo.com:{port}/seg.ts",
                    pinned_ips=("203.0.113.1", "127.0.0.1"),
                )
                try:
                    await conn.connect()
                    await conn.send_request()
                    resp = await conn.read_response_headers()
                    body = b"".join([chunk async for chunk in conn.iter_chunks()])
                finally:
                    await conn.close()

            self.assertEqual(attempted_addrs, [("203.0.113.1", port), ("127.0.0.1", port)])
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(body, b"CANARY_SECRET_BODY")
            self.assertEqual(len(hits), 1)
            self.assertIn(b"host: upos-sz-mirrorali.bilivideo.com\r\n", hits[0].lower())
        finally:
            server.close()
            await server.wait_closed()

    async def test_pinned_tls_preserves_server_hostname_and_supports_ipv6(self):
        loop = asyncio.get_running_loop()
        attempted: list[tuple] = []

        async def fake_sock_connect(sock, address):
            attempted.append((sock.family, address))
            if sock.family == socket.AF_INET6:
                raise OSError("IPv6 unreachable")

        fake_reader = MagicMock()
        fake_writer = MagicMock()
        fake_writer.close = MagicMock()
        fake_writer.wait_closed = AsyncMock()
        open_conn_mock = AsyncMock(return_value=(fake_reader, fake_writer))

        with (
            patch.object(
                socket,
                "getaddrinfo",
                side_effect=AssertionError("getaddrinfo must not be called for pinned TLS connect"),
            ),
            patch.object(loop, "sock_connect", side_effect=fake_sock_connect),
            patch("miku.media.stream.asyncio.open_connection", open_conn_mock),
        ):
            conn = CdnConnection(
                "https://upos-hz-mirrorakam.akamaized.net/video.m4s",
                pinned_ips=("2606:2800:220:1:248:1893:25c8:1946", "93.184.216.34"),
            )
            await conn.connect()
            await conn.close()

        self.assertEqual(attempted[0][0], socket.AF_INET6)
        self.assertEqual(attempted[0][1], ("2606:2800:220:1:248:1893:25c8:1946", 443, 0, 0))
        self.assertEqual(attempted[1][0], socket.AF_INET)
        self.assertEqual(attempted[1][1], ("93.184.216.34", 443))
        _, kwargs = open_conn_mock.call_args
        if "sock" in kwargs and kwargs["sock"] is not None:
            kwargs["sock"].close()
        self.assertEqual(kwargs["server_hostname"], "upos-hz-mirrorakam.akamaized.net")
        self.assertIsNotNone(kwargs["ssl"])

    async def test_empty_pinned_ips_raises_without_dns_lookup(self):
        with patch.object(
            socket,
            "getaddrinfo",
            side_effect=AssertionError("getaddrinfo must not be called for empty pinned_ips"),
        ):
            conn = CdnConnection("https://upos-sz-mirrorali.bilivideo.com/seg.m4s", pinned_ips=())
            with self.assertRaises(CdnConnectError):
                await conn.connect()


class TestDnsRebindingDefense(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dns_cache.clear_cache()

    def tearDown(self):
        dns_cache.clear_cache()

    async def test_live_hls_dns_rebinding_does_not_hit_loopback_canary(self):
        server, port, hits = await _start_loopback_canary()
        try:
            gai_calls = 0

            def rebinding_getaddrinfo(host, port_arg, *args, **kwargs):
                nonlocal gai_calls
                gai_calls += 1
                if gai_calls == 1:
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

            loop = asyncio.get_running_loop()
            orig_sock_connect = loop.sock_connect
            dialed_ips: list[str] = []

            async def spy_sock_connect(sock, address):
                dialed_ips.append(address[0])
                if address[0] == "93.184.216.34":
                    raise ConnectionRefusedError("offline test: public IP unreachable")
                return await orig_sock_connect(sock, address)

            target_url = f"http://upos-sz-mirrorali.bilivideo.com:{port}/seg.ts"
            signed = sign_live_hls_url(target_url)

            client = app.test_client()
            with (
                patch.object(socket, "getaddrinfo", side_effect=rebinding_getaddrinfo),
                patch.object(loop, "sock_connect", side_effect=spy_sock_connect),
                patch("miku.media.proxy.Network.get_media_proxy", return_value=None),
                patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
                patch("miku.media.proxy.asyncio.sleep", new=AsyncMock()),
            ):
                resp = await client.get(signed)
                body = await resp.get_data()

            self.assertNotEqual(resp.status_code, 200)
            self.assertNotIn(b"CANARY_SECRET_BODY", body)
            self.assertEqual(hits, [])
            self.assertTrue(dialed_ips)
            self.assertTrue(all(ip == "93.184.216.34" for ip in dialed_ips))
        finally:
            server.close()
            await server.wait_closed()

    async def test_proxy_video_dns_rebinding_does_not_hit_loopback_canary(self):
        server, port, hits = await _start_loopback_canary()
        try:
            gai_calls = 0

            def rebinding_getaddrinfo(host, port_arg, *args, **kwargs):
                nonlocal gai_calls
                gai_calls += 1
                if gai_calls == 1:
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

            loop = asyncio.get_running_loop()
            orig_sock_connect = loop.sock_connect
            dialed_ips: list[str] = []

            async def spy_sock_connect(sock, address):
                dialed_ips.append(address[0])
                if address[0] == "93.184.216.34":
                    raise ConnectionRefusedError("offline test: public IP unreachable")
                return await orig_sock_connect(sock, address)

            target_url = f"http://upos-sz-mirrorali.bilivideo.com:{port}/video.mp4"

            async def fake_redis_get(cache_name):
                if cache_name == "mikuinv_BV1xx411c7mD_0_80":
                    return target_url
                return None

            client = app.test_client()
            with (
                patch.object(socket, "getaddrinfo", side_effect=rebinding_getaddrinfo),
                patch.object(loop, "sock_connect", side_effect=spy_sock_connect),
                patch("miku.media.proxy.appredis.get", side_effect=fake_redis_get),
                patch("miku.media.proxy.Network.get_media_proxy", return_value=None),
                patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
                patch("miku.media.proxy.asyncio.sleep", new=AsyncMock()),
            ):
                resp = await client.get("/proxy/video/BV1xx411c7mD_0_80")
                body = await resp.get_data()

            self.assertNotEqual(resp.status_code, 200)
            self.assertNotIn(b"CANARY_SECRET_BODY", body)
            self.assertEqual(hits, [])
            self.assertTrue(dialed_ips)
            self.assertTrue(all(ip == "93.184.216.34" for ip in dialed_ips))
        finally:
            server.close()
            await server.wait_closed()

    async def test_proxy_dash_dns_rebinding_does_not_hit_loopback_canary(self):
        server, port, hits = await _start_loopback_canary()
        try:
            gai_calls = 0

            def rebinding_getaddrinfo(host, port_arg, *args, **kwargs):
                nonlocal gai_calls
                gai_calls += 1
                if gai_calls == 1:
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

            loop = asyncio.get_running_loop()
            orig_sock_connect = loop.sock_connect
            dialed_ips: list[str] = []

            async def spy_sock_connect(sock, address):
                dialed_ips.append(address[0])
                if address[0] == "93.184.216.34":
                    raise ConnectionRefusedError("offline test: public IP unreachable")
                return await orig_sock_connect(sock, address)

            target_url = f"http://upos-sz-mirrorali.bilivideo.com:{port}/track.m4s"
            dash_data = {
                "dash": {
                    "video": [
                        {
                            "id": 80,
                            "codecid": 7,
                            "base_url": target_url,
                            "backup_url": [],
                        }
                    ],
                    "audio": [],
                }
            }

            client = app.test_client()
            with (
                patch.object(socket, "getaddrinfo", side_effect=rebinding_getaddrinfo),
                patch.object(loop, "sock_connect", side_effect=spy_sock_connect),
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value=dash_data)),
                patch.object(dash_stream, "_synthesize_dash_mirrors", return_value=([], [])),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={"user-agent": "ua"})),
                patch("miku.dash.stream.Network.get_media_proxy", return_value=None),
            ):
                dash_url = sign_dash_track_url("BV1xx411c7mD", 0, "video", 80, 7)
                resp = await client.get(
                    dash_url,
                    headers={"Range": "bytes=0-1023"},
                )
                body = await resp.get_data()

            self.assertNotEqual(resp.status_code, 200)
            self.assertNotEqual(resp.status_code, 206)
            self.assertNotIn(b"CANARY_SECRET_BODY", body)
            self.assertEqual(hits, [])
            self.assertTrue(dialed_ips)
            self.assertTrue(all(ip == "93.184.216.34" for ip in dialed_ips))
        finally:
            server.close()
            await server.wait_closed()


if __name__ == "__main__":
    unittest.main()
