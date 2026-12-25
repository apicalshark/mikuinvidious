# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import re
import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script
from template_test_helpers import create_template_env

ROOT = Path(__file__).resolve().parent.parent
MODERN_TEMPLATES = ROOT / "templates" / "themes" / "modern"
MODERN_JS = ROOT / "static" / "themes" / "modern" / "js"
HELPERS_JS = MODERN_JS / "_helpers.js"
DOWNLOAD_JS = MODERN_JS / "download.js"


class M3DropdownTemplateTests(unittest.TestCase):
    def setUp(self):
        self.env = create_template_env(
            include_base_globals=True,
            globals={"csrf_token": "tok", "csp_nonce": "nonce"},
            filters={
                "danmaku_url": lambda s: f"/res/danmaku/{s}",
                "subtitle_url": lambda s: f"/res/subtitle/{s}",
            },
        )

    def test_no_native_select_elements_in_modern_theme(self):
        for path in sorted(MODERN_TEMPLATES.rglob("*.html")):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(
                text,
                r"<select\b",
                f"Native <select> found in {path.relative_to(ROOT)}",
            )
        for path in sorted(MODERN_JS.rglob("*.js")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(
                'createElement("select")',
                text,
                f"Dynamic native <select> found in {path.relative_to(ROOT)}",
            )

    def test_pref_html_renders_m3_dropdowns_with_aria_and_checkmarks(self):
        tmpl = self.env.get_template("themes/modern/pref.html")
        html = tmpl.render(
            default_live_backend="Low latency (FLV)",
            bili_locale_enabled=True,
            default_bili_locale="off",
            bili_locales=[("en", "English", "en", ""), ("ja", "日本語", "ja", "")],
        )
        for dropdown_id, btn_id, menu_id, attr in (
            (
                "preferred_codec_dropdown",
                "select_preferred_codec_btn",
                "select_preferred_codec_menu",
                "data-codec-value",
            ),
            (
                "live_backend_dropdown",
                "select_live_backend_btn",
                "select_live_backend_menu",
                "data-live-backend-value",
            ),
            (
                "bili_locale_dropdown",
                "select_bili_locale_btn",
                "select_bili_locale_menu",
                "data-bili-locale-value",
            ),
            (
                "history_retention_dropdown",
                "select_history_retention_btn",
                "select_history_retention_menu",
                "data-history-retention-value",
            ),
        ):
            self.assertIn(f'id="{dropdown_id}"', html)
            self.assertIn(f'id="{btn_id}"', html)
            self.assertIn(f'aria-controls="{menu_id}"', html)
            self.assertIn(f'id="{menu_id}"', html)
            self.assertIn(attr, html)
            self.assertIn(f'id="{menu_id}-opt-0"', html)

        self.assertIn('aria-haspopup="listbox"', html)
        self.assertIn('role="listbox"', html)
        self.assertIn('role="option"', html)
        self.assertIn("ion-ios-arrow-down", html)
        self.assertIn("ion-md-checkmark", html)
        self.assertIn('aria-describedby="desc_history_retention"', html)
        for val in ("1h", "6h", "12h", "24h", "3d", "7d", "14d", "30d", "60d", "never"):
            self.assertIn(f'data-history-retention-value="{val}"', html)

    def test_history_html_renders_m3_sort_dropdown(self):
        tmpl = self.env.get_template("themes/modern/history.html")
        html = tmpl.render(active_tab="history")
        self.assertIn('id="history-sort-dropdown"', html)
        self.assertIn('id="history-sort-select"', html)
        self.assertIn('aria-haspopup="listbox"', html)
        self.assertIn('aria-controls="history-sort-select-menu"', html)
        self.assertIn('id="history-sort-select-menu"', html)
        self.assertIn('role="listbox"', html)
        for val in ("recent", "oldest", "title", "progress"):
            self.assertIn(f'data-sort-value="{val}"', html)

    def test_bangumi_index_renders_m3_filter_dropdowns_with_hidden_inputs(self):
        tmpl = self.env.get_template("themes/modern/bangumi_index.html")
        html = tmpl.render(
            current_type="anime",
            current_filters={"area": "2", "year": "-1"},
            current_order="3",
            filter_meta=[
                {
                    "key": "area",
                    "title": "Region",
                    "list": [
                        {"value": -1, "name": "All"},
                        {"value": 2, "name": "Japan"},
                    ],
                },
                {
                    "key": "year",
                    "title": "Year",
                    "list": [
                        {"value": -1, "name": "All"},
                        {"value": 2025, "name": "2025"},
                    ],
                },
            ],
            order_meta=[
                {"key": "3", "title": "Most popular"},
                {"key": "4", "title": "Top rated"},
            ],
            bangumi_list=[],
            page=1,
            has_next=False,
        )
        self.assertIn('id="bangumi-filter-area-dropdown"', html)
        self.assertIn('data-m3-dropdown-auto="1"', html)
        self.assertRegex(
            html,
            r'<input[^>]*type="hidden"[^>]*name="area"[^>]*value="2"[^>]*data-m3-dropdown-input',
        )
        self.assertRegex(
            html,
            r'<input[^>]*type="hidden"[^>]*name="order"[^>]*value="3"[^>]*data-m3-dropdown-input',
        )
        self.assertIn('id="bangumi-filter-area"', html)
        self.assertIn('aria-controls="bangumi-filter-area-menu"', html)
        self.assertIn('id="bangumi-filter-order"', html)
        self.assertIn('aria-controls="bangumi-filter-order-menu"', html)

    def test_space_html_renders_clean_m3_nav_dropdown_urls(self):
        tmpl = self.env.get_template("themes/modern/space.html")
        cases = (
            (
                {"order": "pubdate", "tid": 0, "search_query": ""},
                [
                    "/space/12345",
                    "/space/12345?order=click",
                    "/space/12345?order=stow",
                    "/space/12345",
                    "/space/12345?tid=3",
                ],
                "/space/12345",
            ),
            (
                {"order": "click", "tid": 0, "search_query": ""},
                [
                    "/space/12345",
                    "/space/12345?order=click",
                    "/space/12345?order=stow",
                    "/space/12345?order=click",
                    "/space/12345?order=click&tid=3",
                ],
                "/space/12345?order=click",
            ),
            (
                {"order": "stow", "tid": 3, "search_query": "miku"},
                [
                    "/space/12345?q=miku&tid=3",
                    "/space/12345?q=miku&order=click&tid=3",
                    "/space/12345?q=miku&order=stow&tid=3",
                    "/space/12345?q=miku&order=stow",
                    "/space/12345?q=miku&order=stow&tid=3",
                ],
                "/space/12345?q=miku&order=stow&tid=3",
            ),
        )
        for kwargs, expected_options, expected_selected in cases:
            with self.subTest(**kwargs):
                html = tmpl.render(
                    uinfo={"mid": 12345, "name": "TestUser", "face": "", "sign": ""},
                    uvids={"list": {"vlist": []}, "page": {"count": 100, "pn": 2, "ps": 28}},
                    categories=[{"tid": 3, "name": "Music", "count": 10}],
                    **kwargs,
                )
                self.assertIn('id="space-sort-dropdown"', html)
                self.assertIn('id="space-category-dropdown"', html)
                self.assertIn('data-m3-dropdown-auto="1"', html)
                self.assertIn('data-m3-dropdown-nav="1"', html)
                option_vals = re.findall(r'data-m3-option-value="([^"]*)"', html)
                self.assertEqual(option_vals, expected_options)
                for val in option_vals:
                    self.assertEqual(val, val.strip())
                    self.assertTrue(val.startswith("/space/12345"))
                self.assertIn(
                    f'aria-selected="true"\n                        data-value="{expected_selected}"',
                    html,
                )
                page_hrefs = re.findall(r'href="([^"]*\?i=[13][^"]*)"', html)
                self.assertEqual(len(page_hrefs), 2)
                for href in page_hrefs:
                    self.assertEqual(href, href.strip())
                    self.assertTrue(href.startswith("/space/12345?i="))


class M3DropdownBehaviorTests(unittest.TestCase):
    def test_helpers_init_m3_dropdown_keyboard_aria_and_positioning(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const doc = new EventTarget();
doc.activeElement = null;
doc.cookie = "";
doc.body = new MockEl("body");
doc.createElement = (tag) => new MockEl(tag);
doc.getElementById = () => null;
globalThis.document = doc;
globalThis.window = {{ innerWidth: 375, innerHeight: 667 }};
globalThis.location = {{ protocol: "http:" }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));

function buildDropdown(id, items, initialVal) {{
  const root = new MockEl("div", {{ id }});
  const hidden = new MockEl("input");
  hidden.setAttribute("data-m3-dropdown-input", "");
  hidden.value = initialVal;
  root.appendChild(hidden);

  const btn = new MockEl("button", {{ id: id + "_btn", rect: {{ left: 200, right: 360, top: 550, bottom: 590, height: 40, width: 160 }} }});
  btn.setAttribute("data-m3-dropdown-trigger", "");
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  const lbl = new MockEl("span", {{ id: id + "_label" }});
  lbl.setAttribute("data-m3-dropdown-label", "");
  const chev = new MockEl("i", {{ id: id + "_chevron", classes: ["icon", "ion-ios-arrow-down"] }});
  chev.setAttribute("data-m3-dropdown-chevron", "");
  btn.appendChild(lbl);
  btn.appendChild(chev);
  root.appendChild(btn);

  const menu = new MockEl("div", {{ id: id + "_menu", classes: ["hidden", "top-full", "mt-2"], rect: {{ left: 200, right: 420, top: 598, bottom: 798, height: 200, width: 220 }} }});
  menu.setAttribute("data-m3-dropdown-menu", "");
  menu.setAttribute("role", "listbox");
  const opts = items.map(([val, text], idx) => {{
    const opt = new MockEl("button", {{ id: id + "_menu-opt-" + idx }});
    opt.setAttribute("role", "option");
    opt.setAttribute("aria-selected", val === initialVal ? "true" : "false");
    opt.setAttribute("data-m3-option-value", val);
    const span = new MockEl("span");
    span.setAttribute("data-m3-option-label", "");
    span.textContent = text;
    const check = new MockEl("i", {{ classes: ["icon", "ion-md-checkmark", ...(val === initialVal ? [] : ["hidden"])] }});
    opt.appendChild(span);
    opt.appendChild(check);
    menu.appendChild(opt);
    return opt;
  }});
  root.appendChild(menu);
  return {{ root, hidden, btn, lbl, chev, menu, opts }};
}}

const ddA = buildDropdown("dd_a", [["auto", "Auto"], ["av1", "AV1"], ["hevc", "HEVC"]], "auto");
const ddB = buildDropdown("dd_b", [["recent", "Recent"], ["oldest", "Oldest"]], "recent");

const changes = [];
const ctrlA = window.helpers.initM3Dropdown({{
  dropdown: ddA.root,
  allowedValues: ["auto", "av1", "hevc"],
  defaultValue: "auto",
  initialValue: "auto",
  onChange: (val) => changes.push(val),
}});
const ctrlB = window.helpers.initM3Dropdown({{
  dropdown: ddB.root,
  allowedValues: ["recent", "oldest"],
  defaultValue: "recent",
  initialValue: "recent",
}});

function keyEvt(key) {{
  const e = new Event("keydown");
  e.key = key;
  e.preventDefault = () => {{ e._defaultPrevented = true; }};
  e.stopPropagation = () => {{ e._stopped = true; }};
  return e;
}}

// Open via ArrowDown on trigger
ddA.btn.dispatchEvent(keyEvt("ArrowDown"));
if (!ctrlA.isOpen()) throw new Error("Expected dropdown A to open on ArrowDown");
if (ddA.btn.getAttribute("aria-expanded") !== "true") throw new Error("Expected aria-expanded=true");
if (!ddA.chev.classList.contains("rotate-180")) throw new Error("Expected chevron rotate-180");
if (ddA.menu.getAttribute("aria-activedescendant") !== "dd_a_menu-opt-0") {{
  throw new Error("Expected aria-activedescendant to point to first option");
}}
if (doc.activeElement !== ddA.opts[0]) throw new Error("Expected first option to receive focus");
// Viewport clamping check: right=420 > 375-8 should translateX negative, and bottom=798 > 667-8 should flip upward
if (!ddA.menu.style.transform.includes("translateX(-")) {{
  throw new Error("Expected menu to clamp horizontally on narrow 375px viewport, got: " + ddA.menu.style.transform);
}}
if (!ddA.menu.classList.contains("bottom-full")) {{
  throw new Error("Expected menu to flip upward when overflowing bottom edge");
}}

// Navigate with End -> Home -> ArrowDown -> Enter
ddA.menu.dispatchEvent(keyEvt("End"));
if (doc.activeElement !== ddA.opts[2]) throw new Error("Expected End to focus last option");
ddA.menu.dispatchEvent(keyEvt("Home"));
if (doc.activeElement !== ddA.opts[0]) throw new Error("Expected Home to focus first option");
ddA.menu.dispatchEvent(keyEvt("ArrowDown"));
if (doc.activeElement !== ddA.opts[1]) throw new Error("Expected ArrowDown to focus second option");
if (ddA.menu.getAttribute("aria-activedescendant") !== "dd_a_menu-opt-1") {{
  throw new Error("Expected aria-activedescendant to update to opt-1");
}}
ddA.menu.dispatchEvent(keyEvt("Enter"));

if (ctrlA.isOpen()) throw new Error("Expected Enter to close menu");
if (ctrlA.getValue() !== "av1") throw new Error("Expected value to become av1, got " + ctrlA.getValue());
if (ddA.lbl.textContent !== "AV1") throw new Error("Expected trigger label to update to AV1");
if (ddA.hidden.value !== "av1") throw new Error("Expected hidden input to sync to av1");
if (ddA.opts[1].getAttribute("aria-selected") !== "true") throw new Error("Expected opt 1 aria-selected=true");
if (ddA.opts[1].querySelector(".ion-md-checkmark").classList.contains("hidden")) {{
  throw new Error("Expected active option checkmark to be visible");
}}
if (!ddA.opts[0].querySelector(".ion-md-checkmark").classList.contains("hidden")) {{
  throw new Error("Expected inactive option checkmark to be hidden");
}}
if (doc.activeElement !== ddA.btn) throw new Error("Expected focus to return to trigger after selection");
if (changes.length !== 1 || changes[0] !== "av1") throw new Error("Expected onChange('av1')");

// Open via Space, close via Escape returns focus to trigger
ddA.btn.dispatchEvent(keyEvt(" "));
if (!ctrlA.isOpen()) throw new Error("Expected Space to open menu");
ddA.menu.dispatchEvent(keyEvt("Escape"));
if (ctrlA.isOpen()) throw new Error("Expected Escape to close menu");
if (doc.activeElement !== ddA.btn) throw new Error("Expected Escape to return focus to trigger");

// Single open menu coordination: opening B closes A
ctrlA.open();
if (!ctrlA.isOpen()) throw new Error("Expected A open");
ctrlB.open();
if (ctrlA.isOpen()) throw new Error("Expected opening B to close A");
if (!ctrlB.isOpen()) throw new Error("Expected B open");

// Tab closes menu cleanly without preventing default
const tabEvt = keyEvt("Tab");
ddB.menu.dispatchEvent(tabEvt);
if (ctrlB.isOpen()) throw new Error("Expected Tab to close menu");
if (tabEvt._defaultPrevented) throw new Error("Expected Tab not to preventDefault");

// Click outside closes menu
ctrlA.open();
const outsideClick = new Event("click");
Object.defineProperty(outsideClick, "target", {{ value: new MockEl("div") }});
doc.dispatchEvent(outsideClick);
if (ctrlA.isOpen()) throw new Error("Expected outside click to close menu");
"""
        assert_node_script(self, test_script)

    def test_helpers_init_auto_m3_dropdowns_nav_handler(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const doc = new EventTarget();
doc.activeElement = null;
doc.cookie = "";
doc.body = new MockEl("body");
doc.createElement = (tag) => new MockEl(tag);
doc.getElementById = () => null;
doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

const assigned = [];
globalThis.document = doc;
globalThis.window = {{
  innerWidth: 1024,
  innerHeight: 768,
  location: {{
    protocol: "http:",
    assign(url) {{
      assigned.push(url);
    }},
  }},
}};
globalThis.location = globalThis.window.location;

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));

const root = new MockEl("div", {{ id: "space-sort-dropdown" }});
root.setAttribute("data-m3-dropdown", "1");
root.setAttribute("data-m3-dropdown-auto", "1");
root.setAttribute("data-m3-dropdown-nav", "1");
root.dataset.m3DropdownNav = "1";

const btn = new MockEl("button", {{ id: "space-sort-dropdown_btn" }});
btn.setAttribute("data-m3-dropdown-trigger", "");
btn.setAttribute("aria-haspopup", "listbox");
btn.setAttribute("aria-expanded", "false");
const lbl = new MockEl("span", {{ id: "space-sort-dropdown_label" }});
lbl.setAttribute("data-m3-dropdown-label", "");
btn.appendChild(lbl);
root.appendChild(btn);

const menu = new MockEl("div", {{ id: "space-sort-dropdown_menu", classes: ["hidden", "top-full", "mt-2"] }});
menu.setAttribute("data-m3-dropdown-menu", "");
menu.setAttribute("role", "listbox");

const rawItems = [
  ["/space/12345", "Latest"],
  ["/space/12345?order=click", "Most played"],
  ["\\n    /space/12345?order=stow", "Most favorited"],
  ["//evil.example/phish", "Unsafe"],
];
const opts = rawItems.map(([val, text], idx) => {{
  const opt = new MockEl("button", {{ id: "space-sort-dropdown_menu-opt-" + idx }});
  opt.setAttribute("role", "option");
  opt.setAttribute("aria-selected", idx === 0 ? "true" : "false");
  opt.setAttribute("data-m3-option-value", val);
  const span = new MockEl("span");
  span.setAttribute("data-m3-option-label", "");
  span.textContent = text;
  opt.appendChild(span);
  menu.appendChild(opt);
  return opt;
}});
root.appendChild(menu);
doc.body.appendChild(root);

window.helpers.initAutoM3Dropdowns(doc);

const clickBtn = new Event("click");
clickBtn.stopPropagation = () => {{}};
btn.dispatchEvent(clickBtn);
if (menu.classList.contains("hidden")) throw new Error("Expected trigger click to open menu");

const clickOpt1 = new Event("click");
clickOpt1.stopPropagation = () => {{}};
Object.defineProperty(clickOpt1, "target", {{ value: opts[1] }});
menu.dispatchEvent(clickOpt1);
if (assigned.length !== 1 || assigned[0] !== "/space/12345?order=click") {{
  throw new Error("Expected click on Most played to navigate, got: " + JSON.stringify(assigned));
}}

function keyEvt(key) {{
  const e = new Event("keydown");
  e.key = key;
  e.preventDefault = () => {{}};
  e.stopPropagation = () => {{}};
  return e;
}}
btn.dispatchEvent(keyEvt("ArrowDown"));
menu.dispatchEvent(keyEvt("ArrowDown"));
menu.dispatchEvent(keyEvt("Enter"));
if (assigned.length !== 2 || assigned[1] !== "/space/12345?order=stow") {{
  throw new Error("Expected trimmed navigation on stow option, got: " + JSON.stringify(assigned));
}}

btn.dispatchEvent(keyEvt("ArrowDown"));
menu.dispatchEvent(keyEvt("End"));
menu.dispatchEvent(keyEvt("Enter"));
if (assigned.length !== 2) {{
  throw new Error("Expected protocol-relative URL to be rejected, got: " + JSON.stringify(assigned));
}}
"""
        assert_node_script(self, test_script)

    def test_download_js_uses_m3_listbox_dropdowns(self):
        text = DOWNLOAD_JS.read_text(encoding="utf-8")
        self.assertIn("dataset.dlDropdown", text)
        self.assertIn('setAttribute("aria-haspopup", "listbox")', text)
        self.assertIn('setAttribute("role", "listbox")', text)
        self.assertIn('setAttribute("role", "option")', text)
        self.assertIn('setAttribute("data-m3-option-value"', text)
        self.assertIn('setAttribute("data-m3-option-label"', text)
        self.assertIn("ion-md-checkmark", text)
        self.assertIn("ion-ios-arrow-down", text)
        self.assertIn("window.helpers.initM3Dropdown", text)
        self.assertIn("window.helpers.bindModalDialog", text)
        self.assertIn("window.helpers.closeAllM3Dropdowns", text)
        for removed in (
            "bindDropdownEvents",
            "getDropdownOptions",
            "getSelectedDropdownIndex",
            "focusDropdownOption",
            "setDropdownOpen",
            "closeAllDropdowns",
            "getOpenDropdownField",
            "openDropdownField",
            "toggleDropdownField",
        ):
            self.assertNotIn(removed, text)
        self.assertIsNone(re.search(r'createElement\(["\']select["\']\)', text))

    def test_download_sheet_delegates_dropdown_and_modal_behavior(self):
        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

class MockEl extends EventTarget {{
  constructor(tag = "div") {{
    super();
    this.tagName = tag.toUpperCase();
    this.id = "";
    this.type = "";
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{}};
    this.textContent = "";
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.className = "";
    this.children = [];
    this.parentNode = null;
    this.isConnected = true;
    this.offsetParent = {{}};
    this._rect = {{ left: 100, right: 300, top: 100, bottom: 300, height: 200, width: 200 }};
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
    Object.defineProperty(this, "innerHTML", {{
      get() {{ return ""; }},
      set(val) {{
        if (val === "") {{
          this.children.forEach((c) => {{ c.parentNode = null; }});
          this.children = [];
        }}
      }},
    }});
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.has(k) ? this.attrs.get(k) : null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  appendChild(child) {{
    child.parentNode = this;
    this.children.push(child);
    return child;
  }}
  append(...children) {{
    children.forEach((c) => this.appendChild(c));
  }}
  contains(node) {{
    if (node === this) return true;
    return this.children.some((c) => c.contains(node));
  }}
  focus() {{ doc.activeElement = this; }}
  getBoundingClientRect() {{
    const m = (this.style.transform || "").match(/translateX\\((-?\\d+(?:\\.\\d+)?)px\\)/);
    const dx = m ? parseFloat(m[1]) : 0;
    return {{
      left: this._rect.left + dx,
      right: this._rect.right + dx,
      top: this._rect.top,
      bottom: this._rect.bottom,
      height: this._rect.height,
      width: this._rect.width,
    }};
  }}
  closest(sel) {{
    let cur = this;
    while (cur) {{
      if (sel === '[role="option"]' && cur.getAttribute("role") === "option") return cur;
      if (sel === ".hidden" && cur.classList.contains("hidden")) return cur;
      cur = cur.parentNode;
    }}
    return null;
  }}
  _matches(sel) {{
    if (sel === '[role="option"]') return this.getAttribute("role") === "option";
    if (sel === ".ion-md-checkmark") return this.classList.contains("ion-md-checkmark");
    if (sel === "[data-m3-option-label]") return this.attrs.has("data-m3-option-label");
    if (sel === "span") return this.tagName === "SPAN";
    if (sel.includes("button:not([disabled])")) {{
      if (this.disabled) return false;
      if (this.tagName === "A") return Boolean(this.href || this.attrs.has("href"));
      if (this.tagName === "BUTTON" || this.tagName === "INPUT" || this.tagName === "SELECT" || this.tagName === "TEXTAREA") return true;
      const ti = this.getAttribute("tabindex");
      return ti !== null && ti !== "-1";
    }}
    return false;
  }}
  querySelectorAll(sel) {{
    const out = [];
    const walk = (n) => {{
      for (const c of n.children) {{
        if (c._matches(sel)) out.push(c);
        walk(c);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelector(sel) {{
    return this.querySelectorAll(sel)[0] || null;
  }}
}}

const doc = new EventTarget();
doc.activeElement = null;
doc.cookie = "";
doc.body = new MockEl("body");
doc.createElement = (tag) => new MockEl(tag);
doc.getElementById = (id) => {{
  const walk = (n) => {{
    if (n.id === id) return n;
    for (const c of n.children) {{
      const found = walk(c);
      if (found) return found;
    }}
    return null;
  }};
  return walk(doc.body);
}};

globalThis.document = doc;
globalThis.window = Object.assign(new EventTarget(), {{ innerWidth: 375, innerHeight: 667 }});
globalThis.location = {{ protocol: "http:" }};
globalThis.I18n = {{ t: (s) => s }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"));
globalThis.helpers = window.helpers;
eval(fs.readFileSync({str(DOWNLOAD_JS)!r}, "utf8"));

const openerBtn = new MockEl("button");
openerBtn.id = "dl-opener";
doc.body.appendChild(openerBtn);

const form = new MockEl("form");
form.id = "dl-form";
form.dataset.title = "Sample Video";
form.action = "/download/start";
doc.body.appendChild(form);

window.MikuDownload.setOptions({{
  videos: [
    {{ id: 80, codecid: 7, height: 1080, fps: 60, bandwidth: 4200000, codec_label: "AVC", size_bytes: 52428800 }},
    {{ id: 64, codecid: 7, height: 720, fps: 30, bandwidth: 2100000, codec_label: "AVC", size_bytes: 26214400 }},
  ],
  audios: [
    {{ id: 30280, codecid: 0, bandwidth: 192000, codec_label: "AAC", container: "m4a", size_bytes: 3145728 }},
    {{ id: 30216, codecid: 0, bandwidth: 64000, codec_label: "AAC", container: "m4a", size_bytes: 1048576 }},
  ],
  progressive: [],
}});
window.MikuDownload.attach(form);

openerBtn.focus();
const submitEvt = new Event("submit", {{ cancelable: true }});
form.dispatchEvent(submitEvt);

const backdrop = doc.getElementById("miku-dl-backdrop");
const videoTrigger = doc.getElementById("miku-dl-video-select");
const videoMenu = doc.getElementById("miku-dl-video-select-menu");
const audioTrigger = doc.getElementById("miku-dl-audio-select");
const audioMenu = doc.getElementById("miku-dl-audio-select-menu");
if (!backdrop || backdrop.classList.contains("hidden")) {{
  throw new Error("Expected download sheet to open");
}}

function keyEvt(key, extra = {{}}) {{
  const e = new Event("keydown", {{ cancelable: true }});
  e.key = key;
  Object.assign(e, extra);
  e.preventDefault = () => {{ e._defaultPrevented = true; }};
  e.stopPropagation = () => {{ e._stopped = true; }};
  return e;
}}

// Open video dropdown via ArrowDown and pick 720p with End + Enter
videoTrigger.dispatchEvent(keyEvt("ArrowDown"));
if (videoMenu.classList.contains("hidden")) throw new Error("Expected video menu to open");
if (videoTrigger.getAttribute("aria-expanded") !== "true") throw new Error("Expected aria-expanded=true");
if (videoMenu.getAttribute("aria-activedescendant") !== "miku-dl-video-select-opt-1") {{
  throw new Error("Expected aria-activedescendant on recommended 1080p option, got " + videoMenu.getAttribute("aria-activedescendant"));
}}
videoMenu.dispatchEvent(keyEvt("End"));
if (videoMenu.getAttribute("aria-activedescendant") !== "miku-dl-video-select-opt-2") {{
  throw new Error("Expected End to move aria-activedescendant to 720p option");
}}
videoMenu.dispatchEvent(keyEvt("Enter"));
if (!videoMenu.classList.contains("hidden")) throw new Error("Expected Enter to close video menu");
if (doc.activeElement !== videoTrigger) throw new Error("Expected focus to return to video trigger");
if (videoTrigger.children[0].children[0].textContent !== "720p") {{
  throw new Error("Expected video primaryText to update to 720p, got " + videoTrigger.children[0].children[0].textContent);
}}
if (!videoTrigger.children[0].children[1].textContent.includes("2100 kbps")) {{
  throw new Error("Expected video subText to update for 720p");
}}

// Pressing Escape on document while audio dropdown is open closes only the dropdown
audioTrigger.dispatchEvent(keyEvt("ArrowDown"));
if (audioMenu.classList.contains("hidden")) throw new Error("Expected audio menu to open");
doc.dispatchEvent(keyEvt("Escape"));
if (!audioMenu.classList.contains("hidden")) throw new Error("Expected Escape to close audio menu");
if (backdrop.classList.contains("hidden")) throw new Error("Expected sheet to remain open when Escape closes dropdown");
if (doc.activeElement !== audioTrigger) throw new Error("Expected focus to return to audio trigger");

// Tab focus trapping excludes hidden controls and role="option" buttons
const focusables = window.helpers.getFocusableElements(backdrop.children[0]);
if (!focusables.length) throw new Error("Expected focusable controls in download sheet");
if (focusables.some((el) => el.getAttribute("role") === "option")) {{
  throw new Error("Expected role=option buttons to be excluded from modal Tab cycle");
}}
focusables[focusables.length - 1].focus();
doc.dispatchEvent(keyEvt("Tab"));
if (doc.activeElement !== focusables[0]) throw new Error("Expected Tab on last control to wrap to first");
doc.dispatchEvent(keyEvt("Tab", {{ shiftKey: true }}));
if (doc.activeElement !== focusables[focusables.length - 1]) {{
  throw new Error("Expected Shift+Tab on first control to wrap to last");
}}

// Pressing Escape with no open dropdown closes the sheet and restores focus
doc.dispatchEvent(keyEvt("Escape"));
if (!backdrop.classList.contains("hidden")) throw new Error("Expected Escape to close sheet");
if (doc.activeElement !== openerBtn) throw new Error("Expected focus to restore to opener");

// Backdrop click dismissal
form.dispatchEvent(new Event("submit", {{ cancelable: true }}));
if (backdrop.classList.contains("hidden")) throw new Error("Expected sheet to re-open");
const bgClick = new Event("click");
Object.defineProperty(bgClick, "target", {{ value: backdrop }});
backdrop.dispatchEvent(bgClick);
if (!backdrop.classList.contains("hidden")) throw new Error("Expected backdrop click to close sheet");
"""
        assert_node_script(self, test_script)

    def test_batch4_dropdown_placeholder_mode_reselect_and_clipping_flip(self):
        helpers_js = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
        reader_js = ROOT / "static" / "themes" / "modern" / "js" / "reader.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const scrollContainer = new MockEl("div");
scrollContainer.style.overflowY = "auto";
scrollContainer.getBoundingClientRect = () => ({{ top: 100, bottom: 260, left: 0, right: 400, height: 160, width: 400 }});

const dd = new MockEl("div");
dd.setAttribute("data-m3-dropdown", "");
dd.setAttribute("data-m3-allow-placeholder", "1");
const trigger = new MockEl("button");
trigger.setAttribute("data-m3-dropdown-trigger", "");
trigger.getBoundingClientRect = () => ({{ top: 220, bottom: 252, left: 20, right: 180, height: 32, width: 160 }});
const label = new MockEl("span");
label.setAttribute("data-m3-dropdown-label", "");
label.textContent = "Jump to section";
trigger.appendChild(label);
const menu = new MockEl("div");
menu.setAttribute("data-m3-dropdown-menu", "");
menu.classList.add("hidden");
menu.getBoundingClientRect = () => ({{ top: 252, bottom: 392, left: 20, right: 180, width: 160, height: 140 }});

const opt1 = new MockEl("button");
opt1.setAttribute("role", "option");
opt1.setAttribute("data-m3-option", "");
opt1.setAttribute("data-m3-option-value", "sec-1");
opt1.setAttribute("aria-selected", "false");
opt1.textContent = "Section 1";
const opt2 = new MockEl("button");
opt2.setAttribute("role", "option");
opt2.setAttribute("data-m3-option", "");
opt2.setAttribute("data-m3-option-value", "sec-2");
opt2.setAttribute("aria-selected", "false");
opt2.textContent = "Section 2";
menu.appendChild(opt1);
menu.appendChild(opt2);
dd.appendChild(trigger);
dd.appendChild(menu);
scrollContainer.appendChild(dd);
body.appendChild(scrollContainer);

const doc = Object.assign(new EventTarget(), {{
  body,
  documentElement: new MockEl("html"),
  activeElement: null,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
MockEl.prototype.focus = function () {{ doc.activeElement = this; }};

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  innerWidth: 1280,
  innerHeight: 800,
  getComputedStyle: (el) => ({{
    overflowY: el === scrollContainer ? "auto" : "visible",
    overflow: el === scrollContainer ? "auto" : "visible",
  }}),
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("m3_dropdown.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(helpers_js.with_name("modal_overlay.js"))!r}, "utf8"), ctx);

const changes = [];
const api = win.helpers.initM3Dropdown({{
  dropdown: dd,
  onChange: (val) => changes.push(val),
}});

// 1. Placeholder mode preserves trigger label and aria-selected=false
assert.strictEqual(label.textContent, "Jump to section", "Placeholder label must be preserved");
assert.strictEqual(opt1.getAttribute("aria-selected"), "false");
assert.strictEqual(opt2.getAttribute("aria-selected"), "false");

// 2. Opening focuses first option without selecting it, and clips/flips upward inside scrollContainer
trigger.dispatchEvent(new Event("click"));
assert.strictEqual(doc.activeElement, opt1, "Opening placeholder dropdown should focus first option");
assert.strictEqual(opt1.getAttribute("aria-selected"), "false", "Opening must not auto-select first option");
assert.strictEqual(menu.classList.contains("bottom-full"), true, "Clipped dropdown should flip upward when spaceAbove > spaceBelow");
assert.strictEqual(menu.style.maxHeight, "112px", "maxHeight should clamp to spaceAbove (220 - 100 - 8)");

// 3. Selecting opt1 fires onChange once; re-selecting opt1 is suppressed by default
const clickOpt1 = new Event("click", {{ bubbles: true }});
Object.defineProperty(clickOpt1, "target", {{ value: opt1 }});
menu.dispatchEvent(clickOpt1);
assert.deepStrictEqual(changes, ["sec-1"]);
assert.strictEqual(menu.style.maxHeight, "", "Closing dropdown must reset menu.style.maxHeight");

trigger.dispatchEvent(new Event("click"));
const clickOpt1Again = new Event("click", {{ bubbles: true }});
Object.defineProperty(clickOpt1Again, "target", {{ value: opt1 }});
menu.dispatchEvent(clickOpt1Again);
assert.deepStrictEqual(changes, ["sec-1"], "Re-selecting same value must not fire onChange unless fireOnReselect=true");

// 4. fireOnReselect=true fires onChange on same-value re-selection
const dd2 = new MockEl("div");
const t2 = new MockEl("button"); t2.setAttribute("data-m3-dropdown-trigger", "");
const m2 = new MockEl("div"); m2.setAttribute("data-m3-dropdown-menu", ""); m2.classList.add("hidden");
const o2 = new MockEl("button"); o2.setAttribute("role", "option"); o2.setAttribute("data-m3-option", ""); o2.setAttribute("data-m3-option-value", "h1"); o2.setAttribute("aria-selected", "false");
m2.appendChild(o2); dd2.appendChild(t2); dd2.appendChild(m2); body.appendChild(dd2);
const reselectChanges = [];
win.helpers.initM3Dropdown({{
  dropdown: dd2,
  allowPlaceholder: true,
  fireOnReselect: true,
  onChange: (val) => reselectChanges.push(val),
}});
t2.dispatchEvent(new Event("click"));
const c1 = new Event("click", {{ bubbles: true }}); Object.defineProperty(c1, "target", {{ value: o2 }}); m2.dispatchEvent(c1);
t2.dispatchEvent(new Event("click"));
const c2 = new Event("click", {{ bubbles: true }}); Object.defineProperty(c2, "target", {{ value: o2 }}); m2.dispatchEvent(c2);
assert.deepStrictEqual(reselectChanges, ["h1", "h1"], "fireOnReselect=true must fire onChange on repeat selection");
"""
        assert_node_script(self, script)
        reader_src = reader_js.read_text(encoding="utf-8")
        self.assertIn("allowPlaceholder: true", reader_src)
        self.assertIn("fireOnReselect: true", reader_src)

    def test_dropdown_vertical_scroll_clamp_and_sticky_header_offset(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const header = new MockEl("header", {{ rect: {{ top: 0, bottom: 64, left: 0, right: 1280, width: 1280, height: 64 }} }});
const dd = new MockEl("div");
const trigger = new MockEl("button", {{ rect: {{ top: 200, bottom: 240, left: 100, right: 260, width: 160, height: 40 }} }});
trigger.setAttribute("data-m3-dropdown-trigger", "");
const menu = new MockEl("div");
menu.setAttribute("data-m3-dropdown-menu", "");
menu.classList.add("hidden");
menu.scrollHeight = 400;
menu.getBoundingClientRect = () => ({{ top: 240, bottom: 640, left: 100, right: 260, width: 160, height: 400 }});
const opt = new MockEl("button");
opt.setAttribute("role", "option");
opt.setAttribute("data-m3-option", "");
opt.setAttribute("data-m3-option-value", "a");
menu.appendChild(opt);
dd.appendChild(trigger);
dd.appendChild(menu);
body.appendChild(header);
body.appendChild(dd);

const doc = Object.assign(new EventTarget(), {{
  body,
  activeElement: null,
  documentElement: new MockEl("html"),
  createElement: (t) => new MockEl(t),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
MockEl.prototype.focus = function () {{ doc.activeElement = this; }};

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  innerWidth: 1280,
  innerHeight: 350,
  getComputedStyle: (el) => ({{
    position: el === header ? "sticky" : "static",
    overflowY: "visible",
    overflow: "visible",
  }}),
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("modal_overlay.js"))!r}, "utf8"), ctx);

win.helpers.initM3Dropdown({{ dropdown: dd }});
trigger.dispatchEvent(new Event("click"));

assert.strictEqual(menu.classList.contains("bottom-full"), true);
assert.strictEqual(menu.style.maxHeight, "128px");
assert.strictEqual(menu.style.overflowY, "auto");
assert.strictEqual(menu.style.overscrollBehavior, "contain");

trigger.dispatchEvent(new Event("click"));
assert.strictEqual(menu.style.maxHeight, "");
assert.strictEqual(menu.style.overflowY, "");
assert.strictEqual(menu.style.overscrollBehavior, "");
"""
        assert_node_script(self, script)

    def test_deferred_m3_dropdown_self_init_after_themes_on_search_toolbar(self):
        themes_js = MODERN_JS / "themes.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const htmlEl = new MockEl("html");

function buildNavDropdown(id, items) {{
  const root = new MockEl("div", {{ id }});
  root.setAttribute("data-m3-dropdown", "1");
  root.setAttribute("data-m3-dropdown-auto", "1");
  root.setAttribute("data-m3-dropdown-nav", "1");
  root.dataset.m3DropdownNav = "1";

  const btn = new MockEl("button", {{ id: id + "_btn" }});
  btn.setAttribute("data-m3-dropdown-trigger", "");
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  const lbl = new MockEl("span", {{ id: id + "_label" }});
  lbl.setAttribute("data-m3-dropdown-label", "");
  lbl.textContent = items[0][1];
  btn.appendChild(lbl);
  root.appendChild(btn);

  const menu = new MockEl("div", {{ id: id + "_menu", classes: ["hidden", "top-full", "mt-2"] }});
  menu.setAttribute("data-m3-dropdown-menu", "");
  menu.setAttribute("role", "listbox");
  const opts = items.map(([val, text], idx) => {{
    const opt = new MockEl("button", {{ id: id + "_menu-opt-" + idx }});
    opt.setAttribute("role", "option");
    opt.setAttribute("aria-selected", idx === 0 ? "true" : "false");
    opt.setAttribute("data-m3-option-value", val);
    const span = new MockEl("span");
    span.setAttribute("data-m3-option-label", "");
    span.textContent = text;
    opt.appendChild(span);
    menu.appendChild(opt);
    return opt;
  }});
  root.appendChild(menu);
  return {{ root, btn, lbl, menu, opts }};
}}

const sortDd = buildNavDropdown("search-sort-dropdown", [
  ["/search?q=miku&t=video&sort=rank", "Comprehensive"],
  ["/search?q=miku&t=video&sort=pubdate", "Newest"],
]);
body.appendChild(sortDd.root);

const filterBtn = new MockEl("button", {{ id: "search-filters-toggle" }});
filterBtn.setAttribute("data-collapse-toggle", "search-filters-drawer");
filterBtn.setAttribute("aria-expanded", "false");
filterBtn.setAttribute("aria-controls", "search-filters-drawer");
body.appendChild(filterBtn);

const filterDrawer = new MockEl("div", {{ id: "search-filters-drawer", classes: ["hidden"] }});
const durDd = buildNavDropdown("search-filter-duration", [
  ["/search?q=miku&t=video", "All durations"],
  ["/search?q=miku&t=video&duration=1", "Under 10 min"],
]);
filterDrawer.appendChild(durDd.root);
body.appendChild(filterDrawer);

const doc = Object.assign(new EventTarget(), {{
  readyState: "interactive",
  body,
  documentElement: htmlEl,
  cookie: "",
  activeElement: null,
  createElement: (t) => new MockEl(t),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
MockEl.prototype.focus = function () {{ doc.activeElement = this; }};

const assigned = [];
const loc = {{
  protocol: "http:",
  href: "http://localhost/search?q=miku&t=video",
  assign(url) {{ assigned.push(url); }},
}};
const win = Object.assign(new EventTarget(), {{
  document: doc,
  location: loc,
  Element: MockEl,
  Event,
  CSS: {{ supports: () => true }},
  matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  innerWidth: 1280,
  innerHeight: 800,
  requestAnimationFrame: (cb) => cb(),
}});
win.addEventListener = win.addEventListener.bind(win);
win.removeEventListener = win.removeEventListener.bind(win);
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(themes_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"), ctx);

sortDd.btn.dispatchEvent(new Event("click"));
assert.strictEqual(sortDd.menu.classList.contains("hidden"), false, "Sort by dropdown should open on click");
assert.strictEqual(sortDd.btn.getAttribute("aria-expanded"), "true");

const optClick = new Event("click", {{ bubbles: true }});
Object.defineProperty(optClick, "target", {{ value: sortDd.opts[1] }});
sortDd.menu.dispatchEvent(optClick);
assert.strictEqual(sortDd.menu.classList.contains("hidden"), true, "Sort by dropdown should close after selection");
assert.strictEqual(sortDd.lbl.textContent, "Newest");
assert.deepStrictEqual(assigned, ["/search?q=miku&t=video&sort=pubdate"]);

filterBtn.dispatchEvent(new Event("click"));
assert.strictEqual(filterDrawer.classList.contains("hidden"), false, "Filters button should open drawer");
assert.strictEqual(filterBtn.getAttribute("aria-expanded"), "true");

durDd.btn.dispatchEvent(new Event("click"));
assert.strictEqual(durDd.menu.classList.contains("hidden"), false, "Duration filter dropdown should open");
const durClick = new Event("click", {{ bubbles: true }});
Object.defineProperty(durClick, "target", {{ value: durDd.opts[1] }});
durDd.menu.dispatchEvent(durClick);
assert.deepStrictEqual(assigned, [
  "/search?q=miku&t=video&sort=pubdate",
  "/search?q=miku&t=video&duration=1",
]);

filterBtn.dispatchEvent(new Event("click"));
assert.strictEqual(filterDrawer.classList.contains("hidden"), true, "Filters button should close drawer on second click");
assert.strictEqual(filterBtn.getAttribute("aria-expanded"), "false");
"""
        assert_node_script(self, script)

    def test_deferred_playlist_toolbar_self_init_after_m3_dropdown(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const pl = new MockEl("div");
pl.setAttribute("data-playlist-content", "");
const reverseBtn = new MockEl("button");
reverseBtn.setAttribute("data-playlist-reverse", "");
reverseBtn.setAttribute("aria-pressed", "false");
const list = new MockEl("div");
list.setAttribute("data-playlist-list", "");
const item1 = new MockEl("a", {{ id: "p1" }});
item1.setAttribute("data-playlist-item", "");
const item2 = new MockEl("a", {{ id: "p2" }});
item2.setAttribute("data-playlist-item", "");
list.appendChild(item1);
list.appendChild(item2);
pl.appendChild(reverseBtn);
pl.appendChild(list);
body.appendChild(pl);

const doc = Object.assign(new EventTarget(), {{
  readyState: "interactive",
  body,
  documentElement: new MockEl("html"),
  createElement: (t) => new MockEl(t),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  innerWidth: 1280,
  innerHeight: 800,
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("playlist_toolbar.js"))!r}, "utf8"), ctx);

reverseBtn.dispatchEvent(new Event("click"));
assert.strictEqual(reverseBtn.getAttribute("aria-pressed"), "true");
assert.deepStrictEqual(list.children.map((c) => c.id), ["p2", "p1"]);
"""
        assert_node_script(self, script)

    def test_deferred_m3_dropdown_self_init_after_themes_on_bangumi_index(self):
        themes_js = MODERN_JS / "themes.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const htmlEl = new MockEl("html");

function buildFormDropdown(id, btnId, labelId, menuId, inputName, optionAttr, items, initialVal) {{
  const root = new MockEl("div", {{ id }});
  root.setAttribute("data-m3-dropdown", "1");
  root.setAttribute("data-m3-dropdown-auto", "1");
  root.setAttribute("data-m3-option-attr", optionAttr);
  root.dataset.m3OptionAttr = optionAttr;

  const hidden = new MockEl("input");
  hidden.setAttribute("type", "hidden");
  hidden.setAttribute("name", inputName);
  hidden.setAttribute("data-m3-dropdown-input", "");
  hidden.value = initialVal;
  root.appendChild(hidden);

  const btn = new MockEl("button", {{ id: btnId }});
  btn.setAttribute("data-m3-dropdown-trigger", "");
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  const lbl = new MockEl("span", {{ id: labelId }});
  lbl.setAttribute("data-m3-dropdown-label", "");
  const initialOpt = items.find(([v]) => v === initialVal) || items[0];
  lbl.textContent = initialOpt[1];
  btn.appendChild(lbl);
  root.appendChild(btn);

  const menu = new MockEl("div", {{ id: menuId, classes: ["hidden", "top-full", "mt-2"] }});
  menu.setAttribute("data-m3-dropdown-menu", "");
  menu.setAttribute("role", "listbox");
  const opts = items.map(([val, text], idx) => {{
    const opt = new MockEl("button", {{ id: menuId + "-opt-" + idx }});
    opt.setAttribute("role", "option");
    opt.setAttribute("aria-selected", val === initialVal ? "true" : "false");
    opt.setAttribute(optionAttr, val);
    opt.setAttribute("data-m3-option-value", val);
    const span = new MockEl("span");
    span.setAttribute("data-m3-option-label", "");
    span.textContent = text;
    opt.appendChild(span);
    menu.appendChild(opt);
    return opt;
  }});
  root.appendChild(menu);
  return {{ root, hidden, btn, lbl, menu, opts }};
}}

const areaDd = buildFormDropdown(
  "bangumi-filter-area-dropdown",
  "bangumi-filter-area",
  "bangumi-filter-area-value-label",
  "bangumi-filter-area-menu",
  "area",
  "data-filter-value",
  [["-1", "All"], ["2", "Japan"], ["3", "USA"]],
  "-1"
);
const orderDd = buildFormDropdown(
  "bangumi-filter-order-dropdown",
  "bangumi-filter-order",
  "bangumi-filter-order-value-label",
  "bangumi-filter-order-menu",
  "order",
  "data-order-value",
  [["3", "Most popular"], ["4", "Top rated"]],
  "3"
);
body.appendChild(areaDd.root);
body.appendChild(orderDd.root);

let areaChangeEvents = 0;
areaDd.hidden.addEventListener("change", () => {{ areaChangeEvents += 1; }});

const doc = Object.assign(new EventTarget(), {{
  readyState: "interactive",
  body,
  documentElement: htmlEl,
  cookie: "",
  activeElement: null,
  createElement: (t) => new MockEl(t),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
MockEl.prototype.focus = function () {{ doc.activeElement = this; }};

const loc = {{ protocol: "http:", href: "http://localhost/bangumi?type=anime" }};
const win = Object.assign(new EventTarget(), {{
  document: doc,
  location: loc,
  Element: MockEl,
  Event,
  CSS: {{ supports: () => true }},
  matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  innerWidth: 1280,
  innerHeight: 800,
  requestAnimationFrame: (cb) => cb(),
}});
win.addEventListener = win.addEventListener.bind(win);
win.removeEventListener = win.removeEventListener.bind(win);
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(themes_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"), ctx);

areaDd.btn.dispatchEvent(new Event("click"));
assert.strictEqual(areaDd.menu.classList.contains("hidden"), false, "Bangumi area dropdown should open");
assert.strictEqual(areaDd.btn.getAttribute("aria-expanded"), "true");

const pickJapan = new Event("click", {{ bubbles: true }});
Object.defineProperty(pickJapan, "target", {{ value: areaDd.opts[1] }});
areaDd.menu.dispatchEvent(pickJapan);
assert.strictEqual(areaDd.menu.classList.contains("hidden"), true);
assert.strictEqual(areaDd.lbl.textContent, "Japan");
assert.strictEqual(areaDd.hidden.value, "2");
assert.strictEqual(areaChangeEvents, 1);

orderDd.btn.dispatchEvent(new Event("click"));
assert.strictEqual(orderDd.menu.classList.contains("hidden"), false, "Bangumi sort dropdown should open");
const pickTopRated = new Event("click", {{ bubbles: true }});
Object.defineProperty(pickTopRated, "target", {{ value: orderDd.opts[1] }});
orderDd.menu.dispatchEvent(pickTopRated);
assert.strictEqual(orderDd.menu.classList.contains("hidden"), true);
assert.strictEqual(orderDd.lbl.textContent, "Top rated");
assert.strictEqual(orderDd.hidden.value, "4");
"""
        assert_node_script(self, script)

    def test_deferred_m3_dropdown_and_bangumi_js_on_bangumi_view(self):
        themes_js = MODERN_JS / "themes.js"
        bangumi_js = MODERN_JS / "bangumi.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const htmlEl = new MockEl("html");

function buildDropdown(id, items, optsCfg = {{}}) {{
  const root = new MockEl("div", {{ id }});
  root.setAttribute("data-m3-dropdown", "1");
  if (optsCfg.autoInit) root.setAttribute("data-m3-dropdown-auto", "1");
  if (optsCfg.nav) {{
    root.setAttribute("data-m3-dropdown-nav", "1");
    root.dataset.m3DropdownNav = "1";
  }}
  const btn = new MockEl("button", {{ id: id + "_btn" }});
  btn.setAttribute("data-m3-dropdown-trigger", "");
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  const lbl = new MockEl("span", {{ id: id + "_label" }});
  lbl.setAttribute("data-m3-dropdown-label", "");
  lbl.textContent = items[0][1];
  btn.appendChild(lbl);
  root.appendChild(btn);

  const menu = new MockEl("div", {{ id: id + "_menu", classes: ["hidden", "top-full", "mt-2"] }});
  menu.setAttribute("data-m3-dropdown-menu", "");
  menu.setAttribute("role", "listbox");
  const opts = items.map(([val, text], idx) => {{
    const opt = new MockEl("button", {{ id: id + "_menu-opt-" + idx }});
    opt.setAttribute("role", "option");
    opt.setAttribute("aria-selected", idx === 0 ? "true" : "false");
    opt.setAttribute("data-m3-option-value", val);
    const span = new MockEl("span");
    span.setAttribute("data-m3-option-label", "");
    span.textContent = text;
    opt.appendChild(span);
    menu.appendChild(opt);
    return opt;
  }});
  root.appendChild(menu);
  return {{ root, btn, lbl, menu, opts }};
}}

const seasonDd = buildDropdown(
  "bangumi-season-switcher",
  [["/bangumi/view/100", "Season 1"], ["/bangumi/view/200", "Season 2"]],
  {{ autoInit: true, nav: true }}
);
body.appendChild(seasonDd.root);

const hub = new MockEl("div", {{ id: "bangumi-hub" }});
const epSortDd = buildDropdown("bangumi-ep-sort", [
  ["asc", "Oldest first"],
  ["desc", "Newest first"],
]);
hub.appendChild(epSortDd.root);

const tab = new MockEl("button", {{ id: "bangumi-tab-main" }});
tab.setAttribute("data-section-tab", "main");
tab.dataset.sectionTab = "main";
hub.appendChild(tab);

const panel = new MockEl("div", {{ id: "bangumi-section-main" }});
panel.setAttribute("data-section-panel", "main");
panel.dataset.sectionPanel = "main";
const grid = new MockEl("div");
grid.setAttribute("data-section-grid", "");
for (let i = 0; i < 2; i++) {{
  const card = new MockEl("div", {{ id: "ep-card-" + (i + 1) }});
  card.setAttribute("data-ep-card", "");
  card.setAttribute("data-ep-index", String(i));
  card.dataset.epIndex = String(i);
  card.dataset.epSearchText = "ep " + (i + 1);
  grid.appendChild(card);
}}
panel.appendChild(grid);
hub.appendChild(panel);
body.appendChild(hub);

const doc = Object.assign(new EventTarget(), {{
  readyState: "interactive",
  body,
  documentElement: htmlEl,
  cookie: "",
  activeElement: null,
  createElement: (t) => new MockEl(t),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
MockEl.prototype.focus = function () {{ doc.activeElement = this; }};

const assigned = [];
const loc = {{
  protocol: "http:",
  href: "http://localhost/bangumi/view/100",
  assign(url) {{ assigned.push(url); }},
}};
const win = Object.assign(new EventTarget(), {{
  document: doc,
  location: loc,
  Element: MockEl,
  Event,
  I18n: {{ t: (s) => s }},
  CSS: {{ supports: () => true }},
  matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  innerWidth: 1280,
  innerHeight: 800,
  requestAnimationFrame: (cb) => cb(),
}});
win.addEventListener = win.addEventListener.bind(win);
win.removeEventListener = win.removeEventListener.bind(win);
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(bangumi_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(themes_js)!r}, "utf8"), ctx);
doc.dispatchEvent(new Event("DOMContentLoaded"));

// 1. Season switcher dropdown (auto_init + nav)
seasonDd.btn.dispatchEvent(new Event("click"));
assert.strictEqual(seasonDd.menu.classList.contains("hidden"), false, "Season switcher should open");
const pickS2 = new Event("click", {{ bubbles: true }});
Object.defineProperty(pickS2, "target", {{ value: seasonDd.opts[1] }});
seasonDd.menu.dispatchEvent(pickS2);
assert.deepStrictEqual(assigned, ["/bangumi/view/200"]);

// 2. Episode sort dropdown (wired by bangumi.js on DOMContentLoaded)
epSortDd.btn.dispatchEvent(new Event("click"));
assert.strictEqual(epSortDd.menu.classList.contains("hidden"), false, "Episode sort dropdown should open");
const pickDesc = new Event("click", {{ bubbles: true }});
Object.defineProperty(pickDesc, "target", {{ value: epSortDd.opts[1] }});
epSortDd.menu.dispatchEvent(pickDesc);
assert.strictEqual(epSortDd.lbl.textContent, "Newest first");
assert.deepStrictEqual(grid.children.map((c) => c.id), ["ep-card-2", "ep-card-1"]);
"""
        assert_node_script(self, script)

    def test_deferred_m3_dropdown_self_init_on_space_author_and_video_season(self):
        themes_js = MODERN_JS / "themes.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const htmlEl = new MockEl("html");

function buildNavDropdown(id, items) {{
  const root = new MockEl("div", {{ id }});
  root.setAttribute("data-m3-dropdown", "1");
  root.setAttribute("data-m3-dropdown-auto", "1");
  root.setAttribute("data-m3-dropdown-nav", "1");
  root.dataset.m3DropdownNav = "1";
  const btn = new MockEl("button", {{ id: id + "_btn" }});
  btn.setAttribute("data-m3-dropdown-trigger", "");
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  const lbl = new MockEl("span", {{ id: id + "_label" }});
  lbl.setAttribute("data-m3-dropdown-label", "");
  lbl.textContent = items[0][1];
  btn.appendChild(lbl);
  root.appendChild(btn);
  const menu = new MockEl("div", {{ id: id + "_menu", classes: ["hidden", "top-full", "mt-2"] }});
  menu.setAttribute("data-m3-dropdown-menu", "");
  menu.setAttribute("role", "listbox");
  const opts = items.map(([val, text], idx) => {{
    const opt = new MockEl("button", {{ id: id + "_menu-opt-" + idx }});
    opt.setAttribute("role", "option");
    opt.setAttribute("aria-selected", idx === 0 ? "true" : "false");
    opt.setAttribute("data-m3-option-value", val);
    const span = new MockEl("span");
    span.setAttribute("data-m3-option-label", "");
    span.textContent = text;
    opt.appendChild(span);
    menu.appendChild(opt);
    return opt;
  }});
  root.appendChild(menu);
  return {{ root, btn, lbl, menu, opts }};
}}

const spaceDd = buildNavDropdown("space-sort-dropdown", [
  ["/space/12345", "Latest"],
  ["/space/12345?order=click", "Most played"],
]);
const authorDd = buildNavDropdown("author-sort-dropdown", [
  ["/author/12345", "Latest"],
  ["/author/12345?sort=view", "Most viewed"],
]);
const videoSeasonDd = buildNavDropdown("video-bangumi-season-switcher", [
  ["/bangumi/view/100", "Season 1"],
  ["/bangumi/view/200", "Season 2"],
]);
body.appendChild(spaceDd.root);
body.appendChild(authorDd.root);
body.appendChild(videoSeasonDd.root);

const doc = Object.assign(new EventTarget(), {{
  readyState: "interactive",
  body,
  documentElement: htmlEl,
  cookie: "",
  activeElement: null,
  createElement: (t) => new MockEl(t),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
MockEl.prototype.focus = function () {{ doc.activeElement = this; }};

const assigned = [];
const loc = {{ protocol: "http:", href: "http://localhost/", assign(url) {{ assigned.push(url); }} }};
const win = Object.assign(new EventTarget(), {{
  document: doc,
  location: loc,
  Element: MockEl,
  Event,
  CSS: {{ supports: () => true }},
  matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  innerWidth: 1280,
  innerHeight: 800,
  requestAnimationFrame: (cb) => cb(),
}});
win.addEventListener = win.addEventListener.bind(win);
win.removeEventListener = win.removeEventListener.bind(win);
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(themes_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(HELPERS_JS.with_name("m3_dropdown.js"))!r}, "utf8"), ctx);

for (const dd of [spaceDd, authorDd, videoSeasonDd]) {{
  dd.btn.dispatchEvent(new Event("click"));
  assert.strictEqual(dd.menu.classList.contains("hidden"), false, dd.root.id + " should open");
  const ev = new Event("click", {{ bubbles: true }});
  Object.defineProperty(ev, "target", {{ value: dd.opts[1] }});
  dd.menu.dispatchEvent(ev);
}}
assert.deepStrictEqual(assigned, [
  "/space/12345?order=click",
  "/author/12345?sort=view",
  "/bangumi/view/200",
]);
"""
        assert_node_script(self, script)

    def test_all_modern_templates_load_required_split_helper_scripts(self):
        for path in sorted(MODERN_TEMPLATES.glob("*.html")):
            text = path.read_text(encoding="utf-8")
            scripts = set(re.findall(r"dist/js/([a-zA-Z0-9_]+)\.min\.js", text))
            name = path.name
            if re.search(
                r"m3_dropdown\(|data-m3-dropdown|search_toolbar\(|data-collapse-toggle",
                text,
            ):
                self.assertIn(
                    "m3_dropdown",
                    scripts,
                    f"{name} uses M3 dropdown/collapse controls without loading m3_dropdown.min.js",
                )
            if "data-playlist-content" in text:
                self.assertIn(
                    "playlist_toolbar",
                    scripts,
                    f"{name} uses data-playlist-content without loading playlist_toolbar.min.js",
                )
            if scripts & {"lightbox", "history_page", "download", "share", "player_ui"}:
                self.assertIn(
                    "modal_overlay",
                    scripts,
                    f"{name} loads modal/overlay consumer without loading modal_overlay.min.js",
                )
            if scripts & {"preferences", "player_ui"}:
                self.assertIn(
                    "danmaku_settings",
                    scripts,
                    f"{name} loads danmaku settings consumer without loading danmaku_settings.min.js",
                )
            if "history_page" in scripts:
                self.assertIn(
                    "scroll_paginator",
                    scripts,
                    f"{name} loads history_page.min.js without loading scroll_paginator.min.js",
                )
