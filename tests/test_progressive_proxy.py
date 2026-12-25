# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import asyncio
import socket
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.core.dns_cache as dns_cache
import miku.media.proxy as proxy
import miku.services.cache as svc_cache
from fake_cdn import FakeCdnConnection, make_cdn_response
from miku.app import app


class TestProgressiveProxyPoolAndDnsCache(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        svc_cache._breakers.clear()
        proxy._proxy_host_health.clear()
        dns_cache.clear_cache()
        await proxy.progressive_keepalive_pool.close_all()
        await proxy.hls_keepalive_pool.close_all()
        proxy.direct_stream_slots.reset()

    async def asyncTearDown(self):
        dns_cache.clear_cache()
        await proxy.progressive_keepalive_pool.close_all()
        await proxy.hls_keepalive_pool.close_all()
        proxy.direct_stream_slots.reset()
        proxy._proxy_host_health.clear()
        svc_cache._breakers.clear()

    async def test_proxy_video_caches_dns_within_ttl_pins_ips_and_preserves_default_uncached(self):
        host = "upos-sz-mirrorcos.bilivideo.com"
        video_url = f"https://{host}/upgcxcode/80.mp4?e=1"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        seen_pins: list[tuple[str, ...] | None] = []

        async def fake_establish(url, headers, proxy_url):
            seen_pins.append(dns_cache.get_pinned_ips(host))
            return (
                FakeCdnConnection(url=url, connected=True, chunks=[b"chunk"]),
                make_cdn_response(
                    206,
                    {
                        "content-type": "video/mp4",
                        "content-length": "5",
                        "content-range": "bytes 0-4/100",
                        "connection": "close",
                    },
                ),
            )

        redis_map = {"mikuinv_BV1xx411c7xx_0_80": video_url.encode()}

        async def fake_redis_get(cache_key):
            return redis_map.get(cache_key)

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info) as mock_gai,
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
        ):
            for idx in range(4):
                async with app.test_request_context(
                    "/proxy/video/BV1xx411c7xx_0_80.mp4",
                    headers={"X-Real-IP": "10.2.0.1", "Range": f"bytes={idx * 5}-{idx * 5 + 4}"},
                ):
                    resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                    self.assertEqual(resp.status_code, 206)
                    async with resp.response as body:
                        data = b"".join([c async for c in aiter(body)])
                    self.assertEqual(data, b"chunk")

            self.assertEqual(mock_gai.call_count, 1)
            self.assertEqual(seen_pins, [("93.184.216.34",)] * 4)

            ok1, _, _ = await proxy._resolve_safe_proxy_ips(f"https://{host}/a.mp4")
            ok2, _, _ = await proxy._resolve_safe_proxy_ips(f"https://{host}/b.mp4")
            self.assertTrue(ok1 and ok2)
            self.assertEqual(mock_gai.call_count, 3)

    async def test_proxy_video_strips_etag_last_modified_and_conditional_request_headers(self):
        host = "upos-sz-mirrorcos.bilivideo.com"
        video_url = f"https://{host}/upgcxcode/80.mp4?e=1"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        seen_headers: list[dict[str, str]] = []

        async def fake_establish(url, headers, proxy_url):
            seen_headers.append(dict(headers))
            return (
                FakeCdnConnection(url=url, connected=True, chunks=[b"chunk"]),
                make_cdn_response(
                    206,
                    {
                        "content-type": "video/mp4",
                        "content-length": "5",
                        "content-range": "bytes 0-4/100",
                        "etag": '"track-me-123"',
                        "last-modified": "Wed, 21 Oct 2015 07:28:00 GMT",
                        "connection": "close",
                    },
                ),
            )

        redis_map = {"mikuinv_BV1xx411c7xx_0_80": video_url.encode()}

        async def fake_redis_get(cache_key):
            return redis_map.get(cache_key)

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={
                    "X-Real-IP": "10.2.0.9",
                    "Range": "bytes=0-4",
                    "If-Range": '"range-token"',
                    "If-None-Match": '"track-me-123"',
                    "If-Modified-Since": "Wed, 21 Oct 2015 07:28:00 GMT",
                },
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                self.assertEqual(resp.status_code, 206)
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])
                self.assertEqual(data, b"chunk")

        self.assertEqual(len(seen_headers), 1)
        lowered = {k.lower(): v for k, v in seen_headers[0].items()}
        self.assertEqual(lowered.get("range"), "bytes=0-4")
        self.assertEqual(lowered.get("if-range"), '"range-token"')
        self.assertNotIn("if-none-match", lowered)
        self.assertNotIn("if-modified-since", lowered)
        self.assertNotIn("ETag", resp.headers)
        self.assertNotIn("Last-Modified", resp.headers)

    async def test_sequential_range_requests_reuse_one_connection_via_next_request(self):
        host = "upos-sz-mirrorcos.bilivideo.com"
        video_url = f"https://{host}/upgcxcode/80.mp4?e=1"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        connect_calls = 0

        def on_connect(conn):
            nonlocal connect_calls
            connect_calls += 1

        rh1 = make_cdn_response(
            206,
            {"content-type": "video/mp4", "content-length": "5", "content-range": "bytes 0-4/10"},
        )
        rh2 = make_cdn_response(
            206,
            {"content-type": "video/mp4", "content-length": "5", "content-range": "bytes 5-9/10"},
        )
        vod_cls = FakeCdnConnection.factory(
            chunks=[b"01234"],
            on_connect=on_connect,
            on_read_response_headers=lambda conn: rh1,
            next_responses=[(rh2, [b"56789"])],
        )

        redis_map = {"mikuinv_BV1xx411c7xx_0_80": video_url.encode()}

        async def fake_redis_get(cache_key):
            return redis_map.get(cache_key)

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info) as mock_gai,
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy, "CdnConnection", vod_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.2.0.2", "Range": "bytes=0-4"},
            ):
                resp1 = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp1.response as body1:
                    data1 = b"".join([c async for c in aiter(body1)])

            self.assertEqual(resp1.status_code, 206)
            self.assertEqual(data1, b"01234")
            self.assertEqual(connect_calls, 1)
            self.assertIsNone(await proxy.hls_keepalive_pool.take(video_url, None))

            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.2.0.2", "Range": "bytes=5-9"},
            ):
                resp2 = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp2.response as body2:
                    data2 = b"".join([c async for c in aiter(body2)])

            self.assertEqual(resp2.status_code, 206)
            self.assertEqual(data2, b"56789")
            self.assertEqual(connect_calls, 1)
            self.assertEqual(len(vod_cls.instances), 1)
            self.assertEqual(vod_cls.instances[0].next_paths, ["/upgcxcode/80.mp4?e=1"])
            self.assertEqual(vod_cls.instances[0].next_headers[0]["range"], "bytes=5-9")
            self.assertEqual(mock_gai.call_count, 1)

    async def test_aborted_progressive_streams_close_and_do_not_bank_socket(self):
        host = "upos-sz-mirrorcos.bilivideo.com"
        video_url = f"https://{host}/upgcxcode/80.mp4?e=1"
        rh = make_cdn_response(
            206,
            {"content-type": "video/mp4", "content-length": "10", "content-range": "bytes 0-9/100"},
        )

        redis_map = {"mikuinv_BV1xx411c7xx_0_80": video_url.encode()}

        async def fake_redis_get(cache_key):
            return redis_map.get(cache_key)

        cases = [
            ("cancelled", [b"12345", asyncio.CancelledError()]),
            ("mid_body_cut", [b"12345", ConnectionResetError("reset")]),
            ("generator_exit", [b"12345", b"67890"]),
        ]
        for name, chunks in cases:
            with self.subTest(case=name):
                await proxy.progressive_keepalive_pool.close_all()
                conn = FakeCdnConnection(url=video_url, connected=True, chunks=chunks)
                with (
                    patch.object(proxy.Network, "get_media_proxy", return_value=None),
                    patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
                    patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
                    patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
                    patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(conn, rh))),
                ):
                    async with app.test_request_context(
                        "/proxy/video/BV1xx411c7xx_0_80.mp4",
                        headers={"X-Real-IP": "10.2.0.3", "Range": "bytes=0-"},
                    ):
                        resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                        if name == "cancelled":
                            with self.assertRaises(asyncio.CancelledError):
                                async with resp.response as body:
                                    _ = [c async for c in aiter(body)]
                        elif name == "mid_body_cut":
                            async with resp.response as body:
                                data = b"".join([c async for c in aiter(body)])
                            self.assertEqual(data, b"12345")
                        else:
                            async with resp.response as body:
                                it = aiter(body)
                                first = await anext(it)
                                self.assertEqual(first, b"12345")
                                await it.aclose()

                await asyncio.sleep(0)
                self.assertTrue(conn.closed)
                self.assertIsNone(await proxy.progressive_keepalive_pool.take(video_url, None))

    async def test_stale_pooled_socket_falls_back_transparently_without_502(self):
        host = "upos-sz-mirrorcos.bilivideo.com"
        video_url = f"https://{host}/upgcxcode/80.mp4?e=1"
        fresh_rh = make_cdn_response(
            206,
            {"content-type": "video/mp4", "content-length": "4", "content-range": "bytes 0-3/10"},
        )

        redis_map = {"mikuinv_BV1xx411c7xx_0_80": video_url.encode()}

        async def fake_redis_get(cache_key):
            return redis_map.get(cache_key)

        for label, stale_behavior in [
            ("raises", ConnectionResetError("stale EOF")),
            ("status_408", make_cdn_response(408)),
            ("status_403", make_cdn_response(403)),
        ]:
            with self.subTest(case=label):
                await proxy.progressive_keepalive_pool.close_all()
                stale_conn = FakeCdnConnection(url=video_url, connected=True, next_response=stale_behavior)
                fresh_conn = FakeCdnConnection(url=video_url, connected=True, chunks=[b"GOOD"])
                await proxy.progressive_keepalive_pool.give(video_url, None, stale_conn)

                with (
                    patch.object(proxy.Network, "get_media_proxy", return_value=None),
                    patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
                    patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
                    patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
                    patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(fresh_conn, fresh_rh))),
                ):
                    async with app.test_request_context(
                        "/proxy/video/BV1xx411c7xx_0_80.mp4",
                        headers={"X-Real-IP": "10.2.0.4", "Range": "bytes=0-3"},
                    ):
                        resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                        self.assertEqual(resp.status_code, 206)
                        async with resp.response as body:
                            data = b"".join([c async for c in aiter(body)])
                        self.assertEqual(data, b"GOOD")

                await asyncio.sleep(0)
                self.assertTrue(stale_conn.closed)
                self.assertFalse(fresh_conn.closed)
                banked = await proxy.progressive_keepalive_pool.take(video_url, None)
                self.assertIs(banked, fresh_conn)
                await banked.close()

    async def test_failover_caches_dns_tracks_used_url_and_banks_only_winning_origin(self):
        primary_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        bak_url = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/80.mp4?e=1"
        winning_mirror = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/80.mp4?e=1"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

        redis_map = {
            "mikuinv_BV1xx411c7xx_0_80": primary_url.encode(),
            "mikuinv_BV1xx411c7xx_0_80_bak": bak_url.encode(),
        }

        async def fake_redis_get(key):
            return redis_map.get(key)

        gai_hosts: list[str] = []

        def fake_gai(target_host, *args, **kwargs):
            gai_hosts.append(target_host)
            return public_info

        def on_headers(conn):
            if conn.url == winning_mirror:
                return make_cdn_response(
                    206,
                    {"content-type": "video/mp4", "content-length": "4", "content-range": "bytes 0-3/10"},
                )
            return make_cdn_response(403)

        mirror_cls = FakeCdnConnection.factory(chunks=[b"MIRR"], on_read_response_headers=on_headers)
        primary_403 = FakeCdnConnection(url=primary_url, connected=True, debug_body=b"403")
        rh_403 = make_cdn_response(403)

        real_cdn_handshake = proxy._cdn_handshake

        async def scoped_cdn_handshake(target_url, headers, proxy_url, label):
            if target_url == primary_url:
                return primary_403, rh_403
            return await real_cdn_handshake(target_url, headers, proxy_url, label)

        with (
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=fake_gai),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "delete", AsyncMock(return_value=1)),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_403, rh_403))),
            patch.object(proxy, "_cdn_handshake", side_effect=scoped_cdn_handshake),
            patch.object(proxy, "CdnConnection", mirror_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.2.0.5", "Range": "bytes=0-3"},
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                self.assertEqual(resp.status_code, 206)
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])
                self.assertEqual(data, b"MIRR")

        self.assertIsNone(await proxy.progressive_keepalive_pool.take(primary_url, None))
        self.assertIsNone(await proxy.progressive_keepalive_pool.take(bak_url, None))
        banked = await proxy.progressive_keepalive_pool.take(winning_mirror, None)
        self.assertIsNotNone(banked)
        self.assertEqual(banked.url, winning_mirror)
        await banked.close()

        # Second failover via _try_backup_url reuses cached DNS for backup and mirror hosts
        gai_hosts.clear()
        with (
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=fake_gai),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(None, None))),
            patch.object(proxy, "CdnConnection", mirror_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.2.0.5", "Range": "bytes=0-3"},
            ):
                resp2 = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                self.assertEqual(resp2.status_code, 206)
                async with resp2.response as body2:
                    data2 = b"".join([c async for c in aiter(body2)])
                self.assertEqual(data2, b"MIRR")

        self.assertEqual(gai_hosts, [])
        self.assertIsNone(await proxy.progressive_keepalive_pool.take(primary_url, None))
        banked2 = await proxy.progressive_keepalive_pool.take(winning_mirror, None)
        self.assertIsNotNone(banked2)
        self.assertEqual(banked2.url, winning_mirror)
        await banked2.close()

    async def test_live_hls_entry_via_proxy_main_caches_dns_and_reuses_hls_keepalive_pool(self):
        host = "d1--ov-gotcha207.bilivideo.com"
        playlist_url = f"https://{host}/live-bvc/525756/index.m3u8"
        seg_url = f"https://{host}/live-bvc/525756/seg1.m4s"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

        playlist_bytes = b"#EXTM3U\n#EXTINF:2.0,\nseg1.m4s\n"
        playlist_rh = make_cdn_response(
            200,
            {"content-type": "application/vnd.apple.mpegurl", "content-length": str(len(playlist_bytes))},
        )
        playlist_conn = FakeCdnConnection(url=playlist_url, connected=True, chunks=[playlist_bytes])

        redis_map = {"miku_live_hls_525756_10000": playlist_url.encode()}

        async def fake_redis_mget(keys):
            return [redis_map.get(cache_key) for cache_key in keys]

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info) as mock_gai,
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "mget", side_effect=fake_redis_mget),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(playlist_conn, playlist_rh))),
        ):
            async with app.test_request_context(
                "/proxy/live/525756_10000?format=hls",
                headers={"X-Real-IP": "10.2.0.6"},
            ):
                resp = await proxy.proxy_main("live/525756_10000")
                self.assertEqual(resp.status_code, 200)
                text = (await resp.get_data()).decode()
                self.assertIn("/proxy/live_hls?", text)

        self.assertEqual(mock_gai.call_count, 1)
        self.assertIsNone(await proxy.progressive_keepalive_pool.take(seg_url, None))
        warm_hls = await proxy.hls_keepalive_pool.take(seg_url, None)
        self.assertIs(warm_hls, playlist_conn)

        # Also verify subsequent HLS playlist fetch for is_hls_live reuses hls_keepalive_pool and rewrites fail-closed
        stream_url = f"https://{host}/live-bvc/525756/stream.ts"
        playlist2 = b"#EXTM3U\n#EXTINF:2.0,\nseg2.m4s\n"
        stream_rh = make_cdn_response(
            200, {"content-type": "application/octet-stream", "content-length": str(len(playlist2))}
        )
        warm_hls._chunks = [playlist2]
        warm_hls._next_response = stream_rh
        await proxy.hls_keepalive_pool.give(stream_url, None, warm_hls)

        stream_redis_map = {"miku_live_hls_525756_10000": stream_url.encode()}

        async def fake_stream_redis_mget(keys):
            return [stream_redis_map.get(cache_key) for cache_key in keys]

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info) as mock_gai2,
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "mget", side_effect=fake_stream_redis_mget),
            patch.object(
                proxy,
                "_establish_cdn_connection",
                AsyncMock(side_effect=AssertionError("should reuse pooled HLS conn")),
            ),
        ):
            async with app.test_request_context(
                "/proxy/live/525756_10000?format=hls",
                headers={"X-Real-IP": "10.2.0.6"},
            ):
                resp2 = await proxy.proxy_main("live/525756_10000")
                self.assertEqual(resp2.status_code, 200)
                data2 = (await resp2.get_data()).decode()
                self.assertIn("/proxy/live_hls?", data2)

        self.assertEqual(mock_gai2.call_count, 0)
        banked_stream = await proxy.hls_keepalive_pool.take(seg_url, None)
        self.assertIs(banked_stream, warm_hls)
        await banked_stream.close()

    async def test_progressive_handshake_and_proxy_main_close_conn_on_cancel(self):
        import miku.media.proxy as proxy

        # 1. _cdn_handshake closes CdnConnection and re-raises CancelledError
        created_conns = []

        class CancelHandshakeConn:
            def __init__(self, *args, **kwargs):
                self.closed = False
                created_conns.append(self)

            async def connect(self):
                return None

            async def send_request(self):
                raise asyncio.CancelledError()

            async def close(self):
                self.closed = True

        with patch.object(proxy, "CdnConnection", CancelHandshakeConn):
            with self.assertRaises(asyncio.CancelledError):
                await proxy._cdn_handshake("https://upos-sz-mirrorcos.bilivideo.com/v.mp4", {}, None, "test")
        self.assertEqual(len(created_conns), 1)
        self.assertTrue(created_conns[0].closed)

        # 2. _pooled_cdn_handshake closes pooled connection on CancelledError (with and without timeout)
        for timeout_val in (None, 1.0):
            pooled_conn = MagicMock()
            pooled_conn.next_request = AsyncMock(side_effect=asyncio.CancelledError())
            pooled_conn.close = AsyncMock()
            with patch.object(proxy.progressive_keepalive_pool, "take", AsyncMock(return_value=pooled_conn)):
                with self.assertRaises(asyncio.CancelledError):
                    await proxy._pooled_cdn_handshake(
                        "https://upos-sz-mirrorcos.bilivideo.com/v.mp4",
                        {},
                        None,
                        "test",
                        pool=proxy.progressive_keepalive_pool,
                        accept_status=lambda code: not proxy._is_progressive_pool_retryable_status(code),
                        timeout=timeout_val,
                    )
            pooled_conn.close.assert_awaited_once()

        # 2b. _pooled_cdn_handshake returns (None, None) immediately when timeout <= 0
        fresh_mock = AsyncMock()
        with patch.object(proxy, "_cdn_handshake", fresh_mock):
            zero_conn, zero_rh = await proxy._pooled_cdn_handshake(
                "https://upos-sz-mirrorcos.bilivideo.com/v.mp4",
                {},
                None,
                "test",
                pool=proxy.progressive_keepalive_pool,
                accept_status=lambda code: code == 200,
                timeout=0.0,
            )
        self.assertIsNone(zero_conn)
        self.assertIsNone(zero_rh)
        fresh_mock.assert_not_awaited()

        # 3. proxy_main closes unhanded conn and releases slot on CancelledError
        vod_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.mp4?e=1"
        unhanded_conn = FakeCdnConnection(chunks=[b"data"])
        rh_403 = make_cdn_response(403, {})
        with (
            patch.object(proxy.appredis, "get", AsyncMock(return_value=vod_url.encode())),
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, "host", ["93.184.216.34"]))),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_pooled_cdn_handshake", AsyncMock(return_value=(unhanded_conn, rh_403))),
            patch.object(unhanded_conn, "read_debug_body", AsyncMock(side_effect=asyncio.CancelledError())),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7mD_0_80.mp4", headers={"X-Real-IP": "10.2.0.9"}
            ):
                with self.assertRaises(asyncio.CancelledError):
                    await proxy.proxy_main("video/BV1xx411c7mD_0_80.mp4")

        await asyncio.sleep(0)
        self.assertTrue(unhanded_conn.closed)
        self.assertEqual(proxy.direct_stream_slots.active_by_ip, {})

    async def test_proxy_main_returns_503_on_redis_outage_for_video_and_live(self):
        import redis.exceptions

        redis_err = redis.exceptions.ConnectionError("Redis connection refused")

        video_get = AsyncMock(side_effect=redis_err)
        with patch.object(proxy.appredis, "get", video_get):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": "10.2.0.10"}
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(video_get.await_count, 1)

        # Breaker is now open on proxy.appredis: subsequent live request short-circuits to 503.
        short_circuited_mget = AsyncMock(side_effect=redis_err)
        with patch.object(proxy.appredis, "mget", short_circuited_mget):
            async with app.test_request_context("/proxy/live/12345", headers={"X-Real-IP": "10.2.0.10"}):
                resp = await proxy.proxy_main("live/12345")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(short_circuited_mget.await_count, 0)

        svc_cache._breakers.clear()
        live_mget = AsyncMock(side_effect=redis_err)
        with patch.object(proxy.appredis, "mget", live_mget):
            async with app.test_request_context("/proxy/live/12345", headers={"X-Real-IP": "10.2.0.10"}):
                resp = await proxy.proxy_main("live/12345")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(live_mget.await_count, 1)

        svc_cache._breakers.clear()
        live_fmt_mget = AsyncMock(side_effect=redis_err)
        with patch.object(proxy.appredis, "mget", live_fmt_mget):
            async with app.test_request_context("/proxy/live/12345?format=flv", headers={"X-Real-IP": "10.2.0.10"}):
                resp = await proxy.proxy_main("live/12345")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(live_fmt_mget.await_count, 1)

    async def test_first_live_quality_entry_returns_error_sentinel_on_redis_failure(self):
        import redis.exceptions

        redis_err = redis.exceptions.ConnectionError("Redis connection refused")

        with patch.object(proxy.appredis, "mget", AsyncMock(side_effect=redis_err)):
            url, bak_name, prefetched_bak = await proxy._first_live_quality_entry("12345", "flv")
        self.assertIs(url, proxy._REDIS_GET_ERROR)
        self.assertIsNone(bak_name)
        self.assertIs(prefetched_bak, proxy._UNSET)

        svc_cache._breakers.clear()
        with (
            patch.object(
                proxy.appredis, "mget", AsyncMock(side_effect=[[None] * (2 * len(proxy.ScreenResolution)), redis_err])
            ),
            patch.object(proxy.appredis, "scan", AsyncMock(return_value=(0, [b"miku_live_flv_12345_custom"]))),
        ):
            url2, bak_name2, prefetched_bak2 = await proxy._first_live_quality_entry("12345", "flv")
        self.assertIs(url2, proxy._REDIS_GET_ERROR)
        self.assertIsNone(bak_name2)
        self.assertIs(prefetched_bak2, proxy._UNSET)

        svc_cache._breakers.clear()
        with (
            patch.object(proxy.appredis, "mget", AsyncMock(return_value=[None] * (2 * len(proxy.ScreenResolution)))),
            patch.object(proxy.appredis, "scan", AsyncMock(side_effect=redis_err)),
        ):
            url3, bak_name3, prefetched_bak3 = await proxy._first_live_quality_entry("12345", "flv")
        self.assertIs(url3, proxy._REDIS_GET_ERROR)
        self.assertIsNone(bak_name3)
        self.assertIs(prefetched_bak3, proxy._UNSET)

    async def test_progressive_failover_reaches_synthesized_mirrors_when_redis_fails(self):
        import redis.exceptions

        primary_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        winning_mirror = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/80.mp4?e=1"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        redis_err = redis.exceptions.ConnectionError("Redis down during failover")

        async def fake_redis_get(cache_name):
            if cache_name == "mikuinv_BV1xx411c7xx_0_80":
                return primary_url.encode()
            raise redis_err

        def on_headers(conn):
            if conn.url == winning_mirror:
                return make_cdn_response(
                    206,
                    {"content-type": "video/mp4", "content-length": "4", "content-range": "bytes 0-3/10"},
                )
            return make_cdn_response(403)

        mirror_cls = FakeCdnConnection.factory(chunks=[b"OKAY"], on_read_response_headers=on_headers)
        primary_403 = FakeCdnConnection(url=primary_url, connected=True, debug_body=b"403")
        rh_403 = make_cdn_response(403)

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "delete", AsyncMock(side_effect=redis_err)),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_403, rh_403))),
            patch.object(proxy, "CdnConnection", mirror_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.2.0.11", "Range": "bytes=0-3"},
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                self.assertEqual(resp.status_code, 206)
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])
                self.assertEqual(data, b"OKAY")

    async def test_progressive_failover_handles_404_410_and_5xx_with_selective_cache_deletion(self):
        primary_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        bak_url = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/80.mp4?e=1"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

        self.assertIn(404, proxy._PROGRESSIVE_FAILOVER_STATUSES)
        self.assertIn(410, proxy._PROGRESSIVE_FAILOVER_STATUSES)
        self.assertTrue(proxy._is_progressive_failover_status(404))
        self.assertTrue(proxy._is_progressive_failover_status(410))
        self.assertTrue(proxy._is_progressive_failover_status(503))
        self.assertFalse(proxy._is_progressive_failover_status(206))

        redis_map = {
            "mikuinv_BV1xx411c7xx_0_80": primary_url.encode(),
            "mikuinv_BV1xx411c7xx_0_80_bak": bak_url.encode(),
        }

        async def fake_redis_get(cache_name):
            return redis_map.get(cache_name)

        for status_code, expect_primary_deleted in ((404, True), (410, True), (503, False)):
            with self.subTest(status_code=status_code):
                await proxy.progressive_keepalive_pool.close_all()
                proxy._proxy_host_health.clear()
                primary_conn = FakeCdnConnection(url=primary_url, connected=True)
                primary_rh = make_cdn_response(status_code)
                bak_conn = FakeCdnConnection(url=bak_url, connected=True, chunks=[b"BACK"])
                bak_rh = make_cdn_response(
                    206,
                    {"content-type": "video/mp4", "content-length": "4", "content-range": "bytes 0-3/10"},
                )

                async def fake_cdn_handshake(target_url, headers, proxy_url, label, _conn=bak_conn, _rh=bak_rh):
                    if target_url == bak_url:
                        return _conn, _rh
                    return None, None

                mock_delete = AsyncMock(return_value=1)
                with (
                    patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info),
                    patch.object(proxy.Network, "get_media_proxy", return_value=None),
                    patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
                    patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
                    patch.object(proxy.appredis, "delete", mock_delete),
                    patch.object(
                        proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_conn, primary_rh))
                    ),
                    patch.object(proxy, "_cdn_handshake", side_effect=fake_cdn_handshake),
                ):
                    async with app.test_request_context(
                        "/proxy/video/BV1xx411c7xx_0_80.mp4",
                        headers={"X-Real-IP": "10.2.0.12", "Range": "bytes=0-3"},
                    ):
                        resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                        self.assertEqual(resp.status_code, 206)
                        async with resp.response as body:
                            data = b"".join([c async for c in aiter(body)])
                        self.assertEqual(data, b"BACK")

                deleted_keys = [c.args[0] for c in mock_delete.await_args_list]
                if expect_primary_deleted:
                    self.assertIn("mikuinv_BV1xx411c7xx_0_80", deleted_keys)
                else:
                    self.assertNotIn("mikuinv_BV1xx411c7xx_0_80", deleted_keys)

    async def test_ticket_refresh_retry_failure_falls_through_to_failover_and_502_when_exhausted(self):
        primary_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        bak_url = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/80.mp4?e=1"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

        # Case 1: ticket-refresh retry returns (None, None) -> falls through to backup and succeeds
        redis_map = {
            "mikuinv_BV1xx411c7xx_0_80": primary_url.encode(),
            "mikuinv_BV1xx411c7xx_0_80_bak": bak_url.encode(),
        }

        async def fake_redis_get(cache_name):
            return redis_map.get(cache_name)

        primary_403 = FakeCdnConnection(url=primary_url, connected=True, debug_body=b"403")
        rh_403 = make_cdn_response(403)
        bak_conn = FakeCdnConnection(url=bak_url, connected=True, chunks=[b"SAVE"])
        bak_rh = make_cdn_response(
            206,
            {"content-type": "video/mp4", "content-length": "4", "content-range": "bytes 0-3/10"},
        )

        async def fake_handshake_retry_fail(target_url, headers, proxy_url, label):
            if target_url == primary_url:
                return None, None
            if target_url == bak_url:
                return bak_conn, bak_rh
            return None, None

        mock_delete = AsyncMock(return_value=1)
        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "delete", mock_delete),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_403, rh_403))),
            patch.object(proxy, "_cdn_handshake", side_effect=fake_handshake_retry_fail),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.2.0.13", "Range": "bytes=0-3"},
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                self.assertEqual(resp.status_code, 206)
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])
                self.assertEqual(data, b"SAVE")
        self.assertIn("mikuinv_BV1xx411c7xx_0_80", [c.args[0] for c in mock_delete.await_args_list])

        # Case 2: ticket-refresh retry returns (None, None) and all fallbacks fail -> clean 502 (no AttributeError)
        await proxy.progressive_keepalive_pool.close_all()
        primary_403_2 = FakeCdnConnection(url=primary_url, connected=True, debug_body=b"403")

        async def fake_redis_get_primary_only(cache_name):
            return primary_url.encode() if cache_name.endswith("_80") else None

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get_primary_only),
            patch.object(proxy.appredis, "mget", AsyncMock(return_value=[None] * 6)),
            patch.object(proxy.appredis, "delete", AsyncMock(return_value=1)),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_403_2, rh_403))),
            patch.object(proxy, "_cdn_handshake", AsyncMock(return_value=(None, None))),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.2.0.13", "Range": "bytes=0-3"},
            ):
                resp2 = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                self.assertEqual(resp2.status_code, 502)
                body2 = await resp2.get_data(as_text=True)
                self.assertIn("connection error", body2)

    async def test_progressive_backup_403_retries_ticket_refresh_against_active_backup_url(self):
        import socket

        import miku.core.dns_cache as dns_cache
        import miku.media.proxy as proxy

        primary_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/dead_primary.mp4?e=1"
        backup_url = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/live_backup.mp4?e=2"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

        rh_403 = make_cdn_response(403, {})
        rh_206 = make_cdn_response(
            206,
            {"content-type": "video/mp4", "content-length": "4", "content-range": "bytes 0-3/4"},
        )
        backup_403_conn = FakeCdnConnection(url=backup_url, connected=True, debug_body=b"403")
        backup_retry_conn = FakeCdnConnection(url=backup_url, connected=True, chunks=[b"GOOD"])

        handshake_urls = []

        async def fake_cdn_handshake(target_url, headers, proxy_url, label=""):
            handshake_urls.append(target_url)
            if target_url == backup_url:
                return backup_retry_conn, rh_206
            return None, None

        async def fake_redis_get(cache_name):
            if cache_name == "mikuinv_BV1xx411c7mD_0_80":
                return primary_url.encode()
            if cache_name == "mikuinv_BV1xx411c7mD_0_80_bak":
                return backup_url.encode()
            return None

        mock_delete = AsyncMock(return_value=1)
        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.TicketManager, "refresh_cdn_headers", AsyncMock()),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "delete", mock_delete),
            patch.object(proxy, "_pooled_cdn_handshake", AsyncMock(return_value=(None, None))),
            patch.object(
                proxy,
                "_try_backup_url",
                AsyncMock(return_value=(backup_403_conn, rh_403, backup_url)),
            ),
            patch.object(proxy, "_cdn_handshake", side_effect=fake_cdn_handshake),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7mD_0_80",
                headers={"X-Real-IP": "10.2.0.14", "Range": "bytes=0-3"},
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7mD_0_80")
                self.assertEqual(resp.status_code, 206)
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])
                self.assertEqual(data, b"GOOD")

        self.assertEqual(handshake_urls, [backup_url])
        self.assertEqual(mock_delete.await_count, 0)

    async def test_failover_strips_validators_enforces_midstream_range_and_skips_lower_quality(self):
        from miku.media import proxy

        class _LocalConn:
            def __init__(self, chunks):
                self._chunks = list(chunks)
                self.closed = False

            async def iter_chunks(self):
                for c in self._chunks:
                    yield c

            async def close(self):
                self.closed = True

        # 1. _is_acceptable_progressive_status: mid-stream Range requires 206, initial/byte-zero allows 200 or 206
        self.assertTrue(proxy._is_acceptable_progressive_status(200, {}))
        self.assertTrue(proxy._is_acceptable_progressive_status(200, {"Range": "bytes=0-1023"}))
        self.assertTrue(proxy._is_acceptable_progressive_status(200, {"Range": "bytes=0-"}))
        self.assertFalse(proxy._is_acceptable_progressive_status(200, {"Range": "bytes=1024-2047"}))
        self.assertFalse(proxy._is_acceptable_progressive_status(200, {"Range": "bytes=-500"}))
        self.assertTrue(proxy._is_acceptable_progressive_status(206, {"Range": "bytes=1024-2047"}))

        # 2. _try_backup_url strips validators without mutating primary headers
        primary_headers = {
            "Range": "bytes=1024-2047",
            "If-Range": '"etag-primary"',
            "If-None-Match": '"etag-primary"',
            "If-Modified-Since": "Mon, 01 Jan 2024 00:00:00 GMT",
            "Referer": "https://www.bilibili.com",
        }
        seen_backup_headers: list[dict] = []
        backup_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.mp4"

        async def fake_backup_handshake(url, hdrs, *args, **kwargs):
            seen_backup_headers.append(dict(hdrs))
            return _LocalConn([b"PART"]), make_cdn_response(206, {"content-range": "bytes 1024-1027/4096"})

        with (
            patch.object(proxy, "_safe_redis_get", AsyncMock(return_value=backup_url)),
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "upos-sz-mirrorcos.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy, "_call_pooled_handshake_with_timeout", side_effect=fake_backup_handshake),
        ):
            conn, rh, used = await proxy._try_backup_url("BV1xx411c7mD", 0, 80, primary_headers, None)

        self.assertIsNotNone(conn)
        self.assertEqual(used, backup_url)
        self.assertEqual(rh.status_code, 206)
        self.assertIn("If-Range", primary_headers)
        self.assertIn("If-None-Match", primary_headers)
        self.assertIn("If-Modified-Since", primary_headers)
        lowered = {k.lower() for k in seen_backup_headers[0]}
        self.assertIn("range", lowered)
        self.assertNotIn("if-range", lowered)
        self.assertNotIn("if-none-match", lowered)
        self.assertNotIn("if-modified-since", lowered)

        # 3. proxy_main returns 502 on mid-stream Range when same-quality mirrors fail (no lower-quality switch)
        primary_url = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/80.mp4"
        lower_url = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/64.mp4"
        mget_spy = AsyncMock(return_value=[lower_url, None])

        async def fake_redis_get(name, default=None):
            if name == "mikuinv_BV1xx411c7mD_0_80":
                return primary_url
            return None

        with (
            patch.object(proxy, "_safe_redis_get", side_effect=fake_redis_get),
            patch.object(proxy, "_safe_redis_mget", mget_spy),
            patch.object(proxy, "_safe_redis_delete", AsyncMock()),
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "upos-sz-mirrorhw.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy.TicketManager, "attach_cdn_headers", AsyncMock()),
            patch.object(proxy.TicketManager, "refresh_cdn_headers", AsyncMock()),
            patch.object(
                proxy, "_pooled_cdn_handshake", AsyncMock(return_value=(_LocalConn([]), make_cdn_response(403, {})))
            ),
            patch.object(proxy, "_cdn_handshake", AsyncMock(return_value=(_LocalConn([]), make_cdn_response(403, {})))),
            patch.object(proxy, "_call_pooled_handshake_with_timeout", AsyncMock(return_value=(None, None))),
            patch.object(proxy, "_synthesize_progressive_mirrors", return_value=[]),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7mD_0_80",
                headers={"X-Real-IP": "10.2.0.15", "Range": "bytes=2048-4095", "If-Range": '"etag-1"'},
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7mD_0_80")
        self.assertEqual(resp.status_code, 502)
        mget_spy.assert_not_awaited()

    async def test_proxy_main_durl_mem_fallback_on_redis_outage_and_delete_on_stale(self):
        from miku.dash import fetch as dash_fetch
        from miku.media import proxy

        class _LocalConn:
            def __init__(self, chunks):
                self._chunks = list(chunks)
                self.closed = False

            async def iter_chunks(self):
                for c in self._chunks:
                    yield c

            async def close(self):
                self.closed = True

        mem_name = "mikuinv_BV1memTest01_0_64"
        mem_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/mem64.mp4"
        dash_fetch._durl_mem_put(mem_name, mem_url)
        self.addCleanup(dash_fetch._durl_mem_delete, mem_name)

        # 1. _durl_mem L1 hit serves stream without calling Redis
        redis_get_l1 = AsyncMock(return_value=proxy._REDIS_GET_ERROR)
        with (
            patch.object(proxy, "_safe_redis_get", redis_get_l1),
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "upos-sz-mirrorcos.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy.TicketManager, "attach_cdn_headers", AsyncMock()),
            patch.object(
                proxy,
                "_pooled_cdn_handshake",
                AsyncMock(return_value=(_LocalConn([b"MEMOK"]), make_cdn_response(200, {"content-length": "5"}))),
            ),
        ):
            async with app.test_request_context("/proxy/video/BV1memTest01_0_64", headers={"X-Real-IP": "10.2.0.16"}):
                resp = await proxy.proxy_main("video/BV1memTest01_0_64")
                self.assertEqual(resp.status_code, 200)
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])
                self.assertEqual(data, b"MEMOK")
        redis_get_l1.assert_not_awaited()

        # 2. Redis error + _durl_mem miss still returns 503
        dash_fetch._durl_mem_delete(mem_name)
        with patch.object(proxy, "_safe_redis_get", AsyncMock(return_value=proxy._REDIS_GET_ERROR)):
            async with app.test_request_context("/proxy/video/BV1memTest01_0_64", headers={"X-Real-IP": "10.2.0.16"}):
                resp_503 = await proxy.proxy_main("video/BV1memTest01_0_64")
        self.assertEqual(resp_503.status_code, 503)

        # 3. _durl_mem miss + healthy Redis miss returns 404
        with patch.object(proxy, "_safe_redis_get", AsyncMock(return_value=None)):
            async with app.test_request_context("/proxy/video/BV1memTest01_0_64", headers={"X-Real-IP": "10.2.0.16"}):
                resp_404 = await proxy.proxy_main("video/BV1memTest01_0_64")
        self.assertEqual(resp_404.status_code, 404)

        # 3b. _durl_mem miss + Redis hit populates _durl_mem and skips mirror synthesis when primary is healthy
        synth_spy = MagicMock(side_effect=proxy._synthesize_progressive_mirrors)
        with (
            patch.object(proxy, "_safe_redis_get", AsyncMock(return_value=mem_url.encode())),
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "upos-sz-mirrorcos.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy.TicketManager, "attach_cdn_headers", AsyncMock()),
            patch.object(
                proxy,
                "_pooled_cdn_handshake",
                AsyncMock(return_value=(_LocalConn([b"REDISOK"]), make_cdn_response(200, {"content-length": "7"}))),
            ),
            patch.object(proxy, "_synthesize_progressive_mirrors", synth_spy),
        ):
            async with app.test_request_context("/proxy/video/BV1memTest01_0_64", headers={"X-Real-IP": "10.2.0.16"}):
                resp_redis = await proxy.proxy_main("video/BV1memTest01_0_64")
                self.assertEqual(resp_redis.status_code, 200)
                async with resp_redis.response as body:
                    data = b"".join([c async for c in aiter(body)])
                self.assertEqual(data, b"REDISOK")
        self.assertEqual(dash_fetch._durl_mem_get(mem_name), mem_url)
        synth_spy.assert_not_called()
        self.assertTrue(proxy._has_progressive_mirrors(mem_url))
        self.assertFalse(proxy._has_progressive_mirrors("https://xy1x2x3x4.mcdn.bilivideo.cn/upgcxcode/64.mp4"))
        self.assertFalse(proxy._has_progressive_mirrors("https://upos-hz-mirrorakam.akamaized.net/upgcxcode/64.mp4"))

        # 4. should_delete_primary evicts _durl_mem entry too
        with (
            patch.object(proxy, "_safe_redis_get", AsyncMock(return_value=proxy._REDIS_GET_ERROR)),
            patch.object(proxy, "_safe_redis_mget", AsyncMock(return_value=proxy._REDIS_GET_ERROR)),
            patch.object(proxy, "_safe_redis_delete", AsyncMock()),
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "upos-sz-mirrorcos.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy.TicketManager, "attach_cdn_headers", AsyncMock()),
            patch.object(proxy.TicketManager, "refresh_cdn_headers", AsyncMock()),
            patch.object(
                proxy, "_pooled_cdn_handshake", AsyncMock(return_value=(_LocalConn([]), make_cdn_response(403, {})))
            ),
            patch.object(proxy, "_cdn_handshake", AsyncMock(return_value=(_LocalConn([]), make_cdn_response(403, {})))),
            patch.object(proxy, "_synthesize_progressive_mirrors", return_value=[]),
        ):
            async with app.test_request_context("/proxy/video/BV1memTest01_0_64", headers={"X-Real-IP": "10.2.0.16"}):
                resp_fail = await proxy.proxy_main("video/BV1memTest01_0_64")
        self.assertEqual(resp_fail.status_code, 502)
        self.assertIsNone(dash_fetch._durl_mem_get(mem_name))

    async def test_proxy_main_reads_redis_first_for_playlist_audio_and_bounds_l1_ttl(self):
        import time

        from miku.dash import fetch as dash_fetch
        from miku.media import proxy

        class _LocalConn:
            def __init__(self, chunks):
                self._chunks = list(chunks)

            async def iter_chunks(self):
                for c in self._chunks:
                    yield c

            async def close(self):
                pass

        pl_key = "mikuinv_am77889_0_0"
        stale_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/old_song.m4a"
        fresh_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/new_song.m4a"
        dash_fetch._durl_mem_put(pl_key, stale_url)
        self.addCleanup(dash_fetch._durl_mem_delete, pl_key)

        seen_urls = []

        async def fake_handshake(url, *_args, **_kwargs):
            seen_urls.append(url)
            return _LocalConn([b"OK"]), make_cdn_response(200, {"content-length": "2"})

        base_now = time.monotonic()
        with (
            patch.object(proxy, "_safe_redis_get", AsyncMock(return_value=fresh_url.encode())),
            patch.object(proxy.appredis, "ttl", AsyncMock(return_value=45)),
            patch.object(dash_fetch.time, "monotonic", return_value=base_now),
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "upos-sz-mirrorcos.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy.TicketManager, "attach_cdn_headers", AsyncMock()),
            patch.object(proxy, "_pooled_cdn_handshake", side_effect=fake_handshake),
        ):
            async with app.test_request_context("/proxy/video/am77889_0_0", headers={"X-Real-IP": "10.2.0.17"}):
                resp = await proxy.proxy_main("video/am77889_0_0")
                self.assertEqual(resp.status_code, 200)
                async with resp.response as body:
                    await aiter(body).__anext__()

        self.assertEqual(seen_urls, [fresh_url])
        with patch.object(dash_fetch.time, "monotonic", return_value=base_now + 30.0):
            self.assertEqual(dash_fetch._durl_mem_get(pl_key), fresh_url)

        # Fallback to _durl_mem on _REDIS_GET_ERROR while entry is still valid
        seen_urls.clear()
        with (
            patch.object(proxy, "_safe_redis_get", AsyncMock(return_value=proxy._REDIS_GET_ERROR)),
            patch.object(dash_fetch.time, "monotonic", return_value=base_now + 30.0),
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "upos-sz-mirrorcos.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy.TicketManager, "attach_cdn_headers", AsyncMock()),
            patch.object(proxy, "_pooled_cdn_handshake", side_effect=fake_handshake),
        ):
            async with app.test_request_context("/proxy/video/am77889_0_0", headers={"X-Real-IP": "10.2.0.17"}):
                resp_fb = await proxy.proxy_main("video/am77889_0_0")
                self.assertEqual(resp_fb.status_code, 200)
                async with resp_fb.response as body:
                    await aiter(body).__anext__()
        self.assertEqual(seen_urls, [fresh_url])

        # Entry expires once remaining Redis TTL (45s) elapses
        with patch.object(dash_fetch.time, "monotonic", return_value=base_now + 46.0):
            self.assertIsNone(dash_fetch._durl_mem_get(pl_key))

    async def test_cooled_primary_bypasses_to_healthy_backup_and_falls_back_when_all_cooled(self):
        primary_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        bak_url = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/80.mp4?e=1"
        primary_host = "upos-sz-mirrorcos.bilivideo.com"

        # 1. HLS failover skips cooled primary when healthy backup exists, and falls back to primary if backup fails
        hls_primary = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/100/index.m3u8"
        hls_backup = "https://d1--ov-gotcha208.bilivideo.com/live-bvc/100/index.m3u8"
        proxy._note_proxy_host_bad("d1--ov-gotcha207.bilivideo.com")
        dialed: list[str] = []

        async def fake_hls_handshake(url, hdrs, *args, **kwargs):
            dialed.append(url)
            if url == hls_backup:
                return FakeCdnConnection(url=url, connected=True), make_cdn_response(200, {})
            return None, None

        with (
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "d1--ov-gotcha208.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy, "_call_pooled_handshake_with_timeout", side_effect=fake_hls_handshake),
        ):
            conn, rh, final_url, err = await proxy._connect_hls_with_failover(hls_primary, [hls_backup], {}, None)
        self.assertIsNotNone(conn)
        self.assertIsNone(err)
        self.assertEqual(final_url, hls_backup)
        self.assertEqual(dialed, [hls_backup])

        # Last-resort fallback to cooled primary when backup fails
        dialed.clear()
        proxy._proxy_host_health.clear()
        proxy._note_proxy_host_bad("d1--ov-gotcha207.bilivideo.com")

        async def fake_hls_backup_fails(url, hdrs, *args, **kwargs):
            dialed.append(url)
            if url == hls_primary:
                return FakeCdnConnection(url=url, connected=True), make_cdn_response(200, {})
            return None, None

        with (
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "d1--ov-gotcha207.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy, "_call_pooled_handshake_with_timeout", side_effect=fake_hls_backup_fails),
        ):
            conn2, rh2, final_url2, err2 = await proxy._connect_hls_with_failover(hls_primary, [hls_backup], {}, None)
        self.assertIsNotNone(conn2)
        self.assertIsNone(err2)
        self.assertEqual(final_url2, hls_primary)
        self.assertEqual(dialed, [hls_backup, hls_primary])

        # 2. Progressive primary bypasses cooled primary to healthy backup, and healthy primary clears cooldown
        proxy._proxy_host_health.clear()
        proxy._note_proxy_host_bad(primary_host)
        redis_map = {
            "mikuinv_BV1coolTest1_0_80": primary_url.encode(),
            "mikuinv_BV1coolTest1_0_80_bak": bak_url.encode(),
        }

        async def fake_redis_get(key):
            return redis_map.get(key)

        bak_conn = FakeCdnConnection(url=bak_url, connected=True, chunks=[b"FAST"])
        bak_rh = make_cdn_response(206, {"content-type": "video/mp4", "content-length": "4"})
        primary_mock = AsyncMock(side_effect=AssertionError("cooled primary should be bypassed"))
        with (
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, primary_host, ("1.2.3.4",)))),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy, "_call_pooled_handshake_with_timeout", primary_mock),
            patch.object(proxy, "_try_backup_url", AsyncMock(return_value=(bak_conn, bak_rh, bak_url))),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1coolTest1_0_80.mp4", headers={"X-Real-IP": "10.2.0.17"}
            ):
                resp = await proxy.proxy_main("video/BV1coolTest1_0_80.mp4")
                self.assertEqual(resp.status_code, 206)
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])
                self.assertEqual(data, b"FAST")
        primary_mock.assert_not_awaited()

        # Successful primary handshake clears cooldown via _note_proxy_host_ok
        proxy._proxy_host_health.clear()
        proxy._note_proxy_host_bad(primary_host)
        ok_conn = FakeCdnConnection(url=primary_url, connected=True, chunks=[b"OK"])
        ok_rh = make_cdn_response(200, {"content-type": "video/mp4", "content-length": "2"})
        with (
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, primary_host, ("1.2.3.4",)))),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", AsyncMock(side_effect=[primary_url.encode(), None])),
            patch.object(proxy, "_synthesize_progressive_mirrors", return_value=[]),
            patch.object(proxy, "_call_pooled_handshake_with_timeout", AsyncMock(return_value=(ok_conn, ok_rh))),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1coolTest1_0_80.mp4", headers={"X-Real-IP": "10.2.0.17"}
            ):
                resp_ok = await proxy.proxy_main("video/BV1coolTest1_0_80.mp4")
                self.assertEqual(resp_ok.status_code, 200)
                async with resp_ok.response as body:
                    _ = b"".join([c async for c in aiter(body)])
        self.assertFalse(proxy._is_proxy_host_cooled_down(primary_host))

    async def test_slow_close_offloaded_during_stream_abort_and_failover(self):
        video_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        release = asyncio.Event()
        close_started = asyncio.Event()

        async def slow_close(_conn):
            close_started.set()
            await release.wait()

        conn = FakeCdnConnection(
            url=video_url,
            connected=True,
            chunks=[b"12345", ConnectionResetError("cut")],
            on_close=slow_close,
        )
        rh = make_cdn_response(
            206, {"content-type": "video/mp4", "content-length": "10", "content-range": "bytes 0-9/10"}
        )
        with (
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.appredis, "get", AsyncMock(return_value=video_url.encode())),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(conn, rh))),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1slowClose_0_80.mp4",
                headers={"X-Real-IP": "10.2.0.18", "Range": "bytes=0-"},
            ):
                resp = await proxy.proxy_main("video/BV1slowClose_0_80.mp4")

                async def _drain():
                    async with resp.response as body:
                        return b"".join([c async for c in aiter(body)])

                data = await asyncio.wait_for(_drain(), timeout=0.2)
                self.assertEqual(data, b"12345")

        # Slot is released immediately even while slow_close is still pending
        self.assertEqual(proxy.direct_stream_slots.active_by_ip, {})
        await asyncio.wait_for(close_started.wait(), timeout=0.2)
        release.set()
        await asyncio.sleep(0)
        self.assertTrue(conn.closed)


if __name__ == "__main__":
    unittest.main()
