"""Unit tests covering Batch 5 (Tasks 1-8) features."""

import unittest
from pathlib import Path

from node_test_helpers import assert_node_script

ROOT = Path(__file__).resolve().parent.parent


class Batch5FeaturesTests(unittest.TestCase):
    def test_share_modal_bangumi_epid_native_share_and_text_input(self):
        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        share_js = ROOT / "static" / "themes" / "modern" / "js" / "share.js"
        dom_mock_js = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(dom_mock_js)!r});

const body = new MockEl("body");
const head = new MockEl("head");
const video = new MockEl("video");
video.id = "player";
video.currentTime = 42;
body.appendChild(video);

const trigger = new MockEl("button");
trigger.id = "share-btn";
trigger.setAttribute("data-share-vid", "BV1xx411c7mD");
trigger.setAttribute("data-share-ep-id", "12345");
trigger.setAttribute("data-share-title", "Episode 1");
body.appendChild(trigger);

const doc = new MockEl("document");
doc.body = body;
doc.head = head;
doc.documentElement = body;
doc.appendChild(body);
doc.createElement = (tag) => {{
  const el = new MockEl(tag);
  if (tag === "dialog") {{
    el.open = false;
    el.showModal = () => {{ el.open = true; }};
    el.close = () => {{ el.open = false; el.dispatchEvent(new Event("close")); }};
  }}
  return el;
}};
doc.createDocumentFragment = () => createMockFragment();
doc.createTextNode = (t) => ({{ nodeType: 3, textContent: String(t) }});
doc.getElementById = (id) => body.querySelector("#" + id);

const shareCalls = [];
let nextShareBehavior = "ok";
const snackbars = [];

const win = {{
  document: doc,
  Element: MockEl,
  Event,
  CustomEvent,
  URL,
  URLSearchParams,
  location: {{ origin: "https://miku.example", pathname: "/bangumi/play/ep12345", href: "https://miku.example/bangumi/play/ep12345" }},
  current_vid: "BV1xx411c7mD",
  ep_id: "12345",
  video_meta: {{ title: "Episode 1" }},
  navigator: {{
    share: async (payload) => {{
      shareCalls.push(payload);
      if (nextShareBehavior === "abort") {{
        const err = new Error("aborted");
        err.name = "AbortError";
        throw err;
      }}
      if (nextShareBehavior === "fail") {{
        throw new Error("boom");
      }}
    }},
  }},
  I18n: {{ t: (s) => s }},
  setTimeout,
  clearTimeout,
  requestAnimationFrame: (fn) => fn(),
  addEventListener() {{}},
  removeEventListener() {{}},
}};
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
win.helpers.showSnackbar = (msg, opts) => snackbars.push({{ msg, opts }});
vm.runInContext(fs.readFileSync({str(share_js)!r}, "utf8"), ctx);

// Bangumi epId takes priority over vid for Bilibili share URLs
const bgUrl = win.MikuShare.buildShareUrl({{
  destination: "bilibili",
  vid: "BV1xx411c7mD",
  epId: "12345",
  includeStart: true,
  startSeconds: 90,
}});
assert.strictEqual(bgUrl, "https://www.bilibili.com/bangumi/play/ep12345?t=90");

// Open modal via initShareModal + button click
const controller = win.MikuShare.initShareModal();
assert.ok(controller, "Expected share modal controller");
trigger.dispatchEvent(new Event("click"));

const startInput = controller.elements.startInput;
assert.ok(startInput, "Expected start-time input");
assert.strictEqual(startInput.inputMode, "text");
assert.strictEqual(startInput.getAttribute("autocomplete"), "off");
assert.strictEqual(startInput.getAttribute("spellcheck"), "false");

const nativeBtn = controller.elements.nativeShareBtn;
assert.ok(nativeBtn, "Expected native share button when navigator.share exists");

(async () => {{
  nativeBtn.dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(shareCalls.length, 1);
  assert.strictEqual(shareCalls[0].title, "Episode 1");
  assert.strictEqual(shareCalls[0].url, "https://miku.example/bangumi/play/ep12345?t=42");

  nextShareBehavior = "abort";
  const prevLen = snackbars.length;
  nativeBtn.dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(snackbars.length, prevLen);

  nextShareBehavior = "fail";
  nativeBtn.dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(snackbars.length, prevLen + 1);
  assert.strictEqual(snackbars[snackbars.length - 1].opts.tone, "error");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_sleep_timer_volume_boost_captions_transcript_heatmap_and_context_menu(self):
        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        player_ui_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
        player_ui_panels_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_panels.js"
        player_ui_menus_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
        dom_mock_js = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment, createMockStorage }} = require({str(dom_mock_js)!r});

const body = new MockEl("body");
const root = new MockEl("div");
root.id = "miku-player";
root.getBoundingClientRect = () => ({{ left: 0, top: 0, width: 800, height: 450 }});

const video = new MockEl("video");
video.id = "player";
video.duration = 200;
video.currentTime = 12;
video.paused = false;
video.volume = 0.8;
video.muted = false;
video.loop = false;
video.pause = () => {{ video.paused = true; }};
video.play = () => {{ video.paused = false; return Promise.resolve(); }};

const stage = new MockEl("div");
stage.id = "miku-caption-stage";
stage.classList.add("hidden");

const gesture = new MockEl("div");
gesture.setAttribute("data-player-gesture-layer", "");

const ctxMenu = new MockEl("div");
ctxMenu.id = "miku-player-context-menu";
ctxMenu.setAttribute("data-player-context-menu", "");
ctxMenu.setAttribute("role", "menu");
ctxMenu.hidden = true;
ctxMenu.inert = true;
ctxMenu.classList.add("hidden");

const hudPill = new MockEl("div");
hudPill.setAttribute("data-player-hud-pill", "");
hudPill.classList.add("hidden");
const hudIcon = new MockEl("span");
hudIcon.setAttribute("data-player-hud-icon", "");
const hudText = new MockEl("span");
hudText.setAttribute("data-player-hud-text", "");
hudPill.appendChild(hudIcon);
hudPill.appendChild(hudText);

const scrubber = new MockEl("div");
scrubber.setAttribute("data-scrubber", "");
const heatmap = new MockEl("div");
heatmap.setAttribute("data-scrubber-heatmap", "");
heatmap.classList.add("hidden");
const tooltip = new MockEl("div");
tooltip.setAttribute("data-scrubber-tooltip", "");
const density = new MockEl("div");
density.setAttribute("data-scrubber-density", "");
density.classList.add("hidden");
const tipTime = new MockEl("span");
tipTime.setAttribute("data-scrubber-time", "");
tooltip.appendChild(density);
tooltip.appendChild(tipTime);
scrubber.appendChild(heatmap);
scrubber.appendChild(tooltip);

const captionsBtn = new MockEl("button");
captionsBtn.id = "captions-btn";
const captionsMenu = new MockEl("div");
captionsMenu.id = "captions-menu";
captionsMenu.hidden = true;
const captionsList = new MockEl("div");
captionsList.id = "captions-list";
captionsMenu.appendChild(captionsList);

const settingsBtn = new MockEl("button");
settingsBtn.id = "quality-btn";
const settingsMenu = new MockEl("div");
settingsMenu.id = "quality-menu";
settingsMenu.hidden = true;
const settingsList = new MockEl("div");
settingsList.id = "quality-list";
settingsMenu.appendChild(settingsList);

root.appendChild(video);
root.appendChild(stage);
root.appendChild(gesture);
root.appendChild(ctxMenu);
root.appendChild(hudPill);
root.appendChild(scrubber);
root.appendChild(captionsBtn);
root.appendChild(captionsMenu);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);
body.appendChild(root);

const trCard = new MockEl("section");
trCard.id = "transcript-card";
trCard.setAttribute("data-transcript-home", "");
trCard.classList.add("hidden");
const trToggle = new MockEl("button");
trToggle.id = "transcript-toggle";
trToggle.setAttribute("aria-expanded", "false");
const trChevron = new MockEl("span");
trChevron.id = "transcript-chevron";
trToggle.appendChild(trChevron);
const trBody = new MockEl("div");
trBody.id = "transcript-body";
trBody.setAttribute("data-transcript-content", "");
trBody.classList.add("hidden");
const trLangDropdown = new MockEl("div");
trLangDropdown.id = "transcript-lang-dropdown";
trLangDropdown.setAttribute("data-m3-dropdown", "1");
const trLangBtn = new MockEl("button");
trLangBtn.id = "transcript-lang-btn";
trLangBtn.setAttribute("data-m3-dropdown-trigger", "");
trLangBtn.setAttribute("aria-expanded", "false");
const trLangLabel = new MockEl("span");
trLangLabel.id = "transcript-lang-label";
trLangLabel.setAttribute("data-m3-dropdown-label", "");
const trLangChevron = new MockEl("span");
trLangChevron.id = "transcript-lang-chevron";
trLangChevron.setAttribute("data-m3-dropdown-chevron", "");
trLangBtn.appendChild(trLangLabel);
trLangBtn.appendChild(trLangChevron);
const trLangMenu = new MockEl("div");
trLangMenu.id = "transcript-lang-menu";
trLangMenu.setAttribute("data-m3-dropdown-menu", "");
trLangMenu.setAttribute("role", "listbox");
trLangMenu.classList.add("hidden");
trLangDropdown.appendChild(trLangBtn);
trLangDropdown.appendChild(trLangMenu);
const trSearch = new MockEl("input");
trSearch.id = "transcript-search";
trSearch.value = "";
const trMatch = new MockEl("span");
trMatch.id = "transcript-match-count";
trMatch.classList.add("hidden");
const trAuto = new MockEl("button");
trAuto.id = "transcript-autoscroll";
trAuto.setAttribute("aria-pressed", "true");
const trList = new MockEl("div");
trList.id = "transcript-list";
trBody.appendChild(trLangDropdown);
trBody.appendChild(trSearch);
trBody.appendChild(trMatch);
trBody.appendChild(trAuto);
trBody.appendChild(trList);
trCard.appendChild(trToggle);
trCard.appendChild(trBody);
body.appendChild(trCard);

const dmCard = new MockEl("section");
dmCard.id = "danmaku-list-card";
dmCard.setAttribute("data-danmaku-list-home", "");
dmCard.classList.add("hidden");
const dmToggle = new MockEl("button");
dmToggle.id = "danmaku-list-toggle";
dmToggle.setAttribute("aria-expanded", "false");
const dmCount = new MockEl("span");
dmCount.id = "danmaku-list-count";
const dmChevron = new MockEl("span");
dmChevron.id = "danmaku-list-chevron";
dmToggle.appendChild(dmCount);
dmToggle.appendChild(dmChevron);
const dmBody = new MockEl("div");
dmBody.id = "danmaku-list-body";
dmBody.setAttribute("data-danmaku-list-content", "");
dmBody.classList.add("hidden");
const dmSearch = new MockEl("input");
dmSearch.id = "danmaku-list-search";
dmSearch.value = "";
const dmFollow = new MockEl("button");
dmFollow.id = "danmaku-list-follow";
dmFollow.setAttribute("aria-pressed", "true");
const dmViewport = new MockEl("div");
dmViewport.id = "danmaku-list-viewport";
dmViewport.scrollTop = 0;
dmViewport.clientHeight = 288;
const dmSpacer = new MockEl("div");
dmSpacer.id = "danmaku-list-spacer";
const dmItems = new MockEl("div");
dmItems.id = "danmaku-list-items";
dmViewport.appendChild(dmSpacer);
dmViewport.appendChild(dmItems);
dmBody.appendChild(dmSearch);
dmBody.appendChild(dmFollow);
dmBody.appendChild(dmViewport);
dmCard.appendChild(dmToggle);
dmCard.appendChild(dmBody);
body.appendChild(dmCard);

const fsDrawer = new MockEl("aside");
fsDrawer.setAttribute("data-player-drawer", "");
fsDrawer.classList.add("hidden");
const fsDrawerBody = new MockEl("div");
fsDrawerBody.setAttribute("data-player-drawer-body", "");
const fsDrawerTabs = new MockEl("div");
fsDrawerTabs.setAttribute("data-player-drawer-tabs", "");
fsDrawerTabs.classList.add("hidden");
const fsDrawerToggle = new MockEl("button");
fsDrawerToggle.setAttribute("data-drawer-toggle", "");
const fsDrawerClose = new MockEl("button");
fsDrawerClose.setAttribute("data-drawer-close", "");
fsDrawer.appendChild(fsDrawerTabs);
fsDrawer.appendChild(fsDrawerBody);
fsDrawer.appendChild(fsDrawerClose);
root.appendChild(fsDrawerToggle);
root.appendChild(fsDrawer);

function makeTrack(lang, label, cues) {{
  const listeners = {{}};
  return {{
    kind: "subtitles",
    language: lang,
    label,
    mode: "disabled",
    cues,
    activeCues: cues.slice(0, 1),
    addEventListener(type, fn) {{ (listeners[type] ||= []).push(fn); }},
    dispatchCueChange() {{ (listeners.cuechange || []).forEach((fn) => fn()); }},
  }};
}}

const zhCue = {{ startTime: 5, endTime: 10, text: "<b>Hello</b> <script>alert(1)</script>\\nLine 2" }};
const enCue = {{ startTime: 5, endTime: 10, text: "Secondary <i>line</i>" }};
const trackZh = makeTrack("zh-Hans", "Chinese", [zhCue]);
const trackEn = makeTrack("en-US", "English", [enCue]);

const tEl1 = new MockEl("track");
tEl1.setAttribute("kind", "subtitles");
tEl1.setAttribute("srclang", "zh-Hans");
tEl1.setAttribute("label", "Chinese");
tEl1.track = trackZh;
const tEl2 = new MockEl("track");
tEl2.setAttribute("kind", "subtitles");
tEl2.setAttribute("srclang", "en-US");
tEl2.setAttribute("label", "English");
tEl2.track = trackEn;
video.appendChild(tEl1);
video.appendChild(tEl2);
video.textTracks = [trackZh, trackEn];

const doc = new MockEl("document");
doc.body = body;
doc.documentElement = body;
doc.appendChild(body);
doc.createElement = (tag) => new MockEl(tag);
doc.createElementNS = (_ns, tag) => {{
  const el = new MockEl(tag);
  const origSetAttr = el.setAttribute.bind(el);
  el.setAttribute = (k, v) => {{
    if (k === "class") {{
      el.attrs.set("class", String(v));
      return;
    }}
    return origSetAttr(k, v);
  }};
  Object.defineProperty(el, "className", {{
    get() {{
      return {{ baseVal: el.getAttribute("class") || "", animVal: el.getAttribute("class") || "" }};
    }},
    configurable: true,
  }});
  return el;
}};
doc.createDocumentFragment = () => createMockFragment();
doc.createTextNode = (txt) => ({{ nodeType: 3, textContent: String(txt) }});
doc.getElementById = (id) => body.querySelector("#" + id);

let audioCtxCreated = 0;
let lastGainValue = null;
let compressorCreated = 0;
class FakeAudioContext {{
  constructor() {{
    audioCtxCreated++;
    this.state = "running";
    this.destination = {{}};
  }}
  createMediaElementSource() {{ return {{ connect() {{}} }}; }}
  createGain() {{
    return {{
      gain: {{
        set value(v) {{ lastGainValue = v; }},
        get value() {{ return lastGainValue; }},
      }},
      connect() {{}},
    }};
  }}
  createDynamicsCompressor() {{
    compressorCreated++;
    return {{
      threshold: {{ value: 0 }},
      knee: {{ value: 0 }},
      ratio: {{ value: 0 }},
      attack: {{ value: 0 }},
      release: {{ value: 0 }},
      connect() {{}},
    }};
  }}
  resume() {{ return Promise.resolve(); }}
  suspend() {{ return Promise.resolve(); }}
}}

const win = {{
  document: doc,
  Element: MockEl,
  Event,
  CustomEvent,
  AbortController,
  URL,
  URLSearchParams,
  localStorage: createMockStorage(),
  AudioContext: FakeAudioContext,
  location: {{ origin: "https://miku.example", href: "https://miku.example/video/BV1test" }},
  navigator: {{}},
  I18n: {{
    t: (s, vars) => {{
      if (!vars) return s;
      return s.replace(/%\\(([^)]+)\\)s/g, (_, k) => String(vars[k] ?? ""));
    }},
  }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  requestAnimationFrame: (fn) => fn(),
  cancelAnimationFrame() {{}},
  addEventListener() {{}},
  removeEventListener() {{}},
}};
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("m3_dropdown.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_panels_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_menus_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(player_ui_js)!r}, "utf8"), ctx);

const inst = win.MikuPlayerUI.mount(root, video, {{ isLive: false }});
win.MikuPlayerUI.setupVodMenu({{ sources: [{{ quality: 80, new_description: "1080P" }}], isDash: false }});

// Task 1: Lazy Web Audio boost
assert.strictEqual(audioCtxCreated, 0, "AudioContext must not be created at 100%");
assert.strictEqual(win.MikuPlayerUI.setVolumeBoost(2, true), true);
assert.strictEqual(audioCtxCreated, 1, "AudioContext created lazily on boost > 100%");
assert.strictEqual(compressorCreated, 1, "DynamicsCompressor limiter created");
assert.strictEqual(lastGainValue, 2);

// Task 1: Sleep timer End of video suppresses ended replay/autoplay
win.MikuPlayerUI.setSleepTimer("end", true);
assert.strictEqual(win.MikuPlayerUI.consumeSleepTimerEnd(), true);
assert.strictEqual(video.paused, true);
assert.strictEqual(win.MikuPlayerUI.consumeSleepTimerEnd(), false);

// Task 8: Custom DOM caption stage, sanitization, dual tracks, and PiP handoff
captionsBtn.dispatchEvent(new Event("click"));
const zhBtn = captionsList.querySelector('button[data-caption-track="0"]');
assert.ok(zhBtn, "Expected primary caption button 0");
zhBtn.dispatchEvent(new Event("click"));
assert.strictEqual(trackZh.mode, "hidden", "Primary track mode should be hidden");
assert.strictEqual(stage.classList.contains("hidden"), false, "Caption stage should be visible; children=" + stage.children.length);
assert.strictEqual(stage.querySelector("script"), null, "Script tags must be stripped");
assert.ok(stage.querySelector("b"), "Allowed <b> tag preserved");
assert.ok(stage.querySelector("br"), "Newlines converted to <br>");

inst.selectSecondarySubtitleTrack(trackEn, true);
assert.strictEqual(trackEn.mode, "hidden");
assert.ok(stage.querySelector(".miku-caption-secondary"), "Secondary cue rendered below primary");

video.dispatchEvent(new Event("enterpictureinpicture"));
assert.strictEqual(trackZh.mode, "showing");
assert.strictEqual(stage.classList.contains("hidden"), true);
video.dispatchEvent(new Event("leavepictureinpicture"));
assert.strictEqual(trackZh.mode, "hidden");
assert.strictEqual(stage.classList.contains("hidden"), false);

// Safari PiP caption handoff via webkitpresentationmodechanged
video.webkitPresentationMode = "picture-in-picture";
video.dispatchEvent(new Event("webkitpresentationmodechanged"));
assert.strictEqual(trackZh.mode, "showing", "Safari PiP entry must hand off captions to native TextTrack");
assert.strictEqual(stage.classList.contains("hidden"), true, "Safari PiP entry must hide custom caption stage");
video.webkitPresentationMode = "inline";
video.dispatchEvent(new Event("webkitpresentationmodechanged"));
assert.strictEqual(trackZh.mode, "hidden", "Safari PiP exit must return primary TextTrack to hidden");
assert.strictEqual(stage.classList.contains("hidden"), false, "Safari PiP exit must restore custom caption stage");
video.webkitPresentationMode = "fullscreen";
video.dispatchEvent(new Event("webkitpresentationmodechanged"));
assert.strictEqual(trackZh.mode, "hidden", "Non-PiP Safari presentation mode must keep custom stage active");
assert.strictEqual(stage.classList.contains("hidden"), false);

// Task 4: Timing offset shifts cue start/end from cached originals, collapses <=0 cues, trims partial negative cues, and resets cleanly
inst.applyCaptionOffset(1.5);
assert.strictEqual(zhCue.startTime, 6.5);
assert.strictEqual(zhCue.endTime, 11.5);
inst.applyCaptionOffset(-10);
assert.strictEqual(zhCue.startTime, 0);
assert.strictEqual(zhCue.endTime, 0);
trackZh.dispatchCueChange();
assert.strictEqual(stage.querySelectorAll(".miku-caption-cue:not(.miku-caption-secondary)").length, 0, "Collapsed [0, 0] cue must be skipped in renderCaptionStage");
inst.applyCaptionOffset(-7);
assert.strictEqual(zhCue.startTime, 0);
assert.strictEqual(zhCue.endTime, 3);
inst.applyCaptionOffset(0);
assert.strictEqual(zhCue.startTime, 5);
assert.strictEqual(zhCue.endTime, 10);

// Task 4: Transcript card revealed, language dropdown switches track, and auto-scroll toggles via aria-pressed
assert.strictEqual(trCard.classList.contains("hidden"), false);
trToggle.dispatchEvent(new Event("click"));
assert.strictEqual(trList.querySelectorAll("button[data-transcript-cue]").length, 1);
const firstCue = trList.querySelector("button[data-transcript-cue]");
assert.ok(firstCue && firstCue.children[1].textContent.includes("Hello"));

trLangBtn.dispatchEvent(new Event("click"));
assert.strictEqual(trLangMenu.classList.contains("hidden"), false, "Transcript language menu should open");
const langOpts = trLangMenu.querySelectorAll('[role="option"]');
assert.strictEqual(langOpts.length, 2);
assert.strictEqual(langOpts[1].getAttribute("data-m3-option-value"), "1");
const optClick = new Event("click", {{ bubbles: true }});
Object.defineProperty(optClick, "target", {{ value: langOpts[1] }});
trLangMenu.dispatchEvent(optClick);
const switchedCue = trList.querySelector("button[data-transcript-cue]");
assert.ok(switchedCue && switchedCue.children[1].textContent.includes("Secondary"), "Transcript should switch to English track");
assert.strictEqual(trLangLabel.textContent, "English");

let trCueScrollIntoViewCalls = 0;
let trListScrollCalls = 0;
const activeCueBtn = trList.querySelector("button[data-transcript-cue]");
activeCueBtn.scrollIntoView = () => {{ trCueScrollIntoViewCalls += 1; }};
trList.clientHeight = 120;
trList.scrollHeight = 400;
trList.scrollTop = 0;
trList.getBoundingClientRect = () => ({{ top: 100, bottom: 220, height: 120 }});
activeCueBtn.getBoundingClientRect = () => ({{ top: 260, bottom: 296, height: 36 }});
trList.scrollTo = (opts) => {{
  trListScrollCalls += 1;
  trList.scrollTop = opts.top;
}};
assert.strictEqual(trAuto.getAttribute("aria-pressed"), "true");
video.currentTime = 6;
video.dispatchEvent(new Event("timeupdate"));
assert.strictEqual(trCueScrollIntoViewCalls, 0, "Auto-scroll must not call cue.scrollIntoView");
assert.strictEqual(trListScrollCalls, 1, "Auto-scroll should scroll #transcript-list container when aria-pressed=true");
assert.strictEqual(trList.scrollTop, 76);
trAuto.dispatchEvent(new Event("click"));
assert.strictEqual(trAuto.getAttribute("aria-pressed"), "false");
trAuto.dispatchEvent(new Event("click"));
assert.strictEqual(trAuto.getAttribute("aria-pressed"), "true");

// Task 6: Scrubber heatmap SVG & virtualized Danmaku list (5,000 comments)
const bigComments = [];
for (let i = 0; i < 5000; i++) {{
  bigComments.push({{ time: (i / 5000) * 200, text: "Comment #" + i }});
}}
const hist = new Array(80).fill(10);
win.MikuPlayerUI.setDanmakuData(bigComments, hist);
assert.strictEqual(heatmap.classList.contains("hidden"), false);
const svgEl = heatmap.querySelector("svg");
assert.ok(svgEl && svgEl.querySelector("path"), "SVG area curve rendered");
assert.strictEqual(svgEl.getAttribute("class"), "w-full h-full block", "SVG class attribute must be set via setAttribute");

assert.strictEqual(dmCard.classList.contains("hidden"), false);
dmToggle.dispatchEvent(new Event("click"));
const renderedRows = dmItems.children.length;
assert.ok(renderedRows > 0 && renderedRows < 50, "Danmaku list must be virtualized, got " + renderedRows);

assert.strictEqual(dmFollow.getAttribute("aria-pressed"), "true");
dmViewport.scrollTop = 0;
video.currentTime = 120;
video.dispatchEvent(new Event("timeupdate"));
const followedTop = dmViewport.scrollTop;
assert.ok(followedTop > 0, "Danmaku follow should scroll when aria-pressed=true");
dmFollow.dispatchEvent(new Event("click"));
assert.strictEqual(dmFollow.getAttribute("aria-pressed"), "false");
dmViewport.scrollTop = 0;
video.currentTime = 160;
video.dispatchEvent(new Event("timeupdate"));
assert.strictEqual(dmViewport.scrollTop, 0, "Danmaku follow must not scroll when disabled");
dmFollow.dispatchEvent(new Event("click"));
assert.strictEqual(dmFollow.getAttribute("aria-pressed"), "true");
assert.ok(dmViewport.scrollTop > 0, "Danmaku follow should re-sync when re-enabled");

// Fullscreen drawer reparents inner bodies and restores them to their home sections without HierarchyRequestError
doc.fullscreenElement = root;
fsDrawerToggle.dispatchEvent(new Event("click"));
assert.strictEqual(fsDrawer.classList.contains("hidden"), false);
assert.strictEqual(trBody.parentNode, fsDrawerBody);
assert.strictEqual(dmBody.parentNode, fsDrawerBody);
assert.strictEqual(trCard.parentNode, body);
assert.strictEqual(dmCard.parentNode, body);
const drawerTabBtns = fsDrawerTabs.querySelectorAll("button[data-drawer-tab]");
assert.strictEqual(drawerTabBtns.length, 2);
drawerTabBtns[1].dispatchEvent(new Event("click"));
assert.strictEqual(dmBody.classList.contains("hidden"), false);
assert.strictEqual(trBody.classList.contains("hidden"), true);
fsDrawerClose.dispatchEvent(new Event("click"));
assert.strictEqual(fsDrawer.classList.contains("hidden"), true);
doc.fullscreenElement = null;
doc.dispatchEvent(new Event("fullscreenchange"));
assert.strictEqual(trBody.parentNode === trCard, true, "Transcript body should be restored to transcript card");
assert.strictEqual(dmBody.parentNode === dmCard, true, "Danmaku body should be restored to danmaku card");
assert.strictEqual(trBody.getAttribute("data-in-drawer"), null);
assert.strictEqual(dmBody.getAttribute("data-in-drawer"), null);
assert.strictEqual(trToggle.getAttribute("aria-expanded"), "true");
assert.strictEqual(dmToggle.getAttribute("aria-expanded"), "true");

// Task 7: Context menu opens on right-click and skips when Shift is held
const shiftEvt = new Event("contextmenu", {{ bubbles: true, cancelable: true }});
shiftEvt.shiftKey = true;
gesture.dispatchEvent(shiftEvt);
assert.strictEqual(shiftEvt.defaultPrevented, false);
assert.strictEqual(ctxMenu.hidden, true);

const rightClickEvt = new Event("contextmenu", {{ bubbles: true, cancelable: true }});
rightClickEvt.shiftKey = false;
rightClickEvt.clientX = 50;
rightClickEvt.clientY = 50;
gesture.dispatchEvent(rightClickEvt);
assert.strictEqual(rightClickEvt.defaultPrevented, true);
assert.strictEqual(ctxMenu.hidden, false);
assert.ok(ctxMenu.querySelector('[data-context-action="loop"]'));
assert.ok(ctxMenu.querySelector('[data-context-action="copy-url"]'));
assert.ok(ctxMenu.querySelector('[data-context-action="stats"]'));

// Task 3: Escape dismisses context menu without requiring root.contains(target)
const escEvt = new Event("keydown", {{ bubbles: true, cancelable: true }});
escEvt.key = "Escape";
Object.defineProperty(escEvt, "target", {{ value: body }});
doc.dispatchEvent(escEvt);
assert.strictEqual(ctxMenu.hidden, true);

// Task 3: [role="listbox"] and [role="option"] block player shortcuts
const lb = new MockEl("div");
lb.setAttribute("role", "listbox");
const opt = new MockEl("button");
opt.setAttribute("role", "option");
lb.appendChild(opt);
body.appendChild(lb);
video.paused = false;
const kEvt = new Event("keydown", {{ bubbles: true, cancelable: true }});
kEvt.key = "k";
Object.defineProperty(kEvt, "target", {{ value: opt }});
doc.dispatchEvent(kEvt);
assert.strictEqual(kEvt.defaultPrevented, false);
assert.strictEqual(video.paused, false);

win.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_volume_boost_bfcache_remount_reuses_audio_graph_and_resumes(self):
        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        player_ui_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
        player_ui_menus_js = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
        dom_mock_js = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment, createMockStorage }} = require({str(dom_mock_js)!r});

const body = new MockEl("body");
const root = new MockEl("div");
root.id = "miku-player";
const video = new MockEl("video");
video.id = "player";
video.duration = 120;
video.currentTime = 10;
video.paused = false;
video.volume = 1;
video.muted = false;
video.pause = () => {{ video.paused = true; }};
video.play = () => {{ video.paused = false; return Promise.resolve(); }};

const settingsList = new MockEl("div");
settingsList.id = "quality-list";
root.appendChild(video);
root.appendChild(settingsList);
body.appendChild(root);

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

const createdCtxs = [];
let mediaSourceCalls = 0;
let throwOnMediaSource = false;

class FakeAudioContext {{
  constructor() {{
    this.state = "running";
    this.closed = false;
    this.resumeCalls = 0;
    this.gainNode = {{ gain: {{ value: 1 }}, connect() {{}} }};
    createdCtxs.push(this);
  }}
  createMediaElementSource() {{
    mediaSourceCalls += 1;
    if (throwOnMediaSource) {{
      throw new Error("InvalidStateError");
    }}
    return {{ connect() {{}} }};
  }}
  createGain() {{
    return this.gainNode;
  }}
  createDynamicsCompressor() {{
    return {{
      threshold: {{ value: 0 }},
      knee: {{ value: 0 }},
      ratio: {{ value: 0 }},
      attack: {{ value: 0 }},
      release: {{ value: 0 }},
      connect() {{}},
    }};
  }}
  resume() {{
    this.resumeCalls += 1;
    this.state = "running";
    return Promise.resolve();
  }}
  close() {{
    this.closed = true;
    this.state = "closed";
    return Promise.resolve();
  }}
}}

const win = new globalThis.EventTarget();
win.document = doc;
win.location = {{ href: "https://miku.test/video/BV1boost01", pathname: "/video/BV1boost01", search: "" }};
win.localStorage = createMockStorage();
win.AudioContext = FakeAudioContext;
win.matchMedia = () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }});
win.I18n = {{ t: (s, vars) => (vars && vars.pct ? s.replace("%(pct)s", String(vars.pct)) : s) }};
win.requestAnimationFrame = (cb) => {{ cb(); return 1; }};
win.cancelAnimationFrame = () => {{}};

const ctx = {{
  window: win,
  document: doc,
  localStorage: win.localStorage,
  I18n: win.I18n,
  console: {{ log() {{}}, warn() {{}}, error() {{}}, info() {{}} }},
  Event: globalThis.Event,
  CustomEvent: globalThis.CustomEvent,
  AbortController: globalThis.AbortController,
  WeakMap, Map, Set, Promise, Date, Math, Number, String, Array, Object, JSON, Error,
  setTimeout, clearTimeout, setInterval, clearInterval,
}};
ctx.globalThis = ctx;
const vmCtx = vm.createContext(ctx);
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("danmaku_settings.js"))!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(player_ui_menus_js)!r}, "utf8"), vmCtx);
vm.runInContext(fs.readFileSync({str(player_ui_js)!r}, "utf8"), vmCtx);

// 1. Mount and enable 200% boost
win.MikuPlayerUI.mount(root, video, {{ isLive: false }});
win.MikuPlayerUI.setupVodMenu({{ sources: [{{ quality: 80, new_description: "1080P" }}], isDash: false }});
const boostBtn2 = settingsList.querySelector('[data-boost-level="2"]');
assert.ok(boostBtn2, "expected 200% boost button");
boostBtn2.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(createdCtxs.length, 1);
assert.strictEqual(mediaSourceCalls, 1);
assert.strictEqual(createdCtxs[0].gainNode.gain.value, 2);

// 2. Simulate pagehide/destroy -> must NOT close AudioContext, resets gain to 1
win.MikuPlayerUI.destroy();
assert.strictEqual(createdCtxs[0].closed, false, "destroy must not close cached AudioContext");
assert.strictEqual(createdCtxs[0].gainNode.gain.value, 1, "destroy resets gain to 1");

// 3. Simulate bfcache restore while suspended -> remount resumes and resets gain to 1
createdCtxs[0].state = "suspended";
createdCtxs[0].gainNode.gain.value = 1.75;
win.MikuPlayerUI.mount(root, video, {{ isLive: false }});
assert.strictEqual(createdCtxs[0].gainNode.gain.value, 1, "remount resets gain to 1");
assert.strictEqual(createdCtxs[0].resumeCalls, 1, "remount resumes suspended AudioContext");

// 4. play and playing listeners resume suspended boost AudioContext
createdCtxs[0].state = "suspended";
video.dispatchEvent(new Event("play"));
assert.strictEqual(createdCtxs[0].resumeCalls, 2, "play resumes suspended AudioContext");
createdCtxs[0].state = "suspended";
video.dispatchEvent(new Event("playing"));
assert.strictEqual(createdCtxs[0].resumeCalls, 3, "playing resumes suspended AudioContext");

// 5. Re-enabling boost after remount reuses cached graph without creating a second AudioContext
win.MikuPlayerUI.setupVodMenu({{ sources: [{{ quality: 80, new_description: "1080P" }}], isDash: false }});
const boostBtn15 = settingsList.querySelector('[data-boost-level="1.5"]');
assert.ok(boostBtn15, "expected 150% boost button");
boostBtn15.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(createdCtxs.length, 1, "must reuse cached AudioContext after remount");
assert.strictEqual(mediaSourceCalls, 1, "must not call createMediaElementSource twice");
assert.strictEqual(createdCtxs[0].gainNode.gain.value, 1.5);

// 6. Externally closed AudioContext is evicted; catch block closes newly constructed AudioContext on error
createdCtxs[0].state = "closed";
throwOnMediaSource = true;
const boostBtn2Again = settingsList.querySelector('[data-boost-level="2"]');
boostBtn2Again.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(createdCtxs.length, 2, "closed cached entry triggers fresh AudioContext attempt");
assert.strictEqual(createdCtxs[1].closed, true, "newly constructed AudioContext must be closed on catch");

win.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_sleep_timer_end_coordinates_loop_ab_and_ended_event_handoff(self):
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
video.currentTime = 10;
video.volume = 1;
video.playbackRate = 1;
video.loop = false;
let pauseCalls = 0;
let playCalls = 0;
video.pause = () => {{ pauseCalls += 1; }};
video.play = () => {{ playCalls += 1; return Promise.resolve(); }};
const settingsList = new MockEl("div");
settingsList.id = "quality-list";
const contextMenuEl = new MockEl("div");
contextMenuEl.id = "miku-player-context-menu";
const gestureLayer = new MockEl("div");
gestureLayer.setAttribute("data-player-gesture-layer", "");
root.appendChild(video);
root.appendChild(gestureLayer);
root.appendChild(settingsList);
root.appendChild(contextMenuEl);
doc.body.appendChild(root);

const win = new EventTarget();
win.document = doc;
win.location = {{ href: "https://miku.test/video/BV1sleep01", pathname: "/video/BV1sleep01", search: "" }};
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

win.MikuPlayerUI.mount(root, video, {{ isLive: false }});
win.MikuPlayerUI.setLoop(true, false);
assert.strictEqual(video.loop, true, "video.loop should be true when loop is enabled");

// Arming sleep timer 'end' suppresses native video.loop while keeping loopEnabled true
win.MikuPlayerUI.setSleepTimer("end", false);
assert.strictEqual(video.loop, false, "video.loop must be false while sleep-at-end is armed");

// Context menu Loop checkbox reads loopEnabled (true) even while video.loop is suppressed
const ctxEvt = new Event("contextmenu", {{ bubbles: true, cancelable: true }});
ctxEvt.clientX = 10;
ctxEvt.clientY = 10;
gestureLayer.dispatchEvent(ctxEvt);
const loopItem = contextMenuEl.querySelector('[data-context-action="loop"]');
assert.ok(loopItem, "expected loop item in context menu");
assert.strictEqual(loopItem.getAttribute("aria-checked"), "true", "context menu Loop must reflect loopEnabled");

// Clearing sleep timer restores video.loop = true
win.MikuPlayerUI.setSleepTimer("off", false);
assert.strictEqual(video.loop, true, "clearing sleep timer restores video.loop");

// Ended event handoff: same Event instance returns true on repeated consumeSleepTimerEnd(event) without re-pausing
win.MikuPlayerUI.setSleepTimer("end", false);
const endedEvt = new Event("ended");
pauseCalls = 0;
video.dispatchEvent(endedEvt);
assert.strictEqual(pauseCalls, 1, "first ended handler pauses video once");
assert.strictEqual(win.MikuPlayerUI.consumeSleepTimerEnd(endedEvt), true, "second handler with same event sees true");
assert.strictEqual(pauseCalls, 1, "repeated consumeSleepTimerEnd(sameEvent) must not re-pause");
assert.strictEqual(win.MikuPlayerUI.consumeSleepTimerEnd(), false, "no-arg call after consumption is false");
assert.strictEqual(video.loop, true, "loopEnabled restored to video.loop after sleep end consumed");

// A-B boundary timeupdate consumes sleep-at-end instead of seeking back to A
win.MikuPlayerUI.setLoop(false, false);
const abSetA = contextMenuEl.querySelector('[data-context-action="ab-set-a"]');
const abSetB = contextMenuEl.querySelector('[data-context-action="ab-set-b"]');
video.currentTime = 10;
abSetA.dispatchEvent(new Event("click", {{ bubbles: true }}));
video.currentTime = 20;
abSetB.dispatchEvent(new Event("click", {{ bubbles: true }}));
win.MikuPlayerUI.setSleepTimer("end", false);
pauseCalls = 0;
video.currentTime = 21;
video.dispatchEvent(new Event("timeupdate"));
assert.strictEqual(pauseCalls, 1, "timeupdate at A-B boundary pauses for sleep-at-end");
assert.strictEqual(video.currentTime, 21, "timeupdate must not seek back to A when sleep-at-end triggers");

win.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)

    def test_has_ab_loop_and_secondary_caption_preserved_across_toggles(self):
        helpers_js = Path("static/themes/modern/js/_helpers.js").resolve()
        player_ui_js = Path("static/themes/modern/js/player_ui.js").resolve()
        player_ui_menus_js = Path("static/themes/modern/js/player_ui_menus.js").resolve()

        script = f"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(Path("tests/js/dom_mock.js").resolve())!r});

const storage = new Map();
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

const trackZh = {{ kind: "subtitles", label: "Chinese", language: "zh-CN", mode: "disabled", cues: [] }};
const trackEn = {{ kind: "subtitles", label: "English", language: "en-US", mode: "disabled", cues: [] }};
const trackJa = {{ kind: "subtitles", label: "Japanese", language: "ja-JP", mode: "disabled", cues: [] }};
for (const tr of [trackZh, trackEn, trackJa]) {{
  const el = new MockEl("track");
  el.setAttribute("kind", "subtitles");
  el.setAttribute("srclang", tr.language);
  el.setAttribute("label", tr.label);
  el.track = tr;
  video.appendChild(el);
}}
video.textTracks = [trackZh, trackEn, trackJa];
root.appendChild(video);

const gestureLayer = new MockEl("div"); gestureLayer.setAttribute("data-player-gesture-layer", ""); root.appendChild(gestureLayer);
const captionStage = new MockEl("div"); captionStage.id = "miku-caption-stage"; root.appendChild(captionStage);
const contextMenuEl = new MockEl("div"); contextMenuEl.id = "miku-player-context-menu"; contextMenuEl.classList.add("hidden"); contextMenuEl.hidden = true; root.appendChild(contextMenuEl);
const captionsBtn = new MockEl("button"); captionsBtn.id = "captions-btn"; root.appendChild(captionsBtn);
const captionsSelect = new MockEl("select"); captionsSelect.setAttribute("data-captions-select", ""); root.appendChild(captionsSelect);
body.appendChild(root);

const doc = Object.assign(new EventTarget(), {{
  body,
  documentElement: new MockEl("html"),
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
  localStorage: {{
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  }},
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
vm.runInContext(fs.readFileSync({str(player_ui_js)!r}, "utf8"), ctx);

// 1. hasAbLoop() on VOD controller and MikuPlayerUI
const ui = win.MikuPlayerUI.mount(root, video, {{ isLive: false }});
assert.strictEqual(ui.hasAbLoop(), false);
assert.strictEqual(win.MikuPlayerUI.hasAbLoop(), false);

const cmEvt = new Event("contextmenu", {{ bubbles: true, cancelable: true }});
cmEvt.clientX = 20;
cmEvt.clientY = 20;
gestureLayer.dispatchEvent(cmEvt);
const abSetA = contextMenuEl.querySelector('[data-context-action="ab-set-a"]');
const abSetB = contextMenuEl.querySelector('[data-context-action="ab-set-b"]');

video.currentTime = 10;
abSetA.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(win.MikuPlayerUI.hasAbLoop(), false, "only point A set is not an active A-B range");

video.currentTime = 30;
abSetB.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(ui.hasAbLoop(), true);
assert.strictEqual(win.MikuPlayerUI.hasAbLoop(), true);

gestureLayer.dispatchEvent(cmEvt);
const abClear = contextMenuEl.querySelector('[data-context-action="ab-clear"]');
assert.ok(abClear, "ab-clear action should be present when A-B range is active");
abClear.dispatchEvent(new Event("click", {{ bubbles: true }}));
assert.strictEqual(win.MikuPlayerUI.hasAbLoop(), false);

// 2. Preserve secondary caption track across caption toggles
const pressC = () => {{
  const e = new Event("keydown", {{ cancelable: true }});
  e.key = "c";
  Object.defineProperty(e, "target", {{ value: body }});
  doc.dispatchEvent(e);
}};

// Turn captions ON (selects zh-CN), then select en-US as secondary
pressC();
ui.selectSecondarySubtitleTrack(trackEn, true);
assert.strictEqual(trackZh.mode, "hidden");
assert.strictEqual(trackEn.mode, "hidden");

// Toggle captions OFF -> both disabled
pressC();
assert.strictEqual(trackZh.mode, "disabled");
assert.strictEqual(trackEn.mode, "disabled");

// Toggle captions back ON -> both primary (zh-CN) and secondary (en-US) restored
pressC();
assert.strictEqual(trackZh.mode, "hidden", "primary track restored on toggle");
assert.strictEqual(trackEn.mode, "hidden", "secondary track must be preserved across caption toggle");

// Explicit "Secondary: Off" clears lastSecondaryCaptionTrack so subsequent off->on does not resurrect it
ui.selectSecondarySubtitleTrack(null, true);
assert.strictEqual(trackEn.mode, "disabled");
pressC();
pressC();
assert.strictEqual(trackZh.mode, "hidden");
assert.strictEqual(trackEn.mode, "disabled", "explicit Secondary: Off must stay off across caption toggles");

win.MikuPlayerUI.destroy();

// 3. Fresh mount with captions disabled in storage but secondary lang saved restores secondary on toggle-on
storage.set("miku_player_captions_enabled", "0");
storage.set("miku_player_captions_lang", "zh-CN");
storage.set("miku_player_captions_secondary_lang", "en-US");
const ui2 = win.MikuPlayerUI.mount(root, video, {{ isLive: false }});
assert.strictEqual(trackZh.mode, "disabled");
assert.strictEqual(trackEn.mode, "disabled");
pressC();
assert.strictEqual(trackZh.mode, "hidden");
assert.strictEqual(trackEn.mode, "hidden", "saved secondary lang must restore when captions are toggled on");
win.MikuPlayerUI.destroy();
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
