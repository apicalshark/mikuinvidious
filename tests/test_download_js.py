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

  // Case 2: Close during pending POST /download cancels late job_id without polling
  form.dispatchEvent(new globalThis.Event("submit"));
  startBtn.dispatchEvent(new globalThis.Event("click"));
  const req2 = pendingPostResolvers.shift();
  closeBtn.dispatchEvent(new globalThis.Event("click"));
  assert.strictEqual(req2.call.aborted, true, "Close must abort pending POST /download");
  req2.resolve({{
    ok: true,
    status: 200,
    json: () => Promise.resolve({{ job_id: "job-orphan-2" }}),
  }});
  await new Promise((r) => setTimeout(r, 20));

  const cancelUrls2 = fetchCalls.filter((c) => c.url.startsWith("/download/cancel/")).map((c) => c.url);
  assert.deepStrictEqual(cancelUrls2, ["/download/cancel/job-orphan-1", "/download/cancel/job-orphan-2"]);
  assert.strictEqual(
    fetchCalls.filter((c) => c.url.startsWith("/download/status/")).length,
    0,
    "Closed pending job must not be polled"
  );
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
