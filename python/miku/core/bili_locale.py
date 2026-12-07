# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bilibili overseas locale registry and API parameter builders."""

import json

BILIBILI_LOCALES: tuple[tuple[str, str, str, str | None], ...] = (
    ("zh-Hans", "简体中文", "zh", "Hans"),
    ("zh-Hant", "繁體中文", "zh", "Hant"),
    ("en", "English", "en", None),
    ("ja", "日本語", "ja", None),
    ("th", "ภาษาไทย", "th", None),
    ("ar", "العربية", "ar", None),
    ("pt", "Português", "pt", None),
    ("es", "Español", "es", None),
    ("id", "Bahasa Indonesia", "id", None),
    ("ms", "Bahasa Melayu", "ms", None),
    ("ru", "Русский", "ru", None),
    ("tr", "Türkçe", "tr", None),
    ("vi", "Tiếng Việt", "vi", None),
)

_LOCALE_BY_LOWER: dict[str, tuple[str, str, str | None]] = {
    code.lower(): (code, language, script) for code, _label, language, script in BILIBILI_LOCALES
}

BILIBILI_LOCALE_URL_SEGMENTS: tuple[str, ...] = tuple(
    dict.fromkeys(seg for code, *_ in BILIBILI_LOCALES for seg in (code, code.lower()))
)

_BILI_DEVICE_REQ_JSON = json.dumps(
    {"platform": "web", "device": "pc", "spmid": "333.1007", "mobi_app": "web_i"},
    separators=(",", ":"),
)


def normalize_bili_locale(raw: str | None) -> str | None:
    if not isinstance(raw, str):
        return None
    entry = _LOCALE_BY_LOWER.get(raw.strip().lower())
    return entry[0] if entry else None


def build_bili_locale_params(locale: str | None, *, spmid: str = "333.1007") -> dict[str, str]:
    if not isinstance(locale, str):
        return {}
    entry = _LOCALE_BY_LOWER.get(locale.strip().lower())
    if entry is None:
        return {}
    _code, language, script = entry
    c_locale: dict[str, str] = {"language": language}
    if script:
        c_locale["script"] = script
    device_json = (
        _BILI_DEVICE_REQ_JSON
        if spmid == "333.1007"
        else json.dumps(
            {"platform": "web", "device": "pc", "spmid": spmid, "mobi_app": "web_i"},
            separators=(",", ":"),
        )
    )
    return {
        "x-bili-locale-json": json.dumps(
            {"c_locale": c_locale, "always_translate": True},
            separators=(",", ":"),
        ),
        "x-bili-device-req-json": device_json,
    }
