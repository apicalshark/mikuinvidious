# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path
from types import SimpleNamespace

from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent


class TestM3Views(unittest.TestCase):
    def setUp(self):
        self.env = Environment(loader=FileSystemLoader("templates"))
        self.env.globals["_"] = lambda s: s
        self.env.globals["locale"] = "en"
        self.env.globals["i18n_catalog"] = {}
        self.env.globals["csrf_token"] = "test-csrf"
        self.env.globals["csp_nonce"] = "test-nonce"
        self.env.globals["asset_version"] = "1"
        self.env.globals["site_url"] = "http://localhost:8888"
        self.env.globals["request"] = SimpleNamespace(args={}, path="/")
        self.env.filters["pic"] = lambda s: s
        self.env.filters["date"] = lambda s: s
        self.env.filters["intsep"] = lambda s: str(s)
        self.env.filters["secdur"] = lambda s: str(s)
        self.env.filters["format_desc"] = lambda s: s
        self.env.filters["reply_content"] = lambda s: s
        self.env.filters["reply_pictures"] = lambda s: []
        self.env.filters["ugc_season"] = lambda s: None
        self.env.filters["subtitle_url"] = lambda s: s

    def _assert_grid_image_priorities(self, imgs, eager_count):
        self.assertGreater(len(imgs), eager_count)
        for idx, img in enumerate(imgs):
            expected_loading = "eager" if idx < eager_count else "lazy"
            self.assertEqual(img.get("loading"), expected_loading, f"Image {idx} loading mismatch")
            if idx == 0:
                self.assertEqual(img.get("fetchpriority"), "high", "First grid image missing fetchpriority=high")
            else:
                self.assertIsNone(img.get("fetchpriority"), f"Image {idx} should not set fetchpriority")

    def test_all_secondary_templates_compile(self):
        templates = [
            "themes/modern/space.html",
            "themes/modern/bangumi_index.html",
            "themes/modern/bangumi_view.html",
            "themes/modern/live_index.html",
            "themes/modern/search.html",
            "themes/modern/search_article.html",
            "themes/modern/search_user.html",
            "themes/modern/convert.html",
        ]
        for t in templates:
            tmpl = self.env.get_template(t)
            self.assertIsNotNone(tmpl)

    def test_secondary_views_contain_m3_surface_container(self):
        components_html = (ROOT / "templates" / "themes" / "modern" / "components" / "m3_components.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("surface-container", components_html, "m3_components.html lacks M3 surface-container tokens")
        for name in [
            "space.html",
            "bangumi_index.html",
            "bangumi_view.html",
            "live_index.html",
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
            uses_m3_surface_macro = any(macro in html for macro in ("m3_card(", "m3_article_card(", "m3_empty_state("))
            self.assertTrue(
                "surface-container" in html or uses_m3_surface_macro,
                f"{name} lacks M3 surface-container tokens",
            )

    def test_modern_card_templates_use_surface_container_low(self):
        components_html = (ROOT / "templates" / "themes" / "modern" / "components" / "m3_components.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("bg-surface-container-low", components_html)
        self.assertIn("hover:bg-surface-container", components_html)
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
            uses_article_macro = "m3_article_card(" in html
            self.assertTrue(
                "bg-surface-container-low" in html or uses_article_macro,
                f"{name} missing bg-surface-container-low",
            )
            for legacy in legacy_card_classes:
                self.assertNotIn(legacy, html, f"{name} still contains legacy class {legacy!r}")
        for name in ["search_article.html", "search_user.html", "bangumi_view.html"]:
            html = (ROOT / "templates" / "themes" / "modern" / name).read_text(encoding="utf-8")
            self.assertNotIn("bg-surface-variant/10", html, f"{name} still contains bg-surface-variant/10")
            self.assertTrue(
                "hover:bg-surface-container" in html or "m3_article_card(" in html,
                f"{name} missing hover:bg-surface-container",
            )
        bangumi_html = (ROOT / "templates" / "themes" / "modern" / "bangumi_view.html").read_text(encoding="utf-8")
        self.assertNotIn("hover:bg-surface-variant/20", bangumi_html)
        author_html = (ROOT / "templates" / "themes" / "modern" / "author.html").read_text(encoding="utf-8")
        self.assertIn("m3_article_card(", author_html, "author.html missing m3_article_card macro")

    def test_search_category_and_sort_unified_across_types(self):
        for name in ["search.html", "search_article.html", "search_user.html"]:
            path = ROOT / "templates" / "themes" / "modern" / name
            html = path.read_text(encoding="utf-8")
            self.assertIn("&t=live", html, f"{name} is missing Live category button")
            self.assertIn("&t=video", html, f"{name} is missing Videos category button")
            self.assertIn("&t=article", html, f"{name} is missing Articles category button")
            self.assertIn("&t=user", html, f"{name} is missing Creators category button")
            self.assertIn("rounded-full!", html, f"{name} does not use unified rounded-full! button style")

    def test_home_prioritizes_first_row_images(self):
        videos = [
            {
                "title": f"Video {i}",
                "bvid": f"BV1test{i}",
                "pic": f"https://img.example/{i}.jpg",
                "duration": "03:20",
                "author": f"Author {i}",
                "author_id": str(100 + i),
                "views": 1000 + i,
                "published": "2026-01-01",
            }
            for i in range(6)
        ]
        html = self.env.get_template("themes/modern/home.html").render(videos=videos)
        soup = BeautifulSoup(html, "html.parser")
        imgs = soup.select("div.grid img")
        self.assertEqual(len(imgs), 6)
        self._assert_grid_image_priorities(imgs, eager_count=4)

    def test_search_prioritizes_first_row_images(self):
        results = [
            {
                "title": f"Result {i}",
                "bvid": f"BV1search{i}",
                "pic": f"https://img.example/s{i}.jpg",
                "duration": "05:00",
                "author": f"Creator {i}",
                "author_id": str(200 + i),
                "views": 500 + i,
                "published": "2026-01-02",
            }
            for i in range(6)
        ]
        html = self.env.get_template("themes/modern/search.html").render(
            q="miku",
            sort="rank",
            sinfo={"numResults": 6, "page": 1, "numPages": 1},
            rs=results,
        )
        soup = BeautifulSoup(html, "html.parser")
        imgs = soup.select("div.grid img")
        self.assertEqual(len(imgs), 6)
        self._assert_grid_image_priorities(imgs, eager_count=4)

    def test_search_article_prioritizes_first_row_images(self):
        articles = [
            {
                "id": 1000 + i,
                "title": f"Article {i}",
                "image_urls": [f"https://img.example/a{i}.jpg"],
                "mid": 300 + i,
                "author": f"Writer {i}",
                "pub_time": "2026-01-03",
                "view": 250 + i,
            }
            for i in range(6)
        ]
        html = self.env.get_template("themes/modern/search_article.html").render(
            q="miku",
            sort="rank",
            sinfo={"numResults": 6, "page": 1, "numPages": 1},
            rs=articles,
        )
        soup = BeautifulSoup(html, "html.parser")
        imgs = soup.select("div.grid img")
        self.assertEqual(len(imgs), 6)
        self._assert_grid_image_priorities(imgs, eager_count=4)

    def test_author_prioritizes_hero_avatar_and_first_row_articles(self):
        uinfo = {
            "mid": 42,
            "name": "Author Name",
            "face": "https://img.example/face.jpg",
            "sign": "Bio",
        }
        uarts = {
            "count": 6,
            "pn": 1,
            "ps": 20,
            "articles": [
                {
                    "id": 2000 + i,
                    "title": f"Author Article {i}",
                    "image_urls": [f"https://img.example/aa{i}.jpg"],
                    "author": {"mid": 42, "name": "Author Name"},
                    "publish_time": "2026-01-04",
                    "stats": {"view": 100 + i},
                }
                for i in range(6)
            ],
        }
        html = self.env.get_template("themes/modern/author.html").render(uinfo=uinfo, uarts=uarts)
        soup = BeautifulSoup(html, "html.parser")
        hero_avatar = soup.find("img", alt="Author Name")
        self.assertIsNotNone(hero_avatar)
        self.assertEqual(hero_avatar.get("fetchpriority"), "high")
        self.assertEqual(hero_avatar.get("decoding"), "async")
        self.assertNotEqual(hero_avatar.get("loading"), "lazy")

        grid_imgs = soup.select("div.grid img")
        self.assertEqual(len(grid_imgs), 6)
        self._assert_grid_image_priorities(grid_imgs, eager_count=4)

    def test_space_prioritizes_hero_avatar_and_first_row_videos(self):
        uinfo = {
            "mid": 99,
            "name": "Space Creator",
            "face": "https://img.example/space-face.jpg",
            "sign": "Channel bio",
            "pendant": {"image": "https://img.example/pendant.png"},
        }
        uvids = {
            "page": {"pn": 1, "ps": 30, "count": 6},
            "list": {
                "vlist": [
                    {
                        "title": f"Space Video {i}",
                        "bvid": f"BV1space{i}",
                        "pic": f"https://img.example/sv{i}.jpg",
                        "duration": "04:10",
                        "author": "Space Creator",
                        "mid": 99,
                        "play": 300 + i,
                        "created": "2026-01-05",
                    }
                    for i in range(6)
                ]
            },
        }
        html = self.env.get_template("themes/modern/space.html").render(
            uinfo=uinfo,
            uvids=uvids,
            degraded=False,
            load_failed=False,
        )
        soup = BeautifulSoup(html, "html.parser")
        hero_avatar = soup.find("img", alt="Space Creator")
        self.assertIsNotNone(hero_avatar)
        self.assertEqual(hero_avatar.get("loading"), "eager")
        self.assertEqual(hero_avatar.get("fetchpriority"), "high")

        pendant_img = soup.find("img", class_="bili-pendant-img")
        self.assertIsNotNone(pendant_img)
        self.assertEqual(pendant_img.get("loading"), "eager")
        self.assertIsNone(pendant_img.get("fetchpriority"))

        grid_imgs = soup.select("div.grid img")
        self.assertEqual(len(grid_imgs), 6)
        self._assert_grid_image_priorities(grid_imgs, eager_count=4)

    def test_bangumi_index_prioritizes_first_six_covers(self):
        bangumi_list = [
            {
                "season_id": 500 + i,
                "title": f"Anime {i}",
                "cover": f"https://img.example/b{i}.jpg",
                "order": f"#{i + 1}",
                "score": "9.5",
                "index_show": "12 eps",
            }
            for i in range(8)
        ]
        html = self.env.get_template("themes/modern/bangumi_index.html").render(
            current_type="anime",
            current_filters={},
            current_order="3",
            filter_meta=[],
            order_meta=[],
            bangumi_list=bangumi_list,
            page=1,
            has_next=False,
        )
        soup = BeautifulSoup(html, "html.parser")
        cover_imgs = soup.select("div.bangumi-grid img")
        self.assertEqual(len(cover_imgs), 8)
        self._assert_grid_image_priorities(cover_imgs, eager_count=6)

    def test_live_index_renders_title_heading_cards_pagination_and_empty_state(self):
        rooms = [
            {
                "room_id": 1000 + i,
                "bvid": 1000 + i,
                "title": f"Live Room {i}",
                "pic": f"https://img.example/live{i}.jpg",
                "duration": "LIVE",
                "author": f"Streamer {i}",
                "author_id": 500 + i,
                "views": 200 + i,
                "published": 0,
            }
            for i in range(6)
        ]
        html = self.env.get_template("themes/modern/live_index.html").render(
            videos=rooms,
            page=2,
            has_next=True,
            request=SimpleNamespace(args={}, path="/live"),
        )
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(soup.title.string.strip(), "Live - MikuInvidious")
        self.assertEqual(soup.find("h1").get_text(strip=True), "Live")
        self.assertNotIn("Hey, this is MikuInvidious!", html)
        imgs = soup.select("div.grid img")
        self.assertEqual(len(imgs), 6)
        self._assert_grid_image_priorities(imgs, eager_count=4)
        self.assertIsNotNone(soup.find("a", href="/live?i=1"))
        self.assertIsNotNone(soup.find("a", href="/live?i=3"))

        empty_html = self.env.get_template("themes/modern/live_index.html").render(
            videos=[],
            page=1,
            has_next=False,
            request=SimpleNamespace(args={}, path="/live"),
        )
        empty_soup = BeautifulSoup(empty_html, "html.parser")
        self.assertIn("No live streams right now", empty_soup.get_text())
        self.assertIsNone(empty_soup.find("a", href="/live?i=2"))

    def test_search_live_renders_only_live_sort_pills(self):
        self.env.globals["request"] = SimpleNamespace(args={"q": "vocaloid", "t": "live"}, path="/search")
        html = self.env.get_template("themes/modern/search.html").render(
            q="vocaloid",
            sort=None,
            sinfo={"numResults": 0, "page": 1, "numPages": 0},
            rs=[],
        )
        soup = BeautifulSoup(html, "html.parser")
        searchbox = soup.find("input", id="searchbox")
        self.assertIsNotNone(searchbox)
        self.assertEqual(searchbox.get("placeholder"), "Search or paste a Bilibili / b23.tv link...")

        sort_links = [a for a in soup.select("a.md3-button") if "&sort=" in (a.get("href") or "")]
        labels = [a.get_text(strip=True) for a in sort_links]
        self.assertEqual(labels, ["Online", "Newest live"])
        self.assertEqual(sort_links[0].get("aria-current"), "page")
        self.assertIn("md3-button-filled", sort_links[0].get("class", []))
        self.assertIsNone(sort_links[1].get("aria-current"))
        self.assertIn("md3-button-tonal", sort_links[1].get("class", []))

        html_newlive = self.env.get_template("themes/modern/search.html").render(
            q="vocaloid",
            sort="live_time",
            sinfo={"numResults": 0, "page": 1, "numPages": 0},
            rs=[],
        )
        soup_newlive = BeautifulSoup(html_newlive, "html.parser")
        sort_links_newlive = [a for a in soup_newlive.select("a.md3-button") if "&sort=" in (a.get("href") or "")]
        self.assertIsNone(sort_links_newlive[0].get("aria-current"))
        self.assertEqual(sort_links_newlive[1].get("aria-current"), "page")
        self.assertIn("md3-button-filled", sort_links_newlive[1].get("class", []))

    def test_search_video_keeps_six_video_sort_pills(self):
        self.env.globals["request"] = SimpleNamespace(args={"q": "vocaloid", "t": "video"}, path="/search")
        html = self.env.get_template("themes/modern/search.html").render(
            q="vocaloid",
            sort=None,
            sinfo={"numResults": 0, "page": 1, "numPages": 0},
            rs=[],
        )
        soup = BeautifulSoup(html, "html.parser")
        sort_links = [a for a in soup.select("a.md3-button") if "&sort=" in (a.get("href") or "")]
        labels = [a.get_text(strip=True) for a in sort_links]
        self.assertEqual(
            labels,
            ["Comprehensive", "Most clicks", "Newest", "Most danmaku", "Most favorites", "Most comments"],
        )
        self.assertEqual(sort_links[0].get("aria-current"), "page")
