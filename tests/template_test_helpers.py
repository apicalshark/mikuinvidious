# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared Jinja2 test environment builder for template unit tests."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT / "templates"


def create_template_env(
    *,
    autoescape: bool = False,
    include_base_globals: bool = False,
    globals: Mapping[str, Any] | None = None,
    filters: Mapping[str, Any] | None = None,
) -> Environment:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=autoescape)
    env.globals["_"] = lambda s: s
    if include_base_globals:
        env.globals.update(
            {
                "locale": "en",
                "i18n_catalog": {},
                "csrf_token": "test-csrf",
                "csp_nonce": "test-nonce",
                "asset_version": "1",
                "site_url": "http://localhost:8888",
                "default_accent": "#a85383",
                "app_version": "test",
                "privacy_enabled": False,
                "commit_url": "",
                "git_commit": "",
                "supported_locales": [("en", "English")],
                "locale_choices": [("en", "English")],
                "request": SimpleNamespace(args={}, path="/"),
            }
        )
    from miku.ui.filters import (
        _PIC_AVATAR_SUFFIX,
        _PIC_BACKDROP_SUFFIX,
        _PIC_PENDANT_SUFFIX,
        _PIC_POSTER_SUFFIX,
        _PIC_THUMB_SM_SUFFIX,
        _append_bili_resize_suffix,
        _build_pic_resize_suffix,
        _unwrap_proxy_pic_url,
    )

    env.filters.update(
        {
            "pic": lambda s: s,
            "pic_poster": lambda s: env.filters["pic"](
                _append_bili_resize_suffix(_unwrap_proxy_pic_url(s), _PIC_POSTER_SUFFIX)
            ),
            "pic_thumb_sm": lambda s: env.filters["pic"](
                _append_bili_resize_suffix(_unwrap_proxy_pic_url(s), _PIC_THUMB_SM_SUFFIX)
            ),
            "pic_avatar": lambda s: env.filters["pic"](
                _append_bili_resize_suffix(_unwrap_proxy_pic_url(s), _PIC_AVATAR_SUFFIX)
            ),
            "pic_pendant": lambda s: env.filters["pic"](
                _append_bili_resize_suffix(_unwrap_proxy_pic_url(s), _PIC_PENDANT_SUFFIX)
            ),
            "pic_backdrop": lambda s: env.filters["pic"](
                _append_bili_resize_suffix(_unwrap_proxy_pic_url(s), _PIC_BACKDROP_SUFFIX)
            ),
            "pic_resized": lambda s, w, h=None, crop=False: env.filters["pic"](
                _append_bili_resize_suffix(_unwrap_proxy_pic_url(s), _build_pic_resize_suffix(w, h, bool(crop)))
            ),
            "date": lambda s: s,
            "intsep": lambda s: str(s),
            "secdur": lambda s: str(s),
            "format_desc": lambda s: s,
            "reply_content": lambda s, **_kw: s,
            "reply_pictures": lambda s: [],
            "ugc_season": lambda s: None,
            "danmaku_url": lambda s: f"/res/danmaku/s/test/{s}",
            "subtitle_url": lambda s: f"/res/subtitle/s/test/{s}",
        }
    )
    if globals:
        env.globals.update(globals)
    if filters:
        env.filters.update(filters)
    return env
