# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Client-side theme toggle regressions.

Run with PYTHONPATH=python .venv/bin/python -m unittest discover -s tests.

The theme toggle is fully client-side: localStorage is the single source of
truth, a synchronous <head> script applies `.dark` before first paint, and the
server no longer reads a `dark-theme` cookie nor exposes POST /toggle_theme.
"""

import re
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
BASE_HTML = ROOT / "templates" / "themes" / "modern" / "base.html"
THEMES_JS = ROOT / "static" / "themes" / "modern" / "js" / "themes.js"


class ThemeTemplateTests(unittest.TestCase):
    def test_no_server_theme_conditionals(self):
        src = BASE_HTML.read_text()
        # No Jinja-driven theming or server cookie references remain. (The
        # localStorage key "dark_mode" inside the JS pre-paint script is
        # client-side state and is covered by test_prepaint_script_present.)
        self.assertNotIn("dark_mode_pref", src)
        self.assertNotIn("dark-theme", src)
        self.assertNotIn("/toggle_theme", src)
        self.assertNotIn("if dark_mode", src)
        self.assertNotIn("dark_mode else", src)

    def test_html_tag_has_no_theme_class(self):
        src = BASE_HTML.read_text()
        self.assertRegex(src, r"<html[^>]*lang=\"\{\{ locale \}\}\"[^>]*>")

    def test_prepaint_script_present_and_nonces(self):
        src = BASE_HTML.read_text()
        m = re.search(r'<script nonce="\{\{ csp_nonce \}\}">(try\{var __m.*?)</script>', src)
        self.assertIsNotNone(m, "missing synchronous pre-paint theme script with CSP nonce")
        inline = m.group(1)
        # Reads the same helpers.storage encoding (encodeURIComponent(JSON.stringify)).
        self.assertIn('localStorage.getItem("dark_mode")', inline)
        self.assertIn("decodeURIComponent", inline)
        self.assertIn("prefers-color-scheme", inline)
        self.assertIn('classList.add("dark")', inline)
        # Must run before the stylesheet to avoid a flash of the wrong theme.
        self.assertLess(src.index(inline), src.index("main.css"))

    def test_asset_version_meta_tag_present(self):
        src = BASE_HTML.read_text()
        self.assertIn('<meta name="asset-version" content="{{ asset_version }}" />', src)

    def test_prepaint_script_is_valid_js(self):
        import subprocess
        import tempfile

        src = BASE_HTML.read_text()
        inline = re.search(r'<script nonce="\{\{ csp_nonce \}\}">(try\{var __m.*?)</script>', src).group(1)
        # Jinja expressions (e.g. `{{ x | tojson }}`) render to JS literals.
        inline = re.sub(r"\{\{.*?\}\}", '""', inline)
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=True) as f:
                f.write(inline)
                f.flush()
                proc = subprocess.run(
                    ["node", "--check", f.name],
                    capture_output=True,
                    timeout=30,
                )
        except FileNotFoundError:
            self.skipTest("node not available")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())


class ThemesJsTests(unittest.TestCase):
    def test_no_server_ping_or_pref_span(self):
        src = THEMES_JS.read_text()
        self.assertNotIn("/toggle_theme", src)
        self.assertNotIn("dark_mode_pref", src)
        head = src[src.index("function handleThemeToggle") : src.index("Mobile search toggle")]
        self.assertNotIn("csrf", head.lower())

    def test_toggle_is_localstorage_only(self):
        src = THEMES_JS.read_text()
        m = re.search(r"function handleThemeToggle\(e\) \{(.*?)\n\}", src, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("helpers.storage.get(STORAGE_KEY_THEME)", body)
        self.assertIn("helpers.storage.set(STORAGE_KEY_THEME, newTheme)", body)
        self.assertIn("setTheme(newTheme)", body)
        self.assertNotIn("xhr", body)
        self.assertNotIn("fetch", body)

    def test_init_prefers_localstorage(self):
        src = THEMES_JS.read_text()
        m = re.search(r"function initPreferences\(\) \{(.*?)\n  function initOpenccConvert", src, re.S)
        self.assertIsNotNone(m)
        self.assertIn("helpers.storage.get(STORAGE_KEY_THEME)", m.group(1))
        self.assertIn("setTheme(storedTheme)", m.group(1))

    def test_ensure_opencc_includes_asset_version(self):
        from node_test_helpers import assert_node_script

        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(dom_mock)!r});

const head = new MockEl("head");
const nonceMeta = new MockEl("meta", {{ attrs: {{ name: "csp-nonce", content: "opencc-nonce" }} }});
const existingThemeScript = new MockEl("script");
existingThemeScript.src = "/static/themes/modern/dist/js/themes.min.js?v=ver99";

const doc = Object.assign(new globalThis.EventTarget(), {{
  readyState: "complete",
  head,
  documentElement: Object.assign(new MockEl("html"), {{ lang: "en" }}),
  body: new MockEl("body"),
  cookie: "",
  createElement: (tag) => new MockEl(tag),
  getElementById: () => null,
  querySelector: (sel) => {{
    if (sel === 'meta[name="csp-nonce"]') return nonceMeta;
    if (sel.includes('script[src*="themes.js"]')) return existingThemeScript;
    return null;
  }},
  querySelectorAll: () => [],
}});

const win = Object.assign(new globalThis.EventTarget(), {{
  location: {{ protocol: "https:", hostname: "miku.example", pathname: "/" }},
  matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
}});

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
  location: win.location,
  addEventListener: win.addEventListener.bind(win),
  removeEventListener: win.removeEventListener.bind(win),
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
ctx.helpers = win.helpers;
ctx.I18n = win.I18n;
vm.runInContext(fs.readFileSync({str(THEMES_JS)!r}, "utf8"), ctx);

(async () => {{
  // Concurrent calls deduplicate and include ?v= + CSP nonce + defer
  const p1 = ctx.ensureOpenCC();
  const p2 = ctx.ensureOpenCC();
  assert.strictEqual(p1, p2, "Concurrent ensureOpenCC calls must deduplicate");
  assert.strictEqual(head.children.length, 1);
  const s1 = head.children[0];
  assert.strictEqual(s1.src, "/static/opencc-js/opencc.js?v=ver99");
  assert.strictEqual(s1.nonce, "opencc-nonce");
  assert.strictEqual(s1.defer, true);

  // Error clears cached promise and removes failed script element so retry works
  let rejected = false;
  p1.catch(() => {{ rejected = true; }});
  s1.onerror(new Error("network fail"));
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(rejected, true, "ensureOpenCC must reject on error");
  assert.strictEqual(head.children.length, 0, "Failed OpenCC script must be removed");

  const p3 = ctx.ensureOpenCC();
  assert.strictEqual(head.children.length, 1, "Retry must inject a new script");
  const s2 = head.children[0];
  assert.notStrictEqual(s2, s1);
  win.OpenCC = {{ Converter: () => (s) => s }};
  s2.onload();
  const res = await p3;
  assert.strictEqual(res, win.OpenCC);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_cookie_pref_toggles_persist_without_localstorage(self):
        from node_test_helpers import assert_node_script

        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

let cookieJar = new Map();
function makeEnv() {{
  const doc = new EventTarget();
  doc.readyState = "complete";
  doc.documentElement = {{
    lang: "en",
    classList: {{
      _s: new Set(),
      add(c) {{ this._s.add(c); }},
      remove(c) {{ this._s.delete(c); }},
      contains(c) {{ return this._s.has(c); }},
    }},
  }};
  Object.defineProperty(doc, "cookie", {{
    get() {{
      return Array.from(cookieJar.entries()).map(([k, v]) => k + "=" + v).join("; ");
    }},
    set(val) {{
      const pair = String(val).split(";")[0];
      const idx = pair.indexOf("=");
      if (idx > 0) {{
        const k = pair.slice(0, idx).trim();
        const v = pair.slice(idx + 1).trim();
        if (/max-age=0/i.test(String(val))) cookieJar.delete(k);
        else cookieJar.set(k, v);
      }}
    }},
  }});
  const btn = new EventTarget();
  btn.attrs = new Map();
  btn.setAttribute = (k, v) => btn.attrs.set(k, String(v));
  btn.getAttribute = (k) => btn.attrs.get(k) ?? null;
  btn.classList = {{ toggle() {{}}, add() {{}}, remove() {{}} }};
  btn.querySelector = () => null;
  doc.getElementById = (id) => (id === "toggle_lock_video" ? btn : null);
  doc.querySelector = () => null;
  doc.querySelectorAll = () => [];

  const throwingStorage = new Proxy({{}}, {{
    get() {{ throw new Error("localStorage disabled"); }},
  }});
  const win = new EventTarget();
  win.location = {{ protocol: "http:" }};
  win.matchMedia = () => ({{ matches: false, addEventListener() {{}} }});
  win.localStorage = throwingStorage;
  globalThis.window = win;
  globalThis.document = doc;
  globalThis.location = win.location;
  globalThis.localStorage = throwingStorage;
  globalThis.addEventListener = win.addEventListener.bind(win);
  globalThis.Node = {{ TEXT_NODE: 3, ELEMENT_NODE: 1 }};

  eval(fs.readFileSync({str(helpers_js)!r}, "utf8"));
  globalThis.helpers = win.helpers;
  globalThis.I18n = win.I18n;
  eval(fs.readFileSync({str(THEMES_JS)!r}, "utf8"));
  doc.dispatchEvent(new Event("DOMContentLoaded"));
  return btn;
}}

const btn1 = makeEnv();
if (btn1.getAttribute("aria-checked") !== "false") {{
  throw new Error("Expected initial lock_video aria-checked=false, got " + btn1.getAttribute("aria-checked"));
}}
btn1.dispatchEvent(new Event("click"));
if (btn1.getAttribute("aria-checked") !== "true") {{
  throw new Error("Expected toggled lock_video aria-checked=true");
}}

// Simulate full page reload with same cookie jar and no localStorage
const btn2 = makeEnv();
if (btn2.getAttribute("aria-checked") !== "true") {{
  throw new Error("Expected lock_video to remain true after reload without localStorage, got " + btn2.getAttribute("aria-checked"));
}}

// Toggle back to false and verify persistence across reload
btn2.dispatchEvent(new Event("click"));
const btn3 = makeEnv();
if (btn3.getAttribute("aria-checked") !== "false") {{
  throw new Error("Expected lock_video to remain false after reload without localStorage, got " + btn3.getAttribute("aria-checked"));
}}
"""
        assert_node_script(self, script)


class ThemeServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_toggle_theme_route(self):
        import miku.app as app_module  # noqa: F401  (registers routes)
        import miku.state as shared

        rules = [str(r) for r in shared.app.url_map.iter_rules()]
        self.assertNotIn("/toggle_theme", rules)
        self.assertNotIn("toggle_theme_api", shared.app.view_functions)

    async def test_render_ignores_dark_theme_cookie(self):
        import miku.state as shared

        contexts = []
        for cookie in (None, "dark-theme=1", "dark-theme=0"):
            headers = {"Cookie": cookie} if cookie else {}
            async with shared.app.test_request_context("/", headers=headers):
                with patch.object(shared, "render_template", AsyncMock(return_value="ok")) as render:
                    await shared.render_template_with_theme("home.html", videos=[])
                    contexts.append((render.await_args.args, dict(render.await_args.kwargs)))
        for args, kwargs in contexts:
            self.assertEqual(args[0], "themes/modern/home.html")
            self.assertNotIn("dark_mode", kwargs)
        # Cookie value must not change the rendered output at all (lambdas
        # are recreated per call, so compare only non-callable context).
        plain = [{k: v for k, v in kwargs.items() if not callable(v)} for _, kwargs in contexts]
        self.assertEqual(plain[0], plain[1])
        self.assertEqual(plain[1], plain[2])

    async def test_detect_theme_invalid_or_stale_fallback(self):
        import miku.state as shared

        for bad_theme in ("light", "dark", "nonexistent", "../etc"):
            async with shared.app.test_request_context(f"/?theme={bad_theme}"):
                self.assertEqual(shared.detect_theme(), "modern")

            headers = {"Cookie": f"theme={bad_theme}"}
            async with shared.app.test_request_context("/", headers=headers):
                self.assertEqual(shared.detect_theme(), "modern")


if __name__ == "__main__":
    unittest.main()
