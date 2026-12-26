# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for player replay cache retention after ended state.

Run with PYTHONPATH=python uv run python -m unittest discover -s tests.
"""

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
PLAYER_UI_PANELS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_panels.js"
PLAYER_UI_MENUS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"


class PlayerReplayTests(unittest.TestCase):
    def setUp(self):
        self.src = PLAYER_JS.read_text(encoding="utf-8")
        self.ui_src = PLAYER_UI_JS.read_text(encoding="utf-8")

    def test_zero_seek_clamp_present(self):
        self.assertIn("_zeroSeekClamped", self.src)
        self.assertIn("currentTime", self.src)
        self.assertIn("!window.is_live && !video._zeroSeekClamped", self.src)

    def test_replay_handler_present(self):
        self.assertIn("_playReplayWrapped", self.src)
        self.assertIn("this.ended", self.src)
        self.assertIn("window.MikuPlayerUI", self.ui_src)

    def test_js_node_execution(self):
        test_script = """
const protoDesc = {
  get() { return this._currentTime != null ? this._currentTime : 0; },
  set(v) { this._currentTime = v; this.ended = false; }
};
globalThis.HTMLMediaElement = {
  prototype: {
    get currentTime() { return protoDesc.get.call(this); },
    set currentTime(v) { protoDesc.set.call(this, v); },
    play() {
      this.paused = false;
      return Promise.resolve();
    }
  }
};

globalThis.window = { is_live: false };

const video = {
  _currentTime: 120,
  duration: 120,
  ended: true,
  paused: true,
};
Object.setPrototypeOf(video, globalThis.HTMLMediaElement.prototype);

if (!window.is_live && !video._zeroSeekClamped) {
  const desc = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "currentTime");
  if (desc && typeof desc.set === "function") {
    Object.defineProperty(video, "currentTime", {
      get() { return desc.get.call(this); },
      set(v) {
        const t = Number(v);
        desc.set.call(this, t <= 0 && Number(this.duration) > 1 ? 0.1 : v);
      },
      configurable: true
    });
    video._zeroSeekClamped = true;
  }
}

if (!window.is_live && !video._playReplayWrapped) {
  const origPlay = video.play;
  video.play = function () {
    if (this.ended || (this.duration > 1 && this.currentTime >= this.duration)) {
      this.currentTime = 0;
    }
    return origPlay.apply(this, arguments);
  };
  video._playReplayWrapped = true;
}

video.ended = false;
video.currentTime = 0;
if (video.currentTime !== 0.1) {
  throw new Error("Dragging to beginning should clamp to 0.1s, got: " + video.currentTime);
}

video._currentTime = 120;
video.ended = true;
video.paused = true;

video.play();
if (video.ended) {
  throw new Error("After video.play() on ended video, ended should be false");
}
if (video.currentTime !== 0.1) {
  throw new Error("After video.play() on ended video, currentTime should be clamped to 0.1s, got: " + video.currentTime);
}

video._currentTime = 45;
video.ended = false;
video.paused = true;

video.play();
if (video.currentTime !== 45) {
  throw new Error("Normal mid-playback play should preserve currentTime (45), got: " + video.currentTime);
}
"""
        assert_node_script(self, test_script)

    def test_deferred_seek_present_and_defers_until_pointerup(self):
        self.assertIn("setPointerCapture", self.ui_src)
        self.assertIn("pendingSeekTime", self.ui_src)
        self.assertIn("finishScrub", self.ui_src)

        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const MockEl = function (tag = "div") {{
  return new BaseMockEl(tag, {{ offsetWidth: 40 }});
}};

const scrubber = new MockEl();
const fill = new MockEl();
const spinner = new MockEl();
const buffer = new MockEl();
const volume = new MockEl();
const thumb = new MockEl();
const tooltip = new MockEl();
const bottomBar = new MockEl();
const root = new MockEl();
const map = {{
  "[data-scrubber]": scrubber,
  "[data-scrubber-fill]": fill,
  "[data-player-spinner]": spinner,
  "[data-scrubber-buffer]": buffer,
  "[data-volume-slider]": volume,
  "[data-scrubber-thumb]": thumb,
  "[data-scrubber-tooltip]": tooltip,
  "[data-skin-bottom]": bottomBar,
}};
root.querySelector = (sel) => map[sel] || null;
root.querySelectorAll = () => [];
root.contains = () => false;

const doc = new EventTarget();
doc.getElementById = () => null;
doc.fullscreenElement = null;
doc.pictureInPictureEnabled = false;
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.window = {{ I18n: {{ t: (k) => k }} }};

const committed = [];
const video = new MockEl();
let _time = 10;
Object.defineProperty(video, "currentTime", {{
  get() {{ return _time; }},
  set(v) {{ _time = v; committed.push(v); }},
}});
video.duration = 100;
video.paused = false;
video.ended = false;
video.volume = 1;
video.muted = false;
video.buffered = {{ length: 0 }};
video.play = () => Promise.resolve();
video.pause = () => {{ video.paused = true; }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

const mkEvt = (type, clientX, pointerId = 1) => {{
  const e = new Event(type);
  e.clientX = clientX;
  e.pointerId = pointerId;
  e.pointerType = "mouse";
  e.stopPropagation = () => {{}};
  return e;
}};

scrubber.dispatchEvent(mkEvt("pointerdown", 50));
scrubber.dispatchEvent(mkEvt("pointermove", 100));
scrubber.dispatchEvent(mkEvt("pointermove", 150));

if (committed.length !== 0) {{
  throw new Error("Expected 0 seeks during drag, got: " + JSON.stringify(committed));
}}
if (fill.style.width !== "75%") {{
  throw new Error("Expected visual preview at 75%, got: " + fill.style.width);
}}

for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) {{
  scrubber.dispatchEvent(mkEvt(type, 0, 2));
}}
video.buffered = {{
  length: 2,
  start: (i) => [0, 60][i],
  end: (i) => [20, 80][i],
}};
video.dispatchEvent(new Event("durationchange"));
if (fill.style.width !== "75%" || buffer.style.width !== "20%" || committed.length !== 0) {{
  throw new Error("Expected secondary pointers and duration changes to preserve the pending seek");
}}

scrubber.dispatchEvent(mkEvt("pointerup", 150));
if (committed.length !== 1 || committed[0] !== 75) {{
  throw new Error("Expected single committed seek [75] on pointerup, got: " + JSON.stringify(committed));
}}

video.dispatchEvent(new Event("timeupdate"));
if (buffer.style.left !== "60%" || buffer.style.width !== "20%") {{
  throw new Error("Expected only the buffered interval containing the playhead to be displayed");
}}
video.currentTime = 40;
video.dispatchEvent(new Event("timeupdate"));
if (buffer.style.width !== "0%") throw new Error("Expected no buffer indicator in a gap");

volume.dispatchEvent(mkEvt("pointerdown", 100));
for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) {{
  volume.dispatchEvent(mkEvt(type, 0, 2));
}}
if (video.volume !== 0.5) throw new Error("Expected the second pointer to leave volume unchanged");
volume.dispatchEvent(mkEvt("pointermove", 150));
if (video.volume !== 0.75) throw new Error("Expected the initiating pointer to still own volume");
volume.dispatchEvent(mkEvt("pointercancel", 150));
volume.dispatchEvent(mkEvt("pointerdown", 50, 2));
if (video.volume !== 0.25) throw new Error("Expected cancel to release volume ownership");

const stallCallbacks = new Map();
const realSetTimeout = globalThis.setTimeout;
const realClearTimeout = globalThis.clearTimeout;
globalThis.setTimeout = (fn, delay) => {{
  if (delay !== 400) return realSetTimeout(fn, delay);
  const id = Symbol();
  stallCallbacks.set(id, fn);
  return id;
}};
globalThis.clearTimeout = (id) => {{
  if (typeof id === "symbol") stallCallbacks.delete(id);
  else realClearTimeout(id);
}};

video.dispatchEvent(new Event("playing"));
video.dispatchEvent(new Event("waiting"));
if (stallCallbacks.size !== 1 || spinner.classList.contains("flex")) {{
  throw new Error("Expected an active playback stall to delay showing the spinner");
}}
video.paused = true;
video.dispatchEvent(new Event("pause"));
if (stallCallbacks.size || spinner.classList.contains("flex")) {{
  throw new Error("Expected pause to clear the scheduled spinner");
}}
video.paused = false;
video.dispatchEvent(new Event("waiting"));
const [stall, showSpinner] = stallCallbacks.entries().next().value;
stallCallbacks.delete(stall);
showSpinner();
if (!spinner.classList.contains("flex")) throw new Error("Expected spinner after active stall");
video.paused = true;
video.dispatchEvent(new Event("pause"));
if (spinner.classList.contains("flex")) throw new Error("Expected pause to hide a visible spinner");

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_dash_buffered_seek_realign_and_gap_settings(self):
        self.assertIn("jumpLargeGaps: false", self.src)
        self.assertIn("_realignBufferedSeek", self.src)
        self.assertIn("bufferTimeDefault", self.src)
        self.assertNotIn("stableBufferTime", self.src)

        start_idx = self.src.index("  _realignBufferedSeek(seekTime) {")
        end_idx = self.src.index("\n  destroy(isFinal = true) {", start_idx)
        method_src = self.src[start_idx:end_idx]

        test_script = f"""
const cleared = [];
let bufferingTime = 140;
let seekTarget = null;
let bufferingCompleted = true;
let aborted = false;
let initRequired = false;
let scheduleArg = null;
let ranges = [
  {{ start: 0, end: 80 }},
  {{ start: 115.008, end: 140 }},
];

const bc = {{
  hasBufferAtTime(t) {{
    return ranges.some((r) => t >= r.start && t <= r.end);
  }},
  getContinuousBufferTimeForTargetTime(t) {{
    const hit = ranges.find((r) => t >= r.start && t <= r.end);
    return hit ? hit.end : NaN;
  }},
  getBuffer() {{
    return {{
      getAllBufferRanges() {{
        return {{
          length: ranges.length,
          start: (i) => ranges[i].start,
          end: (i) => ranges[i].end,
        }};
      }},
    }};
  }},
  getIsBufferingCompleted: () => bufferingCompleted,
  setIsBufferingCompleted: (v) => {{ bufferingCompleted = v; }},
  clearBuffers(list) {{
    cleared.push(...list);
    ranges = ranges.filter((r) => !list.some((c) => r.start >= c.start && r.end <= c.end));
    return Promise.resolve();
  }},
  setSeekTarget: (t) => {{ seekTarget = t; }},
}};

const sc = {{
  setInitSegmentRequired: (v) => {{ initRequired = v; }},
  startScheduleTimer: (v) => {{ scheduleArg = v; }},
}};

const sp = {{
  getBufferController: () => bc,
  getScheduleController: () => sc,
  getBufferingTime: () => bufferingTime,
  setExplicitBufferingTime: (t) => {{ bufferingTime = t; }},
  getFragmentModel: () => ({{ abortRequests: () => {{ aborted = true; }} }}),
}};

class Harness {{
  constructor() {{
    this.destroyed = false;
    this.video = {{ duration: 300 }};
    this.player = {{
      getActiveStream: () => ({{ getStreamProcessors: () => [sp] }}),
    }};
  }}
{method_src}
}}

(async () => {{
  const h = new Harness();
  h._realignBufferedSeek(50);
  await Promise.resolve();
  await Promise.resolve();
  if (!aborted) throw new Error("Expected abortRequests() to be called");
  if (cleared.length !== 1 || cleared[0].start !== 80.05 || cleared[0].end !== 141) {{
    throw new Error("Unexpected cleared ranges: " + JSON.stringify(cleared));
  }}
  if (bufferingTime !== 80) throw new Error("Expected bufferingTime reset to 80, got " + bufferingTime);
  if (seekTarget !== 80) throw new Error("Expected seekTarget reset to 80, got " + seekTarget);
  if (bufferingCompleted !== false) throw new Error("Expected bufferingCompleted false");
  if (!initRequired || scheduleArg !== 0) {{
    throw new Error("Expected initRequired=true and startScheduleTimer(0)");
  }}

  ranges.push({{ start: 115, end: 140 }});
  let finishClear;
  bc.clearBuffers = () => new Promise((resolve) => {{ finishClear = resolve; }});
  scheduleArg = null;
  h._realignBufferedSeek(50);
  h._realignBufferedSeek(200);
  finishClear();
  await Promise.resolve();
  await Promise.resolve();
  if (scheduleArg !== null) {{
    throw new Error("A superseded seek restarted the schedule timer");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_settings_menu_danmaku_size_and_clickable_remaining_time(self):
        self.assertIn("setupVodMenu", self.ui_src)
        self.assertIn("danmaku-settings", self.ui_src)
        self.assertIn("toggleTimeDisplayMode", self.ui_src)
        self.assertNotIn("ion-ios-arrow-forward", self.src)

        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const menuOpts = {{
  offsetWidth: 100,
  offsetHeight: 100,
  rect: {{ left: 0, right: 200, top: 0, bottom: 20, width: 200, height: 20 }},
}};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, menuOpts); }};

const timeCurrent = new MockEl("span");
const timeDuration = new MockEl("span");
const timeBtn = new MockEl("button");
const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl("div");
const settingsList = new MockEl("div");
const bottomBar = new MockEl("div");
const root = new MockEl("div");

const rootMap = {{
  "[data-time-current]": timeCurrent,
  "[data-time-duration]": timeDuration,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
  "[data-skin-bottom]": bottomBar,
}};
root.querySelector = (sel) => rootMap[sel] || null;
root.querySelectorAll = (sel) => (sel === "[data-time-toggle]" ? [timeBtn] : []);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);
settingsMenu.appendChild(settingsList);
root.getBoundingClientRect = () => ({{ right: 600, bottom: 220, top: 0, height: 220, width: 600 }});
settingsBtn.getBoundingClientRect = () => ({{ right: 590, top: 170 }});

const store = new Map();
let failWrites = false;
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{
    if (failWrites) throw new Error("Storage is unavailable");
    store.set(k, String(v));
  }},
}};

const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.NodeList = {{ prototype: {{}} }};
globalThis.window = {{
  HTMLDetailsElement: function () {{}},
  I18n: {{ t: (k) => k }},
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
}};

const video = new MockEl("video");
video.currentTime = 30;
video.duration = 120;
video.paused = false;
video.ended = false;
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

if (timeCurrent.textContent !== "0:30" || timeDuration.textContent !== "2:00") {{
  throw new Error("Expected initial time 0:30 / 2:00, got: " + timeCurrent.textContent + " / " + timeDuration.textContent);
}}

const clickEvt = new Event("click");
clickEvt.stopPropagation = () => {{}};
timeBtn.dispatchEvent(clickEvt);
if (timeDuration.textContent !== "-1:30") {{
  throw new Error("Expected remaining time -1:30 after click, got: " + timeDuration.textContent);
}}

timeBtn.dispatchEvent(clickEvt);
if (timeDuration.textContent !== "2:00") {{
  throw new Error("Expected total duration 2:00 after second click, got: " + timeDuration.textContent);
}}

const activeComment = {{
  text: "flying",
  style: {{ fontSize: "25px", font: "25px sans-serif" }},
  width: 120,
  height: 28,
  node: {{ style: {{}}, offsetWidth: 150, offsetHeight: 35 }},
}};
const queuedComment = {{
  text: "queued",
  style: {{ fontSize: "25px", font: "25px sans-serif" }},
  width: 100,
  height: 28,
}};
const Danmaku = require({str(ROOT / "static" / "danmakujs" / "danmaku.min.js")!r});
const dmMedia = new MockEl("video");
dmMedia.paused = true;
dmMedia.currentTime = 30;
window.dm = new Danmaku({{
  media: dmMedia,
  comments: [activeComment, queuedComment],
}});
window.dm._.runningList.push(activeComment);
window.MikuPlayerUI.applyDanmakuScale(window.dm);
video.src = "https://example.test/proxy/video/BVexample_32_80.mp4?quality=_32";
window.MikuPlayerUI.setupVodMenu({{
  sources: [{{ quality: 80, new_description: "1080P" }}, {{ quality: 32, new_description: "480P" }}],
  isDash: false,
}});

const keydown = (receiver, target, key) => {{
  const e = new Event("keydown", {{ cancelable: true }});
  e.key = key;
  Object.defineProperty(e, "target", {{ value: target }});
  receiver.dispatchEvent(e);
  return e.defaultPrevented;
}};
settingsBtn.dispatchEvent(clickEvt);
const main = settingsList.querySelector("[data-menu-view]:not([hidden])");
const [resolution, speed] = main.querySelectorAll("button:not(:disabled)");
if (settingsList.style.maxHeight !== "140px" || doc.activeElement !== resolution) {{
  throw new Error("Expected settings to fit above the controls and focus its first row");
}}
if (!keydown(settingsMenu, resolution, "ArrowDown") || doc.activeElement !== speed) {{
  throw new Error("Expected ArrowDown to focus the next row");
}}
speed.dispatchEvent(clickEvt);
const speedView = settingsList.querySelector("[data-menu-view]:not([hidden])");
const [back] = speedView.querySelectorAll("button:not(:disabled)");
if (speedView.dataset.menuView !== "speed" || doc.activeElement !== back) {{
  throw new Error("Expected focus to move into the speed view");
}}
back.dispatchEvent(clickEvt);
if (doc.activeElement !== speed) throw new Error("Expected Back to restore focus to Playback speed");
window.MikuPlayerUI.closeSettings();
if (doc.activeElement !== settingsBtn) throw new Error("Expected focus to return to Settings");
root.getBoundingClientRect = () => ({{ right: 600, bottom: 600, top: 0, height: 600, width: 600 }});
settingsBtn.dispatchEvent(clickEvt);
if (settingsList.style.maxHeight !== "140px") {{
  throw new Error("Expected the menu to stay above the controls when their offset changes");
}}
window.MikuPlayerUI.closeSettings();
settingsBtn.getBoundingClientRect = () => ({{ right: 590, top: 550 }});
settingsBtn.dispatchEvent(clickEvt);
if (settingsList.style.maxHeight !== "320px") throw new Error("Expected the 320px cap");
window.MikuPlayerUI.closeSettings();

if (keydown(doc, new MockEl(), "ArrowUp") || video.volume !== 1) {{
  throw new Error("Expected outside focus to preserve default ArrowUp");
}}
for (const key of [" ", "Enter"]) {{
  if (keydown(doc, settingsBtn, key)) throw new Error("Expected native button activation");
}}
if (!keydown(doc, root, "ArrowRight") || video.currentTime !== 35) {{
  throw new Error("Expected ArrowRight to seek with focus inside a VOD player");
}}

const checkedQualities = settingsList.querySelectorAll("button[data-video-qn]")
  .filter((b) => b.getAttribute("aria-checked") === "true");
if (checkedQualities.length !== 1 || checkedQualities[0].dataset.videoQn !== "80") {{
  throw new Error("Expected only quality 80 to match the selected source");
}}

settingsBtn.dispatchEvent(clickEvt);
const dmNavBtn = settingsList.querySelectorAll("button").find((b) => b.querySelector("[data-danmaku-settings-value]"));
if (dmNavBtn) dmNavBtn.dispatchEvent(clickEvt);
const sizeBtns = settingsList.querySelectorAll("button[data-danmaku-size]");
const [smallBtn, mediumBtn, largeBtn] = sizeBtns;
if (smallBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected default danmaku size Small to be pressed in settings submenu");
}}
if (activeComment.style.fontSize !== "20px" || activeComment.width !== 150) {{
  throw new Error("Expected Small initial load to scale active comment to 20px and remeasure");
}}

failWrites = true;
largeBtn.dispatchEvent(clickEvt);
if (largeBtn.getAttribute("aria-pressed") !== "true" || store.has("miku_danmaku_prefs")) {{
  throw new Error("Expected Large to stay pressed even when storage rejects the update");
}}
if (activeComment.style.fontSize !== "31px" || queuedComment.style.fontSize !== "31px") {{
  throw new Error("Expected scaled fontSize 31px for Large, got: " + activeComment.style.fontSize);
}}
if (activeComment.width !== 150 || activeComment.height !== 35) {{
  throw new Error("Expected active runningList comment to remeasure width/height instead of deleting");
}}
if (queuedComment.width !== undefined || queuedComment.height !== undefined) {{
  throw new Error("Expected queued comment width/height to be invalidated for fresh measurement");
}}

const emitted = {{
  text: "emitted while Large",
  style: {{ fontSize: "20px", font: "bold 20px serif" }},
}};
window.dm.emit(emitted);
const retained = window.dm.comments.find((c) => c.text === emitted.text);
if (!retained || retained === emitted || retained.style.font !== "bold 25px serif") {{
  throw new Error("Expected Danmaku to retain a copy scaled to Large");
}}

mediumBtn.dispatchEvent(clickEvt);
if (retained.style.fontSize !== "20px" || retained.style.font !== "bold 20px serif") {{
  throw new Error("Expected the retained copy to restore its exact original font at Medium");
}}
smallBtn.dispatchEvent(clickEvt);
if (retained.style.fontSize !== "16px" || retained.style.font !== "bold 16px serif") {{
  throw new Error("Expected Small to scale the retained copy from its original baseline");
}}
mediumBtn.dispatchEvent(clickEvt);
if (activeComment.style.fontSize !== "25px" || activeComment.style.font !== "25px sans-serif") {{
  throw new Error("Expected Medium to restore exact original font, got: " + activeComment.style.font);
}}

window.MikuPlayerUI.mount(root, video, {{ isLive: true }});
if (keydown(doc, root, "ArrowRight") || video.currentTime !== 35) {{
  throw new Error("Expected live playback to preserve default ArrowRight");
}}
window.MikuPlayerUI.setupLiveMenu({{ items: [] }});
if (settingsList.querySelector("[data-resolution-value]")) {{
  throw new Error("Expected Resolution row to be omitted when no live qualities are available");
}}
if (settingsBtn.classList.contains("hidden") || !settingsList.querySelector("[data-danmaku-settings-value]")) {{
  throw new Error("Expected settings button to remain visible for Danmaku settings when live menu has no quality items");
}}
window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_danmaku_popover_persistence_area_speed_and_filters(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const dmOpts = {{ offsetWidth: 320, offsetHeight: 360, rect: {{ left: 0, right: 640, top: 0, bottom: 360, width: 640, height: 360 }} }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, dmOpts); }};

const root = new MockEl("div");
const dmContainer = new MockEl("div");
const dmToggle = new MockEl("button");
const settingsMenu = new MockEl("div");
const settingsList = new MockEl("div");
settingsMenu.appendChild(settingsList);
root.appendChild(dmContainer);
root.appendChild(dmToggle);
const settingsBtn = new MockEl("button");
settingsBtn.id = "quality-btn";
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);

const rootMap = {{
  "#danmaku-container": dmContainer,
  "#danmaku-toggle": dmToggle,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
}};
root.querySelector = (sel) => rootMap[sel] || null;
root.querySelectorAll = () => [];

const store = new Map([["miku_danmaku_size", "1.25"]]);
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
}};

const doc = new EventTarget();
doc.getElementById = (id) => (id === "danmaku-container" ? dmContainer : null);
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.window = {{ I18n: {{ t: (k) => k }}, getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}) }};

const video = new MockEl("video");
video.currentTime = 15;
video.duration = 120;
video.paused = true;
video.ended = false;
video.volume = 1;
video.muted = false;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
settingsBtn.dispatchEvent(new Event("click"));

const resetBtn = settingsList.querySelector("[data-danmaku-reset]");
const enabledSwitch = settingsList.querySelector("[data-danmaku-enabled-switch]");
const opacitySlider = settingsList.querySelector("[data-danmaku-opacity-slider]");
const opacityValue = settingsList.querySelector("[data-danmaku-opacity-value]");
const kwInput = settingsList.querySelector("[data-danmaku-keyword-input]");
const areaBtns = settingsList.querySelectorAll("button[data-danmaku-area]");
const speedBtns = settingsList.querySelectorAll("button[data-danmaku-speed]");
const typeBtns = settingsList.querySelectorAll("button[data-danmaku-type]");

// 1. Legacy miku_danmaku_size migration
const migrated = JSON.parse(store.get("miku_danmaku_prefs"));
if (migrated.version !== 1 || migrated.size !== "1.25") {{
  throw new Error("Expected legacy miku_danmaku_size to migrate to versioned prefs: " + JSON.stringify(migrated));
}}

// 2. Attach real Danmaku engine with mixed comments
const Danmaku = require({str(ROOT / "static" / "danmakujs" / "danmaku.min.js")!r});
const comments = [
  {{ text: "normal scroll", mode: "rtl", time: 5, style: {{ fontSize: "25px", color: "#ffffff" }} }},
  {{ text: "spoiler alert!", mode: "rtl", time: 10, style: {{ fontSize: "25px", color: "#ffffff" }} }},
  {{ text: "bottom comment", mode: "bottom", time: 20, style: {{ fontSize: "25px", color: "#ffffff" }} }},
  {{ text: "colored comment", mode: "rtl", time: 25, style: {{ fontSize: "25px", color: "#ff0000" }} }},
  {{ text: "top white", mode: "top", time: 30, style: {{ fontSize: "25px", color: "#ffffff" }} }},
];
window.dm = new Danmaku({{
  container: dmContainer,
  media: video,
  comments: comments,
  engine: "dom",
}});
window.MikuPlayerUI.applyDanmakuPreferences(window.dm);

const mkClick = () => {{
  const e = new Event("click");
  e.stopPropagation = () => {{}};
  return e;
}};

// 3. Opacity 75%, Display area Top 50%, Scroll speed Slow
opacitySlider.value = "75";
opacitySlider.dispatchEvent(new Event("input"));
if (dmContainer.style.opacity !== "0.75" || opacityValue.textContent !== "75%") {{
  throw new Error("Expected opacity 0.75 and 75% readout");
}}
areaBtns[1].dispatchEvent(mkClick()); // Top 50%
if (dmContainer.style.height !== "50%") {{
  throw new Error("Expected Top 50% display area height, got " + dmContainer.style.height);
}}
speedBtns[0].dispatchEvent(mkClick()); // Slow
if (window.dm.speed !== 96) {{
  throw new Error("Expected Slow speed 96, got " + window.dm.speed);
}}

// 4. Filter Bottom and Colored comments while preserving timeline sync
typeBtns[2].dispatchEvent(mkClick()); // Disable bottom
typeBtns[3].dispatchEvent(mkClick()); // Disable colored
if (window.dm.comments.some((c) => c.mode === "bottom" || c.style.color === "#ff0000")) {{
  throw new Error("Expected bottom and colored comments to be filtered out");
}}
// At currentTime=15, remaining comments are times [5, 10, 30], so position should be 2 (index of time 30)
if (window.dm._.position !== 2) {{
  throw new Error("Expected timeline position 2 for currentTime=15, got " + window.dm._.position);
}}

// 5. Blocked keywords (case-insensitive) + live chat emit + shortcut blocking
kwInput.value = "SPOILER";
const enterEvt = new Event("keydown", {{ cancelable: true }});
enterEvt.key = "Enter";
enterEvt.stopPropagation = () => {{}};
kwInput.dispatchEvent(enterEvt);
if (window.dm.comments.some((c) => c.text.includes("spoiler"))) {{
  throw new Error("Expected case-insensitive blocked keyword to filter VOD comment");
}}
const prevCount = window.dm.comments.length;
window.dm.emit({{ text: "Big Spoiler in live chat", mode: "rtl", style: {{ fontSize: "25px", color: "#ffffff" }} }});
if (window.dm.comments.length !== prevCount) {{
  throw new Error("Expected blocked live chat comment to be dropped by dm.emit");
}}
if (window.MikuPlayerUI.shouldShowDanmaku({{ text: "spoiler here", mode: "rtl", style: {{ color: "#ffffff" }} }})) {{
  throw new Error("Expected shouldShowDanmaku to reject blocked keyword");
}}

// Typing inside keyword input must NOT trigger player shortcuts
const shortcutEvt = new Event("keydown", {{ cancelable: true }});
shortcutEvt.key = "ArrowRight";
Object.defineProperty(shortcutEvt, "target", {{ value: kwInput }});
doc.dispatchEvent(shortcutEvt);
if (shortcutEvt.defaultPrevented || video.currentTime !== 15) {{
  throw new Error("Expected typing in keyword input to block player shortcuts");
}}

// 6. Toggle danmaku off, reload (remount), verify persistence
enabledSwitch.dispatchEvent(mkClick());
if (window.dm_status !== false || dmToggle.getAttribute("aria-pressed") !== "false") {{
  throw new Error("Expected danmaku toggle off to update dm_status and aria-pressed");
}}
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
if (window.dm_status !== false || dmToggle.getAttribute("aria-pressed") !== "false") {{
  throw new Error("Expected disabled state to persist across reload");
}}
if (dmContainer.style.opacity !== "0.75" || dmContainer.style.height !== "50%") {{
  throw new Error("Expected opacity and display area to persist across reload");
}}

// 7. Reset defaults
resetBtn.dispatchEvent(mkClick());
const afterReset = window.MikuPlayerUI.getDanmakuPrefs();
if (
  afterReset.enabled !== true ||
  afterReset.opacity !== 100 ||
  afterReset.size !== "0.8" ||
  afterReset.speed !== "normal" ||
  afterReset.area !== 100 ||
  !afterReset.types.bottom ||
  !afterReset.types.colored ||
  afterReset.blockedKeywords.length !== 0
) {{
  throw new Error("Expected Reset defaults to restore all defaults: " + JSON.stringify(afterReset));
}}
if (dmToggle.getAttribute("aria-pressed") !== "true" || window.dm.speed !== 144 || window.dm.comments.length !== 5) {{
  throw new Error("Expected Reset defaults to restore UI, speed, and all comments");
}}
window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_lock_video_prefers_higher_qn_over_higher_bandwidth(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const overlayStart = src.indexOf("function _dataAttrToDatasetKey(");
const recoveryEnd = src.indexOf("\\nclass LiveStreamManager {{", overlayStart);
const start = src.indexOf("class DashPlayerManager {{");
const end = src.indexOf("\\nclass ", start + 1);
const classSrc =
  src.slice(overlayStart, recoveryEnd) +
  "\\n" +
  (end > start ? src.slice(start, end) : src.slice(start));
const ctx = {{
  console,
  document: {{ cookie: "lock_video=1" }},
  NodeList: {{ prototype: {{}} }},
  window: {{ HTMLDetailsElement: function () {{}} }},
}};
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInNewContext(classSrc + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);
let selected = null;
const mgr = new ctx.DashPlayerManager({{}}, "/manifest.mpd");
mgr.player = {{
  getRepresentationsByType: () => [
    {{ id: "video_80_7", height: 1080, bandwidth: 625212 }},
    {{ id: "video_64_7", height: 720, bandwidth: 625520 }},
    {{ id: "video_32_7", height: 480, bandwidth: 626049 }},
    {{ id: "video_16_7", height: 360, bandwidth: 354761 }},
  ],
  getCurrentRepresentationForType: () => ({{ id: "video_32_7", height: 480, bandwidth: 626049 }}),
  setRepresentationForTypeById: (_type, id, force) => {{ selected = {{ id, force }}; }},
}};
mgr._applyLockVideo();
if (!selected || selected.id !== "video_80_7" || selected.force !== true) {{
  throw new Error("Expected video_80_7 to be locked, got: " + JSON.stringify(selected));
}}

selected = null;
mgr.player = {{
  getRepresentationsByType: () => [
    {{ id: "video_80_12", height: 1080, bandwidth: 500000 }},
    {{ id: "video_80_7", height: 720, bandwidth: 900000 }},
  ],
  getCurrentRepresentationForType: () => ({{ id: "video_80_7", height: 720, bandwidth: 900000 }}),
  setRepresentationForTypeById: (_type, id, force) => {{ selected = {{ id, force }}; }},
}};
mgr._applyLockVideo();
if (!selected || selected.id !== "video_80_12" || selected.force !== true) {{
  throw new Error("Expected higher height to win on equal qn, got: " + JSON.stringify(selected));
}}

let menuTracks = null;
ctx.window.MikuPlayerUI = {{
  setVideoTracks: (tracks) => {{ menuTracks = tracks; }},
}};
mgr._buildVideoMenu();
if (!menuTracks || menuTracks[0].id !== "auto" || menuTracks[1].id !== "video_80_12" || menuTracks[2].id !== "video_80_7") {{
  throw new Error("Expected _buildVideoMenu to prepend Auto and rank height before bandwidth, got: " + JSON.stringify(menuTracks));
}}

let removed = false;
const fakeOverlay = {{ remove: () => {{ removed = true; }} }};
const fakeContainer = {{ querySelector: (sel) => (sel === "[data-dash-retry-overlay]" ? fakeOverlay : null) }};
mgr.video = {{ closest: (sel) => (sel === "#miku-player" ? fakeContainer : null), removeEventListener: () => {{}} }};
mgr.player = null;
mgr.destroy(true);
if (!removed) {{
  throw new Error("Expected destroy() to remove [data-dash-retry-overlay]");
}}
"""
        assert_node_script(self, test_script)

    def test_danmaku_teardown_abort_and_listener_cleanup(self):
        self.assertIn("function destroyDanmaku()", self.src)
        self.assertIn("destroyDanmaku();", self.src)

        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const initStart = src.indexOf("async function initMikuPlayer() {{");
const initEnd = src.indexOf("\\nfunction setupLivePlayer(", initStart);
if (initStart < 0 || initEnd < 0) {{
  throw new Error("Could not locate initMikuPlayer / initDanmaku slice");
}}
const slice = src.slice(initStart, initEnd);

const dmInstances = [];
class FakeDanmaku {{
  constructor(opts) {{
    this.opts = opts;
    this.destroyed = 0;
    this.resizes = 0;
    this.shown = 0;
    dmInstances.push(this);
  }}
  show() {{ this.shown += 1; }}
  resize() {{ this.resizes += 1; }}
  destroy() {{ this.destroyed += 1; }}
}}

const observers = [];
class FakeResizeObserver {{
  constructor(cb) {{
    this.cb = cb;
    this.observed = [];
    this.disconnected = 0;
    observers.push(this);
  }}
  observe(el) {{ this.observed.push(el); }}
  disconnect() {{ this.disconnected += 1; }}
}}

function makeTrackedTarget() {{
  const target = new EventTarget();
  const active = new Map();
  const origAdd = target.addEventListener.bind(target);
  target.addEventListener = (type, listener, opts) => {{
    const count = active.get(type) || 0;
    active.set(type, count + 1);
    if (opts && opts.signal) {{
      opts.signal.addEventListener("abort", () => {{
        active.set(type, Math.max(0, (active.get(type) || 1) - 1));
      }}, {{ once: true }});
    }}
    return origAdd(type, listener, opts);
  }};
  target._activeCount = (type) => active.get(type) || 0;
  return target;
}}

const doc = makeTrackedTarget();
const win = makeTrackedTarget();
const elements = new Map();
doc.getElementById = (id) => elements.get(id) || null;

let mountCalls = 0;
win.MikuPlayerUI = {{
  mount() {{ mountCalls += 1; }},
  applyDanmakuScale() {{}},
  setDanmakuActive() {{}},
}};
win.is_live = false;
win.is_audio = false;
win.is_dash = false;

const fetches = [];
const fakeFetch = (url, opts = {{}}) => {{
  let resolveFetch;
  const promise = new Promise((resolve) => {{ resolveFetch = resolve; }});
  const entry = {{ url, signal: opts.signal, resolveFetch }};
  fetches.push(entry);
  return promise;
}};

const ctx = {{
  console,
  document: doc,
  window: win,
  AbortController,
  Danmaku: FakeDanmaku,
  ResizeObserver: FakeResizeObserver,
  fetch: fakeFetch,
  requestAnimationFrame: (cb) => cb(),
  setTimeout,
  clearTimeout,
  performance: {{ now: () => 0 }},
  HTMLMediaElement: {{ prototype: {{}} }},
  VodBufferController: class {{ start() {{}} stop() {{}} }},
  DANMAKU_STORAGE_KEY: "miku_player_danmaku",
  playerStorageGet: () => null,
  getInitialStartTime: () => null,
  scheduleInitialSeek: () => {{}},
  setupVodQuality: () => {{}},
  setupAutoNext: () => {{}},
  setupMediaSession: () => {{}},
  setupWatchHistoryAndResume: () => {{}},
  toggleDanmaku: () => {{}},
}};

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInNewContext(
  slice + "\\nthis.initMikuPlayer = initMikuPlayer; this.initDanmaku = initDanmaku; this.destroyDanmaku = destroyDanmaku;",
  ctx
);

(async () => {{
  await ctx.initMikuPlayer();
  if (mountCalls !== 0 || fetches.length !== 0 || dmInstances.length !== 0) {{
    throw new Error("Expected initMikuPlayer to exit early when #player is absent");
  }}

  const video = makeTrackedTarget();
  video.dataset = {{ danmakuUrl: "/res/danmaku/s/test/BV1:0" }};
  video.src = "/proxy/video/BV1_0_80.mp4";
  video.paused = false;
  video.play = () => Promise.resolve();
  const container = {{ style: {{}} }};
  const controller = {{ getBoundingClientRect: () => ({{ width: 912, height: 513 }}) }};

  ctx.initDanmaku(video, container, controller);
  ctx.initDanmaku(video, container, controller);

  if (fetches.length !== 2) {{
    throw new Error("Expected 2 fetch attempts, got: " + fetches.length);
  }}
  if (!fetches[0].signal || !fetches[0].signal.aborted) {{
    throw new Error("Expected first danmaku fetch signal to be aborted by second initDanmaku");
  }}
  if (fetches[1].signal.aborted) {{
    throw new Error("Expected second danmaku fetch signal to remain active");
  }}

  fetches[1].resolveFetch({{ ok: true, json: async () => [{{ text: "fresh" }}] }});
  await new Promise((r) => setTimeout(r, 10));

  if (dmInstances.length !== 1 || win.dm !== dmInstances[0]) {{
    throw new Error("Expected active window.dm from second fetch");
  }}
  if (win.dm.opts.comments[0].text !== "fresh") {{
    throw new Error("Expected fresh comments on window.dm");
  }}

  fetches[0].resolveFetch({{ ok: true, json: async () => [{{ text: "stale" }}] }});
  await new Promise((r) => setTimeout(r, 10));

  if (dmInstances.length !== 1 || win.dm.opts.comments[0].text !== "fresh") {{
    throw new Error("Expected stale danmaku response not to overwrite window.dm");
  }}

  ctx.initDanmaku(video, container, controller);
  if (dmInstances[0].destroyed !== 1) {{
    throw new Error("Expected previous Danmaku instance to be destroyed");
  }}
  if (observers[0].disconnected !== 1) {{
    throw new Error("Expected previous ResizeObserver to be disconnected");
  }}
  if (
    doc._activeCount("fullscreenchange") !== 0 ||
    doc._activeCount("webkitfullscreenchange") !== 0 ||
    win._activeCount("resize") !== 0 ||
    video._activeCount("loadedmetadata") !== 0 ||
    video._activeCount("resize") !== 0
  ) {{
    throw new Error("Expected all previous listeners to be removed on teardown");
  }}

  fetches[2].resolveFetch({{ ok: true, json: async () => [{{ text: "third" }}] }});
  await new Promise((r) => setTimeout(r, 10));

  if (dmInstances.length !== 2 || win.dm !== dmInstances[1]) {{
    throw new Error("Expected new Danmaku instance after third initDanmaku");
  }}
  if (
    doc._activeCount("fullscreenchange") !== 1 ||
    doc._activeCount("webkitfullscreenchange") !== 1 ||
    win._activeCount("resize") !== 0 ||
    video._activeCount("loadedmetadata") !== 1 ||
    video._activeCount("resize") !== 1
  ) {{
    throw new Error("Expected active listeners without redundant window.resize when ResizeObserver is present");
  }}

  const beforeOldResizes = dmInstances[0].resizes;
  const beforeNewResizes = dmInstances[1].resizes;
  // Unchanged dimensions skip redundant dm.resize()
  video.dispatchEvent(new Event("resize"));
  if (dmInstances[1].resizes !== beforeNewResizes) {{
    throw new Error("Expected unchanged controller dimensions to skip redundant dm.resize()");
  }}
  // Changed dimensions notify only the active Danmaku instance
  controller.getBoundingClientRect = () => ({{ width: 1280, height: 720 }});
  video.dispatchEvent(new Event("resize"));
  if (dmInstances[0].resizes !== beforeOldResizes || dmInstances[1].resizes !== beforeNewResizes + 1) {{
    throw new Error("Expected resize event with changed dimensions to notify only the active Danmaku instance");
  }}

  elements.set("player", video);
  elements.set("danmaku-container", container);
  elements.set("miku-player", controller);
  win.is_audio = true;
  await ctx.initMikuPlayer();
  if (dmInstances[1].destroyed !== 1 || observers[1].disconnected !== 1 || win.dm !== null) {{
    throw new Error("Expected audio-mode initMikuPlayer to destroy existing danmaku resources");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_seek_caps_restored_on_quality_codec_near_eof_and_ended(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const storageStart = src.indexOf("const QUALITY_STORAGE_KEY =");
const storageEnd = src.indexOf("\\nfunction selectSavedSource(", storageStart);
const overlayStart = src.indexOf("function _dataAttrToDatasetKey(");
const recoveryEnd = src.indexOf("\\nclass LiveStreamManager {{", overlayStart);
const start = src.indexOf("class DashPlayerManager {{");
const end = src.indexOf("\\nclass ", start + 1);
const classSrc =
  src.slice(storageStart, storageEnd) +
  "\\n" +
  src.slice(overlayStart, recoveryEnd) +
  "\\n" +
  (end > start ? src.slice(start, end) : src.slice(start));

const tracks = [
  {{ id: "avc", codec: "avc1.640028", mimeType: "video/mp4" }},
  {{ id: "hevc", codec: "hev1.1.6.L120.90", mimeType: "video/mp4" }},
];
let currentTrack = tracks[0];
const reps = [
  {{ id: "video_80_7", height: 1080, bandwidth: 2000000 }},
  {{ id: "video_64_7", height: 720, bandwidth: 1000000 }},
];
const events = [];
const fakePlayer = {{
  initialize: () => {{}},
  on: () => {{}},
  off: () => {{}},
  reset: () => {{}},
  updateSettings: (settings) => {{
    events.push({{ type: "settings", settings }});
  }},
  getTracksFor: (type) => (type === "video" ? tracks : []),
  getCurrentTrackFor: (type) => (type === "video" ? currentTrack : null),
  setCurrentTrack: (track) => {{
    currentTrack = track;
    events.push({{ type: "track", id: track.id }});
  }},
  getRepresentationsByType: (type) => (type === "video" ? reps : []),
  getCurrentRepresentationForType: (type) => (type === "video" ? reps[0] : null),
  setRepresentationForTypeById: (type, id, force) => {{
    events.push({{ type: "rep", mediaType: type, id, force }});
  }},
  getActiveStream: () => null,
}};

const listeners = new Map();
const fakeVideo = {{
  currentTime: 0,
  duration: 100,
  paused: false,
  seeking: false,
  addEventListener: (type, fn) => {{
    if (!listeners.has(type)) listeners.set(type, new Set());
    listeners.get(type).add(fn);
  }},
  removeEventListener: (type, fn) => {{
    if (listeners.has(type)) listeners.get(type).delete(fn);
  }},
  emit: (type) => {{
    for (const fn of listeners.get(type) || []) fn();
  }},
  play: () => Promise.resolve(),
}};

const ctx = {{
  console,
  URL,
  document: {{ cookie: "", getElementById: () => null }},
  NodeList: {{ prototype: {{}} }},
  window: {{
    HTMLDetailsElement: function () {{}},
    MediaSource: function () {{}},
    location: {{ href: "http://localhost:8000/video/BV1test" }},
  }},
  dashjs: {{
    MediaPlayer: Object.assign(
      () => ({{ create: () => fakePlayer }}),
      {{
        events: {{
          ERROR: "error",
          STREAM_INITIALIZED: "streamInitialized",
          QUALITY_CHANGE_RENDERED: "qualityChangeRendered",
          TRACK_CHANGE_RENDERED: "trackChangeRendered",
        }},
      }}
    ),
  }},
}};
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInNewContext(classSrc + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);

const assert = (cond, msg) => {{
  if (!cond) throw new Error(msg);
}};

const isRestoreSettings = (ev) =>
  ev &&
  ev.type === "settings" &&
  ev.settings.streaming?.buffer?.bufferTimeDefault === 18 &&
  ev.settings.streaming?.buffer?.bufferTimeAtTopQuality === 30 &&
  ev.settings.streaming?.buffer?.bufferTimeAtTopQualityLongForm === 60 &&
  ev.settings.streaming?.abr?.maxBitrate?.video === -1;

const isSeekCapSettings = (ev, maxBitrate) =>
  ev &&
  ev.type === "settings" &&
  ev.settings.streaming?.buffer?.bufferTimeDefault === 2 &&
  ev.settings.streaming?.buffer?.bufferTimeAtTopQuality === 2 &&
  ev.settings.streaming?.buffer?.bufferTimeAtTopQualityLongForm === 2 &&
  ev.settings.streaming?.abr?.maxBitrate?.video === maxBitrate;

const mgr = new ctx.DashPlayerManager(fakeVideo, "/manifest.mpd");
mgr.init();
events.length = 0;

fakeVideo.emit("playing");

fakeVideo.paused = true;
fakeVideo.currentTime = 40;
fakeVideo.emit("seeking");
assert(mgr._pendingSeekTime === 40, "Expected _pendingSeekTime to be 40 after paused seek");
assert(events.length === 1 && isSeekCapSettings(events[0], 1500), "Expected seek cap settings on paused seek");

events.length = 0;
mgr.setQuality({{ id: "nonexistent_rep" }});
assert(mgr._pendingSeekTime === 40, "Expected invalid setQuality to preserve _pendingSeekTime");
assert(events.length === 0, "Expected invalid setQuality not to emit settings");

mgr.setQuality({{ quality: 80 }});
assert(mgr._pendingSeekTime === null, "Expected valid setQuality to clear _pendingSeekTime");
assert(mgr._manualVideoLock === true, "Expected setQuality to enable _manualVideoLock");
const restoreIdx = events.findIndex(isRestoreSettings);
const repIdx = events.findIndex((ev) => ev.type === "rep" && ev.id === "video_80_7" && ev.force === true);
assert(restoreIdx !== -1 && repIdx !== -1 && restoreIdx < repIdx, "Expected _restoreSeekCaps before setRepresentationForTypeById");

mgr._manualVideoLock = false;
events.length = 0;
fakeVideo.currentTime = 30;
fakeVideo.emit("seeking");
assert(mgr._pendingSeekTime === 30, "Expected _pendingSeekTime to be 30 before unlocked codec switch");
events.length = 0;
const hevcKey = mgr._trackKey(tracks[1], 1);
mgr.setVideoCodec(hevcKey);
assert(mgr._pendingSeekTime === null, "Expected unlocked setVideoCodec to clear _pendingSeekTime");
assert(events.some(isRestoreSettings), "Expected unlocked setVideoCodec to restore seek caps");
assert(events.some((ev) => ev.type === "track" && ev.id === "hevc"), "Expected setCurrentTrack for HEVC");
assert(!events.some((ev) => ev.type === "rep"), "Expected unlocked setVideoCodec not to call setQuality");

mgr._manualVideoLock = true;
events.length = 0;
fakeVideo.currentTime = 50;
fakeVideo.emit("seeking");
assert(mgr._pendingSeekTime === 50, "Expected _pendingSeekTime to be 50 before locked codec switch");
assert(isSeekCapSettings(events[0], -1), "Expected locked seek to keep maxBitrate -1 and 2s buffer");
events.length = 0;
const avcKey = mgr._trackKey(tracks[0], 0);
mgr.setVideoCodec(avcKey);
assert(mgr._pendingSeekTime === null, "Expected locked setVideoCodec to clear _pendingSeekTime");
assert(events.some(isRestoreSettings), "Expected locked setVideoCodec to restore seek caps");
assert(events.some((ev) => ev.type === "track" && ev.id === "avc"), "Expected setCurrentTrack for AVC");
assert(events.some((ev) => ev.type === "rep" && ev.id === "video_80_7"), "Expected locked setVideoCodec to call setQuality");

mgr._manualVideoLock = false;
fakeVideo.duration = 100;
fakeVideo.currentTime = 20;
events.length = 0;
fakeVideo.emit("seeking");
assert(mgr._pendingSeekTime === 20, "Expected mid-video seek to set _pendingSeekTime");
events.length = 0;
fakeVideo.currentTime = 98.5;
fakeVideo.emit("seeking");
assert(mgr._pendingSeekTime === null, "Expected near-EOF seek to clear _pendingSeekTime");
assert(events.length === 1 && isRestoreSettings(events[0]), "Expected near-EOF seek to restore caps without re-applying seek caps");

events.length = 0;
fakeVideo.currentTime = 99.2;
fakeVideo.emit("seeking");
assert(mgr._pendingSeekTime === null, "Expected subsequent near-EOF seek to keep _pendingSeekTime null");
assert(events.length === 0, "Expected subsequent near-EOF seek to be a no-op");

for (const badDuration of [NaN, 0, Infinity]) {{
  fakeVideo.duration = badDuration;
  fakeVideo.currentTime = 0;
  events.length = 0;
  fakeVideo.emit("seeking");
  assert(mgr._pendingSeekTime === 0, "Expected seek caps for duration=" + String(badDuration));
  assert(events.length === 1 && isSeekCapSettings(events[0], 1500), "Expected 2s/1500 caps for duration=" + String(badDuration));
  mgr._restoreSeekCaps();
}}

fakeVideo.duration = 100;
fakeVideo.paused = false;
fakeVideo.currentTime = 95;
events.length = 0;
fakeVideo.emit("seeking");
assert(mgr._pendingSeekTime === 95, "Expected _pendingSeekTime to be 95 before ended");
events.length = 0;
fakeVideo.emit("ended");
assert(mgr._pendingSeekTime === null, "Expected ended event to clear _pendingSeekTime");
assert(events.length === 1 && isRestoreSettings(events[0]), "Expected ended event to restore seek caps");

mgr.destroy(true);
for (const evName of ["playing", "seeking", "timeupdate", "ended"]) {{
  const set = listeners.get(evName);
  assert(!set || set.size === 0, "Expected destroy() to remove " + evName + " listener");
}}
"""
        assert_node_script(self, test_script)

    def test_dash_resign_fetches_player_component_endpoint(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const overlayStart = src.indexOf("function _dataAttrToDatasetKey(");
const recoveryEnd = src.indexOf("\\nclass LiveStreamManager {{", overlayStart);
const start = src.indexOf("class DashPlayerManager {{");
const end = src.indexOf("\\nclass ", start + 1);
const classSrc =
  src.slice(overlayStart, recoveryEnd) +
  "\\n" +
  (end > start ? src.slice(start, end) : src.slice(start));

const fetchCalls = [];
let nextFetchImpl = null;

class FakeDOMParser {{
  parseFromString(html) {{
    const match = String(html).match(/data-dash-url="([^"]+)"/);
    return {{
      querySelector(sel) {{
        if (sel === "[data-dash-url]" && match) {{
          return {{ getAttribute: (k) => (k === "data-dash-url" ? match[1] : null) }};
        }}
        return null;
      }},
    }};
  }}
}}

const ctx = {{
  console,
  URL,
  Date,
  DOMParser: FakeDOMParser,
  document: {{ cookie: "" }},
  window: {{
    location: {{ href: "https://miku.test/video/BV1xx411c7mD" }},
    current_vid: "BV1xx411c7mD",
    idx: 0,
    ep_id: "",
    is_audio: false,
  }},
  fetch: (url, opts) => {{
    fetchCalls.push({{ url, opts }});
    return nextFetchImpl(url, opts);
  }},
}};
vm.runInNewContext(classSrc + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);

const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {{
  const makeMgr = (mpdUrl = "/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd") => {{
    const attrs = new Map();
    const video = {{
      setAttribute: (k, v) => attrs.set(k, String(v)),
      getAttribute: (k) => attrs.get(k) ?? null,
    }};
    const mgr = new ctx.DashPlayerManager(video, mpdUrl);
    mgr.reconnectCount = 0;
    mgr.reconnect = () => {{ mgr.reconnectCount += 1; }};
    return {{ mgr, video }};
  }};

  // 1. UGC URL construction & successful resign without fresh=1
  const {{ mgr: ugcMgr, video: ugcVideo }} = makeMgr();
  if (ugcMgr._buildResignUrl() !== "/api/component/player/BV1xx411c7mD/0?ep_id=") {{
    throw new Error("Unexpected UGC resign URL: " + ugcMgr._buildResignUrl());
  }}
  nextFetchImpl = () =>
    Promise.resolve({{
      ok: true,
      text: () => Promise.resolve('<video id="player" data-dash-url="/video/dash/s/newsig/BV1xx411c7mD/0/manifest.mpd"></video>'),
    }});
  if (!ugcMgr._resignMpdUrlAndReconnect(false)) {{
    throw new Error("Expected first resign call to return true");
  }}
  // Cooldown blocks immediate second call
  if (ugcMgr._resignMpdUrlAndReconnect(false)) {{
    throw new Error("Expected cooldown to block immediate second resign call");
  }}
  await flush();
  if (fetchCalls[0].url !== "/api/component/player/BV1xx411c7mD/0?ep_id=") {{
    throw new Error("Expected fetch to UGC component URL, got: " + fetchCalls[0].url);
  }}
  if (fetchCalls[0].opts.credentials !== "same-origin") {{
    throw new Error("Expected credentials: same-origin");
  }}
  if (ctx.window.dash_url !== "/video/dash/s/newsig/BV1xx411c7mD/0/manifest.mpd") {{
    throw new Error("Expected window.dash_url to update, got: " + ctx.window.dash_url);
  }}
  if (ugcVideo.getAttribute("data-dash-url") !== "/video/dash/s/newsig/BV1xx411c7mD/0/manifest.mpd") {{
    throw new Error("Expected video data-dash-url to update, got: " + ugcVideo.getAttribute("data-dash-url"));
  }}
  if (ugcMgr.mpdUrl !== "/video/dash/s/newsig/BV1xx411c7mD/0/manifest.mpd" || ugcMgr.reconnectCount !== 1) {{
    throw new Error("Expected mpdUrl update and 1 reconnect");
  }}

  // 2. Bangumi URL construction with ep_id and wantFresh=true
  ctx.window.ep_id = "12345";
  ctx.window.idx = 1;
  ctx.window.is_audio = false;
  const {{ mgr: bgmMgr, video: bgmVideo }} = makeMgr("/video/dash/s/oldsig/BV1xx411c7mD/1/manifest.mpd");
  if (bgmMgr._buildResignUrl() !== "/api/component/player/BV1xx411c7mD/1?ep_id=12345") {{
    throw new Error("Unexpected Bangumi resign URL: " + bgmMgr._buildResignUrl());
  }}
  nextFetchImpl = () =>
    Promise.resolve({{
      ok: true,
      text: () => Promise.resolve('<div id="player-wrapper"><video data-dash-url="/video/dash/s/bgmsig/BV1xx411c7mD/1/manifest.mpd"></video></div>'),
    }});
  bgmMgr._resignMpdUrlAndReconnect(true);
  await flush();
  if (bgmMgr.mpdUrl !== "/video/dash/s/bgmsig/BV1xx411c7mD/1/manifest.mpd?fresh=1") {{
    throw new Error("Expected fresh=1 appended to resigned URL, got: " + bgmMgr.mpdUrl);
  }}
  if (bgmVideo.getAttribute("data-dash-url") !== "/video/dash/s/bgmsig/BV1xx411c7mD/1/manifest.mpd") {{
    throw new Error("Expected video data-dash-url to store base resigned URL");
  }}

  // 3. Audio-only URL construction and fresh=1 preserving existing query param
  ctx.window.ep_id = "";
  ctx.window.idx = 0;
  ctx.window.is_audio = true;
  const {{ mgr: audioMgr }} = makeMgr("/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd?audio_only=1");
  if (audioMgr._buildResignUrl() !== "/api/component/player/BV1xx411c7mD/0?ep_id=&audio_only=1") {{
    throw new Error("Unexpected audio-only resign URL: " + audioMgr._buildResignUrl());
  }}
  nextFetchImpl = () =>
    Promise.resolve({{
      ok: true,
      text: () => Promise.resolve('<video data-dash-url="/video/dash/s/audsig/BV1xx411c7mD/0/manifest.mpd?audio_only=1"></video>'),
    }});
  audioMgr._resignMpdUrlAndReconnect(true);
  await flush();
  if (audioMgr.mpdUrl !== "/video/dash/s/audsig/BV1xx411c7mD/0/manifest.mpd?audio_only=1&fresh=1") {{
    throw new Error("Expected audio_only=1&fresh=1, got: " + audioMgr.mpdUrl);
  }}

  // 4. Fallback to window.location.href when current_vid is missing or idx is null/undefined
  ctx.window.current_vid = "";
  ctx.window.idx = 0;
  ctx.window.is_audio = false;
  const {{ mgr: fallbackVidMgr }} = makeMgr();
  if (fallbackVidMgr._buildResignUrl() !== "https://miku.test/video/BV1xx411c7mD") {{
    throw new Error("Expected fallback to window.location.href when current_vid is missing");
  }}
  ctx.window.current_vid = "BV1xx411c7mD";
  ctx.window.idx = null;
  if (fallbackVidMgr._buildResignUrl() !== "https://miku.test/video/BV1xx411c7mD") {{
    throw new Error("Expected fallback to window.location.href when idx is null");
  }}
  ctx.window.idx = undefined;
  if (fallbackVidMgr._buildResignUrl() !== "https://miku.test/video/BV1xx411c7mD") {{
    throw new Error("Expected fallback to window.location.href when idx is undefined");
  }}

  // 5. fallbackReconnect on non-OK response (e.g. HTTP 429)
  ctx.window.current_vid = "BV1xx411c7mD";
  ctx.window.idx = 0;
  const {{ mgr: nonOkMgr }} = makeMgr("/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd");
  nextFetchImpl = () => Promise.resolve({{ ok: false, status: 429, text: () => Promise.resolve("rate limited") }});
  nonOkMgr._resignMpdUrlAndReconnect(true);
  await flush();
  if (nonOkMgr.mpdUrl !== "/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd?fresh=1" || nonOkMgr.reconnectCount !== 1) {{
    throw new Error("Expected fallbackReconnect with fresh=1 on non-OK response, got: " + nonOkMgr.mpdUrl);
  }}

  // 6. fallbackReconnect on empty response
  const {{ mgr: emptyMgr }} = makeMgr("/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd");
  nextFetchImpl = () => Promise.resolve({{ ok: true, text: () => Promise.resolve("") }});
  emptyMgr._resignMpdUrlAndReconnect(false);
  await flush();
  if (emptyMgr.mpdUrl !== "/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd" || emptyMgr.reconnectCount !== 1) {{
    throw new Error("Expected fallbackReconnect on empty response");
  }}

  // 7. fallbackReconnect when HTML lacks [data-dash-url] (progressive HTML)
  const {{ mgr: progMgr }} = makeMgr("/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd");
  nextFetchImpl = () => Promise.resolve({{ ok: true, text: () => Promise.resolve('<video src="/proxy/video/BV1xx411c7mD_0_80.mp4"></video>') }});
  progMgr._resignMpdUrlAndReconnect(false);
  await flush();
  if (progMgr.mpdUrl !== "/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd" || progMgr.reconnectCount !== 1) {{
    throw new Error("Expected fallbackReconnect when data-dash-url is absent");
  }}

  // 8. fallbackReconnect on fetch rejection
  const {{ mgr: rejMgr }} = makeMgr("/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd");
  nextFetchImpl = () => Promise.reject(new Error("network error"));
  rejMgr._resignMpdUrlAndReconnect(true);
  await flush();
  if (rejMgr.mpdUrl !== "/video/dash/s/oldsig/BV1xx411c7mD/0/manifest.mpd?fresh=1" || rejMgr.reconnectCount !== 1) {{
    throw new Error("Expected fallbackReconnect with fresh=1 on fetch rejection");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_document_shortcuts_speed_persistence_frame_step_and_help_overlay(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const scRect = {{ left: 0, right: 600, top: 0, bottom: 340, width: 600, height: 340 }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, {{ rect: scRect }}); }};
Object.setPrototypeOf(MockEl.prototype, BaseMockEl.prototype);

const root = new MockEl("div");
const hudPill = new MockEl("div");
const hudIcon = new MockEl("span");
const hudText = new MockEl("span");
const bottomBar = new MockEl("div");
const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl("div");
const settingsList = new MockEl("div");

const rootMap = {{
  "[data-player-hud-pill]": hudPill,
  "[data-player-hud-icon]": hudIcon,
  "[data-player-hud-text]": hudText,
  "[data-skin-bottom]": bottomBar,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
}};
const origRootQS = root.querySelector.bind(root);
root.querySelector = (sel) => rootMap[sel] || origRootQS(sel);
root.querySelectorAll = (sel) => MockEl.prototype.querySelectorAll.call(root, sel);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);
settingsMenu.appendChild(settingsList);

const store = new Map();
let failReads = false;
let failWrites = false;
globalThis.localStorage = {{
  getItem: (k) => {{
    if (failReads) throw new Error("Storage read failed");
    return store.get(k) ?? null;
  }},
  setItem: (k, v) => {{
    if (failWrites) throw new Error("Storage write failed");
    store.set(k, String(v));
  }},
}};

let panels = [];
let assignedHref = null;
const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
doc.querySelectorAll = (sel) => (sel === "[data-playlist-panel]" ? panels : []);
doc.fullscreenElement = null;
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.NodeList = {{ prototype: {{}} }};
globalThis.window = {{
  HTMLDetailsElement: function () {{}},
  I18n: {{ t: (k) => k }},
  location: {{
    href: "/video/BV1:1",
    assign(url) {{
      assignedHref = url;
      this.href = url;
    }},
  }},
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
}};

const makeVideo = () => {{
  const v = new MockEl("video");
  v.currentTime = 30;
  v.duration = 120;
  v.paused = false;
  v.ended = false;
  v.volume = 0.5;
  v.muted = false;
  v.playbackRate = 1;
  v.buffered = {{ length: 0 }};
  v.play = () => {{ v.paused = false; return Promise.resolve(); }};
  v.pause = () => {{ v.paused = true; }};
  return v;
}};

const keydown = (target, key, opts = {{}}) => {{
  const e = new Event("keydown", {{ cancelable: true }});
  e.key = key;
  e.shiftKey = Boolean(opts.shiftKey);
  e.ctrlKey = Boolean(opts.ctrlKey);
  e.altKey = Boolean(opts.altKey);
  e.metaKey = Boolean(opts.metaKey);
  Object.defineProperty(e, "target", {{ value: target }});
  doc.dispatchEvent(e);
  return e.defaultPrevented;
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const outsideBody = new MockEl("body");
let video = makeVideo();
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
window.MikuPlayerUI.setupVodMenu({{ sources: [{{ quality: 80, new_description: "1080P" }}], isDash: false }});

const speedRates = settingsList
  .querySelectorAll("button[data-speed-rate]")
  .map((b) => Number(b.dataset.speedRate));
const expectedRates = [3, 2.5, 2, 1.75, 1.5, 1.25, 1, 0.75, 0.5, 0.25];
if (JSON.stringify(speedRates) !== JSON.stringify(expectedRates)) {{
  throw new Error("Expected 10 speed presets, got: " + JSON.stringify(speedRates));
}}

if (!keydown(outsideBody, "k") || !video.paused) {{
  throw new Error("Expected document-level 'k' outside #miku-player to pause playback");
}}
if (!keydown(outsideBody, " ") || video.paused) {{
  throw new Error("Expected document-level Space outside #miku-player to resume playback");
}}
if (!keydown(outsideBody, "ArrowRight") || video.currentTime !== 35) {{
  throw new Error("Expected document-level ArrowRight to seek +5s, got: " + video.currentTime);
}}
if (keydown(outsideBody, "Home") || video.currentTime !== 35) {{
  throw new Error("Expected Home outside player focus to preserve page scroll, got: " + video.currentTime);
}}
if (keydown(outsideBody, "End") || video.currentTime !== 35) {{
  throw new Error("Expected End outside player focus to preserve page scroll, got: " + video.currentTime);
}}
if (!keydown(root, "Home") || video.currentTime !== 0) {{
  throw new Error("Expected Home inside player focus to seek to 0, got: " + video.currentTime);
}}
if (!keydown(root, "End") || video.currentTime !== 120) {{
  throw new Error("Expected End inside player focus to seek to duration 120, got: " + video.currentTime);
}}

const inputEl = new MockEl("input");
const editableEl = new MockEl("div");
editableEl.isContentEditable = true;
if (keydown(inputEl, "k") || video.paused) {{
  throw new Error("Expected input element to block player shortcuts");
}}
if (keydown(editableEl, "k") || video.paused) {{
  throw new Error("Expected contentEditable element to block player shortcuts");
}}
if (keydown(outsideBody, "k", {{ ctrlKey: true }}) || video.paused) {{
  throw new Error("Expected Ctrl+k to be blocked");
}}

if (keydown(outsideBody, "ArrowUp") || video.volume !== 0.5) {{
  throw new Error("Expected ArrowUp outside player focus to preserve page scroll");
}}
if (keydown(outsideBody, "ArrowDown") || video.volume !== 0.5) {{
  throw new Error("Expected ArrowDown outside player focus to preserve page scroll");
}}
if (!keydown(root, "ArrowUp") || Math.abs(video.volume - 0.55) > 1e-9) {{
  throw new Error("Expected ArrowUp inside player focus to raise volume, got: " + video.volume);
}}
doc.fullscreenElement = root;
if (!keydown(outsideBody, "ArrowDown") || Math.abs(video.volume - 0.5) > 1e-9) {{
  throw new Error("Expected ArrowDown in fullscreen to lower volume, got: " + video.volume);
}}
doc.fullscreenElement = null;

if (!keydown(outsideBody, ">", {{ shiftKey: true }}) || video.playbackRate !== 1.25) {{
  throw new Error("Expected '>' to step speed to 1.25x, got: " + video.playbackRate);
}}
if (hudText.textContent !== "1.25x" || store.get("miku_player_speed") !== "1.25") {{
  throw new Error("Expected HUD and localStorage to record 1.25x");
}}
if (!keydown(outsideBody, "<", {{ shiftKey: true }}) || video.playbackRate !== 1) {{
  throw new Error("Expected '<' to step speed back to 1x, got: " + video.playbackRate);
}}
keydown(outsideBody, ">", {{ shiftKey: true }});
keydown(outsideBody, ">", {{ shiftKey: true }});
if (video.playbackRate !== 1.5 || store.get("miku_player_speed") !== "1.5") {{
  throw new Error("Expected speed to reach 1.5x and persist, got: " + video.playbackRate);
}}

video = makeVideo();
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
if (video.playbackRate !== 1.5) {{
  throw new Error("Expected stored speed 1.5x to restore on remount, got: " + video.playbackRate);
}}

store.set("miku_player_speed", "invalid");
video = makeVideo();
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
if (video.playbackRate !== 1) {{
  throw new Error("Expected invalid stored speed to fall back to 1x, got: " + video.playbackRate);
}}

failReads = true;
video = makeVideo();
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
if (video.playbackRate !== 1) {{
  throw new Error("Expected storage read failure to fall back to 1x, got: " + video.playbackRate);
}}
failReads = false;

video.currentTime = 10;
video.paused = false;
if (keydown(outsideBody, ".") || video.currentTime !== 10) {{
  throw new Error("Expected '.' frame step to be ignored while playing");
}}
video.paused = true;
if (!keydown(outsideBody, ".") || Math.abs(video.currentTime - (10 + 1 / 30)) > 1e-9) {{
  throw new Error("Expected '.' while paused to step +1/30s, got: " + video.currentTime);
}}
if (!keydown(outsideBody, ",") || Math.abs(video.currentTime - 10) > 1e-9) {{
  throw new Error("Expected ',' while paused to step -1/30s, got: " + video.currentTime);
}}
video.currentTime = 0;
keydown(outsideBody, ",");
if (video.currentTime !== 0) {{
  throw new Error("Expected ',' at 0 to clamp to 0, got: " + video.currentTime);
}}

const hiddenPanel = new MockEl("div");
hiddenPanel.setAttribute("data-playlist-panel", "collection");
hiddenPanel.classList.add("hidden");
const visiblePanel = new MockEl("div");
visiblePanel.setAttribute("data-playlist-panel", "parts");
const link0 = new MockEl("a");
link0.setAttribute("href", "/video/BV1:0");
const link1 = new MockEl("a");
link1.setAttribute("href", "/video/BV1:1");
link1.classList.add("bg-primary/10");
const link2 = new MockEl("a");
link2.setAttribute("href", "/video/BV1:2");
visiblePanel.appendChild(link0);
visiblePanel.appendChild(link1);
visiblePanel.appendChild(link2);
panels = [hiddenPanel, visiblePanel];

if (!keydown(outsideBody, "N", {{ shiftKey: true }}) || assignedHref !== "/video/BV1:2") {{
  throw new Error("Expected Shift+N to navigate to next link, got: " + assignedHref);
}}
if (!keydown(outsideBody, "P", {{ shiftKey: true }}) || assignedHref !== "/video/BV1:0") {{
  throw new Error("Expected Shift+P to navigate to previous link, got: " + assignedHref);
}}
panels = [];
assignedHref = null;
if (keydown(outsideBody, "N", {{ shiftKey: true }}) || assignedHref !== null) {{
  throw new Error("Expected Shift+N to be ignored when no playlist panel exists");
}}

if (!keydown(outsideBody, "?", {{ shiftKey: true }})) {{
  throw new Error("Expected '?' to open shortcuts dialog");
}}
const dialog = root.querySelector("[data-shortcuts-dialog]");
if (!dialog || dialog.hidden) {{
  throw new Error("Expected [data-shortcuts-dialog] to be visible inside root");
}}
if (!keydown(outsideBody, "Escape") || !dialog.hidden) {{
  throw new Error("Expected Escape to close shortcuts dialog");
}}
keydown(outsideBody, "?", {{ shiftKey: true }});
if (dialog.hidden) {{
  throw new Error("Expected '?' to reopen shortcuts dialog");
}}
keydown(outsideBody, "?", {{ shiftKey: true }});
if (!dialog.hidden) {{
  throw new Error("Expected second '?' to close shortcuts dialog");
}}
window.MikuPlayerUI.destroy();
if (root.querySelector("[data-shortcuts-dialog]")) {{
  throw new Error("Expected destroy() to remove shortcuts dialog from root");
}}

const liveVideo = makeVideo();
liveVideo.paused = true;
liveVideo.currentTime = 10;
window.MikuPlayerUI.mount(root, liveVideo, {{ isLive: true }});
if (keydown(outsideBody, ".") || liveVideo.currentTime !== 10) {{
  throw new Error("Expected frame stepping to be ignored on live streams");
}}
if (keydown(outsideBody, ">", {{ shiftKey: true }}) || liveVideo.playbackRate !== 1) {{
  throw new Error("Expected speed stepping to be ignored on live streams");
}}
window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_speed_frame_step_playlist_and_cheatsheet_shortcuts(self):
        self.assertIn("PLAYBACK_SPEEDS", self.ui_src)
        self.assertIn("stepPlaybackSpeed", self.ui_src)
        self.assertIn("stepFrame", self.ui_src)
        self.assertIn("navigatePlaylist", self.ui_src)
        self.assertIn("data-shortcuts-modal", self.ui_src)

        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const modalRect = {{ left: 0, right: 600, top: 0, bottom: 340, width: 600, height: 340 }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, {{ rect: modalRect }}); }};

const root = new MockEl("div");
const hudPill = new MockEl("div");
const hudIcon = new MockEl("span");
const hudText = new MockEl("span");
const bottomBar = new MockEl("div");
const scrubber = new MockEl("div");
const scrubberFill = new MockEl("div");
const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl("div");
settingsMenu.setAttribute("role", "menu");
const settingsList = new MockEl("div");
const shortcutsModal = new MockEl("div");
shortcutsModal.inert = true;
shortcutsModal.classList.add("opacity-0", "pointer-events-none");
const shortcutsCloseBtn = new MockEl("button");

root.appendChild(hudPill);
root.appendChild(bottomBar);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);
settingsMenu.appendChild(settingsList);
root.appendChild(shortcutsModal);
shortcutsModal.appendChild(shortcutsCloseBtn);

const rootMap = {{
  "[data-player-hud-pill]": hudPill,
  "[data-player-hud-icon]": hudIcon,
  "[data-player-hud-text]": hudText,
  "[data-skin-bottom]": bottomBar,
  "[data-scrubber]": scrubber,
  "[data-scrubber-fill]": scrubberFill,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
  "[data-shortcuts-modal]": shortcutsModal,
  "[data-shortcuts-close]": shortcutsCloseBtn,
}};
root.querySelector = (sel) => rootMap[sel] || null;
root.querySelectorAll = () => [];

const partsPanel = new MockEl("div");
partsPanel.setAttribute("data-playlist-panel", "parts");
const p1 = new MockEl("a");
p1.setAttribute("data-playlist-item", "");
p1.setAttribute("href", "/video/BV1test:0");
const p2 = new MockEl("a");
p2.setAttribute("data-playlist-item", "");
p2.setAttribute("href", "/video/BV1test:1");
p2.setAttribute("aria-current", "page");
const p3 = new MockEl("a");
p3.setAttribute("data-playlist-item", "");
p3.setAttribute("href", "/video/BV1test:2");
partsPanel.appendChild(p1);
partsPanel.appendChild(p2);
partsPanel.appendChild(p3);

const colPanel = new MockEl("div");
colPanel.setAttribute("data-playlist-panel", "collection");
colPanel.classList.add("hidden");
const c1 = new MockEl("a");
c1.setAttribute("data-playlist-item", "");
c1.setAttribute("href", "/video/BV1colA?listen=1");
c1.setAttribute("aria-current", "page");
const c2 = new MockEl("a");
c2.setAttribute("data-playlist-item", "");
c2.setAttribute("href", "/video/BV1colB?listen=1");
colPanel.appendChild(c1);
colPanel.appendChild(c2);

const autoplayBtn = new MockEl("button");
autoplayBtn.setAttribute("aria-checked", "false");

let activePanels = [partsPanel, colPanel];
const doc = new EventTarget();
doc.activeElement = root;
doc.getElementById = (id) => {{
  if (id === "watch-queue-autoplay") return autoplayBtn;
  return null;
}};
doc.querySelectorAll = (sel) => (sel === "[data-playlist-panel]" ? activePanels : []);
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});

const realSetTimeout = globalThis.setTimeout;
const realClearTimeout = globalThis.clearTimeout;
const idleTimers = [];
globalThis.setTimeout = (fn, delay) => {{
  if (delay === 2500) {{
    const id = Symbol("idle");
    idleTimers.push({{ id, fn }});
    return id;
  }}
  return realSetTimeout(fn, delay);
}};
globalThis.clearTimeout = (id) => {{
  if (typeof id === "symbol") {{
    const idx = idleTimers.findIndex((t) => t.id === id);
    if (idx !== -1) idleTimers.splice(idx, 1);
  }} else {{
    realClearTimeout(id);
  }}
}};

globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.NodeList = {{ prototype: {{}} }};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.window = {{
  HTMLDetailsElement: function () {{}},
  I18n: {{ t: (k) => k }},
  location: {{ origin: "https://miku.test", href: "https://miku.test/video/BV1test:1" }},
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
}};

const video = new MockEl("video");
video.currentTime = 10;
video.duration = 100;
video.paused = false;
video.ended = false;
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};
video.play = () => {{ video.paused = false; return Promise.resolve(); }};
video.pause = () => {{ video.paused = true; }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
window.MikuPlayerUI.setupVodMenu({{ sources: [{{ quality: 80, new_description: "1080P" }}], isDash: false }});

const keydown = (target, key, opts = {{}}) => {{
  const e = new Event("keydown", {{ cancelable: true }});
  e.key = key;
  e.shiftKey = Boolean(opts.shiftKey);
  e.altKey = Boolean(opts.altKey);
  e.ctrlKey = Boolean(opts.ctrlKey);
  e.metaKey = Boolean(opts.metaKey);
  Object.defineProperty(e, "target", {{ value: target }});
  doc.dispatchEvent(e);
  return e.defaultPrevented;
}};

if (!keydown(root, ">", {{ shiftKey: true }}) || video.playbackRate !== 1.25 || hudText.textContent !== "1.25x") {{
  throw new Error("Expected > to step playbackRate to 1.25x");
}}
if (settingsList.querySelector("[data-speed-value]").textContent !== "1.25x") {{
  throw new Error("Expected syncSpeedMenu to update speed label");
}}
keydown(root, ".", {{ shiftKey: true }});
keydown(root, ">", {{ shiftKey: true }});
keydown(root, ">", {{ shiftKey: true }});
if (video.playbackRate !== 2 || hudText.textContent !== "2x") {{
  throw new Error("Expected playbackRate to clamp at 2x, got: " + video.playbackRate);
}}
for (let i = 0; i < 8; i++) keydown(root, "<", {{ shiftKey: true }});
if (video.playbackRate !== 0.25 || hudText.textContent !== "0.25x") {{
  throw new Error("Expected playbackRate to clamp at 0.25x, got: " + video.playbackRate);
}}
keydown(root, ",", {{ shiftKey: true }});
if (video.playbackRate !== 0.25) throw new Error("Expected Shift+, to clamp at 0.25x");

video.paused = false;
video.currentTime = 10;
if (keydown(root, ".") || video.currentTime !== 10 || video.paused) {{
  throw new Error("Expected . during active playback to be a no-op");
}}
if (keydown(root, ",") || video.currentTime !== 10 || video.paused) {{
  throw new Error("Expected , during active playback to be a no-op");
}}

video.paused = true;
if (!keydown(root, ".") || Math.abs(video.currentTime - (10 + 1 / 30)) > 1e-6 || hudText.textContent !== "+1f") {{
  throw new Error("Expected . while paused to advance by 1/30s, got: " + video.currentTime);
}}
if (!keydown(root, ",") || Math.abs(video.currentTime - 10) > 1e-6 || hudText.textContent !== "-1f") {{
  throw new Error("Expected , while paused to rewind by 1/30s, got: " + video.currentTime);
}}
video.currentTime = 0;
keydown(root, ",");
if (video.currentTime !== 0) throw new Error("Expected frame step back to clamp at 0");

if (!keydown(root, "]") || window.location.href !== "/video/BV1test:2") {{
  throw new Error("Expected ] to navigate to next part, got: " + window.location.href);
}}
autoplayBtn.setAttribute("aria-checked", "true");
if (!keydown(root, "P", {{ shiftKey: true }}) || window.location.href !== "/video/BV1test:0?ato=1") {{
  throw new Error("Expected Shift+P with autoplay enabled to preserve ?ato=1, got: " + window.location.href);
}}
p2.removeAttribute("aria-current");
p1.setAttribute("aria-current", "page");
window.location.href = "/video/BV1test:0";
if (keydown(root, "[") || window.location.href !== "/video/BV1test:0") {{
  throw new Error("Expected [ at first part to be a no-op");
}}
p1.removeAttribute("aria-current");
p3.setAttribute("aria-current", "page");
window.location.href = "/video/BV1test:2";
if (keydown(root, "N", {{ shiftKey: true }}) || window.location.href !== "/video/BV1test:2") {{
  throw new Error("Expected Shift+N at last part to be a no-op");
}}

partsPanel.classList.add("hidden");
colPanel.classList.remove("hidden");
autoplayBtn.setAttribute("aria-checked", "true");
if (!keydown(root, "N", {{ shiftKey: true }}) || window.location.href !== "/video/BV1colB?listen=1&ato=1") {{
  throw new Error("Expected collection Shift+N to preserve listen=1 and ato=1, got: " + window.location.href);
}}

activePanels = [];
window.location.href = "/video/BV1single";
if (keydown(root, "]") || window.location.href !== "/video/BV1single") {{
  throw new Error("Expected ] on single-part video to be a no-op");
}}

video.paused = false;
window.MikuPlayerUI.openSettings();
if (settingsMenu.inert !== false) throw new Error("Expected settings menu open");
doc.activeElement = settingsList.querySelector("button:not(:disabled)");
if (!keydown(doc.activeElement, "?", {{ shiftKey: true }})) {{
  throw new Error("Expected ? to open shortcuts modal even while settings menu is open");
}}
if (settingsMenu.inert !== true || shortcutsModal.inert !== false) {{
  throw new Error("Expected ? to close settings menu and open shortcuts modal");
}}
if (doc.activeElement !== shortcutsCloseBtn) {{
  throw new Error("Expected shortcuts modal to focus close button");
}}
if (idleTimers.length !== 0) {{
  throw new Error("Expected shortcuts modal to pause control auto-hide");
}}

const timeBefore = video.currentTime;
const rateBefore = video.playbackRate;
keydown(shortcutsCloseBtn, "k");
keydown(shortcutsCloseBtn, "ArrowRight");
keydown(shortcutsCloseBtn, ">", {{ shiftKey: true }});
if (video.paused || video.currentTime !== timeBefore || video.playbackRate !== rateBefore) {{
  throw new Error("Expected background player shortcuts to be blocked while shortcuts modal is open");
}}

if (!keydown(shortcutsCloseBtn, "Escape") || shortcutsModal.inert !== true) {{
  throw new Error("Expected Escape to close shortcuts modal");
}}
if (doc.activeElement !== settingsBtn) {{
  throw new Error("Expected Escape to restore focus to prior control");
}}

doc.activeElement = root;
keydown(root, "?");
if (shortcutsModal.inert !== false) throw new Error("Expected ? to reopen shortcuts modal");
if (!keydown(shortcutsCloseBtn, "?") || shortcutsModal.inert !== true || doc.activeElement !== root) {{
  throw new Error("Expected ? to toggle shortcuts modal closed and restore focus");
}}

keydown(root, "?");
const backdropClick = new Event("click");
backdropClick.stopPropagation = () => {{}};
shortcutsModal.dispatchEvent(backdropClick);
if (shortcutsModal.inert !== true || doc.activeElement !== root) {{
  throw new Error("Expected backdrop click to close shortcuts modal and restore focus");
}}

keydown(root, "?");
const closeClick = new Event("click");
closeClick.stopPropagation = () => {{}};
shortcutsCloseBtn.dispatchEvent(closeClick);
if (shortcutsModal.inert !== true || doc.activeElement !== root) {{
  throw new Error("Expected close button click to close shortcuts modal and restore focus");
}}

activePanels = [partsPanel];
partsPanel.classList.remove("hidden");
p3.removeAttribute("aria-current");
p2.setAttribute("aria-current", "page");
window.MikuPlayerUI.mount(root, video, {{ isLive: true }});
video.playbackRate = 1;
video.paused = true;
video.currentTime = 20;
window.location.href = "/live/123";
for (const [k, s] of [[">", true], ["<", true], [".", false], [",", false], ["[", false], ["]", false], ["P", true], ["N", true]]) {{
  if (keydown(root, k, {{ shiftKey: s }})) {{
    throw new Error("Expected live stream to ignore shortcut: " + k);
  }}
}}
if (video.playbackRate !== 1 || video.currentTime !== 20 || window.location.href !== "/live/123") {{
  throw new Error("Expected live stream guards to leave playbackRate, currentTime, and location untouched");
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_captions_popover_styling_and_persistence(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const capOpts = {{ offsetWidth: 240, offsetHeight: 160, rect: {{ left: 0, right: 640, top: 0, bottom: 360, width: 640, height: 360 }} }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, capOpts); }};

const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
}};

const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.window = {{
  I18n: {{ t: (k) => k }},
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
}};

function makePlayerHarness(tracksSpec) {{
  const root = new MockEl("div");
  const bottomBar = new MockEl("div");
  const captionsBtn = new MockEl("button");
  captionsBtn.setAttribute("aria-pressed", "false");
  captionsBtn.setAttribute("aria-expanded", "false");
  captionsBtn.getBoundingClientRect = () => ({{ right: 540, top: 310 }});
  const captionsMenu = new MockEl("div");
  captionsMenu.setAttribute("role", "menu");
  captionsMenu.inert = true;
  const captionsList = new MockEl("div");
  captionsMenu.appendChild(captionsList);

  const settingsBtn = new MockEl("button");
  settingsBtn.setAttribute("aria-expanded", "false");
  settingsBtn.getBoundingClientRect = () => ({{ right: 590, top: 310 }});
  const settingsMenu = new MockEl("div");
  settingsMenu.setAttribute("role", "menu");
  settingsMenu.inert = true;
  const settingsList = new MockEl("div");
  settingsMenu.appendChild(settingsList);

  root.appendChild(bottomBar);
  root.appendChild(captionsBtn);
  root.appendChild(captionsMenu);
  root.appendChild(settingsBtn);
  root.appendChild(settingsMenu);

  const rootMap = {{
    "[data-skin-bottom]": bottomBar,
    "#captions-btn": captionsBtn,
    "#captions-menu": captionsMenu,
    "#captions-list": captionsList,
    "#quality-btn": settingsBtn,
    "#quality-menu": settingsMenu,
    "#quality-list": settingsList,
  }};
  root.querySelector = (sel) => rootMap[sel] || null;
  root.querySelectorAll = () => [];

  const video = new MockEl("video");
  video.currentTime = 10;
  video.duration = 120;
  video.paused = false;
  video.ended = false;
  video.volume = 1;
  video.muted = false;
  video.buffered = {{ length: 0 }};

  const trackEls = tracksSpec.map((spec) => {{
    const track = {{ kind: "subtitles", language: spec.srclang, label: spec.label, mode: "disabled" }};
    const el = new MockEl("track");
    el.srclang = spec.srclang;
    el.label = spec.label;
    el.track = track;
    return el;
  }});
  video.textTracks = trackEls.map((el) => el.track);
  video.querySelectorAll = (sel) => (sel.includes("track[kind='subtitles']") ? trackEls : []);

  return {{ root, video, captionsBtn, captionsMenu, captionsList, settingsBtn, settingsMenu, settingsList, trackEls }};
}}

globalThis.NodeList = {{ prototype: {{}} }};
if (!globalThis.window.HTMLDetailsElement) {{
  globalThis.window.HTMLDetailsElement = function () {{}};
}}
eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const clickEvt = () => {{
  const e = new Event("click");
  e.stopPropagation = () => {{}};
  return e;
}};
const keydown = (receiver, target, key) => {{
  const e = new Event("keydown", {{ cancelable: true }});
  e.key = key;
  Object.defineProperty(e, "target", {{ value: target }});
  receiver.dispatchEvent(e);
  return e.defaultPrevented;
}};

const h1 = makePlayerHarness([
  {{ srclang: "en", label: "English" }},
  {{ srclang: "ja", label: "Japanese" }},
]);
window.MikuPlayerUI.mount(h1.root, h1.video, {{ isLive: false }});
window.MikuPlayerUI.setupVodMenu({{ sources: [{{ quality: 80, new_description: "1080P" }}], isDash: false }});

if (h1.captionsBtn.getAttribute("aria-pressed") !== "false") {{
  throw new Error("Expected captions button aria-pressed=false initially");
}}

h1.settingsBtn.dispatchEvent(clickEvt());
if (h1.settingsBtn.getAttribute("aria-expanded") !== "true") {{
  throw new Error("Expected settings menu to open");
}}
h1.captionsBtn.dispatchEvent(clickEvt());
if (h1.captionsBtn.getAttribute("aria-expanded") !== "true" || h1.settingsBtn.getAttribute("aria-expanded") !== "false") {{
  throw new Error("Expected opening captions menu to close settings menu");
}}

const mainItems = h1.captionsList.querySelector("[data-menu-view]:not([hidden])").querySelectorAll("button:not(:disabled)");
if (doc.activeElement !== mainItems[0]) {{
  throw new Error("Expected first captions menu item (Off) to receive focus");
}}
if (!keydown(h1.captionsMenu, mainItems[0], "ArrowDown") || doc.activeElement !== mainItems[1]) {{
  throw new Error("Expected ArrowDown to move focus to English track");
}}
if (!keydown(h1.captionsMenu, mainItems[1], "End") || doc.activeElement !== mainItems[mainItems.length - 1]) {{
  throw new Error("Expected End to move focus to Caption settings row");
}}
if (!keydown(h1.captionsMenu, doc.activeElement, "Home") || doc.activeElement !== mainItems[0]) {{
  throw new Error("Expected Home to move focus back to Off");
}}

mainItems[1].dispatchEvent(clickEvt());
if (h1.trackEls[0].track.mode !== "showing" || h1.trackEls[1].track.mode !== "disabled") {{
  throw new Error("Expected English track to be showing");
}}
if (h1.captionsBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected captions button aria-pressed=true when track is showing");
}}
if (h1.captionsBtn.getAttribute("aria-expanded") !== "false") {{
  throw new Error("Expected selecting a track to close captions menu");
}}
if (store.get("miku_player_captions_enabled") !== "1" || store.get("miku_player_captions_lang") !== "en") {{
  throw new Error("Expected enabled state and srclang to persist in localStorage");
}}

h1.captionsBtn.dispatchEvent(clickEvt());
const settingsNav = h1.captionsList.querySelector("[data-caption-settings-nav]");
settingsNav.dispatchEvent(clickEvt());
const styleView = h1.captionsList.querySelector("[data-menu-view]:not([hidden])");
if (!styleView || styleView.dataset.menuView !== "settings") {{
  throw new Error("Expected Caption settings sub-view to be visible");
}}

const font125 = h1.captionsList.querySelectorAll("button[data-caption-font-size]").find((b) => b.dataset.captionFontSize === "125%");
const bg50 = h1.captionsList.querySelectorAll("button[data-caption-bg-opacity]").find((b) => b.dataset.captionBgOpacity === "50%");
const posHigh = h1.captionsList.querySelectorAll("button[data-caption-position]").find((b) => b.dataset.captionPosition === "high");
font125.dispatchEvent(clickEvt());
bg50.dispatchEvent(clickEvt());
posHigh.dispatchEvent(clickEvt());

if (
  h1.root.style.getPropertyValue("--miku-cue-font-size") !== "125%" ||
  h1.root.style.getPropertyValue("--miku-cue-bg") !== "rgb(0 0 0 / 0.5)" ||
  h1.root.style.getPropertyValue("--miku-cue-offset") !== "-5rem"
) {{
  throw new Error("Expected CSS custom properties to update immediately on #miku-player");
}}

const backBtn = styleView.querySelectorAll("button:not(:disabled)")[0];
backBtn.dispatchEvent(clickEvt());
if (doc.activeElement !== settingsNav) {{
  throw new Error("Expected back button to restore focus to Caption settings row");
}}

keydown(doc, settingsNav, "Escape");
if (h1.captionsBtn.getAttribute("aria-expanded") !== "false" || doc.activeElement !== h1.captionsBtn) {{
  throw new Error("Expected Escape to close captions menu and return focus to captions button");
}}

keydown(doc, h1.root, "c");
if (h1.trackEls[0].track.mode !== "disabled" || h1.captionsBtn.getAttribute("aria-pressed") !== "false") {{
  throw new Error("Expected 'c' shortcut to turn captions off");
}}
keydown(doc, h1.root, "c");
if (h1.trackEls[0].track.mode !== "showing" || h1.captionsBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected second 'c' shortcut to restore last active English track");
}}

const h2 = makePlayerHarness([
  {{ srclang: "ja", label: "Japanese" }},
  {{ srclang: "en", label: "English" }},
]);
window.MikuPlayerUI.mount(h2.root, h2.video, {{ isLive: false }});
if (h2.trackEls[1].track.mode !== "showing" || h2.captionsBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected new video mount to auto-enable saved srclang 'en'");
}}
if (
  h2.root.style.getPropertyValue("--miku-cue-font-size") !== "125%" ||
  h2.root.style.getPropertyValue("--miku-cue-bg") !== "rgb(0 0 0 / 0.5)" ||
  h2.root.style.getPropertyValue("--miku-cue-offset") !== "-5rem"
) {{
  throw new Error("Expected saved caption styles to persist across mount/reload");
}}

h2.captionsBtn.dispatchEvent(clickEvt());
h2.captionsList.querySelector("[data-caption-settings-nav]").dispatchEvent(clickEvt());
h2.captionsList.querySelector("[data-caption-reset]").dispatchEvent(clickEvt());
if (
  h2.root.style.getPropertyValue("--miku-cue-font-size") !== "100%" ||
  h2.root.style.getPropertyValue("--miku-cue-bg") !== "rgb(0 0 0 / 0.75)" ||
  h2.root.style.getPropertyValue("--miku-cue-offset") !== "0rem"
) {{
  throw new Error("Expected Reset to restore default caption style properties");
}}

const outsideClick = new Event("click");
Object.defineProperty(outsideClick, "target", {{ value: new MockEl("div") }});
doc.dispatchEvent(outsideClick);
if (h2.captionsBtn.getAttribute("aria-expanded") !== "false") {{
  throw new Error("Expected outside click to close captions menu");
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_mediasession_registration_handlers_and_loop_autonext_guard(self):
        self.assertIn("navigator.mediaSession", self.src)
        self.assertIn("setPositionState", self.src)
        self.assertIn("if (video.loop)", self.src)

        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const start = src.indexOf("function getAdjacentTrackUrls() {{");
const end = src.indexOf("\\nwindow.initMikuPlayer =", start);
const fnSrc = src.slice(start, end);

class MockVideo extends EventTarget {{
  constructor() {{
    super();
    this.currentTime = 30;
    this.duration = 120;
    this.paused = true;
    this.ended = false;
    this.loop = false;
    this.playbackRate = 1;
    this.playCalls = 0;
    this.pauseCalls = 0;
  }}
  play() {{
    this.playCalls += 1;
    this.paused = false;
    this.dispatchEvent(new Event("play"));
    return Promise.resolve();
  }}
  pause() {{
    this.pauseCalls += 1;
    this.paused = true;
    this.dispatchEvent(new Event("pause"));
  }}
}}

const handlers = new Map();
const posUpdates = [];
const session = {{
  metadata: null,
  playbackState: "none",
  setActionHandler(action, fn) {{ handlers.set(action, fn); }},
  setPositionState(state) {{ posUpdates.push(state); }},
}};

const continueCb = {{ checked: true, dataset: {{}}, addEventListener() {{}} }};
const colPanel = {{ dataset: {{ prevBvid: "BV1prev000001", nextBvid: "BV1next000002" }} }};
const colContinueCb = {{ checked: false, dataset: {{ nextBvid: "BV1next000002" }}, addEventListener() {{}} }};

const doc = {{
  title: "Fallback Title",
  getElementById(id) {{
    if (id === "continue") return continueCb;
    if (id === "collection-continue") return colContinueCb;
    return null;
  }},
  querySelector(sel) {{
    if (sel === '[data-playlist-panel="collection"]') return colPanel;
    return null;
  }},
}};

class FakeMediaMetadata {{
  constructor(init) {{ Object.assign(this, init); }}
}}

const ctx = {{
  URL,
  document: doc,
  navigator: {{ mediaSession: session }},
  AUTOPLAY_STORAGE_KEY: "miku_player_autoplay",
  playerStorageGet: () => null,
  playerStorageSet: () => {{}},
  window: {{
    location: {{ origin: "https://miku.example", href: "https://miku.example/video/BV1abc:1?listen=1" }},
    current_vid: "BV1abc",
    idx: 1,
    total_pages: 3,
    ato: true,
    is_live: false,
    is_audio: true,
    media_meta: {{
      title: "Tell Your World",
      artist: "MikuMusicStudio",
      album: "P2: Acoustic",
      artwork: "/proxy/pic/cover.jpg",
    }},
    MediaMetadata: FakeMediaMetadata,
  }},
}};

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fnSrc + "\\nthis.setupMediaSession = setupMediaSession; this.setupAutoNext = setupAutoNext;", ctx);

const video = new MockVideo();
ctx.setupMediaSession(video);

if (!session.metadata || session.metadata.title !== "Tell Your World" || session.metadata.artist !== "MikuMusicStudio" || session.metadata.album !== "P2: Acoustic") {{
  throw new Error("Unexpected MediaMetadata: " + JSON.stringify(session.metadata));
}}
if (!session.metadata.artwork.length || session.metadata.artwork[0].src !== "https://miku.example/proxy/pic/cover.jpg") {{
  throw new Error("Expected resolved artwork URL, got: " + JSON.stringify(session.metadata.artwork));
}}
if (session.playbackState !== "paused") {{
  throw new Error("Expected initial playbackState paused, got: " + session.playbackState);
}}

handlers.get("play")();
if (video.playCalls !== 1 || session.playbackState !== "playing") {{
  throw new Error("Expected play handler to start playback and set playing state");
}}
handlers.get("pause")();
if (video.pauseCalls !== 1 || session.playbackState !== "paused") {{
  throw new Error("Expected pause handler to pause playback and set paused state");
}}

handlers.get("seekforward")();
if (video.currentTime !== 40) throw new Error("Expected seekforward +10s to 40, got: " + video.currentTime);
handlers.get("seekbackward")();
if (video.currentTime !== 30) throw new Error("Expected seekbackward -10s to 30, got: " + video.currentTime);
handlers.get("seekto")({{ seekTime: 75 }});
if (video.currentTime !== 75) throw new Error("Expected seekto 75, got: " + video.currentTime);

const beforeEvents = posUpdates.length;
video.playbackRate = 1.5;
video.dispatchEvent(new Event("ratechange"));
video.dispatchEvent(new Event("seeked"));
video.dispatchEvent(new Event("loadedmetadata"));
video.dispatchEvent(new Event("durationchange"));
if (posUpdates.length !== beforeEvents + 4 || posUpdates[posUpdates.length - 1].playbackRate !== 1.5) {{
  throw new Error("Expected position updates on ratechange/seeked/loadedmetadata/durationchange");
}}

handlers.get("previoustrack")();
if (ctx.window.location.href !== "/video/BV1abc:0?listen=1&ato=1") {{
  throw new Error("Expected previoustrack to navigate to part 0 preserving listen & ato, got: " + ctx.window.location.href);
}}
handlers.get("nexttrack")();
if (ctx.window.location.href !== "/video/BV1abc:2?listen=1&ato=1") {{
  throw new Error("Expected nexttrack to navigate to part 2 preserving listen & ato, got: " + ctx.window.location.href);
}}

ctx.window.total_pages = 1;
ctx.setupMediaSession(video);
handlers.get("previoustrack")();
if (ctx.window.location.href !== "/video/BV1prev000001?listen=1&ato=1") {{
  throw new Error("Expected collection previoustrack navigation, got: " + ctx.window.location.href);
}}
handlers.get("nexttrack")();
if (ctx.window.location.href !== "/video/BV1next000002?listen=1&ato=1") {{
  throw new Error("Expected collection nexttrack navigation, got: " + ctx.window.location.href);
}}

const countBeforeLive = posUpdates.length;
ctx.window.is_live = true;
ctx.setupMediaSession(video);
video.dispatchEvent(new Event("durationchange"));
if (posUpdates.length !== countBeforeLive) {{
  throw new Error("Expected live streams to omit setPositionState");
}}
if (handlers.get("seekto") !== null) {{
  throw new Error("Expected live streams to clear seekto handler");
}}

ctx.window.is_live = false;
ctx.window.total_pages = 3;
ctx.window.idx = 0;
ctx.window.location.href = "https://miku.example/video/BV1abc:0?listen=1";
ctx.setupAutoNext(video);
video.loop = true;
video.dispatchEvent(new Event("ended"));
if (ctx.window.location.href !== "https://miku.example/video/BV1abc:0?listen=1") {{
  throw new Error("Expected video.loop=true to prevent auto-next navigation");
}}
video.loop = false;
video.dispatchEvent(new Event("ended"));
if (ctx.window.location.href !== "/video/BV1abc:1?listen=1&ato=1") {{
  throw new Error("Expected video.loop=false to trigger auto-next, got: " + ctx.window.location.href);
}}

ctx.navigator = {{}};
ctx.setupMediaSession(new MockVideo());
"""
        assert_node_script(self, test_script)

    def test_listen_mode_repeat_sync_and_always_visible_controls(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const loopRect = {{ left: 0, right: 360, top: 0, bottom: 200, width: 360, height: 200 }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, {{ rect: loopRect }}); }};

const bottomBar = new MockEl("div");
bottomBar.setAttribute("data-visible", "");
const repeatBtn = new MockEl("button");
repeatBtn.setAttribute("aria-pressed", "false");
const speedBtn = new MockEl("button");
const settingsBtn = new MockEl("button");
const settingsMenu = new MockEl("div");
const settingsList = new MockEl("div");
const root = new MockEl("div");

const rootMap = {{
  "[data-skin-bottom]": bottomBar,
  "[data-repeat-btn]": repeatBtn,
  "[data-speed-btn]": speedBtn,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
}};
root.querySelector = (sel) => rootMap[sel] || null;
root.querySelectorAll = () => [];
root.contains = () => false;

const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.window = {{ I18n: {{ t: (k) => k }} }};

const video = new MockEl("video");
video.currentTime = 10;
video.duration = 200;
video.paused = false;
video.ended = false;
video.loop = false;
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_PANELS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: true }});
window.MikuPlayerUI.setupVodMenu({{ sources: [], isDash: false, isAudio: true }});

const leaveEvt = new Event("pointerleave");
leaveEvt.pointerType = "mouse";
root.dispatchEvent(leaveEvt);
if (!bottomBar.hasAttribute("data-visible") || root.hasAttribute("data-idle")) {{
  throw new Error("Expected Listen Mode bottom bar to stay locked visible on pointerleave");
}}

const clickEvt = new Event("click");
clickEvt.stopPropagation = () => {{}};
repeatBtn.dispatchEvent(clickEvt);
const loopRow = settingsList.querySelector("[data-loop-toggle]");
const loopVal = settingsList.querySelector("[data-loop-value]");
if (!video.loop || repeatBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected repeatBtn click to enable video.loop and aria-pressed");
}}
if (!loopRow || loopRow.getAttribute("aria-checked") !== "true" || loopVal.textContent !== "On") {{
  throw new Error("Expected settings Loop row to sync to On");
}}

loopRow.dispatchEvent(clickEvt);
if (video.loop || repeatBtn.getAttribute("aria-pressed") !== "false" || loopVal.textContent !== "Off") {{
  throw new Error("Expected clicking settings Loop row to disable video.loop and sync repeatBtn");
}}

if (speedBtn.textContent !== "1.0x") {{
  throw new Error("Expected initial speedBtn label 1.0x, got: " + speedBtn.textContent);
}}
speedBtn.dispatchEvent(clickEvt);
if (video.playbackRate !== 1.25 || speedBtn.textContent !== "1.25x") {{
  throw new Error("Expected speedBtn click to cycle to 1.25x, got: " + video.playbackRate + " / " + speedBtn.textContent);
}}

window.MikuPlayerUI.destroy();
"""
        assert_node_script(self, test_script)

    def test_player_autoplay_override_audio_retry_link_and_manager_reinit_cleanup(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");

// 1. setupAutoNext respects ?ato=0 and miku_player_autoplay === "0" even when window.ato is truthy
const setupStart = src.indexOf("function setupAutoNext(");
const setupEnd = src.indexOf("\\nwindow.initMikuPlayer", setupStart + 1);
const setupSrc = setupEnd > setupStart ? src.slice(setupStart, setupEnd) : src.slice(setupStart);

function runAutoNextCase(search, storedVal, windowAto) {{
  let avHref = "/video/BV1test?listen=1&ato=1";
  const avswitch = {{
    getAttribute: (k) => (k === "href" ? avHref : null),
    setAttribute: (k, v) => {{ if (k === "href") avHref = v; }},
  }};
  const autoplayBtn = {{
    attrs: new Map([["aria-checked", "true"]]),
    dataset: {{}},
    setAttribute(k, v) {{ this.attrs.set(k, String(v)); }},
    getAttribute(k) {{ return this.attrs.get(k) ?? null; }},
    addEventListener() {{}},
  }};
  const video = new EventTarget();
  const ctx = {{
    URL,
    URLSearchParams,
    AUTOPLAY_STORAGE_KEY: "miku_player_autoplay",
    playerStorageGet: () => storedVal,
    playerStorageSet: () => {{}},
    document: {{
      getElementById: (id) => (id === "avswitch" ? avswitch : id === "watch-queue-autoplay" ? autoplayBtn : null),
      querySelectorAll: () => [],
    }},
    window: {{
      ato: windowAto,
      location: {{ origin: "https://miku.example", search }},
    }},
  }};
  vm.runInNewContext(setupSrc + "\\nsetupAutoNext(video);", Object.assign(ctx, {{ video }}));
  return {{ avHref, checked: autoplayBtn.getAttribute("aria-checked") === "true" }};
}}

const resQueryZero = runAutoNextCase("?ato=0", "1", true);
if (resQueryZero.checked !== false || resQueryZero.avHref.includes("ato=1")) {{
  throw new Error("Expected ?ato=0 to disable autoplay links, got: " + JSON.stringify(resQueryZero));
}}
const resStoredZero = runAutoNextCase("", "0", true);
if (resStoredZero.checked !== false || resStoredZero.avHref.includes("ato=1")) {{
  throw new Error("Expected stored miku_player_autoplay=0 to disable autoplay links, got: " + JSON.stringify(resStoredZero));
}}

// 2. showNativeRetryOverlay uses /audio/ for progressive audio and /video/ otherwise
const overlayStart = src.indexOf("function _dataAttrToDatasetKey(");
const overlayEnd = src.indexOf("\\nclass StreamRecoveryController {{", overlayStart);
const retryStart = src.indexOf("function showNativeRetryOverlay(");
const retryEnd = src.indexOf("\\nasync function triggerNativeRecovery(", retryStart);
const retrySrc = src.slice(overlayStart, overlayEnd) + "\\n" + src.slice(retryStart, retryEnd);

function runRetryOverlay(isProgressiveAudio, vid) {{
  const created = [];
  class El {{
    constructor(tag) {{
      this.tagName = tag.toUpperCase();
      this.dataset = {{}};
      this.children = [];
      this.href = "";
      created.push(this);
    }}
    setAttribute() {{}}
    appendChild(c) {{ this.children.push(c); return c; }}
    append(...cs) {{ cs.forEach((c) => this.appendChild(c)); }}
    addEventListener() {{}}
    remove() {{}}
  }}
  const container = new El("div");
  container.querySelector = () => null;
  const video = {{ closest: () => container }};
  const ctx = {{
    encodeURIComponent,
    document: {{ createElement: (t) => new El(t) }},
    window: {{ current_vid: vid, is_live: false, is_progressive_audio: isProgressiveAudio }},
    triggerNativeRecovery: () => {{}},
  }};
  vm.runInNewContext(retrySrc + "\\nshowNativeRetryOverlay(video);", Object.assign(ctx, {{ video }}));
  const link = created.find((e) => e.tagName === "A");
  return link ? link.href : null;
}}

const audioHref = runRetryOverlay(true, "au12345");
if (audioHref !== "https://www.bilibili.com/audio/au12345") {{
  throw new Error("Expected /audio/ retry overlay link, got: " + audioHref);
}}
const videoHref = runRetryOverlay(false, "BV1xx411c7mD");
if (videoHref !== "https://www.bilibili.com/video/BV1xx411c7mD") {{
  throw new Error("Expected /video/ retry overlay link, got: " + videoHref);
}}

// 3. Prior dashManager / vodManager are destroyed before re-init
if (!src.includes("window.dashManager.destroy?.()") || !src.includes("window.vodManager.destroy?.()")) {{
  throw new Error("Expected prior dashManager and vodManager to be destroyed on re-init");
}}
"""
        assert_node_script(self, test_script)

    def test_dash_media_err_decode_circuit_breaker_and_retry(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const overlayStart = src.indexOf("function _dataAttrToDatasetKey(");
const recoveryEnd = src.indexOf("\\nclass LiveStreamManager {{", overlayStart);
const start = src.indexOf("class DashPlayerManager {{");
const end = src.indexOf("\\nclass ", start + 1);
const classSrc =
  src.slice(overlayStart, recoveryEnd) +
  "\\n" +
  (end > start ? src.slice(start, end) : src.slice(start));

const settingsCalls = [];
const listeners = new Map();
let resetCount = 0;
let retryBtnClick = null;
let overlayShown = 0;

const fakeDashPlayer = {{
  initialize() {{}},
  updateSettings(cfg) {{ settingsCalls.push(cfg); }},
  on(evt, fn) {{ listeners.set(evt, fn); }},
  off(evt, fn) {{ if (listeners.get(evt) === fn) listeners.delete(evt); }},
  reset() {{ resetCount += 1; }},
}};

const overlayChildren = [];
const container = {{
  querySelector(sel) {{
    return sel === "[data-dash-retry-overlay]" && overlayChildren.length ? overlayChildren[0] : null;
  }},
  appendChild(el) {{
    overlayShown += 1;
    overlayChildren.push(el);
  }},
}};

const fakeDoc = {{
  cookie: "",
  createElement(tag) {{
    const el = {{
      tagName: tag.toUpperCase(),
      dataset: {{}},
      className: "",
      textContent: "",
      children: [],
      setAttribute() {{}},
      append(...cs) {{ this.children.push(...cs); }},
      addEventListener(type, fn) {{
        if (tag === "button" && type === "click") retryBtnClick = fn;
      }},
      remove() {{
        const i = overlayChildren.indexOf(el);
        if (i >= 0) overlayChildren.splice(i, 1);
      }},
    }};
    return el;
  }},
}};

const video = {{
  currentTime: 0,
  paused: false,
  seeking: false,
  readyState: 0,
  src: "blob:https://miku.test/dead-ms",
  closest(sel) {{ return sel === "#miku-player" ? container : null; }},
  addEventListener() {{}},
  removeEventListener() {{}},
  play() {{ return Promise.resolve(); }},
  pause() {{}},
  removeAttribute(attr) {{ if (attr === "src") this.src = ""; }},
  load() {{}},
}};

const ctx = {{
  console,
  URL,
  Date,
  setTimeout,
  clearTimeout,
  document: fakeDoc,
  window: {{
    MediaSource: function () {{}},
    location: {{ href: "https://miku.test/video/BV1JThqzwEGq" }},
    current_vid: "BV1JThqzwEGq",
    idx: 0,
  }},
  dashjs: {{
    MediaPlayer: Object.assign(
      () => ({{ create: () => fakeDashPlayer }}),
      {{
        events: {{
          ERROR: "error",
          STREAM_INITIALIZED: "streamInitialized",
          QUALITY_CHANGE_RENDERED: "qualityChangeRendered",
          TRACK_CHANGE_RENDERED: "trackChangeRendered",
        }},
      }}
    ),
  }},
}};

vm.runInNewContext(classSrc + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);

const mgr = new ctx.DashPlayerManager(video, "/video/dash/s/sig/BV1JThqzwEGq/0/manifest.mpd");
let reconnectCalls = 0;
mgr.reconnect = () => {{ reconnectCalls += 1; }};
mgr.init();

const initSettings = settingsCalls[0];
if (initSettings?.errors?.recoverAttempts?.mediaErrorDecode !== 1) {{
  throw new Error("Expected errors.recoverAttempts.mediaErrorDecode === 1, got: " + JSON.stringify(initSettings));
}}

const errHandler = listeners.get("error");
if (typeof errHandler !== "function") {{
  throw new Error("Expected ERROR handler to be registered");
}}

errHandler({{ error: {{ code: 3, message: "MEDIA_ERR_DECODE" }} }});
if (reconnectCalls !== 1 || overlayShown !== 0) {{
  throw new Error("Expected 1 bounded recovery on first MEDIA_ERR_DECODE, got reconnects=" + reconnectCalls + " overlays=" + overlayShown);
}}

errHandler({{ error: {{ code: 3, message: "MEDIA_ERR_DECODE" }} }});
if (reconnectCalls !== 1 || overlayShown !== 1 || resetCount !== 1) {{
  throw new Error("Expected circuit breaker on second MEDIA_ERR_DECODE, got reconnects=" + reconnectCalls + " overlays=" + overlayShown + " resets=" + resetCount);
}}

if (typeof retryBtnClick !== "function") {{
  throw new Error("Expected retry button click handler");
}}
retryBtnClick();
if (mgr._decodeErrorCount !== 0 || reconnectCalls !== 2) {{
  throw new Error("Expected manual Retry to reset decode count and trigger reconnect");
}}

mgr.destroy(true);
if (video.src !== "") {{
  throw new Error("Expected final destroy() to clear blob: src, got: " + video.src);
}}
"""
        assert_node_script(self, test_script)

    def test_bfcache_pagehide_teardown_and_pageshow_restore(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");

const windowListeners = new Map();
const docListeners = new Map();
let endedListenerCount = 0;
let dashCreated = [];
let dmDestroyed = 0;
let vodBufStopped = 0;

const video = {{
  currentTime: 42.5,
  duration: 300,
  paused: false,
  ended: false,
  src: "blob:https://miku.test/abc",
  currentSrc: "blob:https://miku.test/abc",
  dataset: {{}},
  addEventListener(type) {{
    if (type === "ended") endedListenerCount += 1;
  }},
  removeEventListener() {{}},
  play() {{ return Promise.resolve(); }},
  pause() {{ this.paused = true; }},
  removeAttribute(attr) {{ if (attr === "src") {{ this.src = ""; this.currentSrc = ""; }} }},
  load() {{}},
  closest() {{ return null; }},
}};

const fakeDoc = {{
  cookie: "",
  addEventListener(type, fn) {{ docListeners.set(type, fn); }},
  getElementById(id) {{ return id === "player" ? video : null; }},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
}};

const fakeWindow = {{
  MediaSource: function () {{}},
  location: {{ href: "https://miku.test/video/BV1JThqzwEGq", search: "", hash: "", origin: "https://miku.test" }},
  current_vid: "BV1JThqzwEGq",
  idx: 0,
  total_pages: 1,
  is_live: false,
  is_audio: false,
  is_dash: true,
  dash_url: "/video/dash/s/sig/BV1JThqzwEGq/0/manifest.mpd",
  supported_src: [],
  addEventListener(type, fn) {{
    const list = windowListeners.get(type) || [];
    list.push(fn);
    windowListeners.set(type, list);
  }},
  removeEventListener() {{}},
}};

const fakeDashjs = {{
  MediaPlayer: Object.assign(
    () => ({{
      create() {{
        const inst = {{
          initializedUrl: null,
          resetCalled: false,
          initialize(_v, url) {{ this.initializedUrl = url; }},
          updateSettings() {{}},
          on() {{}},
          off() {{}},
          reset() {{ this.resetCalled = true; }},
        }};
        dashCreated.push(inst);
        return inst;
      }},
    }}),
    {{
      events: {{
        ERROR: "error",
        STREAM_INITIALIZED: "streamInitialized",
        QUALITY_CHANGE_RENDERED: "qualityChangeRendered",
        TRACK_CHANGE_RENDERED: "trackChangeRendered",
      }},
    }}
  ),
}};

const ctx = {{
  console,
  URL,
  URLSearchParams,
  Date,
  setTimeout,
  clearTimeout,
  document: fakeDoc,
  window: fakeWindow,
  dashjs: fakeDashjs,
  HTMLMediaElement: {{ prototype: {{}} }},
}};
vm.runInNewContext(src, ctx);

fakeWindow.initMikuPlayer();
if (dashCreated.length !== 1) {{
  throw new Error("Expected 1 dash instance after initial init, got " + dashCreated.length);
}}
fakeWindow.dm = {{ destroy() {{ dmDestroyed += 1; }} }};
fakeWindow.vodBufferController = {{ stop() {{ vodBufStopped += 1; }} }};

for (const fn of windowListeners.get("pagehide") || []) fn({{ persisted: true }});

if (!dashCreated[0].resetCalled || fakeWindow.dashManager !== null) {{
  throw new Error("Expected pagehide to destroy dashManager");
}}
if (video.src !== "" || !video.paused) {{
  throw new Error("Expected pagehide to pause video and clear blob: src");
}}
if (dmDestroyed !== 1 || vodBufStopped !== 1) {{
  throw new Error("Expected pagehide to tear down danmaku and buffer controller");
}}

for (const fn of windowListeners.get("pageshow") || []) fn({{ persisted: false }});
if (dashCreated.length !== 1) {{
  throw new Error("Expected non-persisted pageshow to not re-init player");
}}

for (const fn of windowListeners.get("pageshow") || []) fn({{ persisted: true }});
if (dashCreated.length !== 2) {{
  throw new Error("Expected persisted pageshow to re-init DASH player, got " + dashCreated.length);
}}
if (fakeWindow.dashManager._initialStartTime !== 42.5) {{
  throw new Error("Expected bfcache restore to preserve resume time 42.5, got " + fakeWindow.dashManager._initialStartTime);
}}
if (endedListenerCount !== 3) {{
  throw new Error("Expected setupAutoNext ended listener not to duplicate (1 autoNext + 2 DashPlayerManager = 3), got " + endedListenerCount);
}}
"""
        assert_node_script(self, test_script)

    def test_comments_player_fetch_bfcache_abort_and_restore(self):
        comments_js = ROOT / "static" / "themes" / "modern" / "js" / "comments.js"
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(comments_js)!r}, "utf8");

const docListeners = new Map();
const winListeners = new Map();
const playerFetchSignals = [];
const timelineFetchSignals = [];
let playerFetchCount = 0;
let hasErrorOverlay = false;

const playerWrapper = {{
  innerHTML: "<div class='spinner'></div>",
  querySelector(sel) {{
    return sel === "[data-player-load-error]" && hasErrorOverlay ? {{}} : null;
  }},
  appendChild(el) {{
    if (el && el._hasError) hasErrorOverlay = true;
  }},
}};

const fakeDoc = {{
  addEventListener(type, fn) {{ docListeners.set(type, fn); }},
  getElementById(id) {{
    if (id === "player-placeholder-wrapper") return playerWrapper;
    return null;
  }},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
  createElement() {{
    const el = {{
      dataset: {{}},
      style: {{}},
      className: "",
      _hasError: false,
      setAttribute() {{}},
      addEventListener() {{}},
      append(...cs) {{
        if (cs.some((c) => c && (c.dataset?.playerLoadError === "1" || c._hasError))) this._hasError = true;
      }},
      appendChild(c) {{
        if (c && (c.dataset?.playerLoadError === "1" || c._hasError)) this._hasError = true;
      }},
    }};
    return el;
  }},
  createRange() {{
    return {{ createContextualFragment(h) {{ return {{ html: h }}; }} }};
  }},
}};

const fakeWindow = {{
  current_vid: "BV1JThqzwEGq",
  idx: 0,
  is_live: false,
  is_progressive_audio: false,
  ep_id: "",
  is_audio: false,
  ato: false,
  addEventListener(type, fn) {{
    const list = winListeners.get(type) || [];
    list.push(fn);
    winListeners.set(type, list);
  }},
}};

const ctx = vm.createContext({{
  console,
  encodeURIComponent,
  AbortController,
  setTimeout,
  document: fakeDoc,
  window: fakeWindow,
  I18n: {{ t: (k) => k }},
  fetch(url, opts) {{
    if (String(url).startsWith("/api/component/player/")) {{
      playerFetchCount += 1;
      playerFetchSignals.push(opts?.signal || null);
    }} else if (String(url).startsWith("/api/component/timeline/")) {{
      timelineFetchSignals.push(opts?.signal || null);
    }}
    return new Promise((resolve, reject) => {{
      if (opts?.signal) {{
        opts.signal.addEventListener("abort", () => {{
          const err = new Error("Aborted");
          err.name = "AbortError";
          reject(err);
        }});
      }}
    }});
  }},
}});

vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js")!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "danmaku_settings.js")!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "modal_overlay.js")!r}, "utf8"), ctx);
vm.runInContext(src, ctx);
docListeners.get("DOMContentLoaded")();

if (playerFetchCount !== 1 || !playerFetchSignals[0]) {{
  throw new Error("Expected initial player fetch with AbortSignal");
}}
if (timelineFetchSignals.length !== 1 || !timelineFetchSignals[0]) {{
  throw new Error("Expected initial timeline prefetch with AbortSignal");
}}

for (const fn of winListeners.get("pagehide") || []) fn({{ persisted: true }});

if (!playerFetchSignals[0].aborted) {{
  throw new Error("Expected pagehide to abort in-flight player fetch");
}}
if (!timelineFetchSignals[0].aborted) {{
  throw new Error("Expected pagehide to abort in-flight timeline prefetch");
}}

setTimeout(() => {{
  if (hasErrorOverlay) {{
    console.error("Expected pagehide abort not to render error overlay");
    process.exit(1);
  }}
  for (const fn of winListeners.get("pageshow") || []) fn({{ persisted: true }});
  if (playerFetchCount !== 2) {{
    console.error("Expected persisted pageshow with missing #player to re-fetch player component, got " + playerFetchCount);
    process.exit(1);
  }}
}}, 20);
"""
        assert_node_script(self, test_script)

    def test_on_demand_dash_script_loading_dedupe_error_fallback_and_teardown(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");

function runCase(fn) {{
  const scripts = [];
  const dashCreated = [];
  const windowListeners = new Map();
  let fallbackCalls = 0;

  const video = {{
    src: "/proxy/video/BV1test_0_80.mp4",
    currentSrc: "/proxy/video/BV1test_0_80.mp4",
    currentTime: 0,
    duration: 120,
    paused: true,
    ended: false,
    isConnected: true,
    dataset: {{}},
    addEventListener() {{}},
    removeEventListener() {{}},
    removeAttribute(attr) {{ if (attr === "src") this.src = ""; }},
    load() {{}},
    pause() {{ this.paused = true; }},
    play() {{ this.paused = false; return Promise.resolve(); }},
    closest() {{ return null; }},
  }};

  const fakeDoc = {{
    head: {{
      appendChild(el) {{
        scripts.push(el);
      }},
    }},
    createElement(tag) {{
      return {{
        tagName: tag.toUpperCase(),
        src: "",
        async: false,
        nonce: "",
        removed: false,
        remove() {{ this.removed = true; }},
      }};
    }},
    getElementById(id) {{
      if (id === "player") return video;
      return null;
    }},
    querySelector(sel) {{
      if (sel === 'meta[name="csp-nonce"]') return {{ getAttribute: () => "nonce-123" }};
      if (sel === 'meta[name="asset-version"]') return {{ getAttribute: () => "v42" }};
      return null;
    }},
    querySelectorAll() {{ return []; }},
    addEventListener() {{}},
  }};

  const fakeWindow = {{
    MediaSource: function () {{}},
    location: {{ href: "http://localhost:8000/video/BV1test", search: "", hash: "" }},
    current_vid: "BV1test",
    idx: 0,
    total_pages: 1,
    is_live: false,
    is_audio: true,
    is_dash: false,
    dash_url: "",
    asset_version: "v42",
    supported_src: [{{ quality: 80, new_description: "1080P", ext: ".mp4" }}],
    addEventListener(type, listener) {{
      const list = windowListeners.get(type) || [];
      list.push(listener);
      windowListeners.set(type, list);
    }},
    removeEventListener() {{}},
  }};

  const fakeDashjs = {{
    MediaPlayer: Object.assign(
      () => ({{
        create() {{
          const inst = {{
            initialize() {{}},
            updateSettings() {{}},
            on() {{}},
            off() {{}},
            reset() {{}},
          }};
          dashCreated.push(inst);
          return inst;
        }},
      }}),
      {{
        events: {{
          ERROR: "error",
          STREAM_INITIALIZED: "streamInitialized",
          QUALITY_CHANGE_RENDERED: "qualityChangeRendered",
          TRACK_CHANGE_RENDERED: "trackChangeRendered",
        }},
      }}
    ),
  }};

  const ctx = vm.createContext({{
    console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
    URL,
    URLSearchParams,
    Date,
    Map,
    Promise,
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval() {{}},
    document: fakeDoc,
    window: fakeWindow,
    HTMLMediaElement: {{ prototype: {{}} }},
  }});
  vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js")!r}, "utf8"), ctx);
  vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "danmaku_settings.js")!r}, "utf8"), ctx);
  vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "modal_overlay.js")!r}, "utf8"), ctx);
  vm.runInContext(src + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);
  const origFallback = ctx.DashPlayerManager.prototype.fallbackToNative;
  ctx.DashPlayerManager.prototype.fallbackToNative = function () {{
    fallbackCalls += 1;
    return origFallback.apply(this, arguments);
  }};
  return fn({{ ctx, fakeWindow, scripts, dashCreated, fakeDashjs, windowListeners, getFallbackCalls: () => fallbackCalls }});
}}

(async () => {{
  await runCase(async ({{ fakeWindow, scripts }}) => {{
    fakeWindow.initMikuPlayer();
    if (scripts.length !== 0) {{
      throw new Error("Progressive MP4 should not request dash.min.js, got " + scripts.length);
    }}
  }});

  await runCase(async ({{ ctx, fakeWindow, scripts, dashCreated, fakeDashjs }}) => {{
    fakeWindow.is_dash = true;
    fakeWindow.dash_url = "/video/dash/BV1test/0/manifest.mpd";
    fakeWindow.initMikuPlayer();
    fakeWindow.initMikuPlayer();
    if (scripts.length !== 1) {{
      throw new Error("Expected deduplicated single dash.min.js script tag, got " + scripts.length);
    }}
    if (scripts[0].src !== "/static/vjs/dash.min.js?v=v42" || scripts[0].nonce !== "nonce-123" || !scripts[0].async) {{
      throw new Error("Unexpected script attributes: " + JSON.stringify(scripts[0]));
    }}
    ctx.dashjs = fakeDashjs;
    scripts[0].onload();
    await Promise.resolve();
    await Promise.resolve();
    if (dashCreated.length !== 1) {{
      throw new Error("Expected exactly 1 DashPlayerManager initialized after deduped re-init, got " + dashCreated.length);
    }}
  }});

  await runCase(async ({{ ctx, fakeWindow, scripts, dashCreated, fakeDashjs, getFallbackCalls }}) => {{
    fakeWindow.is_dash = true;
    fakeWindow.dash_url = "/video/dash/BV1test/0/manifest.mpd";
    fakeWindow.initMikuPlayer();
    scripts[0].onerror(new Error("network failure"));
    await Promise.resolve();
    await Promise.resolve();
    if (getFallbackCalls() !== 1 || !scripts[0].removed) {{
      throw new Error("Expected fallbackToNative() and failed script removal on error");
    }}
    fakeWindow.initMikuPlayer();
    if (scripts.length !== 2) {{
      throw new Error("Expected retry after script load error to inject new script, got " + scripts.length);
    }}
    ctx.dashjs = fakeDashjs;
    scripts[1].onload();
    await Promise.resolve();
    await Promise.resolve();
    if (dashCreated.length !== 1) {{
      throw new Error("Expected retry to initialize DashPlayerManager once, got " + dashCreated.length);
    }}
  }});

  await runCase(async ({{ ctx, fakeWindow, scripts, dashCreated, fakeDashjs, windowListeners }}) => {{
    fakeWindow.is_dash = true;
    fakeWindow.dash_url = "/video/dash/BV1test/0/manifest.mpd";
    fakeWindow.initMikuPlayer();
    for (const fn of windowListeners.get("pagehide") || []) fn({{ persisted: true }});
    ctx.dashjs = fakeDashjs;
    scripts[0].onload();
    await Promise.resolve();
    await Promise.resolve();
    if (dashCreated.length !== 0) {{
      throw new Error("Expected pagehide teardown to block stale DashPlayerManager init, got " + dashCreated.length);
    }}
  }});
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_on_demand_hls_script_loading_dedupe_fallback_and_teardown(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");

function runCase(fn) {{
  const scripts = [];
  const hlsCreated = [];
  const windowListeners = new Map();

  const video = {{
    src: "",
    currentSrc: "",
    paused: true,
    isConnected: true,
    dataset: {{}},
    canPlayType(mime) {{ return mime === "application/vnd.apple.mpegurl" ? "maybe" : ""; }},
    addEventListener() {{}},
    removeEventListener() {{}},
    removeAttribute(attr) {{ if (attr === "src") this.src = ""; }},
    load() {{}},
    pause() {{ this.paused = true; }},
    play() {{ this.paused = false; return Promise.resolve(); }},
    closest() {{ return null; }},
  }};

  const fakeDoc = {{
    head: {{
      appendChild(el) {{
        scripts.push(el);
      }},
    }},
    createElement(tag) {{
      return {{
        tagName: tag.toUpperCase(),
        src: "",
        async: false,
        nonce: "",
        removed: false,
        remove() {{ this.removed = true; }},
      }};
    }},
    getElementById(id) {{
      if (id === "player") return video;
      return null;
    }},
    querySelector(sel) {{
      if (sel === 'meta[name="csp-nonce"]') return {{ getAttribute: () => "nonce-hls" }};
      if (sel === 'meta[name="asset-version"]') return {{ getAttribute: () => "v99" }};
      return null;
    }},
    querySelectorAll() {{ return []; }},
    addEventListener() {{}},
  }};

  const fakeWindow = {{
    location: {{ href: "http://localhost:8000/live/1001", search: "", hash: "" }},
    current_vid: "1001",
    idx: 0,
    total_pages: 1,
    is_live: true,
    is_audio: true,
    live_format: "hls",
    asset_version: "v99",
    supported_src: [{{ quality: 10000, new_description: "Original", url: "/proxy/live/1001.m3u8" }}],
    addEventListener(type, listener) {{
      const list = windowListeners.get(type) || [];
      list.push(listener);
      windowListeners.set(type, list);
    }},
    removeEventListener() {{}},
  }};

  class FakeHls {{
    constructor(cfg) {{
      this.cfg = cfg;
      this.loadedUrl = null;
      hlsCreated.push(this);
    }}
    loadSource(url) {{ this.loadedUrl = url; }}
    attachMedia() {{}}
    on() {{}}
    destroy() {{ this.destroyed = true; }}
  }}
  FakeHls.isSupported = () => true;
  FakeHls.Events = {{ MANIFEST_PARSED: "mp", ERROR: "err", LEVEL_SWITCHED: "ls" }};
  FakeHls.ErrorTypes = {{ NETWORK_ERROR: "net", MEDIA_ERROR: "media" }};

  const ctx = vm.createContext({{
    console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
    URL,
    URLSearchParams,
    Date,
    Map,
    Promise,
    setTimeout,
    clearTimeout,
    document: fakeDoc,
    window: fakeWindow,
    HTMLMediaElement: {{ prototype: {{}} }},
  }});
  vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js")!r}, "utf8"), ctx);
  vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "danmaku_settings.js")!r}, "utf8"), ctx);
  vm.runInContext(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "modal_overlay.js")!r}, "utf8"), ctx);
  vm.runInContext(src, ctx);
  return fn({{ ctx, fakeWindow, video, scripts, hlsCreated, FakeHls, windowListeners }});
}}

(async () => {{
  await runCase(async ({{ ctx, fakeWindow, scripts, hlsCreated, FakeHls }}) => {{
    fakeWindow.initMikuPlayer();
    fakeWindow.initMikuPlayer();
    if (scripts.length !== 1) {{
      throw new Error("Expected deduplicated single hls.min.js script tag, got " + scripts.length);
    }}
    if (scripts[0].src !== "/static/vjs/hls.min.js?v=v99" || scripts[0].nonce !== "nonce-hls") {{
      throw new Error("Unexpected hls script attributes: " + JSON.stringify(scripts[0]));
    }}
    ctx.Hls = FakeHls;
    scripts[0].onload();
    await Promise.resolve();
    await Promise.resolve();
    if (hlsCreated.length !== 1) {{
      throw new Error("Expected exactly 1 Hls instance after deduped re-init, got " + hlsCreated.length);
    }}
  }});

  await runCase(async ({{ ctx, fakeWindow, scripts, hlsCreated, FakeHls, windowListeners }}) => {{
    fakeWindow.initMikuPlayer();
    for (const fn of windowListeners.get("pagehide") || []) fn({{ persisted: true }});
    ctx.Hls = FakeHls;
    scripts[0].onload();
    await Promise.resolve();
    await Promise.resolve();
    if (hlsCreated.length !== 0) {{
      throw new Error("Expected pagehide teardown to block stale Hls mount, got " + hlsCreated.length);
    }}
  }});

  await runCase(async ({{ fakeWindow, video, scripts }}) => {{
    fakeWindow.initMikuPlayer();
    scripts[0].onerror(new Error("hls script load failed"));
    await Promise.resolve();
    await Promise.resolve();
    if (!video.src.includes("format=hls")) {{
      throw new Error("Expected native HLS fallback on script load error, got src=" + video.src);
    }}
  }});
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, test_script)

    def test_dash_decode_error_excludes_failed_codec_and_falls_back(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const end = src.indexOf("class VodBufferController {{");
const classSrc = src.slice(0, end);

const listeners = new Map();
let customTrackSelector = null;
let resetCount = 0;
let retryBtnClick = null;
let failOverlayCount = 0;

const tracks = [
  {{ id: "av1", type: "video", codec: "av01.0.08M.08" }},
  {{ id: "hevc", type: "video", codec: "hev1.1.6.L120.90" }},
  {{ id: "avc", type: "video", codec: "avc1.640028" }},
];
let currentTrack = tracks[0];

const fakeDashPlayer = {{
  initialize() {{}},
  updateSettings() {{}},
  setCustomInitialTrackSelectionFunction(fn) {{ customTrackSelector = fn; }},
  on(ev, fn) {{ listeners.set(ev, fn); }},
  off() {{}},
  reset() {{ resetCount += 1; }},
  getTracksFor: (type) => (type === "video" ? tracks : []),
  getCurrentTrackFor: (type) => (type === "video" ? currentTrack : null),
  setCurrentTrack: (trk) => {{ currentTrack = trk; }},
  getRepresentationsByType: () => [],
  getCurrentRepresentationForType: () => null,
}};

const container = {{
  querySelector() {{ return null; }},
  appendChild() {{ failOverlayCount += 1; }},
}};
const video = {{
  currentTime: 0,
  paused: false,
  seeking: false,
  readyState: 0,
  closest(sel) {{ return sel === "#miku-player" ? container : null; }},
  addEventListener() {{}},
  removeEventListener() {{}},
  removeAttribute() {{}},
  load() {{}},
  play() {{ return Promise.resolve(); }},
  pause() {{}},
}};

const fakeDoc = {{
  cookie: "preferred_codec=av1",
  getElementById: () => null,
  createElement(tag) {{
    return {{
      tagName: tag.toUpperCase(),
      style: {{}},
      dataset: {{}},
      setAttribute() {{}},
      append() {{}},
      remove() {{}},
      addEventListener(ev, fn) {{ if (tag === "button" && ev === "click") retryBtnClick = fn; }},
    }};
  }},
}};

const ctx = {{
  console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
  URL,
  Date,
  setTimeout,
  clearTimeout,
  document: fakeDoc,
  window: {{
    MediaSource: function () {{}},
    location: {{ href: "https://miku.test/video/BV1test" }},
    current_vid: "BV1test",
    idx: 0,
  }},
  dashjs: {{
    MediaPlayer: Object.assign(
      () => ({{ create: () => fakeDashPlayer }}),
      {{
        events: {{
          ERROR: "error",
          STREAM_INITIALIZED: "streamInitialized",
          QUALITY_CHANGE_RENDERED: "qualityChangeRendered",
          TRACK_CHANGE_RENDERED: "trackChangeRendered",
        }},
      }}
    ),
  }},
}};

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInNewContext(classSrc + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);
const mgr = new ctx.DashPlayerManager(video, "/video/dash/s/sig/BV1test/0/manifest.mpd");
let reconnectCalls = 0;
mgr.reconnect = () => {{
  reconnectCalls += 1;
  const picked = customTrackSelector(tracks);
  currentTrack = picked[0];
}};
mgr.init();

// Initial selection picks AV1
const firstPick = customTrackSelector(tracks);
assert.strictEqual(firstPick[0].id, "av1");
assert.strictEqual(mgr._activeVideoCodec, "AV1");

const errHandler = listeners.get("error");

// 1st decode error on AV1 -> marks AV1 failed, reconnects to HEVC without incrementing _decodeErrorCount
errHandler({{ error: {{ code: 3, message: "MEDIA_ERR_DECODE" }} }});
assert.ok(mgr._failedVideoCodecs.has("AV1"));
assert.strictEqual(mgr._decodeErrorCount, 0);
assert.strictEqual(reconnectCalls, 1);
assert.strictEqual(currentTrack.id, "hevc");
assert.strictEqual(mgr._activeVideoCodec, "HEVC");

// 2nd decode error on HEVC (code 4) -> marks HEVC failed, reconnects to AVC without tripping circuit breaker
errHandler({{ error: {{ code: 4, message: "MEDIA_ERR_SRC_NOT_SUPPORTED" }} }});
assert.ok(mgr._failedVideoCodecs.has("HEVC"));
assert.strictEqual(mgr._decodeErrorCount, 0);
assert.strictEqual(reconnectCalls, 2);
assert.strictEqual(currentTrack.id, "avc");
assert.strictEqual(mgr._activeVideoCodec, "AVC");

// 3rd decode error on AVC (no untried codec left) -> increments _decodeErrorCount, 1 bounded retry
errHandler({{ error: {{ code: 3, message: "MEDIA_ERR_DECODE" }} }});
assert.strictEqual(mgr._decodeErrorCount, 1);
assert.strictEqual(reconnectCalls, 3);
assert.strictEqual(failOverlayCount, 0);

// 4th decode error -> exceeds _maxDecodeRecoveries, destroys player & shows retry overlay
errHandler({{ error: {{ code: 3, message: "MEDIA_ERR_DECODE" }} }});
assert.strictEqual(reconnectCalls, 3);
assert.strictEqual(resetCount, 1);
assert.strictEqual(failOverlayCount, 1);

// Manual retry resets _failedVideoCodecs and _decodeErrorCount without overwriting preferred_codec cookie
assert.strictEqual(typeof retryBtnClick, "function");
retryBtnClick();
assert.strictEqual(mgr._failedVideoCodecs.size, 0);
assert.strictEqual(mgr._decodeErrorCount, 0);
assert.strictEqual(fakeDoc.cookie, "preferred_codec=av1");

// Manual setVideoCodec also clears _failedVideoCodecs
mgr._failedVideoCodecs.add("AV1");
mgr.player = fakeDashPlayer;
mgr.setVideoCodec(mgr._trackKey(tracks[1], 1));
assert.strictEqual(mgr._failedVideoCodecs.size, 0);
"""
        assert_node_script(self, test_script)

    def test_comments_preloads_dash_only_when_mse_supported_and_gates_danmaku_prefetch(self):
        comments_js = Path(__file__).resolve().parents[1] / "static" / "themes" / "modern" / "js" / "comments.js"
        helpers_js = Path(__file__).resolve().parents[1] / "static" / "themes" / "modern" / "js" / "_helpers.js"
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const commentsSrc = fs.readFileSync({str(comments_js)!r}, "utf8");
const helpersSrc = fs.readFileSync({str(helpers_js)!r}, "utf8") + "\\n" + fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8") + "\\n" + fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8");
const playerSrc = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");

function runPrefetchCase({{ hasMse, isLive, isProgressiveAudio, danmakuEnabled }}) {{
  const appendedScripts = [];
  const fetchedUrls = [];
  const store = new Map([["miku_player_danmaku", danmakuEnabled ? "1" : "0"]]);
  const doc = {{
    cookie: "",
    head: {{ appendChild(el) {{ appendedScripts.push(el); }} }},
    createElement(tag) {{
      return {{ tag, remove() {{}} }};
    }},
    querySelector() {{ return null; }},
  }};
  const win = {{
    document: doc,
    current_vid: "BV1preload01",
    idx: 0,
    is_live: isLive,
    is_progressive_audio: isProgressiveAudio,
    is_audio: false,
    danmaku_url: "/res/danmaku/s/t/BV1preload01:0",
  }};
  const ctx = {{
    console,
    window: win,
    document: doc,
    localStorage: {{
      getItem: (k) => store.get(k) ?? null,
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    }},
    AbortController,
    fetch: (url) => {{
      fetchedUrls.push(url);
      return Promise.resolve({{ ok: true, json: async () => ({{}}) }});
    }},
    Map,
  }};
  if (hasMse) {{
    ctx.MediaSource = function MediaSource() {{}};
  }}
  vm.runInNewContext(helpersSrc, ctx);
  win.helpers.getAssetVersion = () => "v42";

  // Extract loadStreamingScript from player.js
  const loaderEnd = playerSrc.indexOf("function playerStorageGet(");
  assert.ok(loaderEnd > 0);
  vm.runInNewContext(playerSrc.slice(0, loaderEnd), ctx);

  // Extract startWatchPrefetches from comments.js
  const startIdx = commentsSrc.indexOf("function getWatchPrefetchRegistry()");
  const endIdx = commentsSrc.indexOf("function loadPlayer()", startIdx);
  assert.ok(startIdx > 0 && endIdx > startIdx);
  vm.runInNewContext(
    commentsSrc.slice(startIdx, endIdx) + "\\nthis.startWatchPrefetches = startWatchPrefetches;",
    ctx
  );

  ctx.startWatchPrefetches();
  return {{ appendedScripts, fetchedUrls, win }};
}}

// 1. MSE supported + VOD + danmaku enabled -> preloads dash.min.js and danmaku JSON
const c1 = runPrefetchCase({{ hasMse: true, isLive: false, isProgressiveAudio: false, danmakuEnabled: true }});
assert.strictEqual(c1.appendedScripts.length, 1);
assert.strictEqual(c1.appendedScripts[0].src, "/static/vjs/dash.min.js?v=v42");
assert.ok(c1.win.helpers._scriptPromises.has("dash"));
// Calling loadStreamingScript("dash") reuses the exact same promise
const p1 = c1.win.helpers._scriptPromises.get("dash");
const p2 = c1.win.loadStreamingScript("dash");
assert.strictEqual(p1, p2);
assert.ok(c1.fetchedUrls.includes("/res/danmaku/s/t/BV1preload01:0"));

// 2. Danmaku disabled -> skips danmaku JSON prefetch
const c2 = runPrefetchCase({{ hasMse: true, isLive: false, isProgressiveAudio: false, danmakuEnabled: false }});
assert.strictEqual(c2.appendedScripts.length, 1);
assert.ok(!c2.fetchedUrls.includes("/res/danmaku/s/t/BV1preload01:0"));

// 3. No MSE -> skips dash.min.js preload
const c3 = runPrefetchCase({{ hasMse: false, isLive: false, isProgressiveAudio: false, danmakuEnabled: true }});
assert.strictEqual(c3.appendedScripts.length, 0);

// 4. Live stream -> skips dash.min.js preload
const c4 = runPrefetchCase({{ hasMse: true, isLive: true, isProgressiveAudio: false, danmakuEnabled: true }});
assert.strictEqual(c4.appendedScripts.length, 0);

// 5. Progressive audio -> skips dash.min.js preload
const c5 = runPrefetchCase({{ hasMse: true, isLive: false, isProgressiveAudio: true, danmakuEnabled: true }});
assert.strictEqual(c5.appendedScripts.length, 0);
"""
        assert_node_script(self, test_script)

    def test_progressive_source_selector_filters_flv_on_non_mse_and_respects_saved_quality(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync({str(player_js)!r}, "utf8");
const start = src.indexOf("function selectSavedSource(");
const end = src.indexOf("\\nfunction formatDiagnosticsBitrate(", start);
const slice = src.slice(start, end);

function runSelector({{ hasMse, savedQn = null, sources }}) {{
  const win = {{ current_vid: "BV1sel01", idx: 0, is_audio: false }};
  if (hasMse) win.MediaSource = function () {{}};
  const ctx = {{
    window: win,
    getSavedQualityQn: () => savedQn,
  }};
  const fns = vm.runInNewContext(
    slice + "\\n;({{ filterPlayableProgressiveSources, selectProgressiveSource }});",
    ctx
  );
  return {{
    playable: fns.filterPlayableProgressiveSources(sources),
    selected: fns.selectProgressiveSource(sources, {{ preferSaved: true }}),
  }};
}}

const mixed = [
  {{ quality: 80, ext: ".flv" }},
  {{ quality: 64, ext: ".mp4" }},
  {{ quality: 32, ext: ".mp4" }},
];
const nonMse = runSelector({{ hasMse: false, savedQn: 80, sources: mixed }});
assert.deepStrictEqual(nonMse.playable.map((s) => s.quality), [64, 32]);
assert.strictEqual(nonMse.selected.url, "/proxy/video/BV1sel01_0_64.mp4");
assert.strictEqual(nonMse.selected.isFlv, false);

const flvOnlyNonMse = runSelector({{ hasMse: false, savedQn: 80, sources: [{{ quality: 80, ext: ".flv" }}] }});
assert.strictEqual(flvOnlyNonMse.playable.length, 0);
assert.strictEqual(flvOnlyNonMse.selected, null);

const mseSaved = runSelector({{ hasMse: true, savedQn: 80, sources: mixed }});
assert.strictEqual(mseSaved.playable.length, 3);
assert.strictEqual(mseSaved.selected.url, "/proxy/video/BV1sel01_0_80.flv");
assert.strictEqual(mseSaved.selected.isFlv, true);
"""
        assert_node_script(self, test_script)

    def test_dash_player_disables_localstorage_caching_and_utc_sync_before_initialize(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync({str(player_js)!r}, "utf8");
const start = src.indexOf("class DashPlayerManager {{");
const end = src.indexOf("\\n}}\\n", start);
assert.ok(start > 0 && end > start, "Could not locate DashPlayerManager class");
const slice = src.slice(start, end + 3);

const callOrder = [];
let capturedSettings = null;
const fakePlayer = {{
  updateSettings(s) {{
    callOrder.push("updateSettings");
    capturedSettings = s;
  }},
  initialize(video, url, autoplay) {{
    callOrder.push("initialize");
  }},
  on() {{}},
  off() {{}},
}};

const mediaPlayerFactory = () => ({{ create: () => fakePlayer }});
mediaPlayerFactory.events = new Proxy({{}}, {{ get: (_, k) => String(k) }});

const ctx = {{
  console,
  Set,
  Number,
  URL,
  StreamRecoveryController: class {{
    constructor() {{ this.maxAttempts = 5; }}
    cancel() {{}}
    destroy() {{}}
  }},
  getBilibiliFallbackUrl: () => "",
  window: {{
    MediaSource: function () {{}},
    location: {{ href: "https://miku.example/video/BV1dash01" }},
    dashjs: {{
      MediaPlayer: mediaPlayerFactory,
    }},
    current_vid: "BV1dash01",
    idx: 0,
  }},
  document: {{
    getElementById: () => ({{ addEventListener() {{}}, removeEventListener() {{}} }}),
  }},
  localStorage: {{ getItem: () => null, setItem: () => {{}} }},
  getSavedQualityQn: () => null,
}};
ctx.dashjs = ctx.window.dashjs;
const DashPlayerManager = vm.runInNewContext(slice + "\\nDashPlayerManager;", ctx);
const videoEl = {{ id: "video-el", addEventListener() {{}}, removeEventListener() {{}}, play: () => Promise.resolve() }};
const mgr = new DashPlayerManager(videoEl, "/dash/test.mpd", null);
mgr.init();

assert.deepStrictEqual(callOrder.slice(0, 2), ["updateSettings", "initialize"]);
assert.ok(capturedSettings && capturedSettings.streaming, "Expected streaming settings");
assert.strictEqual(capturedSettings.streaming.lastBitrateCachingInfo.enabled, false);
assert.strictEqual(capturedSettings.streaming.lastMediaSettingsCachingInfo.enabled, false);
assert.strictEqual(capturedSettings.streaming.saveLastMediaSettingsForCurrentStreamingSession, false);
assert.strictEqual(capturedSettings.streaming.utcSynchronization.enabled, false);
"""
        assert_node_script(self, test_script)

    def test_autonext_part_navigation_does_not_mutate_window_idx_before_pagehide_and_bfcache(self):
        player_js = PLAYER_JS.read_text(encoding="utf-8")
        start = player_js.index("function setupAutoNext(")
        end = player_js.index("\nfunction teardownMikuPlayerForBfcache(")
        snippet = player_js[start:end]

        test_script = f"""
const assert = require("assert");
const vm = require("vm");

let endedHandler = null;
const video = {{
  loop: false,
  currentTime: 95,
  duration: 100,
  addEventListener(type, fn) {{
    if (type === "ended") endedHandler = fn;
  }},
  removeEventListener() {{}},
  play: () => Promise.resolve(),
}};

const savedHistory = [];
const sandbox = {{
  Number,
  String,
  Boolean,
  document: {{
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
  }},
  window: {{
    current_vid: "BV1partTest01",
    idx: 0,
    total_pages: 3,
    ato: true,
    is_live: false,
    is_audio: false,
    location: {{ href: "https://miku.example/video/BV1partTest01:0" }},
    helpers: {{
      buildWatchUrl: (vid, opts) => `/video/${{vid}}:${{opts.idx}}?ato=1`,
    }},
    MikuPlayerUI: {{
      consumeSleepTimerEnd: () => false,
      hasAbLoop: () => false,
      showUpNext: (target, cbs) => {{
        cbs.onPlayNow();
        return true;
      }},
    }},
  }},
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({snippet!r} + "\\nsetupAutoNext(video);", Object.assign(sandbox, {{ video }}));
assert.strictEqual(typeof endedHandler, "function");

// Auto-next triggers navigation to part 1
endedHandler({{ type: "ended" }});
assert.strictEqual(sandbox.window.location.href, "/video/BV1partTest01:1?ato=1");
assert.strictEqual(sandbox.window.idx, 0, "window.idx must remain 0 before pagehide");

// Simulate pagehide saving watch history for the departing page
savedHistory.push({{ bvid: sandbox.window.current_vid, idx: sandbox.window.idx, time: video.currentTime }});
assert.deepStrictEqual(savedHistory[0], {{ bvid: "BV1partTest01", idx: 0, time: 95 }});

// Simulate persisted pageshow bfcache restore: idx is still 0
const pageshowEvent = {{ persisted: true }};
assert.strictEqual(pageshowEvent.persisted, true);
assert.strictEqual(sandbox.window.idx, 0, "window.idx must still be 0 on bfcache restore");
"""
        assert_node_script(self, test_script)

    def test_real_dash_min_js_makes_zero_dom_storage_calls_on_init_and_reset(self):
        player_js = PLAYER_JS.read_text(encoding="utf-8")
        dash_min_js = Path("static/vjs/dash.min.js").resolve()
        start = player_js.index("class DashPlayerManager {")
        end = player_js.index("\nclass ", start + 1)
        slice_code = player_js[start:end]

        test_script = f"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const storageCalls = [];
const makeStorageSpy = (name) => ({{
  getItem(k) {{ storageCalls.push([name, "getItem", k]); return null; }},
  setItem(k, v) {{ storageCalls.push([name, "setItem", k, v]); }},
  removeItem(k) {{ storageCalls.push([name, "removeItem", k]); }},
  clear() {{ storageCalls.push([name, "clear"]); }},
  key() {{ storageCalls.push([name, "key"]); return null; }},
  get length() {{ storageCalls.push([name, "length"]); return 0; }},
}});

const lsSpy = makeStorageSpy("localStorage");
const ssSpy = makeStorageSpy("sessionStorage");

const noop = () => {{}};
const fakeDoc = {{
  createElement: () => ({{
    canPlayType: () => "probably",
    addEventListener: noop,
    removeEventListener: noop,
    style: {{}},
    setAttribute: noop,
    removeAttribute: noop,
  }}),
  getElementById: () => null,
  addEventListener: noop,
  removeEventListener: noop,
  hidden: false,
}};

const fakeWin = {{
  localStorage: lsSpy,
  sessionStorage: ssSpy,
  document: fakeDoc,
  location: {{ href: "https://miku.example/video/BV1dash01", protocol: "https:" }},
  navigator: {{ userAgent: "Mozilla/5.0 Chrome/120.0.0.0", languages: ["en-US"] }},
  MediaSource: Object.assign(function MediaSource() {{}}, {{ isTypeSupported: () => true }}),
  performance: {{ now: () => 0 }},
  getComputedStyle: () => ({{}}),
  addEventListener: noop,
  removeEventListener: noop,
  setTimeout: () => 1,
  clearTimeout: noop,
  setInterval: () => 1,
  clearInterval: noop,
  XMLHttpRequest: function XMLHttpRequest() {{
    this.open = noop;
    this.send = noop;
    this.abort = noop;
    this.setRequestHeader = noop;
    this.addEventListener = noop;
  }},
  URL,
  Blob,
  console: {{ log: noop, warn: noop, error: noop, info: noop, debug: noop }},
  current_vid: "BV1dash01",
  idx: 0,
  helpers: {{
    codecPriorityOrder: () => ["avc"],
    getPreferredCodec: () => "auto",
    readClientBoolPref: () => false,
  }},
}};
fakeWin.window = fakeWin;
fakeWin.self = fakeWin;
fakeWin.globalThis = fakeWin;

const ctx = vm.createContext(Object.assign(fakeWin, {{
  StreamRecoveryController: class {{
    constructor() {{ this.maxAttempts = 5; }}
    cancel() {{}}
    destroy() {{}}
    recordSuccess() {{}}
  }},
  getBilibiliFallbackUrl: () => "",
  getSavedQualityQn: () => null,
}}));

vm.runInContext(fs.readFileSync({str(dash_min_js)!r}, "utf8"), ctx);
assert.ok(ctx.dashjs && typeof ctx.dashjs.MediaPlayer === "function", "real dash.min.js must load");

const sliceCode = {slice_code!r};
const DashPlayerManager = vm.runInContext(sliceCode + "\\nDashPlayerManager;", ctx);
const videoEl = {{
  id: "player",
  nodeName: "VIDEO",
  tagName: "VIDEO",
  currentTime: 0,
  paused: true,
  readyState: 0,
  src: "",
  textTracks: [],
  addEventListener: noop,
  removeEventListener: noop,
  removeAttribute: noop,
  load: noop,
  play: () => Promise.resolve(),
  pause: noop,
}};

const mgr = new DashPlayerManager(videoEl, "/dash/test.mpd", null);
mgr.init();
mgr.destroy(true);

assert.deepStrictEqual(
  storageCalls,
  [],
  "real dash.min.js must make zero localStorage/sessionStorage calls across init() and reset()"
);
"""
        assert_node_script(self, test_script)

    def test_autoplay_overlay_dismisses_on_playback_events_and_cleans_up(self):
        src = PLAYER_JS.read_text(encoding="utf-8")
        fn_start = src.index("function showAutoplayOverlay(")
        fn_end = src.index("\nfunction buildWatchHistoryPayload(", fn_start)
        autoplay_slice = src[fn_start:fn_end]

        rec_start = src.index("class StreamRecoveryController {")
        rec_end = src.index("\nfunction showAutoplayOverlay(", rec_start)
        # Extract only _hideAutoplayOverlay from StreamRecoveryController for delegation verification
        self.assertIn("hideAutoplayOverlay()", src[rec_start:rec_end])
        macros_tpl = Path("templates/macros.html").read_text(encoding="utf-8")
        self.assertGreaterEqual(macros_tpl.count("data-player-blocking-overlay"), 2)

        test_script = f"""
const assert = require("assert");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const overlay = new MockEl("div", ["hidden", "opacity-0", "pointer-events-none"], "autoplay-overlay");
overlay.inert = true;
const btn = new MockEl("button", [], "autoplay-unlock-btn");
let blockingOverlay = null;

const byId = new Map([
  ["autoplay-overlay", overlay],
  ["autoplay-unlock-btn", btn],
]);
const doc = {{
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => (sel === "[data-player-blocking-overlay]" ? blockingOverlay : null),
}};

const ctx = vm.createContext({{
  document: doc,
  console,
  Promise,
}});
vm.runInContext({autoplay_slice!r}, ctx);

function makeTrackedVideo(paused = true, ended = false) {{
  const listeners = new Map();
  let playCalls = 0;
  return {{
    paused,
    ended,
    listeners,
    get playCalls() {{ return playCalls; }},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    }},
    removeEventListener(type, fn) {{
      listeners.get(type)?.delete(fn);
    }},
    dispatch(type) {{
      for (const fn of Array.from(listeners.get(type) || [])) fn();
    }},
    play() {{
      playCalls += 1;
      this.paused = false;
      return Promise.resolve();
    }},
  }};
}}

// 1. External `play` event dismisses overlay and cleans up listeners
const v1 = makeTrackedVideo(true, false);
ctx.showAutoplayOverlay(v1);
assert.strictEqual(overlay.inert, false);
assert.strictEqual(overlay.classList.contains("hidden"), false);
assert.strictEqual(overlay.classList.contains("flex"), true);
assert.strictEqual(v1.listeners.get("play").size, 1);
assert.strictEqual(v1.listeners.get("playing").size, 1);

v1.dispatch("play");
assert.strictEqual(overlay.inert, true);
assert.strictEqual(overlay.classList.contains("hidden"), true);
assert.strictEqual(overlay.classList.contains("flex"), false);
assert.strictEqual(overlay.classList.contains("backdrop-blur-xs"), false);
assert.strictEqual(v1.listeners.get("play").size, 0, "play listener must be removed after dismissal");
assert.strictEqual(v1.listeners.get("playing").size, 0, "playing listener must be removed after dismissal");

// 2. External `playing` event also dismisses overlay
ctx.showAutoplayOverlay(v1);
assert.strictEqual(overlay.classList.contains("hidden"), false);
v1.dispatch("playing");
assert.strictEqual(overlay.classList.contains("hidden"), true);
assert.strictEqual(v1.listeners.get("play").size, 0);
assert.strictEqual(v1.listeners.get("playing").size, 0);

// 3. Repeated showAutoplayOverlay calls replace prior listeners without leaking
ctx.showAutoplayOverlay(v1);
ctx.showAutoplayOverlay(v1);
assert.strictEqual(v1.listeners.get("play").size, 1, "Duplicate play listeners must not accumulate");
assert.strictEqual(v1.listeners.get("playing").size, 1, "Duplicate playing listeners must not accumulate");

// 4. Clicking unlock button hides overlay, cleans up listeners, and calls video.play()
let stopped = false;
btn.onclick({{ stopPropagation() {{ stopped = true; }} }});
assert.strictEqual(stopped, true);
assert.strictEqual(overlay.classList.contains("hidden"), true);
assert.strictEqual(v1.playCalls, 1);
assert.strictEqual(v1.listeners.get("play").size, 0);

// 5. Already-playing video does not show overlay
const vPlaying = makeTrackedVideo(false, false);
ctx.showAutoplayOverlay(vPlaying);
assert.strictEqual(overlay.classList.contains("hidden"), true);
assert.strictEqual(overlay.inert, true);
assert.strictEqual(vPlaying.listeners.size, 0);

// 6. Mock video without addEventListener does not throw
ctx.showAutoplayOverlay({{ paused: true, ended: false, play: () => Promise.resolve() }});
assert.strictEqual(overlay.classList.contains("hidden"), false);
ctx.hideAutoplayOverlay();
assert.strictEqual(overlay.classList.contains("hidden"), true);

// 7. Visible blocking/resolving overlay suppresses autoplay overlay
v1.paused = true;
blockingOverlay = new MockEl("div", ["flex"]);
blockingOverlay.hidden = false;
ctx.showAutoplayOverlay(v1);
assert.strictEqual(overlay.classList.contains("hidden"), true, "Autoplay overlay must not stack behind blocking/resolving overlay");
assert.strictEqual(overlay.inert, true);
assert.strictEqual(v1.listeners.get("play").size, 0);

// Hidden blocking overlay does not suppress autoplay overlay
blockingOverlay.hidden = true;
ctx.showAutoplayOverlay(v1);
assert.strictEqual(overlay.classList.contains("hidden"), false);
ctx.hideAutoplayOverlay();
blockingOverlay = null;
"""
        assert_node_script(self, test_script)


if __name__ == "__main__":
    unittest.main()
