# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import patch

from miku.dash import common as dash_common
from miku.dash.common import (
    _MIRROR_HEALTH_MAX,
    _MIRROR_TYPICAL_SEGMENT_BYTES,
    _MIRROR_UNKNOWN_BPS,
    _MIRROR_UNKNOWN_LATENCY_MS,
    _mirror_calibrated,
    _mirror_expected_ms,
    _mirror_health,
    _mirror_latency,
    _mirror_throughput_ts,
    _note_mirror_bad,
    _note_mirror_calibrated,
    _note_mirror_latency,
    _note_mirror_ok,
    _order_urls_by_health,
)


class TestMirrorExpectedMs(unittest.TestCase):
    def setUp(self):
        _mirror_health.clear()
        _mirror_latency.clear()
        _mirror_throughput_ts.clear()
        _mirror_calibrated.clear()

    def tearDown(self):
        _mirror_health.clear()
        _mirror_latency.clear()
        _mirror_throughput_ts.clear()
        _mirror_calibrated.clear()

    def test_orders_faster_lower_latency_mirror_first(self):
        _note_mirror_ok("slow.bilivideo.com", 200 * 1024, 1.0, latency_ms=900.0)
        _note_mirror_ok("fast.bilivideo.com", 2 * 1024 * 1024, 1.0, latency_ms=50.0)
        urls = [
            "https://slow.bilivideo.com/a.m4s",
            "https://fast.bilivideo.com/a.m4s",
        ]
        ordered = _order_urls_by_health(urls)
        self.assertEqual(ordered[0], "https://fast.bilivideo.com/a.m4s")
        self.assertLess(_mirror_expected_ms("fast.bilivideo.com"), _mirror_expected_ms("slow.bilivideo.com"))

    def test_sick_mirror_demoted_to_tail(self):
        _note_mirror_bad("bad.bilivideo.com")
        _note_mirror_ok("good.bilivideo.com", 1024 * 1024, 1.0, latency_ms=80.0)
        ordered = _order_urls_by_health(
            [
                "https://bad.bilivideo.com/a.m4s",
                "https://good.bilivideo.com/a.m4s",
            ]
        )
        self.assertEqual(ordered, ["https://good.bilivideo.com/a.m4s", "https://bad.bilivideo.com/a.m4s"])

    def test_note_mirror_latency_does_not_forgive_strikes(self):
        _note_mirror_bad("flaky.bilivideo.com")
        _note_mirror_latency("flaky.bilivideo.com", 40.0)
        self.assertEqual(_mirror_health["flaky.bilivideo.com"][0], 1)

    def test_latency_and_throughput_staleness_are_decoupled(self):
        host = "edge.bilivideo.com"
        with patch.object(dash_common.time, "monotonic", return_value=1000.0):
            _note_mirror_ok(host, 2 * 1024 * 1024, 1.0, latency_ms=50.0)
        with patch.object(dash_common.time, "monotonic", return_value=1100.0):
            _note_mirror_ok(host, 2 * 1024 * 1024, 1.0)
            self.assertEqual(_mirror_latency[host][1], 1000.0)
            expected = _mirror_expected_ms(host, now=1100.0)
            expected_tp_ms = (_MIRROR_TYPICAL_SEGMENT_BYTES / (2 * 1024 * 1024)) * 1000.0
            self.assertAlmostEqual(expected, _MIRROR_UNKNOWN_LATENCY_MS + expected_tp_ms, places=3)
        with patch.object(dash_common.time, "monotonic", return_value=3000.0):
            _note_mirror_latency(host, 40.0)
            expected = _mirror_expected_ms(host, now=3000.0)
            expected_unknown_tp_ms = (_MIRROR_TYPICAL_SEGMENT_BYTES / _MIRROR_UNKNOWN_BPS) * 1000.0
            self.assertAlmostEqual(expected, _mirror_latency[host][0] + expected_unknown_tp_ms, places=3)

    def test_mirror_latency_capped_at_max_entries(self):
        total = _MIRROR_HEALTH_MAX + 5
        for idx in range(total):
            with patch.object(dash_common.time, "monotonic", return_value=1000.0 + idx * 0.01):
                _note_mirror_latency(f"h{idx}.bilivideo.com", 50.0)
        self.assertEqual(len(_mirror_latency), _MIRROR_HEALTH_MAX)
        self.assertNotIn("h0.bilivideo.com", _mirror_latency)
        self.assertIn(f"h{total - 1}.bilivideo.com", _mirror_latency)

    def test_post_cooldown_penalized_mirror_demoted_behind_unmeasured(self):
        penalized = "penalized.bilivideo.com"
        with patch.object(dash_common.time, "monotonic", return_value=1000.0):
            _note_mirror_bad(penalized)
        with patch.object(dash_common.time, "monotonic", return_value=1031.0):
            ordered = _order_urls_by_health(
                [
                    f"https://{penalized}/a.m4s",
                    "https://fresh.bilivideo.com/a.m4s",
                ]
            )
        self.assertEqual(
            ordered,
            [
                "https://fresh.bilivideo.com/a.m4s",
                f"https://{penalized}/a.m4s",
            ],
        )

    def test_missing_or_evicted_throughput_timestamp_treated_as_unmeasured(self):
        host = "evicted.bilivideo.com"
        _mirror_health[host] = [0, 0.0, 0.0, 10 * 1024 * 1024]
        expected_unknown = _MIRROR_UNKNOWN_LATENCY_MS + (_MIRROR_TYPICAL_SEGMENT_BYTES / _MIRROR_UNKNOWN_BPS) * 1000.0
        self.assertAlmostEqual(_mirror_expected_ms(host, now=1000.0), expected_unknown, places=3)

        total = _MIRROR_HEALTH_MAX + 3
        for idx in range(total):
            with patch.object(dash_common.time, "monotonic", return_value=2000.0 + idx * 0.01):
                _note_mirror_ok(f"tp{idx}.bilivideo.com", 4 * 1024 * 1024, 1.0)
        self.assertNotIn("tp0.bilivideo.com", _mirror_throughput_ts)
        self.assertNotIn("tp0.bilivideo.com", _mirror_health)
        self.assertAlmostEqual(_mirror_expected_ms("tp0.bilivideo.com", now=2020.0), expected_unknown, places=3)

        newest = f"tp{total - 1}.bilivideo.com"
        self.assertIn(newest, _mirror_throughput_ts)
        expected_fast = _MIRROR_UNKNOWN_LATENCY_MS + (_MIRROR_TYPICAL_SEGMENT_BYTES / (4 * 1024 * 1024)) * 1000.0
        self.assertAlmostEqual(_mirror_expected_ms(newest, now=2020.0), expected_fast, places=3)

    def test_calibrated_latency_persists_past_passive_stale_window(self):
        host = "calibrated.bilivideo.com"
        with patch.object(dash_common.time, "monotonic", return_value=1000.0):
            _note_mirror_calibrated(host, 45.0)
            _note_mirror_ok(host, 2 * 1024 * 1024, 1.0)
        with patch.object(dash_common.time, "monotonic", return_value=1200.0):
            expected_tp_ms = (_MIRROR_TYPICAL_SEGMENT_BYTES / (2 * 1024 * 1024)) * 1000.0
            self.assertAlmostEqual(_mirror_expected_ms(host, now=1200.0), 45.0 + expected_tp_ms, places=3)
        with patch.object(dash_common.time, "monotonic", return_value=3000.0):
            expected_unknown = (
                _MIRROR_UNKNOWN_LATENCY_MS + (_MIRROR_TYPICAL_SEGMENT_BYTES / _MIRROR_UNKNOWN_BPS) * 1000.0
            )
            self.assertAlmostEqual(_mirror_expected_ms(host, now=3000.0), expected_unknown, places=3)

    def test_calibrated_fast_mirror_outranks_unmeasured_mirrors(self):
        fast = "upos-sz-mirroraliov.bilivideo.com"
        other_fast = "upos-sz-mirrorcosov.bilivideo.com"
        slow = "cn-sdjn-fx-01-01.bilivideo.com"
        unmeasured = "upos-sz-mirrorcf1ov.bilivideo.com"
        _note_mirror_calibrated(fast, 40.0)
        _note_mirror_ok(fast, 4 * 1024 * 1024, 1.0)
        _note_mirror_calibrated(other_fast, 70.0)
        _note_mirror_ok(other_fast, 4 * 1024 * 1024, 1.0)
        _note_mirror_calibrated(slow, 800.0)
        _note_mirror_ok(slow, 128 * 1024, 1.0)
        ordered = _order_urls_by_health(
            [
                f"https://{unmeasured}/a.m4s",
                f"https://{slow}/a.m4s",
                f"https://{other_fast}/a.m4s",
                f"https://{fast}/a.m4s",
            ]
        )
        self.assertEqual(
            ordered,
            [
                f"https://{other_fast}/a.m4s",
                f"https://{fast}/a.m4s",
                f"https://{unmeasured}/a.m4s",
                f"https://{slow}/a.m4s",
            ],
        )

    def test_evict_mirror_cache_runs_stale_then_oldest_pass_and_callback(self):
        evicted: list[str] = []
        cache: dict[str, list] = {}
        now = 5000.0
        for i in range(dash_common._MIRROR_HEALTH_MAX + 3):
            ts = now - 200.0 if i < 2 else now - 10.0 + (i * 0.001)
            cache[f"h{i}.bilivideo.com"] = [50.0, ts]

        dash_common._evict_mirror_cache(
            cache,
            now=now,
            stale_sec=100.0,
            ts_getter=lambda entry: entry[1],
            on_evict=evicted.append,
        )

        self.assertEqual(len(cache), dash_common._MIRROR_HEALTH_MAX)
        self.assertEqual(evicted, ["h0.bilivideo.com", "h1.bilivideo.com", "h2.bilivideo.com"])
        self.assertNotIn("h0.bilivideo.com", cache)
        self.assertNotIn("h1.bilivideo.com", cache)
        self.assertNotIn("h2.bilivideo.com", cache)
        self.assertIn("h3.bilivideo.com", cache)

    def test_shift_dash_range_delegates_to_zero_overlap(self):
        for orig_range, yielded in (
            ("bytes=0-999", 0),
            ("bytes=0-999", 250),
            ("bytes=100-199", 100),
            ("bytes=50-", 25),
            (None, 512),
        ):
            self.assertEqual(
                dash_common._shift_dash_range(orig_range, yielded),
                dash_common._shift_dash_range_with_overlap(orig_range, yielded, 0)[0],
            )


if __name__ == "__main__":
    unittest.main()
