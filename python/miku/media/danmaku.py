# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Server-Side danmaku translation"""

import html
import json
import math
import re
from functools import lru_cache

# Fallback extractor for payloads the strict XML parser rejects (upstream
# occasionally returns malformed/truncated XML — historically failing at the
# same position across many videos). Matches the same <d p="...">text</d>
# shape the strict path handles; entities are unescaped and stray inner tags
# stripped so one bad node can't kill the whole file.
_DANMAKU_RE = re.compile(r'<d\s+p="([^"]*)">(.*?)</d>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_DANMAKU_MODES = {1: "rtl", 4: "bottom", 5: "top", 6: "ltr", 7: "rtl", 8: "rtl"}
_DANMAKU_MODE_INTS = {"1": 1, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8}
_DARK_TEXT_SHADOW = "-1px -1px #000, -1px 1px #000, 1px -1px #000, 1px 1px #000"
_LIGHT_TEXT_SHADOW = "-1px -1px #fff, -1px 1px #fff, 1px -1px #fff, 1px 1px #fff"


def parse_danmaku(xml_text: str | None) -> list[dict]:
    """Parse danmaku XML into list of dictionaries."""
    if not xml_text or not isinstance(xml_text, str):
        return []
    return danmaku_xml_fallback(xml_text)


@lru_cache(maxsize=512)
def _danmaku_style(fontsize: int, color: int) -> dict:
    ftcolor = f"{color:06x}" if color >= 0 else hex(color)[2:].zfill(6)
    is_black = ftcolor == "000000"
    hex_color = f"#{ftcolor}"
    return {
        "fontSize": f"{fontsize}px",
        "color": hex_color,
        "textShadow": _LIGHT_TEXT_SHADOW if is_black else _DARK_TEXT_SHADOW,
        "font": f"{fontsize}px sans-serif",
        "whiteSpace": "pre",
        "fillStyle": hex_color,
        "strokeStyle": "#fff" if is_black else "#000",
        "lineWidth": 2.0,
    }


def _build_danmaku_entry(time_sec: float, mode: int, fontsize: int, color: int, text: str) -> dict:
    m = _DANMAKU_MODES.get(mode)
    if m is None or not text:
        return {}

    if mode == 7 and text.startswith("["):
        try:
            arr = json.loads(text)
            if isinstance(arr, list):
                if len(arr) >= 5 and isinstance(arr[4], str):
                    text = arr[4]
                elif len(arr) > 0 and isinstance(arr[0], list) and len(arr[0]) >= 5 and isinstance(arr[0][4], str):
                    text = arr[0][4]
        except Exception:
            pass

    if not text:
        return {}

    ftsize = fontsize or 25
    return {
        "text": text,
        "mode": m,
        "time": time_sec,
        "style": _danmaku_style(ftsize, color),
    }


def _danmaku_entry(p_str, text):
    p = (p_str or "").split(",")
    if len(p) < 2:
        return {}

    mode = _DANMAKU_MODE_INTS.get(p[1])
    if mode is None or not text:
        return {}

    try:
        time_sec = float(p[0])
    except ValueError:
        return {}
    if not math.isfinite(time_sec):
        return {}

    try:
        ftsize = int(p[2]) or 25
        color = int(p[3])
    except ValueError, IndexError:
        ftsize = 25
        color = 0xFFFFFF

    return _build_danmaku_entry(time_sec, mode, ftsize, color, text)


def danmaku_xml_fallback(xml_text):
    """Best-effort danmaku extraction when strict XML parsing fails."""
    results = []
    if not xml_text:
        return results
    for match in _DANMAKU_RE.finditer(xml_text):
        raw_text = match.group(2)
        if "<" in raw_text:
            raw_text = _TAG_RE.sub("", raw_text)
        if "&" in raw_text:
            raw_text = html.unescape(raw_text)
        text = raw_text.strip()
        res = _danmaku_entry(match.group(1), text)
        if res:
            results.append(res)
    return results


def _read_varint(buf: bytes, pos: int, end: int | None = None) -> tuple[int, int]:
    val = 0
    shift = 0
    n = len(buf) if end is None else end
    while pos < n:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 63:
            raise ValueError("Malformed varint")
    raise ValueError("Truncated varint")


def _skip_field(buf: bytes, pos: int, wire_type: int, end: int | None = None) -> int:
    n = len(buf) if end is None else end
    if wire_type == 0:
        _, pos = _read_varint(buf, pos, n)
        return pos
    if wire_type == 1:
        if pos + 8 > n:
            raise ValueError("Truncated 64-bit field")
        return pos + 8
    if wire_type == 2:
        length, pos = _read_varint(buf, pos, n)
        if pos + length > n:
            raise ValueError("Truncated length-delimited field")
        return pos + length
    if wire_type == 5:
        if pos + 4 > n:
            raise ValueError("Truncated 32-bit field")
        return pos + 4
    raise ValueError(f"Unsupported wire type {wire_type}")


def _decode_danmaku_elem(buf: bytes, start: int = 0, end: int | None = None) -> dict:
    pos = start
    n = len(buf) if end is None else end
    progress = 0
    mode = 1
    fontsize = 25
    color = 0xFFFFFF
    content = ""
    while pos < n:
        tag, pos = _read_varint(buf, pos, n)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 2 and wire_type == 0:
            progress, pos = _read_varint(buf, pos, n)
        elif field_num == 3 and wire_type == 0:
            mode, pos = _read_varint(buf, pos, n)
        elif field_num == 4 and wire_type == 0:
            fontsize, pos = _read_varint(buf, pos, n)
        elif field_num == 5 and wire_type == 0:
            color, pos = _read_varint(buf, pos, n)
        elif field_num == 7 and wire_type == 2:
            length, pos = _read_varint(buf, pos, n)
            if pos + length > n:
                raise ValueError("Truncated danmaku content")
            content = buf[pos : pos + length].decode("utf-8", errors="replace").strip()
            pos += length
        else:
            pos = _skip_field(buf, pos, wire_type, n)
    return _build_danmaku_entry(progress / 1000.0, mode, fontsize, color, content)


def parse_danmaku_pb(data: bytes | None) -> list[dict]:
    if not data or not isinstance(data, (bytes, bytearray)):
        return []
    buf = data if isinstance(data, bytes) else bytes(data)
    results = []
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos, n)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 1 and wire_type == 2:
            length, pos = _read_varint(buf, pos, n)
            elem_end = pos + length
            if elem_end > n:
                raise ValueError("Truncated danmaku element")
            entry = _decode_danmaku_elem(buf, pos, elem_end)
            pos = elem_end
            if entry:
                results.append(entry)
        else:
            pos = _skip_field(buf, pos, wire_type, n)
    return results
