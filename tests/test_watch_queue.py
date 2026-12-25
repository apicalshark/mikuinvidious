# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from template_test_helpers import create_template_env

ROOT = Path(__file__).resolve().parent.parent
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
WATCH_QUEUE_JS = ROOT / "static" / "themes" / "modern" / "js" / "watch_queue.js"
PLAYER_JS = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"


def _find_node():
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    if not node_bin:
        raise unittest.SkipTest("node executable not found")
    return node_bin


class WatchQueueTests(unittest.TestCase):
    def _run_node(self, script):
        node_bin = _find_node()
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_queue_store_crud_cap_and_proxy_pic_guard(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

const store = new Map();
const localStorageMock = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => {{ store.set(k, String(v)); }},
  removeItem: (k) => {{ store.delete(k); }},
}};

const announcements = [];
const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = () => null;
doc.querySelectorAll = () => [];
const win = new EventTarget();
win.localStorage = localStorageMock;
win.I18n = {{ t: (k) => k }};

const ctx = {{
  console,
  document: doc,
  window: win,
  localStorage: localStorageMock,
  URL,
  encodeURIComponent,
}};
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
win.helpers.announce = (msg, level) => announcements.push({{ msg, level }});
vm.runInNewContext(fs.readFileSync({str(WATCH_QUEUE_JS)!r}, "utf8"), ctx);

const Q = win.MikuWatchQueue;
if (!Q) throw new Error("MikuWatchQueue not registered");

const r1 = Q.add({{
  bvid: "BV1xx411c7mD",
  title: "First Track",
  author: "Producer A",
  duration: "04:32",
  pic: "/proxy/pic/first.jpg",
}});
if (!r1.added || r1.items.length !== 1 || r1.items[0].pic !== "/proxy/pic/first.jpg") {{
  throw new Error("Expected valid proxied item to be added");
}}

const r2 = Q.add({{
  bvid: "BV1yy411c7mD",
  title: "Raw URL Item",
  author: "Producer B",
  duration: "03:10",
  pic: "https://i0.hdslb.com/bfs/archive/raw.jpg",
}});
if (!r2.added || r2.items[1].pic !== "") {{
  throw new Error("Expected raw upstream URL to be stripped, got: " + r2.items[1].pic);
}}

const dup = Q.add({{ bvid: "BV1xx411c7mD", title: "Dup" }});
if (dup.added || dup.reason !== "duplicate") {{
  throw new Error("Expected duplicate bvid to be rejected");
}}

const bad = Q.add({{ bvid: "../evil", title: "Bad" }});
if (bad.added || bad.reason !== "invalid") {{
  throw new Error("Expected invalid bvid to be rejected");
}}

Q.move("BV1yy411c7mD", -1);
const afterMove = Q.load();
if (afterMove[0].bvid !== "BV1yy411c7mD" || afterMove[1].bvid !== "BV1xx411c7mD") {{
  throw new Error("Expected move(-1) to reorder queue");
}}

const nextExcludingFirst = Q.peekNext("BV1yy411c7mD");
if (!nextExcludingFirst || nextExcludingFirst.bvid !== "BV1xx411c7mD") {{
  throw new Error("Expected peekNext to skip current video");
}}

Q.consume("BV1yy411c7mD");
if (Q.load().length !== 1 || Q.has("BV1yy411c7mD")) {{
  throw new Error("Expected consume to remove item");
}}

Q.clear();
if (Q.load().length !== 0) throw new Error("Expected clear to empty queue");

for (let i = 0; i < 55; i++) {{
  const suffix = String(i).padStart(10, "0");
  Q.add({{ bvid: "BV" + suffix, title: "Video " + i, pic: "/proxy/pic/t.jpg" }});
}}
if (Q.load().length !== 50) {{
  throw new Error("Expected max 50 queued items, got " + Q.load().length);
}}
const fullRes = Q.add({{ bvid: "BV9999999999", title: "Overflow" }});
if (fullRes.added || fullRes.reason !== "full") {{
  throw new Error("Expected 51st item to report full");
}}

if (Q.buildWatchUrl("BV1xx411c7mD", {{ isAudio: true, ato: true }}) !== "/video/BV1xx411c7mD?listen=1&ato=1") {{
  throw new Error("Expected audio+ato URL preservation");
}}
if (Q.buildWatchUrl("ep12345", {{ isAudio: true, ato: true }}) !== "/bangumi/play/ep12345?listen=1&ato=1") {{
  throw new Error("Expected bangumi ep URL to preserve listen and ato params");
}}
if (Q.buildWatchUrl("ep12345", {{ isAudio: false, ato: true }}) !== "/bangumi/play/ep12345?ato=1") {{
  throw new Error("Expected bangumi ep URL to preserve ato param");
}}
if (Q.buildWatchUrl("ep12345", {{}}) !== "/bangumi/play/ep12345") {{
  throw new Error("Expected bangumi ep URL without params when opts empty");
}}
if (Q.buildWatchUrl("ss12345", {{ isAudio: true, ato: true }}) !== "/bangumi/play/ss12345") {{
  throw new Error("Expected bangumi ss URL to route to /bangumi/play/ss12345");
}}
if (Q.buildWatchUrl("SS67890", {{ ato: true }}) !== "/bangumi/play/ss67890") {{
  throw new Error("Expected uppercase bangumi ss URL to normalize to /bangumi/play/ss67890");
}}
"""
        self._run_node(script)

    def test_autoplay_priority_and_up_next_countdown_overlay(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

class MockClassList {{
  constructor(initial = []) {{ this._set = new Set(initial); }}
  add(...cs) {{ cs.forEach((c) => this._set.add(c)); }}
  remove(...cs) {{ cs.forEach((c) => this._set.delete(c)); }}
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
  constructor(tag = "div", classes = []) {{
    super();
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{}};
    this.textContent = "";
    this.children = [];
    this.classList = new MockClassList(classes);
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
  appendChild(ch) {{ this.children.push(ch); return ch; }}
  contains(el) {{ return el === this || this._all().includes(el); }}
  closest() {{ return null; }}
  _all() {{
    const out = [];
    const walk = (n) => {{
      for (const c of n.children || []) {{
        out.push(c);
        walk(c);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
  querySelectorAll(sel) {{
    const attrMatch = sel.match(/^\\[([^\\]]+)\\]$/);
    if (attrMatch) {{
      const attr = attrMatch[1];
      return this._all().filter((el) => el.hasAttribute(attr));
    }}
    return [];
  }}
}}

const intervals = [];
let nextIntervalId = 1;
const fakeSetInterval = (fn, ms) => {{
  const id = nextIntervalId++;
  intervals.push({{ id, fn, ms, cleared: false }});
  return id;
}};
const fakeClearInterval = (id) => {{
  const item = intervals.find((x) => x.id === id);
  if (item) item.cleared = true;
}};

const store = new Map();
const localStorageMock = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => {{ store.set(k, String(v)); }},
  removeItem: (k) => {{ store.delete(k); }},
}};

const overlay = new MockEl("div", ["hidden"]);
overlay.setAttribute("data-up-next-overlay", "");
const label = new MockEl("span");
label.setAttribute("data-up-next-label", "");
const bar = new MockEl("div");
bar.setAttribute("data-up-next-bar", "");
const thumb = new MockEl("img", ["hidden"]);
thumb.setAttribute("data-up-next-thumb", "");
const dur = new MockEl("span", ["hidden"]);
dur.setAttribute("data-up-next-duration", "");
const title = new MockEl("h3");
title.setAttribute("data-up-next-title", "");
const author = new MockEl("p");
author.setAttribute("data-up-next-author", "");
const playNowBtn = new MockEl("button");
playNowBtn.setAttribute("data-up-next-play", "");
const cancelBtn = new MockEl("button");
cancelBtn.setAttribute("data-up-next-cancel", "");
const replayBtn = new MockEl("button");
replayBtn.setAttribute("data-up-next-replay", "");
[label, bar, thumb, dur, title, author, playNowBtn, cancelBtn, replayBtn].forEach((c) => overlay.appendChild(c));

const root = new MockEl("div");
root.appendChild(overlay);

const queueAutoplayBtn = new MockEl("button");
const switchThumb = new MockEl("span");
switchThumb.setAttribute("data-switch-thumb", "");
queueAutoplayBtn.appendChild(switchThumb);

const recEl = new MockEl("div");
recEl.setAttribute("data-recommended-item", "");
recEl.setAttribute("data-bvid", "BV1rec000001");
recEl.setAttribute("data-title", "Recommended Song");
recEl.setAttribute("data-author", "Vocaloid Producer");
recEl.setAttribute("data-duration", "05:04");
recEl.setAttribute("data-pic", "/proxy/pic/rec.jpg");

const doc = new EventTarget();
doc.readyState = "complete";
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("frag");
doc.getElementById = (id) => (id === "watch-queue-autoplay" ? queueAutoplayBtn : null);
doc.querySelector = () => null;
doc.querySelectorAll = (sel) => (sel === "[data-recommended-item]" ? [recEl] : []);

let navigated = null;
const announcements = [];
const win = new EventTarget();
win.localStorage = localStorageMock;
win.current_vid = "BV1curr00001";
win.idx = 0;
win.total_pages = 1;
win.ato = false;
win.is_live = false;
win.is_audio = true;
win.is_progressive_audio = false;
win.location = {{
  origin: "https://miku.example",
  search: "",
  get href() {{ return navigated; }},
  set href(v) {{ navigated = v; }},
}};
win.HTMLDetailsElement = function () {{}};
win.I18n = {{
  t: (k, vars) => {{
    let out = String(k);
    if (vars) Object.keys(vars).forEach((vk) => {{ out = out.split("%(" + vk + ")s").join(String(vars[vk])); }});
    return out;
  }},
}};

const ctx = {{
  console,
  document: doc,
  window: win,
  I18n: win.I18n,
  localStorage: localStorageMock,
  AbortController,
  Event,
  Element: MockEl,
  NodeList: {{ prototype: {{}} }},
  URL,
  URLSearchParams,
  encodeURIComponent,
  setInterval: fakeSetInterval,
  clearInterval: fakeClearInterval,
  setTimeout,
  clearTimeout,
}};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
win.helpers.announce = (m) => announcements.push(m);
win.helpers.formatDuration = (s) => String(Math.floor(s || 0));
vm.runInNewContext(fs.readFileSync({str(WATCH_QUEUE_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(PLAYER_UI_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(PLAYER_JS)!r}, "utf8"), ctx);

const video = new MockEl("video");
video.duration = 120;
video.currentTime = 120;
video.paused = true;
video.ended = true;
video.loop = false;
video.volume = 1;
video.muted = false;
video.playbackRate = 1;
video.buffered = {{ length: 0 }};
let playCalls = 0;
video.play = () => {{ playCalls++; video.paused = false; video.ended = false; return Promise.resolve(); }};
video.pause = () => {{ video.paused = true; }};

win.MikuPlayerUI.mount(root, video, {{ isLive: false, isAudio: true }});
ctx.setupAutoNext(video);

// 1. Autoplay disabled by default -> ended does nothing
video.dispatchEvent(new Event("ended"));
if (!overlay.classList.contains("hidden") || navigated !== null) {{
  throw new Error("Expected ended with autoplay disabled to stay hidden and not navigate");
}}

// 2. Toggle Watch Queue autoplay switch ON
queueAutoplayBtn.dispatchEvent(new Event("click"));
if (queueAutoplayBtn.getAttribute("aria-checked") !== "true" || store.get("miku_player_autoplay") !== "1") {{
  throw new Error("Expected Watch Queue autoplay switch to persist '1'");
}}

// 3. Queue item takes priority over Recommended; Cancel via Escape prevents navigation
win.MikuWatchQueue.add({{
  bvid: "BV1que000001",
  title: "Queued Concert",
  author: "SoundStudio",
  duration: "04:32",
  pic: "/proxy/pic/queued.jpg",
}});
video.dispatchEvent(new Event("ended"));
if (overlay.classList.contains("hidden")) throw new Error("Expected Up Next overlay visible");
if (title.textContent !== "Queued Concert") throw new Error("Expected queued item title, got " + title.textContent);
if (label.textContent !== "Up Next in 5s") throw new Error("Expected 5s countdown label, got " + label.textContent);

const escEvt = new Event("keydown");
escEvt.key = "Escape";
escEvt.preventDefault = () => {{}};
doc.dispatchEvent(escEvt);
if (!overlay.classList.contains("hidden") || navigated !== null) {{
  throw new Error("Expected Escape to dismiss overlay without navigating");
}}

// 4. Countdown completion navigates and consumes queued item while preserving ?listen=1
video.dispatchEvent(new Event("ended"));
const activeTimer = intervals[intervals.length - 1];
for (let i = 0; i < 5; i++) activeTimer.fn();
if (navigated !== "/video/BV1que000001?listen=1&ato=1") {{
  throw new Error("Expected countdown to navigate to queued video in audio mode, got " + navigated);
}}
if (win.MikuWatchQueue.has("BV1que000001")) {{
  throw new Error("Expected queued item to be consumed on navigation");
}}

// 5. Empty queue falls back to first Recommended item; Replay restarts playback
navigated = null;
video.dispatchEvent(new Event("ended"));
if (title.textContent !== "Recommended Song") {{
  throw new Error("Expected fallback to Recommended item, got " + title.textContent);
}}
const replayClick = new Event("click");
replayClick.stopPropagation = () => {{}};
replayBtn.dispatchEvent(replayClick);
if (!overlay.classList.contains("hidden") || video.currentTime !== 0 || playCalls !== 1 || navigated !== null) {{
  throw new Error("Expected Replay button to hide overlay and restart video");
}}

win.MikuPlayerUI.destroy();
"""
        self._run_node(script)

    def test_templates_and_no_backdrop_blur_on_overlay(self):
        env = create_template_env(
            filters={
                "pic": lambda s: f"/proxy/pic/{s}",
                "date": lambda s: str(s),
                "secdur": lambda s: "04:32",
                "danmaku_url": lambda s: f"/api/danmaku/{s}",
                "subtitle_url": lambda s: f"/api/sub/{s}",
            }
        )

        card_tpl = env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_card %}
            {{ m3_card('Vod Title', '/video/BV1xx411c7mD', 'https://i0.hdslb.com/cover.jpg', duration='04:32', author='Author', author_id='1', views=100, bvid='BV1xx411c7mD') }}
            {{ m3_card('Live Title', '/live/123', 'https://i0.hdslb.com/live.jpg', duration='LIVE', author='Streamer', author_id='2', views=50, is_live=True, room_id='123', bvid='123') }}
        """)
        card_html = card_tpl.render()
        self.assertEqual(card_html.count("data-queue-add"), 1)
        self.assertIn('data-pic="/proxy/pic/https://i0.hdslb.com/cover.jpg@320w.webp"', card_html)
        self.assertIn('src="/proxy/pic/https://i0.hdslb.com/cover.jpg@320w.webp"', card_html)
        self.assertIn('src="/proxy/pic/https://i0.hdslb.com/live.jpg@320w_180h.webp"', card_html)

        player_tpl = env.from_string("""
            {% from 'macros.html' import video_player %}
            {{ video_player('BV1xx411c7mD', {'title': 'T', 'pic': 'p.jpg', 'owner': {'name': 'A'}}, 0, [{'quality': 80, 'ext': '.mp4'}]) }}
        """)
        player_html = player_tpl.render()
        self.assertIn('id="up-next-overlay"', player_html)
        overlay_start = player_html.index('id="up-next-overlay"')
        overlay_end = player_html.index("data-skin-bottom", overlay_start)
        overlay_snippet = player_html[overlay_start:overlay_end]
        self.assertIn("hidden", overlay_snippet)
        self.assertNotIn("backdrop-blur-", overlay_snippet)

        video_html = (ROOT / "templates" / "themes" / "modern" / "video.html").read_text(encoding="utf-8")
        self.assertIn('id="watch-autoplay-bar"', video_html)
        self.assertEqual(video_html.count('id="watch-queue-autoplay"'), 1)
        self.assertNotIn('id="continue"', video_html)
        self.assertNotIn('id="collection-continue"', video_html)
        card_start = video_html.index('id="watch-queue-card"')
        card_tag_end = video_html.index(">", card_start)
        self.assertIn("hidden", video_html[card_start:card_tag_end])

    def test_sidebar_hiding_global_popover_badges_play_and_cross_tab_sync(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ EventTarget }} = globalThis;

class MockClassList {{
  constructor(initial = []) {{ this._set = new Set(initial); }}
  add(...cs) {{ cs.forEach((c) => this._set.add(c)); }}
  remove(...cs) {{ cs.forEach((c) => this._set.delete(c)); }}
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
  constructor(tag = "div", classes = [], id = "") {{
    super();
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.attrs = new Map();
    this.dataset = {{}};
    this.children = [];
    this.parentElement = null;
    this.textContent = "";
    this.disabled = false;
    this.classList = new MockClassList(classes);
  }}
  setAttribute(k, v) {{
    this.attrs.set(k, String(v));
    if (k.startsWith("data-")) {{
      const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[camel] = String(v);
    }}
  }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  appendChild(ch) {{
    if (ch.tagName === "FRAG") {{
      ch.children.forEach((c) => {{ c.parentElement = this; this.children.push(c); }});
    }} else {{
      ch.parentElement = this;
      this.children.push(ch);
    }}
    return ch;
  }}
  set textContent(val) {{
    this._text = String(val);
    if (val === "") this.children = [];
  }}
  get textContent() {{ return this._text || ""; }}
  closest(sel) {{
    const parts = sel.split(",").map((s) => s.trim());
    let cur = this;
    while (cur) {{
      for (const p of parts) {{
        if (p.startsWith("#") && cur.id === p.slice(1)) return cur;
        const m = p.match(/^\\[([^\\]=]+)\\]$/);
        if (m && cur.attrs.has(m[1])) return cur;
      }}
      cur = cur.parentElement;
    }}
    return null;
  }}
  _all() {{
    const out = [];
    const walk = (n) => {{
      for (const c of n.children || []) {{
        out.push(c);
        walk(c);
      }}
    }};
    walk(this);
    return out;
  }}
  querySelectorAll(sel) {{
    const m = sel.match(/^\\[([^\\]=]+)\\]$/);
    if (m) return this._all().filter((el) => el.attrs.has(m[1]));
    return [];
  }}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
}}

const store = new Map();
const localStorageMock = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => {{ store.set(k, String(v)); }},
  removeItem: (k) => {{ store.delete(k); }},
}};

const sidebarCard = new MockEl("section", ["hidden"], "watch-queue-card");
const sidebarList = new MockEl("div", [], "watch-queue-list");
const sidebarCount = new MockEl("span", [], "watch-queue-count");
const sidebarClear = new MockEl("button", ["hidden"], "watch-queue-clear");

const globalPopover = new MockEl("div", [], "global-queue-popover");
let popoverHidden = false;
globalPopover.hidePopover = () => {{ popoverHidden = true; }};
const globalList = new MockEl("div", [], "global-queue-list");
const globalCount = new MockEl("span", [], "global-queue-count");
const globalClear = new MockEl("button", ["hidden"], "global-queue-clear");
const globalPlay = new MockEl("button", ["hidden"], "global-queue-play");

const desktopBtn = new MockEl("button", [], "desktop-queue-btn");
const desktopBadge = new MockEl("span", ["hidden"], "desktop-queue-badge");
desktopBadge.setAttribute("data-queue-badge", "");
const mobileBtn = new MockEl("button", [], "mobile-queue-btn");
const mobileBadge = new MockEl("span", ["hidden"], "mobile-queue-badge");
mobileBadge.setAttribute("data-queue-badge", "");

const byId = new Map([
  ["watch-queue-card", sidebarCard],
  ["watch-queue-list", sidebarList],
  ["watch-queue-count", sidebarCount],
  ["watch-queue-clear", sidebarClear],
  ["global-queue-popover", globalPopover],
  ["global-queue-list", globalList],
  ["global-queue-count", globalCount],
  ["global-queue-clear", globalClear],
  ["global-queue-play", globalPlay],
  ["desktop-queue-btn", desktopBtn],
  ["desktop-queue-badge", desktopBadge],
  ["mobile-queue-btn", mobileBtn],
  ["mobile-queue-badge", mobileBadge],
]);

const doc = new EventTarget();
doc.readyState = "complete";
doc.getElementById = (id) => byId.get(id) || null;
doc.querySelectorAll = (sel) => (sel === "[data-queue-badge]" ? [desktopBadge, mobileBadge] : []);
doc.createElement = (tag) => new MockEl(tag);
doc.createElementNS = (_ns, tag) => new MockEl(tag);
doc.createDocumentFragment = () => new MockEl("frag");

let navigated = null;
const announcements = [];
const win = new EventTarget();
win.localStorage = localStorageMock;
win.location = {{ assign: (u) => {{ navigated = u; }}, set href(u) {{ navigated = u; }} }};
win.I18n = {{
  t: (k, vars) => {{
    let out = String(k);
    if (vars) Object.keys(vars).forEach((vk) => {{ out = out.split("%(" + vk + ")s").join(String(vars[vk])); }});
    return out;
  }},
}};

const ctx = {{
  console,
  document: doc,
  window: win,
  localStorage: localStorageMock,
  URL,
  encodeURIComponent,
  Event,
}};
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
win.helpers.announce = (msg) => announcements.push(msg);
vm.runInNewContext(fs.readFileSync({str(WATCH_QUEUE_JS)!r}, "utf8"), ctx);
const Q = win.MikuWatchQueue;

// Empty state hides sidebar card, badges, and popover action buttons
if (!sidebarCard.classList.contains("hidden")) throw new Error("Expected empty sidebar card hidden");
if (!desktopBadge.classList.contains("hidden") || !mobileBadge.classList.contains("hidden")) {{
  throw new Error("Expected empty badges hidden");
}}
if (!globalPlay.classList.contains("hidden") || !globalClear.classList.contains("hidden")) {{
  throw new Error("Expected empty popover buttons hidden");
}}

// Adding items reveals sidebar card, populates both lists, updates badges & labels
Q.add({{ bvid: "BV1aa0000001", title: "First Video", author: "Creator 1", duration: "04:10", pic: "/proxy/pic/a.jpg" }});
Q.add({{ bvid: "BV1bb0000002", title: "Second Video", author: "Creator 2", duration: "06:20", pic: "/proxy/pic/b.jpg" }});

if (sidebarCard.classList.contains("hidden")) throw new Error("Expected sidebar card visible when non-empty");
if (sidebarCount.textContent !== "2" || globalCount.textContent !== "2") throw new Error("Expected count 2");
if (sidebarList.children.length !== 2) throw new Error("Expected 2 rows in sidebar list");
if (globalList.children.length !== 0) throw new Error("Expected global popover list to defer rendering while closed");
const openEvt = new Event("toggle");
openEvt.newState = "open";
globalPopover.dispatchEvent(openEvt);
if (globalList.children.length !== 2) throw new Error("Expected 2 rows in global popover list after opening");
if (desktopBadge.classList.contains("hidden") || desktopBadge.textContent !== "2") throw new Error("Expected desktop badge 2");
if (mobileBadge.classList.contains("hidden") || mobileBadge.textContent !== "2") throw new Error("Expected mobile badge 2");
if (desktopBtn.getAttribute("aria-label") !== "Watch Queue (2)") throw new Error("Expected desktop aria-label Watch Queue (2)");
if (globalPlay.classList.contains("hidden") || globalClear.classList.contains("hidden")) throw new Error("Expected popover buttons visible");

// Play queue launches first item with ato=1, consumes it, hides popover, updates remaining count to 1
const playClick = new Event("click");
Object.defineProperty(playClick, "target", {{ value: globalPlay }});
playClick.preventDefault = () => {{}};
doc.dispatchEvent(playClick);
if (navigated !== "/video/BV1aa0000001?ato=1") throw new Error("Expected Play queue to navigate to first item with ato=1, got " + navigated);
if (!popoverHidden) throw new Error("Expected Play queue to close popover");
if (Q.load().length !== 1 || desktopBadge.textContent !== "1") throw new Error("Expected 1 item left after Play queue");

// Removing last item hides sidebar card and badges again
Q.remove("BV1bb0000002");
if (!sidebarCard.classList.contains("hidden")) throw new Error("Expected sidebar card hidden when emptied");
if (!desktopBadge.classList.contains("hidden") || !mobileBadge.classList.contains("hidden")) throw new Error("Expected badges hidden when emptied");

// Cross-tab storage event updates sidebar card, popover, and badges
store.set("miku_watch_queue_v1", JSON.stringify({{ version: 1, items: [{{ bvid: "BV1cc0000003", title: "Cross Tab", pic: "/proxy/pic/c.jpg" }}] }}));
const storageEvt = new Event("storage");
storageEvt.key = "miku_watch_queue_v1";
win.dispatchEvent(storageEvt);
if (sidebarCard.classList.contains("hidden") || globalCount.textContent !== "1" || desktopBadge.textContent !== "1") {{
  throw new Error("Expected cross-tab storage event to sync sidebar card, popover, and badges");
}}
"""
        self._run_node(script)

    def test_clear_undo_snackbar_and_full_queue_feedback(self):
        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

function createDomEnv() {{
  const doc = new globalThis.EventTarget();
  doc.readyState = "complete";
  doc.body = new MockEl("body");
  doc.documentElement = new MockEl("html");
  doc.createElement = (tag) => createMockElement(tag);
  doc.createElementNS = (_ns, tag) => createMockElement(tag);
  doc.createDocumentFragment = () => createMockFragment();
  doc.getElementById = (id) => doc.body.querySelector("#" + id);
  doc.querySelector = (sel) => doc.body.querySelector(sel);
  doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);
  const win = new globalThis.EventTarget();
  return {{ document: doc, window: win }};
}}

function assertEq(actual, expected, label) {{
  if (actual !== expected) {{
    throw new Error(label + ": expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }}
}}

const dom = createDomEnv();
const store = new Map();
const localStorageMock = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => {{ store.set(k, String(v)); }},
  removeItem: (k) => {{ store.delete(k); }},
}};

const timers = [];
let nextTimerId = 1;
const fakeSetTimeout = (fn, ms) => {{
  const id = nextTimerId++;
  timers.push({{ id, fn, ms, cleared: false }});
  return id;
}};
const fakeClearTimeout = (id) => {{
  const t = timers.find((x) => x.id === id);
  if (t) t.cleared = true;
}};

const listEl = new MockEl("div", {{ id: "watch-queue-list" }});
const countEl = new MockEl("span", {{ id: "watch-queue-count", textContent: "0" }});
const clearBtn = new MockEl("button", {{ id: "watch-queue-clear", classes: ["hidden"] }});
const addOverflowBtn = new MockEl("button");
addOverflowBtn.setAttribute("data-queue-add", "");
addOverflowBtn.setAttribute("data-bvid", "BV9999999999");
addOverflowBtn.setAttribute("data-title", "Overflow Video");
dom.document.body.append(listEl, countEl, clearBtn, addOverflowBtn);

const ctx = {{
  console,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  Intl,
  URL,
  encodeURIComponent,
  Event: globalThis.Event,
  setTimeout: fakeSetTimeout,
  clearTimeout: fakeClearTimeout,
  document: dom.document,
  window: dom.window,
  localStorage: localStorageMock,
}};
ctx.window.localStorage = localStorageMock;
ctx.window.I18N = {{ locale: "en", msgs: {{}} }};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(WATCH_QUEUE_JS)!r}, "utf8"), ctx);

const Q = ctx.window.MikuWatchQueue;
Q.add({{ bvid: "BV1000000001", title: "Alpha" }});
Q.add({{ bvid: "BV1000000002", title: "Beta" }});
Q.add({{ bvid: "BV1000000003", title: "Gamma" }});
assertEq(countEl.textContent, "3", "count before clear");

const clearEv = new globalThis.Event("click");
Object.defineProperty(clearEv, "target", {{ value: clearBtn }});
dom.document.dispatchEvent(clearEv);

assertEq(Q.load().length, 0, "queue cleared immediately");
assertEq(countEl.textContent, "0", "count after clear");
const snackbar = dom.document.getElementById("m3-snackbar");
if (!snackbar || snackbar.classList.contains("hidden")) {{
  throw new Error("Expected undo snackbar to be visible");
}}
assertEq(
  snackbar.querySelector("[data-snackbar-message]").textContent,
  "Cleared 3 videos from queue",
  "cleared message"
);
const undoBtn = snackbar.querySelector("[data-snackbar-action]");
assertEq(undoBtn.textContent, "Undo", "undo button label");
const clearTimer = timers.find((t) => t.ms === 6000 && !t.cleared);
if (!clearTimer) throw new Error("Expected 6-second snackbar timer");

undoBtn.dispatchEvent(new globalThis.Event("click"));
const restored = Q.load();
assertEq(restored.length, 3, "restored count");
assertEq(restored.map((x) => x.bvid).join(","), "BV1000000001,BV1000000002,BV1000000003", "original order");

// Snapshot cleared when a new video is added after clear
dom.document.dispatchEvent(clearEv);
assertEq(Q.load().length, 0, "cleared again");
Q.add({{ bvid: "BV2000000001", title: "Fresh" }});
const staleUndo = dom.document.getElementById("m3-snackbar").querySelector("[data-snackbar-action]");
if (staleUndo) staleUndo.dispatchEvent(new globalThis.Event("click"));
assertEq(Q.load().map((x) => x.bvid).join(","), "BV2000000001", "snapshot cleared after add()");

// Fill queue to 50 and verify 50 / 50 header and error snackbar on 51st add
Q.clear();
for (let i = 0; i < 50; i++) {{
  Q.add({{ bvid: "BV" + String(i).padStart(10, "0"), title: "Item " + i }});
}}
assertEq(countEl.textContent, "50 / 50", "full queue header count");
assertEq(countEl.classList.contains("text-error"), true, "full queue error highlight");

const addEv = new globalThis.Event("click");
Object.defineProperty(addEv, "target", {{ value: addOverflowBtn }});
dom.document.dispatchEvent(addEv);

assertEq(snackbar.getAttribute("data-tone"), "error", "full queue snackbar tone");
assertEq(
  snackbar.querySelector("[data-snackbar-message]").textContent,
  "Watch queue is full (50/50)",
  "full queue snackbar message"
);
assertEq(Q.load().length, 50, "queue intact at 50");
"""
        self._run_node(script)

    def test_all_new_translations_present_in_six_locales(self):
        required_keys = [
            "Up Next",
            "Autoplay",
            "Play now",
            "Play queue",
            "Playing queue",
            "Watch Queue",
            "Watch Queue (%(count)s)",
            "Clear",
            "Queue is empty",
            "Add to queue",
            "Up Next in %(seconds)ss",
            "Up Next: %(title)s",
            "Autoplay canceled",
            "Remove from queue",
            "Next",
            "Move up",
            "Move down",
            "Removed from queue",
            "Added to queue",
            "Watch queue is full (%(max)s/%(max)s)",
            "Moved up in queue",
            "Moved down in queue",
            "Cleared %(count)s video from queue",
            "Cleared %(count)s videos from queue",
            "Undo",
            "Queue restored",
            "Failed to load comments",
            "No comments yet",
            "Load failed. Tap to retry",
            "Couldn't switch to Newest comments",
            "Couldn't switch to Hot comments",
        ]
        for loc in ("de", "ja", "ko", "uk", "zh_CN", "zh_TW"):
            catalog_path = ROOT / "locales" / loc / "LC_MESSAGES" / "messages.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            for key in required_keys:
                self.assertIn(key, catalog, f"Missing {key!r} in {loc}")
                val = catalog[key]
                if isinstance(val, list):
                    self.assertTrue(all(str(x).strip() for x in val), f"Empty plural translation for {key!r} in {loc}")
                else:
                    self.assertTrue(str(val).strip(), f"Empty translation for {key!r} in {loc}")

    def test_in_memory_cache_and_lazy_global_popover(self):
        dom_mock = ROOT / "tests" / "js" / "dom_mock.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockElement, createMockFragment }} = require({str(dom_mock)!r});

let getItemCalls = 0;
const store = new Map([
  [
    "miku_watch_queue_v1",
    JSON.stringify({{
      version: 1,
      items: [{{ bvid: "BV1aa0000001", title: "Initial", pic: "/proxy/pic/a.jpg" }}],
    }}),
  ],
]);
const localStorageMock = {{
  getItem: (k) => {{
    getItemCalls += 1;
    return store.has(k) ? store.get(k) : null;
  }},
  setItem: (k, v) => {{ store.set(k, String(v)); }},
  removeItem: (k) => {{ store.delete(k); }},
}};

const popover = new MockEl("div", {{ id: "global-queue-popover" }});
const globalList = new MockEl("div", {{ id: "global-queue-list" }});
const byId = new Map([
  ["global-queue-popover", popover],
  ["global-queue-list", globalList],
]);

const doc = new globalThis.EventTarget();
doc.readyState = "complete";
doc.getElementById = (id) => byId.get(id) || null;
doc.querySelectorAll = () => [];
doc.createElement = (tag) => createMockElement(tag);
doc.createElementNS = (_ns, tag) => createMockElement(tag);
doc.createDocumentFragment = () => createMockFragment();

const win = new globalThis.EventTarget();
win.localStorage = localStorageMock;
win.I18n = {{ t: (k) => k }};

const ctx = {{
  console,
  document: doc,
  window: win,
  localStorage: localStorageMock,
  URL,
  encodeURIComponent,
  Event: globalThis.Event,
}};
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(HELPERS_JS.with_name("danmaku_settings.js"))!r}, "utf8"), ctx);
vm.runInNewContext(fs.readFileSync({str(WATCH_QUEUE_JS)!r}, "utf8"), ctx);
const Q = win.MikuWatchQueue;

if (getItemCalls !== 1) throw new Error("Expected single initial localStorage.getItem, got " + getItemCalls);
if (globalList.children.length !== 0) throw new Error("Expected closed popover list to remain unrendered");

// Shallow copy protection
const snap = Q.load();
snap.push({{ bvid: "BV1zz0000099", title: "Mutated" }});
if (Q.load().length !== 1) throw new Error("Mutating load() return value must not corrupt cache");

// Operations served from memory without extra localStorage.getItem calls
if (!Q.has("BV1aa0000001") || Q.has("BV1bb0000002")) throw new Error("Unexpected has() result");
Q.add({{ bvid: "BV1bb0000002", title: "Second", pic: "/proxy/pic/b.jpg" }});
Q.move("BV1bb0000002", -1);
if (Q.peekNext("BV1bb0000002").bvid !== "BV1aa0000001") throw new Error("Unexpected peekNext");
Q.remove("BV1aa0000001");
if (getItemCalls !== 1) throw new Error("Expected 0 extra localStorage.getItem calls, got " + getItemCalls);
if (globalList.children.length !== 0) throw new Error("Expected popover list still skipped while closed");

// Opening popover renders #global-queue-list
const openEvt = new globalThis.Event("toggle");
openEvt.newState = "open";
popover.dispatchEvent(openEvt);
if (globalList.children.length !== 1) throw new Error("Expected 1 row after opening popover");

// Closing popover stops rendering on subsequent updates
const closeEvt = new globalThis.Event("toggle");
closeEvt.newState = "closed";
popover.dispatchEvent(closeEvt);
Q.add({{ bvid: "BV1cc0000003", title: "Third", pic: "/proxy/pic/c.jpg" }});
if (globalList.children.length !== 1) throw new Error("Expected closed popover not to re-render");

// Cross-tab storage event invalidates cache and re-reads localStorage once
store.set(
  "miku_watch_queue_v1",
  JSON.stringify({{ version: 1, items: [{{ bvid: "BV1dd0000004", title: "CrossTab", pic: "/proxy/pic/d.jpg" }}] }})
);
const storageEvt = new globalThis.Event("storage");
storageEvt.key = "miku_watch_queue_v1";
win.dispatchEvent(storageEvt);
if (getItemCalls !== 2) throw new Error("Expected cache invalidation on storage event, got " + getItemCalls);
if (!Q.has("BV1dd0000004") || Q.has("BV1bb0000002")) throw new Error("Expected cross-tab state after storage event");

// Non-localStorage storageArea events (e.g. sessionStorage) are ignored
const sessionStorageArea = {{ getItem() {{ return null; }} }};
const sessionEvt = new globalThis.Event("storage");
sessionEvt.key = null;
sessionEvt.storageArea = sessionStorageArea;
win.dispatchEvent(sessionEvt);
if (getItemCalls !== 2) throw new Error("Expected sessionStorage event to be ignored, got " + getItemCalls);
if (!Q.has("BV1dd0000004")) throw new Error("Expected queue cache unchanged after sessionStorage event");

// localStorage.clear() fires storage event with key === null -> invalidates cache and clears Undo snapshot
let snackbarAction = null;
win.helpers.showSnackbar = function (_msg, opts) {{
  snackbarAction = opts && opts.onAction ? opts.onAction : null;
}};
const clearBtn = new MockEl("button", {{ id: "watch-queue-clear" }});
clearBtn.closest = (sel) => (sel.includes("#watch-queue-clear") ? clearBtn : null);
const clearClick = new globalThis.Event("click");
Object.defineProperty(clearClick, "target", {{ value: clearBtn }});
doc.dispatchEvent(clearClick);
if (typeof snackbarAction !== "function") throw new Error("Expected Undo snackbar action after clear");

store.clear();
const clearAllEvt = new globalThis.Event("storage");
clearAllEvt.key = null;
clearAllEvt.storageArea = win.localStorage;
win.dispatchEvent(clearAllEvt);
if (getItemCalls !== 3) throw new Error("Expected cache invalidation on key=null storage event, got " + getItemCalls);
if (Q.load().length !== 0) throw new Error("Expected empty queue after localStorage.clear() storage event");

// Clicking Undo after cross-tab clear must not resurrect clearedSnapshot
snackbarAction();
if (Q.load().length !== 0) throw new Error("Expected Undo after cross-tab invalidation not to restore cleared items");
"""
        self._run_node(script)


if __name__ == "__main__":
    unittest.main()
