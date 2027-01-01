# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import json
import struct
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import brotli
from fake_cdn import FakeCdnConnection
from fake_http import FakeStreamClient, FakeStreamResponse
from miku.api.live import LiveDanmaku


class TestLive(unittest.TestCase):
    def setUp(self):
        self.ld = LiveDanmaku(123456)

    def test_unpack_heartbeat_response(self):
        # Header: len=20, hlen=16, protover=1, type=3, seq=1; view=12345
        header = struct.pack(">IHHII", 20, 16, 1, 3, 1)
        body = struct.pack(">I", 12345)
        raw = header + body

        unpacked = self.ld._unpack(raw)
        self.assertEqual(len(unpacked), 1)
        self.assertEqual(unpacked[0]["protocol_version"], 1)
        self.assertEqual(unpacked[0]["datapack_type"], 3)
        self.assertEqual(unpacked[0]["data"], {"view": 12345})

    def test_unpack_verify_success_response(self):
        payload = json.dumps({"code": 0, "msg": "ok"}).encode("utf-8")
        packet = struct.pack(">IHHII", 16 + len(payload), 16, 0, 8, 1) + payload

        unpacked = self.ld._unpack(packet)
        self.assertEqual(len(unpacked), 1)
        self.assertEqual(unpacked[0]["protocol_version"], 0)
        self.assertEqual(unpacked[0]["datapack_type"], 8)
        self.assertEqual(unpacked[0]["data"], {"code": 0, "msg": "ok"})

    def test_unpack_brotli_notice_packets(self):
        notice1 = json.dumps({"cmd": "DANMU_MSG", "info": ["hello"]}).encode("utf-8")
        pkt1 = struct.pack(">IHHII", 16 + len(notice1), 16, 0, 5, 1) + notice1
        notice2 = json.dumps({"cmd": "DANMU_MSG", "info": ["world"]}).encode("utf-8")
        pkt2 = struct.pack(">IHHII", 16 + len(notice2), 16, 0, 5, 1) + notice2

        compressed = brotli.compress(pkt1 + pkt2)
        outer = struct.pack(">IHHII", 16 + len(compressed), 16, 3, 5, 1) + compressed

        unpacked = self.ld._unpack(outer)
        self.assertEqual(len(unpacked), 2)
        self.assertEqual(unpacked[0]["data"]["cmd"], "DANMU_MSG")
        self.assertEqual(unpacked[0]["data"]["info"], ["hello"])
        self.assertEqual(unpacked[1]["data"]["cmd"], "DANMU_MSG")
        self.assertEqual(unpacked[1]["data"]["info"], ["world"])

    def test_unpack_truncated_or_corrupt(self):
        # Too short (< 16 bytes)
        self.assertEqual(self.ld._unpack(b"short"), [])
        # Corrupt brotli data
        bad_brotli = struct.pack(">IHHII", 30, 16, 3, 5, 1) + b"not_brotli_data!"
        # Should not raise exception
        res = self.ld._unpack(bad_brotli)
        self.assertIsInstance(res, list)

    def test_transform_live_room_upgrades_http_urls_without_double_colon(self):
        from miku.media.transformers import transform_live_room

        nested = transform_live_room(
            {
                "room_info": {
                    "room_id": 123,
                    "title": "Test Room",
                    "cover": "http://i0.hdslb.com/bfs/live/cover.jpg",
                },
                "anchor_info": {
                    "base_info": {
                        "uname": "Host",
                        "face": "http://i1.hdslb.com/bfs/face/avatar.jpg",
                    }
                },
            }
        )
        self.assertEqual(nested["pic"], "https://i0.hdslb.com/bfs/live/cover.jpg")
        self.assertEqual(nested["face"], "https://i1.hdslb.com/bfs/face/avatar.jpg")

        flat = transform_live_room(
            {
                "room_id": 456,
                "title": "Flat Room",
                "cover": "http://i2.hdslb.com/bfs/live/flat.jpg",
                "face": "https://i2.hdslb.com/bfs/face/already.jpg",
            }
        )
        self.assertEqual(flat["pic"], "https://i2.hdslb.com/bfs/live/flat.jpg")
        self.assertEqual(flat["face"], "https://i2.hdslb.com/bfs/face/already.jpg")

        proto_rel = transform_live_room(
            {
                "room_info": {"room_id": 789, "cover": "//i0.hdslb.com/bfs/live/rel.jpg"},
                "anchor_info": {"base_info": {"face": ""}},
            }
        )
        self.assertEqual(proto_rel["pic"], "//i0.hdslb.com/bfs/live/rel.jpg")
        self.assertEqual(proto_rel["face"], "")

    def test_transform_live_room_guards_non_dict_nested_metadata(self):
        from miku.media.transformers import transform_live_room

        cases = [
            {"room_info": ["bad"], "anchor_info": "bad"},
            {"room_info": 123, "anchor_info": {"base_info": ["bad"]}},
            {"room_info": "bad", "room_id": 999, "title": "Flat Fallback"},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                out = transform_live_room(payload)
                self.assertIsInstance(out, dict)
                self.assertIn("room_id", out)
        flat_out = transform_live_room({"room_info": ["bad"], "room_id": 999, "title": "Flat Fallback"})
        self.assertEqual(flat_out["room_id"], 999)
        self.assertEqual(flat_out["title"], "Flat Fallback")

    def test_live_route_handles_malformed_nested_room_metadata(self):
        import miku.app as miku_app
        from miku.api import live as api_live
        from miku.views import live as views_live

        async def _run():
            with (
                patch.object(views_live, "cache_minutes", return_value=0),
                patch.object(
                    api_live.LiveRoom,
                    "get_room_info",
                    AsyncMock(return_value={"room_info": ["bad"], "anchor_info": "bad"}),
                ),
                patch.object(
                    api_live.LiveRoom,
                    "get_room_play_info_v2",
                    AsyncMock(return_value={"playurl_info": {"playurl": {"stream": []}}}),
                ),
                patch.object(
                    api_live.LiveRoom,
                    "get_room_play_url",
                    AsyncMock(return_value={"durl": []}),
                ),
            ):
                client = miku_app.app.test_client()
                resp = await client.get("/live/12345")
                self.assertEqual(resp.status_code, 200)

        asyncio.run(_run())


class TestLiveDanmakuPrefiltering(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _make_brotli_notice_frame(*payload_bytes: bytes) -> bytes:
        inner = b"".join(struct.pack(">IHHII", 16 + len(p), 16, 0, 5, 1) + p for p in payload_bytes)
        compressed = brotli.compress(inner)
        return struct.pack(">IHHII", 16 + len(compressed), 16, 3, 5, 1) + compressed

    async def test_handle_data_early_returns_when_no_handlers_registered(self):
        ld = LiveDanmaku(123456)
        frame = self._make_brotli_notice_frame(b'{"cmd":"DANMU_MSG","info":["hi"]}')
        with patch.object(ld, "_unpack", side_effect=AssertionError("should not unpack without handlers")):
            await ld._handle_data(frame)

    async def test_handle_data_skips_json_loads_for_unsubscribed_notices_and_normalizes_danmu_cmd(self):
        ld = LiveDanmaku(123456)
        received = []

        @ld.on("DANMU_MSG")
        async def _on_danmu(event):
            received.append(event)

        frame = self._make_brotli_notice_frame(
            b'{"cmd":"INTERACT_WORD","data":{"uname":"u1"}}',
            b'{"cmd":"WATCHED_CHANGE","data":{"num":999}}',
            b'{"cmd":"DANMU_MSG","info":["plain"]}',
            b'{"cmd":"DANMU_MSG:4:0:2:2:2:0","info":["suffixed"]}',
        )

        with patch("miku.api.live.json.loads", wraps=json.loads) as mock_loads:
            await ld._handle_data(frame)
        if ld._tasks:
            await asyncio.gather(*list(ld._tasks))

        # Only the two DANMU_MSG packets should have been parsed with json.loads
        self.assertEqual(mock_loads.call_count, 2)
        self.assertEqual(len(received), 2)
        self.assertEqual(received[0]["data"]["info"], ["plain"])
        self.assertEqual(received[1]["data"]["info"], ["suffixed"])

    async def test_handle_data_falls_back_on_escaped_or_missing_cmd_and_preserves_all_and_direct_unpack(self):
        ld = LiveDanmaku(123456)
        received = []

        @ld.on("DANMU_MSG")
        async def _on_danmu(event):
            received.append(event["data"]["info"])

        escaped_cmd = b'{"cmd":"\\u0044ANMU_MSG","info":["escaped"]}'
        missing_cmd = b'{"other":1}'
        frame = self._make_brotli_notice_frame(escaped_cmd, missing_cmd)
        await ld._handle_data(frame)
        if ld._tasks:
            await asyncio.gather(*list(ld._tasks))
        self.assertEqual(received, [["escaped"]])

        # Direct _unpack(data) without allowed_events still decodes all packets
        direct = ld._unpack(frame)
        self.assertEqual(len(direct), 2)
        self.assertEqual(direct[0]["data"]["cmd"], "DANMU_MSG")
        self.assertEqual(direct[1]["data"], {"other": 1})

        # ALL handler receives every notice including unsubscribed ones
        ld_all = LiveDanmaku(123456)
        all_events = []

        @ld_all.on("ALL")
        async def _on_all(event):
            all_events.append(event["data"]["cmd"])

        all_frame = self._make_brotli_notice_frame(
            b'{"cmd":"INTERACT_WORD","data":{}}',
            b'{"cmd":"DANMU_MSG","info":["ok"]}',
        )
        await ld_all._handle_data(all_frame)
        if ld_all._tasks:
            await asyncio.gather(*list(ld_all._tasks))
        self.assertEqual(all_events, ["INTERACT_WORD", "DANMU_MSG"])

    async def test_prefilter_anchors_top_level_cmd_and_falls_back_for_nested_cmd(self):
        ld = LiveDanmaku(123456)
        received = []

        @ld.on("DANMU_MSG")
        async def _on_danmu(event):
            received.append(event["data"]["info"])

        nested_before_danmu = b'{"info":[{"cmd":"IGNORED_NESTED"}],"cmd":"DANMU_MSG"}'
        quoted_cmd_in_content = b'{"info":["hello \\"cmd\\":\\"IGNORED\\""],"cmd":"DANMU_MSG"}'
        nested_danmu_in_unsubscribed = b'{"info":[{"cmd":"DANMU_MSG"}],"cmd":"INTERACT_WORD"}'
        leading_unsubscribed = b'{"cmd":"WATCHED_CHANGE","data":{"num":42}}'

        frame = self._make_brotli_notice_frame(
            nested_before_danmu,
            quoted_cmd_in_content,
            nested_danmu_in_unsubscribed,
            leading_unsubscribed,
        )

        with patch("miku.api.live.json.loads", wraps=json.loads) as mock_loads:
            await ld._handle_data(frame)
        if ld._tasks:
            await asyncio.gather(*list(ld._tasks))

        self.assertEqual(mock_loads.call_count, 3)
        self.assertEqual(
            received,
            [[{"cmd": "IGNORED_NESTED"}], ['hello "cmd":"IGNORED"']],
        )

        nested_only_frame = self._make_brotli_notice_frame(nested_before_danmu)
        filtered = ld._unpack(nested_only_frame, allowed_events=frozenset({"DANMU_MSG"}))
        unfiltered = ld._unpack(nested_only_frame)
        self.assertEqual(filtered, unfiltered)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["data"]["cmd"], "DANMU_MSG")


class TestLiveRoutes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from miku.app import app

        self.client = app.test_client()

    async def test_live_room_non_numeric_404(self):
        resp = await self.client.get("/live/.env")
        self.assertEqual(resp.status_code, 404)

    async def test_live_room_arbitrary_string_404(self):
        resp = await self.client.get("/live/config.php")
        self.assertEqual(resp.status_code, 404)

    async def test_live_room_negative_int_404(self):
        resp = await self.client.get("/live/-1")
        self.assertEqual(resp.status_code, 404)

    async def test_live_room_and_chat_zero_id_return_404_without_upstream_calls(self):
        import miku.views.live as views_live

        build_mock = AsyncMock(side_effect=AssertionError("_build_live_room_data must not be called for room 0"))
        sub_mock = AsyncMock(side_effect=AssertionError("live_chat_manager.subscribe must not be called for room 0"))
        with (
            patch.object(views_live, "_build_live_room_data", build_mock),
            patch.object(views_live.live_chat_manager, "subscribe", sub_mock),
        ):
            for path in ("/live/0", "/live/chat/0"):
                with self.subTest(path=path):
                    resp = await self.client.get(path)
                    self.assertEqual(resp.status_code, 404)
        build_mock.assert_not_awaited()
        sub_mock.assert_not_awaited()

    async def test_live_list_renders_dedicated_live_index_with_pagination(self):
        import miku.views.live as views_live

        payload = {
            "has_more": 1,
            "list": [
                {
                    "roomid": 3939,
                    "title": "Miku Concert Live",
                    "cover": "https://i0.hdslb.com/bfs/live/3939.jpg",
                    "uname": "Miku",
                    "uid": 39,
                    "online": 1234,
                }
            ],
        }
        with (
            patch.object(views_live, "cache_minutes", return_value=0),
            patch.object(views_live.live_area, "get_list_by_area", AsyncMock(return_value=payload)),
        ):
            resp = await self.client.get("/live?i=2", headers={"Cookie": "lang=en"})

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("<title>Live - MikuInvidious</title>", body)
        self.assertNotIn("Hey, this is MikuInvidious!", body)
        self.assertIn('href="/live?i=1"', body)
        self.assertIn('href="/live?i=3"', body)
        self.assertNotIn('href="/live"', body)

    async def test_live_list_respects_has_more_zero(self):
        import miku.views.live as views_live

        payload = {
            "has_more": 0,
            "list": [
                {
                    "roomid": 3939,
                    "title": "Last Page Room",
                    "cover": "https://i0.hdslb.com/bfs/live/3939.jpg",
                    "uname": "Miku",
                    "uid": 39,
                    "online": 100,
                }
            ],
        }
        with (
            patch.object(views_live, "cache_minutes", return_value=0),
            patch.object(views_live.live_area, "get_list_by_area", AsyncMock(return_value=payload)),
        ):
            resp = await self.client.get("/live?i=2")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn('href="/live?i=1"', body)
        self.assertNotIn('href="/live?i=3"', body)

    async def test_live_list_handles_null_and_non_list_payloads(self):
        import miku.views.live as views_live

        for payload in (
            {"list": None, "has_more": 0},
            {"list": "not-a-list", "has_more": 0},
            {"list": None},
            None,
        ):
            with self.subTest(payload=payload):
                with (
                    patch.object(views_live, "cache_minutes", return_value=0),
                    patch.object(views_live.live_area, "get_list_by_area", AsyncMock(return_value=payload)),
                ):
                    resp = await self.client.get("/live", headers={"Cookie": "lang=en"})
                self.assertEqual(resp.status_code, 200)
                body = await resp.get_data(as_text=True)
                main_html = body.split("<main", 1)[1]
                self.assertIn("No live streams right now", main_html)
                self.assertNotIn("Live list load failed", main_html)

    async def test_video_listen_invalid_idx_400(self):
        resp = await self.client.get("/video_listen/BV1xx411c7mD:notanumber")
        self.assertEqual(resp.status_code, 400)
        resp_neg = await self.client.get("/video_listen/BV1xx411c7mD:-1")
        self.assertEqual(resp_neg.status_code, 400)

    async def test_audio_invalid_id_400(self):
        resp_toolong = await self.client.get("/audio/au12345678901234567890123")
        self.assertEqual(resp_toolong.status_code, 400)
        resp_alpha = await self.client.get("/audio/invalid")
        self.assertEqual(resp_alpha.status_code, 400)
        resp_unicode = await self.client.get("/audio/²")
        self.assertEqual(resp_unicode.status_code, 400)
        resp_unicode_au = await self.client.get("/audio/au²")
        self.assertEqual(resp_unicode_au.status_code, 400)

    async def test_audio_list_invalid_id_400(self):
        resp_toolong = await self.client.get("/audio_list/am12345678901234567890123")
        self.assertEqual(resp_toolong.status_code, 400)
        resp_alpha = await self.client.get("/audio_list/invalid")
        self.assertEqual(resp_alpha.status_code, 400)
        resp_badidx = await self.client.get("/audio_list/am123:notanumber")
        self.assertEqual(resp_badidx.status_code, 400)
        resp_unicode = await self.client.get("/audio_list/²")
        self.assertEqual(resp_unicode.status_code, 400)
        resp_unicode_am = await self.client.get("/audio_list/am²")
        self.assertEqual(resp_unicode_am.status_code, 400)


class _FakeLiveDanmaku:
    instances = []

    def __init__(self, room_display_id, credential=None, real_room_id=None, **kwargs):
        self.room_display_id = room_display_id
        self.credential = credential
        self.real_room_id = real_room_id
        self._real_id = real_room_id
        self.handlers = {}
        self.connected = False
        self.disconnected = False
        self._stop = None
        _FakeLiveDanmaku.instances.append(self)

    def on(self, event_name: str):
        def decorator(func):
            self.handlers[event_name.upper()] = func
            return func

        return decorator

    async def connect(self):
        import asyncio

        self.connected = True
        self._stop = asyncio.Event()
        await self._stop.wait()

    async def disconnect(self):
        self.disconnected = True
        if self._stop is not None:
            self._stop.set()

    async def emit_danmu(self, user: str, text: str):
        import asyncio

        handler = self.handlers.get("DANMU_MSG")
        if handler:
            result = handler({"data": {"info": [[], text, [0, user]]}})
            if asyncio.iscoroutine(result):
                await result


class TestLiveChatMultiplexer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from unittest.mock import AsyncMock, patch

        import miku.views.live as views_live

        _FakeLiveDanmaku.instances.clear()
        views_live.live_chat_slots.reset()
        self._lookup_patch = patch("miku.views.live._lookup_real_room_id", new=AsyncMock(return_value=None))
        self._lookup_patch.start()

    async def asyncTearDown(self):
        import miku.views.live as views_live

        self._lookup_patch.stop()
        views_live.live_chat_slots.reset()

    async def test_probe_disconnect_before_handshake_does_not_connect_upstream(self):
        import asyncio
        from unittest.mock import patch

        import miku.views.live as views_live
        from miku.app import app

        with (
            patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku),
            patch.object(views_live, "LIVE_CHAT_HANDSHAKE_DELAY", 0.3),
        ):
            async with app.test_request_context("/live/chat/4366430"):
                resp = await views_live.live_chat_sse(4366430)
                async with resp.response as body:
                    it = aiter(body)
                    first_chunk = await anext(it)
                    if isinstance(first_chunk, bytes):
                        first_chunk = first_chunk.decode("utf-8")
                    self.assertIn("Chat connected", first_chunk)
                    # Advance generator past the greeting yield into the handshake sleep
                    next_task = asyncio.create_task(anext(it))
                    await asyncio.sleep(0.05)
                    next_task.cancel()
                    await asyncio.gather(next_task, return_exceptions=True)
                    # Exiting `async with` closes the SSE generator before the 0.3s handshake gate finishes
                await asyncio.sleep(0.05)

            self.assertEqual(len(_FakeLiveDanmaku.instances), 0)
            self.assertNotIn(4366430, views_live.live_chat_manager.rooms)

    async def test_sse_stream_delivers_messages_and_heartbeats_after_handshake(self):
        from unittest.mock import patch

        import miku.views.live as views_live
        from miku.app import app

        with (
            patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku),
            patch.object(views_live, "LIVE_CHAT_HANDSHAKE_DELAY", 0.02),
            patch.object(views_live, "LIVE_CHAT_HEARTBEAT_INTERVAL", 0.05),
        ):
            async with app.test_request_context("/live/chat/4366430"):
                resp = await views_live.live_chat_sse(4366430)
                async with resp.response as body:
                    it = aiter(body)
                    greeting = await anext(it)
                    if isinstance(greeting, bytes):
                        greeting = greeting.decode("utf-8")
                    self.assertIn("Chat connected", greeting)

                    # Wait for heartbeat (no danmaku sent yet)
                    hb = await anext(it)
                    if isinstance(hb, bytes):
                        hb = hb.decode("utf-8")
                    self.assertEqual(hb, ": heartbeat\n\n")

                    # Now emit a danmaku message and read it from the SSE stream
                    self.assertEqual(len(_FakeLiveDanmaku.instances), 1)
                    await _FakeLiveDanmaku.instances[0].emit_danmu("Tester", "Works!")
                    msg_chunk = await anext(it)
                    if isinstance(msg_chunk, bytes):
                        msg_chunk = msg_chunk.decode("utf-8")
                    self.assertIn("Tester", msg_chunk)
                    self.assertIn("Works!", msg_chunk)

            await views_live.live_chat_manager.shutdown_all()

    async def test_multiple_clients_share_single_upstream_danmaku_and_receive_broadcast(self):
        import asyncio
        from unittest.mock import patch

        import miku.views.live as views_live

        manager = views_live.LiveChatManager(idle_grace=0.5)
        with patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku):
            q1 = await manager.subscribe(4366430)
            q2 = await manager.subscribe(4366430)
            await asyncio.sleep(0.05)

            self.assertEqual(len(_FakeLiveDanmaku.instances), 1)
            dm = _FakeLiveDanmaku.instances[0]
            self.assertTrue(dm.connected)

            await dm.emit_danmu("Miku", "Hello everyone")
            msg1 = await asyncio.wait_for(q1.get(), timeout=1.0)
            msg2 = await asyncio.wait_for(q2.get(), timeout=1.0)

            self.assertIsInstance(msg1, str)
            self.assertIs(msg1, msg2)
            self.assertEqual(
                json.loads(msg1.removeprefix("data: ").strip()), {"user": "Miku", "text": "Hello everyone"}
            )

            await manager.shutdown_all()

    async def test_client_disconnect_within_grace_keeps_upstream_alive(self):
        import asyncio
        from unittest.mock import patch

        import miku.views.live as views_live

        manager = views_live.LiveChatManager(idle_grace=0.5)
        with patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku):
            # Simulate 10 rapid connect/disconnect cycles from a scanner or flaky client
            for _ in range(10):
                q = await manager.subscribe(4366430)
                await asyncio.sleep(0.01)
                await manager.unsubscribe(4366430, q)

            # Only 1 upstream connection was ever created, and it was NOT disconnected
            self.assertEqual(len(_FakeLiveDanmaku.instances), 1)
            self.assertFalse(_FakeLiveDanmaku.instances[0].disconnected)

            await manager.shutdown_all()

    async def test_reconnect_before_idle_deadline_restarts_grace_period(self):
        import asyncio
        from unittest.mock import patch

        import miku.views.live as views_live

        manager = views_live.LiveChatManager(idle_grace=0.12)
        with patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku):
            q1 = await manager.subscribe(4366430)
            await asyncio.sleep(0.01)
            await manager.unsubscribe(4366430, q1)

            await asyncio.sleep(0.07)

            q2 = await manager.subscribe(4366430)
            await manager.unsubscribe(4366430, q2)

            await asyncio.sleep(0.07)
            self.assertEqual(len(_FakeLiveDanmaku.instances), 1)
            self.assertFalse(_FakeLiveDanmaku.instances[0].disconnected)
            self.assertIn(4366430, manager.rooms)

            await asyncio.sleep(0.09)
            self.assertTrue(_FakeLiveDanmaku.instances[0].disconnected)
            self.assertNotIn(4366430, manager.rooms)

            await manager.shutdown_all()

    async def test_canonical_room_id_aliases_share_single_multiplexer(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        import miku.views.live as views_live

        manager = views_live.LiveChatManager(idle_grace=0.5)
        with (
            patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku),
            patch("miku.views.live._lookup_real_room_id", new=AsyncMock(return_value=21144080)),
        ):
            # Subscribe via short display ID 100 and canonical ID 21144080
            q_short = await manager.subscribe(100)
            q_canon = await manager.subscribe(21144080)
            await asyncio.sleep(0.02)

            self.assertEqual(len(_FakeLiveDanmaku.instances), 1)
            self.assertIn(21144080, manager.rooms)
            self.assertNotIn(100, manager.rooms)

            await _FakeLiveDanmaku.instances[0].emit_danmu("Bob", "Shared alias")
            frame_short = await asyncio.wait_for(q_short.get(), timeout=1.0)
            frame_canon = await asyncio.wait_for(q_canon.get(), timeout=1.0)
            self.assertEqual(
                json.loads(frame_short.removeprefix("data: ").strip()), {"user": "Bob", "text": "Shared alias"}
            )
            self.assertEqual(
                json.loads(frame_canon.removeprefix("data: ").strip()), {"user": "Bob", "text": "Shared alias"}
            )

            # Unsubscribing via short alias removes from canonical room
            await manager.unsubscribe(100, q_short)
            self.assertEqual(len(manager.rooms[21144080].subscribers), 1)

            await manager.shutdown_all()

    async def test_live_danmaku_ignores_malformed_and_non_dict_notice_packets(self):
        from miku.api.live import LiveDanmaku

        client = LiveDanmaku(12345)
        received = []

        @client.on("DANMU_MSG")
        def on_danmu(event):
            received.append(event)

        malformed_payloads = (
            b"{invalid json",
            b"null",
            b"42",
            b'["cmd"]',
            b'"plain-string"',
            b'{"cmd": 123}',
            b'{"cmd": ""}',
        )
        for raw in malformed_payloads:
            packet = client._pack(raw, client.PROTOCOL_VERSION_RAW_JSON, client.DATAPACK_TYPE_NOTICE)
            await client._handle_data(packet)

        self.assertEqual(received, [])

        valid_packet = client._pack(
            b'{"cmd":"DANMU_MSG:4:0:2:2:2:0","info":[[],"hello",[1,"tester"]]}',
            client.PROTOCOL_VERSION_RAW_JSON,
            client.DATAPACK_TYPE_NOTICE,
        )
        await client._handle_data(valid_packet)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["data"]["cmd"], "DANMU_MSG")

    async def test_live_danmaku_connect_handles_malformed_config_and_filters_hosts(self):
        from miku.api.live import LiveDanmaku, LiveRoom

        malformed_configs = [
            None,
            {},
            {"token": None, "host_list": [{"host": "broadcastlv.chat.bilibili.com", "wss_port": 443}]},
            {"token": "tok", "host_list": None},
            {"token": "tok", "host_list": [None, "bad", {"wss_port": 443}, {"host": "", "wss_port": 443}]},
            {"token": "tok", "host_list": [{"host": "chat.example", "wss_port": True}]},
            {"token": "tok", "host_list": [{"host": "chat.example", "wss_port": 70000}]},
        ]

        for conf in malformed_configs:
            with self.subTest(conf=conf):
                dm = LiveDanmaku(12345, max_retry=0)
                with (
                    patch.object(LiveRoom, "get_room_id", AsyncMock(return_value=12345)),
                    patch.object(LiveRoom, "get_danmu_info", AsyncMock(return_value=conf)),
                ):
                    await dm.connect()
                self.assertTrue(dm.err_reason)

        # Mixed valid + malformed host_list connects to valid host without crashing
        connected_uris: list[str] = []

        class _FakeWs:
            async def send_bytes(self, data):
                pass

            async def close(self):
                pass

        class _FakeSession:
            async def ws_connect(self, uri, timeout=None):
                connected_uris.append(uri)
                return _FakeWs()

            async def close(self):
                pass

        mixed_conf = {
            "token": "",
            "host_list": [
                None,
                {"wss_port": 443},
                {"host": "", "wss_port": 443},
                {"host": "bad-port.example", "wss_port": 0},
                {"host": "good.chat.bilibili.com", "wss_port": 443},
            ],
        }
        dm_mixed = LiveDanmaku(12345, max_retry=0)
        with (
            patch.object(LiveRoom, "get_room_id", AsyncMock(return_value=12345)),
            patch.object(LiveRoom, "get_danmu_info", AsyncMock(return_value=mixed_conf)),
            patch("miku.api.live._get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
            patch("miku.api.live._build_live_connector", return_value=MagicMock()),
            patch("miku.api.live.aiohttp.ClientSession", return_value=_FakeSession()),
            patch.object(dm_mixed, "_recv_loop", AsyncMock(return_value=None)),
            patch.object(dm_mixed, "_heartbeat", AsyncMock(return_value=None)),
        ):
            await dm_mixed.connect()

        self.assertEqual(connected_uris, ["wss://good.chat.bilibili.com:443/sub"])

    async def test_canonical_lookup_timeout_falls_back_to_requested_id(self):
        import asyncio
        from unittest.mock import patch

        import miku.views.live as views_live

        async def slow_lookup(rid):
            await asyncio.sleep(10.0)
            return 99999

        manager = views_live.LiveChatManager(idle_grace=0.5)
        with (
            patch.object(views_live, "LIVE_CHAT_LOOKUP_TIMEOUT", 0.05),
            patch("miku.views.live._lookup_real_room_id", slow_lookup),
        ):
            resolved = await manager._resolve_room_id(12345)
            self.assertEqual(resolved, 12345)

    async def test_manager_admission_limit_caps_distinct_rooms_including_idle_grace(self):
        import asyncio
        from unittest.mock import patch

        import miku.views.live as views_live

        manager = views_live.LiveChatManager(idle_grace=0.5, max_rooms=2)
        with patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku):
            q1 = await manager.subscribe(1001)
            q2 = await manager.subscribe(1002)
            await asyncio.sleep(0.02)

            # Unsubscribe from 1001 so it is retained only in idle_grace
            await manager.unsubscribe(1001, q1)

            # Rotating to a 3rd room_id while 1001 is still in idle_grace is rejected
            with self.assertRaises(views_live.LiveChatCapacityError):
                await manager.subscribe(1003)

            # Subscribing to an existing room (active 1002 or idle-grace 1001) still succeeds
            q2_extra = await manager.subscribe(1002)
            q1_rejoin = await manager.subscribe(1001)
            self.assertIsNotNone(q2_extra)
            self.assertIsNotNone(q1_rejoin)

            await manager.unsubscribe(1002, q2)
            await manager.unsubscribe(1002, q2_extra)
            await manager.unsubscribe(1001, q1_rejoin)
            await manager.shutdown_all()

    async def test_idle_grace_expiry_disconnects_upstream_and_removes_room(self):
        import asyncio
        from unittest.mock import patch

        import miku.views.live as views_live

        manager = views_live.LiveChatManager(idle_grace=0.05)
        with patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku):
            q = await manager.subscribe(4366430)
            await asyncio.sleep(0.02)
            self.assertEqual(len(_FakeLiveDanmaku.instances), 1)

            await manager.unsubscribe(4366430, q)
            # Wait for the 0.05s idle grace period to expire
            await asyncio.sleep(0.12)

            self.assertTrue(_FakeLiveDanmaku.instances[0].disconnected)
            self.assertNotIn(4366430, manager.rooms)

    async def test_bounded_subscriber_queue_drops_oldest_on_overflow(self):
        from unittest.mock import patch

        import miku.views.live as views_live

        manager = views_live.LiveChatManager(idle_grace=0.5, queue_maxsize=3)
        with patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku):
            q = await manager.subscribe(4366430)
            room = manager.rooms[4366430]

            for i in range(5):
                room.broadcast({"user": "u", "text": f"msg-{i}"})

            self.assertEqual(q.qsize(), 3)
            items = [json.loads(q.get_nowait().removeprefix("data: ").strip())["text"] for _ in range(3)]
            self.assertEqual(items, ["msg-2", "msg-3", "msg-4"])

            await manager.shutdown_all()

    async def test_brotli_unpack_offloaded_to_thread_and_raw_stays_inline(self):
        import asyncio
        from unittest.mock import patch

        import brotli

        client = LiveDanmaku(12345)
        seen_events = []

        @client.on("DANMU_MSG")
        def on_dm(event):
            seen_events.append(event)

        inner_json = json.dumps({"cmd": "DANMU_MSG", "info": [[], "hi", [0, "Miku"]]}).encode("utf-8")
        raw_pkt = LiveDanmaku._pack(inner_json, LiveDanmaku.PROTOCOL_VERSION_RAW_JSON, LiveDanmaku.DATAPACK_TYPE_NOTICE)
        brotli_pkt = LiveDanmaku._pack(
            brotli.compress(raw_pkt),
            LiveDanmaku.PROTOCOL_VERSION_BROTLI_JSON,
            LiveDanmaku.DATAPACK_TYPE_NOTICE,
        )

        to_thread_calls = 0
        orig_to_thread = asyncio.to_thread

        async def spy_to_thread(fn, *args, **kwargs):
            nonlocal to_thread_calls
            to_thread_calls += 1
            return await orig_to_thread(fn, *args, **kwargs)

        with patch("miku.api.live.asyncio.to_thread", side_effect=spy_to_thread):
            await client._handle_data(raw_pkt)
            self.assertEqual(to_thread_calls, 0)
            await client._handle_data(brotli_pkt)
            self.assertEqual(to_thread_calls, 1)

        self.assertEqual(len(seen_events), 2)

    async def test_broadcast_skips_empty_subscribers_and_handler_is_sync(self):
        import asyncio
        import inspect
        from unittest.mock import patch

        import miku.views.live as views_live

        manager = views_live.LiveChatManager(idle_grace=0.5)
        with patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku):
            q = await manager.subscribe(4366430)
            await asyncio.sleep(0.02)
            dm = _FakeLiveDanmaku.instances[0]
            handler = dm.handlers["DANMU_MSG"]
            self.assertFalse(inspect.iscoroutinefunction(handler))

            room = manager.rooms[4366430]
            room.subscribers.clear()
            with patch.object(views_live.pydantic_core, "to_json", wraps=views_live.pydantic_core.to_json) as json_spy:
                room.broadcast({"user": "u", "text": "nobody listening"})
                self.assertEqual(json_spy.call_count, 0)

                room.subscribers.add(q)
                q2 = asyncio.Queue(maxsize=10)
                room.subscribers.add(q2)
                room.broadcast({"user": "u", "text": "encoded once"})
                self.assertEqual(json_spy.call_count, 1)
                self.assertEqual(q.get_nowait(), q2.get_nowait())

            await manager.shutdown_all()

    async def test_resolve_room_id_coalesces_concurrent_misses_and_passes_real_room_id(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        import miku.views.live as views_live
        from miku.api.live import LiveRoom

        started = asyncio.Event()
        release = asyncio.Event()
        lookup_calls = 0

        async def slow_lookup(rid):
            nonlocal lookup_calls
            lookup_calls += 1
            started.set()
            await release.wait()
            return 21144080

        manager = views_live.LiveChatManager(idle_grace=0.5, lookup_real_room_id=slow_lookup)
        with patch("miku.api.live.LiveDanmaku", _FakeLiveDanmaku):
            t1 = asyncio.create_task(manager.subscribe(100))
            t2 = asyncio.create_task(manager.subscribe(100))
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.sleep(0)
            release.set()
            await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2.0)
            await asyncio.sleep(0.02)

            self.assertEqual(lookup_calls, 1)
            self.assertEqual(len(_FakeLiveDanmaku.instances), 1)
            self.assertEqual(_FakeLiveDanmaku.instances[0].real_room_id, 21144080)
            await manager.shutdown_all()

        # LiveRoom with real_room_id skips get_room_play_info
        room_with_id = LiveRoom(100, real_room_id=21144080)
        with patch.object(room_with_id, "get_room_play_info", AsyncMock()) as play_info_mock:
            self.assertEqual(await room_with_id.get_room_id(), 21144080)
            play_info_mock.assert_not_awaited()

        # Lookup failure is not cached and passes real_room_id=None on first connect,
        # retaining learned _real_id on reconnect.
        fail_calls = 0

        async def failing_lookup(rid):
            nonlocal fail_calls
            fail_calls += 1
            raise RuntimeError("boom")

        seen_real_ids: list[int | None] = []
        connect_calls = 0
        second_connect = asyncio.Event()
        orig_sleep = asyncio.sleep

        class _ReconnectingLiveDanmaku:
            def __init__(self, room_display_id, credential=None, real_room_id=None, **kwargs):
                seen_real_ids.append(real_room_id)
                self._real_id = real_room_id

            def on(self, event_name: str):
                return lambda fn: fn

            async def connect(self):
                nonlocal connect_calls
                connect_calls += 1
                if connect_calls == 1:
                    self._real_id = 998877
                    return
                second_connect.set()
                await orig_sleep(10)

            async def disconnect(self):
                pass

        async def fast_sleep(_delay):
            await orig_sleep(0)

        manager2 = views_live.LiveChatManager(idle_grace=0.5, lookup_real_room_id=failing_lookup)
        with (
            patch("miku.api.live.LiveDanmaku", _ReconnectingLiveDanmaku),
            patch("miku.views.live.asyncio.sleep", side_effect=fast_sleep),
        ):
            self.assertEqual(await manager2._resolve_room_id(555), 555)
            self.assertEqual(await manager2._resolve_room_id(555), 555)
            self.assertEqual(fail_calls, 2)

            await manager2.subscribe(555)
            await asyncio.wait_for(second_connect.wait(), timeout=2.0)
            self.assertEqual(seen_real_ids[:2], [None, 998877])
            await manager2.shutdown_all()


class TestEndpointAntiAbuseHardening(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from miku.app import app

        self.client = app.test_client()

    async def test_mux_tracks_kills_ffmpeg_on_cancelled_error(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        import miku.dash.download_track as dash_download_track

        hang_event = asyncio.Event()

        class _FakeProc:
            returncode = None
            killed = False
            waited = False

            async def communicate(self):
                await hang_event.wait()
                return b"", b""

            def kill(self):
                self.killed = True
                self.returncode = -9
                hang_event.set()

            async def wait(self):
                self.waited = True
                return self.returncode

        fake_proc = _FakeProc()

        with (
            patch("miku.dash.download_track.shutil.which", return_value="/usr/bin/ffmpeg"),
            patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)),
        ):
            task = asyncio.create_task(dash_download_track._mux_tracks("/tmp/v.m4s", "/tmp/a.m4s", "/tmp/o.mp4"))
            await asyncio.sleep(0.03)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

            self.assertTrue(fake_proc.killed, "ffmpeg subprocess must be killed when _mux_tracks is cancelled")
            self.assertTrue(fake_proc.waited, "ffmpeg subprocess must be awaited after kill")

    async def test_live_room_view_serves_from_cache_on_repeat_visit(self):
        from unittest.mock import AsyncMock, patch

        cached_payload = {
            "vinfo": {
                "title": "Cached Live Room",
                "desc": "Desc",
                "pic": "",
                "owner": {"name": "Streamer", "mid": 123, "face": ""},
                "stat": {"view": 100, "like": 0, "coin": 0, "favorite": 0, "share": 0},
                "pubdate": 0,
                "bvid": "4366430",
                "tid": 0,
                "tname": "Game",
            },
            "supported_src": [{"quality": 10000, "new_description": "Original", "url": "https://example.com/live.flv"}],
            "live_format": "flv",
        }
        mock_room_info = AsyncMock()
        with (
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=cached_payload)),
            patch("miku.api.live.LiveRoom.get_room_info", mock_room_info),
            patch("miku.views.live.render_template_with_theme", new=AsyncMock(return_value="<html>Cached Live</html>")),
        ):
            resp = await self.client.get("/live/4366430")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Cache"), "HIT")
            mock_room_info.assert_not_awaited()

    async def test_live_room_view_renders_when_redis_pipeline_fails(self):
        from unittest.mock import AsyncMock, MagicMock, patch

        import miku.views.live as views_live

        fake_info_data = {
            "room_info": {
                "title": "Uncached Live Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 50,
                "live_start_time": 0,
            },
            "anchor_info": {
                "base_info": {"uname": "Streamer", "face": ""},
            },
        }
        fake_play_data = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_stream",
                        "format": [
                            {
                                "format_name": "flv",
                                "codec": [
                                    {
                                        "codec_name": "avc",
                                        "url": "https://example.com/live.flv",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "g_qn_desc": [{"qn": 10000, "desc": "Original"}],
            }
        }
        mock_pipe = MagicMock()
        mock_pipe.setex = MagicMock()
        mock_pipe.execute = AsyncMock(side_effect=ConnectionError("Redis pipeline failed"))

        with (
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", new=AsyncMock(return_value=fake_play_data)),
            patch.object(views_live.appredis, "pipeline", return_value=mock_pipe),
            patch.object(
                views_live.appredis, "setex", new=AsyncMock(side_effect=ConnectionError("Redis setex failed"))
            ),
            patch(
                "miku.views.live.render_template_with_theme", new=AsyncMock(return_value="<html>Live Rendered</html>")
            ),
        ):
            resp = await self.client.get("/live/4366430")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Cache"), "MISS")
            text = await resp.get_data(as_text=True)
            self.assertEqual(text, "<html>Live Rendered</html>")

    async def test_concurrent_live_room_cache_misses_are_coalesced(self):
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch

        import miku.views.live as views_live

        fake_info_data = {
            "room_info": {
                "title": "Concurrent Live Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 50,
                "live_start_time": 0,
            },
            "anchor_info": {
                "base_info": {"uname": "Streamer", "face": ""},
            },
        }
        fake_play_data = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_stream",
                        "format": [
                            {
                                "format_name": "flv",
                                "codec": [
                                    {
                                        "codec_name": "avc",
                                        "url": "https://example.com/live.flv",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "g_qn_desc": [{"qn": 10000, "desc": "Original"}],
            }
        }

        async def slow_get_room_info():
            await asyncio.sleep(0.05)
            return fake_info_data

        mock_get_room_info = AsyncMock(side_effect=slow_get_room_info)

        with (
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.api.live.LiveRoom.get_room_info", mock_get_room_info),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", new=AsyncMock(return_value=fake_play_data)),
            patch.object(views_live.appredis, "pipeline", return_value=MagicMock(execute=AsyncMock())),
            patch.object(views_live.appredis, "setex", new=AsyncMock()),
            patch("miku.views.live.cache_set", new=AsyncMock()),
            patch(
                "miku.views.live.render_template_with_theme", new=AsyncMock(return_value="<html>Live Coalesced</html>")
            ),
        ):
            # Fire 3 simultaneous requests for the same room
            responses = await asyncio.gather(
                self.client.get("/live/4366430"),
                self.client.get("/live/4366430"),
                self.client.get("/live/4366430"),
            )
            for resp in responses:
                self.assertEqual(resp.status_code, 200)
                text = await resp.get_data(as_text=True)
                self.assertEqual(text, "<html>Live Coalesced</html>")

            # Upstream get_room_info was called only once despite 3 concurrent requests
            self.assertEqual(mock_get_room_info.await_count, 1)
            # In-flight map is completely cleared after completion
            self.assertEqual(views_live._live_room_sf.in_flight_count, 0)

    async def test_concurrent_live_room_cache_misses_cleared_on_failure(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        import miku.views.live as views_live

        async def failing_get_room_info():
            await asyncio.sleep(0.02)
            raise RuntimeError("Upstream room lookup failed")

        mock_get_room_info = AsyncMock(side_effect=failing_get_room_info)

        with (
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.api.live.LiveRoom.get_room_info", mock_get_room_info),
            patch(
                "miku.api.live.LiveRoom.get_room_base_info", new=AsyncMock(side_effect=RuntimeError("Fallback failed"))
            ),
            patch("miku.views.live.render_template_with_theme", new=AsyncMock(return_value="<html>Error</html>")),
        ):
            responses = await asyncio.gather(
                self.client.get("/live/4366430"),
                self.client.get("/live/4366430"),
            )
            for resp in responses:
                self.assertEqual(resp.status_code, 500)

            # In-flight map is cleared even on failure
            self.assertEqual(views_live._live_room_sf.in_flight_count, 0)

    async def test_video_listen_view_reuses_cached_video_data(self):
        from unittest.mock import AsyncMock, patch

        cached_payload = {
            "vinfo": {"bvid": "BV1xx411c7mD", "title": "Cached Audio Video"},
            "vtags": [{"tag_name": "music"}],
            "vrelated": [{"bvid": "BV1yy411c7mD", "title": "Related"}],
            "vset": [{"page": 1, "part": "Part 1"}],
        }
        mock_get_info = AsyncMock()
        with (
            patch("miku.views.video.cache_get", new=AsyncMock(return_value=cached_payload)),
            patch("miku.api.video.Video.get_info", mock_get_info),
            patch("miku.api.comment.get_comments", new=AsyncMock(return_value={"page": {"count": 0}, "replies": []})),
            patch("miku.views.video.render_template_with_theme", new=AsyncMock(return_value="<html>Listen</html>")),
        ):
            resp = await self.client.get("/video_listen/BV1xx411c7mD")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Cache"), "HIT")
            mock_get_info.assert_not_awaited()

    async def test_rate_limits_enforced_across_hardened_endpoints(self):
        from unittest.mock import AsyncMock, patch

        import miku.core.rate_limit as rate_limit
        from miku.core.url_signing import sign_danmaku_url
        from miku.state import appconf

        fake_limiter = AsyncMock()
        fake_limiter.is_allowed = AsyncMock(
            return_value=(False, {"remaining": 0, "reset": 9999999999, "limit": 10, "retry_after": 30})
        )

        with (
            patch.dict(appconf["rate_limit"], {"enabled": True}),
            patch.object(rate_limit, "get_rate_limiter", return_value=fake_limiter),
        ):
            for path in (
                "/live/4366430",
                "/live",
                sign_danmaku_url("BV1xx411c7mD", 0),
                "/video_listen/BV1xx411c7mD",
                "/space/12345",
                "/space/12345/json",
                "/author/12345",
                "/audio/au12345",
                "/proxy/download/BV1xx411c7mD/0/80",
            ):
                with self.subTest(path=path):
                    r = await self.client.get(path)
                    self.assertEqual(r.status_code, 429, f"Expected 429 on rate-limited {path}")


class TestLiveStreamLoop(unittest.IsolatedAsyncioTestCase):
    async def test_early_return_runs_finally_cleanup(self):
        import httpx
        from miku.media.live_manager import LiveStream

        stream = LiveStream("https://d1--cn-gotcha01.bilivideo.com/live/1001.flv", {}, {})
        stream.is_running = True
        q: asyncio.Queue = asyncio.Queue()
        stream.clients["c1"] = q

        # Mock HTTP 404 responses so _stream_loop hits retry_count >= max_retries and returns early
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            with (
                patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=client)),
                patch("miku.media.live_manager.asyncio.sleep", AsyncMock(return_value=None)),
            ):
                await stream._stream_loop()
        finally:
            await client.aclose()

        self.assertFalse(stream.is_running)
        self.assertTrue(stream.header_ready.is_set())
        self.assertEqual(len(stream.clients), 0)
        self.assertIsNone(q.get_nowait())

    async def test_redirect_cookies_follow_origin_boundaries(self):
        from miku.media.live_manager import LiveStream

        for target in ("https://other.bilivideo.com/x", "http://a.bilivideo.com/x", "https://a.bilivideo.com:444/x"):
            with self.subTest(target=target):
                stream = LiveStream("https://a.bilivideo.com/start", {"cookie": "extra=1"}, {"SESSDATA": "test"})
                stream.is_running = True
                stream.clients["test"] = asyncio.Queue()
                seen = []
                locations = iter(("https://a.bilivideo.com:443/same", target, "https://a.bilivideo.com/back", "/end"))

                class Response:
                    status_code = 302

                    def __init__(self, location):
                        self.headers = {"location": location}

                    async def __aenter__(self):
                        return self

                    async def __aexit__(self, *args):
                        pass

                class Client:
                    def stream(self, method, url, headers, seen=seen, locations=locations, **kwargs):
                        seen.append(dict(headers))
                        return Response(next(locations))

                with (
                    patch("miku.media.live_manager.Network.get_media_async_client", AsyncMock(return_value=Client())),
                    patch("miku.media.proxy.is_safe_proxy_url", AsyncMock(return_value=True)),
                ):
                    await stream._stream_loop()
                self.assertIn("Cookie", seen[0])
                self.assertIn("Cookie", seen[1])
                for headers in seen[2:]:
                    self.assertFalse(any(k.lower() == "cookie" for k in headers))

    async def test_redirect_blocks_unsafe_hop_and_caps_hops(self):
        import miku.media.proxy as media_proxy
        from miku.media.live_manager import MAX_LIVE_REDIRECTS, LiveStream

        # 1. Unsafe redirect target -> status 403 and stream stops
        stream1 = LiveStream("https://d1--cn-gotcha01.bilivideo.com/live/1001.flv", {}, {})
        stream1.is_running = True
        q1: asyncio.Queue = asyncio.Queue()
        stream1.clients["c1"] = q1

        seen_follow_redirects = []

        def _unsafe_redirect(method, url, headers=None, follow_redirects=True):
            seen_follow_redirects.append(follow_redirects)
            return FakeStreamResponse(302, headers={"location": "http://127.0.0.1/internal"})

        unsafe_checks = []

        async def fake_is_safe(url):
            unsafe_checks.append(url)
            return False

        with (
            patch(
                "miku.media.live_manager.Network.get_media_async_client",
                AsyncMock(return_value=FakeStreamClient(_unsafe_redirect)),
            ),
            patch.object(media_proxy, "is_safe_proxy_url", side_effect=fake_is_safe),
        ):
            await stream1._stream_loop()

        self.assertEqual(seen_follow_redirects, [False])
        self.assertEqual(unsafe_checks, ["http://127.0.0.1/internal"])
        self.assertEqual(stream1.status_code, 403)
        self.assertFalse(stream1.is_running)
        self.assertTrue(stream1.header_ready.is_set())
        self.assertIsNone(q1.get_nowait())

        # 2. Safe redirect chain exceeding MAX_LIVE_REDIRECTS -> status 502
        stream2 = LiveStream("https://d1--cn-gotcha01.bilivideo.com/live/1002.flv", {}, {})
        stream2.is_running = True
        q2: asyncio.Queue = asyncio.Queue()
        stream2.clients["c2"] = q2
        hop_count = 0

        def _loop_redirect(method, url, headers=None, follow_redirects=True):
            nonlocal hop_count
            hop_count += 1
            return FakeStreamResponse(
                302, headers={"location": f"https://d1--cn-gotcha01.bilivideo.com/live/hop{hop_count}.flv"}
            )

        with (
            patch(
                "miku.media.live_manager.Network.get_media_async_client",
                AsyncMock(return_value=FakeStreamClient(_loop_redirect)),
            ),
            patch.object(media_proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
        ):
            await stream2._stream_loop()

        self.assertEqual(hop_count, MAX_LIVE_REDIRECTS + 1)
        self.assertEqual(stream2.status_code, 502)
        self.assertFalse(stream2.is_running)
        self.assertEqual(len(stream2.clients), 0)
        self.assertIsNone(q2.get_nowait())

    async def test_malformed_redirect_location_returns_502_or_fails_over(self):
        import miku.media.proxy as media_proxy
        from miku.media.live_manager import LiveStream

        # 1. Single-candidate malformed IPv6 or out-of-range port -> immediate 502 without retries
        for bad_location in ("http://[invalid", "http://example.com:99999/stream"):
            with self.subTest(bad_location=bad_location):
                attempts = 0

                def _bad_redirect(method, url, headers=None, follow_redirects=True, _loc=bad_location):
                    nonlocal attempts
                    attempts += 1
                    return FakeStreamResponse(302, headers={"location": _loc})

                stream = LiveStream("https://d1--cn-gotcha01.bilivideo.com/live/1003.flv", {}, {})
                stream.is_running = True
                stream.clients["c1"] = asyncio.Queue()
                with (
                    patch(
                        "miku.media.live_manager.Network.get_media_async_client",
                        AsyncMock(return_value=FakeStreamClient(_bad_redirect)),
                    ),
                    patch.object(
                        media_proxy,
                        "_resolve_safe_proxy_ips",
                        AsyncMock(return_value=(True, "example.com", ("93.184.216.34",))),
                    ),
                ):
                    await stream._stream_loop()

                self.assertEqual(attempts, 1)
                self.assertEqual(stream.status_code, 502)
                self.assertTrue(stream.header_ready.is_set())

        # 2. Multi-candidate failover rotates to healthy backup URL on malformed redirect
        url_bad = "https://d1--cn-gotcha01.bilivideo.com/live/bad.flv"
        url_good = "https://d1--cn-gotcha02.bilivideo.com/live/good.flv"
        seen_urls: list[str] = []

        def _failover_stream(method, url, headers=None, follow_redirects=True):
            seen_urls.append(url)
            if url == url_bad:
                return FakeStreamResponse(302, headers={"location": "http://[invalid"})
            return FakeStreamResponse(200, headers={}, chunks=(b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00",))

        stream_multi = LiveStream(url_bad, {}, {}, backup_urls=[url_good])
        stream_multi.is_running = True
        stream_multi.clients["c1"] = asyncio.Queue()
        with (
            patch(
                "miku.media.live_manager.Network.get_media_async_client",
                AsyncMock(return_value=FakeStreamClient(_failover_stream)),
            ),
            patch.object(
                media_proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "d1--cn-gotcha02.bilivideo.com", ("93.184.216.34",))),
            ),
        ):
            await stream_multi._stream_loop()

        self.assertEqual(seen_urls, [url_bad, url_good])
        self.assertIn(url_bad, stream_multi._dead_urls)
        self.assertEqual(stream_multi.status_code, 200)


class TestLiveHlsProxy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from miku.app import app

        self.client = app.test_client()

    def test_is_live_hls_url_classification(self):
        from miku.media.proxy import _is_live_hls_url

        self.assertTrue(_is_live_hls_url("https://d1--ov-gotcha207.bilivideo.com/live-bvc/123/index.m3u8?sign=abc"))
        self.assertTrue(
            _is_live_hls_url("https://api.live.bilibili.com/xlive/play-interface/v1/index/getMasterUrl?room_id=1")
        )
        self.assertTrue(_is_live_hls_url("https://d1--ov-gotcha207.bilivideo.com/live-bvc/123/master?expires=123"))
        self.assertFalse(_is_live_hls_url("https://d1--ov-gotcha207.bilivideo.com/live-bvc/123/live_123.flv?sign=abc"))
        self.assertFalse(_is_live_hls_url("https://d1--ov-gotcha207.bilivideo.com/live-bvc/master/live_123.flv"))

    async def test_live_hls_master_url_bypasses_flv_live_manager(self):
        import miku.media.proxy as media_proxy
        from miku.core.url_signing import sign_live_hls_url
        from miku.media.stream import CdnResponse

        cdn_playlist_url = "https://d1--ov-gotcha207.bilivideo.com/a/index.m3u8"
        manifest = f"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\n{cdn_playlist_url}\n".encode()
        expected = f"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\n{sign_live_hls_url(cdn_playlist_url)}\n".encode()

        resp_headers = CdnResponse()
        resp_headers.status_code = 200
        resp_headers.headers = {
            "content-type": "application/vnd.apple.mpegurl",
            "cache-control": "max-age=300",
        }

        master_url = "https://api.live.bilibili.com/xlive/play-interface/v1/index/getMasterUrl?cid=22747736"
        live_sub_mock = AsyncMock()

        with (
            patch.object(
                media_proxy.appredis,
                "mget",
                new=AsyncMock(side_effect=lambda keys: [master_url.encode()] + [None] * (len(keys) - 1)),
            ),
            patch.object(media_proxy, "is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch.object(media_proxy.TicketManager, "get_ticket", new=AsyncMock(return_value="t")),
            patch.object(media_proxy.live_manager, "subscribe", live_sub_mock),
            patch.object(
                media_proxy,
                "_establish_cdn_connection",
                new=AsyncMock(return_value=(FakeCdnConnection(chunks=[manifest]), resp_headers)),
            ),
        ):
            resp = await self.client.get("/proxy/live/22747736_10000")
            body = await resp.get_data()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(body, expected)
        self.assertEqual(resp.headers.get("Content-Type"), "application/vnd.apple.mpegurl")
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        self.assertIsNone(resp.headers.get("X-Miku-Proxy"))
        live_sub_mock.assert_not_awaited()

    async def test_live_hls_master_redirect_targets_are_validated(self):
        import miku.media.proxy as media_proxy
        from miku.media.stream import CdnResponse

        master_url = "https://api.live.bilibili.com/xlive/play-interface/v1/index/getMasterUrl?cid=22747736"

        cases = [
            ("https://d1.bilivideo.com/index.m3u8", True, 200),
            ("/index.m3u8", True, 200),
            ("https://127.0.0.1/index.m3u8", False, 403),
            ("https://evil.example/index.m3u8", False, 403),
            ("https://[malformed", False, 403),
            (None, False, 502),
        ]
        for status in (301, 302, 303, 307, 308):
            for location, safe, expected_status in cases:
                with self.subTest(status=status, location=location):
                    conn = AsyncMock()
                    upstream = CdnResponse()
                    upstream.status_code = status
                    upstream.headers = {"location": location} if location is not None else {}

                    final_conn = FakeCdnConnection(chunks=[b"#EXTM3U\n#EXTINF:1.0,\nseg1.m4s\n"])
                    final_headers = CdnResponse()
                    final_headers.status_code = 200
                    final_headers.headers = {"content-type": "application/vnd.apple.mpegurl"}

                    guard = AsyncMock(side_effect=[True, safe, safe])
                    with (
                        patch.object(
                            media_proxy.appredis,
                            "mget",
                            new=AsyncMock(side_effect=lambda keys: [master_url.encode()] + [None] * (len(keys) - 1)),
                        ),
                        patch.object(media_proxy, "is_safe_proxy_url", guard),
                        patch.object(media_proxy.TicketManager, "get_ticket", new=AsyncMock(return_value="t")),
                        patch.object(media_proxy.live_manager, "subscribe", new=AsyncMock()) as subscribe,
                        patch.object(
                            media_proxy,
                            "_establish_cdn_connection",
                            new=AsyncMock(return_value=(conn, upstream)),
                        ),
                        patch.object(
                            media_proxy,
                            "_cdn_handshake",
                            new=AsyncMock(return_value=(final_conn, final_headers)),
                        ),
                    ):
                        resp = await self.client.get("/proxy/live/22747736_10000")
                        body = await resp.get_data(as_text=True)
                    self.assertEqual(resp.status_code, expected_status)
                    self.assertIsNone(resp.headers.get("Location"))
                    if safe:
                        target = (
                            location if location.startswith("https://") else "https://api.live.bilibili.com/index.m3u8"
                        )
                        self.assertIn(target, [call.args[0] for call in guard.await_args_list])
                        self.assertIn("/proxy/live_hls?sig=", body)
                        self.assertEqual(final_conn.close_calls, 1)
                    conn.close.assert_awaited_once()
                    subscribe.assert_not_awaited()


class TestLiveRoomBaseInfo(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _make_fake_api(payload):
        from unittest.mock import AsyncMock

        class _FakeApi:
            def __init__(self, **_kwargs):
                pass

            def update_params(self, **_params):
                return self

            @property
            def result(self):
                return AsyncMock(return_value=payload)()

        return _FakeApi

    async def test_short_room_id_falls_back_to_sole_by_room_ids_entry(self):
        from unittest.mock import patch

        import miku.api.live as api_live

        expected = {"room_id": 5440, "short_id": 6, "title": "Live Short Room"}

        with patch.object(api_live, "Api", self._make_fake_api({"by_room_ids": {"5440": expected}})):
            room = await api_live.LiveRoom(6).get_room_base_info()

        self.assertEqual(room, expected)

    async def test_ambiguous_or_empty_by_room_ids_raises(self):
        from unittest.mock import patch

        import miku.api.live as api_live
        from miku.api.exceptions import ResponseCodeException

        for payload in (
            {"by_room_ids": {}},
            {"by_room_ids": {"1001": {"room_id": 1001}, "1002": {"room_id": 1002}}},
        ):
            with self.subTest(payload=payload), patch.object(api_live, "Api", self._make_fake_api(payload)):
                with self.assertRaises(ResponseCodeException):
                    await api_live.LiveRoom(6).get_room_base_info()


class TestLiveBackendPreference(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from miku.app import app

        self.client = app.test_client()

    def test_resolve_prefer_hls(self):
        import miku.views.live as views_live

        with patch.dict(views_live.appconf["live"], {"prefer_hls": False}):
            self.assertFalse(views_live._resolve_prefer_hls(None))
            self.assertFalse(views_live._resolve_prefer_hls("auto"))
            self.assertFalse(views_live._resolve_prefer_hls("mpegts"))
            self.assertTrue(views_live._resolve_prefer_hls("hls"))
            self.assertFalse(views_live._resolve_prefer_hls("unknown"))

        with patch.dict(views_live.appconf["live"], {"prefer_hls": True}):
            self.assertTrue(views_live._resolve_prefer_hls(None))
            self.assertTrue(views_live._resolve_prefer_hls("auto"))
            self.assertFalse(views_live._resolve_prefer_hls("mpegts"))
            self.assertTrue(views_live._resolve_prefer_hls("hls"))
            self.assertTrue(views_live._resolve_prefer_hls("unknown"))

    async def test_preferences_renders_auto_default_live_backend(self):
        import miku.app as miku_app

        with patch.dict(miku_app.appconf["live"], {"prefer_hls": False}):
            resp = await self.client.get("/preferences", headers={"Accept-Language": "en"})
            self.assertEqual(resp.status_code, 200)
            html = await resp.get_data(as_text=True)
            self.assertIn("live_backend_dropdown", html)
            self.assertIn("Auto (default: Low latency (FLV))", html)

        with patch.dict(miku_app.appconf["live"], {"prefer_hls": True}):
            resp = await self.client.get("/preferences", headers={"Accept-Language": "en"})
            self.assertEqual(resp.status_code, 200)
            html = await resp.get_data(as_text=True)
            self.assertIn("Auto (default: High compatibility (HLS))", html)

    async def test_live_room_view_respects_cookie_and_scopes_cache(self):
        from unittest.mock import MagicMock

        import miku.views.live as views_live

        fake_info_data = {
            "room_info": {
                "title": "Dual Format Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 10,
                "live_start_time": 0,
            },
            "anchor_info": {"base_info": {"uname": "Streamer", "face": ""}},
        }
        fake_play_data = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_stream",
                        "format": [
                            {
                                "format_name": "flv",
                                "codec": [
                                    {
                                        "codec_name": "avc",
                                        "base_url": "/live.flv",
                                        "url_info": [{"host": "https://flv.example.com", "extra": ""}],
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "protocol_name": "http_hls",
                        "format": [
                            {
                                "format_name": "fmp4",
                                "master_url": "https://hls.example.com/live.m3u8",
                            }
                        ],
                    },
                ],
                "g_qn_desc": [{"qn": 10000, "desc": "Original"}],
            }
        }
        cache_keys_read = []
        cache_writes = []
        rendered = []

        async def fake_cache_get(key, ttl):
            cache_keys_read.append(key)
            return None

        async def fake_cache_set(key, val, ttl):
            cache_writes.append((key, val["live_format"]))

        async def fake_render(tpl, **ctx):
            rendered.append((ctx.get("live_format"), ctx.get("supported_src")))
            return "<html>ok</html>"

        mock_play_info = AsyncMock(return_value=fake_play_data)
        with (
            patch.dict(views_live.appconf["live"], {"prefer_hls": False}),
            patch("miku.views.live.cache_get", side_effect=fake_cache_get),
            patch("miku.views.live.cache_set", side_effect=fake_cache_set),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", mock_play_info),
            patch.object(views_live.appredis, "pipeline", return_value=MagicMock(execute=AsyncMock())),
            patch.object(views_live.appredis, "setex", new=AsyncMock()),
            patch("miku.views.live.render_template_with_theme", side_effect=fake_render),
        ):
            resp_hls = await self.client.get("/live/4366430", headers={"Cookie": "live_backend=hls"})
            self.assertEqual(resp_hls.status_code, 200)
            resp_flv = await self.client.get("/live/4366430", headers={"Cookie": "live_backend=mpegts"})
            self.assertEqual(resp_flv.status_code, 200)

        self.assertEqual(
            cache_keys_read,
            [
                "live:room:4366430:hls",
                "live:room:4366430:flv",
            ],
        )
        self.assertEqual(cache_writes, [("live:room:4366430:hls", "hls"), ("live:room:4366430:flv", "flv")])
        self.assertEqual(rendered[0][0], "hls")
        self.assertEqual(rendered[0][1], [{"quality": 10000, "new_description": "Original"}])
        self.assertNotIn("url", rendered[0][1][0])
        self.assertEqual(rendered[1][0], "flv")
        self.assertEqual(rendered[1][1], [{"quality": 10000, "new_description": "Original"}])
        self.assertNotIn("url", rendered[1][1][0])
        self.assertEqual(mock_play_info.await_count, 2)

    async def test_secondary_qualities_stay_in_room_live_format(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        import miku.views.live as views_live

        fake_info_data = {
            "room_info": {
                "title": "Mixed Quality Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 10,
                "live_start_time": 0,
            },
            "anchor_info": {"base_info": {"uname": "Streamer", "face": ""}},
        }
        default_flv_only = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_stream",
                        "format": [
                            {
                                "format_name": "flv",
                                "codec": [{"codec_name": "avc", "url": "https://flv.example.com/10000.flv"}],
                            }
                        ],
                    }
                ],
                "g_qn_desc": [
                    {"qn": 10000, "desc": "Original"},
                    {"qn": 400, "desc": "BlueRay"},
                    {"qn": 250, "desc": "High"},
                ],
            }
        }
        qn400_both = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_stream",
                        "format": [
                            {
                                "format_name": "flv",
                                "codec": [{"codec_name": "avc", "url": "https://flv.example.com/400.flv"}],
                            }
                        ],
                    },
                    {
                        "protocol_name": "http_hls",
                        "format": [{"format_name": "fmp4", "master_url": "https://hls.example.com/400.m3u8"}],
                    },
                ]
            }
        }
        qn250_hls_only = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_hls",
                        "format": [{"format_name": "fmp4", "master_url": "https://hls.example.com/250.m3u8"}],
                    }
                ]
            }
        }

        async def fake_play_info(**kwargs):
            qn = kwargs.get("live_qn")
            if qn is None:
                return default_flv_only
            if qn.value == 400:
                return qn400_both
            return qn250_hls_only

        cached_writes = []

        async def fake_cache_quality(room_id, quality, url, default_url, *, live_format=None):
            cached_writes.append((quality, url, live_format))

        with (
            patch.object(views_live, "appcred", SimpleNamespace(sessdata="sess")),
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.live.cache_set", new=AsyncMock()),
            patch("miku.views.live.asyncio.sleep", new=AsyncMock()),
            patch("miku.views.live._cache_live_quality", side_effect=fake_cache_quality),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", side_effect=fake_play_info),
            patch.object(views_live.appredis, "setex", new=AsyncMock()),
            patch.object(views_live.appredis, "pipeline", return_value=MagicMock(execute=AsyncMock())),
        ):
            payload = await views_live._build_live_room_data(4366430, "live:room:4366430:hls", prefer_hls=True)

        self.assertEqual(payload["live_format"], "flv")
        self.assertEqual(
            [(s["quality"], s["new_description"]) for s in payload["supported_src"]],
            [(10000, "Original"), (400, "BlueRay")],
        )
        for entry in payload["supported_src"]:
            self.assertNotIn("url", entry)
        self.assertEqual(
            cached_writes,
            [
                (10000, "https://flv.example.com/10000.flv", "flv"),
                (400, "https://flv.example.com/400.flv", "flv"),
            ],
        )

    async def test_live_room_view_strips_url_from_cached_supported_src(self):
        cached_payload = {
            "vinfo": {
                "title": "Cached Room",
                "desc": "Desc",
                "pic": "https://i0.hdslb.com/cover.jpg",
                "owner": {"name": "Streamer", "mid": 1, "face": ""},
                "stat": {"view": 1, "like": 0, "coin": 0, "favorite": 0, "share": 0},
                "pubdate": 0,
                "bvid": "4366430",
                "tid": 0,
                "tname": "Game",
            },
            "supported_src": [
                {
                    "quality": 10000,
                    "new_description": "Original",
                    "url": "https://d1--ov-gotcha207.bilivideo.com/secret.flv?token=abc",
                }
            ],
            "live_format": "flv",
        }
        rendered_sources = []

        async def fake_render(tpl, **ctx):
            rendered_sources.append(ctx.get("supported_src"))
            return "<html>ok</html>"

        with (
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=cached_payload)),
            patch("miku.views.live.render_template_with_theme", side_effect=fake_render),
        ):
            resp = await self.client.get("/live/4366430")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(rendered_sources, [[{"quality": 10000, "new_description": "Original"}]])
        self.assertNotIn("url", rendered_sources[0][0])

    async def test_room_format_derived_from_first_resolved_quality_when_default_empty(self):
        from types import SimpleNamespace

        import miku.views.live as views_live

        fake_info_data = {
            "room_info": {
                "title": "Late HLS Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 10,
                "live_start_time": 0,
            },
            "anchor_info": {"base_info": {"uname": "Streamer", "face": ""}},
        }
        empty_default = {
            "play_url": {
                "stream": [],
                "g_qn_desc": [{"qn": 400, "desc": "BlueRay"}],
            }
        }
        qn400_hls = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_hls",
                        "format": [{"format_name": "fmp4", "master_url": "https://hls.example.com/400.m3u8"}],
                    }
                ]
            }
        }

        async def fake_play_info(**kwargs):
            if kwargs.get("live_qn") is None:
                return empty_default
            return qn400_hls

        pipe = MagicMock()
        pipe.execute = AsyncMock()
        cached_writes = []

        async def fake_cache_quality(room_id, quality, url, default_url, *, live_format=None):
            cached_writes.append((quality, url, live_format))

        with (
            patch.object(views_live, "appcred", SimpleNamespace(sessdata="sess")),
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.live.cache_set", new=AsyncMock()),
            patch("miku.views.live.asyncio.sleep", new=AsyncMock()),
            patch("miku.views.live._cache_live_quality", side_effect=fake_cache_quality),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", side_effect=fake_play_info),
            patch.object(views_live.appredis, "pipeline", return_value=pipe) as pipeline,
        ):
            payload = await views_live._build_live_room_data(4366430, "live:room:4366430:hls", prefer_hls=True)

        self.assertEqual(payload["live_format"], "hls")
        self.assertEqual(cached_writes, [(400, "https://hls.example.com/400.m3u8", "hls")])
        pipeline.assert_called_once_with(transaction=True)
        self.assertEqual(
            [call.args for call in pipe.setex.call_args_list],
            [
                ("miku_live_hls_4366430", 1800, "https://hls.example.com/400.m3u8"),
                ("miku_live_hls_4366430_bak", 1800, "[]"),
            ],
        )
        pipe.execute.assert_awaited_once_with()

    async def test_proxy_live_without_format_checks_scoped_keys_in_preference_order(self):
        import miku.media.proxy as media_proxy
        from miku.app import app

        for prefer_hls, expected_url in (
            (False, "https://flv.bilivideo.com/live/room.flv"),
            (True, "https://hls.bilivideo.com/live/room.m3u8"),
        ):
            with self.subTest(prefer_hls=prefer_hls):
                redis_store = {
                    "miku_live_flv_991122_10000": "https://flv.bilivideo.com/live/room.flv",
                    "miku_live_hls_991122_10000": "https://hls.bilivideo.com/live/room.m3u8",
                }
                seen_urls = []

                async def fake_mget(keys, store=redis_store):
                    return [store.get(k) for k in keys]

                async def fake_safe(url, urls=seen_urls):
                    urls.append(url)
                    return False

                with (
                    patch.dict(media_proxy.appconf["live"], {"prefer_hls": prefer_hls}),
                    patch.object(media_proxy.appredis, "mget", side_effect=fake_mget),
                    patch.object(media_proxy, "is_safe_proxy_url", side_effect=fake_safe),
                ):
                    async with app.test_client() as client:
                        resp = await client.get("/proxy/live/991122_10000")

                self.assertEqual(resp.status_code, 403)
                self.assertEqual(seen_urls, [expected_url])

    async def test_initial_play_info_exception_fallback_respects_use_hls(self):
        import miku.views.live as views_live
        from miku.api import live as bili_live

        fake_info_data = {
            "room_info": {
                "title": "Fallback Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 10,
                "live_start_time": 0,
            },
            "anchor_info": {"base_info": {"uname": "Streamer", "face": ""}},
        }
        hls_payload = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_hls",
                        "format": [{"format_name": "fmp4", "master_url": "https://hls.example.com/10000.m3u8"}],
                    }
                ],
                "g_qn_desc": [{"qn": 10000, "desc": "Original"}],
            }
        }
        calls = []

        async def fake_play_info(**kwargs):
            calls.append((kwargs.get("live_protocol"), kwargs.get("live_format")))
            if len(calls) == 1:
                raise RuntimeError("default call failed")
            return hls_payload

        with (
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.live.cache_set", new=AsyncMock()),
            patch("miku.views.live._cache_live_quality", new=AsyncMock()),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", side_effect=fake_play_info),
            patch.object(views_live.appredis, "setex", new=AsyncMock()),
        ):
            payload = await views_live._build_live_room_data(4366431, "live:room:4366431:hls", prefer_hls=True)

        self.assertEqual(
            calls[:2],
            [(None, None), (bili_live.LiveProtocol.HLS, bili_live.LiveFormat.HLS)],
        )
        self.assertEqual(payload["live_format"], "hls")

    async def test_extract_live_candidates_accepts_ts_hls_and_prefers_fmp4(self):
        import miku.views.live as views_live

        # 1. TS-only HLS stream without master_url assembles segment playlist URLs from codec ladder
        ts_only_play = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_hls",
                        "format": [
                            {
                                "format_name": "ts",
                                "codec": [
                                    {
                                        "codec_name": "avc",
                                        "base_url": "/live-bvc/100/live_ts.m3u8",
                                        "url_info": [{"host": "https://ts.example.com", "extra": "?token=ts1"}],
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        }
        flv_cands, hls_cands = views_live._extract_live_candidates(ts_only_play, cdn_route="auto")
        self.assertEqual(flv_cands, [])
        self.assertEqual(hls_cands, ["https://ts.example.com/live-bvc/100/live_ts.m3u8?token=ts1"])

        # 2. Both TS and fMP4 present (even with TS listed first): fMP4 precedes TS; FLV preserved
        mixed_play = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_stream",
                        "format": [
                            {
                                "format_name": "flv",
                                "codec": [{"codec_name": "avc", "url": "https://flv.example.com/room.flv"}],
                            }
                        ],
                    },
                    {
                        "protocol_name": "http_hls",
                        "format": [
                            {
                                "format_name": "ts",
                                "master_url": "https://ts.example.com/master.m3u8",
                                "codec": [
                                    {
                                        "codec_name": "avc",
                                        "base_url": "/live-bvc/ts.m3u8",
                                        "url_info": [{"host": "https://ts.example.com", "extra": ""}],
                                    }
                                ],
                            },
                            {
                                "format_name": "fmp4",
                                "master_url": "https://fmp4.example.com/master.m3u8",
                                "codec": [
                                    {
                                        "codec_name": "avc",
                                        "base_url": "/live-bvc/fmp4.m3u8",
                                        "url_info": [{"host": "https://fmp4.example.com", "extra": ""}],
                                    }
                                ],
                            },
                        ],
                    },
                ]
            }
        }
        flv_cands, hls_cands = views_live._extract_live_candidates(mixed_play, cdn_route="auto")
        self.assertEqual(flv_cands, ["https://flv.example.com/room.flv"])
        self.assertEqual(
            hls_cands,
            [
                "https://fmp4.example.com/master.m3u8",
                "https://fmp4.example.com/live-bvc/fmp4.m3u8",
                "https://ts.example.com/master.m3u8",
                "https://ts.example.com/live-bvc/ts.m3u8",
            ],
        )
        # FLV-first default selection when prefer_hls is false
        self.assertEqual(
            views_live._pick_live_url(flv_cands[0], hls_cands[0], prefer_hls=False),
            "https://flv.example.com/room.flv",
        )
        self.assertEqual(
            views_live._pick_live_url(flv_cands[0], hls_cands[0], prefer_hls=True),
            "https://fmp4.example.com/master.m3u8",
        )

    async def test_build_live_room_data_and_qn_retry_resolve_ts_hls_streams(self):
        from types import SimpleNamespace

        import miku.views.live as views_live
        from miku.api import live as bili_live

        fake_info_data = {
            "room_info": {
                "title": "TS HLS Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 10,
                "live_start_time": 0,
            },
            "anchor_info": {"base_info": {"uname": "Streamer", "face": ""}},
        }
        ts_default_payload = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_hls",
                        "format": [
                            {
                                "format_name": "ts",
                                "codec": [
                                    {
                                        "codec_name": "avc",
                                        "base_url": "/live-bvc/10000_ts.m3u8",
                                        "url_info": [{"host": "https://ts.example.com", "extra": "?q=10000"}],
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "g_qn_desc": [
                    {"qn": 10000, "desc": "Original"},
                    {"qn": 400, "desc": "BlueRay"},
                ],
            }
        }
        empty_qn400_payload = {"play_url": {"stream": []}}
        ts_qn400_payload = {
            "play_url": {
                "stream": [
                    {
                        "protocol_name": "http_hls",
                        "format": [
                            {
                                "format_name": "ts",
                                "codec": [
                                    {
                                        "codec_name": "avc",
                                        "base_url": "/live-bvc/400_ts.m3u8",
                                        "url_info": [{"host": "https://ts.example.com", "extra": "?q=400"}],
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        }

        calls = []

        async def fake_play_info(**kwargs):
            proto = kwargs.get("live_protocol")
            fmt = kwargs.get("live_format")
            qn = kwargs.get("live_qn")
            qn_val = getattr(qn, "value", None)
            calls.append((proto, fmt, qn_val))
            # Initial default call fails -> fallback to (HLS, LiveFormat.HLS) returns TS-only HLS
            if qn_val is None:
                if proto is None:
                    raise RuntimeError("default call failed")
                return ts_default_payload
            # Secondary QN 400: initial DEFAULT call returns empty, retry with (HLS, LiveFormat.HLS) returns TS HLS
            if proto is None:
                return empty_qn400_payload
            return ts_qn400_payload

        cached_writes = []

        async def fake_cache_quality(room_id, quality, url, default_url, *, live_format=None, **_kwargs):
            cached_writes.append((quality, url, live_format))

        with (
            patch.object(views_live, "appcred", SimpleNamespace(sessdata="sess")),
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.live.cache_set", new=AsyncMock()),
            patch("miku.views.live.asyncio.sleep", new=AsyncMock()),
            patch("miku.views.live._cache_live_quality", side_effect=fake_cache_quality),
            patch("miku.views.live._cache_live_default", new=AsyncMock()),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", side_effect=fake_play_info),
        ):
            payload = await views_live._build_live_room_data(4366432, "live:room:4366432:hls", prefer_hls=True)

        self.assertEqual(
            calls,
            [
                (None, None, None),
                (bili_live.LiveProtocol.HLS, bili_live.LiveFormat.HLS, None),
                (None, None, 400),
                (bili_live.LiveProtocol.HLS, bili_live.LiveFormat.HLS, 400),
            ],
        )
        self.assertEqual(payload["live_format"], "hls")
        self.assertEqual(
            payload["supported_src"],
            [
                {"quality": 10000, "new_description": "Original"},
                {"quality": 400, "new_description": "BlueRay"},
            ],
        )
        self.assertEqual(
            cached_writes,
            [
                (10000, "https://ts.example.com/live-bvc/10000_ts.m3u8?q=10000", "hls"),
                (400, "https://ts.example.com/live-bvc/400_ts.m3u8?q=400", "hls"),
            ],
        )

    async def test_live_stream_parsers_guard_non_dict_and_non_list_inputs(self):
        import miku.views.live as views_live

        self.assertEqual(views_live._extract_streams({"play_url": "bad", "playurl_info": "bad", "stream": "bad"}), [])
        self.assertEqual(views_live._extract_streams({"playurl_info": {"playurl": "bad"}}), [])
        self.assertEqual(views_live._extract_codec_ladder("not-a-dict"), ([], []))
        self.assertEqual(views_live._extract_codec_ladder({"codec": "not-a-list"}), ([], []))
        self.assertEqual(views_live._extract_codec_ladder({"codec": ["bad", None, 123]}), ([], []))

        malformed_play = {
            "play_url": {
                "stream": [
                    "not-a-dict",
                    {"protocol_name": "http_hls", "format": "not-a-list"},
                    {
                        "protocol_name": "http_hls",
                        "format": [
                            "not-a-dict",
                            {"format_name": "fmp4", "master_url": 12345, "codec": "bad"},
                            {"format_name": "fmp4", "master_url": "https://hls.example.com/ok.m3u8", "codec": []},
                        ],
                    },
                    {
                        "protocol_name": "http_stream",
                        "format": [
                            {
                                "format_name": "flv",
                                "codec": [
                                    "bad",
                                    {"codec_name": "avc", "url": "https://flv.example.com/ok.flv"},
                                ],
                            }
                        ],
                    },
                ]
            }
        }
        flv_cands, hls_cands = views_live._extract_live_candidates(malformed_play, cdn_route="auto")
        self.assertEqual(flv_cands, ["https://flv.example.com/ok.flv"])
        self.assertEqual(hls_cands, ["https://hls.example.com/ok.m3u8"])

        self.assertEqual(views_live._live_fetchable_qualities("not-a-list", 10000), [])
        self.assertEqual(
            views_live._live_fetchable_qualities(["bad", {"qn": 10000, "desc": "Original"}], 10000),
            [{"qn": 10000, "desc": "Original"}],
        )

        fake_info_data = {
            "room_info": {
                "title": "Malformed Room",
                "description": "Desc",
                "cover": "",
                "area_name": "Game",
                "online": 1,
                "live_start_time": 0,
            },
            "anchor_info": {"base_info": {"uname": "Streamer", "face": ""}},
        }
        malformed_room_play = {
            "play_url": "not-a-dict",
            "playurl_info": {"playurl": {"g_qn_desc": ["bad", None]}},
            "stream": [
                {
                    "protocol_name": "http_stream",
                    "format": [
                        {
                            "format_name": "flv",
                            "codec": [{"codec_name": "avc", "url": "https://flv.example.com/room.flv"}],
                        }
                    ],
                }
            ],
        }
        with (
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.live.cache_set", new=AsyncMock()),
            patch("miku.views.live._cache_live_quality", new=AsyncMock()),
            patch("miku.views.live._cache_live_default", new=AsyncMock()),
            patch("miku.api.live.LiveRoom.get_room_info", new=AsyncMock(return_value=fake_info_data)),
            patch("miku.api.live.LiveRoom.get_room_play_info_v2", new=AsyncMock(return_value=malformed_room_play)),
        ):
            payload = await views_live._build_live_room_data(777888, "live:room:777888:flv", prefer_hls=False)

        self.assertEqual(
            payload["supported_src"],
            [
                {"quality": 10000, "new_description": "Default"},
                {"quality": 0, "new_description": "Default"},
            ],
        )


class TestLiveRoomResponseValidation(unittest.IsolatedAsyncioTestCase):
    async def test_get_room_play_info_guards_non_dict_and_invalid_room_id(self):
        from miku.api.live import LiveRoom

        for raw_resp in (None, [], "bad", 42):
            with self.subTest(raw_resp=raw_resp):
                room = LiveRoom(12345)
                with patch("miku.api.live.Api.request", new=AsyncMock(return_value=raw_resp)):
                    res = await room.get_room_play_info()
                self.assertEqual(res, {})
                self.assertIsNone(room._real_id)

        for bad_room_id in (None, True, False, 0, -5, "12345"):
            with self.subTest(bad_room_id=bad_room_id):
                room = LiveRoom(12345)
                with patch("miku.api.live.Api.request", new=AsyncMock(return_value={"room_id": bad_room_id})):
                    res = await room.get_room_play_info()
                self.assertEqual(res, {"room_id": bad_room_id})
                self.assertIsNone(room._real_id)

        room = LiveRoom(12345)
        with patch("miku.api.live.Api.request", new=AsyncMock(return_value={"room_id": 987654})):
            res = await room.get_room_play_info()
        self.assertEqual(res, {"room_id": 987654})
        self.assertEqual(room._real_id, 987654)

    async def test_get_danmu_info_returns_empty_when_room_id_unresolved(self):
        from miku.api.live import LiveRoom

        for raw_resp in (None, [], "bad", {"room_id": True}):
            with self.subTest(raw_resp=raw_resp):
                room = LiveRoom(12345)
                req_mock = AsyncMock(return_value=raw_resp)
                with patch("miku.api.live.Api.request", new=req_mock):
                    conf = await room.get_danmu_info()
                self.assertEqual(conf, {})
                self.assertEqual(req_mock.await_count, 1)

    async def test_live_danmaku_connect_stops_early_when_room_id_unresolved(self):
        for raw_resp in (None, [], "bad", {"room_id": 0}):
            with self.subTest(raw_resp=raw_resp):
                ld = LiveDanmaku(12345)
                req_mock = AsyncMock(return_value=raw_resp)
                with patch("miku.api.live.Api.request", new=req_mock):
                    await ld.connect()
                self.assertIsNone(ld._real_id)
                self.assertEqual(ld.err_reason, "Invalid live room ID")
                self.assertEqual(req_mock.await_count, 1)


class TestLiveArea(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from miku.api import live_area

        live_area._webid_value = ""
        live_area._webid_expires = 0.0

    def tearDown(self):
        from miku.api import live_area

        live_area._webid_value = ""
        live_area._webid_expires = 0.0

    @staticmethod
    def _make_render_html(access_id: str, *, encoded: bool = True) -> str:
        from urllib.parse import quote

        payload = json.dumps({"access_id": access_id})
        body = quote(payload) if encoded else payload
        return f'<html><head><script id="__RENDER_DATA__" type="application/json">{body}</script></head></html>'

    @staticmethod
    def _make_window_render_html(
        access_id: str,
        *,
        trailing_js: str = "; setTimeout(function () {}, 0);",
        encoded: bool = False,
    ) -> str:
        from urllib.parse import quote

        payload = json.dumps({"access_id": access_id, "other": {"nested": [1, 2]}})
        body = json.dumps(quote(payload)) if encoded else payload
        return f"<html><head><script>window._render_data_ = {body}{trailing_js}</script></head></html>"

    @staticmethod
    def _make_html_resp(html: str, status_code: int = 200):
        resp = MagicMock()
        resp.status_code = status_code
        resp.text = html
        return resp

    async def test_parent_area_map_and_area_id_param_with_w_webid(self):
        from miku.api import live_area

        self.assertEqual(live_area._PARENT_AREA[9], 9)

        captured_calls: list[tuple[str, dict, bool]] = []

        async def fake_api_request(api_self, *args, **kwargs):
            captured_calls.append((api_self.url, dict(api_self.params), api_self.wbi))
            return {"list": [{"roomid": 3939}], "has_more": 1}

        html_resp = self._make_html_resp(self._make_render_html("webid-token-1"))
        raw_mock = AsyncMock(return_value=html_resp)

        with (
            patch.object(live_area, "get_bili_client", AsyncMock(return_value=MagicMock())),
            patch.object(live_area, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(live_area, "request_raw", raw_mock),
            patch.object(live_area.Api, "request", new=fake_api_request),
        ):
            res_parent = await live_area.get_list_by_area(area_id=9, page=2)
            res_sub = await live_area.get_list_by_area(area_id=13, page=1)

        self.assertEqual(res_parent, {"list": [{"roomid": 3939}], "has_more": 1})
        self.assertEqual(res_sub, {"list": [{"roomid": 3939}], "has_more": 1})
        self.assertEqual(raw_mock.await_count, 1)
        self.assertIn("buvid3=b3", raw_mock.await_args.kwargs["headers"]["Cookie"])

        self.assertEqual(len(captured_calls), 2)
        url_9, params_9, wbi_9 = captured_calls[0]
        self.assertEqual(url_9, live_area._SECOND_GET_LIST_URL)
        self.assertTrue(wbi_9)
        self.assertEqual(params_9["parent_area_id"], 9)
        self.assertEqual(params_9["area_id"], 0)
        self.assertEqual(params_9["page"], 2)
        self.assertEqual(params_9["w_webid"], "webid-token-1")

        _, params_13, _ = captured_calls[1]
        self.assertEqual(params_13["parent_area_id"], 3)
        self.assertEqual(params_13["area_id"], 13)
        self.assertEqual(params_13["w_webid"], "webid-token-1")

    async def test_w_webid_bootstrap_coalesces_concurrent_cold_misses(self):
        from miku.api import live_area

        started = asyncio.Event()
        release = asyncio.Event()
        bootstrap_calls = 0

        async def slow_request_raw(*args, **kwargs):
            nonlocal bootstrap_calls
            bootstrap_calls += 1
            started.set()
            await release.wait()
            return self._make_html_resp(self._make_render_html("shared-webid"))

        seen_webids: list[str] = []

        async def fake_api_request(api_self, *args, **kwargs):
            seen_webids.append(api_self.params.get("w_webid"))
            return {"list": [{"roomid": 1001}], "has_more": 1}

        with (
            patch.object(live_area, "get_bili_client", AsyncMock(return_value=MagicMock())),
            patch.object(live_area, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(live_area, "request_raw", side_effect=slow_request_raw),
            patch.object(live_area.Api, "request", new=fake_api_request),
        ):
            tasks = [asyncio.create_task(live_area.get_list_by_area(area_id=9, page=i)) for i in range(1, 6)]
            await started.wait()
            await asyncio.sleep(0.02)
            release.set()
            results = await asyncio.gather(*tasks)

        self.assertEqual(bootstrap_calls, 1)
        self.assertEqual(seen_webids, ["shared-webid"] * 5)
        self.assertEqual(len(results), 5)

    async def test_retry_once_with_refreshed_w_webid_on_352(self):
        from miku.api import live_area
        from miku.api.exceptions import ResponseCodeException

        live_area._webid_value = "stale-webid"
        live_area._webid_expires = 10**12

        seen_webids: list[str] = []

        async def fake_api_request(api_self, *args, **kwargs):
            seen_webids.append(api_self.params.get("w_webid"))
            if len(seen_webids) == 1:
                raise ResponseCodeException(-352, "risk control")
            return {"list": [{"roomid": 777}], "has_more": 1}

        raw_mock = AsyncMock(return_value=self._make_html_resp(self._make_render_html("fresh-webid")))

        with (
            patch.object(live_area, "get_bili_client", AsyncMock(return_value=MagicMock())),
            patch.object(live_area, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(live_area, "request_raw", raw_mock),
            patch.object(live_area.Api, "request", new=fake_api_request),
        ):
            res = await live_area.get_list_by_area(area_id=9, page=1)

        self.assertEqual(res, {"list": [{"roomid": 777}], "has_more": 1})
        self.assertEqual(seen_webids, ["stale-webid", "fresh-webid"])
        self.assertEqual(raw_mock.await_count, 1)
        self.assertEqual(live_area._webid_value, "fresh-webid")

    async def test_falls_back_to_more_rec_list_after_persistent_352(self):
        from miku.api import live_area
        from miku.api.exceptions import ResponseCodeException

        live_area._webid_value = "stale-webid"
        live_area._webid_expires = 10**12

        rec_rooms = [
            {
                "roomid": 3939,
                "title": "Fallback Live",
                "cover": "https://i0.hdslb.com/bfs/live/3939.jpg",
                "uname": "Miku",
                "uid": 39,
                "online": 999,
            }
        ]
        calls: list[tuple[str, dict]] = []

        async def fake_api_request(api_self, *args, **kwargs):
            calls.append((api_self.url, dict(api_self.params)))
            if api_self.url == live_area._SECOND_GET_LIST_URL:
                raise ResponseCodeException(-352, "risk control")
            return {"recommend_room_list": rec_rooms}

        raw_mock = AsyncMock(return_value=self._make_html_resp(self._make_render_html("fresh-webid")))

        with (
            patch.object(live_area, "get_bili_client", AsyncMock(return_value=MagicMock())),
            patch.object(live_area, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(live_area, "request_raw", raw_mock),
            patch.object(live_area.Api, "request", new=fake_api_request),
        ):
            res = await live_area.get_list_by_area(area_id=9, page=3)

        self.assertEqual(res, {"list": rec_rooms, "has_more": 1})
        self.assertEqual(
            [url for url, _ in calls],
            [live_area._SECOND_GET_LIST_URL, live_area._SECOND_GET_LIST_URL, live_area._FALLBACK_REC_LIST_URL],
        )
        self.assertEqual(calls[2][1], {"platform": "web", "page": 3})

    async def test_falls_back_directly_when_html_omits_render_data_or_access_id(self):
        from miku.api import live_area

        cases = [
            ("no render data", self._make_html_resp("<html><body>empty</body></html>")),
            (
                "missing access_id",
                self._make_html_resp('<html><script id="__RENDER_DATA__">{"foo":"bar"}</script></html>'),
            ),
            ("non-200 status", self._make_html_resp("", status_code=403)),
        ]
        for label, html_resp in cases:
            with self.subTest(case=label):
                live_area._webid_value = ""
                live_area._webid_expires = 0.0
                calls: list[tuple[str, dict]] = []

                async def fake_api_request(api_self, *args, _calls=calls, **kwargs):
                    _calls.append((api_self.url, dict(api_self.params)))
                    return {"recommend_room_list": []}

                raw_mock = AsyncMock(return_value=html_resp)
                with (
                    patch.object(live_area, "get_bili_client", AsyncMock(return_value=MagicMock())),
                    patch.object(live_area, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
                    patch.object(live_area, "request_raw", raw_mock),
                    patch.object(live_area.Api, "request", new=fake_api_request),
                ):
                    res = await live_area.get_list_by_area(area_id=9, page=1)

                self.assertEqual(res, {"list": [], "has_more": 0})
                self.assertEqual(raw_mock.await_count, 1)
                self.assertEqual([url for url, _ in calls], [live_area._FALLBACK_REC_LIST_URL])

    async def test_propagates_error_when_both_second_get_list_and_fallback_fail(self):
        from miku.api import live_area
        from miku.api.exceptions import NetworkException, ResponseCodeException

        live_area._webid_value = "cached-webid"
        live_area._webid_expires = 10**12

        async def fake_api_request(api_self, *args, **kwargs):
            if api_self.url == live_area._SECOND_GET_LIST_URL:
                raise ResponseCodeException(-352, "risk control")
            raise NetworkException(502, "fallback down")

        with (
            patch.object(live_area, "get_bili_client", AsyncMock(return_value=MagicMock())),
            patch.object(live_area, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(live_area, "request_raw", AsyncMock(side_effect=RuntimeError("bootstrap down"))),
            patch.object(live_area.Api, "request", new=fake_api_request),
        ):
            with self.assertRaises(NetworkException):
                await live_area.get_list_by_area(area_id=9, page=1)

    def test_extract_access_id_supports_window_render_data_and_legacy_script(self):
        from urllib.parse import quote

        from miku.api import live_area

        raw_encoded = quote(json.dumps({"access_id": "enc-raw-tok"}))
        cases = [
            ("window render data with setTimeout", self._make_window_render_html("jwt-tok"), "jwt-tok"),
            (
                "window render data compact with newline",
                '<script>window._render_data_={"access_id":"no-space-tok"}\nsetTimeout(fn, 100)</script>',
                "no-space-tok",
            ),
            (
                "window render data with semicolon and whitespace",
                '<script>;window._render_data_   =   {"access_id": "  trimmed-tok  "} ; setTimeout(fn, 0);</script>',
                "trimmed-tok",
            ),
            (
                "window render data quoted url-encoded json",
                self._make_window_render_html("enc-str-tok", encoded=True),
                "enc-str-tok",
            ),
            (
                "window render data raw url-encoded json",
                f"<script>window._render_data_ = {raw_encoded}; setTimeout(fn, 0);</script>",
                "enc-raw-tok",
            ),
            ("legacy render data url-encoded", self._make_render_html("legacy-enc", encoded=True), "legacy-enc"),
            ("legacy render data plain json", self._make_render_html("legacy-plain", encoded=False), "legacy-plain"),
            (
                "empty legacy script falls through to window render data",
                '<script id="__RENDER_DATA__"></script>' + self._make_window_render_html("fallthrough-tok"),
                "fallthrough-tok",
            ),
        ]
        for label, html, expected in cases:
            with self.subTest(case=label):
                self.assertEqual(live_area._extract_access_id(html), expected)

    def test_extract_access_id_rejects_malformed_and_invalid_payloads(self):
        from miku.api import live_area

        cases = [
            ("empty html", "<html><body>no scripts</body></html>"),
            ("malformed window render json", "<script>window._render_data_ = {broken; setTimeout(fn, 0);</script>"),
            ("malformed legacy json", '<script id="__RENDER_DATA__">{broken</script>'),
            ("window render list", "<script>window._render_data_ = [1, 2, 3]; setTimeout(fn, 0);</script>"),
            ("window render null", "<script>window._render_data_ = null; setTimeout(fn, 0);</script>"),
            ("window render plain string", '<script>window._render_data_ = "not-json"; setTimeout(fn, 0);</script>'),
            ("legacy list", '<script id="__RENDER_DATA__">[1, 2, 3]</script>'),
            ("empty access_id", '<script>window._render_data_ = {"access_id": ""}; setTimeout(fn, 0);</script>'),
            (
                "whitespace access_id",
                '<script>window._render_data_ = {"access_id": "   "}; setTimeout(fn, 0);</script>',
            ),
            (
                "non-string access_id",
                '<script>window._render_data_ = {"access_id": 12345}; setTimeout(fn, 0);</script>',
            ),
            ("truncated assignment at eof", "<script>window._render_data_ ="),
        ]
        for label, html in cases:
            with self.subTest(case=label):
                self.assertIsNone(live_area._extract_access_id(html))

    async def test_get_list_by_area_uses_window_render_data_and_caches_webid(self):
        from miku.api import live_area

        captured_calls: list[tuple[str, dict, bool]] = []

        async def fake_api_request(api_self, *args, **kwargs):
            captured_calls.append((api_self.url, dict(api_self.params), api_self.wbi))
            return {"list": [{"roomid": 9001}], "has_more": 1}

        html_resp = self._make_html_resp(self._make_window_render_html("window-webid-1"))
        raw_mock = AsyncMock(return_value=html_resp)

        with (
            patch.object(live_area, "get_bili_client", AsyncMock(return_value=MagicMock())),
            patch.object(live_area, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(live_area, "request_raw", raw_mock),
            patch.object(live_area.Api, "request", new=fake_api_request),
        ):
            res_p1 = await live_area.get_list_by_area(area_id=9, page=1)
            res_p2 = await live_area.get_list_by_area(area_id=9, page=2)

        self.assertEqual(res_p1, {"list": [{"roomid": 9001}], "has_more": 1})
        self.assertEqual(res_p2, {"list": [{"roomid": 9001}], "has_more": 1})
        self.assertEqual(raw_mock.await_count, 1)
        self.assertEqual(live_area._webid_value, "window-webid-1")
        self.assertEqual(len(captured_calls), 2)
        for idx, (url, params, wbi) in enumerate(captured_calls, start=1):
            self.assertEqual(url, live_area._SECOND_GET_LIST_URL)
            self.assertTrue(wbi)
            self.assertEqual(params["parent_area_id"], 9)
            self.assertEqual(params["area_id"], 0)
            self.assertEqual(params["page"], idx)
            self.assertEqual(params["w_webid"], "window-webid-1")


class LiveStreamBurstAndErrorStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_buffer_join_and_multi_tag_batch_keep_healthy_viewer_connected(self):
        from miku.media.live_manager import LiveStream

        stream = LiveStream("https://d1--cn-gotcha01.bilivideo.com/live-bvc/1.flv", {}, {})
        stream.flv_header = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"
        stream.metadata_tag = b"META"
        stream.video_seq_header = b"VSEQ"
        stream.audio_seq_header = b"ASEQ"
        for i in range(LiveStream.CHUNK_BUFFER_MAXLEN):
            stream.chunk_buffer.append(f"chunk-{i}".encode())

        q = stream.add_client("viewer-1")
        self.assertGreater(q.maxsize, LiveStream.CHUNK_BUFFER_MAXLEN + 4)
        self.assertEqual(q.qsize(), LiveStream.CHUNK_BUFFER_MAXLEN + 4)
        self.assertGreaterEqual(q.maxsize - q.qsize(), LiveStream.CLIENT_QUEUE_HEADROOM)

        batch_overflows: set[str] = set()
        for i in range(10):
            stream._broadcast_unit(f"live-{i}".encode(), overflowed_in_batch=batch_overflows)

        self.assertIn("viewer-1", stream.clients)
        self.assertEqual(stream._client_overflows.get("viewer-1", 0), 0)

        for i in range(LiveStream.CLIENT_QUEUE_HEADROOM + 20):
            stream._broadcast_unit(f"burst-{i}".encode(), overflowed_in_batch=batch_overflows)

        self.assertIn("viewer-1", stream.clients)
        self.assertEqual(stream._client_overflows.get("viewer-1", 0), 1)

        stalled_q = stream.clients["viewer-1"]
        while not stalled_q.full():
            stalled_q.put_nowait(b"fill")
        stream._broadcast_unit(b"overflow-2")
        self.assertIn("viewer-1", stream.clients)
        while not stalled_q.full():
            stalled_q.put_nowait(b"fill")
        stream._broadcast_unit(b"overflow-3")
        self.assertNotIn("viewer-1", stream.clients)
        drained = []
        while not stalled_q.empty():
            drained.append(stalled_q.get_nowait())
        self.assertIn(None, drained)

    async def test_live_manager_defers_header_ready_on_transient_502_and_recovers_with_200(self):
        from miku.media.live_manager import LiveStreamManager
        from miku.services.network import Network

        flv_header = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"
        flv_tag = b"\x12\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x0b"
        attempts = 0
        hold_open = asyncio.Event()
        orig_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await orig_sleep(0)

        class FakeResp:
            def __init__(self, status_code: int, chunks: list[bytes], keep_open: bool = False):
                self.status_code = status_code
                self.headers = {}
                self._chunks = chunks
                self._keep_open = keep_open

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def aiter_bytes(self, chunk_size=None):
                for c in self._chunks:
                    yield c
                if self._keep_open:
                    await hold_open.wait()

        class FakeClient:
            def stream(self, _method, _url, **_kwargs):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    return FakeResp(502, [])
                return FakeResp(200, [flv_header + flv_tag], keep_open=True)

        mgr = LiveStreamManager()
        url = "https://d1--cn-gotcha01.bilivideo.com/live-bvc/recover.flv"
        with (
            patch.object(Network, "get_media_async_client", AsyncMock(return_value=FakeClient())),
            patch("miku.media.live_manager.asyncio.sleep", side_effect=fast_sleep),
            patch(
                "miku.media.proxy._resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "d1--cn-gotcha01.bilivideo.com", ("1.2.3.4",))),
            ),
        ):
            stream, q = await mgr.subscribe(url, {}, {}, "c1")
            try:
                self.assertIsNotNone(q)
                self.assertEqual(stream.status_code, 200)
                first = await asyncio.wait_for(q.get(), timeout=2.0)
                self.assertTrue(first.startswith(b"FLV"))
            finally:
                stream.is_running = False
                hold_open.set()
                if stream.task:
                    stream.task.cancel()
                    await asyncio.gather(stream.task, return_exceptions=True)

    async def test_live_manager_and_proxy_reject_persistent_error_and_release_live_slot(self):
        import miku.media.proxy as media_proxy
        from miku.app import app
        from miku.media.live_manager import LiveStream, LiveStreamManager
        from miku.services.network import Network

        orig_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await orig_sleep(0)

        class ErrorResp:
            status_code = 403
            headers = {}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

        class ErrorClient:
            def stream(self, _method, _url, **_kwargs):
                return ErrorResp()

        mgr = LiveStreamManager()
        url = "https://d1--cn-gotcha01.bilivideo.com/live-bvc/forbidden.flv"
        with (
            patch.object(Network, "get_media_async_client", AsyncMock(return_value=ErrorClient())),
            patch("miku.media.live_manager.asyncio.sleep", side_effect=fast_sleep),
            patch(
                "miku.media.proxy._resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "d1--cn-gotcha01.bilivideo.com", ("1.2.3.4",))),
            ),
        ):
            stream, q = await mgr.subscribe(url, {}, {}, "c-err")
            self.assertIsNone(q)
            self.assertEqual(stream.status_code, 403)
            self.assertNotIn("c-err", stream.clients)

        err_stream = LiveStream(url, {}, {})
        err_stream.status_code = 502
        err_q = err_stream.add_client("c-proxy")
        released = False

        class FakeSlot:
            def release(self):
                nonlocal released
                released = True

        client = app.test_client()
        with (
            patch.object(media_proxy, "_safe_redis_mget", AsyncMock(return_value=[url.encode(), None, None, None])),
            patch.object(media_proxy.TicketManager, "attach_cdn_headers", AsyncMock()),
            patch.object(media_proxy, "live_stream_slots", MagicMock(try_acquire=MagicMock(return_value=FakeSlot()))),
            patch.object(
                media_proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "d1--cn-gotcha01.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(media_proxy.live_manager, "subscribe", AsyncMock(return_value=(err_stream, err_q))),
        ):
            resp = await client.get("/proxy/live/12345?format=flv&cid=c-proxy")
        self.assertEqual(resp.status_code, 502)
        self.assertNotEqual(resp.headers.get("Content-Type"), "video/x-flv")
        self.assertTrue(released)
        self.assertNotIn("c-proxy", err_stream.clients)

    async def test_proxy_streams_buffered_chunks_during_transient_upstream_error(self):
        import miku.media.proxy as media_proxy
        from miku.app import app
        from miku.media.live_manager import LiveStream

        url = "https://d1--cn-gotcha01.bilivideo.com/live-bvc/buffered-reconnect.flv"
        buffered_stream = LiveStream(url, {}, {})
        buffered_stream.status_code = 502
        buffered_stream.flv_header = b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00"
        buffered_stream.chunk_buffer.append(b"buffered-flv-tag")
        buffered_q = buffered_stream.add_client("c-buffered")
        buffered_q.put_nowait(None)

        released = False

        class FakeSlot:
            def release(self):
                nonlocal released
                released = True

        client = app.test_client()
        with (
            patch.object(media_proxy, "_safe_redis_mget", AsyncMock(return_value=[url.encode(), None, None, None])),
            patch.object(media_proxy.TicketManager, "attach_cdn_headers", AsyncMock()),
            patch.object(media_proxy, "live_stream_slots", MagicMock(try_acquire=MagicMock(return_value=FakeSlot()))),
            patch.object(
                media_proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "d1--cn-gotcha01.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(media_proxy.live_manager, "subscribe", AsyncMock(return_value=(buffered_stream, buffered_q))),
        ):
            resp = await client.get("/proxy/live/12345?format=flv&cid=c-buffered")
            body = await resp.get_data()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Content-Type"), "video/x-flv")
        self.assertIn(b"FLV", body)
        self.assertIn(b"buffered-flv-tag", body)
        self.assertTrue(released)
        self.assertNotIn("c-buffered", buffered_stream.clients)


if __name__ == "__main__":
    unittest.main()
