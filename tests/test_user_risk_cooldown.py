# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit and benchmark tests for process-local user API risk-control cooldowns."""

import asyncio
import json
import time
import unittest
from unittest.mock import patch

import miku.views.space as views_space
import miku.views.video as views_video
from fake_api import FakeApi
from miku.api import user
from miku.api.cooldown import (
    SURFACE_ACC_INFO,
    SURFACE_APP_CURSOR,
    SURFACE_ARC_SEARCH,
    RiskCooldownTracker,
    credential_scope_key,
)
from miku.api.credential import Credential
from miku.api.exceptions import NetworkException, ResponseCodeException
from miku.state import app


class FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_api_router(handler):
    return FakeApi.factory(handler=lambda api: handler(api.url, api.params, api.kwargs))


class RiskCooldownTrackerTests(unittest.TestCase):
    def test_credential_scope_key_distinguishes_anon_and_auth_without_leaking_secrets(self):
        anon_default = credential_scope_key(Credential())
        anon_none = credential_scope_key(None)
        anon_buvid = credential_scope_key(Credential(buvid3="buvid-only"))
        auth_a = credential_scope_key(Credential(sessdata="secret-session-a", dedeuserid="1001"))
        auth_b = credential_scope_key(Credential(sessdata="secret-session-b", dedeuserid="1001"))

        self.assertEqual(anon_default, "anon")
        self.assertEqual(anon_none, "anon")
        self.assertEqual(anon_buvid, "anon")
        self.assertTrue(auth_a.startswith("auth:"))
        self.assertNotEqual(auth_a, anon_default)
        self.assertNotEqual(auth_a, auth_b)
        self.assertNotIn("secret-session-a", auth_a)

    def test_exponential_backoff_with_jitter_and_cap(self):
        clock = FakeClock(100.0)
        tracker = RiskCooldownTracker(
            base_cooldown=60.0,
            max_cooldown=900.0,
            jitter_min=0.85,
            jitter_max=1.0,
            clock=clock,
            rng=lambda lo, hi: 0.9,
        )
        expected_durations = [54.0, 108.0, 216.0, 432.0, 810.0, 810.0]

        for idx, expected in enumerate(expected_durations):
            lease = tracker.acquire(SURFACE_ACC_INFO)
            self.assertIsNotNone(lease)
            self.assertEqual(lease.is_probe, idx > 0)
            lease.record_failure()
            self.assertIsNone(tracker.acquire(SURFACE_ACC_INFO))
            clock.advance(expected - 0.5)
            self.assertIsNone(tracker.acquire(SURFACE_ACC_INFO))
            clock.advance(0.6)

        probe = tracker.acquire(SURFACE_ACC_INFO)
        self.assertIsNotNone(probe)
        self.assertTrue(probe.is_probe)
        probe.record_success()
        self.assertFalse(_tracker_cooling_down(tracker, SURFACE_ACC_INFO))

    def test_concurrent_initial_wave_failures_do_not_over_escalate(self):
        clock = FakeClock(500.0)
        tracker = RiskCooldownTracker(
            base_cooldown=60.0,
            max_cooldown=900.0,
            clock=clock,
            rng=lambda lo, hi: 1.0,
        )
        leases = [tracker.acquire(SURFACE_ARC_SEARCH) for _ in range(5)]
        for lease in leases:
            self.assertIsNotNone(lease)
            self.assertFalse(lease.is_probe)
        for lease in leases:
            lease.record_failure()

        clock.advance(59.0)
        self.assertIsNone(tracker.acquire(SURFACE_ARC_SEARCH))
        clock.advance(2.0)
        probe = tracker.acquire(SURFACE_ARC_SEARCH)
        self.assertIsNotNone(probe)
        self.assertTrue(probe.is_probe)
        probe.release()

    def test_release_unblocks_half_open_probe_without_escalating(self):
        clock = FakeClock(100.0)
        tracker = RiskCooldownTracker(base_cooldown=60.0, clock=clock, rng=lambda lo, hi: 1.0)
        lease = tracker.acquire(SURFACE_ACC_INFO)
        lease.record_failure()
        clock.advance(61.0)

        probe1 = tracker.acquire(SURFACE_ACC_INFO)
        self.assertIsNotNone(probe1)
        self.assertTrue(probe1.is_probe)
        self.assertIsNone(tracker.acquire(SURFACE_ACC_INFO))

        probe1.release()
        probe2 = tracker.acquire(SURFACE_ACC_INFO)
        self.assertIsNotNone(probe2)
        self.assertTrue(probe2.is_probe)
        probe2.record_success()


def _tracker_cooling_down(tracker: RiskCooldownTracker, surface: str, credential=None) -> bool:
    state = tracker._states.get((surface, credential_scope_key(credential)))
    return state is not None and tracker._clock() < state.cooldown_until


class UserApiRiskCooldownTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = FakeClock(1000.0)
        self.tracker = RiskCooldownTracker(
            base_cooldown=60.0,
            max_cooldown=900.0,
            clock=self.clock,
            rng=lambda lo, hi: 1.0,
        )
        p = patch.object(user, "_risk_cooldowns", self.tracker)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(user.reset_risk_cooldowns)

    async def test_acc_info_risk_errors_activate_cooldown_and_bypass_to_card(self):
        risk_errors = [
            NetworkException(412, "banned"),
            NetworkException(429, "rate limited"),
            ResponseCodeException(-352, "risk"),
            ResponseCodeException(-412, "risk"),
            ResponseCodeException(-509, "risk"),
            ResponseCodeException(-799, "risk"),
        ]
        for exc in risk_errors:
            with self.subTest(exc=str(exc)):
                self.tracker.reset()
                calls: list[str] = []

                async def handler(url, params, kwargs, exc=exc, calls=calls):
                    calls.append(url)
                    if "acc/info" in url:
                        raise exc
                    if "/card" in url:
                        return {"card": {"mid": str(params["mid"]), "name": "Miku", "face": "https://img/a.jpg"}}
                    raise AssertionError(f"Unexpected URL: {url}")

                with patch.object(user, "Api", _make_api_router(handler)):
                    u1 = user.User(uid=101)
                    info1 = await u1.get_user_info()
                    self.assertEqual(info1["name"], "Miku")
                    self.assertTrue(u1._info_degraded)

                    u2 = user.User(uid=202)
                    info2 = await u2.get_user_info()
                    self.assertEqual(info2["name"], "Miku")
                    self.assertFalse(u2._info_degraded)
                    self.assertFalse(u2._degraded)

                self.assertEqual(
                    calls,
                    [
                        "https://api.bilibili.com/x/space/wbi/acc/info",
                        "https://api.bilibili.com/x/web-interface/card",
                        "https://api.bilibili.com/x/web-interface/card",
                    ],
                )

    async def test_acc_info_voucher_gate_triggers_cooldown_only_when_card_succeeds(self):
        calls: list[str] = []

        async def handler(url, params, kwargs):
            calls.append(url)
            if "acc/info" in url:
                return {"v_voucher": "voucher_123"}
            if "/card" in url:
                if params["mid"] == 999999:
                    return {"card": {}}
                return {"card": {"mid": str(params["mid"]), "name": "ValidCreator"}}
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            invalid_res = await user.User(uid=999999).get_user_info()
            self.assertEqual(invalid_res, {"mid": "999999"})
            self.assertFalse(_tracker_cooling_down(self.tracker, SURFACE_ACC_INFO))

            valid_res = await user.User(uid=123).get_user_info()
            self.assertEqual(valid_res["name"], "ValidCreator")
            self.assertTrue(_tracker_cooling_down(self.tracker, SURFACE_ACC_INFO))

            next_res = await user.User(uid=456).get_user_info()
            self.assertEqual(next_res["name"], "ValidCreator")

        self.assertEqual(
            calls,
            [
                "https://api.bilibili.com/x/space/wbi/acc/info",
                "https://api.bilibili.com/x/web-interface/card",
                "https://api.bilibili.com/x/space/wbi/acc/info",
                "https://api.bilibili.com/x/web-interface/card",
                "https://api.bilibili.com/x/web-interface/card",
            ],
        )

    async def test_non_risk_timeout_does_not_trigger_cooldown(self):
        calls: list[str] = []

        async def handler(url, params, kwargs):
            calls.append(url)
            if "acc/info" in url:
                raise TimeoutError("transient timeout")
            if "/card" in url:
                return {"card": {"mid": str(params["mid"]), "name": "Miku"}}
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            await user.User(uid=101).get_user_info()
            self.assertFalse(_tracker_cooling_down(self.tracker, SURFACE_ACC_INFO))
            await user.User(uid=102).get_user_info()

        self.assertEqual(calls.count("https://api.bilibili.com/x/space/wbi/acc/info"), 2)

    async def test_arc_search_and_app_cursor_cooldown_cascade(self):
        calls: list[str] = []
        cursor_blocked = False

        async def handler(url, params, kwargs):
            calls.append(url)
            if "arc/search" in url:
                return {"list": {"vlist": []}, "v_voucher": "voucher_arc"}
            if "archive/cursor" in url:
                if cursor_blocked:
                    raise ResponseCodeException(-352, "cursor risk")
                return {
                    "count": 1,
                    "item": [{"goto": "av", "param": "170001", "bvid": "BV1cursor", "title": "Cursor Video"}],
                }
            if "recArchivesByKeywords" in url:
                return {
                    "archives": [{"aid": 170002, "bvid": "BV1fallback", "title": "Fallback Video"}],
                    "page": {"total": 1},
                }
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            u1 = user.User(uid=1001)
            res1 = await u1.get_videos(pn=1, ps=30)
            self.assertEqual(res1["list"]["vlist"][0]["bvid"], "BV1cursor")
            self.assertFalse(u1._videos_degraded)
            self.assertFalse(u1._videos_load_failed)
            self.assertTrue(_tracker_cooling_down(self.tracker, SURFACE_ARC_SEARCH))
            self.assertFalse(_tracker_cooling_down(self.tracker, SURFACE_APP_CURSOR))

            u2 = user.User(uid=1002)
            res2 = await u2.get_videos(pn=1, ps=30)
            self.assertEqual(res2["list"]["vlist"][0]["bvid"], "BV1cursor")
            self.assertFalse(u2._videos_degraded)

            u_page2 = user.User(uid=1003)
            res_page2 = await u_page2.get_videos(pn=2, ps=30)
            self.assertEqual(res_page2["list"]["vlist"][0]["bvid"], "BV1fallback")

            cursor_blocked = True
            u3 = user.User(uid=1004)
            res3 = await u3.get_videos(pn=1, ps=30)
            self.assertEqual(res3["list"]["vlist"][0]["bvid"], "BV1fallback")
            self.assertFalse(u3._videos_degraded)
            self.assertTrue(_tracker_cooling_down(self.tracker, SURFACE_APP_CURSOR))

            u4 = user.User(uid=1005)
            res4 = await u4.get_videos(pn=1, ps=30)
            self.assertEqual(res4["list"]["vlist"][0]["bvid"], "BV1fallback")
            self.assertFalse(u4._videos_degraded)

        self.assertEqual(
            calls,
            [
                "https://api.bilibili.com/x/space/wbi/arc/search",
                "https://app.bilibili.com/x/v2/space/archive/cursor",
                "https://app.bilibili.com/x/v2/space/archive/cursor",
                "https://api.bilibili.com/x/series/recArchivesByKeywords",
                "https://app.bilibili.com/x/v2/space/archive/cursor",
                "https://api.bilibili.com/x/series/recArchivesByKeywords",
                "https://api.bilibili.com/x/series/recArchivesByKeywords",
            ],
        )

    async def test_credential_scoping_isolates_anonymous_and_authenticated_requests(self):
        calls: list[tuple[str, str]] = []
        auth_cred = Credential(sessdata="valid-sess", dedeuserid="42")

        async def handler(url, params, kwargs):
            cred = kwargs.get("credential")
            use_cred = kwargs.get("use_credential", False)
            scope = credential_scope_key(cred, use_credential=use_cred)
            calls.append((url, scope))
            if "acc/info" in url:
                if scope == "anon":
                    raise NetworkException(412, "anon blocked")
                return {"mid": params["mid"], "name": "AuthedCreator", "face": "https://img/f.jpg"}
            if "/card" in url:
                return {"card": {"mid": str(params["mid"]), "name": "AnonFallback"}}
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            anon_first = await user.User(uid=101, credential=Credential()).get_user_info()
            self.assertEqual(anon_first["name"], "AnonFallback")
            self.assertTrue(_tracker_cooling_down(self.tracker, SURFACE_ACC_INFO, Credential()))
            self.assertFalse(_tracker_cooling_down(self.tracker, SURFACE_ACC_INFO, auth_cred))
            self.assertEqual(credential_scope_key(auth_cred, use_credential=False), "anon")
            self.assertTrue(credential_scope_key(auth_cred, use_credential=True).startswith("auth:"))

            # Public User.get_user_info uses use_credential=False, so even with auth_cred it stays in anon scope
            auth_res = await user.User(uid=102, credential=auth_cred).get_user_info()
            self.assertEqual(auth_res["name"], "AnonFallback")

            anon_second = await user.User(uid=103, credential=Credential()).get_user_info()
            self.assertEqual(anon_second["name"], "AnonFallback")

        self.assertEqual(
            calls,
            [
                ("https://api.bilibili.com/x/space/wbi/acc/info", "anon"),
                ("https://api.bilibili.com/x/web-interface/card", "anon"),
                ("https://api.bilibili.com/x/web-interface/card", "anon"),
                ("https://api.bilibili.com/x/web-interface/card", "anon"),
            ],
        )

    async def test_half_open_single_flight_probe_under_concurrency_and_recovery(self):
        probe_started = asyncio.Event()
        release_probe = asyncio.Event()
        acc_info_calls = 0
        card_calls = 0
        primary_healthy = False

        async def handler(url, params, kwargs):
            nonlocal acc_info_calls, card_calls
            if "acc/info" in url:
                acc_info_calls += 1
                if not primary_healthy:
                    raise ResponseCodeException(-352, "blocked")
                probe_started.set()
                await release_probe.wait()
                return {"mid": params["mid"], "name": f"Primary-{params['mid']}", "face": "https://img/p.jpg"}
            if "/card" in url:
                card_calls += 1
                return {"card": {"mid": str(params["mid"]), "name": f"Card-{params['mid']}"}}
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            await user.User(uid=1).get_user_info()
            self.assertEqual(acc_info_calls, 1)
            self.assertEqual(card_calls, 1)

            self.clock.advance(61.0)
            primary_healthy = True

            probe_task = asyncio.create_task(user.User(uid=2).get_user_info())
            await probe_started.wait()

            concurrent_results = await asyncio.gather(*(user.User(uid=10 + i).get_user_info() for i in range(4)))
            self.assertEqual(acc_info_calls, 2)
            self.assertEqual(card_calls, 5)
            self.assertTrue(all(r["name"].startswith("Card-") for r in concurrent_results))

            release_probe.set()
            probe_res = await probe_task
            self.assertEqual(probe_res["name"], "Primary-2")
            self.assertFalse(_tracker_cooling_down(self.tracker, SURFACE_ACC_INFO))

            recovered = await user.User(uid=99).get_user_info()
            self.assertEqual(recovered["name"], "Primary-99")
            self.assertEqual(acc_info_calls, 3)

    async def test_fetch_owner_meta_stays_within_timeout_during_cooldown(self):
        calls: list[str] = []

        async def handler(url, params, kwargs):
            calls.append(url)
            if "acc/info" in url:
                await asyncio.sleep(0.05)
                raise NetworkException(412, "risk")
            if "/card" in url:
                await asyncio.sleep(0.01)
                return {
                    "card": {
                        "mid": str(params["mid"]),
                        "name": "Owner",
                        "level_info": {"current_level": 6},
                        "pendant": {"pid": 1},
                        "vip": {"status": 1},
                    }
                }
            raise AssertionError(f"Unexpected URL: {url}")

        with (
            patch.object(user, "Api", _make_api_router(handler)),
            patch.object(views_video, "cache_get", return_value=None),
            patch.object(views_video, "cache_set", return_value=None),
            patch.object(views_video, "cache_minutes", return_value=30),
        ):
            meta1 = await views_video._fetch_owner_meta({"owner": {"mid": 501}})
            self.assertEqual(meta1["level_info"], {"current_level": 6})

            t0 = time.monotonic()
            meta2 = await views_video._fetch_owner_meta({"owner": {"mid": 502}})
            elapsed = time.monotonic() - t0
            self.assertEqual(meta2["level_info"], {"current_level": 6})
            self.assertLess(elapsed, 0.5)

        self.assertEqual(calls.count("https://api.bilibili.com/x/space/wbi/acc/info"), 1)
        self.assertEqual(calls.count("https://api.bilibili.com/x/web-interface/card"), 2)

    async def test_cancelled_probe_releases_half_open_slot_without_escalating(self):
        probe_started = asyncio.Event()
        acc_info_calls = 0
        fail_primary = True

        async def handler(url, params, kwargs):
            nonlocal acc_info_calls
            if "acc/info" in url:
                acc_info_calls += 1
                if fail_primary:
                    raise ResponseCodeException(-352, "blocked")
                if acc_info_calls == 2:
                    probe_started.set()
                    await asyncio.Future()
                return {"mid": params["mid"], "name": "Recovered", "face": "https://img/r.jpg"}
            if "/card" in url:
                return {"card": {"mid": str(params["mid"]), "name": "Fallback"}}
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            await user.User(uid=1).get_user_info()
            self.clock.advance(61.0)
            fail_primary = False

            probe_task = asyncio.create_task(user.User(uid=2).get_user_info())
            await probe_started.wait()
            probe_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await probe_task

            recovered = await user.User(uid=3).get_user_info()
            self.assertEqual(recovered["name"], "Recovered")
            self.assertFalse(_tracker_cooling_down(self.tracker, SURFACE_ACC_INFO))
            self.assertEqual(acc_info_calls, 3)

    async def test_bypassed_arc_search_marks_empty_fallback_degraded_but_healthy_fallback_clean(self):
        async def handler(url, params, kwargs):
            if "arc/search" in url:
                raise ResponseCodeException(-352, "blocked")
            if "archive/cursor" in url:
                return {"count": 0, "item": []}
            if "recArchivesByKeywords" in url:
                if params["mid"] == 3001:
                    return {"archives": [], "page": {"total": 0}}
                return {
                    "archives": [{"aid": 170001, "bvid": "BV1ok", "title": "OK"}],
                    "page": {"total": 1},
                }
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            u_trip = user.User(uid=3000)
            await u_trip.get_videos(pn=1, ps=30)
            self.assertTrue(_tracker_cooling_down(self.tracker, SURFACE_ARC_SEARCH))

            u_empty = user.User(uid=3001)
            empty_res = await u_empty.get_videos(pn=1, ps=30)
            self.assertEqual(empty_res["list"]["vlist"], [])
            self.assertTrue(u_empty._videos_degraded)

            u_ok = user.User(uid=3002)
            ok_res = await u_ok.get_videos(pn=1, ps=30)
            self.assertEqual(len(ok_res["list"]["vlist"]), 1)
            self.assertFalse(u_ok._videos_degraded)
            self.assertFalse(u_ok._videos_load_failed)

    async def test_benchmark_multi_channel_space_json_batch_before_and_after(self):
        channel_mids = [str(2000 + i) for i in range(12)]
        blocked_delay = 0.03
        healthy_delay = 0.005

        async def run_batch(*, with_cooldown: bool):
            upstream_calls = 0
            latencies: list[float] = []
            payloads: dict[str, dict] = {}
            headers_by_mid: dict[str, dict] = {}

            async def handler(url, params, kwargs):
                nonlocal upstream_calls
                upstream_calls += 1
                if "acc/info" in url or "arc/search" in url:
                    await asyncio.sleep(blocked_delay)
                    raise NetworkException(412, "risk blocked")
                await asyncio.sleep(healthy_delay)
                if "/card" in url:
                    mid = str(params["mid"])
                    return {"card": {"mid": mid, "name": f"Creator {mid}", "sign": "bio", "face": "https://img/f"}}
                if "archive/cursor" in url:
                    mid = str(params["vmid"])
                    return {
                        "count": 1,
                        "item": [
                            {
                                "goto": "av",
                                "param": str(100000 + int(mid)),
                                "bvid": f"BV1{mid}00000",
                                "title": f"Video {mid}",
                                "cover": "http://i0.hdslb.com/c.jpg",
                                "duration": 120,
                                "ctime": 1700000000,
                                "play": 500,
                                "danmaku": 10,
                                "author": f"Creator {mid}",
                            }
                        ],
                    }
                raise AssertionError(f"Unexpected URL: {url}")

            tracker = RiskCooldownTracker(
                base_cooldown=60.0 if with_cooldown else 0.0,
                max_cooldown=900.0 if with_cooldown else 0.0,
                clock=self.clock,
                rng=lambda lo, hi: 1.0,
            )

            with (
                patch.object(user, "_risk_cooldowns", tracker),
                patch.object(user, "Api", _make_api_router(handler)),
                patch.object(views_space, "cache_minutes", return_value=0),
            ):
                for mid in channel_mids:
                    t0 = time.monotonic()
                    async with app.test_request_context(f"/space/{mid}/json"):
                        resp = await views_space.space_json_feed(mid)
                    latencies.append(time.monotonic() - t0)
                    self.assertEqual(resp.status_code, 200)
                    raw = await resp.get_data(as_text=True)
                    payloads[mid] = json.loads(raw)
                    headers_by_mid[mid] = dict(resp.headers)

            latencies.sort()
            p95 = latencies[int(len(latencies) * 0.95) - 1]
            return upstream_calls, p95, payloads, headers_by_mid

        before_calls, before_p95, before_payloads, before_headers = await run_batch(with_cooldown=False)
        after_calls, after_p95, after_payloads, after_headers = await run_batch(with_cooldown=True)

        self.assertEqual(before_calls, len(channel_mids) * 4)
        self.assertEqual(after_calls, 4 + (len(channel_mids) - 1) * 2)
        self.assertLess(after_calls, before_calls)
        self.assertLess(after_p95, before_p95)
        self.assertEqual(after_payloads, before_payloads)
        for mid in channel_mids:
            self.assertNotIn("_degraded", after_payloads[mid])
            self.assertNotIn("X-Degraded", after_headers[mid])
            self.assertNotIn("X-Degraded", before_headers[mid])

    async def test_filtered_valid_empty_primary_preserved_when_cursor_fallback_fails(self):
        tlist = {"3": {"tid": 3, "count": 0, "name": "Music"}}
        primary_payload = {
            "list": {"vlist": [], "tlist": tlist},
            "page": {"count": 0, "pn": 1, "ps": 30},
        }

        async def handler(url, params, kwargs):
            if "arc/search" in url:
                return primary_payload
            if "archive/cursor" in url:
                raise RuntimeError("cursor network error")
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            u = user.User(uid=12345)
            result = await u.get_videos(pn=1, ps=30, order="click")

        self.assertEqual(result, primary_payload)
        self.assertEqual(result["list"]["tlist"], tlist)
        self.assertFalse(u._videos_load_failed)
        self.assertFalse(u._videos_degraded)

    async def test_filtered_dual_failure_keeps_videos_load_failed_and_returns_bare_empty(self):
        async def handler(url, params, kwargs):
            if "arc/search" in url:
                raise RuntimeError("primary network error")
            if "archive/cursor" in url:
                raise RuntimeError("cursor network error")
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(user, "Api", _make_api_router(handler)):
            u = user.User(uid=12345)
            result = await u.get_videos(pn=1, ps=30, order="click")

        self.assertEqual(result, {"list": {"vlist": []}, "page": {"count": 0, "pn": 1, "ps": 30}})
        self.assertNotIn("tlist", result["list"])
        self.assertTrue(u._videos_load_failed)


if __name__ == "__main__":
    unittest.main()
