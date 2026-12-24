# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

from typing import Any


def parse_optional_int(value: Any, *, min_value: int | None = None) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = int(value)
    except TypeError, ValueError, OverflowError:
        return None
    if min_value is not None and parsed < min_value:
        return None
    return parsed


def coerce_int(value: Any, default: int = 0, *, min_value: int | None = None) -> int:
    parsed = parse_optional_int(value, min_value=min_value)
    return default if parsed is None else parsed


def clamp_int(value: Any, default: int, *, min_value: int = 0, max_value: int | None = None) -> int:
    parsed = parse_optional_int(value)
    if parsed is None:
        return default
    clamped = max(min_value, parsed)
    if max_value is not None:
        clamped = min(clamped, max_value)
    return clamped
