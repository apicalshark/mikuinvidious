# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for live gotcha failover, HLS live backup rotation, and progressive VOD mirror synthesis."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fake_cdn import FakeCdnConnection, make_cdn_response
from fake_http import FakeStreamClient, FakeStreamResponse


class TestGotchaRouteSynthesis(unittest.TestCase):
    def test_synthesize_gotcha_urls_variants_and_strict_host_validation(self):
        from miku.media.live_manager import expand_live_url_candidates, synthesize_gotcha_urls

        base = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/live_123.flv?expires=999&token=abc"
        variants = synthesize_gotcha_urls(base)
        self.assertEqual(
            variants,
            [
                "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/live_123.flv?expires=999&token=abc",
                "https://d1--ov-gotcha207b.bilivideo.com/live-bvc/525756/live_123.flv?expires=999&token=abc",
                "https://d1--cn-gotcha207.bilivideo.com/live-bvc/525756/live_123.flv?expires=999&token=abc",
                "https://d1--cn-gotcha207b.bilivideo.com/live-bvc/525756/live_123.flv?expires=999&token=abc",
            ],
        )

        cn_url = "https://d1--cn-gotcha04b.bilivideo.cn:8443/live-bvc/1/index.m3u8?k=1"
        self.assertEqual(
            synthesize_gotcha_urls(cn_url, preferred_route="cnb"),
            [
                "https://d1--cn-gotcha04b.bilivideo.cn:8443/live-bvc/1/index.m3u8?k=1",
                "https://d1--ov-gotcha04.bilivideo.cn:8443/live-bvc/1/index.m3u8?k=1",
                "https://d1--ov-gotcha04b.bilivideo.cn:8443/live-bvc/1/index.m3u8?k=1",
                "https://d1--cn-gotcha04.bilivideo.cn:8443/live-bvc/1/index.m3u8?k=1",
            ],
        )

        bare = "https://ov-gotcha01.bilivideo.com/live-bvc/9/stream.flv"
        self.assertEqual(
            synthesize_gotcha_urls(bare),
            [
                "https://ov-gotcha01.bilivideo.com/live-bvc/9/stream.flv",
                "https://ov-gotcha01b.bilivideo.com/live-bvc/9/stream.flv",
                "https://cn-gotcha01.bilivideo.com/live-bvc/9/stream.flv",
                "https://cn-gotcha01b.bilivideo.com/live-bvc/9/stream.flv",
            ],
        )

        for invalid in (
            "https://d1--ov-gotcha207.bilivideo.com.evil.com/live-bvc/1.flv",
            "https://d1--cn-gotcha.bilivideo.com/live-bvc/1.flv",
            "https://bad-ov-gotcha207.bilivideo.com/live-bvc/1.flv",
            "https://upos-sz-mirroraliov.bilivideo.com/live-bvc/1.flv",
            "https://user:pass@d1--ov-gotcha207.bilivideo.com/live-bvc/1.flv",
            "ftp://d1--ov-gotcha207.bilivideo.com/live-bvc/1.flv",
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(synthesize_gotcha_urls(invalid), [])

        u0 = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/1.flv?t=1"
        u1 = "https://d1--ov-gotcha208.bilivideo.com/live-bvc/1.flv?t=2"
        auto_order = expand_live_url_candidates([u0, u1], preferred_route="auto")
        self.assertEqual(auto_order[:2], [u0, u1])
        self.assertIn("https://d1--ov-gotcha207.bilivideo.com/live-bvc/1.flv?t=1", auto_order)
        self.assertIn(
            "https://d1--cnb-gotcha207.bilivideo.com/live-bvc/1.flv?t=1".replace("cnb-gotcha207", "cn-gotcha207b"),
            auto_order,
        )

        ov_order = expand_live_url_candidates([u0], preferred_route="ov")
        self.assertEqual(ov_order[0], "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1.flv?t=1")
        self.assertIn(u0, ov_order[1:])


class TestLiveViewBackupExtraction(unittest.IsolatedAsyncioTestCase):
    async def test_extracts_all_url_info_and_caches_bak_keys_with_cdn_route(self):
        import miku.views.live as views_live

        codec = {
            "codec_name": "avc",
            "base_url": "/live-bvc/1234/live_100.flv",
            "url_info": [
                {"host": "https://d1--cn-gotcha207.bilivideo.com", "extra": "?t=primary"},
                {"host": "https://d1--ov-gotcha208.bilivideo.com", "extra": "?t=backup"},
            ],
        }

        play_data = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_stream",
                        "format": [{"format_name": "flv", "codec": [codec]}],
                    }
                ],
                "g_qn_desc": [{"qn": 10000, "desc": "Original"}],
            }
        }
        fake_info_data = {
            "room_info": {
                "title": "Gotcha Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 10,
                "live_start_time": 0,
            },
            "anchor_info": {"base_info": {"uname": "Streamer", "face": ""}},
        }

        pipe = MagicMock()
        pipe.execute = AsyncMock()

        with (
            patch.dict(views_live.appconf["live"], {"prefer_hls": False, "cdn_route": "ov"}, clear=False),
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.live.cache_set", new=AsyncMock()),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", new=AsyncMock(return_value=play_data)),
            patch.object(views_live.appredis, "pipeline", return_value=pipe) as pipeline,
        ):
            payload = await views_live._build_live_room_data(7788, "live:room:7788:flv", prefer_hls=False)

        expected_primary = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1234/live_100.flv?t=primary"
        self.assertEqual(payload["supported_src"], [{"quality": 10000, "new_description": "Original"}])
        self.assertNotIn("url", payload["supported_src"][0])

        self.assertEqual(pipeline.call_count, 2)
        self.assertEqual(pipe.execute.await_count, 2)
        pipe_writes = {call.args[0]: call.args[2] for call in pipe.setex.call_args_list}
        self.assertEqual(pipe_writes["miku_live_flv_7788_10000"], expected_primary)
        self.assertEqual(pipe_writes["miku_live_flv_7788"], expected_primary)

        bak_list = json.loads(pipe_writes["miku_live_flv_7788_10000_bak"])
        self.assertEqual(json.loads(pipe_writes["miku_live_flv_7788_bak"]), bak_list)
        self.assertIn("https://d1--cn-gotcha207.bilivideo.com/live-bvc/1234/live_100.flv?t=primary", bak_list)
        self.assertIn("https://d1--ov-gotcha208.bilivideo.com/live-bvc/1234/live_100.flv?t=backup", bak_list)
        self.assertNotIn(expected_primary, bak_list)
        self.assertEqual(
            [call.args for call in pipe.setex.call_args_list[-2:]],
            [
                ("miku_live_flv_7788", 1800, expected_primary),
                ("miku_live_flv_7788_bak", 1800, pipe_writes["miku_live_flv_7788_10000_bak"]),
            ],
        )

    async def test_durl_fallback_caches_primary_and_empty_backups_transactionally(self):
        import miku.views.live as views_live

        fake_info_data = {
            "room_info": {
                "title": "Durl Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 10,
                "live_start_time": 0,
            },
            "anchor_info": {"base_info": {"uname": "Streamer", "face": ""}},
        }
        empty_play_data = {"play_url": {"stream": [], "g_qn_desc": []}}
        durl_url = "https://cdn.example.com/live/7789.flv?t=1"
        fb_play_url = {"durl": [{"url": durl_url}]}

        pipe = MagicMock()
        pipe.execute = AsyncMock()

        with (
            patch.dict(views_live.appconf["live"], {"prefer_hls": False, "cdn_route": "auto"}, clear=False),
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.live.cache_set", new=AsyncMock()),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", new=AsyncMock(return_value=empty_play_data)),
            patch("miku.api.live.LiveRoom.get_room_play_url", new=AsyncMock(return_value=fb_play_url)),
            patch.object(views_live.appredis, "pipeline", return_value=pipe) as pipeline,
        ):
            payload = await views_live._build_live_room_data(7789, "live:room:7789:flv", prefer_hls=False)

        self.assertEqual(payload["supported_src"], [{"quality": "default", "new_description": "Default"}])
        self.assertNotIn("url", payload["supported_src"][0])
        pipeline.assert_called_once_with(transaction=True)
        self.assertEqual(
            [call.args for call in pipe.setex.call_args_list],
            [
                ("miku_live_flv_7789", 1800, durl_url),
                ("miku_live_flv_7789_bak", 1800, "[]"),
            ],
        )
        pipe.execute.assert_awaited_once_with()


class TestLiveStreamFailover(unittest.IsolatedAsyncioTestCase):
    async def test_rotates_on_http_403_and_connect_error_skipping_unsafe_backup(self):
        from miku.media.live_manager import LiveStreamManager

        primary = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/1/stream.flv"
        unsafe_bak = "http://127.0.0.1/evil.flv"
        err_bak = "https://d1--cn-gotcha207b.bilivideo.com/live-bvc/1/stream.flv"
        good_bak = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/stream.flv"

        requested = []

        def _handle_stream(method, url, headers=None, follow_redirects=False):
            requested.append(url)
            if url == primary:
                return FakeStreamResponse(403, headers={"content-type": "video/x-flv"})
            if url == err_bak:
                raise httpx.ConnectError("NXDOMAIN")
            if url == good_bak:
                return FakeStreamResponse(
                    200,
                    headers={"content-type": "video/x-flv"},
                    chunks=[b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"],
                )
            raise AssertionError(f"Unexpected URL requested: {url}")

        async def fake_is_safe(url):
            return url != unsafe_bak

        mgr = LiveStreamManager()
        with (
            patch(
                "miku.media.live_manager.Network.get_media_async_client",
                AsyncMock(return_value=FakeStreamClient(_handle_stream)),
            ),
            patch("miku.media.proxy.is_safe_proxy_url", side_effect=fake_is_safe),
        ):
            stream, q = await mgr.subscribe(
                primary,
                {"User-Agent": "ua"},
                {},
                "cid-1",
                backup_urls=[unsafe_bak, err_bak, good_bak],
            )
            first_chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            end_marker = await asyncio.wait_for(q.get(), timeout=1.0)

        self.assertEqual(requested, [primary, err_bak, good_bak])
        self.assertEqual(stream.status_code, 200)
        self.assertTrue(first_chunk.startswith(b"FLV"))
        self.assertIsNotNone(end_marker)
        self.assertIn(primary, mgr.streams)

    async def test_stops_once_all_candidates_fail_without_hammering_primary(self):
        from miku.media.live_manager import LiveStream

        u1 = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/1/stream.flv"
        u2 = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/stream.flv"
        requested = []

        def handler(req: httpx.Request) -> httpx.Response:
            requested.append(str(req.url))
            return httpx.Response(404)

        stream = LiveStream(u1, {}, {}, backup_urls=[u2])
        stream.is_running = True
        q: asyncio.Queue = asyncio.Queue()
        stream.clients["c1"] = q

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            with (
                patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=client)),
                patch("miku.media.proxy.is_safe_proxy_url", AsyncMock(return_value=True)),
            ):
                await stream._stream_loop()
        finally:
            await client.aclose()

        self.assertEqual(requested, [u1, u2])
        self.assertFalse(stream.is_running)
        self.assertTrue(stream.header_ready.is_set())
        self.assertIsNone(q.get_nowait())

    async def test_established_stream_recovers_when_late_backup_and_primary_return_503(self):
        from miku.media.live_manager import LiveStream

        primary = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/1/stream.flv"
        backup = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/stream.flv"
        stream = LiveStream(primary, {}, {})
        stream.is_running = True
        stream.clients["c1"] = queue = asyncio.Queue()
        requested = []

        class InterruptedStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"A" * LiveStream.CHUNK_READ_SIZE
                raise httpx.ReadError("interrupted")

        def handler(req):
            requested.append(str(req.url))
            if len(requested) == 1:
                return httpx.Response(200, stream=InterruptedStream())
            if len(requested) == 2:
                stream._extend_backups([backup])
            if len(requested) == 5:
                return httpx.Response(200, content=b"recovered")
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with (
                patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=client)),
                patch("miku.media.proxy.is_safe_proxy_url", AsyncMock(return_value=True)),
                patch("miku.media.live_manager.asyncio.sleep", new_callable=AsyncMock) as sleep,
            ):
                await asyncio.wait_for(stream._stream_loop(), timeout=1)

        self.assertEqual(requested, [primary, primary, backup, primary, backup])
        self.assertEqual([call.args for call in sleep.await_args_list if call.args[0] >= 1], [(2,), (4,)])
        self.assertEqual(queue.get_nowait(), b"A" * LiveStream.CHUNK_READ_SIZE)
        self.assertEqual(queue.get_nowait(), b"recovered")

    async def test_established_stream_retries_primary_and_keeps_unsafe_backup_blocked(self):
        from miku.media.live_manager import LiveStream

        primary = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/1/stream.flv"
        unsafe_bak = "http://127.0.0.1/evil.flv"
        stream = LiveStream(primary, {}, {}, backup_urls=[unsafe_bak])
        stream.is_running = True
        stream.clients["c1"] = queue = asyncio.Queue()
        requested = []
        safety_checked = []

        class InterruptedStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"A" * LiveStream.CHUNK_READ_SIZE
                raise httpx.ReadError("interrupted")

        def handler(req):
            requested.append(str(req.url))
            if len(requested) == 1:
                return httpx.Response(200, stream=InterruptedStream())
            if len(requested) == 2:
                return httpx.Response(503)
            return httpx.Response(200, content=b"recovered")

        async def fake_safe(url):
            safety_checked.append(url)
            return url != unsafe_bak

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with (
                patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=client)),
                patch("miku.media.proxy.is_safe_proxy_url", side_effect=fake_safe),
                patch("miku.media.live_manager.asyncio.sleep", new_callable=AsyncMock) as sleep,
            ):
                await asyncio.wait_for(stream._stream_loop(), timeout=1)

        self.assertEqual(requested, [primary, primary, primary])
        self.assertEqual(safety_checked, [unsafe_bak])
        self.assertEqual([call.args for call in sleep.await_args_list if call.args[0] >= 1], [(2,), (4,)])
        self.assertEqual(queue.get_nowait(), b"A" * LiveStream.CHUNK_READ_SIZE)
        self.assertEqual(queue.get_nowait(), b"recovered")

    def test_flv_header_scan_window_and_hevc_markers(self):
        from miku.media.live_manager import LiveStream, has_gotcha_backups

        self.assertTrue(has_gotcha_backups("https://d1--cn-gotcha207.bilivideo.com/live-bvc/1/stream.m3u8"))
        self.assertFalse(has_gotcha_backups("https://upos-sz-mirrorcos.bilivideo.com/live-bvc/1/stream.m3u8"))
        self.assertFalse(has_gotcha_backups("https://user:pass@d1--cn-gotcha207.bilivideo.com/stream.m3u8"))

        for marker in (b"\x1c\x00\x00\x00\x00", b"\x90hvc1", b"\x90av01", b"\x90avc1"):
            stream = LiveStream("https://d1--cn-gotcha207.bilivideo.com/s.flv", {}, {})
            payload = marker + b"\x01\x02\x03"
            tag = (
                b"\x09"
                + len(payload).to_bytes(3, "big")
                + b"\x00" * 7
                + payload
                + (11 + len(payload)).to_bytes(4, "big")
            )
            stream._parse_flv_tags(tag)
            self.assertEqual(stream.video_seq_header, tag)

        bounded = LiveStream("https://d1--cn-gotcha207.bilivideo.com/s.flv", {}, {})
        bounded._parse_flv_tags(b"\x00" * LiveStream.FLV_HEADER_SCAN_LIMIT)
        flv_hdr = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"
        bounded._parse_flv_tags(flv_hdr)
        self.assertEqual(bounded.flv_header, b"")
        bounded._flv_scan_bytes = 0
        bounded._parse_flv_tags(flv_hdr)
        self.assertEqual(bounded.flv_header, flv_hdr)

    async def test_small_flv_chunks_stream_immediately_without_buffering_stall(self):
        from miku.media.live_manager import LiveStream

        url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/small.flv"
        first_chunk = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00" + b"\x00" * 512
        second_chunk = b"second-frame"
        release_second = asyncio.Event()

        class DripStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield first_chunk
                await release_second.wait()
                yield second_chunk

        stream = LiveStream(url, {}, {})
        stream.is_running = True
        q: asyncio.Queue = asyncio.Queue()
        stream.clients["c1"] = q

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, stream=DripStream()))
        ) as client:
            with patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=client)):
                loop_task = asyncio.create_task(stream._stream_loop())
                try:
                    await asyncio.wait_for(stream.header_ready.wait(), timeout=1.0)
                    got1 = await asyncio.wait_for(q.get(), timeout=1.0)
                    self.assertEqual(got1, first_chunk)
                    self.assertEqual(stream.flv_header, first_chunk[:13])
                    release_second.set()
                    got2 = await asyncio.wait_for(q.get(), timeout=1.0)
                    self.assertEqual(got2, second_chunk)
                    await asyncio.wait_for(loop_task, timeout=1.0)
                finally:
                    release_second.set()
                    if not loop_task.done():
                        loop_task.cancel()
                        await asyncio.gather(loop_task, return_exceptions=True)

    async def test_read_silence_timeout_does_not_terminate_stream_or_emit_false_eof(self):
        from miku.media.live_manager import LiveStream

        url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/quiet.flv"
        chunk1 = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00chunk1"
        chunk2 = b"chunk2-after-silence"

        class QuietStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield chunk1
                await asyncio.sleep(0.15)
                yield chunk2

        stream = LiveStream(url, {}, {})
        stream.CHUNK_READ_TIMEOUT = 0.04
        stream.is_running = True
        q: asyncio.Queue = asyncio.Queue()
        stream.clients["c1"] = q

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, stream=QuietStream()))
        ) as client:
            with patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=client)):
                await asyncio.wait_for(stream._stream_loop(), timeout=2.0)

        received = []
        while not q.empty():
            received.append(q.get_nowait())
        self.assertGreaterEqual(len(received), 2)
        self.assertEqual(received[0], chunk1)
        self.assertEqual(received[1], chunk2)

    def test_flv_header_parsing_across_small_chunk_boundaries_and_buffer_cleanup(self):
        from miku.media.live_manager import LiveStream

        flv_hdr = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"
        meta_payload = b"\x02\x00\x0aonMetaData\x08\x00\x00\x00\x00\x00\x00\x09"
        meta_tag = (
            b"\x12"
            + len(meta_payload).to_bytes(3, "big")
            + b"\x00" * 7
            + meta_payload
            + (11 + len(meta_payload)).to_bytes(4, "big")
        )
        video_payload = b"\x17\x00\x00\x00\x00\x01\x42\x00\x1e"
        video_tag = (
            b"\x09"
            + len(video_payload).to_bytes(3, "big")
            + b"\x00" * 7
            + video_payload
            + (11 + len(video_payload)).to_bytes(4, "big")
        )
        audio_payload = b"\xaf\x00\x12\x10"
        audio_tag = (
            b"\x08"
            + len(audio_payload).to_bytes(3, "big")
            + b"\x00" * 7
            + audio_payload
            + (11 + len(audio_payload)).to_bytes(4, "big")
        )
        full = flv_hdr + meta_tag + video_tag + audio_tag

        stream = LiveStream("https://d1--cn-gotcha207.bilivideo.com/s.flv", {}, {})
        for i in range(0, len(full), 7):
            stream._parse_flv_tags(full[i : i + 7])

        self.assertEqual(stream.flv_header, flv_hdr)
        self.assertEqual(stream.metadata_tag, meta_tag)
        self.assertEqual(stream.video_seq_header, video_tag)
        self.assertEqual(stream.audio_seq_header, audio_tag)
        self.assertEqual(len(stream._flv_scan_buf), 0)

    def test_chunk_buffer_enforces_byte_and_count_limits(self):
        from miku.media.live_manager import LiveStream

        stream = LiveStream("https://d1--cn-gotcha207.bilivideo.com/s.flv", {}, {})
        for _ in range(stream.CHUNK_BUFFER_MAXLEN + 20):
            stream._append_chunk_buffer(b"x" * 100)
        self.assertEqual(len(stream.chunk_buffer), stream.CHUNK_BUFFER_MAXLEN)
        self.assertEqual(stream._chunk_buffer_bytes, sum(len(c) for c in stream.chunk_buffer))

        big = b"y" * (512 * 1024)
        for _ in range(6):
            stream._append_chunk_buffer(big)
        self.assertLessEqual(stream._chunk_buffer_bytes, stream.CHUNK_BUFFER_MAX_BYTES)
        self.assertEqual(stream._chunk_buffer_bytes, sum(len(c) for c in stream.chunk_buffer))

    async def test_live_stream_uses_media_async_client(self):
        from miku.media.live_manager import LiveStream

        url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/stream.flv"
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(200, content=b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00")
            )
        )
        stream = LiveStream(url, {}, {})
        stream.is_running = True
        q: asyncio.Queue = asyncio.Queue()
        stream.clients["c1"] = q

        api_mock = AsyncMock(side_effect=AssertionError("LiveStream must use get_media_async_client()"))
        media_mock = AsyncMock(return_value=client)
        try:
            with (
                patch("miku.media.live_manager.Network.get_async_client", api_mock),
                patch("miku.media.live_manager.Network.get_media_async_client", media_mock),
            ):
                await stream._stream_loop()
        finally:
            await client.aclose()

        media_mock.assert_awaited_once_with()
        api_mock.assert_not_called()
        self.assertEqual(stream.status_code, 200)

    async def test_subscribe_cancellation_before_headers_removes_client(self):
        from miku.media.live_manager import LiveStream, LiveStreamManager

        manager = LiveStreamManager()
        url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/cancel.flv"

        async def fake_start(self_stream):
            self_stream.is_running = True

        with patch.object(LiveStream, "start", fake_start):
            task = asyncio.create_task(manager.subscribe(url, {}, {}, "cancelled-client"))
            await asyncio.sleep(0.01)
            stream = manager.streams[url]
            self.assertIn("cancelled-client", stream.clients)

            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

            self.assertNotIn("cancelled-client", stream.clients)

        if manager._cleanup_task is not None:
            manager._cleanup_task.cancel()
            await asyncio.gather(manager._cleanup_task, return_exceptions=True)

    async def test_stalled_consumer_is_evicted_after_repeated_overflows(self):
        from miku.media.live_manager import LiveStream

        url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/stalled.flv"

        class MultiChunkStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for i in range(20):
                    yield f"chunk-{i:03d}".encode()
                    await asyncio.sleep(0)

        stream = LiveStream(url, {}, {})
        stream.MAX_CLIENT_OVERFLOWS = 2
        stream.is_running = True
        stalled_q: asyncio.Queue = asyncio.Queue(maxsize=2)
        stream.clients["stalled"] = stalled_q
        stream._client_prev_qsize["stalled"] = 0

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, stream=MultiChunkStream()))
        ) as client:
            with patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=client)):
                await asyncio.wait_for(stream._stream_loop(), timeout=2.0)

        self.assertNotIn("stalled", stream.clients)
        self.assertNotIn("stalled", stream._client_overflows)

    async def test_stream_ended_tag_and_remove_client_deliver_sentinels_on_full_queue(self):
        from miku.media.live_manager import LiveStream

        url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/ended.flv"
        stream = LiveStream(url, {}, {})

        full_q: asyncio.Queue = asyncio.Queue(maxsize=1)
        full_q.put_nowait(b"stale-chunk")
        stream.clients["client-a"] = full_q
        stream.remove_client("client-a", reason="test")
        self.assertNotIn("client-a", stream.clients)
        self.assertIsNone(full_q.get_nowait())

        ended_tag = stream._create_stream_ended_tag()
        teardown_q: asyncio.Queue = asyncio.Queue(maxsize=1)
        teardown_q.put_nowait(b"old-data")
        stream._force_put_nowait(teardown_q, ended_tag)
        self.assertEqual(teardown_q.get_nowait(), ended_tag)

        class NaturalEndStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"

        stream2 = LiveStream(url, {}, {})
        stream2.is_running = True
        q2: asyncio.Queue = asyncio.Queue(maxsize=1)
        q2.put_nowait(b"preexisting")
        stream2.clients["client-b"] = q2
        stream2._client_prev_qsize["client-b"] = 1

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, stream=NaturalEndStream()))
        ) as client:
            with patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=client)):
                await asyncio.wait_for(stream2._stream_loop(), timeout=2.0)

        self.assertEqual(q2.qsize(), 1)
        self.assertIsNone(q2.get_nowait())


class TestLiveProxyAndVodMirrorFailover(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import miku.media.proxy as proxy
        import miku.services.cache as svc_cache

        svc_cache._breakers.clear()
        proxy.direct_stream_slots.reset()
        proxy.live_stream_slots.reset()
        proxy._proxy_host_health.clear()
        await proxy.progressive_keepalive_pool.close_all()
        await proxy.hls_keepalive_pool.close_all()

    async def asyncTearDown(self):
        import miku.media.proxy as proxy
        import miku.services.cache as svc_cache

        proxy.direct_stream_slots.reset()
        proxy.live_stream_slots.reset()
        proxy._proxy_host_health.clear()
        await proxy.progressive_keepalive_pool.close_all()
        await proxy.hls_keepalive_pool.close_all()
        svc_cache._breakers.clear()

    async def test_first_live_quality_entry_skips_bak_keys(self):
        import miku.media.proxy as proxy

        scan = AsyncMock(return_value=(0, [b"miku_live_flv_123_custom_bak", b"miku_live_flv_123_custom"]))
        seen_mgets = []

        async def fake_mget(keys):
            seen_mgets.append(list(keys))
            out = []
            for cache_name in keys:
                if cache_name == "miku_live_flv_123_custom":
                    out.append(b"https://d1--ov-gotcha207.bilivideo.com/live.flv")
                elif cache_name == "miku_live_flv_123_custom_bak":
                    out.append(b'["https://d1--cn-gotcha207.bilivideo.com/live.flv"]')
                else:
                    out.append(None)
            return out

        with patch.object(proxy.appredis, "scan", scan), patch.object(proxy.appredis, "mget", side_effect=fake_mget):
            url, bak_key, prefetched_bak = await proxy._first_live_quality_entry("123", fmt="flv")

        self.assertEqual(url, b"https://d1--ov-gotcha207.bilivideo.com/live.flv")
        self.assertEqual(bak_key, "miku_live_flv_123_custom_bak")
        self.assertEqual(prefetched_bak, b'["https://d1--cn-gotcha207.bilivideo.com/live.flv"]')
        self.assertEqual(len(seen_mgets), 2)
        self.assertEqual(seen_mgets[1], ["miku_live_flv_123_custom", "miku_live_flv_123_custom_bak"])

    async def test_proxy_live_flv_passes_redis_bak_and_gotcha_variants_to_live_manager(self):
        import miku.media.proxy as proxy
        from miku.app import app

        primary = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/100/live.flv?t=1"
        extra_bak = "https://d1--ov-gotcha208.bilivideo.com/live-bvc/100/live.flv?t=2"
        redis_map = {
            "miku_live_flv_100_10000": primary.encode(),
            "miku_live_flv_100_10000_bak": json.dumps([extra_bak]).encode(),
        }
        captured = {}

        async def fake_subscribe(url, headers, cookies, client_id, backup_urls=None):
            captured["url"] = url
            captured["backup_urls"] = backup_urls
            s = SimpleNamespace(status_code=200, header_ready=asyncio.Event(), remove_client=lambda *a, **kw: None)
            s.header_ready.set()
            q = asyncio.Queue()
            q.put_nowait(b"FLV")
            q.put_nowait(None)
            return s, q

        async def fake_redis_mget(keys):
            return [redis_map.get(k) for k in keys]

        with (
            patch.object(proxy.appredis, "mget", side_effect=fake_redis_mget) as mock_mget,
            patch.object(proxy.appredis, "get", AsyncMock(side_effect=AssertionError("unexpected extra GET"))),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy.live_manager, "subscribe", side_effect=fake_subscribe),
        ):
            async with app.test_request_context("/proxy/live/100_10000?format=flv", headers={"X-Real-IP": "10.1.1.1"}):
                resp = await proxy.proxy_main("live/100_10000")
            async with resp.response as body:
                data = b"".join([c async for c in aiter(body)])

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data, b"FLV")
        self.assertEqual(mock_mget.call_count, 1)
        self.assertEqual(captured["url"], primary)
        self.assertIn(extra_bak, captured["backup_urls"])
        self.assertIn("https://d1--ov-gotcha207.bilivideo.com/live-bvc/100/live.flv?t=1", captured["backup_urls"])

    async def test_proxy_live_hls_rotates_backup_on_connect_fail_and_403(self):
        import miku.media.proxy as proxy
        from miku.app import app
        from miku.media.stream import CdnResponse

        primary = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/55/index.m3u8?t=1"
        unsafe_bak = "http://127.0.0.1/evil.m3u8"
        good_bak = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/55/index.m3u8?t=backup"
        redis_map = {
            "miku_live_hls_55_10000": primary.encode(),
            "miku_live_hls_55_10000_bak": json.dumps([unsafe_bak, good_bak]).encode(),
        }

        attempted = []
        checked = []

        async def fake_establish(target_url, headers, proxy_url, label=""):
            attempted.append(target_url)
            if target_url != good_bak:
                return None, None
            rh = CdnResponse()
            rh.status_code = 200
            rh.headers = {"content-type": "application/vnd.apple.mpegurl"}
            return FakeCdnConnection(chunks=[b"#EXTM3U\n#EXTINF:1.0,\nseg1.m4s\n"], debug_body=b"forbidden"), rh

        async def fake_safe(target_url):
            checked.append(target_url)
            return target_url != unsafe_bak

        async def fake_redis_mget(keys):
            return [redis_map.get(k) for k in keys]

        with (
            patch.dict(proxy.appconf["live"], {"cdn_route": "auto"}),
            patch.object(proxy.appredis, "mget", side_effect=fake_redis_mget),
            patch.object(proxy, "is_safe_proxy_url", side_effect=fake_safe),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
            patch.object(proxy, "_cdn_handshake", side_effect=fake_establish),
        ):
            async with app.test_request_context("/proxy/live/55_10000?format=hls", headers={"X-Real-IP": "10.1.1.2"}):
                resp = await proxy.proxy_main("live/55_10000")
                text = await resp.get_data(as_text=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn("/proxy/live_hls?sig=", text)
        self.assertEqual(attempted[0], primary)
        self.assertIn(good_bak, attempted)
        self.assertIn(unsafe_bak, checked)
        self.assertNotIn(unsafe_bak, attempted)

        # Now test HTTP 403 -> ticket refresh 403 -> backup rotation succeeds
        proxy._proxy_host_health.clear()
        attempted.clear()
        checked.clear()
        bad_conn = FakeCdnConnection(debug_body=b"forbidden")

        async def fake_403_then_200(target_url, headers, proxy_url, label="handshake"):
            attempted.append(target_url)
            rh = CdnResponse()
            if target_url == primary:
                rh.status_code = 403
                rh.headers = {}
                return bad_conn, rh
            if target_url != good_bak:
                return None, None
            rh.status_code = 200
            rh.headers = {"content-type": "application/vnd.apple.mpegurl"}
            return FakeCdnConnection(chunks=[b"#EXTM3U\n#EXTINF:1.0,\nseg2.m4s\n"], debug_body=b"forbidden"), rh

        with (
            patch.dict(proxy.appconf["live"], {"cdn_route": "auto"}),
            patch.object(proxy.appredis, "mget", side_effect=fake_redis_mget),
            patch.object(proxy, "is_safe_proxy_url", side_effect=fake_safe),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")) as get_ticket,
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_403_then_200),
            patch.object(proxy, "_cdn_handshake", side_effect=fake_403_then_200),
        ):
            async with app.test_request_context("/proxy/live/55_10000?format=hls", headers={"X-Real-IP": "10.1.1.2"}):
                resp2 = await proxy.proxy_main("live/55_10000")
                text2 = await resp2.get_data(as_text=True)

        self.assertEqual(resp2.status_code, 200)
        self.assertIn("seg2.m4s", text2)
        await asyncio.sleep(0)
        self.assertTrue(bad_conn.closed)
        get_ticket.assert_any_await(force_refresh=True)
        self.assertEqual(attempted, [primary, primary, good_bak])
        self.assertIn(unsafe_bak, checked)
        self.assertNotIn(unsafe_bak, attempted)

    def test_synthesize_progressive_mirrors_excludes_akamaized_and_mcdn(self):
        from miku.media.proxy import _synthesize_progressive_mirrors

        mirrors = _synthesize_progressive_mirrors("https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.mp4?e=1")
        self.assertTrue(len(mirrors) > 0)
        self.assertIn("https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/video.mp4?e=1", mirrors)
        self.assertIn("https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/video.mp4?e=1", mirrors)
        self.assertNotIn("https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/video.mp4?e=1", mirrors)
        self.assertNotIn("https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.mp4?e=1", mirrors)
        self.assertTrue(all("akamaized" not in m for m in mirrors))

        for excluded in (
            "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/video.mp4?e=1",
            "https://xy123.mcdn.bilivideo.cn/upgcxcode/video.mp4?e=1",
            "https://edge.mountaintoys.cn/upgcxcode/video.mp4?e=1",
            "https://upos-sz-mirrorcos.bilivideo.com/v1/resource/123.mp4",
            "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/123.mp4?os=mcdn",
            "https://evilbilivideo.com/upgcxcode/123.mp4",
        ):
            with self.subTest(excluded=excluded):
                self.assertEqual(_synthesize_progressive_mirrors(excluded), [])

    async def test_progressive_vod_synthesizes_mirrors_before_lower_quality_on_403_and_connect_fail(self):
        import miku.media.proxy as proxy
        from miku.app import app

        primary_80 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        bak_80 = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/80.mp4?e=1"
        primary_64 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/64.mp4?e=1"
        missing_mirror_80 = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/80.mp4?e=1"
        mirror_80 = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/80.mp4?e=1"

        redis_map = {
            "mikuinv_BV1xx411c7xx_0_80": primary_80.encode(),
            "mikuinv_BV1xx411c7xx_0_80_bak": bak_80.encode(),
            "mikuinv_BV1xx411c7xx_0_64": primary_64.encode(),
        }

        def vod_headers(conn):
            if conn.url == mirror_80:
                return make_cdn_response(200, {"content-type": "video/mp4", "content-length": "4"})
            return make_cdn_response(404 if conn.url == missing_mirror_80 else 403)

        tried_urls = []
        tracking_vod_cls = FakeCdnConnection.factory(
            chunks=[b"MP4!"],
            debug_body=b"403",
            on_init=lambda conn: tried_urls.append(conn.url),
            on_read_response_headers=vod_headers,
        )

        # Case 1: 403 on primary + _bak -> synthesized mirror succeeds before qn=64
        primary_conn = FakeCdnConnection(
            primary_80,
            chunks=[b"MP4!"],
            debug_body=b"403",
            on_read_response_headers=vod_headers,
        )
        rh_403 = make_cdn_response(403)

        async def fake_redis_get(key):
            return redis_map.get(key)

        real_cdn_handshake = proxy._cdn_handshake

        async def scoped_cdn_handshake(target_url, headers, proxy_url, label):
            if target_url == primary_80:
                return primary_conn, rh_403
            return await real_cdn_handshake(target_url, headers, proxy_url, label)

        with (
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "delete", AsyncMock(return_value=1)),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_conn, rh_403))),
            patch.object(proxy, "_cdn_handshake", side_effect=scoped_cdn_handshake),
            patch.object(proxy, "CdnConnection", tracking_vod_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": "10.1.1.3"}
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data, b"MP4!")
        self.assertLess(tried_urls.index(bak_80), tried_urls.index(missing_mirror_80))
        self.assertLess(tried_urls.index(missing_mirror_80), tried_urls.index(mirror_80))
        self.assertNotIn(primary_64, tried_urls)

        async def fail_connect(url, headers, proxy_url):
            tried_urls.append(url)
            return None, None

        # Case 2: connect failure (conn is None) on primary + _bak -> synthesized mirror succeeds
        await proxy.progressive_keepalive_pool.close_all()
        proxy._proxy_host_health.clear()
        tried_urls.clear()
        with (
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fail_connect),
            patch.object(proxy, "CdnConnection", tracking_vod_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": "10.1.1.3"}
            ):
                resp2 = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp2.response as body2:
                    data2 = b"".join([c async for c in aiter(body2)])

        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(data2, b"MP4!")
        self.assertLess(tried_urls.index(bak_80), tried_urls.index(missing_mirror_80))
        self.assertLess(tried_urls.index(missing_mirror_80), tried_urls.index(mirror_80))

    def test_is_acceptable_progressive_status(self):
        from miku.media.proxy import _is_acceptable_progressive_status

        for ok_status in (200, 206):
            self.assertTrue(_is_acceptable_progressive_status(ok_status, None))
            self.assertTrue(_is_acceptable_progressive_status(ok_status, {}))

        for bad_status in (301, 302, 303, 307, 308, 403, 404, 412, 500, 514):
            self.assertFalse(_is_acceptable_progressive_status(bad_status, {}))
            self.assertFalse(_is_acceptable_progressive_status(bad_status, {"If-None-Match": '"v1"'}))

        self.assertFalse(_is_acceptable_progressive_status(304, None))
        self.assertFalse(_is_acceptable_progressive_status(304, {}))
        self.assertFalse(_is_acceptable_progressive_status(304, {"if-none-match": ""}))
        self.assertTrue(_is_acceptable_progressive_status(304, {"if-modified-since": "Wed, 21 Oct 2015 07:28:00 GMT"}))
        self.assertTrue(_is_acceptable_progressive_status(304, {"If-Modified-Since": "Wed, 21 Oct 2015 07:28:00 GMT"}))
        self.assertTrue(_is_acceptable_progressive_status(304, {"if-none-match": '"etag1"'}))
        self.assertTrue(_is_acceptable_progressive_status(304, {"IF-NONE-MATCH": '"etag1"'}))

    async def test_progressive_vod_302_failover_skips_redirects_to_working_mirror_and_handles_all_302(self):
        import miku.media.proxy as proxy
        from miku.app import app

        primary_80 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        bak_80 = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/80.mp4?e=1"
        primary_64 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/64.mp4?e=1"
        redir_mirror_80 = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/80.mp4?e=1"
        good_mirror_80 = "https://cn-hk-eq-01-05.bilivideo.com/upgcxcode/80.mp4?e=1"

        redis_map = {
            "mikuinv_BV1xx411c7xx_0_80": primary_80.encode(),
            "mikuinv_BV1xx411c7xx_0_80_bak": bak_80.encode(),
            "mikuinv_BV1xx411c7xx_0_64": primary_64.encode(),
        }

        async def fake_redis_get(key):
            return redis_map.get(key)

        async def fake_redis_mget(keys):
            return [redis_map.get(k) for k in keys]

        tried_urls = []
        created_conns = []
        all_redirect = False

        def on_redirect_init(conn):
            tried_urls.append(conn.url)
            created_conns.append(conn)

        def redirect_headers(conn):
            if not all_redirect and conn.url == good_mirror_80:
                return make_cdn_response(
                    206,
                    {
                        "content-type": "video/mp4",
                        "content-length": "4",
                        "content-range": "bytes 0-3/100",
                    },
                )
            return make_cdn_response(302, {"location": "https://third-party.example.com/file.mp4"})

        redirecting_vod_cls = FakeCdnConnection.factory(
            chunks=[b"PART"],
            on_init=on_redirect_init,
            on_read_response_headers=redirect_headers,
        )

        # Case 1: Primary 302 -> backup 302 -> first mirror 302 -> second mirror 206 succeeds without ticket refresh
        primary_conn = redirecting_vod_cls(primary_80)
        tried_urls.clear()
        created_conns.clear()
        rh_302 = make_cdn_response(302, {"location": "https://third-party.example.com/primary.mp4"})

        get_ticket = AsyncMock(return_value="tkt")
        with (
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "delete", AsyncMock(return_value=1)),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", get_ticket),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_conn, rh_302))),
            patch.object(proxy, "CdnConnection", redirecting_vod_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.1.1.4", "Range": "bytes=0-3"},
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])

        self.assertEqual(resp.status_code, 206)
        self.assertEqual(data, b"PART")
        await asyncio.sleep(0)
        self.assertTrue(primary_conn.closed)
        get_ticket.assert_awaited_once_with()
        self.assertEqual(tried_urls, [bak_80, redir_mirror_80, good_mirror_80])
        self.assertNotIn(primary_64, tried_urls)
        self.assertTrue(created_conns[0].closed)
        self.assertTrue(created_conns[1].closed)

        # Case 2: Primary connect fail -> _try_backup_url skips 302 backup and 302 mirror -> 206 mirror succeeds
        await proxy.progressive_keepalive_pool.close_all()
        proxy._proxy_host_health.clear()
        tried_urls.clear()
        created_conns.clear()

        async def establish_primary_none_bak_302(url, headers, proxy_url):
            tried_urls.append(url)
            if url == primary_80:
                return None, None
            c = redirecting_vod_cls(url, headers=headers)
            tried_urls.pop()
            return c, rh_302

        with (
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", side_effect=establish_primary_none_bak_302),
            patch.object(proxy, "CdnConnection", redirecting_vod_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.1.1.4", "Range": "bytes=0-3"},
            ):
                resp2 = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp2.response as body2:
                    data2 = b"".join([c async for c in aiter(body2)])

        self.assertEqual(resp2.status_code, 206)
        self.assertEqual(data2, b"PART")
        self.assertEqual(tried_urls, [primary_80, bak_80, redir_mirror_80, good_mirror_80])

        # Case 3: All candidates return 302 -> 502 Bad Gateway
        await proxy.progressive_keepalive_pool.close_all()
        all_redirect = True
        tried_urls.clear()
        created_conns.clear()
        primary_conn3 = redirecting_vod_cls(primary_80)
        tried_urls.clear()
        created_conns.clear()
        with (
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "mget", side_effect=fake_redis_mget) as mock_fq_mget,
            patch.object(proxy.appredis, "delete", AsyncMock(return_value=1)),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_conn3, rh_302))),
            patch.object(proxy, "CdnConnection", redirecting_vod_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": "10.1.1.4"}
            ):
                resp3 = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")

        self.assertEqual(resp3.status_code, 502)
        self.assertEqual(mock_fq_mget.call_count, 1)
        await asyncio.sleep(0)
        self.assertTrue(primary_conn3.closed)
        self.assertIn(bak_80, tried_urls)
        self.assertIn(primary_64, tried_urls)
        self.assertTrue(all(c.closed for c in created_conns))

    async def test_progressive_vod_conditional_304_allowed_and_unconditional_304_rejected_on_failover(self):
        import miku.media.proxy as proxy
        from miku.app import app

        primary_80 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        bak_80 = "https://upos-sz-mirrorbos.bilivideo.com/upgcxcode/80.mp4?e=1"
        good_mirror_80 = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/80.mp4?e=1"

        redis_map = {
            "mikuinv_BV1xx411c7xx_0_80": primary_80.encode(),
            "mikuinv_BV1xx411c7xx_0_80_bak": bak_80.encode(),
        }

        async def fake_redis_get(key):
            return redis_map.get(key)

        tried_urls = []

        def conditional_headers(conn):
            if conn.url == bak_80:
                return make_cdn_response(304, {"etag": '"v1"'})
            if conn.url == good_mirror_80:
                return make_cdn_response(200, {"content-type": "video/mp4", "content-length": "2"})
            return make_cdn_response(302)

        async def conditional_chunks(conn):
            if conn.url == good_mirror_80:
                yield b"OK"

        conditional_cls = FakeCdnConnection.factory(
            on_init=lambda conn: tried_urls.append(conn.url),
            on_read_response_headers=conditional_headers,
            on_iter_chunks=conditional_chunks,
        )

        rh_302 = make_cdn_response(302, {"location": "https://third-party.example.com/primary.mp4"})

        # Client If-None-Match is stripped before upstream forwarding, so unexpected 304
        # from backup is rejected on failover and playback continues to the 200 mirror.
        primary_conn = conditional_cls(primary_80)
        tried_urls.clear()
        with (
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "delete", AsyncMock(return_value=1)),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_conn, rh_302))),
            patch.object(proxy, "CdnConnection", conditional_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.1.1.5", "If-None-Match": '"v1"'},
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data, b"OK")
        self.assertNotIn("ETag", resp.headers)
        self.assertNotIn("Last-Modified", resp.headers)
        self.assertEqual(tried_urls, [bak_80, good_mirror_80])

        # Unconditional request: failover rejects unexpected 304 from backup and continues to 200 mirror
        await proxy.progressive_keepalive_pool.close_all()
        proxy._proxy_host_health.clear()
        primary_conn2 = conditional_cls(primary_80)
        tried_urls.clear()
        with (
            patch.object(proxy.appredis, "get", side_effect=fake_redis_get),
            patch.object(proxy.appredis, "delete", AsyncMock(return_value=1)),
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(primary_conn2, rh_302))),
            patch.object(proxy, "CdnConnection", conditional_cls),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4",
                headers={"X-Real-IP": "10.1.1.5"},
            ):
                resp2 = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp2.response as body2:
                    data2 = b"".join([c async for c in aiter(body2)])

        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(data2, b"OK")
        self.assertEqual(tried_urls, [bak_80, good_mirror_80])

    async def test_backup_url_helpers_fall_back_to_synthesized_mirrors_on_redis_error(self):
        import miku.media.proxy as proxy
        import redis.exceptions
        from miku.media.stream import CdnResponse

        primary_vod = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/1/video.mp4?e=1"
        tried_mirrors = []

        async def fake_handshake(
            target_url, headers, proxy_url, label="", *, pool=None, accept_status=None, use_pool=True, establish=False
        ):
            tried_mirrors.append(target_url)
            rh = CdnResponse()
            rh.status_code = 200
            rh.headers = {"content-type": "video/mp4"}
            return FakeCdnConnection(chunks=[b"OK"]), rh

        with (
            patch.object(proxy.appredis, "get", AsyncMock(side_effect=redis.exceptions.ConnectionError("redis down"))),
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, "host", ["93.184.216.34"]))),
            patch.object(proxy, "_pooled_cdn_handshake", side_effect=fake_handshake),
        ):
            conn, rh, used_url = await proxy._try_backup_url("BV1xx411c7mD", 0, 80, {}, None, primary_url=primary_vod)

        self.assertIsNotNone(conn)
        self.assertEqual(rh.status_code, 200)
        self.assertEqual(len(tried_mirrors), 1)
        self.assertEqual(used_url, tried_mirrors[0])
        self.assertNotEqual(used_url, primary_vod)

        primary_live = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/100/index.m3u8?t=1"
        with patch.object(proxy.appredis, "get", AsyncMock(side_effect=redis.exceptions.ConnectionError("redis down"))):
            candidates = await proxy._load_live_backup_urls("miku_live_hls_100_10000_bak", primary_live)

        self.assertTrue(candidates)
        self.assertNotIn(primary_live, candidates)

    async def test_live_flv_proxy_subscribes_without_session_cookies(self):
        import miku.media.proxy as proxy
        import miku.state as shared
        from miku.api.credential import Credential
        from miku.app import app

        flv_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/live_123.flv?t=1"
        cred = Credential(
            sessdata="secret_sess",
            bili_jct="secret_jct",
            buvid3="b3_live",
            buvid4="b4_live",
            dedeuserid="99999",
        )
        fake_q = asyncio.Queue()
        fake_q.put_nowait(None)
        fake_stream = SimpleNamespace(
            status_code=200,
            header_ready=asyncio.Event(),
            remove_client=MagicMock(),
        )
        subscribe_mock = AsyncMock(return_value=(fake_stream, fake_q))

        redis_map = {"miku_live_flv_525756_10000": flv_url.encode()}

        async def fake_redis_mget(keys):
            return [redis_map.get(cache_key) for cache_key in keys]

        with (
            patch.object(shared, "appcred", cred),
            patch.dict(shared.appconf["credential"], {"use_cred": True}, clear=False),
            patch.object(proxy.appredis, "mget", side_effect=fake_redis_mget),
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, "host", ["93.184.216.34"]))),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt_live")),
            patch.object(proxy.live_manager, "subscribe", subscribe_mock),
        ):
            async with app.test_request_context(
                "/proxy/live/525756_10000?format=flv",
                headers={"X-Real-IP": "10.1.1.9", "Cookie": "SESSDATA=client_leak"},
            ):
                resp = await proxy.proxy_main("live/525756_10000")
                self.assertEqual(resp.status_code, 200)
                async with resp.response as body:
                    _ = [c async for c in aiter(body)]

        subscribe_mock.assert_awaited_once()
        sub_url, sub_headers, sub_cookies, _client_id = subscribe_mock.await_args.args
        self.assertEqual(sub_url, flv_url)
        self.assertEqual(sub_cookies, {})
        self.assertNotIn("Cookie", sub_headers)
        self.assertNotIn("cookie", sub_headers)
        self.assertEqual(sub_headers.get("x-bili-ticket"), "tkt_live")
        self.assertEqual(sub_headers.get("buvid"), "b3_live")
        self.assertEqual(sub_headers.get("buvid4"), "b4_live")

    async def test_live_stream_failover_and_redirect_use_dns_cache(self):
        import miku.media.proxy as proxy
        from miku.media.live_manager import LiveStream

        primary_url = "https://d1--cn-gotcha01.bilivideo.com/live-bvc/primary.flv"
        backup_url = "https://d1--ov-gotcha01.bilivideo.com/live-bvc/backup.flv"
        redirect_url = "https://d1--ov-gotcha02.bilivideo.com/live-bvc/redirected.flv"
        resolve_calls: list[tuple[str, dict]] = []

        async def fake_resolve(url, **kwargs):
            resolve_calls.append((url, dict(kwargs)))
            return True, "host", ("93.184.216.34",)

        def _handle_stream(method, url, **kwargs):
            if url == primary_url:
                return FakeStreamResponse(502)
            if url == backup_url:
                return FakeStreamResponse(302, headers={"location": redirect_url})
            if url == redirect_url:
                return FakeStreamResponse(200, chunks=[b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"])
            raise AssertionError(f"Unexpected stream URL: {url}")

        stream = LiveStream(primary_url, {}, {}, backup_urls=[backup_url])
        stream.add_client("cid-dns-1")
        stream.is_running = True
        with (
            patch.object(proxy, "_resolve_safe_proxy_ips", side_effect=fake_resolve),
            patch(
                "miku.media.live_manager.Network.get_media_async_client",
                AsyncMock(return_value=FakeStreamClient(_handle_stream)),
            ),
        ):
            await stream._stream_loop()

        self.assertEqual(
            resolve_calls,
            [
                (backup_url, {"use_dns_cache": True}),
                (redirect_url, {"use_dns_cache": True}),
            ],
        )

    async def test_live_manager_local_client_index_disconnect_and_cleanup(self):
        from miku.media.live_manager import LiveStream, LiveStreamManager

        mgr = LiveStreamManager()
        s1 = LiveStream(
            "https://live.example/1.flv",
            {},
            {},
            on_client_added=mgr._register_client,
            on_client_removed=mgr._unregister_client,
        )
        s2 = LiveStream(
            "https://live.example/2.flv",
            {},
            {},
            on_client_added=mgr._register_client,
            on_client_removed=mgr._unregister_client,
        )
        mgr.streams[s1.url] = s1
        mgr.streams[s2.url] = s2

        q1 = s1.add_client("cid-a")
        self.assertIs(mgr._client_streams.get("cid-a"), s1)

        # Re-registering same cid on s2, then removing from s1 must not delete s2's index entry
        s2.add_client("cid-a")
        self.assertIs(mgr._client_streams.get("cid-a"), s2)
        s1.remove_client("cid-a", reason="old")
        self.assertIs(mgr._client_streams.get("cid-a"), s2)
        self.assertIsNone(q1.get_nowait())

        # O(1) disconnect_client removes from s2 and clears index
        self.assertTrue(mgr.disconnect_client("cid-a", reason="Client Ping"))
        self.assertNotIn("cid-a", s2.clients)
        self.assertNotIn("cid-a", mgr._client_streams)
        self.assertFalse(mgr.disconnect_client("cid-a", reason="Client Ping"))

        # Fallback scan works if a stream was registered without callbacks
        s3 = LiveStream("https://live.example/3.flv", {}, {})
        mgr.streams[s3.url] = s3
        s3.add_client("cid-unindexed")
        self.assertNotIn("cid-unindexed", mgr._client_streams)
        self.assertTrue(mgr.disconnect_client("cid-unindexed", reason="Client Ping"))
        self.assertNotIn("cid-unindexed", s3.clients)

    async def test_duplicate_cid_supersedes_old_queue_and_respects_expected_queue(self):
        from miku.media.live_manager import LiveStream, LiveStreamManager

        mgr = LiveStreamManager()
        s1 = LiveStream(
            "https://live.example/dup1.flv",
            {},
            {},
            on_client_added=mgr._register_client,
            on_client_removed=mgr._unregister_client,
        )
        s1.is_running = True
        s1.header_ready.set()
        mgr.streams[s1.url] = s1

        q1 = s1.add_client("cid-dup")
        q2 = s1.add_client("cid-dup")
        self.assertEqual(len(s1.clients), 1)
        self.assertIs(s1.clients["cid-dup"], q2)
        self.assertIsNone(q1.get_nowait())

        # Stale removal of q1 must not disturb q2
        s1.remove_client("cid-dup", reason="stale", expected_queue=q1)
        self.assertIs(s1.clients.get("cid-dup"), q2)
        self.assertTrue(q2.empty())

        # Cross-stream subscribe with same cid detaches from s1 before adding to s2
        s2_url = "https://live.example/dup2.flv"
        s2 = LiveStream(
            s2_url,
            {},
            {},
            on_client_added=mgr._register_client,
            on_client_removed=mgr._unregister_client,
        )
        s2.is_running = True
        s2.header_ready.set()
        mgr.streams[s2_url] = s2

        stream2, q3 = await mgr.subscribe(s2_url, {}, {}, "cid-dup")
        self.assertIs(stream2, s2)
        self.assertIs(s2.clients.get("cid-dup"), q3)
        self.assertNotIn("cid-dup", s1.clients)
        self.assertIsNone(q2.get_nowait())
        self.assertIs(mgr._client_streams.get("cid-dup"), s2)

        # Disconnect beacon still terminates current subscriber
        self.assertTrue(mgr.disconnect_client("cid-dup", reason="Client Ping"))
        self.assertIsNone(q3.get_nowait())
        self.assertNotIn("cid-dup", s2.clients)

    async def test_live_manager_subscribe_holds_lock_across_add_client_and_does_not_block_other_urls(self):
        import contextlib

        from miku.media.live_manager import LiveStream, LiveStreamManager

        mgr = LiveStreamManager()
        url_a = "https://live.example/race_a.flv"
        url_b = "https://live.example/race_b.flv"

        original_add_client = LiveStream.add_client
        lock_held_during_add = []

        def tracked_add_client(self_stream, client_id):
            lock_held_during_add.append(mgr.lock.locked())
            return original_add_client(self_stream, client_id)

        async def fake_start(self_stream):
            self_stream.is_running = True

        with (
            patch.object(LiveStream, "start", fake_start),
            patch.object(LiveStream, "add_client", tracked_add_client),
        ):
            sub_a = asyncio.create_task(mgr.subscribe(url_a, {}, {}, "client-a"))
            await asyncio.sleep(0)
            self.assertIn(url_a, mgr.streams)
            self.assertIn("client-a", mgr.streams[url_a].clients)
            self.assertEqual(lock_held_during_add, [True])

            sub_b = asyncio.create_task(mgr.subscribe(url_b, {}, {}, "client-b"))
            await asyncio.sleep(0)
            self.assertIn(url_b, mgr.streams)
            self.assertIn("client-b", mgr.streams[url_b].clients)
            self.assertEqual(lock_held_during_add, [True, True])

            mgr.streams[url_a].header_ready.set()
            mgr.streams[url_b].header_ready.set()
            stream_a, q_a = await asyncio.wait_for(sub_a, timeout=1.0)
            stream_b, q_b = await asyncio.wait_for(sub_b, timeout=1.0)

        self.assertIsNotNone(q_a)
        self.assertIsNotNone(q_b)
        self.assertIs(stream_a, mgr.streams[url_a])
        self.assertIs(stream_b, mgr.streams[url_b])
        if mgr._cleanup_task is not None:
            mgr._cleanup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await mgr._cleanup_task

    async def test_establish_cdn_connection_omits_trailing_sleep_and_try_backup_uses_single_attempt(self):
        import miku.media.proxy as proxy

        sleep_calls: list[float] = []

        async def fake_sleep(delay):
            sleep_calls.append(delay)

        with (
            patch.object(proxy, "_cdn_handshake", AsyncMock(return_value=(None, None))) as hs_mock,
            patch.object(proxy.asyncio, "sleep", side_effect=fake_sleep),
        ):
            conn, rh = await proxy._establish_cdn_connection("https://upos-sz-mirrorcos.bilivideo.com/v.mp4", {}, None)

        self.assertIsNone(conn)
        self.assertIsNone(rh)
        self.assertEqual(hs_mock.await_count, 3)
        # Only 2 sleeps between 3 attempts (no trailing sleep after final failure)
        self.assertEqual(sleep_calls, [0.5, 1.0])

        # _try_backup_url uses establish=False (single handshake per candidate, never calls _establish_cdn_connection)
        bak_url = "https://upos-sz-mirrorbos.bilivideo.com/upgcxcode/80.mp4?e=1"
        ok_conn = FakeCdnConnection(url=bak_url, connected=True, chunks=[b"OK"])
        ok_rh = make_cdn_response(200, {})
        with (
            patch.object(proxy, "_safe_redis_get", AsyncMock(return_value=bak_url.encode())),
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, "host", ["93.184.216.34"]))),
            patch.object(
                proxy,
                "_establish_cdn_connection",
                AsyncMock(side_effect=AssertionError("_try_backup_url must not use establish=True")),
            ),
            patch.object(proxy, "_cdn_handshake", AsyncMock(return_value=(ok_conn, ok_rh))) as single_hs,
        ):
            conn, rh, used = await proxy._try_backup_url("BV1xx411c7mD", 0, 80, {}, None)

        self.assertIs(conn, ok_conn)
        self.assertEqual(used, bak_url)
        single_hs.assert_awaited_once()

    async def test_failover_budget_caps_attempts_and_debug_body_read(self):
        import miku.media.proxy as proxy

        # Total wall-clock budget stops _connect_hls_with_failover after budget expires
        primary = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/index.m3u8"
        backups = [
            "https://d1--ov-gotcha207b.bilivideo.com/live-bvc/1/index.m3u8",
            "https://d1--cn-gotcha207.bilivideo.com/live-bvc/1/index.m3u8",
            "https://d1--cn-gotcha207b.bilivideo.com/live-bvc/1/index.m3u8",
        ]
        attempted: list[str] = []

        async def slow_handshake(url, headers, proxy_url, label):
            attempted.append(url)
            await asyncio.sleep(0.06)
            return None, None

        with (
            patch.object(proxy, "_FAILOVER_HANDSHAKE_TIMEOUT", 0.03),
            patch.object(proxy, "_FAILOVER_TOTAL_BUDGET_SEC", 0.05),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(None, None))),
            patch.object(proxy, "_cdn_handshake", side_effect=slow_handshake),
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, "host", ["93.184.216.34"]))),
        ):
            conn, rh, _url, err = await proxy._connect_hls_with_failover(primary, backups, {}, None, use_pool=False)

        self.assertIsNone(conn)
        self.assertIsNotNone(err)
        self.assertEqual(err.status_code, 502)
        self.assertLess(len(attempted), len(backups))

        # Slow read_debug_body on 403 is capped by _DEBUG_BODY_READ_TIMEOUT
        from miku.app import app

        primary_vod = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/80.mp4?e=1"
        good_conn = FakeCdnConnection(url=primary_vod, connected=True, chunks=[b"OK"])

        async def hang_debug_body(*_args, **_kwargs):
            await asyncio.sleep(5.0)
            return b"never"

        slow_403_conn = FakeCdnConnection(url=primary_vod, connected=True)
        slow_403_conn.read_debug_body = hang_debug_body
        rh_403 = make_cdn_response(403, {})
        rh_200 = make_cdn_response(200, {"content-length": "2"})

        t0 = asyncio.get_running_loop().time()
        with (
            patch.object(proxy, "_DEBUG_BODY_READ_TIMEOUT", 0.02),
            patch.object(proxy.appredis, "get", AsyncMock(return_value=primary_vod.encode())),
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, "host", ["93.184.216.34"]))),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(slow_403_conn, rh_403))),
            patch.object(proxy, "_cdn_handshake", AsyncMock(return_value=(good_conn, rh_200))),
        ):
            async with app.test_request_context(
                "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": "10.1.1.9"}
            ):
                resp = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                async with resp.response as body:
                    data = b"".join([c async for c in aiter(body)])
        elapsed = asyncio.get_running_loop().time() - t0
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data, b"OK")
        self.assertLess(elapsed, 0.5)

    async def test_shared_proxy_host_health_cooldown_orders_healthy_first_clears_and_expires(self):
        import miku.media.proxy as proxy

        bad_url = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/80.mp4?e=1"
        good_url = "https://cn-hk-eq-01-05.bilivideo.com/upgcxcode/80.mp4?e=1"
        bad_host = "cn-hk-eq-01-03.bilivideo.com"

        proxy._note_proxy_host_bad(bad_host, cooldown=30.0)
        self.assertTrue(proxy._is_proxy_host_cooled_down(bad_host))
        # Healthy host is ordered ahead of cooled-down host, but cooled-down host remains as fallback
        self.assertEqual(proxy._order_proxy_candidates_by_health([bad_url, good_url]), [good_url, bad_url])

        # Success clears cooldown
        proxy._note_proxy_host_ok(bad_host)
        self.assertFalse(proxy._is_proxy_host_cooled_down(bad_host))
        self.assertEqual(proxy._order_proxy_candidates_by_health([bad_url, good_url]), [bad_url, good_url])

        # Expiry removes host from cooldown table
        now_t = 1000.0
        with patch("miku.media.proxy.time.monotonic", side_effect=lambda: now_t):
            proxy._note_proxy_host_bad(bad_host, cooldown=10.0)
            self.assertTrue(proxy._is_proxy_host_cooled_down(bad_host))
            now_t = 1011.0
            self.assertFalse(proxy._is_proxy_host_cooled_down(bad_host))

        # Stale keep-alive reuse failure does NOT penalize host health
        stale = FakeCdnConnection(url=bad_url, connected=True, next_response=ConnectionResetError("eof"))
        fresh = FakeCdnConnection(url=bad_url, connected=True, chunks=[b"OK"])
        fresh_rh = make_cdn_response(200, {})
        await proxy.progressive_keepalive_pool.give(bad_url, None, stale)
        with patch.object(proxy, "_cdn_handshake", AsyncMock(return_value=(fresh, fresh_rh))):
            conn, rh = await proxy._pooled_cdn_handshake(
                bad_url,
                {},
                None,
                "reuse-test",
                pool=proxy.progressive_keepalive_pool,
                accept_status=lambda code: code == 200,
                use_pool=True,
                establish=False,
            )
        self.assertIs(conn, fresh)
        self.assertEqual(rh.status_code, 200)
        self.assertFalse(proxy._is_proxy_host_cooled_down(bad_host))

    async def test_pooled_cdn_handshake_enforces_single_shared_deadline(self):
        import miku.media.proxy as proxy

        url = "https://cn-hk-eq-01-09.bilivideo.com/upgcxcode/80.mp4?e=1"
        fresh_called = False

        async def slow_next_request(*_args, **_kwargs):
            await asyncio.sleep(0.5)
            return make_cdn_response(200, {})

        async def slow_fresh_handshake(*_args, **_kwargs):
            nonlocal fresh_called
            fresh_called = True
            await asyncio.sleep(0.5)
            return FakeCdnConnection(url=url, connected=True), make_cdn_response(200, {})

        stalled_pooled = FakeCdnConnection(url=url, connected=True)
        stalled_pooled.next_request = slow_next_request
        await proxy.progressive_keepalive_pool.give(url, None, stalled_pooled)

        t0 = asyncio.get_running_loop().time()
        with patch.object(proxy, "_cdn_handshake", side_effect=slow_fresh_handshake):
            conn, rh = await proxy._pooled_cdn_handshake(
                url,
                {},
                None,
                "shared-deadline-test",
                pool=proxy.progressive_keepalive_pool,
                accept_status=lambda code: code == 200,
                use_pool=True,
                establish=False,
                timeout=0.1,
            )
        elapsed = asyncio.get_running_loop().time() - t0
        await asyncio.sleep(0)
        self.assertIsNone(conn)
        self.assertIsNone(rh)
        self.assertFalse(fresh_called)
        self.assertTrue(stalled_pooled.closed)
        self.assertLess(elapsed, 0.25)

        # Fast pooled error leaves only the remaining budget for fresh fallback
        async def fail_after_delay(*_args, **_kwargs):
            await asyncio.sleep(0.06)
            raise ConnectionResetError("eof")

        failing_pooled = FakeCdnConnection(url=url, connected=True)
        failing_pooled.next_request = fail_after_delay
        await proxy.progressive_keepalive_pool.give(url, None, failing_pooled)

        t1 = asyncio.get_running_loop().time()
        with patch.object(proxy, "_cdn_handshake", side_effect=slow_fresh_handshake):
            conn2, rh2 = await proxy._pooled_cdn_handshake(
                url,
                {},
                None,
                "shared-deadline-remaining",
                pool=proxy.progressive_keepalive_pool,
                accept_status=lambda code: code == 200,
                use_pool=True,
                establish=False,
                timeout=0.12,
            )
        elapsed2 = asyncio.get_running_loop().time() - t1
        self.assertIsNone(conn2)
        self.assertIsNone(rh2)
        self.assertTrue(fresh_called)
        self.assertLess(elapsed2, 0.22)


def _make_flv_tag(tag_type: int, payload: bytes, timestamp: int = 0) -> bytes:
    ts_lo = timestamp & 0xFFFFFF
    ts_hi = (timestamp >> 24) & 0xFF
    header = (
        bytes([tag_type])
        + len(payload).to_bytes(3, "big")
        + ts_lo.to_bytes(3, "big")
        + bytes([ts_hi])
        + b"\x00\x00\x00"
    )
    return header + payload + (11 + len(payload)).to_bytes(4, "big")


def _parse_and_validate_flv(raw: bytes) -> list[tuple[int, int, bytes]]:
    if len(raw) < 13 or raw[:3] != b"FLV":
        raise AssertionError(f"Invalid FLV header: {raw[:13]!r}")
    data_offset = int.from_bytes(raw[5:9], "big")
    pos = data_offset + 4
    tags: list[tuple[int, int, bytes]] = []
    while pos < len(raw):
        if pos + 11 > len(raw):
            raise AssertionError(f"Truncated FLV tag header at offset {pos}")
        tag_type = raw[pos]
        if tag_type not in (0x08, 0x09, 0x12):
            raise AssertionError(f"Corrupt FLV tag_type=0x{tag_type:02x} at offset {pos}")
        data_size = int.from_bytes(raw[pos + 1 : pos + 4], "big")
        ts = int.from_bytes(raw[pos + 4 : pos + 7], "big") | (raw[pos + 7] << 24)
        end = pos + 11 + data_size + 4
        if end > len(raw):
            raise AssertionError(f"Truncated FLV tag payload at offset {pos} (size={data_size})")
        prev_size = int.from_bytes(raw[pos + 11 + data_size : end], "big")
        if prev_size != 11 + data_size:
            raise AssertionError(f"PreviousTagSize mismatch at offset {pos}: got {prev_size}, want {11 + data_size}")
        tags.append((tag_type, ts, raw[pos + 11 : pos + 11 + data_size]))
        pos = end
    return tags


class TestLiveFlvFraming(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _build_synthetic_flv(gop_count: int = 3, inter_per_gop: int = 4) -> bytes:
        flv_hdr = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"
        meta = _make_flv_tag(0x12, b"\x02\x00\x0aonMetaData\x08\x00\x00\x00\x00\x00\x00\x09", 0)
        vseq = _make_flv_tag(0x09, b"\x17\x00\x00\x00\x00\x01\x42\x00\x1e", 0)
        aseq = _make_flv_tag(0x08, b"\xaf\x00\x12\x10", 0)
        parts = [flv_hdr, meta, vseq, aseq]
        ts = 0
        for gop in range(gop_count):
            parts.append(_make_flv_tag(0x09, b"\x17\x01\x00\x00\x00" + bytes([gop]) * 40, ts))
            ts += 33
            for idx in range(inter_per_gop):
                parts.append(_make_flv_tag(0x09, b"\x27\x01\x00\x00\x00" + bytes([idx]) * 30, ts))
                parts.append(_make_flv_tag(0x08, b"\xaf\x01" + bytes([idx]) * 20, ts))
                ts += 33
        return b"".join(parts)

    async def test_arbitrary_73_byte_chunks_valid_for_initial_and_late_joiners(self):
        from miku.media.live_manager import LiveStream

        raw = self._build_synthetic_flv(gop_count=4, inter_per_gop=5)
        slices = [raw[i : i + 73] for i in range(0, len(raw), 73)]

        stream = LiveStream("https://d1--ov-gotcha207.bilivideo.com/live/framing.flv", {}, {})
        q_initial = stream.add_client("initial")
        q_early_late = None
        q_post_rollover = None

        for idx, sl in enumerate(slices):
            units = stream._ingest_upstream_chunk(sl)
            for u in units:
                stream._broadcast_unit(u)
            if idx == len(slices) // 3 and q_early_late is None:
                q_early_late = stream.add_client("early-late")
            if idx == (2 * len(slices)) // 3 and q_post_rollover is None:
                q_post_rollover = stream.add_client("post-rollover")

        def _drain(q: asyncio.Queue) -> bytes:
            out = []
            while not q.empty():
                item = q.get_nowait()
                if item is not None:
                    out.append(item)
            return b"".join(out)

        for label, q in (("initial", q_initial), ("early_late", q_early_late), ("post_rollover", q_post_rollover)):
            with self.subTest(client=label):
                data = _drain(q)
                tags = _parse_and_validate_flv(data)
                self.assertEqual(data.count(b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"), 1)
                self.assertGreater(len(tags), 3)
                if label != "initial":
                    first_media_video = next(
                        (p for t, _ts, p in tags if t == 0x09 and not LiveStream._is_video_seq_header(p)),
                        None,
                    )
                    self.assertIsNotNone(first_media_video)
                    self.assertTrue(LiveStream._is_video_keyframe(first_media_video))

    async def test_slow_client_overflow_recovery_stays_tag_aligned(self):
        from miku.media.live_manager import LiveStream

        raw = self._build_synthetic_flv(gop_count=3, inter_per_gop=3)
        slices = [raw[i : i + 73] for i in range(0, len(raw), 73)]

        stream = LiveStream("https://d1--ov-gotcha207.bilivideo.com/live/overflow.flv", {}, {})
        q_slow: asyncio.Queue = asyncio.Queue(maxsize=12)
        stream.clients["slow"] = q_slow
        stream._client_prev_qsize["slow"] = 0

        received = bytearray()
        overflow_triggered = False
        for sl in slices:
            units = stream._ingest_upstream_chunk(sl)
            for u in units:
                if not received and q_slow.qsize() >= 1:
                    received.extend(q_slow.get_nowait())
                stream._broadcast_unit(u)
                if stream._client_overflows.get("slow", 0) > 0:
                    overflow_triggered = True
                    while not q_slow.empty():
                        item = q_slow.get_nowait()
                        if item is not None:
                            received.extend(item)

        while not q_slow.empty():
            item = q_slow.get_nowait()
            if item is not None:
                received.extend(item)

        self.assertTrue(overflow_triggered)
        self.assertEqual(bytes(received).count(b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"), 1)
        tags = _parse_and_validate_flv(bytes(received))
        self.assertGreater(len(tags), 3)

    async def test_keepalive_timeout_emits_aligned_script_tag_only_after_headers(self):
        from miku.app import app
        from miku.media import proxy as media_proxy
        from miku.media.live_manager import LiveStream

        primary = "https://d1--ov-gotcha207.bilivideo.com/live/ka.flv"
        raw = self._build_synthetic_flv(gop_count=1, inter_per_gop=2)
        stream = LiveStream(primary, {}, {})
        units = stream._ingest_upstream_chunk(raw)
        stream.header_ready.set()
        stream.status_code = 200

        q: asyncio.Queue = asyncio.Queue()
        for u in units:
            q.put_nowait(u)

        orig_get = q.get
        calls = 0

        async def _get_with_pause():
            nonlocal calls
            calls += 1
            if not q.empty():
                return await orig_get()
            if calls == len(units) + 1:
                raise TimeoutError
            return None

        q.get = _get_with_pause

        redis_map = {
            "miku_live_flv_100_10000": primary.encode(),
            "miku_live_flv_100_10000_bak": b"[]",
        }

        async def _fake_mget(keys):
            return [redis_map.get(k) for k in keys]

        with (
            patch.object(media_proxy.appredis, "mget", side_effect=_fake_mget),
            patch.object(media_proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
            patch.object(media_proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, None, None))),
            patch.object(media_proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(media_proxy.live_manager, "subscribe", AsyncMock(return_value=(stream, q))),
        ):
            async with app.test_request_context("/proxy/live/100_10000?format=flv", headers={"X-Real-IP": "10.1.1.2"}):
                resp = await media_proxy.proxy_main("live/100_10000")
            async with resp.response as body_stream:
                body = b"".join([c async for c in aiter(body_stream)])

        self.assertEqual(resp.status_code, 200)
        tags = _parse_and_validate_flv(body)
        self.assertEqual(tags[-1], (0x12, 0, b""))

    def test_malformed_oversized_flv_tag_does_not_grow_buffer_unboundedly(self):
        from miku.media.live_manager import LiveStream

        stream = LiveStream("https://d1--ov-gotcha207.bilivideo.com/live/bad.flv", {}, {})
        flv_hdr = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"
        oversized_tag_hdr = b"\x09" + (LiveStream.MAX_FLV_TAG_BYTES + 100).to_bytes(3, "big") + b"\x00" * 7
        units = stream._ingest_upstream_chunk(flv_hdr)
        self.assertEqual(units, [flv_hdr])
        payload = oversized_tag_hdr + b"\xaa" * 1024
        units2 = stream._ingest_upstream_chunk(payload)
        self.assertEqual(units2, [payload])
        self.assertEqual(stream._flv_mode, "passthrough")
        self.assertEqual(len(stream._flv_parse_buf), 0)
        follow_up = b"\xbb" * 128
        self.assertEqual(stream._ingest_upstream_chunk(follow_up), [follow_up])

    def test_chunk_buffer_keeps_keyframe_across_high_fps_two_second_gop(self):
        from miku.media.live_manager import LiveStream

        stream = LiveStream("https://d1--ov-gotcha207.bilivideo.com/live/highfps.flv", {}, {})
        flv_hdr = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"
        vseq = _make_flv_tag(0x09, b"\x17\x00\x00\x00\x00\x01\x42\x00\x1e", 0)
        keyframe = _make_flv_tag(0x09, b"\x17\x01\x00\x00\x00" + b"\x01" * 64, 0)
        parts = [flv_hdr, vseq, keyframe]
        for idx in range(1, 121):
            ts = idx * 16
            parts.append(_make_flv_tag(0x09, b"\x27\x01\x00\x00\x00" + b"\x02" * 32, ts))
            parts.append(_make_flv_tag(0x08, b"\xaf\x01" + b"\x03" * 24, ts))
        stream._ingest_upstream_chunk(b"".join(parts))
        self.assertEqual(stream.chunk_buffer[0], keyframe)


if __name__ == "__main__":
    unittest.main()
