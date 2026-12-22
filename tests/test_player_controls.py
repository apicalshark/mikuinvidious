# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import shutil
import subprocess
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from miku.media.transformers import extract_ugc_season

ROOT = Path(__file__).resolve().parent.parent
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"


def _find_node():
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    return node_bin


class TestPlayerControlsTemplates(unittest.TestCase):
    def setUp(self):
        self.env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
        self.env.globals["_"] = lambda s: s
        self.env.filters["pic"] = lambda s: s
        self.env.filters["date"] = lambda s: str(s)
        self.env.filters["intsep"] = lambda s: str(s)
        self.env.filters["format_desc"] = lambda s: s
        self.env.filters["reply_content"] = lambda s: s
        self.env.filters["reply_pictures"] = lambda s: []
        self.env.filters["ugc_season"] = extract_ugc_season
        self.env.filters["secdur"] = lambda s: str(s)
        self.env.filters["danmaku_url"] = lambda s: f"/res/danmaku/s/test/{s}"
        self.env.filters["subtitle_url"] = lambda s: f"/res/subtitle/s/test/{s}"

    def _base_ctx(self, **overrides):
        ctx = {
            "vid": "BV1xx411c7mD",
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Concert",
                "pic": "https://i0.hdslb.com/pic.jpg",
                "desc": "Desc",
                "pubdate": 1700000000,
                "tname": "Music",
                "stat": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
                "owner": {"mid": 1, "name": "Miku", "face": "https://i0.hdslb.com/f.jpg"},
            },
            "vset": [{"page": 1, "part": "P1", "duration": 100}],
            "idx": 0,
            "is_live": False,
            "is_audio": False,
            "is_progressive_audio": False,
            "ato": False,
            "vtags": [],
            "vrelated": [],
            "supported_src": [{"quality": 80, "ext": ".mp4", "new_description": "1080P"}],
            "asset_version": "1",
            "i18n_catalog": {},
            "locale": "en",
            "csp_nonce": "nonce",
            "vcomments": {"page": {"count": 0}, "replies": []},
            "site_url": "http://localhost:8000",
        }
        ctx.update(overrides)
        return ctx

    def test_single_part_omits_prev_next_and_renders_loop_and_scrubber(self):
        tpl = self.env.get_template("themes/modern/video.html")
        html = tpl.render(**self._base_ctx())
        self.assertNotIn("data-prev-part", html)
        self.assertNotIn("data-next-part", html)
        self.assertIn("data-loop-btn", html)
        self.assertIn("data-scrubber-chapters", html)
        self.assertIn("data-scrubber-preview", html)
        self.assertIn("data-player-drawer", html)

    def test_multipart_renders_prev_next_and_preserves_audio_and_ato(self):
        tpl = self.env.get_template("themes/modern/video.html")
        vset = [
            {"page": 1, "part": "Opening", "duration": 60},
            {"page": 2, "part": "Main", "duration": 120},
            {"page": 3, "part": "Encore", "duration": 90},
        ]
        html_mid = tpl.render(**self._base_ctx(vset=vset, idx=1, is_audio=True, ato=True))
        self.assertIn('href="/video/BV1xx411c7mD:0?listen=1&amp;ato=1"', html_mid)
        self.assertIn('href="/video/BV1xx411c7mD:2?listen=1&amp;ato=1"', html_mid)
        self.assertIn("data-prev-part", html_mid)
        self.assertIn("data-next-part", html_mid)

        html_first = tpl.render(**self._base_ctx(vset=vset, idx=0))
        self.assertNotIn("data-prev-part", html_first)
        self.assertIn('href="/video/BV1xx411c7mD:1"', html_first)

        html_last = tpl.render(**self._base_ctx(vset=vset, idx=2))
        self.assertIn('href="/video/BV1xx411c7mD:1"', html_last)
        self.assertNotIn("data-next-part", html_last)

    def test_ugc_season_renders_prev_and_next_bvid_links(self):
        tpl = self.env.get_template("themes/modern/video.html")
        ctx = self._base_ctx(ato=True)
        ctx["vinfo"]["ugc_season"] = {
            "title": "Season",
            "sections": [
                {
                    "title": "S1",
                    "episodes": [
                        {"bvid": "BV1aa411c7m1", "title": "E1", "arc": {"pic": "", "duration": 10}},
                        {"bvid": "BV1xx411c7mD", "title": "E2", "arc": {"pic": "", "duration": 20}},
                        {"bvid": "BV1aa411c7m3", "title": "E3", "arc": {"pic": "", "duration": 30}},
                    ],
                }
            ],
        }
        html = tpl.render(**ctx)
        self.assertIn('href="/video/BV1aa411c7m1?ato=1"', html)
        self.assertIn('href="/video/BV1aa411c7m3?ato=1"', html)

    def test_live_stream_renders_chat_drawer_home_and_omits_loop(self):
        tpl = self.env.get_template("themes/modern/video.html")
        html = tpl.render(**self._base_ctx(is_live=True, vset=[]))
        self.assertNotIn("data-loop-btn", html)
        self.assertNotIn("data-prev-part", html)
        self.assertNotIn("data-next-part", html)
        self.assertIn("data-live-chat-home", html)
        self.assertIn("data-drawer-toggle", html)


class TestPlayerControlsBehavior(unittest.TestCase):
    def test_loop_drawer_reparenting_and_storyboard_scrubber_js(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

class MockEl extends EventTarget {{
  constructor(tag = "div") {{
    super();
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{}};
    this.children = [];
    this.parentNode = null;
    this.textContent = "";
    this.innerHTML = "";
    this.hidden = false;
    this.inert = false;
    this.offsetWidth = 0;
    this.scrollHeight = 400;
    this.scrollTop = 0;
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
      const prop = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[prop] = String(v);
    }}
  }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  appendChild(child) {{
    if (child.parentNode && child.parentNode.children) {{
      child.parentNode.children = child.parentNode.children.filter((c) => c !== child);
    }}
    child.parentNode = this;
    this.children.push(child);
    return child;
  }}
  insertBefore(child, ref) {{
    const idx = this.children.indexOf(ref);
    if (idx === -1) return this.appendChild(child);
    child.parentNode = this;
    this.children.splice(idx, 0, child);
    return child;
  }}
  contains(node) {{
    let cur = node;
    while (cur) {{
      if (cur === this) return true;
      cur = cur.parentNode;
    }}
    return false;
  }}
  closest(sel) {{
    const parts = sel.split(",").map((s) => s.trim());
    let cur = this;
    while (cur) {{
      for (const p of parts) {{
        if (p === ".hidden" && cur.classList.contains("hidden")) return cur;
        if (p.startsWith("[") && p.endsWith("]")) {{
          const inner = p.slice(1, -1);
          if (inner.includes("=")) {{
            const [k, raw] = inner.split("=");
            const val = raw.replace(/^['"]|['"]$/g, "");
            if (cur.getAttribute(k) === val) return cur;
          }} else if (cur.hasAttribute(inner)) {{
            return cur;
          }}
        }}
      }}
      cur = cur.parentNode;
    }}
    return null;
  }}
  focus() {{ doc.activeElement = this; }}
  getBoundingClientRect() {{ return {{ left: 0, right: 400, top: 0, bottom: 20, width: 400, height: 20 }}; }}
  querySelectorAll(sel) {{
    const out = [];
    const walk = (node) => {{
      for (const ch of node.children) {{
        if (matches(ch, sel)) out.push(ch);
        walk(ch);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelector(sel) {{
    return this.querySelectorAll(sel)[0] || null;
  }}
}}

function matches(el, sel) {{
  return sel.split(",").some((part) => {{
    const s = part.trim();
    if (s === "button:not(:disabled)") return el.tagName === "BUTTON" && !el.disabled;
    if (s === "a[href]") return el.tagName === "A" && Boolean(el.href || el.getAttribute("href"));
    if (s.startsWith("[") && s.endsWith("]")) {{
      const inner = s.slice(1, -1);
      return el.hasAttribute(inner);
    }}
    if (s.startsWith("button[")) {{
      const inner = s.slice(7, -1);
      return el.tagName === "BUTTON" && el.hasAttribute(inner);
    }}
    return false;
  }});
}}

globalThis.Element = MockEl;
const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
}};

const doc = new EventTarget();
doc.activeElement = null;
doc.fullscreenElement = null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("fragment");
doc.body = new MockEl("body");

const liveChatHome = new MockEl("div");
liveChatHome.setAttribute("data-live-chat-home", "");
const liveChatEl = new MockEl("div");
liveChatEl.id = "live-chat-container";
liveChatHome.appendChild(liveChatEl);

doc.getElementById = (id) => (id === "live-chat-container" ? liveChatEl : null);
doc.querySelector = (sel) => (sel === "[data-live-chat-home]" ? liveChatHome : null);
doc.querySelectorAll = () => [];
globalThis.document = doc;
globalThis.window = {{
  addEventListener: () => {{}},
  matchMedia: () => ({{ matches: false }}),
  getComputedStyle: () => ({{ paddingTop: "0", paddingBottom: "0" }}),
}};
globalThis.performance = {{ now: () => 0 }};

eval(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"));

const root = new MockEl("div");
const scrubber = new MockEl("div");
scrubber.setAttribute("data-scrubber", "");
const scrubberFill = new MockEl("div");
scrubberFill.setAttribute("data-scrubber-fill", "");
const scrubberBuffer = new MockEl("div");
scrubberBuffer.setAttribute("data-scrubber-buffer", "");
const scrubberChapters = new MockEl("div");
scrubberChapters.setAttribute("data-scrubber-chapters", "");
const scrubberThumb = new MockEl("div");
scrubberThumb.setAttribute("data-scrubber-thumb", "");
const scrubberTooltip = new MockEl("div");
scrubberTooltip.setAttribute("data-scrubber-tooltip", "");
scrubberTooltip.offsetWidth = 176;
const scrubberPreview = new MockEl("div");
scrubberPreview.setAttribute("data-scrubber-preview", "");
scrubberPreview.classList.add("hidden");
const scrubberChapter = new MockEl("div");
scrubberChapter.setAttribute("data-scrubber-chapter", "");
scrubberChapter.classList.add("hidden");
const scrubberTime = new MockEl("div");
scrubberTime.setAttribute("data-scrubber-time", "");
scrubberTooltip.appendChild(scrubberPreview);
scrubberTooltip.appendChild(scrubberChapter);
scrubberTooltip.appendChild(scrubberTime);
scrubber.appendChild(scrubberTooltip);

const loopBtn = new MockEl("button");
loopBtn.setAttribute("data-loop-btn", "");
loopBtn.setAttribute("aria-pressed", "false");

const settingsList = new MockEl("div");
settingsList.id = "quality-list";
const bottomBar = new MockEl("div");
bottomBar.setAttribute("data-skin-bottom", "");

const drawerToggle = new MockEl("button");
drawerToggle.setAttribute("data-drawer-toggle", "");
drawerToggle.classList.add("hidden");
const drawer = new MockEl("aside");
drawer.setAttribute("data-player-drawer", "");
drawer.classList.add("hidden");
drawer.inert = true;
const drawerClose = new MockEl("button");
drawerClose.setAttribute("data-drawer-close", "");
const drawerBody = new MockEl("div");
drawerBody.setAttribute("data-player-drawer-body", "");
drawer.appendChild(drawerClose);
drawer.appendChild(drawerBody);

[scrubber, scrubberFill, scrubberBuffer, scrubberChapters, scrubberThumb, loopBtn, settingsList, bottomBar, drawerToggle, drawer].forEach((el) => root.appendChild(el));

const map = {{
  "[data-scrubber]": scrubber,
  "[data-scrubber-fill]": scrubberFill,
  "[data-scrubber-buffer]": scrubberBuffer,
  "[data-scrubber-chapters]": scrubberChapters,
  "[data-scrubber-thumb]": scrubberThumb,
  "[data-scrubber-tooltip]": scrubberTooltip,
  "[data-scrubber-preview]": scrubberPreview,
  "[data-scrubber-chapter]": scrubberChapter,
  "[data-scrubber-time]": scrubberTime,
  "[data-loop-btn]": loopBtn,
  "#quality-list": settingsList,
  "[data-skin-bottom]": bottomBar,
  "[data-drawer-toggle]": drawerToggle,
  "[data-player-drawer]": drawer,
  "[data-drawer-close]": drawerClose,
  "[data-player-drawer-body]": drawerBody,
}};
root.querySelector = (sel) => map[sel] || null;
root.querySelectorAll = () => [];

const video = new MockEl("video");
video.duration = 200;
video.currentTime = 10;
video.paused = true;
video.ended = false;
video.loop = false;
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};

window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
window.MikuPlayerUI.setupVodMenu({{ sources: [{{ quality: 80, new_description: "1080P" }}], isDash: false }});

const clickEvt = new Event("click");
clickEvt.stopPropagation = () => {{}};
loopBtn.dispatchEvent(clickEvt);
if (!video.loop || loopBtn.getAttribute("aria-pressed") !== "true" || store.get("miku_player_loop") !== "1") {{
  throw new Error("Expected loop button click to enable video.loop, aria-pressed, and localStorage");
}}
const loopVal = settingsList.querySelector("[data-loop-value]");
if (!loopVal || loopVal.textContent !== "On") {{
  throw new Error("Expected Loop row in settings menu to display On");
}}

const seekForwardKey = new Event("keydown", {{ cancelable: true }});
seekForwardKey.key = "l";
Object.defineProperty(seekForwardKey, "target", {{ value: root }});
doc.dispatchEvent(seekForwardKey);
if (video.currentTime !== 20 || !video.loop) {{
  throw new Error("Expected unmodified l shortcut to seek +10s without toggling loop");
}}

const shiftLKey = new Event("keydown", {{ cancelable: true }});
shiftLKey.key = "L";
shiftLKey.shiftKey = true;
Object.defineProperty(shiftLKey, "target", {{ value: root }});
doc.dispatchEvent(shiftLKey);
if (video.loop || loopBtn.getAttribute("aria-pressed") !== "false" || store.get("miku_player_loop") !== "0") {{
  throw new Error("Expected Shift+L shortcut to toggle loop off");
}}

// Re-enable loop and verify persistence across remount
window.MikuPlayerUI.setLoop(true, false);
video.loop = false;
window.MikuPlayerUI.mount(root, video, {{ isLive: false }});
if (!video.loop || loopBtn.getAttribute("aria-pressed") !== "true") {{
  throw new Error("Expected loop state to persist across remount");
}}

// Storyboard and chapter scrubber
window.MikuPlayerUI.setTimelineData({{
  storyboard: {{
    images: ["/proxy/pic/s/sig/sheet0.jpg"],
    index: [0, 20, 40, 60],
    img_x_len: 10,
    img_y_len: 10,
    img_x_size: 160,
    img_y_size: 90,
  }},
  chapters: [
    {{ from: 0, to: 100, title: "Intro" }},
    {{ from: 100, to: 200, title: "Finale" }},
  ],
}});
if (scrubberChapters.children.length !== 1 || scrubberChapters.children[0].style.left !== "50%") {{
  throw new Error("Expected 1 chapter divider at 50%, got: " + scrubberChapters.children.length);
}}

const moveMid = new Event("pointermove");
moveMid.clientX = 240; // 60% of 400 -> 120s
scrubber.dispatchEvent(moveMid);
if (scrubberChapter.textContent !== "Finale" || scrubberTime.textContent !== "2:00") {{
  throw new Error("Expected chapter Finale and time 2:00, got: " + scrubberChapter.textContent + " / " + scrubberTime.textContent);
}}
if (scrubberPreview.classList.contains("hidden") || !scrubberPreview.style.backgroundImage.includes("/proxy/pic/s/sig/sheet0.jpg")) {{
  throw new Error("Expected storyboard preview to render signed sprite URL");
}}
if (scrubberPreview.style.backgroundPosition !== "-480px 0px") {{
  throw new Error("Expected frame index 3 at -480px 0px, got: " + scrubberPreview.style.backgroundPosition);
}}

window.MikuPlayerUI.setTimelineData({{
  storyboard: {{
    images: ["/proxy/pic/s/sig/sheet\\\\\\"0.jpg"],
    index: [0],
    img_x_len: 10,
    img_y_len: 10,
    img_x_size: 160,
    img_y_size: 90,
  }},
  chapters: [],
}});
scrubber.dispatchEvent(moveMid);
const expectedEscapedBg = 'url("/proxy/pic/s/sig/sheet\\\\\\\\\\\\"0.jpg")';
if (scrubberPreview.style.backgroundImage !== expectedEscapedBg) {{
  throw new Error("Expected escaped backslash and quote in backgroundImage: " + expectedEscapedBg + ", got: " + scrubberPreview.style.backgroundImage);
}}

// Clamping at left edge
const moveEdge = new Event("pointermove");
moveEdge.clientX = 2;
scrubber.dispatchEvent(moveEdge);
if (scrubberTooltip.style.left !== "88px") {{
  throw new Error("Expected tooltip clamped to half width (88px), got: " + scrubberTooltip.style.left);
}}

// Fallback to plain timestamp when timeline data is absent
window.MikuPlayerUI.setTimelineData({{ storyboard: null, chapters: [] }});
scrubber.dispatchEvent(moveMid);
if (!scrubberPreview.classList.contains("hidden") || !scrubberChapter.classList.contains("hidden") || scrubberTooltip.hasAttribute("data-rich")) {{
  throw new Error("Expected plain timestamp fallback when storyboard and chapters are unavailable");
}}

// Live fullscreen drawer reparenting without recreating #live-chat-container
window.MikuPlayerUI.mount(root, video, {{ isLive: true }});
if (!drawerToggle.classList.contains("hidden")) {{
  throw new Error("Expected drawer toggle to be hidden outside fullscreen");
}}
doc.fullscreenElement = root;
doc.dispatchEvent(new Event("fullscreenchange"));
if (drawerToggle.classList.contains("hidden")) {{
  throw new Error("Expected drawer toggle to appear in fullscreen");
}}
if (liveChatEl.parentNode !== drawerBody) {{
  throw new Error("Expected #live-chat-container to reparent into drawerBody on fullscreen entry");
}}
drawerToggle.dispatchEvent(clickEvt);
if (drawer.classList.contains("hidden") || doc.activeElement !== drawerClose) {{
  throw new Error("Expected opening drawer to reveal panel and focus close button");
}}

// Escape closes drawer and restores focus to toggle button
const escKey = new Event("keydown", {{ cancelable: true }});
escKey.key = "Escape";
doc.dispatchEvent(escKey);
if (!drawer.classList.contains("hidden") || doc.activeElement !== drawerToggle) {{
  throw new Error("Expected Escape to close drawer and return focus to toggle button");
}}

// Exiting fullscreen restores #live-chat-container to its home
doc.fullscreenElement = null;
doc.dispatchEvent(new Event("fullscreenchange"));
if (liveChatEl.parentNode !== liveChatHome) {{
  throw new Error("Expected #live-chat-container to return to sidebar home on fullscreen exit");
}}
window.MikuPlayerUI.destroy();
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_loop_suppresses_auto_next_on_ended(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")
        script = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(PLAYER_JS)!r}, "utf8");
const start = src.indexOf("function setupAutoNext(video) {{");
const end = src.indexOf("\\nwindow.initMikuPlayer", start);
const fnSrc = src.slice(start, end);

let navigated = null;
let playCalls = 0;
const listeners = {{}};
const video = {{
  loop: true,
  currentTime: 120,
  play() {{ playCalls++; return Promise.resolve(); }},
  addEventListener(name, fn) {{ listeners[name] = fn; }},
}};
const continueCb = {{ checked: true, dataset: {{}}, addEventListener() {{}} }};
const ctx = {{
  window: {{
    current_vid: "BV1xx411c7mD",
    idx: 0,
    total_pages: 3,
    ato: true,
    is_audio: false,
    location: {{
      origin: "http://localhost:8000",
      set href(v) {{ navigated = v; }},
    }},
  }},
  document: {{
    getElementById: (id) => (id === "continue" ? continueCb : null),
    querySelectorAll: () => [],
  }},
  URL,
}};
vm.runInNewContext(fnSrc + "\\nthis.setupAutoNext = setupAutoNext;", ctx);
ctx.setupAutoNext(video);

listeners.ended();
if (navigated !== null || playCalls !== 1 || video.currentTime !== 0) {{
  throw new Error("Expected loop=true to restart playback and suppress auto-next");
}}

video.loop = false;
listeners.ended();
if (navigated !== "/video/BV1xx411c7mD:1?ato=1") {{
  throw new Error("Expected loop=false to advance to next part, got: " + navigated);
}}
"""
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
