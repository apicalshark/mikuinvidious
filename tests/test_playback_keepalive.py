# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Playback keep-alive pool + shared TLS context.

The pool banks a CDN socket after an exactly-consumed length-framed body so the
next fragment of the same rendition skips the TCP/TLS handshake (measured
45-51 ms of a 177 ms 256 KiB fragment). These tests pin the safety rules:
bank only boundary-exact bodies, never resurrect a demoted mirror, survive a
stale socket by reconnecting, and bound the idle set.
"""

import asyncio
import gc
import ssl
import unittest
from unittest.mock import AsyncMock, patch

import miku.dash.stream as dash_stream
import miku.media.stream as stream
from fake_cdn import FakeCdnConnection
from miku.app import app


class _Server:
    """Tiny Range-speaking origin that counts accepted TCP connections."""

    def __init__(self, *, declare_connection_close: bool = False):
        self.accepted = 0
        self.requests = []
        self.declare_connection_close = declare_connection_close
        self._server = None
        self.port = 0

    async def start(self):
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/track.m4s"

    async def close(self):
        self._server.close()
        await self._server.wait_closed()

    async def _handle(self, reader, writer):
        self.accepted += 1
        try:
            while True:
                head = b""
                while b"\r\n\r\n" not in head:
                    chunk = await reader.read(4096)
                    if not chunk:
                        return
                    head += chunk
                lines = head.split(b"\r\n")
                self.requests.append(lines[0].decode())
                rng = ""
                for line in lines[1:]:
                    name, _, value = line.partition(b":")
                    if name.strip().lower() == b"range":
                        rng = value.decode().strip()
                start, end = 0, 99
                if rng.startswith("bytes="):
                    lo, _, hi = rng[6:].partition("-")
                    start = int(lo)
                    end = int(hi) if hi else start + 99
                body = bytes((i % 251) for i in range(start, end + 1))
                extra = b"Connection: close\r\n" if self.declare_connection_close else b""
                writer.write(
                    b"HTTP/1.1 206 Partial Content\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode()
                    + f"Content-Range: bytes {start}-{end}/100000\r\n".encode()
                    + b"Content-Type: video/mp4\r\n"
                    + extra
                    + b"\r\n"
                    + body
                )
                await writer.drain()
                if self.declare_connection_close:
                    return
        except Exception:
            return
        finally:
            writer.close()


class SharedTlsContextTests(unittest.IsolatedAsyncioTestCase):
    def test_context_is_built_once(self):
        self.assertIsInstance(stream._TLS_CONTEXT, ssl.SSLContext)

    async def test_connect_uses_the_shared_context(self):
        """A per-connection create_default_context() cost 3.9 ms of CA parsing."""
        conn = stream.CdnConnection("https://i0.hdslb.com/a.jpg")
        writer = AsyncMock()
        open_connection = AsyncMock(return_value=(AsyncMock(), writer))
        with (
            patch("miku.media.stream.asyncio.open_connection", open_connection),
            patch("miku.media.stream.ssl.create_default_context", side_effect=AssertionError("must not rebuild")),
        ):
            await conn.connect()
        kwargs = open_connection.await_args.kwargs
        self.assertIs(kwargs["ssl"], stream._TLS_CONTEXT)


class BankableTests(unittest.IsolatedAsyncioTestCase):
    """`_dash_conn_bankable` is the boundary-exactness gate."""

    def _headers(self, status=206, length="100", connection=None):
        resp = stream.CdnResponse()
        resp.status_code = status
        resp.headers = {"content-length": length}
        if connection:
            resp.headers["connection"] = connection
        return resp

    async def test_exactly_consumed_206_is_bankable(self):
        self.assertTrue(dash_stream._dash_conn_bankable(object(), self._headers(), 100))

    async def test_short_or_long_body_is_not_bankable(self):
        self.assertFalse(dash_stream._dash_conn_bankable(object(), self._headers(), 99))
        self.assertFalse(dash_stream._dash_conn_bankable(object(), self._headers(), 101))

    async def test_unframed_or_non_206_is_not_bankable(self):
        self.assertFalse(dash_stream._dash_conn_bankable(object(), self._headers(status=200), 100))
        self.assertFalse(dash_stream._dash_conn_bankable(object(), self._headers(length=""), 100))

    async def test_server_close_is_not_bankable(self):
        self.assertFalse(dash_stream._dash_conn_bankable(object(), self._headers(connection="close"), 100))

    async def test_salvaged_connection_is_not_bankable(self):
        """A _ResumedDashConn can leave unread bytes queued on the socket."""
        salvaged = dash_stream._ResumedDashConn(object(), skip=10, limit=50)
        self.assertFalse(dash_stream._dash_conn_bankable(salvaged, self._headers(), 50))

    async def test_non_live_transfer_encoding_or_http10_not_bankable(self):
        from types import SimpleNamespace

        non_live = SimpleNamespace(_connected=True, _keep_alive_allowed=False, _writer=None, _reader=None)
        self.assertFalse(dash_stream._dash_conn_bankable(non_live, self._headers(), 100))

        te_resp = self._headers()
        te_resp.headers["transfer-encoding"] = "chunked"
        self.assertFalse(dash_stream._dash_conn_bankable(object(), te_resp, 100))

        http10_resp = self._headers()
        http10_resp.http_version = "HTTP/1.0"
        self.assertFalse(dash_stream._dash_conn_bankable(object(), http10_resp, 100))

        http11_resp = self._headers()
        http11_resp.http_version = "HTTP/1.1"
        self.assertTrue(dash_stream._dash_conn_bankable(object(), http11_resp, 100))


class PoolTests(unittest.IsolatedAsyncioTestCase):
    def _make_pool(self, *, max_total: int = 8, ttl: float = 30.0):
        return stream.CdnKeepAlivePool(
            key_fn=stream.url_pool_key,
            max_per_key=1,
            max_total=max_total,
            ttl=ttl,
        )

    def _mock_conn(self):
        conn = AsyncMock()
        conn._connected = True
        conn._writer = None
        conn._reader = None
        return conn

    async def test_take_give_round_trip(self):
        pool = self._make_pool()
        conn = self._mock_conn()
        await pool.give("http://h/a.m4s", "", conn)
        self.assertIs(await pool.take("http://h/a.m4s", ""), conn)
        # taken once only
        self.assertIsNone(await pool.take("http://h/a.m4s", ""))
        await pool.close_all()

    async def test_key_includes_proxy_and_url(self):
        pool = self._make_pool()
        conn = self._mock_conn()
        await pool.give("http://h/a.m4s", "", conn)
        self.assertIsNone(await pool.take("http://h/a.m4s", "socks5://127.0.0.1:1080"))
        self.assertIsNone(await pool.take("http://h/b.m4s", ""))
        self.assertIs(await pool.take("http://h/a.m4s", ""), conn)
        await pool.close_all()

    async def test_second_give_for_same_url_closes_the_first(self):
        pool = self._make_pool()
        first, second = self._mock_conn(), self._mock_conn()
        await pool.give("http://h/a.m4s", "", first)
        await pool.give("http://h/a.m4s", "", second)
        await asyncio.sleep(0)
        first.close.assert_awaited()
        self.assertIs(await pool.take("http://h/a.m4s", ""), second)
        await pool.close_all()

    async def test_expired_entry_is_closed_not_returned(self):
        pool = self._make_pool(ttl=0.01)
        conn = self._mock_conn()
        await pool.give("http://h/a.m4s", "", conn)
        await asyncio.sleep(0.03)
        self.assertIsNone(await pool.take("http://h/a.m4s", ""))
        conn.close.assert_awaited()

    async def test_capacity_evicts_oldest(self):
        pool = self._make_pool(max_total=2)
        conns = [self._mock_conn() for _ in range(3)]
        for i, c in enumerate(conns):
            await pool.give(f"http://h/{i}.m4s", "", c)
            await asyncio.sleep(0.001)
        conns[0].close.assert_awaited()
        self.assertIsNone(await pool.take("http://h/0.m4s", ""))
        self.assertIs(await pool.take("http://h/2.m4s", ""), conns[2])
        await pool.close_all()

    async def test_concurrent_give_never_exceeds_max_idle(self):
        pool = self._make_pool(max_total=2)
        closed = []
        conns = [FakeCdnConnection(close_delay=0, on_close=lambda _c, idx=i: closed.append(idx)) for i in range(6)]
        await asyncio.gather(*(pool.give(f"http://h/{i}.m4s", "", c) for i, c in enumerate(conns)))
        await asyncio.sleep(0)
        lp = pool._get_loop_pool(create=False)
        idle_count = sum(len(b) for b in lp.entries.values()) if lp is not None else 0
        self.assertLessEqual(idle_count, 2)
        self.assertEqual(len(closed), 6 - idle_count)
        await pool.close_all()

    async def test_close_all_cancels_reaper_and_closes_banked(self):
        pool = self._make_pool(max_total=2)
        c1 = self._mock_conn()
        await pool.give("http://h/1.m4s", "", c1)
        lp = pool._get_loop_pool(create=False)
        self.assertIsNotNone(lp)
        reaper = lp.reaper
        self.assertIsNotNone(reaper)

        await pool.close_all()
        c1.close.assert_awaited_once()
        self.assertTrue(reaper.done())
        self.assertTrue(lp.closed)
        self.assertIsNone(lp.reaper)
        self.assertEqual(len(lp.entries), 0)
        self.assertIsNone(pool._get_loop_pool(create=False))


class FragmentReuseTests(unittest.IsolatedAsyncioTestCase):
    """End-to-end through `_fetch_dash_track`: one TCP connection for two fragments."""

    async def asyncSetUp(self):
        self.server = await _Server().start()
        self._safe_patch = patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True))
        self._safe_patch.start()

    async def asyncTearDown(self):
        self._safe_patch.stop()
        await self.server.close()

    async def test_second_fragment_reuses_the_banked_socket(self):
        pool = stream.CdnKeepAlivePool(key_fn=stream.url_pool_key, max_per_key=1, max_total=8, ttl=30.0)
        headers = {"range": "bytes=0-99", "user-agent": "test"}

        conn, resp, used, length, _ = await dash_stream._fetch_dash_track(
            [self.server.url], dict(headers), "", "test", reuse_pool=pool
        )
        body = b"".join([c async for c in conn.iter_chunks()])
        self.assertEqual(len(body), 100)
        self.assertTrue(dash_stream._dash_conn_bankable(conn, resp, len(body)))
        await pool.give(used, "", conn)
        self.assertEqual(self.server.accepted, 1)

        conn2, resp2, _, _, _ = await dash_stream._fetch_dash_track(
            [self.server.url], {"range": "bytes=100-199", "user-agent": "test"}, "", "test", reuse_pool=pool
        )
        body2 = b"".join([c async for c in conn2.iter_chunks()])
        self.assertEqual(len(body2), 100)
        self.assertEqual(self.server.accepted, 1, "second fragment must not open a new TCP connection")
        self.assertEqual(len(self.server.requests), 2)
        await stream.quiet_close_conn(conn2)

    async def test_stale_banked_socket_falls_back_to_a_fresh_connect(self):
        pool = stream.CdnKeepAlivePool(key_fn=stream.url_pool_key, max_per_key=1, max_total=8, ttl=30.0)
        dead = stream.CdnConnection(self.server.url, headers={"range": "bytes=0-99"})
        await pool.give(self.server.url, "", dead)  # never connected: reuse must fail

        conn, _, _, _, _ = await dash_stream._fetch_dash_track(
            [self.server.url], {"range": "bytes=0-99"}, "", "test", reuse_pool=pool
        )
        body = b"".join([c async for c in conn.iter_chunks()])
        self.assertEqual(len(body), 100)
        self.assertEqual(self.server.accepted, 1)
        await stream.quiet_close_conn(conn)

    async def test_connection_close_responses_are_not_banked(self):
        server = await _Server(declare_connection_close=True).start()
        try:
            conn, resp, _, _, _ = await dash_stream._fetch_dash_track([server.url], {"range": "bytes=0-99"}, "", "test")
            body = b"".join([c async for c in conn.iter_chunks()])
            self.assertFalse(dash_stream._dash_conn_bankable(conn, resp, len(body)))
        finally:
            await server.close()

    async def test_cancelled_reuse_closes_pooled_socket_without_opening_fresh_connection(self):
        pool = stream.CdnKeepAlivePool(key_fn=stream.url_pool_key, max_per_key=1, max_total=8, ttl=30.0)
        entered = asyncio.Event()
        closed = asyncio.Event()

        class _BlockingReusedConn:
            closed_count = 0

            async def next_request(self, headers, path=None):
                entered.set()
                await asyncio.Future()

            async def close(self):
                self.closed_count += 1
                closed.set()

        reused = _BlockingReusedConn()
        await pool.give(self.server.url, "", reused)

        task = asyncio.create_task(
            dash_stream._fetch_dash_track([self.server.url], {"range": "bytes=0-99"}, "", "test", reuse_pool=pool)
        )
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        await asyncio.wait_for(closed.wait(), timeout=2.0)
        self.assertEqual(reused.closed_count, 1)
        self.assertEqual(self.server.accepted, 0)

    async def test_cancelled_reuse_offloads_slow_close_and_non_transport_error_closes_socket(self):
        pool = stream.CdnKeepAlivePool(key_fn=stream.url_pool_key, max_per_key=1, max_total=8, ttl=30.0)
        entered = asyncio.Event()
        release_close = asyncio.Event()
        close_finished = asyncio.Event()

        class _SlowCloseReusedConn:
            async def next_request(self, headers, path=None):
                entered.set()
                await asyncio.Future()

            async def close(self):
                await release_close.wait()
                close_finished.set()

        await pool.give(self.server.url, "", _SlowCloseReusedConn())
        task = asyncio.create_task(
            dash_stream._fetch_dash_track([self.server.url], {"range": "bytes=0-99"}, "", "test", reuse_pool=pool)
        )
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1.0)
        self.assertFalse(close_finished.is_set())
        release_close.set()
        await asyncio.wait_for(close_finished.wait(), timeout=2.0)

        err_closed = asyncio.Event()

        class _UnexpectedErrConn:
            async def next_request(self, headers, path=None):
                raise RuntimeError("unexpected decode error")

            async def close(self):
                err_closed.set()

        await pool.give(self.server.url, "", _UnexpectedErrConn())
        with self.assertRaises(RuntimeError):
            await dash_stream._fetch_dash_track([self.server.url], {"range": "bytes=0-99"}, "", "test", reuse_pool=pool)
        await asyncio.wait_for(err_closed.wait(), timeout=2.0)


class ProxyDashUnstartedGeneratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_unstarted_response_gc_closes_conn_and_releases_slot(self):
        from unittest.mock import MagicMock

        conn = AsyncMock()
        resp_headers = MagicMock()
        resp_headers.status_code = 206
        resp_headers.headers = {"content-length": "100", "content-range": "bytes 0-99/1000"}
        track = {
            "id": 80,
            "codecid": 7,
            "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v.m4s",
            "SegmentBase": {"Initialization": "0-100", "indexRange": "101-200"},
        }
        dash_data = {"dash": {"video": [track], "audio": []}}
        dash_stream.dash_concurrency.active_by_ip.clear()

        with (
            patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_stream.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(
                dash_stream,
                "_fetch_dash_track",
                AsyncMock(
                    return_value=(
                        conn,
                        resp_headers,
                        track["baseUrl"],
                        "100",
                        "bytes 0-99/1000",
                    )
                ),
            ),
        ):
            from miku.core.url_signing import sign_dash_track_url

            signed = sign_dash_track_url("BV1xx411c7mD", 0, "video", 80, 7)
            sig = signed.split("/")[4]
            async with app.test_request_context(
                signed,
                headers={"Range": "bytes=0-99"},
            ):
                resp = await dash_stream.proxy_dash("BV1xx411c7mD", 0, "video", 80, 7, sig=sig)
                self.assertEqual(resp.status_code, 206)
                self.assertNotEqual(dash_stream.dash_concurrency.active_by_ip, {})
                del resp
                gc.collect()
                await asyncio.sleep(0)

        conn.close.assert_awaited_once()
        self.assertEqual(dash_stream.dash_concurrency.active_by_ip, {})


class TestExpiredCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_shutdown_during_expired_batch_closes_remaining(self):
        pool = stream.CdnKeepAlivePool(key_fn=stream.url_pool_key, max_per_key=1, max_total=8, ttl=0.001)
        started = asyncio.Event()
        calls = 0

        async def close_first():
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                await asyncio.Event().wait()

        first = type("Conn", (), {"_connected": True, "_writer": None, "_reader": None})()
        first.close = AsyncMock(side_effect=close_first)
        second = type("Conn", (), {"_connected": True, "_writer": None, "_reader": None})()
        second.close = AsyncMock()
        lp = pool._get_loop_pool(create=True)
        lp.entries = {("", "first"): [(-1, first)], ("", "second"): [(-1, second)]}
        lp.reaper = asyncio.create_task(pool._reap(lp))
        await asyncio.wait_for(started.wait(), 1)
        await pool.close_all()
        self.assertEqual(first.close.await_count, 2)
        second.close.assert_awaited_once()
        self.assertEqual(lp.expiring, [])


class TestOriginKeyedDashPlaybackPool(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await dash_stream.playback_pool.close_all()
        dash_stream.dash_concurrency.reset()

    async def asyncTearDown(self):
        await dash_stream.playback_pool.close_all()
        dash_stream.dash_concurrency.reset()

    async def test_playback_pool_uses_origin_key_and_reuses_across_paths_and_fallback_mirrors(self):
        from fake_cdn import make_cdn_response

        self.assertIs(dash_stream.playback_pool._key_fn, stream.origin_pool_key)
        self.assertEqual(dash_stream.playback_pool._max_per_key, 4)
        self.assertEqual(dash_stream.playback_pool._max_total, 32)
        self.assertEqual(dash_stream.playback_pool._ttl, 30.0)

        # 1. Reuses pooled socket from same origin with a different request path (video vs audio track)
        video_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.m4s?e=1"
        audio_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.m4s?e=2"
        seen_paths: list[str | None] = []

        class _ReuseConn:
            def __init__(self):
                self._connected = True
                self._writer = None
                self._reader = None
                self.closed = False

            async def next_request(self, headers, *, path=None):
                seen_paths.append(path)
                return make_cdn_response(
                    206, {"content-length": "10", "content-range": "bytes 0-9/100", "content-type": "audio/mp4"}
                )

            async def close(self):
                self.closed = True

        pooled = _ReuseConn()
        await dash_stream.playback_pool.give(video_url, None, pooled)
        with (
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={"User-Agent": "ua"})),
            patch.object(
                dash_stream,
                "_resolve_safe_dash_ips",
                AsyncMock(return_value=("upos-sz-mirrorcos.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(
                dash_stream, "_fetch_dash_attempt", AsyncMock(side_effect=AssertionError("should reuse pooled"))
            ),
        ):
            conn, rh, used_url, cl, cr = await dash_stream._fetch_dash_track(
                [audio_url], {"range": "bytes=0-9"}, None, "test", reuse_pool=dash_stream.playback_pool
            )
        self.assertIs(conn, pooled)
        self.assertEqual(used_url, audio_url)
        self.assertEqual(seen_paths, ["/upgcxcode/audio.m4s?e=2"])

        # 2. Fallback candidate mirror also checks reuse_pool (no single-shot pooled_checked)
        mirror1 = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/video.m4s?e=1"
        mirror2 = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/video.m4s?e=1"
        pooled_m2 = _ReuseConn()
        await dash_stream.playback_pool.give(mirror2, None, pooled_m2)
        seen_paths.clear()
        with (
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={"User-Agent": "ua"})),
            patch.object(
                dash_stream,
                "_resolve_safe_dash_ips",
                AsyncMock(return_value=("upos-sz-mirrorhw.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(dash_stream, "_fetch_dash_attempt", AsyncMock(side_effect=TimeoutError("mirror1 failed"))),
        ):
            conn2, rh2, used_url2, _, _ = await dash_stream._fetch_dash_track(
                [mirror1, mirror2], {"range": "bytes=0-9"}, None, "test", reuse_pool=dash_stream.playback_pool
            )
        self.assertIs(conn2, pooled_m2)
        self.assertEqual(used_url2, mirror2)
        self.assertEqual(seen_paths, ["/upgcxcode/video.m4s?e=1"])

        # 3. _retry_proxy_with_fresh_playurl passes reuse_pool=playback_pool
        fresh_track = {
            "id": 80,
            "codecid": 7,
            "baseUrl": "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/v.m4s?deadline=200",
            "SegmentBase": {"Initialization": "0-100", "indexRange": "101-200"},
        }
        fetch_mock = AsyncMock(return_value=(None, None, None, None, None))
        with (
            patch.object(
                dash_stream,
                "_refresh_dash_data",
                AsyncMock(return_value={"dash": {"video": [fresh_track], "audio": []}}),
            ),
            patch.object(
                dash_stream,
                "_filter_eager_safe_dash_urls",
                AsyncMock(return_value=([fresh_track["baseUrl"]], {fresh_track["baseUrl"]})),
            ),
            patch.object(dash_stream, "_fetch_dash_track", fetch_mock),
        ):
            await dash_stream._retry_proxy_with_fresh_playurl(
                "BV1xx411c7mD",
                0,
                "video",
                80,
                7,
                ["https://upos-sz-mirrorali.bilivideo.com/upgcxcode/v.m4s?deadline=100"],
                {"range": "bytes=0-9"},
                None,
                "test",
            )
        self.assertIs(fetch_mock.await_args.kwargs.get("reuse_pool"), dash_stream.playback_pool)

    async def test_dash_proxy_offloads_slow_close_on_stream_cut(self):
        from fake_cdn import make_cdn_response
        from miku.app import app
        from miku.core.url_signing import sign_dash_track_url

        release = asyncio.Event()
        close_started = asyncio.Event()

        class _SlowCloseDashConn:
            def __init__(self):
                self._connected = True
                self._writer = None
                self._reader = None
                self.closed = False

            async def iter_chunks(self):
                yield b"chunk"
                raise ConnectionResetError("cut")

            async def close(self):
                close_started.set()
                await release.wait()
                self.closed = True

        conn = _SlowCloseDashConn()
        track = {"id": 80, "codecid": 7, "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v.m4s"}
        rh = make_cdn_response(206, {"content-type": "video/mp4", "content-length": "100"})
        signed = sign_dash_track_url("BV1xx411c7mD", 0, "video", 80, 7)
        sig = signed.split("/")[4]
        with (
            patch.object(
                dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {"video": [track], "audio": []}})
            ),
            patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_stream.TicketManager, "get_ticket", AsyncMock(return_value=None)),
            patch.object(
                dash_stream,
                "_fetch_dash_track",
                AsyncMock(return_value=(conn, rh, track["baseUrl"], "100", "bytes 0-99/1000")),
            ),
            patch.object(dash_stream, "_failover_dash_conn", AsyncMock(side_effect=RuntimeError("no more mirrors"))),
        ):
            async with app.test_request_context(signed, headers={"Range": "bytes=0-99"}):
                resp = await dash_stream.proxy_dash("BV1xx411c7mD", 0, "video", 80, 7, sig=sig)

                async def _drain():
                    async with resp.response as body:
                        return b"".join([c async for c in aiter(body)])

                with self.assertRaises(RuntimeError):
                    await asyncio.wait_for(_drain(), timeout=0.2)

        self.assertEqual(dash_stream.dash_concurrency.active_by_ip, {})
        await asyncio.wait_for(close_started.wait(), timeout=0.2)
        release.set()
        await asyncio.sleep(0)
        self.assertTrue(conn.closed)


if __name__ == "__main__":
    unittest.main()
