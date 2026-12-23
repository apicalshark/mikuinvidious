from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any

from miku.media.stream import CdnResponse

_UNSET = object()


def make_cdn_response(
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    *,
    http_version: str = "HTTP/1.1",
    reason: str = "",
) -> CdnResponse:
    resp = CdnResponse()
    resp.status_code = status_code
    resp.headers = dict(headers or {})
    resp.http_version = http_version
    resp.reason = reason
    return resp


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class FakeCdnConnection:
    def __init__(
        self,
        url: str = "",
        headers: dict[str, Any] | None = None,
        proxy_url: str | None = None,
        read_chunk_size: int = 64 * 1024,
        connect_timeout: float = 15.0,
        read_timeout: float | None = None,
        pinned_ips: tuple[str, ...] | list[str] | None = None,
        *,
        status_code: int = 200,
        response_headers: dict[str, str] | None = None,
        http_version: str = "HTTP/1.1",
        reason: str = "",
        chunks: Iterable[Any] = (),
        debug_body: bytes = b"",
        connected: bool = False,
        reader: Any = None,
        writer: Any = None,
        close_delay: float | None = None,
        next_response: Any = _UNSET,
        next_responses: Iterable[Any] | None = None,
        on_init: Callable[[FakeCdnConnection], None] | None = None,
        on_connect: Callable[[FakeCdnConnection], Any] | None = None,
        on_send_request: Callable[[FakeCdnConnection], Any] | None = None,
        on_read_response_headers: Callable[[FakeCdnConnection], Any] | None = None,
        on_iter_chunks: Callable[[FakeCdnConnection], AsyncIterator[bytes]] | None = None,
        on_next_request: Callable[[FakeCdnConnection, dict[str, Any], str | None], Any] | None = None,
        on_read_debug_body: Callable[[FakeCdnConnection], Any] | None = None,
        on_close: Callable[[FakeCdnConnection], Any] | None = None,
    ):
        self.url = url
        self.headers: dict[str, Any] = dict(headers or {})
        self.proxy_url = proxy_url
        self.read_chunk_size = read_chunk_size
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.pinned_ips = tuple(pinned_ips) if pinned_ips is not None else None
        self._url = url
        self._headers = self.headers
        self._proxy_url = proxy_url
        self._path = ""
        self._connected = connected
        self._reader = reader
        self._writer = writer
        self._response = make_cdn_response(status_code, response_headers, http_version=http_version, reason=reason)
        self._status_code = status_code
        self._response_headers = dict(response_headers or {})
        self._http_version = http_version
        self._reason = reason
        self._chunks: list[Any] = list(chunks)
        self._debug_body = debug_body
        self._close_delay = close_delay
        self._next_response = next_response
        self._next_responses = iter(next_responses) if next_responses is not None else None
        self._on_connect = on_connect
        self._on_send_request = on_send_request
        self._on_read_response_headers = on_read_response_headers
        self._on_iter_chunks = on_iter_chunks
        self._on_next_request = on_next_request
        self._on_read_debug_body = on_read_debug_body
        self._on_close = on_close
        self.closed = False
        self.close_calls = 0
        self.next_paths: list[str | None] = []
        self.next_headers: list[dict[str, Any]] = []
        if on_init is not None:
            on_init(self)

    async def connect(self) -> None:
        if self._on_connect is not None:
            await _maybe_await(self._on_connect(self))
        self._connected = True

    async def send_request(self) -> None:
        if self._on_send_request is not None:
            await _maybe_await(self._on_send_request(self))

    async def read_response_headers(self) -> CdnResponse:
        if self._on_read_response_headers is not None:
            resp = await _maybe_await(self._on_read_response_headers(self))
        else:
            resp = make_cdn_response(
                self._status_code,
                self._response_headers,
                http_version=self._http_version,
                reason=self._reason,
            )
        self._response = resp
        return resp

    async def iter_chunks(self) -> AsyncIterator[bytes]:
        if self._on_iter_chunks is not None:
            async for chunk in self._on_iter_chunks(self):
                yield chunk
            return
        for item in self._chunks:
            if isinstance(item, BaseException):
                raise item
            if isinstance(item, type) and issubclass(item, BaseException):
                raise item()
            yield item

    async def next_request(self, headers: dict[str, Any], *, path: str | None = None) -> Any:
        self.next_headers.append(dict(headers))
        self.next_paths.append(path)
        if path is not None:
            self._path = path
        self._headers = dict(headers)
        if self._on_next_request is not None:
            return await _maybe_await(self._on_next_request(self, headers, path))
        if self._next_responses is not None:
            item = next(self._next_responses)
            if isinstance(item, BaseException):
                raise item
            if isinstance(item, type) and issubclass(item, BaseException):
                raise item()
            if isinstance(item, tuple) and len(item) == 2:
                rh, new_chunks = item
                self._chunks = list(new_chunks)
                self._response = rh
                return rh
            self._response = item
            return item
        if self._next_response is not _UNSET:
            if isinstance(self._next_response, BaseException):
                raise self._next_response
            if isinstance(self._next_response, type) and issubclass(self._next_response, BaseException):
                raise self._next_response()
            self._response = self._next_response
            return self._next_response
        await self.send_request()
        return await self.read_response_headers()

    async def read_debug_body(self, max_bytes: int = 2048, timeout: float = 5.0) -> bytes:
        if self._on_read_debug_body is not None:
            return await _maybe_await(self._on_read_debug_body(self))
        return self._debug_body[:max_bytes]

    async def close(self) -> None:
        self.close_calls += 1
        if self._close_delay is not None:
            await asyncio.sleep(self._close_delay)
        if self._on_close is not None:
            await _maybe_await(self._on_close(self))
        self._connected = False
        self.closed = True

    @classmethod
    def factory(cls, **defaults: Any) -> type[FakeCdnConnection]:
        instances: list[FakeCdnConnection] = []

        class _ConfiguredFakeCdnConnection(cls):
            def __init__(
                self,
                url: str = "",
                headers: dict[str, Any] | None = None,
                proxy_url: str | None = None,
                read_chunk_size: int = 64 * 1024,
                connect_timeout: float = 15.0,
                read_timeout: float | None = None,
                pinned_ips: tuple[str, ...] | list[str] | None = None,
                **overrides: Any,
            ):
                merged = {**defaults, **overrides}
                super().__init__(
                    url=url,
                    headers=headers,
                    proxy_url=proxy_url,
                    read_chunk_size=read_chunk_size,
                    connect_timeout=connect_timeout,
                    read_timeout=read_timeout,
                    pinned_ips=pinned_ips,
                    **merged,
                )
                instances.append(self)

        _ConfiguredFakeCdnConnection.instances = instances
        return _ConfiguredFakeCdnConnection
