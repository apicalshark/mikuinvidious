from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable
from typing import Any

_UNSET = object()


class FakeApi:
    _handler: Callable[[FakeApi], Any] | None = None
    _responses: Iterable[Any] | None = None
    _response: Any = _UNSET
    _calls: list[FakeApi] | None = None

    def __init__(self, url: str = "", *args: Any, **kwargs: Any):
        self.url = url
        raw_method = args[0] if args else kwargs.get("method", "GET")
        self.method = raw_method.upper() if isinstance(raw_method, str) else raw_method
        self.args = args
        self.params: dict[str, Any] = dict(kwargs.get("params") or {})
        self.data: dict[str, Any] = dict(kwargs.get("data") or {})
        self.kwargs: dict[str, Any] = dict(kwargs)

    def update_params(self, **kwargs: Any) -> FakeApi:
        self.params.update(kwargs)
        return self

    def update_data(self, **kwargs: Any) -> FakeApi:
        self.data.update(kwargs)
        return self

    async def request(self, raw: bool = False, byte: bool = False) -> Any:
        if self._calls is not None:
            self._calls.append(self)
        if self._handler is not None:
            res = self._handler(self)
            return await res if inspect.isawaitable(res) else res
        if self._responses is not None:
            item = next(iter(self._responses))
            return _resolve_outcome(item)
        if self._response is not _UNSET:
            return _resolve_outcome(self._response)
        return {}

    @property
    async def result(self) -> Any:
        return await self.request()

    @classmethod
    def factory(
        cls,
        *,
        response: Any = _UNSET,
        responses: Iterable[Any] | None = None,
        handler: Callable[[FakeApi], Any] | None = None,
    ) -> type[FakeApi]:
        calls: list[FakeApi] = []
        response_iter = iter(responses) if responses is not None else None

        class _ConfiguredFakeApi(cls):
            _handler = staticmethod(handler) if handler is not None else None
            _responses = response_iter
            _response = response
            _calls = calls

        _ConfiguredFakeApi.calls = calls
        return _ConfiguredFakeApi


def _resolve_outcome(outcome: Any) -> Any:
    if isinstance(outcome, BaseException):
        raise outcome
    if isinstance(outcome, type) and issubclass(outcome, BaseException):
        raise outcome()
    return outcome
