# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import base64
import contextlib
import ipaddress
import socket
import ssl
import time
import weakref
from collections.abc import Awaitable, Callable, Hashable, Sequence
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse

from miku.core.dns_cache import format_host_literal, get_pinned_ips, is_public_ip

# One shared client TLS context. ``ssl.create_default_context()`` reloads and
# parses the system CA bundle on every call (measured 3.9 ms), and a fresh
# context also starts with an empty session cache, so per-connect construction
# bought nothing but CPU: every fragment handshake paid it again. Contexts are
# thread- and task-safe for concurrent handshakes.
_TLS_CONTEXT = ssl.create_default_context()
HAPPY_EYEBALLS_STAGGER_DELAY = 0.25
HAPPY_EYEBALLS_MAX_IN_FLIGHT = 4


def interleave_ip_families(ips: Sequence[str]) -> list[str]:
    ipv6: list[str] = []
    ipv4: list[str] = []
    other: list[str] = []
    for ip in ips:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            other.append(ip)
            continue
        if isinstance(addr, ipaddress.IPv6Address):
            ipv6.append(ip)
        else:
            ipv4.append(ip)

    if not ipv6 or not ipv4:
        return [*ipv6, *ipv4, *other]

    ordered: list[str] = []
    max_len = max(len(ipv6), len(ipv4))
    for i in range(max_len):
        if i < len(ipv6):
            ordered.append(ipv6[i])
        if i < len(ipv4):
            ordered.append(ipv4[i])
    ordered.extend(other)
    return ordered


async def dial_happy_eyeballs[T](
    targets: Sequence[str],
    dial: Callable[[str], Awaitable[T]],
    *,
    close_conn: Callable[[T], Awaitable[None]],
    timeout: float | None = None,
    stagger_delay: float | None = None,
    max_in_flight: int | None = None,
) -> T:
    ordered = interleave_ip_families(targets)
    if not ordered:
        raise CdnConnectError("No target addresses available")

    if len(ordered) == 1:
        async with asyncio.timeout(timeout):
            return await dial(ordered[0])

    resolved_stagger = HAPPY_EYEBALLS_STAGGER_DELAY if stagger_delay is None else stagger_delay
    max_conc = max(1, HAPPY_EYEBALLS_MAX_IN_FLIGHT if max_in_flight is None else max_in_flight)
    next_idx = 0
    in_flight: set[asyncio.Task[T]] = set()
    losing_conns: list[T] = []
    winner: T | None = None
    winner_handed_off = False
    last_exc: Exception | None = None

    def _start_next() -> None:
        nonlocal next_idx
        target = ordered[next_idx]
        next_idx += 1
        in_flight.add(asyncio.create_task(dial(target)))

    async def _drain_conns(conns: list[T]) -> None:
        while conns:
            conn = conns.pop(0)
            with contextlib.suppress(Exception):
                await close_conn(conn)

    try:
        async with asyncio.timeout(timeout):
            _start_next()
            while in_flight or next_idx < len(ordered):
                if not in_flight:
                    _start_next()
                can_launch_more = next_idx < len(ordered) and len(in_flight) < max_conc
                wait_timeout = resolved_stagger if can_launch_more else None
                done, pending = await asyncio.wait(
                    in_flight,
                    timeout=wait_timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                in_flight = set(pending)
                for task in done:
                    if task.cancelled():
                        continue
                    exc = task.exception()
                    if exc is not None:
                        if isinstance(exc, Exception):
                            last_exc = exc
                        else:
                            raise exc
                        continue
                    conn = task.result()
                    if winner is None:
                        winner = conn
                    else:
                        losing_conns.append(conn)
                if winner is not None:
                    winner_handed_off = True
                    return winner
                if next_idx < len(ordered) and len(in_flight) < max_conc:
                    _start_next()
    finally:
        if winner is not None and not winner_handed_off:
            losing_conns.append(winner)
            winner = None
        for task in in_flight:
            if not task.done():
                task.cancel()
        try:
            if in_flight:
                results = await asyncio.gather(*in_flight, return_exceptions=True)
                in_flight.clear()
                for res in results:
                    if not isinstance(res, BaseException):
                        losing_conns.append(res)
            await _drain_conns(losing_conns)
        except BaseException:
            if winner is not None:
                losing_conns.append(winner)
                winner = None
            for task in in_flight:
                if task.done() and not task.cancelled() and task.exception() is None:
                    losing_conns.append(task.result())
            in_flight.clear()
            await _drain_conns(losing_conns)
            raise

    assert last_exc is not None
    raise last_exc


async def _close_stream_pair(pair: tuple[asyncio.StreamReader, asyncio.StreamWriter]) -> None:
    _, writer = pair
    with contextlib.suppress(Exception):
        writer.close()
        await writer.wait_closed()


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
    if not host:
        raise CdnConnectError(f"Missing proxy host in URL: {proxy_url!r}")
    port = parsed.port
    if not port:
        if scheme.startswith("socks"):
            port = 1080
        elif scheme == "https":
            port = 443
        else:
            port = 3128
    username = unquote(parsed.username) if parsed.username is not None else None
    password = unquote(parsed.password) if parsed.password is not None else None
    return scheme, host, port, username, password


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


async def _socks5_handshake(
    writer,
    reader,
    target_host,
    target_port,
    timeout,
    *,
    username: str | None = None,
    password: str | None = None,
):
    has_auth = username is not None or password is not None
    async with asyncio.timeout(timeout):
        if has_auth:
            writer.write(b"\x05\x02\x00\x02")
        else:
            writer.write(b"\x05\x01\x00")
        await writer.drain()
        resp = await reader.readexactly(2)
        if resp[0] != 5:
            raise CdnConnectError(f"SOCKS5: bad version {resp[0]}")
        if resp[1] == 2 and has_auth:
            u_bytes = (username or "").encode("utf-8")
            p_bytes = (password or "").encode("utf-8")
            if len(u_bytes) > 255 or len(p_bytes) > 255:
                raise CdnConnectError("SOCKS5: credentials exceed 255 bytes")
            writer.write(b"\x01" + bytes([len(u_bytes)]) + u_bytes + bytes([len(p_bytes)]) + p_bytes)
            await writer.drain()
            auth_resp = await reader.readexactly(2)
            if auth_resp[0] != 1 or auth_resp[1] != 0:
                raise CdnConnectError(f"SOCKS5: auth failed status {auth_resp[1]}")
        elif resp[1] != 0:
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


async def _socks4_handshake(
    writer,
    reader,
    target_host,
    target_port,
    timeout,
    *,
    resolve_remotely: bool = True,
    userid: str | None = None,
):
    uid_bytes = (userid or "").encode("utf-8")
    if b"\x00" in uid_bytes:
        raise CdnProtocolError("Invalid NUL byte in SOCKS4 userid")

    domain_suffix = b""
    try:
        ip_obj = ipaddress.ip_address(target_host)
    except ValueError:
        if resolve_remotely:
            dst_ip = b"\x00\x00\x00\x01"
            domain_suffix = target_host.encode("idna") + b"\x00"
        else:
            addr_infos = await asyncio.to_thread(
                socket.getaddrinfo,
                target_host,
                target_port,
                socket.AF_INET,
                socket.SOCK_STREAM,
            )
            dst_ip = None
            for info in addr_infos:
                sockaddr = info[4] if len(info) > 4 else None
                if sockaddr and is_public_ip(sockaddr[0]):
                    dst_ip = ipaddress.IPv4Address(sockaddr[0]).packed
                    break
            if dst_ip is None:
                raise CdnConnectError(f"SOCKS4: no public IPv4 address for {target_host}") from None
    else:
        if not isinstance(ip_obj, ipaddress.IPv4Address):
            raise CdnConnectError("SOCKS4 does not support IPv6 targets")
        dst_ip = ip_obj.packed

    msg = b"\x04\x01" + target_port.to_bytes(2, "big") + dst_ip + uid_bytes + b"\x00" + domain_suffix
    async with asyncio.timeout(timeout):
        writer.write(msg)
        await writer.drain()
        resp = await reader.readexactly(8)
        if resp[0] != 0:
            raise CdnConnectError(f"SOCKS4: bad reply version {resp[0]}")
        if resp[1] != 0x5A:
            raise CdnConnectError(f"SOCKS4: connect failed status {resp[1]}")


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


async def _http_connect_tunnel(
    writer,
    reader,
    target_host,
    target_port,
    timeout,
    *,
    username: str | None = None,
    password: str | None = None,
):
    if not target_host:
        raise CdnProtocolError("Empty HTTP CONNECT target host")
    _validate_http_field(str(target_host), allow_space=False, allow_colon=True, label="tunnel target")
    connect_host = format_host_literal(str(target_host))
    auth_header = ""
    if username is not None or password is not None:
        token = base64.b64encode(f"{username or ''}:{password or ''}".encode()).decode("ascii")
        auth_header = f"Proxy-Authorization: Basic {token}\r\n"
    req = (
        f"CONNECT {connect_host}:{target_port} HTTP/1.1\r\n"
        f"Host: {connect_host}:{target_port}\r\n"
        f"{auth_header}"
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


_MAX_INTERIM_RESPONSES = 10


def parse_transfer_encodings(raw_value: str | None) -> tuple[str, ...]:
    if raw_value is None:
        return ()
    return tuple(tok.strip().lower() for tok in str(raw_value).split(",") if tok.strip())


def is_supported_chunked_transfer(codings: tuple[str, ...]) -> bool:
    return bool(codings) and codings[-1] == "chunked" and all(c == "identity" for c in codings[:-1])


async def _read_line(reader):
    try:
        return await reader.readline()
    except (ValueError, asyncio.LimitOverrunError) as exc:
        raise CdnProtocolError(f"CDN response line exceeds buffer limit: {exc}") from exc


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
        self._headers = headers or {}
        self._proxy_url = proxy_url
        self._read_chunk_size = read_chunk_size
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._host, self._port, self._path, self._use_tls = _parse_cdn_url(url)
        if proxy_url:
            self._pinned_ips: tuple[str, ...] | None = None
        elif pinned_ips is not None:
            self._pinned_ips = tuple(pinned_ips)
        else:
            self._pinned_ips = get_pinned_ips(self._host)
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._connected = False
        self._keep_alive_allowed = True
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
        if self._proxy_url:
            async with asyncio.timeout(self._connect_timeout):
                try:
                    proxy_scheme, proxy_host, proxy_port, proxy_user, proxy_pass = _parse_proxy_url(self._proxy_url)
                    if proxy_scheme == "https":
                        self._reader, self._writer = await asyncio.open_connection(
                            proxy_host, proxy_port, ssl=_TLS_CONTEXT, server_hostname=proxy_host
                        )
                    else:
                        self._reader, self._writer = await asyncio.open_connection(proxy_host, proxy_port)

                    if proxy_scheme in ("socks5", "socks5h"):
                        await _socks5_handshake(
                            self._writer,
                            self._reader,
                            self._host,
                            self._port,
                            self._connect_timeout,
                            username=proxy_user,
                            password=proxy_pass,
                        )
                    elif proxy_scheme in ("socks4", "socks4a"):
                        await _socks4_handshake(
                            self._writer,
                            self._reader,
                            self._host,
                            self._port,
                            self._connect_timeout,
                            resolve_remotely=True,
                            userid=proxy_user,
                        )
                    elif proxy_scheme in ("http", "https"):
                        await _http_connect_tunnel(
                            self._writer,
                            self._reader,
                            self._host,
                            self._port,
                            self._connect_timeout,
                            username=proxy_user,
                            password=proxy_pass,
                        )
                    else:
                        raise CdnConnectError(f"Unsupported proxy scheme: {proxy_scheme}")

                    if self._use_tls:
                        await self._writer.start_tls(_TLS_CONTEXT, server_hostname=self._host)
                    self._connected = True
                    return
                except BaseException:
                    await self._discard_partial_writer()
                    raise

        ctx = _TLS_CONTEXT if self._use_tls else None
        server_hostname = self._host if ctx else None

        async def _dial_direct(target: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            return await asyncio.open_connection(target, self._port, ssl=ctx, server_hostname=server_hostname)

        if self._pinned_ips is not None:
            if not self._pinned_ips:
                raise CdnConnectError("No pinned IP addresses available")
            self._reader, self._writer = await dial_happy_eyeballs(
                self._pinned_ips,
                _dial_direct,
                close_conn=_close_stream_pair,
                timeout=self._connect_timeout,
            )
            self._connected = True
            return

        async with asyncio.timeout(self._connect_timeout):
            self._reader, self._writer = await _dial_direct(self._host)
        self._connected = True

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
        if not cdn_conn_is_live(self, allow_buffered=True):
            raise CdnProtocolError("Connection is not reusable for keep-alive")
        if path is not None:
            self._path = path
        self._headers = dict(headers)
        await self.send_request()
        return await self.read_response_headers()

    async def read_response_headers(self) -> CdnResponse:
        header_timeout = self._read_timeout if self._read_timeout is not None else self._connect_timeout
        self._keep_alive_allowed = True

        try:
            async with asyncio.timeout(header_timeout):
                interim_count = 0
                while True:
                    resp = CdnResponse()
                    status_line = await _read_line(self._reader)
                    parts = status_line.strip().split(b" ", maxsplit=2)
                    if len(parts) < 2:
                        raise CdnProtocolError(f"Bad status line: {status_line!r}")
                    try:
                        resp.http_version = parts[0].decode("ascii")
                    except UnicodeDecodeError as e:
                        raise CdnProtocolError(f"Bad HTTP version: {parts[0]!r}") from e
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
                            kl = k.lower()
                            if kl == "transfer-encoding" and kl in resp.headers:
                                existing = resp.headers[kl]
                                if existing and v:
                                    resp.headers[kl] = f"{existing}, {v}"
                                elif v:
                                    resp.headers[kl] = v
                            else:
                                resp.headers[kl] = v

                    if 100 <= resp.status_code < 200 and resp.status_code != 101:
                        interim_count += 1
                        if interim_count > _MAX_INTERIM_RESPONSES:
                            raise CdnProtocolError(f"Too many interim 1xx responses ({interim_count})")
                        continue
                    break
        except TimeoutError as e:
            raise CdnTimeoutError("Response header read timeout") from e

        self._response = resp
        return resp

    async def iter_chunks(self):
        status = self._response.status_code
        if (100 <= status < 200) or status in (204, 304):
            return

        has_te = "transfer-encoding" in self._response.headers
        content_length = self._response.headers.get("content-length")

        if has_te:
            if content_length is not None:
                self._keep_alive_allowed = False
            codings = parse_transfer_encodings(self._response.headers.get("transfer-encoding"))
            if codings and codings[-1] == "chunked":
                if not is_supported_chunked_transfer(codings):
                    self._keep_alive_allowed = False
                    raise CdnProtocolError(
                        f"Unsupported Transfer-Encoding: {self._response.headers.get('transfer-encoding')!r}"
                    )
                while True:
                    try:
                        async with asyncio.timeout(self._read_timeout):
                            line = await _read_line(self._reader)
                    except TimeoutError as e:
                        raise CdnTimeoutError("Read timeout on chunk size line") from e
                    if line == b"":
                        raise CdnProtocolError("Connection closed prematurely before receiving final chunk")
                    hex_len = line.strip().split(b";")[0].strip()
                    if not hex_len:
                        continue
                    if hex_len[:1] in (b"-", b"+"):
                        raise CdnProtocolError(f"Bad chunk size: {hex_len!r}")
                    try:
                        chunk_size = int(hex_len, 16)
                    except ValueError as e:
                        raise CdnProtocolError(f"Bad chunk size: {hex_len!r}") from e
                    if chunk_size < 0:
                        raise CdnProtocolError(f"Bad chunk size: {hex_len!r}")
                    if chunk_size == 0:
                        while True:
                            try:
                                async with asyncio.timeout(self._read_timeout):
                                    trailer = await _read_line(self._reader)
                            except TimeoutError as e:
                                raise CdnTimeoutError("Read timeout on chunked trailer") from e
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
                    try:
                        async with asyncio.timeout(self._read_timeout):
                            await _read_line(self._reader)
                    except TimeoutError as e:
                        raise CdnTimeoutError("Read timeout on chunk terminator") from e
                return

            self._keep_alive_allowed = False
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
            return

        if content_length is not None and str(content_length).strip() != "":
            cl_str = str(content_length).strip()
            if cl_str[:1] in ("+", "-"):
                raise CdnProtocolError(f"Invalid Content-Length: {content_length!r}")
            try:
                remaining = int(cl_str)
            except ValueError as e:
                raise CdnProtocolError(f"Invalid Content-Length: {content_length!r}") from e
            if remaining < 0:
                raise CdnProtocolError(f"Invalid Content-Length: {content_length!r}")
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

        self._keep_alive_allowed = False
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
        writer = self._writer
        try:
            if writer:
                try:
                    writer.close()
                    async with asyncio.timeout(5.0):
                        await writer.wait_closed()
                except asyncio.CancelledError:
                    try:
                        writer.transport.abort()
                    except Exception:
                        pass
                    raise
                except Exception:
                    try:
                        writer.transport.abort()
                    except Exception:
                        pass
        finally:
            self._writer = None
            self._reader = None
            self._connected = False


_MAX_DISCARD_CLOSE_TASKS = 64
discard_close_tasks: set[asyncio.Task] = set()


def _abort_conn_transport(conn) -> None:
    if isinstance(conn, CdnConnection):
        writer = conn._writer
    else:
        conn_dict = getattr(conn, "__dict__", None)
        writer = (conn_dict.get("_writer") or conn_dict.get("writer")) if isinstance(conn_dict, dict) else None
        if writer is None:
            writer = getattr(conn, "_writer", None) or getattr(conn, "writer", None)
    if writer is not None:
        transport = getattr(writer, "transport", None)
        aborted = False
        if transport is not None and callable(getattr(transport, "abort", None)):
            try:
                transport.abort()
                aborted = True
            except Exception:
                pass
        if not aborted:
            try:
                writer.close()
            except Exception:
                pass
    if isinstance(conn, CdnConnection):
        conn._writer = None
        conn._reader = None
        conn._connected = False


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
        if len(discard_close_tasks) >= _MAX_DISCARD_CLOSE_TASKS:
            _abort_conn_transport(conn)
            return
        task = loop.create_task(quiet_close_conn(conn))
        discard_close_tasks.add(task)
        task.add_done_callback(discard_close_tasks.discard)
    else:
        try:
            loop.call_soon_threadsafe(schedule_discarded_conn_close, loop, conn)
        except RuntimeError:
            _abort_conn_transport(conn)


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


def url_pool_key(url: str, proxy_url: str | None) -> tuple[str, str]:
    return (proxy_url or "", url)


def url_request_path(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    return path


def origin_pool_key(url: str, proxy_url: str | None) -> tuple[str, str, str, int] | None:
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return (proxy_url or "", scheme, host, port)


def cdn_conn_is_live(conn, *, allow_buffered: bool = False) -> bool:
    if conn is None or not getattr(conn, "_connected", True):
        return False
    if not getattr(conn, "_keep_alive_allowed", True):
        return False
    writer = getattr(conn, "_writer", None)
    if writer is not None and writer.is_closing() is True:
        return False
    reader = getattr(conn, "_reader", None)
    if reader is not None:
        if reader.at_eof() is True:
            return False
        if not allow_buffered:
            buf = getattr(reader, "_buffer", None)
            if isinstance(buf, (bytes, bytearray, memoryview)) and len(buf) > 0:
                return False
    return True


@dataclass(slots=True)
class _KeepAliveLoopPool:
    entries: dict[Hashable, list[tuple[float, object]]] = field(default_factory=dict)
    expiring: list[object] = field(default_factory=list)
    reaper: asyncio.Task | None = None
    closed: bool = False


class CdnKeepAlivePool:
    """Bounded, loop-scoped HTTP/1.1 keep-alive pool for CDN connections."""

    def __init__(
        self,
        *,
        key_fn: Callable[[str, str | None], Hashable | None] = origin_pool_key,
        max_per_key: int = 4,
        max_total: int = 16,
        ttl: float = 25.0,
    ):
        self._key_fn = key_fn
        self._max_per_key = max_per_key
        self._max_total = max_total
        self._ttl = ttl
        self._pools: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _KeepAliveLoopPool] = (
            weakref.WeakKeyDictionary()
        )

    def _prune_closed_loops(self) -> None:
        for lp in [k for k in list(self._pools) if k.is_closed()]:
            stale_pool = self._pools.pop(lp, None)
            if stale_pool is not None:
                stale_pool.closed = True
                conns = [conn for bucket in stale_pool.entries.values() for _, conn in bucket] + list(
                    stale_pool.expiring
                )
                stale_pool.entries.clear()
                stale_pool.expiring.clear()
                for conn in conns:
                    schedule_discarded_conn_close(lp, conn)

    def _get_loop_pool(self, *, create: bool) -> _KeepAliveLoopPool | None:
        self._prune_closed_loops()
        loop = asyncio.get_running_loop()
        pool = self._pools.get(loop)
        if pool is None and create:
            pool = _KeepAliveLoopPool()
            self._pools[loop] = pool
        return pool

    async def _close_conns_safely(self, conns: list[object], loop: asyncio.AbstractEventLoop) -> None:
        idx = 0
        try:
            while idx < len(conns):
                conn = conns[idx]
                idx += 1
                await quiet_close_conn(conn)
        except BaseException:
            for remaining in conns[max(0, idx - 1) :]:
                schedule_discarded_conn_close(loop, remaining)
            raise

    async def take(self, url: str, proxy_url: str | None):
        key = self._key_fn(url, proxy_url)
        if key is None:
            return None
        pool = self._get_loop_pool(create=False)
        if pool is None or pool.closed:
            return None
        bucket = pool.entries.get(key)
        if not bucket:
            return None
        now = time.monotonic()
        stale: list[object] = []
        chosen = None
        while bucket:
            banked_at, conn = bucket.pop()
            if now - banked_at > self._ttl or not cdn_conn_is_live(conn):
                stale.append(conn)
                continue
            chosen = conn
            break
        if not bucket:
            pool.entries.pop(key, None)
        if stale:
            loop = asyncio.get_running_loop()
            for stale_conn in stale:
                schedule_discarded_conn_close(loop, stale_conn)
        return chosen

    async def give(self, url: str, proxy_url: str | None, conn) -> None:
        loop = asyncio.get_running_loop()
        key = self._key_fn(url, proxy_url)
        if key is None or self._max_total <= 0 or self._max_per_key <= 0 or not cdn_conn_is_live(conn):
            schedule_discarded_conn_close(loop, conn)
            return
        pool = self._get_loop_pool(create=True)
        if pool is None or pool.closed:
            schedule_discarded_conn_close(loop, conn)
            return

        to_close: list[object] = []
        bucket = pool.entries.setdefault(key, [])
        bucket.append((time.monotonic(), conn))
        while len(bucket) > self._max_per_key:
            to_close.append(bucket.pop(0)[1])

        total = sum(len(b) for b in pool.entries.values())
        while total > self._max_total:
            oldest_key = min(pool.entries, key=lambda k: pool.entries[k][0][0])
            oldest_bucket = pool.entries[oldest_key]
            to_close.append(oldest_bucket.pop(0)[1])
            if not oldest_bucket:
                pool.entries.pop(oldest_key, None)
            total -= 1

        if pool.reaper is None or pool.reaper.done():
            pool.reaper = loop.create_task(self._reap(pool))

        for evicted in to_close:
            schedule_discarded_conn_close(loop, evicted)

    async def _reap(self, pool: _KeepAliveLoopPool) -> None:
        loop = asyncio.get_running_loop()
        while pool.entries and not pool.closed:
            try:
                await asyncio.sleep(self._ttl)
            except asyncio.CancelledError:
                return
            cutoff = time.monotonic() - self._ttl
            expired: list[object] = []
            for key in list(pool.entries):
                bucket = pool.entries[key]
                kept: list[tuple[float, object]] = []
                for banked_at, conn in bucket:
                    if banked_at < cutoff or not cdn_conn_is_live(conn):
                        expired.append(conn)
                    else:
                        kept.append((banked_at, conn))
                if kept:
                    pool.entries[key] = kept
                else:
                    pool.entries.pop(key, None)
            if expired:
                pool.expiring.extend(expired)
                try:
                    for old_conn in expired:
                        await quiet_close_conn(old_conn)
                        with contextlib.suppress(ValueError):
                            pool.expiring.remove(old_conn)
                except asyncio.CancelledError:
                    if not pool.closed:
                        for remaining in list(pool.expiring):
                            schedule_discarded_conn_close(loop, remaining)
                        pool.expiring.clear()
                    return

    async def close_all(self) -> None:
        self._prune_closed_loops()
        loop = asyncio.get_running_loop()
        pool = self._pools.pop(loop, None)
        if pool is None:
            return
        pool.closed = True
        reaper = pool.reaper
        pool.reaper = None
        if reaper is not None and not reaper.done():
            reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reaper
        conns = [conn for bucket in pool.entries.values() for _, conn in bucket] + list(pool.expiring)
        pool.entries.clear()
        pool.expiring.clear()
        if conns:
            await self._close_conns_safely(conns, loop)
