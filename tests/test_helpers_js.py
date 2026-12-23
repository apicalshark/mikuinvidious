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
