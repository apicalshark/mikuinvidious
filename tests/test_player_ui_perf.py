# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
PLAYER_UI_PANELS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_panels.js"
PLAYER_UI_MENUS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"


class PlayerUIPerformanceTests(unittest.TestCase):
    def test_task9_lazy_module_loading_dedup_retry_and_deferred_mount_dom(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment, createMockStorage }} = require({str(DOM_MOCK_PATH)!r});

const root = new MockEl("div");
root.id = "player-wrapper";
root.getBoundingClientRect = () => ({{ left: 0, top: 0, right: 800, bottom: 450, width: 800, height: 450 }});

const dmContainer = new MockEl("div");
dmContainer.id = "danmaku-container";
const dmToggle = new MockEl("button");
dmToggle.id = "danmaku-toggle";
const captionsBtn = new MockEl("button");
captionsBtn.id = "captions-btn";
const captionsMenu = new MockEl("div");
captionsMenu.id = "captions-menu";
const captionsList = new MockEl("div");
captionsList.id = "captions-list";
captionsMenu.appendChild(captionsList);

const settingsBtn = new MockEl("button");
settingsBtn.id = "quality-btn";
const settingsMenu = new MockEl("div");
settingsMenu.id = "quality-menu";
const settingsList = new MockEl("div");
settingsList.id = "quality-list";
settingsMenu.appendChild(settingsList);

const mobileDmPanel = new MockEl("div");
mobileDmPanel.setAttribute("data-mobile-danmaku-settings-panel", "");
const mobileTrBody = new MockEl("div");
mobileTrBody.setAttribute("data-mobile-transcript-panel", "");

const trCard = new MockEl("div");
trCard.id = "transcript-card";
const trToggle = new MockEl("button");
trToggle.id = "transcript-toggle";
trToggle.setAttribute("aria-expanded", "false");
const trBody = new MockEl("div");
trBody.id = "transcript-body";
trBody.classList.add("hidden");
const trList = new MockEl("div");
trList.id = "transcript-list";
trBody.appendChild(trList);
trCard.appendChild(trToggle);
trCard.appendChild(trBody);

const video = new MockEl("video");
video.id = "player";
video.duration = 120;
video.currentTime = 0;
video.paused = true;
const track = {{
  kind: "subtitles",
  label: "English",
  language: "en",
  mode: "disabled",
  cues: [{{ startTime: 1, endTime: 4, text: "Hello world" }}],
  addEventListener() {{}},
}};
const trackEl = new MockEl("track");
trackEl.setAttribute("kind", "subtitles");
trackEl.setAttribute("srclang", "en");
trackEl.setAttribute("label", "English");
trackEl.track = track;
video.appendChild(trackEl);
video.querySelectorAll = (sel) => (sel.includes("track") ? [trackEl] : []);
video.textTracks = [track];
video.textTracks.addEventListener = () => {{}};

[dmContainer, dmToggle, captionsBtn, captionsMenu, settingsBtn, settingsMenu, mobileDmPanel, mobileTrBody].forEach((el) => root.appendChild(el));

const scriptEl = new MockEl("script");
scriptEl.id = "miku-player-ui-script";
scriptEl.dataset.playerUiPanelsSrc = "/static/themes/modern/dist/js/player_ui_panels.min.js?v=test";
scriptEl.dataset.playerUiMenusSrc = "/static/themes/modern/dist/js/player_ui_menus.min.js?v=test";

const body = new MockEl("body");
body.appendChild(root);
body.appendChild(trCard);
body.appendChild(scriptEl);

const storage = createMockStorage();
storage.setItem("miku_player_captions_enabled", "1");
storage.setItem("miku_player_captions_lang", "en");

const doc = Object.assign(new EventTarget(), {{
  body,
  activeElement: null,
  fullscreenElement: null,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const loadCalls = [];
let pendingResolve = null;
let pendingReject = null;
let failNextMenus = true;

const win = Object.assign(new EventTarget(), {{
  document: doc,
  localStorage: storage,
  Element: MockEl,
  Event,
  CustomEvent,
  AbortController,
  I18n: {{ t: (k) => k }},
  innerWidth: 1280,
  innerHeight: 720,
  matchMedia: () => ({{ matches: false }}),
  getComputedStyle: () => ({{ paddingTop: "0px", paddingBottom: "0px", paddingLeft: "0px", paddingRight: "0px" }}),
  requestAnimationFrame: (cb) => setTimeout(() => cb(Date.now()), 0),
  cancelAnimationFrame: (id) => clearTimeout(id),
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  performance: {{ now: () => 0 }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);

win.helpers.loadScript = (id, src) => {{
  loadCalls.push({{ id, src }});
  if (id === "miku-player-ui-menus") {{
    if (failNextMenus) {{
      failNextMenus = false;
      return new Promise((_, reject) => {{
        pendingReject = reject;
      }});
    }}
    return new Promise((resolve) => {{
      pendingResolve = () => {{
        vm.runInContext(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"), ctx);
        resolve(win.MikuPlayerUIMenus);
      }};
    }});
  }}
  if (id === "miku-player-ui-panels") {{
    vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);
    return Promise.resolve(win.MikuPlayerUIPanels);
  }}
  return Promise.reject(new Error("Unexpected script: " + id));
}};

vm.runInContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);

(async () => {{
  win.MikuPlayerUI.mount(root, video, {{ isLive: false }});

  // 1. Mount must NOT call loadScript or eagerly build secondary DOM
  assert.strictEqual(loadCalls.length, 0, "mount() must not call loadScript");
  assert.strictEqual(captionsList.children.length, 0, "captionsList must stay empty on mount");
  assert.strictEqual(settingsList.children.length, 0, "settingsList must stay empty on mount");
  assert.strictEqual(mobileDmPanel.children.length, 0, "mobileDmPanel must stay empty on mount");
  assert.strictEqual(mobileTrBody.children.length, 0, "mobileTrBody must stay empty on mount");

  // 2. Saved captions and danmaku container style MUST still be restored on mount
  assert.ok(track.mode === "hidden" || track.mode === "showing", "restoreSavedCaptions() must run on mount, got " + track.mode);
  assert.ok(dmContainer.style.opacity !== "", "applyDanmakuContainerStyle() must run on mount");

  // 3. First click triggers menus load; concurrent click deduplicates; rejection resets for retry
  captionsBtn.dispatchEvent(new Event("click"));
  captionsBtn.dispatchEvent(new Event("click"));
  assert.strictEqual(loadCalls.length, 1, "Concurrent clicks must deduplicate loadScript");
  assert.strictEqual(loadCalls[0].id, "miku-player-ui-menus");
  assert.strictEqual(loadCalls[0].src, "/static/themes/modern/dist/js/player_ui_menus.min.js?v=test");

  pendingReject(new Error("network failure"));
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(captionsList.children.length, 0, "Failed load should leave captions unbuilt");

  // Retry after rejection must succeed and build captions menu
  captionsBtn.dispatchEvent(new Event("click"));
  assert.strictEqual(loadCalls.length, 2, "Rejected load must reset promise so next click retries");
  pendingResolve();
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(captionsList.querySelector('button[data-caption-track="0"]'), "Retry must populate captionsList");

  // 4. Expanding transcript loads panels module on demand
  trToggle.dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(loadCalls.length, 3, "Expanding transcript should load panels module");
  assert.strictEqual(loadCalls[2].id, "miku-player-ui-panels");
  assert.strictEqual(trList.querySelectorAll("button[data-transcript-cue]").length, 1);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_task10_transcript_deferred_render_delegated_click_binary_search_and_debounced_search(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const trCard = new MockEl("div");
trCard.id = "transcript-card";
const trToggle = new MockEl("button");
trToggle.id = "transcript-toggle";
trToggle.setAttribute("aria-expanded", "false");
const trBody = new MockEl("div");
trBody.id = "transcript-body";
trBody.classList.add("hidden");
const trList = new MockEl("div");
trList.id = "transcript-list";
const trSearch = new MockEl("input");
trSearch.id = "transcript-search";
trBody.appendChild(trSearch);
trBody.appendChild(trList);
trCard.appendChild(trToggle);
trCard.appendChild(trBody);

const body = new MockEl("body");
body.appendChild(trCard);

const doc = Object.assign(new EventTarget(), {{
  body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const timers = new Map();
let nextTimerId = 1;
const clearedTimers = [];

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  I18n: {{ t: (k) => k }},
  helpers: {{ formatDuration: (s) => String(Math.floor(s)) }},
  setTimeout: (fn, ms) => {{
    const id = nextTimerId++;
    timers.set(id, {{ fn, ms }});
    return id;
  }},
  clearTimeout: (id) => {{
    if (timers.delete(id)) clearedTimers.push(id);
  }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

const video = {{ currentTime: 0, paused: false }};
const cues = Array.from({{ length: 40 }}, (_, i) => ({{
  startTime: i * 5,
  endTime: i * 5 + 4,
  text: i === 25 ? "Special target cue" : "Line " + i,
}}));
const track = {{ label: "English", language: "en", cues }};
const ac = new AbortController();

const ctrl = win.MikuPlayerUIPanels.createTranscriptController({{
  video,
  signal: ac.signal,
  subtitleEntries: [{{ track, label: "English", lang: "en" }}],
  getPrimaryCaptionTrack: () => track,
  getOriginalCueTiming: (cue) => ({{ startTime: cue.startTime, endTime: cue.endTime }}),
  stripCueFormatting: (text) => String(text || ""),
  canSeek: () => true,
  updateScrubberVisual: () => {{}},
  isMobileSheetOpen: () => false,
  getMobileSheetMode: () => "settings",
  closeMobileSheet: () => {{}},
  isFullscreen: () => false,
  openDrawer: () => {{}},
  isDrawerTranscriptActive: () => false,
  mobileTranscriptSection: null,
  mobileTranscriptPanel: null,
}});

// 1. Collapsed transcript must cache cues without rendering DOM buttons
ctrl.init();
ctrl.onTrackLoad(track);
assert.strictEqual(trList.children.length, 0, "Collapsed transcript must not render cue DOM");

// syncActiveCue while hidden must be a no-op
video.currentTime = 12;
ctrl.syncActiveCue(12);
assert.strictEqual(trList.children.length, 0);

// 2. Expanding renders a bounded virtual window and highlights active cue at t=12 (index 2: 10..14)
ctrl.toggleDesktop();
const renderedAfterExpand = trList.querySelectorAll("button[data-transcript-cue]");
assert.ok(renderedAfterExpand.length > 0 && renderedAfterExpand.length < 40, "Expected bounded virtual window, got " + renderedAfterExpand.length);
assert.strictEqual(trList.querySelector('button[data-transcript-cue="2"]').getAttribute("aria-current"), "true");

// 3. Fast-path next cue (t=16 -> index 3) and binary search jump (t=126 -> index 25, off-screen auto-scroll)
video.currentTime = 16;
ctrl.syncActiveCue(16);
assert.strictEqual(trList.querySelector('button[data-transcript-cue="2"]').getAttribute("aria-current"), "false");
assert.strictEqual(trList.querySelector('button[data-transcript-cue="3"]').getAttribute("aria-current"), "true");

video.currentTime = 126;
ctrl.syncActiveCue(126);
const cue25 = trList.querySelector('button[data-transcript-cue="25"]');
assert.ok(cue25, "Off-screen active cue 25 must be scrolled into virtual window");
assert.strictEqual(cue25.getAttribute("aria-current"), "true");

// 4. Delegated click on cue button seeks video
const targetBtn = trList.querySelector('button[data-transcript-cue="25"]');
const clickEvt = new Event("click");
Object.defineProperty(clickEvt, "target", {{ value: targetBtn }});
trList.dispatchEvent(clickEvt);
assert.strictEqual(video.currentTime, 125, "Delegated cue click must seek to cue start time");

// 5. Search input is debounced and timer is cleared on destroy()
trSearch.value = "special target";
trSearch.dispatchEvent(new Event("input"));
assert.ok(trList.querySelectorAll("button[data-transcript-cue]").length > 1, "Search should be debounced, not immediate");
assert.strictEqual(timers.size, 1, "Expected 1 pending debounce timer");

// Flush debounce timer -> filters to 1 matching cue
for (const [id, t] of [...timers.entries()]) {{
  timers.delete(id);
  t.fn();
}}
assert.strictEqual(trList.querySelectorAll("button[data-transcript-cue]").length, 1, "Debounced search must filter to matching cue");

// Pending search timer is canceled on destroy()
trSearch.value = "line 1";
trSearch.dispatchEvent(new Event("input"));
assert.strictEqual(timers.size, 1);
ctrl.destroy();
assert.strictEqual(timers.size, 0, "destroy() must clear pending search debounce timer");
assert.ok(clearedTimers.length >= 1);
"""
        assert_node_script(self, script)

    def test_transcript_virtualization_2000_cues_cached_timestamps_and_raf_cleanup(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const trCard = new MockEl("div");
trCard.id = "transcript-card";
const trToggle = new MockEl("button");
trToggle.id = "transcript-toggle";
trToggle.setAttribute("aria-expanded", "false");
const trBody = new MockEl("div");
trBody.id = "transcript-body";
trBody.classList.add("hidden");
const trList = new MockEl("div");
trList.id = "transcript-list";
trList.scrollTop = 0;
trList.clientHeight = 320;
const trSearch = new MockEl("input");
trSearch.id = "transcript-search";
trBody.appendChild(trSearch);
trBody.appendChild(trList);
trCard.appendChild(trToggle);
trCard.appendChild(trBody);

const mobileSection = new MockEl("div");
const mobilePanel = new MockEl("div");
const body = new MockEl("body");
body.appendChild(trCard);
body.appendChild(mobileSection);
body.appendChild(mobilePanel);

const doc = Object.assign(new EventTarget(), {{
  body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const rafs = new Map();
let nextRafId = 1;
const cancelledRafs = [];
let formatCalls = 0;

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  I18n: {{ t: (k) => k }},
  helpers: {{
    formatDuration: (s) => {{
      formatCalls += 1;
      return "t:" + Math.floor(s);
    }},
  }},
  requestAnimationFrame: (cb) => {{
    const id = nextRafId++;
    rafs.set(id, cb);
    return id;
  }},
  cancelAnimationFrame: (id) => {{
    if (rafs.delete(id)) cancelledRafs.push(id);
  }},
  setTimeout,
  clearTimeout,
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

const cues = Array.from({{ length: 2000 }}, (_, i) => ({{
  startTime: i * 2,
  endTime: i * 2 + 1.8,
  text: "Transcript line " + i,
}}));
const track = {{ label: "English", language: "en", cues }};
const video = {{ currentTime: 0, duration: 4000, paused: false }};
let mobileOpen = false;
const ac = new AbortController();

const ctrl = win.MikuPlayerUIPanels.createTranscriptController({{
  video,
  signal: ac.signal,
  subtitleEntries: [{{ track, label: "English", lang: "en" }}],
  getPrimaryCaptionTrack: () => track,
  getOriginalCueTiming: (cue) => ({{ startTime: cue.startTime, endTime: cue.endTime }}),
  stripCueFormatting: (text) => String(text || ""),
  canSeek: () => true,
  updateScrubberVisual: () => {{}},
  isMobileSheetOpen: () => mobileOpen,
  getMobileSheetMode: () => "captions",
  closeMobileSheet: () => {{ mobileOpen = false; }},
  isFullscreen: () => false,
  openDrawer: () => {{}},
  isDrawerTranscriptActive: () => false,
  mobileTranscriptSection: mobileSection,
  mobileTranscriptPanel: mobilePanel,
}});

ctrl.toggleDesktop();
assert.strictEqual(formatCalls, 2000, "formatDuration should run once per cue in buildCueItems");
const desktopBtns = trList.querySelectorAll("button[data-transcript-cue]");
assert.ok(desktopBtns.length > 0 && desktopBtns.length < 40, "Desktop rendered DOM must stay bounded, got " + desktopBtns.length);

// Multiple scroll events coalesce into a single rAF and do not re-call formatDuration
trList.scrollTop = 4000;
trList.dispatchEvent(new Event("scroll"));
trList.scrollTop = 8000;
trList.dispatchEvent(new Event("scroll"));
assert.strictEqual(rafs.size, 1, "Scroll events must coalesce into one rAF");
for (const [id, cb] of [...rafs.entries()]) {{
  rafs.delete(id);
  cb(16);
}}
assert.strictEqual(formatCalls, 2000, "Scrolling must reuse cached formattedTime without calling formatDuration");
const scrolledBtns = trList.querySelectorAll("button[data-transcript-cue]");
assert.ok(scrolledBtns.length > 0 && scrolledBtns.length < 40);
assert.ok(Number(scrolledBtns[0].dataset.transcriptCue) > 150, "Window should advance on scroll");

// Off-screen active cue jump auto-scrolls and renders the active cue
video.currentTime = 3000.5;
ctrl.syncActiveCue(3000.5);
const active1500 = trList.querySelector('button[data-transcript-cue="1500"]');
assert.ok(active1500, "Off-screen cue 1500 must be brought into view and rendered");
assert.strictEqual(active1500.getAttribute("aria-current"), "true");
assert.strictEqual(formatCalls, 2000, "Auto-scroll render must not re-call formatDuration");

// Mobile transcript list is also virtualized with bounded DOM
mobileOpen = true;
ctrl.onMobileExpand();
const mobileList = mobilePanel.querySelector("[data-mobile-transcript-list]");
assert.ok(mobileList, "Mobile transcript list container must exist");
const mobileBtns = mobileList.querySelectorAll("button[data-transcript-cue]");
assert.ok(mobileBtns.length > 0 && mobileBtns.length < 40, "Mobile rendered DOM must stay bounded, got " + mobileBtns.length);

// Pending rAFs are cancelled in destroy()
trList.scrollTop = 12000;
trList.dispatchEvent(new Event("scroll"));
assert.strictEqual(rafs.size, 1);
ctrl.destroy();
assert.strictEqual(rafs.size, 0, "destroy() must cancel pending virtual render rAF");
assert.ok(cancelledRafs.length >= 1);
"""
        assert_node_script(self, script)

    def test_task11_danmaku_list_virtualization_raf_throttle_delegation_and_search(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const card = new MockEl("div");
card.id = "danmaku-list-card";
const toggle = new MockEl("button");
toggle.id = "danmaku-list-toggle";
toggle.setAttribute("aria-expanded", "false");
const panel = new MockEl("div");
panel.id = "danmaku-list-body";
panel.classList.add("hidden");
const search = new MockEl("input");
search.id = "danmaku-list-search";
const scroller = new MockEl("div");
scroller.id = "danmaku-list-viewport";
scroller.scrollTop = 0;
scroller.clientHeight = 200;
const spacer = new MockEl("div");
spacer.id = "danmaku-list-spacer";
const items = new MockEl("div");
items.id = "danmaku-list-items";
spacer.appendChild(items);
scroller.appendChild(spacer);
panel.appendChild(search);
panel.appendChild(scroller);
card.appendChild(toggle);
card.appendChild(panel);

let heightWrites = 0;
let _height = "";
Object.defineProperty(spacer.style, "height", {{
  get: () => _height,
  set: (v) => {{ heightWrites += 1; _height = v; }},
}});

const body = new MockEl("body");
body.appendChild(card);

const doc = Object.assign(new EventTarget(), {{
  body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const rafQueue = new Map();
let nextRaf = 1;
const timers = new Map();
let nextTimer = 1;

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  I18n: {{ t: (k) => k }},
  helpers: {{ formatDuration: (s) => String(Math.floor(s)) }},
  requestAnimationFrame: (cb) => {{
    const id = nextRaf++;
    rafQueue.set(id, cb);
    return id;
  }},
  cancelAnimationFrame: (id) => rafQueue.delete(id),
  setTimeout: (fn, ms) => {{
    const id = nextTimer++;
    timers.set(id, {{ fn, ms }});
    return id;
  }},
  clearTimeout: (id) => timers.delete(id),
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

const video = {{ currentTime: 0, duration: 300 }};
const blocked = [];
const ac = new AbortController();

const ctrl = win.MikuPlayerUIPanels.createDanmakuListController({{
  video,
  isLive: false,
  isAudio: false,
  signal: ac.signal,
  canSeek: () => true,
  updateScrubberVisual: () => {{}},
  getDanmakuSettings: () => ({{ keywords: [] }}),
  normalizeDanmakuKeywords: (arr) => arr.map((s) => String(s).trim().toLowerCase()).filter(Boolean),
  updateDanmakuSettings: (patch) => blocked.push(...(patch.keywords || [])),
  showHud: () => {{}},
}});

const comments = Array.from({{ length: 120 }}, (_, i) => ({{
  time: i * 2,
  text: i === 50 ? "Needle Comment" : "Danmaku " + i,
  mode: "rtl",
}}));

// 1. Setting comments while collapsed then expanding writes spacer height once
ctrl.init();
ctrl.setComments(comments);
ctrl.toggleDesktop();
assert.strictEqual(heightWrites, 1, "Initial render should write spacer height once");
const firstRowSnapshot = items.children[0];
assert.ok(firstRowSnapshot, "Expected rendered virtual rows");

// 2. Duplicate array reference is skipped without extra height write
ctrl.setComments(comments);
assert.strictEqual(heightWrites, 1, "Duplicate comment ref must not rewrite spacer height");

// 3. Multiple scroll events coalesce into a single rAF and skip rebuild when window unchanged
scroller.scrollTop = 2;
scroller.dispatchEvent(new Event("scroll"));
scroller.dispatchEvent(new Event("scroll"));
assert.strictEqual(rafQueue.size, 1, "Multiple scroll events must coalesce into 1 rAF");
for (const [id, cb] of [...rafQueue.entries()]) {{
  rafQueue.delete(id);
  cb();
}}
assert.strictEqual(heightWrites, 1, "Scroll must not rewrite spacer height when length unchanged");
assert.strictEqual(items.children[0], firstRowSnapshot, "Unchanged [start, end) window must skip DOM rebuild");

// 4. Delegated seek and block clicks work on items container
const seekBtn = items.children[1].querySelector('button[data-danmaku-action="seek"]');
assert.ok(seekBtn, "Expected delegated seek button");
const seekEvt = new Event("click");
Object.defineProperty(seekEvt, "target", {{ value: seekBtn }});
items.dispatchEvent(seekEvt);
assert.strictEqual(video.currentTime, 2, "Delegated seek button must seek video");

const blockBtn = items.children[1].querySelector('button[data-danmaku-action="block"]');
assert.ok(blockBtn, "Expected delegated block button");
const blockEvt = new Event("click");
Object.defineProperty(blockEvt, "target", {{ value: blockBtn }});
items.dispatchEvent(blockEvt);
assert.deepStrictEqual(blocked, ["danmaku 1"], "Delegated block button must add lowercased text");

// 5. Debounced search filters using pre-lowercased text
search.value = "NEEDLE";
search.dispatchEvent(new Event("input"));
assert.strictEqual(timers.size, 1, "Search input should be debounced");
for (const [id, t] of [...timers.entries()]) {{
  timers.delete(id);
  t.fn();
}}
assert.strictEqual(items.children.length, 1, "Debounced search must filter to 1 matching row");

// 6. Pending rAF and search timers are canceled on destroy()
scroller.scrollTop = 400;
scroller.dispatchEvent(new Event("scroll"));
search.value = "other";
search.dispatchEvent(new Event("input"));
assert.strictEqual(rafQueue.size, 1);
assert.strictEqual(timers.size, 1);
ctrl.destroy();
assert.strictEqual(rafQueue.size, 0, "destroy() must cancel pending rAF");
assert.strictEqual(timers.size, 0, "destroy() must clear pending search timer");
"""
        assert_node_script(self, script)

    def test_task12_danmaku_filtering_cache_and_fullscreen_resize_dedup(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment, createMockStorage }} = require({str(DOM_MOCK_PATH)!r});

// Part A: Verify player_ui.js syncFullscreenState skips dm.resize() when state unchanged
const root = new MockEl("div");
root.id = "player-wrapper";
const video = new MockEl("video");
video.id = "player";
video.duration = 120;
video.currentTime = 0;
video.paused = true;
video.textTracks = [];
const body = new MockEl("body");
body.appendChild(root);

const doc = Object.assign(new EventTarget(), {{
  body,
  activeElement: null,
  fullscreenElement: null,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

let dmResizeCount = 0;
const win = Object.assign(new EventTarget(), {{
  document: doc,
  localStorage: createMockStorage(),
  Element: MockEl,
  Event,
  CustomEvent,
  AbortController,
  I18n: {{ t: (k) => k }},
  innerWidth: 1280,
  innerHeight: 720,
  matchMedia: () => ({{ matches: false }}),
  getComputedStyle: () => ({{ paddingTop: "0px", paddingBottom: "0px" }}),
  dm: {{ resize: () => {{ dmResizeCount += 1; }} }},
  setTimeout: (fn) => {{ fn(); return 1; }},
  clearTimeout: () => {{}},
  setInterval: () => 1,
  clearInterval: () => {{}},
  requestAnimationFrame: (cb) => {{ cb(0); return 1; }},
  cancelAnimationFrame: () => {{}},
  performance: {{ now: () => 0 }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);

win.MikuPlayerUI.mount(root, video, {{ isLive: false }});
// Initial mount must not trigger dm.resize()
assert.strictEqual(dmResizeCount, 0, "Initial mount must not call dm.resize()");

// Spurious fullscreenchange with unchanged state (false -> false) must NOT call dm.resize()
doc.dispatchEvent(new Event("fullscreenchange"));
assert.strictEqual(dmResizeCount, 0, "Unchanged fullscreen state must not call dm.resize()");

// Actual fullscreen transition (false -> true) MUST call dm.resize()
doc.fullscreenElement = root;
doc.dispatchEvent(new Event("fullscreenchange"));
assert.strictEqual(dmResizeCount, 1, "Entering fullscreen must call dm.resize()");

// Repeated fullscreenchange while still fullscreen (true -> true) must NOT call dm.resize()
doc.dispatchEvent(new Event("fullscreenchange"));
assert.strictEqual(dmResizeCount, 1, "Repeated fullscreenchange without state change must not call dm.resize()");

// Part B: Static verification of Task 12 caching hooks in player.js
const playerSrc = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
assert.ok(playerSrc.includes("let cachedFilteredComments = null;"), "player.js must cache filtered comments");
assert.ok(playerSrc.includes("let lastHistogramDuration = null;"), "player.js must cache histogram duration");
assert.ok(playerSrc.includes("durationOnly: true"), "loadedmetadata/durationchange must use durationOnly option");
assert.ok(
  !playerSrc.includes('reason === "filter" || reason === "reset" || reason === "heatmap"'),
  "onDanmakuSettingsChange must not re-run publishDanmakuData on reason === heatmap"
);
"""
        assert_node_script(self, script)

    def test_vod_settings_renders_stats_for_nerds_with_deferred_menus_and_lazy_loads_on_click(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment, createMockStorage }} = require({str(DOM_MOCK_PATH)!r});

function runScenario(isAudio) {{
  const root = new MockEl("div");
  root.id = "player-wrapper";
  root.getBoundingClientRect = () => ({{ left: 0, top: 0, right: 800, bottom: 450, width: 800, height: 450 }});

  const settingsBtn = new MockEl("button");
  settingsBtn.id = "quality-btn";
  const settingsMenu = new MockEl("div");
  settingsMenu.id = "quality-menu";
  settingsMenu.classList.add("hidden");
  const settingsList = new MockEl("div");
  settingsList.id = "quality-list";
  settingsMenu.appendChild(settingsList);

  const statsOverlay = new MockEl("div");
  statsOverlay.id = "player-stats-overlay";
  statsOverlay.setAttribute("data-stats-overlay", "1");
  statsOverlay.hidden = true;
  statsOverlay.classList.add("hidden");

  const video = new MockEl("video");
  video.id = "player";
  video.duration = 120;
  video.currentTime = 0;
  video.paused = true;
  video.playbackRate = 1;
  video.textTracks = [];
  video.textTracks.addEventListener = () => {{}};

  root.appendChild(settingsBtn);
  root.appendChild(settingsMenu);
  root.appendChild(statsOverlay);

  const scriptEl = new MockEl("script");
  scriptEl.id = "miku-player-ui-script";
  scriptEl.dataset.playerUiMenusSrc = "/static/themes/modern/dist/js/player_ui_menus.min.js?v=test";

  const body = new MockEl("body");
  body.appendChild(root);
  body.appendChild(scriptEl);

  const doc = Object.assign(new EventTarget(), {{
    body,
    baseURI: "http://localhost:8000/video/BV1xx411c7mD",
    activeElement: null,
    fullscreenElement: null,
    createElement: (tag) => new MockEl(tag),
    createDocumentFragment: () => createMockFragment(),
    getElementById: (id) => body.querySelector("#" + id),
    querySelector: (sel) => body.querySelector(sel),
    querySelectorAll: (sel) => body.querySelectorAll(sel),
  }});

  const loadCalls = [];
  const win = Object.assign(new EventTarget(), {{
    document: doc,
    localStorage: createMockStorage(),
    Element: MockEl,
    Event,
    CustomEvent,
    AbortController,
    URL,
    I18n: {{ t: (k) => k }},
    innerWidth: 1280,
    innerHeight: 720,
    matchMedia: () => ({{ matches: false }}),
    getComputedStyle: () => ({{ paddingTop: "0px", paddingBottom: "0px", paddingLeft: "0px", paddingRight: "0px" }}),
    requestAnimationFrame: (cb) => setTimeout(() => cb(Date.now()), 0),
    cancelAnimationFrame: (id) => clearTimeout(id),
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    performance: {{ now: () => 0 }},
  }});
  win.window = win;
  win.globalThis = win;

  const ctx = vm.createContext(win);
  vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
  vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
  win.helpers.loadScript = (id, src) => {{
    loadCalls.push({{ id, src }});
    if (id === "miku-player-ui-menus") {{
      vm.runInContext(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"), ctx);
      return Promise.resolve(win.MikuPlayerUIMenus);
    }}
    return Promise.reject(new Error("Unexpected script: " + id));
  }};

  vm.runInContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);
  const ui = win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio }});
  ui.setupVodMenu({{
    sources: [{{ quality: 80, new_description: "1080P" }}],
    isDash: true,
    isAudio,
  }});

  assert.strictEqual(win.MikuPlayerUIMenus, undefined, "player_ui_menus must remain deferred during setupVodMenu");
  assert.strictEqual(loadCalls.length, 0, "setupVodMenu must not load player_ui_menus.js");

  // Open desktop settings menu synchronously without loading player_ui_menus.js
  settingsBtn.dispatchEvent(new Event("click"));
  assert.strictEqual(loadCalls.length, 0, "Opening settings menu must not trigger network load of player_ui_menus.js");

  const statsBtn = settingsList.querySelector("[data-stats-toggle]");
  assert.ok(statsBtn, "Stats for nerds row must exist in settings main view (isAudio=" + isAudio + ")");
  assert.strictEqual(statsBtn.getAttribute("role"), "menuitemcheckbox");
  assert.strictEqual(statsBtn.getAttribute("aria-checked"), "false");
  assert.ok(statsBtn.querySelector("[data-stats-switch-track]"));
  assert.ok(statsBtn.querySelector("[data-stats-switch-knob]"));

  // Clicking Stats for nerds lazy-loads player_ui_menus.js, opens overlay, and sets aria-checked=true
  statsBtn.dispatchEvent(new Event("click"));
  return new Promise((resolve) => setTimeout(resolve, 10)).then(() => {{
    assert.strictEqual(loadCalls.length, 1, "Clicking Stats for nerds must lazy-load player_ui_menus.js");
    assert.strictEqual(loadCalls[0].id, "miku-player-ui-menus");
    assert.strictEqual(statsOverlay.hidden, false, "Stats overlay must open on click");
    assert.strictEqual(statsBtn.getAttribute("aria-checked"), "true", "Stats switch must reflect open state");
    ui.destroy();
  }});
}}

Promise.resolve()
  .then(() => runScenario(false))
  .then(() => runScenario(true))
  .catch((err) => {{
    console.error(err);
    process.exit(1);
  }});
"""
        assert_node_script(self, script)

    def test_touch_danmaku_actions_and_scoped_dark_overlay_tokens(self):
        player_css = (ROOT / "static" / "themes" / "modern" / "css" / "player-input.css").read_text(encoding="utf-8")
        media_idx = player_css.index("@media (hover: none), (pointer: coarse)")
        media_block = player_css[media_idx : media_idx + 400]
        self.assertIn('[data-danmaku-row] button[data-danmaku-action="copy"]', media_block)
        self.assertIn('[data-danmaku-row] button[data-danmaku-action="block"]', media_block)
        self.assertIn("opacity: 1;", media_block)

        overlay_idx = player_css.index("[data-player-drawer],\n[data-mobile-sheet-panel]")
        overlay_block = player_css[overlay_idx : player_css.index("}", overlay_idx) + 1]
        self.assertIn("--md-sys-color-surface-container:", overlay_block)
        self.assertIn("--md-sys-color-on-surface:", overlay_block)
        self.assertIn("--md-sys-color-on-surface-variant:", overlay_block)
        self.assertIn("--md-sys-color-outline-variant:", overlay_block)

    def test_batch4_transcript_container_local_scroll_and_reduced_motion(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const trCard = new MockEl("div"); trCard.id = "transcript-card";
const trToggle = new MockEl("button"); trToggle.id = "transcript-toggle";
const trBody = new MockEl("div"); trBody.id = "transcript-body"; trBody.classList.add("hidden");
const trAuto = new MockEl("button"); trAuto.id = "transcript-autoscroll"; trAuto.setAttribute("aria-pressed", "true");
const trList = new MockEl("div"); trList.id = "transcript-list";
trCard.appendChild(trToggle);
trCard.appendChild(trBody);
trBody.appendChild(trAuto);
trBody.appendChild(trList);
body.appendChild(trCard);

const doc = Object.assign(new EventTarget(), {{
  body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

let reducedMotion = false;
const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  I18n: {{ t: (k) => k }},
  helpers: {{ formatDuration: (s) => String(Math.floor(s)) }},
  matchMedia: (q) => ({{ matches: q.includes("prefers-reduced-motion") ? reducedMotion : false }}),
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

const video = {{ currentTime: 0, paused: false }};
const cues = Array.from({{ length: 40 }}, (_, i) => ({{
  startTime: i * 5,
  endTime: i * 5 + 4,
  text: "Line " + i,
}}));
const track = {{ label: "English", language: "en", cues }};
const ac = new AbortController();

const ctrl = win.MikuPlayerUIPanels.createTranscriptController({{
  video,
  signal: ac.signal,
  subtitleEntries: [{{ track, label: "English", lang: "en" }}],
  getPrimaryCaptionTrack: () => track,
  getOriginalCueTiming: (cue) => ({{ startTime: cue.startTime, endTime: cue.endTime }}),
  stripCueFormatting: (text) => String(text || ""),
  canSeek: () => true,
  updateScrubberVisual: () => {{}},
  isMobileSheetOpen: () => false,
  getMobileSheetMode: () => "settings",
  closeMobileSheet: () => {{}},
  isFullscreen: () => false,
  openDrawer: () => {{}},
  isDrawerTranscriptActive: () => false,
  mobileTranscriptSection: null,
  mobileTranscriptPanel: null,
}});

const scrollCalls = [];
trList.clientHeight = 200;
trList.scrollHeight = 1440;
trList.scrollTop = 0;
trList.getBoundingClientRect = () => ({{ top: 100, bottom: 300, height: 200 }});
trList.scrollTo = (opts) => {{
  scrollCalls.push(opts);
  trList.scrollTop = opts.top;
}};

let cardScrollCalls = 0;
trCard.scrollIntoView = () => {{ cardScrollCalls += 1; }};

// 1. openPanel preserves explicit card.scrollIntoView
ctrl.openPanel();
assert.strictEqual(cardScrollCalls, 1, "openPanel must preserve els.card.scrollIntoView");

// 2. In-window cue outside visible viewport scrolls container smoothly, never cue.scrollIntoView
const cue3 = trList.querySelector('button[data-transcript-cue="3"]');
assert.ok(cue3);
let cueScrollIntoViewCalled = false;
cue3.scrollIntoView = () => {{ cueScrollIntoViewCalled = true; }};
cue3.getBoundingClientRect = () => ({{ top: 320, bottom: 356, height: 36 }});
scrollCalls.length = 0;
video.currentTime = 16;
ctrl.syncActiveCue(16);
assert.strictEqual(cueScrollIntoViewCalled, false, "syncActiveCue must never call nextBtn.scrollIntoView");
assert.strictEqual(scrollCalls.length, 1);
assert.strictEqual(scrollCalls[0].top, 56);
assert.strictEqual(scrollCalls[0].behavior, "smooth");

// 3. Reduced motion uses behavior: "auto"
reducedMotion = true;
const cue4 = trList.querySelector('button[data-transcript-cue="4"]');
cue4.getBoundingClientRect = () => ({{ top: 340, bottom: 376, height: 36 }});
scrollCalls.length = 0;
video.currentTime = 21;
ctrl.syncActiveCue(21);
assert.strictEqual(scrollCalls.length, 1);
assert.strictEqual(scrollCalls[0].behavior, "auto", "prefers-reduced-motion must use auto behavior");

// 4. Zero-height container skips scrolling completely
trList.clientHeight = 0;
scrollCalls.length = 0;
video.currentTime = 126;
ctrl.syncActiveCue(126);
assert.strictEqual(scrollCalls.length, 0, "Zero-height transcript list must skip scrolling");

ctrl.destroy();
"""
        assert_node_script(self, script)

    def test_batch4_settings_submenu_reposition_and_lazy_hydration_race(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const root = new MockEl("div");
root.dataset.playerUiMenusSrc = "/menus.js";
root.getBoundingClientRect = () => ({{ left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 }});
root.clientWidth = 640;
root.clientHeight = 360;
const video = new MockEl("video");
video.duration = 120;
video.currentTime = 0;
video.volume = 1;
video.playbackRate = 1;
video.paused = true;
video.play = () => Promise.resolve();
video.pause = () => {{}};

const settingsBtn = new MockEl("button");
settingsBtn.id = "quality-btn";
settingsBtn.getBoundingClientRect = () => ({{ left: 580, top: 320, right: 620, bottom: 350, width: 40, height: 30 }});
const settingsMenu = new MockEl("div");
settingsMenu.id = "quality-menu";
settingsMenu.classList.add("opacity-0", "pointer-events-none");
const settingsList = new MockEl("div");
settingsList.id = "quality-list";
settingsMenu.appendChild(settingsList);
root.appendChild(video);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);
body.appendChild(root);

let pendingLoadResolve = null;
const doc = Object.assign(new EventTarget(), {{
  body,
  documentElement: new MockEl("html"),
  activeElement: null,
  fullscreenElement: null,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const origFocus = MockEl.prototype.focus;
MockEl.prototype.focus = function () {{
  doc.activeElement = this;
  return origFocus ? origFocus.call(this) : undefined;
}};
MockEl.prototype.replaceWith = function (next) {{
  const p = this.parentNode;
  if (!p) return;
  const idx = p.children.indexOf(this);
  if (idx >= 0) {{
    p.children[idx] = next;
    next.parentNode = p;
    next.parentElement = p;
    this.parentNode = null;
    this.parentElement = null;
  }}
}};

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  innerWidth: 1280,
  innerHeight: 720,
  matchMedia: () => ({{ matches: false }}),
  getComputedStyle: () => ({{ paddingLeft: "0", paddingRight: "0", paddingTop: "0", paddingBottom: "0" }}),
  I18n: {{ t: (k) => k }},
  localStorage: {{ getItem: () => null, setItem: () => {{}} }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js")!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "danmaku_settings.js")!r}, "utf8"), ctx);
win.helpers.loadScript = () => new Promise((resolve) => {{ pendingLoadResolve = resolve; }});
vm.runInContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);

const ui = win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false, menusScriptSrc: "/menus.js" }});
win.MikuPlayerUI.setupVodMenu({{
  sources: [{{ quality: 80, new_description: "1080P" }}],
  isDash: false,
}});

// Open settings menu
settingsBtn.dispatchEvent(new Event("click"));
const mainView = settingsList.querySelector('[data-menu-view="main"]');
assert.strictEqual(mainView.hidden, false);

// Click Sleep Timer (empty lazy placeholder -> defers switch until hydration completes)
const sleepNav = Array.from(mainView.querySelectorAll("button")).find((b) =>
  b.querySelector("[data-sleep-value]")
);
assert.ok(sleepNav, "Expected sleep timer nav row");
sleepNav.dispatchEvent(new Event("click"));
assert.strictEqual(mainView.hidden, false, "Empty lazy placeholder must stay on main view until hydrated");
assert.ok(typeof pendingLoadResolve === "function", "Expected lazy loadScript promise");

// Close settings before hydration resolves -> stale transition must be ignored
settingsBtn.dispatchEvent(new Event("click"));
vm.runInContext(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"), ctx);
pendingLoadResolve(win.MikuPlayerUIMenus);

Promise.resolve().then(() => new Promise((r) => setTimeout(r, 10))).then(() => {{
  const sleepView = settingsList.querySelector('[data-menu-view="sleep"]');
  assert.ok(sleepView && sleepView.hidden === true, "Stale lazy hydration after closeSettings must not reveal submenu");

  // Reopen settings and switch to Sleep Timer now that it is hydrated -> positions & focuses
  settingsBtn.dispatchEvent(new Event("click"));
  const sleepNav2 = Array.from(
    settingsList.querySelector('[data-menu-view="main"]').querySelectorAll("button")
  ).find((b) => b.querySelector("[data-sleep-value]"));
  sleepNav2.dispatchEvent(new Event("click"));
  assert.strictEqual(sleepView.hidden, false, "Hydrated submenu must become visible");
  assert.ok(sleepView.contains(doc.activeElement), "Focus must move into opened submenu");
  ui.destroy();
}}).catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_transcript_controller_rebinds_scroll_click_and_mobile_search_across_remount(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const trCard = new MockEl("div");
trCard.id = "transcript-card";
const trToggle = new MockEl("button");
trToggle.id = "transcript-toggle";
trToggle.setAttribute("aria-expanded", "false");
const trBody = new MockEl("div");
trBody.id = "transcript-body";
trBody.classList.add("hidden");
const trList = new MockEl("div");
trList.id = "transcript-list";
trList.clientHeight = 200;
const trSearch = new MockEl("input");
trSearch.id = "transcript-search";
trBody.appendChild(trSearch);
trBody.appendChild(trList);
trCard.appendChild(trToggle);
trCard.appendChild(trBody);

const mobileSection = new MockEl("div");
mobileSection.classList.add("hidden");
const mobilePanel = new MockEl("div");
mobileSection.appendChild(mobilePanel);

const body = new MockEl("body");
body.appendChild(trCard);
body.appendChild(mobileSection);

const doc = Object.assign(new EventTarget(), {{
  body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const video = new MockEl("video");
video.duration = 600;
video.currentTime = 0;

const cues = [];
for (let i = 0; i < 80; i++) {{
  cues.push({{ startTime: i * 5, endTime: i * 5 + 4, text: i === 55 ? "unique needle phrase" : "Cue line " + i }});
}}
const track = {{ kind: "subtitles", label: "English", language: "en", mode: "hidden", cues }};

let seekCalls = 0;
const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  I18n: {{ t: (k) => k }},
  requestAnimationFrame: (cb) => {{
    cb(Date.now());
    return 1;
  }},
  cancelAnimationFrame: () => {{}},
  setTimeout,
  clearTimeout,
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

function mountCtrl() {{
  const ac = new AbortController();
  const ctrl = win.MikuPlayerUIPanels.createTranscriptController({{
    video,
    subtitleEntries: [{{ track, label: "English" }}],
    signal: ac.signal,
    mobileTranscriptSection: mobileSection,
    mobileTranscriptPanel: mobilePanel,
    canSeek: () => true,
    updateScrubberVisual: () => {{ seekCalls += 1; }},
    formatDuration: (s) => String(s),
    getOriginalCueTiming: (cue) => ({{ startTime: cue.startTime, endTime: cue.endTime }}),
    stripCueFormatting: (s) => String(s || ""),
    getPrimaryCaptionTrack: () => track,
    isMobileSheetOpen: () => true,
    getMobileSheetMode: () => "captions",
    closeMobileSheet: () => {{}},
    isFullscreen: () => false,
    openDrawer: () => {{}},
    isDrawerTranscriptActive: () => false,
    onExpandedChange: () => {{}},
  }});
  ctrl.init();
  ctrl.refreshForTrack(track);
  return {{ ac, ctrl }};
}}

(async () => {{
  const m1 = mountCtrl();
  m1.ctrl.toggleDesktop();
  m1.ctrl.onMobileExpand();
  m1.ctrl.ensureMobileDom();
  assert.strictEqual(trList._mikuTranscriptDelegated, undefined, "Must not attach DOM expando flag");
  assert.strictEqual(trList._mikuTranscriptScrollBound, undefined, "Must not attach DOM expando flag");

  const mobileSearch = mobilePanel.querySelector("[data-mobile-transcript-search]");
  const mobileList = mobilePanel.querySelector("[data-mobile-transcript-list]");
  assert.ok(mobileSearch && mobileList, "Mobile transcript DOM should be created");

  m1.ctrl.destroy();
  m1.ac.abort();

  trBody.classList.add("hidden");
  trList.scrollTop = 0;
  video.currentTime = 0;
  seekCalls = 0;

  const m2 = mountCtrl();
  m2.ctrl.toggleDesktop();
  trList.scrollTop = 2000;
  trList.dispatchEvent(new Event("scroll"));
  const renderedBtns = Array.from(trList.querySelectorAll("button")).filter(
    (b) => b.dataset && b.dataset.transcriptCue !== undefined
  );
  assert.ok(renderedBtns.length > 0, "Virtualized cues should render after scroll on remount");
  const maxIdx = Math.max(...renderedBtns.map((b) => Number(b.dataset.transcriptCue)));
  assert.ok(maxIdx > 20, "Scroll virtualization must advance past initial window after remount, got maxIdx=" + maxIdx);

  const targetBtn = renderedBtns[0];
  const clickEvt = new Event("click", {{ bubbles: true }});
  Object.defineProperty(clickEvt, "target", {{ value: targetBtn }});
  trList.dispatchEvent(clickEvt);
  assert.strictEqual(video.currentTime, Number(targetBtn.dataset.cueStart), "Click-to-seek must work after remount");
  assert.strictEqual(seekCalls, 1, "Click listener must fire exactly once per click");

  m2.ctrl.onMobileExpand();
  m2.ctrl.ensureMobileDom();
  assert.strictEqual(mobilePanel.querySelector("[data-mobile-transcript-search]"), mobileSearch, "Must reuse mobile search input");
  mobileSearch.value = "needle";
  mobileSearch.dispatchEvent(new Event("input"));
  await new Promise((r) => setTimeout(r, 180));
  const filteredMobileBtns = Array.from(mobileList.querySelectorAll("button")).filter(
    (b) => b.dataset && b.dataset.transcriptCue !== undefined
  );
  assert.strictEqual(filteredMobileBtns.length, 1, "Rebound mobile search input must filter cues after remount");
  assert.strictEqual(filteredMobileBtns[0].dataset.transcriptCue, "55");

  m2.ctrl.destroy();
  m2.ac.abort();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_transcript_variable_heights_keyed_reuse_and_mobile_sync(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const trCard = new MockEl("div"); trCard.id = "transcript-card";
const trToggle = new MockEl("button"); trToggle.id = "transcript-toggle";
const trBody = new MockEl("div"); trBody.id = "transcript-body"; trBody.classList.add("hidden");
const trAuto = new MockEl("button"); trAuto.id = "transcript-autoscroll"; trAuto.setAttribute("aria-pressed", "true");
const trList = new MockEl("div"); trList.id = "transcript-list";
trList.clientHeight = 200;
trList.clientWidth = 320;
trList.scrollTop = 0;
trCard.appendChild(trToggle);
trCard.appendChild(trBody);
trBody.appendChild(trAuto);
trBody.appendChild(trList);
body.appendChild(trCard);

const mobileSection = new MockEl("div");
const mobilePanel = new MockEl("div");
body.appendChild(mobileSection);
body.appendChild(mobilePanel);

const doc = Object.assign(new EventTarget(), {{
  body,
  activeElement: null,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const observers = [];
class FakeResizeObserver {{
  constructor(cb) {{
    this.cb = cb;
    this.targets = new Set();
    this.disconnected = false;
    observers.push(this);
  }}
  observe(el) {{ this.targets.add(el); }}
  unobserve(el) {{ this.targets.delete(el); }}
  disconnect() {{ this.targets.clear(); this.disconnected = true; }}
}}

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  ResizeObserver: FakeResizeObserver,
  I18n: {{ t: (k) => k }},
  helpers: {{ formatDuration: (s) => String(Math.floor(s)) }},
  matchMedia: () => ({{ matches: false }}),
  requestAnimationFrame: (cb) => {{ cb(Date.now()); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout,
  clearTimeout,
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

const video = {{ currentTime: 0, paused: false }};
const cues = Array.from({{ length: 80 }}, (_, i) => ({{
  startTime: i * 3,
  endTime: i * 3 + 2.5,
  text: i % 5 === 0 ? "Wrapped long cue " + i + " ".repeat(20) : "Short " + i,
}}));
const track = {{ label: "English", language: "en", cues }};
const ac = new AbortController();

const ctrl = win.MikuPlayerUIPanels.createTranscriptController({{
  video,
  signal: ac.signal,
  subtitleEntries: [{{ track, label: "English", lang: "en" }}],
  getPrimaryCaptionTrack: () => track,
  getOriginalCueTiming: (cue) => ({{ startTime: cue.startTime, endTime: cue.endTime }}),
  stripCueFormatting: (text) => String(text || ""),
  canSeek: () => true,
  updateScrubberVisual: () => {{}},
  isMobileSheetOpen: () => true,
  getMobileSheetMode: () => "captions",
  closeMobileSheet: () => {{}},
  isFullscreen: () => false,
  openDrawer: () => {{}},
  isDrawerTranscriptActive: () => false,
  mobileTranscriptSection: mobileSection,
  mobileTranscriptPanel: mobilePanel,
}});
ctrl.init();
ctrl.toggleDesktop();

const desktopScrollCalls = [];
trList.scrollTo = (opts) => {{
  desktopScrollCalls.push(opts);
  trList.scrollTop = opts.top;
}};

const cue2Before = trList.querySelector('button[data-transcript-cue="2"]');
assert.ok(cue2Before);
doc.activeElement = cue2Before;

trList.scrollTop = 100;
trList.dispatchEvent(new Event("scroll"));
const cue2After = trList.querySelector('button[data-transcript-cue="2"]');
assert.strictEqual(cue2After, cue2Before);

const rowObserver = observers.find((o) => o.targets.has(cue2After));
assert.ok(rowObserver);
cue2After.offsetHeight = 140;
trList.scrollTop = 400;
rowObserver.cb([{{ target: cue2After }}]);
assert.strictEqual(trList.scrollTop, 440);

ctrl.onMobileExpand();
ctrl.ensureMobileDom();
const mobileList = mobilePanel.querySelector("[data-mobile-transcript-list]");
assert.ok(mobileList);
mobileList.clientHeight = 200;
mobileList.scrollTop = 0;
const mobileScrollCalls = [];
mobileList.scrollTo = (opts) => {{
  mobileScrollCalls.push(opts);
  mobileList.scrollTop = opts.top;
}};

video.currentTime = 180;
ctrl.syncActiveCue(180);
assert.ok(desktopScrollCalls.length >= 1);
assert.strictEqual(desktopScrollCalls[desktopScrollCalls.length - 1].behavior, "auto");
assert.ok(mobileScrollCalls.length >= 1);
assert.strictEqual(mobileScrollCalls[mobileScrollCalls.length - 1].behavior, "auto");

const dmCard = new MockEl("div"); dmCard.id = "danmaku-list-card";
const dmToggle = new MockEl("button"); dmToggle.id = "danmaku-list-toggle";
const dmBody = new MockEl("div"); dmBody.id = "danmaku-list-body"; dmBody.classList.add("hidden");
const dmViewport = new MockEl("div"); dmViewport.id = "danmaku-list-viewport";
dmViewport.clientHeight = 160;
dmViewport.scrollTop = 0;
const dmSpacer = new MockEl("div"); dmSpacer.id = "danmaku-list-spacer";
const dmItems = new MockEl("div"); dmItems.id = "danmaku-list-items";
dmSpacer.appendChild(dmItems);
dmViewport.appendChild(dmSpacer);
dmBody.appendChild(dmViewport);
dmCard.appendChild(dmToggle);
dmCard.appendChild(dmBody);
body.appendChild(dmCard);

const dmCtrl = win.MikuPlayerUIPanels.createDanmakuListController({{
  video,
  signal: ac.signal,
  isLive: false,
  isAudio: false,
  canSeek: () => true,
  updateScrubberVisual: () => {{}},
  getDanmakuSettings: () => ({{ blockedKeywords: [] }}),
  normalizeDanmakuKeywords: (k) => k || [],
  updateDanmakuSettings: () => {{}},
  showHud: () => {{}},
}});
video.currentTime = 0;
dmCtrl.init();
dmCtrl.setComments(Array.from({{ length: 60 }}, (_, i) => ({{ time: i * 2, text: "DM " + i, uid: "u" + i }})));
dmCtrl.toggleDesktop();
const dmRow2Before = dmItems.querySelector('[data-danmaku-row="2"]');
assert.ok(dmRow2Before);
dmViewport.scrollTop = 40;
dmViewport.dispatchEvent(new Event("scroll"));
const dmRow2After = dmItems.querySelector('[data-danmaku-row="2"]');
assert.strictEqual(dmRow2After, dmRow2Before);
dmCtrl.destroy();

ctrl.destroy();
assert.ok(observers.every((o) => o.disconnected));
ac.abort();
"""
        assert_node_script(self, script)

    def test_fullscreen_drawer_title_sync_and_late_source_mounting(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const drawer = new MockEl("aside");
drawer.classList.add("hidden");
const drawerTitle = new MockEl("span");
drawerTitle.setAttribute("data-player-drawer-title", "");
const drawerTabs = new MockEl("div");
const drawerBody = new MockEl("div");
drawer.appendChild(drawerTitle);
drawer.appendChild(drawerTabs);
drawer.appendChild(drawerBody);
body.appendChild(drawer);

const playlistHome = new MockEl("div");
playlistHome.setAttribute("data-playlist-home", "");
const playlistContent = new MockEl("div");
playlistContent.setAttribute("data-playlist-content", "");
playlistHome.appendChild(playlistContent);
body.appendChild(playlistHome);

const transcriptHome = new MockEl("div");
transcriptHome.setAttribute("data-transcript-home", "");
const transcriptContent = new MockEl("div");
transcriptContent.setAttribute("data-transcript-content", "");
transcriptHome.appendChild(transcriptContent);
body.appendChild(transcriptHome);

const doc = Object.assign(new EventTarget(), {{
  body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  I18n: {{ t: (k) => k }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

const subtitleEntries = [];
const drawerCtrl = win.MikuPlayerUIPanels.createFullscreenDrawerController({{
  drawer,
  drawerTabs,
  drawerBody,
  drawerToggleBtn: new MockEl("button"),
  drawerCloseBtn: null,
  isFullscreen: () => true,
  isLive: false,
  subtitleEntries,
  getDanmakuCommentsLength: () => 0,
  getTranscriptCtrl: () => ({{ activateInDrawer: () => {{}}, refreshWindow: () => {{}}, restoreExpandedState: () => {{}} }}),
  getDanmakuListCtrl: () => null,
  isSettingsOpen: () => false,
  closeSettings: () => {{}},
  isChaptersOpen: () => false,
  closeChapters: () => {{}},
  showControls: () => {{}},
  scheduleIdle: () => {{}},
  onDrawerStateChange: () => {{}},
}});

drawerCtrl.open();
assert.strictEqual(drawerTitle.textContent, "Playlist");
assert.strictEqual(drawer.getAttribute("aria-label"), "Playlist");
assert.strictEqual(drawerTabs.classList.contains("hidden"), true);

subtitleEntries.push({{ label: "English", lang: "en" }});
drawerCtrl.mountContent();
assert.strictEqual(drawerTabs.classList.contains("hidden"), false);
assert.strictEqual(drawerCtrl.getActivePanelKey(), "playlist");
assert.strictEqual(drawerTitle.textContent, "Playlist");

const trTab = drawerTabs.querySelector('[data-drawer-tab="transcript"]');
assert.ok(trTab);
trTab.dispatchEvent(new Event("click"));
assert.strictEqual(drawerCtrl.getActivePanelKey(), "transcript");
assert.strictEqual(drawerTitle.textContent, "Transcript");
assert.strictEqual(drawer.getAttribute("aria-label"), "Transcript");

let restoreScrollTarget = null;
win.helpers = {{
  scrollActivePlaylistItem: (el) => {{
    restoreScrollTarget = el;
    return true;
  }},
}};
drawerCtrl.restoreContent();
assert.strictEqual(restoreScrollTarget, playlistContent, "restoreContent must re-scroll playlist after DOM reparenting");
"""
        assert_node_script(self, script)

    def test_danmaku_list_36px_stride_and_untracked_placeholder_pruning(self):
        script = f"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(Path("tests/js/dom_mock.js").resolve())!r});

const body = new MockEl("body");
const card = new MockEl("div"); card.id = "danmaku-list-card";
const toggle = new MockEl("button"); toggle.id = "danmaku-list-toggle"; card.appendChild(toggle);
const bodyEl = new MockEl("div"); bodyEl.id = "danmaku-list-body"; bodyEl.classList.add("hidden"); card.appendChild(bodyEl);
const countEl = new MockEl("span"); countEl.id = "danmaku-list-count"; card.appendChild(countEl);
const searchEl = new MockEl("input"); searchEl.id = "danmaku-list-search"; bodyEl.appendChild(searchEl);
const viewport = new MockEl("div"); viewport.id = "danmaku-list-viewport"; viewport.clientHeight = 288; viewport.scrollTop = 0; bodyEl.appendChild(viewport);
const spacer = new MockEl("div"); spacer.id = "danmaku-list-spacer"; viewport.appendChild(spacer);
const items = new MockEl("div"); items.id = "danmaku-list-items"; spacer.appendChild(items);

// Initial server-rendered placeholder inside #danmaku-list-items
const placeholder = new MockEl("p");
placeholder.textContent = "No danmaku loaded";
items.appendChild(placeholder);
body.appendChild(card);

const doc = Object.assign(new EventTarget(), {{
  body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  I18n: {{ t: (k) => k }},
  helpers: {{ formatDuration: (s) => String(s) }},
  requestAnimationFrame: (cb) => {{ cb(Date.now()); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout,
  clearTimeout,
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

const video = {{ currentTime: 0, duration: 600 }};
const ctrl = win.MikuPlayerUIPanels.createDanmakuListController({{
  video,
  signal: new AbortController().signal,
  isLive: false,
  isAudio: false,
  canSeek: () => true,
  formatTime: (s) => String(s),
  updateScrubberVisual() {{}},
  copyText() {{}},
  showHud() {{}},
  blockKeyword() {{}},
}});
ctrl.init();

// 1. Expand on empty dataset: server-rendered placeholder must be pruned, only emptyEl remains, spacer=auto
ctrl.toggleDesktop();
assert.strictEqual(spacer.style.height, "auto");
assert.strictEqual(items.children.length, 1, "stray placeholder must be pruned on empty render");
assert.strictEqual(items.children[0].textContent, "No matching danmaku");

// 2. Re-inject a stray placeholder and populate 50 comments: placeholder pruned, spacer = 50*36 - 4 = 1796px
const stray = new MockEl("p");
stray.textContent = "No danmaku loaded";
items.appendChild(stray);
const comments = Array.from({{ length: 50 }}, (_, i) => ({{ time: i * 5, text: "dm " + i, mode: "rtl" }}));
ctrl.setComments(comments);
assert.strictEqual(spacer.style.height, "1796px", "spacer height must be total * 36 - 4");
assert.strictEqual(
  items.children.some((el) => el.textContent === "No danmaku loaded"),
  false,
  "stray placeholder must be pruned on populated render"
);

// 3. Scroll down to y=720 (row 20 with 36px stride; start = 20 - 6 = 14 -> translateY(504px))
viewport.scrollTop = 720;
ctrl.renderWindow();
assert.strictEqual(items.style.transform, "translateY(504px)");

// 4. syncFollow at t=100 (idx=20) positions scrollTop to 20*36 - 2*36 = 648
viewport.scrollTop = 0;
ctrl.syncFollow(100);
assert.strictEqual(viewport.scrollTop, 648, "syncFollow must use 36px stride");
"""
        assert_node_script(self, script)

    def test_danmaku_list_filter_resets_scroll_and_clamps_stale_offset(self):
        script = f"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(Path("tests/js/dom_mock.js").resolve())!r});

const body = new MockEl("body");
const card = new MockEl("div"); card.id = "danmaku-list-card";
const toggle = new MockEl("button"); toggle.id = "danmaku-list-toggle"; card.appendChild(toggle);
const bodyEl = new MockEl("div"); bodyEl.id = "danmaku-list-body"; bodyEl.classList.add("hidden"); card.appendChild(bodyEl);
const countEl = new MockEl("span"); countEl.id = "danmaku-list-count"; card.appendChild(countEl);
const searchEl = new MockEl("input"); searchEl.id = "danmaku-list-search"; bodyEl.appendChild(searchEl);
const viewport = new MockEl("div"); viewport.id = "danmaku-list-viewport"; viewport.clientHeight = 288; viewport.scrollTop = 0; bodyEl.appendChild(viewport);
const spacer = new MockEl("div"); spacer.id = "danmaku-list-spacer"; viewport.appendChild(spacer);
const items = new MockEl("div"); items.id = "danmaku-list-items"; spacer.appendChild(items);
body.appendChild(card);

const doc = Object.assign(new EventTarget(), {{
  body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  AbortController,
  I18n: {{ t: (k) => k }},
  helpers: {{ formatDuration: (s) => String(s) }},
  requestAnimationFrame: (cb) => {{ cb(Date.now()); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout: (cb) => {{ cb(); return 1; }},
  clearTimeout: () => {{}},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), ctx);

const ctrl = win.MikuPlayerUIPanels.createDanmakuListController({{
  video: {{ currentTime: 0, duration: 1000 }},
  signal: new AbortController().signal,
  isLive: false,
  isAudio: false,
  canSeek: () => true,
  formatTime: (s) => String(s),
  updateScrubberVisual() {{}},
  copyText() {{}},
  showHud() {{}},
  blockKeyword() {{}},
}});
ctrl.init();
ctrl.toggleDesktop();

const comments = Array.from({{ length: 1000 }}, (_, i) => ({{
  time: i,
  text: i < 3 ? "rare_needle_" + i : "common_comment_" + i,
  mode: "rtl",
}}));
ctrl.setComments(comments);

// Scroll deep into the 1000-item list
viewport.scrollTop = 10800;
ctrl.renderWindow();
assert.ok(items.children.length > 0);

// 1. Filter to 3 matches -> scrollTop resets to 0 and all 3 rows render at translateY(0px)
searchEl.value = "rare_needle";
searchEl.dispatchEvent(new Event("input"));
assert.strictEqual(viewport.scrollTop, 0, "Filter update must reset scrollTop to 0");
assert.strictEqual(items.style.transform, "translateY(0px)");
assert.strictEqual(items.children.length, 3, "All 3 filtered rows must render");

// 2. Direct renderWindow() call with stale scrollTop clamps to valid range instead of rendering 0 rows
viewport.scrollTop = 10800;
ctrl.renderWindow();
assert.strictEqual(viewport.scrollTop, 0, "Stale scrollTop must be clamped when list is shorter than viewport");
assert.strictEqual(items.style.transform, "translateY(0px)");
assert.strictEqual(items.children.length, 3);

// 3. Filter to 0 matches after scrolling -> empty message renders at translateY(0px) with scrollTop=0
searchEl.value = "";
searchEl.dispatchEvent(new Event("input"));
viewport.scrollTop = 10800;
ctrl.renderWindow();
searchEl.value = "no_such_danmaku_xyz";
searchEl.dispatchEvent(new Event("input"));
assert.strictEqual(viewport.scrollTop, 0, "Empty filter must reset scrollTop to 0");
assert.strictEqual(spacer.style.height, "auto", "Empty filter must set spacer height to auto so empty state is not collapsed");
assert.strictEqual(items.style.transform, "translateY(0px)", "Empty message must sit at translateY(0px)");
assert.strictEqual(items.children.length, 1);
assert.strictEqual(items.children[0].textContent, "No matching danmaku");

// 4. Clearing filter restores full list at top
searchEl.value = "";
searchEl.dispatchEvent(new Event("input"));
assert.strictEqual(viewport.scrollTop, 0);
assert.strictEqual(spacer.style.height, String(1000 * 36 - 4) + "px");
assert.strictEqual(countEl.textContent, "1000");
assert.ok(items.children.length > 0);

// 5. setComments while collapsed still resets scrollTop
viewport.scrollTop = 9000;
ctrl.toggleDesktop(); // collapse
ctrl.setComments(comments.slice(0, 5));
assert.strictEqual(viewport.scrollTop, 0, "setComments while collapsed must reset scrollTop");
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
