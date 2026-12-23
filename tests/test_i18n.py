# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for i18n locale choice caching and CLDR plural helpers."""

import unittest
from unittest.mock import patch

import babel
from miku.ui import i18n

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

    def test_ngettext_msg_cldr_plural_selection_uk_en_de(self):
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
                    i18n.ngettext_msg("uk", "%(count)s reply", "%(count)s replies", n),
                    expected,
                )

        en_cases = [
            (0, "%(count)s replies"),
            (1, "%(count)s reply"),
            (2, "%(count)s replies"),
        ]
        for n, expected in en_cases:
            with self.subTest(locale="en", n=n):
                self.assertEqual(
                    i18n.ngettext_msg("en", "%(count)s reply", "%(count)s replies", n),
                    expected,
                )

        de_cases = [
            (0, "%(count)s Antworten"),
            (1, "%(count)s Antwort"),
            (2, "%(count)s Antworten"),
        ]
        for n, expected in de_cases:
            with self.subTest(locale="de", n=n):
                self.assertEqual(
                    i18n.ngettext_msg("de", "%(count)s reply", "%(count)s replies", n),
                    expected,
                )

    def test_plural_tag_fallback_for_unknown_locale(self):
        self.assertEqual(i18n._plural_tag("xx-INVALID", 1), "one")
        self.assertEqual(i18n._plural_tag("xx-INVALID", 0), "other")
        self.assertEqual(i18n._plural_tag("xx-INVALID", 2), "other")

    def test_ngettext_msg_caches_babel_locale_parse(self):
        _clear_babel_caches()
        real_parse = babel.Locale.parse
        parse_calls: list[str] = []

        def counting_parse(identifier, *args, **kwargs):
            parse_calls.append(identifier)
            return real_parse(identifier, *args, **kwargs)

        with patch.object(babel.Locale, "parse", side_effect=counting_parse):
            for n in (0, 1, 2, 3, 4, 5, 11, 21, 22, 25):
                i18n.ngettext_msg("uk", "%(count)s reply", "%(count)s replies", n)
            for n in (0, 1, 2, 5):
                i18n.ngettext_msg("de", "%(count)s reply", "%(count)s replies", n)

        self.assertEqual(parse_calls, ["uk", "de"])

    def test_get_translator_matches_gettext_and_ngettext_for_all_shipped_locales(self):
        counts = (0, 1, 2, 3, 4, 5, 11, 21, 22, 25)
        msgids = ("", "Likes", "Preferences", "Unknown string not in catalog")
        for locale in (*i18n.supported_locales(), "xx-INVALID"):
            translator = i18n.get_translator(locale)
            for msgid in msgids:
                with self.subTest(locale=locale, msgid=msgid):
                    self.assertEqual(translator.gettext(msgid), i18n.gettext_msg(locale, msgid))
            for n in counts:
                with self.subTest(locale=locale, n=n):
                    self.assertEqual(
                        translator.ngettext("%(count)s reply", "%(count)s replies", n),
                        i18n.ngettext_msg(locale, "%(count)s reply", "%(count)s replies", n),
                    )
            self.assertIs(translator.catalog, i18n.get_json_catalog(locale))

    def test_set_supported_locales_clears_translator_cache(self):
        ja_translator = i18n.get_translator("ja")
        self.assertEqual(ja_translator.locale, "ja")

        i18n.set_supported_locales("en,de")
        fallback_translator = i18n.get_translator("ja")
        self.assertEqual(fallback_translator.locale, "en")
        self.assertIsNot(fallback_translator, ja_translator)

    def test_canonical_cached_locale_fast_paths_without_normalize_supported(self):
        uk_catalog = i18n.get_json_catalog("uk")
        zh_catalog = i18n.get_json_catalog("zh-CN")
        uk_translator = i18n.get_translator("uk")

        with patch.object(i18n, "normalize_supported", side_effect=AssertionError("normalize_supported called")):
            self.assertIs(i18n.get_json_catalog("uk"), uk_catalog)
            self.assertIs(i18n.get_json_catalog("zh-CN"), zh_catalog)
            self.assertIs(i18n.get_translator("uk"), uk_translator)
            self.assertEqual(i18n.gettext_msg("uk", "Likes"), uk_translator.gettext("Likes"))
            self.assertEqual(
                i18n.ngettext_msg("uk", "%(count)s reply", "%(count)s replies", 2),
                "%(count)s відповіді",
            )

        i18n.set_supported_locales("en,de")
        self.assertIs(i18n.get_json_catalog("uk"), i18n.get_json_catalog("en"))


if __name__ == "__main__":
    unittest.main()
