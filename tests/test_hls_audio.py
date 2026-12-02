# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import struct
import unittest

from miku.core.url_signing import sign_dash_audio_hls_url, verify_dash_manifest_sig
from miku.dash.common import (
    _build_content_disposition,
    _mirror_expected_ms,
    _mirror_health,
    _mirror_latency,
    _note_mirror_bad,
    _note_mirror_ok,
    _order_urls_by_health,
)
from miku.dash.hls_audio import generate_audio_hls_playlist, parse_sidx_segments
from miku.media.transformers import format_description, render_reply_content


def _build_sidx_v0(timescale: int, first_offset: int, refs: list[tuple[int, int]]) -> bytes:
    body = bytearray()
    body.extend(struct.pack(">I", 0))
    body.extend(struct.pack(">II", 1, timescale))
    body.extend(struct.pack(">II", 0, first_offset))
    body.extend(struct.pack(">HH", 0, len(refs)))
    for size, dur in refs:
        body.extend(struct.pack(">III", size & 0x7FFFFFFF, dur, 0))
    box_size = 8 + len(body)
    return struct.pack(">I4s", box_size, b"sidx") + bytes(body)


def _build_sidx_v1(timescale: int, first_offset: int, refs: list[tuple[int, int]]) -> bytes:
    body = bytearray()
    body.extend(struct.pack(">I", 1 << 24))
    body.extend(struct.pack(">II", 1, timescale))
    body.extend(struct.pack(">QQ", 0, first_offset))
    body.extend(struct.pack(">HH", 0, len(refs)))
    for size, dur in refs:
        body.extend(struct.pack(">III", size & 0x7FFFFFFF, dur, 0))
    box_size = 8 + len(body)
    return struct.pack(">I4s", box_size, b"sidx") + bytes(body)


class TestHlsAudio(unittest.TestCase):
    def test_parse_sidx_v0_and_generate_playlist(self):
        prefix = b"\x00" * 100
        sidx = _build_sidx_v0(48000, 0, [(1000, 96000), (2000, 144000)])
        buf = prefix + sidx
        segments = parse_sidx_segments(buf, 100)
        self.assertIsNotNone(segments)
        assert segments is not None
        self.assertEqual(len(segments), 2)
        s0_start = 100 + len(sidx)
        self.assertEqual(segments[0], (s0_start, s0_start + 999, 2.0))
        self.assertEqual(segments[1], (s0_start + 1000, s0_start + 2999, 3.0))

        m3u8 = generate_audio_hls_playlist("/proxy/dash/track.m4s", 99, segments)
        self.assertIn("#EXT-X-VERSION:7", m3u8)
        self.assertIn("#EXT-X-TARGETDURATION:3", m3u8)
        self.assertIn('#EXT-X-MAP:URI="/proxy/dash/track.m4s",BYTERANGE="100@0"', m3u8)
        self.assertIn(f"#EXT-X-BYTERANGE:1000@{s0_start}", m3u8)
        self.assertIn("/proxy/dash/track.m4s?seg=0", m3u8)
        self.assertIn("/proxy/dash/track.m4s?seg=1", m3u8)
        self.assertIn("#EXT-X-ENDLIST", m3u8)

    def test_parse_sidx_v1(self):
        sidx = _build_sidx_v1(44100, 16, [(512, 44100)])
        segments = parse_sidx_segments(sidx, 0)
        self.assertIsNotNone(segments)
        assert segments is not None
        expected_start = len(sidx) + 16
        self.assertEqual(segments[0], (expected_start, expected_start + 511, 1.0))

    def test_sign_dash_audio_hls_url(self):
        signed = sign_dash_audio_hls_url("BV1xx411c7mD", 0)
        parts = signed.split("/")
        self.assertEqual(parts[1:4], ["video", "dash", "s"])
        self.assertEqual(parts[-1], "audio.m3u8")
        self.assertTrue(verify_dash_manifest_sig(parts[4], "BV1xx411c7mD", 0))


class TestFetchSidxBytes(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_sidx_bytes_reads_iter_chunks(self):
        from unittest.mock import AsyncMock, patch

        import miku.dash.hls_audio as hls_audio

        class FakeConn:
            async def iter_chunks(self):
                yield b"abc"
                yield b"def"

        fake_conn = FakeConn()
        with (
            patch.object(hls_audio, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(hls_audio, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(
                hls_audio,
                "_fetch_dash_track",
                AsyncMock(return_value=(fake_conn, {}, "https://upos-sz-mirroraliov.bilivideo.com/a.m4s", 6, None)),
            ),
            patch.object(hls_audio, "_quiet_close", AsyncMock()) as close_mock,
        ):
            data = await hls_audio._fetch_sidx_bytes(["https://upos-sz-mirroraliov.bilivideo.com/a.m4s"], 5, "test")
        self.assertEqual(data, b"abcdef")
        close_mock.assert_awaited_once_with(fake_conn)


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
        header = _build_content_disposition("BV1xx411c7mD", 0, 80, ext=".mp4", title="初音未來 演唱會")
        self.assertIn('filename="BV1xx411c7mD_0_p80.mp4"', header)
        self.assertIn("filename*=UTF-8''", header)
        self.assertNotIn("\r", header)
        self.assertNotIn("\n", header)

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
