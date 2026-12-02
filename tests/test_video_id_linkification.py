# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest

from miku.media.transformers import format_description, render_reply_content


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
