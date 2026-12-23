# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Theme and localization template rendering engine."""

from __future__ import annotations

import os
import re
import urllib.parse
from pathlib import Path
from typing import Any

from quart import current_app, g, has_request_context, render_template, request

from miku.core.config import compute_commit_url, downloads_allowed, is_privacy_enabled_async

_THEME_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
_HEX_ACCENT_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_DEFAULT_THEMES_DIR = str(Path(__file__).resolve().parent.parent.parent.parent / "templates" / "themes")
_INSTALLED_THEMES_CACHE: dict[str, frozenset[str]] = {}

PRESET_ACCENT_MAP = {
    "sakura": "#a85383",
    "bili_pink": "#fb7299",
    "bili_blue": "#00aeec",
    "miku": "#39c5bb",
    "orange": "#ff7a00",
    "lavender": "#795290",
    "ocean": "#2563eb",
}


def clear_theme_cache() -> None:
    _INSTALLED_THEMES_CACHE.clear()


def _get_installed_themes(themes_dir: str) -> frozenset[str]:
    cached = _INSTALLED_THEMES_CACHE.get(themes_dir)
    if cached is not None:
        return cached
    themes: set[str] = set()
    try:
        with os.scandir(themes_dir) as entries:
            for entry in entries:
                if _THEME_RE.match(entry.name) and entry.is_dir():
                    themes.add(entry.name)
    except OSError:
        pass
    frozen = frozenset(themes)
    _INSTALLED_THEMES_CACHE[themes_dir] = frozen
    return frozen


def _template_renders_footer(fp: str) -> bool:
    return not fp.lstrip("/").startswith("components/")


def detect_theme(
    default_theme: str = "modern",
    root_path: str | None = None,
    theme_override: str | None = None,
) -> str:
    """Determine the theme of the user's request.

    Falls back to 'modern' if the requested theme contains invalid characters,
    traversal sequences, or if the directory does not exist.
    """
    import miku.state as shared

    raw_theme = (
        theme_override
        or request.args.get("theme")
        or request.cookies.get("theme")
        or shared.appconf.get("display", {}).get("default_theme", default_theme)
    )
    if not raw_theme or not _THEME_RE.match(raw_theme):
        return "modern"

    if root_path is not None:
        themes_dir = os.path.normpath(os.path.join(root_path, "../templates/themes"))
    elif current_app and current_app.template_folder:
        themes_dir = os.path.normpath(os.path.join(current_app.template_folder, "themes"))
    else:
        themes_dir = _DEFAULT_THEMES_DIR

    if raw_theme not in _get_installed_themes(themes_dir):
        return "modern"
    return raw_theme


def detect_locale(default_locale: str = "en") -> str:
    """Resolve UI locale: ?lang= > lang cookie > Accept-Language > default."""
    if has_request_context():
        cached = getattr(g, "locale", None)
        if cached:
            return cached

    import miku.state as shared
    from miku.ui.i18n import detect_locale as _detect

    def_loc = shared.appconf.get("display", {}).get("default_locale", default_locale)
    locale = _detect(
        request.args.get("lang"),
        request.cookies.get("lang"),
        request.headers.get("Accept-Language"),
        def_loc,
    )
    if has_request_context():
        g.locale = locale
    return locale


async def render_template_with_theme(fp: str, *, include_csrf: bool = False, **kwargs: Any) -> str:
    """Render a template with theming, accent color, and localization support."""
    import miku.state as shared
    from miku.ui.i18n import get_translator

    if include_csrf and "csrf_token" not in kwargs:
        from miku.core.csrf import get_csrf_token

        kwargs["csrf_token"] = await get_csrf_token()

    explicit_theme = kwargs.pop("theme", None)
    t = detect_theme(theme_override=explicit_theme if isinstance(explicit_theme, str) else None)
    locale = detect_locale()
    translator = get_translator(locale)
    gettext = translator.gettext
    ngettext = translator.ngettext

    # Translate standard UI response messages
    for key in ("status", "desc", "suggest", "message", "error"):
        val = kwargs.get(key)
        if isinstance(val, str):
            kwargs[key] = gettext(val)

    repo_url = (
        shared.appconf.get("site", {}).get("site_modified_source_code_url")
        or "https://0xacab.org/johnxina/mikuinvidious"
    )
    commit_url = compute_commit_url(repo_url, shared.GIT_COMMIT)

    cookie_accent = None
    try:
        raw_cookie = request.cookies.get("m3_seed")
        if raw_cookie:
            unquoted = urllib.parse.unquote(raw_cookie).strip()
            if unquoted in PRESET_ACCENT_MAP:
                cookie_accent = PRESET_ACCENT_MAP[unquoted]
            elif _HEX_ACCENT_RE.match(unquoted):
                cookie_accent = unquoted.lower()
    except Exception:
        pass

    raw_default_accent = shared.appconf.get("display", {}).get("default_accent", "#a85383")
    if isinstance(raw_default_accent, str) and _HEX_ACCENT_RE.match(raw_default_accent.strip()):
        site_default_accent = raw_default_accent.strip().lower()
    else:
        site_default_accent = "#a85383"
    render_fn = getattr(shared, "render_template", render_template)

    if "privacy_enabled" in kwargs:
        privacy_enabled = bool(kwargs["privacy_enabled"])
    elif _template_renders_footer(fp):
        privacy_enabled = await is_privacy_enabled_async(shared.appconf)
    else:
        privacy_enabled = False

    site_ctx = {
        **shared.appconf.get("site", {}),
        "site_allow_download": downloads_allowed(shared.appconf),
        "privacy_enabled": privacy_enabled,
        **kwargs,
    }
    return await render_fn(
        f"themes/{t}/{fp}",
        proxy_status=shared.appconf.get("proxy", {}),
        locale=locale,
        asset_version=shared.ASSET_VERSION,
        app_version=shared.APP_VERSION,
        git_commit=shared.GIT_COMMIT,
        commit_url=commit_url,
        default_accent=site_default_accent,
        user_accent=cookie_accent,
        _=gettext,
        gettext=gettext,
        ngettext=ngettext,
        i18n_catalog=translator.catalog,
        **site_ctx,
    )
