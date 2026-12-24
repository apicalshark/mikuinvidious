"""Shared fake HTTP response/client doubles for unit tests."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any


class FakeHttpResponse:
    """Minimal httpx-like response double for unit tests."""

    def __init__(
        self,
        status_code: int = 200,
        *,
        headers: dict[str, Any] | None = None,
        content: bytes = b"",
        text: str = "",
        json_data: Any = None,
        url: str = "",
    ) -> None:
        self.status_code = status_code
        self.headers = dict(headers) if headers is not None else {}
        self.content = content
        self.text = text
        self._json_data = json_data
        self.url = url

    def json(self) -> Any:
        return self._json_data

    async def aclose(self) -> None:
        return None


class FakeHttpClient:
    """Minimal async HTTP client double supporting request() and build_request()/send()."""

    def __init__(
        self,
        *,
        response: FakeHttpResponse | None = None,
        request_handler: Callable[..., Any] | None = None,
        send_handler: Callable[..., Any] | None = None,
    ) -> None:
        self._response = response
        self._request_handler = request_handler
        self._send_handler = send_handler
        self.calls: list[dict[str, Any]] = []

    async def request(self, method: str | None = None, url: str | None = None, **kwargs: Any) -> Any:
        self.calls.append({"method": method, "url": url, **kwargs})
        if self._request_handler is not None:
            result = self._request_handler(method, url, **kwargs)
            if inspect.isawaitable(result):
                return await result
            return result
        return self._response

    def build_request(self, method: str, url: str, headers: Any = None) -> tuple[str, str, Any]:
        return (method, url, headers)

    async def send(self, req: Any, follow_redirects: bool = True, **kwargs: Any) -> Any:
        self.calls.append({"req": req, "follow_redirects": follow_redirects, **kwargs})
        if self._send_handler is not None:
            result = self._send_handler(req, follow_redirects=follow_redirects, **kwargs)
            if inspect.isawaitable(result):
                return await result
            return result
        return self._response


class FakeStreamResponse:
    """Minimal async context-manager streaming HTTP response double."""

    def __init__(
        self,
        status_code: int = 200,
        *,
        headers: dict[str, Any] | None = None,
        chunks: Iterable[bytes] = (),
    ) -> None:
        self.status_code = status_code
        self.headers = dict(headers) if headers is not None else {}
        self._chunks = list(chunks)

    async def __aenter__(self) -> FakeStreamResponse:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    async def aiter_bytes(self, chunk_size: int = 16384) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


class FakeStreamClient:
    """Minimal async streaming HTTP client double."""

    def __init__(self, handler: Callable[..., Any]) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def stream(
        self,
        method: str,
        url: str,
        headers: Any = None,
        follow_redirects: bool = True,
        **kwargs: Any,
    ) -> Any:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "follow_redirects": follow_redirects,
                **kwargs,
            }
        )
        return self._handler(method, url, headers=headers, follow_redirects=follow_redirects, **kwargs)
