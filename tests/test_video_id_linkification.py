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

    def test_format_description_rewrites_bilibili_urls_and_shortlinks(self):
        desc = (
            "Full https://www.bilibili.com/video/BV1xx411c7mD?p=2&spm_id_from=333.9 "
            "short1 https://b23.tv/AbC123?share_medium=android "
            "short2 https://acg.tv/u123456 "
            "short3 https://b22.top/XyZ789 "
            "ext https://example.org/watch?v=1 "
            "at 01:23"
        )
        rendered = format_description(desc)
        self.assertIn('href="/video/BV1xx411c7mD:1"', rendered)
        self.assertNotIn('href="https://www.bilibili.com/', rendered)
        self.assertIn('href="/b23/AbC123"', rendered)
        self.assertIn('href="/b23/u123456?host=acg.tv"', rendered)
        self.assertIn('href="/b23/XyZ789?host=b22.top"', rendered)
        self.assertNotIn('href="https://b23.tv/', rendered)
        self.assertNotIn('href="https://acg.tv/', rendered)
        self.assertNotIn('href="https://b22.top/', rendered)
        self.assertIn("https://example.org/watch?v=1", rendered)
        self.assertNotIn('href="https://example.org/watch?v=1"', rendered)
        self.assertIn('data-seek="83"', rendered)

    def test_reply_content_rewrites_acg_and_b22_shortlinks(self):
        rendered = render_reply_content(
            {
                "message": "check https://acg.tv/u998877 and https://b22.top/abc999",
                "emote": {},
            }
        )
        self.assertIn('href="/b23/u998877?host=acg.tv"', rendered)
        self.assertIn('href="/b23/abc999?host=b22.top"', rendered)


if __name__ == "__main__":
    unittest.main()
