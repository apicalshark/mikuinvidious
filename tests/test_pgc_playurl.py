# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for canonical PGC v2 playurl parsing, Api transport, and quality selection."""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.api.client as bili_client
import miku.dash.fetch as dash_fetch
import miku.views.video as views_video
from fake_api import FakeApi
from miku.api.client import Api
from miku.api.credential import Credential
from miku.app import app
from miku.core.fingerprints import CURL_IMPERSONATE, get_web_api_headers


def _make_fake_response(payload: dict, status_code: int = 200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {}
    resp.json.return_value = payload
    return resp


class TestParsePgcPlayurl(unittest.TestCase):
    def test_parses_v2_nested_video_info_fields(self):
        v2_payload = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 80,
                    "accept_quality": [80, 64, 32],
                    "support_formats": [
                        {"quality": 80, "new_description": "1080P 高清", "display_desc": "1080P"},
                        {"quality": 64, "new_description": "720P 高清", "display_desc": "720P"},
                    ],
                    "dash": {
                        "video": [
                            {
                                "id": 80,
                                "bandwidth": 2500000,
                                "baseUrl": "https://cdn.example/v80.m4s",
                                "SegmentBase": {"indexRange": "900-2000"},
                            }
                        ],
                        "audio": [{"id": 30280, "baseUrl": "https://cdn.example/a.m4s"}],
                    },
                    "durl": [{"url": "https://cdn.example/prog.mp4"}],
                }
            },
        }
        parsed = dash_fetch._parse_pgc_playurl(v2_payload)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["code"], 0)
        self.assertEqual(parsed["quality"], 80)
        self.assertEqual(parsed["accept_quality"], [80, 64, 32])
        self.assertEqual(len(parsed["support_formats"]), 2)
        self.assertEqual(parsed["support_formats"][0]["quality"], 80)
        self.assertEqual(len(parsed["dash"]["video"]), 1)
        self.assertEqual(len(parsed["durl"]), 1)

    def test_parses_v1_top_level_result_fields(self):
        v1_payload = {
            "code": 0,
            "result": {
                "quality": 64,
                "accept_quality": [64, 32],
                "support_formats": [{"quality": 64, "new_description": "720P 高清"}],
                "dash": {"video": [{"id": 64, "baseUrl": "https://cdn.example/v64.m4s"}], "audio": []},
                "durl": [{"url": "https://cdn.example/v1.mp4"}],
            },
        }
        parsed = dash_fetch._parse_pgc_playurl(v1_payload)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["quality"], 64)
        self.assertEqual(parsed["accept_quality"], [64, 32])
        self.assertEqual(len(parsed["support_formats"]), 1)
        self.assertEqual(len(parsed["dash"]["video"]), 1)
        self.assertEqual(len(parsed["durl"]), 1)

    def test_prefers_video_info_over_top_level_when_both_present(self):
        hybrid = {
            "code": 0,
            "result": {
                "quality": 32,
                "accept_quality": [32],
                "support_formats": [{"quality": 32, "new_description": "480P"}],
                "video_info": {
                    "quality": 80,
                    "accept_quality": [80, 64],
                    "support_formats": [{"quality": 80, "new_description": "1080P"}],
                    "dash": {
                        "video": [{"id": 80, "SegmentBase": {"indexRange": "900-2000"}}],
                        "audio": [],
                    },
                },
            },
        }
        parsed = dash_fetch._parse_pgc_playurl(hybrid)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["quality"], 80)
        self.assertEqual(parsed["accept_quality"], [80, 64])
        self.assertEqual(parsed["support_formats"], [{"quality": 80, "new_description": "1080P"}])

    def test_returns_none_for_nonzero_code_or_non_dict(self):
        self.assertIsNone(dash_fetch._parse_pgc_playurl({"code": -10403, "message": "VIP only"}))
        self.assertIsNone(dash_fetch._parse_pgc_playurl(None))


class TestPgcPlayurlApiTransport(unittest.IsolatedAsyncioTestCase):
    async def test_api_attaches_device_req_json_for_pgc_player_urls(self):
        captured = {}

        async def fake_request(method, url, **kwargs):
            captured["url"] = url
            captured["headers"] = dict(kwargs.get("headers") or {})
            return _make_fake_response({"code": 0, "result": {}})

        session = MagicMock()
        session.request = AsyncMock(side_effect=fake_request)

        with (
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b3"})),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=session)),
        ):
            api = Api("https://api.bilibili.com/pgc/player/web/v2/playurl", "GET", verify=False)
            await api.request(raw=True)

        self.assertEqual(captured["url"], "https://api.bilibili.com/pgc/player/web/v2/playurl")
        self.assertEqual(captured["headers"].get("x-bili-device-req-json"), bili_client._DEVICE_REQ_JSON)
        for key, value in get_web_api_headers().items():
            self.assertEqual(captured["headers"].get(key), value)

    async def test_build_bili_session_enforces_impersonate_and_no_redirects(self):
        with patch.object(bili_client, "AsyncSession") as mock_session_cls:
            bili_client._build_bili_session(proxy=None, loop=None)
        mock_session_cls.assert_called_once()
        kwargs = mock_session_cls.call_args.kwargs
        self.assertEqual(kwargs["impersonate"], CURL_IMPERSONATE)
        self.assertFalse(kwargs["allow_redirects"])

    async def test_dash_pgc_fallback_anonymous_omits_html5_and_does_not_leak_inactive_cred(self):
        inactive_cred = Credential(sessdata="secret_sess", bili_jct="secret_jct")

        class _FakeVideo:
            def __init__(self, bvid=None, aid=None, credential=None):
                self.credential = credential

            def get_bvid(self):
                return "BV1xx411c7mD"

            def get_aid(self):
                return 170001

            async def get_dash_playurl(self, page_index=0, cid=None, **kwargs):
                return {"dash": None}

        captured = {}

        async def fake_request(method, url, **kwargs):
            captured["method"] = method
            captured["url"] = url
            captured["params"] = dict(kwargs.get("params") or {})
            captured["headers"] = dict(kwargs.get("headers") or {})
            return _make_fake_response(
                {
                    "code": 0,
                    "result": {
                        "video_info": {
                            "quality": 80,
                            "accept_quality": [80, 64],
                            "support_formats": [{"quality": 80, "new_description": "1080P 高清"}],
                            "dash": {
                                "video": [
                                    {
                                        "id": 80,
                                        "baseUrl": "https://cdn.example/v80.m4s",
                                        "SegmentBase": {"indexRange": "900-1800"},
                                    }
                                ],
                                "audio": [],
                            },
                        }
                    },
                }
            )

        session = MagicMock()
        session.request = AsyncMock(side_effect=fake_request)
        anon = {"buvid3": "anon_buvid3", "buvid4": "anon_buvid4", "bili_ticket": "blocked_ticket"}

        with (
            patch.object(dash_fetch.shared, "appcred", inactive_cred),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
            patch.object(dash_fetch.video, "Video", _FakeVideo),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value=anon)),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=session)),
        ):
            data = await dash_fetch._video_get_dash_for_qn_uncached("BV1xx411c7mD", 0, ep_id=453031, cid=555)

        self.assertEqual(captured["method"], "GET")
        self.assertEqual(captured["url"], "https://api.bilibili.com/pgc/player/web/v2/playurl")
        self.assertEqual(
            captured["params"],
            {"avid": 170001, "qn": 120, "fnval": 4048, "fourk": 1, "cid": 555, "ep_id": 453031},
        )
        self.assertNotIn("platform", captured["params"])
        self.assertNotIn("high_quality", captured["params"])
        self.assertEqual(captured["headers"].get("x-bili-device-req-json"), bili_client._DEVICE_REQ_JSON)
        cookie_hdr = captured["headers"].get("Cookie", "")
        self.assertIn("buvid3=anon_buvid3", cookie_hdr)
        self.assertIn("buvid4=anon_buvid4", cookie_hdr)
        self.assertNotIn("SESSDATA", cookie_hdr)
        self.assertNotIn("bili_ticket", cookie_hdr)
        self.assertEqual(data["quality"], 80)
        self.assertEqual(data["accept_quality"], [80, 64])
        self.assertEqual(len(data["support_formats"]), 1)

    async def test_dash_pgc_fallback_paywall_10403_returns_paywall_marker(self):
        class _FakeVideo:
            def __init__(self, bvid=None, aid=None, credential=None):
                pass

            def get_bvid(self):
                return "BV1xx411c7mD"

            def get_aid(self):
                return 170001

            async def get_dash_playurl(self, page_index=0, cid=None, **kwargs):
                return {"dash": None}

        async def fake_request(method, url, **kwargs):
            return _make_fake_response({"code": -10403, "message": "大会员专享限制"})

        session = MagicMock()
        session.request = AsyncMock(side_effect=fake_request)

        with (
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
            patch.object(dash_fetch.video, "Video", _FakeVideo),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=session)),
        ):
            data = await dash_fetch._video_get_dash_for_qn_uncached("BV1xx411c7mD", 0, ep_id=453031, cid=555)

        self.assertEqual(data, {"code": -10403, "message": "大会员专享限制", "paywall": True})

    async def test_fetch_single_durl_pgc_uses_v2_api_and_parses_v2_durl(self):
        fake_v = MagicMock()
        fake_v.credential = Credential(sessdata="sess_live", bili_jct="jct_live")
        fake_v.credential.get_cookies = MagicMock(
            return_value={
                "SESSDATA": "sess_live",
                "bili_jct": "jct_live",
                "bili_ticket": "should_be_stripped",
                "bili_ticket_expires": "99999",
            }
        )

        captured = {}

        async def fake_request(method, url, **kwargs):
            captured["url"] = url
            captured["params"] = dict(kwargs.get("params") or {})
            captured["headers"] = dict(kwargs.get("headers") or {})
            return _make_fake_response(
                {
                    "code": 0,
                    "result": {
                        "video_info": {
                            "quality": 64,
                            "accept_quality": [64, 32],
                            "support_formats": [{"quality": 64, "new_description": "720P 高清"}],
                            "durl": [{"url": "https://cdn.example/ep.mp4"}],
                        }
                    },
                }
            )

        session = MagicMock()
        session.request = AsyncMock(side_effect=fake_request)

        with (
            patch.object(dash_fetch, "is_cred_active", return_value=True),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=session)),
        ):
            parsed = await dash_fetch._fetch_single_durl_pgc(
                fake_v,
                {"avid": 170001, "cid": 555, "qn": 64, "platform": "html5", "high_quality": 1},
                ep_id=416234,
            )

        self.assertIsNotNone(parsed)
        self.assertEqual(captured["url"], "https://api.bilibili.com/pgc/player/web/v2/playurl")
        self.assertEqual(captured["params"]["ep_id"], 416234)
        self.assertEqual(captured["headers"].get("x-bili-device-req-json"), bili_client._DEVICE_REQ_JSON)
        cookie_hdr = captured["headers"].get("Cookie", "")
        self.assertIn("buvid3=anon_b3", cookie_hdr)
        self.assertIn("SESSDATA=sess_live", cookie_hdr)
        self.assertNotIn("bili_ticket", cookie_hdr)
        self.assertEqual(parsed["quality"], 64)
        self.assertEqual(parsed["durl"][0]["url"], "https://cdn.example/ep.mp4")

    async def test_video_player_partial_populates_supported_src_from_v2_pgc_payload(self):
        v2_parsed = dash_fetch._parse_pgc_playurl(
            {
                "code": 0,
                "result": {
                    "video_info": {
                        "quality": 80,
                        "accept_quality": [80, 64],
                        "support_formats": [
                            {"quality": 80, "new_description": "1080P 高清", "display_desc": "1080P"},
                            {"quality": 64, "new_description": "720P 高清", "display_desc": "720P"},
                            {"quality": 120, "new_description": "4K 超清", "display_desc": "4K"},
                        ],
                        "dash": {
                            "video": [
                                {
                                    "id": 80,
                                    "bandwidth": 3100000,
                                    "baseUrl": "https://cdn.example/v80.m4s",
                                    "SegmentBase": {"indexRange": "900-1800"},
                                },
                                {
                                    "id": 64,
                                    "bandwidth": 1600000,
                                    "baseUrl": "https://cdn.example/v64.m4s",
                                    "SegmentBase": {"indexRange": "900-1700"},
                                },
                            ],
                            "audio": [
                                {
                                    "id": 30280,
                                    "baseUrl": "https://cdn.example/a.m4s",
                                    "SegmentBase": {"indexRange": "800-1200"},
                                }
                            ],
                        },
                    }
                },
            }
        )

        rendered_ctx = {}

        async def fake_render(template, **ctx):
            rendered_ctx.update(ctx)
            return "ok"

        fake_redis = MagicMock()
        fake_redis.get = AsyncMock(return_value=None)
        fake_redis.setex = AsyncMock(return_value=True)

        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(return_value={"pic": "", "title": "PGC Title"})

        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_redis_until = 0.0
        self.addCleanup(dash_fetch._dash_mem.clear)
        self.addCleanup(dash_fetch._dash_pgc_ctx_mem.clear)
        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=v2_parsed)),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "render_template_with_theme", AsyncMock(side_effect=fake_render)),
        ):
            async with app.test_request_context("/api/component/player/BV1xx411c7mD/0"):
                resp = await views_video.api_component_player("BV1xx411c7mD", 0)

        self.assertEqual(resp, "ok")
        self.assertTrue(rendered_ctx["is_dash"])
        self.assertEqual(
            rendered_ctx["supported_src"],
            [
                {"quality": 80, "new_description": "1080P 高清", "bandwidth": 3100000},
                {"quality": 64, "new_description": "720P 高清", "bandwidth": 1600000},
            ],
        )

    async def test_api_component_player_and_timeline_accept_av_id(self):
        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(return_value={"pic": "", "title": "AV Title"})
        fake_video.get_pages = AsyncMock(return_value=[{"cid": 12345}])
        fake_video.get_cid = AsyncMock(return_value=12345)
        fake_video.get_pbp = AsyncMock(return_value={})
        fake_video.get_videoshot = AsyncMock(return_value={})
        fake_video.get_view_points = AsyncMock(return_value=[])
        fake_video.get_player_info = AsyncMock(return_value={})

        with (
            patch.object(views_video.video, "make_video", return_value=fake_video) as mock_make_video,
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", AsyncMock()),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value={})),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="ok")) as mock_render,
        ):
            async with app.test_request_context("/api/component/player/av170001/0?audio_only=1&ato=1"):
                player_resp = await views_video.api_component_player("av170001", 0)
            async with app.test_request_context("/api/component/timeline/av170001/0"):
                timeline_resp = await views_video.api_component_timeline("av170001", 0)

        self.assertEqual(player_resp, "ok")
        self.assertEqual(timeline_resp.status_code, 200)
        self.assertEqual(mock_make_video.call_count, 2)
        for call in mock_make_video.call_args_list:
            self.assertEqual(call.args[0], "av170001")
        self.assertTrue(mock_render.call_args.kwargs.get("ato"))
        self.assertTrue(mock_render.call_args.kwargs.get("is_audio"))

    async def test_api_component_timeline_singleflight_and_av2bv_normalization(self):
        import asyncio

        from miku.api.bvid import av2bv

        bvid = av2bv(170001)
        gate = asyncio.Event()
        cid_calls = 0

        async def slow_get_cid(page_index=0):
            nonlocal cid_calls
            cid_calls += 1
            await gate.wait()
            return 99999

        fake_video = MagicMock()
        fake_video.get_cid = slow_get_cid
        fake_video.get_videoshot = AsyncMock(return_value={})
        fake_video.get_view_points = AsyncMock(return_value=[{"content": "Intro", "from": 0, "to": 10}])

        cache_keys_seen = []

        async def fake_cache_get(key, ttl):
            cache_keys_seen.append(key)
            return None

        cache_set_mock = AsyncMock()

        async def call_timeline(vid):
            async with app.test_request_context(f"/api/component/timeline/{vid}/0"):
                return await views_video.api_component_timeline(vid, 0)

        with (
            patch.object(views_video.video, "make_video", return_value=fake_video),
            patch.object(views_video, "cache_get", side_effect=fake_cache_get),
            patch.object(views_video, "cache_set", cache_set_mock),
        ):
            t1 = asyncio.create_task(call_timeline("av170001"))
            t2 = asyncio.create_task(call_timeline(bvid))
            await asyncio.sleep(0.02)
            gate.set()
            r1, r2 = await asyncio.gather(t1, t2)

        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(cid_calls, 1)
        self.assertEqual(
            cache_keys_seen,
            [f"video:timeline:{bvid}:0", f"video:timeline:{bvid}:0", f"video:data:{bvid}:0"],
        )
        self.assertEqual(cache_set_mock.call_args.args[0], f"video:timeline:{bvid}:0")

    async def test_video_get_info_coalesces_concurrent_and_cancels_on_lone_timeout_retry(self):
        import asyncio

        from miku.api.video import Video

        v = Video(bvid="BV1xx411c7mD")
        calls = 0
        cancelled_first = False
        first_started = asyncio.Event()
        release_second = asyncio.Event()

        async def fake_fetch_info(*, bili_locale=None):
            nonlocal calls, cancelled_first
            calls += 1
            attempt = calls
            try:
                if attempt == 1:
                    first_started.set()
                    await asyncio.sleep(10)
                await release_second.wait()
                return {"title": f"attempt-{attempt}"}
            except asyncio.CancelledError:
                if attempt == 1:
                    cancelled_first = True
                raise
            finally:
                if v._info_task is asyncio.current_task():
                    v._info_task = None

        with patch.object(v, "_fetch_info", side_effect=fake_fetch_info):
            # 1. Lone caller times out -> cancels stalled attempt 1 and clears _info_task
            with self.assertRaises(TimeoutError):
                async with asyncio.timeout(0.05):
                    await v.get_info()
            await asyncio.sleep(0.02)
            self.assertTrue(cancelled_first)
            self.assertIsNone(v._info_task)

            # 2. Retry starts a fresh attempt 2, and two concurrent callers coalesce onto it
            t1 = asyncio.create_task(v.get_info())
            t2 = asyncio.create_task(v.get_info())
            await asyncio.sleep(0.02)
            release_second.set()
            r1, r2 = await asyncio.gather(t1, t2)

        self.assertEqual(calls, 2)
        self.assertEqual(r1, {"title": "attempt-2"})
        self.assertEqual(r2, {"title": "attempt-2"})


class TestCachedVideoMetadataInDashHelpers(unittest.IsolatedAsyncioTestCase):
    async def test_cold_dash_fetch_issues_single_wbi_view_and_extracts_ep_id(self):
        from miku.api import video as bili_video

        view_calls = 0
        saved_ctx = {}

        async def handle_api(api):
            nonlocal view_calls
            if "wbi/view" in api.url:
                view_calls += 1
                return {
                    "bvid": "BV17x411w7KC",
                    "pages": [{"page": 1, "cid": 4242}],
                    "redirect_url": "https://www.bilibili.com/bangumi/play/ep453031",
                }
            raise AssertionError(f"Unexpected UGC API URL when ep_id is known: {api.url}")

        async def fake_pgc_playurl(params, credential=None):
            return {
                "code": 0,
                "result": {
                    "video_info": {
                        "dash": {"video": [{"id": 80, "SegmentBase": {"indexRange": "0-10"}}], "audio": []},
                        "durl": [],
                        "support_formats": [{"quality": 80}],
                        "quality": 80,
                        "accept_quality": [80],
                    }
                },
            }

        async def fake_save_ctx(bvid, idx, *, ep_id=None, cid=None):
            saved_ctx.update({"bvid": bvid, "idx": idx, "ep_id": ep_id, "cid": cid})

        v = bili_video.Video(bvid="BV17x411w7KC")
        with (
            patch.object(bili_video, "Api", FakeApi.factory(handler=handle_api)),
            patch.object(dash_fetch, "_fetch_pgc_playurl", AsyncMock(side_effect=fake_pgc_playurl)) as mock_pgc,
            patch.object(dash_fetch, "_save_dash_pgc_context", side_effect=fake_save_ctx),
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            data = await dash_fetch.video_get_dash_for_qn(v, 0)

        self.assertEqual(view_calls, 1)
        mock_pgc.assert_awaited_once()
        self.assertEqual(data["quality"], 80)
        self.assertEqual(saved_ctx, {"bvid": "BV17x411w7KC", "idx": 0, "ep_id": "453031", "cid": 4242})

    async def test_preloaded_video_dash_fetch_issues_zero_wbi_view_requests(self):
        from miku.api import video as bili_video

        view_calls = 0
        saved_ctx = {}

        async def handle_api(api):
            nonlocal view_calls
            if "wbi/view" in api.url:
                view_calls += 1
                raise AssertionError("wbi/view must not be called when Video._info is already loaded")
            raise AssertionError(f"Unexpected UGC API URL when ep_id is known: {api.url}")

        async def fake_pgc_playurl(params, credential=None):
            return {
                "code": 0,
                "result": {
                    "video_info": {
                        "dash": {"video": [{"id": 80, "SegmentBase": {"indexRange": "0-10"}}], "audio": []},
                        "durl": [],
                        "support_formats": [{"quality": 80}],
                        "quality": 80,
                        "accept_quality": [80],
                    }
                },
            }

        async def fake_save_ctx(bvid, idx, *, ep_id=None, cid=None):
            saved_ctx.update({"bvid": bvid, "idx": idx, "ep_id": ep_id, "cid": cid})

        v = bili_video.Video(bvid="BV17x411w7KC")
        v._info = {
            "bvid": "BV17x411w7KC",
            "pages": [{"page": 1, "cid": 7788}],
            "redirect_url": "https://www.bilibili.com/bangumi/play/ep998877",
        }
        with (
            patch.object(bili_video, "Api", FakeApi.factory(handler=handle_api)),
            patch.object(dash_fetch, "_fetch_pgc_playurl", AsyncMock(side_effect=fake_pgc_playurl)) as mock_pgc,
            patch.object(dash_fetch, "_save_dash_pgc_context", side_effect=fake_save_ctx),
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            data = await dash_fetch.video_get_dash_for_qn(v, 0)

        self.assertEqual(view_calls, 0)
        mock_pgc.assert_awaited_once()
        self.assertEqual(data["quality"], 80)
        self.assertEqual(saved_ctx, {"bvid": "BV17x411w7KC", "idx": 0, "ep_id": "998877", "cid": 7788})

    async def test_ep_id_routes_to_pgc_first_and_falls_back_to_ugc_only_on_non_paywall_failure(self):
        from miku.api import video as bili_video

        v = bili_video.Video(bvid="BV17x411w7KC")
        v.get_dash_playurl = AsyncMock(
            return_value={
                "code": 0,
                "dash": {"video": [{"id": 64, "SegmentBase": {"indexRange": "0-10"}}], "audio": []},
                "durl": [],
                "support_formats": [{"quality": 64}],
                "quality": 64,
                "accept_quality": [64],
            }
        )
        pgc_mock = AsyncMock(return_value={"code": -404, "message": "not found"})

        with (
            patch.object(dash_fetch, "_fetch_pgc_playurl", pgc_mock),
            patch.object(dash_fetch, "_save_dash_pgc_context", AsyncMock()),
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            data = await dash_fetch._video_get_dash_for_qn_uncached(v, 0, ep_id=453031, cid=555)

        pgc_mock.assert_awaited_once()
        v.get_dash_playurl.assert_awaited_once()
        self.assertEqual(data["quality"], 64)

    async def test_ep_id_paywall_short_circuits_without_calling_ugc(self):
        from miku.api import video as bili_video

        v = bili_video.Video(bvid="BV17x411w7KC")
        v.get_dash_playurl = AsyncMock(side_effect=AssertionError("must not call UGC on PGC paywall"))
        pgc_mock = AsyncMock(return_value={"code": -10403, "message": "VIP only"})

        with (
            patch.object(dash_fetch, "_fetch_pgc_playurl", pgc_mock),
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            data = await dash_fetch._video_get_dash_for_qn_uncached(v, 0, ep_id=453031, cid=555)

        pgc_mock.assert_awaited_once()
        v.get_dash_playurl.assert_not_called()
        self.assertTrue(data.get("paywall"))
        self.assertEqual(data.get("code"), -10403)

    async def test_ep_id_480p_capped_pgc_upgrades_to_higher_quality_ugc(self):
        from miku.api import video as bili_video

        v = bili_video.Video(bvid="BV17x411w7KC")
        v.get_dash_playurl = AsyncMock(
            return_value={
                "code": 0,
                "dash": {
                    "video": [
                        {"id": 80, "SegmentBase": {"indexRange": "0-10"}},
                        {"id": 64, "SegmentBase": {"indexRange": "0-10"}},
                    ],
                    "audio": [{"id": 30280, "SegmentBase": {"indexRange": "0-10"}}],
                },
                "durl": [],
                "support_formats": [
                    {"quality": 80, "new_description": "1080P 高清"},
                    {"quality": 64, "new_description": "720P 高清"},
                ],
                "quality": 80,
                "accept_quality": [80, 64],
            }
        )
        pgc_480p = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 32,
                    "accept_quality": [32, 16],
                    "support_formats": [{"quality": 32, "new_description": "480P 清晰"}],
                    "dash": {
                        "video": [
                            {"id": 32, "SegmentBase": {"indexRange": "0-10"}},
                            {"id": 16, "SegmentBase": {"indexRange": "0-10"}},
                        ],
                        "audio": [{"id": 30280, "SegmentBase": {"indexRange": "0-10"}}],
                    },
                }
            },
        }
        pgc_mock = AsyncMock(return_value=pgc_480p)

        with (
            patch.object(dash_fetch, "_fetch_pgc_playurl", pgc_mock),
            patch.object(dash_fetch, "_save_dash_pgc_context", AsyncMock()),
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            data = await dash_fetch._video_get_dash_for_qn_uncached(v, 0, ep_id=14754, cid=555)

        pgc_mock.assert_awaited_once()
        v.get_dash_playurl.assert_awaited_once()
        self.assertEqual(data["quality"], 80)
        self.assertEqual(dash_fetch._max_dash_video_qn(data), 80)

    async def test_ep_id_480p_capped_pgc_keeps_pgc_when_ugc_fails_or_not_higher(self):
        from miku.api import video as bili_video
        from miku.api.exceptions import ResponseCodeException

        pgc_480p = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 32,
                    "accept_quality": [32, 16],
                    "support_formats": [{"quality": 32, "new_description": "480P 清晰"}],
                    "dash": {
                        "video": [{"id": 32, "SegmentBase": {"indexRange": "0-10"}}],
                        "audio": [{"id": 30280, "SegmentBase": {"indexRange": "0-10"}}],
                    },
                }
            },
        }

        v_fail = bili_video.Video(bvid="BV17x411w7KC")
        v_fail.get_dash_playurl = AsyncMock(side_effect=ResponseCodeException(-404, "not found"))
        pgc_mock_fail = AsyncMock(return_value=pgc_480p)

        with (
            patch.object(dash_fetch, "_fetch_pgc_playurl", pgc_mock_fail),
            patch.object(dash_fetch, "_save_dash_pgc_context", AsyncMock()),
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            data_fail = await dash_fetch._video_get_dash_for_qn_uncached(v_fail, 0, ep_id=14754, cid=555)

        pgc_mock_fail.assert_awaited_once()
        v_fail.get_dash_playurl.assert_awaited_once()
        self.assertEqual(data_fail["quality"], 32)
        self.assertEqual(data_fail["support_formats"], [{"quality": 32, "new_description": "480P 清晰"}])

        v_same = bili_video.Video(bvid="BV17x411w7KC")
        v_same.get_dash_playurl = AsyncMock(
            return_value={
                "code": 0,
                "dash": {
                    "video": [{"id": 32, "SegmentBase": {"indexRange": "0-10"}}],
                    "audio": [],
                },
                "durl": [],
                "support_formats": [{"quality": 32, "new_description": "UGC 480P"}],
                "quality": 32,
                "accept_quality": [32],
            }
        )
        pgc_mock_same = AsyncMock(return_value=pgc_480p)

        with (
            patch.object(dash_fetch, "_fetch_pgc_playurl", pgc_mock_same),
            patch.object(dash_fetch, "_save_dash_pgc_context", AsyncMock()),
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            data_same = await dash_fetch._video_get_dash_for_qn_uncached(v_same, 0, ep_id=14754, cid=555)

        pgc_mock_same.assert_awaited_once()
        v_same.get_dash_playurl.assert_awaited_once()
        self.assertEqual(data_same["support_formats"], [{"quality": 32, "new_description": "480P 清晰"}])

    async def test_ep_id_high_quality_pgc_short_circuits_without_calling_ugc(self):
        from miku.api import video as bili_video

        v = bili_video.Video(bvid="BV17x411w7KC")
        v.get_dash_playurl = AsyncMock(side_effect=AssertionError("must not call UGC when PGC already exceeds 480p"))
        pgc_1080p = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 80,
                    "accept_quality": [80, 64, 32],
                    "support_formats": [{"quality": 80, "new_description": "1080P 高清"}],
                    "dash": {
                        "video": [{"id": 80, "SegmentBase": {"indexRange": "0-10"}}],
                        "audio": [{"id": 30280, "SegmentBase": {"indexRange": "0-10"}}],
                    },
                }
            },
        }
        pgc_mock = AsyncMock(return_value=pgc_1080p)

        with (
            patch.object(dash_fetch, "_fetch_pgc_playurl", pgc_mock),
            patch.object(dash_fetch, "_save_dash_pgc_context", AsyncMock()),
            patch.object(dash_fetch.shared, "appcred", None),
            patch.object(dash_fetch, "is_cred_active", return_value=False),
        ):
            data = await dash_fetch._video_get_dash_for_qn_uncached(v, 0, ep_id=14754, cid=555)

        pgc_mock.assert_awaited_once()
        v.get_dash_playurl.assert_not_called()
        self.assertEqual(data["quality"], 80)

    def test_max_dash_video_qn_handles_missing_and_malformed_inputs(self):
        self.assertEqual(dash_fetch._max_dash_video_qn(None), 0)
        self.assertEqual(dash_fetch._max_dash_video_qn({}), 0)
        self.assertEqual(dash_fetch._max_dash_video_qn({"dash": None}), 0)
        self.assertEqual(dash_fetch._max_dash_video_qn({"dash": "invalid"}), 0)
        self.assertEqual(dash_fetch._max_dash_video_qn({"dash": {"video": None}}), 0)
        self.assertEqual(dash_fetch._max_dash_video_qn({"dash": {"video": "invalid"}}), 0)
        self.assertEqual(
            dash_fetch._max_dash_video_qn(
                {
                    "dash": {
                        "video": [
                            None,
                            "bad",
                            {"id": 80},
                            {"id": 80, "SegmentBase": "bad"},
                            {"id": 80, "SegmentBase": {}},
                            {"id": "not-an-int", "SegmentBase": {"indexRange": "0-10"}},
                            {"id": True, "SegmentBase": {"indexRange": "0-10"}},
                            {"id": 32, "SegmentBase": {"indexRange": "0-10"}},
                            {"id": "64", "SegmentBase": {"indexRange": "0-10"}},
                        ]
                    }
                }
            ),
            64,
        )

    async def test_fetch_single_durl_routes_ep_id_to_pgc_first_without_double_pgc_retry(self):
        from miku.api.exceptions import ResponseCodeException

        fake_v = MagicMock()
        fake_v.credential = None
        fake_v.get_aid.return_value = 170001

        pgc_hit = {"code": 0, "quality": 64, "durl": [{"url": "https://cdn.example/pgc64.mp4"}]}
        with (
            patch.object(dash_fetch, "_fetch_single_durl_pgc", AsyncMock(return_value=pgc_hit)) as mock_pgc,
            patch("miku.api.client.Api", side_effect=AssertionError("must not call UGC when PGC succeeds")),
        ):
            res = await dash_fetch._fetch_single_durl(fake_v, 0, 64, ep_id=453031, cid=555)
        self.assertEqual(res, pgc_hit)
        mock_pgc.assert_awaited_once()

        async def raise_404(_api):
            raise ResponseCodeException(-404, "not found")

        with (
            patch.object(dash_fetch, "_fetch_single_durl_pgc", AsyncMock(return_value=None)) as mock_pgc_miss,
            patch("miku.api.client.Api", FakeApi.factory(handler=raise_404)),
        ):
            res_miss = await dash_fetch._fetch_single_durl(fake_v, 0, 64, ep_id=453031, cid=555)
        self.assertIsNone(res_miss)
        mock_pgc_miss.assert_awaited_once()

    async def test_fetch_single_durl_pgc_reuses_cached_info_and_extracts_ep_id(self):
        from miku.api import video as bili_video

        view_calls = 0
        captured = {}

        async def fail_view(_api):
            nonlocal view_calls
            view_calls += 1
            raise AssertionError("wbi/view must not be called when Video._info is already loaded")

        async def fake_pgc_playurl(params, credential=None):
            captured["params"] = dict(params)
            return {
                "code": 0,
                "result": {
                    "video_info": {
                        "quality": 64,
                        "accept_quality": [64],
                        "support_formats": [{"quality": 64}],
                        "durl": [{"url": "https://cdn.example/ep.mp4"}],
                    }
                },
            }

        v = bili_video.Video(bvid="BV17x411w7KC")
        v._info = {"redirect_url": "https://www.bilibili.com/bangumi/play/ep416234"}

        with (
            patch.object(bili_video, "Api", FakeApi.factory(handler=fail_view)),
            patch.object(dash_fetch, "_fetch_pgc_playurl", side_effect=fake_pgc_playurl),
        ):
            parsed = await dash_fetch._fetch_single_durl_pgc(v, {"avid": 170001, "cid": 555, "qn": 64})

        self.assertEqual(view_calls, 0)
        self.assertIsNotNone(parsed)
        self.assertEqual(captured["params"]["ep_id"], "416234")
        self.assertEqual(parsed["durl"][0]["url"], "https://cdn.example/ep.mp4")

    async def test_extract_ep_id_falls_back_to_get_info_for_minimal_doubles(self):
        from types import SimpleNamespace

        from miku.dash.common import _extract_ep_id

        ns_double = SimpleNamespace(
            get_info=AsyncMock(return_value={"redirect_url": "https://www.bilibili.com/bangumi/play/ep112233"})
        )
        self.assertEqual(await _extract_ep_id(ns_double), "112233")
        ns_double.get_info.assert_awaited_once()

        mock_double = MagicMock()
        mock_double.get_info = AsyncMock(
            return_value={"redirect_url": "https://www.bilibili.com/bangumi/play/ep445566"}
        )
        self.assertEqual(await _extract_ep_id(mock_double), "445566")
        mock_double.get_info.assert_awaited_once()

    async def test_extract_ep_id_and_durl_pgc_prefer_get_info_cached_over_get_info(self):
        from types import SimpleNamespace

        from miku.dash.common import _extract_ep_id

        double = SimpleNamespace(
            credential=None,
            get_info_cached=AsyncMock(return_value={"redirect_url": "https://www.bilibili.com/bangumi/play/ep777888"}),
            get_info=AsyncMock(side_effect=AssertionError("must use get_info_cached instead of get_info")),
        )

        self.assertEqual(await _extract_ep_id(double), "777888")
        double.get_info_cached.assert_awaited_once()
        double.get_info.assert_not_awaited()

        captured = {}

        async def fake_pgc_playurl(params, credential=None):
            captured["params"] = dict(params)
            return {"code": 0, "result": {"durl": [{"url": "https://cdn.example/ep.mp4"}]}}

        with patch.object(dash_fetch, "_fetch_pgc_playurl", side_effect=fake_pgc_playurl):
            parsed = await dash_fetch._fetch_single_durl_pgc(double, {"avid": 170001, "cid": 555, "qn": 64})

        self.assertIsNotNone(parsed)
        self.assertEqual(captured["params"]["ep_id"], "777888")
        self.assertEqual(double.get_info_cached.await_count, 2)
        double.get_info.assert_not_awaited()

    async def test_unplayable_code_zero_pgc_falls_back_to_ugc_and_skips_pgc_context(self):
        unplayable_pgc = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 80,
                    "support_formats": [{"quality": 80, "new_description": "1080P"}],
                    "dash": {"video": [{"id": 80}], "audio": []},
                    "durl": [],
                    "durls": [],
                }
            },
        }
        self.assertIsNone(dash_fetch._parse_pgc_playurl(unplayable_pgc))

        valid_ugc = {
            "code": 0,
            "dash": {
                "video": [{"id": 80, "SegmentBase": {"indexRange": "900-2000"}}],
                "audio": [],
            },
            "durl": [],
            "support_formats": [{"quality": 80, "new_description": "1080P"}],
            "quality": 80,
            "accept_quality": [80],
        }

        class _FakeVideo:
            def get_bvid(self):
                return "BV1xx411c7mD"

            def get_aid(self):
                return 170001

            async def get_dash_playurl(self, page_index=0, cid=None, qn=120):
                return valid_ugc

        save_ctx = AsyncMock()
        with (
            patch.object(dash_fetch, "_make_video", return_value=_FakeVideo()),
            patch.object(dash_fetch, "_fetch_pgc_playurl", AsyncMock(return_value=unplayable_pgc)),
            patch.object(dash_fetch, "_save_dash_pgc_context", save_ctx),
        ):
            res = await dash_fetch._video_get_dash_for_qn_uncached("BV1xx411c7mD", 0, ep_id=12345, cid=555)

        self.assertEqual(res["code"], 0)
        self.assertTrue(dash_fetch.has_valid_dash_tracks(res))
        save_ctx.assert_awaited_once()

        # When UGC is also unplayable, _save_dash_pgc_context must NOT be called at all
        save_ctx.reset_mock()

        class _UnplayableUgcVideo(_FakeVideo):
            async def get_dash_playurl(self, page_index=0, cid=None, qn=120):
                return {"code": 0, "dash": {}, "durl": []}

        with (
            patch.object(dash_fetch, "_make_video", return_value=_UnplayableUgcVideo()),
            patch.object(dash_fetch, "_fetch_pgc_playurl", AsyncMock(return_value=unplayable_pgc)),
            patch.object(dash_fetch, "_save_dash_pgc_context", save_ctx),
        ):
            res_fail = await dash_fetch._video_get_dash_for_qn_uncached("BV1xx411c7mD", 0, ep_id=12345, cid=555)

        self.assertNotEqual(res_fail.get("code"), 0)
        save_ctx.assert_not_awaited()

    async def test_unplayable_ugc_with_support_formats_only_falls_back_to_pgc(self):
        unplayable_ugc = {
            "code": 0,
            "dash": {"video": [{"id": 80}], "audio": []},
            "durl": [],
            "support_formats": [{"quality": 80, "new_description": "1080P"}],
        }
        playable_pgc = {
            "code": 0,
            "result": {
                "video_info": {
                    "quality": 64,
                    "durl": [{"url": "https://cdn.example/pgc64.mp4"}],
                }
            },
        }

        class _FakeVideo:
            def get_bvid(self):
                return "BV1xx411c7mD"

            def get_aid(self):
                return 170001

            async def get_dash_playurl(self, page_index=0, cid=None, qn=120):
                return unplayable_ugc

        with (
            patch.object(dash_fetch, "_make_video", return_value=_FakeVideo()),
            patch.object(dash_fetch, "_fetch_pgc_playurl", AsyncMock(return_value=playable_pgc)),
        ):
            res = await dash_fetch._video_get_dash_for_qn_uncached("BV1xx411c7mD", 0, ep_id=None, cid=555)

        self.assertEqual(res["code"], 0)
        self.assertEqual(res["durl"][0]["url"], "https://cdn.example/pgc64.mp4")


if __name__ == "__main__":
    unittest.main()
