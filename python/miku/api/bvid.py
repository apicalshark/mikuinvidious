# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Canonical Bilibili AV/BV identifier conversion utilities.

Matches PipePipe's DeviceForger utils (the modern algorithm Bilibili uses
for current bvid formats).
"""

from __future__ import annotations

import re

_XOR_CODE = 23442827791579
_MASK_CODE = 2251799813685247
_MAX_AID = 1 << 51
_BASE = 58
_TABLE = "FcwAPNKTMug3GV5Lj7EJnHpWsx4tb8haYeviqBz6rkCy12mUSDQX9RdoZf"
_ITABLE = {c: i for i, c in enumerate(_TABLE)}


_BVID_RE = re.compile(r"BV[a-zA-Z0-9]{10}")
_AVID_RE = re.compile(r"av[0-9]{1,20}")


def is_valid_bvid(vid: object) -> bool:
    return isinstance(vid, str) and bool(_BVID_RE.fullmatch(vid)) and all(char in _ITABLE for char in vid[3:])


def is_valid_avid(vid: object) -> bool:
    if not isinstance(vid, str) or not _AVID_RE.fullmatch(vid):
        return False
    aid = int(vid[2:])
    return 0 < aid < _MAX_AID


def is_valid_vid(vid: object) -> bool:
    return is_valid_bvid(vid) or is_valid_avid(vid)


def bv2av(x: str) -> int:
    """Convert a 12-character Bilibili BV identifier to its numeric AV (aid).

    Raises ArgsException if x is not a valid 12-character BV ID.
    """
    if not is_valid_bvid(x):
        from miku.api.exceptions import ArgsException

        raise ArgsException(
            "Invalid bvid: must be a 12-character case-sensitive string starting with BV, containing only letters and digits."
        )
    arr = list(x)
    arr[3], arr[9] = arr[9], arr[3]
    arr[4], arr[7] = arr[7], arr[4]
    sub = "".join(arr[3:])
    tmp = 0
    for c in sub:
        tmp = tmp * _BASE + _ITABLE[c]
    return (tmp & _MASK_CODE) ^ _XOR_CODE


def av2bv(x: int | str) -> str:
    """Convert a numeric AV ID (or string like '170001' or 'av170001') to a 12-character BV string.

    Raises ArgsException unless the parsed aid is an integer with 0 < aid < 2**51.
    """
    from miku.api.validation import parse_positive_id

    aid = parse_positive_id(x, "aid", prefixes=("av", "AV"), max_exclusive=_MAX_AID)

    tmp = (_MAX_AID | aid) ^ _XOR_CODE
    r = list("BV1000000000")
    idx = len(r) - 1
    while tmp > 0:
        r[idx] = _TABLE[tmp % _BASE]
        tmp //= _BASE
        idx -= 1
    r[3], r[9] = r[9], r[3]
    r[4], r[7] = r[7], r[4]
    return "".join(r)
