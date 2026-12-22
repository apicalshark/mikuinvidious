# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for Atom 1.0 channel feeds and local subscriptions UI/routes."""

import asyncio
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import miku.app
import miku.core.rate_limit as rate_limit
import miku.ui.filters as filters  # noqa: F401
import miku.views.space as views_space
from miku.state import app, render_template_with_theme

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates" / "themes" / "modern"


class SpaceAtomFeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_atom_feed_returns_valid_escaped_xml_and_headers(self):
        uinfo = {
            "mid": 177291194,
            "name": "DECO*27 & Friends <Official>",
            "sign": "Music & PVs\x00\x07",
            "face": "https://i0.hdslb.com/face.jpg",
        }
        uvids = {
            "list": {
                "vlist": [
                    {
                        "bvid": "BV1xx411c7mD",
                        "title": 'Rabbit Hole <MV> & "Mix"',
                        "description": "Official video\x0b description",
                        "pic": "https://i0.hdslb.com/thumb.jpg",
                        "created": 1700000000,
                        "duration": "03:24",
                        "play": 1200000,
                        "author": "DECO*27",
                    }
                ]
            },
            "page": {"count": 1, "pn": 1, "ps": 30},
        }
        stored_cache = {}

        async def fake_cache_get(key, max_age):
            return stored_cache.get(key)

        async def fake_cache_set(key, value, ttl):
            stored_cache[key] = value

        fake_user = MagicMock()
        fake_user._degraded = False
        fake_user._videos_load_failed = False
        fake_user.get_user_info = AsyncMock(return_value=uinfo)
        fake_user.get_videos = AsyncMock(return_value=uvids)

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_space, "cache_minutes", return_value=5),
            patch.object(views_space, "cache_get", side_effect=fake_cache_get),
            patch.object(views_space, "cache_set", side_effect=fake_cache_set),
            patch.object(views_space.user, "User", return_value=fake_user),
        ):
            async with app.test_request_context("/space/177291194/atom"):
                resp1 = await views_space.space_atom_feed("177291194")
            body1 = await resp1.get_data()

            async with app.test_request_context("/space/177291194/atom"):
                resp2 = await views_space.space_atom_feed("177291194")

        self.assertEqual(resp1.status_code, 200)
        self.assertIn("application/atom+xml", resp1.content_type)
        self.assertEqual(resp1.headers.get("X-Cache"), "MISS")
        self.assertIsNone(resp1.headers.get("X-Degraded"))
        self.assertEqual(resp2.headers.get("X-Cache"), "HIT")
        self.assertEqual(fake_user.get_user_info.await_count, 1)
        self.assertEqual(fake_user.get_videos.await_count, 1)

        root = ET.fromstring(body1)
        self.assertEqual(root.tag, "{http://www.w3.org/2005/Atom}feed")
        self.assertEqual(root.findtext("atom:title", namespaces=ATOM_NS), "DECO*27 & Friends <Official>")
        self.assertEqual(root.findtext("atom:subtitle", namespaces=ATOM_NS), "Music & PVs")
        self.assertEqual(root.findtext("atom:icon", namespaces=ATOM_NS), "https://i0.hdslb.com/face.jpg")
        entries = root.findall("atom:entry", namespaces=ATOM_NS)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry.findtext("atom:title", namespaces=ATOM_NS), 'Rabbit Hole <MV> & "Mix"')
        self.assertIn("/video/BV1xx411c7mD", entry.findtext("atom:id", namespaces=ATOM_NS))
        self.assertEqual(entry.findtext("atom:summary", namespaces=ATOM_NS), "Official video description")

    async def test_atom_feed_rejects_invalid_mid(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}):
            async with app.test_request_context("/space/notanumber/atom"):
                resp = await views_space.space_atom_feed("notanumber")
        self.assertEqual(resp.status_code, 404)

    async def test_atom_feed_sets_degraded_header_when_throttled(self):
        uinfo = {"mid": 12345, "name": "Creator", "sign": "", "face": ""}
        uvids = {"list": {"vlist": []}, "page": {"count": 0, "pn": 1, "ps": 30}}

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_space, "cache_minutes", return_value=5),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(
                views_space,
                "_load_space_page1_shared",
                AsyncMock(return_value=(uinfo, uvids, True, False)),
            ),
        ):
            async with app.test_request_context("/space/12345/atom"):
                resp = await views_space.space_atom_feed("12345")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Degraded"), "risk-control")
        self.assertEqual(resp.headers.get("X-Cache"), "MISS")

    async def test_atom_feed_serves_stale_cache_on_upstream_error(self):
        stale_data = {
            "uinfo": {"mid": 12345, "name": "StaleCreator", "sign": "", "face": ""},
            "uvids": {
                "list": {"vlist": [{"bvid": "BV1stale00001", "title": "Cached Video", "created": 1700000000}]},
                "page": {"count": 1, "pn": 1, "ps": 30},
            },
        }
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_space, "cache_minutes", return_value=5),
            patch.object(views_space, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_space, "cache_get_stale", AsyncMock(return_value=(stale_data, True))),
            patch.object(
                views_space,
                "_load_space_page1_shared",
                AsyncMock(side_effect=RuntimeError("412 blocked")),
            ),
        ):
            async with app.test_request_context("/space/12345/atom"):
                resp = await views_space.space_atom_feed("12345")
            body = await resp.get_data()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Cache"), "STALE")
        self.assertEqual(resp.headers.get("X-Degraded"), "risk-control")
        root = ET.fromstring(body)
        self.assertEqual(root.findtext("atom:title", namespaces=ATOM_NS), "StaleCreator")

    async def test_space_html_json_and_atom_share_singleflight_and_cache(self):
        started = asyncio.Event()
        release = asyncio.Event()
        fetch_calls = 0

        async def slow_uinfo():
            nonlocal fetch_calls
            fetch_calls += 1
            started.set()
            await release.wait()
            return {"mid": 55555, "name": "SharedCreator", "sign": "Bio", "face": "https://i0.hdslb.com/a.jpg"}

        uvids = {
            "list": {
                "vlist": [
                    {
                        "bvid": "BV1shared0001",
                        "title": "Shared Video",
                        "pic": "https://i0.hdslb.com/v.jpg",
                        "created": 1700000000,
                        "duration": "02:30",
                        "play": 4200,
                    }
                ]
            },
            "page": {"count": 1, "pn": 1, "ps": 30},
        }
        fake_user = MagicMock()
        fake_user._degraded = False
        fake_user._videos_load_failed = False
        fake_user.get_user_info = AsyncMock(side_effect=slow_uinfo)
        fake_user.get_videos = AsyncMock(return_value=uvids)

        stored_cache = {}

        async def fake_cache_get(key, max_age):
            return stored_cache.get(key)

        async def fake_cache_set(key, value, ttl):
            stored_cache[key] = value

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(views_space, "cache_minutes", return_value=5),
            patch.object(views_space, "cache_get", side_effect=fake_cache_get),
            patch.object(views_space, "cache_set", side_effect=fake_cache_set),
            patch.object(views_space.user, "User", return_value=fake_user),
            patch.object(views_space, "render_template_with_theme", AsyncMock(return_value="<html>space</html>")),
        ):

            async def hit_html():
                async with app.test_request_context("/space/55555"):
                    return await views_space.space_view("55555")

            async def hit_json():
                async with app.test_request_context("/space/55555/json"):
                    return await views_space.space_json_feed("55555")

            async def hit_atom():
                async with app.test_request_context("/space/55555/atom"):
                    return await views_space.space_atom_feed("55555")

            tasks = [asyncio.create_task(hit_html()), asyncio.create_task(hit_json()), asyncio.create_task(hit_atom())]
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.sleep(0.05)
            release.set()
            r_html, r_json, r_atom = await asyncio.gather(*tasks)

        self.assertEqual(fetch_calls, 1)
        self.assertEqual(r_html.status_code, 200)
        self.assertEqual(r_json.status_code, 200)
        self.assertEqual(r_atom.status_code, 200)
        self.assertIn("space:data:55555", stored_cache)
        json_payload = await r_json.get_json()
        self.assertEqual(json_payload["_mid"], "55555")
        self.assertTrue(json_payload["_favicon_proxy"].startswith("/proxy/pic/"))
        self.assertTrue(json_payload["items"][0]["_pic_proxy"].startswith("/proxy/pic/"))
        self.assertEqual(json_payload["items"][0]["_duration"], "02:30")
        self.assertEqual(json_payload["items"][0]["_views"], 4200)


class SubscriptionsViewsAndTemplatesTests(unittest.IsolatedAsyncioTestCase):
    async def test_subscriptions_route_renders_200(self):
        client = miku.app.app.test_client()
        with patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}):
            resp = await client.get("/subscriptions")
        self.assertEqual(resp.status_code, 200)
        html = await resp.get_data(as_text=True)
        self.assertIn('id="subscriptions-page"', html)
        self.assertIn("data-sub-export-opml", html)
        self.assertIn("data-sub-export-json", html)
        self.assertIn("data-sub-import-trigger", html)
        self.assertIn('id="subs-degraded-banner"', html)
        self.assertIn('id="subs-video-grid"', html)

    async def test_space_template_has_atom_discovery_and_subscribe_button(self):
        uinfo = {"mid": 177291194, "name": "DECO*27", "sign": "Bio", "face": "https://i0.hdslb.com/f.jpg"}
        uvids = {"list": {"vlist": []}, "page": {"count": 0, "pn": 1, "ps": 28}}
        async with app.test_request_context("/space/177291194"):
            html = await render_template_with_theme(
                "space.html", uinfo=uinfo, uvids=uvids, degraded=False, load_failed=False
            )
        self.assertIn('type="application/atom+xml"', html)
        self.assertIn('type="application/feed+json"', html)
        self.assertIn("/space/177291194/atom", html)
        self.assertIn("/space/177291194/json", html)
        self.assertIn("data-subscribe-btn", html)
        self.assertIn('data-mid="177291194"', html)

    def test_video_base_and_pref_templates_include_subscription_controls(self):
        base_html = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        self.assertEqual(base_html.count('href="/subscriptions"'), 2)
        self.assertIn("/static/themes/modern/js/subscriptions.js", base_html)

        video_html = (TEMPLATES / "video.html").read_text(encoding="utf-8")
        self.assertIn('type="application/atom+xml"', video_html)
        self.assertIn("data-subscribe-btn", video_html)
        self.assertIn("/space/{{ vinfo['owner']['mid'] }}/atom", video_html)

        pref_html = (TEMPLATES / "pref.html").read_text(encoding="utf-8")
        self.assertIn("data-sub-export-opml", pref_html)
        self.assertIn("data-sub-export-json", pref_html)
        self.assertIn("data-sub-import-trigger", pref_html)


if __name__ == "__main__":
    unittest.main()
