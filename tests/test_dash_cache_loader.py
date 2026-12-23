# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.app
import miku.dash.fetch as dash_fetch
import miku.dash.mpd as dash_mpd
import miku.dash.stream as dash_stream
import miku.views.video as views_video
import pydantic_core
from miku.core.url_signing import sign_dash_manifest_url
from miku.dash.common import DASH_CACHE_TTL, DASH_PGC_CTX_TTL


def _dash_payload(
    expiry_param: str = "deadline",
    expiry_offset: int = 7200,
    host: str = "upos-sz-mirrorcosov.bilivideo.com",
) -> dict:
    stamp = int(time.time()) + expiry_offset
    raw_stamp = f"{stamp:x}" if expiry_param in ("wsTime", "txTime") else str(stamp)
    url = f"https://{host}/stream.m4s?{expiry_param}={raw_stamp}"
    return {
        "code": 0,
        "dash": {
            "duration": 120,
            "minBufferTime": 1.5,
            "video": [
                {
                    "id": 80,
                    "codecid": 7,
                    "bandwidth": 2000000,
                    "width": 1920,
                    "height": 1080,
                    "frameRate": "30",
                    "codecs": "avc1.640028",
                    "mimeType": "video/mp4",
                    "base_url": url,
                    "backup_url": [],
                    "SegmentBase": {"Initialization": "0-999", "indexRange": "1000-1999"},
                }
            ],
            "audio": [
                {
                    "id": 30280,
                    "codecid": 0,
                    "bandwidth": 128000,
                    "codecs": "mp4a.40.2",
                    "mimeType": "audio/mp4",
                    "base_url": url,
                    "backup_url": [],
                    "SegmentBase": {"Initialization": "0-500", "indexRange": "501-999"},
                }
            ],
        },
        "durl": [],
        "support_formats": [{"quality": 80, "new_description": "1080P"}],
    }


class _InMemoryRedis:
    def __init__(self):
        self.store: dict[str, tuple[int, bytes | str]] = {}
        self.deleted: list[str] = []

    async def get(self, key: str):
        item = self.store.get(key)
        return item[1] if item is not None else None

    async def setex(self, key: str, ttl: int, value):
        self.store[key] = (ttl, value)
        return True

    async def delete(self, key: str):
        self.deleted.append(key)
        self.store.pop(key, None)
        return 1


class DashCacheLoaderTests(unittest.IsolatedAsyncioTestCase):
    vid = "BV17x411w7KC"

    async def asyncSetUp(self):
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_inflight.clear()
        dash_fetch._dash_redis_until = 0.0
        dash_mpd._manifest_fresh_at.clear()
        dash_mpd._manifest_failed_at.clear()
        dash_mpd._manifest_refreshing.clear()
        dash_mpd._manifest_new_refreshing.clear()

    async def asyncTearDown(self):
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_inflight.clear()
        dash_fetch._dash_redis_until = 0.0
        dash_mpd._manifest_fresh_at.clear()
        dash_mpd._manifest_failed_at.clear()
        dash_mpd._manifest_refreshing.clear()
        dash_mpd._manifest_new_refreshing.clear()

    async def test_player_evicts_stale_redis_cache_for_all_expiry_params(self):
        for param in ("expires", "wsTime", "txTime", "um_deadline", "deadline"):
            with self.subTest(param=param):
                dash_fetch._dash_mem.clear()
                dash_fetch._dash_pgc_ctx_mem.clear()
                fake_redis = _InMemoryRedis()
                key = f"miku_dash_{self.vid}_0"
                stale_payload = _dash_payload(expiry_param=param, expiry_offset=30)
                fresh_payload = _dash_payload(expiry_param=param, expiry_offset=7200)
                fake_redis.store[key] = (DASH_CACHE_TTL, pydantic_core.to_json(stale_payload))

                captured = {}

                async def fake_render(_template, _target=captured, **kwargs):
                    _target.update(kwargs)
                    return "ok"

                fake_video = MagicMock()
                fake_video.get_info = AsyncMock(return_value={"title": "Demo", "pic": ""})
                fetch_mock = AsyncMock(return_value=fresh_payload)

                client = miku.app.app.test_client()
                with (
                    patch.object(dash_fetch, "appredis", fake_redis),
                    patch.object(dash_fetch, "video_get_dash_for_qn", fetch_mock),
                    patch.object(views_video.video, "Video", return_value=fake_video),
                    patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
                    patch.object(views_video, "render_template_with_theme", fake_render),
                ):
                    resp = await client.get(f"/api/component/player/{self.vid}/0")

                self.assertEqual(resp.status_code, 200)
                self.assertTrue(captured["is_dash"])
                self.assertIn(key, fake_redis.deleted)
                fetch_mock.assert_awaited_once()
                cached_ttl, cached_raw = fake_redis.store[key]
                self.assertEqual(cached_ttl, DASH_CACHE_TTL)
                self.assertEqual(
                    json.loads(cached_raw)["dash"]["video"][0]["base_url"],
                    fresh_payload["dash"]["video"][0]["base_url"],
                )

    async def test_pgc_context_persists_across_refresh_manifest_and_track_403(self):
        fake_redis = _InMemoryRedis()
        ep_id = 285012
        pgc_cid = 987654321
        initial_payload = _dash_payload(expiry_offset=7200, host="upos-sz-mirroraliov.bilivideo.com")
        refreshed_payload = _dash_payload(expiry_offset=14400, host="upos-sz-mirrorcosov.bilivideo.com")
        track_retry_payload = _dash_payload(expiry_offset=21600, host="upos-sz-mirror08h.bilivideo.com")

        pgc_season_resp = {
            "result": {
                "title": "Bangumi",
                "cover": "https://i0.hdslb.com/cover.jpg",
                "episodes": [{"id": ep_id, "cid": pgc_cid, "title": "EP1", "cover": ""}],
            }
        }

        class FakeApi:
            def __init__(self, *_a, **_kw):
                self.params = {}

            async def request(self):
                return pgc_season_resp

        fetch_calls = []

        async def fake_fetch(v, idx, **kwargs):
            fetch_calls.append((v.get_bvid(), idx, kwargs))
            if len(fetch_calls) == 1:
                return initial_payload
            if len(fetch_calls) == 2:
                return refreshed_payload
            return track_retry_payload

        async def fake_render(_template, **kwargs):
            return "ok"

        client = miku.app.app.test_client()
        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", fake_fetch),
            patch("miku.api.client.Api", FakeApi),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "render_template_with_theme", fake_render),
        ):
            resp = await client.get(f"/api/component/player/{self.vid}/0?ep_id={ep_id}")
            self.assertEqual(resp.status_code, 200)

            ctx_key = f"miku_dash_{self.vid}_0:pgc"
            self.assertIn(ctx_key, fake_redis.store)
            ctx_ttl, ctx_raw = fake_redis.store[ctx_key]
            self.assertGreater(ctx_ttl, DASH_CACHE_TTL)
            self.assertEqual(ctx_ttl, DASH_PGC_CTX_TTL)
            self.assertEqual(json.loads(ctx_raw), {"ep_id": ep_id, "cid": pgc_cid})

            # Simulate worker restart / memory eviction so Redis companion context is exercised.
            dash_fetch._dash_mem.clear()
            dash_fetch._dash_pgc_ctx_mem.clear()

            manifest_url = sign_dash_manifest_url(self.vid, 0)
            with patch.object(dash_mpd, "schedule_dash_warmup"):
                mpd_resp = await client.get(f"{manifest_url}?fresh=1")
            self.assertEqual(mpd_resp.status_code, 200)
            self.assertIn(b"<MPD", await mpd_resp.get_data())

            # Simulate track-proxy 403 recovery.
            fake_conn = MagicMock()
            fake_fetched = (
                fake_conn,
                {"content-length": "100"},
                "https://upos-sz-mirror08h.bilivideo.com/stream.m4s",
                100,
                None,
            )
            with (
                patch.object(
                    dash_stream,
                    "_filter_eager_safe_dash_urls",
                    AsyncMock(side_effect=lambda urls, **_kw: (urls, set(urls))),
                ),
                patch.object(dash_stream, "_fetch_dash_track", AsyncMock(return_value=fake_fetched)),
            ):
                retried = await dash_stream._retry_proxy_with_fresh_playurl(
                    self.vid,
                    0,
                    "video",
                    80,
                    7,
                    [refreshed_payload["dash"]["video"][0]["base_url"]],
                    {},
                    None,
                    "test",
                )
            self.assertIsNotNone(retried)

        self.assertEqual(len(fetch_calls), 3)
        for _bvid, idx, kwargs in fetch_calls:
            self.assertEqual(idx, 0)
            self.assertEqual(kwargs, {"ep_id": ep_id, "cid": pgc_cid})

    async def test_player_preserves_durl_only_and_paywall_without_caching_under_dash_key(self):
        fake_redis = _InMemoryRedis()
        key = f"miku_dash_{self.vid}_0"
        fake_redis.store[f"{key}:miss"] = (30, "1")

        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(return_value={"title": "Demo", "pic": ""})

        # 1) durl-only response
        durl_payload = {
            "code": 0,
            "dash": {},
            "durl": [{"url": "https://upos-sz-mirrorcosov.bilivideo.com/prog.mp4"}],
            "support_formats": [{"quality": 64, "new_description": "720P"}],
            "quality": 64,
        }
        progressive_list = [{"quality": 64, "new_description": "720P", "ext": ".mp4"}]
        captured_durl = {}

        async def capture_durl(_template, **kwargs):
            captured_durl.update(kwargs)
            return "ok"

        client = miku.app.app.test_client()
        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", AsyncMock(return_value=durl_payload)),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(
                views_video, "_resolve_progressive_sources", AsyncMock(return_value=progressive_list)
            ) as prog_mock,
            patch.object(views_video, "render_template_with_theme", capture_durl),
        ):
            resp = await client.get(f"/api/component/player/{self.vid}/0")

        self.assertEqual(resp.status_code, 200)
        self.assertFalse(captured_durl["is_dash"])
        self.assertFalse(captured_durl["paywall"])
        self.assertEqual(captured_durl["supported_src"], progressive_list)
        self.assertNotIn(key, fake_redis.store)
        self.assertNotIn(key, dash_fetch._dash_mem)
        self.assertEqual(prog_mock.await_args.args[3], durl_payload)

        # 2) paywall response
        paywall_payload = {"code": -10403, "message": "VIP only", "paywall": True}
        captured_paywall = {}

        async def capture_paywall(_template, **kwargs):
            captured_paywall.update(kwargs)
            return "ok"

        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", AsyncMock(return_value=paywall_payload)),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "render_template_with_theme", capture_paywall),
        ):
            resp = await client.get(f"/api/component/player/{self.vid}/0")

        self.assertEqual(resp.status_code, 200)
        self.assertFalse(captured_paywall["is_dash"])
        self.assertTrue(captured_paywall["paywall"])
        self.assertEqual(captured_paywall["supported_src"], [])
        self.assertNotIn(key, fake_redis.store)
        self.assertNotIn(key, dash_fetch._dash_mem)

    async def test_redis_outage_degrades_cleanly_in_player_and_pgc_refresh(self):
        broken_redis = AsyncMock()
        broken_redis.get = AsyncMock(side_effect=ConnectionError("redis down"))
        broken_redis.setex = AsyncMock(side_effect=ConnectionError("redis down"))
        broken_redis.delete = AsyncMock(side_effect=ConnectionError("redis down"))

        ep_id = 551122
        pgc_cid = 334455
        payload1 = _dash_payload(expiry_offset=7200)
        payload2 = _dash_payload(expiry_offset=14400)
        fetch_mock = AsyncMock(side_effect=[payload1, payload2])

        class FakeApi:
            def __init__(self, *_a, **_kw):
                self.params = {}

            async def request(self):
                return {"result": {"title": "PGC", "episodes": [{"id": ep_id, "cid": pgc_cid, "title": "1"}]}}

        captured = {}

        async def fake_render(_template, **kwargs):
            captured.update(kwargs)
            return "ok"

        client = miku.app.app.test_client()
        with (
            patch.object(dash_fetch, "appredis", broken_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", fetch_mock),
            patch("miku.api.client.Api", FakeApi),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "render_template_with_theme", fake_render),
        ):
            resp = await client.get(f"/api/component/player/{self.vid}/0?ep_id={ep_id}")
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(captured["is_dash"])

            refreshed = await dash_fetch._refresh_dash_data(self.vid, 0)
            self.assertEqual(refreshed, payload2)

        self.assertEqual(fetch_mock.await_count, 2)
        for call in fetch_mock.await_args_list:
            self.assertEqual(call.kwargs, {"ep_id": ep_id, "cid": pgc_cid})

    async def test_singleflight_filters_non_dash_payload_for_strict_joiner(self):
        fake_redis = _InMemoryRedis()
        started = asyncio.Event()
        release = asyncio.Event()
        paywall_payload = {"code": 87005, "message": "paywall", "paywall": True}

        async def slow_fetch(_v, _idx, **_kw):
            started.set()
            await release.wait()
            return paywall_payload

        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", slow_fetch),
        ):
            owner = asyncio.create_task(dash_fetch._load_dash_data(self.vid, 0, include_non_dash=True))
            await started.wait()
            joiner = asyncio.create_task(dash_fetch._load_dash_data(self.vid, 0, include_non_dash=False))
            await asyncio.sleep(0)
            release.set()

            owner_res = await owner
            joiner_res = await joiner

        self.assertEqual(owner_res, paywall_payload)
        self.assertIsNone(joiner_res)
        self.assertNotIn(f"miku_dash_{self.vid}_0", fake_redis.store)

    async def test_cache_dash_data_writes_memory_and_redis_with_dash_cache_ttl(self):
        fake_redis = _InMemoryRedis()
        payload = _dash_payload()
        with patch.object(dash_fetch, "appredis", fake_redis):
            ok = await dash_fetch.cache_dash_data(self.vid, 0, payload)

        self.assertTrue(ok)
        key = f"miku_dash_{self.vid}_0"
        self.assertIn(key, dash_fetch._dash_mem)
        self.assertEqual(fake_redis.store[key][0], DASH_CACHE_TTL)
        self.assertFalse(await dash_fetch.cache_dash_data(self.vid, 0, {"paywall": True}))


if __name__ == "__main__":
    unittest.main()
