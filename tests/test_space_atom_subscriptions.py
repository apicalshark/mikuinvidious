# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for JSON channel feeds and local subscriptions UI/routes."""

import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import miku.app
import miku.core.rate_limit as rate_limit
import miku.ui.filters as filters  # noqa: F401
import miku.views.space as views_space
from miku.state import app, render_template_with_theme
from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates" / "themes" / "modern"
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
SUBSCRIPTIONS_JS = ROOT / "static" / "themes" / "modern" / "js" / "subscriptions.js"


class SpaceJsonFeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_json_feed_returns_valid_payload_and_headers(self):
        uinfo = {
            "mid": 177291194,
            "name": "DECO*27 & Friends <Official>",
            "sign": "Music & PVs",
            "face": "https://i0.hdslb.com/face.jpg",
        }
        uvids = {
            "list": {
                "vlist": [
                    {
                        "bvid": "BV1xx411c7mD",
                        "title": 'Rabbit Hole <MV> & "Mix"',
                        "description": "Official video description",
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
            async with app.test_request_context("/space/177291194/json"):
                resp1 = await views_space.space_json_feed("177291194")
            payload1 = await resp1.get_json()

            async with app.test_request_context("/space/177291194/json"):
                resp2 = await views_space.space_json_feed("177291194")

        self.assertEqual(resp1.status_code, 200)
        self.assertIn("application/feed+json", resp1.content_type)
        self.assertEqual(resp1.headers.get("X-Cache"), "MISS")
        self.assertIsNone(resp1.headers.get("X-Degraded"))
        self.assertEqual(resp2.headers.get("X-Cache"), "HIT")
        self.assertEqual(fake_user.get_user_info.await_count, 1)
        self.assertEqual(fake_user.get_videos.await_count, 1)
        self.assertEqual(payload1["title"], "DECO*27 & Friends <Official>")
        self.assertEqual(payload1["items"][0]["title"], 'Rabbit Hole <MV> & "Mix"')

    async def test_json_feed_rejects_invalid_mid(self):
        with patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}):
            async with app.test_request_context("/space/notanumber/json"):
                resp = await views_space.space_json_feed("notanumber")
        self.assertEqual(resp.status_code, 404)

    async def test_space_json_feed_normalizes_duration_fields(self):
        uinfo = {"mid": 12345, "name": "FeedCreator", "sign": "bio"}
        uvids = {
            "list": {
                "vlist": [
                    {"bvid": "BV1aa411c7m1", "title": "Primary", "length": "05:23", "play": 10, "created": 100},
                    {"bvid": "BV1aa411c7m2", "title": "Cursor", "duration": 323, "play": 20, "created": 200},
                    {"bvid": "BV1aa411c7m3", "title": "Long", "duration": 3661, "play": 30, "created": 300},
                    {"bvid": "BV1aa411c7m4", "title": "Missing", "duration": 0, "play": 40, "created": 400},
                ]
            },
            "page": {"count": 4, "pn": 1, "ps": 28},
        }
        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(
                views_space,
                "_fetch_space_feed_data",
                AsyncMock(return_value=(uinfo, uvids, 60, True, False, False)),
            ),
        ):
            async with app.test_request_context("/space/12345/json"):
                resp = await views_space.space_json_feed("12345")

        self.assertEqual(resp.status_code, 200)
        data = await resp.get_json()
        durations = [item["_duration"] for item in data["items"]]
        self.assertEqual(durations, ["05:23", "05:23", "1:01:01", ""])

    async def test_json_feed_sets_degraded_header_when_throttled(self):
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
            async with app.test_request_context("/space/12345/json"):
                resp = await views_space.space_json_feed("12345")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Degraded"), "risk-control")
        self.assertEqual(resp.headers.get("X-Cache"), "MISS")

    async def test_json_feed_serves_stale_cache_on_upstream_error(self):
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
            async with app.test_request_context("/space/12345/json"):
                resp = await views_space.space_json_feed("12345")
            payload = await resp.get_json()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Cache"), "STALE")
        self.assertEqual(resp.headers.get("X-Degraded"), "risk-control")
        self.assertEqual(payload["title"], "StaleCreator")

    async def test_space_html_and_json_share_singleflight_and_cache(self):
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

            tasks = [asyncio.create_task(hit_html()), asyncio.create_task(hit_json())]
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.sleep(0.05)
            release.set()
            r_html, r_json = await asyncio.gather(*tasks)

        self.assertEqual(fetch_calls, 1)
        self.assertEqual(r_html.status_code, 200)
        self.assertEqual(r_json.status_code, 200)
        self.assertIn("space:data:55555", stored_cache)
        json_payload = await r_json.get_json()
        self.assertEqual(json_payload["_mid"], "55555")
        self.assertNotIn("favicon", json_payload)
        self.assertNotIn("_favicon_proxy", json_payload)
        self.assertNotIn("image", json_payload["items"][0])
        self.assertNotIn("_pic_proxy", json_payload["items"][0])
        self.assertNotIn("/proxy/pic/", json.dumps(json_payload))
        self.assertEqual(json_payload["items"][0]["_duration"], "02:30")
        self.assertEqual(json_payload["items"][0]["_views"], 4200)


class SubscriptionsViewsAndTemplatesTests(unittest.IsolatedAsyncioTestCase):
    async def test_subscriptions_route_renders_unified_history_page_with_subscriptions_tab(self):
        client = miku.app.app.test_client()
        with patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}):
            resp = await client.get("/subscriptions")
        self.assertEqual(resp.status_code, 200)
        html = await resp.get_data(as_text=True)
        self.assertIn('id="subscriptions-page"', html)
        self.assertIn('id="tab-subscriptions"', html)
        self.assertIn('id="tab-history"', html)
        self.assertNotIn("data-sub-export-opml", html)
        self.assertIn("data-sub-export-json", html)
        self.assertIn("data-sub-import-trigger", html)
        self.assertIn('id="subs-degraded-banner"', html)
        self.assertIn('id="subs-video-grid"', html)
        self.assertIn('id="subs-pagination"', html)
        self.assertIn('id="subs-scroll-sentinel"', html)
        self.assertIn('id="subs-load-more-btn"', html)
        self.assertNotIn("<img", html.lower())
        self.assertNotIn("/proxy/pic/", html)

    async def test_space_template_has_json_discovery_and_subscribe_button(self):
        uinfo = {"mid": 177291194, "name": "DECO*27", "sign": "Bio", "face": "https://i0.hdslb.com/f.jpg"}
        uvids = {"list": {"vlist": []}, "page": {"count": 0, "pn": 1, "ps": 28}}
        async with app.test_request_context("/space/177291194"):
            html = await render_template_with_theme(
                "space.html", uinfo=uinfo, uvids=uvids, degraded=False, load_failed=False
            )
        self.assertNotIn('type="application/atom+xml"', html)
        self.assertNotIn("/space/177291194/atom", html)
        self.assertIn('type="application/feed+json"', html)
        self.assertIn("/space/177291194/json", html)
        self.assertIn("data-subscribe-btn", html)
        self.assertIn('data-mid="177291194"', html)
        self.assertNotIn("data-avatar=", html)

    def test_video_base_and_pref_templates_include_subscription_controls(self):
        script_src = "/static/themes/modern/dist/js/subscriptions.min.js"

        base_html = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        self.assertNotIn('href="/subscriptions"', base_html)
        self.assertGreaterEqual(base_html.count('href="/history"'), 2)
        self.assertNotIn(script_src, base_html)

        history_html = (TEMPLATES / "history.html").read_text(encoding="utf-8")
        self.assertIn(script_src, history_html)
        self.assertLess(
            history_html.index(script_src),
            history_html.index("/static/themes/modern/dist/js/history_page.min.js"),
        )

        space_html = (TEMPLATES / "space.html").read_text(encoding="utf-8")
        self.assertIn(script_src, space_html)

        video_html = (TEMPLATES / "video.html").read_text(encoding="utf-8")
        self.assertNotIn('type="application/atom+xml"', video_html)
        self.assertNotIn("/atom", video_html)
        self.assertIn("data-subscribe-btn", video_html)
        self.assertIn(script_src, video_html)

        pref_html = (TEMPLATES / "pref.html").read_text(encoding="utf-8")
        self.assertNotIn("data-sub-export-opml", pref_html)
        self.assertNotIn("data-sub-export-json", pref_html)
        self.assertNotIn("data-sub-import-trigger", pref_html)
        self.assertNotIn(script_src, pref_html)
        self.assertIn('href="/history"', pref_html)
        self.assertIn('href="/history?tab=subscriptions"', pref_html)

        scoped_templates = {
            "author.html",
            "history.html",
            "read.html",
            "search_user.html",
            "space.html",
            "video.html",
        }
        for tpl in sorted(TEMPLATES.glob("*.html")):
            if tpl.name not in scoped_templates:
                self.assertNotIn(
                    script_src,
                    tpl.read_text(encoding="utf-8"),
                    f"{tpl.name} should not include subscriptions.min.js",
                )

    def test_subscriptions_js_guards_button_storage_listener(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const code = fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8");

function runBoot(withSubscribeBtn) {{
  let storageListeners = 0;
  const doc = new EventTarget();
  doc.readyState = "complete";
  doc.getElementById = () => null;
  doc.querySelector = () => null;
  doc.querySelectorAll = (sel) => {{
    if (sel === "[data-subscribe-btn]" && withSubscribeBtn) {{
      const btn = new EventTarget();
      btn.dataset = {{}};
      btn.classList = {{ add() {{}}, remove() {{}} }};
      btn.setAttribute = () => {{}};
      btn.getAttribute = () => "12345";
      btn.querySelector = () => null;
      return [btn];
    }}
    return [];
  }};
  const win = new EventTarget();
  const origAdd = win.addEventListener.bind(win);
  win.addEventListener = (type, fn, opts) => {{
    if (type === "storage") storageListeners += 1;
    return origAdd(type, fn, opts);
  }};
  win.I18n = {{ t: (k) => k }};
  win.localStorage = {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }};
  win.sessionStorage = {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }};
  globalThis.document = doc;
  globalThis.window = win;
  globalThis.I18n = win.I18n;
  globalThis.localStorage = win.localStorage;
  globalThis.sessionStorage = win.sessionStorage;
  eval(code);
  return storageListeners;
}}

const withoutBtn = runBoot(false);
if (withoutBtn !== 0) {{
  throw new Error("Expected 0 storage listeners without subscribe buttons, got " + withoutBtn);
}}
const withBtn = runBoot(true);
if (withBtn !== 1) {{
  throw new Error("Expected 1 storage listener with subscribe button, got " + withBtn);
}}
"""
        assert_node_script(self, test_script)

    def test_duplicate_import_triggers_sharing_input_only_import_once(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const lsMap = new Map();
const ssMap = new Map();
const statusEl = new MockEl("div");
const fileInput = new MockEl("input");
fileInput.id = "subs-import-file";
fileInput.value = "";
const btn1 = new MockEl("button");
btn1.setAttribute("data-sub-import-trigger", "subs-import-file");
const btn2 = new MockEl("button");
btn2.setAttribute("data-sub-import-trigger", "subs-import-file");

const elements = {{
  "subscriptions-page": new MockEl("div"),
  "panel-subscriptions": new MockEl("section"),
  "subs-creator-count": new MockEl("span"),
  "subs-tab-count": new MockEl("span"),
  "subs-creator-strip": new MockEl("div"),
  "subs-degraded-banner": new MockEl("div"),
  "subs-degraded-text": new MockEl("p"),
  "subs-loading": new MockEl("div"),
  "subs-empty-state": new MockEl("div"),
  "subs-video-grid": new MockEl("div"),
  "subs-refresh-btn": new MockEl("button"),
  "subs-import-file": fileInput,
}};

let fetchCount = 0;
const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = (id) => elements[id] || null;
doc.querySelector = (sel) => (sel === "[data-sub-io-status]" ? statusEl : null);
doc.querySelectorAll = (sel) => (sel === "[data-sub-import-trigger]" ? [btn1, btn2] : []);
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }});

globalThis.document = doc;
globalThis.window = {{
  location: {{ origin: "http://localhost:8000" }},
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }},
  addEventListener() {{}},
}};
globalThis.fetch = async () => {{
  fetchCount += 1;
  return {{
    ok: true,
    headers: {{ get: () => null }},
    json: async () => ({{ title: "DECO*27", items: [] }}),
  }};
}};
globalThis.FileReader = class {{
  readAsText(file) {{
    this.result = file._content;
    if (typeof this.onload === "function") this.onload();
  }}
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

(async () => {{
  await new Promise((r) => setTimeout(r, 20));
  fetchCount = 0;
  const payload = JSON.stringify({{
    version: 1,
    subscriptions: [{{ mid: "177291194", name: "DECO*27" }}],
  }});
  fileInput.files = [{{ name: "subs.json", size: payload.length, _content: payload }}];
  fileInput.dispatchEvent(new Event("change"));
  await new Promise((r) => setTimeout(r, 40));

  if (!statusEl.textContent.includes("1 new creator")) {{
    throw new Error("Expected status to report 1 new creator, got: " + statusEl.textContent);
  }}
  if (fetchCount !== 1) {{
    throw new Error("Expected exactly 1 upstream feed fetch after import, got: " + fetchCount);
  }}
}})().catch((e) => {{
  console.error(e);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_subscriptions_js_strips_image_fields_and_renders_zero_images(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const lsMap = new Map();
const ssMap = new Map();
lsMap.set("miku_subscriptions_v1", JSON.stringify({{
  version: 1,
  channels: [{{
    mid: "177291194",
    name: "DECO*27",
    avatar: "/proxy/pic/legacy_avatar.jpg",
    face: "https://i0.hdslb.com/legacy_face.jpg",
    pic: "https://i0.hdslb.com/legacy_pic.jpg",
    cover: "https://i0.hdslb.com/legacy_cover.jpg",
    addedAt: 1700000000000,
  }}],
}}));

const elements = {{
  "subscriptions-page": new MockEl("div"),
  "panel-subscriptions": new MockEl("section"),
  "subs-creator-count": new MockEl("span"),
  "subs-tab-count": new MockEl("span"),
  "subs-creator-strip": new MockEl("div"),
  "subs-degraded-banner": new MockEl("div"),
  "subs-degraded-text": new MockEl("p"),
  "subs-loading": new MockEl("div"),
  "subs-empty-state": new MockEl("div"),
  "subs-video-grid": new MockEl("div"),
  "subs-refresh-btn": new MockEl("button"),
}};

const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = (id) => elements[id] || null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }});

globalThis.document = doc;
globalThis.window = {{
  location: {{ origin: "http://localhost:8000" }},
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }},
  addEventListener() {{}},
}};
globalThis.fetch = async () => ({{
  ok: true,
  headers: {{ get: () => null }},
  json: async () => ({{
    title: "DECO*27",
    favicon: "https://i0.hdslb.com/feed_face.jpg",
    _favicon_proxy: "/proxy/pic/feed_face.jpg",
    items: [{{
      id: "BV1xx411c7mD",
      title: "Text-First Subscribed Video",
      image: "https://i0.hdslb.com/feed_thumb.jpg",
      _pic_proxy: "/proxy/pic/feed_thumb.jpg",
      _duration: "03:24",
      _views: 120000,
      _created: 1700000000,
      date_published: "2023-11-14T22:13:20+00:00",
    }}],
  }}),
}});

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

(async () => {{
  await new Promise((r) => setTimeout(r, 40));

  const S = window.MikuSubscriptions;
  const IMAGE_FIELDS = ["avatar", "face", "pic", "cover", "faviconProxy", "picProxy", "creatorAvatar"];
  function assertNoImageFields(obj, label) {{
    for (const f of IMAGE_FIELDS) {{
      if (Object.prototype.hasOwnProperty.call(obj, f)) {{
        throw new Error(`Expected ${{label}} to omit ${{f}}: ` + JSON.stringify(obj));
      }}
    }}
  }}

  const loaded = S.load();
  if (loaded.length !== 1) throw new Error("Expected 1 loaded subscription");
  assertNoImageFields(loaded[0], "loaded legacy subscription");

  const imported = S.parseImportText(JSON.stringify({{
    subscriptions: [{{
      mid: "22222",
      name: "Imported Creator",
      avatar: "/proxy/pic/imported_av.jpg",
      face: "https://i0.hdslb.com/imported_face.jpg",
      pic: "https://i0.hdslb.com/imported_pic.jpg",
    }}],
  }}));
  if (imported.error || imported.channels.length !== 1) {{
    throw new Error("Expected valid JSON import");
  }}
  assertNoImageFields(imported.channels[0], "parsed import channel");
  S.importChannels(imported.channels);

  const exportedJson = S.exportJSON();
  if (exportedJson.includes("/proxy/pic/") || exportedJson.includes('"avatar"') || exportedJson.includes('"face"')) {{
    throw new Error("Exported subscriptions must not contain image fields: " + exportedJson);
  }}
  const rawStored = lsMap.get("miku_subscriptions_v1") || "";
  if (rawStored.includes("/proxy/pic/") || rawStored.includes('"avatar"')) {{
    throw new Error("Stored subscriptions must not contain image fields: " + rawStored);
  }}
  const rawSession = ssMap.get("miku_subscriptions_feed_cache_v1") || "";
  if (rawSession.includes("/proxy/pic/") || rawSession.includes("feed_thumb") || rawSession.includes("feed_face")) {{
    throw new Error("Session feed cache must not contain image URLs: " + rawSession);
  }}

  const allNodes = [];
  function walk(node) {{
    allNodes.push(node);
    (node.children || []).forEach(walk);
  }}
  walk(elements["subs-creator-strip"]);
  walk(elements["subs-video-grid"]);

  if (allNodes.some((n) => n.tagName === "IMG")) {{
    throw new Error("Subscriptions DOM must contain zero <img> elements");
  }}
  if (elements["subs-video-grid"].children.length !== 1) {{
    throw new Error("Expected 1 rendered subscription video card, got " + elements["subs-video-grid"].children.length);
  }}
  const serialized = JSON.stringify(
    allNodes.map((n) => ({{
      tag: n.tagName,
      src: n.src || "",
      href: n.href || "",
      text: n.textContent || "",
      attrs: Array.from(n.attrs ? n.attrs.entries() : []),
    }}))
  );
  if (serialized.includes("/proxy/pic/") || serialized.includes("feed_thumb") || serialized.includes("feed_face")) {{
    throw new Error("Subscriptions DOM leaked image URL: " + serialized);
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_iso_utc_from_ts_handles_out_of_range_timestamps(self):
        from miku.views.space import _iso_utc_from_ts

        self.assertEqual(_iso_utc_from_ts(1e20), "1970-01-01T00:00:00+00:00")
        self.assertEqual(_iso_utc_from_ts(-1e20), "1970-01-01T00:00:00+00:00")
        self.assertEqual(_iso_utc_from_ts("not-a-number"), "1970-01-01T00:00:00+00:00")

    def test_unsubscribe_during_inflight_load_feeds_does_not_readd_channel_in_node(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const lsMap = new Map();
lsMap.set("miku_subscriptions_v1", JSON.stringify([{{ mid: "11111", name: "UID 11111", addedAt: 1 }}]));
const ssMap = new Map();

const elements = {{
  "subscriptions-page": new MockEl("DIV"),
  "panel-subscriptions": new MockEl("DIV"),
  "subs-creator-strip": new MockEl("DIV"),
  "subs-video-grid": new MockEl("DIV"),
  "subs-empty-state": new MockEl("DIV"),
  "subs-loading": new MockEl("DIV"),
  "subs-degraded-banner": new MockEl("DIV"),
  "subs-degraded-text": new MockEl("SPAN"),
  "subs-refresh-btn": new MockEl("BUTTON"),
  "subs-creator-count": new MockEl("SPAN"),
  "subs-tab-count": new MockEl("SPAN"),
}};
elements["panel-subscriptions"].hidden = false;

const doc = new EventTarget();
doc.readyState = "complete";
doc.createElement = (tag) => new MockEl(tag);
doc.getElementById = (id) => elements[id] || null;
doc.querySelector = (sel) => (sel === "[data-subscriptions-page]" ? elements["subs-page"] : null);
doc.querySelectorAll = () => [];

let resolveFetch;
globalThis.document = doc;
globalThis.window = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }},
}});
globalThis.I18n = globalThis.window.I18n;
globalThis.localStorage = globalThis.window.localStorage;
globalThis.sessionStorage = globalThis.window.sessionStorage;
globalThis.fetch = () =>
  new Promise((resolve) => {{
    resolveFetch = () =>
      resolve({{
        ok: true,
        status: 200,
        json: async () => ({{
          title: "Resolved Creator",
          items: [{{ id: "BV1race000001", title: "Race Video", _created: 1700000000 }}],
        }}),
      }});
  }});

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

(async () => {{
  // Wait for loadFeeds() to start and render creator strip with removeBtn
  await new Promise((r) => setTimeout(r, 15));
  const buttons = [];
  function walk(n) {{
    if (n.tagName === "BUTTON") buttons.push(n);
    (n.children || []).forEach(walk);
  }}
  walk(elements["subs-creator-strip"]);
  const removeBtn = buttons.find((b) => b.getAttribute("aria-label") === "Unsubscribe");
  if (!removeBtn) throw new Error("Expected Unsubscribe button in creator strip");

  // Unsubscribe while fetch is still in-flight
  const clickEv = new Event("click");
  clickEv.stopPropagation = () => {{}};
  removeBtn.dispatchEvent(clickEv);

  // Now resolve the in-flight fetch
  resolveFetch();
  await new Promise((r) => setTimeout(r, 25));

  const stored = window.MikuSubscriptions.load();
  if (stored.length !== 0) {{
    throw new Error("In-flight loadFeeds() re-added unsubscribed channel: " + JSON.stringify(stored));
  }}
  if (elements["subs-video-grid"].children.length !== 0) {{
    throw new Error("In-flight loadFeeds() rendered videos for unsubscribed channel");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_subscriptions_progressive_rendering_mounts_first_wave_before_all_complete(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const channels = [1, 2, 3, 4].map((i) => ({{
  mid: String(1000 + i),
  name: "Creator " + i,
  addedAt: 1700000000000 + i,
}}));
const lsMap = new Map([["miku_subscriptions_v1", JSON.stringify({{ version: 1, channels }})] ]);
const ssMap = new Map();

const elements = {{
  "subscriptions-page": new MockEl("div"),
  "panel-subscriptions": new MockEl("section"),
  "subs-creator-count": new MockEl("span"),
  "subs-tab-count": new MockEl("span"),
  "subs-creator-strip": new MockEl("div"),
  "subs-degraded-banner": new MockEl("div"),
  "subs-degraded-text": new MockEl("p"),
  "subs-loading": new MockEl("div"),
  "subs-empty-state": new MockEl("div"),
  "subs-video-grid": new MockEl("div"),
  "subs-pagination": new MockEl("div"),
  "subs-scroll-sentinel": new MockEl("div"),
  "subs-load-more-btn": new MockEl("button"),
  "subs-refresh-btn": new MockEl("button"),
}};
elements["panel-subscriptions"].hidden = false;

const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = (id) => elements[id] || null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }});

globalThis.document = doc;
globalThis.window = Object.assign(new EventTarget(), {{
  location: {{ origin: "http://localhost:8000" }},
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }},
}});
globalThis.localStorage = globalThis.window.localStorage;
globalThis.sessionStorage = globalThis.window.sessionStorage;

const resolvers = new Map();
let activeFetches = 0;
let maxConcurrent = 0;
globalThis.fetch = (url) => {{
  activeFetches += 1;
  if (activeFetches > maxConcurrent) maxConcurrent = activeFetches;
  const mid = String(url).match(/\\/space\\/(\\d+)\\/json/)[1];
  const idx = Number(mid) - 1000;
  return new Promise((resolve) => {{
    resolvers.set(mid, () => {{
      activeFetches -= 1;
      const items = [];
      for (let v = 0; v < 25; v++) {{
        items.push({{
          id: `BV1p${{idx}}v${{v}}`,
          title: `Video ${{idx}}-${{v}}`,
          _duration: "03:00",
          _views: 500 + v,
          _created: 1700000000 + idx * 100 + v,
        }});
      }}
      resolve({{
        ok: true,
        headers: {{ get: () => null }},
        json: async () => ({{ title: `Creator ${{idx}}`, items }}),
      }});
    }});
  }});
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

(async () => {{
  await new Promise((r) => setTimeout(r, 15));
  if (maxConcurrent !== 2) throw new Error("Expected MAX_CONCURRENT_FETCHES=2, got " + maxConcurrent);
  if (!resolvers.has("1001") || !resolvers.has("1002")) {{
    throw new Error("Expected first wave fetches for 1001 and 1002");
  }}
  if (resolvers.has("1003") || resolvers.has("1004")) {{
    throw new Error("Second wave should not start before first wave completes");
  }}

  resolvers.get("1001")();
  resolvers.get("1002")();
  await new Promise((r) => setTimeout(r, 20));

  if (elements["subs-video-grid"].children.length !== 40) {{
    throw new Error("Expected 40 cards mounted after first wave, got " + elements["subs-video-grid"].children.length);
  }}
  if (!elements["subs-loading"].classList.contains("hidden")) {{
    throw new Error("Expected #subs-loading to be hidden after first wave paints");
  }}
  if (!elements["subs-refresh-btn"].disabled) {{
    throw new Error("Expected #subs-refresh-btn to remain disabled while second wave is in flight");
  }}
  if (elements["subs-pagination"].classList.contains("hidden")) {{
    throw new Error("Expected #subs-pagination to be visible when 50 videos > 40 page size");
  }}

  resolvers.get("1003")();
  resolvers.get("1004")();
  await new Promise((r) => setTimeout(r, 25));

  if (elements["subs-refresh-btn"].disabled) {{
    throw new Error("Expected #subs-refresh-btn to be re-enabled after all waves complete");
  }}
  if (elements["subs-video-grid"].children.length !== 40) {{
    throw new Error("Expected initial page to stay bounded at 40 cards, got " + elements["subs-video-grid"].children.length);
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_subscriptions_pagination_and_in_place_chip_updates(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const channels = [1, 2, 3].map((i) => ({{
  mid: String(2000 + i),
  name: "Creator " + i,
  addedAt: 1700000000000 + i,
}}));
const lsMap = new Map([["miku_subscriptions_v1", JSON.stringify({{ version: 1, channels }})] ]);
const ssMap = new Map();
let lsGetCount = 0;

const elements = {{
  "subscriptions-page": new MockEl("div"),
  "panel-subscriptions": new MockEl("section"),
  "subs-creator-count": new MockEl("span"),
  "subs-tab-count": new MockEl("span"),
  "subs-creator-strip": new MockEl("div"),
  "subs-degraded-banner": new MockEl("div"),
  "subs-degraded-text": new MockEl("p"),
  "subs-loading": new MockEl("div"),
  "subs-empty-state": new MockEl("div"),
  "subs-video-grid": new MockEl("div"),
  "subs-pagination": new MockEl("div"),
  "subs-scroll-sentinel": new MockEl("div"),
  "subs-load-more-btn": new MockEl("button"),
  "subs-refresh-btn": new MockEl("button"),
}};
elements["panel-subscriptions"].hidden = false;

const observerInstances = [];
globalThis.IntersectionObserver = class MockIntersectionObserver {{
  constructor(cb, opts) {{
    this.cb = cb;
    this.opts = opts;
    this.observed = [];
    this.disconnected = false;
    observerInstances.push(this);
  }}
  observe(el) {{
    this.observed.push(el);
  }}
  disconnect() {{
    this.disconnected = true;
  }}
}};

const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = (id) => elements[id] || null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }});

globalThis.document = doc;
globalThis.window = Object.assign(new EventTarget(), {{
  location: {{ origin: "http://localhost:8000" }},
  localStorage: {{
    getItem: (k) => {{
      lsGetCount += 1;
      return lsMap.has(k) ? lsMap.get(k) : null;
    }},
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }},
}});
globalThis.localStorage = globalThis.window.localStorage;
globalThis.sessionStorage = globalThis.window.sessionStorage;

globalThis.fetch = async (url) => {{
  const mid = String(url).match(/\\/space\\/(\\d+)\\/json/)[1];
  const idx = Number(mid) - 2000;
  const items = [];
  for (let v = 0; v < 30; v++) {{
    items.push({{
      id: `BV1q${{idx}}v${{v}}`,
      title: `Video ${{idx}}-${{v}}`,
      _duration: "04:00",
      _views: 1000 + v,
      _created: 1700000000 + idx * 100 + v,
    }});
  }}
  return {{
    ok: true,
    headers: {{ get: () => null }},
    json: async () => ({{ title: `Creator ${{idx}}`, items }}),
  }};
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

(async () => {{
  await new Promise((r) => setTimeout(r, 40));

  if (elements["subs-video-grid"].children.length !== 40) {{
    throw new Error("Expected 40 initial cards, got " + elements["subs-video-grid"].children.length);
  }}
  if (elements["subs-pagination"].classList.contains("hidden")) {{
    throw new Error("Expected pagination container visible with 90 videos");
  }}
  const activeObs = observerInstances[observerInstances.length - 1];
  if (!activeObs || activeObs.opts.rootMargin !== "200px 0px") {{
    throw new Error("Expected IntersectionObserver with rootMargin 200px 0px");
  }}
  if (!activeObs.observed.includes(elements["subs-scroll-sentinel"])) {{
    throw new Error("Expected IntersectionObserver to observe #subs-scroll-sentinel");
  }}

  // Click Load more -> 80 cards
  elements["subs-load-more-btn"].click();
  if (elements["subs-video-grid"].children.length !== 80) {{
    throw new Error("Expected 80 cards after Load more click, got " + elements["subs-video-grid"].children.length);
  }}
  if (elements["subs-pagination"].classList.contains("hidden")) {{
    throw new Error("Expected pagination still visible with 10 remaining videos");
  }}

  // Trigger IntersectionObserver -> 90 cards, pagination hidden, observer disconnected
  activeObs.cb([{{ isIntersecting: true }}]);
  if (elements["subs-video-grid"].children.length !== 90) {{
    throw new Error("Expected 90 cards after scroll sentinel intersect, got " + elements["subs-video-grid"].children.length);
  }}
  if (!elements["subs-pagination"].classList.contains("hidden")) {{
    throw new Error("Expected pagination hidden after all cards rendered");
  }}
  if (!elements["subs-load-more-btn"].hidden) {{
    throw new Error("Expected Load more button hidden after all cards rendered");
  }}
  if (!activeObs.disconnected) {{
    throw new Error("Expected observer to disconnect after all cards rendered");
  }}

  // Test in-place creator chip selection
  const stripChildren = elements["subs-creator-strip"].children.slice();
  const allBtn = stripChildren[0];
  const chip1 = stripChildren[1];
  const filterBtn1 = chip1.children[0];

  const lsBefore = lsGetCount;
  filterBtn1.click();
  if (lsGetCount !== lsBefore) {{
    throw new Error("Creator chip click must not read localStorage, got " + (lsGetCount - lsBefore));
  }}
  if (elements["subs-creator-strip"].children[1] !== chip1) {{
    throw new Error("Creator chip DOM element was recreated on filter click");
  }}
  if (filterBtn1.getAttribute("aria-pressed") !== "true") {{
    throw new Error("Expected clicked creator chip aria-pressed=true");
  }}
  if (!chip1.classList.contains("ring-2") || !chip1.classList.contains("ring-primary")) {{
    throw new Error("Expected active ring classes on selected chip");
  }}
  if (allBtn.getAttribute("aria-pressed") !== "false" || allBtn.classList.contains("bg-primary")) {{
    throw new Error("Expected All creators button to be deselected in place");
  }}
  if (elements["subs-video-grid"].children.length !== 30) {{
    throw new Error("Expected 30 cards for Creator 1, got " + elements["subs-video-grid"].children.length);
  }}

  const lsBeforeAll = lsGetCount;
  allBtn.click();
  if (lsGetCount !== lsBeforeAll) {{
    throw new Error("All creators click must not read localStorage, got " + (lsGetCount - lsBeforeAll));
  }}
  if (elements["subs-creator-strip"].children[0] !== allBtn) {{
    throw new Error("All creators button was recreated on click");
  }}
  if (allBtn.getAttribute("aria-pressed") !== "true" || !allBtn.classList.contains("bg-primary")) {{
    throw new Error("Expected All creators button active in place");
  }}
  if (filterBtn1.getAttribute("aria-pressed") !== "false" || chip1.classList.contains("ring-2")) {{
    throw new Error("Expected Creator 1 chip deselected in place");
  }}
  if (elements["subs-video-grid"].children.length !== 40) {{
    throw new Error("Expected All creators click to reset grid to 40 cards, got " + elements["subs-video-grid"].children.length);
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_subscribe_buttons_batch_localstorage_and_import_channels_merges_in_order(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const lsMap = new Map([
  [
    "miku_subscriptions_v1",
    JSON.stringify({{
      version: 1,
      channels: [
        {{ mid: "101", name: "UID 101", group: "", addedAt: 1 }},
        {{ mid: "103", name: "Creator 103", group: "Music", addedAt: 2 }},
      ],
    }}),
  ],
]);
let lsGetCount = 0;

const buttons = ["101", "102", "103", "104", "105"].map((mid) => {{
  const btn = new MockEl("button");
  btn.setAttribute("data-mid", mid);
  btn.setAttribute("data-name", "Creator " + mid);
  return btn;
}});

const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.querySelectorAll = (sel) => (sel === "[data-subscribe-btn]" ? buttons : []);

const win = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  localStorage: {{
    getItem: (k) => {{
      lsGetCount += 1;
      return lsMap.has(k) ? lsMap.get(k) : null;
    }},
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
}});
globalThis.document = doc;
globalThis.window = win;
globalThis.I18n = win.I18n;
globalThis.localStorage = win.localStorage;
globalThis.sessionStorage = win.sessionStorage;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

if (lsGetCount !== 1) {{
  throw new Error("Expected initSubscribeButtons() to parse localStorage once, got " + lsGetCount);
}}
if (buttons[0].getAttribute("aria-pressed") !== "true" || buttons[1].getAttribute("aria-pressed") !== "false") {{
  throw new Error("Unexpected initial subscribe button states");
}}
if (!buttons[0].classList.contains("md3-button-tonal") || buttons[0].classList.contains("md3-button-filled")) {{
  throw new Error("Expected subscribed button to have md3-button-tonal and not md3-button-filled");
}}
if (!buttons[1].classList.contains("md3-button-filled") || buttons[1].classList.contains("md3-button-tonal")) {{
  throw new Error("Expected unsubscribed button to have md3-button-filled and not md3-button-tonal");
}}

const storageEv = new Event("storage");
storageEv.key = "miku_subscriptions_v1";
win.dispatchEvent(storageEv);
if (lsGetCount !== 2) {{
  throw new Error("Expected syncAllSubscribeButtons() to parse localStorage once, got " + (lsGetCount - 1));
}}

const res = window.MikuSubscriptions.importChannels([
  {{ mid: "101", name: "Resolved 101", group: "Vocaloid" }},
  {{ mid: "103", name: "UID 103", group: "UpdatedGroup" }},
  {{ mid: "200", name: "New 200", group: "" }},
]);
if (res.added !== 1 || res.updated !== 2 || res.total !== 3) {{
  throw new Error("Unexpected importChannels counts: " + JSON.stringify(res));
}}
const loaded = window.MikuSubscriptions.load();
if (loaded.map((c) => c.mid).join(",") !== "101,103,200") {{
  throw new Error("Unexpected merged order: " + JSON.stringify(loaded));
}}
if (loaded[0].name !== "Resolved 101" || loaded[0].group !== "Vocaloid") {{
  throw new Error("Expected channel 101 name and group to update: " + JSON.stringify(loaded[0]));
}}
if (loaded[1].name !== "Creator 103" || loaded[1].group !== "UpdatedGroup") {{
  throw new Error("Expected channel 103 to keep non-placeholder name and update group: " + JSON.stringify(loaded[1]));
}}
"""
        assert_node_script(self, test_script)

    def test_incremental_sorted_merge_maintains_descending_order(self):
        test_script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;

const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
const win = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  sessionStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
}});
globalThis.document = doc;
globalThis.window = win;
globalThis.I18n = win.I18n;
globalThis.localStorage = win.localStorage;
globalThis.sessionStorage = win.sessionStorage;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

const merge = win.MikuSubscriptions.mergeSortedVideos;
assert.strictEqual(typeof merge, "function");

let acc = [];
acc = merge(acc, [{{ bvid: "BV2", sortTs: 200 }}, {{ bvid: "BV5", sortTs: 500 }}, {{ bvid: "BV1", sortTs: 100 }}]);
assert.deepStrictEqual(acc.map((v) => v.bvid), ["BV5", "BV2", "BV1"]);

acc = merge(acc, [{{ bvid: "BV4", sortTs: 400 }}, {{ bvid: "BV6", sortTs: 600 }}, {{ bvid: "BV2b", sortTs: 200 }}]);
assert.deepStrictEqual(acc.map((v) => v.bvid), ["BV6", "BV5", "BV4", "BV2", "BV2b", "BV1"]);

const sameRef = merge(acc, []);
assert.strictEqual(sameRef, acc, "Empty batch should return existing sorted array without work");
"""
        assert_node_script(self, test_script)

    def test_unsubscribing_mid_load_keeps_remaining_feeds_loading_and_filters_removed_creator(self):
        test_script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const lsMap = new Map();
const ssMap = new Map();
lsMap.set("miku_subscriptions_v1", JSON.stringify({{
  version: 1,
  channels: [
    {{ mid: "101", name: "Creator 101", group: "", addedAt: 1 }},
    {{ mid: "102", name: "Creator 102", group: "", addedAt: 2 }},
    {{ mid: "103", name: "Creator 103", group: "", addedAt: 3 }},
  ],
}}));

const pageEl = new MockEl("div", {{ id: "subscriptions-page" }});
const stripEl = new MockEl("div", {{ id: "subs-creator-strip" }});
const countEl = new MockEl("span", {{ id: "subs-creator-count" }});
const degradedEl = new MockEl("div", {{ id: "subs-degraded-banner", classes: ["hidden"] }});
const degradedTextEl = new MockEl("span", {{ id: "subs-degraded-text" }});
const loadingEl = new MockEl("div", {{ id: "subs-loading", classes: ["hidden"] }});
const emptyEl = new MockEl("div", {{ id: "subs-empty-state", classes: ["hidden"] }});
const gridEl = new MockEl("div", {{ id: "subs-video-grid" }});
const paginationEl = new MockEl("div", {{ id: "subs-pagination", classes: ["hidden"] }});
const scrollSentinelEl = new MockEl("div", {{ id: "subs-scroll-sentinel" }});
const loadMoreBtn = new MockEl("button", {{ id: "subs-load-more-btn" }});
const refreshBtn = new MockEl("button", {{ id: "subs-refresh-btn" }});
const subsPanel = new MockEl("div", {{ id: "panel-subscriptions" }});

const byId = new Map([
  ["subscriptions-page", pageEl],
  ["subs-creator-strip", stripEl],
  ["subs-creator-count", countEl],
  ["subs-degraded-banner", degradedEl],
  ["subs-degraded-text", degradedTextEl],
  ["subs-loading", loadingEl],
  ["subs-empty-state", emptyEl],
  ["subs-video-grid", gridEl],
  ["subs-pagination", paginationEl],
  ["subs-scroll-sentinel", scrollSentinelEl],
  ["subs-load-more-btn", loadMoreBtn],
  ["subs-refresh-btn", refreshBtn],
  ["panel-subscriptions", subsPanel],
]);

const doc = new MockEl("document");
doc.readyState = "complete";
doc.getElementById = (id) => byId.get(id) || null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("fragment");

let lastPaginatorItems = [];
const win = Object.assign(new EventTarget(), {{
  location: {{ origin: "https://example.test", search: "" }},
  I18n: {{ t: (k, vars) => {{
    if (!vars) return k;
    return Object.entries(vars).reduce((acc, [vk, vv]) => acc.replace("%(" + vk + ")s", String(vv)), k);
  }} }},
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }},
}});

const deferred = new Map();
const fetchedMids = [];
globalThis.fetch = (url) => {{
  const m = String(url).match(/\\/space\\/(\\d+)\\/json/);
  const mid = m ? m[1] : "";
  fetchedMids.push(mid);
  return new Promise((resolve) => {{
    deferred.set(mid, resolve);
  }});
}};
globalThis.document = doc;
globalThis.window = win;
globalThis.I18n = win.I18n;
globalThis.localStorage = win.localStorage;
globalThis.sessionStorage = win.sessionStorage;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
Object.assign(win.helpers, {{
  getInitial: (s) => (s || "?")[0],
  formatCount: (n) => String(n),
  formatDate: (d) => String(d || ""),
  createScrollPaginator: () => ({{
    update(items) {{ lastPaginatorItems = items.slice(); }},
    getRenderedCount() {{ return lastPaginatorItems.length; }},
  }}),
}});
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

(async () => {{
  // Wait a microtask for initial loadFeeds to start workers for 101 and 102
  await Promise.resolve();
  assert.deepStrictEqual(fetchedMids, ["101", "102"], "Expected first 2 concurrent fetches to start");

  // Unsubscribe from Creator 101 while 101 and 102 are in-flight and 103 is queued
  const removeBtns = stripEl.querySelectorAll("button").filter((b) => b.getAttribute("aria-label") === "Unsubscribe");
  assert.strictEqual(removeBtns.length, 3, "Expected 3 unsubscribe buttons");
  removeBtns[0].dispatchEvent({{ type: "click", stopPropagation() {{}} }});

  // Loading should NOT be aborted since 102 and 103 remain
  assert.strictEqual(refreshBtn.disabled, true, "refreshBtn should remain disabled while remaining feeds load");

  // Resolve 101 (unsubscribed, with both video and degraded flag) -> must be discarded and removed from sessionCache
  deferred.get("101")({{
    ok: true,
    headers: {{ get: () => "1" }},
    json: async () => ({{
      title: "Creator 101",
      _degraded: true,
      items: [{{ id: "BV1removed", title: "Removed Video", _created: 300 }}],
    }}),
  }});
  await new Promise((r) => setTimeout(r, 10));

  // Worker should pick up queued Creator 103!
  assert.deepStrictEqual(fetchedMids, ["101", "102", "103"], "Expected queued Creator 103 to be fetched");

  // Resolve 102 and 103
  deferred.get("102")({{
    ok: true,
    headers: {{ get: () => null }},
    json: async () => ({{
      title: "Creator 102",
      items: [{{ id: "BV1keep102", title: "Keep 102", _created: 200 }}],
    }}),
  }});
  deferred.get("103")({{
    ok: true,
    headers: {{ get: () => null }},
    json: async () => ({{
      title: "Creator 103",
      items: [{{ id: "BV1keep103", title: "Keep 103", _created: 250 }}],
    }}),
  }});
  await new Promise((r) => setTimeout(r, 20));

  assert.deepStrictEqual(
    lastPaginatorItems.map((v) => v.bvid),
    ["BV1keep103", "BV1keep102"],
    "Expected only remaining creators' videos in final grid"
  );
  assert.strictEqual(degradedEl.classList.contains("hidden"), true, "Unsubscribed degraded creator must not appear in banner");
  const savedCache = JSON.parse(ssMap.get("miku_subscriptions_feed_cache_v1") || "{{}}");
  assert.strictEqual(savedCache["101"], undefined, "Unsubscribed creator must not remain in session cache");
  assert.ok(savedCache["102"] && savedCache["103"], "Remaining creators should be cached");
  assert.strictEqual(refreshBtn.disabled, false, "refreshBtn re-enabled after load completes");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_group_filter_reconciliation_on_unsubscribe_move_and_undo(self):
        test_script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const lsMap = new Map([
  [
    "miku_subscriptions_v1",
    JSON.stringify({{
      version: 1,
      channels: [
        {{ mid: "101", name: "Creator A1", group: "GroupA", addedAt: 1 }},
        {{ mid: "102", name: "Creator A2", group: "GroupA", addedAt: 2 }},
        {{ mid: "201", name: "Creator B1", group: "GroupB", addedAt: 3 }},
      ],
    }}),
  ],
]);
const ssMap = new Map();

const elements = {{}};
function reg(id, tag = "div") {{
  const el = new MockEl(tag);
  el.id = id;
  elements[id] = el;
  return el;
}}

reg("subscriptions-page");
reg("panel-subscriptions", "section");
const groupStrip = reg("subs-group-strip");
const creatorStrip = reg("subs-creator-strip");
const groupEditor = reg("subs-group-editor");
groupEditor.classList.add("hidden");
const grid = reg("subs-video-grid");
reg("subs-empty-state").classList.add("hidden");
reg("subs-loading").classList.add("hidden");
reg("subs-degraded-banner").classList.add("hidden");
reg("subs-degraded-text", "p");
reg("subs-creator-count", "span");
reg("subs-tab-count", "span");
reg("subs-refresh-btn", "button");
reg("subs-pagination").classList.add("hidden");
reg("subs-load-more-btn", "button");
reg("subs-scroll-sentinel");

let lastSnackbarAction = null;

const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = (id) => elements[id] || null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{
  _isFragment: true,
  children: [],
  appendChild(c) {{
    this.children.push(c);
    return c;
  }},
}});

globalThis.document = doc;
globalThis.window = Object.assign(new EventTarget(), {{
  location: {{ origin: "http://localhost:8000" }},
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }},
}});
globalThis.localStorage = globalThis.window.localStorage;
globalThis.sessionStorage = globalThis.window.sessionStorage;

globalThis.fetch = async (url) => {{
  const mid = String(url).match(/\\/space\\/(\\d+)\\/json/)[1];
  return {{
    ok: true,
    headers: {{ get: () => null }},
    json: async () => ({{
      title: "Creator " + mid,
      items: [{{ id: "BV1vid" + mid, title: "Video " + mid, _duration: "03:00", _views: 100, _created: 1700000000 + Number(mid) }}],
    }}),
  }};
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
globalThis.window.helpers.showSnackbar = (_msg, opts) => {{
  lastSnackbarAction = opts && opts.onAction ? opts.onAction : null;
  return {{ dismiss() {{}} }};
}};
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

(async () => {{
  await new Promise((r) => setTimeout(r, 30));
  assert.strictEqual(grid.children.length, 3, "Initial grid should have 3 videos");

  // Scenario 1: Filter by GroupA, select Creator 101, move Creator 101 to GroupB -> selectedCreator resets to "all" and GroupA shows Creator 102's video
  const groupABtn = groupStrip.children.find((b) => b.dataset.groupFilter === "GroupA");
  assert.ok(groupABtn, "Expected GroupA chip");
  groupABtn.click();
  assert.strictEqual(grid.children.length, 2, "GroupA should show 2 videos");

  const chip101 = creatorStrip.children.find((el) => el.dataset && el.dataset.creatorChip === "101");
  assert.ok(chip101, "Expected Creator 101 chip in GroupA");
  chip101.children[0].click(); // Select creator 101
  assert.strictEqual(grid.children.length, 1, "Selecting Creator 101 should show 1 video");

  // Open group editor for Creator 101 and reassign to GroupB
  chip101.children[1].click();
  assert.strictEqual(groupEditor.classList.contains("hidden"), false, "Group editor should open");
  const editorInput = groupEditor.querySelector("input");
  const editorForm = groupEditor.querySelector("form");
  editorInput.value = "GroupB";
  editorForm.dispatchEvent(new Event("submit"));

  assert.strictEqual(groupEditor.classList.contains("hidden"), true, "Group editor should close on submit");
  assert.strictEqual(grid.children.length, 1, "GroupA must still display remaining Creator 102 video instead of empty grid");
  const remainingInA = creatorStrip.children.filter((el) => el.dataset && el.dataset.creatorChip);
  assert.deepStrictEqual(remainingInA.map((el) => el.dataset.creatorChip), ["102"]);

  // Scenario 2: Unsubscribe from last creator in active GroupA (Creator 102) while group editor is open
  const chip102 = remainingInA[0];
  chip102.children[1].click(); // Open group editor for 102
  assert.strictEqual(groupEditor.classList.contains("hidden"), false, "Group editor should open for 102");
  chip102.children[2].click(); // Click unsubscribe button

  assert.strictEqual(groupEditor.classList.contains("hidden"), true, "Group editor must close when target creator is unsubscribed");
  const stripAfterUnsub = creatorStrip.children.filter((el) => el.dataset && el.dataset.creatorChip);
  assert.deepStrictEqual(
    stripAfterUnsub.map((el) => el.dataset.creatorChip),
    ["101", "201"],
    "Creator strip must re-render all remaining creators when active group empties"
  );
  assert.strictEqual(grid.children.length, 2, "Video grid must show remaining 2 creators' videos");

  // Scenario 3: Undo restore brings back Creator 102 cleanly
  assert.strictEqual(typeof lastSnackbarAction, "function", "Expected Undo snackbar callback");
  lastSnackbarAction();
  const stripAfterUndo = creatorStrip.children.filter((el) => el.dataset && el.dataset.creatorChip);
  assert.deepStrictEqual(stripAfterUndo.map((el) => el.dataset.creatorChip), ["101", "102", "201"]);
  assert.strictEqual(grid.children.length, 3, "Undo must restore Creator 102's video");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_pending_unsubscribe_preserved_during_load_feeds_metadata_sync_and_undo(self):
        test_script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const lsMap = new Map([
  [
    "miku_subscriptions_v1",
    JSON.stringify({{
      version: 1,
      channels: [
        {{ mid: "100", name: "Alice", group: "", addedAt: 1 }},
        {{ mid: "200", name: "UID 200", group: "", addedAt: 2 }},
      ],
    }}),
  ],
]);
const ssMap = new Map();

const elements = {{}};
function reg(id, tag = "div") {{
  const el = new MockEl(tag);
  el.id = id;
  elements[id] = el;
  return el;
}}

reg("subscriptions-page");
reg("panel-subscriptions", "section");
const groupStrip = reg("subs-group-strip");
const creatorStrip = reg("subs-creator-strip");
const groupEditor = reg("subs-group-editor");
groupEditor.classList.add("hidden");
const grid = reg("subs-video-grid");
reg("subs-empty-state").classList.add("hidden");
reg("subs-loading").classList.add("hidden");
reg("subs-degraded-banner").classList.add("hidden");
reg("subs-degraded-text", "p");
reg("subs-creator-count", "span");
reg("subs-tab-count", "span");
reg("subs-refresh-btn", "button");
reg("subs-pagination").classList.add("hidden");
reg("subs-load-more-btn", "button");
reg("subs-scroll-sentinel");

let lastSnackbarAction = null;
let lastSnackbarExpire = null;
let releaseFetch200 = null;

const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = (id) => elements[id] || null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{
  _isFragment: true,
  children: [],
  appendChild(c) {{
    this.children.push(c);
    return c;
  }},
}});

globalThis.Element = MockEl;
globalThis.document = doc;
globalThis.window = Object.assign(new EventTarget(), {{
  document: doc,
  location: {{ origin: "http://localhost:8000", pathname: "/subscriptions" }},
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  sessionStorage: {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }},
}});
globalThis.localStorage = globalThis.window.localStorage;
globalThis.sessionStorage = globalThis.window.sessionStorage;

globalThis.fetch = (url) => {{
  const mid = String(url).match(/\\/space\\/(\\d+)\\/json/)[1];
  if (mid === "200") {{
    return new Promise((resolve) => {{
      releaseFetch200 = () => resolve({{
        ok: true,
        headers: {{ get: () => null }},
        json: async () => ({{
          title: "Bob Resolved",
          items: [{{ id: "BV1vid200", title: "Video 200", _duration: "02:00", _views: 50, _created: 1700000200 }}],
        }}),
      }});
    }});
  }}
  return Promise.resolve({{
    ok: true,
    headers: {{ get: () => null }},
    json: async () => ({{
      title: "Alice",
      items: [{{ id: "BV1vid100", title: "Video 100", _duration: "03:00", _views: 100, _created: 1700000100 }}],
    }}),
  }});
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
globalThis.window.helpers.showSnackbar = (_msg, opts) => {{
  lastSnackbarAction = opts && opts.onAction ? opts.onAction : null;
  lastSnackbarExpire = opts && opts.onExpire ? opts.onExpire : null;
  return {{ dismiss() {{}} }};
}};
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));

(async () => {{
  await new Promise((r) => setTimeout(r, 20));
  const chip100 = creatorStrip.children.find((el) => el.dataset && el.dataset.creatorChip === "100");
  assert.ok(chip100, "Expected Creator 100 chip while fetch 200 is in flight");
  chip100.children[2].click();
  assert.strictEqual(typeof lastSnackbarAction, "function", "Expected Undo callback");

  releaseFetch200();
  await new Promise((r) => setTimeout(r, 30));

  const storedBeforeUndo = JSON.parse(lsMap.get("miku_subscriptions_v1")).channels;
  assert.deepStrictEqual(
    storedBeforeUndo.map((c) => [c.mid, c.name]),
    [["100", "Alice"], ["200", "Bob Resolved"]],
    "Pending unsubscribe must stay in localStorage when metadata sync writes another creator"
  );
  const visibleBeforeUndo = creatorStrip.children.filter((el) => el.dataset && el.dataset.creatorChip);
  assert.deepStrictEqual(visibleBeforeUndo.map((el) => el.dataset.creatorChip), ["200"]);

  lastSnackbarAction();
  const storedAfterUndo = JSON.parse(lsMap.get("miku_subscriptions_v1")).channels;
  assert.deepStrictEqual(
    storedAfterUndo.map((c) => c.mid),
    ["100", "200"],
    "Undo must keep restored creator persisted in localStorage"
  );

  const chip100Again = creatorStrip.children.find((el) => el.dataset && el.dataset.creatorChip === "100");
  chip100Again.children[2].click();
  lastSnackbarExpire();
  const storedAfterExpire = JSON.parse(lsMap.get("miku_subscriptions_v1")).channels;
  assert.deepStrictEqual(
    storedAfterExpire.map((c) => c.mid),
    ["200"],
    "Expiring snackbar must remove pendingMid from localStorage"
  );
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_unsubscribe_undo_restarts_feed_load_only_when_mid_load(self):
        test_script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

function runScenario(initialChannels) {{
  const lsMap = new Map([["miku_subscriptions_v1", JSON.stringify({{ version: 1, channels: initialChannels }})] ]);
  const ssMap = new Map();
  const elements = {{
    "subscriptions-page": new MockEl("div", {{ id: "subscriptions-page" }}),
    "panel-subscriptions": new MockEl("section", {{ id: "panel-subscriptions" }}),
    "subs-creator-count": new MockEl("span", {{ id: "subs-creator-count" }}),
    "subs-tab-count": new MockEl("span", {{ id: "subs-tab-count" }}),
    "subs-creator-strip": new MockEl("div", {{ id: "subs-creator-strip" }}),
    "subs-degraded-banner": new MockEl("div", {{ id: "subs-degraded-banner", classes: ["hidden"] }}),
    "subs-degraded-text": new MockEl("p", {{ id: "subs-degraded-text" }}),
    "subs-loading": new MockEl("div", {{ id: "subs-loading", classes: ["hidden"] }}),
    "subs-empty-state": new MockEl("div", {{ id: "subs-empty-state", classes: ["hidden"] }}),
    "subs-video-grid": new MockEl("div", {{ id: "subs-video-grid" }}),
    "subs-pagination": new MockEl("div", {{ id: "subs-pagination", classes: ["hidden"] }}),
    "subs-scroll-sentinel": new MockEl("div", {{ id: "subs-scroll-sentinel" }}),
    "subs-load-more-btn": new MockEl("button", {{ id: "subs-load-more-btn" }}),
    "subs-refresh-btn": new MockEl("button", {{ id: "subs-refresh-btn" }}),
  }};
  elements["panel-subscriptions"].hidden = false;

  const doc = new EventTarget();
  doc.readyState = "complete";
  doc.getElementById = (id) => elements[id] || null;
  doc.querySelector = () => null;
  doc.querySelectorAll = () => [];
  doc.createElement = (tag) => new MockEl(tag);
  doc.createDocumentFragment = () => new MockEl("fragment");

  const resolvers = new Map();
  let fetchCount = 0;
  let lastSnackbarAction = null;

  globalThis.document = doc;
  globalThis.localStorage = {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }};
  globalThis.sessionStorage = {{
    getItem: (k) => (ssMap.has(k) ? ssMap.get(k) : null),
    setItem: (k, v) => ssMap.set(k, String(v)),
    removeItem: (k) => ssMap.delete(k),
  }};
  globalThis.fetch = (url) => {{
    fetchCount += 1;
    const m = String(url).match(/\\/space\\/(\\d+)\\/json/);
    const mid = m ? m[1] : "";
    return new Promise((resolve) => {{
      const finish = () =>
        resolve({{
          ok: true,
          status: 200,
          headers: {{ get: () => null }},
          json: async () => ({{
            title: "Creator " + mid,
            items: [{{ id: "BV" + mid + "0001", title: "Vid " + mid, _created: 1700000000 }}],
          }}),
        }});
      if (resolvers.has(mid)) resolvers.get(mid).push(finish);
      else resolvers.set(mid, [finish]);
    }});
  }};
  let lastPaginatorItems = [];
  globalThis.window = new EventTarget();
  globalThis.window.location = {{ origin: "https://example.test", search: "" }};
  globalThis.window.localStorage = globalThis.localStorage;
  globalThis.window.sessionStorage = globalThis.sessionStorage;
  globalThis.window.I18n = {{ t: (k) => k }};
  globalThis.I18n = globalThis.window.I18n;
  eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
  Object.assign(globalThis.window.helpers, {{
    showSnackbar: (_msg, opts) => {{
      lastSnackbarAction = opts && opts.onAction;
      return {{ dismiss: () => {{}} }};
    }},
    getInitial: (s) => (s || "?")[0],
    formatCount: (n) => String(n || 0),
    formatDate: () => "2026-01-01",
    formatNumber: (n) => String(n || 0),
    formatDuration: () => "1:00",
    createScrollPaginator: () => ({{
      update(items) {{ lastPaginatorItems = items.slice(); }},
      getRenderedCount() {{ return lastPaginatorItems.length; }},
    }}),
  }});
  globalThis.helpers = globalThis.window.helpers;
  globalThis.IntersectionObserver = class {{
    observe() {{}}
    disconnect() {{}}
  }};

  eval(fs.readFileSync({str(SUBSCRIPTIONS_JS)!r}, "utf8"));
  return {{
    elements,
    getFetchCount: () => fetchCount,
    getItemCount: () => lastPaginatorItems.length,
    getUndo: () => lastSnackbarAction,
    flushAll: () => {{
      for (const list of resolvers.values()) {{
        while (list.length) list.shift()();
      }}
    }},
  }};
}}

(async () => {{
  function clickUnsubscribe(scenario, idx = 0) {{
    const btns = scenario.elements["subs-creator-strip"]
      .querySelectorAll("button")
      .filter((b) => b.getAttribute("aria-label") === "Unsubscribe");
    assert.ok(btns[idx], "Expected Unsubscribe button at index " + idx);
    btns[idx].dispatchEvent({{ type: "click", stopPropagation() {{}} }});
  }}

  // 1. Single creator unsubscribed mid-load -> Undo restarts loadFeeds(false) and populates grid
  const s1 = runScenario([{{ mid: "3001", name: "Solo", group: "", addedAt: 1 }}]);
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(s1.getFetchCount(), 1, "Initial load should start 1 fetch");
  clickUnsubscribe(s1, 0);
  s1.flushAll();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(s1.getItemCount(), 0);

  s1.getUndo()();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(s1.getFetchCount(), 2, "Mid-load undo for single creator must restart loadFeeds");
  s1.flushAll();
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(s1.getItemCount(), 1);

  // 2. Post-load unsubscribe -> Undo restores synchronously with NO extra fetch
  const fetchesBeforePostLoadUndo = s1.getFetchCount();
  clickUnsubscribe(s1, 0);
  assert.strictEqual(s1.getItemCount(), 0);
  s1.getUndo()();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(s1.getFetchCount(), fetchesBeforePostLoadUndo, "Post-load undo must not trigger extra fetch");
  assert.strictEqual(s1.getItemCount(), 1);

  // 3. Multi-creator mid-load unsubscribe -> Undo restarts loadFeeds(false) and loads restored creator
  const s2 = runScenario([
    {{ mid: "4001", name: "First", group: "", addedAt: 1 }},
    {{ mid: "4002", name: "Second", group: "", addedAt: 2 }},
  ]);
  await new Promise((r) => setTimeout(r, 15));
  clickUnsubscribe(s2, 0);
  s2.getUndo()();
  await new Promise((r) => setTimeout(r, 15));
  s2.flushAll();
  await new Promise((r) => setTimeout(r, 25));
  assert.strictEqual(s2.getItemCount(), 2, "Multi-creator mid-load undo must restore both feeds");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)


if __name__ == "__main__":
    unittest.main()
