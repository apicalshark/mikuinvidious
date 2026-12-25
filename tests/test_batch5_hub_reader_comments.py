# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Regression tests for Batch 5 Tasks 6-8 (comments, PGC/Bangumi hub, reader UI)."""

import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import miku.app
import miku.core.rate_limit as rate_limit
import miku.services.cache as svc_cache
import miku.services.pgc as svc_pgc
import miku.state as shared_state
import miku.views.bangumi as views_bangumi
from fake_api import FakeApi
from fake_redis import FakeRedis
from miku.media.transformers import render_reply_content
from miku.services.cache import versioned_key

ROOT = Path(__file__).resolve().parent.parent


def _hub_season_payload() -> dict:
    return {
        "result": {
            "season_id": 55001,
            "title": "Miku Stage S2",
            "evaluate": "Season 2 synopsis.",
            "cover": "https://i0.hdslb.com/s2.jpg",
            "publish": {"pub_time": "2026-01-01 00:00:00"},
            "stat": {"views": 500000, "likes": 12000, "favorites": 8500},
            "areas": [{"id": 2, "name": "Japan"}],
            "styles": ["Music", "Sci-Fi"],
            "new_ep": {"id": 3002, "index_show": "Updated to Ep 2"},
            "rating": {"score": 9.8, "count": 4200},
            "seasons": [
                {"season_id": 55000, "season_title": "Season 1", "badge": ""},
                {"season_id": 55001, "season_title": "Season 2", "badge": "New"},
            ],
            "episodes": [
                {
                    "id": 3001,
                    "bvid": "BV1xx411c7mD",
                    "cid": 7001,
                    "title": "1",
                    "long_title": "Opening Encore",
                    "cover": "https://i0.hdslb.com/ep1.jpg",
                    "duration": 1440,
                },
                {
                    "id": 3002,
                    "bvid": "BV1xx411c7mE",
                    "cid": 7002,
                    "title": "2",
                    "long_title": "Digital Chorus",
                    "cover": "https://i0.hdslb.com/ep2.jpg",
                    "duration": 1430,
                },
            ],
            "section": [
                {
                    "id": 10,
                    "title": "PV & Specials",
                    "episodes": [
                        {
                            "id": 3901,
                            "bvid": "BV1xx411c7mF",
                            "cid": 7901,
                            "title": "PV1",
                            "long_title": "Teaser PV",
                            "cover": "https://i0.hdslb.com/pv1.jpg",
                            "duration": 90,
                        }
                    ],
                },
                {"id": 11, "title": "Empty", "episodes": []},
            ],
        }
    }


class TestTask6CommentsLinkificationAndBadges(unittest.IsolatedAsyncioTestCase):
    def test_render_reply_content_mentions_urls_and_xss_safety(self):
        content = {
            "message": (
                "Shoutout @MikuChan check https://www.bilibili.com/video/BV1xx411c7mD "
                "and https://b23.tv/abc123 and <script>alert(1)</script> at 01:23 [doge]"
            ),
            "members": [{"mid": "3939", "uname": "MikuChan"}],
            "emote": {
                "[doge]": {
                    "text": "[doge]",
                    "url": "https://i0.hdslb.com/bfs/emote/doge.png",
                    "meta": {"size": 1},
                }
            },
        }
        rendered = render_reply_content(content, linkify_timestamps=True)
        self.assertIn('<a href="/space/3939" class="text-primary hover:underline">@MikuChan</a>', rendered)
        self.assertIn('href="/video/BV1xx411c7mD"', rendered)
        self.assertIn('href="/b23/abc123"', rendered)
        self.assertNotIn('href="https://b23.tv/abc123"', rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertIn('data-seek="83"', rendered)
        self.assertIn('alt="[doge]"', rendered)

    def test_render_reply_content_mixed_case_mentions_preserve_casing_and_escaping(self):
        base_members = [{"mid": "12345", "uname": "Alice"}, {"mid": "67890", "uname": "Bob<3"}]
        rendered_plain = render_reply_content(
            {"message": "hi @alice and @ALICE and @bob<3 and @Unknown", "members": base_members},
            linkify_timestamps=False,
        )
        self.assertIn('<a href="/space/12345" class="text-primary hover:underline">@alice</a>', rendered_plain)
        self.assertIn('<a href="/space/12345" class="text-primary hover:underline">@ALICE</a>', rendered_plain)
        self.assertIn('<a href="/space/67890" class="text-primary hover:underline">@bob&lt;3</a>', rendered_plain)
        self.assertIn("@Unknown", rendered_plain)
        self.assertNotIn('href="/space/Unknown"', rendered_plain)

        rendered_with_emote = render_reply_content(
            {
                "message": "ping @aLiCe [smile]",
                "members": base_members,
                "emote": {
                    "[smile]": {
                        "text": "[smile]",
                        "url": "https://i0.hdslb.com/bfs/emote/smile.png",
                        "meta": {"size": 1},
                    }
                },
            },
            linkify_timestamps=False,
        )
        self.assertIn('<a href="/space/12345" class="text-primary hover:underline">@aLiCe</a>', rendered_with_emote)
        self.assertIn('alt="[smile]"', rendered_with_emote)

    async def test_comment_card_up_badge_creator_chips_and_sub_thread_rail(self):
        async with miku.app.app.test_request_context("/video/BV1xx411c7mD"):
            html = await shared_state.render_template_with_theme(
                "components/comment_items.html",
                vid="BV1xx411c7mD",
                vcomments={
                    "upper": {"mid": 1001},
                    "replies": [
                        {
                            "rpid": 1,
                            "ctime": 1700000000,
                            "like": 42,
                            "rcount": 2,
                            "member": {"mid": "1001", "uname": "CreatorName", "avatar": ""},
                            "content": {"message": "Pinned creator comment"},
                            "up_action": {"like": True, "reply": True},
                            "reply_control": {"up_reply": True},
                        }
                    ],
                },
            )
            sub_html = await shared_state.render_template_with_theme(
                "components/sub_comments.html",
                vid="BV1xx411c7mD",
                upper_mid=1001,
                sub_comments={
                    "page": {"num": 1, "size": 10, "count": 1},
                    "upper": {"mid": 1001},
                    "replies": [
                        {
                            "rpid": 2,
                            "ctime": 1700000001,
                            "like": 5,
                            "member": {"mid": "1001", "uname": "CreatorName", "avatar": ""},
                            "content": {"message": "Sub reply"},
                            "up_action": {"like": False, "reply": False},
                        }
                    ],
                },
            )

        self.assertIn("bili-up-badge", html)
        self.assertIn("bili-creator-liked", html)
        self.assertIn("bili-creator-replied", html)
        self.assertIn("border-l-2", sub_html)
        self.assertIn("pl-3", sub_html)
        self.assertIn("bili-up-badge", sub_html)

    async def test_comment_templates_tolerate_malformed_owner_and_author_metadata(self):
        malformed_values = ("raw-string", ["list"], 12345, None)
        async with miku.app.app.test_request_context("/video/BV1xx411c7mD"):
            for bad_val in malformed_values:
                with self.subTest(bad_val=bad_val):
                    meta_html = await shared_state.render_template_with_theme(
                        "components/meta_part.html",
                        vid="BV1xx411c7mD",
                        is_live=False,
                        vinfo={"owner": bad_val},
                        arinfo={"author": bad_val, "mid": 2002},
                        vcomments={"page": {"count": 0}, "replies": []},
                    )
                    self.assertIn('data-upper-mid="2002"', meta_html)

                    items_html = await shared_state.render_template_with_theme(
                        "components/comment_items.html",
                        vid="BV1xx411c7mD",
                        vinfo={"owner": bad_val},
                        arinfo={"author": bad_val, "mid": 2002},
                        vcomments={
                            "replies": [
                                {
                                    "rpid": 9,
                                    "ctime": 1700000000,
                                    "like": 1,
                                    "member": {"mid": "2002", "uname": "Author", "avatar": ""},
                                    "content": {"message": "Hello"},
                                }
                            ]
                        },
                    )
                    self.assertIn("bili-up-badge", items_html)

            meta_no_mid = await shared_state.render_template_with_theme(
                "components/meta_part.html",
                vid="BV1xx411c7mD",
                is_live=False,
                vinfo={"owner": "bad"},
                arinfo={"author": "bad"},
                vcomments={"page": {"count": 0}, "replies": []},
            )
            self.assertNotIn("data-upper-mid=", meta_no_mid)


class TestTask7PgcUnifiedCacheAndBangumiHub(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        svc_pgc.clear_pgc_singleflight()

    async def asyncTearDown(self) -> None:
        svc_pgc.clear_pgc_singleflight()

    async def test_bangumi_view_uses_shared_pgc_cache_and_full_width_layout(self):
        fake_redis = FakeRedis()
        season_request = AsyncMock(side_effect=lambda: _hub_season_payload())

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.dict(shared_state.appconf["site"], {"nyaa_bangumi": False}),
            patch("miku.api.client.Api", FakeApi.factory(handler=lambda _api: season_request())),
            patch.object(svc_cache.time, "time", return_value=20_000.0),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "appcred", None),
        ):
            client = miku.app.app.test_client()
            resp1 = await client.get("/bangumi/view/55001")
            self.assertEqual(resp1.status_code, 200)
            body = await resp1.get_data(as_text=True)

            # Second request hits shared Redis cache with zero additional upstream fetches
            resp2 = await client.get("/bangumi/view/55001")
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(season_request.await_count, 1)

        self.assertIn("Miku Stage S2", body)
        self.assertIn("Updated to Ep 2", body)
        self.assertIn("9.8", body)
        self.assertIn("Music", body)
        self.assertIn("Start watching", body)
        self.assertIn("bangumi-season-switcher", body)
        self.assertIn("Main episodes", body)
        self.assertIn("PV &amp; Specials", body)
        self.assertIn("bangumi-ep-search", body)
        self.assertIn("bangumi-ep-sort", body)
        self.assertNotIn("nyaa-sidebar-container", body)
        self.assertIn("md:grid-cols-2", body)

        # Shared cache also populated ep keys
        self.assertIn(versioned_key("pgc:season:55001"), fake_redis.store)
        self.assertIn(versioned_key("pgc:ep:3001"), fake_redis.store)

    async def test_legacy_cached_season_enriches_via_get_meta_fallback(self):
        fake_redis = FakeRedis()
        legacy_season = {
            "season_id": 55002,
            "title": "Legacy Cached Season",
            "evaluate": "Legacy desc",
            "cover": "https://i0.hdslb.com/legacy.jpg",
            "pub_time": "",
            "stat": {"views": 100},
            "episodes": [{"id": 4001, "bvid": "BV1xx411c7mD", "cid": 8001, "title": "1", "long_title": "Ep 1"}],
            "section": [],
            "fetched_at": 20_000.0,
        }
        fake_redis.store[versioned_key("pgc:season:55002")] = json.dumps(legacy_season)

        class LegacyMetaBangumi:
            def __init__(self, *args, **kwargs):
                pass

            async def get_meta(self):
                return {
                    "media": {
                        "areas": [{"name": "Japan"}],
                        "styles": ["Fantasy"],
                        "rating": {"score": 9.1, "count": 123},
                    }
                }

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch.object(svc_cache.time, "time", return_value=20_000.0),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "appcred", None),
            patch.object(views_bangumi.bangumi, "Bangumi", LegacyMetaBangumi),
        ):
            client = miku.app.app.test_client()
            resp = await client.get("/bangumi/view/55002")
            self.assertEqual(resp.status_code, 200)
            body = await resp.get_data(as_text=True)

        self.assertIn("Legacy Cached Season", body)
        self.assertIn("Fantasy", body)
        self.assertIn("9.1", body)

    async def test_bangumi_play_renders_sibling_season_switcher(self):
        fake_redis = FakeRedis()
        season_request = AsyncMock(side_effect=lambda: _hub_season_payload())

        with (
            patch.dict(rate_limit.appconf["rate_limit"], {"enabled": False}),
            patch("miku.api.client.Api", FakeApi.factory(handler=lambda _api: season_request())),
            patch.object(svc_cache.time, "time", return_value=20_000.0),
            patch.object(shared_state, "appredis", fake_redis),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "appcred", None),
        ):
            client = miku.app.app.test_client()
            resp = await client.get("/bangumi/play/ep3001")
            self.assertEqual(resp.status_code, 200)
            body = await resp.get_data(as_text=True)

        self.assertIn("video-bangumi-season-switcher", body)
        self.assertIn("/bangumi/view/55000", body)


class TestTask8ReaderGalleryAndToolbar(unittest.IsolatedAsyncioTestCase):
    async def test_read_template_renders_uncropped_gallery_toolbar_and_unconditional_reader_js(self):
        base_arinfo = {
            "title": "Miku Illustration Guide",
            "publish_time": 1700000000,
            "author": {"mid": 39, "name": "MikuAuthor", "face": ""},
            "stats": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
            "covers": ["https://i0.hdslb.com/c1.jpg", "https://i0.hdslb.com/c2.jpg"],
        }
        async with miku.app.app.test_request_context("/read/cv123"):
            multi_html = await shared_state.render_template_with_theme(
                "read.html",
                cid="cv123",
                is_opus=False,
                arinfo=base_arinfo,
                article_content='<h2>Section One</h2><pre><code class="language-python">print(1)</code></pre>',
            )
            single_arinfo = {**base_arinfo, "covers": ["https://i0.hdslb.com/c1.jpg"]}
            single_html = await shared_state.render_template_with_theme(
                "read.html",
                cid="cv123",
                is_opus=True,
                arinfo=single_arinfo,
                article_content="<p>Hello</p>",
            )

        self.assertNotIn("max-h-96 object-cover", multi_html)
        self.assertNotIn("max-h-96 object-cover", single_html)
        self.assertIn("data-reader-gallery", multi_html)
        self.assertIn("data-gallery-prev", multi_html)
        self.assertIn("data-gallery-next", multi_html)
        self.assertIn("1 / 2", multi_html)
        self.assertIn('id="reader-toolbar"', multi_html)
        self.assertIn('id="reader-scroll-progress"', multi_html)
        self.assertIn('id="main-article"', multi_html)
        self.assertIn("reader.min.js", multi_html)
        self.assertIn("reader.min.js", single_html)
        self.assertNotIn("comments.min.js", single_html)

    async def test_read_template_guards_non_dict_author_level_info_and_copyright(self):
        cases = [
            (["bad"], ["bad-copy"]),
            ("bad-author", "bad-copy"),
            (123, 456),
            ({"mid": 39, "name": "MikuAuthor", "face": "", "level_info": ["bad-level"]}, "bad-copy"),
        ]
        for bad_author, bad_copyright in cases:
            with self.subTest(author=bad_author, copyright=bad_copyright):
                arinfo = {
                    "title": "Guarded Article Title",
                    "publish_time": 1700000000,
                    "author": bad_author,
                    "copyright": bad_copyright,
                    "stats": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
                    "covers": [],
                }
                async with miku.app.app.test_request_context("/read/cv999"):
                    html = await shared_state.render_template_with_theme(
                        "read.html",
                        cid="cv999",
                        is_opus=False,
                        arinfo=arinfo,
                        article_content="<p>Body</p>",
                    )
                self.assertIn("Guarded Article Title", html)
                if not isinstance(bad_author, dict):
                    self.assertNotIn("data-subscribe-btn", html)

    async def test_read_gallery_thumbnails_use_resized_avatar_filter_and_preserve_full_stage_urls(self):
        from miku.core.url_signing import build_signed_pic_url

        c1_raw = "https://i0.hdslb.com/bfs/article/c1.jpg"
        c2_raw = "https://i0.hdslb.com/bfs/article/c2.jpg"
        c1_signed = build_signed_pic_url(c1_raw)
        c2_signed = build_signed_pic_url(c2_raw)
        c1_thumb = build_signed_pic_url(c1_raw + "@160w_160h_1c.webp")
        c2_thumb = build_signed_pic_url(c2_raw + "@160w_160h_1c.webp")

        arinfo = {
            "title": "Gallery Resize Test",
            "publish_time": 1700000000,
            "author": {"mid": 39, "name": "MikuAuthor", "face": ""},
            "stats": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
            "covers": [c1_signed, c2_signed],
        }
        async with miku.app.app.test_request_context("/read/cv456"):
            html = await shared_state.render_template_with_theme(
                "read.html",
                cid="cv456",
                is_opus=False,
                arinfo=arinfo,
                article_content="<p>Gallery</p>",
            )

        # Main stage image uses full unresized cover URL
        self.assertIn(f'src="{c1_signed}"', html)
        # Thumbnail buttons preserve full unresized data-full-src
        self.assertIn(f'data-full-src="{c1_signed}"', html)
        self.assertIn(f'data-full-src="{c2_signed}"', html)
        # Thumbnail <img> tags use resized @160w_160h_1c.webp URLs and fetchpriority="low"
        self.assertIn(f'src="{c1_thumb}"', html)
        self.assertIn(f'src="{c2_thumb}"', html)
        self.assertIn('fetchpriority="low"', html)
        self.assertNotIn("/proxy/pic/s/" + c1_signed.split("/proxy/pic/s/", 1)[1] + "/proxy/pic/", html)

    def test_reader_js_librejs_markers_and_minified_output_exist(self):
        src = (ROOT / "static/themes/modern/js/reader.js").read_text(encoding="utf-8")
        self.assertIn("@license magnet:", src)
        self.assertIn("@license-end", src)
        self.assertTrue((ROOT / "static/themes/modern/dist/js/reader.min.js").is_file())

    def test_read_scroll_margin_prose_css_and_code_copy_failure(self):
        from node_test_helpers import DOM_MOCK_PATH, assert_node_script

        read_html = (ROOT / "templates/themes/modern/read.html").read_text(encoding="utf-8")
        self.assertIn("prose-headings:scroll-mt-36", read_html)
        self.assertIn("p-6 sm:p-8 md:p-12 pb-6", read_html)

        prose_css = (ROOT / "static/themes/modern/css/prose.css").read_text(encoding="utf-8")
        main_css = (ROOT / "static/themes/modern/css/main.css").read_text(encoding="utf-8")
        self.assertIn("scroll-mt-36", prose_css)
        self.assertNotIn(".prose", main_css)

        helpers_js = ROOT / "static/themes/modern/js/_helpers.js"
        reader_js = ROOT / "static/themes/modern/js/reader.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const article = new MockEl("article");
article.id = "main-article";
const pre = new MockEl("pre");
const code = new MockEl("code");
code.textContent = "console.log(39);";
pre.appendChild(code);
article.appendChild(pre);
body.appendChild(article);

const announcements = [];
const doc = Object.assign(new EventTarget(), {{
  body,
  readyState: "complete",
  createElement: (tag) => new MockEl(tag),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
  execCommand: () => false,
}});
const win = Object.assign(new EventTarget(), {{
  document: doc,
  localStorage: {{ getItem: () => null, setItem: () => {{}} }},
  matchMedia: () => ({{ matches: false }}),
}});
const ctx = vm.createContext({{
  console, Event, Promise, setTimeout, clearTimeout,
  document: doc, window: win,
  navigator: {{ clipboard: {{ writeText: () => Promise.reject(new Error("denied")) }} }},
  I18n: {{ t: (s) => s }},
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
win.helpers.announce = (msg, politeness) => announcements.push({{ msg, politeness }});
vm.runInContext(fs.readFileSync({str(reader_js)!r}, "utf8"), ctx);
doc.dispatchEvent(new Event("DOMContentLoaded"));

(async () => {{
  const copyBtn = article.querySelector("[data-reader-code-copy]");
  assert.ok(copyBtn, "Code block copy button must be injected");
  const labelSpan = copyBtn.querySelector("span");
  assert.strictEqual(labelSpan.textContent, "Copy");
  copyBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(labelSpan.textContent, "Copy", "Failed copy must not flip label to Copied");
  assert.ok(
    announcements.some((a) => a.msg === "Failed to copy" && a.politeness === "assertive"),
    "Failed copy must announce 'Failed to copy' assertively"
  );
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    async def test_reader_toolbar_is_not_sticky_or_fixed(self):
        from bs4 import BeautifulSoup

        arinfo = {
            "title": "Reader Toolbar Flow Test",
            "publish_time": 1700000000,
            "author": {"mid": 39, "name": "MikuAuthor", "face": ""},
            "stats": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
            "covers": [],
        }
        for path, is_opus in (("/read/cv123", False), ("/opus/123", True)):
            with self.subTest(path=path, is_opus=is_opus):
                async with miku.app.app.test_request_context(path):
                    html = await shared_state.render_template_with_theme(
                        "read.html",
                        cid="123" if is_opus else "cv123",
                        is_opus=is_opus,
                        arinfo=arinfo,
                        article_content="<p>Hello</p>",
                    )
                soup = BeautifulSoup(html, "html.parser")
                toolbar = soup.find(id="reader-toolbar")
                self.assertIsNotNone(toolbar)
                classes = set(toolbar.get("class") or [])
                self.assertNotIn("sticky", classes)
                self.assertNotIn("fixed", classes)
                self.assertFalse(any(c.startswith("top-") for c in classes))
                self.assertIsNone(toolbar.find(id="reader-scroll-progress"))

                progress = soup.find(id="reader-scroll-progress")
                self.assertIsNotNone(progress)
                track = progress.parent
                self.assertIsNotNone(track)
                self.assertEqual(track.get("id"), "reader-scroll-progress-track")
                track_classes = set(track.get("class") or [])
                self.assertTrue(
                    "fixed" in track_classes or "sticky" in track_classes,
                    f"Expected progress bar track to be fixed or sticky, got: {sorted(track_classes)}",
                )
                self.assertTrue(any(c.startswith("top-") for c in track_classes))
                self.assertIn("pointer-events-none", track_classes)

    def test_reader_line_width_dropdown_and_prose_css_layer_override(self):
        from node_test_helpers import DOM_MOCK_PATH, assert_node_script

        prose_css = (ROOT / "static/themes/modern/css/prose.css").read_text(encoding="utf-8")
        main_css = (ROOT / "static/themes/modern/css/main.css").read_text(encoding="utf-8")
        layer_order_idx = prose_css.find("@layer theme,base,components;")
        utilities_idx = prose_css.find("@layer utilities{")
        prose_rule_idx = prose_css.find(".prose{")
        self.assertGreaterEqual(layer_order_idx, 0)
        self.assertGreater(utilities_idx, layer_order_idx)
        self.assertGreater(prose_rule_idx, utilities_idx)
        for cls in (".max-w-xl{", ".max-w-2xl{", ".max-w-4xl{"):
            self.assertIn(cls, main_css)

        helpers_js = ROOT / "static/themes/modern/js/_helpers.js"
        dropdown_js = ROOT / "static/themes/modern/js/m3_dropdown.js"
        reader_js = ROOT / "static/themes/modern/js/reader.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const article = new MockEl("article");
article.id = "main-article";
article.className = "prose prose-lg max-w-2xl mx-auto";
body.appendChild(article);

const dropdown = new MockEl("div");
dropdown.id = "reader-line-width";
dropdown.setAttribute("data-m3-dropdown", "1");
dropdown.setAttribute("data-m3-option-attr", "data-value");

const trigger = new MockEl("button");
trigger.id = "reader-line-width_btn";
trigger.setAttribute("data-m3-dropdown-trigger", "");
const label = new MockEl("span");
label.id = "reader-line-width_label";
label.setAttribute("data-m3-dropdown-label", "");
label.textContent = "Comfortable";
trigger.appendChild(label);
dropdown.appendChild(trigger);

const menu = new MockEl("div");
menu.id = "reader-line-width_menu";
menu.setAttribute("data-m3-dropdown-menu", "");
menu.setAttribute("role", "listbox");
menu.classList.add("hidden");

const optionButtons = {{}};
for (const [idx, [val, text]] of [
  ["narrow", "Narrow"],
  ["comfortable", "Comfortable"],
  ["wide", "Wide"],
].entries()) {{
  const opt = new MockEl("button");
  opt.id = "reader-line-width_menu-opt-" + idx;
  opt.setAttribute("role", "option");
  opt.setAttribute("aria-selected", val === "comfortable" ? "true" : "false");
  opt.setAttribute("data-value", val);
  opt.setAttribute("data-m3-option-value", val);
  const span = new MockEl("span");
  span.setAttribute("data-m3-option-label", "");
  span.textContent = text;
  opt.appendChild(span);
  menu.appendChild(opt);
  optionButtons[val] = opt;
}}
dropdown.appendChild(menu);
body.appendChild(dropdown);

const storage = new Map();
const doc = Object.assign(new EventTarget(), {{
  body,
  documentElement: new MockEl("html"),
  readyState: "loading",
  activeElement: null,
  createElement: (tag) => new MockEl(tag),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
const win = Object.assign(new EventTarget(), {{
  document: doc,
  innerWidth: 1280,
  innerHeight: 800,
  localStorage: {{
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
  }},
  matchMedia: () => ({{ matches: false }}),
}});
const ctx = vm.createContext({{
  console, Event,
  document: doc, window: win,
  I18n: {{ t: (s) => s }},
}});
ctx.globalThis = ctx;

vm.runInContext(fs.readFileSync({str(helpers_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(dropdown_js)!r}, "utf8"), ctx);
vm.runInContext(fs.readFileSync({str(reader_js)!r}, "utf8"), ctx);
doc.readyState = "interactive";
doc.dispatchEvent(new Event("DOMContentLoaded"));

function pick(val) {{
  trigger.click();
  assert.strictEqual(menu.classList.contains("hidden"), false, "Menu must open on trigger click");
  const ev = new Event("click", {{ bubbles: true }});
  Object.defineProperty(ev, "target", {{ value: optionButtons[val] }});
  menu.dispatchEvent(ev);
  assert.strictEqual(menu.classList.contains("hidden"), true, "Menu must close after selecting " + val);
}}

assert.strictEqual(article.classList.contains("max-w-2xl"), true);
pick("narrow");
assert.strictEqual(article.classList.contains("max-w-xl"), true);
assert.strictEqual(article.classList.contains("max-w-2xl"), false);
assert.strictEqual(article.classList.contains("max-w-4xl"), false);
assert.strictEqual(label.textContent, "Narrow");
assert.strictEqual(storage.get("miku_reader_line_width"), "narrow");

pick("wide");
assert.strictEqual(article.classList.contains("max-w-4xl"), true);
assert.strictEqual(article.classList.contains("max-w-xl"), false);
assert.strictEqual(article.classList.contains("max-w-2xl"), false);
assert.strictEqual(label.textContent, "Wide");
assert.strictEqual(storage.get("miku_reader_line_width"), "wide");

pick("comfortable");
assert.strictEqual(article.classList.contains("max-w-2xl"), true);
assert.strictEqual(article.classList.contains("max-w-xl"), false);
assert.strictEqual(article.classList.contains("max-w-4xl"), false);
assert.strictEqual(label.textContent, "Comfortable");
assert.strictEqual(storage.get("miku_reader_line_width"), "comfortable");
"""
        assert_node_script(self, script)

    def test_bangumi_mobile_hero_accessible_tabs_and_scoped_continuation(self):
        from node_test_helpers import DOM_MOCK_PATH, assert_node_script

        bangumi_html = (ROOT / "templates/themes/modern/bangumi_view.html").read_text(encoding="utf-8")
        self.assertIn("aspect-[3/4]", bangumi_html)
        self.assertIn("md:w-64", bangumi_html)
        self.assertIn("data-bangumi-hero-cta", bangumi_html)
        self.assertIn("line-clamp-3 md:line-clamp-none", bangumi_html)
        self.assertIn("data-bangumi-synopsis-toggle", bangumi_html)
        self.assertIn("tabindex=\"{{ '0' if loop.first else '-1' }}\"", bangumi_html)

        bangumi_js = ROOT / "static/themes/modern/js/bangumi.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");
const page = new MockEl("div");
page.id = "bangumi-hub";

const heroCta = new MockEl("a");
heroCta.setAttribute("data-bangumi-hero-cta", "1");
heroCta.setAttribute("href", "/bangumi/play/ep101");
const heroCtaLabel = new MockEl("span");
heroCtaLabel.setAttribute("data-bangumi-hero-cta-label", "1");
heroCta.appendChild(heroCtaLabel);
const heroSummary = new MockEl("div");
heroSummary.setAttribute("data-bangumi-progress-summary", "1");
heroSummary.classList.add("hidden");
page.appendChild(heroCta);
page.appendChild(heroSummary);

const tab0 = new MockEl("button");
tab0.setAttribute("data-section-tab", "0");
tab0.setAttribute("aria-selected", "true");
tab0.tabIndex = 0;
tab0.focus = () => {{ doc.activeElement = tab0; }};
const tab1 = new MockEl("button");
tab1.setAttribute("data-section-tab", "1");
tab1.setAttribute("aria-selected", "false");
tab1.tabIndex = -1;
tab1.focus = () => {{ doc.activeElement = tab1; }};
page.appendChild(tab0);
page.appendChild(tab1);

const panel0 = new MockEl("div");
panel0.setAttribute("data-section-panel", "0");
const ep1 = new MockEl("div");
ep1.setAttribute("data-ep-card", "1");
ep1.dataset.epId = "101";
ep1.dataset.bvid = "BV1ep1";
ep1.dataset.epTitle = "1";
ep1.dataset.epIsMain = "1";
const ep2 = new MockEl("div");
ep2.setAttribute("data-ep-card", "1");
ep2.dataset.epId = "102";
ep2.dataset.bvid = "BV1ep2";
ep2.dataset.epTitle = "2";
ep2.dataset.epIsMain = "1";
panel0.appendChild(ep1);
panel0.appendChild(ep2);

const panel1 = new MockEl("div");
panel1.setAttribute("data-section-panel", "1");
panel1.classList.add("hidden");
const pv1 = new MockEl("div");
pv1.setAttribute("data-ep-card", "1");
pv1.dataset.epId = "201";
pv1.dataset.bvid = "BV1pv1";
pv1.dataset.epTitle = "PV1";
pv1.dataset.epIsMain = "0";
panel1.appendChild(pv1);

page.appendChild(panel0);
page.appendChild(panel1);
body.appendChild(page);

const doc = Object.assign(new EventTarget(), {{
  body,
  activeElement: tab0,
  readyState: "complete",
  createElement: (tag) => new MockEl(tag),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});
const win = Object.assign(new EventTarget(), {{
  document: doc,
  location: {{ href: "http://localhost/bangumi/view/1" }},
  I18n: {{
    t: (s, vars) => {{
      let out = String(s);
      if (vars) Object.keys(vars).forEach((k) => {{ out = out.split("%(" + k + ")s").join(String(vars[k])); }});
      return out;
    }},
  }},
  MikuWatchHistory: {{
    isEnabled: () => true,
    getEntriesByVids: async () =>
      new Map([
        ["BV1ep1", {{ vid: "BV1ep1", completed: true, progress: 100, watchedAt: 1000 }}],
        ["BV1ep2", {{ vid: "BV1ep2", completed: true, progress: 100, watchedAt: 2000 }}],
        ["BV1pv1", {{ vid: "BV1pv1", completed: false, progress: 20, watchedAt: 3000 }}],
      ]),
  }},
}});
const ctx = vm.createContext({{
  console, Event, Promise, setTimeout, clearTimeout,
  document: doc, window: win, I18n: win.I18n,
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(bangumi_js)!r}, "utf8"), ctx);
doc.dispatchEvent(new Event("DOMContentLoaded"));

(async () => {{
  await new Promise((r) => setTimeout(r, 20));
  // 1. Completing all main episodes sets hero CTA to Rewatch Ep 1 (does not advance to PV1)
  assert.strictEqual(heroCta.getAttribute("href"), "/bangumi/play/ep101", "Hero CTA should point to Ep 1 for rewatch");
  assert.strictEqual(heroCtaLabel.textContent, "Rewatch Ep 1");

  // 2. ArrowRight on tab0 switches to tab1 with roving tabIndex and focus
  const rightEvt = new Event("keydown", {{ cancelable: true }});
  rightEvt.key = "ArrowRight";
  tab0.dispatchEvent(rightEvt);
  assert.strictEqual(tab1.getAttribute("aria-selected"), "true");
  assert.strictEqual(tab1.tabIndex, 0);
  assert.strictEqual(tab0.tabIndex, -1);
  assert.strictEqual(doc.activeElement, tab1);
  assert.strictEqual(panel1.classList.contains("hidden"), false);
  assert.strictEqual(panel0.classList.contains("hidden"), true);

  // Home returns to tab0
  const homeEvt = new Event("keydown", {{ cancelable: true }});
  homeEvt.key = "Home";
  tab1.dispatchEvent(homeEvt);
  assert.strictEqual(tab0.getAttribute("aria-selected"), "true");
  assert.strictEqual(doc.activeElement, tab0);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_bangumi_hub_sort_cache_pill_reuse_debounced_search_and_hydration(self):
        from node_test_helpers import DOM_MOCK_PATH, assert_node_script

        bangumi_js = ROOT / "static/themes/modern/js/bangumi.js"
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});
if (!MockEl.prototype.append) {{
  MockEl.prototype.append = function (...nodes) {{
    for (const n of nodes) this.appendChild(n);
  }};
}}

const body = new MockEl("body");
const hub = new MockEl("div");
hub.id = "bangumi-hub";

const searchInput = new MockEl("input");
searchInput.id = "bangumi-ep-search";
const sortDropdown = new MockEl("div");
sortDropdown.id = "bangumi-ep-sort";
const rangeContainer = new MockEl("div");
rangeContainer.setAttribute("data-bangumi-range-pills", "1");
rangeContainer.classList.add("hidden");
const emptyState = new MockEl("div");
emptyState.id = "bangumi-ep-empty";
emptyState.classList.add("hidden");
const summaryEl = new MockEl("div");
summaryEl.setAttribute("data-bangumi-progress-summary", "1");
summaryEl.classList.add("hidden");

let tabPaintCount = 0;
const tab0 = new MockEl("button");
tab0.setAttribute("data-section-tab", "main");
const origSetAttr0 = tab0.setAttribute.bind(tab0);
tab0.setAttribute = (k, v) => {{
  if (k === "aria-selected") tabPaintCount += 1;
  return origSetAttr0(k, v);
}};
const tab1 = new MockEl("button");
tab1.setAttribute("data-section-tab", "extra");

const panel0 = new MockEl("div");
panel0.setAttribute("data-section-panel", "main");
const grid0 = new MockEl("div");
grid0.setAttribute("data-section-grid", "1");
let grid0Appends = 0;
let inGrid0Append = false;
const origGrid0Append = grid0.appendChild.bind(grid0);
grid0.appendChild = (node) => {{
  if (!inGrid0Append) {{
    grid0Appends += 1;
    inGrid0Append = true;
    try {{
      return origGrid0Append(node);
    }} finally {{
      inGrid0Append = false;
    }}
  }}
  return origGrid0Append(node);
}};

for (let i = 1; i <= 65; i++) {{
  const card = new MockEl("div");
  card.setAttribute("data-ep-card", "1");
  card.dataset.epIndex = String(i);
  card.dataset.epSearchText = "episode " + i + (i === 60 ? " finale" : "");
  card.dataset.epId = String(1000 + i);
  card.dataset.bvid = "BV1m" + i;
  card.dataset.epTitle = String(i);
  card.dataset.epIsMain = "1";
  const meta = new MockEl("div");
  meta.setAttribute("data-ep-meta", "1");
  card.appendChild(meta);
  origGrid0Append(card);
}}
panel0.appendChild(grid0);

const panel1 = new MockEl("div");
panel1.setAttribute("data-section-panel", "extra");
panel1.classList.add("hidden");
const grid1 = new MockEl("div");
grid1.setAttribute("data-section-grid", "1");
const pvCard = new MockEl("div");
pvCard.setAttribute("data-ep-card", "1");
pvCard.dataset.epIndex = "1";
pvCard.dataset.epSearchText = "pv trailer";
pvCard.dataset.epId = "9001";
pvCard.dataset.bvid = "BV1pv";
pvCard.dataset.epTitle = "PV";
pvCard.dataset.epIsMain = "0";
grid1.appendChild(pvCard);
panel1.appendChild(grid1);

let rangeReplaceCalls = 0;
rangeContainer.replaceChildren = (...args) => {{
  rangeReplaceCalls += 1;
  rangeContainer.children.length = 0;
  for (const n of args) rangeContainer.appendChild(n);
}};

[searchInput, sortDropdown, rangeContainer, emptyState, summaryEl, tab0, tab1, panel0, panel1].forEach((el) => hub.appendChild(el));
body.appendChild(hub);

const doc = Object.assign(new EventTarget(), {{
  body,
  readyState: "complete",
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

const timers = new Map();
let nextTimerId = 1;
let sortOnChange = null;

const win = Object.assign(new EventTarget(), {{
  document: doc,
  location: {{ href: "http://localhost/bangumi/view/1" }},
  helpers: {{
    initM3Dropdown: (opts) => {{ sortOnChange = opts.onChange; }},
  }},
  I18n: {{
    t: (s, vars) => {{
      let out = String(s);
      if (vars) Object.keys(vars).forEach((k) => {{ out = out.split("%(" + k + ")s").join(String(vars[k])); }});
      return out;
    }},
  }},
  MikuWatchHistory: {{
    isEnabled: () => true,
    getEntriesByVids: async () =>
      new Map([
        ["BV1m1", {{ vid: "BV1m1", completed: true, progress: 100, watchedAt: 1000 }}],
        ["BV1m2", {{ vid: "BV1m2", completed: true, progress: 100, watchedAt: 2000 }}],
        ["BV1pv", {{ vid: "BV1pv", completed: true, progress: 100, watchedAt: 3000 }}],
      ]),
  }},
}});

const ctx = vm.createContext({{
  console, Event, Promise, Map,
  setTimeout: (fn, ms) => {{
    const id = nextTimerId++;
    timers.set(id, {{ fn, ms }});
    return id;
  }},
  clearTimeout: (id) => {{
    timers.delete(id);
  }},
  document: doc,
  window: win,
  I18n: win.I18n,
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(bangumi_js)!r}, "utf8"), ctx);
doc.dispatchEvent(new Event("DOMContentLoaded"));

(async () => {{
  await Promise.resolve();
  await Promise.resolve();

  // 1. Initial ascending panel skipped DOM reorder; tabs painted once; 2 range pills created
  assert.strictEqual(grid0Appends, 0, "Already-ascending grid must not reorder on initial applyView");
  assert.strictEqual(tabPaintCount, 1, "paintTabs must run once on initial applyView");
  assert.strictEqual(rangeReplaceCalls, 1, "Range pills built once for 65 items");
  const initialPills = rangeContainer.querySelectorAll("button[data-ep-range]");
  assert.strictEqual(initialPills.length, 2);
  assert.strictEqual(initialPills[0].getAttribute("aria-pressed"), "true");

  // 2. Clicking range pill 1 reuses existing pill buttons without replaceChildren() and does not repaint tabs or re-sort
  initialPills[1].dispatchEvent(new Event("click"));
  assert.strictEqual(rangeReplaceCalls, 1, "Range pill click with same totalCount must reuse pill buttons");
  assert.strictEqual(tabPaintCount, 1, "paintTabs must be skipped when activeSectionId is unchanged");
  assert.strictEqual(grid0Appends, 0, "Grid must not reorder when sort is unchanged");
  assert.strictEqual(initialPills[1].getAttribute("aria-pressed"), "true");
  assert.strictEqual(initialPills[0].getAttribute("aria-pressed"), "false");

  // 3. Sorting desc reorders via single DocumentFragment appendChild and updates reused pill labels
  sortOnChange("desc");
  assert.strictEqual(grid0Appends, 1, "Descending sort must batch-reorder via a single DocumentFragment appendChild");
  assert.strictEqual(grid0.children[0].dataset.epIndex, "65");
  const descPills = rangeContainer.querySelectorAll("button[data-ep-range]");
  assert.strictEqual(descPills.length, 2);
  assert.strictEqual(descPills[0].textContent, "65–16", "Descending pill 0 should show 65–16");
  assert.strictEqual(descPills[1].textContent, "15–1", "Descending pill 1 should show 15–1");
  assert.strictEqual(rangeReplaceCalls, 1, "Reused range pills should update text in place without replaceChildren");

  // 4. Search input is debounced by 100ms
  searchInput.value = "finale";
  searchInput.dispatchEvent(new Event("input"));
  assert.strictEqual(timers.size, 1, "Non-empty search must be debounced");
  assert.strictEqual([...timers.values()][0].ms, 100);
  // Flush debounce timer -> only episode 60 visible, pills hidden
  for (const [id, t] of [...timers.entries()]) {{
    timers.delete(id);
    t.fn();
  }}
  const visibleAfterSearch = grid0.children.filter((c) => !c.classList.contains("hidden"));
  assert.strictEqual(visibleAfterSearch.length, 1);
  assert.strictEqual(visibleAfterSearch[0].dataset.epIndex, "60");
  assert.strictEqual(rangeContainer.classList.contains("hidden"), true);
  const replaceCountAfterHide = rangeReplaceCalls;

  // Empty search flushes immediately without waiting for timer
  searchInput.value = "";
  searchInput.dispatchEvent(new Event("input"));
  assert.strictEqual(timers.size, 0, "Empty search must flush immediately");
  assert.strictEqual(rangeContainer.classList.contains("hidden"), false);

  // 5. Switching to extra tab cancels pending search timer and flushes immediately; already-hidden pills skip replaceChildren
  searchInput.value = "trailer";
  searchInput.dispatchEvent(new Event("input"));
  assert.strictEqual(timers.size, 1);
  tab1.dispatchEvent(new Event("click"));
  assert.strictEqual(timers.size, 0, "Tab switch must cancel and flush pending search timer");
  assert.strictEqual(tabPaintCount, 2, "Tab switch must repaint tabs");
  assert.strictEqual(pvCard.classList.contains("hidden"), false);
  const replaceCountBeforeRepeatHide = rangeReplaceCalls;
  // Re-triggering applyView while pills are already hidden must not call replaceChildren again
  sortOnChange("asc");
  assert.strictEqual(rangeReplaceCalls, replaceCountBeforeRepeatHide, "Already-hidden range container must skip replaceChildren");

  // 6. Hydration counts only main episodes in summary (2 / 65 watched, excluding PV)
  await win.MikuBangumi.hydrateWatchProgress();
  assert.strictEqual(summaryEl.textContent, "2 / 65 watched");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_batch4_comment_overflow_guards_and_bangumi_ux(self):
        from node_test_helpers import DOM_MOCK_PATH, assert_node_script

        comment_card = (ROOT / "templates" / "themes" / "modern" / "components" / "comment_card.html").read_text(
            encoding="utf-8"
        )
        sub_comments = (ROOT / "templates" / "themes" / "modern" / "components" / "sub_comments.html").read_text(
            encoding="utf-8"
        )
        comment_pics = (ROOT / "templates" / "themes" / "modern" / "components" / "comment_pictures.html").read_text(
            encoding="utf-8"
        )
        bangumi_view = (ROOT / "templates" / "themes" / "modern" / "bangumi_view.html").read_text(encoding="utf-8")

        self.assertIn('<div class="min-w-0 grow {{ body_space_class }}">', comment_card)
        self.assertGreaterEqual(comment_card.count("max-w-full wrap-break-word"), 2)
        self.assertIn("sub-comments-page min-w-0", sub_comments)
        self.assertIn("inline-block max-w-full", comment_pics)

        self.assertIn("<a href=\"/bangumi/play/ep{{ ep['ep_id'] }}\"", bangumi_view)
        anchor_start = bangumi_view.index("<a href=\"/bangumi/play/ep{{ ep['ep_id'] }}\"")
        anchor_end = bangumi_view.index("</a>", anchor_start)
        anchor_block = bangumi_view[anchor_start:anchor_end]
        self.assertIn("data-ep-meta", anchor_block)
        self.assertNotIn("data-ep-drawer-toggle", anchor_block)
        self.assertIn("data-ep-drawer-toggle", bangumi_view[anchor_end:])

        bangumi_js = ROOT / "static" / "themes" / "modern" / "js" / "bangumi.js"
        script = f"""
const fs = require("fs");
const assert = require("assert");
const vm = require("vm");
const {{ MockEl, createMockFragment }} = require({str(DOM_MOCK_PATH)!r});

const body = new MockEl("body");

// Synopsis toggle auto-hide + resize recheck
const synText = new MockEl("p");
synText.setAttribute("data-bangumi-synopsis-text", "");
synText.classList.add("line-clamp-4");
synText.scrollHeight = 80;
synText.clientHeight = 80;
const synToggle = new MockEl("button");
synToggle.setAttribute("data-bangumi-synopsis-toggle", "");
synToggle.setAttribute("aria-expanded", "false");
const synLabel = new MockEl("span");
synLabel.setAttribute("data-bangumi-synopsis-label", "");
synToggle.appendChild(synLabel);
body.appendChild(synText);
body.appendChild(synToggle);

// Single-number trailing slice test (51 episodes -> desc pills: "51–2" and "1")
const hub = new MockEl("div");
hub.id = "bangumi-hub";
hub.dataset.seasonId = "99";
const sortDropdown = new MockEl("div");
sortDropdown.id = "bangumi-ep-sort";
const rangeContainer = new MockEl("div");
rangeContainer.setAttribute("data-bangumi-range-pills", "1");
rangeContainer.replaceChildren = (...args) => {{
  rangeContainer.children.length = 0;
  for (const n of args) rangeContainer.appendChild(n);
}};
const tab0 = new MockEl("button");
tab0.setAttribute("data-section-tab", "main");
tab0.setAttribute("aria-selected", "true");
const panel = new MockEl("div");
panel.setAttribute("data-section-panel", "main");
const grid = new MockEl("div");
grid.setAttribute("data-section-grid", "1");
for (let i = 1; i <= 51; i++) {{
  const card = new MockEl("div");
  card.setAttribute("data-ep-card", "1");
  card.dataset.epIndex = String(i);
  card.dataset.epSearchText = "ep " + i;
  card.dataset.epId = String(i);
  card.dataset.epIsMain = "1";
  grid.appendChild(card);
}}
panel.appendChild(grid);
hub.appendChild(sortDropdown);
hub.appendChild(rangeContainer);
hub.appendChild(tab0);
hub.appendChild(panel);
body.appendChild(hub);

const doc = Object.assign(new EventTarget(), {{
  body,
  readyState: "complete",
  createElement: (tag) => new MockEl(tag),
  createDocumentFragment: () => createMockFragment(),
  getElementById: (id) => body.querySelector("#" + id),
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
}});

let sortOnChange = null;
const win = Object.assign(new EventTarget(), {{
  document: doc,
  location: {{ href: "http://localhost/bangumi/view/99" }},
  helpers: {{ initM3Dropdown: (opts) => {{ sortOnChange = opts.onChange; }} }},
  I18n: {{ t: (s) => s }},
}});

const ctx = vm.createContext({{
  console, Event, Promise, Map, setTimeout, clearTimeout,
  document: doc, window: win, I18n: win.I18n,
}});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync({str(bangumi_js)!r}, "utf8"), ctx);
doc.dispatchEvent(new Event("DOMContentLoaded"));

// 1. Short synopsis hides toggle button; resizing into overflow reveals it
assert.strictEqual(synToggle.classList.contains("hidden"), true, "Short synopsis should hide toggle");
synText.scrollHeight = 160;
win.dispatchEvent(new Event("resize"));
assert.strictEqual(synToggle.classList.contains("hidden"), false, "Overflowing synopsis after resize should reveal toggle");
synToggle.dispatchEvent(new Event("click"));
assert.strictEqual(synToggle.getAttribute("aria-expanded"), "true");
synText.scrollHeight = 80;
win.dispatchEvent(new Event("resize"));
assert.strictEqual(synToggle.classList.contains("hidden"), false, "Expanded synopsis toggle must remain visible");

// 2. 51 episodes ascending -> "1–50", "51"; descending -> "51–2", "1"
let pills = rangeContainer.querySelectorAll("button[data-ep-range]");
assert.strictEqual(pills.length, 2);
assert.strictEqual(pills[0].textContent, "1–50");
assert.strictEqual(pills[1].textContent, "51");
sortOnChange("desc");
pills = rangeContainer.querySelectorAll("button[data-ep-range]");
assert.strictEqual(pills[0].textContent, "51–2");
assert.strictEqual(pills[1].textContent, "1");
"""
        assert_node_script(self, script)
