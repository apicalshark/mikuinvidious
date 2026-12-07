# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Server-Side danmaku translation"""

import html
import json
import re

# Fallback extractor for payloads the strict XML parser rejects (upstream
# occasionally returns malformed/truncated XML — historically failing at the
# same position across many videos). Matches the same <d p="...">text</d>
# shape the strict path handles; entities are unescaped and stray inner tags
# stripped so one bad node can't kill the whole file.
_DANMAKU_RE = re.compile(r'<d\s+p="([^"]*)">(.*?)</d>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")


def parse_danmaku(xml_text: str | None) -> list[dict]:
    """Parse danmaku XML into list of dictionaries."""
    if not xml_text or not isinstance(xml_text, str):
        return []
    return danmaku_xml_fallback(xml_text)


def _danmaku_entry(p_str, text):
    p = (p_str or "").split(",")

    try:
        # Modes: 1:RTL, 4:Bottom, 5:Top, 6:LTR.
        # Mode 7 & 8 are advanced/special danmaku, which we don't fully support yet.
        m = ({"6": "ltr", "1": "rtl", "5": "top", "4": "bottom", "7": "rtl", "8": "rtl"})[p[1]]
    except KeyError, IndexError:
        return {}

    if not text:
        return {}

    if len(p) > 1 and p[1] == "7" and text.startswith("["):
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

    try:
        ftsize = int(p[2]) or 25
        ftcolor = hex(int(p[3]))[2:].zfill(6)  # Ensure 6 digits
    except ValueError, IndexError:
        ftsize = 25
        ftcolor = "ffffff"

    return {
        "text": text,
        "mode": m,
        "time": float(p[0]) if len(p) > 0 else 0.0,
        "style": {
            "fontSize": f"{ftsize}px",
            "color": f"#{ftcolor}",
            "textShadow": "-1px -1px #fff, -1px 1px #fff, 1px -1px #fff, 1px 1px #fff"
            if ftcolor == "000000"
            else "-1px -1px #000, -1px 1px #000, 1px -1px #000, 1px 1px #000",
            "font": f"{ftsize}px sans-serif",
            "whiteSpace": "pre",
            "fillStyle": f"#{ftcolor}",
            "strokeStyle": "#fff" if ftcolor == "000000" else "#000",
            "lineWidth": 2.0,
        },
    }


def danmaku_xml_fallback(xml_text):
    """Best-effort danmaku extraction when strict XML parsing fails."""
    results = []
    if not xml_text:
        return results
    for match in _DANMAKU_RE.finditer(xml_text):
        text = html.unescape(_TAG_RE.sub("", match.group(2))).strip()
        res = _danmaku_entry(match.group(1), text)
        if res:
            results.append(res)
    return results


def danmaku_xml_conv(domtree):
    results = []
    for d in domtree.getElementsByTagName("d"):
        res = danmaku_elem_conv(d)
        if res:
            results.append(res)
    return results


def danmaku_elem_conv(d):
    text = d.firstChild.data if d.firstChild and d.firstChild.data else None
    return _danmaku_entry(d.getAttribute("p"), text)


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    n = len(buf)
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


def _skip_field(buf: bytes, pos: int, wire_type: int) -> int:
    n = len(buf)
    if wire_type == 0:
        _, pos = _read_varint(buf, pos)
        return pos
    if wire_type == 1:
        if pos + 8 > n:
            raise ValueError("Truncated 64-bit field")
        return pos + 8
    if wire_type == 2:
        length, pos = _read_varint(buf, pos)
        if pos + length > n:
            raise ValueError("Truncated length-delimited field")
        return pos + length
    if wire_type == 5:
        if pos + 4 > n:
            raise ValueError("Truncated 32-bit field")
        return pos + 4
    raise ValueError(f"Unsupported wire type {wire_type}")


def _decode_danmaku_elem(buf: bytes) -> dict:
    pos = 0
    n = len(buf)
    progress = 0
    mode = 1
    fontsize = 25
    color = 0xFFFFFF
    content = ""
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 2 and wire_type == 0:
            progress, pos = _read_varint(buf, pos)
        elif field_num == 3 and wire_type == 0:
            mode, pos = _read_varint(buf, pos)
        elif field_num == 4 and wire_type == 0:
            fontsize, pos = _read_varint(buf, pos)
        elif field_num == 5 and wire_type == 0:
            color, pos = _read_varint(buf, pos)
        elif field_num == 7 and wire_type == 2:
            length, pos = _read_varint(buf, pos)
            if pos + length > n:
                raise ValueError("Truncated danmaku content")
            content = buf[pos : pos + length].decode("utf-8", errors="replace").strip()
            pos += length
        else:
            pos = _skip_field(buf, pos, wire_type)
    return _danmaku_entry(f"{progress / 1000.0},{mode},{fontsize},{color}", content)


def parse_danmaku_pb(data: bytes | None) -> list[dict]:
    if not data or not isinstance(data, (bytes, bytearray)):
        return []
    buf = bytes(data)
    results = []
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 1 and wire_type == 2:
            length, pos = _read_varint(buf, pos)
            if pos + length > n:
                raise ValueError("Truncated danmaku element")
            entry = _decode_danmaku_elem(buf[pos : pos + length])
            pos += length
            if entry:
                results.append(entry)
        else:
            pos = _skip_field(buf, pos, wire_type)
    return results
