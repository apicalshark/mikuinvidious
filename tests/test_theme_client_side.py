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
PREFERENCES_JS = ROOT / "static" / "themes" / "modern" / "js" / "preferences.js"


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

    def test_prose_css_split_from_main_css(self):
        main_css = (ROOT / "static" / "themes" / "modern" / "css" / "main.css").read_text(encoding="utf-8")
        prose_css_path = ROOT / "static" / "themes" / "modern" / "css" / "prose.css"
        prose_css = prose_css_path.read_text(encoding="utf-8")
        tailwind_theme_css = (ROOT / "static" / "themes" / "modern" / "css" / "tailwind-theme.css").read_text(
            encoding="utf-8"
        )
        read_html = (ROOT / "templates" / "themes" / "modern" / "read.html").read_text(encoding="utf-8")
        bangumi_html = (ROOT / "templates" / "themes" / "modern" / "bangumi_view.html").read_text(encoding="utf-8")

        self.assertNotIn(".prose", main_css)
        self.assertIn(".prose", prose_css)
        self.assertLess(prose_css_path.stat().st_size, 45 * 1024)
        self.assertNotIn("@keyframes", prose_css)
        self.assertNotIn("@source", tailwind_theme_css)
        self.assertNotIn("@layer", tailwind_theme_css)
        self.assertIn("/static/themes/modern/css/prose.css?v={{ asset_version }}", read_html)
        self.assertNotIn("prose", bangumi_html)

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
        self.assertIn('document.documentElement.classList.contains("dark")', body)
        self.assertIn("writeThemePreference(newTheme)", body)
        self.assertIn("setTheme(newTheme)", body)
        self.assertNotIn("xhr", body)
        self.assertNotIn("fetch", body)

    def test_init_prefers_localstorage(self):
        src = THEMES_JS.read_text()
        m = re.search(r"function initPreferences\(\) \{(.*?)\n  if \(window\.helpers", src, re.S)
        self.assertIsNotNone(m)
        self.assertIn("readThemePreference()", m.group(1))
        self.assertIn('document.documentElement.classList.contains("dark")', m.group(1))
        self.assertNotIn("writeThemePreference", m.group(1))

    def test_dark_mode_persists_only_on_toggle_and_migrates_legacy_cookie(self):
        from node_test_helpers import assert_node_script

        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ EventTarget }} = globalThis;

function runEnv({{ initialLs = {{}}, initialCookie = "", systemDark = false, throwLs = false }} = {{}}) {{
  const lsMap = new Map(Object.entries(initialLs));
  let lsWrites = 0;
  const cookieWrites = [];
  const cookieJar = new Map();
  if (initialCookie) {{
    for (const part of initialCookie.split(";")) {{
      const idx = part.indexOf("=");
      if (idx > 0) cookieJar.set(part.slice(0, idx).trim(), part.slice(idx + 1).trim());
    }}
  }}

  const storageObj = throwLs
    ? new Proxy({{}}, {{ get() {{ throw new Error("localStorage blocked"); }} }})
    : {{
        getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
        setItem: (k, v) => {{
          if (k === "dark_mode") lsWrites += 1;
          lsMap.set(k, String(v));
        }},
        removeItem: (k) => lsMap.delete(k),
      }};

  const classSet = new Set();
  if (systemDark) classSet.add("dark");
  const doc = new EventTarget();
  doc.readyState = "loading";
  doc.documentElement = {{
    lang: "en",
    classList: {{
      add: (c) => classSet.add(c),
      remove: (c) => classSet.delete(c),
      contains: (c) => classSet.has(c),
      toggle: (c, force) => {{
        const next = force === undefined ? !classSet.has(c) : Boolean(force);
        if (next) classSet.add(c);
        else classSet.delete(c);
        return next;
      }},
    }},
  }};
  Object.defineProperty(doc, "cookie", {{
    get() {{
      return Array.from(cookieJar.entries()).map(([k, v]) => k + "=" + v).join("; ");
    }},
    set(val) {{
      cookieWrites.push(String(val));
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

  const toggleBtn = new EventTarget();
  toggleBtn.attrs = new Map();
  toggleBtn.children = [{{ className: "" }}];
  toggleBtn.setAttribute = (k, v) => toggleBtn.attrs.set(k, String(v));
  toggleBtn.getAttribute = (k) => toggleBtn.attrs.get(k) ?? null;
  doc.getElementById = (id) => (id === "toggle_theme" ? toggleBtn : null);
  doc.querySelector = () => null;
  doc.querySelectorAll = () => [];

  const win = new EventTarget();
  win.location = {{ protocol: "https:", hostname: "miku.example", pathname: "/" }};
  win.matchMedia = () => ({{ matches: systemDark, addEventListener: () => {{}} }});
  win.localStorage = storageObj;

  const ctx = vm.createContext({{
    console,
    Event,
    Map,
    Set,
    Error,
    encodeURIComponent,
    decodeURIComponent,
    document: doc,
    window: win,
    location: win.location,
    localStorage: storageObj,
    addEventListener: win.addEventListener.bind(win),
    removeEventListener: win.removeEventListener.bind(win),
    Node: {{ TEXT_NODE: 3, ELEMENT_NODE: 1 }},
  }});
  ctx.globalThis = ctx;
  vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
  ctx.helpers = win.helpers;
  ctx.I18n = win.I18n;
  vm.runInContext(fs.readFileSync({str(THEMES_JS)!r}, "utf8"), ctx);
  doc.dispatchEvent(new Event("DOMContentLoaded"));
  win.dispatchEvent(new Event("DOMContentLoaded"));

  return {{
    lsMap,
    getLsWrites: () => lsWrites,
    cookieWrites,
    cookieJar,
    classSet,
    toggleBtn,
    win,
  }};
}}

// 1. Fresh visit: follows system preference without writing localStorage or cookies
const env1 = runEnv({{ systemDark: true }});
assert.strictEqual(env1.classSet.has("dark"), true);
assert.strictEqual(env1.getLsWrites(), 0, "initPreferences must not eagerly write localStorage");
assert.strictEqual(env1.cookieWrites.length, 0, "initPreferences must not write cookies");

// Explicit toggle flips DOM class and writes only to localStorage
env1.toggleBtn.dispatchEvent(new Event("click"));
assert.strictEqual(env1.classSet.has("dark"), false);
assert.strictEqual(env1.getLsWrites(), 1);
assert.strictEqual(env1.lsMap.get("dark_mode"), "light");
assert.strictEqual(env1.cookieWrites.length, 0);

// Storage event syncs theme across tabs and falls back to system preference on null
env1.lsMap.set("dark_mode", "dark");
const se1 = new Event("storage");
se1.key = "dark_mode";
se1.newValue = "dark";
env1.win.dispatchEvent(se1);
assert.strictEqual(env1.classSet.has("dark"), true);

env1.lsMap.delete("dark_mode");
const se2 = new Event("storage");
se2.key = "dark_mode";
se2.newValue = null;
env1.win.dispatchEvent(se2);
assert.strictEqual(env1.classSet.has("dark"), true);

// 2. Legacy dark_mode cookie migrates to localStorage and expires with max-age=0
const env2 = runEnv({{ initialCookie: "dark_mode=dark", systemDark: false }});
assert.strictEqual(env2.classSet.has("dark"), true);
assert.strictEqual(env2.lsMap.get("dark_mode"), "dark");
assert.strictEqual(env2.cookieJar.has("dark_mode"), false);
assert.ok(env2.cookieWrites.some((w) => /dark_mode=.*max-age=0/i.test(w)));

// 3. When localStorage throws, toggle still updates DOM class with zero cookie writes
const env3 = runEnv({{ systemDark: false, throwLs: true }});
assert.strictEqual(env3.classSet.has("dark"), false);
env3.toggleBtn.dispatchEvent(new Event("click"));
assert.strictEqual(env3.classSet.has("dark"), true);
assert.strictEqual(env3.cookieWrites.length, 0);
"""
        assert_node_script(self, script)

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

    def test_client_pref_toggles_never_write_cookies_when_localstorage_disabled(self):
        from node_test_helpers import assert_node_script

        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

let cookieJar = new Map();
let lockVideoCookieWrites = 0;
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
        if (k === "lock_video") lockVideoCookieWrites += 1;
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
  eval(fs.readFileSync({str(PREFERENCES_JS)!r}, "utf8"));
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
if (cookieJar.has("lock_video") || lockVideoCookieWrites !== 0) {{
  throw new Error("Expected zero cookie writes for lock_video when localStorage throws");
}}
"""
        assert_node_script(self, script)

    def test_appearance_segmented_control_live_matchmedia_and_theme_color_sync(self):
        from node_test_helpers import DOM_MOCK_PATH, assert_node_script

        pref_html = (ROOT / "templates" / "themes" / "modern" / "pref.html").read_text(encoding="utf-8")
        self.assertIn('id="m3-theme-mode-group"', pref_html)
        self.assertIn('data-theme-mode="system"', pref_html)
        self.assertIn('data-theme-mode="light"', pref_html)
        self.assertIn('data-theme-mode="dark"', pref_html)

        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const lsMap = new Map();
const cookieWrites = [];
const classSet = new Set();
let systemDark = false;
const mqListeners = [];

const metaThemeColor = new MockEl("meta");
metaThemeColor.setAttribute("name", "theme-color");
metaThemeColor.setAttribute("content", "#ffffff");

const toggleBtn = new MockEl("button");
toggleBtn.id = "toggle_theme";
toggleBtn.appendChild(new MockEl("i"));

const modeGroup = new MockEl("div");
modeGroup.id = "m3-theme-mode-group";
modeGroup.setAttribute("role", "radiogroup");
const modeRadios = ["system", "light", "dark"].map((m) => {{
  const b = new MockEl("button");
  b.setAttribute("role", "radio");
  b.setAttribute("aria-checked", "false");
  b.setAttribute("data-theme-mode", m);
  b.classList.add("m3-theme-mode-btn");
  modeGroup.appendChild(b);
  return b;
}});

const body = new MockEl("body");
body.appendChild(toggleBtn);
body.appendChild(modeGroup);

const doc = Object.assign(new EventTarget(), {{
  readyState: "loading",
  body,
  activeElement: null,
  documentElement: {{
    lang: "en",
    classList: {{
      add: (c) => classSet.add(c),
      remove: (c) => classSet.delete(c),
      contains: (c) => classSet.has(c),
      toggle: (c, force) => {{
        const next = force === undefined ? !classSet.has(c) : Boolean(force);
        if (next) classSet.add(c);
        else classSet.delete(c);
        return next;
      }},
    }},
  }},
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => (sel === 'meta[name="theme-color"]' ? metaThemeColor : body.querySelector(sel)),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
Object.defineProperty(doc, "cookie", {{
  get: () => "",
  set: (v) => cookieWrites.push(String(v)),
}});

const win = Object.assign(new EventTarget(), {{
  location: {{ protocol: "https:", hostname: "miku.example", pathname: "/preferences" }},
  matchMedia: () => ({{
    get matches() {{ return systemDark; }},
    addEventListener: (ev, fn) => {{ if (ev === "change") mqListeners.push(fn); }},
  }}),
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
}});

const ctx = vm.createContext({{
  console, Event, Map, Set, Error, encodeURIComponent, decodeURIComponent,
  document: doc, window: win, location: win.location, localStorage: win.localStorage,
  addEventListener: win.addEventListener.bind(win),
  removeEventListener: win.removeEventListener.bind(win),
  Node: {{ TEXT_NODE: 3, ELEMENT_NODE: 1 }},
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
ctx.helpers = win.helpers;
ctx.I18n = win.I18n;
vm.runInContext(fs.readFileSync({str(THEMES_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(PREFERENCES_JS)!r}, "utf8"), ctx);
doc.dispatchEvent(new Event("DOMContentLoaded"));
win.dispatchEvent(new Event("DOMContentLoaded"));

// 1. Initially System is active and follows live matchMedia changes
assert.strictEqual(modeRadios[0].getAttribute("aria-checked"), "true");
assert.strictEqual(modeRadios[0].tabIndex, 0);
assert.strictEqual(modeRadios[1].tabIndex, -1);
assert.strictEqual(metaThemeColor.getAttribute("content"), "#ffffff");

systemDark = true;
mqListeners.forEach((fn) => fn({{ matches: true }}));
assert.strictEqual(classSet.has("dark"), true, "Live matchMedia change to dark must enable dark mode");
assert.strictEqual(metaThemeColor.getAttribute("content"), "#000000", "theme-color meta must sync to #000000");

// 2. Selecting Light explicitly persists and ignores live matchMedia changes
modeRadios[1].click();
assert.strictEqual(lsMap.get("dark_mode"), "light");
assert.strictEqual(classSet.has("dark"), false);
assert.strictEqual(metaThemeColor.getAttribute("content"), "#ffffff");
assert.strictEqual(modeRadios[1].getAttribute("aria-checked"), "true");
mqListeners.forEach((fn) => fn({{ matches: true }}));
assert.strictEqual(classSet.has("dark"), false, "Explicit Light preference must ignore OS dark change");

// 3. ArrowRight from Light moves to Dark and applies dark mode
const rightEvt = new Event("keydown", {{ cancelable: true }});
rightEvt.key = "ArrowRight";
modeRadios[1].dispatchEvent(rightEvt);
assert.strictEqual(lsMap.get("dark_mode"), "dark");
assert.strictEqual(classSet.has("dark"), true);
assert.strictEqual(metaThemeColor.getAttribute("content"), "#000000");
assert.strictEqual(modeRadios[2].getAttribute("aria-checked"), "true");

// 4. Selecting System clears localStorage["dark_mode"], expires legacy cookie, and follows OS
modeRadios[0].click();
assert.strictEqual(lsMap.has("dark_mode"), false, "System must remove dark_mode from localStorage");
assert.ok(cookieWrites.some((c) => c.includes("dark_mode=") && c.includes("max-age=0")), "System must expire legacy cookie");
assert.strictEqual(modeRadios[0].getAttribute("aria-checked"), "true");
systemDark = false;
mqListeners.forEach((fn) => fn({{ matches: false }}));
assert.strictEqual(classSet.has("dark"), false, "After returning to System, OS light change must apply");
assert.strictEqual(metaThemeColor.getAttribute("content"), "#ffffff");

// 5. Navbar toggle flips to dark and syncs segmented control radio to Dark
toggleBtn.click();
assert.strictEqual(classSet.has("dark"), true);
assert.strictEqual(modeRadios[2].getAttribute("aria-checked"), "true");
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
