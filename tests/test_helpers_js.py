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
            self.skipTest("Node.js not available")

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
    console: {{ info: () => {{}}, warn: () => {{}}, error: () => {{}} }},
    setTimeout,
    clearTimeout,
  }};
  ctx.globalThis = ctx;
  vm.runInNewContext(code, ctx);
  return {{ H: ctx.window.helpers, writtenCookies }};
}}

// 1. Probe failure falls back to root-scoped cookieStorage without throwing
const jar1 = {{}};
const throwingStorage = {{
  setItem() {{ throw new Error("QuotaExceededError"); }},
  getItem() {{ throw new Error("SecurityError"); }},
  removeItem() {{ throw new Error("SecurityError"); }},
}};
const {{ H: H1, writtenCookies: cookies1 }} = loadHelpers(throwingStorage, jar1);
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
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
