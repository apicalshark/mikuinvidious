# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
import asyncio
import unittest
from unittest.mock import patch

from miku.api import client as api_client
from miku.core.singleflight import SingleflightGroup


class TestSingleflightGroupConcurrency(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sf = SingleflightGroup()

    async def test_single_execution(self):
        call_count = 0

        async def work():
            nonlocal call_count
            call_count += 1
            await asyncio.sleep(0.01)
            return "ok"

        res = await self.sf.do("k1", work)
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
            return await self.sf.do("k1", work)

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
            self.sf.do("a", lambda: work("a")),
            self.sf.do("b", lambda: work("b")),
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

        r1 = await self.sf.do("k", work)
        r2 = await self.sf.do("k", work)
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

        task1 = asyncio.create_task(self.sf.do("k_err", failing_work))
        await started.wait()
        task2 = asyncio.create_task(self.sf.do("k_err", failing_work))

        with self.assertRaises(CustomError):
            await task1
        with self.assertRaises(CustomError):
            await task2

        self.assertEqual(call_count, 1)
        self.assertFalse(self.sf.is_in_flight("k_err"))

    async def test_owner_cancellation_preserves_waiters(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_work():
            started.set()
            await release.wait()
            return "done"

        owner_task = asyncio.create_task(self.sf.do("k_cancel", slow_work))
        await started.wait()
        waiter_task = asyncio.create_task(self.sf.do("k_cancel", slow_work))
        await asyncio.sleep(0)

        owner_task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await owner_task

        self.assertTrue(self.sf.is_in_flight("k_cancel"))
        release.set()
        self.assertEqual(await asyncio.wait_for(waiter_task, 1.0), "done")
        self.assertFalse(self.sf.is_in_flight("k_cancel"))

    async def test_cancelling_all_waiters_cancels_shared_task(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def slow_work():
            started.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        t1 = asyncio.create_task(self.sf.do("k_all_cancel", slow_work))
        await started.wait()
        t2 = asyncio.create_task(self.sf.do("k_all_cancel", slow_work))
        await asyncio.sleep(0)

        t1.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await t1
        self.assertFalse(cancelled.is_set())

        t2.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await t2
        await asyncio.wait_for(cancelled.wait(), 1.0)
        self.assertFalse(self.sf.is_in_flight("k_all_cancel"))

    async def test_waiter_cancellation_preserves_owner(self):
        started = asyncio.Event()

        async def work():
            started.set()
            await asyncio.sleep(0.05)
            return "owner_finished"

        owner_task = asyncio.create_task(self.sf.do("k_waiter_cancel", work))
        await started.wait()
        waiter_task = asyncio.create_task(self.sf.do("k_waiter_cancel", work))

        waiter_task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter_task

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
            owner_task = asyncio.create_task(self.sf.do("k_waiter_fail", work))
            await started.wait()
            waiter_task = asyncio.create_task(self.sf.do("k_waiter_fail", work))
            await asyncio.sleep(0)

            self.assertTrue(self.sf.is_in_flight("k_waiter_fail"))

            waiter_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter_task

            self.assertTrue(self.sf.is_in_flight("k_waiter_fail"))
            release.set()
            with self.assertRaises(BoomError):
                await owner_task

            await asyncio.sleep(0)
            import gc

            gc.collect()
            self.assertEqual(loop_errors, [])
            self.assertFalse(self.sf.is_in_flight("k_waiter_fail"))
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

        owner_task = asyncio.create_task(self.sf.do("k_base_exc", work))
        await started.wait()
        waiter_task = asyncio.create_task(self.sf.do("k_base_exc", work))
        await asyncio.sleep(0)

        with self.assertRaises(CustomBaseError):
            await owner_task
        with self.assertRaises(CustomBaseError):
            await waiter_task
        self.assertFalse(self.sf.is_in_flight("k_base_exc"))

    async def test_precheck_short_circuits_before_execution(self):
        calls = 0

        async def work():
            nonlocal calls
            calls += 1
            return "fresh"

        res = await self.sf.do("k_pre", work, precheck=lambda: (True, "cached"))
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

        owner = asyncio.create_task(self.sf.do("k_clear", slow_work, on_result=stored.append))
        await started.wait()
        self.sf.clear()
        self.assertEqual(self.sf.in_flight_count, 0)
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await owner
        self.assertEqual(stored, [])

        started2 = asyncio.Event()
        release2 = asyncio.Event()

        async def swallow_cancel_work():
            started2.set()
            try:
                await release2.wait()
            except asyncio.CancelledError:
                return "stale_after_cancel"
            return "stale"

        owner2 = asyncio.create_task(self.sf.do("k_clear", swallow_cancel_work, on_result=stored.append))
        await started2.wait()
        self.sf.clear()
        release2.set()
        self.assertEqual(await owner2, "stale_after_cancel")
        self.assertEqual(stored, [])

        res = await self.sf.do("k_clear", lambda: asyncio.sleep(0, result="live"), on_result=stored.append)
        self.assertEqual(res, "live")
        self.assertEqual(stored, ["live"])

    async def test_anonymous_cookies_owner_cancel_preserves_joiners(self):
        saved = (
            api_client._anonymous_cookies,
            api_client._anonymous_cookies_expires,
            api_client._anonymous_session_expires,
            api_client._anonymous_cookies_last_rotated,
        )
        api_client._anon_sf.clear()
        api_client._anonymous_cookies = {}
        api_client._anonymous_cookies_expires = 0.0
        api_client._anonymous_session_expires = 0.0
        api_client._anonymous_cookies_last_rotated = 0.0

        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def fake_fetch(now: float):
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return {"buvid3": "b3", "b_lsid": "ls", "sid": "sd"}, now + 3600.0

        try:
            with patch.object(api_client, "_fetch_anonymous_cookies", fake_fetch):
                owner = asyncio.create_task(api_client._get_anonymous_cookies())
                await started.wait()
                joiner = asyncio.create_task(api_client._get_anonymous_cookies())
                await asyncio.sleep(0)

                owner.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await owner

                release.set()
                cookies = await asyncio.wait_for(joiner, 1.0)
                self.assertEqual(cookies["buvid3"], "b3")
                self.assertEqual(calls, 1)

                started.clear()
                release.clear()
                api_client._anonymous_cookies_last_rotated = 0.0
                rot_owner = asyncio.create_task(api_client.rotate_anonymous_cookies())
                await started.wait()
                rot_joiner = asyncio.create_task(api_client.rotate_anonymous_cookies())
                await asyncio.sleep(0)

                rot_owner.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await rot_owner

                release.set()
                rotated = await asyncio.wait_for(rot_joiner, 1.0)
                self.assertEqual(rotated["buvid3"], "b3")
                self.assertEqual(calls, 2)
        finally:
            api_client._anon_sf.clear()
            (
                api_client._anonymous_cookies,
                api_client._anonymous_cookies_expires,
                api_client._anonymous_session_expires,
                api_client._anonymous_cookies_last_rotated,
            ) = saved


if __name__ == "__main__":
    unittest.main()
