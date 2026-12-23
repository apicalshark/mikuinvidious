from __future__ import annotations

from collections.abc import Iterable
from typing import Any


class FakePipeline:
    def __init__(self, parent: FakeRedis, *, transaction: bool = True) -> None:
        self.parent = parent
        self.transaction = transaction
        self.commands: list[tuple[str, str, Any, int | None]] = []
        self.executed = False

    def set(self, key: str, value: Any, ex: int | None = None) -> FakePipeline:
        self.commands.append(("set", key, value, ex))
        return self

    def setex(self, key: str, ttl: int, value: Any) -> FakePipeline:
        self.commands.append(("setex", key, value, ttl))
        return self

    async def __aenter__(self) -> FakePipeline:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def execute(self) -> list[bool]:
        self.executed = True
        self.parent.pipeline_executes += 1
        self.parent.pipeline_batch_sizes.append(len(self.commands))
        for _op, key, value, ex in self.commands:
            self.parent.store[key] = value
            self.parent.ttls[key] = ex
        return [True] * len(self.commands)


class FakeRedis:
    def __init__(
        self,
        initial_store: dict[str, Any] | None = None,
        *,
        error: BaseException | type[BaseException] | None = None,
    ) -> None:
        self.store: dict[str, Any] = dict(initial_store) if initial_store is not None else {}
        self.ttls: dict[str, int | None] = {}
        self.error = error
        self.get_calls = 0
        self.set_calls = 0
        self.pipeline_calls = 0
        self.pipeline_executes = 0
        self.pipeline_batch_sizes: list[int] = []
        self.pipeline_flags: list[bool] = []
        self.pipelines: list[FakePipeline] = []
        self.deleted: list[str] = []

    def _maybe_raise(self) -> None:
        if self.error is None:
            return
        if isinstance(self.error, type):
            raise self.error()
        raise self.error

    async def get(self, key: str) -> Any:
        self.get_calls += 1
        self._maybe_raise()
        return self.store.get(key)

    async def set(self, key: str, value: Any, ex: int | None = None) -> bool:
        self.set_calls += 1
        self._maybe_raise()
        self.store[key] = value
        self.ttls[key] = ex
        return True

    async def setex(self, key: str, ttl: int, value: Any) -> bool:
        self.set_calls += 1
        self._maybe_raise()
        self.store[key] = value
        self.ttls[key] = ttl
        return True

    async def mget(self, keys: Iterable[str]) -> list[Any]:
        self.get_calls += 1
        self._maybe_raise()
        return [self.store.get(key) for key in keys]

    async def delete(self, *keys: str) -> int:
        self._maybe_raise()
        removed = 0
        for key in keys:
            self.deleted.append(key)
            if key in self.store:
                del self.store[key]
                self.ttls.pop(key, None)
                removed += 1
        return removed

    def pipeline(self, transaction: bool = True) -> FakePipeline:
        self.pipeline_calls += 1
        self.pipeline_flags.append(transaction)
        self._maybe_raise()
        pipe = FakePipeline(self, transaction=transaction)
        self.pipelines.append(pipe)
        return pipe
