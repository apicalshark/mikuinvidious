# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from miku.media.transformers import extract_ugc_season
from node_test_helpers import DOM_MOCK_PATH, assert_node_script
from template_test_helpers import create_template_env

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
PLAYER_UI_PANELS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_panels.js"
PLAYER_UI_MENUS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"


class TestPlayerControlsTemplates(unittest.TestCase):
    def setUp(self):
        self.env = create_template_env(
            autoescape=True,
            filters={
                "date": lambda s: str(s),
                "ugc_season": extract_ugc_season,
            },
        )

    def _base_ctx(self, **overrides):
        ctx = {
            "vid": "BV1xx411c7mD",
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Concert",
                "pic": "https://i0.hdslb.com/pic.jpg",
                "desc": "Desc",
                "pubdate": 1700000000,
                "tname": "Music",
                "stat": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
                "owner": {"mid": 1, "name": "Miku", "face": "https://i0.hdslb.com/f.jpg"},
            },
            "vset": [{"page": 1, "part": "P1", "duration": 100}],
            "idx": 0,
            "is_live": False,
            "is_audio": False,
            "is_progressive_audio": False,
            "ato": False,
            "vtags": [],
            "vrelated": [],
            "supported_src": [{"quality": 80, "ext": ".mp4", "new_description": "1080P"}],
            "asset_version": "1",
            "i18n_catalog": {},
            "locale": "en",
            "csp_nonce": "nonce",
            "vcomments": {"page": {"count": 0}, "replies": []},
            "site_url": "http://localhost:8000",
        }
        ctx.update(overrides)
        return ctx

    def test_single_part_omits_prev_next_and_renders_loop_and_scrubber(self):
        tpl = self.env.get_template("themes/modern/video.html")
        html = tpl.render(**self._base_ctx())
        self.assertNotIn("data-prev-part", html)
        self.assertNotIn("data-next-part", html)
        self.assertIn("data-loop-btn", html)
        self.assertIn("data-scrubber-chapters", html)
        self.assertIn("data-scrubber-preview", html)
        self.assertIn("data-player-drawer", html)

    def test_multipart_renders_prev_next_and_preserves_audio_and_ato(self):
        tpl = self.env.get_template("themes/modern/video.html")
        vset = [
            {"page": 1, "part": "Opening", "duration": 60},
            {"page": 2, "part": "Main", "duration": 120},
            {"page": 3, "part": "Encore", "duration": 90},
        ]
        html_mid = tpl.render(**self._base_ctx(vset=vset, idx=1, is_audio=True, ato=True))
        self.assertIn('href="/video/BV1xx411c7mD:0?listen=1&amp;ato=1"', html_mid)
        self.assertIn('href="/video/BV1xx411c7mD:2?listen=1&amp;ato=1"', html_mid)
        self.assertIn("data-prev-part", html_mid)
        self.assertIn("data-next-part", html_mid)
        self.assertNotIn("data-scrubber-preview", html_mid)
        self.assertIn("data-scrubber-time", html_mid)

        html_first = tpl.render(**self._base_ctx(vset=vset, idx=0))
        self.assertNotIn("data-prev-part", html_first)
        self.assertIn('href="/video/BV1xx411c7mD:1"', html_first)

        html_last = tpl.render(**self._base_ctx(vset=vset, idx=2))
        self.assertIn('href="/video/BV1xx411c7mD:1"', html_last)
        self.assertNotIn("data-next-part", html_last)

    def test_ugc_season_renders_prev_and_next_bvid_links(self):
        tpl = self.env.get_template("themes/modern/video.html")
        ctx = self._base_ctx(ato=True)
        ctx["vinfo"]["ugc_season"] = {
            "title": "Season",
            "sections": [
                {
                    "title": "S1",
                    "episodes": [
                        {"bvid": "BV1aa411c7m1", "title": "E1", "arc": {"pic": "", "duration": 10}},
                        {"bvid": "BV1xx411c7mD", "title": "E2", "arc": {"pic": "", "duration": 20}},
                        {"bvid": "BV1aa411c7m3", "title": "E3", "arc": {"pic": "", "duration": 30}},
                    ],
                }
            ],
        }
        html = tpl.render(**ctx)
        self.assertIn('href="/video/BV1aa411c7m1?ato=1"', html)
        self.assertIn('href="/video/BV1aa411c7m3?ato=1"', html)

    def test_live_stream_renders_chat_drawer_home_and_omits_loop(self):
        tpl = self.env.get_template("themes/modern/video.html")
        html = tpl.render(**self._base_ctx(is_live=True, vset=[]))
        self.assertNotIn("data-loop-btn", html)
        self.assertNotIn("data-prev-part", html)
        self.assertNotIn("data-next-part", html)
        self.assertIn("data-live-chat-home", html)
        self.assertIn("data-drawer-toggle", html)


class TestPlayerControlsBehavior(unittest.TestCase):
    def test_loop_drawer_reparenting_and_storyboard_scrubber_js(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const ctrlOpts = {{ offsetWidth: 0, scrollHeight: 400, rect: {{ left: 0, right: 400, top: 0, bottom: 20, width: 400, height: 20 }} }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, ctrlOpts); }};
Object.setPrototypeOf(MockEl.prototype, BaseMockEl.prototype);

globalThis.Element = BaseMockEl;
const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
}};

const doc = new EventTarget();
doc.activeElement = null;
doc.fullscreenElement = null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("fragment");
doc.body = new MockEl("body");

const liveChatHome = new MockEl("div");
liveChatHome.setAttribute("data-live-chat-home", "");
const liveChatEl = new MockEl("div");
liveChatEl.id = "live-chat-container";
liveChatHome.appendChild(liveChatEl);

doc.getElementById = (id) => (id === "live-chat-container" ? liveChatEl : null);
doc.querySelector = (sel) => (sel === "[data-live-chat-home]" ? liveChatHome : null);
doc.querySelectorAll = () => [];
globalThis.document = doc;
globalThis.window = {{
  addEventListener: () => {{}},
  matchMedia: () => ({{ matches: false }}),
  getComputedStyle: () => ({{ paddingTop: "0", paddingBottom: "0" }}),
}};
globalThis.performance = {{ now: () => 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const root = new MockEl("div");
const scrubber = new MockEl("div");
scrubber.setAttribute("data-scrubber", "");
const scrubberFill = new MockEl("div");
scrubberFill.setAttribute("data-scrubber-fill", "");
const scrubberBuffer = new MockEl("div");
scrubberBuffer.setAttribute("data-scrubber-buffer", "");
const scrubberChapters = new MockEl("div");
scrubberChapters.setAttribute("data-scrubber-chapters", "");
const scrubberThumb = new MockEl("div");
scrubberThumb.setAttribute("data-scrubber-thumb", "");
const scrubberTooltip = new MockEl("div");
scrubberTooltip.setAttribute("data-scrubber-tooltip", "");
scrubberTooltip.offsetWidth = 176;
const scrubberPreview = new MockEl("div");
scrubberPreview.setAttribute("data-scrubber-preview", "");
scrubberPreview.classList.add("hidden");
const scrubberChapter = new MockEl("div");
scrubberChapter.setAttribute("data-scrubber-chapter", "");
scrubberChapter.classList.add("hidden");
const scrubberTime = new MockEl("div");
scrubberTime.setAttribute("data-scrubber-time", "");
scrubberTooltip.appendChild(scrubberPreview);
scrubberTooltip.appendChild(scrubberChapter);
scrubberTooltip.appendChild(scrubberTime);
scrubber.appendChild(scrubberTooltip);

const loopBtn = new MockEl("button");
loopBtn.setAttribute("data-loop-btn", "");
loopBtn.setAttribute("aria-pressed", "false");

const settingsList = new MockEl("div");
settingsList.id = "quality-list";
const bottomBar = new MockEl("div");
bottomBar.setAttribute("data-skin-bottom", "");

const drawerToggle = new MockEl("button");
drawerToggle.setAttribute("data-drawer-toggle", "");
drawerToggle.classList.add("hidden");
const drawer = new MockEl("aside");
drawer.setAttribute("data-player-drawer", "");
drawer.classList.add("hidden");
drawer.inert = true;
const drawerClose = new MockEl("button");
drawerClose.setAttribute("data-drawer-close", "");
const drawerBody = new MockEl("div");
drawerBody.setAttribute("data-player-drawer-body", "");
drawer.appendChild(drawerClose);
drawer.appendChild(drawerBody);

[scrubber, scrubberFill, scrubberBuffer, scrubberChapters, scrubberThumb, loopBtn, settingsList, bottomBar, drawerToggle, drawer].forEach((el) => root.appendChild(el));

const map = {{
  "[data-scrubber]": scrubber,
  "[data-scrubber-fill]": scrubberFill,
  "[data-scrubber-buffer]": scrubberBuffer,
  "[data-scrubber-chapters]": scrubberChapters,
  "[data-scrubber-thumb]": scrubberThumb,
  "[data-scrubber-tooltip]": scrubberTooltip,
  "[data-scrubber-preview]": scrubberPreview,
  "[data-scrubber-chapter]": scrubberChapter,
  "[data-scrubber-time]": scrubberTime,
  "[data-loop-btn]": loopBtn,
  "#quality-list": settingsList,
  "[data-skin-bottom]": bottomBar,
  "[data-drawer-toggle]": drawerToggle,
  "[data-player-drawer]": drawer,
  "[data-drawer-close]": drawerClose,
  "[data-player-drawer-body]": drawerBody,
}};
root.querySelector = (sel) => map[sel] || null;
root.querySelectorAll = () => [];

const video = new MockEl("video");
video.duration = 200;
video.currentTime = 10;
video.paused = true;
video.ended = false;
video.loop = false;
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
window.MikuPlayerUI.setupVodMenu({{ sources: [{{ quality: 80, new_description: "1080P" }}], isDash: false }});

const clickEvt = new Event("click");
clickEvt.stopPropagation = () => {{}};
loopBtn.dispatchEvent(clickEvt);
if (!video.loop || loopBtn.getAttribute("aria-pressed") !== "true" || store.get("miku_player_loop") !== "1") {{
  throw new Error("Expected loop button click to enable video.loop, aria-pressed, and localStorage");
}}
const loopVal = settingsList.querySelector("[data-loop-value]");
if (!loopVal || loopVal.textContent !== "On") {{
  throw new Error("Expected Loop row in settings menu to display On");
}}

const seekForwardKey = new Event("keydown", {{ cancelable: true }});
seekForwardKey.key = "l";
Object.defineProperty(seekForwardKey, "target", {{ value: root }});
doc.dispatchEvent(seekForwardKey);
if (video.currentTime !== 20 || !video.loop) {{
  throw new Error("Expected unmodified l shortcut to seek +10s without toggling loop");
}}

const shiftLKey = new Event("keydown", {{ cancelable: true }});
shiftLKey.key = "L";
shiftLKey.shiftKey = true;
Object.defineProperty(shiftLKey, "target", {{ value: root }});
doc.dispatchEvent(shiftLKey);
if (video.loop || loopBtn.getAttribute("aria-pressed") !== "false" || store.get("miku_player_loop") !== "0") {{
  throw new Error("Expected Shift+L shortcut to toggle loop off");
}}

// Re-enable loop and verify persistence across remount
window.MikuPlayerUI.setLoop(true, false);
video.loop = false;
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
if (!video.loop || loopBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected loop state to persist across remount");
}}

// Storyboard and chapter scrubber
window.MikuPlayerUI.setTimelineData({{
  storyboard: {{
    images: ["/proxy/pic/s/sig/sheet0.jpg"],
    index: [0, 20, 40, 60],
    img_x_len: 10,
    img_y_len: 10,
    img_x_size: 160,
    img_y_size: 90,
  }},
  chapters: [
    {{ from: 0, to: 100, title: "Intro" }},
    {{ from: 100, to: 200, title: "Finale" }},
  ],
}});
if (scrubberChapters.children.length !== 1 || scrubberChapters.children[0].style.left !== "50%") {{
  throw new Error("Expected 1 chapter divider at 50%, got: " + scrubberChapters.children.length);
}}

const moveMid = new Event("pointermove");
moveMid.clientX = 240; // 60% of 400 -> 120s
scrubber.dispatchEvent(moveMid);
if (scrubberChapter.textContent !== "Finale" || scrubberTime.textContent !== "2:00") {{
  throw new Error("Expected chapter Finale and time 2:00, got: " + scrubberChapter.textContent + " / " + scrubberTime.textContent);
}}
if (scrubberPreview.classList.contains("hidden") || !scrubberPreview.style.backgroundImage.includes("/proxy/pic/s/sig/sheet0.jpg")) {{
  throw new Error("Expected storyboard preview to render signed sprite URL");
}}
if (scrubberPreview.style.backgroundPosition !== "-480px 0px") {{
  throw new Error("Expected frame index 3 at -480px 0px, got: " + scrubberPreview.style.backgroundPosition);
}}

window.MikuPlayerUI.setTimelineData({{
  storyboard: {{
    images: ["/proxy/pic/s/sig/sheet\\\\\\"0.jpg"],
    index: [0],
    img_x_len: 10,
    img_y_len: 10,
    img_x_size: 160,
    img_y_size: 90,
  }},
  chapters: [],
}});
scrubber.dispatchEvent(moveMid);
const expectedEscapedBg = 'url("/proxy/pic/s/sig/sheet\\\\\\\\\\\\"0.jpg")';
if (scrubberPreview.style.backgroundImage !== expectedEscapedBg) {{
  throw new Error("Expected escaped backslash and quote in backgroundImage: " + expectedEscapedBg + ", got: " + scrubberPreview.style.backgroundImage);
}}

// Clamping at left edge
const moveEdge = new Event("pointermove");
moveEdge.clientX = 2;
scrubber.dispatchEvent(moveEdge);
if (scrubberTooltip.style.left !== "88px") {{
  throw new Error("Expected tooltip clamped to half width (88px), got: " + scrubberTooltip.style.left);
}}

// Fallback to plain timestamp when timeline data is absent
window.MikuPlayerUI.setTimelineData({{ storyboard: null, chapters: [] }});
scrubber.dispatchEvent(moveMid);
if (!scrubberPreview.classList.contains("hidden") || !scrubberChapter.classList.contains("hidden") || scrubberTooltip.hasAttribute("data-rich")) {{
  throw new Error("Expected plain timestamp fallback when storyboard and chapters are unavailable");
}}

// Listen mode ignores storyboard preview on hover, drag, and touch while keeping time and chapter tooltips
scrubberPreview.style.backgroundImage = "";
window.MikuPlayerUI.mount(root, video, {{ isAudio: true }});
window.MikuPlayerUI.setTimelineData({{
  storyboard: {{
    images: ["/proxy/pic/s/sig/audio_should_not_load.jpg"],
    index: [0, 20, 40, 60],
    img_x_len: 10,
    img_y_len: 10,
    img_x_size: 160,
    img_y_size: 90,
  }},
  chapters: [
    {{ from: 0, to: 100, title: "Intro" }},
    {{ from: 100, to: 200, title: "Finale" }},
  ],
}});
const audioEnter = new Event("pointerenter");
audioEnter.pointerType = "mouse";
audioEnter.clientX = 240;
scrubber.dispatchEvent(audioEnter);
const audioDown = new Event("pointerdown");
audioDown.pointerId = 7;
audioDown.pointerType = "touch";
audioDown.clientX = 240;
scrubber.dispatchEvent(audioDown);
const audioMove = new Event("pointermove");
audioMove.pointerId = 7;
audioMove.clientX = 240;
scrubber.dispatchEvent(audioMove);
if (!scrubberPreview.classList.contains("hidden") || scrubberPreview.style.backgroundImage) {{
  throw new Error("Expected listen mode to never render or load storyboard preview image, got: " + scrubberPreview.style.backgroundImage);
}}
if (scrubberTime.textContent !== "2:00" || scrubberChapter.textContent !== "Finale") {{
  throw new Error("Expected listen mode scrubber tooltip to still show timestamp and chapter, got: " + scrubberTime.textContent + " / " + scrubberChapter.textContent);
}}
window.MikuPlayerUI.setTimelineData({{ storyboard: {{ images: ["/proxy/pic/s/sig/audio_should_not_load.jpg"], index: [0] }}, chapters: [] }});
scrubber.dispatchEvent(audioMove);
if (!scrubberPreview.classList.contains("hidden") || scrubberTooltip.hasAttribute("data-rich")) {{
  throw new Error("Expected listen mode without chapters to use plain timestamp tooltip");
}}
window.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false }});

// Live fullscreen drawer reparenting without recreating #live-chat-container
window.MikuPlayerUI.mount(root, video, {{ isLive: true }});
if (!drawerToggle.classList.contains("hidden")) {{
  throw new Error("Expected drawer toggle to be hidden outside fullscreen");
}}
doc.fullscreenElement = root;
doc.dispatchEvent(new Event("fullscreenchange"));
if (drawerToggle.classList.contains("hidden")) {{
  throw new Error("Expected drawer toggle to appear in fullscreen");
}}
if (liveChatEl.parentNode !== drawerBody) {{
  throw new Error("Expected #live-chat-container to reparent into drawerBody on fullscreen entry");
}}
drawerToggle.dispatchEvent(clickEvt);
if (drawer.classList.contains("hidden") || doc.activeElement !== drawerClose) {{
  throw new Error("Expected opening drawer to reveal panel and focus close button");
}}

// Escape closes drawer and restores focus to toggle button
const escKey = new Event("keydown", {{ cancelable: true }});
escKey.key = "Escape";
doc.dispatchEvent(escKey);
if (!drawer.classList.contains("hidden") || doc.activeElement !== drawerToggle) {{
  throw new Error("Expected Escape to close drawer and return focus to toggle button");
}}

// Exiting fullscreen restores #live-chat-container to its home
doc.fullscreenElement = null;
doc.dispatchEvent(new Event("fullscreenchange"));
if (liveChatEl.parentNode !== liveChatHome) {{
  throw new Error("Expected #live-chat-container to return to sidebar home on fullscreen exit");
}}
window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_loop_suppresses_auto_next_on_ended(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const start = src.indexOf("function setupAutoNext(video) {{");
const end = src.indexOf("\\nwindow.initMikuPlayer", start);
const fnSrc = src.slice(start, end);

let navigated = null;
let playCalls = 0;
const listeners = {{}};
const video = {{
  loop: true,
  currentTime: 120,
  play() {{ playCalls++; return Promise.resolve(); }},
  addEventListener(name, fn) {{ listeners[name] = fn; }},
}};
const continueCb = {{ checked: true, dataset: {{}}, addEventListener() {{}} }};
const ctx = {{
  window: {{
    current_vid: "BV1xx411c7mD",
    idx: 0,
    total_pages: 3,
    ato: true,
    is_audio: false,
    location: {{
      origin: "http://localhost:8000",
      set href(v) {{ navigated = v; }},
    }},
  }},
  document: {{
    getElementById: (id) => (id === "continue" ? continueCb : null),
    querySelectorAll: () => [],
  }},
  URL,
}};
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fnSrc + "\\nthis.setupAutoNext = setupAutoNext;", ctx);
ctx.setupAutoNext(video);

listeners.ended();
if (navigated !== null || playCalls !== 1 || video.currentTime !== 0) {{
  throw new Error("Expected loop=true to restart playback and suppress auto-next");
}}

video.loop = false;
listeners.ended();
if (navigated !== "/video/BV1xx411c7mD:1?ato=1") {{
  throw new Error("Expected loop=false to advance to next part, got: " + navigated);
}}
"""
        assert_node_script(self, script)

    def test_scrubber_raf_coalescing_and_no_forced_reflow(self):
        script = f"""
const fs = require("fs");
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});

let writesSincePhaseStart = false;
let readsAfterWrite = 0;
let rectReadCount = 0;
let offsetWidthReadCount = 0;
let previewStyleWriteCount = 0;
let currentRectWidth = 400;
let currentTooltipOffsetWidth = 176;

function recordWrite() {{
  writesSincePhaseStart = true;
}}

function makeStyleProxy(trackPreview) {{
  const backing = {{}};
  return new Proxy(backing, {{
    set(target, prop, value) {{
      recordWrite();
      if (trackPreview) previewStyleWriteCount++;
      target[prop] = value;
      return true;
    }},
    get(target, prop) {{
      return target[prop];
    }},
  }});
}}

const MockEl = function (tag, trackPreview = false) {{
  return new BaseMockEl(tag, {{
    style: makeStyleProxy(trackPreview),
    onWrite: recordWrite,
    closest: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    getBoundingClientRect() {{
      rectReadCount++;
      if (writesSincePhaseStart) readsAfterWrite++;
      return {{ left: 0, right: currentRectWidth, top: 0, bottom: 20, width: currentRectWidth, height: 20 }};
    }},
  }});
}};
Object.setPrototypeOf(MockEl.prototype, BaseMockEl.prototype);

let nextRafId = 1;
const rafCallbacks = new Map();
let rafScheduledCount = 0;
let rafCancelledCount = 0;

globalThis.requestAnimationFrame = (cb) => {{
  const id = nextRafId++;
  rafScheduledCount++;
  rafCallbacks.set(id, cb);
  return id;
}};
globalThis.cancelAnimationFrame = (id) => {{
  if (rafCallbacks.delete(id)) rafCancelledCount++;
}};

function flushRaf() {{
  const entries = Array.from(rafCallbacks.entries());
  rafCallbacks.clear();
  for (const [, cb] of entries) {{
    writesSincePhaseStart = false;
    cb(16);
  }}
}}

let resizeObserverInstance = null;
let resizeObserverDisconnected = false;
globalThis.ResizeObserver = class MockResizeObserver {{
  constructor(cb) {{
    this.cb = cb;
    this.observed = [];
    resizeObserverInstance = this;
    resizeObserverDisconnected = false;
  }}
  observe(el) {{ this.observed.push(el); }}
  disconnect() {{ resizeObserverDisconnected = true; }}
  trigger(entries) {{ this.cb(entries); }}
}};

globalThis.Element = MockEl;
const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
}};

const doc = new EventTarget();
doc.activeElement = null;
doc.fullscreenElement = null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("fragment");
doc.body = new MockEl("body");
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
globalThis.document = doc;

const winTarget = new EventTarget();
globalThis.window = {{
  addEventListener: (type, fn, opts) => winTarget.addEventListener(type, fn, opts),
  removeEventListener: (type, fn, opts) => winTarget.removeEventListener(type, fn, opts),
  dispatchEvent: (ev) => winTarget.dispatchEvent(ev),
  matchMedia: () => ({{ matches: false }}),
  getComputedStyle: () => ({{ paddingTop: "0", paddingBottom: "0" }}),
}};
globalThis.performance = {{ now: () => 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

function createRig() {{
  const root = new MockEl("div");
  const scrubber = new MockEl("div");
  const scrubberFill = new MockEl("div");
  const scrubberBuffer = new MockEl("div");
  const scrubberChapters = new MockEl("div");
  const scrubberThumb = new MockEl("div");
  const scrubberTooltip = new MockEl("div");
  Object.defineProperty(scrubberTooltip, "offsetWidth", {{
    get() {{
      offsetWidthReadCount++;
      if (writesSincePhaseStart) readsAfterWrite++;
      return currentTooltipOffsetWidth;
    }},
  }});
  const scrubberPreview = new MockEl("div", true);
  scrubberPreview.classList.add("hidden");
  const scrubberChapter = new MockEl("div");
  scrubberChapter.classList.add("hidden");
  const scrubberTime = new MockEl("div");
  scrubberTooltip.appendChild(scrubberPreview);
  scrubberTooltip.appendChild(scrubberChapter);
  scrubberTooltip.appendChild(scrubberTime);
  scrubber.appendChild(scrubberTooltip);

  const map = {{
    "[data-scrubber]": scrubber,
    "[data-scrubber-fill]": scrubberFill,
    "[data-scrubber-buffer]": scrubberBuffer,
    "[data-scrubber-chapters]": scrubberChapters,
    "[data-scrubber-thumb]": scrubberThumb,
    "[data-scrubber-tooltip]": scrubberTooltip,
    "[data-scrubber-preview]": scrubberPreview,
    "[data-scrubber-chapter]": scrubberChapter,
    "[data-scrubber-time]": scrubberTime,
  }};
  root.querySelector = (sel) => map[sel] || null;
  root.querySelectorAll = () => [];

  const video = new MockEl("video");
  video.duration = 200;
  video.currentTime = 10;
  video.paused = true;
  video.ended = false;
  video.loop = false;
  video.volume = 1;
  video.muted = false;
  video.playbackRate = 1;
  video.buffered = {{ length: 0 }};

  window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
  window.MikuPlayerUI.setTimelineData({{
    storyboard: {{
      images: ["/proxy/pic/s/sig/sheet0.jpg"],
      index: [0, 20, 40, 60],
      img_x_len: 10,
      img_y_len: 10,
      img_x_size: 160,
      img_y_size: 90,
    }},
    chapters: [
      {{ from: 0, to: 100, title: "Intro" }},
      {{ from: 100, to: 200, title: "Finale" }},
    ],
  }});

  return {{ root, scrubber, scrubberTooltip, scrubberPreview, scrubberChapter, scrubberTime, video }};
}}

const rig = createRig();
writesSincePhaseStart = false;
readsAfterWrite = 0;
rectReadCount = 0;
offsetWidthReadCount = 0;

// 1. pointerenter caches rect and performs zero reads after writes
const enterEvt = new Event("pointerenter");
enterEvt.pointerType = "mouse";
enterEvt.clientX = 40; // 10% -> 20s (frame 1, Intro)
rig.scrubber.dispatchEvent(enterEvt);
if (readsAfterWrite !== 0) {{
  throw new Error("Expected zero layout reads after writes on pointerenter, got: " + readsAfterWrite);
}}
if (rectReadCount !== 1) {{
  throw new Error("Expected 1 getBoundingClientRect call on pointerenter, got: " + rectReadCount);
}}
if (rig.scrubberTime.textContent !== "0:20" || rig.scrubberChapter.textContent !== "Intro") {{
  throw new Error("Unexpected initial tooltip state: " + rig.scrubberTime.textContent);
}}

// 2. Multiple pointermove events coalesce into a single rAF update with zero rect reads
rafScheduledCount = 0;
rectReadCount = 0;
for (const x of [80, 120, 160, 200, 240]) {{
  const mv = new Event("pointermove");
  mv.clientX = x;
  rig.scrubber.dispatchEvent(mv);
}}
if (rafScheduledCount !== 1) {{
  throw new Error("Expected 5 pointermove events to schedule 1 rAF, got: " + rafScheduledCount);
}}
if (rig.scrubberTime.textContent !== "0:20") {{
  throw new Error("Expected tooltip not to update before rAF flush");
}}
flushRaf();
if (rig.scrubberTime.textContent !== "2:00" || rig.scrubberChapter.textContent !== "Finale") {{
  throw new Error("Expected coalesced rAF to apply final clientX=240, got: " + rig.scrubberTime.textContent);
}}
if (rectReadCount !== 0) {{
  throw new Error("Expected cached scrubber rect during hover move, got reads: " + rectReadCount);
}}
if (readsAfterWrite !== 0) {{
  throw new Error("Expected zero layout reads after writes during hover move, got: " + readsAfterWrite);
}}

// 3. Same storyboard frame skips redundant scrubberPreview style writes
previewStyleWriteCount = 0;
offsetWidthReadCount = 0;
const mvSameFrame = new Event("pointermove");
mvSameFrame.clientX = 248; // 124s, still frame 3 and chapter Finale
rig.scrubber.dispatchEvent(mvSameFrame);
flushRaf();
if (previewStyleWriteCount !== 0) {{
  throw new Error("Expected 0 scrubberPreview style writes on same frame, got: " + previewStyleWriteCount);
}}
if (offsetWidthReadCount !== 0) {{
  throw new Error("Expected 0 offsetWidth reads when rich mode and chapter unchanged, got: " + offsetWidthReadCount);
}}
if (rig.scrubberTooltip.style.left !== "248px") {{
  throw new Error("Expected tooltip left to still update to 248px, got: " + rig.scrubberTooltip.style.left);
}}

// Moving to a different frame updates preview styles
const mvDiffFrame = new Event("pointermove");
mvDiffFrame.clientX = 40; // 20s, frame 1
rig.scrubber.dispatchEvent(mvDiffFrame);
flushRaf();
if (previewStyleWriteCount === 0 || rig.scrubberPreview.style.backgroundPosition !== "-160px 0px") {{
  throw new Error("Expected preview styles to update when storyboard frame changes");
}}

// 4. pointerleave cancels pending hover rAF
rafCancelledCount = 0;
const mvBeforeLeave = new Event("pointermove");
mvBeforeLeave.clientX = 320;
rig.scrubber.dispatchEvent(mvBeforeLeave);
rig.scrubber.dispatchEvent(new Event("pointerleave"));
if (rafCancelledCount !== 1) {{
  throw new Error("Expected pointerleave to cancel pending rAF, got: " + rafCancelledCount);
}}
flushRaf();
if (rig.scrubberTime.textContent !== "0:20") {{
  throw new Error("Expected cancelled hover move not to update tooltip");
}}

// 5. Drag finishScrub flushes pending clientX before committing video.currentTime
writesSincePhaseStart = false;
const downEvt = new Event("pointerdown");
downEvt.pointerId = 1;
downEvt.clientX = 100; // 50s
downEvt.stopPropagation = () => {{}};
rig.scrubber.dispatchEvent(downEvt);
if (readsAfterWrite !== 0) {{
  throw new Error("Expected zero reads after writes on pointerdown, got: " + readsAfterWrite);
}}
const dragMove = new Event("pointermove");
dragMove.pointerId = 1;
dragMove.clientX = 300; // 150s
rig.scrubber.dispatchEvent(dragMove);
// Release before rAF fires
rafCancelledCount = 0;
writesSincePhaseStart = false;
const upEvt = new Event("pointerup");
upEvt.pointerId = 1;
upEvt.pointerType = "mouse";
rig.scrubber.dispatchEvent(upEvt);
if (rafCancelledCount !== 1) {{
  throw new Error("Expected finishScrub to cancel pending rAF");
}}
if (rig.video.currentTime !== 150) {{
  throw new Error("Expected finishScrub to flush pending drag clientX to 150s, got: " + rig.video.currentTime);
}}
if (readsAfterWrite !== 0) {{
  throw new Error("Expected zero reads after writes on finishScrub, got: " + readsAfterWrite);
}}

// pointercancel cancels pending rAF without committing
writesSincePhaseStart = false;
const down2 = new Event("pointerdown");
down2.pointerId = 2;
down2.clientX = 100;
down2.stopPropagation = () => {{}};
rig.scrubber.dispatchEvent(down2);
writesSincePhaseStart = false;
const dragMove2 = new Event("pointermove");
dragMove2.pointerId = 2;
dragMove2.clientX = 360;
rig.scrubber.dispatchEvent(dragMove2);
writesSincePhaseStart = false;
const cancelEvt = new Event("pointercancel");
cancelEvt.pointerId = 2;
cancelEvt.pointerType = "mouse";
rig.scrubber.dispatchEvent(cancelEvt);
if (rig.video.currentTime !== 150) {{
  throw new Error("Expected pointercancel not to commit pending drag time, got: " + rig.video.currentTime);
}}
if (readsAfterWrite !== 0) {{
  throw new Error("Expected zero reads after writes on pointercancel, got: " + readsAfterWrite);
}}

// 6. Geometry invalidation via ResizeObserver, window resize, and fullscreenchange
currentRectWidth = 500;
resizeObserverInstance.trigger([
  {{ target: rig.scrubber, contentRect: {{ width: 500 }} }},
  {{ target: rig.scrubberTooltip, borderBoxSize: [{{ inlineSize: 200 }}] }},
]);
rectReadCount = 0;
offsetWidthReadCount = 0;
writesSincePhaseStart = false;
const mvAfterRO = new Event("pointermove");
mvAfterRO.clientX = 2;
rig.scrubber.dispatchEvent(mvAfterRO);
flushRaf();
if (rectReadCount !== 1) {{
  throw new Error("Expected ResizeObserver to invalidate scrubber rect cache, got reads: " + rectReadCount);
}}
if (offsetWidthReadCount !== 0) {{
  throw new Error("Expected ResizeObserver tooltip width to avoid offsetWidth read, got: " + offsetWidthReadCount);
}}
if (rig.scrubberTooltip.style.left !== "100px") {{
  throw new Error("Expected left clamp using ResizeObserver width 200 (half=100px), got: " + rig.scrubberTooltip.style.left);
}}

// window resize invalidates cache
window.dispatchEvent(new Event("resize"));
rectReadCount = 0;
offsetWidthReadCount = 0;
writesSincePhaseStart = false;
const mvAfterResize = new Event("pointermove");
mvAfterResize.clientX = 250;
rig.scrubber.dispatchEvent(mvAfterResize);
flushRaf();
if (rectReadCount !== 1 || offsetWidthReadCount !== 1 || readsAfterWrite !== 0) {{
  throw new Error(
    "Expected window resize to invalidate caches cleanly before writes, got rect=" +
      rectReadCount +
      " offsetWidth=" +
      offsetWidthReadCount +
      " readsAfterWrite=" +
      readsAfterWrite
  );
}}

// fullscreenchange invalidates cache
doc.dispatchEvent(new Event("fullscreenchange"));
rectReadCount = 0;
offsetWidthReadCount = 0;
writesSincePhaseStart = false;
const mvAfterFs = new Event("pointermove");
mvAfterFs.clientX = 250;
rig.scrubber.dispatchEvent(mvAfterFs);
flushRaf();
if (rectReadCount !== 1 || offsetWidthReadCount !== 1 || readsAfterWrite !== 0) {{
  throw new Error(
    "Expected fullscreenchange to invalidate caches cleanly before writes, got rect=" +
      rectReadCount +
      " offsetWidth=" +
      offsetWidthReadCount +
      " readsAfterWrite=" +
      readsAfterWrite
  );
}}

// 7. pointermove before pointerenter + zero offsetWidth fallback (176 rich / 40 plain) + destroy cleanup
window.MikuPlayerUI.destroy();
if (!resizeObserverDisconnected) {{
  throw new Error("Expected destroy() to disconnect ResizeObserver");
}}
currentRectWidth = 400;
currentTooltipOffsetWidth = 0;
const rig2 = createRig();
readsAfterWrite = 0;
const mvNoEnter = new Event("pointermove");
mvNoEnter.clientX = 2;
rig2.scrubber.dispatchEvent(mvNoEnter);
flushRaf();
if (rig2.scrubberTooltip.style.left !== "88px") {{
  throw new Error("Expected rich fallback width 176 (half=88px) when offsetWidth is 0, got: " + rig2.scrubberTooltip.style.left);
}}
window.MikuPlayerUI.setTimelineData({{ storyboard: null, chapters: [] }});
rig2.scrubber.dispatchEvent(mvNoEnter);
flushRaf();
if (rig2.scrubberTooltip.style.left !== "20px") {{
  throw new Error("Expected plain fallback width 40 (half=20px) when offsetWidth is 0, got: " + rig2.scrubberTooltip.style.left);
}}
if (readsAfterWrite !== 0) {{
  throw new Error("Expected zero reads after writes in fallback paths, got: " + readsAfterWrite);
}}

rafCancelledCount = 0;
rig2.scrubber.dispatchEvent(mvNoEnter);
window.MikuPlayerUI.destroy();
if (rafCancelledCount !== 1 || !resizeObserverDisconnected) {{
  throw new Error("Expected destroy() to cancel pending rAF and disconnect ResizeObserver");
}}
"""
        assert_node_script(self, script)

    def test_storyboard_and_chapter_binary_search_boundaries(self):
        script = f"""
const fs = require("fs");
const {{ performance }} = require("perf_hooks");
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const sbOpts = {{ offsetWidth: 176, rect: {{ left: 0, right: 100000, top: 0, bottom: 20, width: 100000, height: 20 }} }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, sbOpts); }};
Object.setPrototypeOf(MockEl.prototype, BaseMockEl.prototype);

globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
const doc = new EventTarget();
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("fragment");
doc.body = new MockEl("body");
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
globalThis.document = doc;
globalThis.window = {{
  addEventListener: () => {{}},
  matchMedia: () => ({{ matches: false }}),
  getComputedStyle: () => ({{ paddingTop: "0", paddingBottom: "0" }}),
}};
globalThis.performance = performance;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const root = new MockEl("div");
const scrubber = new MockEl("div");
const scrubberTooltip = new MockEl("div");
const scrubberPreview = new MockEl("div");
scrubberPreview.classList.add("hidden");
const scrubberChapter = new MockEl("div");
scrubberChapter.classList.add("hidden");
const scrubberTime = new MockEl("div");
const map = {{
  "[data-scrubber]": scrubber,
  "[data-scrubber-tooltip]": scrubberTooltip,
  "[data-scrubber-preview]": scrubberPreview,
  "[data-scrubber-chapter]": scrubberChapter,
  "[data-scrubber-time]": scrubberTime,
}};
root.querySelector = (sel) => map[sel] || null;
root.querySelectorAll = () => [];

const video = new MockEl("video");
video.duration = 100000;
video.currentTime = 0;
video.paused = true;
video.ended = false;
video.loop = false;
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

// 10,000 storyboard frames across 100 sheets (10x10), starting at t=10
const frameCount = 10000;
const images = Array.from({{ length: 100 }}, (_, i) => `/proxy/pic/s/sig/sheet${{i}}.jpg`);
const index = Array.from({{ length: frameCount }}, (_, i) => (i + 1) * 10);
const chapters = Array.from({{ length: 1000 }}, (_, i) => ({{
  from: i * 100,
  to: (i + 1) * 100,
  title: `Ch${{i}}`,
}}));

window.MikuPlayerUI.setTimelineData({{
  storyboard: {{ images, index, img_x_len: 10, img_y_len: 10, img_x_size: 160, img_y_size: 90 }},
  chapters,
}});

function hoverAt(sec) {{
  const ev = new Event("pointermove");
  ev.clientX = sec; // trackWidth === video.duration === 100000
  scrubber.dispatchEvent(ev);
}}

// time < index[0] returns frame 0
hoverAt(0);
if (!scrubberPreview.style.backgroundImage.includes("sheet0.jpg") || scrubberPreview.style.backgroundPosition !== "0px 0px") {{
  throw new Error("Expected time < index[0] to resolve to frame 0");
}}
if (scrubberChapter.textContent !== "Ch0") {{
  throw new Error("Expected Ch0 at t=0, got: " + scrubberChapter.textContent);
}}

// Exact boundary at frame 5000 (t=50010 -> sheet 50, local 0 -> 0px 0px) and chapter 500
hoverAt(50010);
if (!scrubberPreview.style.backgroundImage.includes("sheet50.jpg") || scrubberPreview.style.backgroundPosition !== "0px 0px") {{
  throw new Error("Expected frame 5000 at sheet50 0px 0px, got: " + scrubberPreview.style.backgroundImage + " " + scrubberPreview.style.backgroundPosition);
}}
if (scrubberChapter.textContent !== "Ch500") {{
  throw new Error("Expected Ch500 at t=50010, got: " + scrubberChapter.textContent);
}}

// Exact chapter boundary t=50000 belongs to Ch500, not Ch499
hoverAt(50000);
if (scrubberChapter.textContent !== "Ch500") {{
  throw new Error("Expected exact boundary t=50000 to match Ch500, got: " + scrubberChapter.textContent);
}}

// Last frame (index 9999 -> sheet99, col 9, row 9 -> -1440px -810px) and inclusive end of last chapter
hoverAt(100000);
if (!scrubberPreview.style.backgroundImage.includes("sheet99.jpg") || scrubberPreview.style.backgroundPosition !== "-1440px -810px") {{
  throw new Error("Expected last frame at sheet99 -1440px -810px, got: " + scrubberPreview.style.backgroundImage + " " + scrubberPreview.style.backgroundPosition);
}}
if (scrubberChapter.textContent !== "Ch999") {{
  throw new Error("Expected inclusive end of last chapter Ch999 at t=100000, got: " + scrubberChapter.textContent);
}}

// Benchmark 2,000 lookups across 10,000 frames and 1,000 chapters
const t0 = performance.now();
for (let i = 0; i < 2000; i++) {{
  hoverAt((i * 47) % 100000);
}}
const elapsedMs = performance.now() - t0;
if (elapsedMs > 500) {{
  throw new Error("Expected binary search lookups to complete quickly, took " + elapsedMs + "ms");
}}

// Duplicate timestamps pick the last matching index (matching original linear scan)
window.MikuPlayerUI.setTimelineData({{
  storyboard: {{ images: ["/s.jpg"], index: [0, 10, 10, 20], img_x_len: 10, img_y_len: 10, img_x_size: 160, img_y_size: 90 }},
  chapters: [
    {{ from: 10, to: 50, title: "First" }},
    {{ from: 100, to: 200, title: "Second" }},
  ],
}});
hoverAt(10);
if (scrubberPreview.style.backgroundPosition !== "-320px 0px") {{
  throw new Error("Expected duplicate timestamp to select index 2 (-320px 0px), got: " + scrubberPreview.style.backgroundPosition);
}}
if (scrubberChapter.textContent !== "First") {{
  throw new Error("Expected First at t=10, got: " + scrubberChapter.textContent);
}}

// Before first chapter, inside gap, and past last chapter all resolve to no chapter
for (const gapT of [5, 75, 250]) {{
  hoverAt(gapT);
  if (!scrubberChapter.classList.contains("hidden") || scrubberChapter.textContent !== "") {{
    throw new Error("Expected no chapter at t=" + gapT + ", got: " + scrubberChapter.textContent);
  }}
}}

// Empty storyboard index hides preview
window.MikuPlayerUI.setTimelineData({{
  storyboard: {{ images: ["/s.jpg"], index: [] }},
  chapters: [],
}});
hoverAt(10);
if (!scrubberPreview.classList.contains("hidden")) {{
  throw new Error("Expected empty storyboard index to hide preview");
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_scrubber_and_buffer_updates_gated_when_hidden_and_memoized(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const root = new MockEl("div", {{ id: "player-wrapper" }});
const bottomBar = new MockEl("div", {{ attrs: {{ "data-skin-bottom": "" }} }});
const scrubber = new MockEl("div", {{ attrs: {{ "data-scrubber": "" }} }});
const scrubberFill = new MockEl("div", {{ attrs: {{ "data-scrubber-fill": "" }} }});
const scrubberThumb = new MockEl("div", {{ attrs: {{ "data-scrubber-thumb": "" }} }});
const scrubberBuffer = new MockEl("div", {{ attrs: {{ "data-scrubber-buffer": "" }} }});
const timeCurrent = new MockEl("span", {{ attrs: {{ "data-time-current": "" }} }});
const timeDuration = new MockEl("span", {{ attrs: {{ "data-time-duration": "" }} }});

bottomBar.append(scrubber, scrubberFill, scrubberThumb, scrubberBuffer, timeCurrent, timeDuration);
root.append(bottomBar);

let formatCalls = 0;
let attrWrites = 0;
let textWrites = 0;
let fillWrites = 0;
let bufWrites = 0;

const origSetAttr = scrubber.setAttribute.bind(scrubber);
scrubber.setAttribute = (k, v) => {{
  attrWrites += 1;
  return origSetAttr(k, v);
}};
Object.defineProperty(timeCurrent, "textContent", {{
  get() {{ return this._textContent; }},
  set(v) {{
    textWrites += 1;
    this._textContent = String(v);
  }},
}});
let fillW = "";
Object.defineProperty(scrubberFill.style, "width", {{
  get() {{ return fillW; }},
  set(v) {{
    fillWrites += 1;
    fillW = v;
  }},
}});
let bufW = "";
Object.defineProperty(scrubberBuffer.style, "width", {{
  get() {{ return bufW; }},
  set(v) {{
    bufWrites += 1;
    bufW = v;
  }},
}});

const video = Object.assign(new globalThis.EventTarget(), {{
  currentTime: 0,
  duration: 100,
  paused: false,
  ended: false,
  volume: 1,
  muted: false,
  playbackRate: 1,
  buffered: {{ length: 1, start: () => 0, end: () => 50 }},
  play: () => Promise.resolve(),
  pause: () => {{}},
  querySelectorAll: () => [],
}});

const doc = Object.assign(new globalThis.EventTarget(), {{
  body: root,
  documentElement: root,
  activeElement: null,
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: (tag) => new MockEl(tag),
}});
const win = Object.assign(new globalThis.EventTarget(), {{
  I18n: {{ t: (k) => k }},
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  matchMedia: () => ({{ matches: false, addEventListener: () => {{}}, removeEventListener: () => {{}} }}),
}});
globalThis.document = doc;
globalThis.window = win;
globalThis.I18n = win.I18n;
globalThis.localStorage = win.localStorage;
globalThis.Element = MockEl;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
const origFormatDuration = win.helpers.formatDuration;
win.helpers.formatDuration = function (...args) {{
  formatCalls += 1;
  return origFormatDuration.apply(this, args);
}};
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

win.MikuPlayerUI.mount(root, video, {{ isLive: false }});

// Reset counters after initial mount
formatCalls = 0;
attrWrites = 0;
textWrites = 0;
fillWrites = 0;
bufWrites = 0;

// While bottomBar is hidden (no data-visible), timeupdate & progress skip DOM writes
video.currentTime = 10;
video.dispatchEvent(new globalThis.Event("timeupdate"));
video.dispatchEvent(new globalThis.Event("progress"));
assert.strictEqual(fillWrites, 0, "Hidden controls must skip scrubber fill writes");
assert.strictEqual(textWrites, 0, "Hidden controls must skip timeCurrent writes");
assert.strictEqual(attrWrites, 0, "Hidden controls must skip aria writes");
assert.strictEqual(bufWrites, 0, "Hidden controls must skip buffer bar writes");

// Showing controls via pointermove re-syncs scrubber & buffer immediately
const moveEvt = new globalThis.Event("pointermove");
moveEvt.pointerType = "mouse";
root.dispatchEvent(moveEvt);
assert.strictEqual(timeCurrent.textContent, "0:10");
assert.strictEqual(fillWrites, 1);

// Sub-second timeupdate within same second & inside cached buffered range [0, 50]:
// only fill/thumb pct updates if roundedPct changes, no duplicate text/aria/buffer writes
const prevAttr = attrWrites;
const prevText = textWrites;
const prevBuf = bufWrites;
const prevFormat = formatCalls;
video.currentTime = 10.25;
video.dispatchEvent(new globalThis.Event("timeupdate"));
assert.strictEqual(textWrites, prevText, "Same second must not rewrite timeCurrent");
assert.strictEqual(attrWrites, prevAttr, "Same second must not rewrite aria attributes");
assert.strictEqual(bufWrites, prevBuf, "Staying inside cached buffered range must skip buffer bar writes");
assert.strictEqual(formatCalls, prevFormat, "Same second must not call formatDuration");

// Identical rounded percentage skips fill write too
const prevFill = fillWrites;
video.currentTime = 10.251;
video.dispatchEvent(new globalThis.Event("timeupdate"));
assert.strictEqual(fillWrites, prevFill, "Unchanged rounded pct must skip style.width write");

// Leaving cached buffered range triggers syncBufferBar on timeupdate
video.buffered = {{ length: 1, start: () => 50, end: () => 80 }};
video.currentTime = 55;
video.dispatchEvent(new globalThis.Event("timeupdate"));
assert.strictEqual(bufWrites, prevBuf + 1, "Leaving cached buffered range must refresh buffer bar");

win.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_volume_drag_caches_rect_batches_raf_defers_storage_and_memoizes_hud_icon(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const storage = new Map();
let volumeWrites = 0;
let mutedWrites = 0;
const localStorageMock = {{
  getItem: (k) => storage.get(k) ?? null,
  setItem: (k, v) => {{
    if (k === "miku_player_volume") volumeWrites += 1;
    if (k === "miku_player_muted") mutedWrites += 1;
    storage.set(k, String(v));
  }},
  removeItem: (k) => storage.delete(k),
}};

const rafQueue = [];
let nextRafId = 1;
const cancelledRafs = [];
const scheduleRaf = (fn) => {{
  const id = nextRafId++;
  rafQueue.push({{ id, fn }});
  return id;
}};
const cancelRaf = (id) => {{
  cancelledRafs.push(id);
  const idx = rafQueue.findIndex((item) => item.id === id);
  if (idx >= 0) rafQueue.splice(idx, 1);
}};
const flushRaf = () => {{
  const batch = rafQueue.splice(0, rafQueue.length);
  for (const item of batch) item.fn();
}};

const doc = new EventTarget();
doc.cookie = "";
doc.getElementById = () => null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
const win = new EventTarget();
win.document = doc;
win.localStorage = localStorageMock;
win.I18n = {{ t: (k) => k }};
win.requestAnimationFrame = scheduleRaf;
win.cancelAnimationFrame = cancelRaf;

const ctx = {{
  console,
  window: win,
  document: doc,
  localStorage: localStorageMock,
  Element: MockEl,
  Event: globalThis.Event,
  EventTarget,
  AbortController,
  requestAnimationFrame: scheduleRaf,
  cancelAnimationFrame: cancelRaf,
  setTimeout,
  clearTimeout,
  I18n: win.I18n,
  performance: {{ now: () => 0 }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);

let sliderRectReads = 0;
const volumeSlider = new MockEl("div");
volumeSlider.getBoundingClientRect = () => {{
  sliderRectReads += 1;
  return {{ left: 0, width: 100, top: 0, height: 10, right: 100, bottom: 10 }};
}};
const volumeFill = new MockEl("div");
const volumeThumb = new MockEl("div");
const hudPill = new MockEl("div");
hudPill.offsetWidth = 100;
const hudIcon = new MockEl("span");
let hudIconWrites = 0;
let _hudIconHtml = "";
Object.defineProperty(hudIcon, "innerHTML", {{
  get: () => _hudIconHtml,
  set: (v) => {{
    hudIconWrites += 1;
    _hudIconHtml = v;
  }},
}});
const hudText = new MockEl("span");

const root = new MockEl("div");
root.querySelector = (sel) => {{
  if (sel === "[data-volume-slider]") return volumeSlider;
  if (sel === "[data-volume-fill]") return volumeFill;
  if (sel === "[data-volume-thumb]") return volumeThumb;
  if (sel === "[data-player-hud-pill]") return hudPill;
  if (sel === "[data-player-hud-icon]") return hudIcon;
  if (sel === "[data-player-hud-text]") return hudText;
  return null;
}};
root.querySelectorAll = () => [];

const video = new MockEl("video");
video.volume = 0.5;
video.muted = false;
video.duration = 120;
video.currentTime = 0;
video.paused = true;
video.buffered = {{ length: 0 }};

win.MikuPlayerUI.mount(root, video, {{ isLive: false }});

// Start volume drag
const down = new globalThis.Event("pointerdown");
down.pointerId = 1;
down.clientX = 20;
down.stopPropagation = () => {{}};
volumeSlider.dispatchEvent(down);

assert.strictEqual(sliderRectReads, 1, "pointerdown should read slider rect once");
assert.strictEqual(video.volume, 0.2);
assert.strictEqual(volumeWrites, 0, "pointerdown must defer volume storage write");
assert.strictEqual(mutedWrites, 0, "pointerdown must defer muted storage write");

// Burst pointermove events should coalesce into 1 rAF and not re-read rect or persist
for (const x of [30, 45, 70]) {{
  const move = new globalThis.Event("pointermove");
  move.pointerId = 1;
  move.clientX = x;
  volumeSlider.dispatchEvent(move);
}}
assert.strictEqual(rafQueue.length, 1, "Multiple pointermoves must coalesce into a single rAF");
assert.strictEqual(sliderRectReads, 1, "pointermove must reuse cached slider rect");
assert.strictEqual(volumeWrites, 0, "pointermove must not persist to localStorage");

flushRaf();
assert.strictEqual(video.volume, 0.7);
assert.strictEqual(sliderRectReads, 1, "rAF callback must reuse cached slider rect");
assert.strictEqual(volumeWrites, 0, "rAF callback must defer storage persistence");

// Another pointermove followed immediately by pointerup flushes final value and persists once
const finalMove = new globalThis.Event("pointermove");
finalMove.pointerId = 1;
finalMove.clientX = 85;
volumeSlider.dispatchEvent(finalMove);
const pendingMoveRaf = rafQueue[0].id;

const up = new globalThis.Event("pointerup");
up.pointerId = 1;
volumeSlider.dispatchEvent(up);

assert.ok(cancelledRafs.includes(pendingMoveRaf), "pointerup must cancel pending rAF");
assert.strictEqual(video.volume, 0.85, "pointerup must apply pending final clientX");
assert.strictEqual(volumeWrites, 1, "pointerup must persist volume once");
assert.strictEqual(mutedWrites, 1, "pointerup must persist muted state once");

// HUD icon memoization: repeated keyboard volume up with same 'volume' icon writes hudIcon.innerHTML once
const hudWritesBefore = hudIconWrites;
const keyUp = new globalThis.Event("keydown");
keyUp.key = "ArrowUp";
keyUp.preventDefault = () => {{}};
volumeSlider.dispatchEvent(keyUp);
volumeSlider.dispatchEvent(keyUp);
assert.strictEqual(hudIconWrites, hudWritesBefore + 1, "Same HUD iconName must skip redundant innerHTML writes");

// Active drag interrupted by destroy() cancels pending rAF and flushes dirty volume state
const writesBeforeDestroy = volumeWrites;
const down2 = new globalThis.Event("pointerdown");
down2.pointerId = 2;
down2.clientX = 40;
down2.stopPropagation = () => {{}};
volumeSlider.dispatchEvent(down2);
const move2 = new globalThis.Event("pointermove");
move2.pointerId = 2;
move2.clientX = 60;
volumeSlider.dispatchEvent(move2);
const destroyRafId = rafQueue[0].id;

win.MikuPlayerUI.destroy();
assert.ok(cancelledRafs.includes(destroyRafId), "destroy() must cancel pending volume rAF");
assert.strictEqual(volumeWrites, writesBeforeDestroy + 1, "destroy() must flush dirty volume state");
"""
        assert_node_script(self, script)

    def test_fullscreen_exit_before_panels_load_does_not_reparent_sidebar_panels(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});

class MockEl extends BaseMockEl {{
  constructor(tag) {{
    super(tag);
    this.inert = false;
    this.scrollTop = 0;
    this.scrollHeight = 0;
  }}
  focus() {{}}
  closest() {{ return null; }}
  contains(node) {{
    if (node === this) return true;
    return this.children.some((c) => c === node || (typeof c.contains === "function" && c.contains(node)));
  }}
}}

const root = new MockEl("div");
root.dataset.playerUiPanelsSrc = "/static/player_ui_panels.js";
const drawer = new MockEl("aside");
drawer.classList.add("hidden");
drawer.inert = true;
const drawerBody = new MockEl("div");
const drawerTabs = new MockEl("div");
const drawerToggleBtn = new MockEl("button");
drawerToggleBtn.classList.add("hidden");
const drawerCloseBtn = new MockEl("button");

const sidebarHome = new MockEl("div");
const playlistCard = new MockEl("div");
playlistCard.id = "playlist-card";
sidebarHome.appendChild(playlistCard);

const qMap = {{
  "[data-fs-drawer]": drawer,
  "[data-fs-drawer-body]": drawerBody,
  "[data-fs-drawer-tabs]": drawerTabs,
  "[data-fs-drawer-toggle]": drawerToggleBtn,
  "[data-fs-drawer-close]": drawerCloseBtn,
}};
root.querySelector = (sel) => qMap[sel] || null;
root.querySelectorAll = () => [];

const doc = new EventTarget();
doc.documentElement = new MockEl("html");
doc.fullscreenElement = null;
doc.getElementById = (id) => (id === "playlist-card" ? playlistCard : null);
doc.querySelector = (sel) => {{
  if (sel === "[data-playlist-home]") return sidebarHome;
  if (sel === "[data-playlist-content]") return playlistCard;
  return null;
}};
doc.createElement = (tag) => new MockEl(tag);
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};

let resolvePanels = null;
globalThis.window = {{
  I18n: {{ t: (k) => k }},
  matchMedia: () => ({{ matches: false }}),
}};
eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.window.helpers.loadScript = () =>
  new Promise((resolve) => {{
    resolvePanels = () => {{
      eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
      resolve();
    }};
  }});
globalThis.I18n = globalThis.window.I18n;
globalThis.helpers = globalThis.window.helpers;

const video = new MockEl("video");
video.duration = 120;
video.currentTime = 0;
video.volume = 1;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

(async () => {{
  // 1. Enter fullscreen, click drawer toggle, then exit fullscreen BEFORE panels script resolves
  doc.fullscreenElement = root;
  doc.dispatchEvent(new Event("fullscreenchange"));
  drawerToggleBtn.click();
  doc.fullscreenElement = null;
  doc.dispatchEvent(new Event("fullscreenchange"));

  assert.ok(typeof resolvePanels === "function", "Expected lazy panels loadScript to be triggered");
  resolvePanels();
  await new Promise((r) => setTimeout(r, 10));

  assert.strictEqual(playlistCard.getAttribute("data-in-drawer"), null, "Playlist must not be marked in drawer");
  assert.strictEqual(drawerBody.children.length, 0, "Drawer body must stay empty after fullscreen exit");
  assert.strictEqual(sidebarHome.children[0] === playlistCard, true, "Playlist must remain in sidebar home");
  assert.strictEqual(drawer.classList.contains("hidden"), true, "Drawer must remain hidden");
  assert.strictEqual(drawer.inert, true, "Drawer must remain inert");

  // 2. Direct defensive guard on createFullscreenDrawerController
  const ctrl = window.MikuPlayerUIPanels.createFullscreenDrawerController({{
    drawer,
    drawerBody,
    drawerTabs,
    drawerToggleBtn,
    drawerCloseBtn,
    isLive: false,
    isFullscreen: () => false,
    subtitleEntries: [],
    getDanmakuCommentsLength: () => 0,
    getTranscriptCtrl: () => null,
    getDanmakuListCtrl: () => null,
    isSettingsOpen: () => false,
    closeSettings: () => {{}},
    isChaptersOpen: () => false,
    closeChapters: () => {{}},
    showControls: () => {{}},
    scheduleIdle: () => {{}},
    onDrawerStateChange: () => {{}},
  }});
  ctrl.mountContent();
  ctrl.open();
  assert.strictEqual(drawerBody.children.length, 0, "Direct mountContent/open outside fullscreen must no-op");
  assert.strictEqual(drawer.classList.contains("hidden"), true, "Direct open outside fullscreen must keep drawer hidden");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_shortcuts_modal_live_vod_audio_sync_and_focus_trap(self):
        macros_src = (ROOT / "templates" / "macros.html").read_text(encoding="utf-8")
        self.assertIn("Volume (focused)", macros_src)
        self.assertIn('{{ _("Volume") if is_live else _("Seeking & volume") }}', macros_src)
        self.assertIn("<kbd>Home</kbd>", macros_src)
        self.assertIn("<kbd>End</kbd>", macros_src)

        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        player_ui_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
        player_ui_menus_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
        dom_mock_js = ROOT / "tests" / "js" / "dom_mock.js"

        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockFragment, createMockStorage }} = require({str(dom_mock_js)!r});

const body = new MockEl("body");
const doc = new globalThis.EventTarget();
doc.body = body;
doc.head = new MockEl("head");
doc.documentElement = new MockEl("html");
doc.readyState = "complete";
doc.createElement = (tag) => new MockEl(tag);
doc.createElementNS = (_ns, tag) => new MockEl(tag);
doc.createDocumentFragment = () => createMockFragment();
doc.getElementById = (id) => body.querySelector("#" + id);
doc.querySelector = (sel) => body.querySelector(sel);
doc.querySelectorAll = (sel) => body.querySelectorAll(sel);

const root = new MockEl("div");
const video = new MockEl("video");
video.duration = 120;
const invoker = new MockEl("button");
let focusedEl = invoker;
const trackFocus = (el) => {{
  el.focus = () => {{ focusedEl = el; doc.activeElement = el; }};
  return el;
}};
trackFocus(invoker);
trackFocus(root);
doc.activeElement = invoker;
root.appendChild(video);
doc.body.appendChild(root);

const origCreate = doc.createElement.bind(doc);
doc.createElement = (tag) => trackFocus(origCreate(tag));

const win = new EventTarget();
win.document = doc;
win.location = {{ href: "https://miku.test/video/BV1short01", pathname: "/video/BV1short01", search: "" }};
win.localStorage = createMockStorage();
win.I18n = {{ t: (k) => k }};
win.matchMedia = () => ({{ matches: false, addEventListener: () => {{}} }});
win.requestAnimationFrame = (fn) => fn();
win.cancelAnimationFrame = () => {{}};

const ctx = {{
  window: win,
  document: doc,
  localStorage: win.localStorage,
  I18n: win.I18n,
  Element: MockEl,
  HTMLElement: MockEl,
  Node: MockEl,
  Event,
  CustomEvent,
  EventTarget,
  AbortController,
  console,
  setTimeout, clearTimeout, setInterval, clearInterval,
}};
ctx.globalThis = ctx;
const vmCtx = vm.createContext(ctx);
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(player_ui_menus_js)!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(player_ui_js)!r}, "utf8"), vmCtx);

const getText = (el) => (el.textContent || "") + " " + (el.children || []).map(getText).join(" ");

// 1. Live helpDialog filters out VOD-only shortcuts
const liveDlg = win.MikuPlayerUIMenus.createHelpDialog({{
  closeShortcuts: () => {{}},
  signal: new AbortController().signal,
  isLive: true,
  isAudio: false,
}});
const liveText = getText(liveDlg);
assert.ok(liveText.includes("Shift+H"), "live video help dialog includes Mirror video");
assert.ok(!liveText.includes("Shift+A"), "live help dialog excludes A-B loop");
assert.ok(!liveText.includes("Shift+←"), "live help dialog excludes chapters");

// 2. VOD helpDialog includes A-B, Mirror, parts & chapters, and traps Tab + restores focus
win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false }});
const openEvt = new Event("keydown", {{ bubbles: true, cancelable: true }});
openEvt.key = "?";
doc.dispatchEvent(openEvt);
const dlg = root.querySelector("[data-shortcuts-dialog]");
assert.ok(dlg, "helpDialog created when shortcutsModal is absent");
const dlgText = getText(dlg);
assert.ok(dlgText.includes("Shift+A"));
assert.ok(dlgText.includes("Shift+B"));
assert.ok(dlgText.includes("Shift+X"));
assert.ok(dlgText.includes("Shift+H"));
assert.ok(dlgText.includes("Shift+←"));
assert.ok(dlgText.includes("Shift+→"));
const closeBtn = dlg.querySelector("[data-shortcuts-close]");
assert.strictEqual(focusedEl === closeBtn, true, "opening helpDialog must focus close button");

// Tab stays trapped on closeBtn (single focusable)
const tabEvt = new Event("keydown", {{ bubbles: true, cancelable: true }});
tabEvt.key = "Tab";
doc.dispatchEvent(tabEvt);
assert.strictEqual(tabEvt.defaultPrevented, true, "Tab inside helpDialog must be trapped");
assert.strictEqual(focusedEl === closeBtn, true);

// Escape closes and restores focus to invoker
const escEvt = new Event("keydown", {{ bubbles: true, cancelable: true }});
escEvt.key = "Escape";
doc.dispatchEvent(escEvt);
assert.strictEqual(dlg.hidden, true);
assert.strictEqual(focusedEl === invoker, true, "closing helpDialog must restore focus to invoker");

win.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_player_submenu_css_scopes_buttons_and_firefox_speed_slider(self):
        player_css = (ROOT / "static" / "themes" / "modern" / "css" / "player-input.css").read_text(encoding="utf-8")
        self.assertIn('#quality-list [data-menu-view="speed"] > button,', player_css)
        self.assertIn('#quality-list [data-menu-view="speed"] > button:hover,', player_css)
        self.assertNotIn('#quality-list [data-menu-view="speed"] button,', player_css)
        self.assertIn('#captions-list [data-menu-view="main"] > button,', player_css)
        self.assertIn('#captions-list [data-menu-view="secondary"] > button,', player_css)
        self.assertIn('#captions-list [data-menu-view="settings"] > button[data-menu-back],', player_css)
        self.assertNotIn("\n#captions-list button,", player_css)
        self.assertNotIn("\n#captions-list button:hover,", player_css)
        # Firefox-safe range slider rules
        self.assertIn(".miku-dm-slider::-moz-range-track", player_css)
        self.assertIn('#quality-list [data-menu-view="speed"] [data-speed-slider]', player_css)
        self.assertIn('#quality-list [data-menu-view="speed"] [data-speed-dec]', player_css)
        self.assertIn('#quality-list [data-menu-view="speed"] [data-speed-inc]', player_css)

    def test_context_menu_persists_after_right_click_pointerup_and_dismisses_on_outside_click(self):
        player_ui_menus_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockFragment, createMockStorage }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const doc = new globalThis.EventTarget();
doc.body = body;
doc.head = new MockEl("head");
doc.documentElement = new MockEl("html");
doc.readyState = "complete";
doc.createElementNS = (_ns, tag) => new MockEl(tag);
doc.createDocumentFragment = () => createMockFragment();
doc.getElementById = (id) => body.querySelector("#" + id);
doc.querySelector = (sel) => body.querySelector(sel);
doc.querySelectorAll = (sel) => body.querySelectorAll(sel);
const focusCalls = [];
doc.createElement = (tag) => {{
  const el = new MockEl(tag);
  el.focus = (opts) => {{
    focusCalls.push({{ el, opts }});
    doc.activeElement = el;
  }};
  return el;
}};
const root = new MockEl("div");
root.id = "miku-player";
root.getBoundingClientRect = () => ({{ left: 0, top: 0, width: 640, height: 360 }});

const video = new MockEl("video");
video.id = "player";
video.duration = 120;
video.currentTime = 15;
video.volume = 1;
video.playbackRate = 1;
video.loop = false;
video.paused = true;
video.buffered = {{ length: 0 }};
let playCalls = 0;
video.play = () => {{
  playCalls += 1;
  return Promise.resolve();
}};
video.pause = () => {{}};

const gestureLayer = new MockEl("div");
gestureLayer.setAttribute("data-player-gesture-layer", "");
gestureLayer.getBoundingClientRect = () => ({{ left: 0, top: 0, width: 640, height: 360 }});

const contextMenuEl = new MockEl("div");
contextMenuEl.id = "miku-player-context-menu";
contextMenuEl.hidden = true;
contextMenuEl.inert = true;
contextMenuEl.classList.add("hidden");
contextMenuEl.offsetWidth = 210;
contextMenuEl.offsetHeight = 200;

const outsideEl = new MockEl("div");
outsideEl.id = "outside-area";

root.appendChild(video);
root.appendChild(gestureLayer);
root.appendChild(contextMenuEl);
doc.body.appendChild(root);
doc.body.appendChild(outsideEl);

const win = new EventTarget();
win.document = doc;
win.location = {{
  origin: "https://miku.test",
  href: "https://miku.test/video/BV1ctx001",
  pathname: "/video/BV1ctx001",
  search: "",
}};
win.localStorage = createMockStorage();
win.I18n = {{ t: (k) => k }};
win.matchMedia = () => ({{ matches: false, addEventListener: () => {{}} }});
win.requestAnimationFrame = (fn) => fn();
win.cancelAnimationFrame = () => {{}};
win.current_vid = "BV1ctx001";

const ctx = {{
  window: win,
  document: doc,
  localStorage: win.localStorage,
  I18n: win.I18n,
  Element: MockEl,
  HTMLElement: MockEl,
  Node: MockEl,
  Event,
  CustomEvent,
  EventTarget,
  AbortController,
  URL,
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
}};
ctx.globalThis = ctx;
const vmCtx = vm.createContext(ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(player_ui_menus_js)!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), vmCtx);

const mkPointer = (type, button, target, clientX = 100, clientY = 100, extra = {{}}) => {{
  const ev = new Event(type, {{ bubbles: true, cancelable: true }});
  ev.pointerType = "mouse";
  ev.button = button;
  ev.clientX = clientX;
  ev.clientY = clientY;
  Object.assign(ev, extra);
  Object.defineProperty(ev, "target", {{ value: target }});
  return ev;
}};

const dispatchContextMenuGesture = (clientX, clientY, opts = {{}}) => {{
  const {{
    button = 2,
    ctrlKey = false,
    releaseTarget = "gesture",
    order = "mousedown",
  }} = opts;
  const extra = {{ ctrlKey }};
  gestureLayer.dispatchEvent(mkPointer("pointerdown", button, gestureLayer, clientX, clientY, extra));
  doc.dispatchEvent(mkPointer("pointerdown", button, gestureLayer, clientX, clientY, extra));
  gestureLayer.dispatchEvent(mkPointer("mousedown", button, gestureLayer, clientX, clientY, extra));
  doc.dispatchEvent(mkPointer("mousedown", button, gestureLayer, clientX, clientY, extra));

  const fireContextMenu = () => {{
    const cm = new Event("contextmenu", {{ bubbles: true, cancelable: true }});
    cm.button = button;
    cm.ctrlKey = ctrlKey;
    cm.clientX = clientX;
    cm.clientY = clientY;
    Object.defineProperty(cm, "target", {{ value: gestureLayer }});
    gestureLayer.dispatchEvent(cm);
  }};

  const fireRelease = () => {{
    let target = gestureLayer;
    if (releaseTarget === "inside") {{
      target = contextMenuEl.querySelector("button") || contextMenuEl;
    }} else if (releaseTarget === "outside-player") {{
      target = outsideEl;
    }}
    const rx = releaseTarget === "inside" ? clientX + 12 : Math.max(0, clientX - 12);
    const ry = releaseTarget === "inside" ? clientY + 12 : Math.max(0, clientY - 12);
    target.dispatchEvent(mkPointer("pointerup", button, target, rx, ry, extra));
    doc.dispatchEvent(mkPointer("pointerup", button, target, rx, ry, extra));
    target.dispatchEvent(mkPointer("mouseup", button, target, rx, ry, extra));
    doc.dispatchEvent(mkPointer("mouseup", button, target, rx, ry, extra));
    if (button !== 0) {{
      target.dispatchEvent(mkPointer("auxclick", button, target, rx, ry, extra));
      doc.dispatchEvent(mkPointer("auxclick", button, target, rx, ry, extra));
    }}
  }};

  if (order === "mouseup") {{
    fireRelease();
    fireContextMenu();
  }} else {{
    fireContextMenu();
    fireRelease();
  }}
}};

(async () => {{
  const ui = win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false }});

  dispatchContextMenuGesture(120, 80, {{ releaseTarget: "gesture", order: "mousedown" }});
  assert.strictEqual(contextMenuEl.hidden, false, "context menu must remain visible when right-click releases outside menu on gestureLayer");
  assert.strictEqual(contextMenuEl.inert, false, "context menu must remain interactive after outside right-click pointerup");
  assert.strictEqual(contextMenuEl.classList.contains("hidden"), false, "context menu must not have hidden class");
  assert.strictEqual(contextMenuEl.style.left, "120px");
  assert.ok(focusCalls.length >= 1, "first context menu item should be focused");
  assert.strictEqual(
    focusCalls[focusCalls.length - 1].opts?.preventScroll,
    true,
    "context menu focus must pass preventScroll: true"
  );

  dispatchContextMenuGesture(180, 95, {{ releaseTarget: "outside-player", order: "mousedown" }});
  assert.strictEqual(contextMenuEl.hidden, false, "context menu must remain visible when right-click releases outside player");
  assert.strictEqual(contextMenuEl.style.left, "180px");

  dispatchContextMenuGesture(260, 110, {{ releaseTarget: "inside", order: "mousedown" }});
  assert.strictEqual(contextMenuEl.hidden, false, "context menu must remain visible when right-click releases inside menu");
  assert.strictEqual(contextMenuEl.style.left, "260px");
  assert.strictEqual(video.loop, false, "right-click release inside menu must not activate menu item");

  dispatchContextMenuGesture(200, 100, {{ releaseTarget: "gesture", order: "mouseup" }});
  assert.strictEqual(contextMenuEl.hidden, false, "context menu must remain visible under Windows mouseup->contextmenu ordering");
  assert.strictEqual(contextMenuEl.style.left, "200px");

  dispatchContextMenuGesture(160, 85, {{
    button: 0,
    ctrlKey: true,
    releaseTarget: "gesture",
    order: "mousedown",
  }});
  assert.strictEqual(contextMenuEl.hidden, false, "macOS Ctrl+Left-Click releasing outside menu must keep context menu open");
  assert.strictEqual(contextMenuEl.style.left, "160px");
  await new Promise((r) => setTimeout(r, 260));
  assert.strictEqual(playCalls, 0, "macOS Ctrl+Left-Click releasing outside menu must not toggle playback");

  dispatchContextMenuGesture(220, 105, {{
    button: 0,
    ctrlKey: true,
    releaseTarget: "inside",
    order: "mousedown",
  }});
  assert.strictEqual(contextMenuEl.hidden, false, "macOS Ctrl+Left-Click releasing inside menu must keep context menu open");
  assert.strictEqual(contextMenuEl.style.left, "220px");

  const loopBtn = contextMenuEl.querySelector('[data-context-action="loop"]');
  assert.ok(loopBtn, "expected Loop item in context menu");
  loopBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
  assert.strictEqual(video.loop, true, "clicking Loop menu item must enable loop");
  assert.strictEqual(contextMenuEl.hidden, true, "clicking menu item must close context menu");

  dispatchContextMenuGesture(140, 90, {{ releaseTarget: "gesture", order: "mousedown" }});
  assert.strictEqual(contextMenuEl.hidden, false);
  gestureLayer.dispatchEvent(mkPointer("pointerdown", 0, gestureLayer, 50, 50));
  doc.dispatchEvent(mkPointer("pointerdown", 0, gestureLayer, 50, 50));
  assert.strictEqual(contextMenuEl.hidden, true, "left pointerdown on gestureLayer must close context menu");
  gestureLayer.dispatchEvent(mkPointer("pointerup", 0, gestureLayer, 50, 50));
  doc.dispatchEvent(mkPointer("pointerup", 0, gestureLayer, 50, 50));
  await new Promise((r) => setTimeout(r, 260));
  assert.strictEqual(playCalls, 0, "dismissing context menu on gestureLayer must not toggle playback");

  dispatchContextMenuGesture(140, 90, {{ releaseTarget: "gesture", order: "mousedown" }});
  assert.strictEqual(contextMenuEl.hidden, false);
  gestureLayer.dispatchEvent(mkPointer("pointerdown", 0, gestureLayer, 50, 50));
  doc.dispatchEvent(mkPointer("pointerdown", 0, gestureLayer, 50, 50));
  doc.dispatchEvent(mkPointer("pointerup", 0, outsideEl, 10, 10));
  assert.strictEqual(contextMenuEl.hidden, true);

  gestureLayer.dispatchEvent(mkPointer("pointerdown", 0, gestureLayer, 50, 50));
  doc.dispatchEvent(mkPointer("pointerdown", 0, gestureLayer, 50, 50));
  gestureLayer.dispatchEvent(mkPointer("pointerup", 0, gestureLayer, 50, 50));
  doc.dispatchEvent(mkPointer("pointerup", 0, gestureLayer, 50, 50));
  await new Promise((r) => setTimeout(r, 260));
  assert.strictEqual(playCalls, 1, "subsequent left-click on gestureLayer must toggle playback normally");

  dispatchContextMenuGesture(140, 90, {{ releaseTarget: "inside", order: "mousedown" }});
  assert.strictEqual(contextMenuEl.hidden, false);
  doc.dispatchEvent(mkPointer("pointerdown", 0, outsideEl, 10, 10));
  assert.strictEqual(contextMenuEl.hidden, true, "clicking outside player must close context menu");

  dispatchContextMenuGesture(140, 90, {{ releaseTarget: "gesture", order: "mousedown" }});
  assert.strictEqual(contextMenuEl.hidden, false);
  gestureLayer.dispatchEvent(mkPointer("pointerdown", 0, gestureLayer, 50, 50));
  doc.dispatchEvent(mkPointer("pointerdown", 0, gestureLayer, 50, 50));
  gestureLayer.dispatchEvent(mkPointer("pointercancel", 0, gestureLayer, 50, 50));
  assert.strictEqual(contextMenuEl.hidden, true);
  gestureLayer.dispatchEvent(mkPointer("pointerup", 0, gestureLayer, 50, 50));
  doc.dispatchEvent(mkPointer("pointerup", 0, gestureLayer, 50, 50));
  await new Promise((r) => setTimeout(r, 260));
  assert.strictEqual(playCalls, 2, "pointercancel must clear suppressGesturePointerUp so subsequent pointerup is not swallowed");

  ui.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_open_shortcuts_and_screen_lock_dismiss_open_overlays(self):
        helpers_js = Path("static/themes/modern/js/_helpers.js").resolve()
        player_ui_js = Path("static/themes/modern/js/player_ui.js").resolve()
        player_ui_menus_js = Path("static/themes/modern/js/player_ui_menus.js").resolve()
        player_ui_panels_js = Path("static/themes/modern/js/player_ui_panels.js").resolve()

        script = f"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(Path("tests/js/dom_mock.js").resolve())!r});

const body = new MockEl("body");
const root = new MockEl("div", {{ rect: {{ left: 0, top: 0, width: 800, height: 450 }} }});
root.setAttribute("data-player-ui", "");

const video = new MockEl("video");
video.paused = false;
video.duration = 120;
video.currentTime = 10;
video.volume = 1;
video.muted = false;
video.buffered = {{ length: 0 }};
const trackEn = {{ kind: "subtitles", label: "English", language: "en", mode: "disabled", cues: [] }};
const trackEl = new MockEl("track");
trackEl.setAttribute("kind", "subtitles");
trackEl.setAttribute("srclang", "en");
trackEl.setAttribute("label", "English");
trackEl.track = trackEn;
video.appendChild(trackEl);
video.textTracks = [trackEn];
root.appendChild(video);

const gestureLayer = new MockEl("div"); gestureLayer.setAttribute("data-player-gesture-layer", ""); root.appendChild(gestureLayer);
const captionsBtn = new MockEl("button"); captionsBtn.id = "captions-btn"; root.appendChild(captionsBtn);
const captionsSelect = new MockEl("select"); captionsSelect.setAttribute("data-captions-select", ""); root.appendChild(captionsSelect);
const captionsMenu = new MockEl("div"); captionsMenu.id = "captions-menu"; captionsMenu.classList.add("hidden"); captionsMenu.hidden = true; root.appendChild(captionsMenu);
const captionsList = new MockEl("div"); captionsList.id = "captions-list"; captionsMenu.appendChild(captionsList);
const chaptersBtn = new MockEl("button"); chaptersBtn.id = "chapters-btn"; root.appendChild(chaptersBtn);
const chaptersPopover = new MockEl("div"); chaptersPopover.id = "chapters-menu"; chaptersPopover.classList.add("hidden"); chaptersPopover.hidden = true; root.appendChild(chaptersPopover);
const chaptersList = new MockEl("div"); chaptersList.id = "chapters-list"; chaptersPopover.appendChild(chaptersList);
const shortcutsModal = new MockEl("div"); shortcutsModal.setAttribute("data-shortcuts-modal", ""); shortcutsModal.classList.add("hidden"); root.appendChild(shortcutsModal);
const shortcutsClose = new MockEl("button"); shortcutsClose.setAttribute("data-shortcuts-close", ""); shortcutsModal.appendChild(shortcutsClose);
const contextMenuEl = new MockEl("div"); contextMenuEl.id = "miku-player-context-menu"; contextMenuEl.classList.add("hidden"); contextMenuEl.hidden = true; root.appendChild(contextMenuEl);
const lockBtn = new MockEl("button"); lockBtn.setAttribute("data-lock-btn", ""); root.appendChild(lockBtn);
const drawer = new MockEl("div"); drawer.setAttribute("data-player-drawer", ""); drawer.classList.add("hidden"); root.appendChild(drawer);
const drawerTabs = new MockEl("div"); drawerTabs.setAttribute("data-player-drawer-tabs", ""); drawer.appendChild(drawerTabs);
const drawerBody = new MockEl("div"); drawerBody.setAttribute("data-player-drawer-body", ""); drawer.appendChild(drawerBody);
const drawerToggle = new MockEl("button"); drawerToggle.setAttribute("data-drawer-toggle", ""); root.appendChild(drawerToggle);

const playlistHome = new MockEl("div"); playlistHome.setAttribute("data-playlist-home", "");
const playlistContent = new MockEl("div"); playlistContent.setAttribute("data-playlist-content", "");
playlistHome.appendChild(playlistContent);
body.appendChild(playlistHome);
body.appendChild(root);

let fullscreenEl = root;
const doc = Object.assign(new EventTarget(), {{
  body,
  documentElement: new MockEl("html"),
  get fullscreenElement() {{ return fullscreenEl; }},
  activeElement: body,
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
  CustomEvent,
  AbortController,
  innerWidth: 1280,
  innerHeight: 800,
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  I18n: {{ t: (k) => k }},
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  requestAnimationFrame: (cb) => {{ cb(Date.now()); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  performance: {{ now: () => 0 }},
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_menus_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_panels_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_js)!r}, "utf8"), ctx);

const ui = win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false }});
ui.setTimelineData({{ storyboard: null, chapters: [{{ from: 0, to: 60, content: "Intro" }}] }});

// 1. Opening captions menu and pressing '?' opens shortcuts and closes captions
captionsBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(captionsBtn.getAttribute("aria-expanded"), "true", "captions menu should open on click");
assert.strictEqual(captionsMenu.inert, false);

const qEvt = new Event("keydown", {{ cancelable: true }});
qEvt.key = "?";
Object.defineProperty(qEvt, "target", {{ value: body }});
doc.dispatchEvent(qEvt);
assert.strictEqual(shortcutsModal.classList.contains("hidden"), false, "shortcuts modal should open");
assert.strictEqual(captionsBtn.getAttribute("aria-expanded"), "false", "openShortcuts must close captions menu");
assert.strictEqual(captionsMenu.inert, true);

// 2. Locking screen in fullscreen dismisses shortcuts, captions, chapters, drawer, and context menu
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(shortcutsModal.classList.contains("hidden"), true, "screen lock must close shortcuts");

// Unlock, open captions, then lock again
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
captionsBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(captionsBtn.getAttribute("aria-expanded"), "true");
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(captionsBtn.getAttribute("aria-expanded"), "false", "screen lock must close captions");

// Unlock, open chapters, then lock
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
chaptersBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(chaptersBtn.getAttribute("aria-expanded"), "true");
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(chaptersBtn.getAttribute("aria-expanded"), "false", "screen lock must close chapters");

// Unlock, open context menu, then lock
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
const cmEvt = new Event("contextmenu", {{ cancelable: true, bubbles: true }});
cmEvt.clientX = 100;
cmEvt.clientY = 100;
gestureLayer.dispatchEvent(cmEvt);
assert.strictEqual(contextMenuEl.hidden, false);
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(contextMenuEl.hidden, true, "screen lock must close context menu");

// Unlock, open fullscreen drawer, then lock
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
drawerToggle.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(drawer.classList.contains("hidden"), false, "drawer should open");
lockBtn.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(drawer.classList.contains("hidden"), true, "screen lock must close drawer");

ui.destroy();
"""
        assert_node_script(self, script)

    def test_autonext_skipped_when_ab_loop_is_active(self):
        player_js = Path("static/themes/modern/js/player.js").read_text(encoding="utf-8")
        start = player_js.index("function setupAutoNext(")
        end = player_js.index("\nfunction teardownMikuPlayerForBfcache(")
        snippet = player_js[start:end]

        script = f"""
const assert = require("assert");
const vm = require("vm");

let endedHandler = null;
const video = {{
  loop: false,
  addEventListener(type, fn) {{
    if (type === "ended") endedHandler = fn;
  }},
  removeEventListener() {{}},
  play: () => Promise.resolve(),
}};

let abActive = true;
let showUpNextCalls = 0;
const sandbox = {{
  Number,
  String,
  Boolean,
  video,
  document: {{
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
  }},
  window: {{
    current_vid: "BV1abGuard01",
    idx: 0,
    total_pages: 2,
    ato: true,
    is_live: false,
    is_audio: false,
    location: {{ href: "https://miku.example/video/BV1abGuard01:0" }},
    helpers: {{
      buildWatchUrl: (vid, opts) => `/video/${{vid}}:${{opts.idx}}?ato=1`,
    }},
    MikuPlayerUI: {{
      consumeSleepTimerEnd: () => false,
      hasAbLoop: () => abActive,
      showUpNext: (target, cbs) => {{
        showUpNextCalls += 1;
        cbs.onPlayNow();
        return true;
      }},
    }},
  }},
}};
vm.runInNewContext({snippet!r} + "\\nsetupAutoNext(video);", sandbox);

endedHandler({{ type: "ended" }});
assert.strictEqual(showUpNextCalls, 0, "auto-next must not trigger while A-B loop is active");
assert.strictEqual(sandbox.window.location.href, "https://miku.example/video/BV1abGuard01:0");

abActive = false;
endedHandler({{ type: "ended" }});
assert.strictEqual(showUpNextCalls, 1, "auto-next must resume once A-B loop is cleared");
assert.strictEqual(sandbox.window.location.href, "/video/BV1abGuard01:1?ato=1");
"""
        assert_node_script(self, script)

    def test_playback_extras_destroy_restores_mutated_vtt_cues_and_prevents_remount_drift(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const win = new globalThis.EventTarget();
win.I18n = {{ t: (k) => k }};
win.helpers = {{}};
const doc = new globalThis.EventTarget();
doc.createElement = (tag) => new MockEl(tag);
doc.createTextNode = (text) => ({{ nodeType: 3, textContent: String(text) }});

const sandbox = {{
  window: win,
  document: doc,
  I18n: win.I18n,
  console,
  Event: globalThis.Event,
  Math,
  Number,
  String,
  Array,
  Map,
  WeakMap,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"), sandbox);

const cueA = {{ startTime: 10.0, endTime: 15.0 }};
const cueClamped = {{ startTime: 1.0, endTime: 3.0 }};
const track = {{ mode: "showing", cues: [cueA, cueClamped] }};
const video = new MockEl("video");
video.textTracks = [track];
const root = new MockEl("div");

const mountCtrl = () =>
  win.MikuPlayerUIMenus.createPlaybackExtrasController({{
    root,
    video,
    settingsList: null,
    mobileMirrorSwitch: null,
    mobileMirrorKnob: null,
    mobileMirrorCheck: null,
    mobileSleepValue: null,
    mobileBoostValue: null,
    showHud: () => {{}},
    syncPlayState: () => {{}},
    closeSettings: () => {{}},
    closeMobileSheet: () => {{}},
    updateControlBarMetrics: () => {{}},
    syncLoopState: () => {{}},
    clamp: (v, lo, hi) => Math.max(lo, Math.min(hi, v)),
  }});

const ctrl1 = mountCtrl();
ctrl1.applyCaptionOffset(2.0, [track], null, null);
assert.strictEqual(cueA.startTime, 12.0);
assert.strictEqual(cueA.endTime, 17.0);
ctrl1.applyCaptionOffset(-2.0, [track], null, null);
assert.strictEqual(cueClamped.startTime, 0);
assert.strictEqual(cueClamped.endTime, 1.0);

ctrl1.destroy();
assert.strictEqual(cueA.startTime, 10.0);
assert.strictEqual(cueA.endTime, 15.0);
assert.strictEqual(cueClamped.startTime, 1.0);
assert.strictEqual(cueClamped.endTime, 3.0);

const ctrl2 = mountCtrl();
ctrl2.applyCaptionOffset(1.0, [track], null, null);
assert.strictEqual(cueA.startTime, 11.0);
assert.strictEqual(cueA.endTime, 16.0);
ctrl2.applyCaptionOffset(0.0, [track], null, null);
assert.strictEqual(cueA.startTime, 10.0);
assert.strictEqual(cueA.endTime, 15.0);
assert.strictEqual(cueClamped.startTime, 1.0);
assert.strictEqual(cueClamped.endTime, 3.0);
ctrl2.destroy();
"""
        assert_node_script(self, script)

    def test_lazy_settings_subview_hydration_restores_focus_and_menu_sizing(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement }} = require({str(DOM_MOCK_PATH)!r});

const helpersSrc = fs.readFileSync({str(HELPERS_JS)!r}, "utf8");
const dmSettingsSrc = fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8");
const playerUiSrc = fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8");
const playerUiMenusSrc = fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8");

function buildHarness() {{
  const doc = new globalThis.EventTarget();
  doc.readyState = "complete";
  doc.body = new MockEl("body");
  doc.documentElement = new MockEl("html");
  doc.activeElement = doc.body;
  const wrapFocus = (el) => {{
    el.focus = () => {{
      doc.activeElement = el;
    }};
    el.replaceWith = (replacement) => {{
      const p = el.parentNode;
      if (!p || !Array.isArray(p.children)) return;
      const idx = p.children.indexOf(el);
      if (idx >= 0) {{
        p.children[idx] = replacement;
        replacement.parentNode = p;
        el.parentNode = null;
      }}
    }};
    return el;
  }};
  doc.createElement = (tag) => wrapFocus(createMockElement(tag));
  doc.createTextNode = (text) => ({{ nodeType: 3, textContent: String(text) }});
  doc.createDocumentFragment = () => new MockEl("fragment");
  doc.getElementById = (id) => doc.body.querySelector("#" + id);
  doc.querySelector = (sel) => doc.body.querySelector(sel);
  doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

  const pendingLoads = [];
  const win = new globalThis.EventTarget();
  win.innerWidth = 1280;
  win.innerHeight = 720;
  win.I18n = {{ t: (k) => k }};
  win.miku_danmaku_enabled = true;

  const sandbox = {{
    window: win,
    document: doc,
    I18n: win.I18n,
    console,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    AbortController: globalThis.AbortController,
    URL,
    URLSearchParams,
    Math,
    Number,
    String,
    Boolean,
    Array,
    Map,
    WeakMap,
    Set,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    requestAnimationFrame: (cb) => {{ cb(0); return 1; }},
    cancelAnimationFrame: () => {{}},
    matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  }};
  sandbox.globalThis = sandbox;
  vm.runInNewContext(helpersSrc, sandbox);
  vm.runInNewContext(dmSettingsSrc, sandbox);
  sandbox.helpers = win.helpers;
  win.helpers.loadScript = () =>
    new Promise((resolve) => {{
      pendingLoads.push(resolve);
    }});
  vm.runInNewContext(playerUiSrc, sandbox);

  const root = doc.createElement("div");
  root.className = "miku-player-root";
  root.dataset.playerUiMenusSrc = "/static/player_ui_menus.js";
  root.getBoundingClientRect = () => ({{ top: 0, left: 0, right: 1000, bottom: 560, width: 1000, height: 560 }});

  const controls = doc.createElement("div");
  controls.className = "miku-controls";
  controls.getBoundingClientRect = () => ({{ top: 510, left: 0, right: 1000, bottom: 560, width: 1000, height: 50 }});
  root.appendChild(controls);

  const settingsBtn = doc.createElement("button");
  settingsBtn.id = "quality-btn";
  settingsBtn.getBoundingClientRect = () => ({{ top: 520, left: 940, right: 980, bottom: 556, width: 40, height: 36 }});
  controls.appendChild(settingsBtn);

  const settingsMenu = doc.createElement("div");
  settingsMenu.id = "quality-menu";
  settingsMenu.inert = true;
  settingsMenu.className = "opacity-0 pointer-events-none scale-95";
  const settingsList = doc.createElement("div");
  settingsList.id = "quality-list";
  settingsMenu.appendChild(settingsList);
  root.appendChild(settingsMenu);

  const dmContainer = doc.createElement("div");
  dmContainer.className = "miku-danmaku";
  root.appendChild(dmContainer);

  doc.body.appendChild(root);

  const video = doc.createElement("video");
  video.volume = 1;
  video.muted = false;
  video.playbackRate = 1;
  video.duration = 120;
  video.currentTime = 0;
  video.paused = true;
  video.ended = false;
  video.buffered = {{ length: 0 }};

  win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false, hasDanmaku: true }});
  win.MikuPlayerUI.setupVodMenu({{
    sources: [{{ quality: 80, new_description: "1080P" }}],
    isDash: false,
    isAudio: false,
  }});

  const collectText = (el) => {{
    if (!el) return "";
    let out = String(el.textContent || "");
    if (Array.isArray(el.children)) {{
      for (const ch of el.children) out += " " + collectText(ch);
    }}
    return out;
  }};

  const findRowByText = (needle) =>
    settingsList
      .querySelectorAll("button")
      .find((b) => collectText(b).toLowerCase().includes(needle.toLowerCase()));

  const resolveMenus = async () => {{
    vm.runInNewContext(playerUiMenusSrc, sandbox);
    while (pendingLoads.length) {{
      pendingLoads.shift()();
    }}
    await new Promise((r) => setTimeout(r, 15));
  }};

  return {{ doc, win, root, settingsBtn, settingsMenu, settingsList, findRowByText, resolveMenus }};
}}

(async () => {{
  // 1. Playback Speed lazy hydration restores focus and updates menu sizing
  const h1 = buildHarness();
  h1.settingsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  const speedTrigger = h1.findRowByText("Playback speed");
  assert.ok(speedTrigger);
  speedTrigger.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  h1.settingsList.style.maxHeight = "";
  h1.doc.activeElement = h1.doc.body;
  await h1.resolveMenus();
  assert.ok(h1.settingsList.style.maxHeight, "speed hydration must reposition settings menu");
  assert.strictEqual(
    h1.settingsList.contains(h1.doc.activeElement),
    true,
    "speed hydration must restore focus inside settingsList"
  );
  h1.win.MikuPlayerUI.destroy();

  // 2. Danmaku Settings lazy hydration restores focus and updates menu sizing
  const h2 = buildHarness();
  h2.settingsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  const dmTrigger = h2.findRowByText("Danmaku settings");
  assert.ok(dmTrigger);
  dmTrigger.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  h2.settingsList.style.maxHeight = "";
  h2.doc.activeElement = h2.doc.body;
  await h2.resolveMenus();
  assert.ok(h2.settingsList.style.maxHeight, "danmaku settings hydration must reposition settings menu");
  assert.strictEqual(
    h2.settingsList.contains(h2.doc.activeElement),
    true,
    "danmaku settings hydration must restore focus inside settingsList"
  );
  h2.win.MikuPlayerUI.destroy();

  // 3. Closing settings or returning to main before script resolves must not steal focus or reposition
  const h3 = buildHarness();
  h3.settingsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  const speedTrigger3 = h3.findRowByText("Playback speed");
  speedTrigger3.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  h3.settingsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  h3.settingsList.style.maxHeight = "";
  const outsideBtn = h3.doc.createElement("button");
  h3.doc.body.appendChild(outsideBtn);
  outsideBtn.focus();
  await h3.resolveMenus();
  assert.strictEqual(h3.settingsList.style.maxHeight, "");
  assert.strictEqual(h3.doc.activeElement, outsideBtn);
  h3.win.MikuPlayerUI.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_lazy_menu_open_cancellation_and_slider_pointer_drag_recovery(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement }} = require({str(DOM_MOCK_PATH)!r});

function buildEnv(deferScripts) {{
  const doc = new globalThis.EventTarget();
  doc.body = new MockEl("body");
  doc.activeElement = doc.body;
  doc.createElement = (tag) => createMockElement(tag);
  doc.createElementNS = (_ns, tag) => createMockElement(tag);
  doc.createDocumentFragment = () => new MockEl("fragment");
  doc.getElementById = (id) => doc.body.querySelector("#" + id);
  doc.querySelector = (sel) => doc.body.querySelector(sel);
  doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

  const root = createMockElement("div");
  root.setAttribute("data-player-ui-menus-src", "/static/themes/modern/dist/js/player_ui_menus.min.js");
  root.setAttribute("data-player-ui-panels-src", "/static/themes/modern/dist/js/player_ui_panels.min.js");
  const video = createMockElement("video");
  video.duration = 200;
  video.currentTime = 20;
  video.volume = 0.5;
  video.muted = false;
  video.paused = false;
  video.textTracks = [];
  video.play = () => Promise.resolve();
  video.pause = () => {{}};

  const gestureLayer = createMockElement("div");
  gestureLayer.setAttribute("data-player-gesture-layer", "");
  const captionsBtn = createMockElement("button");
  captionsBtn.id = "captions-btn";
  const captionsMenu = createMockElement("div");
  captionsMenu.id = "captions-menu";
  captionsMenu.className = "opacity-0 pointer-events-none scale-95";
  const captionsList = createMockElement("div");
  captionsList.id = "captions-list";
  captionsMenu.appendChild(captionsList);

  const settingsBtn = createMockElement("button");
  settingsBtn.id = "quality-btn";
  const settingsMenu = createMockElement("div");
  settingsMenu.id = "quality-menu";
  settingsMenu.className = "opacity-0 pointer-events-none scale-95";
  const settingsList = createMockElement("div");
  settingsList.id = "quality-list";
  settingsMenu.appendChild(settingsList);

  const contextMenuEl = createMockElement("div");
  contextMenuEl.id = "miku-player-context-menu";
  contextMenuEl.hidden = true;

  const statsOverlay = createMockElement("div");
  statsOverlay.setAttribute("data-stats-overlay", "");
  statsOverlay.className = "hidden";
  const mobileStatsSwitch = createMockElement("button");
  mobileStatsSwitch.setAttribute("data-mobile-stats-switch", "");

  const lockBtn = createMockElement("button");
  lockBtn.setAttribute("data-lock-btn", "");

  const scrubber = createMockElement("div");
  scrubber.setAttribute("data-scrubber", "");
  scrubber.getBoundingClientRect = () => ({{ left: 0, width: 200, top: 0, bottom: 20, right: 200, height: 20 }});
  const volumeSlider = createMockElement("div");
  volumeSlider.setAttribute("data-volume-slider", "");
  volumeSlider.getBoundingClientRect = () => ({{ left: 0, width: 100, top: 0, bottom: 20, right: 100, height: 20 }});

  const transcriptToggle = createMockElement("button");
  transcriptToggle.id = "transcript-toggle";
  const transcriptPanel = createMockElement("div");
  transcriptPanel.id = "transcript-panel";
  transcriptPanel.className = "hidden";

  for (const el of [
    video,
    gestureLayer,
    captionsBtn,
    captionsMenu,
    settingsBtn,
    settingsMenu,
    contextMenuEl,
    statsOverlay,
    mobileStatsSwitch,
    lockBtn,
    scrubber,
    volumeSlider,
  ]) {{
    root.appendChild(el);
  }}
  doc.body.appendChild(root);
  doc.body.appendChild(transcriptToggle);
  doc.body.appendChild(transcriptPanel);

  const pendingLoads = [];
  const win = new globalThis.EventTarget();
  win.innerWidth = 1280;
  win.innerHeight = 720;
  win.I18n = {{ t: (k) => k }};
  win.location = {{ href: "https://miku.example/video/BV1test", pathname: "/video/BV1test", search: "" }};
  win.localStorage = {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }};
  win.requestAnimationFrame = (cb) => setTimeout(cb, 0);
  win.cancelAnimationFrame = (id) => clearTimeout(id);
  win.helpers = {{
    formatDuration: (s) => `${{Math.floor(s / 60)}}:${{String(Math.floor(s % 60)).padStart(2, "0")}}`,
    createRafScheduler: (fn) => {{
      let scheduled = false;
      const run = () => {{
        if (scheduled) return;
        scheduled = true;
        setTimeout(() => {{
          if (!scheduled) return;
          scheduled = false;
          fn();
        }}, 0);
      }};
      run.cancel = () => {{ scheduled = false; }};
      return run;
    }},
    loadScript: (id) => {{
      const loadNow = () => {{
        if (id === "miku-player-ui-menus") {{
          if (!win.MikuPlayerUIMenus) {{
            vm.runInContext(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"), vmCtx);
          }}
          return win.MikuPlayerUIMenus;
        }}
        if (!win.MikuPlayerUIPanels) {{
          vm.runInContext(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"), vmCtx);
        }}
        return win.MikuPlayerUIPanels;
      }};
      if (!deferScripts) return Promise.resolve(loadNow());
      return new Promise((resolve) => pendingLoads.push(() => resolve(loadNow())));
    }},
  }};

  const sandbox = {{
    window: win,
    document: doc,
    Element: MockEl,
    I18n: win.I18n,
    localStorage: win.localStorage,
    console,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    AbortController: globalThis.AbortController,
    Math,
    Number,
    String,
    Array,
    Object,
    JSON,
    Map,
    Set,
    WeakMap,
    Promise,
    URL,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    requestAnimationFrame: win.requestAnimationFrame,
    cancelAnimationFrame: win.cancelAnimationFrame,
  }};
  sandbox.globalThis = sandbox;
  const vmCtx = vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync({str(PLAYER_UI_JS.parent / "danmaku_settings.js")!r}, "utf8"), vmCtx);
  vm.runInContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), vmCtx);
  const ctrl = win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: false }});

  const flushLoads = async () => {{
    while (pendingLoads.length) pendingLoads.shift()();
    await new Promise((r) => setTimeout(r, 15));
  }};

  return {{
    doc,
    win,
    root,
    video,
    ctrl,
    gestureLayer,
    captionsBtn,
    captionsMenu,
    settingsBtn,
    settingsMenu,
    contextMenuEl,
    statsOverlay,
    mobileStatsSwitch,
    lockBtn,
    scrubber,
    volumeSlider,
    transcriptToggle,
    transcriptPanel,
    flushLoads,
  }};
}}

(async () => {{
  // 1. Escape cancels pending captions open before lazy menus script resolves
  const e1 = buildEnv(true);
  e1.captionsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  const esc = new globalThis.Event("keydown", {{ cancelable: true }});
  esc.key = "Escape";
  e1.doc.dispatchEvent(esc);
  await e1.flushLoads();
  assert.notStrictEqual(e1.captionsBtn.getAttribute("aria-expanded"), "true");
  e1.ctrl.destroy();

  // 2. Switching Captions -> Settings before script resolves opens ONLY Settings
  const e2 = buildEnv(true);
  e2.captionsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  e2.settingsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  await e2.flushLoads();
  assert.strictEqual(e2.settingsBtn.getAttribute("aria-expanded"), "true");
  assert.notStrictEqual(e2.captionsBtn.getAttribute("aria-expanded"), "true");
  e2.ctrl.destroy();

  // 3. Double-clicking Captions toggle before script resolves cancels open
  const e3 = buildEnv(true);
  e3.captionsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  e3.captionsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  await e3.flushLoads();
  assert.notStrictEqual(e3.captionsBtn.getAttribute("aria-expanded"), "true");
  e3.ctrl.destroy();

  // 4. Outside click cancels pending ContextMenu open; destroy cancels pending Stats
  const e4 = buildEnv(true);
  const cm = new globalThis.Event("contextmenu", {{ cancelable: true, bubbles: true }});
  cm.clientX = 50;
  cm.clientY = 50;
  e4.gestureLayer.dispatchEvent(cm);
  const outside = new globalThis.Event("pointerdown", {{ bubbles: true }});
  Object.defineProperty(outside, "target", {{ value: e4.doc.body }});
  e4.doc.dispatchEvent(outside);
  await e4.flushLoads();
  assert.strictEqual(e4.contextMenuEl.hidden, true);
  e4.ctrl.destroy();

  // 5. Slider pointer drag: setPointerCapture throwing NotFoundError does not wedge future drags
  const e5 = buildEnv(false);
  let throwCapture = true;
  e5.scrubber.setPointerCapture = () => {{
    if (throwCapture) throw new Error("NotFoundError");
  }};
  const pdFail = new globalThis.Event("pointerdown", {{ bubbles: true }});
  pdFail.pointerId = 1;
  pdFail.clientX = 100;
  e5.scrubber.dispatchEvent(pdFail);
  assert.strictEqual(e5.scrubber.hasAttribute("data-dragging"), false);

  // Subsequent drag starts and ends via unpaired lostpointercapture without wedging
  throwCapture = false;
  const pd2 = new globalThis.Event("pointerdown", {{ bubbles: true }});
  pd2.pointerId = 2;
  pd2.clientX = 100;
  e5.scrubber.dispatchEvent(pd2);
  assert.strictEqual(e5.scrubber.hasAttribute("data-dragging"), true);
  const lpc = new globalThis.Event("lostpointercapture", {{ bubbles: true }});
  lpc.pointerId = 2;
  e5.scrubber.dispatchEvent(lpc);
  assert.strictEqual(e5.scrubber.hasAttribute("data-dragging"), false);

  // Subsequent drag cancelled by window blur
  const pd3 = new globalThis.Event("pointerdown", {{ bubbles: true }});
  pd3.pointerId = 3;
  pd3.clientX = 150;
  e5.scrubber.dispatchEvent(pd3);
  assert.strictEqual(e5.scrubber.hasAttribute("data-dragging"), true);
  e5.win.dispatchEvent(new globalThis.Event("blur"));
  assert.strictEqual(e5.scrubber.hasAttribute("data-dragging"), false);

  // Volume slider also recovers from setPointerCapture failure and blur
  let volThrow = true;
  e5.volumeSlider.setPointerCapture = () => {{
    if (volThrow) throw new Error("NotFoundError");
  }};
  const vpd1 = new globalThis.Event("pointerdown", {{ bubbles: true }});
  vpd1.pointerId = 10;
  vpd1.clientX = 80;
  e5.volumeSlider.dispatchEvent(vpd1);
  volThrow = false;
  const vpd2 = new globalThis.Event("pointerdown", {{ bubbles: true }});
  vpd2.pointerId = 11;
  vpd2.clientX = 90;
  e5.volumeSlider.dispatchEvent(vpd2);
  assert.ok(Math.abs(e5.video.volume - 0.9) < 0.05);
  e5.win.dispatchEvent(new globalThis.Event("blur"));
  const vpd3 = new globalThis.Event("pointerdown", {{ bubbles: true }});
  vpd3.pointerId = 12;
  vpd3.clientX = 20;
  e5.volumeSlider.dispatchEvent(vpd3);
  assert.ok(Math.abs(e5.video.volume - 0.2) < 0.05);
  e5.ctrl.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_failed_lazy_load_clears_pending_and_rolls_back_shortcuts_for_single_retry(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});

class MockEl extends BaseMockEl {{
  constructor(tag) {{
    super(tag);
    this.hidden = false;
    this.inert = false;
    this.disabled = false;
  }}
  focus() {{ doc.activeElement = this; }}
  contains(node) {{
    if (node === this) return true;
    return this.children.some((c) => c === node || (typeof c.contains === "function" && c.contains(node)));
  }}
  getBoundingClientRect() {{
    return {{ left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 }};
  }}
}}

const root = new MockEl("div");
root.dataset.playerUiMenusSrc = "/static/player_ui_menus.js";
root.dataset.playerUiPanelsSrc = "/static/player_ui_panels.js";

const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl("div");
settingsMenu.classList.add("hidden");
const settingsList = new MockEl("div");
const captionsBtn = new MockEl("button");
const captionsMenu = new MockEl("div");
captionsMenu.classList.add("hidden");
const captionsList = new MockEl("div");
const gestureLayer = new MockEl("div");
const contextMenuEl = new MockEl("div");
const mobileSheet = new MockEl("div");
const mobileStatsSwitch = new MockEl("button");
const statsOverlay = new MockEl("div");
statsOverlay.hidden = true;
statsOverlay.inert = true;
statsOverlay.classList.add("hidden");
const transcriptCard = new MockEl("div");
transcriptCard.id = "transcript-card";
transcriptCard.classList.add("hidden");
const transcriptToggle = new MockEl("button");
transcriptToggle.id = "transcript-toggle";
transcriptCard.appendChild(transcriptToggle);

const qMap = {{
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
  "#captions-btn": captionsBtn,
  "#captions-menu": captionsMenu,
  "#captions-list": captionsList,
  "[data-player-gesture-layer]": gestureLayer,
  "#miku-player-context-menu": contextMenuEl,
  "[data-mobile-sheet]": mobileSheet,
  "[data-mobile-stats-switch]": mobileStatsSwitch,
  "[data-stats-overlay]": statsOverlay,
}};
root.querySelector = (sel) => {{
  if (qMap[sel]) return qMap[sel];
  if (sel === "[data-shortcuts-close]") return new MockEl("button");
  return null;
}};
root.querySelectorAll = () => [];

const doc = new EventTarget();
doc.documentElement = new MockEl("html");
doc.body = new MockEl("body");
doc.activeElement = doc.body;
doc.fullscreenElement = null;
doc.getElementById = (id) => {{
  if (id === "transcript-card") return transcriptCard;
  if (id === "transcript-toggle") return transcriptToggle;
  return null;
}};
doc.querySelector = () => null;
doc.createElement = (tag) => new MockEl(tag);
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};

let shouldFailMenus = true;
let shouldFailPanels = true;
let captionsBuilds = 0;
let contextOpens = 0;
let helpCreates = 0;
let statsOpens = 0;
let transcriptOpens = 0;

const fakeMenusMod = {{
  createDanmakuSettingsController: () => new Proxy({{}}, {{ get: () => () => {{}} }}),
  createCaptionsMenuController: () => ({{
    buildCaptionsMenu: () => {{ captionsBuilds += 1; }},
    buildMobileCaptionsContent: () => {{}},
  }}),
  createContextMenuController: () => ({{
    open: () => {{ contextOpens += 1; }},
    close: () => {{}},
    isOpen: () => false,
  }}),
  createStatsController: () => ({{
    open: () => {{ statsOpens += 1; }},
    close: () => {{}},
    isOpen: () => false,
    destroy: () => {{}},
  }}),
  createHelpDialog: () => {{
    helpCreates += 1;
    const dlg = new MockEl("div");
    dlg.hidden = true;
    dlg.classList.add("hidden");
    return dlg;
  }},
}};

const fakePanelsMod = {{
  createTranscriptController: () => ({{
    init: () => {{}},
    openPanel: () => {{ transcriptOpens += 1; }},
    closePanel: () => {{}},
    toggleDesktop: () => {{ transcriptOpens += 1; }},
    isOpen: () => false,
    destroy: () => {{}},
  }}),
}};

globalThis.window = new EventTarget();
globalThis.window.I18n = {{ t: (k) => k }};
globalThis.window.matchMedia = () => ({{ matches: false }});
globalThis.window.innerWidth = 1280;
globalThis.window.innerHeight = 720;
eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.window.helpers.loadScript = (scriptId, src) => {{
  const target = String(src || scriptId || "");
  if (target.includes("menus")) {{
    if (shouldFailMenus) return Promise.reject(new Error("network down"));
    globalThis.window.MikuPlayerUIMenus = fakeMenusMod;
    return Promise.resolve(fakeMenusMod);
  }}
  if (target.includes("panels")) {{
    if (shouldFailPanels) return Promise.reject(new Error("network down"));
    globalThis.window.MikuPlayerUIPanels = fakePanelsMod;
    return Promise.resolve(fakePanelsMod);
  }}
  return Promise.resolve();
}};
globalThis.I18n = globalThis.window.I18n;
globalThis.helpers = globalThis.window.helpers;

const trackEl = new MockEl("track");
trackEl.srclang = "en";
trackEl.label = "English";
trackEl.track = {{ kind: "subtitles", language: "en", label: "English", mode: "disabled", cues: [] }};

const video = new MockEl("video");
video.duration = 120;
video.currentTime = 0;
video.volume = 1;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};
video.querySelectorAll = (sel) => (sel.includes("track") ? [trackEl] : []);

eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
const ctrl = window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

(async () => {{
  // 1. Settings fails first, then succeeds on the VERY FIRST retry click
  settingsBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.notStrictEqual(settingsBtn.getAttribute("aria-expanded"), "true");

  // 2. Shortcuts fails first (rolls back shortcutsOpen), then succeeds on first retry '?'
  const qEv1 = new Event("keydown");
  qEv1.key = "?";
  qEv1.target = doc.body;
  doc.dispatchEvent(qEv1);
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(helpCreates, 0);

  // 3. Captions, Context Menu, Stats, Transcript fail first
  captionsBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(captionsBuilds, 0);
  const ctxEv1 = new Event("contextmenu");
  ctxEv1.clientX = 100;
  ctxEv1.clientY = 100;
  ctxEv1.target = video;
  gestureLayer.dispatchEvent(ctxEv1);
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(contextOpens, 0);
  mobileStatsSwitch.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(statsOpens, 0);
  transcriptToggle.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(transcriptOpens, 0);

  // Recover network: EVERY control opens on the first single retry
  shouldFailMenus = false;
  shouldFailPanels = false;

  settingsBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(settingsMenu.inert, false, "Settings must open on first retry after failed load");
  assert.strictEqual(settingsBtn.getAttribute("aria-expanded"), "true");

  const qEv2 = new Event("keydown");
  qEv2.key = "?";
  qEv2.target = doc.body;
  doc.dispatchEvent(qEv2);
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(helpCreates, 1, "Shortcuts dialog must open on first retry '?' after failed load");

  captionsBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(captionsBuilds, 1, "Captions must open on first retry after failed load");
  assert.strictEqual(captionsMenu.inert, false);

  const ctxEv2 = new Event("contextmenu");
  ctxEv2.clientX = 100;
  ctxEv2.clientY = 100;
  ctxEv2.target = video;
  gestureLayer.dispatchEvent(ctxEv2);
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(contextOpens, 1, "Context menu must open on first retry after failed load");

  mobileStatsSwitch.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(statsOpens, 1, "Stats must open on first retry after failed load");

  transcriptToggle.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(transcriptOpens, 1, "Transcript must open on first retry after failed load");

  ctrl.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_lazy_settings_submenus_stay_on_main_on_load_failure_and_open_with_back_once_hydrated(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement }} = require({str(DOM_MOCK_PATH)!r});

const playerUiSrc = fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8");
const playerUiMenusSrc = fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8");
const helpersSrc = fs.readFileSync({str(HELPERS_JS)!r}, "utf8");
const dmSettingsSrc = fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8");

function buildHarness(failMode) {{
  const doc = new globalThis.EventTarget();
  doc.body = new MockEl("body");
  doc.activeElement = doc.body;
  doc.createElement = (tag) => {{
    const el = createMockElement(tag);
    el.replaceWith = (next) => {{
      const p = el.parentNode;
      if (!p || !Array.isArray(p.children)) return;
      const idx = p.children.indexOf(el);
      if (idx === -1) return;
      p.children.splice(idx, 1, next);
      el.parentNode = null;
      if (next) next.parentNode = p;
    }};
    return el;
  }};
  doc.createDocumentFragment = () => new MockEl("#fragment");
  doc.getElementById = () => null;

  let shouldFail = Boolean(failMode);
  let loadScriptCalls = 0;
  const pendingLoads = [];
  const win = new globalThis.EventTarget();
  win.document = doc;
  win.innerWidth = 1024;
  win.innerHeight = 768;
  win.matchMedia = () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }});
  win.requestAnimationFrame = (cb) => {{ cb(0); return 1; }};
  win.cancelAnimationFrame = () => {{}};
  win.localStorage = {{ getItem: () => null, setItem() {{}}, removeItem() {{}} }};
  win.I18n = {{ t: (s) => s }};

  const sandbox = {{
    window: win,
    document: doc,
    I18n: win.I18n,
    localStorage: win.localStorage,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    AbortController: globalThis.AbortController,
    URL,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    requestAnimationFrame: win.requestAnimationFrame,
    cancelAnimationFrame: win.cancelAnimationFrame,
    matchMedia: win.matchMedia,
    console,
    Math,
    Number,
    String,
    Boolean,
    Array,
    Object,
    Promise,
    Date,
    Set,
    Map,
  }};
  sandbox.self = sandbox;
  sandbox.globalThis = sandbox;
  vm.runInNewContext(helpersSrc, sandbox);
  vm.runInNewContext(dmSettingsSrc, sandbox);
  sandbox.helpers = win.helpers;
  win.helpers.loadScript = (src) => {{
    loadScriptCalls += 1;
    if (shouldFail) return Promise.reject(new Error("offline load failure: " + src));
    return new Promise((resolve) => pendingLoads.push(resolve));
  }};
  vm.runInNewContext(playerUiSrc, sandbox);

  const root = doc.createElement("div");
  root.className = "miku-player-root";
  root.dataset.playerUiMenusSrc = "/static/player_ui_menus.js";
  root.getBoundingClientRect = () => ({{ top: 0, left: 0, right: 1000, bottom: 560, width: 1000, height: 560 }});

  const controls = doc.createElement("div");
  controls.className = "miku-controls";
  controls.getBoundingClientRect = () => ({{ top: 510, left: 0, right: 1000, bottom: 560, width: 1000, height: 50 }});
  root.appendChild(controls);

  const settingsBtn = doc.createElement("button");
  settingsBtn.id = "quality-btn";
  settingsBtn.getBoundingClientRect = () => ({{ top: 520, left: 940, right: 980, bottom: 556, width: 40, height: 36 }});
  controls.appendChild(settingsBtn);

  const settingsMenu = doc.createElement("div");
  settingsMenu.id = "quality-menu";
  settingsMenu.inert = true;
  settingsMenu.className = "opacity-0 pointer-events-none scale-95";
  const settingsList = doc.createElement("div");
  settingsList.id = "quality-list";
  settingsMenu.appendChild(settingsList);
  root.appendChild(settingsMenu);

  const dmContainer = doc.createElement("div");
  dmContainer.className = "miku-danmaku";
  root.appendChild(dmContainer);
  doc.body.appendChild(root);

  const video = doc.createElement("video");
  video.playbackRate = 1;
  video.volume = 1;
  video.muted = false;
  video.duration = 120;
  video.currentTime = 0;
  video.paused = true;
  video.ended = false;
  video.buffered = {{ length: 0 }};

  win.MikuPlayerUI.mount(root, video, {{ isAudio: false, isLive: false, hasDanmaku: true }});
  win.MikuPlayerUI.setupVodMenu({{
    sources: [{{ quality: 80, new_description: "1080P" }}],
    isDash: false,
    isAudio: false,
  }});

  const collectText = (el) => {{
    let out = String(el.textContent || "");
    if (Array.isArray(el.children)) {{
      for (const ch of el.children) out += " " + collectText(ch);
    }}
    return out;
  }};
  const findRowByText = (needle) =>
    settingsList.querySelectorAll("button").find((b) => collectText(b).toLowerCase().includes(needle.toLowerCase()));
  const getView = (name) => settingsList.querySelector(`[data-menu-view="${{name}}"]`);
  const resolveMenus = async () => {{
    vm.runInNewContext(playerUiMenusSrc, sandbox);
    while (pendingLoads.length) pendingLoads.shift()();
    await new Promise((r) => setTimeout(r, 15));
  }};

  return {{
    ctrl: win.MikuPlayerUI,
    settingsBtn,
    settingsList,
    findRowByText,
    getView,
    resolveMenus,
    getLoadScriptCalls() {{ return loadScriptCalls; }},
    setFail(v) {{ shouldFail = v; }},
  }};
}}

(async () => {{
  const h = buildHarness(true);
  h.settingsBtn.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));

  for (const [label, viewName] of [
    ["Sleep timer", "sleep"],
    ["Danmaku settings", "danmaku-settings"],
    ["Playback speed", "speed"],
  ]) {{
    const row = h.findRowByText(label);
    assert.ok(row, "Expected row " + label);
    row.dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
    await new Promise((r) => setTimeout(r, 15));
    assert.strictEqual(h.getView("main").hidden, false, label + " failure must keep main view visible");
    assert.strictEqual(h.getView(viewName).hidden, true, label + " failure must keep " + viewName + " hidden");
  }}

  h.setFail(false);
  const callsBeforeDanmaku = h.getLoadScriptCalls();
  h.findRowByText("Danmaku settings").dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  assert.strictEqual(h.getLoadScriptCalls(), callsBeforeDanmaku + 1, "Danmaku click must trigger a single lazy load");
  assert.strictEqual(h.getView("main").hidden, false, "Danmaku must stay on main while script is pending");
  assert.strictEqual(h.getView("danmaku-settings").hidden, true, "Danmaku must stay hidden while script is pending");
  await h.resolveMenus();
  assert.strictEqual(h.getView("danmaku-settings").hidden, false, "Danmaku must open after hydration");
  assert.ok(h.getView("danmaku-settings").querySelector("[data-menu-back]"), "Hydrated Danmaku must have Back button");
  assert.strictEqual(h.getView("danmaku-settings").dataset.lazySubView, undefined);

  h.getView("danmaku-settings").querySelector("[data-menu-back]").dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  assert.strictEqual(h.getView("main").hidden, false);

  h.findRowByText("Playback speed").dispatchEvent(new globalThis.Event("click", {{ bubbles: true }}));
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(h.getView("speed").hidden, false, "Playback speed must open after hydration");
  assert.ok(h.getView("speed").querySelector("[data-menu-back]"), "Hydrated Playback speed must have Back button");
  assert.ok(h.getView("speed").querySelector("[data-speed-slider]"), "Hydrated Playback speed must have slider");

  h.ctrl.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
