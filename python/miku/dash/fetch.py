# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

import pydantic_core

from miku import state as shared
from miku.api import video
from miku.core.coercion import parse_optional_int
from miku.core.singleflight import SingleflightGroup
from miku.dash.common import (
    DASH_CACHE_TTL,
    DASH_FETCH_TIMEOUT,
    DASH_PGC_CTX_TTL,
    _extract_ep_id,
)
from miku.services.cache import run_with_breaker
from miku.services.credential import is_cred_active
from miku.state import appredis, safe_json_loads

_PGC_PLAYURL_V2_URL = "https://api.bilibili.com/pgc/player/web/v2/playurl"


def _make_video(vid: str, cred) -> video.Video:
    if isinstance(vid, str) and vid[:2].lower() == "av" and vid[2:].isdigit():
        return video.Video(aid=int(vid[2:]), credential=cred)
    return video.Video(bvid=vid, credential=cred)


def _normalize_track_urls(tracks: list | dict | None) -> list:
    """Normalize Bilibili's duplicate key spellings (baseUrl/base_url/backup_url)."""
    if not tracks:
        return []
    if isinstance(tracks, dict):
        tracks = [tracks]
    if not isinstance(tracks, list):
        return []
    out = []
    for t in tracks:
        if not isinstance(t, dict):
            continue
        t = dict(t)
        if "baseUrl" in t and "base_url" not in t:
            t["base_url"] = t["baseUrl"]
        if "backupUrl" in t and "backup_url" not in t:
            t["backup_url"] = t["backupUrl"]
        out.append(t)
    return out


def _normalize_durl_segments(durl) -> list:
    """Normalize Bilibili's duplicate backupUrl/backup_url spellings in durl segments."""
    if not isinstance(durl, list):
        return []
    out = []
    for seg in durl:
        if not isinstance(seg, dict):
            continue
        seg_copy = dict(seg)
        if "backupUrl" in seg_copy and "backup_url" not in seg_copy:
            seg_copy["backup_url"] = seg_copy["backupUrl"]
        out.append(seg_copy)
    return out


def _normalize_pgc_durls(raw_durls) -> list:
    if not isinstance(raw_durls, list):
        return []
    out = []
    for item in raw_durls:
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        entry["durl"] = _normalize_durl_segments(item.get("durl"))
        out.append(entry)
    return out


def _has_valid_durl_segments(durl) -> bool:
    if not isinstance(durl, list) or not durl:
        return False
    return any(isinstance(seg, dict) and isinstance(seg.get("url"), str) and bool(seg["url"].strip()) for seg in durl)


def _has_valid_durls_entries(durls) -> bool:
    if not isinstance(durls, list) or not durls:
        return False
    return any(isinstance(entry, dict) and _has_valid_durl_segments(entry.get("durl")) for entry in durls)


def has_playable_media(data: dict | None) -> bool:
    """Return True when play data contains valid DASH tracks, durl segments, or durls entries."""
    if not isinstance(data, dict):
        return False
    return (
        has_valid_dash_tracks(data)
        or _has_valid_durl_segments(data.get("durl"))
        or _has_valid_durls_entries(data.get("durls"))
    )


def _parse_pgc_playurl(pgc: dict) -> dict | None:
    """Normalize a PGC playurl response to the UGC play-data shape."""
    if not isinstance(pgc, dict) or pgc.get("code") != 0:
        return None
    result = pgc.get("result")
    result_dict = result if isinstance(result, dict) else {}
    video_info = result_dict.get("video_info")
    video_info_dict = video_info if isinstance(video_info, dict) else {}
    dash = video_info_dict.get("dash") or result_dict.get("dash") or {}
    durl = _normalize_durl_segments(video_info_dict.get("durl") or result_dict.get("durl") or [])
    durls = _normalize_pgc_durls(video_info_dict.get("durls") or result_dict.get("durls") or [])
    support_formats = video_info_dict.get("support_formats") or result_dict.get("support_formats") or []
    quality = video_info_dict.get("quality") or result_dict.get("quality") or 0
    accept_quality = video_info_dict.get("accept_quality") or result_dict.get("accept_quality") or []
    parsed = {
        "code": 0,
        "dash": dash,
        "durl": durl,
        "durls": durls,
        "support_formats": support_formats,
        "quality": quality,
        "accept_quality": accept_quality,
    }
    if not has_playable_media(parsed):
        return None
    return parsed


async def _fetch_pgc_playurl(params: dict, credential=None) -> dict:
    """Fetch canonical PGC v2 playurl through the shared Api client."""
    from miku.api.client import Api

    active_cred = credential if is_cred_active(credential) else None
    api = Api(
        _PGC_PLAYURL_V2_URL,
        "GET",
        verify=False,
        use_credential=active_cred is not None,
        credential=active_cred,
        params=params,
    )
    res = await api.request(raw=True)
    return res if isinstance(res, dict) else {}


# Bilibili paywall codes from the UGC playurl endpoint (player bundle
# pay-conf enum: 87005 Uni_NeedPay, 87007 Old_Charing_NeedPay,
# 87008 Charing_NeedPay). Anonymous sessions can never clear these, so they
# short-circuit to a paywall marker instead of the PGC fallback.
PAYWALL_CODES = frozenset({87005, 87007, 87008})


def _paywall_short_circuit(exc: Exception, ep_id) -> dict | None:
    """Return a paywall marker for charged UGC, else None (keep PGC fallback).

    Anonymous sessions can never clear these codes, and the PGC endpoint
    cannot serve UGC charging content — except when an ep_id is present,
    where premium PGC routing may still apply.
    """
    if ep_id is None and getattr(exc, "code", None) in PAYWALL_CODES:
        return {"code": exc.code, "message": "paywall", "paywall": True}
    return None


# In-flight DASH playurl fetches, keyed (bvid, idx, ep_id, cid). The video
# page fires a background precache AND the player partial fetches the same
# playurl ~immediately after; without coalescing every first view costs two
# upstream playurl calls (double risk-control exposure). Entries live only
# for the fetch duration — result caching stays in Redis (miku_dash_*).
_dash_fetch_sf: SingleflightGroup[dict] = SingleflightGroup()


async def video_get_dash_for_qn(vi, idx, ep_id=None, cid=None) -> dict:
    """Fetch canonical DASH play info, returning a ``{"dash":..., "durl":..., "support_formats":...}`` dict.

    Concurrent identical fetches coalesce behind one upstream call
    (singleflight). Cancellation-safe: cancelling one caller does not abort
    concurrent joiners; the shared fetch is cancelled only when the last
    waiter disconnects.

    When ``ep_id`` is known, queries the PGC playurl endpoint first
    (short-circuiting on ``-10403`` paywall, trying UGC to upgrade when a
    playable PGC response is capped at ``<= 32`` (480p) and ``cid`` is
    present, and falling back to UGC on non-paywall PGC failures when
    ``cid`` is present). Otherwise uses
    :meth:`api.video.Video.get_dash_playurl` (wbi-signed UGC endpoint) first
    and falls back to the PGC playurl endpoint when UGC returns an error or
    empty dash.

    UGC detail endpoints fake-404 PGC-only BVs (``-404`` empty-result,
    Bilibili's "啥都木有") under
    risk control; that must not veto the PGC path, which needs no UGC cid
    at all. Pass the known PGC ``cid`` (e.g. from season data) when
    available — it is used for both PGC params and UGC fallback alike.
    """
    get_bvid = getattr(vi, "get_bvid", None)
    bvid = get_bvid() if callable(get_bvid) else vi
    key = (bvid, idx, ep_id, cid)
    return await _dash_fetch_sf.do(
        key,
        lambda: _video_get_dash_for_qn_uncached(vi, idx, ep_id=ep_id, cid=cid),
    )


async def _video_get_dash_for_qn_uncached(vi, idx, ep_id=None, cid=None) -> dict:
    """Single upstream DASH play-info fetch (see :func:`video_get_dash_for_qn`).

    Routes known ``ep_id`` requests to PGC playurl first (short-circuiting
    on ``-10403`` paywalls, trying UGC when a playable PGC response is
    capped at ``<= 32`` (480p) and ``cid`` is present, and falling back to
    UGC on non-paywall failures when ``cid`` is present), and routes unknown
    ``ep_id`` requests to UGC playurl first with PGC fallback.
    """
    cred = shared.appcred if is_cred_active(shared.appcred) else None
    v = vi if isinstance(vi, video.Video) else _make_video(vi, cred)
    if cid is None:
        try:
            cid = await v.get_cid(idx)
        except Exception as exc:
            print(f"[DashProxy] cid resolve failed for {v.get_bvid()}: {exc}")
            cid = None
            if ep_id is None:
                return {"code": -1, "message": f"failed to resolve cid: {exc}"}
    if ep_id is None:
        ep_id = await _extract_ep_id(v)

    async def _try_ugc() -> dict | None:
        if cid is None:
            return None
        try:
            data = await v.get_dash_playurl(page_index=idx, cid=cid, qn=120)
            if isinstance(data, dict) and data.get("v_voucher"):
                print(f"[DashProxy] UGC playurl risk-gated (v_voucher) for {v.get_bvid()}; trying PGC fallback")
            if data and isinstance(data, dict) and has_playable_media(data):
                if ep_id is not None:
                    bvid = v.get_bvid() if callable(getattr(v, "get_bvid", None)) else None
                    if bvid:
                        await _save_dash_pgc_context(bvid, idx, ep_id=ep_id, cid=cid)
                return {
                    "code": data.get("code", 0),
                    "dash": data.get("dash") or {},
                    "durl": data.get("durl") or [],
                    "support_formats": data.get("support_formats") or [],
                    "quality": data.get("quality", 0),
                    "accept_quality": data.get("accept_quality", []),
                }
        except Exception as exc:
            print(f"[DashProxy] UGC playurl failed for {v.get_bvid()}: {exc}")
            paywalled = _paywall_short_circuit(exc, ep_id)
            if paywalled is not None:
                return paywalled
        return None

    async def _try_pgc() -> tuple[dict, bool]:
        try:
            pgc_params = {
                "avid": v.get_aid(),
                "qn": 120,
                "fnval": 4048,
                "fourk": 1,
            }
            if cid is not None:
                pgc_params["cid"] = cid
            if ep_id:
                pgc_params["ep_id"] = ep_id
            pgc = await _fetch_pgc_playurl(pgc_params, credential=cred)
            parsed = _parse_pgc_playurl(pgc)
            if parsed:
                if ep_id is not None:
                    bvid = v.get_bvid() if callable(getattr(v, "get_bvid", None)) else None
                    if bvid:
                        await _save_dash_pgc_context(bvid, idx, ep_id=ep_id, cid=cid)
                return parsed, False
            print(f"[DashProxy] PGC fallback returned code {pgc.get('code') if isinstance(pgc, dict) else '?'}")
            code = pgc.get("code", -1) if isinstance(pgc, dict) else -1
            msg = pgc.get("message", "PGC playurl failed") if isinstance(pgc, dict) else "PGC playurl failed"
            if code == -10403:
                return {"code": code, "message": msg, "paywall": True}, True
            if code == 0:
                return {"code": -1, "message": "PGC playurl returned no playable media"}, False
            return {"code": code, "message": msg}, False
        except Exception as exc:
            print(f"[DashProxy] PGC fallback failed for {v.get_bvid()}: {exc}")
            return {"code": -1, "message": str(exc)}, False

    if ep_id:
        pgc_res, is_paywall = await _try_pgc()
        if is_paywall:
            return pgc_res
        if _is_final_play_data(pgc_res):
            pgc_max_qn = _max_dash_video_qn(pgc_res)
            if cid is not None and pgc_max_qn <= _PGC_ANON_QUALITY_CAP:
                ugc_res = await _try_ugc()
                if ugc_res is not None and _max_dash_video_qn(ugc_res) > pgc_max_qn:
                    return ugc_res
            return pgc_res
        if cid is not None:
            ugc_res = await _try_ugc()
            if ugc_res is not None:
                return ugc_res
        return pgc_res

    ugc_res = await _try_ugc()
    if ugc_res is not None:
        return ugc_res

    if cid is None:
        return {"code": -1, "message": "no playable source (UGC failed, no ep_id/cid for PGC fallback)"}
    pgc_res, _ = await _try_pgc()
    return pgc_res


def has_valid_dash_tracks(dash_data: dict | None) -> bool:
    """Check whether a dash payload has at least one playable track.

    A track is playable when it carries a ``SegmentBase`` with an
    ``indexRange`` — dash.js needs the sidx range to compute segment
    byte-offsets. Some UGC uploads are ``durl``-only (progressive MP4, no
    ``dash`` node at all); those must fall back to the
    progressive ``/proxy/video/`` path instead of serving an empty MPD.
    """
    if not dash_data or not isinstance(dash_data, dict):
        return False
    dash = dash_data.get("dash") or {}
    if not isinstance(dash, dict):
        return False
    for key in ("video", "audio"):
        tracks = dash.get(key)
        if not isinstance(tracks, list):
            continue
        for t in tracks:
            if not isinstance(t, dict):
                continue
            sb = t.get("SegmentBase")
            if isinstance(sb, dict) and sb.get("indexRange"):
                return True
    return False


_PGC_ANON_QUALITY_CAP = 32


def _max_dash_video_qn(data: dict | None) -> int:
    """Return the highest playable DASH video track quality ID in *data*, or ``0``."""
    if not isinstance(data, dict):
        return 0
    dash = data.get("dash")
    if not isinstance(dash, dict):
        return 0
    videos = dash.get("video")
    if not isinstance(videos, list):
        return 0
    max_qn = 0
    for track in videos:
        if not isinstance(track, dict):
            continue
        sb = track.get("SegmentBase")
        if not isinstance(sb, dict) or not sb.get("indexRange"):
            continue
        qn = parse_optional_int(track.get("id"), min_value=1)
        if qn is not None and qn > max_qn:
            max_qn = qn
    return max_qn


async def _fetch_single_durl_pgc(v, base_params: dict, ep_id=None) -> dict | None:
    """Fetch a progressive durl node from the PGC playurl endpoint."""
    try:
        pgc_params = dict(base_params)
        if ep_id is None:
            ep_id = await _extract_ep_id(v)
        if ep_id:
            pgc_params["ep_id"] = ep_id
        pgc = await _fetch_pgc_playurl(pgc_params, credential=v.credential)
        if isinstance(pgc, dict) and pgc.get("code") == 0:
            parsed = _parse_pgc_playurl(pgc)
            if not parsed:
                return None
            raw_target_qn = base_params.get("qn")
            target_qn = None
            if raw_target_qn is not None and not isinstance(raw_target_qn, bool):
                try:
                    target_qn = int(raw_target_qn)
                except TypeError, ValueError:
                    target_qn = None
            valid_durls: list[tuple[int, list]] = []
            for entry in parsed.get("durls") or []:
                if not isinstance(entry, dict):
                    continue
                entry_qn = entry.get("quality")
                if isinstance(entry_qn, bool) or not isinstance(entry_qn, int) or entry_qn <= 0:
                    continue
                entry_durl = entry.get("durl")
                if _has_valid_durl_segments(entry_durl):
                    valid_durls.append((entry_qn, entry_durl))
            if target_qn is not None:
                for entry_qn, entry_durl in valid_durls:
                    if entry_qn == target_qn:
                        return {**parsed, "quality": entry_qn, "durl": entry_durl}
            if _has_valid_durl_segments(parsed.get("durl")):
                return parsed
            if valid_durls:
                if target_qn is not None:
                    lower_or_eq = [pair for pair in valid_durls if pair[0] <= target_qn]
                    best_qn, best_durl = max(lower_or_eq or valid_durls, key=lambda pair: pair[0])
                else:
                    best_qn, best_durl = max(valid_durls, key=lambda pair: pair[0])
                return {**parsed, "quality": best_qn, "durl": best_durl}
            return None
    except Exception:
        pass
    return None


async def _fetch_single_durl_ugc(
    v,
    cid,
    qn: int,
    *,
    fallback_pgc_on_404: bool = False,
    ep_id=None,
) -> dict | None:
    from miku.api.client import Api

    active_cred = v.credential if is_cred_active(v.credential) else None
    api = Api(
        "https://api.bilibili.com/x/player/playurl",
        "GET",
        verify=False,
        use_credential=active_cred is not None,
        credential=active_cred,
    )
    api.params = {
        "avid": v.get_aid(),
        "cid": cid,
        "qn": qn,
        "platform": "html5",
        "high_quality": 1,
    }
    try:
        async with asyncio.timeout(4.0):
            res = await api.request()
    except Exception as exc:
        if fallback_pgc_on_404 and hasattr(exc, "code") and exc.code == -404:
            return await _fetch_single_durl_pgc(v, api.params, ep_id=ep_id)
        return None
    if isinstance(res, dict) and res.get("durl"):
        return res
    return None


async def _fetch_single_durl(v, idx: int, qn: int, ep_id=None, cid=None) -> dict | None:
    """Fetch one progressive (``durl``) playurl for a quality level.

    When ``ep_id`` is truthy, tries the PGC playurl endpoint directly and
    falls back to ``/x/player/playurl`` only if PGC returns ``None`` and
    ``cid`` is present. Otherwise uses ``/x/player/playurl`` first and retries
    PGC on ``-404``.
    """
    if ep_id:
        pgc_params = {"avid": v.get_aid(), "qn": qn, "platform": "html5", "high_quality": 1}
        if cid is not None:
            pgc_params["cid"] = cid
        pgc_res = await _fetch_single_durl_pgc(v, pgc_params, ep_id=ep_id)
        if pgc_res is not None:
            return pgc_res
        if cid is None:
            return None
        return await _fetch_single_durl_ugc(v, cid, qn, fallback_pgc_on_404=False)

    if cid is None:
        try:
            cid = await v.get_cid(idx)
        except Exception:
            return None
    return await _fetch_single_durl_ugc(v, cid, qn, fallback_pgc_on_404=True, ep_id=ep_id)


def _parse_support_formats(play_data: dict | None) -> list[tuple[int, str]]:
    support_formats = play_data.get("support_formats") or [] if isinstance(play_data, dict) else []
    parsed: list[tuple[int, str]] = []
    seen: set[int] = set()
    for f in support_formats:
        if not isinstance(f, dict) or f.get("quality") is None:
            continue
        try:
            qn = int(f["quality"])
        except TypeError, ValueError:
            continue
        if qn in seen:
            continue
        seen.add(qn)
        desc = f.get("new_description") or f.get("display_desc") or ""
        parsed.append((qn, desc))
    return parsed


def _support_format_descriptions(play_data: dict | None) -> dict[int, str]:
    return {qn: desc for qn, desc in _parse_support_formats(play_data) if desc}


def _durl_quality_list(play_data: dict | None, max_qualities: int = 4) -> list[tuple[int, str]]:
    """Ordered ``(qn, description)`` list for the durl fallback fetches."""
    if max_qualities <= 0:
        return []
    all_formats = [(qn, desc or str(qn)) for qn, desc in _parse_support_formats(play_data)]
    if all_formats:
        if len(all_formats) > max_qualities:
            raw_accept = play_data.get("accept_quality") if isinstance(play_data, dict) else None
            accepted_qns = {
                qn
                for qn in (raw_accept if isinstance(raw_accept, list) else [])
                if not isinstance(qn, bool) and isinstance(qn, int) and qn > 0
            }
            if accepted_qns:
                prioritized = [item for item in all_formats if item[0] in accepted_qns] + [
                    item for item in all_formats if item[0] not in accepted_qns
                ]
                qualities = prioritized[:max_qualities]
            else:
                qualities = all_formats[:max_qualities]
        else:
            qualities = list(all_formats)
        reported_qn = parse_optional_int((play_data or {}).get("quality"), min_value=1)
        if reported_qn is not None and all(qn != reported_qn for qn, _ in qualities):
            desc_map = dict(all_formats)
            reported_entry = (reported_qn, desc_map.get(reported_qn) or str(reported_qn))
            if len(qualities) < max_qualities:
                qualities.append(reported_entry)
            else:
                qualities[-1] = reported_entry
        return qualities
    fallback_qn = parse_optional_int((play_data or {}).get("quality"), min_value=1) or 64
    return [(fallback_qn, str(fallback_qn))]


class _BoundedTtlCache[V]:
    def __init__(self, *, ttl: float, max_size: int) -> None:
        self._ttl = ttl
        self._max_size = max_size
        self._entries: dict[str, tuple[float, V]] = {}
        self._expiries: dict[str, float] = {}

    def get(self, cache_name: str) -> V | None:
        entry = self._entries.get(cache_name)
        if entry is None:
            self._expiries.pop(cache_name, None)
            return None
        stored_at, value = entry
        expires_at = self._expiries.get(cache_name)
        now = time.monotonic()
        if (expires_at is not None and now >= expires_at) or (now - stored_at >= self._ttl):
            self._entries.pop(cache_name, None)
            self._expiries.pop(cache_name, None)
            return None
        return value

    def put(
        self,
        cache_name: str,
        value: V,
        *,
        now: float | None = None,
        ttl: float | None = None,
    ) -> float:
        stored_at = time.monotonic() if now is None else now
        if ttl is not None:
            entry_ttl = min(self._ttl, float(ttl))
            if entry_ttl <= 0:
                self._entries.pop(cache_name, None)
                self._expiries.pop(cache_name, None)
                return stored_at
            self._expiries[cache_name] = stored_at + entry_ttl
        else:
            self._expiries.pop(cache_name, None)
        self._entries[cache_name] = (stored_at, value)
        while len(self._entries) > self._max_size:
            oldest = min(self._entries, key=lambda k: self._entries[k][0])
            self._entries.pop(oldest, None)
            self._expiries.pop(oldest, None)
        return stored_at

    def pop(self, cache_name: str, default=None):
        self._expiries.pop(cache_name, None)
        entry = self._entries.pop(cache_name, None)
        return default if entry is None else entry[1]

    def clear(self) -> None:
        self._entries.clear()
        self._expiries.clear()

    def __contains__(self, cache_name: object) -> bool:
        return cache_name in self._entries

    def __getitem__(self, cache_name: str) -> V:
        return self._entries[cache_name][1]

    def __len__(self) -> int:
        return len(self._entries)


_DURL_MEM_TTL = 1800.0
_DURL_MEM_MAX = 256
_durl_mem: _BoundedTtlCache[str] = _BoundedTtlCache(ttl=_DURL_MEM_TTL, max_size=_DURL_MEM_MAX)


def _durl_mem_get(cache_key: str) -> str | None:
    return _durl_mem.get(cache_key)


def _durl_mem_put(cache_key: str, url: str, *, ttl: float | None = None) -> None:
    _durl_mem.put(cache_key, url, ttl=ttl)


def _durl_mem_delete(cache_key: str) -> None:
    _durl_mem.pop(cache_key, None)


async def _cache_durl_entry(vid: str, idx: int, qn: int, desc: str, node: dict | None) -> dict | None:
    """Cache one quality's durl URLs; return its ``supported_src`` entry."""
    if not isinstance(node, dict):
        return None
    durl = node.get("durl")
    if not isinstance(durl, list) or not durl or not isinstance(durl[0], dict):
        return None
    url = durl[0].get("url")
    if not isinstance(url, str) or not url:
        return None
    ext = ".flv" if ".flv" in url.lower() else ".mp4"
    actual_qn = node.get("quality", qn)
    try:
        actual_qn = int(actual_qn)
    except TypeError, ValueError:
        actual_qn = qn
    durl_key = f"mikuinv_{vid}_{idx}_{actual_qn}"
    _durl_mem_put(durl_key, url)
    backups = durl[0].get("backup_url")
    backup_url = (
        backups[0]
        if isinstance(backups, list) and backups and isinstance(backups[0], str) and backups[0] and backups[0] != url
        else None
    )

    async def _write_durl() -> None:
        if backup_url:
            async with appredis.pipeline(transaction=False) as pipe:
                pipe.setex(durl_key, 1800, url)
                pipe.setex(f"{durl_key}_bak", 1800, backup_url)
                await pipe.execute()
        else:
            await appredis.setex(durl_key, 1800, url)

    await run_with_breaker(appredis, _write_durl)
    return {"quality": actual_qn, "new_description": desc, "ext": ext}


def _select_durl_results(results: list, play_data: dict | None) -> list:
    """Collapse same-file dupes to the truthful entry (or [] when empty).

    PGC durl endpoints answer every quality request with the same
    single-quality node (e.g. everything resolves to qn 32 wearing each
    other's labels — seen live on bangumi ep98604). When any request resolves
    exactly, keep one entry per actual quality, preferring exact matches.
    Otherwise keep only the best file served. Relabel mismatches from
    support_formats by actual quality when available. Temp
    ``_requested_qn`` keys are stripped before returning.
    """
    results = [r for r in results if r]
    fmt_desc = _support_format_descriptions(play_data)
    if any(r.get("quality") == r.get("_requested_qn") for r in results):
        by_quality = {}
        for r in results:
            quality = r.get("quality")
            if quality not in by_quality or quality == r.get("_requested_qn"):
                by_quality[quality] = r
        picked = list(by_quality.values())
    else:
        picked = [max(results, key=lambda r: r.get("quality", 0))] if results else []
    for r in picked:
        if r.get("quality") != r.get("_requested_qn") and fmt_desc.get(r.get("quality")):
            r["new_description"] = fmt_desc[r["quality"]]
        r.pop("_requested_qn", None)
    return picked


_durl_sf: SingleflightGroup[list] = SingleflightGroup()


async def _cache_durl_supported_list(vid: str, idx: int, supported: list) -> None:
    if not supported:
        return
    await run_with_breaker(
        appredis,
        lambda: appredis.setex(f"mikuinv_{vid}_{idx}", 1800, pydantic_core.to_json(supported)),
    )


async def fetch_durl_supported_src(
    v,
    vid: str,
    idx: int,
    play_data: dict | None = None,
    ep_id=None,
    max_qualities: int = 4,
    force: bool = False,
    cid=None,
) -> list:
    """Fetch + cache progressive (``durl``) URLs for durl-only videos.

    Returns a ``supported_src`` list of ``{quality, new_description, ext}``
    (the shape ``macros.html`` / ``player.js`` expect for native playback
    via ``/proxy/video/<vid>_<idx>_<qn><ext>``). Each quality's primary +
    backup CDN URL is cached under ``mikuinv_<vid>_<idx>_<qn>`` (``+_bak``),
    and the assembled list under ``mikuinv_<vid>_<idx>`` for fast reuse.

    With ``force=True`` the list cache is bypassed and every quality is
    re-resolved (used to recover from the stale-list race below).
    """

    async def _fetch_uncached() -> list:
        durls_list = play_data.get("durls") if isinstance(play_data, dict) else None
        if isinstance(durls_list, list) and durls_list:
            fmt_desc = _support_format_descriptions(play_data)
            valid_items: list[tuple[int, str, dict]] = []
            seen_qns: set[int] = set()
            for item in durls_list:
                if not isinstance(item, dict):
                    continue
                raw_qn = item.get("quality")
                if isinstance(raw_qn, bool) or not isinstance(raw_qn, int) or raw_qn <= 0:
                    continue
                if raw_qn in seen_qns:
                    continue
                norm_durl = _normalize_durl_segments(item.get("durl"))
                if not norm_durl or not isinstance(norm_durl[0].get("url"), str) or not norm_durl[0]["url"]:
                    continue
                seen_qns.add(raw_qn)
                desc = fmt_desc.get(raw_qn) or str(raw_qn)
                valid_items.append((raw_qn, desc, {**item, "quality": raw_qn, "durl": norm_durl}))
            if valid_items:
                cached_entries = await asyncio.gather(
                    *[_cache_durl_entry(vid, idx, qn, desc, node) for qn, desc, node in valid_items]
                )
                supported = sorted(
                    [e for e in cached_entries if e],
                    key=lambda r: r["quality"],
                    reverse=True,
                )
                if supported:
                    await _cache_durl_supported_list(vid, idx, supported)
                    return supported

        qualities = _durl_quality_list(play_data, max_qualities)

        # Reuse the durl already fetched for the first quality (avoids one request).
        initial_durl = (play_data or {}).get("durl") if isinstance(play_data, dict) else None
        initial_qn = None
        try:
            initial_qn = int((play_data or {}).get("quality") or 0)
        except TypeError, ValueError:
            initial_qn = None

        async def resolve_one(qn: int, desc: str) -> dict | None:
            if initial_durl and initial_qn == qn:
                node = play_data
            else:
                node = await _fetch_single_durl(v, idx, qn, ep_id=ep_id, cid=cid)
            entry = await _cache_durl_entry(vid, idx, qn, desc, node)
            if entry is None:
                return None
            # PGC durl endpoints answer every quality request with the same
            # single-quality node (e.g. everything resolves to qn 32 wearing
            # each other's labels). Track the request so selection can prefer
            # exact matches and relabel mismatches by the quality actually served.
            entry["_requested_qn"] = qn
            return entry

        results = await asyncio.gather(*[resolve_one(qn, desc) for qn, desc in qualities])
        supported = sorted(
            _select_durl_results(results, play_data),
            key=lambda r: r["quality"],
            reverse=True,
        )
        await _cache_durl_supported_list(vid, idx, supported)
        return supported

    if force:
        return await _fetch_uncached()

    cached = await _dash_redis_get(f"mikuinv_{vid}_{idx}")
    if cached:
        data = safe_json_loads(cached)
        if isinstance(data, list) and data:
            return data

    return await _durl_sf.do((vid, idx, ep_id, cid, max_qualities), _fetch_uncached)


def _choose_durl_entry(supported: list, want: int) -> tuple | None:
    """Pick (quality, ext) from a durl supported_src list.

    Best quality at or below the request (mirrors /proxy/video/ fallback
    order); want=0 (e.g. listen-page download) means "best available".
    """
    valid = [
        s
        for s in (supported if isinstance(supported, list) else [])
        if isinstance(s, dict) and isinstance(s.get("quality"), int) and not isinstance(s.get("quality"), bool)
    ]
    if not valid:
        return None
    try:
        want = int(want)
    except TypeError, ValueError:
        want = 0
    candidates = [s for s in valid if s["quality"] <= want] if want > 0 else []
    chosen = candidates[0] if candidates else valid[0]
    return chosen["quality"], chosen.get("ext") or ".mp4"


class _DurlResolveError(Exception):
    """Progressive URL resolution failed; carries the legacy HTTP status."""

    def __init__(self, message: str, status: int = 404):
        super().__init__(message)
        self.status = status


async def _resolve_durl_download(v, vid: str, idx: int, qual: int, play_data: dict | None = None):
    """Resolve ``(url, qn, ext)`` for a durl-only download.

    Tolerates the stale-list race: the ``/proxy/video/`` route deletes
    per-quality CDN keys when it rotates to backups (proxy.py), while the
    quality-list cache (``mikuinv_<vid>_<idx>``) can still reference them.
    On a per-quality miss the resolution is retried once with a forced fresh
    fetch (reusing neither the list cache nor the possibly-stale initial
    ``durl``) before giving up.
    """
    for force in (False, True):
        node_data = play_data
        if force and isinstance(node_data, dict):
            # Drop the possibly-stale initial durl/durls; keep support_formats so
            # all qualities are re-fetched fresh.
            node_data = {**node_data, "durl": None, "durls": None}
        try:
            async with asyncio.timeout(25.0):
                supported = await fetch_durl_supported_src(v, vid, idx, play_data=node_data, force=force)
        except Exception as exc:
            print(f"[DashProxy] durl resolve (force={force}) failed for {vid}:{idx}: {exc}")
            if force:
                raise _DurlResolveError("upstream error", status=502) from exc
            continue
        chosen = _choose_durl_entry(supported, qual) if supported else None
        if chosen is None:
            if force:
                raise _DurlResolveError("no progressive sources", status=404)
            continue
        qn, ext = chosen
        durl_key = f"mikuinv_{vid}_{idx}_{qn}"
        url = await run_with_breaker(
            appredis,
            lambda k=durl_key: appredis.get(k),
            default=_DASH_REDIS_UNAVAILABLE,
        )
        if url is _DASH_REDIS_UNAVAILABLE:
            url = _durl_mem_get(durl_key)
        elif not url and force:
            url = _durl_mem_get(durl_key)
        if url:
            if isinstance(url, bytes):
                url = url.decode()
            return url, qn, ext
        print(f"[DashProxy] durl cache miss for {vid}:{idx}:qn={qn} (force={force}), re-resolving...")
    raise _DurlResolveError("progressive URL expired, please retry", status=404)


# Per-video in-flight dash fetches (singleflight) + negative-cache window for
# failed fetches, so concurrent manifest/track hits share one playurl call.
# Deliberately lock-free: registration and settling are synchronous, so they
# cannot be interrupted by a cancellation landing on the await, which would
# otherwise strand joiners on a dead future.
_dash_inflight: dict[str, asyncio.Future] = {}
_DASH_MISS_TTL = 30

# Process-memory copy of the cached playurl payload. The track proxy reads it
# once per DASH fragment (2-8/s), and Redis was the only copy: a sick Redis
# therefore added its whole failure budget to every fragment (measured 7054ms
# per 256 KiB fragment, against 120ms healthy) and made the manifest route
# raise. 30s is far inside the ~2h signature lifetime, so serving from memory
# cannot hand out dead URLs; `_refresh_dash_data` (403/expiry recovery) drops
# the entry explicitly.
_DASH_MEM_TTL = 30.0
_DASH_MEM_MAX = 64
_DASH_REDIS_UNAVAILABLE = object()


@dataclass(slots=True)
class _CompiledDashEntry:
    data: dict
    min_expiry: int | None
    tracks_by_exact: dict[tuple[str, str, str], dict]
    tracks_by_id: dict[tuple[str, str], dict]
    candidate_plans: dict[tuple[str, str, str], object] = field(default_factory=dict)

    def is_stale(self, skew: int = 60) -> bool:
        return self.min_expiry is not None and time.time() + skew > self.min_expiry

    def lookup_track(self, media_type: str, qn: int, cid: int) -> dict | None:
        if media_type in ("video", "audio"):
            qn_str = str(qn)
            exact = self.tracks_by_exact.get((media_type, qn_str, str(cid)))
            if exact is not None:
                return exact
            return self.tracks_by_id.get((media_type, qn_str))
        return _lookup_track(self.data, media_type, qn, cid)


_dash_mem: _BoundedTtlCache[_CompiledDashEntry] = _BoundedTtlCache(ttl=_DASH_MEM_TTL, max_size=_DASH_MEM_MAX)

_DASH_PGC_CTX_MEM_TTL = float(DASH_PGC_CTX_TTL)
_DASH_PGC_CTX_MEM_MAX = 256
_dash_pgc_ctx_mem: _BoundedTtlCache[dict[str, int]] = _BoundedTtlCache(
    ttl=_DASH_PGC_CTX_MEM_TTL, max_size=_DASH_PGC_CTX_MEM_MAX
)


def _dash_cache_key(vid, idx) -> str:
    return f"miku_dash_{vid}_{idx}"


def _dash_pgc_ctx_key(vid, idx) -> str:
    return f"miku_dash_{vid}_{idx}:pgc"


def _is_final_play_data(data) -> bool:
    """True when play data is renderable (valid dash/durl/durls) or a terminal paywall marker."""
    return bool(isinstance(data, dict) and (data.get("paywall") or has_playable_media(data)))


def _dash_pgc_ctx_mem_put(ctx_key: str, ctx: dict[str, int]) -> None:
    if not ctx:
        return
    _dash_pgc_ctx_mem.put(ctx_key, dict(ctx))


async def _save_dash_pgc_context(vid, idx, *, ep_id=None, cid=None) -> None:
    norm_ep = parse_optional_int(ep_id, min_value=1)
    norm_cid = parse_optional_int(cid, min_value=1)
    if norm_ep is None and norm_cid is None:
        return
    ctx: dict[str, int] = {}
    if norm_ep is not None:
        ctx["ep_id"] = norm_ep
    if norm_cid is not None:
        ctx["cid"] = norm_cid
    ctx_key = _dash_pgc_ctx_key(vid, idx)
    _dash_pgc_ctx_mem_put(ctx_key, ctx)
    await run_with_breaker(
        appredis,
        lambda: appredis.setex(ctx_key, DASH_PGC_CTX_TTL, pydantic_core.to_json(ctx)),
    )


_UNSET = object()


def _parse_dash_pgc_ctx_raw(ctx_key: str, raw) -> tuple[int | None, int | None]:
    if not raw:
        return None, None
    parsed = safe_json_loads(raw)
    if isinstance(parsed, dict):
        norm_ep = parse_optional_int(parsed.get("ep_id"), min_value=1)
        norm_cid = parse_optional_int(parsed.get("cid"), min_value=1)
        if norm_ep is not None or norm_cid is not None:
            ctx: dict[str, int] = {}
            if norm_ep is not None:
                ctx["ep_id"] = norm_ep
            if norm_cid is not None:
                ctx["cid"] = norm_cid
            _dash_pgc_ctx_mem_put(ctx_key, ctx)
            return norm_ep, norm_cid
    return None, None


async def _load_dash_pgc_context(vid, idx) -> tuple[int | None, int | None]:
    ctx_key = _dash_pgc_ctx_key(vid, idx)
    mem = _dash_pgc_ctx_mem.get(ctx_key)
    if mem is not None:
        return parse_optional_int(mem.get("ep_id"), min_value=1), parse_optional_int(mem.get("cid"), min_value=1)
    raw = await _dash_redis_get(ctx_key)
    return _parse_dash_pgc_ctx_raw(ctx_key, raw)


async def _resolve_dash_pgc_context(
    vid, idx, *, ep_id=None, cid=None, prefetched_pgc=_UNSET
) -> tuple[int | None, int | None]:
    norm_ep = parse_optional_int(ep_id, min_value=1)
    norm_cid = parse_optional_int(cid, min_value=1)
    if norm_ep is not None or norm_cid is not None:
        if norm_ep is None or norm_cid is None:
            if prefetched_pgc is not _UNSET:
                stored_ep, stored_cid = prefetched_pgc
            else:
                stored_ep, stored_cid = await _load_dash_pgc_context(vid, idx)
            norm_ep = norm_ep if norm_ep is not None else stored_ep
            norm_cid = norm_cid if norm_cid is not None else stored_cid
        await _save_dash_pgc_context(vid, idx, ep_id=norm_ep, cid=norm_cid)
        return norm_ep, norm_cid
    if prefetched_pgc is not _UNSET:
        return prefetched_pgc
    return await _load_dash_pgc_context(vid, idx)


async def cache_dash_data(vid, idx, data: dict | None) -> bool:
    """Persist a DASH playurl payload to process memory and Redis."""
    if not isinstance(data, dict) or not data.get("dash"):
        return False
    key = _dash_cache_key(vid, idx)
    _dash_mem_put(key, data)
    await run_with_breaker(
        appredis,
        lambda: appredis.setex(key, DASH_CACHE_TTL, pydantic_core.to_json(data)),
    )
    return True


def _compile_dash_entry(data: dict) -> _CompiledDashEntry:
    dash = data.get("dash") if isinstance(data, dict) else None
    if not isinstance(dash, dict):
        dash = {}
    tracks_by_exact: dict[tuple[str, str, str], dict] = {}
    tracks_by_id: dict[tuple[str, str], dict] = {}
    best_expiry: int | None = None

    for media_type in ("video", "audio"):
        for track in _normalize_track_urls(dash.get(media_type)):
            ts = _playurl_url_expiry(track.get("base_url") or track.get("baseUrl"))
            if ts is not None and (best_expiry is None or ts < best_expiry):
                best_expiry = ts
            qn_str = str(track.get("id"))
            tracks_by_exact.setdefault((media_type, qn_str, str(track.get("codecid", 0))), track)
            tracks_by_id.setdefault((media_type, qn_str), track)

    for extra_key in ("dolby", "flac"):
        extra = dash.get(extra_key)
        if not isinstance(extra, dict):
            continue
        for track in _normalize_track_urls(extra.get("audio")):
            ts = _playurl_url_expiry(track.get("base_url") or track.get("baseUrl"))
            if ts is not None and (best_expiry is None or ts < best_expiry):
                best_expiry = ts
            qn_str = str(track.get("id"))
            tracks_by_exact.setdefault(("audio", qn_str, str(track.get("codecid", 0))), track)
            tracks_by_id.setdefault(("audio", qn_str), track)

    return _CompiledDashEntry(
        data=data,
        min_expiry=best_expiry,
        tracks_by_exact=tracks_by_exact,
        tracks_by_id=tracks_by_id,
    )


def _dash_mem_get_entry_for_data(cache_name: str, data: dict | None) -> _CompiledDashEntry | None:
    if data is None:
        return None
    entry = _dash_mem.get(cache_name)
    if entry is not None and entry.data is data:
        return entry
    return None


def _dash_mem_put(cache_name: str, data: dict, *, entry: _CompiledDashEntry | None = None) -> _CompiledDashEntry:
    compiled = _compile_dash_entry(data) if entry is None else entry
    _dash_mem.put(cache_name, compiled)
    return compiled


async def _dash_redis_get(key: str):
    """Bounded Redis GET for the dash payload; ``None`` on miss *or* failure."""
    return await run_with_breaker(appredis, lambda: appredis.get(key), default=None)


async def _dash_redis_mget(keys: list[str] | tuple[str, ...]) -> list:
    """Bounded Redis MGET for dash cache keys; ``[None, ...]`` on failure/cooldown."""
    if not keys:
        return []
    values = await run_with_breaker(appredis, lambda: appredis.mget(keys), default=None)
    if not isinstance(values, (list, tuple)) or len(values) != len(keys):
        return [None] * len(keys)
    return list(values)


async def _fetch_and_cache_dash_data(vid, idx, key, *, ep_id=None, cid=None, prefetched_pgc=_UNSET):
    """Fetch dash play info and cache it. Returns the play data dict or None."""
    resolved_ep_id, resolved_cid = await _resolve_dash_pgc_context(
        vid, idx, ep_id=ep_id, cid=cid, prefetched_pgc=prefetched_pgc
    )
    cred = shared.appcred if is_cred_active(shared.appcred) else None
    v = _make_video(vid, cred)
    fetch_kwargs = {}
    if resolved_ep_id is not None:
        fetch_kwargs["ep_id"] = resolved_ep_id
    if resolved_cid is not None:
        fetch_kwargs["cid"] = resolved_cid
    try:
        async with asyncio.timeout(DASH_FETCH_TIMEOUT):
            data = await video_get_dash_for_qn(v, idx, **fetch_kwargs)
    except TimeoutError:
        print(f"[DashProxy] Fetching dash for {vid}:{idx} timed out")
        data = None
    if not isinstance(data, dict) or not data.get("dash"):
        await run_with_breaker(appredis, lambda: appredis.setex(f"{key}:miss", _DASH_MISS_TTL, "1"))
        if _is_final_play_data(data):
            return data
        return None
    await cache_dash_data(vid, idx, data)
    return data


async def _load_dash_data(
    vid, idx, *, ep_id=None, cid=None, include_non_dash: bool = False, skip_cache_read: bool = False
) -> dict | None:
    """Read cached dash JSON, or fetch + cache it. Returns the dash dict or None.

    Concurrent callers for the same video share one in-flight fetch
    (singleflight), and failed fetches are negative-cached briefly so a
    dead video does not stampede playurl on every manifest/track hit.
    A cancelled owner still settles joiners (with ``None``) instead of
    leaving them waiting on a future that will never resolve.

    The process-memory copy is consulted first (see ``_DASH_MEM_TTL``): the
    track proxy asks once per fragment, and Redis is only the cross-process
    copy. Cached entries whose signed CDN URLs have expired (see
    :meth:`_CompiledDashEntry.is_stale`, the server-side ``isUrlExpired``) are
    dropped and re-fetched instead of serving known-dead URLs.
    """
    key = _dash_cache_key(vid, idx)
    prefetched_pgc = _UNSET
    if not skip_cache_read:
        entry = _dash_mem.get(key)
        if entry is not None:
            if not entry.is_stale(_DASH_EXPIRY_SKEW):
                if ep_id is not None or cid is not None:
                    await _resolve_dash_pgc_context(vid, idx, ep_id=ep_id, cid=cid)
                return entry.data
            print(f"[DashProxy] in-memory playurl for {vid}:{idx} expired, refetching")
            _dash_mem.pop(key, None)

        ctx_key = _dash_pgc_ctx_key(vid, idx)
        cached, miss_flag, raw_pgc = await _dash_redis_mget([key, f"{key}:miss", ctx_key])
        mem_pgc = _dash_pgc_ctx_mem.get(ctx_key)
        if mem_pgc is not None:
            prefetched_pgc = (
                parse_optional_int(mem_pgc.get("ep_id"), min_value=1),
                parse_optional_int(mem_pgc.get("cid"), min_value=1),
            )
        else:
            prefetched_pgc = _parse_dash_pgc_ctx_raw(ctx_key, raw_pgc)

        if cached:
            data = safe_json_loads(cached)
            if isinstance(data, dict) and data.get("dash"):
                compiled = _compile_dash_entry(data)
                if compiled.is_stale(_DASH_EXPIRY_SKEW):
                    print(f"[DashProxy] cached playurl for {vid}:{idx} expired, refetching")
                    await run_with_breaker(appredis, lambda: appredis.delete(key))
                else:
                    _dash_mem_put(key, data, entry=compiled)
                    if ep_id is not None or cid is not None:
                        await _resolve_dash_pgc_context(vid, idx, ep_id=ep_id, cid=cid, prefetched_pgc=prefetched_pgc)
                    return data
        if not include_non_dash and miss_flag:
            return None
    fut = _dash_inflight.get(key)
    if fut is None:
        fut = _dash_inflight[key] = asyncio.get_running_loop().create_future()
    else:
        # Shield: a cancelled joiner must not cancel the shared future for
        # the others (and the owner settles it either way).
        shared_result = await asyncio.shield(fut)
        if not include_non_dash and isinstance(shared_result, dict) and not shared_result.get("dash"):
            return None
        return shared_result
    result = None
    try:
        fetch_kwargs = {}
        if ep_id is not None:
            fetch_kwargs["ep_id"] = ep_id
        if cid is not None:
            fetch_kwargs["cid"] = cid
        if prefetched_pgc is not _UNSET:
            fetch_kwargs["prefetched_pgc"] = prefetched_pgc
        result = await _fetch_and_cache_dash_data(vid, idx, key, **fetch_kwargs)
    except Exception as exc:
        print(f"[DashProxy] dash fetch failed for {vid}:{idx}: {exc}")
        result = None
    finally:
        # Runs on cancellation too: a client disconnect must never leave
        # joiners waiting on an unsettled future. They get None (no negative
        # cache was written, so the next request retries) while the
        # CancelledError keeps propagating.
        _dash_inflight.pop(key, None)
        if not fut.done():
            fut.set_result(result)
    if not include_non_dash and isinstance(result, dict) and not result.get("dash"):
        return None
    return result


async def _refresh_dash_data(vid, idx, *, ep_id=None, cid=None) -> dict | None:
    """Drop cached (and negative-cached) dash JSON and re-fetch fresh upstream.

    The official player's ``prefetchPlayUrl`` recovery: signed CDN URLs die
    after ~2h, so retrying the same cached URL set can never succeed. All
    mirrors of one playurl response share the same expiry window, which is
    why mirror failover alone is not enough. Concurrent refreshers share one
    upstream fetch via :func:`_load_dash_data` singleflight. Returns fresh
    dash_data or None.
    """
    key = _dash_cache_key(vid, idx)
    # Recovery must not be answered from the copy it is trying to replace.
    _dash_mem.pop(key, None)
    await run_with_breaker(appredis, lambda: appredis.delete(key, f"{key}:miss"))
    return await _load_dash_data(vid, idx, ep_id=ep_id, cid=cid, skip_cache_read=True)


# Signature expiry params, in the official player's isUrlExpired check order
# (core.*.js): expires | wsTime | txTime | um_deadline | deadline. The spell
# varies by CDN edge, so all five must be tried; Wangsu (wsTime) and Tencent
# (txTime) encode Unix timestamps in base-16 hex.
_EXPIRY_PARAM_BASES = (
    ("expires", 10),
    ("wsTime", 16),
    ("txTime", 16),
    ("um_deadline", 10),
    ("deadline", 10),
)

# Refresh playurl this far ahead of actual expiry: segments in flight when the
# signature dies would 403 mid-body.
_DASH_EXPIRY_SKEW = 60


def _playurl_url_expiry(url: str | None) -> int | None:
    """Unix expiry from a CDN URL's signature params, else None.

    Server-side mirror of the player's ``isUrlExpired`` param chain. Unknown
    schemes (no stamp found) return None and are never treated as stale.
    """
    if not url:
        return None
    try:
        params = parse_qs(urlparse(url).query)
    except Exception:
        return None
    for name, base in _EXPIRY_PARAM_BASES:
        for raw in params.get(name) or []:
            try:
                ts = int(str(raw).strip(), base)
            except TypeError, ValueError:
                continue
            if ts > 0:
                return ts
    return None


def _lookup_track(dash_data, media_type: str, qn: int, cid: int) -> dict | None:
    """Return a single normalized track from a dash node for a given media type."""
    if not dash_data or not isinstance(dash_data, dict):
        return None
    dash = dash_data.get("dash")
    if not isinstance(dash, dict):
        return None
    if media_type == "audio":
        tracks = list(_normalize_track_urls(dash.get("audio")))
        for extra_key in ("dolby", "flac"):
            extra = dash.get(extra_key)
            if isinstance(extra, dict):
                tracks.extend(_normalize_track_urls(extra.get("audio")))
    else:
        tracks = _normalize_track_urls(dash.get(media_type, []))
    for t in tracks:
        if str(t.get("id")) == str(qn) and str(t.get("codecid", 0)) == str(cid):
            return t
    # Fall back to first match by id only (some responses lack codecid)
    for t in tracks:
        if str(t.get("id")) == str(qn):
            return t
    return None
