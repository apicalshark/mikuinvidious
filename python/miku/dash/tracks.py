# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared DASH playback track helpers for MPD generation and startup warmup."""

from __future__ import annotations

from collections.abc import Mapping

from miku.dash.fetch import _normalize_track_urls

_VIDEO_CODEC_PRIORITIES: dict[str, dict[int, int]] = {
    "auto": {13: 0, 12: 1, 7: 2},
    "av1": {13: 0, 12: 1, 7: 2},
    "hevc": {12: 0, 7: 1, 13: 2},
    "avc": {7: 0, 12: 1, 13: 2},
}


def _coerce_nonneg_int(val) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = int(val)
    except TypeError, ValueError:
        return None
    return num if num >= 0 else None


def sort_video_codec_groups[T](
    codec_groups: Mapping[int, T],
    preferred_codec: str = "auto",
) -> list[tuple[int, T]]:
    priority = _VIDEO_CODEC_PRIORITIES.get(
        (preferred_codec or "auto").lower(),
        _VIDEO_CODEC_PRIORITIES["auto"],
    )
    return sorted(
        codec_groups.items(),
        key=lambda pair: (priority.get(pair[0], 99), pair[0]),
    )


def select_playback_audio_tracks(dash: dict) -> list[dict]:
    if not isinstance(dash, dict):
        return []
    audios = _normalize_track_urls(dash.get("audio", []))
    if not audios:
        dolby = dash.get("dolby")
        if isinstance(dolby, dict):
            audios = _normalize_track_urls(dolby.get("audio", []))
    if not audios:
        flac = dash.get("flac")
        if isinstance(flac, dict):
            audios = _normalize_track_urls(flac.get("audio", []))
    return audios
