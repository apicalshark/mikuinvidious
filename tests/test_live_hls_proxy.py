# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import socket
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

import miku.core.dns_cache as dns_cache
from fake_cdn import FakeCdnConnection
from miku.app import app
from miku.core.url_signing import sign_live_hls_url, verify_live_hls_url
from miku.media.proxy import _rewrite_hls_playlist
from miku.media.stream import CdnProtocolError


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
        # Disallowed segment and its paired #EXTINF tag must be stripped (fail-closed)
        self.assertEqual(len(lines), 8)
        self.assertNotIn("127.0.0.1", rewritten)
        self.assertNotIn("evil.m4s", rewritten)

    async def test_rewrite_hls_playlist_preserves_content_steering_reserved_and_rewrites_real_uris(self):
        base = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/master/url?token=abc"
        playlist = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:7\n"
            '#EXT-X-CONTENT-STEERING:SERVER-URI="reserved",PATHWAY-ID="0"\n'
            '#EXT-X-CONTENT-STEERING:SERVER-URI="https://d1--ov-gotcha207.bilivideo.com/steering.json",PATHWAY-ID="1"\n'
            '#EXT-X-MAP:URI="init.m4s"\n'
            "#EXTINF:2.000,\n"
            "seg001.m4s\n"
        )

        rewritten = await _rewrite_hls_playlist(playlist, base)
        lines = rewritten.splitlines()
        self.assertEqual(lines[2], '#EXT-X-CONTENT-STEERING:SERVER-URI="reserved",PATHWAY-ID="0"')
        self.assertIn('SERVER-URI="/proxy/live_hls?sig=', lines[3])
        self.assertIn("steering.json", lines[3])
        self.assertIn("/proxy/live_hls?sig=", lines[4])
        self.assertTrue(lines[6].startswith("/proxy/live_hls?sig="))

    async def test_rewrite_hls_playlist_never_leaks_allowlisted_upstream_urls_on_transient_dns_failure(self):
        base = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/master.m3u8"
        hosts = [f"d{i}--ov-gotcha207.bilivideo.com" for i in range(1, 7)]
        playlist = "\n".join(
            [
                "#EXTM3U",
                "",
                *(f"https://{h}/live-bvc/variant_{i}.m3u8" for i, h in enumerate(hosts)),
                f"https://{hosts[0]}/live-bvc/variant_dup.m3u8",
                "#EXT-X-STREAM-INF:BANDWIDTH=1000000",
                "http://127.0.0.1/private.m3u8",
                "#EXT-X-PROGRAM-DATE-TIME:2026-01-01T00:00:00Z",
                "#EXT-X-BYTERANGE:100@0",
                "#EXTINF:2.000,",
                "https://evil.example.com/blocked.m3u8",
                f"https://user:pass@{hosts[1]}/creds.m3u8",
                f"ftp://{hosts[2]}/badscheme.m3u8",
                "http://[::1/unparseable.m3u8",
                '#EXT-X-MEDIA:TYPE=AUDIO,URI="https://evil.example.com/a.m3u8",URI="https://d2--ov-gotcha207.bilivideo.com/b.m3u8"',
            ]
        )

        # Even if is_safe_proxy_url would transiently fail, allowlisted variant hosts
        # must still be rewritten through /proxy/live_hls (which runs _resolve_safe_proxy_ips
        # before dialing), while disallowed/unparseable entries and paired descriptors are stripped.
        with patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=False)):
            rewritten = await _rewrite_hls_playlist(playlist, base)

        self.assertTrue(rewritten.endswith("\n"))

        out_lines = rewritten.splitlines()
        self.assertEqual(out_lines[0], "#EXTM3U")
        self.assertEqual(out_lines[1], "")
        self.assertEqual(len(out_lines), 9)
        for idx in range(2, 9):
            self.assertTrue(out_lines[idx].startswith("/proxy/live_hls?sig="))
        for leaked in (
            "127.0.0.1",
            "evil.example.com",
            "user:pass",
            "ftp://",
            "unparseable",
            "#EXT-X-STREAM-INF:",
            "#EXT-X-PROGRAM-DATE-TIME:",
            "#EXT-X-BYTERANGE:",
            "#EXTINF:",
            "#EXT-X-MEDIA:",
        ):
            self.assertNotIn(leaked, rewritten)

    async def test_build_hls_playlist_response_returns_502_on_dropped_critical_tag_or_zero_entries(self):
        from miku.media.proxy import _build_hls_playlist_response

        base = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8"
        cases = (
            (
                "disallowed_ext_x_map",
                b'#EXTM3U\n#EXT-X-MAP:URI="https://evil.example.com/init.m4s"\n#EXTINF:2.0,\nseg001.m4s\n',
            ),
            (
                "disallowed_ext_x_key",
                b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="https://evil.example.com/key.bin"\n#EXTINF:2.0,\nseg001.m4s\n',
            ),
            (
                "zero_playable_entries",
                b"#EXTM3U\n#EXTINF:2.0,\nhttps://evil.example.com/seg001.m4s\n",
            ),
        )
        for label, body in cases:
            with self.subTest(case=label):
                conn = FakeCdnConnection(chunks=[body])
                resp = await _build_hls_playlist_response(conn, base)
                self.assertEqual(resp.status_code, 502)
                await asyncio.sleep(0)
                self.assertTrue(conn.closed)

    async def test_build_hls_playlist_response_allows_valid_parts_and_clean_endlist(self):
        from miku.media.proxy import _build_hls_playlist_response

        base = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8"
        valid_cases = (
            (
                "ll_hls_part_only",
                b'#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-PART:DURATION=0.5,URI="part001.m4s"\n',
            ),
            (
                "clean_endlist",
                b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXT-X-ENDLIST\n",
            ),
        )
        for label, body in valid_cases:
            with self.subTest(valid_case=label):
                conn = FakeCdnConnection(chunks=[body])
                resp = await _build_hls_playlist_response(conn, base)
                self.assertEqual(resp.status_code, 200)
                text = await resp.get_data(as_text=True)
                self.assertIn("#EXTM3U", text)
                if label == "ll_hls_part_only":
                    self.assertIn("/proxy/live_hls?sig=", text)

        rejected_cases = (
            (
                "disallowed_ext_x_part",
                b'#EXTM3U\n#EXT-X-PART:DURATION=0.5,URI="https://evil.example.com/part001.m4s"\n',
            ),
            (
                "empty_ext_x_part_uri",
                b'#EXTM3U\n#EXT-X-PART:DURATION=0.5,URI=""\n',
            ),
            (
                "endlist_with_stripped_segment",
                b"#EXTM3U\n#EXTINF:2.0,\nhttps://evil.example.com/seg001.m4s\n#EXT-X-ENDLIST\n",
            ),
            (
                "endlist_with_disallowed_map",
                b'#EXTM3U\n#EXT-X-MAP:URI="https://evil.example.com/init.m4s"\n#EXT-X-ENDLIST\n',
            ),
            (
                "endlist_without_extm3u",
                b"#EXT-X-ENDLIST\n",
            ),
            (
                "empty_extm3u_without_endlist",
                b"#EXTM3U\n#EXT-X-VERSION:3\n",
            ),
        )
        for label, body in rejected_cases:
            with self.subTest(rejected_case=label):
                conn = FakeCdnConnection(chunks=[body])
                resp = await _build_hls_playlist_response(conn, base)
                self.assertEqual(resp.status_code, 502)


class TestLiveHlsProxyRoutes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import miku.media.proxy as proxy
        import miku.services.cache as svc_cache

        svc_cache._breakers.clear()
        proxy._proxy_host_health.clear()

    async def asyncTearDown(self):
        import miku.media.proxy as proxy
        import miku.services.cache as svc_cache

        proxy._proxy_host_health.clear()
        svc_cache._breakers.clear()

    async def test_proxy_live_hls_follows_redirect_and_rewrites_playlist(self):
        initial_url = "https://live.bilibili.com/xlive/play.m3u8?room=1"
        cdn_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8?expires=1795091193"
        playlist_body = b'#EXTM3U\n#EXT-X-MAP:URI="init.m4s"\n#EXTINF:1.0,\nseg1.m4s\n'

        conn1 = FakeCdnConnection(chunks=[])
        rh1 = SimpleNamespace(status_code=302, headers={"location": cdn_url})

        conn2 = FakeCdnConnection(chunks=[playlist_body])
        rh2 = SimpleNamespace(status_code=200, headers={"content-type": "application/vnd.apple.mpegurl"})

        client = app.test_client()

        async def fake_mget(keys):
            return [initial_url if k == "miku_live_hls_12345" else None for k in keys]

        with (
            patch("miku.media.proxy.appredis.mget", side_effect=fake_mget),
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

    async def test_proxy_live_default_quality_suffix_succeeds_and_strips_range_headers(self):
        cdn_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8?expires=1795091193"
        playlist_body = b"#EXTM3U\n#EXTINF:1.0,\nseg1.m4s\n"
        captured_headers: dict[str, str] = {}

        async def fake_establish(url, headers, proxy_url):
            captured_headers.update(headers)
            return FakeCdnConnection(chunks=[playlist_body]), SimpleNamespace(
                status_code=200,
                headers={"content-type": "application/vnd.apple.mpegurl"},
            )

        async def fake_redis_mget(keys):
            return [cdn_url if cache_name == "miku_live_hls_12345" else None for cache_name in keys]

        client = app.test_client()
        with (
            patch("miku.media.proxy.appredis.mget", side_effect=fake_redis_mget),
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_establish),
        ):
            resp = await client.get(
                "/proxy/live/12345_default?format=hls",
                headers={
                    "Range": "bytes=0-100",
                    "If-Range": '"etag-1"',
                    "X-Playback-Session-Id": "sess-1",
                },
            )
            data = await resp.get_data(as_text=True)

            bad_resp = await client.get("/proxy/live/12345_invalid?format=hls")

        self.assertEqual(resp.status_code, 200)
        self.assertIn("/proxy/live_hls?sig=", data)
        self.assertNotIn("range", captured_headers)
        self.assertNotIn("if-range", captured_headers)
        self.assertNotIn("x-playback-session-id", captured_headers)
        self.assertEqual(bad_resp.status_code, 400)

    async def test_proxy_live_hls_upstream_400_rotates_backup_and_returns_502_if_all_400(self):
        seg_url = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/525756/seg1.m4s?t=1"
        ov_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg1.m4s?t=1"
        signed = sign_live_hls_url(seg_url)
        bad_conn = FakeCdnConnection(chunks=[b"bad request"])
        good_conn = FakeCdnConnection(chunks=[b"\x00\x00\x00\x18ftyp"])
        attempted: list[str] = []

        async def fake_400_then_200(url, headers, proxy_url, label=""):
            attempted.append(url)
            if url == ov_url:
                return good_conn, SimpleNamespace(
                    status_code=200,
                    headers={"content-type": "video/mp4", "content-length": "8"},
                )
            return bad_conn, SimpleNamespace(status_code=400, headers={})

        client = app.test_client()
        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_400_then_200),
            patch("miku.media.proxy._cdn_handshake", side_effect=fake_400_then_200),
        ):
            resp = await client.get(signed)
            body = await resp.get_data()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(body, b"\x00\x00\x00\x18ftyp")
        self.assertEqual(attempted[0], seg_url)
        self.assertIn(ov_url, attempted)
        self.assertTrue(bad_conn.closed)
        self.assertTrue(good_conn.closed)

        # If every candidate returns HTTP 400, return 502 instead of leaking 400.
        all_400_conns: list[FakeCdnConnection] = []

        async def fake_all_400(url, headers, proxy_url, label=""):
            c = FakeCdnConnection(chunks=[b"bad request"])
            all_400_conns.append(c)
            return c, SimpleNamespace(status_code=400, headers={})

        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_all_400),
            patch("miku.media.proxy._cdn_handshake", side_effect=fake_all_400),
        ):
            resp_502 = await client.get(signed)

        self.assertEqual(resp_502.status_code, 502)
        self.assertGreater(len(all_400_conns), 1)
        self.assertTrue(all(c.closed for c in all_400_conns))

    async def test_proxy_live_hls_strips_range_for_playlists_but_forwards_for_segments(self):
        playlist_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8"
        seg_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/hls/525756/seg1.m4s"
        client = app.test_client()

        playlist_headers: dict[str, str] = {}

        async def fake_playlist_connect(url, headers, proxy_url):
            playlist_headers.update(headers)
            return FakeCdnConnection(chunks=[b"#EXTM3U\n#EXTINF:1.0,\nseg1.m4s\n"]), SimpleNamespace(
                status_code=200,
                headers={"content-type": "application/vnd.apple.mpegurl"},
            )

        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_playlist_connect),
        ):
            resp_pl = await client.get(
                sign_live_hls_url(playlist_url),
                headers={"Range": "bytes=0-128", "If-Range": '"v1"', "X-Playback-Session-Id": "p1"},
            )
            pl_text = await resp_pl.get_data(as_text=True)

        self.assertEqual(resp_pl.status_code, 200)
        self.assertIn("/proxy/live_hls?sig=", pl_text)
        self.assertNotIn("range", playlist_headers)
        self.assertNotIn("if-range", playlist_headers)
        self.assertNotIn("x-playback-session-id", playlist_headers)

        seg_headers: dict[str, str] = {}

        async def fake_seg_connect(url, headers, proxy_url):
            seg_headers.update(headers)
            return FakeCdnConnection(chunks=[b"partial"]), SimpleNamespace(
                status_code=206,
                headers={"content-type": "video/mp4", "content-length": "7"},
            )

        with (
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_seg_connect),
        ):
            resp_seg = await client.get(
                sign_live_hls_url(seg_url),
                headers={"Range": "bytes=0-6", "If-Range": '"v2"', "X-Playback-Session-Id": "p2"},
            )
            await resp_seg.get_data()

        self.assertEqual(resp_seg.status_code, 206)
        self.assertEqual(seg_headers.get("range"), "bytes=0-6")
        self.assertEqual(seg_headers.get("if-range"), '"v2"')
        self.assertNotIn("x-playback-session-id", seg_headers)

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
        conn = FakeCdnConnection(chunks=[b"\x00\x00\x00\x18ftyp", b"moofdata"])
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
        good_conn = FakeCdnConnection(chunks=[b"\x00\x00\x00\x18ftyp"])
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

        conn = FakeCdnConnection(chunks=[b"part1", CdnProtocolError("truncated")])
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
        conn = FakeCdnConnection(chunks=[b"x" * (2 * 1024 * 1024 + 1)])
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
                    conn = FakeCdnConnection(chunks=[b"<script>alert(1)</script>"])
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
                conn = FakeCdnConnection(chunks=[b"data"])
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

        for status_code in (200, 416):
            for bad_ct in (
                "text/html; charset=utf-8",
                "application/xhtml+xml",
                "image/svg+xml",
                "application/javascript",
            ):
                with self.subTest(status_code=status_code, bad_ct=bad_ct):
                    conn = FakeCdnConnection(chunks=[b"<script>alert(1)</script>"])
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
                416,
                {},
                "application/octet-stream",
            ),
        ]
        from miku.dash.fetch import _durl_mem

        for vod_url, status_code, headers, expected_ct in cases:
            with self.subTest(vod_url=vod_url, status_code=status_code, headers=headers):
                _durl_mem.clear()
                conn = FakeCdnConnection(chunks=[b"data"])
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

    async def test_proxy_live_hls_reuses_keepalive_connection_across_requests(self):
        from miku.media.proxy import hls_keepalive_pool

        await hls_keepalive_pool.close_all()
        playlist_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8?t=1"
        seg_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg001.m4s?t=1"

        pl_body = b"#EXTM3U\n#EXTINF:1.0,\nseg001.m4s?t=1\n"
        seg_body = b"\x00\x00\x00\x18ftypmp42"
        pl_rh = SimpleNamespace(
            status_code=200,
            http_version="HTTP/1.1",
            headers={
                "content-type": "application/vnd.apple.mpegurl",
                "content-length": str(len(pl_body)),
            },
        )
        seg_rh = SimpleNamespace(
            status_code=200,
            http_version="HTTP/1.1",
            headers={
                "content-type": "video/mp4",
                "content-length": str(len(seg_body)),
            },
        )
        ka_conn = FakeCdnConnection(
            connected=True,
            chunks=[pl_body],
            next_responses=[(seg_rh, [seg_body])],
        )

        establish_calls: list[str] = []

        async def fake_establish(url, headers, proxy_url):
            establish_calls.append(url)
            return ka_conn, pl_rh

        client = app.test_client()
        try:
            with (
                patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
                patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
                patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_establish),
            ):
                resp1 = await client.get(sign_live_hls_url(playlist_url))
                pl_text = await resp1.get_data(as_text=True)

                resp2 = await client.get(sign_live_hls_url(seg_url))
                seg_bytes = await resp2.get_data()

            self.assertEqual(resp1.status_code, 200)
            self.assertIn("/proxy/live_hls?sig=", pl_text)
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(seg_bytes, seg_body)
            self.assertEqual(len(establish_calls), 1)
            self.assertEqual(ka_conn.next_paths, ["/live-bvc/525756/seg001.m4s?t=1"])
            self.assertFalse(ka_conn.closed)
        finally:
            await hls_keepalive_pool.close_all()
        self.assertTrue(ka_conn.closed)

    async def test_proxy_live_hls_stale_pooled_connection_falls_back_to_fresh_and_isolates_origins(self):
        from miku.media.proxy import hls_keepalive_pool

        await hls_keepalive_pool.close_all()
        host_a_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg2.m4s"
        host_b_url = "https://d2--ov-gotcha207.bilivideo.com/live-bvc/525756/seg2.m4s"

        stale_conn = FakeCdnConnection(connected=True, next_response=CdnProtocolError("peer closed idle socket"))
        fresh_conn = FakeCdnConnection(chunks=[b"fresh-seg"])
        other_host_conn = FakeCdnConnection(chunks=[b"other-host"])

        await hls_keepalive_pool.give(host_a_url, None, stale_conn)

        establish_urls: list[str] = []

        async def fake_establish(url, headers, proxy_url):
            establish_urls.append(url)
            if url == host_b_url:
                return other_host_conn, SimpleNamespace(
                    status_code=200,
                    http_version="HTTP/1.1",
                    headers={"content-type": "video/mp4", "content-length": "10", "connection": "close"},
                )
            return fresh_conn, SimpleNamespace(
                status_code=200,
                http_version="HTTP/1.1",
                headers={"content-type": "video/mp4", "content-length": "9", "connection": "close"},
            )

        client = app.test_client()
        try:
            with (
                patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
                patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
                patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_establish),
            ):
                # Request to host B must NOT touch host A's pooled socket
                resp_b = await client.get(sign_live_hls_url(host_b_url))
                body_b = await resp_b.get_data()
                self.assertEqual(resp_b.status_code, 200)
                self.assertEqual(body_b, b"other-host")
                self.assertFalse(stale_conn.closed)

                # Request to host A tries stale_conn, closes it on error, and transparently dials fresh_conn
                resp_a = await client.get(sign_live_hls_url(host_a_url))
                body_a = await resp_a.get_data()
                self.assertEqual(resp_a.status_code, 200)
                self.assertEqual(body_a, b"fresh-seg")
                self.assertTrue(stale_conn.closed)
                self.assertTrue(fresh_conn.closed)
                self.assertEqual(establish_urls, [host_b_url, host_a_url])
        finally:
            await hls_keepalive_pool.close_all()

    async def test_hls_conn_is_live_rejects_eof_reader_and_never_banks_in_pool(self):
        import asyncio

        from miku.media.proxy import (
            _build_streaming_proxy_response,
            hls_keepalive_pool,
        )
        from miku.media.stream import cdn_conn_is_live

        await hls_keepalive_pool.close_all()
        seg_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg-eof.m4s"

        class _MockWriter:
            def __init__(self, closing: bool = False):
                self._closing = closing

            def is_closing(self) -> bool:
                return self._closing

        class _MockReader:
            def __init__(self, eof: bool = False):
                self._eof = eof

            def at_eof(self) -> bool:
                return self._eof

        eof_conn = FakeCdnConnection(connected=True, writer=_MockWriter(closing=False), reader=_MockReader(eof=True))
        live_conn = FakeCdnConnection(connected=True, writer=_MockWriter(closing=False), reader=_MockReader(eof=False))

        self.assertFalse(cdn_conn_is_live(eof_conn))
        self.assertTrue(cdn_conn_is_live(live_conn))

        try:
            # Half-closed (at_eof() == True) socket must be closed and never banked
            await hls_keepalive_pool.give(seg_url, None, eof_conn)
            await asyncio.sleep(0)
            self.assertTrue(eof_conn.closed)
            self.assertIsNone(await hls_keepalive_pool.take(seg_url, None))

            # A socket that transitions to EOF while idle in the pool must be rejected and closed on take()
            await hls_keepalive_pool.give(seg_url, None, live_conn)
            self.assertFalse(live_conn.closed)
            live_conn._reader._eof = True
            self.assertFalse(cdn_conn_is_live(live_conn))
            self.assertIsNone(await hls_keepalive_pool.take(seg_url, None))
            await asyncio.sleep(0)
            self.assertTrue(live_conn.closed)
        finally:
            await hls_keepalive_pool.close_all()

        # _build_streaming_proxy_response must still release its slot if CancelledError fires in give()
        released = False

        class _Slot:
            def release(self):
                nonlocal released
                released = True

        class _CancellingPool:
            async def give(self, url, proxy_url, conn):
                raise asyncio.CancelledError

        resp_headers = SimpleNamespace(
            status_code=200,
            http_version="HTTP/1.1",
            headers={"content-type": "video/mp4", "content-length": "5"},
        )
        proxy_resp = _build_streaming_proxy_response(
            FakeCdnConnection(
                connected=True,
                writer=_MockWriter(closing=False),
                reader=_MockReader(eof=False),
                chunks=[b"chunk"],
                next_response=None,
            ),
            resp_headers,
            _Slot(),
            allowed_headers=frozenset({"content-length"}),
            reuse_pool=_CancellingPool(),
            reuse_url=seg_url,
            reuse_proxy_url=None,
        )
        with self.assertRaises(asyncio.CancelledError):
            async for _ in proxy_resp.response:
                pass
        self.assertTrue(released)

    async def test_cdn_connection_iter_chunks_bodiless_statuses_return_immediately(self):
        import asyncio

        from miku.media.stream import CdnConnection, CdnResponse

        for status_code in (100, 103, 204, 304):
            with self.subTest(status_code=status_code):
                conn = CdnConnection("https://example.bilivideo.com/v.mp4", read_timeout=30.0)
                conn._reader = asyncio.StreamReader()  # Never fed EOF -> would hang 30s if read
                resp = CdnResponse()
                resp.status_code = status_code
                resp.http_version = "HTTP/1.1"
                resp.headers = {}
                conn._response = resp
                chunks = []
                async with asyncio.timeout(0.5):
                    async for chunk in conn.iter_chunks():
                        chunks.append(chunk)
                self.assertEqual(chunks, [])

    async def test_cdn_connection_chunked_trailer_premature_eof_raises_protocol_error(self):
        import asyncio

        from miku.media.stream import CdnConnection, CdnProtocolError, CdnResponse

        conn = CdnConnection("https://example.bilivideo.com/v.ts", read_timeout=2.0)
        reader = asyncio.StreamReader()
        reader.feed_data(b"5\r\nhello\r\n0\r\n")
        reader.feed_eof()  # EOF before terminating CRLF of trailers
        conn._reader = reader
        resp = CdnResponse()
        resp.status_code = 200
        resp.http_version = "HTTP/1.1"
        resp.headers = {"transfer-encoding": "chunked"}
        conn._response = resp
        seen = []
        with self.assertRaises(CdnProtocolError):
            async for chunk in conn.iter_chunks():
                seen.append(chunk)
        self.assertEqual(seen, [b"hello"])

    def test_schedule_discarded_conn_close_closes_private_writer_on_closed_loop(self):
        from unittest.mock import MagicMock

        from miku.media.stream import schedule_discarded_conn_close

        closed_loop = MagicMock()
        closed_loop.is_closed.return_value = True
        writer = MagicMock()
        conn = SimpleNamespace(_writer=writer)
        schedule_discarded_conn_close(closed_loop, conn)
        writer.close.assert_called_once()

    async def test_hls_conn_is_live_rejects_buffered_bytes_and_pooled_408_retries_fresh(self):
        import asyncio

        from miku.media.proxy import _connect_hls_with_failover, hls_keepalive_pool
        from miku.media.stream import cdn_conn_is_live

        await hls_keepalive_pool.close_all()
        reader_with_bytes = asyncio.StreamReader()
        reader_with_bytes.feed_data(b"HTTP/1.1 408 Request Timeout\r\n\r\n")
        dirty_conn = SimpleNamespace(_connected=True, _writer=None, _reader=reader_with_bytes)
        self.assertFalse(cdn_conn_is_live(dirty_conn))

        primary_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg-408.m4s"
        backup_url = "https://d1--ov-gotcha208.bilivideo.com/live-bvc/525756/seg-408.m4s"

        fresh_conn = SimpleNamespace(closed=False)
        fresh_rh = SimpleNamespace(status_code=200, http_version="HTTP/1.1", headers={"content-length": "4"})
        establish_urls = []

        async def fake_establish(url, headers, proxy_url):
            establish_urls.append(url)
            return fresh_conn, fresh_rh

        pooled_408 = FakeCdnConnection(
            connected=True,
            reader=asyncio.StreamReader(),
            next_response=SimpleNamespace(status_code=408, http_version="HTTP/1.1", headers={}),
        )
        try:
            await hls_keepalive_pool.give(primary_url, None, pooled_408)
            with patch("miku.media.proxy._establish_cdn_connection", side_effect=fake_establish):
                conn, rh, final_url, err = await _connect_hls_with_failover(
                    primary_url, [backup_url], {}, None, use_pool=True
                )
            self.assertIsNone(err)
            self.assertIs(conn, fresh_conn)
            self.assertEqual(rh.status_code, 200)
            self.assertEqual(final_url, primary_url)
            await asyncio.sleep(0)
            self.assertTrue(pooled_408.closed)
            self.assertEqual(establish_urls, [primary_url])
        finally:
            await hls_keepalive_pool.close_all()

    async def test_hls_keepalive_pool_closes_remaining_sockets_on_cancellation(self):
        import asyncio
        import time

        from miku.media.stream import CdnKeepAlivePool, origin_pool_key

        pool = CdnKeepAlivePool(key_fn=origin_pool_key, max_per_key=4, max_total=8, ttl=0.05)
        url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg-cancel.m4s"
        first_close_started = asyncio.Event()
        release_first_close = asyncio.Event()

        async def slow_close(conn):
            if conn.close_calls == 1:
                first_close_started.set()
                await release_first_close.wait()

        c1 = FakeCdnConnection(connected=True, on_close=slow_close)
        c2 = FakeCdnConnection(connected=True)
        c3 = FakeCdnConnection(connected=True)

        await pool.give(url, None, c1)
        await pool.give(url, None, c2)
        await pool.give(url, None, c3)
        # Mark c1 and c2 dead so take() offloads them to background closes while returning c3 immediately
        c1._connected = False
        c2._connected = False
        lp = pool._get_loop_pool(create=False)
        origin = next(iter(lp.entries))
        lp.entries[origin] = [(time.monotonic(), c3), (0.0, c2), (0.0, c1)]

        chosen = await asyncio.wait_for(pool.take(url, None), timeout=0.1)
        self.assertIs(chosen, c3)
        await first_close_started.wait()
        release_first_close.set()
        await asyncio.sleep(0.05)

        self.assertGreaterEqual(c1.close_calls, 1)
        self.assertGreaterEqual(c2.close_calls, 1)
        await chosen.close()
        await pool.close_all()

    async def test_hls_playlist_rewrite_exception_does_not_close_already_pooled_socket(self):
        from miku.media.proxy import _build_hls_playlist_response, hls_keepalive_pool

        await hls_keepalive_pool.close_all()
        target_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8"

        conn = FakeCdnConnection(
            connected=True,
            chunks=[b"#EXTM3U\n#EXTINF:2.0,\nseg1.m4s\n"],
            next_response=None,
        )
        resp_headers = SimpleNamespace(
            status_code=200,
            http_version="HTTP/1.1",
            headers={"content-type": "application/vnd.apple.mpegurl", "content-length": "30"},
        )
        try:
            with patch("miku.media.proxy._rewrite_hls_playlist", side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    await _build_hls_playlist_response(
                        conn,
                        target_url,
                        resp_headers=resp_headers,
                        proxy_url=None,
                        reuse_pool=hls_keepalive_pool,
                    )
            # Socket was pooled cleanly after reading, and NOT closed afterwards
            self.assertFalse(conn.closed)
            taken = await hls_keepalive_pool.take(target_url, None)
            self.assertIs(taken, conn)
        finally:
            await hls_keepalive_pool.close_all()

    async def test_proxy_main_forwards_proxy_url_to_build_hls_playlist_response(self):
        import miku.media.proxy as proxy

        hls_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/index.m3u8"
        conn = FakeCdnConnection(chunks=[b"#EXTM3U\n#EXTINF:2.0,\nseg1.m4s\n"])
        rh = SimpleNamespace(
            status_code=200,
            headers={"content-type": "application/vnd.apple.mpegurl"},
        )
        captured_kwargs = {}

        async def fake_build_hls(c, u, **kwargs):
            captured_kwargs.update(kwargs)
            await c.close()
            from quart import Response

            return Response("#EXTM3U\n", status=200, content_type="application/vnd.apple.mpegurl")

        async def fake_redis_mget(keys):
            return [hls_url.encode() if cache_name == "miku_live_hls_525756_10000" else None for cache_name in keys]

        try:
            with (
                patch.object(proxy.Network, "get_media_proxy", return_value="socks5h://127.0.0.1:1080"),
                patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
                patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
                patch.object(proxy.appredis, "mget", side_effect=fake_redis_mget),
                patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(conn, rh))),
                patch.object(proxy, "_build_hls_playlist_response", side_effect=fake_build_hls),
            ):
                async with app.test_request_context(
                    "/proxy/live/525756_10000?format=hls", headers={"X-Real-IP": "10.9.9.2"}
                ):
                    resp = await proxy.proxy_main("live/525756_10000")
                    self.assertEqual(resp.status_code, 200)
            self.assertEqual(captured_kwargs.get("proxy_url"), "socks5h://127.0.0.1:1080")
        finally:
            proxy.direct_stream_slots.reset()


class TestLiveHlsDnsCache(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import miku.media.proxy as proxy

        dns_cache.clear_cache()
        proxy._proxy_host_health.clear()
        await proxy.hls_keepalive_pool.close_all()
        proxy.direct_stream_slots.reset()

    async def asyncTearDown(self):
        import miku.media.proxy as proxy

        dns_cache.clear_cache()
        proxy._proxy_host_health.clear()
        await proxy.hls_keepalive_pool.close_all()
        proxy.direct_stream_slots.reset()

    async def test_proxy_live_hls_caches_dns_within_ttl_pins_ips_and_keeps_default_uncached(self):
        import miku.media.proxy as proxy

        host = "d1--ov-gotcha207.bilivideo.com"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        seen_pins: list[tuple[str, ...] | None] = []

        async def fake_establish(url, headers, proxy_url):
            seen_pins.append(dns_cache.get_pinned_ips(host))
            return FakeCdnConnection(chunks=[b"segdata"]), SimpleNamespace(
                status_code=200,
                http_version="HTTP/1.1",
                headers={"content-type": "video/mp4", "content-length": "7", "connection": "close"},
            )

        client = app.test_client()
        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info) as mock_gai,
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
        ):
            for idx in range(5):
                signed = sign_live_hls_url(f"https://{host}/live-bvc/525756/seg{idx}.m4s")
                resp = await client.get(signed)
                self.assertEqual(resp.status_code, 200)
                await resp.get_data()

            self.assertEqual(mock_gai.call_count, 1)
            self.assertEqual(seen_pins, [("93.184.216.34",)] * 5)

            ok1, resolved_host1, resolved_ips1 = await proxy._resolve_safe_proxy_ips(f"https://{host}/vod.mp4")
            ok2, resolved_host2, resolved_ips2 = await proxy._resolve_safe_proxy_ips(f"https://{host}/vod2.mp4")
            self.assertTrue(ok1 and ok2)
            self.assertEqual(resolved_host1, host)
            self.assertEqual(resolved_host2, host)
            self.assertEqual(resolved_ips1, ("93.184.216.34",))
            self.assertEqual(resolved_ips2, ("93.184.216.34",))
            self.assertEqual(mock_gai.call_count, 3)

    async def test_proxy_live_hls_concurrent_cold_requests_coalesce_via_singleflight(self):
        import miku.media.proxy as proxy

        host = "d2--ov-gotcha207.bilivideo.com"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        started = threading.Event()
        release = threading.Event()
        gai_calls = 0

        def blocking_gai(target_host, *args, **kwargs):
            nonlocal gai_calls
            gai_calls += 1
            started.set()
            release.wait(timeout=2.0)
            return public_info

        async def fake_establish(url, headers, proxy_url):
            return FakeCdnConnection(chunks=[b"segdata"]), SimpleNamespace(
                status_code=200,
                http_version="HTTP/1.1",
                headers={"content-type": "video/mp4", "content-length": "7", "connection": "close"},
            )

        client = app.test_client()
        urls = [sign_live_hls_url(f"https://{host}/live-bvc/525756/c{i}.m4s") for i in range(4)]

        with (
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=blocking_gai),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
        ):
            tasks = [asyncio.create_task(client.get(u)) for u in urls]
            await asyncio.to_thread(started.wait, 2.0)
            await asyncio.sleep(0.05)
            release.set()
            resps = await asyncio.gather(*tasks)
            for resp in resps:
                self.assertEqual(resp.status_code, 200)
                await resp.get_data()

        self.assertEqual(gai_calls, 1)

    async def test_follow_hls_redirects_reuses_dns_cache_pins_ips_and_blocks_unsafe_targets(self):
        import miku.media.proxy as proxy

        redir_host = "d3--ov-gotcha207.bilivideo.com"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        private_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        seen_pins: list[tuple[str, ...] | None] = []

        def fake_gai(target_host, *args, **kwargs):
            if target_host == redir_host:
                return public_info
            return private_info

        async def fake_handshake(url, headers, proxy_url, label=""):
            seen_pins.append(dns_cache.get_pinned_ips(redir_host))
            return FakeCdnConnection(chunks=[b"ok"]), SimpleNamespace(status_code=200, headers={})

        with (
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=fake_gai) as mock_gai,
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy, "_cdn_handshake", side_effect=fake_handshake),
        ):
            for idx in range(3):
                conn = FakeCdnConnection(chunks=[])
                rh = SimpleNamespace(
                    status_code=302,
                    headers={"location": f"https://{redir_host}/live-bvc/525756/seg{idx}.m4s"},
                )
                out_conn, out_rh, final_url, err = await proxy._follow_hls_redirects(
                    conn, rh, "https://live.bilibili.com/xlive/play.m3u8", {}, None
                )
                self.assertIsNone(err)
                self.assertIsNotNone(out_conn)
                self.assertEqual(out_rh.status_code, 200)
                self.assertEqual(urlparse(final_url).hostname, redir_host)
                await out_conn.close()

            self.assertEqual(mock_gai.call_count, 1)
            self.assertEqual(seen_pins, [("93.184.216.34",)] * 3)

            for bad_loc in (
                "https://evil.example.com/seg.m4s",
                "http://127.0.0.1/seg.m4s",
                "https://d4--ov-gotcha207.bilivideo.com/private.m4s",
            ):
                bad_conn = FakeCdnConnection(chunks=[])
                bad_rh = SimpleNamespace(status_code=302, headers={"location": bad_loc})
                out_conn, _, _, err = await proxy._follow_hls_redirects(
                    bad_conn, bad_rh, "https://live.bilibili.com/xlive/play.m3u8", {}, None
                )
                self.assertIsNone(out_conn)
                self.assertIsNotNone(err)
                self.assertEqual(err.status_code, 403)

    async def test_connect_hls_with_failover_reuses_dns_cache_pins_ips_and_skips_private_backup(self):
        import miku.media.proxy as proxy

        primary_url = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/525756/seg.m4s"
        private_bak = "https://d1--cn-gotcha208.bilivideo.com/live-bvc/525756/seg.m4s"
        disallowed_bak = "https://evil.example.com/live-bvc/525756/seg.m4s"
        good_bak_host = "d1--ov-gotcha207.bilivideo.com"
        good_bak = f"https://{good_bak_host}/live-bvc/525756/seg.m4s"

        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        private_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 0))]
        gai_hosts: list[str] = []
        seen_pins: list[tuple[str, ...] | None] = []
        attempted_backups: list[str] = []

        def fake_gai(target_host, *args, **kwargs):
            gai_hosts.append(target_host)
            if target_host == good_bak_host:
                return public_info
            return private_info

        async def fake_handshake(url, headers, proxy_url, label=""):
            attempted_backups.append(url)
            seen_pins.append(dns_cache.get_pinned_ips(good_bak_host))
            return FakeCdnConnection(chunks=[b"ok"]), SimpleNamespace(status_code=200, headers={})

        with (
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=fake_gai),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(None, None))),
            patch.object(proxy, "_cdn_handshake", side_effect=fake_handshake),
        ):
            for _ in range(3):
                conn, rh, final_url, err = await proxy._connect_hls_with_failover(
                    primary_url,
                    [disallowed_bak, private_bak, good_bak],
                    {},
                    None,
                    use_pool=False,
                )
                self.assertIsNone(err)
                self.assertIsNotNone(conn)
                self.assertEqual(rh.status_code, 200)
                self.assertEqual(final_url, good_bak)
                await conn.close()

        self.assertEqual(gai_hosts.count(good_bak_host), 1)
        self.assertEqual(attempted_backups, [good_bak] * 3)
        self.assertEqual(seen_pins, [("93.184.216.34",)] * 3)

    async def test_proxy_live_hls_rejects_unsafe_target_before_slots_and_respects_media_proxy(self):
        import miku.media.proxy as proxy

        private_host = "d5--ov-gotcha207.bilivideo.com"
        private_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        client = app.test_client()

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=private_info),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.direct_stream_slots, "try_acquire") as mock_slot,
            patch.object(proxy.hls_keepalive_pool, "take", AsyncMock()) as mock_pool_take,
        ):
            resp = await client.get(sign_live_hls_url(f"https://{private_host}/live-bvc/1/seg.m4s"))
            self.assertEqual(resp.status_code, 403)
            mock_slot.assert_not_called()
            mock_pool_take.assert_not_awaited()

        dns_cache.clear_cache()
        allowed_url = "https://d6--ov-gotcha207.bilivideo.com/live-bvc/1/seg.m4s"
        with (
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=AssertionError("local DNS leaked")),
            patch.object(proxy.Network, "get_media_proxy", return_value="socks5h://127.0.0.1:1080"),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(
                proxy,
                "_establish_cdn_connection",
                AsyncMock(
                    return_value=(
                        FakeCdnConnection(chunks=[b"ok"]),
                        SimpleNamespace(status_code=200, headers={"content-type": "video/mp4", "content-length": "2"}),
                    )
                ),
            ),
        ):
            ok_resp = await client.get(sign_live_hls_url(allowed_url))
            self.assertEqual(ok_resp.status_code, 200)
            await ok_resp.get_data()

            bad_resp = await client.get(sign_live_hls_url("https://evil.example.com/seg.m4s"))
            self.assertEqual(bad_resp.status_code, 403)

    async def test_proxy_live_hls_ttl_expiry_and_swr_rebind_to_private_ip_returns_403(self):
        import miku.media.proxy as proxy

        swr_host = "d7--ov-gotcha207.bilivideo.com"
        expired_host = "d8--ov-gotcha207.bilivideo.com"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        private_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        clock = [1000.0]
        host_calls: dict[str, int] = {}

        def rebinding_gai(target_host, *args, **kwargs):
            count = host_calls.get(target_host, 0) + 1
            host_calls[target_host] = count
            return public_info if count == 1 else private_info

        async def fake_establish(url, headers, proxy_url):
            return FakeCdnConnection(chunks=[b"segdata"]), SimpleNamespace(
                status_code=200,
                http_version="HTTP/1.1",
                headers={"content-type": "video/mp4", "content-length": "7", "connection": "close"},
            )

        client = app.test_client()
        with (
            patch.object(dns_cache.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=rebinding_gai),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
        ):
            r1 = await client.get(sign_live_hls_url(f"https://{swr_host}/live-bvc/1/seg1.m4s"))
            self.assertEqual(r1.status_code, 200)
            await r1.get_data()

            clock[0] += dns_cache.DNS_CACHE_TTL + 1.0
            r2 = await client.get(sign_live_hls_url(f"https://{swr_host}/live-bvc/1/seg2.m4s"))
            self.assertEqual(r2.status_code, 200)
            await r2.get_data()

            refresh_task = dns_cache._refreshing.get(swr_host)
            if refresh_task is not None:
                await refresh_task

            with patch.object(proxy.direct_stream_slots, "try_acquire") as mock_slot:
                r3 = await client.get(sign_live_hls_url(f"https://{swr_host}/live-bvc/1/seg3.m4s"))
                self.assertEqual(r3.status_code, 403)
                mock_slot.assert_not_called()

            e1 = await client.get(sign_live_hls_url(f"https://{expired_host}/live-bvc/1/seg1.m4s"))
            self.assertEqual(e1.status_code, 200)
            await e1.get_data()

            clock[0] += dns_cache.DNS_CACHE_TTL + dns_cache.DNS_STALE_GRACE + 1.0
            with patch.object(proxy.direct_stream_slots, "try_acquire") as mock_slot:
                e2 = await client.get(sign_live_hls_url(f"https://{expired_host}/live-bvc/1/seg2.m4s"))
                self.assertEqual(e2.status_code, 403)
                mock_slot.assert_not_called()

        self.assertEqual(host_calls[swr_host], 2)
        self.assertEqual(host_calls[expired_host], 2)

    async def test_proxy_live_hls_honors_patched_is_safe_proxy_url_and_recovers_from_gaierror(self):
        import miku.media.proxy as proxy

        host = "d9--ov-gotcha207.bilivideo.com"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        client = app.test_client()

        with (
            patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=False)) as mock_safe,
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=AssertionError("should not resolve")),
        ):
            resp = await client.get(sign_live_hls_url(f"https://{host}/live-bvc/1/seg.m4s"))
            self.assertEqual(resp.status_code, 403)
            mock_safe.assert_awaited_once()

        calls = 0

        def flaky_gai(target_host, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise socket.gaierror("temporary failure in name resolution")
            return public_info

        async def fake_establish(url, headers, proxy_url):
            return FakeCdnConnection(chunks=[b"ok"]), SimpleNamespace(
                status_code=200,
                http_version="HTTP/1.1",
                headers={"content-type": "video/mp4", "content-length": "2", "connection": "close"},
            )

        with (
            patch.object(dns_cache.socket, "getaddrinfo", side_effect=flaky_gai),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
        ):
            r_fail = await client.get(sign_live_hls_url(f"https://{host}/live-bvc/1/seg1.m4s"))
            self.assertEqual(r_fail.status_code, 403)

            r_ok1 = await client.get(sign_live_hls_url(f"https://{host}/live-bvc/1/seg2.m4s"))
            self.assertEqual(r_ok1.status_code, 200)
            await r_ok1.get_data()

            r_ok2 = await client.get(sign_live_hls_url(f"https://{host}/live-bvc/1/seg3.m4s"))
            self.assertEqual(r_ok2.status_code, 200)
            await r_ok2.get_data()

        self.assertEqual(calls, 2)

    async def test_connect_hls_with_failover_returns_403_on_unsafe_backup_redirect(self):
        import miku.media.proxy as proxy

        primary_url = "https://d1--cn-gotcha207.bilivideo.com/live-bvc/525756/seg.m4s"
        redir_bak = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg.m4s"
        later_bak = "https://d2--ov-gotcha207.bilivideo.com/live-bvc/525756/seg.m4s"
        public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        attempted: list[str] = []

        async def fake_handshake(url, headers, proxy_url, label=""):
            attempted.append(url)
            return FakeCdnConnection(chunks=[]), SimpleNamespace(
                status_code=302,
                headers={"location": "https://evil.example.com/seg.m4s"},
            )

        with (
            patch.object(dns_cache.socket, "getaddrinfo", return_value=public_info),
            patch.object(proxy.Network, "get_media_proxy", return_value=None),
            patch.object(proxy, "_establish_cdn_connection", AsyncMock(return_value=(None, None))),
            patch.object(proxy, "_cdn_handshake", side_effect=fake_handshake),
        ):
            conn, rh, _, err = await proxy._connect_hls_with_failover(
                primary_url,
                [redir_bak, later_bak],
                {},
                None,
                use_pool=False,
            )

        self.assertIsNone(conn)
        self.assertIsNone(rh)
        self.assertIsNotNone(err)
        self.assertEqual(err.status_code, 403)
        self.assertEqual(attempted, [redir_bak])

    async def test_hls_pool_and_proxy_live_hls_close_conn_on_cancel(self):
        import miku.media.proxy as proxy

        # 1. _pooled_cdn_handshake closes pooled conn on CancelledError
        pooled_conn = MagicMock()
        pooled_conn.next_request = AsyncMock(side_effect=asyncio.CancelledError())
        pooled_conn.close = AsyncMock()
        with patch.object(proxy.hls_keepalive_pool, "take", AsyncMock(return_value=pooled_conn)):
            with self.assertRaises(asyncio.CancelledError):
                await proxy._pooled_cdn_handshake(
                    "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg.m4s",
                    {},
                    None,
                    "test",
                    pool=proxy.hls_keepalive_pool,
                    accept_status=lambda code: not proxy._is_hls_retryable_status(code),
                    use_pool=True,
                )
        pooled_conn.close.assert_awaited_once()

        # 2. proxy_live_hls closes unhanded conn and releases slot on CancelledError
        seg_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg.m4s"
        signed = sign_live_hls_url(seg_url)
        conn = FakeCdnConnection(chunks=[b"data"])
        rh = SimpleNamespace(status_code=200, headers={"content-type": "video/mp4"})
        with (
            patch.object(proxy, "_resolve_safe_proxy_ips", AsyncMock(return_value=(True, "host", ["93.184.216.34"]))),
            patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
            patch.object(proxy, "_connect_hls_with_failover", AsyncMock(return_value=(conn, rh, seg_url, None))),
            patch.object(proxy, "_is_hls_playlist_response", side_effect=asyncio.CancelledError()),
        ):
            async with app.test_request_context(signed, headers={"X-Real-IP": "10.2.0.10"}):
                with self.assertRaises(asyncio.CancelledError):
                    await proxy.proxy_live_hls()

        await asyncio.sleep(0)
        self.assertTrue(conn.closed)
        self.assertEqual(proxy.direct_stream_slots.active_by_ip, {})

    async def test_hls_playlist_and_pool_eviction_offload_slow_close_to_background(self):
        from miku.media.proxy import _build_hls_playlist_response
        from miku.media.stream import CdnKeepAlivePool, origin_pool_key

        release = asyncio.Event()
        close_started = asyncio.Event()

        async def slow_close(_conn):
            close_started.set()
            await release.wait()

        # 1. _build_hls_playlist_response returns immediately even when conn.close() blocks
        bad_playlist_conn = FakeCdnConnection(
            connected=True,
            chunks=[b"#EXTM3U\n#EXTINF:2.0,\nhttps://evil.example.com/seg.m4s\n"],
            on_close=slow_close,
        )
        resp = await asyncio.wait_for(
            _build_hls_playlist_response(bad_playlist_conn, "https://d1--ov-gotcha207.bilivideo.com/live/index.m3u8"),
            timeout=0.1,
        )
        self.assertEqual(resp.status_code, 502)
        await close_started.wait()
        release.set()
        await asyncio.sleep(0)
        self.assertTrue(bad_playlist_conn.closed)

        # 2. CdnKeepAlivePool.give eviction returns immediately even when evicted socket close() blocks
        release.clear()
        close_started.clear()
        pool = CdnKeepAlivePool(key_fn=origin_pool_key, max_per_key=1, max_total=2, ttl=10.0)
        url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/seg.m4s"
        c_old = FakeCdnConnection(connected=True, on_close=slow_close)
        c_new = FakeCdnConnection(connected=True)
        await pool.give(url, None, c_old)
        await asyncio.wait_for(pool.give(url, None, c_new), timeout=0.1)
        await close_started.wait()
        release.set()
        await asyncio.sleep(0)
        self.assertTrue(c_old.closed)
        # Explicit close_all() remains deterministic
        await pool.close_all()
        self.assertTrue(c_new.closed)

    async def test_connect_hls_with_failover_strips_validators_on_backup_without_mutating_primary(self):
        from fake_cdn import make_cdn_response
        from miku.media import proxy

        primary_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/100/index.m3u8"
        backup_url = "https://d1--ov-gotcha208.bilivideo.com/live-bvc/100/index.m3u8"
        primary_headers = {
            "Range": "bytes=0-1023",
            "If-Range": '"hls-etag"',
            "If-None-Match": '"hls-etag"',
            "If-Modified-Since": "Mon, 01 Jan 2024 00:00:00 GMT",
            "Referer": "https://live.bilibili.com/",
        }
        backup_seen_headers: list[dict] = []

        async def fake_backup_handshake(url, hdrs, *args, **kwargs):
            if url == primary_url:
                return None, None
            backup_seen_headers.append(dict(hdrs))
            return FakeCdnConnection(connected=True), make_cdn_response(200, {})

        with (
            patch.object(proxy, "_pooled_cdn_handshake", AsyncMock(return_value=(None, None))),
            patch.object(
                proxy,
                "_resolve_safe_proxy_ips",
                AsyncMock(return_value=(True, "d1--ov-gotcha208.bilivideo.com", ("1.2.3.4",))),
            ),
            patch.object(proxy, "_call_pooled_handshake_with_timeout", side_effect=fake_backup_handshake),
        ):
            conn, rh, final_url, err = await proxy._connect_hls_with_failover(
                primary_url,
                [backup_url],
                primary_headers,
                None,
            )

        self.assertIsNotNone(conn)
        self.assertIsNone(err)
        self.assertEqual(final_url, backup_url)
        self.assertEqual(rh.status_code, 200)
        self.assertIn("If-Range", primary_headers)
        self.assertIn("If-None-Match", primary_headers)
        self.assertIn("If-Modified-Since", primary_headers)
        lowered = {k.lower() for k in backup_seen_headers[0]}
        self.assertIn("range", lowered)
        self.assertNotIn("if-range", lowered)
        self.assertNotIn("if-none-match", lowered)
        self.assertNotIn("if-modified-since", lowered)

    def test_is_hls_playlist_response_fail_closed_detection(self):
        from miku.media.proxy import _is_hls_playlist_response

        def _rh(ct):
            return SimpleNamespace(headers={} if ct is None else {"content-type": ct})

        m3u8_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/100/index.m3u8?expires=999"
        master_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/100/master?expires=999"
        # Explicit HLS content types and .m3u8 URLs
        self.assertTrue(_is_hls_playlist_response("https://cdn/live", _rh("application/vnd.apple.mpegurl")))
        self.assertTrue(_is_hls_playlist_response("https://cdn/live", _rh("application/x-mpegurl; charset=utf-8")))
        self.assertTrue(_is_hls_playlist_response(m3u8_url, _rh("application/octet-stream")))
        # Absent or generic Content-Type on extensionless playlist URL -> treated as playlist (fail-closed)
        self.assertTrue(_is_hls_playlist_response(master_url, _rh("")))
        self.assertTrue(_is_hls_playlist_response(master_url, _rh(None)))
        self.assertTrue(_is_hls_playlist_response(master_url, _rh("application/octet-stream")))
        self.assertTrue(_is_hls_playlist_response(master_url, _rh("text/plain")))
        # Binary media / JSON content types on extensionless playlist URL -> not playlist
        for ct in ("video/mp4", "video/mp2t", "audio/aac", "image/jpeg", "application/json"):
            with self.subTest(ct=ct):
                self.assertFalse(_is_hls_playlist_response(master_url, _rh(ct)))
        # Binary segment extensions -> not playlist even with absent/generic CT
        for ext in (".m4s", ".ts", ".cmfv", ".cmfa", ".key"):
            seg_url = f"https://d1--ov-gotcha207.bilivideo.com/live-bvc/100/seg001{ext}?foo=1"
            with self.subTest(ext=ext):
                self.assertFalse(_is_hls_playlist_response(seg_url, _rh("")))
                self.assertFalse(_is_hls_playlist_response(seg_url, _rh("application/octet-stream")))

    async def test_proxy_live_hls_entry_fail_closed_rewrites_octet_stream_and_rejects_raw_upstream(self):
        cdn_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/525756/stream?expires=1795091193"
        playlist_body = b'#EXTM3U\n#EXT-X-MAP:URI="init.m4s"\n#EXTINF:1.0,\nseg1.m4s\n'

        # 1. Valid playlist with generic application/octet-stream and extensionless URL is still rewritten
        conn_ok = FakeCdnConnection(chunks=[playlist_body])
        rh_ok = SimpleNamespace(status_code=200, headers={"content-type": "application/octet-stream"})
        client = app.test_client()

        async def fake_mget(keys):
            return [cdn_url if k == "miku_live_hls_99999" else None for k in keys]

        with (
            patch("miku.media.proxy.appredis.mget", side_effect=fake_mget),
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", new=AsyncMock(return_value=(conn_ok, rh_ok))),
        ):
            resp_ok = await client.get("/proxy/live/99999?format=hls")
            data_ok = await resp_ok.get_data(as_text=True)

        self.assertEqual(resp_ok.status_code, 200)
        self.assertIn("/proxy/live_hls?sig=", data_ok)
        self.assertNotIn("https://d1--ov-gotcha207.bilivideo.com", data_ok)

        # 2. Invalid/unrewritable playlist on /proxy/live/<id>?format=hls fails closed with 502
        conn_bad = FakeCdnConnection(chunks=[b"#EXTM3U\n#EXTINF:1.0,\nhttps://evil.example.com/seg1.m4s\n"])
        rh_bad = SimpleNamespace(status_code=200, headers={"content-type": "text/plain"})
        with (
            patch("miku.media.proxy.appredis.mget", side_effect=fake_mget),
            patch("miku.media.proxy.is_safe_proxy_url", new=AsyncMock(return_value=True)),
            patch("miku.media.proxy.TicketManager.get_ticket", new=AsyncMock(return_value="tkt")),
            patch("miku.media.proxy._establish_cdn_connection", new=AsyncMock(return_value=(conn_bad, rh_bad))),
        ):
            resp_bad = await client.get("/proxy/live/99999?format=hls")
        self.assertEqual(resp_bad.status_code, 502)
