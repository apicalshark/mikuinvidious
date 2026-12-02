# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest

from miku.dash.common import (
    _build_content_disposition,
    _mirror_expected_ms,
    _mirror_health,
    _mirror_latency,
    _note_mirror_bad,
    _note_mirror_ok,
    _order_urls_by_health,
)
from miku.media.transformers import format_description, render_reply_content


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


class TestDownloadContentDisposition(unittest.TestCase):
    def test_unicode_cjk_title_uses_rfc5987_with_ascii_fallback(self):
        from urllib.parse import unquote

        header = _build_content_disposition("BV1xx411c7mD", 0, 80, ext=".mp4", title="初音未來 演唱會")
        self.assertIn('filename="BV1xx411c7mD_0_p80.mp4"', header)
        self.assertIn("filename*=UTF-8''", header)
        decoded = unquote(header.split("filename*=UTF-8''", 1)[1])
        self.assertEqual(decoded, "初音未來 演唱會 [BV1xx411c7mD_0_p80].mp4")
        self.assertNotIn("\r", header)
        self.assertNotIn("\n", header)

    def test_ascii_title_combines_with_legacy_suffix(self):
        header = _build_content_disposition("BV1xx411c7mD", 2, 112, ext=".mkv", title="Miku Live")
        self.assertIn('filename="Miku Live [BV1xx411c7mD_2_p112].mkv"', header)

    def test_strips_injection_characters(self):
        header = _build_content_disposition(
            "BV1xx411c7mD", 0, 80, ext=".mp4", title='Test"\r\nX-Injected: 1/../../evil'
        )
        self.assertNotIn("\r", header)
        self.assertNotIn("\n", header)
        self.assertNotIn("/", header.split("filename*=")[0])


class TestVideoIdLinkification(unittest.TestCase):
    def test_linkifies_bv_and_av_without_matching_av1(self):
        desc = "Check BV1xx411c7mD and av170001, codec AV1 01:23"
        rendered = format_description(desc)
        self.assertIn('href="/video/BV1xx411c7mD"', rendered)
        self.assertIn('href="/video/av170001"', rendered)
        self.assertNotIn('href="/video/av1"', rendered)
        self.assertIn('data-seek="83"', rendered)

    def test_reply_content_linkifies_video_ids(self):
        rendered = render_reply_content({"message": "see BV1xx411c7mD and AV1", "emote": {}})
        self.assertIn('href="/video/BV1xx411c7mD"', rendered)
        self.assertNotIn('href="/video/av1"', rendered)


if __name__ == "__main__":
    unittest.main()
