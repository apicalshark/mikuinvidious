# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest

from miku.media.danmaku import parse_danmaku


class TestDanmakuParser(unittest.TestCase):
    def setUp(self):
        self.sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
<i>
    <chatserver>chat.bilibili.com</chatserver>
    <chatid>123456</chatid>
    <d p="12.34,1,25,16777215,1600000000,0,abcd,12345">Standard RTL</d>
    <d p="5.67,4,18,0,1600000000,0,abcd,12346">Bottom Black</d>
    <d p="8.90,5,25,16711680,1600000000,0,abcd,12347">Top Red</d>
    <d p="15.00,6,25,65280,1600000000,0,abcd,12348">LTR Green</d>
    <d p="20.50,7,25,255,1600000000,0,abcd,12349">Special Mode 7</d>
    <d p="25.50,8,25,16776960,1600000000,0,abcd,12350">Special Mode 8</d>
    <d p="30.00,2,25,16777215,1600000000,0,abcd,12351">Invalid Mode 2</d>
    <d p="35.00,1,25,16777215,1600000000,0,abcd,12352">&lt;tag&gt; &amp; &quot;quote&quot;</d>
</i>"""

    def test_parse_danmaku_modes_styles_and_entities(self):
        dark_shadow = "-1px -1px #000, -1px 1px #000, 1px -1px #000, 1px 1px #000"
        light_shadow = "-1px -1px #fff, -1px 1px #fff, 1px -1px #fff, 1px 1px #fff"

        def expected_style(size: int, color: str) -> dict:
            is_black = color == "#000000"
            return {
                "fontSize": f"{size}px",
                "color": color,
                "textShadow": light_shadow if is_black else dark_shadow,
                "font": f"{size}px sans-serif",
                "whiteSpace": "pre",
                "fillStyle": color,
                "strokeStyle": "#fff" if is_black else "#000",
                "lineWidth": 2.0,
            }

        expected = [
            {"text": "Standard RTL", "mode": "rtl", "time": 12.34, "style": expected_style(25, "#ffffff")},
            {"text": "Bottom Black", "mode": "bottom", "time": 5.67, "style": expected_style(18, "#000000")},
            {"text": "Top Red", "mode": "top", "time": 8.90, "style": expected_style(25, "#ff0000")},
            {"text": "LTR Green", "mode": "ltr", "time": 15.00, "style": expected_style(25, "#00ff00")},
            {"text": "Special Mode 7", "mode": "rtl", "time": 20.50, "style": expected_style(25, "#0000ff")},
            {"text": "Special Mode 8", "mode": "rtl", "time": 25.50, "style": expected_style(25, "#ffff00")},
            {"text": '<tag> & "quote"', "mode": "rtl", "time": 35.00, "style": expected_style(25, "#ffffff")},
        ]
        actual = parse_danmaku(self.sample_xml)

        self.assertEqual(len(actual), len(expected))
        for exp, act in zip(expected, actual, strict=True):
            self.assertEqual(act["text"], exp["text"])
            self.assertEqual(act["mode"], exp["mode"])
            self.assertAlmostEqual(act["time"], exp["time"], places=2)
            self.assertEqual(act["style"], exp["style"])

    def test_parse_danmaku_black_color_styling(self):
        xml = '<d p="1.0,4,20,0,1600000000">Black Text</d>'
        items = parse_danmaku(xml)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["style"]["color"], "#000000")
        self.assertEqual(items[0]["style"]["strokeStyle"], "#fff")
        self.assertIn("-1px -1px #fff", items[0]["style"]["textShadow"])

    def test_parse_danmaku_malformed_truncated_xml(self):
        truncated_xml = """<i>
            <d p="1.0,1,25,16777215,1600000000">Valid Danmaku 1</d>
            <d p="2.0,1,25,16777215,1600000000">Valid Danmaku 2</d>
            <d p="3.0,1,25,16777215,1600000000">Truncated Danm
        """
        # Should not raise exception, must recover valid items
        items = parse_danmaku(truncated_xml)
        self.assertGreaterEqual(len(items), 2)
        self.assertEqual(items[0]["text"], "Valid Danmaku 1")
        self.assertEqual(items[1]["text"], "Valid Danmaku 2")

    def test_parse_danmaku_empty_and_invalid(self):
        self.assertEqual(parse_danmaku(""), [])
        self.assertEqual(parse_danmaku(None), [])
        self.assertEqual(parse_danmaku("not xml at all"), [])

    def test_parse_danmaku_mode_7_json_array(self):
        xml = '<d p="55.70,7,25,16777214,1732762088,1,fa754e03,1725292457115742464,10">[0.95,0.2,&quot;1-1&quot;,1.8,&quot;求\\n你\\n了&quot;,0,0,0.95,0.2,500,0,0,&quot;FangSong&quot;,0]</d>'
        items = parse_danmaku(xml)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["text"], "求\n你\n了")
        self.assertEqual(items[0]["mode"], "rtl")

    def test_parse_danmaku_reuses_style_dict_for_repeated_size_and_color(self):
        xml = '<i><d p="1.0,1,25,16777215">First</d><d p="2.0,5,25,16777215">Second</d><d p="3.0,4,18,0">Third</d></i>'
        items = parse_danmaku(xml)
        self.assertEqual(len(items), 3)
        self.assertIs(items[0]["style"], items[1]["style"])
        self.assertIsNot(items[0]["style"], items[2]["style"])

    def test_parse_danmaku_skips_malformed_timestamps_without_dropping_valid_entries(self):
        xml = """<i>
            <d p="1.25,1,25,16777215">Before Bad</d>
            <d p="not-a-float,1,25,16777215">Bad Timestamp</d>
            <d p=",1,25,16777215">Empty Timestamp</d>
            <d p="NaN,1,25,16777215">NaN Timestamp</d>
            <d p="inf,1,25,16777215">Inf Timestamp</d>
            <d p="4.50,4,25,16777215">After Bad</d>
        </i>"""
        items = parse_danmaku(xml)
        self.assertEqual([item["text"] for item in items], ["Before Bad", "After Bad"])
        self.assertAlmostEqual(items[0]["time"], 1.25)
        self.assertAlmostEqual(items[1]["time"], 4.50)


class TestDanmakuEndpointCaching(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from miku.app import app

        self.client = app.test_client()

    async def test_danmaku_res_caches_xml_in_redis_and_skips_second_upstream_fetch(self):
        from unittest.mock import AsyncMock, patch

        import miku.media.res as res

        store = {}
        ttls = {}

        async def fake_get(k):
            return store.get(k)

        async def fake_setex(k, ttl, val):
            store[k] = val
            ttls[k] = ttl

        xml_payload = '<i><d p="1.5,1,25,16777215,1600000000">Cached Danmaku</d></i>'
        mock_get_xml = AsyncMock(return_value=xml_payload)

        from miku.core.url_signing import sign_danmaku_url

        with (
            patch.object(res.appredis, "get", side_effect=fake_get),
            patch.object(res.appredis, "setex", side_effect=fake_setex),
            patch("miku.api.video.Video.get_danmaku_xml", mock_get_xml),
        ):
            dm_url = sign_danmaku_url("BV1xx411c7mD", 0)
            r1 = await self.client.get(dm_url)
            self.assertEqual(r1.status_code, 200)
            data1 = await r1.get_json()
            self.assertEqual(len(data1), 1)
            self.assertEqual(data1[0]["text"], "Cached Danmaku")
            self.assertEqual(mock_get_xml.await_count, 1)
            cached_payload = store.get("miku_danmaku_json_BV1xx411c7mD_0")
            self.assertIsNotNone(cached_payload)
            self.assertEqual(ttls.get("miku_danmaku_json_BV1xx411c7mD_0"), res.DANMAKU_CACHE_TTL)
            import pydantic_core

            self.assertEqual(pydantic_core.from_json(cached_payload), data1)

            r2 = await self.client.get(dm_url)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.mimetype, "application/json")
            data2 = await r2.get_json()
            self.assertEqual(data2, data1)
            self.assertEqual(mock_get_xml.await_count, 1)

    async def test_danmaku_default_cache_hit_skips_parse_and_jsonify(self):
        from unittest.mock import AsyncMock, MagicMock, patch

        import miku.media.res as res
        import pydantic_core
        from miku.core.url_signing import sign_danmaku_url

        expected = parse_danmaku('<i><d p="1.5,1,25,16777215,1600000000">Hit</d></i>')
        raw_bytes = pydantic_core.to_json(expected)
        raw_str = raw_bytes.decode("utf-8")

        for cached_val in (raw_str, raw_bytes):
            with self.subTest(cached_type=type(cached_val).__name__):
                res._danmaku_neg_cache.clear()
                mock_parse = MagicMock(side_effect=AssertionError("parse_danmaku must not run on cache hit"))
                mock_jsonify = MagicMock(side_effect=AssertionError("jsonify must not run on cache hit"))
                with (
                    patch.object(res.appredis, "get", AsyncMock(return_value=cached_val)),
                    patch.object(res, "parse_danmaku", mock_parse),
                    patch.object(res, "jsonify", mock_jsonify),
                ):
                    r = await self.client.get(sign_danmaku_url("BV1xx411c7mD", 0))
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.mimetype, "application/json")
                self.assertEqual(await r.get_json(), expected)
                mock_parse.assert_not_called()
                mock_jsonify.assert_not_called()

    async def test_danmaku_localized_cache_hit_skips_from_json_and_jsonify(self):
        from unittest.mock import AsyncMock, MagicMock, patch

        import miku.app
        import miku.media.res as res
        import pydantic_core
        from miku.core.url_signing import sign_danmaku_url

        expected = parse_danmaku('<i><d p="1.5,1,25,16777215,1600000000">Localized Hit</d></i>')
        raw_bytes = pydantic_core.to_json(expected)
        raw_str = raw_bytes.decode("utf-8")

        for cached_val in (raw_str, raw_bytes):
            with self.subTest(cached_type=type(cached_val).__name__):
                res._danmaku_neg_cache.clear()
                mock_from_json = MagicMock(side_effect=AssertionError("from_json must not run on cache hit"))
                mock_jsonify = MagicMock(side_effect=AssertionError("jsonify must not run on cache hit"))
                with (
                    patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
                    patch.object(res.appredis, "mget", AsyncMock(return_value=[cached_val, None])),
                    patch.object(res.pydantic_core, "from_json", mock_from_json),
                    patch.object(res, "jsonify", mock_jsonify),
                ):
                    r = await self.client.get(
                        sign_danmaku_url("BV1xx411c7mD", 0),
                        headers={"Cookie": "bili_locale=en"},
                    )
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.mimetype, "application/json")
                self.assertEqual(await r.get_json(), expected)
                mock_from_json.assert_not_called()
                mock_jsonify.assert_not_called()

    async def test_danmaku_concurrent_multi_locale_xml_fallback_coalesces_on_default_singleflight(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        import miku.app
        import miku.core.rate_limit as rate_limit
        import miku.media.res as res
        from miku.core.url_signing import sign_danmaku_url

        xml_payload = '<i><d p="1.5,1,25,16777215">Shared XML</d></i>'
        xml_started = asyncio.Event()
        xml_release = asyncio.Event()
        xml_calls = 0

        class SlowXmlVideo:
            _danmaku_pb_incomplete = False

            async def get_danmaku_pb(self, page_index=None, cid=None, *, bili_locale=None):
                return []

            async def get_danmaku_xml(self, page_index=None):
                nonlocal xml_calls
                xml_calls += 1
                xml_started.set()
                await xml_release.wait()
                return xml_payload

        setex_mock = AsyncMock()
        mget_mock = AsyncMock(return_value=[None, None])
        res._danmaku_neg_cache.clear()
        dm_url = sign_danmaku_url("BV1xx411c7mD", 0)
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
            patch.object(res, "make_video", side_effect=lambda *_a, **_kw: SlowXmlVideo()),
            patch.object(res.appredis, "mget", mget_mock),
            patch.object(res.appredis, "setex", setex_mock),
        ):
            t1 = asyncio.create_task(self.client.get(dm_url, headers={"Cookie": "bili_locale=en"}))
            t2 = asyncio.create_task(self.client.get(dm_url, headers={"Cookie": "bili_locale=ja"}))
            await asyncio.wait_for(xml_started.wait(), timeout=2.0)
            await asyncio.sleep(0.02)
            xml_release.set()
            r1, r2 = await asyncio.gather(t1, t2)

        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual((await r1.get_json())[0]["text"], "Shared XML")
        self.assertEqual((await r2.get_json())[0]["text"], "Shared XML")
        self.assertEqual(xml_calls, 1)
        self.assertEqual(mget_mock.await_count, 2)
        written_keys = {call.args[0] for call in setex_mock.await_args_list}
        self.assertIn("miku_danmaku_json_BV1xx411c7mD_0", written_keys)
        self.assertIn("miku_danmaku_json_BV1xx411c7mD_0_en", written_keys)
        self.assertIn("miku_danmaku_json_BV1xx411c7mD_0_ja", written_keys)

    async def test_danmaku_locale_falls_back_to_get_when_redis_lacks_mget(self):
        from unittest.mock import patch

        import miku.app
        import miku.media.res as res
        from miku.core.url_signing import sign_danmaku_url

        cached_pb = '[{"text":"No MGET","mode":"rtl","time":1.0,"style":{}}]'

        class GetOnlyRedis:
            def __init__(self):
                self.keys = []

            async def get(self, key):
                self.keys.append(key)
                return cached_pb if key.endswith("_en") else None

        fake_redis = GetOnlyRedis()
        res._danmaku_neg_cache.clear()
        with (
            patch.dict(miku.app.appconf["bili"], {"locale_enabled": True, "default_locale": ""}),
            patch.object(res, "appredis", fake_redis),
        ):
            r = await self.client.get(sign_danmaku_url("BV1xx411c7mD", 0), headers={"Cookie": "bili_locale=en"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual((await r.get_json())[0]["text"], "No MGET")
        self.assertEqual(
            fake_redis.keys,
            ["miku_danmaku_json_BV1xx411c7mD_0_en", "miku_danmaku_json_BV1xx411c7mD_0"],
        )

    async def test_danmaku_malformed_redis_values_fall_through_to_upstream(self):
        from unittest.mock import AsyncMock, patch

        import miku.media.res as res
        from miku.core.url_signing import sign_danmaku_url

        fresh_xml = '<i><d p="2.0,1,25,16777215,1600000000">Fresh</d></i>'
        for bad_val in (
            "",
            b"",
            "[",
            b"[",
            '{"not": "array"}',
            b'{"not": "array"}',
            "<!DOCTYPE html><html>blocked</html>",
            b"<html>blocked</html>",
            '<i><d p="1.0,1,25,16777215">legacy xml</d></i>',
        ):
            with self.subTest(bad_val=bad_val):
                res._danmaku_neg_cache.clear()
                mock_get_xml = AsyncMock(return_value=fresh_xml)
                with (
                    patch.object(res.appredis, "get", AsyncMock(return_value=bad_val)),
                    patch.object(res.appredis, "setex", AsyncMock()),
                    patch("miku.api.video.Video.get_danmaku_xml", mock_get_xml),
                ):
                    r = await self.client.get(sign_danmaku_url("BV1xx411c7mD", 0))
                self.assertEqual(r.status_code, 200)
                data = await r.get_json()
                self.assertEqual(len(data), 1)
                self.assertEqual(data[0]["text"], "Fresh")
                mock_get_xml.assert_awaited_once()

    async def test_danmaku_res_does_not_cache_html_block_page(self):
        from unittest.mock import AsyncMock, patch

        import miku.media.res as res
        from miku.core.url_signing import sign_danmaku_url

        mock_setex = AsyncMock()
        mock_get_xml = AsyncMock(return_value="<!DOCTYPE html><html><body>412 Precondition Failed</body></html>")

        with (
            patch.object(res.appredis, "get", new=AsyncMock(return_value=None)),
            patch.object(res.appredis, "setex", mock_setex),
            patch("miku.api.video.Video.get_danmaku_xml", mock_get_xml),
        ):
            r = await self.client.get(sign_danmaku_url("BV1xx411c7mD", 0))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(await r.get_json(), [])
            mock_setex.assert_not_awaited()

    async def test_danmaku_res_rejects_invalid_vid_without_touching_upstream(self):
        from unittest.mock import AsyncMock, MagicMock, patch

        import miku.media.res as res
        from miku.core.url_signing import sign_danmaku_url

        mock_get = AsyncMock()
        mock_video_cls = MagicMock()

        with (
            patch.object(res.appredis, "get", mock_get),
            patch("miku.api.video.Video", mock_video_cls),
        ):
            r = await self.client.get(sign_danmaku_url("invalid_vid_123", 0))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(await r.get_json(), [])
            mock_get.assert_not_awaited()
            mock_video_cls.assert_not_called()

            r_neg = await self.client.get(sign_danmaku_url("BV1xx411c7mD", -1))
            self.assertEqual(r_neg.status_code, 200)
            self.assertEqual(await r_neg.get_json(), [])
            mock_get.assert_not_awaited()
            mock_video_cls.assert_not_called()

    async def test_danmaku_xml_cold_miss_parses_off_event_loop(self):
        import threading
        from unittest.mock import AsyncMock, patch

        import miku.media.res as res
        from miku.core.url_signing import sign_danmaku_url

        loop_tid = threading.get_ident()
        parse_tids: list[int] = []
        json_tids: list[int] = []
        orig_parse = res.parse_danmaku
        orig_to_json = res.pydantic_core.to_json

        def record_parse(xml_text):
            parse_tids.append(threading.get_ident())
            return orig_parse(xml_text)

        def record_to_json(obj):
            json_tids.append(threading.get_ident())
            return orig_to_json(obj)

        xml_payload = '<i><d p="1.5,1,25,16777215,1600000000">Off Loop XML</d></i>'
        res._danmaku_neg_cache.clear()
        with (
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "setex", AsyncMock()),
            patch("miku.api.video.Video.get_danmaku_xml", AsyncMock(return_value=xml_payload)),
            patch.object(res, "parse_danmaku", side_effect=record_parse),
            patch.object(res.pydantic_core, "to_json", side_effect=record_to_json),
        ):
            r = await self.client.get(sign_danmaku_url("BV1xx411c7mD", 0))

        self.assertEqual(r.status_code, 200)
        data = await r.get_json()
        self.assertEqual(data[0]["text"], "Off Loop XML")
        self.assertEqual(len(parse_tids), 1)
        self.assertEqual(len(json_tids), 1)
        self.assertNotEqual(parse_tids[0], loop_tid)
        self.assertEqual(json_tids[0], parse_tids[0])

    async def test_danmaku_cold_misses_respect_parse_concurrency_bound(self):
        import asyncio
        import threading
        import time
        from unittest.mock import AsyncMock, patch

        import miku.media.res as res
        from miku.core.url_signing import sign_danmaku_url

        orig_parse = res.parse_danmaku
        lock = threading.Lock()
        in_flight = 0
        max_in_flight = 0

        def slow_parse(xml_text):
            nonlocal in_flight, max_in_flight
            with lock:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
            try:
                time.sleep(0.03)
                return orig_parse(xml_text)
            finally:
                with lock:
                    in_flight -= 1

        xml_payload = '<i><d p="1.5,1,25,16777215,1600000000">Bounded</d></i>'
        vids = [f"BV1xx411c7m{c}" for c in "ABCDEF"]
        res._danmaku_neg_cache.clear()
        with (
            patch.object(res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(res.appredis, "setex", AsyncMock()),
            patch("miku.api.video.Video.get_danmaku_xml", AsyncMock(return_value=xml_payload)),
            patch.object(res, "parse_danmaku", side_effect=slow_parse),
        ):
            responses = await asyncio.gather(*(self.client.get(sign_danmaku_url(vid, 0)) for vid in vids))

        for resp in responses:
            self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(max_in_flight, 1)
        self.assertLessEqual(max_in_flight, res._DANMAKU_PARSE_CONCURRENCY)

    def test_danmaku_masks_negative_and_overflow_colors_to_24bit_hex(self):
        from miku.media.danmaku import _danmaku_style, parse_danmaku_pb

        def encode_varint(val: int) -> bytes:
            out = bytearray()
            while True:
                b = val & 0x7F
                val >>= 7
                if val:
                    out.append(b | 0x80)
                else:
                    out.append(b)
                    return bytes(out)

        def encode_elem(color_val: int, text: str) -> bytes:
            body = bytearray()
            body += encode_varint((2 << 3) | 0) + encode_varint(1500)
            body += encode_varint((3 << 3) | 0) + encode_varint(1)
            body += encode_varint((4 << 3) | 0) + encode_varint(25)
            body += encode_varint((5 << 3) | 0) + encode_varint(color_val)
            raw_text = text.encode("utf-8")
            body += encode_varint((7 << 3) | 2) + encode_varint(len(raw_text)) + raw_text
            return encode_varint((1 << 3) | 2) + encode_varint(len(body)) + bytes(body)

        cases = [
            (-1, "#ffffff", "#000"),
            (0, "#000000", "#fff"),
            (0xFFFFFF, "#ffffff", "#000"),
            (0x1000000, "#000000", "#fff"),
            (0xFFFFFFFF, "#ffffff", "#000"),
        ]
        for raw_color, expected_hex, expected_stroke in cases:
            with self.subTest(raw_color=raw_color):
                style = _danmaku_style(25, raw_color)
                self.assertEqual(style["color"], expected_hex)
                self.assertEqual(style["fillStyle"], expected_hex)
                self.assertEqual(style["strokeStyle"], expected_stroke)

                xml_entries = parse_danmaku(f'<i><d p="1.5,1,25,{raw_color}">c</d></i>')
                self.assertEqual(len(xml_entries), 1)
                self.assertEqual(xml_entries[0]["style"]["color"], expected_hex)
                self.assertEqual(xml_entries[0]["style"]["strokeStyle"], expected_stroke)

                if raw_color >= 0:
                    pb_entries = parse_danmaku_pb(encode_elem(raw_color, "pb"))
                    self.assertEqual(len(pb_entries), 1)
                    self.assertEqual(pb_entries[0]["style"]["color"], expected_hex)
                    self.assertEqual(pb_entries[0]["style"]["strokeStyle"], expected_stroke)


if __name__ == "__main__":
    unittest.main()
