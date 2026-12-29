# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Per-IP anti-flood hardening for the media proxies and scrape-amplifying APIs.

Principle under test: isolation is strictly per client IP. There is no global
ceiling, so a botnet spread over many IPs can only exhaust its own allowance,
never the allowance of unrelated users.
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

IP_A = "203.0.113.9"
IP_B = "198.51.100.7"

_trust_patch = None


def setUpModule():
    # Quart test contexts carry no usable peer address; trust the test's
    # X-Real-IP header so per-IP behaviour can be exercised with two IPs.
    global _trust_patch
    import miku.core.rate_limit as rate_limit

    _trust_patch = patch.object(rate_limit, "_peer_is_trusted_proxy", return_value=True)
    _trust_patch.start()


def tearDownModule():
    _trust_patch.stop()


class TestPerIpSlotLimiter(unittest.IsolatedAsyncioTestCase):
    def test_caps_per_ip_and_isolates_ips(self):
        from miku.core.ip_slots import PerIpSlotLimiter

        lim = PerIpSlotLimiter(max_per_ip=2)
        a1 = lim.try_acquire(IP_A)
        a2 = lim.try_acquire(IP_A)
        self.assertIsNotNone(a1)
        self.assertIsNotNone(a2)
        self.assertIsNone(lim.try_acquire(IP_A))
        self.assertIsNotNone(lim.try_acquire(IP_B))

        a1.release()
        a1.release()  # idempotent: must not free a second slot
        self.assertEqual(lim.active(IP_A), 1)
        self.assertIsNotNone(lim.try_acquire(IP_A))
        self.assertIsNone(lim.try_acquire(IP_A))

    def test_no_global_ceiling(self):
        from miku.core.ip_slots import PerIpSlotLimiter

        lim = PerIpSlotLimiter(max_per_ip=1)
        slots = [lim.try_acquire(f"10.{i // 256}.{i % 256}.1") for i in range(5000)]
        self.assertTrue(all(s is not None for s in slots))
        for s in slots:
            s.release()
        self.assertEqual(lim.active_by_ip, {})

    def test_dash_limiter_has_no_global_ceiling(self):
        import miku.dash.stream as dash_stream

        lim = dash_stream._DashConcurrencyLimiter(max_per_ip=1)
        self.assertFalse(hasattr(lim, "max_global"))
        slots = [lim.try_acquire(f"10.0.{i // 256}.{i % 256}") for i in range(500)]
        self.assertTrue(all(s is not None for s in slots))

    async def test_live_chat_has_no_default_global_ceiling_and_caps_per_ip(self):
        import miku.views.live as views_live
        from miku.app import app

        views_live.live_chat_slots.reset()
        try:
            self.assertIsNone(views_live.live_chat_manager.max_rooms)
            with patch.object(views_live.live_chat_slots, "max_per_ip", 2):
                async with app.test_request_context("/live/chat/1001", headers={"X-Real-IP": IP_A}):
                    r1 = await views_live.live_chat_sse(1001)
                    self.assertEqual(r1.status_code, 200)
                async with app.test_request_context("/live/chat/1002", headers={"X-Real-IP": IP_A}):
                    r2 = await views_live.live_chat_sse(1002)
                    self.assertEqual(r2.status_code, 200)
                async with app.test_request_context("/live/chat/1003", headers={"X-Real-IP": IP_A}):
                    r3 = await views_live.live_chat_sse(1003)
                    self.assertEqual(r3.status_code, 429)
                # Another IP is unaffected
                async with app.test_request_context("/live/chat/1004", headers={"X-Real-IP": IP_B}):
                    r_other = await views_live.live_chat_sse(1004)
                    self.assertEqual(r_other.status_code, 200)
                for r in (r1, r2, r_other):
                    async with r.response as b:
                        it = aiter(b)
                        _ = await anext(it)
                self.assertEqual(views_live.live_chat_slots.active_by_ip, {})
        finally:
            views_live.live_chat_slots.reset()


class _GatedConn:
    """Fake CdnConnection whose body blocks until ``gate`` is set."""

    def __init__(self, gate: asyncio.Event, body: bytes = b"x" * 10):
        self.gate = gate
        self.body = body
        self.closed = False

    async def iter_chunks(self):
        await self.gate.wait()
        yield self.body

    async def close(self):
        self.closed = True


class _FakeCdnConnection:
    def __init__(self, exc=None):
        self.exc = exc
        self.closed = False

    async def iter_chunks(self):
        yield b"x" * 10
        if self.exc:
            raise self.exc

    async def close(self):
        self.closed = True


def _resp_headers(status=206):
    rh = MagicMock()
    rh.status_code = status
    rh.headers = {"content-type": "video/mp4", "content-length": "10", "content-range": "bytes 0-9/100"}
    return rh


class TestProgressiveProxyFlood(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import miku.media.proxy as proxy

        proxy.direct_stream_slots.reset()
        proxy.live_stream_slots.reset()

    def tearDown(self):
        import miku.media.proxy as proxy

        proxy.direct_stream_slots.reset()
        proxy.live_stream_slots.reset()

    async def test_rejects_multi_range_before_touching_redis(self):
        import miku.media.proxy as proxy
        from miku.app import app

        get_mock = AsyncMock(return_value=b"https://upos-sz-mirrorcos.bilivideo.com/x.mp4")
        for rng in ("bytes=0-10,20-30", "bytes=0-1,0-1,0-1,0-1", "bytes=abc", "items=0-10", "bytes=-"):
            with patch.object(proxy.appredis, "get", get_mock):
                async with app.test_request_context(
                    "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"Range": rng, "X-Real-IP": IP_A}
                ):
                    resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
            self.assertEqual(resp.status_code, 416, rng)
        get_mock.assert_not_awaited()

    async def test_accepts_open_ended_and_suffix_ranges(self):
        """Native <video> opens with ``bytes=0-`` and resumes with ``bytes=N-``."""
        import miku.media.proxy as proxy

        for rng in ("bytes=0-", "bytes=12345-", "bytes=0-99", "bytes=-500", ""):
            self.assertTrue(proxy._is_acceptable_progressive_range(rng), rng)

    async def test_rejects_malformed_video_path(self):
        import miku.media.proxy as proxy
        from miku.app import app

        get_mock = AsyncMock(return_value=None)
        for sub in ("video/..%2f_0_80", "video/BV1xx411c7xx_x_80", "video/BV1xx411c7xx_0_*", "video/a_b"):
            with patch.object(proxy.appredis, "get", get_mock):
                async with app.test_request_context(f"/proxy/{sub}", headers={"X-Real-IP": IP_A}):
                    resp = await proxy.proxy_main(sub)
            self.assertEqual(resp.status_code, 400, sub)
        get_mock.assert_not_awaited()

    async def test_per_ip_concurrent_stream_cap(self):
        import miku.media.proxy as proxy
        from miku.app import app

        gate = asyncio.Event()
        conns = []

        async def fake_establish(url, headers, proxy_url):
            c = _GatedConn(gate)
            conns.append(c)
            return c, _resp_headers()

        async def call(ip):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"Range": "bytes=0-", "X-Real-IP": ip}
            ):
                return await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")

        with (
            patch.object(
                proxy.appredis, "get", AsyncMock(return_value=b"https://upos-sz-mirrorcos.bilivideo.com/x.mp4")
            ),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(proxy, "_establish_cdn_connection", fake_establish),
            patch.object(proxy.direct_stream_slots, "max_per_ip", 2),
        ):
            r1 = await call(IP_A)
            r2 = await call(IP_A)
            r3 = await call(IP_A)
            self.assertEqual(r1.status_code, 206)
            self.assertEqual(r2.status_code, 206)
            self.assertEqual(r3.status_code, 429)
            self.assertEqual(r3.headers.get("Retry-After"), "1")
            self.assertEqual(len(conns), 2, "rejected request must not open an upstream socket")

            r_other = await call(IP_B)
            self.assertEqual(r_other.status_code, 206)

            gate.set()
            async with r1.response as body:
                data = b"".join([c async for c in aiter(body)])
            self.assertEqual(data, b"x" * 10)
            self.assertEqual(proxy.direct_stream_slots.active(IP_A), 1)

            r4 = await call(IP_A)
            self.assertEqual(r4.status_code, 206)
            for r in (r2, r_other, r4):
                async with r.response as b:
                    _ = [c async for c in aiter(b)]
        self.assertEqual(proxy.direct_stream_slots.active_by_ip, {})
        await asyncio.sleep(0)
        self.assertTrue(all(c.closed for c in conns))

    async def test_upstream_failure_releases_slot(self):
        import miku.media.proxy as proxy
        from miku.app import app

        with (
            patch.object(
                proxy.appredis, "get", AsyncMock(return_value=b"https://upos-sz-mirrorcos.bilivideo.com/x.mp4")
            ),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(None, None))),
            patch.object(proxy, "_try_backup_url", AsyncMock(return_value=(None, None, None))),
        ):
            async with app.test_request_context("/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": IP_A}):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(proxy.direct_stream_slots.active_by_ip, {})

    async def test_direct_stream_mid_body_timeout_and_oserror_truncate_without_raising(self):
        import miku.media.proxy as proxy
        from miku.app import app

        for exc in (TimeoutError("read timed out"), ConnectionResetError("socket reset")):
            with self.subTest(exc=type(exc).__name__):
                conn = _FakeCdnConnection(exc=exc)
                headers = MagicMock()
                headers.status_code = 206
                headers.headers = {"content-length": "100"}
                with (
                    patch.object(
                        proxy.appredis, "get", AsyncMock(return_value=b"https://upos-sz-mirrorcos.bilivideo.com/x.mp4")
                    ),
                    patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
                    patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
                    patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(conn, headers))),
                ):
                    async with app.test_request_context(
                        "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": IP_A, "Range": "bytes=0-99"}
                    ):
                        resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                    self.assertEqual(resp.status_code, 206)
                    async with resp.response as body:
                        chunks = [c async for c in aiter(body)]
                    # Received partial chunk before truncation, no exception raised
                    self.assertEqual(chunks, [b"x" * 10])
                    await asyncio.sleep(0)
                    self.assertTrue(conn.closed)
                    self.assertEqual(proxy.direct_stream_slots.active_by_ip, {})

    async def test_direct_stream_mid_body_error_propagates_without_content_length(self):
        import miku.media.proxy as proxy
        from miku.app import app

        for exc in (TimeoutError("read timed out"), ConnectionResetError("socket reset")):
            with self.subTest(exc=type(exc).__name__):
                conn = _FakeCdnConnection(exc=exc)
                headers = MagicMock()
                headers.status_code = 200
                headers.headers = {}
                with (
                    patch.object(
                        proxy.appredis, "get", AsyncMock(return_value=b"https://upos-sz-mirrorcos.bilivideo.com/x.mp4")
                    ),
                    patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
                    patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
                    patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(conn, headers))),
                ):
                    async with app.test_request_context(
                        "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": IP_A}
                    ):
                        resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                    self.assertEqual(resp.status_code, 200)
                    with self.assertRaises(type(exc)):
                        async with resp.response as body:
                            _ = [c async for c in aiter(body)]
                    await asyncio.sleep(0)
                    self.assertTrue(conn.closed)
                    self.assertEqual(proxy.direct_stream_slots.active_by_ip, {})

    async def test_unstarted_direct_stream_gc_closes_conn_and_releases_slot(self):
        import gc

        import miku.media.proxy as proxy
        from miku.app import app

        conn = _FakeCdnConnection()
        with (
            patch.dict(proxy._proxy_host_health, {}, clear=True),
            patch.object(
                proxy.appredis, "get", AsyncMock(return_value=b"https://upos-sz-mirrorcos.bilivideo.com/x.mp4")
            ),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(conn, _resp_headers()))),
        ):
            async with app.test_request_context("/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": IP_A}):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                self.assertEqual(resp.status_code, 206)
                self.assertNotEqual(proxy.direct_stream_slots.active_by_ip, {})
                del resp
                gc.collect()
                await asyncio.sleep(0)

        self.assertTrue(conn.closed)
        self.assertEqual(proxy.direct_stream_slots.active_by_ip, {})

    async def test_redis_fallback_urls_validated_by_is_safe_proxy_url(self):
        import miku.media.proxy as proxy
        from miku.app import app

        primary_conn = _FakeCdnConnection()
        redis_map = {
            "mikuinv_BV1xx411c7xx_0_80": b"https://upos-sz-mirrorcos.bilivideo.com/primary.mp4",
            "mikuinv_BV1xx411c7xx_0_80_bak": b"http://127.0.0.1/evil_bak.mp4",
            "mikuinv_BV1xx411c7xx_0_64": b"http://169.254.169.254/evil_64.mp4",
            "mikuinv_BV1xx411c7xx_0_64_bak": b"http://10.0.0.1/evil_64_bak.mp4",
        }
        checked_urls = []
        cdn_urls = []

        async def fake_redis_get(key):
            return redis_map.get(key)

        async def fake_redis_mget(keys):
            return [redis_map.get(k) for k in keys]

        async def fake_is_safe(url):
            checked_urls.append(url)
            return url.startswith("https://upos-sz-mirrorcos.bilivideo.com/")

        class _RejectingCdnConnection:
            def __init__(self, url, headers=None, proxy_url=None):
                cdn_urls.append(url)

        with (
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "mget", side_effect=fake_redis_mget),
            patch.object(proxy.appredis, "delete", AsyncMock(return_value=1)),
            patch.object(proxy, "is_safe_proxy_url", side_effect=fake_is_safe),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(
                proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_conn, _resp_headers(status=403)))
            ),
            patch.object(proxy, "_cdn_handshake", AsyncMock(return_value=(primary_conn, _resp_headers(status=403)))),
            patch.object(proxy, "CdnConnection", _RejectingCdnConnection),
        ):
            async with app.test_request_context("/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": IP_A}):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")

        self.assertEqual(resp.status_code, 502)
        self.assertIn("http://127.0.0.1/evil_bak.mp4", checked_urls)
        self.assertIn("http://169.254.169.254/evil_64.mp4", checked_urls)
        self.assertIn("http://10.0.0.1/evil_64_bak.mp4", checked_urls)
        self.assertEqual(cdn_urls, [])

    async def test_proxy_main_applies_cdn_cred_headers_without_bili_ticket_cookie(self):
        import miku.media.proxy as proxy
        from miku.app import app

        captured_headers = {}
        conn = _FakeCdnConnection()

        async def fake_establish(url, headers, proxy_url):
            captured_headers.update(headers)
            return conn, _resp_headers()

        fake_cred = MagicMock()
        fake_cred.sessdata = "sess_val"
        fake_cred.bili_jct = "jct_val"
        fake_cred.buvid3 = None
        fake_cred.buvid4 = None
        fake_cred.dedeuserid = None
        fake_cred.get_cookies.return_value = {
            "SESSDATA": "sess_val",
            "bili_jct": "jct_val",
            "bili_ticket": "secret_ticket_cookie",
            "bili_ticket_expires": "999999",
        }

        with (
            patch.object(
                proxy.appredis, "get", AsyncMock(return_value=b"https://upos-sz-mirrorcos.bilivideo.com/x.mp4")
            ),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="header_ticket_123")),
            patch.object(proxy.shared, "appcred", fake_cred),
            patch("miku.services.credential.is_cred_active", return_value=True),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
        ):
            async with app.test_request_context("/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": IP_A}):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
            async with resp.response as body:
                _ = [c async for c in aiter(body)]

        self.assertEqual(captured_headers.get("x-bili-ticket"), "header_ticket_123")
        self.assertNotIn("Cookie", captured_headers)
        self.assertNotIn("cookie", captured_headers)


class _FakeLiveStream:
    def __init__(self):
        self.status_code = 200
        self.header_ready = asyncio.Event()
        self.header_ready.set()
        self.removed = []

    def remove_client(self, client_id, reason="", expected_queue=None):
        self.removed.append((client_id, reason))


class TestLiveProxyFlood(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import miku.media.proxy as proxy

        proxy.direct_stream_slots.reset()
        proxy.live_stream_slots.reset()

    def tearDown(self):
        import miku.media.proxy as proxy

        proxy.direct_stream_slots.reset()
        proxy.live_stream_slots.reset()

    async def test_rejects_glob_room_ids_without_keys_scan(self):
        """User input used to reach ``appredis.keys(f"miku_live_{room_id}_*")``."""
        import miku.media.proxy as proxy
        from miku.app import app

        keys_mock = AsyncMock(return_value=[])
        get_mock = AsyncMock(return_value=None)
        for sub in ("live/*", "live/*_default", "live/1?_*", "live/[0-9]", "live/123_abc"):
            with patch.object(proxy.appredis, "keys", keys_mock), patch.object(proxy.appredis, "get", get_mock):
                async with app.test_request_context(f"/proxy/{sub}", headers={"X-Real-IP": IP_A}):
                    resp = await proxy.proxy_main(sub)
            self.assertEqual(resp.status_code, 400, sub)
        keys_mock.assert_not_awaited()
        get_mock.assert_not_awaited()

    async def test_default_quality_fallback_never_uses_keys(self):
        import miku.media.proxy as proxy
        from miku.app import app

        scan_matches = []

        async def fake_scan(cursor=0, match=None, count=None):
            scan_matches.append(match)
            prefix = (match or "").removesuffix("_*")
            return 0, [f"{prefix}_10000".encode()]

        keys_mock = AsyncMock(return_value=[])
        mget_calls = []

        async def fake_mget(keys):
            mget_calls.append(list(keys))
            return [None] * len(keys)

        with (
            patch.dict(proxy.appconf["live"], {"prefer_hls": False}),
            patch.object(proxy.appredis, "keys", keys_mock),
            patch.object(proxy.appredis, "mget", side_effect=fake_mget),
            patch.object(proxy.appredis, "scan", fake_scan),
        ):
            async with app.test_request_context("/proxy/live/12345", headers={"X-Real-IP": IP_A}):
                resp = await proxy.proxy_main("live/12345")
        keys_mock.assert_not_awaited()
        self.assertEqual(
            scan_matches,
            ["miku_live_flv_12345_*", "miku_live_hls_12345_*", "miku_live_12345_*"],
        )
        self.assertIn(
            [
                "miku_live_flv_12345",
                "miku_live_flv_12345_bak",
                "miku_live_hls_12345",
                "miku_live_hls_12345_bak",
                "miku_live_12345",
                "miku_live_12345_bak",
            ],
            mget_calls,
        )
        self.assertEqual(resp.status_code, 404)

    async def test_per_ip_live_subscription_cap(self):
        import miku.media.proxy as proxy
        from miku.app import app

        streams = []

        async def fake_subscribe(url, headers, cookies, client_id):
            s = _FakeLiveStream()
            streams.append(s)
            q = asyncio.Queue()
            q.put_nowait(b"FLV")
            q.put_nowait(None)
            return s, q

        sub_mock = AsyncMock(side_effect=fake_subscribe)

        async def call(ip, room):
            async with app.test_request_context(f"/proxy/live/{room}_10000", headers={"X-Real-IP": ip}):
                return await proxy.proxy_main(f"live/{room}_10000")

        with (
            patch.object(
                proxy.appredis,
                "mget",
                AsyncMock(
                    side_effect=lambda keys: (
                        [b"https://d1--cn-gotcha.bilivideo.com/live.flv"] + [None] * (len(keys) - 1)
                    )
                ),
            ),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(proxy.live_manager, "subscribe", sub_mock),
            patch.object(proxy.live_stream_slots, "max_per_ip", 2),
        ):
            r1 = await call(IP_A, 1)
            r2 = await call(IP_A, 2)
            r3 = await call(IP_A, 3)
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 429)
            self.assertEqual(sub_mock.await_count, 2, "rejected request must not start an upstream stream")

            r_other = await call(IP_B, 3)
            self.assertEqual(r_other.status_code, 200)

            async with r1.response as body:
                data = b"".join([c async for c in aiter(body)])
            self.assertEqual(data, b"FLV")
            self.assertEqual(proxy.live_stream_slots.active(IP_A), 1)
            for r in (r2, r_other):
                async with r.response as b:
                    _ = [c async for c in aiter(b)]
        self.assertEqual(proxy.live_stream_slots.active_by_ip, {})
        self.assertTrue(all(s.removed for s in streams))

    async def test_failed_subscribe_releases_slot(self):
        import miku.media.proxy as proxy
        from miku.app import app

        with (
            patch.object(
                proxy.appredis,
                "mget",
                AsyncMock(
                    side_effect=lambda keys: (
                        [b"https://d1--cn-gotcha.bilivideo.com/live.flv"] + [None] * (len(keys) - 1)
                    )
                ),
            ),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(proxy.live_manager, "subscribe", AsyncMock(return_value=(_FakeLiveStream(), None))),
        ):
            async with app.test_request_context("/proxy/live/1_10000", headers={"X-Real-IP": IP_A}):
                resp = await proxy.proxy_main("live/1_10000")
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(proxy.live_stream_slots.active_by_ip, {})

    async def test_live_manager_discard_finalizer_does_not_evict_after_start(self):
        import gc

        import miku.media.proxy as proxy
        from miku.app import app

        stream = _FakeLiveStream()
        q = asyncio.Queue()
        q.put_nowait(b"CHUNK")
        q.put_nowait(None)

        async with app.test_request_context("/proxy/live/1_10000", headers={"X-Real-IP": IP_A}):
            with (
                patch.object(
                    proxy.appredis,
                    "mget",
                    AsyncMock(
                        side_effect=lambda keys: (
                            [b"https://d1--cn-gotcha.bilivideo.com/live.flv"] + [None] * (len(keys) - 1)
                        )
                    ),
                ),
                patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
                patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
                patch.object(proxy.live_manager, "subscribe", AsyncMock(return_value=(stream, q))),
            ):
                resp = await proxy.proxy_main("live/1_10000")
                async with resp.response as body:
                    _ = [c async for c in aiter(body)]
        self.assertEqual([r[1] for r in stream.removed], ["Stream ended"])
        del resp
        gc.collect()
        self.assertEqual([r[1] for r in stream.removed], ["Stream ended"])

    async def test_live_manager_discard_finalizer_cleans_up_when_unstarted(self):
        import gc

        import miku.media.proxy as proxy
        from miku.app import app

        stream = _FakeLiveStream()
        q = asyncio.Queue()

        async with app.test_request_context("/proxy/live/1_10000", headers={"X-Real-IP": IP_A}):
            with (
                patch.object(
                    proxy.appredis,
                    "mget",
                    AsyncMock(
                        side_effect=lambda keys: (
                            [b"https://d1--cn-gotcha.bilivideo.com/live.flv"] + [None] * (len(keys) - 1)
                        )
                    ),
                ),
                patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
                patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
                patch.object(proxy.live_manager, "subscribe", AsyncMock(return_value=(stream, q))),
            ):
                resp = await proxy.proxy_main("live/1_10000")
        self.assertEqual(stream.removed, [])
        del resp
        gc.collect()
        self.assertEqual([r[1] for r in stream.removed], ["Response discarded"])

    async def test_live_manager_duplicate_cid_supersedes_without_terminating_newer_response(self):
        import miku.media.proxy as proxy
        from miku.app import app
        from miku.media.live_manager import LiveStream, LiveStreamManager

        mgr = LiveStreamManager()
        stream_url = "https://d1--cn-gotcha.bilivideo.com/live.flv"
        stream = LiveStream(
            stream_url,
            {},
            {},
            on_client_added=mgr._register_client,
            on_client_removed=mgr._unregister_client,
        )
        stream.is_running = True
        stream.header_ready.set()
        mgr.streams[stream_url] = stream

        with (
            patch.object(
                proxy.appredis,
                "mget",
                AsyncMock(side_effect=lambda keys: [stream_url.encode()] + [None] * (len(keys) - 1)),
            ),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(proxy, "live_manager", mgr),
        ):
            async with app.test_request_context("/proxy/live/1_10000?cid=dup-cid", headers={"X-Real-IP": IP_A}):
                resp1 = await proxy.proxy_main("live/1_10000")
            async with app.test_request_context("/proxy/live/1_10000?cid=dup-cid", headers={"X-Real-IP": IP_A}):
                resp2 = await proxy.proxy_main("live/1_10000")

            # resp1 was superseded and must exit cleanly, releasing its slot without closing resp2
            async with resp1.response as body1:
                chunks1 = [c async for c in aiter(body1)]
            self.assertEqual(chunks1, [])
            self.assertEqual(proxy.live_stream_slots.active(IP_A), 1)
            self.assertIn("dup-cid", stream.clients)

            # resp2 continues receiving data and closes cleanly when ended
            q2 = stream.clients["dup-cid"]
            q2.put_nowait(b"LIVE_DATA")
            q2.put_nowait(None)
            async with resp2.response as body2:
                chunks2 = [c async for c in aiter(body2)]
            self.assertEqual(chunks2, [b"LIVE_DATA"])
        self.assertEqual(proxy.live_stream_slots.active_by_ip, {})
        self.assertNotIn("dup-cid", stream.clients)


class _RecordingLimiter:
    def __init__(self):
        self.keys = []

    async def is_allowed(self, key, limit, window):
        self.keys.append(key)
        return True, {"remaining": limit, "reset": 0, "limit": limit}


class TestRateLimitBucketSplitting(unittest.IsolatedAsyncioTestCase):
    """Path-keyed buckets give a crawler a fresh allowance per vid/quality."""

    async def _keys_for(self, coro_factory, path):
        import miku.core.rate_limit as rate_limit
        from miku.app import app

        rec = _RecordingLimiter()
        with (
            patch.object(rate_limit, "get_rate_limiter", return_value=rec),
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": True}),
        ):
            async with app.test_request_context(path, headers={"X-Real-IP": IP_A}):
                await coro_factory()
        return rec.keys

    async def test_proxy_main_has_coarse_per_ip_bucket(self):
        import miku.media.proxy as proxy

        keys = await self._keys_for(lambda: proxy.proxy_main("teapot/x"), "/proxy/teapot/x")
        self.assertIn(f"{IP_A}:proxy", keys)

    async def test_component_routes_share_coarse_per_ip_bucket(self):
        import miku.views.video as views_video

        keys = await self._keys_for(
            lambda: views_video.api_component_player("not-a-vid", 0), "/api/component/player/not-a-vid/0"
        )
        self.assertIn(f"{IP_A}:component", keys)
        keys = await self._keys_for(
            lambda: views_video.api_component_meta("not-a-vid", 0), "/api/component/meta/not-a-vid/0"
        )
        self.assertIn(f"{IP_A}:component", keys)


class TestComponentValidation(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_vid_rejected_before_upstream(self):
        import miku.views.video as views_video
        from miku.app import app

        bad = "BV1'; DROP--"
        video_ctor = MagicMock()
        comments = AsyncMock()
        with (
            patch.object(views_video.video, "Video", video_ctor),
            patch.object(views_video.comment, "get_comments", comments),
            patch.object(views_video.comment, "get_sub_comments", comments),
        ):
            for fn, args, path in (
                (views_video.api_component_player, (bad, 0), "/api/component/player/x/0"),
                (views_video.api_component_meta, (bad, 0), "/api/component/meta/x/0"),
                (views_video.api_component_meta_more, (bad, 0), "/api/component/comments/x/0/more"),
                (views_video.api_component_sub_comments, (bad, 1), "/api/component/comments/x/1"),
            ):
                async with app.test_request_context(path, headers={"X-Real-IP": IP_A}):
                    resp = await fn(*args)
                status = resp[1] if isinstance(resp, tuple) else resp.status_code
                self.assertEqual(status, 400, fn.__name__)
        video_ctor.assert_not_called()
        comments.assert_not_awaited()


class TestNyaaApi(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import miku.views.bangumi as views_bangumi

        views_bangumi._nyaa_sf.clear()

    async def test_cache_hit_skips_upstream(self):
        import miku.views.bangumi as views_bangumi
        from miku.app import app

        cached = {
            "collection_torrents": [
                {"title": "[CHS] Anime", "seeders": 5, "leechers": 1, "size": "1G", "magnet_url": "magnet:?xt=1"}
            ],
            "ep_torrents": {"1": []},
            "search_query": "Anime",
            "is_fallback": False,
        }
        search = AsyncMock(return_value=[])
        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(return_value=cached)),
            patch.object(views_bangumi.shared, "cache_mget", AsyncMock(return_value=[cached, None])),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<p>x</p>")),
            patch.object(views_bangumi, "search_nyaa", search),
            patch.object(views_bangumi.bangumi, "Bangumi", MagicMock()) as bg,
        ):
            async with app.test_request_context("/bangumi/api/nyaa/1", headers={"X-Real-IP": IP_A}):
                resp = await views_bangumi.bangumi_nyaa_api(1)
                body = await resp.get_json()
        self.assertEqual(body["sidebar_html"], "<p>x</p>")
        self.assertEqual(body["ep_torrents"], {"1": []})
        search.assert_not_awaited()
        bg.assert_not_called()

    async def test_concurrent_misses_singleflight_and_cache(self):
        import miku.views.bangumi as views_bangumi
        from miku.app import app

        gate = asyncio.Event()

        async def slow_meta():
            await gate.wait()
            return {"media": {"title": "Test Anime"}}

        bg_inst = MagicMock()
        bg_inst.get_meta = AsyncMock(side_effect=slow_meta)
        search = AsyncMock(return_value=[])
        cache_set = AsyncMock()

        async def call():
            async with app.test_request_context("/bangumi/api/nyaa/7", headers={"X-Real-IP": IP_A}):
                resp = await views_bangumi.bangumi_nyaa_api(7)
                return await resp.get_json()

        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_bangumi.shared, "cache_set", cache_set),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<p/>")),
            patch.object(views_bangumi, "search_nyaa", search),
            patch.object(views_bangumi.bangumi, "Bangumi", MagicMock(return_value=bg_inst)),
        ):
            tasks = [asyncio.create_task(call()) for _ in range(5)]
            await asyncio.sleep(0.05)
            gate.set()
            results = await asyncio.gather(*tasks)
        self.assertEqual(bg_inst.get_meta.await_count, 1)
        self.assertTrue(all(r["sidebar_html"] == "<p/>" for r in results))
        cache_set.assert_awaited_once()
        self.assertEqual(cache_set.await_args.args[0], "nyaa:data:v1:7")
        self.assertEqual(cache_set.await_args.args[2], views_bangumi.NYAA_EMPTY_CACHE_TTL)

    async def test_empty_nyaa_cache_respects_short_negative_ttl(self):
        import time

        import miku.views.bangumi as views_bangumi
        from miku.app import app

        now = time.time()
        stale_empty = {
            "collection_torrents": [],
            "ep_torrents": {},
            "search_query": "Anime",
            "is_fallback": True,
            "fetched_at": now - (views_bangumi.NYAA_EMPTY_CACHE_TTL + 10),
        }
        fresh_empty = {
            "collection_torrents": [],
            "ep_torrents": {},
            "search_query": "Anime",
            "is_fallback": True,
            "fetched_at": now - 10,
        }
        self.assertFalse(views_bangumi._is_fresh_nyaa_cache(stale_empty, now=now))
        self.assertTrue(views_bangumi._is_fresh_nyaa_cache(fresh_empty, now=now))

        bg_inst = MagicMock()
        bg_inst.get_meta = AsyncMock(return_value={"media": {"title": "Anime"}})
        search = AsyncMock(return_value=[])
        cache_set = AsyncMock()
        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "cache_mget", AsyncMock(return_value=[stale_empty, None])),
            patch.object(views_bangumi.shared, "cache_set", cache_set),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<p/>")),
            patch.object(views_bangumi, "search_nyaa", search),
            patch.object(views_bangumi.bangumi, "Bangumi", MagicMock(return_value=bg_inst)),
        ):
            async with app.test_request_context("/bangumi/api/nyaa/12", headers={"X-Real-IP": IP_A}):
                resp = await views_bangumi.bangumi_nyaa_api(12)
                self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(search.await_count, 1)
        cache_set.assert_awaited_once()
        self.assertEqual(cache_set.await_args.args[2], views_bangumi.NYAA_EMPTY_CACHE_TTL)

    async def test_cache_and_singleflight_are_shared_across_theme_and_locale(self):
        import miku.views.bangumi as views_bangumi
        from miku.app import app
        from quart import request

        gate = asyncio.Event()
        store = {}
        torrent = MagicMock(title="[CHS] Anime", magnet_url="magnet", seeders=1, leechers=0, size="1G")
        bg_inst = MagicMock()

        async def meta():
            await gate.wait()
            return {"media": {"title": "Anime"}}

        async def cache_get(key, ttl):
            return store.get(key)

        async def cache_mget(keys, ttl):
            return [store.get(k) for k in keys]

        async def cache_set(key, payload, ttl):
            store[key] = payload

        async def render(*args, **kwargs):
            return f"{views_bangumi.shared.detect_theme()}:{views_bangumi.shared.detect_locale()}"

        async def call(theme, lang):
            async with app.test_request_context(f"/bangumi/api/nyaa/7?theme={theme}&lang={lang}"):
                return await (await views_bangumi.bangumi_nyaa_api(7)).get_json()

        bg_inst.get_meta = AsyncMock(side_effect=meta)
        variants = [("modern", "en"), ("modern", "en"), ("modern", "ja"), ("other", "en")]
        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "detect_theme", side_effect=lambda: request.args["theme"]),
            patch.object(views_bangumi.shared, "cache_get", side_effect=cache_get),
            patch.object(views_bangumi.shared, "cache_mget", side_effect=cache_mget),
            patch.object(views_bangumi.shared, "cache_set", side_effect=cache_set),
            patch.object(views_bangumi.shared, "render_template_with_theme", side_effect=render),
            patch.object(views_bangumi, "search_nyaa", AsyncMock(return_value=[torrent])),
            patch.object(views_bangumi.bangumi, "Bangumi", return_value=bg_inst),
        ):
            tasks = [asyncio.create_task(call(*variant)) for variant in variants]
            await asyncio.sleep(0.05)
            gate.set()
            results = await asyncio.gather(*tasks)
            self.assertEqual(bg_inst.get_meta.await_count, 1)
            self.assertEqual(
                [result["sidebar_html"] for result in results], [f"{theme}:{lang}" for theme, lang in variants]
            )
            self.assertEqual(set(store), {"nyaa:data:v1:7"})
            for theme, lang in variants:
                self.assertEqual((await call(theme, lang))["sidebar_html"], f"{theme}:{lang}")
            self.assertEqual(bg_inst.get_meta.await_count, 1)

    async def test_nyaa_reuses_cached_bangumi_meta_title(self):
        import miku.views.bangumi as views_bangumi
        from miku.app import app

        store = {"pgc:season:11": {"season_id": 11, "title": "Cached Title"}}
        torrent = MagicMock(title="[CHS] Cached Title", magnet_url="magnet", seeders=3, leechers=0, size="2G")
        search = AsyncMock(return_value=[torrent])
        bg_cls = MagicMock()

        async def cache_get(key, ttl):
            return store.get(key)

        async def cache_mget(keys, ttl):
            return [store.get(k) for k in keys]

        async def cache_set(key, payload, ttl):
            store[key] = payload

        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "cache_get", side_effect=cache_get),
            patch.object(views_bangumi.shared, "cache_mget", side_effect=cache_mget),
            patch.object(views_bangumi.shared, "cache_set", side_effect=cache_set),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<aside/>")),
            patch.object(views_bangumi, "search_nyaa", search),
            patch.object(views_bangumi.bangumi, "Bangumi", bg_cls),
        ):
            async with app.test_request_context("/bangumi/api/nyaa/11", headers={"X-Real-IP": IP_A}):
                resp = await views_bangumi.bangumi_nyaa_api(11)
                body = await resp.get_json()
        bg_cls.assert_not_called()
        search.assert_awaited_once()
        self.assertEqual(body["sidebar_html"], "<aside/>")
        self.assertIn("nyaa:data:v1:11", store)

    async def test_upstream_timeout_returns_empty_not_500(self):
        import miku.views.bangumi as views_bangumi
        from miku.app import app

        bg_inst = MagicMock()
        bg_inst.get_meta = AsyncMock(side_effect=TimeoutError())
        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_bangumi.bangumi, "Bangumi", MagicMock(return_value=bg_inst)),
        ):
            async with app.test_request_context("/bangumi/api/nyaa/8", headers={"X-Real-IP": IP_A}):
                resp = await views_bangumi.bangumi_nyaa_api(8)
                body = await resp.get_json()
        self.assertEqual(body, {"sidebar_html": "", "ep_torrents": {}})

    async def test_nyaa_non_chinese_results_are_cached(self):
        import miku.views.bangumi as views_bangumi
        from miku.app import app

        bg_inst = MagicMock()
        bg_inst.get_meta = AsyncMock(return_value={"media": {"title": "Test Non-Chinese"}})
        mock_torrent = MagicMock(
            title="English Only Title - 01 [1080p]",
            magnet_url="magnet:?xt=urn:btih:dummy",
            seeders=10,
            leechers=1,
            size="500MB",
        )
        mock_cache_set = AsyncMock()
        with (
            patch.dict(views_bangumi.shared.appconf["site"], {"nyaa_bangumi": True}),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_bangumi.shared, "cache_set", mock_cache_set),
            patch.object(views_bangumi, "search_nyaa", AsyncMock(return_value=[mock_torrent])),
            patch.object(views_bangumi.bangumi, "Bangumi", MagicMock(return_value=bg_inst)),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="sidebar")),
        ):
            async with app.test_request_context("/bangumi/api/nyaa/9", headers={"X-Real-IP": IP_A}):
                resp = await views_bangumi.bangumi_nyaa_api(9)
                body = await resp.get_json()
        self.assertEqual(body["ep_torrents"], {})
        mock_cache_set.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
