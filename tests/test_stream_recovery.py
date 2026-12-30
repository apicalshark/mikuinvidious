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
ctx.mountLiveHlsPlayer(video, "/proxy/live/12345_10000?format=hls");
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

// 2. setupVodQuality() switching to .flv lazy-loads mpegts.js and binds loadedmetadata
exported.setupVodQuality(video);
assert.strictEqual(typeof onSelectVideoCb, "function");
onSelectVideoCb({{ quality: 80, new_description: "1080P", ext: ".flv" }});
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
  win.MediaSource = function () {{}};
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

    def test_progressive_query_flag_bypasses_dash_and_preserves_paywall(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        import miku.dash.fetch as dash_fetch
        import miku.views.video as video_view

        async def _run():
            sample_dash = {
                "dash": {
                    "video": [
                        {
                            "id": 80,
                            "baseUrl": "https://cdn.example/v.m4s",
                            "SegmentBase": {"Initialization": "0-100", "indexRange": "101-200"},
                        }
                    ],
                    "audio": [],
                },
                "support_formats": [{"quality": 80, "new_description": "1080P"}],
            }
            prog_sources = [{"quality": 80, "new_description": "1080P", "ext": ".mp4"}]
            captured_ctx = []

            async def _fake_render(_tpl, **ctx):
                captured_ctx.append(ctx)
                return "rendered"

            with (
                patch.object(video_view, "cache_get", AsyncMock(return_value=None)),
                patch.object(video_view, "_get_subtitles", AsyncMock(return_value=[])),
                patch.object(
                    video_view, "_resolve_progressive_sources", AsyncMock(return_value=prog_sources)
                ) as mock_prog,
                patch.object(video_view, "render_template_with_theme", side_effect=_fake_render),
                patch.object(dash_fetch, "_load_dash_data", AsyncMock(return_value=sample_dash)),
                patch.object(video_view.video, "make_video") as mock_make_video,
            ):
                mock_v = mock_make_video.return_value
                mock_v.get_info = AsyncMock(return_value={"pic": "", "title": "Test"})

                async with video_view.app.test_request_context("/api/component/player/BV1JThqzwEGq/0?progressive=1"):
                    await video_view.api_component_player("BV1JThqzwEGq", 0)

                self.assertEqual(mock_prog.await_count, 1)
                self.assertFalse(captured_ctx[-1]["is_dash"])
                self.assertEqual(captured_ctx[-1]["dash_url"], "")
                self.assertFalse(captured_ctx[-1]["paywall"])

            # Paywall gating is still preserved even when progressive=1 is passed
            paywall_dash = {"paywall": True, "dash": {}}
            with (
                patch.object(video_view, "cache_get", AsyncMock(return_value=None)),
                patch.object(video_view, "_get_subtitles", AsyncMock(return_value=[])),
                patch.object(video_view, "render_template_with_theme", side_effect=_fake_render),
                patch.object(dash_fetch, "_load_dash_data", AsyncMock(return_value=paywall_dash)),
                patch.object(video_view.video, "make_video") as mock_make_video,
            ):
                mock_v = mock_make_video.return_value
                mock_v.get_info = AsyncMock(return_value={"pic": "", "title": "Paid"})

                async with video_view.app.test_request_context("/api/component/player/BV1JThqzwEGq/0?progressive=1"):
                    await video_view.api_component_player("BV1JThqzwEGq", 0)

                self.assertTrue(captured_ctx[-1]["paywall"])
                self.assertFalse(captured_ctx[-1]["is_dash"])
                self.assertEqual(captured_ctx[-1]["supported_src"], [])

        asyncio.run(_run())

    def test_comments_js_appends_progressive_flag_when_mse_unsupported(self):
        comments_js = ROOT / "static" / "themes" / "modern" / "js" / "comments.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const src = fs.readFileSync({str(comments_js)!r}, "utf8");

async function runCase(mseProp) {{
  const fetched = [];
  let domReady = null;
  const placeholder = {{
    innerHTML: "<div>loading</div>",
    querySelectorAll() {{ return []; }},
    appendChild() {{}},
  }};
  const doc = {{
    addEventListener(ev, fn) {{ if (ev === "DOMContentLoaded") domReady = fn; }},
    getElementById(id) {{ return id === "player-placeholder-wrapper" ? placeholder : null; }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
    createElement() {{ return {{ style: {{}}, dataset: {{}}, classList: {{ add() {{}} }}, setAttribute() {{}}, appendChild() {{}}, append() {{}}, addEventListener() {{}}, innerHTML: "" }}; }},
  }};
  const win = {{
    current_vid: "BV1JThqzwEGq",
    idx: 0,
    ep_id: "",
    is_audio: false,
    ato: false,
    location: {{ href: "https://miku.test/video/BV1JThqzwEGq", search: "" }},
    fetch: async (url) => {{
      fetched.push(url);
      return {{ ok: true, text: async () => "<div></div>" }};
    }},
  }};
  if (mseProp) win[mseProp] = function () {{}};
  const ctx = {{
    console: {{ log() {{}}, warn() {{}}, error() {{}} }},
    I18n: {{ t: (k) => k }},
    document: doc,
    window: win,
    fetch: win.fetch,
    URLSearchParams,
    IntersectionObserver: function () {{ return {{ observe() {{}}, disconnect() {{}} }}; }},
    setTimeout,
    clearTimeout,
  }};
  vm.runInNewContext(src, ctx);
  assert.strictEqual(typeof domReady, "function");
  domReady();
  await Promise.resolve();
  await Promise.resolve();
  return fetched.find((u) => u.includes("/api/component/player/")) || "";
}}

(async () => {{
  const noMseUrl = await runCase(null);
  assert.ok(noMseUrl.includes("progressive=1"), "Expected progressive=1 when MSE unsupported, got " + noMseUrl);

  for (const prop of ["MediaSource", "ManagedMediaSource", "WebKitMediaSource"]) {{
    const url = await runCase(prop);
    assert.ok(!url.includes("progressive=1"), "Expected no progressive=1 when " + prop + " exists, got " + url);
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_dash_mse_capability_progressive_fallback_and_manual_retry_script_reload(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const src = fs.readFileSync({str(player_js)!r}, "utf8");

function makeEnv({{ hasMse = true, hasDashjs = true, fetchHtml = '<video id="player" src="/proxy/video/BV1test_0_64.mp4"></video>', fetchOk = true }}) {{
  const listeners = new Map();
  let dashInitCount = 0;
  let scriptLoadCalls = [];
  let retryBtnClick = null;
  let overlayShown = 0;

  const container = {{
    querySelector() {{ return null; }},
    appendChild() {{ overlayShown += 1; }},
  }};
  const video = {{
    id: "player",
    src: "",
    currentTime: 0,
    paused: false,
    seeking: false,
    readyState: 0,
    onerror: null,
    closest(sel) {{ return sel === "#miku-player" ? container : null; }},
    addEventListener() {{}},
    removeEventListener() {{}},
    removeAttribute(attr) {{ if (attr === "src") this.src = ""; }},
    load() {{}},
    play() {{ return Promise.resolve(); }},
    pause() {{}},
  }};
  const doc = {{
    cookie: "",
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
    getElementById(id) {{ return id === "player" ? video : null; }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
    addEventListener() {{}},
  }};
  const win = {{
    location: {{ href: "https://miku.test/video/BV1test", search: "", origin: "https://miku.test" }},
    current_vid: "BV1test",
    idx: 0,
    is_audio: false,
    is_live: false,
    helpers: {{
      versionedUrl(u) {{ return u; }},
      loadScript(url) {{
        scriptLoadCalls.push(url);
        ctx.dashjs = fakeDashjs;
        return Promise.resolve();
      }},
    }},
    addEventListener() {{}},
    removeEventListener() {{}},
  }};
  if (hasMse) win.MediaSource = function () {{}};

  const fakeDashPlayer = {{
    initialize() {{ dashInitCount += 1; }},
    updateSettings() {{}},
    setCustomInitialTrackSelectionFunction() {{}},
    on(ev, fn) {{ listeners.set(ev, fn); }},
    off() {{}},
    reset() {{}},
    getRepresentationsByType: () => [],
    getTracksFor: () => [],
  }};
  const fakeDashjs = {{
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
  }};

  const fetchedUrls = [];
  const ctx = {{
    console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
    URL,
    URLSearchParams,
    Date,
    AbortController,
    DOMParser: function () {{
      return {{
        parseFromString(html) {{
          const m = /<video[^>]*src="([^"]+)"/.exec(html || "");
          return {{
            querySelector(sel) {{
              if (sel === "video[src]" && m) {{
                return {{ getAttribute: (a) => (a === "src" ? m[1] : null) }};
              }}
              return null;
            }},
          }};
        }},
      }};
    }},
    fetch: async (url) => {{
      fetchedUrls.push(url);
      if (!fetchOk) return {{ ok: false, status: 500, text: async () => "" }};
      return {{ ok: true, status: 200, text: async () => fetchHtml }};
    }},
    document: doc,
    window: win,
    HTMLMediaElement: {{ prototype: {{}} }},
    setTimeout,
    clearTimeout,
  }};
  if (hasDashjs) ctx.dashjs = fakeDashjs;
  vm.runInNewContext(src + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);
  return {{
    ctx,
    win,
    video,
    listeners,
    fetchedUrls,
    scriptLoadCalls,
    getDashInitCount: () => dashInitCount,
    getOverlayShown: () => overlayShown,
    getRetryBtnClick: () => retryBtnClick,
  }};
}}

(async () => {{
  // 1. init() with no MediaSource falls back to progressive without initializing dashjs
  const env1 = makeEnv({{ hasMse: false }});
  const mgr1 = new env1.ctx.DashPlayerManager(env1.video, "/video/dash/s/sig/BV1test/0/manifest.mpd");
  env1.win.dashManager = mgr1;
  mgr1.init();
  await new Promise((r) => setTimeout(r, 0));
  assert.strictEqual(env1.getDashInitCount(), 0);
  assert.strictEqual(env1.fetchedUrls.length, 1);
  assert.ok(env1.fetchedUrls[0].includes("progressive=1"));
  assert.strictEqual(env1.win.dashManager, null);
  assert.strictEqual(env1.video.src, "/proxy/video/BV1test_0_64.mp4");
  assert.strictEqual(typeof env1.video.onerror, "function");

  // 2. Capability error codes 23 and 35 trigger fallbackToNative without reconnect()
  for (const code of [23, 35]) {{
    const env2 = makeEnv({{ hasMse: true }});
    const mgr2 = new env2.ctx.DashPlayerManager(env2.video, "/video/dash/s/sig/BV1test/0/manifest.mpd");
    let reconnects = 0;
    let fallbacks = 0;
    mgr2.reconnect = () => {{ reconnects += 1; }};
    mgr2.fallbackToNative = () => {{ fallbacks += 1; }};
    mgr2.init();
    const errHandler = env2.listeners.get("error");
    errHandler({{ error: {{ code, message: "CAPABILITY_ERR" }} }});
    assert.strictEqual(reconnects, 0, "Expected no reconnect on error code " + code);
    assert.strictEqual(fallbacks, 1, "Expected fallbackToNative on error code " + code);
  }}

  // 3. fallbackToNative failure calls recovery.failImmediately()
  const env3 = makeEnv({{ hasMse: false, fetchOk: false }});
  const mgr3 = new env3.ctx.DashPlayerManager(env3.video, "/video/dash/s/sig/BV1test/0/manifest.mpd");
  let failImmediatelyCalls = 0;
  mgr3.recovery.failImmediately = () => {{ failImmediatelyCalls += 1; }};
  mgr3.init();
  await new Promise((r) => setTimeout(r, 0));
  assert.strictEqual(failImmediatelyCalls, 1);

  // 4. Manual retry reloads dash.js via loadStreamingScript("dash") when dashjs is undefined
  const env4 = makeEnv({{ hasMse: true, hasDashjs: false }});
  const mgr4 = new env4.ctx.DashPlayerManager(env4.video, "/video/dash/s/sig/BV1test/0/manifest.mpd");
  mgr4.recovery.failImmediately();
  const retryClick = env4.getRetryBtnClick();
  assert.strictEqual(typeof retryClick, "function");
  retryClick();
  await new Promise((r) => setTimeout(r, 0));
  assert.strictEqual(env4.scriptLoadCalls.length, 1);
  assert.strictEqual(env4.scriptLoadCalls[0], "dash");
  assert.strictEqual(env4.getDashInitCount(), 1);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_dash_lock_aware_segment_recovery_and_cooldown(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const src = fs.readFileSync({str(player_js)!r}, "utf8");

function makeMgr({{ cookie = "", manualLock = false }}) {{
  const listeners = new Map();
  const videoListeners = new Map();
  let nowMs = 1_000_000;
  const video = {{
    currentTime: 10,
    paused: false,
    seeking: false,
    readyState: 4,
    closest() {{ return null; }},
    addEventListener(ev, fn) {{
      const list = videoListeners.get(ev) || [];
      list.push(fn);
      videoListeners.set(ev, list);
    }},
    removeEventListener() {{}},
    removeAttribute() {{}},
    load() {{}},
    play() {{ return Promise.resolve(); }},
    pause() {{}},
  }};
  const fakeDashPlayer = {{
    initialize() {{}},
    updateSettings() {{}},
    setCustomInitialTrackSelectionFunction() {{}},
    on(ev, fn) {{ listeners.set(ev, fn); }},
    off() {{}},
    reset() {{}},
    getRepresentationsByType: () => [],
    getTracksFor: () => [],
  }};
  const FakeDate = class extends Date {{
    static now() {{ return nowMs; }}
  }};
  const ctx = {{
    console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
    URL,
    URLSearchParams,
    Date: FakeDate,
    document: {{ cookie, getElementById: () => video, querySelector: () => null, querySelectorAll: () => [], addEventListener() {{}} }},
    window: {{ MediaSource: function () {{}}, location: {{ href: "https://miku.test/video/BV1test", search: "" }}, current_vid: "BV1test", idx: 0, addEventListener() {{}}, removeEventListener() {{}} }},
    HTMLMediaElement: {{ prototype: {{}} }},
    dashjs: {{
      MediaPlayer: Object.assign(
        () => ({{ create: () => fakeDashPlayer }}),
        {{ events: {{ ERROR: "error", STREAM_INITIALIZED: "streamInitialized", QUALITY_CHANGE_RENDERED: "qualityChangeRendered", TRACK_CHANGE_RENDERED: "trackChangeRendered" }} }}
      ),
    }},
    setTimeout,
    clearTimeout,
  }};
  vm.runInNewContext(src + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);
  const mgr = new ctx.DashPlayerManager(video, "/video/dash/s/sig/BV1test/0/manifest.mpd");
  mgr._manualVideoLock = manualLock;
  const calls = {{ reconnect: [], resign: [] }};
  mgr.reconnect = () => {{ calls.reconnect.push(mgr.mpdUrl); }};
  mgr._resignMpdUrlAndReconnect = (fresh) => {{ calls.resign.push(fresh); }};
  mgr.init();
  return {{
    mgr,
    video,
    calls,
    errHandler: listeners.get("error"),
    emitVideo: (ev) => (videoListeners.get(ev) || []).forEach((fn) => fn()),
    advanceMs: (ms) => {{ nowMs += ms; }},
  }};
}}

// 1. Video locked + non-403 segment error (27): immediate fresh=1, then bounded reconnect without fresh=1 during cooldown
const s1 = makeMgr({{ cookie: "lock_video=1" }});
s1.errHandler({{ error: {{ code: 27, data: {{ response: {{ status: 500 }}, request: {{ mediaType: "video" }} }} }} }});
assert.strictEqual(s1.calls.reconnect.length, 1);
assert.ok(s1.calls.reconnect[0].includes("fresh=1"), "Expected fresh=1 on first locked segment error");

s1.advanceMs(60_000);
s1.errHandler({{ error: {{ code: 27, data: {{ response: {{ status: 500 }}, request: {{ mediaType: "video" }} }} }} }});
assert.strictEqual(s1.calls.reconnect.length, 2);
assert.ok(!s1.calls.reconnect[1].includes("fresh=1"), "Expected no fresh=1 during 10-min cooldown");

// 2. Audio segment error (28) with 403 -> immediate _resignMpdUrlAndReconnect(true), then (false) in cooldown
const s2 = makeMgr({{ cookie: "" }});
s2.errHandler({{ error: {{ code: 28, data: {{ response: {{ status: 403 }}, request: {{ mediaType: "audio" }} }} }} }});
assert.deepStrictEqual(s2.calls.resign, [true]);
s2.advanceMs(30_000);
s2.errHandler({{ error: {{ code: 28, data: {{ response: {{ status: 403 }}, request: {{ mediaType: "audio" }} }} }} }});
assert.deepStrictEqual(s2.calls.resign, [true, false]);

// 3. Video ABR-on preserves 3-error threshold and playback progress resets _segErrStreak
const s3 = makeMgr({{ cookie: "" }});
s3.errHandler({{ error: {{ code: 26, data: {{ response: {{ status: 502 }}, request: {{ mediaType: "video" }} }} }} }});
s3.errHandler({{ error: {{ code: 26, data: {{ response: {{ status: 502 }}, request: {{ mediaType: "video" }} }} }} }});
assert.strictEqual(s3.calls.reconnect.length, 0, "Expected 2 errors not to trigger reconnect with ABR on");
s3.video.currentTime = 16;
s3.emitVideo("timeupdate");
assert.strictEqual(s3.mgr._segErrStreak, 0, "Expected playback progress to reset _segErrStreak");
for (let i = 0; i < 3; i += 1) {{
  s3.errHandler({{ error: {{ code: 26, data: {{ response: {{ status: 502 }}, request: {{ mediaType: "video" }} }} }} }});
}}
assert.strictEqual(s3.calls.reconnect.length, 1, "Expected 3rd error with ABR on to trigger reconnect");
assert.ok(s3.calls.reconnect[0].includes("fresh=1"), "Expected fresh=1 on first ABR recovery");

// 4. Video ABR-on during 10-min cooldown: 3x HTTP 502 strips fresh=1 and reconnects; 3x HTTP 403 calls _resignMpdUrlAndReconnect(false)
s3.advanceMs(60_000);
for (let i = 0; i < 3; i += 1) {{
  s3.errHandler({{ error: {{ code: 27, data: {{ response: {{ status: 502 }}, request: {{ mediaType: "video" }} }} }} }});
}}
assert.strictEqual(s3.calls.reconnect.length, 2, "Expected 3x 502 during cooldown with ABR on to reconnect");
assert.ok(!s3.calls.reconnect[1].includes("fresh=1"), "Expected fresh=1 stripped during cooldown with ABR on");

s3.advanceMs(60_000);
for (let i = 0; i < 3; i += 1) {{
  s3.errHandler({{ error: {{ code: 27, data: {{ response: {{ status: 403 }}, request: {{ mediaType: "video" }} }} }} }});
}}
assert.deepStrictEqual(s3.calls.resign, [false], "Expected 3x 403 during cooldown with ABR on to call _resignMpdUrlAndReconnect(false)");
"""
        assert_node_script(self, script)

    def test_live_hls_level_switched_guards_invalid_levels_and_heights(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const src = fs.readFileSync({str(player_js)!r}, "utf8");

const events = new Map();
let currentLevels = [];
const qualityLabel = {{ innerText: "Initial" }};
const syncedLabels = [];
const video = {{
  id: "player",
  src: "",
  paused: false,
  currentTime: 0,
  addEventListener() {{}},
  removeEventListener() {{}},
  play() {{ return Promise.resolve(); }},
}};

function FakeHls() {{
  return {{
    autoLevelEnabled: true,
    get levels() {{ return currentLevels; }},
    loadSource() {{}},
    attachMedia() {{}},
    on(ev, fn) {{ events.set(ev, fn); }},
    destroy() {{}},
  }};
}}
FakeHls.isSupported = () => true;
FakeHls.Events = {{
  MANIFEST_PARSED: "manifestParsed",
  LEVEL_SWITCHED: "levelSwitched",
  ERROR: "error",
}};

const doc = {{
  cookie: "",
  getElementById(id) {{
    if (id === "player") return video;
    return null;
  }},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
  addEventListener() {{}},
}};
const win = {{
  location: {{ href: "https://miku.test/live/123", search: "" }},
  is_live: true,
  is_dash: false,
  is_audio: false,
  MikuPlayerUI: {{
    syncLiveQuality(txt) {{ syncedLabels.push(txt); }},
  }},
  addEventListener() {{}},
  removeEventListener() {{}},
}};
const ctx = {{
  console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
  I18n: {{
    t: (k, vars) => {{
      if (k === "Auto") return "AutoTranslated";
      if (k === "Auto (%(height)sp)") return "Auto (" + vars.height + "p)";
      return k;
    }},
  }},
  Hls: FakeHls,
  document: doc,
  window: win,
  URL,
  URLSearchParams,
  Date,
  HTMLMediaElement: {{ prototype: {{}} }},
  setTimeout,
  clearTimeout,
}};
vm.runInNewContext(src + "\\nthis.mountLiveHlsPlayer = mountLiveHlsPlayer;", ctx);

ctx.mountLiveHlsPlayer(video, "/proxy/live/123.m3u8");
const onLevelSwitched = events.get("levelSwitched");
assert.strictEqual(typeof onLevelSwitched, "function");

// 1. Null / malformed event data does not throw or emit sync
onLevelSwitched(null, null);
onLevelSwitched("levelSwitched", {{ level: -1 }});
onLevelSwitched("levelSwitched", {{ level: 1.5 }});
assert.deepStrictEqual(syncedLabels, []);

// 2. Non-array levels or out-of-bounds index safely ignored
currentLevels = null;
onLevelSwitched("levelSwitched", {{ level: 0 }});
assert.deepStrictEqual(syncedLabels, []);

currentLevels = [null, {{ height: 0 }}, {{ height: 720 }}];
onLevelSwitched("levelSwitched", {{ level: 99 }});
onLevelSwitched("levelSwitched", {{ level: 0 }});
assert.deepStrictEqual(syncedLabels, []);

// 3. Zero/missing height falls back to localized Auto
onLevelSwitched("levelSwitched", {{ level: 1 }});
assert.deepStrictEqual(syncedLabels, ["AutoTranslated"]);

// 4. Positive height formats as Auto (<height>p)
onLevelSwitched("levelSwitched", {{ level: 2 }});
assert.deepStrictEqual(syncedLabels, ["AutoTranslated", "Auto (720p)"]);
"""
        assert_node_script(self, script)

    def test_dash_fallback_to_native_handoffs_player_state_and_manual_retry_resets(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const src = fs.readFileSync({str(player_js)!r}, "utf8");

function makeEnv({{ hasMse = false, scriptLoadFails = false, playerStateJson = null }}) {{
  let retryBtnClick = null;
  let vodMenuOpts = null;
  let loadCalls = 0;
  const videoListeners = new Map();
  const qualityLabel = {{ innerText: "DASH" }};
  const container = {{
    querySelector() {{ return null; }},
    appendChild() {{}},
  }};
  const video = {{
    id: "player",
    src: "",
    currentTime: 42,
    paused: false,
    seeking: false,
    readyState: 1,
    duration: 120,
    onerror: null,
    closest(sel) {{ return sel === "#miku-player" ? container : null; }},
    addEventListener(ev, fn) {{
      const list = videoListeners.get(ev) || [];
      list.push(fn);
      videoListeners.set(ev, list);
    }},
    removeEventListener() {{}},
    removeAttribute(attr) {{ if (attr === "src") this.src = ""; }},
    load() {{ loadCalls += 1; }},
    play() {{ return Promise.resolve(); }},
    pause() {{}},
  }};
  const doc = {{
    cookie: "video_quality=80",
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
    getElementById(id) {{
      if (id === "player") return video;
      return null;
    }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
    addEventListener() {{}},
  }};
  const win = {{
    location: {{ href: "https://miku.test/video/BV1handoff", search: "", origin: "https://miku.test" }},
    current_vid: "BV1handoff",
    idx: 0,
    is_audio: false,
    is_live: false,
    is_dash: true,
    dash_url: "/video/dash/s/sig/BV1handoff/0/manifest.mpd",
    supported_src: [],
    download_options: null,
    MikuPlayerUI: {{
      setupVodMenu(opts) {{ vodMenuOpts = opts; }},
    }},
    helpers: {{
      versionedUrl(u) {{ return u; }},
      storage: {{
        get(k) {{ return k === "miku_player_quality" ? "80" : null; }},
        set() {{}},
        remove() {{}},
      }},
      loadScript() {{
        return scriptLoadFails ? Promise.reject(new Error("script failed")) : Promise.resolve();
      }},
    }},
    addEventListener() {{}},
    removeEventListener() {{}},
  }};
  if (hasMse) win.MediaSource = function () {{}};

  const statePayload = playerStateJson || JSON.stringify({{
    supported_src: [
      {{ quality: 80, new_description: "1080P", ext: ".mp4" }},
      {{ quality: 64, new_description: "720P", ext: ".mp4" }},
    ],
    download_options: {{ mp4: "/proxy/video/BV1handoff_0_80.mp4" }},
  }});
  const html = '<script type="application/json" data-player-state>' + statePayload + '</script><video id="player" src="/proxy/video/BV1handoff_0_64.mp4"></video>';

  const fetchedUrls = [];
  const ctx = {{
    console: {{ log() {{}}, info() {{}}, warn() {{}}, error() {{}} }},
    URL,
    URLSearchParams,
    Date,
    AbortController,
    DOMParser: function () {{
      return {{
        parseFromString(rawHtml) {{
          const mVid = /<video[^>]*src="([^"]+)"/.exec(rawHtml || "");
          const mState = /<script[^>]*data-player-state[^>]*>([\\s\\S]*?)<\\/script>/.exec(rawHtml || "");
          return {{
            querySelector(sel) {{
              if (sel === "video[src]" && mVid) {{
                return {{ getAttribute: (a) => (a === "src" ? mVid[1] : null) }};
              }}
              if (sel === "script[data-player-state]" && mState) {{
                return {{ textContent: mState[1] }};
              }}
              return null;
            }},
          }};
        }},
      }};
    }},
    fetch: async (url) => {{
      fetchedUrls.push(url);
      return {{ ok: true, status: 200, text: async () => html }};
    }},
    document: doc,
    window: win,
    localStorage: {{
      getItem(k) {{ return k === "miku_player_quality" ? "80" : null; }},
      setItem() {{}},
      removeItem() {{}},
    }},
    HTMLMediaElement: {{ prototype: {{}} }},
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {{}},
  }};
  vm.runInNewContext(src + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);
  return {{
    ctx,
    win,
    video,
    qualityLabel,
    fetchedUrls,
    getVodMenuOpts: () => vodMenuOpts,
    getLoadCalls: () => loadCalls,
    getRetryBtnClick: () => retryBtnClick,
    videoListeners,
  }};
}}

(async () => {{
  // 1. fallbackToNative syncs supported_src, download_options, flags, quality menu, and seek
  const env1 = makeEnv({{ hasMse: false }});
  const mgr1 = new env1.ctx.DashPlayerManager(env1.video, "/video/dash/s/sig/BV1handoff/0/manifest.mpd");
  env1.win.dashManager = mgr1;
  mgr1.init();
  await new Promise((r) => setTimeout(r, 0));

  assert.strictEqual(env1.win.is_dash, false);
  assert.strictEqual(env1.win.dash_url, "");
  assert.strictEqual(env1.win.supported_src.length, 2);
  assert.strictEqual(env1.win.download_options.mp4, "/proxy/video/BV1handoff_0_80.mp4");
  assert.strictEqual(env1.video.src, "/proxy/video/BV1handoff_0_80.mp4");
  assert.ok(env1.getVodMenuOpts(), "expected setupVodQuality to wire MikuPlayerUI.setupVodMenu");
  assert.strictEqual(env1.getLoadCalls(), 1);
  assert.ok(env1.win.vodBufferController, "expected vodBufferController to be started");

  // 2. onManualRetry resets _nativeFallbackAttempted and falls back to native when dash script load fails
  const env2 = makeEnv({{ hasMse: true, scriptLoadFails: true }});
  const mgr2 = new env2.ctx.DashPlayerManager(env2.video, "/video/dash/s/sig/BV1handoff/0/manifest.mpd");
  mgr2._nativeFallbackAttempted = true;
  mgr2.recovery.failImmediately();
  const retryClick = env2.getRetryBtnClick();
  assert.strictEqual(typeof retryClick, "function");
  retryClick();
  await new Promise((r) => setTimeout(r, 10));

  assert.strictEqual(env2.fetchedUrls.length, 1);
  assert.ok(env2.fetchedUrls[0].includes("progressive=1"));
  assert.strictEqual(env2.win.is_dash, false);
  assert.strictEqual(env2.video.src, "/proxy/video/BV1handoff_0_80.mp4");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_pagehide_sends_live_disconnect_beacon_and_saves_vod_progress_before_blob_teardown(self):
        script = _build_harness(
            """
// 1. Live pagehide sends disconnect beacon before destroying liveManager and registers no beforeunload
const beforeunloadHandlers = [];
const origAddEventListener = win.addEventListener.bind(win);
win.addEventListener = (type, fn, opts) => {
  if (type === "beforeunload") beforeunloadHandlers.push(fn);
  return origAddEventListener(type, fn, opts);
};
const beacons = [];
ctx.navigator = {
  sendBeacon(url) {
    beacons.push(url);
    return true;
  },
};

win.is_live = true;
win.live_format = "flv";
win.current_vid = "998877";
win.supported_src = [{ quality: 10000, new_description: "Original" }];
win.initMikuPlayer();
assert(win.liveManager !== null, "expected LiveStreamManager");
assert(beforeunloadHandlers.length === 0, "must not register beforeunload listener");

win.dispatchEvent(new Event("pagehide"));
assert(beacons.length === 1, "expected 1 live disconnect beacon on pagehide, got " + beacons.length);
assert(beacons[0].includes("/proxy/live/disconnect?room_id=998877&vqn=10000"), "unexpected beacon url: " + beacons[0]);
assert(win.liveManager === null, "liveManager must be destroyed on pagehide");

// 2. VOD pagehide saves watch progress before clearing blob: src and skips duplicate flushProgress
win._mikuBfcacheHidden = false;
win.is_live = false;
win.is_dash = false;
win.is_audio = false;
win.current_vid = "BV1pagehide1";
win.idx = 0;
win.video_meta = { title: "Pagehide Save", duration: 300 };
win.supported_src = [{ quality: 80, new_description: "1080P", ext: ".mp4" }];
const savedSnapshots = [];
win.MikuWatchHistory = {
  isEnabled: () => true,
  isAutoResumeEnabled: () => false,
  hasExplicitTimestamp: () => false,
  purgeExpired: () => Promise.resolve(),
  saveProgress(payload) {
    savedSnapshots.push({ payload, srcAtSave: video.src });
    return Promise.resolve();
  },
};
video.src = "blob:https://example.test/vod-blob";
video.currentTime = 88;
video.duration = 300;
video.removeAttribute = (name) => {
  if (name === "src") {
    video.src = "";
    video.currentTime = 0;
  }
};

win.initMikuPlayer();
assert(beforeunloadHandlers.length === 0, "VOD must not register beforeunload listener");
video.src = "blob:https://example.test/vod-blob";
video.currentTime = 88;

win.dispatchEvent(new Event("pagehide"));
assert(savedSnapshots.length === 1, "expected exactly 1 saveProgress on pagehide, got " + savedSnapshots.length);
assert(savedSnapshots[0].srcAtSave === "blob:https://example.test/vod-blob", "progress must be saved before blob src is cleared");
assert(savedSnapshots[0].payload.position === 88, "expected saved position 88, got " + savedSnapshots[0].payload.position);
assert(video.src === "", "blob src must be cleared after saving progress");
"""
        )
        assert_node_script(self, script)

    def test_dash_fallback_progressive_flv_mse_and_non_mse_plus_bangumi_fallback_links(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

function runCase({{ hasMse, mpegtsSupported = true, supportedSrc, progressiveSrc, epId = "" }}) {{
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

  const container = createMockElement("div");
  container.id = "miku-player";
  const video = createMockElement("video");
  video.id = "player";
  video.src = "";
  video.load = () => {{}};
  video.play = () => Promise.resolve();
  video.pause = () => {{}};
  video.closest = (sel) => (sel === "#miku-player" ? container : null);
  container.appendChild(video);
  doc.body.appendChild(container);

  const mpegtsCreated = [];
  let menuSources = null;
  let failedImmediately = false;
  const win = new globalThis.EventTarget();
  win.location = {{ href: "https://miku.test/video/BV1flv01", pathname: "/video/BV1flv01", search: "", protocol: "https:" }};
  win.current_vid = "BV1flv01";
  win.idx = 0;
  win.is_live = false;
  win.is_dash = true;
  win.is_audio = false;
  win.is_progressive_audio = false;
  win.ep_id = epId;
  win.dash_url = "/proxy/dash/BV1flv01_0.mpd";
  win.supported_src = [];
  if (hasMse) win.MediaSource = function () {{}};
  win.MikuPlayerUI = {{
    setupVodMenu(cfg) {{
      menuSources = cfg.sources;
    }},
  }};

  const stateJson = JSON.stringify({{ supported_src: supportedSrc, download_options: null }});
  const fakeHtml = `<video src="${{progressiveSrc}}"></video><script data-player-state>${{stateJson}}</script>`;
  class FakeDOMParser {{
    parseFromString() {{
      return {{
        querySelector(sel) {{
          if (sel === "video[src]") return progressiveSrc ? {{ getAttribute: () => progressiveSrc }} : null;
          if (sel === "script[data-player-state]") return {{ textContent: stateJson }};
          return null;
        }},
      }};
    }}
  }}

  const ctx = {{
    console: {{ log() {{}}, warn() {{}}, error() {{}} }},
    Promise, Map, Set, URL, URLSearchParams, Date, Math, Number, String, Array, Object, JSON, Error,
    encodeURIComponent,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    DOMParser: FakeDOMParser,
    fetch: () => Promise.resolve({{ ok: true, text: () => Promise.resolve(fakeHtml) }}),
    setTimeout, clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {{}},
    document: doc,
    window: win,
    location: win.location,
    localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  }};
  if (hasMse) {{
    ctx.mpegts = {{
      isSupported: () => mpegtsSupported,
      Events: {{ ERROR: "error" }},
      createPlayer(cfg) {{
        const p = {{ cfg, attachMediaElement() {{}}, load() {{}}, play: () => Promise.resolve(), on() {{}}, destroy() {{}} }};
        mpegtsCreated.push(p);
        return p;
      }},
    }};
  }}
  ctx.globalThis = ctx;
  const vmCtx = vm.createContext(ctx);
  vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), vmCtx);
  const exported = vm.runInContext(
    fs.readFileSync({str(player_js)!r}, "utf8") + "\\n;({{ DashPlayerManager, showNativeRetryOverlay, getBilibiliFallbackUrl }});",
    vmCtx
  );

  const mgr = new exported.DashPlayerManager(video, win.dash_url, 0);
  const dashFallbackUrl = mgr.recovery.getFallbackUrl();
  const origFail = mgr.recovery.failImmediately.bind(mgr.recovery);
  mgr.recovery.failImmediately = () => {{
    failedImmediately = true;
    origFail();
  }};
  mgr.fallbackToNative();

  return (async () => {{
    for (let i = 0; i < 6; i++) await Promise.resolve();
    exported.showNativeRetryOverlay(video);
    const nativeOverlay = container.querySelector("[data-native-retry-overlay]");
    const nativeLink = nativeOverlay ? nativeOverlay.querySelector("a") : null;
    return {{
      videoSrc: video.src,
      mpegtsCreated,
      menuSources,
      failedImmediately,
      dashFallbackUrl,
      nativeFallbackUrl: nativeLink ? nativeLink.href : null,
    }};
  }})();
}}

(async () => {{
  // 1. MSE browser with FLV routes through mpegts
  const c1 = await runCase({{
    hasMse: true,
    mpegtsSupported: true,
    supportedSrc: [{{ quality: 80, ext: ".flv" }}, {{ quality: 64, ext: ".mp4" }}],
    progressiveSrc: "/proxy/video/BV1flv01_0_80.flv",
  }});
  assert.strictEqual(c1.mpegtsCreated.length, 1);
  assert.ok(c1.mpegtsCreated[0].cfg.url.endsWith("/proxy/video/BV1flv01_0_80.flv"));
  assert.strictEqual(c1.failedImmediately, false);
  assert.strictEqual(c1.menuSources.length, 2);

  // 2. MSE browser when mpegts.isSupported() is false downgrades to best MP4
  const c2 = await runCase({{
    hasMse: true,
    mpegtsSupported: false,
    supportedSrc: [{{ quality: 80, ext: ".flv" }}, {{ quality: 64, ext: ".mp4" }}, {{ quality: 32, ext: ".mp4" }}],
    progressiveSrc: "/proxy/video/BV1flv01_0_80.flv",
  }});
  assert.strictEqual(c2.mpegtsCreated.length, 0);
  assert.ok(c2.videoSrc.endsWith("/proxy/video/BV1flv01_0_64.mp4"));
  assert.strictEqual(c2.failedImmediately, false);

  // 3. Non-MSE browser filters out .flv from selection and quality menu, picking highest .mp4
  const c3 = await runCase({{
    hasMse: false,
    supportedSrc: [{{ quality: 80, ext: ".flv" }}, {{ quality: 32, ext: ".mp4" }}, {{ quality: 64, ext: ".mp4" }}],
    progressiveSrc: "/proxy/video/BV1flv01_0_80.flv",
  }});
  assert.ok(c3.videoSrc.endsWith("/proxy/video/BV1flv01_0_64.mp4"));
  assert.deepStrictEqual(c3.menuSources.map((s) => s.ext), [".mp4", ".mp4"]);
  assert.strictEqual(c3.failedImmediately, false);

  // 4. Non-MSE browser with FLV-only stream calls recovery.failImmediately() without assigning .flv to video.src
  const c4 = await runCase({{
    hasMse: false,
    supportedSrc: [{{ quality: 80, ext: ".flv" }}],
    progressiveSrc: "/proxy/video/BV1flv01_0_80.flv",
    epId: "987654",
  }});
  assert.strictEqual(c4.failedImmediately, true);
  assert.strictEqual(c4.videoSrc, "");
  assert.strictEqual(c4.dashFallbackUrl, "https://www.bilibili.com/bangumi/play/ep987654");
  assert.strictEqual(c4.nativeFallbackUrl, "https://www.bilibili.com/bangumi/play/ep987654");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_dash_fallback_flv_only_mpegts_load_reject_shows_native_retry_overlay(self):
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

const container = createMockElement("div");
container.id = "miku-player";
const video = createMockElement("video");
video.id = "player";
video.src = "";
video.load = () => {{}};
video.play = () => Promise.resolve();
video.pause = () => {{}};
video.closest = (sel) => (sel === "#miku-player" ? container : null);
container.appendChild(video);
doc.body.appendChild(container);

const origAppend = doc.head.appendChild.bind(doc.head);
doc.head.appendChild = (el) => {{
  origAppend(el);
  if (el.tagName === "SCRIPT" && typeof el.onerror === "function") {{
    Promise.resolve().then(() => el.onerror(new Error("script failed")));
  }}
  return el;
}};

const win = new globalThis.EventTarget();
win.location = {{ href: "https://miku.test/video/BV1flvfail", pathname: "/video/BV1flvfail", search: "", protocol: "https:" }};
win.current_vid = "BV1flvfail";
win.idx = 0;
win.is_live = false;
win.is_dash = true;
win.is_audio = false;
win.is_progressive_audio = false;
win.dash_url = "/proxy/dash/BV1flvfail_0.mpd";
win.supported_src = [];
win._mikuPlayerBootstrapGen = 7;
win._mikuBfcacheHidden = false;
win.MediaSource = function () {{}};
win.STREAMING_SCRIPT_URLS = {{ mpegts: "/static/vendor/mpegts.js" }};

const stateJson = JSON.stringify({{ supported_src: [{{ quality: 80, ext: ".flv" }}], download_options: null }});
const fakeHtml = `<video src="/proxy/video/BV1flvfail_0_80.flv"></video><script data-player-state>${{stateJson}}</script>`;
class FakeDOMParser {{
  parseFromString() {{
    return {{
      querySelector(sel) {{
        if (sel === "video[src]") return {{ getAttribute: () => "/proxy/video/BV1flvfail_0_80.flv" }};
        if (sel === "script[data-player-state]") return {{ textContent: stateJson }};
        return null;
      }},
    }};
  }}
}}

const ctx = {{
  console: {{ log() {{}}, warn() {{}}, error() {{}} }},
  Promise, Map, Set, URL, URLSearchParams, Date, Math, Number, String, Array, Object, JSON, Error,
  encodeURIComponent,
  Event: globalThis.Event,
  CustomEvent: globalThis.CustomEvent,
  DOMParser: FakeDOMParser,
  fetch: () => Promise.resolve({{ ok: true, text: () => Promise.resolve(fakeHtml) }}),
  setTimeout, clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {{}},
  document: doc,
  window: win,
  location: win.location,
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
}};
ctx.globalThis = ctx;
const vmCtx = vm.createContext(ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), vmCtx);
const exported = vm.runInContext(
  fs.readFileSync({str(player_js)!r}, "utf8") + "\\n;({{ DashPlayerManager }});",
  vmCtx
);

(async () => {{
  const mgr = new exported.DashPlayerManager(video, win.dash_url, 0);
  mgr.fallbackToNative();
  for (let i = 0; i < 12; i++) await Promise.resolve();
  assert.strictEqual(mgr.destroyed, true, "expected DASH manager to be torn down before progressive launch");
  const overlay = container.querySelector("[data-native-retry-overlay]");
  assert.ok(overlay !== null, "expected showNativeRetryOverlay to mount [data-native-retry-overlay] when mpegts load rejects");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_setup_live_player_async_loads_mpegts_and_guards_stale_setup(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

function createEnv(hasMediaSource = true) {{
  const headScripts = [];
  const video = new MockEl("video");
  video.id = "player";
  video.isConnected = true;
  video.readyState = 0;
  video.paused = false;
  video.currentTime = 0;
  video.play = () => Promise.resolve();
  video.pause = () => {{}};
  video.load = () => {{}};
  video.buffered = {{ length: 0 }};

  const doc = Object.assign(new EventTarget(), {{
    readyState: "complete",
    visibilityState: "visible",
    head: {{
      appendChild(el) {{
        headScripts.push(el);
        return el;
      }},
    }},
    createElement: (tag) => new MockEl(tag),
    getElementById: (id) => (id === "player" ? video : null),
    querySelector: () => null,
    querySelectorAll: () => [],
  }});

  const win = Object.assign(new EventTarget(), {{
    location: {{ protocol: "https:", origin: "https://example.test", href: "https://example.test/live/123" }},
    is_live: true,
    vid: "123",
    live_format: "flv",
    supported_src: [{{ quality: 10000, new_description: "Original" }}],
    I18n: {{ t: (s) => s }},
    MikuPlayerUI: {{ setupLiveMenu() {{}} }},
    _mikuBfcacheHidden: false,
    _mikuLiveSetupGen: 0,
    liveManager: null,
  }});
  if (hasMediaSource) {{
    win.MediaSource = function MediaSource() {{}};
  }}
  win.window = win;
  win.document = doc;

  const ctx = {{
    console: {{ log() {{}}, warn() {{}}, error() {{}} }},
    crypto: globalThis.crypto,
    Uint8Array,
    Promise, Map, Set, URL, URLSearchParams, Date, Math, Number, String, Array, Object, JSON, Error,
    encodeURIComponent,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    setTimeout, clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {{}},
    document: doc,
    window: win,
    location: win.location,
    localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  }};
  ctx.globalThis = ctx;
  const vmCtx = vm.createContext(ctx);
  vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), vmCtx);
  const exported = vm.runInContext(
    fs.readFileSync({str(player_js)!r}, "utf8") + "\\n;({{ LiveStreamManager, setupLivePlayer }});",
    vmCtx
  );
  return {{ headScripts, video, win, vmCtx, exported }};
}}

(async () => {{
  // 1. LiveStreamManager.init() must not throw when mpegts is undefined
  const env1 = createEnv(true);
  const unguarded = new env1.exported.LiveStreamManager(env1.video, "/proxy/video/live_123_0?format=flv");
  unguarded.init();
  assert.strictEqual(unguarded.player, null);

  // 2. setupLivePlayer loads mpegts.js asynchronously when MSE is supported
  env1.exported.setupLivePlayer(env1.video, "/proxy/video/live_123_0", false);
  assert.strictEqual(env1.headScripts.length, 1);
  assert.ok(env1.headScripts[0].src.includes("/static/vjs/mpegts.js"));

  const created = [];
  env1.vmCtx.mpegts = {{
    Events: {{ ERROR: "error", MEDIA_INFO: "media_info", METADATA_RECEIVED: "metadata_received", STATISTICS_INFO: "statistics_info" }},
    isSupported: () => true,
    createPlayer: (cfg) => {{
      const p = {{
        cfg,
        attachMediaElement() {{}},
        load() {{}},
        play() {{ return Promise.resolve(); }},
        on() {{}},
        pause() {{}},
        unload() {{}},
        detachMediaElement() {{}},
        destroy() {{}},
      }};
      created.push(p);
      return p;
    }},
  }};
  env1.headScripts[0].onload();
  for (let i = 0; i < 6; i++) await Promise.resolve();
  assert.strictEqual(created.length, 1);
  assert.ok(created[0].cfg.url.includes("/proxy/live/"));
  assert.ok(created[0].cfg.url.includes("format=flv"));

  // 3. Stale setupGen aborts mounting after async mpegts load resolves
  const env2 = createEnv(true);
  env2.exported.setupLivePlayer(env2.video, "/proxy/video/live_123_1", false);
  assert.strictEqual(env2.headScripts.length, 1);
  env2.win._mikuLiveSetupGen += 1;
  env2.vmCtx.mpegts = {{
    Events: {{ ERROR: "error", MEDIA_INFO: "media_info", METADATA_RECEIVED: "metadata_received", STATISTICS_INFO: "statistics_info" }},
    isSupported: () => true,
    createPlayer: () => {{
      throw new Error("stale setup must not mount LiveStreamManager");
    }},
  }};
  env2.headScripts[0].onload();
  for (let i = 0; i < 6; i++) await Promise.resolve();
  assert.strictEqual(env2.win.liveManager, null);

  // 4. Without MediaSource support, setupLivePlayer does not inject mpegts.js
  const env3 = createEnv(false);
  env3.exported.setupLivePlayer(env3.video, "/proxy/video/live_123_2", false);
  assert.strictEqual(env3.headScripts.length, 0);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_retry_now_guarded_while_in_flight_and_reentrant_init_cleans_up(self):
        script = _build_harness(
            """
const trackedEvents = ["playing", "seeking", "timeupdate", "ended", "loadedmetadata"];
const listenerCounts = Object.fromEntries(trackedEvents.map((e) => [e, 0]));
const origAdd = video.addEventListener.bind(video);
const origRemove = video.removeEventListener.bind(video);
video.addEventListener = (type, fn, opts) => {
  if (type in listenerCounts) listenerCounts[type] += 1;
  return origAdd(type, fn, opts);
};
video.removeEventListener = (type, fn, opts) => {
  if (type in listenerCounts) listenerCounts[type] -= 1;
  return origRemove(type, fn, opts);
};

// 1. DashPlayerManager: duplicate Retry now clicks while connecting and direct re-entrant init
const dashPlayers = [];
const mockMediaPlayer = () => ({
  create: () => {
    const p = {
      resetCalled: false,
      handlers: new Map(),
      updateSettings() {},
      initialize() {},
      on(ev, fn) {
        this.handlers.set(ev, fn);
      },
      off(ev) {
        this.handlers.delete(ev);
      },
      reset() {
        this.resetCalled = true;
      },
      getBitrateInfoListFor() {
        return [];
      },
      getQualityFor() {
        return 0;
      },
      setQualityFor() {},
    };
    dashPlayers.push(p);
    return p;
  },
});
mockMediaPlayer.events = {
  ERROR: "error",
  STREAM_INITIALIZED: "streamInitialized",
  PLAYBACK_STARTED: "playbackStarted",
  QUALITY_CHANGE_RENDERED: "qualityChangeRendered",
  FRAGMENT_LOADING_ABANDONED: "fragmentLoadingAbandoned",
};
ctx.dashjs = { MediaPlayer: mockMediaPlayer };
win.dashjs = ctx.dashjs;
win.MediaSource = function () {};
const DashPlayerManager = vm.runInContext("DashPlayerManager", ctx);
win.is_live = false;
const dash = new DashPlayerManager(video, "/proxy/dash/BV1xx411c7xx/0/manifest.mpd");
dash.init();
assert(dashPlayers.length === 1, "expected initial DASH player");

dash.recovery.scheduleRetry();
const dashPill = container.querySelector("[data-stream-recovery-pill]");
const dashRetryNow = dashPill.querySelector("[data-recovery-retry-now]");
assert(dashRetryNow.disabled === false, "Retry now must be enabled during backoff wait");

dashRetryNow.dispatchEvent(new Event("click"));
assert(dashPlayers.length === 2, "first Retry now click should start reconnect attempt");
assert(dashRetryNow.disabled === true, "Retry now must be disabled while attempt is in flight");

// Second click while in flight must be ignored
dashRetryNow.dispatchEvent(new Event("click"));
dash.recovery.retryNow();
assert(dashPlayers.length === 2, "repeated Retry now while in flight must not create extra players");

// Re-entering scheduleRetry must re-enable Retry now on the existing pill
dash.recovery.scheduleRetry();
assert(dashRetryNow.disabled === false, "Retry now must re-enable when next backoff wait starts");
dashRetryNow.dispatchEvent(new Event("click"));
assert(dashPlayers.length === 3, "Retry now after re-entering wait must execute attempt");

// Direct re-entrant init() must tear down prior player and listeners
dash.init();
assert(dashPlayers.length === 4, "re-entrant init creates replacement player");
assert(dashPlayers[2].resetCalled === true, "prior DASH player must be reset before re-init");

dash.destroy(true);
for (const p of dashPlayers) {
  assert(p.resetCalled === true, "every DASH player must be reset after destroy(true)");
}
for (const ev of trackedEvents) {
  assert(listenerCounts[ev] === 0, "leaked video listener after DashPlayerManager.destroy(true): " + ev + "=" + listenerCounts[ev]);
}

// 2. LiveStreamManager: direct re-entrant init() cleans up prior player and timeupdate listener
win.is_live = true;
const live = new ctx.LiveStreamManager(video, "/proxy/video/live_123_1");
live.init();
live.init();
assert(mpegtsPlayers.length === 2, "expected 2 LiveStreamManager players after re-init");
assert(mpegtsPlayers[0].destroyed === true, "prior LiveStreamManager player must be destroyed on re-init");
live.destroy(true);
assert(mpegtsPlayers[1].destroyed === true, "active LiveStreamManager player must be destroyed");
for (const ev of trackedEvents) {
  assert(listenerCounts[ev] === 0, "leaked video listener after LiveStreamManager.destroy(true): " + ev + "=" + listenerCounts[ev]);
}

// 3. VodStreamManager: direct re-entrant init() cleans up prior player
win.is_live = false;
const vod = new ctx.VodStreamManager(video, "/proxy/video/BV1xx411c7xx_0_80.flv");
vod.init();
vod.init();
assert(mpegtsPlayers.length === 4, "expected 2 VodStreamManager players after re-init");
assert(mpegtsPlayers[2].destroyed === true, "prior VodStreamManager player must be destroyed on re-init");
vod.destroy(true);
assert(mpegtsPlayers[3].destroyed === true, "active VodStreamManager player must be destroyed");
for (const ev of trackedEvents) {
  assert(listenerCounts[ev] === 0, "leaked video listener after VodStreamManager.destroy(true): " + ev + "=" + listenerCounts[ev]);
}
"""
        )
        assert_node_script(self, script)

    def test_progressive_quality_switch_cancels_pending_loadedmetadata_listener(self):
        player_js = Path("static/themes/modern/js/player.js").read_text(encoding="utf-8")
        start = player_js.index("const pendingVodQualityLoadedHandlers = new WeakMap();")
        end = player_js.index("function toggleDanmaku(")
        snippet = player_js[start:end]

        script = f"""
const assert = require("assert");
const vm = require("vm");

let loadedListeners = [];
const video = {{
  currentTime: 10,
  paused: false,
  src: "",
  playCalls: 0,
  addEventListener(type, fn) {{
    if (type === "loadedmetadata") loadedListeners.push(fn);
  }},
  removeEventListener(type, fn) {{
    if (type === "loadedmetadata") {{
      loadedListeners = loadedListeners.filter((f) => f !== fn);
    }}
  }},
  play() {{
    this.playCalls += 1;
    return Promise.resolve();
  }},
}};

let onSelectVideo = null;
const sandbox = {{
  WeakMap,
  Number,
  String,
  parseInt,
  video,
  QUALITY_STORAGE_KEY: "miku_player_quality",
  playerStorageSet() {{}},
  filterPlayableProgressiveSources: (srcs) => srcs,
  buildProgressiveSourceUrl: (src) => `/proxy/video/${{src.quality}}${{src.ext || ".mp4"}}`,
  launchProgressivePlayback(v, info, opts) {{
    opts?.onBeforeFlvInit?.();
  }},
  attachNativeErrorRecovery() {{}},
  window: {{
    is_dash: false,
    is_audio: false,
    supported_src: [
      {{ quality: 80, ext: ".mp4" }},
      {{ quality: 64, ext: ".flv" }},
      {{ quality: 32, ext: ".mp4" }},
    ],
    vodManager: null,
    MikuPlayerUI: {{
      setupVodMenu(opts) {{
        onSelectVideo = opts.onSelectVideo;
      }},
    }},
  }},
}};
const vmCtx = vm.createContext(sandbox);
vm.runInContext({snippet!r}, vmCtx);
vm.runInContext("setupVodQuality(video);", vmCtx);
assert.strictEqual(typeof onSelectVideo, "function");

// Rapid MP4 -> FLV switches before loadedmetadata fires
video.currentTime = 12;
video.paused = false;
onSelectVideo({{ quality: 80, ext: ".mp4" }});
assert.strictEqual(loadedListeners.length, 1);

video.currentTime = 45;
video.paused = true;
onSelectVideo({{ quality: 64, ext: ".flv" }});
assert.strictEqual(loadedListeners.length, 1, "prior MP4 loadedmetadata listener must be cancelled");

// Repeated setupVodQuality(video) + switch must still cancel the pending listener from the earlier setup
vm.runInContext("setupVodQuality(video);", vmCtx);
video.currentTime = 88;
video.paused = true;
onSelectVideo({{ quality: 32, ext: ".mp4" }});
assert.strictEqual(loadedListeners.length, 1, "listener from prior setupVodQuality call must be cancelled");

// Fire loadedmetadata: only the final paused switch at t=88 runs, no stale play() call
video.currentTime = 0;
const cb = loadedListeners[0];
cb();
assert.strictEqual(loadedListeners.length, 0, "listener must clean up after firing");
assert.strictEqual(video.currentTime, 88, "must restore time from latest switch only");
assert.strictEqual(video.playCalls, 0, "must not call play() when latest switch was paused");

// Playing switch calls play() once
video.currentTime = 120;
video.paused = false;
onSelectVideo({{ quality: 80, ext: ".mp4" }});
assert.strictEqual(loadedListeners.length, 1);
video.currentTime = 0;
loadedListeners[0]();
assert.strictEqual(video.currentTime, 120);
assert.strictEqual(video.playCalls, 1);
assert.strictEqual(loadedListeners.length, 0);
"""
        assert_node_script(self, script)

    def test_native_recovery_setup_failure_and_seek_error_lifecycle(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

function runCase(mode) {{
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

  const video = createMockElement("video");
  video.id = "player";
  video.src = mode === "bad-url" ? "http://[::1" : "/proxy/video/BV1test_0_64.mp4";
  video.currentTime = 25;
  video.paused = false;
  video.error = {{ code: 2 }};
  video.loadCalls = 0;
  video.playCalls = 0;
  video.load = () => {{
    video.loadCalls += 1;
    if (mode === "seek-error") {{
      setTimeout(() => video.dispatchEvent(new globalThis.Event("loadedmetadata")), 5);
      setTimeout(() => video.dispatchEvent(new globalThis.Event("error")), 15);
    }} else if (mode === "seek-success") {{
      setTimeout(() => video.dispatchEvent(new globalThis.Event("loadedmetadata")), 5);
      setTimeout(() => video.dispatchEvent(new globalThis.Event("seeked")), 15);
    }}
  }};
  video.play = () => {{
    video.playCalls += 1;
    return Promise.resolve();
  }};
  video.pause = () => {{}};
  doc.body.appendChild(video);

  const win = new globalThis.EventTarget();
  win.location = {{ href: "https://miku.example/video/BV1test", pathname: "/video/BV1test", search: "", protocol: "https:" }};
  win.current_vid = "BV1test";
  win.idx = 0;
  win.is_live = false;
  win.is_dash = false;
  win.is_audio = false;
  win.supported_src = [{{ quality: 64, new_description: "720P", ext: ".mp4" }}];

  const timers = [];
  const origSetTimeout = setTimeout;
  let fakeNow = Date.now();
  const MockDate = class extends Date {{
    static now() {{
      return fakeNow;
    }}
  }};
  const ctx = {{
    console,
    Promise,
    Map,
    Set,
    URL,
    Date: MockDate,
    Math,
    Number,
    String,
    Array,
    Object,
    JSON,
    Error,
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    setTimeout: (fn, ms, ...args) => {{
      const delay = ms > 100 ? 10 : ms;
      const id = origSetTimeout(fn, delay, ...args);
      timers.push(id);
      return id;
    }},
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
      "\\n;({{ attachNativeErrorRecovery, setAbort: (fn) => {{ abortVideoLoad = fn; }} }});",
    vmCtx
  );
  if (mode === "abort-reject") {{
    exported.setAbort(() => Promise.reject(new Error("abort failed")));
  }}
  exported.attachNativeErrorRecovery(video);
  return {{ video, win, timers, advanceNow: (ms) => {{ fakeNow += ms; }} }};
}}

(async () => {{
  // 1. Malformed URL setup error must not wedge recovering flag; next recovery with valid URL runs
  const c1 = runCase("bad-url");
  c1.video.onerror();
  await new Promise((r) => setTimeout(r, 40));
  assert.strictEqual(c1.win.isNativeRecovering, false, "setup error must release isNativeRecovering");
  c1.advanceNow(60000);
  c1.video.src = "/proxy/video/BV1test_0_64.mp4";
  c1.video.onerror();
  await new Promise((r) => setTimeout(r, 40));
  assert.ok(c1.video.loadCalls >= 1, "subsequent recovery must not be wedged after setup failure");

  // 2. Rejected abortVideoLoad must release recovering flag
  const c2 = runCase("abort-reject");
  c2.video.onerror();
  await new Promise((r) => setTimeout(r, 60));
  assert.strictEqual(c2.win.isNativeRecovering, false, "rejected abortVideoLoad must clear isNativeRecovering");

  // 3. Error during post-load seek phase must be caught and fail cleanly (releasing lock for retry)
  const c3 = runCase("seek-error");
  c3.video.onerror();
  await new Promise((r) => setTimeout(r, 120));
  assert.strictEqual(c3.win.isNativeRecovering, false, "seek-phase error must clear isNativeRecovering");
  assert.ok(c3.video.loadCalls >= 1);

  // 4. Normal seeked completes recovery cleanly and resumes playback
  const c4 = runCase("seek-success");
  c4.video.onerror();
  await new Promise((r) => setTimeout(r, 80));
  assert.ok(c4.video.loadCalls >= 1);
  assert.strictEqual(c4.video.playCalls, 1);
  assert.strictEqual(c4.win.isNativeRecovering, false);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_vod_quality_bfcache_teardown_clears_listener_and_reinit_stops_buffer_controller(self):
        script = _build_harness(
            """
win.is_live = false;
win.is_dash = false;
win.is_audio = false;
win.current_vid = "BV1vodbf1";
win.idx = 0;
win.supported_src = [
  { quality: 80, new_description: "1080P", ext: ".mp4" },
  { quality: 64, new_description: "720P", ext: ".mp4" },
];
let capturedOnSelect = null;
win.MikuPlayerUI = {
  mount() {},
  setupVodMenu(opts) {
    capturedOnSelect = opts.onSelectVideo;
  },
};

let playCalls = 0;
video.play = () => {
  playCalls += 1;
  return Promise.resolve();
};
video.src = "/proxy/video/BV1vodbf1_0_64.mp4";
video.currentTime = 77;
video.paused = false;

win.initMikuPlayer();
assert(typeof capturedOnSelect === "function", "expected onSelectVideo");
const firstController = win.vodBufferController;
assert(firstController !== null, "expected VodBufferController on init");
assert(intervals.filter((i) => !i.cleared).length === 1, "expected 1 active buffer interval");

// Re-initializing without teardown must stop the previous VodBufferController interval
win.initMikuPlayer();
assert(intervals.filter((i) => !i.cleared).length === 1, "re-init must stop old VodBufferController interval");
assert(win.vodBufferController !== firstController, "expected fresh VodBufferController");

// Trigger quality switch, then fire bfcache teardown before loadedmetadata arrives
video.currentTime = 88;
capturedOnSelect({ quality: 80, new_description: "1080P", ext: ".mp4" });
win.teardownMikuPlayerForBfcache();

// Late loadedmetadata after teardown must NOT seek or play
video.currentTime = 0;
playCalls = 0;
video.dispatchEvent(new Event("loadedmetadata"));
assert(video.currentTime === 0, "stale quality loadedmetadata must not overwrite currentTime after teardown");
assert(playCalls === 0, "stale quality loadedmetadata must not call play() after teardown");
"""
        )
        assert_node_script(self, script)

    def test_native_recovery_cancelled_on_bfcache_teardown_and_abort_timer_cleared(self):
        script = _build_harness(
            """
win.is_live = false;
win.is_dash = false;
win.is_audio = false;
win.current_vid = "BV1natbf1";
video.src = "/proxy/video/BV1natbf1_0_64.mp4";
video.currentTime = 33;
video.removeAttribute = (name) => {
  if (name === "src") video.src = "";
};
let loadCalls = 0;
let playCalls = 0;
video.load = () => {
  loadCalls += 1;
};
video.play = () => {
  playCalls += 1;
  return Promise.resolve();
};

const exported = vm.runInContext("({ triggerNativeRecovery, abortVideoLoad })", ctx);

(async () => {
  // 1. abortVideoLoad clears its 400ms fallback timer when emptied fires early
  video.src = "/proxy/video/BV1natbf1_0_64.mp4";
  const abortPromise = exported.abortVideoLoad(video);
  assert(activeTimers().length === 1, "expected 400ms fallback timer in abortVideoLoad");
  video.dispatchEvent(new Event("emptied"));
  await abortPromise;
  assert(activeTimers().length === 0, "emptied event must clear 400ms fallback timer");

  // 2. triggerNativeRecovery cancelled during abortVideoLoad by bfcache teardown
  video.src = "/proxy/video/BV1natbf1_0_64.mp4";
  loadCalls = 0;
  playCalls = 0;
  const recPromise = exported.triggerNativeRecovery(video);
  assert(win.isNativeRecovering === true, "expected isNativeRecovering true");
  win.teardownMikuPlayerForBfcache();
  assert(win.isNativeRecovering === false, "teardown must clear isNativeRecovering");
  // Resolve abortVideoLoad via emptied
  video.dispatchEvent(new Event("emptied"));
  await recPromise;
  assert(activeTimers().length === 0, "teardown must leave zero active recovery timers");
  assert(loadCalls === 1, "cancelled recovery must not call video.load() a second time after abort");
  assert(playCalls === 0, "cancelled recovery must not call play()");
  assert(container.querySelector("[data-native-retry-overlay]") === null, "cancelled recovery must not mount retry overlay");

  // 3. triggerNativeRecovery cancelled while waiting for loadedmetadata clears 15s timer and ignores late events
  win._mikuBfcacheHidden = false;
  win.lastNativeRecoveryTime = 0;
  video.src = "/proxy/video/BV1natbf1_0_64.mp4";
  const rec2 = exported.triggerNativeRecovery(video);
  video.dispatchEvent(new Event("emptied"));
  await rec2;
  assert(activeTimers().length === 1, "expected 15s metadata timer");
  win.teardownMikuPlayerForBfcache();
  assert(activeTimers().length === 0, "teardown must clear 15s metadata timer");
  video.dispatchEvent(new Event("loadedmetadata"));
  assert(playCalls === 0, "late loadedmetadata after teardown must be ignored");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        )
        assert_node_script(self, script)

    def test_setup_live_player_resets_lock_on_throw_and_cleans_native_hls_listener(self):
        script = _build_harness(
            """
win.is_live = true;
win.live_format = "hls";
win.current_vid = "99999";
win.supported_src = [
  { quality: 10000, new_description: "1080p", url: "/proxy/live/99999_10000.m3u8" },
];
const exported = vm.runInContext("({ setupLivePlayer, mountLiveHlsPlayer })", ctx);

// 1. Throwing destroy() on stale players must not wedge window.isSettingUp
win._mikuHlsRecovery = { destroy() { throw new Error("recovery boom"); } };
win.hls = { destroy() { throw new Error("hls boom"); } };
win.liveManager = { destroy() { throw new Error("live boom"); } };
exported.setupLivePlayer(video);
assert(win.isSettingUp === false, "setupLivePlayer must reset isSettingUp even when destroy() throws");
assert(win._mikuHlsRecovery !== null || win.hls !== null, "new HLS player should mount after stale destroy throws");

// 2. Throwing mount must still release window.isSettingUp via finally
const origHls = ctx.Hls;
ctx.Hls = class BrokenHls {
  static isSupported() { return true; }
  constructor() { throw new Error("ctor boom"); }
};
let threw = false;
try {
  exported.setupLivePlayer(video);
} catch {
  threw = true;
}
assert(threw === true, "expected ctor error to propagate");
assert(win.isSettingUp === false, "finally must reset isSettingUp when mount throws");

// 3. Native HLS (Safari) deduplicates loadedmetadata listener and clears it on bfcache teardown
ctx.Hls = class UnsupportedHls {
  static isSupported() { return false; }
};
video.canPlayType = (mime) => (mime === "application/vnd.apple.mpegurl" ? "maybe" : "");
let playCount = 0;
video.play = () => {
  playCount += 1;
  return Promise.resolve();
};
exported.mountLiveHlsPlayer(video, "/proxy/live/99999_10000?format=hls");
exported.mountLiveHlsPlayer(video, "/proxy/live/99999_10000?format=hls");
video.dispatchEvent(new Event("loadedmetadata"));
assert(playCount === 1, "repeated native HLS mounts must only fire play() once, got " + playCount);

// Mounting again then tearing down for bfcache must remove pending loadedmetadata listener
exported.mountLiveHlsPlayer(video, "/proxy/live/99999_10000?format=hls");
win.teardownMikuPlayerForBfcache();
video.dispatchEvent(new Event("loadedmetadata"));
assert(playCount === 1, "teardown must clear pending native HLS loadedmetadata listener, got " + playCount);
ctx.Hls = origHls;
"""
        )
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
