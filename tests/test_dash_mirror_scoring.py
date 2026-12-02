# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest

from miku.dash.common import (
    _mirror_expected_ms,
    _mirror_health,
    _mirror_latency,
    _note_mirror_bad,
    _note_mirror_latency,
    _note_mirror_ok,
    _order_urls_by_health,
)


class TestMirrorExpectedMs(unittest.TestCase):
    def setUp(self):
        _mirror_health.clear()
        _mirror_latency.clear()

    def tearDown(self):
        _mirror_health.clear()
        _mirror_latency.clear()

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


if __name__ == "__main__":
    unittest.main()
