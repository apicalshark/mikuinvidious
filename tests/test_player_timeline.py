# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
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


if __name__ == "__main__":
    unittest.main()
