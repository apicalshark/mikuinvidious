# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE_HTML = ROOT / "templates" / "themes" / "modern" / "base.html"
PREF_HTML = ROOT / "templates" / "themes" / "modern" / "pref.html"
HISTORY_HTML = ROOT / "templates" / "themes" / "modern" / "history.html"
VIDEO_HTML = ROOT / "templates" / "themes" / "modern" / "video.html"
WATCH_HISTORY_JS = ROOT / "static" / "themes" / "modern" / "js" / "watch_history.js"
HISTORY_PAGE_JS = ROOT / "static" / "themes" / "modern" / "js" / "history_page.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"


def _find_node() -> str | None:
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    return node_bin


class WatchHistoryRouteAndTemplateTests(unittest.IsolatedAsyncioTestCase):
    async def test_history_route_returns_200_without_history_cookies(self):
        from miku.app import app

        client = app.test_client()
        resp = await client.get("/history")
        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("watch_history.min.js", body)
        self.assertIn("history_page.min.js", body)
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
        self.assertIn("watch_history.min.js", html)
        self.assertNotIn('"authorAvatar"', html)
        self.assertNotIn('"thumbnail"', html)
        self.assertNotIn("data-avatar=", html)


class WatchHistoryBehaviorTests(unittest.TestCase):
    def test_watch_history_store_resume_retention_import_and_fallback(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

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

eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));
const H = window.MikuWatchHistory;

(async () => {{
  const now = Date.now();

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
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_player_ui_throttled_progress_and_resume_toast(self):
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
    this.style = {{}};
    this.textContent = "";
    this.children = [];
    this.parentNode = null;
    this.classList = {{
      _set: new Set(),
      add(...c) {{ c.forEach((x) => this._set.add(x)); }},
      remove(...c) {{ c.forEach((x) => this._set.delete(x)); }},
      toggle(c, force) {{
        if (force === undefined) {{
          if (this._set.has(c)) this._set.delete(c); else this._set.add(c);
        }} else if (force) {{
          this._set.add(c);
        }} else {{
          this._set.delete(c);
        }}
      }},
      contains(c) {{ return this._set.has(c); }},
    }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  appendChild(child) {{
    child.parentNode = this;
    this.children.push(child);
    return child;
  }}
  remove() {{
    if (this.parentNode) {{
      this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
      this.parentNode = null;
    }}
  }}
  querySelector() {{ return null; }}
  querySelectorAll() {{ return []; }}
  contains() {{ return false; }}
}}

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
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_history_page_renders_zero_img_tags_and_no_proxy_pic(self):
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
    this.textContent = "";
    this.className = "";
    this.children = [];
    this.parentNode = null;
    this.hidden = false;
    this.value = "";
    this.classList = {{
      _set: new Set(),
      add(...c) {{ c.forEach((x) => this._set.add(x)); }},
      remove(...c) {{ c.forEach((x) => this._set.delete(x)); }},
      toggle(c, force) {{
        if (force === undefined) {{
          if (this._set.has(c)) this._set.delete(c); else this._set.add(c);
        }} else if (force) {{
          this._set.add(c);
        }} else {{
          this._set.delete(c);
        }}
      }},
      contains(c) {{ return this._set.has(c); }},
    }};
  }}
  set innerHTML(val) {{
    if (val === "") this.children = [];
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
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
