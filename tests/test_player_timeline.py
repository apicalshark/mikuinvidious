# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.views.video as views_video
from miku.api.video import Video
from miku.core.url_signing import verify_signed_pic_subpath
from miku.media.transformers import extract_ugc_season


class TestUgcSeasonPrevNext(unittest.TestCase):
    def _make_vinfo(self, current_bvid: str) -> dict:
        return {
            "bvid": current_bvid,
            "ugc_season": {
                "title": "Concert Collection",
                "sections": [
                    {
                        "title": "Main",
                        "episodes": [
                            {
                                "bvid": "BV1aa411c7m1",
                                "title": "EP1",
                                "arc": {"pic": "http://i0.hdslb.com/1.jpg", "duration": 100},
                            },
                            {
                                "bvid": "BV1aa411c7m2",
                                "title": "EP2",
                                "arc": {"pic": "http://i0.hdslb.com/2.jpg", "duration": 200},
                            },
                            {
                                "bvid": "BV1aa411c7m3",
                                "title": "EP3",
                                "arc": {"pic": "http://i0.hdslb.com/3.jpg", "duration": 300},
                            },
                        ],
                    }
                ],
            },
        }

    def test_extract_ugc_season_prev_and_next_bvid(self):
        first = extract_ugc_season(self._make_vinfo("BV1aa411c7m1"))
        self.assertIsNone(first["prev_bvid"])
        self.assertEqual(first["next_bvid"], "BV1aa411c7m2")

        middle = extract_ugc_season(self._make_vinfo("BV1aa411c7m2"))
        self.assertEqual(middle["prev_bvid"], "BV1aa411c7m1")
        self.assertEqual(middle["next_bvid"], "BV1aa411c7m3")

        last = extract_ugc_season(self._make_vinfo("BV1aa411c7m3"))
        self.assertEqual(last["prev_bvid"], "BV1aa411c7m2")
        self.assertIsNone(last["next_bvid"])


class TestVideoTimelineHelpers(unittest.IsolatedAsyncioTestCase):
    async def test_get_videoshot_and_get_view_points(self):
        v = Video(bvid="BV1xx411c7mD")
        shot_resp = {
            "img_x_len": 10,
            "img_y_len": 10,
            "img_x_size": 160,
            "img_y_size": 90,
            "image": ["//i0.hdslb.com/bfs/videoshot/123.jpg"],
            "index": [0, 5, 10],
        }
        v2_resp = {
            "view_points": [
                {"type": 2, "from": 0, "to": 30, "content": "Intro"},
                {"type": 2, "from": 30, "to": 90, "content": "Chorus"},
            ]
        }
        mock_api = MagicMock()
        mock_api.update_params.return_value = mock_api
        type(mock_api).result = property(lambda _self: AsyncMock(return_value=shot_resp)())

        with patch("miku.api.video.Api", return_value=mock_api):
            got_shot = await v.get_videoshot(cid=12345)
        self.assertEqual(got_shot["image"], ["//i0.hdslb.com/bfs/videoshot/123.jpg"])

        with patch.object(v, "_request_playurl", AsyncMock(return_value=v2_resp)):
            got_points = await v.get_view_points(cid=12345)
        self.assertEqual(len(got_points), 2)
        self.assertEqual(got_points[1]["content"], "Chorus")


class TestTimelineEndpoint(unittest.IsolatedAsyncioTestCase):
    async def test_timeline_endpoint_signs_sprites_normalizes_chapters_and_caches(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(return_value=99999)
        inst.get_videoshot = AsyncMock(
            return_value={
                "img_x_len": 10,
                "img_y_len": 10,
                "img_x_size": 160,
                "img_y_size": 90,
                "image": ["//i0.hdslb.com/bfs/videoshot/test_sheet.jpg"],
                "index": [0, 5, 10, 15],
            }
        )
        inst.get_view_points = AsyncMock(
            return_value=[
                {"type": 2, "from": 60, "to": 120, "content": "Main"},
                {"type": 2, "from": 0, "to": 60, "content": "Opening"},
                {"type": 2, "from": 10, "to": 10, "content": "Invalid"},
            ]
        )

        cache_store = {}

        async def fake_cache_get(key, _ttl):
            return cache_store.get(key)

        async def fake_cache_set(key, val, _ttl):
            cache_store[key] = val

        with (
            patch.object(views_video.video, "Video", return_value=inst),
            patch.object(views_video, "cache_get", side_effect=fake_cache_get),
            patch.object(views_video, "cache_set", side_effect=fake_cache_set),
        ):
            client = app.test_client()
            resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Cache"), "MISS")
            data = json.loads(await resp.get_data(as_text=True))

            sb = data["storyboard"]
            self.assertIsNotNone(sb)
            self.assertEqual(len(sb["images"]), 1)
            signed_url = sb["images"][0]
            self.assertTrue(signed_url.startswith("/proxy/pic/s/"))
            subpath = signed_url[len("/proxy/pic/") :]
            self.assertEqual(verify_signed_pic_subpath(subpath), "i0.hdslb.com/bfs/videoshot/test_sheet.jpg")
            self.assertEqual(sb["index"], [0, 5, 10, 15])

            self.assertEqual(
                data["chapters"],
                [
                    {"from": 0.0, "to": 60.0, "title": "Opening"},
                    {"from": 60.0, "to": 120.0, "title": "Main"},
                ],
            )

            resp2 = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(resp2.headers.get("X-Cache"), "HIT")
            self.assertEqual(inst.get_videoshot.await_count, 1)

    async def test_timeline_endpoint_degrades_silently_and_rejects_bad_vid(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(side_effect=RuntimeError("upstream down"))

        with (
            patch.object(views_video.video, "Video", return_value=inst),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
        ):
            client = app.test_client()
            bad = await client.get("/api/component/timeline/invalid!/0")
            self.assertEqual(bad.status_code, 400)

            resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp.status_code, 200)
            data = json.loads(await resp.get_data(as_text=True))
            self.assertEqual(data, {"storyboard": None, "chapters": []})

    async def test_timeline_reuses_cached_cid_without_calling_get_cid(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(side_effect=AssertionError("get_cid should not be called on warm video cache"))
        inst.get_videoshot = AsyncMock(
            return_value={
                "image": ["//i0.hdslb.com/bfs/videoshot/warm.jpg"],
                "index": [0, 10],
            }
        )
        inst.get_view_points = AsyncMock(return_value=[{"from": 0, "to": 15, "content": "Intro"}])

        cache_store = {
            "video:data:BV1xx411c7mD:0": {
                "vinfo": {"bvid": "BV1xx411c7mD", "cid": 11111},
                "vset": [{"page": 1, "cid": 54321, "part": "P1"}],
            }
        }

        async def fake_cache_get(key, _ttl):
            return cache_store.get(key)

        async def fake_cache_set(key, val, _ttl):
            cache_store[key] = val

        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "cache_get", side_effect=fake_cache_get),
            patch.object(views_video, "cache_set", side_effect=fake_cache_set),
        ):
            client = app.test_client()
            resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Cache"), "MISS")

        self.assertEqual(inst.get_cid.await_count, 0)
        inst.get_videoshot.assert_awaited_once_with(cid=54321)
        inst.get_view_points.assert_awaited_once_with(cid=54321)
        upstream_calls = inst.get_cid.await_count + inst.get_videoshot.await_count + inst.get_view_points.await_count
        self.assertEqual(upstream_calls, 2)

    async def test_timeline_reuses_cached_cid_multipart_and_fallbacks(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(return_value=77777)
        inst.get_videoshot = AsyncMock(return_value={})
        inst.get_view_points = AsyncMock(return_value=[])

        cache_store = {
            "video:data:BV1xx411c7mD:0": {
                "vinfo": {
                    "bvid": "BV1xx411c7mD",
                    "cid": 10001,
                    "pages": [{"cid": 10001}, {"cid": 10002}, {"cid": 10003}],
                },
                "vset": [
                    {"page": 1, "cid": 20001},
                    {"page": 2, "cid": 20002},
                    {"page": 3, "cid": 0},
                ],
            }
        }

        async def fake_cache_get(key, _ttl):
            return cache_store.get(key)

        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "cache_get", side_effect=fake_cache_get),
            patch.object(views_video, "cache_set", AsyncMock()),
        ):
            client = app.test_client()

            resp1 = await client.get("/api/component/timeline/BV1xx411c7mD/1")
            self.assertEqual(resp1.status_code, 200)
            inst.get_videoshot.assert_awaited_with(cid=20002)
            self.assertEqual(inst.get_cid.await_count, 0)

            resp2 = await client.get("/api/component/timeline/BV1xx411c7mD/2")
            self.assertEqual(resp2.status_code, 200)
            inst.get_videoshot.assert_awaited_with(cid=10003)
            self.assertEqual(inst.get_cid.await_count, 0)

            resp_oob = await client.get("/api/component/timeline/BV1xx411c7mD/5")
            self.assertEqual(resp_oob.status_code, 200)
            inst.get_cid.assert_awaited_once_with(page_index=5)
            inst.get_videoshot.assert_awaited_with(cid=77777)

    async def test_timeline_cached_cid_respects_locale_order_and_disabled_video_cache(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(return_value=88888)
        inst.get_videoshot = AsyncMock(return_value={})
        inst.get_view_points = AsyncMock(return_value=[])

        seen_keys = []
        cache_store = {
            "video:data:BV1xx411c7mD:0:en-US": {"vinfo": {"cid": 30001}},
            "video:data:BV1xx411c7mD:0": {"vinfo": {"cid": 30002}},
        }

        async def fake_cache_get(key, _ttl):
            seen_keys.append(key)
            return cache_store.get(key)

        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "get_request_bili_locale", return_value="en-US"),
            patch.object(views_video, "cache_get", side_effect=fake_cache_get),
            patch.object(views_video, "cache_set", AsyncMock()),
        ):
            client = app.test_client()
            resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp.status_code, 200)
            inst.get_videoshot.assert_awaited_with(cid=30001)
            self.assertEqual(seen_keys, ["video:timeline:BV1xx411c7mD:0", "video:data:BV1xx411c7mD:0:en-US"])

            cache_store.pop("video:data:BV1xx411c7mD:0:en-US")
            seen_keys.clear()
            resp2 = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp2.status_code, 200)
            inst.get_videoshot.assert_awaited_with(cid=30002)
            self.assertEqual(
                seen_keys,
                [
                    "video:timeline:BV1xx411c7mD:0",
                    "video:data:BV1xx411c7mD:0:en-US",
                    "video:data:BV1xx411c7mD:0",
                ],
            )

        seen_keys.clear()
        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video, "cache_get", side_effect=fake_cache_get),
            patch.object(views_video, "cache_set", AsyncMock()),
        ):
            client = app.test_client()
            resp3 = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp3.status_code, 200)
            inst.get_cid.assert_awaited_once_with(page_index=0)
            inst.get_videoshot.assert_awaited_with(cid=88888)
            self.assertEqual(seen_keys, ["video:timeline:BV1xx411c7mD:0"])

    async def test_timeline_negative_caches_confirmed_empty_and_enforces_negative_ttl(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(return_value=99999)
        inst.get_videoshot = AsyncMock(return_value={})
        inst.get_view_points = AsyncMock(return_value=[])

        cache_store = {}
        stored_ttls = []

        async def fake_cache_get(key, _ttl):
            return cache_store.get(key)

        async def fake_cache_set(key, val, ttl):
            stored_ttls.append((key, ttl))
            entry = dict(val)
            entry["fetched_at"] = time.time()
            cache_store[key] = entry

        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "cache_get", side_effect=fake_cache_get),
            patch.object(views_video, "cache_set", side_effect=fake_cache_set),
        ):
            client = app.test_client()
            resp1 = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp1.status_code, 200)
            self.assertEqual(resp1.headers.get("X-Cache"), "MISS")
            self.assertEqual(json.loads(await resp1.get_data(as_text=True)), {"storyboard": None, "chapters": []})
            self.assertEqual(stored_ttls, [("video:timeline:BV1xx411c7mD:0", views_video._TIMELINE_EMPTY_CACHE_TTL)])

            initial_calls = inst.get_cid.await_count + inst.get_videoshot.await_count + inst.get_view_points.await_count
            self.assertEqual(initial_calls, 3)

            resp2 = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(resp2.headers.get("X-Cache"), "HIT")
            self.assertEqual(json.loads(await resp2.get_data(as_text=True)), {"storyboard": None, "chapters": []})
            repeat_calls = (
                inst.get_cid.await_count
                + inst.get_videoshot.await_count
                + inst.get_view_points.await_count
                - initial_calls
            )
            self.assertEqual(repeat_calls, 0)

            cache_store["video:timeline:BV1xx411c7mD:0"]["fetched_at"] = (
                time.time() - views_video._TIMELINE_EMPTY_CACHE_TTL - 1
            )
            resp3 = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp3.status_code, 200)
            self.assertEqual(resp3.headers.get("X-Cache"), "MISS")
            self.assertEqual(inst.get_videoshot.await_count, 2)
            self.assertEqual(inst.get_view_points.await_count, 2)

    async def test_timeline_skips_negative_cache_on_upstream_error_and_ignores_cache_set_failure(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(return_value=99999)
        inst.get_videoshot = AsyncMock(side_effect=TimeoutError("videoshot timeout"))
        inst.get_view_points = AsyncMock(return_value=[])
        cache_set_mock = AsyncMock()

        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", cache_set_mock),
        ):
            client = app.test_client()
            resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Cache"), "MISS")
            self.assertEqual(json.loads(await resp.get_data(as_text=True)), {"storyboard": None, "chapters": []})
            self.assertEqual(cache_set_mock.await_count, 0)

        inst.get_videoshot = AsyncMock(return_value={})
        inst.get_view_points = AsyncMock(side_effect=RuntimeError("gaia blocked"))
        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", cache_set_mock),
        ):
            client = app.test_client()
            resp2 = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(cache_set_mock.await_count, 0)

        inst.get_view_points = AsyncMock(return_value=[])
        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", AsyncMock(side_effect=RuntimeError("redis down"))),
        ):
            client = app.test_client()
            resp3 = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp3.status_code, 200)
            self.assertEqual(json.loads(await resp3.get_data(as_text=True)), {"storyboard": None, "chapters": []})


if __name__ == "__main__":
    unittest.main()
