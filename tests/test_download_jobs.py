# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.dash.download_job as download_job
import miku.dash.download_track as download_track
import miku.dash.fetch as dash_fetch
import miku.state as shared
from fake_cdn import FakeCdnConnection
from fake_video import FakeVideo
from miku.app import app
from miku.core.config import downloads_allowed, get_default_config
from miku.core.url_signing import sign_download_ticket


class TestDownloadJobs(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async with download_job._jobs_lock:
            download_job._download_jobs.clear()

    async def asyncTearDown(self):
        await download_job.shutdown_download_jobs()

    async def test_download_file_flv_mp4_m4a_and_flac_mime_and_filename(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_test_dl_mime_")
        try:
            for ext, expected_mime in (
                (".flv", "video/x-flv"),
                (".mp4", "video/mp4"),
                (".mkv", "video/x-matroska"),
                (".m4a", "audio/mp4"),
                (".flac", "audio/flac"),
            ):
                with self.subTest(ext=ext):
                    job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
                    job.state = "ready"
                    job.actual_qn = 80
                    job.tmpdir = tmpdir
                    job.outpath = os.path.join(tmpdir, f"out{ext}")
                    with open(job.outpath, "wb") as f:
                        f.write(b"dummy-media")

                    async with download_job._jobs_lock:
                        download_job._download_jobs[job.job_id] = job

                    async with app.test_request_context(f"/download/file/{job.job_id}"):
                        resp = await download_job.download_file(job.job_id)

                    self.assertEqual(resp.status_code, 200)
                    self.assertEqual(resp.headers.get("Content-Type"), expected_mime)
                    self.assertIn(f'{ext}"', resp.headers.get("Content-Disposition", ""))
                    data = b"".join([c async for c in resp.response])
                    self.assertEqual(data, b"dummy-media")
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    async def test_proxy_download_cleans_tmpdir_on_discard_full_stream_and_abort(self):
        import gc

        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
            }
        }
        payload = b"A" * (600 * 1024)

        async def fake_download_track(_urls, _headers, _proxy, dest_path, *_args, **_kwargs):
            with open(dest_path, "wb") as f:
                f.write(b"track")
            return 5

        async def fake_mux(_vpath, _apath, outpath, **_kwargs):
            with open(outpath, "wb") as f:
                f.write(payload)

        created_dirs = []
        real_mkdtemp = tempfile.mkdtemp

        def tracking_mkdtemp(*args, **kwargs):
            d = real_mkdtemp(*args, **kwargs)
            created_dirs.append(d)
            return d

        async def call_proxy_download():
            exp, sig = sign_download_ticket("BV1xx411c7mD", 0, 80)
            async with app.test_request_context(f"/proxy/download/BV1xx411c7mD/0/80?exp={exp}&sig={sig}"):
                return await download_job.proxy_download("BV1xx411c7mD", 0, 80)

        with (
            patch.object(download_job, "downloads_allowed", return_value=True),
            patch.object(download_job, "_load_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={"User-Agent": "test"})),
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(download_job, "_peek_content_length", AsyncMock(return_value=100)),
            patch.object(download_job, "_download_track_file", side_effect=fake_download_track),
            patch.object(download_job, "_mux_tracks", side_effect=fake_mux),
            patch.object(download_job.tempfile, "mkdtemp", side_effect=tracking_mkdtemp),
        ):
            resp_discard = await call_proxy_download()
            self.assertEqual(resp_discard.status_code, 200)
            discard_dir = created_dirs[-1]
            self.assertTrue(os.path.isdir(discard_dir))
            del resp_discard
            gc.collect()
            for _ in range(20):
                if not os.path.exists(discard_dir):
                    break
                await asyncio.sleep(0.01)
            self.assertFalse(os.path.exists(discard_dir))

            resp_full = await call_proxy_download()
            full_dir = created_dirs[-1]
            async with resp_full.response as body:
                streamed = b"".join([c async for c in body])
            self.assertEqual(streamed, payload)
            self.assertFalse(os.path.exists(full_dir))

            resp_abort = await call_proxy_download()
            abort_dir = created_dirs[-1]
            async with resp_abort.response as body:
                async for chunk in body:
                    self.assertGreater(len(chunk), 0)
                    break
            self.assertFalse(os.path.exists(abort_dir))

    async def test_shared_job_slots_caps_proxy_download_and_jobs_together(self):
        self.assertFalse(hasattr(download_job, "_download_limiter"))

        # Hold 1 slot via proxy_download and _JOB_SLOTS - 1 via background jobs, then check that
        # another worker blocks until a slot is released.
        gate = asyncio.Event()
        entered = 0
        max_concurrent = 0
        all_entered = asyncio.Event()

        async def gated_download_track(*args, **kwargs):
            nonlocal entered, max_concurrent
            entered += 1
            max_concurrent = max(max_concurrent, entered)
            if entered >= 2:
                all_entered.set()
            await gate.wait()
            entered -= 1
            return 100

        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
            }
        }

        async def run_proxy_dl():
            exp, sig = sign_download_ticket("BV1xx411c7mD", 0, 80)
            async with app.test_request_context(f"/proxy/download/BV1xx411c7mD/0/80?exp={exp}&sig={sig}"):
                return await download_job.proxy_download("BV1xx411c7mD", 0, 80)

        with (
            patch.object(download_job, "downloads_allowed", return_value=True),
            patch.object(download_job, "_load_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={"User-Agent": "test"})),
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(download_job, "_peek_content_length", AsyncMock(return_value=100)),
            patch.object(download_job, "_download_track_file", side_effect=gated_download_track),
            patch.object(download_job, "_mux_tracks", AsyncMock(return_value=None)),
        ):
            # Occupy _JOB_SLOTS - 1 directly on the shared semaphore
            acquired = []
            for _ in range(download_job._JOB_SLOTS - 1):
                await download_job._job_slots.acquire()
                acquired.append(True)
            try:
                t1 = asyncio.create_task(run_proxy_dl())
                async with asyncio.timeout(5.0):
                    await all_entered.wait()
                self.assertEqual(download_job._job_slots._value, 0)

                # Another acquirer waiting on _job_slots cannot enter until gate releases
                second_entered = asyncio.Event()

                async def wait_second():
                    async with download_job._job_slots:
                        second_entered.set()

                t2 = asyncio.create_task(wait_second())
                await asyncio.sleep(0.02)
                self.assertFalse(second_entered.is_set())

                gate.set()
                resp = await t1
                await t2
                self.assertTrue(second_entered.is_set())
                self.assertEqual(resp.status_code, 200)
            finally:
                for _ in acquired:
                    download_job._job_slots.release()

    async def test_shutdown_download_jobs_cancels_tasks_kills_ffmpeg_and_cleans_ready_tmpdirs(self):
        active_dir = tempfile.mkdtemp(prefix="miku_test_active_")
        ready_dir = tempfile.mkdtemp(prefix="miku_test_ready_")
        cancelled_flag = False

        async def stalled_worker():
            nonlocal cancelled_flag
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled_flag = True
                raise

        fake_proc = MagicMock()
        fake_proc.returncode = None
        fake_proc.kill = MagicMock()
        fake_proc.wait = AsyncMock(return_value=-9)

        active_job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
        active_job.state = "muxing"
        active_job.tmpdir = active_dir
        active_job.ffmpeg_proc = fake_proc
        active_job.task = asyncio.create_task(stalled_worker())
        await asyncio.sleep(0)

        ready_job = download_job._DownloadJob("BV1xx411c7mD", 1, 64)
        ready_job.state = "ready"
        ready_job.tmpdir = ready_dir
        ready_job.outpath = os.path.join(ready_dir, "out.mp4")
        with open(ready_job.outpath, "wb") as f:
            f.write(b"ready-bytes")

        async with download_job._jobs_lock:
            download_job._download_jobs[active_job.job_id] = active_job
            download_job._download_jobs[ready_job.job_id] = ready_job

        await download_job.shutdown_download_jobs()

        self.assertTrue(cancelled_flag)
        self.assertTrue(active_job.cancel_event.is_set())
        self.assertEqual(active_job.state, "cancelled")
        fake_proc.kill.assert_called_once()
        self.assertFalse(os.path.exists(active_dir))
        self.assertFalse(os.path.exists(ready_dir))
        self.assertEqual(download_job._download_jobs, {})

    async def test_mux_tracks_timeout_kills_hung_ffmpeg(self):
        fake_proc = MagicMock()
        fake_proc.returncode = None
        fake_proc.kill = MagicMock()

        async def slow_communicate():
            await asyncio.sleep(5)
            return b"", b""

        fake_proc.communicate = slow_communicate
        fake_proc.wait = AsyncMock(return_value=-9)

        with (
            patch.object(download_track, "_MUX_TIMEOUT", 0.02),
            patch.object(download_track.shutil, "which", return_value="/test/ffmpeg"),
            patch.object(download_track.asyncio, "create_subprocess_exec", AsyncMock(return_value=fake_proc)),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                await download_track._mux_tracks("/tmp/v.m4s", "/tmp/a.m4s", "/tmp/out.mp4", job=None)

        self.assertIn("timed out", str(ctx.exception))
        fake_proc.kill.assert_called_once()
        fake_proc.wait.assert_awaited_once()

    async def test_mux_tracks_job_timeout_kills_hung_ffmpeg(self):
        from types import SimpleNamespace

        fake_proc = MagicMock()
        fake_proc.returncode = None
        fake_proc.kill = MagicMock()

        async def slow_communicate():
            await asyncio.sleep(5)
            return b"", b""

        fake_proc.communicate = slow_communicate
        fake_proc.wait = AsyncMock(return_value=-9)
        job = SimpleNamespace(cancel_event=asyncio.Event(), ffmpeg_proc=None)

        with (
            patch.object(download_track, "_MUX_TIMEOUT", 0.02),
            patch.object(download_track.shutil, "which", return_value="/test/ffmpeg"),
            patch.object(download_track.asyncio, "create_subprocess_exec", AsyncMock(return_value=fake_proc)),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                await download_track._mux_tracks("/tmp/v.m4s", "/tmp/a.m4s", "/tmp/out.mp4", job=job)

        self.assertIn("timed out", str(ctx.exception))
        fake_proc.kill.assert_called_once()
        fake_proc.wait.assert_awaited_once()
        self.assertIsNone(job.ffmpeg_proc)

    async def test_mux_tracks_job_cancelled_before_timeout(self):
        from types import SimpleNamespace

        fake_proc = MagicMock()
        fake_proc.returncode = None
        fake_proc.kill = MagicMock(side_effect=lambda: setattr(fake_proc, "returncode", -9))

        async def slow_communicate():
            await asyncio.sleep(5)
            return b"", b""

        fake_proc.communicate = slow_communicate
        fake_proc.wait = AsyncMock(return_value=-9)
        job = SimpleNamespace(cancel_event=asyncio.Event(), ffmpeg_proc=None)

        async def trigger_cancel():
            await asyncio.sleep(0.01)
            job.cancel_event.set()

        cancel_trigger = asyncio.create_task(trigger_cancel())
        try:
            with (
                patch.object(download_track, "_MUX_TIMEOUT", 1.0),
                patch.object(download_track.shutil, "which", return_value="/test/ffmpeg"),
                patch.object(download_track.asyncio, "create_subprocess_exec", AsyncMock(return_value=fake_proc)),
            ):
                with self.assertRaises(download_track._JobCancelled):
                    await download_track._mux_tracks("/tmp/v.m4s", "/tmp/a.m4s", "/tmp/out.mp4", job=job)
        finally:
            await cancel_trigger

        fake_proc.kill.assert_called_once()
        fake_proc.wait.assert_awaited_once()
        self.assertIsNone(job.ffmpeg_proc)

    async def test_run_download_job_releases_slot_and_cleans_tmpdir_on_mux_timeout(self):
        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
        tmpdir = tempfile.mkdtemp(prefix="miku_mux_timeout_")
        job.tmpdir = tmpdir
        slots_before = download_job._job_slots._value
        download_job._download_jobs["mux-timeout"] = job
        try:
            with (
                patch.object(download_job, "_load_dash_data", AsyncMock(return_value={"dash": {"video": [{}]}})),
                patch.object(download_job, "has_valid_dash_tracks", return_value=True),
                patch.object(
                    download_job,
                    "_run_dash_job",
                    AsyncMock(side_effect=RuntimeError("ffmpeg mux timed out")),
                ),
            ):
                await download_job._run_download_job(job)

            self.assertEqual(job.state, "error")
            self.assertIn("timed out", job.error)
            self.assertEqual(download_job._job_slots._value, slots_before)
            self.assertFalse(os.path.exists(tmpdir))
        finally:
            download_job._download_jobs.pop("mux-timeout", None)
            if os.path.exists(tmpdir):
                shutil.rmtree(tmpdir, ignore_errors=True)

    async def test_fetch_supports_av_id_active_cred_and_pgc_no_redirects(self):
        import miku.api.client as bili_client

        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"
        fake_cred.get_cookies.return_value = {
            "SESSDATA": "s123",
            "bili_jct": "jct",
            "bili_ticket": "should_not_leak",
            "bili_ticket_expires": "999",
        }

        created_video_kwargs = []
        _FakeVideo = FakeVideo.factory(
            default_bvid="av170001",
            default_aid=170001,
            pages=[{"cid": 555}],
            dash_playurl={"dash": None},
            record_init=created_video_kwargs,
        )

        seen_calls = []

        class _FakeBiliSession:
            async def request(self, method, url, params=None, data=None, json=None, headers=None, **kwargs):
                seen_calls.append(
                    {
                        "method": method,
                        "url": url,
                        "params": dict(params or {}),
                        "headers": dict(headers or {}),
                        "allow_redirects": kwargs.get("allow_redirects"),
                    }
                )
                resp = MagicMock()
                resp.status_code = 200
                resp.headers = {}
                resp.json.return_value = {
                    "code": 0,
                    "result": {
                        "video_info": {
                            "quality": 80,
                            "accept_quality": [80, 64],
                            "support_formats": [{"quality": 80, "new_description": "1080P 高清"}],
                            "dash": {
                                "video": [
                                    {
                                        "id": 80,
                                        "baseUrl": "https://cdn.example/v.m4s",
                                        "SegmentBase": {"indexRange": "900-2000"},
                                    }
                                ],
                                "audio": [],
                            },
                        }
                    },
                }
                return resp

        with (
            patch.object(dash_fetch.shared, "appcred", fake_cred),
            patch.object(dash_fetch, "is_cred_active", return_value=True),
            patch("miku.services.credential.is_cred_active", return_value=True),
            patch.object(dash_fetch.video, "Video", _FakeVideo),
            patch.object(bili_client, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "anon_b3"})),
            patch.object(bili_client, "get_bili_client", AsyncMock(return_value=_FakeBiliSession())),
        ):
            data = await dash_fetch._video_get_dash_for_qn_uncached("av170001", 0, ep_id=999, cid=555)

        self.assertEqual(created_video_kwargs[0]["aid"], 170001)
        self.assertIs(created_video_kwargs[0]["credential"], fake_cred)
        self.assertIn("dash", data)
        self.assertEqual(data["quality"], 80)
        self.assertEqual(data["accept_quality"], [80, 64])
        self.assertEqual(len(data["support_formats"]), 1)
        self.assertEqual(len(seen_calls), 1)
        self.assertEqual(seen_calls[0]["url"], "https://api.bilibili.com/pgc/player/web/v2/playurl")
        self.assertIs(seen_calls[0]["allow_redirects"], False)
        self.assertNotIn("platform", seen_calls[0]["params"])
        self.assertNotIn("high_quality", seen_calls[0]["params"])
        self.assertIn("x-bili-device-req-json", seen_calls[0]["headers"])
        cookie_hdr = seen_calls[0]["headers"].get("Cookie", "")
        self.assertIn("buvid3=anon_b3", cookie_hdr)
        self.assertIn("SESSDATA=s123", cookie_hdr)
        self.assertNotIn("bili_ticket", cookie_hdr)

    async def test_per_ip_active_job_limit(self):
        gate = asyncio.Event()

        async def blocked_worker(job):
            await gate.wait()

        with (
            patch.object(download_job, "downloads_allowed", return_value=True),
            patch.object(download_job, "_run_download_job", side_effect=blocked_worker),
        ):
            for _ in range(download_job._MAX_ACTIVE_JOBS_PER_IP):
                await download_job.create_download_job("BV1xx411c7mD", 0, 80, client_ip="203.0.113.10")

            with self.assertRaises(download_job.DownloadCapacityError):
                await download_job.create_download_job("BV1xx411c7mD", 0, 80, client_ip="203.0.113.10")

            other_id = await download_job.create_download_job("BV1xx411c7mD", 0, 80, client_ip="203.0.113.11")
            self.assertTrue(other_id)
            gate.set()

    async def test_ready_job_disk_quota_eviction(self):
        d1 = tempfile.mkdtemp(prefix="miku_test_quota1_")
        d2 = tempfile.mkdtemp(prefix="miku_test_quota2_")
        try:
            j1 = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
            j1.state = "ready"
            j1.tmpdir = d1
            j1.outpath = os.path.join(d1, "out.mp4")
            j1.disk_bytes = 2 * 1024 * 1024
            j1.updated_at -= 10

            j2 = download_job._DownloadJob("BV1xx411c7mD", 1, 80)
            j2.state = "ready"
            j2.tmpdir = d2
            j2.outpath = os.path.join(d2, "out.mp4")
            j2.disk_bytes = 2 * 1024 * 1024

            async with download_job._jobs_lock:
                download_job._download_jobs[j1.job_id] = j1
                download_job._download_jobs[j2.job_id] = j2

            with patch.dict(shared.appconf["site"], {"max_download_disk_mb": 3}):
                await download_job._sweep_jobs()

            self.assertNotIn(j1.job_id, download_job._download_jobs)
            self.assertIn(j2.job_id, download_job._download_jobs)
            self.assertFalse(os.path.exists(d1))
            self.assertTrue(os.path.exists(d2))
        finally:
            shutil.rmtree(d1, ignore_errors=True)
            shutil.rmtree(d2, ignore_errors=True)

    async def test_sweep_skips_pinned_ready_job(self):
        d1 = tempfile.mkdtemp(prefix="miku_test_pin1_")
        d2 = tempfile.mkdtemp(prefix="miku_test_pin2_")
        try:
            j1 = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
            j1.state = "ready"
            j1.tmpdir = d1
            j1.outpath = os.path.join(d1, "out.mp4")
            j1.disk_bytes = 2 * 1024 * 1024
            j1.active_streams = 1
            j1.updated_at -= 10

            j2 = download_job._DownloadJob("BV1xx411c7mD", 1, 80)
            j2.state = "ready"
            j2.tmpdir = d2
            j2.outpath = os.path.join(d2, "out.mp4")
            j2.disk_bytes = 2 * 1024 * 1024

            async with download_job._jobs_lock:
                download_job._download_jobs[j1.job_id] = j1
                download_job._download_jobs[j2.job_id] = j2

            with patch.dict(shared.appconf["site"], {"max_download_disk_mb": 3}):
                await download_job._sweep_jobs()

            self.assertIn(j1.job_id, download_job._download_jobs)
            self.assertNotIn(j2.job_id, download_job._download_jobs)
            self.assertTrue(os.path.exists(d1))
            self.assertFalse(os.path.exists(d2))
        finally:
            shutil.rmtree(d1, ignore_errors=True)
            shutil.rmtree(d2, ignore_errors=True)

    async def test_cleanup_orphaned_download_dirs_spares_active_job(self):
        test_root = tempfile.mkdtemp(prefix="miku_test_tmproot_")
        orphan = tempfile.mkdtemp(prefix="miku_dl_orphan_", dir=test_root)
        active_dir = tempfile.mkdtemp(prefix="miku_dl_active_", dir=test_root)
        try:
            job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
            job.tmpdir = active_dir
            async with download_job._jobs_lock:
                download_job._download_jobs[job.job_id] = job

            with patch.object(download_job.tempfile, "gettempdir", return_value=test_root):
                removed = await download_job.cleanup_orphaned_download_dirs()
            self.assertEqual(removed, 1)
            self.assertFalse(os.path.exists(orphan))
            self.assertTrue(os.path.exists(active_dir))
        finally:
            shutil.rmtree(test_root, ignore_errors=True)

    async def test_run_download_job_errors_when_single_output_exceeds_disk_quota(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_test_over_")
        outpath = os.path.join(tmpdir, "out.mp4")
        with open(outpath, "wb") as f:
            f.write(b"x" * (2 * 1024 * 1024))

        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)

        async def fake_durl(j):
            j.tmpdir = tmpdir
            j.outpath = outpath

        try:
            with (
                patch.object(download_job, "_load_dash_data", AsyncMock(return_value={})),
                patch.object(download_job, "_run_durl_job", fake_durl),
                patch.dict(shared.appconf["site"], {"max_download_disk_mb": 1}),
            ):
                await download_job._run_download_job(job)

            self.assertEqual(job.state, "error")
            self.assertIn("disk quota", job.error or "")
            self.assertFalse(os.path.exists(tmpdir))
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    async def test_run_download_job_respects_cancel_during_getsize(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_test_cancel_")
        outpath = os.path.join(tmpdir, "out.mp4")
        with open(outpath, "wb") as f:
            f.write(b"1234")

        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)

        async def fake_durl(j):
            j.tmpdir = tmpdir
            j.outpath = outpath

        orig_getsize = os.path.getsize

        def cancel_on_getsize(path):
            job.cancel_event.set()
            return orig_getsize(path)

        try:
            with (
                patch.object(download_job, "_load_dash_data", AsyncMock(return_value={})),
                patch.object(download_job, "_run_durl_job", fake_durl),
                patch.object(download_job.os.path, "getsize", cancel_on_getsize),
            ):
                await download_job._run_download_job(job)

            self.assertEqual(job.state, "cancelled")
            self.assertFalse(os.path.exists(tmpdir))
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    async def test_download_file_releases_pin_on_cancellation(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_test_cancel_pin_")
        outpath = os.path.join(tmpdir, "out.mp4")
        with open(outpath, "wb") as f:
            f.write(b"1234")

        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
        job.state = "ready"
        job.tmpdir = tmpdir
        job.outpath = outpath

        async with download_job._jobs_lock:
            download_job._download_jobs[job.job_id] = job

        async def cancel_to_thread(fn, *args, **kwargs):
            if fn is os.path.getsize:
                raise asyncio.CancelledError()
            return fn(*args, **kwargs)

        try:
            with (
                patch.object(download_job.asyncio, "to_thread", cancel_to_thread),
                patch.dict(shared.appconf["rate_limit"], {"enabled": False}),
            ):
                from quart import Quart

                app = Quart(__name__)
                app.register_blueprint(download_job.dash_proxy_bp)
                async with app.test_request_context(f"/download/file/{job.job_id}"):
                    with self.assertRaises(asyncio.CancelledError):
                        await download_job.download_file(job.job_id)

            self.assertEqual(job.active_streams, 0)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    async def test_download_file_delivery_cleanup_is_idempotent(self):
        for started in (False, True):
            with self.subTest(started=started), tempfile.TemporaryDirectory() as tmpdir:
                job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
                job.state = "ready"
                job.outpath = os.path.join(tmpdir, "out.mp4")
                with open(job.outpath, "wb") as f:
                    f.write(b"media")
                download_job._download_jobs[job.job_id] = job
                ready = asyncio.Event()
                response = None

                async def deliver(job=job, started=started, ready=ready):
                    nonlocal response
                    async with app.test_request_context(f"/download/file/{job.job_id}"):
                        response = await download_job.download_file(job.job_id)
                    if started:
                        async with response.response as body:
                            self.assertEqual(await anext(aiter(body)), b"media")
                            ready.set()
                            await asyncio.Future()
                    else:
                        ready.set()
                        await asyncio.Future()

                with patch.dict(shared.appconf["rate_limit"], {"enabled": False}):
                    task = asyncio.create_task(deliver())
                    await asyncio.wait_for(ready.wait(), 5)
                    self.assertEqual(job.active_streams, 1)
                    job.active_streams += 1
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    self.assertEqual(job.active_streams, 1)
                    await response.response.__aexit__(None, None, None)
                    await response.response.__aexit__(None, None, None)
                    self.assertEqual(job.active_streams, 1)

    async def test_legacy_admission_released_when_header_initialization_cancelled(self):
        ip = "198.51.100.78"
        track = {"id": 80, "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/track.m4s"}
        with (
            patch.dict(shared.appconf["rate_limit"], {"enabled": False}),
            patch.object(download_job, "downloads_allowed", return_value=True),
            patch.object(download_job, "get_client_ip", return_value=ip),
            patch.object(download_job, "_load_dash_data", AsyncMock(return_value={})),
            patch.object(download_job, "has_valid_dash_tracks", return_value=True),
            patch.object(download_job, "_pick_download_tracks", return_value=(track, track)),
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(side_effect=asyncio.CancelledError)),
        ):
            exp, sig = sign_download_ticket("BV1xx411c7mD", 0, 80)
            async with app.test_request_context(f"/proxy/download/BV1xx411c7mD/0/80?exp={exp}&sig={sig}"):
                with self.assertRaises(asyncio.CancelledError):
                    await download_job.proxy_download("BV1xx411c7mD", 0, 80)
        self.assertNotIn(ip, download_job._legacy_ip_active)

    async def test_legacy_and_background_downloads_share_per_ip_limit(self):
        ip = "198.51.100.77"
        try:
            self.assertTrue(await download_job._try_acquire_legacy_ip_admission(ip))
            self.assertTrue(await download_job._try_acquire_legacy_ip_admission(ip))
            self.assertFalse(await download_job._try_acquire_legacy_ip_admission(ip))
            with self.assertRaises(download_job.DownloadCapacityError):
                await download_job.create_download_job("BV1xx411c7mD", 0, 80, client_ip=ip)
            download_job._release_legacy_ip_admission(ip)
            download_job._release_legacy_ip_admission(ip)
            self.assertNotIn(ip, download_job._legacy_ip_active)
        finally:
            download_job._legacy_ip_active.pop(ip, None)

    async def test_extract_download_options_and_exact_track_selection(self):
        dash_data = {
            "support_formats": [
                {"quality": 112, "new_description": "1080P+"},
                {"quality": 80, "new_description": "1080P"},
                {"quality": 64, "new_description": "720P"},
            ],
            "dash": {
                "duration": 100,
                "video": [
                    {
                        "id": 112,
                        "codecid": 7,
                        "width": 1920,
                        "height": 1080,
                        "bandwidth": 3000000,
                        "codecs": "avc1.640028",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v112.m4s",
                    },
                    {
                        "id": 80,
                        "codecid": 7,
                        "width": 1920,
                        "height": 1080,
                        "frameRate": "60",
                        "bandwidth": 2000000,
                        "codecs": "avc1.640028",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v80_avc.m4s",
                    },
                    {
                        "id": 80,
                        "codecid": 12,
                        "width": 1920,
                        "height": 1080,
                        "frameRate": "60",
                        "bandwidth": 1400000,
                        "codecs": "hev1.1.6.L150.90",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v80_hevc.m4s",
                    },
                    {
                        "id": 80,
                        "codecid": 13,
                        "width": 1920,
                        "height": 1080,
                        "frameRate": "60",
                        "bandwidth": 1100000,
                        "codecs": "av01.0.08M.08",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v80_av1.m4s",
                    },
                    {
                        "id": 64,
                        "codecid": 13,
                        "width": 1280,
                        "height": 720,
                        "bandwidth": 800000,
                        "codecs": "av01.0.08M.08",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v64_av1.m4s",
                    },
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 192000,
                        "codecs": "mp4a.40.2",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a30280.m4s",
                    },
                    {
                        "id": 30216,
                        "codecid": 0,
                        "bandwidth": 64000,
                        "codecs": "mp4a.40.5",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a30216.m4s",
                    },
                ],
                "dolby": {
                    "audio": [
                        {
                            "id": 30250,
                            "codecid": 0,
                            "bandwidth": 384000,
                            "codecs": "ec-3",
                            "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/dolby.m4s",
                        }
                    ]
                },
                "flac": {
                    "audio": {
                        "id": 30251,
                        "codecid": 0,
                        "bandwidth": 1200000,
                        "codecs": "fLaC",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/flac.m4s",
                    }
                },
            },
        }
        opts = download_track.extract_download_options(dash_data)
        self.assertEqual([v["id"] for v in opts["videos"]], [80, 80, 80, 64])
        self.assertEqual([v["codec_label"] for v in opts["videos"]], ["AV1", "HEVC", "AVC", "AV1"])
        self.assertEqual(opts["videos"][0]["description"], "1080p")
        self.assertEqual(opts["videos"][0]["size_bytes"], 13750000)
        self.assertEqual([a["id"] for a in opts["audios"]], [30251, 30250, 30280, 30216])
        self.assertEqual([a["codec_label"] for a in opts["audios"]], ["FLAC", "Dolby", "AAC", "HE-AAC"])
        self.assertEqual([a["container"] for a in opts["audios"]], ["flac", "m4a", "m4a", "m4a"])

        v_picked, a_picked = download_track._pick_download_tracks(dash_data, 80, video_cid=12)
        self.assertEqual(v_picked["codecid"], 12)
        self.assertEqual(a_picked["id"], 30280)

        flac_picked = download_track._pick_audio_track(dash_data, audio_qn=30251, audio_cid=0)
        self.assertEqual(flac_picked["id"], 30251)

        self.assertEqual(dash_fetch._lookup_track(dash_data, "audio", 30250, 0)["id"], 30250)
        self.assertEqual(dash_fetch._lookup_track(dash_data, "audio", 30251, 0)["id"], 30251)

    async def test_remux_audio_track_command_args_and_audio_job_execution(self):
        recorded_cmds = []
        fake_proc = MagicMock()
        fake_proc.returncode = 0
        fake_proc.communicate = AsyncMock(return_value=(b"", b""))

        async def capture_exec(*cmd, **kwargs):
            recorded_cmds.append(list(cmd))
            return fake_proc

        with (
            patch.object(download_track.shutil, "which", return_value="/usr/bin/ffmpeg"),
            patch.object(download_track.asyncio, "create_subprocess_exec", side_effect=capture_exec),
        ):
            await download_track._remux_audio_track("/tmp/a.m4s", "/tmp/out.m4a", is_flac=False)
            await download_track._remux_audio_track("/tmp/a.m4s", "/tmp/out.flac", is_flac=True)

        self.assertIn("-movflags", recorded_cmds[0])
        self.assertNotIn("-movflags", recorded_cmds[1])

        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 192000,
                        "codecs": "mp4a.40.2",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
            }
        }
        job = download_job._DownloadJob("BV1xx411c7mD", 0, 30280, mode="audio", audio_qn=30280, audio_cid=0)
        dl_mock = AsyncMock(return_value=128)
        remux_mock = AsyncMock()
        try:
            with (
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(download_job, "_peek_content_length", AsyncMock(return_value=128)),
                patch.object(download_job, "_download_track_file", dl_mock),
                patch.object(download_job, "_remux_audio_track", remux_mock),
            ):
                await download_job._run_dash_job(job, dash_data)
            dl_mock.assert_awaited_once()
            remux_mock.assert_awaited_once()
            self.assertEqual(job.actual_qn, 30280)
            self.assertTrue(job.filename.endswith("_0_a30280.m4a"))
            self.assertEqual(job.resolved, {"mode": "audio", "bitrate": 192, "codec": "AAC", "container": "m4a"})
        finally:
            download_job._remove_job_tmpdir(job)

    async def test_post_download_route_supports_audio_mode_and_music_ids(self):
        with (
            patch.dict(shared.appconf["site"], {"site_allow_download": True}),
            patch.dict(shared.appconf["rate_limit"], {"enabled": False}),
            patch("miku.core.csrf.is_same_origin_request", return_value=True),
            patch("miku.dash.download_job.create_download_job", new=AsyncMock(return_value="job-123")) as create_mock,
        ):
            client = app.test_client()
            resp = await client.post(
                "/download",
                form={
                    "csrf_token": "tok",
                    "id": "BV1xx411c7mD",
                    "cvid": "0",
                    "qual": "30280",
                    "mode": "audio",
                    "a_qn": "30280",
                    "a_cid": "0",
                },
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(await resp.get_json(), {"job_id": "job-123"})
            self.assertEqual(create_mock.await_args.kwargs["mode"], "audio")
            self.assertEqual(create_mock.await_args.kwargs["audio_qn"], 30280)

            resp_au = await client.post(
                "/download",
                form={"csrf_token": "tok", "id": "au12345", "cvid": "0", "qual": "0", "mode": "audio"},
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            self.assertEqual(resp_au.status_code, 200)
            self.assertEqual(await resp_au.get_json(), {"direct_url": "/proxy/video/au12345_0_0?dl=1"})

            resp_am = await client.post(
                "/download",
                form={"csrf_token": "tok", "id": "am67890", "cvid": "2", "qual": "0", "mode": "audio"},
            )
            self.assertEqual(resp_am.status_code, 302)
            self.assertEqual(resp_am.headers.get("Location"), "/proxy/video/am67890_2_0?dl=1")

            resp_vo = await client.post(
                "/download",
                form={
                    "csrf_token": "tok",
                    "id": "BV1xx411c7mD",
                    "cvid": "0",
                    "qual": "80",
                    "mode": "video_only",
                    "v_cid": "12",
                },
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            self.assertEqual(resp_vo.status_code, 200)
            self.assertEqual(create_mock.await_args.kwargs["mode"], "video_only")
            self.assertEqual(create_mock.await_args.kwargs["video_cid"], 12)

            resp_combo = await client.post(
                "/download",
                form={
                    "csrf_token": "tok",
                    "id": "BV1xx411c7mD",
                    "cvid": "0",
                    "qual": "80",
                    "mode": "video",
                    "v_cid": "12",
                    "a_qn": "30251",
                    "a_cid": "0",
                },
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            self.assertEqual(resp_combo.status_code, 200)
            self.assertEqual(create_mock.await_args.kwargs["mode"], "video")
            self.assertEqual(create_mock.await_args.kwargs["video_cid"], 12)
            self.assertEqual(create_mock.await_args.kwargs["audio_qn"], 30251)
            self.assertEqual(create_mock.await_args.kwargs["audio_cid"], 0)

    async def test_video_only_remux_and_video_flac_mkv_job(self):
        recorded_cmds = []
        fake_proc = MagicMock()
        fake_proc.returncode = 0
        fake_proc.communicate = AsyncMock(return_value=(b"", b""))

        async def capture_exec(*cmd, **kwargs):
            recorded_cmds.append(list(cmd))
            return fake_proc

        with (
            patch.object(download_track.shutil, "which", return_value="/usr/bin/ffmpeg"),
            patch.object(download_track.asyncio, "create_subprocess_exec", side_effect=capture_exec),
        ):
            await download_track._mux_tracks("/tmp/v.m4s", "/tmp/a.m4s", "/tmp/out.mp4", is_mkv=False)
            await download_track._mux_tracks("/tmp/v.m4s", "/tmp/a.m4s", "/tmp/out.mkv", is_mkv=True)
            await download_track._remux_video_track("/tmp/v.m4s", "/tmp/vo.mp4")

        self.assertIn("-movflags", recorded_cmds[0])
        self.assertNotIn("-movflags", recorded_cmds[1])
        self.assertIn("0:v:0", recorded_cmds[2])
        self.assertIn("-movflags", recorded_cmds[2])

        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 12,
                        "height": 1080,
                        "codecs": "hev1.1.6.L120.90",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v_hevc.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 192000,
                        "codecs": "mp4a.40.2",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                    }
                ],
                "flac": {
                    "audio": {
                        "id": 30251,
                        "codecid": 0,
                        "bandwidth": 1200000,
                        "codecs": "fLaC",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/flac.m4s",
                    }
                },
            }
        }

        job_vo = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode="video_only", video_cid=12)
        dl_mock = AsyncMock(return_value=256)
        remux_video_mock = AsyncMock()
        try:
            with (
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(download_job, "_peek_content_length", AsyncMock(return_value=256)),
                patch.object(download_job, "_download_track_file", dl_mock),
                patch.object(download_job, "_remux_video_track", remux_video_mock),
            ):
                await download_job._run_dash_job(job_vo, dash_data)
            dl_mock.assert_awaited_once()
            remux_video_mock.assert_awaited_once()
            self.assertTrue(job_vo.filename.endswith("_0_p80.mp4"))
            self.assertEqual(
                job_vo.resolved,
                {"mode": "video_only", "height": 1080, "codec": "HEVC", "container": "mp4"},
            )
        finally:
            download_job._remove_job_tmpdir(job_vo)

        job_mkv = download_job._DownloadJob(
            "BV1xx411c7mD", 0, 80, mode="video", video_cid=12, audio_qn=30251, audio_cid=0
        )
        dl_combo_mock = AsyncMock(return_value=256)
        mux_mock = AsyncMock()
        try:
            with (
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(download_job, "_peek_content_length", AsyncMock(return_value=256)),
                patch.object(download_job, "_download_track_file", dl_combo_mock),
                patch.object(download_job, "_mux_tracks", mux_mock),
            ):
                await download_job._run_dash_job(job_mkv, dash_data)
            self.assertEqual(dl_combo_mock.await_count, 2)
            self.assertTrue(mux_mock.await_args.kwargs["is_mkv"])
            self.assertTrue(job_mkv.filename.endswith("_0_p80.mkv"))
            self.assertEqual(
                job_mkv.resolved,
                {
                    "mode": "video",
                    "height": 1080,
                    "codec": "HEVC",
                    "audio_bitrate": 1200,
                    "audio_codec": "FLAC",
                    "container": "mkv",
                },
            )
        finally:
            download_job._remove_job_tmpdir(job_mkv)

    async def test_durl_fallback_rejects_audio_and_video_only_modes(self):
        durl_fallback_mock = AsyncMock()
        with (
            patch.dict(shared.appconf["site"], {"site_allow_download": True}),
            patch.dict(shared.appconf["rate_limit"], {"enabled": False}),
            patch.object(download_job, "_load_dash_data", AsyncMock(return_value=None)),
            patch.object(download_job, "_proxy_download_durl_fallback", durl_fallback_mock),
        ):
            client = app.test_client()
            for mode in ("audio", "video_only"):
                exp, sig = sign_download_ticket("BV1xx411c7mD", 0, 80, mode=mode)
                resp = await client.get(f"/proxy/download/BV1xx411c7mD/0/80?mode={mode}&exp={exp}&sig={sig}")
                self.assertEqual(resp.status_code, 400)
                self.assertIn("DASH", await resp.get_data(as_text=True))
            durl_fallback_mock.assert_not_awaited()

        for mode in ("audio", "video_only"):
            job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode=mode)
            with (
                patch.object(download_job, "_load_dash_data", AsyncMock(return_value=None)),
                patch.object(download_job, "_sweep_jobs", AsyncMock()),
            ):
                await download_job._run_download_job(job)
            self.assertEqual(job.state, "error")
            self.assertIn("DASH", job.error)

    async def test_dash_refresh_declines_mismatched_codecid(self):
        initial_dash = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 13,
                        "height": 1080,
                        "codecs": "av01.0.08M.08",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v_av1.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 192000,
                        "codecs": "mp4a.40.2",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                    }
                ],
            }
        }
        mismatched_codec_dash = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "height": 1080,
                        "codecs": "avc1.640032",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v_avc.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": initial_dash["dash"]["audio"],
            }
        }
        matching_codec_dash = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 13,
                        "height": 1080,
                        "codecs": "av01.0.08M.08",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v_av1_fresh.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": initial_dash["dash"]["audio"],
            }
        }

        refresh_results = []

        async def capture_download(*args, **kwargs):
            cb = kwargs.get("refresh_cb")
            if cb is not None:
                refresh_results.append(await cb())
                refresh_results.append(await cb())
            return 256

        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode="video_only", video_cid=13)
        try:
            with (
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(download_job, "_peek_content_length", AsyncMock(return_value=256)),
                patch.object(
                    download_job,
                    "_refresh_dash_data",
                    AsyncMock(side_effect=[mismatched_codec_dash, matching_codec_dash]),
                ),
                patch.object(download_job, "_download_track_file", side_effect=capture_download),
                patch.object(download_job, "_remux_video_track", AsyncMock()),
            ):
                await download_job._run_dash_job(job, initial_dash)

            self.assertIsNone(refresh_results[0])
            self.assertTrue(refresh_results[1])
            self.assertTrue(all(u.endswith("/v_av1_fresh.m4s") for u in refresh_results[1]))

            legacy_refresh_results = []

            async def capture_legacy_download(*args, **kwargs):
                cb = kwargs.get("refresh_cb")
                if cb is not None:
                    legacy_refresh_results.append(await cb())
                    legacy_refresh_results.append(await cb())
                return 256

            async def fake_remux_video(vpath, outpath, **kwargs):
                with open(outpath, "wb") as f:
                    f.write(b"ok")

            with (
                patch.dict(shared.appconf["site"], {"site_allow_download": True}),
                patch.dict(shared.appconf["rate_limit"], {"enabled": False}),
                patch.object(download_job, "_load_dash_data", AsyncMock(return_value=initial_dash)),
                patch.object(download_job, "_try_acquire_legacy_ip_admission", AsyncMock(return_value=True)),
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(download_job, "_peek_content_length", AsyncMock(return_value=256)),
                patch.object(
                    download_job,
                    "_refresh_dash_data",
                    AsyncMock(side_effect=[mismatched_codec_dash, matching_codec_dash]),
                ),
                patch.object(download_job, "_download_track_file", side_effect=capture_legacy_download),
                patch.object(download_job, "_remux_video_track", side_effect=fake_remux_video),
            ):
                client = app.test_client()
                exp, sig = sign_download_ticket("BV1xx411c7mD", 0, 80, mode="video_only", v_cid=13)
                resp = await client.get(
                    f"/proxy/download/BV1xx411c7mD/0/80?mode=video_only&v_cid=13&exp={exp}&sig={sig}"
                )
                self.assertEqual(resp.status_code, 200)

            self.assertEqual(len(legacy_refresh_results), 2)
            self.assertIsNone(legacy_refresh_results[0])
            self.assertTrue(legacy_refresh_results[1])
            self.assertTrue(all(u.endswith("/v_av1_fresh.m4s") for u in legacy_refresh_results[1]))
        finally:
            download_job._remove_job_tmpdir(job)

    async def test_refresh_track_urls_identity_mismatch_and_non_integer_guards(self):
        mismatch_id_dash = {
            "dash": {
                "video": [
                    {
                        "id": 64,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v64.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [],
            }
        }
        mismatch_cid_dash = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 12,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v80_hevc.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [],
            }
        }
        bad_id_dash = {
            "dash": {
                "video": [
                    {
                        "id": "not-an-int",
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v_bad.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [],
            }
        }
        bad_cid_dash = {
            "dash": {
                "audio": [
                    {
                        "id": 30280,
                        "codecid": object(),
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a_bad.m4s",
                    }
                ],
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v80.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
            }
        }

        with (
            patch.object(download_job, "_refresh_dash_data", AsyncMock(return_value=mismatch_id_dash)),
            patch("builtins.print") as print_mock,
        ):
            res = await download_job._refresh_track_urls("BV1xx411c7mD", 0, "video", 80, 7, 80)
        self.assertIsNone(res)
        print_mock.assert_not_called()

        with (
            patch.object(download_job, "_refresh_dash_data", AsyncMock(return_value=mismatch_cid_dash)),
            patch("builtins.print") as print_mock,
        ):
            res = await download_job._refresh_track_urls("BV1xx411c7mD", 0, "video", 80, 7, 80, job_id="job-42")
        self.assertIsNone(res)
        print_mock.assert_called_once()
        self.assertIn("job-42", print_mock.call_args.args[0])

        with (
            patch.object(download_job, "_refresh_dash_data", AsyncMock(return_value=bad_id_dash)),
            patch.object(download_job, "_lookup_track", return_value=bad_id_dash["dash"]["video"][0]),
        ):
            self.assertIsNone(await download_job._refresh_track_urls("BV1xx411c7mD", 0, "video", 80, 7, 80))

        with (
            patch.object(download_job, "_refresh_dash_data", AsyncMock(return_value=bad_cid_dash)),
            patch.object(download_job, "_lookup_track", return_value=None),
            patch.object(download_job, "_pick_audio_track", return_value=bad_cid_dash["dash"]["audio"][0]),
        ):
            self.assertIsNone(await download_job._refresh_track_urls("BV1xx411c7mD", 0, "audio", 30280, 0, 80))

    async def test_refresh_track_urls_filters_unsafe_ssrf_urls(self):
        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v_safe.m4s",
                        "backupUrl": [
                            "http://127.0.0.1/internal.m4s",
                            "https://upos-sz-mirrorhw.bilivideo.com/v_safe2.m4s",
                        ],
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [],
            }
        }

        async def fake_ssrf_check(url: str) -> bool:
            return "127.0.0.1" not in url

        with (
            patch.object(download_job, "_refresh_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(download_job, "_is_safe_dash_url_async", side_effect=fake_ssrf_check),
        ):
            urls = await download_job._refresh_track_urls("BV1xx411c7mD", 0, "video", 80, 7, 80)
        self.assertIsNotNone(urls)
        self.assertTrue(all("127.0.0.1" not in u for u in urls))
        self.assertTrue(any(u.endswith("/v_safe.m4s") for u in urls))

        with (
            patch.object(download_job, "_refresh_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=False)),
        ):
            self.assertIsNone(await download_job._refresh_track_urls("BV1xx411c7mD", 0, "video", 80, 7, 80))

    async def test_run_dash_job_cancellation_across_all_modes(self):
        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "height": 1080,
                        "codecs": "avc1.640032",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 192000,
                        "codecs": "mp4a.40.2",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                    }
                ],
            }
        }

        async def assert_cancel_event_stops_before_mux(mode: str):
            job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode=mode)

            async def cancel_during_download(*args, **kwargs):
                job.cancel_event.set()
                return 128

            try:
                with (
                    patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                    patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                    patch.object(download_job, "_peek_content_length", AsyncMock(return_value=128)),
                    patch.object(download_job, "_download_track_file", side_effect=cancel_during_download),
                    patch.object(download_job, "_remux_audio_track", AsyncMock()) as remux_a,
                    patch.object(download_job, "_remux_video_track", AsyncMock()) as remux_v,
                    patch.object(download_job, "_mux_tracks", AsyncMock()) as mux_va,
                ):
                    with self.assertRaises(download_job._JobCancelled):
                        await download_job._run_dash_job(job, dash_data)
                remux_a.assert_not_awaited()
                remux_v.assert_not_awaited()
                mux_va.assert_not_awaited()
            finally:
                download_job._remove_job_tmpdir(job)

        for mode in ("audio", "video_only", "video"):
            with self.subTest(mode=mode, case="download_cancelled_sentinel"):
                job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode=mode)
                throw_spy = MagicMock(wraps=job.throw_if_cancelled)
                job.throw_if_cancelled = throw_spy
                try:
                    with (
                        patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                        patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                        patch.object(download_job, "_peek_content_length", AsyncMock(return_value=128)),
                        patch.object(
                            download_job,
                            "_download_track_file",
                            AsyncMock(return_value=download_job._DOWNLOAD_CANCELLED),
                        ),
                    ):
                        with self.assertRaises(download_job._JobCancelled):
                            await download_job._run_dash_job(job, dash_data)
                    self.assertFalse(job.cancel_event.is_set())
                finally:
                    download_job._remove_job_tmpdir(job)

            with self.subTest(mode=mode, case="cancel_event_set_during_download"):
                await assert_cancel_event_stops_before_mux(mode)

    async def test_run_dash_job_muxing_transitions_and_temp_cleanup_across_all_modes(self):
        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "height": 1080,
                        "codecs": "avc1.640032",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/v.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 192000,
                        "codecs": "mp4a.40.2",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                    }
                ],
            }
        }

        async def run_mode_check(mode: str, expected_files: tuple[str, ...]):
            job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode=mode)
            captured_kwargs = []
            mux_observations = {}

            async def fake_download(urls, headers, proxy_url, dest_path, expected_size, label, **kwargs):
                captured_kwargs.append(kwargs)
                job.set_note("retrying mirror")
                job.speed_bps = 98765.0
                job.updated_at = 1.0
                with open(dest_path, "wb") as f:
                    f.write(b"track-bytes")
                return 11

            async def fake_mux(*args, **kwargs):
                mux_observations["state"] = job.state
                mux_observations["note"] = job.status_note
                mux_observations["speed_bps"] = job.speed_bps
                mux_observations["updated_at"] = job.updated_at
                mux_observations["files_present"] = [
                    os.path.exists(os.path.join(job.tmpdir, name)) for name in expected_files
                ]

            try:
                with (
                    patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                    patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                    patch.object(download_job, "_peek_content_length", AsyncMock(return_value=11)),
                    patch.object(download_job, "_download_track_file", side_effect=fake_download),
                    patch.object(download_job, "_remux_audio_track", side_effect=fake_mux),
                    patch.object(download_job, "_remux_video_track", side_effect=fake_mux),
                    patch.object(download_job, "_mux_tracks", side_effect=fake_mux),
                ):
                    await download_job._run_dash_job(job, dash_data)

                self.assertEqual(len(captured_kwargs), len(expected_files))
                for kw in captured_kwargs:
                    self.assertEqual(kw["progress_cb"], job.add_progress)
                    self.assertIs(kw["cancel_event"], job.cancel_event)
                    self.assertEqual(kw["note_cb"], job.set_note)
                    self.assertEqual(kw["rewind_cb"], job.rewind_progress)
                    self.assertIsNotNone(kw["refresh_cb"])

                self.assertEqual(mux_observations["state"], "muxing")
                self.assertIsNone(mux_observations["note"])
                self.assertEqual(mux_observations["speed_bps"], 0.0)
                self.assertGreater(mux_observations["updated_at"], 1.0)
                self.assertEqual(mux_observations["files_present"], [True] * len(expected_files))

                for name in expected_files:
                    self.assertFalse(os.path.exists(os.path.join(job.tmpdir, name)))
            finally:
                download_job._remove_job_tmpdir(job)

        for mode, expected_files in (
            ("audio", ("audio.m4s",)),
            ("video_only", ("video.m4s",)),
            ("video", ("video.m4s", "audio.m4s")),
        ):
            with self.subTest(mode=mode):
                await run_mode_check(mode, expected_files)

        job_err = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode="audio")
        try:
            with (
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(download_job, "_peek_content_length", AsyncMock(return_value=11)),
                patch.object(download_job, "_download_track_file", AsyncMock(return_value=11)),
                patch.object(download_job, "_remux_audio_track", AsyncMock()),
                patch.object(download_job.os, "remove", side_effect=OSError("locked")),
            ):
                await download_job._run_dash_job(job_err, dash_data)
            self.assertEqual(job_err.state, "muxing")
        finally:
            download_job._remove_job_tmpdir(job_err)

    async def test_sweep_jobs_releases_lock_and_runs_rmtree_off_event_loop(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_test_sweep_offthread_")
        loop_thread_id = threading.get_ident()
        observed = []
        real_rmtree = shutil.rmtree

        def tracking_rmtree(path, *args, **kwargs):
            observed.append((path, threading.get_ident(), download_job._jobs_lock.locked()))
            return real_rmtree(path, *args, **kwargs)

        try:
            job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
            job.state = "ready"
            job.tmpdir = tmpdir
            job.outpath = os.path.join(tmpdir, "out.mp4")
            job.disk_bytes = 1024
            job.updated_at = time.time() - download_job._JOB_READY_TTL - 10
            async with download_job._jobs_lock:
                download_job._download_jobs[job.job_id] = job

            with patch.object(download_job.shutil, "rmtree", side_effect=tracking_rmtree):
                await download_job._sweep_jobs()

            self.assertEqual(len(observed), 1)
            path, thread_id, was_locked = observed[0]
            self.assertEqual(path, tmpdir)
            self.assertNotEqual(thread_id, loop_thread_id)
            self.assertFalse(was_locked)
            self.assertIsNone(job.tmpdir)
            self.assertEqual(job.disk_bytes, 0)
            self.assertNotIn(job.job_id, download_job._download_jobs)
            self.assertFalse(os.path.exists(tmpdir))
        finally:
            real_rmtree(tmpdir, ignore_errors=True)

    async def test_sweep_jobs_resolves_missing_ready_sizes_off_event_loop_outside_lock(self):
        d1 = tempfile.mkdtemp(prefix="miku_test_stat1_")
        d2 = tempfile.mkdtemp(prefix="miku_test_stat2_")
        loop_thread_id = threading.get_ident()
        observed = []
        real_getsize = os.path.getsize

        def tracking_getsize(path):
            observed.append((path, threading.get_ident(), download_job._jobs_lock.locked()))
            return real_getsize(path)

        try:
            p1 = os.path.join(d1, "out.mp4")
            p2 = os.path.join(d2, "out.mp4")
            with open(p1, "wb") as f:
                f.write(b"a" * (2 * 1024 * 1024))
            with open(p2, "wb") as f:
                f.write(b"b" * (2 * 1024 * 1024))

            j1 = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
            j1.state = "ready"
            j1.tmpdir = d1
            j1.outpath = p1
            j1.disk_bytes = 0
            j1.updated_at -= 10

            j2 = download_job._DownloadJob("BV1xx411c7mD", 1, 80)
            j2.state = "ready"
            j2.tmpdir = d2
            j2.outpath = p2
            j2.disk_bytes = 0

            async with download_job._jobs_lock:
                download_job._download_jobs[j1.job_id] = j1
                download_job._download_jobs[j2.job_id] = j2

            with (
                patch.dict(shared.appconf["site"], {"max_download_disk_mb": 3}),
                patch.object(download_job.os.path, "getsize", side_effect=tracking_getsize),
            ):
                await download_job._sweep_jobs()

            self.assertEqual(len(observed), 2)
            for _, thread_id, was_locked in observed:
                self.assertNotEqual(thread_id, loop_thread_id)
                self.assertFalse(was_locked)
            self.assertNotIn(j1.job_id, download_job._download_jobs)
            self.assertIn(j2.job_id, download_job._download_jobs)
            self.assertEqual(j2.disk_bytes, 2 * 1024 * 1024)
            self.assertFalse(os.path.exists(d1))
            self.assertTrue(os.path.exists(d2))
        finally:
            shutil.rmtree(d1, ignore_errors=True)
            shutil.rmtree(d2, ignore_errors=True)

    async def test_sweep_jobs_allows_concurrent_lock_acquisition_during_rmtree(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_test_sweep_concurrent_")
        rmtree_started = threading.Event()
        rmtree_finished = threading.Event()
        real_rmtree = shutil.rmtree

        def slow_rmtree(path, *args, **kwargs):
            rmtree_started.set()
            time.sleep(0.08)
            try:
                return real_rmtree(path, *args, **kwargs)
            finally:
                rmtree_finished.set()

        try:
            expired_job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
            expired_job.state = "ready"
            expired_job.tmpdir = tmpdir
            expired_job.disk_bytes = 1024
            expired_job.updated_at = time.time() - download_job._JOB_READY_TTL - 10

            live_job = download_job._DownloadJob("BV1xx411c7mD", 1, 80)
            live_job.state = "ready"
            live_job.disk_bytes = 1024

            async with download_job._jobs_lock:
                download_job._download_jobs[expired_job.job_id] = expired_job
                download_job._download_jobs[live_job.job_id] = live_job

            with patch.object(download_job.shutil, "rmtree", side_effect=slow_rmtree):
                sweep_task = asyncio.create_task(download_job._sweep_jobs())
                async with asyncio.timeout(2.0):
                    while not rmtree_started.is_set():
                        await asyncio.sleep(0.002)

                found = await download_job._get_job(live_job.job_id)
                self.assertIs(found, live_job)
                self.assertFalse(rmtree_finished.is_set())

                await sweep_task

            self.assertTrue(rmtree_finished.is_set())
            self.assertFalse(os.path.exists(tmpdir))
        finally:
            real_rmtree(tmpdir, ignore_errors=True)

    async def test_sweep_jobs_shields_rmtree_from_cancellation(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_test_sweep_shield_")
        rmtree_started = threading.Event()
        rmtree_finished = threading.Event()
        real_rmtree = shutil.rmtree

        def slow_rmtree(path, *args, **kwargs):
            rmtree_started.set()
            time.sleep(0.05)
            try:
                return real_rmtree(path, *args, **kwargs)
            finally:
                rmtree_finished.set()

        try:
            expired_job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
            expired_job.state = "ready"
            expired_job.tmpdir = tmpdir
            expired_job.disk_bytes = 1024
            expired_job.updated_at = time.time() - download_job._JOB_READY_TTL - 10
            async with download_job._jobs_lock:
                download_job._download_jobs[expired_job.job_id] = expired_job

            with patch.object(download_job.shutil, "rmtree", side_effect=slow_rmtree):
                sweep_task = asyncio.create_task(download_job._sweep_jobs())
                async with asyncio.timeout(2.0):
                    while not rmtree_started.is_set():
                        await asyncio.sleep(0.002)
                sweep_task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await sweep_task

                async with asyncio.timeout(2.0):
                    while not rmtree_finished.is_set():
                        await asyncio.sleep(0.005)

            self.assertFalse(os.path.exists(tmpdir))
        finally:
            real_rmtree(tmpdir, ignore_errors=True)

    async def test_run_download_job_uses_off_thread_getsize_without_sync_exists(self):
        loop_thread_id = threading.get_ident()
        real_getsize = os.path.getsize

        def forbid_exists(_path):
            raise AssertionError("synchronous os.path.exists should not be called")

        tmpdir_missing = tempfile.mkdtemp(prefix="miku_test_missing_")
        tmpdir_ok = tempfile.mkdtemp(prefix="miku_test_present_")
        try:
            seen_threads = []

            def tracking_getsize(path):
                seen_threads.append(threading.get_ident())
                return real_getsize(path)

            missing_job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)

            async def fake_missing_durl(j):
                j.tmpdir = tmpdir_missing
                j.outpath = os.path.join(tmpdir_missing, "does_not_exist.mp4")

            with (
                patch.object(download_job, "_load_dash_data", AsyncMock(return_value={})),
                patch.object(download_job, "_run_durl_job", fake_missing_durl),
                patch.object(download_job, "_sweep_jobs", AsyncMock()),
                patch.object(download_job.os.path, "exists", side_effect=forbid_exists),
                patch.object(download_job.os.path, "getsize", side_effect=tracking_getsize),
            ):
                await download_job._run_download_job(missing_job)

            self.assertEqual(missing_job.state, "error")
            self.assertIn("finished file missing", missing_job.error)
            self.assertEqual(len(seen_threads), 1)
            self.assertNotEqual(seen_threads[0], loop_thread_id)

            seen_threads.clear()
            ok_job = download_job._DownloadJob("BV1xx411c7mD", 1, 80)
            ok_path = os.path.join(tmpdir_ok, "out.mp4")

            async def fake_ok_durl(j):
                j.tmpdir = tmpdir_ok
                j.outpath = ok_path
                with open(ok_path, "wb") as f:
                    f.write(b"0123456789")

            with (
                patch.object(download_job, "_load_dash_data", AsyncMock(return_value={})),
                patch.object(download_job, "_run_durl_job", fake_ok_durl),
                patch.object(download_job, "_sweep_jobs", AsyncMock()),
                patch.object(download_job.os.path, "exists", side_effect=forbid_exists),
                patch.object(download_job.os.path, "getsize", side_effect=tracking_getsize),
            ):
                await download_job._run_download_job(ok_job)

            self.assertEqual(ok_job.state, "ready")
            self.assertEqual(ok_job.disk_bytes, 10)
            self.assertEqual(len(seen_threads), 1)
            self.assertNotEqual(seen_threads[0], loop_thread_id)
        finally:
            shutil.rmtree(tmpdir_missing, ignore_errors=True)
            shutil.rmtree(tmpdir_ok, ignore_errors=True)

    async def test_download_file_closes_handle_off_thread_in_async_and_abrupt_cancel(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_test_dl_close_")
        outpath = os.path.join(tmpdir, "out.mp4")
        with open(outpath, "wb") as f:
            f.write(b"video-payload")

        loop_thread_id = threading.get_ident()
        real_open = open

        class _TrackingFile:
            def __init__(self, fh, close_threads, closed_evt):
                self._fh = fh
                self._close_threads = close_threads
                self._closed_evt = closed_evt

            def read(self, n=-1):
                return self._fh.read(n)

            def close(self):
                self._close_threads.append(threading.get_ident())
                try:
                    return self._fh.close()
                finally:
                    self._closed_evt.set()

        try:
            job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
            job.state = "ready"
            job.actual_qn = 80
            job.tmpdir = tmpdir
            job.outpath = outpath
            job.disk_bytes = os.path.getsize(outpath)
            async with download_job._jobs_lock:
                download_job._download_jobs[job.job_id] = job

            async_close_threads = []
            async_closed = threading.Event()

            def tracking_open_async(path, mode="r", *args, **kwargs):
                fh = real_open(path, mode, *args, **kwargs)
                if path == outpath and mode == "rb":
                    return _TrackingFile(fh, async_close_threads, async_closed)
                return fh

            with patch("builtins.open", side_effect=tracking_open_async):
                async with app.test_request_context(f"/download/file/{job.job_id}"):
                    resp = await download_job.download_file(job.job_id)
                data = b"".join([c async for c in resp.response])

            self.assertEqual(data, b"video-payload")
            self.assertTrue(async_closed.is_set())
            self.assertEqual(len(async_close_threads), 1)
            self.assertNotEqual(async_close_threads[0], loop_thread_id)
            self.assertEqual(job.active_streams, 0)

            abrupt_close_threads = []
            abrupt_closed = threading.Event()

            def tracking_open_abrupt(path, mode="r", *args, **kwargs):
                fh = real_open(path, mode, *args, **kwargs)
                if path == outpath and mode == "rb":
                    return _TrackingFile(fh, abrupt_close_threads, abrupt_closed)
                return fh

            async def open_without_consuming():
                async with app.test_request_context(f"/download/file/{job.job_id}"):
                    return await download_job.download_file(job.job_id)

            with patch("builtins.open", side_effect=tracking_open_abrupt):
                child = asyncio.create_task(open_without_consuming())
                await child
                async with asyncio.timeout(2.0):
                    while not abrupt_closed.is_set():
                        await asyncio.sleep(0.005)

            self.assertEqual(len(abrupt_close_threads), 1)
            self.assertNotEqual(abrupt_close_threads[0], loop_thread_id)
            self.assertEqual(job.active_streams, 0)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    async def test_proxy_download_rejects_unsigned_tampered_and_expired_tickets(self):
        load_dash = AsyncMock()
        acquire_ip = AsyncMock()
        mkdtemp_mock = MagicMock()
        dl_track = AsyncMock()
        mux_tracks = AsyncMock()

        valid_exp, valid_sig = sign_download_ticket(
            "BV1xx411c7mD", 0, 80, mode="video", v_cid=13, a_qn=30280, a_cid=0, title="Demo"
        )
        expired_exp, expired_sig = sign_download_ticket("BV1xx411c7mD", 0, 80, exp=1)

        bad_urls = [
            "/proxy/download/BV1xx411c7mD/0/80",
            f"/proxy/download/BV1xx411c7mD/0/80?exp={valid_exp}",
            f"/proxy/download/BV1xx411c7mD/0/80?sig={valid_sig}",
            f"/proxy/download/BV1xx411c7mD/0/80?exp=notanint&sig={valid_sig}",
            f"/proxy/download/BV1yy411c7mD/0/80?mode=video&v_cid=13&a_qn=30280&a_cid=0&title=Demo&exp={valid_exp}&sig={valid_sig}",
            f"/proxy/download/BV1xx411c7mD/0/80?mode=video&v_cid=7&a_qn=30280&a_cid=0&title=Demo&exp={valid_exp}&sig={valid_sig}",
            f"/proxy/download/BV1xx411c7mD/0/80?mode=video&v_cid=13&a_qn=30216&a_cid=0&title=Demo&exp={valid_exp}&sig={valid_sig}",
            f"/proxy/download/BV1xx411c7mD/0/80?mode=video&v_cid=13&a_qn=30280&a_cid=1&title=Demo&exp={valid_exp}&sig={valid_sig}",
            f"/proxy/download/BV1xx411c7mD/0/80?mode=video&v_cid=13&a_qn=30280&a_cid=0&title=Evil&exp={valid_exp}&sig={valid_sig}",
            f"/proxy/download/BV1xx411c7mD/0/112?mode=video&v_cid=13&a_qn=30280&a_cid=0&title=Demo&exp={valid_exp}&sig={valid_sig}",
            f"/proxy/download/BV1xx411c7mD/0/80?mode=video&v_cid=13&a_qn=30280&a_cid=0&title=Demo&exp={valid_exp + 60}&sig={valid_sig}",
            f"/proxy/download/BV1xx411c7mD/0/80?exp={valid_exp}&sig={expired_sig}",
            f"/proxy/download/BV1xx411c7mD/0/80?exp={expired_exp}&sig={expired_sig}",
        ]

        with (
            patch.dict(shared.appconf["site"], {"site_allow_download": True}),
            patch.dict(shared.appconf["rate_limit"], {"enabled": False}),
            patch.object(download_job, "_load_dash_data", load_dash),
            patch.object(download_job, "_try_acquire_legacy_ip_admission", acquire_ip),
            patch.object(download_job.tempfile, "mkdtemp", mkdtemp_mock),
            patch.object(download_job, "_download_track_file", dl_track),
            patch.object(download_job, "_mux_tracks", mux_tracks),
        ):
            client = app.test_client()
            for url in bad_urls:
                with self.subTest(url=url):
                    resp = await client.get(url)
                    self.assertEqual(resp.status_code, 403)

        load_dash.assert_not_awaited()
        acquire_ip.assert_not_awaited()
        mkdtemp_mock.assert_not_called()
        dl_track.assert_not_awaited()
        mux_tracks.assert_not_awaited()

    async def test_dash_download_lazy_ssrf_and_concurrent_peeks_in_video_mode(self):
        from types import SimpleNamespace
        from urllib.parse import urlparse

        from miku.dash.stream import _DASH_EAGER_SSRF_LIMIT, _dash_candidate_urls

        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "height": 1080,
                        "codecs": "avc1.640032",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/1/2/v.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 128000,
                        "codecs": "mp4a.40.2",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/1/2/a.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
            }
        }
        v_candidates = _dash_candidate_urls(dash_data["dash"]["video"][0])
        a_candidates = _dash_candidate_urls(dash_data["dash"]["audio"][0])
        self.assertGreater(len(v_candidates), _DASH_EAGER_SSRF_LIMIT * 2)
        self.assertGreater(len(a_candidates), _DASH_EAGER_SSRF_LIMIT * 2)

        ssrf_v_started = asyncio.Event()
        ssrf_a_started = asyncio.Event()
        ssrf_v_urls: list[str] = []
        ssrf_a_urls: list[str] = []

        async def overlapping_ssrf(url: str) -> bool:
            path = urlparse(url).path
            if path.endswith("/v.m4s"):
                ssrf_v_urls.append(url)
                ssrf_v_started.set()
                async with asyncio.timeout(2.0):
                    await ssrf_a_started.wait()
            elif path.endswith("/a.m4s"):
                ssrf_a_urls.append(url)
                ssrf_a_started.set()
                async with asyncio.timeout(2.0):
                    await ssrf_v_started.wait()
            return True

        peek_v_started = asyncio.Event()
        peek_a_started = asyncio.Event()
        peek_verified_sets: list[set[str] | None] = []
        dl_verified_sets: list[set[str] | None] = []
        observed_states: list[tuple[str, int]] = []

        async def overlapping_open(url: str, headers: dict, proxy_url: str):
            path = urlparse(url).path
            if path.endswith("/v.m4s"):
                peek_v_started.set()
                async with asyncio.timeout(2.0):
                    await peek_a_started.wait()
                return FakeCdnConnection(), SimpleNamespace(
                    status_code=206, headers={"content-range": "bytes 0-0/1000"}
                )
            peek_a_started.set()
            async with asyncio.timeout(2.0):
                await peek_v_started.wait()
            return FakeCdnConnection(), SimpleNamespace(status_code=206, headers={"content-range": "bytes 0-0/250"})

        orig_peek = download_job._peek_content_length

        async def spy_peek(*args, **kwargs):
            peek_verified_sets.append(kwargs.get("verified_safe_urls"))
            return await orig_peek(*args, **kwargs)

        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode="video")

        async def fake_dl(*args, **kwargs):
            dl_verified_sets.append(kwargs.get("verified_safe_urls"))
            observed_states.append((job.state, job.total_bytes))
            return 100

        try:
            with (
                patch.object(download_job, "_is_safe_dash_url_async", side_effect=overlapping_ssrf),
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_open_cdn_track", side_effect=overlapping_open),
                patch.object(download_job, "_peek_content_length", side_effect=spy_peek),
                patch.object(download_job, "_download_track_file", side_effect=fake_dl),
                patch.object(download_job, "_mux_tracks", AsyncMock(return_value=None)),
            ):
                await download_job._run_dash_job(job, dash_data)
        finally:
            if job.tmpdir and os.path.isdir(job.tmpdir):
                shutil.rmtree(job.tmpdir, ignore_errors=True)

        self.assertEqual(len(ssrf_v_urls), _DASH_EAGER_SSRF_LIMIT)
        self.assertEqual(len(ssrf_a_urls), _DASH_EAGER_SSRF_LIMIT)
        self.assertEqual(job.total_bytes, 1250)
        self.assertTrue(all(st == "downloading" and tb == 1250 for st, tb in observed_states))
        self.assertEqual(len(peek_verified_sets), 2)
        self.assertTrue(all(isinstance(s, set) and len(s) == _DASH_EAGER_SSRF_LIMIT for s in peek_verified_sets))
        self.assertEqual(len(dl_verified_sets), 2)
        self.assertTrue(all(isinstance(s, set) and len(s) == _DASH_EAGER_SSRF_LIMIT for s in dl_verified_sets))

        ssrf_v_started.clear()
        ssrf_a_started.clear()
        ssrf_v_urls.clear()
        ssrf_a_urls.clear()
        peek_v_started.clear()
        peek_a_started.clear()
        proxy_dl_verified: list[set[str] | None] = []

        async def fake_proxy_dl(urls, headers, proxy_url, dest, expected_size, label, **kwargs):
            proxy_dl_verified.append(kwargs.get("verified_safe_urls"))
            with open(dest, "wb") as f:
                f.write(b"x")
            return 1

        async def fake_mux(_v, _a, outpath, **_kwargs):
            with open(outpath, "wb") as f:
                f.write(b"mp4")

        exp, sig = sign_download_ticket("BV1xx411c7mD", 0, 80)
        with (
            patch.object(download_job, "downloads_allowed", return_value=True),
            patch.object(download_job, "_load_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(download_job, "_is_safe_dash_url_async", side_effect=overlapping_ssrf),
            patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(download_job, "_open_cdn_track", side_effect=overlapping_open),
            patch.object(download_job, "_download_track_file", side_effect=fake_proxy_dl),
            patch.object(download_job, "_mux_tracks", side_effect=fake_mux),
        ):
            async with app.test_request_context(f"/proxy/download/BV1xx411c7mD/0/80?exp={exp}&sig={sig}"):
                resp = await download_job.proxy_download("BV1xx411c7mD", 0, 80)
            self.assertEqual(resp.status_code, 200)
            async for _ in resp.response:
                pass

        self.assertEqual(len(ssrf_v_urls), _DASH_EAGER_SSRF_LIMIT)
        self.assertEqual(len(ssrf_a_urls), _DASH_EAGER_SSRF_LIMIT)
        self.assertEqual(len(proxy_dl_verified), 2)
        self.assertTrue(all(isinstance(s, set) and len(s) == _DASH_EAGER_SSRF_LIMIT for s in proxy_dl_verified))

        refresh_checked: list[str] = []

        async def count_refresh_ssrf(url: str) -> bool:
            refresh_checked.append(url)
            return True

        with (
            patch.object(download_job, "_refresh_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(download_job, "_is_safe_dash_url_async", side_effect=count_refresh_ssrf),
        ):
            refreshed = await download_job._refresh_track_urls("BV1xx411c7mD", 0, "video", 80, 7, 80)
        self.assertIsNotNone(refreshed)
        self.assertEqual(len(refresh_checked), _DASH_EAGER_SSRF_LIMIT)

    async def test_lazy_ssrf_validation_on_fallback_mirrors_rejects_unsafe_hosts(self):
        from types import SimpleNamespace
        from urllib.parse import urlparse

        import miku.dash.download_track as download_track
        import miku.dash.stream as dash_stream
        from miku.media.stream import CdnConnectError

        mirrors = [f"https://mirror-{i}.bilivideo.com/upgcxcode/1/2/v.m4s" for i in range(8)]
        verified = set(mirrors[:6])
        unsafe_host = "mirror-6.bilivideo.com"
        safe_fallback_host = "mirror-7.bilivideo.com"
        opened_hosts: list[str] = []
        checked_hosts: list[str] = []

        async def fake_ssrf(url: str) -> bool:
            host = urlparse(url).hostname or ""
            checked_hosts.append(host)
            return host != unsafe_host

        async def fake_open(url: str, headers: dict, proxy_url: str):
            host = urlparse(url).hostname or ""
            opened_hosts.append(host)
            if host == safe_fallback_host:
                return FakeCdnConnection(), SimpleNamespace(
                    status_code=206, headers={"content-range": "bytes 0-0/4096"}
                )
            return FakeCdnConnection(), SimpleNamespace(status_code=503, headers={})

        with (
            patch.object(download_job, "_is_safe_dash_url_async", side_effect=fake_ssrf),
            patch.object(download_job, "_open_cdn_track", side_effect=fake_open),
        ):
            size = await download_job._peek_content_length(mirrors, {}, "", verified_safe_urls=verified)

        self.assertEqual(size, 4096)
        self.assertEqual(checked_hosts, [unsafe_host, safe_fallback_host])
        self.assertNotIn(unsafe_host, opened_hosts)
        self.assertIn(safe_fallback_host, opened_hosts)
        self.assertIn(mirrors[7], verified)
        self.assertNotIn(mirrors[6], verified)

        to_file_verified = {mirrors[0]}
        to_file_checked: list[str] = []
        to_file_attempted: list[str] = []

        async def fake_track_ssrf(url: str) -> bool:
            host = urlparse(url).hostname or ""
            to_file_checked.append(host)
            return host != unsafe_host

        async def fake_fetch_attempt(url, *args, **kwargs):
            host = urlparse(url).hostname or ""
            to_file_attempted.append(host)
            if host == "mirror-0.bilivideo.com":
                raise CdnConnectError("edge down")
            return 128, None, "done"

        with (
            patch.object(download_track, "_is_safe_dash_url_async", side_effect=fake_track_ssrf),
            patch.object(download_track, "_fetch_track_attempt", side_effect=fake_fetch_attempt),
            patch.object(download_track, "_await_track_retry", AsyncMock(return_value="retry")),
        ):
            written = await download_track._download_track_to_file(
                [mirrors[0], mirrors[6], mirrors[7]],
                {},
                "",
                "/tmp/unused.m4s",
                verified_safe_urls=to_file_verified,
            )

        self.assertEqual(written, 128)
        self.assertEqual(to_file_checked, [unsafe_host, safe_fallback_host])
        self.assertNotIn(unsafe_host, to_file_attempted)
        self.assertIn(safe_fallback_host, to_file_attempted)

        seg_verified = {mirrors[0]}
        seg_checked: list[str] = []
        seg_attempted: list[str] = []

        async def fake_stream_ssrf(url: str) -> bool:
            host = urlparse(url).hostname or ""
            seg_checked.append(host)
            return host != unsafe_host

        async def fake_stream_attempt(url: str, headers: dict, proxy_url: str, timeout: float = 4.0):
            host = urlparse(url).hostname or ""
            seg_attempted.append(host)
            if host == "mirror-0.bilivideo.com":
                raise CdnConnectError("edge down")
            return FakeCdnConnection(chunks=[b"abcd"]), SimpleNamespace(
                status_code=206,
                headers={"content-range": "bytes 0-3/4", "content-length": "4"},
            )

        tmpdir = tempfile.mkdtemp(prefix="miku_seg_ssrf_")
        try:
            dest = os.path.join(tmpdir, "seg.m4s")
            with (
                patch.object(dash_stream, "_is_safe_dash_url_async", side_effect=fake_stream_ssrf),
                patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_stream_attempt),
            ):
                seg_written = await download_track._download_track_file(
                    [mirrors[0], mirrors[6], mirrors[7]],
                    {},
                    "",
                    dest,
                    4,
                    "seg-ssrf",
                    verified_safe_urls=seg_verified,
                )
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

        self.assertEqual(seg_written, 4)
        self.assertEqual(seg_checked, [unsafe_host, safe_fallback_host])
        self.assertNotIn(unsafe_host, seg_attempted)
        self.assertIn(safe_fallback_host, seg_attempted)

    async def test_concurrent_peek_cancellation_and_oversize_guards(self):
        from types import SimpleNamespace
        from urllib.parse import urlparse

        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "height": 1080,
                        "codecs": "avc1.640032",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/1/2/v.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
                "audio": [
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 128000,
                        "codecs": "mp4a.40.2",
                        "baseUrl": "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/1/2/a.m4s",
                        "SegmentBase": {"Initialization": "0-10", "indexRange": "11-20"},
                    }
                ],
            }
        }

        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode="video")
        peeks_started = 0
        both_in_flight = asyncio.Event()

        async def slow_open(url: str, headers: dict, proxy_url: str):
            nonlocal peeks_started
            peeks_started += 1
            if peeks_started >= 2:
                both_in_flight.set()
            await asyncio.sleep(10.0)
            return None, None

        async def cancel_once_in_flight():
            async with asyncio.timeout(2.0):
                await both_in_flight.wait()
            job.cancel_event.set()

        cancel_task = asyncio.create_task(cancel_once_in_flight())
        try:
            with (
                patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_open_cdn_track", side_effect=slow_open),
            ):
                with self.assertRaises(download_job._JobCancelled):
                    async with asyncio.timeout(2.0):
                        await download_job._run_dash_job(job, dash_data)
            await cancel_task
        finally:
            if not cancel_task.done():
                cancel_task.cancel()
            if job.tmpdir and os.path.isdir(job.tmpdir):
                shutil.rmtree(job.tmpdir, ignore_errors=True)

        huge_bytes = download_job._max_download_track_bytes() + 1024

        async def oversize_open(url: str, headers: dict, proxy_url: str):
            if urlparse(url).path.endswith("/v.m4s"):
                return FakeCdnConnection(), SimpleNamespace(
                    status_code=206, headers={"content-range": f"bytes 0-0/{huge_bytes}"}
                )
            return FakeCdnConnection(), SimpleNamespace(status_code=206, headers={"content-range": "bytes 0-0/256"})

        oversize_job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode="video")
        try:
            with (
                patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(download_job, "_open_cdn_track", side_effect=oversize_open),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    await download_job._run_dash_job(oversize_job, dash_data)
                self.assertIn(f"{download_job._max_download_size_mb()} MB", str(ctx.exception))
        finally:
            if oversize_job.tmpdir and os.path.isdir(oversize_job.tmpdir):
                shutil.rmtree(oversize_job.tmpdir, ignore_errors=True)

        dl_mock = AsyncMock()
        exp, sig = sign_download_ticket("BV1xx411c7mD", 0, 80)
        with (
            patch.object(download_job, "downloads_allowed", return_value=True),
            patch.object(download_job, "_load_dash_data", AsyncMock(return_value=dash_data)),
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(download_job, "_open_cdn_track", side_effect=oversize_open),
            patch.object(download_job, "_download_track_file", dl_mock),
        ):
            async with app.test_request_context(f"/proxy/download/BV1xx411c7mD/0/80?exp={exp}&sig={sig}"):
                resp = await download_job.proxy_download("BV1xx411c7mD", 0, 80)
        self.assertEqual(resp.status_code, 413)
        dl_mock.assert_not_awaited()


class TestDownloadsAllowed(unittest.TestCase):
    def test_downloads_allowed_variants(self):
        self.assertTrue(downloads_allowed({"site": {"site_allow_download": True}}))
        self.assertFalse(downloads_allowed({"site": {"site_allow_download": False}}))
        self.assertTrue(downloads_allowed({"site": {"site_allow_download": "true"}}))
        self.assertTrue(downloads_allowed({"site": {"site_allow_download": " True "}}))
        self.assertFalse(downloads_allowed({"site": {"site_allow_download": "false"}}))
        self.assertFalse(downloads_allowed({"site": {"site_allow_download": "0"}}))
        self.assertTrue(downloads_allowed({}))

        with patch.dict(os.environ, {"SITE_ALLOW_DOWNLOAD": "false"}):
            conf = get_default_config()
            self.assertFalse(downloads_allowed(conf))

        with patch.dict(shared.appconf["site"], {"site_allow_download": False}):
            self.assertFalse(shared.downloads_allowed())


class TestAudioBareIdDownloadRedirect(unittest.IsolatedAsyncioTestCase):
    async def test_dl_redirect_accepts_bare_numeric_audio_ids_and_rejects_invalid(self):
        client = app.test_client()
        with patch("miku.core.csrf.is_same_origin_request", return_value=True):
            resp_xhr = await client.post(
                "/download",
                form={"id": "12345", "cvid": "0", "qual": "0", "csrf_token": "tok"},
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            self.assertEqual(resp_xhr.status_code, 200)
            self.assertEqual(await resp_xhr.get_json(), {"direct_url": "/proxy/video/12345_0_0?dl=1"})

            resp_form = await client.post(
                "/download",
                form={"id": "12345", "cvid": "0", "qual": "0", "csrf_token": "tok"},
            )
            self.assertEqual(resp_form.status_code, 302)
            self.assertEqual(resp_form.headers.get("Location"), "/proxy/video/12345_0_0?dl=1")

            for bad_id in ("0", "au0", "am0", "1" * 21, "abc123"):
                with self.subTest(bad_id=bad_id):
                    resp_bad = await client.post(
                        "/download",
                        form={"id": bad_id, "cvid": "0", "qual": "0", "csrf_token": "tok"},
                    )
                    self.assertEqual(resp_bad.status_code, 400)


class TestStreamTrackBodyWriteBatching(unittest.IsolatedAsyncioTestCase):
    async def test_batches_writes_to_1mib_and_reports_progress_per_chunk(self):
        import miku.dash.download_track as dt_mod

        class _FakeConn:
            def __init__(self, chunks):
                self._chunks = chunks

            async def iter_chunks(self):
                for c in self._chunks:
                    yield c

        class _RecorderFile:
            def __init__(self):
                self.writes: list[bytes] = []

            def write(self, data):
                assert isinstance(data, bytes)
                self.writes.append(data)
                return len(data)

        chunk_size = 256 * 1024
        chunks = [bytes([i % 256]) * chunk_size for i in range(9)]  # 2.25 MiB -> 3 writes (1 MiB, 1 MiB, 256 KiB)
        rec = _RecorderFile()
        progress: list[int] = []
        total, outcome = await dt_mod._stream_track_body(
            _FakeConn(chunks), rec, 0, 10 * 1024 * 1024, progress.append, None
        )
        self.assertEqual(outcome, "done")
        self.assertEqual(total, 9 * chunk_size)
        self.assertEqual(progress, [chunk_size] * 9)
        self.assertEqual([len(w) for w in rec.writes], [1024 * 1024, 1024 * 1024, 256 * 1024])
        self.assertEqual(b"".join(rec.writes), b"".join(chunks))

    async def test_flushes_pending_before_raising_track_cut_and_enforces_max_bytes_and_cancel(self):
        import miku.dash.download_track as dt_mod
        from miku.dash.common import _TrackCut
        from miku.media.stream import CdnProtocolError

        class _CuttingConn:
            async def iter_chunks(self):
                yield b"aaaa"
                yield b"bbbb"
                raise CdnProtocolError("cut mid-stream")

        class _RecorderFile:
            def __init__(self):
                self.writes: list[bytes] = []

            def write(self, data):
                assert isinstance(data, bytes)
                self.writes.append(data)
                return len(data)

        rec = _RecorderFile()
        with self.assertRaises(_TrackCut) as ctx:
            await dt_mod._stream_track_body(_CuttingConn(), rec, 10, 1024, None, None)
        self.assertEqual(ctx.exception.total, 18)
        self.assertEqual(rec.writes, [b"aaaabbbb"])

        # Oversize check includes pending bytes
        class _TwoChunkConn:
            async def iter_chunks(self):
                yield b"123456"
                yield b"789012"

        rec2 = _RecorderFile()
        total, outcome = await dt_mod._stream_track_body(_TwoChunkConn(), rec2, 0, 10, None, None)
        self.assertEqual(outcome, "fatal")
        self.assertEqual(total, 0)
        self.assertEqual(rec2.writes, [])

        # Cancel event returns cancelled without flushing
        cancel = asyncio.Event()
        cancel.set()
        rec3 = _RecorderFile()
        total_c, outcome_c = await dt_mod._stream_track_body(_TwoChunkConn(), rec3, 5, 100, None, cancel)
        self.assertEqual(outcome_c, "cancelled")
        self.assertEqual(total_c, 5)
        self.assertEqual(rec3.writes, [])

    async def test_open_cdn_track_bounds_handshake_timeout_and_notes_bad_mirror(self):
        import miku.dash.common as dash_common
        import miku.dash.download_track as dt_mod

        dash_common._mirror_health.clear()
        url = "https://upos-sz-mirrorbad.bilivideo.com/upgcxcode/v.m4s"
        captured_read_timeouts: list[float] = []

        class _HangingConn:
            def __init__(self, target_url, headers=None, proxy_url=None, pinned_ips=None, read_timeout=30.0):
                captured_read_timeouts.append(read_timeout)
                self.closed = False

            async def connect(self):
                await asyncio.sleep(10)

            async def close(self):
                self.closed = True

        with (
            patch.object(
                dash_common,
                "_resolve_safe_dash_ips",
                AsyncMock(return_value=("upos-sz-mirrorbad.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(dt_mod, "CdnConnection", _HangingConn),
            patch.object(dt_mod, "_note_mirror_bad") as mock_bad,
        ):
            with self.assertRaises(TimeoutError):
                await dt_mod._open_cdn_track(url, {}, None, attempt_timeout=0.02, read_timeout=12.5)
        self.assertEqual(captured_read_timeouts, [12.5])
        mock_bad.assert_called_once_with("upos-sz-mirrorbad.bilivideo.com")

        # CancelledError must NOT mark mirror bad
        class _CancelConn:
            def __init__(self, *args, **kwargs):
                self.closed = False

            async def connect(self):
                raise asyncio.CancelledError()

            async def close(self):
                self.closed = True

        with (
            patch.object(
                dash_common,
                "_resolve_safe_dash_ips",
                AsyncMock(return_value=("upos-sz-mirrorbad.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(dt_mod, "CdnConnection", _CancelConn),
            patch.object(dt_mod, "_note_mirror_bad") as mock_bad2,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await dt_mod._open_cdn_track(url, {}, None, attempt_timeout=1.0)
        mock_bad2.assert_not_called()

    async def test_peek_content_length_orders_healthy_mirrors_respects_budget_and_durl_cancel(self):
        import miku.dash.common as dash_common

        dash_common._mirror_health.clear()
        bad_url = "https://upos-sz-mirrorbad.bilivideo.com/upgcxcode/v.m4s"
        good_url = "https://upos-sz-mirrorgood.bilivideo.com/upgcxcode/v.m4s"
        extra_url = "https://upos-sz-mirrorextra.bilivideo.com/upgcxcode/v.m4s"
        dash_common._note_mirror_bad("upos-sz-mirrorbad.bilivideo.com")

        tried: list[str] = []

        async def fake_open(url, headers, proxy_url, cancel_event=None, **kwargs):
            tried.append(url)
            if url == good_url:
                conn = MagicMock()
                conn.close = AsyncMock()
                rh = MagicMock(status_code=206, headers={"content-range": "bytes 0-0/4096"})
                return conn, rh
            raise TimeoutError("timed out")

        with (
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(download_job, "_open_cdn_track_cancellable", side_effect=fake_open),
        ):
            size = await download_job._peek_content_length([bad_url, good_url], {}, None)
        self.assertEqual(size, 4096)
        self.assertEqual(tried, [good_url])

        # Budget cap stops after _PEEK_MIN_MIRRORS when total budget is exceeded
        tried.clear()
        dash_common._mirror_health.clear()
        clock = iter([0.0, 0.0, 1.0, 20.0, 25.0])

        async def fake_all_fail(url, headers, proxy_url, cancel_event=None, **kwargs):
            tried.append(url)
            raise TimeoutError("slow")

        with (
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(download_job, "_open_cdn_track_cancellable", side_effect=fake_all_fail),
            patch.object(download_job.time, "monotonic", side_effect=lambda: next(clock, 30.0)),
        ):
            size_none = await download_job._peek_content_length([bad_url, good_url, extra_url], {}, None)
        self.assertEqual(size_none, 0)
        self.assertEqual(len(tried), download_job._PEEK_MIN_MIRRORS)

        # _run_durl_job passes cancel_event=job.cancel_event to _peek_content_length
        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80, mode="video")
        peek_mock = AsyncMock(side_effect=download_job._JobCancelled("stop"))
        with (
            patch.object(download_job, "_make_video", return_value=MagicMock()),
            patch.object(
                download_job,
                "video_get_dash_for_qn",
                AsyncMock(return_value={"durl": [{"url": good_url, "size": 0}]}),
            ),
            patch.object(download_job, "_resolve_durl_download", AsyncMock(return_value=(good_url, 80, ".mp4"))),
            patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(download_job, "_peek_content_length", peek_mock),
            patch.object(download_job.tempfile, "mkdtemp", return_value="/tmp/miku_dl_test_noop"),
        ):
            with self.assertRaises(download_job._JobCancelled):
                await download_job._run_durl_job(job)
        self.assertIs(peek_mock.await_args.kwargs.get("cancel_event"), job.cancel_event)

    async def test_segmented_keepalive_timeout_cancel_and_connection_close_non_banking(self):
        import miku.dash.stream as dash_stream
        from miku.media.stream import CdnConnection, CdnResponse

        def _resp(start: int, end: int, total: int, *, connection: str | None = None) -> CdnResponse:
            r = CdnResponse()
            r.status_code = 206
            r.headers = {
                "content-length": str(end - start + 1),
                "content-range": f"bytes {start}-{end}/{total}",
            }
            if connection is not None:
                r.headers["connection"] = connection
            return r

        tmpdir = tempfile.mkdtemp(prefix="miku_test_ka_seg_")
        try:
            url = "https://upos-sz-mirrorcos.bilivideo.com/track.m4s"

            # 1. Stalled keep-alive next_request times out, closes socket, and fails over
            async def _hang_next(_h):
                await asyncio.sleep(5.0)

            stalled_conn = MagicMock(_connected=True, _keep_alive_allowed=True, _writer=None, _reader=None)
            stalled_conn.close = AsyncMock()
            stalled_conn.next_request = AsyncMock(side_effect=_hang_next)
            fresh_conn = MagicMock(_connected=True, _keep_alive_allowed=True, _writer=None, _reader=None)
            fresh_conn.close = AsyncMock()
            failover_calls = []

            async def fake_failover_timeout(
                pending, seg_headers, proxy_url, seg_label, orig_range, seg_done, span, **kw
            ):
                failover_calls.append(orig_range)
                if len(failover_calls) == 1:
                    return stalled_conn, url, _resp(0, 7, 16)
                return fresh_conn, url, _resp(8, 15, 16)

            async def fake_yield(conn):
                yield b"12345678"

            dest1 = os.path.join(tmpdir, "out1.m4s")
            with (
                patch.object(download_track, "_DOWNLOAD_SEGMENT_SIZE", 8),
                patch.object(download_track, "DASH_ATTEMPT_TIMEOUT", 0.03),
                patch.object(download_track, "_pace_delay", return_value=0.0),
                patch.object(download_track, "_failover_dash_conn", side_effect=fake_failover_timeout),
                patch.object(download_track, "_yield_dash_body", side_effect=fake_yield),
            ):
                written = await download_track._download_track_segmented(
                    [url], {}, None, dest1, 16, "test-ka-timeout", cancel_event=asyncio.Event()
                )
            self.assertEqual(written, 16)
            self.assertEqual(len(failover_calls), 2)
            stalled_conn.next_request.assert_awaited_once()
            stalled_conn.close.assert_awaited()

            # 2. cancel_event set during stalled keep-alive next_request cancels promptly and closes socket
            cancel_ev = asyncio.Event()
            cancel_ka_conn = MagicMock(_connected=True, _keep_alive_allowed=True, _writer=None, _reader=None)
            cancel_ka_conn.close = AsyncMock()
            entered_next = asyncio.Event()

            async def slow_next(_h):
                entered_next.set()
                await asyncio.sleep(5.0)

            cancel_ka_conn.next_request = AsyncMock(side_effect=slow_next)

            async def fake_failover_cancel(*args, **kwargs):
                return cancel_ka_conn, url, _resp(0, 7, 16)

            dest2 = os.path.join(tmpdir, "out2.m4s")
            with (
                patch.object(download_track, "_DOWNLOAD_SEGMENT_SIZE", 8),
                patch.object(download_track, "DASH_ATTEMPT_TIMEOUT", 5.0),
                patch.object(download_track, "_pace_delay", return_value=0.0),
                patch.object(download_track, "_failover_dash_conn", side_effect=fake_failover_cancel),
                patch.object(download_track, "_yield_dash_body", side_effect=fake_yield),
            ):
                task = asyncio.create_task(
                    download_track._download_track_segmented(
                        [url], {}, None, dest2, 16, "test-ka-cancel", cancel_event=cancel_ev
                    )
                )
                await asyncio.wait_for(entered_next.wait(), timeout=1.0)
                cancel_ev.set()
                result = await asyncio.wait_for(task, timeout=1.0)
            self.assertEqual(result, download_track._DOWNLOAD_CANCELLED)
            cancel_ka_conn.close.assert_awaited()

            # 3. Connection: close response is not banked for keep-alive reuse
            close_conn1 = MagicMock(_connected=True, _keep_alive_allowed=True, _writer=None, _reader=None)
            close_conn1.close = AsyncMock()
            close_conn1.next_request = AsyncMock(side_effect=AssertionError("must not reuse Connection: close"))
            close_conn2 = MagicMock(_connected=True, _keep_alive_allowed=True, _writer=None, _reader=None)
            close_conn2.close = AsyncMock()
            close_failovers = []

            async def fake_failover_close(pending, seg_headers, proxy_url, seg_label, orig_range, seg_done, span, **kw):
                close_failovers.append(orig_range)
                if len(close_failovers) == 1:
                    return close_conn1, url, _resp(0, 7, 16, connection="close")
                return close_conn2, url, _resp(8, 15, 16, connection="close")

            dest3 = os.path.join(tmpdir, "out3.m4s")
            with (
                patch.object(download_track, "_DOWNLOAD_SEGMENT_SIZE", 8),
                patch.object(download_track, "_pace_delay", return_value=0.0),
                patch.object(download_track, "_failover_dash_conn", side_effect=fake_failover_close),
                patch.object(download_track, "_yield_dash_body", side_effect=fake_yield),
            ):
                written_close = await download_track._download_track_segmented(
                    [url], {}, None, dest3, 16, "test-conn-close"
                )
            self.assertEqual(written_close, 16)
            self.assertEqual(len(close_failovers), 2)
            close_conn1.next_request.assert_not_awaited()

            # 4. CdnConnection.read_response_headers bounds silent peer when read_timeout is None
            async def _hang_readline():
                await asyncio.sleep(5.0)

            from miku.media.stream import CdnTimeoutError

            conn = CdnConnection(url, connect_timeout=0.03, read_timeout=None, pinned_ips=("93.184.216.34",))
            fake_reader = MagicMock()
            fake_reader.readline = AsyncMock(side_effect=_hang_readline)
            conn._reader = fake_reader
            with self.assertRaises(CdnTimeoutError):
                await conn.read_response_headers()
            self.assertFalse(
                dash_stream._dash_conn_bankable(object(), _resp(0, 7, 16, connection="keep-alive, close"), 8)
            )

            # 5. Dual Transfer-Encoding + Content-Length 206 is neither exact length-framed nor reused
            dual_resp = _resp(0, 7, 16)
            dual_resp.headers["transfer-encoding"] = "chunked"
            self.assertFalse(download_track._has_exact_content_length(dual_resp, 8))

            dual_conn1 = MagicMock(_connected=True, _keep_alive_allowed=False, _writer=None, _reader=None)
            dual_conn1.close = AsyncMock()
            dual_conn1.next_request = AsyncMock(side_effect=AssertionError("must not reuse dual-framed socket"))
            dual_conn2 = MagicMock(_connected=True, _keep_alive_allowed=True, _writer=None, _reader=None)
            dual_conn2.close = AsyncMock()
            dual_conn2.next_request = AsyncMock(side_effect=AssertionError("must not reuse non-live socket"))
            dual_conn3 = MagicMock(_connected=True, _keep_alive_allowed=True, _writer=None, _reader=None)
            dual_conn3.close = AsyncMock()
            dual_failovers = []

            async def fake_failover_dual(pending, seg_headers, proxy_url, seg_label, orig_range, seg_done, span, **kw):
                dual_failovers.append(orig_range)
                if len(dual_failovers) == 1:
                    r = _resp(0, 7, 16)
                    r.headers["transfer-encoding"] = "chunked"
                    return dual_conn1, url, r
                if orig_range == "bytes=0-7":
                    return dual_conn2, url, _resp(0, 7, 16)
                return dual_conn3, url, _resp(8, 15, 16)

            async def fake_yield_dual(conn, *args, **kwargs):
                yield b"x" * 8
                if conn is dual_conn2:
                    conn._keep_alive_allowed = False

            dest4 = os.path.join(tmpdir, "out4.m4s")
            with (
                patch.object(download_track, "_DOWNLOAD_SEGMENT_SIZE", 8),
                patch.object(download_track, "_pace_delay", return_value=0.0),
                patch.object(download_track, "_await_track_retry", AsyncMock(return_value="retry")),
                patch.object(download_track, "_failover_dash_conn", side_effect=fake_failover_dual),
                patch.object(download_track, "_yield_dash_body", side_effect=fake_yield_dual),
            ):
                written_dual = await download_track._download_track_segmented(
                    [url], {}, None, dest4, 16, "test-dual-framed"
                )
            self.assertEqual(written_dual, 16)
            self.assertEqual(dual_failovers, ["bytes=0-7", "bytes=0-7", "bytes=8-15"])
            dual_conn1.next_request.assert_not_awaited()
            dual_conn2.next_request.assert_not_awaited()
            with open(dest4, "rb") as f:
                self.assertEqual(len(f.read()), 16)

            # 6. Socket banked after segment 0 goes dead between segments -> rejected by liveness check before next_request
            seg0_writer = MagicMock()
            seg0_writer.is_closing.return_value = False
            seg0_reader = MagicMock()
            seg0_reader.at_eof.return_value = False
            seg0_reader._buffer = b""
            ka_banked_conn = MagicMock(
                _connected=True,
                _keep_alive_allowed=True,
                _writer=seg0_writer,
                _reader=seg0_reader,
            )
            ka_banked_conn.close = AsyncMock()
            ka_banked_conn.next_request = AsyncMock(side_effect=AssertionError("must not reuse dead banked socket"))
            seg1_conn = MagicMock(_connected=True, _keep_alive_allowed=True, _writer=None, _reader=None)
            seg1_conn.close = AsyncMock()
            liveness_failovers = []

            async def fake_failover_liveness(
                pending, seg_headers, proxy_url, seg_label, orig_range, seg_done, span, **kw
            ):
                liveness_failovers.append(orig_range)
                if orig_range == "bytes=0-7":
                    return ka_banked_conn, url, _resp(0, 7, 16)
                return seg1_conn, url, _resp(8, 15, 16)

            async def fake_yield_liveness(conn, *args, **kwargs):
                yield b"y" * 8

            def kill_banked_conn_between_segments(_slow_streak):
                seg0_reader.at_eof.return_value = True
                return 0.0

            dest5 = os.path.join(tmpdir, "out5.m4s")
            with (
                patch.object(download_track, "_DOWNLOAD_SEGMENT_SIZE", 8),
                patch.object(download_track, "_pace_delay", side_effect=kill_banked_conn_between_segments),
                patch.object(download_track, "_await_track_retry", AsyncMock(return_value="retry")),
                patch.object(download_track, "_failover_dash_conn", side_effect=fake_failover_liveness),
                patch.object(download_track, "_yield_dash_body", side_effect=fake_yield_liveness),
            ):
                written_liveness = await download_track._download_track_segmented(
                    [url], {}, None, dest5, 16, "test-banked-goes-dead"
                )
            self.assertEqual(written_liveness, 16)
            self.assertEqual(liveness_failovers, ["bytes=0-7", "bytes=8-15"])
            ka_banked_conn.next_request.assert_not_awaited()
            ka_banked_conn.close.assert_awaited_once()
            with open(dest5, "rb") as f:
                self.assertEqual(len(f.read()), 16)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    async def test_cancel_download_job_and_evict_jobs_locked_cancel_blocked_tasks_and_release_resources(self):
        tmpdir = tempfile.mkdtemp(prefix="miku_dl_cancel_test_")
        entered_worker = asyncio.Event()
        fake_proc = MagicMock()
        fake_proc.returncode = None
        fake_proc.kill = MagicMock()

        async def blocked_load_dash(_vid, _idx):
            entered_worker.set()
            await asyncio.sleep(60.0)

        slots_before = download_job._job_slots._value
        job = download_job._DownloadJob("BV1xx411c7mD", 0, 80)
        job.tmpdir = tmpdir
        job.ffmpeg_proc = fake_proc
        async with download_job._jobs_lock:
            download_job._download_jobs[job.job_id] = job

        with patch.object(download_job, "_load_dash_data", side_effect=blocked_load_dash):
            job.task = asyncio.create_task(download_job._run_download_job(job))
            await asyncio.wait_for(entered_worker.wait(), timeout=1.0)
            self.assertEqual(download_job._job_slots._value, slots_before - 1)

            status = await download_job.cancel_download_job(job.job_id)
            self.assertIsNotNone(status)
            await asyncio.wait_for(job.task, timeout=1.0)

        self.assertEqual(job.state, "cancelled")
        self.assertTrue(job.cancel_event.is_set())
        fake_proc.kill.assert_called()
        self.assertEqual(download_job._job_slots._value, slots_before)
        self.assertFalse(os.path.exists(tmpdir))

        # _evict_jobs_locked cancels stalled active job tasks
        stalled_entered = asyncio.Event()
        stalled_cancelled = asyncio.Event()

        async def stalled_task_fn():
            stalled_entered.set()
            try:
                await asyncio.sleep(60.0)
            except asyncio.CancelledError:
                stalled_cancelled.set()
                raise

        stalled_job = download_job._DownloadJob("BV1xx411c7mD", 1, 80)
        stalled_job.state = "downloading"
        stalled_job.updated_at = time.time() - download_job._JOB_STALL_TIMEOUT - 10.0
        stalled_job.task = asyncio.create_task(stalled_task_fn())
        await asyncio.wait_for(stalled_entered.wait(), timeout=1.0)

        async with download_job._jobs_lock:
            download_job._download_jobs[stalled_job.job_id] = stalled_job
            download_job._evict_jobs_locked()

        await asyncio.wait_for(stalled_cancelled.wait(), timeout=1.0)
        self.assertTrue(stalled_job.cancel_event.is_set())
        with self.assertRaises(asyncio.CancelledError):
            await stalled_job.task


if __name__ == "__main__":
    unittest.main()
