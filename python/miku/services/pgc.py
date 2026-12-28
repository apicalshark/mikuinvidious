# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared Redis-backed PGC season cache service with singleflight coalescing."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import miku.state as shared
from miku.core.singleflight import SingleflightGroup

_PGC_SEASON_URL = "https://api.bilibili.com/pgc/view/web/season"
_EPISODE_FIELDS = ("id", "aid", "bvid", "cid", "title", "long_title", "cover", "duration")
_STAT_FIELDS = ("views", "likes", "coins", "favorites", "share")

_pgc_season_sf: SingleflightGroup[PgcSeasonResult] = SingleflightGroup()
_EP_SEASON_INDEX_MAX = 8192
_ep_season_index: OrderedDict[int, int] = OrderedDict()


def _ep_index_get(ep_id: int) -> int | None:
    season_id = _ep_season_index.get(ep_id)
    if season_id is not None:
        _ep_season_index.move_to_end(ep_id)
    return season_id


def _ep_index_put(ep_id: int, season_id: int) -> None:
    _ep_season_index[ep_id] = season_id
    _ep_season_index.move_to_end(ep_id)
    while len(_ep_season_index) > _EP_SEASON_INDEX_MAX:
        _ep_season_index.popitem(last=False)


def _ep_index_record_season(season: dict[str, Any]) -> None:
    season_id = season.get("season_id")
    if not isinstance(season_id, int) or isinstance(season_id, bool):
        return
    for ep in iter_season_episodes(season):
        if not isinstance(ep, dict):
            continue
        eid = ep.get("id")
        if isinstance(eid, int) and not isinstance(eid, bool):
            _ep_index_put(eid, season_id)


@dataclass(slots=True)
class PgcSeasonResult:
    """Structured result for cached or live PGC season lookups."""

    season: dict[str, Any]
    episode: dict[str, Any] | None
    from_cache: bool = False
    stale: bool = False


def _pgc_cache_ttl_seconds() -> int:
    return max(0, shared.cache_minutes("bangumi_minutes", 60)) * 60


def season_cache_key(season_id: int) -> str:
    return f"pgc:season:{season_id}"


def _ep_cache_key(ep_id: int) -> str:
    return f"pgc:ep:{ep_id}"


def _normalize_episode(raw_ep: dict[str, Any]) -> dict[str, Any]:
    return {field: raw_ep[field] for field in _EPISODE_FIELDS if field in raw_ep}


def normalize_pgc_seasons(raw_seasons: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_seasons, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_seasons:
        if not isinstance(item, dict):
            continue
        sid = item.get("season_id")
        if sid is None:
            continue
        out.append(
            {
                "season_id": sid,
                "season_title": str(item.get("season_title") or item.get("title") or "").strip(),
                "badge": str(item.get("badge") or "").strip(),
            }
        )
    return out


def _normalize_areas(raw_areas: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_areas, list):
        return []
    out: list[dict[str, Any]] = []
    for area in raw_areas:
        if not isinstance(area, dict):
            continue
        name = str(area.get("name") or "").strip()
        if not name:
            continue
        entry: dict[str, Any] = {"name": name}
        if area.get("id") is not None:
            entry["id"] = area["id"]
        out.append(entry)
    return out


def _normalize_styles(raw_styles: Any) -> list[str]:
    if not isinstance(raw_styles, list):
        return []
    out: list[str] = []
    for style in raw_styles:
        if isinstance(style, str):
            text = style.strip()
            if text:
                out.append(text)
    return out


def _normalize_new_ep(raw_new_ep: Any) -> dict[str, Any]:
    if not isinstance(raw_new_ep, dict):
        return {}
    out: dict[str, Any] = {}
    for field in ("id", "desc", "index_show", "title"):
        if field in raw_new_ep and raw_new_ep[field] is not None:
            out[field] = raw_new_ep[field]
    return out


def _normalize_rating(raw_rating: Any) -> dict[str, Any] | None:
    if not isinstance(raw_rating, dict) or raw_rating.get("score") is None:
        return None
    out: dict[str, Any] = {"score": raw_rating["score"]}
    if raw_rating.get("count") is not None:
        out["count"] = raw_rating["count"]
    return out


def _normalize_season(res: dict[str, Any]) -> dict[str, Any]:
    raw_publish = res.get("publish")
    if isinstance(raw_publish, dict) and "pub_time" in raw_publish:
        pub_time = raw_publish.get("pub_time", "")
    else:
        pub_time = res.get("pub_time", "")

    raw_stat = res.get("stat")
    stat = {field: raw_stat[field] for field in _STAT_FIELDS if field in raw_stat} if isinstance(raw_stat, dict) else {}

    raw_episodes = res.get("episodes")
    episodes = (
        [_normalize_episode(ep) for ep in raw_episodes if isinstance(ep, dict)]
        if isinstance(raw_episodes, list)
        else []
    )

    raw_sections = res.get("section")
    sections: list[dict[str, Any]] = []
    if isinstance(raw_sections, list):
        for sec in raw_sections:
            if not isinstance(sec, dict):
                continue
            raw_sec_eps = sec.get("episodes")
            sec_eps = (
                [_normalize_episode(ep) for ep in raw_sec_eps if isinstance(ep, dict)]
                if isinstance(raw_sec_eps, list)
                else []
            )
            sections.append({"title": sec.get("title") or "", "episodes": sec_eps})

    return {
        "season_id": res.get("season_id"),
        "title": res.get("title", ""),
        "evaluate": res.get("evaluate", "No description"),
        "cover": res.get("cover"),
        "pub_time": pub_time,
        "stat": stat,
        "episodes": episodes,
        "section": sections,
        "seasons": normalize_pgc_seasons(res.get("seasons")),
        "areas": _normalize_areas(res.get("areas")),
        "styles": _normalize_styles(res.get("styles")),
        "new_ep": _normalize_new_ep(res.get("new_ep")),
        "rating": _normalize_rating(res.get("rating")),
    }


def iter_season_episodes(season: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(season, dict):
        return []
    raw_episodes = season.get("episodes")
    episodes = list(raw_episodes) if isinstance(raw_episodes, list) else []
    raw_sections = season.get("section")
    if isinstance(raw_sections, list):
        for section in raw_sections:
            if isinstance(section, dict):
                sec_eps = section.get("episodes")
                if isinstance(sec_eps, list):
                    episodes.extend(sec_eps)
    return episodes


def find_episode(season: dict[str, Any], ep_id: int) -> dict[str, Any] | None:
    for ep in iter_season_episodes(season):
        if isinstance(ep, dict) and ep.get("id") == ep_id:
            return ep
    return None


def build_ep_entry(season: dict[str, Any], ep: dict[str, Any]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "pic": ep.get("cover") or season.get("cover"),
        "title": f"{season.get('title', '')} - {ep.get('title', '')}",
        "cid": ep.get("cid"),
    }
    season_id = season.get("season_id")
    if season_id is not None:
        entry["season_id"] = season_id
    return entry


def is_usable_pgc_season(season: Any) -> bool:
    if not isinstance(season, dict):
        return False
    title = season.get("title")
    if isinstance(title, str) and title.strip():
        return True
    return any(isinstance(ep, dict) for ep in iter_season_episodes(season))


def _parse_cached_season(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict) or not isinstance(entry.get("episodes"), list):
        return None
    raw_section = entry.get("section")
    if raw_section is not None and not isinstance(raw_section, list):
        return None
    if not is_usable_pgc_season(entry):
        return None
    return entry


def _parse_cached_ep_meta(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    if not (entry.get("pic") or entry.get("title") or entry.get("cid") is not None):
        return None
    return {
        "pic": entry.get("pic") or "",
        "title": entry.get("title") or "",
        "cid": entry.get("cid"),
    }


async def _read_cached_season_by_id(
    season_id: int,
    ttl_seconds: int,
) -> tuple[dict[str, Any] | None, bool]:
    try:
        season_raw, season_is_stale = await shared.cache_get_stale(season_cache_key(season_id), ttl_seconds)
    except Exception:
        return None, False
    season = _parse_cached_season(season_raw)
    if season is None:
        return None, False
    _ep_index_record_season(season)
    return season, season_is_stale


async def _lookup_cached_season(
    ep_id: int,
    ttl_seconds: int,
) -> tuple[PgcSeasonResult | None, PgcSeasonResult | None]:
    if ttl_seconds <= 0:
        return None, None
    indexed_season_id = _ep_index_get(ep_id)
    if indexed_season_id is not None:
        season, season_is_stale = await _read_cached_season_by_id(indexed_season_id, ttl_seconds)
        if season is not None:
            episode = find_episode(season, ep_id)
            if episode is not None:
                result = PgcSeasonResult(season=season, episode=episode, from_cache=True, stale=season_is_stale)
                if not season_is_stale:
                    return result, None
                return None, result
        _ep_season_index.pop(ep_id, None)
    try:
        ep_entry, ep_is_stale = await shared.cache_get_stale(_ep_cache_key(ep_id), ttl_seconds)
    except Exception:
        return None, None
    if not isinstance(ep_entry, dict):
        return None, None
    season_id = ep_entry.get("season_id")
    if season_id is None:
        return None, None
    season, season_is_stale = await _read_cached_season_by_id(season_id, ttl_seconds)
    if season is None:
        return None, None
    episode = find_episode(season, ep_id)
    if episode is None:
        return None, None
    is_stale = ep_is_stale or season_is_stale
    result = PgcSeasonResult(season=season, episode=episode, from_cache=True, stale=is_stale)
    if not is_stale:
        return result, None
    return None, result


async def _lookup_cached_season_by_ssid(
    season_id: int,
    ttl_seconds: int,
) -> tuple[PgcSeasonResult | None, PgcSeasonResult | None]:
    if ttl_seconds <= 0:
        return None, None
    season, season_is_stale = await _read_cached_season_by_id(season_id, ttl_seconds)
    if season is None:
        return None, None
    result = PgcSeasonResult(season=season, episode=None, from_cache=True, stale=season_is_stale)
    if not season_is_stale:
        return result, None
    return None, result


async def _write_season_and_episodes(season: dict[str, Any], ttl_seconds: int) -> None:
    if ttl_seconds <= 0:
        return
    entries: dict[str, dict[str, Any]] = {}
    season_id = season.get("season_id")
    if season_id is not None:
        entries[season_cache_key(season_id)] = season
    for ep in iter_season_episodes(season):
        if not isinstance(ep, dict):
            continue
        eid = ep.get("id")
        if eid is None:
            continue
        entries[_ep_cache_key(eid)] = build_ep_entry(season, ep)
    if entries:
        _ep_index_record_season(season)
        try:
            await shared.cache_mset(entries, ttl_seconds)
        except Exception:
            pass


async def _fetch_season_upstream(
    *,
    ep_id: int | None = None,
    season_id: int | None = None,
    credential: Any = None,
) -> dict[str, Any]:
    from miku.api.client import Api

    if (ep_id is None) == (season_id is None):
        raise ValueError("Specify exactly one of ep_id or season_id")
    api = Api(_PGC_SEASON_URL, "GET", verify=False, use_credential=False, credential=credential)
    api.params = {"ep_id": ep_id} if ep_id is not None else {"season_id": season_id}
    data = await api.request()
    if not isinstance(data, dict):
        raise ValueError("Invalid PGC season payload")
    res = data.get("result", data)
    if not isinstance(res, dict):
        raise ValueError("Invalid PGC season payload")
    return res


async def _load_pgc_season(
    *,
    sf_key: str,
    lookup_cached: Callable[[int], Awaitable[tuple[PgcSeasonResult | None, PgcSeasonResult | None]]],
    fetch_upstream: Callable[[Any], Awaitable[dict[str, Any]]],
    build_result: Callable[[dict[str, Any]], tuple[PgcSeasonResult, bool]],
    credential: Any = None,
    skip_cache_read: bool = False,
) -> PgcSeasonResult:
    ttl_seconds = _pgc_cache_ttl_seconds()
    stale_result: PgcSeasonResult | None = None
    if not skip_cache_read:
        fresh, stale_result = await lookup_cached(ttl_seconds)
        if fresh is not None:
            return fresh

    cred = shared.appcred if credential is None else credential

    async def _load() -> PgcSeasonResult:
        try:
            raw_season = await fetch_upstream(cred)
        except Exception:
            if stale_result is not None:
                return stale_result
            raise

        season = _normalize_season(raw_season)
        try:
            result, should_cache = build_result(season)
        except Exception:
            if stale_result is not None:
                return stale_result
            raise
        if ttl_seconds > 0 and should_cache:
            await _write_season_and_episodes(result.season, ttl_seconds)
        return result

    try:
        return await _pgc_season_sf.do(sf_key, _load)
    except Exception:
        if stale_result is not None:
            return stale_result
        raise


async def get_pgc_season_by_ep(
    ep_id: int,
    *,
    credential: Any = None,
    _skip_cache_read: bool = False,
) -> PgcSeasonResult:
    """Fetch normalized PGC season data for an episode with Redis caching, stale fallback, and singleflight."""

    def _build(season: dict[str, Any]) -> tuple[PgcSeasonResult, bool]:
        episode = find_episode(season, ep_id)
        return PgcSeasonResult(season=season, episode=episode, from_cache=False, stale=False), episode is not None

    return await _load_pgc_season(
        sf_key=_ep_cache_key(ep_id),
        lookup_cached=lambda ttl: _lookup_cached_season(ep_id, ttl),
        fetch_upstream=lambda cred: _fetch_season_upstream(ep_id=ep_id, credential=cred),
        build_result=_build,
        credential=credential,
        skip_cache_read=_skip_cache_read,
    )


async def get_pgc_season_by_ssid(
    season_id: int,
    *,
    credential: Any = None,
    _skip_cache_read: bool = False,
) -> PgcSeasonResult:
    """Fetch normalized PGC season data by season_id with Redis caching, stale fallback, and singleflight."""

    def _build(season: dict[str, Any]) -> tuple[PgcSeasonResult, bool]:
        if not is_usable_pgc_season(season):
            raise ValueError("Empty PGC season payload")
        if season.get("season_id") is None:
            season["season_id"] = season_id
        return PgcSeasonResult(season=season, episode=None, from_cache=False, stale=False), True

    return await _load_pgc_season(
        sf_key=season_cache_key(season_id),
        lookup_cached=lambda ttl: _lookup_cached_season_by_ssid(season_id, ttl),
        fetch_upstream=lambda cred: _fetch_season_upstream(season_id=season_id, credential=cred),
        build_result=_build,
        credential=credential,
        skip_cache_read=_skip_cache_read,
    )


async def get_pgc_episode_meta(
    ep_id: int,
    *,
    credential: Any = None,
) -> dict[str, Any] | None:
    """Resolve lightweight episode metadata (pic, title, cid) from Redis or shared PGC season fetch."""
    ttl_seconds = _pgc_cache_ttl_seconds()
    stale_ep: dict[str, Any] | None = None
    if ttl_seconds > 0:
        try:
            cached_ep, is_stale = await shared.cache_get_stale(_ep_cache_key(ep_id), ttl_seconds)
        except Exception:
            cached_ep, is_stale = None, False
        parsed = _parse_cached_ep_meta(cached_ep)
        if parsed is not None:
            if not is_stale:
                return parsed
            stale_ep = parsed

    try:
        result = await get_pgc_season_by_ep(ep_id, credential=credential, _skip_cache_read=True)
    except Exception:
        if stale_ep is not None:
            return stale_ep
        raise

    if result.episode is None:
        return None
    entry = build_ep_entry(result.season, result.episode)
    return {
        "pic": entry.get("pic") or "",
        "title": entry.get("title") or "",
        "cid": entry.get("cid"),
    }


def clear_pgc_singleflight() -> None:
    """Clear in-flight singleflight entries and ep->season LRU index for PGC season fetches."""
    _pgc_season_sf.clear()
    _ep_season_index.clear()
