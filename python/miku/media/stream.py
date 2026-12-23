# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import contextlib
import ipaddress
import ssl
import weakref
from collections.abc import Callable
from urllib.parse import urlparse

from miku.core.dns_cache import format_host_literal, get_pinned_ips

# One shared client TLS context. ``ssl.create_default_context()`` reloads and
# parses the system CA bundle on every call (measured 3.9 ms), and a fresh
# context also starts with an empty session cache, so per-connect construction
# bought nothing but CPU: every fragment handshake paid it again. Contexts are
# thread- and task-safe for concurrent handshakes.
_TLS_CONTEXT = ssl.create_default_context()


class CdnConnectError(Exception):
    pass


class CdnProtocolError(Exception):
    pass


class CdnTimeoutError(Exception):
    pass


def _parse_proxy_url(proxy_url):
    parsed = urlparse(proxy_url)
    scheme = parsed.scheme.lower()
    host = parsed.hostname
    port = parsed.port
    if not port:
        port = 1080 if scheme.startswith("socks") else 3128
    return scheme, host, port


def _parse_cdn_url(url):
    parsed = urlparse(url)
    host = parsed.hostname
    port = parsed.port
    use_tls = parsed.scheme.lower() == "https"
    if not port:
        port = 443 if use_tls else 80
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    return host, port, path, use_tls


async def _socks5_handshake(writer, reader, target_host, target_port, timeout):
    async with asyncio.timeout(timeout):
        writer.write(b"\x05\x01\x00")
        await writer.drain()
        resp = await reader.readexactly(2)
        if resp[0] != 5:
            raise CdnConnectError(f"SOCKS5: bad version {resp[0]}")
        if resp[1] != 0:
            raise CdnConnectError(f"SOCKS5: auth method {resp[1]} required")

        try:
            ip_obj = ipaddress.ip_address(target_host)
        except ValueError:
            target_bytes = target_host.encode("idna")
            addr_payload = b"\x03" + bytes([len(target_bytes)]) + target_bytes
        else:
            if isinstance(ip_obj, ipaddress.IPv4Address):
                addr_payload = b"\x01" + ip_obj.packed
            else:
                addr_payload = b"\x04" + ip_obj.packed
        msg = b"\x05\x01\x00" + addr_payload + target_port.to_bytes(2, "big")
        writer.write(msg)
        await writer.drain()
        resp = await reader.readexactly(4)
        if resp[0] != 5:
            raise CdnConnectError(f"SOCKS5: bad reply version {resp[0]}")
        if resp[1] != 0:
            raise CdnConnectError(f"SOCKS5: connect failed status {resp[1]}")
        atype = resp[3]
        if atype == 1:
            await reader.readexactly(6)
        elif atype == 3:
            dlen = (await reader.readexactly(1))[0]
            await reader.readexactly(dlen + 2)
        elif atype == 4:
            await reader.readexactly(18)
        else:
            raise CdnConnectError(f"SOCKS5: unknown address type {atype}")


def _validate_http_field(
    value: str, *, allow_space: bool = False, allow_colon: bool = True, label: str = "field"
) -> str:
    if not isinstance(value, str):
        value = str(value)
    if "\r" in value or "\n" in value or "\x00" in value:
        raise CdnProtocolError(f"Invalid control character in {label}")
    if not allow_space and any(ch.isspace() for ch in value):
        raise CdnProtocolError(f"Invalid whitespace in {label}")
    if not allow_colon and ":" in value:
        raise CdnProtocolError(f"Invalid colon in {label}")
    return value


async def _http_connect_tunnel(writer, reader, target_host, target_port, timeout):
    if not target_host:
        raise CdnProtocolError("Empty HTTP CONNECT target host")
    _validate_http_field(str(target_host), allow_space=False, allow_colon=True, label="tunnel target")
    connect_host = format_host_literal(str(target_host))
    req = (
        f"CONNECT {connect_host}:{target_port} HTTP/1.1\r\n"
        f"Host: {connect_host}:{target_port}\r\n"
        f"Connection: close\r\n"
        f"\r\n"
    ).encode()
    async with asyncio.timeout(timeout):
        writer.write(req)
        await writer.drain()
        line = await _read_line(reader)
        try:
            status = int(line.split(b" ")[1])
        except (ValueError, IndexError) as e:
            raise CdnProtocolError(f"Bad HTTP CONNECT status line: {line!r}") from e
        if status != 200:
            raise CdnConnectError(f"HTTP CONNECT failed: {line.decode(errors='replace').strip()}")
        while True:
            hline = await _read_line(reader)
            if hline == b"":
                raise CdnProtocolError("HTTP CONNECT connection closed prematurely")
            if hline in (b"\r\n", b"\n"):
                break


async def _read_line(reader):
    return await reader.readline()


class CdnResponse:
    def __init__(self):
        self.status_code = 0
        self.reason = ""
        self.headers = {}
        self.http_version = ""


class CdnConnection:
    def __init__(
        self,
        url: str,
        headers: dict | None = None,
        proxy_url: str | None = None,
        read_chunk_size: int = 64 * 1024,  # DO NOT CHANGE
        connect_timeout: float = 15.0,
        read_timeout: float | None = None,
        pinned_ips: tuple[str, ...] | list[str] | None = None,
    ):
        self._url = url
        self._headers = headers or {}
        self._proxy_url = proxy_url
        self._read_chunk_size = read_chunk_size
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._host, self._port, self._path, self._use_tls = _parse_cdn_url(url)
        if pinned_ips is not None:
            self._pinned_ips: tuple[str, ...] | None = tuple(pinned_ips)
        else:
            self._pinned_ips = get_pinned_ips(self._host)
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._connected = False
        self._response = CdnResponse()

    async def _discard_partial_writer(self) -> None:
        if self._writer is not None:
            writer = self._writer
            self._writer = None
            self._reader = None
            with contextlib.suppress(Exception):
                writer.close()
                await writer.wait_closed()

    async def connect(self):
        if self._pinned_ips is not None:
            if not self._pinned_ips:
                raise CdnConnectError("No pinned IP addresses available")
            targets = list(self._pinned_ips)
        else:
            targets = [self._host]
        last_exc: Exception | None = None

        async with asyncio.timeout(self._connect_timeout):
            for target in targets:
                try:
                    if self._proxy_url:
                        proxy_scheme, proxy_host, proxy_port = _parse_proxy_url(self._proxy_url)
                        self._reader, self._writer = await asyncio.open_connection(proxy_host, proxy_port)
                        if proxy_scheme.startswith("socks"):
                            await _socks5_handshake(
                                self._writer, self._reader, target, self._port, self._connect_timeout
                            )
                        elif proxy_scheme == "http":
                            await _http_connect_tunnel(
                                self._writer, self._reader, target, self._port, self._connect_timeout
                            )
                        else:
                            raise CdnConnectError(f"Unsupported proxy scheme: {proxy_scheme}")

                        if self._use_tls:
                            await self._writer.start_tls(_TLS_CONTEXT, server_hostname=self._host)
                    else:
                        ctx = _TLS_CONTEXT if self._use_tls else None
                        self._reader, self._writer = await asyncio.open_connection(
                            target, self._port, ssl=ctx, server_hostname=self._host if ctx else None
                        )
                    self._connected = True
                    return
                except BaseException as exc:
                    await self._discard_partial_writer()
                    if not isinstance(exc, Exception):
                        raise
                    last_exc = exc

        assert last_exc is not None
        raise last_exc

    async def send_request(self):
        if not self._connected:
            raise CdnConnectError("Not connected")
        if not self._host:
            raise CdnProtocolError("Missing target host")
        _validate_http_field(self._path, allow_space=False, allow_colon=True, label="request path")
        headers = {k.lower(): v for k, v in self._headers.items()}
        headers.setdefault("host", self._host)
        headers.setdefault("accept", "*/*")
        headers.setdefault("accept-encoding", "identity")
        headers.setdefault("connection", "keep-alive")

        validated_headers: list[tuple[str, str]] = []
        for k, v in headers.items():
            k_str = _validate_http_field(str(k), allow_space=False, allow_colon=False, label="header name")
            if not k_str:
                raise CdnProtocolError("Empty header name")
            v_str = _validate_http_field(str(v), allow_space=True, allow_colon=True, label="header value")
            validated_headers.append((k_str, v_str))

        req_line = f"GET {self._path} HTTP/1.1\r\n".encode()
        header_lines = b"".join(f"{k}: {v}\r\n".encode() for k, v in validated_headers)
        request = req_line + header_lines + b"\r\n"

        self._writer.write(request)
        async with asyncio.timeout(self._connect_timeout):
            await self._writer.drain()

    async def next_request(self, headers: dict, *, path: str | None = None) -> CdnResponse:
        """Send another request on this keep-alive connection.

        Only valid when the previous response body was fully consumed under
        an exact Content-Length or chunked framing, leaving the socket precisely
        at the next message boundary. If the server closed meanwhile, the
        send/read raises (connect/protocol/timeout error) and the caller must
        fall back to a fresh connection. Returns the new response headers.
        """
        if path is not None:
            self._path = path
        self._headers = dict(headers)
        await self.send_request()
        return await self.read_response_headers()

    async def read_response_headers(self) -> CdnResponse:
        resp = CdnResponse()

        async with asyncio.timeout(self._read_timeout):
            status_line = await _read_line(self._reader)
            parts = status_line.strip().split(b" ", maxsplit=2)
            if len(parts) < 2:
                raise CdnProtocolError(f"Bad status line: {status_line!r}")
            resp.http_version = parts[0].decode()
            try:
                resp.status_code = int(parts[1])
            except ValueError as e:
                raise CdnProtocolError(f"Bad status code: {parts[1]!r}") from e
            resp.reason = parts[2].decode(errors="replace") if len(parts) > 2 else ""

            while True:
                hline = await _read_line(self._reader)
                if hline == b"":
                    raise CdnProtocolError("Connection closed while reading headers")
                if hline in (b"\r\n", b"\n"):
                    break
                colon = hline.find(b":")
                if colon > 0:
                    k = hline[:colon].decode("latin-1").strip()
                    v = hline[colon + 1 :].strip().decode("latin-1").strip()
                    resp.headers[k.lower()] = v

        self._response = resp
        return resp

    async def iter_chunks(self):
        status = self._response.status_code
        if (100 <= status < 200) or status in (204, 304):
            return

        content_length = self._response.headers.get("content-length")

        if content_length is not None and str(content_length).strip() != "":
            try:
                remaining = int(str(content_length).strip())
            except ValueError as e:
                raise CdnProtocolError(f"Invalid Content-Length: {content_length!r}") from e
            while remaining > 0:
                try:
                    if self._read_timeout:
                        async with asyncio.timeout(self._read_timeout):
                            chunk = await self._reader.read(min(self._read_chunk_size, remaining))
                    else:
                        chunk = await self._reader.read(min(self._read_chunk_size, remaining))
                except TimeoutError as e:
                    raise CdnTimeoutError(f"Read timeout after {remaining} bytes remaining") from e
                if not chunk:
                    raise CdnProtocolError("Upstream connection closed prematurely")
                remaining -= len(chunk)
                yield chunk
            return

        transfer_encoding = self._response.headers.get("transfer-encoding", "").lower()
        if transfer_encoding == "chunked":
            while True:
                async with asyncio.timeout(self._read_timeout):
                    line = await _read_line(self._reader)
                if line == b"":
                    raise CdnProtocolError("Connection closed prematurely before receiving final chunk")
                hex_len = line.strip().split(b";")[0]
                if not hex_len:
                    continue
                try:
                    chunk_size = int(hex_len, 16)
                except ValueError as e:
                    raise CdnProtocolError(f"Bad chunk size: {hex_len!r}") from e
                if chunk_size == 0:
                    while True:
                        async with asyncio.timeout(self._read_timeout):
                            trailer = await _read_line(self._reader)
                        if trailer == b"":
                            raise CdnProtocolError("Connection closed prematurely while reading chunked trailers")
                        if trailer in (b"\r\n", b"\n"):
                            break
                    break
                remaining = chunk_size
                while remaining > 0:
                    try:
                        if self._read_timeout:
                            async with asyncio.timeout(self._read_timeout):
                                chunk = await self._reader.read(min(self._read_chunk_size, remaining))
                        else:
                            chunk = await self._reader.read(min(self._read_chunk_size, remaining))
                    except TimeoutError as e:
                        raise CdnTimeoutError(f"Read timeout after {remaining} bytes remaining") from e
                    if not chunk:
                        raise CdnProtocolError("Truncated chunked body")
                    remaining -= len(chunk)
                    yield chunk
                async with asyncio.timeout(self._read_timeout):
                    await _read_line(self._reader)
            return

        while True:
            try:
                if self._read_timeout:
                    async with asyncio.timeout(self._read_timeout):
                        chunk = await self._reader.read(self._read_chunk_size)
                else:
                    chunk = await self._reader.read(self._read_chunk_size)
            except TimeoutError as e:
                raise CdnTimeoutError("Read timeout on connection-closed body") from e
            if not chunk:
                break
            yield chunk

    async def read_debug_body(self, max_bytes: int = 2048, timeout: float = 5.0) -> bytes:
        try:
            async with asyncio.timeout(timeout):
                return await self._reader.read(max_bytes)
        except TimeoutError:
            return b""

    async def close(self):
        if self._writer:
            try:
                self._writer.close()
                async with asyncio.timeout(5.0):
                    await self._writer.wait_closed()
            except Exception:
                try:
                    self._writer.transport.abort()
                except Exception:
                    pass
            self._writer = None
            self._reader = None
        self._connected = False


discard_close_tasks: set[asyncio.Task] = set()


async def quiet_close_conn(conn) -> None:
    try:
        await conn.close()
    except Exception:
        pass


def schedule_discarded_conn_close(loop: asyncio.AbstractEventLoop, conn) -> None:
    if conn is None:
        return
    if loop.is_closed():
        if isinstance(conn, CdnConnection):
            writer = conn._writer
        else:
            conn_dict = getattr(conn, "__dict__", None)
            writer = (conn_dict.get("_writer") or conn_dict.get("writer")) if isinstance(conn_dict, dict) else None
            if writer is None:
                writer = getattr(conn, "_writer", None) or getattr(conn, "writer", None)
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass
        return
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        task = loop.create_task(quiet_close_conn(conn))
        discard_close_tasks.add(task)
        task.add_done_callback(discard_close_tasks.discard)
    else:
        try:
            loop.call_soon_threadsafe(schedule_discarded_conn_close, loop, conn)
        except RuntimeError:
            pass


def finalize_stream_generator(
    gen,
    conn,
    slot,
    is_started: Callable[[], bool],
    loop: asyncio.AbstractEventLoop | None = None,
) -> weakref.finalize:
    active_loop = loop if loop is not None else asyncio.get_running_loop()

    def _on_discard() -> None:
        slot.release()
        if not is_started():
            schedule_discarded_conn_close(active_loop, conn)

    return weakref.finalize(gen, _on_discard)
