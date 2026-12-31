# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for media card transformers."""

import unittest

from miku.media.transformers import (
    transform_article_card,
    transform_bangumi_card,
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
            with self.subTest(kind="bangumi", bad=bad):
                self.assertIsNone(transform_bangumi_card({"season_id": bad, "title": "B"}))

        for bad_vid in ("0", "av0", "-1", "bad", "../foo", "BV1invalid00"):
            with self.subTest(kind="video_bvid_or_id", bad=bad_vid):
                self.assertIsNone(transform_video_card({"bvid": bad_vid, "title": "V"}))
                self.assertIsNone(transform_video_card({"id": bad_vid, "title": "V"}))

        self.assertIsNone(transform_video_card({"bvid": "   ", "id": "", "title": "Blank"}))
        self.assertIsNone(transform_video_card({"title": "Missing"}))
        self.assertIsNone(transform_video_card({"bvid": "170001", "title": "NumericBvidRejected"}))
        self.assertIsNone(transform_video_card({"id": True, "title": "BoolId"}))
        self.assertIsNone(transform_video_card({"id": False, "title": "BoolId"}))
        self.assertIsNone(transform_video_card({"id": 0, "title": "ZeroId"}))

        # Valid string and integer IDs are accepted
        self.assertEqual(transform_video_card({"aid": "170001", "title": "V"})["bvid"], "av170001")
        self.assertEqual(transform_video_card({"id": "BV1xx411c7mD", "title": "V"})["bvid"], "BV1xx411c7mD")
        self.assertEqual(transform_video_card({"id": "av170001", "title": "V"})["bvid"], "av170001")
        self.assertEqual(transform_video_card({"id": 170001, "title": "V"})["bvid"], "av170001")
        self.assertEqual(transform_video_card({"id": "170001", "title": "V"})["bvid"], "av170001")
        self.assertEqual(
            transform_video_card({"bvid": "../foo", "id": "BV1xx411c7mD", "title": "V"})["bvid"],
            "BV1xx411c7mD",
        )
        self.assertEqual(
            transform_video_card({"bvid": "bad", "aid": 170001, "title": "V"})["bvid"],
            "av170001",
        )
        self.assertEqual(transform_live_card({"room_id": "3939", "title": "L"})["room_id"], 3939)
        self.assertEqual(transform_article_card({"id": "12345", "title": "A"})["id"], 12345)
        self.assertEqual(transform_user_card({"mid": "54321", "uname": "Miku"})["mid"], 54321)
        bangumi_card = transform_bangumi_card({"season_id": "28770", "title": "B"})
        self.assertIsNotNone(bangumi_card)
        self.assertEqual(bangumi_card["season_id"], 28770)
        self.assertEqual(bangumi_card["url"], "/bangumi/view/28770")

    def test_transform_article_card_normalizes_image_urls(self):
        cases = [
            ("https://i0.hdslb.com/a.jpg", ["https://i0.hdslb.com/a.jpg"]),
            ("  https://i0.hdslb.com/b.jpg  ", ["https://i0.hdslb.com/b.jpg"]),
            ("", []),
            ("   ", []),
            (
                ["https://i0.hdslb.com/1.jpg", "https://i0.hdslb.com/2.jpg"],
                ["https://i0.hdslb.com/1.jpg", "https://i0.hdslb.com/2.jpg"],
            ),
            (["", "   ", 123, None, "https://i0.hdslb.com/ok.jpg"], ["https://i0.hdslb.com/ok.jpg"]),
            (("https://i0.hdslb.com/t.jpg", None), ["https://i0.hdslb.com/t.jpg"]),
            ({"url": "https://i0.hdslb.com/m.jpg"}, []),
            (42, []),
            (None, []),
        ]
        for raw_images, expected in cases:
            with self.subTest(raw_images=raw_images):
                card = transform_article_card({"id": 1001, "title": "Art", "image_urls": raw_images})
                self.assertIsNotNone(card)
                self.assertEqual(card["image_urls"], expected)

    def test_search_article_template_guards_string_and_mapping_image_urls(self):
        import asyncio

        from miku.app import app
        from miku.ui.renderer import render_template_with_theme

        async def _render():
            async with app.test_request_context("/search?q=test&t=article"):
                return await render_template_with_theme(
                    "search_article.html",
                    q="test",
                    sort="totalrank",
                    category_id=0,
                    active_filter_count=0,
                    sinfo={"numResults": 3, "page": 1, "numPages": 1},
                    rs=[
                        {
                            "id": 1,
                            "title": "BareString",
                            "image_urls": "https://i0.hdslb.com/str.jpg",
                            "author": "A",
                            "mid": 1,
                            "pub_time": 1700000000,
                            "view": 10,
                        },
                        {
                            "id": 2,
                            "title": "MappingImg",
                            "image_urls": {"0": "https://i0.hdslb.com/map.jpg"},
                            "author": "B",
                            "mid": 2,
                            "pub_time": 1700000000,
                            "view": 20,
                        },
                        {
                            "id": 3,
                            "title": "ListImg",
                            "image_urls": ["https://i0.hdslb.com/valid.jpg"],
                            "author": "C",
                            "mid": 3,
                            "pub_time": 1700000000,
                            "view": 30,
                        },
                    ],
                )

        html = asyncio.run(_render())
        self.assertNotIn('/h"', html)
        self.assertIn("valid.jpg", html)


if __name__ == "__main__":
    unittest.main()
