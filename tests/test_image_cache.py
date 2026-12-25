# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import os
import shutil
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from miku.core.url_signing import sign_pic_target
from miku.media.image_cache import ImageCache
from miku.media.proxy import render_proxy_pic


class TestImageCache(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="miku_test_img_cache_")
        self.cache = ImageCache(cache_dir=self.test_dir, max_size_bytes=1024 * 1024, ttl_seconds=3600)

    async def asyncTearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    async def test_cache_miss_returns_none(self):
        result = await self.cache.get("https://i0.hdslb.com/bfs/nonexistent.jpg")
        self.assertIsNone(result)

    async def test_cache_set_and_get_roundtrip(self):
        url = "https://i0.hdslb.com/bfs/archive/test.jpg"
        content = b"\xff\xd8\xff\xe0\x00\x10JFIFimagecontent"
        content_type = "image/jpeg"

        await self.cache.set(url, content, content_type)
        cached = await self.cache.get(url)

        self.assertIsNotNone(cached)
        cached_content, cached_type = cached
        self.assertEqual(cached_content, content)
        self.assertEqual(cached_type, content_type)

    async def test_cache_ttl_expiration(self):
        # Cache with 10 second TTL (avoid flakiness if event loop pauses)
        short_cache = ImageCache(cache_dir=self.test_dir, max_size_bytes=1024 * 1024, ttl_seconds=10)
        url = "https://i0.hdslb.com/bfs/archive/expire.jpg"
        content = b"image_data"

        await short_cache.set(url, content, "image/jpeg")
        # Immediately available
        self.assertIsNotNone(await short_cache.get(url))

        # Manually backdate the file's timestamp in the cache header
        key = short_cache._url_to_key(url)
        path = os.path.join(self.test_dir, f"{key}.cache")
        # Format: content_type\ncreated_at\n\ncontent
        old_data = b"image/jpeg\n" + str(int(time.time()) - 100).encode() + b"\n\nimage_data"
        with open(path, "wb") as f:
            f.write(old_data)

        # Should now be expired and return None
        self.assertIsNone(await short_cache.get(url))

    async def test_corrupted_cache_file_recovers_gracefully(self):
        url = "https://i0.hdslb.com/bfs/archive/corrupt.jpg"
        key = self.cache._url_to_key(url)
        path = os.path.join(self.test_dir, f"{key}.cache")

        # Write invalid/corrupt data without the expected format
        with open(path, "wb") as f:
            f.write(b"garbage-no-newline")

        # Must return None instead of raising an exception
        result = await self.cache.get(url)
        self.assertIsNone(result)

    async def test_pruning_runs_off_the_event_loop(self):
        """scandir/stat over the whole cache must not run on the loop thread.

        It is tens of thousands of syscalls (~0.2s at 60k files); on the event
        loop it froze every in-flight DASH fragment stream.
        """
        import threading

        prune_threads = []
        original = ImageCache._prune_sync

        def recording_prune(self):
            prune_threads.append(threading.current_thread())
            return original(self)

        with patch.object(ImageCache, "_prune_sync", recording_prune):
            await self.cache.prune_if_needed()

        self.assertEqual(len(prune_threads), 1)
        self.assertIsNot(prune_threads[0], threading.current_thread())

    async def test_cache_quota_pruning(self):
        # Cache limited to 500 bytes
        tiny_cache = ImageCache(cache_dir=self.test_dir, max_size_bytes=500, ttl_seconds=3600)

        # Store 5 items of 150 bytes each (total 750 bytes > 500 bytes)
        for i in range(5):
            url = f"https://i0.hdslb.com/bfs/archive/pic_{i}.jpg"
            data = b"X" * 150
            await tiny_cache.set(url, data, "image/jpeg")
            await asyncio.sleep(0.01)  # ensure different timestamps

        # Force a prune
        await tiny_cache.prune_if_needed()

        # The oldest items should be pruned to keep total size under limit
        total_size = sum(
            os.path.getsize(os.path.join(self.test_dir, f)) for f in os.listdir(self.test_dir) if f.endswith(".cache")
        )
        self.assertLessEqual(total_size, 500)

    async def test_prune_skips_file_deleted_between_scandir_and_stat(self):
        tiny_cache = ImageCache(cache_dir=self.test_dir, max_size_bytes=150, ttl_seconds=3600)
        for name, size in (("a.cache", 100), ("b.cache", 100), ("c.cache", 100)):
            with open(os.path.join(self.test_dir, name), "wb") as f:
                f.write(b"X" * size)

        real_scandir = os.scandir

        class _RacingEntry:
            def __init__(self, inner, delete_before_stat: bool):
                self._inner = inner
                self._delete_before_stat = delete_before_stat

            @property
            def name(self):
                return self._inner.name

            @property
            def path(self):
                return self._inner.path

            def is_file(self):
                return self._inner.is_file()

            def stat(self):
                if self._delete_before_stat and os.path.exists(self._inner.path):
                    os.remove(self._inner.path)
                return self._inner.stat()

        class _RacingScanDir:
            def __init__(self, path):
                self._ctx = real_scandir(path)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return self._ctx.__exit__(*args)

            def __iter__(self):
                for entry in self._ctx:
                    yield _RacingEntry(entry, entry.name == "a.cache")

        with patch("miku.media.image_cache.os.scandir", side_effect=_RacingScanDir):
            await tiny_cache.prune_if_needed()

        remaining = [f for f in os.listdir(self.test_dir) if f.endswith(".cache")]
        total_size = sum(os.path.getsize(os.path.join(self.test_dir, f)) for f in remaining)
        self.assertLessEqual(total_size, 150)
        self.assertNotIn("a.cache", remaining)

    async def test_unwritable_directory_falls_back_gracefully(self):
        # Create a read-only directory
        ro_dir = os.path.join(self.test_dir, "readonly_cache")
        os.makedirs(ro_dir, mode=0o555)

        cache = ImageCache(cache_dir=ro_dir)
        # Should detect unwritable directory and fall back to a writable temp directory
        url = "https://i0.hdslb.com/bfs/archive/fallback.jpg"
        content = b"fallback_test_image"
        await cache.set(url, content, "image/jpeg")

        cached = await cache.get(url)
        self.assertIsNotNone(cached)
        self.assertEqual(cached[0], content)

    async def test_prune_tasks_tracked_and_cancelled_on_close(self):
        gate = asyncio.Event()
        started = asyncio.Event()
        cancelled = False

        async def slow_prune():
            nonlocal cancelled
            started.set()
            try:
                await gate.wait()
            except asyncio.CancelledError:
                cancelled = True
                raise

        self.cache._op_counter = 99
        with patch.object(self.cache, "prune_if_needed", side_effect=slow_prune):
            await self.cache.set("https://i0.hdslb.com/bfs/prune_track.jpg", b"abc", "image/jpeg")
            await started.wait()
            self.assertEqual(len(self.cache._prune_tasks), 1)
            await self.cache.close()

        self.assertTrue(cancelled)
        self.assertEqual(len(self.cache._prune_tasks), 0)

        # Further ops after close() must not spawn new prune tasks
        self.cache._op_counter = 99
        with patch.object(self.cache, "prune_if_needed", side_effect=slow_prune) as mock_prune:
            await self.cache.set("https://i0.hdslb.com/bfs/after_close.jpg", b"def", "image/jpeg")
            mock_prune.assert_not_called()
        self.assertEqual(len(self.cache._prune_tasks), 0)

    async def test_fs_metadata_calls_run_off_event_loop_thread(self):
        import threading

        loop_tid = threading.get_ident()
        observed: list[tuple[str, int]] = []

        orig_replace = os.replace
        orig_utime = os.utime
        orig_remove = os.remove

        def track_replace(src, dst):
            observed.append(("replace", threading.get_ident()))
            return orig_replace(src, dst)

        def track_utime(path, times=None):
            observed.append(("utime", threading.get_ident()))
            return orig_utime(path, times)

        def track_remove(path):
            observed.append(("remove", threading.get_ident()))
            return orig_remove(path)

        url = "https://i0.hdslb.com/bfs/offload_test.jpg"
        cache_path = self.cache._get_path(self.cache._url_to_key(url))
        with (
            patch("miku.media.image_cache.os.replace", side_effect=track_replace),
            patch("miku.media.image_cache.os.utime", side_effect=track_utime),
            patch("miku.media.image_cache.os.remove", side_effect=track_remove),
        ):
            await self.cache.set(url, b"payload", "image/jpeg")

            stale_time = time.time() - self.cache.atime_update_interval - 10
            orig_utime(cache_path, (stale_time, stale_time))

            hit = await self.cache.get(url)
            self.assertEqual(hit, (b"payload", "image/jpeg"))

            with open(cache_path, "wb") as f:
                f.write(b"image/jpeg\n1\n\npayload")
            miss = await self.cache.get(url)
            self.assertIsNone(miss)

        calls_by_op = {op for op, _ in observed}
        self.assertTrue({"replace", "utime", "remove"}.issubset(calls_by_op))
        for op, tid in observed:
            self.assertNotEqual(tid, loop_tid, f"os.{op} ran on event loop thread")

    async def test_single_to_thread_dispatch_per_get_and_set(self):
        url = "https://i0.hdslb.com/bfs/single_dispatch.jpg"
        orig_to_thread = asyncio.to_thread
        dispatch_count = 0

        async def counting_to_thread(func, /, *args, **kwargs):
            nonlocal dispatch_count
            dispatch_count += 1
            return await orig_to_thread(func, *args, **kwargs)

        with patch("miku.media.image_cache.asyncio.to_thread", side_effect=counting_to_thread):
            await self.cache.set(url, b"payload", "image/jpeg")
            self.assertEqual(dispatch_count, 1)

            dispatch_count = 0
            hit = await self.cache.get(url)
            self.assertEqual(hit, (b"payload", "image/jpeg"))
            self.assertEqual(dispatch_count, 1)

            dispatch_count = 0
            miss = await self.cache.get("https://i0.hdslb.com/bfs/missing_single_dispatch.jpg")
            self.assertIsNone(miss)
            self.assertEqual(dispatch_count, 1)

    async def test_atime_update_throttled_until_interval_elapsed(self):
        url = "https://i0.hdslb.com/bfs/atime_throttle.jpg"
        await self.cache.set(url, b"payload", "image/jpeg")
        cache_path = self.cache._get_path(self.cache._url_to_key(url))
        orig_utime = os.utime

        with patch("miku.media.image_cache.os.utime", side_effect=orig_utime) as mock_utime:
            self.assertEqual(await self.cache.get(url), (b"payload", "image/jpeg"))
            mock_utime.assert_not_called()

            stale_time = time.time() - self.cache.atime_update_interval - 10
            orig_utime(cache_path, (stale_time, stale_time))

            self.assertEqual(await self.cache.get(url), (b"payload", "image/jpeg"))
            self.assertEqual(mock_utime.call_count, 1)

            self.assertEqual(await self.cache.get(url), (b"payload", "image/jpeg"))
            self.assertEqual(mock_utime.call_count, 1)

    async def test_schedule_set_serves_from_pending_writes_and_drains_to_disk(self):
        import threading

        loop = asyncio.get_running_loop()
        gate = threading.Event()
        started = asyncio.Event()
        orig_set_sync = self.cache._set_sync

        def blocked_set_sync(tmp_path, target_path, payload):
            loop.call_soon_threadsafe(started.set)
            gate.wait(timeout=5.0)
            return orig_set_sync(tmp_path, target_path, payload)

        url = "https://i0.hdslb.com/bfs/write_behind.jpg"
        with patch.object(self.cache, "_set_sync", side_effect=blocked_set_sync):
            scheduled = self.cache.schedule_set(url, b"pending-bytes", "image/jpeg")
            self.assertTrue(scheduled)
            await asyncio.wait_for(started.wait(), timeout=2.0)

            hit = await self.cache.get(url)
            self.assertEqual(hit, (b"pending-bytes", "image/jpeg"))

            gate.set()
            await self.cache.drain_writes()

        self.assertEqual(len(self.cache._pending_writes), 0)
        self.assertEqual(self.cache._pending_write_bytes, 0)
        disk_hit = await self.cache.get(url)
        self.assertEqual(disk_hit, (b"pending-bytes", "image/jpeg"))

    async def test_schedule_set_enforces_caps_and_close_cancels_pending_writes(self):
        gate = asyncio.Event()
        started = asyncio.Event()

        async def slow_set(url, content, content_type):
            started.set()
            await gate.wait()

        capped = ImageCache(
            cache_dir=self.test_dir,
            max_pending_writes=2,
            max_pending_bytes=10,
            max_concurrent_writes=1,
        )
        with patch.object(capped, "set", side_effect=slow_set):
            self.assertTrue(capped.schedule_set("https://i0.hdslb.com/bfs/1.jpg", b"12345", "image/jpeg"))
            await asyncio.wait_for(started.wait(), timeout=2.0)
            self.assertFalse(capped.schedule_set("https://i0.hdslb.com/bfs/big.jpg", b"123456", "image/jpeg"))
            self.assertTrue(capped.schedule_set("https://i0.hdslb.com/bfs/2.jpg", b"12345", "image/jpeg"))
            self.assertFalse(capped.schedule_set("https://i0.hdslb.com/bfs/3.jpg", b"1", "image/jpeg"))

            await capped.close()

        self.assertEqual(len(capped._write_tasks), 0)
        self.assertEqual(len(capped._pending_writes), 0)
        self.assertEqual(capped._pending_write_bytes, 0)
        self.assertFalse(capped.schedule_set("https://i0.hdslb.com/bfs/after.jpg", b"1", "image/jpeg"))


class TestProxyPicDiskCacheIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="miku_test_proxy_cache_")

    async def asyncTearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    async def test_proxy_pic_caches_on_first_request_and_hits_on_second(self):
        custom_cache = ImageCache(cache_dir=self.test_dir)

        # Mock transport returning image bytes
        mock_send = AsyncMock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "image/jpeg"},
                content=b"\xff\xd8\xff\xe0\x00\x10JFIFfirstfetch",
            )
        )
        mock_client = AsyncMock()
        mock_client.build_request = httpx.AsyncClient().build_request
        mock_client.send = mock_send

        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.image_cache", custom_cache),
            patch("miku.state.Network.get_image_client", new=AsyncMock(return_value=mock_client)),
        ):
            url_path = sign_pic_target("i0.hdslb.com/bfs/archive/hit_test.jpg")

            # 1. First request: Cache MISS -> fetches from upstream and schedules disk write
            resp1 = await render_proxy_pic(url_path)
            self.assertEqual(resp1.status_code, 200)
            self.assertEqual(resp1.headers.get("X-Cache"), "MISS")
            self.assertEqual(await resp1.get_data(), b"\xff\xd8\xff\xe0\x00\x10JFIFfirstfetch")
            self.assertEqual(mock_send.call_count, 1)

            # Drain background write and verify file exists in disk cache
            await custom_cache.drain_writes()
            cached_files = [f for f in os.listdir(self.test_dir) if f.endswith(".cache")]
            self.assertEqual(len(cached_files), 1)

            # 2. Second request: Cache HIT -> served from disk, upstream NOT called!
            resp2 = await render_proxy_pic(url_path)
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(resp2.headers.get("X-Cache"), "HIT")
            self.assertEqual(await resp2.get_data(), b"\xff\xd8\xff\xe0\x00\x10JFIFfirstfetch")
            # Upstream send count should still be 1!
            self.assertEqual(mock_send.call_count, 1)


if __name__ == "__main__":
    unittest.main()
