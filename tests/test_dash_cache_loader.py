# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

import miku.app
import miku.dash.common as dash_common
import miku.dash.fetch as dash_fetch
import miku.dash.mpd as dash_mpd
import miku.dash.stream as dash_stream
import miku.views.video as views_video
import pydantic_core
from fake_api import FakeApi
from fake_redis import FakeRedis
from miku.core.url_signing import sign_dash_manifest_url, sign_dash_track_url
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
                fake_redis = FakeRedis()
                key = f"miku_dash_{self.vid}_0"
                stale_payload = _dash_payload(expiry_param=param, expiry_offset=30)
                fresh_payload = _dash_payload(expiry_param=param, expiry_offset=7200)
                fake_redis.store[key] = pydantic_core.to_json(stale_payload)
                fake_redis.ttls[key] = DASH_CACHE_TTL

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
                cached_ttl = fake_redis.ttls[key]
                cached_raw = fake_redis.store[key]
                self.assertEqual(cached_ttl, DASH_CACHE_TTL)
                self.assertEqual(
                    json.loads(cached_raw)["dash"]["video"][0]["base_url"],
                    fresh_payload["dash"]["video"][0]["base_url"],
                )

    async def test_pgc_context_persists_across_refresh_manifest_and_track_403(self):
        fake_redis = FakeRedis()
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
            patch("miku.api.client.Api", FakeApi.factory(response=pgc_season_resp)),
            patch.object(views_video, "_get_subtitles", AsyncMock(return_value=[])),
            patch.object(views_video, "render_template_with_theme", fake_render),
        ):
            resp = await client.get(f"/api/component/player/{self.vid}/0?ep_id={ep_id}")
            self.assertEqual(resp.status_code, 200)

            ctx_key = f"miku_dash_{self.vid}_0:pgc"
            self.assertIn(ctx_key, fake_redis.store)
            ctx_ttl = fake_redis.ttls[ctx_key]
            ctx_raw = fake_redis.store[ctx_key]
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
        fake_redis = FakeRedis()
        key = f"miku_dash_{self.vid}_0"
        fake_redis.store[f"{key}:miss"] = "1"
        fake_redis.ttls[f"{key}:miss"] = 30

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

        captured = {}

        async def fake_render(_template, **kwargs):
            captured.update(kwargs)
            return "ok"

        pgc_resp = {"result": {"title": "PGC", "episodes": [{"id": ep_id, "cid": pgc_cid, "title": "1"}]}}
        client = miku.app.app.test_client()
        with (
            patch.object(dash_fetch, "appredis", broken_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", fetch_mock),
            patch("miku.api.client.Api", FakeApi.factory(response=pgc_resp)),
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
        fake_redis = FakeRedis()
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
        fake_redis = FakeRedis()
        payload = _dash_payload()
        with patch.object(dash_fetch, "appredis", fake_redis):
            ok = await dash_fetch.cache_dash_data(self.vid, 0, payload)

        self.assertTrue(ok)
        cache_name = f"miku_dash_{self.vid}_0"
        self.assertIn(cache_name, dash_fetch._dash_mem)
        self.assertEqual(fake_redis.ttls[cache_name], DASH_CACHE_TTL)
        self.assertFalse(await dash_fetch.cache_dash_data(self.vid, 0, {"paywall": True}))


class _FakeRespHeaders:
    def __init__(self, status_code: int = 206, headers: dict[str, str] | None = None):
        self.status_code = status_code
        self.headers = headers or {"content-length": "10", "content-type": "video/mp4"}


class _FakeStreamConn:
    def __init__(self, body: bytes = b"0123456789"):
        self._body = body
        self.closed = False

    async def iter_chunks(self):
        yield self._body

    async def aiter_bytes(self, chunk_size: int = 65536):
        yield self._body

    async def close(self):
        self.closed = True


class DashCompiledCachePlanTests(unittest.IsolatedAsyncioTestCase):
    vid = "BV17x411w7KC"

    async def asyncSetUp(self):
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_inflight.clear()
        dash_fetch._dash_redis_until = 0.0
        dash_common._mirror_health.clear()
        dash_common._mirror_latency.clear()
        dash_common._mirror_calibrated.clear()
        dash_common._mirror_throughput_ts.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()

    async def asyncTearDown(self):
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_inflight.clear()
        dash_fetch._dash_redis_until = 0.0
        dash_common._mirror_health.clear()
        dash_common._mirror_latency.clear()
        dash_common._mirror_calibrated.clear()
        dash_common._mirror_throughput_ts.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()

    async def test_load_dash_data_mem_hit_skips_normalize_and_expiry_parse(self):
        payload = _dash_payload(expiry_offset=7200)
        cache_name = dash_fetch._dash_cache_key(self.vid, 0)
        dash_fetch._dash_mem_put(cache_name, payload)

        with (
            patch.object(dash_fetch, "_normalize_track_urls", wraps=dash_fetch._normalize_track_urls) as norm_spy,
            patch.object(dash_fetch, "_playurl_url_expiry", wraps=dash_fetch._playurl_url_expiry) as exp_spy,
        ):
            loaded = await dash_fetch._load_dash_data(self.vid, 0)

        self.assertIs(loaded, payload)
        self.assertEqual(norm_spy.call_count, 0)
        self.assertEqual(exp_spy.call_count, 0)

        fresh_payload = _dash_payload(expiry_offset=14400)
        fake_redis = FakeRedis()
        entry = dash_fetch._dash_mem[cache_name]
        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", AsyncMock(return_value=fresh_payload)) as fetch_mock,
            patch.object(dash_fetch.time, "time", return_value=float(entry.min_expiry)),
        ):
            refreshed = await dash_fetch._load_dash_data(self.vid, 0)

        self.assertIs(refreshed, fresh_payload)
        fetch_mock.assert_awaited_once()

    def test_compiled_entry_track_lookup_precedence_and_dolby_flac(self):
        stamp = int(time.time()) + 7200
        payload = {
            "code": 0,
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "baseUrl": f"https://upos-sz-mirrorcosov.bilivideo.com/v7.m4s?deadline={stamp}",
                    },
                    {
                        "id": 80,
                        "codecid": 12,
                        "baseUrl": f"https://upos-sz-mirrorcosov.bilivideo.com/v12.m4s?deadline={stamp}",
                    },
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "baseUrl": f"https://upos-sz-mirrorcosov.bilivideo.com/a1.m4s?deadline={stamp}",
                    },
                ],
                "dolby": {
                    "audio": [
                        {
                            "id": 30250,
                            "codecid": 0,
                            "baseUrl": f"https://upos-sz-mirrorcosov.bilivideo.com/dolby.m4s?deadline={stamp}",
                        },
                    ]
                },
                "flac": {
                    "audio": {
                        "id": 30251,
                        "codecid": 0,
                        "baseUrl": f"https://upos-sz-mirrorcosov.bilivideo.com/flac.m4s?deadline={stamp}",
                    }
                },
            },
        }
        entry = dash_fetch._compile_dash_entry(payload)
        for args in (
            ("video", 80, 7),
            ("video", 80, 12),
            ("video", 80, 99),
            ("audio", 30280, 0),
            ("audio", 30250, 0),
            ("audio", 30251, 0),
            ("audio", 30251, 99),
            ("video", 64, 7),
        ):
            self.assertEqual(entry.lookup_track(*args), dash_fetch._lookup_track(payload, *args), args)

    async def test_warm_second_fragment_skips_expiry_synthesis_and_urlparse(self):
        payload = _dash_payload(expiry_offset=7200)
        cache_name = dash_fetch._dash_cache_key(self.vid, 0)
        dash_fetch._dash_mem_put(cache_name, payload)
        track_url = sign_dash_track_url(self.vid, 0, "video", 80, 7)
        captured_urls: list[list[str]] = []

        async def fake_fetch_track(urls, *_args, **_kwargs):
            captured_urls.append(list(urls))
            return _FakeStreamConn(), _FakeRespHeaders(), urls[0], "10", "bytes 0-9/1000"

        client = miku.app.app.test_client()
        with (
            patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=False),
            patch.object(
                dash_stream,
                "_filter_eager_safe_dash_urls",
                AsyncMock(side_effect=lambda urls, **_kw: (list(urls), set(urls))),
            ),
            patch.object(dash_stream, "_is_valid_probe_sample", return_value=False),
            patch.object(dash_stream, "_is_valid_extra_probe_url", return_value=False),
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(dash_stream, "_fetch_dash_track", AsyncMock(side_effect=fake_fetch_track)),
        ):
            with patch.object(
                dash_stream, "_synthesize_dash_mirrors", wraps=dash_stream._synthesize_dash_mirrors
            ) as first_syn_spy:
                resp1 = await client.get(track_url, headers={"Range": "bytes=0-9"})
            self.assertEqual(resp1.status_code, 206)
            await resp1.get_data()
            self.assertEqual(first_syn_spy.call_count, 1)

            with (
                patch.object(dash_fetch, "_playurl_url_expiry", wraps=dash_fetch._playurl_url_expiry) as expiry_spy,
                patch.object(dash_fetch, "_normalize_track_urls", wraps=dash_fetch._normalize_track_urls) as norm_spy,
                patch.object(dash_fetch, "urlparse", wraps=urlparse) as fetch_urlparse_spy,
                patch.object(dash_fetch, "parse_qs", wraps=parse_qs) as fetch_parse_qs_spy,
                patch.object(
                    dash_stream, "_synthesize_dash_mirrors", wraps=dash_stream._synthesize_dash_mirrors
                ) as stream_syn_spy,
                patch.object(dash_stream, "urlparse", wraps=urlparse) as stream_urlparse_spy,
                patch.object(
                    dash_common, "_synthesize_dash_mirrors", wraps=dash_common._synthesize_dash_mirrors
                ) as common_syn_spy,
                patch.object(dash_common, "urlparse", wraps=urlparse) as common_urlparse_spy,
                patch.object(dash_common, "parse_qs", wraps=parse_qs) as common_parse_qs_spy,
            ):
                resp2 = await client.get(track_url, headers={"Range": "bytes=10-19"})
                self.assertEqual(resp2.status_code, 206)
                await resp2.get_data()

        self.assertEqual(expiry_spy.call_count, 0)
        self.assertEqual(norm_spy.call_count, 0)
        self.assertEqual(fetch_urlparse_spy.call_count, 0)
        self.assertEqual(fetch_parse_qs_spy.call_count, 0)
        self.assertEqual(stream_syn_spy.call_count, 0)
        self.assertEqual(stream_urlparse_spy.call_count, 0)
        self.assertEqual(common_syn_spy.call_count, 0)
        self.assertEqual(common_urlparse_spy.call_count, 0)
        self.assertEqual(common_parse_qs_spy.call_count, 0)
        self.assertEqual(len(captured_urls), 2)
        self.assertEqual(captured_urls[0], captured_urls[1])
        self.assertGreater(len(captured_urls[1]), 1)

    async def test_cdn_region_and_custom_mirrors_change_updates_plan_immediately(self):
        payload = _dash_payload(expiry_offset=7200)
        cache_name = dash_fetch._dash_cache_key(self.vid, 0)
        dash_fetch._dash_mem_put(cache_name, payload)
        track_url = sign_dash_track_url(self.vid, 0, "video", 80, 7)
        captured_urls: list[list[str]] = []

        async def fake_fetch_track(urls, *_args, **_kwargs):
            captured_urls.append(list(urls))
            return _FakeStreamConn(), _FakeRespHeaders(), urls[0], "10", "bytes 0-9/1000"

        test_conf = {"dash": {"cdn_region": "overseas_hk_tw", "custom_cdn_mirrors": []}}
        client = miku.app.app.test_client()
        with (
            patch.object(dash_common, "appconf", test_conf),
            patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=False),
            patch.object(
                dash_stream,
                "_filter_eager_safe_dash_urls",
                AsyncMock(side_effect=lambda urls, **_kw: (list(urls), set(urls))),
            ),
            patch.object(dash_stream, "_is_valid_probe_sample", return_value=False),
            patch.object(dash_stream, "_is_valid_extra_probe_url", return_value=False),
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(dash_stream, "_fetch_dash_track", AsyncMock(side_effect=fake_fetch_track)),
        ):
            r1 = await client.get(track_url, headers={"Range": "bytes=0-9"})
            await r1.get_data()
            self.assertGreater(len(captured_urls[-1]), 1)

            test_conf["dash"]["cdn_region"] = "none"
            r2 = await client.get(track_url, headers={"Range": "bytes=10-19"})
            await r2.get_data()
            self.assertEqual(len(captured_urls[-1]), 1)

            custom_host = "upos-sz-mirroraliov.bilivideo.com"
            test_conf["dash"]["cdn_region"] = "mainland"
            test_conf["dash"]["custom_cdn_mirrors"] = [custom_host]
            r3 = await client.get(track_url, headers={"Range": "bytes=20-29"})
            await r3.get_data()
            hosts_r3 = [urlparse(u).hostname for u in captured_urls[-1]]
            self.assertIn(custom_host, hosts_r3)

            with patch.object(
                dash_stream, "_synthesize_dash_mirrors", wraps=dash_stream._synthesize_dash_mirrors
            ) as syn_spy:
                r4 = await client.get(track_url, headers={"Range": "bytes=30-39"})
                await r4.get_data()
            self.assertEqual(syn_spy.call_count, 0)
            self.assertEqual(captured_urls[-1], captured_urls[-2])

    async def test_dynamic_mirror_health_and_range_shy_reordering_stay_live(self):
        payload = _dash_payload(expiry_offset=7200)
        cache_name = dash_fetch._dash_cache_key(self.vid, 0)
        dash_fetch._dash_mem_put(cache_name, payload)
        track_url = sign_dash_track_url(self.vid, 0, "video", 80, 7)
        captured_urls: list[list[str]] = []

        async def fake_fetch_track(urls, *_args, **_kwargs):
            captured_urls.append(list(urls))
            return _FakeStreamConn(), _FakeRespHeaders(), urls[0], "10", "bytes 0-9/1000"

        client = miku.app.app.test_client()
        with (
            patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=False),
            patch.object(
                dash_stream,
                "_filter_eager_safe_dash_urls",
                AsyncMock(side_effect=lambda urls, **_kw: (list(urls), set(urls))),
            ),
            patch.object(dash_stream, "_is_valid_probe_sample", return_value=False),
            patch.object(dash_stream, "_is_valid_extra_probe_url", return_value=False),
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(dash_stream, "_fetch_dash_track", AsyncMock(side_effect=fake_fetch_track)),
        ):
            r1 = await client.get(track_url, headers={"Range": "bytes=0-9"})
            await r1.get_data()
            first_host = urlparse(captured_urls[-1][0]).hostname or ""
            self.assertTrue(first_host)

            dash_common._note_mirror_bad(first_host)
            with patch.object(dash_common, "urlparse", wraps=urlparse) as common_urlparse_spy:
                r2 = await client.get(track_url, headers={"Range": "bytes=10-19"})
                await r2.get_data()
            self.assertEqual(common_urlparse_spy.call_count, 0)
            self.assertEqual(urlparse(captured_urls[-1][-1]).hostname, first_host)

            dash_common._mirror_health.clear()
            dash_common._note_mirror_range_shy(first_host, 1000)
            with patch.object(dash_stream, "urlparse", wraps=urlparse) as stream_urlparse_spy:
                r3 = await client.get(track_url, headers={"Range": "bytes=2000-2009"})
                await r3.get_data()
                r4 = await client.get(track_url, headers={"Range": "bytes=100-109"})
                await r4.get_data()
            self.assertEqual(stream_urlparse_spy.call_count, 0)
            self.assertEqual(urlparse(captured_urls[-2][-1]).hostname, first_host)
            self.assertEqual(urlparse(captured_urls[-1][0]).hostname, first_host)

    async def test_refresh_and_clear_evict_compiled_entry_and_candidate_plans(self):
        payload1 = _dash_payload(expiry_offset=7200, host="upos-sz-mirrorcosov.bilivideo.com")
        payload2 = _dash_payload(expiry_offset=14400, host="upos-sz-mirroraliov.bilivideo.com")
        cache_name = dash_fetch._dash_cache_key(self.vid, 0)
        entry1 = dash_fetch._dash_mem_put(cache_name, payload1)
        track1 = entry1.lookup_track("video", 80, 7)
        self.assertIsNotNone(track1)
        dash_stream._get_or_build_candidate_plan(entry1, "video", 80, 7, track1)
        self.assertIn(("video", "80", "7"), entry1.candidate_plans)

        fake_redis = FakeRedis()
        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", AsyncMock(return_value=payload2)),
        ):
            refreshed = await dash_fetch._refresh_dash_data(self.vid, 0)

        self.assertIs(refreshed, payload2)
        entry2 = dash_fetch._dash_mem[cache_name]
        self.assertIsNot(entry2, entry1)
        self.assertEqual(entry2.candidate_plans, {})
        self.assertGreater(entry2.min_expiry, entry1.min_expiry)

        dash_fetch._dash_mem.clear()
        self.assertNotIn(cache_name, dash_fetch._dash_mem)

    def test_order_urls_by_health_backward_compatible_with_plain_urls_and_pairs(self):
        urls = [
            "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s",
            "https://upos-sz-mirroraliov.bilivideo.com/a.m4s",
            "https://upos-sz-estgoss.bilivideo.com/a.m4s",
        ]
        pairs = [(u, urlparse(u).hostname or "") for u in urls]
        dash_common._note_mirror_bad("upos-sz-mirrorcosov.bilivideo.com")
        dash_common._note_mirror_calibrated("upos-sz-estgoss.bilivideo.com", 25.0)

        plain_ordered = dash_common._order_urls_by_health(urls)
        with patch.object(dash_common, "urlparse", wraps=urlparse) as urlparse_spy:
            pair_ordered = dash_common._order_urls_by_health(pairs)

        self.assertEqual(urlparse_spy.call_count, 0)
        self.assertEqual([u for u, _ in pair_ordered], plain_ordered)
        self.assertEqual(plain_ordered[-1], urls[0])

    async def test_dash_mget_batch_refresh_delete_and_durl_pipeline(self):
        fake_redis = FakeRedis()
        payload = _dash_payload(expiry_offset=7200)
        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "video_get_dash_for_qn", AsyncMock(return_value=payload)),
        ):
            # 1. Cold miss batches [key, key:miss, key:pgc] into one MGET and makes 0 separate GETs
            mget_spy = AsyncMock(wraps=fake_redis.mget)
            get_spy = AsyncMock(wraps=fake_redis.get)
            with patch.object(fake_redis, "mget", mget_spy), patch.object(fake_redis, "get", get_spy):
                res = await dash_fetch._load_dash_data(self.vid, 0)
            self.assertEqual(res, payload)
            self.assertEqual(mget_spy.await_count, 1)
            self.assertEqual(get_spy.await_count, 0)
            self.assertEqual(
                mget_spy.await_args.args[0],
                [f"miku_dash_{self.vid}_0", f"miku_dash_{self.vid}_0:miss", f"miku_dash_{self.vid}_0:pgc"],
            )

            # 2. Refresh combines delete(key, key:miss) into 1 call and skips cache read MGET
            delete_spy = AsyncMock(wraps=fake_redis.delete)
            mget_spy2 = AsyncMock(wraps=fake_redis.mget)
            with patch.object(fake_redis, "delete", delete_spy), patch.object(fake_redis, "mget", mget_spy2):
                refreshed = await dash_fetch._refresh_dash_data(self.vid, 0)
            self.assertEqual(refreshed, payload)
            delete_spy.assert_awaited_once_with(f"miku_dash_{self.vid}_0", f"miku_dash_{self.vid}_0:miss")
            self.assertEqual(mget_spy2.await_count, 0)

            # 3. _cache_durl_entry pipelines primary + backup writes with transaction=False
            dash_fetch._durl_mem.clear()
            node = {
                "quality": 64,
                "durl": [
                    {
                        "url": "https://upos-sz-mirrorcos.bilivideo.com/prog.mp4",
                        "backup_url": ["https://upos-sz-mirrorhw.bilivideo.com/prog.mp4"],
                    }
                ],
            }
            entry = await dash_fetch._cache_durl_entry(self.vid, 0, 64, "720P", node)
            self.assertEqual(entry, {"quality": 64, "new_description": "720P", "ext": ".mp4"})
            self.assertEqual(fake_redis.pipeline_calls, 1)
            self.assertEqual(fake_redis.pipeline_flags, [False])
            self.assertEqual(fake_redis.pipeline_batch_sizes, [2])
            self.assertEqual(
                fake_redis.store[f"mikuinv_{self.vid}_0_64"], "https://upos-sz-mirrorcos.bilivideo.com/prog.mp4"
            )
            self.assertEqual(
                fake_redis.store[f"mikuinv_{self.vid}_0_64_bak"], "https://upos-sz-mirrorhw.bilivideo.com/prog.mp4"
            )

        # 4. _cache_durl_entry still populates process memory when Redis pipeline raises
        dash_fetch._durl_mem.clear()
        down_redis = FakeRedis(error=ConnectionError("redis down"))
        with patch.object(dash_fetch, "appredis", down_redis):
            entry2 = await dash_fetch._cache_durl_entry(self.vid, 0, 64, "720P", node)
        self.assertEqual(entry2, {"quality": 64, "new_description": "720P", "ext": ".mp4"})
        self.assertEqual(
            dash_fetch._durl_mem_get(f"mikuinv_{self.vid}_0_64"), "https://upos-sz-mirrorcos.bilivideo.com/prog.mp4"
        )

    def test_bounded_ttl_cache_expiration_eviction_and_container_ops(self):
        cache: dash_fetch._BoundedTtlCache[str] = dash_fetch._BoundedTtlCache(ttl=10.0, max_size=2)
        now = 100.0
        with patch.object(dash_fetch.time, "monotonic", side_effect=lambda: now):
            cache.put("a", "val-a")
            now = 101.0
            cache.put("b", "val-b")
            self.assertEqual(len(cache), 2)
            self.assertIn("a", cache)
            self.assertEqual(cache["a"], "val-a")
            self.assertEqual(cache.get("a"), "val-a")

            # Exceeding max_size evicts the oldest entry ("a")
            now = 102.0
            cache.put("c", "val-c")
            self.assertEqual(len(cache), 2)
            self.assertNotIn("a", cache)
            self.assertEqual(cache.get("b"), "val-b")
            self.assertEqual(cache.get("c"), "val-c")

            # Expiration at >= ttl drops the expired entry
            now = 111.0
            self.assertIsNone(cache.get("b"))
            self.assertNotIn("b", cache)
            self.assertEqual(cache.get("c"), "val-c")

            self.assertEqual(cache.pop("c"), "val-c")
            self.assertIsNone(cache.pop("c"))
            cache.put("d", "val-d")
            cache.clear()
            self.assertEqual(len(cache), 0)

    async def test_precache_dash_routes_through_load_dash_data_and_preserves_durl_fallback(self):
        import miku.views.video as views_video

        vid = "BV1xx411c7mD"
        durl_payload = {
            "quality": 64,
            "durl": [{"url": "https://upos-sz-mirrorcos.bilivideo.com/prog.mp4", "backup_url": []}],
            "support_formats": [{"quality": 64, "new_description": "720P"}],
        }
        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(
            return_value={
                "bvid": vid,
                "aid": 170001,
                "title": "Test Video",
                "pic": "https://i0.hdslb.com/a.jpg",
                "owner": {"mid": 1, "name": "UP", "face": "https://i0.hdslb.com/f.jpg"},
                "stat": {"view": 1, "danmaku": 0, "reply": 0, "like": 0, "coin": 0, "favorite": 0, "share": 0},
                "pages": [{"cid": 123, "page": 1, "part": "P1"}],
            }
        )
        fake_video.get_tags = AsyncMock(return_value=[])
        fake_video.get_related = AsyncMock(return_value=[])
        fake_video.get_pages = AsyncMock(return_value=[{"cid": 123, "page": 1, "part": "P1"}])

        load_dash_mock = AsyncMock(return_value=durl_payload)
        fetch_durl_mock = AsyncMock(return_value=[{"quality": 64, "new_description": "720P", "ext": ".mp4"}])
        video_get_dash_mock = AsyncMock()
        created_tasks: list[asyncio.Task] = []
        orig_create_task = asyncio.create_task

        def capture_task(coro, *args, **kwargs):
            task = orig_create_task(coro, *args, **kwargs)
            created_tasks.append(task)
            return task

        with (
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>ok</html>")),
            patch.object(dash_fetch, "_load_dash_data", load_dash_mock),
            patch.object(dash_fetch, "fetch_durl_supported_src", fetch_durl_mock),
            patch.object(dash_fetch, "video_get_dash_for_qn", video_get_dash_mock),
            patch.object(views_video.asyncio, "create_task", side_effect=capture_task),
        ):
            client = miku.app.app.test_client()
            resp = await client.get(f"/video/{vid}")
            self.assertEqual(resp.status_code, 200)
            if created_tasks:
                await asyncio.gather(*created_tasks)

        load_dash_mock.assert_awaited_once_with(vid, 0, include_non_dash=True)
        video_get_dash_mock.assert_not_awaited()
        fetch_durl_mock.assert_awaited_once_with(fake_video, vid, 0, play_data=durl_payload)

    async def test_fetch_durl_supported_src_coalesces_concurrent_calls_and_survives_cancellation(self):
        fake_redis = FakeRedis()
        started = asyncio.Event()
        release = asyncio.Event()
        upstream_calls = 0

        async def slow_single_durl(v, idx, qn, *, ep_id=None, cid=None):
            nonlocal upstream_calls
            upstream_calls += 1
            started.set()
            await release.wait()
            return {
                "quality": qn,
                "durl": [{"url": f"https://upos-sz-mirrorcos.bilivideo.com/{qn}.mp4", "backup_url": []}],
            }

        play_data = {"support_formats": [{"quality": 64, "new_description": "720P"}]}
        fake_video = MagicMock()

        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "_fetch_single_durl", AsyncMock(side_effect=slow_single_durl)),
        ):
            t1 = asyncio.create_task(
                dash_fetch.fetch_durl_supported_src(fake_video, self.vid, 0, play_data=play_data, max_qualities=1)
            )
            t2 = asyncio.create_task(
                dash_fetch.fetch_durl_supported_src(fake_video, self.vid, 0, play_data=play_data, max_qualities=1)
            )
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.sleep(0)

            t1.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t1

            release.set()
            result = await asyncio.wait_for(t2, timeout=2.0)

        self.assertEqual(upstream_calls, 1)
        self.assertEqual(result, [{"quality": 64, "new_description": "720P", "ext": ".mp4"}])

    async def test_resolve_durl_download_force_true_bypasses_cached_list(self):
        fake_redis = FakeRedis()
        fake_redis.store[f"mikuinv_{self.vid}_0"] = '[{"quality": 64, "new_description": "720P", "ext": ".mp4"}]'
        dash_fetch._durl_mem.clear()
        fresh_url = "https://upos-sz-mirrorcos.bilivideo.com/fresh_64.mp4"

        async def fake_single_durl(v, idx, qn, *, ep_id=None, cid=None):
            return {"quality": qn, "durl": [{"url": fresh_url, "backup_url": []}]}

        play_data = {
            "quality": 64,
            "durl": [{"url": "https://upos-sz-mirrorcos.bilivideo.com/stale_64.mp4", "backup_url": []}],
            "support_formats": [{"quality": 64, "new_description": "720P"}],
        }
        fake_video = MagicMock()

        with (
            patch.object(dash_fetch, "appredis", fake_redis),
            patch.object(dash_fetch, "_fetch_single_durl", AsyncMock(side_effect=fake_single_durl)) as fetch_spy,
        ):
            url, qn, ext = await dash_fetch._resolve_durl_download(fake_video, self.vid, 0, 64, play_data=play_data)

        self.assertEqual((url, qn, ext), (fresh_url, 64, ".mp4"))
        self.assertGreaterEqual(fetch_spy.await_count, 1)

    def test_is_final_play_data_requires_playable_media_or_paywall(self):
        self.assertFalse(dash_fetch._is_final_play_data({"code": 0, "dash": {"video": [{"id": 80}]}, "durl": []}))
        self.assertFalse(dash_fetch._is_final_play_data({"code": 0, "durl": [{"url": ""}]}))
        self.assertFalse(dash_fetch._is_final_play_data({"code": 0, "durls": [{"quality": 64, "durl": []}]}))
        self.assertTrue(dash_fetch._is_final_play_data({"code": -10403, "paywall": True}))
        self.assertTrue(
            dash_fetch._is_final_play_data(
                {"code": 0, "dash": {"video": [{"id": 80, "SegmentBase": {"indexRange": "0-10"}}]}}
            )
        )
        self.assertTrue(dash_fetch._is_final_play_data({"code": 0, "durl": [{"url": "https://cdn.example/a.mp4"}]}))
        self.assertTrue(
            dash_fetch._is_final_play_data(
                {"code": 0, "durls": [{"quality": 64, "durl": [{"url": "https://cdn.example/b.mp4"}]}]}
            )
        )

    def test_compile_dash_entry_includes_dolby_and_flac_expiry_and_guards_malformed_nodes(self):
        import time

        now = int(time.time())
        fresh_ts = now + 7200
        expired_ts = now - 10

        # 1. Expired dolby.audio marks compiled entry stale even when video/audio are fresh
        dolby_payload = {
            "dash": {
                "video": [{"id": 80, "codecid": 7, "base_url": f"https://cdn.example/v.m4s?deadline={fresh_ts}"}],
                "audio": [{"id": 30280, "codecid": 0, "base_url": f"https://cdn.example/a.m4s?deadline={fresh_ts}"}],
                "dolby": {
                    "audio": [
                        {"id": 30250, "codecid": 0, "baseUrl": f"https://cdn.example/d.m4s?deadline={expired_ts}"}
                    ]
                },
            }
        }
        entry_dolby = dash_fetch._compile_dash_entry(dolby_payload)
        self.assertEqual(entry_dolby.min_expiry, expired_ts)
        self.assertTrue(entry_dolby.is_stale())

        # 2. Single-dict flac.audio expired timestamp marks compiled entry stale
        flac_dict_payload = {
            "dash": {
                "video": [{"id": 80, "codecid": 7, "base_url": f"https://cdn.example/v.m4s?deadline={fresh_ts}"}],
                "audio": [{"id": 30280, "codecid": 0, "base_url": f"https://cdn.example/a.m4s?deadline={fresh_ts}"}],
                "flac": {
                    "audio": {"id": 30251, "codecid": 0, "base_url": f"https://cdn.example/f.m4s?deadline={expired_ts}"}
                },
            }
        }
        entry_flac = dash_fetch._compile_dash_entry(flac_dict_payload)
        self.assertEqual(entry_flac.min_expiry, expired_ts)
        self.assertTrue(entry_flac.is_stale())

        # 3. Non-dict dolby/flac fields are safely ignored without crashing
        malformed_payload = {
            "dash": {
                "video": [{"id": 80, "codecid": 7, "base_url": f"https://cdn.example/v.m4s?deadline={fresh_ts}"}],
                "audio": [],
                "dolby": "bad",
                "flac": ["bad"],
            }
        }
        entry_malformed = dash_fetch._compile_dash_entry(malformed_payload)
        self.assertEqual(entry_malformed.min_expiry, fresh_ts)
        self.assertFalse(entry_malformed.is_stale())


if __name__ == "__main__":
    unittest.main()
