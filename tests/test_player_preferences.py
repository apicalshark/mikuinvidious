# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for persisting modern player preferences in localStorage.

Run with PYTHONPATH=python uv run python -m unittest discover -s tests.
"""

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"


def _find_node():
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    if not node_bin:
        raise unittest.SkipTest("node executable not found")
    return node_bin


class PlayerPreferencesTests(unittest.TestCase):
    def _run_node(self, script):
        node_bin = _find_node()
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_speed_persistence_and_live_skip(self):
        script = f"""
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
    this.hidden = false;
    this.children = [];
    this.offsetWidth = 100;
    this.offsetHeight = 100;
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
  get innerHTML() {{ return this._innerHTML || ""; }}
  set innerHTML(v) {{
    this._innerHTML = String(v);
    if (v === "") this.children = [];
  }}
  setAttribute(k, v) {{
    this.attrs.set(k, String(v));
    if (k.startsWith("data-")) {{
      const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[camel] = String(v);
    }}
  }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  contains(el) {{ return el === this || this._all().includes(el); }}
  appendChild(child) {{
    if (child && child.isFragment) {{
      child.children.forEach((c) => this.children.push(c));
    }} else if (child) {{
      this.children.push(child);
    }}
    return child;
  }}
  _all() {{
    const out = [];
    const walk = (node) => {{
      for (const ch of node.children || []) {{
        out.push(ch);
        walk(ch);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
  querySelectorAll(sel) {{
    return this._all().filter((el) => {{
      if (sel === "[data-speed-value]") return el.hasAttribute("data-speed-value");
      if (sel === "button[data-speed-rate]") return el.tagName === "BUTTON" && el.dataset.speedRate != null;
      if (sel === "button[data-danmaku-size]") return el.tagName === "BUTTON" && el.dataset.danmakuSize != null;
      if (sel === "[data-danmaku-size-value]") return el.hasAttribute("data-danmaku-size-value");
      if (sel === "button[data-video-qn]") return el.tagName === "BUTTON" && el.dataset.videoQn != null;
      if (sel === "button[data-video-qn].active") return el.tagName === "BUTTON" && el.dataset.videoQn != null && el.classList.contains("active");
      if (sel === "[data-resolution-value]") return el.hasAttribute("data-resolution-value");
      if (sel === "span") return el.tagName === "SPAN";
      return false;
    }});
  }}
}}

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

class MockEl extends EventTarget {{
  constructor(tag = "div") {{
    super();
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.style = {{}};
    this.textContent = "";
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
  contains(el) {{ return el === this; }}
  closest() {{ return null; }}
}}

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

class MockEl extends EventTarget {{
  constructor(tag = "div") {{
    super();
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.style = {{}};
    this.dataset = {{}};
    this.classList = {{
      _set: new Set(),
      add(...c) {{ c.forEach((x) => this._set.add(x)); }},
      remove(...c) {{ c.forEach((x) => this._set.delete(x)); }},
      toggle() {{}},
      contains(c) {{ return this._set.has(c); }},
    }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  getBoundingClientRect() {{ return {{ width: 640, height: 360 }}; }}
}}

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
globalThis.Element = MockEl;
globalThis.localStorage = localStorageMock;
globalThis.window = {{ I18n: {{ t: (k) => k }} }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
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
ctx.initDanmaku(video, container, controller);

if (pWin.dm_status !== false || hideCalls !== 1 || showCalls !== 0) {{
  throw new Error("Expected initDanmaku to respect miku_player_danmaku=0");
}}

pWin.toggleDanmaku();
if (pWin.dm_status !== true || showCalls !== 1 || store.get("miku_player_danmaku") !== "1") {{
  throw new Error("Expected toggleDanmaku to enable danmaku and persist '1'");
}}
if (dmBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected danmaku button aria-pressed='true' after toggle on");
}}

pWin.toggleDanmaku();
if (pWin.dm_status !== false || hideCalls !== 2 || store.get("miku_player_danmaku") !== "0") {{
  throw new Error("Expected second toggleDanmaku to hide danmaku and persist '0'");
}}
window.MikuPlayerUI.destroy();
"""
        self._run_node(script)

    def test_dash_quality_persistence_and_fallback(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");

const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const start = src.indexOf("class DashPlayerManager {{");
const end = src.indexOf("\\nclass ", start + 1);
const classSrc = end > start ? src.slice(start, end) : src.slice(start);

const store = new Map();
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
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

class MockEl extends EventTarget {{
  constructor() {{
    super();
    this.dataset = {{}};
    this.style = {{}};
    this.innerText = "";
    this.src = "";
    this.currentTime = 12;
    this.paused = true;
    this.duration = 120;
    this.play = () => Promise.resolve();
  }}
}}

const store = new Map();
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
}};

function runProgressive(initialSrc) {{
  const video = new MockEl();
  video.src = initialSrc;
  const label = new MockEl();
  let onSelectCb = null;

  const doc = new EventTarget();
  doc.getElementById = (id) => {{
    if (id === "player") return video;
    if (id === "current-quality-label") return label;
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
  return {{ video, label, onSelectCb }};
}}

const first = runProgressive("/proxy/video/BV1test_0_80.mp4");
first.onSelectCb({{ quality: 32, ext: ".mp4", new_description: "480P" }});
if (store.get("miku_player_quality") !== "32") {{
  throw new Error("Expected setupVodQuality to save '32', got " + store.get("miku_player_quality"));
}}

const second = runProgressive("/proxy/video/BV1test_0_80.mp4");
if (second.video.src !== "/proxy/video/BV1test_0_32.mp4" || second.label.innerText !== "480P") {{
  throw new Error("Expected progressive VOD to restore saved 480P source, got: " + second.video.src);
}}

store.set("miku_player_quality", "70");
const third = runProgressive("/proxy/video/BV1test_0_80.mp4");
if (third.video.src !== "/proxy/video/BV1test_0_64.mp4" || third.label.innerText !== "720P") {{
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

const store = new Map();
const localStorageMock = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => {{ store.set(k, String(v)); }},
}};

function runAutoNext(search, windowAto = false) {{
  const continueCb = new MockCheckbox();
  const colContinueCb = new MockCheckbox();
  const avswitch = new MockLink("/video/BV1test?listen=1");
  const video = new EventTarget();
  const doc = new EventTarget();
  doc.getElementById = (id) => {{
    if (id === "continue") return continueCb;
    if (id === "collection-continue") return colContinueCb;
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
  return {{ continueCb, colContinueCb, avswitch }};
}}

const r1 = runAutoNext("");
if (r1.continueCb.checked || r1.colContinueCb.checked) {{
  throw new Error("Expected default autoplay unchecked");
}}
r1.continueCb.checked = true;
r1.continueCb.dispatchEvent(new Event("change"));
if (store.get("miku_player_autoplay") !== "1" || !r1.colContinueCb.checked || !r1.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected #continue change to persist '1', sync collection checkbox, and update avswitch");
}}

const r2 = runAutoNext("");
if (!r2.continueCb.checked || !r2.colContinueCb.checked || !r2.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected saved autoplay '1' restored when ato param is absent");
}}

const r3 = runAutoNext("?ato=0", false);
if (r3.continueCb.checked || r3.colContinueCb.checked || r3.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected ?ato=0 to override saved autoplay '1'");
}}
if (store.get("miku_player_autoplay") !== "1") {{
  throw new Error("Expected ?ato=0 override not to overwrite localStorage without user toggle");
}}

r2.colContinueCb.checked = false;
r2.colContinueCb.dispatchEvent(new Event("change"));
if (store.get("miku_player_autoplay") !== "0" || r2.continueCb.checked || r2.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected #collection-continue change to persist '0', sync #continue, and remove ato=1");
}}

const r4 = runAutoNext("?ato=1", true);
if (!r4.continueCb.checked || !r4.colContinueCb.checked || !r4.avswitch.href.includes("ato=1")) {{
  throw new Error("Expected ?ato=1 to override saved autoplay '0'");
}}
"""
        self._run_node(script)

    def test_storage_errors_handled_gracefully(self):
        script = f"""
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
    this.checked = false;
    this.children = [];
    this.classList = {{
      _set: new Set(),
      add(...c) {{ c.forEach((x) => this._set.add(x)); }},
      remove(...c) {{ c.forEach((x) => this._set.delete(x)); }},
      toggle() {{}},
      contains(c) {{ return this._set.has(c); }},
    }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  contains(el) {{ return el === this; }}
}}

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


if __name__ == "__main__":
    unittest.main()
