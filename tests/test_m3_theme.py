# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import re
import unittest
from pathlib import Path

from node_test_helpers import run_node_script

ROOT = Path(__file__).resolve().parent.parent
BASE_HTML = ROOT / "templates" / "themes" / "modern" / "base.html"
TAILWIND_CSS = ROOT / "static" / "themes" / "modern" / "css" / "tailwind-input.css"
M3_THEME_JS = ROOT / "static" / "themes" / "modern" / "js" / "m3_theme.js"
THEMES_JS = ROOT / "static" / "themes" / "modern" / "js" / "themes.js"


class TestM3Theme(unittest.IsolatedAsyncioTestCase):
    def test_base_template_has_m3_surface_container_tokens(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        css = TAILWIND_CSS.read_text(encoding="utf-8")
        self.assertIn("--md-sys-color-surface-container-low", css)
        self.assertIn("--md-sys-color-surface-container-high", css)
        self.assertIn("m3_seed", html)
        self.assertNotIn("<style>", html)

    def test_base_template_preserves_original_accent_colors(self):
        css = TAILWIND_CSS.read_text(encoding="utf-8")
        # Original light mode Sakura primary
        self.assertIn("--theme-primary: #a85383;", css)
        # Original dark mode Sakura primary
        self.assertIn("--theme-primary: #ff97b5;", css)

    def test_popover_anchor_positioning_defined_in_base_css(self):
        css = (ROOT / "static" / "themes" / "modern" / "css" / "tailwind-input.css").read_text(encoding="utf-8")
        self.assertIn("anchor-name: --lang-btn", css)
        self.assertIn("position-anchor: --lang-btn", css)
        self.assertIn("right: anchor(right)", css)

    def test_m3_theme_js_preserves_original_accent_colors_for_default(self):
        js = M3_THEME_JS.read_text(encoding="utf-8")
        self.assertIn('"--theme-primary": "#a85383"', js)
        self.assertIn('"--theme-primary": "#ff97b5"', js)
        self.assertIn("isDefault", js)

    def test_m3_theme_js_retains_stored_seed_on_null_hex_theme_switch(self):
        js = M3_THEME_JS.read_text(encoding="utf-8")
        # Ensure passing null to applyTokens reads from getStoredSeed()
        self.assertIn('const seed = hex && typeof hex === "string" ? hex : getStoredSeed();', js)

    def test_dark_mode_surface_container_low_uses_dark_oklch_level(self):
        css = TAILWIND_CSS.read_text(encoding="utf-8")
        self.assertIn("--md-sys-color-surface-container-low: oklch(0.13 0.014 350);", css)
        js = M3_THEME_JS.read_text(encoding="utf-8")
        self.assertIn('"--md-sys-color-surface-container-low": "oklch(0.13 0.014 350)"', js)

    def test_light_mode_custom_seed_uses_balanced_primary(self):
        js = M3_THEME_JS.read_text(encoding="utf-8")
        self.assertIn('"--md-sys-color-primary": balancedPrimary', js)
        self.assertIn("const targetL = Math.min(L, 0.61);", js)

    def test_base_template_includes_default_accent_meta(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertIn('name="default-accent"', html)
        self.assertIn("default_accent", html)

    def test_default_accent_env_configuration_in_shared(self):
        import miku.state as shared

        self.assertIn("default_accent", shared.appconf["display"])
        self.assertTrue(shared.appconf["display"]["default_accent"].startswith("#"))

    def test_m3_theme_js_deferred_in_head_and_runs_immediately(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        head_section = html[: html.index("</head>")]
        self.assertIn("m3_theme.min.js", head_section)
        m3_tag_match = re.search(
            r"<script\b[^>]*src=\"[^\"]*m3_theme\.min\.js[^\"]*\"[^>]*>",
            head_section,
            re.DOTALL,
        )
        self.assertIsNotNone(m3_tag_match, "m3_theme.min.js script tag not found in <head>")
        self.assertRegex(
            m3_tag_match.group(0),
            r"\bdefer\b",
            "m3_theme.min.js script tag in <head> must include defer",
        )
        # Preserve defer execution order: m3_theme.min.js -> _helpers.min.js -> themes.min.js
        self.assertLess(head_section.index("m3_theme.min.js"), head_section.index("_helpers.min.js"))
        self.assertLess(html.index("m3_theme.min.js"), html.index("themes.min.js"))
        # Zero render-blocking external <script src=...> tags in base.html
        external_scripts = re.findall(r"<script\b[^>]*\bsrc=[^>]*>", html, re.DOTALL)
        self.assertGreater(len(external_scripts), 0)
        for tag in external_scripts:
            self.assertRegex(tag, r"\b(?:defer|async)\b", f"Render-blocking script found: {tag}")
        # Should not be placed in <body>
        body_section = html[html.index("</head>") :]
        self.assertNotIn("m3_theme.min.js", body_section)

        js = M3_THEME_JS.read_text(encoding="utf-8")
        # Must execute init() directly without waiting for DOMContentLoaded
        self.assertNotIn('document.addEventListener("DOMContentLoaded", init)', js)

    def test_startup_deduplicates_token_application(self):
        themes_js = THEMES_JS.read_text(encoding="utf-8")
        init_prefs_match = re.search(
            r"function initPreferences\(\)\s*\{.*?\n\s*initialHtmlLang\s*=",
            themes_js,
            re.DOTALL,
        )
        self.assertIsNotNone(init_prefs_match)
        self.assertNotIn("window.M3Theme.applyTokens", init_prefs_match.group(0))

        test_script = f"""
const fs = require("fs");
const vm = require("vm");

const m3Code = fs.readFileSync({str(M3_THEME_JS)!r}, "utf8");
const themesCode = fs.readFileSync({str(THEMES_JS)!r}, "utf8");

let setPropCalls = 0;
let removePropCalls = 0;
const appliedProps = Object.create(null);
const classSet = new Set();
const listeners = Object.create(null);
const store = Object.create(null);
store.dark_mode = JSON.stringify("light");

const documentElement = {{
  classList: {{
    contains: (c) => classSet.has(c),
    add: (c) => classSet.add(c),
    remove: (c) => classSet.delete(c),
  }},
  style: {{
    setProperty: (prop, val) => {{
      setPropCalls += 1;
      appliedProps[prop] = val;
    }},
    getPropertyValue: (prop) => (Object.prototype.hasOwnProperty.call(appliedProps, prop) ? appliedProps[prop] : ""),
    removeProperty: (prop) => {{
      removePropCalls += 1;
      delete appliedProps[prop];
    }},
  }},
  dataset: {{}},
  lang: "en",
}};

const context = {{
  console,
  Math,
  Number,
  Object,
  Array,
  String,
  Boolean,
  Set,
  Promise,
  RegExp,
  JSON,
  encodeURIComponent,
  decodeURIComponent,
  parseInt,
  URL,
  location: {{ protocol: "http:", href: "http://localhost/" }},
  localStorage: {{
    getItem: (k) => (Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null),
    setItem: (k, v) => {{
      store[k] = String(v);
    }},
    removeItem: (k) => {{
      delete store[k];
    }},
  }},
  document: {{
    readyState: "interactive",
    cookie: "",
    documentElement,
    body: {{}},
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: () => null,
    addEventListener: () => {{}},
    createElement: () => ({{}}),
    head: {{ appendChild: () => {{}} }},
  }},
  helpers: {{
    storage: {{
      get: (k) => {{
        const raw = Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null;
        if (raw === null) return null;
        try {{
          return JSON.parse(raw);
        }} catch {{
          return raw;
        }}
      }},
      set: (k, v) => {{
        store[k] = JSON.stringify(v);
      }},
    }},
  }},
  addEventListener: (event, fn) => {{
    if (!listeners[event]) listeners[event] = [];
    listeners[event].push(fn);
  }},
  I18n: {{ t: (s) => s }},
}};
context.window = context;
context.globalThis = context;
vm.createContext(context);

vm.runInContext(m3Code, context);
if (setPropCalls !== 0 || removePropCalls !== 0) {{
  throw new Error("Expected 0 inline CSS writes for default Sakura init(), got set=" + setPropCalls + " remove=" + removePropCalls);
}}

vm.runInContext(themesCode, context);
if (setPropCalls !== 0 || removePropCalls !== 0) {{
  throw new Error("Expected 0 inline CSS writes after themes.js init, got set=" + setPropCalls);
}}

context.M3Theme.applyTokens(null, false);
if (setPropCalls !== 0) {{
  throw new Error("Expected identical Sakura applyTokens() call to stay at 0 writes, got " + setPropCalls);
}}

context.M3Theme.applyTokens(null, true);
if (setPropCalls !== 0 || removePropCalls !== 0) {{
  throw new Error("Expected Sakura dark mode switch to use stylesheet tokens (0 writes), got set=" + setPropCalls);
}}

context.M3Theme.setSeedColor("#39c5bb");
if (setPropCalls !== 27) {{
  throw new Error("Expected custom seed change to apply 27 tokens, got " + setPropCalls);
}}

store.dark_mode = JSON.stringify("dark");
for (const fn of listeners.storage || []) {{
  fn({{ key: "dark_mode" }});
}}
if (!classSet.has("dark") || setPropCalls !== 54) {{
  throw new Error("Expected cross-tab storage event on custom seed to reapply 27 tokens (54 total), got " + setPropCalls);
}}

// Resetting back to Sakura removes all 27 inline overrides without calling setProperty
context.M3Theme.setSeedColor("#a85383");
if (setPropCalls !== 54 || removePropCalls !== 27) {{
  throw new Error("Expected reset to Sakura to remove 27 inline properties without setProperty, got set=" + setPropCalls + " remove=" + removePropCalls);
}}
"""
        result = run_node_script(test_script)
        self.assertEqual(
            result.returncode,
            0,
            f"Node M3Theme startup test failed:\nstdout={result.stdout}\nstderr={result.stderr}",
        )

    def test_sakura_css_token_parity_and_non_sakura_default_accent(self):
        css = TAILWIND_CSS.read_text(encoding="utf-8")
        components_css = css[css.index("@layer components") :]

        def extract_block(selector: str) -> dict[str, str]:
            m = re.search(rf"{re.escape(selector)}\s*\{{(.*?)\}}", components_css, re.DOTALL)
            self.assertIsNotNone(m, f"Missing {selector} block in tailwind-input.css")
            tokens = {}
            for line in m.group(1).splitlines():
                dm = re.match(r"\s*(--[a-zA-Z0-9-]+)\s*:\s*([^;]+);", line)
                if dm:
                    tokens[dm.group(1)] = dm.group(2).strip()
            return tokens

        def norm_css_val(val: str) -> str:
            # Normalize trailing zero decimals and hex casing so Prettier-formatted CSS matches JS
            s = val.strip().lower()
            s = re.sub(r"(\d+\.\d*?[1-9])0+\b", r"\1", s)
            s = re.sub(r"(\d+)\.0+\b", r"\1", s)
            return s

        light_css = extract_block(":root")
        dark_css = extract_block(".dark")

        script = f"""
const fs = require("fs");
const vm = require("vm");
const m3Code = fs.readFileSync({str(M3_THEME_JS)!r}, "utf8");

// 1. Verify computeTokens parity for Sakura light & dark
const ctx1 = {{ window: {{}}, globalThis: {{}} }};
ctx1.window = ctx1; ctx1.globalThis = ctx1;
vm.runInNewContext(m3Code, ctx1);
const out = {{
  light: ctx1.M3Theme.computeTokens("#a85383", false),
  dark: ctx1.M3Theme.computeTokens("#a85383", true),
}};

// 2. Verify non-Sakura default-accent writes 27 tokens on init
let nonSakuraWrites = 0;
const ctx2 = {{
  console,
  Math, Number, Object, Array, String, Boolean, Set, RegExp, JSON,
  encodeURIComponent, decodeURIComponent, parseInt,
  location: {{ protocol: "http:" }},
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  document: {{
    cookie: "",
    documentElement: {{
      classList: {{ contains: () => false }},
      style: {{
        setProperty: () => {{ nonSakuraWrites += 1; }},
        getPropertyValue: () => "",
        removeProperty: () => {{}},
      }},
      dataset: {{}},
    }},
    querySelector: (sel) => (sel === 'meta[name="default-accent"]' ? {{ getAttribute: () => "#39c5bb" }} : null),
  }},
}};
ctx2.window = ctx2; ctx2.globalThis = ctx2;
vm.runInNewContext(m3Code, ctx2);
out.nonSakuraWrites = nonSakuraWrites;
console.log(JSON.stringify(out));
"""
        result = run_node_script(script)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        import json

        data = json.loads(result.stdout)
        self.assertEqual(data["nonSakuraWrites"], 27)
        for prop, val in data["light"].items():
            self.assertIn(prop, light_css, f"Missing light token {prop} in tailwind-input.css")
            self.assertEqual(norm_css_val(light_css[prop]), norm_css_val(val), f"Light token mismatch for {prop}")
        for prop, val in data["dark"].items():
            self.assertIn(prop, dark_css, f"Missing dark token {prop} in tailwind-input.css")
            self.assertEqual(norm_css_val(dark_css[prop]), norm_css_val(val), f"Dark token mismatch for {prop}")

    def test_prepaint_script_sets_primary_css_variables(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertIn('setProperty("--theme-primary"', html)
        self.assertIn('setProperty("--md-sys-color-primary"', html)

    async def test_cookie_m3_seed_ignored_by_server_render(self):
        from unittest.mock import AsyncMock, patch

        import miku.state as shared

        headers = {"Cookie": "m3_seed=%2300aeec"}
        async with shared.app.test_request_context("/search", headers=headers):
            with patch.object(shared, "render_template", AsyncMock(return_value="ok")) as render:
                await shared.render_template_with_theme("search.html")
                kwargs = dict(render.await_args.kwargs)
                self.assertNotIn("user_accent", kwargs)
                self.assertEqual(kwargs.get("default_accent"), shared.appconf["display"]["default_accent"])

    async def test_base_html_reads_localstorage_first_and_escapes_default_accent(self):
        import miku.state as shared

        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertNotIn('name="user-accent"', html)
        self.assertNotIn("var __ua=", html)
        self.assertIn("var __da={{ (default_accent or '#a85383') | tojson }};", html)
        self.assertNotIn('var __da="{{', html)
        self.assertEqual(html.count('rel="jslicense"'), 1)
        ls_idx = html.index('localStorage.getItem("m3_seed")')
        cookie_idx = html.index("document.cookie.match(/(?:^|;\\s*)m3_seed=([^;]+)/)")
        self.assertLess(ls_idx, cookie_idx, "base.html must read localStorage before checking any legacy cookie")

        # Rendering base.html with crafted default_accent safely JSON-escapes inside <script>
        from quart import render_template

        async with shared.app.test_request_context("/"):
            rendered = await render_template(
                "themes/modern/licenses.html",
                locale="en",
                asset_version="test",
                app_version="test",
                git_commit="",
                commit_url="",
                proxy_status={},
                _=lambda s: s,
                gettext=lambda s: s,
                ngettext=lambda s, p, n: s if n == 1 else p,
                i18n_catalog={},
                site_name="MikuInvidious",
                default_accent="</script><script>alert(2)</script>",
            )
            self.assertNotIn('name="user-accent"', rendered)
            self.assertNotIn("</script><script>alert(2)</script>", rendered)
            self.assertIn("var __da=", rendered)

    def test_m3_theme_localstorage_only_and_legacy_cookie_migration_expiry(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const m3Code = fs.readFileSync({str(M3_THEME_JS)!r}, "utf8");

function runScenario({{ initialLs, initialCookie, protocol }}) {{
  const ls = new Map(Object.entries(initialLs || {{}}));
  const cookieWrites = [];
  let currentCookie = initialCookie || "";
  const styleProps = new Map();
  const root = {{
    classList: {{ contains: () => false }},
    dataset: {{}},
    style: {{
      setProperty: (k, v) => styleProps.set(k, v),
      getPropertyValue: (k) => styleProps.get(k) || "",
      removeProperty: (k) => styleProps.delete(k),
    }},
  }};
  const doc = {{
    documentElement: root,
    querySelector: () => null,
    get cookie() {{ return currentCookie; }},
    set cookie(v) {{
      cookieWrites.push(String(v));
      if (String(v).includes("max-age=0")) {{
        currentCookie = "";
      }} else {{
        currentCookie = String(v);
      }}
    }},
  }};
  const ctx = {{
    document: doc,
    location: {{ protocol: protocol || "https:" }},
    localStorage: {{
      getItem: (k) => (ls.has(k) ? ls.get(k) : null),
      setItem: (k, v) => ls.set(k, String(v)),
      removeItem: (k) => ls.delete(k),
    }},
  }};
  ctx.window = ctx;
  vm.runInNewContext(m3Code, ctx);
  return {{ ctx, ls, cookieWrites }};
}}

// 1. Legacy cookie migrates to localStorage and expires with Secure on HTTPS
const s1 = runScenario({{ initialLs: {{}}, initialCookie: "m3_seed=bili_blue", protocol: "https:" }});
assert.strictEqual(s1.ctx.M3Theme.getStoredSeed(), "#00aeec");
assert.strictEqual(s1.ls.get("m3_seed"), "#00aeec");
assert.ok(s1.cookieWrites.some((c) => c === "m3_seed=; max-age=0; path=/; SameSite=Lax; Secure"));

// 2. localStorage takes precedence over legacy cookie, and legacy cookie is still expired
const s2 = runScenario({{ initialLs: {{ m3_seed: "#39c5bb" }}, initialCookie: "m3_seed=%23ff7a00", protocol: "http:" }});
assert.strictEqual(s2.ctx.M3Theme.getStoredSeed(), "#39c5bb");
assert.strictEqual(s2.ls.get("m3_seed"), "#39c5bb");
assert.ok(s2.cookieWrites.some((c) => c === "m3_seed=; max-age=0; path=/; SameSite=Lax"));

// 3. setSeedColor writes only to localStorage and expires legacy cookie with Secure on HTTPS
const s3 = runScenario({{ initialLs: {{}}, initialCookie: "", protocol: "https:" }});
s3.cookieWrites.length = 0;
s3.ctx.M3Theme.setSeedColor("#fb7299");
assert.strictEqual(s3.ls.get("m3_seed"), "#fb7299");
assert.deepStrictEqual(s3.cookieWrites, ["m3_seed=; max-age=0; path=/; SameSite=Lax; Secure"]);
s3.ctx.M3Theme.setSeedColor("#a85383");
assert.strictEqual(s3.ls.has("m3_seed"), false);
assert.strictEqual(s3.cookieWrites[1], "m3_seed=; max-age=0; path=/; SameSite=Lax; Secure");
"""
        result = run_node_script(script)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    async def test_site_allow_download_string_normalized(self):
        from unittest.mock import AsyncMock, patch

        import miku.state as shared

        orig_site = dict(shared.appconf.get("site", {}))
        try:
            shared.appconf["site"]["site_allow_download"] = "false"
            async with shared.app.test_request_context("/"):
                with patch.object(shared, "render_template", AsyncMock(return_value="ok")) as render:
                    await shared.render_template_with_theme("home.html")
                    kwargs = dict(render.await_args.kwargs)
                    self.assertIs(kwargs.get("site_allow_download"), False)
        finally:
            shared.appconf["site"] = orig_site

    def test_bilibili_pink_distinguished_from_sakura(self):
        js = M3_THEME_JS.read_text(encoding="utf-8")
        self.assertIn("isSakura", js)
        self.assertIn("if (isSakura(hex))", js)
        # Bilibili pink hex code
        self.assertIn('bili_pink: "#fb7299"', js)

    def test_light_mode_card_container_has_subtly_white_tint(self):
        js = M3_THEME_JS.read_text(encoding="utf-8")
        self.assertIn('"oklch(0.992 0.004 350)"', js)
        self.assertIn("cLow = Math.max(0.003", js)

    def test_video_player_follows_m3_accent_tokens(self):
        js = M3_THEME_JS.read_text(encoding="utf-8")
        self.assertIn('"--player-primary"', js)
        self.assertIn('"--player-on-primary"', js)

        player_css = (ROOT / "static" / "themes" / "modern" / "css" / "player-input.css").read_text(encoding="utf-8")
        self.assertIn("var(--player-primary", player_css)
        self.assertIn("#miku-player", player_css)
        self.assertIn("#quality-list button.active", player_css)

        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertIn('setProperty("--player-primary"', html)

    def test_non_sakura_dark_themes_use_oled_black_and_sync_theme_color(self):
        import json

        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertIn('<meta name="theme-color" content="#ffffff" />', html)
        self.assertIn("querySelector('meta[name=\"theme-color\"]')", html)
        self.assertIn('"#000000"', html)

        manifest = json.loads((ROOT / "static" / "site.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("theme_color"), "#000000")
        self.assertEqual(manifest.get("background_color"), "#000000")

        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const m3Code = fs.readFileSync({str(M3_THEME_JS)!r}, "utf8");
const ctx = {{
  console, Math, Number, Object, Array, String, Boolean, RegExp, JSON,
  location: {{ protocol: "http:", href: "http://localhost/" }},
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  document: {{
    readyState: "interactive",
    cookie: "",
    documentElement: {{
      classList: {{ contains: () => false, add: () => {{}}, remove: () => {{}} }},
      style: {{ setProperty: () => {{}}, removeProperty: () => {{}}, getPropertyValue: () => "" }},
      dataset: {{}},
    }},
    querySelector: () => null,
  }},
}};
ctx.window = ctx;
ctx.globalThis = ctx;
vm.createContext(ctx);
vm.runInContext(m3Code, ctx);

for (const hex of ["#39c5bb", "#fb7299", "#2563eb", "#ff7a00"]) {{
  const darkTokens = ctx.M3Theme.computeTokens(hex, true);
  assert.strictEqual(darkTokens["--md-sys-color-background"], "black", "Expected OLED black background for " + hex);
}}
"""
        result = run_node_script(script)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_prepaint_head_script_applies_all_cached_tokens_synchronously(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        head_section = html[: html.index("</head>")]
        script_match = re.search(
            r'<script\s+nonce="\{\{\s*csp_nonce\s*\}\}">(.*?)</script>',
            head_section,
            re.DOTALL,
        )
        self.assertIsNotNone(script_match, "Pre-paint inline <script> not found in <head>")
        inline_js = script_match.group(1).replace("{{ (default_accent or '#a85383') | tojson }}", '"#a85383"')

        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const m3Code = fs.readFileSync({str(M3_THEME_JS)!r}, "utf8");
const inlineCode = {inline_js!r};

const ls = new Map();
let lsWrites = 0;

function makeStorage() {{
  return {{
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => {{
      lsWrites += 1;
      ls.set(k, String(v));
    }},
    removeItem: (k) => {{
      ls.delete(k);
    }},
  }};
}}

function runM3Theme(isDark) {{
  const styleProps = new Map();
  const classSet = new Set(isDark ? ["dark"] : []);
  const root = {{
    classList: {{
      contains: (c) => classSet.has(c),
      add: (c) => classSet.add(c),
      remove: (c) => classSet.delete(c),
    }},
    dataset: {{}},
    style: {{
      setProperty: (k, v) => styleProps.set(k, v),
      getPropertyValue: (k) => styleProps.get(k) || "",
      removeProperty: (k) => styleProps.delete(k),
    }},
  }};
  const ctx = {{
    console, Math, Number, Object, Array, String, Boolean, Set, RegExp, JSON,
    encodeURIComponent, decodeURIComponent, parseInt,
    location: {{ protocol: "http:", href: "http://localhost/" }},
    localStorage: makeStorage(),
    document: {{
      readyState: "interactive",
      cookie: "",
      documentElement: root,
      querySelector: () => null,
    }},
  }};
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.runInNewContext(m3Code, ctx);
  return {{ ctx, styleProps, root }};
}}

function runPrepaint(prefersDark) {{
  const styleProps = new Map();
  const classSet = new Set();
  const metaTheme = {{ content: "#ffffff", setAttribute: (k, v) => {{ if (k === "content") metaTheme.content = v; }} }};
  const root = {{
    classList: {{
      contains: (c) => classSet.has(c),
      add: (c) => classSet.add(c),
      remove: (c) => classSet.delete(c),
    }},
    dataset: {{}},
    style: {{
      setProperty: (k, v) => styleProps.set(k, v),
      getPropertyValue: (k) => styleProps.get(k) || "",
      removeProperty: (k) => styleProps.delete(k),
    }},
  }};
  const ctx = {{
    Object, String, Boolean, JSON, RegExp, decodeURIComponent,
    matchMedia: () => ({{ matches: Boolean(prefersDark) }}),
    localStorage: makeStorage(),
    document: {{
      cookie: "",
      documentElement: root,
      querySelector: (sel) => (sel === 'meta[name="theme-color"]' ? metaTheme : null),
    }},
  }};
  vm.runInNewContext(inlineCode, ctx);
  return {{ styleProps, classSet, root, metaTheme }};
}}

const m3 = runM3Theme(false);
assert.strictEqual(lsWrites, 0, "Default Sakura init must not write to localStorage");

m3.ctx.M3Theme.setSeedColor("#39c5bb");
const cachedRaw = ls.get("m3_tokens_v1");
assert.ok(cachedRaw, "Expected m3_tokens_v1 cache after selecting non-default theme");
const cached = JSON.parse(cachedRaw);
assert.strictEqual(cached.v, 1);
assert.strictEqual(cached.s, "#39c5bb");

const writesAfterSelect = lsWrites;
m3.ctx.M3Theme.applyTokens("#2563eb", false);
assert.strictEqual(lsWrites, writesAfterSelect, "Preview applyTokens() must not write to localStorage");

const expectedLight = m3.ctx.M3Theme.computeTokens("#39c5bb", false);
const expectedDark = m3.ctx.M3Theme.computeTokens("#39c5bb", true);

ls.set("dark_mode", "light");
const lightPre = runPrepaint(false);
assert.strictEqual(lightPre.styleProps.size, 27);
for (const [k, v] of Object.entries(expectedLight)) {{
  assert.strictEqual(lightPre.styleProps.get(k), v, "Light pre-paint mismatch for " + k);
}}

ls.set("dark_mode", "dark");
const darkPre = runPrepaint(false);
assert.strictEqual(darkPre.styleProps.size, 27);
assert.ok(darkPre.classSet.has("dark"));
for (const [k, v] of Object.entries(expectedDark)) {{
  assert.strictEqual(darkPre.styleProps.get(k), v, "Dark pre-paint mismatch for " + k);
}}

ls.set("m3_tokens_v1", JSON.stringify({{
  v: 1,
  s: "#39c5bb",
  l: {{ "--md-sys-color-primary": "oklch(0.510 0.117 188)", "background": "red" }},
  d: {{ "--md-sys-color-primary": "oklch(0.80 0.117 188)", "color": "blue" }},
}}));
const sanitizedPre = runPrepaint(false);
assert.strictEqual(sanitizedPre.styleProps.has("color"), false);
assert.strictEqual(sanitizedPre.styleProps.get("--md-sys-color-primary"), "oklch(0.80 0.117 188)");

ls.set("m3_tokens_v1", JSON.stringify({{ v: 1, s: "#ff7a00", l: expectedLight, d: expectedDark }}));
const mismatchPre = runPrepaint(false);
assert.strictEqual(mismatchPre.styleProps.size, 3);
assert.strictEqual(mismatchPre.styleProps.get("--md-sys-color-primary"), "#39c5bb");

m3.ctx.M3Theme.setSeedColor("#a85383");
assert.strictEqual(ls.has("m3_seed"), false);
assert.strictEqual(ls.has("m3_tokens_v1"), false);
"""
        result = run_node_script(test_script)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_m3_theme_init_backfills_token_cache_for_existing_non_sakura_seed(self):
        test_script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const m3Code = fs.readFileSync({str(M3_THEME_JS)!r}, "utf8");
const ls = new Map([["m3_seed", "miku"]]);
let setCalls = 0;

const ctx = {{
  console, Math, Number, Object, Array, String, Boolean, Set, RegExp, JSON,
  encodeURIComponent, decodeURIComponent, parseInt,
  location: {{ protocol: "http:", href: "http://localhost/" }},
  localStorage: {{
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => {{
      setCalls += 1;
      ls.set(k, String(v));
    }},
    removeItem: (k) => ls.delete(k),
  }},
  document: {{
    readyState: "interactive",
    cookie: "",
    documentElement: {{
      classList: {{ contains: () => false }},
      dataset: {{}},
      style: {{ setProperty: () => {{}}, getPropertyValue: () => "", removeProperty: () => {{}} }},
    }},
    querySelector: () => null,
  }},
}};
ctx.window = ctx;
ctx.globalThis = ctx;
vm.runInNewContext(m3Code, ctx);

assert.strictEqual(setCalls, 1);
const cached = JSON.parse(ls.get("m3_tokens_v1"));
assert.strictEqual(cached.v, 1);
assert.strictEqual(cached.s, "#39c5bb");
assert.strictEqual(Object.keys(cached.l).length, 27);
assert.strictEqual(Object.keys(cached.d).length, 27);

vm.runInNewContext(m3Code, ctx);
assert.strictEqual(setCalls, 1, "Second init with fresh cache should not rewrite localStorage");
"""
        result = run_node_script(test_script)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
