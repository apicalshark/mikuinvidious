# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for StreamRecoveryController across Live FLV, VOD FLV, and Live HLS."""

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"


def _build_harness(body_js: str) -> str:
    return f"""
const fs = require("fs");
const vm = require("vm");
const crypto = require("crypto");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const doc = new MockEl("document");
doc.body = new MockEl("body");
doc.appendChild(doc.body);
doc.createElement = (tag) => {{
  const el = new MockEl(tag);
  const origQuery = el.querySelector.bind(el);
  el.querySelector = (sel) => {{
    const found = origQuery(sel);
    if (found) return found;
    if ((sel === ".text-xl" || sel === ".text-sm") && el.innerHTML.includes(sel.slice(1))) {{
      const child = new MockEl("div", {{ classes: [sel.slice(1)] }});
      el.appendChild(child);
      return child;
    }}
    return null;
  }};
  return el;
}};
doc.getElementById = (id) => doc.querySelector("#" + id);
const container = new MockEl("div", {{ id: "miku-player" }});
const video = new MockEl("video", {{ id: "player" }});
video.currentTime = 0;
video.paused = false;
video.seeking = false;
video.readyState = 4;
video.buffered = {{ length: 0 }};
video.play = () => Promise.resolve();
video.pause = () => {{ video.paused = true; }};
video.load = () => {{}};
container.appendChild(video);
doc.body.appendChild(container);

const announcements = [];
const win = new EventTarget();
win.location = {{ href: "https://example.test/live/12345", origin: "https://example.test" }};
win.is_live = true;
win.current_vid = "12345";
win.live_format = "flv";
win.supported_src = [
  {{ quality: 10000, new_description: "1080p", url: "/proxy/live/12345_10000" }},
  {{ quality: 400, new_description: "720p", url: "/proxy/live/12345_400" }},
];
win.helpers = {{
  announce(msg, politeness) {{
    announcements.push({{ msg, politeness }});
  }},
}};
win.getComputedStyle = () => ({{ position: "relative" }});

const timers = [];
let nextTimerId = 1;
const fakeSetTimeout = (fn, ms) => {{
  const id = nextTimerId++;
  timers.push({{ id, fn, ms, cleared: false, fired: false }});
  return id;
}};
const fakeClearTimeout = (id) => {{
  const t = timers.find((item) => item.id === id);
  if (t) t.cleared = true;
}};
const runNextTimer = () => {{
  const next = timers.find((t) => !t.cleared && !t.fired);
  if (!next) return null;
  next.fired = true;
  next.fn();
  return next;
}};
const activeTimers = () => timers.filter((t) => !t.cleared && !t.fired);

const intervals = [];
const fakeSetInterval = (fn, ms) => {{
  const id = intervals.length + 1;
  intervals.push({{ id, fn, ms, cleared: false }});
  return id;
}};
const fakeClearInterval = (id) => {{
  const entry = intervals.find((e) => e.id === id);
  if (entry) entry.cleared = true;
}};

const mpegtsPlayers = [];
const mockMpegts = {{
  isSupported: () => true,
  Events: {{
    ERROR: "error",
    MEDIA_INFO: "media_info",
    METADATA_RECEIVED: "metadata_received",
    STATISTICS_INFO: "statistics_info",
  }},
  createPlayer(mediaDataSource, config) {{
    const p = {{
      mediaDataSource,
      config,
      handlers: new Map(),
      destroyed: false,
      attachMediaElement() {{}},
      load() {{}},
      play() {{ return Promise.resolve(); }},
      pause() {{}},
      unload() {{}},
      detachMediaElement() {{}},
      destroy() {{ this.destroyed = true; }},
      on(ev, fn) {{ this.handlers.set(ev, fn); }},
    }};
    mpegtsPlayers.push(p);
    return p;
  }},
}};

const hlsInstances = [];
class MockHls {{
  static isSupported() {{ return true; }}
  static Events = {{
    MANIFEST_PARSED: "hlsManifestParsed",
    ERROR: "hlsError",
    LEVEL_SWITCHED: "hlsLevelSwitched",
  }};
  static ErrorTypes = {{
    NETWORK_ERROR: "networkError",
    MEDIA_ERROR: "mediaError",
    OTHER_ERROR: "otherError",
  }};
  constructor(config) {{
    this.config = config;
    this.handlers = new Map();
    this.startLoadCalls = 0;
    this.recoverMediaCalls = 0;
    this.destroyed = false;
    this.levels = [{{ height: 720 }}, {{ height: 1080 }}];
    this.currentLevel = -1;
    hlsInstances.push(this);
  }}
  loadSource(url) {{ this.loadedSource = url; }}
  attachMedia(v) {{ this.attachedMedia = v; }}
  on(ev, fn) {{ this.handlers.set(ev, fn); }}
  startLoad() {{ this.startLoadCalls += 1; }}
  recoverMediaError() {{ this.recoverMediaCalls += 1; }}
  destroy() {{ this.destroyed = true; }}
}}

const ctx = vm.createContext({{
  console: {{ log() {{}}, warn() {{}}, error() {{}} }},
  document: doc,
  window: win,
  Event,
  URL,
  URLSearchParams,
  Blob,
  Uint8Array,
  Request,
  AbortController,
  Math,
  Date,
  crypto: crypto.webcrypto,
  navigator: {{ sendBeacon: () => true }},
  Hls: MockHls,
  mpegts: mockMpegts,
  setTimeout: fakeSetTimeout,
  clearTimeout: fakeClearTimeout,
  setInterval: fakeSetInterval,
  clearInterval: fakeClearInterval,
}});

vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
ctx.I18n = win.I18n;
vm.runInContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);
const {{ LiveStreamManager, VodStreamManager }} = vm.runInContext(
  "({{ LiveStreamManager, VodStreamManager }})",
  ctx
);
ctx.LiveStreamManager = LiveStreamManager;
ctx.VodStreamManager = VodStreamManager;

function assert(cond, msg) {{
  if (!cond) throw new Error(msg);
}}

{body_js}
"""


class StreamRecoveryTests(unittest.TestCase):
    def test_live_stream_manager_caps_retries_and_handles_manual_retry_and_stream_end(self):
        script = _build_harness(
            """
const mgr = new ctx.LiveStreamManager(video, "/proxy/live/12345_10000?format=flv");
mgr.init();
assert(mpegtsPlayers.length === 1, "expected initial mpegts player");

const delays = [];
for (let attempt = 1; attempt <= 5; attempt++) {
  const activePlayer = mpegtsPlayers[mpegtsPlayers.length - 1];
  activePlayer.handlers.get("error")("NetworkError", "HttpStatusCodeInvalid");
  const pill = container.querySelector("[data-stream-recovery-pill]");
  assert(pill !== null, "expected reconnecting pill on attempt " + attempt);
  assert(!pill.className.includes("backdrop-blur"), "pill must not use backdrop-blur");
  assert(!pill.className.includes("opacity-0"), "pill must not use opacity-0");
  const statusEl = pill.querySelector("[data-recovery-status]");
  assert(
    statusEl.textContent === `Reconnecting (${attempt}/5)...`,
    "unexpected pill text: " + statusEl.textContent
  );
  assert(
    announcements[announcements.length - 1].politeness === "polite",
    "expected polite announcement during backoff"
  );
  const fired = runNextTimer();
  assert(fired !== null, "expected backoff timer for attempt " + attempt);
  delays.push(fired.ms);
}

assert(delays[0] >= 1500 && delays[0] < 1800, "attempt 1 delay out of range: " + delays[0]);
assert(delays[1] >= 3000 && delays[1] < 3300, "attempt 2 delay out of range: " + delays[1]);
assert(delays[2] >= 6000 && delays[2] < 6300, "attempt 3 delay out of range: " + delays[2]);
assert(delays[3] >= 10000 && delays[3] < 10300, "attempt 4 delay out of range: " + delays[3]);
assert(delays[4] >= 10000 && delays[4] < 10300, "attempt 5 delay out of range: " + delays[4]);
assert(mpegtsPlayers.length === 6, "expected 1 initial + 5 retry players, got " + mpegtsPlayers.length);

// 6th failure exhausts retries -> terminal overlay
mpegtsPlayers[mpegtsPlayers.length - 1].handlers.get("error")("NetworkError", "offline");
assert(activeTimers().length === 0, "expected no pending timers after exhaustion");
assert(container.querySelector("[data-stream-recovery-pill]") === null, "pill should be removed on exhaustion");
const overlay = container.querySelector("[data-stream-recovery-overlay]");
assert(overlay !== null, "expected terminal recovery overlay");
assert(!overlay.className.includes("backdrop-blur"), "overlay must not use backdrop-blur");
assert(
  announcements[announcements.length - 1].politeness === "assertive",
  "expected assertive announcement on terminal failure"
);
const biliLink = overlay.querySelector("[data-recovery-bilibili-link]");
assert(biliLink !== null, "expected Watch on Bilibili link on live stream");
assert(biliLink.href === "https://live.bilibili.com/12345", "unexpected Bilibili URL: " + biliLink.href);

// Manual retry resets attempts and creates a new player
const retryBtn = overlay.querySelector("[data-recovery-retry]");
retryBtn.dispatchEvent(new Event("click"));
assert(container.querySelector("[data-stream-recovery-overlay]") === null, "overlay should close on manual retry");
assert(mgr.recovery.attempts === 0, "expected attempts reset on manual retry");
assert(mpegtsPlayers.length === 7, "expected new player after manual retry");

// Simulate steady playback advancement -> keeps attempts at 0
video.currentTime = 10;
video.dispatchEvent(new Event("playing"));
video.currentTime = 11;
video.dispatchEvent(new Event("timeupdate"));
assert(mgr.recovery.attempts === 0, "expected attempts 0 after steady playback");

// 16 zero-speed stall ticks after stabilization trigger recovery
mgr.initTime = Date.now() - 20000;
const statsHandler = mpegtsPlayers[mpegtsPlayers.length - 1].handlers.get("statistics_info");
for (let i = 0; i < 16; i++) {
  statsHandler({ speed: 0 });
}
const pillAfterStall = container.querySelector("[data-stream-recovery-pill]");
assert(pillAfterStall !== null, "expected pill after 16 zero-speed ticks");
// Retry now cancels pending timer and executes immediately
const retryNowBtn = pillAfterStall.querySelector("[data-recovery-retry-now]");
retryNowBtn.dispatchEvent(new Event("click"));
assert(activeTimers().length === 0, "Retry now should cancel pending timer");
assert(mpegtsPlayers.length === 8, "Retry now should trigger immediate reconnect");

// Stream ended clears recovery and shows stream-ended overlay instead of reconnecting
const metaHandler = mpegtsPlayers[mpegtsPlayers.length - 1].handlers.get("metadata_received");
metaHandler({ __stream_ended__: true });
assert(mgr.streamEnded === true, "expected streamEnded to be true");
assert(container.querySelector("[data-stream-recovery-pill]") === null, "pill should clear on stream end");
assert(doc.getElementById("stream-ended-overlay") !== null, "expected stream-ended-overlay");
const countBeforeEndErr = mpegtsPlayers.length;
mpegtsPlayers[mpegtsPlayers.length - 1].handlers.get("error")("NetworkError", "eof");
assert(mpegtsPlayers.length === countBeforeEndErr, "must not reconnect after streamEnded");
assert(activeTimers().length === 0, "no timers scheduled after streamEnded");

mgr.destroy();
"""
        )
        assert_node_script(self, script)

    def test_vod_stream_manager_preserves_timestamp_and_resets_after_playback(self):
        script = _build_harness(
            """
win.is_live = false;
const vod = new ctx.VodStreamManager(video, "/proxy/video/BV1xx411c7xx_0_80.flv");
vod.init();
assert(mpegtsPlayers.length === 1, "expected initial VOD player");

video.currentTime = 142.5;
for (let attempt = 1; attempt <= 5; attempt++) {
  mpegtsPlayers[mpegtsPlayers.length - 1].handlers.get("error")("NetworkError", "drop");
  // Simulate video element resetting currentTime to 0 before seek completes
  video.currentTime = 0;
  assert(vod._resumeTargetTime === 142.5, "saved timestamp must not be overwritten with 0");
  const fired = runNextTimer();
  assert(fired !== null, "expected backoff timer for VOD attempt " + attempt);
}

// 6th error exhausts retries
mpegtsPlayers[mpegtsPlayers.length - 1].handlers.get("error")("NetworkError", "drop");
const overlay = container.querySelector("[data-stream-recovery-overlay]");
assert(overlay !== null, "expected VOD terminal overlay");
assert(
  overlay.querySelector("[data-recovery-bilibili-link]") === null,
  "VOD terminal overlay should not show live Watch on Bilibili link"
);

// Manual retry restores playback and seeks to saved timestamp on loadedmetadata
overlay.querySelector("[data-recovery-retry]").dispatchEvent(new Event("click"));
video.dispatchEvent(new Event("loadedmetadata"));
assert(video.currentTime === 142.5, "expected seek to saved timestamp 142.5, got " + video.currentTime);

// Steady playback advancement clears saved timestamp and resets attempts
video.dispatchEvent(new Event("playing"));
video.currentTime = 143.5;
video.dispatchEvent(new Event("timeupdate"));
assert(vod._resumeTargetTime === 0, "expected _resumeTargetTime cleared after steady playback");
assert(vod.recovery.attempts === 0, "expected attempts reset after steady playback");

vod.destroy();
assert(activeTimers().length === 0, "expected no timers after VOD destroy");
"""
        )
        assert_node_script(self, script)

    def test_live_hls_bounds_fatal_recovery_and_handles_unrecoverable_and_teardown(self):
        script = _build_harness(
            """
win.is_live = true;
win.live_format = "hls";
ctx.mountLiveHlsPlayer(video, "/proxy/live/12345_10000?format=hls", null);
assert(hlsInstances.length === 1, "expected initial Hls instance");
const hls1 = hlsInstances[0];
const onErr1 = hls1.handlers.get("hlsError");

// 3 fatal network errors + 2 fatal media errors = 5 bounded attempts
for (let i = 1; i <= 3; i++) {
  onErr1("hlsError", { fatal: true, type: MockHls.ErrorTypes.NETWORK_ERROR });
  assert(container.querySelector("[data-stream-recovery-pill]") !== null, "expected pill on HLS net error");
  assert(runNextTimer() !== null, "expected backoff timer on HLS net error");
}
assert(hls1.startLoadCalls === 3, "expected 3 startLoad calls, got " + hls1.startLoadCalls);

for (let i = 1; i <= 2; i++) {
  onErr1("hlsError", { fatal: true, type: MockHls.ErrorTypes.MEDIA_ERROR });
  assert(runNextTimer() !== null, "expected backoff timer on HLS media error");
}
assert(hls1.recoverMediaCalls === 2, "expected 2 recoverMediaError calls, got " + hls1.recoverMediaCalls);

// 6th fatal error exhausts retries -> destroys hls and opens terminal overlay
onErr1("hlsError", { fatal: true, type: MockHls.ErrorTypes.NETWORK_ERROR });
assert(hls1.destroyed === true, "expected hls.destroy() on exhaustion");
const overlay1 = container.querySelector("[data-stream-recovery-overlay]");
assert(overlay1 !== null, "expected terminal overlay on HLS exhaustion");

// Manual retry remounts a fresh Hls instance cleanly
overlay1.querySelector("[data-recovery-retry]").dispatchEvent(new Event("click"));
assert(hlsInstances.length === 2, "expected remounted Hls instance on manual retry");
assert(container.querySelector("[data-stream-recovery-overlay]") === null, "overlay should close on remount");

// Unrecoverable fatal error destroys immediately and shows terminal overlay without backoff timer
const hls2 = hlsInstances[1];
hls2.handlers.get("hlsError")("hlsError", { fatal: true, type: MockHls.ErrorTypes.OTHER_ERROR });
assert(hls2.destroyed === true, "expected immediate hls.destroy() on OTHER_ERROR");
assert(activeTimers().length === 0, "expected no backoff timer on OTHER_ERROR");
const overlay2 = container.querySelector("[data-stream-recovery-overlay]");
assert(overlay2 !== null, "expected immediate terminal overlay on OTHER_ERROR");

// Manual retry remounts a 3rd Hls instance, then bfcache teardown clears pending timer & pill
overlay2.querySelector("[data-recovery-retry]").dispatchEvent(new Event("click"));
assert(hlsInstances.length === 3, "expected 3rd Hls instance");
hlsInstances[2].handlers.get("hlsError")("hlsError", { fatal: true, type: MockHls.ErrorTypes.NETWORK_ERROR });
assert(activeTimers().length === 1, "expected 1 pending timer before teardown");
assert(container.querySelector("[data-stream-recovery-pill]") !== null, "expected pill before teardown");

ctx.teardownMikuPlayerForBfcache();
assert(activeTimers().length === 0, "expected pending timers cleared on teardown");
assert(container.querySelector("[data-stream-recovery-pill]") === null, "expected pill removed on teardown");
assert(hlsInstances[2].destroyed === true, "expected hls destroyed on teardown");
"""
        )
        assert_node_script(self, script)

    def test_vod_flv_lazy_loads_mpegts_and_guards_undefined_global(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

const doc = new globalThis.EventTarget();
doc.readyState = "complete";
doc.body = new MockEl("body");
doc.head = new MockEl("head");
doc.documentElement = new MockEl("html");
doc.createElement = (tag) => createMockElement(tag);
doc.createElementNS = (_ns, tag) => createMockElement(tag);
doc.createDocumentFragment = () => createMockFragment();
doc.getElementById = (id) => doc.body.querySelector("#" + id);
doc.querySelector = (sel) => doc.body.querySelector(sel) || doc.head.querySelector(sel);
doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

const appendedScripts = [];
const origAppend = doc.head.appendChild.bind(doc.head);
doc.head.appendChild = (el) => {{
  appendedScripts.push(el);
  return origAppend(el);
}};

const video = createMockElement("video");
video.id = "player";
video.src = "/proxy/video/BV1test_0_80.flv";
video.currentTime = 42;
video.paused = false;
video.play = () => Promise.resolve();
video.pause = () => {{}};
video.load = () => {{}};
doc.body.appendChild(video);

const label = createMockElement("span");
label.id = "current-quality";
label.innerText = "720P";
doc.body.appendChild(label);

const mpegtsCreated = [];
let onSelectVideoCb = null;

const win = new globalThis.EventTarget();
win.location = {{ href: "https://miku.example/video/BV1test", pathname: "/video/BV1test", search: "", protocol: "https:" }};
win.current_vid = "BV1test";
win.idx = 0;
win.is_live = false;
win.is_dash = false;
win.is_audio = false;
win.supported_src = [
  {{ quality: 80, new_description: "1080P", ext: ".flv" }},
  {{ quality: 64, new_description: "720P", ext: ".mp4" }},
];
win.MikuPlayerUI = {{
  setupVodMenu(cfg) {{
    onSelectVideoCb = cfg.onSelectVideo;
  }},
}};

const ctx = {{
  console,
  Promise,
  Map,
  Set,
  URL,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  JSON,
  Error,
  Event: globalThis.Event,
  CustomEvent: globalThis.CustomEvent,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  document: doc,
  window: win,
  location: win.location,
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
}};
ctx.globalThis = ctx;

const vmCtx = vm.createContext(ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), vmCtx);
const exported = vm.runInContext(
  fs.readFileSync({str(player_js)!r}, "utf8") +
    "\\n;({{ VodStreamManager, setupVodQuality }});",
  vmCtx
);

// 1. VodStreamManager.init() must not throw when mpegts is undefined
const standalone = new exported.VodStreamManager(video, "/proxy/video/BV1test_0_80.flv");
standalone.init();
assert.strictEqual(standalone.player, null);

// 2. setupVodQuality() switching to .flv lazy-loads mpegts.js, binds loadedmetadata, and updates label
exported.setupVodQuality(video, label);
assert.strictEqual(typeof onSelectVideoCb, "function");
onSelectVideoCb({{ quality: 80, new_description: "1080P", ext: ".flv" }});
assert.strictEqual(label.innerText, "1080P");
assert.strictEqual(appendedScripts.length, 1);
assert.strictEqual(appendedScripts[0].src, "/static/vjs/mpegts.js");

// Trigger loadedmetadata before mpegts resolves -> seek restore must still work
video.currentTime = 0;
video.dispatchEvent(new globalThis.Event("loadedmetadata"));
assert.strictEqual(video.currentTime, 42);

// Now finish loading mpegts.js
vmCtx.mpegts = {{
  isSupported: () => true,
  Events: {{ ERROR: "error" }},
  createPlayer(cfg) {{
    const p = {{
      cfg,
      attachMediaElement() {{}},
      load() {{}},
      play: () => Promise.resolve(),
      on() {{}},
      destroy() {{ this.destroyed = true; }},
    }};
    mpegtsCreated.push(p);
    return p;
  }},
}};
appendedScripts[0].onload();

(async () => {{
  await Promise.resolve();
  await Promise.resolve();
  assert.strictEqual(mpegtsCreated.length, 1);
  assert.ok(mpegtsCreated[0].cfg.url.endsWith("/proxy/video/BV1test_0_80.flv"));

  // 3. Stale switch away before mpegts load completes cancels stale init
  delete vmCtx.mpegts;
  win.helpers._scriptPromises.clear();
  onSelectVideoCb({{ quality: 80, new_description: "1080P", ext: ".flv" }});
  assert.strictEqual(appendedScripts.length, 2);
  onSelectVideoCb({{ quality: 64, new_description: "720P", ext: ".mp4" }});
  vmCtx.mpegts = {{
    isSupported: () => true,
    Events: {{ ERROR: "error" }},
    createPlayer() {{
      throw new Error("stale mpegts player must not initialize after quality switch");
    }},
  }};
  appendedScripts[1].onload();
  await Promise.resolve();
  await Promise.resolve();
  assert.strictEqual(win.vodManager, null);
  assert.strictEqual(label.innerText, "720P");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_mpegts_fallback_attaches_native_error_recovery_and_respects_active_manager(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

function runScenario(mode) {{
  const doc = new globalThis.EventTarget();
  doc.readyState = "complete";
  doc.body = new MockEl("body");
  doc.head = new MockEl("head");
  doc.documentElement = new MockEl("html");
  doc.createElement = (tag) => createMockElement(tag);
  doc.createElementNS = (_ns, tag) => createMockElement(tag);
  doc.createDocumentFragment = () => createMockFragment();
  doc.getElementById = (id) => doc.body.querySelector("#" + id);
  doc.querySelector = (sel) => doc.body.querySelector(sel) || doc.head.querySelector(sel);
  doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

  const appendedScripts = [];
  const origAppend = doc.head.appendChild.bind(doc.head);
  doc.head.appendChild = (el) => {{
    appendedScripts.push(el);
    return origAppend(el);
  }};

  const video = createMockElement("video");
  video.id = "player";
  video.src = "/proxy/video/BV1test_0_64.mp4";
  video.currentTime = 0;
  video.paused = false;
  video.play = () => Promise.resolve();
  video.pause = () => {{}};
  video.load = () => {{}};
  doc.body.appendChild(video);

  const win = new globalThis.EventTarget();
  win.location = {{ href: "https://miku.example/video/BV1test", pathname: "/video/BV1test", search: "", protocol: "https:" }};
  win.current_vid = "BV1test";
  win.idx = 0;
  win.is_live = false;
  win.is_dash = false;
  win.is_audio = false;
  win.supported_src = [
    {{ quality: 80, new_description: "1080P", ext: ".flv" }},
    {{ quality: 64, new_description: "720P", ext: ".mp4" }},
  ];

  const ctx = {{
    console: {{ log() {{}}, warn() {{}}, error() {{}} }},
    Promise,
    Map,
    Set,
    URL,
    URLSearchParams,
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    JSON,
    Error,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {{}},
    document: doc,
    window: win,
    location: win.location,
    localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  }};
  ctx.globalThis = ctx;

  let recoveryCalls = 0;
  const vmCtx = vm.createContext(
    Object.assign(ctx, {{ __recoveryHook: () => {{ recoveryCalls += 1; }} }})
  );
  vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), vmCtx);
  vm.runInContext(
    fs.readFileSync({str(player_js)!r}, "utf8") +
      "\\ntriggerNativeRecovery = () => {{ __recoveryHook(); }};",
    vmCtx
  );

  win.initMikuPlayer();
  assert.strictEqual(appendedScripts.length, 1);

  if (mode === "network_error") {{
    appendedScripts[0].onerror(new Error("network failed"));
  }} else {{
    vmCtx.mpegts = {{ isSupported: () => false }};
    appendedScripts[0].onload();
  }}

  return (async () => {{
    await Promise.resolve();
    await Promise.resolve();
    assert.strictEqual(win.vodManager, null, mode + ": vodManager should clear on fallback");
    assert.strictEqual(typeof video.onerror, "function", mode + ": video.onerror must be attached");

    for (const code of [2, 3, 4]) {{
      video.error = {{ code, message: "err-" + code }};
      video.onerror();
    }}
    assert.strictEqual(recoveryCalls, 3, mode + ": expected recovery on error codes 2, 3, 4");

    win.vodManager = {{ active: true }};
    video.error = {{ code: 3, message: "ignored while manager active" }};
    video.onerror();
    assert.strictEqual(recoveryCalls, 3, mode + ": must ignore native error while vodManager active");
  }})();
}}

(async () => {{
  await runScenario("network_error");
  await runScenario("unsupported");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_flv_bfcache_teardown_preserves_url_and_restores_vod_manager(self):
        script = _build_harness(
            """
win.is_live = false;
win.is_dash = false;
win.is_audio = false;
win.current_vid = "BV1bfcache1";
win.idx = 0;
win.supported_src = [
  { quality: 80, new_description: "1080P", ext: ".flv" },
  { quality: 64, new_description: "720P", ext: ".mp4" },
];
video.src = "/proxy/video/BV1bfcache1_0_64.mp4";
video.removeAttribute = (name) => {
  if (name === "src") video.src = "";
};

win.initMikuPlayer();
assert(win.vodManager !== null, "expected initial VodStreamManager");
assert(win.vodManager.url === "/proxy/video/BV1bfcache1_0_80.flv", "unexpected initial FLV URL");
assert(video._flvFallbackTried === true, "expected _flvFallbackTried to be set");

// Simulate MSE attaching a blob URL during playback and advancing to 55s
video.src = "blob:https://example.test/1234-5678";
video.currentTime = 55;

win.teardownMikuPlayerForBfcache();
assert(win.vodManager === null, "vodManager should be destroyed on pagehide");
assert(video.src === "", "blob: src should be cleared on pagehide");
assert(win._mikuBfcacheVodUrl === "/proxy/video/BV1bfcache1_0_80.flv", "FLV URL must be saved on pagehide");
assert(video._flvFallbackTried === undefined, "_flvFallbackTried must be cleared on pagehide");

const countBeforeRestore = mpegtsPlayers.length;
win.restoreMikuPlayerFromBfcache({ persisted: true });
assert(win._mikuBfcacheVodUrl === null, "saved FLV URL must be cleared after restore");
assert(win.vodManager !== null, "VodStreamManager must be recreated on pageshow restore");
assert(win.vodManager.url === "/proxy/video/BV1bfcache1_0_80.flv", "restored FLV URL mismatch");
assert(mpegtsPlayers.length === countBeforeRestore + 1, "expected new mpegts player on restore");
"""
        )
        assert_node_script(self, script)

    def test_vod_quality_switch_respects_paused_flv_autoplay_and_attaches_native_error_recovery(self):
        script = _build_harness(
            """
win.is_live = false;
win.is_dash = false;
win.is_audio = false;
win.current_vid = "BV1switch1";
win.idx = 0;
win.supported_src = [
  { quality: 80, new_description: "1080P", ext: ".flv" },
  { quality: 64, new_description: "720P", ext: ".mp4" },
];

let capturedOnSelect = null;
win.MikuPlayerUI = {
  mount() {},
  setupVodMenu(opts) {
    capturedOnSelect = opts.onSelectVideo;
  },
};

// Track play() calls on created mpegts players
const origCreate = mockMpegts.createPlayer;
const playCounts = [];
mockMpegts.createPlayer = (mediaDataSource, config) => {
  const p = origCreate(mediaDataSource, config);
  let plays = 0;
  p.play = () => {
    plays += 1;
    return Promise.resolve();
  };
  p.getPlayCount = () => plays;
  playCounts.push(p);
  return p;
};

// 1. VodStreamManager.init({ autoplay: false }) skips player.play()
const mgrPaused = new VodStreamManager(video, "/proxy/video/BV1switch1_0_80.flv");
mgrPaused.init({ autoplay: false });
assert(playCounts[playCounts.length - 1].getPlayCount() === 0, "expected autoplay:false to skip player.play()");
mgrPaused.destroy();

// 2. VodStreamManager.init() defaults to autoplay:true and calls player.play()
const mgrAuto = new VodStreamManager(video, "/proxy/video/BV1switch1_0_80.flv");
mgrAuto.init();
assert(playCounts[playCounts.length - 1].getPlayCount() === 1, "expected default init() to call player.play()");
mgrAuto.destroy();

// 3. setupVodQuality (wired via initMikuPlayer) when paused switching to FLV passes autoplay:false
video.src = "/proxy/video/BV1switch1_0_64.mp4";
win.initMikuPlayer();
assert(typeof capturedOnSelect === "function", "expected onSelectVideo callback");
video.paused = true;
video.currentTime = 12;
video.onerror = null;
capturedOnSelect({ quality: 80, new_description: "1080P", ext: ".flv" });
assert(playCounts[playCounts.length - 1].getPlayCount() === 0, "expected paused FLV quality switch not to autoplay");

// 4. setupVodQuality switching to non-FLV MP4 attaches native error recovery
video.onerror = null;
capturedOnSelect({ quality: 64, new_description: "720P", ext: ".mp4" });
assert(win.vodManager === null, "expected vodManager cleared on MP4 switch");
assert(typeof video.onerror === "function", "expected attachNativeErrorRecovery on MP4 switch");

// 5. setupVodQuality switching to FLV when mpegts is unsupported falls back to native error recovery
mockMpegts.isSupported = () => false;
video.onerror = null;
capturedOnSelect({ quality: 80, new_description: "1080P", ext: ".flv" });
assert(win.vodManager === null, "expected vodManager cleared on unsupported FLV fallback");
assert(typeof video.onerror === "function", "expected attachNativeErrorRecovery on FLV fallback");
"""
        )
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
