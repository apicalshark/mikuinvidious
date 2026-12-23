# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared Redis-backed PGC season cache service with singleflight coalescing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import miku.state as shared
from miku.core.singleflight import SingleflightGroup

_PGC_SEASON_URL = "https://api.bilibili.com/pgc/view/web/season"
_EPISODE_FIELDS = ("id", "bvid", "cid", "title", "long_title", "cover", "duration")
_STAT_FIELDS = ("views", "likes", "coins", "favorites", "share")

_pgc_season_sf: SingleflightGroup[PgcSeasonResult] = SingleflightGroup()


@dataclass(slots=True)
class PgcSeasonResult:
    """Structured result for cached or live PGC season lookups."""

    season: dict[str, Any]
    episode: dict[str, Any] | None
    from_cache: bool = False
    stale: bool = False


def _pgc_cache_ttl_seconds() -> int:
    return max(0, shared.cache_minutes("bangumi_minutes", 60)) * 60


def _season_cache_key(season_id: int) -> str:
    return f"pgc:season:{season_id}"


def _ep_cache_key(ep_id: int) -> str:
    return f"pgc:ep:{ep_id}"


def _normalize_episode(raw_ep: dict[str, Any]) -> dict[str, Any]:
    return {field: raw_ep[field] for field in _EPISODE_FIELDS if field in raw_ep}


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
    }


def iter_season_episodes(season: dict[str, Any]) -> list[dict[str, Any]]:
    episodes = list(season.get("episodes") or [])
    for section in season.get("section") or []:
        if isinstance(section, dict):
            episodes.extend(section.get("episodes") or [])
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


def _parse_cached_season(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict) or not isinstance(entry.get("episodes"), list):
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


async def _lookup_cached_season(
    ep_id: int,
    ttl_seconds: int,
) -> tuple[PgcSeasonResult | None, PgcSeasonResult | None]:
    if ttl_seconds <= 0:
        return None, None
    try:
        ep_entry, ep_is_stale = await shared.cache_get_stale(_ep_cache_key(ep_id), ttl_seconds)
    except Exception:
        return None, None
    if not isinstance(ep_entry, dict):
        return None, None
    season_id = ep_entry.get("season_id")
    if season_id is None:
        return None, None
    try:
        season_raw, season_is_stale = await shared.cache_get_stale(_season_cache_key(season_id), ttl_seconds)
    except Exception:
        return None, None
    season = _parse_cached_season(season_raw)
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


async def _write_season_and_episodes(season: dict[str, Any], ttl_seconds: int) -> None:
    if ttl_seconds <= 0:
        return
    season_id = season.get("season_id")
    if season_id is not None:
        try:
            await shared.cache_set(_season_cache_key(season_id), season, ttl_seconds)
        except Exception:
            pass
    ep_entries: dict[str, dict[str, Any]] = {}
    for ep in iter_season_episodes(season):
        if not isinstance(ep, dict):
            continue
        eid = ep.get("id")
        if eid is None:
            continue
        ep_entries[_ep_cache_key(eid)] = build_ep_entry(season, ep)
    if ep_entries:
        try:
            await shared.cache_set_many(ep_entries, ttl_seconds)
        except Exception:
            pass


async def _fetch_season_upstream(ep_id: int, credential: Any) -> dict[str, Any]:
    from miku.api.client import Api

    has_sess = bool(credential and credential.sessdata)
    api = Api(_PGC_SEASON_URL, "GET", verify=has_sess, credential=credential)
    api.params = {"ep_id": ep_id}
    data = await api.request()
    if not isinstance(data, dict):
        raise ValueError("Invalid PGC season payload")
    res = data.get("result", data)
    if not isinstance(res, dict):
        raise ValueError("Invalid PGC season payload")
    return res


async def get_pgc_season_by_ep(
    ep_id: int,
    *,
    credential: Any = None,
) -> PgcSeasonResult:
    """Fetch normalized PGC season data for an episode with Redis caching, stale fallback, and singleflight."""
    ttl_seconds = _pgc_cache_ttl_seconds()
    fresh, stale_result = await _lookup_cached_season(ep_id, ttl_seconds)
    if fresh is not None:
        return fresh

    cred = shared.appcred if credential is None else credential

    async def _load() -> PgcSeasonResult:
        inner_stale = stale_result
        inner_fresh, inner_stale_check = await _lookup_cached_season(ep_id, ttl_seconds)
        if inner_fresh is not None:
            return inner_fresh
        if inner_stale_check is not None:
            inner_stale = inner_stale_check

        try:
            raw_season = await _fetch_season_upstream(ep_id, cred)
        except Exception:
            if inner_stale is not None:
                return inner_stale
            raise

        season = _normalize_season(raw_season)
        episode = find_episode(season, ep_id)
        if ttl_seconds > 0 and episode is not None:
            await _write_season_and_episodes(season, ttl_seconds)
        return PgcSeasonResult(season=season, episode=episode, from_cache=False, stale=False)

    return await _pgc_season_sf.do(_ep_cache_key(ep_id), _load)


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
        result = await get_pgc_season_by_ep(ep_id, credential=credential)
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
    """Clear in-flight singleflight entries for PGC season fetches."""
    _pgc_season_sf.clear()
