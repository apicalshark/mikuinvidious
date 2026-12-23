# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for JSON channel feeds and local subscriptions UI/routes."""

import asyncio
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import miku.app
import miku.core.rate_limit as rate_limit
import miku.ui.filters as filters  # noqa: F401
import miku.views.space as views_space
from miku.state import app, render_template_with_theme

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates" / "themes" / "modern"
SUBSCRIPTIONS_JS = ROOT / "static" / "themes" / "modern" / "js" / "subscriptions.js"


def _find_node() -> str | None:
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    return node_bin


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
        self.assertIn("data-sub-export-json", pref_html)
        self.assertIn("data-sub-import-trigger", pref_html)
        self.assertIn(script_src, pref_html)

        scoped_templates = {"history.html", "pref.html", "space.html", "video.html"}
        for tpl in sorted(TEMPLATES.glob("*.html")):
            if tpl.name not in scoped_templates:
                self.assertNotIn(
                    script_src,
                    tpl.read_text(encoding="utf-8"),
                    f"{tpl.name} should not include subscriptions.min.js",
                )

    def test_subscriptions_js_guards_button_storage_listener(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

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
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_subscriptions_js_strips_image_fields_and_renders_zero_images(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

class MockEl extends EventTarget {{
  constructor(tag = "div") {{
    super();
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{}};
    this._textContent = "";
    this.className = "";
    this.children = [];
    this.parentNode = null;
    this.hidden = false;
    this.disabled = false;
    this.classList = {{
      _set: new Set(),
      add(...c) {{ c.forEach((x) => this._set.add(x)); }},
      remove(...c) {{ c.forEach((x) => this._set.delete(x)); }},
      contains(c) {{ return this._set.has(c); }},
    }};
  }}
  get textContent() {{ return this._textContent; }}
  set textContent(v) {{
    this._textContent = String(v);
    if (v === "") this.children = [];
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  appendChild(child) {{
    if (child && child._isFragment) {{
      child.children.forEach((c) => this.appendChild(c));
      child.children = [];
      return child;
    }}
    child.parentNode = this;
    this.children.push(child);
    return child;
  }}
}}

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
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_iso_utc_from_ts_handles_out_of_range_timestamps(self):
        from miku.views.space import _iso_utc_from_ts

        self.assertEqual(_iso_utc_from_ts(1e20), "1970-01-01T00:00:00+00:00")
        self.assertEqual(_iso_utc_from_ts(-1e20), "1970-01-01T00:00:00+00:00")
        self.assertEqual(_iso_utc_from_ts("not-a-number"), "1970-01-01T00:00:00+00:00")

    def test_unsubscribe_during_inflight_load_feeds_does_not_readd_channel_in_node(self):
        node_bin = shutil.which("node") or shutil.which("nodejs")
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

class MockClassList {{
  constructor(init = []) {{ this._set = new Set(init); }}
  add(...c) {{ c.forEach((x) => this._set.add(x)); }}
  remove(...c) {{ c.forEach((x) => this._set.delete(x)); }}
  contains(c) {{ return this._set.has(c); }}
}}

class MockEl extends EventTarget {{
  constructor(tag = "DIV") {{
    super();
    this.tagName = tag.toUpperCase();
    this.classList = new MockClassList();
    this.dataset = {{}};
    this.children = [];
    this.attrs = new Map();
    this.disabled = false;
    this.textContent = "";
  }}
  appendChild(c) {{ this.children.push(c); return c; }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
}}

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
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
