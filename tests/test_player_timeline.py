# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import gc
import json
import time
import unittest
import warnings
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import miku.views.video as views_video
from miku.api.video import Video
from miku.core.url_signing import verify_signed_pic_subpath
from miku.media.transformers import extract_ugc_season
from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
COMMENTS_JS = ROOT / "static" / "themes" / "modern" / "js" / "comments.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"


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

    async def test_timeline_sig_key_fp_persists_skips_resign_on_match_and_never_exposes_fp(self):
        from miku.app import app
        from miku.core.url_signing import build_signed_pic_url, get_signing_key_fingerprint

        orig_key = app.secret_key
        try:
            app.secret_key = "timeline-fp-key-1"
            fp1 = get_signing_key_fingerprint()

            inst = MagicMock()
            inst.get_cid = AsyncMock(return_value=54321)
            inst.get_videoshot = AsyncMock(
                return_value={
                    "image": ["//i0.hdslb.com/bfs/videoshot/fp.jpg"],
                    "index": [0, 10],
                }
            )
            inst.get_view_points = AsyncMock(return_value=[{"from": 0, "to": 15, "content": "Intro"}])

            cache_store = {}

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
                miss_resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
                self.assertEqual(miss_resp.status_code, 200)
                self.assertEqual(miss_resp.headers.get("X-Cache"), "MISS")
                miss_data = await miss_resp.get_json()
                self.assertNotIn("sig_key_fp", miss_data)
                self.assertEqual(cache_store["video:timeline:BV1xx411c7mD:0"]["sig_key_fp"], fp1)

            # Warm cache hit with matching fingerprint skips _resign_timeline_payload and never exposes sig_key_fp
            with (
                patch.object(views_video, "cache_get", side_effect=fake_cache_get),
                patch.object(
                    views_video,
                    "_resign_timeline_payload",
                    side_effect=AssertionError("should skip resign on fp match"),
                ),
            ):
                hit_resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
                self.assertEqual(hit_resp.status_code, 200)
                self.assertEqual(hit_resp.headers.get("X-Cache"), "HIT")
                hit_data = await hit_resp.get_json()
                self.assertNotIn("sig_key_fp", hit_data)
                self.assertEqual(
                    hit_data["storyboard"]["images"],
                    [build_signed_pic_url("//i0.hdslb.com/bfs/videoshot/fp.jpg")],
                )

            # Rotating secret key triggers _resign_timeline_payload and updates storyboard image signatures
            app.secret_key = "timeline-fp-key-2"
            expected_rotated = build_signed_pic_url("//i0.hdslb.com/bfs/videoshot/fp.jpg")
            with (
                patch.object(views_video, "cache_get", side_effect=fake_cache_get),
                patch.object(
                    views_video, "_resign_timeline_payload", wraps=views_video._resign_timeline_payload
                ) as mock_resign,
            ):
                rot_resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
                self.assertEqual(rot_resp.status_code, 200)
                rot_data = await rot_resp.get_json()
                self.assertNotIn("sig_key_fp", rot_data)
                self.assertEqual(rot_data["storyboard"]["images"], [expected_rotated])
                self.assertEqual(mock_resign.call_count, 1)

            # Legacy cached entry without sig_key_fp also triggers _resign_timeline_payload
            legacy_entry = dict(cache_store["video:timeline:BV1xx411c7mD:0"])
            legacy_entry.pop("sig_key_fp", None)
            cache_store["video:timeline:BV1xx411c7mD:0"] = legacy_entry
            with (
                patch.object(views_video, "cache_get", side_effect=fake_cache_get),
                patch.object(
                    views_video, "_resign_timeline_payload", wraps=views_video._resign_timeline_payload
                ) as mock_resign_legacy,
            ):
                leg_resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
                self.assertEqual(leg_resp.status_code, 200)
                leg_data = await leg_resp.get_json()
                self.assertNotIn("sig_key_fp", leg_data)
                self.assertEqual(mock_resign_legacy.call_count, 1)
        finally:
            app.secret_key = orig_key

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

    async def test_timeline_batches_mget_and_enforces_per_key_ttl(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(return_value=99999)
        inst.get_videoshot = AsyncMock(return_value={})
        inst.get_view_points = AsyncMock(return_value=[])

        now = time.time()
        # video_minutes=5 (300s), timeline ttl=max(300, 1800)=1800s.
        # Video entry fetched 600s ago is expired for video_ttl=300s even though within 1800s!
        mget_calls = []

        async def fake_cache_mget(keys, max_age):
            mget_calls.append((tuple(keys), max_age))
            return [
                None,
                {"vinfo": {"cid": 40001}, "fetched_at": now - 600},
                {"vinfo": {"cid": 40002}, "fetched_at": now - 10},
            ]

        with (
            patch.object(views_video.video, "make_video", return_value=inst),
            patch.object(views_video, "get_request_bili_locale", return_value="en"),
            patch.object(views_video, "cache_minutes", return_value=5),
            patch.object(views_video, "cache_mget", side_effect=fake_cache_mget),
            patch.object(views_video, "cache_set", AsyncMock()),
        ):
            client = app.test_client()
            resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp.status_code, 200)

        self.assertEqual(len(mget_calls), 1)
        self.assertEqual(
            mget_calls[0][0],
            (
                "video:timeline:BV1xx411c7mD:0",
                "video:data:BV1xx411c7mD:0:en",
                "video:data:BV1xx411c7mD:0",
            ),
        )
        inst.get_cid.assert_not_awaited()
        inst.get_videoshot.assert_awaited_with(cid=40002)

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

    async def test_timeline_audio_only_skips_videoshot_and_does_not_poison_video_cache(self):
        from miku.app import app

        inst = MagicMock()
        inst.get_cid = AsyncMock(return_value=99999)
        inst.get_videoshot = AsyncMock(
            return_value={
                "img_x_len": 10,
                "img_y_len": 10,
                "img_x_size": 160,
                "img_y_size": 90,
                "image": ["//i0.hdslb.com/bfs/videoshot/audio_test_sheet.jpg"],
                "index": [0, 5, 10],
            }
        )
        inst.get_view_points = AsyncMock(
            return_value=[
                {"type": 2, "from": 0, "to": 45, "content": "Intro"},
                {"type": 2, "from": 45, "to": 120, "content": "Verse"},
            ]
        )

        cache_store = {}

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

            resp_audio = await client.get("/api/component/timeline/BV1xx411c7mD/0?audio_only=1")
            self.assertEqual(resp_audio.status_code, 200)
            self.assertEqual(resp_audio.headers.get("X-Cache"), "MISS")
            data_audio = json.loads(await resp_audio.get_data(as_text=True))
            self.assertIsNone(data_audio["storyboard"])
            self.assertEqual(
                data_audio["chapters"],
                [
                    {"from": 0.0, "to": 45.0, "title": "Intro"},
                    {"from": 45.0, "to": 120.0, "title": "Verse"},
                ],
            )
            self.assertEqual(inst.get_videoshot.await_count, 0)
            self.assertEqual(inst.get_view_points.await_count, 1)

            resp_audio_hit = await client.get("/api/component/timeline/BV1xx411c7mD/0?audio_only=1")
            self.assertEqual(resp_audio_hit.status_code, 200)
            self.assertEqual(resp_audio_hit.headers.get("X-Cache"), "HIT")
            self.assertIsNone(json.loads(await resp_audio_hit.get_data(as_text=True))["storyboard"])
            self.assertEqual(inst.get_videoshot.await_count, 0)
            self.assertEqual(inst.get_view_points.await_count, 1)

            resp_video = await client.get("/api/component/timeline/BV1xx411c7mD/0")
            self.assertEqual(resp_video.status_code, 200)
            self.assertEqual(resp_video.headers.get("X-Cache"), "MISS")
            data_video = json.loads(await resp_video.get_data(as_text=True))
            self.assertIsNotNone(data_video["storyboard"])
            self.assertEqual(len(data_video["storyboard"]["images"]), 1)
            self.assertEqual(inst.get_videoshot.await_count, 1)

            resp_audio_from_full = await client.get("/api/component/timeline/BV1xx411c7mD/0?audio_only=1")
            self.assertEqual(resp_audio_from_full.status_code, 200)
            self.assertEqual(resp_audio_from_full.headers.get("X-Cache"), "HIT")
            data_audio_from_full = json.loads(await resp_audio_from_full.get_data(as_text=True))
            self.assertIsNone(data_audio_from_full["storyboard"])
            self.assertEqual(len(data_audio_from_full["chapters"]), 2)
            self.assertEqual(inst.get_videoshot.await_count, 1)

    async def test_timeline_cancellation_does_not_leak_unawaited_video_coroutines(self):
        from miku.app import app

        async def _run_case(query: str) -> None:
            v = Video(bvid="BV1xx411c7mD")
            cid_started = asyncio.Event()
            cid_future: asyncio.Future[int] = asyncio.get_running_loop().create_future()

            async def fake_get_cached_cid(*_args, **_kwargs):
                cid_started.set()
                return await cid_future

            async def slow_upstream(*_args, **_kwargs):
                await asyncio.sleep(5.0)

            with (
                patch.object(views_video.video, "make_video", return_value=v),
                patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
                patch.object(views_video, "cache_mget", views_video._DEFAULT_CACHE_MGET),
                patch.object(views_video, "_get_cached_cid", side_effect=fake_get_cached_cid),
                patch.object(v, "_request_playurl", side_effect=slow_upstream),
                patch("miku.api.video.Api") as mock_api_cls,
            ):
                mock_api = MagicMock()
                mock_api.update_params.return_value = mock_api
                type(mock_api).result = property(lambda _self: slow_upstream())
                mock_api_cls.return_value = mock_api
                client = app.test_client()
                req_task = asyncio.create_task(client.get(f"/api/component/timeline/BV1xx411c7mD/0{query}"))
                await cid_started.wait()
                loop = asyncio.get_running_loop()
                sf_tasks = list(views_video._timeline_sf._loop_tasks.get(loop, ()))
                self.assertEqual(len(sf_tasks), 1)
                sf_task = sf_tasks[0]
                cid_future.set_result(99999)
                loop.call_soon(sf_task.cancel)
                with self.assertRaises(asyncio.CancelledError):
                    await sf_task
                req_task.cancel()
                try:
                    await req_task
                except BaseException:
                    pass
                await views_video._timeline_sf.drain_current_loop()

        for query in ("", "?audio_only=1"):
            with self.subTest(query=query):
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always", RuntimeWarning)
                    await _run_case(query)
                    gc.collect()

                unawaited = [
                    str(w.message)
                    for w in caught
                    if issubclass(w.category, RuntimeWarning) and "was never awaited" in str(w.message)
                ]
                self.assertEqual(unawaited, [])

    async def test_timeline_cache_hit_missing_cid_timeout_and_exception_emit_no_unawaited_warnings(self):
        from miku.app import app

        real_timeout = asyncio.timeout
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", RuntimeWarning)

            cached_entry = {
                "storyboard": None,
                "chapters": [{"from": 0.0, "to": 10.0, "title": "Intro"}],
                "sig_key_fp": views_video.get_signing_key_fingerprint(),
            }
            v_hit = Video(bvid="BV1xx411c7mD")
            with (
                patch.object(views_video.video, "make_video", return_value=v_hit),
                patch.object(views_video, "cache_get", AsyncMock(return_value=cached_entry)),
                patch.object(views_video, "cache_mget", views_video._DEFAULT_CACHE_MGET),
            ):
                client = app.test_client()
                resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.get("X-Cache"), "HIT")

            v_no_cid = Video(bvid="BV1xx411c7mD")
            with (
                patch.object(views_video.video, "make_video", return_value=v_no_cid),
                patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
                patch.object(views_video, "cache_mget", views_video._DEFAULT_CACHE_MGET),
                patch.object(views_video, "_get_cached_cid", AsyncMock(return_value=None)),
                patch.object(v_no_cid, "get_cid", AsyncMock(return_value=None)),
            ):
                client = app.test_client()
                resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(json.loads(await resp.get_data(as_text=True)), {"storyboard": None, "chapters": []})

            v_timeout = Video(bvid="BV1xx411c7mD")

            async def slow_api(*_args, **_kwargs):
                await asyncio.sleep(5.0)

            with (
                patch.object(views_video.video, "make_video", return_value=v_timeout),
                patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
                patch.object(views_video, "cache_mget", views_video._DEFAULT_CACHE_MGET),
                patch.object(views_video, "cache_set", AsyncMock()),
                patch.object(views_video, "_get_cached_cid", AsyncMock(return_value=99999)),
                patch.object(views_video.asyncio, "timeout", lambda _secs: real_timeout(0.01)),
                patch.object(v_timeout, "_request_playurl", side_effect=slow_api),
                patch("miku.api.video.Api") as mock_api_cls,
            ):
                mock_api = MagicMock()
                mock_api.update_params.return_value = mock_api
                type(mock_api).result = property(lambda _self: slow_api())
                mock_api_cls.return_value = mock_api
                client = app.test_client()
                resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(json.loads(await resp.get_data(as_text=True)), {"storyboard": None, "chapters": []})

            v_error = Video(bvid="BV1xx411c7mD")
            with (
                patch.object(views_video.video, "make_video", return_value=v_error),
                patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
                patch.object(views_video, "cache_mget", views_video._DEFAULT_CACHE_MGET),
                patch.object(views_video, "cache_set", AsyncMock()),
                patch.object(views_video, "_get_cached_cid", AsyncMock(return_value=99999)),
                patch.object(v_error, "_request_playurl", AsyncMock(side_effect=RuntimeError("boom"))),
                patch("miku.api.video.Api", side_effect=RuntimeError("boom")),
            ):
                client = app.test_client()
                resp = await client.get("/api/component/timeline/BV1xx411c7mD/0")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(json.loads(await resp.get_data(as_text=True)), {"storyboard": None, "chapters": []})

            gc.collect()

        unawaited = [
            str(w.message)
            for w in caught
            if issubclass(w.category, RuntimeWarning) and "was never awaited" in str(w.message)
        ]
        self.assertEqual(unawaited, [])


class TestWatchPrefetchHandoff(unittest.TestCase):
    def test_parallel_prefetch_handoff_modes_abort_retry_and_generation_guard(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const commentsSrc = fs.readFileSync({str(COMMENTS_JS)!r}, "utf8");
const playerSrc = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");

let unhandledCount = 0;
process.on("unhandledRejection", () => {{
  unhandledCount += 1;
}});

function createDeferred() {{
  let resolve, reject;
  const promise = new Promise((res, rej) => {{
    resolve = res;
    reject = rej;
  }});
  return {{ promise, resolve, reject }};
}}

const rect640 = {{ left: 0, right: 640, top: 0, bottom: 360, width: 640, height: 360 }};
const createEl = (id) => new MockEl("div", {{ id: id || "", rect: rect640 }});

function runHarness(opts) {{
  const docListeners = [];
  const winListeners = new Map();
  const fetches = [];
  let mountedPlayer = false;
  let timelineDelivered = null;
  let danmakuMounted = [];
  let retryBtn = null;

  const playerWrapper = createEl("player-placeholder-wrapper");
  playerWrapper.innerHTML = "<div class='spinner'></div>";
  playerWrapper.appendChild = (frag) => {{
    if (frag && frag._isPlayerFragment) {{
      mountedPlayer = true;
      if (typeof fakeWindow.initMikuPlayer === "function") {{
        fakeWindow.initMikuPlayer();
      }}
    }}
    return frag;
  }};

  const videoEl = createEl("player");
  videoEl.src = "/proxy/video/BV1test_0_80.mp4";
  videoEl.dataset.danmakuUrl = opts.danmakuUrl || "";
  videoEl.play = () => Promise.resolve();
  videoEl.pause = () => {{}};
  videoEl.load = () => {{}};

  const dmContainer = createEl("danmaku-container");
  const playerContainer = createEl("miku-player");

  const fakeDoc = {{
    addEventListener(type, fn) {{
      if (type === "DOMContentLoaded") docListeners.push(fn);
    }},
    removeEventListener() {{}},
    getElementById(id) {{
      if (id === "player-placeholder-wrapper") return playerWrapper;
      if (mountedPlayer && id === "player") return videoEl;
      if (mountedPlayer && id === "danmaku-container") return dmContainer;
      if (mountedPlayer && id === "miku-player") return playerContainer;
      return null;
    }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
    createElement(tag) {{
      const el = createEl("");
      if (tag === "button") {{
        const origAdd = el.addEventListener.bind(el);
        el.addEventListener = (type, fn) => {{
          if (type === "click") retryBtn = el;
          origAdd(type, fn);
        }};
      }}
      return el;
    }},
    createRange() {{
      return {{
        createContextualFragment(html) {{
          return {{ _isPlayerFragment: true, html }};
        }},
      }};
    }},
  }};

  const fakeWindow = {{
    current_vid: opts.vid || "BV1test",
    idx: opts.idx ?? 0,
    is_live: Boolean(opts.isLive),
    is_audio: Boolean(opts.isAudio),
    is_progressive_audio: Boolean(opts.isProgressiveAudio),
    ep_id: "",
    ato: false,
    danmaku_url: opts.danmakuUrl || "",
    location: {{ search: "", hash: "" }},
    MikuPlayerUI: {{
      setTimelineData(data) {{ timelineDelivered = data; }},
      setDanmakuActive() {{}},
      applyDanmakuScale() {{}},
      getDanmakuSettings() {{
        return {{
          enabled: true,
          opacity: 100,
          area: 100,
          speed: "normal",
          size: "0.8",
          types: {{ scrolling: true, top: true, bottom: true, colored: true }},
          keywords: [],
        }};
      }},
    }},
    addEventListener(type, fn) {{
      const list = winListeners.get(type) || [];
      list.push(fn);
      winListeners.set(type, list);
    }},
    removeEventListener() {{}},
  }};

  class FakeDanmaku {{
    constructor(cfg) {{
      this.cfg = cfg;
      danmakuMounted.push(cfg.comments);
    }}
    resize() {{}}
    show() {{}}
    hide() {{}}
    destroy() {{}}
  }}

  class FakeResizeObserver {{
    observe() {{}}
    disconnect() {{}}
  }}

  const ctx = {{
    console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
    encodeURIComponent,
    AbortController,
    Map,
    Set,
    Promise,
    Error,
    Number,
    String,
    Array,
    Object,
    Boolean,
    setTimeout,
    clearTimeout,
    setInterval: () => 0,
    clearInterval: () => {{}},
    requestAnimationFrame: (fn) => fn(),
    ResizeObserver: FakeResizeObserver,
    Danmaku: FakeDanmaku,
    HTMLMediaElement: {{ prototype: {{}} }},
    document: fakeDoc,
    window: fakeWindow,
    I18n: {{ t: (k) => k }},
    fetch(url, fetchOpts) {{
      const rec = {{ url: String(url), signal: fetchOpts?.signal || null }};
      fetches.push(rec);
      return opts.onFetch(rec);
    }},
  }};

  const sharedCtx = vm.createContext(ctx);
  vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), sharedCtx);
  vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), sharedCtx);
  vm.runInContext(playerSrc, sharedCtx);
  vm.runInContext(commentsSrc, sharedCtx);

  return {{
    triggerDOMContentLoaded() {{
      for (const fn of docListeners) fn();
    }},
    triggerPageHide() {{
      for (const fn of winListeners.get("pagehide") || []) fn({{ persisted: true }});
    }},
    getRetryBtn() {{ return retryBtn; }},
    fetches,
    window: fakeWindow,
    getTimelineDelivered() {{ return timelineDelivered; }},
    getDanmakuMounted() {{ return danmakuMounted; }},
    setMountedPlayer(v) {{ mountedPlayer = v; }},
  }};
}}

async function flush() {{
  for (let i = 0; i < 8; i++) {{
    await new Promise((r) => setTimeout(r, 5));
  }}
}}

(async () => {{
  const dmUrl = "/res/danmaku/s/sig123/BV1test:1";
  const tlUrl = "/api/component/timeline/BV1test/1";

  // 1. Standard VOD load: parallel start before player resolves, zero duplicates after initMikuPlayer.
  {{
    const playerDef = createDeferred();
    const tlDef = createDeferred();
    const dmDef = createDeferred();
    const h = runHarness({{
      vid: "BV1test",
      idx: 1,
      danmakuUrl: dmUrl,
      onFetch(rec) {{
        if (rec.url.startsWith("/api/component/player/")) return playerDef.promise;
        if (rec.url === tlUrl) return tlDef.promise;
        if (rec.url === dmUrl) return dmDef.promise;
        return Promise.reject(new Error("Unexpected fetch: " + rec.url));
      }},
    }});
    h.triggerDOMContentLoaded();

    const startedUrls = h.fetches.map((f) => f.url);
    if (!startedUrls.some((u) => u.startsWith("/api/component/player/"))) {{
      throw new Error("Expected player fetch to start on DOMContentLoaded");
    }}
    if (!startedUrls.includes(tlUrl)) {{
      throw new Error("Expected timeline fetch to start in parallel before player resolves");
    }}
    if (!startedUrls.includes(dmUrl)) {{
      throw new Error("Expected danmaku fetch to start in parallel before player resolves");
    }}

    tlDef.resolve({{ ok: true, json: async () => ({{ storyboard: {{ images: ["/p.jpg"] }}, chapters: [] }}) }});
    dmDef.resolve({{ ok: true, json: async () => ([{{ text: "hello", mode: "rtl", time: 1 }}]) }});
    await flush();

    playerDef.resolve({{ ok: true, text: async () => "<video id='player'></video>" }});
    await flush();

    const tlCount = h.fetches.filter((f) => f.url === tlUrl).length;
    const dmCount = h.fetches.filter((f) => f.url === dmUrl).length;
    if (tlCount !== 1 || dmCount !== 1) {{
      throw new Error(`Expected no duplicate fetches, got timeline=${{tlCount}}, danmaku=${{dmCount}}`);
    }}
    if (!h.getTimelineDelivered() || h.getTimelineDelivered().storyboard.images[0] !== "/p.jpg") {{
      throw new Error("Expected prefetched timeline data to reach MikuPlayerUI.setTimelineData");
    }}
    const dmCalls = h.getDanmakuMounted();
    if (dmCalls.length !== 1 || dmCalls[0].length !== 1 || dmCalls[0][0].text !== "hello") {{
      throw new Error("Expected prefetched danmaku to mount Danmaku instance");
    }}
    if (h.window._mikuWatchPrefetch.timeline.size !== 0 || h.window._mikuWatchPrefetch.danmaku.size !== 0) {{
      throw new Error("Expected prefetch registry entries to be cleared after consumption");
    }}
  }}

  // 2. Mode guards: audio-only skips danmaku and requests audio_only timeline; progressive audio and live skip both.
  {{
    const audioPlayerDef = createDeferred();
    const audioTlDef = createDeferred();
    const audioTlUrl = "/api/component/timeline/BV1aud/0?audio_only=1";
    const audioH = runHarness({{
      vid: "BV1aud",
      idx: 0,
      isAudio: true,
      danmakuUrl: "",
      onFetch(rec) {{
        if (rec.url.startsWith("/api/component/player/")) return audioPlayerDef.promise;
        if (rec.url === audioTlUrl) return audioTlDef.promise;
        return Promise.reject(new Error("Unexpected fetch in audio-only mode: " + rec.url));
      }},
    }});
    audioH.triggerDOMContentLoaded();
    if (audioH.fetches.filter((f) => f.url === audioTlUrl).length !== 1) {{
      throw new Error("Expected audio-only mode to prefetch audio_only timeline");
    }}
    if (audioH.fetches.some((f) => f.url.includes("/res/danmaku/"))) {{
      throw new Error("Expected audio-only mode to skip danmaku prefetch");
    }}
    audioTlDef.resolve({{ ok: true, json: async () => ({{ storyboard: null, chapters: [{{ title: "Audio Ch1" }}] }}) }});
    await flush();
    audioPlayerDef.resolve({{ ok: true, text: async () => "<video id='player'></video>" }});
    await flush();
    if (audioH.fetches.filter((f) => f.url === audioTlUrl).length !== 1) {{
      throw new Error("Expected player.js to claim prefetched audio_only timeline without duplicate fetch");
    }}
    if (audioH.getTimelineDelivered()?.chapters?.[0]?.title !== "Audio Ch1") {{
      throw new Error("Expected prefetched audio_only chapters to reach MikuPlayerUI.setTimelineData");
    }}

    const progH = runHarness({{
      vid: "au999",
      idx: 0,
      isAudio: true,
      isProgressiveAudio: true,
      danmakuUrl: "",
      onFetch() {{ return new Promise(() => {{}}); }},
    }});
    progH.triggerDOMContentLoaded();
    if (progH.fetches.length !== 0) {{
      throw new Error("Expected progressive audio mode to skip all prefetches");
    }}

    const liveH = runHarness({{
      vid: "12345",
      idx: 0,
      isLive: true,
      danmakuUrl: "",
      onFetch() {{ return new Promise(() => {{}}); }},
    }});
    liveH.triggerDOMContentLoaded();
    if (liveH.fetches.length !== 0) {{
      throw new Error("Expected live mode to skip all prefetches");
    }}
  }}

  // 3. pagehide aborts pending prefetches and clears registry; subsequent initMikuPlayer falls back to fresh fetches.
  {{
    const h = runHarness({{
      vid: "BV1test",
      idx: 1,
      danmakuUrl: dmUrl,
      onFetch(rec) {{
        if (rec.url === tlUrl && h.fetches.filter((f) => f.url === tlUrl).length === 2) {{
          return Promise.resolve({{ ok: true, json: async () => ({{ storyboard: null, chapters: [{{ title: "Fresh" }}] }}) }});
        }}
        if (rec.url === dmUrl && h.fetches.filter((f) => f.url === dmUrl).length === 2) {{
          return Promise.resolve({{ ok: true, json: async () => ([{{ text: "fresh", mode: "rtl", time: 2 }}]) }});
        }}
        return new Promise((_res, rej) => {{
          rec.signal?.addEventListener("abort", () => {{
            const e = new Error("Aborted");
            e.name = "AbortError";
            rej(e);
          }});
        }});
      }},
    }});
    h.triggerDOMContentLoaded();
    const initialTl = h.fetches.find((f) => f.url === tlUrl);
    const initialDm = h.fetches.find((f) => f.url === dmUrl);
    h.triggerPageHide();
    if (!initialTl.signal.aborted || !initialDm.signal.aborted) {{
      throw new Error("Expected pagehide to abort pending timeline and danmaku prefetches");
    }}
    if (h.window._mikuWatchPrefetch.timeline.size !== 0 || h.window._mikuWatchPrefetch.danmaku.size !== 0) {{
      throw new Error("Expected pagehide to clear prefetch registry");
    }}
    h.setMountedPlayer(true);
    h.window.initMikuPlayer();
    await flush();
    if (h.fetches.filter((f) => f.url === tlUrl).length !== 2 || h.fetches.filter((f) => f.url === dmUrl).length !== 2) {{
      throw new Error("Expected initMikuPlayer after pagehide to fall back to fresh fetches");
    }}
  }}

  // 4. Failed prefetches + failed player load -> zero unhandled rejections, Retry falls back to fresh fetches.
  {{
    let playerAttempts = 0;
    const h = runHarness({{
      vid: "BV1test",
      idx: 1,
      danmakuUrl: dmUrl,
      onFetch(rec) {{
        if (rec.url.startsWith("/api/component/player/")) {{
          playerAttempts += 1;
          if (playerAttempts === 1) return Promise.reject(new Error("player down"));
          return Promise.resolve({{ ok: true, text: async () => "<video id='player'></video>" }});
        }}
        if (rec.url === tlUrl) {{
          if (h.fetches.filter((f) => f.url === tlUrl).length === 1) {{
            return Promise.reject(new Error("timeline down"));
          }}
          return Promise.resolve({{ ok: true, json: async () => ({{ storyboard: null, chapters: [{{ title: "Retry" }}] }}) }});
        }}
        if (rec.url === dmUrl) {{
          if (h.fetches.filter((f) => f.url === dmUrl).length === 1) {{
            return Promise.reject(new Error("danmaku down"));
          }}
          return Promise.resolve({{ ok: true, json: async () => ([{{ text: "retry", mode: "rtl", time: 3 }}]) }});
        }}
        return Promise.reject(new Error("Unexpected: " + rec.url));
      }},
    }});
    h.triggerDOMContentLoaded();
    await flush();
    const retryBtn = h.getRetryBtn();
    if (!retryBtn) {{
      throw new Error("Expected retry button to render after player load error");
    }}
    retryBtn.click();
    await flush();
    if (h.fetches.filter((f) => f.url === tlUrl).length !== 2 || h.fetches.filter((f) => f.url === dmUrl).length !== 2) {{
      throw new Error("Expected Retry to fall back to fresh timeline and danmaku fetches");
    }}
    if (h.getTimelineDelivered()?.chapters?.[0]?.title !== "Retry") {{
      throw new Error("Expected Retry fresh timeline payload to be delivered");
    }}
    if (h.getDanmakuMounted().at(-1)?.[0]?.text !== "retry") {{
      throw new Error("Expected Retry fresh danmaku payload to mount");
    }}
  }}

  // 5. danmakuGeneration guard prevents stale prefetched danmaku from mounting after destroyDanmaku().
  {{
    const playerDef = createDeferred();
    const dmDef = createDeferred();
    let dmSignal = null;
    const h = runHarness({{
      vid: "BV1test",
      idx: 1,
      danmakuUrl: dmUrl,
      onFetch(rec) {{
        if (rec.url.startsWith("/api/component/player/")) return playerDef.promise;
        if (rec.url === tlUrl) return Promise.resolve({{ ok: true, json: async () => null }});
        if (rec.url === dmUrl) {{
          dmSignal = rec.signal;
          return dmDef.promise;
        }}
        return Promise.reject(new Error("Unexpected: " + rec.url));
      }},
    }});
    h.triggerDOMContentLoaded();
    playerDef.resolve({{ ok: true, text: async () => "<video id='player'></video>" }});
    await flush();
    h.window.destroyDanmaku();
    if (!dmSignal || !dmSignal.aborted) {{
      throw new Error("Expected destroyDanmaku to abort claimed prefetched danmaku controller");
    }}
    dmDef.resolve({{ ok: true, json: async () => ([{{ text: "stale", mode: "rtl", time: 1 }}]) }});
    await flush();
    if (h.getDanmakuMounted().length !== 0) {{
      throw new Error("Expected stale prefetched danmaku not to mount after destroyDanmaku");
    }}
  }}

  await flush();
  if (unhandledCount !== 0) {{
    throw new Error("Expected zero unhandled promise rejections, got " + unhandledCount);
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)


class TestChapterPillAndOverlay(unittest.TestCase):
    def test_templates_and_locales_include_chapter_controls(self):
        from template_test_helpers import create_template_env

        env = create_template_env(
            autoescape=True,
            filters={
                "subtitle_url": lambda s: f"/sub/{s}",
                "danmaku_url": lambda s: f"/dm/{s}",
            },
        )
        tpl = env.from_string(
            "{% from 'macros.html' import video_player %}"
            "{{ video_player('BV1test', {'title': 'Test', 'owner': {'name': 'UP'}}, 0, [], is_live=is_live, is_audio=is_audio) }}"
        )

        video_html = tpl.render(is_live=False, is_audio=False)
        self.assertIn('id="chapters-btn"', video_html)
        self.assertIn("data-chapter-pill", video_html)
        self.assertIn('id="chapters-menu"', video_html)
        self.assertIn("data-mobile-chapters-section", video_html)
        self.assertIn("Previous chapter", video_html)
        self.assertIn("Next chapter", video_html)
        self.assertIn("<kbd>Shift+←</kbd>", video_html)
        self.assertIn("<kbd>Shift+→</kbd>", video_html)
        menu_idx = video_html.index('id="chapters-menu"')
        menu_snippet = video_html[menu_idx : menu_idx + 500]
        self.assertIn("hidden", menu_snippet)
        self.assertIn("inert", menu_snippet)
        self.assertIn("dark:bg-black", menu_snippet)
        self.assertNotIn("backdrop-blur", menu_snippet)

        audio_html = tpl.render(is_live=False, is_audio=True)
        self.assertIn('id="audio-chapters-btn"', audio_html)
        self.assertIn("data-chapter-pill", audio_html)
        self.assertIn('id="chapters-menu"', audio_html)
        self.assertIn("data-mobile-chapters-section", audio_html)

        live_html = tpl.render(is_live=True, is_audio=False)
        self.assertNotIn("data-chapter-pill", live_html)
        self.assertNotIn('id="chapters-menu"', live_html)
        self.assertNotIn("data-mobile-chapters-section", live_html)

        for lang in ("de", "ja", "ko", "uk", "zh_CN", "zh_TW"):
            catalog = json.loads(
                (ROOT / "locales" / lang / "LC_MESSAGES" / "messages.json").read_text(encoding="utf-8")
            )
            for key in ("Chapters", "Previous chapter", "Next chapter"):
                self.assertTrue(catalog.get(key), f"{lang} missing translation for {key}")

    def test_chapter_pill_popover_mobile_sheet_and_shortcuts_in_node(self):
        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        player_ui_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

class MockClassList {{
  constructor(initial = []) {{ this._set = new Set(initial); }}
  add(...c) {{ c.forEach((x) => this._set.add(x)); }}
  remove(...c) {{ c.forEach((x) => this._set.delete(x)); }}
  toggle(c, force) {{
    if (force === undefined) {{
      if (this._set.has(c)) this._set.delete(c); else this._set.add(c);
    }} else if (force) {{
      this._set.add(c);
    }} else {{
      this._set.delete(c);
    }}
  }}
  contains(c) {{ return this._set.has(c); }}
}}

let activeEl = null;

class MockEl extends EventTarget {{
  constructor(tag = "div", classes = []) {{
    super();
    this.tagName = tag.toUpperCase();
    this.id = "";
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{ setProperty(k, v) {{ this[k] = v; }} }};
    this.children = [];
    this.parentNode = null;
    this._textContent = "";
    this.textWrites = 0;
    this._innerHTML = "";
    this.inert = false;
    this.offsetWidth = 320;
    this.offsetHeight = 180;
    this.classList = new MockClassList(classes);
    this._rect = {{ left: 20, right: 160, top: 310, bottom: 350, width: 140, height: 40 }};
  }}
  get textContent() {{ return this._textContent; }}
  set textContent(v) {{ this._textContent = String(v); this.textWrites += 1; }}
  get innerHTML() {{ return this._innerHTML; }}
  set innerHTML(v) {{ this._innerHTML = String(v); if (this._innerHTML === "") this.children = []; }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.has(k) ? this.attrs.get(k) : null; }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  appendChild(child) {{ child.parentNode = this; this.children.push(child); return child; }}
  contains(target) {{
    if (target === this) return true;
    return this.children.some((c) => c.contains(target));
  }}
  focus() {{ activeEl = this; }}
  scrollIntoView() {{}}
  closest() {{ return null; }}
  getBoundingClientRect() {{ return this._rect; }}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
  querySelectorAll(sel) {{
    const out = [];
    const visit = (node) => {{
      for (const c of node.children) {{
        let match = false;
        if (sel === "button[data-chapter-index]") {{
          match = c.tagName === "BUTTON" && c.dataset.chapterIndex !== undefined;
        }} else if (sel === "button.active") {{
          match = c.tagName === "BUTTON" && c.classList.contains("active");
        }} else if (sel.startsWith("#")) {{
          match = c.id === sel.slice(1);
        }} else if (sel.startsWith("[") && sel.endsWith("]")) {{
          match = c.hasAttribute(sel.slice(1, -1));
        }}
        if (match) out.push(c);
        visit(c);
      }}
    }};
    visit(this);
    return out;
  }}
}}

let mobileViewport = false;
const docTarget = new EventTarget();
const winTarget = new EventTarget();
globalThis.Element = MockEl;
globalThis.window = Object.assign(winTarget, {{
  innerHeight: 800,
  matchMedia(q) {{ return {{ matches: q.includes("767.98") ? mobileViewport : false }}; }},
  getComputedStyle() {{ return {{ paddingLeft: "0", paddingRight: "0", paddingTop: "0", paddingBottom: "0" }}; }},
  localStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
}});
globalThis.document = Object.assign(docTarget, {{
  createElement(tag) {{ return new MockEl(tag); }},
  getElementById() {{ return null; }},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
  fullscreenElement: null,
}});
Object.defineProperty(globalThis.document, "activeElement", {{
  get() {{ return activeEl; }},
  configurable: true,
}});
globalThis.localStorage = globalThis.window.localStorage;
globalThis.I18n = {{ t: (k) => k }};

eval(fs.readFileSync({str(helpers_js)!r}, "utf8"));
eval(fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(player_ui_js)!r}, "utf8"));

const root = new MockEl("div");
root.id = "miku-player";
root._rect = {{ left: 0, right: 800, top: 0, bottom: 450, width: 800, height: 450 }};

const video = new MockEl("video");
video.id = "player";
video.currentTime = 0;
video.duration = 300;
video.volume = 1;
video.muted = false;
video.paused = false;
video.ended = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};
root.appendChild(video);

const bottomBar = new MockEl("div");
bottomBar.setAttribute("data-skin-bottom", "");
root.appendChild(bottomBar);

const scrubber = new MockEl("div");
scrubber.setAttribute("data-scrubber", "");
bottomBar.appendChild(scrubber);

const hudPill = new MockEl("div");
hudPill.setAttribute("data-player-hud-pill", "");
const hudIcon = new MockEl("span");
hudIcon.setAttribute("data-player-hud-icon", "");
const hudText = new MockEl("span");
hudText.setAttribute("data-player-hud-text", "");
hudPill.appendChild(hudIcon);
hudPill.appendChild(hudText);
root.appendChild(hudPill);

const chaptersBtn = new MockEl("button", ["hidden"]);
chaptersBtn.id = "chapters-btn";
chaptersBtn.setAttribute("data-chapter-pill", "");
chaptersBtn.setAttribute("aria-expanded", "false");
const chaptersBtnLabel = new MockEl("span");
chaptersBtnLabel.setAttribute("data-chapter-pill-label", "");
chaptersBtn.appendChild(chaptersBtnLabel);
root.appendChild(chaptersBtn);

const chaptersMenu = new MockEl("div", ["hidden"]);
chaptersMenu.id = "chapters-menu";
chaptersMenu.inert = true;
const chaptersHeading = new MockEl("span");
chaptersHeading.setAttribute("data-chapters-heading", "");
const chaptersClose = new MockEl("button");
chaptersClose.setAttribute("data-chapters-close", "");
const chaptersList = new MockEl("div");
chaptersList.id = "chapters-list";
chaptersMenu.appendChild(chaptersHeading);
chaptersMenu.appendChild(chaptersClose);
chaptersMenu.appendChild(chaptersList);
root.appendChild(chaptersMenu);

const mobileSheet = new MockEl("div", ["hidden"]);
mobileSheet.setAttribute("data-mobile-sheet", "");
mobileSheet.inert = true;
const mobileSheetPanel = new MockEl("div");
mobileSheetPanel.setAttribute("data-mobile-sheet-panel", "");
const mobileChaptersSection = new MockEl("div", ["hidden"]);
mobileChaptersSection.setAttribute("data-mobile-chapters-section", "");
const mobileChaptersRow = new MockEl("button");
mobileChaptersRow.setAttribute("data-mobile-chapters-row", "");
mobileChaptersRow.setAttribute("aria-expanded", "false");
const mobileChaptersValue = new MockEl("span");
mobileChaptersValue.setAttribute("data-mobile-chapters-value", "");
const mobileChaptersChevron = new MockEl("span");
mobileChaptersChevron.setAttribute("data-mobile-chapters-chevron", "");
const mobileChaptersList = new MockEl("div", ["hidden"]);
mobileChaptersList.setAttribute("data-mobile-chapters-list", "");
mobileChaptersSection.appendChild(mobileChaptersRow);
mobileChaptersSection.appendChild(mobileChaptersValue);
mobileChaptersSection.appendChild(mobileChaptersChevron);
mobileChaptersSection.appendChild(mobileChaptersList);
mobileSheetPanel.appendChild(mobileChaptersSection);
mobileSheet.appendChild(mobileSheetPanel);
root.appendChild(mobileSheet);

const ui = globalThis.window.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false }});

function assert(cond, msg) {{
  if (!cond) throw new Error(msg);
}}

ui.setTimelineData({{ storyboard: null, chapters: [] }});
assert(chaptersBtn.classList.contains("hidden"), "Zero chapters should keep pill hidden");
assert(mobileChaptersSection.classList.contains("hidden"), "Zero chapters should keep mobile section hidden");

const chapters = [
  {{ from: 0, to: 60, title: "Intro" }},
  {{ from: 60, to: 180, title: "Shader Setup" }},
  {{ from: 180, to: 300, title: "Benchmarks" }},
];
ui.setTimelineData({{ storyboard: null, chapters }});

assert(!chaptersBtn.classList.contains("hidden"), "Pill should be visible with chapters");
assert(!mobileChaptersSection.classList.contains("hidden"), "Mobile section should be visible with chapters");
assert(chaptersBtnLabel.textContent === "Intro", "Initial active chapter should be Intro");
assert(chaptersHeading.textContent === "Chapters (3)", "Heading should include chapter count");
assert(chaptersList.children.length === 3, "Desktop list should have 3 rows");
assert(mobileChaptersList.children.length === 3, "Mobile list should have 3 rows");
assert(chaptersList.children[0].classList.contains("active"), "Row 0 should be active");

const writesBefore = chaptersBtnLabel.textWrites;
video.currentTime = 25;
video.dispatchEvent(new Event("timeupdate"));
assert(chaptersBtnLabel.textWrites === writesBefore, "Same-chapter timeupdate must not rewrite pill label");

video.currentTime = 75;
video.dispatchEvent(new Event("timeupdate"));
assert(chaptersBtnLabel.textContent === "Shader Setup", "Crossing into chapter 1 should update pill label");
assert(chaptersList.children[1].classList.contains("active"), "Row 1 should be active");

chaptersBtn.dispatchEvent(Object.assign(new Event("click"), {{ stopPropagation() {{}} }}));
assert(!chaptersMenu.classList.contains("hidden") && !chaptersMenu.inert, "Clicking pill on desktop should open popover");
assert(chaptersBtn.getAttribute("aria-expanded") === "true", "Pill aria-expanded should be true");
assert(activeEl === chaptersList.children[1], "Opening popover should focus active chapter row");

function fireKey(target, key, extra = {{}}) {{
  const ev = Object.assign(new Event("keydown", {{ cancelable: true }}), {{
    key,
    shiftKey: Boolean(extra.shiftKey),
    altKey: false,
    ctrlKey: false,
    metaKey: false,
  }});
  target.dispatchEvent(ev);
  return ev;
}}

fireKey(chaptersMenu, "ArrowDown");
assert(activeEl === chaptersList.children[2], "ArrowDown should move focus to next row");
fireKey(chaptersMenu, "Home");
assert(activeEl === chaptersList.children[0], "Home should focus first row");
fireKey(chaptersMenu, "End");
assert(activeEl === chaptersList.children[2], "End should focus last row");
fireKey(chaptersMenu, "ArrowUp");
assert(activeEl === chaptersList.children[1], "ArrowUp should focus previous row");
fireKey(chaptersMenu, "Escape");
assert(chaptersMenu.classList.contains("hidden") && chaptersMenu.inert, "Escape should close popover");
assert(activeEl === chaptersBtn, "Closing popover with Escape should restore focus to pill");

chaptersBtn.dispatchEvent(Object.assign(new Event("click"), {{ stopPropagation() {{}} }}));
chaptersList.children[2].dispatchEvent(Object.assign(new Event("click"), {{ stopPropagation() {{}} }}));
assert(video.currentTime === 180, "Clicking chapter row should seek to chapter.from");
assert(chaptersBtnLabel.textContent === "Benchmarks", "Clicking chapter row should update active label");
assert(chaptersMenu.classList.contains("hidden"), "Clicking chapter row should close popover");

video.currentTime = 185;
fireKey(docTarget, "ArrowLeft", {{ shiftKey: true }});
assert(video.currentTime === 180, "Shift+ArrowLeft after >3s should restart current chapter");
assert(hudText.textContent === "Benchmarks", "Shift+ArrowLeft should show target chapter in HUD");

video.currentTime = 181;
fireKey(docTarget, "ArrowLeft", {{ shiftKey: true }});
assert(video.currentTime === 60, "Shift+ArrowLeft within 3s should jump to previous chapter");
assert(hudText.textContent === "Shader Setup", "HUD should show previous chapter title");

fireKey(docTarget, "ArrowRight", {{ shiftKey: true }});
assert(video.currentTime === 180, "Shift+ArrowRight should jump to next chapter");
assert(hudText.textContent === "Benchmarks", "HUD should show next chapter title");

// Task 8: Shift+ArrowLeft/ArrowRight on scrubber must NOT be swallowed by scrubber's +-5s handler
const scrubberShiftLeft = fireKey(scrubber, "ArrowLeft", {{ shiftKey: true }});
assert(scrubberShiftLeft.defaultPrevented === false, "Scrubber must ignore Shift+ArrowLeft so it bubbles to jumpChapter");
assert(video.currentTime === 180, "Scrubber Shift+ArrowLeft must not seek -5s");
const scrubberShiftRight = fireKey(scrubber, "ArrowRight", {{ shiftKey: true }});
assert(scrubberShiftRight.defaultPrevented === false, "Scrubber must ignore Shift+ArrowRight so it bubbles to jumpChapter");
assert(video.currentTime === 180, "Scrubber Shift+ArrowRight must not seek +5s");
const scrubberPlainRight = fireKey(scrubber, "ArrowRight");
assert(scrubberPlainRight.defaultPrevented === true, "Plain ArrowRight on scrubber must still seek +5s");
assert(video.currentTime === 185, "Plain ArrowRight on scrubber should seek +5s");

mobileViewport = true;
chaptersBtn.dispatchEvent(Object.assign(new Event("click"), {{ stopPropagation() {{}} }}));
assert(!mobileSheet.classList.contains("hidden"), "Tapping pill on mobile should open mobile sheet");
assert(mobileChaptersRow.getAttribute("aria-expanded") === "true", "Mobile chapters section should auto-expand");
mobileChaptersList.children[0].dispatchEvent(Object.assign(new Event("click"), {{ stopPropagation() {{}} }}));
assert(video.currentTime === 0, "Tapping mobile chapter row should seek to chapter.from");
assert(mobileSheet.classList.contains("hidden"), "Tapping mobile chapter row should close mobile sheet");

ui.destroy();
"""
        assert_node_script(self, test_script)


if __name__ == "__main__":
    unittest.main()
