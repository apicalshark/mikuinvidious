# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpcore
import httpx
import miku.core.dns_cache as dns_cache
import miku.dash.common as dash_common
import miku.dash.download_track as dash_download_track
import miku.dash.stream as dash_stream
import miku.media.proxy as proxy
import miku.media.res as res
import miku.media.transformers as transformers
from miku.app import app
from miku.core.url_signing import sign_live_hls_url, sign_pic_target, sign_subtitle_vtt_url
from miku.media.stream import _TLS_CONTEXT, CdnConnectError, CdnConnection
from miku.services.network import Network, PinnedAsyncNetworkBackend


class TestResolveSafePublicIpsAndAllowlists(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        dns_cache.clear_cache()

    async def test_resolve_safe_public_ips_returns_host_and_deduped_ips(self):
        infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", 0, 0, 0)),
        ]
        with patch.object(dns_cache.socket, "getaddrinfo", return_value=infos):
            result = await dns_cache.resolve_safe_public_ips(
                "https://UPOS-SZ-MIRRORALI.BILIVIDEO.COM./seg.m4s",
                (".bilivideo.com",),
                use_dns_cache=False,
            )
            self.assertEqual(
                result,
                ("upos-sz-mirrorali.bilivideo.com", ("93.184.216.34", "2606:4700:4700::1111")),
            )
            self.assertTrue(
                await dns_cache.is_safe_public_url(
                    "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
                    (".bilivideo.com",),
                    use_dns_cache=False,
                )
            )

    async def test_resolve_safe_public_ips_rejects_mixed_private_ip(self):
        infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
        ]
        with patch.object(dns_cache.socket, "getaddrinfo", return_value=infos):
            self.assertIsNone(
                await dns_cache.resolve_safe_public_ips(
                    "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
                    (".bilivideo.com",),
                    use_dns_cache=False,
                )
            )
            self.assertFalse(
                await dns_cache.is_safe_public_url(
                    "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
                    (".bilivideo.com",),
                    use_dns_cache=False,
                )
            )

    def test_akamai_allowlists_reject_unrelated_tenants_and_accept_bilibili_mirrors(self):
        allowlists = {
            "proxy": dns_cache.ALLOWED_PROXY_DOMAINS,
            "dash": dash_common._ALLOWED_DASH_DOMAINS,
            "subtitle": res._ALLOWED_SUBTITLE_SUFFIXES,
        }
        for name, allowlist in allowlists.items():
            with self.subTest(allowlist=name):
                self.assertIsNone(dns_cache.is_allowed_url_host("https://unrelated-tenant.akamaized.net/x", allowlist))
                self.assertIsNone(
                    dns_cache.is_allowed_url_host("https://evil.upos-hz-mirrorakam.akamaized.net/x", allowlist)
                )
                self.assertIsNone(dns_cache.is_allowed_url_host("https://akamaized.net/x", allowlist))
                self.assertEqual(
                    dns_cache.is_allowed_url_host("https://upos-hz-mirrorakam.akamaized.net/x", allowlist),
                    "upos-hz-mirrorakam.akamaized.net",
                )
                self.assertEqual(
                    dns_cache.is_allowed_url_host("https://upos-sz-mirrorakam.akamaized.net/x", allowlist),
                    "upos-sz-mirrorakam.akamaized.net",
                )

        self.assertIsNone(transformers._parse_reply_media_target("https://unrelated-tenant.akamaized.net/a.png"))
        self.assertIsNotNone(transformers._parse_reply_media_target("https://upos-hz-mirrorakam.akamaized.net/a.png"))
        self.assertIsNone(
            dns_cache.is_allowed_url_host("https://i0.hdslb.com/a\nb.jpg", dns_cache.ALLOWED_PROXY_DOMAINS)
        )
        self.assertIsNone(
            dns_cache.is_allowed_url_host("https://i0.hdslb.com/a\x7fb.jpg", dns_cache.ALLOWED_PROXY_DOMAINS)
        )
        self.assertIsNone(
            dns_cache.is_allowed_url_host("https://i0.hdslb.com/a b.jpg", dns_cache.ALLOWED_PROXY_DOMAINS)
        )
        self.assertEqual(
            dns_cache.is_allowed_url_host("https://hdslb.com/a.jpg", [".hdslb.com"]),
            "hdslb.com",
        )

    async def test_resolve_safe_url_ips_default_and_patched_checker_paths(self):
        async def default_checker(_url: str) -> bool:
            raise AssertionError("default checker should not be invoked directly")

        infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        with patch.object(dns_cache.socket, "getaddrinfo", return_value=infos):
            self.assertEqual(
                await dns_cache.resolve_safe_url_ips(
                    "https://i0.hdslb.com/a.jpg",
                    dns_cache.ALLOWED_PROXY_DOMAINS,
                    active_checker=default_checker,
                    default_checker=default_checker,
                    use_dns_cache=False,
                ),
                (True, "i0.hdslb.com", ("93.184.216.34",)),
            )
            self.assertEqual(
                await dns_cache.resolve_safe_url_ips(
                    "https://evil.example.com/a.jpg",
                    dns_cache.ALLOWED_PROXY_DOMAINS,
                    active_checker=default_checker,
                    default_checker=default_checker,
                    use_dns_cache=False,
                ),
                (False, None, None),
            )

        self.assertEqual(
            await dns_cache.resolve_safe_url_ips(
                "https://i0.hdslb.com/a.jpg",
                dns_cache.ALLOWED_PROXY_DOMAINS,
                active_checker=default_checker,
                default_checker=default_checker,
                use_dns_cache=False,
                resolve_dns=False,
            ),
            (True, "i0.hdslb.com", None),
        )

        patched_checker = AsyncMock(return_value=True)
        with patch.object(dns_cache, "resolve_safe_public_ips", side_effect=AssertionError("should not resolve")):
            self.assertEqual(
                await dns_cache.resolve_safe_url_ips(
                    "https://evil.example.com/a.jpg",
                    dns_cache.ALLOWED_PROXY_DOMAINS,
                    active_checker=patched_checker,
                    default_checker=default_checker,
                ),
                (True, None, None),
            )
        patched_checker.assert_awaited_once_with("https://evil.example.com/a.jpg")

    async def test_warm_dns_cache_hits_skip_is_public_ip_and_revalidate_on_entry_change(self):
        infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", 0, 0, 0)),
        ]
        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=infos) as mock_gai,
            patch.object(dns_cache, "is_public_ip", wraps=dns_cache.is_public_ip) as mock_public,
        ):
            first = await dns_cache.resolve_safe_public_ips(
                "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
                (".bilivideo.com",),
                use_dns_cache=True,
            )
            self.assertEqual(first, ("upos-sz-mirrorali.bilivideo.com", ("93.184.216.34", "2606:4700:4700::1111")))
            self.assertEqual(mock_gai.call_count, 1)
            self.assertEqual(mock_public.call_count, 2)

            # Warm hit should skip both getaddrinfo and is_public_ip
            second = await dns_cache.resolve_safe_public_ips(
                "https://upos-sz-mirrorali.bilivideo.com/seg2.m4s",
                (".bilivideo.com",),
                use_dns_cache=True,
            )
            self.assertEqual(second, first)
            self.assertEqual(mock_gai.call_count, 1)
            self.assertEqual(mock_public.call_count, 2)

            # Mutating _cache to a new addr_infos object invalidates _validated_ips
            ts, _old = dns_cache._cache["upos-sz-mirrorali.bilivideo.com"]
            new_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
            dns_cache._cache["upos-sz-mirrorali.bilivideo.com"] = (ts, new_infos)
            third = await dns_cache.resolve_safe_public_ips(
                "https://upos-sz-mirrorali.bilivideo.com/seg3.m4s",
                (".bilivideo.com",),
                use_dns_cache=True,
            )
            self.assertIsNone(third)
            self.assertEqual(mock_public.call_count, 3)

    async def test_dns_cache_enforces_capacity_lru_and_expiry_bounds(self):
        infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        now = 1000.0
        with (
            patch.object(dns_cache, "DNS_CACHE_MAX_ENTRIES", 3),
            patch.object(dns_cache.time, "monotonic", side_effect=lambda: now),
            patch.object(dns_cache.socket, "getaddrinfo", return_value=infos),
        ):
            for idx in range(3):
                await dns_cache.resolve_safe_public_ips(
                    f"https://h{idx}.bilivideo.com/seg.m4s",
                    (".bilivideo.com",),
                    use_dns_cache=True,
                )
            self.assertEqual(
                list(dns_cache._cache.keys()), ["h0.bilivideo.com", "h1.bilivideo.com", "h2.bilivideo.com"]
            )

            # Warm hit on h0 promotes it to MRU so h1 becomes the LRU victim
            await dns_cache.resolve_safe_public_ips(
                "https://h0.bilivideo.com/seg.m4s",
                (".bilivideo.com",),
                use_dns_cache=True,
            )
            await dns_cache.resolve_safe_public_ips(
                "https://h3.bilivideo.com/seg.m4s",
                (".bilivideo.com",),
                use_dns_cache=True,
            )
            self.assertEqual(len(dns_cache._cache), 3)
            self.assertNotIn("h1.bilivideo.com", dns_cache._cache)
            self.assertNotIn("h1.bilivideo.com", dns_cache._validated_ips)
            self.assertIn("h0.bilivideo.com", dns_cache._cache)
            self.assertIn("h3.bilivideo.com", dns_cache._cache)

            # Advance past DNS_CACHE_TTL + DNS_STALE_GRACE to purge expired entries on next write
            now += dns_cache.DNS_CACHE_TTL + dns_cache.DNS_STALE_GRACE + 1.0
            await dns_cache.resolve_safe_public_ips(
                "https://h4.bilivideo.com/seg.m4s",
                (".bilivideo.com",),
                use_dns_cache=True,
            )
            self.assertEqual(list(dns_cache._cache.keys()), ["h4.bilivideo.com"])
            self.assertEqual(list(dns_cache._validated_ips.keys()), ["h4.bilivideo.com"])

            dns_cache.clear_cache()
            self.assertEqual(len(dns_cache._cache), 0)
            self.assertEqual(len(dns_cache._validated_ips), 0)


class TestCdnConnectionPinning(unittest.IsolatedAsyncioTestCase):
    async def test_direct_tls_dials_pinned_ip_and_preserves_sni_and_host(self):
        calls = []
        fake_writer = MagicMock()
        fake_writer.write = MagicMock()
        fake_writer.drain = AsyncMock()
        fake_writer.close = MagicMock()
        fake_writer.wait_closed = AsyncMock()
        fake_reader = MagicMock()

        async def fake_open(host, port, **kwargs):
            calls.append((host, port, kwargs))
            return fake_reader, fake_writer

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            pinned_ips=("93.184.216.34",),
        )
        with patch("miku.media.stream.asyncio.open_connection", side_effect=fake_open):
            await conn.connect()
            await conn.send_request()

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "93.184.216.34")
        self.assertEqual(calls[0][1], 443)
        self.assertIs(calls[0][2]["ssl"], _TLS_CONTEXT)
        self.assertEqual(calls[0][2]["server_hostname"], "upos-sz-mirrorali.bilivideo.com")

        sent = fake_writer.write.call_args[0][0].decode()
        self.assertIn("host: upos-sz-mirrorali.bilivideo.com\r\n", sent)

    async def test_direct_failover_across_pinned_ips_and_ipv6(self):
        attempted = []
        fake_writer = MagicMock()
        fake_reader = MagicMock()

        async def fake_open(host, port, **kwargs):
            attempted.append((host, port, kwargs.get("server_hostname")))
            if len(attempted) == 1:
                raise OSError("first ip unreachable")
            return fake_reader, fake_writer

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            pinned_ips=("2606:4700:4700::1111", "93.184.216.34"),
        )
        with patch("miku.media.stream.asyncio.open_connection", side_effect=fake_open):
            await conn.connect()

        self.assertEqual(
            attempted,
            [
                ("2606:4700:4700::1111", 443, "upos-sz-mirrorali.bilivideo.com"),
                ("93.184.216.34", 443, "upos-sz-mirrorali.bilivideo.com"),
            ],
        )

    async def test_http_connect_proxy_sends_hostname_not_pinned_ip_and_preserves_sni(self):
        writes = []
        fake_writer = MagicMock()
        fake_writer.write = MagicMock(side_effect=writes.append)
        fake_writer.drain = AsyncMock()
        fake_writer.start_tls = AsyncMock()
        fake_reader = MagicMock()
        fake_reader.readline = AsyncMock(side_effect=[b"HTTP/1.1 200 Connection Established\r\n", b"\r\n"])

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            proxy_url="http://127.0.0.1:8080",
            pinned_ips=("93.184.216.34",),
        )
        with patch(
            "miku.media.stream.asyncio.open_connection",
            AsyncMock(return_value=(fake_reader, fake_writer)),
        ) as mock_open:
            await conn.connect()

        mock_open.assert_awaited_once_with("127.0.0.1", 8080)
        connect_req = writes[0].decode()
        self.assertTrue(connect_req.startswith("CONNECT upos-sz-mirrorali.bilivideo.com:443 HTTP/1.1\r\n"))
        self.assertIn("Host: upos-sz-mirrorali.bilivideo.com:443\r\n", connect_req)
        self.assertNotIn("93.184.216.34", connect_req)
        fake_writer.start_tls.assert_awaited_once_with(
            _TLS_CONTEXT,
            server_hostname="upos-sz-mirrorali.bilivideo.com",
        )

    async def test_socks5_proxy_sends_domain_atyp_0x03_not_pinned_ip_and_preserves_sni(self):
        for proxy_url in ("socks5://127.0.0.1:1080", "socks5h://127.0.0.1:1080"):
            with self.subTest(proxy_url=proxy_url):
                writes = []
                fake_writer = MagicMock()
                fake_writer.write = MagicMock(side_effect=writes.append)
                fake_writer.drain = AsyncMock()
                fake_writer.start_tls = AsyncMock()
                fake_reader = MagicMock()
                fake_reader.readexactly = AsyncMock(
                    side_effect=[b"\x05\x00", b"\x05\x00\x00\x01", b"\x00\x00\x00\x00\x00\x00"]
                )

                conn = CdnConnection(
                    "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
                    proxy_url=proxy_url,
                    pinned_ips=("93.184.216.34",),
                )
                with patch(
                    "miku.media.stream.asyncio.open_connection",
                    AsyncMock(return_value=(fake_reader, fake_writer)),
                ) as mock_open:
                    await conn.connect()

                mock_open.assert_awaited_once_with("127.0.0.1", 1080)
                req_packet = writes[1]
                host_bytes = b"upos-sz-mirrorali.bilivideo.com"
                self.assertEqual(req_packet[:4], bytes([5, 1, 0, 3]))
                self.assertEqual(req_packet[4], len(host_bytes))
                self.assertEqual(req_packet[5:-2], host_bytes)
                self.assertEqual(req_packet[-2:], (443).to_bytes(2, "big"))
                fake_writer.start_tls.assert_awaited_once_with(
                    _TLS_CONTEXT,
                    server_hostname="upos-sz-mirrorali.bilivideo.com",
                )

    async def test_proxied_ssrf_validators_skip_local_dns_and_preserve_allowlist_guards(self):
        with (
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=AssertionError("local DNS leaked")),
            patch.object(Network, "get_media_proxy", return_value="socks5h://127.0.0.1:1080"),
        ):
            ok, host, ips = await proxy._resolve_safe_proxy_ips("https://upos-sz-mirrorali.bilivideo.com/seg.m4s")
            self.assertTrue(ok)
            self.assertEqual(host, "upos-sz-mirrorali.bilivideo.com")
            self.assertIsNone(ips)

            self.assertEqual(
                await dash_common._resolve_safe_dash_ips("https://upos-sz-mirrorali.bilivideo.com/seg.m4s"),
                ("upos-sz-mirrorali.bilivideo.com", ()),
            )
            sub_ok, sub_host, sub_ips = await res._resolve_safe_subtitle_ips("https://aisubtitle.hdslb.com/sub.json")
            self.assertTrue(sub_ok)
            self.assertEqual(sub_host, "aisubtitle.hdslb.com")
            self.assertIsNone(sub_ips)

            for bad_url in (
                "https://127.0.0.1/seg.m4s",
                "https://localhost/seg.m4s",
                "https://evil.example.com/seg.m4s",
                "https://169.254.169.254/latest/meta-data",
            ):
                bad_ok, _, _ = await proxy._resolve_safe_proxy_ips(bad_url)
                self.assertFalse(bad_ok, bad_url)
                self.assertIsNone(await dash_common._resolve_safe_dash_ips(bad_url), bad_url)
                bad_sub_ok, _, _ = await res._resolve_safe_subtitle_ips(bad_url)
                self.assertFalse(bad_sub_ok, bad_url)

            self.assertIsNone(
                await dns_cache.resolve_safe_public_ips("https://127.0.0.1/x", ("127.0.0.1",), resolve_dns=False)
            )
            self.assertIsNone(
                await dns_cache.resolve_safe_public_ips("https://localhost/x", ("localhost",), resolve_dns=False)
            )

    async def test_empty_pinned_ips_raises_connect_error(self):
        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            pinned_ips=(),
        )
        with (
            dns_cache.pinned_dns_context("upos-sz-mirrorali.bilivideo.com", ("93.184.216.34",)),
            patch("miku.media.stream.asyncio.open_connection", AsyncMock()) as mock_open,
        ):
            with self.assertRaises(CdnConnectError):
                await conn.connect()
        mock_open.assert_not_awaited()

    async def test_connect_cancelled_cleans_up_partial_writer(self):
        fake_writer = MagicMock()
        fake_writer.close = MagicMock()
        fake_writer.wait_closed = AsyncMock()
        fake_reader = MagicMock()

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            proxy_url="http://127.0.0.1:8080",
            pinned_ips=("93.184.216.34", "1.1.1.1"),
        )
        with (
            patch(
                "miku.media.stream.asyncio.open_connection",
                AsyncMock(return_value=(fake_reader, fake_writer)),
            ) as mock_open,
            patch(
                "miku.media.stream._http_connect_tunnel",
                AsyncMock(side_effect=asyncio.CancelledError()),
            ),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await conn.connect()

        mock_open.assert_awaited_once_with("127.0.0.1", 8080)
        fake_writer.close.assert_called_once()
        fake_writer.wait_closed.assert_awaited_once()
        self.assertIsNone(conn._writer)
        self.assertIsNone(conn._reader)


class TestPinnedNetworkBackend(unittest.IsolatedAsyncioTestCase):
    async def test_pinned_backend_dials_pinned_ips_with_failover(self):
        dialed = []
        sentinel_stream = object()

        class _FakeInner(httpcore.AsyncNetworkBackend):
            async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
                dialed.append((host, port))
                if len(dialed) == 1:
                    raise httpcore.ConnectError("first ip failed")
                return sentinel_stream

            async def connect_unix_socket(self, path, timeout=None, socket_options=None):
                raise NotImplementedError

            async def sleep(self, seconds):
                await asyncio.sleep(seconds)

        backend = PinnedAsyncNetworkBackend(_FakeInner())
        with dns_cache.pinned_dns_context("i0.hdslb.com", ("93.184.216.34", "1.1.1.1")):
            stream = await backend.connect_tcp("i0.hdslb.com", 443)

        self.assertIs(stream, sentinel_stream)
        self.assertEqual(dialed, [("93.184.216.34", 443), ("1.1.1.1", 443)])

    async def test_has_ready_h2_connection_preserved_with_pinned_backend(self):
        client = httpx.AsyncClient(http2=True, trust_env=False)
        try:
            pool = client._transport._pool
            pool._network_backend = PinnedAsyncNetworkBackend(pool._network_backend)
            origin = httpcore.Origin(b"https", b"i0.hdslb.com", 443)
            fake_conn = MagicMock()
            fake_conn.can_handle_request.side_effect = lambda o: o == origin
            fake_conn.is_closed.return_value = False
            fake_conn.has_expired.return_value = False
            fake_conn._connected = True
            fake_conn._connection = SimpleNamespace(_h2_state=object())
            fake_conn.is_available.return_value = True
            fake_conn.aclose = AsyncMock()
            pool._connections.append(fake_conn)

            self.assertTrue(proxy._has_ready_h2_connection(client, "https://i0.hdslb.com/bfs/test.jpg"))
        finally:
            await client.aclose()


class TestDnsRebindingRegressions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dns_cache.clear_cache()
        self.loopback_hits = 0

        async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            self.loopback_hits += 1
            await reader.read(1024)
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/plain\r\n"
                b"Content-Length: 15\r\n"
                b"Connection: close\r\n\r\n"
                b"LOOPBACK_CANARY"
            )
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        self.server = await asyncio.start_server(_handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        dns_cache.clear_cache()

    async def test_live_hls_dns_rebinding_never_hits_loopback(self):
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        loopback_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        gai_calls = 0

        def rebinding_getaddrinfo(host, *args, **kwargs):
            nonlocal gai_calls
            gai_calls += 1
            return public_info if gai_calls == 1 else loopback_info

        dialed_hosts = []
        real_open = asyncio.open_connection

        async def guard_open(host, port, **kwargs):
            dialed_hosts.append((host, port))
            if host == "93.184.216.34":
                raise OSError("blocked synthetic public IP in offline test")
            return await real_open(host, port, **kwargs)

        target = f"http://upos-sz-mirrorali.bilivideo.com:{self.port}/seg.ts"
        signed = sign_live_hls_url(target)
        client = app.test_client()
        with (
            patch("socket.getaddrinfo", side_effect=rebinding_getaddrinfo),
            patch("miku.media.stream.asyncio.open_connection", side_effect=guard_open),
            patch("miku.media.proxy.Network.get_media_proxy", return_value=None),
            patch("miku.media.proxy.TicketManager.get_ticket", AsyncMock(return_value="tkt")),
            patch("miku.media.proxy.asyncio.sleep", AsyncMock()),
        ):
            resp = await client.get(signed)
            body = await resp.get_data()

        self.assertEqual(self.loopback_hits, 0)
        self.assertNotEqual(resp.status_code, 200)
        self.assertNotIn(b"LOOPBACK_CANARY", body)
        self.assertTrue(dialed_hosts)
        self.assertTrue(all(h == "93.184.216.34" for h, _ in dialed_hosts))

    async def test_proxy_pic_dns_rebinding_never_hits_loopback(self):
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        loopback_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        gai_calls = 0

        def rebinding_getaddrinfo(host, *args, **kwargs):
            nonlocal gai_calls
            gai_calls += 1
            return public_info if gai_calls == 1 else loopback_info

        dialed_hosts = []
        image_client = httpx.AsyncClient(http2=True, trust_env=False)
        real_inner = image_client._transport._pool._network_backend

        class _SpyInner(httpcore.AsyncNetworkBackend):
            async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
                dialed_hosts.append((host, port))
                if host == "93.184.216.34":
                    raise httpcore.ConnectError("blocked synthetic public IP in offline test")
                return await real_inner.connect_tcp(
                    host=host,
                    port=port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )

            async def connect_unix_socket(self, path, timeout=None, socket_options=None):
                return await real_inner.connect_unix_socket(path, timeout=timeout, socket_options=socket_options)

            async def sleep(self, seconds):
                await real_inner.sleep(seconds)

        image_client._transport._pool._network_backend = PinnedAsyncNetworkBackend(_SpyInner())
        signed_path = sign_pic_target(f"i0.hdslb.com:{self.port}/cover.jpg")
        try:
            with (
                patch("socket.getaddrinfo", side_effect=rebinding_getaddrinfo),
                patch("miku.media.proxy.image_cache.get", AsyncMock(return_value=None)),
                patch("miku.media.proxy.Network.get_image_client", AsyncMock(return_value=image_client)),
            ):
                resp = await proxy.render_proxy_pic(signed_path)
                body = await resp.get_data()
        finally:
            await image_client.aclose()
            proxy._negative_cache.clear()

        self.assertEqual(self.loopback_hits, 0)
        self.assertNotEqual(resp.status_code, 200)
        self.assertNotIn(b"LOOPBACK_CANARY", body)
        self.assertEqual(dialed_hosts, [("93.184.216.34", self.port)])

    async def test_subtitle_dns_rebinding_never_hits_loopback(self):
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        loopback_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        gai_calls = 0

        def rebinding_getaddrinfo(host, *args, **kwargs):
            nonlocal gai_calls
            gai_calls += 1
            return public_info if gai_calls == 1 else loopback_info

        dialed_hosts = []
        sub_client = httpx.AsyncClient(http2=False, trust_env=False)
        real_inner = sub_client._transport._pool._network_backend

        class _SpyInner(httpcore.AsyncNetworkBackend):
            async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
                dialed_hosts.append((host, port))
                if host == "93.184.216.34":
                    raise httpcore.ConnectError("blocked synthetic public IP in offline test")
                return await real_inner.connect_tcp(
                    host=host,
                    port=port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )

            async def connect_unix_socket(self, path, timeout=None, socket_options=None):
                return await real_inner.connect_unix_socket(path, timeout=timeout, socket_options=socket_options)

            async def sleep(self, seconds):
                await real_inner.sleep(seconds)

        sub_client._transport._pool._network_backend = PinnedAsyncNetworkBackend(_SpyInner())
        fake_cred = MagicMock(sessdata="s123")
        fake_video = MagicMock()
        fake_video.get_subtitle_meta = AsyncMock(
            return_value=[{"lan": "zh-CN", "subtitle_url": f"https://aisubtitle.hdslb.com:{self.port}/sub.json"}]
        )
        res._subtitle_neg_cache.clear()
        dns_cache.clear_cache()
        fake_pipe = MagicMock()
        fake_pipe.setex = MagicMock()
        fake_pipe.execute = AsyncMock(return_value=[])
        try:
            with (
                patch("socket.getaddrinfo", side_effect=rebinding_getaddrinfo),
                patch.object(res.shared, "appcred", fake_cred),
                patch.object(res.appredis, "get", AsyncMock(return_value=None)),
                patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
                patch.object(res.appredis, "pipeline", MagicMock(return_value=fake_pipe)),
                patch.object(res, "make_video", return_value=fake_video),
                patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=sub_client)),
            ):
                vtt_path = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN")
                vtt_sig = vtt_path.split("/")[4]
                async with app.test_request_context(vtt_path):
                    resp = await res.subtitle_vtt_res("BV1xx411c7mD", "0", "zh-CN", sig=vtt_sig)
        finally:
            await sub_client.aclose()
            res._subtitle_neg_cache.clear()
            dns_cache.clear_cache()

        self.assertEqual(self.loopback_hits, 0)
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(dialed_hosts, [("93.184.216.34", self.port)])

    async def test_dash_dns_rebinding_never_hits_loopback(self):
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        loopback_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        gai_calls = 0

        def rebinding_getaddrinfo(host, *args, **kwargs):
            nonlocal gai_calls
            gai_calls += 1
            return public_info if gai_calls == 1 else loopback_info

        dialed = []
        real_open = asyncio.open_connection

        async def guard_open(host, port, **kwargs):
            dialed.append((host, port, kwargs.get("server_hostname")))
            if host == "93.184.216.34":
                raise OSError("blocked synthetic public IP in offline test")
            return await real_open(host, port, **kwargs)

        url = f"https://upos-sz-mirrorali.bilivideo.com:{self.port}/track.m4s"
        with (
            patch("socket.getaddrinfo", side_effect=rebinding_getaddrinfo),
            patch("miku.media.stream.asyncio.open_connection", side_effect=guard_open),
        ):
            self.assertTrue(await dash_common._is_safe_dash_url_async(url))
            with self.assertRaises(OSError):
                await dash_stream._fetch_dash_attempt(url, {}, "")

        self.assertEqual(self.loopback_hits, 0)
        self.assertEqual(dialed, [("93.184.216.34", self.port, "upos-sz-mirrorali.bilivideo.com")])

    async def test_open_cdn_track_unallowlisted_url_fails_closed(self):
        with patch("miku.media.stream.asyncio.open_connection", AsyncMock()) as mock_open:
            with self.assertRaises(CdnConnectError):
                await dash_download_track._open_cdn_track(f"http://127.0.0.1:{self.port}/track.m4s", {}, "")
        mock_open.assert_not_awaited()
        self.assertEqual(self.loopback_hits, 0)

    async def test_fetch_dash_attempt_unallowlisted_url_fails_closed(self):
        with patch("miku.media.stream.asyncio.open_connection", AsyncMock()) as mock_open:
            with self.assertRaises(CdnConnectError):
                await dash_stream._fetch_dash_attempt(f"http://127.0.0.1:{self.port}/track.m4s", {}, "")
        mock_open.assert_not_awaited()
        self.assertEqual(self.loopback_hits, 0)

    async def test_redirect_revalidates_allowlist_and_pins_new_hop(self):
        seen_pins = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen_pins.append((str(req.url), dns_cache.get_pinned_ips(req.url.host)))
            if req.url.host == "i0.hdslb.com":
                return httpx.Response(302, headers={"Location": "https://unrelated-tenant.akamaized.net/evil.jpg"})
            return httpx.Response(200, headers={"Content-Type": "image/jpeg"}, content=b"\xff\xd8\xff")

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            with dns_cache.pinned_dns_context("i0.hdslb.com", ("93.184.216.34",)):
                result, should_retry = await proxy._fetch_image_once(
                    client,
                    "https://i0.hdslb.com/a.jpg",
                    "https://i0.hdslb.com/a.jpg",
                    {},
                    can_retry=False,
                )
        finally:
            await client.aclose()

        self.assertFalse(should_retry)
        self.assertIsNotNone(result)
        self.assertEqual(result.status, 403)
        self.assertEqual(seen_pins, [("https://i0.hdslb.com/a.jpg", ("93.184.216.34",))])

    async def test_network_clients_install_pinned_backend(self):
        Network.set_proxy(None)
        Network.set_media_proxy(None)
        try:
            api_client = await Network.get_async_client()
            media_client = await Network.get_media_async_client()
            image_client = await Network.get_image_client()
            self.assertIsInstance(api_client._transport._pool._network_backend, PinnedAsyncNetworkBackend)
            self.assertIsInstance(media_client._transport._pool._network_backend, PinnedAsyncNetworkBackend)
            self.assertIsInstance(image_client._transport._pool._network_backend, PinnedAsyncNetworkBackend)
        finally:
            Network.set_proxy(None)
            Network.set_media_proxy(None)


class TestHappyEyeballsDialing(unittest.IsolatedAsyncioTestCase):
    def test_interleave_ip_families_dual_stack_and_single_family(self):
        from miku.media.stream import interleave_ip_families

        self.assertEqual(
            interleave_ip_families(["93.184.216.34", "1.1.1.1", "2606:4700:4700::1111", "2001:4860:4860::8888"]),
            ["2606:4700:4700::1111", "93.184.216.34", "2001:4860:4860::8888", "1.1.1.1"],
        )
        self.assertEqual(
            interleave_ip_families(["93.184.216.34", "1.1.1.1", "8.8.8.8"]),
            ["93.184.216.34", "1.1.1.1", "8.8.8.8"],
        )
        self.assertEqual(
            interleave_ip_families(["2606:4700:4700::1111", "2001:4860:4860::8888"]),
            ["2606:4700:4700::1111", "2001:4860:4860::8888"],
        )

    async def test_cdn_connection_stalled_first_ip_fails_over_and_cancels_loser(self):
        attempted = []
        first_cancelled = asyncio.Event()
        win_reader, win_writer = MagicMock(), MagicMock()

        async def fake_open(host, port, **kwargs):
            attempted.append((host, port, kwargs.get("server_hostname")))
            if host == "2606:4700:4700::1111":
                try:
                    await asyncio.sleep(5.0)
                except asyncio.CancelledError:
                    first_cancelled.set()
                    raise
            return win_reader, win_writer

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            connect_timeout=2.0,
            pinned_ips=("93.184.216.34", "2606:4700:4700::1111"),
        )
        with (
            patch("miku.media.stream.HAPPY_EYEBALLS_STAGGER_DELAY", 0.02),
            patch("miku.media.stream.asyncio.open_connection", side_effect=fake_open),
        ):
            await conn.connect()

        self.assertIs(conn._reader, win_reader)
        self.assertIs(conn._writer, win_writer)
        self.assertTrue(first_cancelled.is_set())
        self.assertEqual(
            attempted,
            [
                ("2606:4700:4700::1111", 443, "upos-sz-mirrorali.bilivideo.com"),
                ("93.184.216.34", 443, "upos-sz-mirrorali.bilivideo.com"),
            ],
        )

    async def test_cdn_connection_fast_failing_first_ip_dials_second_immediately(self):
        import time

        attempted = []
        win_reader, win_writer = MagicMock(), MagicMock()

        async def fake_open(host, port, **kwargs):
            attempted.append(host)
            if host == "2606:4700:4700::1111":
                raise ConnectionRefusedError("fast refusal")
            return win_reader, win_writer

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            connect_timeout=2.0,
            pinned_ips=("2606:4700:4700::1111", "93.184.216.34"),
        )
        t0 = time.monotonic()
        with (
            patch("miku.media.stream.HAPPY_EYEBALLS_STAGGER_DELAY", 1.0),
            patch("miku.media.stream.asyncio.open_connection", side_effect=fake_open),
        ):
            await conn.connect()
        elapsed = time.monotonic() - t0

        self.assertLess(elapsed, 0.5)
        self.assertEqual(attempted, ["2606:4700:4700::1111", "93.184.216.34"])

    async def test_cdn_connection_all_ips_timeout_and_mid_race_cancellation_clean_up(self):
        cancelled_hosts = []

        async def fake_open_hang(host, port, **kwargs):
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                cancelled_hosts.append(host)
                raise

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            connect_timeout=0.06,
            pinned_ips=("2606:4700:4700::1111", "93.184.216.34"),
        )
        with (
            patch("miku.media.stream.HAPPY_EYEBALLS_STAGGER_DELAY", 0.01),
            patch("miku.media.stream.asyncio.open_connection", side_effect=fake_open_hang),
        ):
            with self.assertRaises(TimeoutError):
                await conn.connect()
        self.assertEqual(set(cancelled_hosts), {"2606:4700:4700::1111", "93.184.216.34"})

        cancelled_hosts.clear()
        started_both = asyncio.Event()
        started_count = 0

        async def fake_open_cancel(host, port, **kwargs):
            nonlocal started_count
            started_count += 1
            if started_count >= 2:
                started_both.set()
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                cancelled_hosts.append(host)
                raise

        conn2 = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            connect_timeout=5.0,
            pinned_ips=("2606:4700:4700::1111", "93.184.216.34"),
        )
        with (
            patch("miku.media.stream.HAPPY_EYEBALLS_STAGGER_DELAY", 0.01),
            patch("miku.media.stream.asyncio.open_connection", side_effect=fake_open_cancel),
        ):
            task = asyncio.create_task(conn2.connect())
            await asyncio.wait_for(started_both.wait(), timeout=1.0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(set(cancelled_hosts), {"2606:4700:4700::1111", "93.184.216.34"})

    async def test_dial_happy_eyeballs_bounds_concurrency_and_closes_losing_conn(self):
        from miku.media.stream import dial_happy_eyeballs

        active = 0
        max_active = 0
        closed_conns = []
        ready = asyncio.Event()

        async def dial(ip: str):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            try:
                if ip in ("1.1.1.1", "1.1.1.2"):
                    await ready.wait()
                    return f"conn-{ip}"
                await asyncio.sleep(5.0)
                return f"conn-{ip}"
            finally:
                active -= 1

        async def close_conn(conn: str) -> None:
            closed_conns.append(conn)

        async def release_soon():
            await asyncio.sleep(0.05)
            ready.set()

        releaser = asyncio.create_task(release_soon())
        try:
            winner = await dial_happy_eyeballs(
                ("1.1.1.1", "1.1.1.2", "1.1.1.3", "1.1.1.4", "1.1.1.5"),
                dial,
                close_conn=close_conn,
                timeout=2.0,
                stagger_delay=0.01,
                max_in_flight=3,
            )
        finally:
            await releaser

        self.assertLessEqual(max_active, 3)
        self.assertIn(winner, ("conn-1.1.1.1", "conn-1.1.1.2"))
        other = "conn-1.1.1.2" if winner == "conn-1.1.1.1" else "conn-1.1.1.1"
        self.assertEqual(closed_conns, [other])

    async def test_dial_happy_eyeballs_closes_winner_on_cancel_during_finally_cleanup(self):
        from miku.media.stream import dial_happy_eyeballs

        # Case 1: cancel during in_flight gather cleanup after winner is chosen
        closed_case1 = []
        loser_cancelling = asyncio.Event()
        loser_release = asyncio.Event()

        async def dial_case1(ip: str):
            if ip == "1.1.1.1":
                await asyncio.sleep(0.02)
                return f"conn-{ip}"
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                loser_cancelling.set()
                await loser_release.wait()
                raise
            return f"conn-{ip}"

        async def close_case1(conn: str) -> None:
            closed_case1.append(conn)

        task1 = asyncio.create_task(
            dial_happy_eyeballs(
                ("1.1.1.1", "1.1.1.2"),
                dial_case1,
                close_conn=close_case1,
                timeout=2.0,
                stagger_delay=0.005,
                max_in_flight=2,
            )
        )
        await asyncio.wait_for(loser_cancelling.wait(), timeout=1.0)
        task1.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task1
        loser_release.set()
        self.assertEqual(closed_case1, ["conn-1.1.1.1"])

        # Case 2: cancel during losing close_conn cleanup after winner is chosen
        closed_case2 = []
        closing_loser = asyncio.Event()
        ready = asyncio.Event()

        async def dial_case2(ip: str):
            await ready.wait()
            return f"conn-{ip}"

        async def close_case2(conn: str) -> None:
            closed_case2.append(conn)
            if len(closed_case2) == 1:
                closing_loser.set()
                await asyncio.sleep(5.0)

        async def release_case2():
            await asyncio.sleep(0.02)
            ready.set()

        releaser = asyncio.create_task(release_case2())
        task2 = asyncio.create_task(
            dial_happy_eyeballs(
                ("2.2.2.1", "2.2.2.2"),
                dial_case2,
                close_conn=close_case2,
                timeout=2.0,
                stagger_delay=0.005,
                max_in_flight=2,
            )
        )
        try:
            await asyncio.wait_for(closing_loser.wait(), timeout=1.0)
            task2.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task2
        finally:
            await releaser
        self.assertEqual(sorted(closed_case2), ["conn-2.2.2.1", "conn-2.2.2.2"])

    async def test_pinned_backend_staggered_failover_timeout_and_cancel(self):
        closed = []
        dialed = []

        class _FakeStream:
            def __init__(self, name):
                self.name = name

            async def aclose(self):
                closed.append(self.name)

        class _StalledFirstInner(httpcore.AsyncNetworkBackend):
            async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
                dialed.append(host)
                if host == "2606:4700:4700::1111":
                    await asyncio.sleep(5.0)
                return _FakeStream(host)

            async def connect_unix_socket(self, path, timeout=None, socket_options=None):
                raise NotImplementedError

            async def sleep(self, seconds):
                await asyncio.sleep(seconds)

        backend = PinnedAsyncNetworkBackend(_StalledFirstInner())
        with (
            patch("miku.media.stream.HAPPY_EYEBALLS_STAGGER_DELAY", 0.02),
            dns_cache.pinned_dns_context("i0.hdslb.com", ("93.184.216.34", "2606:4700:4700::1111")),
        ):
            stream = await backend.connect_tcp("i0.hdslb.com", 443, timeout=2.0)

        self.assertEqual(stream.name, "93.184.216.34")
        self.assertEqual(dialed, ["2606:4700:4700::1111", "93.184.216.34"])

        class _AllHangInner(httpcore.AsyncNetworkBackend):
            async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
                await asyncio.sleep(5.0)

            async def connect_unix_socket(self, path, timeout=None, socket_options=None):
                raise NotImplementedError

            async def sleep(self, seconds):
                await asyncio.sleep(seconds)

        backend_timeout = PinnedAsyncNetworkBackend(_AllHangInner())
        with (
            patch("miku.media.stream.HAPPY_EYEBALLS_STAGGER_DELAY", 0.01),
            dns_cache.pinned_dns_context("i0.hdslb.com", ("93.184.216.34", "1.1.1.1")),
        ):
            with self.assertRaises(httpcore.ConnectTimeout):
                await backend_timeout.connect_tcp("i0.hdslb.com", 443, timeout=0.05)


if __name__ == "__main__":
    unittest.main()
