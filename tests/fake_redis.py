from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Iterable
from typing import Any

from redis.asyncio import Redis


@unittest.skipUnless(shutil.which("redis-server"), "redis-server required")
class RedisServerTestCase(unittest.IsolatedAsyncioTestCase):
    redis_decode_responses: bool = False

    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = f"{self.tmp.name}/redis.sock"
        self.proc = subprocess.Popen(
            ["redis-server", "--port", "0", "--unixsocket", self.sock, "--save", "", "--appendonly", "no"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.redis = Redis(unix_socket_path=self.sock, decode_responses=self.redis_decode_responses)

        for _ in range(100):
            try:
                await self.redis.ping()
                break
            except OSError:
                await asyncio.sleep(0.01)
        else:
            self.fail("Redis did not start")

    async def asyncTearDown(self) -> None:
        await self.redis.aclose()
        self.proc.terminate()
        self.proc.wait(timeout=5)
        self.tmp.cleanup()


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
        self.parent._maybe_raise_write()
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
        write_error: BaseException | type[BaseException] | None = None,
    ) -> None:
        self.store: dict[str, Any] = dict(initial_store) if initial_store is not None else {}
        self.ttls: dict[str, int | None] = {}
        self.error = error
        self.write_error = write_error
        self.get_calls = 0
        self.mget_calls = 0
        self.mget_keys: list[list[str]] = []
        self.set_calls = 0
        self.setex_calls = 0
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

    def _maybe_raise_write(self) -> None:
        if self.write_error is None:
            return
        if isinstance(self.write_error, type):
            raise self.write_error()
        raise self.write_error

    async def get(self, key: str) -> Any:
        self.get_calls += 1
        self._maybe_raise()
        return self.store.get(key)

    async def set(self, key: str, value: Any, ex: int | None = None) -> bool:
        self.set_calls += 1
        self._maybe_raise()
        self._maybe_raise_write()
        self.store[key] = value
        self.ttls[key] = ex
        return True

    async def setex(self, key: str, ttl: int, value: Any) -> bool:
        self.set_calls += 1
        self.setex_calls += 1
        self._maybe_raise()
        self._maybe_raise_write()
        self.store[key] = value
        self.ttls[key] = ttl
        return True

    async def mget(self, keys: Iterable[str]) -> list[Any]:
        self.mget_calls += 1
        key_list = list(keys)
        self.mget_keys.append(key_list)
        self._maybe_raise()
        return [self.store.get(key) for key in key_list]

    async def delete(self, *keys: str) -> int:
        self._maybe_raise()
        self._maybe_raise_write()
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
