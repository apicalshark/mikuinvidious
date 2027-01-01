# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.core.rate_limit as rate_limit
import miku.dash.fetch as dash_fetch
import miku.views.audio as views_audio
import miku.views.bangumi as views_bangumi
import miku.views.home as views_home
import miku.views.live as views_live
import miku.views.space as views_space
import miku.views.video as views_video
from fake_api import FakeApi
from fake_redis import FakeRedis
from miku.api.exceptions import ResponseCodeException
from miku.app import app


class _SlowGate:
    def __init__(self):
        self.calls = 0
        self.started = asyncio.Event()
        self.release = asyncio.Event()


class TestViewSingleflight(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        self.addCleanup(dash_fetch._dash_mem.clear)
        self.addCleanup(dash_fetch._dash_pgc_ctx_mem.clear)

    async def _run_coalesced(self, coros, gate: _SlowGate, *, sf=None, sf_key: str | None = None):
        with patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}):
            tasks = [asyncio.create_task(c) for c in coros]
            wait_started = asyncio.create_task(gate.started.wait())
            try:
                done, _pending = await asyncio.wait(
                    [*tasks, wait_started],
                    timeout=2.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if wait_started not in done:
                    self.fail("Loader never reached gate.started before request tasks completed or timed out")
                if sf is not None and sf_key is not None:
                    loop = asyncio.get_running_loop()
                    expected_waiters = len(tasks)

                    async def _wait_followers():
                        while True:
                            entry = sf._loops.get(loop, {}).get(sf_key)
                            if entry is not None and entry.waiters >= expected_waiters:
                                return
                            await asyncio.sleep(0)

                    await asyncio.wait_for(_wait_followers(), timeout=2.0)
                gate.release.set()
                return await asyncio.wait_for(asyncio.gather(*tasks), timeout=2.0)
            except BaseException:
                gate.release.set()
                wait_started.cancel()
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, wait_started, return_exceptions=True)
                raise

    async def test_home_view_coalesces_concurrent_cold_misses(self):
        gate = _SlowGate()

        async def fake_get_videos():
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return {"item": [{"bvid": "BV1xx411c7mD", "title": "Home Video", "owner": {"name": "Up", "mid": 1}}]}

        with (
            patch.object(views_home, "cache_minutes", return_value=0),
            patch.object(views_home.homepage, "get_videos", side_effect=fake_get_videos),
            patch.object(views_home, "render_template_with_theme", AsyncMock(return_value="<html>home</html>")),
        ):

            async def hit():
                async with app.test_request_context("/"):
                    return await views_home.home_view()

            results = await self._run_coalesced(
                [hit() for _ in range(5)], gate, sf=views_home._home_sf, sf_key="home:data"
            )

        self.assertEqual(gate.calls, 1)
        for res in results:
            body = res if isinstance(res, str) else await res.get_data(as_text=True)
            self.assertIn("home", body)

    async def test_video_view_coalesces_cold_misses_and_never_neg_caches_404(self):
        gate = _SlowGate()
        fake_vinfo = {
            "bvid": "BV1xx411c7mD",
            "title": "Test Video",
            "pic": "https://i0.hdslb.com/bfs/archive/a.jpg",
            "desc": "desc",
            "owner": {"name": "Up", "mid": 1},
            "stat": {"view": 1, "like": 1, "coin": 1, "favorite": 1, "share": 1, "danmaku": 1},
            "pubdate": 1700000000,
        }

        async def fake_get_info():
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return dict(fake_vinfo)

        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(side_effect=fake_get_info)
        fake_video.get_tags = AsyncMock(return_value=[])
        fake_video.get_related = AsyncMock(return_value=[])
        fake_video.get_pages = AsyncMock(return_value=[{"page": 1, "part": "P1", "cid": 100}])

        with (
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>video</html>")),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
        ):

            async def hit():
                async with app.test_request_context("/video/BV1xx411c7mD"):
                    return await views_video.video_view("BV1xx411c7mD")

            await self._run_coalesced(
                [hit() for _ in range(5)], gate, sf=views_video._video_sf, sf_key="BV1xx411c7mD:0"
            )

        self.assertEqual(gate.calls, 1)

        seq_video = MagicMock()
        seq_video.get_info = AsyncMock(side_effect=[ResponseCodeException(-404, "啥都木有"), dict(fake_vinfo)])
        seq_video.get_tags = AsyncMock(return_value=[])
        seq_video.get_related = AsyncMock(return_value=[])
        seq_video.get_pages = AsyncMock(return_value=[{"page": 1, "part": "P1", "cid": 100}])

        with (
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video.video, "Video", return_value=seq_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>video</html>")),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
        ):
            async with app.test_request_context("/video/BV1xx411c7xx"):
                first = await views_video.video_view("BV1xx411c7xx")
            async with app.test_request_context("/video/BV1xx411c7xx"):
                second = await views_video.video_view("BV1xx411c7xx")

        self.assertEqual(first[1], 404)
        self.assertNotIsInstance(second, tuple)
        self.assertEqual(seq_video.get_info.await_count, 2)

    async def test_video_view_never_caches_fallback_vset_and_recovers_fresh_cache_on_error(self):
        fake_vinfo = {"bvid": "BV1xx411c7mD", "title": "Multi-part", "owner": {"mid": 1, "name": "Up"}}
        timeout_video = MagicMock()
        timeout_video.get_info = AsyncMock(return_value=dict(fake_vinfo))
        timeout_video.get_tags = AsyncMock(return_value=[])
        timeout_video.get_related = AsyncMock(return_value=[])
        timeout_video.get_pages = AsyncMock(side_effect=TimeoutError("pages timeout"))

        cache_set_mock = AsyncMock()
        with (
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", cache_set_mock),
            patch.object(views_video.video, "Video", return_value=timeout_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>ok</html>")),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                resp = await views_video.video_view("BV1xx411c7mD")
        self.assertEqual(resp.status_code, 200)
        cache_set_mock.assert_not_awaited()

        fresh_cached = {
            "vinfo": dict(fake_vinfo),
            "vtags": [],
            "vrelated": [],
            "vset": [{"page": 1, "part": "P1"}, {"page": 2, "part": "P2"}],
        }
        failing_video = MagicMock()
        failing_video.get_info = AsyncMock(side_effect=RuntimeError("boom"))
        failing_video.get_tags = AsyncMock(return_value=[])
        failing_video.get_related = AsyncMock(return_value=[])
        failing_video.get_pages = AsyncMock(return_value=[])
        with (
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_get_stale", AsyncMock(return_value=(fresh_cached, False))),
            patch.object(views_video.video, "Video", return_value=failing_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>hit</html>")),
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                recovered = await views_video.video_view("BV1xx411c7mD")
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.headers.get("X-Cache"), "HIT")

    async def test_get_user_profile_cached_validates_mid_and_fetch_owner_meta_handles_invalid_mid(self):
        from miku.api.exceptions import ArgsException
        from miku.services import user_profile as svc_user_profile

        cache_get_mock = AsyncMock(side_effect=AssertionError("cache_get must not be called for invalid mid"))
        with (
            patch.object(svc_user_profile, "cache_get_stale", cache_get_mock),
            patch.object(svc_user_profile, "_user_profile_neg_cache", MagicMock(get=MagicMock(return_value=None))),
        ):
            for blank in (None, "", "   "):
                with self.subTest(blank=blank):
                    res = await svc_user_profile.get_user_profile_cached(blank)
                    self.assertIsNone(res.data)
                    self.assertIsNone(res.error)

            for bad_mid in ("abc", "0", "-5", "123abc", 0, -5, True, False, 1.5):
                with self.subTest(bad_mid=bad_mid):
                    res = await svc_user_profile.get_user_profile_cached(bad_mid)
                    self.assertIsNone(res.data)
                    self.assertIsInstance(res.error, ArgsException)
            cache_get_mock.assert_not_awaited()

        fake_user = MagicMock()
        fake_user.get_user_info = AsyncMock(return_value={"name": "Miku", "face": "https://i0.hdslb.com/face.jpg"})
        with (
            patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(svc_user_profile, "cache_set", AsyncMock()),
            patch.object(svc_user_profile.user, "User", return_value=fake_user) as user_cls,
        ):
            svc_user_profile._user_profile_neg_cache.clear()
            ok_res = await svc_user_profile.get_user_profile_cached(" 12345 ")
        self.assertEqual(ok_res.data, {"name": "Miku", "face": "https://i0.hdslb.com/face.jpg"})
        self.assertEqual(user_cls.call_args.args[0], 12345)

        owner_meta = await views_video._fetch_owner_meta({"owner": {"mid": "abc"}})
        self.assertEqual(owner_meta, {})

    async def test_video_view_retries_get_info_once_on_timeout_and_caches_result(self):
        fake_vinfo = {
            "bvid": "BV1JLUEzREP1",
            "title": "Recovered Video",
            "owner": {"mid": 1, "name": "Up"},
        }
        flaky_video = MagicMock()
        flaky_video.get_info = AsyncMock(side_effect=[TimeoutError(), dict(fake_vinfo)])
        flaky_video.get_tags = AsyncMock(return_value=[{"tag_name": "miku"}])
        flaky_video.get_related = AsyncMock(return_value=[])
        flaky_video.get_pages = AsyncMock(return_value=[{"page": 1, "part": "P1", "cid": 100}])

        cache_set_mock = AsyncMock()
        sleep_mock = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", cache_set_mock),
            patch.object(views_video.video, "Video", return_value=flaky_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>ok</html>")),
            patch.object(views_video.asyncio, "sleep", sleep_mock),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
        ):
            async with app.test_request_context("/video/BV1JLUEzREP1"):
                resp = await views_video.video_view("BV1JLUEzREP1")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Cache"), "MISS")
        self.assertEqual(flaky_video.get_info.await_count, 2)
        sleep_mock.assert_awaited_once()
        cache_set_mock.assert_awaited_once()

    async def test_video_view_timeout_exhaustion_uses_stale_cache_or_returns_500_uncached(self):
        fake_vinfo = {
            "bvid": "BV1JLUEzREP1",
            "title": "Stale Video",
            "owner": {"mid": 1, "name": "Up"},
        }
        stale_cached = {
            "vinfo": dict(fake_vinfo),
            "vtags": [],
            "vrelated": [],
            "vset": [{"page": 1, "part": "P1"}],
        }

        stale_video = MagicMock()
        stale_video.get_info = AsyncMock(side_effect=[TimeoutError(), TimeoutError()])
        stale_video.get_tags = AsyncMock(return_value=[])
        stale_video.get_related = AsyncMock(return_value=[])
        stale_video.get_pages = AsyncMock(return_value=[])

        cache_set_stale = AsyncMock()
        sleep_stale = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_get_stale", AsyncMock(return_value=(stale_cached, True))),
            patch.object(views_video, "cache_set", cache_set_stale),
            patch.object(views_video.video, "Video", return_value=stale_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>stale</html>")),
            patch.object(views_video.asyncio, "sleep", sleep_stale),
        ):
            async with app.test_request_context("/video/BV1JLUEzREP1"):
                stale_resp = await views_video.video_view("BV1JLUEzREP1")

        self.assertEqual(stale_resp.status_code, 200)
        self.assertEqual(stale_resp.headers.get("X-Cache"), "STALE")
        self.assertEqual(stale_video.get_info.await_count, 2)
        sleep_stale.assert_awaited_once()
        cache_set_stale.assert_not_awaited()

        err_video = MagicMock()
        err_video.get_info = AsyncMock(side_effect=[TimeoutError(), TimeoutError()])
        err_video.get_tags = AsyncMock(return_value=[])
        err_video.get_related = AsyncMock(return_value=[])
        err_video.get_pages = AsyncMock(return_value=[])

        cache_set_err = AsyncMock()
        sleep_err = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(views_video, "cache_set", cache_set_err),
            patch.object(views_video.video, "Video", return_value=err_video),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>err</html>")),
            patch.object(views_video.asyncio, "sleep", sleep_err),
        ):
            async with app.test_request_context("/video/BV1JLUEzREP1"):
                err_resp = await views_video.video_view("BV1JLUEzREP1")

        self.assertIsInstance(err_resp, tuple)
        self.assertEqual(err_resp[1], 500)
        self.assertEqual(err_video.get_info.await_count, 2)
        sleep_err.assert_awaited_once()
        cache_set_err.assert_not_awaited()

    async def test_video_view_shares_canonical_cache_across_parts_and_locales(self):
        bvid = "BV1xx411c7mD"
        pages = [
            {"page": 1, "part": "P1", "cid": 1001},
            {"page": 2, "part": "P2", "cid": 1002},
            {"page": 3, "part": "P3", "cid": 1003},
        ]
        fake_vinfo = {
            "bvid": bvid,
            "title": "Multi-part Video",
            "owner": {"mid": 1, "name": "Up"},
            "pages": pages,
        }
        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(return_value=dict(fake_vinfo))
        fake_video.get_tags = AsyncMock(return_value=[{"tag_name": "miku"}])
        fake_video.get_related = AsyncMock(return_value=[{"bvid": "BV1yy411c7mD", "title": "Rel"}])
        fake_video.get_pages = AsyncMock(return_value=pages)

        cache_store = {}

        async def fake_cache_get(cache_name, _ttl):
            return cache_store.get(cache_name)

        async def fake_cache_set(cache_name, value, _ttl):
            cache_store[cache_name] = value

        render_mock = AsyncMock(return_value="<html>video</html>")
        dash_mock = AsyncMock(return_value=None)
        client = app.test_client()

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(side_effect=fake_cache_get)),
            patch.object(views_video, "cache_set", AsyncMock(side_effect=fake_cache_set)),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", render_mock),
            patch("miku.dash.fetch.video_get_dash_for_qn", dash_mock),
        ):
            r1 = await client.get(f"/video/{bvid}?p=1")
            r2 = await client.get(f"/video/{bvid}?p=2")
            r3 = await client.get(f"/video/{bvid}?p=3")
            r_en = await client.get(f"/video/{bvid}?p=2", headers={"Cookie": "bili_locale=en"})
            r_en_hit = await client.get(f"/video/{bvid}?p=3", headers={"Cookie": "bili_locale=en"})
            if views_video._background_tasks:
                await asyncio.gather(*list(views_video._background_tasks), return_exceptions=True)

        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.headers.get("X-Cache"), "MISS")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.headers.get("X-Cache"), "HIT")
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.headers.get("X-Cache"), "HIT")
        self.assertEqual(r_en.status_code, 200)
        self.assertEqual(r_en.headers.get("X-Cache"), "MISS")
        self.assertEqual(r_en_hit.status_code, 200)
        self.assertEqual(r_en_hit.headers.get("X-Cache"), "HIT")

        self.assertEqual(fake_video.get_info.await_count, 2)
        self.assertEqual(fake_video.get_related.await_count, 2)
        self.assertEqual(fake_video.get_tags.await_count, 2)
        self.assertEqual([call.args for call in fake_video.get_tags.await_args_list], [(0,), (0,)])
        self.assertEqual(sorted(cache_store.keys()), [f"video:data:{bvid}:0", f"video:data:{bvid}:0:en"])
        self.assertEqual([call.kwargs["idx"] for call in render_mock.await_args_list], [0, 1, 2, 1, 2])
        self.assertEqual([call.args[1] for call in dash_mock.await_args_list], [0, 1])

    async def test_video_view_coalesces_concurrent_cold_requests_across_parts_and_serves_stale(self):
        bvid = "BV1xx411c7mD"
        pages = [
            {"page": 1, "part": "P1", "cid": 2001},
            {"page": 2, "part": "P2", "cid": 2002},
        ]
        gate = _SlowGate()

        async def fake_get_info():
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return {
                "bvid": bvid,
                "title": "Concurrent Multi-part",
                "owner": {"mid": 1, "name": "Up"},
                "pages": pages,
            }

        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(side_effect=fake_get_info)
        fake_video.get_tags = AsyncMock(return_value=[{"tag_name": "miku"}])
        fake_video.get_related = AsyncMock(return_value=[])
        fake_video.get_pages = AsyncMock(return_value=pages)

        render_mock = AsyncMock(return_value="<html>video</html>")
        with (
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", render_mock),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
        ):

            async def hit(part_num: int):
                async with app.test_request_context(f"/video/{bvid}?p={part_num}"):
                    return await views_video.video_view(bvid)

            await self._run_coalesced(
                [hit(1), hit(2)],
                gate,
                sf=views_video._video_sf,
                sf_key=f"{bvid}:0",
            )

        self.assertEqual(gate.calls, 1)
        self.assertEqual(fake_video.get_tags.await_args_list[0].args, (0,))
        self.assertEqual(sorted(call.kwargs["idx"] for call in render_mock.await_args_list), [0, 1])

        stale_payload = {
            "vinfo": {"bvid": bvid, "title": "Stale Multi-part", "owner": {"mid": 1, "name": "Up"}},
            "vtags": [],
            "vrelated": [],
            "vset": pages,
        }
        stale_store = {f"video:data:{bvid}:0": stale_payload}

        async def fake_cache_get_stale(cache_name, _ttl):
            if cache_name in stale_store:
                return stale_store[cache_name], True
            return None, False

        failing_video = MagicMock()
        failing_video.get_info = AsyncMock(side_effect=RuntimeError("risk control"))
        failing_video.get_tags = AsyncMock(return_value=[])
        failing_video.get_related = AsyncMock(return_value=[])
        failing_video.get_pages = AsyncMock(return_value=[])

        stale_render = AsyncMock(return_value="<html>stale</html>")
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_get_stale", AsyncMock(side_effect=fake_cache_get_stale)),
            patch.object(views_video.video, "Video", return_value=failing_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", stale_render),
        ):
            async with app.test_request_context(f"/video/{bvid}?p=2"):
                stale_resp = await views_video.video_view(bvid)

        self.assertEqual(stale_resp.status_code, 200)
        self.assertEqual(stale_resp.headers.get("X-Cache"), "STALE")
        self.assertEqual(stale_resp.headers.get("X-Degraded"), "risk-control")
        self.assertEqual(stale_render.await_args.kwargs["idx"], 1)

    async def test_space_and_author_views_coalesce_cold_misses(self):
        space_gate = _SlowGate()

        async def fake_uinfo():
            space_gate.calls += 1
            space_gate.started.set()
            await space_gate.release.wait()
            return {"mid": 12345, "name": "Creator", "face": "https://i0.hdslb.com/f.jpg", "sign": "hi"}

        fake_user = MagicMock()
        fake_user._degraded = False
        fake_user._videos_load_failed = False
        fake_user.get_user_info = AsyncMock(side_effect=fake_uinfo)
        fake_user.get_videos = AsyncMock(
            return_value={
                "list": {"vlist": [{"bvid": "BV1xx411c7mD", "title": "V"}]},
                "page": {"count": 1, "pn": 1, "ps": 30},
            }
        )

        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space.user, "User", return_value=fake_user),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>space</html>")),
        ):

            async def hit_space():
                async with app.test_request_context("/space/12345"):
                    return await views_space.space_view("12345")

            async def hit_space_json():
                async with app.test_request_context("/space/12345/json"):
                    return await views_space.space_json_feed("12345")

            await self._run_coalesced(
                [hit_space(), hit_space(), hit_space_json()],
                space_gate,
                sf=views_space._space_sf,
                sf_key="12345:1",
            )

        self.assertEqual(space_gate.calls, 1)

        retry_gate = _SlowGate()
        retry_calls = 0

        async def fail_then_recover_uinfo():
            nonlocal retry_calls
            retry_calls += 1
            if retry_calls == 1:
                retry_gate.calls += 1
                retry_gate.started.set()
                await retry_gate.release.wait()
                raise RuntimeError("transient initial failure")
            await asyncio.sleep(0)
            return {"mid": 54321, "name": "Recovered", "face": "https://i0.hdslb.com/r.jpg", "sign": ""}

        retry_user = MagicMock()
        retry_user._degraded = False
        retry_user._videos_load_failed = False
        retry_user.get_user_info = AsyncMock(side_effect=fail_then_recover_uinfo)
        retry_user.get_videos = AsyncMock(return_value={"list": {"vlist": []}, "page": {"count": 0, "pn": 1, "ps": 30}})
        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space.user, "User", return_value=retry_user),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>recovered</html>")),
        ):

            async def hit_retry_space():
                async with app.test_request_context("/space/54321"):
                    return await views_space.space_view("54321")

            retry_responses = await self._run_coalesced(
                [hit_retry_space() for _ in range(5)],
                retry_gate,
                sf=views_space._space_sf,
                sf_key="54321:1",
            )

        self.assertEqual(retry_calls, 2)
        self.assertTrue(all(r.status_code == 200 for r in retry_responses))

        json_fail_user = MagicMock()
        json_fail_user._degraded = False
        json_fail_user._videos_load_failed = False
        json_fail_user.get_user_info = AsyncMock(side_effect=RuntimeError("profile unavailable"))
        json_fail_user.get_videos = AsyncMock(
            return_value={"list": {"vlist": []}, "page": {"count": 0, "pn": 1, "ps": 30}}
        )
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space.user, "User", return_value=json_fail_user),
        ):
            async with app.test_request_context("/space/98765/json"):
                json_fail_resp = await views_space.space_json_feed("98765")

        self.assertEqual(json_fail_resp.status_code, 502)
        self.assertEqual(json_fail_user.get_user_info.await_count, 1)

        author_gate = _SlowGate()

        async def fake_articles(**kwargs):
            author_gate.calls += 1
            author_gate.started.set()
            await author_gate.release.wait()
            return {"articles": []}

        author_user = MagicMock()
        author_user.get_user_info = AsyncMock(return_value={"mid": 12345, "name": "Creator"})
        author_user.get_articles = AsyncMock(side_effect=fake_articles)
        author_user.get_opus_articles = AsyncMock(return_value={"items": []})

        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space.user, "User", return_value=author_user),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>author</html>")),
        ):

            async def hit_author():
                async with app.test_request_context("/author/12345"):
                    return await views_space.author_view("12345")

            await self._run_coalesced(
                [hit_author() for _ in range(5)], author_gate, sf=views_space._author_sf, sf_key="12345:1"
            )

        self.assertEqual(author_gate.calls, 1)

    async def test_empty_space_profile_recovery_is_html_only_and_coalesced(self):
        for missing in (None, {}):
            with self.subTest(missing=missing):
                gate = _SlowGate()

                async def recover(mid, gate=gate):
                    gate.calls += 1
                    gate.started.set()
                    await gate.release.wait()
                    return {"mid": 123, "name": "Recovered"}

                with (
                    patch.object(views_space, "cache_minutes", return_value=0),
                    patch.object(
                        views_space,
                        "_load_space_page1_shared",
                        AsyncMock(return_value=(missing, {"list": {"vlist": []}}, False, False)),
                    ),
                    patch.object(views_space, "_recover_space_profile", side_effect=recover),
                    patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="ok")),
                ):

                    async def html():
                        async with app.test_request_context("/space/123"):
                            return await views_space.space_view("123")

                    responses = await self._run_coalesced(
                        [html() for _ in range(5)], gate, sf=views_space._space_profile_sf, sf_key="123"
                    )
                    self.assertTrue(all(r.status_code == 200 for r in responses))
                    self.assertEqual(gate.calls, 1)
                    async with app.test_request_context("/space/123/json"):
                        await views_space.space_json_feed("123")
                    self.assertEqual(gate.calls, 1)

    async def test_paginated_and_search_space_profile_recovery_is_coalesced(self):
        for path, missing in (("/space/123?i=2", None), ("/space/123?q=miku", {})):
            with self.subTest(path=path, missing=missing):
                gate = _SlowGate()

                async def recover(mid, gate=gate):
                    gate.calls += 1
                    gate.started.set()
                    await gate.release.wait()
                    return {"mid": 123, "name": "Recovered"}

                with (
                    patch.object(views_space, "cache_minutes", return_value=0),
                    patch.object(
                        views_space,
                        "_fetch_space_upstream",
                        AsyncMock(return_value=(missing, {"list": {"vlist": []}}, False, False)),
                    ),
                    patch.object(views_space, "_recover_space_profile", side_effect=recover),
                    patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="ok")),
                ):

                    async def html(path=path):
                        async with app.test_request_context(path):
                            return await views_space.space_view("123")

                    responses = await self._run_coalesced(
                        [html() for _ in range(5)], gate, sf=views_space._space_profile_sf, sf_key="123"
                    )
                    self.assertTrue(all(r.status_code == 200 for r in responses))
                    self.assertEqual(gate.calls, 1)

    async def test_read_view_coalesces_scrapes_and_negative_caches_only_404(self):
        gate = _SlowGate()
        opus_html = (
            "<html><head><title>Opus</title></head><body>"
            "<div class='opus-module-content'><p>Article paragraph text for testing.</p></div>"
            "</body></html>"
        )

        class _Resp:
            def __init__(self, status_code, text):
                self.status_code = status_code
                self.text = text
                self.url = "https://www.bilibili.com/opus/987654321"

            async def aclose(self):
                return None

        async def fake_send(req, **kwargs):
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return _Resp(200, opus_html)

        fake_client = MagicMock()
        fake_client.build_request = MagicMock(return_value=object())
        fake_client.send = AsyncMock(side_effect=fake_send)

        fake_opus = MagicMock()
        fake_opus.get_info = AsyncMock(return_value={"item": {"modules": []}})

        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=fake_client)),
            patch.object(views_space, "article_to_html", return_value="<p>Article paragraph text.</p>"),
            patch.object(views_space, "get_article_info", return_value={"title": "Opus", "author": {"name": "A"}}),
            patch.object(views_space.opus, "Opus", return_value=fake_opus),
            patch.object(
                views_space,
                "_fetch_article_comments",
                AsyncMock(return_value=({"page": {"count": 0}, "replies": []}, "987654321", 11, False, False)),
            ),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>opus</html>")),
        ):

            async def hit_opus():
                async with app.test_request_context("/opus/987654321"):
                    return await views_space.read_view("987654321")

            await self._run_coalesced(
                [hit_opus() for _ in range(5)], gate, sf=views_space._article_sf, sf_key="opus:987654321"
            )

        self.assertEqual(gate.calls, 1)

        if hasattr(views_space, "_article_neg_cache"):
            views_space._article_neg_cache.clear()

        not_found_client = MagicMock()
        not_found_client.build_request = MagicMock(return_value=object())
        not_found_client.send = AsyncMock(return_value=_Resp(404, "not found"))

        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=not_found_client)),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>err</html>")),
        ):
            async with app.test_request_context("/opus/404404"):
                r1 = await views_space.read_view("404404")
            async with app.test_request_context("/opus/404404"):
                r2 = await views_space.read_view("404404")

        self.assertEqual(r1[1], 404)
        self.assertEqual(r2[1], 404)
        self.assertEqual(not_found_client.send.await_count, 1)

        with (
            patch.dict(views_space.appconf["render"], {"use_pandoc": True, "article_allowed_formats": ["txt"]}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=not_found_client)),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>err</html>")),
        ):
            async with app.test_request_context("/opus/404405?format=txt"):
                exp_404 = await views_space.read_view("404405")
        self.assertEqual(exp_404[1], 404)
        self.assertEqual(views_space._article_neg_cache.get("opus:404405"), 404)

        views_space._article_neg_cache.set("cv:777", 404)
        with (
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(views_space, "cache_get", AsyncMock(return_value={"opus_id": "888888"})),
        ):
            async with app.test_request_context("/read/cv777"):
                redir = await views_space.read_view("cv777")
        self.assertEqual(redir.status_code, 302)
        self.assertIn("/opus/888888", redir.headers.get("Location", ""))

        mobile_cached = {
            "arinfo": {"title": "Mobile", "author": {"mid": 1, "name": "U", "face": ""}},
            "content": "<p>ok</p>",
        }

        async def alias_cache_get(k, ttl):
            if k == "read:data:v2:cv123456:cv":
                return mobile_cached
            return None

        mobile_client = MagicMock()
        mobile_client.build_request = MagicMock(return_value=object())
        mobile_client.send = AsyncMock(return_value=_Resp(500, "err"))
        with (
            patch.object(views_space, "cache_minutes", return_value=10),
            patch.object(views_space, "cache_get", side_effect=alias_cache_get),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space, "get_wbi_mixin_key", AsyncMock(return_value="")),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=mobile_client)),
            patch.object(views_space.asyncio, "sleep", AsyncMock()),
            patch.object(views_space, "_fetch_article_comments", AsyncMock(return_value=({}, "123", 12, False, False))),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>mobile</html>")),
        ):
            async with app.test_request_context("/read/mobile/123456"):
                m_resp = await views_space.read_view("123456")
            async with app.test_request_context("/read/cv123456"):
                c_resp = await views_space.read_view("cv123456")
        self.assertEqual(m_resp.status_code, 200)
        self.assertEqual(c_resp.status_code, 200)

        error_client = MagicMock()
        error_client.build_request = MagicMock(return_value=object())
        error_client.send = AsyncMock(return_value=_Resp(500, "err"))

        with (
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=error_client)),
            patch.object(views_space.asyncio, "sleep", AsyncMock()),
            patch.object(views_space.opus, "Opus", return_value=MagicMock(get_info=AsyncMock(return_value={}))),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>err</html>")),
        ):
            async with app.test_request_context("/opus/502502"):
                e1 = await views_space.read_view("502502")
            async with app.test_request_context("/opus/502502"):
                e2 = await views_space.read_view("502502")

        self.assertEqual(e1[1], 502)
        self.assertEqual(e2[1], 502)
        self.assertEqual(error_client.send.await_count, 10)

    async def test_read_view_pandoc_exports_return_safe_headers_and_media_types(self):
        class _Resp:
            def __init__(self, status_code, text):
                self.status_code = status_code
                self.text = text

            async def aclose(self):
                return None

        upstream_html = (
            '<div id="read-article-holder">'
            '<p>&lt;div data-miku-marker="pandoc-unescaped"&gt;hello&lt;/div&gt;</p>'
            "</div>"
        )
        ok_client = MagicMock()
        ok_client.build_request = MagicMock(return_value=object())
        ok_client.send = AsyncMock(return_value=_Resp(200, upstream_html))

        async def fake_article_to_any(_text, fmt):
            if fmt == "plain":
                return '<div data-miku-marker="pandoc-unescaped">hello</div>\n'
            if fmt == "markdown":
                return "# Title\n\nhello\n"
            if fmt == "html":
                return "<p>hello</p>"
            if fmt == "docx":
                return b"PK\x03\x04\xff\xfedocx"
            return ""

        client = app.test_client()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.dict(
                views_space.appconf["render"],
                {"use_pandoc": True, "article_allowed_formats": ["plain", "markdown", "html", "docx"]},
            ),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space, "get_wbi_mixin_key", AsyncMock(return_value="")),
            patch.object(views_space.article.Article, "get_info", AsyncMock(return_value={})),
            patch.object(views_space.opus.Opus, "get_info", AsyncMock(return_value={})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=ok_client)),
            patch.object(views_space, "article_to_any", side_effect=fake_article_to_any),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>err</html>")),
        ):
            resp_plain = await client.get("/read/cv12345?format=plain")
            body_plain = await resp_plain.get_data(as_text=True)
            self.assertEqual(resp_plain.status_code, 200)
            self.assertFalse(resp_plain.headers.get("Content-Type", "").lower().startswith("text/html"))
            self.assertEqual(resp_plain.headers.get("Content-Type"), "text/plain; charset=utf-8")
            self.assertEqual(resp_plain.headers.get("Content-Disposition"), 'attachment; filename="article-12345.txt"')
            self.assertEqual(resp_plain.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp_plain.headers.get("Content-Security-Policy"), "sandbox")
            self.assertIn('data-miku-marker="pandoc-unescaped"', body_plain)

            resp_md = await client.get("/read/cv12345?format=markdown")
            self.assertEqual(resp_md.status_code, 200)
            self.assertEqual(resp_md.headers.get("Content-Type"), "text/markdown; charset=utf-8")
            self.assertEqual(resp_md.headers.get("Content-Disposition"), 'attachment; filename="article-12345.md"')
            self.assertEqual(resp_md.headers.get("Content-Security-Policy"), "sandbox")

            resp_html = await client.get("/read/cv12345?format=html")
            self.assertEqual(resp_html.status_code, 200)
            self.assertEqual(resp_html.headers.get("Content-Type"), "text/html; charset=utf-8")
            self.assertEqual(resp_html.headers.get("Content-Disposition"), 'attachment; filename="article-12345.html"')
            self.assertEqual(resp_html.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp_html.headers.get("Content-Security-Policy"), "sandbox")

            resp_opus = await client.get("/opus/987654?format=plain")
            self.assertEqual(resp_opus.status_code, 200)
            self.assertFalse(resp_opus.headers.get("Content-Type", "").lower().startswith("text/html"))
            self.assertEqual(resp_opus.headers.get("Content-Disposition"), 'attachment; filename="article-987654.txt"')
            self.assertEqual(resp_opus.headers.get("Content-Security-Policy"), "sandbox")

            resp_docx = await client.get("/read/cv12345?format=docx")
            self.assertEqual(resp_docx.status_code, 200)
            self.assertEqual(resp_docx.headers.get("Content-Type"), "application/octet-stream")
            self.assertEqual(resp_docx.headers.get("Content-Disposition"), 'attachment; filename="article-12345.docx"')
            self.assertEqual(await resp_docx.get_data(as_text=False), b"PK\x03\x04\xff\xfedocx")

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.dict(views_space.appconf["render"], {"use_pandoc": True, "article_allowed_formats": ["plain"]}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space, "get_wbi_mixin_key", AsyncMock(return_value="")),
            patch.object(views_space.article.Article, "get_info", AsyncMock(return_value={})),
            patch.object(views_space.opus.Opus, "get_info", AsyncMock(return_value={})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=ok_client)),
            patch.object(views_space, "article_to_any", AsyncMock(return_value="")),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>err</html>")),
        ):
            resp_err = await client.get("/read/cv12345?format=plain")
            self.assertEqual(resp_err.status_code, 502)

    async def test_read_view_pandoc_export_returns_400_for_disallowed_format(self):
        class _Resp:
            def __init__(self, status_code, text):
                self.status_code = status_code
                self.text = text

            async def aclose(self):
                return None

        ok_client = MagicMock()
        ok_client.build_request = MagicMock(return_value=object())
        ok_client.send = AsyncMock(return_value=_Resp(200, '<div id="read-article-holder"><p>hello</p></div>'))
        render_mock = AsyncMock(return_value="<html>err</html>")

        client = app.test_client()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.dict(views_space.appconf["render"], {"use_pandoc": True, "article_allowed_formats": ["svg"]}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space, "get_wbi_mixin_key", AsyncMock(return_value="")),
            patch.object(views_space.article.Article, "get_info", AsyncMock(return_value={})),
            patch.object(views_space.opus.Opus, "get_info", AsyncMock(return_value={})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=ok_client)),
            patch.object(views_space, "render_template_with_theme", render_mock),
        ):
            resp = await client.get("/read/cv12345?format=svg")

        self.assertEqual(resp.status_code, 400)
        render_mock.assert_awaited_once_with(
            "error.html",
            status="Invalid format",
            desc="Unsupported export format",
            suggest=None,
        )

    async def test_bangumi_view_coalesces_concurrent_cold_misses(self):
        import miku.services.pgc as svc_pgc

        gate = _SlowGate()
        svc_pgc.clear_pgc_singleflight()

        async def fake_upstream(*, ep_id=None, season_id=None, credential=None):
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return {
                "season_id": 12345,
                "title": "Bangumi",
                "episodes": [{"title": "1", "bvid": "BV1xx411c7mD", "id": 1}],
                "areas": [],
                "styles": [],
            }

        with (
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
            patch.object(svc_pgc, "_fetch_season_upstream", AsyncMock(side_effect=fake_upstream)),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<html>bg</html>")),
        ):

            async def hit():
                async with app.test_request_context("/bangumi/view/12345"):
                    return await views_bangumi.bangumi_view(12345)

            await self._run_coalesced(
                [hit() for _ in range(5)], gate, sf=svc_pgc._pgc_season_sf, sf_key="pgc:season:12345"
            )

        self.assertEqual(gate.calls, 1)

    async def test_audio_and_audiolist_views_coalesce_concurrent_cold_misses(self):
        au_gate = _SlowGate()
        comment_started = asyncio.Event()
        comment_proceed = asyncio.Event()
        expected_comments = {"page": {"count": 1}, "replies": [{"rpid": 1}]}

        async def fake_au_info():
            au_gate.calls += 1
            au_gate.started.set()
            await asyncio.wait_for(comment_started.wait(), timeout=1.0)
            comment_proceed.set()
            await au_gate.release.wait()
            return {"title": "Song", "cover": "", "intro": "", "author": "Singer", "mid": 1, "statistic": {}}

        async def fake_au_comments(*args, **kwargs):
            comment_started.set()
            await asyncio.wait_for(comment_proceed.wait(), timeout=1.0)
            return expected_comments

        fake_au = MagicMock()
        fake_au.get_info = AsyncMock(side_effect=fake_au_info)
        fake_au.get_download_url = AsyncMock(return_value={"cdns": ["https://example.com/a.mp3"]})
        render_au_mock = AsyncMock(return_value="<html>au</html>")

        with (
            patch.object(views_audio, "cache_minutes", return_value=0),
            patch.object(views_audio.audio, "Audio", return_value=fake_au),
            patch.object(views_audio.comment, "get_comments", side_effect=fake_au_comments),
            patch.object(views_audio.appredis, "exists", AsyncMock(return_value=True)),
            patch.object(views_audio, "render_template_with_theme", render_au_mock),
        ):

            async def hit_au():
                async with app.test_request_context("/audio/au12345"):
                    return await views_audio.audio_view("au12345")

            await self._run_coalesced([hit_au() for _ in range(5)], au_gate, sf=views_audio._audio_sf, sf_key="au12345")

        self.assertTrue(comment_started.is_set())
        self.assertEqual(au_gate.calls, 1)
        self.assertEqual(render_au_mock.await_count, 5)
        self.assertEqual(render_au_mock.await_args.kwargs["vinfo"]["title"], "Song")
        self.assertEqual(render_au_mock.await_args.kwargs["vcomments"], expected_comments)

        al_gate = _SlowGate()

        async def fake_song_list():
            al_gate.calls += 1
            al_gate.started.set()
            await al_gate.release.wait()
            return {"data": [{"id": 999, "title": "Track 1", "duration": 100}]}

        fake_al = MagicMock()
        fake_al.get_song_list = AsyncMock(side_effect=fake_song_list)
        fake_al.get_info = AsyncMock(return_value={"title": "List"})

        fake_track = MagicMock()
        fake_track.get_info = AsyncMock(
            return_value={"title": "Track 1", "cover": "", "intro": "", "author": "Singer", "mid": 1, "statistic": {}}
        )
        fake_track.get_download_url = AsyncMock(return_value={"cdns": []})

        import miku.services.cache as svc_cache

        svc_cache._breakers.clear()
        with (
            patch.object(views_audio, "cache_minutes", return_value=0),
            patch.object(views_audio.audio, "AudioList", return_value=fake_al),
            patch.object(views_audio.audio, "Audio", return_value=fake_track),
            patch.object(
                views_audio.comment, "get_comments", AsyncMock(return_value={"page": {"count": 0}, "replies": []})
            ),
            patch.object(views_audio.appredis, "exists", AsyncMock(return_value=True)),
            patch.object(views_audio.appredis, "mget", AsyncMock(return_value=[b"url", b"999"])),
            patch.object(views_audio, "render_template_with_theme", AsyncMock(return_value="<html>al</html>")),
        ):

            async def hit_al():
                async with app.test_request_context("/audio_list/am12345"):
                    return await views_audio.audio_list_view("am12345")

            await self._run_coalesced(
                [hit_al() for _ in range(5)], al_gate, sf=views_audio._audiolist_songs_sf, sf_key="12345"
            )

        self.assertEqual(al_gate.calls, 1)
        self.assertEqual(fake_track.get_download_url.await_count, 0)

        stale_song_cache = {
            "songs": [{"id": 100, "title": "Old", "duration": 10}],
            "ainfo": {"title": "OldSong", "cover": "", "intro": "", "author": "OldAuthor", "mid": 1, "statistic": {}},
            "list_info": {"title": "List"},
        }
        new_al = MagicMock()
        new_al.get_song_list = AsyncMock(return_value={"data": [{"id": 200, "title": "New", "duration": 20}]})
        new_al.get_info = AsyncMock(return_value={"title": "List"})
        new_track = MagicMock()
        new_track.get_info = AsyncMock(
            return_value={
                "title": "NewSong",
                "cover": "",
                "intro": "",
                "author": "NewAuthor",
                "mid": 2,
                "statistic": {},
            }
        )
        new_track.get_download_url = AsyncMock(return_value={"cdns": ["https://example.com/song200.mp3"]})
        render_al_mock = AsyncMock(return_value="<html>new</html>")
        pair_write = AsyncMock()
        svc_cache._breakers.clear()
        with (
            patch.object(views_audio, "cache_minutes", return_value=10),
            patch.object(views_audio, "cache_get", AsyncMock(side_effect=[None, None, stale_song_cache])),
            patch.object(views_audio, "cache_set", AsyncMock()),
            patch.object(views_audio.audio, "AudioList", return_value=new_al),
            patch.object(views_audio.audio, "Audio", return_value=new_track),
            patch.object(
                views_audio.comment, "get_comments", AsyncMock(return_value={"page": {"count": 0}, "replies": []})
            ),
            patch.object(views_audio.appredis, "exists", AsyncMock(return_value=True)),
            patch.object(views_audio.appredis, "mget", AsyncMock(return_value=[b"old-url", b"100"])),
            patch.object(views_audio.appredis, "eval", pair_write),
            patch.object(views_audio, "render_template_with_theme", render_al_mock),
        ):
            async with app.test_request_context("/audio_list/am22222"):
                await views_audio.audio_list_view("am22222")
        self.assertEqual(render_al_mock.await_args.kwargs["vinfo"]["title"], "NewSong")
        self.assertEqual(new_track.get_download_url.await_count, 1)
        pair_write.assert_awaited_once_with(
            views_audio._AUDIO_PAIR_SET,
            2,
            "mikuinv_am22222_0_0",
            "mikuinv_am22222_0_0_song",
            "https://example.com/song200.mp3",
            "200",
        )

    async def test_video_view_cold_load_dedupes_info_skips_pagelist_and_overlaps_owner_meta(self):
        counts = {"wbi/view": 0, "tag": 0, "related": 0, "pagelist": 0, "owner": 0}
        owner_started = asyncio.Event()
        related_overlapped_owner = False

        async def handle_api(api):
            nonlocal related_overlapped_owner
            if "wbi/view" in api.url:
                counts["wbi/view"] += 1
                return {
                    "bvid": "BV17x411w7KC",
                    "title": "Test Video",
                    "pic": "https://i0.hdslb.com/bfs/archive/a.jpg",
                    "desc": "desc",
                    "owner": {"name": "Up", "mid": 123},
                    "stat": {"view": 1, "like": 1, "coin": 1, "favorite": 1, "share": 1, "danmaku": 1},
                    "pubdate": 1700000000,
                    "pages": [{"page": 1, "part": "P1", "cid": 1001}],
                }
            if "detail/tag" in api.url:
                counts["tag"] += 1
                return [{"tag_name": "miku"}]
            if "archive/related" in api.url:
                counts["related"] += 1
                await asyncio.wait_for(owner_started.wait(), timeout=2.0)
                related_overlapped_owner = True
                return [{"bvid": "BV1xx411c7mD", "title": "Related"}]
            if "pagelist" in api.url:
                counts["pagelist"] += 1
                return [{"page": 1, "part": "P1", "cid": 1001}]
            raise AssertionError(f"Unexpected URL: {api.url}")

        async def fake_owner_meta(vinfo):
            counts["owner"] += 1
            owner_started.set()
            return {"level": 6}

        render_mock = AsyncMock(return_value="<html>video</html>")
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video.video, "Api", FakeApi.factory(handler=handle_api)),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video, "_fetch_owner_meta", side_effect=fake_owner_meta),
            patch.object(views_video, "render_template_with_theme", render_mock),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
        ):
            async with app.test_request_context("/video/BV17x411w7KC"):
                await views_video.video_view("BV17x411w7KC")

        self.assertEqual(counts["wbi/view"], 1)
        self.assertEqual(counts["tag"], 1)
        self.assertEqual(counts["related"], 1)
        self.assertEqual(counts["pagelist"], 0)
        self.assertEqual(counts["owner"], 1)
        self.assertTrue(related_overlapped_owner)
        self.assertEqual(render_mock.await_args.kwargs["owner_info"], {"level": 6})
        self.assertEqual(render_mock.await_args.kwargs["vset"], [{"page": 1, "part": "P1", "cid": 1001}])

        related_started = asyncio.Event()
        related_cancelled = asyncio.Event()

        async def slow_related():
            related_started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                related_cancelled.set()
                raise

        async def fail_info():
            await asyncio.wait_for(related_started.wait(), timeout=2.0)
            raise RuntimeError("upstream failure")

        failing_video = MagicMock()
        failing_video.get_info = AsyncMock(side_effect=fail_info)
        failing_video.get_related = AsyncMock(side_effect=slow_related)
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video.video, "Video", return_value=failing_video),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>err</html>")),
        ):
            async with app.test_request_context("/video/BV17x411w7KC"):
                err_resp = await views_video.video_view("BV17x411w7KC")

        self.assertEqual(err_resp[1], 500)
        self.assertTrue(related_cancelled.is_set())

    async def test_search_view_coalesces_concurrent_cold_misses(self):
        gate = _SlowGate()

        async def fake_search_by_type(q, **kwargs):
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return {
                "result": [{"bvid": "BV1xx411c7mD", "title": "Miku Video", "author": "Up", "mid": 1}],
                "page": 1,
                "numPages": 1,
                "numResults": 1,
            }

        cache_get_mock = AsyncMock(return_value=None)
        cache_set_mock = AsyncMock()
        sf_key = views_home._search_cache_key(views_home.search.SearchObjectType.VIDEO, "miku", 1, None, "")

        with (
            patch.object(views_home, "cache_minutes", return_value=0),
            patch.object(views_home, "cache_get", cache_get_mock),
            patch.object(views_home, "cache_set", cache_set_mock),
            patch.object(views_home.search, "search_by_type", side_effect=fake_search_by_type),
            patch.object(views_home, "render_template_with_theme", AsyncMock(return_value="<html>search</html>")),
        ):

            async def hit():
                async with app.test_request_context("/search?q=miku"):
                    return await views_home.search_view()

            results = await self._run_coalesced(
                [hit() for _ in range(5)], gate, sf=views_home._search_sf, sf_key=sf_key
            )

        self.assertEqual(gate.calls, 1)
        cache_get_mock.assert_not_awaited()
        cache_set_mock.assert_not_awaited()
        for res in results:
            self.assertIsInstance(res, str)
            self.assertIn("search", res)

    async def test_search_view_caches_healthy_payload_and_returns_hit_header(self):
        from miku.services.cache import cache_get as svc_cache_get
        from miku.services.cache import cache_set as svc_cache_set

        fake_redis = FakeRedis()
        payload = {
            "result": [{"bvid": "BV1xx411c7mD", "title": "Cached Miku", "author": "Up", "mid": 1}],
            "page": 1,
            "numPages": 1,
            "numResults": 1,
        }
        search_mock = AsyncMock(return_value=payload)

        async def fake_cache_get(k, ttl):
            return await svc_cache_get(fake_redis, k, ttl)

        async def fake_cache_set(k, p, ttl):
            await svc_cache_set(fake_redis, k, p, ttl)

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_home, "cache_minutes", return_value=5),
            patch.object(views_home, "cache_get", side_effect=fake_cache_get),
            patch.object(views_home, "cache_set", side_effect=fake_cache_set),
            patch.object(views_home.search, "search_by_type", search_mock),
            patch.object(views_home, "render_template_with_theme", AsyncMock(return_value="<html>search</html>")),
        ):
            async with app.test_request_context("/search?q=miku"):
                first = await views_home.search_view()
            async with app.test_request_context("/search?q=miku"):
                second = await views_home.search_view()

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers.get("X-Cache"), "MISS")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.headers.get("X-Cache"), "HIT")
        self.assertEqual(search_mock.await_count, 1)

    async def test_search_view_never_caches_412_or_v_voucher_and_serves_stale_fallback(self):
        from miku.api.exceptions import NetworkException

        healthy_payload = {
            "result": [{"bvid": "BV1xx411c7mD", "title": "Stale Video", "author": "Up", "mid": 1}],
            "page": 1,
            "numPages": 1,
            "numResults": 1,
        }

        for label, side_effect in (
            ("http_412", NetworkException(412, "precondition failed")),
            ("v_voucher", lambda *a, **kw: {"v_voucher": "voucher_abc"}),
        ):
            with self.subTest(case=label):
                cache_set_mock = AsyncMock()
                render_mock = AsyncMock(return_value="<html>stale</html>")
                if callable(side_effect):
                    search_mock = AsyncMock(return_value=side_effect())
                else:
                    search_mock = AsyncMock(side_effect=side_effect)

                with (
                    patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
                    patch.object(views_home, "cache_minutes", return_value=5),
                    patch.object(views_home, "cache_get", AsyncMock(return_value=None)),
                    patch.object(
                        views_home,
                        "cache_get_stale",
                        AsyncMock(return_value=({"payload": healthy_payload}, True)),
                    ),
                    patch.object(views_home, "cache_set", cache_set_mock),
                    patch.object(views_home.search, "search_by_type", search_mock),
                    patch.object(views_home, "render_template_with_theme", render_mock),
                ):
                    async with app.test_request_context("/search?q=miku"):
                        resp = await views_home.search_view()

                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.get("X-Cache"), "STALE")
                cache_set_mock.assert_not_awaited()
                self.assertEqual(len(render_mock.await_args.kwargs["rs"]), 1)

                cache_set_no_stale = AsyncMock()
                render_no_stale = AsyncMock(return_value="<html>empty</html>")
                with (
                    patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
                    patch.object(views_home, "cache_minutes", return_value=5),
                    patch.object(views_home, "cache_get", AsyncMock(return_value=None)),
                    patch.object(views_home, "cache_get_stale", AsyncMock(return_value=(None, False))),
                    patch.object(views_home, "cache_set", cache_set_no_stale),
                    patch.object(views_home.search, "search_by_type", search_mock),
                    patch.object(views_home, "render_template_with_theme", render_no_stale),
                ):
                    async with app.test_request_context("/search?q=miku"):
                        resp_empty = await views_home.search_view()

                self.assertEqual(resp_empty.status_code, 200)
                self.assertEqual(resp_empty.headers.get("X-Cache"), "MISS")
                cache_set_no_stale.assert_not_awaited()
                self.assertEqual(render_no_stale.await_args.kwargs["rs"], [])

    async def test_search_view_article_mode_uses_single_mget_for_opus_ids(self):
        import json
        import time

        from miku.services.cache import cache_mget as svc_cache_mget

        now = time.time()
        mget_mock = AsyncMock(
            return_value=[
                json.dumps({"opus_id": "999001", "fetched_at": now}),
                None,
                json.dumps({"opus_id": "999003", "fetched_at": now}),
            ]
        )
        fake_redis = MagicMock()
        fake_redis.mget = mget_mock

        article_payload = {
            "result": [
                {"id": 101, "title": "Art 1", "desc": "d1", "image_urls": []},
                {"id": 102, "title": "Art 2", "desc": "d2", "image_urls": []},
                {"id": 103, "title": "Art 3", "desc": "d3", "image_urls": []},
            ],
            "page": 1,
            "numPages": 1,
            "numResults": 3,
        }
        render_mock = AsyncMock(return_value="<html>articles</html>")

        def fake_cache_minutes(key: str, default: int = 5) -> int:
            return 30 if key == "article_minutes" else 0

        async def fake_cache_mget(keys, ttl):
            return await svc_cache_mget(fake_redis, keys, ttl)

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_home, "cache_minutes", side_effect=fake_cache_minutes),
            patch.object(
                views_home,
                "cache_mget",
                side_effect=fake_cache_mget,
            ),
            patch.object(views_home.search, "search_by_type", AsyncMock(return_value=article_payload)),
            patch.object(views_home, "render_template_with_theme", render_mock),
        ):
            async with app.test_request_context("/search?q=miku&t=article"):
                resp = await views_home.search_view()

        self.assertEqual(resp, "<html>articles</html>")
        mget_mock.assert_awaited_once()
        rs = render_mock.await_args.kwargs["rs"]
        self.assertEqual(rs[0].get("opus_id"), "999001")
        self.assertNotIn("opus_id", rs[1])
        self.assertEqual(rs[2].get("opus_id"), "999003")

    async def test_video_warm_cache_hit_embeds_owner_info_and_skips_second_redis_read(self):
        embedded_owner = {
            "pendant": {"pid": 7},
            "level": 6,
            "level_info": {"current_level": 6},
            "is_senior_member": 1,
            "vip": {"status": 1},
            "ip_location": "Tokyo",
        }
        cached_video = {
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Cached Video",
                "owner": {"name": "Up", "mid": 88001},
                "pages": [{"page": 1, "part": "P1", "cid": 100}],
            },
            "vtags": [{"tag_name": "miku"}],
            "vrelated": [{"bvid": "BV17x411w7KC", "title": "Rel"}],
            "vset": [{"page": 1, "part": "P1", "cid": 100}],
            "owner_info": embedded_owner,
        }

        for route, call_view in (
            ("/video/BV1xx411c7mD", lambda: views_video.video_view("BV1xx411c7mD")),
            ("/video_listen/BV1xx411c7mD", lambda: views_video.video_listen_view("BV1xx411c7mD")),
        ):
            cache_get_mock = AsyncMock(return_value=cached_video)
            fetch_owner_mock = AsyncMock(return_value={"level": 1})
            user_cls_mock = MagicMock()
            render_mock = AsyncMock(return_value="<html>cached</html>")
            with (
                patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
                patch.object(views_video, "cache_minutes", return_value=10),
                patch.object(views_video, "cache_get", cache_get_mock),
                patch.object(views_video, "_fetch_owner_meta", fetch_owner_mock),
                patch("miku.services.user_profile.user.User", user_cls_mock),
                patch.object(views_video, "render_template_with_theme", render_mock),
            ):
                async with app.test_request_context(route):
                    resp = await call_view()

            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Cache"), "HIT")
            cache_get_mock.assert_awaited_once()
            fetch_owner_mock.assert_not_awaited()
            user_cls_mock.assert_not_called()
            self.assertEqual(render_mock.await_args.kwargs["owner_info"], embedded_owner)

    async def test_video_warm_cache_hit_legacy_entry_without_owner_info_falls_back(self):
        legacy_cached_video = {
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Legacy Cached Video",
                "owner": {"name": "Up", "mid": 88002},
                "pages": [{"page": 1, "part": "P1", "cid": 100}],
            },
            "vtags": [{"tag_name": "miku"}],
            "vrelated": [{"bvid": "BV17x411w7KC", "title": "Rel"}],
            "vset": [{"page": 1, "part": "P1", "cid": 100}],
        }
        fetched_owner = {"level": 5, "level_info": {"current_level": 5}}
        fetch_owner_mock = AsyncMock(return_value=fetched_owner)
        render_mock = AsyncMock(return_value="<html>legacy</html>")

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=legacy_cached_video)),
            patch.object(views_video, "_fetch_owner_meta", fetch_owner_mock),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                resp = await views_video.video_view("BV1xx411c7mD")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Cache"), "HIT")
        fetch_owner_mock.assert_awaited_once()
        self.assertEqual(render_mock.await_args.kwargs["owner_info"], fetched_owner)

    async def test_video_cold_load_embeds_non_empty_owner_info_and_omits_empty(self):
        fake_vinfo = {
            "bvid": "BV1xx411c7mD",
            "title": "Cold Video",
            "owner": {"name": "Up", "mid": 88003},
            "pages": [{"page": 1, "part": "P1", "cid": 100}],
        }
        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(return_value=dict(fake_vinfo))
        fake_video.get_tags = AsyncMock(return_value=[{"tag_name": "miku"}])
        fake_video.get_related = AsyncMock(return_value=[{"bvid": "BV17x411w7KC", "title": "Rel"}])

        non_empty_owner = {
            "pendant": None,
            "level": 6,
            "level_info": {"current_level": 6},
            "is_senior_member": 0,
            "vip": None,
            "ip_location": None,
        }
        cache_set_non_empty = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", cache_set_non_empty),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value=non_empty_owner)),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>cold</html>")),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                await views_video.video_view("BV1xx411c7mD")

        cache_set_non_empty.assert_awaited_once()
        written_payload = cache_set_non_empty.await_args.args[1]
        self.assertEqual(written_payload.get("owner_info"), non_empty_owner)

        cache_set_empty = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", cache_set_empty),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", AsyncMock(return_value="<html>cold</html>")),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=None)),
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                await views_video.video_view("BV1xx411c7mD")

        cache_set_empty.assert_awaited_once()
        written_empty_payload = cache_set_empty.await_args.args[1]
        self.assertIn("owner_info", written_empty_payload)
        self.assertEqual(written_empty_payload["owner_info"], {})

    async def test_owner_meta_neg_cache_short_circuits_before_redis_and_video_cache_propagates_empty_owner(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        self.addCleanup(svc_user_profile.clear_user_profile_cache)
        svc_user_profile._user_profile_neg_cache.set(
            "99123", {"stale_profile": None, "degraded": False, "risk_controlled": False}
        )
        cache_get_mock = AsyncMock(side_effect=AssertionError("cache_get_stale must not run on neg-cache hit"))
        with patch.object(svc_user_profile, "cache_get_stale", cache_get_mock):
            res = await views_video._fetch_owner_meta({"owner": {"mid": 99123}})
        self.assertEqual(res, {})
        cache_get_mock.assert_not_awaited()

        cached_with_empty_owner = {
            "vinfo": {"bvid": "BV1xx411c7mD", "title": "Cached", "owner": {"name": "Up", "mid": 99124}},
            "vtags": [{"tag_name": "miku"}],
            "vrelated": [
                {"bvid": "BV17x411w7KC", "title": "Rel", "pic": "", "duration": 0, "owner": {"name": ""}, "stat": {}}
            ],
            "vset": [{"page": 1, "part": "P1", "cid": 100}],
            "owner_info": {},
        }
        fetch_owner_mock = AsyncMock(return_value={"level": 6})
        render_mock = AsyncMock(return_value="<html>hit</html>")
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=cached_with_empty_owner)),
            patch.object(views_video, "_fetch_owner_meta", fetch_owner_mock),
            patch.object(views_video, "render_template_with_theme", render_mock),
            patch.object(
                views_video,
                "_normalize_related_videos",
                wraps=views_video._normalize_related_videos,
            ) as norm_spy,
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                resp = await views_video.video_view("BV1xx411c7mD")
        self.assertEqual(resp.status_code, 200)
        fetch_owner_mock.assert_not_awaited()
        self.assertEqual(render_mock.await_args.kwargs["owner_info"], {})
        self.assertEqual(norm_spy.call_count, 1)

        legacy_cached = dict(cached_with_empty_owner)
        legacy_cached.pop("owner_info")
        fetch_owner_legacy = AsyncMock(return_value={"level": 5})
        render_legacy = AsyncMock(return_value="<html>legacy</html>")
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=legacy_cached)),
            patch.object(views_video, "_fetch_owner_meta", fetch_owner_legacy),
            patch.object(views_video, "render_template_with_theme", render_legacy),
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                resp_legacy = await views_video.video_view("BV1xx411c7mD")
        self.assertEqual(resp_legacy.status_code, 200)
        fetch_owner_legacy.assert_awaited_once()
        self.assertEqual(render_legacy.await_args.kwargs["owner_info"], {"level": 5})

    async def test_audio_view_fetches_comments_concurrently_with_metadata_cache_lookup(self):
        meta_started = asyncio.Event()
        comments_started = asyncio.Event()

        async def fake_cache_get(_key, _ttl):
            meta_started.set()
            await asyncio.wait_for(comments_started.wait(), timeout=1.0)
            return {"ainfo": {"title": "Song", "cover": "", "intro": "", "author": "Miku", "mid": 1}}

        async def fake_fetch_comments(auid_int, *, bili_locale=None):
            comments_started.set()
            await asyncio.wait_for(meta_started.wait(), timeout=1.0)
            return {"page": {"count": 1}, "replies": []}

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_audio, "cache_minutes", return_value=10),
            patch.object(views_audio, "cache_get", side_effect=fake_cache_get),
            patch.object(views_audio, "_ensure_single_audio_stream_url", AsyncMock()),
            patch.object(views_audio, "_fetch_audio_comments_safe", side_effect=fake_fetch_comments),
            patch.object(views_audio, "render_template_with_theme", AsyncMock(return_value="<html>audio</html>")),
        ):
            async with app.test_request_context("/audio/au12345"):
                resp = await views_audio.audio_view("au12345")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Cache"), "HIT")

    async def test_video_stale_cache_fallback_reuses_embedded_owner_info(self):
        embedded_owner = {"level": 6, "level_info": {"current_level": 6}}
        stale_video = {
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Stale Video",
                "owner": {"name": "Up", "mid": 88004},
                "pages": [{"page": 1, "part": "P1", "cid": 100}],
            },
            "vtags": [{"tag_name": "miku"}],
            "vrelated": [{"bvid": "BV17x411w7KC", "title": "Rel"}],
            "vset": [{"page": 1, "part": "P1", "cid": 100}],
            "owner_info": embedded_owner,
        }
        failing_video = MagicMock()
        failing_video.get_info = AsyncMock(side_effect=RuntimeError("risk control"))
        failing_video.get_related = AsyncMock(return_value=[])
        fetch_owner_mock = AsyncMock(return_value={"level": 1})
        render_mock = AsyncMock(return_value="<html>stale</html>")

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_get_stale", AsyncMock(return_value=(stale_video, True))),
            patch.object(views_video.video, "Video", return_value=failing_video),
            patch.object(views_video, "_fetch_owner_meta", fetch_owner_mock),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                resp = await views_video.video_view("BV1xx411c7mD")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Cache"), "STALE")
        fetch_owner_mock.assert_not_awaited()
        self.assertEqual(render_mock.await_args.kwargs["owner_info"], embedded_owner)

    async def test_video_related_sliced_and_projected_before_caching(self):
        raw_related = [
            "invalid-entry",
            {"title": "Missing bvid"},
            *[
                {
                    "bvid": f"BV1rel0000{i:02d}",
                    "title": f"Related {i}",
                    "pic": f"https://i0.hdslb.com/bfs/archive/{i}.jpg",
                    "duration": 100 + i,
                    "owner": {"mid": i, "name": f"Owner {i}", "face": "https://i0.hdslb.com/face.jpg"},
                    "stat": {"view": 500 + i, "like": 10, "danmaku": 3},
                    "desc": "heavy description payload",
                    "dimension": {"width": 1920, "height": 1080},
                }
                for i in range(25)
            ],
        ]
        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(
            return_value={
                "bvid": "BV1xx411c7mD",
                "title": "Main",
                "owner": {"name": "Up", "mid": 88005},
                "pages": [{"page": 1, "part": "P1", "cid": 100}],
            }
        )
        fake_video.get_tags = AsyncMock(return_value=[])
        fake_video.get_related = AsyncMock(return_value=raw_related)
        cache_set_mock = AsyncMock()
        render_mock = AsyncMock(return_value="<html>ok</html>")

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_set", cache_set_mock),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            async with app.test_request_context("/video/BV1xx411c7mD"):
                resp = await views_video.video_view("BV1xx411c7mD")

        self.assertEqual(resp.status_code, 200)
        cache_set_mock.assert_awaited_once()
        written_related = cache_set_mock.await_args.args[1]["vrelated"]
        self.assertEqual(len(written_related), views_video._VIDEO_RELATED_LIMIT)
        self.assertEqual(
            written_related[0],
            {
                "bvid": "BV1rel000000",
                "title": "Related 0",
                "pic": "https://i0.hdslb.com/bfs/archive/0.jpg",
                "duration": 100,
                "owner": {"name": "Owner 0"},
                "stat": {"view": 500},
            },
        )
        self.assertEqual(written_related[-1]["bvid"], "BV1rel000014")
        for item in written_related:
            self.assertEqual(set(item.keys()), {"bvid", "title", "pic", "duration", "owner", "stat"})
            self.assertEqual(set(item["owner"].keys()), {"name"})
            self.assertEqual(set(item["stat"].keys()), {"view"})

    async def test_fetch_owner_meta_coalesces_concurrent_misses(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        gate = _SlowGate()

        async def fake_get_user_info():
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return {
                "name": "Up",
                "pendant": {"pid": 3},
                "level": 6,
                "level_info": {"current_level": 6},
                "is_senior_member": 1,
                "vip": {"status": 1},
                "ip_location": "Osaka",
            }

        fake_user = MagicMock()
        fake_user.get_user_info = AsyncMock(side_effect=fake_get_user_info)
        cache_set_mock = AsyncMock()

        try:
            with (
                patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
                patch.object(svc_user_profile, "cache_set", cache_set_mock),
                patch.object(views_video, "cache_minutes", return_value=30),
                patch.object(svc_user_profile.user, "User", return_value=fake_user),
            ):
                results = await self._run_coalesced(
                    [views_video._fetch_owner_meta({"owner": {"mid": 77701}}) for _ in range(5)],
                    gate,
                    sf=svc_user_profile._user_profile_sf,
                    sf_key="77701",
                )
        finally:
            svc_user_profile.clear_user_profile_cache()

        self.assertEqual(gate.calls, 1)
        self.assertEqual(len(results), 5)
        expected = {
            "pendant": {"pid": 3},
            "level": 6,
            "level_info": {"current_level": 6},
            "is_senior_member": 1,
            "vip": {"status": 1},
            "ip_location": "Osaka",
        }
        for res in results:
            self.assertEqual(res, expected)
        cache_set_mock.assert_awaited_once()

    async def test_fetch_owner_meta_serves_stale_and_caches_fallback_on_error(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        stale_profile = {
            "name": "StaleUp",
            "pendant": {"pid": 9},
            "level": 5,
            "level_info": {"current_level": 5},
            "is_senior_member": 0,
            "vip": {"status": 0},
            "ip_location": "Sapporo",
        }
        expected_meta = {k: v for k, v in stale_profile.items() if k != "name"}
        fake_user = MagicMock()
        fake_user.get_user_info = AsyncMock(side_effect=TimeoutError("upstream timeout"))
        cache_get_stale_mock = AsyncMock(return_value=(stale_profile, True))

        try:
            with (
                patch.object(svc_user_profile, "cache_get_stale", cache_get_stale_mock),
                patch.object(svc_user_profile, "cache_set", AsyncMock()),
                patch.object(views_video, "cache_minutes", return_value=30),
                patch.object(svc_user_profile.user, "User", return_value=fake_user),
            ):
                first = await views_video._fetch_owner_meta({"owner": {"mid": 77702}})
                second = await views_video._fetch_owner_meta({"owner": {"mid": 77702}})
        finally:
            svc_user_profile.clear_user_profile_cache()

        self.assertEqual(first, expected_meta)
        self.assertEqual(second, expected_meta)
        fake_user.get_user_info.assert_awaited_once()
        cache_get_stale_mock.assert_awaited_once()

    async def test_fetch_owner_meta_negative_caches_failure_and_empty_without_stale(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        failing_user = MagicMock()
        failing_user.get_user_info = AsyncMock(side_effect=RuntimeError("risk blocked"))
        empty_user = MagicMock()
        empty_user.get_user_info = AsyncMock(return_value={})

        try:
            with (
                patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
                patch.object(svc_user_profile, "cache_set", AsyncMock()),
                patch.object(views_video, "cache_minutes", return_value=30),
                patch.object(svc_user_profile.user, "User", return_value=failing_user),
            ):
                r1 = await views_video._fetch_owner_meta({"owner": {"mid": 77703}})
                r2 = await views_video._fetch_owner_meta({"owner": {"mid": 77703}})

            self.assertEqual(r1, {})
            self.assertEqual(r2, {})
            failing_user.get_user_info.assert_awaited_once()

            with (
                patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
                patch.object(svc_user_profile, "cache_set", AsyncMock()),
                patch.object(views_video, "cache_minutes", return_value=30),
                patch.object(svc_user_profile.user, "User", return_value=empty_user),
            ):
                e1 = await views_video._fetch_owner_meta({"owner": {"mid": 77704}})
                e2 = await views_video._fetch_owner_meta({"owner": {"mid": 77704}})

            self.assertEqual(e1, {})
            self.assertEqual(e2, {})
            empty_user.get_user_info.assert_awaited_once()
        finally:
            svc_user_profile.clear_user_profile_cache()

    async def test_owner_meta_timeout_does_not_poison_space_view(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        self.addCleanup(svc_user_profile.clear_user_profile_cache)

        real_timeout = asyncio.timeout
        calls = 0
        first_cancelled = asyncio.Event()

        async def slow_then_ok_uinfo():
            nonlocal calls
            calls += 1
            if calls == 1:
                try:
                    await asyncio.sleep(10)
                except asyncio.CancelledError:
                    first_cancelled.set()
                    raise
            return {"mid": 54321, "name": "Recovered Creator", "face": "https://i0.hdslb.com/f.jpg", "sign": "hi"}

        fake_user = MagicMock()
        fake_user._degraded = False
        fake_user._videos_load_failed = False
        fake_user.get_user_info = AsyncMock(side_effect=slow_then_ok_uinfo)
        fake_user.get_videos = AsyncMock(
            return_value={
                "list": {"vlist": [{"bvid": "BV1xx411c7mD", "title": "V"}]},
                "page": {"count": 1, "pn": 1, "ps": 30},
            }
        )

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(svc_user_profile.asyncio, "timeout", side_effect=lambda _d: real_timeout(0.05)),
            patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(svc_user_profile, "cache_set", AsyncMock()),
            patch.object(views_video, "cache_minutes", return_value=30),
            patch.object(views_space, "cache_minutes", return_value=30),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_set", AsyncMock()),
            patch.object(svc_user_profile.user, "User", return_value=fake_user),
            patch.object(views_space.user, "User", return_value=fake_user),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>space-ok</html>")),
        ):
            owner_meta = await views_video._fetch_owner_meta({"owner": {"mid": 54321}})
            await asyncio.wait_for(first_cancelled.wait(), timeout=1.0)
            self.assertEqual(owner_meta, {})
            self.assertIsNone(svc_user_profile._user_profile_neg_cache.get("54321"))
            self.assertFalse(svc_user_profile._user_profile_sf.is_in_flight("54321"))

            async with app.test_request_context("/space/54321"):
                resp = await views_space.space_view("54321")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(calls, 2)

    async def test_read_view_profile_timeout_does_not_poison_author_view(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        self.addCleanup(svc_user_profile.clear_user_profile_cache)
        if hasattr(views_space, "_article_neg_cache"):
            views_space._article_neg_cache.clear()
            self.addCleanup(views_space._article_neg_cache.clear)

        real_timeout = asyncio.timeout
        calls = 0

        async def slow_then_ok_uinfo():
            nonlocal calls
            calls += 1
            if calls == 1:
                await asyncio.sleep(10)
            return {"mid": 65432, "name": "Article Author", "face": "https://i0.hdslb.com/a.jpg", "sign": ""}

        class _Resp:
            status_code = 200
            text = "<html><head><title>Opus</title></head><body><p>Body</p></body></html>"
            url = "https://www.bilibili.com/opus/11223344"

            async def aclose(self):
                return None

        fake_client = MagicMock()
        fake_client.build_request = MagicMock(return_value=object())
        fake_client.send = AsyncMock(return_value=_Resp())

        fake_opus = MagicMock()
        fake_opus.get_info = AsyncMock(return_value={"item": {"modules": []}})

        fake_user = MagicMock()
        fake_user.get_user_info = AsyncMock(side_effect=slow_then_ok_uinfo)
        fake_user.get_articles = AsyncMock(return_value={"articles": []})
        fake_user.get_opus_articles = AsyncMock(return_value={"items": []})

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(svc_user_profile.asyncio, "timeout", side_effect=lambda _d: real_timeout(0.05)),
            patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(svc_user_profile, "cache_set", AsyncMock()),
            patch.object(views_space, "cache_minutes", return_value=30),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_set", AsyncMock()),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=fake_client)),
            patch.object(views_space, "article_to_html", return_value="<p>Article body</p>"),
            patch.object(
                views_space,
                "get_article_info",
                return_value={"title": "Opus", "author": {"name": "Article Author", "mid": 65432}},
            ),
            patch.object(views_space.opus, "Opus", return_value=fake_opus),
            patch.object(
                views_space,
                "_fetch_article_comments",
                AsyncMock(return_value=({"page": {"count": 0}, "replies": []}, "11223344", 11, False, False)),
            ),
            patch.object(svc_user_profile.user, "User", return_value=fake_user),
            patch.object(views_space.user, "User", return_value=fake_user),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>ok</html>")),
        ):
            async with app.test_request_context("/opus/11223344"):
                read_resp = await views_space.read_view("11223344")
            self.assertEqual(read_resp.status_code, 200)
            self.assertIsNone(svc_user_profile._user_profile_neg_cache.get("65432"))

            async with app.test_request_context("/author/65432"):
                author_resp = await views_space.author_view("65432")

        self.assertEqual(author_resp.status_code, 200)
        self.assertEqual(calls, 2)

    async def test_user_profile_singleflight_timeout_caller_first_does_not_abort_primary(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        self.addCleanup(svc_user_profile.clear_user_profile_cache)

        real_timeout = asyncio.timeout
        gate = _SlowGate()
        expected_profile = {"mid": 77710, "name": "Coalesced Creator", "face": "https://i0.hdslb.com/c.jpg"}

        async def fake_get_user_info():
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return dict(expected_profile)

        fake_user = MagicMock()
        fake_user._degraded = False
        fake_user.get_user_info = AsyncMock(side_effect=fake_get_user_info)
        cache_set_mock = AsyncMock()

        with (
            patch.object(svc_user_profile.asyncio, "timeout", side_effect=lambda _d: real_timeout(0.05)),
            patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(svc_user_profile, "cache_set", cache_set_mock),
            patch.object(svc_user_profile.user, "User", return_value=fake_user),
        ):
            timed_task = asyncio.create_task(
                svc_user_profile.get_user_profile_cached(77710, cache_ttl=1800, timeout=2.5)
            )
            await asyncio.wait_for(gate.started.wait(), timeout=1.0)

            primary_task = asyncio.create_task(
                svc_user_profile.get_user_profile_cached(
                    77710,
                    cache_ttl=1800,
                    timeout=None,
                    allow_negative_cache=False,
                )
            )
            loop = asyncio.get_running_loop()
            while True:
                entry = svc_user_profile._user_profile_sf._loops.get(loop, {}).get("77710")
                if entry is not None and entry.waiters >= 2:
                    break
                await asyncio.sleep(0)

            timed_result = await asyncio.wait_for(timed_task, timeout=1.0)
            self.assertIsNone(timed_result.data)
            self.assertIsInstance(timed_result.error, TimeoutError)
            self.assertIsNone(svc_user_profile._user_profile_neg_cache.get("77710"))
            self.assertFalse(primary_task.done())

            gate.release.set()
            primary_result = await asyncio.wait_for(primary_task, timeout=1.0)

        self.assertEqual(gate.calls, 1)
        self.assertEqual(primary_result.data, expected_profile)
        self.assertIsNone(primary_result.error)
        cache_set_mock.assert_awaited_once()

    async def test_user_profile_singleflight_primary_first_survives_enrichment_timeout(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        self.addCleanup(svc_user_profile.clear_user_profile_cache)

        real_timeout = asyncio.timeout
        gate = _SlowGate()
        expected_profile = {"mid": 77711, "name": "Primary Creator", "face": "https://i0.hdslb.com/p.jpg"}

        async def fake_get_user_info():
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return dict(expected_profile)

        fake_user = MagicMock()
        fake_user._degraded = False
        fake_user.get_user_info = AsyncMock(side_effect=fake_get_user_info)
        cache_set_mock = AsyncMock()

        with (
            patch.object(svc_user_profile.asyncio, "timeout", side_effect=lambda _d: real_timeout(0.05)),
            patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(svc_user_profile, "cache_set", cache_set_mock),
            patch.object(svc_user_profile.user, "User", return_value=fake_user),
        ):
            primary_task = asyncio.create_task(
                svc_user_profile.get_user_profile_cached(
                    77711,
                    cache_ttl=1800,
                    timeout=None,
                    allow_negative_cache=False,
                )
            )
            await asyncio.wait_for(gate.started.wait(), timeout=1.0)

            timed_task = asyncio.create_task(
                svc_user_profile.get_user_profile_cached(77711, cache_ttl=1800, timeout=2.5)
            )
            loop = asyncio.get_running_loop()
            while True:
                entry = svc_user_profile._user_profile_sf._loops.get(loop, {}).get("77711")
                if entry is not None and entry.waiters >= 2:
                    break
                await asyncio.sleep(0)

            timed_result = await asyncio.wait_for(timed_task, timeout=1.0)
            self.assertIsNone(timed_result.data)
            self.assertIsInstance(timed_result.error, TimeoutError)
            self.assertIsNone(svc_user_profile._user_profile_neg_cache.get("77711"))
            self.assertFalse(primary_task.done())

            gate.release.set()
            primary_result = await asyncio.wait_for(primary_task, timeout=1.0)

        self.assertEqual(gate.calls, 1)
        self.assertEqual(primary_result.data, expected_profile)
        self.assertIsNone(primary_result.error)
        cache_set_mock.assert_awaited_once()

    async def test_bangumi_home_coalesces_concurrent_cold_misses(self):
        gate = _SlowGate()
        payload = {"list": [{"season_id": 101, "title": "Miku Anime"}], "has_next": 1}

        class SlowBangumiApi(FakeApi):
            @property
            async def result(self):
                gate.calls += 1
                gate.started.set()
                await gate.release.wait()
                return dict(payload)

        default_filters = {f["key"]: -1 for f in views_bangumi.INDEX_PARAMS["anime"]["filters"]}
        expected_key = views_bangumi._bangumi_index_cache_key("anime", 3, 1, default_filters)

        with (
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
            patch("miku.api.client.Api", SlowBangumiApi),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<html>bg</html>")),
        ):

            async def hit():
                async with app.test_request_context("/bangumi/"):
                    return await views_bangumi.bangumi_home()

            results = await self._run_coalesced(
                [hit() for _ in range(10)], gate, sf=views_bangumi._bangumi_sf, sf_key=expected_key
            )

        self.assertEqual(gate.calls, 1)
        for res in results:
            body = res if isinstance(res, str) else await res.get_data(as_text=True)
            self.assertIn("bg", body)

    async def test_bangumi_home_cache_hit_miss_stale_and_no_cache_on_empty_or_error(self):
        store: dict[str, dict] = {}
        payload = {"list": [{"season_id": 101, "title": "Miku Anime"}], "has_next": 1}

        async def fake_cache_get(key, ttl):
            return store.get(key)

        async def fake_cache_set(key, val, ttl):
            store[key] = val

        cache_set_mock = AsyncMock(side_effect=fake_cache_set)
        calls = 0

        class CountingBangumiApi(FakeApi):
            @property
            async def result(self):
                nonlocal calls
                calls += 1
                return dict(payload)

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=15),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(side_effect=fake_cache_get)),
            patch.object(views_bangumi.shared, "cache_set", cache_set_mock),
            patch("miku.api.client.Api", CountingBangumiApi),
            patch.object(views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<html>bg</html>")),
        ):
            async with app.test_request_context("/bangumi/"):
                miss_resp = await views_bangumi.bangumi_home()
            async with app.test_request_context("/bangumi/"):
                hit_resp = await views_bangumi.bangumi_home()

        self.assertEqual(miss_resp.status_code, 200)
        self.assertEqual(miss_resp.headers.get("X-Cache"), "MISS")
        self.assertEqual(hit_resp.status_code, 200)
        self.assertEqual(hit_resp.headers.get("X-Cache"), "HIT")
        self.assertEqual(calls, 1)
        cache_set_mock.assert_awaited_once()
        cached_key = cache_set_mock.await_args.args[0]
        self.assertTrue(cached_key.startswith("bangumi:index:"))

        class FailingBangumiApi(FakeApi):
            @property
            async def result(self):
                raise RuntimeError("upstream down")

        stale_set_mock = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=15),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_bangumi.shared, "cache_get_stale", AsyncMock(return_value=({"payload": payload}, True))),
            patch.object(views_bangumi.shared, "cache_set", stale_set_mock),
            patch("miku.api.client.Api", FailingBangumiApi),
            patch.object(
                views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<html>stale</html>")
            ),
        ):
            async with app.test_request_context("/bangumi/"):
                stale_resp = await views_bangumi.bangumi_home()

        self.assertEqual(stale_resp.status_code, 200)
        self.assertEqual(stale_resp.headers.get("X-Cache"), "STALE")
        stale_set_mock.assert_not_awaited()

        err_set_mock = AsyncMock()
        render_err_mock = AsyncMock(return_value="<html>empty</html>")
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=15),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_bangumi.shared, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(views_bangumi.shared, "cache_set", err_set_mock),
            patch("miku.api.client.Api", FailingBangumiApi),
            patch.object(views_bangumi.shared, "render_template_with_theme", render_err_mock),
        ):
            async with app.test_request_context("/bangumi/"):
                err_resp = await views_bangumi.bangumi_home()

        self.assertEqual(err_resp.status_code, 200)
        self.assertEqual(err_resp.headers.get("X-Cache"), "MISS")
        self.assertEqual(render_err_mock.await_args.kwargs["bangumi_list"], [])
        err_set_mock.assert_not_awaited()

        empty_set_mock = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=15),
            patch.object(views_bangumi.shared, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_bangumi.shared, "cache_set", empty_set_mock),
            patch("miku.api.client.Api", FakeApi.factory(response={"list": [], "has_next": 0})),
            patch.object(
                views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<html>empty</html>")
            ),
        ):
            async with app.test_request_context("/bangumi/"):
                empty_resp = await views_bangumi.bangumi_home()

        self.assertEqual(empty_resp.status_code, 200)
        self.assertEqual(empty_resp.headers.get("X-Cache"), "MISS")
        empty_set_mock.assert_not_awaited()

        disabled_get_mock = AsyncMock()
        disabled_set_mock = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_bangumi.shared, "cache_minutes", return_value=0),
            patch.object(views_bangumi.shared, "cache_get", disabled_get_mock),
            patch.object(views_bangumi.shared, "cache_set", disabled_set_mock),
            patch("miku.api.client.Api", FakeApi.factory(response=payload)),
            patch.object(
                views_bangumi.shared, "render_template_with_theme", AsyncMock(return_value="<html>off</html>")
            ),
        ):
            async with app.test_request_context("/bangumi/"):
                off_resp = await views_bangumi.bangumi_home()

        self.assertEqual(off_resp, "<html>off</html>")
        disabled_get_mock.assert_not_awaited()
        disabled_set_mock.assert_not_awaited()

    async def test_live_list_view_coalesces_concurrent_cold_misses(self):
        gate = _SlowGate()
        payload = {"list": [{"roomid": 3939, "title": "Miku Live", "uname": "Miku", "uid": 1, "online": 100}]}

        async def fake_get_list(*, area_id, page):
            gate.calls += 1
            gate.started.set()
            await gate.release.wait()
            return dict(payload)

        with (
            patch.object(views_live, "cache_minutes", return_value=0),
            patch.object(views_live.live_area, "get_list_by_area", side_effect=fake_get_list),
            patch.object(views_live, "render_template_with_theme", AsyncMock(return_value="<html>live</html>")),
        ):

            async def hit():
                async with app.test_request_context("/live"):
                    return await views_live.live_list_view()

            results = await self._run_coalesced(
                [hit() for _ in range(10)], gate, sf=views_live._live_list_sf, sf_key="live:list:9:1"
            )

        self.assertEqual(gate.calls, 1)
        for res in results:
            body = res if isinstance(res, str) else await res.get_data(as_text=True)
            self.assertIn("live", body)

    async def test_live_list_view_cache_hit_miss_stale_and_no_cache_on_empty_or_error(self):
        store: dict[str, dict] = {}
        payload = {"list": [{"roomid": 3939, "title": "Miku Live", "uname": "Miku", "uid": 1, "online": 100}]}

        async def fake_cache_get(key, ttl):
            return store.get(key)

        async def fake_cache_set(key, val, ttl):
            store[key] = val

        cache_set_mock = AsyncMock(side_effect=fake_cache_set)
        mock_live = AsyncMock(return_value=dict(payload))

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_live, "cache_minutes", return_value=2),
            patch.object(views_live, "cache_get", AsyncMock(side_effect=fake_cache_get)),
            patch.object(views_live, "cache_set", cache_set_mock),
            patch.object(views_live.live_area, "get_list_by_area", mock_live),
            patch.object(views_live, "render_template_with_theme", AsyncMock(return_value="<html>live</html>")),
        ):
            async with app.test_request_context("/live?i=2"):
                miss_resp = await views_live.live_list_view()
            async with app.test_request_context("/live?i=2"):
                hit_resp = await views_live.live_list_view()

        self.assertEqual(miss_resp.status_code, 200)
        self.assertEqual(miss_resp.headers.get("X-Cache"), "MISS")
        self.assertEqual(hit_resp.status_code, 200)
        self.assertEqual(hit_resp.headers.get("X-Cache"), "HIT")
        mock_live.assert_awaited_once_with(area_id=9, page=2)
        cache_set_mock.assert_awaited_once()
        self.assertEqual(cache_set_mock.await_args.args[0], "live:list:9:2")

        stale_set_mock = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_live, "cache_minutes", return_value=2),
            patch.object(views_live, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_live, "cache_get_stale", AsyncMock(return_value=({"payload": payload}, True))),
            patch.object(views_live, "cache_set", stale_set_mock),
            patch.object(views_live.live_area, "get_list_by_area", AsyncMock(side_effect=RuntimeError("boom"))),
            patch.object(views_live, "render_template_with_theme", AsyncMock(return_value="<html>stale</html>")),
        ):
            async with app.test_request_context("/live"):
                stale_resp = await views_live.live_list_view()

        self.assertEqual(stale_resp.status_code, 200)
        self.assertEqual(stale_resp.headers.get("X-Cache"), "STALE")
        stale_set_mock.assert_not_awaited()

        err_set_mock = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_live, "cache_minutes", return_value=2),
            patch.object(views_live, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_live, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(views_live, "cache_set", err_set_mock),
            patch.object(views_live.live_area, "get_list_by_area", AsyncMock(side_effect=RuntimeError("boom"))),
            patch.object(views_live, "render_template_with_theme", AsyncMock(return_value="<html>err</html>")),
        ):
            async with app.test_request_context("/live"):
                err_resp = await views_live.live_list_view()

        self.assertIsInstance(err_resp, tuple)
        self.assertEqual(err_resp[1], 500)
        err_set_mock.assert_not_awaited()

        empty_set_mock = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_live, "cache_minutes", return_value=2),
            patch.object(views_live, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_live, "cache_set", empty_set_mock),
            patch.object(views_live.live_area, "get_list_by_area", AsyncMock(return_value={"list": []})),
            patch.object(views_live, "render_template_with_theme", AsyncMock(return_value="<html>empty</html>")),
        ):
            async with app.test_request_context("/live"):
                empty_resp = await views_live.live_list_view()

        self.assertEqual(empty_resp.status_code, 200)
        self.assertEqual(empty_resp.headers.get("X-Cache"), "MISS")
        empty_set_mock.assert_not_awaited()

        disabled_get_mock = AsyncMock()
        disabled_set_mock = AsyncMock()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_live, "cache_minutes", return_value=0),
            patch.object(views_live, "cache_get", disabled_get_mock),
            patch.object(views_live, "cache_set", disabled_set_mock),
            patch.object(views_live.live_area, "get_list_by_area", AsyncMock(return_value=dict(payload))),
            patch.object(views_live, "render_template_with_theme", AsyncMock(return_value="<html>off</html>")),
        ):
            async with app.test_request_context("/live"):
                off_resp = await views_live.live_list_view()

        self.assertEqual(off_resp, "<html>off</html>")
        disabled_get_mock.assert_not_awaited()
        disabled_set_mock.assert_not_awaited()

    async def test_read_view_html_waiter_behind_export_leader_redirects_to_canonical_opus(self):
        import miku.views.space as views_space

        gate = _SlowGate()
        resolve_calls = 0

        async def fake_resolve_cv_opus_id(_client, _cvid, _cookie):
            nonlocal resolve_calls
            resolve_calls += 1
            return "999888777"

        class FakeResp:
            status_code = 200
            text = "<html><title>Opus</title></html>"

            async def aclose(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return (method, url, headers)

            async def send(self, _req, follow_redirects=True):
                gate.calls += 1
                gate.started.set()
                await gate.release.wait()
                return FakeResp()

        parsed_arinfo = {"title": "Migrated", "opus_id": "999888777", "covers": []}
        comments_mock = AsyncMock(return_value=([], "999888777", 11, False, False))

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.dict(views_space.appconf["render"], {"use_pandoc": True, "article_allowed_formats": ["markdown"]}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=FakeClient())),
            patch.object(views_space, "_resolve_cv_opus_id", AsyncMock(side_effect=fake_resolve_cv_opus_id)),
            patch.object(views_space.opus.Opus, "get_info", AsyncMock(return_value={})),
            patch.object(views_space, "article_to_html", return_value="<p>body</p>"),
            patch.object(views_space, "get_article_info", return_value=parsed_arinfo),
            patch.object(views_space, "_export_article_cached", AsyncMock(return_value=b"# Migrated\n")),
            patch.object(views_space, "_fetch_article_comments", comments_mock),
        ):
            views_space._article_neg_cache.clear()

            async def run_export():
                async with app.test_request_context("/read/cv123456?format=markdown"):
                    return await views_space.read_view("cv123456")

            async def run_html():
                async with app.test_request_context("/read/cv123456"):
                    return await views_space.read_view("cv123456")

            export_task = asyncio.create_task(run_export())
            await asyncio.wait_for(gate.started.wait(), timeout=2.0)
            html_task = asyncio.create_task(run_html())
            await asyncio.sleep(0.02)
            gate.release.set()
            export_resp, html_resp = await asyncio.gather(export_task, html_task)

        self.assertEqual(resolve_calls, 1)
        self.assertEqual(export_resp.status_code, 200)
        self.assertEqual(html_resp.status_code, 302)
        self.assertEqual(html_resp.headers.get("Location"), "/opus/999888777")
        comments_mock.assert_not_awaited()

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_space, "cache_minutes", return_value=0),
            patch.object(views_space, "_get_anonymous_cookies", AsyncMock(return_value={"buvid3": "b"})),
            patch.object(views_space.Network, "get_async_client", AsyncMock(return_value=FakeClient())),
            patch.object(views_space.opus.Opus, "get_info", AsyncMock(return_value={})),
            patch.object(views_space, "article_to_html", return_value="<p>body</p>"),
            patch.object(views_space, "get_article_info", return_value=parsed_arinfo),
            patch.object(views_space, "_fetch_article_comments", comments_mock),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>opus</html>")),
        ):
            async with app.test_request_context("/opus/999888777"):
                opus_resp = await views_space.read_view("999888777")
        self.assertEqual(opus_resp, "<html>opus</html>")
        comments_mock.assert_awaited_once()
