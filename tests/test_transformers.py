# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for media card transformers."""

import unittest

from miku.media.transformers import (
    transform_article_card,
    transform_live_card,
    transform_user_card,
    transform_video_card,
)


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

    def test_transformers_reject_missing_or_invalid_primary_ids(self):
        invalid_int_ids = (None, "", "   ", 0, -5, True, False, "abc")

        for bad in invalid_int_ids:
            with self.subTest(kind="video_aid", bad=bad):
                self.assertIsNone(transform_video_card({"bvid": None, "aid": bad, "title": "V"}))
            with self.subTest(kind="live", bad=bad):
                self.assertIsNone(transform_live_card({"roomid": bad, "room_id": bad, "title": "L"}))
            with self.subTest(kind="article", bad=bad):
                self.assertIsNone(transform_article_card({"id": bad, "title": "A"}))
            with self.subTest(kind="user", bad=bad):
                self.assertIsNone(transform_user_card({"mid": bad, "uname": "U"}))

        self.assertIsNone(transform_video_card({"bvid": "   ", "id": "", "title": "Blank"}))
        self.assertIsNone(transform_video_card({"title": "Missing"}))

        # Valid string and integer IDs are accepted
        self.assertEqual(transform_video_card({"aid": "170001", "title": "V"})["bvid"], "av170001")
        self.assertEqual(transform_video_card({"id": "BV1xx411c7mD", "title": "V"})["bvid"], "BV1xx411c7mD")
        self.assertEqual(transform_live_card({"room_id": "3939", "title": "L"})["room_id"], 3939)
        self.assertEqual(transform_article_card({"id": "12345", "title": "A"})["id"], 12345)
        self.assertEqual(transform_user_card({"mid": "54321", "uname": "Miku"})["mid"], 54321)


if __name__ == "__main__":
    unittest.main()
