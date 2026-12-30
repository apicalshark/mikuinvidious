# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
DOWNLOAD_JS = ROOT / "static" / "themes" / "modern" / "js" / "download.js"


class DownloadJsPendingCancelTests(unittest.TestCase):
    def test_cancel_close_and_restart_during_inflight_post_abort_and_cancel_late_job(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const doc = new globalThis.EventTarget();
doc.readyState = "complete";
doc.body = new MockEl("body");
doc.documentElement = new MockEl("html");
doc.createElement = (tag) => createMockElement(tag);
doc.createElementNS = (_ns, tag) => createMockElement(tag);
doc.createDocumentFragment = () => createMockFragment();
doc.getElementById = (id) => doc.body.querySelector("#" + id);
doc.querySelector = (sel) => doc.body.querySelector(sel);
doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

const win = new globalThis.EventTarget();
win.helpers = {{
  closeAllM3Dropdowns() {{}},
  initM3Dropdown() {{
    return {{ open() {{}}, close() {{}}, setValue() {{}}, setSelected() {{}}, destroy() {{}} }};
  }},
  bindModalDialog() {{
    return {{ destroy() {{}} }};
  }},
  announce() {{}},
  cleanQualityLabel(s) {{ return String(s || ""); }},
  formatResolutionTier(h) {{ return h ? String(h) + "p" : ""; }},
  getPreferredCodec() {{ return "auto"; }},
  videoCodecRank() {{ return 0; }},
  storage: {{ get() {{ return undefined; }}, set() {{}}, remove() {{}} }},
}};
win.download_options = {{
  videos: [],
  audios: [],
  progressive: [{{ qual: 80, label: "1080P MP4" }}],
}};

const fetchCalls = [];
const beaconCalls = [];
let pendingPostResolvers = [];

class FakeFormData {{
  constructor(form) {{
    this.map = new Map();
    if (form && form._fields) {{
      for (const [k, v] of Object.entries(form._fields)) {{
        this.map.set(k, v);
      }}
    }}
  }}
  get(k) {{ return this.map.has(k) ? this.map.get(k) : null; }}
  set(k, v) {{ this.map.set(k, String(v)); }}
  append(k, v) {{ this.map.set(k, String(v)); }}
  delete(k) {{ this.map.delete(k); }}
}}

const ctx = {{
  console,
  Promise,
  Map,
  Set,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  JSON,
  Error,
  encodeURIComponent,
  AbortController: globalThis.AbortController,
  FormData: FakeFormData,
  Event: globalThis.Event,
  setTimeout,
  clearTimeout,
  document: doc,
  window: win,
  navigator: {{
    sendBeacon(url, body) {{
      beaconCalls.push({{ url, body }});
      return true;
    }},
  }},
  I18n: {{ t: (s) => s }},
  fetch(url, opts) {{
    const call = {{ url, opts: opts || {{}}, aborted: false }};
    fetchCalls.push(call);
    if (opts && opts.signal) {{
      opts.signal.addEventListener("abort", () => {{
        call.aborted = true;
      }});
    }}
    if (url === "/download") {{
      return new Promise((resolve, reject) => {{
        pendingPostResolvers.push({{ resolve, reject, call }});
      }});
    }}
    return Promise.resolve({{
      ok: true,
      status: 200,
      json: () => Promise.resolve({{ state: "cancelled" }}),
    }});
  }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(DOWNLOAD_JS)!r}, "utf8"), ctx);

const form = createMockElement("form");
form.action = "/download";
form.dataset.title = "Test Video";
form._fields = {{ csrf_token: "csrf-123", id: "BV1test", cvid: "0", qual: "80" }};
doc.body.appendChild(form);
win.MikuDownload.attach(form);

(async () => {{
  // Case 1: Click Cancel while POST /download is pending, and also verify pagehide does not beacon null jobId
  form.dispatchEvent(new globalThis.Event("submit"));
  const buttons = doc.body.querySelectorAll("button");
  const startBtn = buttons.find((b) => b.textContent === "Start download");
  const cancelBtn = buttons.find((b) => b.textContent === "Cancel");
  const closeBtn = buttons.find((b) => b.getAttribute("aria-label") === "Close");
  assert.ok(startBtn && cancelBtn && closeBtn);

  startBtn.dispatchEvent(new globalThis.Event("click"));
  assert.strictEqual(fetchCalls.length, 1);
  assert.strictEqual(fetchCalls[0].url, "/download");

  // Pagehide while jobId is null must NOT send beacon
  win.dispatchEvent(new globalThis.Event("pagehide"));
  assert.strictEqual(beaconCalls.length, 0);

  cancelBtn.dispatchEvent(new globalThis.Event("click"));
  assert.strictEqual(fetchCalls[0].aborted, true, "Cancel must abort pending POST /download");
  assert.strictEqual(
    fetchCalls.filter((c) => c.url.startsWith("/download/cancel/")).length,
    0,
    "Cancel must not POST /download/cancel/null"
  );

  // Simulate late server response returning a job_id despite abort
  pendingPostResolvers.shift().resolve({{
    ok: true,
    status: 200,
    json: () => Promise.resolve({{ job_id: "job-orphan-1" }}),
  }});
  await new Promise((r) => setTimeout(r, 20));

  const cancelUrls1 = fetchCalls.filter((c) => c.url.startsWith("/download/cancel/")).map((c) => c.url);
  assert.deepStrictEqual(cancelUrls1, ["/download/cancel/job-orphan-1"]);
  assert.strictEqual(
    fetchCalls.filter((c) => c.url.startsWith("/download/status/")).length,
    0,
    "Cancelled pending job must not be polled"
  );

  // Case 2: Close during pending POST /download keeps job running in background (does not abort/cancel)
  form.dispatchEvent(new globalThis.Event("submit"));
  startBtn.dispatchEvent(new globalThis.Event("click"));
  const req2 = pendingPostResolvers.shift();
  closeBtn.dispatchEvent(new globalThis.Event("click"));
  assert.strictEqual(req2.call.aborted, false, "Close must keep pending POST /download running");
  req2.resolve({{
    ok: true,
    status: 200,
    json: () => Promise.resolve({{ job_id: "job-bg-2" }}),
  }});
  await new Promise((r) => setTimeout(r, 20));

  const cancelUrls2 = fetchCalls.filter((c) => c.url.startsWith("/download/cancel/")).map((c) => c.url);
  assert.deepStrictEqual(cancelUrls2, ["/download/cancel/job-orphan-1"]);
  assert.strictEqual(
    fetchCalls.filter((c) => c.url === "/download/status/job-bg-2").length >= 1,
    true,
    "Background job after Close must continue polling"
  );
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_lazy_download_script_loader_in_comments_js(self):
        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        comments_js = ROOT / "static" / "themes" / "modern" / "js" / "comments.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const head = new MockEl("head");
const nonceMeta = new MockEl("meta", {{ attrs: {{ name: "csp-nonce", content: "nonce-xyz" }} }});
const dlForm = new MockEl("form", {{
  id: "download-form",
  dataset: {{ downloadScript: "/static/themes/modern/dist/js/download.min.js?v=42" }},
}});
const doc = Object.assign(new globalThis.EventTarget(), {{
  head,
  documentElement: head,
  createElement: (tag) => new MockEl(tag),
  getElementById: (id) => (id === "download-form" ? dlForm : null),
  querySelector: (sel) => (sel === 'meta[name="csp-nonce"]' ? nonceMeta : null),
  querySelectorAll: () => [],
}});

const win = Object.assign(new globalThis.EventTarget(), {{
  is_live: false,
  is_progressive_audio: true,
  download_options: {{ videos: [{{ id: 80 }}] }},
  I18n: {{ t: (k) => k, n: (s, p, c) => (c === 1 ? s : p) }},
}});
globalThis.document = doc;
globalThis.window = win;
globalThis.I18n = win.I18n;

eval(fs.readFileSync({str(helpers_js)!r}, "utf8"));
eval(fs.readFileSync({str(comments_js)!r}, "utf8"));
doc.dispatchEvent(new globalThis.Event("DOMContentLoaded"));

(async () => {{
  assert.strictEqual(head.children.length, 0, "Download script must not load eagerly");

  // First submit triggers lazy load; second concurrent submit deduplicates in-flight Promise
  dlForm.dispatchEvent(new globalThis.Event("submit", {{ cancelable: true }}));
  dlForm.dispatchEvent(new globalThis.Event("submit", {{ cancelable: true }}));
  assert.strictEqual(head.children.length, 1, "Concurrent submits must deduplicate script injection");
  const scriptEl1 = head.children[0];
  assert.strictEqual(scriptEl1.src, "/static/themes/modern/dist/js/download.min.js?v=42");
  assert.strictEqual(scriptEl1.nonce, "nonce-xyz");

  // Failure clears cached promise and removes failed script element so retry works cleanly
  scriptEl1.dispatchEvent(new globalThis.Event("error"));
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(head.children.length, 0, "Failed script element must be removed from head");

  dlForm.dispatchEvent(new globalThis.Event("submit", {{ cancelable: true }}));
  assert.strictEqual(head.children.length, 1, "Failed load must allow retry");
  const scriptEl2 = head.children[0];
  assert.notStrictEqual(scriptEl2, scriptEl1, "Retry must inject a fresh script element");

  let setOptionsArg = null;
  let attachedForm = null;
  let replayedSubmits = 0;
  win.MikuDownload = {{
    setOptions: (opts) => {{ setOptionsArg = opts; }},
    attach: (form) => {{
      attachedForm = form;
      form.addEventListener("submit", () => {{ replayedSubmits += 1; }});
    }},
  }};
  scriptEl2.dispatchEvent(new globalThis.Event("load"));
  await new Promise((r) => setTimeout(r, 10));

  assert.deepStrictEqual(setOptionsArg, {{ videos: [{{ id: 80 }}] }});
  assert.strictEqual(attachedForm, dlForm);
  assert.strictEqual(replayedSubmits, 1, "Submit event must be replayed after attach");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_resolve_selection_summary_and_payload_parity(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const doc = new globalThis.EventTarget();
doc.readyState = "complete";
doc.body = new MockEl("body");
doc.documentElement = new MockEl("html");
doc.createElement = (tag) => createMockElement(tag);
doc.createElementNS = (_ns, tag) => createMockElement(tag);
doc.createDocumentFragment = () => createMockFragment();
doc.getElementById = (id) => doc.body.querySelector("#" + id);
doc.querySelector = (sel) => doc.body.querySelector(sel);
doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

const win = new globalThis.EventTarget();
const menuOnChange = new Map();
win.helpers = {{
  closeAllM3Dropdowns() {{}},
  initM3Dropdown(opts) {{
    if (opts && opts.menu && opts.menu.id && typeof opts.onChange === "function") {{
      menuOnChange.set(opts.menu.id, opts.onChange);
    }}
    return {{ open() {{}}, close() {{}}, setValue() {{}}, setSelected() {{}}, destroy() {{}} }};
  }},
  bindModalDialog() {{ return {{ destroy() {{}} }}; }},
  announce() {{}},
  cleanQualityLabel(s) {{ return String(s || ""); }},
  formatResolutionTier(h) {{ return h ? String(h) + "p" : ""; }},
  getPreferredCodec() {{ return "auto"; }},
  videoCodecRank() {{ return 0; }},
  readClientBoolPref() {{ return true; }},
  storage: {{ get() {{ return undefined; }}, set() {{}}, remove() {{}} }},
}};

const postedPayloads = [];
class FakeFormData {{
  constructor(form) {{
    this.map = new Map();
    if (form && form._fields) {{
      for (const [k, v] of Object.entries(form._fields)) this.map.set(k, v);
    }}
  }}
  get(k) {{ return this.map.has(k) ? this.map.get(k) : null; }}
  set(k, v) {{ this.map.set(k, String(v)); }}
  append(k, v) {{ this.map.set(k, String(v)); }}
  delete(k) {{ this.map.delete(k); }}
}}

const ctx = {{
  console, Promise, Map, Set, Date, Math, Number, String, Array, Object, JSON, Error,
  encodeURIComponent,
  AbortController: globalThis.AbortController,
  FormData: FakeFormData,
  Event: globalThis.Event,
  setTimeout, clearTimeout,
  document: doc, window: win,
  navigator: {{ sendBeacon: () => true }},
  I18n: {{ t: (s) => s }},
  fetch(url, opts) {{
    if (url === "/download") {{
      postedPayloads.push(Object.fromEntries(opts.body.map.entries()));
      return Promise.resolve({{
        ok: true, status: 200,
        json: () => Promise.resolve({{ job_id: "j-" + postedPayloads.length }}),
      }});
    }}
    return Promise.resolve({{
      ok: true, status: 200,
      json: () => Promise.resolve({{ state: "done", ready_url: "/dl/done" }}),
    }});
  }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(DOWNLOAD_JS)!r}, "utf8"), ctx);

const form = createMockElement("form");
form.action = "/download";
form.dataset.title = "Parity Test";
form._fields = {{ csrf_token: "tok", id: "BV1parity", cvid: "0" }};
doc.body.appendChild(form);
win.MikuDownload.attach(form);

function getSheetEls() {{
  const buttons = doc.body.querySelectorAll("button");
  const startBtn = buttons.find((b) => b.textContent === "Start download");
  const summary = doc.body.querySelectorAll("p").find((el) =>
    el.className && el.className.includes("font-medium")
  );
  return {{ startBtn, summary }};
}}

function selectDropdownOption(menuId, matchFn) {{
  const menu = doc.getElementById(menuId);
  assert.ok(menu, "Expected menu " + menuId);
  const opt = menu.querySelectorAll("button").find(matchFn);
  assert.ok(opt, "Expected matching option in " + menuId);
  const onChange = menuOnChange.get(menuId);
  assert.ok(typeof onChange === "function", "Expected onChange for " + menuId);
  onChange(opt.getAttribute("data-m3-option-value"));
}}

async function clickStartAndCancel() {{
  const {{ startBtn }} = getSheetEls();
  startBtn.dispatchEvent(new globalThis.Event("click"));
  await new Promise((r) => setTimeout(r, 20));
  const cancelBtn = doc.body.querySelectorAll("button").find((b) => b.textContent === "Cancel");
  if (cancelBtn) cancelBtn.dispatchEvent(new globalThis.Event("click"));
  await new Promise((r) => setTimeout(r, 20));
}}

(async () => {{
  // 1. DASH Video + FLAC Audio -> MKV container
  win.MikuDownload.setOptions({{
    videos: [{{ id: 80, codecid: 7, height: 1080, fps: 60, bandwidth: 4000000, codec_label: "AVC", size_bytes: 10485760 }}],
    audios: [
      {{ id: 30251, codecid: 0, bandwidth: 1000000, codec_label: "FLAC", container: "flac", size_bytes: 2097152 }},
      {{ id: 30280, codecid: 0, bandwidth: 192000, codec_label: "AAC", container: "m4a", size_bytes: 1048576 }},
    ],
    progressive: [],
  }});
  form.dispatchEvent(new globalThis.Event("submit"));

  let {{ startBtn, summary }} = getSheetEls();
  assert.strictEqual(startBtn.disabled, false);
  assert.ok(summary.textContent.includes("1080p 60fps AVC + 1000 kbps FLAC"), summary.textContent);
  await clickStartAndCancel();
  assert.strictEqual(postedPayloads[0].mode, "video");
  assert.strictEqual(postedPayloads[0].qual, "80");
  assert.strictEqual(postedPayloads[0].a_qn, "30251");

  // 2. DASH Audio only
  form.dispatchEvent(new globalThis.Event("submit"));
  selectDropdownOption("miku-dl-video-select-menu", (b) => b.getAttribute("data-m3-option-value") === "__none__");
  ({{ startBtn, summary }} = getSheetEls());
  assert.strictEqual(startBtn.disabled, false);
  assert.ok(summary.textContent.includes("Audio only"), summary.textContent);
  await clickStartAndCancel();
  assert.strictEqual(postedPayloads[1].mode, "audio");
  assert.strictEqual(postedPayloads[1].a_qn, "30251");

  // 3. DASH Video only
  form.dispatchEvent(new globalThis.Event("submit"));
  selectDropdownOption("miku-dl-video-select-menu", (b) => b.getAttribute("data-m3-option-value") && b.getAttribute("data-m3-option-value") !== "__none__");
  selectDropdownOption("miku-dl-audio-select-menu", (b) => b.getAttribute("data-m3-option-value") === "__none__");
  ({{ startBtn, summary }} = getSheetEls());
  assert.strictEqual(startBtn.disabled, false);
  assert.ok(summary.textContent.includes("Video only (silent)"), summary.textContent);
  await clickStartAndCancel();
  assert.strictEqual(postedPayloads[2].mode, "video_only");
  assert.strictEqual(postedPayloads[2].qual, "80");

  // 4. DASH neither selected -> disabled with prompt
  form.dispatchEvent(new globalThis.Event("submit"));
  selectDropdownOption("miku-dl-video-select-menu", (b) => b.getAttribute("data-m3-option-value") === "__none__");
  selectDropdownOption("miku-dl-audio-select-menu", (b) => b.getAttribute("data-m3-option-value") === "__none__");
  ({{ startBtn, summary }} = getSheetEls());
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(summary.textContent, "Select at least a video or audio track");

  // 5. Progressive track -> payload label has no container suffix, summary matches label
  win.MikuDownload.setOptions({{
    videos: [],
    audios: [],
    progressive: [{{ quality: 64, ext: ".flv", new_description: "720P Prog" }}],
  }});
  form.dispatchEvent(new globalThis.Event("submit"));
  ({{ startBtn, summary }} = getSheetEls());
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(summary.textContent, "720P Prog");
  await clickStartAndCancel();
  assert.strictEqual(postedPayloads[3].mode, "video");
  assert.strictEqual(postedPayloads[3].qual, "64");

  // 6. Unmatched progressive selection -> keeps previous summary text, disables start button
  const prevSummaryText = summary.textContent;
  form.dispatchEvent(new globalThis.Event("submit"));
  menuOnChange.get("miku-dl-video-select-menu")("missing-id");
  assert.strictEqual(startBtn.disabled, false, "renderPicker resets unmatched progressive id to first item");
  win.MikuDownload.setOptions({{ videos: [], audios: [], progressive: [] }});
  form.dispatchEvent(new globalThis.Event("submit"));
  assert.strictEqual(summary.textContent, prevSummaryText);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_download_sheet_dialog_has_mobile_overflow_classes(self):
        src = DOWNLOAD_JS.read_text(encoding="utf-8")
        sheet_start = src.index("function buildSheet()")
        sheet_block = src[sheet_start : sheet_start + 1200]
        self.assertIn("max-h-full", sheet_block)
        self.assertIn("overflow-y-auto", sheet_block)
        self.assertIn("custom-scrollbar", sheet_block)

    def test_pagehide_stops_polling_hides_dialog_resets_button_and_prevents_stale_resume(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const doc = new globalThis.EventTarget();
doc.readyState = "complete";
doc.body = new MockEl("body");
doc.documentElement = new MockEl("html");
doc.createElement = (tag) => createMockElement(tag);
doc.createElementNS = (_ns, tag) => createMockElement(tag);
doc.createDocumentFragment = () => createMockFragment();
doc.getElementById = (id) => doc.body.querySelector("#" + id);
doc.querySelector = (sel) => doc.body.querySelector(sel);
doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

const win = new globalThis.EventTarget();
win.helpers = {{
  closeAllM3Dropdowns() {{}},
  initM3Dropdown() {{
    return {{ open() {{}}, close() {{}}, setValue() {{}}, setSelected() {{}}, destroy() {{}} }};
  }},
  bindModalDialog() {{
    return {{ destroy() {{}} }};
  }},
  announce() {{}},
  cleanQualityLabel(s) {{ return String(s || ""); }},
  formatResolutionTier(h) {{ return h ? String(h) + "p" : ""; }},
  getPreferredCodec() {{ return "auto"; }},
  videoCodecRank() {{ return 0; }},
  storage: {{ get() {{ return undefined; }}, set() {{}}, remove() {{}} }},
}};
win.download_options = {{
  videos: [],
  audios: [],
  progressive: [{{ qual: 80, label: "1080P MP4" }}],
}};

const beaconCalls = [];
const statusCalls = [];
const timers = [];
let nextTimerId = 1;
let pendingPollResolve = null;

class FakeFormData {{
  constructor(form) {{
    this.map = new Map();
    if (form && form._fields) {{
      for (const [k, v] of Object.entries(form._fields)) this.map.set(k, v);
    }}
  }}
  get(k) {{ return this.map.has(k) ? this.map.get(k) : null; }}
  set(k, v) {{ this.map.set(k, String(v)); }}
  append(k, v) {{ this.map.set(k, String(v)); }}
  delete(k) {{ this.map.delete(k); }}
}}

const ctx = {{
  console, Promise, Map, Set, Date, Math, Number, String, Array, Object, JSON, Error,
  encodeURIComponent,
  AbortController: globalThis.AbortController,
  FormData: FakeFormData,
  Event: globalThis.Event,
  setTimeout(fn, ms) {{
    const id = nextTimerId++;
    timers.push({{ id, fn, ms, cleared: false }});
    return id;
  }},
  clearTimeout(id) {{
    const t = timers.find((x) => x.id === id);
    if (t) t.cleared = true;
  }},
  document: doc,
  window: win,
  navigator: {{
    sendBeacon(url, body) {{
      beaconCalls.push({{ url, body }});
      return true;
    }},
  }},
  I18n: {{ t: (s) => s }},
  fetch(url) {{
    if (url === "/download") {{
      return Promise.resolve({{
        ok: true,
        status: 200,
        json: () => Promise.resolve({{ job_id: "job-bfcache-1" }}),
      }});
    }}
    if (url.startsWith("/download/status/")) {{
      statusCalls.push(url);
      return new Promise((resolve) => {{
        pendingPollResolve = resolve;
      }});
    }}
    return Promise.resolve({{ ok: true, status: 200, json: () => Promise.resolve({{}}) }});
  }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(DOWNLOAD_JS)!r}, "utf8"), ctx);

const form = createMockElement("form");
form.action = "/download";
form.dataset.title = "BFCache Test";
form._fields = {{ csrf_token: "csrf-1", id: "BV1bf", cvid: "0", qual: "80" }};
const triggerBtn = createMockElement("button");
triggerBtn.type = "submit";
const labelSpan = createMockElement("span");
labelSpan.textContent = "Download";
triggerBtn.appendChild(labelSpan);
form.appendChild(triggerBtn);
doc.body.appendChild(form);
win.MikuDownload.attach(form);

(async () => {{
  form.dispatchEvent(new globalThis.Event("submit"));
  const startBtn = doc.body.querySelectorAll("button").find((b) => b.textContent === "Start download");
  assert.ok(startBtn);
  startBtn.dispatchEvent(new globalThis.Event("click"));
  for (let i = 0; i < 8; i++) await Promise.resolve();

  assert.strictEqual(statusCalls.length, 1);
  assert.strictEqual(statusCalls[0], "/download/status/job-bfcache-1");

  win.dispatchEvent(new globalThis.Event("pagehide"));
  assert.strictEqual(beaconCalls.length, 1);
  assert.strictEqual(beaconCalls[0].url, "/download/cancel/job-bfcache-1");
  assert.strictEqual(labelSpan.textContent, "Download", "button label must reset on pagehide");

  const backdrop = doc.body.children.find((el) => el.getAttribute && el.getAttribute("role") === "dialog" || (el.className && el.className.includes("fixed")));
  assert.ok(backdrop && backdrop.classList.contains("hidden"), "dialog must hide on pagehide");

  // Resolve in-flight poll after pagehide -> must not schedule another timer or trigger direct download
  const timersBefore = timers.filter((t) => !t.cleared).length;
  pendingPollResolve({{
    ok: true,
    status: 200,
    json: () => Promise.resolve({{ state: "downloading", percent: 50 }}),
  }});
  for (let i = 0; i < 8; i++) await Promise.resolve();
  assert.strictEqual(timers.filter((t) => !t.cleared).length, timersBefore, "late poll response after pagehide must not schedule timer");

  // Re-opening sheet after bfcache restore shows picker pane (Start download button visible)
  form.dispatchEvent(new globalThis.Event("submit"));
  assert.strictEqual(backdrop.classList.contains("hidden"), false);
  const pickerStart = doc.body.querySelectorAll("button").find((b) => b.textContent === "Start download");
  assert.ok(pickerStart && !pickerStart.classList.contains("hidden"));
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
