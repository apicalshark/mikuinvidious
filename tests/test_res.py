# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import socket
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.core.dns_cache as dns_cache
import miku.media.res as res
from miku.app import app
from miku.core.url_signing import sign_danmaku_url, sign_subtitle_list_url, sign_subtitle_vtt_url


class _FakeSubtitlePipeline:
    def __init__(self, redis_client: _FakeSubtitleRedis) -> None:
        self._redis = redis_client
        self._ops: list[tuple[str, int, str | bytes]] = []

    def setex(self, cache_name: str, ttl: int, val: str | bytes):
        self._ops.append((cache_name, ttl, val))
        return self

    async def execute(self):
        self._redis.pipeline_batch_sizes.append(len(self._ops))
        if self._redis.write_error is not None:
            raise self._redis.write_error
        for cache_name, ttl, val in self._ops:
            self._redis.store[cache_name] = val
            self._redis.ttls[cache_name] = ttl
        return [True] * len(self._ops)


class _FakeSubtitleRedis:
    def __init__(self, initial: dict[str, str | bytes] | None = None, *, write_error: Exception | None = None) -> None:
        self.store: dict[str, str | bytes] = dict(initial or {})
        self.ttls: dict[str, int] = {}
        self.write_error = write_error
        self.get_calls = 0
        self.mget_calls = 0
        self.mget_keys: list[list[str]] = []
        self.setex_calls = 0
        self.pipeline_calls = 0
        self.pipeline_flags: list[bool] = []
        self.pipeline_batch_sizes: list[int] = []

    async def get(self, cache_name: str):
        self.get_calls += 1
        return self.store.get(cache_name)

    async def mget(self, keys):
        self.mget_calls += 1
        key_list = list(keys)
        self.mget_keys.append(key_list)
        return [self.store.get(k) for k in key_list]

    async def setex(self, cache_name: str, ttl: int, val: str | bytes):
        self.setex_calls += 1
        if self.write_error is not None:
            raise self.write_error
        self.store[cache_name] = val
        self.ttls[cache_name] = ttl
        return True

    def pipeline(self, *, transaction: bool = True):
        self.pipeline_calls += 1
        self.pipeline_flags.append(transaction)
        return _FakeSubtitlePipeline(self)


class TestRes(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        dns_cache.clear_cache()

    async def test_is_safe_subtitle_url_ssrf_checks(self):
        # 1. HTTP scheme and non-allowlisted domains rejected before DNS
        self.assertFalse(await res._is_safe_subtitle_url("http://aisubtitle.hdslb.com/sub.json"))
        self.assertFalse(await res._is_safe_subtitle_url("https://evil.example.com/sub.json"))

        # 2. Private DNS result rejected even for allowlisted domain
        dns_cache.clear_cache()
        with patch(
            "miku.core.dns_cache.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))],
        ):
            self.assertFalse(await res._is_safe_subtitle_url("https://aisubtitle.hdslb.com/sub.json"))

        dns_cache.clear_cache()
        with patch(
            "miku.core.dns_cache.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 0))],
        ):
            self.assertFalse(await res._is_safe_subtitle_url("https://aisubtitle.hdslb.com/sub.json"))

        # 3. Public DNS result accepted for https + allowlisted suffix
        dns_cache.clear_cache()
        with patch(
            "miku.core.dns_cache.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))],
        ):
            self.assertTrue(await res._is_safe_subtitle_url("https://aisubtitle.hdslb.com/sub.json"))

    async def test_subtitle_url_guards_reuse_shared_dns_cache(self):
        dns_cache.clear_cache()
        getaddrinfo_mock = MagicMock(return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))])
        with (
            patch.object(res.shared.Network, "get_media_proxy", return_value=""),
            patch("miku.core.dns_cache.socket.getaddrinfo", getaddrinfo_mock),
        ):
            self.assertTrue(await res._is_safe_subtitle_url("https://aisubtitle.hdslb.com/a.json"))
            self.assertTrue(await res._is_safe_subtitle_url("https://aisubtitle.hdslb.com/b.json"))
            ok, host, ips = await res._resolve_safe_subtitle_ips("https://aisubtitle.hdslb.com/c.json")
            self.assertTrue(ok)
            self.assertEqual(host, "aisubtitle.hdslb.com")
            self.assertEqual(ips, ("1.1.1.1",))
            ok2, _, _ = await res._resolve_safe_subtitle_ips("https://aisubtitle.hdslb.com/d.json")
            self.assertTrue(ok2)

        self.assertEqual(getaddrinfo_mock.call_count, 1)

    async def test_subtitle_vtt_res_status_ssrf_and_follow_redirects_false(self):
        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"

        fake_video = MagicMock()
        fake_video.get_subtitle_meta = AsyncMock(
            return_value=[{"lan": "zh-CN", "subtitle_url": "//aisubtitle.hdslb.com/sub.json"}]
        )

        # 1. Non-200 status -> 502, verify follow_redirects=False and timeout=15.0
        seen_kwargs = {}

        async def fake_get(url, **kwargs):
            seen_kwargs.update(kwargs)
            resp = MagicMock()
            resp.status_code = 302
            resp.content = b""
            return resp

        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=fake_get)

        mock_media_client = AsyncMock(return_value=fake_client)
        mock_api_client = AsyncMock()
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(
                res.appredis, "pipeline", MagicMock(return_value=MagicMock(execute=AsyncMock(return_value=[])))
            ),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_media_async_client", mock_media_client),
            patch.object(res.shared.Network, "get_async_client", mock_api_client),
        ):
            vtt_path = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN")
            vtt_sig = vtt_path.split("/")[4]
            async with app.test_request_context(vtt_path):
                resp = await res.subtitle_vtt_res("BV1xx411c7mD", "0", "zh-CN", sig=vtt_sig)

        self.assertEqual(resp.status_code, 502)
        self.assertFalse(seen_kwargs.get("follow_redirects"))
        self.assertEqual(seen_kwargs.get("timeout"), 15.0)
        mock_media_client.assert_awaited_once()
        mock_api_client.assert_not_awaited()

        # 2. Unsafe subtitle URL -> 404 before client.get is ever called
        fake_client.get.reset_mock()
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(
                res.appredis, "pipeline", MagicMock(return_value=MagicMock(execute=AsyncMock(return_value=[])))
            ),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=False)),
            patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=fake_client)),
        ):
            vtt_path_2 = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN")
            vtt_sig_2 = vtt_path_2.split("/")[4]
            async with app.test_request_context(vtt_path_2):
                resp_unsafe = await res.subtitle_vtt_res("BV1xx411c7mD", "0", "zh-CN", sig=vtt_sig_2)

        self.assertEqual(resp_unsafe.status_code, 404)
        fake_client.get.assert_not_awaited()

        # 3. HTTP 200 -> converts BCC JSON to WebVTT
        async def ok_get(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.content = b'{"body":[{"from":0,"to":1.5,"content":"hello"}]}'
            return resp

        fake_client.get = AsyncMock(side_effect=ok_get)
        res._subtitle_neg_cache.clear()
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(res.appredis, "setex", AsyncMock(return_value=True)),
            patch.object(
                res.appredis, "pipeline", MagicMock(return_value=MagicMock(execute=AsyncMock(return_value=[])))
            ),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=fake_client)),
        ):
            async with app.test_request_context(vtt_path_2):
                resp_ok = await res.subtitle_vtt_res("BV1xx411c7mD", "0", "zh-CN", sig=vtt_sig_2)

        self.assertEqual(resp_ok.status_code, 200)
        body = (await resp_ok.get_data()).decode()
        self.assertTrue(body.startswith("WEBVTT"))
        self.assertIn("hello", body)

    async def test_av_id_supported_on_danmaku_and_subtitle_list(self):
        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"
        seen_calls = []

        class _FakeVideo:
            def __init__(self, bvid=None, aid=None, credential=None):
                seen_calls.append({"bvid": bvid, "aid": aid, "credential": credential})

            async def get_danmaku_xml(self, idx):
                return '<i><d p="1.0,1,25,16777215,0,0,0,0">miku</d></i>'

            async def get_subtitle_meta(self, page_index=0):
                return [{"lan": "en-US", "lan_doc": "English", "subtitle_url": "//aisubtitle.hdslb.com/s.json"}]

        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "setex", AsyncMock(return_value=True)),
            patch.object(res.video, "Video", _FakeVideo),
        ):
            dm_path = sign_danmaku_url("av170001", 0)
            dm_sig = dm_path.split("/")[4]
            async with app.test_request_context(dm_path):
                dm_resp = await res.danmaku_res("av170001", 0, sig=dm_sig)
            sub_path = sign_subtitle_list_url("av170001", 0)
            sub_sig = sub_path.split("/")[4]
            async with app.test_request_context(sub_path):
                sub_resp = await res.subtitle_list_res("av170001", 0, sig=sub_sig)

        self.assertEqual(dm_resp.status_code, 200)
        self.assertEqual(len(await dm_resp.get_json()), 1)
        self.assertEqual(sub_resp.status_code, 200)
        self.assertEqual((await sub_resp.get_json())[0]["lan"], "en-US")
        self.assertEqual(len(seen_calls), 2)
        self.assertEqual(seen_calls[0], {"bvid": None, "aid": 170001, "credential": fake_cred})
        self.assertEqual(seen_calls[1], {"bvid": None, "aid": 170001, "credential": fake_cred})

    async def test_unsigned_and_tampered_res_routes_return_403(self):
        client = app.test_client()
        mock_get = AsyncMock()
        with patch.object(res.appredis, "get", mock_get):
            for path in (
                "/res/danmaku/BV1xx411c7mD",
                "/res/danmaku/BV1xx411c7mD:0",
                "/res/danmaku/s/bad_sig_00000000000000/BV1xx411c7mD:0",
                "/res/subtitle/BV1xx411c7mD",
                "/res/subtitle/BV1xx411c7mD:0",
                "/res/subtitle/BV1xx411c7mD:0:zh-CN",
                "/res/subtitle/s/bad_sig_00000000000000/BV1xx411c7mD:0:zh-CN",
            ):
                resp = await client.get(path)
                self.assertEqual(resp.status_code, 403, path)
        mock_get.assert_not_awaited()

    async def test_subtitle_vtt_singleflight_and_404_negative_cache(self):
        res._subtitle_neg_cache.clear()
        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"
        meta_calls = 0
        started = asyncio.Event()
        proceed = asyncio.Event()

        async def slow_meta(page_index=0):
            nonlocal meta_calls
            meta_calls += 1
            started.set()
            await proceed.wait()
            return [{"lan": "zh-CN", "subtitle_url": "//aisubtitle.hdslb.com/ok.json"}]

        fake_video = MagicMock()
        fake_video.get_subtitle_meta = slow_meta

        async def ok_get(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.content = b'{"body":[{"from":0,"to":1.0,"content":"hi"}]}'
            return resp

        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=ok_get)
        test_client = app.test_client()

        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(res.appredis, "setex", AsyncMock(return_value=True)),
            patch.object(
                res.appredis, "pipeline", MagicMock(return_value=MagicMock(execute=AsyncMock(return_value=[])))
            ),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=fake_client)),
        ):
            vtt_url = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN")
            tasks = [asyncio.create_task(test_client.get(vtt_url)) for _ in range(4)]
            try:
                await asyncio.wait_for(started.wait(), timeout=2.0)
                loop = asyncio.get_running_loop()
                sf_key = "BV1xx411c7mD:0:zh-CN"

                async def wait_all_waiters():
                    while True:
                        entry = res._subtitle_vtt_sf._loops.get(loop, {}).get(sf_key)
                        if entry is not None and entry.waiters >= 4:
                            return
                        await asyncio.sleep(0)

                await asyncio.wait_for(wait_all_waiters(), timeout=2.0)
                proceed.set()
                resps = await asyncio.wait_for(asyncio.gather(*tasks), timeout=2.0)
            except BaseException:
                proceed.set()
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise

        self.assertEqual(meta_calls, 1)
        for r in resps:
            self.assertEqual(r.status_code, 200)

        missing_calls = 0

        async def missing_meta(page_index=0):
            nonlocal missing_calls
            missing_calls += 1
            return []

        fake_video.get_subtitle_meta = missing_meta
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(res, "make_video", return_value=fake_video),
        ):
            miss_url = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "fr-FR")
            r1 = await test_client.get(miss_url)
            r2 = await test_client.get(miss_url)
        self.assertEqual(r1.status_code, 404)
        self.assertEqual(r2.status_code, 404)
        self.assertEqual(missing_calls, 1)

    async def test_danmaku_negative_caches_clean_empty_but_not_upstream_412(self):
        from miku.api import video as video_api

        res._danmaku_neg_cache.clear()
        test_client = app.test_client()
        calls = 0

        class _FakeClient:
            def __init__(self, status_code: int, content: bytes):
                self._status_code = status_code
                self._content = content

            async def request(self, method, url, *, headers=None, **kwargs):
                nonlocal calls
                calls += 1
                resp = MagicMock()
                resp.status_code = self._status_code
                resp.content = self._content
                return resp

        client_412 = _FakeClient(412, b"Precondition Failed")
        client_empty = _FakeClient(200, b"")
        with (
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(video_api, "get_bili_client", AsyncMock(return_value=client_412)),
            patch.object(video_api, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch.object(video_api.Video, "_get_cid_by_index", AsyncMock(return_value=12345)),
        ):
            u_412 = sign_danmaku_url("BV1xx411c7mD", 0)
            r1 = await test_client.get(u_412)
            r2 = await test_client.get(u_412)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(calls, 2)

        calls = 0
        with (
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(video_api, "get_bili_client", AsyncMock(return_value=client_empty)),
            patch.object(video_api, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch.object(video_api.Video, "_get_cid_by_index", AsyncMock(return_value=12346)),
        ):
            u_empty = sign_danmaku_url("BV1xx411c7mD", 1)
            r3 = await test_client.get(u_empty)
            r4 = await test_client.get(u_empty)
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r4.status_code, 200)
        self.assertEqual(calls, 1)

    async def test_subtitle_gaia_v_voucher_not_negative_cached(self):
        from types import SimpleNamespace

        from miku.api import video as video_api
        from miku.core.url_signing import sign_subtitle_list_url, sign_subtitle_vtt_url

        res._subtitle_neg_cache.clear()
        fake_cred = SimpleNamespace(sessdata="fake-sessdata")
        test_client = app.test_client()
        calls = 0

        async def v_voucher_playurl(self, api, params, label):
            nonlocal calls
            calls += 1
            return {"v_voucher": "voucher_123"}

        setex_mock = AsyncMock()
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(res.appredis, "setex", setex_mock),
            patch.object(
                res.appredis, "pipeline", MagicMock(return_value=MagicMock(execute=AsyncMock(return_value=[])))
            ),
            patch.object(video_api.Video, "_get_cid_by_index", AsyncMock(return_value=12345)),
            patch.object(video_api.Video, "_request_playurl", v_voucher_playurl),
        ):
            r_list = await test_client.get(sign_subtitle_list_url("BV1xx411c7mD", 0))
            self.assertEqual(r_list.status_code, 200)
            self.assertEqual(await r_list.get_json(), [])
            setex_mock.assert_not_awaited()

            vtt_url = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN")
            r_vtt_1 = await test_client.get(vtt_url)
            r_vtt_2 = await test_client.get(vtt_url)

        self.assertEqual(r_vtt_1.status_code, 502)
        self.assertEqual(r_vtt_2.status_code, 502)
        self.assertEqual(calls, 3)

    async def test_unsigned_res_routes_reject_before_rate_limiter(self):
        import miku.core.rate_limit as rate_limit

        limiter = MagicMock()
        limiter.is_allowed = AsyncMock(return_value=(False, {"remaining": 0, "reset": 1, "limit": 10}))
        test_client = app.test_client()
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": True}),
            patch.object(rate_limit, "get_rate_limiter", return_value=limiter),
        ):
            for path in (
                "/res/danmaku/BV1xx411c7mD",
                "/res/danmaku/s/0000000000000000/BV1xx411c7mD:0",
                "/res/subtitle/BV1xx411c7mD",
                "/res/subtitle/s/0000000000000000/BV1xx411c7mD:0",
                "/res/subtitle/BV1xx411c7mD:0:zh-CN",
                "/res/subtitle/s/0000000000000000/BV1xx411c7mD:0:zh-CN",
            ):
                r = await test_client.get(path)
                self.assertEqual(r.status_code, 403, path)
        limiter.is_allowed.assert_not_awaited()

    async def test_empty_subtitle_meta_and_html_404_block_page_not_negative_cached(self):
        from types import SimpleNamespace

        from miku.api import video as video_api

        res._subtitle_neg_cache.clear()
        fake_cred = SimpleNamespace(sessdata="fake-sessdata")
        test_client = app.test_client()
        setex_mock = AsyncMock()
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(res.appredis, "setex", setex_mock),
            patch.object(
                res.appredis, "pipeline", MagicMock(return_value=MagicMock(execute=AsyncMock(return_value=[])))
            ),
            patch.object(video_api.Video, "_get_cid_by_index", AsyncMock(return_value=12345)),
            patch.object(video_api.Video, "_request_playurl", AsyncMock(return_value=None)),
        ):
            vtt_empty = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "ja-JP")
            r1 = await test_client.get(vtt_empty)
            self.assertEqual(r1.status_code, 502)
            self.assertIsNone(res._subtitle_neg_cache.get("BV1xx411c7mD:0:ja-JP"))
            r_list = await test_client.get(sign_subtitle_list_url("BV1xx411c7mD", 0))
            self.assertEqual(r_list.status_code, 200)
            setex_mock.assert_not_awaited()

        block_resp = MagicMock()
        block_resp.status_code = 404
        block_resp.headers = {"content-type": "text/html; charset=utf-8"}
        block_resp.content = b"<html><body>blocked</body></html>"
        fake_client = MagicMock()
        fake_client.get = AsyncMock(return_value=block_resp)
        fake_video = MagicMock()
        fake_video.get_subtitle_meta = AsyncMock(
            return_value=[
                {"lan": "ko-KR", "subtitle_url": "//aisubtitle.hdslb.com/ko.json"},
                {"lan": "es-ES", "subtitle_url": "//aisubtitle.hdslb.com/es.json"},
            ]
        )
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_async_client", AsyncMock(return_value=fake_client)),
        ):
            r_block = await test_client.get(sign_subtitle_vtt_url("BV1xx411c7mD", 0, "ko-KR"))
            self.assertEqual(r_block.status_code, 502)
            self.assertIsNone(res._subtitle_neg_cache.get("BV1xx411c7mD:0:ko-KR"))

        bom_resp = MagicMock()
        bom_resp.status_code = 404
        bom_resp.headers = {"content-type": "application/octet-stream"}
        bom_resp.content = b"\xef\xbb\xbf<!DOCTYPE html><html>blocked</html>"
        fake_client.get = AsyncMock(return_value=bom_resp)
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "mget", AsyncMock(side_effect=lambda keys: [None] * len(keys))),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_async_client", AsyncMock(return_value=fake_client)),
        ):
            r_bom = await test_client.get(sign_subtitle_vtt_url("BV1xx411c7mD", 0, "es-ES"))
            self.assertEqual(r_bom.status_code, 502)
            self.assertIsNone(res._subtitle_neg_cache.get("BV1xx411c7mD:0:es-ES"))

    async def test_res_does_not_double_read_redis_on_cold_miss(self):
        get_mock = AsyncMock(return_value=None)
        fake_video = MagicMock()
        fake_video.get_danmaku_xml = AsyncMock(return_value="")
        with (
            patch.object(res.appredis, "get", get_mock),
            patch.object(res, "make_video", return_value=fake_video),
        ):
            u = sign_danmaku_url("BV1xx411c7mD", 4)
            sig = u.split("/")[4]
            async with app.test_request_context(u):
                resp = await res.danmaku_res("BV1xx411c7mD", 4, sig=sig)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(get_mock.await_count, 1)
        fake_video.get_danmaku_xml.assert_awaited_once()

    async def test_danmaku_bom_html_404_not_neg_cached_and_corrupt_xml_falls_back(self):
        from miku.api import video as video_api

        res._danmaku_neg_cache.clear()
        calls = 0

        class _FakeBomClient:
            async def request(self, method, url, *, headers=None, **kwargs):
                nonlocal calls
                calls += 1
                resp = MagicMock()
                resp.status_code = 404
                resp.content = b"\xef\xbb\xbf<!DOCTYPE html><html>blocked</html>"
                return resp

        bom_client = _FakeBomClient()
        test_client = app.test_client()
        with (
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(video_api, "get_bili_client", AsyncMock(return_value=bom_client)),
            patch.object(video_api, "_get_anonymous_cookies", AsyncMock(return_value={})),
            patch.object(video_api.Video, "_get_cid_by_index", AsyncMock(return_value=22334)),
        ):
            u = sign_danmaku_url("BV1xx411c7mD", 5)
            r1 = await test_client.get(u)
            r2 = await test_client.get(u)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(calls, 2)
        self.assertIsNone(res._danmaku_neg_cache.get("BV1xx411c7mD:5"))

        corrupt_xml = '<i><d p="not_a_float,1,25,16777215,0,0,0,0">bad</d></i>'
        valid_xml = '<i><d p="2.0,1,25,16777215,0,0,0,0">fresh</d></i>'
        fake_video = MagicMock()
        fake_video.get_danmaku_xml = AsyncMock(side_effect=[valid_xml, corrupt_xml])
        fake_video._danmaku_upstream_error = False
        setex_mock = AsyncMock(return_value=True)
        with (
            patch.object(res.appredis, "get", AsyncMock(return_value=corrupt_xml.encode("utf-8"))),
            patch.object(res.appredis, "setex", setex_mock),
            patch.object(res, "make_video", return_value=fake_video),
        ):
            r_recovered = await test_client.get(sign_danmaku_url("BV1xx411c7mD", 6))
            self.assertEqual(r_recovered.status_code, 200)
            body = await r_recovered.get_json()
            self.assertEqual(len(body), 1)
            self.assertEqual(body[0]["text"], "fresh")
            setex_mock.assert_awaited_once()

            setex_mock.reset_mock()
            r_bad_up = await test_client.get(sign_danmaku_url("BV1xx411c7mD", 7))
            self.assertEqual(r_bad_up.status_code, 200)
            self.assertEqual(await r_bad_up.get_json(), [])
            setex_mock.assert_not_awaited()

    async def test_subtitle_vtt_reuses_cached_urls_across_language_switches(self):
        res._subtitle_neg_cache.clear()
        vid = "BV1xx411c7mD"
        fake_redis = _FakeSubtitleRedis()
        redis_ttls = fake_redis.ttls

        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"
        raw_subs = [
            {"lan": "zh-CN", "lan_doc": "Chinese", "subtitle_url": "//aisubtitle.hdslb.com/zh.json"},
            {"lan": "en-US", "lan_doc": "English", "subtitle_url": "//aisubtitle.hdslb.com/en.json"},
            {"lan": "ai-ja", "lan_doc": "Japanese", "ai_status": 2, "subtitle_url": "//aisubtitle.hdslb.com/ja.json"},
        ]
        bcc_by_url = {
            "https://aisubtitle.hdslb.com/zh.json": b'{"body":[{"from":0,"to":1,"content":"ni hao"}]}',
            "https://aisubtitle.hdslb.com/en.json": b'{"body":[{"from":0,"to":1,"content":"hello"}]}',
            "https://aisubtitle.hdslb.com/ja.json": b'{"body":[{"from":0,"to":1,"content":"konnichiwa"}]}',
        }
        fake_video = MagicMock()
        fake_video.get_subtitle_meta = AsyncMock(return_value=raw_subs)
        make_video_mock = MagicMock(return_value=fake_video)

        async def fake_http_get(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"content-type": "application/json"}
            resp.content = bcc_by_url[url]
            return resp

        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=fake_http_get)
        test_client = app.test_client()

        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res, "appredis", fake_redis),
            patch.object(res, "make_video", make_video_mock),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=fake_client)),
        ):
            warmed = await res.get_cached_subtitle_entries(vid, 0)
            self.assertEqual(len(warmed), 3)
            for entry in warmed:
                self.assertEqual(set(entry.keys()), {"lan", "srclang", "label", "auto_generated"})
                self.assertNotIn("subtitle_url", entry)

            list_resp = await test_client.get(sign_subtitle_list_url(vid, 0))
            self.assertEqual(list_resp.status_code, 200)
            list_json = await list_resp.get_json()
            self.assertEqual(list_json, warmed)
            for entry in list_json:
                self.assertNotIn("subtitle_url", entry)

            self.assertEqual(fake_video.get_subtitle_meta.await_count, 1)
            self.assertEqual(redis_ttls.get(f"miku_sublist_{vid}_0"), 1800)
            self.assertEqual(redis_ttls.get(f"miku_suburls_{vid}_0"), 1800)

            for lan, expected_text in (("zh-CN", "ni hao"), ("en-US", "hello"), ("ai-ja", "konnichiwa")):
                vtt_resp = await test_client.get(sign_subtitle_vtt_url(vid, 0, lan))
                self.assertEqual(vtt_resp.status_code, 200)
                body = (await vtt_resp.get_data()).decode()
                self.assertTrue(body.startswith("WEBVTT"))
                self.assertIn(expected_text, body)

            miss_resp = await test_client.get(sign_subtitle_vtt_url(vid, 0, "de-DE"))
            self.assertEqual(miss_resp.status_code, 404)
            self.assertEqual(res._subtitle_neg_cache.get(f"{vid}:0:de-DE"), 404)

        self.assertEqual(fake_video.get_subtitle_meta.await_count, 1)
        self.assertEqual(make_video_mock.call_count, 1)
        self.assertEqual(fake_client.get.await_count, 3)

    async def test_subtitle_vtt_cold_cache_and_legacy_sublist_populate_url_cache(self):
        res._subtitle_neg_cache.clear()
        vid = "BV1xx411c7mD"
        fake_redis = _FakeSubtitleRedis()
        redis_store = fake_redis.store
        redis_ttls = fake_redis.ttls

        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"
        raw_subs = [
            {"lan": "zh-CN", "lan_doc": "Chinese", "subtitle_url": "//aisubtitle.hdslb.com/p0_zh.json"},
            {"lan": "en-US", "lan_doc": "English", "subtitle_url": "//aisubtitle.hdslb.com/p0_en.json"},
        ]
        fake_video = MagicMock()
        fake_video.get_subtitle_meta = AsyncMock(return_value=raw_subs)

        async def fake_http_get(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"content-type": "application/json"}
            resp.content = b'{"body":[{"from":0,"to":1,"content":"line"}]}'
            return resp

        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=fake_http_get)
        test_client = app.test_client()

        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res, "appredis", fake_redis),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=fake_client)),
        ):
            r_zh = await test_client.get(sign_subtitle_vtt_url(vid, 0, "zh-CN"))
            self.assertEqual(r_zh.status_code, 200)
            self.assertIn(f"miku_sublist_{vid}_0", redis_store)
            self.assertIn(f"miku_suburls_{vid}_0", redis_store)
            self.assertEqual(redis_ttls[f"miku_sublist_{vid}_0"], 1800)
            self.assertEqual(redis_ttls[f"miku_suburls_{vid}_0"], 1800)
            self.assertEqual(redis_ttls[f"miku_sub_{vid}_0_zh-CN"], 86400)

            r_en = await test_client.get(sign_subtitle_vtt_url(vid, 0, "en-US"))
            self.assertEqual(r_en.status_code, 200)
            r_list = await test_client.get(sign_subtitle_list_url(vid, 0))
            self.assertEqual(r_list.status_code, 200)
            self.assertEqual(len(await r_list.get_json()), 2)
            self.assertEqual(fake_video.get_subtitle_meta.await_count, 1)

            redis_store[f"miku_sublist_{vid}_1"] = (
                '[{"lan":"zh-CN","srclang":"zh-CN","label":"Chinese","auto_generated":false}]'
            )
            r_legacy_1 = await test_client.get(sign_subtitle_vtt_url(vid, 1, "zh-CN"))
            self.assertEqual(r_legacy_1.status_code, 200)
            self.assertIn(f"miku_suburls_{vid}_1", redis_store)
            self.assertEqual(fake_video.get_subtitle_meta.await_count, 2)

            r_legacy_2 = await test_client.get(sign_subtitle_vtt_url(vid, 1, "en-US"))
            self.assertEqual(r_legacy_2.status_code, 200)
            self.assertEqual(fake_video.get_subtitle_meta.await_count, 2)

    async def test_subtitle_vtt_refreshes_stale_cached_url_on_403_and_404(self):
        res._subtitle_neg_cache.clear()
        vid = "BV1xx411c7mD"
        fake_redis = _FakeSubtitleRedis(
            {
                f"miku_suburls_{vid}_0": (
                    '{"zh-CN":"//aisubtitle.hdslb.com/old_zh.json",'
                    '"en-US":"//aisubtitle.hdslb.com/old_en.json",'
                    '"ja-JP":"//aisubtitle.hdslb.com/old_ja.json",'
                    '"ko-KR":"//aisubtitle.hdslb.com/old_ko.json"}'
                )
            }
        )
        redis_store = fake_redis.store

        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"
        refreshed_subs = [
            {"lan": "zh-CN", "lan_doc": "Chinese", "subtitle_url": "//aisubtitle.hdslb.com/new_zh.json"},
            {"lan": "en-US", "lan_doc": "English", "subtitle_url": "//aisubtitle.hdslb.com/new_en.json"},
            {"lan": "ja-JP", "lan_doc": "Japanese", "subtitle_url": "//aisubtitle.hdslb.com/old_ja.json"},
        ]
        fake_video = MagicMock()
        fake_video.get_subtitle_meta = AsyncMock(return_value=refreshed_subs)

        responses_by_url = {
            "https://aisubtitle.hdslb.com/old_zh.json": (403, {"content-type": "application/json"}, b'{"code":-403}'),
            "https://aisubtitle.hdslb.com/new_zh.json": (
                200,
                {"content-type": "application/json"},
                b'{"body":[{"from":0,"to":1,"content":"fresh zh"}]}',
            ),
            "https://aisubtitle.hdslb.com/old_en.json": (404, {"content-type": "application/json"}, b'{"code":-404}'),
            "https://aisubtitle.hdslb.com/new_en.json": (
                200,
                {"content-type": "application/json"},
                b'{"body":[{"from":0,"to":1,"content":"fresh en"}]}',
            ),
            "https://aisubtitle.hdslb.com/old_ja.json": (
                403,
                {"content-type": "text/html; charset=utf-8"},
                b"<html><body>waf</body></html>",
            ),
            "https://aisubtitle.hdslb.com/old_ko.json": (404, {"content-type": "application/json"}, b'{"code":-404}'),
        }

        async def fake_http_get(url, **kwargs):
            status_code, headers, content = responses_by_url[url]
            resp = MagicMock()
            resp.status_code = status_code
            resp.headers = headers
            resp.content = content
            return resp

        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=fake_http_get)
        test_client = app.test_client()

        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res, "appredis", fake_redis),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=fake_client)),
        ):
            r_ja = await test_client.get(sign_subtitle_vtt_url(vid, 0, "ja-JP"))
            self.assertEqual(r_ja.status_code, 502)
            self.assertIsNone(res._subtitle_neg_cache.get(f"{vid}:0:ja-JP"))
            self.assertEqual(fake_video.get_subtitle_meta.await_count, 0)

            r_zh = await test_client.get(sign_subtitle_vtt_url(vid, 0, "zh-CN"))
            self.assertEqual(r_zh.status_code, 200)
            self.assertIn("fresh zh", (await r_zh.get_data()).decode())
            self.assertEqual(fake_video.get_subtitle_meta.await_count, 1)

            redis_store[f"miku_suburls_{vid}_0"] = (
                '{"en-US":"//aisubtitle.hdslb.com/old_en.json","ko-KR":"//aisubtitle.hdslb.com/old_ko.json"}'
            )
            r_en = await test_client.get(sign_subtitle_vtt_url(vid, 0, "en-US"))
            self.assertEqual(r_en.status_code, 200)
            self.assertIn("fresh en", (await r_en.get_data()).decode())
            self.assertEqual(fake_video.get_subtitle_meta.await_count, 2)

            redis_store[f"miku_suburls_{vid}_0"] = '{"ko-KR":"//aisubtitle.hdslb.com/old_ko.json"}'
            r_ko = await test_client.get(sign_subtitle_vtt_url(vid, 0, "ko-KR"))
            self.assertEqual(r_ko.status_code, 404)
            self.assertEqual(res._subtitle_neg_cache.get(f"{vid}:0:ko-KR"), 404)
            self.assertEqual(fake_video.get_subtitle_meta.await_count, 3)

    async def test_subtitle_gaia_352_does_not_cache_urls_or_neg_cache(self):
        from types import SimpleNamespace

        from miku.api import video as video_api

        res._subtitle_neg_cache.clear()
        vid = "BV1xx411c7mD"
        fake_cred = SimpleNamespace(sessdata="fake-sessdata")
        test_client = app.test_client()
        setex_mock = AsyncMock()

        async def gaia_playurl(self, api, params, label):
            return {"v_voucher": "voucher_456"}

        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "setex", setex_mock),
            patch.object(video_api.Video, "_get_cid_by_index", AsyncMock(return_value=12345)),
            patch.object(video_api.Video, "_request_playurl", gaia_playurl),
        ):
            r_list = await test_client.get(sign_subtitle_list_url(vid, 2))
            self.assertEqual(r_list.status_code, 200)
            self.assertEqual(await r_list.get_json(), [])

            r_vtt = await test_client.get(sign_subtitle_vtt_url(vid, 2, "zh-CN"))
            self.assertEqual(r_vtt.status_code, 502)

        setex_mock.assert_not_awaited()
        self.assertIsNone(res._subtitle_neg_cache.get(f"{vid}:2:zh-CN"))

    def test_bcc_to_vtt_skips_non_finite_timestamps(self):
        vtt = res.bcc_to_vtt(
            {
                "body": [
                    {"from": float("nan"), "to": 1.0, "content": "nan-start"},
                    {"from": 0.5, "to": float("inf"), "content": "inf-end"},
                    {"from": float("-inf"), "to": 2.0, "content": "neginf-start"},
                    {"from": -1.5, "to": 1.25, "content": "negative-clamped"},
                    {"from": 2.0, "to": 3.5, "content": "valid-cue"},
                ]
            }
        )
        self.assertTrue(vtt.startswith("WEBVTT\n"))
        self.assertNotIn("nan-start", vtt)
        self.assertNotIn("inf-end", vtt)
        self.assertNotIn("neginf-start", vtt)
        self.assertIn("00:00:00.000 --> 00:00:01.250\nnegative-clamped", vtt)
        self.assertIn("00:00:02.000 --> 00:00:03.500\nvalid-cue", vtt)

        empty_vtt = res.bcc_to_vtt({"body": [{"from": float("nan"), "to": float("inf"), "content": "bad"}]})
        self.assertEqual(empty_vtt, "WEBVTT\n")

    def test_subtitle_helpers_handle_malformed_payloads(self):
        for bad_bcc in (None, [], "bad", 123, {"body": None}, {"body": 123}, {"body": "bad"}):
            with self.subTest(bad_bcc=bad_bcc):
                self.assertEqual(res.bcc_to_vtt(bad_bcc), "WEBVTT\n")

        entries = res._subtitle_entries(
            [
                None,
                {"lan": 123, "subtitle_url": "//aisubtitle.hdslb.com/1.json"},
                {"lan": "en-US", "subtitle_url": 456},
                {"lan": "ai-zh", "subtitle_url": "//aisubtitle.hdslb.com/2.json", "lan_doc": 789, "ai_status": 1},
                {"lan": "zh-CN", "subtitle_url": "//aisubtitle.hdslb.com/4.json", "lan_doc": 789, "ai_status": 1},
                {"lan": "ja", "subtitle_url": "//aisubtitle.hdslb.com/3.json", "lan_doc": "Japanese", "ai_status": 0},
            ]
        )
        self.assertEqual(
            entries,
            [
                {"lan": "ai-zh", "srclang": "zh", "label": "ai-zh", "auto_generated": True},
                {"lan": "zh-CN", "srclang": "zh-CN", "label": "zh-CN (AI)", "auto_generated": True},
                {"lan": "ja", "srclang": "ja", "label": "Japanese", "auto_generated": False},
            ],
        )

    async def test_subtitle_vtt_serves_200_when_redis_setex_fails(self):
        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"
        fake_video = MagicMock()
        fake_video.get_subtitle_meta = AsyncMock(
            return_value=[{"lan": "zh-CN", "subtitle_url": "//aisubtitle.hdslb.com/sub.json"}]
        )

        async def ok_get(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.content = b'{"body":[{"from":0,"to":1.5,"content":"still works"}]}'
            return resp

        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=ok_get)
        res._subtitle_neg_cache.clear()
        vtt_path = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN")
        vtt_sig = vtt_path.split("/")[4]
        fake_redis = _FakeSubtitleRedis(write_error=RuntimeError("READONLY"))
        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res, "appredis", fake_redis),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=fake_client)),
        ):
            async with app.test_request_context(vtt_path):
                resp = await res.subtitle_vtt_res("BV1xx411c7mD", "0", "zh-CN", sig=vtt_sig)

        self.assertEqual(resp.status_code, 200)
        body = (await resp.get_data()).decode()
        self.assertTrue(body.startswith("WEBVTT"))
        self.assertIn("still works", body)

    async def test_subtitle_redis_reads_and_writes_are_batched(self):
        res._subtitle_neg_cache.clear()
        vid = "BV1xx411c7mD"
        fake_redis = _FakeSubtitleRedis()
        fake_cred = MagicMock()
        fake_cred.sessdata = "s123"
        raw_subs = [
            {"lan": "zh-CN", "lan_doc": "Chinese", "subtitle_url": "//aisubtitle.hdslb.com/zh.json"},
            {"lan": "en-US", "lan_doc": "English", "subtitle_url": "//aisubtitle.hdslb.com/en.json"},
        ]
        fake_video = MagicMock()
        fake_video.get_subtitle_meta = AsyncMock(return_value=raw_subs)

        async def ok_get(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"content-type": "application/json"}
            resp.content = b'{"body":[{"from":0,"to":1,"content":"batched"}]}'
            return resp

        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=ok_get)
        test_client = app.test_client()

        with (
            patch.object(res.shared, "appcred", fake_cred),
            patch.object(res, "appredis", fake_redis),
            patch.object(res, "make_video", return_value=fake_video),
            patch.object(res, "_is_safe_subtitle_url", AsyncMock(return_value=True)),
            patch.object(res.shared.Network, "get_media_async_client", AsyncMock(return_value=fake_client)),
        ):
            # Cold VTT miss: 1 MGET([vtt_key, urls_key]), 0 GETs, 1 pipeline write of 3 keys (vtt + sublist + suburls)
            r1 = await test_client.get(sign_subtitle_vtt_url(vid, 0, "zh-CN"))
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(fake_redis.mget_calls, 1)
            self.assertEqual(fake_redis.get_calls, 0)
            self.assertEqual(fake_redis.setex_calls, 0)
            self.assertEqual(fake_redis.pipeline_calls, 1)
            self.assertEqual(fake_redis.pipeline_flags, [False])
            self.assertEqual(fake_redis.pipeline_batch_sizes, [3])
            self.assertEqual(
                fake_redis.mget_keys[0],
                [f"miku_sub_{vid}_0_zh-CN", f"miku_suburls_{vid}_0"],
            )

            # Second language with warm urls cache: 1 MGET, 0 GETs, 1 pipeline write of 1 key (vtt only)
            r2 = await test_client.get(sign_subtitle_vtt_url(vid, 0, "en-US"))
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(fake_redis.mget_calls, 2)
            self.assertEqual(fake_redis.get_calls, 0)
            self.assertEqual(fake_redis.pipeline_calls, 2)
            self.assertEqual(fake_redis.pipeline_batch_sizes, [3, 1])

            # Direct _load_subtitle_meta hit batches [list_key, urls_key] into 1 MGET
            entries, urls = await res._load_subtitle_meta(vid, 0, fake_cred)
            self.assertEqual(len(entries), 2)
            self.assertIn("zh-CN", urls)
            self.assertEqual(fake_redis.mget_calls, 3)
            self.assertEqual(
                fake_redis.mget_keys[2],
                [f"miku_sublist_{vid}_0", f"miku_suburls_{vid}_0"],
            )

            # Cold get_cached_subtitle_entries miss: 1 GET (miss), 0 MGETs, 1 pipeline write of 2 keys
            mget_before = fake_redis.mget_calls
            get_before = fake_redis.get_calls
            pipe_before = fake_redis.pipeline_calls
            entries_p1 = await res.get_cached_subtitle_entries(vid, 1)
            self.assertEqual(len(entries_p1), 2)
            self.assertEqual(fake_redis.get_calls - get_before, 1)
            self.assertEqual(fake_redis.mget_calls - mget_before, 0)
            self.assertEqual(fake_redis.pipeline_calls - pipe_before, 1)
            self.assertEqual(fake_redis.pipeline_batch_sizes[-1], 2)

    async def test_overlong_av_id_rejected_consistently_across_routes(self):
        import miku.core.rate_limit as rate_limit_mod

        overlong_vid = "av" + "1" * 21
        client = app.test_client()
        with patch.dict(rate_limit_mod.appconf["rate_limit"], {"enabled": False}):
            for path in (f"/video/{overlong_vid}", f"/video_listen/{overlong_vid}"):
                with self.subTest(path=path):
                    resp = await client.get(path)
                    self.assertEqual(resp.status_code, 400)

            sub_list_resp = await client.get(sign_subtitle_list_url(overlong_vid, 0))
            self.assertEqual(sub_list_resp.status_code, 200)
            self.assertEqual(await sub_list_resp.get_json(), [])

            sub_vtt_resp = await client.get(sign_subtitle_vtt_url(overlong_vid, 0, "zh-CN"))
            self.assertEqual(sub_vtt_resp.status_code, 404)

            dm_resp = await client.get(sign_danmaku_url(overlong_vid, 0))
            self.assertEqual(dm_resp.status_code, 200)
            self.assertEqual(await dm_resp.get_data(), b"[]")

            dl_resp = await client.post(
                "/download",
                headers={"Sec-Fetch-Site": "same-origin"},
                form={"vid": overlong_vid},
            )
            self.assertEqual(dl_resp.status_code, 400)

    async def test_subtitle_vtt_parse_offloaded_to_bounded_worker_thread(self):
        import threading

        import miku.media.res as res_mod
        import miku.state as shared
        from miku.api.credential import Credential

        main_tid = threading.get_ident()
        worker_tids: list[int] = []
        active = 0
        peak = 0
        lock = threading.Lock()

        def tracked_parse(raw: bytes) -> str:
            nonlocal active, peak
            with lock:
                worker_tids.append(threading.get_ident())
                active += 1
                peak = max(peak, active)
            import time

            time.sleep(0.05)
            with lock:
                active -= 1
            return res_mod._parse_subtitle_bcc_to_vtt(raw)

        sample_bcc = b'{"body":[{"from":0.5,"to":2.0,"content":"Hello Miku"}]}'
        results = await asyncio.gather(*[res_mod._run_subtitle_parse(tracked_parse, sample_bcc) for _ in range(5)])
        self.assertEqual(len(results), 5)
        for vtt in results:
            self.assertIn("WEBVTT", vtt)
            self.assertIn("Hello Miku", vtt)
        self.assertTrue(all(tid != main_tid for tid in worker_tids))
        self.assertLessEqual(peak, res_mod._SUBTITLE_PARSE_CONCURRENCY)

        fake_resp = MagicMock(status_code=200, content=sample_bcc, headers={"content-type": "application/json"})
        run_parse_spy = AsyncMock(wraps=res_mod._run_subtitle_parse)
        res_mod._subtitle_neg_cache.clear()
        client = app.test_client()
        with (
            patch.object(shared, "appcred", Credential(sessdata="s1")),
            patch.object(
                res_mod,
                "_redis_mget",
                AsyncMock(return_value=[None, '{"zh-CN": "https://aisubtitle.hdslb.com/bfs/subtitle/a.json"}']),
            ),
            patch.object(res_mod, "_fetch_subtitle_bcc", AsyncMock(return_value=fake_resp)),
            patch.object(res_mod, "_redis_setex_many", AsyncMock()),
            patch.object(res_mod, "_run_subtitle_parse", run_parse_spy),
        ):
            resp = await client.get(sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN"))

        self.assertEqual(resp.status_code, 200)
        self.assertIn("Hello Miku", await resp.get_data(as_text=True))
        run_parse_spy.assert_awaited_once_with(res_mod._parse_subtitle_bcc_to_vtt, sample_bcc)


if __name__ == "__main__":
    unittest.main()
