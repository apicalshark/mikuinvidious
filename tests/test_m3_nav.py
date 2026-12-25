# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from bs4 import BeautifulSoup
from template_test_helpers import create_template_env

ROOT = Path(__file__).resolve().parent.parent
BASE_HTML = ROOT / "templates" / "themes" / "modern" / "base.html"
TAILWIND_INPUT_CSS = ROOT / "static" / "themes" / "modern" / "css" / "tailwind-input.css"
MAIN_CSS = ROOT / "static" / "themes" / "modern" / "css" / "main.css"
PLAYER_CSS = ROOT / "static" / "themes" / "modern" / "css" / "player.css"
THEMES_JS = ROOT / "static" / "themes" / "modern" / "js" / "themes.js"


class TestM3Nav(unittest.TestCase):
    def test_nav_mobile_elements(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertNotIn('id="m3-bottom-nav"', html)

        mobile_nav_match = re.search(
            r'<nav[^>]*aria-label="\{\{\s*_?\(\'Mobile navigation\'\)\s*\}\}"[^>]*>(.*?)</nav>',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(mobile_nav_match, "Mobile navigation <nav> not found")
        mobile_nav = mobile_nav_match.group(1)

        self.assertIn('id="mobile_search_btn"', mobile_nav)
        self.assertIn('id="mobile_nav_more_btn"', mobile_nav)
        self.assertIn('popovertarget="mobile_nav_menu"', mobile_nav)
        self.assertIn('aria-haspopup="true"', mobile_nav)
        self.assertIn('aria-expanded="false"', mobile_nav)
        self.assertIn('aria-controls="mobile_nav_menu"', mobile_nav)

        self.assertNotIn('href="/live"', mobile_nav)
        self.assertNotIn('href="/bangumi"', mobile_nav)
        self.assertNotIn('href="/history"', mobile_nav)
        self.assertNotIn('id="toggle_theme_mobile"', mobile_nav)
        self.assertNotIn('id="mobile_lang_btn"', mobile_nav)
        self.assertNotIn('href="/preferences"', mobile_nav)

    def test_mobile_overflow_menu_contains_secondary_items(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        menu_match = re.search(
            r'<div\s+id="mobile_nav_menu"([^>]*)>(.*?)<!-- Native HTML Popover Language Menu -->',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(menu_match, "#mobile_nav_menu popover not found")
        menu_attrs = menu_match.group(1)
        menu_body = menu_match.group(2)

        self.assertIn('popover="auto"', menu_attrs)
        self.assertIn("min-w-52", menu_attrs)

        self.assertNotIn('href="/live"', menu_body)
        self.assertIn('href="/bangumi"', menu_body)
        self.assertIn('href="/history"', menu_body)
        self.assertIn('aria-current="page"', menu_body)
        self.assertIn('id="mobile-queue-btn"', menu_body)
        self.assertIn('popovertarget="global-queue-popover"', menu_body)
        self.assertIn('id="mobile-queue-badge"', menu_body)
        self.assertIn('id="toggle_theme_mobile"', menu_body)
        self.assertIn('id="mobile_lang_btn"', menu_body)
        self.assertIn('popovertarget="lang_menu"', menu_body)
        self.assertIn('href="/preferences"', menu_body)

        theme_btn_match = re.search(
            r'<button[^>]*id="toggle_theme_mobile"[^>]*>\s*<i\s+class="icon ion-ios-moon"',
            menu_body,
            re.DOTALL,
        )
        self.assertIsNotNone(
            theme_btn_match,
            '#toggle_theme_mobile must keep <i class="icon ion-ios-moon"> as first child for themes.js',
        )

    def test_desktop_nav_remains_intact(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        desktop_nav_match = re.search(
            r'<nav[^>]*aria-label="\{\{\s*_?\(\'Primary navigation\'\)\s*\}\}"[^>]*>(.*?)</nav>',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(desktop_nav_match, "Primary navigation <nav> not found")
        desktop_nav = desktop_nav_match.group(1)

        self.assertNotIn('href="/live"', desktop_nav)
        self.assertIn('href="/bangumi"', desktop_nav)
        self.assertIn('href="/history"', desktop_nav)
        self.assertIn('id="toggle_theme"', desktop_nav)
        self.assertIn('id="lang_btn"', desktop_nav)
        self.assertIn('href="/preferences"', desktop_nav)
        self.assertIn('id="desktop-queue-btn"', desktop_nav)
        self.assertIn('popovertarget="global-queue-popover"', desktop_nav)
        self.assertIn('id="desktop-queue-badge"', desktop_nav)

    def test_language_menu_uses_popover_api(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertIn('popover="auto"', html)
        self.assertIn('id="lang_menu"', html)
        self.assertIn('popovertarget="lang_menu"', html)
        self.assertIn('id="global-queue-popover"', html)
        self.assertIn('popovertarget="global-queue-popover"', html)
        self.assertIn('id="global-queue-play"', html)
        self.assertIn('id="global-queue-clear"', html)
        self.assertIn('id="global-queue-list"', html)

    def test_themes_js_handles_mobile_nav_menu_resize_and_clamping(self):
        js = THEMES_JS.read_text(encoding="utf-8")
        self.assertIn('document.getElementById("mobile_nav_menu")', js)
        self.assertIn("window.innerWidth >= 768", js)
        self.assertIn("mobileNavMenu.hidePopover()", js)
        self.assertIn("popRect.right > window.innerWidth - 8", js)
        self.assertIn('!CSS.supports("anchor-name", "--lang-btn")', js)

    def test_popover_anchor_names_are_unique_and_breakpoint_scoped(self):
        css = TAILWIND_INPUT_CSS.read_text(encoding="utf-8")
        supports_match = re.search(
            r"@supports\s*\(anchor-name:\s*--lang-btn\)\s*\{(.*?)\n\s*\}\n\n\s*#mobile_nav_menu\s+\.icon",
            css,
            re.DOTALL,
        )
        self.assertIsNotNone(supports_match, "@supports (anchor-name: --lang-btn) block not found")
        block = supports_match.group(1)

        self.assertNotIn("#mobile_lang_btn", block)
        self.assertEqual(len(re.findall(r"anchor-name:\s*--lang-btn\b", block)), 1)
        self.assertEqual(len(re.findall(r"anchor-name:\s*--mobile-nav-more-btn\b", block)), 1)
        self.assertRegex(
            block,
            r"#lang_menu\s*\{[^}]*position-anchor:\s*--mobile-nav-more-btn;",
        )
        media_match = re.search(
            r"@media\s*\(min-width:\s*768px\)\s*\{(.*)\}",
            block,
            re.DOTALL,
        )
        self.assertIsNotNone(media_match, "@media (min-width: 768px) anchor scope not found")
        desktop_block = media_match.group(1)
        self.assertRegex(desktop_block, r"#lang_btn\s*\{[^}]*anchor-name:\s*--lang-btn;")
        self.assertRegex(desktop_block, r"#lang_menu\s*\{[^}]*position-anchor:\s*--lang-btn;")
        self.assertRegex(
            block,
            r"#global-queue-popover\s*\{[^}]*position-anchor:\s*--mobile-nav-more-btn;",
        )
        self.assertRegex(desktop_block, r"#desktop-queue-btn\s*\{[^}]*anchor-name:\s*--desktop-queue-btn;")
        self.assertRegex(
            desktop_block,
            r"#global-queue-popover\s*\{[^}]*position-anchor:\s*--desktop-queue-btn;",
        )

    def test_live_nav_links_are_not_rendered(self):
        html = BASE_HTML.read_text(encoding="utf-8")
        self.assertNotIn("is_live_page", html)

        env = create_template_env(
            include_base_globals=True,
            globals={"csrf_token": ""},
        )

        tmpl = env.get_template("themes/modern/base.html")

        for path in ("/live", "/"):
            rendered = tmpl.render(request=SimpleNamespace(path=path, args={}))
            soup = BeautifulSoup(rendered, "html.parser")
            self.assertEqual(soup.select('a[href="/live"]'), [])

    def test_video_page_navbar_buttons_not_hidden_by_player_css(self):
        env = create_template_env(include_base_globals=True)
        tmpl = env.get_template("themes/modern/video.html")
        rendered = tmpl.render(
            vinfo={
                "bvid": "BV1test",
                "title": "Test Video",
                "pic": "",
                "desc": "Test Description",
                "pubdate": 1600000000,
                "tid": 1,
                "tname": "Animation",
                "duration": 180,
                "stat": {"view": 1, "like": 1, "coin": 1, "favorite": 1, "share": 1, "danmaku": 1},
                "owner": {"mid": 1, "name": "Creator", "face": ""},
            },
            vset=[{"page": 1, "part": "P1", "cid": 1}],
            idx=0,
            vid="BV1test",
            is_live=False,
            is_audio=False,
            is_progressive_audio=False,
            supported_src=False,
            vcomments={"page": {"count": 0}, "replies": []},
            vrelated=[],
            keywords="",
        )
        soup = BeautifulSoup(rendered, "html.parser")

        desktop_nav = soup.select_one('header nav[aria-label="Primary navigation"]')
        self.assertIsNotNone(desktop_nav)
        desktop_classes = desktop_nav.get("class") or []
        self.assertIn("hidden", desktop_classes)
        self.assertIn("md:flex", desktop_classes)
        self.assertIsNotNone(desktop_nav.select_one('a[href="/bangumi"]'))
        self.assertIsNotNone(desktop_nav.select_one('a[href="/history"]'))
        self.assertIsNotNone(desktop_nav.select_one("#toggle_theme"))
        self.assertIsNotNone(desktop_nav.select_one("#lang_btn"))
        self.assertIsNotNone(desktop_nav.select_one('a[href="/preferences"]'))
        self.assertIsNotNone(desktop_nav.select_one("#desktop-queue-btn"))

        search_container = soup.select_one("#search_container")
        self.assertIsNotNone(search_container)
        self.assertIn("md:flex", search_container.get("class") or [])

        mobile_nav = soup.select_one('header nav[aria-label="Mobile navigation"]')
        self.assertIsNotNone(mobile_nav)
        self.assertIsNotNone(mobile_nav.select_one("#mobile_search_btn"))
        self.assertIsNotNone(mobile_nav.select_one("#mobile_nav_more_btn"))

        player_css = PLAYER_CSS.read_text(encoding="utf-8")
        for forbidden_utility in (".hidden{", ".flex{", ".block{", ".grid{"):
            self.assertNotIn(
                forbidden_utility,
                player_css,
                f"player.css must not emit generic Tailwind utility {forbidden_utility!r} that overrides main.css responsive utilities",
            )

        main_css = MAIN_CSS.read_text(encoding="utf-8")
        utilities_idx = main_css.find("@layer utilities{")
        self.assertNotEqual(utilities_idx, -1)
        self.assertIn(".md\\:flex{display:flex}", main_css[utilities_idx:])

        tailwind_input = TAILWIND_INPUT_CSS.read_text(encoding="utf-8")
        self.assertIn('@source "../../../../templates/macros.html";', tailwind_input)
        self.assertNotIn("video.html", tailwind_input)
