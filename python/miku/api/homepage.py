# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Bilibili homepage module.

Minimal drop-in for ``bilibili_api.homepage`` covering get_videos as used
by MikuInvidious.
"""

from miku.core.bili_locale import build_bili_locale_params

from .client import Api
from .credential import Credential

__all__ = ["get_videos"]


async def get_videos(credential=None, *, bili_locale: str | None = None) -> dict:
    credential = credential if credential is not None else Credential()
    api = Api(
        url="https://api.bilibili.com/x/web-interface/wbi/index/top/feed/rcmd",
        method="GET",
        verify=False,
        wbi=True,
        credential=credential,
    )
    locale_params = build_bili_locale_params(bili_locale)
    if locale_params:
        api.update_params(
            web_location="1430650",
            feed_version="V8",
            homepage_ver="1",
            ps=12,
            **locale_params,
        )
    return await api.result
