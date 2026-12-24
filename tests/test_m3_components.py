# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import pathlib
import unittest

from bs4 import BeautifulSoup
from template_test_helpers import create_template_env


class TestM3Components(unittest.TestCase):
    def setUp(self):
        self.env = create_template_env()

    def test_m3_button_macro_renders(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_button %}
            {{ m3_button('Click me', variant='filled') }}
        """)
        rendered = template.render()
        self.assertIn("md3-button", rendered)
        self.assertIn("md3-button-filled", rendered)
        self.assertIn("Click me", rendered)

    def test_m3_card_macro_renders_elevated_style(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_card %}
            {{ m3_card('Test Title', '/video/BV1', 'pic.jpg', duration='10:00', author='Test Author', author_id='123', views=1000) }}
        """)
        rendered = template.render()
        self.assertIn("rounded-2xl", rendered)
        self.assertIn("Test Title", rendered)
        self.assertIn("Test Author", rendered)
        self.assertIn("bg-surface-container-low", rendered)

    def test_m3_card_default_loading_and_decoding_attributes(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_card %}
            {{ m3_card('Test Title', '/video/BV1', 'pic.jpg') }}
        """)
        soup = BeautifulSoup(template.render(), "html.parser")
        img = soup.find("img")
        self.assertIsNotNone(img)
        self.assertEqual(img.get("loading"), "lazy")
        self.assertEqual(img.get("decoding"), "async")
        self.assertIsNone(img.get("fetchpriority"))

    def test_m3_card_supports_eager_and_fetchpriority_and_empty_loading(self):
        eager_template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_card %}
            {{ m3_card('Test Title', '/video/BV1', 'pic.jpg', loading='eager', fetchpriority='high') }}
        """)
        eager_img = BeautifulSoup(eager_template.render(), "html.parser").find("img")
        self.assertIsNotNone(eager_img)
        self.assertEqual(eager_img.get("loading"), "eager")
        self.assertEqual(eager_img.get("fetchpriority"), "high")
        self.assertEqual(eager_img.get("decoding"), "async")

        no_loading_template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_card %}
            {{ m3_card('Test Title', '/video/BV1', 'pic.jpg', loading='') }}
        """)
        no_loading_img = BeautifulSoup(no_loading_template.render(), "html.parser").find("img")
        self.assertIsNotNone(no_loading_img)
        self.assertIsNone(no_loading_img.get("loading"))
        self.assertIsNone(no_loading_img.get("fetchpriority"))

    def test_avatar_with_pendant_default_lazy_loading(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/user_meta.html' import avatar_with_pendant %}
            {{ avatar_with_pendant('avatar.jpg', pendant={'image': 'pendant.png'}, alt='Creator') }}
        """)
        imgs = BeautifulSoup(template.render(), "html.parser").find_all("img")
        self.assertEqual(len(imgs), 2)
        self.assertEqual(imgs[0].get("loading"), "lazy")
        self.assertIsNone(imgs[0].get("fetchpriority"))
        self.assertEqual(imgs[1].get("loading"), "lazy")
        self.assertIsNone(imgs[1].get("fetchpriority"))

    def test_avatar_with_pendant_eager_and_fetchpriority(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/user_meta.html' import avatar_with_pendant %}
            {{ avatar_with_pendant('avatar.jpg', pendant={'image': 'pendant.png'}, alt='Creator', loading='eager', fetchpriority='high') }}
        """)
        imgs = BeautifulSoup(template.render(), "html.parser").find_all("img")
        self.assertEqual(len(imgs), 2)
        self.assertEqual(imgs[0].get("loading"), "eager")
        self.assertEqual(imgs[0].get("fetchpriority"), "high")
        self.assertEqual(imgs[1].get("loading"), "eager")
        self.assertIsNone(imgs[1].get("fetchpriority"))

        no_loading_template = self.env.from_string("""
            {% from 'themes/modern/components/user_meta.html' import avatar_with_pendant %}
            {{ avatar_with_pendant('avatar.jpg', pendant={'image': 'pendant.png'}, alt='Creator', loading='') }}
        """)
        no_loading_imgs = BeautifulSoup(no_loading_template.render(), "html.parser").find_all("img")
        self.assertEqual(len(no_loading_imgs), 2)
        self.assertIsNone(no_loading_imgs[0].get("loading"))
        self.assertIsNone(no_loading_imgs[1].get("loading"))

    def test_m3_chip_macro_renders_with_title(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_chip %}
            {{ m3_chip(label='1,234', icon='ion-ios-thumbs-up', title='Likes') }}
        """)
        rendered = template.render()
        self.assertIn("1,234", rendered)
        self.assertIn('title="Likes"', rendered)
        self.assertIn("ion-ios-thumbs-up", rendered)

    def test_m3_count_badge_macro_renders_pill(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_count_badge %}
            {{ m3_count_badge(24) }}
        """)
        rendered = template.render()
        self.assertIn("rounded-full", rendered)
        self.assertIn("bg-primary/10", rendered)
        self.assertIn("text-primary", rendered)
        self.assertIn(">24<", rendered)

    def test_m3_empty_state_macro_renders_solid_rounded_box(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_empty_state %}
            {{ m3_empty_state(title='No articles found', description='Try another keyword?', icon='ion-ios-paper') }}
        """)
        rendered = template.render()
        self.assertIn("rounded-3xl", rendered)
        self.assertNotIn("border-dashed", rendered)
        self.assertIn("ion-ios-paper", rendered)
        self.assertIn("No articles found", rendered)
        self.assertIn("Try another keyword?", rendered)

    def test_m3_article_card_macro_renders_with_m3_tokens_and_external_link(self):
        template = self.env.from_string("""
            {% from 'themes/modern/components/m3_components.html' import m3_article_card %}
            {{ m3_article_card(
                title='Warm FM Pads',
                url='/read/cv123',
                pic='cover.jpg',
                author='Hatsune Studio',
                author_id='3939',
                published='2025-02-18',
                views=12480,
                external_url='https://www.bilibili.com/read/cv123'
            ) }}
        """)
        rendered = template.render()
        self.assertIn("Warm FM Pads", rendered)
        self.assertIn("/read/cv123", rendered)
        self.assertIn("Hatsune Studio", rendered)
        self.assertIn("/space/3939", rendered)
        self.assertIn("ion-md-open", rendered)
        self.assertNotIn("ion-logo-youtube", rendered)
        self.assertNotIn("text-red-500", rendered)
        self.assertIn("border-t", rendered)
        self.assertIn("12480 reads", rendered)

    def test_no_modern_template_contains_youtube_logo_icon(self):
        modern_dir = pathlib.Path("templates/themes/modern")
        for path in modern_dir.rglob("*.html"):
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("ion-logo-youtube", content, f"Unexpected ion-logo-youtube in {path}")

    def test_avatar_with_pendant_guards_null_empty_and_non_string_avatar_urls(self):
        from miku.core.url_signing import build_signed_pic_url

        env = create_template_env(filters={"pic": build_signed_pic_url})
        template = env.from_string("""
            {% from 'themes/modern/components/user_meta.html' import avatar_with_pendant %}
            {{ avatar_with_pendant(avatar_url, pendant=pendant, vip=vip, img_suffix=img_suffix, alt='Creator') }}
        """)

        for bad_avatar in (None, "", "   ", 12345):
            with self.subTest(bad_avatar=bad_avatar):
                rendered = template.render(
                    avatar_url=bad_avatar,
                    pendant={"image": "https://i0.hdslb.com/bfs/garb/pendant.png"},
                    vip={"status": 1, "label": {"text": "VIP"}},
                    img_suffix="@48w_48h.webp",
                )
                soup = BeautifulSoup(rendered, "html.parser")
                self.assertIsNotNone(soup.find("div"))
                imgs = soup.find_all("img")
                self.assertEqual(len(imgs), 1)
                self.assertIn("bili-pendant-img", imgs[0].get("class", []))
                self.assertIsNotNone(soup.find("svg", class_="bili-avatar-vip-dot"))

        rendered_valid = template.render(
            avatar_url="  https://i0.hdslb.com/bfs/face/avatar.jpg  ",
            pendant=None,
            vip=None,
            img_suffix=None,
        )
        soup_valid = BeautifulSoup(rendered_valid, "html.parser")
        valid_imgs = soup_valid.find_all("img")
        self.assertEqual(len(valid_imgs), 1)
        self.assertEqual(
            valid_imgs[0].get("src"),
            build_signed_pic_url("https://i0.hdslb.com/bfs/face/avatar.jpg"),
        )
