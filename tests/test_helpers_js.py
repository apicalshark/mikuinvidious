# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODERN_JS = ROOT / "static" / "themes" / "modern" / "js"
HELPERS_JS = MODERN_JS / "_helpers.js"
FEATURE_SCRIPTS = (
    "player_ui.js",
    "watch_history.js",
    "subscriptions.js",
    "history_page.js",
    "share.js",
    "convert.js",
)


def _find_node() -> str | None:
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    return node_bin


class HelpersJsTests(unittest.TestCase):
    def test_no_duplicate_helper_definitions_in_feature_scripts(self):
        forbidden = re.compile(
            r"(?:function\s+(?:formatTime|formatDuration|formatTimestamp|formatRelativeDate|"
            r"formatRelativeTime|getInitial|copyToClipboard|fallbackCopy|t)\s*\(|"
            r"(?:const|let|var)\s+t\s*=)"
        )
        for filename in FEATURE_SCRIPTS:
            src = (MODERN_JS / filename).read_text(encoding="utf-8")
            self.assertIsNone(
                forbidden.search(src),
                f"Unexpected duplicate helper definition found in {filename}",
            )

        shared_utility_forbidden = re.compile(
            r"function\s+(?:disconnectObserver|updatePaginationControls|appendNextPage|"
            r"setupObserver|triggerDownload|buildWatchUrl|buildVideoUrl)\s*\("
        )
        for filename in (*FEATURE_SCRIPTS, "watch_queue.js", "player.js"):
            src = (MODERN_JS / filename).read_text(encoding="utf-8")
            self.assertIsNone(
                shared_utility_forbidden.search(src),
                f"Unexpected duplicate utility definition found in {filename}",
            )

        duplicate_script_loader_forbidden = re.compile(
            r'createElement\(\s*["\']script["\']\s*\)|meta\[name=["\']csp-nonce["\']\]'
        )
        for filename in ("player.js", "comments.js", "themes.js"):
            src = (MODERN_JS / filename).read_text(encoding="utf-8")
            self.assertIsNone(
                duplicate_script_loader_forbidden.search(src),
                f"Unexpected duplicate dynamic script loader logic found in {filename}",
            )

    def test_shared_helpers_formatting_monogram_and_clipboard(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        script = f"""
const fs = require("fs");
const vm = require("vm");

function assertEq(actual, expected, label) {{
  if (actual !== expected) {{
    throw new Error(label + ": expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }}
}}

let execResult = true;
let execThrows = false;
let clipboardRejects = false;
const clipboardWrites = [];
const appended = [];
const removed = [];

const fakeBody = {{
  appendChild(el) {{
    el.parentNode = fakeBody;
    appended.push(el);
    return el;
  }},
  removeChild(el) {{
    el.parentNode = null;
    removed.push(el);
    return el;
  }},
}};

const ctx = {{
  console,
  Promise,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  Intl,
  setTimeout,
  clearTimeout,
  navigator: {{
    clipboard: {{
      writeText(text) {{
        if (clipboardRejects) return Promise.reject(new Error("denied"));
        clipboardWrites.push(text);
        return Promise.resolve();
      }},
    }},
  }},
  document: {{
    body: fakeBody,
    createElement(tag) {{
      return {{
        tagName: tag.toUpperCase(),
        value: "",
        style: {{}},
        attrs: {{}},
        parentNode: null,
        setAttribute(k, v) {{ this.attrs[k] = v; }},
        focus() {{ this.focused = true; }},
        select() {{ this.selected = true; }},
      }};
    }},
    execCommand(cmd) {{
      if (execThrows) throw new Error("execCommand blocked");
      return cmd === "copy" && execResult;
    }},
  }},
  window: {{
    isSecureContext: true,
    I18N: {{ locale: "en", msgs: {{}} }},
  }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"), ctx);
const H = ctx.window.helpers;

assertEq(H.formatDuration(0), "0:00", "default 0");
assertEq(H.formatDuration(65), "1:05", "default 65");
assertEq(H.formatDuration(3661), "1:01:01", "default 3661");
assertEq(H.formatDuration(-5), "0:00", "default negative");
assertEq(H.formatDuration(NaN), "0:00", "default NaN");
assertEq(H.formatDuration(null), "0:00", "default null");
assertEq(H.formatDuration(true), "0:00", "default boolean");

const shareOpts = {{ padHours: true, padMinutes: true, invalidFallback: "00:00" }};
assertEq(H.formatDuration(0, shareOpts), "00:00", "share 0");
assertEq(H.formatDuration(134.9, shareOpts), "02:14", "share 134.9");
assertEq(H.formatDuration(3723, shareOpts), "01:02:03", "share 3723");
assertEq(H.formatDuration(-1, shareOpts), "00:00", "share negative");

const subOpts = {{ padMinutes: true, invalidFallback: "", allowZero: false }};
assertEq(H.formatDuration("04:12", subOpts), "04:12", "sub colon passthrough");
assertEq(H.formatDuration(0, subOpts), "", "sub zero");
assertEq(H.formatDuration("", subOpts), "", "sub empty");
assertEq(H.formatDuration(null, subOpts), "", "sub null");
assertEq(H.formatDuration(134, subOpts), "02:14", "sub 134");
assertEq(H.formatDuration(3723, subOpts), "1:02:03", "sub 3723");

const now = 1_750_000_000_000;
assertEq(H.formatRelativeTime(now - 30_000, {{ now }}), "Just now", "rel just now ms");
assertEq(H.formatRelativeTime(Math.floor((now - 120_000) / 1000), {{ now }}), "2 min ago", "rel min sec");
assertEq(H.formatRelativeTime(now - 3 * 3600_000, {{ now }}), "3 hr ago", "rel hr ms");
assertEq(H.formatRelativeTime(now - 24 * 3600_000, {{ now }}), "Yesterday", "rel yesterday");
assertEq(H.formatRelativeTime(now - 5 * 86400_000, {{ now }}), "5 days ago", "rel days");
const isoOlder = new Date(now - 45 * 86400_000).toISOString();
assertEq(
  H.formatRelativeTime(isoOlder, {{ now }}),
  new Date(isoOlder).toLocaleDateString(),
  "rel iso locale fallback"
);
assertEq(H.formatRelativeTime(0, {{ now }}), "", "rel 0");
assertEq(H.formatRelativeTime("", {{ now }}), "", "rel empty");

assertEq(H.getInitial("deco*27"), "D", "initial ascii");
assertEq(H.getInitial("  初音未来"), "初", "initial cjk trimmed");
assertEq(H.getInitial("🎵Miku"), "🎵", "initial emoji surrogate pair");
assertEq(H.getInitial("   "), "?", "initial blank");
assertEq(H.getInitial(null), "?", "initial null");

(async () => {{
  const ok1 = await H.copyToClipboard("https://miku.example/video/BV1xx411c7mD");
  assertEq(ok1, true, "clipboard api ok");
  assertEq(clipboardWrites.length, 1, "clipboard api wrote once");

  clipboardRejects = true;
  const ok2 = await H.copyToClipboard("fallback-text");
  assertEq(ok2, true, "clipboard fallback ok");
  assertEq(appended.length, 1, "fallback appended textarea");
  assertEq(removed.length, 1, "fallback removed textarea");
  assertEq(appended[0].attrs.readonly, "", "fallback readonly");

  ctx.window.isSecureContext = false;
  execThrows = true;
  const ok3 = await H.copyToClipboard("fail-text");
  assertEq(ok3, false, "fallback exception returns false");
  assertEq(appended.length, 2, "second fallback appended textarea");
  assertEq(removed.length, 2, "second fallback still removed textarea");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_show_snackbar_single_instance_action_expire_and_error_tone(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

function createDomEnv() {{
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
  return {{ document: doc, window: win }};
}}

function assertEq(actual, expected, label) {{
  if (actual !== expected) {{
    throw new Error(label + ": expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }}
}}

const dom = createDomEnv();
const timers = [];
let nextTimerId = 1;
const fakeSetTimeout = (fn, ms) => {{
  const id = nextTimerId++;
  timers.push({{ id, fn, ms, cleared: false }});
  return id;
}};
const fakeClearTimeout = (id) => {{
  const t = timers.find((x) => x.id === id);
  if (t) t.cleared = true;
}};

const ctx = {{
  console,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  Intl,
  Event: globalThis.Event,
  setTimeout: fakeSetTimeout,
  clearTimeout: fakeClearTimeout,
  document: dom.document,
  window: dom.window,
}};
ctx.window.I18N = {{ locale: "en", msgs: {{}} }};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"), ctx);
const H = ctx.window.helpers;

const announced = [];
H.announce = (msg, level) => announced.push({{ msg, level }});

let actionCalls = 0;
let expireCalls = 0;
const first = H.showSnackbar("Cleared 3 videos from queue", {{
  duration: 6000,
  actionLabel: "Undo",
  onAction: () => {{ actionCalls += 1; }},
  onExpire: () => {{ expireCalls += 1; }},
}});

const el = dom.document.getElementById("m3-snackbar");
if (!el || first.element !== el) throw new Error("Expected #m3-snackbar element");
assertEq(el.classList.contains("z-[110]"), true, "snackbar z-index above modals");
assertEq(el.getAttribute("role"), "status", "default role");
assertEq(el.getAttribute("data-tone"), "default", "default tone");
assertEq(el.querySelector("[data-snackbar-message]").textContent, "Cleared 3 videos from queue", "first message");
assertEq(el.querySelector("[data-snackbar-action]").textContent, "Undo", "action label");
assertEq(announced.length, 1, "first announce");
assertEq(announced[0].level, "polite", "default politeness");
assertEq(timers[0].ms, 6000, "custom duration");

el.querySelector("[data-snackbar-action]").dispatchEvent(new globalThis.Event("click"));
assertEq(actionCalls, 1, "onAction invoked");
assertEq(expireCalls, 0, "onExpire skipped on action");
assertEq(el.classList.contains("hidden"), true, "hidden after action");
assertEq(timers[0].cleared, true, "timer cleared on action");

let replacedExpireCalls = 0;
H.showSnackbar("First", {{ duration: 5000, onExpire: () => {{ replacedExpireCalls += 1; }} }});
H.showSnackbar("Watch queue is full (50/50)", {{ tone: "error", duration: 4000 }});
assertEq(replacedExpireCalls, 1, "previous snackbar expired when replaced");
assertEq(dom.document.body.querySelectorAll("#m3-snackbar").length, 1, "single snackbar instance");
assertEq(el.getAttribute("role"), "alert", "error role");
assertEq(el.getAttribute("data-tone"), "error", "error tone");
assertEq(announced[announced.length - 1].level, "assertive", "error politeness");

const lastTimer = timers[timers.length - 1];
assertEq(lastTimer.ms, 4000, "error duration");
lastTimer.fn();
assertEq(el.classList.contains("hidden"), true, "hidden after timeout");
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_storage_probes_writability_handles_quota_errors_and_scopes_cookies_to_root(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        script = f"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync({str(HELPERS_JS)!r}, "utf8");

function assertEq(actual, expected, label) {{
  if (actual !== expected) {{
    throw new Error(label + ": expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }}
}}

function loadHelpers(localStorageMock, cookieJar) {{
  const writtenCookies = [];
  const infoLogs = [];
  const doc = {{
    get cookie() {{
      return Object.entries(cookieJar).map(([k, v]) => k + "=" + v).join("; ");
    }},
    set cookie(str) {{
      writtenCookies.push(str);
      const parts = str.split(";").map((s) => s.trim());
      const [name, ...rest] = parts[0].split("=");
      const val = rest.join("=");
      if (parts.some((p) => p.toLowerCase() === "max-age=0")) {{
        delete cookieJar[name];
      }} else {{
        cookieJar[name] = val;
      }}
    }},
  }};
  const ctx = {{
    window: {{}},
    document: doc,
    location: {{ protocol: "https:" }},
    localStorage: localStorageMock,
    console: {{ info: (...a) => infoLogs.push(a), warn: () => {{}}, error: () => {{}} }},
    setTimeout,
    clearTimeout,
  }};
  ctx.globalThis = ctx;
  vm.runInNewContext(code, ctx);
  return {{ H: ctx.window.helpers, writtenCookies, infoLogs }};
}}

// 0. Passive load performs zero localStorage/cookie writes and zero console.info logs
const passiveJar = {{}};
const passiveCalls = {{ get: 0, set: 0, remove: 0 }};
const passiveStorage = {{
  getItem() {{ passiveCalls.get += 1; return null; }},
  setItem() {{ passiveCalls.set += 1; }},
  removeItem() {{ passiveCalls.remove += 1; }},
}};
const {{ writtenCookies: passiveCookies, infoLogs: passiveLogs }} = loadHelpers(passiveStorage, passiveJar);
assertEq(passiveCalls.get, 0, "passive load does not call localStorage.getItem");
assertEq(passiveCalls.set, 0, "passive load does not call localStorage.setItem");
assertEq(passiveCalls.remove, 0, "passive load does not call localStorage.removeItem");
assertEq(passiveCookies.length, 0, "passive load writes zero cookies");
assertEq(passiveLogs.length, 0, "passive load emits zero console.info logs");

// 1. SecurityError / QuotaExceededError falls back on demand to root-scoped cookieStorage without throwing
const jar1 = {{}};
const throwingStorage = {{
  setItem() {{ throw new Error("QuotaExceededError"); }},
  getItem() {{ throw new Error("SecurityError"); }},
  removeItem() {{ throw new Error("SecurityError"); }},
}};
const {{ H: H1, writtenCookies: cookies1, infoLogs: logs1 }} = loadHelpers(throwingStorage, jar1);
assertEq(cookies1.length, 0, "load with throwing localStorage writes zero cookies");
assertEq(logs1.length, 0, "load with throwing localStorage logs zero console.info messages");
H1.storage.set("pref", {{ quality: 1080 }});
assertEq(cookies1.length, 1, "cookie set recorded");
assertEq(cookies1[0].includes("path=/"), true, "cookie set scoped to path=/");
assertEq(cookies1[0].includes("SameSite=Lax"), true, "cookie set has SameSite=Lax");
assertEq(cookies1[0].includes("Secure"), true, "cookie set has Secure on https");
assertEq(H1.storage.get("pref").quality, 1080, "cookie get returns parsed object");
H1.storage.remove("pref");
assertEq(cookies1[1].includes("Max-Age=0"), true, "cookie remove uses Max-Age=0");
assertEq(cookies1[1].includes("path=/"), true, "cookie remove scoped to path=/");
assertEq(H1.storage.get("pref"), undefined, "cookie removed");

// 2. Runtime QuotaExceededError during set falls back to cookieStorage and get reads it back
const jar2 = {{}};
const store2 = new Map();
let failNextSet = false;
const quotaStorage = {{
  getItem(k) {{ return store2.has(k) ? store2.get(k) : null; }},
  setItem(k, v) {{
    if (failNextSet) throw new Error("QuotaExceededError");
    store2.set(k, String(v));
  }},
  removeItem(k) {{ store2.delete(k); }},
}};
const {{ H: H2, writtenCookies: cookies2 }} = loadHelpers(quotaStorage, jar2);
failNextSet = true;
H2.storage.set("theme", "dark");
assertEq(cookies2.length, 1, "quota fallback wrote cookie");
assertEq(cookies2[0].includes("path=/"), true, "quota fallback cookie scoped to path=/");
assertEq(H2.storage.get("theme"), "dark", "get reads cookie fallback when localStorage lacks key");
H2.storage.remove("theme");
assertEq(H2.storage.get("theme"), undefined, "remove clears both localStorage and cookie");

// 3. Malformed JSON in localStorage or cookieStorage is cleared safely
store2.set("corrupt_ls", "%7Bbad-json");
assertEq(H2.storage.get("corrupt_ls"), undefined, "malformed localStorage JSON returns undefined");
assertEq(store2.has("corrupt_ls"), false, "malformed localStorage entry removed");
jar1.corrupt_cookie = "%7Bbad-json";
assertEq(H1.storage.get("corrupt_cookie"), undefined, "malformed cookie JSON returns undefined");
assertEq("corrupt_cookie" in jar1, false, "malformed cookie entry removed");
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_watch_url_paginator_and_blob_download_helpers(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

function assertEq(actual, expected, label) {{
  if (actual !== expected) {{
    throw new Error(label + ": expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }}
}}

const doc = new globalThis.EventTarget();
doc.body = new MockEl("body");
doc.createElement = (tag) => createMockElement(tag);
doc.createDocumentFragment = () => createMockFragment();

const revoked = [];
const observers = [];
const timers = [];
const ctx = {{
  console,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  URLSearchParams,
  encodeURIComponent,
  Event: globalThis.Event,
  Blob: class MockBlob {{
    constructor(parts, opts) {{
      this.parts = parts;
      this.type = opts && opts.type;
    }}
  }},
  URL: {{
    createObjectURL: () => "blob:test-url",
    revokeObjectURL: (u) => revoked.push(u),
  }},
  IntersectionObserver: class MockIO {{
    constructor(cb, opts) {{
      this.cb = cb;
      this.opts = opts;
      this.observed = [];
      this.disconnected = false;
      observers.push(this);
    }}
    observe(el) {{ this.observed.push(el); }}
    disconnect() {{ this.disconnected = true; }}
    trigger(isIntersecting) {{ this.cb([{{ isIntersecting }}]); }}
  }},
  setTimeout: (fn, ms) => {{ timers.push({{ fn, ms }}); return timers.length; }},
  clearTimeout: () => {{}},
  document: doc,
  window: new globalThis.EventTarget(),
}};
ctx.globalThis = ctx;
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"), ctx);
const H = ctx.window.helpers;

assertEq(H.normalizeMediaId("bv1xx411c7mD"), "BV1xx411c7mD", "normalize BV prefix");
assertEq(H.normalizeMediaId("AV170001"), "av170001", "normalize av prefix");
assertEq(H.normalizeMediaId("EP12345"), "ep12345", "normalize ep prefix");
assertEq(H.normalizeMediaId("SS67890"), "ss67890", "normalize ss prefix");
assertEq(H.normalizeMediaId("../evil"), "", "reject invalid id");
assertEq(H.normalizeMediaId("av" + "1".repeat(21)), "", "reject overlong av id");

assertEq(H.buildWatchUrl("BV1xx411c7mD"), "/video/BV1xx411c7mD", "plain bvid");
assertEq(H.buildWatchUrl("BV1xx411c7mD", {{ idx: 2, isAudio: true, ato: true }}), "/video/BV1xx411c7mD:2?listen=1&ato=1", "bvid with idx+audio+ato");
assertEq(H.buildWatchUrl("ep12345", {{ isAudio: true, ato: true }}), "/bangumi/play/ep12345?listen=1&ato=1", "ep with audio+ato");
assertEq(H.buildWatchUrl("SS67890", {{ ato: true }}), "/bangumi/play/ss67890", "ss omits ato");
assertEq(H.buildWatchUrl("../bad"), "", "invalid watch url returns empty");

let clickedDownload = null;
const origCreate = doc.createElement;
doc.createElement = (tag) => {{
  const el = origCreate(tag);
  if (tag === "a") {{
    el.click = () => {{ clickedDownload = {{ href: el.href, download: el.download }}; }};
  }}
  return el;
}};
H.triggerBlobDownload("export.json", '{{"ok":true}}', "application/json");
assertEq(clickedDownload.href, "blob:test-url", "blob download href");
assertEq(clickedDownload.download, "export.json", "blob download filename");
timers[timers.length - 1].fn();
assertEq(revoked[0], "blob:test-url", "blob URL revoked");

const grid = new MockEl("div");
const pagination = new MockEl("div");
const sentinel = new MockEl("div");
const loadMoreBtn = new MockEl("button");
const paginator = H.createScrollPaginator({{
  grid,
  paginationContainer: pagination,
  scrollSentinel: sentinel,
  loadMoreBtn,
  renderItem: (item) => {{
    const card = new MockEl("div");
    card.textContent = item;
    return card;
  }},
  pageSize: 2,
}});
paginator.reset(["a", "b", "c", "d", "e"]);
assertEq(grid.children.length, 2, "initial page renders 2 items");
assertEq(pagination.classList.contains("hidden"), false, "pagination visible");
assertEq(loadMoreBtn.hidden, false, "loadMore visible");
observers[0].trigger(true);
assertEq(grid.children.length, 4, "observer appends page 2");
loadMoreBtn.click();
assertEq(grid.children.length, 5, "button click appends final item");
assertEq(pagination.classList.contains("hidden"), true, "pagination hidden at end");
assertEq(loadMoreBtn.hidden, true, "loadMore hidden at end");
assertEq(observers[0].disconnected, true, "observer disconnected at end");

// Keyed update() skips DOM mutations when visible keys are unchanged and reuses nodes on diff
const keyedGrid = new MockEl("div");
let renderCalls = 0;
const keyedPaginator = H.createScrollPaginator({{
  grid: keyedGrid,
  renderItem: (item) => {{
    renderCalls += 1;
    const card = new MockEl("article");
    card.dataset.key = item.id;
    return card;
  }},
  getKey: (item) => item.id,
  pageSize: 3,
}});

keyedPaginator.update([{{ id: "a" }}, {{ id: "b" }}, {{ id: "c" }}, {{ id: "d" }}]);
assertEq(renderCalls, 3, "initial keyed update renders first page");
const nodeA = keyedGrid.children[0];
const nodeB = keyedGrid.children[1];
const nodeC = keyedGrid.children[2];

// Unchanged visible slice [a, b, c] with tail change [e] -> 0 renders, 0 clears
keyedPaginator.update([{{ id: "a" }}, {{ id: "b" }}, {{ id: "c" }}, {{ id: "e" }}]);
assertEq(renderCalls, 3, "unchanged visible keys skip renderItem");
assertEq(keyedGrid._innerHtmlClears, 0, "unchanged visible keys never clear innerHTML");
assertEq(keyedGrid.children[0], nodeA, "node A preserved");
assertEq(keyedGrid.children[1], nodeB, "node B preserved");
assertEq(keyedGrid.children[2], nodeC, "node C preserved");

// Insert new item x at front -> evicts c, reuses a and b
keyedPaginator.update([{{ id: "x" }}, {{ id: "a" }}, {{ id: "b" }}, {{ id: "c" }}]);
assertEq(renderCalls, 4, "only new item x rendered");
assertEq(keyedGrid._innerHtmlClears, 0, "keyed diff avoids innerHTML clear");
assertEq(keyedGrid.children.map((n) => n.dataset.key).join(","), "x,a,b", "reconciled order");
assertEq(keyedGrid.children[1], nodeA, "node A reused after prepend");
assertEq(keyedGrid.children[2], nodeB, "node B reused after prepend");
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_shared_script_loader_helpers(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(dom_mock)!r});

const head = new MockEl("head");
let assetMeta = null;
let nonceMeta = null;
let scriptTag = null;

const doc = Object.assign(new globalThis.EventTarget(), {{
  head,
  documentElement: head,
  createElement: (tag) => new MockEl(tag),
  querySelector: (sel) => {{
    if (sel === 'meta[name="asset-version"]') return assetMeta;
    if (sel === 'meta[name="csp-nonce"]') return nonceMeta;
    if (sel.includes('script[src*="themes.js"]')) return scriptTag;
    return null;
  }},
}});

const win = Object.assign(new globalThis.EventTarget(), {{}});
const ctx = vm.createContext({{
  console,
  Promise,
  Map,
  Set,
  Error,
  encodeURIComponent,
  decodeURIComponent,
  setTimeout,
  clearTimeout,
  document: doc,
  window: win,
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"), ctx);
const H = win.helpers;

// Asset version resolution precedence: window.asset_version > meta > script ?v=
scriptTag = Object.assign(new MockEl("script"), {{ src: "/static/themes.js?v=fromScript" }});
assert.strictEqual(H.getAssetVersion(), "fromScript");
assert.strictEqual(H.versionedUrl("/static/app.js"), "/static/app.js?v=fromScript");

assetMeta = new MockEl("meta", {{ attrs: {{ name: "asset-version", content: "fromMeta" }} }});
assert.strictEqual(H.getAssetVersion(), "fromMeta");
assert.strictEqual(H.versionedUrl("/static/app.js?foo=1"), "/static/app.js?foo=1&v=fromMeta");

win.asset_version = "fromWin";
assert.strictEqual(H.getAssetVersion(), "fromWin");
nonceMeta = new MockEl("meta", {{ attrs: {{ name: "csp-nonce", content: "n-123" }} }});
assert.strictEqual(H.getCspNonce(), "n-123");

(async () => {{
  // Deduplicates in-flight promise, applies async & nonce, and cleans up on missing readiness
  let ready = false;
  const p1 = H.loadScript("demo", "/static/demo.js?v=fromWin", {{
    async: true,
    isReady: () => ready,
    getResult: () => "ok-val",
    notReadyMessage: "not ready",
  }});
  const p2 = H.loadScript("demo", "/static/demo.js?v=fromWin", {{
    async: true,
    isReady: () => ready,
    getResult: () => "ok-val",
  }});
  assert.strictEqual(p1, p2);
  assert.strictEqual(head.children.length, 1);
  const s1 = head.children[0];
  assert.strictEqual(s1.async, true);
  assert.strictEqual(s1.nonce, "n-123");

  let errMsg = "";
  p1.catch((e) => {{ errMsg = e.message; }});
  s1.onload();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(errMsg, "not ready");
  assert.strictEqual(head.children.length, 0);
  assert.strictEqual(H._scriptPromises.has("demo"), false);

  // Retry succeeds when readiness callback returns true
  const p3 = H.loadScript("demo", "/static/demo.js?v=fromWin", {{
    defer: true,
    isReady: () => ready,
    getResult: () => "ok-val",
  }});
  assert.strictEqual(head.children.length, 1);
  assert.strictEqual(head.children[0].defer, true);
  ready = true;
  head.children[0].dispatchEvent(new globalThis.Event("load"));
  const val = await p3;
  assert.strictEqual(val, "ok-val");

  // Already-ready short-circuits without injecting a new script
  const val2 = await H.loadScript("demo", "/static/demo.js?v=fromWin", {{
    isReady: () => ready,
    getResult: () => "ok-val",
  }});
  assert.strictEqual(val2, "ok-val");
  assert.strictEqual(head.children.length, 1);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_create_raf_scheduler_coalescing_sync_fallback_and_abort(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

let nextId = 1;
const pending = new Map();
const canceled = [];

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
  Intl,
  AbortController,
  requestAnimationFrame(cb) {{
    const id = nextId++;
    pending.set(id, cb);
    return id;
  }},
  cancelAnimationFrame(id) {{
    canceled.push(id);
    pending.delete(id);
  }},
  document: {{}},
  window: {{ I18N: {{ locale: "en", msgs: {{}} }} }},
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"), ctx);
const H = ctx.window.helpers;

// Coalesces multiple schedule calls into a single rAF callback
let calls = 0;
const sched = H.createRafScheduler(() => {{ calls += 1; }});
sched();
sched();
sched();
assert.strictEqual(pending.size, 1);
assert.strictEqual(calls, 0);
const [[firstId, firstCb]] = Array.from(pending.entries());
pending.delete(firstId);
firstCb();
assert.strictEqual(calls, 1);

// Explicit cancel() cancels pending frame
sched();
assert.strictEqual(pending.size, 1);
sched.cancel();
assert.strictEqual(pending.size, 0);
assert.strictEqual(canceled.length, 1);

// AbortSignal cancels pending frame and prevents future scheduling
const ac = new AbortController();
let abortCalls = 0;
const abortSched = H.createRafScheduler(() => {{ abortCalls += 1; }}, {{ signal: ac.signal }});
abortSched();
assert.strictEqual(pending.size, 1);
ac.abort();
assert.strictEqual(pending.size, 0);
abortSched();
assert.strictEqual(pending.size, 0);
assert.strictEqual(abortCalls, 0);

// Synchronous rAF stub does not leave a stale pending id
ctx.requestAnimationFrame = (cb) => {{
  cb();
  return 999;
}};
let syncCalls = 0;
const syncSched = H.createRafScheduler(() => {{ syncCalls += 1; }});
syncSched();
syncSched();
assert.strictEqual(syncCalls, 2);

// Missing rAF falls back to synchronous invocation
ctx.requestAnimationFrame = undefined;
let fallbackCalls = 0;
const fallbackSched = H.createRafScheduler(() => {{ fallbackCalls += 1; }});
fallbackSched();
fallbackSched();
assert.strictEqual(fallbackCalls, 2);

// sanitizeText strips control characters, trims, and truncates to maxLen (default 120)
assert.strictEqual(H.sanitizeText(null), "");
assert.strictEqual(H.sanitizeText(undefined), "");
assert.strictEqual(H.sanitizeText("  hi\\u0000\\u0007\\nworld  "), "hiworld");
assert.strictEqual(H.sanitizeText("a".repeat(150)).length, 120);
assert.strictEqual(H.sanitizeText("abcdef", 4), "abcd");
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_load_script_registers_promise_before_append_and_evicts_on_sync_failures(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(dom_mock)!r});

let appendMode = "sync_error";
const head = new MockEl("head");
const origAppend = head.appendChild.bind(head);
head.appendChild = (el) => {{
  origAppend(el);
  if (appendMode === "sync_error") {{
    el.onerror(new Error("sync load error"));
  }} else if (appendMode === "sync_throw") {{
    throw new Error("appendChild threw");
  }}
  return el;
}};

const doc = Object.assign(new globalThis.EventTarget(), {{
  head,
  body: null,
  documentElement: head,
  createElement: (tag) => new MockEl(tag),
  querySelector: () => null,
}});

const win = Object.assign(new globalThis.EventTarget(), {{}});
const ctx = vm.createContext({{
  console,
  Promise,
  Map,
  Set,
  Error,
  encodeURIComponent,
  decodeURIComponent,
  setTimeout,
  clearTimeout,
  document: doc,
  window: win,
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"), ctx);
const H = win.helpers;

(async () => {{
  // 1. Synchronous onerror during appendChild rejects and does NOT leave a poisoned cache entry
  appendMode = "sync_error";
  let err1 = null;
  try {{
    await H.loadScript("syncErrKey", "/static/fail.js");
  }} catch (e) {{
    err1 = e;
  }}
  assert.ok(err1, "expected rejection on sync onerror");
  assert.strictEqual(H._scriptPromises.has("syncErrKey"), false, "cache entry must be evicted after sync onerror");

  // 2. Synchronous throw from appendChild rejects and evicts cache entry
  appendMode = "sync_throw";
  let err2 = null;
  try {{
    await H.loadScript("syncThrowKey", "/static/throw.js");
  }} catch (e) {{
    err2 = e;
  }}
  assert.ok(err2, "expected rejection on appendChild throw");
  assert.strictEqual(H._scriptPromises.has("syncThrowKey"), false, "cache entry must be evicted after appendChild throw");

  // 3. Subsequent retry succeeds cleanly
  appendMode = "normal";
  const pOk = H.loadScript("syncErrKey", "/static/ok.js");
  assert.strictEqual(H._scriptPromises.get("syncErrKey"), pOk);
  head.children[head.children.length - 1].onload();
  await pOk;

  // 4. Missing DOM container rejects cleanly without caching
  doc.head = null;
  doc.body = null;
  doc.documentElement = null;
  let err3 = null;
  try {{
    await H.loadScript("noTargetKey", "/static/missing.js");
  }} catch (e) {{
    err3 = e;
  }}
  assert.ok(err3, "expected rejection when DOM container is missing");
  assert.strictEqual(H._scriptPromises.has("noTargetKey"), false, "missing container should not cache promise");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
