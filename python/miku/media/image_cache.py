# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import hashlib
import os
import tempfile
import time
import uuid


class ImageCache:
    """High-performance local disk cache for proxied images.

    Stores images on disk to eliminate upstream Bilibili CDN fetches on repeat views.
    Protects against state-actor scrapers, traffic floods, and CDN IP rate limits.
    """

    def __init__(
        self,
        cache_dir: str | None = None,
        max_size_bytes: int | None = None,
        ttl_seconds: int | None = None,
        atime_update_interval: int = 3600,
        max_pending_writes: int = 128,
        max_pending_bytes: int = 32 * 1024 * 1024,
        max_concurrent_writes: int = 8,
    ):
        if cache_dir is None:
            cache_dir = os.environ.get("IMAGE_CACHE_DIR", os.path.join("data", "img_cache"))
        self.cache_dir = os.path.abspath(cache_dir)

        if max_size_bytes is None:
            max_mb = int(os.environ.get("IMAGE_CACHE_MAX_SIZE_MB", 2048))
            max_size_bytes = max_mb * 1024 * 1024
        self.max_size_bytes = max_size_bytes

        if ttl_seconds is None:
            ttl_days = int(os.environ.get("IMAGE_CACHE_TTL_DAYS", 7))
            ttl_seconds = ttl_days * 86400
        self.ttl_seconds = ttl_seconds
        self.atime_update_interval = atime_update_interval
        self.max_pending_writes = max(1, int(max_pending_writes))
        self.max_pending_bytes = max(1, int(max_pending_bytes))
        self.max_concurrent_writes = max(1, int(max_concurrent_writes))

        self._op_counter = 0
        self._prune_lock = asyncio.Lock()
        self._prune_tasks: set[asyncio.Task] = set()
        self._pending_writes: dict[str, tuple[bytes, str]] = {}
        self._pending_write_bytes = 0
        self._write_tasks: set[asyncio.Task] = set()
        self._write_semaphore = asyncio.Semaphore(self.max_concurrent_writes)
        self._closed = False
        self._ensure_writable()

    def _ensure_writable(self) -> None:
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            test_file = os.path.join(self.cache_dir, f".write_test_{uuid.uuid4().hex}.tmp")
            with open(test_file, "w") as f:
                f.write("test")
            os.remove(test_file)
        except OSError as e:
            print(f"[ImageCache] Warning: cache_dir {self.cache_dir} is not writable ({e}).")
            fallback = os.path.join(tempfile.gettempdir(), "miku_img_cache")
            print(f"[ImageCache] Falling back to writable temp directory: {fallback}")
            self.cache_dir = fallback
            os.makedirs(self.cache_dir, exist_ok=True)

    def _url_to_key(self, url: str) -> str:
        """Derive a safe filesystem key from a URL using SHA-256."""
        return hashlib.sha256(url.encode()).hexdigest()

    def _get_path(self, key: str) -> str:
        return os.path.join(self.cache_dir, f"{key}.cache")

    def _get_sync(self, path: str) -> tuple[bytes, str] | None:
        try:
            with open(path, "rb") as f:
                st = os.fstat(f.fileno())
                raw = f.read()
        except FileNotFoundError:
            return None
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            return None

        try:
            parts = raw.split(b"\n\n", 1)
            if len(parts) != 2:
                try:
                    os.remove(path)
                except OSError:
                    pass
                return None

            header, body = parts
            header_lines = header.split(b"\n")
            if len(header_lines) < 2:
                try:
                    os.remove(path)
                except OSError:
                    pass
                return None

            content_type = header_lines[0].decode("utf-8", errors="replace")
            created_at = int(header_lines[1].decode("ascii", errors="replace"))

            now = time.time()
            if now - created_at > self.ttl_seconds:
                try:
                    os.remove(path)
                except OSError:
                    pass
                return None

            if now - st.st_atime >= self.atime_update_interval:
                try:
                    os.utime(path, (now, now))
                except OSError:
                    pass

            return body, content_type
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            return None

    async def get(self, url: str) -> tuple[bytes, str] | None:
        """Retrieve cached image content and content-type.

        Returns (content, content_type) on hit, or None on miss or expiration.
        """
        key = self._url_to_key(url)
        pending = self._pending_writes.get(key)
        if pending is not None:
            return pending
        path = self._get_path(key)
        return await asyncio.to_thread(self._get_sync, path)

    def _set_sync(self, tmp_path: str, target_path: str, payload: bytes) -> None:
        try:
            with open(tmp_path, "wb") as f:
                f.write(payload)
            os.replace(tmp_path, target_path)
        except Exception:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    async def set(self, url: str, content: bytes, content_type: str) -> None:
        """Atomically cache an image with its content-type and creation timestamp."""
        key = self._url_to_key(url)
        target_path = self._get_path(key)
        tmp_path = os.path.join(self.cache_dir, f"{key}.{uuid.uuid4().hex}.tmp")

        header = f"{content_type}\n{int(time.time())}\n\n".encode()
        payload = header + content

        try:
            await asyncio.to_thread(self._set_sync, tmp_path, target_path, payload)

            self._op_counter += 1
            if self._op_counter >= 100:
                self._op_counter = 0
                if not self._closed:
                    task = asyncio.create_task(self.prune_if_needed())
                    self._prune_tasks.add(task)
                    task.add_done_callback(self._prune_tasks.discard)
        except Exception as e:
            print(f"[ImageCache] Failed to write cache for {url}: {e}")

    async def _write_behind(self, key: str, url: str, content: bytes, content_type: str) -> None:
        try:
            async with self._write_semaphore:
                await self.set(url, content, content_type)
        finally:
            removed = self._pending_writes.pop(key, None)
            if removed is not None:
                self._pending_write_bytes = max(0, self._pending_write_bytes - len(removed[0]))

    def schedule_set(self, url: str, content: bytes, content_type: str) -> bool:
        """Schedule a bounded write-behind disk cache write off the request path."""
        if self._closed:
            return False
        key = self._url_to_key(url)
        if key in self._pending_writes:
            return True
        payload_len = len(content)
        if len(self._write_tasks) >= self.max_pending_writes:
            return False
        if self._pending_write_bytes + payload_len > self.max_pending_bytes:
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        self._pending_writes[key] = (content, content_type)
        self._pending_write_bytes += payload_len
        task = loop.create_task(self._write_behind(key, url, content, content_type))
        self._write_tasks.add(task)
        task.add_done_callback(self._write_tasks.discard)
        return True

    async def drain_writes(self) -> None:
        """Wait for all currently scheduled background write tasks to complete."""
        tasks = list(self._write_tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        """Cancel and drain any pending background write and prune tasks."""
        self._closed = True
        tasks = [*self._write_tasks, *self._prune_tasks]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._write_tasks.clear()
        self._prune_tasks.clear()
        self._pending_writes.clear()
        self._pending_write_bytes = 0

    async def prune_if_needed(self) -> None:
        """Prune oldest cache files if total disk usage exceeds max_size_bytes."""
        async with self._prune_lock:
            try:
                removed = await asyncio.to_thread(self._prune_sync)
                if removed:
                    print(f"[ImageCache] Pruned {removed} cache files")
            except Exception as e:
                print(f"[ImageCache] Pruning error: {e}")

    def _prune_sync(self) -> int:
        """Synchronous LRU prune, always run in a worker thread.

        ``os.scandir`` + ``stat`` over the whole cache is tens of thousands of
        syscalls; running it on the event loop froze every in-flight DASH
        fragment stream for the duration (measured 0.2s at 60k files).
        """
        entries = []
        total_size = 0

        with os.scandir(self.cache_dir) as scan_it:
            for entry in scan_it:
                if not entry.name.endswith(".cache"):
                    continue
                try:
                    if not entry.is_file():
                        continue
                    stat = entry.stat()
                except OSError:
                    continue
                total_size += stat.st_size
                entries.append((stat.st_atime, stat.st_size, entry.path))

        if total_size <= self.max_size_bytes:
            return 0

        # Target 80% of max_size_bytes
        target_size = int(self.max_size_bytes * 0.8)
        entries.sort(key=lambda x: x[0])  # oldest first

        removed = 0
        for _timestamp, size, file_path in entries:
            try:
                os.remove(file_path)
                removed += 1
                total_size -= size
            except FileNotFoundError:
                total_size -= size
            except OSError:
                continue
            if total_size <= target_size:
                break
        return removed


# Global default image cache instance
image_cache = ImageCache()
