# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for user space, article reader, and pagination routes."""

import asyncio
import http.server
import io
import json
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.api.client as api_client
import miku.views.space as views_space
from fake_api import FakeApi
from fake_http import FakeHttpClient, FakeHttpResponse
from fake_redis import FakeRedis
from miku.api import user
from miku.api.exceptions import ResponseCodeException
from miku.core.url_signing import sign_pic_target
from miku.state import Network, app, render_template_with_theme


class SpaceFetchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        user.reset_risk_cooldowns()
        self.addCleanup(user.reset_risk_cooldowns)

    async def test_video_fetch_empty_states_and_recovery(self):
        primary_empty = {"list": {"vlist": []}}
        cursor_empty = {"item": []}
        cursor_full = {
            "item": [{"goto": "av", "param": "170001", "bvid": "BVcursor", "title": "Cursor Video"}],
            "count": 1,
        }
        fallback_empty = {"archives": [], "page": {"total": 0}}
        fallback_full = {"archives": [{"bvid": "BVtest", "title": "Video"}]}
        cases = [
            ("genuinely empty", [primary_empty, cursor_empty, fallback_empty], False, False, 0),
            ("network failure", [TimeoutError(), OSError(), OSError(), TimeoutError()], True, False, 0),
            ("fallback failure", [primary_empty, cursor_empty, OSError(), OSError()], True, False, 0),
            ("primary failure", [TimeoutError(), cursor_empty, fallback_empty], True, False, 0),
            ("cursor recovered content", [ResponseCodeException(-352, "risk"), cursor_full], False, False, 1),
            ("recovered content", [TimeoutError(), cursor_empty, fallback_full], False, False, 1),
            ("retry recovered content", [primary_empty, cursor_empty, OSError(), fallback_full], False, False, 1),
            ("risk control", [ResponseCodeException(-352, "risk"), cursor_empty, fallback_empty], False, True, 0),
        ]
        for name, responses, load_failed, degraded, count in cases:
            with self.subTest(name=name):
                user.reset_risk_cooldowns()
                fetch = AsyncMock(side_effect=responses)
                render = AsyncMock(return_value="space page")

                with (
                    patch.object(user, "Api", FakeApi.factory(handler=lambda _api, fetch=fetch: fetch())),
                    patch.object(user.User, "get_user_info", AsyncMock(return_value={"name": "Test"})),
                    patch.object(views_space, "cache_minutes", return_value=0),
                    patch.object(views_space, "render_template_with_theme", render),
                ):
                    async with app.test_request_context("/space/123"):
                        response = await views_space.space_view("123")
                self.assertEqual(response.status_code, 200)
                context = render.await_args.kwargs
                self.assertEqual(context["load_failed"], load_failed)
                self.assertEqual(context["degraded"], degraded)
                self.assertEqual(len(context["uvids"]["list"]["vlist"]), count)
                self.assertEqual(response.headers.get("X-Degraded"), "risk-control" if degraded else None)
                self.assertEqual(fetch.await_count, len(responses))

    async def test_app_cursor_sends_signed_params_at_transport(self):
        import miku.api.client as api_client

        fake_resp = FakeHttpResponse(
            200,
            json_data={
                "code": 0,
                "data": {
                    "count": 1,
                    "item": [{"goto": "av", "param": "170001", "bvid": "BV17x411w7KC", "title": "T"}],
                },
            },
        )
        fake_client = FakeHttpClient(response=fake_resp)

        with (
            patch.object(api_client, "get_bili_client", AsyncMock(return_value=fake_client)),
            patch.object(api_client, "_get_anonymous_cookies", AsyncMock(return_value={})),
        ):
            res = await user.User(uid=430426421).get_videos_app_cursor(ps=28)

        captured = fake_client.calls[0]

        self.assertIsNotNone(res)
        self.assertEqual(captured.get("url"), "https://app.bilibili.com/x/v2/space/archive/cursor")
        params = captured.get("params") or {}
        self.assertEqual(params.get("vmid"), "430426421")
        self.assertEqual(params.get("ps"), "28")
        self.assertIn("appkey", params)
        self.assertIn("sign", params)
        self.assertEqual(len(params["sign"]), 32)

    async def test_get_videos_skips_app_cursor_when_pn_keyword_or_tid_set(self):
        for kwargs in ({"pn": 2}, {"keyword": "miku"}, {"tid": 3}):
            with self.subTest(kwargs=kwargs):
                u = user.User(uid=12345)
                cursor_mock = AsyncMock(return_value={"list": {"vlist": [{"bvid": "BVcursor"}]}, "page": {}})
                fallback_res = {"list": {"vlist": [{"bvid": "BVfallback"}]}, "page": {"count": 1, "pn": 1, "ps": 30}}
                fallback_mock = AsyncMock(return_value=fallback_res)

                with (
                    patch.object(user, "Api", FakeApi.factory(response=ResponseCodeException(-352, "risk"))),
                    patch.object(u, "get_videos_app_cursor", cursor_mock),
                    patch.object(u, "get_videos_fallback", fallback_mock),
                ):
                    res = await u.get_videos(**kwargs)

                cursor_mock.assert_not_awaited()
                if kwargs.get("tid"):
                    fallback_mock.assert_not_awaited()
                    self.assertEqual(res["list"]["vlist"], [])
                else:
                    fallback_mock.assert_awaited_once()
                    self.assertEqual(res, fallback_res)

    async def test_app_cursor_follows_aid_hops_to_fill_requested_ps(self):
        hop1 = {
            "count": 50,
            "item": [
                {
                    "goto": "av",
                    "param": str(1000 + i),
                    "bvid": f"BV1hop10000{i:02d}",
                    "title": f"V{i}",
                    "cover": f"http://i0.hdslb.com/v{i}.jpg",
                }
                for i in range(20)
            ],
        }
        hop2 = {
            "count": 50,
            "item": [
                {
                    "goto": "av",
                    "param": str(2000 + i),
                    "bvid": f"BV1hop20000{i:02d}",
                    "title": f"V{20 + i}",
                    "cover": f"http://i0.hdslb.com/v{20 + i}.jpg",
                }
                for i in range(20)
            ],
        }
        fake_api = FakeApi.factory(responses=[hop1, hop2])
        with patch.object(user, "Api", fake_api):
            res = await user.User(uid=12345).get_videos_app_cursor(ps=30)

        seen_params = [call.params for call in fake_api.calls]
        self.assertIsNotNone(res)
        self.assertEqual(len(seen_params), 2)
        self.assertNotIn("aid", seen_params[0])
        self.assertEqual(seen_params[1].get("aid"), "1019")
        self.assertEqual(len(res["list"]["vlist"]), 30)
        self.assertEqual(res["page"], {"count": 50, "pn": 1, "ps": 30})
        self.assertEqual(res["list"]["vlist"][0]["pic"], "https://i0.hdslb.com/v0.jpg")

    async def test_space_page1_short_cursor_clamps_html_ps_and_preserves_shared_cache(self):
        import miku.ui.filters as filters  # noqa: F401

        hop1 = {
            "count": 29,
            "item": [
                {
                    "goto": "av",
                    "param": str(3000 + i),
                    "bvid": f"BV1short000{i:02d}",
                    "title": f"Video {i}",
                    "cover": f"http://i0.hdslb.com/s{i}.jpg",
                    "duration": 120,
                    "ctime": 1700000000,
                    "play": 100,
                }
                for i in range(28)
            ],
        }
        fake_api = FakeApi.factory(
            responses=[
                ResponseCodeException(-352, "risk"),
                hop1,
                TimeoutError("second cursor hop failed"),
            ]
        )
        stored_cache = {}

        async def fake_cache_get(key, max_age):
            return stored_cache.get(key)

        async def fake_cache_set(key, value, ttl):
            stored_cache[key] = value

        uinfo = {"mid": 12345, "name": "TestCreator", "sign": "", "face": ""}
        with (
            patch.object(user, "Api", fake_api),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(views_space, "cache_minutes", return_value=5),
            patch.object(views_space, "cache_get", side_effect=fake_cache_get),
            patch.object(views_space, "cache_set", side_effect=fake_cache_set),
        ):
            async with app.test_request_context("/space/12345"):
                html_resp = await views_space.space_view("12345")
            html = await html_resp.get_data(as_text=True)

            async with app.test_request_context("/space/12345/json"):
                json_resp = await views_space.space_json_feed("12345")
            json_data = await json_resp.get_json()

        self.assertEqual(html_resp.status_code, 200)
        self.assertIn("?i=2", html)
        self.assertEqual(stored_cache["space:data:12345"]["uvids"]["page"]["ps"], 30)
        self.assertEqual(json_resp.status_code, 200)
        self.assertEqual(len(json_data["items"]), 28)

    async def test_space_view_and_json_feed_handle_null_list_vlist_and_page(self):
        import miku.ui.filters as filters  # noqa: F401

        uinfo = {"mid": 12345, "name": "Creator", "sign": "bio", "face": ""}
        cases = (
            {"list": None, "page": {"count": 0, "pn": 1, "ps": 28}},
            {"list": {"vlist": None}, "page": {"count": 0, "pn": 1, "ps": 28}},
            {"list": {"vlist": []}, "page": None},
            {"list": "invalid", "page": "invalid"},
        )

        for uvids_payload in cases:
            with self.subTest(uvids_payload=uvids_payload):
                with (
                    patch.object(views_space, "cache_minutes", return_value=0),
                    patch.object(
                        views_space,
                        "_load_space_page1_shared",
                        AsyncMock(return_value=(uinfo, uvids_payload, False, False)),
                    ),
                ):
                    async with app.test_request_context("/space/12345"):
                        html_resp = await views_space.space_view("12345")
                    self.assertEqual(html_resp.status_code if hasattr(html_resp, "status_code") else 200, 200)

                    async with app.test_request_context("/space/12345/json"):
                        json_resp = await views_space.space_json_feed("12345")
                    self.assertEqual(json_resp.status_code, 200)
                    feed = await json_resp.get_json()
                    self.assertEqual(feed["items"], [])

    async def test_space_view_filters_non_dict_vlist_entries_and_rejects_bad_cache(self):
        import miku.ui.filters as filters  # noqa: F401

        uinfo = {"mid": 12345, "name": "Creator", "sign": "bio", "face": "https://i0.hdslb.com/f.jpg"}
        self.assertFalse(views_space._is_good_space_data(uinfo, {"list": {"vlist": [None, "bad", 42]}}))
        self.assertTrue(
            views_space._is_good_space_data(
                uinfo, {"list": {"vlist": [None, {"bvid": "BV1xx411c7mD", "title": "Valid"}]}}
            )
        )

        many_valid = [
            {
                "bvid": f"BV1xx411c{i:03d}",
                "title": f"Video {i}",
                "pic": "",
                "duration": "01:00",
                "play": i,
                "created": 1700000000,
            }
            for i in range(30)
        ]
        mixed_uvids = {
            "list": {"vlist": [None, "corrupt", *many_valid]},
            "page": {"count": 30, "pn": 1, "ps": 30},
        }
        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(
                views_space,
                "_load_space_page1_shared",
                AsyncMock(return_value=({"mid": 12345, "name": "", "sign": "", "face": ""}, mixed_uvids, False, False)),
            ),
        ):
            async with app.test_request_context("/space/12345"):
                resp = await views_space.space_view("12345")
        self.assertEqual(resp.status_code, 200)
        html = await resp.get_data(as_text=True)
        self.assertIn("Video 27", html)
        self.assertNotIn("Video 28", html)

        all_bad_uvids = {"list": {"vlist": [None, "corrupt"]}, "page": {"count": 2, "pn": 1, "ps": 28}}
        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(
                views_space,
                "_load_space_page1_shared",
                AsyncMock(return_value=(uinfo, all_bad_uvids, False, False)),
            ),
        ):
            async with app.test_request_context("/space/12345"):
                resp_empty = await views_space.space_view("12345")
        self.assertEqual(resp_empty.status_code, 200)

        async with app.test_request_context("/space/12345"):
            direct_html = await views_space.render_template_with_theme(
                "space.html",
                uinfo=uinfo,
                uvids={
                    "list": {"vlist": [None, "bad", {"bvid": "BV1sparse"}]},
                    "page": {"count": 1, "pn": 1, "ps": 28},
                },
                degraded=False,
                load_failed=False,
                search_query="",
            )
        self.assertIn("/video/BV1sparse", direct_html)

    async def test_get_videos_app_cursor_skips_out_of_range_aid_and_falls_back_when_all_invalid(self):
        from unittest.mock import MagicMock

        user._risk_cooldowns.reset()
        u = user.User(12345)

        mixed_api = MagicMock()
        mixed_api.update_params.return_value = mixed_api
        mixed_api.result = AsyncMock(
            return_value={
                "count": 2,
                "has_next": False,
                "item": [
                    {"goto": "av", "param": str(1 << 51), "bvid": "", "title": "Overflow"},
                    {"goto": "av", "param": "170001", "bvid": "", "title": "Valid"},
                ],
            }
        )()
        with patch.object(user, "Api", return_value=mixed_api):
            res = await u.get_videos_app_cursor(ps=20)

        self.assertIsNotNone(res)
        vlist = res["list"]["vlist"]
        self.assertEqual(len(vlist), 1)
        self.assertEqual(vlist[0]["bvid"], "BV17x411w7KC")
        self.assertEqual(vlist[0]["title"], "Valid")

        user._risk_cooldowns.reset()
        u2 = user.User(12345)
        empty_primary_api = MagicMock()
        empty_primary_api.update_params.return_value = empty_primary_api
        empty_primary_api.result = AsyncMock(return_value={"list": {"vlist": []}, "page": {"count": 0}})()

        all_invalid_cursor_api = MagicMock()
        all_invalid_cursor_api.update_params.return_value = all_invalid_cursor_api
        all_invalid_cursor_api.result = AsyncMock(
            return_value={
                "count": 1,
                "has_next": False,
                "item": [
                    {"goto": "av", "param": str(1 << 51), "bvid": "", "title": "OverflowOnly"},
                ],
            }
        )()

        fallback_payload = {
            "list": {"vlist": [{"bvid": "BV17x411w7KC", "title": "FromFallback", "created": 1}]},
            "page": {"count": 1, "pn": 1, "ps": 20},
        }
        fallback_mock = AsyncMock(return_value=fallback_payload)
        with (
            patch.object(user, "Api", side_effect=[empty_primary_api, all_invalid_cursor_api]),
            patch.object(user.User, "get_videos_fallback", fallback_mock),
        ):
            res2 = await u2.get_videos(pn=1, ps=20)

        fallback_mock.assert_awaited_once()
        self.assertEqual(res2, fallback_payload)
        user._risk_cooldowns.reset()


class PaginationVisibilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_space_pagination_visibility(self):
        import miku.ui.filters as filters  # noqa: F401

        uinfo = {"mid": 177291194, "name": "DECO27_Official", "sign": "", "face": ""}
        vlist = [
            {
                "bvid": f"BV{i}",
                "title": f"Video {i}",
                "pic": "",
                "duration": "3:00",
                "author": "DECO27",
                "mid": 177291194,
                "created": 1600000000,
                "play": 100,
            }
            for i in range(28)
        ]

        # Page 1 of 3 (count=69, ps=28)
        async with app.test_request_context("/space/177291194?i=1"):
            uvids = {"list": {"vlist": vlist}, "page": {"count": 69, "pn": 1, "ps": 28}}
            html1 = await render_template_with_theme(
                "space.html", uinfo=uinfo, uvids=uvids, degraded=False, load_failed=False
            )
            self.assertIn("?i=2", html1)
            self.assertNotIn("?i=0", html1)

        # Page 2 of 3 (count=69, ps=28) -> Next page (?i=3) must exist
        async with app.test_request_context("/space/177291194?i=2"):
            uvids = {"list": {"vlist": vlist}, "page": {"count": 69, "pn": 2, "ps": 28}}
            html2 = await render_template_with_theme(
                "space.html", uinfo=uinfo, uvids=uvids, degraded=False, load_failed=False
            )
            self.assertIn("?i=3", html2)
            self.assertIn("?i=1", html2)

        # Page 3 of 3 (count=69, ps=28) -> Next page (?i=4) must NOT exist
        async with app.test_request_context("/space/177291194?i=3"):
            uvids = {"list": {"vlist": vlist[:13]}, "page": {"count": 69, "pn": 3, "ps": 28}}
            html3 = await render_template_with_theme(
                "space.html", uinfo=uinfo, uvids=uvids, degraded=False, load_failed=False
            )
            self.assertNotIn("?i=4", html3)
            self.assertIn("?i=2", html3)

    async def test_author_pagination_visibility(self):
        import miku.ui.filters as filters  # noqa: F401

        uinfo = {"mid": 177291194, "name": "DECO27_Official", "sign": "", "face": ""}
        articles = [
            {
                "id": i,
                "title": f"Art {i}",
                "image_urls": [],
                "publish_time": 1600000000,
                "words": 100,
                "stats": {"view": 10, "reply": 1},
                "author": {"mid": 177291194, "name": "DECO27"},
            }
            for i in range(28)
        ]

        # Page 2 of 3 (count=69, ps=28) -> Next page (?i=3) must exist
        async with app.test_request_context("/author/177291194?i=2"):
            uarts = {"articles": articles, "count": 69, "pn": 2, "ps": 28}
            html = await render_template_with_theme("author.html", uinfo=uinfo, uarts=uarts)
            self.assertIn("?i=3", html)
            self.assertIn("?i=1", html)


class ArticleViewLoggingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        views_space._article_neg_cache.clear()
        p = patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "TEST-BUVID3"}))
        p.start()
        self.addCleanup(p.stop)
        p_wbi = patch.object(
            views_space, "get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")
        )
        p_wbi.start()
        self.addCleanup(p_wbi.stop)

    async def test_read_view_logs_on_status_failure(self):
        mock_resp = AsyncMock()
        mock_resp.status_code = 412
        mock_resp.text = "Risk control"
        mock_resp.aclose = AsyncMock()

        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(return_value=mock_resp)

        log_out = io.StringIO()
        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value=None)),
            patch("asyncio.sleep", AsyncMock()),
            patch("sys.stdout", log_out),
        ):
            async with app.test_request_context("/read/cv27188030"):
                resp = await views_space.read_view("cv27188030")

        self.assertEqual(resp[1], 502)
        logs = log_out.getvalue()
        self.assertIn("[Article] Attempt 1/5 for cv27188030", logs)
        self.assertIn("returned HTTP 412", logs)
        self.assertIn("[Article] Failed to fetch article cv27188030", logs)
        self.assertIn("last_status=412", logs)

    async def test_read_view_logs_and_fast_exits_on_404(self):
        mock_resp = AsyncMock()
        mock_resp.status_code = 404
        mock_resp.text = "Not Found"
        mock_resp.aclose = AsyncMock()

        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(return_value=mock_resp)

        log_out = io.StringIO()
        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value=None)),
            patch("asyncio.sleep", AsyncMock()),
            patch("sys.stdout", log_out),
        ):
            async with app.test_request_context("/read/cv99999999"):
                resp = await views_space.read_view("cv99999999")

        self.assertEqual(resp[1], 404)
        self.assertEqual(mock_client.send.call_count, 1)
        logs = log_out.getvalue()
        self.assertIn("[Article] cv99999999", logs)
        self.assertIn("returned HTTP 404 Not Found", logs)

    async def test_read_view_logs_on_unparseable_content(self):
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.text = "<html><body>Empty stripped anti-bot response</body></html>"
        mock_resp.aclose = AsyncMock()

        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(return_value=mock_resp)

        log_out = io.StringIO()
        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value=None)),
            patch("asyncio.sleep", AsyncMock()),
            patch("sys.stdout", log_out),
        ):
            async with app.test_request_context("/read/cv27188030"):
                resp = await views_space.read_view("cv27188030")

        self.assertEqual(resp[1], 502)
        logs = log_out.getvalue()
        self.assertIn("[Article] Attempt 1/5 for cv27188030", logs)
        self.assertIn("stripped or unparseable content", logs)
        self.assertIn("[Article] Failed to fetch article cv27188030", logs)

    async def test_read_view_logs_on_network_error(self):
        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(side_effect=OSError("Connection reset by peer"))

        log_out = io.StringIO()
        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value=None)),
            patch("asyncio.sleep", AsyncMock()),
            patch("sys.stdout", log_out),
        ):
            async with app.test_request_context("/read/cv27188030"):
                resp = await views_space.read_view("cv27188030")

        self.assertEqual(resp[1], 502)
        logs = log_out.getvalue()
        self.assertIn("[Article] Attempt 1/5 for cv27188030", logs)
        self.assertIn("network error", logs)
        self.assertIn("Connection reset by peer", logs)
        self.assertIn("[Article] Failed to fetch article cv27188030", logs)

    async def test_read_view_sends_buvid3_cookie(self):
        mock_resp = AsyncMock()
        mock_resp.status_code = 404
        mock_resp.text = "Not Found"
        mock_resp.aclose = AsyncMock()

        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(return_value=mock_resp)

        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value=None)),
            patch.object(
                views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "TEST-BUVID3-infoc"})
            ),
        ):
            async with app.test_request_context("/read/cv12576864"):
                resp = await views_space.read_view("cv12576864")

        self.assertEqual(resp[1], 404)
        _, kwargs = mock_client.build_request.call_args
        self.assertIn("buvid3=TEST-BUVID3-infoc", kwargs["headers"].get("Cookie", ""))

    async def test_read_view_unwraps_cv_opus_dict_mapping(self):
        async def fake_cache_get(key, _ttl):
            if key == "cv:opus:12576864":
                return {"opus_id": "99887766"}
            return None

        mock_client = AsyncMock()
        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(views_space, "cache_get", side_effect=fake_cache_get),
        ):
            async with app.test_request_context("/read/cv12576864"):
                resp = await views_space.read_view("cv12576864")

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/opus/99887766")
        mock_client.send.assert_not_awaited()

    async def test_read_view_preresolves_cv_to_opus_before_scrape(self):
        api_resp_509 = AsyncMock()
        api_resp_509.status_code = 200
        api_resp_509.text = '{"code": -509, "message": "too many requests"}'
        api_resp_509.aclose = AsyncMock()

        api_resp_ok = AsyncMock()
        api_resp_ok.status_code = 200
        api_resp_ok.text = '{"code": 0, "data": {"dyn_id_str": "428546721494533554"}}'
        api_resp_ok.aclose = AsyncMock()

        mock_client = AsyncMock()
        requested_urls = []

        def fake_build_request(method, target_url, **kwargs):
            requested_urls.append(target_url)
            return MagicMock()

        mock_client.build_request = MagicMock(side_effect=fake_build_request)
        mock_client.send = AsyncMock(side_effect=[api_resp_509, api_resp_ok])

        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
            patch("asyncio.sleep", AsyncMock()),
        ):
            async with app.test_request_context("/read/cv7376731"):
                resp = await views_space.read_view("cv7376731")

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/opus/428546721494533554")
        self.assertEqual(len(requested_urls), 2)
        self.assertTrue(requested_urls[0].startswith("https://api.bilibili.com/x/article/view?id=7376731"))
        self.assertIn("gaia_source=main_web", requested_urls[0])
        self.assertIn("web_location=333.976", requested_urls[0])
        self.assertIn("w_rid=", requested_urls[0])

    async def test_opus_view_falls_back_to_opus_json_api_when_html_scrape_fails(self):
        opus_payload = {
            "item": {
                "basic": {"title": "Opus Title", "comment_id_str": "7376731", "comment_type": 12, "rid_str": "7376731"},
                "modules": [
                    {"module_type": "MODULE_TYPE_TITLE", "module_title": {"text": "Opus Title"}},
                    {
                        "module_type": "MODULE_TYPE_AUTHOR",
                        "module_author": {"mid": 519487206, "name": "Tester", "face": "", "pub_ts": "1598617209"},
                    },
                    {
                        "module_type": "MODULE_TYPE_CONTENT",
                        "module_content": {
                            "paragraphs": [
                                {
                                    "para_type": 1,
                                    "text": {
                                        "nodes": [
                                            {
                                                "type": "TEXT_NODE_TYPE_WORD",
                                                "word": {"words": "Hello Opus JSON", "color": "var(--Cy4, #4FD3D1)"},
                                            }
                                        ]
                                    },
                                }
                            ]
                        },
                    },
                ],
            }
        }
        viewinfo_payload = {
            "stats": {"view": 5392},
            "image_urls": ["https://i0.hdslb.com/bfs/article/banner/top.png"],
        }
        mock_resp = AsyncMock()
        mock_resp.status_code = 412
        mock_resp.text = ""
        mock_resp.aclose = AsyncMock()

        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(return_value=mock_resp)
        render = AsyncMock(return_value="json rendered")
        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch("asyncio.sleep", AsyncMock()),
            patch.object(
                views_space.opus,
                "Opus",
                return_value=MagicMock(get_info=AsyncMock(return_value=opus_payload)),
            ),
            patch.object(
                views_space.article,
                "Article",
                return_value=MagicMock(get_info=AsyncMock(return_value=viewinfo_payload)),
            ),
            patch.object(
                views_space.user,
                "User",
                return_value=MagicMock(get_user_info=AsyncMock(return_value={})),
            ),
            patch.object(
                views_space, "_fetch_article_comments", AsyncMock(return_value=({}, "7376731", 12, False, False))
            ),
            patch.object(views_space, "render_template_with_theme", render),
        ):
            async with app.test_request_context("/opus/428546721494533554"):
                html = await views_space.read_view("428546721494533554")

        self.assertEqual(html, "json rendered")
        mock_client.send.assert_awaited()
        self.assertEqual(
            mock_client.build_request.call_args[0][1],
            "https://www.bilibili.com/opus/428546721494533554",
        )
        self.assertIn("Hello Opus JSON", render.await_args.kwargs["article_content"])
        self.assertIn("#4FD3D1", render.await_args.kwargs["article_content"])
        self.assertEqual(
            render.await_args.kwargs["arinfo"]["covers"],
            [sign_pic_target("i0.hdslb.com/bfs/article/banner/top.png")],
        )
        self.assertEqual(render.await_args.kwargs["arinfo"]["stats"]["view"], 5392)

    async def test_opus_view_scrapes_opus_url_with_cookie(self):
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.text = "<html></html>"
        mock_resp.url = "https://www.bilibili.com/opus/99887766"
        mock_resp.aclose = AsyncMock()

        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(return_value=mock_resp)

        render = AsyncMock(return_value="rendered")
        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "article_to_html", return_value="<p>ok</p>"),
            patch.object(views_space, "get_article_info", return_value={"title": "T", "stats": {"view": 1}}),
            patch.object(views_space.opus, "Opus", return_value=MagicMock(get_info=AsyncMock(return_value={}))),
            patch.object(views_space, "_fetch_article_comments", AsyncMock(return_value=({}, "", 12, False, False))),
            patch.object(views_space, "render_template_with_theme", render),
        ):
            async with app.test_request_context("/opus/99887766"):
                html = await views_space.read_view("99887766")

        self.assertEqual(html, "rendered")
        _, req_kwargs = mock_client.build_request.call_args
        self.assertEqual(mock_client.build_request.call_args[0][1], "https://www.bilibili.com/opus/99887766")
        self.assertIn("Cookie", req_kwargs["headers"])
        self.assertEqual(render.await_args.kwargs["opus_id"], "99887766")

    async def test_read_view_runs_cv_opus_lookup_once_across_retries(self):
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.text = '<div id="article-web-app"></div>'
        mock_resp.url = "https://www.bilibili.com/read/cv7376731/"
        mock_resp.aclose = AsyncMock()

        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(return_value=mock_resp)
        resolve_mock = AsyncMock(return_value=None)
        render_err = AsyncMock(return_value="error")

        with (
            patch.object(Network, "get_async_client", AsyncMock(return_value=mock_client)),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_resolve_cv_opus_id", resolve_mock),
            patch.object(views_space, "article_to_html", return_value="<p>Failed to parse article content.</p>"),
            patch("asyncio.sleep", AsyncMock()),
            patch.object(views_space, "render_template_with_theme", render_err),
        ):
            async with app.test_request_context("/read/cv7376731"):
                _, status = await views_space.read_view("cv7376731")

        self.assertEqual(status, 502)
        resolve_mock.assert_awaited_once()
        self.assertEqual(mock_client.send.await_count, 5)

    async def test_author_view_enriches_articles_with_opus_links(self):
        import asyncio

        import miku.state as miku_state
        import miku.ui.filters as filters  # noqa: F401

        uinfo = {"mid": 519487206, "name": "Tester", "sign": "", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        uarts = {
            "articles": [
                {
                    "id": 7376731,
                    "title": "Sample Article",
                    "image_urls": ["https://i0.hdslb.com/bfs/article/a.png"],
                    "publish_time": 1600000000,
                    "stats": {"view": 100},
                    "author": {"mid": 519487206, "name": "Tester"},
                }
            ],
            "count": 1,
            "pn": 1,
            "ps": 20,
        }
        opus_feed = {
            "items": [{"opus_id": "428546721494533554", "content": "Sample Article"}],
            "offset": "",
            "has_more": False,
        }

        # 1. With caching disabled, request path skips upstream opus pagination and links to /read/cv<id>
        get_opus_uncached = AsyncMock(return_value=opus_feed)
        with (
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user.User, "get_articles", AsyncMock(return_value=uarts)),
            patch.object(user.User, "get_opus_articles", get_opus_uncached),
            patch.object(views_space, "cache_minutes", return_value=0),
        ):
            async with app.test_request_context("/author/519487206"):
                html = await views_space.author_view("519487206")
        self.assertIn("/read/cv7376731", html)
        get_opus_uncached.assert_not_awaited()

        # 2. With caching enabled, cold request returns immediately even while get_opus_articles blocks,
        #    and background warmer enriches author:data:v2:{mid} for subsequent requests.
        fake_redis = FakeRedis()
        opus_gate = asyncio.Event()
        opus_started = asyncio.Event()

        async def slow_get_opus(self, offset="", feed_type="article"):
            opus_started.set()
            await opus_gate.wait()
            return opus_feed

        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user.User, "get_articles", AsyncMock(return_value=uarts)),
            patch.object(user.User, "get_opus_articles", slow_get_opus),
            patch.object(views_space, "cache_minutes", return_value=30),
        ):
            async with app.test_request_context("/author/519487206"):
                cold_resp = await asyncio.wait_for(views_space.author_view("519487206"), timeout=0.5)
            cold_html = (await cold_resp.get_data()).decode("utf-8")
            self.assertIn("/read/cv7376731", cold_html)

            await asyncio.wait_for(opus_started.wait(), timeout=0.5)
            opus_gate.set()
            if views_space._background_tasks:
                await asyncio.gather(*list(views_space._background_tasks))

            async with app.test_request_context("/author/519487206"):
                warm_resp = await views_space.author_view("519487206")
            warm_html = (await warm_resp.get_data()).decode("utf-8")

        self.assertIn("/opus/428546721494533554", warm_html)
        self.assertIn("https://www.bilibili.com/opus/428546721494533554", warm_html)
        self.assertNotIn("/read/opus", warm_html)
        self.assertNotIn("/read/cv7376731", warm_html)

    async def test_read_rejects_read_opus_alias_with_404(self):
        async with app.test_request_context("/read/opus733063343227535376"):
            resp = await views_space.read_view("opus733063343227535376")
        self.assertEqual(resp[1], 404)

        async with app.test_request_context("/opus/opus733063343227535376"):
            resp_bad_opus = await views_space.read_view("opus733063343227535376")
        self.assertEqual(resp_bad_opus[1], 404)

    async def test_enrich_author_articles_skips_ambiguous_titles_and_cache(self):
        uarts = {
            "articles": [
                {"id": 101, "title": "Update"},
                {"id": 102, "title": "Update"},
                {"id": 103, "title": "Repeated Opus"},
                {"id": 104, "title": "Unique"},
            ]
        }
        opus_feed = {
            "items": [
                {"opus_id": "9001", "content": "Update"},
                {"opus_id": "9002", "content": "Repeated Opus"},
                {"opus_id": "9003", "content": "Repeated Opus"},
                {"opus_id": "9004", "content": "Unique"},
            ],
            "has_more": False,
        }
        cache_mset_mock = AsyncMock()
        cache_set_mock = AsyncMock()
        with (
            patch.object(views_space, "cache_mset", cache_mset_mock),
            patch.object(views_space, "cache_set", cache_set_mock),
        ):
            await views_space._enrich_author_articles_with_opus(uarts, opus_feed, 300)

        self.assertNotIn("opus_id", uarts["articles"][0])
        self.assertNotIn("opus_id", uarts["articles"][1])
        self.assertNotIn("opus_id", uarts["articles"][2])
        self.assertEqual(uarts["articles"][3].get("opus_id"), "9004")
        cache_set_mock.assert_not_awaited()
        cache_mset_mock.assert_awaited_once_with({"cv:opus:104": {"opus_id": "9004"}}, 300)

    async def test_enrich_author_articles_batches_20_articles_in_single_cache_mset(self):
        uarts = {"articles": [{"id": 1000 + i, "title": f"Article {i}"} for i in range(20)]}
        opus_items = [{"opus_id": str(50000 + i), "content": f"Article {i}"} for i in range(20)]
        cache_mset_mock = AsyncMock()
        cache_set_mock = AsyncMock()
        with (
            patch.object(views_space, "cache_mset", cache_mset_mock),
            patch.object(views_space, "cache_set", cache_set_mock),
        ):
            await views_space._enrich_author_articles_with_opus(uarts, opus_items, 1800)

        cache_set_mock.assert_not_awaited()
        cache_mset_mock.assert_awaited_once()
        written_entries, written_ttl = cache_mset_mock.await_args.args
        self.assertEqual(written_ttl, 1800)
        self.assertEqual(len(written_entries), 20)
        self.assertEqual(written_entries["cv:opus:1000"], {"opus_id": "50000"})
        self.assertEqual(written_entries["cv:opus:1019"], {"opus_id": "50019"})

    async def test_author_view_sequential_pages_resumes_opus_cursor_and_strips_raw_fields(self):
        import json

        import miku.state as miku_state
        import miku.ui.filters as filters  # noqa: F401
        from miku.services.cache import versioned_key

        fake_redis = FakeRedis()

        uinfo = {"mid": 519487206, "name": "Tester", "sign": "", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        opus_pages = {
            "": {
                "items": [{"opus_id": "90001", "content": "Page 1 Art", "extra_blob": "drop-me"}],
                "offset": "off1",
                "has_more": True,
            },
            "off1": {
                "items": [{"opus_id": "90002", "content": "Page 2 Art", "cover": {"url": "x"}}],
                "offset": "off2",
                "has_more": True,
            },
            "off2": {
                "items": [{"opus_id": "90003", "content": "Page 3 Art"}],
                "offset": "off3",
                "has_more": True,
            },
            "off3": {
                "items": [{"opus_id": "90004", "content": "Page 4 Art"}],
                "offset": "off4",
                "has_more": True,
            },
            "off4": {
                "items": [{"opus_id": "90005", "content": "Page 5 Art"}],
                "offset": "off5",
                "has_more": True,
            },
        }
        seen_offsets: list[str] = []

        async def fake_get_opus(self, offset="", feed_type="article"):
            seen_offsets.append(offset)
            return opus_pages[offset]

        async def fake_get_articles(self, pn=1, ps=20):
            return {
                "articles": [
                    {
                        "id": 7000 + pn,
                        "title": f"Page {pn} Art",
                        "image_urls": [],
                        "publish_time": 1600000000,
                        "stats": {"view": 10},
                        "author": {"mid": 519487206, "name": "Tester"},
                    }
                ],
                "count": 120,
                "pn": pn,
                "ps": ps,
            }

        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user.User, "get_articles", fake_get_articles),
            patch.object(user.User, "get_opus_articles", fake_get_opus),
            patch.object(views_space, "cache_minutes", return_value=30),
        ):
            for pn in range(1, 6):
                async with app.test_request_context(f"/author/519487206?i={pn}"):
                    resp = await views_space.author_view("519487206")
                self.assertEqual(resp.status_code, 200)
                if views_space._background_tasks:
                    await asyncio.gather(*list(views_space._background_tasks))
                async with app.test_request_context(f"/author/519487206?i={pn}"):
                    resp_warm = await views_space.author_view("519487206")
                body = (await resp_warm.get_data()).decode("utf-8")
                self.assertIn(f"/opus/9000{pn}", body)

            async with app.test_request_context("/author/519487206?i=6"):
                resp6 = await views_space.author_view("519487206")
            self.assertEqual(resp6.status_code, 200)
            if views_space._background_tasks:
                await asyncio.gather(*list(views_space._background_tasks))

        self.assertEqual(seen_offsets, ["", "off1", "off2", "off3", "off4"])
        self.assertEqual(fake_redis.pipeline_executes, 5)
        opus_cursor_raw = fake_redis.store.get(versioned_key("author:opus:v1:519487206"))
        self.assertIsNotNone(opus_cursor_raw)
        assert opus_cursor_raw is not None
        opus_cursor = json.loads(opus_cursor_raw)
        self.assertEqual(opus_cursor["pages_fetched"], 5)
        self.assertEqual(opus_cursor["offset"], "off5")
        self.assertTrue(opus_cursor["has_more"])
        self.assertEqual(
            opus_cursor["items"],
            [{"opus_id": f"9000{i}", "content": f"Page {i} Art"} for i in range(1, 6)],
        )

    async def test_author_view_deep_to_shallow_reuses_opus_cache_without_upstream_calls(self):
        import miku.state as miku_state
        import miku.ui.filters as filters  # noqa: F401

        uinfo = {"mid": 519487206, "name": "Tester", "sign": "", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        opus_pages = {
            "": {"items": [{"opus_id": "81001", "content": "Deep 1"}], "offset": "d1", "has_more": True},
            "d1": {"items": [{"opus_id": "81002", "content": "Deep 2"}], "offset": "d2", "has_more": True},
            "d2": {"items": [{"opus_id": "81003", "content": "Deep 3"}], "offset": "d3", "has_more": True},
            "d3": {"items": [{"opus_id": "81004", "content": "Deep 4"}], "offset": "d4", "has_more": True},
        }
        opus_calls = 0

        async def fake_get_opus(self, offset="", feed_type="article"):
            nonlocal opus_calls
            opus_calls += 1
            return opus_pages[offset]

        async def fake_get_articles(self, pn=1, ps=20):
            return {
                "articles": [
                    {
                        "id": 8000 + pn,
                        "title": f"Deep {pn}",
                        "image_urls": [],
                        "publish_time": 1600000000,
                        "stats": {"view": 10},
                        "author": {"mid": 519487206, "name": "Tester"},
                    }
                ],
                "count": 80,
                "pn": pn,
                "ps": ps,
            }

        with (
            patch.object(miku_state, "appredis", FakeRedis()),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user.User, "get_articles", fake_get_articles),
            patch.object(user.User, "get_opus_articles", fake_get_opus),
            patch.object(views_space, "cache_minutes", return_value=30),
        ):
            async with app.test_request_context("/author/519487206?i=4"):
                resp4 = await views_space.author_view("519487206")
            self.assertEqual(resp4.status_code, 200)
            if views_space._background_tasks:
                await asyncio.gather(*list(views_space._background_tasks))
            self.assertEqual(opus_calls, 4)

            async with app.test_request_context("/author/519487206?i=4"):
                resp4_warm = await views_space.author_view("519487206")
            self.assertIn("/opus/81004", (await resp4_warm.get_data()).decode("utf-8"))

            async with app.test_request_context("/author/519487206?i=2"):
                resp2 = await views_space.author_view("519487206")
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(len(views_space._background_tasks), 0)
            self.assertIn("/opus/81002", (await resp2.get_data()).decode("utf-8"))
            self.assertEqual(opus_calls, 4)

    async def test_author_view_concurrent_pages_coalesce_opus_walk_and_exclude_cross_page_ambiguity(self):
        import asyncio

        import miku.state as miku_state
        import miku.ui.filters as filters  # noqa: F401
        from miku.services.cache import versioned_key

        fake_redis = FakeRedis()

        uinfo = {"mid": 519487206, "name": "Tester", "sign": "", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        first_started = asyncio.Event()
        release_first = asyncio.Event()
        seen_offsets: list[str] = []

        opus_pages = {
            "": {
                "items": [{"opus_id": "71001", "content": "Shared Title"}],
                "offset": "c1",
                "has_more": True,
            },
            "c1": {
                "items": [
                    {"opus_id": "71002", "content": "Shared Title"},
                    {"opus_id": "71003", "content": "Page 2 Unique"},
                ],
                "offset": "c2",
                "has_more": True,
            },
            "c2": {
                "items": [{"opus_id": "71004", "content": "Page 3 Unique"}],
                "offset": "c3",
                "has_more": False,
            },
        }

        async def fake_get_opus(self, offset="", feed_type="article"):
            seen_offsets.append(offset)
            if offset == "":
                first_started.set()
                await release_first.wait()
            return opus_pages[offset]

        async def fake_get_articles(self, pn=1, ps=20):
            if pn == 2:
                arts = [
                    {
                        "id": 9201,
                        "title": "Shared Title",
                        "image_urls": [],
                        "publish_time": 1600000000,
                        "stats": {"view": 10},
                        "author": {"mid": 519487206, "name": "Tester"},
                    },
                    {
                        "id": 9202,
                        "title": "Page 2 Unique",
                        "image_urls": [],
                        "publish_time": 1600000000,
                        "stats": {"view": 10},
                        "author": {"mid": 519487206, "name": "Tester"},
                    },
                ]
            else:
                arts = [
                    {
                        "id": 9301,
                        "title": "Page 3 Unique",
                        "image_urls": [],
                        "publish_time": 1600000000,
                        "stats": {"view": 10},
                        "author": {"mid": 519487206, "name": "Tester"},
                    }
                ]
            return {"articles": arts, "count": 60, "pn": pn, "ps": ps}

        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user.User, "get_articles", fake_get_articles),
            patch.object(user.User, "get_opus_articles", fake_get_opus),
            patch.object(views_space, "cache_minutes", return_value=30),
        ):

            async def req_page(pn: int):
                async with app.test_request_context(f"/author/519487206?i={pn}"):
                    return await views_space.author_view("519487206")

            resp2_cold = await req_page(2)
            self.assertEqual(resp2_cold.status_code, 200)
            await first_started.wait()
            resp3_cold = await req_page(3)
            self.assertEqual(resp3_cold.status_code, 200)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            release_first.set()
            if views_space._background_tasks:
                await asyncio.gather(*list(views_space._background_tasks))
            resp2, resp3 = await asyncio.gather(req_page(2), req_page(3))

        self.assertEqual(seen_offsets, ["", "c1", "c2"])
        body2 = (await resp2.get_data()).decode("utf-8")
        body3 = (await resp3.get_data()).decode("utf-8")
        self.assertIn("/read/cv9201", body2)
        self.assertNotIn("/opus/71001", body2)
        self.assertNotIn("/opus/71002", body2)
        self.assertIn("/opus/71003", body2)
        self.assertIn("/opus/71004", body3)
        self.assertNotIn(versioned_key("cv:opus:9201"), fake_redis.store)
        self.assertIn(versioned_key("cv:opus:9202"), fake_redis.store)
        self.assertIn(versioned_key("cv:opus:9301"), fake_redis.store)

    async def test_author_view_redis_failure_falls_back_to_live_200(self):
        import miku.state as miku_state
        import miku.ui.filters as filters  # noqa: F401

        uinfo = {"mid": 519487206, "name": "Tester", "sign": "", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        uarts = {
            "articles": [
                {
                    "id": 7376731,
                    "title": "Resilient Article",
                    "image_urls": [],
                    "publish_time": 1600000000,
                    "stats": {"view": 100},
                    "author": {"mid": 519487206, "name": "Tester"},
                }
            ],
            "count": 1,
            "pn": 1,
            "ps": 20,
        }
        opus_feed = {
            "items": [{"opus_id": "428546721494533554", "content": "Resilient Article"}],
            "offset": "",
            "has_more": False,
        }
        with (
            patch.object(miku_state, "appredis", FakeRedis(error=TimeoutError("redis pool timeout"))),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user.User, "get_articles", AsyncMock(return_value=uarts)),
            patch.object(user.User, "get_opus_articles", AsyncMock(return_value=opus_feed)),
            patch.object(views_space, "cache_minutes", return_value=30),
        ):
            async with app.test_request_context("/author/519487206"):
                resp = await views_space.author_view("519487206")
            if views_space._background_tasks:
                await asyncio.gather(*list(views_space._background_tasks))

        self.assertEqual(resp.status_code, 200)
        body = (await resp.get_data()).decode("utf-8")
        self.assertIn("/read/cv7376731", body)

    async def test_resolve_cv_opus_id_skips_ambiguous_title_fallback(self):
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.json = MagicMock(return_value={"code": -509, "message": "too fast"})
        mock_resp.aclose = AsyncMock()

        mock_client = AsyncMock()
        mock_client.build_request = MagicMock()
        mock_client.send = AsyncMock(return_value=mock_resp)

        with (
            patch("asyncio.sleep", AsyncMock()),
            patch.object(
                views_space.article,
                "Article",
                return_value=MagicMock(get_info=AsyncMock(return_value={"mid": 519487206, "title": "Update"})),
            ),
            patch.object(
                views_space.user,
                "User",
                return_value=MagicMock(
                    get_opus_articles=AsyncMock(
                        return_value={
                            "items": [
                                {"opus_id": "111", "content": "Update"},
                                {"opus_id": "222", "content": "Update"},
                            ]
                        }
                    )
                ),
            ),
        ):
            resolved = await views_space._resolve_cv_opus_id(mock_client, "7376731", "")

        self.assertIsNone(resolved)


class SpaceSearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        user.reset_risk_cooldowns()
        self.addCleanup(user.reset_risk_cooldowns)

    async def test_space_search_bypasses_unfiltered_cache_and_forwards_keyword(self):
        fake_api = FakeApi.factory(
            responses=[
                {"list": {"vlist": []}},
                {"archives": [{"bvid": "BVmatch", "title": "Miku Live"}], "page": {"total": 40}},
            ]
        )

        cache_get_mock = AsyncMock(side_effect=AssertionError("unfiltered cache should not be read"))
        cache_set_mock = AsyncMock(side_effect=AssertionError("search results should not overwrite unfiltered cache"))
        with (
            patch.object(user, "Api", fake_api),
            patch.object(
                user.User,
                "get_user_info",
                AsyncMock(return_value={"mid": 123, "name": "Tester", "face": "", "sign": ""}),
            ),
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(views_space, "cache_get", cache_get_mock),
            patch.object(views_space, "cache_set", cache_set_mock),
        ):
            async with app.test_request_context("/space/123?q=Miku"):
                resp = await views_space.space_view("123")

        self.assertEqual(resp.status_code, 200)
        body = (await resp.get_data()).decode("utf-8")
        self.assertIn("BVmatch", body)
        self.assertIn("?i=2&amp;q=Miku", body)
        captured_params = [call.params for call in fake_api.calls]
        self.assertEqual(captured_params[0].get("keyword"), "Miku")
        self.assertEqual(captured_params[1].get("keywords"), "Miku")


class SpaceRealAsyncSessionTests(unittest.IsolatedAsyncioTestCase):
    """End-to-end user space tests exercising real curl_cffi AsyncSession over loopback."""

    def setUp(self):
        user.reset_risk_cooldowns()

    async def asyncTearDown(self):
        user.reset_risk_cooldowns()
        await api_client.close_bili_client()

    @staticmethod
    def _start_server(handler_fn):
        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_GET(self):
                status, payload = handler_fn(self.path, list(self.headers.items()))
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread

    @staticmethod
    def _make_loopback_api_cls(base_url: str):
        class _LoopbackApi(api_client.Api):
            def __init__(self, url, method, *args, **kwargs):
                rewritten = url.replace("https://api.bilibili.com", base_url, 1).replace(
                    "https://app.bilibili.com", base_url, 1
                )
                super().__init__(rewritten, method, *args, **kwargs)

        return _LoopbackApi

    async def test_space_view_end_to_end_real_async_session_with_fallbacks(self):
        recorded: list[tuple[str, list[tuple[str, str]]]] = []

        def handler(path: str, headers: list[tuple[str, str]]):
            recorded.append((path, headers))
            if path.startswith("/x/space/wbi/acc/info"):
                return 200, {"code": -352, "message": "risk"}
            if path.startswith("/x/web-interface/card"):
                return 200, {
                    "code": 0,
                    "data": {"card": {"mid": "12345", "name": "MikuChan", "face": "", "sign": "hi"}},
                }
            if path.startswith("/x/space/wbi/arc/search"):
                return 200, {"code": -352, "message": "risk"}
            if path.startswith("/x/v2/space/archive/cursor"):
                return 200, {
                    "code": 0,
                    "data": {
                        "count": 1,
                        "item": [
                            {
                                "goto": "av",
                                "param": "170001",
                                "bvid": "BV17x411w7KC",
                                "title": "Loopback Miku Song",
                                "cover": "http://i0.hdslb.com/cover.jpg",
                                "duration": 180,
                                "ctime": 1700000000,
                                "play": 500,
                                "danmaku": 12,
                            }
                        ],
                    },
                }
            return 404, {"code": -404}

        server, thread = self._start_server(handler)
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with (
                patch.object(user, "Api", self._make_loopback_api_cls(base_url)),
                patch.object(
                    api_client, "get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")
                ),
                patch.object(
                    api_client,
                    "_get_anonymous_cookies",
                    AsyncMock(return_value={"buvid3": "anon_b3", "bili_ticket": "should_not_send"}),
                ),
                patch.object(views_space, "cache_minutes", return_value=0),
            ):
                async with app.test_request_context("/space/12345"):
                    resp = await views_space.space_view("12345")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.headers.get("X-Degraded"))
        html = await resp.get_data(as_text=True)
        self.assertIn("MikuChan", html)
        self.assertIn("BV17x411w7KC", html)
        self.assertIn("Loopback Miku Song", html)

        by_endpoint = {}
        for path, hdrs in recorded:
            endpoint = path.split("?", 1)[0]
            by_endpoint[endpoint] = (path, hdrs)

        self.assertIn("/x/space/wbi/acc/info", by_endpoint)
        self.assertIn("/x/web-interface/card", by_endpoint)
        self.assertIn("/x/space/wbi/arc/search", by_endpoint)
        self.assertIn("/x/v2/space/archive/cursor", by_endpoint)

        for endpoint in ("/x/space/wbi/acc/info", "/x/space/wbi/arc/search", "/x/v2/space/archive/cursor"):
            path, hdrs = by_endpoint[endpoint]
            hdr_map = {k.lower(): v for k, v in hdrs}
            self.assertEqual(hdr_map.get("origin"), "https://space.bilibili.com")
            self.assertEqual(hdr_map.get("referer"), "https://space.bilibili.com/12345")
            self.assertEqual(hdr_map.get("accept-encoding"), "gzip, deflate, br, zstd")
            self.assertIn("DedeUserID=1", hdr_map.get("cookie", ""))
            self.assertNotIn("bili_ticket", hdr_map.get("cookie", ""))
            self.assertNotIn("x-bili-device-req-json", hdr_map)
            if "connection" in hdr_map:
                self.assertNotIn("keep-alive", hdr_map["connection"].lower())

        arc_path = by_endpoint["/x/space/wbi/arc/search"][0]
        self.assertIn("w_rid=", arc_path)
        self.assertIn("wts=", arc_path)
        self.assertIn("dm_img_str=", arc_path)
        self.assertNotIn("+", arc_path)

        cursor_path = by_endpoint["/x/v2/space/archive/cursor"][0]
        self.assertIn("appkey=", cursor_path)
        self.assertIn("sign=", cursor_path)

        card_hdrs = {k.lower(): v for k, v in by_endpoint["/x/web-interface/card"][1]}
        self.assertIn("buvid3=anon_b3", card_hdrs.get("cookie", ""))
        self.assertNotIn("bili_ticket", card_hdrs.get("cookie", ""))

    async def test_space_view_real_async_session_tier3_degraded(self):
        seen_paths: list[str] = []

        def handler(path: str, headers: list[tuple[str, str]]):
            seen_paths.append(path)
            if path.startswith("/x/space/wbi/acc/info"):
                return 200, {"code": -352, "message": "risk"}
            if path.startswith("/x/web-interface/card"):
                return 200, {"code": 0, "data": {"card": {"mid": "12345", "name": "MikuChan", "face": "", "sign": ""}}}
            if path.startswith("/x/space/wbi/arc/search"):
                return 200, {"code": -352, "message": "risk"}
            if path.startswith("/x/v2/space/archive/cursor"):
                return 200, {"code": 0, "data": {"count": 0, "item": []}}
            if path.startswith("/x/series/recArchivesByKeywords"):
                return 200, {"code": 0, "data": {"archives": [], "page": {"total": 0}}}
            return 404, {"code": -404}

        server, thread = self._start_server(handler)
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with (
                patch.object(user, "Api", self._make_loopback_api_cls(base_url)),
                patch.object(
                    api_client, "get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")
                ),
                patch.object(api_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
                patch.object(views_space, "cache_minutes", return_value=0),
            ):
                async with app.test_request_context("/space/12345"):
                    resp = await views_space.space_view("12345")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Degraded"), "risk-control")
        tier3_paths = [p for p in seen_paths if p.startswith("/x/series/recArchivesByKeywords")]
        self.assertEqual(len(tier3_paths), 1)
        self.assertIn("orderby=pubdate", tier3_paths[0])
        self.assertIn("dm_img_str=", tier3_paths[0])

    async def test_space_degraded_and_load_failed_banners_include_retry_button(self):
        uinfo = {"mid": 12345, "name": "MikuChan", "face": "", "sign": ""}
        uvids = {"list": {"vlist": []}, "page": {"count": 0, "pn": 1, "ps": 30}}

        for flags in ({"degraded": True, "load_failed": False}, {"degraded": False, "load_failed": True}):
            with self.subTest(**flags):
                async with app.test_request_context("/space/12345"):
                    html = await render_template_with_theme(
                        "space.html",
                        uinfo=uinfo,
                        uvids=uvids,
                        **flags,
                    )
                self.assertIn('data-error-action="retry"', html)
                self.assertIn("Retry", html)

    async def test_paginated_and_search_partial_video_failure_preserves_profile_and_classifies_risk(self):
        from miku.api.exceptions import ResponseCodeException

        uinfo = {"mid": 12345, "name": "MikuChan", "face": "", "sign": ""}
        cases = [
            ("/space/12345?i=2", ResponseCodeException(-352, "risk"), "risk-control", True, False),
            ("/space/12345?q=miku", RuntimeError("network"), None, False, True),
        ]
        for path, exc, expected_header, expected_degraded, expected_load_failed in cases:
            with self.subTest(path=path):
                recover_mock = AsyncMock()
                render_mock = AsyncMock(return_value="<html>ok</html>")
                with (
                    patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
                    patch.object(user.User, "get_videos", AsyncMock(side_effect=exc)),
                    patch.object(views_space, "_recover_space_profile", recover_mock),
                    patch.object(views_space, "cache_minutes", return_value=0),
                    patch.object(views_space, "render_template_with_theme", render_mock),
                ):
                    async with app.test_request_context(path):
                        resp = await views_space.space_view("12345")

                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.get("X-Degraded"), expected_header)
                recover_mock.assert_not_awaited()
                kwargs = render_mock.await_args.kwargs
                self.assertEqual(kwargs["uinfo"], uinfo)
                self.assertEqual(kwargs["degraded"], expected_degraded)
                self.assertEqual(kwargs["load_failed"], expected_load_failed)

    async def test_paginated_empty_dict_profile_triggers_recovery(self):
        recovered = {"mid": 12345, "name": "RecoveredChan", "face": "", "sign": ""}
        recover_mock = AsyncMock(return_value=recovered)
        render_mock = AsyncMock(return_value="<html>ok</html>")
        with (
            patch.object(user.User, "get_user_info", AsyncMock(return_value={})),
            patch.object(user.User, "get_videos", AsyncMock(return_value={"list": {"vlist": []}})),
            patch.object(views_space, "_recover_space_profile", recover_mock),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "render_template_with_theme", render_mock),
        ):
            async with app.test_request_context("/space/12345?i=2"):
                resp = await views_space.space_view("12345")

        self.assertEqual(resp.status_code, 200)
        recover_mock.assert_awaited_once_with("12345")
        self.assertEqual(render_mock.await_args.kwargs["uinfo"], recovered)

    async def test_normalize_author_articles_and_render_author_view_with_malformed_payload(self):
        uinfo = {"mid": 12345, "name": "MikuAuthor", "face": "", "sign": ""}
        malformed_articles = {
            "pn": True,
            "ps": 0,
            "count": -5,
            "articles": [
                "not-a-dict",
                {
                    "id": 9876,
                    "title": "Partial Article",
                    "publish_time": None,
                    "image_urls": None,
                    "author": None,
                    "stats": None,
                },
            ],
        }
        normalized = views_space._normalize_author_articles(malformed_articles, pn=2, ps=20, uinfo=uinfo)
        self.assertEqual(normalized["pn"], 2)
        self.assertEqual(normalized["ps"], 1)
        self.assertEqual(normalized["count"], 0)
        self.assertEqual(len(normalized["articles"]), 1)
        art = normalized["articles"][0]
        self.assertEqual(art["author"], {"name": "MikuAuthor", "mid": 12345})
        self.assertEqual(art["stats"]["view"], "")
        self.assertEqual(art["image_urls"], [])

        client = app.test_client()
        with (
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(
                views_space,
                "cache_get",
                AsyncMock(return_value={"uinfo": uinfo, "uarticles": malformed_articles}),
            ),
        ):
            resp = await client.get("/author/12345")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("Partial Article", body)
        self.assertIn("MikuAuthor", body)

    async def test_space_view_shallow_copy_isolates_cached_uvids_without_deepcopy(self):
        import copy as copy_mod

        uinfo = {"mid": 54321, "name": "ShallowCreator", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        original_vlist = [
            {
                "bvid": f"BV1sp00000{i:02d}",
                "title": f"Vid {i}",
                "author": "" if i % 2 == 0 else "ExistingAuthor",
            }
            for i in range(30)
        ]
        cached_uvids = {
            "list": {"vlist": original_vlist, "tlist": {"1": {"count": 30}}},
            "page": {"pn": "1", "ps": "30", "count": "30"},
        }
        snapshot_before = copy_mod.deepcopy(cached_uvids)
        captured = {}

        async def fake_render(template, **kwargs):
            captured.update(kwargs)
            return "<html>ok</html>"

        with (
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(views_space, "_read_space_data", AsyncMock(return_value=(uinfo, cached_uvids))),
            patch.object(views_space, "render_template_with_theme", fake_render),
            patch("copy.deepcopy", side_effect=AssertionError("deepcopy should not be called")),
        ):
            async with app.test_request_context("/space/54321"):
                resp = await views_space.space_view("54321")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(cached_uvids, snapshot_before)
        self.assertEqual(len(cached_uvids["list"]["vlist"]), 30)
        self.assertEqual(cached_uvids["list"]["vlist"][0]["author"], "")
        self.assertEqual(cached_uvids["page"]["ps"], "30")

        rendered_uvids = captured["uvids"]
        self.assertEqual(len(rendered_uvids["list"]["vlist"]), 28)
        self.assertEqual(rendered_uvids["page"], {"pn": 1, "ps": 28, "count": 30})
        self.assertEqual(rendered_uvids["list"]["vlist"][0]["author"], "ShallowCreator")
        self.assertIsNot(rendered_uvids["list"]["vlist"][0], original_vlist[0])
        # Entries with existing author are shared (copy-on-write)
        self.assertIs(rendered_uvids["list"]["vlist"][1], original_vlist[1])
        self.assertFalse(hasattr(views_space, "copy"))

    async def test_read_view_batches_mget_and_skips_duplicate_cache_lookup_in_scrape(self):
        mget_mock = AsyncMock(return_value=[None, None])
        get_mock = AsyncMock(side_effect=AssertionError("cache_get should not be called when cache_mget is active"))
        set_mock = AsyncMock()
        render = AsyncMock(return_value="<html>ok</html>")

        fake_client = FakeHttpClient(
            response=FakeHttpResponse(
                200,
                text="<html><body>article</body></html>",
                url="https://www.bilibili.com/read/cv999",
            )
        )

        with (
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(views_space, "cache_mget", mget_mock),
            patch.object(views_space, "cache_get", get_mock),
            patch.object(views_space, "cache_set", set_mock),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=fake_client)),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value=None)),
            patch.object(views_space, "article_to_html", return_value="<p>hello</p>"),
            patch.object(
                views_space,
                "get_article_info",
                return_value={"title": "Batched Article", "author": {"name": "Author", "mid": 0}},
            ),
            patch.object(views_space.article.Article, "get_info", AsyncMock(return_value={})),
            patch.object(views_space, "_fetch_article_comments", AsyncMock(return_value=({}, "999", 12, False, False))),
            patch.object(views_space, "render_template_with_theme", render),
        ):
            async with app.test_request_context("/read/cv999"):
                resp = await views_space.read_view("cv999")

        self.assertEqual(resp.status_code, 200)
        mget_mock.assert_awaited_once()
        self.assertEqual(mget_mock.await_args.args[0], ("cv:opus:999", "read:data:v2:cv999:cv"))
        get_mock.assert_not_awaited()
        self.assertGreaterEqual(set_mock.await_count, 1)

    async def test_user_get_videos_fallback_guards_malformed_stat_pic_and_page(self):
        from miku.api import user as api_user

        payload = {
            "archives": [
                {
                    "aid": 1,
                    "bvid": "BV1xx411c7mD",
                    "title": "Malformed Archive",
                    "pic": 12345,
                    "duration": 60,
                    "pubdate": 1700000000,
                    "stat": "not-a-dict",
                    "author": "Miku",
                },
                {
                    "aid": 2,
                    "bvid": "BV1xx411c7mE",
                    "title": "Valid Archive",
                    "pic": "http://i0.hdslb.com/a.jpg",
                    "duration": 90,
                    "pubdate": 1700000001,
                    "stat": {"view": 10, "reply": 2},
                    "author": "Miku",
                },
            ],
            "page": "not-a-dict",
        }

        class FakeFallbackApi:
            def __init__(self, *args, **kwargs):
                pass

            def update_params(self, **kwargs):
                return self

            @property
            async def result(self):
                return payload

        u = api_user.User(12345)
        with patch.object(api_user, "Api", FakeFallbackApi):
            res = await u.get_videos_fallback()

        vlist = res["list"]["vlist"]
        self.assertEqual(len(vlist), 2)
        self.assertEqual(vlist[0]["pic"], "")
        self.assertEqual(vlist[0]["play"], 0)
        self.assertEqual(vlist[0]["comment"], 0)
        self.assertEqual(vlist[1]["pic"], "https://i0.hdslb.com/a.jpg")
        self.assertEqual(res["page"]["count"], 2)

    async def test_read_view_rejects_zero_article_and_opus_ids(self):
        client = app.test_client()
        for path in ("/read/cv0", "/read/cv00", "/read/mobile/0", "/opus/0", "/opus/00"):
            with self.subTest(path=path):
                resp = await client.get(path)
                self.assertEqual(resp.status_code, 404)

    async def test_read_view_canonicalizes_mobile_and_uppercase_cid_for_links_and_cache(self):
        from miku.core import rate_limit

        cached_article = {
            "arinfo": {
                "title": "Mobile Article",
                "publish_time": 1700000000,
                "stats": {"view": 10, "like": 1, "reply": 0, "coin": 0, "favorite": 0, "share": 0},
                "author": {"name": "Miku", "mid": 39, "face": ""},
            },
            "content": "<p>Hello</p>",
        }
        client = app.test_client()
        for path in ("/read/mobile/12345", "/read/mobile/cv12345", "/read/CV12345"):
            with self.subTest(path=path):
                mget_mock = AsyncMock(return_value=[None, cached_article])
                with (
                    patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
                    patch.object(views_space, "cache_minutes", return_value=10),
                    patch.object(views_space, "cache_mget", mget_mock),
                    patch.object(
                        views_space,
                        "_fetch_article_comments",
                        AsyncMock(return_value=({"page": {"count": 0}, "replies": []}, "12345", 12, False, False)),
                    ),
                ):
                    resp = await client.get(path)
                self.assertEqual(resp.status_code, 200)
                body = await resp.get_data(as_text=True)
                self.assertEqual(mget_mock.await_args.args[0], ("cv:opus:12345", "read:data:v2:cv12345:cv"))
                self.assertIn("https://www.bilibili.com/read/cv12345", body)
                self.assertNotIn("https://www.bilibili.com/read/12345", body)

    async def test_author_view_validates_uinfo_recovers_falls_back_to_stale_and_hardens_macro(self):
        from miku.state import render_template_with_theme

        # 1. Invalid uinfo (None, [], {}) with failed recovery and no stale cache returns themed error.html (500)
        for bad_uinfo in (None, [], {}):
            with self.subTest(bad_uinfo=bad_uinfo):
                with (
                    patch.object(views_space, "cache_minutes", return_value=0),
                    patch.object(user.User, "get_user_info", AsyncMock(return_value=bad_uinfo)),
                    patch.object(user.User, "get_articles", AsyncMock(return_value={"articles": []})),
                    patch.object(
                        user.User, "get_opus_articles", AsyncMock(return_value={"items": [], "has_more": False})
                    ),
                ):
                    client = app.test_client()
                    resp = await client.get("/author/12345")
                    body = await resp.get_data(as_text=True)
                self.assertEqual(resp.status_code, 500)
                self.assertIn("Space load failed", body)

        # 2. Transient empty/non-dict uinfo recovers via singleflight profile recovery -> HTTP 200
        recovered_uinfo = {"mid": 12345, "name": "Recovered Author", "face": "", "sign": ""}
        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(user.User, "get_user_info", AsyncMock(side_effect=[[], recovered_uinfo])),
            patch.object(user.User, "get_articles", AsyncMock(return_value={"articles": []})),
            patch.object(user.User, "get_opus_articles", AsyncMock(return_value={"items": [], "has_more": False})),
        ):
            client = app.test_client()
            resp_rec = await client.get("/author/12345")
            body_rec = await resp_rec.get_data(as_text=True)
        self.assertEqual(resp_rec.status_code, 200)
        self.assertIn("Recovered Author", body_rec)

        # 3. Failed recovery falls back to stale cache with X-Cache: STALE and X-Degraded headers
        stale_payload = {
            "uinfo": {"mid": 12345, "name": "Stale Author", "face": "", "sign": ""},
            "uarticles": {"articles": []},
        }
        with (
            patch.object(views_space, "cache_minutes", return_value=15),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_get_stale", AsyncMock(return_value=(stale_payload, True))),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=None)),
            patch.object(user.User, "get_articles", AsyncMock(return_value={"articles": []})),
            patch.object(user.User, "get_opus_articles", AsyncMock(return_value={"items": [], "has_more": False})),
        ):
            client = app.test_client()
            resp_stale = await client.get("/author/12345")
            body_stale = await resp_stale.get_data(as_text=True)
        self.assertEqual(resp_stale.status_code, 200)
        self.assertEqual(resp_stale.headers.get("X-Cache"), "STALE")
        self.assertEqual(resp_stale.headers.get("X-Degraded"), "risk-control")
        self.assertIn("Stale Author", body_stale)

        # 4. Rendering author.html (creator_head_meta + creator_profile_header) with None or [] never raises UndefinedError
        for non_dict in (None, [], {"mid": 1, "name": "Ok", "level_info": ["bad"]}):
            with self.subTest(macro_uinfo=non_dict):
                async with app.test_request_context("/author/12345"):
                    rendered = await render_template_with_theme(
                        "author.html",
                        uinfo=non_dict,
                        uarts={"articles": [], "count": 0, "pn": 1, "ps": 20},
                        sort="publish_time",
                    )
                self.assertIn("MikuInvidious", rendered)

    async def test_author_view_combines_equal_ttl_writes_and_overlaps_distinct_ttl_writes(self):
        import asyncio

        uinfo = {"mid": 777, "name": "Writer", "face": ""}
        articles = {"articles": [{"id": 1001, "title": "Art 1"}]}
        opus_items = [{"opus_id": "888001", "content": "Art 1"}]
        cached_opus = {"items": opus_items, "pages_fetched": 1, "offset": "", "has_more": False}
        render = AsyncMock(return_value="<html>author</html>")

        async def fake_cache_get(key, max_age):
            if key == "author:opus:v1:777":
                return cached_opus
            return None

        # Case 1: equal TTLs with warm opus cache -> single cache_mset combining opus_map + author payload
        mset_equal = AsyncMock()
        set_equal = AsyncMock()
        with (
            patch.object(views_space, "cache_minutes", return_value=15),
            patch.object(views_space, "cache_get", side_effect=fake_cache_get),
            patch.object(views_space, "cache_mset", mset_equal),
            patch.object(views_space, "cache_set", set_equal),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(
                user.User, "get_articles", AsyncMock(return_value={"articles": [{"id": 1001, "title": "Art 1"}]})
            ),
            patch.object(views_space, "render_template_with_theme", render),
        ):
            async with app.test_request_context("/author/777"):
                resp_eq = await views_space.author_view("777")
            if views_space._background_tasks:
                await asyncio.gather(*list(views_space._background_tasks))

        self.assertEqual(resp_eq.status_code, 200)
        mset_equal.assert_awaited_once()
        written_equal = mset_equal.await_args.args[0]
        self.assertIn("cv:opus:1001", written_equal)
        self.assertIn("author:data:v2:777", written_equal)
        set_equal.assert_not_awaited()

        # Case 2: distinct TTLs with warm opus cache -> warm_entries via cache_mset and author payload via cache_set
        mset_diff = AsyncMock()
        set_diff = AsyncMock()

        def distinct_minutes(name, default=0):
            return 30 if name == "article_minutes" else 10

        with (
            patch.object(views_space, "cache_minutes", side_effect=distinct_minutes),
            patch.object(views_space, "cache_get", side_effect=fake_cache_get),
            patch.object(views_space, "cache_mset", mset_diff),
            patch.object(views_space, "cache_set", set_diff),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user.User, "get_articles", AsyncMock(return_value=articles)),
            patch.object(views_space, "render_template_with_theme", render),
        ):
            async with app.test_request_context("/author/777"):
                resp_diff = await views_space.author_view("777")
            if views_space._background_tasks:
                await asyncio.gather(*list(views_space._background_tasks))

        self.assertEqual(resp_diff.status_code, 200)
        mset_diff.assert_awaited_once()
        self.assertEqual(mset_diff.await_args.args[1], 30 * 60)
        set_diff.assert_awaited_once()
        self.assertEqual(set_diff.await_args.args[2], 10 * 60)

    async def test_filtered_space_queries_skip_unfiltered_fallback_and_do_not_poison_redis(self):
        import miku.state as miku_state
        from miku.api.exceptions import ResponseCodeException
        from miku.services.cache import versioned_key

        fake_redis = FakeRedis()
        uinfo = {"mid": 42, "name": "FilteredCreator", "sign": "", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        fallback_mock = AsyncMock(
            return_value={
                "list": {"vlist": [{"bvid": "BV1wrong1", "title": "Wrong Category", "created": 1}]},
                "page": {"count": 1, "pn": 1, "ps": 30},
            }
        )

        # Case 1: arc/search returns v_voucher risk-gated empty payload for order=click, tid=3 -> fallback not called, Redis not poisoned
        gated_api = MagicMock()
        gated_api.update_params.return_value = gated_api
        gated_api.result = AsyncMock(
            return_value={"list": {"vlist": []}, "page": {"count": 0}, "v_voucher": "voucher_test"}
        )()

        user._risk_cooldowns.reset()
        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user, "Api", return_value=gated_api),
            patch.object(user.User, "get_videos_fallback", fallback_mock),
        ):
            _, uvids_res, local_degraded, _ = await views_space._fetch_space_upstream(
                42, pn=1, ps=30, cache_ttl=600, order="click", tid=3
            )

        self.assertEqual(uvids_res["list"]["vlist"], [])
        self.assertTrue(local_degraded)
        fallback_mock.assert_not_awaited()
        self.assertNotIn(versioned_key("space:data:42:o=click:t=3"), fake_redis.store)

        # Case 2: arc/search raises -352 risk error for order=click, tid=3 -> fallback not called, Redis not poisoned
        class _RiskApi:
            def update_params(self, **kwargs):
                return self

            @property
            def result(self):
                async def _raise():
                    raise ResponseCodeException(-352, "risk")

                return _raise()

        user._risk_cooldowns.reset()
        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user, "Api", return_value=_RiskApi()),
            patch.object(user.User, "get_videos_fallback", fallback_mock),
        ):
            _, uvids_res2, local_degraded2, _ = await views_space._fetch_space_upstream(
                42, pn=1, ps=30, cache_ttl=600, order="click", tid=3
            )

        self.assertEqual(uvids_res2["list"]["vlist"], [])
        self.assertTrue(local_degraded2)
        fallback_mock.assert_not_awaited()
        self.assertNotIn(versioned_key("space:data:42:o=click:t=3"), fake_redis.store)

        # Case 3: default unfiltered pubdate + tid=0 still uses get_videos_fallback when arc/search is in cooldown
        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user.User, "get_videos_app_cursor", AsyncMock(return_value=None)),
            patch.object(user.User, "get_videos_fallback", fallback_mock),
        ):
            _, uvids_default, _, _ = await views_space._fetch_space_upstream(
                42, pn=1, ps=30, cache_ttl=600, order="pubdate", tid=0
            )

        self.assertEqual(len(uvids_default["list"]["vlist"]), 1)
        fallback_mock.assert_awaited_once()
        user._risk_cooldowns.reset()

    async def test_valid_empty_filtered_space_preserves_tlist_and_caches_without_degraded_warning(self):
        import miku.state as miku_state
        from miku.app import app
        from miku.services.cache import versioned_key

        fake_redis = FakeRedis()
        uinfo = {"mid": 42, "name": "FilteredCreator", "sign": "", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        tlist = {"3": {"tid": 3, "count": 5, "name": "Music"}, "4": {"tid": 4, "count": 2, "name": "Gaming"}}
        valid_empty_payload = {
            "list": {"vlist": [], "tlist": tlist},
            "page": {"count": 0, "pn": 1, "ps": 30},
        }
        empty_ok_api = MagicMock()
        empty_ok_api.update_params.return_value = empty_ok_api
        empty_ok_api.result = AsyncMock(return_value=valid_empty_payload)()

        user._risk_cooldowns.reset()
        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user, "Api", return_value=empty_ok_api),
            patch.object(views_space, "cache_minutes", return_value=10),
        ):
            async with app.test_request_context("/space/42?tid=99"):
                resp = await views_space.space_view("42")

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("X-Degraded", resp.headers)
        html = await resp.get_data(as_text=True)
        self.assertIn("Music", html)
        self.assertIn("Gaming", html)
        self.assertIn(versioned_key("space:data:42:o=pubdate:t=99"), fake_redis.store)

        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(side_effect=AssertionError("should hit cache"))),
            patch.object(user.User, "get_videos", AsyncMock(side_effect=AssertionError("should hit cache"))),
            patch.object(views_space, "cache_minutes", return_value=10),
        ):
            async with app.test_request_context("/space/42?tid=99"):
                cached_resp = await views_space.space_view("42")

        self.assertEqual(cached_resp.status_code, 200)
        self.assertNotIn("X-Degraded", cached_resp.headers)
        cached_html = await cached_resp.get_data(as_text=True)
        self.assertIn("Music", cached_html)

        no_tlist_api = MagicMock()
        no_tlist_api.update_params.return_value = no_tlist_api
        no_tlist_api.result = AsyncMock(
            return_value={"list": {"vlist": [], "tlist": None}, "page": {"count": 0, "pn": 1, "ps": 30}}
        )()
        user._risk_cooldowns.reset()
        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user, "Api", return_value=no_tlist_api),
        ):
            _, uvids_no_tlist, degraded_no_tlist, _ = await views_space._fetch_space_upstream(
                42, pn=1, ps=30, cache_ttl=600, order="click", tid=7
            )
        self.assertFalse(degraded_no_tlist)
        self.assertEqual(uvids_no_tlist["list"]["vlist"], [])
        self.assertNotIn(versioned_key("space:data:42:o=click:t=7"), fake_redis.store)
        user._risk_cooldowns.reset()

    async def test_article_cache_persists_and_parses_sig_key_fp(self):
        from miku.core.url_signing import get_signing_key_fingerprint

        fp = get_signing_key_fingerprint()
        parsed_with_fp = views_space._parse_cached_article(
            {"arinfo": {"title": "T"}, "content": "<p>ok</p>", "sig_key_fp": fp},
            None,
        )
        self.assertEqual(parsed_with_fp["sig_key_fp"], fp)

        parsed_legacy = views_space._parse_cached_article(
            {"arinfo": {"title": "T"}, "content": "<p>ok</p>"},
            None,
        )
        self.assertIsNone(parsed_legacy["sig_key_fp"])

        stored = {}

        async def fake_cache_set(key, val, _ttl):
            stored[key] = val

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.text = "<html><body>article</body></html>"
        fake_resp.url = "https://www.bilibili.com/read/cv999"
        fake_resp.aclose = AsyncMock()

        fake_client = MagicMock()
        fake_client.build_request = MagicMock(return_value=object())
        fake_client.send = AsyncMock(return_value=fake_resp)

        with (
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=fake_client)),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value=None)),
            patch.object(views_space, "article_to_html", return_value="<p>parsed</p>"),
            patch.object(views_space, "get_article_info", return_value={"title": "Saved", "author": {}}),
            patch.object(views_space.article.Article, "get_info", AsyncMock(return_value={})),
            patch.object(views_space, "cache_set", side_effect=fake_cache_set),
        ):
            outcome = await views_space._scrape_article_outcome(
                "cv999",
                "999",
                "https://www.bilibili.com/read/cv999",
                False,
                None,
                True,
                600,
                "article:cv:999",
                "cv:opus:999",
                {"Cookie": "buvid3=test"},
                prechecked_cache=True,
            )

        self.assertFalse(outcome["cache_hit"])
        self.assertEqual(stored["article:cv:999"]["sig_key_fp"], fp)

    async def test_fetch_space_upstream_caches_valid_empty_filtered_primary_when_cursor_fails(self):
        import miku.state as miku_state
        from miku.services.cache import versioned_key

        fake_redis = FakeRedis()
        uinfo = {"mid": 42, "name": "FilteredCreator", "sign": "", "face": "https://i0.hdslb.com/bfs/face/a.jpg"}
        tlist = {"3": {"tid": 3, "count": 0, "name": "Music"}}
        primary_payload = {
            "list": {"vlist": [], "tlist": tlist},
            "page": {"count": 0, "pn": 1, "ps": 30},
        }

        class _RoutingApi:
            def __init__(self, **kwargs):
                self._url = kwargs["url"]

            def update_params(self, **_kwargs):
                return self

            @property
            async def result(self):
                if "arc/search" in self._url:
                    return primary_payload
                if "archive/cursor" in self._url:
                    raise RuntimeError("cursor unavailable")
                raise AssertionError(f"Unexpected URL: {self._url}")

        user._risk_cooldowns.reset()
        self.addCleanup(user._risk_cooldowns.reset)
        with (
            patch.object(miku_state, "appredis", fake_redis),
            patch.object(user.User, "get_user_info", AsyncMock(return_value=uinfo)),
            patch.object(user, "Api", _RoutingApi),
        ):
            _, uvids, degraded, local_load_failed = await views_space._fetch_space_upstream(
                42, pn=1, ps=30, cache_ttl=600, order="click", tid=0
            )
        self.assertFalse(degraded)
        self.assertFalse(local_load_failed)
        self.assertEqual(uvids["list"]["tlist"], tlist)
        self.assertIn(versioned_key("space:data:42:o=click:t=0"), fake_redis.store)

    async def test_author_view_catches_singleflight_upstream_exceptions(self):
        import asyncio

        stale_payload = {
            "uinfo": {"mid": 555, "name": "Stale Writer", "face": "", "sign": ""},
            "uarticles": {"articles": []},
        }

        # 1. Profile exception with stale cache -> HTTP 200 STALE
        with (
            patch.object(views_space, "cache_minutes", return_value=15),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_get_stale", AsyncMock(return_value=(stale_payload, True))),
            patch.object(
                views_space,
                "get_user_profile_cached",
                AsyncMock(side_effect=RuntimeError("upstream -352")),
            ),
            patch.object(user.User, "get_articles", AsyncMock(return_value={"articles": []})),
            patch.object(views_space, "_ensure_valid_creator_profile", AsyncMock()) as mock_ensure,
        ):
            client = app.test_client()
            resp = await client.get("/author/555")
            body = await resp.get_data(as_text=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Cache"), "STALE")
        self.assertEqual(resp.headers.get("X-Degraded"), "risk-control")
        self.assertIn("Stale Writer", body)
        mock_ensure.assert_not_awaited()

        # 2. Articles exception with stale cache -> HTTP 200 STALE
        with (
            patch.object(views_space, "cache_minutes", return_value=15),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_get_stale", AsyncMock(return_value=(stale_payload, True))),
            patch.object(
                user.User,
                "get_user_info",
                AsyncMock(return_value={"mid": 555, "name": "Live Writer", "face": "", "sign": ""}),
            ),
            patch.object(user.User, "get_articles", AsyncMock(side_effect=RuntimeError("articles -352"))),
        ):
            client = app.test_client()
            resp_art = await client.get("/author/555")
            body_art = await resp_art.get_data(as_text=True)
        self.assertEqual(resp_art.status_code, 200)
        self.assertEqual(resp_art.headers.get("X-Cache"), "STALE")
        self.assertEqual(resp_art.headers.get("X-Degraded"), "risk-control")
        self.assertIn("Stale Writer", body_art)

        # 3. Upstream exception without stale cache -> HTTP 500 error.html
        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(
                views_space,
                "get_user_profile_cached",
                AsyncMock(side_effect=RuntimeError("upstream -352")),
            ),
            patch.object(user.User, "get_articles", AsyncMock(return_value={"articles": []})),
        ):
            client = app.test_client()
            resp_err = await client.get("/author/555")
            body_err = await resp_err.get_data(as_text=True)
        self.assertEqual(resp_err.status_code, 500)
        self.assertIn("Space load failed", body_err)

        # 4. Concurrent singleflight joiners both degrade cleanly to stale cache
        gate = asyncio.Event()

        async def slow_failing_profile(*_args, **_kwargs):
            await gate.wait()
            raise RuntimeError("coalesced failure")

        with (
            patch.object(views_space, "cache_minutes", return_value=15),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_get_stale", AsyncMock(return_value=(stale_payload, True))),
            patch.object(views_space, "get_user_profile_cached", side_effect=slow_failing_profile),
            patch.object(user.User, "get_articles", AsyncMock(return_value={"articles": []})),
        ):
            client = app.test_client()
            t1 = asyncio.create_task(client.get("/author/555"))
            t2 = asyncio.create_task(client.get("/author/555"))
            await asyncio.sleep(0.05)
            gate.set()
            r1, r2 = await asyncio.gather(t1, t2)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r1.headers.get("X-Cache"), "STALE")
        self.assertEqual(r2.headers.get("X-Cache"), "STALE")

    async def test_cv_article_export_propagates_opus_identity_and_fallback(self):
        opus_api_payload = {
            "item": {
                "basic": {"title": "Opus Export Title", "rid_str": ""},
                "modules": [
                    {
                        "module_type": "MODULE_TYPE_CONTENT",
                        "module_content": {
                            "paragraphs": [{"para_type": 1, "text": {"nodes": [{"word": {"words": "Export body"}}]}}]
                        },
                    }
                ],
            }
        }
        stripped_client = FakeHttpClient(
            response=FakeHttpResponse(
                200, text="<html><body>stripped</body></html>", url="https://www.bilibili.com/opus/999888"
            )
        )

        # 1. Cached cv:opus:<cvid> export with stripped HTML -> invokes Opus(999888).get_info() and returns HTTP 200
        opus_ids_called = []

        class _FakeOpus:
            def __init__(self, opus_id, credential=None):
                opus_ids_called.append(opus_id)

            async def get_info(self):
                return opus_api_payload

        async def fake_cache_mget(keys, _ttl):
            return [{"opus_id": "999888"}, None]

        with (
            patch.dict(views_space.appconf["render"], {"use_pandoc": True, "article_allowed_formats": ["markdown"]}),
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(views_space, "cache_mget", side_effect=fake_cache_mget),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_set", AsyncMock()),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=stripped_client)),
            patch.object(views_space, "article_to_html", return_value="<p>Failed to parse article content.</p>"),
            patch.object(views_space.opus, "Opus", _FakeOpus),
            patch.object(views_space, "opus_modules_to_html", return_value="<p>Export body</p>"),
            patch.object(
                views_space, "opus_detail_to_arinfo", return_value={"title": "Opus Export Title", "author": {}}
            ),
            patch.object(views_space, "_export_article_cached", AsyncMock(return_value="# Export body\n")),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "TEST-BUVID3"})),
            patch.object(views_space.asyncio, "sleep", AsyncMock()),
        ):
            client = app.test_client()
            resp = await client.get("/read/cv12345?format=markdown")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(opus_ids_called, [999888])
        self.assertIn('filename="article-12345.md"', resp.headers.get("Content-Disposition", ""))

        # 2. Uncached _resolve_cv_opus_id export with stripped HTML -> falls back to Opus API
        opus_ids_called.clear()
        with (
            patch.dict(views_space.appconf["render"], {"use_pandoc": True, "article_allowed_formats": ["markdown"]}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_mapped_opus_id", AsyncMock(return_value=None)),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value="777666")),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=stripped_client)),
            patch.object(views_space, "article_to_html", return_value="<p>Failed to parse article content.</p>"),
            patch.object(views_space.opus, "Opus", _FakeOpus),
            patch.object(views_space, "opus_modules_to_html", return_value="<p>Export body</p>"),
            patch.object(
                views_space, "opus_detail_to_arinfo", return_value={"title": "Opus Export Title", "author": {}}
            ),
            patch.object(views_space, "_export_article_cached", AsyncMock(return_value="# Export body\n")),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "TEST-BUVID3"})),
            patch.object(views_space.asyncio, "sleep", AsyncMock()),
        ):
            client = app.test_client()
            resp2 = await client.get("/read/cv22345?format=markdown")
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(opus_ids_called, [777666])

        # 3. HTTP redirect from /read/cv<id> to /opus/<id> with stripped HTML -> triggers Opus fallback
        opus_ids_called.clear()
        redirect_stripped_client = FakeHttpClient(
            response=FakeHttpResponse(
                200,
                text="<html><body>stripped</body></html>",
                url="https://www.bilibili.com/opus/555444",
            )
        )
        with (
            patch.dict(views_space.appconf["render"], {"use_pandoc": True, "article_allowed_formats": ["markdown"]}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_mapped_opus_id", AsyncMock(return_value=None)),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(return_value=None)),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=redirect_stripped_client)),
            patch.object(views_space, "article_to_html", return_value="<p>Failed to parse article content.</p>"),
            patch.object(views_space.opus, "Opus", _FakeOpus),
            patch.object(views_space, "opus_modules_to_html", return_value="<p>Export body</p>"),
            patch.object(
                views_space, "opus_detail_to_arinfo", return_value={"title": "Opus Export Title", "author": {}}
            ),
            patch.object(views_space, "_export_article_cached", AsyncMock(return_value="# Export body\n")),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "TEST-BUVID3"})),
            patch.object(views_space.asyncio, "sleep", AsyncMock()),
        ):
            client = app.test_client()
            resp3 = await client.get("/read/cv32345?format=markdown")
        self.assertEqual(resp3.status_code, 200)
        self.assertEqual(opus_ids_called, [555444])

        # 4. Successful HTML scrape on a resolved CV export -> calls opus.Opus metadata instead of article.Article
        opus_ids_called.clear()
        article_meta_mock = AsyncMock(side_effect=AssertionError("article.Article should not be called for Opus"))
        ok_client = FakeHttpClient(
            response=FakeHttpResponse(
                200,
                text="<html><body>ok</body></html>",
                url="https://www.bilibili.com/opus/666555",
            )
        )
        with (
            patch.dict(views_space.appconf["render"], {"use_pandoc": True, "article_allowed_formats": ["markdown"]}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_mapped_opus_id", AsyncMock(return_value="666555")),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=ok_client)),
            patch.object(views_space, "article_to_html", return_value="<p>Parsed OK</p>"),
            patch.object(views_space, "get_article_info", return_value={"title": "Parsed", "author": {}}),
            patch.object(views_space.opus, "Opus", _FakeOpus),
            patch.object(views_space.article.Article, "get_info", article_meta_mock),
            patch.object(views_space, "_export_article_cached", AsyncMock(return_value="# Parsed OK\n")),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "TEST-BUVID3"})),
        ):
            client = app.test_client()
            resp4 = await client.get("/read/cv42345?format=markdown")
        self.assertEqual(resp4.status_code, 200)
        self.assertEqual(opus_ids_called, [666555])
        article_meta_mock.assert_not_awaited()

    async def test_space_video_durations_normalized_across_api_tiers_and_view(self):
        from miku.media.transformers import format_optional_duration

        self.assertEqual(format_optional_duration("05:23"), "05:23")
        self.assertEqual(format_optional_duration(" 3:00 "), "3:00")
        self.assertEqual(format_optional_duration(323), "05:23")
        self.assertEqual(format_optional_duration("323"), "05:23")
        self.assertEqual(format_optional_duration(3661), "1:01:01")
        for empty_val in (None, "", "  ", 0, "0", -5, True, False, "invalid"):
            self.assertEqual(format_optional_duration(empty_val), "")

        uinfo = {"mid": 12345, "name": "DurCreator", "face": "", "sign": ""}
        legacy_cached_uvids = {
            "list": {
                "vlist": [
                    {"bvid": "BV1aa411c7m1", "title": "Primary Length", "length": "05:23", "play": 10, "created": 1},
                    {"bvid": "BV1aa411c7m2", "title": "Int Seconds", "duration": 323, "play": 10, "created": 1},
                    {"bvid": "BV1aa411c7m3", "title": "Long Video", "duration": 3661, "play": 10, "created": 1},
                    {"bvid": "BV1aa411c7m4", "title": "Zero Duration", "duration": 0, "play": 10, "created": 1},
                ]
            },
            "page": {"pn": 1, "ps": 28, "count": 4},
        }
        with (
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(views_space, "_read_space_data", AsyncMock(return_value=(uinfo, legacy_cached_uvids))),
        ):
            client = app.test_client()
            resp = await client.get("/space/12345")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn('data-duration="05:23"', body)
        self.assertIn('data-duration="1:01:01"', body)
        self.assertNotIn('data-duration="323"', body)
        self.assertNotIn('data-duration="3661"', body)
        self.assertNotIn(">00:00<", body)

        u = user.User(12345)
        user.reset_risk_cooldowns()
        primary_payload = {
            "list": {"vlist": [{"bvid": "BV1aa411c7m1", "title": "Primary", "length": "05:23"}]},
            "page": {"count": 1, "pn": 1, "ps": 20},
        }
        with patch.object(user, "Api", FakeApi.factory(response=primary_payload)):
            res_primary = await u.get_videos(pn=1, ps=20)
        self.assertEqual(res_primary["list"]["vlist"][0]["duration"], "05:23")

        cursor_payload = {
            "count": 1,
            "has_next": False,
            "item": [
                {"goto": "av", "param": "170001", "bvid": "BV1aa411c7m2", "title": "Cursor", "duration": 323},
            ],
        }
        with patch.object(user, "Api", FakeApi.factory(response=cursor_payload)):
            res_cursor = await u.get_videos_app_cursor(ps=20)
        self.assertEqual(res_cursor["list"]["vlist"][0]["duration"], "05:23")

        fallback_payload = {
            "archives": [
                {"aid": 170002, "bvid": "BV1aa411c7m3", "title": "Fallback", "duration": 3661, "stat": {}},
            ],
            "page": {"total": 1},
        }
        with patch.object(user, "Api", FakeApi.factory(response=fallback_payload)):
            res_fallback = await u.get_videos_fallback(pn=1, ps=20)
        self.assertEqual(res_fallback["list"]["vlist"][0]["duration"], "1:01:01")


if __name__ == "__main__":
    unittest.main()
