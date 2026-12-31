# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for comment component and pagination endpoints."""

import asyncio
import os
import time
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import urlparse

import miku.api.comment as api_comment
import miku.services.cache as svc_cache
import miku.services.comments as svc_comments
import miku.ui.filters  # noqa: F401
import miku.views.audio as views_audio
import miku.views.space as views_space
import miku.views.video as views_video
from fake_api import FakeApi
from fake_redis import FakeRedis
from miku.api.cooldown import SURFACE_REPLY_WBI_MAIN, RiskCooldownTracker
from miku.api.exceptions import NetworkException, ResponseCodeException
from miku.core.config import CACHE_STALE_GRACE_SECONDS, get_default_config
from miku.state import app


class _FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_api_router(handler):
    class FakeApi:
        def __init__(self, url, **kwargs):
            self.url = url
            self.kwargs = kwargs
            self.params = {}

        def update_params(self, **params):
            self.params.update(params)
            return self

        @property
        def result(self):
            return handler(self.url, self.params, self.kwargs)

    return FakeApi


class CommentPaginationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        api_comment.reset_risk_cooldowns()
        self.addCleanup(api_comment.reset_risk_cooldowns)

    async def test_meta_more_returns_503_on_upstream_failure(self):
        with (
            patch("miku.views.video.comment.get_comments", AsyncMock(side_effect=TimeoutError("upstream timeout"))),
            patch("miku.views.video.render_template_with_theme", AsyncMock(return_value="rendered_error_comments")),
        ):
            async with app.test_request_context("/api/component/comments/BV1xx411c7xx/0/more?next=offset1"):
                result = await views_video.api_component_meta_more("BV1xx411c7xx", 0)
                self.assertIsInstance(result, tuple)
                self.assertEqual(result[1], 503)
                self.assertEqual(result[0], "rendered_error_comments")

    async def test_meta_more_returns_200_on_success(self):
        mock_comments = {
            "page": {"count": 1},
            "replies": [{"rpid": 123}],
            "next_offset": "offset2",
            "is_end": False,
        }
        with (
            patch("miku.views.video.comment.get_comments", AsyncMock(return_value=mock_comments)),
            patch("miku.views.video.render_template_with_theme", AsyncMock(return_value="rendered_comments")),
        ):
            async with app.test_request_context("/api/component/comments/BV1xx411c7xx/0/more?next=offset1"):
                result = await views_video.api_component_meta_more("BV1xx411c7xx", 0)
                self.assertEqual(result, "rendered_comments")

    async def test_get_comments_keeps_first_response_when_retry_budget_exhausted(self):
        first_data = {
            "cursor": {"all_count": 5, "is_end": True, "pagination_reply": {"next_offset": ""}},
            "top_replies": [{"rpid": 1}],
            "replies": [],
        }

        async def slow_first_fetch(*_args, **_kwargs):
            await asyncio.sleep(0.06)
            return first_data

        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(api_comment, "_fetch_comment_page", AsyncMock(side_effect=slow_first_fetch)) as mock_fetch,
        ):
            res = await api_comment.get_comments(
                "BV1xx411c7xx",
                api_comment.CommentResourceType.VIDEO,
                1,
                api_comment.OrderType.LIKE,
                timeout=0.08,
            )

        self.assertEqual(mock_fetch.await_count, 1)
        self.assertEqual([r["rpid"] for r in res["replies"]], [1])

    async def test_get_comments_filters_non_dict_and_non_list_replies(self):
        payload = {
            "cursor": {"all_count": 3, "is_end": True, "pagination_reply": {"next_offset": ""}},
            "top_replies": [None, "bad", {"rpid": 10, "content": {"message": "Pinned"}}],
            "replies": [123, ["nested"], {"rpid": 10}, {"rpid": 20, "content": {"message": "Normal"}}],
        }
        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(api_comment, "_fetch_comment_page", AsyncMock(return_value=payload)),
        ):
            res = await api_comment.get_comments(
                "BV1xx411c7xx",
                api_comment.CommentResourceType.VIDEO,
                1,
                api_comment.OrderType.LIKE,
            )

        self.assertEqual([r["rpid"] for r in res["replies"]], [10, 20])
        self.assertTrue(res["replies"][0].get("isTop"))
        self.assertNotIn("isTop", res["replies"][1])

        non_list_payload = {
            "cursor": {"all_count": 1, "is_end": True, "pagination_reply": {"next_offset": ""}},
            "top_replies": "not-a-list",
            "replies": {"not": "a-list"},
        }
        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(api_comment, "_fetch_comment_page", AsyncMock(return_value=non_list_payload)),
        ):
            res2 = await api_comment.get_comments(
                "BV1xx411c7xx",
                api_comment.CommentResourceType.VIDEO,
                1,
                api_comment.OrderType.TIME,
            )

        self.assertEqual(res2["replies"], [])

    async def test_get_comments_handles_malformed_cursor_pagination_and_rpid(self):
        malformed_payload = {
            "cursor": ["not-a-dict"],
            "top_replies": [
                {"rpid": 1, "content": {"message": "Pinned 1"}},
                {"rpid": [1, 2], "content": {"message": "Unhashable list rpid"}},
                {"rpid": {"a": 1}, "content": {"message": "Unhashable dict rpid"}},
                {"content": {"message": "Missing rpid 1"}},
                {"rpid": None, "content": {"message": "None rpid 1"}},
                {"rpid": "", "content": {"message": "Empty str rpid 1"}},
                {"rpid": True, "content": {"message": "Bool True rpid"}},
                {"rpid": False, "content": {"message": "Bool False rpid"}},
            ],
            "replies": [
                {"rpid": 1, "content": {"message": "Duplicate of pinned 1"}},
                {"rpid": 0, "content": {"message": "Zero int rpid"}},
                {"rpid": "abc", "content": {"message": "Str rpid"}},
                {"rpid": "abc", "content": {"message": "Duplicate str rpid"}},
                {"content": {"message": "Missing rpid 2"}},
                {"rpid": None, "content": {"message": "None rpid 2"}},
                {"rpid": "", "content": {"message": "Empty str rpid 2"}},
            ],
        }
        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(api_comment, "_fetch_comment_page", AsyncMock(return_value=malformed_payload)),
        ):
            res = await api_comment.get_comments(
                "BV1xx411c7xx",
                api_comment.CommentResourceType.VIDEO,
                1,
                api_comment.OrderType.LIKE,
            )

        self.assertEqual(res["page"]["count"], 0)
        self.assertEqual(res["next_offset"], "")
        self.assertTrue(res["is_end"])
        messages = [r["content"]["message"] for r in res["replies"]]
        self.assertEqual(
            messages,
            [
                "Pinned 1",
                "Unhashable list rpid",
                "Unhashable dict rpid",
                "Missing rpid 1",
                "None rpid 1",
                "Empty str rpid 1",
                "Bool True rpid",
                "Bool False rpid",
                "Zero int rpid",
                "Str rpid",
                "Missing rpid 2",
                "None rpid 2",
                "Empty str rpid 2",
            ],
        )

        bad_pagination_payload = {
            "cursor": {
                "all_count": "not-a-number",
                "is_end": False,
                "pagination_reply": "not-a-dict",
            },
            "replies": [{"rpid": 99}],
        }
        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(api_comment, "_fetch_comment_page", AsyncMock(return_value=bad_pagination_payload)),
        ):
            res_pag = await api_comment.get_comments(
                "BV1xx411c7xx",
                api_comment.CommentResourceType.VIDEO,
                1,
                api_comment.OrderType.TIME,
            )
        self.assertEqual(res_pag["page"]["count"], 0)
        self.assertEqual(res_pag["next_offset"], "")
        self.assertFalse(res_pag["is_end"])

        bad_offset_payload = {
            "cursor": {
                "all_count": -5,
                "is_end": False,
                "pagination_reply": {"next_offset": 12345},
            },
            "replies": [{"rpid": 100}],
        }
        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(api_comment, "_fetch_comment_page", AsyncMock(return_value=bad_offset_payload)),
        ):
            res_off = await api_comment.get_comments(
                "BV1xx411c7xx",
                api_comment.CommentResourceType.VIDEO,
                1,
                api_comment.OrderType.TIME,
            )
        self.assertEqual(res_off["page"]["count"], 0)
        self.assertEqual(res_off["next_offset"], "")

        first_empty = {
            "cursor": {"all_count": 5, "is_end": False, "pagination_reply": {"next_offset": ""}},
            "top_replies": [],
            "replies": [],
        }
        guest_bad_cursor = {
            "cursor": "malformed-guest-cursor",
            "replies": [{"rpid": 77, "content": {"message": "Guest reply"}}],
        }
        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(
                api_comment,
                "_fetch_comment_page",
                AsyncMock(side_effect=[first_empty, guest_bad_cursor]),
            ),
        ):
            res_guest = await api_comment.get_comments(
                "BV1xx411c7xx",
                api_comment.CommentResourceType.VIDEO,
                1,
                api_comment.OrderType.LIKE,
            )
        self.assertEqual([r["rpid"] for r in res_guest["replies"]], [77])
        self.assertEqual(res_guest["page"]["count"], 0)
        self.assertEqual(res_guest["next_offset"], "")

    async def test_get_comments_keeps_first_response_when_guest_retry_times_out(self):
        first_data = {
            "cursor": {"all_count": 5, "is_end": True, "pagination_reply": {"next_offset": ""}},
            "top_replies": [{"rpid": 1}],
            "replies": [],
        }

        async def fake_fetch(*_args, extra_params=None, **_kwargs):
            if extra_params:
                await asyncio.sleep(0.2)
            return first_data

        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(api_comment, "_fetch_comment_page", side_effect=fake_fetch),
        ):
            res = await api_comment.get_comments(
                "BV1xx411c7xx",
                api_comment.CommentResourceType.VIDEO,
                1,
                api_comment.OrderType.LIKE,
                timeout=0.08,
            )

        self.assertEqual([r["rpid"] for r in res["replies"]], [1])

    async def test_get_comments_propagates_first_attempt_timeout(self):
        async def slow_fetch(*_args, **_kwargs):
            await asyncio.sleep(0.2)
            return {}

        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(api_comment, "_fetch_comment_page", side_effect=slow_fetch),
        ):
            with self.assertRaises(TimeoutError):
                await api_comment.get_comments(
                    "BV1xx411c7xx",
                    api_comment.CommentResourceType.VIDEO,
                    1,
                    api_comment.OrderType.LIKE,
                    timeout=0.03,
                )

    async def test_get_comments_propagates_cancellation_on_guest_retry(self):
        first_data = {
            "cursor": {"all_count": 5, "is_end": True, "pagination_reply": {"next_offset": ""}},
            "top_replies": [],
            "replies": [],
        }
        with (
            patch.object(api_comment, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(
                api_comment,
                "_fetch_comment_page",
                AsyncMock(side_effect=[first_data, asyncio.CancelledError()]),
            ),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await api_comment.get_comments(
                    "BV1xx411c7xx", api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
                )

    async def test_fetch_comment_page_short_circuits_on_12002_and_12061(self):
        for code in (12002, 12061):
            with self.subTest(code=code):
                fake_api = FakeApi.factory(response=ResponseCodeException(code, "closed"))
                with patch.object(api_comment, "Api", fake_api):
                    with self.assertRaises(ResponseCodeException) as ctx:
                        await api_comment._fetch_comment_page(
                            12345,
                            api_comment.CommentResourceType.VIDEO.value,
                            3,
                            "",
                            {},
                            None,
                        )
                self.assertEqual(ctx.exception.code, code)
                self.assertEqual([call.kwargs.get("wbi") for call in fake_api.calls], [True])

    async def test_views_mark_12002_as_comments_closed(self):
        err = ResponseCodeException(12002, "当前页面评论功能已关闭")
        with (
            patch("miku.views.video.comment.get_comments", AsyncMock(side_effect=err)),
            patch("miku.views.video.render_template_with_theme", AsyncMock(return_value="ok")) as mock_render,
        ):
            async with app.test_request_context("/api/component/meta/BV1xx411c7xx/0"):
                await views_video.api_component_meta("BV1xx411c7xx", 0)
            self.assertTrue(mock_render.await_args.kwargs["comments_closed"])

        with patch("miku.views.space.comment.get_comments", AsyncMock(side_effect=err)):
            _, _, _, comments_closed, comments_failed = await views_space._fetch_article_comments({}, "12345", False)
            self.assertTrue(comments_closed)
            self.assertFalse(comments_failed)

    async def test_views_mark_upstream_error_as_comments_failed(self):
        err = RuntimeError("upstream timeout")
        with (
            patch("miku.views.video.get_comments_cached", AsyncMock(side_effect=err)),
            patch("miku.views.video.render_template_with_theme", AsyncMock(return_value="ok")) as mock_render,
        ):
            async with app.test_request_context("/api/component/meta/BV1xx411c7xx/0"):
                await views_video.api_component_meta("BV1xx411c7xx", 0)
            self.assertFalse(mock_render.await_args.kwargs["comments_closed"])
            self.assertTrue(mock_render.await_args.kwargs["comments_failed"])

        with patch("miku.views.space.get_comments_cached", AsyncMock(side_effect=err)):
            _, _, _, comments_closed, comments_failed = await views_space._fetch_article_comments({}, "12345", False)
            self.assertFalse(comments_closed)
            self.assertTrue(comments_failed)

    async def test_ensure_numeric_oid_accepts_au_prefixed_audio_ids(self):
        self.assertEqual(await api_comment._ensure_numeric_oid("au12345"), 12345)
        self.assertEqual(await api_comment._ensure_numeric_oid("AU67890"), 67890)
        self.assertEqual(await api_comment._ensure_numeric_oid("Au42"), 42)
        self.assertEqual(await api_comment._ensure_numeric_oid("av170001"), 170001)
        self.assertEqual(await api_comment._ensure_numeric_oid("AV170001"), 170001)
        self.assertEqual(await api_comment._ensure_numeric_oid("BV17x411w7KC"), 170001)
        for bad_oid in (True, False, 0, -1, 1.5, "au", "av0", "1_000", "²"):
            with self.subTest(bad_oid=bad_oid):
                with self.assertRaises(api_comment.ArgsException):
                    await api_comment._ensure_numeric_oid(bad_oid)

    async def test_audio_comment_pagination_and_sub_comments_accept_au_prefix(self):
        comments_payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [{"rpid": 999, "content": {"message": "audio comment"}}],
            "next_offset": "",
            "is_end": True,
        }
        sub_payload = {
            "page": {"count": 1, "num": 1, "size": 10},
            "replies": [{"rpid": 1001, "content": {"message": "audio reply"}}],
        }
        client = app.test_client()
        with (
            patch.object(api_comment, "get_comments", AsyncMock(return_value=comments_payload)) as mock_comments,
            patch.object(api_comment, "get_sub_comments", AsyncMock(return_value=sub_payload)) as mock_sub,
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="rendered")),
        ):
            r_more = await client.get("/api/component/comments/au12345/0/more?type=14&mode=2")
            r_sub = await client.get("/api/component/comments/au12345/999?type=14&page=1")

        self.assertEqual(r_more.status_code, 200)
        self.assertEqual(r_sub.status_code, 200)
        mock_comments.assert_awaited_once()
        mock_sub.assert_awaited_once()


class CommentCacheServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake_redis = FakeRedis()
        svc_comments.clear_comment_singleflight()
        self.addCleanup(svc_comments.clear_comment_singleflight)

        async def _get_stale(cache_name: str, max_age: float, stale_window: float = CACHE_STALE_GRACE_SECONDS):
            return await svc_cache.cache_get_stale(self.fake_redis, cache_name, max_age, stale_window)

        async def _set(cache_name: str, payload: dict, ttl: int):
            await svc_cache.cache_set(self.fake_redis, cache_name, payload, ttl)

        self._p_get = patch.object(svc_comments, "cache_get_stale", side_effect=_get_stale)
        self._p_set = patch.object(svc_comments, "cache_set", side_effect=_set)
        self._p_ttl = patch.object(svc_comments, "cache_minutes", return_value=5)
        self._p_get.start()
        self._p_set.start()
        self._p_ttl.start()
        self.addCleanup(self._p_get.stop)
        self.addCleanup(self._p_set.stop)
        self.addCleanup(self._p_ttl.stop)

    def test_comment_minutes_config_default_and_env_override(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("COMMENT_CACHE_MINUTES", None)
            self.assertEqual(get_default_config()["cache"]["comment_minutes"], 5)
        with patch.dict(os.environ, {"COMMENT_CACHE_MINUTES": "12"}, clear=False):
            self.assertEqual(get_default_config()["cache"]["comment_minutes"], 12)

    async def test_bv_and_av_ids_share_redis_cache_entry(self):
        payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [{"rpid": 101, "content": {"message": "hello"}}],
            "next_offset": "",
            "is_end": True,
        }
        upstream = AsyncMock(return_value=payload)
        render_mock = AsyncMock(return_value="rendered_meta")
        with (
            patch.object(api_comment, "get_comments", upstream),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            async with app.test_request_context("/api/component/meta/BV17x411w7KC/0"):
                await views_video.api_component_meta("BV17x411w7KC", 0)
            async with app.test_request_context("/api/component/meta/av170001/0"):
                await views_video.api_component_meta("av170001", 0)

        self.assertEqual(upstream.await_count, 1)
        self.assertEqual(render_mock.await_count, 2)
        self.assertEqual(render_mock.await_args_list[0].kwargs["vcomments"], payload)
        self.assertEqual(render_mock.await_args_list[1].kwargs["vcomments"], payload)

    async def test_bili_locale_isolates_cache_entries(self):
        async def fake_comments(_oid, _type, _page, _order, **kwargs):
            loc = kwargs.get("bili_locale") or "orig"
            return {
                "page": {"count": 1, "num": 1, "size": 20},
                "replies": [{"rpid": 1, "content": {"message": f"msg-{loc}"}}],
                "next_offset": "",
                "is_end": True,
            }

        upstream = AsyncMock(side_effect=fake_comments)
        render_mock = AsyncMock(return_value="ok")
        with (
            patch.object(api_comment, "get_comments", upstream),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            async with app.test_request_context(
                "/api/component/meta/BV17x411w7KC/0", headers={"Cookie": "bili_locale=en"}
            ):
                await views_video.api_component_meta("BV17x411w7KC", 0)
            async with app.test_request_context(
                "/api/component/meta/BV17x411w7KC/0", headers={"Cookie": "bili_locale=ja"}
            ):
                await views_video.api_component_meta("BV17x411w7KC", 0)
            async with app.test_request_context(
                "/api/component/meta/BV17x411w7KC/0", headers={"Cookie": "bili_locale=en"}
            ):
                await views_video.api_component_meta("BV17x411w7KC", 0)

        self.assertEqual(upstream.await_count, 2)
        self.assertEqual(
            render_mock.await_args_list[0].kwargs["vcomments"]["replies"][0]["content"]["message"], "msg-en"
        )
        self.assertEqual(
            render_mock.await_args_list[1].kwargs["vcomments"]["replies"][0]["content"]["message"], "msg-ja"
        )
        self.assertEqual(
            render_mock.await_args_list[2].kwargs["vcomments"]["replies"][0]["content"]["message"], "msg-en"
        )

    async def test_comments_more_tolerates_non_dict_emote_meta(self):
        payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [
                {
                    "rpid": 77,
                    "ctime": 1700000000,
                    "like": 1,
                    "member": {"mid": "1", "uname": "Alice", "avatar": ""},
                    "content": {
                        "message": "hello [doge]",
                        "emote": {
                            "[doge]": {
                                "url": "https://i0.hdslb.com/bfs/emote/doge.png",
                                "meta": ["bad"],
                            }
                        },
                    },
                }
            ],
            "next_offset": "",
            "is_end": True,
        }
        with patch.object(api_comment, "get_comments", AsyncMock(return_value=payload)):
            client = app.test_client()
            resp = await client.get("/api/component/comments/BV17x411w7KC/0/more?page=1")
            body = await resp.get_data(as_text=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("<img", body)

    async def test_singleflight_coalesces_all_comment_endpoints(self):
        payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [{"rpid": 42}],
            "next_offset": "cursor2",
            "is_end": False,
        }
        sub_payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [{"rpid": 99}],
        }

        def _make_gated(gate_event: asyncio.Event, started_event: asyncio.Event, result: dict):
            async def _fn(*_args, **_kwargs):
                started_event.set()
                await gate_event.wait()
                return result

            return _fn

        # 1. api_component_meta
        started, release = asyncio.Event(), asyncio.Event()
        upstream = AsyncMock(side_effect=_make_gated(release, started, payload))
        with (
            patch.object(api_comment, "get_comments", upstream),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="meta")),
        ):

            async def call_meta():
                async with app.test_request_context("/api/component/meta/BV17x411w7KC/0"):
                    return await views_video.api_component_meta("BV17x411w7KC", 0)

            tasks = [asyncio.create_task(call_meta()) for _ in range(3)]
            await asyncio.wait_for(started.wait(), timeout=1.0)
            release.set()
            results = await asyncio.gather(*tasks)
            self.assertEqual(results, ["meta", "meta", "meta"])
            self.assertEqual(upstream.await_count, 1)

        # 2. api_component_meta_more
        self.fake_redis.store.clear()
        started, release = asyncio.Event(), asyncio.Event()
        upstream = AsyncMock(side_effect=_make_gated(release, started, payload))
        with (
            patch.object(api_comment, "get_comments", upstream),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="more")),
        ):

            async def call_more():
                async with app.test_request_context("/api/component/comments/BV17x411w7KC/0/more?next=offsetA"):
                    return await views_video.api_component_meta_more("BV17x411w7KC", 0)

            tasks = [asyncio.create_task(call_more()) for _ in range(3)]
            await asyncio.wait_for(started.wait(), timeout=1.0)
            release.set()
            results = await asyncio.gather(*tasks)
            self.assertEqual(results, ["more", "more", "more"])
            self.assertEqual(upstream.await_count, 1)

        # 3. api_component_sub_comments
        self.fake_redis.store.clear()
        started, release = asyncio.Event(), asyncio.Event()
        sub_upstream = AsyncMock(side_effect=_make_gated(release, started, sub_payload))
        with (
            patch.object(api_comment, "get_sub_comments", sub_upstream),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="sub")),
        ):

            async def call_sub():
                async with app.test_request_context("/api/component/comments/BV17x411w7KC/555?page=1"):
                    return await views_video.api_component_sub_comments("BV17x411w7KC", 555)

            tasks = [asyncio.create_task(call_sub()) for _ in range(3)]
            await asyncio.wait_for(started.wait(), timeout=1.0)
            release.set()
            results = await asyncio.gather(*tasks)
            self.assertEqual(results, ["sub", "sub", "sub"])
            self.assertEqual(sub_upstream.await_count, 1)

        # 4. audio_view (cache-hit metadata + concurrent comments -> 1 upstream call, then 0 on repeat)
        self.fake_redis.store.clear()
        started, release = asyncio.Event(), asyncio.Event()
        upstream = AsyncMock(side_effect=_make_gated(release, started, payload))
        cached_audio = {"ainfo": {"title": "Track", "author": "Singer", "mid": 1, "statistic": {}}}
        with (
            patch.object(api_comment, "get_comments", upstream),
            patch.object(views_audio, "cache_minutes", return_value=30),
            patch.object(views_audio, "cache_get", AsyncMock(return_value=cached_audio)),
            patch.object(views_audio, "_ensure_single_audio_stream_url", AsyncMock(return_value=None)),
            patch.object(views_audio, "render_template_with_theme", AsyncMock(return_value="audio_html")),
        ):

            async def call_audio():
                async with app.test_request_context("/audio/au12345"):
                    return await views_audio.audio_view("au12345")

            tasks = [asyncio.create_task(call_audio()) for _ in range(3)]
            await asyncio.wait_for(started.wait(), timeout=1.0)
            release.set()
            await asyncio.gather(*tasks)
            self.assertEqual(upstream.await_count, 1)
            await call_audio()
            self.assertEqual(upstream.await_count, 1)

        # 5. audio_list_view (cache-hit metadata serves cached comments for same song without live call)
        cached_list = {
            "songs": [{"id": 12345, "title": "Track", "duration": 60}],
            "ainfo": {"title": "Track", "author": "Singer", "mid": 1, "statistic": {}},
            "list_info": {"title": "Playlist"},
        }
        with (
            patch.object(api_comment, "get_comments", upstream),
            patch.object(views_audio, "cache_minutes", return_value=30),
            patch.object(views_audio, "cache_get", AsyncMock(return_value=cached_list)),
            patch.object(views_audio, "_ensure_playlist_audio_stream_url", AsyncMock(return_value=None)),
            patch.object(views_audio, "render_template_with_theme", AsyncMock(return_value="list_html")),
        ):
            async with app.test_request_context("/audio_list/am9999"):
                await views_audio.audio_list_view("am9999")
            self.assertEqual(upstream.await_count, 1)

        # 6. article view (_fetch_article_comments)
        self.fake_redis.store.clear()
        started, release = asyncio.Event(), asyncio.Event()
        upstream = AsyncMock(side_effect=_make_gated(release, started, payload))
        with patch.object(api_comment, "get_comments", upstream):
            tasks = [asyncio.create_task(views_space._fetch_article_comments({}, "77777", False)) for _ in range(3)]
            await asyncio.wait_for(started.wait(), timeout=1.0)
            release.set()
            art_results = await asyncio.gather(*tasks)
            self.assertEqual(upstream.await_count, 1)
            self.assertTrue(all(r[0] == payload and not r[3] for r in art_results))
            cached_art = await views_space._fetch_article_comments({}, "77777", False)
            self.assertEqual(cached_art[0], payload)
            self.assertEqual(upstream.await_count, 1)

    async def test_zero_comment_minutes_bypasses_redis_but_keeps_singleflight(self):
        payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [{"rpid": 7}],
            "next_offset": "",
            "is_end": True,
        }
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_comments(*_a, **_kw):
            started.set()
            await release.wait()
            return payload

        upstream = AsyncMock(side_effect=slow_comments)
        with (
            patch.object(svc_comments, "cache_minutes", return_value=0),
            patch.object(api_comment, "get_comments", upstream),
        ):
            t1 = asyncio.create_task(
                svc_comments.get_comments_cached(
                    "BV17x411w7KC", api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
                )
            )
            t2 = asyncio.create_task(
                svc_comments.get_comments_cached(
                    "av170001", api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
                )
            )
            await asyncio.wait_for(started.wait(), timeout=1.0)
            release.set()
            r1, r2 = await asyncio.gather(t1, t2)

        self.assertEqual(r1.data, payload)
        self.assertEqual(r2.data, payload)
        self.assertEqual(upstream.await_count, 1)
        self.assertEqual(self.fake_redis.get_calls, 0)
        self.assertEqual(self.fake_redis.set_calls, 0)

    async def test_stale_fallback_serves_expired_entry_on_upstream_timeout(self):
        payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [{"rpid": 88, "content": {"message": "stale ok"}}],
            "next_offset": "",
            "is_end": True,
        }
        sub_payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [{"rpid": 89, "content": {"message": "stale sub"}}],
        }
        base_now = time.time()

        with (
            patch.object(svc_cache.time, "time", return_value=base_now),
            patch.object(api_comment, "get_comments", AsyncMock(return_value=payload)),
            patch.object(api_comment, "get_sub_comments", AsyncMock(return_value=sub_payload)),
        ):
            first = await svc_comments.get_comments_cached(
                170001, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
            )
            first_sub = await svc_comments.get_sub_comments_cached(170001, 88, 1, 1)
            self.assertEqual(first.data, payload)
            self.assertEqual(first_sub, sub_payload)

        expired_within_grace = base_now + 600
        with (
            patch.object(svc_cache.time, "time", return_value=expired_within_grace),
            patch.object(api_comment, "get_comments", AsyncMock(side_effect=TimeoutError("upstream down"))),
            patch.object(api_comment, "get_sub_comments", AsyncMock(side_effect=TimeoutError("upstream down"))),
        ):
            stale_res = await svc_comments.get_comments_cached(
                170001, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
            )
            stale_sub = await svc_comments.get_sub_comments_cached(170001, 88, 1, 1)

        self.assertEqual(stale_res.data, payload)
        self.assertTrue(stale_res.from_cache)
        self.assertTrue(stale_res.stale)
        self.assertEqual(stale_sub, sub_payload)

    async def test_closed_comments_marker_cached_for_12002_and_12061(self):
        for code in (12002, 12061):
            with self.subTest(code=code):
                self.fake_redis.store.clear()
                upstream = AsyncMock(side_effect=ResponseCodeException(code, "comments closed"))
                render_mock = AsyncMock(return_value="closed_html")
                with (
                    patch.object(api_comment, "get_comments", upstream),
                    patch.object(views_video, "render_template_with_theme", render_mock),
                ):
                    async with app.test_request_context("/api/component/meta/BV17x411w7KC/0"):
                        await views_video.api_component_meta("BV17x411w7KC", 0)
                    async with app.test_request_context("/api/component/meta/av170001/0"):
                        await views_video.api_component_meta("av170001", 0)

                self.assertEqual(upstream.await_count, 1)
                self.assertTrue(render_mock.await_args_list[0].kwargs["comments_closed"])
                self.assertTrue(render_mock.await_args_list[1].kwargs["comments_closed"])
                self.assertEqual(render_mock.await_args_list[1].kwargs["vcomments"]["replies"], [])

    async def test_errors_and_empty_first_page_failures_not_cached_and_status_preserved(self):
        with (
            patch.object(api_comment, "get_sub_comments", AsyncMock(side_effect=TimeoutError("timeout"))),
        ):
            async with app.test_request_context("/api/component/comments/BV17x411w7KC/555?page=1"):
                resp = await views_video.api_component_sub_comments("BV17x411w7KC", 555)
            self.assertEqual(resp.status_code, 502)
        self.assertEqual(self.fake_redis.set_calls, 0)

        non_terminal_empty = {
            "page": {"count": 25, "num": 1, "size": 20},
            "replies": [],
            "next_offset": "",
            "is_end": True,
        }
        with patch.object(api_comment, "get_comments", AsyncMock(return_value=non_terminal_empty)):
            res = await svc_comments.get_comments_cached(
                170001, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
            )
        self.assertEqual(res.data, non_terminal_empty)
        self.assertEqual(self.fake_redis.set_calls, 0)

        for label, bad_raw in (
            (
                "string_count_empty_replies",
                {"page": {"count": "50", "num": 1, "size": 20}, "replies": [], "next_offset": "", "is_end": True},
            ),
            (
                "malformed_replies_only",
                {
                    "page": {"count": 10, "num": 1, "size": 20},
                    "replies": [None, "bad"],
                    "next_offset": "",
                    "is_end": True,
                },
            ),
            (
                "non_dict_page_and_replies",
                {"page": "bad", "replies": "bad"},
            ),
        ):
            with self.subTest(case=label):
                with patch.object(api_comment, "get_comments", AsyncMock(return_value=bad_raw)):
                    res_bad = await svc_comments.get_comments_cached(
                        170002, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
                    )
                self.assertEqual(res_bad.data["replies"], [])
                self.assertEqual(self.fake_redis.set_calls, 0)

    async def test_invalid_non_dict_payload_falls_back_to_stale_or_raises(self):
        clock = _FakeClock(5000.0)
        main_payload = {
            "page": {"count": 1, "num": 1, "size": 20},
            "replies": [{"rpid": 1, "content": {"message": "cached"}}],
            "next_offset": "",
            "is_end": True,
        }
        sub_payload = {
            "page": {"count": 1, "num": 1, "size": 10},
            "replies": [{"rpid": 2, "content": {"message": "cached sub"}}],
        }
        with patch.object(svc_cache.time, "time", clock):
            with patch.object(api_comment, "get_comments", AsyncMock(return_value=None)):
                with self.assertRaises(ValueError):
                    await svc_comments.get_comments_cached(
                        170001, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
                    )
            with patch.object(api_comment, "get_sub_comments", AsyncMock(return_value=[])):
                with self.assertRaises(ValueError):
                    await svc_comments.get_sub_comments_cached(170001, 555, api_comment.CommentResourceType.VIDEO, 1)

            with patch.object(api_comment, "get_comments", AsyncMock(return_value=main_payload)):
                warm_main = await svc_comments.get_comments_cached(
                    170001, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
                )
            with patch.object(api_comment, "get_sub_comments", AsyncMock(return_value=sub_payload)):
                warm_sub = await svc_comments.get_sub_comments_cached(
                    170001, 555, api_comment.CommentResourceType.VIDEO, 1
                )
            self.assertEqual(warm_main.data, main_payload)
            self.assertEqual(warm_sub, sub_payload)

            clock.advance(10 * 60 + 30)

            with patch.object(api_comment, "get_comments", AsyncMock(return_value=None)):
                stale_main = await svc_comments.get_comments_cached(
                    170001, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
                )
            self.assertTrue(stale_main.stale)
            self.assertEqual(stale_main.data, main_payload)

            with patch.object(api_comment, "get_sub_comments", AsyncMock(return_value="invalid")):
                stale_sub = await svc_comments.get_sub_comments_cached(
                    170001, 555, api_comment.CommentResourceType.VIDEO, 1
                )
            self.assertEqual(stale_sub, sub_payload)


class CommentWbiCooldownTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = _FakeClock(1000.0)
        self.tracker = RiskCooldownTracker(
            base_cooldown=60.0,
            max_cooldown=900.0,
            clock=self.clock,
            rng=lambda _lo, _hi: 1.0,
        )
        p = patch.object(api_comment, "_risk_cooldowns", self.tracker)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(api_comment.reset_risk_cooldowns)

    async def test_wbi_risk_errors_activate_cooldown_and_bypass_to_plain_until_probe_succeeds(self):
        risk_errors = [
            ResponseCodeException(-352, "risk"),
            ResponseCodeException(-412, "risk"),
            ResponseCodeException(-509, "risk"),
            ResponseCodeException(-799, "risk"),
            NetworkException(412, "banned"),
            NetworkException(429, "rate limited"),
        ]
        plain_ok = {
            "cursor": {"all_count": 1, "is_end": True, "pagination_reply": {"next_offset": ""}},
            "replies": [{"rpid": 1}],
        }

        def _cooling_down(surface):
            state = self.tracker._states.get((surface, "anon"))
            return state is not None and self.tracker._clock() < state.cooldown_until

        for exc in risk_errors:
            with self.subTest(exc=str(exc)):
                api_comment.reset_risk_cooldowns()
                self.assertFalse(_cooling_down(SURFACE_REPLY_WBI_MAIN))
                paths: list[str] = []
                wbi_state = {"fail": True}

                async def handler(url, _params, _kwargs, exc=exc, paths=paths, wbi_state=wbi_state):
                    path = urlparse(url).path
                    paths.append(path)
                    if path == SURFACE_REPLY_WBI_MAIN and wbi_state["fail"]:
                        raise exc
                    return plain_ok

                with patch.object(api_comment, "Api", _make_api_router(handler)):
                    first = await api_comment._fetch_comment_page(170001, 1, 3, "", {}, None)
                    self.assertEqual(first, plain_ok)
                    self.assertTrue(_cooling_down(SURFACE_REPLY_WBI_MAIN))

                    second = await api_comment._fetch_comment_page(170002, 1, 3, "", {}, None)
                    self.assertEqual(second, plain_ok)

                    self.clock.advance(61.0)
                    wbi_state["fail"] = False
                    third = await api_comment._fetch_comment_page(170003, 1, 3, "", {}, None)
                    self.assertEqual(third, plain_ok)
                    self.assertFalse(_cooling_down(SURFACE_REPLY_WBI_MAIN))

                self.assertEqual(
                    paths,
                    [
                        "/x/v2/reply/wbi/main",
                        "/x/v2/reply/main",
                        "/x/v2/reply/main",
                        "/x/v2/reply/wbi/main",
                    ],
                )

    async def test_non_risk_error_does_not_trigger_wbi_cooldown(self):
        paths: list[str] = []

        async def handler(url, _params, _kwargs):
            path = urlparse(url).path
            paths.append(path)
            if path == SURFACE_REPLY_WBI_MAIN:
                raise TimeoutError("transient timeout")
            return {"cursor": {"all_count": 0, "is_end": True}, "replies": []}

        with patch.object(api_comment, "Api", _make_api_router(handler)):
            await api_comment._fetch_comment_page(170001, 1, 3, "", {}, None)
            state = self.tracker._states.get((SURFACE_REPLY_WBI_MAIN, "anon"))
            self.assertFalse(state is not None and self.tracker._clock() < state.cooldown_until)
            await api_comment._fetch_comment_page(170002, 1, 3, "", {}, None)

        self.assertEqual(
            paths,
            [
                "/x/v2/reply/wbi/main",
                "/x/v2/reply/main",
                "/x/v2/reply/wbi/main",
                "/x/v2/reply/main",
            ],
        )

    async def test_guest_retry_skips_wbi_when_first_attempt_entered_cooldown(self):
        paths: list[str] = []

        async def handler(url, params, _kwargs):
            path = urlparse(url).path
            paths.append(path)
            if path == SURFACE_REPLY_WBI_MAIN:
                raise ResponseCodeException(-352, "risk")
            if "x-bili-device-req-json" in params:
                return {
                    "cursor": {"all_count": 5, "is_end": True, "pagination_reply": {"next_offset": ""}},
                    "replies": [{"rpid": 55}],
                }
            return {
                "cursor": {"all_count": 5, "is_end": True, "pagination_reply": {"next_offset": ""}},
                "top_replies": [],
                "replies": [],
            }

        with patch.object(api_comment, "Api", _make_api_router(handler)):
            res = await api_comment.get_comments(
                170001, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE
            )
            self.assertEqual([r["rpid"] for r in res["replies"]], [55])
            await api_comment.get_comments(170002, api_comment.CommentResourceType.VIDEO, 1, api_comment.OrderType.LIKE)

        self.assertEqual(
            paths,
            [
                "/x/v2/reply/wbi/main",
                "/x/v2/reply/main",
                "/x/v2/reply/main",
                "/x/v2/reply/main",
                "/x/v2/reply/main",
            ],
        )


class CommentInlineStatesTests(unittest.TestCase):
    def test_meta_part_separates_empty_and_failed_states(self):
        from template_test_helpers import create_template_env

        env = create_template_env(
            globals={"ngettext": lambda s, p, n: s if n == 1 else p},
            filters={
                "reply_content": lambda v, **_kw: str(v),
                "pic": lambda s: str(s),
                "date": lambda s: str(s),
                "intsep": lambda s: str(s),
                **app.jinja_env.filters,
            },
        )
        tpl = env.get_template("themes/modern/components/meta_part.html")

        empty_html = tpl.render(
            vid="BV1xx411c7xx",
            idx=0,
            vcomments={"page": {"count": 0}, "replies": [], "is_end": True, "next_offset": ""},
            is_live=False,
            comments_closed=False,
            comments_failed=False,
        )
        self.assertIn("No comments yet", empty_html)
        self.assertNotIn("Failed to load comments", empty_html)
        self.assertNotIn("data-comments-inline-retry", empty_html)

        failed_html = tpl.render(
            vid="BV1xx411c7xx",
            idx=0,
            vcomments={"page": {"count": 0}, "replies": [], "is_end": True, "next_offset": ""},
            is_live=False,
            comments_closed=False,
            comments_failed=True,
        )
        self.assertIn("Failed to load comments", failed_html)
        self.assertIn("data-comments-inline-retry", failed_html)
        self.assertNotIn("No comments yet", failed_html)

    def test_modern_templates_handle_null_nested_fields_and_preserve_level_zero(self):
        from template_test_helpers import create_template_env

        env = create_template_env(
            globals={
                "ngettext": lambda s, p, n: s if n == 1 else p,
                "csrf_token": "",
                "csp_nonce": "test-nonce",
                "asset_version": "1",
                "locale": "en",
                "i18n_catalog": {},
            },
            filters={
                "reply_content": lambda v, **_kw: str(v.get("message", "") if isinstance(v, dict) else v),
                "pic": lambda s: str(s or ""),
                "date": lambda s: str(s or ""),
                "intsep": lambda s: str(s or 0),
                "danmaku_url": lambda s: f"/res/danmaku/{s}",
                "subtitle_url": lambda s: f"/res/sub/{s}",
                **app.jinja_env.filters,
            },
        )

        comment_tpl = env.from_string(
            '{% from "themes/modern/components/comment_card.html" import comment_card with context %}'
            "{{ comment_card(rep, show_replies=true) }}"
        )
        comment_html = comment_tpl.render(
            vid="BV1xx411c7xx",
            rep={
                "rpid": 1,
                "member": {
                    "mid": 42,
                    "uname": "Tester",
                    "avatar": "https://i0.hdslb.com/a.jpg",
                    "level_info": None,
                },
                "content": {"message": "hello"},
                "reply_control": None,
                "rcount": None,
                "like": 5,
            },
        )
        self.assertIn("Tester", comment_html)
        self.assertNotIn("sub-comment-toggle", comment_html)

        profile_tpl = env.from_string(
            '{% from "themes/modern/components/creator_profile.html" import creator_profile_header with context %}'
            "{{ creator_profile_header(uinfo) }}"
        )
        profile_null = profile_tpl.render(
            uinfo={"mid": 1, "name": "NullLvl", "face": "", "sign": "", "level": None, "level_info": None}
        )
        self.assertIn("NullLvl", profile_null)
        profile_zero = profile_tpl.render(
            uinfo={"mid": 2, "name": "ZeroLvl", "face": "", "sign": "", "level": 0, "level_info": None}
        )
        self.assertIn("LV0", profile_zero)

        read_tpl = env.get_template("themes/modern/read.html")
        read_html = read_tpl.render(
            cvid="cv123",
            arinfo={
                "title": "Null Author Article",
                "author": {"mid": 10, "name": "Writer", "face": "", "level": None, "level_info": None},
                "publish_time": 1700000000,
                "stats": {"view": 1, "like": 2, "coin": 3, "favorite": 4, "share": 5, "reply": 0},
            },
            content="<p>Body</p>",
            acomments={"page": {"count": 0}, "replies": []},
            comments_closed=False,
        )
        self.assertIn("Null Author Article", read_html)

        read_none_author = read_tpl.render(
            cvid="cv124",
            arinfo={
                "title": "Missing Author Article",
                "author": None,
                "publish_time": 1700000000,
                "stats": {"view": 1, "like": 2, "coin": 3, "favorite": 4, "share": 5, "reply": 0},
            },
            content="<p>Body</p>",
            acomments={"page": {"count": 0}, "replies": []},
            comments_closed=False,
        )
        self.assertIn("Missing Author Article", read_none_author)

        video_tpl = env.get_template("themes/modern/video.html")
        video_html = video_tpl.render(
            vid="BV1xx411c7xx",
            idx=0,
            vinfo={
                "title": "Null Owner Video",
                "desc": "Desc",
                "pic": "",
                "owner": None,
                "stat": {"view": 10, "like": 1, "coin": 0, "favorite": 0, "share": 0, "danmaku": 0},
                "pubdate": 1700000000,
                "duration": 60,
            },
            vset=[{"page": 1, "part": "P1"}],
            vtags=[],
            vrelated=[],
            vcomments={"page": {"count": 0}, "replies": []},
            owner_info={"level": None, "level_info": None},
            ato=False,
            is_live=False,
            is_audio=False,
            is_progressive_audio=False,
            is_dash=False,
            dash_url="",
            supported_src=[],
            allow_download=False,
            ssid=1,
            bangumi_season={"ssid": 1, "title": "Season", "cover": "", "ep_count": 1, "sections": []},
        )
        self.assertIn("Null Owner Video", video_html)

        video_null_owner_info = video_tpl.render(
            vid="BV1xx411c7xx",
            idx=0,
            vinfo={
                "title": "Null OwnerInfo Video",
                "desc": "Desc",
                "pic": "",
                "owner": {"mid": 9, "name": "Uploader", "face": ""},
                "stat": {"view": 10, "like": 1, "coin": 0, "favorite": 0, "share": 0, "danmaku": 0},
                "pubdate": 1700000000,
                "duration": 60,
            },
            vset=[{"page": 1, "part": "P1"}],
            vtags=[],
            vrelated=[],
            vcomments={"page": {"count": 0}, "replies": []},
            owner_info=None,
            ato=False,
            is_live=False,
            is_audio=False,
            is_progressive_audio=False,
            is_dash=False,
            dash_url="",
            supported_src=[],
            allow_download=False,
        )
        self.assertIn("Null OwnerInfo Video", video_null_owner_info)

    def test_sort_loading_error_banner_and_pagination_retry_in_node(self):
        import shutil
        import subprocess
        from pathlib import Path

        node_bin = shutil.which("node") or shutil.which("nodejs")
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        root = Path(__file__).resolve().parent.parent
        helpers_js = root / "static" / "themes" / "modern" / "js" / "_helpers.js"
        comments_js = root / "static" / "themes" / "modern" / "js" / "comments.js"
        dom_mock = root / "tests" / "js" / "dom_mock.js"

        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

function createDomEnv() {{
  const doc = new globalThis.EventTarget();
  doc.readyState = "complete";
  doc.body = new MockEl("body");
  doc.documentElement = new MockEl("html");
  doc.createElement = (tag) => createMockElement(tag);
  doc.createElementNS = (_ns, tag) => createMockElement(tag);
  doc.createDocumentFragment = () => createMockFragment();
  doc.getElementById = (id) => doc.body.querySelector("#" + id);
  doc.querySelector = (sel) => doc.body.querySelector(sel);
  doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);
  const win = new globalThis.EventTarget();
  return {{ document: doc, window: win }};
}}

function assertEq(actual, expected, label) {{
  if (actual !== expected) {{
    throw new Error(label + ": expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }}
}}

const dom = createDomEnv();
const sortBar = new MockEl("div", {{ id: "comments-sort-bar" }});
sortBar.setAttribute("data-vid", "BV1xx411c7xx");
sortBar.setAttribute("data-idx", "0");
sortBar.setAttribute("data-comment-type", "1");

const spinner = new MockEl("span", {{ id: "comments-sort-spinner", classes: ["hidden"] }});
const hotBtn = new MockEl("button", {{ classes: ["comment-sort-btn", "text-primary", "font-bold"] }});
hotBtn.setAttribute("data-sort", "3");
hotBtn.setAttribute("aria-pressed", "true");
const newestBtn = new MockEl("button", {{ classes: ["comment-sort-btn", "text-on-surface-variant"] }});
newestBtn.setAttribute("data-sort", "2");
newestBtn.setAttribute("aria-pressed", "false");
sortBar.append(spinner, hotBtn, newestBtn);

const errorBanner = new MockEl("div", {{ id: "comments-sort-error", classes: ["hidden"] }});
const errorMsg = new MockEl("p");
errorMsg.setAttribute("data-comments-sort-error-msg", "1");
const retryBtn = new MockEl("button");
retryBtn.setAttribute("data-comments-sort-retry", "1");
errorBanner.append(errorMsg, retryBtn);

const list = new MockEl("div", {{ id: "comments-list" }});
const cursor = new MockEl("div", {{ id: "comments-cursor" }});
cursor.setAttribute("data-next-offset", "page2");
cursor.setAttribute("data-is-end", "false");
cursor.setAttribute("data-mode", "3");
list.append(cursor);

const moreContainer = new MockEl("div", {{ id: "comments-load-more-container" }});
const moreBtn = new MockEl("button", {{ id: "comments-load-more-btn", classes: ["md3-button", "md3-button-tonal"] }});
moreBtn.setAttribute("data-vid", "BV1xx411c7xx");
moreBtn.setAttribute("data-idx", "0");
const moreIcon = new MockEl("i", {{ classes: ["icon", "ion-ios-arrow-down"] }});
const moreSpan = new MockEl("span", {{ textContent: "Load more comments" }});
moreBtn.append(moreIcon, moreSpan);
moreContainer.append(moreBtn);

dom.document.body.append(sortBar, errorBanner, list, moreContainer);

let resolveFetch = null;
const fetchCalls = [];
const fakeFetch = (url) => {{
  fetchCalls.push(url);
  return new Promise((resolve) => {{
    resolveFetch = resolve;
  }});
}};

const ctx = {{
  console,
  Promise,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  Set,
  Intl,
  encodeURIComponent,
  Event: globalThis.Event,
  setTimeout,
  clearTimeout,
  fetch: fakeFetch,
  document: dom.document,
  window: dom.window,
}};
ctx.window.I18N = {{ locale: "en", msgs: {{}} }};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
ctx.I18n = ctx.window.I18n;
vm.runInNewContext(fs.readFileSync({str(comments_js)!r}, "utf8"), ctx);

dom.document.dispatchEvent(new globalThis.Event("DOMContentLoaded"));

(async () => {{
  const sortEv = new globalThis.Event("click");
  Object.defineProperty(sortEv, "target", {{ value: newestBtn }});
  dom.document.dispatchEvent(sortEv);

  assertEq(list.getAttribute("aria-busy"), "true", "list aria-busy during sort");
  assertEq(list.classList.contains("opacity-50"), true, "list dimmed during sort");
  assertEq(spinner.classList.contains("hidden"), false, "spinner visible during sort");
  assertEq(hotBtn.disabled, true, "hot disabled during sort");
  assertEq(newestBtn.disabled, true, "newest disabled during sort");

  // Duplicate click while loading is ignored
  dom.document.dispatchEvent(sortEv);
  assertEq(fetchCalls.length, 1, "duplicate sort request prevented");

  // Simulate sort error
  resolveFetch({{ ok: false, status: 503, text: async () => "" }});
  await new Promise((r) => setTimeout(r, 20));

  assertEq(list.getAttribute("aria-busy"), null, "aria-busy cleared");
  assertEq(list.classList.contains("opacity-50"), false, "opacity restored");
  assertEq(spinner.classList.contains("hidden"), true, "spinner hidden");
  assertEq(hotBtn.disabled, false, "hot re-enabled");
  assertEq(hotBtn.getAttribute("aria-pressed"), "true", "reverted to hot");
  assertEq(errorBanner.classList.contains("hidden"), false, "error banner shown");
  assertEq(errorMsg.textContent, "Couldn't switch to Newest comments", "error banner text");
  assertEq(retryBtn.dataset.sortMode, "2", "retry targets failed mode");

  // Trigger pagination error
  const morePromise = ctx.window.loadMoreComments("BV1xx411c7xx", 0);
  resolveFetch({{ ok: false, status: 503, text: async () => "" }});
  await morePromise;

  assertEq(moreSpan.textContent, "Load failed. Tap to retry", "pagination retry text");
  assertEq(moreBtn.dataset.error, "1", "pagination error data flag");
  assertEq(moreBtn.classList.contains("md3-button-tonal"), false, "tonal removed on error");
  assertEq(moreIcon.classList.contains("ion-md-refresh"), true, "refresh icon on error");

  // Exercise [data-comments-inline-retry]: loading state -> failure recovery -> successful reload
  const inlineRetryBtn = new MockEl("button");
  inlineRetryBtn.setAttribute("data-comments-inline-retry", "1");
  inlineRetryBtn.setAttribute("data-vid", "BV1xx411c7xx");
  inlineRetryBtn.setAttribute("data-idx", "0");
  inlineRetryBtn.setAttribute("data-comment-type", "1");
  const inlineRetrySpan = new MockEl("span", {{ textContent: "Retry" }});
  inlineRetryBtn.append(inlineRetrySpan);
  list.append(inlineRetryBtn);

  const inlineEv = new globalThis.Event("click");
  Object.defineProperty(inlineEv, "target", {{ value: inlineRetryBtn }});
  dom.document.dispatchEvent(inlineEv);

  assertEq(inlineRetryBtn.disabled, true, "inline retry button disabled while loading");
  assertEq(inlineRetrySpan.textContent, "Loading...", "inline retry label set to Loading...");
  assertEq(list.getAttribute("aria-busy"), "true", "list aria-busy during inline retry");

  // Failure restores button state and clears loading indicators
  resolveFetch({{ ok: false, status: 502, text: async () => "" }});
  await new Promise((r) => setTimeout(r, 20));
  assertEq(inlineRetryBtn.disabled, false, "inline retry re-enabled on failure");
  assertEq(inlineRetrySpan.textContent, "Retry", "inline retry label restored on failure");
  assertEq(list.getAttribute("aria-busy"), null, "aria-busy cleared after inline retry failure");

  // Second inline retry succeeds -> renders comments, syncs sort buttons, clears sort error banner & resets load-more
  dom.document.dispatchEvent(inlineEv);
  const newCursor = new MockEl("div", {{ id: "comments-cursor" }});
  newCursor.setAttribute("data-next-offset", "page3");
  newCursor.setAttribute("data-is-end", "false");
  newCursor.setAttribute("data-mode", "2");
  const newItem = new MockEl("div");
  newItem.setAttribute("data-rpid", "999");
  resolveFetch({{
    ok: true,
    status: 200,
    text: async () => "ok",
  }});
  const origInnerHtmlDesc = Object.getOwnPropertyDescriptor(MockEl.prototype, "innerHTML");
  Object.defineProperty(list, "innerHTML", {{
    configurable: true,
    get() {{ return origInnerHtmlDesc.get.call(this); }},
    set(v) {{
      origInnerHtmlDesc.set.call(this, v);
      this.children = [];
      this.append(newItem, newCursor);
    }},
  }});
  await new Promise((r) => setTimeout(r, 20));

  assertEq(list.getAttribute("aria-busy"), null, "aria-busy cleared after inline retry success");
  assertEq(errorBanner.classList.contains("hidden"), true, "stale sort error banner cleared on inline retry success");
  assertEq(newestBtn.getAttribute("aria-pressed"), "true", "sort buttons synced to cursor mode on inline retry success");
  assertEq(moreContainer.classList.contains("hidden"), false, "load-more container visible when hasMore");
  assertEq(moreBtn.disabled, false, "load-more button enabled after inline retry success");
  assertEq(moreBtn.dataset.error, undefined, "load-more error flag cleared after inline retry success");
  assertEq(moreSpan.textContent, "Load more comments", "load-more label reset after inline retry success");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


class SubCommentsAndNullAuthorTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_sub_comments_coerces_page_and_filters_non_dict_replies(self):
        import miku.api.comment as comment_api

        raw_api_payload = {
            "page": {"count": "12", "num": None, "size": True},
            "replies": [None, "bad", {"rpid": 101, "content": {"message": "hi"}}],
        }

        class _FakeApi:
            def __init__(self, *args, **kwargs):
                pass

            def update_params(self, **kwargs):
                return self

            @property
            async def result(self):
                return raw_api_payload

        with (
            patch.object(comment_api, "_ensure_numeric_oid", AsyncMock(return_value=12345)),
            patch.object(comment_api, "Api", _FakeApi),
        ):
            out = await comment_api.get_sub_comments("12345", 999, page_index=2)

        self.assertEqual(out["page"], {"count": 12, "num": 2, "size": 20})
        self.assertEqual(len(out["replies"]), 1)
        self.assertEqual(out["replies"][0]["rpid"], 101)

    async def test_api_component_sub_comments_renders_malformed_page_and_null_member(self):
        import miku.views.video as views_video
        from miku.app import app

        malformed = {
            "page": {"num": None, "size": "bad", "count": "5"},
            "replies": [
                "not-a-dict",
                {"rpid": 501, "member": None, "content": {"message": "ghost comment"}, "like": None},
                {"member": {"mid": "", "uname": ""}, "content": {"message": "anon reply"}},
            ],
        }
        client = app.test_client()
        with patch.object(views_video, "get_sub_comments_cached", AsyncMock(return_value=malformed)):
            resp = await client.get(
                "/api/component/comments/BV1xx411c7mD/999?page=1",
                headers={"Accept-Language": "en"},
            )

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn('data-page="1"', body)
        self.assertIn('data-count="5"', body)
        self.assertIn('data-is-end="true"', body)
        self.assertIn("ghost comment", body)
        self.assertIn("anon reply", body)
        self.assertIn("Unknown user", body)
        self.assertNotIn("/space/None", body)

    async def test_top_level_comments_normalize_malformed_payloads_across_endpoints_and_cache(self):
        import miku.services.comments as comment_service
        import miku.views.video as views_video
        from miku.app import app

        valid_reply = {
            "rpid": 777,
            "member": {"mid": 12, "uname": "ValidUser", "avatar": ""},
            "content": {"message": "hello world"},
            "rcount": "3",
        }
        malformed_payloads = [
            {"page": {"count": "5"}, "replies": None},
            {
                "page": None,
                "replies": [
                    None,
                    "bad",
                    valid_reply,
                    {"rpid": 778, "rcount": True, "content": {"message": "bool rcount"}},
                ],
            },
            {"replies": [{"rpid": 779, "rcount": "not-an-int", "content": {"message": "bad rcount"}}]},
        ]
        client = app.test_client()
        for payload in malformed_payloads:
            with self.subTest(payload=payload):
                res = comment_service.CommentFetchResult(data=payload)
                with patch.object(views_video, "get_comments_cached", AsyncMock(return_value=res)):
                    meta_resp = await client.get(
                        "/api/component/meta/BV1xx411c7mD/0", headers={"Accept-Language": "en"}
                    )
                    more_resp = await client.get(
                        "/api/component/comments/BV1xx411c7mD/0/more", headers={"Accept-Language": "en"}
                    )
                self.assertEqual(meta_resp.status_code, 200)
                self.assertEqual(more_resp.status_code, 200)

        cached_entry = {
            "comments": {
                "page": {"count": "4"},
                "replies": [None, "bad", valid_reply],
                "is_end": False,
                "next_offset": "cursor-1",
            },
            "comments_closed": False,
        }
        parsed = comment_service._parse_cached_main_entry(cached_entry)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.data["page"]["count"], 4)
        self.assertEqual(len(parsed.data["replies"]), 1)
        self.assertEqual(parsed.data["replies"][0]["rcount"], 3)
        self.assertEqual(valid_reply["rcount"], "3")

    async def test_comment_singleflight_caller_timeout_isolation_and_stale_fallback(self):
        import miku.services.comments as comment_service

        started = asyncio.Event()
        release = asyncio.Event()
        fetch_calls = 0

        async def slow_fetch(*_args, **_kwargs):
            nonlocal fetch_calls
            fetch_calls += 1
            started.set()
            await release.wait()
            return {
                "page": {"count": 1},
                "replies": [{"rpid": 1, "content": {"message": "fresh"}}],
                "is_end": True,
            }

        with (
            patch.object(comment_service, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(comment_service, "cache_set", AsyncMock()),
            patch.object(comment_service.comment, "get_comments", side_effect=slow_fetch),
        ):
            leader = asyncio.create_task(comment_service.get_comments_cached(101, 1, next_offset="", timeout=0.05))
            await started.wait()
            waiter = asyncio.create_task(comment_service.get_comments_cached(101, 1, next_offset="", timeout=1.0))
            with self.assertRaises(TimeoutError):
                await leader
            self.assertFalse(waiter.done())

            release.set()
            waiter_res = await waiter
            self.assertFalse(waiter_res.stale)
            self.assertEqual(waiter_res.data["replies"][0]["content"]["message"], "fresh")
            self.assertEqual(fetch_calls, 1)

        stale_entry = {
            "comments": {"page": {"count": 1}, "replies": [{"rpid": 2, "content": {"message": "stale"}}]},
            "comments_closed": False,
        }
        started2 = asyncio.Event()
        release2 = asyncio.Event()
        cache_returns = iter([(None, False), (stale_entry, True)])

        async def slow_fetch2(*_args, **_kwargs):
            started2.set()
            await release2.wait()
            return {"page": {"count": 1}, "replies": [{"rpid": 3, "content": {"message": "fresh2"}}]}

        with (
            patch.object(
                comment_service,
                "cache_get_stale",
                AsyncMock(side_effect=lambda _key, _ttl: next(cache_returns, (None, False))),
            ),
            patch.object(comment_service, "cache_set", AsyncMock()),
            patch.object(comment_service.comment, "get_comments", side_effect=slow_fetch2),
        ):
            leader2 = asyncio.create_task(comment_service.get_comments_cached(102, 1, next_offset="", timeout=1.0))
            await started2.wait()
            waiter2 = asyncio.create_task(comment_service.get_comments_cached(102, 1, next_offset="", timeout=0.05))
            waiter2_res = await waiter2
            self.assertTrue(waiter2_res.stale)
            self.assertEqual(waiter2_res.data["replies"][0]["content"]["message"], "stale")
            release2.set()
            leader2_res = await leader2
            self.assertFalse(leader2_res.stale)
            self.assertEqual(leader2_res.data["replies"][0]["content"]["message"], "fresh2")

        sub_started = asyncio.Event()
        sub_cancelled = asyncio.Event()

        async def cancellable_sub(*_args, **_kwargs):
            sub_started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                sub_cancelled.set()
                raise

        with (
            patch.object(comment_service, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(comment_service, "cache_set", AsyncMock()),
            patch.object(comment_service.comment, "get_sub_comments", side_effect=cancellable_sub),
        ):
            with self.assertRaises(TimeoutError):
                await comment_service.get_sub_comments_cached(201, 99, 1, 1, timeout=0.05)
            await asyncio.wait_for(sub_cancelled.wait(), timeout=1.0)

    async def test_get_sub_comments_unwraps_resource_type_enum(self):
        captured: list[dict] = []

        async def handler(_url, params, _kwargs):
            captured.append(dict(params))
            return {"page": {"count": 1, "num": 1, "size": 20}, "replies": []}

        with patch.object(api_comment, "Api", _make_api_router(handler)):
            await api_comment.get_sub_comments(170001, 999, type_=api_comment.CommentResourceType.VIDEO)
            await api_comment.get_sub_comments(170001, 999, type_=api_comment.CommentResourceType.ARTICLE)
            await api_comment.get_sub_comments(170001, 999, type_=17)
            await api_comment.get_sub_comments(170001, 999)

        self.assertEqual([p["type"] for p in captured], [1, 12, 17, 1])
        for params in captured:
            self.assertIsInstance(params["type"], int)


if __name__ == "__main__":
    unittest.main()
