import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.views.audio as audio
from fake_redis import RedisServerTestCase
from miku.app import app
from redis.asyncio import Redis
from redis.exceptions import ResponseError


class AudioCacheTests(RedisServerTestCase):
    async def test_pair_write_failure_preserves_old_pair_or_neither(self):
        await self.redis.execute_command(
            "ACL", "SETUSER", "writer", "on", "nopass", "~*", "+eval", "+setex", "+expire", "-mset"
        )
        writer = Redis(unix_socket_path=self.sock, username="writer")
        try:
            for denied in ("mset", "expire"):
                await self.redis.execute_command("ACL", "SETUSER", "writer", "+mset", "+expire", f"-{denied}")
                for old in (False, True):
                    with self.subTest(denied=denied, old=old):
                        await self.redis.delete("url", "song")
                        if old:
                            await self.redis.mset({"url": "old-url", "song": "old-song"})
                            await self.redis.expire("url", 900)
                            await self.redis.expire("song", 900)
                        with self.assertRaises(ResponseError):
                            await writer.eval(audio._AUDIO_PAIR_SET, 2, "url", "song", "new-url", "new-song")
                        self.assertEqual(
                            await self.redis.mget("url", "song"),
                            [b"old-url", b"old-song"] if old else [None, None],
                        )
                        if old:
                            self.assertGreater(await self.redis.ttl("url"), 890)
                            self.assertGreater(await self.redis.ttl("song"), 890)
        finally:
            await writer.aclose()
        await self.redis.eval(audio._AUDIO_PAIR_SET, 2, "url", "song", "new-url", "new-song")
        self.assertEqual(await self.redis.mget("url", "song"), [b"new-url", b"new-song"])
        for key in ("url", "song"):
            self.assertGreater(await self.redis.ttl(key), 1790)

    async def test_failed_download_cleanup_preserves_newer_pair(self):
        proxy, song = "mikuinv_am123_0_0", "mikuinv_am123_0_0_song"
        for changed in (False, True):
            with self.subTest(changed=changed):
                await self.redis.mset({proxy: "old-url", song: "100"})

                async def download(changed=changed):
                    if changed:
                        await self.redis.eval(audio._AUDIO_PAIR_SET, 2, proxy, song, "new-url", "300")
                    raise RuntimeError("download failed")

                track = MagicMock()
                track.get_info = AsyncMock(return_value={"title": "Song"})
                track.get_download_url = download
                playlist = MagicMock()
                playlist.get_song_list = AsyncMock(return_value={"data": [{"id": 200}]})
                playlist.get_info = AsyncMock(return_value={})
                with (
                    patch.object(audio, "appredis", self.redis),
                    patch.object(audio, "cache_minutes", return_value=0),
                    patch.object(audio.audio, "Audio", return_value=track),
                    patch.object(audio.audio, "AudioList", return_value=playlist),
                    patch.object(audio, "_fetch_audio_comments_safe", AsyncMock(return_value={})),
                    patch.object(audio, "render_template_with_theme", AsyncMock(return_value="ok")),
                ):
                    async with app.test_request_context("/audio_list/am123"):
                        await audio.audio_list_view("am123")
                self.assertEqual(await self.redis.mget(proxy, song), [b"new-url", b"300"] if changed else [None, None])

    async def test_audio_view_cache_hit_repopulates_missing_stream_key_and_coalesces(self):
        auid = "au12345"
        proxy_key = f"mikuinv_{auid}_0_0"
        cached_meta = {"ainfo": {"title": "Cached Song", "author": "Miku", "mid": 1, "statistic": {}}}

        calls = 0
        gate = asyncio.Event()

        async def slow_download_url():
            nonlocal calls
            calls += 1
            await gate.wait()
            return {"cdns": ["https://upos-sz-mirrorcos.bilivideo.com/audio.m4a"]}

        track = MagicMock()
        track.get_download_url = slow_download_url

        client = app.test_client()
        with (
            patch.object(audio, "appredis", self.redis),
            patch.object(audio, "cache_minutes", return_value=30),
            patch.object(audio, "cache_get", AsyncMock(return_value=cached_meta)),
            patch.object(audio.audio, "Audio", return_value=track),
            patch.object(
                audio, "_fetch_audio_comments_safe", AsyncMock(return_value={"page": {"count": 0}, "replies": []})
            ),
            patch.object(audio, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            t1 = asyncio.create_task(client.get(f"/audio/{auid}"))
            t2 = asyncio.create_task(client.get(f"/audio/{auid}"))
            await asyncio.sleep(0.05)
            gate.set()
            r1, r2 = await asyncio.gather(t1, t2)

            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r1.headers.get("X-Cache"), "HIT")
            self.assertEqual(r2.headers.get("X-Cache"), "HIT")
            self.assertEqual(calls, 1)
            self.assertEqual(await self.redis.get(proxy_key), b"https://upos-sz-mirrorcos.bilivideo.com/audio.m4a")

            r3 = await client.get(f"/audio/{auid}")
            self.assertEqual(r3.status_code, 200)
            self.assertEqual(r3.headers.get("X-Cache"), "HIT")
            self.assertEqual(calls, 1)

    async def test_audio_list_cache_hit_refreshes_missing_or_mismatched_pair(self):
        amid = "am777"
        proxy_key = f"mikuinv_{amid}_0_0"
        song_key = f"mikuinv_{amid}_0_0_song"
        cached_meta = {
            "songs": [{"id": 200, "title": "Track 0"}],
            "ainfo": {"title": "Track 0", "author": "Miku", "mid": 1, "statistic": {}},
            "list_info": {"title": "Playlist"},
        }
        download_mock = AsyncMock(return_value={"cdns": ["https://upos-sz-mirrorcos.bilivideo.com/track200.m4a"]})
        track = MagicMock()
        track.get_download_url = download_mock

        client = app.test_client()
        with (
            patch.object(audio, "appredis", self.redis),
            patch.object(audio, "cache_minutes", return_value=30),
            patch.object(audio, "cache_get", AsyncMock(return_value=cached_meta)),
            patch.object(audio.audio, "Audio", return_value=track),
            patch.object(
                audio, "_fetch_audio_comments_safe", AsyncMock(return_value={"page": {"count": 0}, "replies": []})
            ),
            patch.object(audio, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            await self.redis.mset({proxy_key: "https://old.example/stale.m4a", song_key: "100"})
            resp = await client.get(f"/audio_list/{amid}:0")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Cache"), "HIT")
            self.assertEqual(download_mock.await_count, 1)
            self.assertEqual(
                await self.redis.mget(proxy_key, song_key),
                [b"https://upos-sz-mirrorcos.bilivideo.com/track200.m4a", b"200"],
            )

            resp2 = await client.get(f"/audio_list/{amid}:0")
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(resp2.headers.get("X-Cache"), "HIT")
            self.assertEqual(download_mock.await_count, 1)


class AudioListMalformedPayloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_audio_list_rejects_malformed_upstream_song_lists_with_404(self):
        client = app.test_client()
        for payload in (
            {"data": [{"title": "missing id"}]},
            {"data": [{"id": None, "title": "null id"}]},
            {"data": None},
            {"data": ["not-a-dict"]},
            {"data": "not-a-list"},
        ):
            with self.subTest(payload=payload):
                playlist = MagicMock()
                playlist.get_song_list = AsyncMock(return_value=payload)
                with (
                    patch.object(audio, "cache_minutes", return_value=0),
                    patch.object(audio.audio, "AudioList", return_value=playlist),
                ):
                    resp = await client.get("/audio_list/am12345")
                self.assertEqual(resp.status_code, 404)
                body = await resp.get_data(as_text=True)
                self.assertIn("Playlist empty", body)

    async def test_audio_stream_url_helpers_keep_durl_mem_coherent(self):
        from miku.dash import fetch as dash_fetch

        single_key = "mikuinv_au99111_0_0"
        playlist_key = "mikuinv_am99222_0_0"
        self.addCleanup(dash_fetch._durl_mem_delete, single_key)
        self.addCleanup(dash_fetch._durl_mem_delete, playlist_key)

        fake_track = MagicMock()
        fake_track.get_download_url = AsyncMock(
            return_value={"cdns": ["https://upos-sz-mirrorcos.bilivideo.com/a1.m4a"]}
        )
        with (
            patch.object(audio.appredis, "exists", AsyncMock(return_value=0)),
            patch.object(audio.appredis, "setex", AsyncMock(return_value=True)),
        ):
            await audio._ensure_single_audio_stream_url("au99111", 99111, audio_obj=fake_track)
        self.assertEqual(dash_fetch._durl_mem_get(single_key), "https://upos-sz-mirrorcos.bilivideo.com/a1.m4a")

        # Playlist write populates _durl_mem
        pl_track_ok = MagicMock()
        pl_track_ok.get_download_url = AsyncMock(
            return_value={"cdns": ["https://upos-sz-mirrorcos.bilivideo.com/p1.m4a"]}
        )
        with (
            patch.object(audio.appredis, "mget", AsyncMock(return_value=[None, None])),
            patch.object(audio.appredis, "eval", AsyncMock(return_value=1)),
        ):
            await audio._ensure_playlist_audio_stream_url("am99222", 0, 1001, audio_obj=pl_track_ok)
        self.assertEqual(dash_fetch._durl_mem_get(playlist_key), "https://upos-sz-mirrorcos.bilivideo.com/p1.m4a")

        # Playlist stale delete evicts _durl_mem
        pl_track_fail = MagicMock()
        pl_track_fail.get_download_url = AsyncMock(side_effect=RuntimeError("unavailable"))
        with (
            patch.object(
                audio.appredis,
                "mget",
                AsyncMock(return_value=[b"https://upos-sz-mirrorcos.bilivideo.com/p1.m4a", b"1001"]),
            ),
            patch.object(audio.appredis, "eval", AsyncMock(return_value=2)),
        ):
            await audio._ensure_playlist_audio_stream_url("am99222", 0, 1002, audio_obj=pl_track_fail)
        self.assertIsNone(dash_fetch._durl_mem_get(playlist_key))

    async def test_audio_l1_sync_on_redis_hit_eviction_on_expired_failure_and_per_entry_ttl(self):
        import time

        from miku.dash import fetch as dash_fetch

        playlist_key = "mikuinv_am99333_0_0"
        single_key = "mikuinv_au99444_0_0"
        self.addCleanup(dash_fetch._durl_mem_delete, playlist_key)
        self.addCleanup(dash_fetch._durl_mem_delete, single_key)

        # 1. Playlist Redis hit for a new song overwrites stale _durl_mem entry with remaining TTL
        dash_fetch._durl_mem_put(playlist_key, "https://upos-sz-mirrorcos.bilivideo.com/old_song_101.m4a")
        with (
            patch.object(
                audio.appredis,
                "mget",
                AsyncMock(return_value=[b"https://upos-sz-mirrorcos.bilivideo.com/new_song_202.m4a", b"202"]),
            ),
            patch.object(audio.appredis, "ttl", AsyncMock(return_value=120)),
        ):
            await audio._ensure_playlist_audio_stream_url("am99333", 0, 202)
        self.assertEqual(
            dash_fetch._durl_mem_get(playlist_key),
            "https://upos-sz-mirrorcos.bilivideo.com/new_song_202.m4a",
        )

        # 2. Expired Redis + failed upstream refresh still evicts stale _durl_mem entry
        pl_fail = MagicMock()
        pl_fail.get_download_url = AsyncMock(side_effect=RuntimeError("upstream down"))
        with patch.object(audio.appredis, "mget", AsyncMock(return_value=[None, None])):
            await audio._ensure_playlist_audio_stream_url("am99333", 0, 202, audio_obj=pl_fail)
        self.assertIsNone(dash_fetch._durl_mem_get(playlist_key))

        # 3. Single audio expired Redis + failed refresh evicts stale _durl_mem entry
        dash_fetch._durl_mem_put(single_key, "https://upos-sz-mirrorcos.bilivideo.com/stale_single.m4a")
        single_fail = MagicMock()
        single_fail.get_download_url = AsyncMock(side_effect=RuntimeError("upstream down"))
        with patch.object(audio.appredis, "get", AsyncMock(return_value=None)):
            await audio._ensure_single_audio_stream_url("au99444", 99444, stream_ttl=60, audio_obj=single_fail)
        self.assertIsNone(dash_fetch._durl_mem_get(single_key))

        # 4. Per-entry TTL in _durl_mem expires before 1800s
        base_now = time.monotonic()
        with patch.object(dash_fetch.time, "monotonic", return_value=base_now):
            dash_fetch._durl_mem_put(single_key, "https://upos-sz-mirrorcos.bilivideo.com/short.m4a", ttl=30.0)
        with patch.object(dash_fetch.time, "monotonic", return_value=base_now + 20.0):
            self.assertEqual(
                dash_fetch._durl_mem_get(single_key),
                "https://upos-sz-mirrorcos.bilivideo.com/short.m4a",
            )
        with patch.object(dash_fetch.time, "monotonic", return_value=base_now + 31.0):
            self.assertIsNone(dash_fetch._durl_mem_get(single_key))

    async def test_extract_audio_download_url_validates_cdns_and_fallback(self):
        self.assertIsNone(audio._extract_audio_download_url(None))
        self.assertIsNone(audio._extract_audio_download_url(["not-a-dict"]))
        self.assertIsNone(audio._extract_audio_download_url({"cdns": {"a": "https://a.com/1.m4a"}}))
        self.assertIsNone(audio._extract_audio_download_url({"cdns": 12345}))
        self.assertIsNone(audio._extract_audio_download_url({"cdns": "https://a.com/bare.m4a"}))
        self.assertEqual(
            audio._extract_audio_download_url({"cdns": {"a": 1}, "url": "  https://a.com/fallback.m4a  "}),
            "https://a.com/fallback.m4a",
        )
        self.assertEqual(
            audio._extract_audio_download_url({"cdns": "bare", "url": "https://a.com/fallback2.m4a"}),
            "https://a.com/fallback2.m4a",
        )
        self.assertEqual(
            audio._extract_audio_download_url({"cdns": ["", "   ", None, 42, " https://a.com/2.m4a "]}),
            "https://a.com/2.m4a",
        )
        self.assertEqual(
            audio._extract_audio_download_url({"cdns": ("", "https://a.com/tuple.m4a")}),
            "https://a.com/tuple.m4a",
        )
        self.assertIsNone(audio._extract_audio_download_url({"cdns": ["", "   "], "url": 999}))
        self.assertIsNone(audio._extract_audio_download_url({"cdns": [], "url": "   "}))

    async def test_single_audio_stream_url_and_cache_hit_handle_malformed_cdns(self):
        from miku.dash import fetch as dash_fetch

        auid = "au88776"
        proxy_key = f"mikuinv_{auid}_0_0"
        self.addCleanup(dash_fetch._durl_mem_delete, proxy_key)

        for malformed in ({"cdns": {"bad": 1}}, {"cdns": 42}, {"cdns": ["", None]}):
            with self.subTest(malformed=malformed):
                dash_fetch._durl_mem_put(proxy_key, "https://upos-sz-mirrorcos.bilivideo.com/stale.m4a")
                fake_track = MagicMock()
                fake_track.get_download_url = AsyncMock(return_value=malformed)
                with patch.object(audio.appredis, "get", AsyncMock(return_value=None)):
                    await audio._ensure_single_audio_stream_url(auid, 88776, stream_ttl=60, audio_obj=fake_track)
                self.assertIsNone(dash_fetch._durl_mem_get(proxy_key))

        cached_meta = {"ainfo": {"title": "Cached Song", "author": "Miku", "mid": 1, "statistic": {}}}
        bad_track = MagicMock()
        bad_track.get_download_url = AsyncMock(return_value={"cdns": {"bad": 1}})
        dash_fetch._durl_mem_put(proxy_key, "https://upos-sz-mirrorcos.bilivideo.com/stale2.m4a")
        client = app.test_client()
        with (
            patch.object(audio.appredis, "get", AsyncMock(return_value=None)),
            patch.object(audio, "cache_minutes", return_value=30),
            patch.object(audio, "cache_get", AsyncMock(return_value=cached_meta)),
            patch.object(audio.audio, "Audio", return_value=bad_track),
            patch.object(
                audio, "_fetch_audio_comments_safe", AsyncMock(return_value={"page": {"count": 0}, "replies": []})
            ),
            patch.object(audio, "render_template_with_theme", AsyncMock(return_value="ok")),
        ):
            resp = await client.get(f"/audio/{auid}")
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(dash_fetch._durl_mem_get(proxy_key))
