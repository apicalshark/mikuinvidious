# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

from fake_cdn import FakeCdnConnection, make_cdn_response
from miku.dash import common as dash_common
from miku.dash import probe as dash_probe


class DashProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dash_common._mirror_health.clear()
        dash_common._mirror_latency.clear()
        dash_common._mirror_throughput_ts.clear()
        dash_common._mirror_calibrated.clear()
        dash_common._host_locked_os.clear()
        dash_probe.reset_probe_state()

    def tearDown(self):
        dash_common._mirror_health.clear()
        dash_common._mirror_latency.clear()
        dash_common._mirror_throughput_ts.clear()
        dash_common._mirror_calibrated.clear()
        dash_common._host_locked_os.clear()
        dash_probe.reset_probe_state()

    def test_pick_pool_representatives_one_per_pool_excludes_akamai_mcdn_dead(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        hosts = [
            "upos-sz-mirror08h.bilivideo.com",
            "upos-sz-mirrorhw.bilivideo.com",
            "cn-hk-eq-01-03.bilivideo.com",
            "cn-hk-eq-01-05.bilivideo.com",
            "upos-hz-mirrorakam.akamaized.net",
            "d1.mcdn.bilivideo.cn",
            "upos-sz-mirrorhwov.bilivideo.com",
            "upos-sz-mirrorcf1ov.bilivideo.com",
        ]
        reps = dash_probe._pick_pool_representatives(sample, hosts=hosts)
        pools = [dash_common._dash_host_pool(h) for h in reps]
        self.assertEqual(len(reps), len(set(pools)))
        self.assertIn("upos-sz-mirror08h.bilivideo.com", reps)
        self.assertNotIn("upos-sz-mirrorhw.bilivideo.com", reps)
        self.assertIn("cn-hk-eq-01-03.bilivideo.com", reps)
        self.assertNotIn("cn-hk-eq-01-05.bilivideo.com", reps)
        self.assertNotIn("upos-hz-mirrorakam.akamaized.net", reps)
        self.assertNotIn("d1.mcdn.bilivideo.cn", reps)
        self.assertNotIn("upos-sz-mirrorhwov.bilivideo.com", reps)
        self.assertIn("upos-sz-mirroraliov.bilivideo.com", reps)

    async def test_probe_dash_pools_records_metrics_and_enforces_concurrency_and_ssrf(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        hosts = [
            "upos-sz-mirroraliov.bilivideo.com",
            "upos-sz-mirrorcosov.bilivideo.com",
            "upos-sz-mirrorcf1ov.bilivideo.com",
            "cn-hk-eq-01-03.bilivideo.com",
            "cn-sdjn-fx-01-01.bilivideo.com",
            "cn-hbwh-fx-01-01.bilivideo.com",
        ]
        active = 0
        max_active = 0
        seen_proxies = set()
        seen_ranges = set()
        probed_hosts = []

        async def on_connect(conn):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            seen_proxies.add(conn.proxy_url)
            seen_ranges.add(conn.headers.get("range"))
            probed_hosts.append(conn.url)
            await asyncio.sleep(0.01)
            if "mirrorcf1ov" in conn.url:
                raise TimeoutError("stalled")

        def on_headers(conn):
            if "sdjn" in conn.url:
                return make_cdn_response(403)
            return make_cdn_response(206, {"content-length": "131072"})

        def on_close(conn):
            nonlocal active
            if not conn.closed:
                active = max(0, active - 1)

        fake_conn_cls = FakeCdnConnection.factory(
            chunks=[b"x" * 131072],
            on_connect=on_connect,
            on_read_response_headers=on_headers,
            on_close=on_close,
        )

        async def fake_safe(url):
            return "hbwh" not in url

        with (
            patch.object(dash_probe, "CdnConnection", fake_conn_cls),
            patch.object(dash_probe, "_is_safe_dash_url_async", side_effect=fake_safe),
            patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={"user-agent": "ua"})),
        ):
            results = await dash_probe.probe_dash_pools(
                sample,
                proxy_url="socks5://127.0.0.1:1080",
                hosts=hosts,
                range_bytes=131072,
                concurrency=2,
            )

        self.assertLessEqual(max_active, 2)
        self.assertEqual(seen_proxies, {"socks5://127.0.0.1:1080"})
        self.assertEqual(seen_ranges, {"bytes=0-131071"})
        self.assertNotIn("cn-hbwh-fx-01-01.bilivideo.com", results)
        self.assertFalse(any("hbwh" in u for u in probed_hosts))
        self.assertIn("upos-sz-mirroraliov.bilivideo.com", dash_common._mirror_calibrated)
        self.assertIn("upos-sz-mirrorcosov.bilivideo.com", dash_common._mirror_calibrated)
        self.assertTrue(dash_common._mirror_is_sick("upos-sz-mirrorcf1ov.bilivideo.com"))
        self.assertTrue(dash_common._mirror_is_sick("cn-sdjn-fx-01-01.bilivideo.com"))

    async def test_probe_dash_pools_all_403_does_not_poison_mirrors(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        hosts = [
            "upos-sz-mirroraliov.bilivideo.com",
            "upos-sz-mirrorcosov.bilivideo.com",
            "cn-hk-eq-01-03.bilivideo.com",
        ]

        with (
            patch.object(dash_probe, "CdnConnection", FakeCdnConnection.factory(status_code=403)),
            patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
        ):
            results = await dash_probe.probe_dash_pools(sample, hosts=hosts)

        self.assertEqual(len(results), 3)
        for h in hosts:
            self.assertFalse(dash_common._mirror_is_sick(h))

    async def test_probe_dash_pools_host_locked_sample_does_not_poison_rewrites(self):
        sample = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1/2/3.m4s?os=cosovbv&deadline=1999999999"
        hosts = [
            "upos-sz-mirrorcosov.bilivideo.com",
            "upos-sz-mirroraliov.bilivideo.com",
            "cn-hk-eq-01-03.bilivideo.com",
        ]

        host_locked_cls = FakeCdnConnection.factory(
            chunks=[b"x" * 131072],
            on_read_response_headers=lambda conn: (
                make_cdn_response(206, {"content-length": "131072"})
                if "mirrorcosov" in conn.url
                else make_cdn_response(403)
            ),
        )

        with (
            patch.object(dash_probe, "CdnConnection", host_locked_cls),
            patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
        ):
            await dash_probe.probe_dash_pools(sample, hosts=hosts, range_bytes=131072)

        self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirroraliov.bilivideo.com"))
        self.assertFalse(dash_common._mirror_is_sick("cn-hk-eq-01-03.bilivideo.com"))

    async def test_maybe_schedule_dash_probe_gating_coalescing_and_proxy_reset(self):
        sample = f"https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline={int(time.time()) + 3600}"
        expired = f"https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline={int(time.time()) - 60}"
        mcdn = "https://d1.mcdn.bilivideo.cn/upgcxcode/1/2/3.m4s"

        with patch.dict(dash_common.appconf, {"dash": {"cdn_region": "overseas_hk_tw"}}):
            self.assertIsNone(dash_probe.maybe_schedule_dash_probe(sample, proxy_url=None))

        started = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def fake_probe(url, *, proxy_url=None, **kwargs):
            calls.append((url, proxy_url))
            started.set()
            await release.wait()
            return {
                "upos-sz-mirroraliov.bilivideo.com": {"status": 206, "bytes": 100, "latency_ms": 20.0, "bps": 1000000.0}
            }

        with (
            patch.dict(dash_common.appconf, {"dash": {"cdn_region": "auto"}}),
            patch.object(dash_probe, "probe_dash_pools", side_effect=fake_probe),
        ):
            self.assertIsNone(dash_probe.maybe_schedule_dash_probe(expired, proxy_url=None))
            self.assertIsNone(dash_probe.maybe_schedule_dash_probe(mcdn, proxy_url=None))

            t1 = dash_probe.maybe_schedule_dash_probe(sample, proxy_url=None)
            self.assertIsNotNone(t1)
            await started.wait()

            t2 = dash_probe.maybe_schedule_dash_probe(sample, proxy_url=None)
            self.assertIs(t1, t2)

            release.set()
            await t1
            self.assertEqual(len(calls), 1)

            self.assertIsNone(dash_probe.maybe_schedule_dash_probe(sample, proxy_url=None))

            t3 = dash_probe.maybe_schedule_dash_probe(sample, proxy_url="socks5://127.0.0.1:1080")
            self.assertIsNotNone(t3)
            await t3
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1][1], "socks5://127.0.0.1:1080")

    async def test_empty_probe_response_uses_retry_cooldown(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s"
        with (
            patch.object(dash_probe, "probe_dash_pools", AsyncMock(return_value={"host": {"status": 206, "bytes": 0}})),
            patch.object(dash_probe.time, "monotonic", return_value=10000.0),
        ):
            await dash_probe._run_background_probe(sample, None)
        self.assertEqual(
            10000.0 - dash_probe._last_probe_at,
            dash_probe._PROBE_COOLDOWN_SEC - dash_probe._PROBE_RETRY_COOLDOWN_SEC,
        )

    async def test_proxy_dash_triggers_probe_in_auto_mode(self):
        from miku.app import app
        from miku.dash import stream as dash_stream

        url = f"https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?deadline={int(time.time()) + 3600}"

        synthesized = url.replace("mirroraliov", "mirrorcosov")
        expired = url.replace(url.split("deadline=")[1], "1")

        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        with (
            patch.dict(dash_common.appconf, {"dash": {"cdn_region": "auto"}}),
            patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
            patch.object(dash_stream, "_lookup_track", return_value={"id": 80, "baseUrl": expired, "backupUrl": [url]}),
            patch.object(dash_stream, "_dash_candidate_urls", return_value=[synthesized, expired, url]),
            patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(
                dash_stream,
                "_fetch_dash_attempt",
                AsyncMock(return_value=(FakeCdnConnection(chunks=[b"A" * 100]), resp_206)),
            ),
            patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
            patch.object(dash_stream.playback_pool, "give", AsyncMock()),
            patch.object(dash_stream.Network, "get_media_proxy", return_value="socks5://127.0.0.1:1080"),
            patch.object(dash_stream, "maybe_schedule_dash_probe") as mock_sched,
        ):
            async with app.test_request_context(
                "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                headers={"Range": "bytes=0-99"},
            ):
                resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                body = await resp.get_data()

        self.assertEqual(body, b"A" * 100)
        mock_sched.assert_called_once_with(url, proxy_url="socks5://127.0.0.1:1080")

    async def test_probe_dash_pools_calibrates_exact_akamai_url_and_promotes_when_faster(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?os=upos&deadline=1999999999"
        akamai_url = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1/2/3.m4s?os=akam&deadline=1999999999"
        akamai_dup = "https://upos-hz-mirrorakam2.akamaized.net/upgcxcode/1/2/3.m4s?os=akam&deadline=1999999999"
        hosts = [
            "upos-sz-mirroraliov.bilivideo.com",
            "upos-sz-mirrorcosov.bilivideo.com",
        ]
        probed_urls = []

        async def speed_connect(conn):
            probed_urls.append(conn.url)
            host = (urlparse(conn.url).hostname or "").lower()
            await asyncio.sleep(0.005 if host.endswith(".akamaized.net") else 0.08)

        async def speed_chunks(conn):
            host = (urlparse(conn.url).hostname or "").lower()
            if not host.endswith(".akamaized.net"):
                await asyncio.sleep(0.12)
            yield b"x" * 262144

        speed_conn_cls = FakeCdnConnection.factory(
            status_code=206,
            response_headers={"content-length": "262144"},
            on_connect=speed_connect,
            on_iter_chunks=speed_chunks,
        )

        with (
            patch.object(dash_probe, "CdnConnection", speed_conn_cls),
            patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={"user-agent": "ua"})),
        ):
            results = await dash_probe.probe_dash_pools(
                sample,
                extra_urls=[akamai_url, akamai_dup],
                hosts=hosts,
                range_bytes=262144,
                concurrency=3,
            )

        self.assertIn(akamai_url, probed_urls)
        self.assertNotIn(akamai_dup, probed_urls)
        self.assertFalse(
            any(
                (urlparse(u).hostname or "").lower().endswith(".akamaized.net")
                and "upos" in parse_qs(urlparse(u).query).get("os", [])
                for u in probed_urls
            )
        )
        self.assertIn("upos-hz-mirrorakam.akamaized.net", results)
        self.assertIn("upos-hz-mirrorakam.akamaized.net", dash_common._mirror_calibrated)
        self.assertIn("upos-hz-mirrorakam.akamaized.net", dash_common._mirror_health)

        ordered = dash_common._order_urls_by_health(
            [
                "https://upos-sz-mirroraliov.bilivideo.com/a.m4s",
                "https://upos-sz-mirrorcosov.bilivideo.com/a.m4s",
                akamai_url,
            ]
        )
        self.assertEqual(ordered[0], akamai_url)

    async def test_probe_dash_pools_akamai_206_does_not_poison_host_locked_rewrites(self):
        sample = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1/2/3.m4s?os=cosovbv&deadline=1999999999"
        akamai_url = "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1/2/3.m4s?os=akam&deadline=1999999999"
        hosts = [
            "upos-sz-mirrorcosov.bilivideo.com",
            "upos-sz-mirroraliov.bilivideo.com",
            "cn-hk-eq-01-03.bilivideo.com",
        ]

        allowed_hosts = {"upos-sz-mirrorcosov.bilivideo.com", "upos-hz-mirrorakam.akamaized.net"}
        host_locked_akamai_cls = FakeCdnConnection.factory(
            chunks=[b"x" * 131072],
            on_read_response_headers=lambda conn: (
                make_cdn_response(206, {"content-length": "131072"})
                if (urlparse(conn.url).hostname or "").lower() in allowed_hosts
                else make_cdn_response(403)
            ),
        )

        with (
            patch.object(dash_probe, "CdnConnection", host_locked_akamai_cls),
            patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
        ):
            await dash_probe.probe_dash_pools(sample, extra_urls=[akamai_url], hosts=hosts, range_bytes=131072)

        self.assertIn("upos-hz-mirrorakam.akamaized.net", dash_common._mirror_calibrated)
        self.assertFalse(dash_common._mirror_is_sick("upos-sz-mirroraliov.bilivideo.com"))
        self.assertFalse(dash_common._mirror_is_sick("cn-hk-eq-01-03.bilivideo.com"))

    async def test_probe_single_host_refuses_non_bilivideo_rewrite(self):
        parsed = urlparse("https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?os=upos")
        sem = asyncio.Semaphore(1)
        with patch.object(dash_probe, "CdnConnection") as mock_conn:
            host, info = await dash_probe._probe_single_host(
                "upos-hz-mirrorakam.akamaized.net",
                parsed,
                {},
                "",
                131072,
                2.5,
                sem,
            )
        self.assertEqual(host, "upos-hz-mirrorakam.akamaized.net")
        self.assertTrue(info.get("skipped"))
        mock_conn.assert_not_called()

    async def test_proxy_dash_triggers_probe_with_akamai_extra_urls_in_auto_mode(self):
        from miku.app import app
        from miku.dash import stream as dash_stream

        deadline = int(time.time()) + 3600
        bili_url = f"https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?deadline={deadline}"
        akamai_url = f"https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1.m4s?os=akam&deadline={deadline}"

        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        with (
            patch.dict(dash_common.appconf, {"dash": {"cdn_region": "auto"}}),
            patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
            patch.object(
                dash_stream,
                "_lookup_track",
                return_value={"id": 80, "baseUrl": akamai_url, "backupUrl": [bili_url]},
            ),
            patch.object(dash_stream, "_dash_candidate_urls", return_value=[akamai_url, bili_url]),
            patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(
                dash_stream,
                "_fetch_dash_attempt",
                AsyncMock(return_value=(FakeCdnConnection(chunks=[b"A" * 100]), resp_206)),
            ),
            patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
            patch.object(dash_stream.playback_pool, "give", AsyncMock()),
            patch.object(dash_stream.Network, "get_media_proxy", return_value="socks5://127.0.0.1:1080"),
            patch.object(dash_stream, "maybe_schedule_dash_probe") as mock_sched,
        ):
            async with app.test_request_context(
                "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                headers={"Range": "bytes=0-99"},
            ):
                resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                body = await resp.get_data()

        self.assertEqual(body, b"A" * 100)
        mock_sched.assert_called_once_with(
            bili_url,
            proxy_url="socks5://127.0.0.1:1080",
            extra_urls=(akamai_url,),
        )

    async def test_maybe_schedule_dash_probe_supports_extra_urls_without_rewritable_sample(self):
        akamai_url = (
            f"https://upos-hz-mirrorakam.akamaized.net/upgcxcode/1.m4s?os=akam&deadline={int(time.time()) + 3600}"
        )
        calls = []

        async def fake_probe(url, *, extra_urls=None, proxy_url=None, **kwargs):
            calls.append((url, tuple(extra_urls or ()), proxy_url))
            return {
                "upos-hz-mirrorakam.akamaized.net": {
                    "status": 206,
                    "bytes": 100,
                    "latency_ms": 20.0,
                    "bps": 5000000.0,
                }
            }

        with (
            patch.dict(dash_common.appconf, {"dash": {"cdn_region": "auto"}}),
            patch.object(dash_probe, "probe_dash_pools", side_effect=fake_probe),
        ):
            t1 = dash_probe.maybe_schedule_dash_probe(None, proxy_url=None, extra_urls=[akamai_url])
            self.assertIsNotNone(t1)
            await t1
            self.assertEqual(calls, [(None, (akamai_url,), None)])
            self.assertIsNone(dash_probe.maybe_schedule_dash_probe(None, proxy_url=None, extra_urls=[akamai_url]))

    async def test_cooldown_gates_probe_before_url_parsing_and_skips_duplicate_ordering(self):
        from miku.app import app
        from miku.dash import stream as dash_stream

        deadline = int(time.time()) + 3600
        url1 = f"https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s?deadline={deadline}"
        url2 = f"https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s?deadline={deadline}"
        url3 = f"https://upos-sz-mirrorhwov.bilivideo.com/upgcxcode/1.m4s?deadline={deadline}"

        # Simulate active cooldown for proxy_url=None
        dash_probe._last_probe_proxy = None
        dash_probe._last_probe_at = time.monotonic()

        with (
            patch.dict(dash_common.appconf, {"dash": {"cdn_region": "auto"}}),
            patch.object(
                dash_probe, "_is_valid_probe_sample", side_effect=AssertionError("should not parse during cooldown")
            ),
            patch.object(
                dash_probe, "_pick_extra_probe_urls", side_effect=AssertionError("should not parse during cooldown")
            ),
        ):
            self.assertFalse(dash_probe.is_dash_probe_eligible(proxy_url=None))
            self.assertIsNone(dash_probe.maybe_schedule_dash_probe(url1, proxy_url=None, extra_urls=[url2]))

        resp_206 = SimpleNamespace(
            status_code=206,
            headers={"content-length": "100", "content-range": "bytes 0-99/1000"},
        )

        with (
            patch.dict(dash_common.appconf, {"dash": {"cdn_region": "auto"}}),
            patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
            patch.object(
                dash_stream,
                "_lookup_track",
                return_value={"id": 80, "baseUrl": url1, "backupUrl": [url2, url3]},
            ),
            patch.object(dash_stream, "_dash_candidate_urls", return_value=[url1, url2, url3]),
            patch.object(dash_stream, "_get_dash_hedge_delay", return_value=0.0),
            patch.object(dash_stream, "_order_urls_by_health", wraps=dash_stream._order_urls_by_health) as mock_order,
            patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=True)) as mock_safe,
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(
                dash_stream,
                "_fetch_dash_attempt",
                AsyncMock(return_value=(FakeCdnConnection(chunks=[b"A" * 100]), resp_206)),
            ),
            patch.object(dash_stream.playback_pool, "take", AsyncMock(return_value=None)),
            patch.object(dash_stream.playback_pool, "give", AsyncMock()),
            patch.object(dash_stream.Network, "get_media_proxy", return_value=None),
            patch.object(dash_stream, "maybe_schedule_dash_probe") as mock_sched,
        ):
            async with app.test_request_context(
                "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                headers={"Range": "bytes=0-99"},
            ):
                resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                body = await resp.get_data()

        self.assertEqual(resp.status_code, 206)
        self.assertEqual(body, b"A" * 100)
        # Probe skipped during cooldown, ordering ran only once, and only the attempted URL was SSRF-checked
        mock_sched.assert_not_called()
        self.assertEqual(mock_order.call_count, 1)
        self.assertEqual(mock_safe.await_count, 1)

    async def test_proxy_dash_returns_403_when_all_candidates_fail_lazy_ssrf(self):
        from miku.app import app
        from miku.dash import stream as dash_stream

        url1 = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1.m4s"
        url2 = "https://upos-sz-mirrorcosov.bilivideo.com/upgcxcode/1.m4s"

        with (
            patch.dict(dash_common.appconf, {"dash": {"cdn_region": "overseas"}}),
            patch.object(dash_stream, "_load_dash_data", AsyncMock(return_value={"dash": {}})),
            patch.object(dash_stream, "_lookup_track", return_value={"id": 80, "baseUrl": url1, "backupUrl": [url2]}),
            patch.object(dash_stream, "_dash_candidate_urls", return_value=[url1, url2]),
            patch.object(dash_stream, "_is_safe_dash_url_async", AsyncMock(return_value=False)) as mock_safe,
            patch.object(dash_stream, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(
                dash_stream,
                "_fetch_dash_attempt",
                AsyncMock(side_effect=AssertionError("unsafe URL should never be dialed")),
            ),
            patch.object(dash_stream.Network, "get_media_proxy", return_value=None),
        ):
            async with app.test_request_context(
                "/proxy/dash/BV1tG4y1R79c/0/video/80/7",
                headers={"Range": "bytes=0-99"},
            ):
                resp = await dash_stream._proxy_dash_impl.__wrapped__("BV1tG4y1R79c", 0, "video", 80, 7)
                body = await resp.get_data(as_text=True)

        self.assertEqual(resp.status_code, 403)
        self.assertEqual(body, "Forbidden: Invalid proxy target")
        self.assertEqual(mock_safe.await_count, 2)

    async def test_probe_rejects_non_media_error_pages_and_marks_sick(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        cases = [
            (
                200,
                {"content-type": "text/html; charset=utf-8"},
                [b"<!doctype html><html><body>Access Denied</body></html>"],
            ),
            (206, {"content-type": "application/json"}, [b'{"code": -403, "message": "Forbidden"}']),
            (200, {"content-type": "application/xml"}, [b'<?xml version="1.0"?><Error><Code>Denied</Code></Error>']),
            (206, {"content-type": "text/plain; charset=utf-8"}, [b"403 Forbidden: invalid signature"]),
            (200, {"content-type": "application/octet-stream"}, [b"<!doc", b"type html><html>blocked</html>"]),
            (206, {}, [b"  \r\n<?xml version='1.0'?><Error>Blocked</Error>"]),
        ]
        host = "upos-sz-mirroraliov.bilivideo.com"
        for status_code, resp_headers, chunks in cases:
            with self.subTest(status_code=status_code, content_type=resp_headers.get("content-type")):
                dash_common._mirror_health.clear()
                dash_common._mirror_calibrated.clear()
                fake_cls = FakeCdnConnection.factory(
                    status_code=status_code,
                    response_headers=resp_headers,
                    chunks=chunks,
                )
                with (
                    patch.object(dash_probe, "CdnConnection", fake_cls),
                    patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                    patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                ):
                    results = await dash_probe.probe_dash_pools(sample, hosts=[host], range_bytes=131072)

                info = results[host]
                self.assertEqual(info["status"], status_code)
                self.assertEqual(info["bytes"], 0)
                self.assertEqual(info["bps"], 0.0)
                self.assertEqual(info["error"], "non-media payload")
                self.assertNotIn(host, dash_common._mirror_calibrated)
                self.assertTrue(dash_common._mirror_is_sick(host))

    async def test_probe_rejects_non_sniffable_content_type_before_reading_body(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        host = "upos-sz-mirroraliov.bilivideo.com"
        for content_type in ("image/png", "font/woff2"):
            with self.subTest(content_type=content_type):
                dash_common._mirror_health.clear()
                dash_common._mirror_calibrated.clear()
                iter_called = False

                async def fail_if_read(_conn):
                    nonlocal iter_called
                    iter_called = True
                    yield b"\x89PNG\r\n\x1a\n"

                fake_cls = FakeCdnConnection.factory(
                    status_code=200,
                    response_headers={"content-type": content_type},
                    on_iter_chunks=fail_if_read,
                )
                with (
                    patch.object(dash_probe, "CdnConnection", fake_cls),
                    patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                    patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                ):
                    results = await dash_probe.probe_dash_pools(sample, hosts=[host], range_bytes=131072)

                self.assertFalse(iter_called)
                info = results[host]
                self.assertEqual(info["status"], 200)
                self.assertEqual(info["bytes"], 0)
                self.assertEqual(info["bps"], 0.0)
                self.assertEqual(info["error"], "non-media content-type")
                self.assertNotIn(host, dash_common._mirror_calibrated)
                self.assertTrue(dash_common._mirror_is_sick(host))

    async def test_probe_accepts_mislabeled_json_and_text_valid_fmp4_payloads(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        host = "upos-sz-mirroraliov.bilivideo.com"
        payloads = [
            (
                "ftyp",
                "application/json",
                [b"\x00\x00\x00\x18", b"ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + b"\x00" * 64],
            ),
            (
                "styp",
                "application/json; charset=utf-8",
                [b"\x00\x00\x00\x18stypmsdh\x00\x00\x00\x00msdhmsix" + b"\x00" * 64],
            ),
            (
                "moof",
                "text/plain",
                [b"\x00\x00\x00\x40moof\x00\x00\x00\x10mfhd\x00\x00\x00\x00\x00\x00\x00\x01" + b"\x00" * 64],
            ),
            (
                "sidx",
                "text/plain; charset=utf-8",
                [b"\x00\x00\x00\x2c", b"sidx\x00\x00\x00\x00\x00\x00\x00\x01" + b"\x00" * 64],
            ),
            ("binary", "application/json", [b"{\x00\xff\x8a\x12\x9b\x03\xfe\x11\x80\x00\x7f" + bytes(range(64))]),
        ]
        for label, content_type, chunks in payloads:
            with self.subTest(label=label, content_type=content_type):
                dash_common._mirror_health.clear()
                dash_common._mirror_calibrated.clear()
                expected_bytes = sum(len(c) for c in chunks)
                fake_cls = FakeCdnConnection.factory(
                    status_code=206,
                    response_headers={"content-type": content_type, "content-length": str(expected_bytes)},
                    chunks=chunks,
                )
                with (
                    patch.object(dash_probe, "CdnConnection", fake_cls),
                    patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                    patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                ):
                    results = await dash_probe.probe_dash_pools(sample, hosts=[host], range_bytes=131072)

                info = results[host]
                self.assertEqual(info["status"], 206)
                self.assertEqual(info["bytes"], expected_bytes)
                self.assertIsNone(info["error"])
                self.assertIn(host, dash_common._mirror_calibrated)
                self.assertFalse(dash_common._mirror_is_sick(host))

    async def test_probe_handles_missing_or_non_dict_response_headers(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        host = "upos-sz-mirroraliov.bilivideo.com"
        for raw_resp in (
            SimpleNamespace(status_code=206),
            SimpleNamespace(status_code=206, headers=None),
            SimpleNamespace(status_code=206, headers=[("content-type", "text/html")]),
        ):
            with self.subTest(resp=raw_resp):
                dash_common._mirror_health.clear()
                dash_common._mirror_calibrated.clear()
                fake_cls = FakeCdnConnection.factory(
                    chunks=[b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64],
                    on_read_response_headers=lambda _conn, resp=raw_resp: resp,
                )
                with (
                    patch.object(dash_probe, "CdnConnection", fake_cls),
                    patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
                    patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
                ):
                    results = await dash_probe.probe_dash_pools(sample, hosts=[host], range_bytes=131072)

                self.assertIsNone(results[host]["error"])
                self.assertIn(host, dash_common._mirror_calibrated)

    async def test_probe_error_pages_do_not_poison_403_or_412_mirrors(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        hosts = [
            "upos-sz-mirroraliov.bilivideo.com",
            "upos-sz-mirrorcosov.bilivideo.com",
            "upos-sz-mirrorcf1ov.bilivideo.com",
            "cn-hk-eq-01-03.bilivideo.com",
            "cn-sdjn-fx-01-01.bilivideo.com",
        ]

        def on_headers(conn):
            host = (urlparse(conn.url).hostname or "").lower()
            if host == "upos-sz-mirroraliov.bilivideo.com":
                return make_cdn_response(200, {"content-type": "text/html"})
            if host == "upos-sz-mirrorcosov.bilivideo.com":
                return make_cdn_response(206, {"content-type": "application/json"})
            if host == "upos-sz-mirrorcf1ov.bilivideo.com":
                return make_cdn_response(200, {"content-type": "image/png"})
            if host == "cn-hk-eq-01-03.bilivideo.com":
                return make_cdn_response(403)
            return make_cdn_response(412)

        async def on_chunks(conn):
            host = (urlparse(conn.url).hostname or "").lower()
            if host == "upos-sz-mirroraliov.bilivideo.com":
                yield b"<html><body>403 Forbidden</body></html>"
            elif host == "upos-sz-mirrorcosov.bilivideo.com":
                yield b'{"code": -403, "message": "denied"}'

        fake_cls = FakeCdnConnection.factory(
            on_read_response_headers=on_headers,
            on_iter_chunks=on_chunks,
        )

        with (
            patch.object(dash_probe, "CdnConnection", fake_cls),
            patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
        ):
            results = await dash_probe.probe_dash_pools(sample, hosts=hosts, range_bytes=131072)

        self.assertEqual(len(results), 5)
        for bad_host in (
            "upos-sz-mirroraliov.bilivideo.com",
            "upos-sz-mirrorcosov.bilivideo.com",
            "upos-sz-mirrorcf1ov.bilivideo.com",
        ):
            self.assertNotIn(bad_host, dash_common._mirror_calibrated)
            self.assertTrue(dash_common._mirror_is_sick(bad_host))
            self.assertEqual(results[bad_host]["bytes"], 0)
            self.assertTrue(results[bad_host]["error"])

        self.assertFalse(dash_common._mirror_is_sick("cn-hk-eq-01-03.bilivideo.com"))
        self.assertFalse(dash_common._mirror_is_sick("cn-sdjn-fx-01-01.bilivideo.com"))

    async def test_background_probe_error_pages_trigger_retry_cooldown(self):
        sample = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/1/2/3.m4s?deadline=1999999999"
        fake_cls = FakeCdnConnection.factory(
            status_code=200,
            response_headers={"content-type": "text/html"},
            chunks=[b"<!doctype html><html><body>blocked</body></html>"],
        )
        with (
            patch.object(dash_probe, "CdnConnection", fake_cls),
            patch.object(dash_probe, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(dash_probe, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(dash_probe, "_pick_pool_representatives", return_value=["upos-sz-mirroraliov.bilivideo.com"]),
            patch.object(dash_probe.time, "monotonic", return_value=20000.0),
        ):
            await dash_probe._run_background_probe(sample, None)

        self.assertEqual(
            20000.0 - dash_probe._last_probe_at,
            dash_probe._PROBE_COOLDOWN_SEC - dash_probe._PROBE_RETRY_COOLDOWN_SEC,
        )

        dash_probe.reset_probe_state()
        with (
            patch.object(
                dash_probe,
                "probe_dash_pools",
                AsyncMock(return_value={"host": {"status": 206, "bytes": 128, "error": "non-media payload"}}),
            ),
            patch.object(dash_probe.time, "monotonic", return_value=30000.0),
        ):
            await dash_probe._run_background_probe(sample, None)

        self.assertEqual(
            30000.0 - dash_probe._last_probe_at,
            dash_probe._PROBE_COOLDOWN_SEC - dash_probe._PROBE_RETRY_COOLDOWN_SEC,
        )


if __name__ == "__main__":
    unittest.main()
