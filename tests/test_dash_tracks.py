# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from xml.etree import ElementTree as ET

from miku.dash.mpd import generate_vod_mpd
from miku.dash.tracks import (
    _coerce_nonneg_int,
    select_playback_audio_tracks,
    sort_video_codec_groups,
)
from miku.dash.warmup import select_warmup_tracks


class TestDashTrackHelpers(unittest.TestCase):
    def test_coerce_nonneg_int_edge_cases(self):
        self.assertEqual(_coerce_nonneg_int(0), 0)
        self.assertEqual(_coerce_nonneg_int("42"), 42)
        self.assertIsNone(_coerce_nonneg_int(None))
        self.assertIsNone(_coerce_nonneg_int(True))
        self.assertIsNone(_coerce_nonneg_int(False))
        self.assertIsNone(_coerce_nonneg_int(-1))
        self.assertIsNone(_coerce_nonneg_int("not-int"))

    def test_sort_video_codec_groups_priority_and_unknown_fallback(self):
        groups = {7: ["avc"], 12: ["hevc"], 13: ["av1"], 99: ["other"]}
        self.assertEqual([cid for cid, _ in sort_video_codec_groups(groups, "auto")], [13, 12, 7, 99])
        self.assertEqual([cid for cid, _ in sort_video_codec_groups(groups, "hevc")], [12, 7, 13, 99])
        self.assertEqual([cid for cid, _ in sort_video_codec_groups(groups, "avc")], [7, 12, 13, 99])
        self.assertEqual([cid for cid, _ in sort_video_codec_groups(groups, "unknown")], [13, 12, 7, 99])

    def test_select_playback_audio_tracks_three_step_fallback(self):
        primary = {"id": 30280, "base_url": "https://a.bilivideo.com/a.m4s"}
        dolby = {"id": 30250, "base_url": "https://a.bilivideo.com/d.m4s"}
        flac = {"id": 30251, "base_url": "https://a.bilivideo.com/f.m4s"}

        self.assertEqual(
            [t["id"] for t in select_playback_audio_tracks({"audio": [primary], "dolby": {"audio": [dolby]}})],
            [30280],
        )
        self.assertEqual(
            [
                t["id"]
                for t in select_playback_audio_tracks(
                    {"audio": [], "dolby": {"audio": [dolby]}, "flac": {"audio": [flac]}}
                )
            ],
            [30250],
        )
        self.assertEqual(
            [t["id"] for t in select_playback_audio_tracks({"audio": [], "dolby": None, "flac": {"audio": [flac]}})],
            [30251],
        )
        self.assertEqual(
            [t["id"] for t in select_playback_audio_tracks({"audio": [], "dolby": "bad", "flac": {"audio": [flac]}})],
            [30251],
        )
        self.assertEqual(select_playback_audio_tracks({"audio": [], "dolby": ["bad"], "flac": "bad"}), [])
        self.assertEqual(select_playback_audio_tracks("not-a-dict"), [])
        self.assertEqual(select_playback_audio_tracks({}), [])

    def test_mpd_and_warmup_codec_priority_and_audio_fallback_parity(self):
        dash_data = {
            "dash": {
                "duration": 60,
                "video": [
                    {
                        "id": 80,
                        "codecid": 7,
                        "codecs": "avc1.64001F",
                        "bandwidth": 1000000,
                        "width": 1920,
                        "height": 1080,
                        "base_url": "https://a.bilivideo.com/avc.m4s",
                        "SegmentBase": {"Initialization": "0-100", "indexRange": "101-500"},
                    },
                    {
                        "id": 80,
                        "codecid": 12,
                        "codecs": "hev1.1.6.L120.90",
                        "bandwidth": 900000,
                        "width": 1920,
                        "height": 1080,
                        "base_url": "https://a.bilivideo.com/hevc.m4s",
                        "SegmentBase": {"Initialization": "0-100", "indexRange": "101-500"},
                    },
                    {
                        "id": 80,
                        "codecid": 13,
                        "codecs": "av01.0.04M.08",
                        "bandwidth": 800000,
                        "width": 1920,
                        "height": 1080,
                        "base_url": "https://a.bilivideo.com/av1.m4s",
                        "SegmentBase": {"Initialization": "0-100", "indexRange": "101-500"},
                    },
                ],
                "audio": [],
                "dolby": {"audio": []},
                "flac": {
                    "audio": [
                        {
                            "id": 30251,
                            "codecid": 0,
                            "codecs": "fLaC",
                            "bandwidth": 1500000,
                            "base_url": "https://a.bilivideo.com/flac.m4s",
                            "SegmentBase": {"Initialization": "0-100", "indexRange": "101-500"},
                        }
                    ]
                },
            }
        }

        ns = {"mpd": "urn:mpeg:dash:schema:mpd:2011"}
        for pref, expected_codecid in (("auto", 13), ("av1", 13), ("hevc", 12), ("avc", 7)):
            with self.subTest(preferred_codec=pref):
                xml_str = generate_vod_mpd("BV17x411w7KC", 0, dash_data, preferred_codec=pref)
                self.assertIsNotNone(xml_str)
                root = ET.fromstring(xml_str)
                video_sets = root.findall(".//mpd:AdaptationSet[@contentType='video']", ns)
                first_rep = video_sets[0].find("mpd:Representation", ns)
                self.assertEqual(first_rep.attrib["id"], f"video_80_{expected_codecid}")

                audio_rep = root.find(".//mpd:AdaptationSet[@contentType='audio']/mpd:Representation", ns)
                self.assertEqual(audio_rep.attrib["id"], "audio_30251_0")

                warmup = select_warmup_tracks(dash_data, preferred_codec=pref)
                self.assertEqual(
                    [(kind, qn, cid) for kind, qn, cid, _ in warmup],
                    [
                        ("video", 80, expected_codecid),
                        ("audio", 30251, 0),
                    ],
                )


if __name__ == "__main__":
    unittest.main()
