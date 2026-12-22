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
    def test_templates_contain_danmaku_popover_and_preferences_blocklist(self):
        macros = MACROS_HTML.read_text(encoding="utf-8")
        self.assertIn('id="danmaku-settings-btn"', macros)
        self.assertIn('id="danmaku-popover"', macros)
        self.assertIn('id="danmaku-opacity-slider"', macros)
        self.assertIn('data-dm-area="25"', macros)
        self.assertIn('data-dm-area="50"', macros)
        self.assertIn('data-dm-area="75"', macros)
        self.assertIn('data-dm-area="100"', macros)
        self.assertIn('data-dm-speed="slow"', macros)
        self.assertIn('data-dm-speed="normal"', macros)
        self.assertIn('data-dm-speed="fast"', macros)
        self.assertIn('data-dm-size="0.8"', macros)
        self.assertIn('data-dm-size="1"', macros)
        self.assertIn('data-dm-size="1.25"', macros)
        self.assertIn('data-dm-type="scrolling"', macros)
        self.assertIn('data-dm-type="top"', macros)
        self.assertIn('data-dm-type="bottom"', macros)
        self.assertIn('data-dm-type="colored"', macros)
        self.assertIn('href="/preferences#danmaku-blocklist"', macros)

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
    if (child) {{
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
      if (sel.includes("#danmaku-popover") && cur.attrs.get("id") === "danmaku-popover") return cur;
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
      if (sel === "#danmaku-opacity-slider") return el.attrs.get("id") === "danmaku-opacity-slider";
      if (sel === "#danmaku-opacity-value") return el.attrs.get("id") === "danmaku-opacity-value";
      if (sel === "button[data-dm-area]") return el.tagName === "BUTTON" && el.dataset.dmArea != null;
      if (sel === "button[data-dm-speed]") return el.tagName === "BUTTON" && el.dataset.dmSpeed != null;
      if (sel === "button[data-dm-size]") return el.tagName === "BUTTON" && el.dataset.dmSize != null;
      if (sel === "button[data-dm-type]") return el.tagName === "BUTTON" && el.dataset.dmType != null;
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
const settingsList = new MockEl("div");
settingsMenu.appendChild(settingsList);

const dmSettingsBtn = new MockEl("button");
dmSettingsBtn.getBoundingClientRect = () => ({{ left: 480, right: 520, top: 316, bottom: 356, width: 40, height: 40 }});
const dmPopover = new MockEl("div");
dmPopover.setAttribute("id", "danmaku-popover");
dmPopover.setAttribute("role", "dialog");
dmPopover.inert = true;

const opacitySlider = new MockEl("input");
opacitySlider.setAttribute("id", "danmaku-opacity-slider");
opacitySlider.value = "100";
const opacityValue = new MockEl("span");
opacityValue.setAttribute("id", "danmaku-opacity-value");
dmPopover.appendChild(opacitySlider);
dmPopover.appendChild(opacityValue);

const areaBtns = ["25", "50", "75", "100"].map((v) => {{
  const b = new MockEl("button");
  b.setAttribute("data-dm-area", v);
  dmPopover.appendChild(b);
  return b;
}});
const speedBtns = ["slow", "normal", "fast"].map((v) => {{
  const b = new MockEl("button");
  b.setAttribute("data-dm-speed", v);
  dmPopover.appendChild(b);
  return b;
}});
const sizeBtns = ["0.8", "1", "1.25"].map((v) => {{
  const b = new MockEl("button");
  b.setAttribute("data-dm-size", v);
  dmPopover.appendChild(b);
  return b;
}});
const typeBtns = ["scrolling", "top", "bottom", "colored"].map((v) => {{
  const b = new MockEl("button");
  b.setAttribute("data-dm-type", v);
  dmPopover.appendChild(b);
  return b;
}});

root.appendChild(bottomBar);
root.appendChild(scrubber);
root.appendChild(settingsBtn);
root.appendChild(settingsMenu);
root.appendChild(dmSettingsBtn);
root.appendChild(dmPopover);

const rootMap = {{
  "[data-skin-bottom]": bottomBar,
  "[data-scrubber]": scrubber,
  "#quality-btn": settingsBtn,
  "#quality-menu": settingsMenu,
  "#quality-list": settingsList,
  "#danmaku-settings-btn": dmSettingsBtn,
  "#danmaku-popover": dmPopover,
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
dmSettingsBtn.dispatchEvent(clickEvt());
if (settingsBtn.getAttribute("aria-expanded") !== "false") {{
  throw new Error("Expected opening danmaku popover to close #quality-menu");
}}
if (dmSettingsBtn.getAttribute("aria-expanded") !== "true" || dmPopover.inert !== false) {{
  throw new Error("Expected danmaku popover to open");
}}
if (doc.activeElement !== opacitySlider) {{
  throw new Error("Expected focus to move to opacity slider when popover opens");
}}
if (parseInt(dmPopover.style.bottom, 10) < 68) {{
  throw new Error("Expected popover to sit above the seek bar, got bottom=" + dmPopover.style.bottom);
}}

let dmToggled = false;
window.dm = {{}};
window.toggleDanmaku = () => {{ dmToggled = true; }};
const dKey = new Event("keydown", {{ cancelable: true }});
dKey.key = "d";
Object.defineProperty(dKey, "target", {{ value: opacitySlider }});
doc.dispatchEvent(dKey);
if (dmToggled || dKey.defaultPrevented) {{
  throw new Error("Expected D shortcut to be blocked while focus is inside danmaku popover");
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

const escEvt = new Event("keydown", {{ cancelable: true }});
escEvt.key = "Escape";
Object.defineProperty(escEvt, "target", {{ value: opacitySlider }});
doc.dispatchEvent(escEvt);
if (dmSettingsBtn.getAttribute("aria-expanded") !== "false" || doc.activeElement !== dmSettingsBtn) {{
  throw new Error("Expected Escape to close popover and restore focus to trigger button");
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
