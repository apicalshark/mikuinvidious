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

from miku.api.bvid import av2bv, bv2av
from miku.core.bili_locale import build_bili_locale_params, normalize_bili_locale
from miku.core.coercion import coerce_int

from .client import (
    HEADERS,
    Api,
    _build_cookie_header,
    _get_anonymous_cookies,
    _has_usable_cookies,
    get_bili_client,
    request_raw,
    request_wbi_raw,
    rotate_anonymous_cookies,
)
from .cooldown import SURFACE_PLAYER_V2, RiskCooldownTracker
from .credential import Credential
from .exceptions import ApiException, ArgsException, ResponseCodeException
from .validation import parse_positive_id

__all__ = ["Video", "make_video", "av2bv", "bv2av", "reset_risk_cooldowns"]

_DANMAKU_PB_CONCURRENCY = 5
_risk_cooldowns = RiskCooldownTracker()


def reset_risk_cooldowns() -> None:
    """Clear process-local video/player risk-control cooldown state."""
    _risk_cooldowns.reset()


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
        self._info_by_locale: dict[str | None, dict] = {}
        self._info_task: asyncio.Task | None = None
        self._info_tasks: dict[str | None, asyncio.Task] = {}
        self._info_waiters: dict[asyncio.Task, int] = {}

    def set_bvid(self, bvid: str) -> None:
        aid = bv2av(bvid)
        self._bvid = bvid
        self._aid = aid

    def set_aid(self, aid: int | str) -> None:
        parsed_aid = parse_positive_id(aid, "aid", prefixes=("av", "AV"))
        bvid = av2bv(parsed_aid)
        self._aid = parsed_aid
        self._bvid = bvid

    def get_bvid(self) -> str:
        return self._bvid

    def get_aid(self) -> int:
        return self._aid

    async def _fetch_info(self, *, bili_locale: str | None = None) -> dict:
        locale_key = normalize_bili_locale(bili_locale)
        try:
            api = {
                "url": "https://api.bilibili.com/x/web-interface/wbi/view",
                "method": "GET",
                "verify": False,
                "wbi": True,
            }
            params = {"bvid": self._bvid}
            locale_params = build_bili_locale_params(locale_key)
            if locale_params:
                params.update(locale_params)
            resp = await Api(**api, credential=self.credential).update_params(**params).result
            self._info_by_locale[locale_key] = resp
            if locale_key is None:
                self._info = resp
            return resp
        finally:
            current = asyncio.current_task()
            if self._info_tasks.get(locale_key) is current:
                self._info_tasks.pop(locale_key, None)
            if locale_key is None and self._info_task is current:
                self._info_task = None

    async def get_info(self, *, bili_locale: str | None = None) -> dict:
        locale_key = normalize_bili_locale(bili_locale)
        task = self._info_tasks.get(locale_key)
        if task is None or task.done():
            task = asyncio.create_task(self._fetch_info(bili_locale=locale_key))
            self._info_tasks[locale_key] = task
            if locale_key is None:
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
                    if self._info_tasks.get(locale_key) is task:
                        self._info_tasks.pop(locale_key, None)
                    if locale_key is None and self._info_task is task:
                        self._info_task = None
                    task.cancel()
            else:
                self._info_waiters[task] = remaining

    async def get_info_cached(self, *, bili_locale: str | None = None) -> dict:
        locale_key = normalize_bili_locale(bili_locale)
        cached = self._info_by_locale.get(locale_key)
        if cached is not None:
            return cached
        if locale_key is None and self._info is not None:
            return self._info
        return await self.get_info(bili_locale=locale_key)

    async def get_tags(self, page_index=0, cid=None) -> list:
        cid = await self._resolve_cid(page_index, cid)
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
        info = await self.get_info_cached()
        if not isinstance(info, dict):
            raise ArgsException("Invalid video info.")
        pages = info.get("pages")
        if not isinstance(pages, list) or not pages:
            raise ArgsException("No part data in video info.")
        if len(pages) <= page_index:
            raise ArgsException("Part does not exist.")
        page = pages[page_index]
        if not isinstance(page, dict):
            raise ArgsException("Invalid part data in video info.")
        return parse_positive_id(page.get("cid"), "cid")

    async def _resolve_cid(self, page_index, cid) -> int:
        if cid is not None:
            return cid
        if page_index is None:
            raise ArgsException("Provide at least one of page_index and cid.")
        return await self._get_cid_by_index(page_index)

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
        if str(params.get("isGaiaAvoided", "")).lower() == "true":
            return await Api(**api, credential=self.credential).update_params(**params).result

        use_cred = bool(api.get("verify") or api.get("use_credential"))
        is_player_v2 = SURFACE_PLAYER_V2 in str(api.get("url") or "")
        lease = (
            _risk_cooldowns.acquire(SURFACE_PLAYER_V2, self.credential, use_credential=use_cred)
            if is_player_v2
            else None
        )

        hit_gaia = False
        if not is_player_v2 or lease is not None:
            try:
                try:
                    data = await Api(**api, credential=self.credential).update_params(**params).result
                except ResponseCodeException as exc:
                    if exc.code != -352:
                        raise
                    hit_gaia = True
                    data = None
                    print(f"[Video] {label} hit Gaia risk (-352) for {self._bvid}; retrying avoidance lane")
                if not hit_gaia and not is_gaia_risk_response(data):
                    if lease is not None:
                        lease.record_success()
                    return data
                if lease is not None:
                    lease.record_failure()
                if not hit_gaia:
                    print(f"[Video] {label} returned v_voucher for {self._bvid}; retrying avoidance lane")
            finally:
                if lease is not None:
                    lease.release()

        effective_cred = self.credential if use_cred else Credential()
        if not _has_usable_cookies(effective_cred.get_cookies()):
            await rotate_anonymous_cookies()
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

    async def get_dash_playurl(self, page_index=None, cid=None, qn=120) -> dict:
        """Fetch DASH play URL info (returns the ``data`` node).

        Uses ``fnval=4048`` (DASH + 4K/8K + HDR + Dolby + AV1) against the
        wbi-signed playurl endpoint so Bilibili returns the ``dash`` node
        (fragmented-MP4 on-demand tracks) instead of the removed ``durl`` node.

        Returns the ``data`` dict containing ``dash`` and ``support_formats``
        (plus ``accept_quality``/``quality``) on success. Callers should treat
        an absent ``dash`` node as "DASH unavailable" (e.g. paid PGC content).
        """
        cid = await self._resolve_cid(page_index, cid)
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
            "use_credential": True,
        }
        return await self._request_playurl(api, params, "get_dash_playurl")

    async def get_player_v2(self, page_index=None, cid=None, *, use_credential: bool = True) -> dict:
        cid = await self._resolve_cid(page_index, cid)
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
            "use_credential": use_credential,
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
        data = await self.get_player_v2(page_index=page_index, cid=cid, use_credential=True)
        return (data.get("subtitle") or {}).get("subtitles") or []

    async def get_view_points(self, page_index=None, cid=None) -> list:
        data = await self.get_player_v2(page_index=page_index, cid=cid, use_credential=False)
        view_points = data.get("view_points")
        return view_points if isinstance(view_points, list) else []

    async def get_videoshot(self, page_index=None, cid=None) -> dict:
        cid = await self._resolve_cid(page_index, cid)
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

    async def _prepare_danmaku_request(self):
        client = await get_bili_client()
        anon_cookies = await _get_anonymous_cookies()
        cookie_str = _build_cookie_header(anon_cookies, {"opus-goback": "1"})
        headers = dict(HEADERS)
        headers["Referer"] = f"https://www.bilibili.com/video/{self._bvid}"
        if cookie_str:
            headers["Cookie"] = cookie_str
        return client, headers

    async def get_danmaku_xml(self, page_index=None, cid=None) -> str:
        """Fetch raw danmaku XML (deflate-compressed, decoded to str).

        Sends the same cookie set as every other API path (anonymous buvid
        bundle + credential override) with a per-video Referer — i.e. what a
        real browser tab sends. A cookieless request is a bot tell and makes
        upstream risk-control block pages more likely.
        """
        cid = await self._resolve_cid(page_index, cid)
        self._danmaku_upstream_error = False
        client, headers = await self._prepare_danmaku_request()

        resp = await request_raw(
            "GET",
            f"https://api.bilibili.com/x/v1/dm/list.so?oid={cid}",
            client=client,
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
        cid = await self._resolve_cid(page_index, cid)
        locale_key = normalize_bili_locale(bili_locale)
        info = self._info_by_locale.get(locale_key)
        if not isinstance(info, dict):
            info = self._info if isinstance(self._info, dict) else await self.get_info_cached(bili_locale=bili_locale)
        if isinstance(info, dict):
            pages = info.get("pages")
            if isinstance(pages, list):
                for page in pages:
                    if isinstance(page, dict) and page.get("cid") == cid:
                        duration = coerce_int(page.get("duration"), 0, min_value=0)
                        break
                if (
                    duration <= 0
                    and isinstance(page_index, int)
                    and not isinstance(page_index, bool)
                    and 0 <= page_index < len(pages)
                    and isinstance(pages[page_index], dict)
                ):
                    duration = coerce_int(pages[page_index].get("duration"), 0, min_value=0)
            if duration <= 0:
                duration = coerce_int(info.get("duration"), 0, min_value=0)
        if duration <= 0:
            self._danmaku_pb_incomplete = True
            return []
        required_segments = max(1, math.ceil(duration / 360))
        if required_segments > max_segments:
            self._danmaku_pb_incomplete = True
            self._danmaku_pb_exceeded_limit = True
            return []
        client, headers = await self._prepare_danmaku_request()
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
                try:
                    resp = await request_wbi_raw(
                        "https://api.bilibili.com/x/v2/dm/wbi/web/seg.so",
                        params=params,
                        headers=headers,
                        client=client,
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
    if not isinstance(vid, str):
        raise ArgsException("Invalid video id: expected BV... or av<id>.")
    if vid.startswith("BV"):
        return Video(bvid=vid, credential=credential)
    return Video(
        aid=parse_positive_id(vid, "video id", prefixes=("av", "AV")),
        credential=credential,
    )
