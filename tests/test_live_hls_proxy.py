# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

from miku.app import app
from miku.core.url_signing import sign_live_hls_url, verify_live_hls_url
from miku.media.proxy import _rewrite_hls_playlist
from miku.media.stream import CdnProtocolError


class _FakeCdnConn:
    def __init__(self, chunks: list[bytes]):
        self._chunks = chunks
        self.closed = False

    async def iter_chunks(self):
        for c in self._chunks:
            yield c

    async def close(self):
        self.closed = True


class TestLiveHlsUrlSigning(unittest.TestCase):
    def test_sign_and_verify_roundtrip(self):
        target = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/123/index.m3u8?expires=999"
        signed = sign_live_hls_url(target)
        self.assertTrue(signed.startswith("/proxy/live_hls?"))
        qs = parse_qs(urlparse(signed).query)
        self.assertEqual(qs["u"][0], target)
        sig = qs["sig"][0]
        self.assertTrue(verify_live_hls_url(sig, target))
        self.assertFalse(verify_live_hls_url(sig, target + "&tampered=1"))
        self.assertFalse(verify_live_hls_url("bad-sig", target))
        self.assertFalse(verify_live_hls_url(sig, None))
        self.assertFalse(verify_live_hls_url(None, target))


class TestLiveHlsPlaylistRewrite(unittest.IsolatedAsyncioTestCase):
    async def test_rewrite_hls_playlist_rewrites_segments_and_uri_attrs(self):
        base = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8?token=abc"
        playlist = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:7\n"
            '#EXT-X-MAP:URI="h12345.m4s?sig=1"\n'
            '#EXT-X-KEY:METHOD=AES-128,URI="https://d1--ov-gotcha207.bilivideo.com/key.bin"\n'
            "#EXTINF:2.000,\n"
            "seg001.m4s?foo=bar\n"
            "#EXTINF:2.000,\n"
            "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg002.m4s\n"
            "#EXTINF:2.000,\n"
            "http://127.0.0.1/evil.m4s\n"
        )

        async def fake_safe(url: str) -> bool:
            return urlparse(url).hostname == "d1--ov-gotcha207.bilivideo.com"

        with patch("miku.media.proxy.is_safe_proxy_url", side_effect=fake_safe):
            rewritten = await _rewrite_hls_playlist(playlist, base)

        lines = rewritten.splitlines()
        self.assertEqual(lines[0], "#EXTM3U")
        self.assertIn("/proxy/live_hls?sig=", lines[2])
        self.assertIn("h12345.m4s", lines[2])
        self.assertIn("/proxy/live_hls?sig=", lines[3])
        self.assertIn("key.bin", lines[3])
        self.assertTrue(lines[5].startswith("/proxy/live_hls?sig="))
        self.assertTrue(lines[7].startswith("/proxy/live_hls?sig="))
        self.assertEqual(lines[9], "http://127.0.0.1/evil.m4s")

    async def test_rewrite_hls_playlist_deduplicates_single_host_dns_checks(self):
        base = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8?token=abc"
        lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:7",
            '#EXT-X-MAP:URI="init.m4s"',
            '#EXT-X-KEY:METHOD=AES-128,URI="HTTPS://D1--OV-GOTCHA207.BILIVIDEO.COM./key.bin"',
        ]
        for i in range(18):
            lines.append("#EXTINF:2.000,")
            lines.append(f"seg{i:03d}.m4s?seq={i}")
        playlist = "\n".join(lines) + "\n"

        checked_urls: list[str] = []

        async def fake_safe(url: str) -> bool:
            checked_urls.append(url)
            return True

        with patch("miku.media.proxy.is_safe_proxy_url", side_effect=fake_safe):
            first = await _rewrite_hls_playlist(playlist, base)
            second = await _rewrite_hls_playlist(playlist, base)

        self.assertEqual(len(checked_urls), 2)
        self.assertEqual(first, second)
        out_lines = first.splitlines()
        self.assertIn("/proxy/live_hls?sig=", out_lines[2])
        self.assertIn("/proxy/live_hls?sig=", out_lines[3])
        segment_lines = [ln for ln in out_lines if ln and not ln.startswith("#")]
        self.assertEqual(len(segment_lines), 18)
        self.assertTrue(all(ln.startswith("/proxy/live_hls?sig=") for ln in segment_lines))

    async def test_rewrite_hls_playlist_validates_multiple_hosts_concurrently_with_cap(self):
        base = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/master.m3u8"
        hosts = [f"d{i}--ov-gotcha207.bilivideo.com" for i in range(1, 7)]
        unsafe_host = hosts[-1]
        playlist = "\n".join(
            [
                "#EXTM3U",
                "",
                *(f"https://{h}/live-bvc/variant_{i}.m3u8" for i, h in enumerate(hosts)),
                f"https://{hosts[0]}/live-bvc/variant_dup.m3u8",
                "http://127.0.0.1/private.m3u8",
                "https://evil.example.com/blocked.m3u8",
                f"https://user:pass@{hosts[1]}/creds.m3u8",
                f"ftp://{hosts[2]}/badscheme.m3u8",
                '#EXT-X-MEDIA:TYPE=AUDIO,URI="https://evil.example.com/a.m3u8",URI="https://d2--ov-gotcha207.bilivideo.com/b.m3u8"',
            ]
        )

        checked_hosts: list[str] = []
        in_flight = 0
        max_in_flight = 0

        async def fake_safe(url: str) -> bool:
            nonlocal in_flight, max_in_flight
            host = urlparse(url).hostname
            checked_hosts.append(host)
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            try:
                await asyncio.sleep(0.02)
            finally:
                in_flight -= 1
            return host != unsafe_host

        with patch("miku.media.proxy.is_safe_proxy_url", side_effect=fake_safe):
            rewritten = await _rewrite_hls_playlist(playlist, base)

        self.assertEqual(checked_hosts, hosts)
        self.assertGreater(max_in_flight, 1)
        self.assertLessEqual(max_in_flight, 4)
        self.assertTrue(rewritten.endswith("\n"))

        out_lines = rewritten.splitlines()
        self.assertEqual(out_lines[0], "#EXTM3U")
        self.assertEqual(out_lines[1], "")
        for idx in range(2, 7):
            self.assertTrue(out_lines[idx].startswith("/proxy/live_hls?sig="))
        self.assertEqual(out_lines[7], f"https://{unsafe_host}/live-bvc/variant_5.m3u8")
        self.assertTrue(out_lines[8].startswith("/proxy/live_hls?sig="))
        self.assertEqual(out_lines[9], "http://127.0.0.1/private.m3u8")
        self.assertEqual(out_lines[10], "https://evil.example.com/blocked.m3u8")
        self.assertEqual(out_lines[11], f"https://user:pass@{hosts[1]}/creds.m3u8")
        self.assertEqual(out_lines[12], f"ftp://{hosts[2]}/badscheme.m3u8")
        self.assertIn('URI="https://evil.example.com/a.m3u8"', out_lines[13])
        self.assertIn('URI="/proxy/live_hls?sig=', out_lines[13])


class TestLiveHlsProxyRoutes(unittest.IsolatedAsyncioTestCase):
    async def test_proxy_live_hls_follows_redirect_and_rewrites_playlist(self):
        initial_url = "https://live.bilibili.com/xlive/play.m3u8?room=1"
        cdn_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8?expires=1795091193"
        playlist_body = b'#EXTM3U\n#EXT-X-MAP:URI="init.m4s"\n#EXTINF:1.0,\nseg1.m4s\n'

        conn1 = _FakeCdnConn([])
        rh1 = SimpleNamespace(status_code=302, headers={"location": cdn_url})

        conn2 = _FakeCdnConn([playlist_body])
        rh2 = SimpleNamespace(status_code=200, headers={"content-type": "application/vnd.apple.mpegurl"})

        client = app.test_client()
        with (
            patch("miku.media.proxy.appredis.get", new=AsyncMock(return_value=initial_url)),
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", new=AsyncMock(return_value=(conn1, rh1))),
            patch("miku.media.proxy._cdn_handshake", new=AsyncMock(return_value=(conn2, rh2))),
        ):
            resp = await client.get("/proxy/live/12345?format=hls")
            data = await resp.get_data(as_text=True)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Content-Type"), "application/vnd.apple.mpegurl")
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        self.assertTrue(conn1.closed)
        self.assertTrue(conn2.closed)
        self.assertIn("/proxy/live_hls?sig=", data)
        for line in data.splitlines():
            if line and not line.startswith("#"):
                self.assertTrue(line.startswith("/proxy/live_hls?sig="))

    async def test_proxy_live_hls_endpoint_rejects_bad_sig_and_unsafe_url(self):
        client = app.test_client()
        resp_bad = await client.get("/proxy/live_hls?sig=invalid&u=https://d1--ov-gotcha207.bilivideo.com/a.m4s")
        self.assertEqual(resp_bad.status_code, 403)

        signed = sign_live_hls_url("http://127.0.0.1/secret.m4s")
        with patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=False)):
            resp_unsafe = await client.get(signed)
        self.assertEqual(resp_unsafe.status_code, 403)

    async def test_proxy_live_hls_endpoint_streams_segment(self):
        seg_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.m4s"
        signed = sign_live_hls_url(seg_url)
        conn = _FakeCdnConn([b"\x00\x00\x00\x18ftyp", b"moofdata"])
        rh = SimpleNamespace(
            status_code=200,
            headers={"content-type": "application/octet-stream", "content-length": "16"},
        )

        client = app.test_client()
        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", new=AsyncMock(return_value=(conn, rh))),
        ):
            resp = await client.get(signed)
            body = await resp.get_data()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Content-Type"), "video/mp4")
        self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "*")
        self.assertEqual(body, b"\x00\x00\x00\x18ftypmoofdata")
        self.assertTrue(conn.closed)

    async def test_proxy_live_hls_endpoint_rotates_gotcha_route_on_failure(self):
        seg_url = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/525756/seg1.m4s?t=1"
        ov_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.m4s?t=1"
        signed = sign_live_hls_url(seg_url)
        good_conn = _FakeCdnConn([b"\x00\x00\x00\x18ftyp"])
        rh_200 = SimpleNamespace(
            status_code=200,
            headers={"content-type": "video/mp4", "content-length": "8"},
        )
        attempted = []

        async def fake_establish(url, headers, proxy_url):
            attempted.append(url)
            if url == ov_url:
                return good_conn, rh_200
            return None, None

        async def fake_handshake(url, headers, proxy_url, label=""):
            return await fake_establish(url, headers, proxy_url)

        client = app.test_client()
        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_establish),
            patch("miku.media.proxy._cdn_handshake", side_effect=fake_handshake),
        ):
            resp = await client.get(signed)
            body = await resp.get_data()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(body, b"\x00\x00\x00\x18ftyp")
        self.assertEqual(attempted[0], seg_url)
        self.assertIn(ov_url, attempted)
        self.assertTrue(good_conn.closed)

    async def test_proxy_live_hls_endpoint_ts_fallback_and_mid_body_cut_with_content_length(self):
        seg_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.ts"
        signed = sign_live_hls_url(seg_url)

        class _TruncatingConn:
            def __init__(self):
                self.closed = False

            async def iter_chunks(self):
                yield b"part1"
                raise CdnProtocolError("truncated")

            async def close(self):
                self.closed = True

        conn = _TruncatingConn()
        rh = SimpleNamespace(
            status_code=200,
            headers={"content-type": "application/octet-stream", "content-length": "100"},
        )

        client = app.test_client()
        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", new=AsyncMock(return_value=(conn, rh))),
        ):
            resp = await client.get(signed)
            body = await resp.get_data()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Content-Type"), "video/mp2t")
        self.assertEqual(body, b"part1")
        self.assertTrue(conn.closed)

    async def test_proxy_live_hls_endpoint_oversized_playlist_returns_502(self):
        playlist_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8"
        signed = sign_live_hls_url(playlist_url)
        conn = _FakeCdnConn([b"x" * (2 * 1024 * 1024 + 1)])
        rh = SimpleNamespace(
            status_code=200,
            headers={"content-type": "application/vnd.apple.mpegurl"},
        )

        client = app.test_client()
        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", new=AsyncMock(return_value=(conn, rh))),
        ):
            resp = await client.get(signed)

        self.assertEqual(resp.status_code, 502)
        self.assertTrue(conn.closed)

    async def test_proxy_live_hls_blocks_non_media_content_types(self):
        seg_url = "https://tenant.akamaized.net/live-bvc/525756/seg1.m4s"
        signed = sign_live_hls_url(seg_url)
        client = app.test_client()

        for status_code in (200, 404, 410):
            for bad_ct in (
                "text/html; charset=utf-8",
                "application/xhtml+xml",
                "image/svg+xml",
                "application/javascript",
            ):
                with self.subTest(status_code=status_code, bad_ct=bad_ct):
                    conn = _FakeCdnConn([b"<script>alert(1)</script>"])
                    rh = SimpleNamespace(
                        status_code=status_code,
                        headers={"content-type": bad_ct, "content-length": "25"},
                    )
                    with (
                        patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
                        patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
                        patch(
                            "miku.media.proxy._connect_hls_with_failover",
                            new=AsyncMock(return_value=(conn, rh, seg_url, None)),
                        ),
                    ):
                        resp = await client.get(signed)
                        await resp.get_data()

                    self.assertEqual(resp.status_code, status_code)
                    self.assertEqual(resp.headers.get("Content-Type"), "application/octet-stream")
                    self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertTrue(conn.closed)

    async def test_proxy_live_hls_preserves_allowlisted_media_types_and_infers_on_200_206(self):
        client = app.test_client()
        cases = [
            (
                "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.m4s",
                200,
                {"content-type": 'video/mp4; codecs="avc1"'},
                "video/mp4",
            ),
            (
                "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.ts",
                200,
                {"content-type": "video/mp2t"},
                "video/mp2t",
            ),
            (
                "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.ts",
                206,
                {},
                "video/mp2t",
            ),
            (
                "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.m4s",
                200,
                {"Content-Type": "VIDEO/MP4; charset=utf-8"},
                "video/mp4",
            ),
            (
                "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.m4s",
                404,
                {},
                "application/octet-stream",
            ),
        ]
        for seg_url, status_code, headers, expected_ct in cases:
            with self.subTest(seg_url=seg_url, status_code=status_code, headers=headers):
                signed = sign_live_hls_url(seg_url)
                conn = _FakeCdnConn([b"data"])
                rh = SimpleNamespace(status_code=status_code, headers=headers)
                with (
                    patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
                    patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
                    patch(
                        "miku.media.proxy._connect_hls_with_failover",
                        new=AsyncMock(return_value=(conn, rh, seg_url, None)),
                    ),
                ):
                    resp = await client.get(signed)
                    await resp.get_data()

                self.assertEqual(resp.status_code, status_code)
                self.assertEqual(resp.headers.get("Content-Type"), expected_ct)
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertTrue(conn.closed)

    async def test_proxy_video_blocks_non_media_content_types(self):
        vod_url = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.mp4?e=1"
        client = app.test_client()

        for status_code in (200, 404):
            for bad_ct in (
                "text/html; charset=utf-8",
                "application/xhtml+xml",
                "image/svg+xml",
                "application/javascript",
            ):
                with self.subTest(status_code=status_code, bad_ct=bad_ct):
                    conn = _FakeCdnConn([b"<script>alert(1)</script>"])
                    rh = SimpleNamespace(
                        status_code=status_code,
                        headers={"content-type": bad_ct, "content-length": "25"},
                    )
                    with (
                        patch("miku.media.proxy.appredis.get", new=AsyncMock(return_value=vod_url)),
                        patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
                        patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
                        patch("miku.media.proxy._establish_cdn_connection", new=AsyncMock(return_value=(conn, rh))),
                    ):
                        resp = await client.get("/proxy/video/BV1xx411c7mD_1_64")
                        await resp.get_data()

                    self.assertEqual(resp.status_code, status_code)
                    self.assertEqual(resp.headers.get("Content-Type"), "application/octet-stream")
                    self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertTrue(conn.closed)

    async def test_proxy_video_preserves_allowlisted_media_types_and_infers_on_200_206(self):
        client = app.test_client()
        cases = [
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.mp4?e=1",
                200,
                {"content-type": "video/mp4"},
                "video/mp4",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.m4s?e=1",
                200,
                {"content-type": "audio/mp4"},
                "audio/mp4",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.flv?e=1",
                200,
                {"content-type": "video/x-flv"},
                "video/x-flv",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.flv?e=1",
                206,
                {"content-type": "application/octet-stream"},
                "video/x-flv",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.mp4?e=1",
                200,
                {"Content-Type": "VIDEO/MP4; charset=utf-8"},
                "video/mp4",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.flac?e=1",
                200,
                {"content-type": "audio/flac"},
                "audio/flac",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.flac?e=1",
                200,
                {"content-type": "audio/x-flac"},
                "audio/x-flac",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.m4a?e=1",
                200,
                {"content-type": "audio/x-m4a"},
                "audio/x-m4a",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.m4a?e=1",
                200,
                {},
                "audio/mp4",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.m4a?e=1",
                206,
                {"content-type": "application/octet-stream"},
                "audio/mp4",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.flac?e=1",
                200,
                {},
                "audio/flac",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/audio.flac?e=1",
                206,
                {"content-type": "application/octet-stream"},
                "audio/flac",
            ),
            (
                "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.mp4?e=1",
                404,
                {},
                "application/octet-stream",
            ),
        ]
        for vod_url, status_code, headers, expected_ct in cases:
            with self.subTest(vod_url=vod_url, status_code=status_code, headers=headers):
                conn = _FakeCdnConn([b"data"])
                rh = SimpleNamespace(status_code=status_code, headers=headers)
                with (
                    patch("miku.media.proxy.appredis.get", new=AsyncMock(return_value=vod_url)),
                    patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
                    patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
                    patch("miku.media.proxy._establish_cdn_connection", new=AsyncMock(return_value=(conn, rh))),
                ):
                    resp = await client.get("/proxy/video/BV1xx411c7mD_1_64")
                    await resp.get_data()

                self.assertEqual(resp.status_code, status_code)
                self.assertEqual(resp.headers.get("Content-Type"), expected_ct)
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertTrue(conn.closed)
