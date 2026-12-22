# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
import asyncio
import unittest

from miku.core.singleflight import Singleflight


class TestSingleflight(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sf = Singleflight()

    async def test_single_execution(self):
        call_count = 0

        async def work():
            nonlocal call_count
            call_count += 1
            await asyncio.sleep(0.01)
            return "ok"

        res = await self.sf.execute("k1", work)
        self.assertEqual(res, "ok")
        self.assertEqual(call_count, 1)
        self.assertFalse(self.sf.is_in_flight("k1"))
        self.assertEqual(self.sf.in_flight_count, 0)

    async def test_concurrent_coalescing(self):
        call_count = 0
        started = asyncio.Event()

        async def work():
            nonlocal call_count
            call_count += 1
            started.set()
            await asyncio.sleep(0.05)
            return {"data": 42}

        async def call_worker():
            return await self.sf.execute("k1", work)

        task1 = asyncio.create_task(call_worker())
        await started.wait()
        task2 = asyncio.create_task(call_worker())
        task3 = asyncio.create_task(call_worker())

        r1, r2, r3 = await asyncio.gather(task1, task2, task3)
        self.assertEqual(r1, {"data": 42})
        self.assertEqual(r2, {"data": 42})
        self.assertEqual(r3, {"data": 42})
        self.assertEqual(call_count, 1)
        self.assertFalse(self.sf.is_in_flight("k1"))

    async def test_distinct_keys_execute_independently(self):
        counts = {"a": 0, "b": 0}

        async def work(key):
            counts[key] += 1
            await asyncio.sleep(0.02)
            return f"val_{key}"

        r_a, r_b = await asyncio.gather(
            self.sf.execute("a", lambda: work("a")),
            self.sf.execute("b", lambda: work("b")),
        )
        self.assertEqual(r_a, "val_a")
        self.assertEqual(r_b, "val_b")
        self.assertEqual(counts["a"], 1)
        self.assertEqual(counts["b"], 1)

    async def test_subsequent_calls_re_execute(self):
        counter = 0

        async def work():
            nonlocal counter
            counter += 1
            return counter

        r1 = await self.sf.execute("k", work)
        r2 = await self.sf.execute("k", work)
        self.assertEqual(r1, 1)
        self.assertEqual(r2, 2)

    async def test_exception_propagation_to_waiters(self):
        call_count = 0
        started = asyncio.Event()

        class CustomError(Exception):
            pass

        async def failing_work():
            nonlocal call_count
            call_count += 1
            started.set()
            await asyncio.sleep(0.02)
            raise CustomError("upstream failed")

        task1 = asyncio.create_task(self.sf.execute("k_err", failing_work))
        await started.wait()
        task2 = asyncio.create_task(self.sf.execute("k_err", failing_work))

        with self.assertRaises(CustomError):
            await task1
        with self.assertRaises(CustomError):
            await task2

        self.assertEqual(call_count, 1)
        self.assertFalse(self.sf.is_in_flight("k_err"))

    async def test_owner_cancellation_settles_waiters(self):
        started = asyncio.Event()

        async def slow_work():
            started.set()
            await asyncio.sleep(1.0)
            return "done"

        owner_task = asyncio.create_task(self.sf.execute("k_cancel", slow_work))
        await started.wait()
        waiter_task = asyncio.create_task(self.sf.execute("k_cancel", slow_work))

        # Cancel the owner task
        owner_task.cancel()

        with self.assertRaises(asyncio.CancelledError):
            await owner_task

        # Waiter should receive RuntimeError indicating cancellation, not hang!
        with self.assertRaises(RuntimeError) as ctx:
            await waiter_task
        self.assertIn("cancelled", str(ctx.exception).lower())
        self.assertFalse(self.sf.is_in_flight("k_cancel"))

    async def test_waiter_cancellation_preserves_owner(self):
        started = asyncio.Event()

        async def work():
            started.set()
            await asyncio.sleep(0.05)
            return "owner_finished"

        owner_task = asyncio.create_task(self.sf.execute("k_waiter_cancel", work))
        await started.wait()
        waiter_task = asyncio.create_task(self.sf.execute("k_waiter_cancel", work))

        # Cancel waiter only
        waiter_task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter_task

        # Owner should complete normally
        owner_res = await owner_task
        self.assertEqual(owner_res, "owner_finished")

    async def test_waiter_cancellation_before_owner_failure_leaves_no_unretrieved_exception(self):
        started = asyncio.Event()
        release = asyncio.Event()
        loop = asyncio.get_running_loop()
        loop_errors: list[dict] = []
        old_handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda _loop, ctx: loop_errors.append(ctx))

        class BoomError(Exception):
            pass

        async def work():
            started.set()
            await release.wait()
            raise BoomError("boom")

        try:
            owner_task = asyncio.create_task(self.sf.execute("k_waiter_fail", work))
            await started.wait()
            waiter_task = asyncio.create_task(self.sf.execute("k_waiter_fail", work))
            await asyncio.sleep(0)

            entry = self.sf._inflight["k_waiter_fail"]
            self.assertEqual(entry[1], 1)

            waiter_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter_task

            self.assertEqual(entry[1], 0)
            release.set()
            with self.assertRaises(BoomError):
                await owner_task

            del entry
            await asyncio.sleep(0)
            import gc

            gc.collect()
            self.assertEqual(loop_errors, [])
        finally:
            loop.set_exception_handler(old_handler)

    async def test_owner_base_exception_settles_waiters_and_clears_inflight(self):
        class CustomBaseError(BaseException):
            pass

        started = asyncio.Event()

        async def work():
            started.set()
            await asyncio.sleep(0.01)
            raise CustomBaseError("fatal")

        owner_task = asyncio.create_task(self.sf.execute("k_base_exc", work))
        await started.wait()
        waiter_task = asyncio.create_task(self.sf.execute("k_base_exc", work))
        await asyncio.sleep(0)

        with self.assertRaises(CustomBaseError):
            await owner_task
        with self.assertRaises(CustomBaseError):
            await waiter_task
        self.assertFalse(self.sf.is_in_flight("k_base_exc"))

    async def test_precheck_short_circuits_inside_lock(self):
        calls = 0

        async def work():
            nonlocal calls
            calls += 1
            return "fresh"

        res = await self.sf.execute("k_pre", work, precheck=lambda: (True, "cached"))
        self.assertEqual(res, "cached")
        self.assertEqual(calls, 0)
        self.assertFalse(self.sf.is_in_flight("k_pre"))

    async def test_on_result_skipped_after_clear(self):
        started = asyncio.Event()
        release = asyncio.Event()
        stored: list[str] = []

        async def slow_work():
            started.set()
            await release.wait()
            return "stale"

        owner = asyncio.create_task(self.sf.execute("k_clear", slow_work, on_result=stored.append))
        await started.wait()
        self.sf.clear()
        release.set()
        self.assertEqual(await owner, "stale")
        self.assertEqual(stored, [])

        res = await self.sf.execute("k_clear", lambda: asyncio.sleep(0, result="live"), on_result=stored.append)
        self.assertEqual(res, "live")
        self.assertEqual(stored, ["live"])


if __name__ == "__main__":
    unittest.main()
