# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for Bilibili overseas locale redirects and content translation preference."""

import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urljoin, urlparse

import miku.app
import miku.media.res as media_res
import miku.views.home as views_home
import miku.views.space as views_space
import miku.views.video as views_video
from fake_api import FakeApi
from miku.api import comment, homepage, user, video
from miku.core.url_signing import sign_danmaku_url
from miku.media import danmaku, transformers


class BilibiliLocaleRedirectTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_13_locale_homepages_redirect_to_root(self):
        locales = (
            "zh-Hans",
            "zh-Hant",
            "en",
            "ja",
            "th",
            "ar",
            "pt",
            "es",
            "id",
            "ms",
            "ru",
            "tr",
            "vi",
        )
        client = miku.app.app.test_client()
        for loc in locales:
            for url in (f"/{loc}", f"/{loc}/"):
                with self.subTest(url=url):
                    resp = await client.get(url)
                    self.assertEqual(resp.status_code, 302)
                    self.assertEqual(resp.headers.get("Location"), "/")

        resp_ko = await client.get("/ko")
        self.assertEqual(resp_ko.status_code, 404)

    async def test_locale_subpath_strips_prefix_and_preserves_query(self):
        cases = [
            ("/zh-Hant/video/BV17x411w7KC?p=2", "/video/BV17x411w7KC?p=2"),
            ("/en/bangumi/play/ss12345", "/bangumi/play/ss12345"),
            ("/ja/read/cv12345/", "/read/cv12345/"),
            (
                "/en/search?q=miku&t=video&o=click&i=2&spm_id_from=333.1&vd_source=abc",
                "/search?i=2&o=click&q=miku&t=video",
            ),
            ("/zh-hans/space/123?i=2&spm_id_from=333.1", "/space/123?i=2"),
            (
                "/zh-Hant/space/12345/search/video?keyword=miku&vd_source=deadbeef",
                "/space/12345/search/video?keyword=miku",
            ),
            (
                "/en/bangumi/play/ep12345?t=30&listen=1&spm_id_from=333.1",
                "/bangumi/play/ep12345?listen=1&t=30",
            ),
        ]
        client = miku.app.app.test_client()
        for url, expected in cases:
            with self.subTest(url=url):
                resp = await client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), expected)

        async with miku.app.app.test_request_context("/en/evil.com"):
            for raw_rest in ("/evil.com", "\\evil.com", "/\\evil.com", "///\\evil.com"):
                resp = await views_home.bili_locale_redirect("en", raw_rest)
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), "/evil.com")

    async def test_locale_redirect_rejects_control_chars_whitespace_and_backslashes(self):
        client = miku.app.app.test_client()
        unsafe_paths = (
            "/en/%09/example.invalid/marker",
            "/en/%09%5Cexample.invalid/marker",
            "/en/%09/%09/example.invalid",
            "/en/%0a/example.invalid/marker",
            "/en/%0d/example.invalid/marker",
            "/en/%00/example.invalid/marker",
            "/en/%7f/example.invalid/marker",
            "/en/%20/example.invalid",
            "/en/%20//example.invalid",
            "/en/foo%5Cbar",
        )
        for req_path in unsafe_paths:
            with self.subTest(req_path=req_path):
                resp = await client.get(req_path)
                self.assertEqual(resp.status_code, 302)
                location = resp.headers.get("Location", "")
                self.assertEqual(location, "/")
                stripped = location.replace("\t", "").replace("\r", "").replace("\n", "").replace("\\", "/")
                resolved = urljoin("https://127.0.0.1/", stripped)
                self.assertNotEqual(urlparse(resolved).hostname, "example.invalid")

        async with miku.app.app.test_request_context("/en/example.invalid"):
            for raw_rest in ("/ /example.invalid", "\\ /example.invalid", "/\\ /example.invalid"):
                with self.subTest(raw_rest=raw_rest):
                    resp = await views_home.bili_locale_redirect("en", raw_rest)
                    self.assertEqual(resp.status_code, 302)
                    self.assertEqual(resp.headers.get("Location"), "/")

        for raw_qs in ("p=1\t2", "p=1\r\nX-Test:1", "p=1\x00", "p=1\x7f"):
            with self.subTest(raw_qs=raw_qs):
                async with miku.app.app.test_request_context(f"/en/video/BV17x411w7KC?{raw_qs}"):
                    resp = await views_home.bili_locale_redirect("en", "video/BV17x411w7KC")
                    self.assertEqual(resp.status_code, 302)
                    self.assertEqual(resp.headers.get("Location"), "/")

    async def test_space_locale_prefix_redirects_correctly(self):
        cases = [
            ("/space/zh-Hant/12345", "/space/12345/"),
            ("/space/zh-Hant/12345/", "/space/12345/"),
            ("/space/en/12345/video", "/space/12345/"),
            ("/space/en/12345/article", "/author/12345/"),
            ("/space/ja/12345/search/video?keyword=miku", "/space/12345/?q=miku"),
        ]
        client = miku.app.app.test_client()
        for url, expected in cases:
            with self.subTest(url=url):
                resp = await client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers.get("Location"), expected)

        resp_bad = await client.get("/space/zh-Hant/notanumber")
        self.assertEqual(resp_bad.status_code, 404)


class BilibiliContentLocalePreferenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_homepage_get_videos_passes_locale_query_params(self):
        fake_api = FakeApi.factory(response={"item": []})

        with patch.object(homepage, "Api", fake_api):
            await homepage.get_videos(bili_locale="en")
        locale_payload = json.loads(fake_api.calls[-1].params["x-bili-locale-json"])
        self.assertEqual(locale_payload, {"c_locale": {"language": "en"}, "always_translate": True})
        self.assertNotIn("x-bili-device-req-json", fake_api.calls[-1].params)

        with patch.object(homepage, "Api", fake_api):
            await homepage.get_videos(bili_locale="zh-Hant")
        locale_payload = json.loads(fake_api.calls[-1].params["x-bili-locale-json"])
        self.assertEqual(locale_payload, {"c_locale": {"language": "zh", "script": "Hant"}, "always_translate": True})

        with patch.object(homepage, "Api", fake_api):
            await homepage.get_videos(bili_locale=None)
        self.assertNotIn("x-bili-locale-json", fake_api.calls[-1].params)

    async def test_home_view_uses_bili_locale_cookie_and_translated_title(self):
        mock_get_videos = AsyncMock(
            return_value={
                "item": [
                    {
                        "bvid": "BV17x411w7KC",
                        "title": "原标题",
                        "translated_title": "Translated Title",
                        "pic": "",
                        "duration": 60,
                        "owner": {"name": "UP", "mid": 1},
                        "stat": {"view": 100, "danmaku": 1},
                        "pubdate": 1700000000,
                    }
                ]
            }
        )
        mock_cache_get = AsyncMock(return_value=None)
        mock_cache_set = AsyncMock()
        captured_videos = {}

        async def fake_render(template, **kwargs):
            captured_videos["videos"] = kwargs.get("videos", [])
            return "ok"

        client = miku.app.app.test_client()
        with (
            patch.object(views_home.homepage, "get_videos", mock_get_videos),
            patch.object(views_home, "cache_minutes", return_value=5),
            patch.object(views_home, "cache_get", mock_cache_get),
            patch.object(views_home, "cache_set", mock_cache_set),
            patch.object(views_home, "render_template_with_theme", fake_render),
        ):
            resp = await client.get("/", headers={"Cookie": "bili_locale=en"})

        self.assertEqual(resp.status_code, 200)
        mock_get_videos.assert_awaited_once_with(bili_locale="en")
        self.assertEqual(mock_cache_set.await_args.args[0], "home:data:en")
        self.assertEqual(captured_videos["videos"][0]["title"], "Translated Title")

    def test_transform_video_card_prefers_translated_title(self):
        card = transformers.transform_video_card(
            {"bvid": "BV17x411w7KC", "title": "Original", "translated_title": "Translated"}
        )
        self.assertEqual(card["title"], "Translated")
        fallback = transformers.transform_video_card({"bvid": "BV17x411w7KC", "title": "Original"})
        self.assertEqual(fallback["title"], "Original")

    async def test_preferences_page_renders_bili_locale_dropdown(self):
        client = miku.app.app.test_client()
        resp = await client.get("/preferences")
        body = await resp.get_data(as_text=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('id="bili_locale_dropdown"', body)
        self.assertIn('data-bili-locale-value="off"', body)
        self.assertIn('data-bili-locale-value="zh-hant"', body)
        self.assertIn('data-bili-locale-value="en"', body)

    async def test_video_api_and_view_apply_bili_locale_translations(self):
        def handle_video_api(api):
            if "related" in api.url:
                return [{"bvid": "BVrel", "title": "原相关", "translated_title": "Translated Related"}]
            return {
                "bvid": "BV17x411w7KC",
                "title": "Translated Video",
                "pages": [{"page": 1, "part": "Хоп", "translated_part": "Hop"}],
            }

        fake_api = FakeApi.factory(handler=handle_video_api)
        v = video.Video(bvid="BV17x411w7KC")
        with patch.object(video, "Api", fake_api):
            await v.get_info(bili_locale="en")
            await v.get_related(bili_locale="en")

        self.assertEqual(len(fake_api.calls), 2)
        for call in fake_api.calls:
            self.assertEqual(
                json.loads(call.params["x-bili-locale-json"]),
                {"c_locale": {"language": "en"}, "always_translate": True},
            )
            self.assertNotIn("x-bili-device-req-json", call.params)

        class FakeVideo:
            def __init__(self, *args, **kwargs):
                pass

            async def get_info(self, *, bili_locale=None):
                return {
                    "bvid": "BV17x411w7KC",
                    "title": "Translated Title",
                    "owner": {"mid": 1, "name": "UP", "face": ""},
                    "stat": {"view": 10, "like": 1, "coin": 1, "favorite": 1, "share": 1},
                    "tid": 1,
                    "tname": "",
                    "desc": "Translated Desc",
                    "pubdate": 1700000000,
                    "duration": 60,
                    "pages": [{"page": 1, "part": "Хоп", "translated_part": "Hop"}],
                }

            async def get_tags(self, page_index=0):
                return []

            async def get_related(self, *, bili_locale=None):
                return [
                    {
                        "bvid": f"BVrel{i:02d}",
                        "title": f"原相关{i}",
                        "translated_title": f"Translated Related {i}",
                        "pic": f"https://i0.hdslb.com/bfs/archive/r{i}.jpg",
                        "duration": 60 + i,
                        "owner": {"mid": 10 + i, "name": f"Author {i}", "face": "https://i0.hdslb.com/face.jpg"},
                        "stat": {"view": 100 + i, "like": 5, "danmaku": 9},
                        "desc": "unused heavy desc",
                        "rights": {"bp": 0},
                    }
                    for i in range(20)
                ]

            async def get_pages(self):
                return [{"page": 1, "part": "Хоп"}]

        captured_ctx = {}
        mock_cache_set = AsyncMock()

        async def fake_render(template, **kwargs):
            captured_ctx.update(kwargs)
            return "ok"

        client = miku.app.app.test_client()
        with (
            patch.object(views_video.video, "Video", FakeVideo),
            patch.object(views_video, "cache_minutes", return_value=5),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", mock_cache_set),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", fake_render),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value={})),
        ):
            resp = await client.get("/video/BV17x411w7KC", headers={"Cookie": "bili_locale=en"})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_cache_set.await_args.args[0], "video:data:BV17x411w7KC:0:en")
        self.assertEqual(captured_ctx["vset"][0]["part"], "Hop")
        self.assertEqual(captured_ctx["vrelated"][0]["title"], "Translated Related 0")
        cached_related = mock_cache_set.await_args.args[1]["vrelated"]
        self.assertEqual(len(cached_related), views_video._VIDEO_RELATED_LIMIT)
        self.assertEqual(
            cached_related[0],
            {
                "bvid": "BVrel00",
                "title": "Translated Related 0",
                "pic": "https://i0.hdslb.com/bfs/archive/r0.jpg",
                "duration": 60,
                "owner": {"name": "Author 0"},
                "stat": {"view": 100},
            },
        )

    async def test_space_and_search_forward_bili_locale(self):
        fake_space_api = FakeApi.factory(response={"list": {"vlist": [{"bvid": "BV1", "title": "Translated"}]}})

        with patch.object(user, "Api", fake_space_api):
            await user.User(uid=122541).get_videos(bili_locale="en")
        captured_user_params = fake_space_api.calls[-1].params
        self.assertEqual(
            json.loads(captured_user_params["x-bili-locale-json"]),
            {"c_locale": {"language": "en"}, "always_translate": True},
        )
        self.assertEqual(captured_user_params["x-bili-device-req-json"], user._SPACE_DEVICE_REQ_JSON)

        mock_get_videos = AsyncMock(return_value={"list": {"vlist": [{"bvid": "BV1", "title": "Translated"}]}})
        mock_cache_set = AsyncMock()
        client = miku.app.app.test_client()
        with (
            patch.object(user.User, "get_user_info", AsyncMock(return_value={"name": "UP"})),
            patch.object(user.User, "get_videos", mock_get_videos),
            patch.object(views_space, "cache_minutes", return_value=5),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_set", mock_cache_set),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            resp = await client.get("/space/122541", headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp.status_code, 200)
        mock_get_videos.assert_awaited_once_with(pn=1, ps=30, bili_locale="en")
        self.assertEqual(mock_cache_set.await_args.args[0], "space:data:122541:en")

        mock_search = AsyncMock(return_value={"result": [], "page": 1, "numPages": 0, "numResults": 0})
        with (
            patch.object(views_home.search, "search_by_type", mock_search),
            patch.object(views_home, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            resp_search = await client.get("/search?q=miku", headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp_search.status_code, 200)
        self.assertEqual(mock_search.await_args.kwargs["bili_locale"], "en")

    async def test_comments_apply_translated_content_and_locale_params(self):
        fake_comment_api = FakeApi.factory(
            response={
                "cursor": {"all_count": 1, "is_end": True},
                "replies": [
                    {
                        "rpid": 100,
                        "content": {"message": "原文评论"},
                        "translated_content": {"message": "Translated comment"},
                        "replies": [
                            {
                                "rpid": 101,
                                "content": {"message": "子评论"},
                                "translated_content": {"message": "Translated sub-comment"},
                            }
                        ],
                    }
                ],
            }
        )

        with patch.object(comment, "Api", fake_comment_api):
            res = await comment.get_comments(
                "BV17x411w7KC",
                comment.CommentResourceType.VIDEO,
                1,
                comment.OrderType.LIKE,
                bili_locale="en",
            )
        captured_params = fake_comment_api.calls[-1].params
        self.assertEqual(
            json.loads(captured_params["x-bili-locale-json"]),
            {"c_locale": {"language": "en"}, "always_translate": True},
        )
        self.assertNotIn("x-bili-device-req-json", captured_params)
        self.assertEqual(res["replies"][0]["content"]["message"], "Translated comment")
        self.assertEqual(res["replies"][0]["replies"][0]["content"]["message"], "Translated sub-comment")

        mock_get_comments = AsyncMock(
            return_value={"page": {"count": 0}, "replies": [], "next_offset": "", "is_end": True}
        )
        client = miku.app.app.test_client()
        with (
            patch.object(views_video.comment, "get_comments", mock_get_comments),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            resp = await client.get(
                "/api/component/meta/BV17x411w7KC/0",
                headers={"Cookie": "bili_locale=en"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_get_comments.await_args.kwargs["bili_locale"], "en")

    async def test_danmaku_protobuf_parser_and_locale_route(self):
        def _varint(val: int) -> bytes:
            out = bytearray()
            while val > 0x7F:
                out.append((val & 0x7F) | 0x80)
                val >>= 7
            out.append(val)
            return bytes(out)

        def _field_varint(num: int, val: int) -> bytes:
            return _varint((num << 3) | 0) + _varint(val)

        def _field_bytes(num: int, payload: bytes) -> bytes:
            return _varint((num << 3) | 2) + _varint(len(payload)) + payload

        elem = (
            _field_varint(2, 12500)
            + _field_varint(3, 1)
            + _field_varint(4, 25)
            + _field_varint(5, 16777215)
            + _field_bytes(7, b"Holy Land Pilgrimage")
        )
        reply_pb = _field_bytes(1, elem)

        parsed = danmaku.parse_danmaku_pb(reply_pb)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["text"], "Holy Land Pilgrimage")
        self.assertEqual(parsed[0]["time"], 12.5)
        self.assertEqual(parsed[0]["mode"], "rtl")

        class FakeDanmakuVideo:
            async def get_danmaku_pb(self, page_index=None, cid=None, *, bili_locale=None):
                self.seen_locale = bili_locale
                return [reply_pb]

        fake_v = FakeDanmakuVideo()
        client = miku.app.app.test_client()
        url = sign_danmaku_url("BV17x411w7KC", 0)
        media_res._danmaku_neg_cache.clear()
        with (
            patch.object(media_res, "make_video", return_value=fake_v),
            patch.object(media_res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(media_res.appredis, "setex", AsyncMock()),
        ):
            resp = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp.status_code, 200)
        data = await resp.get_json()
        self.assertEqual(data[0]["text"], "Holy Land Pilgrimage")
        self.assertEqual(fake_v.seen_locale, "en")

    async def test_get_danmaku_pb_fetches_segments_matching_duration(self):
        requested_segments = []

        class FakeResp:
            status_code = 200
            headers = {"content-type": "application/octet-stream"}
            content = b"\x08\x01"

        class FakeClient:
            async def request(self, method, url, **kwargs):
                seg_idx = int(parse_qs(urlparse(url).query)["segment_index"][0])
                requested_segments.append(seg_idx)
                return FakeResp()

        v = video.Video(bvid="BV17x411w7KC")
        v._info = {"duration": 780, "pages": [{"cid": 999, "duration": 780}]}
        with (
            patch.object(video, "get_bili_client", AsyncMock(return_value=FakeClient())),
            patch.object(video, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch("miku.api.client.get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
        ):
            segs = await v.get_danmaku_pb(0, bili_locale="en")
        self.assertEqual(requested_segments, [1, 2, 3])
        self.assertEqual(len(segs), 3)
        self.assertFalse(v._danmaku_pb_incomplete)

    def test_parse_danmaku_pb_rejects_truncated_messages(self):
        with self.assertRaises(ValueError):
            danmaku.parse_danmaku_pb(b"\x0a\x07\x3a\x05Hi")

        with self.assertRaises(ValueError):
            danmaku.parse_danmaku_pb(b"\x0a\x04\x3a\x05Hi")

        valid_elem = b"\x0a\x04\x3a\x02Hi"
        with self.assertRaises(ValueError):
            danmaku.parse_danmaku_pb(valid_elem + b"\x0a\x07\x3a\x05Hi")

    async def test_get_danmaku_pb_marks_incomplete_on_error_and_exceeding_limit(self):
        class PartialResp:
            def __init__(self, status_code):
                self.status_code = status_code
                self.headers = {"content-type": "application/octet-stream"}
                self.content = b"\x08\x01"

        class PartialClient:
            def __init__(self):
                self.calls = 0

            async def request(self, method, url, **kwargs):
                self.calls += 1
                return PartialResp(200 if self.calls == 1 else 503)

        v = video.Video(bvid="BV17x411w7KC")
        v._info = {"duration": 780, "pages": [{"cid": 999, "duration": 780}]}
        with (
            patch.object(video, "get_bili_client", AsyncMock(return_value=PartialClient())),
            patch.object(video, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch("miku.api.client.get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
        ):
            segs = await v.get_danmaku_pb(0, bili_locale="en")
        self.assertEqual(len(segs), 1)
        self.assertTrue(v._danmaku_pb_incomplete)
        self.assertFalse(v._danmaku_pb_exceeded_limit)

        v_long = video.Video(bvid="BV17x411w7KC")
        v_long._info = {"duration": 9000, "pages": [{"cid": 999, "duration": 9000}]}
        segs_long = await v_long.get_danmaku_pb(0, bili_locale="en", max_segments=20)
        self.assertEqual(segs_long, [])
        self.assertTrue(v_long._danmaku_pb_incomplete)
        self.assertTrue(v_long._danmaku_pb_exceeded_limit)

    async def test_get_danmaku_pb_marks_incomplete_when_duration_unknown_or_non_positive(self):
        for info in (
            {"pages": [{"cid": 999}]},
            {"duration": 0, "pages": [{"cid": 999, "duration": 0}]},
            {"duration": -10, "pages": [{"cid": 999, "duration": -10}]},
            {"duration": "bad", "pages": [{"cid": 999, "duration": "not-a-number"}]},
            {"duration": True, "pages": [{"cid": 999, "duration": {"bad": 1}}]},
        ):
            with self.subTest(info=info):
                v = video.Video(bvid="BV17x411w7KC")
                v._info = info
                mock_client = AsyncMock()
                with patch.object(video, "get_bili_client", mock_client):
                    segs = await v.get_danmaku_pb(0, bili_locale="en")
                self.assertEqual(segs, [])
                self.assertTrue(v._danmaku_pb_incomplete)
                self.assertFalse(v._danmaku_pb_exceeded_limit)
                mock_client.assert_not_awaited()

    async def test_get_danmaku_pb_falls_back_to_top_level_duration_on_unparseable_page_duration(self):
        requested_segments = []

        class FakeResp:
            status_code = 200
            headers = {"content-type": "application/octet-stream"}
            content = b"\x08\x01"

        class FakeClient:
            async def request(self, method, url, **kwargs):
                seg_idx = int(parse_qs(urlparse(url).query)["segment_index"][0])
                requested_segments.append(seg_idx)
                return FakeResp()

        v = video.Video(bvid="BV17x411w7KC")
        v._info = {"duration": "400", "pages": [{"cid": 999, "duration": "invalid"}]}
        with (
            patch.object(video, "get_bili_client", AsyncMock(return_value=FakeClient())),
            patch.object(video, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch("miku.api.client.get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
        ):
            segs = await v.get_danmaku_pb(0, bili_locale="en")
        self.assertEqual(requested_segments, [1, 2])
        self.assertEqual(len(segs), 2)
        self.assertFalse(v._danmaku_pb_incomplete)

    async def test_get_danmaku_pb_fetches_segments_concurrently_with_bounded_concurrency_and_order(self):
        in_flight = 0
        max_in_flight = 0

        class FakeResp:
            def __init__(self, payload: bytes):
                self.status_code = 200
                self.headers = {"content-type": "application/octet-stream"}
                self.content = payload

        class FakeClient:
            async def request(self, method, url, **kwargs):
                nonlocal in_flight, max_in_flight
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
                seg_idx = int(parse_qs(urlparse(url).query)["segment_index"][0])
                try:
                    await asyncio.sleep(0.025 if seg_idx % 2 == 1 else 0.005)
                    return FakeResp(f"seg-{seg_idx}".encode())
                finally:
                    in_flight -= 1

        v = video.Video(bvid="BV17x411w7KC")
        v._info = {"duration": 3600, "pages": [{"cid": 999, "duration": 3600}]}
        with (
            patch.object(video, "get_bili_client", AsyncMock(return_value=FakeClient())),
            patch.object(video, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch("miku.api.client.get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
        ):
            segs = await v.get_danmaku_pb(0, bili_locale="en", concurrency=3)

        self.assertEqual(max_in_flight, 3)
        self.assertEqual(segs, [f"seg-{i}".encode() for i in range(1, 11)])
        self.assertFalse(v._danmaku_pb_incomplete)

    async def test_get_danmaku_pb_aborts_queued_segments_on_error(self):
        class FakeResp:
            def __init__(self, status_code: int, content_type: str, payload: bytes):
                self.status_code = status_code
                self.headers = {"content-type": content_type}
                self.content = payload

        class FakeClient:
            def __init__(self, status_code: int, content_type: str):
                self.status_code = status_code
                self.content_type = content_type
                self.started: list[int] = []

            async def request(self, method, url, **kwargs):
                seg_idx = int(parse_qs(urlparse(url).query)["segment_index"][0])
                self.started.append(seg_idx)
                if seg_idx == 2:
                    await asyncio.sleep(0.005)
                    return FakeResp(self.status_code, self.content_type, b"error")
                await asyncio.sleep(0.02)
                return FakeResp(200, "application/octet-stream", f"seg-{seg_idx}".encode())

        for failure_status, failure_ct in (
            (503, "application/octet-stream"),
            (200, "text/html; charset=utf-8"),
        ):
            with self.subTest(status=failure_status, content_type=failure_ct):
                fake_client = FakeClient(failure_status, failure_ct)
                v = video.Video(bvid="BV17x411w7KC")
                v._info = {"duration": 3600, "pages": [{"cid": 999, "duration": 3600}]}
                with (
                    patch.object(video, "get_bili_client", AsyncMock(return_value=fake_client)),
                    patch.object(video, "_get_anonymous_cookies", AsyncMock(return_value={})),
                    patch(
                        "miku.api.client.get_wbi_mixin_key",
                        AsyncMock(return_value="0123456789abcdef0123456789abcdef"),
                    ),
                ):
                    segs = await v.get_danmaku_pb(0, bili_locale="en", concurrency=2)

                self.assertEqual(segs, [b"seg-1"])
                self.assertTrue(v._danmaku_pb_incomplete)
                self.assertFalse(v._danmaku_pb_exceeded_limit)
                self.assertEqual(set(fake_client.started), {1, 2})

    async def test_get_danmaku_pb_propagates_transport_exception_and_aborts_queued(self):
        started: set[int] = set()
        completed: set[int] = set()

        class FakeResp:
            status_code = 200
            headers = {"content-type": "application/octet-stream"}
            content = b"seg-1"

        class FakeClient:
            async def request(self, method, url, **kwargs):
                seg_idx = int(parse_qs(urlparse(url).query)["segment_index"][0])
                started.add(seg_idx)
                if seg_idx == 2:
                    await asyncio.sleep(0.005)
                    raise RuntimeError("network failure")
                await asyncio.sleep(0.02)
                completed.add(seg_idx)
                return FakeResp()

        v = video.Video(bvid="BV17x411w7KC")
        v._info = {"duration": 3600, "pages": [{"cid": 999, "duration": 3600}]}
        with (
            patch.object(video, "get_bili_client", AsyncMock(return_value=FakeClient())),
            patch.object(video, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch("miku.api.client.get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
        ):
            with self.assertRaisesRegex(RuntimeError, "network failure"):
                await v.get_danmaku_pb(0, bili_locale="en", concurrency=2)

        self.assertEqual(started, {1, 2})
        self.assertEqual(completed, {1})

    async def test_get_danmaku_pb_20_segments_timing_benchmark(self):
        in_flight = 0
        max_in_flight = 0

        class FakeResp:
            def __init__(self, payload: bytes):
                self.status_code = 200
                self.headers = {"content-type": "application/octet-stream"}
                self.content = payload

        class FakeClient:
            async def request(self, method, url, **kwargs):
                nonlocal in_flight, max_in_flight
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
                seg_idx = int(parse_qs(urlparse(url).query)["segment_index"][0])
                try:
                    await asyncio.sleep(0.05)
                    return FakeResp(f"seg-{seg_idx}".encode())
                finally:
                    in_flight -= 1

        v = video.Video(bvid="BV17x411w7KC")
        v._info = {"duration": 7200, "pages": [{"cid": 999, "duration": 7200}]}
        with (
            patch.object(video, "get_bili_client", AsyncMock(return_value=FakeClient())),
            patch.object(video, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch("miku.api.client.get_wbi_mixin_key", AsyncMock(return_value="0123456789abcdef0123456789abcdef")),
        ):
            t0 = time.perf_counter()
            segs = await v.get_danmaku_pb(0, bili_locale="en")
            elapsed = time.perf_counter() - t0

        self.assertEqual(max_in_flight, 5)
        self.assertEqual(segs, [f"seg-{i}".encode() for i in range(1, 21)])
        self.assertFalse(v._danmaku_pb_incomplete)
        self.assertLess(elapsed, 0.55)

    async def test_get_danmaku_pb_retries_wbi_403_json_via_shared_helper(self):
        import miku.api.client as bili_client

        old_mixin = "0123456789abcdef0123456789abcdef"
        new_mixin = "fedcba9876543210fedcba9876543210"
        seen_quotes: list[bool | None] = []
        attempts_by_seg: dict[int, int] = {}

        class FakeResp:
            def __init__(self, status_code: int, content_type: str, content: bytes = b"", json_data=None):
                self.status_code = status_code
                self.headers = {"content-type": content_type}
                self.content = content
                self._json_data = json_data

            def json(self):
                return self._json_data

        class FakeClient:
            async def request(self, method, url, **kwargs):
                seen_quotes.append(kwargs.get("quote"))
                seg_idx = int(parse_qs(urlparse(url).query)["segment_index"][0])
                attempts_by_seg[seg_idx] = attempts_by_seg.get(seg_idx, 0) + 1
                await asyncio.sleep(0)
                if attempts_by_seg[seg_idx] == 1:
                    return FakeResp(200, "application/json; charset=utf-8", json_data={"code": -403})
                return FakeResp(200, "application/octet-stream", content=f"pb-{seg_idx}".encode())

        fetch_key_calls = 0

        async def fake_get_mixin(credential=None):
            nonlocal fetch_key_calls
            fetch_key_calls += 1
            return old_mixin if fetch_key_calls == 1 else new_mixin

        bili_client.recalculate_wbi()
        self.addCleanup(bili_client.recalculate_wbi)
        v = video.Video(bvid="BV17x411w7KC")
        v._info = {"duration": 700, "pages": [{"cid": 999, "duration": 700}]}
        with (
            patch.object(video, "get_bili_client", AsyncMock(return_value=FakeClient())),
            patch.object(video, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch.object(bili_client, "_get_mixin_key", side_effect=fake_get_mixin),
        ):
            segs = await v.get_danmaku_pb(0, bili_locale="en", concurrency=2)

        self.assertEqual(segs, [b"pb-1", b"pb-2"])
        self.assertFalse(v._danmaku_pb_incomplete)
        self.assertEqual(fetch_key_calls, 2)
        self.assertTrue(all(q is False for q in seen_quotes))

    async def test_danmaku_locale_empty_pb_and_xml_sets_negative_cache(self):
        empty_xml = '<?xml version="1.0" encoding="UTF-8"?><i></i>'
        url = sign_danmaku_url("BV17x411w7KC", 0)
        client = miku.app.app.test_client()
        sf_key = "BV17x411w7KC:0:en"

        class EmptyPbAndXmlVideo:
            _danmaku_pb_incomplete = False

            async def get_danmaku_pb(self, page_index=None, cid=None, *, bili_locale=None):
                return []

            async def get_danmaku_xml(self, page_index=None):
                return empty_xml

        media_res._danmaku_neg_cache.clear()
        with (
            patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
            patch.object(media_res, "make_video", return_value=EmptyPbAndXmlVideo()),
            patch.object(media_res.appredis, "mget", AsyncMock(return_value=[None, "[]"])),
            patch.object(media_res.appredis, "setex", AsyncMock()),
        ):
            resp_cached = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp_cached.status_code, 200)
        self.assertEqual(await resp_cached.get_json(), [])
        self.assertTrue(media_res._danmaku_neg_cache.get(sf_key))

        media_res._danmaku_neg_cache.clear()
        with (
            patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
            patch.object(media_res, "make_video", return_value=EmptyPbAndXmlVideo()),
            patch.object(media_res.appredis, "mget", AsyncMock(return_value=[None, None])),
            patch.object(media_res.appredis, "setex", AsyncMock()),
        ):
            resp_upstream = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp_upstream.status_code, 200)
        self.assertEqual(await resp_upstream.get_json(), [])
        self.assertTrue(media_res._danmaku_neg_cache.get(sf_key))

        class IncompletePbVideo:
            _danmaku_pb_incomplete = True

            async def get_danmaku_pb(self, page_index=None, cid=None, *, bili_locale=None):
                return []

            async def get_danmaku_xml(self, page_index=None):
                return empty_xml

        media_res._danmaku_neg_cache.clear()
        with (
            patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
            patch.object(media_res, "make_video", return_value=IncompletePbVideo()),
            patch.object(media_res.appredis, "mget", AsyncMock(return_value=[None, "[]"])),
            patch.object(media_res.appredis, "setex", AsyncMock()),
        ):
            resp_incomplete = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp_incomplete.status_code, 200)
        self.assertEqual(await resp_incomplete.get_json(), [])
        self.assertIsNone(media_res._danmaku_neg_cache.get(sf_key))

    async def test_danmaku_locale_xml_fallback_and_caching(self):
        xml_payload = '<?xml version="1.0" encoding="UTF-8"?><i><d p="1.5,1,25,16777215">Fallback text</d></i>'
        url = sign_danmaku_url("BV17x411w7KC", 0)
        client = miku.app.app.test_client()

        class FailingPbVideo:
            async def get_danmaku_pb(self, page_index=None, cid=None, *, bili_locale=None):
                raise RuntimeError("pb transport error")

            async def get_danmaku_xml(self, page_index=None):
                return xml_payload

        setex_mock = AsyncMock()
        media_res._danmaku_neg_cache.clear()
        with (
            patch.object(media_res, "make_video", return_value=FailingPbVideo()),
            patch.object(media_res.appredis, "mget", AsyncMock(return_value=[None, None])),
            patch.object(media_res.appredis, "setex", setex_mock),
        ):
            resp = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp.status_code, 200)
        data = await resp.get_json()
        self.assertEqual(data[0]["text"], "Fallback text")
        written_keys = [call.args[0] for call in setex_mock.await_args_list]
        self.assertIn("miku_danmaku_json_BV17x411w7KC_0", written_keys)
        self.assertNotIn("miku_danmaku_json_BV17x411w7KC_0_en", written_keys)

        class EmptyPbVideo:
            _danmaku_pb_incomplete = False

            async def get_danmaku_pb(self, page_index=None, cid=None, *, bili_locale=None):
                return []

            async def get_danmaku_xml(self, page_index=None):
                return xml_payload

        setex_empty = AsyncMock()
        media_res._danmaku_neg_cache.clear()
        with (
            patch.object(media_res, "make_video", return_value=EmptyPbVideo()),
            patch.object(media_res.appredis, "mget", AsyncMock(return_value=[None, None])),
            patch.object(media_res.appredis, "setex", setex_empty),
        ):
            resp2 = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp2.status_code, 200)
        written_keys2 = [call.args[0] for call in setex_empty.await_args_list]
        self.assertIn("miku_danmaku_json_BV17x411w7KC_0", written_keys2)
        self.assertIn("miku_danmaku_json_BV17x411w7KC_0_en", written_keys2)

        cached_default_json = '[{"text":"Cached Default","mode":"rtl","time":1.5,"style":{}}]'
        setex_fail_cached = AsyncMock()
        media_res._danmaku_neg_cache.clear()
        with (
            patch.object(media_res, "make_video", return_value=FailingPbVideo()),
            patch.object(media_res.appredis, "mget", AsyncMock(return_value=[None, cached_default_json])),
            patch.object(media_res.appredis, "setex", setex_fail_cached),
            patch.object(media_res, "parse_danmaku", side_effect=AssertionError("must not parse cached JSON")),
        ):
            resp3 = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp3.status_code, 200)
        self.assertEqual((await resp3.get_json())[0]["text"], "Cached Default")
        setex_fail_cached.assert_not_awaited()

        setex_empty_cached = AsyncMock()
        media_res._danmaku_neg_cache.clear()
        with (
            patch.object(media_res, "make_video", return_value=EmptyPbVideo()),
            patch.object(media_res.appredis, "mget", AsyncMock(return_value=[None, cached_default_json])),
            patch.object(media_res.appredis, "setex", setex_empty_cached),
            patch.object(media_res, "parse_danmaku", side_effect=AssertionError("must not parse cached JSON")),
        ):
            resp4 = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp4.status_code, 200)
        self.assertEqual((await resp4.get_json())[0]["text"], "Cached Default")
        setex_empty_cached.assert_awaited_once_with(
            "miku_danmaku_json_BV17x411w7KC_0_en",
            media_res.DANMAKU_CACHE_TTL,
            cached_default_json,
        )

    async def test_danmaku_pb_typed_fields_and_style_reuse(self):
        def _varint(val: int) -> bytes:
            out = bytearray()
            while val > 0x7F:
                out.append((val & 0x7F) | 0x80)
                val >>= 7
            out.append(val)
            return bytes(out)

        def _field_varint(num: int, val: int) -> bytes:
            return _varint((num << 3) | 0) + _varint(val)

        def _field_bytes(num: int, payload: bytes) -> bytes:
            return _varint((num << 3) | 2) + _varint(len(payload)) + payload

        elem_white_1 = (
            _field_varint(2, 12500)
            + _field_varint(3, 1)
            + _field_varint(4, 25)
            + _field_varint(5, 16777215)
            + _field_bytes(7, b"First")
        )
        elem_black_default_size = (
            _field_varint(2, 5000)
            + _field_varint(3, 4)
            + _field_varint(4, 0)
            + _field_varint(5, 0)
            + _field_bytes(7, b"Black")
        )
        elem_mode7 = (
            _field_varint(2, 7000)
            + _field_varint(3, 7)
            + _field_varint(4, 25)
            + _field_varint(5, 16777215)
            + _field_bytes(7, b'[0.5,0.5,"1-1",1.0,"Special"]')
        )
        elem_invalid_mode = (
            _field_varint(2, 8000)
            + _field_varint(3, 2)
            + _field_varint(4, 25)
            + _field_varint(5, 16777215)
            + _field_bytes(7, b"Skip")
        )
        payload = (
            _field_bytes(1, elem_white_1)
            + _field_bytes(1, elem_black_default_size)
            + _field_bytes(1, elem_mode7)
            + _field_bytes(1, elem_invalid_mode)
        )
        parsed = danmaku.parse_danmaku_pb(payload)
        self.assertEqual([item["text"] for item in parsed], ["First", "Black", "Special"])
        self.assertEqual(parsed[1]["mode"], "bottom")
        self.assertEqual(parsed[1]["style"]["fontSize"], "25px")
        self.assertEqual(parsed[1]["style"]["color"], "#000000")
        self.assertEqual(parsed[1]["style"]["strokeStyle"], "#fff")
        self.assertIs(parsed[0]["style"], parsed[2]["style"])

    async def test_danmaku_locale_cold_misses_parse_off_event_loop(self):
        import threading

        loop_tid = threading.get_ident()
        pb_tids: list[int] = []
        xml_tids: list[int] = []
        json_tids: list[int] = []
        orig_parse_pb = media_res.parse_danmaku_pb
        orig_parse_xml = media_res.parse_danmaku
        orig_to_json = media_res.pydantic_core.to_json

        def record_pb(seg):
            pb_tids.append(threading.get_ident())
            return orig_parse_pb(seg)

        def record_xml(xml_text):
            xml_tids.append(threading.get_ident())
            return orig_parse_xml(xml_text)

        def record_to_json(obj):
            json_tids.append(threading.get_ident())
            return orig_to_json(obj)

        reply_pb = b"\x0a\x04\x3a\x02Hi"
        xml_payload = '<?xml version="1.0" encoding="UTF-8"?><i><d p="1.5,1,25,16777215">Fallback</d></i>'
        client = miku.app.app.test_client()
        url = sign_danmaku_url("BV17x411w7KC", 0)

        class PbVideo:
            _danmaku_pb_incomplete = False

            async def get_danmaku_pb(self, page_index=None, cid=None, *, bili_locale=None):
                return [reply_pb]

        media_res._danmaku_neg_cache.clear()
        with (
            patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
            patch.object(media_res, "make_video", return_value=PbVideo()),
            patch.object(media_res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(media_res.appredis, "setex", AsyncMock()),
            patch.object(media_res, "parse_danmaku_pb", side_effect=record_pb),
            patch.object(media_res.pydantic_core, "to_json", side_effect=record_to_json),
        ):
            resp_pb = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp_pb.status_code, 200)
        self.assertEqual((await resp_pb.get_json())[0]["text"], "Hi")
        self.assertEqual(len(pb_tids), 1)
        self.assertNotEqual(pb_tids[0], loop_tid)
        self.assertEqual(json_tids[-1], pb_tids[0])

        class EmptyPbFallbackXmlVideo:
            _danmaku_pb_incomplete = False

            async def get_danmaku_pb(self, page_index=None, cid=None, *, bili_locale=None):
                return []

            async def get_danmaku_xml(self, page_index=None):
                return xml_payload

        media_res._danmaku_neg_cache.clear()
        with (
            patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
            patch.object(media_res, "make_video", return_value=EmptyPbFallbackXmlVideo()),
            patch.object(media_res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(media_res.appredis, "setex", AsyncMock()),
            patch.object(media_res, "parse_danmaku", side_effect=record_xml),
            patch.object(media_res.pydantic_core, "to_json", side_effect=record_to_json),
        ):
            resp_xml = await client.get(url, headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp_xml.status_code, 200)
        self.assertEqual((await resp_xml.get_json())[0]["text"], "Fallback")
        self.assertEqual(len(xml_tids), 1)
        self.assertNotEqual(xml_tids[0], loop_tid)
        self.assertEqual(json_tids[-1], xml_tids[0])

    async def test_space_page2_singleflight_key_includes_bili_locale(self):
        seen_keys = []
        orig_do = views_space._space_sf.do

        async def record_do(key, fn):
            seen_keys.append(key)
            return await orig_do(key, fn)

        class FakeUser:
            def __init__(self, *args, **kwargs):
                pass

            async def get_user_info(self):
                return {"mid": 123, "name": "UP"}

            async def get_videos(self, **kwargs):
                return {"list": {"vlist": []}, "page": {"count": 0, "pn": 2, "ps": 28}}

        client = miku.app.app.test_client()
        with (
            patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
            patch.object(views_space._space_sf, "do", side_effect=record_do),
            patch.object(views_space.user, "User", FakeUser),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            resp_p2_en = await client.get("/space/123?i=2", headers={"Cookie": "bili_locale=en"})
            resp_p2_en_dup = await client.get("/space/123?i=2", headers={"Cookie": "bili_locale=en"})
            resp_p2_none = await client.get("/space/123?i=2")
            resp_q_colon_none = await client.get("/space/123?q=foo:en")
            resp_q_en = await client.get("/space/123?q=foo", headers={"Cookie": "bili_locale=en"})
        self.assertEqual(resp_p2_en.status_code, 200)
        self.assertEqual(resp_p2_en_dup.status_code, 200)
        self.assertEqual(resp_p2_none.status_code, 200)
        self.assertEqual(resp_q_colon_none.status_code, 200)
        self.assertEqual(resp_q_en.status_code, 200)
        self.assertEqual(seen_keys[0], seen_keys[1])
        self.assertNotEqual(seen_keys[0], seen_keys[2])
        self.assertNotEqual(seen_keys[3], seen_keys[4])


class BilibiliLocaleConfigTests(unittest.IsolatedAsyncioTestCase):
    def test_default_config_enables_bili_locale_with_empty_default(self):
        import os

        from miku.core.bili_locale import resolve_bili_locale
        from miku.core.config import get_default_config

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BILI_LOCALE_ENABLED", None)
            os.environ.pop("BILI_DEFAULT_LOCALE", None)
            conf = get_default_config()

        self.assertTrue(conf["bili"]["locale_enabled"])
        self.assertEqual(conf["bili"]["default_locale"], "")
        self.assertIsNone(
            resolve_bili_locale(
                None,
                enabled=conf["bili"]["locale_enabled"],
                default_locale=conf["bili"]["default_locale"],
            )
        )

    def test_env_overrides_disable_and_default_bili_locale(self):
        import os

        from miku.core.bili_locale import get_default_bili_locale, is_bili_locale_enabled, resolve_bili_locale
        from miku.core.config import load_config

        with patch.dict(
            os.environ,
            {"BILI_LOCALE_ENABLED": "false", "BILI_DEFAULT_LOCALE": "en"},
            clear=False,
        ):
            conf = load_config(config_path="/nonexistent/config.toml")

        self.assertFalse(is_bili_locale_enabled(conf))
        self.assertEqual(get_default_bili_locale(conf), "en")
        self.assertIsNone(
            resolve_bili_locale(
                "ja",
                enabled=is_bili_locale_enabled(conf),
                default_locale=get_default_bili_locale(conf),
            )
        )

        with patch.dict(
            os.environ,
            {"BILI_LOCALE_ENABLED": "true", "BILI_DEFAULT_LOCALE": "zh-hant"},
            clear=False,
        ):
            conf_default = load_config(config_path="/nonexistent/config.toml")

        self.assertTrue(is_bili_locale_enabled(conf_default))
        self.assertEqual(get_default_bili_locale(conf_default), "zh-Hant")
        self.assertEqual(
            resolve_bili_locale(
                None,
                enabled=is_bili_locale_enabled(conf_default),
                default_locale=get_default_bili_locale(conf_default),
            ),
            "zh-Hant",
        )
        self.assertIsNone(
            resolve_bili_locale(
                "off",
                enabled=is_bili_locale_enabled(conf_default),
                default_locale=get_default_bili_locale(conf_default),
            )
        )
        self.assertEqual(
            resolve_bili_locale(
                "ja",
                enabled=is_bili_locale_enabled(conf_default),
                default_locale=get_default_bili_locale(conf_default),
            ),
            "ja",
        )

    async def test_preferences_respects_bili_locale_config(self):
        import miku.app as miku_app

        client = miku_app.app.test_client()
        with patch.dict(
            miku_app.appconf["bili"],
            {"locale_enabled": False, "default_locale": "en"},
        ):
            resp_disabled = await client.get("/preferences")
            html_disabled = await resp_disabled.get_data(as_text=True)
        self.assertEqual(resp_disabled.status_code, 200)
        self.assertNotIn('id="bili_locale_dropdown"', html_disabled)

        with patch.dict(
            miku_app.appconf["bili"],
            {"locale_enabled": True, "default_locale": "zh-hant"},
        ):
            resp_enabled = await client.get("/preferences")
            html_enabled = await resp_enabled.get_data(as_text=True)
        self.assertEqual(resp_enabled.status_code, 200)
        self.assertIn('data-default-bili-locale="zh-hant"', html_enabled)

    async def test_home_view_ignores_cookie_when_disabled_and_uses_default_when_unset(self):
        import miku.state as shared

        client = miku.app.app.test_client()
        mock_get_videos = AsyncMock(return_value={"item": []})
        with (
            patch.object(views_home.homepage, "get_videos", mock_get_videos),
            patch.object(views_home, "cache_minutes", return_value=0),
            patch.object(views_home, "render_template_with_theme", AsyncMock(return_value="ok")),
            patch.dict(shared.appconf["bili"], {"locale_enabled": False, "default_locale": "en"}),
        ):
            resp = await client.get("/", headers={"Cookie": "bili_locale=ja"})
        self.assertEqual(resp.status_code, 200)
        mock_get_videos.assert_awaited_once_with()

        mock_get_videos_default = AsyncMock(return_value={"item": []})
        with (
            patch.object(views_home.homepage, "get_videos", mock_get_videos_default),
            patch.object(views_home, "cache_minutes", return_value=0),
            patch.object(views_home, "render_template_with_theme", AsyncMock(return_value="ok")),
            patch.dict(shared.appconf["bili"], {"locale_enabled": True, "default_locale": "en"}),
        ):
            resp_default = await client.get("/")
        self.assertEqual(resp_default.status_code, 200)
        mock_get_videos_default.assert_awaited_once_with(bili_locale="en")


if __name__ == "__main__":
    unittest.main()
