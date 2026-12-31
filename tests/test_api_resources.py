# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import struct
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
from fake_api import FakeApi
from miku.api import bangumi, comment, live, user, video
from miku.api.exceptions import ArgsException, ResponseCodeException


class TestApiInputValidation(unittest.IsolatedAsyncioTestCase):
    def test_video_and_make_video_validation(self):
        v1 = video.make_video("BV17x411w7KC")
        self.assertEqual(v1.get_aid(), 170001)
        v2 = video.make_video("av170001")
        self.assertEqual(v2.get_bvid(), "BV17x411w7KC")
        v2_upper = video.make_video("AV170001")
        self.assertEqual(v2_upper.get_bvid(), "BV17x411w7KC")
        v3 = video.make_video("170001")
        self.assertEqual(v3.get_bvid(), "BV17x411w7KC")

        for bad_bvid in (None, 123, "BV17x411w7KC\n", "BVshort", "BV0000000000"):
            with self.subTest(bad_bvid=bad_bvid):
                with self.assertRaises(ArgsException):
                    video.Video(bvid=bad_bvid)

        for bad_aid in (True, False, 1.5, 0, -5, "1_000", "abc", "av", "AV", "av0", "1" + "0" * 20, 1 << 51):
            with self.subTest(bad_aid=bad_aid):
                with self.assertRaises(ArgsException):
                    video.Video(aid=bad_aid)

        for bad_vid in ("", "invalid", "av", "AV", "av0", 123, True, False, None):
            with self.subTest(bad_vid=bad_vid):
                with self.assertRaises(ArgsException):
                    video.make_video(bad_vid)

        v_state = video.Video(aid=170001)
        with self.assertRaises(ArgsException):
            v_state.set_bvid("BVshort")
        self.assertEqual(v_state.get_aid(), 170001)
        self.assertEqual(v_state.get_bvid(), "BV17x411w7KC")
        with self.assertRaises(ArgsException):
            v_state.set_aid(1 << 51)
        self.assertEqual(v_state.get_aid(), 170001)
        self.assertEqual(v_state.get_bvid(), "BV17x411w7KC")

    async def test_video_cid_index_and_comment_and_user_validation(self):
        v = video.Video(bvid="BV17x411w7KC")
        for bad_idx in (True, False, -1, 1.5, "0"):
            with self.subTest(bad_idx=bad_idx):
                with self.assertRaises(ArgsException):
                    await v.get_cid(bad_idx)

        for bad_uid in (True, False, 1.5, 0, -1, "abc", "1_000", "²"):
            with self.subTest(bad_uid=bad_uid):
                with self.assertRaises(ArgsException):
                    user.User(uid=bad_uid)

        u = user.User(uid="12345")
        self.assertEqual(u.uid, 12345)
        for bad_page in (True, False, 1.5):
            with self.subTest(bad_page=bad_page):
                with self.assertRaises(ArgsException):
                    await u.get_videos(pn=bad_page)
                with self.assertRaises(ArgsException):
                    await u.get_videos(ps=bad_page)
                with self.assertRaises(ArgsException):
                    await u.get_articles(pn=bad_page)
                with self.assertRaises(ArgsException):
                    await u.get_articles(ps=bad_page)

        for bad_oid in (True, False, 1.5, 0, -1, "abc", "1_000"):
            with self.subTest(bad_oid=bad_oid):
                with self.assertRaises(ArgsException):
                    await comment.get_comments(bad_oid, comment.CommentResourceType.VIDEO)

        for bad_pi in (True, False, 0, -1, 1.5, "1"):
            with self.subTest(bad_pi=bad_pi):
                with self.assertRaises(ArgsException):
                    await comment.get_comments(170001, comment.CommentResourceType.VIDEO, page_index=bad_pi)
                with self.assertRaises(ArgsException):
                    await comment.get_sub_comments(170001, 999, page_index=bad_pi)

    def test_bangumi_id_validation(self):
        with self.assertRaises(ArgsException):
            bangumi.Bangumi()
        for kw in (
            {"ssid": True},
            {"ssid": 0},
            {"ssid": -1},
            {"ssid": 1.5},
            {"ssid": "abc"},
            {"media_id": False},
            {"epid": "1_0"},
        ):
            with self.subTest(kw=kw):
                with self.assertRaises(ArgsException):
                    bangumi.Bangumi(**kw)


class TestVideoGaiaRetry(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        video.reset_risk_cooldowns()
        self.addCleanup(video.reset_risk_cooldowns)

    async def test_request_playurl_retries_on_minus_352(self):
        fake_api = FakeApi.factory(
            responses=[
                ResponseCodeException(-352, "risk control"),
                {"dash": {"video": []}},
            ]
        )

        v = video.Video(bvid="BV17x411w7KC")
        with (
            patch.object(video, "Api", fake_api),
            patch.object(video, "rotate_anonymous_cookies", AsyncMock()),
        ):
            res = await v._request_playurl(
                {"url": "https://api.bilibili.com/x/player/wbi/playurl", "method": "GET", "wbi": True},
                {"bvid": "BV17x411w7KC", "cid": 123},
                "test_playurl",
            )

        calls = [call.params for call in fake_api.calls]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["gaia_source"], "pre-load")
        self.assertEqual(calls[1]["isGaiaAvoided"], "true")
        self.assertEqual(calls[1]["try_look"], 1)
        self.assertEqual(res, {"dash": {"video": []}})

    async def test_request_playurl_skips_duplicate_avoidance_retry_when_already_avoided(self):
        fake_api = FakeApi.factory(
            responses=[
                {"v_voucher": "voucher_1"},
            ]
        )
        v = video.Video(bvid="BV17x411w7KC")
        with (
            patch.object(video, "Api", fake_api),
            patch.object(video, "rotate_anonymous_cookies", AsyncMock()),
        ):
            res = await v._request_playurl(
                {"url": "https://api.bilibili.com/x/player/wbi/playurl", "method": "GET", "wbi": True},
                {"bvid": "BV17x411w7KC", "cid": 123, "isGaiaAvoided": "true"},
                "get_dash_playurl",
            )
        self.assertEqual(len(fake_api.calls), 1)
        self.assertEqual(res, {"v_voucher": "voucher_1"})

    async def test_player_v2_risk_cooldown_bypasses_primary_and_scopes_credentials(self):
        fake_api = FakeApi.factory(
            responses=[
                # 1st anon call: primary -352 -> avoidance succeeds
                ResponseCodeException(-352, "risk"),
                {"view_points": [{"from": 0}]},
                # 2nd anon call: cooldown active -> skips primary, calls avoidance directly
                {"view_points": [{"from": 10}]},
                # 3rd auth call: separate credential scope -> tries primary first
                {"subtitle": {"subtitles": [{"lan": "en"}]}},
            ]
        )
        v_anon = video.Video(bvid="BV17x411w7KC")
        v_auth = video.Video(bvid="BV17x411w7KC", credential=video.Credential(sessdata="sess_1"))

        with (
            patch.object(video, "Api", fake_api),
            patch.object(video, "rotate_anonymous_cookies", AsyncMock()),
        ):
            res1 = await v_anon.get_player_v2(cid=123, use_credential=False)
            res2 = await v_anon.get_player_v2(cid=123, use_credential=False)
            res3 = await v_auth.get_player_v2(cid=123, use_credential=True)

        self.assertEqual(res1, {"view_points": [{"from": 0}]})
        self.assertEqual(res2, {"view_points": [{"from": 10}]})
        self.assertEqual(res3, {"subtitle": {"subtitles": [{"lan": "en"}]}})
        self.assertEqual(len(fake_api.calls), 4)
        self.assertEqual(fake_api.calls[0].params["isGaiaAvoided"], "false")
        self.assertEqual(fake_api.calls[1].params["isGaiaAvoided"], "true")
        self.assertEqual(fake_api.calls[2].params["isGaiaAvoided"], "true")
        self.assertEqual(fake_api.calls[3].params["isGaiaAvoided"], "false")


class TestUserDegradedAndBangumiResolve(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        user.reset_risk_cooldowns()
        self.addCleanup(user.reset_risk_cooldowns)

    async def test_user_degraded_does_not_clobber_across_surfaces(self):
        def fake_api_factory(url, **kwargs):
            inst = MagicMock()

            def update_params(**params):
                async def run():
                    if "acc/info" in url:
                        raise ResponseCodeException(-352, "risk")
                    if "/card" in url:
                        return {"card": {"mid": "123", "name": "Miku"}}
                    if "arc/search" in url:
                        return {"list": {"vlist": []}}
                    if "recArchivesByKeywords" in url:
                        return {
                            "archives": [{"aid": 170001, "bvid": "BV17x411w7KC", "title": "Song"}],
                            "page": {"total": 1},
                        }
                    raise AssertionError(f"Unexpected URL: {url}")

                inst.result = run()
                return inst

            inst.update_params = update_params
            return inst

        u = user.User(uid=123)
        with patch.object(user, "Api", side_effect=fake_api_factory):
            info, videos = await asyncio.gather(u.get_user_info(), u.get_videos())

        self.assertEqual(info["name"], "Miku")
        self.assertEqual(len(videos["list"]["vlist"]), 1)
        self.assertTrue(u._info_degraded)
        self.assertFalse(u._videos_degraded)
        self.assertTrue(u._degraded)

    async def test_bangumi_resolve_epid_and_media_id(self):
        seen_calls: list[tuple[str, dict]] = []

        def fake_api_factory(url, **kwargs):
            inst = MagicMock()

            def update_params(**params):
                seen_calls.append((url, dict(params)))

                async def run():
                    if url == bangumi.API["info"]["meta"]["url"]:
                        return {"media": {"media_id": 2822, "season_id": 4455}}
                    if url == bangumi.API["info"]["collective_info"]["url"]:
                        return {"season_id": 4455, "media_id": 2822, "title": "Show"}
                    if url == bangumi.API["info"]["episodes_list"]["url"]:
                        return {"main_section": {"episodes": [{"id": 7788}]}}
                    raise AssertionError(f"Unexpected URL: {url}")

                inst.result = run()
                return inst

            inst.update_params = update_params
            return inst

        with patch.object(bangumi, "Api", side_effect=fake_api_factory):
            b_ep = bangumi.Bangumi(epid=7788)
            eps = await b_ep.get_episode_list()
            self.assertEqual(b_ep.ssid, 4455)
            self.assertEqual(b_ep.media_id, 2822)
            self.assertEqual(eps["main_section"]["episodes"][0]["id"], 7788)

            b_md = bangumi.Bangumi(media_id=2822)
            await b_md._resolve()
            self.assertEqual(b_md.ssid, 4455)

        self.assertEqual(seen_calls[0][1], {"ep_id": 7788})
        self.assertEqual(seen_calls[2][1], {"media_id": 2822})
        self.assertEqual(seen_calls[3][1], {"season_id": 4455})


class TestLiveDanmakuHardening(unittest.IsolatedAsyncioTestCase):
    async def test_reuse_connector_session_retries_and_timeouts(self):
        connectors: list[MagicMock] = []
        sessions: list[MagicMock] = []
        ws_calls: list[tuple[str, object]] = []

        def make_connector(*args, **kwargs):
            c = MagicMock()
            c.close = AsyncMock()
            connectors.append(c)
            return c

        def make_session(*args, **kwargs):
            s = MagicMock()
            s.close = AsyncMock()

            async def ws_connect(uri, **kw):
                ws_calls.append((uri, kw.get("timeout")))
                if len(ws_calls) < 3:
                    raise OSError("connect refused")
                ws = MagicMock()
                ws.closed = False
                ws.send_bytes = AsyncMock()
                ws.close = AsyncMock()
                ws.receive = AsyncMock(return_value=MagicMock(type=aiohttp.WSMsgType.CLOSE))
                return ws

            s.ws_connect = ws_connect
            sessions.append(s)
            return s

        fake_room = MagicMock()
        fake_room.get_room_id = AsyncMock(return_value=999)
        fake_room.get_danmu_info = AsyncMock(
            return_value={
                "token": "tok",
                "host_list": [
                    {"host": "h1.example.com", "wss_port": 443},
                    {"host": "h2.example.com", "wss_port": 443},
                ],
            }
        )

        dm = live.LiveDanmaku(123, max_retry=1, retry_after=0.01)
        with (
            patch.object(live, "LiveRoom", return_value=fake_room),
            patch.object(live, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
            patch("aiohttp.TCPConnector", side_effect=make_connector),
            patch("aiohttp.ClientSession", side_effect=make_session),
        ):
            await dm.connect()

        self.assertEqual(len(connectors), 1)
        self.assertEqual(len(sessions), 1)
        # Round 1: h1 + h2 fail; Round 2: h1 succeeds.
        self.assertEqual(len(ws_calls), 3)
        self.assertIsInstance(ws_calls[0][1], aiohttp.ClientWSTimeout)
        connectors[0].close.assert_awaited_once()
        sessions[0].close.assert_awaited_once()

    async def test_heartbeat_closes_ws_on_timeout(self):
        dm = live.LiveDanmaku(123)
        ws = MagicMock()
        ws.closed = False
        ws.send_bytes = AsyncMock(side_effect=TimeoutError("send timed out"))
        ws.close = AsyncMock()
        dm._ws = ws

        await dm._heartbeat()
        ws.close.assert_awaited_once()

    async def test_dispatch_logs_sync_and_async_exceptions(self):
        dm = live.LiveDanmaku(123)

        @dm.on("TEST")
        def sync_bad(event):
            raise RuntimeError("sync boom")

        @dm.on("TEST")
        async def async_bad(event):
            raise RuntimeError("async boom")

        with self.assertLogs(dm.logger, level="ERROR") as cm:
            dm.dispatch("TEST", {})
            await asyncio.sleep(0.02)

        joined = "\n".join(cm.output)
        self.assertIn("sync boom", joined)
        self.assertIn("async boom", joined)
        self.assertEqual(len(dm._tasks), 0)

    def test_unpack_bad_verify_json(self):
        dm = live.LiveDanmaku(123)
        bad_payload = b"{not-json"
        packet = (
            struct.pack(">IHHII", 16 + len(bad_payload), 16, 0, dm.DATAPACK_TYPE_VERIFY_SUCCESS_RESPONSE, 1)
            + bad_payload
        )
        unpacked = dm._unpack(packet)
        self.assertEqual(len(unpacked), 1)
        self.assertIsNone(unpacked[0]["data"])

    async def test_connect_uses_global_proxy_and_normalizes_socks5h(self):
        proxy_calls: list[tuple[str, dict]] = []

        def make_proxy_connector(url, **kwargs):
            proxy_calls.append((url, kwargs))
            c = MagicMock()
            c.close = AsyncMock()
            return c

        def make_session(*args, **kwargs):
            self.assertIs(kwargs.get("trust_env"), False)
            s = MagicMock()
            s.close = AsyncMock()

            async def ws_connect(uri, **kw):
                ws = MagicMock()
                ws.closed = False
                ws.send_bytes = AsyncMock()
                ws.close = AsyncMock()
                ws.receive = AsyncMock(return_value=MagicMock(type=aiohttp.WSMsgType.CLOSE))
                return ws

            s.ws_connect = ws_connect
            return s

        fake_room = MagicMock()
        fake_room.get_room_id = AsyncMock(return_value=999)
        fake_room.get_danmu_info = AsyncMock(
            return_value={
                "token": "tok",
                "host_list": [{"host": "h1.example.com", "wss_port": 443}],
            }
        )

        prev_proxy = live.request_settings.get_proxy()
        try:
            with patch.object(live, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})):
                live.request_settings.set_proxy("socks5://microwarp:1080")
                dm = live.LiveDanmaku(123)
                with (
                    patch.object(live, "LiveRoom", return_value=fake_room),
                    patch.object(live.ProxyConnector, "from_url", side_effect=make_proxy_connector),
                    patch("aiohttp.ClientSession", side_effect=make_session),
                ):
                    await dm.connect()

                live.request_settings.set_proxy("socks5h://microwarp:1080")
                dm_h = live.LiveDanmaku(123)
                with (
                    patch.object(live, "LiveRoom", return_value=fake_room),
                    patch.object(live.ProxyConnector, "from_url", side_effect=make_proxy_connector),
                    patch("aiohttp.ClientSession", side_effect=make_session),
                ):
                    await dm_h.connect()

                dm_cred = live.LiveDanmaku(123, credential=live.Credential(proxy="http://cred-proxy:8080"))
                with (
                    patch.object(live, "LiveRoom", return_value=fake_room),
                    patch.object(live.ProxyConnector, "from_url", side_effect=make_proxy_connector),
                    patch("aiohttp.ClientSession", side_effect=make_session),
                ):
                    await dm_cred.connect()

                for raw_proxy in (
                    "socks5://microwarp",
                    "socks5://microwarp:9050",
                    "socks5h://user:pass@microwarp",
                    "socks5://[::1]",
                    "socks4://microwarp",
                    "socks4a://uid@microwarp:9050",
                ):
                    live.request_settings.set_proxy(raw_proxy)
                    dm_case = live.LiveDanmaku(123)
                    with (
                        patch.object(live, "LiveRoom", return_value=fake_room),
                        patch.object(live.ProxyConnector, "from_url", side_effect=make_proxy_connector),
                        patch("aiohttp.ClientSession", side_effect=make_session),
                    ):
                        await dm_case.connect()
        finally:
            live.request_settings.set_proxy(prev_proxy)

        self.assertEqual(
            proxy_calls,
            [
                ("socks5://microwarp:1080", {"rdns": True, "limit": 10}),
                ("socks5://microwarp:1080", {"rdns": True, "limit": 10}),
                ("http://cred-proxy:8080", {"limit": 10}),
                ("socks5://microwarp:1080", {"rdns": True, "limit": 10}),
                ("socks5://microwarp:9050", {"rdns": True, "limit": 10}),
                ("socks5://user:pass@microwarp:1080", {"rdns": True, "limit": 10}),
                ("socks5://[::1]:1080", {"rdns": True, "limit": 10}),
                ("socks4://microwarp:1080", {"rdns": True, "limit": 10}),
                ("socks4://uid@microwarp:9050", {"rdns": True, "limit": 10}),
            ],
        )
        self.assertEqual(live._normalize_live_proxy_url("socks4://microwarp"), ("socks4://microwarp:1080", True))
        self.assertEqual(live._normalize_live_proxy_url("socks4a://microwarp:9050"), ("socks4://microwarp:9050", True))

    async def test_connect_anonymous_by_default_and_opt_in_credential(self):
        import json

        cred = live.Credential(
            sessdata="op_sess",
            dedeuserid="123456",
            buvid3="op_buvid3",
            proxy="http://cred-proxy:8080",
        )
        sent_packets: list[bytes] = []
        proxy_urls: list[str | None] = []

        def make_connector(proxy_url):
            proxy_urls.append(proxy_url)
            c = MagicMock()
            c.close = AsyncMock()
            return c

        def make_session(*args, **kwargs):
            s = MagicMock()
            s.close = AsyncMock()

            async def ws_connect(uri, **kw):
                ws = MagicMock()
                ws.closed = False

                async def send_bytes(payload):
                    sent_packets.append(payload)

                ws.send_bytes = send_bytes
                ws.close = AsyncMock()
                ws.receive = AsyncMock(return_value=MagicMock(type=aiohttp.WSMsgType.CLOSE))
                return ws

            s.ws_connect = ws_connect
            return s

        fake_room = MagicMock()
        fake_room.get_room_id = AsyncMock(return_value=999)
        fake_room.get_danmu_info = AsyncMock(
            return_value={
                "token": "tok_ws",
                "host_list": [{"host": "h1.example.com", "wss_port": 443}],
            }
        )

        # 1. Default use_credential=False sends uid=0 and anonymous buvid3 while keeping credential.proxy
        dm_anon = live.LiveDanmaku(123, credential=cred)
        with (
            patch.object(live, "LiveRoom", return_value=fake_room),
            patch.object(live, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_buvid3"})),
            patch.object(live, "_build_live_connector", side_effect=make_connector),
            patch("aiohttp.ClientSession", side_effect=make_session),
        ):
            await dm_anon.connect()

        fake_room.get_danmu_info.assert_awaited_with(use_credential=False)
        anon_verify = json.loads(sent_packets[0][16:].decode("utf-8"))
        self.assertEqual(anon_verify["uid"], 0)
        self.assertEqual(anon_verify["buvid"], "anon_buvid3")
        self.assertEqual(proxy_urls[-1], "http://cred-proxy:8080")

        # 2. Anonymous cookie fetch error falls back cleanly to empty buvid
        sent_packets.clear()
        dm_err = live.LiveDanmaku(123, credential=cred)
        with (
            patch.object(live, "LiveRoom", return_value=fake_room),
            patch.object(live, "_get_anonymous_cookies", AsyncMock(side_effect=RuntimeError("spi down"))),
            patch.object(live, "_build_live_connector", side_effect=make_connector),
            patch("aiohttp.ClientSession", side_effect=make_session),
        ):
            await dm_err.connect()
        err_verify = json.loads(sent_packets[0][16:].decode("utf-8"))
        self.assertEqual(err_verify["uid"], 0)
        self.assertEqual(err_verify["buvid"], "")

        # 3. Opt-in use_credential=True forwards credential identity
        sent_packets.clear()
        dm_auth = live.LiveDanmaku(123, credential=cred, use_credential=True)
        with (
            patch.object(live, "LiveRoom", return_value=fake_room),
            patch.object(live, "_build_live_connector", side_effect=make_connector),
            patch("aiohttp.ClientSession", side_effect=make_session),
        ):
            await dm_auth.connect()
        fake_room.get_danmu_info.assert_awaited_with(use_credential=True)
        auth_verify = json.loads(sent_packets[0][16:].decode("utf-8"))
        self.assertEqual(auth_verify["uid"], 123456)
        self.assertEqual(auth_verify["buvid"], "op_buvid3")

    async def test_live_room_get_danmu_info_use_credential_flag(self):
        captured: list[bool] = []

        async def handle_api(api_inst):
            captured.append(api_inst.kwargs.get("use_credential"))
            return {"token": "t", "host_list": []}

        room = live.LiveRoom(123, credential=live.Credential(sessdata="s"), real_room_id=999)
        with patch.object(live, "Api", FakeApi.factory(handler=handle_api)):
            await room.get_danmu_info()
            await room.get_danmu_info(use_credential=True)
        self.assertEqual(captured, [False, True])


class TestVideoInfoCoalescing(unittest.IsolatedAsyncioTestCase):
    async def test_get_info_and_get_tags_coalesce_in_flight_wbi_view(self):
        view_calls = 0
        tag_calls: list[dict] = []
        started = asyncio.Event()
        release = asyncio.Event()

        async def handle_api(api):
            nonlocal view_calls
            if "wbi/view" in api.url:
                view_calls += 1
                started.set()
                await release.wait()
                return {
                    "bvid": "BV17x411w7KC",
                    "title": "Test",
                    "pages": [{"page": 1, "part": "P1", "cid": 4242}],
                }
            if "detail/tag" in api.url:
                tag_calls.append(dict(api.params))
                return [{"tag_name": "miku"}]
            raise AssertionError(f"Unexpected URL: {api.url}")

        v = video.Video(bvid="BV17x411w7KC")
        with patch.object(video, "Api", FakeApi.factory(handler=handle_api)):
            info_task = asyncio.create_task(v.get_info())
            tags_task = asyncio.create_task(v.get_tags(0))
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.sleep(0)
            release.set()
            info, tags = await asyncio.wait_for(asyncio.gather(info_task, tags_task), timeout=2.0)

        self.assertEqual(view_calls, 1)
        self.assertEqual(info["bvid"], "BV17x411w7KC")
        self.assertEqual(tags, [{"tag_name": "miku"}])
        self.assertEqual(len(tag_calls), 1)
        self.assertEqual(tag_calls[0]["cid"], 4242)

    async def test_get_info_shields_from_caller_timeout_and_clears_task_on_failure(self):
        view_calls = 0
        started = asyncio.Event()
        release = asyncio.Event()

        async def shield_handler(_api):
            nonlocal view_calls
            view_calls += 1
            started.set()
            await release.wait()
            return {"bvid": "BV17x411w7KC", "pages": [{"page": 1, "cid": 777}]}

        v = video.Video(bvid="BV17x411w7KC")
        with patch.object(video, "Api", FakeApi.factory(handler=shield_handler)):
            info_task = asyncio.create_task(v.get_info())
            await asyncio.wait_for(started.wait(), timeout=2.0)
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(v.get_tags(0), timeout=0.01)
            release.set()
            info = await asyncio.wait_for(info_task, timeout=2.0)

        self.assertEqual(view_calls, 1)
        self.assertEqual(info["bvid"], "BV17x411w7KC")
        self.assertIsNone(v._info_task)

        fail_then_succeed = FakeApi.factory(
            responses=[
                RuntimeError("transient error"),
                {"bvid": "BV17x411w7KC", "title": "Recovered"},
            ]
        )

        v_retry = video.Video(bvid="BV17x411w7KC")
        with patch.object(video, "Api", fail_then_succeed):
            with self.assertRaises(RuntimeError):
                await v_retry.get_info()
            self.assertIsNone(v_retry._info_task)
            recovered = await v_retry.get_info()

        self.assertEqual(len(fail_then_succeed.calls), 2)
        self.assertEqual(recovered["title"], "Recovered")

    async def test_get_info_cached_reuses_loaded_info_without_altering_get_info(self):
        view_calls = 0

        async def counting_handler(_api):
            nonlocal view_calls
            view_calls += 1
            return {
                "bvid": "BV17x411w7KC",
                "title": f"call-{view_calls}",
                "pages": [{"page": 1, "cid": 4242}],
            }

        v = video.Video(bvid="BV17x411w7KC")
        with patch.object(video, "Api", FakeApi.factory(handler=counting_handler)):
            first = await v.get_info_cached()
            second = await v.get_info_cached()
            fresh = await v.get_info()

        self.assertEqual(view_calls, 2)
        self.assertEqual(first["title"], "call-1")
        self.assertIs(second, first)
        self.assertEqual(fresh["title"], "call-2")

    async def test_video_get_info_and_cache_isolate_locales_and_coalesce_normalized_variants(self):
        import json

        en_started = asyncio.Event()
        ja_started = asyncio.Event()
        release = asyncio.Event()
        calls: list[str | None] = []

        async def locale_handler(api):
            raw_loc = api.params.get("x-bili-locale-json")
            lang = json.loads(raw_loc)["c_locale"]["language"] if raw_loc else None
            calls.append(lang)
            if lang == "en":
                en_started.set()
            elif lang == "ja":
                ja_started.set()
            await release.wait()
            return {"bvid": "BV17x411w7KC", "title": f"title-{lang or 'default'}", "pages": [{"cid": 1}]}

        v = video.Video(bvid="BV17x411w7KC")
        with patch.object(video, "Api", FakeApi.factory(handler=locale_handler)):
            t_en_1 = asyncio.create_task(v.get_info(bili_locale="en"))
            t_en_2 = asyncio.create_task(v.get_info(bili_locale="EN"))
            t_ja = asyncio.create_task(v.get_info(bili_locale="ja"))
            await asyncio.wait_for(asyncio.gather(en_started.wait(), ja_started.wait()), timeout=2.0)
            release.set()
            r_en_1, r_en_2, r_ja = await asyncio.gather(t_en_1, t_en_2, t_ja)

            self.assertEqual(r_en_1["title"], "title-en")
            self.assertEqual(r_en_2["title"], "title-en")
            self.assertEqual(r_ja["title"], "title-ja")
            self.assertEqual(sorted(calls), ["en", "ja"])

            cached_en = await v.get_info_cached(bili_locale="EN")
            cached_ja = await v.get_info_cached(bili_locale="ja")
            self.assertIs(cached_en, r_en_1)
            self.assertIs(cached_ja, r_ja)
            self.assertEqual(len(calls), 2)

            cached_default = await v.get_info_cached()
            self.assertEqual(cached_default["title"], "title-default")
            self.assertEqual(len(calls), 3)

        en_cancel_started = asyncio.Event()
        ja_keep_started = asyncio.Event()
        ja_keep_release = asyncio.Event()

        async def cancel_handler(api):
            raw_loc = api.params.get("x-bili-locale-json")
            lang = json.loads(raw_loc)["c_locale"]["language"] if raw_loc else None
            if lang == "en":
                en_cancel_started.set()
                await asyncio.sleep(10)
            elif lang == "ja":
                ja_keep_started.set()
                await ja_keep_release.wait()
            return {"bvid": "BV17x411w7KC", "title": f"title-{lang}"}

        v2 = video.Video(bvid="BV17x411w7KC")
        with patch.object(video, "Api", FakeApi.factory(handler=cancel_handler)):
            en_task = asyncio.create_task(v2.get_info(bili_locale="en"))
            ja_task = asyncio.create_task(v2.get_info(bili_locale="ja"))
            await asyncio.wait_for(asyncio.gather(en_cancel_started.wait(), ja_keep_started.wait()), timeout=2.0)
            en_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await en_task
            ja_keep_release.set()
            ja_res = await asyncio.wait_for(ja_task, timeout=2.0)
            self.assertEqual(ja_res["title"], "title-ja")

    async def test_get_cid_by_index_rejects_malformed_info_pages_and_cid(self):
        bad_infos = [
            "not-a-dict",
            None,
            {"pages": "not-a-list"},
            {"pages": []},
            {"pages": ["not-a-dict"]},
            {"pages": [{}]},
            {"pages": [{"cid": None}]},
            {"pages": [{"cid": True}]},
            {"pages": [{"cid": False}]},
            {"pages": [{"cid": 0}]},
            {"pages": [{"cid": -7}]},
            {"pages": [{"cid": "not-digits"}]},
        ]
        for bad_info in bad_infos:
            with self.subTest(bad_info=bad_info):
                v = video.Video(bvid="BV17x411w7KC")
                with patch.object(v, "get_info_cached", AsyncMock(return_value=bad_info)):
                    with self.assertRaises(ArgsException):
                        await v.get_cid(0)

        v_ok = video.Video(bvid="BV17x411w7KC")
        with patch.object(v_ok, "get_info_cached", AsyncMock(return_value={"pages": [{"cid": "12345"}]})):
            self.assertEqual(await v_ok.get_cid(0), 12345)

    def test_constructors_reject_unexpected_keyword_arguments(self):
        with self.assertRaises(TypeError):
            live.LiveDanmaku(12345, debug=True)
        with self.assertRaises(TypeError):
            live.LiveDanmaku(12345, unknown_option=1)
        with self.assertRaises(TypeError):
            bangumi.Bangumi(ssid=12345, unknown_option=1)


if __name__ == "__main__":
    unittest.main()
