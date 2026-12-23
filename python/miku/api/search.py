# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Bilibili search module.

Drop-in replacement for ``bilibili_api.search``.  The parameter handling,
enums and the raw result dict returned by ``search_by_type`` mimic the
upstream ``bilibili-api-python`` package (v17.4.2) so that behaviour matches
exactly.  Requests are made with ``curl_cffi`` (Chrome impersonation) so
Bilibili's risk control serves full results instead of truncating them --
the same approach used by the comment module.
"""

import random
import sys
from enum import Enum
from urllib.parse import quote, urlsplit

from miku.core.bili_locale import build_bili_locale_params

from .client import (
    Api,
    build_chrome_headers,
)
from .exceptions import ArgsException

__all__ = [
    "SearchObjectType",
    "OrderVideo",
    "OrderLiveRoom",
    "OrderArticle",
    "OrderUser",
    "CategoryTypePhoto",
    "CategoryTypeArticle",
    "search",
    "search_by_type",
]


def _debug(*args):
    print("[search]", *args, file=sys.stderr, flush=True)


class SearchObjectType(Enum):
    """
    Search object.
    + VIDEO : video
    + BANGUMI : bangumi
    + FT : film & TV
    + LIVE : live
    + ARTICLE : article
    + TOPIC : topic
    + USER : user
    + LIVEUSER : live room user
    """

    VIDEO = "video"
    BANGUMI = "media_bangumi"
    FT = "media_ft"
    LIVE = "live"
    ARTICLE = "article"
    TOPIC = "topic"
    USER = "bili_user"
    LIVEUSER = "live_user"
    PHOTO = "photo"


class OrderVideo(Enum):
    """
    Video search order
    + TOTALRANK : comprehensive
    + CLICK : most clicks
    + PUBDATE : latest published
    + DM : most danmaku
    + STOW : most favorites
    + SCORES : most comments
    Ps: the order_sort field in the API determines ascending vs descending
    """

    TOTALRANK = "totalrank"
    CLICK = "click"
    PUBDATE = "pubdate"
    DM = "dm"
    STOW = "stow"
    SCORES = "scores"


class OrderLiveRoom(Enum):
    """
    Live room search order
    + NEWLIVE latest streams
    + ONLINE comprehensive
    """

    NEWLIVE = "live_time"
    ONLINE = "online"


class OrderArticle(Enum):
    """
    Article sort order
    + TOTALRANK : comprehensive
    + CLICK : most clicks
    + PUBDATE : latest published
    + ATTENTION : most likes
    + SCORES : most comments
    """

    TOTALRANK = "totalrank"
    PUBDATE = "pubdate"
    CLICK = "click"
    ATTENTION = "attention"
    SCORES = "scores"


class OrderUser(Enum):
    """
    User search sort order
    + FANS : sort by follower count
    + LEVEL : sort by level
    """

    FANS = "fans"
    LEVEL = "level"


class CategoryTypePhoto(Enum):
    """
    Photo category
    + All: all
    + DrawFriend: illustrators
    + PhotoFriend: photography
    """

    All = 0
    DrawFriend = 2
    PhotoFriend = 1


class CategoryTypeArticle(Enum):
    """
    Article category
    + All: all
    + Anime: anime
    + Game: gaming
    + TV: TV
    + Life: life
    + Hobby: hobbies
    + LightNovel: light novels
    + Technology: technology
    """

    All = 0
    Anime = 2
    Game = 1
    TV = 28
    Life = 3
    Hobby = 29
    LightNovel = 16
    Technology = 17


# curl_cffi impersonates a real browser TLS/HTTP2 fingerprint which Bilibili's
# risk control trusts (the same as the comment module uses). Search endpoints
# are wbi-signed; see .client._enc_wbi / _get_mixin_key. Headers are the full
# ordered Chrome set (see .client.build_chrome_headers); search-page calls
# carry the search origin + keyword referer, other hosts get a generic root.
_MAIN_ORIGIN = "https://www.bilibili.com"
_SEARCH_ORIGIN = "https://search.bilibili.com"


def _headers_for(url: str, params: dict) -> dict:
    host = (urlsplit(url).hostname or "").lower()
    keyword = params.get("keyword") or params.get("term")
    if host == "api.bilibili.com" and keyword:
        return build_chrome_headers(
            origin=_SEARCH_ORIGIN,
            referer=f"{_SEARCH_ORIGIN}/all?keyword={quote(str(keyword))}",
        )
    if host == "s.search.bilibili.com" or host.endswith(".s.search.bilibili.com"):
        referer = f"{_SEARCH_ORIGIN}/all?keyword={quote(str(keyword))}" if keyword else _SEARCH_ORIGIN + "/"
        return build_chrome_headers(origin=_SEARCH_ORIGIN, referer=referer)
    return build_chrome_headers(origin=_MAIN_ORIGIN, referer=_MAIN_ORIGIN + "/")


async def _api_get(url: str, params: dict, wbi: bool = False) -> dict:
    """GET JSON via Api(..., curl=True, send_cookies=False, timeout=10.0).

    ``None``-valued params are dropped so they are neither signed nor sent.
    """
    clean = {k: v for k, v in params.items() if v is not None}
    return await (
        Api(
            url=url,
            method="GET",
            verify=False,
            wbi=wbi,
            curl=True,
            send_cookies=False,
            timeout=10.0,
            headers=_headers_for(url, clean),
        )
        .update_params(**clean)
        .result
    )


def _to_timestamps(time_start: str, time_end: str):
    """
    Convert ``"YYYY-MM-DD"`` strings into a pair of unix timestamps.

    Faithful port of ``bilibili_api.utils.utils.to_timestamps``.
    """
    import datetime

    start = int(datetime.datetime.strptime(time_start, "%Y-%m-%d").timestamp())
    end = int(datetime.datetime.strptime(time_end, "%Y-%m-%d").timestamp())
    return start, end


async def search(keyword: str, page: int = 1) -> dict:
    """
    Search on web with only a keyword, returning the raw dict

    Args:
        keyword (str): search keyword

        page    (int): page number. Defaults to 1.

    Returns:
        dict: raw result returned by the API
    """
    params = {"keyword": keyword, "page": page}
    return await _api_get("https://api.bilibili.com/x/web-interface/wbi/search/all/v2", params, wbi=True)


async def search_by_type(  # noqa: C901 - faithful port of upstream param logic
    keyword: str,
    search_type: SearchObjectType | None = None,
    order_type: OrderUser | OrderLiveRoom | OrderArticle | OrderVideo | None = None,
    time_range: int = -1,
    video_zone_type: int | None = None,
    order_sort: int | None = None,
    category_id: CategoryTypeArticle | CategoryTypePhoto | int | None = None,
    time_start: str | None = None,
    time_end: str | None = None,
    page: int = 1,
    page_size: int = 42,
    bili_locale: str | None = None,
) -> dict:
    """
    Search with zone, type, video duration and other filters, returning the raw dict

    Types: video, bangumi (media_bangumi), film & TV (media_ft), live, live room user (live_user),
    article, topic, user (bili_user)

    Args:
        keyword          (str): search keyword
        search_type      (SearchObjectType | None, optional): search type
        order_type       (OrderUser | OrderLiveRoom | OrderArticle | OrderVideo | None, optional): sort order  # noqa: E501
        time_range       (int, optional): duration filter in minutes, auto-mapped to a range bucket, video search only  # noqa: E501
        video_zone_type  (int | None, optional): zone filter, tid value
        order_sort       (int | None, optional): user sort direction, 0 descending (default), 1 ascending
        category_id      (CategoryTypeArticle | CategoryTypePhoto | int | None, optional): article/photo category filter  # noqa: E501
        time_start       (str, optional): start date filter, use with time_end, format: "YYYY-MM-DD"
        time_end         (str, optional): end date filter, use with time_start, format: "YYYY-MM-DD"
        page             (int, optional): page number
        page_size        (int, optional): items per page

    Returns:
        dict: raw result returned by the API
    """
    params = {
        "keyword": keyword,
        "page": page,
        "page_size": page_size,
        "qv_id": "".join(
            random.choice("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(32)
        ),
        "web_location": "1430654",
    }
    locale_params = build_bili_locale_params(bili_locale)
    if locale_params:
        params.update(locale_params)
    if search_type:
        params["search_type"] = search_type.value
    else:
        raise ArgsException("Missing search_type")
        # params["search_type"] = SearchObjectType.VIDEO.value
    # category_id
    if search_type.value == SearchObjectType.ARTICLE.value or search_type.value == SearchObjectType.PHOTO.value:
        if category_id:
            if isinstance(category_id, int):
                params["category_id"] = category_id
            else:
                params["category_id"] = category_id.value
    # time_code
    if search_type.value == SearchObjectType.VIDEO.value:
        if time_range > 60:
            time_code = 4
        elif 30 < time_range <= 60:
            time_code = 3
        elif 10 < time_range <= 30:
            time_code = 2
        elif 0 < time_range <= 10:
            time_code = 1
        else:
            time_code = 0
        params["duration"] = time_code
    # zone_type
    if video_zone_type:
        if isinstance(video_zone_type, int):
            params["tids"] = video_zone_type
        else:
            # Accept raw tid values or any object exposing `.value` (mirrors
            # the upstream VideoZoneTypes handling).
            params["tids"] = getattr(video_zone_type, "value", video_zone_type)
    # order_type
    if order_type:
        params["order"] = order_type.value
    # order_sort
    if search_type.value == SearchObjectType.USER.value:
        params["order_sort"] = order_sort
    # time setting
    if time_start and time_end:
        time_stamp = _to_timestamps(time_start, time_end)
        params["pubtime_begin_s"] = time_stamp[0]
        params["pubtime_end_s"] = time_stamp[1]
    return await _api_get("https://api.bilibili.com/x/web-interface/wbi/search/type", params, wbi=True)
