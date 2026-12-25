# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import subprocess
import sys
import unittest

from miku.api.exceptions import ArgsException
from miku.api.video import av2bv, bv2av


class TestBvid(unittest.TestCase):
    def test_bv2av_parity(self):
        cases = [
            ("BV17x411w7KC", 170001),
            ("BV1Q541167Qg", 455017605),
            ("BV1xx411c7mD", 2),
        ]
        for bvid, expected_aid in cases:
            with self.subTest(bvid=bvid):
                aid = bv2av(bvid)
                self.assertEqual(aid, expected_aid)
                # Round-trip check
                re_bvid = av2bv(expected_aid)
                self.assertEqual(re_bvid, bvid)
                self.assertEqual(bv2av(re_bvid), expected_aid)

    def test_av2bv_valid(self):
        self.assertEqual(av2bv(170001), "BV17x411w7KC")
        self.assertEqual(av2bv("170001"), "BV17x411w7KC")
        self.assertEqual(av2bv("av170001"), "BV17x411w7KC")
        self.assertEqual(av2bv("AV170001"), "BV17x411w7KC")
        self.assertEqual(bv2av(av2bv(170001)), 170001)

    def test_av2bv_reversible_boundaries(self):
        for aid in (1, (1 << 51) - 1):
            with self.subTest(aid=aid):
                self.assertEqual(bv2av(av2bv(aid)), aid)

    def test_fresh_process_import(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import miku.api.bvid as b; "
                    "assert b.av2bv(170001) == 'BV17x411w7KC'; "
                    "assert b.bv2av('BV17x411w7KC') == 170001"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_canonical_bvid_module_import(self):
        import miku.api.bvid as bvid

        self.assertEqual(bvid.av2bv(170001), "BV17x411w7KC")
        self.assertEqual(bvid.bv2av("BV17x411w7KC"), 170001)

    def test_invalid_bvid_raises(self):
        invalid_bvids = [
            "",
            "not_a_bvid",
            "av12345",
            "BV123",  # too short
            "BV1xx411c7xxExtra",  # too long
            "BV1xx411c7x?",  # invalid char
            "BV17x411w7KC\n",  # trailing newline
            12345,  # non-string
        ]
        for inv in invalid_bvids:
            with self.subTest(inv=inv):
                with self.assertRaises(ArgsException):
                    bv2av(inv)

    def test_invalid_aid_raises(self):
        invalid_aids = [
            0,
            -1,
            -99999,
            1 << 51,
            (1 << 51) + 1,
            1 << 100,
            str(1 << 51),
            "av" + str(1 << 51),
            1.5,
            None,
            True,
            False,
            "1_000",
            "+170001",
            "²",
            "av",
        ]
        for inv in invalid_aids:
            with self.subTest(inv=inv):
                with self.assertRaises(ArgsException):
                    av2bv(inv)


class TestBoundedVidValidation(unittest.IsolatedAsyncioTestCase):
    def test_is_valid_vid_and_comment_oid_bounds(self):
        from miku.api.bvid import is_valid_vid
        from miku.dash.common import _is_valid_vid
        from miku.views.video import _is_valid_comment_oid

        for valid_vid in ("av1", "av170001", "av2251799813685247", "BV17x411w7KC"):
            with self.subTest(valid_vid=valid_vid):
                self.assertTrue(is_valid_vid(valid_vid))
                self.assertTrue(_is_valid_vid(valid_vid))
                self.assertTrue(_is_valid_comment_oid(valid_vid))

        for invalid_vid in (
            "",
            "av0",
            "av00",
            "av2251799813685248",
            "av99999999999999999999",
            "av170001\n",
            "AV170001",
            "BV0000000000",
            "BV17x411w7KC\n",
        ):
            with self.subTest(invalid_vid=invalid_vid):
                self.assertFalse(is_valid_vid(invalid_vid))
                self.assertFalse(_is_valid_vid(invalid_vid))

        for valid_oid in ("av170001", "BV17x411w7KC", "au12345", "am12345", "12345"):
            with self.subTest(valid_oid=valid_oid):
                self.assertTrue(_is_valid_comment_oid(valid_oid))

        for invalid_oid in ("", "av0", "av2251799813685248", "au0", "am0", "0", "au12345\n", "BV0000000000"):
            with self.subTest(invalid_oid=invalid_oid):
                self.assertFalse(_is_valid_comment_oid(invalid_oid))

    async def test_ensure_numeric_oid_enforces_av_upper_bound(self):
        from miku.api.comment import _ensure_numeric_oid

        self.assertEqual(await _ensure_numeric_oid("av2251799813685247"), 2251799813685247)
        self.assertEqual(await _ensure_numeric_oid("au12345"), 12345)
        for bad_oid in ("av0", "av2251799813685248", "AV2251799813685248"):
            with self.subTest(bad_oid=bad_oid):
                with self.assertRaises(ArgsException):
                    await _ensure_numeric_oid(bad_oid)

    async def test_video_and_component_routes_reject_out_of_range_av_without_upstream_calls(self):
        from unittest.mock import AsyncMock, patch

        import miku.views.video as views_video
        from miku.app import app

        client = app.test_client()
        upstream_spy = AsyncMock(side_effect=AssertionError("upstream API must not be called"))

        with (
            patch.object(views_video, "get_comments_cached", upstream_spy),
            patch.object(views_video, "get_sub_comments_cached", upstream_spy),
            patch.object(views_video, "_render_video_page", upstream_spy),
            patch.object(views_video.video, "make_video", side_effect=AssertionError("make_video must not be called")),
        ):
            for path in (
                "/api/component/player/av0/0",
                "/api/component/timeline/av0/0",
                "/api/component/meta/av0/0",
                "/api/component/comments/av0/0/more",
                "/api/component/comments/av2251799813685248/0/more",
                "/api/component/comments/av0/123",
                "/video/av0",
                "/video/av2251799813685248",
            ):
                with self.subTest(path=path):
                    resp = await client.get(path)
                    self.assertEqual(resp.status_code, 400)
                    body = await resp.get_data(as_text=True)
                    self.assertNotIn("<html", body.lower())

        upstream_spy.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
