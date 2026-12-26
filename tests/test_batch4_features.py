# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import pathlib
import unittest
from unittest.mock import AsyncMock, patch

import miku.app  # noqa: F401
from miku.api import search as bili_search
from miku.api import user as bili_user
from miku.media import transformers
from miku.state import app
from miku.views import home as home_views
from node_test_helpers import DOM_MOCK_PATH, assert_node_script

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
JS_DIR = REPO_ROOT / "static" / "themes" / "modern" / "js"
TPL_DIR = REPO_ROOT / "templates" / "themes" / "modern"


class Batch4SearchAndChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_bangumi_ft_and_filters(self):
        bangumi_item = {
            "season_id": 28770,
            "title": '<em class="keyword">Miku</em> Anime',
            "cover": "https://i0.hdslb.com/bfs/bangumi/cover.jpg",
            "styles": "Music/Sci-Fi",
            "areas": "Japan",
            "index_show": "12 episodes",
            "season_type_name": "Anime",
            "desc": "A story about Miku.",
            "media_score": {"score": 9.8, "user_count": 1234},
        }
        card = transformers.transform_bangumi_card(bangumi_item)
        self.assertIsNotNone(card)
        self.assertEqual(card["url"], "/bangumi/view/28770")
        self.assertEqual(card["title"], "Miku Anime")
        self.assertEqual(card["score"], 9.8)

        mock_search = AsyncMock(
            return_value={
                "result": [bangumi_item],
                "page": 1,
                "numPages": 2,
                "numResults": 1,
            }
        )
        with (
            patch("miku.views.home.search.search_by_type", new=mock_search),
            patch("miku.views.home.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.home.cache_set", new=AsyncMock()),
        ):
            async with app.test_client() as client:
                resp = await client.get("/search?q=miku&t=bangumi")
                self.assertEqual(resp.status_code, 200)
                html = await resp.get_data(as_text=True)
                self.assertIn("/bangumi/view/28770", html)
                self.assertIn("Miku Anime", html)
                self.assertEqual(
                    mock_search.await_args.kwargs["search_type"],
                    bili_search.SearchObjectType.BANGUMI,
                )

                resp_ft = await client.get("/search?q=miku&t=ft")
                self.assertEqual(resp_ft.status_code, 200)
                self.assertEqual(
                    mock_search.await_args.kwargs["search_type"],
                    bili_search.SearchObjectType.FT,
                )

                mock_search.reset_mock()
                mock_search.return_value = {
                    "result": [],
                    "page": 1,
                    "numPages": 3,
                    "numResults": 0,
                }
                resp_vid = await client.get("/search?q=miku&t=video&duration=2&pubtime=7d&tids=3&sort=click")
                self.assertEqual(resp_vid.status_code, 200)
                vid_html = await resp_vid.get_data(as_text=True)
                self.assertIn('data-collapse-toggle="search-filters-drawer"', vid_html)
                self.assertIn("duration=2", vid_html)
                self.assertIn("pubtime=7d", vid_html)
                self.assertIn("tids=3", vid_html)
                kwargs = mock_search.await_args.kwargs
                self.assertEqual(kwargs["time_range"], 30)
                self.assertEqual(kwargs["video_zone_type"], 3)
                self.assertIn("time_start", kwargs)
                self.assertIn("time_end", kwargs)

                mock_search.reset_mock()
                resp_art = await client.get("/search?q=miku&t=article&category_id=2")
                self.assertEqual(resp_art.status_code, 200)
                art_kwargs = mock_search.await_args.kwargs
                self.assertEqual(art_kwargs["category_id"], bili_search.CategoryTypeArticle.Anime)

        k_default = home_views._search_cache_key(bili_search.SearchObjectType.VIDEO, "miku", 1, None, "")
        k_filtered = home_views._search_cache_key(
            bili_search.SearchObjectType.VIDEO,
            "miku",
            1,
            None,
            "",
            duration=2,
            pubtime="7d",
            tids=3,
        )
        self.assertNotEqual(k_default, k_filtered)

    async def test_search_user_card_has_subscribe_button_and_metadata(self):
        mock_search = AsyncMock(
            return_value={
                "result": [
                    {
                        "mid": 98765,
                        "uname": "MikuCreator",
                        "upic": "https://i0.hdslb.com/bfs/face/u.jpg",
                        "usign": "Vocaloid producer",
                        "level": 6,
                        "fans": 42000,
                        "videos": 120,
                    }
                ],
                "page": 1,
                "numPages": 1,
                "numResults": 1,
            }
        )
        with (
            patch("miku.views.home.search.search_by_type", new=mock_search),
            patch("miku.views.home.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.home.cache_set", new=AsyncMock()),
        ):
            async with app.test_client() as client:
                resp = await client.get("/search?q=miku&t=user")
                self.assertEqual(resp.status_code, 200)
                html = await resp.get_data(as_text=True)
                self.assertIn("data-subscribe-btn", html)
                self.assertIn('data-mid="98765"', html)
                self.assertIn("Vocaloid producer", html)
                self.assertIn("subscriptions.min.js", html)

    async def test_space_and_author_sort_filter_and_subscribe_parity(self):
        uinfo = {
            "mid": 54321,
            "name": "ChannelMiku",
            "face": "https://i0.hdslb.com/bfs/face/c.jpg",
            "sign": "Bio",
        }
        uvids = {
            "page": {"pn": 1, "ps": 30, "count": 40},
            "list": {
                "vlist": [],
                "tlist": {
                    "3": {"tid": 3, "name": "Music", "count": 25},
                    "1": {"tid": 1, "name": "Animation", "count": 15},
                },
            },
        }
        mock_get_videos = AsyncMock(return_value=uvids)
        with (
            patch("miku.views.space.user.User.get_user_info", new=AsyncMock(return_value=uinfo)),
            patch("miku.views.space.user.User.get_videos", new=mock_get_videos),
            patch("miku.views.space.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.space.cache_set", new=AsyncMock()),
        ):
            async with app.test_client() as client:
                resp = await client.get("/space/54321?order=click&tid=3")
                self.assertEqual(resp.status_code, 200)
                html = await resp.get_data(as_text=True)
                self.assertIn("space-sort-dropdown", html)
                self.assertIn("space-category-dropdown", html)
                self.assertIn('name="order" value="click"', html)
                self.assertIn('name="tid" value="3"', html)
                self.assertIn("order=click&amp;tid=3", html)
                self.assertIn('data-m3-option-value="/space/54321?order=click&amp;tid=3"', html)
                self.assertIn('data-m3-option-value="/space/54321?order=stow&amp;tid=3"', html)
                self.assertEqual(
                    mock_get_videos.await_args.kwargs["order"],
                    bili_user.VideoOrder.CLICK,
                )
                self.assertEqual(mock_get_videos.await_args.kwargs["tid"], 3)

                resp_stow = await client.get("/space/54321?order=stow")
                self.assertEqual(resp_stow.status_code, 200)
                html_stow = await resp_stow.get_data(as_text=True)
                self.assertIn('data-m3-option-value="/space/54321?order=stow"', html_stow)
                self.assertEqual(
                    mock_get_videos.await_args.kwargs["order"],
                    bili_user.VideoOrder.STOW,
                )

        uarts = {"articles": [], "count": 25, "pn": 1, "ps": 20}
        mock_get_articles = AsyncMock(return_value=uarts)
        with (
            patch("miku.views.space.user.User.get_user_info", new=AsyncMock(return_value=uinfo)),
            patch("miku.views.space.user.User.get_articles", new=mock_get_articles),
            patch("miku.views.space.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.space.cache_set", new=AsyncMock()),
        ):
            async with app.test_client() as client:
                resp = await client.get("/author/54321?sort=view")
                self.assertEqual(resp.status_code, 200)
                html = await resp.get_data(as_text=True)
                self.assertIn("author-sort-dropdown", html)
                self.assertIn("data-subscribe-btn", html)
                self.assertIn("subscriptions.min.js", html)
                self.assertEqual(
                    mock_get_articles.await_args.kwargs["order"],
                    bili_user.ArticleOrder.VIEW,
                )


class Batch4LightboxAndBangumiTests(unittest.TestCase):
    def test_lightbox_template_wiring_and_behavior(self):
        video_tpl = (TPL_DIR / "video.html").read_text(encoding="utf-8")
        read_tpl = (TPL_DIR / "read.html").read_text(encoding="utf-8")
        self.assertLess(
            video_tpl.index("lightbox.min.js"),
            video_tpl.index("comments.min.js"),
        )
        self.assertLess(
            read_tpl.index("lightbox.min.js"),
            read_tpl.index("comments.min.js"),
        )
        self.assertLess(
            read_tpl.index("lightbox.min.js"),
            read_tpl.index("reader.min.js"),
        )
        comments_js = (JS_DIR / "comments.js").read_text(encoding="utf-8")
        reader_js = (JS_DIR / "reader.js").read_text(encoding="utf-8")
        self.assertIn("window.MikuLightbox", comments_js)
        self.assertIn("window.MikuLightbox", reader_js)

        lightbox_src = (JS_DIR / "lightbox.js").read_text(encoding="utf-8")
        self.assertNotIn("backdrop-blur-", lightbox_src)

        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const mainEl = new MockEl("main");
body.appendChild(mainEl);
const invoker = new MockEl("button");
mainEl.appendChild(invoker);

const winTarget = new EventTarget();
globalThis.window = {{
  addEventListener: winTarget.addEventListener.bind(winTarget),
  removeEventListener: winTarget.removeEventListener.bind(winTarget),
  dispatchEvent: winTarget.dispatchEvent.bind(winTarget),
  matchMedia: () => ({{ matches: false }}),
  innerWidth: 1024,
  innerHeight: 768,
}};
globalThis.I18n = {{ t: (s) => s }};

const doc = new EventTarget();
doc.body = body;
doc.activeElement = invoker;
doc.createElement = (tag) => {{
  const el = new MockEl(tag);
  el.focus = () => {{ doc.activeElement = el; }};
  return el;
}};
doc.querySelectorAll = (sel) => body.querySelectorAll(sel);
doc.querySelector = (sel) => body.querySelector(sel);
globalThis.document = doc;

vm.runInThisContext(fs.readFileSync({str(JS_DIR / "lightbox.js")!r}, "utf8"));
if (!window.MikuLightbox || typeof window.MikuLightbox.open !== "function") {{
  throw new Error("MikuLightbox.open missing");
}}

window.MikuLightbox.open([
  {{ src: "/proxy/pic/a.jpg", alt: "First" }},
  {{ src: "/proxy/pic/b.jpg", alt: "Second" }},
  {{ src: "/proxy/pic/c.jpg", alt: "Third" }},
], 0);

const overlay = body.querySelector("[role='dialog']");
if (!overlay || overlay.classList.contains("hidden")) throw new Error("Overlay should be visible");
if (!mainEl.inert) throw new Error("Background sibling should be inert when lightbox open");

const counter = overlay.querySelector("[data-lightbox-counter]");
if (!counter || counter.textContent !== "1 / 3") {{
  throw new Error("Expected counter 1 / 3, got " + (counter && counter.textContent));
}}

const origLink = overlay.querySelector("[data-lightbox-open-original]");
if (!origLink || origLink.getAttribute("target") !== "_blank" || !(origLink.getAttribute("rel") || "").includes("noopener")) {{
  throw new Error("Open original link missing target/rel");
}}

const prevBtn = overlay.querySelector("[data-lightbox-prev]");
const nextBtn = overlay.querySelector("[data-lightbox-next]");
if (prevBtn.getAttribute("aria-label") !== "Previous image" || nextBtn.getAttribute("aria-label") !== "Next image") {{
  throw new Error("Missing Previous/Next image ARIA labels");
}}

const img = overlay.querySelector("img");
// Stale load guard: navigate to index 1, then trigger error and retry
nextBtn.click();
if (counter.textContent !== "2 / 3") throw new Error("Expected 2 / 3 after next");
img.onerror();
const errPanel = overlay.querySelector("[data-lightbox-error]");
if (!errPanel || errPanel.classList.contains("hidden")) throw new Error("Error panel should show on img error");
const retryBtn = overlay.querySelector("[data-lightbox-retry]");
retryBtn.click();
img.onload();
if (!errPanel.classList.contains("hidden")) throw new Error("Error panel should hide after retry load");

// Zoom preset buttons
const zoom15 = overlay.querySelector('[data-zoom-mode="1.5"]');
zoom15.click();
if (zoom15.getAttribute("aria-pressed") !== "true") throw new Error("Expected 1.5x zoom active");
const zoomFit = overlay.querySelector('[data-zoom-mode="fit"]');
zoomFit.click();
if (zoomFit.getAttribute("aria-pressed") !== "true") throw new Error("Expected fit zoom active");

// Horizontal touch swipe left -> next image (index 2)
const stage = overlay.querySelector("[data-lightbox-stage]");
const ts = new Event("touchstart");
ts.touches = [{{ clientX: 200, clientY: 200 }}];
stage.dispatchEvent(ts);
const te = new Event("touchend");
te.changedTouches = [{{ clientX: 80, clientY: 205 }}];
stage.dispatchEvent(te);
if (counter.textContent !== "3 / 3") throw new Error("Expected 3 / 3 after left swipe, got " + counter.textContent);

// Vertical swipe down -> dismiss
const ts2 = new Event("touchstart");
ts2.touches = [{{ clientX: 200, clientY: 100 }}];
stage.dispatchEvent(ts2);
const tm2 = new Event("touchmove");
tm2.touches = [{{ clientX: 202, clientY: 180 }}];
stage.dispatchEvent(tm2);
const te2 = new Event("touchend");
te2.changedTouches = [{{ clientX: 205, clientY: 240 }}];
stage.dispatchEvent(te2);
if (!overlay.classList.contains("hidden")) throw new Error("Expected vertical swipe down to close lightbox");
if (mainEl.inert) throw new Error("Expected background inert cleared on close");
"""
        assert_node_script(self, script)

    def test_bangumi_progress_and_playlist_per_part_hydration(self):
        bangumi_tpl = (TPL_DIR / "bangumi_view.html").read_text(encoding="utf-8")
        self.assertLess(
            bangumi_tpl.index("watch_history.min.js"),
            bangumi_tpl.index("bangumi.min.js"),
        )
        self.assertIn("data-ep-id=", bangumi_tpl)
        self.assertIn("data-bvid=", bangumi_tpl)
        self.assertIn("ep-torrents-{{ ep['ep_id'] }}", bangumi_tpl)

        video_tpl = (TPL_DIR / "video.html").read_text(encoding="utf-8")
        self.assertIn("data-watch-vid", video_tpl)
        self.assertIn("data-watch-idx", video_tpl)
        self.assertIn("data-watch-compact", video_tpl)
        self.assertIn("watch_progress_cards.min.js", video_tpl)

        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const heroCta = new MockEl("a");
heroCta.setAttribute("data-bangumi-hero-cta", "1");
heroCta.href = "/bangumi/play/ep101";
const heroLabel = new MockEl("span");
heroLabel.setAttribute("data-bangumi-hero-cta-label", "1");
heroLabel.textContent = "Watch Ep 1";
heroCta.appendChild(heroLabel);
body.appendChild(heroCta);

const summaryEl = new MockEl("div");
summaryEl.setAttribute("data-bangumi-progress-summary", "1");
summaryEl.classList.add("hidden");
body.appendChild(summaryEl);

const eps = [
  {{ id: "101", bvid: "BV1aa411c101", title: "1" }},
  {{ id: "102", bvid: "BV1aa411c102", title: "2" }},
  {{ id: "103", bvid: "BV1aa411c103", title: "3" }},
];
eps.forEach((ep) => {{
  const card = new MockEl("div");
  card.setAttribute("data-ep-card", "1");
  card.dataset.epId = ep.id;
  card.dataset.bvid = ep.bvid;
  card.dataset.epTitle = ep.title;
  card.dataset.epIsMain = "1";
  const meta = new MockEl("div");
  meta.setAttribute("data-ep-meta", "1");
  card.appendChild(meta);
  body.appendChild(card);
}});

// Playlist rows with (vid, idx)
const row1 = new MockEl("a");
row1.dataset.watchVid = "BV1zz411c700";
row1.dataset.watchIdx = "1";
row1.dataset.watchCompact = "1";
const row2 = new MockEl("a");
row2.dataset.watchVid = "BV1zz411c700";
row2.dataset.watchIdx = "2";
row2.dataset.watchCompact = "1";
body.appendChild(row1);
body.appendChild(row2);

const doc = new EventTarget();
doc.body = body;
doc.readyState = "complete";
doc.createElement = (tag) => new MockEl(tag);
doc.querySelector = (sel) => body.querySelector(sel);
doc.querySelectorAll = (sel) => body.querySelectorAll(sel);
doc.getElementById = () => null;
globalThis.document = doc;
globalThis.I18n = {{
  t: (s, vars) => {{
    let out = String(s);
    if (vars) {{
      Object.keys(vars).forEach((k) => {{
        out = out.split("%(" + k + ")s").join(String(vars[k]));
      }});
    }}
    return out;
  }},
}};
globalThis.window = {{
  location: {{ pathname: "/bangumi/view/999" }},
  MikuWatchHistory: {{
    MIN_RESUME_SECONDS: 5,
    isEnabled: () => true,
    makeKey: (vid, idx) => vid + ":" + (Number(idx) || 0),
    formatDuration: (sec) => {{
      const s = Math.floor(sec);
      return String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
    }},
    getEntriesByVids: async () => new Map([
      ["BV1aa411c101", {{ vid: "BV1aa411c101", completed: true, progress: 100, position: 1400, watchedAt: 1000 }}],
      ["BV1aa411c102", {{ vid: "BV1aa411c102", completed: false, progress: 50, position: 240, watchedAt: 2000 }}],
    ]),
    getEntriesByKeys: async () => new Map([
      ["BV1zz411c700:1", {{ vid: "BV1zz411c700", idx: 1, completed: true, progress: 100, position: 600 }}],
      ["BV1zz411c700:2", {{ vid: "BV1zz411c700", idx: 2, completed: false, progress: 40, position: 120 }}],
    ]),
  }},
}};

vm.runInThisContext(fs.readFileSync({str(JS_DIR / "bangumi.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "watch_progress_cards.js")!r}, "utf8"));

(async () => {{
  await window.MikuBangumi.hydrateWatchProgress();
  if (!(heroCta.getAttribute("href") || "").endsWith("/bangumi/play/ep102")) {{
    throw new Error("Expected hero CTA to target ep102, got " + heroCta.getAttribute("href"));
  }}
  if (!heroLabel.textContent.includes("Continue Ep 2") || !heroLabel.textContent.includes("04:00")) {{
    throw new Error("Unexpected hero CTA label: " + heroLabel.textContent);
  }}
  if (summaryEl.classList.contains("hidden") || !summaryEl.textContent.includes("1 / 3 watched")) {{
    throw new Error("Expected 1 / 3 watched summary, got " + summaryEl.textContent);
  }}
  const cards = body.querySelectorAll("[data-ep-card]");
  if (!cards[0].querySelector("[data-bangumi-ep-watched]")) {{
    throw new Error("Expected Watched badge on ep1");
  }}
  if (!cards[1].querySelector("[data-bangumi-ep-progress]")) {{
    throw new Error("Expected progress bar on ep2");
  }}

  await window.MikuWatchProgressCards.hydrate(body);
  if (!row1.querySelector("[data-watch-progress]") || !row2.querySelector("[data-watch-progress]")) {{
    throw new Error("Expected per-part playlist progress bars on both rows");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)


class Batch4PlaylistAndLibraryTests(unittest.TestCase):
    def test_playlist_toolbar_and_staff_strip(self):
        video_tpl = (TPL_DIR / "video.html").read_text(encoding="utf-8")
        self.assertIn("data-staff-strip", video_tpl)
        self.assertIn("data-playlist-toolbar", video_tpl)
        self.assertIn("data-playlist-search", video_tpl)
        self.assertIn("data-playlist-reverse", video_tpl)
        self.assertIn("data-playlist-jump", video_tpl)
        self.assertIn("data-playlist-empty", video_tpl)

        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const content = new MockEl("div");
content.setAttribute("data-playlist-content", "1");

const toolbar = new MockEl("div");
toolbar.setAttribute("data-playlist-toolbar", "1");
const searchInput = new MockEl("input");
searchInput.setAttribute("data-playlist-search", "1");
const clearBtn = new MockEl("button");
clearBtn.setAttribute("data-playlist-search-clear", "1");
clearBtn.classList.add("hidden");
const reverseBtn = new MockEl("button");
reverseBtn.setAttribute("data-playlist-reverse", "1");
reverseBtn.setAttribute("aria-pressed", "false");
const jumpBtn = new MockEl("button");
jumpBtn.setAttribute("data-playlist-jump", "1");
toolbar.appendChild(searchInput);
toolbar.appendChild(clearBtn);
toolbar.appendChild(reverseBtn);
toolbar.appendChild(jumpBtn);
content.appendChild(toolbar);

const list = new MockEl("div");
list.setAttribute("data-playlist-list", "1");
const section = new MockEl("div");
section.setAttribute("data-playlist-section", "1");
const origAppend = section.appendChild.bind(section);
section.appendChild = (child) => {{
  const existing = section.children.indexOf(child);
  if (existing >= 0) section.children.splice(existing, 1);
  return origAppend(child);
}};
const heading = new MockEl("div");
heading.setAttribute("data-playlist-section-heading", "1");
heading.textContent = "Season 1";
section.appendChild(heading);

let scrolledItem = null;
["Alpha Intro", "Beta Chorus", "Gamma Finale"].forEach((title, idx) => {{
  const item = new MockEl("a");
  item.setAttribute("data-playlist-item", "1");
  item.dataset.playlistSearchText = title;
  if (idx === 1) item.setAttribute("aria-current", "page");
  item.scrollIntoView = () => {{ scrolledItem = title; }};
  section.appendChild(item);
}});
list.appendChild(section);
content.appendChild(list);

const emptyEl = new MockEl("p");
emptyEl.setAttribute("data-playlist-empty", "1");
emptyEl.classList.add("hidden");
content.appendChild(emptyEl);
body.appendChild(content);

const doc = new EventTarget();
doc.body = body;
doc.readyState = "complete";
doc.createElement = (tag) => new MockEl(tag);
doc.querySelector = (sel) => body.querySelector(sel);
doc.querySelectorAll = (sel) => body.querySelectorAll(sel);
globalThis.document = doc;
globalThis.window = {{ matchMedia: () => ({{ matches: false }}) }};
globalThis.I18n = {{ t: (s) => s }};

vm.runInThisContext(fs.readFileSync({str(JS_DIR / "_helpers.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "playlist_toolbar.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "scroll_paginator.js")!r}, "utf8"));
window.helpers.initPlaylistToolbars(body);

// Filter by "beta"
searchInput.value = "beta";
searchInput.dispatchEvent(new Event("input"));
const items = section.querySelectorAll("[data-playlist-item]");
if (!items[0].classList.contains("hidden") || items[1].classList.contains("hidden") || !items[2].classList.contains("hidden")) {{
  throw new Error("Expected only Beta Chorus visible after filter");
}}
if (clearBtn.hidden) throw new Error("Expected clear button visible");

// Filter with no matches -> empty state shown
searchInput.value = "zzzz";
searchInput.dispatchEvent(new Event("input"));
if (emptyEl.classList.contains("hidden")) throw new Error("Expected empty state visible");

// Clear button restores all
clearBtn.click();
if (items.some((i) => i.classList.contains("hidden")) || !emptyEl.classList.contains("hidden")) {{
  throw new Error("Expected clear button to restore all items");
}}

// Reverse order preserves section heading at index 0
reverseBtn.click();
if (reverseBtn.getAttribute("aria-pressed") !== "true") throw new Error("Expected aria-pressed=true");
if (section.children[0] !== heading) throw new Error("Section heading must remain first child");
const reversedOrder = section.querySelectorAll("[data-playlist-item]").map((n) => n.dataset.playlistSearchText);
if (reversedOrder[0] !== "Gamma Finale" || reversedOrder[2] !== "Alpha Intro") {{
  throw new Error("Unexpected reversed order: " + reversedOrder.join(", "));
}}

// Jump to current scrolls active item
scrolledItem = null;
jumpBtn.click();
if (scrolledItem !== "Beta Chorus") {{
  throw new Error("Expected jump-to-current to scroll Beta Chorus, got " + scrolledItem);
}}
"""
        assert_node_script(self, script)

    def test_playlist_scroll_relative_offset_and_video_template_relative(self):
        video_tpl = (TPL_DIR / "video.html").read_text(encoding="utf-8")
        list_tags = video_tpl.split("data-playlist-list")
        self.assertEqual(len(list_tags), 4, "Expected 3 [data-playlist-list] containers in video.html")
        for chunk in list_tags[1:]:
            snippet = chunk[:160]
            self.assertIn("relative", snippet, f"Expected relative class on [data-playlist-list]: {snippet!r}")

        script = f"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const doc = new EventTarget();
doc.readyState = "complete";
globalThis.document = doc;
globalThis.window = {{ matchMedia: () => ({{ matches: false }}) }};
globalThis.I18n = {{ t: (s) => s }};

vm.runInThisContext(fs.readFileSync({str(JS_DIR / "_helpers.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "playlist_toolbar.js")!r}, "utf8"));

// Case 1: getBoundingClientRect() path with non-zero page offset (list starts at y=600)
const container = new MockEl("div");
const list = new MockEl("div");
list.setAttribute("data-playlist-list", "1");
list.clientHeight = 300;
list.scrollTop = 100;
list.offsetTop = 600;
list.getBoundingClientRect = () => ({{ top: 600, height: 300 }});

const activeItem = new MockEl("a");
activeItem.setAttribute("data-playlist-item", "1");
activeItem.setAttribute("aria-current", "page");
activeItem.offsetHeight = 60;
activeItem.offsetTop = 1000;
activeItem.offsetParent = container;
// Visually at y=900 while list.top=600 and list.scrollTop=100 => itemTop relative to list = 400
// Centered target = 400 - (300 - 60) / 2 = 280
activeItem.getBoundingClientRect = () => ({{ top: 900, height: 60 }});

list.appendChild(activeItem);
container.appendChild(list);

assert.strictEqual(window.helpers.scrollActivePlaylistItem(container), true);
assert.strictEqual(list.scrollTop, 280, "Expected rect-based centered scrollTop=280 without page offset overshoot");

// Case 2: active item near top clamps scrollTop to 0
list.scrollTop = 50;
activeItem.getBoundingClientRect = () => ({{ top: 570, height: 60 }});
assert.strictEqual(window.helpers.scrollActivePlaylistItem(container), true);
assert.strictEqual(list.scrollTop, 0, "Expected scrollTop clamped to 0 near top");

// Case 3: offsetTop fallback when getBoundingClientRect is absent and offsetParent !== list
activeItem.getBoundingClientRect = undefined;
list.getBoundingClientRect = undefined;
list.scrollTop = 0;
list.offsetTop = 600;
activeItem.offsetTop = 1000; // 400px inside list => centered = 280
assert.strictEqual(window.helpers.scrollActivePlaylistItem(container), true);
assert.strictEqual(list.scrollTop, 280, "Expected offsetParent fallback to subtract list.offsetTop");

// Case 4: initPlaylistToolbars schedules rAF scroll retry after initial layout settles
const rafQueue = [];
globalThis.requestAnimationFrame = (cb) => {{ rafQueue.push(cb); return rafQueue.length; }};
const plRoot = new MockEl("div");
const plContent = new MockEl("div");
plContent.setAttribute("data-playlist-content", "1");
const lateList = new MockEl("div");
lateList.setAttribute("data-playlist-list", "1");
lateList.clientHeight = 0;
lateList.scrollTop = 0;
lateList.getBoundingClientRect = () => ({{ top: 0, height: lateList.clientHeight }});
const lateActive = new MockEl("a");
lateActive.setAttribute("data-playlist-item", "1");
lateActive.setAttribute("aria-current", "page");
lateActive.offsetTop = 0;
lateActive.offsetHeight = 60;
lateActive.getBoundingClientRect = () => ({{ top: lateList.clientHeight ? 400 : 0, height: lateList.clientHeight ? 60 : 0 }});
lateList.appendChild(lateActive);
plContent.appendChild(lateList);
plRoot.appendChild(plContent);

window.helpers.initPlaylistToolbars(plRoot);
assert.strictEqual(lateList.scrollTop, 0);
assert.strictEqual(rafQueue.length, 1, "initPlaylistToolbars must queue a rAF scroll retry");
lateList.clientHeight = 300;
rafQueue[0]();
assert.strictEqual(lateList.scrollTop, 280, "rAF retry must scroll active episode once layout settles");
"""
        assert_node_script(self, script)

    def test_history_queue_button_and_undo_snackbar(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const elements = {{
  "history-grid": new MockEl("div"),
  "history-pagination": new MockEl("div"),
  "history-scroll-sentinel": new MockEl("div"),
  "history-load-more-btn": new MockEl("button"),
  "history-empty-state": new MockEl("div"),
  "history-empty-title": new MockEl("h2"),
  "history-empty-desc": new MockEl("p"),
  "history-retention-notice": new MockEl("span"),
  "history-tab-count": new MockEl("span"),
}};
const doc = new EventTarget();
doc.body = new MockEl("body");
doc.getElementById = (id) => elements[id] || null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }});
globalThis.document = doc;
globalThis.I18n = {{ t: (s) => s }};

const removedKeys = [];
const snackbarCalls = [];
let syncButtonsCalls = 0;
const entries = [
  {{ key: "BV1aa411c001:0", vid: "BV1aa411c001", idx: 0, title: "Video One", author: "Author A", duration: 120, position: 30, progress: 25, completed: false, watchedAt: 2000 }},
  {{ key: "BV1aa411c002:0", vid: "BV1aa411c002", idx: 0, title: "Video Two", author: "Author B", duration: 180, position: 60, progress: 33, completed: false, watchedAt: 1000 }},
];

const winTarget = new EventTarget();
globalThis.window = {{
  location: {{ search: "", hash: "", pathname: "/history" }},
  addEventListener: winTarget.addEventListener.bind(winTarget),
  removeEventListener: winTarget.removeEventListener.bind(winTarget),
  dispatchEvent: winTarget.dispatchEvent.bind(winTarget),
  MikuWatchQueue: {{
    syncButtons: () => {{ syncButtonsCalls += 1; }},
  }},
  MikuWatchHistory: {{
    MIN_RESUME_SECONDS: 5,
    isEnabled: () => true,
    getRetention: () => "never",
    openDb: async () => ({{}}),
    purgeExpired: async () => {{}},
    listEntries: async () => entries.slice(),
    removeEntry: async (k) => {{ removedKeys.push(k); }},
    buildVideoUrl: (vid) => "/video/" + vid,
    formatDuration: (s) => Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"),
  }},
}};

vm.runInThisContext(fs.readFileSync({str(JS_DIR / "_helpers.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "playlist_toolbar.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "scroll_paginator.js")!r}, "utf8"));
window.helpers.showSnackbar = (msg, opts) => {{
  snackbarCalls.push({{ msg, opts }});
  return {{ dismiss() {{}} }};
}};
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "history_page.js")!r}, "utf8"));

(async () => {{
  doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 30));

  const grid = elements["history-grid"];
  if (grid.children.length !== 2) throw new Error("Expected 2 history cards");
  const queueBtn = grid.children[0].querySelector("[data-queue-add]");
  if (!queueBtn || queueBtn.dataset.pic !== "" || queueBtn.dataset.bvid !== "BV1aa411c001") {{
    throw new Error("Expected text-only data-queue-add button with data-pic=''");
  }}
  if (grid.querySelectorAll("img").length !== 0) {{
    throw new Error("History grid must remain 100% text-only with zero img tags");
  }}
  if (syncButtonsCalls < 1) throw new Error("Expected MikuWatchQueue.syncButtons to be called");

  // Click remove on first card -> deferred via 6s Undo snackbar
  const remBtn = grid.children[0].querySelector("[data-remove-key]");
  const clickEvt = new Event("click");
  Object.defineProperty(clickEvt, "target", {{ value: remBtn }});
  clickEvt.preventDefault = () => {{}};
  clickEvt.stopPropagation = () => {{}};
  grid.dispatchEvent(clickEvt);
  await new Promise((r) => setTimeout(r, 10));

  if (grid.children.length !== 1) throw new Error("Card should be optimistically removed");
  if (removedKeys.length !== 0) throw new Error("removeEntry should not fire before snackbar expires");
  if (snackbarCalls.length !== 1 || snackbarCalls[0].opts.duration !== 6000) {{
    throw new Error("Expected 6000ms Undo snackbar");
  }}

  // Click Undo -> restores card at original index 0 without calling removeEntry
  snackbarCalls[0].opts.onAction();
  if (grid.children.length !== 2 || grid.children[0].dataset.key !== "BV1aa411c001:0") {{
    throw new Error("Undo should restore entry at original index 0");
  }}
  if (removedKeys.length !== 0) throw new Error("Undo should cancel DB deletion");

  // Remove again and let snackbar expire -> commits removeEntry
  const remBtn2 = grid.children[0].querySelector("[data-remove-key]");
  const clickEvt2 = new Event("click");
  Object.defineProperty(clickEvt2, "target", {{ value: remBtn2 }});
  clickEvt2.preventDefault = () => {{}};
  clickEvt2.stopPropagation = () => {{}};
  grid.dispatchEvent(clickEvt2);
  snackbarCalls[1].opts.onExpire();
  if (removedKeys.length !== 1 || removedKeys[0] !== "BV1aa411c001:0") {{
    throw new Error("Expected removeEntry to be committed on snackbar expiry");
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_subscriptions_queue_button_and_groups(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const storage = new Map();
const sessionMap = new Map();
storage.set("miku_subscriptions_v1", JSON.stringify({{
  version: 1,
  channels: [
    {{ mid: "111", name: "Creator Music", group: "Music", addedAt: 1000 }},
    {{ mid: "222", name: "Creator Tech", group: "", addedAt: 2000 }},
  ],
}}));

const elements = {{
  "subscriptions-page": new MockEl("div"),
  "panel-subscriptions": new MockEl("section"),
  "subs-creator-count": new MockEl("span"),
  "subs-tab-count": new MockEl("span"),
  "subs-group-strip": new MockEl("div"),
  "subs-creator-strip": new MockEl("div"),
  "subs-group-editor": new MockEl("div"),
  "subs-degraded-banner": new MockEl("div"),
  "subs-degraded-text": new MockEl("p"),
  "subs-loading": new MockEl("div"),
  "subs-empty-state": new MockEl("div"),
  "subs-video-grid": new MockEl("div"),
  "subs-pagination": new MockEl("div"),
  "subs-scroll-sentinel": new MockEl("div"),
  "subs-load-more-btn": new MockEl("button"),
  "subs-refresh-btn": new MockEl("button"),
  "subs-filter-input": new MockEl("input"),
}};
elements["subs-group-editor"].classList.add("hidden");
elements["subs-loading"].classList.add("hidden");

const doc = new EventTarget();
doc.body = new MockEl("body");
doc.readyState = "complete";
doc.getElementById = (id) => elements[id] || null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ _isFragment: true, children: [], appendChild(c) {{ this.children.push(c); return c; }} }});
doc.querySelector = () => null;
doc.querySelectorAll = () => [];
globalThis.document = doc;
globalThis.I18n = {{
  t: (s, vars) => {{
    let out = String(s);
    if (vars) {{
      Object.keys(vars).forEach((k) => {{
        out = out.split("%(" + k + ")s").join(String(vars[k]));
      }});
    }}
    return out;
  }},
}};

let syncCalls = 0;
const winTarget = new EventTarget();
globalThis.window = {{
  location: {{ origin: "http://localhost" }},
  localStorage: {{
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
  }},
  sessionStorage: {{
    getItem: (k) => (sessionMap.has(k) ? sessionMap.get(k) : null),
    setItem: (k, v) => sessionMap.set(k, String(v)),
    removeItem: (k) => sessionMap.delete(k),
  }},
  addEventListener: winTarget.addEventListener.bind(winTarget),
  removeEventListener: winTarget.removeEventListener.bind(winTarget),
  MikuWatchQueue: {{ syncButtons: () => {{ syncCalls += 1; }} }},
}};

globalThis.fetch = async (url) => {{
  const is111 = url.includes("/space/111/");
  return {{
    ok: true,
    headers: {{ get: () => null }},
    json: async () => ({{
      title: is111 ? "Creator Music" : "Creator Tech",
      items: [
        {{
          id: is111 ? "BV1aa411c111" : "BV1aa411c222",
          title: is111 ? "Song 1" : "Tech Talk 1",
          _duration: 180,
          _views: 500,
          _created: is111 ? 1700000100 : 1700000200,
        }},
      ],
    }}),
  }};
}};

vm.runInThisContext(fs.readFileSync({str(JS_DIR / "_helpers.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "playlist_toolbar.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "scroll_paginator.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "subscriptions.js")!r}, "utf8"));

(async () => {{
  await new Promise((r) => setTimeout(r, 60));

  const groupStrip = elements["subs-group-strip"];
  const creatorStrip = elements["subs-creator-strip"];
  const videoGrid = elements["subs-video-grid"];

  // Group strip should show All groups, Music, Ungrouped
  const groupBtns = groupStrip.querySelectorAll("[data-group-filter]");
  if (groupBtns.length !== 3) {{
    throw new Error("Expected 3 group chips (All, Music, Ungrouped), got " + groupBtns.length);
  }}

  // Queue buttons present, text-only (data-pic="")
  const qBtns = videoGrid.querySelectorAll("[data-queue-add]");
  if (qBtns.length !== 2 || qBtns.some((b) => b.dataset.pic !== "")) {{
    throw new Error("Expected 2 text-only queue buttons with data-pic=''");
  }}
  if (videoGrid.querySelectorAll("img").length !== 0) {{
    throw new Error("Subscriptions grid must have zero img tags");
  }}
  if (syncCalls < 1) throw new Error("Expected MikuWatchQueue.syncButtons to be called");

  // Click Music group -> filters creator strip & video grid
  groupBtns[1].click();
  if (creatorStrip.querySelectorAll("[data-creator-chip]").length !== 1) {{
    throw new Error("Expected only 1 creator chip in Music group");
  }}
  if (videoGrid.children.length !== 1) {{
    throw new Error("Expected only 1 video card in Music group, got " + videoGrid.children.length);
  }}

  // Open inline group editor on Creator Music and clear group -> persists to localStorage
  const editBtn = creatorStrip.querySelector('[data-sub-group-btn="111"]');
  editBtn.click();
  const editor = elements["subs-group-editor"];
  if (editor.classList.contains("hidden")) throw new Error("Group editor should open");
  const clearGroupBtn = editor.querySelector("[data-sub-group-clear]");
  clearGroupBtn.click();
  const persisted = JSON.parse(storage.get("miku_subscriptions_v1")).channels;
  if (persisted.find((c) => c.mid === "111").group !== "") {{
    throw new Error("Expected group to be cleared in localStorage");
  }}
  if (!groupStrip.classList.contains("hidden")) {{
    throw new Error("Group strip should hide when no non-empty groups remain");
  }}

  // Assign new group via setGroup API (truncates at 60 chars)
  const longName = "G".repeat(80);
  window.MikuSubscriptions.setGroup("222", longName);
  const saved = window.MikuSubscriptions.load().find((c) => c.mid === "222");
  if (saved.group.length !== 60) {{
    throw new Error("Expected group truncated to 60 chars, got " + saved.group.length);
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_lightbox_preserves_classes_natural_1x_and_clamps_pan(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const doc = Object.assign(new EventTarget(), {{
  body,
  activeElement: null,
  readyState: "complete",
  createElement: (tag) => new MockEl(tag),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
const win = Object.assign(new EventTarget(), {{
  document: doc,
  innerWidth: 800,
  innerHeight: 600,
  matchMedia: () => ({{ matches: false }}),
}});
globalThis.document = doc;
globalThis.window = win;
globalThis.I18n = {{ t: (s) => s }};

vm.runInThisContext(fs.readFileSync({str(JS_DIR / "_helpers.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "playlist_toolbar.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "scroll_paginator.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "lightbox.js")!r}, "utf8"));

window.MikuLightbox.open([{{ src: "/proxy/pic/test.jpg", alt: "Large Image" }}], 0);
const img = body.querySelector("img");
const stage = img.parentNode;
stage.getBoundingClientRect = () => ({{ left: 0, top: 0, width: 400, height: 300 }});
img.naturalWidth = 1000;
img.naturalHeight = 800;

// Preserve opacity-0 class when zoom changes
img.classList.add("opacity-0");
const allBtns = body.querySelectorAll("button");
const zoom1Btn = allBtns.find((b) => b.textContent === "1x");
const zoomFitBtn = allBtns.find((b) => b.textContent === "Fit");
assert.ok(zoom1Btn && zoomFitBtn, "Zoom buttons must exist");

zoom1Btn.click();
assert.strictEqual(img.classList.contains("opacity-0"), true, "applyZoomTransform must preserve opacity-0");
assert.strictEqual(img.classList.contains("max-w-[92vw]"), false, "1:1 zoom must remove max-w-[92vw]");
assert.strictEqual(img.classList.contains("max-w-none"), true, "1:1 zoom must add max-w-none");

// Dragging far beyond image bounds clamps pan to +/- maxX, +/- maxY
// maxX = (1000 - 400) / 2 = 300, maxY = (800 - 300) / 2 = 250
const down = new Event("pointerdown", {{ cancelable: true }});
down.pointerId = 1;
down.clientX = 200;
down.clientY = 150;
img.dispatchEvent(down);

const move = new Event("pointermove", {{ cancelable: true }});
move.pointerId = 1;
move.clientX = 9999;
move.clientY = -9999;
img.dispatchEvent(move);
assert.strictEqual(img.style.transform, "translate(300px, -250px)", "Pan must clamp to stage bounds");

const up = new Event("pointerup", {{ cancelable: true }});
up.pointerId = 1;
img.dispatchEvent(up);

// Switching back to fit restores fit classes and resets transform
zoomFitBtn.click();
assert.strictEqual(img.classList.contains("max-w-[92vw]"), true, "fit mode must restore max-w-[92vw]");
assert.strictEqual(img.style.transform, "", "fit mode must reset transform");
window.MikuLightbox.close();
"""
        assert_node_script(self, script)

    def test_lightbox_overlay_keydown_and_pinch_drag_guards(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const doc = Object.assign(new EventTarget(), {{
  body,
  activeElement: null,
  readyState: "complete",
  createElement: (tag) => new MockEl(tag),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
const win = Object.assign(new EventTarget(), {{
  document: doc,
  innerWidth: 800,
  innerHeight: 600,
  matchMedia: () => ({{ matches: false }}),
}});
globalThis.document = doc;
globalThis.window = win;
globalThis.I18n = {{ t: (s) => s }};

vm.runInThisContext(fs.readFileSync({str(JS_DIR / "_helpers.js")!r}, "utf8"));
vm.runInThisContext(fs.readFileSync({str(JS_DIR / "lightbox.js")!r}, "utf8"));

window.MikuLightbox.open([
  {{ src: "/proxy/pic/a.jpg", alt: "A" }},
  {{ src: "/proxy/pic/b.jpg", alt: "B" }},
  {{ src: "/proxy/pic/c.jpg", alt: "C" }},
], 0);

const overlay = body.querySelector("#miku-lightbox");
const img = overlay.querySelector("img");
const stage = img.parentNode;
stage.getBoundingClientRect = () => ({{ left: 0, top: 0, width: 400, height: 300 }});
img.naturalWidth = 1000;
img.naturalHeight = 800;

let docKeySeen = false;
doc.addEventListener("keydown", () => {{ docKeySeen = true; }});

const rightEvt = new Event("keydown", {{ cancelable: true, bubbles: true }});
rightEvt.key = "ArrowRight";
overlay.dispatchEvent(rightEvt);
assert.strictEqual(img.alt, "B");
assert.strictEqual(docKeySeen, false);

const rightBoth = new Event("keydown", {{ cancelable: true, bubbles: true }});
rightBoth.key = "ArrowRight";
overlay.dispatchEvent(rightBoth);
doc.dispatchEvent(rightBoth);
assert.strictEqual(img.alt, "C");

const allBtns = overlay.querySelectorAll("button");
const zoom1Btn = allBtns.find((b) => b.textContent === "1x");
zoom1Btn.click();

let releasedId = null;
img.setPointerCapture = () => {{}};
img.releasePointerCapture = (id) => {{ releasedId = id; }};

const down1 = new Event("pointerdown", {{ cancelable: true }});
down1.pointerId = 10;
down1.clientX = 100;
down1.clientY = 100;
img.dispatchEvent(down1);

const moveWrong = new Event("pointermove", {{ cancelable: true }});
moveWrong.pointerId = 99;
moveWrong.clientX = 200;
moveWrong.clientY = 200;
img.dispatchEvent(moveWrong);
assert.strictEqual(img.style.transform, "");

const pinchStart = new Event("touchstart");
pinchStart.touches = [{{}}, {{}}];
stage.dispatchEvent(pinchStart);
assert.strictEqual(releasedId, 10);

const moveAfterPinch = new Event("pointermove", {{ cancelable: true }});
moveAfterPinch.pointerId = 10;
moveAfterPinch.clientX = 250;
moveAfterPinch.clientY = 250;
img.dispatchEvent(moveAfterPinch);
assert.strictEqual(img.style.transform, "");

const escEvt = new Event("keydown", {{ cancelable: true, bubbles: true }});
escEvt.key = "Escape";
overlay.dispatchEvent(escEvt);
assert.strictEqual(overlay.classList.contains("hidden"), true);
"""
        assert_node_script(self, script)

    def test_lightbox_double_tap_dedup_and_touchcancel_cleanup(self):
        lightbox_js = pathlib.Path("static/themes/modern/js/lightbox.js").resolve()
        script = f"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

let fakeNow = 10000;
const body = new MockEl("body");
const doc = Object.assign(new EventTarget(), {{
  body,
  documentElement: new MockEl("html"),
  activeElement: body,
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const win = Object.assign(new EventTarget(), {{
  document: doc,
  Element: MockEl,
  Event,
  innerWidth: 390,
  innerHeight: 844,
  matchMedia: () => ({{ matches: false }}),
  I18n: {{ t: (k) => k }},
  helpers: {{ registerOverlay() {{}}, unregisterOverlay() {{}}, announce() {{}} }},
  requestAnimationFrame: (cb) => {{ cb(fakeNow); return 1; }},
  cancelAnimationFrame: () => {{}},
  Date: Object.assign(function (...a) {{ return new Date(...a); }}, {{ now: () => fakeNow }}),
}});
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync({str(lightbox_js)!r}, "utf8"), ctx);

win.MikuLightbox.open(
  [
    {{ src: "/proxy/pic/a.jpg", alt: "A" }},
    {{ src: "/proxy/pic/b.jpg", alt: "B" }},
  ],
  0
);

const overlay = doc.getElementById("miku-lightbox");
const img = overlay.querySelector("img");
const stage = img.parentNode;
img.naturalWidth = 1200;
img.naturalHeight = 800;

const fireTap = (x, y) => {{
  const ts = new Event("touchstart");
  ts.touches = [{{ clientX: x, clientY: y }}];
  stage.dispatchEvent(ts);
  const te = new Event("touchend");
  te.touches = [];
  te.changedTouches = [{{ clientX: x, clientY: y }}];
  stage.dispatchEvent(te);
}};

// 1. Touch double-tap zooms to 2x; immediate synthetic dblclick within 500ms must be ignored
fireTap(195, 400);
fakeNow += 120;
fireTap(195, 400);
assert.ok(img.style.transform.includes("scale(2"), "double-tap must zoom to 2x: " + img.style.transform);

fakeNow += 50;
const syntheticDbl = new Event("dblclick", {{ cancelable: true }});
img.dispatchEvent(syntheticDbl);
assert.ok(img.style.transform.includes("scale(2"), "synthetic dblclick within 500ms must not revert zoom");

// 2. Desktop dblclick after >= 500ms toggles back to fit
fakeNow += 600;
img.dispatchEvent(new Event("dblclick", {{ cancelable: true }}));
assert.strictEqual(img.style.transform, "", "desktop dblclick after 500ms should reset zoom to fit");

// 3. Stage touchcancel resets pinch, swipe-dismiss transform/opacity, drag, and lastTapTime
const swipeStart = new Event("touchstart");
swipeStart.touches = [{{ clientX: 195, clientY: 200 }}];
stage.dispatchEvent(swipeStart);
const swipeMove = new Event("touchmove");
swipeMove.touches = [{{ clientX: 195, clientY: 260 }}];
stage.dispatchEvent(swipeMove);
assert.ok(stage.style.transform.includes("translateY"), "swipe move should set stage transform");
assert.ok(stage.style.opacity !== "", "swipe move should set stage opacity");

const cancelEvt = new Event("touchcancel");
stage.dispatchEvent(cancelEvt);
assert.strictEqual(stage.style.transform, "", "touchcancel must clear stage transform");
assert.strictEqual(stage.style.opacity, "", "touchcancel must clear stage opacity");

// Verify a single tap after touchcancel does not accidentally double-tap zoom
fakeNow += 50;
fireTap(195, 400);
assert.strictEqual(img.style.transform, "", "single tap after touchcancel must not trigger double-tap zoom");

win.MikuLightbox.close();
assert.strictEqual(overlay.classList.contains("hidden"), true);
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
