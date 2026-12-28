# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Bilibili user module.

Minimal drop-in for ``bilibili_api.user`` covering get_user_info,
get_videos and get_articles as used by MikuInvidious.
"""

from enum import Enum

from miku.core.bili_locale import build_bili_locale_params
from miku.media.transformers import format_optional_duration

from .client import Api, build_chrome_headers
from .cooldown import (
    SURFACE_ACC_INFO,
    SURFACE_APP_CURSOR,
    SURFACE_ARC_SEARCH,
    RiskCooldownTracker,
)
from .credential import Credential
from .exceptions import ArgsException, is_risk_error
from .validation import parse_positive_id
from .video import _get_dm_img_params

__all__ = ["User", "VideoOrder", "ArticleOrder", "reset_risk_cooldowns"]

_SPACE_ORIGIN = "https://space.bilibili.com"
_SPACE_DEVICE_REQ_JSON = '{"platform":"web","device":"pc","spmid":"333.1387","mobi_app":"web_i"}'

_risk_cooldowns = RiskCooldownTracker()


def reset_risk_cooldowns() -> None:
    """Clear all process-local user API risk-control cooldown state."""
    _risk_cooldowns.reset()


def _space_headers(mid) -> dict:
    """Browser-exact headers for space pages (origin + profile referer).

    Attaches DedeUserID=1 if no credential cookie is present to prevent
    Bilibili's risk control gateway from dropping anonymous requests on
    /x/space/wbi/arc/search with HTTP 412.
    """
    headers = build_chrome_headers(origin=_SPACE_ORIGIN, referer=f"{_SPACE_ORIGIN}/{mid}")
    headers["Cookie"] = "DedeUserID=1"
    return headers


class VideoOrder(Enum):
    """Video submission sort order."""

    PUBDATE = "pubdate"
    CLICK = "click"
    STOW = "stow"


class ArticleOrder(Enum):
    """Article sort order."""

    PUBDATE = "publish_time"
    FAVORITE = "favorite"
    VIEW = "view"


def _normalize_page_arg(value, default: int, name: str) -> int:
    if isinstance(value, bool):
        raise ArgsException(f"{name} must be an integer, not bool")
    if isinstance(value, float):
        raise ArgsException(f"{name} must be an integer, not float")
    try:
        parsed = int(value)
    except TypeError, ValueError:
        return default
    return max(parsed, 1)


class User:
    def __init__(self, uid=None, name=None, credential=None):
        if uid is not None:
            self.uid = parse_positive_id(uid, "uid")
        elif name is not None:
            self.name = name
            self.uid = None
        else:
            raise ArgsException("One of uid and name must be provided")
        self.credential = credential if credential is not None else Credential()
        # Per-surface risk-control flags so concurrent asyncio.gather() calls
        # (get_user_info + get_videos) never clobber each other's degraded state.
        # Views read _degraded to tell "throttled, content missing" apart from
        # a genuinely empty channel. Per-request instances only — never cached.
        self._info_degraded = False
        self._videos_degraded = False
        self._articles_degraded = False
        # Preserve swallowed video-fetch failures for the neutral empty state.
        self._videos_load_failed = False
        self._cursor_empty_outcome: tuple[bool, bool] | None = None

    @property
    def _degraded(self) -> bool:
        return self._info_degraded or self._videos_degraded or self._articles_degraded

    @_degraded.setter
    def _degraded(self, value: bool) -> None:
        if value:
            self._info_degraded = True
        else:
            self._info_degraded = False
            self._videos_degraded = False
            self._articles_degraded = False

    async def get_user_info(self) -> dict:
        lease = _risk_cooldowns.acquire(SURFACE_ACC_INFO, self.credential, use_credential=False)
        primary_empty_or_gated = False
        try:
            if lease is not None:
                # Space endpoints are the most risk-controlled read surface (dm_img
                # fingerprint required; 412/-352 from datacenter IPs). Param set is
                # bundle-exact (fresh-space index-*.js: `{mid, token, platform: "web",
                # web_location: 1550101, x-bili-device-req-json}` + RISK_USER_LOG dm_img_*).
                params = {
                    "mid": self.uid,
                    "token": "",
                    "platform": "web",
                    "web_location": 1550101,
                    "x-bili-device-req-json": _SPACE_DEVICE_REQ_JSON,
                }
                params.update(_get_dm_img_params(fingerprint=True))
                api = {
                    "url": "https://api.bilibili.com/x/space/wbi/acc/info",
                    "method": "GET",
                    "verify": False,
                    "headers": _space_headers(self.uid),
                    "curl": True,
                }
                try:
                    result = await Api(**api, credential=self.credential, wbi=True).update_params(**params).result
                    if isinstance(result, dict) and (result.get("name") or result.get("face")):
                        lease.record_success()
                        return result
                    # Empty / risk-controlled result (e.g. v_voucher gate) -> fall through
                    primary_empty_or_gated = True
                except Exception as e:
                    if is_risk_error(e):
                        self._info_degraded = True
                        lease.record_failure()
                    else:
                        lease.release()
            # /x/space/wbi/acc/info is often risk-controlled / IP-blocked (412/-352)
            # from datacenter IPs. PipePipe uses the non-wbi /x/web-interface/card
            # endpoint instead, which serves the same profile fields and is not
            # IP-gated. Normalize its data.card into the space.html shape.
            card_api = {
                "url": "https://api.bilibili.com/x/web-interface/card",
                "method": "GET",
                "verify": False,
            }
            last = None
            for _ in range(2):
                try:
                    result = (
                        await Api(**card_api, credential=self.credential, wbi=False)
                        .update_params(photo=True, mid=self.uid)
                        .result
                    )
                    result = result if isinstance(result, dict) else {}
                    card = result.get("card")
                    if isinstance(card, dict):
                        card = dict(card)
                        card.setdefault("mid", str(self.uid))
                        if primary_empty_or_gated and lease is not None and (card.get("name") or card.get("face")):
                            lease.record_failure()
                        return card
                except Exception as e:
                    last = e
                    if is_risk_error(e):
                        self._info_degraded = True
            if last is not None:
                raise last
            return {}
        finally:
            if lease is not None:
                lease.release()

    async def get_videos(
        self, tid=0, pn=1, ps=30, keyword="", order=VideoOrder.PUBDATE, *, bili_locale: str | None = None
    ) -> dict:
        self._videos_load_failed = False
        self._videos_degraded = False
        if isinstance(order, VideoOrder):
            order = order.value
        pn = _normalize_page_arg(pn, 1, "pn")
        ps = _normalize_page_arg(ps, 30, "ps")
        lease = _risk_cooldowns.acquire(SURFACE_ARC_SEARCH, self.credential, use_credential=False)
        primary_empty_or_gated = False
        primary_result = None
        primary_risk_gated = False
        try:
            if lease is None:
                self._videos_degraded = True
            else:
                # Bundle-exact (fresh-space video tab): e1({pn, ps, tid, special_type,
                # order, mid, index: 0, keyword}) + {order_avoided: "true" (STRING —
                # bool True encodes as 1 and mismatches), platform: "web",
                # web_location: 333.1387 (tab spm)} + dm_img_*.
                params = {
                    "mid": self.uid,
                    "ps": ps,
                    "tid": tid,
                    "pn": pn,
                    "keyword": keyword,
                    "order": order,
                    "order_avoided": "true",
                    "platform": "web",
                    "web_location": 333.1387,
                    "x-bili-device-req-json": _SPACE_DEVICE_REQ_JSON,
                    "special_type": "",
                    "index": 0,
                }
                locale_params = build_bili_locale_params(bili_locale)
                if locale_params:
                    params.update(locale_params)
                params.update(_get_dm_img_params(fingerprint=True))
                api = {
                    "url": "https://api.bilibili.com/x/space/wbi/arc/search",
                    "method": "GET",
                    "verify": False,
                    "headers": _space_headers(self.uid),
                    "curl": True,
                }
                try:
                    result = await Api(**api, credential=self.credential, wbi=True).update_params(**params).result
                    if isinstance(result, dict):
                        lst = result.get("list")
                        vlist = lst.get("vlist") if isinstance(lst, dict) else None
                        if isinstance(vlist, list) and vlist:
                            for item in vlist:
                                if isinstance(item, dict):
                                    item["duration"] = format_optional_duration(
                                        item.get("duration") or item.get("length")
                                    )
                            lease.record_success()
                            return result
                        if result.get("v_voucher") or not isinstance(vlist, list):
                            primary_risk_gated = True
                        else:
                            primary_result = result
                    else:
                        primary_risk_gated = True
                    primary_empty_or_gated = True
                except Exception as e:
                    if is_risk_error(e):
                        self._videos_degraded = True
                        lease.record_failure()
                    else:
                        self._videos_load_failed = True
                        lease.release()
            self._cursor_empty_outcome = None
            if pn == 1 and not keyword and not tid:
                cursor_res = await self.get_videos_app_cursor(order=order, ps=ps)
                if cursor_res is not None:
                    if primary_empty_or_gated and lease is not None:
                        lease.record_failure()
                    return cursor_res
            if tid != 0 or order != "pubdate":
                if primary_result is not None and not primary_risk_gated:
                    if lease is not None:
                        lease.record_success()
                    self._videos_degraded = False
                    self._videos_load_failed = False
                    return primary_result
                if (primary_empty_or_gated or primary_risk_gated) and not self._videos_load_failed:
                    self._videos_degraded = True
                return {
                    "list": {"vlist": []},
                    "page": {"count": 0, "pn": pn, "ps": ps},
                }
            fallback_res = await self.get_videos_fallback(pn=pn, ps=ps, keyword=keyword)
            if fallback_res.get("list", {}).get("vlist"):
                if primary_empty_or_gated and lease is not None:
                    lease.record_failure()
                if self._cursor_empty_outcome is not None:
                    _, cursor_was_probe = self._cursor_empty_outcome
                    _risk_cooldowns.record_failure(
                        SURFACE_APP_CURSOR, self.credential, is_probe=cursor_was_probe, use_credential=False
                    )
            return fallback_res
        finally:
            self._cursor_empty_outcome = None
            if lease is not None:
                lease.release()

    async def get_videos_app_cursor(self, order="pubdate", last_aid: int = 0, ps: int = 20) -> dict | None:
        import hashlib
        import time
        from urllib.parse import urlencode

        from miku.api.bvid import av2bv

        if isinstance(order, VideoOrder):
            order = order.value
        ps = _normalize_page_arg(ps, 20, "ps")
        self._cursor_empty_outcome = None
        lease = _risk_cooldowns.acquire(SURFACE_APP_CURSOR, self.credential, use_credential=False)
        if lease is None:
            return None
        app_key = "1d8b6e7d45233436"
        app_sec = "560c52ccd288fed045859ed18bffd973"
        api = {
            "url": "https://app.bilibili.com/x/v2/space/archive/cursor",
            "method": "GET",
            "verify": False,
            "headers": _space_headers(self.uid),
            "curl": True,
        }
        vlist = []
        seen_bvids: set[str] = set()
        cursor_aid = last_aid
        total = 0
        max_hops = 3
        risk_failed = False
        try:
            for _ in range(max_hops):
                params = {
                    "appkey": app_key,
                    "mobi_app": "android",
                    "order": order or "pubdate",
                    "ps": str(ps),
                    "ts": str(int(time.time())),
                    "vmid": str(self.uid),
                }
                if cursor_aid > 0:
                    params["aid"] = str(cursor_aid)
                query = urlencode(sorted(params.items()))
                sign = hashlib.md5((query + app_sec).encode("utf-8"), usedforsecurity=False).hexdigest()
                try:
                    data = (
                        await Api(**api, credential=self.credential, wbi=False)
                        .update_params(**params, sign=sign)
                        .result
                    )
                except Exception as e:
                    if is_risk_error(e):
                        risk_failed = True
                        lease.record_failure()
                    if not vlist:
                        if is_risk_error(e):
                            self._videos_degraded = True
                        else:
                            self._videos_load_failed = True
                        return None
                    break
                data = data if isinstance(data, dict) else {}
                items = data.get("item")
                if not isinstance(items, list) or not items:
                    break
                try:
                    page_total = int(data.get("count") or 0)
                except TypeError, ValueError:
                    page_total = 0
                if page_total > total:
                    total = page_total
                next_aid = 0
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    raw_param = item.get("param")
                    try:
                        aid = int(raw_param)
                    except TypeError, ValueError:
                        aid = 0
                    if aid > 0:
                        next_aid = aid
                    if item.get("goto") != "av":
                        continue
                    bvid = item.get("bvid") or ""
                    if not bvid and aid > 0:
                        try:
                            bvid = av2bv(aid)
                        except ArgsException, TypeError, ValueError:
                            bvid = ""
                    if not bvid or bvid in seen_bvids:
                        continue
                    seen_bvids.add(bvid)
                    vlist.append(
                        {
                            "aid": aid,
                            "bvid": bvid,
                            "title": item.get("title", ""),
                            "pic": (item.get("cover") or "").replace("http://", "https://", 1),
                            "duration": format_optional_duration(item.get("duration")),
                            "created": item.get("ctime", 0),
                            "play": item.get("play", 0),
                            "comment": item.get("danmaku", 0),
                            "mid": self.uid,
                            "author": item.get("author", "") or "",
                            "desc": "",
                        }
                    )
                if len(vlist) >= ps or (total > 0 and len(vlist) >= total) or data.get("has_next") is False:
                    break
                if next_aid <= 0 or next_aid == cursor_aid:
                    break
                cursor_aid = next_aid
            if not vlist:
                if not risk_failed:
                    self._cursor_empty_outcome = (True, lease.is_probe)
                return None
            if not risk_failed:
                lease.record_success()
            vlist = vlist[:ps]
            if total < len(vlist):
                total = len(vlist)
            self._videos_load_failed = False
            self._videos_degraded = False
            return {
                "list": {"vlist": vlist},
                "page": {"count": total, "pn": 1, "ps": ps},
            }
        finally:
            lease.release()

    async def get_videos_fallback(self, pn=1, ps=20, keyword="") -> dict:
        """Fetch a user's uploads via the (web) recArchivesByKeywords endpoint.

        Falls back to this when ``arc/search`` is blocked. Normalizes the
        ``data.archives[]`` response into the ``data.list.vlist`` shape the rest
        of the app expects (space.html / space_json_feed).
        """
        pn = _normalize_page_arg(pn, 1, "pn")
        ps = _normalize_page_arg(ps, 20, "ps")
        api = {
            "url": "https://api.bilibili.com/x/series/recArchivesByKeywords",
            "method": "GET",
            "verify": False,
            "headers": _space_headers(self.uid),
            "curl": True,
        }
        data = {}
        for _ in range(2):
            # Fresh device fingerprint (dm_img_*) per attempt, mirroring PipePipe's
            # regenerate-device-on-risk-control retry strategy. Param names are
            # bundle-exact: the key is `orderby`, not `order`.
            params = {
                "mid": self.uid,
                "keywords": keyword or "",
                "orderby": "pubdate",
                "pn": pn,
                "ps": ps,
            }
            params.update(_get_dm_img_params(fingerprint=True))
            try:
                data = await Api(**api, credential=self.credential, wbi=False).update_params(**params).result
                break
            except Exception as e:
                if is_risk_error(e):
                    self._videos_degraded = True
                else:
                    self._videos_load_failed = True
        data = data if isinstance(data, dict) else {}
        archives = data.get("archives", []) if isinstance(data.get("archives"), list) else []
        vlist = []
        for a in archives:
            if not isinstance(a, dict):
                continue
            raw_stat = a.get("stat")
            stat = raw_stat if isinstance(raw_stat, dict) else {}
            raw_pic = a.get("pic")
            pic = raw_pic.replace("http:", "https:") if isinstance(raw_pic, str) else ""
            vlist.append(
                {
                    "aid": a.get("aid"),
                    "bvid": a.get("bvid", ""),
                    "title": a.get("title", ""),
                    "pic": pic,
                    "duration": format_optional_duration(a.get("duration")),
                    "created": a.get("pubdate", a.get("ctime", 0)),
                    "play": stat.get("view", 0),
                    "comment": stat.get("reply", 0),
                    "mid": self.uid,
                    "author": a.get("author", "") or "",
                    "desc": a.get("desc", ""),
                }
            )
        # Match the shape returned by Api.result for the primary arc/search endpoint
        # (which unwraps to the data node): {list: {vlist}, page: {...}}.
        # The recArchivesByKeywords response exposes the real total under
        # data.page.total (mirroring arc/search's page.count) so pagination works.
        raw_page = data.get("page")
        page_info = raw_page if isinstance(raw_page, dict) else {}
        try:
            total = int(page_info.get("total") or len(vlist))
        except TypeError, ValueError:
            total = len(vlist)
        if vlist:
            self._videos_load_failed = False
            self._videos_degraded = False
        return {
            "list": {"vlist": vlist},
            "page": {"count": total, "pn": pn, "ps": ps},
        }

    async def get_articles(self, pn=1, order=ArticleOrder.PUBDATE, ps=30) -> dict:
        if isinstance(order, ArticleOrder):
            order = order.value
        pn = _normalize_page_arg(pn, 1, "pn")
        ps = _normalize_page_arg(ps, 30, "ps")
        params = {"mid": self.uid, "ps": ps, "pn": pn, "sort": order}
        params.update(_get_dm_img_params(fingerprint=True))
        api = {
            "url": "https://api.bilibili.com/x/space/wbi/article",
            "method": "GET",
            "verify": False,
            "headers": _space_headers(self.uid),
            "curl": True,
        }
        try:
            return await Api(**api, credential=self.credential, wbi=True).update_params(**params).result
        except Exception as e:
            if is_risk_error(e):
                self._articles_degraded = True
            raise

    async def get_opus_articles(self, offset="", feed_type="article") -> dict:
        """Fetch user opus posts/articles directly via the opus space feed endpoint."""
        params = {"host_mid": self.uid, "type": feed_type}
        if offset:
            params["offset"] = str(offset)
        api = {
            "url": "https://api.bilibili.com/x/polymer/web-dynamic/v1/opus/feed/space",
            "method": "GET",
            "verify": False,
            "headers": _space_headers(self.uid),
            "curl": True,
        }
        return await Api(**api, credential=self.credential).update_params(**params).result
