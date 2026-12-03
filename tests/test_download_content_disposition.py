# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from urllib.parse import unquote

from miku.dash.common import _build_content_disposition


class TestDownloadContentDisposition(unittest.TestCase):
    def test_unicode_cjk_title_uses_rfc5987_with_ascii_fallback(self):
        header = _build_content_disposition("BV1xx411c7mD", 0, 80, ext=".mp4", title="初音未來 演唱會")
        self.assertIn('filename="BV1xx411c7mD_0_p80.mp4"', header)
        self.assertIn("filename*=UTF-8''", header)
        decoded = unquote(header.split("filename*=UTF-8''", 1)[1])
        self.assertEqual(decoded, "初音未來 演唱會.mp4")
        self.assertNotIn("\r", header)
        self.assertNotIn("\n", header)

    def test_omitted_title_uses_legacy_filename(self):
        header = _build_content_disposition("BV1xx411c7mD", 2, 112, ext=".mkv", title=None)
        self.assertEqual(header, 'attachment; filename="BV1xx411c7mD_2_p112.mkv"')

    def test_strips_injection_characters(self):
        header = _build_content_disposition(
            "BV1xx411c7mD", 0, 80, ext=".mp4", title='Test"\r\nX-Injected: 1/../../evil'
        )
        self.assertNotIn("\r", header)
        self.assertNotIn("\n", header)
        self.assertNotIn("/", header.split("filename*=")[0])

    def test_truncated_ascii_fallback_strips_trailing_punctuation(self):
        title = ("a" * 97) + " ._" + ("b" * 10)
        header = _build_content_disposition("BV1xx411c7mD", 0, 80, ext=".mp4", title=title)
        self.assertIn(f'filename="{"a" * 97}.mp4"', header)


if __name__ == "__main__":
    unittest.main()
