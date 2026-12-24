# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import miku.state as shared
from fake_cdn import FakeCdnConnection
from miku.core.config import get_default_config, load_config
from miku.services.network import Network, PinnedAsyncNetworkBackend, close_global_client


class TestProxyConfig(unittest.TestCase):
    def test_default_proxy_config_values(self) -> None:
        env = dict(os.environ)
        for key in (
            "HTTP_PROXY",
            "http_proxy",
            "HTTPS_PROXY",
            "https_proxy",
            "ALL_PROXY",
            "all_proxy",
            "MEDIA_PROXY_URL",
            "MEDIA_DIRECT",
        ):
            env.pop(key, None)

        with patch.dict(os.environ, env, clear=True):
            conf = get_default_config()

        self.assertEqual(
            conf["proxy"],
            {
                "proxy_url": None,
                "media_proxy_url": None,
                "media_direct": False,
            },
        )

    def test_env_sets_media_proxy_url_and_media_direct(self) -> None:
        with patch.dict(
            os.environ,
            {
                "HTTP_PROXY": "socks5://127.0.0.1:1080",
                "MEDIA_PROXY_URL": "  http://127.0.0.1:7890  ",
                "MEDIA_DIRECT": "TRUE",
            },
            clear=False,
        ):
            conf = get_default_config()

        self.assertEqual(conf["proxy"]["proxy_url"], "socks5://127.0.0.1:1080")
        self.assertEqual(conf["proxy"]["media_proxy_url"], "http://127.0.0.1:7890")
        self.assertTrue(conf["proxy"]["media_direct"])

    def test_toml_loading_and_env_override_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.toml"
            cfg_path.write_text(
                '[proxy]\nproxy_url = "socks5://api:1080"\nmedia_proxy_url = "http://toml-media:8080"\nmedia_direct = false\n',
                encoding="utf-8",
            )

            base_env = dict(os.environ)
            for key in (
                "HTTP_PROXY",
                "http_proxy",
                "HTTPS_PROXY",
                "https_proxy",
                "ALL_PROXY",
                "all_proxy",
                "MEDIA_PROXY_URL",
                "MEDIA_DIRECT",
            ):
                base_env.pop(key, None)
            with patch.dict(os.environ, base_env, clear=True):
                conf_toml = load_config(cfg_path)

            self.assertEqual(conf_toml["proxy"]["proxy_url"], "socks5://api:1080")
            self.assertEqual(conf_toml["proxy"]["media_proxy_url"], "http://toml-media:8080")
            self.assertFalse(conf_toml["proxy"]["media_direct"])

            with patch.dict(
                os.environ,
                {
                    **base_env,
                    "MEDIA_PROXY_URL": "http://env-media:9090",
                    "MEDIA_DIRECT": "true",
                },
                clear=True,
            ):
                conf_env = load_config(cfg_path)

            self.assertEqual(conf_env["proxy"]["proxy_url"], "socks5://api:1080")
            self.assertEqual(conf_env["proxy"]["media_proxy_url"], "http://env-media:9090")
            self.assertTrue(conf_env["proxy"]["media_direct"])

            with patch.dict(
                os.environ,
                {
                    **base_env,
                    "MEDIA_PROXY_URL": "",
                    "MEDIA_DIRECT": "false",
                },
                clear=True,
            ):
                conf_cleared = load_config(cfg_path)

            self.assertIsNone(conf_cleared["proxy"]["media_proxy_url"])
            self.assertFalse(conf_cleared["proxy"]["media_direct"])

            with patch.dict(
                os.environ,
                {
                    **base_env,
                    "HTTPS_PROXY": "socks5h://env-api:1080",
                },
                clear=True,
            ):
                conf_proxy_env = load_config(cfg_path)
            self.assertEqual(conf_proxy_env["proxy"]["proxy_url"], "socks5h://env-api:1080")

            with patch.dict(
                os.environ,
                {
                    **base_env,
                    "HTTP_PROXY": "",
                },
                clear=True,
            ):
                conf_proxy_cleared = load_config(cfg_path)
            self.assertIsNone(conf_proxy_cleared["proxy"]["proxy_url"])

    def test_load_config_handles_non_dict_proxy_section_with_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.toml"
            cfg_path.write_text('proxy = "invalid"\n', encoding="utf-8")
            with patch.dict(
                os.environ,
                {"MEDIA_PROXY_URL": "http://env-media:9090", "MEDIA_DIRECT": "true"},
                clear=False,
            ):
                conf = load_config(cfg_path)
            self.assertEqual(
                conf["proxy"],
                {"media_proxy_url": "http://env-media:9090", "media_direct": True},
            )

    def test_live_cdn_route_defaults_env_and_toml(self) -> None:
        base_env = dict(os.environ)
        base_env.pop("LIVE_CDN_ROUTE", None)
        with patch.dict(os.environ, base_env, clear=True):
            conf_default = get_default_config()
        self.assertEqual(conf_default["live"]["cdn_route"], "auto")

        with patch.dict(os.environ, {**base_env, "LIVE_CDN_ROUTE": "  OVB  "}, clear=True):
            conf_env = get_default_config()
        self.assertEqual(conf_env["live"]["cdn_route"], "ovb")

        with patch.dict(os.environ, {**base_env, "LIVE_CDN_ROUTE": "   "}, clear=True):
            conf_blank = get_default_config()
        self.assertEqual(conf_blank["live"]["cdn_route"], "auto")

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.toml"
            cfg_path.write_text('[live]\ncdn_route = "cn"\n', encoding="utf-8")
            with patch.dict(os.environ, base_env, clear=True):
                conf_toml = load_config(cfg_path)
        self.assertEqual(conf_toml["live"]["cdn_route"], "cn")


class TestNetworkMediaProxy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from miku.api.client import request_settings

        self._orig_proxy = Network._proxy_url
        self._orig_media_proxy = Network._media_proxy_url
        self._orig_api_proxy = request_settings.get_proxy()
        Network._proxy_url = None
        Network._media_proxy_url = None
        await close_global_client()

    async def asyncTearDown(self) -> None:
        from miku.api.client import request_settings

        Network._proxy_url = self._orig_proxy
        Network._media_proxy_url = self._orig_media_proxy
        request_settings.set_proxy(self._orig_api_proxy)
        await close_global_client()

    def test_get_media_proxy_falls_back_to_get_proxy_by_default(self) -> None:
        with patch.dict(
            shared.appconf,
            {"proxy": {"proxy_url": "socks5://api:1080", "media_proxy_url": None, "media_direct": False}},
            clear=False,
        ):
            self.assertEqual(Network.get_proxy(), "socks5h://api:1080")
            self.assertEqual(Network.get_media_proxy(), "socks5h://api:1080")

        with (
            patch.dict(
                shared.appconf,
                {"proxy": {"proxy_url": None, "media_proxy_url": None, "media_direct": False}},
                clear=False,
            ),
            patch.object(Network, "get_proxy", return_value="socks5://mocked:1080") as mock_get_proxy,
        ):
            self.assertEqual(Network.get_media_proxy(), "socks5h://mocked:1080")
            mock_get_proxy.assert_called_once_with()

    def test_media_proxy_url_overrides_proxy_url(self) -> None:
        with patch.dict(
            shared.appconf,
            {
                "proxy": {
                    "proxy_url": "socks5://api:1080",
                    "media_proxy_url": "http://media:8080",
                    "media_direct": False,
                }
            },
            clear=False,
        ):
            self.assertEqual(Network.get_proxy(), "socks5h://api:1080")
            self.assertEqual(Network.get_media_proxy(), "http://media:8080")

    def test_media_direct_overrides_proxy_url_and_media_proxy_url(self) -> None:
        with patch.dict(
            shared.appconf,
            {
                "proxy": {
                    "proxy_url": "socks5://api:1080",
                    "media_proxy_url": "http://media:8080",
                    "media_direct": True,
                }
            },
            clear=False,
        ):
            self.assertEqual(Network.get_proxy(), "socks5h://api:1080")
            self.assertIsNone(Network.get_media_proxy())

    def test_set_media_proxy_precedence_and_clear(self) -> None:
        with patch.dict(
            shared.appconf,
            {
                "proxy": {
                    "proxy_url": "socks5://api:1080",
                    "media_proxy_url": "http://media:8080",
                    "media_direct": True,
                }
            },
            clear=False,
        ):
            Network.set_media_proxy("http://override:9090")
            self.assertEqual(Network.get_media_proxy(), "http://override:9090")

            Network.set_media_proxy("")
            self.assertIsNone(Network.get_media_proxy())

            Network.set_media_proxy(None)
            self.assertIsNone(Network.get_media_proxy())

    async def test_media_and_image_clients_use_media_proxy_wiring(self) -> None:
        with patch.dict(
            shared.appconf,
            {
                "proxy": {
                    "proxy_url": "http://127.0.0.1:18080",
                    "media_proxy_url": "http://127.0.0.1:18081",
                    "media_direct": False,
                }
            },
            clear=False,
        ):
            with patch("miku.services.network.httpx.AsyncClient", wraps=httpx.AsyncClient) as mock_client_cls:
                api_client = await Network.get_async_client()
                media_client = await Network.get_media_async_client()
                image_client = await Network.get_image_client()

            self.assertIsNot(api_client, media_client)
            self.assertIsNot(media_client, image_client)
            self.assertIs(await Network.get_media_async_client(), media_client)

            self.assertEqual(mock_client_cls.call_args_list[0].kwargs.get("proxy"), "http://127.0.0.1:18080")
            self.assertEqual(mock_client_cls.call_args_list[0].kwargs.get("http2"), False)
            self.assertEqual(mock_client_cls.call_args_list[1].kwargs.get("proxy"), "http://127.0.0.1:18081")
            self.assertEqual(mock_client_cls.call_args_list[1].kwargs.get("http2"), False)
            self.assertEqual(mock_client_cls.call_args_list[2].kwargs.get("proxy"), "http://127.0.0.1:18081")
            self.assertEqual(mock_client_cls.call_args_list[2].kwargs.get("http2"), True)

    async def test_media_direct_wires_none_proxy_to_media_and_image_clients(self) -> None:
        with patch.dict(
            shared.appconf,
            {
                "proxy": {
                    "proxy_url": "http://127.0.0.1:18080",
                    "media_proxy_url": "http://127.0.0.1:18081",
                    "media_direct": True,
                }
            },
            clear=False,
        ):
            with patch("miku.services.network.httpx.AsyncClient", wraps=httpx.AsyncClient) as mock_client_cls:
                await Network.get_async_client()
                await Network.get_media_async_client()
                await Network.get_image_client()

            self.assertEqual(mock_client_cls.call_args_list[0].kwargs.get("proxy"), "http://127.0.0.1:18080")
            self.assertIsNone(mock_client_cls.call_args_list[1].kwargs.get("proxy"))
            self.assertIsNone(mock_client_cls.call_args_list[2].kwargs.get("proxy"))

    async def test_getters_recreate_closed_clients_with_expected_settings(self) -> None:
        expected_timeout = httpx.Timeout(None, connect=15.0, pool=30.0, read=30.0)
        cases = (
            (
                "api",
                Network.get_async_client,
                "http://127.0.0.1:18080",
                False,
                httpx.Limits(max_connections=100, max_keepalive_connections=30),
            ),
            (
                "media",
                Network.get_media_async_client,
                "http://127.0.0.1:18081",
                False,
                httpx.Limits(max_connections=100, max_keepalive_connections=30),
            ),
            (
                "image",
                Network.get_image_client,
                "http://127.0.0.1:18081",
                True,
                httpx.Limits(max_connections=150, max_keepalive_connections=50),
            ),
        )

        with patch.dict(
            shared.appconf,
            {
                "proxy": {
                    "proxy_url": "http://127.0.0.1:18080",
                    "media_proxy_url": "http://127.0.0.1:18081",
                    "media_direct": False,
                }
            },
            clear=False,
        ):
            for label, getter, expected_proxy, expected_http2, expected_limits in cases:
                with self.subTest(client=label):
                    initial_client = await getter()
                    await initial_client.aclose()
                    self.assertTrue(initial_client.is_closed)

                    with patch("miku.services.network.httpx.AsyncClient", wraps=httpx.AsyncClient) as mock_client_cls:
                        recreated_client = await getter()

                    self.assertIsNot(recreated_client, initial_client)
                    self.assertFalse(recreated_client.is_closed)
                    self.assertIs(await getter(), recreated_client)
                    mock_client_cls.assert_called_once()
                    kwargs = mock_client_cls.call_args.kwargs
                    self.assertEqual(kwargs.get("proxy"), expected_proxy)
                    self.assertEqual(kwargs.get("http2"), expected_http2)
                    self.assertEqual(kwargs.get("trust_env"), False)
                    self.assertEqual(kwargs.get("follow_redirects"), False)
                    self.assertEqual(kwargs.get("timeout"), expected_timeout)
                    self.assertEqual(kwargs.get("limits"), expected_limits)
                    self.assertIsInstance(
                        recreated_client._transport._pool._network_backend,
                        PinnedAsyncNetworkBackend,
                    )

    async def test_set_media_proxy_closes_media_and_image_clients_only(self) -> None:
        api_client = MagicMock(is_closed=False)
        api_client.aclose = AsyncMock()
        media_client = MagicMock(is_closed=False)
        media_client.aclose = AsyncMock()
        image_client = MagicMock(is_closed=False)
        image_client.aclose = AsyncMock()

        Network._async_client = api_client
        Network._media_async_client = media_client
        Network._image_client = image_client

        Network.set_media_proxy("http://127.0.0.1:18082")
        await asyncio.sleep(0)

        self.assertIs(Network._async_client, api_client)
        api_client.aclose.assert_not_awaited()
        self.assertIsNone(Network._media_async_client)
        self.assertIsNone(Network._image_client)
        media_client.aclose.assert_awaited_once()
        image_client.aclose.assert_awaited_once()

    async def test_set_proxy_closes_all_clients_and_close_global_client_closes_media_client(self) -> None:
        api_client = MagicMock(is_closed=False)
        api_client.aclose = AsyncMock()
        media_client = MagicMock(is_closed=False)
        media_client.aclose = AsyncMock()
        image_client = MagicMock(is_closed=False)
        image_client.aclose = AsyncMock()

        Network._async_client = api_client
        Network._media_async_client = media_client
        Network._image_client = image_client

        Network.set_proxy("http://127.0.0.1:18083")
        await asyncio.sleep(0)

        self.assertIsNone(Network._async_client)
        self.assertIsNone(Network._media_async_client)
        self.assertIsNone(Network._image_client)
        api_client.aclose.assert_awaited_once()
        media_client.aclose.assert_awaited_once()
        image_client.aclose.assert_awaited_once()

        media_client_2 = MagicMock(is_closed=False)
        media_client_2.aclose = AsyncMock()
        Network._media_async_client = media_client_2
        await close_global_client()
        media_client_2.aclose.assert_awaited_once()
        self.assertIsNone(Network._media_async_client)

    async def test_download_job_uses_media_proxy_instead_of_api_proxy(self) -> None:
        import miku.dash.download_job as download_job

        captured_proxies: list[str | None] = []

        async def fake_peek(_urls, _headers, proxy_url, cancel_event=None):
            captured_proxies.append(proxy_url)
            return 1024

        async def fake_download_track(urls, headers, proxy_url, outpath, *args, **kwargs):
            captured_proxies.append(proxy_url)
            Path(outpath).write_bytes(b"mp4data")
            return 7

        job = download_job._DownloadJob("BV1xx411c7mD", 1, 80, mode="video")

        with (
            patch.dict(
                shared.appconf,
                {
                    "proxy": {
                        "proxy_url": "http://api-proxy:1080",
                        "media_proxy_url": "http://media-proxy:8080",
                        "media_direct": False,
                    }
                },
                clear=False,
            ),
            patch.object(download_job, "_make_video", return_value=MagicMock()),
            patch.object(
                download_job,
                "video_get_dash_for_qn",
                AsyncMock(return_value={"durl": [{"url": "https://upos-sz-mirrorali.bilivideo.com/test.mp4"}]}),
            ),
            patch.object(
                download_job,
                "_resolve_durl_download",
                AsyncMock(return_value=("https://upos-sz-mirrorali.bilivideo.com/test.mp4", 80, ".mp4")),
            ),
            patch.object(download_job, "_is_safe_dash_url_async", AsyncMock(return_value=True)),
            patch.object(download_job, "_build_dash_cdn_headers", AsyncMock(return_value={})),
            patch.object(download_job, "_peek_content_length", side_effect=fake_peek),
            patch.object(download_job, "_download_track_file", side_effect=fake_download_track),
        ):
            await download_job._run_durl_job(job)

        self.assertEqual(captured_proxies, ["http://media-proxy:8080", "http://media-proxy:8080"])

    async def test_proxy_live_hls_and_proxy_main_use_media_proxy(self) -> None:
        from types import SimpleNamespace

        import miku.media.proxy as proxy
        from miku.app import app
        from miku.core.url_signing import sign_live_hls_url

        proxy.direct_stream_slots.reset()
        captured_proxies: list[str | None] = []

        async def fake_establish(target_url, headers, proxy_url, label=""):
            captured_proxies.append(proxy_url)
            return FakeCdnConnection(chunks=[b"#EXTM3U\n"]), SimpleNamespace(
                status_code=200,
                headers={"content-type": "application/vnd.apple.mpegurl"},
            )

        hls_url = "https://d1--ov-gotcha207.bilivideo.com/live-bvc/1/index.m3u8"
        vod_url = "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/video.mp4"
        signed_hls = sign_live_hls_url(hls_url)

        try:
            with (
                patch.dict(
                    shared.appconf,
                    {
                        "proxy": {
                            "proxy_url": "http://api-proxy:1080",
                            "media_proxy_url": "http://media-proxy:8080",
                            "media_direct": True,
                        }
                    },
                    clear=False,
                ),
                patch.object(proxy, "is_safe_proxy_url", AsyncMock(return_value=True)),
                patch.object(proxy.TicketManager, "get_ticket", AsyncMock(return_value="tkt")),
                patch.object(proxy, "_establish_cdn_connection", side_effect=fake_establish),
                patch.object(proxy.appredis, "get", AsyncMock(return_value=vod_url.encode())),
            ):
                client = app.test_client()
                resp_hls = await client.get(signed_hls)
                await resp_hls.get_data()

                async with app.test_request_context(
                    "/proxy/video/BV1xx411c7xx_0_80.mp4", headers={"X-Real-IP": "10.9.9.1"}
                ):
                    resp_vod = await proxy.proxy_main("video/BV1xx411c7xx_0_80.mp4")
                    await resp_vod.get_data()

                with patch.dict(shared.appconf["proxy"], {"media_direct": False}, clear=False):
                    resp_hls_2 = await client.get(signed_hls)
                    await resp_hls_2.get_data()

            self.assertEqual(captured_proxies, [None, None, "http://media-proxy:8080"])
        finally:
            proxy.direct_stream_slots.reset()

    def test_network_set_proxy_syncs_and_clears_bilibili_api_request_settings(self) -> None:
        from miku.api.client import request_settings
        from miku.services.network import configure_bilibili_api_proxy

        orig_api_proxy = request_settings.get_proxy()
        try:
            with patch.dict(
                shared.appconf,
                {"proxy": {"proxy_url": None, "media_proxy_url": None, "media_direct": False}},
                clear=False,
            ):
                Network.set_proxy("socks5h://runtime:1080")
                self.assertEqual(request_settings.get_proxy(), "socks5h://runtime:1080")

                Network.set_proxy("socks4://runtime:1080")
                self.assertEqual(request_settings.get_proxy(), "socks4a://runtime:1080")

                Network.set_proxy("")
                self.assertEqual(request_settings.get_proxy(), "")

                Network.set_proxy("http://another:8080")
                self.assertEqual(request_settings.get_proxy(), "http://another:8080")

                configure_bilibili_api_proxy(None)
                self.assertEqual(request_settings.get_proxy(), "")

                Network.set_proxy("http://again:8080")
                Network.set_proxy(None)
                self.assertEqual(request_settings.get_proxy(), "")
        finally:
            request_settings.set_proxy(orig_api_proxy)


if __name__ == "__main__":
    unittest.main()
