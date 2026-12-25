# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
import subprocess
import unittest
from pathlib import Path

import miku.ui.filters  # noqa: F401
from miku.core.url_signing import sign_pic_target
from miku.media.transformers import (
    extract_reply_pictures,
    extract_ugc_season,
    format_description,
    render_reply_content,
)
from miku.state import app
from miku.ui.renderer import render_template_with_theme

PIC_1 = "https://i0.hdslb.com/bfs/new_dyn/aaa111.jpg"
PIC_2 = "http://i1.hdslb.com/bfs/album/bbb222.png"
PIC_GIF = "https://i0.hdslb.com/bfs/new_dyn/ccc333.gif"


class ExtractReplyPicturesTests(unittest.TestCase):
    def test_single_picture_uses_single_thumbnail_suffix(self):
        pics = extract_reply_pictures(
            {
                "message": "look",
                "pictures": [
                    {
                        "img_src": PIC_1,
                        "img_width": 1080,
                        "img_height": 1440,
                        "img_size": 321.5,
                    }
                ],
            }
        )
        self.assertEqual(len(pics), 1)
        self.assertEqual(pics[0]["src"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg"))
        self.assertEqual(pics[0]["thumb"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg@480w.webp"))
        self.assertEqual(pics[0]["width"], 1080)
        self.assertEqual(pics[0]["height"], 1440)
        self.assertFalse(pics[0]["is_gif"])

    def test_multiple_pictures_use_grid_thumbnail_suffix(self):
        pics = extract_reply_pictures(
            {
                "pictures": [
                    {"img_src": PIC_1, "img_width": 800, "img_height": 600},
                    {"img_src": PIC_2, "img_width": 600, "img_height": 600},
                ]
            }
        )
        self.assertEqual(len(pics), 2)
        self.assertEqual(pics[0]["thumb"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg@240w_240h_1c.webp"))
        self.assertEqual(pics[1]["thumb"], sign_pic_target("i1.hdslb.com/bfs/album/bbb222.png@240w_240h_1c.webp"))

    def test_gif_uses_resized_webp_thumb_and_keeps_original_src(self):
        single = extract_reply_pictures({"pictures": [{"img_src": PIC_GIF, "img_width": 400, "img_height": 400}]})
        self.assertEqual(len(single), 1)
        self.assertTrue(single[0]["is_gif"])
        self.assertEqual(single[0]["src"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/ccc333.gif"))
        self.assertEqual(single[0]["thumb"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/ccc333.gif@480w.webp"))

        grid = extract_reply_pictures(
            {
                "pictures": [
                    {"img_src": PIC_GIF, "img_width": 400, "img_height": 400},
                    {"img_src": PIC_1, "play_gif_thumbnail": True},
                ]
            }
        )
        self.assertEqual(len(grid), 2)
        self.assertTrue(grid[0]["is_gif"])
        self.assertEqual(grid[0]["src"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/ccc333.gif"))
        self.assertEqual(grid[0]["thumb"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/ccc333.gif@240w_240h_1c.webp"))
        self.assertTrue(grid[1]["is_gif"])
        self.assertEqual(grid[1]["src"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg"))
        self.assertEqual(grid[1]["thumb"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg@240w_240h_1c.webp"))

    def test_preserves_existing_at_suffix_without_doubling(self):
        url = "https://i0.hdslb.com/bfs/new_dyn/aaa111.jpg@300w.webp"
        pics = extract_reply_pictures({"pictures": [{"img_src": url}]})
        self.assertEqual(len(pics), 1)
        expected = sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg@300w.webp")
        self.assertEqual(pics[0]["src"], expected)
        self.assertEqual(pics[0]["thumb"], expected)

    def test_allows_protocol_relative_and_strips_query_and_fragment(self):
        pics = extract_reply_pictures({"pictures": [{"img_src": "//i0.hdslb.com/bfs/new_dyn/a.jpg?token=1#hash"}]})
        self.assertEqual(len(pics), 1)
        self.assertEqual(pics[0]["src"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/a.jpg"))
        self.assertNotIn("token", pics[0]["src"])
        self.assertNotIn("hash", pics[0]["src"])

    def test_filters_out_unsafe_or_foreign_urls(self):
        pics = extract_reply_pictures(
            {
                "pictures": [
                    {"img_src": "https://evil.example/a.jpg"},
                    {"img_src": "javascript:alert(1)"},
                    {"img_src": "https://i0.hdslb.com/../secret.jpg"},
                    {"img_src": 'https://i0.hdslb.com/a".jpg'},
                    "not-a-dict",
                    {"img_src": PIC_1},
                ]
            }
        )
        self.assertEqual(len(pics), 1)
        self.assertEqual(pics[0]["src"], sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg"))

    def test_caps_at_nine_pictures(self):
        raw = [{"img_src": f"https://i0.hdslb.com/bfs/new_dyn/p{i}.jpg"} for i in range(15)]
        pics = extract_reply_pictures({"pictures": raw})
        self.assertEqual(len(pics), 9)

    def test_degenerate_inputs_and_dimensions(self):
        for bad in (None, "", 123, [], {}, {"pictures": None}, {"pictures": []}, {"pictures": "bad"}):
            self.assertEqual(extract_reply_pictures(bad), [])

        pics = extract_reply_pictures(
            {
                "pictures": [
                    {"img_src": PIC_1, "img_width": True, "img_height": -10},
                    {"img_src": PIC_2, "img_width": "bad", "img_height": 0},
                ]
            }
        )
        self.assertIsNone(pics[0]["width"])
        self.assertIsNone(pics[0]["height"])
        self.assertIsNone(pics[1]["width"])
        self.assertIsNone(pics[1]["height"])


class CommentPicturesTemplateTests(unittest.IsolatedAsyncioTestCase):
    async def test_comment_items_and_sub_comments_render_proxied_pictures(self):
        reply = {
            "rpid": 12345,
            "member": {
                "mid": 1,
                "uname": "tester",
                "avatar": "https://i0.hdslb.com/bfs/face/avatar.jpg",
                "level_info": {"current_level": 5},
            },
            "content": {
                "message": "check this",
                "pictures": [
                    {"img_src": PIC_1, "img_width": 640, "img_height": 480},
                    {"img_src": PIC_GIF, "img_width": 200, "img_height": 200},
                ],
            },
            "ctime": 1700000000,
            "like": 10,
            "rcount": 0,
        }
        async with app.test_request_context("/?lang=de"):
            html_main = await render_template_with_theme(
                "components/comment_items.html",
                vcomments={"replies": [reply], "next_offset": "", "is_end": True, "mode": 3},
                vid="BV1xx411c7mD",
            )
            html_sub = await render_template_with_theme(
                "components/sub_comments.html",
                sub_comments={"replies": [reply], "page": {"num": 1, "size": 20, "count": 1}},
                parent_rpid=12345,
            )

        expected_full = sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg")
        expected_thumb = sign_pic_target("i0.hdslb.com/bfs/new_dyn/aaa111.jpg@240w_240h_1c.webp")
        expected_gif_full = sign_pic_target("i0.hdslb.com/bfs/new_dyn/ccc333.gif")
        expected_gif_thumb = sign_pic_target("i0.hdslb.com/bfs/new_dyn/ccc333.gif@240w_240h_1c.webp")

        for rendered in (html_main, html_sub):
            self.assertIn("comment-pictures", rendered)
            self.assertIn(f'data-full-src="{expected_full}"', rendered)
            self.assertIn(f'src="{expected_thumb}"', rendered)
            self.assertIn('aria-label="Bild 1 von 2 öffnen"', rendered)
            self.assertIn(f'data-full-src="{expected_gif_full}"', rendered)
            self.assertIn(f'src="{expected_gif_thumb}"', rendered)
            self.assertIn('fetchpriority="low"', rendered)
            self.assertIn(">GIF<", rendered)
            self.assertNotIn("https://i0.hdslb.com", rendered)

    async def test_single_picture_without_dimensions_has_min_size_placeholder(self):
        reply = {
            "rpid": 12346,
            "member": {
                "mid": 1,
                "uname": "tester",
                "avatar": "https://i0.hdslb.com/bfs/face/avatar.jpg",
                "level_info": {"current_level": 5},
            },
            "content": {
                "message": "single without dims",
                "pictures": [{"img_src": PIC_1}],
            },
            "ctime": 1700000000,
            "like": 1,
            "rcount": 0,
        }
        async with app.test_request_context("/"):
            html_main = await render_template_with_theme(
                "components/comment_items.html",
                vcomments={"replies": [reply], "next_offset": "", "is_end": True, "mode": 3},
                vid="BV1xx411c7mD",
            )
        self.assertIn("min-h-24 min-w-24", html_main)
        self.assertIn('fetchpriority="low"', html_main)

    async def test_pinned_badge_renders_for_top_reply(self):
        reply = {
            "rpid": 999,
            "isTop": True,
            "member": {
                "mid": 1,
                "uname": "uploader",
                "avatar": "https://i0.hdslb.com/bfs/face/avatar.jpg",
                "level_info": {"current_level": 6},
            },
            "content": {"message": "see 01:23"},
            "ctime": 1700000000,
            "like": 10,
            "rcount": 0,
        }
        async with app.test_request_context("/"):
            html_main = await render_template_with_theme(
                "components/comment_items.html",
                vcomments={"replies": [reply], "next_offset": "", "is_end": True, "mode": 3},
                vid="BV1xx411c7mD",
            )
        self.assertIn("bili-pinned-badge", html_main)
        self.assertIn('data-seek="83"', html_main)

    async def test_non_video_comment_type_keeps_plain_timestamps_in_templates(self):
        reply = {
            "rpid": 1001,
            "member": {
                "mid": 1,
                "uname": "reader",
                "avatar": "https://i0.hdslb.com/bfs/face/avatar.jpg",
                "level_info": {"current_level": 4},
            },
            "content": {"message": "see 01:23 and BV1xx411c7mD"},
            "ctime": 1700000000,
            "like": 3,
            "rcount": 0,
        }
        async with app.test_request_context("/"):
            html_article_main = await render_template_with_theme(
                "components/comment_items.html",
                vcomments={"replies": [reply], "next_offset": "", "is_end": True, "mode": 3},
                vid="12345",
                comment_type=12,
            )
            html_article_sub = await render_template_with_theme(
                "components/sub_comments.html",
                sub_comments={"replies": [reply], "page": {"num": 1, "size": 20, "count": 1}},
                parent_rpid=1001,
                comment_type=12,
            )
            html_video_sub = await render_template_with_theme(
                "components/sub_comments.html",
                sub_comments={"replies": [reply], "page": {"num": 1, "size": 20, "count": 1}},
                parent_rpid=1001,
            )

        for rendered in (html_article_main, html_article_sub):
            self.assertIn("01:23", rendered)
            self.assertNotIn("comment-timestamp", rendered)
            self.assertNotIn("data-seek=", rendered)
            self.assertIn('href="/video/BV1xx411c7mD"', rendered)
        self.assertIn('data-seek="83"', html_video_sub)


class TimestampAndCollectionTests(unittest.TestCase):
    def test_timestamp_linkification_in_reply_and_description(self):
        out = render_reply_content({"message": "Jump to 03:25 or 1:02:30, ignore https://a.b/03:25 and 99:99"})
        self.assertIn('<button type="button" class="comment-timestamp', out)
        self.assertIn('data-seek="205">03:25</button>', out)
        self.assertIn('data-seek="3750">1:02:30</button>', out)
        self.assertIn("https://a.b/03:25", out)
        self.assertIn("99:99", out)

        desc = format_description("00:15 Intro\n1:00:05 End\n<script>01:00</script>")
        self.assertIn('data-seek="15">00:15</button>', desc)
        self.assertIn('data-seek="3605">1:00:05</button>', desc)
        self.assertIn("&lt;script&gt;", desc)
        self.assertNotIn("<script>", desc)

    def test_timestamp_linkification_disabled_preserves_video_ids_and_emotes(self):
        out = render_reply_content(
            {
                "message": "03:25 [doge] see BV1xx411c7mD and 1:02:30",
                "emote": {"[doge]": {"url": "https://i0.hdslb.com/bfs/emote/doge.png"}},
            },
            linkify_timestamps=False,
        )
        self.assertIn("03:25", out)
        self.assertIn("1:02:30", out)
        self.assertNotIn("comment-timestamp", out)
        self.assertNotIn("data-seek=", out)
        self.assertIn('href="/video/BV1xx411c7mD"', out)
        self.assertIn('alt="[doge]"', out)

        plain_out = render_reply_content("03:25 BV1xx411c7mD", linkify_timestamps=False)
        self.assertIn("03:25", plain_out)
        self.assertNotIn("comment-timestamp", plain_out)
        self.assertIn('href="/video/BV1xx411c7mD"', plain_out)

    def test_extract_ugc_season_handles_sections_and_next_bvid(self):
        vinfo = {
            "bvid": "BV1ep2",
            "ugc_season": {
                "title": "My Series",
                "sections": [
                    {
                        "title": "Part A",
                        "episodes": [
                            {
                                "bvid": "BV1ep1",
                                "title": "Ep 1",
                                "arc": {"pic": "http://i0.hdslb.com/1.jpg", "duration": 120},
                            },
                            {
                                "bvid": "BV1ep2",
                                "title": "Ep 2",
                                "arc": {"pic": "https://i0.hdslb.com/2.jpg", "duration": 180},
                            },
                        ],
                    },
                    {
                        "title": "Part B",
                        "episodes": [
                            {"bvid": "BV1ep3", "title": "Ep 3", "page": {"duration": 240}},
                            {"bvid": "../evil", "title": "Bad"},
                        ],
                    },
                ],
            },
        }
        season = extract_ugc_season(vinfo)
        self.assertIsNotNone(season)
        self.assertEqual(season["title"], "My Series")
        self.assertEqual(season["ep_count"], 3)
        self.assertEqual(season["next_bvid"], "BV1ep3")
        self.assertEqual(season["sections"][0]["episodes"][0]["pic"], "https://i0.hdslb.com/1.jpg")
        self.assertEqual(season["sections"][1]["episodes"][0]["duration"], 240)
        self.assertEqual(len(season["sections"][1]["episodes"]), 1)

        self.assertIsNone(extract_ugc_season({}))
        self.assertIsNone(extract_ugc_season({"ugc_season": {"sections": []}}))


class CommentPicturesLazyLoaderTests(unittest.TestCase):
    def test_comments_js_defers_and_bounds_comment_picture_loads(self):
        js_path = Path(__file__).resolve().parents[1] / "static" / "themes" / "modern" / "js" / "comments.js"
        script = r"""
const fs = require("fs");
const vm = require("vm");

function makeImg(src) {
  const attrs = { src };
  const listeners = {};
  const img = {
    tagName: "IMG",
    dataset: {},
    isConnected: true,
    complete: false,
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    setAttribute(k, v) { attrs[k] = String(v); },
    removeAttribute(k) { delete attrs[k]; },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    dispatch(type) {
      const fns = (listeners[type] || []).splice(0);
      if (type === "load" || type === "error") img.complete = true;
      for (const fn of fns) fn();
    },
  };
  return img;
}

function makeContainer(id, attrs = {}) {
  const listeners = {};
  return {
    id,
    dataset: { ...attrs },
    innerHTML: "",
    children: [],
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    addEventListener(t, fn) { (listeners[t] = listeners[t] || []).push(fn); },
    getAttribute(k) { return null; },
    setAttribute() {},
    removeAttribute() {},
    querySelector() { return null; },
    querySelectorAll(sel) {
      if (sel.includes("img[data-lazy-src]")) {
        return this.children.filter((el) => Boolean(el.dataset && el.dataset.lazySrc));
      }
      return [];
    },
    appendChild(frag) {
      this.children.push(...frag._imgs);
    },
  };
}

const observers = [];
class MockIntersectionObserver {
  constructor(cb, opts) {
    this.cb = cb;
    this.opts = opts;
    this.observed = new Set();
    this.disconnected = false;
    observers.push(this);
  }
  observe(el) { this.observed.add(el); }
  unobserve(el) { this.observed.delete(el); }
  disconnect() { this.disconnected = true; this.observed.clear(); }
  trigger(entries) { this.cb(entries); }
}

const commentsContainer = makeContainer("comments-loader-container");
const docListeners = {};
const winListeners = {};
const allHydratedImgs = [];

const documentObj = {
  addEventListener(t, fn) { (docListeners[t] = docListeners[t] || []).push(fn); },
  getElementById(id) { return id === "comments-loader-container" ? commentsContainer : null; },
  querySelector() { return null; },
  querySelectorAll(sel) {
    if (sel.includes("img[data-pic-observed]")) {
      return allHydratedImgs.filter((el) => el.dataset && el.dataset.picObserved !== undefined);
    }
    if (sel.includes("img[data-lazy-src]")) {
      return allHydratedImgs.filter((el) => el.dataset && el.dataset.lazySrc);
    }
    return [];
  },
  createElement(tag) {
    if (tag === "template") {
      const tpl = {
        _html: "",
        content: {
          _imgs: [],
          querySelectorAll(sel) {
            if (sel.includes("img[src]")) return this._imgs.filter((el) => el.getAttribute("src") !== null);
            return [];
          },
        },
        set innerHTML(html) {
          this._html = html;
          const matches = [...String(html).matchAll(/src="([^"]+)"/g)];
          this.content._imgs = matches.map((m) => makeImg(m[1]));
          allHydratedImgs.push(...this.content._imgs);
        },
        get innerHTML() { return this._html; },
      };
      return tpl;
    }
    return makeContainer(tag);
  },
};

const htmlPayload = Array.from({ length: 8 }, (_, i) =>
  `<a class="comment-pic-link"><img src="/proxy/pic/p${i}.webp"></a>`
).join("");

const windowObj = {
  addEventListener(t, fn) { (winListeners[t] = winListeners[t] || []).push(fn); },
  location: { search: "" },
  current_vid: "BV1test",
  idx: 1,
  is_progressive_audio: false,
  MikuComments: {},
  helpers: {},
};

const ctx = {
  window: windowObj,
  document: documentObj,
  IntersectionObserver: MockIntersectionObserver,
  I18n: { t: (s) => s, n: (a, b, c) => (c === 1 ? a : b) },
  fetch: () => Promise.resolve({ ok: true, text: () => Promise.resolve(htmlPayload) }),
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
};
ctx.globalThis = ctx;

vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), ctx);

(async () => {
  for (const fn of docListeners.DOMContentLoaded || []) fn();
  await new Promise((r) => setTimeout(r, 20));

  const imgs = commentsContainer.children;
  const eagerLoaded = imgs.filter((img) => img.getAttribute("src") !== null).length;
  const deferredCount = imgs.filter((img) => Boolean(img.dataset.lazySrc)).length;

  const obs = observers[0];
  obs.trigger(imgs.slice(0, 6).map((target) => ({ target, isIntersecting: true })));
  const activeAfter6 = imgs.filter((img) => img.getAttribute("src") !== null).length;

  obs.trigger([{ target: imgs[5], isIntersecting: false }]);
  imgs[0].dispatch("load");
  imgs[1].dispatch("error");
  const loadedAfterFinish = imgs.map((img) => img.getAttribute("src") !== null);

  for (const fn of winListeners.pagehide || []) fn();
  const disconnectedOnHide = obs.disconnected;
  const observedFlagAfterHide = imgs.filter((img) => img.dataset.picObserved !== undefined).length;

  for (const fn of winListeners.pageshow || []) fn({ persisted: true });
  const obsAfterShow = observers[1];
  const reobservedCount = obsAfterShow ? obsAfterShow.observed.size : 0;

  process.stdout.write(JSON.stringify({
    total: imgs.length,
    eagerLoaded,
    deferredCount,
    rootMargin: obs.opts.rootMargin,
    activeAfter6,
    loadedAfterFinish,
    disconnectedOnHide,
    observedFlagAfterHide,
    reobservedCount,
  }));
})();
"""
        proc = subprocess.run(
            ["node", "-e", script, str(js_path)],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["total"], 8)
        self.assertEqual(data["eagerLoaded"], 0)
        self.assertEqual(data["deferredCount"], 8)
        self.assertEqual(data["rootMargin"], "200px 0px")
        self.assertEqual(data["activeAfter6"], 4)
        self.assertEqual(
            data["loadedAfterFinish"],
            [True, True, True, True, True, False, False, False],
        )
        self.assertTrue(data["disconnectedOnHide"])
        self.assertEqual(data["observedFlagAfterHide"], 0)
        self.assertEqual(data["reobservedCount"], 6)

    def test_comments_js_releases_inflight_pics_on_sort_switch_detach_and_article_pagehide(self):
        js_path = Path(__file__).resolve().parents[1] / "static" / "themes" / "modern" / "js" / "comments.js"
        script = r"""
const fs = require("fs");
const vm = require("vm");

function runScenario({ hasVideoCommentsLoader }) {
  function makeImg(src) {
    const attrs = { src };
    const listeners = {};
    const img = {
      tagName: "IMG",
      dataset: {},
      isConnected: true,
      complete: false,
      getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
      setAttribute(k, v) { attrs[k] = String(v); },
      removeAttribute(k) { delete attrs[k]; },
      addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
      removeEventListener(type, fn) {
        if (!listeners[type]) return;
        listeners[type] = listeners[type].filter((f) => f !== fn);
      },
      dispatch(type) {
        const fns = (listeners[type] || []).splice(0);
        if (type === "load" || type === "error") img.complete = true;
        for (const fn of fns) fn();
      },
    };
    return img;
  }

  function makeContainer(id, attrs = {}) {
    const listeners = {};
    const el = {
      id,
      dataset: { ...attrs },
      _html: "",
      children: [],
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
      addEventListener(t, fn) { (listeners[t] = listeners[t] || []).push(fn); },
      getAttribute() { return null; },
      setAttribute() {},
      removeAttribute() {},
      contains(node) { return this.children.includes(node); },
      querySelector() { return null; },
      querySelectorAll(sel) {
        if (sel.includes("img[data-lazy-src]")) {
          return this.children.filter((n) => Boolean(n.dataset && n.dataset.lazySrc));
        }
        if (sel.includes("img[data-pic-observed]")) {
          return this.children.filter((n) => n.dataset && n.dataset.picObserved !== undefined);
        }
        if (sel.includes(".comment-pic-link img")) {
          return [...this.children];
        }
        return [];
      },
      appendChild(frag) {
        this.children.push(...frag._imgs);
      },
      set innerHTML(v) {
        this._html = v;
        if (v === "") {
          for (const child of this.children) child.isConnected = false;
          this.children = [];
        }
      },
      get innerHTML() { return this._html; },
    };
    return el;
  }

  const observers = [];
  class MockIntersectionObserver {
    constructor(cb, opts) {
      this.cb = cb;
      this.opts = opts;
      this.observed = new Set();
      this.disconnected = false;
      observers.push(this);
    }
    observe(el) { this.observed.add(el); }
    unobserve(el) { this.observed.delete(el); }
    disconnect() { this.disconnected = true; this.observed.clear(); }
    trigger(entries) { this.cb(entries); }
  }

  const commentsContainer = makeContainer("comments-loader-container");
  const commentsList = makeContainer("comments-list");
  const sortBar = makeContainer("comments-sort-bar", { vid: "BV1test", idx: "1", commentType: "1", upperMid: "99" });
  const docListeners = {};
  const winListeners = {};
  const allImgs = [];

  if (!hasVideoCommentsLoader) {
    for (let i = 0; i < 6; i += 1) {
      const img = makeImg(`/proxy/pic/art${i}.webp`);
      img.dataset.lazySrc = `/proxy/pic/art${i}.webp`;
      img.removeAttribute("src");
      commentsList.children.push(img);
      allImgs.push(img);
    }
  }

  const documentObj = {
    addEventListener(t, fn) { (docListeners[t] = docListeners[t] || []).push(fn); },
    getElementById(id) {
      if (id === "comments-loader-container") return hasVideoCommentsLoader ? commentsContainer : null;
      if (id === "comments-list") return commentsList;
      if (id === "comments-sort-bar") return sortBar;
      return null;
    },
    querySelector() { return null; },
    querySelectorAll(sel) {
      const connected = allImgs.filter((el) => el.isConnected !== false);
      if (sel.includes("img[data-pic-observed]")) {
        return connected.filter((el) => el.dataset && el.dataset.picObserved !== undefined);
      }
      if (sel.includes("img[data-lazy-src]")) {
        return connected.filter((el) => el.dataset && el.dataset.lazySrc);
      }
      return [];
    },
    createElement(tag) {
      if (tag === "template") {
        return {
          _html: "",
          content: {
            _imgs: [],
            querySelectorAll(sel) {
              if (sel.includes("img[src]")) return this._imgs.filter((el) => el.getAttribute("src") !== null);
              return [];
            },
          },
          set innerHTML(html) {
            this._html = html;
            const matches = [...String(html).matchAll(/src="([^"]+)"/g)];
            this.content._imgs = matches.map((m) => makeImg(m[1]));
            allImgs.push(...this.content._imgs);
          },
          get innerHTML() { return this._html; },
        };
      }
      return makeContainer(tag);
    },
  };

  let fetchCall = 0;
  const makeHtml = (prefix, count) =>
    Array.from({ length: count }, (_, i) => `<a class="comment-pic-link"><img src="/proxy/pic/${prefix}${i}.webp"></a>`).join("");

  const windowObj = {
    addEventListener(t, fn) { (winListeners[t] = winListeners[t] || []).push(fn); },
    location: { search: "" },
    current_vid: hasVideoCommentsLoader ? "BV1test" : undefined,
    idx: 1,
    is_progressive_audio: false,
    MikuComments: {},
    helpers: {},
  };

  const ctx = {
    window: windowObj,
    document: documentObj,
    IntersectionObserver: MockIntersectionObserver,
    I18n: { t: (s) => s, n: (a, b, c) => (c === 1 ? a : b) },
    fetch: () => {
      fetchCall += 1;
      const html = fetchCall === 1 ? makeHtml("init", 4) : makeHtml("sorted", 4);
      return Promise.resolve({ ok: true, text: () => Promise.resolve(html) });
    },
    URLSearchParams,
    console,
    setTimeout,
    clearTimeout,
  };
  ctx.globalThis = ctx;

  vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
  for (const fn of docListeners.DOMContentLoaded || []) fn();

  return { commentsContainer, commentsList, observers, winListeners, docListeners, windowObj };
}

(async () => {
  const video = runScenario({ hasVideoCommentsLoader: true });
  await new Promise((r) => setTimeout(r, 20));
  const initialImgs = [...video.commentsContainer.children];
  video.observers[0].trigger(initialImgs.map((target) => ({ target, isIntersecting: true })));
  const initialActive = initialImgs.filter((img) => img.getAttribute("src") !== null).length;

  video.commentsList.children = [...initialImgs];
  const sortBtn = {
    dataset: { sort: "2" },
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute() {},
    closest(sel) { return sel === ".comment-sort-btn" ? this : null; },
  };
  for (const fn of video.docListeners.click || []) fn({ target: sortBtn });
  await new Promise((r) => setTimeout(r, 20));

  const sortedImgs = [...video.commentsList.children];
  video.observers[0].trigger(sortedImgs.map((target) => ({ target, isIntersecting: true })));
  const sortedActive = sortedImgs.filter((img) => img.getAttribute("src") !== null).length;

  const article = runScenario({ hasVideoCommentsLoader: false });
  for (const fn of article.winListeners.pageshow || []) fn({ persisted: true });
  const artObs1 = article.observers[0];
  artObs1.trigger(article.commentsList.children.map((target) => ({ target, isIntersecting: true })));
  const artActiveBeforeHide = article.commentsList.children.filter((i) => i.getAttribute("src") !== null).length;
  for (const fn of article.winListeners.pagehide || []) fn();
  const artLazyAfterHide = article.commentsList.children.filter((i) => Boolean(i.dataset.lazySrc)).length;
  for (const fn of article.winListeners.pageshow || []) fn({ persisted: true });
  const artObs2 = article.observers[1];
  artObs2.trigger(article.commentsList.children.map((target) => ({ target, isIntersecting: true })));
  const artActiveAfterShow = article.commentsList.children.filter((i) => i.getAttribute("src") !== null).length;

  process.stdout.write(JSON.stringify({
    initialActive,
    sortedActive,
    artActiveBeforeHide,
    artLazyAfterHide,
    artActiveAfterShow,
  }));
})();
"""
        proc = subprocess.run(
            ["node", "-e", script, str(js_path)],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["initialActive"], 4)
        self.assertEqual(data["sortedActive"], 4)
        self.assertEqual(data["artActiveBeforeHide"], 4)
        self.assertEqual(data["artLazyAfterHide"], 6)
        self.assertEqual(data["artActiveAfterShow"], 4)


if __name__ == "__main__":
    unittest.main()
