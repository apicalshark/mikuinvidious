# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Bilibili video module.

Minimal drop-in for ``bilibili_api.video`` covering only the methods used
by MikuInvidious: get_info, get_tags, get_related, get_pages, get_cid,
get_aid, get_danmaku_xml, get_subtitle_meta and playurl resolution helpers.
"""

import asyncio
import base64
import json as _json
import math
import random
import re

from miku.api.bvid import av2bv, bv2av
from miku.core.bili_locale import build_bili_locale_params

from .client import HEADERS, Api, _build_cookie_header, _get_anonymous_cookies, get_bili_client
from .credential import Credential
from .exceptions import ApiException, ArgsException, ResponseCodeException

__all__ = ["Video", "make_video", "av2bv", "bv2av"]

_DANMAKU_PB_CONCURRENCY = 5


# WebGL fingerprint data for dm_img parameters (anti-bot requirement)
_WEBGL_VERSION = "WebGL 1.0 (OpenGL ES 2.0 Chromium)"
_WEBGL_RENDERER_TEMPLATES = [
    ("Intel", "Intel(R) UHD Graphics 630"),
    ("Intel", "Intel(R) UHD Graphics 770"),
    ("Intel", "Intel(R) Iris(R) Xe Graphics"),
    ("NVIDIA", "NVIDIA GeForce RTX 3060"),
    ("NVIDIA", "NVIDIA GeForce RTX 4070"),
    ("NVIDIA", "NVIDIA GeForce GTX 1660 Ti"),
    ("AMD", "AMD Radeon RX 6700 XT"),
    ("AMD", "AMD Radeon RX 7600"),
    ("AMD", "AMD Radeon RX 580"),
]


def _get_dm_img_params(fingerprint: bool = True) -> dict[str, str]:
    """Risk-control device-log parameters for playurl requests.

    The web player (`RISK_USER_LOG` middleware in player_core.*.js) sends a
    real WebGL/canvas fingerprint via ``queryUserLog`` only when its KvSDK
    config enables it (``payload_log == "1"``); otherwise it sends
    ``dm_img_switch=0`` with no fingerprint at all. That mode works, but
    live tests (Sep 2026) show it caps anonymous quality at
    480p (tracks [16, 32]), while the WebGL-template approximation below
    returns the full anonymous ladder up to 1080p ([16, 32, 64, 80]) — so
    the faker stays the default. Pass ``fingerprint=False`` for the honest
    no-fingerprint mode.
    """
    if not fingerprint:
        return {"dm_img_switch": "0"}
    width = random.randint(1860, 1920)
    height = random.randint(930, 990)
    rnd_wh = random.randint(0, 113)

    vendor, model = random.choice(_WEBGL_RENDERER_TEMPLATES)
    renderer = f"ANGLE ({vendor}, {model} Direct3D11 vs_5_0 ps_5_0, D3D11)Google Inc. ({vendor})"

    webgl_version_b64 = base64.b64encode(_WEBGL_VERSION.encode()).decode()[:-2]
    renderer_b64 = base64.b64encode(renderer.encode()).decode()[:-2]

    # Formulas from official SDK: _186aea (wh) and _580c77 (of).
    # of on initial un-scrolled page is [rnd_of, 2*rnd_of, rnd_of];
    # static [0, 0, 0] is a detectable bot tell.
    wh = [2 * width + 2 * height + 3 * rnd_wh, 4 * width - height + rnd_wh, rnd_wh]
    rnd_of = random.randint(100, 450)
    of = [rnd_of, 2 * rnd_of, rnd_of]

    return {
        "dm_img_list": "[]",
        "dm_img_str": webgl_version_b64,
        "dm_cover_img_str": renderer_b64,
        "dm_img_inter": _json.dumps({"ds": [], "wh": wh, "of": of}, separators=(",", ":")),
    }


def is_gaia_risk_response(data) -> bool:
    """True when a playurl ``data`` node carries the Gaia risk signal.

    The web player rewrites ``code == 0`` + ``data.v_voucher`` to ``-352``
    internally and enters its captcha flow (player_core.*.js ``getGaiaRisk``);
    such responses contain no ``dash``/``durl`` node. Server-side has no
    captcha UI, so callers should retry the avoidance lane instead.
    """
    return isinstance(data, dict) and bool(data.get("v_voucher"))


class Video:
    def __init__(self, bvid=None, aid=None, credential=None):
        if bvid is not None:
            self.set_bvid(bvid)
        elif aid is not None:
            self.set_aid(aid)
        else:
            raise ArgsException("Provide at least one of bvid and aid.")
        self.credential = credential if credential is not None else Credential()
        self._info = None
        self._info_task: asyncio.Task | None = None
        self._info_waiters: dict[asyncio.Task, int] = {}

    def set_bvid(self, bvid: str) -> None:
        if not isinstance(bvid, str) or not re.fullmatch(r"BV[a-zA-Z0-9]{10}", bvid):
            raise ArgsException(
                "Invalid bvid: must be a 12-character case-sensitive string starting with BV, containing only letters and digits."
            )
        self._bvid = bvid
        self._aid = bv2av(bvid)

    def set_aid(self, aid: int | str) -> None:
        if isinstance(aid, bool):
            raise ArgsException("Invalid aid: bool is not allowed.")
        if isinstance(aid, str):
            raw = aid[2:] if aid.startswith(("av", "AV")) else aid
            if not raw or not raw.isascii() or not raw.isdigit():
                raise ArgsException("Invalid aid: must be a positive integer.")
            aid = int(raw)
        elif not isinstance(aid, int):
            raise ArgsException("Invalid aid: must be a positive integer.")
        if aid <= 0:
            raise ArgsException("aid must be greater than 0.")
        self._aid = aid
        self._bvid = av2bv(aid)

    def get_bvid(self) -> str:
        return self._bvid

    def get_aid(self) -> int:
        return self._aid

    async def _fetch_info(self, *, bili_locale: str | None = None) -> dict:
        try:
            api = {
                "url": "https://api.bilibili.com/x/web-interface/wbi/view",
                "method": "GET",
                "verify": False,
                "wbi": True,
            }
            params = {"bvid": self._bvid}
            locale_params = build_bili_locale_params(bili_locale)
            if locale_params:
                params.update(locale_params)
            resp = await Api(**api, credential=self.credential).update_params(**params).result
            self._info = resp
            return resp
        finally:
            if self._info_task is asyncio.current_task():
                self._info_task = None

    async def get_info(self, *, bili_locale: str | None = None) -> dict:
        task = self._info_task
        if task is None or task.done():
            task = asyncio.create_task(self._fetch_info(bili_locale=bili_locale))
            self._info_task = task
            self._info_waiters[task] = 0
            task.add_done_callback(
                lambda t: (self._info_waiters.pop(t, None), None if t.cancelled() else t.exception())
            )
        self._info_waiters[task] = self._info_waiters.get(task, 0) + 1
        try:
            return await asyncio.shield(task)
        finally:
            remaining = self._info_waiters.get(task, 0) - 1
            if remaining <= 0:
                self._info_waiters.pop(task, None)
                if not task.done():
                    if self._info_task is task:
                        self._info_task = None
                    task.cancel()
            else:
                self._info_waiters[task] = remaining

    async def _get_info_cached(self) -> dict:
        if self._info is not None:
            return self._info
        return await self.get_info()

    async def get_tags(self, page_index=0, cid=None) -> list:
        if cid is None:
            if page_index is None:
                raise ArgsException("Provide at least one of page_index and cid.")
            cid = await self.get_cid(page_index=page_index)
        api = {
            "url": "https://api.bilibili.com/x/web-interface/view/detail/tag",
            "method": "GET",
            "verify": False,
        }
        params = {"bvid": self._bvid, "aid": self._aid, "cid": cid}
        return await Api(**api, credential=self.credential).update_params(**params).result

    async def get_related(self, *, bili_locale: str | None = None) -> list:
        api = {
            "url": "https://api.bilibili.com/x/web-interface/archive/related",
            "method": "GET",
            "verify": False,
        }
        params = {"aid": self._aid, "bvid": self._bvid}
        locale_params = build_bili_locale_params(bili_locale)
        if locale_params:
            params.update(locale_params)
        return await Api(**api, credential=self.credential).update_params(**params).result

    async def get_pages(self) -> list:
        api = {
            "url": "https://api.bilibili.com/x/player/pagelist",
            "method": "GET",
            "verify": False,
        }
        params = {"aid": self._aid, "bvid": self._bvid}
        return await Api(**api, credential=self.credential).update_params(**params).result

    async def _get_cid_by_index(self, page_index: int) -> int:
        if isinstance(page_index, bool) or not isinstance(page_index, int) or page_index < 0:
            raise ArgsException("Page index must be a non-negative integer.")
        info = await self._get_info_cached()
        pages = info.get("pages") or []
        if not pages:
            raise ArgsException("No part data in video info.")
        if len(pages) <= page_index:
            raise ArgsException("Part does not exist.")
        return pages[page_index]["cid"]

    async def get_cid(self, page_index: int) -> int:
        return await self._get_cid_by_index(page_index)

    async def _request_playurl(self, api: dict, params: dict, label: str) -> dict:
        """GET a playurl endpoint with one Gaia-risk avoidance retry.

        On ``v_voucher`` (or ``-352``) the web player solves a captcha and
        retries with ``gaia_vtoken``; without a browser UI the supportable
        equivalent is the avoidance lane (``isGaiaAvoided=true``,
        ``gaia_source=pre-load``, ``try_look=1`` plus the WebGL-template
        ``dm_img_*`` fingerprint), which the player's own prefetch path
        uses (verified live Sep 29 2026).
        """
        hit_gaia = False
        try:
            data = await Api(**api, credential=self.credential).update_params(**params).result
        except ResponseCodeException as exc:
            if exc.code != -352:
                raise
            hit_gaia = True
            data = None
            print(f"[Video] {label} hit Gaia risk (-352) for {self._bvid}; retrying avoidance lane")
        if not hit_gaia and not is_gaia_risk_response(data):
            return data
        if not hit_gaia:
            print(f"[Video] {label} returned v_voucher for {self._bvid}; retrying avoidance lane")
        retry = dict(params)
        retry.update(
            {
                "gaia_source": "pre-load",
                "isGaiaAvoided": "true",
                "try_look": 1,
            }
        )
        for key in ("dm_img_list", "dm_img_str", "dm_cover_img_str", "dm_img_inter"):
            retry.pop(key, None)
        retry.update(_get_dm_img_params())
        return await Api(**api, credential=self.credential).update_params(**retry).result

    async def get_download_url(self, page_index=None, cid=None, html5=False) -> dict:
        """Fetch play URL info (returns the ``data`` node)."""
        if cid is None:
            if page_index is None:
                raise ArgsException("Provide at least one of page_index and cid.")
            cid = await self._get_cid_by_index(page_index)
        params = {
            "qn": "127",
            "fnval": 4048,
            "fnver": 0,
            "fourk": 1,
            "gaia_source": "pre-load",
            "isGaiaAvoided": "true",
            "avid": self._aid,
            "bvid": self._bvid,
            "cid": cid,
            "from_client": "BROWSER",
            "web_location": 1315873,
        }
        # Add dm_img fingerprint parameters (required by Bilibili anti-bot)
        params.update(_get_dm_img_params())
        if html5:
            params["platform"] = "html5"
            params["high_quality"] = "1"
        api = {
            "url": "https://api.bilibili.com/x/player/playurl",
            "method": "GET",
            "verify": False,
        }
        return await self._request_playurl(api, params, "get_download_url")

    async def get_dash_playurl(self, page_index=None, cid=None, qn=120) -> dict:
        """Fetch DASH play URL info (returns the ``data`` node).

        Uses ``fnval=4048`` (DASH + 4K/8K + HDR + Dolby + AV1) against the
        wbi-signed playurl endpoint so Bilibili returns the ``dash`` node
        (fragmented-MP4 on-demand tracks) instead of the removed ``durl`` node.

        Returns the ``data`` dict containing ``dash`` and ``support_formats``
        (plus ``accept_quality``/``quality``) on success. Callers should treat
        an absent ``dash`` node as "DASH unavailable" (e.g. paid PGC content).
        """
        if cid is None:
            if page_index is None:
                raise ArgsException("Provide at least one of page_index and cid.")
            cid = await self._get_cid_by_index(page_index)
        params = {
            "qn": str(qn),
            "fnval": 4048,
            "fnver": 0,
            "fourk": 1,
            "gaia_source": "pre-load",
            "isGaiaAvoided": "true",
            "avid": self._aid,
            "bvid": self._bvid,
            "cid": cid,
            "from_client": "BROWSER",
            "web_location": 1315873,
            "try_look": 1,
        }
        params.update(_get_dm_img_params())
        api = {
            "url": "https://api.bilibili.com/x/player/wbi/playurl",
            "method": "GET",
            "verify": False,
            "wbi": True,
        }
        return await self._request_playurl(api, params, "get_dash_playurl")

    async def get_player_v2(self, page_index=None, cid=None) -> dict:
        if cid is None:
            if page_index is None:
                raise ArgsException("Provide at least one of page_index and cid.")
            cid = await self._get_cid_by_index(page_index)
        params = {
            "aid": self._aid,
            "cid": cid,
            "isGaiaAvoided": "false",
            "web_location": 1315873,
        }
        params.update(_get_dm_img_params())
        api = {
            "url": "https://api.bilibili.com/x/player/wbi/v2",
            "method": "GET",
            "verify": False,
            "wbi": True,
        }
        data = await self._request_playurl(api, params, "get_player_v2")
        if is_gaia_risk_response(data):
            raise ResponseCodeException(-352, "Gaia risk control blocked player v2 lookup")
        if not isinstance(data, dict):
            raise ApiException("Empty or invalid player v2 response")
        return data

    async def get_subtitle_meta(self, page_index=None, cid=None) -> list:
        """Fetch subtitle metadata (PipePipe ``GET_SUBTITLE_META_URL``).

        Wbi-signed ``/x/player/wbi/v2`` returns ``data.subtitle.subtitles``:
        ``[{lan, lan_doc, subtitle_url (BCC JSON), ai_status, ...}]``.
        Like PipePipe's ``ai_subtitle`` cookie gate, callers should only
        invoke this when logged in (``credential.sessdata`` set) — anonymous
        requests get an empty list. Returns [] when none exist.
        """
        data = await self.get_player_v2(page_index=page_index, cid=cid)
        return (data.get("subtitle") or {}).get("subtitles") or []

    async def get_view_points(self, page_index=None, cid=None) -> list:
        data = await self.get_player_v2(page_index=page_index, cid=cid)
        view_points = data.get("view_points")
        return view_points if isinstance(view_points, list) else []

    async def get_videoshot(self, page_index=None, cid=None) -> dict:
        if cid is None:
            if page_index is None:
                raise ArgsException("Provide at least one of page_index and cid.")
            cid = await self._get_cid_by_index(page_index)
        api = {
            "url": "https://api.bilibili.com/x/player/videoshot",
            "method": "GET",
            "verify": False,
        }
        params = {
            "bvid": self._bvid,
            "aid": self._aid,
            "cid": cid,
            "index": 1,
        }
        data = await Api(**api, credential=self.credential).update_params(**params).result
        return data if isinstance(data, dict) else {}

    async def get_danmaku_xml(self, page_index=None, cid=None) -> str:
        """Fetch raw danmaku XML (deflate-compressed, decoded to str).

        Sends the same cookie set as every other API path (anonymous buvid
        bundle + credential override) with a per-video Referer — i.e. what a
        real browser tab sends. A cookieless request is a bot tell and makes
        upstream risk-control block pages more likely.
        """
        if cid is None:
            if page_index is None:
                raise ArgsException("Provide at least one of page_index and cid.")
            cid = await self._get_cid_by_index(page_index)
        self._danmaku_upstream_error = False
        client = await get_bili_client()
        anon_cookies = await _get_anonymous_cookies()
        cookie_str = _build_cookie_header(anon_cookies, self.credential.get_cookies(), {"opus-goback": "1"})
        headers = dict(HEADERS)
        headers["Referer"] = f"https://www.bilibili.com/video/{self._bvid}"
        if cookie_str:
            headers["Cookie"] = cookie_str

        resp = await client.get(
            f"https://api.bilibili.com/x/v1/dm/list.so?oid={cid}",
            headers=headers,
        )
        import zlib

        raw = resp.content
        try:
            decompressed = zlib.decompress(raw, -zlib.MAX_WBITS)
        except Exception:
            try:
                decompressed = zlib.decompress(raw)
            except Exception:
                decompressed = raw
        text = decompressed.decode("utf-8", errors="replace")
        stripped = text.lstrip("\ufeff").lstrip().lower()
        if resp.status_code != 200 or stripped.startswith("<!doctype") or stripped.startswith("<html"):
            self._danmaku_upstream_error = (
                resp.status_code != 404 or stripped.startswith("<!doctype") or stripped.startswith("<html")
            )
            return ""
        return text

    async def get_danmaku_pb(
        self,
        page_index=None,
        cid=None,
        *,
        bili_locale: str | None = None,
        max_segments: int = 20,
        concurrency: int = _DANMAKU_PB_CONCURRENCY,
    ) -> list[bytes]:
        self._danmaku_pb_incomplete = False
        self._danmaku_pb_exceeded_limit = False
        duration = 0
        if cid is None:
            if page_index is None:
                raise ArgsException("Provide at least one of page_index and cid.")
            cid = await self._get_cid_by_index(page_index)
            if isinstance(self._info, dict):
                pages = self._info.get("pages") or []
                if isinstance(pages, list) and page_index < len(pages) and isinstance(pages[page_index], dict):
                    duration = int(pages[page_index].get("duration") or 0)
                if duration <= 0:
                    duration = int(self._info.get("duration") or 0)
        if duration <= 0:
            self._danmaku_pb_incomplete = True
            return []
        required_segments = max(1, math.ceil(duration / 360))
        if required_segments > max_segments:
            self._danmaku_pb_incomplete = True
            self._danmaku_pb_exceeded_limit = True
            return []
        from miku.api.client import get_wbi_mixin_key
        from miku.api.wbi import enc_wbi

        client = await get_bili_client()
        anon_cookies = await _get_anonymous_cookies()
        cookie_str = _build_cookie_header(anon_cookies, self.credential.get_cookies(), {"opus-goback": "1"})
        headers = dict(HEADERS)
        headers["Referer"] = f"https://www.bilibili.com/video/{self._bvid}"
        if cookie_str:
            headers["Cookie"] = cookie_str
        mixin = await get_wbi_mixin_key(self.credential)
        locale_params = build_bili_locale_params(bili_locale)
        sem = asyncio.Semaphore(max(1, concurrency))
        aborted = False

        async def _fetch_segment(seg_idx: int):
            nonlocal aborted
            async with sem:
                if aborted:
                    return None
                params = {
                    "type": 1,
                    "oid": cid,
                    "pid": self._aid,
                    "segment_index": seg_idx,
                }
                if locale_params:
                    params.update(locale_params)
                signed_params = enc_wbi(params, mixin)
                try:
                    resp = await client.get(
                        "https://api.bilibili.com/x/v2/dm/wbi/web/seg.so",
                        params=signed_params,
                        headers=headers,
                    )
                except Exception:
                    aborted = True
                    raise
                if resp.status_code != 200 or resp.headers.get("content-type", "").lower().startswith(
                    ("text/html", "application/json")
                ):
                    aborted = True
                return resp

        results = await asyncio.gather(
            *(_fetch_segment(seg_idx) for seg_idx in range(1, required_segments + 1)),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        segments: list[bytes] = []
        for resp in results:
            if resp is None or resp.status_code != 200:
                self._danmaku_pb_incomplete = True
                break
            if resp.headers.get("content-type", "").lower().startswith(("text/html", "application/json")):
                self._danmaku_pb_incomplete = True
                break
            if resp.content:
                segments.append(resp.content)
        return segments


def make_video(vid: str, credential: Credential | None = None) -> Video:
    """Create a Video from a BV ID ('BV...') or AV ID ('av...'/'AV...' or numeric)."""
    if isinstance(vid, str):
        if vid.startswith("BV"):
            return Video(bvid=vid, credential=credential)
        raw = vid[2:] if vid.startswith(("av", "AV")) else vid
        if raw and raw.isascii() and raw.isdigit():
            return Video(aid=int(raw), credential=credential)
    raise ArgsException("Invalid video id: expected BV... or av<id>.")
