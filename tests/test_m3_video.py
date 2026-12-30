# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import miku.media.res as media_res
import miku.state as shared_state
import miku.views.bangumi as views_bangumi
import miku.views.video as views_video
import pydantic_core
from fake_api import FakeApi
from fake_video import FakeVideo
from node_test_helpers import DOM_MOCK_PATH, run_node_script
from template_test_helpers import create_template_env

ROOT = Path(__file__).resolve().parent.parent
VIDEO_HTML = ROOT / "templates" / "themes" / "modern" / "video.html"
META_PART_HTML = ROOT / "templates" / "themes" / "modern" / "components" / "meta_part.html"
PLAYER_CSS = ROOT / "static" / "themes" / "modern" / "css" / "player-input.css"
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
PLAYER_UI_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui.js"
COMMENTS_JS = ROOT / "static" / "themes" / "modern" / "js" / "comments.js"


class TestM3Video(unittest.TestCase):
    def setUp(self):
        self.env = create_template_env()

    def test_video_template_syntax_and_structure(self):
        html = VIDEO_HTML.read_text(encoding="utf-8")
        # Invariant: YouTube 2-column layout preserved
        self.assertIn("lg:col-span-3", html)
        self.assertIn("lg:col-span-1", html)
        # Template compiles cleanly
        template = self.env.get_template("themes/modern/video.html")
        self.assertIsNotNone(template)

    def test_video_template_uses_m3_surface_container(self):
        html = VIDEO_HTML.read_text(encoding="utf-8")
        self.assertIn("bg-surface-container-low", html)
        self.assertNotIn("bg-surface dark:bg-background", html)
        self.assertRegex(
            html,
            r'id="video-stage"[^>]*>\s*<div class="-mx-4 md:mx-0 bg-surface-container-low text-on-surface md:rounded-3xl rounded-none',
        )
        self.assertRegex(
            html,
            r'<!-- Video Metadata Card -->\s*<div class="bg-surface-container-low text-on-surface rounded-3xl overflow-hidden shadow-xs">',
        )
        self.assertRegex(
            html,
            r'data-live-chat-home\s+class="bg-surface-container-low\b[^"]*\bsticky\b[^"]*\btop-20\b',
        )
        self.assertNotRegex(
            html,
            r'data-live-chat-home\s+class="[^"]*\btop-6\b',
        )
        self.assertRegex(
            html,
            r'data-playlist-home\s+class="bg-surface-container-low\b',
        )

    def test_meta_part_matches_m3_comments_card_surface(self):
        html = META_PART_HTML.read_text(encoding="utf-8")
        self.assertIn("bg-surface-container-low text-on-surface rounded-3xl p-5 md:p-6 shadow-xs mb-6", html)
        self.assertNotIn("dark:bg-background", html)
        self.assertNotIn("rounded-2xl", html)

    def test_video_template_proxies_og_and_twitter_image_meta_tags(self):
        self.env.filters["pic"] = lambda s: f"/proxy/pic/signed/{s.removeprefix('https://')}"
        template = self.env.get_template("themes/modern/video.html")
        rendered = template.render(
            vinfo={
                "bvid": "BV1test",
                "title": "Test Video Title",
                "pic": "https://i0.hdslb.com/bfs/archive/cover.jpg",
                "desc": "Test Description",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Animation",
                "stat": {"view": 1, "like": 1, "coin": 1, "favorite": 1, "share": 1, "danmaku": 1},
                "owner": {"mid": 1, "name": "Creator", "face": "https://i0.hdslb.com/face.jpg"},
            },
            vset=[{"page": 1, "part": "P1", "cid": 1}],
            idx=0,
            vid="BV1test",
            is_live=False,
            vcomments={"page": {"count": 0}, "replies": []},
            vrelated=[],
            keywords="",
            site_url="https://miku.example",
            asset_version="1",
            csp_nonce="test-nonce",
            locale="en",
            i18n_catalog={},
        )
        expected = "/proxy/pic/signed/i0.hdslb.com/bfs/archive/cover.jpg"
        self.assertIn(f'<meta property="og:image" content="{expected}" />', rendered)
        self.assertIn(f'<meta name="twitter:image" content="{expected}" />', rendered)
        self.assertNotIn('content="https://i0.hdslb.com/bfs/archive/cover.jpg"', rendered)

    def test_video_template_guards_missing_stat_with_real_intsep_filter(self):
        from jinja2 import Undefined
        from miku.ui.filters import _jinja2_filter_intsep

        self.assertEqual(_jinja2_filter_intsep(None), "0")
        self.assertEqual(_jinja2_filter_intsep(Undefined(name="missing")), "0")
        self.assertEqual(_jinja2_filter_intsep("not-a-number"), "0")
        self.assertEqual(_jinja2_filter_intsep(float("inf")), "0")
        self.assertEqual(_jinja2_filter_intsep(float("-inf")), "0")
        self.assertEqual(_jinja2_filter_intsep(12345), "12,345")

        self.env.filters["intsep"] = _jinja2_filter_intsep
        template = self.env.get_template("themes/modern/video.html")

        for bad_stat in (None, "not-a-dict", {}, {"view": None}):
            with self.subTest(bad_stat=bad_stat):
                vinfo = {
                    "bvid": "BV1test",
                    "title": "Test Video Title",
                    "pic": "https://i0.hdslb.com/bfs/archive/cover.jpg",
                    "desc": "Test Description",
                    "pubdate": 1600000000,
                    "tid": 1,
                    "tname": "Animation",
                    "owner": {"mid": 1, "name": "Creator", "face": "https://i0.hdslb.com/face.jpg"},
                }
                if bad_stat is not None:
                    vinfo["stat"] = bad_stat
                rendered = template.render(
                    vinfo=vinfo,
                    vset=[{"page": 1, "part": "P1", "cid": 1}],
                    idx=0,
                    vid="BV1test",
                    is_live=False,
                    vcomments={"page": {"count": 0}, "replies": []},
                    vrelated=[
                        {
                            "bvid": "BV1rel1",
                            "title": "Related No Stat",
                            "pic": "https://i0.hdslb.com/rel.jpg",
                            "duration": 60,
                            "owner": {"name": "RelAuthor"},
                        },
                        {
                            "bvid": "BV1rel2",
                            "title": "Related Null Stat",
                            "pic": "https://i0.hdslb.com/rel2.jpg",
                            "duration": 60,
                            "owner": {"name": "RelAuthor2"},
                            "stat": None,
                        },
                    ],
                    keywords="",
                    site_url="https://miku.example",
                    asset_version="1",
                    csp_nonce="test-nonce",
                    locale="en",
                    i18n_catalog={},
                )
                self.assertIn("0 views", rendered)
                self.assertIn("Related No Stat", rendered)
                self.assertIn("Related Null Stat", rendered)

    def test_video_template_guards_non_dict_owner_owner_info_and_level_info(self):
        template = self.env.get_template("themes/modern/video.html")
        cases = [
            (["bad"], None),
            ("bad-owner", "bad-owner-info"),
            (123, {"level_info": ["bad-level"]}),
            ({"mid": 42, "name": "Creator", "face": ""}, {"level_info": "bad-level"}),
            ({"mid": 42, "name": "Creator", "face": ""}, 999),
        ]
        for bad_owner, bad_owner_info in cases:
            with self.subTest(owner=bad_owner, owner_info=bad_owner_info):
                vinfo = {
                    "bvid": "BV1test",
                    "title": "Guarded Video Title",
                    "pic": "https://i0.hdslb.com/bfs/archive/cover.jpg",
                    "desc": "Test Description",
                    "pubdate": 1600000000,
                    "tid": 1,
                    "tname": "Animation",
                    "owner": bad_owner,
                    "stat": {"view": 10, "like": 1},
                }
                rendered = template.render(
                    vinfo=vinfo,
                    owner_info=bad_owner_info,
                    vset=[{"page": 1, "part": "P1", "cid": 1}],
                    idx=0,
                    vid="BV1test",
                    is_live=False,
                    vcomments={"page": {"count": 0}, "replies": []},
                    vrelated=[],
                    keywords="",
                    site_url="https://miku.example",
                    asset_version="1",
                    csp_nonce="test-nonce",
                    locale="en",
                    i18n_catalog={},
                )
                self.assertIn("Guarded Video Title", rendered)
                if not isinstance(bad_owner, dict):
                    self.assertNotIn("data-subscribe-btn", rendered)
                    self.assertNotIn("subscriptions.min.js", rendered)

    def test_video_template_renders_with_mock_context(self):
        template = self.env.get_template("themes/modern/video.html")
        context = {
            "vinfo": {
                "bvid": "BV1test",
                "title": "Test Video Title",
                "pic": "http://example.com/pic.jpg",
                "desc": "Test Description",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Animation",
                "stat": {
                    "view": 10000,
                    "like": 500,
                    "coin": 200,
                    "favorite": 100,
                    "share": 50,
                    "danmaku": 30,
                },
                "owner": {
                    "mid": 123456,
                    "name": "Test Creator",
                    "face": "http://example.com/face.jpg",
                },
            },
            "vset": [{"page": 1, "part": "P1", "cid": 123}],
            "idx": 0,
            "bvid": "BV1test",
            "is_live": False,
            "vtags": [{"tag_name": "Tag1"}],
            "related": [],
            "audio_only": False,
            "dash": None,
            "user": None,
            "asset_version": "1",
            "active_tab": "video",
            "i18n_catalog": {},
            "csp_nonce": "test-nonce",
            "locale": "en",
            "vcomments": {"page": {"count": 10}, "replies": []},
            "opencc_enabled": False,
            "vfavored": False,
        }
        rendered = template.render(**context)
        self.assertIn("Test Video Title", rendered)
        self.assertIn("Test Creator", rendered)
        self.assertIn('title="Likes"', rendered)

        player_tpl = self.env.get_template("themes/modern/components/player_part.html")
        rendered_signed = player_tpl.render(
            vid="BV1test",
            vinfo=context["vinfo"],
            idx=2,
            supported_src=[],
            is_live=False,
            is_dash=True,
            dash_url="/video/dash/s/test/BV1test/2/manifest.mpd",
            subtitles=[{"lan": "zh-CN", "srclang": "zh-CN", "label": "Chinese", "auto_generated": False}],
            paywall=False,
        )
        self.assertIn('data-danmaku-url="/res/danmaku/s/test/BV1test:2"', rendered_signed)
        self.assertIn('src="/res/subtitle/s/test/BV1test:2:zh-CN"', rendered_signed)
        self.assertIn('id="captions-btn"', rendered_signed)
        self.assertIn('id="captions-menu"', rendered_signed)
        self.assertNotIn("data-captions-select", rendered_signed)

    def test_video_template_renders_audio_mode_and_progressive_audio(self):
        template = self.env.get_template("themes/modern/video.html")
        base_ctx = {
            "vid": "BV1test",
            "vinfo": {
                "bvid": "BV1test",
                "title": "Audio Test",
                "pic": "http://example.com/pic.jpg",
                "desc": "Desc",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Music",
                "stat": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
                "owner": {"mid": 123, "name": "Creator", "face": "http://example.com/f.jpg"},
            },
            "vset": [{"page": 1, "part": "P1"}],
            "idx": 0,
            "is_live": False,
            "is_audio": True,
            "is_progressive_audio": False,
            "vtags": [],
            "vrelated": [
                {
                    "bvid": "BV1rel",
                    "title": "Rel",
                    "pic": "http://example.com/r.jpg",
                    "duration": 10,
                    "owner": {"name": "O"},
                    "stat": {"view": 1},
                }
            ],
            "supported_src": [],
            "ato": False,
            "site_allow_download": True,
            "csrf_token": "tok",
            "asset_version": "1",
            "i18n_catalog": {},
            "locale": "en",
            "csp_nonce": "nonce",
            "vcomments": {"page": {"count": 0}, "replies": []},
        }
        rendered_audio = template.render(**base_ctx)
        self.assertIn("window.is_audio = true;", rendered_audio)
        self.assertIn('window.danmaku_url = "";', rendered_audio)
        self.assertIn('window.asset_version = "1";', rendered_audio)
        self.assertNotIn("dash.min.js", rendered_audio)
        self.assertNotIn("hls.min.js", rendered_audio)
        self.assertNotIn("danmaku.min.js", rendered_audio)
        self.assertNotIn('src="/static/themes/modern/dist/js/download.min.js', rendered_audio)
        self.assertIn('data-download-script="/static/themes/modern/dist/js/download.min.js?v=1"', rendered_audio)
        self.assertIn("comments.min.js", rendered_audio)
        self.assertIn("share.min.js", rendered_audio)
        self.assertIn('href="/video/BV1test?listen=0"', rendered_audio)
        self.assertIn('href="/video/BV1rel?listen=1"', rendered_audio)

        vod_ctx = dict(base_ctx, is_audio=False, idx=2)
        rendered_vod = template.render(**vod_ctx)
        self.assertIn('window.danmaku_url = "/res/danmaku/s/test/BV1test:2";', rendered_vod)
        self.assertNotIn("dash.min.js", rendered_vod)
        self.assertNotIn("hls.min.js", rendered_vod)
        self.assertNotIn('src="/static/themes/modern/dist/js/download.min.js', rendered_vod)
        self.assertIn('data-download-script="/static/themes/modern/dist/js/download.min.js?v=1"', rendered_vod)
        self.assertIn("comments.min.js", rendered_vod)

        no_dl_ctx = dict(vod_ctx, site_allow_download=False)
        rendered_no_dl = template.render(**no_dl_ctx)
        self.assertNotIn("download.min.js", rendered_no_dl)

        live_ctx = dict(base_ctx, is_audio=False, is_live=True, live_format="hls")
        rendered_live = template.render(**live_ctx)
        self.assertIn('window.danmaku_url = "";', rendered_live)
        self.assertNotIn("hls.min.js", rendered_live)
        self.assertNotIn("dash.min.js", rendered_live)
        self.assertNotIn("mpegts.js", rendered_live)
        self.assertNotIn("download.min.js", rendered_live)
        self.assertNotIn("comments.min.js", rendered_live)
        self.assertIn("share.min.js", rendered_live)

        live_flv_ctx = dict(base_ctx, is_audio=False, is_live=True, live_format="flv")
        rendered_live_flv = template.render(**live_flv_ctx)
        self.assertNotIn("mpegts.js", rendered_live_flv)
        self.assertNotIn("hls.min.js", rendered_live_flv)
        self.assertNotIn("download.min.js", rendered_live_flv)
        self.assertNotIn("comments.min.js", rendered_live_flv)

        prog_ctx = dict(base_ctx)
        prog_ctx.update(
            {
                "vid": "au999",
                "is_progressive_audio": True,
                "comment_type": 14,
                "direct_download_url": "/proxy/video/au999_0_0?dl=1",
            }
        )
        prog_ctx["vinfo"] = dict(base_ctx["vinfo"], bvid="au999")
        rendered_prog = template.render(**prog_ctx)
        self.assertIn("window.is_progressive_audio = true;", rendered_prog)
        self.assertIn('window.danmaku_url = "";', rendered_prog)
        self.assertIn('data-direct-url="/proxy/video/au999_0_0?dl=1"', rendered_prog)
        self.assertIn('data-comment-type="14"', rendered_prog)
        self.assertNotIn("dash.min.js", rendered_prog)
        self.assertNotIn('src="/static/themes/modern/dist/js/download.min.js', rendered_prog)
        self.assertIn('data-download-script="/static/themes/modern/dist/js/download.min.js?v=1"', rendered_prog)
        self.assertIn("comments.min.js", rendered_prog)
        self.assertNotIn('id="avswitch"', rendered_prog)

        player_tpl = self.env.get_template("themes/modern/components/player_part.html")
        rendered_player = player_tpl.render(
            vid="BV1test",
            vinfo=base_ctx["vinfo"],
            idx=0,
            supported_src=[],
            is_live=False,
            is_dash=True,
            dash_url="/video/dash/s/test/BV1test/0/manifest.mpd?audio_only=1",
            subtitles=[],
            paywall=False,
            is_audio=True,
            download_options={
                "videos": [],
                "audios": [{"id": 30280, "codecid": 0, "bandwidth": 192000}],
                "progressive": [],
            },
        )
        self.assertIn("bg-transparent!", rendered_player)
        self.assertIn("window.download_options =", rendered_player)
        self.assertNotIn("data-danmaku-url", rendered_player)
        self.assertNotIn("danmaku-toggle", rendered_player)
        self.assertNotIn("data-fullscreen-btn", rendered_player)
        self.assertIn("miku-audio-card", rendered_player)
        self.assertIn("data-repeat-btn", rendered_player)
        self.assertNotIn("aspect-video", rendered_player)

    def test_compact_listen_mode_card_media_meta_and_repeat_toggle(self):
        from miku.media.transformers import extract_ugc_season

        season = extract_ugc_season(
            {
                "bvid": "BV1mid000002",
                "ugc_season": {
                    "title": "Acoustic Sessions",
                    "sections": [
                        {
                            "title": "Main",
                            "episodes": [
                                {"bvid": "BV1prev00001", "title": "Ep 1"},
                                {"bvid": "BV1mid000002", "title": "Ep 2"},
                                {"bvid": "BV1next00003", "title": "Ep 3"},
                            ],
                        }
                    ],
                },
            }
        )
        self.assertEqual(season["prev_bvid"], "BV1prev00001")
        self.assertEqual(season["next_bvid"], "BV1next00003")

        template = self.env.get_template("themes/modern/video.html")
        ctx = {
            "vid": "BV1listen",
            "vinfo": {
                "bvid": "BV1listen",
                "title": "Tell Your World",
                "pic": "http://example.com/cover.jpg",
                "desc": "Acoustic",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Music",
                "stat": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
                "owner": {"mid": 123, "name": "MikuMusicStudio", "face": "http://example.com/f.jpg"},
            },
            "vset": [{"page": 1, "part": "Original"}, {"page": 2, "part": "Acoustic"}],
            "idx": 1,
            "is_live": False,
            "is_audio": True,
            "is_progressive_audio": False,
            "vtags": [],
            "vrelated": [],
            "supported_src": [{"quality": 80, "new_description": "1080P", "ext": ""}],
            "ato": False,
            "site_allow_download": True,
            "csrf_token": "tok",
            "asset_version": "1",
            "i18n_catalog": {},
            "locale": "en",
            "csp_nonce": "nonce",
            "vcomments": {"page": {"count": 0}, "replies": []},
        }
        rendered_listen = template.render(**ctx)
        self.assertIn("miku-audio-card", rendered_listen)
        self.assertIn('data-audio-mode="true"', rendered_listen)
        self.assertIn("miku-audio-backdrop", rendered_listen)
        self.assertIn("P2: Acoustic", rendered_listen)
        self.assertIn("window.media_meta =", rendered_listen)
        self.assertIn("data-repeat-btn", rendered_listen)
        self.assertIn("data-speed-btn", rendered_listen)
        self.assertIn('id="avswitch"', rendered_listen)
        stage_listen = rendered_listen.split('id="video-stage"')[1].split('id="player-placeholder-wrapper"')[0]
        self.assertNotIn("overflow-hidden", stage_listen)

        vod_ctx = dict(ctx, is_audio=False)
        rendered_vod = template.render(**vod_ctx)
        self.assertIn("aspect-video", rendered_vod)
        self.assertIn("data-repeat-btn", rendered_vod)
        self.assertIn("window.media_meta =", rendered_vod)
        stage_vod = rendered_vod.split('id="video-stage"')[1].split('id="player-placeholder-wrapper"')[0]
        self.assertIn("overflow-hidden", stage_vod)

        live_ctx = dict(ctx, is_audio=False, is_live=True)
        rendered_live = template.render(**live_ctx)
        self.assertNotIn("data-repeat-btn", rendered_live)

    def test_video_template_renders_lightweight_ssr_placeholder_for_async_vod(self):
        template = self.env.get_template("themes/modern/video.html")
        base_ctx = {
            "vid": "BV1test",
            "vinfo": {
                "bvid": "BV1test",
                "title": "Async VOD Test",
                "pic": "http://example.com/pic.jpg",
                "desc": "Desc",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Animation",
                "stat": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
                "owner": {"mid": 123, "name": "Creator", "face": "http://example.com/f.jpg"},
            },
            "vset": [{"page": 1, "part": "P1"}],
            "idx": 0,
            "is_live": False,
            "is_audio": False,
            "is_progressive_audio": False,
            "supported_src": [],
            "vtags": [],
            "vrelated": [],
            "ato": False,
            "site_allow_download": True,
            "csrf_token": "tok",
            "asset_version": "1",
            "i18n_catalog": {},
            "locale": "en",
            "csp_nonce": "nonce",
            "vcomments": {"page": {"count": 0}, "replies": []},
        }
        rendered = template.render(**base_ctx)
        self.assertIn('id="player-placeholder-wrapper"', rendered)
        self.assertIn('id="player-wrapper"', rendered)
        self.assertIn("aspect-video", rendered)
        self.assertIn("max-h-[85vh]", rendered)
        self.assertIn("miku-m3-spinner", rendered)
        self.assertIn("Resolving video URL...", rendered)
        self.assertNotIn('<video id="player"', rendered)
        self.assertNotIn("data-danmaku-url", rendered)
        self.assertNotIn("data-skin-bottom", rendered)
        self.assertNotIn('id="danmaku-container"', rendered)

        audio_async_ctx = dict(base_ctx, is_audio=True, supported_src=[])
        rendered_audio_async = template.render(**audio_async_ctx)
        self.assertIn("<h1", rendered_audio_async)
        self.assertIn("Async VOD Test", rendered_audio_async)
        self.assertIn('data-audio-mode="true"', rendered_audio_async)

        live_ctx = dict(
            base_ctx,
            vid="777",
            is_live=True,
            live_format="flv",
            supported_src=[{"quality": 10000, "new_description": "Original", "url": "https://example.test/live.flv"}],
        )
        rendered_live = template.render(**live_ctx)
        self.assertIn('<video id="player"', rendered_live)
        self.assertIn('id="miku-player"', rendered_live)
        self.assertNotIn("Resolving video URL...", rendered_live)

        prog_ctx = dict(
            base_ctx,
            vid="au999",
            is_audio=True,
            is_progressive_audio=True,
            supported_src=[{"quality": 0, "new_description": "Audio", "ext": ""}],
            direct_download_url="/proxy/video/au999_0_0?dl=1",
        )
        rendered_prog = template.render(**prog_ctx)
        self.assertIn('<video id="player"', rendered_prog)
        self.assertIn('id="miku-player"', rendered_prog)
        self.assertIn('src="/proxy/video/au999_0_0"', rendered_prog)

    def test_video_template_decouples_theater_stage_and_aligns_button_breakpoint(self):
        from lxml import html as lxml_html

        template = self.env.get_template("themes/modern/video.html")
        rendered = template.render(
            vid="BV1test",
            vinfo={
                "bvid": "BV1test",
                "title": "Stage Test",
                "pic": "http://example.com/pic.jpg",
                "desc": "Desc",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Music",
                "stat": {"view": 100, "like": 10, "coin": 5, "favorite": 3, "share": 1},
                "owner": {"mid": 123, "name": "Creator", "face": "http://example.com/f.jpg"},
            },
            vset=[{"page": 1, "part": "P1"}],
            idx=0,
            is_live=False,
            is_audio=False,
            is_progressive_audio=False,
            vtags=[],
            vrelated=[],
            supported_src=[{"quality": 80, "new_description": "1080P", "ext": ".mp4"}],
            ato=False,
            site_allow_download=False,
            csrf_token="tok",
            asset_version="1",
            i18n_catalog={},
            locale="en",
            csp_nonce="nonce",
            vcomments={"page": {"count": 0}, "replies": []},
        )
        doc = lxml_html.fromstring(rendered)
        layout = doc.get_element_by_id("video-layout")
        direct_child_ids = [child.get("id") for child in layout if isinstance(child.tag, str)]
        self.assertEqual(direct_child_ids, ["video-stage", "video-details-col", "video-sidebar-col"])

        theater_btns = doc.xpath("//button[@data-theater-btn]")
        self.assertEqual(len(theater_btns), 1)
        btn_classes = theater_btns[0].get("class", "").split()
        self.assertIn("hidden", btn_classes)
        self.assertIn("lg:inline-flex", btn_classes)
        self.assertNotIn("@max-md:hidden", btn_classes)

        css = PLAYER_CSS.read_text(encoding="utf-8")
        self.assertIn('#video-layout[data-theater="true"] > #video-stage', css)
        self.assertIn('#video-layout[data-theater="true"] > #video-details-col', css)
        self.assertIn('#video-layout[data-theater="true"] > #video-sidebar-col', css)

    def test_player_ui_theater_breakpoint_and_resize_sync(self):
        script = """
const fs = require("fs");
const { MockEl, createMockStorage } = require(process.argv[2]);
const src = fs.readFileSync(process.argv[1], "utf8");

globalThis.Element = MockEl;

const localStorage = createMockStorage();

const mqlListeners = new Set();
const theaterMql = {
  matches: true,
  addEventListener(type, fn, opts) {
    if (type !== "change") return;
    mqlListeners.add(fn);
    if (opts && opts.signal) {
      opts.signal.addEventListener("abort", () => mqlListeners.delete(fn), { once: true });
    }
  },
  setMatches(next) {
    this.matches = next;
    for (const fn of [...mqlListeners]) fn({ matches: next });
  },
};

const docListeners = new Map();
const layout = new MockEl("div", { attrs: { id: "video-layout" } });
const theaterBtn = new MockEl("button", { attrs: { "aria-pressed": "false" } });
const iconEnter = new MockEl("svg");
const iconExit = new MockEl("svg");
iconExit.classList.add("hidden");

const root = new MockEl("div", { attrs: { id: "miku-player" } });
root.querySelector = (sel) => {
  if (sel === "[data-theater-btn]") return theaterBtn;
  if (sel === "[data-icon-theater-enter]") return iconEnter;
  if (sel === "[data-icon-theater-exit]") return iconExit;
  return null;
};
const video = new MockEl("video", { attrs: { id: "player" } });
video.paused = true;
video.ended = false;
video.muted = false;
video.volume = 1;
video.duration = 100;
video.currentTime = 0;
video.buffered = { length: 0 };
video.readyState = 4;

let dmResizeCalls = 0;
const timers = [];

globalThis.localStorage = localStorage;
globalThis.setTimeout = (fn) => { timers.push(fn); return timers.length; };
globalThis.clearTimeout = () => {};
globalThis.document = {
  getElementById: (id) => (id === "video-layout" ? layout : null),
  querySelectorAll: () => [],
  addEventListener(type, fn, opts) {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
    if (opts && opts.signal) {
      opts.signal.addEventListener("abort", () => docListeners.get(type).delete(fn), { once: true });
    }
  },
  fullscreenElement: null,
  pictureInPictureElement: null,
  pictureInPictureEnabled: false,
};
globalThis.window = {
  is_live: false,
  is_audio: false,
  matchMedia: (q) => (q === "(min-width: 1024px)" ? theaterMql : { matches: false }),
  dm: { resize: () => { dmResizeCalls += 1; } },
  addEventListener() {},
  removeEventListener() {},
  innerWidth: 1280,
};
globalThis.I18n = { t: (s) => s };

const flushTimers = () => {
  while (timers.length) timers.shift()();
};

const pressKey = (key) => {
  let prevented = false;
  const evt = {
    key,
    target: root,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    preventDefault() { prevented = true; },
  };
  for (const fn of [...(docListeners.get("keydown") || [])]) fn(evt);
  return prevented;
};

eval(fs.readFileSync(process.argv[3], "utf8"));
eval(fs.readFileSync(process.argv[4], "utf8"));
globalThis.helpers = globalThis.window.helpers;
eval(src);
window.MikuPlayerUI.mount(root, video, { isLive: false, isAudio: false });
flushTimers();
dmResizeCalls = 0;

if (layout.getAttribute("data-theater") !== null) {
  throw new Error("Expected theater off initially");
}

// 1. Desktop (>= 1024px): pressing T enables theater mode and persists preference
if (!pressKey("t")) throw new Error("Expected T shortcut to call preventDefault on desktop");
flushTimers();
if (layout.getAttribute("data-theater") !== "true") throw new Error("Expected data-theater=true");
if (theaterBtn.getAttribute("aria-pressed") !== "true") throw new Error("Expected aria-pressed=true");
if (localStorage.getItem("miku_player_theater") !== "1") throw new Error("Expected miku_player_theater=1");
if (dmResizeCalls !== 1) throw new Error("Expected dm.resize once, got " + dmResizeCalls);

// 2. Resize 1280 -> 800: clears data-theater, preserves preference, resizes danmaku
window.innerWidth = 800;
theaterMql.setMatches(false);
flushTimers();
if (layout.getAttribute("data-theater") !== null) throw new Error("Expected data-theater cleared below 1024px");
if (theaterBtn.getAttribute("aria-pressed") !== "false") throw new Error("Expected aria-pressed=false below 1024px");
if (localStorage.getItem("miku_player_theater") !== "1") throw new Error("Expected preference preserved below 1024px");
if (dmResizeCalls !== 2) throw new Error("Expected dm.resize on collapse, got " + dmResizeCalls);

// 3. Narrow viewport (< 1024px): pressing T and clicking button do not mutate DOM or storage
if (pressKey("T")) throw new Error("Expected T shortcut ignored below 1024px");
theaterBtn.dispatchEvent({ type: "click", stopPropagation() {} });
if (layout.getAttribute("data-theater") !== null) throw new Error("Expected data-theater still null below 1024px");
if (localStorage.getItem("miku_player_theater") !== "1") throw new Error("Expected preference untouched below 1024px");

// 4. Resize 800 -> 1280: restores theater mode and resizes danmaku
window.innerWidth = 1280;
theaterMql.setMatches(true);
flushTimers();
if (layout.getAttribute("data-theater") !== "true") throw new Error("Expected data-theater restored at 1280px");
if (theaterBtn.getAttribute("aria-pressed") !== "true") throw new Error("Expected aria-pressed restored at 1280px");
if (dmResizeCalls !== 3) throw new Error("Expected dm.resize on restore, got " + dmResizeCalls);

// 5. Audio mode stays excluded even at >= 1024px with saved preference
layout.removeAttribute("data-theater");
window.is_audio = true;
window.MikuPlayerUI.mount(root, video, { isLive: false, isAudio: true });
if (layout.getAttribute("data-theater") !== null) throw new Error("Expected audio mode excluded from theater");
if (pressKey("t")) throw new Error("Expected T ignored in audio mode");
"""
        proc = run_node_script(
            script,
            str(PLAYER_UI_JS),
            str(DOM_MOCK_PATH),
            str(HELPERS_JS),
            str(HELPERS_JS.with_name("danmaku_settings.js")),
        )
        self.assertEqual(proc.returncode, 0, msg=f"Node theater test failed:\n{proc.stderr}\n{proc.stdout}")

    def test_comments_js_retry_abort_and_orphan_timestamp_guard(self):
        script = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");

function makeNode(tag) {
  const attrs = new Map();
  const listeners = new Map();
  const node = {
    tagName: tag.toUpperCase(),
    children: [],
    parentNode: null,
    dataset: {},
    className: "",
    textContent: "",
    type: "",
    _innerHTML: "",
    get innerHTML() {
      return this._innerHTML;
    },
    set innerHTML(val) {
      this._innerHTML = String(val);
      this.children = [];
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    hasAttribute(k) {
      return attrs.has(k);
    },
    append(...items) {
      for (const item of items) this.appendChild(item);
    },
    appendChild(child) {
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    replaceWith(replacement) {
      if (!this.parentNode) return;
      const idx = this.parentNode.children.indexOf(this);
      if (idx !== -1) {
        replacement.parentNode = this.parentNode;
        this.parentNode.children[idx] = replacement;
      }
      this.parentNode = null;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    dispatchEvent(evt) {
      const set = listeners.get(evt.type);
      if (set) {
        for (const fn of [...set]) fn(evt);
      }
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (el) => {
        for (const child of el.children) {
          if (sel === ".comment-timestamp" && child.className.split(/\s+/).includes("comment-timestamp")) {
            out.push(child);
          }
          if (sel === "[data-comments-retry]" && child.dataset.commentsRetry === "1") {
            out.push(child);
          }
          walk(child);
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
  };
  return node;
}

async function flushMicrotasks() {
  for (let i = 0; i < 8; i++) await Promise.resolve();
}

async function runScenario({ hasPlayerWrapper, fetchBehavior }) {
  const docListeners = new Map();
  const winListeners = new Map();
  const announcements = [];
  const fetchCalls = [];

  const commentsContainer = makeNode("div");
  commentsContainer.id = "comments-loader-container";
  commentsContainer.innerHTML = '<div class="loading-shell">Loading</div>';

  const orphanRoot = makeNode("div");
  const tsBtn = makeNode("button");
  tsBtn.className = "comment-timestamp text-primary";
  tsBtn.textContent = "01:23";
  orphanRoot.appendChild(tsBtn);

  const playerWrapperEl = hasPlayerWrapper ? makeNode("div") : null;

  globalThis.I18n = { t: (s) => s };
  globalThis.console = { ...console, error: () => {} };
  globalThis.window = {
    is_live: false,
    is_progressive_audio: false,
    current_vid: "BV1test",
    idx: 0,
    helpers: { announce: (msg, politeness) => announcements.push({ msg, politeness }) },
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, new Set());
      winListeners.get(type).add(fn);
    },
  };
  globalThis.document = {
    createElement: (tag) => makeNode(tag),
    getElementById: (id) => {
      if (id === "comments-loader-container") return commentsContainer;
      if (id === "player-wrapper") return playerWrapperEl;
      return null;
    },
    querySelector: () => null,
    querySelectorAll: (sel) => orphanRoot.querySelectorAll(sel),
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
  };
  globalThis.fetch = (url, opts) => {
    fetchCalls.push({ url, signal: opts?.signal || null });
    return fetchBehavior(fetchCalls.length, url, opts);
  };

  eval(src);
  for (const fn of docListeners.get("DOMContentLoaded") || []) fn();
  await flushMicrotasks();

  return { commentsContainer, orphanRoot, fetchCalls, announcements, winListeners };
}

(async () => {
  // 1. Initial failure -> M3 error card with Retry -> Retry restores shell, blocks overlap, hydrates on success
  let resolveRetry;
  const s1 = await runScenario({
    hasPlayerWrapper: true,
    fetchBehavior(callNum) {
      if (callNum === 1) return Promise.resolve({ ok: false, status: 503, text: async () => "" });
      return new Promise((resolve) => {
        resolveRetry = () => resolve({ ok: true, status: 200, text: async () => '<div id="hydrated">ok</div>' });
      });
    },
  });

  if (s1.fetchCalls.length !== 1) throw new Error("Expected 1 initial fetch, got " + s1.fetchCalls.length);
  const errorCard = s1.commentsContainer.children[0];
  if (!errorCard || !errorCard.className.includes("bg-surface-container-low") || !errorCard.className.includes("rounded-3xl")) {
    throw new Error("Expected M3 error card classes, got: " + (errorCard && errorCard.className));
  }
  const retryBtn = s1.commentsContainer.querySelector("[data-comments-retry]");
  if (!retryBtn || !retryBtn.className.includes("md3-button-tonal")) {
    throw new Error("Expected tonal Retry button");
  }
  if (s1.announcements.length !== 1 || s1.announcements[0].politeness !== "assertive") {
    throw new Error("Expected assertive error announcement");
  }

  // Click Retry twice while in flight: should restore loading shell and only start 1 retry request
  retryBtn.dispatchEvent({ type: "click" });
  if (s1.commentsContainer.innerHTML !== '<div class="loading-shell">Loading</div>') {
    throw new Error("Expected Retry to restore initial loading shell");
  }
  retryBtn.dispatchEvent({ type: "click" });
  if (s1.fetchCalls.length !== 2) {
    throw new Error("Expected overlapping Retry click to be blocked, got " + s1.fetchCalls.length);
  }

  resolveRetry();
  await flushMicrotasks();
  if (s1.commentsContainer.innerHTML !== '<div id="hydrated">ok</div>') {
    throw new Error("Expected hydrated comments HTML after retry");
  }

  // Watch page with #player-wrapper preserves .comment-timestamp buttons
  if (s1.orphanRoot.children[0].tagName !== "BUTTON") {
    throw new Error("Expected .comment-timestamp button preserved when #player-wrapper exists");
  }

  // 2. Non-media page strips .comment-timestamp buttons to plain spans & pagehide aborts in-flight fetch
  const s2 = await runScenario({
    hasPlayerWrapper: false,
    fetchBehavior(_callNum, _url, opts) {
      return new Promise((_resolve, reject) => {
        if (opts && opts.signal) {
          opts.signal.addEventListener("abort", () => {
            const err = new Error("Aborted");
            err.name = "AbortError";
            reject(err);
          });
        }
      });
    },
  });

  if (s2.orphanRoot.children[0].tagName !== "SPAN" || s2.orphanRoot.children[0].textContent !== "01:23") {
    throw new Error("Expected orphan .comment-timestamp button replaced with plain span");
  }
  for (const fn of s2.winListeners.get("pagehide") || []) fn();
  await flushMicrotasks();
  if (!s2.fetchCalls[0].signal || !s2.fetchCalls[0].signal.aborted) {
    throw new Error("Expected pagehide to abort in-flight comments fetch");
  }
  if (s2.commentsContainer.children.length !== 0) {
    throw new Error("Expected aborted fetch on pagehide not to render error card");
  }

  // 3. Persisted pageshow reloads unhydrated comments after pagehide abort,
  //    but does not reload once comments are already hydrated
  let s3Calls = 0;
  const s3 = await runScenario({
    hasPlayerWrapper: true,
    fetchBehavior(callNum, _url, opts) {
      s3Calls = callNum;
      if (callNum === 1) {
        return new Promise((_resolve, reject) => {
          if (opts && opts.signal) {
            opts.signal.addEventListener("abort", () => {
              const err = new Error("Aborted");
              err.name = "AbortError";
              reject(err);
            });
          }
        });
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        text: async () => '<div id="hydrated-bfcache">restored</div>',
      });
    },
  });
  for (const fn of s3.winListeners.get("pagehide") || []) fn();
  await flushMicrotasks();
  if (s3.fetchCalls.length !== 1) {
    throw new Error("Expected 1 aborted fetch before pageshow, got " + s3.fetchCalls.length);
  }
  // Non-persisted pageshow should not trigger reload
  for (const fn of s3.winListeners.get("pageshow") || []) fn({ persisted: false });
  await flushMicrotasks();
  if (s3.fetchCalls.length !== 1) {
    throw new Error("Expected non-persisted pageshow not to reload comments");
  }
  // Persisted pageshow should restore initial shell and reload unhydrated comments
  for (const fn of s3.winListeners.get("pageshow") || []) fn({ persisted: true });
  await flushMicrotasks();
  if (s3.fetchCalls.length !== 2 || s3Calls !== 2) {
    throw new Error("Expected persisted pageshow to reload unhydrated comments, got " + s3.fetchCalls.length);
  }
  if (s3.commentsContainer.innerHTML !== '<div id="hydrated-bfcache">restored</div>') {
    throw new Error("Expected comments hydrated after persisted pageshow");
  }
  // Subsequent persisted pageshow should not re-fetch once commentsLoaded is true
  for (const fn of s3.winListeners.get("pageshow") || []) fn({ persisted: true });
  await flushMicrotasks();
  if (s3.fetchCalls.length !== 2) {
    throw new Error("Expected already-loaded comments not to reload on pageshow, got " + s3.fetchCalls.length);
  }
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        proc = run_node_script(script, str(COMMENTS_JS))
        self.assertEqual(proc.returncode, 0, msg=f"Node comments.js test failed:\n{proc.stderr}\n{proc.stdout}")


class TestAudioAndListenViews(unittest.IsolatedAsyncioTestCase):
    async def test_video_listen_and_audio_views_render_unified_video_template(self):
        import miku.views.audio as views_audio
        from miku.app import app

        inst = MagicMock()
        inst.get_info = AsyncMock(
            return_value={"bvid": "BV1xx411c7mD", "title": "Listen", "owner": {"mid": 1, "name": "UP", "face": ""}}
        )
        inst.get_tags = AsyncMock(return_value=[])
        inst.get_related = AsyncMock(return_value=[])
        inst.get_pages = AsyncMock(return_value=[{"page": 1, "part": "P1"}])

        render_mock = AsyncMock(return_value="<html>ok</html>")
        with (
            patch.object(views_video.video, "Video", return_value=inst),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            client = app.test_client()
            resp1 = await client.get("/video_listen/BV1xx411c7mD")
            self.assertEqual(resp1.status_code, 200)
            self.assertEqual(render_mock.await_args.args[0], "video.html")
            self.assertTrue(render_mock.await_args.kwargs["is_audio"])
            self.assertFalse(render_mock.await_args.kwargs["is_progressive_audio"])

            resp2 = await client.get("/video/BV1xx411c7mD?listen=1")
            self.assertEqual(resp2.status_code, 200)
            self.assertTrue(render_mock.await_args.kwargs["is_audio"])

        track = MagicMock()
        track.get_info = AsyncMock(return_value={"title": "Song", "author": "Singer", "mid": 7})
        track.get_download_url = AsyncMock(return_value={"cdns": ["https://cdn.example/a.m4a"]})
        render_audio_mock = AsyncMock(return_value="<html>audio</html>")
        with (
            patch.object(views_audio, "cache_minutes", return_value=0),
            patch.object(views_audio.audio, "Audio", return_value=track),
            patch.object(
                views_audio, "_fetch_audio_comments_safe", AsyncMock(return_value={"page": {"count": 0}, "replies": []})
            ),
            patch.object(views_audio.appredis, "exists", AsyncMock(return_value=1)),
            patch.object(views_audio, "render_template_with_theme", render_audio_mock),
        ):
            client = app.test_client()
            resp_au = await client.get("/audio/au12345")
            self.assertEqual(resp_au.status_code, 200)
            self.assertEqual(render_audio_mock.await_args.args[0], "video.html")
            self.assertTrue(render_audio_mock.await_args.kwargs["is_audio"])
            self.assertTrue(render_audio_mock.await_args.kwargs["is_progressive_audio"])
            self.assertEqual(render_audio_mock.await_args.kwargs["comment_type"], 14)
            self.assertEqual(
                render_audio_mock.await_args.kwargs["direct_download_url"], "/proxy/video/au12345_0_0?dl=1"
            )


class TestOwnerMeta(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_owner_meta_normalizes_missing_level_info_to_dict(self):
        import miku.services.user_profile as svc_user_profile

        svc_user_profile.clear_user_profile_cache()
        self.addCleanup(svc_user_profile.clear_user_profile_cache)
        fake_user = MagicMock()
        fake_user.get_user_info = AsyncMock(return_value={"name": "Test", "level": None, "level_info": None})
        with (
            patch.object(svc_user_profile, "cache_get_stale", AsyncMock(return_value=(None, False))),
            patch.object(svc_user_profile, "cache_set", AsyncMock()),
            patch.object(svc_user_profile.user, "User", return_value=fake_user),
        ):
            meta = await views_video._fetch_owner_meta({"owner": {"mid": 12345}})

        self.assertEqual(meta["level_info"], {})
        self.assertIsNone(meta["level_info"].get("current_level"))


class TestPlayerHydrationCachingAndConcurrency(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import miku.dash.fetch as dash_fetch
        import miku.services.cache as svc_cache

        svc_cache._breakers.clear()
        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_inflight.clear()

    async def asyncTearDown(self):
        import miku.dash.fetch as dash_fetch
        import miku.services.cache as svc_cache

        dash_fetch._dash_mem.clear()
        dash_fetch._dash_pgc_ctx_mem.clear()
        dash_fetch._dash_inflight.clear()
        svc_cache._breakers.clear()

    def _sample_dash(self):
        return {
            "dash": {
                "video": [
                    {"id": 80, "bandwidth": 1500000, "SegmentBase": {"indexRange": "0-100"}},
                ],
                "audio": [{"id": 30280, "bandwidth": 192000}],
            },
            "support_formats": [{"quality": 80, "new_description": "1080P"}],
        }

    async def test_ugc_player_reuses_video_data_cache_with_locale_and_idx0_fallback(self):
        from miku.app import app

        vid = "BV1xx411c7mD"
        cache_store = {
            f"video:data:{vid}:0:zh-Hant": {
                "vinfo": {"bvid": vid, "title": "Cached Title", "pic": "https://i0.hdslb.com/cached.jpg"},
                "vtags": [],
                "vrelated": [],
                "vset": [{"page": 1, "part": "P1"}],
            }
        }

        async def fake_cache_get(key, ttl):
            return cache_store.get(key)

        fake_video = MagicMock()
        fake_video.get_info = AsyncMock(side_effect=AssertionError("get_info should not be called on cache hit"))
        fake_video.get_subtitle_meta = AsyncMock(return_value=[])
        render_mock = AsyncMock(return_value="<html>player</html>")

        import miku.dash.fetch as dash_fetch

        with (
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(side_effect=fake_cache_get)),
            patch.object(
                dash_fetch.appredis, "get", AsyncMock(return_value=pydantic_core.to_json(self._sample_dash()))
            ),
            patch.object(shared_state, "appcred", None),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            client = app.test_client()
            client.set_cookie("localhost", "bili_locale", "zh-Hant")
            resp = await client.get(f"/api/component/player/{vid}/2")

        self.assertEqual(resp.status_code, 200)
        fake_video.get_info.assert_not_awaited()
        self.assertEqual(render_mock.await_args.kwargs["vinfo"]["title"], "Cached Title")
        self.assertEqual(render_mock.await_args.kwargs["vinfo"]["pic"], "https://i0.hdslb.com/cached.jpg")

    async def test_pgc_bangumi_play_populates_cache_and_player_reuses_it(self):
        from miku.app import app

        ep_id = 778899
        vid = "BV1xx411c7mD"
        cache_store = {}

        async def fake_cache_get_stale(key, ttl, *_args, **_kwargs):
            return cache_store.get(key), False

        async def fake_cache_set(key, payload, ttl):
            cache_store[key] = payload

        async def fake_cache_mset(entries, ttl):
            cache_store.update(entries)

        season_payload = {
            "result": {
                "season_id": 1234,
                "title": "Test Anime",
                "cover": "https://i0.hdslb.com/season.jpg",
                "episodes": [
                    {
                        "id": ep_id,
                        "bvid": vid,
                        "cid": 998877,
                        "title": "EP1",
                        "long_title": "Pilot",
                        "cover": "https://i0.hdslb.com/ep1.jpg",
                        "duration": 1440,
                    }
                ],
                "section": [],
                "stat": {"views": 100},
            }
        }

        season_request = AsyncMock(return_value=season_payload)
        seen_dash_kwargs = {}

        async def fake_dash_fetch(v, idx, ep_id=None, cid=None):
            seen_dash_kwargs["ep_id"] = ep_id
            seen_dash_kwargs["cid"] = cid
            return self._sample_dash()

        render_bangumi = AsyncMock(return_value="<html>bangumi</html>")
        render_player = AsyncMock(return_value="<html>player</html>")

        import miku.dash.fetch as dash_fetch

        with (
            patch("miku.api.client.Api", FakeApi.factory(handler=lambda _api: season_request())),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "cache_get_stale", AsyncMock(side_effect=fake_cache_get_stale)),
            patch.object(shared_state, "cache_set", AsyncMock(side_effect=fake_cache_set)),
            patch.object(shared_state, "cache_mset", AsyncMock(side_effect=fake_cache_mset)),
            patch.object(views_bangumi.shared, "render_template_with_theme", render_bangumi),
            patch.object(dash_fetch.appredis, "get", AsyncMock(return_value=None)),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(return_value=True)),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(side_effect=fake_dash_fetch)),
            patch.object(shared_state, "appcred", None),
            patch.object(views_video, "render_template_with_theme", render_player),
        ):
            client = app.test_client()
            resp_play = await client.get(f"/bangumi/play/ep{ep_id}")
            self.assertEqual(resp_play.status_code, 200)
            self.assertEqual(season_request.await_count, 1)
            self.assertEqual(
                cache_store.get(f"pgc:ep:{ep_id}"),
                {
                    "pic": "https://i0.hdslb.com/ep1.jpg",
                    "title": "Test Anime - EP1",
                    "cid": 998877,
                    "season_id": 1234,
                },
            )

            resp_player = await client.get(f"/api/component/player/{vid}/0?ep_id={ep_id}")
            self.assertEqual(resp_player.status_code, 200)
            self.assertEqual(season_request.await_count, 1)
            self.assertEqual(seen_dash_kwargs, {"ep_id": ep_id, "cid": 998877})
            self.assertEqual(render_player.await_args.kwargs["vinfo"]["title"], "Test Anime - EP1")

    async def test_subtitle_cache_reused_between_player_and_res(self):
        vid = "BV1xx411c7mD"
        redis_store = {}

        async def fake_redis_get(key):
            return redis_store.get(key)

        async def fake_redis_setex(key, ttl, val):
            redis_store[key] = val
            return True

        fake_cred = MagicMock()
        fake_cred.sessdata = "sess-ok"

        fake_video = MagicMock()
        fake_video._bvid = vid
        fake_video.get_bvid = MagicMock(return_value=vid)
        fake_video.get_subtitle_meta = AsyncMock(
            return_value=[{"lan": "zh-CN", "lan_doc": "Chinese", "subtitle_url": "//aisubtitle.hdslb.com/a.json"}]
        )

        def fake_redis_pipeline(transaction=True):
            ops = []
            pipe = MagicMock()
            pipe.setex = lambda key, ttl, val: ops.append((key, ttl, val)) or pipe

            async def _exec():
                for key, ttl, val in ops:
                    await fake_redis_setex(key, ttl, val)
                return [True] * len(ops)

            pipe.execute = AsyncMock(side_effect=_exec)
            return pipe

        with (
            patch.object(shared_state, "appcred", fake_cred),
            patch.object(media_res.shared, "appcred", fake_cred),
            patch.object(media_res.appredis, "get", AsyncMock(side_effect=fake_redis_get)),
            patch.object(
                media_res.appredis, "mget", AsyncMock(side_effect=lambda ks: [redis_store.get(k) for k in ks])
            ),
            patch.object(media_res.appredis, "setex", AsyncMock(side_effect=fake_redis_setex)),
            patch.object(media_res.appredis, "pipeline", side_effect=fake_redis_pipeline),
            patch.object(media_res, "make_video", return_value=fake_video),
        ):
            first = await views_video._get_subtitles(fake_video, 0)
            second = await views_video._get_subtitles(fake_video, 0)

        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["lan"], "zh-CN")
        self.assertEqual(second, first)
        self.assertIn(f"miku_sublist_{vid}_0", redis_store)
        self.assertEqual(fake_video.get_subtitle_meta.await_count, 1)

        with patch.object(shared_state, "appcred", None):
            anon = await views_video._get_subtitles(fake_video, 0)
        self.assertEqual(anon, [])
        self.assertEqual(fake_video.get_subtitle_meta.await_count, 1)

    async def test_redis_failure_and_zero_ttl_fallback_cleanly(self):
        from miku.app import app

        vid = "BV1xx411c7mD"
        fake_cred = MagicMock()
        fake_cred.sessdata = "sess-ok"
        fake_video = MagicMock()
        fake_video._bvid = vid
        fake_video.get_bvid = MagicMock(return_value=vid)
        fake_video.get_info = AsyncMock(return_value={"pic": "https://i0.hdslb.com/live.jpg", "title": "Live Title"})
        fake_video.get_subtitle_meta = AsyncMock(
            return_value=[{"lan": "en-US", "lan_doc": "English", "subtitle_url": "//aisubtitle.hdslb.com/en.json"}]
        )
        render_mock = AsyncMock(return_value="<html>ok</html>")

        import miku.dash.fetch as dash_fetch

        with (
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(side_effect=RuntimeError("redis down"))),
            patch.object(dash_fetch.appredis, "get", AsyncMock(side_effect=RuntimeError("redis down"))),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(side_effect=RuntimeError("redis down"))),
            patch.object(media_res.appredis, "get", AsyncMock(side_effect=RuntimeError("redis down"))),
            patch.object(media_res.appredis, "setex", AsyncMock(side_effect=RuntimeError("redis down"))),
            patch.object(shared_state, "appcred", fake_cred),
            patch.object(media_res.shared, "appcred", fake_cred),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=self._sample_dash())),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            client = app.test_client()
            resp = await client.get(f"/api/component/player/{vid}/0")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(render_mock.await_args.kwargs["vinfo"]["title"], "Live Title")
        self.assertEqual(len(render_mock.await_args.kwargs["subtitles"]), 1)

        fake_video.get_info.reset_mock()
        dash_fetch._dash_mem.clear()
        cache_get_mock = AsyncMock(return_value={"vinfo": {"title": "Should Not Read", "pic": ""}})
        with (
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video, "cache_get", cache_get_mock),
            patch.object(dash_fetch.appredis, "get", AsyncMock(return_value=None)),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(return_value=True)),
            patch.object(shared_state, "appcred", None),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(return_value=self._sample_dash())),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            client = app.test_client()
            resp_zero = await client.get(f"/api/component/player/{vid}/0")

        self.assertEqual(resp_zero.status_code, 200)
        cache_get_mock.assert_not_awaited()
        fake_video.get_info.assert_awaited_once()

    async def test_player_hydration_concurrency_and_warm_cache_timing(self):
        from miku.app import app

        vid = "BV1xx411c7mD"
        delay = 0.08
        events = []
        upstream_calls = {"info": 0, "dash": 0, "subs": 0}
        cache_store = {}
        redis_store = {}

        async def fake_cache_get(key, ttl):
            return cache_store.get(key)

        async def fake_redis_get(key):
            return redis_store.get(key)

        async def fake_redis_setex(key, ttl, val):
            redis_store[key] = val
            return True

        async def delayed_info():
            upstream_calls["info"] += 1
            events.append("info:start")
            await asyncio.sleep(delay)
            events.append("info:end")
            return {"bvid": vid, "title": "Timed Video", "pic": "https://i0.hdslb.com/t.jpg"}

        async def delayed_dash(v, idx, ep_id=None, cid=None):
            upstream_calls["dash"] += 1
            events.append("dash:start")
            await asyncio.sleep(delay)
            events.append("dash:end")
            return self._sample_dash()

        async def delayed_subs(page_index=0):
            upstream_calls["subs"] += 1
            events.append("subs:start")
            await asyncio.sleep(delay)
            events.append("subs:end")
            return [{"lan": "zh-CN", "lan_doc": "Chinese", "subtitle_url": "//aisubtitle.hdslb.com/t.json"}]

        fake_cred = MagicMock()
        fake_cred.sessdata = "sess-ok"
        fake_video = MagicMock()
        fake_video._bvid = vid
        fake_video.get_bvid = MagicMock(return_value=vid)
        fake_video.get_info = AsyncMock(side_effect=delayed_info)
        fake_video.get_subtitle_meta = AsyncMock(side_effect=delayed_subs)
        render_mock = AsyncMock(return_value="<html>ok</html>")

        import miku.dash.fetch as dash_fetch

        def fake_redis_pipeline2(transaction=True):
            ops = []
            pipe = MagicMock()
            pipe.setex = lambda key, ttl, val: ops.append((key, ttl, val)) or pipe

            async def _exec():
                for key, ttl, val in ops:
                    await fake_redis_setex(key, ttl, val)
                return [True] * len(ops)

            pipe.execute = AsyncMock(side_effect=_exec)
            return pipe

        with (
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(side_effect=fake_cache_get)),
            patch.object(dash_fetch.appredis, "get", AsyncMock(side_effect=fake_redis_get)),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(side_effect=fake_redis_setex)),
            patch.object(media_res.appredis, "get", AsyncMock(side_effect=fake_redis_get)),
            patch.object(
                media_res.appredis, "mget", AsyncMock(side_effect=lambda ks: [redis_store.get(k) for k in ks])
            ),
            patch.object(media_res.appredis, "setex", AsyncMock(side_effect=fake_redis_setex)),
            patch.object(media_res.appredis, "pipeline", side_effect=fake_redis_pipeline2),
            patch.object(shared_state, "appcred", fake_cred),
            patch.object(media_res.shared, "appcred", fake_cred),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(side_effect=delayed_dash)),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            client = app.test_client()
            t0 = time.perf_counter()
            resp_cold = await client.get(f"/api/component/player/{vid}/0")
            cold_elapsed = time.perf_counter() - t0

            self.assertEqual(resp_cold.status_code, 200)
            self.assertEqual(sum(upstream_calls.values()), 3)
            self.assertEqual(set(events[:3]), {"info:start", "dash:start", "subs:start"})
            self.assertLess(cold_elapsed, delay * 2.2)

            cache_store[f"video:data:{vid}:0"] = {
                "vinfo": {"bvid": vid, "title": "Timed Video", "pic": "https://i0.hdslb.com/t.jpg"},
                "vtags": [],
                "vrelated": [],
                "vset": [{"page": 1, "part": "P1"}],
            }
            upstream_calls.update({"info": 0, "dash": 0, "subs": 0})
            t1 = time.perf_counter()
            resp_warm = await client.get(f"/api/component/player/{vid}/0")
            warm_elapsed = time.perf_counter() - t1

            self.assertEqual(resp_warm.status_code, 200)
            self.assertEqual(sum(upstream_calls.values()), 0)
            self.assertLess(warm_elapsed, delay)

    async def test_pgc_cache_miss_populates_cache_and_runs_dash_and_subs_concurrently(self):
        from miku.app import app

        ep_id = 445566
        vid = "BV1xx411c7mD"
        delay = 0.08
        events = []
        cache_store = {}

        async def fake_cache_get_stale(key, ttl, *_args, **_kwargs):
            return cache_store.get(key), False

        async def fake_cache_set(key, payload, ttl):
            cache_store[key] = payload

        async def fake_cache_mset(entries, ttl):
            cache_store.update(entries)

        async def season_handler(_api):
            events.append("season:start")
            await asyncio.sleep(0.02)
            events.append("season:end")
            return {
                "result": {
                    "title": "Season X",
                    "cover": "https://i0.hdslb.com/s.jpg",
                    "episodes": [{"id": ep_id, "cid": 555666, "title": "EP2", "cover": "https://i0.hdslb.com/e2.jpg"}],
                    "section": [],
                }
            }

        seen_cid = None

        async def delayed_dash(v, idx, ep_id=None, cid=None):
            nonlocal seen_cid
            seen_cid = cid
            events.append("dash:start")
            await asyncio.sleep(delay)
            events.append("dash:end")
            return self._sample_dash()

        async def delayed_subs(page_index=0):
            events.append("subs:start")
            await asyncio.sleep(delay)
            events.append("subs:end")
            return [{"lan": "zh-CN", "lan_doc": "Chinese", "subtitle_url": "//aisubtitle.hdslb.com/p.json"}]

        fake_cred = MagicMock()
        fake_cred.sessdata = "sess-ok"
        fake_video = MagicMock()
        fake_video._bvid = vid
        fake_video.get_bvid = MagicMock(return_value=vid)
        fake_video.get_subtitle_meta = AsyncMock(side_effect=delayed_subs)
        render_mock = AsyncMock(return_value="<html>ok</html>")

        import miku.dash.fetch as dash_fetch

        with (
            patch("miku.api.client.Api", FakeApi.factory(handler=season_handler)),
            patch.object(views_video.video, "Video", return_value=fake_video),
            patch.object(shared_state, "cache_minutes", return_value=60),
            patch.object(shared_state, "cache_get_stale", AsyncMock(side_effect=fake_cache_get_stale)),
            patch.object(shared_state, "cache_set", AsyncMock(side_effect=fake_cache_set)),
            patch.object(shared_state, "cache_mset", AsyncMock(side_effect=fake_cache_mset)),
            patch.object(dash_fetch.appredis, "get", AsyncMock(return_value=None)),
            patch.object(dash_fetch.appredis, "setex", AsyncMock(return_value=True)),
            patch.object(media_res.appredis, "get", AsyncMock(return_value=None)),
            patch.object(media_res.appredis, "setex", AsyncMock(return_value=True)),
            patch.object(shared_state, "appcred", fake_cred),
            patch.object(media_res.shared, "appcred", fake_cred),
            patch("miku.dash.fetch.video_get_dash_for_qn", AsyncMock(side_effect=delayed_dash)),
            patch.object(views_video, "render_template_with_theme", render_mock),
        ):
            client = app.test_client()
            resp = await client.get(f"/api/component/player/{vid}/0?ep_id={ep_id}")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(seen_cid, 555666)
        self.assertEqual(
            cache_store.get(f"pgc:ep:{ep_id}"),
            {"pic": "https://i0.hdslb.com/e2.jpg", "title": "Season X - EP2", "cid": 555666},
        )
        self.assertEqual(events[:2], ["season:start", "season:end"])
        self.assertEqual(set(events[2:4]), {"dash:start", "subs:start"})


class TestBangumiWatchSeasonCardAndPlaylist(unittest.TestCase):
    def setUp(self):
        self.env = create_template_env(
            filters={
                "pic": lambda s: f"/proxy/pic/signed/{str(s).removeprefix('https://')}",
                "date": lambda s: "2023-09-29 00:00" if s else "",
                "secdur": lambda s: f"0:{int(s) // 60:02d}:{int(s) % 60:02d}",
            }
        )

    def _base_bangumi_ctx(self, *, main_count=24, extra_count=2, current_ep_id=103, ato=False, is_audio=False):
        main_eps = [
            {
                "id": 100 + i,
                "bvid": f"BV1bangumi{i:02d}",
                "cid": 5000 + i,
                "title": str(i),
                "long_title": f"Episode Title {i}",
                "cover": f"https://i0.hdslb.com/ep{i}.jpg",
                "duration": 1450,
            }
            for i in range(1, main_count + 1)
        ]
        extra_eps = [
            {
                "id": 200 + i,
                "bvid": f"BV1extra{i:02d}",
                "cid": 6000 + i,
                "title": f"PV{i}",
                "long_title": f"Trailer {i}",
                "cover": f"https://i0.hdslb.com/pv{i}.jpg",
                "duration": 90,
            }
            for i in range(1, extra_count + 1)
        ]
        season_res = {
            "season_id": 45001,
            "title": "Frieren: Beyond Journey's End",
            "evaluate": "After a ten-year quest...",
            "cover": "https://i0.hdslb.com/season-cover.jpg",
            "episodes": main_eps,
            "section": [{"title": "Specials & PVs", "episodes": extra_eps}] if extra_eps else [],
        }
        current_ep = next(ep for ep in main_eps + extra_eps if ep["id"] == current_ep_id)
        bangumi_season = views_bangumi._build_bangumi_season(season_res, current_ep_id, current_ep)
        return {
            "vid": current_ep["bvid"],
            "vinfo": {
                "bvid": current_ep["bvid"],
                "title": f"{season_res['title']} - {current_ep['title']}",
                "pic": current_ep["cover"],
                "desc": season_res["evaluate"],
                "pubdate": 1695945600,
                "stat": {"view": 1800000, "like": 142000, "coin": 48000, "favorite": 89000, "share": 12000},
                "owner": {"name": "Bangumi (Official)", "mid": 0, "face": ""},
                "duration": current_ep["duration"],
            },
            "vset": [{"page": 1, "part": current_ep["long_title"]}],
            "idx": 0,
            "is_live": False,
            "is_audio": is_audio,
            "is_progressive_audio": False,
            "vtags": [],
            "vrelated": [],
            "supported_src": [],
            "ato": ato,
            "ep_id": current_ep_id,
            "ssid": 45001,
            "bangumi_season": bangumi_season,
            "site_allow_download": True,
            "csrf_token": "tok",
            "asset_version": "1",
            "i18n_catalog": {},
            "locale": "en",
            "csp_nonce": "nonce",
            "vcomments": {"page": {"count": 0}, "replies": []},
        }

    def test_bangumi_long_season_renders_season_card_full_playlist_and_no_space_zero(self):
        template = self.env.get_template("themes/modern/video.html")
        rendered = template.render(
            **self._base_bangumi_ctx(main_count=24, extra_count=2, current_ep_id=103, ato=True, is_audio=True)
        )

        self.assertNotIn("/space/0", rendered)
        self.assertNotIn("data-subscribe-btn", rendered)
        self.assertNotIn("Recommended", rendered)
        self.assertIn('href="/bangumi/view/45001"', rendered)
        self.assertIn("Season overview", rendered)
        self.assertIn("/proxy/pic/signed/i0.hdslb.com/season-cover.jpg", rendered)
        self.assertNotIn("https://i0.hdslb.com/season-cover.jpg", rendered)
        self.assertNotIn("https://i0.hdslb.com/ep1.jpg", rendered)

        self.assertIn("Episodes (26)", rendered)
        self.assertIn("Main episodes", rendered)
        self.assertIn("Specials & PVs", rendered)
        self.assertIn("Playing now", rendered)
        self.assertIn('aria-current="page"', rendered)
        self.assertIn('id="watch-queue-autoplay"', rendered)
        self.assertIn('href="/bangumi/play/ep124?listen=1"', rendered)
        self.assertIn('href="/bangumi/play/ep202?listen=1"', rendered)
        self.assertIn("/proxy/pic/signed/i0.hdslb.com/ep24.jpg@192w.webp", rendered)

        self.assertIn('"prevUrl": "/bangumi/play/ep102?listen=1\\u0026ato=1"', rendered)
        self.assertIn('"nextUrl": "/bangumi/play/ep104?listen=1\\u0026ato=1"', rendered)
        self.assertIn('data-prev-url="/bangumi/play/ep102"', rendered)
        self.assertIn('data-next-url="/bangumi/play/ep104"', rendered)

    def test_bangumi_single_episode_ova_shows_season_card_without_empty_playlist_or_recommended(self):
        template = self.env.get_template("themes/modern/video.html")
        rendered = template.render(**self._base_bangumi_ctx(main_count=1, extra_count=0, current_ep_id=101))

        self.assertNotIn("/space/0", rendered)
        self.assertNotIn("data-subscribe-btn", rendered)
        self.assertIn('href="/bangumi/view/45001"', rendered)
        self.assertIn("Season overview", rendered)
        self.assertNotIn("data-playlist-home", rendered)
        self.assertNotIn("Recommended", rendered)
        self.assertIn('"prevUrl": ""', rendered)
        self.assertIn('"nextUrl": ""', rendered)

    def test_player_js_bangumi_adjacent_tracks_and_autoplay_next(self):
        player_js = ROOT / "static" / "themes" / "modern" / "js" / "player.js"
        script = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");

function makeAnchor(href, title, pic, dur) {
  return {
    getAttribute: (k) => (k === "href" ? href : null),
    querySelector: (sel) => {
      if (sel === "p") return { textContent: title };
      if (sel === "img") return { getAttribute: (k) => (k === "src" ? pic : null) };
      if (sel === "span") return { textContent: dur };
      return null;
    },
  };
}

const ep4Link = makeAnchor("/bangumi/play/ep104", "4. The Land Where Souls Rest", "/proxy/pic/signed/ep4.jpg", "0:24:10");
const colPanel = {
  dataset: { prevUrl: "/bangumi/play/ep102", nextUrl: "/bangumi/play/ep104", prevEpId: "102", nextEpId: "104" },
  querySelectorAll: (sel) => (sel === "a[data-playlist-item]" ? [ep4Link] : []),
};
const autoplayBtn = {
  dataset: {},
  getAttribute: (k) => (k === "aria-checked" ? "true" : null),
  setAttribute() {},
  addEventListener() {},
};

const listeners = new Map();
const video = {
  loop: false,
  addEventListener(type, fn) {
    listeners.set(type, fn);
  },
};

let navigatedTo = null;
let upNextTarget = null;

globalThis.window = {
  current_vid: "BV1bangumi03",
  idx: 0,
  total_pages: 1,
  ato: true,
  is_audio: false,
  is_progressive_audio: false,
  media_meta: { artist: "Bangumi (Official)" },
  location: {
    origin: "http://localhost:8888",
    search: "?ato=1",
    set href(v) { navigatedTo = v; },
  },
  MikuPlayerUI: {
    showUpNext(target, handlers) {
      upNextTarget = target;
      handlers.onPlayNow();
      return true;
    },
  },
  addEventListener() {},
};
globalThis.document = {
  getElementById: (id) => (id === "watch-queue-autoplay" ? autoplayBtn : null),
  querySelector: (sel) => (sel === '[data-playlist-panel="collection"]' ? colPanel : null),
  querySelectorAll: () => [],
  addEventListener() {},
};

const getAdjMatch = src.match(/function getAdjacentTrackUrls\(\)[\s\S]*?\n\}/);
const setupAutoMatch = src.match(/function setupAutoNext\(video\)[\s\S]*?\n\}/);
if (!getAdjMatch || !setupAutoMatch) throw new Error("Failed to extract player.js functions");

eval(getAdjMatch[0] + "\n" + setupAutoMatch[0]);

const adj = getAdjacentTrackUrls();
if (adj.prevUrl !== "/bangumi/play/ep102?ato=1") {
  throw new Error("Unexpected prevUrl: " + adj.prevUrl);
}
if (adj.nextUrl !== "/bangumi/play/ep104?ato=1") {
  throw new Error("Unexpected nextUrl: " + adj.nextUrl);
}

window.is_audio = true;
const adjAudio = getAdjacentTrackUrls();
if (adjAudio.prevUrl !== "/bangumi/play/ep102?listen=1&ato=1") {
  throw new Error("Unexpected audio prevUrl: " + adjAudio.prevUrl);
}
if (adjAudio.nextUrl !== "/bangumi/play/ep104?listen=1&ato=1") {
  throw new Error("Unexpected audio nextUrl: " + adjAudio.nextUrl);
}

window.is_audio = false;
setupAutoNext(video);
listeners.get("ended")();
if (!upNextTarget || upNextTarget.url !== "/bangumi/play/ep104?ato=1") {
  throw new Error("Unexpected upNextTarget: " + JSON.stringify(upNextTarget));
}
if (upNextTarget.title !== "4. The Land Where Souls Rest") {
  throw new Error("Unexpected upNext title: " + upNextTarget.title);
}
if (upNextTarget.pic !== "/proxy/pic/signed/ep4.jpg") {
  throw new Error("Unexpected upNext pic: " + upNextTarget.pic);
}
if (navigatedTo !== "/bangumi/play/ep104?ato=1") {
  throw new Error("Unexpected navigation: " + navigatedTo);
}
"""
        proc = run_node_script(script, str(player_js))
        self.assertEqual(proc.returncode, 0, msg=f"Node bangumi player test failed:\n{proc.stderr}\n{proc.stdout}")


class VideoMetadataValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_vinfo_without_cache_renders_video_load_failed(self):
        from unittest.mock import patch

        import miku.views.video as views_video
        from miku.app import app

        client = app.test_client()
        with (
            patch.object(views_video.video, "Video", FakeVideo.factory(info={}, related=[])),
            patch.object(views_video, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/video/BV1xx411c7mD", headers={"Accept-Language": "en"})

        self.assertEqual(resp.status_code, 500)
        body = await resp.get_data(as_text=True)
        main_body = body.split("<main", 1)[1]
        self.assertNotIn("Server error", main_body)
        self.assertIn("Video load failed", main_body)

    async def test_empty_vinfo_falls_back_to_valid_stale_cache(self):
        from unittest.mock import AsyncMock, patch

        import miku.views.video as views_video
        from miku.app import app

        stale_payload = {
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Stale Cached Video",
                "pic": "http://example.com/pic.jpg",
                "desc": "Cached desc",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Music",
                "stat": {"view": 10, "like": 1, "coin": 0, "favorite": 0, "share": 0},
                "owner": {"mid": 1, "name": "Creator", "face": "http://example.com/face.jpg"},
            },
            "vtags": [],
            "vrelated": [],
            "vset": [{"page": 1, "part": "P1"}],
            "owner_info": {},
        }

        client = app.test_client()
        with (
            patch.object(views_video.video, "Video", FakeVideo.factory(info={}, related=[])),
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=None)),
            patch.object(views_video, "cache_get_stale", AsyncMock(return_value=(stale_payload, True))),
        ):
            resp = await client.get("/video/BV1xx411c7mD")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Cache"), "STALE")
        body = await resp.get_data(as_text=True)
        self.assertIn("Stale Cached Video", body)

    async def test_incomplete_vinfo_missing_bvid_and_title_maps_404_error(self):
        from unittest.mock import patch

        import miku.views.video as views_video
        from miku.app import app

        client = app.test_client()
        with (
            patch.object(
                views_video.video,
                "Video",
                FakeVideo.factory(info={"code": -404, "message": "啥都木有"}, related=[]),
            ),
            patch.object(views_video, "cache_minutes", return_value=0),
        ):
            resp = await client.get("/video/BV1xx411c7mD")

        self.assertEqual(resp.status_code, 404)

    async def test_normalize_related_videos_and_secdur_and_video_template_guards(self):
        from unittest.mock import AsyncMock, patch

        import miku.ui.filters as ui_filters
        import miku.views.video as views_video
        from jinja2 import Undefined
        from miku.app import app

        secdur = getattr(ui_filters, "__jinja2_filter_secdur")
        self.assertEqual(secdur(None), "0:00:00")
        self.assertEqual(secdur(Undefined(name="duration")), "0:00:00")
        self.assertEqual(secdur(float("inf")), "0:00:00")
        self.assertEqual(secdur(float("-inf")), "0:00:00")
        self.assertEqual(secdur(10**15), "0:00:00")
        self.assertEqual(secdur(-(10**15)), "0:00:00")
        self.assertEqual(secdur(95), "0:01:35")

        raw_related = [
            "not-a-dict",
            {"title": "Missing bvid"},
            {"bvid": 12345, "title": "Non-str bvid"},
            {"bvid": "   ", "title": "Blank bvid"},
            {
                "bvid": "BV1aa1111111",
                "title": None,
                "pic": None,
                "duration": None,
                "owner": None,
                "stat": None,
            },
            {
                "bvid": "BV1bb2222222",
                "title": "Valid Rec",
                "pic": "https://i0.hdslb.com/bfs/archive/rec.jpg",
                "duration": 120,
                "owner": {"name": "AuthorB"},
                "stat": {"view": 4200},
            },
        ]
        normalized = views_video._normalize_related_videos(raw_related)
        self.assertEqual([item["bvid"] for item in normalized], ["BV1aa1111111", "BV1bb2222222"])
        self.assertEqual(normalized[0]["title"], "")
        self.assertEqual(normalized[0]["pic"], "")
        self.assertEqual(normalized[0]["duration"], 0)
        self.assertEqual(normalized[0]["owner"], {"name": ""})
        self.assertEqual(normalized[0]["stat"], {})

        cached_payload = {
            "vinfo": {
                "bvid": "BV1xx411c7mD",
                "title": "Main Video",
                "pic": "",
                "owner": {"mid": 1, "name": "Uploader", "face": ""},
                "stat": {"view": 10, "like": 1, "coin": 0, "favorite": 0, "danmaku": 0},
                "pubdate": 1700000000,
                "desc": "",
            },
            "vtags": [],
            "vrelated": raw_related,
            "vset": [{"page": 1, "part": "P1"}],
            "owner_info": {},
        }
        client = app.test_client()
        with (
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=cached_payload)),
        ):
            resp = await client.get("/video/BV1xx411c7mD")

        self.assertEqual(resp.status_code, 200)
        body = await resp.get_data(as_text=True)
        self.assertIn("BV1aa1111111", body)
        self.assertIn("Valid Rec", body)
        self.assertNotIn("None@320w", body)
        self.assertNotIn("/static/vjs/dash.min.js", body)
        self.assertNotIn("/static/danmakujs/danmaku.min.js", body)

    async def test_video_page_normalizes_malformed_vtags_and_vset_live_and_cached(self):
        from unittest.mock import AsyncMock, patch

        import miku.views.video as views_video
        from miku.app import app

        bad_tags = [None, "raw-tag", {"tag_name": ""}, {"tag_name": "Music"}]
        bad_pages = [
            "bad-entry",
            {"page": None, "part": "Null"},
            {"page": True, "part": "Bool"},
            {"page": 0, "part": "Zero"},
            {"page": "1", "part": "Part One"},
            {"page": "2", "part": "Part Two"},
        ]
        base_vinfo = {
            "bvid": "BV1xx411c7mD",
            "title": "Malformed Tags and Parts",
            "pic": "",
            "owner": {"mid": 1, "name": "Uploader", "face": ""},
            "stat": {"view": 10, "like": 1, "coin": 0, "favorite": 0, "danmaku": 0},
            "pubdate": 1700000000,
            "desc": "",
            "pages": bad_pages,
        }

        client = app.test_client()
        with (
            patch.object(
                views_video.video,
                "Video",
                FakeVideo.factory(info=base_vinfo, related=[], tags=bad_tags, pages=bad_pages),
            ),
            patch.object(views_video, "cache_minutes", return_value=0),
            patch.object(views_video, "_fetch_owner_meta", AsyncMock(return_value={})),
        ):
            live_resp = await client.get("/video/BV1xx411c7mD")

        self.assertEqual(live_resp.status_code, 200)
        live_body = await live_resp.get_data(as_text=True)
        self.assertIn("Music", live_body)
        self.assertIn("P1 Part One", live_body)
        self.assertIn("P2 Part Two", live_body)

        cached_payload = {
            "vinfo": base_vinfo,
            "vtags": bad_tags,
            "vrelated": [],
            "vset": bad_pages,
            "owner_info": {},
        }
        with (
            patch.object(views_video, "cache_minutes", return_value=10),
            patch.object(views_video, "cache_get", AsyncMock(return_value=cached_payload)),
        ):
            cached_resp = await client.get("/video/BV1xx411c7mD:9")

        self.assertEqual(cached_resp.status_code, 200)
        cached_body = await cached_resp.get_data(as_text=True)
        self.assertIn("Music", cached_body)
        self.assertIn("P1 Part One", cached_body)
        self.assertIn("P2 Part Two", cached_body)

    def test_download_button_renders_valid_html_attributes_without_escaped_quotes(self):
        from html.parser import HTMLParser

        class _ButtonAttrParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.attrs = None

            def handle_starttag(self, tag, attrs):
                if tag == "button":
                    attr_map = dict(attrs)
                    if attr_map.get("id") == "download-btn":
                        self.attrs = attr_map

        helper = TestM3Video()
        helper.setUp()
        template = helper.env.get_template("themes/modern/video.html")
        ctx = {
            "vid": "BV1test",
            "idx": 0,
            "is_live": False,
            "is_audio": False,
            "is_progressive_audio": False,
            "vinfo": {
                "title": "Download Test",
                "pic": "",
                "desc": "",
                "owner": {"name": "Owner", "mid": 1, "face": ""},
                "stat": {"view": 1, "like": 0, "coin": 0, "favorite": 0, "share": 0},
                "pubdate": 0,
                "bvid": "BV1test",
                "tname": "Tech",
            },
            "vset": [{"page": 1, "part": "P1"}],
            "vrelated": [],
            "supported_src": [],
            "ato": False,
            "site_allow_download": True,
            "csrf_token": "tok",
            "asset_version": "1",
            "i18n_catalog": {},
            "locale": "en",
            "csp_nonce": "nonce",
            "vcomments": {"page": {"count": 0}, "replies": []},
        }

        deferred_html = template.render(**ctx, direct_download_url=None)
        self.assertNotIn("aria-busy=&#34;", deferred_html)
        parser = _ButtonAttrParser()
        parser.feed(deferred_html)
        self.assertIsNotNone(parser.attrs)
        self.assertIn("disabled", parser.attrs)
        self.assertEqual(parser.attrs.get("aria-busy"), "true")
        self.assertEqual(parser.attrs.get("title"), "Loading download options...")

        direct_html = template.render(**ctx, direct_download_url="/proxy/video/au1_0_0?dl=1")
        parser_direct = _ButtonAttrParser()
        parser_direct.feed(direct_html)
        self.assertIsNotNone(parser_direct.attrs)
        self.assertNotIn("disabled", parser_direct.attrs)
        self.assertNotIn("aria-busy", parser_direct.attrs)
        self.assertNotIn("title", parser_direct.attrs)

    def test_video_player_macro_emits_bangumi_ep_links_for_paywall_and_avswitch(self):
        helper = TestM3Video()
        helper.setUp()
        tpl = helper.env.from_string(
            "{% from 'macros.html' import video_player with context %}"
            "{{ video_player('BV1xx411c7mD', {'title': 'Ep 1', 'bvid': 'BV1xx411c7mD', 'owner': {'name': 'Bangumi'}}, "
            "0, [{'quality': 80, 'new_description': '1080P'}], paywall=paywall, is_audio=is_audio, ato=ato, ep_id=ep_id) }}"
        )
        bangumi_paywall = tpl.render(paywall=True, is_audio=True, ato=True, ep_id=123456)
        self.assertIn('href="https://www.bilibili.com/bangumi/play/ep123456"', bangumi_paywall)
        self.assertIn('href="/bangumi/play/ep123456?listen=0&ato=1"', bangumi_paywall)

        ugc_paywall = tpl.render(paywall=True, is_audio=True, ato=False, ep_id=None)
        self.assertIn('href="https://www.bilibili.com/video/BV1xx411c7mD"', ugc_paywall)
        self.assertIn('href="/video/BV1xx411c7mD?listen=0"', ugc_paywall)

    def test_watch_titles_unclamped_tags_below_channel_and_player_css_touch_dark_tokens(self):
        video_src = VIDEO_HTML.read_text(encoding="utf-8")
        h1_idx = video_src.index("text-xl md:text-2xl")
        h1_tag = video_src[video_src.rindex("<h1", 0, h1_idx) : video_src.index(">", h1_idx) + 1]
        self.assertIn("wrap-break-word", h1_tag)
        self.assertNotIn("line-clamp-2", h1_tag)

        macros_src = (ROOT / "templates" / "macros.html").read_text(encoding="utf-8")
        audio_h1_idx = macros_src.index("data-audio-title")
        audio_h1_tag = macros_src[macros_src.rindex("<h1", 0, audio_h1_idx) : macros_src.index(">", audio_h1_idx) + 1]
        self.assertNotIn("line-clamp-2", audio_h1_tag)

        helper = TestM3Video()
        helper.setUp()
        template = helper.env.get_template("themes/modern/video.html")
        rendered = template.render(
            vid="BV1test",
            idx=0,
            is_live=False,
            is_audio=False,
            is_progressive_audio=False,
            vinfo={
                "bvid": "BV1test",
                "title": "Very Long Video Title Without Clamping",
                "pic": "",
                "desc": "Desc",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Music",
                "stat": {"view": 123, "like": 45, "coin": 6, "favorite": 7, "share": 8, "danmaku": 9},
                "owner": {"mid": 42, "name": "ChannelNameMarker", "face": ""},
            },
            vset=[{"page": 1, "part": "P1", "cid": 1}],
            vtags=[{"tag_name": f"Tag{i}"} for i in range(12)],
            vrelated=[],
            asset_version="1",
            csp_nonce="nonce",
            locale="en",
            i18n_catalog={},
            vcomments={"page": {"count": 0}, "replies": []},
        )
        likes_pos = rendered.index('title="Likes"')
        channel_pos = rendered.index('href="/space/42"')
        tags_pos = rendered.index("data-video-tags")
        self.assertLess(likes_pos, channel_pos)
        self.assertLess(channel_pos, tags_pos)
        tags_section = rendered[tags_pos : rendered.index("</div>", tags_pos)]
        self.assertIn("Music", tags_section)
        self.assertIn(">Tag0</a>", tags_section)
        self.assertIn(">Tag9</a>", tags_section)
        self.assertNotIn(">Tag10</a>", tags_section)

        css = PLAYER_CSS.read_text(encoding="utf-8")
        self.assertIn("@media (hover: none), (pointer: coarse)", css)
        self.assertIn('[data-danmaku-row] button[data-danmaku-action="copy"]', css)
        self.assertIn('[data-danmaku-row] button[data-danmaku-action="block"]', css)
        self.assertIn("[data-player-drawer],\n[data-mobile-sheet-panel]", css)
        self.assertIn("--md-sys-color-on-surface: #f4f4f5;", css)
        self.assertNotIn("[data-player-drawer] .text-on-surface {", css)

    def test_dash_player_skips_resolving_overlay_and_themes_autoplay_button(self):
        helper = TestM3Video()
        helper.setUp()
        template = helper.env.get_template("themes/modern/components/player_part.html")
        base_ctx = {
            "vid": "BV1dash",
            "idx": 0,
            "vinfo": {"bvid": "BV1dash", "title": "DASH Test", "pic": ""},
            "supported_src": [],
            "is_live": False,
            "is_dash": True,
            "dash_url": "/proxy/dash/BV1dash_0.mpd",
            "subtitles": [],
            "paywall": False,
            "is_audio": False,
            "download_options": None,
            "is_progressive_audio": False,
            "ato": False,
            "ep_id": None,
            "csp_nonce": "nonce",
        }
        rendered_dash = template.render(**base_ctx)
        self.assertNotIn("Resolving video URL...", rendered_dash)
        self.assertIn('data-dash-url="/proxy/dash/BV1dash_0.mpd"', rendered_dash)
        autoplay_pos = rendered_dash.index('id="autoplay-overlay"')
        autoplay_tag = rendered_dash[autoplay_pos : rendered_dash.index(">", autoplay_pos)]
        self.assertIn("bg-black/40", autoplay_tag)

        rendered_audio = template.render(**dict(base_ctx, is_audio=True))
        self.assertNotIn("Resolving video URL...", rendered_audio)
        audio_autoplay_pos = rendered_audio.index('id="autoplay-overlay"')
        audio_autoplay_tag = rendered_audio[audio_autoplay_pos : rendered_audio.index(">", audio_autoplay_pos)]
        self.assertIn("bg-surface/65 dark:bg-black/60", audio_autoplay_tag)

        rendered_unresolved = template.render(**dict(base_ctx, is_dash=False, dash_url=""))
        self.assertIn("Resolving video URL...", rendered_unresolved)

        css = PLAYER_CSS.read_text(encoding="utf-8")
        btn_start = css.index("#autoplay-unlock-btn {")
        btn_end = css.index("}", btn_start)
        btn_block = css[btn_start : btn_end + 1]
        self.assertNotIn("!important", btn_block)
        self.assertIn("#autoplay-unlock-btn:hover {", css)
        self.assertIn('[data-audio-mode="true"] #autoplay-unlock-btn {', css)
        self.assertIn('.dark [data-audio-mode="true"] #autoplay-unlock-btn {', css)


class TestDateFilterUndefined(unittest.TestCase):
    def test_date_filter_handles_undefined_bool_and_invalid_inputs(self):
        from jinja2 import ChainableUndefined, StrictUndefined, Undefined
        from miku.app import app

        date_flt = app.jinja_env.filters["date"]
        for val in (
            Undefined(name="pubdate"),
            StrictUndefined(name="pubdate"),
            ChainableUndefined(name="pubdate"),
            True,
            False,
            None,
            "",
            0,
            "not-a-ts",
            float("inf"),
            float("nan"),
        ):
            with self.subTest(val=val):
                self.assertEqual(date_flt(val), "")

        self.assertRegex(date_flt(1600000000), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

    def test_video_and_read_templates_render_without_pubdate_or_publish_time(self):
        from miku.app import app

        helper = TestM3Video()
        helper.setUp()
        helper.env.filters["date"] = app.jinja_env.filters["date"]

        video_tpl = helper.env.get_template("themes/modern/video.html")
        video_html = video_tpl.render(
            vid="BV1missingdate",
            vinfo={
                "bvid": "BV1missingdate",
                "title": "No Pubdate Video",
                "pic": "",
                "desc": "Desc",
                "tid": 1,
                "tname": "Music",
                "stat": {"view": 10, "like": 1, "coin": 0, "favorite": 0, "share": 0},
                "owner": {"mid": 1, "name": "Up", "face": ""},
            },
            vset=[{"page": 1, "part": "P1"}],
            idx=0,
            is_live=False,
            is_audio=False,
            is_progressive_audio=False,
            supported_src=[],
            vtags=[],
            vrelated=[],
            ato=False,
            site_allow_download=False,
            csrf_token="tok",
            asset_version="1",
            i18n_catalog={},
            locale="en",
            csp_nonce="nonce",
            vcomments={"page": {"count": 0}, "replies": []},
        )
        self.assertIn("No Pubdate Video", video_html)

        read_tpl = helper.env.get_template("themes/modern/read.html")
        read_html = read_tpl.render(
            cvid=12345,
            arinfo={
                "title": "No Publish Time Article",
                "author": {"mid": 1, "name": "Author", "face": ""},
                "stats": {"view": 5, "like": 1, "reply": 0},
                "banner_url": "",
                "image_urls": [],
            },
            article_content="<p>Hello</p>",
            arcomments={"page": {"count": 0}, "replies": []},
            csrf_token="tok",
            asset_version="1",
            i18n_catalog={},
            locale="en",
            csp_nonce="nonce",
        )
        self.assertIn("No Publish Time Article", read_html)
