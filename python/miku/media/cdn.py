# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stateless Bilibili CDN host classification and bilivideo mirror synthesis."""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import parse_qs, urlparse, urlunparse

MCDN_HOST_SUFFIXES: tuple[str, ...] = (
    ".mcdn.bilivideo.cn",
    ".mcdn.bilivideo.com",
    ".mountaintoys.cn",
    ".szbdyd.com",
)
MCDN_HOSTS: frozenset[str] = frozenset(h.lstrip(".") for h in MCDN_HOST_SUFFIXES)

DEAD_BILIVIDEO_CDN_HOSTS: frozenset[str] = frozenset(
    {
        "upos-sz-mirrorhwov.bilivideo.com",
        "upos-hz-mirroraliov.bilivideo.com",
    }
)


def is_mcdn_host(host: str | None) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return False
    return h in MCDN_HOSTS or h.endswith(MCDN_HOST_SUFFIXES)


def is_akamai_host(host: str | None) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return False
    return h == "akamaized.net" or h.endswith(".akamaized.net")


def is_dead_bilivideo_host(host: str | None) -> bool:
    h = (host or "").strip().lower()
    return bool(h and h in DEAD_BILIVIDEO_CDN_HOSTS)


def is_mcdn_url(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if is_mcdn_host(parsed.hostname):
        return True
    if "mcdn" in parse_qs(parsed.query).get("os", []):
        return True
    return "/v1/resource" in parsed.path


def is_akamai_cdn_url(url: str) -> bool:
    if not url or not isinstance(url, str) or is_mcdn_url(url):
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host.endswith(".akamaized.net")


def is_rewritable_bilivideo_host(host: str | None) -> bool:
    h = (host or "").strip().lower()
    if not h or is_dead_bilivideo_host(h) or is_akamai_host(h) or is_mcdn_host(h):
        return False
    return h.endswith((".bilivideo.com", ".bilivideo.cn"))


def synthesize_bilivideo_mirrors(url: str, mirror_hosts: Iterable[str]) -> list[str]:
    if not url or not isinstance(url, str):
        return []
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return []
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        return []
    if is_mcdn_url(url):
        return []
    host = (parsed.hostname or "").lower()
    if not is_rewritable_bilivideo_host(host):
        return []
    mirrors: list[str] = []
    for raw_cdn in mirror_hosts:
        cdn = (raw_cdn or "").strip().lower()
        if not cdn or cdn == host or not is_rewritable_bilivideo_host(cdn):
            continue
        netloc = f"{cdn}:{port}" if port else cdn
        mirrors.append(urlunparse(parsed._replace(netloc=netloc)))
    return mirrors
