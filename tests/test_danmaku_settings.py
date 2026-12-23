# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MACROS_HTML = ROOT / "templates" / "macros.html"
PREF_HTML = ROOT / "templates" / "themes" / "modern" / "pref.html"
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
THEMES_JS = ROOT / "static" / "themes" / "modern" / "js" / "themes.js"
DANMAKU_MIN_JS = ROOT / "static" / "danmakujs" / "danmaku.min.js"


def _find_node():
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    return node_bin


class DanmakuPopoverAndBlocklistTests(unittest.TestCase):
    def test_templates_contain_danmaku_settings_and_preferences_blocklist(self):
        macros = MACROS_HTML.read_text(encoding="utf-8")
        self.assertNotIn('id="danmaku-settings-btn"', macros)
        self.assertNotIn('id="danmaku-popover"', macros)
        self.assertIn('id="danmaku-toggle"', macros)
        self.assertIn('id="quality-menu"', macros)
        self.assertIn("data-mobile-danmaku-settings-row", macros)

        player_ui = PLAYER_UI_JS.read_text(encoding="utf-8")
        self.assertIn("danmaku-settings", player_ui)
        self.assertIn("danmaku-opacity-slider", player_ui)
        self.assertIn("data-dm-area", player_ui)
        self.assertIn("data-dm-speed", player_ui)
        self.assertIn("data-dm-size", player_ui)
        self.assertIn("data-dm-type", player_ui)
        self.assertIn("/preferences#danmaku-blocklist", player_ui)

        pref = PREF_HTML.read_text(encoding="utf-8")
        self.assertIn('id="danmaku-blocklist"', pref)
        self.assertIn('id="danmaku-keyword-form"', pref)
        self.assertIn('id="danmaku-keyword-input"', pref)
        self.assertIn('id="danmaku-keyword-list"', pref)
        self.assertIn('id="danmaku-keyword-clear"', pref)

    def test_danmaku_popover_migration_filtering_and_keyboard_a11y(self):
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
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{}};
    this.textContent = "";
    this.value = "";
    this.hidden = false;
    this.inert = false;
    this.children = [];
    this.parentElement = null;
    this.offsetWidth = 320;
    this.offsetHeight = 200;
    this.classList = {{
      _set: new Set(),
      add(...c) {{ c.forEach((x) => this._set.add(x)); }},
      remove(...c) {{ c.forEach((x) => this._set.delete(x)); }},
      toggle(c, force) {{
        if (force === undefined) {{
          if (this._set.has(c)) this._set.delete(c); else this._set.add(c);
        }} else if (force) {{
          this._set.add(c);
        }} else {{
          this._set.delete(c);
        }}
      }},
      contains(c) {{ return this._set.has(c); }},
    }};
  }}
  setAttribute(k, v) {{
    this.attrs.set(k, String(v));
    if (k.startsWith("data-")) {{
      const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[camel] = String(v);
    }}
  }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  focus() {{ document.activeElement = this; }}
  appendChild(child) {{
    if (child && child.isFragment) {{
      child.children.forEach((c) => {{
        c.parentElement = this;
        this.children.push(c);
      }});
    }} else if (child) {{
      child.parentElement = this;
      this.children.push(child);
    }}
    return child;
  }}
  _all() {{
    const out = [];
    const walk = (n) => {{
      for (const ch of n.children || []) {{
        out.push(ch);
        walk(ch);
      }}
    }};
    walk(this);
    return out;
  }}
  contains(el) {{ return el === this || this._all().includes(el); }}
  closest(sel) {{
    let cur = this;
    while (cur) {{
      if (sel.includes("[role='menu']") && cur.attrs.get("role") === "menu") return cur;
      if (sel.includes("[role='dialog']") && cur.attrs.get("role") === "dialog") return cur;
      if (sel.includes("input") && cur.tagName === "INPUT") return cur;
      if (sel.includes("button") && cur.tagName === "BUTTON") return cur;
      cur = cur.parentElement;
    }}
    return null;
  }}
  getBoundingClientRect() {{ return {{ left: 0, right: 640, top: 0, bottom: 360, width: 640, height: 360 }}; }}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
  querySelectorAll(sel) {{
    return this._all().filter((el) => {{
      if (sel === "[data-danmaku-settings-body]") return el.dataset.danmakuSettingsBody != null;
      if (sel === "[data-danmaku-settings-value]") return el.hasAttribute("data-danmaku-settings-value");
      if (sel === "[data-danmaku-enabled-switch]") return el.hasAttribute("data-danmaku-enabled-switch");
      if (sel === "[data-danmaku-opacity-slider]") return el.hasAttribute("data-danmaku-opacity-slider");
      if (sel === "[data-danmaku-opacity-value]") return el.hasAttribute("data-danmaku-opacity-value");
      if (sel === "[data-danmaku-keyword-chips]") return el.hasAttribute("data-danmaku-keyword-chips");
      if (sel === "#danmaku-opacity-slider") return el.id === "danmaku-opacity-slider" || el.attrs.get("id") === "danmaku-opacity-slider";
      if (sel === "#danmaku-opacity-value") return el.id === "danmaku-opacity-value" || el.attrs.get("id") === "danmaku-opacity-value";
      if (sel === "#danmaku-settings-keyword-input") return el.id === "danmaku-settings-keyword-input" || el.attrs.get("id") === "danmaku-settings-keyword-input";
      if (sel === "button[data-dm-area]") return el.tagName === "BUTTON" && el.dataset.dmArea != null;
      if (sel === "button[data-danmaku-area]") return el.tagName === "BUTTON" && el.dataset.danmakuArea != null;
      if (sel === "button[data-dm-speed]") return el.tagName === "BUTTON" && el.dataset.dmSpeed != null;
      if (sel === "button[data-danmaku-speed]") return el.tagName === "BUTTON" && el.dataset.danmakuSpeed != null;
      if (sel === "button[data-dm-size]") return el.tagName === "BUTTON" && el.dataset.dmSize != null;
      if (sel === "button[data-danmaku-size]") return el.tagName === "BUTTON" && el.dataset.danmakuSize != null;
      if (sel === "button[data-dm-type]") return el.tagName === "BUTTON" && el.dataset.dmType != null;
      if (sel === "button[data-danmaku-type]") return el.tagName === "BUTTON" && el.dataset.danmakuType != null;
      if (sel === "[data-menu-view]") return el.dataset.menuView != null;
      if (sel === "[data-menu-view]:not([hidden])") return el.dataset.menuView != null && !el.hidden;
      if (sel === "button:not(:disabled)") return el.tagName === "BUTTON" && !el.disabled;
      if (sel === "button, input, a") return ["BUTTON", "INPUT", "A"].includes(el.tagName);
      return false;
    }});
  }}
}}

const store = new Map([["miku_danmaku_size", "1.25"]]);
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
}};

const doc = new EventTarget();
doc.getElementById = () => null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ isFragment: true, children: [], appendChild(c) {{ this.children.push(c); }} }});
doc.fullscreenElement = null;
doc.pictureInPictureEnabled = false;
globalThis.document = doc;
globalThis.Element = MockEl;
globalThis.window = Object.assign(new EventTarget(), {{
  I18n: {{ t: (k) => k }},
  getComputedStyle: () => ({{ paddingTop: "6px", paddingBottom: "6px" }}),
}});

const root = new MockEl("div");
const bottomBar = new MockEl("div");
const scrubber = new MockEl("div");
scrubber.getBoundingClientRect = () => ({{ left: 10, right: 630, top: 292, bottom: 312, width: 620, height: 20 }});
const settingsBtn = new MockEl("button");
settingsBtn.getBoundingClientRect = () => ({{ left: 520, right: 560, top: 316, bottom: 356, width: 40, height: 40 }});
const settingsMenu = new MockEl("div");
settingsMenu.setAttribute("role", "menu");
const settingsList = new MockEl("div");
settingsMenu.appendChild(settingsList);

root.appendChild(bottomBar);
root.appendChild(scrubber);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);

const rootMap = {{
  "[data-skin-bottom]": bottomBar,
  "[data-scrubber]": scrubber,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
}};
root.querySelector = (sel) => rootMap[sel] || null;
root.querySelectorAll = () => [];

const video = new MockEl("video");
video.duration = 120;
video.currentTime = 10;
video.paused = true;
video.ended = false;
video.volume = 1;
video.muted = false;
video.buffered = {{ length: 0 }};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});

const migrated = window.MikuPlayerUI.getDanmakuSettings();
if (migrated.size !== "1.25") {{
  throw new Error("Expected legacy miku_danmaku_size '1.25' to migrate, got: " + migrated.size);
}}
if (!store.has("miku_danmaku_settings")) {{
  throw new Error("Expected migrated settings to persist under miku_danmaku_settings");
}}

const clickEvt = () => {{
  const e = new Event("click");
  e.stopPropagation = () => {{}};
  return e;
}};

settingsBtn.dispatchEvent(clickEvt());
if (settingsBtn.getAttribute("aria-expanded") !== "true") {{
  throw new Error("Expected settings menu to open");
}}
const mainView = settingsList.querySelector("[data-menu-view]:not([hidden])");
const dmNavBtn = mainView.querySelectorAll("button:not(:disabled)")[0];
dmNavBtn.dispatchEvent(clickEvt());
const dmView = settingsList.querySelector("[data-menu-view]:not([hidden])");
if (!dmView || dmView.dataset.menuView !== "danmaku-settings") {{
  throw new Error("Expected danmaku-settings submenu to open inside #quality-menu");
}}

const opacitySlider = dmView.querySelector("[data-danmaku-opacity-slider]");
const opacityValue = dmView.querySelector("[data-danmaku-opacity-value]");
const keywordInput = dmView.querySelector("#danmaku-settings-keyword-input");
if (!keywordInput) {{
  throw new Error("Expected #danmaku-settings-keyword-input inside danmaku-settings submenu");
}}
const areaBtns = dmView.querySelectorAll("button[data-dm-area]");
const speedBtns = dmView.querySelectorAll("button[data-dm-speed]");
const typeBtns = dmView.querySelectorAll("button[data-dm-type]");

let dmToggled = false;
window.dm = {{}};
window.toggleDanmaku = () => {{ dmToggled = true; }};
const dKey = new Event("keydown", {{ cancelable: true }});
dKey.key = "d";
Object.defineProperty(dKey, "target", {{ value: opacitySlider }});
doc.dispatchEvent(dKey);
if (dmToggled || dKey.defaultPrevented) {{
  throw new Error("Expected D shortcut to be blocked while focus is inside settings menu");
}}

opacitySlider.focus();
for (const shiftKey of [false, true]) {{
  const tabKey = new Event("keydown", {{ cancelable: true }});
  tabKey.key = "Tab";
  tabKey.shiftKey = shiftKey;
  Object.defineProperty(tabKey, "target", {{ value: opacitySlider }});
  settingsMenu.dispatchEvent(tabKey);
  if (settingsBtn.getAttribute("aria-expanded") !== "true" || tabKey.defaultPrevented) {{
    throw new Error("Expected Tab/Shift+Tab inside danmaku-settings submenu not to close or block settings menu");
  }}
}}

for (const keyName of ["ArrowUp", "ArrowDown"]) {{
  opacitySlider.focus();
  const arrowKey = new Event("keydown", {{ cancelable: true }});
  arrowKey.key = keyName;
  Object.defineProperty(arrowKey, "target", {{ value: opacitySlider }});
  settingsMenu.dispatchEvent(arrowKey);
  if (arrowKey.defaultPrevented || doc.activeElement !== opacitySlider) {{
    throw new Error("Expected " + keyName + " on opacity slider not to be hijacked");
  }}
}}

for (const keyName of ["Home", "End"]) {{
  keywordInput.focus();
  const navKey = new Event("keydown", {{ cancelable: true }});
  navKey.key = keyName;
  Object.defineProperty(navKey, "target", {{ value: keywordInput }});
  settingsMenu.dispatchEvent(navKey);
  if (navKey.defaultPrevented || doc.activeElement !== keywordInput) {{
    throw new Error("Expected " + keyName + " on keyword input not to be hijacked");
  }}
}}

const events = [];
window.MikuPlayerUI.onDanmakuSettingsChange((cfg, reason) => events.push({{ reason, cfg }}));

opacitySlider.value = "65";
opacitySlider.dispatchEvent(new Event("input"));
if (opacityValue.textContent !== "65%" || window.MikuPlayerUI.getDanmakuSettings().opacity !== 65) {{
  throw new Error("Expected opacity update to 65%");
}}

areaBtns[1].dispatchEvent(clickEvt());
if (window.MikuPlayerUI.getDanmakuSettings().area !== 50 || areaBtns[1].getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected display area update to 50%");
}}

speedBtns[2].dispatchEvent(clickEvt());
if (window.MikuPlayerUI.getDanmakuSettings().speed !== "fast" || window.MikuPlayerUI.getDanmakuSpeedPx() !== 216) {{
  throw new Error("Expected scroll speed update to fast (216)");
}}

typeBtns[1].dispatchEvent(clickEvt());
typeBtns[3].dispatchEvent(clickEvt());
const cfg = window.MikuPlayerUI.updateDanmakuSettings({{ keywords: ["Spoiler", "  spam  ", "spoiler"] }}, "filter");
if (cfg.keywords.length !== 2) {{
  throw new Error("Expected deduplicated keywords, got: " + JSON.stringify(cfg.keywords));
}}

if (!window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "hello", mode: "rtl", style: {{ color: "#ffffff" }} }})) {{
  throw new Error("Expected normal white scrolling comment to pass");
}}
if (window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "top msg", mode: "top", style: {{ color: "#ffffff" }} }})) {{
  throw new Error("Expected top comment to be filtered out");
}}
if (window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "pink msg", mode: "rtl", style: {{ color: "#fb7299" }} }})) {{
  throw new Error("Expected colored comment to be filtered out");
}}
if (window.MikuPlayerUI.shouldShowDanmakuComment({{ text: "HUGE SPOILER HERE", mode: "rtl", style: {{ color: "#ffffff" }} }})) {{
  throw new Error("Expected keyword match to be filtered case-insensitively");
}}

const Danmaku = require({str(DANMAKU_MIN_JS)!r});
const dmMedia = new MockEl("video");
dmMedia.paused = true;
dmMedia.currentTime = 0;
window.dm = new Danmaku({{ media: dmMedia, comments: [] }});
window.MikuPlayerUI.applyDanmakuScale(window.dm);
window.dm.emit({{ text: "this is SPAM!", mode: "rtl", style: {{ color: "#ffffff" }} }});
window.dm.emit({{ text: "allowed live comment", mode: "rtl", style: {{ color: "#ffffff" }} }});
if (window.dm.comments.length !== 1 || window.dm.comments[0].text !== "allowed live comment") {{
  throw new Error("Expected wrapped Danmaku.emit to filter blocked live comments, got: " + JSON.stringify(window.dm.comments));
}}

opacitySlider.focus();
const escEvt = new Event("keydown", {{ cancelable: true }});
escEvt.key = "Escape";
Object.defineProperty(escEvt, "target", {{ value: opacitySlider }});
doc.dispatchEvent(escEvt);
if (settingsBtn.getAttribute("aria-expanded") !== "false" || doc.activeElement !== settingsBtn) {{
  throw new Error("Expected Escape to close settings menu and restore focus to trigger button");
}}

settingsBtn.dispatchEvent(clickEvt());
const mainTabEvt = new Event("keydown", {{ cancelable: true }});
mainTabEvt.key = "Tab";
Object.defineProperty(mainTabEvt, "target", {{ value: settingsMenu }});
settingsMenu.dispatchEvent(mainTabEvt);
if (settingsBtn.getAttribute("aria-expanded") !== "false") {{
  throw new Error("Expected Tab on main settings menu view to close settings menu");
}}

window.MikuPlayerUI.destroy();
"""
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_preferences_keyword_blocklist_ui_behavior(self):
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
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{}};
    this.textContent = "";
    this.value = "";
    this.children = [];
    this.classList = {{
      _set: new Set(),
      add(...c) {{ c.forEach((x) => this._set.add(x)); }},
      remove(...c) {{ c.forEach((x) => this._set.delete(x)); }},
      toggle(c, force) {{
        if (force === undefined) {{
          if (this._set.has(c)) this._set.delete(c); else this._set.add(c);
        }} else if (force) {{
          this._set.add(c);
        }} else {{
          this._set.delete(c);
        }}
      }},
      contains(c) {{ return this._set.has(c); }},
    }};
  }}
  get innerHTML() {{ return this._innerHTML || ""; }}
  set innerHTML(v) {{
    this._innerHTML = String(v);
    if (v === "") this.children = [];
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  focus() {{}}
  appendChild(ch) {{ this.children.push(ch); return ch; }}
}}

const store = new Map([["miku_danmaku_settings", JSON.stringify({{ opacity: 75, area: 50, keywords: [] }})]]);
globalThis.localStorage = {{
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
}};

const form = new MockEl("form");
const input = new MockEl("input");
const list = new MockEl("div");
const empty = new MockEl("p");
const err = new MockEl("p");
err.classList.add("hidden");
const clearBtn = new MockEl("button");
clearBtn.classList.add("hidden");

const byId = {{
  "danmaku-keyword-form": form,
  "danmaku-keyword-input": input,
  "danmaku-keyword-list": list,
  "danmaku-keyword-empty": empty,
  "danmaku-keyword-error": err,
  "danmaku-keyword-clear": clearBtn,
}};

const doc = new EventTarget();
doc.readyState = "complete";
doc.cookie = "";
doc.documentElement = new MockEl("html");
doc.body = new MockEl("body");
doc.getElementById = (id) => byId[id] || null;
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => new MockEl(tag);

globalThis.document = doc;
globalThis.location = {{ protocol: "http:", href: "http://localhost/preferences" }};
globalThis.addEventListener = () => {{}};
globalThis.helpers = {{
  storage: {{
    get: () => "dark",
    set: () => {{}},
  }},
}};
globalThis.I18n = {{
  t: (s, vars) => {{
    let out = s;
    if (vars) {{
      for (const [k, v] of Object.entries(vars)) out = out.split("%(" + k + ")s").join(String(v));
    }}
    return out;
  }},
}};
globalThis.window = globalThis;

eval(fs.readFileSync({str(THEMES_JS)!r}, "utf8"));

const submit = () => {{
  const e = new Event("submit", {{ cancelable: true }});
  form.dispatchEvent(e);
}};

input.value = "   ";
submit();
if (err.classList.contains("hidden") || list.children.length !== 0) {{
  throw new Error("Expected empty keyword to show validation error");
}}

input.value = "Spoiler";
submit();
if (!err.classList.contains("hidden") || list.children.length !== 1 || !empty.classList.contains("hidden") || clearBtn.classList.contains("hidden")) {{
  throw new Error("Expected valid keyword to render chip and show clear button");
}}

input.value = "spoiler";
submit();
if (err.classList.contains("hidden") || list.children.length !== 1) {{
  throw new Error("Expected case-insensitive duplicate to be rejected");
}}

input.value = "promo";
submit();
const saved = JSON.parse(store.get("miku_danmaku_settings"));
if (saved.opacity !== 75 || saved.area !== 50 || saved.keywords.length !== 2) {{
  throw new Error("Expected existing danmaku settings to be preserved alongside keywords: " + JSON.stringify(saved));
}}

const removeBtn = list.children[0].children[1];
removeBtn.dispatchEvent(new Event("click"));
if (JSON.parse(store.get("miku_danmaku_settings")).keywords.length !== 1) {{
  throw new Error("Expected removing chip to update persisted keywords");
}}

clearBtn.dispatchEvent(new Event("click"));
if (JSON.parse(store.get("miku_danmaku_settings")).keywords.length !== 0 || empty.classList.contains("hidden")) {{
  throw new Error("Expected Clear all to empty keywords and show empty state");
}}
"""
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
