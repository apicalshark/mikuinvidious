# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for i18n locale choice caching and CLDR plural helpers."""

import ast
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import babel
from miku.ui import i18n

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from po2json import parse_entry, parse_header_forms, parse_po_entries  # noqa: E402

EXPECTED_SHIPPED_CHOICES = [
    ("de", "Deutsch"),
    ("en", "English"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("uk", "українська"),
    ("zh-CN", "简体中文"),
    ("zh-TW", "繁體中文"),
]


def _clear_babel_caches() -> None:
    for name in ("_parse_babel_locale", "_babel_display_name", "_plural_rule"):
        helper = getattr(i18n, name, None)
        if helper is not None and hasattr(helper, "cache_clear"):
            helper.cache_clear()


class I18nLocaleChoicesTests(unittest.TestCase):
    def setUp(self):
        self._orig_supported = i18n.supported_locales()
        _clear_babel_caches()
        i18n.set_supported_locales(None)

    def tearDown(self):
        _clear_babel_caches()
        i18n.set_supported_locales(",".join(self._orig_supported) if self._orig_supported else None)

    def test_shipped_locale_choices_labels(self):
        self.assertEqual(i18n.locale_choices(), EXPECTED_SHIPPED_CHOICES)

    def test_set_supported_locales_refreshes_choices(self):
        i18n.set_supported_locales("uk,en,de")
        self.assertEqual(
            i18n.locale_choices(),
            [("uk", "українська"), ("en", "English"), ("de", "Deutsch")],
        )

        i18n.set_supported_locales("ko,ja")
        self.assertEqual(
            i18n.locale_choices(),
            [("ko", "한국어"), ("ja", "日本語")],
        )

    def test_locale_choices_returns_fresh_list(self):
        first = i18n.locale_choices()
        first.append(("fr", "français"))
        first.pop(0)
        self.assertEqual(i18n.locale_choices(), EXPECTED_SHIPPED_CHOICES)

    def test_unknown_locale_display_label_fallback(self):
        self.assertEqual(i18n._display_label("xx-INVALID"), "xx-INVALID")
        self.assertEqual(i18n._display_label("EN"), "English")

    def test_locale_choices_caches_babel_locale_parse(self):
        _clear_babel_caches()
        real_parse = babel.Locale.parse
        parse_calls: list[str] = []

        def counting_parse(identifier, *args, **kwargs):
            parse_calls.append(identifier)
            return real_parse(identifier, *args, **kwargs)

        with patch.object(babel.Locale, "parse", side_effect=counting_parse):
            i18n.set_supported_locales(None)
            string_parses = [call for call in parse_calls if isinstance(call, str)]
            self.assertEqual(sorted(string_parses), ["de", "ko", "uk"])

            parse_calls.clear()
            for _ in range(10):
                choices = i18n.locale_choices()
                self.assertEqual(choices, EXPECTED_SHIPPED_CHOICES)
            i18n.set_supported_locales(None)
            self.assertEqual(parse_calls, [])


class I18nPluralTests(unittest.TestCase):
    def setUp(self):
        self._orig_supported = i18n.supported_locales()
        _clear_babel_caches()
        i18n.set_supported_locales(None)

    def tearDown(self):
        _clear_babel_caches()
        i18n.set_supported_locales(",".join(self._orig_supported) if self._orig_supported else None)

    def test_ngettext_cldr_plural_selection_uk_en_de(self):
        uk_translator = i18n.get_translator("uk")
        uk_cases = [
            (0, "%(count)s відповідей"),
            (1, "%(count)s відповідь"),
            (2, "%(count)s відповіді"),
            (3, "%(count)s відповіді"),
            (4, "%(count)s відповіді"),
            (5, "%(count)s відповідей"),
            (11, "%(count)s відповідей"),
            (21, "%(count)s відповідь"),
            (22, "%(count)s відповіді"),
            (25, "%(count)s відповідей"),
        ]
        for n, expected in uk_cases:
            with self.subTest(locale="uk", n=n):
                self.assertEqual(
                    uk_translator.ngettext("%(count)s reply", "%(count)s replies", n),
                    expected,
                )

        en_translator = i18n.get_translator("en")
        en_cases = [
            (0, "%(count)s replies"),
            (1, "%(count)s reply"),
            (2, "%(count)s replies"),
        ]
        for n, expected in en_cases:
            with self.subTest(locale="en", n=n):
                self.assertEqual(
                    en_translator.ngettext("%(count)s reply", "%(count)s replies", n),
                    expected,
                )

        de_translator = i18n.get_translator("de")
        de_cases = [
            (0, "%(count)s Antworten"),
            (1, "%(count)s Antwort"),
            (2, "%(count)s Antworten"),
        ]
        for n, expected in de_cases:
            with self.subTest(locale="de", n=n):
                self.assertEqual(
                    de_translator.ngettext("%(count)s reply", "%(count)s replies", n),
                    expected,
                )

    def test_ngettext_fallback_for_unknown_locale(self):
        translator = i18n.get_translator("xx-INVALID")
        self.assertEqual(translator.ngettext("%(count)s reply", "%(count)s replies", 1), "%(count)s reply")
        self.assertEqual(translator.ngettext("%(count)s reply", "%(count)s replies", 0), "%(count)s replies")
        self.assertEqual(translator.ngettext("%(count)s reply", "%(count)s replies", 2), "%(count)s replies")

    def test_get_translator_caches_babel_locale_parse(self):
        _clear_babel_caches()
        real_parse = babel.Locale.parse
        parse_calls: list[str] = []

        def counting_parse(identifier, *args, **kwargs):
            parse_calls.append(identifier)
            return real_parse(identifier, *args, **kwargs)

        with patch.object(babel.Locale, "parse", side_effect=counting_parse):
            for n in (0, 1, 2, 3, 4, 5, 11, 21, 22, 25):
                i18n.get_translator("uk").ngettext("%(count)s reply", "%(count)s replies", n)
            for n in (0, 1, 2, 5):
                i18n.get_translator("de").ngettext("%(count)s reply", "%(count)s replies", n)

        self.assertEqual(parse_calls, ["uk", "de"])

    def test_set_supported_locales_clears_translator_cache(self):
        ja_translator = i18n.get_translator("ja")
        self.assertEqual(ja_translator.locale, "ja")

        i18n.set_supported_locales("en,de")
        fallback_translator = i18n.get_translator("ja")
        self.assertEqual(fallback_translator.locale, "en")
        self.assertIsNot(fallback_translator, ja_translator)

    def test_canonical_cached_locale_fast_paths_without_normalize_supported(self):
        uk_translator = i18n.get_translator("uk")
        zh_translator = i18n.get_translator("zh-CN")
        uk_catalog = uk_translator.catalog
        zh_catalog = zh_translator.catalog

        with patch.object(i18n, "normalize_supported", side_effect=AssertionError("normalize_supported called")):
            self.assertIs(i18n.get_translator("uk"), uk_translator)
            self.assertIs(i18n.get_translator("uk").catalog, uk_catalog)
            self.assertIs(i18n.get_translator("zh-CN").catalog, zh_catalog)
            self.assertEqual(
                i18n.get_translator("uk").ngettext("%(count)s reply", "%(count)s replies", 2),
                "%(count)s відповіді",
            )

        i18n.set_supported_locales("en,de")
        self.assertIs(i18n.get_translator("uk").catalog, i18n.get_translator("en").catalog)

    def test_translator_empty_list_entry_fall_back_safely(self):
        i18n._JSON_CACHE["en"] = {
            "empty_list_key": [],
            "empty_first_key": [""],
            "plural_empty": [],
        }
        i18n._TRANSLATOR_CACHE.clear()
        translator = i18n.get_translator("en")

        self.assertEqual(translator.gettext("empty_list_key"), "empty_list_key")
        self.assertEqual(translator.gettext("empty_first_key"), "empty_first_key")
        self.assertEqual(translator.ngettext("plural_empty", "plural_empties", 1), "plural_empty")
        self.assertEqual(translator.ngettext("plural_empty", "plural_empties", 2), "plural_empties")


_TRANSLATED_RENDER_KWARGS = frozenset({"status", "desc", "suggest", "message", "error"})


def _extract_static_string_literals(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value:
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _extract_static_string_literals(node.body) + _extract_static_string_literals(node.orelse)
    return []


def _load_pot_msgids(pot_path: Path) -> set[str]:
    _header, blocks, _obsolete = parse_po_entries(pot_path)
    msgids: set[str] = set()
    for block in blocks:
        entry = parse_entry(block, pot_path)
        if entry["msgid"]:
            msgids.add(entry["msgid"])
    return msgids


class I18nCatalogCoverageTests(unittest.TestCase):
    def test_render_template_with_theme_static_literals_exist_in_pot(self):
        pot_msgids = _load_pot_msgids(ROOT / "locales" / "messages.pot")
        missing: list[str] = []

        for py_path in sorted((ROOT / "python").rglob("*.py")):
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                func_name = (
                    func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else None)
                )
                if func_name != "render_template_with_theme":
                    continue
                for kw in node.keywords:
                    if kw.arg not in _TRANSLATED_RENDER_KWARGS:
                        continue
                    for literal in _extract_static_string_literals(kw.value):
                        if literal not in pot_msgids:
                            rel = py_path.relative_to(ROOT)
                            missing.append(f"{rel}:{kw.lineno} {kw.arg}={literal!r}")

        self.assertEqual(missing, [], f"Static render_template_with_theme strings missing from messages.pot: {missing}")

    def test_non_english_po_catalogs_have_no_empty_or_fuzzy_active_entries(self):
        po_files = sorted(
            po for po in (ROOT / "locales").glob("*/LC_MESSAGES/messages.po") if po.parent.parent.name != "en"
        )
        self.assertEqual(
            [po.parent.parent.name for po in po_files],
            ["de", "ja", "ko", "uk", "zh_CN", "zh_TW"],
        )

        failures: list[str] = []
        for po_path in po_files:
            locale_name = po_path.parent.parent.name
            header, live_blocks, _obsolete = parse_po_entries(po_path)
            nplurals, _expr = parse_header_forms(header)
            nplurals = max(1, nplurals)

            for block in live_blocks:
                entry = parse_entry(block, po_path)
                msgid = entry["msgid"]
                if not msgid:
                    continue
                flags = {
                    flag.strip()
                    for comment in entry["comments"]
                    if comment.startswith("#,")
                    for flag in comment[2:].split(",")
                    if flag.strip()
                }
                if "fuzzy" in flags:
                    failures.append(f"{locale_name}: fuzzy entry {msgid!r}")
                if entry["msgid_plural"] is not None:
                    for idx in range(nplurals):
                        if not entry["msgstr_plural"].get(idx):
                            failures.append(f"{locale_name}: empty msgstr[{idx}] for {msgid!r}")
                elif not entry["msgstr"]:
                    failures.append(f"{locale_name}: empty msgstr for {msgid!r}")

        self.assertEqual(failures, [], f"Incomplete non-English .po entries: {failures}")

    def test_player_shortcuts_modal_strings_extracted_and_translated(self):
        shortcut_msgids = (
            "Keyboard shortcuts",
            "Close",
            "Play / Pause",
            "Seek ±5s",
            "Seek ±10s",
            "Loop",
            "Frame step (paused)",
            "Start / End",
            "Jump to 0% – 90%",
            "Playback speed",
            "Volume (focused)",
            "Mute / Unmute",
            "Fullscreen / Theater / PiP",
            "Captions / Danmaku",
            "Previous part / episode",
            "Next part / episode",
            "Toggle shortcuts",
        )
        pot_msgids = _load_pot_msgids(ROOT / "locales" / "messages.pot")
        for msgid in shortcut_msgids:
            self.assertIn(msgid, pot_msgids)
        for locale in ("de", "ja", "ko", "uk", "zh-CN", "zh-TW"):
            catalog = i18n.get_translator(locale).catalog
            for msgid in shortcut_msgids:
                with self.subTest(locale=locale, msgid=msgid):
                    self.assertTrue(catalog.get(msgid), f"Missing {msgid!r} in {locale} catalog")


class I18nRuntimeWiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_render_template_with_theme_translates_error_kwarg(self):
        from miku.app import app
        from miku.ui.renderer import render_template_with_theme

        async with app.test_request_context("/convert?lang=ja"):
            html = await render_template_with_theme(
                "convert.html",
                csrf_token="test-token",
                url="",
                result=None,
                error="Please provide a Bilibili or b23.tv link",
            )
        self.assertIn("Bilibili または b23.tv のリンクを入力してください", html)

    async def test_convert_error_strings_in_catalogs_and_js_wired(self):
        convert_js = (ROOT / "static" / "themes" / "modern" / "js" / "convert.js").read_text(encoding="utf-8")
        self.assertIn("I18n.t(resObj.data.error)", convert_js)

        converter_msgids = (
            "Please provide a Bilibili or b23.tv link",
            "Failed to resolve URL",
            "Missing or invalid 'url' parameter",
            "No valid b23.tv or Bilibili URL found in input",
            "Redirect response missing Location header",
            "Too many redirects resolving b23.tv shortlink",
            "Failed to reach b23.tv. Please try again later.",
        )
        for locale in ("de", "ja", "ko", "uk", "zh-CN", "zh-TW"):
            catalog = i18n.get_translator(locale).catalog
            for msgid in converter_msgids:
                with self.subTest(locale=locale, msgid=msgid):
                    self.assertTrue(catalog.get(msgid), f"Missing {msgid!r} in {locale} catalog")

    async def test_home_instructions_render_complete_sentences_and_escape_html(self):
        from miku.app import app
        from miku.ui.renderer import render_template_with_theme

        async with app.test_request_context("/?lang=ja"):
            html = await render_template_with_theme("home.html", videos=[])
            self.assertIn("Bilibili のリンクを MikuInvidious 用に変換するには、", html)
            self.assertIn(">www.bilibili.com</code>", html)
            self.assertIn(">space.bilibili.com</code>", html)
            self.assertIn(">/space/</code>", html)

            tpl = app.jinja_env.get_template("themes/modern/home.html")
            rendered = await tpl.render_async(
                videos=[],
                locale="ja",
                asset_version="1",
                app_version="1",
                git_commit="abc",
                commit_url="https://example.com",
                default_accent="#a85383",
                proxy_status={},
                site_allow_download=False,
                privacy_enabled=False,
                i18n_catalog={},
                _=lambda s: "<script>alert(1)</script> %(domain)s" if "%(domain)s" in s else s,
                gettext=lambda s: s,
                ngettext=lambda s, p, n: s if n == 1 else p,
            )
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertIn(">www.bilibili.com</code>", rendered)

    async def test_live_badge_translated_in_card_macro(self):
        from miku.app import app
        from miku.ui.renderer import render_template_with_theme

        live_video = {
            "title": "Live Stream",
            "pic": "https://i0.hdslb.com/bfs/live/test.jpg",
            "duration": "LIVE",
            "author": "Streamer",
            "author_id": "123",
            "views": "100",
            "published": "",
            "room_id": "999",
            "bvid": "",
        }
        async with app.test_request_context("/?lang=ja"):
            html = await render_template_with_theme("home.html", videos=[live_video])
        self.assertIn("ライブ", html)


class AcceptLanguageParsingTests(unittest.TestCase):
    def setUp(self):
        self._orig_supported = i18n.supported_locales()
        i18n.set_supported_locales(None)

    def tearDown(self):
        i18n.set_supported_locales(",".join(self._orig_supported) if self._orig_supported else None)

    def test_preserves_header_order_on_equal_quality_ties(self):
        self.assertEqual(i18n.parse_accept_language("en-US, ja"), "en")
        self.assertEqual(i18n.parse_accept_language("en, zh-CN"), "en")
        self.assertEqual(i18n.parse_accept_language("ja, en-US"), "ja")
        self.assertEqual(i18n.parse_accept_language("de;q=0.8, ja;q=0.8"), "de")

    def test_honors_explicit_higher_quality_and_whitespace_case_variants(self):
        self.assertEqual(i18n.parse_accept_language("en-US;q=0.5, ja;q=0.9"), "ja")
        self.assertEqual(i18n.parse_accept_language("en-US; q = 0.4, ja; Q=0.8"), "ja")

    def test_excludes_zero_invalid_and_out_of_range_quality_weights(self):
        for header in (
            "ja;q=0",
            "ja;q=0.0",
            "ja;q=invalid",
            "ja;q=nan",
            "ja;q=inf",
            "ja;q=-0.5",
            "ja;q=1.5",
            "*",
        ):
            with self.subTest(header=header):
                self.assertIsNone(i18n.parse_accept_language(header))
                self.assertEqual(i18n.detect_locale(None, None, header, "en"), "en")

        self.assertEqual(i18n.parse_accept_language("ja;q=0, en-US;q=0.5"), "en")
        self.assertEqual(i18n.parse_accept_language("ja;q=invalid, ko;q=0.7"), "ko")


if __name__ == "__main__":
    unittest.main()
