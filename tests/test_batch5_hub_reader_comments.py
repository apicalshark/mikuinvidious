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

    def test_reader_js_librejs_markers_and_minified_output_exist(self):
        src = (ROOT / "static/themes/modern/js/reader.js").read_text(encoding="utf-8")
        self.assertIn("@license magnet:", src)
        self.assertIn("@license-end", src)
        self.assertTrue((ROOT / "static/themes/modern/dist/js/reader.min.js").is_file())
