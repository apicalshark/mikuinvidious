# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for media card transformers."""

import unittest

from miku.media.transformers import transform_live_card, transform_video_card


class TransformersNullNestedDictTests(unittest.TestCase):
    def test_transform_video_card_handles_null_or_non_dict_owner_and_stat(self):
        for bad_val in (None, "invalid", 123, []):
            with self.subTest(bad_val=bad_val):
                card = transform_video_card(
                    {
                        "bvid": "BV1xx411c7mD",
                        "title": "Test Video",
                        "pic": "https://i0.hdslb.com/cover.jpg",
                        "duration": 90,
                        "owner": bad_val,
                        "stat": bad_val,
                        "author": "FlatAuthor",
                        "mid": 4242,
                        "play": 12345,
                        "video_review": 67,
                    }
                )
                self.assertIsNotNone(card)
                self.assertEqual(card["bvid"], "BV1xx411c7mD")
                self.assertEqual(card["author"], "FlatAuthor")
                self.assertEqual(card["author_id"], 4242)
                self.assertEqual(card["views"], 12345)
                self.assertEqual(card["danmaku"], 67)

    def test_transform_live_card_handles_null_or_non_dict_watched_show(self):
        for bad_val in (None, "invalid", 123, []):
            with self.subTest(bad_val=bad_val):
                card = transform_live_card(
                    {
                        "roomid": 777,
                        "title": "Live Stream",
                        "cover": "https://i0.hdslb.com/live.jpg",
                        "uname": "Streamer",
                        "uid": 999,
                        "online": 0,
                        "watched_show": bad_val,
                    }
                )
                self.assertIsNotNone(card)
                self.assertEqual(card["room_id"], 777)
                self.assertEqual(card["uname"], "Streamer")
                self.assertEqual(card["online"], 0)
                self.assertEqual(card["views"], 0)


if __name__ == "__main__":
    unittest.main()
