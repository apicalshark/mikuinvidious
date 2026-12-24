from __future__ import annotations

import asyncio
import contextlib
import os
import struct
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import miku.dash.common as dash_common
import miku.dash.stream as dash_stream
import miku.dash.warmup as dash_warmup
import miku.media.stream as media_stream
from fake_cdn import FakeCdnConnection
from miku.app import app
from miku.core.config import get_default_config, load_config
from miku.core.url_signing import sign_dash_track_url


def _fake_resp(status_code: int = 206, headers: dict[str, str] | None = None):
    return SimpleNamespace(status_code=status_code, headers=headers or {})


def _build_sidx_box(
    *,
    version: int = 0,
    first_offset: int = 0,
    ref_sizes: list[int] | None = None,
    ref_types: list[int] | None = None,
) -> bytes:
    sizes = ref_sizes or [1000, 2000]
    types = ref_types or [0] * len(sizes)
    payload = bytearray()
    payload.extend(struct.pack(">I", (version << 24)))
    payload.extend(struct.pack(">II", 1, 1000))
    if version == 0:
        payload.extend(struct.pack(">II", 0, first_offset))
    else:
        payload.extend(struct.pack(">QQ", 0, first_offset))
    payload.extend(struct.pack(">HH", 0, len(sizes)))
    for rtype, rsize in zip(types, sizes, strict=True):
        word0 = ((rtype & 1) << 31) | (rsize & 0x7FFFFFFF)
        payload.extend(struct.pack(">III", word0, 1000, 0x90000000))
    total_size = 8 + len(payload)
    return struct.pack(">I4s", total_size, b"sidx") + bytes(payload)


class TestDashTransportConfig(unittest.TestCase):
    def test_defaults_and_env_overrides(self):
        with patch.dict(os.environ, {}, clear=False):
            for key in (
                "DASH_HEDGE_DELAY_MS",
                "DASH_OVERLAP_VERIFY_BYTES",
                "DASH_WARMUP_ENABLED",
                "DASH_WARMUP_CACHE_MB",
                "DASH_WARMUP_MAX_CONCURRENT",
            ):
                os.environ.pop(key, None)
            defaults = get_default_config()["dash"]
            self.assertEqual(defaults["hedge_delay_ms"], 350)
            self.assertEqual(defaults["overlap_verify_bytes"], 16384)
            self.assertTrue(defaults["warmup_enabled"])
            self.assertEqual(defaults["warmup_cache_mb"], 32)
            self.assertEqual(defaults["warmup_max_concurrent"], 4)

        env = {
            "DASH_HEDGE_DELAY_MS": "0",
            "DASH_OVERLAP_VERIFY_BYTES": "8192",
            "DASH_WARMUP_ENABLED": "false",
            "DASH_WARMUP_CACHE_MB": "16",
            "DASH_WARMUP_MAX_CONCURRENT": "2",
        }
        with patch.dict(os.environ, env, clear=False):
            conf = load_config("/nonexistent/config.toml")["dash"]
            self.assertEqual(conf["hedge_delay_ms"], 0)
            self.assertEqual(conf["overlap_verify_bytes"], 8192)
            self.assertFalse(conf["warmup_enabled"])
            self.assertEqual(conf["warmup_cache_mb"], 16)
            self.assertEqual(conf["warmup_max_concurrent"], 2)

        for truthy in ("yes", "on", "1", "TRUE"):
            with patch.dict(os.environ, {"DASH_WARMUP_ENABLED": truthy}, clear=False):
                self.assertTrue(get_default_config()["dash"]["warmup_enabled"])
                self.assertTrue(load_config("/nonexistent/config.toml")["dash"]["warmup_enabled"])

    def test_dash_int_readers_bound_overflow_and_inf(self):
        with patch.object(
            dash_common,
            "appconf",
            {
                "dash": {
                    "hedge_delay_ms": 10**309,
                    "overlap_verify_bytes": float("inf"),
                    "warmup_cache_mb": float("inf"),
                    "warmup_max_concurrent": float("inf"),
                }
            },
        ):
            self.assertEqual(dash_common._get_dash_hedge_delay(), 60.0)
            self.assertEqual(dash_common._get_dash_overlap_verify_bytes(), dash_common.DASH_OVERLAP_VERIFY_BYTES)
            self.assertEqual(dash_common._get_dash_warmup_cache_bytes(), dash_common.DASH_WARMUP_CACHE_MAX_BYTES)
            self.assertEqual(dash_common._get_dash_warmup_max_concurrent(), dash_common.DASH_WARMUP_MAX_CONCURRENT)

        with patch.object(dash_common, "appconf", {"dash": {"hedge_delay_ms": float("inf")}}):
            self.assertEqual(dash_common._get_dash_hedge_delay(), dash_common.DASH_HEDGE_DELAY_SEC)

    def test_shift_dash_range_with_overlap(self):
        self.assertEqual(
            dash_common._shift_dash_range_with_overlap("bytes=100-500", 50, 16),
            ("bytes=134-500", 16),
        )
        self.assertEqual(
            dash_common._shift_dash_range_with_overlap("bytes=100-500", 10, 64),
            ("bytes=100-500", 10),
        )
        self.assertEqual(
            dash_common._shift_dash_range_with_overlap("bytes=0-99", 100, 16),
            (None, 0),
        )
        self.assertEqual(
            dash_common._shift_dash_range_with_overlap(None, 100, 16),
            ("bytes=84-", 16),
        )

    def test_parse_byte_range_and_bounded_range(self):
        self.assertEqual(dash_common._parse_byte_range("bytes=0-100"), (0, 100))
        self.assertEqual(dash_common._parse_byte_range("BYTES=10-20"), (10, 20))
        self.assertEqual(dash_common._parse_byte_range("  bytes=50-  "), (50, None))
        self.assertEqual(dash_common._parse_byte_range("bytes=0-0"), (0, 0))
        self.assertIsNone(dash_common._parse_byte_range(None))
        self.assertIsNone(dash_common._parse_byte_range(""))
        self.assertIsNone(dash_common._parse_byte_range("bytes=-100"))
        self.assertIsNone(dash_common._parse_byte_range("bytes=100-50"))
        self.assertIsNone(dash_common._parse_byte_range("bytes=0-10,20-30"))
        self.assertIsNone(dash_common._parse_byte_range("items=0-10"))
        self.assertEqual(dash_common._parse_bounded_dash_range("BYTES=0-99", max_span=100), (0, 99))
        self.assertIsNone(dash_common._parse_bounded_dash_range("bytes=0-", max_span=100))
        self.assertIsNone(dash_common._parse_bounded_dash_range("bytes=0-100", max_span=100))


class TestHedgedDashOpen(unittest.IsolatedAsyncioTestCase):
    async def test_fast_primary_never_launches_hedge(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        called: list[str] = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            called.append(url)
            return FakeCdnConnection(chunks=[b"ok"]), _fake_resp(
                206, {"content-length": "2", "content-range": "bytes 0-1/10"}
            )

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
        ):
            conn, resp, used, cl, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.2,
            )
            self.assertEqual(used, url1)
            self.assertEqual(called, [url1])
            self.assertEqual(cl, "2")
            await conn.close()

    async def test_slow_primary_loses_to_hedge_and_cleans_up(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        primary_cancelled = asyncio.Event()

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == url1:
                try:
                    await asyncio.sleep(5.0)
                except asyncio.CancelledError:
                    primary_cancelled.set()
                    raise
            await asyncio.sleep(0.01)
            return FakeCdnConnection(chunks=[b"hi"]), _fake_resp(
                206, {"content-length": "2", "content-range": "bytes 0-1/10"}
            )

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.03,
            )
            self.assertEqual(used, url2)
            self.assertTrue(primary_cancelled.is_set())
            await conn.close()

    async def test_fast_primary_403_falls_through_sequentially(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        called: list[str] = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            called.append(url)
            if url == url1:
                return FakeCdnConnection(), _fake_resp(403, {})
            return FakeCdnConnection(chunks=[b"ok"]), _fake_resp(
                206, {"content-length": "2", "content-range": "bytes 0-1/10"}
            )

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            patch.object(dash_stream, "_note_mirror_bad") as note_bad,
        ):
            conn, _, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.2,
            )
            self.assertEqual(used, url2)
            self.assertEqual(called, [url1, url2])
            note_bad.assert_called()
            await conn.close()

    async def test_keepalive_hit_skips_hedging(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"

        class _FakePool:
            async def take(self, url, proxy_url):
                return FakeCdnConnection(
                    chunks=[b"ok"],
                    next_response=_fake_resp(206, {"content-length": "2", "content-range": "bytes 0-1/10"}),
                )

        attempt_mock = AsyncMock()
        with (
            patch.object(dash_stream, "_fetch_dash_attempt", attempt_mock),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
        ):
            conn, _, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                reuse_pool=_FakePool(),
                verified_safe_urls={url1, url2},
                hedge_delay=0.05,
            )
            self.assertEqual(used, url1)
            attempt_mock.assert_not_awaited()
            await conn.close()

    def test_pick_hedge_candidate_prefers_distinct_pool(self):
        u_same = "https://upos-sz-mirroralibstar1.bilivideo.com/a.m4s"
        u_diff = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        picked = dash_stream._pick_hedge_candidate(
            [u_same, u_diff],
            "upos-sz-mirroraliov.bilivideo.com",
            set(),
            set(),
            {u_same, u_diff},
        )
        self.assertEqual(picked, u_diff)
        picked_same_only = dash_stream._pick_hedge_candidate(
            [u_same],
            "upos-sz-mirroraliov.bilivideo.com",
            set(),
            set(),
            {u_same},
        )
        self.assertIsNone(picked_same_only)

    async def test_hedge_winner_returns_without_blocking_on_slow_loser_close(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        close_release = asyncio.Event()

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == url1:
                try:
                    await asyncio.sleep(5.0)
                except asyncio.CancelledError:
                    await close_release.wait()
                    raise
            await asyncio.sleep(0.01)
            return FakeCdnConnection(chunks=[b"hi"]), _fake_resp(
                206, {"content-length": "2", "content-range": "bytes 0-1/10"}
            )

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
        ):
            started = time.monotonic()
            conn, _, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.02,
            )
            elapsed = time.monotonic() - started
            self.assertEqual(used, url2)
            self.assertLess(elapsed, 0.5)
            await conn.close()
            close_release.set()
            await asyncio.sleep(0)

    async def test_completed_403_slow_close_does_not_block_hedge_winner(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        close_release = asyncio.Event()
        close_started = asyncio.Event()

        async def _slow_close(_conn):
            close_started.set()
            await close_release.wait()

        c_403 = FakeCdnConnection(on_close=_slow_close)
        c_win = FakeCdnConnection(chunks=[b"ok"])

        async def fake_race(*args, **kwargs):
            return [
                (url1, c_403, _fake_resp(403, {}), None, 5.0),
                (url2, c_win, _fake_resp(206, {"content-length": "2", "content-range": "bytes 0-1/10"}), None, 6.0),
            ], True

        with (
            patch.object(dash_stream, "_race_dash_pair", side_effect=fake_race),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_note_mirror_bad") as note_bad,
        ):
            started = time.monotonic()
            conn, _, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.02,
            )
            elapsed = time.monotonic() - started
            self.assertIs(conn, c_win)
            self.assertEqual(used, url2)
            self.assertLess(elapsed, 0.5)
            note_bad.assert_called_with("upos-sz-mirroraliov.bilivideo.com", cooldown=dash_common._MIRROR_403_COOLDOWN)
            await asyncio.sleep(0)
            self.assertTrue(close_started.is_set())
            close_release.set()
            await asyncio.sleep(0)
            self.assertTrue(c_403.closed)
            await conn.close()

    async def test_two_completed_206_responses_defer_losing_close(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        close_release = asyncio.Event()
        close_started = asyncio.Event()

        async def _slow_close(_conn):
            close_started.set()
            await close_release.wait()

        c_win = FakeCdnConnection(chunks=[b"ok"])
        c_lose = FakeCdnConnection(chunks=[b"ok"], on_close=_slow_close)

        async def fake_race(*args, **kwargs):
            return [
                (url1, c_win, _fake_resp(206, {"content-length": "2", "content-range": "bytes 0-1/10"}), None, 5.0),
                (url2, c_lose, _fake_resp(206, {"content-length": "2", "content-range": "bytes 0-1/10"}), None, 6.0),
            ], True

        with (
            patch.object(dash_stream, "_race_dash_pair", side_effect=fake_race),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
        ):
            started = time.monotonic()
            conn, _, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.02,
            )
            elapsed = time.monotonic() - started
            self.assertIs(conn, c_win)
            self.assertEqual(used, url1)
            self.assertLess(elapsed, 0.5)
            await asyncio.sleep(0)
            self.assertTrue(close_started.is_set())
            close_release.set()
            await asyncio.sleep(0)
            self.assertTrue(c_lose.closed)
            await conn.close()

    async def test_hedge_preserves_completed_403_and_consumes_hedge_only_when_started(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        url3 = "https://upos-sz-mirrorhwov.bilivideo.com/a.m4s"
        called: list[str] = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            called.append(url)
            if url == url1:
                return FakeCdnConnection(), _fake_resp(403, {})
            if url == url2:
                await asyncio.sleep(5.0)
            await asyncio.sleep(0.01)
            return FakeCdnConnection(chunks=[b"ok"]), _fake_resp(
                206, {"content-length": "2", "content-range": "bytes 0-1/10"}
            )

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            patch.object(dash_stream, "_note_mirror_bad") as note_bad,
        ):
            conn, _, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2, url3],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2, url3},
                hedge_delay=0.03,
            )
            self.assertEqual(used, url3)
            self.assertEqual(called, [url1, url2, url3])
            note_bad.assert_called()
            await conn.close()

    async def test_raced_403_pair_retries_hedge_with_refreshed_ticket(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        tickets_seen: list[tuple[str, str | None]] = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            tok = headers.get("x-bili-ticket")
            tickets_seen.append((url, tok))
            if url == url1:
                await asyncio.sleep(0.05)
                return FakeCdnConnection(), _fake_resp(403, {})
            if tok != "fresh":
                return FakeCdnConnection(), _fake_resp(403, {})
            return FakeCdnConnection(chunks=[b"ok"]), _fake_resp(
                206, {"content-length": "2", "content-range": "bytes 0-1/10"}
            )

        async def fake_refresh(headers):
            out = dict(headers)
            out["x-bili-ticket"] = "fresh"
            return out

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_refresh_dash_ticket", side_effect=fake_refresh),
            patch.object(dash_stream, "_note_mirror_bad"),
        ):
            conn, _, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1", "x-bili-ticket": "old"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.02,
            )
            self.assertEqual(used, url2)
            self.assertIn((url2, "fresh"), tickets_seen)
            await conn.close()

    async def test_terminal_416_closes_other_raced_connection(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        c1 = FakeCdnConnection()
        c2 = FakeCdnConnection()

        async def fake_race(*args, **kwargs):
            return [
                (url1, c1, _fake_resp(416, {"content-range": "bytes */100"}), None, 5.0),
                (url2, c2, _fake_resp(403, {}), None, 6.0),
            ], True

        with (
            patch.object(dash_stream, "_race_dash_pair", side_effect=fake_race),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=100-199"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.02,
            )
            self.assertIs(conn, c1)
            self.assertEqual(resp.status_code, 416)
            self.assertEqual(used, url1)
            self.assertTrue(c2.closed)
            await conn.close()

    async def test_pending_loser_is_cancelled_only_once(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        cancel_count = 0
        teardown_completed = False

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            nonlocal cancel_count, teardown_completed
            if url == url1:
                try:
                    await asyncio.sleep(5.0)
                except asyncio.CancelledError:
                    cancel_count += 1
                    try:
                        await asyncio.sleep(0.03)
                        teardown_completed = True
                    except asyncio.CancelledError:
                        cancel_count += 1
                        raise
                    raise
            return FakeCdnConnection(chunks=[b"ok"]), _fake_resp(
                206, {"content-length": "2", "content-range": "bytes 0-1/10"}
            )

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.02,
            )
            self.assertEqual(used, url2)
            self.assertEqual(resp.status_code, 206)
            await conn.close()
            if media_stream.discard_close_tasks:
                await asyncio.gather(*list(media_stream.discard_close_tasks), return_exceptions=True)
            self.assertEqual(cancel_count, 1)
            self.assertTrue(teardown_completed)

    async def test_race_dash_pair_returns_selected_winner_when_both_206_complete(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        both_ready = asyncio.Event()
        c1 = FakeCdnConnection(chunks=[b"p1"])
        c2 = FakeCdnConnection(chunks=[b"h2"])

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == url1:
                await both_ready.wait()
                return c1, _fake_resp(206, {"content-length": "2", "content-range": "bytes 0-1/10"})
            both_ready.set()
            return c2, _fake_resp(206, {"content-length": "2", "content-range": "bytes 0-1/10"})

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=0-1"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.02,
            )
            self.assertIs(conn, c2)
            self.assertEqual(used, url2)
            self.assertEqual(resp.status_code, 206)
            if media_stream.discard_close_tasks:
                await asyncio.gather(*list(media_stream.discard_close_tasks), return_exceptions=True)
            self.assertTrue(c1.closed)
            await conn.close()

    async def test_race_cancellation_at_yield_does_not_recancel_transferred_loser(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        cancel_count = 0
        teardown_completed = False
        winner_conn = FakeCdnConnection(chunks=[b"ok"])

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            nonlocal cancel_count, teardown_completed
            if url == url1:
                try:
                    await asyncio.sleep(5.0)
                except asyncio.CancelledError:
                    cancel_count += 1
                    try:
                        await asyncio.sleep(0.03)
                        teardown_completed = True
                    except asyncio.CancelledError:
                        cancel_count += 1
                        raise
                    raise
            return winner_conn, _fake_resp(206, {"content-length": "2", "content-range": "bytes 0-1/10"})

        real_schedule = dash_stream._schedule_cancel_and_close_dash_tasks
        race_task: asyncio.Task | None = None

        def schedule_then_cancel_race(tasks):
            real_schedule(tasks)
            assert race_task is not None
            race_task.cancel()

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_schedule_cancel_and_close_dash_tasks", side_effect=schedule_then_cancel_race),
        ):
            race_task = asyncio.create_task(
                dash_stream._race_dash_pair(
                    url1,
                    url2,
                    {"range": "bytes=0-1"},
                    "",
                    timeout=1.0,
                    hedge_delay=0.02,
                )
            )
            with self.assertRaises(asyncio.CancelledError):
                await race_task
            if media_stream.discard_close_tasks:
                await asyncio.gather(*list(media_stream.discard_close_tasks), return_exceptions=True)
            self.assertEqual(cancel_count, 1)
            self.assertTrue(teardown_completed)
            self.assertTrue(winner_conn.closed)

    async def test_speculative_hedge_eof_416_does_not_skip_ordered_fallback(self):
        url_a = "https://upos-sz-mirrorcos.bilivideo.com/a.m4s"
        url_b = "https://upos-sz-mirrorcoso1.bilivideo.com/a.m4s"
        url_c = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        c_conn = FakeCdnConnection()
        b_conn = FakeCdnConnection(chunks=[b"ok"])
        called: list[str] = []

        async def fake_attempt_b_ok(url, headers, proxy_url, timeout=None):
            called.append(url)
            if url == url_a:
                await asyncio.sleep(0.06)
                raise TimeoutError("primary timed out")
            if url == url_c:
                return c_conn, _fake_resp(416, {"content-range": "bytes */100"})
            return b_conn, _fake_resp(206, {"content-length": "2", "content-range": "bytes 100-101/200"})

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt_b_ok),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_note_mirror_bad"),
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url_a, url_b, url_c],
                {"range": "bytes=100-101"},
                "",
                "test",
                attempt_timeout=0.08,
                mirror_budget=0.04,
                verified_safe_urls={url_a, url_b, url_c},
                hedge_delay=0.01,
            )
            self.assertIs(conn, b_conn)
            self.assertEqual(used, url_b)
            self.assertEqual(resp.status_code, 206)
            self.assertEqual(called, [url_a, url_c, url_b])
            if media_stream.discard_close_tasks:
                await asyncio.gather(*list(media_stream.discard_close_tasks), return_exceptions=True)
            self.assertTrue(c_conn.closed)
            await conn.close()

        c_conn2 = FakeCdnConnection()

        async def fake_attempt_b_fails(url, headers, proxy_url, timeout=None):
            if url == url_a:
                await asyncio.sleep(0.06)
                raise TimeoutError("primary timed out")
            if url == url_c:
                return c_conn2, _fake_resp(416, {"content-range": "bytes */100"})
            return FakeCdnConnection(), _fake_resp(404, {})

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt_b_fails),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_note_mirror_bad"),
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url_a, url_b, url_c],
                {"range": "bytes=100-101"},
                "",
                "test",
                attempt_timeout=0.08,
                mirror_budget=1.0,
                verified_safe_urls={url_a, url_b, url_c},
                hedge_delay=0.01,
            )
            self.assertIs(conn, c_conn2)
            self.assertEqual(used, url_c)
            self.assertEqual(resp.status_code, 416)
            await conn.close()

        c_conn3 = FakeCdnConnection()

        async def fake_attempt_b_403_over_budget(url, headers, proxy_url, timeout=None):
            if url == url_a:
                await asyncio.sleep(0.06)
                raise TimeoutError("primary timed out")
            if url == url_c:
                return c_conn3, _fake_resp(416, {"content-range": "bytes */100"})
            return FakeCdnConnection(), _fake_resp(403, {})

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt_b_403_over_budget),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_refresh_dash_ticket", AsyncMock(side_effect=lambda h: h)),
            patch.object(dash_stream, "_note_mirror_bad"),
        ):
            with self.assertRaises(dash_stream._DashUpstreamError) as ctx:
                await dash_stream._fetch_dash_track(
                    [url_a, url_b, url_c],
                    {"range": "bytes=100-101"},
                    "",
                    "test",
                    attempt_timeout=0.08,
                    mirror_budget=0.04,
                    verified_safe_urls={url_a, url_b, url_c},
                    hedge_delay=0.01,
                )
            self.assertTrue(ctx.exception.forbidden)
            if media_stream.discard_close_tasks:
                await asyncio.gather(*list(media_stream.discard_close_tasks), return_exceptions=True)
            self.assertTrue(c_conn3.closed)

    async def test_hedge_mismatched_206_range_does_not_win_race(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        c_primary = FakeCdnConnection(chunks=[b"0123456789"])
        c_bad_hedge = FakeCdnConnection(chunks=[b"WRONGWRONG"])

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == url1:
                await asyncio.sleep(0.05)
                return c_primary, _fake_resp(206, {"content-length": "10", "content-range": "bytes 100-109/1000"})
            return c_bad_hedge, _fake_resp(206, {"content-length": "10", "content-range": "bytes 200-209/1000"})

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_note_mirror_bad"),
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=100-109"},
                "",
                "test",
                verified_safe_urls={url1, url2},
                hedge_delay=0.01,
            )
            self.assertIs(conn, c_primary)
            self.assertEqual(used, url1)
            self.assertEqual(resp.status_code, 206)
            if media_stream.discard_close_tasks:
                await asyncio.gather(*list(media_stream.discard_close_tasks), return_exceptions=True)
            self.assertTrue(c_bad_hedge.closed)
            await conn.close()

        eof_resp = _fake_resp(206, {"content-length": "5", "content-range": "bytes 100-104/105"})
        self.assertTrue(dash_stream._is_usable_dash_response(eof_resp, {"range": "bytes=100-109"}))
        overlong_resp = _fake_resp(206, {"content-length": "101", "content-range": "bytes 100-200/1000"})
        self.assertFalse(dash_stream._is_usable_dash_response(overlong_resp, {"range": "bytes=100-109"}))
        huge_digits = "9" * 5000
        bad_num_resp = _fake_resp(206, {"content-length": "10", "content-range": f"bytes 0-{huge_digits}/1000"})
        self.assertFalse(dash_stream._is_usable_dash_response(bad_num_resp, {"range": "bytes=0-9"}))

    async def test_race_unexpected_exception_reclaims_sibling_connection(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        sibling_conn = FakeCdnConnection(chunks=[b"ok"])
        both_ready = asyncio.Event()

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            if url == url1:
                await both_ready.wait()
                return sibling_conn, _fake_resp(206, {"content-length": "2", "content-range": "bytes 0-1/10"})
            both_ready.set()
            await asyncio.sleep(0)
            raise ValueError("malformed HTTP version token")

        with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt):
            with self.assertRaises(ValueError):
                await asyncio.wait_for(
                    dash_stream._race_dash_pair(
                        url1,
                        url2,
                        {"range": "bytes=0-1"},
                        "",
                        timeout=1.0,
                        hedge_delay=0.01,
                    ),
                    timeout=1.0,
                )
        self.assertTrue(sibling_conn.closed)

    async def test_preflight_validation_closes_both_sockets_on_unexpected_error(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        c1 = FakeCdnConnection()
        c2 = FakeCdnConnection()

        async def fake_race(*args, **kwargs):
            return [
                (url1, c1, _fake_resp(403, {}), None, 5.0),
                (url2, c2, _fake_resp(206, {"content-length": "10", "content-range": "bytes 0-9/100"}), None, 6.0),
            ], True

        with (
            patch.object(dash_stream, "_race_dash_pair", side_effect=fake_race),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_is_usable_dash_response", side_effect=RuntimeError("boom")),
        ):
            with self.assertRaises(RuntimeError):
                await dash_stream._fetch_dash_track(
                    [url1, url2],
                    {"range": "bytes=0-9"},
                    "",
                    "test",
                    verified_safe_urls={url1, url2},
                    hedge_delay=0.02,
                )
        self.assertTrue(c1.closed)
        self.assertTrue(c2.closed)

    async def test_failed_speculative_hedge_preserves_skipped_next_mirror_fallback(self):
        url_a = "https://upos-sz-mirrorcos.bilivideo.com/a.m4s"
        url_b = "https://upos-sz-mirrorcoso1.bilivideo.com/a.m4s"
        url_c = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        called: list[str] = []

        async def fake_attempt(url, headers, proxy_url, timeout=None):
            called.append(url)
            if url == url_a:
                await asyncio.sleep(0.06)
                raise TimeoutError("primary timed out")
            if url == url_c:
                return FakeCdnConnection(), _fake_resp(404, {})
            return FakeCdnConnection(chunks=[b"ok"]), _fake_resp(
                206, {"content-length": "2", "content-range": "bytes 0-1/10"}
            )

        with (
            patch.object(dash_stream, "_fetch_dash_attempt", side_effect=fake_attempt),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_note_mirror_bad"),
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url_a, url_b, url_c],
                {"range": "bytes=0-1"},
                "",
                "test",
                attempt_timeout=0.08,
                mirror_budget=0.04,
                verified_safe_urls={url_a, url_b, url_c},
                hedge_delay=0.01,
            )
            self.assertEqual(used, url_b)
            self.assertEqual(resp.status_code, 206)
            self.assertEqual(called, [url_a, url_c, url_b])
            await conn.close()

    async def test_past_eof_416_alongside_usable_206_does_not_mark_range_shy(self):
        url1 = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        c1 = FakeCdnConnection()
        c2 = FakeCdnConnection(chunks=[b"ok"])
        range_shy: set[str] = set()

        async def fake_race(*args, **kwargs):
            return [
                (url1, c1, _fake_resp(416, {"content-range": "bytes */100"}), None, 5.0),
                (url2, c2, _fake_resp(206, {"content-length": "2", "content-range": "bytes 100-101/200"}), None, 6.0),
            ], True

        with (
            patch.object(dash_stream, "_race_dash_pair", side_effect=fake_race),
            patch.object(dash_stream, "_order_urls_by_health", side_effect=lambda u: list(u)),
            patch.object(dash_stream, "_note_mirror_range_shy") as note_shy,
        ):
            conn, resp, used, _, _ = await dash_stream._fetch_dash_track(
                [url1, url2],
                {"range": "bytes=100-101"},
                "",
                "test",
                range_shy_urls=range_shy,
                verified_safe_urls={url1, url2},
                hedge_delay=0.02,
            )
            self.assertIs(conn, c2)
            self.assertEqual(used, url2)
            self.assertEqual(resp.status_code, 206)
            note_shy.assert_not_called()
            self.assertEqual(range_shy, set())
            if media_stream.discard_close_tasks:
                await asyncio.gather(*list(media_stream.discard_close_tasks), return_exceptions=True)
            self.assertTrue(c1.closed)
            await conn.close()


class TestOverlapVerification(unittest.IsolatedAsyncioTestCase):
    async def test_overlap_match_preserves_leftover_without_duplicate(self):
        url_ok = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        tail = b"0123456789ABCDEF"

        async def fake_fetch(candidates, headers, *args, **kwargs):
            self.assertEqual(headers["range"], "bytes=84-199")
            conn = FakeCdnConnection(chunks=[b"01234567", b"89ABCDEF" + b"REST1", b"REST2"])
            resp = _fake_resp(206, {"content-length": "116", "content-range": "bytes 84-199/200"})
            return conn, resp, url_ok, "116", "bytes 84-199/200"

        with (
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch),
            patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=16),
        ):
            pending = [url_ok]
            conn, used, _ = await dash_stream._failover_dash_conn(
                pending,
                {"range": "bytes=0-199"},
                "",
                "test",
                "bytes=0-199",
                100,
                downstream_total=200,
                tail=tail,
            )
            self.assertEqual(used, url_ok)
            out = bytearray()
            async for chunk in dash_stream._yield_dash_body(conn, floor_watchdog=False):
                out.extend(chunk)
            self.assertEqual(bytes(out), b"REST1REST2")
            await conn.close()

    async def test_overlap_mismatch_rejects_bad_mirror_and_uses_next(self):
        url_bad = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url_good = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        bad_conn = FakeCdnConnection(chunks=[b"XXXXXXXXXXXXXXXX" + b"BAD"])
        good_conn = FakeCdnConnection(chunks=[b"0123456789ABCDEF" + b"GOOD"])
        calls = 0

        async def fake_fetch(candidates, headers, *args, **kwargs):
            nonlocal calls
            calls += 1
            if candidates[0] == url_bad:
                resp = _fake_resp(206, {"content-length": "116", "content-range": "bytes 84-199/200"})
                return bad_conn, resp, url_bad, "116", "bytes 84-199/200"
            resp = _fake_resp(206, {"content-length": "116", "content-range": "bytes 84-199/200"})
            return good_conn, resp, url_good, "116", "bytes 84-199/200"

        with (
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch),
            patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=16),
            patch.object(dash_stream, "_note_mirror_bad") as note_bad,
        ):
            pending = [url_bad, url_good]
            conn, used, _ = await dash_stream._failover_dash_conn(
                pending,
                {"range": "bytes=0-199"},
                "",
                "test",
                "bytes=0-199",
                100,
                downstream_total=200,
                tail=b"0123456789ABCDEF",
            )
            self.assertEqual(calls, 2)
            self.assertTrue(bad_conn.closed)
            self.assertEqual(used, url_good)
            note_bad.assert_called_with("upos-sz-mirroraliov.bilivideo.com")
            out = bytearray()
            async for chunk in dash_stream._yield_dash_body(conn, floor_watchdog=False):
                out.extend(chunk)
            self.assertEqual(bytes(out), b"GOOD")
            await conn.close()

    async def test_overlap_disabled_requests_exact_resume_offset(self):
        url_ok = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        seen_ranges: list[str] = []

        async def fake_fetch(candidates, headers, *args, **kwargs):
            seen_ranges.append(headers["range"])
            resp = _fake_resp(206, {"content-length": "100", "content-range": "bytes 100-199/200"})
            return FakeCdnConnection(chunks=[b"DATA"]), resp, url_ok, "100", "bytes 100-199/200"

        with (
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch),
            patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=0),
        ):
            conn, used, _ = await dash_stream._failover_dash_conn(
                [url_ok],
                {"range": "bytes=0-199"},
                "",
                "test",
                "bytes=0-199",
                100,
                downstream_total=200,
                tail=b"0123456789ABCDEF",
            )
            self.assertEqual(used, url_ok)
            self.assertEqual(seen_ranges, ["bytes=100-199"])
            await conn.close()

    async def test_overlap_rejects_zero_overlap_and_bounds_trickle_and_closes_on_cancel(self):
        async def _trickle_chunks(_conn):
            for _ in range(20):
                await asyncio.sleep(0.02)
                yield b"x"

        ok, _, _ = await dash_stream._read_and_verify_overlap(
            FakeCdnConnection(on_iter_chunks=_trickle_chunks), 0, b"x" * 16, timeout=0.06
        )
        self.assertFalse(ok)

        url_no_overlap = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        no_overlap_conn = FakeCdnConnection(chunks=[b"DATA"])

        async def fake_fetch_no_overlap(candidates, headers, *args, **kwargs):
            resp = _fake_resp(206, {"content-length": "100", "content-range": "bytes 100-199/200"})
            return no_overlap_conn, resp, url_no_overlap, "100", "bytes 100-199/200"

        with (
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch_no_overlap),
            patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=16),
        ):
            with self.assertRaises(dash_stream._DashUpstreamError):
                await dash_stream._failover_dash_conn(
                    [url_no_overlap],
                    {"range": "bytes=0-199"},
                    "",
                    "test",
                    "bytes=0-199",
                    100,
                    downstream_total=200,
                    tail=b"0123456789ABCDEF",
                )
            self.assertTrue(no_overlap_conn.closed)

        blocking_started = asyncio.Event()

        async def _blocking_chunks(_conn):
            blocking_started.set()
            await asyncio.sleep(5.0)
            yield b"never"

        blocking_conn = FakeCdnConnection(on_iter_chunks=_blocking_chunks)

        async def fake_fetch_blocking(candidates, headers, *args, **kwargs):
            resp = _fake_resp(206, {"content-length": "116", "content-range": "bytes 84-199/200"})
            return blocking_conn, resp, url_no_overlap, "116", "bytes 84-199/200"

        with (
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch_blocking),
            patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=16),
        ):
            task = asyncio.create_task(
                dash_stream._failover_dash_conn(
                    [url_no_overlap],
                    {"range": "bytes=0-199"},
                    "",
                    "test",
                    "bytes=0-199",
                    100,
                    downstream_total=200,
                    tail=b"0123456789ABCDEF",
                )
            )
            await blocking_started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(blocking_conn.closed)

    async def test_failover_rejects_partial_overlap_window(self):
        url_partial = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url_full = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        tail = b"0123456789ABCDEF"
        partial_conn = FakeCdnConnection(chunks=[b"F" + b"CORRUPT"])
        full_conn = FakeCdnConnection(chunks=[b"PREFIX" + tail + b"GOOD"])
        calls = 0

        async def fake_fetch(candidates, headers, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                resp = _fake_resp(206, {"content-length": "8", "content-range": "bytes 99-199/200"})
                return partial_conn, resp, url_partial, "8", "bytes 99-199/200"
            resp = _fake_resp(206, {"content-length": "122", "content-range": "bytes 78-199/200"})
            return full_conn, resp, url_full, "122", "bytes 78-199/200"

        with (
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch),
            patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=16),
        ):
            resumed, used, _ = await dash_stream._failover_dash_conn(
                [url_partial, url_full],
                {"range": "bytes=0-199"},
                "",
                "test",
                "bytes=0-199",
                100,
                downstream_total=200,
                tail=tail,
            )
            self.assertEqual(used, url_full)
            self.assertTrue(partial_conn.closed)
            chunks = [c async for c in resumed.iter_chunks()]
            self.assertEqual(b"".join(chunks), b"GOOD")
            await resumed.close()

    async def test_audio_overlap_verification_skips_video_throughput_floor(self):
        tail = b"0123456789ABCDEF"

        async def _slow_audio_chunks(_conn):
            yield b"01234567"
            await asyncio.sleep(0.05)
            yield b"89ABCDEF" + b"REST"

        with (
            patch.object(dash_stream, "DASH_BODY_GRACE", 0.01),
            patch.object(dash_stream, "DASH_BODY_FLOOR_KBPS", 10_000),
        ):
            ok_audio, leftover, _ = await dash_stream._read_and_verify_overlap(
                FakeCdnConnection(on_iter_chunks=_slow_audio_chunks), 0, tail, 1.0, floor_watchdog=False
            )
            self.assertTrue(ok_audio)
            self.assertEqual(leftover, b"REST")

            ok_video, _, _ = await dash_stream._read_and_verify_overlap(
                FakeCdnConnection(on_iter_chunks=_slow_audio_chunks), 0, tail, 1.0, floor_watchdog=True
            )
            self.assertFalse(ok_video)

    async def test_failover_rejects_short_206_replacement_that_cannot_finish_fragment(self):
        url_short = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url_full = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        tail = b"0123456789ABCDEF"
        short_conn = FakeCdnConnection(chunks=[tail + b"X" * 84])
        full_conn = FakeCdnConnection(chunks=[tail + b"Y" * 100])
        calls = 0

        async def fake_fetch(candidates, headers, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                resp = _fake_resp(206, {"content-length": "100", "content-range": "bytes 84-183/200"})
                return short_conn, resp, url_short, "100", "bytes 84-183/200"
            resp = _fake_resp(206, {"content-length": "116", "content-range": "bytes 84-199/200"})
            return full_conn, resp, url_full, "116", "bytes 84-199/200"

        with (
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch),
            patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=16),
        ):
            resumed, used, _ = await dash_stream._failover_dash_conn(
                [url_short, url_full],
                {"range": "bytes=0-199"},
                "",
                "test",
                "bytes=0-199",
                100,
                downstream_total=200,
                tail=tail,
                require_full_coverage=True,
            )
            self.assertEqual(used, url_full)
            await asyncio.sleep(0)
            self.assertTrue(short_conn.closed)
            chunks = [c async for c in resumed.iter_chunks()]
            self.assertEqual(b"".join(chunks), b"Y" * 100)
            await resumed.close()

        dl_short_conn = FakeCdnConnection(chunks=[b"Z" * 100])

        async def fake_fetch_dl(candidates, headers, *args, **kwargs):
            resp = _fake_resp(206, {"content-length": "100", "content-range": "bytes 84-183/200"})
            return dl_short_conn, resp, url_short, "100", "bytes 84-183/200"

        with patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch_dl):
            resumed_dl, used_dl, _ = await dash_stream._failover_dash_conn(
                [url_short],
                {"range": "bytes=0-199"},
                "",
                "test-dl",
                "bytes=0-199",
                100,
                downstream_total=200,
            )
            self.assertEqual(used_dl, url_short)
            self.assertFalse(dl_short_conn.closed)
            dl_chunks = [c async for c in resumed_dl.iter_chunks()]
            self.assertEqual(len(b"".join(dl_chunks)), 84)
            await resumed_dl.close()

    async def test_http_200_overlap_verification_penalizes_mismatch_and_salvages_next(self):
        url_bad = "https://upos-sz-mirroraliov.bilivideo.com/a.m4s"
        url_good = "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s"
        tail = b"0123456789ABCDEF"
        bad_conn = FakeCdnConnection(chunks=[b"A" * 84 + b"X" * 16 + b"BAD"])
        good_conn = FakeCdnConnection(chunks=[b"B" * 84 + tail + b"GOOD" + b"Z" * 96])
        calls = 0

        async def fake_fetch(candidates, headers, *args, **kwargs):
            nonlocal calls
            calls += 1
            resp = _fake_resp(200, {"content-length": "200"})
            if candidates[0] == url_bad:
                return bad_conn, resp, url_bad, "200", ""
            return good_conn, resp, url_good, "200", ""

        with (
            patch.object(dash_stream, "_fetch_dash_track", side_effect=fake_fetch),
            patch.object(dash_stream, "_get_dash_overlap_verify_bytes", return_value=16),
            patch.object(dash_stream, "_note_mirror_bad") as note_bad,
        ):
            conn, used, _ = await dash_stream._failover_dash_conn(
                [url_bad, url_good],
                {"range": "bytes=0-199"},
                "",
                "test",
                "bytes=0-199",
                100,
                downstream_total=200,
                tail=tail,
            )
            self.assertEqual(calls, 2)
            self.assertTrue(bad_conn.closed)
            self.assertEqual(used, url_good)
            note_bad.assert_called_with("upos-sz-mirroraliov.bilivideo.com")
            chunks = [c async for c in conn.iter_chunks()]
            self.assertEqual(b"".join(chunks), b"GOOD" + b"Z" * 96)
            await conn.close()


class TestParseSidx(unittest.TestCase):
    def test_parse_v0_and_v1_sidx(self):
        init = b"\x00" * 100
        sidx_v0 = _build_sidx_box(version=0, first_offset=16, ref_sizes=[500, 750])
        buf_v0 = init + sidx_v0
        segs_v0 = dash_warmup.parse_sidx_segments(buf_v0, 100)
        base_v0 = 100 + len(sidx_v0) + 16
        self.assertEqual(segs_v0, [(base_v0, base_v0 + 499), (base_v0 + 500, base_v0 + 1249)])

        sidx_v1 = _build_sidx_box(version=1, first_offset=0, ref_sizes=[1024])
        buf_v1 = init + sidx_v1
        segs_v1 = dash_warmup.parse_sidx_segments(buf_v1, 100)
        base_v1 = 100 + len(sidx_v1)
        self.assertEqual(segs_v1, [(base_v1, base_v1 + 1023)])

    def test_parse_invalid_or_truncated_sidx(self):
        self.assertIsNone(dash_warmup.parse_sidx_segments(b"not_a_sidx_box", 0))
        sidx = _build_sidx_box(version=0, ref_sizes=[500])
        self.assertIsNone(dash_warmup.parse_sidx_segments(sidx[:-4], 0))
        self.assertIsNone(dash_warmup.parse_sidx_segments(b"", 0))


class TestDashWarmup(unittest.IsolatedAsyncioTestCase):
    async def test_lru_slicing_ttl_wait_and_invalidate(self):
        cache = dash_warmup.DashWarmupCache()
        tk1 = ("BV1test", 0, "video", 80, 7)
        tk2 = ("BV1other", 0, "video", 80, 7)

        self.assertTrue(cache.put(tk1, 0, 9, b"0123456789", total_size=100, max_bytes=16))
        self.assertEqual(cache.get(tk1, 2, 5), (b"2345", 100))

        self.assertTrue(cache.put(tk2, 0, 9, b"abcdefghij", total_size=200, max_bytes=16))
        self.assertIsNone(cache.get(tk1, 0, 9))
        self.assertEqual(cache.get(tk2, 0, 9), (b"abcdefghij", 200))
        self.assertEqual(cache.total_bytes, 10)

        cache.put(tk1, 0, 3, b"WXYZ", ttl=0.01, max_bytes=32)
        await asyncio.sleep(0.02)
        self.assertIsNone(cache.get(tk1, 0, 3))

        ev = cache.begin_pending(tk1, 0, 4)
        self.assertIsNotNone(ev)

        async def finish_pending():
            await asyncio.sleep(0.02)
            cache.put(tk1, 0, 4, b"HELLO", total_size=50, max_bytes=32)
            cache.end_pending(tk1, 0, 4)

        producer = asyncio.create_task(finish_pending())
        hit = await cache.get_or_wait(tk1, 1, 3, wait_timeout=1.0)
        await producer
        self.assertEqual(hit, (b"ELL", 50))

        cache.put_sidx(tk1, [(10, 20), (21, 30)])
        cache.invalidate_video("BV1test", 0)
        self.assertIsNone(cache.get(tk1, 0, 4))
        self.assertIsNone(cache.get_sidx(tk1))
        self.assertEqual(cache.get(tk2, 0, 9), (b"abcdefghij", 200))
        await cache.close()

    def test_select_warmup_tracks(self):
        dash_data = {
            "dash": {
                "video": [
                    {
                        "id": 112,
                        "codecid": 13,
                        "bandwidth": 5000000,
                        "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/v112.m4s",
                        "SegmentBase": {"indexRange": "800-1200"},
                    },
                    {
                        "id": 80,
                        "codecid": 13,
                        "bandwidth": 2000000,
                        "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/v80.m4s",
                        "SegmentBase": {"indexRange": "800-1200"},
                    },
                    {
                        "id": 80,
                        "codecid": 7,
                        "bandwidth": 2500000,
                        "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/v80avc.m4s",
                        "SegmentBase": {"indexRange": "800-1200"},
                    },
                ],
                "audio": [
                    {
                        "id": 30216,
                        "codecid": 0,
                        "bandwidth": 64000,
                        "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/a64.m4s",
                        "SegmentBase": {"indexRange": "600-900"},
                    },
                    {
                        "id": 30280,
                        "codecid": 0,
                        "bandwidth": 192000,
                        "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/a192.m4s",
                        "SegmentBase": {"indexRange": "600-900"},
                    },
                ],
            }
        }
        auto_tracks = dash_warmup.select_warmup_tracks(dash_data, preferred_codec="auto")
        self.assertEqual([(t[0], t[1], t[2]) for t in auto_tracks], [("video", 80, 13), ("audio", 30280, 0)])

        avc_tracks = dash_warmup.select_warmup_tracks(dash_data, preferred_codec="avc")
        self.assertEqual([(t[0], t[1], t[2]) for t in avc_tracks], [("video", 80, 7), ("audio", 30280, 0)])

        audio_only = dash_warmup.select_warmup_tracks(dash_data, audio_only=True)
        self.assertEqual([(t[0], t[1], t[2]) for t in audio_only], [("audio", 30280, 0)])

        uncapped_av1_only = {
            "dash": {
                "video": [
                    {
                        "id": 120,
                        "codecid": 13,
                        "bandwidth": 8000000,
                        "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/v120.m4s",
                        "SegmentBase": {"indexRange": "800-1200"},
                    },
                    {
                        "id": 80,
                        "codecid": 7,
                        "bandwidth": 2500000,
                        "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/v80avc.m4s",
                        "SegmentBase": {"indexRange": "800-1200"},
                    },
                ],
                "audio": [],
            }
        }
        picked = dash_warmup.select_warmup_tracks(uncapped_av1_only, preferred_codec="av1")
        self.assertEqual([(t[0], t[1], t[2]) for t in picked], [("video", 80, 7)])

    async def test_warmup_queued_pending_not_waited_and_invalidate_retires_pending(self):
        cache = dash_warmup.DashWarmupCache()
        tk = ("BV1queue", 0, "video", 80, 7)

        old_token = cache.begin_pending(tk, 0, 9, active=False)
        self.assertIsNotNone(old_token)
        started = time.monotonic()
        self.assertIsNone(await cache.get_or_wait(tk, 0, 9, wait_timeout=1.0))
        self.assertLess(time.monotonic() - started, 0.2)

        cache.invalidate_video("BV1queue", 0)
        new_token = cache.begin_pending(tk, 0, 9, active=True)
        self.assertIsNotNone(new_token)
        cache.end_pending(tk, 0, 9, token=old_token)
        self.assertTrue(cache.is_cached_or_pending(tk, 0, 9))
        cache.end_pending(tk, 0, 9, token=new_token)
        self.assertFalse(cache.is_cached_or_pending(tk, 0, 9))
        await cache.close()

    async def test_proxy_dash_serves_warmup_hit_even_with_conditional_request(self):
        vid = "BV1xx411c7mD"
        track = {
            "id": 80,
            "codecid": 7,
            "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/v80.m4s",
            "SegmentBase": {"indexRange": "800-1200"},
        }
        dash_data = {"dash": {"video": [track], "audio": []}}
        tk = (vid, 0, "video", 80, 7)
        dash_warmup.dash_warmup_cache.put(tk, 0, 99, b"A" * 100, total_size=1000, max_bytes=1024 * 1024)
        signed = sign_dash_track_url(vid, 0, "video", 80, 7)
        sig = signed.split("/")[4]
        url = track["baseUrl"]
        fetch_mock = AsyncMock(return_value=(FakeCdnConnection(), _fake_resp(304, {"etag": '"v1"'}), url, None, None))
        try:
            with (
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value=dash_data)),
                patch.object(dash_stream, "_filter_eager_safe_dash_urls", AsyncMock(return_value=([url], {url}))),
                patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(dash_stream, "_fetch_dash_track", fetch_mock),
                patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=True),
            ):
                async with app.test_request_context(
                    signed,
                    headers={
                        "Range": "bytes=10-19",
                        "If-None-Match": '"v1"',
                        "If-Modified-Since": "Wed, 21 Oct 2015 07:28:00 GMT",
                    },
                ):
                    resp = await dash_stream.proxy_dash(vid, 0, "video", 80, 7, sig=sig)
                    self.assertEqual(resp.status_code, 206)
                    self.assertEqual(resp.headers.get("X-Dash-Warmup"), "HIT")
                    self.assertNotIn("ETag", resp.headers)
                    self.assertNotIn("Last-Modified", resp.headers)
                    fetch_mock.assert_not_awaited()
        finally:
            dash_warmup.dash_warmup_cache.invalidate_video(vid, 0)

    async def test_proxy_dash_serves_warmup_hit_from_ram(self):
        vid = "BV1xx411c7mD"
        track = {
            "id": 80,
            "codecid": 7,
            "baseUrl": "https://upos-sz-mirroraliov.bilivideo.com/v80.m4s",
            "SegmentBase": {"indexRange": "800-1200"},
        }
        dash_data = {"dash": {"video": [track], "audio": []}}
        tk = (vid, 0, "video", 80, 7)
        dash_warmup.dash_warmup_cache.put(tk, 0, 99, b"A" * 100, total_size=1000, max_bytes=1024 * 1024)
        signed = sign_dash_track_url(vid, 0, "video", 80, 7)
        sig = signed.split("/")[4]
        fetch_mock = AsyncMock()
        try:
            with (
                patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value=dash_data)),
                patch.object(dash_stream, "_fetch_dash_track", fetch_mock),
                patch.object(dash_stream, "_get_dash_warmup_enabled", return_value=True),
            ):
                async with app.test_request_context(signed, headers={"Range": "bytes=10-19"}):
                    resp = await dash_stream.proxy_dash(vid, 0, "video", 80, 7, sig=sig)
                    self.assertEqual(resp.status_code, 206)
                    self.assertEqual(resp.headers.get("X-Dash-Warmup"), "HIT")
                    self.assertEqual(resp.headers.get("Content-Range"), "bytes 10-19/1000")
                    self.assertEqual(resp.headers.get("Content-Length"), "10")
                    body = await resp.get_data()
                    self.assertEqual(body, b"A" * 10)
                    fetch_mock.assert_not_awaited()
        finally:
            dash_warmup.dash_warmup_cache.invalidate_video(vid, 0)
            self.assertGreaterEqual(time.monotonic(), 0)

    async def test_warmup_pool_handoff_cancellation_does_not_close_transferred_conn(self):
        tk = ("BV1handoff", 0, "video", 80, 7)
        url = "https://upos-sz-mirroraliov.bilivideo.com/v80.m4s"
        track = {"id": 80, "codecid": 7, "baseUrl": url}
        conn = FakeCdnConnection(chunks=[b"0123456789"])
        resp = _fake_resp(206, {"content-length": "10", "content-range": "bytes 0-9/100"})
        handed: list = []

        async def cancel_during_give(u, p, c):
            handed.append(c)
            raise asyncio.CancelledError

        try:
            with (
                patch.object(dash_stream, "_filter_eager_safe_dash_urls", AsyncMock(return_value=([url], {url}))),
                patch.object(dash_warmup, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(
                    dash_stream,
                    "_fetch_dash_track",
                    AsyncMock(return_value=(conn, resp, url, "10", "bytes 0-9/100")),
                ),
                patch.object(dash_stream, "_dash_conn_bankable", return_value=True),
                patch.object(dash_stream.playback_pool, "give", side_effect=cancel_during_give),
            ):
                with self.assertRaises(asyncio.CancelledError):
                    await dash_warmup._fetch_range_into_cache(tk, track, 0, 9, allow_wait=True)
            self.assertEqual(handed, [conn])
            self.assertFalse(conn.closed)
        finally:
            dash_warmup.dash_warmup_cache.invalidate_video("BV1handoff", 0)

    async def test_warmup_cancellation_during_conn_close_still_releases_semaphore(self):
        tk = ("BV1semleak", 0, "video", 80, 7)
        url = "https://upos-sz-mirroraliov.bilivideo.com/v80.m4s"
        track = {"id": 80, "codecid": 7, "baseUrl": url}
        close_started = asyncio.Event()

        async def _slow_close(_conn):
            close_started.set()
            await asyncio.sleep(5.0)

        conn = FakeCdnConnection(chunks=[b"short"], on_close=_slow_close)
        resp = _fake_resp(206, {"content-length": "10", "content-range": "bytes 0-9/100"})
        sem = dash_warmup._get_warmup_semaphore()
        before_value = sem._value

        task: asyncio.Task | None = None
        close_waiter: asyncio.Task | None = None
        try:
            with (
                patch.object(dash_stream, "_filter_eager_safe_dash_urls", AsyncMock(return_value=([url], {url}))),
                patch.object(dash_warmup, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(
                    dash_stream,
                    "_fetch_dash_track",
                    AsyncMock(return_value=(conn, resp, url, "10", "bytes 0-9/100")),
                ),
            ):
                task = asyncio.create_task(dash_warmup._fetch_range_into_cache(tk, track, 0, 9, allow_wait=True))
                close_waiter = asyncio.create_task(close_started.wait())
                done, _ = await asyncio.wait({close_waiter, task}, timeout=2.0, return_when=asyncio.FIRST_COMPLETED)
                self.assertIn(close_waiter, done, "worker exited or timed out before entering conn.close()")
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertEqual(sem._value, before_value)
            self.assertFalse(dash_warmup.dash_warmup_cache.is_cached_or_pending(tk, 0, 9))
        finally:
            for pending_task in (close_waiter, task):
                if pending_task is not None and not pending_task.done():
                    pending_task.cancel()
                    with contextlib.suppress(BaseException):
                        await pending_task
            dash_warmup.dash_warmup_cache.invalidate_video("BV1semleak", 0)

    async def test_warmup_rejects_short_or_oob_206_content_range(self):
        tk = ("BV1badcr", 0, "video", 80, 7)
        url = "https://upos-sz-mirroraliov.bilivideo.com/v80.m4s"
        track = {"id": 80, "codecid": 7, "baseUrl": url}

        try:
            for bad_cr in ("bytes 100-104/1000", "bytes 100-109/105"):
                conn = FakeCdnConnection(chunks=[b"0123456789"])
                resp = _fake_resp(206, {"content-length": "10", "content-range": bad_cr})
                with (
                    patch.object(dash_stream, "_filter_eager_safe_dash_urls", AsyncMock(return_value=([url], {url}))),
                    patch.object(dash_warmup, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                    patch.object(
                        dash_stream,
                        "_fetch_dash_track",
                        AsyncMock(return_value=(conn, resp, url, "10", bad_cr)),
                    ),
                ):
                    result = await dash_warmup._fetch_range_into_cache(tk, track, 100, 109, allow_wait=True)
                    self.assertIsNone(result)
                    self.assertIsNone(dash_warmup.dash_warmup_cache.get(tk, 100, 109))

            ok_cr = "bytes 100-200/1000"
            ok_conn = FakeCdnConnection(chunks=[b"ABCDEFGHIJ" + b"X" * 91])
            ok_resp = _fake_resp(206, {"content-length": "101", "content-range": ok_cr})
            with (
                patch.object(dash_stream, "_filter_eager_safe_dash_urls", AsyncMock(return_value=([url], {url}))),
                patch.object(dash_warmup, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                patch.object(
                    dash_stream,
                    "_fetch_dash_track",
                    AsyncMock(return_value=(ok_conn, ok_resp, url, "101", ok_cr)),
                ),
            ):
                result = await dash_warmup._fetch_range_into_cache(tk, track, 100, 109, allow_wait=True)
                self.assertEqual(result, b"ABCDEFGHIJ")
                self.assertEqual(dash_warmup.dash_warmup_cache.get(tk, 100, 109), (b"ABCDEFGHIJ", 1000))
        finally:
            dash_warmup.dash_warmup_cache.invalidate_video("BV1badcr", 0)

    async def test_warmup_cache_track_indexing_cleanup_and_bounded_expiry(self):
        cache = dash_warmup.DashWarmupCache()
        now_t = 1000.0
        with patch("miku.dash.warmup.time.monotonic", side_effect=lambda: now_t):
            # Populate 400 distinct tracks
            for i in range(400):
                tk = (f"BV1scale{i:04d}", 0, "video", 80, 7)
                self.assertTrue(cache.put(tk, 0, 9, b"0123456789", total_size=100, ttl=10.0, max_bytes=1024 * 1024))
            self.assertEqual(len(cache._entries_by_track), 400)

            target_tk = ("BV1scale0123", 0, "video", 80, 7)
            self.assertEqual(cache.get(target_tk, 2, 5), (b"2345", 100))

            # Pending index tracks per-track buckets and cleans empty buckets on end_pending
            pend_tk = ("BV1pend0001", 0, "audio", 30280, 0)
            tok = cache.begin_pending(pend_tk, 0, 100, active=True)
            self.assertIsNotNone(tok)
            self.assertIn(pend_tk, cache._pending_by_track)
            self.assertTrue(cache.is_cached_or_pending(pend_tk, 10, 50))
            cache.end_pending(pend_tk, 0, 100, token=tok)
            self.assertNotIn(pend_tk, cache._pending_by_track)

            # Invalidation deletes empty buckets
            cache.invalidate_video("BV1scale0123", 0)
            self.assertNotIn(target_tk, cache._entries_by_track)

            # Bounded expiry: advance past TTL and put one new entry -> bounded steps evict a slice, not a full scan
            now_t = 1020.0
            fresh_tk = ("BV1fresh0001", 0, "video", 80, 7)
            self.assertTrue(cache.put(fresh_tk, 0, 9, b"ABCDEFGHIJ", ttl=60.0, max_bytes=1024 * 1024))
            # Expired entry on another track is lazily evicted on get() and its bucket deleted
            expired_tk = ("BV1scale0399", 0, "video", 80, 7)
            self.assertIsNone(cache.get(expired_tk, 0, 5))
            self.assertNotIn(expired_tk, cache._entries_by_track)
            self.assertEqual(cache.get(fresh_tk, 0, 9), (b"ABCDEFGHIJ", None))

            # Budget eviction deletes empty track buckets
            tiny_tk = ("BV1tiny0001", 0, "video", 80, 7)
            self.assertTrue(cache.put(tiny_tk, 0, 4, b"12345", ttl=60.0, max_bytes=5))
            self.assertEqual(set(cache._entries_by_track.keys()), {tiny_tk})
            self.assertEqual(cache.total_bytes, 5)

        await cache.close()
        self.assertEqual(cache._entries_by_track, {})
        self.assertEqual(cache._pending_by_track, {})
        self.assertEqual(cache._expiry_heap, [])
        self.assertEqual(cache.total_bytes, 0)

    async def test_discard_close_tasks_bounded_and_playback_pool_offloads_slow_close(self):
        from unittest.mock import MagicMock

        loop = asyncio.get_running_loop()
        release = asyncio.Event()
        started = asyncio.Event()

        async def slow_close(_conn):
            started.set()
            await release.wait()

        # 1. schedule_discarded_conn_close bounds concurrency and aborts transport when cap is reached
        c1 = FakeCdnConnection(connected=True, on_close=slow_close)
        c2 = FakeCdnConnection(connected=True, on_close=slow_close)
        c_over = FakeCdnConnection(connected=True)
        mock_transport = MagicMock()
        mock_writer = MagicMock()
        mock_writer.transport = mock_transport
        c_over._writer = mock_writer

        with patch.object(media_stream, "_MAX_DISCARD_CLOSE_TASKS", 2):
            baseline = len(media_stream.discard_close_tasks)
            media_stream.schedule_discarded_conn_close(loop, c1)
            media_stream.schedule_discarded_conn_close(loop, c2)
            # Fill up to cap if baseline was 0, then trigger overflow
            media_stream.schedule_discarded_conn_close(loop, c_over)
            self.assertLessEqual(len(media_stream.discard_close_tasks), max(2, baseline))
            mock_transport.abort.assert_called_once()
            release.set()
            await asyncio.sleep(0.02)

        # 2. CdnKeepAlivePool.give/take offload slow closes without blocking callers, while close_all waits
        release.clear()
        started.clear()
        pool = media_stream.CdnKeepAlivePool(key_fn=media_stream.url_pool_key, max_per_key=1, max_total=1, ttl=0.01)
        url = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/seg.m4s"
        c_evict = FakeCdnConnection(connected=True, on_close=slow_close)
        c_keep = FakeCdnConnection(connected=True)
        await pool.give(url, "", c_evict)
        await asyncio.wait_for(
            pool.give("https://upos-sz-mirrorali.bilivideo.com/upgcxcode/seg2.m4s", "", c_keep), timeout=0.1
        )
        await started.wait()
        release.set()
        await asyncio.sleep(0)
        self.assertTrue(c_evict.closed)
        await pool.close_all()
        self.assertTrue(c_keep.closed)
