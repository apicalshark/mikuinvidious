# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME_HTML = ROOT / "templates" / "themes" / "modern" / "home.html"
BASE_HTML = ROOT / "templates" / "themes" / "modern" / "base.html"
THEMES_JS = ROOT / "static" / "themes" / "modern" / "js" / "themes.js"
TAILWIND_CSS = ROOT / "static" / "themes" / "modern" / "css" / "tailwind-input.css"


class TestM3Home(unittest.TestCase):
    def test_home_page_renders_m3_cards(self):
        html = HOME_HTML.read_text(encoding="utf-8")
        self.assertIn("bg-surface-container-low", html)
        self.assertIn("m3_card", html)

    def test_home_page_renders_welcome_card_without_tip_bar(self):
        html = HOME_HTML.read_text(encoding="utf-8")
        self.assertIn(
            '<div class="mb-10 p-6 md:p-8 bg-surface-container-low text-on-surface rounded-3xl shadow-xs">',
            html,
        )
        self.assertIn("Hey, this is MikuInvidious!", html)
        self.assertIn("MikuInvidious is a free Bilibili frontend.", html)
        self.assertIn("www.bilibili.com", html)
        self.assertIn("space.bilibili.com", html)
        self.assertIn("/space/", html)
        self.assertNotIn('id="home_tip_bar"', html)
        self.assertNotIn('id="home_tip_dismiss"', html)

        base_html = BASE_HTML.read_text(encoding="utf-8")
        self.assertNotIn("miku_home_tip_dismissed", base_html)
        self.assertNotIn("home-tip-dismissed", base_html)

        themes_js = THEMES_JS.read_text(encoding="utf-8")
        self.assertNotIn("initHomeTipBar", themes_js)
        self.assertNotIn("miku_home_tip_dismissed", themes_js)

        tailwind_css = TAILWIND_CSS.read_text(encoding="utf-8")
        self.assertNotIn("home-tip-dismissed", tailwind_css)
        self.assertNotIn("home_tip_bar", tailwind_css)
