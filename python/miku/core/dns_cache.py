# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tiny TTL cache for ``getaddrinfo`` used by the DASH SSRF guard.

``dash_proxy._is_safe_dash_url_async`` resolves target hostnames to reject private IPs.
Uncached lookups cost 50ms-1s (measured 86ms for ``upos-sz-mirrorcosov``,
18-30ms for the other mirrors) and run on the DASH critical path.

Entries are served for ``DNS_CACHE_TTL`` seconds (default 120s) and then
stale-while-revalidate for up to ``DNS_STALE_GRACE`` more: the stale answer
goes back immediately and a background lookup refreshes it, so the DNS cost
never lands inline on a fragment. Past the grace the lookup blocks again, so
a hostname that has been re-pointed is not served from memory indefinitely.
Concurrent lookups for the same hostname coalesce (singleflight).
``proxy.is_safe_proxy_url`` bypasses this cache so each approval checks a
fresh resolution. ``resolve_safe_public_ips`` returns validated public IPs
that callers pin onto outbound ``CdnConnection`` dials and direct ``httpx``
connections (via ``pinned_dns_context`` and ``PinnedAsyncNetworkBackend``);
proxied ``httpx`` traffic delegates target resolution to the configured proxy.
"""

import asyncio
import contextlib
import contextvars
import functools
import ipaddress
import re
import socket
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from miku.core.singleflight import SingleflightGroup

_UNSAFE_URL_CHAR_RE = re.compile(r"[\s\x00-\x1f\x7f]")

DNS_CACHE_TTL = 120.0
# How far past the TTL a stale answer may be served while it revalidates.
# Only allowlisted Bilibili CDN domains reach this cache, so staleness is a
# freshness question, not an SSRF one — but the window stays bounded.
DNS_STALE_GRACE = 300.0
DNS_CACHE_MAX_ENTRIES = 512
ALLOWED_HTTP_SCHEMES = frozenset({"http", "https"})
BILIBILI_AKAMAI_HOSTS = (
    "upos-hz-mirrorakam.akamaized.net",
    "upos-sz-mirrorakam.akamaized.net",
)
ALLOWED_PROXY_DOMAINS = (
    ".hdslb.com",
    ".biliimg.com",
    ".bilivideo.com",
    ".bilivideo.cn",
    ".bilibili.com",
    ".acgvideo.com",
    *BILIBILI_AKAMAI_HOSTS,
)
UNSET_PROXY = object()

_cache: dict[str, tuple[float, list]] = {}
_validated_ips: dict[str, tuple[list, tuple[str, ...] | None]] = {}
_dns_sf: SingleflightGroup[list] = SingleflightGroup()
_refreshing: dict[str, asyncio.Task] = {}
_pinned_host_ips: contextvars.ContextVar[dict[str, tuple[str, ...]] | None] = contextvars.ContextVar(
    "miku_pinned_host_ips",
    default=None,
)


def format_host_literal(host: str) -> str:
    """Bracket IPv6 literals for host:port formatting; leave IPv4 and hostnames unchanged."""
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


def get_pinned_ips(host: str | None) -> tuple[str, ...] | None:
    """Return validated pinned IPs for *host* in the active async context, if any."""
    if not host:
        return None
    mapping = _pinned_host_ips.get()
    if not mapping:
        return None
    return mapping.get(host.rstrip(".").lower())


@contextlib.contextmanager
def pinned_dns_context(host: str | None, ips: tuple[str, ...] | list[str] | None):
    """Pin *host* to validated public *ips* for outbound dials within this context."""
    if not host or not ips:
        yield
        return
    norm_host = host.rstrip(".").lower()
    prev = _pinned_host_ips.get()
    updated = dict(prev) if prev else {}
    updated[norm_host] = tuple(ips)
    token = _pinned_host_ips.set(updated)
    try:
        yield
    finally:
        _pinned_host_ips.reset(token)


def is_public_ip(ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True iff *ip* is a globally routable unicast address."""
    if isinstance(ip, str):
        try:
            ip_obj = ipaddress.ip_address(ip)
        except ValueError:
            return False
    elif isinstance(ip, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        ip_obj = ip
    else:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return bool(ip_obj.is_global and not ip_obj.is_multicast)


@functools.lru_cache(maxsize=64)
def _compile_domain_rules(
    allowed_domains: tuple[str, ...] | frozenset[str],
) -> tuple[frozenset[str], tuple[str, ...]]:
    exact: set[str] = set()
    suffixes: list[str] = []
    for domain in allowed_domains:
        is_suffix = domain.startswith(".")
        norm_domain = domain.lstrip(".").rstrip(".").lower()
        if not norm_domain:
            continue
        exact.add(norm_domain)
        if is_suffix:
            suffixes.append(f".{norm_domain}")
    return frozenset(exact), tuple(suffixes)


def is_allowed_url_host(
    url: str,
    allowed_domains: tuple[str, ...] | list[str] | frozenset[str],
    *,
    allowed_schemes: frozenset[str] = ALLOWED_HTTP_SCHEMES,
) -> str | None:
    """Validate URL scheme, credentials, control chars, and domain allowlist.

    Entries beginning with ``"."`` match the apex domain and its subdomains;
    entries without a leading dot require an exact hostname match.
    Returns the normalized lowercase hostname (trailing dot stripped) if allowed,
    or ``None`` if invalid/disallowed.
    """
    if not url or not isinstance(url, str):
        return None
    if _UNSAFE_URL_CHAR_RE.search(url) is not None:
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme.lower() not in allowed_schemes:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        return None
    rule_key = allowed_domains if isinstance(allowed_domains, (tuple, frozenset)) else tuple(allowed_domains)
    exact_hosts, suffix_tuple = _compile_domain_rules(rule_key)
    if host in exact_hosts or (suffix_tuple and host.endswith(suffix_tuple)):
        return host
    return None


async def resolve_host(hostname: str, *, force_refresh: bool = False):
    """Return ``getaddrinfo`` results for *hostname*.

    Fresh entries return immediately; expired-but-within-grace entries return
    stale and revalidate in the background; anything colder waits for a real
    lookup (coalesced with any other waiter for the same hostname). When
    *force_refresh* is true, cached entries are bypassed while still coalescing
    concurrent lookups via ``_dns_sf``.
    """
    if not force_refresh:
        now = time.monotonic()
        hit = _cache.get(hostname)
        if hit is not None:
            age = now - hit[0]
            if age < DNS_CACHE_TTL:
                _cache[hostname] = _cache.pop(hostname)
                return hit[1]
            if age < DNS_CACHE_TTL + DNS_STALE_GRACE:
                _cache[hostname] = _cache.pop(hostname)
                _schedule_refresh(hostname)
                return hit[1]

    return await _lookup(hostname, force_refresh=force_refresh)


def _schedule_refresh(hostname: str) -> None:
    """Start a background revalidation for *hostname* unless one is running."""
    task = _refreshing.get(hostname)
    if task is not None and not task.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return  # no loop (sync caller): the next await will block instead
    _refreshing[hostname] = loop.create_task(_refresh(hostname))


async def _refresh(hostname: str) -> None:
    try:
        await _lookup(hostname)
    except Exception:
        # Stale-but-served is the point: a failed revalidation leaves the
        # previous answer in place until the next attempt.
        pass
    finally:
        if _refreshing.get(hostname) is asyncio.current_task():
            _refreshing.pop(hostname, None)


async def _lookup(hostname: str, *, force_refresh: bool = False):
    """Resolve *hostname* now, coalescing concurrent callers behind one lookup."""

    def _fresh_hit() -> tuple[bool, list | None]:
        hit = _cache.get(hostname)
        if hit is not None and time.monotonic() - hit[0] < DNS_CACHE_TTL:
            return True, hit[1]
        return False, None

    def _store(infos: list) -> None:
        now = time.monotonic()
        _cache.pop(hostname, None)
        _cache[hostname] = (now, infos)
        _validated_ips.pop(hostname, None)
        if len(_cache) > DNS_CACHE_MAX_ENTRIES:
            max_age = DNS_CACHE_TTL + DNS_STALE_GRACE
            expired = [k for k, entry in _cache.items() if now - entry[0] >= max_age]
            for k in expired:
                _cache.pop(k, None)
                _validated_ips.pop(k, None)
            while len(_cache) > DNS_CACHE_MAX_ENTRIES:
                oldest = next(iter(_cache))
                _cache.pop(oldest, None)
                _validated_ips.pop(oldest, None)

    return await _dns_sf.do(
        hostname,
        lambda: asyncio.to_thread(socket.getaddrinfo, hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM),
        precheck=None if force_refresh else _fresh_hit,
        on_result=_store,
    )


def _extract_public_ips(addr_infos) -> tuple[str, ...] | None:
    if not addr_infos:
        return None
    ips: list[str] = []
    seen: set[str] = set()
    for info in addr_infos:
        sockaddr = info[4] if len(info) > 4 else None
        if not sockaddr:
            return None
        ip = sockaddr[0]
        if not is_public_ip(ip):
            return None
        if ip not in seen:
            seen.add(ip)
            ips.append(ip)
    return tuple(ips) if ips else None


async def resolve_safe_public_ips(
    url: str,
    allowed_domains: tuple[str, ...] | list[str] | frozenset[str],
    *,
    allowed_schemes: frozenset[str] = ALLOWED_HTTP_SCHEMES,
    use_dns_cache: bool = True,
    resolve_dns: bool = True,
) -> tuple[str, tuple[str, ...]] | None:
    """Validate *url* against *allowed_domains* and return ``(host, public_ips)`` or ``None``."""
    host = is_allowed_url_host(url, allowed_domains, allowed_schemes=allowed_schemes)
    if host is None:
        return None
    if host == "localhost" or host.endswith(".localhost"):
        return None
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None:
        if not is_public_ip(literal_ip):
            return None
        return host, (str(literal_ip),)
    if not resolve_dns:
        return host, ()
    try:
        if use_dns_cache:
            addr_infos = await resolve_host(host)
        else:
            addr_infos = await asyncio.to_thread(socket.getaddrinfo, host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except Exception:
        return None
    if not addr_infos:
        return None
    if use_dns_cache:
        cached_val = _validated_ips.get(host)
        if cached_val is not None and cached_val[0] is addr_infos:
            public_ips = cached_val[1]
        else:
            public_ips = _extract_public_ips(addr_infos)
            _validated_ips[host] = (addr_infos, public_ips)
    else:
        public_ips = _extract_public_ips(addr_infos)
    if not public_ips:
        return None
    return host, public_ips


async def resolve_safe_url_ips(
    url: str,
    allowed_domains: tuple[str, ...] | list[str] | frozenset[str],
    *,
    active_checker: Callable[[str], Awaitable[bool]],
    default_checker: Callable[[str], Awaitable[bool]],
    allowed_schemes: frozenset[str] = ALLOWED_HTTP_SCHEMES,
    use_dns_cache: bool = True,
    resolve_dns: bool = True,
) -> tuple[bool, str | None, tuple[str, ...] | None]:
    """Validate *url* and return ``(ok, host, ips)``, honoring monkeypatched checkers."""
    if active_checker is default_checker:
        resolved = await resolve_safe_public_ips(
            url,
            allowed_domains,
            allowed_schemes=allowed_schemes,
            use_dns_cache=use_dns_cache,
            resolve_dns=resolve_dns,
        )
        if resolved is None:
            return False, None, None
        return True, resolved[0], resolved[1] or None
    return bool(await active_checker(url)), None, None


async def is_safe_public_url(
    url: str,
    allowed_domains: tuple[str, ...] | list[str] | frozenset[str],
    *,
    allowed_schemes: frozenset[str] = ALLOWED_HTTP_SCHEMES,
    use_dns_cache: bool = True,
    resolve_dns: bool = True,
) -> bool:
    """Return True iff *url* matches *allowed_domains* and resolves only to public IPs."""
    return (
        await resolve_safe_public_ips(
            url,
            allowed_domains,
            allowed_schemes=allowed_schemes,
            use_dns_cache=use_dns_cache,
            resolve_dns=resolve_dns,
        )
        is not None
    )


def clear_cache() -> None:
    """Drop all cached entries and settle pending in-flight lookups (tests/shutdown)."""
    _cache.clear()
    _validated_ips.clear()
    for task in list(_refreshing.values()):
        task.cancel()
    _refreshing.clear()
    _dns_sf.clear()
