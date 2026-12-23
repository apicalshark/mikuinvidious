# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared positive integer identifier validation for Bilibili API modules."""

from __future__ import annotations

from miku.api.exceptions import ArgsException


def parse_positive_id(
    value,
    name: str,
    *,
    prefixes: tuple[str, ...] = (),
    case_insensitive_prefixes: bool = False,
    max_exclusive: int | None = None,
) -> int:
    if isinstance(value, bool):
        raise ArgsException(f"Invalid {name}: bool is not allowed.")
    if isinstance(value, str):
        raw = value
        if prefixes:
            if case_insensitive_prefixes:
                lower = raw.lower()
                for prefix in prefixes:
                    if lower.startswith(prefix.lower()):
                        raw = raw[len(prefix) :]
                        break
            else:
                for prefix in prefixes:
                    if raw.startswith(prefix):
                        raw = raw[len(prefix) :]
                        break
        if not raw or not raw.isascii() or not raw.isdigit():
            raise ArgsException(f"Invalid {name}: must be a positive integer.")
        value = int(raw)
    elif not isinstance(value, int):
        raise ArgsException(f"Invalid {name}: must be a positive integer.")
    if value <= 0:
        raise ArgsException(f"{name} must be greater than 0.")
    if max_exclusive is not None and value >= max_exclusive:
        raise ArgsException(f"{name} must be greater than 0 and less than {max_exclusive}.")
    return value
