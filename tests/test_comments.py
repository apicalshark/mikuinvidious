# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for comment component and pagination endpoints."""

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import miku.api.comment as api_comment
import miku.views as views
import miku.views.space as views_space
import miku.views.video as views_video
from miku.api.exceptions import ResponseCodeException


class CommentPaginationTests(unittest.IsolatedAsyncioTestCase):
    async def test_meta_more_returns_503_on_upstream_failure(self):
        with (
            patch("miku.views.video.comment.get_comments", AsyncMock(side_effect=TimeoutError("upstream timeout"))),
            patch("miku.views.video.render_template_with_theme", AsyncMock(return_value="rendered_error_comments")),
        ):
            async with views.app.test_request_context("/api/component/comments/BV1xx411c7xx/0/more?next=offset1"):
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
            async with views.app.test_request_context("/api/component/comments/BV1xx411c7xx/0/more?next=offset1"):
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
                wbi_calls = []

                def make_api(calls=wbi_calls, err_code=code):
                    class FakeApi:
                        def __init__(self, **kwargs):
                            calls.append(kwargs.get("wbi"))

                        def update_params(self, **_kwargs):
                            return self

                        @property
                        async def result(self):
                            raise ResponseCodeException(err_code, "closed")

                    return FakeApi

                with patch.object(api_comment, "Api", make_api()):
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
                self.assertEqual(wbi_calls, [True])

    async def test_views_mark_12002_as_comments_closed(self):
        err = ResponseCodeException(12002, "当前页面评论功能已关闭")
        with (
            patch("miku.views.video.comment.get_comments", AsyncMock(side_effect=err)),
            patch("miku.views.video.render_template_with_theme", AsyncMock(return_value="ok")) as mock_render,
        ):
            async with views.app.test_request_context("/api/component/meta/BV1xx411c7xx/0"):
                await views_video.api_component_meta("BV1xx411c7xx", 0)
            self.assertTrue(mock_render.await_args.kwargs["comments_closed"])

        with patch("miku.views.space.comment.get_comments", AsyncMock(side_effect=err)):
            _, _, _, comments_closed = await views_space._fetch_article_comments({}, "12345", False)
            self.assertTrue(comments_closed)


if __name__ == "__main__":
    unittest.main()
