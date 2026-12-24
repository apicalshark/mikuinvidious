# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import shutil
import subprocess
import unittest
from pathlib import Path

from template_test_helpers import create_template_env

ROOT = Path(__file__).resolve().parent.parent
MODERN_TEMPLATES = ROOT / "templates" / "themes" / "modern"
BASE_HTML = MODERN_TEMPLATES / "base.html"
HOME_HTML = MODERN_TEMPLATES / "home.html"
SEARCH_HTML = MODERN_TEMPLATES / "search.html"
SPACE_HTML = MODERN_TEMPLATES / "space.html"
VIDEO_HTML = MODERN_TEMPLATES / "video.html"
HISTORY_HTML = MODERN_TEMPLATES / "history.html"
WATCH_HISTORY_JS = ROOT / "static" / "themes" / "modern" / "js" / "watch_history.js"
WATCH_PROGRESS_CARDS_JS = ROOT / "static" / "themes" / "modern" / "js" / "watch_progress_cards.js"
WATCH_SCRIPTS = (
    "watch_history.min.js",
    "watch_progress_cards.min.js",
)
CARD_TEMPLATES = (HOME_HTML, SEARCH_HTML, SPACE_HTML, VIDEO_HTML)
UNUSED_WATCH_TEMPLATES = (
    "author.html",
    "bangumi_index.html",
    "convert.html",
    "error.html",
    "licenses.html",
    "pref.html",
    "privacy.html",
    "read.html",
    "search_article.html",
    "search_user.html",
)


def _find_node() -> str | None:
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if not node_bin:
        brew_node = "/home/linuxbrew/.linuxbrew/bin/node"
        if os.path.exists(brew_node) and os.access(brew_node, os.X_OK):
            node_bin = brew_node
    return node_bin


class WatchProgressCardTemplateTests(unittest.TestCase):
    def setUp(self):
        self.env = create_template_env()

    def test_m3_card_emits_data_watch_vid_only_for_non_live_cards(self):
        vod_tpl = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_card %}
            {{ m3_card('VOD Title', '/video/BV1xx411c7mD', 'pic.jpg', duration='10:00', bvid='BV1xx411c7mD') }}
        """)
        vod_html = vod_tpl.render()
        self.assertIn('data-watch-vid="BV1xx411c7mD"', vod_html)

        live_tpl = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_card %}
            {{ m3_card('Live Title', '/live/12345', 'pic.jpg', duration='LIVE', is_live=True, room_id='12345', bvid='BV1xx411c7mD') }}
        """)
        live_html = live_tpl.render()
        self.assertNotIn("data-watch-vid", live_html)

    def test_base_html_omits_watch_scripts_and_card_templates_scope_them(self):
        base_html = BASE_HTML.read_text(encoding="utf-8")
        for script in WATCH_SCRIPTS:
            self.assertNotIn(script, base_html)
        self.assertEqual(base_html.count("watch_queue.min.js"), 1)

        for template_path in CARD_TEMPLATES:
            html = template_path.read_text(encoding="utf-8")
            for script in WATCH_SCRIPTS:
                self.assertIn(script, html, f"Expected {script} in {template_path.name}")
            self.assertNotIn(
                "watch_queue.min.js", html, f"Unexpected duplicate watch_queue.min.js in {template_path.name}"
            )
            self.assertLess(
                html.index("watch_history.min.js"),
                html.index("watch_progress_cards.min.js"),
                f"Expected watch_history.min.js before watch_progress_cards.min.js in {template_path.name}",
            )

    def test_video_html_loads_watch_history_once_and_queues_outside_owner_guard(self):
        html = VIDEO_HTML.read_text(encoding="utf-8")
        self.assertEqual(html.count("watch_history.min.js"), 1)
        lowerbody = html.split("{% block lowerbody %}", 1)[1]
        self.assertIn("{% endif %}", lowerbody)
        after_owner_guard = lowerbody.split("{% endif %}", 1)[1]
        self.assertIn("watch_progress_cards.min.js", after_owner_guard)
        self.assertNotIn("watch_queue.min.js", html)

    def test_unused_modern_templates_omit_watch_scripts(self):
        for name in UNUSED_WATCH_TEMPLATES:
            html = (MODERN_TEMPLATES / name).read_text(encoding="utf-8")
            for script in WATCH_SCRIPTS:
                self.assertNotIn(script, html, f"Unexpected {script} in {name}")

    def test_video_html_emits_data_watch_vid_on_recommended_thumbnails(self):
        html = VIDEO_HTML.read_text(encoding="utf-8")
        self.assertIn("data-watch-vid=\"{{ rv['bvid'] }}\"", html)
        self.assertIn('data-watch-compact="1"', html)

    def test_history_html_has_no_watch_vid_or_images(self):
        html = HISTORY_HTML.read_text(encoding="utf-8")
        self.assertNotIn("data-watch-vid", html)
        self.assertNotIn("<img", html.lower())
        self.assertIn("watch_history.min.js", html)
        self.assertLess(html.index("watch_history.min.js"), html.index("history_page.min.js"))
        self.assertNotIn("watch_progress_cards.min.js", html)
        self.assertNotIn("watch_queue.min.js", html)

    def test_media_card_badges_omit_backdrop_blur(self):
        for path in (
            MODERN_TEMPLATES / "components" / "m3_components.html",
            MODERN_TEMPLATES / "bangumi_index.html",
            VIDEO_HTML,
            WATCH_PROGRESS_CARDS_JS,
        ):
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("backdrop-blur-md", content, f"Unexpected backdrop-blur-md in {path.name}")


class WatchProgressCardBehaviorTests(unittest.TestCase):
    def test_batched_lookup_and_card_hydration(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        test_script = f"""
const fs = require("fs");
const {{ EventTarget }} = globalThis;

function createMockIndexedDB(initialRows) {{
  const data = new Map(initialRows.map((r) => [r.key, JSON.parse(JSON.stringify(r))]));
  let txCount = 0;
  let lastMode = null;
  let getCount = 0;
  let openCount = 0;
  const hasDb = initialRows.length > 0;

  const db = {{
    objectStoreNames: {{ contains: () => true }},
    transaction(name, mode) {{
      txCount += 1;
      lastMode = mode;
      const store = {{
        get(key) {{
          getCount += 1;
          const req = {{
            onsuccess: null,
            result: data.has(key) ? JSON.parse(JSON.stringify(data.get(key))) : undefined,
          }};
          queueMicrotask(() => req.onsuccess && req.onsuccess());
          return req;
        }},
      }};
      const tx = {{
        oncomplete: null,
        onerror: null,
        onabort: null,
        objectStore: () => store,
      }};
      queueMicrotask(() => queueMicrotask(() => tx.oncomplete && tx.oncomplete()));
      return tx;
    }},
    close() {{}},
  }};

  return {{
    stats: () => ({{ txCount, lastMode, getCount, openCount }}),
    databases: () => Promise.resolve(hasDb ? [{{ name: "miku_watch_history", version: 1 }}] : []),
    open() {{
      openCount += 1;
      const req = {{ result: db, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null }};
      queueMicrotask(() => req.onsuccess && req.onsuccess());
      return req;
    }},
  }};
}}

class MockEl {{
  constructor(tag = "div") {{
    this.tagName = tag.toUpperCase();
    this.attrs = new Map();
    this.style = {{}};
    this.textContent = "";
    this.className = "";
    this.children = [];
    this.parentNode = null;
  }}
  get nextSibling() {{
    if (!this.parentNode) return null;
    const idx = this.parentNode.children.indexOf(this);
    return idx >= 0 && idx + 1 < this.parentNode.children.length
      ? this.parentNode.children[idx + 1]
      : null;
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.has(k) ? this.attrs.get(k) : null; }}
  appendChild(child) {{
    child.parentNode = this;
    this.children.push(child);
    return child;
  }}
  insertBefore(newNode, refNode) {{
    newNode.parentNode = this;
    if (!refNode) {{
      this.children.push(newNode);
      return newNode;
    }}
    const idx = this.children.indexOf(refNode);
    if (idx === -1) {{
      this.children.push(newNode);
    }} else {{
      this.children.splice(idx, 0, newNode);
    }}
    return newNode;
  }}
  _matches(selector) {{
    if (selector === "img") return this.tagName === "IMG";
    const attrMatch = selector.match(/^\\[([a-zA-Z0-9_-]+)\\]$/);
    if (attrMatch) return this.attrs.has(attrMatch[1]);
    return false;
  }}
  querySelectorAll(selector) {{
    const found = [];
    const walk = (node) => {{
      for (const child of node.children) {{
        if (child._matches(selector)) found.push(child);
        walk(child);
      }}
    }};
    walk(this);
    return found;
  }}
  querySelector(selector) {{
    return this.querySelectorAll(selector)[0] || null;
  }}
}}

const now = Date.now();
const mockIdb = createMockIndexedDB([
  {{
    key: "BV1pa411c7mD:0",
    vid: "BV1pa411c7mD",
    idx: 0,
    title: "Partially Watched",
    duration: 1000,
    position: 350,
    progress: 35,
    completed: false,
    watchedAt: now,
  }},
  {{
    key: "BV1co411c7mD:0",
    vid: "BV1co411c7mD",
    idx: 0,
    title: "Completed Video",
    duration: 500,
    position: 470,
    progress: 94,
    completed: true,
    watchedAt: now,
  }},
  {{
    key: "BV1sh411c7mD:0",
    vid: "BV1sh411c7mD",
    idx: 0,
    title: "Too Short",
    duration: 500,
    position: 3,
    progress: 1,
    completed: false,
    watchedAt: now,
  }},
]);

const lsMap = new Map();
const root = new MockEl("div");

function makeCard(vid, compact = false) {{
  const card = new MockEl("a");
  if (vid) card.setAttribute("data-watch-vid", vid);
  if (compact) card.setAttribute("data-watch-compact", "1");
  const img = new MockEl("img");
  const dur = new MockEl("span");
  dur.textContent = "12:34";
  card.appendChild(img);
  card.appendChild(dur);
  root.appendChild(card);
  return card;
}}

const partialCard = makeCard("BV1pa411c7mD");
const completedCard = makeCard("BV1co411c7mD");
const compactCompletedCard = makeCard("BV1co411c7mD", true);
const shortCard = makeCard("BV1sh411c7mD");
const unwatchedCard = makeCard("BV1un411c7mD");
const liveCard = makeCard("");

const doc = new EventTarget();
doc.readyState = "loading";
doc.createElement = (tag) => new MockEl(tag);
doc.querySelectorAll = (sel) => root.querySelectorAll(sel);
doc.querySelector = (sel) => root.querySelector(sel);

globalThis.document = doc;
globalThis.I18n = {{
  t: (msg, params) => (params && params.time ? msg.replace("%(time)s", params.time) : msg),
}};
globalThis.window = {{
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
  }},
  location: {{ href: "http://localhost:8000/" }},
}};
globalThis.localStorage = globalThis.window.localStorage;
globalThis.indexedDB = mockIdb;

eval(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js")!r}, "utf8"));
eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));
eval(fs.readFileSync({str(WATCH_PROGRESS_CARDS_JS)!r}, "utf8"));

(async () => {{
  const optInCount = await window.MikuWatchProgressCards.hydrate(root);
  if (optInCount !== 0 || mockIdb.stats().txCount !== 0) {{
    throw new Error("Expected hydration to skip before watch history opt-in");
  }}
  window.MikuWatchHistory.setEnabled(true);

  const count = await window.MikuWatchProgressCards.hydrate(root);
  if (count !== 3) {{
    throw new Error("Expected 3 hydrated cards (partial + 2 completed), got " + count);
  }}

  const stats = mockIdb.stats();
  if (stats.txCount !== 1 || stats.lastMode !== "readonly") {{
    throw new Error("Expected single readonly transaction, got " + JSON.stringify(stats));
  }}
  if (stats.getCount !== 4) {{
    throw new Error("Expected 4 deduplicated vid lookups, got " + stats.getCount);
  }}

  const partialBar = partialCard.querySelector("[data-watch-progress]");
  if (!partialBar) throw new Error("Missing progress bar on partial card");
  if (partialBar.getAttribute("role") !== "progressbar") throw new Error("Missing progressbar role");
  if (partialBar.getAttribute("aria-valuenow") !== "35") {{
    throw new Error("Expected aria-valuenow=35, got " + partialBar.getAttribute("aria-valuenow"));
  }}
  if (partialBar.getAttribute("aria-label") !== "Resume at 5:50") {{
    throw new Error("Unexpected partial aria-label: " + partialBar.getAttribute("aria-label"));
  }}
  if (partialBar.children[0].style.width !== "35%") {{
    throw new Error("Expected width 35%, got " + partialBar.children[0].style.width);
  }}
  if (partialCard.querySelector("[data-watch-badge]")) {{
    throw new Error("Partial card must not show Watched badge");
  }}
  if (partialCard.querySelector("[data-watch-dim]")) {{
    throw new Error("Partial card must not show dimmed overlay");
  }}

  const compBar = completedCard.querySelector("[data-watch-progress]");
  const compBadge = completedCard.querySelector("[data-watch-badge]");
  const compDim = completedCard.querySelector("[data-watch-dim]");
  if (!compBar || !compBadge || !compDim) {{
    throw new Error("Completed card missing bar, badge, or dim overlay");
  }}
  if (compBar.getAttribute("aria-valuenow") !== "100" || compBar.children[0].style.width !== "100%") {{
    throw new Error("Completed card must show 100% progress");
  }}
  if (compBar.getAttribute("aria-label") !== "Watched") {{
    throw new Error("Unexpected completed aria-label: " + compBar.getAttribute("aria-label"));
  }}
  const dimIdx = completedCard.children.indexOf(compDim);
  const imgIdx = completedCard.children.findIndex((c) => c.tagName === "IMG");
  const durIdx = completedCard.children.findIndex((c) => c.tagName === "SPAN" && c.textContent === "12:34");
  if (!(dimIdx === imgIdx + 1 && dimIdx < durIdx)) {{
    throw new Error("Dim overlay must be inserted immediately after <img> and before duration pill");
  }}

  if (!compactCompletedCard.querySelector("[data-watch-badge]")) {{
    throw new Error("Compact completed card missing Watched badge");
  }}

  if (shortCard.querySelector("[data-watch-progress]")) {{
    throw new Error("Video below MIN_RESUME_SECONDS must not show progress bar");
  }}
  if (unwatchedCard.querySelector("[data-watch-progress]") || liveCard.querySelector("[data-watch-progress]")) {{
    throw new Error("Unwatched and live cards must not show progress bars");
  }}

  const secondCount = await window.MikuWatchProgressCards.hydrate(root);
  if (secondCount !== 0) {{
    throw new Error("Re-hydration should be idempotent, got " + secondCount);
  }}
  if (completedCard.querySelectorAll("[data-watch-progress]").length !== 1) {{
    throw new Error("Duplicate progress bar injected on re-hydration");
  }}

  window.MikuWatchHistory.setEnabled(false);
  const disabledRoot = new MockEl("div");
  const disabledCard = new MockEl("a");
  disabledCard.setAttribute("data-watch-vid", "BV1co411c7mD");
  disabledRoot.appendChild(disabledCard);
  const disabledCount = await window.MikuWatchProgressCards.hydrate(disabledRoot);
  if (disabledCount !== 0 || disabledCard.querySelector("[data-watch-progress]")) {{
    throw new Error("Hydration must skip silently when watch history is disabled");
  }}

  window.MikuWatchHistory.setEnabled(true);
  const emptyRoot = new MockEl("div");
  const txBeforeEmpty = mockIdb.stats().txCount;
  const emptyCount = await window.MikuWatchProgressCards.hydrate(emptyRoot);
  if (emptyCount !== 0 || mockIdb.stats().txCount !== txBeforeEmpty) {{
    throw new Error("Page with zero cards must not open IndexedDB");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_enabled_without_existing_db_skips_indexeddb_open(self):
        node_bin = _find_node()
        if not node_bin:
            raise unittest.SkipTest("node executable not found")

        test_script = f"""
const fs = require("fs");
let openCount = 0;
const lsMap = new Map([["miku_watch_history_enabled", "1"]]);
globalThis.window = {{
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
}};
globalThis.localStorage = globalThis.window.localStorage;
globalThis.indexedDB = {{
  databases: () => Promise.resolve([]),
  open() {{
    openCount += 1;
    throw new Error("indexedDB.open must not be called when database does not exist");
  }},
}};
eval(fs.readFileSync({str(ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js")!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));

(async () => {{
  const H = window.MikuWatchHistory;
  const byVids = await H.getEntriesByVids(["BV1pa411c7mD"]);
  const byKeys = await H.getEntriesByKeys(["BV1pa411c7mD:0"]);
  const single = await H.getEntry("BV1pa411c7mD", 0);
  if (byVids.size !== 0 || byKeys.size !== 0 || single !== null || openCount !== 0) {{
    throw new Error("Expected empty results with 0 indexedDB.open calls, got openCount=" + openCount);
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
