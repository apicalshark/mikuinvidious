# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import miku.media.extra as extra
from miku.core.url_signing import sign_pic_target


class TestArticleExtra(unittest.IsolatedAsyncioTestCase):
    def test_opus_initial_state_escapes_html_and_sanitizes_lang_and_color(self):
        state = {
            "detail": {
                "modules": [
                    {
                        "module_type": "MODULE_TYPE_CONTENT",
                        "module_content": {
                            "paragraphs": [
                                {
                                    "para_type": 1,
                                    "text": {
                                        "nodes": [
                                            {
                                                "rich": {
                                                    "text": '<img src=x onerror="alert(1)">',
                                                    "jump_url": 'https://example.com/?a=1" onclick="alert(1)',
                                                    "emoji": {"icon_url": "https://i0.hdslb.com/bfs/emote/test.png"},
                                                }
                                            },
                                            {
                                                "word": {
                                                    "words": "<script>bad()</script>",
                                                    "style": {"color": "red; background:url(https://evil)"},
                                                }
                                            },
                                            {
                                                "word": {
                                                    "words": "safe-color",
                                                    "style": {"color": "#112233"},
                                                }
                                            },
                                        ]
                                    },
                                },
                                {
                                    "para_type": 7,
                                    "code": {
                                        "lang": 'python" onclick="alert(1)',
                                        "content": "<script>alert(1)</script>",
                                    },
                                },
                            ]
                        },
                    }
                ]
            }
        }
        raw_html = f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>"
        rendered = extra.article_to_html(raw_html)

        self.assertNotIn("<script", rendered)
        self.assertNotIn("<img src=x", rendered)
        self.assertNotIn('onclick="alert', rendered)
        self.assertNotIn("background:url", rendered)
        self.assertIn('alt="&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"', rendered)
        self.assertIn("language-text", rendered)
        self.assertIn("#112233", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)

    def test_opus_colors_empty_paragraphs_dividers_and_metadata(self):
        state = {
            "detail": {
                "modules": [
                    {
                        "module_type": "MODULE_TYPE_TOP",
                        "module_top": {
                            "display": {
                                "album": {
                                    "pics": [
                                        {
                                            "url": "https://i0.hdslb.com/bfs/article/cover.png",
                                            "width": 640,
                                            "height": 188,
                                        }
                                    ]
                                }
                            }
                        },
                    },
                    {
                        "module_type": "MODULE_TYPE_TITLE",
                        "module_title": {"text": "Test Article"},
                    },
                    {
                        "module_type": "MODULE_TYPE_CONTENT",
                        "module_content": {
                            "paragraphs": [
                                {
                                    "para_type": 1,
                                    "align": 1,
                                    "text": {
                                        "nodes": [
                                            {
                                                "type": "TEXT_NODE_TYPE_WORD",
                                                "word": {
                                                    "words": "Colorful Bold",
                                                    "color": "var(--Cy4, #4FD3D1)",
                                                    "style": {"bold": True},
                                                },
                                            }
                                        ]
                                    },
                                },
                                {
                                    "para_type": 1,
                                    "text": {
                                        "nodes": [
                                            {
                                                "type": "TEXT_NODE_TYPE_WORD",
                                                "word": {"words": "\n", "color": ""},
                                            }
                                        ]
                                    },
                                },
                                {
                                    "para_type": 2,
                                    "pic": {
                                        "pics": [
                                            {
                                                "url": "http://i0.hdslb.com/bfs/article/poster.jpg",
                                                "width": 500,
                                                "height": 707,
                                            }
                                        ]
                                    },
                                },
                                {
                                    "para_type": 2,
                                    "pic": {
                                        "pics": [
                                            {
                                                "url": "http://i0.hdslb.com/bfs/article/divider.png",
                                                "width": 124,
                                                "height": 32,
                                            }
                                        ]
                                    },
                                },
                            ]
                        },
                    },
                    {
                        "module_type": "MODULE_TYPE_EXTEND",
                        "module_extend": {
                            "items": [
                                {"text": "Miku"},
                                {"text": "LIVE"},
                                {"text": "Miku"},
                            ]
                        },
                    },
                    {
                        "module_type": "MODULE_TYPE_COPYRIGHT",
                        "module_copyright": {
                            "left_text": "Original content",
                            "right_text": "cv8036178",
                        },
                    },
                ]
            }
        }
        raw_html = f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>"
        rendered = extra.article_to_html(raw_html)
        info = extra.get_article_info(raw_html)

        self.assertIn('style="color:#4FD3D1"', rendered.replace(" ", ""))
        self.assertIn('<strong><span style="color:#4FD3D1">Colorful Bold</span></strong>', rendered)
        self.assertIn('style="text-align:center"', rendered.replace(" ", ""))
        self.assertIn("<p><br>", rendered)
        self.assertIn(f'src="{sign_pic_target("i0.hdslb.com/bfs/article/poster.jpg")}"', rendered)
        self.assertIn('width="500"', rendered)
        self.assertIn('class="mx-auto rounded-xl"', rendered)
        self.assertIn(f'src="{sign_pic_target("i0.hdslb.com/bfs/article/divider.png")}"', rendered)
        self.assertIn('width="124"', rendered)
        self.assertIn('class="mx-auto"', rendered)

        self.assertEqual(info["covers"], [sign_pic_target("i0.hdslb.com/bfs/article/cover.png")])
        self.assertEqual(info["tags"], ["Miku", "LIVE"])
        self.assertEqual(
            info["copyright"],
            {"left_text": "Original content", "right_text": "cv8036178"},
        )

    def test_legacy_article_holder_preserves_empty_paragraph_and_var_color(self):
        raw_html = (
            '<div id="read-article-holder">'
            '<p><span style="background-color: #fff; color: var(--Ma3, #F7AEEB);">Hi</span></p>'
            "<p>\n</p>"
            '<img data-src="//i0.hdslb.com/bfs/article/div.png" width="124" height="32">'
            "</div>"
        )
        rendered = extra.article_to_html(raw_html)
        self.assertIn("color:#F7AEEB", rendered.replace(" ", ""))
        self.assertIn("<p><br>", rendered)
        self.assertIn('class="mx-auto"', rendered)
        self.assertNotIn("rounded-xl", rendered)

    def test_merge_article_viewinfo_cover_fallback(self):
        arinfo = {"title": "", "stats": {"view": 0}, "covers": []}
        extra.merge_article_viewinfo(
            arinfo,
            {
                "title": "Legacy Title",
                "stats": {"view": 99},
                "banner_url": "https://i0.hdslb.com/bfs/article/banner.jpg",
            },
        )
        self.assertEqual(arinfo["title"], "Legacy Title")
        self.assertEqual(arinfo["stats"]["view"], 99)
        self.assertEqual(arinfo["covers"], [sign_pic_target("i0.hdslb.com/bfs/article/banner.jpg")])

    async def test_article_to_any_pandoc_timeout_terminates_and_returns_empty(self):
        fake_proc = MagicMock()
        fake_proc.returncode = None
        fake_proc.terminate = MagicMock()
        fake_proc.kill = MagicMock()
        fake_proc.wait = AsyncMock(return_value=-15)

        async def slow_communicate(input=None):
            await asyncio.sleep(5)
            return b"", b""

        fake_proc.communicate = slow_communicate

        with (
            patch.object(extra, "_PANDOC_TIMEOUT", 0.02),
            patch.object(extra.asyncio, "create_subprocess_exec", AsyncMock(return_value=fake_proc)),
        ):
            out = await extra.article_to_any('<div id="read-article-holder"><p>hi</p></div>', "markdown")

        self.assertEqual(out, "")
        fake_proc.terminate.assert_called_once()
        fake_proc.wait.assert_awaited()

    def test_pandoc_format_meta_covers_all_allowed_formats(self):
        for fmt in extra.ALLOWED_PANDOC_FORMATS:
            content_type, ext, is_binary = extra.get_pandoc_format_meta(fmt)
            self.assertTrue(content_type)
            self.assertTrue(ext.isalnum())
            self.assertIsInstance(is_binary, bool)
            if fmt not in {"html", "html5"}:
                self.assertFalse(content_type.lower().startswith("text/html"), f"Unexpected HTML type for {fmt}")
        self.assertEqual(extra.get_pandoc_format_meta("plain"), ("text/plain; charset=utf-8", "txt", False))
        self.assertEqual(extra.get_pandoc_format_meta("markdown"), ("text/markdown; charset=utf-8", "md", False))
        self.assertEqual(extra.get_pandoc_format_meta("html"), ("text/html; charset=utf-8", "html", False))
        self.assertEqual(extra.get_pandoc_format_meta("docx"), ("application/octet-stream", "docx", True))
        self.assertEqual(extra.get_pandoc_format_meta("pdf"), ("application/octet-stream", "pdf", True))
        self.assertEqual(extra.get_pandoc_format_meta("unknown-fmt"), ("application/octet-stream", "bin", True))

    async def test_article_to_any_sanitizes_html_and_handles_binary_and_errors(self):
        html_proc = MagicMock()
        html_proc.returncode = 0
        html_proc.communicate = AsyncMock(
            return_value=(b'<p>ok</p><script>alert(1)</script><iframe src="https://evil"></iframe>', b"")
        )
        with patch.object(extra.asyncio, "create_subprocess_exec", AsyncMock(return_value=html_proc)):
            out_html = await extra.article_to_any('<div id="read-article-holder"><p>ok</p></div>', "html")
            out_html5 = await extra.article_to_any('<div id="read-article-holder"><p>ok</p></div>', "html5")

        self.assertIn("<p>ok</p>", out_html)
        self.assertNotIn("<script", out_html)
        self.assertNotIn("<iframe", out_html)
        self.assertNotIn("<script", out_html5)

        raw_docx = b"PK\x03\x04\xff\xfe\x00binary-docx"
        bin_proc = MagicMock()
        bin_proc.returncode = 0
        bin_proc.communicate = AsyncMock(return_value=(raw_docx, b""))
        with patch.object(extra.asyncio, "create_subprocess_exec", AsyncMock(return_value=bin_proc)):
            out_docx = await extra.article_to_any('<div id="read-article-holder"><p>ok</p></div>', "docx")

        self.assertEqual(out_docx, raw_docx)

        err_proc = MagicMock()
        err_proc.returncode = 1
        err_proc.communicate = AsyncMock(return_value=(b"partial", b"pandoc failed"))
        with patch.object(extra.asyncio, "create_subprocess_exec", AsyncMock(return_value=err_proc)):
            out_err_text = await extra.article_to_any('<div id="read-article-holder"><p>ok</p></div>', "plain")
            out_err_bin = await extra.article_to_any('<div id="read-article-holder"><p>ok</p></div>', "pdf")

        self.assertEqual(out_err_text, "")
        self.assertEqual(out_err_bin, b"")

    async def test_article_to_html_and_pandoc_rewrite_all_image_schemes_and_strip_invalid(self):
        raw_html = (
            '<div id="read-article-holder">'
            '<img src="http://i0.hdslb.com/bfs/article/a.jpg" width="600" height="400">'
            '<img src="https://i0.hdslb.com/bfs/article/b.png">'
            '<img src="//i0.hdslb.com/bfs/article/c.webp">'
            '<img data-src="https://i0.hdslb.com/bfs/article/d.jpg" src="https://evil.example/raw.jpg">'
            '<img data-src="javascript:alert(1)" src="https://i0.hdslb.com/bfs/article/leaked.jpg">'
            '<img src="ftp://files.example.com/pic.png">'
            "</div>"
        )
        rendered = extra.article_to_html(raw_html)
        self.assertIn(sign_pic_target("i0.hdslb.com/bfs/article/a.jpg"), rendered)
        self.assertIn(sign_pic_target("i0.hdslb.com/bfs/article/b.png"), rendered)
        self.assertIn(sign_pic_target("i0.hdslb.com/bfs/article/c.webp"), rendered)
        self.assertIn(sign_pic_target("i0.hdslb.com/bfs/article/d.jpg"), rendered)
        self.assertNotIn("http://i0.hdslb.com", rendered)
        self.assertNotIn("https://i0.hdslb.com", rendered)
        self.assertNotIn("//i0.hdslb.com", rendered)
        self.assertNotIn("evil.example", rendered)
        self.assertNotIn("leaked.jpg", rendered)
        self.assertNotIn("ftp://", rendered)

        captured_inputs = []

        async def fake_communicate(input=None):
            captured_inputs.append(input.decode("utf-8"))
            return b"# ok", b""

        proc = MagicMock()
        proc.returncode = 0
        proc.communicate = AsyncMock(side_effect=fake_communicate)
        with patch.object(extra.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)):
            out = await extra.article_to_any(raw_html, "markdown")

        self.assertEqual(out, "# ok")
        self.assertEqual(len(captured_inputs), 1)
        self.assertNotIn("https://i0.hdslb.com", captured_inputs[0])
        self.assertNotIn("http://i0.hdslb.com", captured_inputs[0])
        self.assertIn("/proxy/pic/", captured_inputs[0])

    def test_opus_handles_null_stat_and_content_lists(self):
        detail = {
            "modules": [
                {
                    "module_type": "MODULE_TYPE_STAT",
                    "module_stat": {
                        "like": None,
                        "coin": {"count": 7},
                        "favorite": None,
                        "forward": "bad",
                        "view": None,
                    },
                },
                {
                    "module_type": "MODULE_TYPE_CONTENT",
                    "module_content": {
                        "paragraphs": None,
                    },
                },
                {
                    "module_type": "MODULE_TYPE_CONTENT",
                    "module_content": {
                        "paragraphs": [
                            None,
                            {"para_type": 1, "text": {"nodes": None}},
                            {"para_type": 1, "text": {"nodes": [None, {"word": {"words": "Safe text"}}]}},
                            {"para_type": 2, "pic": {"pics": None}},
                            {"para_type": 2, "pic": {"pics": [None]}},
                        ]
                    },
                },
            ]
        }
        info = extra.opus_detail_to_arinfo(detail)
        self.assertEqual(info["stats"]["like"], 0)
        self.assertEqual(info["stats"]["coin"], 7)
        self.assertEqual(info["stats"]["favorite"], 0)
        self.assertEqual(info["stats"]["share"], 0)
        self.assertEqual(info["stats"]["view"], 0)

        rendered = extra.opus_modules_to_html(detail["modules"])
        self.assertIn("Safe text", rendered)

    def test_opus_modules_and_api_tolerate_non_dict_fields(self):
        import asyncio
        from unittest.mock import MagicMock, patch

        from miku.api.exceptions import ArgsException
        from miku.api.opus import Opus

        modules = [
            {
                "module_type": "MODULE_TYPE_CONTENT",
                "module_content": {
                    "paragraphs": [
                        {
                            "para_type": 1,
                            "text": {
                                "nodes": [
                                    {"rich": "bad-rich", "word": {"words": "FallbackWord"}},
                                    {"rich": {"text": "[smile]", "emoji": "bad-emoji"}},
                                    {"word": "bad-word"},
                                    {"type": "TEXT_NODE_TYPE_HYPERLINK", "word": {"words": "PlainLink"}, "link": "bad"},
                                ]
                            },
                        },
                        {"para_type": 7, "code": "bad-code"},
                    ]
                },
            }
        ]
        rendered = extra.opus_modules_to_html(modules)
        self.assertIn("FallbackWord", rendered)
        self.assertIn("[smile]", rendered)
        self.assertIn("PlainLink", rendered)
        self.assertIn('<code class="language-text"></code>', rendered)

        async def _check_opus_api():
            for bad_res in (None, "invalid", ["list"]):
                fake_api = MagicMock()
                fake_api.update_params.return_value = fake_api
                fut = asyncio.get_running_loop().create_future()
                fut.set_result(bad_res)
                fake_api.result = fut
                with patch("miku.api.opus.Api", return_value=fake_api):
                    self.assertEqual(await Opus("123").get_info(), {})

            fake_fallback_api = MagicMock()
            fake_fallback_api.update_params.return_value = fake_fallback_api
            fut_fb = asyncio.get_running_loop().create_future()
            fut_fb.set_result({"fallback": {"id": "1"}})
            fake_fallback_api.result = fut_fb
            with patch("miku.api.opus.Api", return_value=fake_fallback_api):
                with self.assertRaises(ArgsException):
                    await Opus("123").get_info()

        asyncio.run(_check_opus_api())

    def test_initial_state_handles_embedded_closing_brace_semicolon_and_malformed_json(self):
        state = {
            "detail": {
                "basic": {"title": "JS Code Article"},
                "modules": [
                    {
                        "module_type": "MODULE_TYPE_CONTENT",
                        "module_content": {
                            "paragraphs": [
                                {
                                    "para_type": 7,
                                    "code": {
                                        "lang": "js",
                                        "content": "const x = {}; const y = {a: 1};",
                                    },
                                }
                            ]
                        },
                    }
                ],
            }
        }
        raw_html = f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};(function(){{}})();</script>"
        info = extra.get_article_info(raw_html)
        rendered = extra.article_to_html(raw_html)
        self.assertEqual(info["title"], "JS Code Article")
        self.assertIn("const x = {}; const y = {a: 1};", rendered)

        malformed = "<script>window.__INITIAL_STATE__ = {broken json;</script>"
        self.assertEqual(extra.get_article_info(malformed)["title"], "")
        self.assertEqual(extra.article_to_html(malformed), "<p>Failed to parse article content.</p>")


if __name__ == "__main__":
    unittest.main()
