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


def normalize_bili_locale(raw: str | None) -> str | None:
    if not isinstance(raw, str):
        return None
    entry = _LOCALE_BY_LOWER.get(raw.strip().lower())
    return entry[0] if entry else None


def is_bili_locale_enabled(conf: dict | None = None) -> bool:
    if conf is None:
        from miku.state import appconf

        conf = appconf
    bili_conf = conf.get("bili") if isinstance(conf, dict) else None
    if not isinstance(bili_conf, dict):
        return True
    val = bili_conf.get("locale_enabled", True)
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() == "true"


def get_default_bili_locale(conf: dict | None = None) -> str | None:
    if conf is None:
        from miku.state import appconf

        conf = appconf
    bili_conf = conf.get("bili") if isinstance(conf, dict) else None
    if not isinstance(bili_conf, dict):
        return None
    return normalize_bili_locale(bili_conf.get("default_locale"))


def resolve_bili_locale(
    cookie_val: str | None,
    *,
    enabled: bool = True,
    default_locale: str | None = None,
) -> str | None:
    if not enabled:
        return None
    if isinstance(cookie_val, str):
        cleaned = cookie_val.strip().lower()
        if cleaned == "off":
            return None
        normalized = normalize_bili_locale(cleaned)
        if normalized is not None:
            return normalized
    return normalize_bili_locale(default_locale)


def get_request_bili_locale(cookies, conf: dict | None = None) -> str | None:
    return resolve_bili_locale(
        cookies.get("bili_locale") if cookies is not None else None,
        enabled=is_bili_locale_enabled(conf),
        default_locale=get_default_bili_locale(conf),
    )


def build_bili_locale_params(locale: str | None) -> dict[str, str]:
    if not isinstance(locale, str):
        return {}
    entry = _LOCALE_BY_LOWER.get(locale.strip().lower())
    if entry is None:
        return {}
    _code, language, script = entry
    c_locale: dict[str, str] = {"language": language}
    if script:
        c_locale["script"] = script
    return {
        "x-bili-locale-json": json.dumps(
            {"c_locale": c_locale, "always_translate": True},
            separators=(",", ":"),
        ),
    }
