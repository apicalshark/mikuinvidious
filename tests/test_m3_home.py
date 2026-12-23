# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import assert_node_script

ROOT = Path(__file__).resolve().parent.parent
HOME_HTML = ROOT / "templates" / "themes" / "modern" / "home.html"
BASE_HTML = ROOT / "templates" / "themes" / "modern" / "base.html"
THEMES_JS = ROOT / "static" / "themes" / "modern" / "js" / "themes.js"


class TestM3Home(unittest.TestCase):
    def test_home_page_renders_m3_cards(self):
        html = HOME_HTML.read_text(encoding="utf-8")
        self.assertIn("bg-surface-container-low", html)
        self.assertIn("m3_card", html)

    def test_home_page_renders_compact_dismissible_tip_bar(self):
        html = HOME_HTML.read_text(encoding="utf-8")
        self.assertIn('id="home_tip_bar"', html)
        self.assertIn('id="home_tip_dismiss"', html)
        self.assertIn('href="/convert"', html)
        self.assertIn("Hey, this is MikuInvidious!", html)
        self.assertIn("MikuInvidious is a free Bilibili frontend.", html)
        self.assertNotIn("www.bilibili.com", html)
        self.assertNotIn("space.bilibili.com", html)

        base_html = BASE_HTML.read_text(encoding="utf-8")
        self.assertIn("miku_home_tip_dismissed", base_html)
        self.assertIn("home-tip-dismissed", base_html)

    def test_home_tip_bar_dismissal_persists_in_local_storage(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const themesCode = fs.readFileSync({str(THEMES_JS)!r}, "utf8");
const match = themesCode.match(/\\(function initHomeTipBar\\(\\) \\{{[\\s\\S]*?\\}}\\)\\(\\);/);
assert.ok(match, "initHomeTipBar IIFE not found in themes.js");

function runEnv(initialStorage) {{
  const store = Object.assign({{}}, initialStorage);
  const listeners = {{}};
  const makeClassList = () => {{
    const set = new Set();
    return {{
      add: (...cls) => cls.forEach((c) => set.add(c)),
      remove: (...cls) => cls.forEach((c) => set.delete(c)),
      contains: (c) => set.has(c),
    }};
  }};
  const tipBar = {{ classList: makeClassList() }};
  const dismissBtn = {{
    listeners: {{}},
    addEventListener(ev, fn) {{ this.listeners[ev] = fn; }},
    click() {{ if (this.listeners.click) this.listeners.click(); }},
  }};
  const docEl = {{ classList: makeClassList() }};
  const sandbox = {{
    localStorage: {{
      getItem: (k) => (Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null),
      setItem: (k, v) => {{ store[k] = String(v); }},
    }},
    document: {{
      documentElement: docEl,
      getElementById: (id) => (id === "home_tip_bar" ? tipBar : id === "home_tip_dismiss" ? dismissBtn : null),
    }},
    addEventListener: (ev, fn) => {{ listeners[ev] = fn; }},
  }};
  vm.runInNewContext(match[0], sandbox);
  return {{ store, tipBar, dismissBtn, docEl, listeners }};
}}

const firstVisit = runEnv({{}});
assert.strictEqual(firstVisit.tipBar.classList.contains("hidden"), false);
assert.strictEqual(firstVisit.docEl.classList.contains("home-tip-dismissed"), false);
firstVisit.dismissBtn.click();
assert.strictEqual(firstVisit.tipBar.classList.contains("hidden"), true);
assert.strictEqual(firstVisit.docEl.classList.contains("home-tip-dismissed"), true);
assert.strictEqual(firstVisit.store.miku_home_tip_dismissed, "1");

const returningVisit = runEnv(firstVisit.store);
assert.strictEqual(returningVisit.tipBar.classList.contains("hidden"), true);
assert.strictEqual(returningVisit.docEl.classList.contains("home-tip-dismissed"), true);
"""
        assert_node_script(self, script)
