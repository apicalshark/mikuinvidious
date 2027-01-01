# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
BASE_HTML = ROOT / "templates" / "themes" / "modern" / "base.html"
PREF_HTML = ROOT / "templates" / "themes" / "modern" / "pref.html"
HISTORY_HTML = ROOT / "templates" / "themes" / "modern" / "history.html"
VIDEO_HTML = ROOT / "templates" / "themes" / "modern" / "video.html"
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
WATCH_HISTORY_JS = ROOT / "static" / "themes" / "modern" / "js" / "watch_history.js"
HISTORY_PAGE_JS = ROOT / "static" / "themes" / "modern" / "js" / "history_page.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"


class WatchHistoryRouteAndTemplateTests(unittest.IsolatedAsyncioTestCase):
    async def test_history_route_returns_200_without_history_cookies(self):
        from miku.app import app

        client = app.test_client()
        resp = await client.get("/history")
        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertEqual(body.count("watch_history.min.js"), 1)
        self.assertIn("history_page.min.js", body)
        self.assertLess(body.index("watch_history.min.js"), body.index("history_page.min.js"))
        self.assertNotIn("watch_progress_cards.min.js", body)
        self.assertEqual(body.count("watch_queue.min.js"), 1)
        self.assertIn('id="history-grid"', body)
        self.assertIn('id="history-filter-input"', body)
        self.assertIn('id="history-export-btn"', body)
        self.assertIn('id="history-import-btn"', body)
        self.assertIn('id="history-clear-btn"', body)
        self.assertNotIn("<img", body.lower())
        self.assertNotIn("/proxy/pic/", body)
        set_cookies = resp.headers.getlist("Set-Cookie")
        for cookie in set_cookies:
            self.assertNotIn("history", cookie.lower())

    async def test_preferences_route_omits_watch_scripts(self):
        from miku.app import app

        client = app.test_client()
        resp = await client.get("/preferences")
        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertNotIn("watch_history.min.js", body)
        self.assertNotIn("watch_progress_cards.min.js", body)
        self.assertEqual(body.count("watch_queue.min.js"), 1)

    def test_base_html_has_history_links_in_mobile_and_desktop_navs(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertGreaterEqual(html.count('href="/history"'), 2)

    def test_pref_html_has_local_watch_history_controls(self):
        html = PREF_HTML.read_text(encoding="utf-8")
        self.assertIn('id="watch-history-settings"', html)
        self.assertIn('id="toggle_watch_history"', html)
        self.assertIn('id="toggle_auto_resume"', html)
        self.assertIn('role="switch"', html)
        self.assertIn('id="history_retention_dropdown"', html)
        self.assertIn('btn_id="select_history_retention_btn"', html)
        self.assertIn('option_attr="data-history-retention-value"', html)
        for val in ("1h", "6h", "12h", "24h", "3d", "7d", "14d", "30d", "60d", "never"):
            self.assertIn(f'("{val}",', html)

    def test_video_html_exposes_video_meta_and_loads_watch_history_js(self):
        html = VIDEO_HTML.read_text(encoding="utf-8")
        self.assertIn("window.video_meta", html)
        self.assertEqual(html.count("watch_history.min.js"), 1)
        self.assertLess(html.index("watch_history.min.js"), html.index("player.min.js"))
        self.assertNotIn('"authorAvatar"', html)
        self.assertNotIn('"thumbnail"', html)
        self.assertNotIn("data-avatar=", html)


class WatchHistoryBehaviorTests(unittest.TestCase):
    def test_watch_history_store_resume_retention_import_and_fallback(self):
        test_script = f"""
const fs = require("fs");

function createMockIndexedDB() {{
  const stores = new Map();
  function makeStore(name) {{
    if (!stores.has(name)) stores.set(name, new Map());
    const data = stores.get(name);
    return {{
      createIndex() {{}},
      put(val) {{
        const req = {{ onsuccess: null, result: val.key }};
        data.set(val.key, JSON.parse(JSON.stringify(val)));
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      get(key) {{
        const req = {{ onsuccess: null, result: data.has(key) ? JSON.parse(JSON.stringify(data.get(key))) : undefined }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      getAll() {{
        const req = {{ onsuccess: null, result: Array.from(data.values()).map((v) => JSON.parse(JSON.stringify(v))) }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      delete(key) {{
        const req = {{ onsuccess: null, result: undefined }};
        data.delete(key);
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      clear() {{
        const req = {{ onsuccess: null, result: undefined }};
        data.clear();
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
    }};
  }}
  const db = {{
    objectStoreNames: {{ contains: (n) => stores.has(n) }},
    createObjectStore: (n) => makeStore(n),
    transaction(name) {{
      const tx = {{
        oncomplete: null,
        onerror: null,
        onabort: null,
        objectStore: () => makeStore(name),
      }};
      queueMicrotask(() => queueMicrotask(() => tx.oncomplete && tx.oncomplete()));
      return tx;
    }},
    close() {{}},
  }};
  return {{
    open() {{
      const req = {{ result: db, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null }};
      queueMicrotask(() => {{
        if (!stores.has("history") && req.onupgradeneeded) {{
          req.onupgradeneeded({{ target: req }});
        }}
        if (req.onsuccess) req.onsuccess();
      }});
      return req;
    }},
  }};
}}

const lsMap = new Map();
let cookieWrites = 0;
globalThis.document = {{
  get cookie() {{ return ""; }},
  set cookie(_v) {{ cookieWrites += 1; }},
}};
globalThis.window = {{
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  location: {{ href: "http://localhost:8000/video/BV1xx411c7mD" }},
}};
globalThis.localStorage = globalThis.window.localStorage;
globalThis.indexedDB = createMockIndexedDB();

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));
const H = window.MikuWatchHistory;

(async () => {{
  const now = Date.now();

  if (H.isEnabled() !== false) {{
    throw new Error("Expected watch history to default to opt-in (false)");
  }}
  if (H.getRetention() !== "30d") {{
    throw new Error("Expected default watch history retention to be 30d, got " + H.getRetention());
  }}
  const optInBlocked = await H.saveProgress({{
    vid: "BV1xx411c7mD",
    idx: 0,
    title: "Blocked before opt-in",
    duration: 100,
    position: 20,
    watchedAt: now,
  }});
  if (optInBlocked !== null) {{
    throw new Error("Expected saveProgress to return null before opt-in");
  }}
  H.setEnabled(true);
  if (H.isEnabled() !== true) {{
    throw new Error("Expected setEnabled(true) to enable watch history");
  }}

  const IMAGE_FIELDS = ["thumbnail", "authorAvatar", "pic", "cover", "avatar", "face"];
  function assertNoImageFields(obj, label) {{
    for (const f of IMAGE_FIELDS) {{
      if (Object.prototype.hasOwnProperty.call(obj, f)) {{
        throw new Error(`Expected ${{label}} to omit image field ${{f}}: ` + JSON.stringify(obj));
      }}
    }}
    if (JSON.stringify(obj).includes("/proxy/pic/")) {{
      throw new Error(`Expected ${{label}} to omit /proxy/pic/ URLs: ` + JSON.stringify(obj));
    }}
  }}

  const p0 = await H.saveProgress({{
    vid: "BV1xx411c7mD",
    idx: 0,
    title: "Multi-part Video",
    partTitle: "P1: Intro",
    author: "Alice",
    authorId: "12345",
    thumbnail: "/proxy/pic/test.jpg",
    authorAvatar: "/proxy/pic/avatar.jpg",
    pic: "https://i0.hdslb.com/pic.jpg",
    cover: "https://i0.hdslb.com/cover.jpg",
    avatar: "https://i0.hdslb.com/avatar.jpg",
    face: "https://i0.hdslb.com/face.jpg",
    duration: 1000,
    position: 300,
    watchedAt: now,
  }});
  assertNoImageFields(p0, "saved p0");
  const p1 = await H.saveProgress({{
    vid: "BV1xx411c7mD",
    idx: 1,
    title: "Multi-part Video",
    partTitle: "P2: Main",
    author: "Alice",
    authorId: "12345",
    thumbnail: "/proxy/pic/test.jpg",
    duration: 1000,
    position: 920,
    watchedAt: now + 1000,
  }});
  assertNoImageFields(p1, "saved p1");

  if (!p0 || p0.key !== "BV1xx411c7mD:0" || p0.completed !== false || p0.progress !== 30) {{
    throw new Error("Unexpected part 0 record: " + JSON.stringify(p0));
  }}
  if (!p1 || p1.key !== "BV1xx411c7mD:1" || p1.completed !== true || p1.progress !== 92) {{
    throw new Error("Unexpected part 1 record: " + JSON.stringify(p1));
  }}
  if (!H.shouldResume(p0, 1000)) throw new Error("Expected 30% entry to resume");
  if (H.shouldResume(p1, 1000)) throw new Error("Expected >=90% entry NOT to resume");
  if (H.shouldResume({{ position: 4.5, duration: 1000, completed: false }}, 1000)) {{
    throw new Error("Expected <5s entry NOT to resume");
  }}

  const savedP0 = await H.getEntry("BV1xx411c7mD", 0);
  const savedP1 = await H.getEntry("BV1xx411c7mD", 1);
  if (!savedP0 || !savedP1 || savedP0.position !== 300 || savedP1.position !== 920) {{
    throw new Error("Multi-part entries collided or failed to persist");
  }}

  if (!H.hasExplicitTimestamp("http://localhost:8000/video/BV1xx411c7mD?t=120")) {{
    throw new Error("Expected ?t= to be detected as explicit timestamp");
  }}
  if (!H.hasExplicitTimestamp("http://localhost:8000/video/BV1xx411c7mD#t=45")) {{
    throw new Error("Expected #t= to be detected as explicit timestamp");
  }}
  if (H.hasExplicitTimestamp("http://localhost:8000/video/BV1xx411c7mD?listen=1")) {{
    throw new Error("Expected URL without timestamp to return false");
  }}

  if (H.buildVideoUrl("BV1xx411c7mD", 0) !== "/video/BV1xx411c7mD") {{
    throw new Error("Unexpected BV url: " + H.buildVideoUrl("BV1xx411c7mD", 0));
  }}
  if (H.buildVideoUrl("BV1xx411c7mD", 2) !== "/video/BV1xx411c7mD:2") {{
    throw new Error("Unexpected multi-part BV url: " + H.buildVideoUrl("BV1xx411c7mD", 2));
  }}
  if (H.buildVideoUrl("av170001", 0) !== "/video/av170001") {{
    throw new Error("Unexpected av url: " + H.buildVideoUrl("av170001", 0));
  }}
  if (H.buildVideoUrl("au12345", 0) !== "/audio/au12345") {{
    throw new Error("Unexpected au url: " + H.buildVideoUrl("au12345", 0));
  }}
  if (H.buildVideoUrl("am999", 0) !== "/audio_list/am999") {{
    throw new Error("Unexpected am url: " + H.buildVideoUrl("am999", 0));
  }}
  if (H.buildVideoUrl("am999", 3) !== "/audio_list/am999:3") {{
    throw new Error("Unexpected multi-track am url: " + H.buildVideoUrl("am999", 3));
  }}
  if (H.buildVideoUrl("ep54321", 0) !== "/bangumi/play/ep54321") {{
    throw new Error("Unexpected ep url: " + H.buildVideoUrl("ep54321", 0));
  }}

  const liveRes = await H.saveProgress({{
    vid: "BV1xx411c7mD",
    idx: 2,
    title: "Live stream",
    duration: 0,
    position: 50,
    isLive: true,
  }});
  if (liveRes !== null) throw new Error("Live streams must not be recorded");

  H.setEnabled(false);
  const disabledRes = await H.saveProgress({{
    vid: "BV1ab411c7mD",
    idx: 0,
    title: "Should Not Save",
    duration: 200,
    position: 50,
  }});
  if (disabledRes !== null) throw new Error("Tracking off should block new writes");
  H.setEnabled(true);

  await H.saveProgress({{
    vid: "BV1ol411c7mD",
    idx: 0,
    title: "Old Video",
    duration: 300,
    position: 60,
    watchedAt: now - 10 * 24 * 3600 * 1000,
  }});
  H.setRetention("7d");
  const purged = await H.purgeExpired(now);
  if (purged !== 1) throw new Error("Expected 1 expired entry purged, got " + purged);
  const oldAfter = await H.getEntry("BV1ol411c7mD", 0);
  if (oldAfter !== null) throw new Error("Expired entry was not deleted");

  const exported = await H.exportJson();
  if (exported.includes("/proxy/pic/") || exported.includes('"thumbnail"') || exported.includes('"authorAvatar"')) {{
    throw new Error("Exported watch history must not contain image fields or URLs: " + exported);
  }}
  await H.clearAll();
  if ((await H.listEntries()).length !== 0) throw new Error("clearAll did not empty store");

  const impOk = await H.importJson(exported);
  if (!impOk.ok || impOk.imported !== 2) {{
    throw new Error("Expected import of 2 entries, got " + JSON.stringify(impOk));
  }}

  const badUrlImp = await H.importJson(JSON.stringify({{
    entries: [{{
      vid: "BV1xx411c7mD",
      idx: 0,
      title: "Evil",
      url: "https://evil.example/video/BV1xx411c7mD",
      thumbnail: "https://evil.example/pic.jpg",
      duration: 100,
      position: 20,
    }}],
  }}));
  if (badUrlImp.ok) throw new Error("Expected external URL import to be rejected");

  const legacyImageImp = await H.importJson(JSON.stringify({{
    entries: [{{
      vid: "BV1yy411c7mD",
      idx: 0,
      title: "Legacy video with cached images",
      url: "/video/BV1yy411c7mD",
      thumbnail: "/proxy/pic/legacy_thumb.jpg",
      authorAvatar: "/proxy/pic/legacy_avatar.jpg",
      pic: "https://i0.hdslb.com/legacy.jpg",
      cover: "https://i0.hdslb.com/legacy_cover.jpg",
      avatar: "https://i0.hdslb.com/legacy_av.jpg",
      face: "https://i0.hdslb.com/legacy_face.jpg",
      duration: 100,
      position: 20,
    }}],
  }}));
  if (!legacyImageImp.ok) throw new Error("Expected legacy video with image fields to import");
  const importedSanitized = await H.getEntry("BV1yy411c7mD", 0);
  if (!importedSanitized || importedSanitized.url !== "/video/BV1yy411c7mD") {{
    throw new Error("Legacy video import failed: " + JSON.stringify(importedSanitized));
  }}
  assertNoImageFields(importedSanitized, "imported legacy entry");

  const dbInst = await H.openDb();
  const tx = dbInst.transaction("history", "readwrite");
  tx.objectStore("history").put({{
    key: "BV1lg411c7mD:0",
    vid: "BV1lg411c7mD",
    idx: 0,
    title: "Raw Legacy DB Row",
    author: "LegacyAuthor",
    authorId: "999",
    thumbnail: "/proxy/pic/raw_legacy.jpg",
    authorAvatar: "/proxy/pic/raw_legacy_av.jpg",
    pic: "https://i0.hdslb.com/raw.jpg",
    cover: "https://i0.hdslb.com/raw_cover.jpg",
    duration: 240,
    position: 80,
    progress: 33,
    completed: false,
    watchedAt: now + 2000,
    url: "/video/BV1lg411c7mD",
  }});
  const legacyRead = await H.getEntry("BV1lg411c7mD", 0);
  assertNoImageFields(legacyRead, "legacy DB getEntry");
  const legacyList = await H.listEntries();
  legacyList.forEach((row) => assertNoImageFields(row, "legacy DB listEntries row"));
  const legacyExport = await H.exportJson();
  if (legacyExport.includes("/proxy/pic/") || legacyExport.includes("raw_legacy")) {{
    throw new Error("Legacy DB image fields leaked into exportJson: " + legacyExport);
  }}

  const malformed = await H.importJson("not valid json");
  if (malformed.ok) throw new Error("Malformed JSON must be rejected");

  if (cookieWrites !== 0) {{
    throw new Error("Expected zero cookie writes, got " + cookieWrites);
  }}

  H._resetForTests();
  globalThis.indexedDB = {{
    open() {{
      throw new Error("SecurityError: IndexedDB disabled");
    }},
  }};
  const fallbackList = await H.listEntries();
  const fallbackSave = await H.saveProgress({{
    vid: "BV1zz411c7mD",
    idx: 0,
    title: "Fallback",
    duration: 100,
    position: 20,
  }});
  if (!Array.isArray(fallbackList) || fallbackList.length !== 0) {{
    throw new Error("Expected graceful empty list when IndexedDB throws");
  }}
  if (!fallbackSave || fallbackSave.vid !== "BV1zz411c7mD") {{
    throw new Error("Expected graceful save fallback without throwing");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_player_ui_throttled_progress_and_resume_toast(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const root = new MockEl("div");
const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.fullscreenElement = null;
doc.pictureInPictureEnabled = false;
globalThis.document = doc;
globalThis.Element = MockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.window = {{ I18n: {{ t: (k, v) => v ? k.replace("%(time)s", v.time) : k }} }};

const video = new MockEl("video");
video.currentTime = 120;
video.duration = 600;
video.paused = false;
video.ended = false;
video.volume = 1;
video.muted = false;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const calls = [];
let now = 10000;
const origDateNow = Date.now;
Date.now = () => now;

window.MikuPlayerUI.mount(root, video, {{
  isLive: false,
  onSaveProgress: (completed) => calls.push({{ completed, t: now }}),
}});

video.dispatchEvent(new Event("timeupdate"));
now += 2000;
video.dispatchEvent(new Event("timeupdate"));
now += 3500;
video.dispatchEvent(new Event("timeupdate"));
video.dispatchEvent(new Event("pause"));
video.dispatchEvent(new Event("ended"));

Date.now = origDateNow;

if (calls.length !== 4) {{
  throw new Error("Expected 4 progress saves (initial, +5.5s, pause, ended), got " + JSON.stringify(calls));
}}
if (calls[3].completed !== true) {{
  throw new Error("Expected ended save to pass completed=true");
}}

let restarted = false;
window.MikuPlayerUI.showResumeToast(125, () => {{ restarted = true; }});
const toast = root.children.find((c) => c.getAttribute("data-resume-toast") === "1");
if (!toast) throw new Error("Expected resume toast to be mounted");
const restartBtn = toast.children.find((c) => c.getAttribute("data-resume-restart") === "1");
if (!restartBtn) throw new Error("Expected restart button inside resume toast");
const clickEvt = new Event("click");
clickEvt.stopPropagation = () => {{}};
restartBtn.dispatchEvent(clickEvt);
if (!restarted) throw new Error("Expected restart callback to fire");
if (root.children.some((c) => c.getAttribute("data-resume-toast") === "1")) {{
  throw new Error("Expected toast to be removed after restart click");
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_history_page_renders_zero_img_tags_and_no_proxy_pic(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const elements = {{
  "history-grid": new MockEl("div"),
  "history-empty-state": new MockEl("div"),
  "history-empty-title": new MockEl("h2"),
  "history-empty-desc": new MockEl("p"),
  "history-retention-notice": new MockEl("span"),
  "history-tab-count": new MockEl("span"),
}};

const doc = new EventTarget();
doc.getElementById = (id) => elements[id] || null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }});
doc.title = "";
globalThis.document = doc;
globalThis.window = {{
  location: {{ search: "", hash: "", pathname: "/history" }},
  history: {{ replaceState() {{}} }},
  addEventListener() {{}},
  MikuWatchHistory: {{
    MIN_RESUME_SECONDS: 5,
    getRetention: () => "never",
    isEnabled: () => true,
    openDb: async () => ({{}}),
    purgeExpired: async () => 0,
    listEntries: async () => [
      {{
        key: "BV1xx411c7mD:0",
        vid: "BV1xx411c7mD",
        idx: 0,
        title: "Text-First History Item",
        partTitle: "P1: Opening",
        author: "DECO*27",
        authorId: "177291194",
        thumbnail: "/proxy/pic/should_not_render.jpg",
        authorAvatar: "/proxy/pic/should_not_render_av.jpg",
        duration: 215,
        position: 90,
        progress: 42,
        completed: false,
        watchedAt: Date.now() - 60000,
      }},
    ],
    buildVideoUrl: (vid, idx) => (idx > 0 ? `/video/${{vid}}:${{idx}}` : `/video/${{vid}}`),
    formatDuration: (s) => `${{Math.floor(s / 60)}}:${{String(s % 60).padStart(2, "0")}}`,
  }},
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(HISTORY_PAGE_JS)!r}, "utf8"));

(async () => {{
  doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 30));

  const grid = elements["history-grid"];
  if (grid.children.length !== 1) {{
    throw new Error("Expected 1 rendered history card, got " + grid.children.length);
  }}

  const allNodes = [];
  function walk(node) {{
    allNodes.push(node);
    (node.children || []).forEach(walk);
  }}
  walk(grid);

  if (allNodes.some((n) => n.tagName === "IMG")) {{
    throw new Error("Watch History DOM must contain zero <img> elements");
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
  if (serialized.includes("/proxy/pic/") || serialized.includes("should_not_render")) {{
    throw new Error("Watch History DOM leaked /proxy/pic/ reference: " + serialized);
  }}
  if (!allNodes.some((n) => n.getAttribute && n.getAttribute("role") === "progressbar")) {{
    throw new Error("Expected integrated progressbar in text-first history card");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_history_page_debounce_sort_cache_pagination_and_indexed_purge(self):
        test_script = f"""
const fs = require("fs");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});
const {{ EventTarget }} = globalThis;

function createIndexedMockDB(initialEntries) {{
  const data = new Map(initialEntries.map((e) => [e.key, JSON.parse(JSON.stringify(e))]));
  let getAllCalls = 0;
  let indexLookupCalls = 0;
  let keyCursorCalls = 0;
  let lastRange = null;

  function makeStore() {{
    return {{
      createIndex() {{}},
      index(name) {{
        if (name !== "watchedAt") throw new Error("Unexpected index: " + name);
        indexLookupCalls += 1;
        return {{
          openKeyCursor(range) {{
            keyCursorCalls += 1;
            lastRange = range;
            const matching = Array.from(data.values())
              .filter((v) => !range || (range.upperOpen ? v.watchedAt < range.upper : v.watchedAt <= range.upper))
              .sort((a, b) => a.watchedAt - b.watchedAt);
            let idx = 0;
            const req = {{ onsuccess: null, result: null }};
            function step() {{
              if (idx >= matching.length) {{
                req.result = null;
                queueMicrotask(() => req.onsuccess && req.onsuccess({{ target: req }}));
                return;
              }}
              const row = matching[idx++];
              req.result = {{
                key: row.watchedAt,
                primaryKey: row.key,
                continue: step,
              }};
              queueMicrotask(() => req.onsuccess && req.onsuccess({{ target: req }}));
            }}
            step();
            return req;
          }},
        }};
      }},
      getAll() {{
        getAllCalls += 1;
        const req = {{ onsuccess: null, result: Array.from(data.values()).map((v) => JSON.parse(JSON.stringify(v))) }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      put(val) {{
        data.set(val.key, JSON.parse(JSON.stringify(val)));
        const req = {{ onsuccess: null, result: val.key }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      delete(key) {{
        data.delete(key);
        const req = {{ onsuccess: null, result: undefined }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      clear() {{
        data.clear();
        const req = {{ onsuccess: null, result: undefined }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
    }};
  }}

  const db = {{
    objectStoreNames: {{ contains: () => true }},
    transaction() {{
      const tx = {{ oncomplete: null, onerror: null, onabort: null, objectStore: () => makeStore() }};
      setTimeout(() => tx.oncomplete && tx.oncomplete(), 2);
      return tx;
    }},
    close() {{}},
  }};

  return {{
    stats: () => ({{ getAllCalls, indexLookupCalls, keyCursorCalls, lastRange, size: data.size }}),
    hasKey: (k) => data.has(k),
    open() {{
      const req = {{ result: db, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null }};
      queueMicrotask(() => req.onsuccess && req.onsuccess());
      return req;
    }},
  }};
}}

const now = 1700000000000;
const cutoff7d = now - 7 * 24 * 3600 * 1000;
const entries = [];
for (let i = 0; i < 1000; i++) {{
  const isExpired = i < 100;
  const isExactBoundary = i === 100;
  entries.push({{
    key: `BV1xx411c${{String(i).padStart(3, "0")}}:0`,
    vid: `BV1xx411c${{String(i).padStart(3, "0")}}`,
    idx: 0,
    title: i % 20 === 0 ? `Miku Vocaloid Concert #${{String(i).padStart(3, "0")}}` : `Regular Video #${{String(i).padStart(3, "0")}}`,
    partTitle: i % 5 === 0 ? `Part ${{i}}` : "",
    author: i % 10 === 0 ? "HatsuneMiku" : `Creator${{i % 50}}`,
    authorId: String(1000 + i),
    duration: 300,
    position: (i % 9) * 30,
    progress: (i % 9) * 10,
    completed: i % 2 === 0,
    watchedAt: isExpired ? cutoff7d - (i + 1) * 1000 : isExactBoundary ? cutoff7d : now - i * 1000,
    url: `/video/BV1xx411c${{String(i).padStart(3, "0")}}`,
  }});
}}

const origDateNow = Date.now;
Date.now = () => now;
globalThis.IDBKeyRange = {{ upperBound: (upper, upperOpen = false) => ({{ upper, upperOpen }}) }};

const observerInstances = [];
globalThis.IntersectionObserver = class MockIntersectionObserver {{
  constructor(cb, opts) {{
    this.cb = cb;
    this.opts = opts;
    this.observed = [];
    this.disconnected = false;
    observerInstances.push(this);
  }}
  observe(el) {{ this.observed.push(el); }}
  disconnect() {{ this.disconnected = true; }}
  trigger(isIntersecting = true) {{
    this.cb([{{ isIntersecting }}]);
  }}
}};

const lsMap = new Map([
  ["miku_watch_history_enabled", "1"],
  ["miku_watch_history_retention", "7d"],
]);
const mockIdb = createIndexedMockDB(entries);
globalThis.indexedDB = mockIdb;

const elements = {{
  "history-grid": new MockEl("div"),
  "history-pagination": new MockEl("div"),
  "history-scroll-sentinel": new MockEl("div"),
  "history-load-more-btn": new MockEl("button"),
  "history-empty-state": new MockEl("div"),
  "history-empty-title": new MockEl("h2"),
  "history-empty-desc": new MockEl("p"),
  "history-filter-input": new MockEl("input"),
  "history-unfinished-toggle": new MockEl("button"),
  "history-sort-select": new MockEl("select"),
  "history-export-btn": new MockEl("button"),
  "history-import-btn": new MockEl("button"),
  "history-import-input": new MockEl("input"),
  "history-clear-btn": new MockEl("button"),
  "history-clear-dialog": new MockEl("dialog"),
  "history-clear-cancel": new MockEl("button"),
  "history-clear-confirm": new MockEl("button"),
  "history-retention-notice": new MockEl("span"),
  "history-tab-count": new MockEl("span"),
  "history-status-banner": new MockEl("div"),
  "history-status-text": new MockEl("span"),
}};

const doc = new EventTarget();
doc.getElementById = (id) => elements[id] || null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }});
doc.body = new MockEl("body");
doc.title = "";
globalThis.document = doc;
globalThis.URL = {{ createObjectURL: () => "blob:mock", revokeObjectURL: () => {{}} }};
globalThis.Blob = class MockBlob {{ constructor(parts) {{ this.textContent = parts.join(""); }} }};
const winTarget = new EventTarget();
globalThis.window = {{
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
  }},
  location: {{ search: "", hash: "", pathname: "/history", href: "http://localhost/history" }},
  history: {{ replaceState() {{}} }},
  addEventListener: winTarget.addEventListener.bind(winTarget),
  removeEventListener: winTarget.removeEventListener.bind(winTarget),
  dispatchEvent: winTarget.dispatchEvent.bind(winTarget),
  confirm: () => true,
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HISTORY_PAGE_JS)!r}, "utf8"));

(async () => {{
  doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 30));

  const st = mockIdb.stats();
  if (st.getAllCalls !== 1) {{
    throw new Error("Expected store.getAll() to be called exactly once on startup, got " + st.getAllCalls);
  }}
  if (st.indexLookupCalls !== 1 || st.keyCursorCalls !== 1) {{
    throw new Error("Expected purgeExpired to use watchedAt index cursor once, got " + JSON.stringify(st));
  }}
  if (!st.lastRange || st.lastRange.upper !== cutoff7d || st.lastRange.upperOpen !== true) {{
    throw new Error("Expected IDBKeyRange.upperBound(cutoff, true), got " + JSON.stringify(st.lastRange));
  }}
  if (st.size !== 900 || !mockIdb.hasKey("BV1xx411c100:0") || mockIdb.hasKey("BV1xx411c099:0")) {{
    throw new Error("Expected 100 expired records deleted and exact cutoff boundary retained, size=" + st.size);
  }}

  const grid = elements["history-grid"];
  const tabCount = elements["history-tab-count"];
  const pagination = elements["history-pagination"];
  const loadMoreBtn = elements["history-load-more-btn"];
  if (tabCount.textContent !== "900") {{
    throw new Error("Expected history-tab-count to be 900, got " + tabCount.textContent);
  }}
  if (grid.children.length !== 40) {{
    throw new Error("Expected initial render to create 40 cards, got " + grid.children.length);
  }}
  if (pagination.classList.contains("hidden") || loadMoreBtn.hidden) {{
    throw new Error("Expected pagination controls visible when more entries remain");
  }}

  const firstPageCards = grid.children.slice();
  const clearsBeforePage2 = grid._innerHtmlClears;
  observerInstances[observerInstances.length - 1].trigger(true);
  if (grid.children.length !== 80) {{
    throw new Error("Expected IntersectionObserver to append next 40 cards, got " + grid.children.length);
  }}
  if (grid._innerHtmlClears !== clearsBeforePage2) {{
    throw new Error("Expected pagination append not to clear grid.innerHTML");
  }}
  for (let i = 0; i < firstPageCards.length; i++) {{
    if (grid.children[i] !== firstPageCards[i]) {{
      throw new Error("Expected earlier card nodes to remain intact on pagination append");
    }}
  }}

  loadMoreBtn.click();
  if (grid.children.length !== 120) {{
    throw new Error("Expected load-more button click to append next 40 cards, got " + grid.children.length);
  }}

  let sortCalls = 0;
  const origSort = Array.prototype.sort;
  Array.prototype.sort = function (...args) {{
    sortCalls += 1;
    return origSort.apply(this, args);
  }};

  const filterInput = elements["history-filter-input"];
  const clearsBeforeTyping = grid._innerHtmlClears;
  const query = "miku vocal";
  for (let i = 1; i <= query.length; i++) {{
    filterInput.value = query.slice(0, i);
    filterInput.dispatchEvent(new Event("input"));
  }}
  if (grid._innerHtmlClears !== clearsBeforeTyping) {{
    throw new Error("Expected debounced filter input not to render synchronously on keystrokes");
  }}
  await new Promise((r) => setTimeout(r, 180));
  if (grid._innerHtmlClears !== clearsBeforeTyping + 1) {{
    throw new Error("Expected exactly 1 debounced render pass after 10 keystrokes, got " + (grid._innerHtmlClears - clearsBeforeTyping));
  }}
  if (sortCalls !== 0) {{
    throw new Error("Expected 0 sortEntries calls during filter typing, got " + sortCalls);
  }}
  if (grid.children.length !== 40) {{
    throw new Error("Expected first page of 40 matching cards (45 total match), got " + grid.children.length);
  }}
  loadMoreBtn.click();
  if (grid.children.length !== 45) {{
    throw new Error("Expected second page to append remaining 5 matching cards, got " + grid.children.length);
  }}
  if (!pagination.classList.contains("hidden") || !loadMoreBtn.hidden) {{
    throw new Error("Expected pagination controls hidden once all matching cards are rendered");
  }}

  const clearsBeforeClear = grid._innerHtmlClears;
  filterInput.value = "";
  filterInput.dispatchEvent(new Event("input"));
  if (grid._innerHtmlClears !== clearsBeforeClear + 1) {{
    throw new Error("Expected clearing filter input to trigger immediate render");
  }}

  const clearsBeforeSubmit = grid._innerHtmlClears;
  filterInput.value = "Concert #120";
  filterInput.dispatchEvent(new Event("input"));
  const enterEvt = new Event("keydown");
  enterEvt.key = "Enter";
  filterInput.dispatchEvent(enterEvt);
  if (grid._innerHtmlClears !== clearsBeforeSubmit + 1 || grid.children.length !== 1) {{
    throw new Error("Expected Enter submission to trigger immediate render with 1 match, got " + grid.children.length);
  }}

  filterInput.value = "";
  filterInput.dispatchEvent(new Event("input"));

  sortCalls = 0;
  elements["history-unfinished-toggle"].click();
  if (sortCalls !== 0) {{
    throw new Error("Expected 0 sortEntries calls when toggling unfinished-only, got " + sortCalls);
  }}
  if (tabCount.textContent !== "900") {{
    throw new Error("Expected history-tab-count to remain 900 when filtering unfinished-only");
  }}
  elements["history-unfinished-toggle"].click();

  sortCalls = 0;
  elements["history-sort-select"].value = "oldest";
  elements["history-sort-select"].dispatchEvent(new Event("change"));
  if (sortCalls !== 1) {{
    throw new Error("Expected 1 sortEntries call when sortMode changes, got " + sortCalls);
  }}
  if (grid.children[0].dataset.key !== "BV1xx411c100:0") {{
    throw new Error("Expected oldest entry first after oldest sort, got " + grid.children[0].dataset.key);
  }}

  sortCalls = 0;
  const firstCardKey = grid.children[0].dataset.key;
  const fakeRemoveBtn = new MockEl("button");
  fakeRemoveBtn.dataset.removeKey = firstCardKey;
  const removeClick = new Event("click");
  Object.defineProperty(removeClick, "target", {{ value: fakeRemoveBtn }});
  removeClick.preventDefault = () => {{}};
  removeClick.stopPropagation = () => {{}};
  grid.dispatchEvent(removeClick);
  await new Promise((r) => setTimeout(r, 20));
  if (tabCount.textContent !== "899") {{
    throw new Error("Expected history-tab-count to decrement to 899 after card removal, got " + tabCount.textContent);
  }}
  if (sortCalls !== 0) {{
    throw new Error("Expected 0 sortEntries calls when removing a single card, got " + sortCalls);
  }}

  window.dispatchEvent(new Event("pagehide"));
  await new Promise((r) => setTimeout(r, 20));
  const exportedJson = await window.MikuWatchHistory.exportJson();
  elements["history-clear-confirm"].click();
  await new Promise((r) => setTimeout(r, 20));
  if (tabCount.textContent !== "" || !tabCount.classList.contains("hidden") || grid.children.length !== 0) {{
    throw new Error("Expected clear-all to empty grid and hide history-tab-count");
  }}

  elements["history-import-input"].files = [{{ text: async () => exportedJson }}];
  elements["history-import-input"].dispatchEvent(new Event("change"));
  await new Promise((r) => setTimeout(r, 40));
  if (tabCount.textContent !== "899" || grid.children.length !== 40) {{
    throw new Error("Expected import to restore 899 entries and render 40 cards, got count=" + tabCount.textContent + " cards=" + grid.children.length);
  }}

  Array.prototype.sort = origSort;
  Date.now = origDateNow;
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_disabled_watch_history_reads_do_not_open_indexeddb(self):
        player_js = WATCH_HISTORY_JS.parent / "player.js"
        test_script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;

const storeData = new Map();
let openCount = 0;

function createMockDb() {{
  return {{
    objectStoreNames: {{ contains: () => true }},
    createObjectStore() {{ return {{ createIndex() {{}} }}; }},
    transaction(_name, _mode) {{
      const tx = {{ oncomplete: null, onerror: null, onabort: null }};
      tx.objectStore = () => ({{
        put(rec) {{
          storeData.set(rec.key, JSON.parse(JSON.stringify(rec)));
          const req = {{ onsuccess: null, result: rec.key }};
          queueMicrotask(() => {{
            if (req.onsuccess) req.onsuccess();
            if (tx.oncomplete) tx.oncomplete();
          }});
          return req;
        }},
        get(key) {{
          const req = {{ onsuccess: null, result: storeData.has(key) ? JSON.parse(JSON.stringify(storeData.get(key))) : undefined }};
          queueMicrotask(() => {{
            if (req.onsuccess) req.onsuccess();
            if (tx.oncomplete) tx.oncomplete();
          }});
          return req;
        }},
        getAll() {{
          const req = {{ onsuccess: null, result: Array.from(storeData.values()).map((v) => JSON.parse(JSON.stringify(v))) }};
          queueMicrotask(() => {{
            if (req.onsuccess) req.onsuccess();
            if (tx.oncomplete) tx.oncomplete();
          }});
          return req;
        }},
        delete(key) {{
          storeData.delete(key);
          const req = {{ onsuccess: null, result: undefined }};
          queueMicrotask(() => {{
            if (req.onsuccess) req.onsuccess();
            if (tx.oncomplete) tx.oncomplete();
          }});
          return req;
        }},
        clear() {{
          storeData.clear();
          const req = {{ onsuccess: null, result: undefined }};
          queueMicrotask(() => {{
            if (req.onsuccess) req.onsuccess();
            if (tx.oncomplete) tx.oncomplete();
          }});
          return req;
        }},
      }});
      return tx;
    }},
  }};
}}

globalThis.indexedDB = {{
  open() {{
    openCount += 1;
    const req = {{ onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null, result: null }};
    queueMicrotask(() => {{
      req.result = createMockDb();
      if (req.onsuccess) req.onsuccess();
    }});
    return req;
  }},
}};

const lsMap = new Map();
const localStorage = {{
  getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
  setItem: (k, v) => lsMap.set(k, String(v)),
  removeItem: (k) => lsMap.delete(k),
}};

globalThis.document = new EventTarget();
globalThis.document.title = "Test Video - MikuInvidious";
globalThis.window = Object.assign(new EventTarget(), {{
  localStorage,
  location: {{ href: "http://localhost/video/BV1xx411c7mD", search: "", hash: "" }},
  is_live: false,
  current_vid: "BV1xx411c7mD",
  idx: 0,
}});
globalThis.localStorage = localStorage;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));

const playerSrc = fs.readFileSync({str(player_js)!r}, "utf8");
const fnStart = playerSrc.indexOf("function setupWatchHistoryAndResume(");
const fnEnd = playerSrc.indexOf("\\nfunction ", fnStart + 1);
assert.ok(fnStart > 0 && fnEnd > fnStart, "Could not locate setupWatchHistoryAndResume");
const setupWatchHistoryAndResume = eval("(" + playerSrc.slice(fnStart, fnEnd) + ")");

(async () => {{
  const H = window.MikuWatchHistory;
  assert.strictEqual(H.isEnabled(), false);

  // Disabled reads must not open IndexedDB
  assert.strictEqual(await H.getEntry("BV1xx411c7mD", 0), null);
  const emptyMap = await H.getEntriesByVids(["BV1xx411c7mD"]);
  assert.ok(emptyMap instanceof Map && emptyMap.size === 0);
  assert.strictEqual(openCount, 0, "getEntry/getEntriesByVids must not open IndexedDB when disabled");

  // Player setupWatchHistoryAndResume must not call getEntry or open IndexedDB when disabled
  let getEntryCalled = 0;
  const origGetEntry = H.getEntry;
  H.getEntry = (...args) => {{
    getEntryCalled += 1;
    return origGetEntry(...args);
  }};
  const fakeVideo = new EventTarget();
  setupWatchHistoryAndResume(fakeVideo);
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(getEntryCalled, 0, "setupWatchHistoryAndResume must check isEnabled() before getEntry");
  assert.strictEqual(openCount, 0, "setupWatchHistoryAndResume must not open IndexedDB when disabled");
  H.getEntry = origGetEntry;

  // Enable, save, and verify reads work
  H.setEnabled(true);
  await H.saveProgress({{ vid: "BV1xx411c7mD", idx: 0, title: "Demo", duration: 120, position: 45 }});
  assert.strictEqual(openCount, 1);
  const entry = await H.getEntry("BV1xx411c7mD", 0);
  assert.ok(entry && entry.position === 45);
  const mapWhenEnabled = await H.getEntriesByVids(["BV1xx411c7mD"]);
  assert.strictEqual(mapWhenEnabled.size, 1);

  // Disable again: getEntry/getEntriesByVids return empty, while /history management methods still work
  H.setEnabled(false);
  H._resetForTests();
  openCount = 0;
  assert.strictEqual(await H.getEntry("BV1xx411c7mD", 0), null);
  assert.strictEqual((await H.getEntriesByVids(["BV1xx411c7mD"])).size, 0);
  assert.strictEqual(openCount, 0);

  const listed = await H.listEntries();
  assert.strictEqual(listed.length, 1);
  assert.strictEqual(openCount, 1);
  const exported = await H.exportJson();
  assert.ok(exported.includes("BV1xx411c7mD"));
  assert.strictEqual(await H.removeEntry("BV1xx411c7mD:0"), true);
  assert.strictEqual((await H.listEntries()).length, 0);
  assert.strictEqual(await H.clearAll(), true);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_guarded_reads_and_clear_all_delete_db(self):
        test_script = f"""
const fs = require("fs");
const assert = require("assert");

let openCount = 0;
let closeCount = 0;
let deleteCount = 0;
let dbExists = false;
const storeData = new Map();

const db = {{
  objectStoreNames: {{ contains: (n) => n === "history" }},
  createObjectStore: () => ({{ createIndex() {{}} }}),
  transaction() {{
    const store = {{
      put(val) {{
        const req = {{ onsuccess: null, result: val.key }};
        storeData.set(val.key, JSON.parse(JSON.stringify(val)));
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      get(key) {{
        const req = {{ onsuccess: null, result: storeData.get(key) }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      clear() {{
        const req = {{ onsuccess: null, result: undefined }};
        storeData.clear();
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
    }};
    const tx = {{ oncomplete: null, onerror: null, onabort: null, objectStore: () => store }};
    queueMicrotask(() => queueMicrotask(() => tx.oncomplete && tx.oncomplete()));
    return tx;
  }},
  close() {{
    closeCount += 1;
  }},
}};

const lsMap = new Map();
globalThis.window = {{
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
}};
globalThis.localStorage = globalThis.window.localStorage;
globalThis.indexedDB = {{
  databases: () => Promise.resolve(dbExists ? [{{ name: "miku_watch_history", version: 1 }}] : []),
  open() {{
    openCount += 1;
    dbExists = true;
    const req = {{ result: db, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null }};
    queueMicrotask(() => req.onsuccess && req.onsuccess());
    return req;
  }},
  deleteDatabase(name) {{
    assert.strictEqual(name, "miku_watch_history");
    deleteCount += 1;
    dbExists = false;
    const req = {{ onsuccess: null, onerror: null, onblocked: null }};
    queueMicrotask(() => req.onsuccess && req.onsuccess());
    return req;
  }},
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));

(async () => {{
  const H = window.MikuWatchHistory;
  H.setEnabled(true);

  assert.strictEqual(await H.getEntry("BV1xx411c7mD", 0), null);
  assert.strictEqual((await H.getEntriesByVids(["BV1xx411c7mD"])).size, 0);
  assert.strictEqual((await H.getEntriesByKeys(["BV1xx411c7mD:0"])).size, 0);
  assert.strictEqual(openCount, 0, "Enabled reads must not open IndexedDB when DB is absent");

  await H.saveProgress({{ vid: "BV1xx411c7mD", idx: 0, title: "Demo", duration: 100, position: 30 }});
  assert.strictEqual(openCount, 1);
  assert.strictEqual(lsMap.get(H.DB_EXISTS_MARKER_KEY), "1");

  await H.clearAll();
  assert.strictEqual(closeCount, 1, "clearAll must close the cached DB connection");
  assert.strictEqual(deleteCount, 1, "clearAll must call indexedDB.deleteDatabase");
  assert.strictEqual(lsMap.has(H.DB_EXISTS_MARKER_KEY), false);

  // Subsequent reads after clearAll must not recreate IndexedDB
  openCount = 0;
  assert.strictEqual(await H.getEntry("BV1xx411c7mD", 0), null);
  assert.strictEqual((await H.getEntriesByVids(["BV1xx411c7mD"])).size, 0);
  assert.strictEqual((await H.getEntriesByKeys(["BV1xx411c7mD:0"])).size, 0);
  assert.strictEqual(openCount, 0, "Reads after clearAll must not recreate IndexedDB");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_history_clear_dialog_overlay_scroll_lock_and_backdrop_close(self):
        html = HISTORY_HTML.read_text(encoding="utf-8")
        self.assertIn("modal_overlay.min.js", html)
        self.assertLess(html.index("modal_overlay.min.js"), html.index("history_page.min.js"))

        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const clearBtn = new MockEl("button");
const clearDialog = new MockEl("dialog", {{ rect: {{ left: 100, right: 300, top: 100, bottom: 250, width: 200, height: 150 }} }});
clearDialog.open = false;
clearDialog.showModal = function () {{ this.open = true; }};
clearDialog.close = function () {{
  if (!this.open) return;
  this.open = false;
  this.dispatchEvent(new Event("close"));
}};
const elements = {{
  "history-grid": new MockEl("div"),
  "history-pagination": new MockEl("div"),
  "history-scroll-sentinel": new MockEl("div"),
  "history-load-more-btn": new MockEl("button"),
  "history-empty-state": new MockEl("div"),
  "history-empty-title": new MockEl("h2"),
  "history-empty-desc": new MockEl("p"),
  "history-retention-notice": new MockEl("span"),
  "history-tab-count": new MockEl("span"),
  "history-clear-btn": clearBtn,
  "history-clear-dialog": clearDialog,
}};
const htmlEl = new MockEl("html");
const doc = Object.assign(new EventTarget(), {{
  documentElement: htmlEl,
  body: new MockEl("body"),
  getElementById: (id) => elements[id] || null,
  createElement: (t) => new MockEl(t),
  createDocumentFragment: () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }}),
}});
const win = Object.assign(new EventTarget(), {{
  document: doc,
  location: {{ search: "", hash: "", pathname: "/history" }},
  I18n: {{ t: (s) => s }},
  MikuWatchHistory: {{
    MIN_RESUME_SECONDS: 5,
    isEnabled: () => true,
    getRetention: () => "never",
    openDb: async () => ({{}}),
    purgeExpired: async () => {{}},
    listEntries: async () => [{{ key: "BV1aa411c001:0", vid: "BV1aa411c001", idx: 0, title: "Demo", author: "A", duration: 100, position: 20, progress: 20, completed: false, watchedAt: 1000 }}],
    clearAll: async () => {{}},
    buildVideoUrl: (v) => "/video/" + v,
    formatDuration: () => "0:00",
  }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HISTORY_PAGE_JS)!r}, "utf8"), ctx);

(async () => {{
  doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 20));

  clearBtn.dispatchEvent(new Event("click"));
  assert.strictEqual(clearDialog.open, true);
  assert.strictEqual(win.helpers.hasActiveOverlay(), true);
  assert.strictEqual(htmlEl.getAttribute("data-miku-scroll-locked"), "true");

  const zeroClick = new Event("click");
  Object.defineProperty(zeroClick, "target", {{ value: clearDialog }});
  zeroClick.clientX = 0;
  zeroClick.clientY = 0;
  clearDialog.dispatchEvent(zeroClick);
  assert.strictEqual(clearDialog.open, true);

  const insideClick = new Event("click");
  Object.defineProperty(insideClick, "target", {{ value: clearDialog }});
  insideClick.clientX = 150;
  insideClick.clientY = 150;
  clearDialog.dispatchEvent(insideClick);
  assert.strictEqual(clearDialog.open, true);

  const outsideClick = new Event("click");
  Object.defineProperty(outsideClick, "target", {{ value: clearDialog }});
  outsideClick.clientX = 20;
  outsideClick.clientY = 20;
  clearDialog.dispatchEvent(outsideClick);
  assert.strictEqual(clearDialog.open, false);
  assert.strictEqual(win.helpers.hasActiveOverlay(), false);
  assert.strictEqual(htmlEl.getAttribute("data-miku-scroll-locked"), null);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_watch_history_resume_cancellation_and_bfcache_cleanup(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ EventTarget }} = globalThis;

const win = new EventTarget();
let pagehideCount = 0;
const origAddWin = win.addEventListener.bind(win);
const origRemWin = win.removeEventListener.bind(win);
win.addEventListener = (type, fn, opts) => {{
  if (type === "pagehide") pagehideCount += 1;
  return origAddWin(type, fn, opts);
}};
win.removeEventListener = (type, fn, opts) => {{
  if (type === "pagehide") pagehideCount -= 1;
  return origRemWin(type, fn, opts);
}};

const savedPayloads = [];
let toastCalls = [];
let pendingResolvers = [];

win.MikuWatchHistory = {{
  isEnabled: () => true,
  isAutoResumeEnabled: () => true,
  hasExplicitTimestamp: () => false,
  purgeExpired: () => Promise.resolve(),
  shouldResume: (entry, dur) => Boolean(entry && entry.position > 5 && dur > 0),
  getEntry: (vid, idx) => new Promise((resolve) => pendingResolvers.push({{ vid, idx, resolve }})),
  saveProgress: (payload) => {{ savedPayloads.push(payload); return Promise.resolve(); }},
}};
win.MikuPlayerUI = {{
  showResumeToast: (pos, onRestart) => toastCalls.push({{ pos, onRestart }}),
}};

function makeVideo(readyState = 0) {{
  const v = new EventTarget();
  v.readyState = readyState;
  v.duration = 600;
  v.currentTime = 0;
  v.metaListeners = 0;
  const origAdd = v.addEventListener.bind(v);
  const origRem = v.removeEventListener.bind(v);
  v.addEventListener = (type, fn, opts) => {{
    if (type === "loadedmetadata") v.metaListeners += 1;
    return origAdd(type, fn, opts);
  }};
  v.removeEventListener = (type, fn, opts) => {{
    if (type === "loadedmetadata") v.metaListeners -= 1;
    return origRem(type, fn, opts);
  }};
  v.pause = () => {{}};
  return v;
}}

let currentVideo = null;
const ctx = {{
  window: win,
  document: {{
    addEventListener: () => {{}},
    getElementById: (id) => (id === "player" ? currentVideo : null),
  }},
  Event,
  EventTarget,
  URL,
  Promise,
  console,
  setTimeout,
  clearTimeout,
}};
vm.runInNewContext(fs.readFileSync({str(player_js)!r}, "utf8"), ctx);
const setupWatchHistoryAndResume = ctx.setupWatchHistoryAndResume;
const teardownMikuPlayerForBfcache = ctx.teardownMikuPlayerForBfcache;
const basePagehideCount = pagehideCount;

(async () => {{
  // 1. Re-init before first H.getEntry resolves: 0 leaked listeners, 0 stale seeks, 0 stale toasts
  const v1 = makeVideo(0);
  win.is_live = false;
  win.current_vid = "BV1OLD000001";
  win.idx = 0;
  win.video_meta = {{ title: "Old Video", duration: 600 }};
  setupWatchHistoryAndResume(v1);

  win.current_vid = "BV1NEW000002";
  win.idx = 0;
  win.video_meta = {{ title: "New Video", duration: 600 }};
  setupWatchHistoryAndResume(v1);

  assert.strictEqual(pendingResolvers.length, 2);
  pendingResolvers[0].resolve({{ position: 180, title: "Old Video" }});
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(v1.metaListeners, 0, "Stale lookup must not attach loadedmetadata listener");
  assert.strictEqual(v1.currentTime, 0, "Stale lookup must not seek");
  assert.strictEqual(toastCalls.length, 0, "Stale lookup must not show toast");

  // 2. Active lookup resolves and shows toast; switching video before clicking Start over blocks cross-video write
  pendingResolvers[1].resolve({{ position: 42, title: "New Video" }});
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(v1.metaListeners, 1);
  v1.dispatchEvent(new Event("loadedmetadata"));
  assert.strictEqual(v1.currentTime, 42);
  assert.strictEqual(toastCalls.length, 1);

  win.current_vid = "BV1THIRD0003";
  win.video_meta = {{ title: "Third Video", duration: 600 }};
  toastCalls[0].onRestart();
  assert.strictEqual(savedPayloads.length, 0, "Stale Start over must not write metadata for previous video");

  // 3. Bfcache teardown calls and clears _mikuHistoryCleanup, removing listeners and blocking late getEntry
  pendingResolvers = [];
  toastCalls = [];
  const v2 = makeVideo(1);
  currentVideo = v2;
  win.current_vid = "BV1BF0000001";
  win.idx = 0;
  win.video_meta = {{ title: "BF Video", duration: 600 }};
  setupWatchHistoryAndResume(v2);
  assert.strictEqual(pagehideCount - basePagehideCount, 1);
  assert.strictEqual(typeof win._mikuHistoryCleanup, "function");

  teardownMikuPlayerForBfcache();
  assert.strictEqual(win._mikuHistoryCleanup, null, "teardownMikuPlayerForBfcache must clear _mikuHistoryCleanup");
  assert.strictEqual(pagehideCount - basePagehideCount, 0, "teardownMikuPlayerForBfcache must remove pagehide listener");
  assert.strictEqual(v2.metaListeners, 0);

  pendingResolvers[0].resolve({{ position: 99, title: "BF Video" }});
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(v2.currentTime, 0, "Late getEntry after bfcache teardown must not seek");
  assert.strictEqual(toastCalls.length, 0, "Late getEntry after bfcache teardown must not show toast");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_pagehide_teardown_preserves_dash_and_flv_progress_and_guards_zero_overwrites(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const playerSrc = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const helpersSrc = fs.readFileSync({str(HELPERS_JS)!r}, "utf8");
const watchHistorySrc = fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8");

function createMockIndexedDB() {{
  const stores = new Map();
  function makeStore(name) {{
    if (!stores.has(name)) stores.set(name, new Map());
    const data = stores.get(name);
    return {{
      createIndex() {{}},
      put(val) {{
        const req = {{ onsuccess: null, result: val.key }};
        data.set(val.key, JSON.parse(JSON.stringify(val)));
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      get(key) {{
        const req = {{ onsuccess: null, result: data.has(key) ? JSON.parse(JSON.stringify(data.get(key))) : undefined }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      getAll() {{
        const req = {{ onsuccess: null, result: Array.from(data.values()).map((v) => JSON.parse(JSON.stringify(v))) }};
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      delete(key) {{
        const req = {{ onsuccess: null, result: undefined }};
        data.delete(key);
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
      clear() {{
        const req = {{ onsuccess: null, result: undefined }};
        data.clear();
        queueMicrotask(() => req.onsuccess && req.onsuccess());
        return req;
      }},
    }};
  }}
  const db = {{
    objectStoreNames: {{ contains: (n) => stores.has(n) }},
    createObjectStore: (n) => makeStore(n),
    transaction(name) {{
      const tx = {{ oncomplete: null, onerror: null, onabort: null, objectStore: () => makeStore(name) }};
      queueMicrotask(() => queueMicrotask(() => tx.oncomplete && tx.oncomplete()));
      return tx;
    }},
    close() {{}},
  }};
  return {{
    open() {{
      const req = {{ result: db, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null }};
      queueMicrotask(() => {{
        if (!stores.has("history") && req.onupgradeneeded) req.onupgradeneeded({{ target: req }});
        if (req.onsuccess) req.onsuccess();
      }});
      return req;
    }},
  }};
}}

function makeEnv() {{
  const lsMap = new Map();
  const win = new globalThis.EventTarget();
  let currentVideo = null;
  const doc = new globalThis.EventTarget();
  doc.title = "Test Video - MikuInvidious";
  doc.cookie = "";
  doc.getElementById = (id) => (id === "player" ? currentVideo : null);
  win.document = doc;
  win.location = {{ href: "http://localhost:8000/video/BV1xx411c7mD", search: "" }};
  win.localStorage = {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }};
  win.indexedDB = createMockIndexedDB();
  win.is_live = false;
  win.current_vid = "BV1xx411c7mD";
  win.idx = 0;
  win.video_meta = {{ title: "Test Video", duration: 600, author: "Miku", authorId: "39" }};
  const sandbox = {{
    window: win,
    document: doc,
    localStorage: win.localStorage,
    indexedDB: win.indexedDB,
    location: win.location,
    URL,
    URLSearchParams,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    console,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    queueMicrotask,
    Promise,
    Date,
    Number,
    Math,
    String,
    Boolean,
    Array,
    Object,
    Map,
    Set,
  }};
  sandbox.self = sandbox;
  sandbox.globalThis = sandbox;
  vm.runInNewContext(helpersSrc, sandbox);
  sandbox.helpers = win.helpers;
  sandbox.I18n = win.I18n;
  vm.runInNewContext(watchHistorySrc, sandbox);
  vm.runInNewContext(playerSrc, sandbox);
  win.MikuWatchHistory.setEnabled(true);
  return {{
    win,
    sandbox,
    setVideo(v) {{
      currentVideo = v;
    }},
  }};
}}

function makeVideo(time, duration, ended) {{
  const v = new globalThis.EventTarget();
  v.currentTime = time;
  v.duration = duration;
  v.ended = Boolean(ended);
  v.src = "blob:http://localhost/media";
  v.pause = () => {{}};
  v.removeAttribute = (attr) => {{
    if (attr === "src") v.src = "";
  }};
  v.load = () => {{
    v.currentTime = 0;
    v.duration = NaN;
    v.ended = false;
  }};
  return v;
}}

(async () => {{
  // 1. DASH mid-playback pagehide preserves timestamp
  const env1 = makeEnv();
  const v1 = makeVideo(185.4, 600, false);
  env1.setVideo(v1);
  env1.win.dashManager = {{ destroy: () => v1.load() }};
  env1.sandbox.setupWatchHistoryAndResume(v1);
  env1.win.dispatchEvent(new globalThis.Event("pagehide"));
  await new Promise((r) => setTimeout(r, 20));
  const rec1 = await env1.win.MikuWatchHistory.getEntry("BV1xx411c7mD", 0);
  assert.ok(rec1);
  assert.ok(Math.abs(rec1.position - 185.4) < 0.1, "Expected DASH position 185.4, got " + rec1.position);
  assert.strictEqual(rec1.completed, false);

  // 2. DASH completed pagehide preserves completed=true and full duration
  const env2 = makeEnv();
  const v2 = makeVideo(600, 600, true);
  env2.setVideo(v2);
  env2.win.dashManager = {{ destroy: () => v2.load() }};
  env2.sandbox.setupWatchHistoryAndResume(v2);
  env2.win.dispatchEvent(new globalThis.Event("pagehide"));
  await new Promise((r) => setTimeout(r, 20));
  const rec2 = await env2.win.MikuWatchHistory.getEntry("BV1xx411c7mD", 0);
  assert.ok(rec2);
  assert.strictEqual(rec2.completed, true);
  assert.strictEqual(rec2.position, 600);

  // 3. FLV mid-playback pagehide preserves timestamp
  const env3 = makeEnv();
  const v3 = makeVideo(240, 600, false);
  env3.setVideo(v3);
  env3.win.vodManager = {{ url: "http://localhost/flv", destroy: () => v3.load() }};
  env3.sandbox.setupWatchHistoryAndResume(v3);
  env3.win.dispatchEvent(new globalThis.Event("pagehide"));
  await new Promise((r) => setTimeout(r, 20));
  const rec3 = await env3.win.MikuWatchHistory.getEntry("BV1xx411c7mD", 0);
  assert.ok(rec3);
  assert.strictEqual(rec3.position, 240);
  assert.strictEqual(rec3.completed, false);

  // 4. buildWatchHistoryPayload returns null for unstarted/zeroed non-completed video even when meta.duration > 0
  const tornDown = makeVideo(0, NaN, false);
  assert.strictEqual(env3.sandbox.buildWatchHistoryPayload(tornDown, false), null);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)
