# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent
MODERN_TEMPLATES = ROOT / "templates" / "themes" / "modern"
MODERN_JS = ROOT / "static" / "themes" / "modern" / "js"
HELPERS_JS = MODERN_JS / "_helpers.js"
DOWNLOAD_JS = MODERN_JS / "download.js"


def _find_node() -> str | None:
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    return node_bin


class M3DropdownTemplateTests(unittest.TestCase):
    def setUp(self):
        self.env = Environment(loader=FileSystemLoader(str(ROOT / "templates")))
        self.env.globals["_"] = lambda s: s
        self.env.globals["locale"] = "en"
        self.env.globals["csrf_token"] = "tok"
        self.env.globals["csp_nonce"] = "nonce"
        self.env.globals["asset_version"] = "1"
        self.env.globals["i18n_catalog"] = {}
        self.env.globals["default_accent"] = "#a85383"
        self.env.globals["user_accent"] = ""
        self.env.globals["app_version"] = "test"
        self.env.globals["privacy_enabled"] = False
        self.env.globals["commit_url"] = ""
        self.env.globals["git_commit"] = ""
        self.env.globals["supported_locales"] = [("en", "English")]
        self.env.filters["pic"] = lambda s: s
        self.env.filters["date"] = lambda s: s
        self.env.filters["intsep"] = lambda s: str(s)
        self.env.filters["danmaku_url"] = lambda s: f"/res/danmaku/{s}"
        self.env.filters["subtitle_url"] = lambda s: f"/res/subtitle/{s}"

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
            default_live_backend="mpegts.js",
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


class M3DropdownBehaviorTests(unittest.TestCase):
    def test_helpers_init_m3_dropdown_keyboard_aria_and_positioning(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

class MockClassList {{
  constructor(initial = []) {{
    this._set = new Set(initial);
  }}
  add(...c) {{ c.forEach((x) => this._set.add(x)); }}
  remove(...c) {{ c.forEach((x) => this._set.delete(x)); }}
  toggle(c, force) {{
    if (force === undefined) {{
      if (this._set.has(c)) this._set.delete(c); else this._set.add(c);
    }} else if (force) {{
      this._set.add(c);
    }} else {{
      this._set.delete(c);
    }}
  }}
  contains(c) {{ return this._set.has(c); }}
}}

class MockEl extends EventTarget {{
  constructor(tag = "div", id = "", classes = []) {{
    super();
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{}};
    this.textContent = "";
    this.value = "";
    this.children = [];
    this.parentNode = null;
    this.classList = new MockClassList(classes);
    this._rect = {{ left: 100, right: 300, top: 100, bottom: 300, height: 200, width: 200 }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.has(k) ? this.attrs.get(k) : null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  appendChild(child) {{
    child.parentNode = this;
    this.children.push(child);
    return child;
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
      cur = cur.parentNode;
    }}
    return null;
  }}
  _matches(sel) {{
    if (sel === '[role="option"]') return this.getAttribute("role") === "option";
    if (sel === ".ion-md-checkmark") return this.classList.contains("ion-md-checkmark");
    if (sel === "[data-m3-option-label]") return this.attrs.has("data-m3-option-label");
    if (sel === "[data-m3-dropdown-trigger]") return this.attrs.has("data-m3-dropdown-trigger");
    if (sel === "[data-m3-dropdown-label]") return this.attrs.has("data-m3-dropdown-label");
    if (sel === "[data-m3-dropdown-chevron]") return this.attrs.has("data-m3-dropdown-chevron");
    if (sel === "[data-m3-dropdown-menu]") return this.attrs.has("data-m3-dropdown-menu");
    if (sel === "[data-m3-dropdown-input]") return this.attrs.has("data-m3-dropdown-input");
    if (sel === "span") return this.tagName === "SPAN";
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
doc.getElementById = () => null;
globalThis.document = doc;
globalThis.window = {{ innerWidth: 375, innerHeight: 667 }};
globalThis.location = {{ protocol: "http:" }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));

function buildDropdown(id, items, initialVal) {{
  const root = new MockEl("div", id);
  const hidden = new MockEl("input");
  hidden.setAttribute("data-m3-dropdown-input", "");
  hidden.value = initialVal;
  root.appendChild(hidden);

  const btn = new MockEl("button", id + "_btn");
  btn.setAttribute("data-m3-dropdown-trigger", "");
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  btn._rect = {{ left: 200, right: 360, top: 550, bottom: 590, height: 40, width: 160 }};
  const lbl = new MockEl("span", id + "_label");
  lbl.setAttribute("data-m3-dropdown-label", "");
  const chev = new MockEl("i", id + "_chevron", ["icon", "ion-ios-arrow-down"]);
  chev.setAttribute("data-m3-dropdown-chevron", "");
  btn.appendChild(lbl);
  btn.appendChild(chev);
  root.appendChild(btn);

  const menu = new MockEl("div", id + "_menu", ["hidden", "top-full", "mt-2"]);
  menu.setAttribute("data-m3-dropdown-menu", "");
  menu.setAttribute("role", "listbox");
  menu._rect = {{ left: 200, right: 420, top: 598, bottom: 798, height: 200, width: 220 }};
  const opts = items.map(([val, text], idx) => {{
    const opt = new MockEl("button", id + "_menu-opt-" + idx);
    opt.setAttribute("role", "option");
    opt.setAttribute("aria-selected", val === initialVal ? "true" : "false");
    opt.setAttribute("data-m3-option-value", val);
    const span = new MockEl("span");
    span.setAttribute("data-m3-option-label", "");
    span.textContent = text;
    const check = new MockEl("i", "", ["icon", "ion-md-checkmark", ...(val === initialVal ? [] : ["hidden"])]);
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
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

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
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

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
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
