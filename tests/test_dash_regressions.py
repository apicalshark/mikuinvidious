# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for DASH streaming, MPD manifests, resume failover, and cancellation."""

import asyncio
import gc
import os
import tempfile
import time
import unittest
import warnings
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import miku.dash.common as dash_common
import miku.dash.download_job as dash_download_job
import miku.dash.download_track as dash_download_track
import miku.dash.fetch as dash_fetch
import miku.dash.mpd as dash_mpd
import miku.dash.stream as dash_stream
import miku.views.video as views_video
from fake_cdn import FakeCdnConnection
from miku.app import app
from miku.core.url_signing import sign_dash_manifest_url


class ManifestRefresh(unittest.IsolatedAsyncioTestCase):
    async def test_capacity_retry_and_singleflight(self):
        dash_mpd._manifest_fresh_at.clear()
        dash_mpd._manifest_failed_at.clear()
        dash_mpd._manifest_refreshing.clear()
        dash_mpd._manifest_new_refreshing.clear()
        now = [100.0]
        clock = SimpleNamespace(monotonic=lambda: now[0])
        refresh = AsyncMock(side_effect=[None, {"ok": True}, {"ok": True}])

        async def call(vid):
            signed = sign_dash_manifest_url(vid, 0)
            sig = signed.split("/")[4]
            async with app.test_request_context(f"{signed}?fresh=1"):
                return await dash_mpd.video_dash_manifest_view(vid, 0, sig=sig)

        try:
            with (
                patch.object(dash_mpd, "time", clock),
                patch.object(dash_mpd, "_MANIFEST_FRESH_MAX", 1),
                patch.object(dash_mpd, "_manifest_next_sweep", 0.0),
                patch.object(dash_mpd, "_refresh_dash_data", refresh),
                patch.object(dash_mpd, "_load_dash_data", AsyncMock(return_value=None)),
                patch.object(dash_mpd, "generate_vod_mpd", return_value="mpd"),
            ):
                a, b = "BV1xx411c7mD", "BV1xx411c7xx"
                await call(a)
                self.assertNotIn(f"{a}_0", dash_mpd._manifest_fresh_at)
                await call(a)
                await call(b)
                await call(b)
                self.assertEqual(refresh.await_count, 1)
                self.assertEqual(len(dash_mpd._manifest_failed_at), 1)
                now[0] += 6
                await call(a)
                self.assertEqual(refresh.await_count, 2)
                self.assertIn(f"{a}_0", dash_mpd._manifest_fresh_at)
                await call(b)
                self.assertEqual(refresh.await_count, 2)
                now[0] += 31
                await call(b)
                self.assertEqual(refresh.await_count, 3)
                self.assertEqual(len(dash_mpd._manifest_fresh_at), 1)
        finally:
            dash_mpd._manifest_fresh_at.clear()
            dash_mpd._manifest_failed_at.clear()
            dash_mpd._manifest_refreshing.clear()
            dash_mpd._manifest_new_refreshing.clear()

    async def test_concurrent_new_keys_reserve_capacity(self):
        gate, started = asyncio.Event(), asyncio.Event()

        async def refresh(*args):
            started.set()
            await gate.wait()
            return {"ok": True}

        async def call(vid):
            signed = sign_dash_manifest_url(vid, 0)
            sig = signed.split("/")[4]
            async with app.test_request_context("/?fresh=1"):
                return await dash_mpd.video_dash_manifest_view(vid, 0, sig=sig)

        try:
            with (
                patch.object(dash_mpd, "_MANIFEST_FRESH_MAX", 1),
                patch.object(dash_mpd, "_manifest_next_sweep", 0.0),
                patch.object(dash_mpd, "_refresh_dash_data", AsyncMock(side_effect=refresh)) as fetch,
                patch.object(dash_mpd, "_load_dash_data", AsyncMock(return_value=None)),
                patch.object(dash_mpd, "generate_vod_mpd", return_value="mpd"),
            ):
                task = asyncio.create_task(call("BV1xx411c7mD"))
                wait_started = asyncio.create_task(started.wait())
                done, pending = await asyncio.wait(
                    {task, wait_started},
                    timeout=2.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if wait_started not in done:
                    gate.set()
                    for p in pending:
                        p.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    result_info = task.result() if task.done() and not task.cancelled() else "timeout"
                    self.fail(f"Signed request exited before starting refresh: {result_info}")
                await call("BV1xx411c7xx")
                await call("BV1xx411c7mD")
                self.assertEqual(fetch.await_count, 1)
                gate.set()
                await task
                self.assertEqual(len(dash_mpd._manifest_fresh_at), 1)
        finally:
            gate.set()
            dash_mpd._manifest_fresh_at.clear()
            dash_mpd._manifest_failed_at.clear()
            dash_mpd._manifest_refreshing.clear()
            dash_mpd._manifest_new_refreshing.clear()


class DownloadCancellation(unittest.IsolatedAsyncioTestCase):
    async def test_active_connection_closed_on_task_cancellation(self):
        started = asyncio.Event()
        conn = SimpleNamespace(close=AsyncMock())

        async def body(*args):
            started.set()
            await asyncio.Event().wait()
            yield b""

        headers = SimpleNamespace(status_code=206, headers={"content-range": "bytes 0-9/10", "content-length": "10"})
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                dash_download_track,
                "_failover_dash_conn",
                AsyncMock(return_value=(conn, "https://example.com/a", headers)),
            ),
            patch.object(dash_download_track, "_yield_dash_body", body),
        ):
            task = asyncio.create_task(
                dash_download_track._download_track_segmented(
                    ["https://example.com/a"], {}, "", tmp + "/track", 10, "test"
                )
            )
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            conn.close.assert_awaited_once()


class AdditionalBoundaries(unittest.IsolatedAsyncioTestCase):
    async def test_capacity_scans_are_throttled(self):
        class CountingDict(dict):
            scans = 0

            def items(self):
                self.scans += 1
                return super().items()

        fresh = CountingDict({"BV1xx411c7mD_0": 100.0})
        with (
            patch.object(dash_mpd, "_manifest_fresh_at", fresh),
            patch.object(dash_mpd, "_manifest_failed_at", {}),
            patch.object(dash_mpd, "_manifest_refreshing", set()),
            patch.object(dash_mpd, "_manifest_new_refreshing", set()),
            patch.object(dash_mpd, "_manifest_next_sweep", 0.0),
            patch.object(dash_mpd, "_MANIFEST_FRESH_MAX", 1),
            patch.object(dash_mpd, "time", SimpleNamespace(monotonic=lambda: 101.0)),
            patch.object(dash_mpd, "_load_dash_data", AsyncMock(return_value=None)),
            patch.object(dash_mpd, "_refresh_dash_data", AsyncMock()) as refresh,
        ):
            for _ in range(10):
                async with app.test_request_context("/?fresh=1"):
                    sig = sign_dash_manifest_url("BV1xx411c7xx", 0).split("/")[4]
                    await dash_mpd.video_dash_manifest_view("BV1xx411c7xx", 0, sig=sig)
            self.assertEqual(fresh.scans, 1)
            refresh.assert_not_awaited()

    async def test_event_cancellation_closes_active_connection(self):
        event = asyncio.Event()
        conn = SimpleNamespace(close=AsyncMock())

        async def body(*args):
            event.set()
            yield b"a"

        headers = SimpleNamespace(status_code=206, headers={"content-range": "bytes 0-9/10", "content-length": "10"})
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                dash_download_track,
                "_failover_dash_conn",
                AsyncMock(return_value=(conn, "https://example.com/a", headers)),
            ),
            patch.object(dash_download_track, "_yield_dash_body", body),
        ):
            result = await dash_download_track._download_track_segmented(
                ["https://example.com/a"], {}, "", tmp + "/track", 10, "test", cancel_event=event
            )
            self.assertEqual(result, dash_download_track._DOWNLOAD_CANCELLED)
            await asyncio.sleep(0)
            conn.close.assert_awaited_once()

    async def test_keepalive_reuse_succeeds_and_closes_on_cancellation(self):
        started = asyncio.Event()

        async def stalled(*args):
            started.set()
            await asyncio.Event().wait()

        conn = SimpleNamespace(close=AsyncMock(), next_request=AsyncMock(side_effect=stalled))
        first = SimpleNamespace(status_code=206, headers={"content-range": "bytes 0-0/2", "content-length": "1"})
        second = SimpleNamespace(status_code=206, headers={"content-range": "bytes 1-1/2", "content-length": "1"})

        async def body(*args):
            yield b"a"

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(dash_download_track, "_DOWNLOAD_SEGMENT_SIZE", 1),
            patch.object(dash_download_track, "_pace_delay", return_value=0),
            patch.object(
                dash_download_track,
                "_failover_dash_conn",
                AsyncMock(return_value=(conn, "https://example.com/a", first)),
            ) as fetch,
            patch.object(dash_download_track, "_yield_dash_body", body),
        ):
            conn.next_request.side_effect = None
            conn.next_request.return_value = second
            result = await dash_download_track._download_track_segmented(
                ["https://example.com/a"], {}, "", tmp + "/ok", 2, "test"
            )
            self.assertEqual(result, 2)
            self.assertEqual(fetch.await_count, 1)
            conn.close.assert_awaited_once()
            conn.close.reset_mock()
            conn.next_request.side_effect = stalled
            task = asyncio.create_task(
                dash_download_track._download_track_segmented(
                    ["https://example.com/a"], {}, "", tmp + "/cancel", 2, "test"
                )
            )
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            conn.close.assert_awaited_once()


class DashProxyLogRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_resumed_conn_skip_longer_than_idle_timeout_does_not_false_stall(self):
        async def _raw_chunks(_conn):
            for _ in range(10):
                await asyncio.sleep(0.015)
                yield b"x" * 10240
            await asyncio.sleep(0.015)
            yield b"HELLO_WORLD"

        resumed = dash_stream._ResumedDashConn(
            FakeCdnConnection(on_iter_chunks=_raw_chunks), skip=10 * 10240 + 6, limit=5
        )
        with (
            patch.object(dash_stream, "DASH_BODY_IDLE_TIMEOUT", 0.1),
            patch.object(dash_stream, "DASH_BODY_GRACE", 0.04),
            patch.object(dash_stream, "DASH_BODY_FLOOR_KBPS", 100),
        ):
            chunks = [c async for c in dash_stream._yield_dash_body(resumed, floor_watchdog=True)]
        self.assertEqual(b"".join(chunks), b"WORLD")

    async def test_resumed_conn_tarpit_during_skip_still_trips_floor_watchdog(self):
        async def _slow_chunks(_conn):
            for _ in range(5):
                await asyncio.sleep(0.02)
                yield b"x" * 10

        resumed = dash_stream._ResumedDashConn(FakeCdnConnection(on_iter_chunks=_slow_chunks), skip=1000, limit=10)
        with (
            patch.object(dash_stream, "DASH_BODY_IDLE_TIMEOUT", 0.5),
            patch.object(dash_stream, "DASH_BODY_GRACE", 0.03),
            patch.object(dash_stream, "DASH_BODY_FLOOR_KBPS", 100),
        ):
            with self.assertRaises(dash_stream._SlowDashBody):
                _ = [c async for c in dash_stream._yield_dash_body(resumed, floor_watchdog=True)]

    async def test_failover_same_mirror_retry_when_pending_first_416s(self):
        dash_common._mirror_range_shy.clear()
        dash_common._mirror_health.clear()

        akam_url = "https://upos-hz-mirrorakam.akamaized.net/track.m4s"
        cosov_url = "https://upos-sz-mirrorcosov.bilivideo.com/track.m4s"

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if "mirrorcosov" in url:
                return FakeCdnConnection(), SimpleNamespace(
                    status_code=416,
                    headers={"content-range": "bytes */7372863"},
                )
            return FakeCdnConnection(), SimpleNamespace(
                status_code=206,
                headers={
                    "content-range": "bytes 430980-999999/7372863",
                    "content-length": str(999999 - 430980 + 1),
                },
            )

        pending = [cosov_url]
        with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
            conn, used, resp = await dash_stream._failover_dash_conn(
                pending,
                {"range": "bytes=136915-999999"},
                "",
                "BV151ac6VEQX:0 audio/30232/0",
                "bytes=136915-999999",
                294065,
                863085,
                retry_url=akam_url,
                retry_served=294065,
                retry_budget=2,
            )
        self.assertEqual(used, akam_url)
        self.assertEqual(resp.status_code, 206)
        self.assertTrue(dash_common._mirror_range_shy_at("upos-sz-mirrorcosov.bilivideo.com", 430980))

    async def test_fetch_dash_track_timeout_includes_host_in_error(self):
        dash_common._mirror_health.clear()
        url = "https://upos-sz-mirrorcosov.bilivideo.com/track.m4s"
        with patch.object(dash_stream, "_fetch_dash_attempt", AsyncMock(side_effect=TimeoutError())):
            with self.assertRaises(dash_stream._DashUpstreamError) as ctx:
                await dash_stream._fetch_dash_track([url], {}, "", "BV1B5Jc6nEYW:0 video/80/12")
        self.assertIn("upos-sz-mirrorcosov.bilivideo.com stalled", str(ctx.exception))

    async def test_method_not_allowed_returns_405_instead_of_500(self):
        client = app.test_client()
        resp = await client.post("/preferences")
        self.assertEqual(resp.status_code, 405)

    async def test_cancelled_video_view_leaves_no_unawaited_coroutines(self):
        fake_video = SimpleNamespace(
            get_info=AsyncMock(side_effect=asyncio.CancelledError()),
            get_related=AsyncMock(return_value=[]),
        )

        with (
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video.video, "Video", return_value=fake_video),
            warnings.catch_warnings(record=True) as caught,
        ):
            warnings.simplefilter("always", RuntimeWarning)
            async with app.test_request_context("/video/BV1xx411c7xx"):
                with self.assertRaises(asyncio.CancelledError):
                    await views_video.video_view("BV1xx411c7xx", 0)
            gc.collect()
        unawaited = [w for w in caught if "was never awaited" in str(w.message)]
        self.assertEqual(unawaited, [])

    async def test_video_view_gracefully_handles_cancelled_related_and_tags(self):
        sample_vinfo = {
            "bvid": "BV1xx411c7xx",
            "title": "Test Video",
            "pic": "https://i0.hdslb.com/test.jpg",
            "owner": {"name": "Test Owner", "mid": 123},
            "stat": {"view": 100, "danmaku": 10, "reply": 5, "like": 20},
            "cid": 12345,
            "duration": 120,
            "pubdate": 1600000000,
            "desc": "test desc",
        }

        fake_video = SimpleNamespace(
            get_info=AsyncMock(return_value=sample_vinfo),
            get_tags=AsyncMock(side_effect=asyncio.CancelledError()),
            get_related=AsyncMock(side_effect=asyncio.CancelledError()),
            get_pages=AsyncMock(return_value=[{"page": 1, "part": "BV1xx411c7xx"}]),
        )

        with (
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_fetch_owner_meta", new=AsyncMock(return_value={})),
            patch("miku.dash.fetch.video_get_dash_for_qn", new=AsyncMock(return_value=None)),
            patch.object(
                views_video, "render_template_with_theme", new=AsyncMock(return_value="<html>OK</html>")
            ) as mock_render,
        ):
            async with app.test_request_context("/video/BV1xx411c7xx"):
                resp = await views_video.video_view("BV1xx411c7xx", 0)
                self.assertEqual(resp, "<html>OK</html>")
                _, kwargs = mock_render.call_args
                self.assertIsInstance(kwargs["vrelated"], list)
                self.assertEqual(kwargs["vrelated"], [])
                self.assertIsInstance(kwargs["vtags"], list)
                self.assertEqual(kwargs["vtags"], [])


class DashDownloadResumeTests(unittest.IsolatedAsyncioTestCase):
    async def test_failover_salvage_is_not_wrapped_twice(self):
        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()

        mirror_a = "https://upos-sz-mirrorcosov.bilivideo.com/track.m4s"
        mirror_b = "https://upos-hz-mirrorakam.akamaized.net/track.m4s"
        body = bytes(range(100))
        headers_206 = {
            "content-range": "bytes 0-99/100",
            "content-length": "100",
        }

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            conn = (
                FakeCdnConnection(chunks=[body[:40], OSError("connection reset")])
                if "mirrorcosov" in url
                else FakeCdnConnection(chunks=[body])
            )
            return conn, SimpleNamespace(status_code=206, headers=dict(headers_206))

        fd, dest = tempfile.mkstemp()
        os.close(fd)
        try:
            with (
                patch.object(
                    dash_download_track,
                    "_segment_mirror_order",
                    side_effect=lambda urls, idx: list(urls),
                ),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_download_track.asyncio, "sleep", new=AsyncMock()),
                patch.object(dash_download_track, "_DOWNLOAD_SEGMENT_SIZE", 100),
                patch.object(dash_download_track, "_DOWNLOAD_WRITE_BATCH", 1),
            ):
                async with asyncio.timeout(5):
                    written = await dash_download_track._download_track_segmented(
                        [mirror_a, mirror_b], {}, "", dest, len(body), "test track"
                    )
            self.assertEqual(written, len(body))
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), body)
        finally:
            os.unlink(dest)


class DashSingleflightCancellationTests(unittest.IsolatedAsyncioTestCase):
    vid = "BV1CancelledDash"

    async def asyncSetUp(self):
        dash_fetch._dash_inflight.clear()
        self.addCleanup(dash_fetch._dash_inflight.clear)
        redis = AsyncMock()
        redis.get = AsyncMock(return_value=None)
        redis.mget = AsyncMock(side_effect=lambda keys: [None] * len(keys))
        redis.setex = AsyncMock(return_value=True)
        redis.delete = AsyncMock(return_value=1)
        patcher = patch.object(dash_fetch, "appredis", redis)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.key = f"miku_dash_{self.vid}_0"

    async def test_cancelled_owner_settles_joiners_and_clears_singleflight(self):
        started = asyncio.Event()

        async def never_returns(vid, idx, key, **_kwargs):
            started.set()
            await asyncio.sleep(3600)

        with patch.object(dash_fetch, "_fetch_and_cache_dash_data", never_returns):
            owner = asyncio.create_task(dash_fetch._load_dash_data(self.vid, 0))
            await started.wait()
            joiner = asyncio.create_task(dash_fetch._load_dash_data(self.vid, 0))
            await asyncio.sleep(0)
            self.assertIn(self.key, dash_fetch._dash_inflight)

            owner.cancel()
            self.assertIsNone(await asyncio.wait_for(joiner, 5))
            with self.assertRaises(asyncio.CancelledError):
                await owner
        self.assertNotIn(self.key, dash_fetch._dash_inflight)

        refetch = AsyncMock(return_value={"dash": {"video": []}})
        with patch.object(dash_fetch, "_fetch_and_cache_dash_data", refetch):
            self.assertEqual(
                await asyncio.wait_for(dash_fetch._load_dash_data(self.vid, 0), 5),
                {"dash": {"video": []}},
            )
        refetch.assert_awaited_once()

    async def test_cancelled_joiner_does_not_cancel_shared_fetch(self):
        started = asyncio.Event()
        release = asyncio.Event()
        payload = {"dash": {"video": [{"id": 80}]}}

        async def gated(vid, idx, key, **_kwargs):
            started.set()
            await release.wait()
            return payload

        with patch.object(dash_fetch, "_fetch_and_cache_dash_data", gated):
            owner = asyncio.create_task(dash_fetch._load_dash_data(self.vid, 0))
            await started.wait()
            leaver = asyncio.create_task(dash_fetch._load_dash_data(self.vid, 0))
            stayer = asyncio.create_task(dash_fetch._load_dash_data(self.vid, 0))
            await asyncio.sleep(0)
            await asyncio.sleep(0)

            leaver.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await leaver

            release.set()
            self.assertEqual(await asyncio.wait_for(stayer, 5), payload)
            self.assertEqual(await asyncio.wait_for(owner, 5), payload)

    async def test_video_get_dash_for_qn_joiner_cancel_decrements_waiters_and_avoids_unretrieved_exception(self):
        import gc

        dash_fetch._dash_fetch_sf.clear()
        self.addCleanup(dash_fetch._dash_fetch_sf.clear)

        started = asyncio.Event()
        release = asyncio.Event()
        loop = asyncio.get_running_loop()
        loop_errors: list[dict] = []
        old_handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda _loop, ctx: loop_errors.append(ctx))

        class UpstreamError(Exception):
            pass

        async def failing_fetch(vi, idx, ep_id=None, cid=None):
            started.set()
            await release.wait()
            raise UpstreamError("upstream playurl failed")

        key = (self.vid, 0, None, None)
        try:
            with patch.object(dash_fetch, "_video_get_dash_for_qn_uncached", failing_fetch):
                owner = asyncio.create_task(dash_fetch.video_get_dash_for_qn(self.vid, 0))
                await started.wait()
                joiner = asyncio.create_task(dash_fetch.video_get_dash_for_qn(self.vid, 0))
                await asyncio.sleep(0)

                self.assertTrue(dash_fetch._dash_fetch_sf.is_in_flight(key))

                joiner.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await joiner

                self.assertTrue(dash_fetch._dash_fetch_sf.is_in_flight(key))
                release.set()
                with self.assertRaises(UpstreamError):
                    await owner

            await asyncio.sleep(0)
            gc.collect()
            self.assertEqual(loop_errors, [])
            self.assertFalse(dash_fetch._dash_fetch_sf.is_in_flight(key))
        finally:
            loop.set_exception_handler(old_handler)

    async def test_video_get_dash_for_qn_owner_cancel_preserves_joiners(self):
        dash_fetch._dash_fetch_sf.clear()
        self.addCleanup(dash_fetch._dash_fetch_sf.clear)

        started = asyncio.Event()
        release = asyncio.Event()
        payload = {"dash": {"video": []}, "durl": None, "support_formats": []}

        async def slow_fetch(vi, idx, ep_id=None, cid=None):
            started.set()
            await release.wait()
            return payload

        key = (self.vid, 0, None, None)
        with patch.object(dash_fetch, "_video_get_dash_for_qn_uncached", slow_fetch):
            owner = asyncio.create_task(dash_fetch.video_get_dash_for_qn(self.vid, 0))
            await started.wait()
            joiner = asyncio.create_task(dash_fetch.video_get_dash_for_qn(self.vid, 0))
            await asyncio.sleep(0)

            owner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await owner
            self.assertTrue(dash_fetch._dash_fetch_sf.is_in_flight(key))
            release.set()
            self.assertEqual(await asyncio.wait_for(joiner, 5), payload)
            self.assertFalse(dash_fetch._dash_fetch_sf.is_in_flight(key))


class DashAudioOptimizationTests(unittest.IsolatedAsyncioTestCase):
    def test_dash_candidate_urls_includes_upstream_akamai_in_tier1_for_non_mainland(self):
        from urllib.parse import urlparse

        from miku.dash.common import _MAINLAND_DASH_CDNS, _TIER1_DASH_CDNS
        from miku.dash.stream import _dash_candidate_urls
        from miku.media.cdn import DEAD_BILIVIDEO_CDN_HOSTS

        dash_common._host_locked_os.clear()
        track = {
            "base_url": "https://upos-hz-mirrorakam.akamaized.net/track.m4s",
            "backup_url": [
                "https://d1.mcdn.bilivideo.cn/track.m4s",
                "https://upos-sz-mirrorcosov.bilivideo.com/track.m4s",
            ],
        }
        for region in ("overseas_hk_tw", "overseas", "hk_tw", "auto"):
            with (
                self.subTest(region=region),
                patch.dict(dash_common.appconf, {"dash": {"cdn_region": region, "custom_cdn_mirrors": []}}),
            ):
                candidates = _dash_candidate_urls(track)
                hosts = [urlparse(u).hostname for u in candidates]
                tier1_cfg, tier2_cfg = dash_common._get_dash_cdn_tiers()
                expected_tier1_count = len(set(tier1_cfg)) + 1
                akam_idx = hosts.index("upos-hz-mirrorakam.akamaized.net")
                mcdn_idx = hosts.index("d1.mcdn.bilivideo.cn")
                self.assertLess(akam_idx, expected_tier1_count)
                for h in tier1_cfg:
                    self.assertIn(h, hosts[:expected_tier1_count])
                for h in tier2_cfg:
                    idx = hosts.index(h)
                    self.assertGreaterEqual(idx, expected_tier1_count)
                    self.assertLess(idx, mcdn_idx)
                for h in DEAD_BILIVIDEO_CDN_HOSTS:
                    self.assertNotIn(h, hosts)

        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "overseas_hk_tw", "custom_cdn_mirrors": []}}):
            hosts = [urlparse(u).hostname for u in _dash_candidate_urls(track)]
            for h in _TIER1_DASH_CDNS:
                self.assertIn(h, hosts[: len(_TIER1_DASH_CDNS) + 1])
            for h in _MAINLAND_DASH_CDNS:
                self.assertGreater(hosts.index(h), hosts.index("upos-hz-mirrorakam.akamaized.net"))

    def test_dash_candidate_urls_mainland_keeps_bilivideo_tier1_ahead_of_akamai(self):
        from urllib.parse import urlparse

        from miku.dash.stream import _dash_candidate_urls

        dash_common._host_locked_os.clear()
        track = {
            "base_url": "https://upos-hz-mirrorakam.akamaized.net/track.m4s",
            "backup_url": [
                "https://d1.mcdn.bilivideo.cn/track.m4s",
                "https://upos-sz-mirrorcosov.bilivideo.com/track.m4s",
            ],
        }
        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "mainland", "custom_cdn_mirrors": []}}):
            candidates = _dash_candidate_urls(track)
            hosts = [urlparse(u).hostname for u in candidates]
            akam_idx = hosts.index("upos-hz-mirrorakam.akamaized.net")
            mcdn_idx = hosts.index("d1.mcdn.bilivideo.cn")
            self.assertGreater(akam_idx, 0)
            for h in hosts[:akam_idx]:
                self.assertTrue(h.endswith((".bilivideo.com", ".bilivideo.cn")))
            self.assertLess(akam_idx, hosts.index("upos-sz-mirrorcosov.bilivideo.com"))
            self.assertLess(akam_idx, mcdn_idx)

    def test_is_mcdn_url_parses_host_query_and_path(self):
        from miku.media.cdn import is_mcdn_url

        self.assertTrue(is_mcdn_url("https://node.szbdyd.com/video.m4s"))
        self.assertTrue(is_mcdn_url("https://xy1x2x3x4xy.mcdn.bilivideo.cn/video.m4s"))
        self.assertTrue(is_mcdn_url("https://edge.mountaintoys.cn/video.m4s"))
        self.assertTrue(is_mcdn_url("https://upos-sz-mirrorcos.bilivideo.com/video.m4s?os=mcdn"))
        self.assertTrue(is_mcdn_url("https://upos-sz-mirrorcos.bilivideo.com/v1/resource/123.m4s"))

        self.assertFalse(is_mcdn_url("https://evil.com/szbdyd.com/video.m4s"))
        self.assertFalse(is_mcdn_url("https://evil-szbdyd.com/video.m4s"))
        self.assertFalse(is_mcdn_url("https://evil.com/video.m4s?ref=mcdn.bilivideo.cn"))
        self.assertFalse(is_mcdn_url("https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=upos"))

    def test_pcdn_and_host_locked_urls_not_synthesized(self):
        from urllib.parse import urlparse

        from miku.dash.stream import _dash_candidate_urls
        from miku.media.cdn import is_mcdn_url

        dash_common._host_locked_os.clear()
        self.assertTrue(is_mcdn_url("https://node.szbdyd.com/video.m4s"))
        self.assertTrue(is_mcdn_url("https://upos-sz-mirrorcos.bilivideo.com/v1/resource/123.m4s"))

        pcdn_track = {
            "base_url": "https://upos-sz-mirrorcos.bilivideo.com/v1/resource/123.m4s",
            "backup_url": ["https://upos-hz-mirrorakam.akamaized.net/123.m4s"],
        }
        pcdn_cands = _dash_candidate_urls(pcdn_track)
        self.assertEqual(len(pcdn_cands), 2)
        self.assertIn("akamaized.net", pcdn_cands[0])

        locked_url = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1/2/3.m4s?os=cosovbv"
        dash_common._note_host_locked(locked_url)
        try:
            locked_cands = _dash_candidate_urls({"base_url": locked_url, "backup_url": []})
            self.assertEqual([urlparse(u).hostname for u in locked_cands], ["upos-sz-mirrorcosov.bilivideo.com"])
        finally:
            dash_common._host_locked_os.clear()

    def test_mirror_health_escalating_cooldown_and_decay(self):
        dash_common._mirror_health.clear()
        host = "upos-sz-mirroraliov.bilivideo.com"
        try:
            dash_common._note_mirror_bad(host)
            self.assertTrue(dash_common._mirror_is_sick(host))
            st1, until1, _, _ = dash_common._mirror_health[host]
            self.assertEqual(st1, 1)

            dash_common._note_mirror_bad(host)
            st2, until2, _, _ = dash_common._mirror_health[host]
            self.assertEqual(st2, 2)
            self.assertGreater(until2 - until1, 60.0)

            # One clean transfer decays strike by 1 and records EWMA bps
            dash_common._note_mirror_ok(host, bytes_served=256 * 1024, elapsed_sec=0.1)
            st3, _, _, ewma = dash_common._mirror_health[host]
            self.assertEqual(st3, 1)
            self.assertGreater(ewma, 1_000_000.0)

            # Second clean transfer clears strikes
            dash_common._note_mirror_ok(host, bytes_served=256 * 1024, elapsed_sec=0.1)
            self.assertFalse(dash_common._mirror_is_sick(host))
        finally:
            dash_common._mirror_health.clear()

    def test_cdn_region_presets_and_aliases(self):
        from urllib.parse import urlparse

        from miku.dash.stream import _dash_candidate_urls

        dash_common._host_locked_os.clear()
        track = {"base_url": "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/1/2/3.m4s", "backup_url": []}

        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "oversea+hk_tw", "custom_cdn_mirrors": []}}):
            hosts = [urlparse(u).hostname for u in _dash_candidate_urls(track)]
            self.assertNotIn("upos-hz-mirrorakam.akamaized.net", hosts)
            self.assertLess(
                hosts.index("upos-sz-mirrorcosov.bilivideo.com"), hosts.index("upos-sz-mirrorali.bilivideo.com")
            )
            self.assertLess(hosts.index("cn-hk-eq-01-03.bilivideo.com"), hosts.index("upos-sz-mirrorali.bilivideo.com"))

        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "overseas", "custom_cdn_mirrors": []}}):
            hosts = [urlparse(u).hostname for u in _dash_candidate_urls(track)]
            self.assertNotIn("upos-hz-mirrorakam.akamaized.net", hosts)
            self.assertLess(
                hosts.index("upos-sz-mirrorcosov.bilivideo.com"), hosts.index("cn-hk-eq-01-03.bilivideo.com")
            )

        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "mainland", "custom_cdn_mirrors": []}}):
            hosts = [urlparse(u).hostname for u in _dash_candidate_urls(track)]
            self.assertNotIn("upos-hz-mirrorakam.akamaized.net", hosts)
            ali_idx = hosts.index("upos-sz-mirrorali.bilivideo.com")
            self.assertLess(ali_idx, hosts.index("upos-sz-mirrorcosov.bilivideo.com"))
            self.assertLess(ali_idx, hosts.index("cn-hk-eq-01-03.bilivideo.com"))

        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "auto", "custom_cdn_mirrors": []}}):
            hosts = [urlparse(u).hostname for u in _dash_candidate_urls(track)]
            self.assertNotIn("upos-hz-mirrorakam.akamaized.net", hosts)
            self.assertIn("upos-sz-mirrorcosov.bilivideo.com", hosts)
            self.assertIn("cn-hk-eq-01-03.bilivideo.com", hosts)

        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "none", "custom_cdn_mirrors": []}}):
            hosts = [urlparse(u).hostname for u in _dash_candidate_urls(track)]
            self.assertEqual(hosts, ["upos-sz-mirrorali.bilivideo.com"])

    def test_default_dash_presets_exclude_blocked_403_mirrors(self):
        removed = (
            "upos-sz-mirroraliov.bilivideo.com",
            "cn-zjhz-cm-01-01.bilivideo.com",
            "cn-jxnc-cmcc-bcache-06.bilivideo.com",
        )
        for preset_name, (tier1, tier2) in dash_common._DASH_CDN_PRESETS.items():
            combined = (*tier1, *tier2)
            for host in removed:
                with self.subTest(preset=preset_name, host=host):
                    self.assertNotIn(host, combined)
        self.assertEqual(dash_common._DASH_HOST_POOLS.get("upos-sz-mirroraliov.bilivideo.com"), "ali-ov")

    def test_synthesize_dash_mirrors_never_synthesizes_non_bilivideo_hosts(self):
        from urllib.parse import urlparse

        dash_common._host_locked_os.clear()
        with patch.dict(
            dash_common.appconf,
            {
                "dash": {
                    "cdn_region": "overseas",
                    "custom_cdn_mirrors": [
                        "upos-hz-mirrorakam.akamaized.net",
                        "i0.hdslb.com",
                        "upos-sz-mirrorcf1ov.bilivideo.com",
                    ],
                }
            },
        ):
            t1, t2 = dash_common._synthesize_dash_mirrors("https://upos-sz-mirrorali.bilivideo.com/upgcxcode/1/2/3.m4s")
            all_hosts = [urlparse(u).hostname for u in (*t1, *t2)]
            self.assertIn("upos-sz-mirrorcf1ov.bilivideo.com", all_hosts)
            self.assertNotIn("upos-hz-mirrorakam.akamaized.net", all_hosts)
            self.assertNotIn("i0.hdslb.com", all_hosts)
            self.assertTrue(all(h.endswith((".bilivideo.com", ".bilivideo.cn")) for h in all_hosts))

    def test_dash_candidate_urls_pool_diversity_and_interleaving(self):
        from urllib.parse import urlparse

        from miku.dash.stream import _dash_candidate_urls

        dash_common._host_locked_os.clear()
        self.assertEqual(
            dash_common._dash_host_pool("upos-sz-mirror08h.bilivideo.com"),
            dash_common._dash_host_pool("upos-sz-mirrorhw.bilivideo.com"),
        )
        self.assertEqual(
            dash_common._dash_host_pool("cn-hk-eq-01-03.bilivideo.com"),
            dash_common._dash_host_pool("cn-hk-eq-01-05.bilivideo.com"),
        )
        self.assertNotEqual(
            dash_common._dash_host_pool("upos-sz-mirroraliov.bilivideo.com"),
            dash_common._dash_host_pool("upos-sz-mirrorcosov.bilivideo.com"),
        )
        track = {"base_url": "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/1/2/3.m4s", "backup_url": []}
        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "overseas_hk_tw", "custom_cdn_mirrors": []}}):
            cands = _dash_candidate_urls(track)
            t1_pools = [dash_common._dash_host_pool(urlparse(u).hostname) for u in cands[:4]]
            self.assertGreaterEqual(len(set(t1_pools)), 3)
            for idx in range(len(cands) - 2):
                p0 = dash_common._dash_host_pool(urlparse(cands[idx]).hostname)
                p1 = dash_common._dash_host_pool(urlparse(cands[idx + 1]).hostname)
                p2 = dash_common._dash_host_pool(urlparse(cands[idx + 2]).hostname)
                self.assertFalse(p0 == p1 == p2, f"3 consecutive same-pool hosts in {cands}")

    def test_segment_mirror_order_interleaves_independent_pools(self):
        from urllib.parse import urlparse

        dash_common._mirror_health.clear()
        urls = [
            "https://upos-sz-mirror08h.bilivideo.com/1.m4s",
            "https://upos-sz-mirror08c.bilivideo.com/1.m4s",
            "https://upos-sz-mirrorhw.bilivideo.com/1.m4s",
            "https://upos-sz-mirroraliov.bilivideo.com/1.m4s",
            "https://upos-sz-mirrorcosov.bilivideo.com/1.m4s",
        ]
        ordered = dash_common._segment_mirror_order(urls, 0)
        first_three_pools = [dash_common._dash_host_pool(urlparse(u).hostname) for u in ordered[:3]]
        self.assertEqual(len(set(first_three_pools)), 3)

    def test_custom_cdn_mirrors_prepended_and_allowlist_enforced(self):
        with patch.dict(
            dash_common.appconf,
            {
                "dash": {
                    "cdn_region": "overseas",
                    "custom_cdn_mirrors": [
                        "https://cn-sh-ct-01-01.bilivideo.com/ignored",
                        "https://[malformed",
                        "evil.example.com",
                        "127.0.0.1",
                        "upos-sz-mirror08h.bilivideo.com",
                    ],
                }
            },
        ):
            tier1, tier2 = dash_common._get_dash_cdn_tiers()
            self.assertEqual(tier1[:2], ("cn-sh-ct-01-01.bilivideo.com", "upos-sz-mirror08h.bilivideo.com"))
            self.assertIn("upos-sz-mirrorcosov.bilivideo.com", tier1)
            self.assertNotIn("evil.example.com", tier1)
            self.assertNotIn("evil.example.com", tier2)

    def test_none_disables_custom_mirror_synthesis(self):
        with (
            patch.dict(
                dash_common.appconf,
                {"dash": {"cdn_region": "none", "custom_cdn_mirrors": ["upos-sz-mirror08h.bilivideo.com"]}},
            ),
            patch.object(dash_common, "_validated_custom_cdn_mirrors") as validate,
        ):
            self.assertEqual(dash_common._get_dash_cdn_tiers(), ((), ()))
            self.assertEqual(
                dash_common._synthesize_dash_mirrors("https://upos-sz-mirrorali.bilivideo.com/a.m4s"),
                ([], []),
            )
            validate.assert_not_called()

    def test_order_urls_by_health_demotes_slow_ewma_mirrors(self):
        dash_common._mirror_health.clear()
        slow_url = "https://cn-hk-eq-01-01.bilivideo.com/x.m4s"
        fast_a = "https://upos-sz-mirroraliov.bilivideo.com/x.m4s"
        fast_b = "https://upos-sz-mirrorcosov.bilivideo.com/x.m4s"
        unknown_url = "https://upos-sz-mirror08h.bilivideo.com/x.m4s"
        sick_url = "https://upos-sz-mirrorali.bilivideo.com/x.m4s"
        try:
            dash_common._note_mirror_ok("cn-hk-eq-01-01.bilivideo.com", bytes_served=200 * 1024, elapsed_sec=1.0)
            dash_common._note_mirror_ok(
                "upos-sz-mirroraliov.bilivideo.com", bytes_served=4 * 1024 * 1024, elapsed_sec=1.0
            )
            dash_common._note_mirror_ok(
                "upos-sz-mirrorcosov.bilivideo.com", bytes_served=3 * 1024 * 1024, elapsed_sec=1.0
            )
            dash_common._note_mirror_bad("upos-sz-mirrorali.bilivideo.com")

            ordered = dash_common._order_urls_by_health([slow_url, fast_b, unknown_url, sick_url, fast_a])
            self.assertEqual(ordered, [fast_b, unknown_url, fast_a, slow_url, sick_url])
        finally:
            dash_common._mirror_health.clear()

    async def test_peek_content_length_sends_range_zero_and_parses_content_range(self):
        sent_headers = {}

        async def fake_open(url, headers, proxy_url):
            sent_headers.update(headers)
            return (
                AsyncMock(),
                SimpleNamespace(
                    status_code=206,
                    headers={"content-range": "bytes 0-0/4389592", "content-length": "1"},
                ),
            )

        with patch.object(dash_download_job, "_open_cdn_track", side_effect=fake_open):
            size = await dash_download_job._peek_content_length(
                "https://upos-sz-mirrorcosov.bilivideo.com/audio.m4s", {}, ""
            )
            self.assertEqual(size, 4389592)
            self.assertEqual(sent_headers.get("range"), "bytes=0-0")

    async def test_peek_content_length_ignores_content_length_on_206_unknown_total(self):
        dash_common._mirror_health.clear()
        urls = [
            "https://upos-sz-mirroraliov.bilivideo.com/track.m4s",
            "https://upos-sz-mirrorcosov.bilivideo.com/track.m4s",
        ]

        async def fake_open_unknown_star(url, headers, proxy_url):
            return (
                AsyncMock(),
                SimpleNamespace(
                    status_code=206,
                    headers={"content-range": "bytes 0-0/*", "content-length": "1"},
                ),
            )

        with patch.object(dash_download_job, "_open_cdn_track", side_effect=fake_open_unknown_star):
            size = await dash_download_job._peek_content_length(urls[0], {}, "")
            self.assertEqual(size, 0)

        async def fake_open_missing_cr(url, headers, proxy_url):
            return (
                AsyncMock(),
                SimpleNamespace(
                    status_code=206,
                    headers={"content-length": "1"},
                ),
            )

        with patch.object(dash_download_job, "_open_cdn_track", side_effect=fake_open_missing_cr):
            size = await dash_download_job._peek_content_length(urls[0], {}, "")
            self.assertEqual(size, 0)

        seen_urls = []

        async def fake_open_failover(url, headers, proxy_url):
            seen_urls.append(url)
            if len(seen_urls) == 1:
                return (
                    AsyncMock(),
                    SimpleNamespace(
                        status_code=206,
                        headers={"content-range": "bytes 0-0/*", "content-length": "1"},
                    ),
                )
            return (
                AsyncMock(),
                SimpleNamespace(
                    status_code=206,
                    headers={"content-range": "bytes 0-0/98765", "content-length": "1"},
                ),
            )

        with patch.object(dash_download_job, "_open_cdn_track", side_effect=fake_open_failover):
            size = await dash_download_job._peek_content_length(urls, {}, "")
            self.assertEqual(size, 98765)
            self.assertEqual(len(seen_urls), 2)

        async def fake_open_200(url, headers, proxy_url):
            return (
                AsyncMock(),
                SimpleNamespace(
                    status_code=200,
                    headers={"content-length": "54321"},
                ),
            )

        with patch.object(dash_download_job, "_open_cdn_track", side_effect=fake_open_200):
            size = await dash_download_job._peek_content_length(urls[0], {}, "")
            self.assertEqual(size, 54321)

    async def test_download_track_file_falls_back_when_peek_returns_zero(self):
        fallback_mock = AsyncMock(return_value=12345)
        segmented_mock = AsyncMock(side_effect=AssertionError("should not use segmented download for unknown size"))
        with (
            patch.object(dash_download_track, "_download_track_to_file", fallback_mock),
            patch.object(dash_download_track, "_download_track_segmented", segmented_mock),
        ):
            written = await dash_download_track._download_track_file(
                ["https://upos-sz-mirrorcosov.bilivideo.com/audio.m4s"],
                {},
                None,
                "/tmp/unused.m4s",
                total_size=0,
                label="audio",
            )
        self.assertEqual(written, 12345)
        fallback_mock.assert_awaited_once()

    async def test_partial_403_demotes_failing_mirror_but_all_403_does_not(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        url_a = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=upos"
        url_b = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=upos"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )
        try:

            async def fake_partial(url, headers, proxy_url, timeout=None):
                if "mirroraliov" in url:
                    return AsyncMock(), resp_403
                return AsyncMock(), resp_206

            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_partial),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [url_a, url_b], {"range": "bytes=0-99"}, "", "BV1tG4y1R79c:0 audio/30280/0"
                )
                self.assertEqual(used_url, url_b)
                self.assertTrue(dash_common._mirror_is_sick("upos-sz-mirroraliov.bilivideo.com"))
                self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirrorcosov.bilivideo.com"))
                self.assertEqual(dash_common._order_urls_by_health([url_a, url_b])[0], url_b)
                await conn.close()

            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

            async def fake_all_403(url, headers, proxy_url, timeout=None):
                return AsyncMock(), resp_403

            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_all_403),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                with self.assertRaises(dash_stream._DashUpstreamError) as ctx:
                    await dash_stream._fetch_dash_track(
                        [url_a, url_b], {"range": "bytes=0-99"}, "", "BV1tG4y1R79c:0 audio/30280/0"
                    )
                self.assertTrue(ctx.exception.forbidden)
                self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirroraliov.bilivideo.com"))
                self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirrorcosov.bilivideo.com"))

            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()
            resp_500 = SimpleNamespace(status_code=500, headers={})

            async def fake_403_then_500(url, headers, proxy_url, timeout=None):
                if "mirroraliov" in url:
                    return AsyncMock(), resp_403
                return AsyncMock(), resp_500

            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_403_then_500),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                with self.assertRaises(dash_stream._DashUpstreamError) as ctx:
                    await dash_stream._fetch_dash_track(
                        [url_a, url_b], {"range": "bytes=0-99"}, "", "BV1tG4y1R79c:0 audio/30280/0"
                    )
                self.assertTrue(ctx.exception.forbidden)
                self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirroraliov.bilivideo.com"))
                self.assertFalse(dash_common._is_host_locked_url(url_b))

            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()
            url_b_alt = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=upos&alt=1"
            shared_attempts = []

            async def fake_shared_host_403(url, headers, proxy_url, timeout=None):
                shared_attempts.append(url)
                if url == url_b_alt:
                    return AsyncMock(), resp_206
                return AsyncMock(), resp_403

            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_shared_host_403),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                with self.assertRaises(dash_stream._DashUpstreamError) as ctx:
                    await dash_stream._fetch_dash_track(
                        [url_a, url_b, url_b_alt], {"range": "bytes=0-99"}, "", "BV1tG4y1R79c:0 audio/30280/0"
                    )
                self.assertTrue(ctx.exception.forbidden)
                self.assertEqual(shared_attempts, [url_a, url_b])
                self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirroraliov.bilivideo.com"))
                self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirrorcosov.bilivideo.com"))
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_single_rewrite_403_does_not_host_lock(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        aliov = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == aliov:
                return AsyncMock(), resp_403
            return AsyncMock(), resp_206

        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [aliov, cosov],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                    upstream_urls=frozenset({cosov}),
                )
                await conn.close()
            self.assertEqual(used_url, cosov)
            self.assertFalse(dash_common._is_host_locked_url(cosov))
            self.assertTrue(dash_common._mirror_is_sick("upos-sz-mirroraliov.bilivideo.com"))
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_single_synthesized_403_skips_ticket_refresh_and_applies_403_cooldown(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        aliov = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == aliov:
                return AsyncMock(), resp_403
            return AsyncMock(), resp_206

        refresh_mock = AsyncMock(side_effect=lambda h: h)
        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", refresh_mock),
            ):
                before = time.monotonic()
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [aliov, cosov],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                    upstream_urls=frozenset({cosov}),
                )
                await conn.close()
            self.assertEqual(used_url, cosov)
            refresh_mock.assert_not_awaited()
            cooldown_remaining = dash_common._mirror_cooldown_until("upos-sz-mirroraliov.bilivideo.com") - before
            self.assertGreaterEqual(cooldown_remaining, dash_common._MIRROR_403_COOLDOWN - 5.0)
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_upstream_or_multipool_403_and_412_still_refresh_ticket(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        aliov = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cn_hk = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_412 = SimpleNamespace(status_code=412, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        async def fake_refresh(headers):
            out = dict(headers)
            out["x-bili-ticket"] = "fresh"
            return out

        try:
            seen_tickets: list[tuple[str, str | None]] = []

            async def fake_upstream_403(url, headers, proxy_url, timeout=None):
                seen_tickets.append((url, headers.get("x-bili-ticket")))
                if url == cosov:
                    return AsyncMock(), resp_403
                return AsyncMock(), resp_206

            refresh_upstream = AsyncMock(side_effect=fake_refresh)
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_upstream_403),
                patch.object(dash_stream, "_refresh_dash_ticket", refresh_upstream),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [cosov, cn_hk],
                    {"range": "bytes=0-99", "x-bili-ticket": "old"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                    upstream_urls=frozenset({cosov}),
                )
                await conn.close()
            self.assertEqual(used_url, cn_hk)
            self.assertEqual(refresh_upstream.await_count, 1)
            self.assertEqual(seen_tickets, [(cosov, "old"), (cn_hk, "fresh")])

            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()
            seen_tickets.clear()

            async def fake_multipool_403(url, headers, proxy_url, timeout=None):
                seen_tickets.append((url, headers.get("x-bili-ticket")))
                if url in (aliov, cn_hk):
                    return AsyncMock(), resp_403
                return AsyncMock(), resp_206

            refresh_multipool = AsyncMock(side_effect=fake_refresh)
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_multipool_403),
                patch.object(dash_stream, "_refresh_dash_ticket", refresh_multipool),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [aliov, cn_hk, cosov],
                    {"range": "bytes=0-99", "x-bili-ticket": "old"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                    upstream_urls=frozenset({cosov}),
                )
                await conn.close()
            self.assertEqual(used_url, cosov)
            self.assertEqual(refresh_multipool.await_count, 1)
            self.assertEqual(seen_tickets, [(aliov, "old"), (cn_hk, "old"), (cosov, "fresh")])

            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()
            seen_tickets.clear()

            async def fake_synth_412(url, headers, proxy_url, timeout=None):
                seen_tickets.append((url, headers.get("x-bili-ticket")))
                if url == aliov:
                    return AsyncMock(), resp_412
                return AsyncMock(), resp_206

            refresh_412 = AsyncMock(side_effect=fake_refresh)
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_synth_412),
                patch.object(dash_stream, "_refresh_dash_ticket", refresh_412),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [aliov, cosov],
                    {"range": "bytes=0-99", "x-bili-ticket": "old"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                    upstream_urls=frozenset({cosov}),
                )
                await conn.close()
            self.assertEqual(used_url, cosov)
            self.assertEqual(refresh_412.await_count, 1)
            self.assertEqual(seen_tickets, [(aliov, "old"), (cosov, "fresh")])
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_two_rewrite_403s_then_original_success_host_locks(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        aliov = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cn_hk = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url in (aliov, cn_hk):
                return AsyncMock(), resp_403
            return AsyncMock(), resp_206

        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [aliov, cn_hk, cosov],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                    upstream_urls=frozenset({cosov}),
                )
                await conn.close()
            self.assertEqual(used_url, cosov)
            self.assertTrue(dash_common._is_host_locked_url(cosov))
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_rewritten_mirror_success_never_host_locks(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        aliov = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        mirror08h = "https://upos-sz-mirror08h.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cn_hk = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url in (aliov, mirror08h):
                return AsyncMock(), resp_403
            return AsyncMock(), resp_206

        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [aliov, mirror08h, cn_hk, cosov],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                    upstream_urls=frozenset({cosov}),
                )
                await conn.close()
            self.assertEqual(used_url, cn_hk)
            self.assertFalse(dash_common._is_host_locked_url(cosov))
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_host_lock_requires_upstream_urls(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        aliov = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cn_hk = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url in (aliov, cn_hk):
                return AsyncMock(), resp_403
            return AsyncMock(), resp_206

        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [aliov, cn_hk, cosov],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                )
                await conn.close()
            self.assertEqual(used_url, cosov)
            self.assertFalse(dash_common._is_host_locked_url(cosov))
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_same_pool_403_and_akamai_403_do_not_host_lock(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        hw_1 = "https://upos-sz-mirror08h.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        hw_2 = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        akam = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1.m4s?os=cosovbv"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=cosovbv"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url in (hw_1, hw_2, akam):
                return AsyncMock(), resp_403
            return AsyncMock(), resp_206

        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [hw_1, hw_2, akam, cosov],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                    upstream_urls=frozenset({cosov}),
                )
                await conn.close()
            self.assertEqual(used_url, cosov)
            self.assertFalse(dash_common._is_host_locked_url(cosov))
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    def test_dash_upstream_urls_extracts_base_and_backup_urls(self):
        self.assertEqual(
            dash_stream._dash_upstream_urls(
                {
                    "baseUrl": "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s",
                    "backupUrl": ["https://upos-hz-mirrorakam.akamaized.net/a.m4s", "", None],
                }
            ),
            frozenset(
                {
                    "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s",
                    "https://upos-hz-mirrorakam.akamaized.net/a.m4s",
                }
            ),
        )
        self.assertEqual(
            dash_stream._dash_upstream_urls(
                {
                    "base_url": "https://upos-sz-mirrorcosov.bilivideo.com/b.m4s",
                    "backup_url": "https://upos-hz-mirrorakam.akamaized.net/b.m4s",
                }
            ),
            frozenset(
                {
                    "https://upos-sz-mirrorcosov.bilivideo.com/b.m4s",
                    "https://upos-hz-mirrorakam.akamaized.net/b.m4s",
                }
            ),
        )

    async def test_kept_alive_reuse_failed_logs_exception_type_when_message_empty(self):
        import io
        from contextlib import redirect_stdout

        dash_common._mirror_health.clear()
        url = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s"
        stale_conn = AsyncMock()
        stale_conn.next_request = AsyncMock(side_effect=TimeoutError())
        pool = SimpleNamespace(take=AsyncMock(return_value=stale_conn))
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )
        buf = io.StringIO()
        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", AsyncMock(return_value=(AsyncMock(), resp_206))),
                redirect_stdout(buf),
            ):
                conn, _, _, _, _ = await dash_stream._fetch_dash_track(
                    [url],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1g24y1x7tK:0 audio/30280/0",
                    reuse_pool=pool,
                )
                await conn.close()
            output = buf.getvalue()
            self.assertIn("kept-alive reuse failed (TimeoutError), reconnecting", output)
            self.assertNotIn("kept-alive reuse failed ()", output)
        finally:
            dash_common._mirror_health.clear()

    async def test_abandoned_log_includes_vid_and_skips_subsecond_cancels(self):
        import asyncio
        import io
        from contextlib import redirect_stdout

        from miku.app import app

        async def cancel_load(_vid, _idx):
            raise asyncio.CancelledError()

        buf_fast = io.StringIO()
        with (
            patch.object(dash_stream, "_load_dash_data", side_effect=cancel_load),
            patch.object(dash_stream.time, "monotonic", side_effect=[10.0, 10.2]),
            redirect_stdout(buf_fast),
        ):
            async with app.test_request_context(
                "/proxy/dash/BV1tG4y1R79c/0/audio/30232/0",
                headers={"Range": "bytes=0-100"},
            ):
                with self.assertRaises(asyncio.CancelledError):
                    await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "audio", 30232, 0)
        self.assertEqual(buf_fast.getvalue(), "")

        buf_slow = io.StringIO()
        with (
            patch.object(dash_stream, "_load_dash_data", side_effect=cancel_load),
            patch.object(dash_stream.time, "monotonic", side_effect=[10.0, 12.5]),
            redirect_stdout(buf_slow),
        ):
            async with app.test_request_context(
                "/proxy/dash/BV1tG4y1R79c/0/audio/30232/0",
                headers={"Range": "bytes=0-100"},
            ):
                with self.assertRaises(asyncio.CancelledError):
                    await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "audio", 30232, 0)
        out_slow = buf_slow.getvalue()
        self.assertIn("[DashProxy] BV1tG4y1R79c:0 audio/30232/0 abandoned after 2.5s", out_slow)
        self.assertNotIn(" - abandoned", out_slow)

    async def test_fetch_dash_track_does_not_record_latency_on_non_2xx(self):
        dash_common._mirror_health.clear()
        dash_common._mirror_latency.clear()
        url = "https://upos-sz-mirror500.bilivideo.com/upgcxcode/1.m4s"
        resp_500 = SimpleNamespace(status_code=500, headers={})
        try:
            with patch.object(dash_stream, "_fetch_dash_attempt", AsyncMock(return_value=(AsyncMock(), resp_500))):
                with self.assertRaises(dash_stream._DashUpstreamError):
                    await dash_stream._fetch_dash_track(
                        [url],
                        {"range": "bytes=0-99"},
                        "",
                        "BV1g24y1x7tK:0 video/80/7",
                    )
            self.assertNotIn("upos-sz-mirror500.bilivideo.com", dash_common._mirror_latency)
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_latency.clear()

    async def test_fetch_dash_track_skips_duplicate_403_host_in_same_sweep(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        akam_1 = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1.m4s?os=upos&a=1"
        akam_2 = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1.m4s?os=upos&a=2"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=upos"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )
        attempts = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            attempts.append(url)
            if "mirrorakam" in url:
                return AsyncMock(), resp_403
            return AsyncMock(), resp_206

        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                conn, _, used_url, _, _ = await dash_stream._fetch_dash_track(
                    [akam_1, akam_2, cosov], {"range": "bytes=0-99"}, "", "BV1tG4y1R79c:0 video/80/7"
                )
                await conn.close()
            self.assertEqual(used_url, cosov)
            self.assertEqual(attempts, [akam_1, cosov])
            self.assertTrue(dash_common._mirror_is_sick("upos-hz-mirrorakam.akamaized.net"))
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_failover_dash_conn_skips_failed_403_mirrors_across_non_2xx_and_cools_them_on_recovery(self):
        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()
        url_a = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1.m4s?os=upos"
        url_b = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?os=upos"
        url_c = "https://upos-sz-mirrorbad.bilivideo.com/upgcxcode/1.m4s?os=upos"
        url_d = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?os=upos"
        resp_403 = SimpleNamespace(status_code=403, headers={})
        resp_400 = SimpleNamespace(status_code=400, headers={})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "900", "content-range": "bytes 100-999/1000"},
        )
        attempts = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            attempts.append(url)
            if url in (url_a, url_b):
                return AsyncMock(), resp_403
            if url == url_c:
                return AsyncMock(), resp_400
            return AsyncMock(), resp_206

        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                pending = [url_a, url_b, url_c, url_d]
                conn, used, _ = await dash_stream._failover_dash_conn(
                    pending,
                    {"range": "bytes=0-999"},
                    "",
                    "BV1tG4y1R79c:0 video/80/7",
                    "bytes=0-999",
                    100,
                    1000,
                )
                await conn.close()
            self.assertEqual(used, url_d)
            self.assertEqual(attempts, [url_a, url_b, url_c, url_d])
            self.assertTrue(dash_common._mirror_is_sick("upos-hz-mirrorakam.akamaized.net"))
            self.assertTrue(dash_common._mirror_is_sick("upos-sz-mirroraliov.bilivideo.com"))
            self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirrorcosov.bilivideo.com"))
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_range_shy.clear()
            dash_common._host_locked_os.clear()

    async def test_failover_dash_conn_caps_200_and_206_overlap_salvage_discard(self):
        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()
        url_a = "https://upos-sz-mirror200.bilivideo.com/upgcxcode/1.m4s"
        url_b = "https://upos-sz-mirror206.bilivideo.com/upgcxcode/1.m4s"
        ten_mb = 10 * 1024 * 1024
        twenty_mb = 20 * 1024 * 1024
        fifty_mb = 50 * 1024 * 1024
        one_mb = 1 * 1024 * 1024
        try:
            conn_a_large_200 = AsyncMock()
            conn_b_exact = AsyncMock()
            resp_200_large = SimpleNamespace(status_code=200, headers={"content-length": str(fifty_mb)})
            resp_206_exact = SimpleNamespace(
                status_code=206,
                headers={
                    "content-length": str(ten_mb),
                    "content-range": f"bytes {ten_mb}-{twenty_mb - 1}/{fifty_mb}",
                },
            )

            async def fake_large_200(url, headers, proxy_url, timeout=None):
                if url == url_a:
                    return conn_a_large_200, resp_200_large
                return conn_b_exact, resp_206_exact

            with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_large_200):
                conn, used, _ = await dash_stream._failover_dash_conn(
                    [url_a, url_b],
                    {"range": f"bytes=0-{twenty_mb - 1}"},
                    "",
                    "BV1tG4y1R79c:0 video/80/7",
                    f"bytes=0-{twenty_mb - 1}",
                    ten_mb,
                    twenty_mb,
                )
            self.assertEqual(used, url_b)
            self.assertIs(conn, conn_b_exact)
            conn_a_large_200.close.assert_awaited_once()

            conn_a_small_200 = AsyncMock()
            resp_200_small = SimpleNamespace(status_code=200, headers={"content-length": str(ten_mb)})

            async def fake_small_200(url, headers, proxy_url, timeout=None):
                return conn_a_small_200, resp_200_small

            with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_small_200):
                conn, used, _ = await dash_stream._failover_dash_conn(
                    [url_a],
                    {"range": f"bytes=0-{ten_mb - 1}"},
                    "",
                    "BV1tG4y1R79c:0 video/80/7",
                    f"bytes=0-{ten_mb - 1}",
                    one_mb,
                    ten_mb,
                )
            self.assertEqual(used, url_a)
            self.assertIsInstance(conn, dash_stream._ResumedDashConn)

            conn_a_large_overlap = AsyncMock()
            conn_b_overlap_fallback = AsyncMock()
            resp_206_large_overlap = SimpleNamespace(
                status_code=206,
                headers={
                    "content-length": str(twenty_mb),
                    "content-range": f"bytes 0-{twenty_mb - 1}/{fifty_mb}",
                },
            )

            async def fake_large_overlap(url, headers, proxy_url, timeout=None):
                if url == url_a:
                    return conn_a_large_overlap, resp_206_large_overlap
                return conn_b_overlap_fallback, resp_206_exact

            with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_large_overlap):
                conn, used, _ = await dash_stream._failover_dash_conn(
                    [url_a, url_b],
                    {"range": f"bytes=0-{twenty_mb - 1}"},
                    "",
                    "BV1tG4y1R79c:0 video/80/7",
                    f"bytes=0-{twenty_mb - 1}",
                    ten_mb,
                    twenty_mb,
                )
            self.assertEqual(used, url_b)
            self.assertIs(conn, conn_b_overlap_fallback)
            await asyncio.sleep(0)
            conn_a_large_overlap.close.assert_awaited_once()
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_range_shy.clear()

    async def test_failover_dash_conn_keeps_midfile_416_in_pending_for_same_mirror_resume(self):
        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()
        url_r = "https://upos-sz-mirror416.bilivideo.com/upgcxcode/1.m4s"
        url_403 = "https://upos-sz-mirror403.bilivideo.com/upgcxcode/1.m4s"
        url_s = "https://upos-sz-mirrors.bilivideo.com/upgcxcode/1.m4s"
        resp_416 = SimpleNamespace(status_code=416, headers={"content-range": "bytes */10000"})
        resp_403 = SimpleNamespace(status_code=403, headers={})

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == url_r:
                return AsyncMock(), resp_416
            if url == url_403:
                return AsyncMock(), resp_403
            rng = headers.get("range", "bytes=100-999")
            start = int(rng.split("=")[1].split("-")[0])
            resp_206 = SimpleNamespace(
                status_code=206,
                headers={
                    "content-length": str(1000 - start),
                    "content-range": f"bytes {start}-999/10000",
                },
            )
            return AsyncMock(), resp_206

        try:
            with (
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            ):
                pending = [url_r, url_403, url_s]
                conn1, used1, _ = await dash_stream._failover_dash_conn(
                    pending,
                    {"range": "bytes=0-999"},
                    "",
                    "BV1tG4y1R79c:0 video/80/7",
                    "bytes=0-999",
                    100,
                    1000,
                )
                await conn1.close()
                self.assertEqual(used1, url_s)
                self.assertEqual(pending, [url_r])

                conn2, used2, _ = await dash_stream._failover_dash_conn(
                    pending,
                    {"range": "bytes=0-999"},
                    "",
                    "BV1tG4y1R79c:0 video/80/7",
                    "bytes=0-999",
                    500,
                    1000,
                    retry_url=url_s,
                    retry_served=400,
                    retry_budget=1,
                )
                await conn2.close()
                self.assertEqual(used2, url_s)

                with self.assertRaises(dash_stream._DashUpstreamError):
                    await dash_stream._failover_dash_conn(
                        pending,
                        {"range": "bytes=0-999"},
                        "",
                        "BV1tG4y1R79c:0 video/80/7",
                        "bytes=0-999",
                        700,
                        1000,
                        retry_url=url_s,
                        retry_served=200,
                        retry_budget=0,
                    )
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_range_shy.clear()
            dash_common._host_locked_os.clear()

    async def test_proxy_dash_preserves_initial_403_hosts_on_failover_and_resets_on_fresh_playurl(self):
        from miku.app import app

        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()

        url_a = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1.m4s?deadline=1700000001"
        url_b = "https://upos-sz-mirrorb.bilivideo.com/upgcxcode/1.m4s?deadline=1700000001"
        url_c = "https://upos-sz-mirrorc.bilivideo.com/upgcxcode/1.m4s?deadline=1700000001"
        url_a_fresh = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1.m4s?deadline=1700009999"

        attempts = []

        async def fake_failover_attempt(url, headers, proxy_url, timeout=None):
            attempts.append(url)
            if url == url_a:
                return AsyncMock(), SimpleNamespace(status_code=403, headers={})
            if url == url_b:
                return FakeCdnConnection(chunks=[b"A" * 50, OSError("cut")]), SimpleNamespace(
                    status_code=206,
                    headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
                )
            return FakeCdnConnection(chunks=[(b"A" * 50) + (b"B" * 50)]), SimpleNamespace(
                status_code=206,
                headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
            )

        try:
            with (
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
                patch.object(dash_stream, "_lookup_track", return_value={"id": 80}),
                patch.object(dash_stream, "_dash_candidate_urls", return_value=[url_a, url_b, url_c]),
                patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_failover_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
                patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                patch.object(dash_stream.playback_pool, "give", AsyncMock()),
            ):
                async with app.test_request_context(
                    "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                    headers={"Range": "bytes=0-99"},
                ):
                    resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                    body = await resp.get_data()
            self.assertEqual(body, (b"A" * 50) + (b"B" * 50))
            self.assertEqual(attempts, [url_a, url_b, url_c])

            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()
            fresh_attempts = []

            async def fake_fresh_attempt(url, headers, proxy_url, timeout=None):
                fresh_attempts.append(url)
                if url == url_a:
                    return AsyncMock(), SimpleNamespace(status_code=403, headers={})
                return FakeCdnConnection(chunks=[b"C" * 100]), SimpleNamespace(
                    status_code=206,
                    headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
                )

            with (
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
                patch.object(dash_stream, "_refresh_dash_data", AsyncMock(return_value={"dash": {}})),
                patch.object(dash_stream, "has_valid_dash_tracks", return_value=True),
                patch.object(dash_stream, "_lookup_track", return_value={"id": 80}),
                patch.object(dash_stream, "_dash_candidate_urls", side_effect=[[url_a], [url_a_fresh]]),
                patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_fresh_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
                patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                patch.object(dash_stream.playback_pool, "give", AsyncMock()),
            ):
                async with app.test_request_context(
                    "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                    headers={"Range": "bytes=0-99"},
                ):
                    resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                    body = await resp.get_data()
            self.assertEqual(body, b"C" * 100)
            self.assertEqual(fresh_attempts, [url_a, url_a_fresh])
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_range_shy.clear()
            dash_common._host_locked_os.clear()

    def test_shift_dash_range_returns_none_when_exhausted(self):
        self.assertEqual(dash_common._shift_dash_range("bytes=100-199", 50), "bytes=150-199")
        self.assertIsNone(dash_common._shift_dash_range("bytes=100-199", 100))
        self.assertIsNone(dash_common._shift_dash_range("bytes=100-199", 250))
        self.assertEqual(dash_common._shift_dash_range(None, 250), "bytes=250-")

    async def test_proxy_dash_failover_after_initial_200_resumes_from_zero_offset(self):
        from miku.app import app

        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()

        url_a = "https://upos-sz-mirrora.bilivideo.com/upgcxcode/1.m4s"
        url_b = "https://upos-sz-mirrorb.bilivideo.com/upgcxcode/1.m4s"
        seen_ranges = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            seen_ranges.append((url, headers.get("range")))
            if url == url_a:
                return FakeCdnConnection(chunks=[b"A" * 60, OSError("idle stall")]), SimpleNamespace(
                    status_code=200,
                    headers={"content-length": "100"},
                )
            return FakeCdnConnection(chunks=[b"B" * 40]), SimpleNamespace(
                status_code=206,
                headers={"content-length": "40", "content-range": "bytes 60-99/100"},
            )

        try:
            with (
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
                patch.object(dash_stream, "_lookup_track", return_value={"id": 16}),
                patch.object(dash_stream, "_dash_candidate_urls", return_value=[url_a, url_b]),
                patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
                patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                patch.object(dash_stream.playback_pool, "give", AsyncMock()),
                patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=0),
            ):
                async with app.test_request_context(
                    "/proxy/dash/BV1tG4y1R79c/0/video/16/12",
                    headers={"Range": "bytes=80-99"},
                ):
                    resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 16, 12)
                    body = await resp.get_data()

            self.assertEqual(body, (b"A" * 60) + (b"B" * 40))
            self.assertEqual(seen_ranges, [(url_a, "bytes=80-99"), (url_b, "bytes=60-")])
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_range_shy.clear()
            dash_common._host_locked_os.clear()

    async def test_proxy_dash_uses_media_proxy_direct_when_media_direct_enabled(self):
        import miku.state as shared
        from miku.app import app

        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()

        url = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s"
        seen_proxies: list[str | None] = []

        async def fake_attempt(cand_url, headers, proxy_url, timeout=None):
            seen_proxies.append(proxy_url)
            return FakeCdnConnection(chunks=[b"D" * 16]), SimpleNamespace(
                status_code=206,
                headers={"content-length": "16", "content-range": "bytes 0-15/100"},
            )

        try:
            with (
                patch.dict(
                    shared.appconf,
                    {
                        "proxy": {
                            "proxy_url": "socks5://127.0.0.1:1080",
                            "media_proxy_url": "http://media-proxy:8080",
                            "media_direct": True,
                        }
                    },
                    clear=False,
                ),
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
                patch.object(dash_stream, "_lookup_track", return_value={"id": 80}),
                patch.object(dash_stream, "_dash_candidate_urls", return_value=[url]),
                patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                patch.object(dash_stream.playback_pool, "give", AsyncMock()),
                patch.object(dash_stream, "maybe_schedule_dash_probe"),
            ):
                async with app.test_request_context(
                    "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                    headers={"Range": "bytes=0-15"},
                ):
                    resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                    body = await resp.get_data()

            self.assertEqual(body, b"D" * 16)
            self.assertEqual(seen_proxies, [None])
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_range_shy.clear()
            dash_common._host_locked_os.clear()

    async def test_fetch_dash_track_fails_over_on_404_570_302_and_marks_bad(self):
        dash_common._mirror_health.clear()
        dash_common._host_locked_os.clear()
        url_570 = "https://upos-sz-mirrorcf1ov.bilivideo.com/upgcxcode/1.m4s"
        url_404 = "https://upos-sz-mirrorcosbstar.bilivideo.com/upgcxcode/1.m4s"
        url_302 = "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/1.m4s"
        url_ok = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s"
        resp_570 = SimpleNamespace(status_code=570, headers={})
        resp_404 = SimpleNamespace(status_code=404, headers={})
        resp_302 = SimpleNamespace(status_code=302, headers={"location": "https://other.invalid/1.m4s"})
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )
        attempts = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            attempts.append(url)
            if url == url_570:
                return AsyncMock(), resp_570
            if url == url_404:
                return AsyncMock(), resp_404
            if url == url_302:
                return AsyncMock(), resp_302
            return AsyncMock(), resp_206

        try:
            with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
                conn, resp, used_url, cl, _ = await dash_stream._fetch_dash_track(
                    [url_570, url_404, url_302, url_ok],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1tG4y1R79c:0 audio/30280/0",
                )
                await conn.close()
            self.assertEqual(resp.status_code, 206)
            self.assertEqual(used_url, url_ok)
            self.assertEqual(cl, "100")
            self.assertEqual(attempts, [url_570, url_404, url_302, url_ok])
            self.assertTrue(dash_common._mirror_is_sick("upos-sz-mirrorcf1ov.bilivideo.com"))
            self.assertTrue(dash_common._mirror_is_sick("upos-sz-mirrorcosbstar.bilivideo.com"))
            self.assertTrue(dash_common._mirror_is_sick("upos-sz-mirrorhw.bilivideo.com"))
            self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirrorcosov.bilivideo.com"))
        finally:
            dash_common._mirror_health.clear()
            dash_common._host_locked_os.clear()

    async def test_proxy_dash_defers_tail_ssrf_checks_until_fallback_needed(self):
        from miku.app import app

        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()

        candidates = [f"https://mirror-{i}.bilivideo.com/upgcxcode/1.m4s" for i in range(10)]
        checked_urls: list[str] = []

        async def fake_safe(url):
            checked_urls.append(url)
            return True

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            return FakeCdnConnection(chunks=[b"Z" * 16]), SimpleNamespace(
                status_code=206,
                headers={"content-length": "16", "content-range": "bytes 0-15/100"},
            )

        try:
            with (
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
                patch.object(dash_stream, "_lookup_track", return_value={"id": 80}),
                patch.object(dash_stream, "_dash_candidate_urls", return_value=candidates),
                patch.object(dash_stream, "_is_safe_dash_url_async", side_effect=fake_safe),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                patch.object(dash_stream.playback_pool, "give", AsyncMock()),
                patch.object(dash_stream, "maybe_schedule_dash_probe"),
            ):
                async with app.test_request_context(
                    "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                    headers={"Range": "bytes=0-15"},
                ):
                    resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                    body = await resp.get_data()

            self.assertEqual(body, b"Z" * 16)
            self.assertLess(len(checked_urls), len(candidates))
            self.assertIn(candidates[0], checked_urls)
            self.assertNotIn(candidates[-1], checked_urls)
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_range_shy.clear()
            dash_common._host_locked_os.clear()

    async def test_proxy_dash_enforces_ssrf_lazily_on_tail_fallback(self):
        from miku.app import app

        dash_common._mirror_health.clear()
        dash_common._mirror_range_shy.clear()
        dash_common._host_locked_os.clear()

        candidates = [f"https://mirror-{i}.bilivideo.com/upgcxcode/1.m4s" for i in range(8)]
        unsafe_tail = candidates[6]
        safe_tail = candidates[7]
        attempted_urls: list[str] = []

        async def fake_safe(url):
            return url != unsafe_tail

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            attempted_urls.append(url)
            if url == safe_tail:
                return FakeCdnConnection(chunks=[b"T" * 16]), SimpleNamespace(
                    status_code=206,
                    headers={"content-length": "16", "content-range": "bytes 0-15/100"},
                )
            return AsyncMock(), SimpleNamespace(status_code=404, headers={})

        try:
            with (
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
                patch.object(dash_stream, "_lookup_track", return_value={"id": 80}),
                patch.object(dash_stream, "_dash_candidate_urls", return_value=candidates),
                patch.object(dash_stream, "_is_safe_dash_url_async", side_effect=fake_safe),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                patch.object(dash_stream.playback_pool, "give", AsyncMock()),
                patch.object(dash_stream, "maybe_schedule_dash_probe"),
            ):
                async with app.test_request_context(
                    "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                    headers={"Range": "bytes=0-15"},
                ):
                    resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                    body = await resp.get_data()

            self.assertEqual(body, b"T" * 16)
            self.assertNotIn(unsafe_tail, attempted_urls)
            self.assertIn(safe_tail, attempted_urls)
        finally:
            dash_common._mirror_health.clear()
            dash_common._mirror_range_shy.clear()
            dash_common._host_locked_os.clear()

    def test_default_dash_presets_exclude_broken_cf1ov_bstar_and_302kodo(self):
        import miku.media.proxy as proxy

        broken = {
            "upos-sz-mirrorcf1ov.bilivideo.com",
            "upos-sz-mirroralibstar1.bilivideo.com",
            "upos-sz-mirrorcosbstar.bilivideo.com",
            "upos-sz-mirrorhw.bilivideo.com",
            "upos-sz-302kodo.bilivideo.com",
        }
        for region, (t1, t2) in dash_common._DASH_CDN_PRESETS.items():
            for host in broken:
                self.assertNotIn(host, t1, f"{host} should not be in tier1 for {region}")
                self.assertNotIn(host, t2, f"{host} should not be in tier2 for {region}")
        for redirect_host in ("upos-sz-mirrorhw.bilivideo.com", "upos-sz-302kodo.bilivideo.com"):
            self.assertNotIn(redirect_host, dash_common._MAINLAND_DASH_CDNS)
            self.assertNotIn(redirect_host, proxy._PROGRESSIVE_MIRROR_HOSTS)
        self.assertEqual(dash_common._dash_host_pool("upos-sz-mirrorhw.bilivideo.com"), "hw-general")
        self.assertEqual(dash_common._dash_host_pool("upos-sz-302kodo.bilivideo.com"), "qiniu-kodo")


class PlayurlExpiryParsing(unittest.TestCase):
    def test_decimal_expiry_params(self):
        for param, expected in (
            ("expires", 1800000100),
            ("um_deadline", 1800000200),
            ("deadline", 1800000300),
        ):
            url = f"https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?{param}={expected}"
            self.assertEqual(dash_fetch._playurl_url_expiry(url), expected)

    def test_hex_wstime_and_txtime_variants(self):
        cases = (
            ("wsTime", "69a1b2c3", 0x69A1B2C3),
            ("wsTime", "69A1B2C3", 0x69A1B2C3),
            ("wsTime", "0x69a1b2c3", 0x69A1B2C3),
            ("wsTime", "%2069a1b2c3%20", 0x69A1B2C3),
            ("wsTime", "69999999", 0x69999999),
            ("txTime", "69f00d12", 0x69F00D12),
            ("txTime", "69F00D12", 0x69F00D12),
            ("txTime", "0x69f00d12", 0x69F00D12),
            ("txTime", "69999999", 0x69999999),
        )
        for param, raw, expected in cases:
            url = f"https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?{param}={raw}"
            self.assertEqual(dash_fetch._playurl_url_expiry(url), expected, f"{param}={raw}")

    def test_priority_order_and_invalid_fallthrough(self):
        base = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s"
        self.assertEqual(
            dash_fetch._playurl_url_expiry(f"{base}?expires=1800000100&wsTime=69a1b2c3&txTime=69f00d12"),
            1800000100,
        )
        self.assertEqual(
            dash_fetch._playurl_url_expiry(f"{base}?wsTime=69a1b2c3&txTime=69f00d12&deadline=1800000300"),
            0x69A1B2C3,
        )
        self.assertEqual(
            dash_fetch._playurl_url_expiry(f"{base}?wsTime=not-hex&deadline=1800000300"),
            1800000300,
        )
        self.assertEqual(
            dash_fetch._playurl_url_expiry(f"{base}?wsTime=0&txTime=-10&um_deadline=1800000200"),
            1800000200,
        )

    def test_malformed_non_positive_and_missing_return_none(self):
        base = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s"
        for url in (
            None,
            "",
            base,
            f"{base}?wsTime=xyz",
            f"{base}?txTime=0",
            f"{base}?wsTime=-69a1b2c3",
            f"{base}?expires=69a1b2c3",
            f"{base}?deadline=0",
            f"{base}?um_deadline=-1",
        ):
            self.assertIsNone(dash_fetch._playurl_url_expiry(url), f"expected None for {url!r}")

    def test_dash_data_urls_stale_with_hex_and_decimal_timestamps(self):
        now = 0x69999000
        fresh_digit_hex = {
            "dash": {
                "video": [{"base_url": "https://upos-sz-mirrorcosov.bilivideo.com/v.m4s?wsTime=69999999"}],
                "audio": [{"base_url": "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s?txTime=69a1b2c3"}],
            }
        }
        expired_hex = {
            "dash": {
                "video": [{"base_url": "https://upos-sz-mirrorcosov.bilivideo.com/v.m4s?wsTime=69998f00"}],
                "audio": [{"base_url": "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s?txTime=69a1b2c3"}],
            }
        }
        expired_decimal = {
            "dash": {
                "video": [{"base_url": f"https://upos-sz-mirrorcosov.bilivideo.com/v.m4s?expires={now + 30}"}],
            }
        }
        unknown_scheme = {
            "dash": {
                "video": [{"base_url": "https://upos-sz-mirrorcosov.bilivideo.com/v.m4s?wsTime=nothex"}],
            }
        }
        with patch.object(dash_fetch.time, "time", return_value=float(now)):
            self.assertFalse(dash_fetch._compile_dash_entry(fresh_digit_hex).is_stale())
            self.assertTrue(dash_fetch._compile_dash_entry(expired_hex).is_stale())
            self.assertTrue(dash_fetch._compile_dash_entry(expired_decimal).is_stale())
            self.assertFalse(dash_fetch._compile_dash_entry(unknown_scheme).is_stale())

    async def test_fetch_dash_track_rejects_non_media_content_type_and_fails_over(self):
        dash_common._mirror_health.clear()
        url_html = "https://upos-sz-mirrorhtml.bilivideo.com/upgcxcode/1.m4s"
        url_ok = "https://upos-sz-mirrorok.bilivideo.com/upgcxcode/1.m4s"
        html_resp = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "text/html; charset=utf-8",
                "content-length": "100",
                "content-range": "bytes 0-99/1000",
            },
        )
        json_resp = SimpleNamespace(
            status_code=200,
            headers={"Content-Type": "application/json", "content-length": "50"},
        )
        ok_resp = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "video/mp4",
                "content-length": "100",
                "content-range": "bytes 0-99/1000",
            },
        )
        self.assertFalse(dash_stream._is_usable_dash_response(html_resp, {"range": "bytes=0-99"}))
        self.assertFalse(dash_stream._is_usable_dash_response(json_resp, {"range": "bytes=0-99"}))
        self.assertTrue(dash_stream._is_usable_dash_response(ok_resp, {"range": "bytes=0-99"}))

        conn_html = AsyncMock()
        conn_ok = AsyncMock()

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == url_html:
                return conn_html, html_resp
            return conn_ok, ok_resp

        try:
            with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
                conn, resp, used, cl, cr = await dash_stream._fetch_dash_track(
                    [url_html, url_ok],
                    {"range": "bytes=0-99"},
                    "",
                    "BV1JThqzwEGq:0 video/80/7",
                )
            self.assertIs(conn, conn_ok)
            self.assertEqual(used, url_ok)
            self.assertEqual(resp.status_code, 206)
            self.assertEqual(cl, "100")
            self.assertEqual(cr, "bytes 0-99/1000")
            conn_html.close.assert_awaited_once()
        finally:
            dash_common._mirror_health.clear()

    async def test_warmup_rejects_html_payload_and_non_media_content_type(self):
        from miku.dash import warmup as dash_warmup

        html_body = b"<!doctype html><html><body>blocked</body></html>"
        track_key = ("BV1JThqzwEGq", 0, "video", 80, 7)
        track = {"base_url": "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s"}

        resp_octet = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "application/octet-stream",
                "content-length": str(len(html_body)),
                "content-range": f"bytes 0-{len(html_body) - 1}/1000",
            },
        )
        with (
            patch.object(
                dash_stream,
                "_filter_eager_safe_dash_urls",
                AsyncMock(return_value=([track["base_url"]], {track["base_url"]})),
            ),
            patch.object(dash_warmup, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(
                dash_stream,
                "_fetch_dash_track",
                AsyncMock(
                    return_value=(
                        FakeCdnConnection(chunks=[html_body]),
                        resp_octet,
                        track["base_url"],
                        str(len(html_body)),
                        f"bytes 0-{len(html_body) - 1}/1000",
                    )
                ),
            ),
        ):
            res = await dash_warmup._fetch_range_into_cache(track_key, track, 0, len(html_body) - 1)
        self.assertIsNone(res)
        self.assertIsNone(dash_warmup.dash_warmup_cache.get(track_key, 0, len(html_body) - 1))

    async def test_proxy_dash_non_206_sets_no_store_cache_control(self):
        url_a = "https://upos-sz-mirror200cc.bilivideo.com/upgcxcode/1.m4s"

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            return FakeCdnConnection(chunks=[b"M" * 100]), SimpleNamespace(
                status_code=200, headers={"content-length": "100"}
            )

        try:
            with (
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
                patch.object(dash_stream, "_lookup_track", return_value={"id": 80}),
                patch.object(dash_stream, "_dash_candidate_urls", return_value=[url_a]),
                patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                patch.object(dash_stream.playback_pool, "give", AsyncMock()),
                patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=False),
            ):
                async with app.test_request_context(
                    "/proxy/dash/BV1JThqzwEGq/0/video/80/7",
                    headers={"Range": "bytes=0-99"},
                ):
                    resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1JThqzwEGq", 0, "video", 80, 7)
                    await resp.get_data()
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        finally:
            dash_common._mirror_health.clear()

    def test_generate_vod_mpd_guards_non_dict_dash_and_coerces_bandwidth(self):
        from xml.etree import ElementTree as ET

        self.assertIsNone(dash_mpd.generate_vod_mpd("BV17x411w7KC", 0, {"dash": "not-a-dict"}))
        self.assertIsNone(dash_mpd.generate_vod_mpd("BV17x411w7KC", 0, {"dash": ["not-a-dict"]}))

        dash_data = {
            "dash": {
                "duration": 60,
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "codecs": "avc1.64001F",
                        "bandwidth": "invalid",
                        "width": 1920,
                        "height": 1080,
                        "base_url": "https://a.bilivideo.com/avc.m4s",
                        "SegmentBase": {"Initialization": "0-100", "indexRange": "101-500"},
                    }
                ],
                "audio": [
                    {
                        "id": 30216,
                        "codecid": 0,
                        "codecs": "mp4a.40.2",
                        "bandwidth": "not-a-number",
                        "base_url": "https://a.bilivideo.com/a1.m4s",
                        "SegmentBase": {"Initialization": "0-100", "indexRange": "101-500"},
                    },
                    {
                        "id": 30280,
                        "codecid": 0,
                        "codecs": "mp4a.40.2",
                        "bandwidth": "192000",
                        "base_url": "https://a.bilivideo.com/a2.m4s",
                        "SegmentBase": {"Initialization": "0-100", "indexRange": "101-500"},
                    },
                ],
            }
        }
        xml_str = dash_mpd.generate_vod_mpd("BV17x411w7KC", 0, dash_data)
        self.assertIsNotNone(xml_str)
        ns = {"mpd": "urn:mpeg:dash:schema:mpd:2011"}
        root = ET.fromstring(xml_str)
        video_rep = root.find(".//mpd:AdaptationSet[@contentType='video']/mpd:Representation", ns)
        self.assertEqual(video_rep.attrib["bandwidth"], "0")
        audio_reps = root.findall(".//mpd:AdaptationSet[@contentType='audio']/mpd:Representation", ns)
        self.assertEqual([r.attrib["id"] for r in audio_reps], ["audio_30280_0", "audio_30216_0"])
        self.assertEqual([r.attrib["bandwidth"] for r in audio_reps], ["192000", "0"])


class DashIfRangeAndOversized200Tests(unittest.IsolatedAsyncioTestCase):
    def test_is_usable_dash_response_rejects_oversized_200_for_range_request(self):
        oversized = SimpleNamespace(
            status_code=200,
            headers={"content-length": str(dash_common.DASH_MAX_FRAGMENT_BYTES + 1), "content-type": "video/mp4"},
        )
        small = SimpleNamespace(
            status_code=200,
            headers={"content-length": "1024", "content-type": "video/mp4"},
        )
        req_headers = {"range": "bytes=0-1023"}
        self.assertFalse(dash_stream._is_usable_dash_response(oversized, req_headers, allow_earlier_start=False))
        self.assertTrue(dash_stream._is_usable_dash_response(oversized, req_headers, allow_earlier_start=True))
        self.assertTrue(dash_stream._is_usable_dash_response(small, req_headers, allow_earlier_start=False))

    async def test_fetch_dash_track_rejects_oversized_200_and_fails_over(self):
        dash_common._mirror_health.clear()
        url_bad = "https://upos-sz-mirrorbad.bilivideo.com/upgcxcode/seg.m4s"
        url_good = "https://upos-sz-mirrorgood.bilivideo.com/upgcxcode/seg.m4s"
        conn_bad = AsyncMock()
        conn_good = AsyncMock()
        resp_oversized = SimpleNamespace(
            status_code=200,
            headers={"content-length": str(dash_common.DASH_MAX_FRAGMENT_BYTES + 1024), "content-type": "video/mp4"},
        )
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "1024", "content-range": "bytes 0-1023/10000", "content-type": "video/mp4"},
        )

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == url_bad:
                return conn_bad, resp_oversized
            return conn_good, resp_206

        failed = set()
        with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
            conn, rh, used, cl, cr = await dash_stream._fetch_dash_track(
                [url_bad, url_good],
                {"range": "bytes=0-1023"},
                "",
                "BV17x411w7KC:0 video/80/7",
                failed_urls=failed,
            )

        self.assertIs(conn, conn_good)
        self.assertEqual(used, url_good)
        self.assertEqual(rh.status_code, 206)
        self.assertEqual(cl, "1024")
        self.assertEqual(cr, "bytes 0-1023/10000")
        conn_bad.close.assert_awaited_once()
        self.assertIn(url_bad, failed)

    async def test_failover_dash_conn_copies_headers_and_strips_conditionals_after_yield(self):
        dash_common._mirror_health.clear()
        url_next = "https://upos-sz-mirrornext.bilivideo.com/upgcxcode/seg.m4s"
        captured_headers = {}

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            captured_headers.update(headers)
            return AsyncMock(), SimpleNamespace(
                status_code=206,
                headers={"content-length": "900", "content-range": "bytes 100-999/10000"},
            )

        caller_headers = {
            "range": "bytes=0-999",
            "if-range": '"etag-1"',
            "if-modified-since": "Wed, 21 Oct 2015 07:28:00 GMT",
            "if-none-match": '"etag-1"',
        }
        with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
            conn, used, _ = await dash_stream._failover_dash_conn(
                [url_next],
                caller_headers,
                "",
                "BV17x411w7KC:0 video/80/7",
                "bytes=0-999",
                100,
                1000,
            )
            await conn.close()

        self.assertEqual(used, url_next)
        self.assertNotIn("if-range", captured_headers)
        self.assertNotIn("if-modified-since", captured_headers)
        self.assertNotIn("if-none-match", captured_headers)
        self.assertEqual(caller_headers["if-range"], '"etag-1"')
        self.assertEqual(caller_headers["range"], "bytes=0-999")

    async def test_proxy_dash_strips_if_range_and_omits_etag_last_modified(self):
        from miku.app import app

        captured_upstream_headers = {}
        fake_conn = AsyncMock()

        async def _chunks():
            yield b"0" * 1024

        fake_conn.iter_chunks = _chunks
        resp_headers = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "video/mp4",
                "content-length": "1024",
                "content-range": "bytes 0-1023/10000",
                "etag": '"mirror-etag"',
                "last-modified": "Wed, 21 Oct 2015 07:28:00 GMT",
            },
        )

        async def fake_fetch_track(urls, headers, *args, **kwargs):
            captured_upstream_headers.update(headers)
            return fake_conn, resp_headers, urls[0], "1024", "bytes 0-1023/10000"

        track = {
            "id": 80,
            "codecid": 7,
            "base_url": "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/seg.m4s",
            "SegmentBase": {"indexRange": "0-100"},
        }
        dash_data = {"dash": {"video": [track], "audio": []}}

        with (
            patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(dash_stream, "_dash_mem_get_entry_for_data", return_value=None),
            patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=False),
            patch.object(
                dash_stream,
                "_filter_eager_safe_dash_urls",
                AsyncMock(side_effect=lambda urls, **kw: (urls, set(urls))),
            ),
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={"user-agent": "Chrome"})),
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch_track),
            patch.object(dash_stream, "maybe_schedule_dash_probe"),
            patch.object(dash_stream, "schedule_next_segment_prefetch"),
        ):
            async with app.test_request_context(
                "/proxy/dash/BV17x411w7KC/0/video/80/7",
                headers={"Range": "bytes=0-1023", "If-Range": '"stale-etag"'},
            ):
                resp = await dash_stream._proxy_dash_impl("BV17x411w7KC", 0, "video", 80, 7)
                body = await resp.get_data()

        self.assertEqual(resp.status_code, 206)
        self.assertEqual(len(body), 1024)
        self.assertNotIn("if-range", captured_upstream_headers)
        self.assertNotIn("ETag", resp.headers)
        self.assertNotIn("Last-Modified", resp.headers)

    def test_extract_dash_track_urls_and_resolve_seed_helpers(self):
        mcdn = "https://1-2-3-4.mcdn.bilivideo.cn:4483/upgcxcode/seg.m4s?os=mcdn"
        cosov = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/seg.m4s?os=upos"
        aliov = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/seg.m4s?os=upos"

        primary, backups = dash_stream._extract_dash_track_urls({"baseUrl": mcdn, "backupUrl": cosov})
        self.assertEqual(primary, mcdn)
        self.assertEqual(backups, [cosov])

        primary_bad, backups_bad = dash_stream._extract_dash_track_urls({"base_url": "", "backup_url": 123})
        self.assertIsNone(primary_bad)
        self.assertEqual(backups_bad, [])

        track = {"base_url": mcdn, "backup_url": [cosov, aliov, ""]}
        self.assertEqual(dash_stream._dash_upstream_urls(track), frozenset({mcdn, cosov, aliov}))

        raw_urls, seed = dash_stream._resolve_dash_raw_urls_and_seed(track)
        self.assertEqual(seed, cosov)
        self.assertIn(mcdn, raw_urls)
        self.assertIn(cosov, raw_urls)
        self.assertEqual(dash_stream._find_track_host_lock_key(track), dash_common._host_lock_key(cosov))
        self.assertEqual(dash_stream._find_track_host_lock_key({"base_url": mcdn}), "")

    def test_dash_candidate_urls_hoists_cdn_tiers_and_is_tier2_accepts_prefetched_hosts(self):
        track = {
            "base_url": "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/1/2/3.m4s",
            "backup_url": [
                "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1/2/3.m4s",
                "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/1/2/3.m4s",
            ],
        }
        stream_calls = 0
        orig_tiers = dash_common._get_dash_cdn_tiers

        def counting_tiers():
            nonlocal stream_calls
            stream_calls += 1
            return orig_tiers()

        with patch.object(dash_stream, "_get_dash_cdn_tiers", side_effect=counting_tiers):
            urls = dash_stream._dash_candidate_urls(track)

        self.assertTrue(urls)
        self.assertEqual(stream_calls, 1)

        with patch.object(
            dash_common,
            "_get_dash_cdn_tiers",
            side_effect=AssertionError("should not call _get_dash_cdn_tiers when tier2_hosts is supplied"),
        ):
            self.assertTrue(
                dash_common._is_tier2_dash_url(
                    "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/1/2/3.m4s",
                    tier2_hosts=("cn-hk-eq-01-03.bilivideo.com",),
                )
            )
            self.assertFalse(
                dash_common._is_tier2_dash_url(
                    "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1/2/3.m4s",
                    tier2_hosts=("cn-hk-eq-01-03.bilivideo.com",),
                )
            )

    async def test_warmup_fetch_range_reuses_compiled_dash_entry_candidate_plan(self):
        import miku.dash.fetch as dash_fetch
        import miku.dash.warmup as dash_warmup

        track = {
            "id": 80,
            "codecid": 7,
            "base_url": "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1/2/3.m4s",
            "SegmentBase": {"Initialization": "0-100", "indexRange": "101-500"},
        }
        dash_data = {"dash": {"video": [track], "audio": []}}
        track_key = ("BV17x411w7KC", 0, "video", 80, 7)
        cache_key = dash_fetch._dash_cache_key("BV17x411w7KC", 0)
        compiled = dash_fetch._CompiledDashEntry(
            data=dash_data,
            min_expiry=0.0,
            tracks_by_exact={("video", "80", "7"): track},
            tracks_by_id={("video", "80"): [track]},
        )
        plan = dash_stream._StaticCandidatePlan(
            config_key=dash_common._get_dash_cdn_config_snapshot(),
            host_lock_key="",
            host_locked=False,
            upstream_urls=frozenset({track["base_url"]}),
            candidate_pairs=((track["base_url"], "upos-sz-mirrorcosov.bilivideo.com"),),
            url_hosts={track["base_url"]: "upos-sz-mirrorcosov.bilivideo.com"},
        )
        compiled.candidate_plans[("video", "80", "7")] = plan

        class FakeConn:
            async def iter_chunks(self):
                yield b"abcd"

            async def close(self):
                pass

        resp_hdr = SimpleNamespace(status_code=206, headers={"content-range": "bytes 0-3/100"})
        with (
            patch.dict(dash_fetch._dash_mem._entries, {cache_key: (time.monotonic(), compiled)}, clear=False),
            patch.object(
                dash_stream,
                "_get_or_build_candidate_plan",
                wraps=dash_stream._get_or_build_candidate_plan,
            ) as plan_spy,
            patch.object(
                dash_stream,
                "_filter_eager_safe_dash_urls",
                AsyncMock(side_effect=lambda urls, **kw: (urls, set(urls))),
            ),
            patch.object(dash_warmup, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(
                dash_stream,
                "_fetch_dash_track",
                AsyncMock(return_value=(FakeConn(), resp_hdr, track["base_url"], "4", "bytes 0-3/100")),
            ),
        ):
            result = await dash_warmup._fetch_range_into_cache(track_key, track, 0, 3)

        self.assertEqual(result, b"abcd")
        plan_spy.assert_called_once()

    async def test_segmented_download_enforces_salvage_discard_cap_and_none_stamp_refresh(self):
        import tempfile

        from miku.dash import common as dash_common
        from miku.dash import download_track as dash_dl
        from miku.dash import fetch as dash_fetch
        from miku.dash import stream as dash_stream

        cap = dash_stream._DASH_SALVAGE_MAX_DISCARD_BYTES
        seg_size = 1024
        want_offset = cap + 512
        total_size = want_offset + seg_size

        class _FakeRespHdr:
            def __init__(self, status_code, headers):
                self.status_code = status_code
                self.headers = headers

        class _FakeSegConn:
            def __init__(self, payload: bytes):
                self.payload = payload
                self.closed = False
                self.connected = False

            async def next_request(self, *args, **kwargs):
                raise OSError("no keepalive")

            async def iter_chunks(self):
                if self.payload:
                    yield self.payload

            async def close(self):
                self.closed = True

        # 1. Off-offset 206 and full-body 200 exceeding _DASH_SALVAGE_MAX_DISCARD_BYTES are rejected,
        # bad mirror is noted, and next mirror succeeds.
        m_bad_206 = "https://upos-sz-mirrorbad206.bilivideo.com/track.m4s"
        m_bad_200 = "https://upos-sz-mirrorbad200.bilivideo.com/track.m4s"
        m_good = "https://upos-sz-mirrorgood.bilivideo.com/track.m4s"
        bad_hosts: list[str] = []
        failover_calls = 0

        async def fake_failover(pending, seg_headers, *args, **kwargs):
            nonlocal failover_calls
            failover_calls += 1
            if failover_calls == 1:
                # First segment starts at 0: succeed cleanly so next segment wants offset > cap
                return (
                    _FakeSegConn(b"A" * want_offset),
                    m_good,
                    _FakeRespHdr(
                        206,
                        {
                            "content-range": f"bytes 0-{want_offset - 1}/{total_size}",
                            "content-length": str(want_offset),
                        },
                    ),
                )
            if failover_calls == 2:
                # Off-offset 206 with skip = want_offset - 0 > cap
                return (
                    _FakeSegConn(b"X" * 16),
                    m_bad_206,
                    _FakeRespHdr(
                        206,
                        {
                            "content-range": f"bytes 0-{total_size - 1}/{total_size}",
                            "content-length": str(total_size),
                        },
                    ),
                )
            if failover_calls == 3:
                # Full-body 200 with want > cap
                return (
                    _FakeSegConn(b"Y" * 16),
                    m_bad_200,
                    _FakeRespHdr(200, {"content-length": str(total_size)}),
                )
            return (
                _FakeSegConn(b"B" * seg_size),
                m_good,
                _FakeRespHdr(
                    206,
                    {
                        "content-range": f"bytes {want_offset}-{total_size - 1}/{total_size}",
                        "content-length": str(seg_size),
                    },
                ),
            )

        with (
            tempfile.NamedTemporaryFile() as tmp,
            patch.object(dash_dl, "_DOWNLOAD_SEGMENT_SIZE", want_offset),
            patch.object(dash_dl, "_pace_delay", return_value=0.0),
            patch.object(dash_dl, "_failover_dash_conn", side_effect=fake_failover),
            patch.object(dash_dl, "_note_mirror_bad", side_effect=lambda h: bad_hosts.append(h)),
            patch.object(dash_dl, "_note_mirror_ok"),
        ):
            written = await dash_dl._download_track_segmented(
                [m_bad_206, m_bad_200, m_good],
                {},
                None,
                tmp.name,
                total_size,
                "test-cap",
            )
            self.assertEqual(written, total_size)
        self.assertIn("upos-sz-mirrorbad206.bilivideo.com", bad_hosts)
        self.assertIn("upos-sz-mirrorbad200.bilivideo.com", bad_hosts)

        # 2. Refresh stamp guard accepts new URLs when both stamps are None and URLs changed,
        # and declines when both stamps are None and URLs are unchanged.
        url_old = "https://upos-sz-mirror1.bilivideo.com/old_no_stamp.m4s"
        url_new = "https://upos-sz-mirror2.bilivideo.com/new_no_stamp.m4s"
        self.assertIsNone(dash_fetch._playurl_url_expiry(url_old))
        self.assertIsNone(dash_fetch._playurl_url_expiry(url_new))

        refresh_attempts = 0
        failover_urls: list[list[str]] = []

        async def fake_failover_refresh(pending, seg_headers, *args, **kwargs):
            failover_urls.append(list(pending))
            if pending[0] == url_old:
                raise dash_stream._DashUpstreamError("403", forbidden=True)
            return (
                _FakeSegConn(b"Z" * 128),
                url_new,
                _FakeRespHdr(206, {"content-range": "bytes 0-127/128", "content-length": "128"}),
            )

        async def fake_refresh_cb():
            nonlocal refresh_attempts
            refresh_attempts += 1
            return [url_new]

        with (
            tempfile.NamedTemporaryFile() as tmp2,
            patch.object(dash_dl, "_failover_dash_conn", side_effect=fake_failover_refresh),
            patch.object(dash_dl, "_note_mirror_ok"),
        ):
            written2 = await dash_dl._download_track_segmented(
                [url_old],
                {},
                None,
                tmp2.name,
                128,
                "test-none-refresh",
                refresh_cb=fake_refresh_cb,
                max_refreshes=1,
            )
        self.assertEqual(written2, 128)
        self.assertEqual(refresh_attempts, 1)
        self.assertEqual(failover_urls, [[url_old], [url_new]])

        # 3. Dolby/FLAC list audio expiry is included in compiled entry min_expiry
        now = int(dash_common.time.time())
        compiled = dash_fetch._compile_dash_entry(
            {
                "dash": {
                    "video": [{"id": 80, "codecid": 7, "base_url": f"https://cdn.example/v.m4s?expires={now + 3600}"}],
                    "audio": [
                        {"id": 30280, "codecid": 0, "base_url": f"https://cdn.example/a.m4s?expires={now + 3600}"}
                    ],
                    "flac": {
                        "audio": [
                            {"id": 30251, "codecid": 0, "base_url": f"https://cdn.example/f.m4s?expires={now - 5}"}
                        ]
                    },
                }
            }
        )
        self.assertEqual(compiled.min_expiry, now - 5)
        self.assertTrue(compiled.is_stale())

    async def test_segmented_download_rejected_responses_drain_pending_and_backoff(self):
        import asyncio
        import tempfile

        import miku.dash.download_track as dash_dl

        want_offset = dash_stream._DASH_SALVAGE_MAX_DISCARD_BYTES + 1024
        total_size = want_offset + 64
        m1 = "https://upos-sz-mirrorr1.bilivideo.com/seg.m4s"
        m2 = "https://upos-sz-mirrorr2.bilivideo.com/seg.m4s"

        class _FakeRespHdr:
            def __init__(self, status_code, headers):
                self.status_code = status_code
                self.headers = headers

        class _FakeSegConn:
            def __init__(self, body=b""):
                self._body = body
                self.closed = False

            async def next_request(self, headers):
                raise OSError("no keepalive")

            async def iter_chunks(self):
                if self._body:
                    yield self._body

            async def close(self):
                self.closed = True

        # 1. All mirrors returning HTTP 200 on segment 1 exhaust pending once, call _await_track_retry, and cancel cleanly
        cancel_ev = asyncio.Event()
        seen_pending: list[list[str]] = []
        retry_calls: list[int] = []

        async def fake_failover_all_200(pending, seg_headers, *args, **kwargs):
            seen_pending.append(list(pending))
            used = pending[0]
            if seg_headers.get("range", "").startswith("bytes=0-"):
                return (
                    _FakeSegConn(b"A" * want_offset),
                    used,
                    _FakeRespHdr(
                        206,
                        {
                            "content-range": f"bytes 0-{want_offset - 1}/{total_size}",
                            "content-length": str(want_offset),
                        },
                    ),
                )
            return _FakeSegConn(), used, _FakeRespHdr(200, {"content-length": str(total_size)})

        async def fake_retry_cancel(attempt, cancel_event, note_cb, exc, label=""):
            retry_calls.append(attempt)
            cancel_ev.set()
            return "cancelled"

        with (
            tempfile.NamedTemporaryFile() as tmp,
            patch.object(dash_dl, "_DOWNLOAD_SEGMENT_SIZE", want_offset),
            patch.object(dash_dl, "_pace_delay", return_value=0.0),
            patch.object(dash_dl, "_failover_dash_conn", side_effect=fake_failover_all_200),
            patch.object(dash_dl, "_await_track_retry", side_effect=fake_retry_cancel),
            patch.object(dash_dl, "_note_mirror_bad"),
            patch.object(dash_dl, "_note_mirror_ok"),
        ):
            res = await dash_dl._download_track_segmented(
                [m1, m2],
                {},
                None,
                tmp.name,
                total_size,
                "test-all-200",
                cancel_event=cancel_ev,
            )
        self.assertEqual(res, dash_dl._DOWNLOAD_CANCELLED)
        self.assertEqual(retry_calls, [0])
        # Segment 0 (1 call) + segment 1 sweep (2 mirrors: first 2, then 1 remaining)
        self.assertEqual(len(seen_pending), 3)
        self.assertEqual(len(seen_pending[1]), 2)
        self.assertEqual(len(seen_pending[2]), 1)

        # 2. All mirrors returning oversized 206 overlap increment seg_attempt across sweeps
        retry_attempts: list[int] = []

        async def fake_failover_oversized_206(pending, seg_headers, *args, **kwargs):
            used = pending[0]
            if seg_headers.get("range", "").startswith("bytes=0-"):
                return (
                    _FakeSegConn(b"A" * want_offset),
                    used,
                    _FakeRespHdr(
                        206,
                        {
                            "content-range": f"bytes 0-{want_offset - 1}/{total_size}",
                            "content-length": str(want_offset),
                        },
                    ),
                )
            return (
                _FakeSegConn(),
                used,
                _FakeRespHdr(206, {"content-range": f"bytes 0-{total_size - 1}/{total_size}"}),
            )

        async def fake_retry_twice(attempt, cancel_event, note_cb, exc, label=""):
            retry_attempts.append(attempt)
            return "retry" if attempt < 1 else "abort"

        with (
            tempfile.NamedTemporaryFile() as tmp2,
            patch.object(dash_dl, "_DOWNLOAD_SEGMENT_SIZE", want_offset),
            patch.object(dash_dl, "_pace_delay", return_value=0.0),
            patch.object(dash_dl, "_failover_dash_conn", side_effect=fake_failover_oversized_206),
            patch.object(dash_dl, "_await_track_retry", side_effect=fake_retry_twice),
            patch.object(dash_dl, "_note_mirror_bad"),
            patch.object(dash_dl, "_note_mirror_ok"),
        ):
            res2 = await dash_dl._download_track_segmented([m1, m2], {}, None, tmp2.name, total_size, "test-206-loop")
        self.assertEqual(res2, -1)
        self.assertEqual(retry_attempts, [0, 1])

        # 3. Missing exact Content-Length, offset mismatch, and non-200/206 status also drain pending and backoff
        for case_name, bad_hdr in (
            ("missing_cl", _FakeRespHdr(206, {"content-range": "bytes 0-63/64"})),
            ("offset_mismatch", _FakeRespHdr(206, {"content-range": "bytes 10-63/64", "content-length": "54"})),
            ("unexpected_status", _FakeRespHdr(204, {})),
        ):
            with self.subTest(case=case_name):
                case_retries: list[int] = []
                case_pending: list[list[str]] = []

                async def fake_failover_case(
                    pending, seg_headers, *args, _hdr=bad_hdr, _pending=case_pending, **kwargs
                ):
                    _pending.append(list(pending))
                    return _FakeSegConn(), pending[0], _hdr

                async def fake_retry_abort(attempt, cancel_event, note_cb, exc, label="", _retries=case_retries):
                    _retries.append(attempt)
                    return "abort"

                with (
                    tempfile.NamedTemporaryFile() as tmp3,
                    patch.object(dash_dl, "_failover_dash_conn", side_effect=fake_failover_case),
                    patch.object(dash_dl, "_await_track_retry", side_effect=fake_retry_abort),
                    patch.object(dash_dl, "_note_mirror_bad"),
                ):
                    res3 = await dash_dl._download_track_segmented(
                        [m1, m2], {}, None, tmp3.name, 64, f"test-{case_name}"
                    )
                self.assertEqual(res3, -1)
                self.assertEqual(case_retries, [0])
                self.assertEqual([len(p) for p in case_pending], [2, 1])

    async def test_extract_download_options_handles_malformed_dash_fields(self):
        import miku.dash.download_track as dash_dl

        self.assertEqual(dash_dl._safe_int(float("inf"), default=7), 7)
        self.assertEqual(dash_dl._safe_int(float("-inf"), default=7), 7)

        malformed = {
            "support_formats": 123,
            "dash": {
                "duration": 60,
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v1.m4s",
                        "bandwidth": 1000000,
                        "width": 1920,
                        "height": 1080,
                        "frameRate": "inf",
                        "codecs": "avc1.640028",
                    },
                    {
                        "id": 64,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v2.m4s",
                        "bandwidth": 500000,
                        "width": 1280,
                        "height": 720,
                        "frameRate": "nan",
                        "codecs": "avc1.64001f",
                    },
                    {
                        "id": 32,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v3.m4s",
                        "bandwidth": 300000,
                        "width": 0,
                        "height": 0,
                        "frameRate": "-30",
                        "codecs": "avc1.64001e",
                    },
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a1.m4s",
                        "bandwidth": 192000,
                        "codecs": "mp4a.40.2",
                    }
                ],
                "dolby": "not-a-dict",
                "flac": 42,
            },
        }
        opts = dash_dl.extract_download_options(malformed)
        self.assertEqual(len(opts["videos"]), 3)
        self.assertTrue(all(v["fps"] == 0 for v in opts["videos"]))
        qn32 = next(v for v in opts["videos"] if v["id"] == 32)
        self.assertEqual(qn32["description"], "qn 32")
        self.assertEqual(len(opts["audios"]), 1)

    async def test_download_track_segmented_tolerates_zero_elapsed_time(self):
        import miku.dash.download_track as dash_dl

        class _FakeRespHdr:
            def __init__(self, status_code, headers):
                self.status_code = status_code
                self.headers = headers

        class _FakeSegConn:
            def __init__(self, payload: bytes):
                self._payload = payload

            async def next_request(self, seg_headers, path=None):
                rng = seg_headers.get("range", "")
                start, end = [int(x) for x in rng.removeprefix("bytes=").split("-")]
                self._payload = full_payload[start : end + 1]
                return _FakeRespHdr(
                    206,
                    {
                        "content-range": f"bytes {start}-{end}/{len(full_payload)}",
                        "content-length": str(len(self._payload)),
                    },
                )

            async def iter_chunks(self):
                yield self._payload

            async def close(self):
                pass

        mirror = "https://upos-sz-mirrorcos.bilivideo.com/seg.m4s"
        full_payload = b"ABCD1234"

        for seg_size in (len(full_payload), 4):
            with self.subTest(seg_size=seg_size):

                async def fake_failover(pending, seg_headers, *args, **kwargs):
                    rng = seg_headers.get("range", "")
                    start, end = [int(x) for x in rng.removeprefix("bytes=").split("-")]
                    chunk = full_payload[start : end + 1]
                    hdr = _FakeRespHdr(
                        206,
                        {
                            "content-range": f"bytes {start}-{end}/{len(full_payload)}",
                            "content-length": str(len(chunk)),
                            "connection": "close",
                        },
                    )
                    return _FakeSegConn(chunk), pending[0], hdr

                with (
                    tempfile.NamedTemporaryFile() as tmp,
                    patch.object(dash_dl, "_DOWNLOAD_SEGMENT_SIZE", seg_size),
                    patch.object(dash_dl, "_failover_dash_conn", side_effect=fake_failover),
                    patch.object(dash_dl, "_pace_delay", return_value=0.0),
                    patch.object(dash_dl, "_note_mirror_ok"),
                    patch.object(dash_dl.time, "monotonic", return_value=100.0),
                ):
                    written = await dash_dl._download_track_segmented(
                        [mirror], {}, None, tmp.name, len(full_payload), "zero-el-test"
                    )
                    tmp.seek(0)
                    saved = tmp.read()

                self.assertEqual(written, len(full_payload))
                self.assertEqual(saved, full_payload)


class DashContentTypeSniffingTests(unittest.IsolatedAsyncioTestCase):
    def test_is_non_media_payload_distinguishes_media_from_error_bodies(self):
        ftyp_init = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2avc1mp41"
        moof_seg = b"\x00\x00\x00\x40moof\x00\x00\x00\x10mfhd\x00\x00\x00\x00\x00\x00\x00\x01"
        sidx_box = b"\x00\x00\x00\x2csidx\x00\x00\x00\x00\x00\x00\x00\x01"
        styp_box = b"\x00\x00\x00\x18stypmsdh\x00\x00\x00\x00msdhmsix"
        mdat_box = b"\x00\x00\x01\x00mdat\x9a\x00\xff\x81\x12"
        mid_binary = b"{\x00\xff\x8a\x12\x9b\x03\xfe\x11\x80\x00\x7f" + bytes(range(32))

        for media_sample in (ftyp_init, moof_seg, sidx_box, styp_box, mdat_box, mid_binary):
            self.assertFalse(dash_stream._is_non_media_payload(media_sample))

        error_samples = (
            b"",
            b'{"code": -403, "message": "Forbidden"}',
            b'  \r\n[{"error": "rate limited"}]',
            b'{"code": -403, "msg": "\xe6\x8b\x92\xe7\xbb',
            b"<!doctype html><html><body>blocked</body></html>",
            b"<html><head><title>403</title></head></html>",
            b'<?xml version="1.0" encoding="UTF-8"?><Error><Code>AccessDenied</Code></Error>',
            b"403 Forbidden: invalid signature",
            b"\xef\xbb\xbfAccess Denied",
        )
        for err_sample in error_samples:
            self.assertTrue(dash_stream._is_non_media_payload(err_sample))

    async def test_fetch_dash_track_accepts_mislabeled_json_fmp4_and_preserves_bytes(self):
        dash_common._mirror_health.clear()
        url_edge = "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/1.m4s"
        url_backup = "https://upos-sz-mirrorok.bilivideo.com/upgcxcode/1.m4s"
        chunks = [
            b"\x00\x00\x00\x18ftyp",
            b"isom\x00\x00\x02\x00isomiso2avc1mp41" + b"\x00\x01\x02\x03" * 16,
            b"\xaa\xbb\xcc\xdd" * 20,
        ]
        full_body = b"".join(chunks)
        resp_json_206 = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "application/json",
                "content-length": str(len(full_body)),
                "content-range": f"bytes 0-{len(full_body) - 1}/10000",
            },
        )
        raw_conn = FakeCdnConnection(chunks=chunks, connected=True)
        attempted: list[str] = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            attempted.append(url)
            return raw_conn, resp_json_206

        try:
            with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
                conn, resp, used, cl, cr = await dash_stream._fetch_dash_track(
                    [url_edge, url_backup],
                    {"range": f"bytes=0-{len(full_body) - 1}"},
                    "",
                    "BV1WWDWYGEkh:0 video/64/7",
                )
            self.assertEqual(used, url_edge)
            self.assertEqual(attempted, [url_edge])
            self.assertEqual(resp.status_code, 206)
            self.assertEqual(cl, str(len(full_body)))
            self.assertEqual(cr, f"bytes 0-{len(full_body) - 1}/10000")
            self.assertNotIn("cn-hk-eq-01-03.bilivideo.com", dash_common._mirror_health)
            self.assertFalse(dash_stream._dash_conn_bankable(conn, resp, len(full_body)))
            streamed = b"".join([c async for c in dash_stream._yield_dash_body(conn)])
            self.assertEqual(streamed, full_body)
            self.assertTrue(dash_stream._dash_conn_bankable(conn, resp, len(streamed)))
            self.assertIs(dash_stream._unwrap_dash_conn(conn), raw_conn)
        finally:
            dash_common._mirror_health.clear()

    async def test_fetch_dash_track_accepts_mislabeled_json_200_mid_range_binary(self):
        dash_common._mirror_health.clear()
        url_edge = "https://cn-hk-eq-01-05.bilivideo.com/upgcxcode/2.m4s"
        chunks = [b"\x81\x00\xfe\x12\x00\x99" * 12, b"\x10\x20\x30\x00" * 10]
        full_body = b"".join(chunks)
        resp_json_200 = SimpleNamespace(
            status_code=200,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "content-length": str(len(full_body)),
            },
        )
        raw_conn = FakeCdnConnection(chunks=chunks)

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            return raw_conn, resp_json_200

        try:
            with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
                conn, resp, used, cl, cr = await dash_stream._fetch_dash_track(
                    [url_edge],
                    {"range": f"bytes=1024-{1024 + len(full_body) - 1}"},
                    "",
                    "BV1WWDWYGEkh:0 audio/30280/0",
                )
            self.assertEqual(used, url_edge)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(cl, str(len(full_body)))
            self.assertIsNone(cr)
            self.assertNotIn("cn-hk-eq-01-05.bilivideo.com", dash_common._mirror_health)
            streamed = b"".join([c async for c in dash_stream._yield_dash_body(conn)])
            self.assertEqual(streamed, full_body)
        finally:
            dash_common._mirror_health.clear()

    async def test_fetch_dash_track_rejects_json_xml_plain_error_payloads_and_cools_down(self):
        cases = [
            ("application/json", b'{"code": -403, "message": "Forbidden"}', 206),
            ("application/json", b'{"code": -404, "message": "Not Found"}', 200),
            ("text/html; charset=utf-8", b"<!doctype html><html><body>blocked</body></html>", 206),
            ("application/xml", b'<?xml version="1.0"?><Error><Code>AccessDenied</Code></Error>', 200),
            ("text/plain", b"403 Forbidden: access denied", 206),
        ]
        url_bad = "https://upos-sz-mirrorbad.bilivideo.com/upgcxcode/1.m4s"
        url_ok = "https://upos-sz-mirrorok.bilivideo.com/upgcxcode/1.m4s"
        media_body = b"\x00\x00\x00\x18ftypisom" + b"\x00\x01" * 40

        for content_type, err_body, status in cases:
            with self.subTest(content_type=content_type, status=status):
                dash_common._mirror_health.clear()
                bad_headers = {"content-type": content_type, "content-length": str(len(err_body))}
                if status == 206:
                    bad_headers["content-range"] = f"bytes 0-{len(err_body) - 1}/1000"
                bad_resp = SimpleNamespace(status_code=status, headers=bad_headers)
                ok_resp = SimpleNamespace(
                    status_code=206,
                    headers={
                        "content-type": "video/mp4",
                        "content-length": str(len(err_body)),
                        "content-range": f"bytes 0-{len(err_body) - 1}/1000",
                    },
                )
                conn_bad = FakeCdnConnection(chunks=[err_body])
                conn_ok = FakeCdnConnection(chunks=[media_body[: len(err_body)]])

                async def fake_attempt(
                    url, headers, proxy_url, timeout=None, *, _cb=conn_bad, _br=bad_resp, _co=conn_ok, _or=ok_resp
                ):
                    if url == url_bad:
                        return _cb, _br
                    return _co, _or

                try:
                    with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
                        conn, resp, used, cl, cr = await dash_stream._fetch_dash_track(
                            [url_bad, url_ok],
                            {"range": f"bytes=0-{len(err_body) - 1}"},
                            "",
                            "BV1WWDWYGEkh:0 video/64/7",
                        )
                    self.assertIs(conn, conn_ok)
                    self.assertEqual(used, url_ok)
                    self.assertEqual(resp.status_code, 206)
                    self.assertTrue(conn_bad.closed)
                    self.assertIn("upos-sz-mirrorbad.bilivideo.com", dash_common._mirror_health)
                finally:
                    dash_common._mirror_health.clear()

    async def test_proxy_dash_streams_mislabeled_json_media_with_media_content_type(self):
        dash_common._mirror_health.clear()
        url_edge = "https://upos-sz-mirror08h.bilivideo.com/upgcxcode/1.m4s"
        chunks = [
            b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2",
            b"avc1mp41\x00\x00\x00\x20moof\x00\x00\x00\x10mfhd",
            b"\x00\x01\x02\x03\xff\xfe\xfd\xfc" * 8,
        ]
        full_body = b"".join(chunks)

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            return FakeCdnConnection(chunks=chunks, connected=True), SimpleNamespace(
                status_code=206,
                headers={
                    "content-type": "application/json",
                    "content-length": str(len(full_body)),
                    "content-range": f"bytes 0-{len(full_body) - 1}/10000",
                },
            )

        for media_type, expected_ct in (("video", "video/mp4"), ("audio", "audio/mp4")):
            with self.subTest(media_type=media_type):
                try:
                    with (
                        patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
                        patch.object(dash_stream, "_lookup_track", return_value={"id": 64}),
                        patch.object(dash_stream, "_dash_candidate_urls", return_value=[url_edge]),
                        patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                        patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                        patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                        patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                        patch.object(dash_stream.playback_pool, "give", AsyncMock()) as give_mock,
                        patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=False),
                    ):
                        async with app.test_request_context(
                            f"/proxy/dash/BV1WWDWYGEkh/0/{media_type}/64/7",
                            headers={"Range": f"bytes=0-{len(full_body) - 1}"},
                        ):
                            resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1WWDWYGEkh", 0, media_type, 64, 7)
                            body = await resp.get_data()
                    self.assertEqual(resp.status_code, 206)
                    self.assertEqual(resp.headers.get("Content-Type"), expected_ct)
                    self.assertEqual(resp.headers.get("Content-Length"), str(len(full_body)))
                    self.assertEqual(resp.headers.get("Content-Range"), f"bytes 0-{len(full_body) - 1}/10000")
                    self.assertEqual(body, full_body)
                    give_mock.assert_awaited_once()
                    self.assertIsInstance(give_mock.await_args.args[2], FakeCdnConnection)
                    self.assertNotIn("upos-sz-mirror08h.bilivideo.com", dash_common._mirror_health)
                finally:
                    dash_common._mirror_health.clear()

    async def test_warmup_accepts_mislabeled_json_fmp4_and_rejects_json_text_xml_errors(self):
        from miku.dash import warmup as dash_warmup

        track_key = ("BV1WWDWYGEkh", 0, "audio", 30280, 0)
        track = {"base_url": "https://cn-hk-eq-01-03.bilivideo.com/upgcxcode/1.m4s"}
        media_chunks = [b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isom", b"iso2mp41\x00\x01\x02\x03" * 6]
        media_body = b"".join(media_chunks)
        resp_json_media = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "application/json",
                "content-length": str(len(media_body)),
                "content-range": f"bytes 0-{len(media_body) - 1}/10000",
            },
        )
        raw_conn = FakeCdnConnection(chunks=media_chunks, connected=True)

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            return raw_conn, resp_json_media

        dash_common._mirror_health.clear()
        await dash_warmup.dash_warmup_cache.close()
        try:
            with (
                patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(dash_warmup, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
                patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
                patch.object(dash_stream.playback_pool, "give", AsyncMock()) as give_mock,
            ):
                res = await dash_warmup._fetch_range_into_cache(track_key, track, 0, len(media_body) - 1)
            self.assertEqual(res, media_body)
            self.assertEqual(dash_warmup.dash_warmup_cache.get(track_key, 0, len(media_body) - 1), (media_body, 10000))
            give_mock.assert_awaited_once()
            self.assertIs(give_mock.await_args.args[2], raw_conn)
            self.assertNotIn("cn-hk-eq-01-03.bilivideo.com", dash_common._mirror_health)
        finally:
            await dash_warmup.dash_warmup_cache.close()
            dash_common._mirror_health.clear()

        for ct, err_body in (
            ("application/json", b'{"code": -403, "message": "Forbidden"}'),
            ("application/xml", b'<?xml version="1.0"?><Error>Denied</Error>'),
            ("text/plain", b"403 Forbidden"),
        ):
            with self.subTest(content_type=ct):
                err_resp = SimpleNamespace(
                    status_code=206,
                    headers={
                        "content-type": ct,
                        "content-length": str(len(err_body)),
                        "content-range": f"bytes 0-{len(err_body) - 1}/1000",
                    },
                )
                with (
                    patch.object(dash_warmup, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                    patch.object(
                        dash_stream,
                        "_fetch_dash_track",
                        AsyncMock(
                            return_value=(
                                FakeCdnConnection(chunks=[err_body]),
                                err_resp,
                                track["base_url"],
                                str(len(err_body)),
                                f"bytes 0-{len(err_body) - 1}/1000",
                            )
                        ),
                    ),
                ):
                    res = await dash_warmup._fetch_range_into_cache(track_key, track, 0, len(err_body) - 1)
                self.assertIsNone(res)
                self.assertIsNone(dash_warmup.dash_warmup_cache.get(track_key, 0, len(err_body) - 1))


class DashContentLengthCapTests(unittest.IsolatedAsyncioTestCase):
    async def test_failover_caps_wider_206_when_yielded_positive(self):
        url_b = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/seg.m4s"
        full = bytes(range(256)) * 4
        wider_body = full[100:300]
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "video/mp4",
                "content-range": "bytes 100-299/1000",
                "content-length": "200",
            },
        )
        fake_conn = FakeCdnConnection(chunks=[wider_body[:120], wider_body[120:]])

        with patch.object(
            dash_stream,
            "_fetch_dash_track",
            AsyncMock(return_value=(fake_conn, resp_206, url_b, "200", "bytes 100-299/1000")),
        ):
            conn, used, _ = await dash_stream._failover_dash_conn(
                [url_b],
                {"range": "bytes=0-199"},
                "",
                "test-wider-206",
                "bytes=0-199",
                100,
                200,
                require_full_coverage=True,
            )

        self.assertEqual(used, url_b)
        self.assertIsInstance(conn, dash_stream._ResumedDashConn)
        body = b"".join([c async for c in dash_stream._yield_dash_body(conn, floor_watchdog=False)])
        self.assertEqual(len(body), 100)
        self.assertEqual(body, full[100:200])

    async def test_failover_enforces_range_and_limit_when_yielded_zero(self):
        url_200 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/seg200.m4s"
        url_206 = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/seg206.m4s"
        full = bytes(i % 251 for i in range(500))

        resp_200 = SimpleNamespace(
            status_code=200,
            headers={"content-type": "video/mp4", "content-length": str(len(full))},
        )
        with patch.object(
            dash_stream,
            "_fetch_dash_track",
            AsyncMock(return_value=(FakeCdnConnection(chunks=[full]), resp_200, url_200, str(len(full)), None)),
        ):
            conn_200, _, _ = await dash_stream._failover_dash_conn(
                [url_200],
                {"range": "bytes=100-199"},
                "",
                "test-y0-200",
                "bytes=100-199",
                0,
                100,
                require_full_coverage=True,
            )
        body_200 = b"".join([c async for c in dash_stream._yield_dash_body(conn_200, floor_watchdog=False)])
        self.assertEqual(body_200, full[100:200])

        resp_early_206 = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "video/mp4",
                "content-range": "bytes 50-299/500",
                "content-length": "250",
            },
        )
        with patch.object(
            dash_stream,
            "_fetch_dash_track",
            AsyncMock(
                return_value=(
                    FakeCdnConnection(chunks=[full[50:300]]),
                    resp_early_206,
                    url_206,
                    "250",
                    "bytes 50-299/500",
                )
            ),
        ):
            conn_206, _, _ = await dash_stream._failover_dash_conn(
                [url_206],
                {"range": "bytes=100-199"},
                "",
                "test-y0-206",
                "bytes=100-199",
                0,
                100,
                require_full_coverage=True,
            )
        body_206 = b"".join([c async for c in dash_stream._yield_dash_body(conn_206, floor_watchdog=False)])
        self.assertEqual(body_206, full[100:200])

    async def test_proxy_dash_hard_caps_body_at_declared_content_length_and_skips_banking(self):
        from miku.app import app

        url_a = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/overrun.m4s"
        oversized_conn = FakeCdnConnection(chunks=[b"A" * 60, b"B" * 80, b"C" * 50], connected=True)
        resp_206 = SimpleNamespace(
            status_code=206,
            headers={
                "content-type": "video/mp4",
                "content-range": "bytes 0-99/1000",
                "content-length": "190",
            },
        )
        bank_mock = AsyncMock()

        with (
            patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
            patch.object(dash_stream, "_lookup_track", return_value={"id": 80}),
            patch.object(dash_stream, "_dash_candidate_urls", return_value=[url_a]),
            patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(dash_stream, "schedule_next_segment_prefetch", return_value=None),
            patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=False),
            patch.object(
                dash_stream,
                "_fetch_dash_track",
                AsyncMock(return_value=(oversized_conn, resp_206, url_a, "100", "bytes 0-99/1000")),
            ),
            patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
            patch.object(dash_stream.playback_pool, "give", bank_mock),
        ):
            async with app.test_request_context(
                "/proxy/dash/BV1xx411c7mD/0/video/80/7",
                headers={"Range": "bytes=0-99"},
            ):
                resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1xx411c7mD", 0, "video", 80, 7)
                self.assertEqual(resp.status_code, 206)
                self.assertEqual(resp.headers["Content-Length"], "100")
                body = await resp.get_data()

        self.assertEqual(len(body), 100)
        self.assertEqual(body, b"A" * 60 + b"B" * 40)
        bank_mock.assert_not_awaited()


class DashDownloadDiskErrorIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_segmented_download_enospc_fails_fast_without_blacklisting_or_failover(self):
        import errno
        import tempfile

        from miku.dash import download_track as dash_dl

        url1 = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/seg1.m4s"
        url2 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/seg2.m4s"
        total_size = 2 * dash_dl._DOWNLOAD_WRITE_BATCH
        chunk = b"X" * dash_dl._DOWNLOAD_WRITE_BATCH
        failover_calls: list[str] = []

        async def fake_failover(pending, headers, proxy_url, label, orig_range, yielded, downstream_total, **kwargs):
            failover_calls.append(pending[0])
            resp = SimpleNamespace(
                status_code=206,
                headers={
                    "content-length": str(total_size),
                    "content-range": f"bytes 0-{total_size - 1}/{total_size}",
                },
            )
            return FakeCdnConnection(chunks=[chunk, chunk]), pending[0], resp

        class EnospcFile:
            def write(self, _data):
                raise OSError(errno.ENOSPC, "No space left on device")

            def flush(self):
                pass

            def close(self):
                pass

        note_bad = AsyncMock()
        bad_sync_calls: list[str] = []
        with tempfile.NamedTemporaryFile(delete=True) as tmp:
            with (
                patch.object(dash_dl, "_failover_dash_conn", side_effect=fake_failover),
                patch.object(dash_dl, "_disk_open", AsyncMock(return_value=EnospcFile())),
                patch.object(dash_dl, "_note_mirror_bad", side_effect=bad_sync_calls.append),
                patch.object(dash_dl, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            ):
                written = await dash_dl._download_track_segmented(
                    [url1, url2],
                    {},
                    "",
                    tmp.name,
                    total_size,
                    max_bytes=total_size * 2,
                    label="test-enospc-seg",
                )

        self.assertEqual(written, -1)
        self.assertEqual(len(failover_calls), 1)
        self.assertEqual(bad_sync_calls, [])
        note_bad.assert_not_awaited()

    async def test_single_stream_download_enospc_fails_fast_without_blacklisting_or_rotating(self):
        import errno
        import tempfile

        from miku.dash import download_track as dash_dl

        url1 = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/single1.m4s"
        url2 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/single2.m4s"
        opened_urls: list[str] = []

        async def fake_open_cdn(url, req_headers, proxy_url):
            opened_urls.append(url)
            resp = SimpleNamespace(status_code=200, headers={"content-length": "100"})
            return FakeCdnConnection(chunks=[b"A" * 100]), resp

        class EnospcFile:
            def write(self, _data):
                raise OSError(errno.ENOSPC, "No space left on device")

            def flush(self):
                pass

            def close(self):
                pass

        bad_calls: list[str] = []
        with tempfile.NamedTemporaryFile(delete=True) as tmp:
            with (
                patch.object(dash_dl, "_open_cdn_track", side_effect=fake_open_cdn),
                patch.object(dash_dl, "_disk_open", AsyncMock(return_value=EnospcFile())),
                patch.object(dash_dl, "_note_mirror_bad", side_effect=bad_calls.append),
                patch.object(dash_dl, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            ):
                written = await dash_dl._download_track_to_file(
                    [url1, url2],
                    {},
                    "",
                    tmp.name,
                    max_bytes=1024,
                )

        self.assertEqual(written, -1)
        self.assertEqual(opened_urls, [url1])
        self.assertEqual(bad_calls, [])

    async def test_truncated_file_on_disk_fails_final_size_check(self):
        import tempfile

        from miku.dash import download_track as dash_dl

        url1 = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/trunc.m4s"

        async def fake_open_cdn(url, req_headers, proxy_url):
            resp = SimpleNamespace(status_code=200, headers={"content-length": "64"})
            return FakeCdnConnection(chunks=[b"B" * 64]), resp

        class TruncatingFile:
            def __init__(self, path: str):
                self._f = open(path, "wb")

            def write(self, data: bytes):
                return self._f.write(data[:16])

            def flush(self):
                self._f.flush()

            def close(self):
                self._f.close()

        with tempfile.NamedTemporaryFile(delete=True) as tmp:
            with (
                patch.object(dash_dl, "_open_cdn_track", side_effect=fake_open_cdn),
                patch.object(dash_dl, "_disk_open", AsyncMock(side_effect=lambda p, _m: TruncatingFile(p))),
                patch.object(dash_dl, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            ):
                written = await dash_dl._download_track_to_file(
                    [url1],
                    {},
                    "",
                    tmp.name,
                    max_bytes=1024,
                )

        self.assertEqual(written, -1)

    async def test_network_connection_reset_still_fails_over_and_resumes_accurately(self):
        import tempfile

        from miku.dash import download_track as dash_dl

        url1 = "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/net1.m4s"
        url2 = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/net2.m4s"
        full_data = b"0123456789" * 10
        seen_ranges: list[str | None] = []

        class CutConn(FakeCdnConnection):
            async def iter_chunks(self):
                yield full_data[:40]
                raise ConnectionResetError("peer reset")

        async def fake_open_cdn(url, req_headers, proxy_url):
            seen_ranges.append(req_headers.get("Range"))
            if len(seen_ranges) == 1:
                return CutConn(), SimpleNamespace(status_code=200, headers={"content-length": str(len(full_data))})
            return FakeCdnConnection(chunks=[full_data[40:]]), SimpleNamespace(
                status_code=206,
                headers={
                    "content-length": str(len(full_data) - 40),
                    "content-range": f"bytes 40-{len(full_data) - 1}/{len(full_data)}",
                },
            )

        bad_calls: list[str] = []
        with tempfile.NamedTemporaryFile(delete=True) as tmp:
            with (
                patch.object(dash_dl, "_open_cdn_track", side_effect=fake_open_cdn),
                patch.object(dash_dl, "_note_mirror_bad", side_effect=bad_calls.append),
                patch.object(dash_dl, "_await_track_retry", AsyncMock(return_value="retry")),
                patch.object(dash_dl, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            ):
                written = await dash_dl._download_track_to_file(
                    [url1, url2],
                    {},
                    "",
                    tmp.name,
                    max_bytes=1024,
                )
            with open(tmp.name, "rb") as f:
                on_disk = f.read()

        self.assertEqual(written, len(full_data))
        self.assertEqual(on_disk, full_data)
        self.assertEqual(seen_ranges, [None, "bytes=40-"])
        self.assertEqual(bad_calls, ["upos-sz-mirrorali.bilivideo.com"])


if __name__ == "__main__":
    unittest.main()
