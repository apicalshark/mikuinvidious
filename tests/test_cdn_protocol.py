# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import gc
import unittest
from unittest.mock import AsyncMock, MagicMock

from miku.media.stream import (
    CdnConnection,
    CdnProtocolError,
    _http_connect_tunnel,
    discard_close_tasks,
    finalize_stream_generator,
    quiet_close_conn,
    schedule_discarded_conn_close,
)


def _make_connected_conn(url: str, headers: dict | None = None) -> tuple[CdnConnection, MagicMock]:
    conn = CdnConnection(url, headers=headers or {})
    writer = MagicMock()
    writer.write = MagicMock()
    writer.drain = AsyncMock()
    writer.is_closing.return_value = False
    conn._connected = True
    conn._writer = writer
    return conn, writer


class TestCdnProtocolValidation(unittest.IsolatedAsyncioTestCase):
    async def test_send_request_rejects_crlf_nul_and_spaces_in_path(self):
        for bad_path in (
            "/video.mp4\r\nX-Injected: 1",
            "/video.mp4\nHost: evil",
            "/video\x00.mp4",
            "/video bad.mp4",
        ):
            with self.subTest(bad_path=bad_path):
                conn, writer = _make_connected_conn(f"https://cdn.example.com{bad_path}")
                with self.assertRaises(CdnProtocolError):
                    await conn.send_request()
                writer.write.assert_not_called()

    async def test_send_request_rejects_invalid_header_names_and_values(self):
        for bad_name in ("x-bad:name", "x bad", "x\rname", "x\nname", "x\x00name", ""):
            with self.subTest(bad_name=bad_name):
                conn, writer = _make_connected_conn(
                    "https://cdn.example.com/video.mp4",
                    headers={bad_name: "ok"},
                )
                with self.assertRaises(CdnProtocolError):
                    await conn.send_request()
                writer.write.assert_not_called()

        for bad_val in ("abc\r\nInjected: 1", "abc\ndef", "abc\x00def"):
            with self.subTest(bad_val=bad_val):
                conn, writer = _make_connected_conn(
                    "https://cdn.example.com/video.mp4",
                    headers={"x-test": bad_val},
                )
                with self.assertRaises(CdnProtocolError):
                    await conn.send_request()
                writer.write.assert_not_called()

    async def test_send_request_allows_spaces_and_colons_in_header_values(self):
        conn, writer = _make_connected_conn(
            "https://cdn.example.com/video.mp4?a=1",
            headers={"referer": "https://www.bilibili.com/", "user-agent": "Mozilla/5.0 Test"},
        )
        await conn.send_request()
        writer.write.assert_called_once()

    async def test_send_request_formats_host_header_with_ports_and_ipv6_brackets(self):
        cases = [
            ("https://cdn.example.com/v.m4s", None, "cdn.example.com"),
            ("https://cdn.example.com:443/v.m4s", None, "cdn.example.com"),
            ("http://cdn.example.com/v.m4s", None, "cdn.example.com"),
            ("http://cdn.example.com:80/v.m4s", None, "cdn.example.com"),
            ("https://mcdn.example.com:4480/v.m4s", None, "mcdn.example.com:4480"),
            ("http://127.0.0.1:18080/v.m4s", None, "127.0.0.1:18080"),
            ("https://[2001:db8::1]/v.m4s", None, "[2001:db8::1]"),
            ("http://[::1]/v.m4s", None, "[::1]"),
            ("https://[::1]:4483/v.m4s", None, "[::1]:4483"),
            ("http://[::1]:8080/v.m4s", None, "[::1]:8080"),
            ("https://mcdn.example.com:4480/v.m4s", {"Host": "override.example:9999"}, "override.example:9999"),
        ]
        for url, headers, expected_host in cases:
            with self.subTest(url=url, headers=headers):
                conn, writer = _make_connected_conn(url, headers=headers)
                await conn.send_request()
                writer.write.assert_called_once()
                raw = writer.write.call_args.args[0].decode("ascii")
                self.assertIn(f"\r\nhost: {expected_host}\r\n", raw)

    async def test_http_connect_tunnel_rejects_control_chars_and_whitespace(self):
        writer = MagicMock()
        writer.write = MagicMock()
        writer.drain = AsyncMock()
        reader = MagicMock()

        for bad_host in ("evil.com\r\nHost: x", "evil.com\nhost", "evil\x00.com", "evil .com", ""):
            with self.subTest(bad_host=bad_host):
                with self.assertRaises(CdnProtocolError):
                    await _http_connect_tunnel(writer, reader, bad_host, 443, 5.0)
                writer.write.assert_not_called()

    async def test_parse_proxy_url_credentials_and_default_ports(self):
        from miku.media.stream import CdnConnectError, _parse_proxy_url

        self.assertEqual(
            _parse_proxy_url("http://user%40name:p%3Ass@proxy.example:8080"),
            ("http", "proxy.example", 8080, "user@name", "p:ss"),
        )
        self.assertEqual(_parse_proxy_url("https://proxy.example"), ("https", "proxy.example", 443, None, None))
        self.assertEqual(_parse_proxy_url("socks5h://proxy.example"), ("socks5h", "proxy.example", 1080, None, None))
        self.assertEqual(
            _parse_proxy_url("socks4a://uid@proxy.example"), ("socks4a", "proxy.example", 1080, "uid", None)
        )
        with self.assertRaises(CdnConnectError):
            _parse_proxy_url("http://:8080")

    async def test_socks5_username_password_auth_rfc1929(self):
        from unittest.mock import patch

        from miku.media.stream import _TLS_CONTEXT, CdnConnectError

        writes = []
        fake_writer = MagicMock()
        fake_writer.write = MagicMock(side_effect=writes.append)
        fake_writer.drain = AsyncMock()
        fake_writer.start_tls = AsyncMock()
        fake_reader = MagicMock()
        fake_reader.readexactly = AsyncMock(
            side_effect=[
                b"\x05\x02",
                b"\x01\x00",
                b"\x05\x00\x00\x01",
                b"\x00\x00\x00\x00\x00\x00",
            ]
        )

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            proxy_url="socks5h://alice:s%3Aecret@127.0.0.1:1080",
        )
        with patch("miku.media.stream.asyncio.open_connection", AsyncMock(return_value=(fake_reader, fake_writer))):
            await conn.connect()

        self.assertEqual(writes[0], b"\x05\x02\x00\x02")
        self.assertEqual(writes[1], b"\x01\x05alice\x07s:ecret")
        self.assertEqual(writes[2][:4], b"\x05\x01\x00\x03")
        fake_writer.start_tls.assert_awaited_once_with(_TLS_CONTEXT, server_hostname="upos-sz-mirrorali.bilivideo.com")

        bad_reader = MagicMock()
        bad_reader.readexactly = AsyncMock(side_effect=[b"\x05\x02", b"\x01\x01"])
        bad_writer = MagicMock()
        bad_writer.write = MagicMock()
        bad_writer.drain = AsyncMock()
        bad_writer.close = MagicMock()
        bad_writer.wait_closed = AsyncMock()
        conn_bad = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            proxy_url="socks5h://alice:wrong@127.0.0.1:1080",
        )
        with patch("miku.media.stream.asyncio.open_connection", AsyncMock(return_value=(bad_reader, bad_writer))):
            with self.assertRaises(CdnConnectError):
                await conn_bad.connect()

    async def test_https_proxy_tls_and_basic_proxy_authorization(self):
        import base64
        from unittest.mock import patch

        from miku.media.stream import _TLS_CONTEXT

        writes = []
        fake_writer = MagicMock()
        fake_writer.write = MagicMock(side_effect=writes.append)
        fake_writer.drain = AsyncMock()
        fake_writer.start_tls = AsyncMock()
        fake_reader = MagicMock()
        fake_reader.readline = AsyncMock(side_effect=[b"HTTP/1.1 200 Connection Established\r\n", b"\r\n"])

        conn = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            proxy_url="https://user:p%40ss@proxy.internal:8443",
        )
        with patch(
            "miku.media.stream.asyncio.open_connection",
            AsyncMock(return_value=(fake_reader, fake_writer)),
        ) as mock_open:
            await conn.connect()

        mock_open.assert_awaited_once_with("proxy.internal", 8443, ssl=_TLS_CONTEXT, server_hostname="proxy.internal")
        expected_token = base64.b64encode(b"user:p@ss").decode("ascii")
        req_text = writes[0].decode()
        self.assertIn("CONNECT upos-sz-mirrorali.bilivideo.com:443 HTTP/1.1\r\n", req_text)
        self.assertIn(f"Proxy-Authorization: Basic {expected_token}\r\n", req_text)
        fake_writer.start_tls.assert_awaited_once_with(_TLS_CONTEXT, server_hostname="upos-sz-mirrorali.bilivideo.com")

    async def test_socks4_and_socks4a_handshakes(self):
        from unittest.mock import patch

        from miku.media.stream import _socks4_handshake

        writes_4a = []
        writer_4a = MagicMock()
        writer_4a.write = MagicMock(side_effect=writes_4a.append)
        writer_4a.drain = AsyncMock()
        writer_4a.start_tls = AsyncMock()
        reader_4a = MagicMock()
        reader_4a.readexactly = AsyncMock(return_value=b"\x00\x5a\x00\x00\x00\x00\x00\x00")

        conn_4a = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            proxy_url="socks4a://miku@127.0.0.1:1080",
        )
        with (
            patch(
                "miku.media.stream.socket.getaddrinfo", side_effect=AssertionError("socks4a must not resolve locally")
            ),
            patch("miku.media.stream.asyncio.open_connection", AsyncMock(return_value=(reader_4a, writer_4a))),
        ):
            await conn_4a.connect()

        expected_4a = (
            b"\x04\x01"
            + (443).to_bytes(2, "big")
            + b"\x00\x00\x00\x01"
            + b"miku\x00"
            + b"upos-sz-mirrorali.bilivideo.com\x00"
        )
        self.assertEqual(writes_4a[0], expected_4a)

        writes_4 = []
        writer_4 = MagicMock()
        writer_4.write = MagicMock(side_effect=writes_4.append)
        writer_4.drain = AsyncMock()
        writer_4.start_tls = AsyncMock()
        reader_4 = MagicMock()
        reader_4.readexactly = AsyncMock(return_value=b"\x00\x5a\x00\x00\x00\x00\x00\x00")

        conn_4 = CdnConnection(
            "https://upos-sz-mirrorali.bilivideo.com/seg.m4s",
            proxy_url="socks4://127.0.0.1:1080",
        )
        with (
            patch(
                "miku.media.stream.socket.getaddrinfo",
                side_effect=AssertionError("socks4 must default to remote DNS resolution"),
            ),
            patch("miku.media.stream.asyncio.open_connection", AsyncMock(return_value=(reader_4, writer_4))),
        ):
            await conn_4.connect()

        expected_4 = (
            b"\x04\x01"
            + (443).to_bytes(2, "big")
            + b"\x00\x00\x00\x01"
            + b"\x00"
            + b"upos-sz-mirrorali.bilivideo.com\x00"
        )
        self.assertEqual(writes_4[0], expected_4)

        # Direct _socks4_handshake default must also resolve remotely
        writes_default = []
        writer_default = MagicMock()
        writer_default.write = MagicMock(side_effect=writes_default.append)
        writer_default.drain = AsyncMock()
        reader_default = MagicMock()
        reader_default.readexactly = AsyncMock(return_value=b"\x00\x5a\x00\x00\x00\x00\x00\x00")
        with patch(
            "miku.media.stream.socket.getaddrinfo",
            side_effect=AssertionError("_socks4_handshake default must not resolve locally"),
        ):
            await _socks4_handshake(writer_default, reader_default, "upos-sz-mirrorali.bilivideo.com", 443, 5.0)
        self.assertEqual(writes_default[0], expected_4)

    async def test_read_response_headers_rejects_non_ascii_http_version_and_is_retryable_in_dash(self):
        from unittest.mock import patch

        import miku.dash.stream as dash_stream

        reader = asyncio.StreamReader()
        reader.feed_data(b"\xff\xfe/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
        reader.feed_eof()

        conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        conn._reader = reader
        with self.assertRaises(CdnProtocolError):
            await conn.read_response_headers()

        async def bad_attempt(*_args, **_kwargs):
            r = asyncio.StreamReader()
            r.feed_data(b"\xff\xfe/1.1 200 OK\r\n\r\n")
            r.feed_eof()
            c, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
            c._reader = r
            return c, await c.read_response_headers()

        with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=bad_attempt):
            _url, out_conn, out_rh, err, _elapsed = await dash_stream._run_dash_attempt_outcome(
                "https://upos-sz-mirrorcos.bilivideo.com/seg.m4s", {}, None, 5.0
            )
        self.assertIsNone(out_conn)
        self.assertIsNone(out_rh)
        self.assertIsInstance(err, CdnProtocolError)

    async def test_iter_chunks_rejects_negative_and_signed_chunk_sizes_and_preserves_valid_chunks(self):
        from miku.media.stream import CdnResponse

        for bad_chunk in (b"-1\r\n", b"+4\r\nabcd\r\n0\r\n\r\n", b"-a;ext=1\r\n"):
            with self.subTest(bad_chunk=bad_chunk):
                reader = asyncio.StreamReader()
                reader.feed_data(bad_chunk)
                reader.feed_eof()
                conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
                conn._reader = reader
                resp = CdnResponse()
                resp.status_code = 200
                resp.headers = {"transfer-encoding": "chunked"}
                conn._response = resp
                with self.assertRaises(CdnProtocolError):
                    _ = [c async for c in conn.iter_chunks()]

        valid_reader = asyncio.StreamReader()
        valid_reader.feed_data(b"4;ext=1\r\nabcd\r\n0\r\nX-Trailer: ok\r\n\r\n")
        valid_reader.feed_eof()
        valid_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        valid_conn._reader = valid_reader
        valid_resp = CdnResponse()
        valid_resp.status_code = 200
        valid_resp.headers = {"transfer-encoding": "chunked"}
        valid_conn._response = valid_resp
        chunks = [c async for c in valid_conn.iter_chunks()]
        self.assertEqual(b"".join(chunks), b"abcd")

    async def test_iter_chunks_rejects_negative_and_signed_content_length(self):
        from miku.media.stream import CdnResponse

        for bad_cl in ("-5", "-1", "+4", " -3 ", "abc"):
            with self.subTest(bad_cl=bad_cl):
                reader = asyncio.StreamReader()
                reader.feed_data(b"hello")
                reader.feed_eof()
                conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
                conn._reader = reader
                resp = CdnResponse()
                resp.status_code = 200
                resp.headers = {"content-length": bad_cl}
                conn._response = resp
                with self.assertRaises(CdnProtocolError):
                    _ = [c async for c in conn.iter_chunks()]

        zero_reader = asyncio.StreamReader()
        zero_reader.feed_eof()
        zero_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        zero_conn._reader = zero_reader
        zero_resp = CdnResponse()
        zero_resp.status_code = 200
        zero_resp.headers = {"content-length": "0"}
        zero_conn._response = zero_resp
        self.assertEqual([c async for c in zero_conn.iter_chunks()], [])

        ok_reader = asyncio.StreamReader()
        ok_reader.feed_data(b"hello")
        ok_reader.feed_eof()
        ok_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        ok_conn._reader = ok_reader
        ok_resp = CdnResponse()
        ok_resp.status_code = 200
        ok_resp.headers = {"content-length": " 5 "}
        ok_conn._response = ok_resp
        self.assertEqual(b"".join([c async for c in ok_conn.iter_chunks()]), b"hello")

    async def test_readline_limit_overrun_raises_cdn_protocol_error_and_fails_over(self):
        from unittest.mock import patch

        import miku.dash.stream as dash_stream
        from miku.media.stream import CdnResponse, _http_connect_tunnel

        oversized_header_reader = asyncio.StreamReader(limit=32)
        oversized_header_reader.feed_data(b"HTTP/1.1 200 OK\r\nX-Big: " + (b"a" * 128) + b"\r\n\r\n")
        oversized_header_reader.feed_eof()
        conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        conn._reader = oversized_header_reader
        with self.assertRaises(CdnProtocolError):
            await conn.read_response_headers()

        oversized_chunk_reader = asyncio.StreamReader(limit=32)
        oversized_chunk_reader.feed_data(b"4;" + (b"x" * 128) + b"\r\nabcd\r\n0\r\n\r\n")
        oversized_chunk_reader.feed_eof()
        chunk_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        chunk_conn._reader = oversized_chunk_reader
        chunk_resp = CdnResponse()
        chunk_resp.status_code = 200
        chunk_resp.headers = {"transfer-encoding": "chunked"}
        chunk_conn._response = chunk_resp
        with self.assertRaises(CdnProtocolError):
            _ = [c async for c in chunk_conn.iter_chunks()]

        connect_reader = asyncio.StreamReader(limit=32)
        connect_reader.feed_data(b"HTTP/1.1 200 " + (b"O" * 128) + b"\r\n\r\n")
        connect_reader.feed_eof()
        fake_writer = MagicMock()
        fake_writer.drain = AsyncMock()
        with self.assertRaises(CdnProtocolError):
            await _http_connect_tunnel(fake_writer, connect_reader, "upos-sz-mirrorcos.bilivideo.com", 443, 5.0)

        async def bad_overrun_attempt(*_args, **_kwargs):
            r = asyncio.StreamReader(limit=32)
            r.feed_data(b"HTTP/1.1 200 OK\r\nX-Big: " + (b"a" * 128) + b"\r\n\r\n")
            r.feed_eof()
            c, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
            c._reader = r
            return c, await c.read_response_headers()

        with patch.object(dash_stream, "_fetch_dash_attempt", side_effect=bad_overrun_attempt):
            _url, out_conn, out_rh, err, _elapsed = await dash_stream._run_dash_attempt_outcome(
                "https://upos-sz-mirrorcos.bilivideo.com/seg.m4s", {}, None, 5.0
            )
        self.assertIsNone(out_conn)
        self.assertIsNone(out_rh)
        self.assertIsInstance(err, CdnProtocolError)

    async def test_header_and_chunked_framing_timeouts_translate_to_cdn_timeout_error(self):
        from miku.media.stream import CdnResponse, CdnTimeoutError

        stalled_header_reader = asyncio.StreamReader()
        header_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        header_conn._reader = stalled_header_reader
        header_conn._read_timeout = 0.02
        with self.assertRaises(CdnTimeoutError):
            await header_conn.read_response_headers()

        for label, seed_bytes in (
            ("chunk_size", b""),
            ("chunk_trailer", b"0\r\n"),
            ("chunk_terminator", b"4\r\nabcd"),
        ):
            with self.subTest(stage=label):
                reader = asyncio.StreamReader()
                if seed_bytes:
                    reader.feed_data(seed_bytes)
                conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
                conn._reader = reader
                conn._read_timeout = 0.02
                resp = CdnResponse()
                resp.status_code = 200
                resp.headers = {"transfer-encoding": "chunked"}
                conn._response = resp
                with self.assertRaises(CdnTimeoutError):
                    _ = [c async for c in conn.iter_chunks()]

    async def test_transfer_encoding_takes_precedence_over_content_length_and_disables_reuse(self):
        from miku.media.proxy import _hls_conn_reusable
        from miku.media.stream import cdn_conn_is_live

        reader = asyncio.StreamReader()
        reader.feed_data(
            b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n"
        )
        conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        conn._reader = reader
        conn._read_timeout = 0.2

        resp = await conn.read_response_headers()
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(_hls_conn_reusable(conn, resp))
        body = b"".join([c async for c in conn.iter_chunks()])
        self.assertEqual(body, b"hello")
        self.assertFalse(cdn_conn_is_live(conn))
        self.assertFalse(_hls_conn_reusable(conn, resp))

    async def test_next_request_rejects_non_live_connection_without_writing(self):
        reader = asyncio.StreamReader()
        reader.feed_data(
            b"HTTP/1.1 206 Partial Content\r\nContent-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n"
        )
        conn, writer = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        conn._reader = reader
        conn._read_timeout = 0.2

        await conn.read_response_headers()
        body = b"".join([c async for c in conn.iter_chunks()])
        self.assertEqual(body, b"hello")
        self.assertFalse(conn._keep_alive_allowed)
        writer.write.reset_mock()
        with self.assertRaises(CdnProtocolError):
            await conn.next_request({"Range": "bytes=5-9"})
        writer.write.assert_not_called()

    async def test_next_request_rejects_buffered_bytes_without_writing(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b"HTTP/1.1 408 Request Timeout\r\n\r\n")
        conn, writer = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        conn._reader = reader
        conn._read_timeout = 0.2

        writer.write.reset_mock()
        with self.assertRaises(CdnProtocolError):
            await conn.next_request({"Range": "bytes=5-9"})
        writer.write.assert_not_called()

    async def test_multi_token_and_duplicate_transfer_encoding_keepalive_reuse(self):
        from miku.media.proxy import _hls_conn_reusable
        from miku.media.stream import cdn_conn_is_live

        cases = (
            ("single_header", b"Transfer-Encoding: identity, chunked\r\n"),
            ("duplicate_headers", b"Transfer-Encoding: identity\r\nTransfer-Encoding: chunked\r\n"),
        )
        for label, te_bytes in cases:
            with self.subTest(case=label):
                reader = asyncio.StreamReader()
                reader.feed_data(b"HTTP/1.1 200 OK\r\n" + te_bytes + b"\r\n5\r\nhello\r\n0\r\n\r\n")
                conn, writer = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg1.m4s")
                conn._reader = reader
                conn._read_timeout = 0.2

                resp1 = await conn.read_response_headers()
                self.assertEqual(resp1.headers["transfer-encoding"].lower(), "identity, chunked")
                self.assertEqual(b"".join([c async for c in conn.iter_chunks()]), b"hello")
                self.assertTrue(_hls_conn_reusable(conn, resp1))

                writer.write.side_effect = lambda _data, r=reader: r.feed_data(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
                )
                resp2 = await conn.next_request({"Host": "upos-sz-mirrorcos.bilivideo.com"}, path="/seg2.m4s")
                self.assertEqual(resp2.status_code, 200)
                self.assertEqual(b"".join([c async for c in conn.iter_chunks()]), b"ok")
                self.assertTrue(cdn_conn_is_live(conn))
                self.assertTrue(_hls_conn_reusable(conn, resp2))

    async def test_unsupported_and_non_terminal_transfer_encodings(self):
        from miku.media.proxy import _hls_conn_reusable
        from miku.media.stream import CdnResponse, cdn_conn_is_live

        bad_reader = asyncio.StreamReader()
        bad_reader.feed_data(b"5\r\nhello\r\n0\r\n\r\n")
        bad_reader.feed_eof()
        bad_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        bad_conn._reader = bad_reader
        bad_resp = CdnResponse()
        bad_resp.http_version = "HTTP/1.1"
        bad_resp.status_code = 200
        bad_resp.headers = {"transfer-encoding": "gzip, chunked"}
        bad_conn._response = bad_resp
        self.assertFalse(_hls_conn_reusable(bad_conn, bad_resp))
        with self.assertRaises(CdnProtocolError):
            _ = [c async for c in bad_conn.iter_chunks()]

        eof_reader = asyncio.StreamReader()
        eof_reader.feed_data(b"raw-eof-body")
        eof_reader.feed_eof()
        eof_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        eof_conn._reader = eof_reader
        eof_resp = CdnResponse()
        eof_resp.http_version = "HTTP/1.1"
        eof_resp.status_code = 200
        eof_resp.headers = {"transfer-encoding": "identity"}
        eof_conn._response = eof_resp
        self.assertFalse(_hls_conn_reusable(eof_conn, eof_resp))
        self.assertEqual(b"".join([c async for c in eof_conn.iter_chunks()]), b"raw-eof-body")
        self.assertFalse(cdn_conn_is_live(eof_conn))

    async def test_interim_1xx_responses_skipped_and_overflow_rejected(self):
        from miku.media.stream import CdnTimeoutError

        reader = asyncio.StreamReader()
        reader.feed_data(
            b"HTTP/1.1 103 Early Hints\r\nLink: </a.m4s>; rel=preload\r\n\r\n"
            b"HTTP/1.1 100 Continue\r\n\r\n"
            b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nX-Final: yes\r\n\r\nhello"
        )
        conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        conn._reader = reader
        conn._read_timeout = 0.2

        resp = await conn.read_response_headers()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("x-final"), "yes")
        self.assertNotIn("link", resp.headers)
        self.assertEqual(b"".join([c async for c in conn.iter_chunks()]), b"hello")

        r101 = asyncio.StreamReader()
        r101.feed_data(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n")
        c101, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/ws")
        c101._reader = r101
        resp101 = await c101.read_response_headers()
        self.assertEqual(resp101.status_code, 101)

        overflow_reader = asyncio.StreamReader()
        overflow_reader.feed_data(b"HTTP/1.1 103 Early Hints\r\n\r\n" * 11 + b"HTTP/1.1 200 OK\r\n\r\n")
        overflow_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        overflow_conn._reader = overflow_reader
        with self.assertRaises(CdnProtocolError):
            await overflow_conn.read_response_headers()

        timeout_reader = asyncio.StreamReader()
        timeout_reader.feed_data(b"HTTP/1.1 103 Early Hints\r\n\r\n")
        timeout_conn, _ = _make_connected_conn("https://upos-sz-mirrorcos.bilivideo.com/seg.m4s")
        timeout_conn._reader = timeout_reader
        timeout_conn._read_timeout = 0.02
        with self.assertRaises(CdnTimeoutError):
            await timeout_conn.read_response_headers()


class TestDiscardedConnCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_quiet_close_conn_suppresses_errors(self):
        conn = MagicMock()
        conn.close = AsyncMock(side_effect=RuntimeError("boom"))
        await quiet_close_conn(conn)
        conn.close.assert_awaited_once()

    async def test_schedule_discarded_conn_close_closes_on_running_loop(self):
        conn = MagicMock()
        conn.close = AsyncMock()
        loop = asyncio.get_running_loop()
        schedule_discarded_conn_close(loop, conn)
        if discard_close_tasks:
            await asyncio.gather(*list(discard_close_tasks), return_exceptions=True)
        conn.close.assert_awaited_once()

    async def test_schedule_discarded_conn_close_closed_loop_closes_writer(self):
        closed_loop = MagicMock()
        closed_loop.is_closed.return_value = True
        writer = MagicMock()
        conn = MagicMock(writer=writer)
        schedule_discarded_conn_close(closed_loop, conn)
        writer.close.assert_called_once()

    async def test_finalize_stream_generator_closes_uniterated_conn_and_releases_slot(self):
        conn = MagicMock()
        conn.close = AsyncMock()
        slot = MagicMock()
        started = False

        async def _gen():
            yield b"x"

        gen = _gen()
        finalize_stream_generator(gen, conn, slot, lambda: started)
        del gen
        gc.collect()
        if discard_close_tasks:
            await asyncio.gather(*list(discard_close_tasks), return_exceptions=True)
        slot.release.assert_called_once()
        conn.close.assert_awaited_once()

    async def test_finalize_stream_generator_skips_close_when_started(self):
        conn = MagicMock()
        conn.close = AsyncMock()
        slot = MagicMock()
        started = True

        async def _gen():
            yield b"x"

        gen = _gen()
        finalize_stream_generator(gen, conn, slot, lambda: started)
        del gen
        gc.collect()
        if discard_close_tasks:
            await asyncio.gather(*list(discard_close_tasks), return_exceptions=True)
        slot.release.assert_called_once()
        conn.close.assert_not_awaited()

    async def test_cdn_connection_close_aborts_transport_and_resets_state_on_cancel(self):
        from miku.media.stream import CdnConnection

        started = asyncio.Event()
        gate = asyncio.Event()
        transport = MagicMock()
        writer = MagicMock()
        writer.transport = transport

        async def blocked_wait_closed():
            started.set()
            await gate.wait()

        writer.wait_closed = blocked_wait_closed
        conn = CdnConnection("https://upos-sz-mirrorcos.bilivideo.com/test.mp4")
        conn._writer = writer
        conn._reader = MagicMock()
        conn._connected = True

        task = asyncio.create_task(conn.close())
        await asyncio.wait_for(started.wait(), timeout=1.0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        writer.close.assert_called_once()
        transport.abort.assert_called_once()
        self.assertIsNone(conn._writer)
        self.assertIsNone(conn._reader)
        self.assertFalse(conn._connected)


if __name__ == "__main__":
    unittest.main()
