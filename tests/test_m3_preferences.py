# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import assert_node_script

ROOT = Path(__file__).resolve().parent.parent
PREF_HTML = ROOT / "templates" / "themes" / "modern" / "pref.html"
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
THEMES_JS = ROOT / "static" / "themes" / "modern" / "js" / "themes.js"
PREFERENCES_JS = ROOT / "static" / "themes" / "modern" / "js" / "preferences.js"
THEMES_MIN_JS = ROOT / "static" / "themes" / "modern" / "dist" / "js" / "themes.min.js"
BASE_HTML = ROOT / "templates" / "themes" / "modern" / "base.html"


class TestM3Preferences(unittest.TestCase):
    def test_preferences_page_has_color_palette_picker(self):
        html = PREF_HTML.read_text(encoding="utf-8")
        self.assertIn('id="m3-seed-picker"', html)
        self.assertIn('data-seed="#a85383"', html)
        self.assertIn('data-seed="#fb7299"', html)
        self.assertIn('data-seed="#00aeec"', html)
        self.assertIn('data-seed="#39c5bb"', html)
        self.assertIn('data-seed="#ff7a00"', html)

    def test_preferences_page_has_organized_headings_and_local_data_links(self):
        html = PREF_HTML.read_text(encoding="utf-8")
        for heading in (
            '{{ _("Theme Color") }}',
            '{{ _("Playback & Quality") }}',
            '{{ _("Language & Conversion") }}',
            '{{ _("Watch History (Local)") }}',
            '{{ _("Danmaku Filters") }}',
            '{{ _("Local Data & Backups") }}',
        ):
            self.assertIn(heading, html)
        self.assertIn('href="/history"', html)
        self.assertIn('href="/history?tab=subscriptions"', html)
        self.assertNotIn("data-sub-export-json", html)
        self.assertNotIn("data-sub-import-trigger", html)
        self.assertNotIn("subscriptions.min.js", html)

    def test_cookie_toggles_update_in_place_without_reload(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");

function makeClassList(initial = []) {{
  const set = new Set(initial);
  return {{
    add(...cls) {{ cls.forEach((c) => set.add(c)); }},
    remove(...cls) {{ cls.forEach((c) => set.delete(c)); }},
    toggle(c, force) {{
      if (force === undefined) {{
        if (set.has(c)) {{ set.delete(c); return false; }}
        set.add(c); return true;
      }}
      if (force) set.add(c); else set.delete(c);
      return !!force;
    }},
    contains(c) {{ return set.has(c); }},
  }};
}}

function makeElement(tagName, id = "") {{
  const listeners = new Map();
  const attrs = new Map();
  return {{
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    innerText: "",
    value: "",
    placeholder: "",
    title: "",
    type: "",
    childNodes: [],
    classList: makeClassList(),
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    dispatchEvent(evt) {{
      const list = listeners.get(evt.type) || [];
      for (const fn of list) fn(evt);
    }},
    click() {{
      this.dispatchEvent({{ type: "click", preventDefault() {{}} }});
    }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.has(k) ? attrs.get(k) : null; }},
  }};
}}

const storageMap = new Map();
const localStorageMock = new Proxy(
  {{
    getItem(k) {{ return storageMap.has(k) ? storageMap.get(k) : null; }},
    setItem(k, v) {{ storageMap.set(k, String(v)); }},
    removeItem(k) {{ storageMap.delete(k); }},
  }},
  {{
    get(target, prop) {{
      if (prop in target) return target[prop];
      return storageMap.get(String(prop));
    }},
    set(target, prop, value) {{
      storageMap.set(String(prop), String(value));
      return true;
    }},
  }}
);

const elements = new Map();
for (const id of [
  "toggle_opencc",
  "toggle_search_opencc",
  "toggle_best_audio",
  "toggle_lock_video",
]) {{
  elements.set(id, makeElement("button", id));
}}
const searchbox = makeElement("input", "searchbox");
elements.set("searchbox", searchbox);
const searchForm = makeElement("form");

const textNode = {{ nodeType: 3, nodeValue: "简体文本" }};
const submitInput = makeElement("input");
submitInput.type = "submit";
submitInput.value = "提交按钮";
const titledDiv = makeElement("div");
titledDiv.title = "标题提示";
titledDiv.placeholder = "搜索提示";
titledDiv.childNodes = [textNode];
const body = makeElement("body");
body.childNodes = [titledDiv, submitInput];

let cookieStore = "";
let reloadCalls = 0;
let observerObserveCalls = 0;
let observerDisconnectCalls = 0;

class FakeMutationObserver {{
  constructor(cb) {{ this.cb = cb; }}
  observe() {{ observerObserveCalls += 1; }}
  disconnect() {{ observerDisconnectCalls += 1; }}
}}

const context = {{
  console,
  setTimeout,
  clearTimeout,
  Promise,
  Node: {{ TEXT_NODE: 3, ELEMENT_NODE: 1 }},
  MutationObserver: FakeMutationObserver,
  localStorage: localStorageMock,
  I18n: {{ t(s) {{ return s; }} }},
  location: {{
    protocol: "https:",
    href: "https://example.test/preferences",
    reload() {{ reloadCalls += 1; }},
    replace() {{}},
  }},
  addEventListener() {{}},
  document: {{
    readyState: "complete",
    documentElement: {{
      lang: "zh-CN",
      classList: makeClassList(["dark"]),
    }},
    body,
    head: {{ appendChild() {{}} }},
    get cookie() {{ return cookieStore; }},
    set cookie(val) {{
      const pair = String(val).split(";")[0];
      const eq = pair.indexOf("=");
      const k = pair.slice(0, eq);
      const v = pair.slice(eq + 1);
      const map = new Map(
        cookieStore
          .split(";")
          .map((s) => s.trim())
          .filter(Boolean)
          .map((s) => {{
            const i = s.indexOf("=");
            return [s.slice(0, i), s.slice(i + 1)];
          }})
      );
      if (/max-age=0/i.test(String(val))) map.delete(k);
      else map.set(k, v);
      cookieStore = Array.from(map.entries()).map(([mk, mv]) => mk + "=" + mv).join("; ");
    }},
    getElementById(id) {{ return elements.get(id) || null; }},
    querySelector(sel) {{
      if (sel === 'form[action="/search"]') return searchForm;
      return null;
    }},
    querySelectorAll() {{ return []; }},
    addEventListener() {{}},
    createElement(tag) {{ return makeElement(tag); }},
  }},
}};
context.window = context;
context.globalThis = context;
context.OpenCC = {{
  Converter({{ from, to }}) {{
    if (from === "cn" && to === "twp") {{
      return (s) => "TW:" + s;
    }}
    if (from === "tw" && to === "cn") {{
      return (s) => "CN:" + s;
    }}
    return (s) => s;
  }},
}};

vm.createContext(context);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), context);
vm.runInContext(fs.readFileSync({str(THEMES_JS)!r}, "utf8"), context);
vm.runInContext(fs.readFileSync({str(PREFERENCES_JS)!r}, "utf8"), context);

(async () => {{
  const bestAudio = elements.get("toggle_best_audio");
  assert.strictEqual(bestAudio.getAttribute("aria-checked"), "true");
  assert.strictEqual(bestAudio.innerText, "On");
  assert.strictEqual(bestAudio.classList.contains("is-on"), true);

  bestAudio.click();
  assert.strictEqual(bestAudio.getAttribute("aria-checked"), "false");
  assert.strictEqual(bestAudio.innerText, "Off");
  assert.strictEqual(bestAudio.classList.contains("is-on"), false);
  assert.strictEqual(context.helpers.readClientBoolPref("best_audio", true), false);
  assert.strictEqual(storageMap.get("best_audio"), "0");
  assert.ok(!cookieStore.includes("best_audio=0"), "best_audio must not be written to cookies");
  assert.strictEqual(reloadCalls, 0);

  const lockVideo = elements.get("toggle_lock_video");
  assert.strictEqual(lockVideo.getAttribute("aria-checked"), "false");
  lockVideo.click();
  assert.strictEqual(lockVideo.getAttribute("aria-checked"), "true");
  assert.strictEqual(lockVideo.innerText, "On");
  assert.strictEqual(context.helpers.readClientBoolPref("lock_video", false), true);
  assert.strictEqual(storageMap.get("lock_video"), "1");
  assert.ok(!cookieStore.includes("lock_video=1"), "lock_video must not be written to cookies");
  assert.strictEqual(reloadCalls, 0);

  // Legacy cookie migration: reading a legacy cookie migrates to localStorage and expires cookie
  storageMap.delete("lock_video");
  cookieStore = "lock_video=1";
  assert.strictEqual(context.helpers.readClientBoolPref("lock_video", false), true);
  assert.strictEqual(storageMap.get("lock_video"), "1");
  assert.ok(!cookieStore.includes("lock_video=1"), "legacy lock_video cookie must be expired after migration");

  const openccBtn = elements.get("toggle_opencc");
  openccBtn.click();
  await Promise.resolve();
  await Promise.resolve();
  assert.strictEqual(openccBtn.getAttribute("aria-checked"), "true");
  assert.strictEqual(textNode.nodeValue, "TW:简体文本");
  assert.strictEqual(submitInput.value, "TW:提交按钮");
  assert.strictEqual(titledDiv.title, "TW:标题提示");
  assert.strictEqual(titledDiv.placeholder, "TW:搜索提示");
  assert.strictEqual(context.document.documentElement.lang, "zh-Hant");
  assert.strictEqual(observerObserveCalls, 1);

  openccBtn.click();
  assert.strictEqual(openccBtn.getAttribute("aria-checked"), "false");
  assert.strictEqual(textNode.nodeValue, "简体文本");
  assert.strictEqual(submitInput.value, "提交按钮");
  assert.strictEqual(titledDiv.title, "标题提示");
  assert.strictEqual(titledDiv.placeholder, "搜索提示");
  assert.strictEqual(context.document.documentElement.lang, "zh-CN");
  assert.strictEqual(observerDisconnectCalls, 1);

  const searchOpenccBtn = elements.get("toggle_search_opencc");
  searchbox.value = "繁體關鍵字";
  searchForm.dispatchEvent({{ type: "submit", preventDefault() {{}} }});
  assert.strictEqual(searchbox.value, "繁體關鍵字");

  searchOpenccBtn.click();
  await Promise.resolve();
  await Promise.resolve();
  searchForm.dispatchEvent({{ type: "submit", preventDefault() {{}} }});
  assert.strictEqual(searchbox.value, "CN:繁體關鍵字");

  searchOpenccBtn.click();
  searchbox.value = "保持原樣";
  searchForm.dispatchEvent({{ type: "submit", preventDefault() {{}} }});
  assert.strictEqual(searchbox.value, "保持原樣");
  assert.strictEqual(reloadCalls, 0);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_init_preferences_binds_ui_listeners_when_local_storage_quota_exceeded(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");

function makeElement(id) {{
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  return {{
    id,
    innerText: "",
    textContent: "",
    value: "",
    classList: {{
      add(...c) {{ c.forEach((x) => classes.add(x)); }},
      remove(...c) {{ c.forEach((x) => classes.delete(x)); }},
      toggle(c, f) {{ if (f === undefined ? !classes.has(c) : f) classes.add(c); else classes.delete(c); }},
      contains(c) {{ return classes.has(c); }},
    }},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    dispatchEvent(evt) {{
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    }},
    click() {{ this.dispatchEvent({{ type: "click", preventDefault() {{}} }}); }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.has(k) ? attrs.get(k) : null; }},
    listenerCount(type) {{ return (listeners.get(type) || []).length; }},
  }};
}}

const themeBtn = makeElement("theme-toggle-btn");
themeBtn.children = [makeElement("i")];
const cookieWrites = [];
const searchForm = makeElement("form");
const doc = {{
  readyState: "complete",
  documentElement: makeElement("html"),
  body: makeElement("body"),
  get cookie() {{ return ""; }},
  set cookie(v) {{ cookieWrites.push(v); }},
  getElementById(id) {{ return id === "toggle_theme" ? themeBtn : null; }},
  querySelector(sel) {{ return sel === 'form[action="/search"]' ? searchForm : null; }},
  querySelectorAll() {{ return []; }},
  addEventListener() {{}},
}};

const win = {{
  matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
  addEventListener() {{}},
  location: {{ protocol: "https:", pathname: "/video/BV1test", reload() {{}} }},
}};

const quotaLocalStorage = {{
  getItem() {{ return null; }},
  setItem() {{
    const e = new Error("The quota has been exceeded.");
    e.name = "QuotaExceededError";
    throw e;
  }},
  removeItem() {{}},
}};

const ctx = {{
  console: {{ info() {{}}, warn() {{}}, error() {{}}, log() {{}} }},
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  JSON,
  encodeURIComponent,
  decodeURIComponent,
  document: doc,
  window: win,
  location: win.location,
  addEventListener: win.addEventListener,
  localStorage: quotaLocalStorage,
  I18n: {{ t: (s) => s }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
ctx.helpers = ctx.window.helpers;
vm.runInNewContext(fs.readFileSync({str(THEMES_JS)!r}, "utf8"), ctx);

assert.ok(themeBtn.listenerCount("click") > 0, "toggle_theme click listener must be bound");
assert.ok(searchForm.listenerCount("submit") > 0, "searchForm submit listener must be bound inside initPreferences");
assert.strictEqual(cookieWrites.length, 0, "initPreferences must not write fallback cookies on QuotaExceededError");
"""
        assert_node_script(self, script)

    def test_preferences_script_is_route_scoped_and_themes_has_zero_dead_lookups(self):
        pref_html = PREF_HTML.read_text(encoding="utf-8")
        base_html = BASE_HTML.read_text(encoding="utf-8")
        self.assertIn("/static/themes/modern/dist/js/preferences.min.js?v={{ asset_version }}", pref_html)
        self.assertNotIn("preferences.min.js", base_html)

        self.assertLess(
            THEMES_MIN_JS.stat().st_size,
            13_000,
            f"Expected themes.min.js under 13 KB after extracting preferences.js, got {THEMES_MIN_JS.stat().st_size} B",
        )

        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");

const lookedUpIds = [];
const doc = {{
  readyState: "complete",
  documentElement: {{
    lang: "en",
    classList: {{ add() {{}}, remove() {{}}, contains() {{ return false; }}, toggle() {{}} }},
  }},
  body: {{ childNodes: [] }},
  cookie: "",
  getElementById(id) {{
    lookedUpIds.push(id);
    return null;
  }},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
  addEventListener() {{}},
}};

const win = {{
  location: {{ protocol: "https:", hostname: "miku.example", pathname: "/" }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
  addEventListener() {{}},
}};

const ctx = vm.createContext({{
  console,
  document: doc,
  window: win,
  location: win.location,
  addEventListener: win.addEventListener,
  localStorage: {{ getItem: () => null, setItem() {{}}, removeItem() {{}} }},
  I18n: {{ t: (s) => s }},
  Node: {{ TEXT_NODE: 3, ELEMENT_NODE: 1 }},
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
ctx.helpers = win.helpers;
vm.runInContext(fs.readFileSync({str(THEMES_JS)!r}, "utf8"), ctx);

const prefOnlyIds = [
  "toggle_opencc",
  "toggle_search_opencc",
  "toggle_best_audio",
  "toggle_lock_video",
  "toggle_watch_history",
  "toggle_auto_resume",
  "preferred_codec_dropdown",
  "live_backend_dropdown",
  "bili_locale_dropdown",
  "history_retention_dropdown",
  "m3-theme-mode-group",
  "m3-seed-picker",
  "danmaku-keyword-form",
];
for (const id of prefOnlyIds) {{
  assert.ok(!lookedUpIds.includes(id), "themes.js must not look up preferences-only ID: " + id);
}}
assert.ok(win.MikuThemes && typeof win.MikuThemes.setThemeModeSync === "function");
"""
        assert_node_script(self, script)

    def test_ring_offset_colors_match_surfaces(self):
        base_html = BASE_HTML.read_text(encoding="utf-8")
        self.assertIn("focus:ring-offset-background", base_html)

        tw_css = (ROOT / "static" / "themes" / "modern" / "css" / "tailwind-input.css").read_text(encoding="utf-8")
        self.assertIn('[class*="ring-offset-"]', tw_css)
        self.assertIn("--tw-ring-offset-color: var(--md-sys-color-surface);", tw_css)

        pref_js = PREFERENCES_JS.read_text(encoding="utf-8")
        self.assertGreaterEqual(pref_js.count("ring-offset-surface-container"), 2)

    def test_cookie_dropdowns_do_not_respawn_and_expire_default_cookies(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");

function runPreferencesEnv({{ initialCookies = "", initialLs = {{}}, defaultBiliLocale = "off" }} = {{}}) {{
  const storageMap = new Map(Object.entries(initialLs));
  const localStorageMock = {{
    getItem(k) {{ return storageMap.has(k) ? storageMap.get(k) : null; }},
    setItem(k, v) {{ storageMap.set(k, String(v)); }},
    removeItem(k) {{ storageMap.delete(k); }},
  }};

  let cookieStore = initialCookies;
  const cookieWrites = [];
  const dropdownConfigs = new Map();

  const biliLocaleEl = {{
    id: "bili_locale_dropdown",
    dataset: {{ defaultBiliLocale }},
  }};

  const doc = {{
    readyState: "complete",
    documentElement: {{
      lang: "en",
      classList: {{ add() {{}}, remove() {{}}, contains() {{ return false; }}, toggle() {{}} }},
    }},
    body: {{ childNodes: [] }},
    get cookie() {{ return cookieStore; }},
    set cookie(val) {{
      cookieWrites.push(String(val));
      const pair = String(val).split(";")[0];
      const eq = pair.indexOf("=");
      const k = pair.slice(0, eq);
      const v = pair.slice(eq + 1);
      const map = new Map(
        cookieStore
          .split(";")
          .map((s) => s.trim())
          .filter(Boolean)
          .map((s) => {{
            const i = s.indexOf("=");
            return [s.slice(0, i), s.slice(i + 1)];
          }})
      );
      if (/max-age=0/i.test(String(val))) map.delete(k);
      else map.set(k, v);
      cookieStore = Array.from(map.entries()).map(([mk, mv]) => mk + "=" + mv).join("; ");
    }},
    getElementById(id) {{
      if (id === "bili_locale_dropdown") return biliLocaleEl;
      return null;
    }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
    addEventListener() {{}},
  }};

  const ctx = {{
    console,
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    JSON,
    encodeURIComponent,
    decodeURIComponent,
    setTimeout,
    clearTimeout,
    document: doc,
    location: {{ protocol: "https:", hostname: "miku.example", pathname: "/preferences" }},
    localStorage: localStorageMock,
    I18n: {{ t: (s) => s }},
    Node: {{ TEXT_NODE: 3, ELEMENT_NODE: 1 }},
    addEventListener() {{}},
    matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
  }};
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
  ctx.helpers = ctx.window.helpers;
  ctx.window.helpers.initM3Dropdown = (cfg) => {{
    dropdownConfigs.set(cfg.dropdownId, cfg);
  }};
  vm.runInContext(fs.readFileSync({str(THEMES_JS)!r}, "utf8"), ctx);
  vm.runInContext(fs.readFileSync({str(PREFERENCES_JS)!r}, "utf8"), ctx);

  return {{
    storageMap,
    cookieWrites,
    getCookieStore: () => cookieStore,
    dropdownConfigs,
  }};
}}

// 1. Cleared cookies with stale localStorage must NOT respawn cookies on load
const env1 = runPreferencesEnv({{
  initialCookies: "",
  initialLs: {{
    preferred_codec: encodeURIComponent(JSON.stringify("hevc")),
    live_backend: encodeURIComponent(JSON.stringify("hls")),
    bili_locale: encodeURIComponent(JSON.stringify("ja")),
  }},
  defaultBiliLocale: "off",
}});
assert.strictEqual(env1.cookieWrites.length, 0, "Passive load must not respawn cookies from stale localStorage");
assert.strictEqual(env1.dropdownConfigs.get("preferred_codec_dropdown").initialValue, "auto");
assert.strictEqual(env1.dropdownConfigs.get("live_backend_dropdown").initialValue, "auto");
assert.strictEqual(env1.dropdownConfigs.get("bili_locale_dropdown").initialValue, "off");

// 2. Selecting non-default writes cookie & storage; reverting preferred_codec/live_backend to auto clears both
env1.dropdownConfigs.get("preferred_codec_dropdown").onChange("hevc");
assert.ok(env1.getCookieStore().includes("preferred_codec=hevc"));
assert.strictEqual(env1.storageMap.has("preferred_codec"), true);

env1.dropdownConfigs.get("preferred_codec_dropdown").onChange("auto");
assert.ok(!env1.getCookieStore().includes("preferred_codec="), "Reverting preferred_codec to auto must expire cookie");
assert.strictEqual(env1.storageMap.has("preferred_codec"), false, "Reverting preferred_codec to auto must clear storage");
const lastCodecWrite = env1.cookieWrites[env1.cookieWrites.length - 1];
assert.ok(lastCodecWrite.includes("preferred_codec="), "Clear write targets preferred_codec");
assert.ok(/max-age=0/i.test(lastCodecWrite), "Clear write sets max-age=0");
assert.ok(lastCodecWrite.includes("path=/"), "Clear write sets path=/");
assert.ok(lastCodecWrite.includes("SameSite=Lax"), "Clear write sets SameSite=Lax");
assert.ok(lastCodecWrite.includes("Secure"), "Clear write sets Secure on https");

env1.dropdownConfigs.get("live_backend_dropdown").onChange("hls");
assert.ok(env1.getCookieStore().includes("live_backend=hls"));
env1.dropdownConfigs.get("live_backend_dropdown").onChange("auto");
assert.ok(!env1.getCookieStore().includes("live_backend="), "Reverting live_backend to auto must expire cookie");
assert.strictEqual(env1.storageMap.has("live_backend"), false, "Reverting live_backend to auto must clear storage");

// Reverting bili_locale to off when server default is off also expires cookie
env1.dropdownConfigs.get("bili_locale_dropdown").onChange("en");
assert.ok(env1.getCookieStore().includes("bili_locale=en"));
env1.dropdownConfigs.get("bili_locale_dropdown").onChange("off");
assert.ok(!env1.getCookieStore().includes("bili_locale="), "Reverting bili_locale to off with off default expires cookie");
assert.strictEqual(env1.storageMap.has("bili_locale"), false);

// 3. Selecting bili_locale=off with non-off server default MUST persist cookie so it overrides default
const env2 = runPreferencesEnv({{
  initialCookies: "",
  defaultBiliLocale: "zh-hans",
}});
assert.strictEqual(env2.cookieWrites.length, 0);
assert.strictEqual(env2.dropdownConfigs.get("bili_locale_dropdown").initialValue, "zh-hans");
env2.dropdownConfigs.get("bili_locale_dropdown").onChange("off");
assert.ok(env2.getCookieStore().includes("bili_locale=off"), "bili_locale=off must persist when server default is non-off");
assert.strictEqual(env2.storageMap.has("bili_locale"), true);
"""
        assert_node_script(self, script)
