# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent


class TestM3Views(unittest.TestCase):
    def setUp(self):
        self.env = Environment(loader=FileSystemLoader("templates"))
        self.env.globals["_"] = lambda s: s
        self.env.filters["pic"] = lambda s: s
        self.env.filters["date"] = lambda s: s
        self.env.filters["intsep"] = lambda s: str(s)
        self.env.filters["secdur"] = lambda s: str(s)
        self.env.filters["format_desc"] = lambda s: s
        self.env.filters["reply_content"] = lambda s: s
        self.env.filters["reply_pictures"] = lambda s: []
        self.env.filters["ugc_season"] = lambda s: None

    def test_all_secondary_templates_compile(self):
        templates = [
            "themes/modern/space.html",
            "themes/modern/bangumi_index.html",
            "themes/modern/bangumi_view.html",
            "themes/modern/search.html",
            "themes/modern/search_article.html",
            "themes/modern/search_user.html",
            "themes/modern/convert.html",
        ]
        for t in templates:
            tmpl = self.env.get_template(t)
            self.assertIsNotNone(tmpl)

    def test_secondary_views_contain_m3_surface_container(self):
        for name in [
            "space.html",
            "bangumi_index.html",
            "bangumi_view.html",
            "search.html",
            "search_article.html",
            "search_user.html",
            "author.html",
            "read.html",
            "error.html",
            "convert.html",
        ]:
            path = ROOT / "templates" / "themes" / "modern" / name
            html = path.read_text(encoding="utf-8")
            self.assertIn("surface-container", html, f"{name} lacks M3 surface-container tokens")

    def test_modern_card_templates_use_surface_container_low(self):
        migrated_templates = [
            "video.html",
            "search_article.html",
            "search_user.html",
            "author.html",
            "read.html",
            "bangumi_view.html",
            "error.html",
        ]
        legacy_card_classes = (
            "bg-surface dark:bg-background",
            "bg-surface dark:bg-surface-variant/20",
            "bg-surface dark:bg-surface-variant/10",
            "hover:bg-surface-variant/30",
        )
        for name in migrated_templates:
            path = ROOT / "templates" / "themes" / "modern" / name
            html = path.read_text(encoding="utf-8")
            self.assertIn("bg-surface-container-low", html, f"{name} missing bg-surface-container-low")
            for legacy in legacy_card_classes:
                self.assertNotIn(legacy, html, f"{name} still contains legacy class {legacy!r}")
        for name in ["search_article.html", "search_user.html", "bangumi_view.html"]:
            html = (ROOT / "templates" / "themes" / "modern" / name).read_text(encoding="utf-8")
            self.assertNotIn("bg-surface-variant/10", html, f"{name} still contains bg-surface-variant/10")
            self.assertIn("hover:bg-surface-container", html, f"{name} missing hover:bg-surface-container")
        bangumi_html = (ROOT / "templates" / "themes" / "modern" / "bangumi_view.html").read_text(encoding="utf-8")
        self.assertNotIn("hover:bg-surface-variant/20", bangumi_html)
        author_html = (ROOT / "templates" / "themes" / "modern" / "author.html").read_text(encoding="utf-8")
        self.assertIn("hover:bg-surface-container", author_html, "author.html missing hover:bg-surface-container")

    def test_search_category_and_sort_unified_across_types(self):
        for name in ["search.html", "search_article.html", "search_user.html"]:
            path = ROOT / "templates" / "themes" / "modern" / name
            html = path.read_text(encoding="utf-8")
            self.assertIn("&t=live", html, f"{name} is missing Live category button")
            self.assertIn("&t=video", html, f"{name} is missing Videos category button")
            self.assertIn("&t=article", html, f"{name} is missing Articles category button")
            self.assertIn("&t=user", html, f"{name} is missing Creators category button")
            self.assertIn("rounded-full!", html, f"{name} does not use unified rounded-full! button style")
