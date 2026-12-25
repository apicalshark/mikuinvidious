# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
MACROS_HTML = ROOT / "templates" / "macros.html"
PREF_HTML = ROOT / "templates" / "themes" / "modern" / "pref.html"
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
PLAYER_UI_MENUS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
THEMES_JS = ROOT / "static" / "themes" / "modern" / "js" / "themes.js"
PREFERENCES_JS = ROOT / "static" / "themes" / "modern" / "js" / "preferences.js"
DANMAKU_MIN_JS = ROOT / "static" / "danmakujs" / "danmaku.min.js"


class DanmakuPopoverAndBlocklistTests(unittest.TestCase):
    def test_templates_contain_danmaku_settings_and_preferences_blocklist(self):
        macros = MACROS_HTML.read_text(encoding="utf-8")
        self.assertNotIn('id="danmaku-settings-btn"', macros)
        self.assertNotIn('id="danmaku-popover"', macros)
        self.assertIn('id="danmaku-toggle"', macros)
        self.assertIn('id="quality-menu"', macros)
        self.assertIn("data-mobile-danmaku-settings-row", macros)

        player_ui = PLAYER_UI_JS.read_text(encoding="utf-8") + "\n" + PLAYER_UI_MENUS_JS.read_text(encoding="utf-8")
        self.assertIn("danmaku-settings", player_ui)
        self.assertIn("danmaku-opacity-slider", player_ui)
        self.assertIn("data-dm-area", player_ui)
        self.assertIn("data-dm-speed", player_ui)
        self.assertIn("data-dm-size", player_ui)
        self.assertIn("data-dm-type", player_ui)
        self.assertIn("/preferences#danmaku-blocklist", player_ui)

        pref = PREF_HTML.read_text(encoding="utf-8")
        self.assertIn('id="danmaku-blocklist"', pref)
        self.assertIn('id="danmaku-keyword-form"', pref)
        self.assertIn('id="danmaku-keyword-input"', pref)
        self.assertIn('id="danmaku-keyword-list"', pref)
        self.assertIn('id="danmaku-keyword-clear"', pref)

    def test_danmaku_popover_migration_filtering_and_keyboard_a11y(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const dmOpts = {{ offsetWidth: 320, offsetHeight: 200, rect: {{ left: 0, right: 640, top: 0, bottom: 360, width: 640, height: 360 }} }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, dmOpts); }};
Object.setPrototypeOf(MockEl.prototype, BaseMockEl.prototype);

const store = new Map([["miku_danmaku_size", "1.25"]]);
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
}};

const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
doc.fullscreenElement = null;
doc.pictureInPictureEnabled = false;
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.window = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
}});

const root = new MockEl("div");
const bottomBar = new MockEl("div");
const scrubber = new MockEl("div");
scrubber.getBoundingClientRect = () => ({{ left: 10, right: 630, top: 292, bottom: 312, width: 620, height: 20 }});
const settingsBtn = new MockEl("button");
settingsBtn.getBoundingClientRect = () => ({{ left: 520, right: 560, top: 316, bottom: 356, width: 40, height: 40 }});
const settingsMenu = new MockEl("div");
settingsMenu.setAttribute("role", "menu");
const settingsList = new MockEl("div");
settingsMenu.appendChild(settingsList);

root.appendChild(bottomBar);
root.appendChild(scrubber);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);

const rootMap = {{
  "[data-skin-bottom]": bottomBar,
  "[data-scrubber]": scrubber,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
}};
root.querySelector = (sel) => rootMap[sel] || null;
root.querySelectorAll = () => [];

const video = new MockEl("video");
video.duration = 120;
video.currentTime = 10;
video.paused = true;
video.ended = false;
video.volume = 1;
video.muted = false;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

const migrated = window.MikuPlayerUI.getDanmakuSettings();
if (migrated.size !== "1.25") {{
  throw new Error("Expected legacy miku_danmaku_size '1.25' to migrate, got: " + migrated.size);
}}
if (!store.has("miku_danmaku_settings")) {{
  throw new Error("Expected migrated settings to persist under miku_danmaku_settings");
}}

const clickEvt = () => {{
  const e = new Event("click");
  e.stopPropagation = () => {{}};
  return e;
}};

settingsBtn.dispatchEvent(clickEvt());
if (settingsBtn.getAttribute("aria-expanded") !== "true") {{
  throw new Error("Expected settings menu to open");
}}
const mainView = settingsList.querySelector("[data-menu-view]:not([hidden])");
const dmNavBtn = mainView.querySelectorAll("button:not(:disabled)")[0];
dmNavBtn.dispatchEvent(clickEvt());
const dmView = settingsList.querySelector("[data-menu-view]:not([hidden])");
if (!dmView || dmView.dataset.menuView !== "danmaku-settings") {{
  throw new Error("Expected danmaku-settings submenu to open inside #quality-menu");
}}

const opacitySlider = dmView.querySelector("[data-danmaku-opacity-slider]");
const opacityValue = dmView.querySelector("[data-danmaku-opacity-value]");
const keywordInput = dmView.querySelector("#danmaku-settings-keyword-input");
if (!keywordInput) {{
  throw new Error("Expected #danmaku-settings-keyword-input inside danmaku-settings submenu");
}}
const areaBtns = dmView.querySelectorAll("button[data-dm-area]");
const speedBtns = dmView.querySelectorAll("button[data-dm-speed]");
const typeBtns = dmView.querySelectorAll("button[data-dm-type]");

let dmToggled = false;
window.dm = {{}};
window.toggleDanmaku = () => {{ dmToggled = true; }};
const dKey = new Event("keydown", {{ cancelable: true }});
dKey.key = "d";
Object.defineProperty(dKey, "target", {{ value: opacitySlider }});
doc.dispatchEvent(dKey);
if (dmToggled || dKey.defaultPrevented) {{
  throw new Error("Expected D shortcut to be blocked while focus is inside settings menu");
}}

opacitySlider.focus();
for (const shiftKey of [false, true]) {{
  const tabKey = new Event("keydown", {{ cancelable: true }});
  tabKey.key = "Tab";
  tabKey.shiftKey = shiftKey;
  Object.defineProperty(tabKey, "target", {{ value: opacitySlider }});
  settingsMenu.dispatchEvent(tabKey);
  if (settingsBtn.getAttribute("aria-expanded") !== "true" || tabKey.defaultPrevented) {{
    throw new Error("Expected Tab/Shift+Tab inside danmaku-settings submenu not to close or block settings menu");
  }}
}}

for (const keyName of ["ArrowUp", "ArrowDown"]) {{
  opacitySlider.focus();
  const arrowKey = new Event("keydown", {{ cancelable: true }});
  arrowKey.key = keyName;
  Object.defineProperty(arrowKey, "target", {{ value: opacitySlider }});
  settingsMenu.dispatchEvent(arrowKey);
  if (arrowKey.defaultPrevented || doc.activeElement !== opacitySlider) {{
    throw new Error("Expected " + keyName + " on opacity slider not to be hijacked");
  }}
}}

for (const keyName of ["Home", "End"]) {{
  keywordInput.focus();
  const navKey = new Event("keydown", {{ cancelable: true }});
  navKey.key = keyName;
  Object.defineProperty(navKey, "target", {{ value: keywordInput }});
  settingsMenu.dispatchEvent(navKey);
  if (navKey.defaultPrevented || doc.activeElement !== keywordInput) {{
    throw new Error("Expected " + keyName + " on keyword input not to be hijacked");
  }}
}}

const events = [];
window.MikuPlayerUI.onDanmakuSettingsChange((cfg, reason) => events.push({{ reason, cfg }}));

opacitySlider.value = "65";
opacitySlider.dispatchEvent(new Event("input"));
if (opacityValue.textContent !== "65%" || window.MikuPlayerUI.getDanmakuSettings().opacity !== 65) {{
  throw new Error("Expected opacity update to 65%");
}}

areaBtns[1].dispatchEvent(clickEvt());
if (window.MikuPlayerUI.getDanmakuSettings().area !== 50 || areaBtns[1].getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected display area update to 50%");
}}

speedBtns[2].dispatchEvent(clickEvt());
if (window.MikuPlayerUI.getDanmakuSettings().speed !== "fast" || window.MikuPlayerUI.getDanmakuSpeedPx() !== 216) {{
  throw new Error("Expected scroll speed update to fast (216)");
}}

typeBtns[1].dispatchEvent(clickEvt());
typeBtns[3].dispatchEvent(clickEvt());
const cfg = window.MikuPlayerUI.updateDanmakuSettings({{ keywords: ["Spoiler", "  spam  ", "spoiler"] }}, "filter");
if (cfg.keywords.length !== 2) {{
  throw new Error("Expected deduplicated keywords, got: " + JSON.stringify(cfg.keywords));
}}

if (!window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "hello", mode: "rtl", style: {{ color: "#ffffff" }} }})) {{
  throw new Error("Expected normal white scrolling comment to pass");
}}
if (window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "top msg", mode: "top", style: {{ color: "#ffffff" }} }})) {{
  throw new Error("Expected top comment to be filtered out");
}}
if (window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "pink msg", mode: "rtl", style: {{ color: "#fb7299" }} }})) {{
  throw new Error("Expected colored comment to be filtered out");
}}
if (window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "HUGE SPOILER HERE", mode: "rtl", style: {{ color: "#ffffff" }} }})) {{
  throw new Error("Expected keyword match to be filtered case-insensitively");
}}

const Danmaku = require({str(DANMAKU_MIN_JS)!r});
const dmMedia = new MockEl("video");
dmMedia.paused = true;
dmMedia.currentTime = 0;
window.dm = new Danmaku({{ media: dmMedia, comments: [] }});
window.MikuPlayerUI.applyDanmakuScale(window.dm);
window.dm.emit({{ text: "this is SPAM!", mode: "rtl", style: {{ color: "#ffffff" }} }});
window.dm.emit({{ text: "allowed live comment", mode: "rtl", style: {{ color: "#ffffff" }} }});
if (window.dm.comments.length !== 1 || window.dm.comments[0].text !== "allowed live comment") {{
  throw new Error("Expected wrapped Danmaku.emit to filter blocked live comments, got: " + JSON.stringify(window.dm.comments));
}}

opacitySlider.focus();
const escEvt = new Event("keydown", {{ cancelable: true }});
escEvt.key = "Escape";
Object.defineProperty(escEvt, "target", {{ value: opacitySlider }});
doc.dispatchEvent(escEvt);
if (settingsBtn.getAttribute("aria-expanded") !== "false" || doc.activeElement !== settingsBtn) {{
  throw new Error("Expected Escape to close settings menu and restore focus to trigger button");
}}

settingsBtn.dispatchEvent(clickEvt());
const mainTabEvt = new Event("keydown", {{ cancelable: true }});
mainTabEvt.key = "Tab";
Object.defineProperty(mainTabEvt, "target", {{ value: settingsMenu }});
settingsMenu.dispatchEvent(mainTabEvt);
if (settingsBtn.getAttribute("aria-expanded") !== "false") {{
  throw new Error("Expected Tab on main settings menu view to close settings menu");
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_preferences_keyword_blocklist_ui_behavior(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const store = new Map([["miku_danmaku_settings", JSON.stringify({{ opacity: 75, area: 50, keywords: [] }})]]);
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
}};

const form = new MockEl("form");
const input = new MockEl("input");
const list = new MockEl("div");
const empty = new MockEl("p");
const err = new MockEl("p");
err.classList.add("hidden");
const clearBtn = new MockEl("button");
clearBtn.classList.add("hidden");

const byId = {{
  "danmaku-keyword-form": form,
  "danmaku-keyword-input": input,
  "danmaku-keyword-list": list,
  "danmaku-keyword-empty": empty,
  "danmaku-keyword-error": err,
  "danmaku-keyword-clear": clearBtn,
}};

const doc = new EventTarget();
doc.readyState = "complete";
doc.cookie = "";
doc.documentElement = new MockEl("html");
doc.body = new MockEl("body");
doc.getElementById = (id) => byId[id] || null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => new MockEl(tag);

globalThis.document = doc;
globalThis.location = {{ protocol: "http:", href: "http://localhost/preferences" }};
globalThis.addEventListener = () => {{}};
globalThis.window = globalThis;
eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.helpers.storage = {{
  get: () => "dark",
  set: () => {{}},
}};
globalThis.I18n = {{
  t: (s, vars) => {{
    let out = s;
    if (vars) {{
      for (const [k, v] of Object.entries(vars)) out = out.split("%(" + k + ")s").join(String(v));
    }}
    return out;
  }},
}};

eval(fs.readFileSync({str(THEMES_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PREFERENCES_JS)!r}, "utf8"));

const submit = () => {{
  const e = new Event("submit", {{ cancelable: true }});
  form.dispatchEvent(e);
}};

input.value = "   ";
submit();
if (err.classList.contains("hidden") || list.children.length !== 0) {{
  throw new Error("Expected empty keyword to show validation error");
}}

input.value = "Spoiler";
submit();
if (!err.classList.contains("hidden") || list.children.length !== 1 || !empty.classList.contains("hidden") || clearBtn.classList.contains("hidden")) {{
  throw new Error("Expected valid keyword to render chip and show clear button");
}}

input.value = "spoiler";
submit();
if (err.classList.contains("hidden") || list.children.length !== 1) {{
  throw new Error("Expected case-insensitive duplicate to be rejected");
}}

input.value = "promo";
submit();
const saved = JSON.parse(store.get("miku_danmaku_settings"));
if (saved.opacity !== 75 || saved.area !== 50 || saved.keywords.length !== 2) {{
  throw new Error("Expected existing danmaku settings to be preserved alongside keywords: " + JSON.stringify(saved));
}}
if (
  saved.version !== 1 ||
  saved.types?.scroll !== true ||
  JSON.stringify(saved.blockedKeywords) !== JSON.stringify(saved.keywords) ||
  !store.has("miku_danmaku_prefs")
) {{
  throw new Error("Expected canonical danmaku settings schema and mirror key: " + JSON.stringify(saved));
}}

const removeBtn = list.children[0].children[1];
removeBtn.dispatchEvent(new Event("click"));
if (JSON.parse(store.get("miku_danmaku_settings")).keywords.length !== 1) {{
  throw new Error("Expected removing chip to update persisted keywords");
}}

clearBtn.dispatchEvent(new Event("click"));
if (JSON.parse(store.get("miku_danmaku_settings")).keywords.length !== 0 || empty.classList.contains("hidden")) {{
  throw new Error("Expected Clear all to empty keywords and show empty state");
}}
"""
        assert_node_script(self, test_script)

    def test_mount_single_filter_pass_single_resize_and_inplace_filter_toggle(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

class MockEl extends EventTarget {{
  constructor(tag = "div") {{
    super();
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{}};
    this.textContent = "";
    this.value = "";
    this.hidden = false;
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this.offsetWidth = 320;
    this.offsetHeight = 200;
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
  appendChild(ch) {{
    if (ch) {{
      ch.parentNode = this;
      ch.parentElement = this;
      this.children.push(ch);
    }}
    return ch;
  }}
  removeChild(ch) {{
    const idx = this.children.indexOf(ch);
    if (idx >= 0) this.children.splice(idx, 1);
    if (ch) ch.parentNode = null;
    return ch;
  }}
  getBoundingClientRect() {{ return {{ left: 0, right: 640, top: 0, bottom: 360, width: 640, height: 360 }}; }}
  querySelector() {{ return null; }}
  querySelectorAll() {{ return []; }}
}}

const store = new Map();
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
}};
const dmContainer = new MockEl("div");
const doc = new EventTarget();
doc.getElementById = (id) => (id === "danmaku-container" ? dmContainer : null);
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ children: [], appendChild(c) {{ this.children.push(c); }} }});
doc.fullscreenElement = null;
doc.pictureInPictureEnabled = false;

const win = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
  is_live: false,
  is_audio: false,
  is_dash: false,
}});

const dmInstances = [];
class TrackedDanmaku {{
  constructor(opts) {{
    this.container = opts.container;
    this.media = opts.media;
    this.comments = (opts.comments || []).slice().sort((a, b) => a.time - b.time);
    this.speed = opts.speed || 144;
    this._ = {{
      container: opts.container,
      media: opts.media,
      runningList: [],
      position: 0,
    }};
    this.resizes = 0;
    this.destroyed = 0;
    this.shown = 0;
    this.hiddenCalls = 0;
    dmInstances.push(this);
  }}
  resize() {{ this.resizes += 1; }}
  destroy() {{ this.destroyed += 1; }}
  show() {{ this.shown += 1; }}
  hide() {{ this.hiddenCalls += 1; }}
  emit(obj) {{ this.comments.push(obj); return this; }}
}}

const rawComments = [
  {{ text: "top late", mode: "top", time: 30, style: {{ fontSize: "25px", color: "#ffffff" }} }},
  {{ text: "scroll early", mode: "rtl", time: 5, style: {{ fontSize: "25px", color: "#ffffff" }} }},
  {{ text: "bottom mid", mode: "bottom", time: 15, style: {{ fontSize: "25px", color: "#ffffff" }} }},
  {{ text: "top early", mode: "TOP", time: 10, style: {{ fontSize: "25px", color: "#ffffff" }} }},
  {{ text: "colored mid", mode: "rtl", time: 20, style: {{ fontSize: "25px", color: "#fb7299" }} }},
];

const ctx = {{
  console,
  document: doc,
  window: win,
  I18n: win.I18n,
  Element: MockEl,
  Event,
  EventTarget,
  localStorage: localStorageMock,
  AbortController,
  Danmaku: TrackedDanmaku,
  ResizeObserver: class {{ observe() {{}} disconnect() {{}} }},
  fetch: () => Promise.resolve({{ ok: true, json: () => Promise.resolve(rawComments) }}),
  requestAnimationFrame: (cb) => cb(),
  setTimeout,
  clearTimeout,
  performance: {{ now: () => 0 }},
  HTMLMediaElement: {{ prototype: {{}} }},
  VodBufferController: class {{ start() {{}} stop() {{}} }},
  DANMAKU_STORAGE_KEY: "miku_player_danmaku",
  playerStorageGet: (k) => localStorageMock.getItem(k),
  claimWatchPrefetch: () => null,
  getInitialStartTime: () => null,
  scheduleInitialSeek: () => {{}},
  setupVodQuality: () => {{}},
  setupAutoNext: () => {{}},
  setupMediaSession: () => {{}},
  setupWatchHistoryAndResume: () => {{}},
  toggleDanmaku: () => {{}},
}};

const helpersSrc = fs.readFileSync({str(HELPERS_JS)!r}, "utf8") + "\\n" + fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8");
vm.runInNewContext(helpersSrc, ctx);
const playerUiSrc = fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8");
vm.runInNewContext(playerUiSrc, ctx);

const playerSrc = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const initStart = playerSrc.indexOf("async function initMikuPlayer() {{");
const initEnd = playerSrc.indexOf("\\nfunction setupLivePlayer(", initStart);
if (initStart < 0 || initEnd < 0) {{
  throw new Error("Could not locate initDanmaku slice");
}}
vm.runInNewContext(
  playerSrc.slice(initStart, initEnd) + "\\nthis.initDanmaku = initDanmaku;",
  ctx
);

const root = new MockEl("div");
const video = new MockEl("video");
video.dataset = {{ danmakuUrl: "/res/danmaku/s/test/BV1:0" }};
video.paused = true;
video.currentTime = 12;
video.duration = 120;
const controller = new MockEl("div");

win.MikuPlayerUI.mount(root, video, {{ isLive: false }});
win.MikuPlayerUI.updateDanmakuSettings({{ size: "1.25", types: {{ top: false }} }}, "filter");

let filterCalls = 0;
const origShouldShow = win.MikuPlayerUI.shouldShowDanmakuComment;
win.MikuPlayerUI.shouldShowDanmakuComment = (comment, settings) => {{
  filterCalls += 1;
  return origShouldShow(comment, settings);
}};

(async () => {{
  ctx.initDanmaku(video, dmContainer, controller);
  await new Promise((r) => setTimeout(r, 20));

  if (dmInstances.length !== 1) {{
    throw new Error("Expected 1 Danmaku instance on mount, got " + dmInstances.length);
  }}
  const dm = win.dm;
  if (filterCalls !== rawComments.length) {{
    throw new Error("Expected shouldShowDanmakuComment called once per comment (" + rawComments.length + "), got " + filterCalls);
  }}
  if (dm.resizes !== 1) {{
    throw new Error("Expected resize() called once after mount, got " + dm.resizes);
  }}
  if (!Array.isArray(dm._mikuAllComments) || dm._mikuAllComments.length !== rawComments.length) {{
    throw new Error("Expected _mikuAllComments seeded with all comments");
  }}
  for (let i = 1; i < dm._mikuAllComments.length; i++) {{
    if (dm._mikuAllComments[i].time < dm._mikuAllComments[i - 1].time) {{
      throw new Error("Expected _mikuAllComments to be sorted by time");
    }}
  }}
  if (dm.comments.length !== 3) {{
    throw new Error("Expected 3 visible comments initially (top disabled), got " + dm.comments.length);
  }}

  const runningScroll = dm.comments.find((c) => c.text === "scroll early");
  runningScroll.node = new MockEl("div");
  dmContainer.appendChild(runningScroll.node);
  dm._.runningList.push(runningScroll);

  const runningColored = dm.comments.find((c) => c.text === "colored mid");
  runningColored.node = new MockEl("div");
  dmContainer.appendChild(runningColored.node);
  dm._.runningList.push(runningColored);

  win.MikuPlayerUI.updateDanmakuSettings({{ types: {{ colored: false }} }}, "filter");
  if (dmInstances.length !== 1 || dm.destroyed !== 0 || win.dm !== dm) {{
    throw new Error("Expected filter toggle off to update in place without destroying or recreating window.dm");
  }}
  if (dm.comments.some((c) => c.text === "colored mid")) {{
    throw new Error("Expected colored comment to be filtered out in place");
  }}
  if (dm._.runningList.length !== 1 || dm._.runningList[0] !== runningScroll) {{
    throw new Error("Expected blocked running node removed and unaffected running node preserved");
  }}

  win.MikuPlayerUI.updateDanmakuSettings({{ types: {{ top: true, colored: true }} }}, "filter");
  if (dmInstances.length !== 1 || dm.destroyed !== 0 || win.dm !== dm) {{
    throw new Error("Expected filter toggle back on to restore in place without recreating window.dm");
  }}
  if (dm.comments.length !== 5) {{
    throw new Error("Expected all 5 VOD comments restored in place, got " + dm.comments.length);
  }}
  if (dm._.position !== 2) {{
    throw new Error("Expected binary search position 2 for currentTime=12 (times 5,10,15,20,30), got " + dm._.position);
  }}
  const restoredTop = dm.comments.find((c) => c.text === "top early");
  if (restoredTop.style.fontSize !== "31px") {{
    throw new Error("Expected restored comment to be scaled to current 1.25x size (31px), got " + restoredTop.style.fontSize);
  }}

  const resizesBefore = dm.resizes;
  let styleWrites = 0;
  runningScroll.node.style = new Proxy({{}}, {{
    set(t, k, v) {{
      if (k === "font" || k === "fontSize") styleWrites += 1;
      t[k] = v;
      return true;
    }},
  }});
  win.MikuPlayerUI.updateDanmakuSettings({{ opacity: 70 }}, "opacity");
  win.MikuPlayerUI.updateDanmakuSettings({{ speed: "fast" }}, "speed");
  if (dm.resizes !== resizesBefore || styleWrites !== 0) {{
    throw new Error("Expected opacity and speed updates to skip scaling and resize");
  }}

  const resizesBeforeArea = dm.resizes;
  win.MikuPlayerUI.updateDanmakuSettings({{ area: 50 }}, "area");
  if (styleWrites !== 0) {{
    throw new Error("Expected area update to skip scaling");
  }}
  if (dm.resizes <= resizesBeforeArea) {{
    throw new Error("Expected area update to resize");
  }}

  const stored = JSON.parse(localStorageMock.getItem("miku_danmaku_settings"));
  stored.types.bottom = false;
  stored.enabled = false;
  localStorageMock.setItem("miku_danmaku_settings", JSON.stringify(stored));
  const storageEvt = new Event("storage");
  storageEvt.key = "miku_danmaku_settings";
  win.dispatchEvent(storageEvt);
  if (dmInstances.length !== 1 || dm.destroyed !== 0 || win.dm !== dm) {{
    throw new Error("Expected storage sync to update in place without destroying or recreating window.dm");
  }}
  if (dm.comments.some((c) => c.mode === "bottom") || win.dm_status !== false || dm.hiddenCalls < 1) {{
    throw new Error("Expected storage sync to apply filters and hide disabled danmaku in place");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_prelowercased_keywords_avoid_per_comment_lowercasing(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
}};
const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = () => ({{ style: {{}}, setAttribute() {{}}, appendChild() {{}} }});
globalThis.document = doc;
globalThis.Element = class {{}};
globalThis.window = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  getComputedStyle: () => ({{}}),
}});

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const cfg = window.MikuPlayerUI.updateDanmakuSettings(
  {{ keywords: ["  Spoiler ", "SPAM", "spoiler"] }},
  "filter"
);
if (JSON.stringify(cfg.keywords) !== JSON.stringify(["Spoiler", "SPAM"])) {{
  throw new Error("Expected original trimmed case preserved in keywords: " + JSON.stringify(cfg.keywords));
}}
if (JSON.stringify(cfg.blockedKeywords) !== JSON.stringify(["Spoiler", "SPAM"])) {{
  throw new Error("Expected original trimmed case preserved in blockedKeywords: " + JSON.stringify(cfg.blockedKeywords));
}}
const persisted = JSON.parse(store.get("miku_danmaku_settings"));
if ("keywordsLower" in persisted) {{
  throw new Error("Expected keywordsLower not to be serialized into localStorage payload");
}}

const loweredStrings = [];
const origToLower = String.prototype.toLowerCase;
String.prototype.toLowerCase = function () {{
  loweredStrings.push(String(this));
  return origToLower.call(this);
}};
try {{
  const r1 = window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "HUGE SPOILER ALERT", mode: "rtl" }}, cfg);
  const r2 = window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "totally fine comment", mode: "rtl" }}, cfg);
  const r3 = window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "Buy Spam Now", mode: "rtl" }}, cfg);
  if (r1 !== false || r2 !== true || r3 !== false) {{
    throw new Error("Expected case-insensitive keyword matching to work, got: " + JSON.stringify([r1, r2, r3]));
  }}
  const keywordLowerCalls = loweredStrings.filter(
    (s) => s === "Spoiler" || s === "SPAM" || s === "spoiler" || s === "spam"
  );
  if (keywordLowerCalls.length !== 0) {{
    throw new Error("Expected zero toLowerCase() calls on blocked keywords, got: " + JSON.stringify(keywordLowerCalls));
  }}

  const customBlocked = window.MikuPlayerUI.shouldShowDanmakuComment(
    {{ text: "contains customword inside", mode: "rtl" }},
    {{ types: {{}}, keywords: ["CustomWord"] }}
  );
  if (customBlocked !== false) {{
    throw new Error("Expected fallback keyword lowercasing for custom settings objects");
  }}
}} finally {{
  String.prototype.toLowerCase = origToLower;
}}
"""
        assert_node_script(self, test_script)

    def test_apply_danmaku_scale_batches_style_writes_before_layout_reads(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
}};
const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = () => ({{ style: {{}}, setAttribute() {{}}, appendChild() {{}} }});
globalThis.document = doc;
globalThis.Element = class {{}};
globalThis.window = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  getComputedStyle: () => ({{}}),
}});

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

window.MikuPlayerUI.updateDanmakuSettings({{ size: "1.25" }}, "size");

const ops = [];
const makeRunningComment = (idx) => {{
  const styleBacking = {{}};
  const node = {{
    style: new Proxy(styleBacking, {{
      set(target, prop, value) {{
        if (prop === "font" || prop === "fontSize") {{
          ops.push({{ type: "write", prop, idx }});
        }}
        target[prop] = value;
        return true;
      }},
    }}),
    get offsetWidth() {{
      ops.push({{ type: "read", prop: "offsetWidth", idx }});
      return 100 + idx * 10;
    }},
    get offsetHeight() {{
      ops.push({{ type: "read", prop: "offsetHeight", idx }});
      return 30 + idx;
    }},
  }};
  return {{
    text: "running " + idx,
    mode: "rtl",
    time: idx,
    style: {{ fontSize: "25px", font: "25px sans-serif" }},
    node,
  }};
}};

const runningComments = [0, 1, 2, 3, 4].map(makeRunningComment);
const queuedComment = {{
  text: "queued",
  mode: "rtl",
  time: 10,
  style: {{ fontSize: "25px", font: "25px sans-serif" }},
  width: 99,
  height: 22,
}};
const dm = {{
  comments: [...runningComments, queuedComment],
  _: {{ runningList: runningComments.slice() }},
}};

window.MikuPlayerUI.applyDanmakuScale(dm);

const firstReadIdx = ops.findIndex((o) => o.type === "read");
const lastWriteIdx = ops.map((o) => o.type).lastIndexOf("write");
if (firstReadIdx < 0 || lastWriteIdx < 0) {{
  throw new Error("Expected both style writes and layout reads to occur, ops=" + JSON.stringify(ops));
}}
if (lastWriteIdx > firstReadIdx) {{
  throw new Error("Expected all style writes to complete before any offsetWidth/offsetHeight read, ops=" + JSON.stringify(ops));
}}
for (let i = 0; i < runningComments.length; i++) {{
  if (runningComments[i].width !== 100 + i * 10 || runningComments[i].height !== 30 + i) {{
    throw new Error("Expected running comment " + i + " dimensions updated from batched read");
  }}
}}
if ("width" in queuedComment || "height" in queuedComment) {{
  throw new Error("Expected non-running queued comment cached dimensions to be cleared");
}}
"""
        assert_node_script(self, test_script)

    def test_opacity_slider_input_skips_storage_writes_and_full_panel_resync_until_commit(self):
        test_script = f"""
const fs = require("fs");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const storage = new Map();
let settingsSaveCalls = 0;
globalThis.Element = MockEl;
globalThis.Node = MockEl;
globalThis.I18n = {{ t: (s) => s }};
globalThis.localStorage = {{
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => {{
    if (k === "miku_danmaku_settings") settingsSaveCalls += 1;
    storage.set(k, String(v));
  }},
  removeItem: (k) => storage.delete(k),
}};
globalThis.matchMedia = () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }});
globalThis.performance = {{ now: () => 1000 }};
globalThis.requestAnimationFrame = (cb) => cb();

const doc = new MockEl("document");
doc.body = new MockEl("body");
doc.documentElement = new MockEl("html");
doc.appendChild(doc.body);
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("fragment");
doc.getElementById = (id) => doc.querySelector("#" + id);
doc.fullscreenElement = null;
globalThis.document = doc;
globalThis.window = Object.assign(new EventTarget(), {{
  innerWidth: 1024,
  innerHeight: 768,
  matchMedia: globalThis.matchMedia,
  localStorage: globalThis.localStorage,
  requestAnimationFrame: globalThis.requestAnimationFrame,
  getComputedStyle: () => ({{ getPropertyValue: () => "" }}),
}});

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const root = new MockEl("div", {{ id: "player-wrapper" }});
const dmContainer = new MockEl("div", {{ id: "danmaku-container" }});
let opacityWrites = 0;
let _opacity = "";
Object.defineProperty(dmContainer.style, "opacity", {{
  get: () => _opacity,
  set: (v) => {{
    opacityWrites += 1;
    _opacity = v;
  }},
}});
const settingsBtn = new MockEl("button", {{ id: "quality-btn" }});
const settingsMenu = new MockEl("div", {{ id: "quality-menu", classes: ["hidden"] }});
const settingsList = new MockEl("div", {{ id: "quality-list" }});
settingsMenu.appendChild(settingsList);
const video = new MockEl("video", {{ id: "player" }});
video.duration = 120;
video.currentTime = 0;
video.paused = true;
video.textTracks = [];
video.play = () => Promise.resolve();

root.append(dmContainer, settingsBtn, settingsMenu, video);
doc.body.appendChild(root);

window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
// Seed a keyword so we can verify keyword chips are NOT rebuilt during opacity drag
window.MikuPlayerUI.updateDanmakuSettings({{ keywords: ["spoiler"] }}, "filter");

settingsBtn.click();
const mainView = settingsList.querySelector("[data-menu-view]:not([hidden])");
const dmNavBtn = mainView.querySelectorAll("button:not(:disabled)")[0];
dmNavBtn.click();
const dmView = settingsList.querySelector("[data-menu-view]:not([hidden])");
const opacitySlider = dmView.querySelector("[data-danmaku-opacity-slider]");
const opacityValue = dmView.querySelector("[data-danmaku-opacity-value]");
const chipsEl = dmView.querySelector("[data-danmaku-keyword-chips]");
const initialChipNode = chipsEl.children[0];
if (!initialChipNode) {{
  throw new Error("Expected initial keyword chip rendered before opacity drag");
}}

const savesBefore = settingsSaveCalls;
const opacityWritesBefore = opacityWrites;

for (const val of ["90", "80", "70", "60", "55"]) {{
  opacitySlider.value = val;
  opacitySlider.dispatchEvent(new Event("input"));
}}

if (settingsSaveCalls !== savesBefore) {{
  throw new Error("Expected opacity input drag to avoid localStorage.setItem, got " + (settingsSaveCalls - savesBefore) + " writes");
}}
if (opacityWrites !== opacityWritesBefore + 5) {{
  throw new Error("Expected exactly 1 container opacity write per input step (5 total), got " + (opacityWrites - opacityWritesBefore));
}}
if (opacityValue.textContent !== "55%" || window.MikuPlayerUI.getDanmakuSettings().opacity !== 55 || _opacity !== "0.55") {{
  throw new Error("Expected live in-memory and UI opacity update to 55%");
}}
if (chipsEl.children[0] !== initialChipNode) {{
  throw new Error("Expected opacity input drag NOT to rebuild keyword chip DOM");
}}

// Committing via change persists exactly once
opacitySlider.value = "55";
opacitySlider.dispatchEvent(new Event("change"));
if (settingsSaveCalls !== savesBefore + 1) {{
  throw new Error("Expected change event to persist once, got " + (settingsSaveCalls - savesBefore));
}}
const persisted = JSON.parse(storage.get("miku_danmaku_settings"));
if (persisted.opacity !== 55) {{
  throw new Error("Expected persisted opacity 55, got " + persisted.opacity);
}}

// Subsequent blur when clean is a no-op
opacitySlider.dispatchEvent(new Event("blur"));
if (settingsSaveCalls !== savesBefore + 1) {{
  throw new Error("Expected blur after change not to trigger duplicate persist");
}}

// Dirty input followed by blur (without change) persists once
opacitySlider.value = "42";
opacitySlider.dispatchEvent(new Event("input"));
opacitySlider.dispatchEvent(new Event("blur"));
if (settingsSaveCalls !== savesBefore + 2) {{
  throw new Error("Expected blur after dirty input to persist once, got " + (settingsSaveCalls - savesBefore));
}}
const persistedAfterBlur = JSON.parse(storage.get("miku_danmaku_settings"));
if (persistedAfterBlur.opacity !== 42) {{
  throw new Error("Expected persisted opacity 42 after blur, got " + persistedAfterBlur.opacity);
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_danmaku_lazy_loading_on_enable_and_shortcut_without_engine(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const store = new Map([["miku_player_danmaku", "0"]]);
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
  removeItem: (k) => {{ store.delete(k); }},
}};

const appendedScripts = [];
const head = {{
  appendChild(el) {{
    appendedScripts.push(el);
  }},
}};
const doc = new EventTarget();
doc.head = head;
doc.cookie = "";
doc.createElement = (tag) => {{
  const el = new MockEl(tag);
  el.remove = () => {{}};
  return el;
}};
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];

const win = new EventTarget();
win.document = doc;
win.localStorage = localStorageMock;
win.I18n = {{ t: (k) => k }};
win.is_live = false;
win.is_audio = false;
win.current_vid = "BV1lazy123";
win.idx = 0;

let fetchCalls = 0;
let resolveFetch = null;
const fetchMock = (url) => {{
  fetchCalls += 1;
  assert.strictEqual(url, "/res/danmaku/s/test/BV1lazy123:0");
  return new Promise((resolve) => {{
    resolveFetch = () => resolve({{
      ok: true,
      json: async () => [{{ text: "hello", mode: "rtl", time: 1 }}],
    }});
  }});
}};

let dmInstances = 0;
class MockDanmaku {{
  constructor(opts) {{
    dmInstances += 1;
    this.opts = opts;
    this.shown = false;
  }}
  show() {{ this.shown = true; }}
  hide() {{ this.shown = false; }}
  resize() {{}}
  destroy() {{}}
}}

const ctx = {{
  console,
  window: win,
  document: doc,
  localStorage: localStorageMock,
  Element: MockEl,
  Event: globalThis.Event,
  EventTarget,
  AbortController,
  ResizeObserver: class {{ observe() {{}} disconnect() {{}} }},
  requestAnimationFrame: (fn) => fn(),
  cancelAnimationFrame: () => {{}},
  setTimeout,
  clearTimeout,
  fetch: fetchMock,
  I18n: win.I18n,
  performance: {{ now: () => 0 }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
win.helpers.getAssetVersion = () => "v1";
vm.runInNewContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);

assert.strictEqual(win.helpers.isDanmakuEnabled(), false);

const root = new MockEl("div");
const mobileSwitch = new MockEl("button");
mobileSwitch.setAttribute("aria-checked", "false");
const hudPill = new MockEl("div");
const hudIcon = new MockEl("span");
const hudText = new MockEl("span");
const mobileSheet = new MockEl("div");
root.querySelector = (sel) => {{
  if (sel === "[data-mobile-sheet]") return mobileSheet;
  if (sel === "[data-mobile-danmaku-switch]") return mobileSwitch;
  if (sel === "[data-player-hud-pill]") return hudPill;
  if (sel === "[data-player-hud-icon]") return hudIcon;
  if (sel === "[data-player-hud-text]") return hudText;
  return null;
}};
root.querySelectorAll = () => [];

const video = new MockEl("video");
video.dataset = {{ danmakuUrl: "/res/danmaku/s/test/BV1lazy123:0" }};
video.paused = false;
video.volume = 1;
video.muted = false;
video.duration = 60;
video.currentTime = 0;
video.buffered = {{ length: 0 }};

const container = new MockEl("div");
const controller = new MockEl("div", {{ rect: {{ width: 640, height: 360, left: 0, top: 0 }} }});

win.MikuPlayerUI.mount(root, video, {{ isLive: false }});

(async () => {{
  ctx.initDanmaku(video, container, controller);
  assert.strictEqual(appendedScripts.length, 0, "Disabled danmaku must not load danmaku.min.js");
  assert.strictEqual(fetchCalls, 0, "Disabled danmaku must not fetch danmaku payload");
  assert.strictEqual(dmInstances, 0, "Disabled danmaku must not instantiate engine");

  // Pressing D shortcut when window.dm is null must invoke toggleDanmaku and start parallel load
  const keyEvt = new globalThis.Event("keydown");
  keyEvt.key = "d";
  keyEvt.preventDefault = () => {{}};
  doc.dispatchEvent(keyEvt);

  assert.strictEqual(win.dm_status, true);
  assert.strictEqual(appendedScripts.length, 1, "Enabling danmaku must load danmaku.min.js");
  assert.ok(appendedScripts[0].src.includes("/static/danmakujs/danmaku.min.js"));
  assert.strictEqual(fetchCalls, 1, "Enabling danmaku must fetch payload in parallel");

  // Calling toggleDanmaku(true) again while in-flight is idempotent
  win.toggleDanmaku(true);
  assert.strictEqual(appendedScripts.length, 1);
  assert.strictEqual(fetchCalls, 1);

  // Simulate script load + fetch resolve
  ctx.Danmaku = MockDanmaku;
  appendedScripts[0].onload();
  resolveFetch();
  await new Promise((r) => setTimeout(r, 10));

  assert.strictEqual(dmInstances, 1, "Danmaku engine must mount once after script and payload resolve");
  assert.ok(win.dm && win.dm.shown, "Mounted engine must be visible while playing");

  // Mobile switch toggles danmaku off and back on without requiring window.dm guard
  mobileSwitch.dispatchEvent(new globalThis.Event("click"));
  assert.strictEqual(win.dm_status, false);
  assert.strictEqual(win.dm.shown, false);

  win.MikuPlayerUI.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_danmaku_storage_sync_publishes_filtered_data_and_histogram(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

function runScenario({{ initialEnabled, isLive }}) {{
  const store = new Map([["miku_player_danmaku", initialEnabled ? "1" : "0"]]);
  const localStorageMock = {{
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => {{ store.set(k, String(v)); }},
    removeItem: (k) => {{ store.delete(k); }},
  }};

  const listCard = new MockEl("div");
  const listCount = new MockEl("span");
  const appendedScripts = [];
  const doc = new EventTarget();
  doc.head = {{
    appendChild(el) {{
      appendedScripts.push(el);
    }},
  }};
  doc.cookie = "";
  doc.createElement = (tag) => {{
    const el = new MockEl(tag);
    el.remove = () => {{}};
    return el;
  }};
  doc.getElementById = (id) => {{
    if (id === "danmaku-list-card") return listCard;
    if (id === "danmaku-list-count") return listCount;
    return null;
  }};
  doc.querySelector = () => null;
  doc.querySelectorAll = () => [];

  const win = new EventTarget();
  win.document = doc;
  win.localStorage = localStorageMock;
  win.I18n = {{ t: (k) => k }};
  win.is_live = isLive;
  win.is_audio = false;
  win.current_vid = "BV1sync123";
  win.idx = 0;

  const sampleComments = [
    {{ text: "hello world", mode: "rtl", time: 5 }},
    {{ text: "spoiler alert", mode: "rtl", time: 15 }},
    {{ text: "pinned top", mode: "top", time: 25 }},
    {{ text: "colored note", mode: "bottom", time: 35, style: {{ color: "#ff0000" }} }},
  ];

  const fetchMock = async () => ({{
    ok: true,
    json: async () => sampleComments,
  }});

  class MockDanmaku {{
    constructor(opts) {{
      this.opts = opts;
      this.comments = Array.isArray(opts.comments) ? opts.comments.slice() : [];
      this.media = opts.media;
      this.speed = opts.speed;
      this.shown = false;
    }}
    show() {{ this.shown = true; }}
    hide() {{ this.shown = false; }}
    resize() {{}}
    destroy() {{}}
  }}

  const ctx = {{
    console,
    window: win,
    document: doc,
    localStorage: localStorageMock,
    Element: MockEl,
    Event: globalThis.Event,
    EventTarget,
    AbortController,
    ResizeObserver: class {{ observe() {{}} disconnect() {{}} }},
    requestAnimationFrame: (fn) => fn(),
    cancelAnimationFrame: () => {{}},
    setTimeout,
    clearTimeout,
    fetch: fetchMock,
    I18n: win.I18n,
    performance: {{ now: () => 0 }},
  }};
  ctx.globalThis = ctx;

  vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
  vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
  win.helpers.getAssetVersion = () => "v1";
  vm.runInNewContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);
  vm.runInNewContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);

  const root = new MockEl("div");
  root.querySelector = () => null;
  root.querySelectorAll = () => [];

  const video = new MockEl("video");
  video.dataset = {{ danmakuUrl: "/res/danmaku/s/test/BV1sync123:0" }};
  video.paused = false;
  video.volume = 1;
  video.muted = false;
  video.duration = 60;
  video.currentTime = 0;
  video.buffered = {{ length: 0 }};

  const container = new MockEl("div");
  const controller = new MockEl("div", {{ rect: {{ width: 640, height: 360, left: 0, top: 0 }} }});

  win.MikuPlayerUI.mount(root, video, {{ isLive }});

  const published = [];
  const origSetDanmakuData = win.MikuPlayerUI.setDanmakuData;
  win.MikuPlayerUI.setDanmakuData = (comments, hist) => {{
    published.push({{
      texts: Array.from(comments, (c) => c.text),
      histSum: Array.from(hist).reduce((acc, n) => acc + n, 0),
      commentsRef: comments,
    }});
    return origSetDanmakuData(comments, hist);
  }};

  const dispatchStorage = (storageName, payload) => {{
    if (payload === null) {{
      store.delete(storageName);
    }} else {{
      store.set(storageName, JSON.stringify(payload));
    }}
    const evt = new globalThis.Event("storage");
    evt.key = storageName;
    win.dispatchEvent(evt);
  }};

  return {{
    ctx,
    win,
    video,
    container,
    controller,
    appendedScripts,
    MockDanmaku,
    published,
    listCard,
    listCount,
    dispatchStorage,
  }};
}}

(async () => {{
  const vod = runScenario({{ initialEnabled: true, isLive: false }});
  vod.ctx.initDanmaku(vod.video, vod.container, vod.controller);
  vod.published.length = 0;
  vod.ctx.Danmaku = vod.MockDanmaku;
  vod.appendedScripts[0].onload();
  await new Promise((r) => setTimeout(r, 15));

  assert.strictEqual(vod.published.length, 1);
  assert.deepStrictEqual(vod.published[0].texts, [
    "hello world",
    "spoiler alert",
    "pinned top",
    "colored note",
  ]);
  assert.strictEqual(vod.published[0].histSum, 4);
  assert.strictEqual(vod.listCount.textContent, "4");

  vod.dispatchStorage("miku_danmaku_settings", {{
    enabled: true,
    opacity: 80,
    area: 100,
    speed: "normal",
    size: "0.8",
    types: {{ scrolling: true, top: true, bottom: true, colored: true }},
    keywords: ["spoiler"],
  }});
  assert.strictEqual(vod.published.length, 2);
  assert.deepStrictEqual(vod.published[1].texts, ["hello world", "pinned top", "colored note"]);
  assert.strictEqual(vod.published[1].histSum, 3);
  assert.notStrictEqual(vod.published[1].commentsRef, vod.published[0].commentsRef);
  assert.strictEqual(vod.listCount.textContent, "3");

  vod.dispatchStorage("miku_danmaku_settings", {{
    enabled: true,
    opacity: 80,
    area: 100,
    speed: "normal",
    size: "0.8",
    types: {{ scrolling: true, top: false, bottom: true, colored: false }},
    keywords: ["spoiler"],
  }});
  assert.strictEqual(vod.published.length, 3);
  assert.deepStrictEqual(vod.published[2].texts, ["hello world"]);
  assert.strictEqual(vod.published[2].histSum, 1);
  assert.strictEqual(vod.listCount.textContent, "1");

  vod.dispatchStorage("miku_danmaku_settings", {{
    enabled: true,
    opacity: 100,
    area: 100,
    speed: "normal",
    size: "0.8",
    types: {{ scrolling: true, top: true, bottom: true, colored: true }},
    keywords: [],
  }});
  assert.strictEqual(vod.published.length, 4);
  assert.deepStrictEqual(vod.published[3].texts, [
    "hello world",
    "spoiler alert",
    "pinned top",
    "colored note",
  ]);
  assert.strictEqual(vod.published[3].histSum, 4);
  assert.strictEqual(vod.listCount.textContent, "4");
  vod.win.MikuPlayerUI.destroy();

  const unmounted = runScenario({{ initialEnabled: false, isLive: false }});
  unmounted.ctx.initDanmaku(unmounted.video, unmounted.container, unmounted.controller);
  unmounted.published.length = 0;
  assert.strictEqual(unmounted.win.dm ?? null, null);
  unmounted.dispatchStorage("miku_danmaku_settings", {{
    enabled: false,
    opacity: 90,
    area: 75,
    speed: "normal",
    size: "0.8",
    types: {{ scrolling: true, top: false, bottom: true, colored: true }},
    keywords: ["spoiler"],
  }});
  assert.strictEqual(unmounted.published.length, 0);
  unmounted.win.MikuPlayerUI.destroy();

  const live = runScenario({{ initialEnabled: true, isLive: true }});
  live.ctx.initDanmaku(live.video, live.container, live.controller);
  live.published.length = 0;
  live.ctx.Danmaku = live.MockDanmaku;
  live.appendedScripts[0].onload();
  await new Promise((r) => setTimeout(r, 15));
  assert.ok(live.win.dm);
  assert.strictEqual(live.published.length, 0);
  live.dispatchStorage("miku_danmaku_settings", {{
    enabled: true,
    opacity: 75,
    area: 50,
    speed: "fast",
    size: "1",
    types: {{ scrolling: true, top: false, bottom: true, colored: true }},
    keywords: ["spoiler"],
  }});
  assert.strictEqual(live.published.length, 0);
  live.win.MikuPlayerUI.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)
