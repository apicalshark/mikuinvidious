# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import shutil
import subprocess
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
SHARE_JS = ROOT / "static" / "themes" / "modern" / "js" / "share.js"


def _find_node():
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    return node_bin


class TestShareChipAndTemplate(unittest.TestCase):
    def setUp(self):
        self.env = Environment(loader=FileSystemLoader(str(ROOT / "templates")))
        self.env.globals["_"] = lambda s: s
        self.env.filters["pic"] = lambda s: s
        self.env.filters["date"] = lambda s: s
        self.env.filters["intsep"] = lambda s: str(s)
        self.env.filters["format_desc"] = lambda s: s
        self.env.filters["reply_content"] = lambda s: s
        self.env.filters["reply_pictures"] = lambda s: []
        self.env.filters["ugc_season"] = lambda s: None
        self.env.filters["secdur"] = lambda s: str(s)
        self.env.filters["danmaku_url"] = lambda s: f"/res/danmaku/s/test/{s}"
        self.env.filters["subtitle_url"] = lambda s: f"/res/subtitle/s/test/{s}"

    def test_m3_chip_renders_button_when_interactive_without_href(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_chip %}
            {{ m3_chip(label='42', icon='ion-md-share', id='share-btn', is_interactive=True, title='Share', aria_label='Share', aria_haspopup='dialog') }}
        """)
        rendered = template.render()
        self.assertIn("<button", rendered)
        self.assertIn('type="button"', rendered)
        self.assertIn('id="share-btn"', rendered)
        self.assertIn('aria-label="Share"', rendered)
        self.assertIn('aria-haspopup="dialog"', rendered)
        self.assertIn("cursor-pointer", rendered)

    def test_video_template_renders_interactive_share_chip_for_vod_and_live(self):
        template = self.env.get_template("themes/modern/video.html")
        base_ctx = {
            "vid": "BV1xx411c7mD",
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Test Video",
                "pic": "http://example.com/pic.jpg",
                "desc": "Desc",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Music",
                "stat": {"view": 1000, "like": 100, "coin": 50, "favorite": 30, "share": 12},
                "owner": {"mid": 123, "name": "Creator", "face": "http://example.com/f.jpg"},
            },
            "vset": [{"page": 1, "part": "P1"}],
            "idx": 0,
            "is_live": False,
            "is_audio": False,
            "is_progressive_audio": False,
            "vtags": [],
            "vrelated": [],
            "supported_src": [],
            "ato": False,
            "asset_version": "1",
            "i18n_catalog": {},
            "locale": "en",
            "csp_nonce": "nonce",
            "vcomments": {"page": {"count": 0}, "replies": []},
        }
        vod_html = template.render(**base_ctx)
        self.assertIn('id="share-btn"', vod_html)
        self.assertIn("<button", vod_html)
        self.assertIn('src="/static/themes/modern/dist/js/share.min.js?v=1"', vod_html)

        live_ctx = dict(base_ctx, vid="12345", is_live=True)
        live_ctx["vinfo"] = dict(base_ctx["vinfo"], bvid="12345")
        live_html = template.render(**live_ctx)
        self.assertIn('id="share-btn"', live_html)
        self.assertIn('aria-haspopup="dialog"', live_html)
        self.assertIn('src="/static/themes/modern/dist/js/share.min.js?v=1"', live_html)


class TestTimestampDeepLinkingJS(unittest.TestCase):
    def test_timestamp_parsing_clamping_and_one_time_seek_across_modes(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const doc = new EventTarget();
doc.getElementById = () => null;
const ctx = {{
  console,
  URL,
  URLSearchParams,
  Event,
  EventTarget,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  document: doc,
  window: {{}},
  location: {{ href: "https://miku.example/video/BV1xx411c7mD", search: "", hash: "" }},
}};
ctx.window.location = ctx.location;
ctx.globalThis = ctx;
vm.runInNewContext(src + "\\nthis.DashPlayerManager = DashPlayerManager;", ctx);

const {{ parseStartTimeValue, getInitialStartTime, clampSeekTime, scheduleInitialSeek }} = ctx.window.MikuTimestamp;

function assertEq(actual, expected, msg) {{
  if (actual !== expected) {{
    throw new Error((msg || "Mismatch") + ": expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }}
}}

assertEq(parseStartTimeValue("90"), 90, "plain integer seconds");
assertEq(parseStartTimeValue("45s"), 45, "seconds unit");
assertEq(parseStartTimeValue("2m30s"), 150, "minutes + seconds");
assertEq(parseStartTimeValue("1h2m3s"), 3723, "hours + minutes + seconds");
assertEq(parseStartTimeValue("1H2M3S"), 3723, "case-insensitive units");
assertEq(parseStartTimeValue("0"), null, "zero returns null");
assertEq(parseStartTimeValue("-10"), null, "negative returns null");
assertEq(parseStartTimeValue("abc"), null, "garbage returns null");
assertEq(parseStartTimeValue(""), null, "empty returns null");

assertEq(getInitialStartTime({{ search: "?t=90", hash: "" }}), 90, "?t=90");
assertEq(getInitialStartTime({{ search: "?t=1m30s", hash: "" }}), 90, "?t=1m30s");
assertEq(getInitialStartTime({{ search: "?start=90", hash: "" }}), 90, "?start=90");
assertEq(getInitialStartTime({{ search: "", hash: "#t=90" }}), 90, "#t=90");
assertEq(getInitialStartTime({{ search: "", hash: "#section=1&t=2m30s" }}), 150, "#section=1&t=2m30s");
assertEq(getInitialStartTime({{ search: "?t=invalid&start=45", hash: "" }}), 45, "fallback to start");
assertEq(getInitialStartTime({{ search: "?t=-5", hash: "" }}), null, "invalid negative");

assertEq(clampSeekTime(90, 300), 90, "within duration");
assertEq(clampSeekTime(500, 300), 299.5, "beyond duration clamped safely");
assertEq(clampSeekTime(90, NaN), 90, "unknown duration passes through");
assertEq(clampSeekTime(-5, 300), null, "negative clamped to null");

// 1. Native / FLV loadedmetadata seek (once only)
const nativeVideo = new EventTarget();
nativeVideo.readyState = 0;
nativeVideo.duration = 200;
const nativeSeeks = [];
Object.defineProperty(nativeVideo, "currentTime", {{
  get() {{ return nativeSeeks.length ? nativeSeeks[nativeSeeks.length - 1] : 0; }},
  set(v) {{ nativeSeeks.push(v); }},
}});
scheduleInitialSeek(nativeVideo, 90);
assertEq(nativeSeeks.length, 0, "waits for loadedmetadata");
nativeVideo.dispatchEvent(new Event("loadedmetadata"));
assertEq(nativeSeeks.length, 1, "seeks once on loadedmetadata");
assertEq(nativeSeeks[0], 90, "seeks to 90");
nativeVideo.dispatchEvent(new Event("loadedmetadata"));
assertEq(nativeSeeks.length, 1, "does not re-seek on subsequent loadedmetadata");

// 2. Beyond-duration native seek clamps safely
const shortVideo = new EventTarget();
shortVideo.readyState = 1;
shortVideo.duration = 60;
const shortSeeks = [];
Object.defineProperty(shortVideo, "currentTime", {{
  get() {{ return shortSeeks[0] || 0; }},
  set(v) {{ shortSeeks.push(v); }},
}});
scheduleInitialSeek(shortVideo, 999);
assertEq(shortSeeks.length, 1, "seeks immediately when readyState >= 1");
assertEq(shortSeeks[0], 59.5, "clamps beyond duration");

// 3. DashPlayerManager STREAM_INITIALIZED initial seek (once only)
const dashHandlers = {{}};
const dashSeeks = [];
ctx.dashjs = {{
  MediaPlayer: Object.assign(
    () => ({{
      create: () => ({{
        initialize() {{}},
        updateSettings() {{}},
        on(evt, fn) {{ dashHandlers[evt] = fn; }},
        off() {{}},
        duration: () => 240,
        seek(t) {{ dashSeeks.push(t); }},
        getTracksFor: () => [],
        getRepresentationsByType: () => [],
        getCurrentRepresentationForType: () => null,
        reset() {{}},
      }}),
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
const dashVideo = new EventTarget();
dashVideo.duration = NaN;
dashVideo.play = () => Promise.resolve();
const dm = new ctx.DashPlayerManager(dashVideo, "/video/dash/manifest.mpd", 90);
dm.init();
assertEq(dashSeeks.length, 0, "DASH waits for STREAM_INITIALIZED");
dashHandlers.streamInitialized();
assertEq(dashSeeks.length, 1, "DASH seeks once on STREAM_INITIALIZED");
assertEq(dashSeeks[0], 90, "DASH sought to 90");
dashHandlers.streamInitialized();
assertEq(dashSeeks.length, 1, "DASH does not re-seek on reconnect/re-init");
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class TestShareModalJS(unittest.TestCase):
    def test_share_url_builder_and_modal_interactions(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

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
    this.children = [];
    this.parentNode = null;
    this.value = "";
    this.checked = false;
    this.readOnly = false;
    this.disabled = false;
    this.hidden = false;
    this.textContent = "";
    this.className = "";
    this.selected = false;
    this.offsetParent = {{}};
    this.classList = {{
      _el: this,
      _tokens() {{ return new Set(String(this._el.className || "").split(/\\s+/).filter(Boolean)); }},
      _write(s) {{ this._el.className = Array.from(s).join(" "); }},
      add(...cs) {{ const s = this._tokens(); cs.forEach((c) => s.add(c)); this._write(s); }},
      remove(...cs) {{ const s = this._tokens(); cs.forEach((c) => s.delete(c)); this._write(s); }},
      toggle(c, force) {{
        const s = this._tokens();
        if (force === undefined) {{ if (s.has(c)) s.delete(c); else s.add(c); }}
        else if (force) s.add(c); else s.delete(c);
        this._write(s);
      }},
      contains(c) {{ return this._tokens().has(c); }},
    }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  appendChild(ch) {{ ch.parentNode = this; this.children.push(ch); return ch; }}
  append(...chs) {{ chs.forEach((c) => this.appendChild(c)); }}
  removeChild(ch) {{
    const i = this.children.indexOf(ch);
    if (i >= 0) this.children.splice(i, 1);
    ch.parentNode = null;
  }}
  focus() {{ doc.activeElement = this; }}
  select() {{ this.selected = true; }}
  contains(node) {{ return node === this || this._all().includes(node); }}
  closest(sel) {{
    let cur = this;
    while (cur) {{
      if (sel === ".hidden" && cur.classList.contains("hidden")) return cur;
      cur = cur.parentNode;
    }}
    return null;
  }}
  _all() {{
    const out = [];
    const walk = (n) => {{
      for (const ch of n.children || []) {{
        out.push(ch);
        walk(ch);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelectorAll(sel) {{
    if (sel.includes("button:not([disabled])")) {{
      return this._all().filter((el) => {{
        if (el.disabled || el.hidden) return false;
        return el.tagName === "BUTTON" || el.tagName === "INPUT";
      }});
    }}
    return [];
  }}
}}

const body = new MockEl("body");
const shareBtn = new MockEl("button");
shareBtn.id = "share-btn";
const videoEl = new MockEl("video");
videoEl.id = "player";
videoEl.currentTime = 134.8;
body.append(shareBtn, videoEl);

const doc = new EventTarget();
doc.body = body;
doc.cookie = "";
doc.activeElement = shareBtn;
doc.createElement = (tag) => new MockEl(tag);
doc.getElementById = (id) => {{
  if (id === "share-btn") return shareBtn;
  if (id === "player") return videoEl;
  return body._all().find((el) => el.id === id) || null;
}};
let execCommandCalls = 0;
doc.execCommand = (cmd) => {{
  if (cmd === "copy") {{
    execCommandCalls += 1;
    return true;
  }}
  return false;
}};

const copied = [];
const ctx = {{
  console,
  URL,
  URLSearchParams,
  Event,
  EventTarget,
  setTimeout: (fn) => 1,
  clearTimeout: () => {{}},
  document: doc,
  navigator: {{
    clipboard: {{
      writeText: (text) => {{
        copied.push(text);
        return Promise.resolve();
      }},
    }},
  }},
  I18n: {{ t: (s) => s }},
  window: {{
    isSecureContext: true,
    current_vid: "BV1xx411c7mD",
    idx: 1,
    total_pages: 3,
    is_live: false,
    is_audio: true,
    is_progressive_audio: false,
    ep_id: "",
    location: {{
      origin: "https://miku.example",
      pathname: "/video/BV1xx411c7mD:1",
      search: "?listen=1&spm_id_from=track",
      protocol: "https:",
    }},
  }},
}};
ctx.location = ctx.window.location;
ctx.globalThis = ctx;

const helpersSrc = fs.readFileSync({str(HELPERS_JS)!r}, "utf8");
vm.runInNewContext(helpersSrc, ctx);
const src = fs.readFileSync({str(SHARE_JS)!r}, "utf8");
vm.runInNewContext(src, ctx);

const {{ formatTimestamp, parseTimestamp, buildShareUrl, initShareModal, copyToClipboard }} = ctx.window.MikuShare;

function assertEq(actual, expected, msg) {{
  if (actual !== expected) {{
    throw new Error((msg || "Mismatch") + ": expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }}
}}

assertEq(formatTimestamp(0), "00:00", "format 0");
assertEq(formatTimestamp(134.9), "02:14", "format 134");
assertEq(formatTimestamp(3723), "01:02:03", "format 3723");

assertEq(parseTimestamp("90"), 90, "parse 90");
assertEq(parseTimestamp("1:30"), 90, "parse 1:30");
assertEq(parseTimestamp("02:14"), 134, "parse 02:14");
assertEq(parseTimestamp("1:02:03"), 3723, "parse 1:02:03");
assertEq(parseTimestamp("2m30s"), 150, "parse 2m30s");
assertEq(parseTimestamp("bad"), null, "parse invalid");

assertEq(
  buildShareUrl({{
    destination: "miku",
    vid: "BV1xx411c7mD",
    idx: 1,
    isLive: false,
    isAudio: true,
    isProgressiveAudio: false,
    origin: "https://miku.example",
    includeStart: true,
    startSeconds: 134,
  }}),
  "https://miku.example/video/BV1xx411c7mD:1?listen=1&t=134",
  "miku multi-part audio with timestamp"
);

assertEq(
  buildShareUrl({{
    destination: "bilibili",
    vid: "BV1xx411c7mD",
    idx: 1,
    isLive: false,
    isAudio: true,
    isProgressiveAudio: false,
    origin: "https://miku.example",
    includeStart: true,
    startSeconds: 134,
  }}),
  "https://www.bilibili.com/video/BV1xx411c7mD?p=2&t=134",
  "bilibili multi-part with timestamp and no tracking"
);

assertEq(
  buildShareUrl({{
    destination: "bilibili",
    vid: "12345",
    idx: 0,
    isLive: true,
    isAudio: false,
    isProgressiveAudio: false,
    origin: "https://miku.example",
    includeStart: true,
    startSeconds: 50,
  }}),
  "https://live.bilibili.com/12345",
  "live bilibili link omits timestamp"
);

(async () => {{
  const modal = initShareModal();
  shareBtn.dispatchEvent(new Event("click"));
  assertEq(modal.isOpen(), true, "modal opens on share button click");
  assertEq(modal.elements.startCheckbox.checked, true, "start checkbox pre-checked when currentTime > 0");
  assertEq(modal.elements.startInput.value, "02:14", "start input pre-filled with floored currentTime");
  assertEq(
    modal.elements.urlInput.value,
    "https://miku.example/video/BV1xx411c7mD:1?listen=1&t=134",
    "preview URL preserves idx and listen=1 and strips tracking"
  );

  // Edit timestamp input
  modal.elements.startInput.value = "1:30";
  modal.elements.startInput.dispatchEvent(new Event("input"));
  assertEq(
    modal.elements.urlInput.value,
    "https://miku.example/video/BV1xx411c7mD:1?listen=1&t=90",
    "editing time input updates t immediately"
  );

  // Toggle Start at off
  modal.elements.startCheckbox.checked = false;
  modal.elements.startCheckbox.dispatchEvent(new Event("change"));
  assertEq(
    modal.elements.urlInput.value,
    "https://miku.example/video/BV1xx411c7mD:1?listen=1",
    "unchecking Start at removes t"
  );

  // Switch to Bilibili
  modal.elements.biliBtn.dispatchEvent(new Event("click"));
  assertEq(
    modal.elements.urlInput.value,
    "https://www.bilibili.com/video/BV1xx411c7mD?p=2",
    "switching to Bilibili updates preview URL cleanly"
  );

  // Copy via Clipboard API
  modal.elements.copyBtn.dispatchEvent(new Event("click"));
  await Promise.resolve();
  await Promise.resolve();
  assertEq(copied.length, 1, "clipboard.writeText called");
  assertEq(copied[0], "https://www.bilibili.com/video/BV1xx411c7mD?p=2", "copied URL matches preview");
  assertEq(modal.elements.copyBtn.textContent, "Copied", "copy button shows Copied state");

  // Fallback copy in non-secure context
  ctx.window.isSecureContext = false;
  const fallbackOk = await copyToClipboard("https://miku.example/video/BV1xx411c7mD");
  assertEq(fallbackOk, true, "fallback copy returns true");
  assertEq(execCommandCalls, 1, "execCommand copy invoked in non-secure context");

  // Tab and Shift+Tab focus trapping via shared modal helper
  const hiddenBtn = new MockEl("button");
  hiddenBtn.className = "hidden";
  modal.elements.dialog.appendChild(hiddenBtn);
  const focusables = ctx.window.helpers.getFocusableElements(modal.elements.dialog);
  assertEq(focusables.includes(hiddenBtn), false, "hidden control excluded from Tab cycle");
  focusables[focusables.length - 1].focus();
  let stopped = false;
  const tabFwd = new Event("keydown", {{ cancelable: true }});
  tabFwd.key = "Tab";
  tabFwd.shiftKey = false;
  tabFwd.stopPropagation = () => {{ stopped = true; }};
  modal.elements.dialog.dispatchEvent(tabFwd);
  assertEq(stopped, true, "dialog keydown stops propagation");
  assertEq(doc.activeElement, focusables[0], "Tab wraps from last to first focusable");

  const tabBack = new Event("keydown", {{ cancelable: true }});
  tabBack.key = "Tab";
  tabBack.shiftKey = true;
  tabBack.stopPropagation = () => {{}};
  modal.elements.dialog.dispatchEvent(tabBack);
  assertEq(doc.activeElement, focusables[focusables.length - 1], "Shift+Tab wraps from first to last");

  // Escape closes modal and restores focus
  const esc = new Event("keydown", {{ cancelable: true }});
  esc.key = "Escape";
  esc.stopPropagation = () => {{}};
  modal.elements.dialog.dispatchEvent(esc);
  assertEq(modal.isOpen(), false, "Escape closes modal");
  assertEq(doc.activeElement, shareBtn, "Escape restores focus to trigger");

  // Document-level Escape dismissal when focus is outside dialog
  shareBtn.dispatchEvent(new Event("click"));
  assertEq(modal.isOpen(), true, "re-opens modal for document Escape test");
  doc.activeElement = doc.body;
  const docEsc = new Event("keydown", {{ cancelable: true }});
  docEsc.key = "Escape";
  doc.dispatchEvent(docEsc);
  assertEq(modal.isOpen(), false, "document Escape closes modal");
  assertEq(doc.activeElement, shareBtn, "document Escape restores focus to trigger");

  // Backdrop click dismissal
  shareBtn.dispatchEvent(new Event("click"));
  assertEq(modal.isOpen(), true, "re-opens modal");
  const bgClick = new Event("click");
  Object.defineProperty(bgClick, "target", {{ value: modal.elements.backdrop }});
  modal.elements.backdrop.dispatchEvent(bgClick);
  assertEq(modal.isOpen(), false, "backdrop click closes modal");

  // Live stream modal omits Start at row
  ctx.window.is_live = true;
  ctx.window.current_vid = "99999";
  shareBtn.dataset.shareInit = "0";
  const liveModal = initShareModal();
  assertEq(liveModal.elements.startCheckbox, null, "live modal omits start checkbox");
  assertEq(liveModal.elements.startInput, null, "live modal omits start input");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
