# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from unittest.mock import AsyncMock, patch

import miku.ui.filters  # noqa: F401
from miku.core.url_signing import (
    build_signed_pic_url,
    resign_pic_url,
    resign_pic_urls_in_html,
    sign_danmaku_url,
    sign_dash_manifest_url,
    sign_dash_track_url,
    sign_download_ticket,
    sign_pic_target,
    sign_subtitle_list_url,
    sign_subtitle_vtt_url,
    verify_danmaku_sig,
    verify_dash_manifest_sig,
    verify_dash_track_sig,
    verify_download_ticket,
    verify_signed_pic_subpath,
    verify_subtitle_list_sig,
    verify_subtitle_vtt_sig,
)
from miku.media.extra import _proxied_pic_url
from miku.state import app


class TestUrlSigning(unittest.TestCase):
    def test_pic_sign_and_verify_roundtrip(self):
        target = "i0.hdslb.com/bfs/archive/cover.jpg@320w.webp"
        signed = sign_pic_target(target)
        self.assertTrue(signed.startswith("/proxy/pic/s/"))
        self.assertNotIn("?", signed)
        self.assertEqual(verify_signed_pic_subpath(signed[len("/proxy/pic/") :]), target)

        qtarget = "i0.hdslb.com/bfs/pic.jpg?foo=1&bar=2"
        qsigned = sign_pic_target(qtarget)
        path_only, qs = qsigned.split("?", 1)
        subpath = path_only[len("/proxy/pic/") :]
        self.assertEqual(verify_signed_pic_subpath(subpath, qs), "i0.hdslb.com/bfs/pic.jpg")
        self.assertIsNone(verify_signed_pic_subpath(subpath, "foo=2"))
        self.assertIsNone(verify_signed_pic_subpath("i0.hdslb.com/bfs/a.jpg"))

    def test_build_signed_pic_url_normalization_and_secret_rotation(self):
        self.assertEqual(build_signed_pic_url(""), "")
        signed_https = build_signed_pic_url("https://i0.hdslb.com/bfs/a.jpg")
        self.assertEqual(signed_https, build_signed_pic_url("http://i0.hdslb.com/bfs/a.jpg"))
        self.assertEqual(signed_https, build_signed_pic_url("//i0.hdslb.com/bfs/a.jpg"))
        self.assertEqual(signed_https, build_signed_pic_url("i0.hdslb.com/bfs/a.jpg"))
        self.assertEqual(signed_https, build_signed_pic_url("https://i0.hdslb.com/bfs/a.jpg?#frag"))

        orig_key = app.secret_key
        try:
            app.secret_key = "rotated-secret-key-for-test"
            signed_rotated = build_signed_pic_url("https://i0.hdslb.com/bfs/a.jpg")
            self.assertNotEqual(signed_https, signed_rotated)
            self.assertIsNone(verify_signed_pic_subpath(signed_https[len("/proxy/pic/") :]))
            self.assertEqual(
                verify_signed_pic_subpath(signed_rotated[len("/proxy/pic/") :]),
                "i0.hdslb.com/bfs/a.jpg",
            )
            from miku.core.url_signing import _sign_pic_target_cached

            _sign_pic_target_cached.cache_clear()
            first = sign_pic_target("i0.hdslb.com/bfs/lru-hit.jpg")
            second = sign_pic_target("i0.hdslb.com/bfs/lru-hit.jpg")
            self.assertEqual(first, second)
            info = _sign_pic_target_cached.cache_info()
            self.assertEqual(info.misses, 1)
            self.assertEqual(info.hits, 1)
            app.secret_key = "rotated-secret-key-for-test-2"
            third = sign_pic_target("i0.hdslb.com/bfs/lru-hit.jpg")
            self.assertNotEqual(first, third)
            self.assertEqual(_sign_pic_target_cached.cache_info().misses, 2)
        finally:
            app.secret_key = orig_key

    def test_resign_pic_helpers_and_filters(self):
        filter_fn = app.jinja_env.filters["pic"]
        u1 = filter_fn("https://i0.hdslb.com/bfs/face/1.jpg")
        self.assertEqual(verify_signed_pic_subpath(u1[len("/proxy/pic/") :]), "i0.hdslb.com/bfs/face/1.jpg")

        u2 = _proxied_pic_url("https://i0.hdslb.com/bfs/article/2.png?w=600")
        path_only, qs = u2.split("?", 1)
        self.assertEqual(
            verify_signed_pic_subpath(path_only[len("/proxy/pic/") :], qs), "i0.hdslb.com/bfs/article/2.png"
        )

        orig_key = app.secret_key
        try:
            app.secret_key = "old-key"
            stale_img = sign_pic_target("i0.hdslb.com/bfs/article/stale.jpg?w=100")
            stale_cover = sign_pic_target("i0.hdslb.com/bfs/article/cover.jpg")
            html = (
                "<p>hello</p>"
                '<img src="/proxy/pic/i0.hdslb.com/bfs/article/legacy.png" alt="legacy">'
                f'<img src="{stale_img}" alt="stale">'
            )
            app.secret_key = "new-key"
            resigned = resign_pic_urls_in_html(html)
            self.assertIn(f'src="{sign_pic_target("i0.hdslb.com/bfs/article/legacy.png")}"', resigned)
            self.assertIn(f'src="{sign_pic_target("i0.hdslb.com/bfs/article/stale.jpg?w=100")}"', resigned)
            self.assertEqual(resign_pic_url(stale_cover), sign_pic_target("i0.hdslb.com/bfs/article/cover.jpg"))
        finally:
            app.secret_key = orig_key

    def test_danmaku_subtitle_and_dash_signing_and_cross_context_isolation(self):
        dm_url = sign_danmaku_url("BV1xx411c7mD", 2)
        dm_sig = dm_url.split("/")[4]
        self.assertTrue(dm_url.startswith("/res/danmaku/s/"))
        self.assertTrue(dm_url.endswith("/BV1xx411c7mD:2"))
        self.assertTrue(verify_danmaku_sig(dm_sig, "BV1xx411c7mD", 2))
        self.assertFalse(verify_danmaku_sig(dm_sig, "BV1xx411c7mD", 0))
        self.assertFalse(verify_danmaku_sig(None, "BV1xx411c7mD", 2))
        self.assertFalse(verify_subtitle_list_sig(dm_sig, "BV1xx411c7mD", 2))

        sub_list_url = sign_subtitle_list_url("BV1xx411c7mD", 1)
        sub_list_sig = sub_list_url.split("/")[4]
        self.assertTrue(verify_subtitle_list_sig(sub_list_sig, "BV1xx411c7mD", 1))
        self.assertFalse(verify_danmaku_sig(sub_list_sig, "BV1xx411c7mD", 1))

        sub_vtt_url = sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN")
        sub_vtt_sig = sub_vtt_url.split("/")[4]
        self.assertTrue(sub_vtt_url.endswith("/BV1xx411c7mD:0:zh-CN"))
        self.assertTrue(verify_subtitle_vtt_sig(sub_vtt_sig, "BV1xx411c7mD", 0, "zh-CN"))
        self.assertFalse(verify_subtitle_vtt_sig(sub_vtt_sig, "BV1xx411c7mD", 0, "en-US"))

        mpd_url = sign_dash_manifest_url("BV1xx411c7mD", 0)
        mpd_sig = mpd_url.split("/")[4]
        self.assertTrue(mpd_url.startswith("/video/dash/s/"))
        self.assertTrue(mpd_url.endswith("/BV1xx411c7mD/0/manifest.mpd"))
        self.assertTrue(verify_dash_manifest_sig(mpd_sig, "BV1xx411c7mD", 0))
        self.assertFalse(verify_dash_manifest_sig(mpd_sig, "BV1xx411c7mD", 1))
        mpd_audio_url = sign_dash_manifest_url("BV1xx411c7mD", 0, audio_only=True)
        self.assertEqual(mpd_audio_url, f"{mpd_url}?audio_only=1")

        dash_url = sign_dash_track_url("BV1xx411c7mD", 0, "video", 80, 7)
        dash_sig = dash_url.split("/")[4]
        self.assertTrue(dash_url.startswith("/proxy/dash/s/"))
        self.assertTrue(dash_url.endswith("/BV1xx411c7mD/0/video/80/7"))
        self.assertTrue(verify_dash_track_sig(dash_sig, "BV1xx411c7mD", 0, "video", 80, 7))
        self.assertFalse(verify_dash_track_sig(dash_sig, "BV1xx411c7mD", 0, "audio", 80, 7))
        self.assertFalse(verify_dash_track_sig(dash_sig, "BV1xx411c7mD", 0, "video", 64, 7))

    def test_danmaku_and_subtitle_jinja_filters(self):
        dm_filter = app.jinja_env.filters["danmaku_url"]
        sub_filter = app.jinja_env.filters["subtitle_url"]
        self.assertEqual(dm_filter("BV1xx411c7mD:3"), sign_danmaku_url("BV1xx411c7mD", 3))
        self.assertEqual(dm_filter("BV1xx411c7mD"), sign_danmaku_url("BV1xx411c7mD", 0))
        self.assertEqual(sub_filter("BV1xx411c7mD:0:zh-CN"), sign_subtitle_vtt_url("BV1xx411c7mD", 0, "zh-CN"))

    def test_pic_signing_edge_cases(self):
        non_ascii_sig = "é" * 22
        self.assertFalse(verify_danmaku_sig(non_ascii_sig, "BV1xx411c7mD", 0))
        self.assertIsNone(verify_signed_pic_subpath(f"s/{non_ascii_sig}/i0.hdslb.com/bfs/a.jpg"))

        ref_signed = build_signed_pic_url("i0.hdslb.com/bfs/a.jpg?ref=https://www.bilibili.com")
        ref_path, ref_qs = ref_signed.split("?", 1)
        self.assertEqual(verify_signed_pic_subpath(ref_path[len("/proxy/pic/") :], ref_qs), "i0.hdslb.com/bfs/a.jpg")
        self.assertEqual(ref_qs, "ref=https://www.bilibili.com")

        quote_signed = sign_pic_target("i0.hdslb.com/bfs/a.jpg?caption=it's&ok=1")
        quote_path, quote_qs = quote_signed.split("?", 1)
        self.assertEqual(quote_qs, "caption=it%27s&ok=1")
        self.assertEqual(
            verify_signed_pic_subpath(quote_path[len("/proxy/pic/") :], "caption=it%27s&ok=1"),
            "i0.hdslb.com/bfs/a.jpg",
        )

        slash_signed = sign_pic_target("i0.hdslb.com/bfs/a/b.jpg")
        slash_sig = slash_signed.split("/")[4]
        self.assertIsNone(verify_signed_pic_subpath(f"s/{slash_sig}/i0.hdslb.com/bfs/a%2Fb.jpg"))

    def test_download_ticket_signing_and_verification(self):
        exp, sig = sign_download_ticket(
            "BV1xx411c7mD",
            0,
            80,
            mode="video",
            v_cid=13,
            a_qn=30280,
            a_cid=0,
            title="Test: Video Title",
            exp=2000000000,
        )
        self.assertEqual(exp, 2000000000)
        self.assertTrue(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                0,
                80,
                mode="video",
                v_cid=13,
                a_qn=30280,
                a_cid=0,
                title="Test: Video Title",
                now=2000000000,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                0,
                80,
                mode="video",
                v_cid=13,
                a_qn=30280,
                a_cid=0,
                title="Test: Video Title",
                now=2000000001,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                1,
                80,
                mode="video",
                v_cid=13,
                a_qn=30280,
                a_cid=0,
                title="Test: Video Title",
                now=1999999999,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                0,
                112,
                mode="video",
                v_cid=13,
                a_qn=30280,
                a_cid=0,
                title="Test: Video Title",
                now=1999999999,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                0,
                80,
                mode="audio",
                v_cid=13,
                a_qn=30280,
                a_cid=0,
                title="Test: Video Title",
                now=1999999999,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1yy411c7mD",
                0,
                80,
                mode="video",
                v_cid=13,
                a_qn=30280,
                a_cid=0,
                title="Test: Video Title",
                now=1999999999,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp + 60),
                "BV1xx411c7mD",
                0,
                80,
                mode="video",
                v_cid=13,
                a_qn=30280,
                a_cid=0,
                title="Test: Video Title",
                now=2000000001,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                0,
                80,
                mode="video",
                v_cid=7,
                a_qn=30280,
                a_cid=0,
                title="Test: Video Title",
                now=1999999999,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                0,
                80,
                mode="video",
                v_cid=13,
                a_qn=30216,
                a_cid=0,
                title="Test: Video Title",
                now=1999999999,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                0,
                80,
                mode="video",
                v_cid=13,
                a_qn=30280,
                a_cid=1,
                title="Test: Video Title",
                now=1999999999,
            )
        )
        self.assertFalse(
            verify_download_ticket(
                sig,
                str(exp),
                "BV1xx411c7mD",
                0,
                80,
                mode="video",
                v_cid=13,
                a_qn=30280,
                a_cid=0,
                title="Tampered",
                now=1999999999,
            )
        )
        for bad_exp in (None, "", "abc", "-1", "2000000000.5", " 2000000000 ", True, False, -10):
            self.assertFalse(
                verify_download_ticket(
                    sig,
                    bad_exp,
                    "BV1xx411c7mD",
                    0,
                    80,
                    mode="video",
                    v_cid=13,
                    a_qn=30280,
                    a_cid=0,
                    title="Test: Video Title",
                    now=1999999999,
                )
            )

        empty_exp, empty_sig = sign_download_ticket("BV1xx411c7mD", 0, 80, title="", exp=2000000000)
        self.assertTrue(
            verify_download_ticket(empty_sig, str(empty_exp), "BV1xx411c7mD", 0, 80, title=None, now=1999999999)
        )
        self.assertFalse(verify_download_ticket(None, str(empty_exp), "BV1xx411c7mD", 0, 80, now=1999999999))


class TestSpaceArticleCacheResign(unittest.IsolatedAsyncioTestCase):
    async def test_read_view_resigns_cached_article_images_after_key_rotation(self):
        from miku.views.space import read_view

        orig_key = app.secret_key
        try:
            app.secret_key = "key-before-restart"
            stale_src = sign_pic_target("i0.hdslb.com/bfs/article/cached.jpg")
            stale_cover = sign_pic_target("i0.hdslb.com/bfs/article/cover.jpg")
            cached_payload = {
                "arinfo": {"title": "Test", "author": {"mid": 1, "name": "up", "face": ""}, "covers": [stale_cover]},
                "content": f'<p>text</p><img src="{stale_src}">',
            }
            app.secret_key = "key-after-restart"
            expected_src = sign_pic_target("i0.hdslb.com/bfs/article/cached.jpg")
            expected_cover = sign_pic_target("i0.hdslb.com/bfs/article/cover.jpg")

            rendered_arinfo = {}

            async def fake_render(_tpl, **kw):
                rendered_arinfo.update(kw["arinfo"])
                return kw["article_content"]

            with (
                patch("miku.views.space.cache_minutes", return_value=30),
                patch("miku.views.space.cache_get", new=AsyncMock(return_value=cached_payload)),
                patch("miku.views.space._get_anonymous_cookies", new=AsyncMock(return_value={})),
                patch("miku.views.space.render_template_with_theme", new=AsyncMock(side_effect=fake_render)),
                patch(
                    "miku.views.space._fetch_article_comments",
                    new=AsyncMock(return_value=({}, "123", 12, False, False)),
                ),
            ):
                async with app.test_request_context("/read/cv123"):
                    resp = await read_view("cv123")
            body = await resp.get_data(as_text=True)
            self.assertIn(expected_src, body)
            self.assertNotIn(stale_src, body)
            self.assertEqual(rendered_arinfo["covers"], [expected_cover])
        finally:
            app.secret_key = orig_key

    async def test_signing_key_fingerprint_and_read_view_skip_resign_on_match(self):
        import miku.core.url_signing as url_signing
        from miku.core.url_signing import get_signing_key_fingerprint
        from miku.views.space import read_view

        orig_key = app.secret_key
        try:
            app.secret_key = "fp-secret-one"
            fp1 = get_signing_key_fingerprint()
            self.assertIsInstance(fp1, str)
            self.assertTrue(fp1)
            self.assertNotIn("fp-secret-one", fp1)

            with patch.object(url_signing.hmac, "new", side_effect=AssertionError("fingerprint should be cached")):
                self.assertEqual(get_signing_key_fingerprint(), fp1)

            signed_src = sign_pic_target("i0.hdslb.com/bfs/article/cached.jpg")
            signed_cover = sign_pic_target("i0.hdslb.com/bfs/article/cover.jpg")
            cached_payload = {
                "arinfo": {"title": "Test", "author": {"mid": 1, "name": "up", "face": ""}, "covers": [signed_cover]},
                "content": f'<p>text</p><img src="{signed_src}">',
                "sig_key_fp": fp1,
            }

            async def fake_render(_tpl, **kw):
                return kw["article_content"]

            with (
                patch("miku.views.space.cache_minutes", return_value=30),
                patch("miku.views.space.cache_get", new=AsyncMock(return_value=cached_payload)),
                patch("miku.views.space._get_anonymous_cookies", new=AsyncMock(return_value={})),
                patch("miku.views.space.render_template_with_theme", new=AsyncMock(side_effect=fake_render)),
                patch(
                    "miku.views.space._fetch_article_comments",
                    new=AsyncMock(return_value=({}, "123", 12, False, False)),
                ),
                patch("miku.views.space.resign_pic_url", side_effect=AssertionError("should skip cover resign")),
                patch(
                    "miku.views.space.resign_pic_urls_in_html", side_effect=AssertionError("should skip html resign")
                ),
            ):
                async with app.test_request_context("/read/cv123"):
                    resp = await read_view("cv123")
            body = await resp.get_data(as_text=True)
            self.assertIn(signed_src, body)

            # Rotating secret key updates fingerprint and triggers re-signing
            app.secret_key = "fp-secret-two"
            fp2 = get_signing_key_fingerprint()
            self.assertNotEqual(fp1, fp2)
            expected_src = sign_pic_target("i0.hdslb.com/bfs/article/cached.jpg")
            with (
                patch("miku.views.space.cache_minutes", return_value=30),
                patch("miku.views.space.cache_get", new=AsyncMock(return_value=cached_payload)),
                patch("miku.views.space._get_anonymous_cookies", new=AsyncMock(return_value={})),
                patch("miku.views.space.render_template_with_theme", new=AsyncMock(side_effect=fake_render)),
                patch(
                    "miku.views.space._fetch_article_comments",
                    new=AsyncMock(return_value=({}, "123", 12, False, False)),
                ),
            ):
                async with app.test_request_context("/read/cv123"):
                    resp_rot = await read_view("cv123")
            body_rot = await resp_rot.get_data(as_text=True)
            self.assertIn(expected_src, body_rot)
            self.assertNotIn(signed_src, body_rot)
        finally:
            app.secret_key = orig_key


class TestNamedPicResizeFilters(unittest.TestCase):
    def test_append_bili_resize_suffix_safety_and_query_handling(self):
        from miku.ui.filters import _append_bili_resize_suffix

        self.assertEqual(
            _append_bili_resize_suffix("https://i0.hdslb.com/bfs/archive/a.jpg", "@360w_480h_1c.webp"),
            "https://i0.hdslb.com/bfs/archive/a.jpg@360w_480h_1c.webp",
        )
        self.assertEqual(
            _append_bili_resize_suffix("https://i0.hdslb.com/bfs/archive/a.jpg?x=1#frag", "@192w.webp"),
            "https://i0.hdslb.com/bfs/archive/a.jpg@192w.webp?x=1#frag",
        )
        self.assertEqual(
            _append_bili_resize_suffix("//i0.hdslb.com/bfs/face/u.jpg", "@160w_160h_1c.webp"),
            "//i0.hdslb.com/bfs/face/u.jpg@160w_160h_1c.webp",
        )
        # Skip already-resized, GIF, empty, or non-allowed host URLs
        self.assertEqual(
            _append_bili_resize_suffix("https://i0.hdslb.com/bfs/archive/a.jpg@320w.webp", "@192w.webp"),
            "https://i0.hdslb.com/bfs/archive/a.jpg@320w.webp",
        )
        self.assertEqual(
            _append_bili_resize_suffix("https://i0.hdslb.com/bfs/archive/anim.GIF", "@192w.webp"),
            "https://i0.hdslb.com/bfs/archive/anim.GIF",
        )
        self.assertEqual(_append_bili_resize_suffix("", "@192w.webp"), "")
        self.assertEqual(
            _append_bili_resize_suffix("https://example.com/evil.jpg", "@192w.webp"),
            "https://example.com/evil.jpg",
        )

    def test_named_filters_registered_and_sign_resized_urls(self):
        import miku.app  # noqa: F401
        from miku.state import app

        url = "https://i0.hdslb.com/bfs/archive/poster.jpg"
        for name, expected_suffix in (
            ("pic_poster", "@360w_480h_1c.webp"),
            ("pic_thumb_sm", "@192w.webp"),
            ("pic_avatar", "@160w_160h_1c.webp"),
            ("pic_pendant", "@144w_144h.webp"),
            ("pic_backdrop", "@160w.webp"),
        ):
            with self.subTest(filter_name=name):
                fn = app.jinja_env.filters[name]
                signed = fn(url)
                self.assertEqual(signed, build_signed_pic_url(url + expected_suffix))
        # Bare |pic stays unresized
        self.assertEqual(app.jinja_env.filters["pic"](url), build_signed_pic_url(url))

    def test_templates_use_named_resize_filters_and_preserve_bare_pic_for_meta_and_poster(self):
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        bangumi_index = (root / "templates/themes/modern/bangumi_index.html").read_text(encoding="utf-8")
        search_user = (root / "templates/themes/modern/search_user.html").read_text(encoding="utf-8")
        user_meta = (root / "templates/themes/modern/components/user_meta.html").read_text(encoding="utf-8")
        video_html = (root / "templates/themes/modern/video.html").read_text(encoding="utf-8")
        macros_html = (root / "templates/macros.html").read_text(encoding="utf-8")

        self.assertIn("b['cover']|pic_poster", bangumi_index)
        self.assertIn("u['upic']|pic_avatar", search_user)
        self.assertIn('decoding="async"', search_user)
        self.assertIn("loading=", search_user)
        self.assertIn("pendant_url|pic_pendant", user_meta)
        self.assertIn("_bs_cover|pic_thumb_sm", video_html)
        self.assertIn('property="og:image" content="{{ vinfo[\'pic\']|pic }}"', video_html)
        self.assertIn("_cover_raw|pic_backdrop", macros_html)
        self.assertIn("_cover_raw|pic_thumb_sm", macros_html)
        self.assertIn("poster=\"{{ vinfo['pic']|pic_resized(960) }}\"", macros_html)

    def test_pic_resized_filter_variants_and_safety(self):
        import miku.app  # noqa: F401
        from miku.state import app

        pic_resized = app.jinja_env.filters["pic_resized"]
        url = "https://i0.hdslb.com/bfs/archive/card.jpg"
        self.assertEqual(pic_resized(url, 320), build_signed_pic_url(url + "@320w.webp"))
        self.assertEqual(pic_resized(url, 320, 180), build_signed_pic_url(url + "@320w_180h.webp"))
        self.assertEqual(pic_resized(url, 320, 180, True), build_signed_pic_url(url + "@320w_180h_1c.webp"))
        self.assertEqual(pic_resized(url, 0), build_signed_pic_url(url))
        self.assertEqual(
            pic_resized("https://example.com/a.jpg", 320), build_signed_pic_url("https://example.com/a.jpg")
        )

    def test_proxy_aware_resize_filters_unwrap_and_never_double_sign(self):
        import miku.app  # noqa: F401
        from miku.state import app

        pic_avatar = app.jinja_env.filters["pic_avatar"]
        pic_thumb_sm = app.jinja_env.filters["pic_thumb_sm"]

        raw_url = "https://i0.hdslb.com/bfs/article/cover.jpg"
        signed_url = build_signed_pic_url(raw_url)
        unsigned_proxy = "/proxy/pic/i0.hdslb.com/bfs/article/cover.jpg"

        expected_avatar = build_signed_pic_url(raw_url + "@160w_160h_1c.webp")
        expected_thumb = build_signed_pic_url(raw_url + "@192w.webp")

        self.assertEqual(pic_avatar(signed_url), expected_avatar)
        self.assertEqual(pic_avatar(unsigned_proxy), expected_avatar)
        self.assertEqual(pic_thumb_sm(signed_url), expected_thumb)
        self.assertNotIn("/proxy/pic/s/", expected_avatar.split("/proxy/pic/s/", 1)[1])

        # Already resized signed proxy URL stays idempotent
        self.assertEqual(pic_avatar(expected_avatar), expected_avatar)

        # GIF signed proxy URL is not resized
        gif_signed = build_signed_pic_url("https://i0.hdslb.com/bfs/article/anim.gif")
        self.assertEqual(pic_avatar(gif_signed), gif_signed)

        # Disallowed host inside proxy URL is preserved without resizing or double-signing
        disallowed_proxy = "/proxy/pic/example.com/evil.jpg"
        self.assertEqual(pic_avatar(disallowed_proxy), disallowed_proxy)

    def test_resize_filters_resign_allowed_proxy_urls_on_noop_and_key_rotation(self):
        import miku.app  # noqa: F401
        from miku.core.url_signing import verify_signed_pic_subpath
        from miku.state import app

        pic_avatar = app.jinja_env.filters["pic_avatar"]

        gif_unsigned = "/proxy/pic/i0.hdslb.com/bfs/article/anim.gif?x=1"
        resized_unsigned = "/proxy/pic/i0.hdslb.com/bfs/article/cover.jpg@160w_160h_1c.webp?q=2"

        def _verify_pic_url(url: str) -> bool:
            path, _, qs = url.removeprefix("/proxy/pic/").partition("?")
            return verify_signed_pic_subpath(path, qs) is not None

        gif_out = pic_avatar(gif_unsigned)
        resized_out = pic_avatar(resized_unsigned)
        self.assertTrue(gif_out.startswith("/proxy/pic/s/"))
        self.assertTrue(resized_out.startswith("/proxy/pic/s/"))
        self.assertTrue(_verify_pic_url(gif_out))
        self.assertTrue(_verify_pic_url(resized_out))
        self.assertIn("x=1", gif_out)
        self.assertIn("q=2", resized_out)

        orig_key = app.secret_key
        try:
            app.secret_key = "old-secret-key-for-rotation-test"
            old_gif = build_signed_pic_url("https://i0.hdslb.com/bfs/article/anim.gif")
            old_resized = build_signed_pic_url("https://i0.hdslb.com/bfs/article/cover.jpg@160w_160h_1c.webp")

            app.secret_key = "new-secret-key-for-rotation-test"
            self.assertFalse(_verify_pic_url(old_gif))
            self.assertFalse(_verify_pic_url(old_resized))

            rotated_gif = pic_avatar(old_gif)
            rotated_resized = pic_avatar(old_resized)
            self.assertTrue(_verify_pic_url(rotated_gif))
            self.assertTrue(_verify_pic_url(rotated_resized))
        finally:
            app.secret_key = orig_key

    def test_non_string_pic_urls_return_empty_string(self):
        from jinja2 import StrictUndefined, Undefined
        from miku.core.url_signing import resign_pic_url

        bad_values = [None, "", 123, ["https://i0.hdslb.com/a.jpg"], {"url": "x"}, True, Undefined(name="cover")]
        for val in bad_values:
            with self.subTest(val=val):
                self.assertEqual(build_signed_pic_url(val), "")
                self.assertEqual(sign_pic_target(val), "")
                self.assertEqual(resign_pic_url(val), "")
                for flt in ("pic", "pic_poster", "pic_thumb_sm", "pic_avatar", "pic_pendant", "pic_backdrop"):
                    self.assertEqual(app.jinja_env.filters[flt](val), "")
                self.assertEqual(app.jinja_env.filters["pic_resized"](val, 200), "")

        strict_undef = StrictUndefined(name="cover")
        self.assertEqual(build_signed_pic_url(strict_undef), "")
        self.assertEqual(app.jinja_env.filters["pic_poster"](strict_undef), "")


if __name__ == "__main__":
    unittest.main()
