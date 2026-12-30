# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for persisting modern player preferences in localStorage.

Run with PYTHONPATH=python uv run python -m unittest discover -s tests.
"""

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"


class PlayerPreferencesTests(unittest.TestCase):
    def _run_node(self, script):
        assert_node_script(self, script)

    def test_speed_persistence_and_live_skip(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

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
globalThis.Element = MockEl;
globalThis.NodeList = {{ prototype: {{}} }};
globalThis.window = {{ HTMLDetailsElement: function () {{}}, I18n: {{ t: (k) => k }} }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

function makePlayer(isLive) {{
  const settingsBtn = new MockEl("button");
  const settingsMenu = new MockEl("div");
  const settingsList = new MockEl("div");
  const root = new MockEl("div");
  const rootMap = {{
    "#quality-btn": settingsBtn,
    "#quality-menu": settingsMenu,
    "#quality-list": settingsList,
  }};
  root.querySelector = (sel) => rootMap[sel] || null;
  root.querySelectorAll = () => [];
  root.appendChild(settingsBtn);
  root.appendChild(settingsMenu);
  settingsMenu.appendChild(settingsList);

  const video = new MockEl("video");
  video.playbackRate = 1;
  video.volume = 1;
  video.muted = false;
  video.duration = 120;
  video.currentTime = 0;
  video.paused = true;
  video.ended = false;
  video.buffered = {{ length: 0 }};

  window.MikuPlayerUI.mount(root, video, {{ isLive }});
  if (!isLive) {{
    window.MikuPlayerUI.setupVodMenu({{
      sources: [{{ quality: 80, new_description: "1080P" }}],
      isDash: false,
    }});
  }}
  return {{ video, settingsList }};
}}

const first = makePlayer(false);
const speedBtns = first.settingsList.querySelectorAll("button[data-speed-rate]");
const btn15 = speedBtns.find((b) => b.dataset.speedRate === "1.5");
if (!btn15) throw new Error("1.5x speed button not found");
const clickEvt = new Event("click");
clickEvt.stopPropagation = () => {{}};
btn15.dispatchEvent(clickEvt);

if (first.video.playbackRate !== 1.5) throw new Error("Expected playbackRate 1.5");
if (store.get("miku_player_speed") !== "1.5") throw new Error("Expected miku_player_speed=1.5");

const second = makePlayer(false);
if (second.video.playbackRate !== 1.5) {{
  throw new Error("Expected restored playbackRate 1.5, got " + second.video.playbackRate);
}}
const sv = second.settingsList.querySelector("[data-speed-value]");
if (!sv || sv.textContent !== "1.5x") {{
  throw new Error("Expected speed menu label 1.5x, got " + (sv && sv.textContent));
}}

const live = makePlayer(true);
if (live.video.playbackRate !== 1) {{
  throw new Error("Expected live stream to keep playbackRate 1, got " + live.video.playbackRate);
}}

store.set("miku_player_speed", "3.25");
const invalid = makePlayer(false);
if (invalid.video.playbackRate !== 1) {{
  throw new Error("Expected invalid speed to be ignored, got " + invalid.video.playbackRate);
}}
window.MikuPlayerUI.destroy();
"""
        self._run_node(script)

    def test_caption_language_persistence_and_missing_fallback(self):
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
}};
const doc = new EventTarget();
doc.getElementById = () => null;
globalThis.document = doc;
globalThis.Element = MockEl;
globalThis.window = {{ I18n: {{ t: (k) => k }} }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

function mountWithTracks(trackSpecs) {{
  const captionsSelect = new MockEl("select");
  captionsSelect.selectedIndex = 0;
  const root = new MockEl("div");
  root.querySelector = (sel) => (sel === "[data-captions-select]" ? captionsSelect : null);
  root.querySelectorAll = () => [];

  const tracks = trackSpecs.map((spec) => ({{
    kind: "subtitles",
    language: spec.language,
    label: spec.label,
    mode: spec.mode || "disabled",
  }}));
  const video = new MockEl("video");
  video.textTracks = tracks;
  video.querySelectorAll = () => tracks.map((track) => ({{ track }}));
  video.volume = 1;
  video.muted = false;
  video.playbackRate = 1;
  video.duration = 120;
  video.currentTime = 0;
  video.paused = true;
  video.ended = false;
  video.buffered = {{ length: 0 }};

  window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
  return {{ root, video, captionsSelect, tracks }};
}}

const first = mountWithTracks([
  {{ language: "en-US", label: "English" }},
  {{ language: "ja", label: "Japanese" }},
]);
first.captionsSelect.selectedIndex = 2;
first.captionsSelect.dispatchEvent(new Event("change"));
if (store.get("miku_player_caption_lang") !== "ja") {{
  throw new Error("Expected saved caption lang 'ja', got " + store.get("miku_player_caption_lang"));
}}
if (first.tracks[1].mode !== "showing" || first.tracks[0].mode !== "disabled") {{
  throw new Error("Expected Japanese track to be showing");
}}

const second = mountWithTracks([
  {{ language: "en-US", label: "English" }},
  {{ language: "ja", label: "Japanese" }},
]);
if (second.tracks[1].mode !== "showing" || second.captionsSelect.selectedIndex !== 2) {{
  throw new Error("Expected Japanese track restored on mount");
}}
second.tracks[1].mode = "disabled";
second.video.dispatchEvent(new Event("loadedmetadata"));
if (second.tracks[1].mode !== "showing" || second.captionsSelect.selectedIndex !== 2) {{
  throw new Error("Expected Japanese track restored on loadedmetadata");
}}

const missing = mountWithTracks([
  {{ language: "zh-CN", label: "Chinese" }},
]);
missing.video.dispatchEvent(new Event("loadedmetadata"));
if (missing.tracks[0].mode !== "disabled" || missing.captionsSelect.selectedIndex !== 0) {{
  throw new Error("Expected unmatched language to leave captions off");
}}
if (store.get("miku_player_caption_lang") !== "ja") {{
  throw new Error("Expected missing caption fallback not to overwrite stored language");
}}

const keyEvt = new Event("keydown", {{ cancelable: true }});
keyEvt.key = "c";
Object.defineProperty(keyEvt, "target", {{ value: missing.root }});
doc.dispatchEvent(keyEvt);
if (missing.tracks[0].mode !== "showing" || store.get("miku_player_caption_lang") !== "zh-CN") {{
  throw new Error("Expected 'c' shortcut to enable captions and persist language");
}}
const keyEvt2 = new Event("keydown", {{ cancelable: true }});
keyEvt2.key = "c";
Object.defineProperty(keyEvt2, "target", {{ value: missing.root }});
doc.dispatchEvent(keyEvt2);
if (missing.tracks[0].mode !== "disabled" || store.get("miku_player_caption_lang") !== "off") {{
  throw new Error("Expected second 'c' shortcut to disable captions and persist 'off'");
}}

const offRestore = mountWithTracks([
  {{ language: "zh-CN", label: "Chinese", mode: "showing" }},
]);
if (offRestore.tracks[0].mode !== "disabled" || offRestore.captionsSelect.selectedIndex !== 0) {{
  throw new Error("Expected stored 'off' to disable captions on mount");
}}
window.MikuPlayerUI.destroy();
"""
        self._run_node(script)

    def test_danmaku_visibility_persistence(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const dmRect = {{ left: 0, right: 640, top: 0, bottom: 360, width: 640, height: 360 }};
const MockEl = function (tag = "div") {{ return new BaseMockEl(tag, {{ rect: dmRect }}); }};

const store = new Map([["miku_player_danmaku", "0"]]);
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
}};

const dmBtn = new MockEl("button");
const root = new MockEl("div");
root.querySelector = (sel) => (sel === "#danmaku-toggle" ? dmBtn : null);
root.querySelectorAll = () => [];

const doc = new EventTarget();
doc.getElementById = () => null;
globalThis.document = doc;
globalThis.Element = BaseMockEl;
globalThis.localStorage = localStorageMock;
globalThis.window = {{ I18n: {{ t: (k) => k }} }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
const uiVideo = new MockEl("video");
uiVideo.volume = 1;
uiVideo.muted = false;
uiVideo.playbackRate = 1;
uiVideo.duration = 60;
uiVideo.currentTime = 0;
uiVideo.paused = true;
uiVideo.ended = false;
uiVideo.buffered = {{ length: 0 }};
window.MikuPlayerUI.mount(root, uiVideo, {{ isLive: false }});

if (dmBtn.getAttribute("aria-pressed") !== "false" || dmBtn.style.opacity !== "0.5") {{
  throw new Error("Expected initial danmaku button to reflect saved off state");
}}

let hideCalls = 0;
let showCalls = 0;
class MockDanmaku {{
  hide() {{ hideCalls += 1; }}
  show() {{ showCalls += 1; }}
  resize() {{}}
}}

const pDoc = new EventTarget();
pDoc.getElementById = () => null;
const pWin = new EventTarget();
pWin.is_live = true;
pWin.helpers = window.helpers;
pWin.MikuPlayerUI = window.MikuPlayerUI;

const ctx = {{
  console,
  document: pDoc,
  window: pWin,
  AbortController,
  localStorage: localStorageMock,
  Danmaku: MockDanmaku,
  ResizeObserver: class {{ observe() {{}} disconnect() {{}} }},
  requestAnimationFrame: (fn) => fn(),
  setTimeout,
  clearTimeout,
}};
vm.runInNewContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);

const video = new MockEl("video");
video.paused = false;
const container = new MockEl("div");
const controller = new MockEl("div");
(async () => {{
  ctx.initDanmaku(video, container, controller);

  if (pWin.dm_status !== false || pWin.dm || hideCalls !== 0 || showCalls !== 0) {{
    throw new Error("Expected initDanmaku to stay unmounted when miku_player_danmaku=0");
  }}

  pWin.toggleDanmaku();
  await new Promise((r) => setTimeout(r, 0));
  if (pWin.dm_status !== true || !pWin.dm || showCalls !== 1 || store.get("miku_player_danmaku") !== "1") {{
    throw new Error("Expected toggleDanmaku to lazily mount, show danmaku, and persist '1'");
  }}
  if (dmBtn.getAttribute("aria-pressed") !== "true") {{
    throw new Error("Expected danmaku button aria-pressed='true' after toggle on");
  }}

  pWin.toggleDanmaku();
  if (pWin.dm_status !== false || hideCalls !== 1 || store.get("miku_player_danmaku") !== "0") {{
    throw new Error("Expected second toggleDanmaku to hide danmaku and persist '0'");
  }}
  window.MikuPlayerUI.destroy();
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        self._run_node(script)

    def test_dash_quality_persistence_and_fallback(self):
        script = f"""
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

const store = new Map();
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
  removeItem: (k) => {{ store.delete(k); }},
}};

function makeManager(reps, cookie = "") {{
  const ctx = {{
    console,
    document: {{ cookie }},
    window: {{ is_audio: false }},
    localStorage: localStorageMock,
  }};
  vm.runInNewContext(classSrc + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);
  const mgr = new ctx.DashPlayerManager({{}}, "/manifest.mpd");
  const state = {{ selectedId: reps[0]?.id || null, abrVideo: true, setCalls: [] }};
  mgr.player = {{
    getRepresentationsByType: (type) => (type === "video" ? reps : []),
    getCurrentRepresentationForType: () => reps.find((r) => r.id === state.selectedId) || null,
    setRepresentationForTypeById: (type, id) => {{
      state.selectedId = id;
      state.setCalls.push(id);
    }},
    updateSettings: (cfg) => {{
      const v = cfg?.streaming?.abr?.autoSwitchBitrate?.video;
      if (typeof v === "boolean") state.abrVideo = v;
    }},
  }};
  return {{ mgr, state }};
}}

const reps = [
  {{ id: "video_80_7", height: 1080, bandwidth: 2000000 }},
  {{ id: "video_64_7", height: 720, bandwidth: 1200000 }},
  {{ id: "video_32_7", height: 480, bandwidth: 600000 }},
];

const m1 = makeManager(reps);
m1.mgr.setQuality({{ repId: "video_64_7", quality: "64" }});
if (store.get("miku_player_quality") !== "64") {{
  throw new Error("Expected setQuality to persist '64', got " + store.get("miku_player_quality"));
}}

const m2 = makeManager(reps);
if (!m2.mgr._applySavedQuality()) throw new Error("Expected saved quality 64 to apply");
if (m2.state.selectedId !== "video_64_7" || m2.state.abrVideo !== false || !m2.mgr._manualVideoLock) {{
  throw new Error("Expected exact saved quality 64 with ABR off and manual lock");
}}

store.set("miku_player_quality", "112");
const m3 = makeManager(reps);
if (!m3.mgr._applySavedQuality()) throw new Error("Expected fallback quality 80 to apply for saved 112");
if (m3.state.selectedId !== "video_80_7" || m3.state.abrVideo !== false || !m3.mgr._manualVideoLock) {{
  throw new Error("Expected fallback to closest lower-or-equal rendition video_80_7");
}}

store.set("miku_player_quality", "16");
const m4 = makeManager(reps, "lock_video=1");
if (m4.mgr._applySavedQuality()) {{
  throw new Error("Expected saved quality 16 below all renditions not to apply");
}}
if (m4.state.abrVideo !== true || m4.mgr._manualVideoLock) {{
  throw new Error("Expected ABR and manual lock to remain untouched when no saved qn applies");
}}

store.delete("miku_player_quality");
const m5 = makeManager(reps, "lock_video=1");
if (m5.mgr._applySavedQuality()) throw new Error("Expected no saved quality to return false");
m5.mgr._applyLockVideo();
if (m5.state.selectedId !== "video_80_7") {{
  throw new Error("Expected existing lock_video behavior to remain intact");
}}
"""
        self._run_node(script)

    def test_progressive_vod_quality_persistence(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;
const {{ MockEl: BaseMockEl }} = require({str(DOM_MOCK_PATH)!r});
const MockEl = function () {{
  return Object.assign(new BaseMockEl("video"), {{
    innerText: "",
    src: "",
    currentTime: 12,
    paused: true,
    duration: 120,
    play: () => Promise.resolve(),
  }});
}};

const store = new Map();
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
}};

function runProgressive(initialSrc) {{
  const video = new MockEl();
  video.src = initialSrc;
  let onSelectCb = null;

  const doc = new EventTarget();
  doc.getElementById = (id) => {{
    if (id === "player") return video;
    return null;
  }};
  const win = new EventTarget();
  win.is_live = false;
  win.is_dash = false;
  win.is_audio = false;
  win.current_vid = "BV1test";
  win.idx = 0;
  win.location = {{ search: "", origin: "https://example.test", href: "https://example.test/video/BV1test" }};
  win.supported_src = [
    {{ quality: 80, ext: ".mp4", new_description: "1080P" }},
    {{ quality: 64, ext: ".mp4", new_description: "720P" }},
    {{ quality: 32, ext: ".mp4", new_description: "480P" }},
  ];
  win.MikuPlayerUI = {{
    mount: () => {{}},
    setupVodMenu: (opts) => {{ onSelectCb = opts.onSelectVideo; }},
  }};

  const ctx = {{
    console,
    document: doc,
    window: win,
    localStorage: localStorageMock,
    HTMLMediaElement: {{ prototype: {{}} }},
    URLSearchParams,
    URL,
    performance: {{ now: () => 0 }},
    setInterval: () => 1,
    clearInterval: () => {{}},
    setTimeout,
    clearTimeout,
  }};
  vm.runInNewContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);
  ctx.initMikuPlayer();
  return {{ video, onSelectCb }};
}}

const first = runProgressive("/proxy/video/BV1test_0_80.mp4");
first.onSelectCb({{ quality: 32, ext: ".mp4", new_description: "480P" }});
if (store.get("miku_player_quality") !== "32") {{
  throw new Error("Expected setupVodQuality to save '32', got " + store.get("miku_player_quality"));
}}

const second = runProgressive("/proxy/video/BV1test_0_80.mp4");
if (second.video.src !== "/proxy/video/BV1test_0_32.mp4") {{
  throw new Error("Expected progressive VOD to restore saved 480P source, got: " + second.video.src);
}}

store.set("miku_player_quality", "70");
const third = runProgressive("/proxy/video/BV1test_0_80.mp4");
if (third.video.src !== "/proxy/video/BV1test_0_64.mp4") {{
  throw new Error("Expected progressive VOD fallback to closest lower-or-equal 720P, got: " + third.video.src);
}}
"""
        self._run_node(script)

    def test_autoplay_persistence_and_url_override(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

class MockCheckbox extends EventTarget {{
  constructor() {{
    super();
    this.checked = false;
    this.dataset = {{}};
  }}
}}

class MockLink {{
  constructor(href) {{
    this.href = href;
  }}
  getAttribute(k) {{ return k === "href" ? this.href : null; }}
  setAttribute(k, v) {{ if (k === "href") this.href = v; }}
}}

class MockSwitch extends EventTarget {{
  constructor() {{
    super();
    this.dataset = {{}};
    this.attrs = new Map([["aria-checked", "false"]]);
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  get checked() {{ return this.getAttribute("aria-checked") === "true"; }}
}}

const store = new Map();
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
}};

function runAutoNext(search, windowAto = false) {{
  const autoplaySwitch = new MockSwitch();
  const avswitch = new MockLink("/video/BV1test?listen=1");
  const video = new EventTarget();
  const doc = new EventTarget();
  doc.getElementById = (id) => {{
    if (id === "watch-queue-autoplay") return autoplaySwitch;
    if (id === "avswitch") return avswitch;
    return null;
  }};
  const win = new EventTarget();
  win.ato = windowAto;
  win.location = {{ search, origin: "https://example.test", href: "https://example.test/video/BV1test" + search }};

  const ctx = {{
    console,
    document: doc,
    window: win,
    localStorage: localStorageMock,
    URLSearchParams,
    URL,
  }};
  vm.runInNewContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);
  ctx.setupAutoNext(video);
  return {{ autoplaySwitch, avswitch }};
}}

const r1 = runAutoNext("");
if (r1.autoplaySwitch.checked) {{
  throw new Error("Expected default autoplay unchecked");
}}
r1.autoplaySwitch.dispatchEvent(new Event("click"));
if (store.get("miku_player_autoplay") !== "1" || !r1.autoplaySwitch.checked || !r1.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected #watch-queue-autoplay click to persist '1', toggle switch, and update avswitch");
}}

const r2 = runAutoNext("");
if (!r2.autoplaySwitch.checked || !r2.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected saved autoplay '1' restored when ato param is absent");
}}

const r3 = runAutoNext("?ato=0", false);
if (r3.autoplaySwitch.checked || r3.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected ?ato=0 to override saved autoplay '1'");
}}
if (store.get("miku_player_autoplay") !== "1") {{
  throw new Error("Expected ?ato=0 override not to overwrite localStorage without user toggle");
}}

r2.autoplaySwitch.dispatchEvent(new Event("click"));
if (store.get("miku_player_autoplay") !== "0" || r2.autoplaySwitch.checked || r2.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected #watch-queue-autoplay click to persist '0', toggle switch off, and remove ato=1");
}}

const r4 = runAutoNext("?ato=1", true);
if (!r4.autoplaySwitch.checked || !r4.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected ?ato=1 to override saved autoplay '0'");
}}
"""
        self._run_node(script)

    def test_storage_errors_handled_gracefully(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const brokenStorage = {{
  getItem: () => {{ throw new Error("SecurityError: storage blocked"); }},
  setItem: () => {{ throw new Error("QuotaExceededError: storage blocked"); }},
}};

const doc = new EventTarget();
const continueCb = new MockEl("input");
doc.getElementById = (id) => (id === "continue" ? continueCb : null);
globalThis.document = doc;
globalThis.Element = MockEl;
globalThis.localStorage = brokenStorage;
globalThis.window = {{ I18n: {{ t: (k) => k }} }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
const captionsSelect = new MockEl("select");
captionsSelect.selectedIndex = 1;
const root = new MockEl("div");
root.querySelector = (sel) => (sel === "[data-captions-select]" ? captionsSelect : null);
root.querySelectorAll = () => [];
const track = {{ kind: "subtitles", language: "en", label: "English", mode: "disabled" }};
const video = new MockEl("video");
video.textTracks = [track];
video.querySelectorAll = () => [{{ track }}];
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.duration = 60;
video.currentTime = 0;
video.paused = true;
video.ended = false;
video.buffered = {{ length: 0 }};

window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
captionsSelect.selectedIndex = 1;
captionsSelect.dispatchEvent(new Event("change"));
if (track.mode !== "showing") {{
  throw new Error("Expected captions change to still work when localStorage throws");
}}
window.MikuPlayerUI.destroy();

const pWin = new EventTarget();
pWin.location = {{ search: "", origin: "https://example.test" }};
const ctx = {{
  console,
  document: doc,
  window: pWin,
  localStorage: brokenStorage,
  URLSearchParams,
  URL,
}};
vm.runInNewContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);
ctx.setupAutoNext(new EventTarget());
continueCb.checked = true;
continueCb.dispatchEvent(new Event("change"));
if (!continueCb.checked) {{
  throw new Error("Expected autoplay checkbox to stay checked when localStorage throws");
}}
"""
        self._run_node(script)

    def test_dash_auto_option_lock_priority_and_nearest_codec_tier(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const helpersSrc = fs.readFileSync({str(HELPERS_JS)!r}, "utf8") + "\\n" + fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8");

// 1. Auto option in _buildVideoMenu, setAutoQuality, _syncQualityUI, lock_video priority, nearest-tier matching
const store = new Map([["miku_player_quality", "32"]]);
const localStorageMock = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => {{ store.set(k, String(v)); }},
  removeItem: (k) => {{ store.delete(k); }},
}};

function makeManager({{ reps, tracks = [], cookie = "" }}) {{
  const uiCalls = {{ setVideoTracks: [], syncVideoQuality: [] }};
  const win = {{
    is_audio: false,
    location: {{ href: "https://miku.test/video/BV1test", search: "" }},
    addEventListener() {{}},
    removeEventListener() {{}},
    MikuPlayerUI: {{
      setVideoTracks: (list) => {{ uiCalls.setVideoTracks.push(list); }},
      syncVideoQuality: (id, label) => {{ uiCalls.syncVideoQuality.push({{ id, label }}); }},
    }},
  }};
  const ctx = {{
    console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
    URL,
    URLSearchParams,
    Date,
    setTimeout,
    clearTimeout,
    HTMLMediaElement: {{ prototype: {{}} }},
    document: {{ cookie, addEventListener() {{}}, getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] }},
    window: win,
    I18n: {{
      t: (k, params) => {{
        if (k === "Auto (%(height)sp)" && params) return `Auto (${{params.height}}p)`;
        return k;
      }},
    }},
    localStorage: localStorageMock,
  }};
  vm.runInNewContext(helpersSrc, ctx);
  ctx.helpers = ctx.window.helpers;
  vm.runInNewContext(src + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);
  const mgr = new ctx.DashPlayerManager({{}}, "/manifest.mpd");
  const state = {{ selectedId: reps[0]?.id || null, abrVideo: true, currentTrack: tracks[0] || null, repsByTrack: new Map() }};
  for (const t of tracks) state.repsByTrack.set(t.id, t._reps);

  mgr.player = {{
    getRepresentationsByType: (type) => {{
      if (type !== "video") return [];
      if (state.currentTrack && state.repsByTrack.has(state.currentTrack.id)) {{
        return state.repsByTrack.get(state.currentTrack.id);
      }}
      return reps;
    }},
    getCurrentRepresentationForType: () => {{
      const list = mgr.player.getRepresentationsByType("video");
      return list.find((r) => r.id === state.selectedId) || list[0] || null;
    }},
    setRepresentationForTypeById: (_type, id) => {{ state.selectedId = id; }},
    getTracksFor: (type) => (type === "video" ? tracks : []),
    getCurrentTrackFor: (type) => (type === "video" ? state.currentTrack : null),
    setCurrentTrack: (trk) => {{
      state.currentTrack = trk;
      const list = state.repsByTrack.get(trk.id) || [];
      state.selectedId = list[0]?.id || null;
    }},
    updateSettings: (cfg) => {{
      const v = cfg?.streaming?.abr?.autoSwitchBitrate?.video;
      if (typeof v === "boolean") state.abrVideo = v;
    }},
  }};
  return {{ mgr, state, uiCalls }};
}}

const avcReps = [
  {{ id: "video_80_7", height: 1080, bandwidth: 2000000 }},
  {{ id: "video_64_7", height: 720, bandwidth: 1200000 }},
  {{ id: "video_32_7", height: 480, bandwidth: 600000 }},
];
const av1Reps = [
  {{ id: "video_112_13", height: 1080, bandwidth: 2500000 }},
  {{ id: "video_64_13", height: 720, bandwidth: 900000 }},
];
const tracks = [
  {{ id: "avc", codec: "avc1.640028", _reps: avcReps }},
  {{ id: "av1", codec: "av01.0.08M.08", _reps: av1Reps }},
];

// A. _buildVideoMenu prepends Auto and setAutoQuality clears storage + re-enables ABR + shows Auto (1080p)
const m1 = makeManager({{ reps: avcReps, tracks, cookie: "" }});
m1.mgr._buildVideoMenu();
assert.strictEqual(m1.uiCalls.setVideoTracks[0][0].id, "auto");
assert.strictEqual(m1.uiCalls.setVideoTracks[0][0].label, "Auto");
m1.mgr.setQuality({{ repId: "video_64_7", quality: "64" }});
assert.strictEqual(m1.mgr._manualVideoLock, true);
assert.strictEqual(store.get("miku_player_quality"), "64");
m1.mgr.setAutoQuality();
assert.strictEqual(m1.mgr._manualVideoLock, false);
assert.strictEqual(m1.state.abrVideo, true);
assert.strictEqual(store.has("miku_player_quality"), false);
m1.state.selectedId = "video_80_7";
m1.mgr._syncQualityUI();
const lastSync = m1.uiCalls.syncVideoQuality[m1.uiCalls.syncVideoQuality.length - 1];
assert.strictEqual(lastSync.id, "auto");
assert.strictEqual(lastSync.label, "Auto (1080p)");

// B. lock_video=1 runs _applyLockVideo before _applySavedQuality on startup
store.set("miku_player_quality", "32");
const m2 = makeManager({{ reps: avcReps, tracks, cookie: "lock_video=1" }});
m2.mgr._streamInitHandler = () => {{}};
m2.mgr._applyLockVideo();
assert.strictEqual(m2.state.selectedId, "video_80_7");
// Simulate startup order: when _lockVideo() is true, lock runs instead of saved quality
const m2b = makeManager({{ reps: avcReps, tracks, cookie: "lock_video=1" }});
m2b.mgr._buildVideoMenu = () => {{}};
m2b.mgr._buildAudioMenu = () => {{}};
m2b.mgr._buildCodecMenu = () => {{}};
m2b.mgr._syncQualityUI = () => {{}};
if (m2b.mgr._lockVideo()) {{
  m2b.mgr._applyLockVideo();
}} else {{
  m2b.mgr._applySavedQuality();
}}
assert.strictEqual(m2b.state.selectedId, "video_80_7");
assert.strictEqual(m2b.mgr._manualVideoLock, false);

// C. Codec switch with lock_video=1 (no manual override) picks highest rendition of new codec
const av1Key = m2b.mgr._trackKey(tracks[1], 1);
m2b.mgr.setVideoCodec(av1Key);
assert.strictEqual(m2b.state.selectedId, "video_112_13");

// D. Nearest-tier fallback in setQuality (<= targetQn, else lowest > targetQn)
const m3 = makeManager({{ reps: av1Reps, tracks: [tracks[1]], cookie: "" }});
m3.mgr.setQuality({{ quality: 80 }});
assert.strictEqual(m3.state.selectedId, "video_64_13", "Expected 80 -> nearest <=80 (64)");
m3.mgr.setQuality({{ quality: 16 }});
assert.strictEqual(m3.state.selectedId, "video_64_13", "Expected 16 -> lowest >16 (64)");

// 2. MikuPlayerUI.setVideoTracks prepends Auto and includes it in mobile pills
globalThis.document = {{
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => new MockEl("fragment"),
  createTextNode: (t) => ({{ nodeType: 3, textContent: String(t) }}),
  getElementById: () => null,
  addEventListener() {{}},
  removeEventListener() {{}},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
}};
globalThis.window = {{ I18n: {{ t: (k) => k }} }};
eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const videoOpts = new MockEl("div");
const settingsList = new MockEl("div");
settingsList.querySelector = (sel) => (sel === "[data-video-options]" ? videoOpts : null);
settingsList.querySelectorAll = (sel) => (sel.includes("data-video-qn") ? videoOpts.children : []);
const mobileQSection = new MockEl("div");
const mobileQRow = new MockEl("button");
const mobileQValue = new MockEl("span");
const mobileQList = new MockEl("div");
const root = new MockEl("div");
root.querySelector = (sel) => {{
  if (sel === "#quality-list") return settingsList;
  if (sel === "[data-mobile-quality-section]") return mobileQSection;
  if (sel === "[data-mobile-quality-row]") return mobileQRow;
  if (sel === "[data-mobile-quality-value]") return mobileQValue;
  if (sel === "[data-mobile-quality-options]") return mobileQList;
  return null;
}};
root.querySelectorAll = () => [];
const video = new MockEl("video");
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.duration = 60;
video.currentTime = 0;
video.paused = true;
video.ended = false;
video.buffered = {{ length: 0 }};

window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
window.MikuPlayerUI.setVideoTracks([{{ id: "video_80_7", qn: "80", label: "1080p" }}], "auto", () => {{}});
assert.strictEqual(videoOpts.children[0].dataset.videoRepId, "auto");
assert.ok(videoOpts.children[0].children.some((c) => c.textContent === "Auto"));
assert.strictEqual(mobileQList.children.length, 2);
assert.ok(mobileQList.children[0].children.some((c) => c.textContent === "Auto"));
window.MikuPlayerUI.destroy();
"""
        self._run_node(script)

    def test_setup_auto_next_bfcache_remount_syncs_switch_and_ended_listener(self):
        player_js = PLAYER_JS.read_text(encoding="utf-8")
        start = player_js.index("function setupAutoNext(")
        end = player_js.index("\nfunction teardownMikuPlayerForBfcache(")
        snippet = player_js[start:end]

        script = f"""
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockElement }} = require({str(DOM_MOCK_PATH)!r});

const storage = {{ miku_autoplay_next: "1" }};
const queueBtn = createMockElement("button");
queueBtn.id = "watch-queue-autoplay";
const video = createMockElement("video");
video.loop = false;
video.play = () => Promise.resolve();

let upNextCalls = 0;
const sandbox = {{
  Number,
  String,
  Boolean,
  URL,
  URLSearchParams,
  AUTOPLAY_STORAGE_KEY: "miku_autoplay_next",
  playerStorageGet: (k) => (Object.prototype.hasOwnProperty.call(storage, k) ? storage[k] : null),
  playerStorageSet: (k, v) => {{
    storage[k] = String(v);
  }},
  document: {{
    getElementById: (id) => (id === "watch-queue-autoplay" ? queueBtn : null),
    querySelector: () => null,
    querySelectorAll: () => [],
  }},
  window: {{
    current_vid: "BV1remount01",
    idx: 0,
    total_pages: 2,
    ato: false,
    is_live: false,
    is_audio: false,
    location: {{ href: "https://miku.example/video/BV1remount01:0", search: "" }},
    helpers: {{
      buildWatchUrl: (vid, opts) => `/video/${{vid}}:${{opts.idx}}?ato=1`,
    }},
    MikuPlayerUI: {{
      consumeSleepTimerEnd: () => false,
      hasAbLoop: () => false,
      showUpNext: () => {{
        upNextCalls += 1;
        return true;
      }},
    }},
  }},
}};
vm.runInNewContext({snippet!r}, sandbox);

// 1. Mount with "1", flip storage to "0", remount
sandbox.setupAutoNext(video);
assert.strictEqual(queueBtn.getAttribute("aria-checked"), "true");

storage.miku_autoplay_next = "0";
sandbox.setupAutoNext(video);
assert.strictEqual(queueBtn.getAttribute("aria-checked"), "false");

video.dispatchEvent(new globalThis.Event("ended"));
assert.strictEqual(upNextCalls, 0, "ended must not trigger showUpNext after remount disabled auto-next");

queueBtn.dispatchEvent(new globalThis.Event("click"));
assert.strictEqual(storage.miku_autoplay_next, "1");
assert.strictEqual(queueBtn.getAttribute("aria-checked"), "true");

// 2. Reverse transition: mount with "0", flip storage to "1", remount
storage.miku_autoplay_next = "0";
sandbox.setupAutoNext(video);
assert.strictEqual(queueBtn.getAttribute("aria-checked"), "false");

storage.miku_autoplay_next = "1";
sandbox.setupAutoNext(video);
assert.strictEqual(queueBtn.getAttribute("aria-checked"), "true");

video.dispatchEvent(new globalThis.Event("ended"));
assert.strictEqual(upNextCalls, 1, "ended must trigger showUpNext after remount enabled auto-next");

queueBtn.dispatchEvent(new globalThis.Event("click"));
assert.strictEqual(storage.miku_autoplay_next, "0");
assert.strictEqual(queueBtn.getAttribute("aria-checked"), "false");
"""
        self._run_node(script)


if __name__ == "__main__":
    unittest.main()
