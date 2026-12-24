# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Low-level Bilibili HTTP client with Wbi signing, bili_ticket, auto-cookies
and response processing.

Minimal drop-in for ``bilibili_api.utils.network`` covering only the
subset this project uses.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import random
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit
from weakref import WeakKeyDictionary

from curl_cffi import CurlOpt
from curl_cffi.requests import AsyncSession
from curl_cffi.requests import exceptions as curl_exceptions

from miku.api.wbi import _WBI_FALLBACK_TTL, encode_wbi_query
from miku.api.wbi import enc_wbi as _enc_wbi
from miku.api.wbi import mixin_from_keys as _mixin_from_keys
from miku.core import dns_cache
from miku.core.coercion import coerce_int
from miku.core.fingerprints import (
    CDN_CHROME_UA,
    CURL_IMPERSONATE,
    CURL_UA,
    FIXED_CHROME_UA,
    get_web_api_headers,
)
from miku.core.fingerprints import (
    get_browser_headers as build_chrome_headers,
)
from miku.core.fingerprints import (
    get_cdn_headers as build_cdn_headers,
)
from miku.core.singleflight import Singleflight

from .credential import Credential
from .exceptions import NetworkException, ResponseCodeException

__all__ = [
    "Api",
    "close_bili_client",
    "get_bili_client",
    "normalize_proxy_url",
    "request_settings",
    "get_bili_ticket",
    "refresh_bili_ticket",
    "get_wbi_mixin_key",
    "recalculate_wbi",
    "rotate_anonymous_cookies",
    "request_raw",
    "request_wbi_raw",
    "HEADERS",
    "FIXED_CHROME_UA",
    "CURL_IMPERSONATE",
    "CURL_UA",
    "CDN_CHROME_UA",
    "build_chrome_headers",
    "build_cdn_headers",
]

# General Web API headers
HEADERS: dict[str, str] = get_web_api_headers()

_NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
_TICKET_URL = "https://api.bilibili.com/bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket"
_SPI_URL = "https://api.bilibili.com/x/frontend/finger/spi"

# Static fallback WBI keys embedded in the web bundles (space fresh-space
# index-*.js `encWbiKeys`, fetched Oct 2026). Used only when
# `/x/web-interface/nav` is unreachable so wbi-signed requests degrade
# gracefully instead of failing.
# Previous pair (player_core.*.js `w()`/`C()`, verified Sep 29 2026 against
# core.ba67b466.js) kept for reference / instant revert:
#   _FALLBACK_WBI_IMG_KEY = "5a6f002d0bb14fc9848fc64157648ad4"
#   _FALLBACK_WBI_SUB_KEY = "0503a77b29d7409d9548fb44fe9daa1a"
_FALLBACK_WBI_IMG_KEY = "4a1d4479a1ea4146bc7552eea71c28e9"
_FALLBACK_WBI_SUB_KEY = "fa5812e23a204d10b332dc24d992432d"

# `x-bili-device-req-json` header the web player attaches to every unified
# request (player_core.*.js `r0` middleware). `mobi_app` is UA-parsed client-side;
# plain web browsers send "web".
_DEVICE_REQ_JSON = '{"platform":"web","device":"pc","mobi_app":"web"}'

# Cookies that must never be sent to Bilibili web APIs (sending bili_ticket
# triggers the anti-bot v_voucher precheck). CDN paths emit x-bili-ticket
# as an HTTP header via TicketManager.
_BLOCKED_WEB_COOKIES = frozenset({"bili_ticket", "bili_ticket_expires"})


def _has_usable_cookies(cookies: dict[str, str] | None) -> bool:
    """True when *cookies* holds at least one non-empty, non-blocked cookie."""
    if not cookies:
        return False
    return any(v for k, v in cookies.items() if v and k not in _BLOCKED_WEB_COOKIES)


_COOKIE_ORDER = (
    "buvid3",
    "b_nut",
    "_uuid",
    "home_feed_column",
    "buvid4",
    "browser_resolution",
    "buvid_fp",
    "LIVE_BUVID",
    "SESSDATA",
    "bili_jct",
    "DedeUserID",
    "DedeUserID__ckMd5",
    "theme-tip-show",
    "CURRENT_FNVAL",
    "sid",
    "rpdid",
    "PVID",
    "CURRENT_QUALITY",
    "bili_ticket",
    "bili_ticket_expires",
    "ogv_device_support_dolby",
    "ogv_device_support_hdr",
    "b_lsid",
)
_COOKIE_ORDER_INDEX = {name: idx for idx, name in enumerate(_COOKIE_ORDER)}


def _build_cookie_header(
    *cookie_sources: dict[str, Any] | None,
    existing: str | None = None,
) -> str:
    """Build a Cookie header ordered like Chrome HTTP/2 requests, filtering blocked cookies."""
    merged: dict[str, str] = {}
    if existing:
        for segment in existing.split(";"):
            segment = segment.strip()
            if not segment or "=" not in segment:
                continue
            name, _, val = segment.partition("=")
            name = name.strip()
            if name in _BLOCKED_WEB_COOKIES or not name:
                continue
            merged[name] = val

    for source in cookie_sources:
        if not source:
            continue
        for k, v in source.items():
            if not k or not v or k in _BLOCKED_WEB_COOKIES:
                continue
            merged[k] = str(v)

    ordered_keys = [k for k in _COOKIE_ORDER if k in merged] + [k for k in merged if k not in _COOKIE_ORDER_INDEX]
    return "; ".join(f"{k}={merged[k]}" for k in ordered_keys)


# Wbi mixin key cache
__wbi_mixin_key = ""
__wbi_mixin_key_expires = 0.0
__wbi_mixin_key_is_fallback = False
__wbi_risk_refresh_after = 0.0
_WBI_KEY_TTL = 43200.0  # 12 hours
_WBI_RISK_INVALIDATE_COOLDOWN = 60.0
# bili_ticket cache
__bili_ticket = ""
__bili_ticket_expires = 0

# Global request settings (proxy & anonymous cookie TTLs). Note: single leading
# underscore to avoid Python's private name mangling inside RequestSettings methods.
_proxy = ""
_DEFAULT_ANONYMOUS_COOKIE_TTL = 3600
_MIN_ANONYMOUS_COOKIE_TTL = 60
_DEFAULT_ANONYMOUS_SESSION_TTL = 900
_MIN_ANONYMOUS_SESSION_TTL = 30
_SPI_RETRY_TTL = 60
_anonymous_cookie_ttl: int = _DEFAULT_ANONYMOUS_COOKIE_TTL
_anonymous_session_ttl: int = _DEFAULT_ANONYMOUS_SESSION_TTL


def normalize_proxy_url(proxy_url: str | None) -> str | None:
    """Upgrade plain socks5:// and socks4:// proxy URLs to remote-DNS schemes by default."""
    if not proxy_url:
        return None
    raw = proxy_url.strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme == "socks5":
        return urlunsplit(("socks5h", parsed.netloc, parsed.path, parsed.query, parsed.fragment))
    if scheme == "socks4":
        return urlunsplit(("socks4a", parsed.netloc, parsed.path, parsed.query, parsed.fragment))
    return raw


class RequestSettings:
    """Global mutable request settings (proxy routing and anonymous cookie TTLs)."""

    def set_proxy(self, proxy: str):
        global _proxy
        _proxy = normalize_proxy_url(proxy) or ""

    def get_proxy(self) -> str:
        return _proxy

    def set_anonymous_cookie_ttl(self, seconds: Any) -> int:
        global _anonymous_cookie_ttl
        val = coerce_int(seconds, _DEFAULT_ANONYMOUS_COOKIE_TTL)
        _anonymous_cookie_ttl = max(_MIN_ANONYMOUS_COOKIE_TTL, val)
        return _anonymous_cookie_ttl

    def get_anonymous_cookie_ttl(self) -> int:
        return _anonymous_cookie_ttl

    def set_anonymous_session_ttl(self, seconds: Any) -> int:
        global _anonymous_session_ttl
        val = coerce_int(seconds, _DEFAULT_ANONYMOUS_SESSION_TTL)
        _anonymous_session_ttl = max(_MIN_ANONYMOUS_SESSION_TTL, val)
        return _anonymous_session_ttl

    def get_anonymous_session_ttl(self) -> int:
        return _anonymous_session_ttl

    def set(self, key, value):
        if key == "proxy":
            self.set_proxy(value)
        elif key == "anonymous_cookie_ttl_seconds":
            self.set_anonymous_cookie_ttl(value)
        elif key == "anonymous_session_ttl_seconds":
            self.set_anonymous_session_ttl(value)

    def get(self, key, default=None):
        if key == "proxy":
            return self.get_proxy()
        if key == "anonymous_cookie_ttl_seconds":
            return self.get_anonymous_cookie_ttl()
        if key == "anonymous_session_ttl_seconds":
            return self.get_anonymous_session_ttl()
        return default


request_settings = RequestSettings()


@dataclass
class _LoopClientEntry:
    client: AsyncSession
    proxy: str | None


@dataclass
class _FallbackClientEntry:
    client: AsyncSession
    resolve_entry: str
    expires_at: float


# Per-event-loop registries. ALL Bilibili web-API traffic on a loop shares one
# Chrome-impersonating AsyncSession bound to that loop; keeping clients
# loop-scoped prevents closed/foreign loop errors in tests and sync() worker
# threads while preserving keepalive pooling.
_registry_lock = threading.Lock()
_loop_clients: WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopClientEntry] = WeakKeyDictionary()
_loop_fallback_clients: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[str, int], _FallbackClientEntry]] = (
    WeakKeyDictionary()
)
_loop_client_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()
_loop_wbi_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()
_loop_anon_sf: WeakKeyDictionary[asyncio.AbstractEventLoop, Singleflight] = WeakKeyDictionary()


def _prune_closed_loops_locked() -> None:
    """Drop entries for closed event loops (caller must hold _registry_lock)."""
    for reg in (_loop_clients, _loop_fallback_clients, _loop_client_locks, _loop_wbi_locks, _loop_anon_sf):
        for lp in list(reg.keys()):
            if lp.is_closed():
                reg.pop(lp, None)


def _get_loop_lock(
    registry: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock],
    loop: asyncio.AbstractEventLoop | None = None,
) -> asyncio.Lock:
    target = asyncio.get_running_loop() if loop is None else loop
    with _registry_lock:
        _prune_closed_loops_locked()
        lock = registry.get(target)
        if lock is None:
            lock = asyncio.Lock()
            registry[target] = lock
        return lock


def _get_anon_sf(loop: asyncio.AbstractEventLoop | None = None) -> Singleflight:
    target = asyncio.get_running_loop() if loop is None else loop
    with _registry_lock:
        _prune_closed_loops_locked()
        sf = _loop_anon_sf.get(target)
        if sf is None:
            sf = Singleflight()
            _loop_anon_sf[target] = sf
        return sf


def _is_client_closed(client: AsyncSession) -> bool:
    return bool(getattr(client, "_closed", False))


def _build_bili_session(
    proxy: str | None,
    loop: asyncio.AbstractEventLoop | None = None,
    *,
    curl_options: dict[CurlOpt, Any] | None = None,
    max_clients: int = 50,
) -> AsyncSession:
    return AsyncSession(
        impersonate=CURL_IMPERSONATE,
        default_headers=False,
        proxy=normalize_proxy_url(proxy),
        trust_env=False,
        timeout=(15.0, 30.0),
        allow_redirects=False,
        discard_cookies=True,
        max_clients=max_clients,
        curl_options=curl_options,
        loop=loop,
    )


def _parse_resolve_target(url: str) -> tuple[str, int] | None:
    """Return ``(hostname, port)`` for direct HTTP(S) URLs, or ``None`` if not resolvable."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return None
    if port is None:
        if scheme == "https":
            port = 443
        elif scheme == "http":
            port = 80
        else:
            return None
    return host, port


def _format_curl_resolve_entry(host: str, port: int, addr_infos: list[Any]) -> str | None:
    """Build a libcurl ``CURLOPT_RESOLVE`` ``host:port:addr[,addr]`` entry from ``getaddrinfo`` results."""
    ips: list[str] = []
    seen: set[str] = set()
    for info in addr_infos or ():
        sockaddr = info[4] if len(info) > 4 else None
        if not sockaddr or not isinstance(sockaddr[0], str):
            continue
        raw_ip = sockaddr[0].split("%", 1)[0].strip()
        if not raw_ip:
            continue
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        norm_ip = str(ip_obj)
        if norm_ip in seen:
            continue
        seen.add(norm_ip)
        ips.append(dns_cache.format_host_literal(norm_ip))
    if not ips:
        return None
    return f"{host}:{port}:{','.join(ips)}"


def _get_live_fallback_entry(
    loop: asyncio.AbstractEventLoop,
    target: tuple[str, int],
) -> _FallbackClientEntry | None:
    now = time.monotonic()
    with _registry_lock:
        _prune_closed_loops_locked()
        per_loop = _loop_fallback_clients.get(loop)
        if not per_loop:
            return None
        entry = per_loop.get(target)
        if entry is None or _is_client_closed(entry.client) or now >= entry.expires_at:
            return None
        return entry


async def _evict_fallback_client(
    loop: asyncio.AbstractEventLoop,
    target: tuple[str, int],
    expected: _FallbackClientEntry,
) -> None:
    lock = _get_loop_lock(_loop_client_locks, loop)
    old_client: AsyncSession | None = None
    async with lock:
        with _registry_lock:
            per_loop = _loop_fallback_clients.get(loop)
            if per_loop is not None and per_loop.get(target) is expected:
                per_loop.pop(target, None)
                if not _is_client_closed(expected.client):
                    old_client = expected.client
    if old_client is not None:
        try:
            await old_client.close()
        except Exception:
            pass


async def _get_or_create_fallback_client(
    loop: asyncio.AbstractEventLoop,
    target: tuple[str, int],
    resolve_entry: str,
) -> _FallbackClientEntry:
    lock = _get_loop_lock(_loop_client_locks, loop)
    old_client: AsyncSession | None = None
    async with lock:
        now = time.monotonic()
        expires_at = now + dns_cache.DNS_CACHE_TTL
        with _registry_lock:
            _prune_closed_loops_locked()
            per_loop = _loop_fallback_clients.get(loop)
            if per_loop is None:
                per_loop = {}
                _loop_fallback_clients[loop] = per_loop
            existing = per_loop.get(target)
            if (
                existing is not None
                and not _is_client_closed(existing.client)
                and existing.resolve_entry == resolve_entry
            ):
                existing.expires_at = expires_at
                return existing
            if existing is not None and not _is_client_closed(existing.client):
                old_client = existing.client
            new_client = _build_bili_session(
                None,
                loop=loop,
                curl_options={CurlOpt.RESOLVE: [resolve_entry]},
                max_clients=50,
            )
            new_entry = _FallbackClientEntry(
                client=new_client,
                resolve_entry=resolve_entry,
                expires_at=expires_at,
            )
            per_loop[target] = new_entry
    if old_client is not None:
        try:
            await old_client.close()
        except Exception:
            pass
    return new_entry


_CURL_ERR_OPERATION_TIMEDOUT = 28


def _is_curl_dns_timeout(exc: BaseException) -> bool:
    if not isinstance(exc, curl_exceptions.Timeout):
        return False
    code = getattr(exc, "code", None)
    if code not in (None, 0, _CURL_ERR_OPERATION_TIMEDOUT):
        return False
    msg = str(exc).lower()
    return "resolving timed out" in msg or "name lookup timed out" in msg or ("resolv" in msg and "timed out" in msg)


async def _resolve_fallback_entry_for_target(
    loop: asyncio.AbstractEventLoop,
    target: tuple[str, int],
    *,
    force_refresh: bool = False,
) -> _FallbackClientEntry | None:
    host, port = target
    try:
        if force_refresh:
            try:
                addr_infos = await dns_cache.resolve_host(host, force_refresh=True)
            except TypeError:
                addr_infos = await dns_cache.resolve_host(host)
        else:
            addr_infos = await dns_cache.resolve_host(host)
    except Exception:
        addr_infos = None
    resolve_entry = _format_curl_resolve_entry(host, port, addr_infos)
    if resolve_entry is None:
        return None
    return await _get_or_create_fallback_client(loop, target, resolve_entry)


_SAFE_DNS_FALLBACK_REPLAY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def _request_with_dns_fallback(
    client: AsyncSession,
    method: str,
    url: str,
    **kwargs: Any,
):
    """Execute a ``curl_cffi`` request, falling back to system DNS + ``CURLOPT_RESOLVE`` on direct DNS errors."""
    loop = asyncio.get_running_loop()
    proxy = request_settings.get_proxy()
    target = None if proxy else _parse_resolve_target(url)
    normalized_method = method.strip().upper() if isinstance(method, str) else ""
    if target is not None:
        cached_entry = _get_live_fallback_entry(loop, target)
        if cached_entry is not None:
            try:
                return await cached_entry.client.request(method=method, url=url, **kwargs)
            except curl_exceptions.RequestException:
                await _evict_fallback_client(loop, target, cached_entry)
                if normalized_method not in _SAFE_DNS_FALLBACK_REPLAY_METHODS:
                    raise
                refreshed_entry = await _resolve_fallback_entry_for_target(loop, target, force_refresh=True)
                if refreshed_entry is None:
                    raise
                try:
                    return await refreshed_entry.client.request(method=method, url=url, **kwargs)
                except curl_exceptions.RequestException:
                    await _evict_fallback_client(loop, target, refreshed_entry)
                    raise

    try:
        return await client.request(method=method, url=url, **kwargs)
    except (curl_exceptions.DNSError, curl_exceptions.Timeout) as exc:
        if isinstance(exc, curl_exceptions.Timeout) and not _is_curl_dns_timeout(exc):
            raise
        if request_settings.get_proxy():
            raise
        if target is None:
            target = _parse_resolve_target(url)
        if target is None:
            raise
        fb_entry = await _resolve_fallback_entry_for_target(loop, target)
        if fb_entry is None:
            raise
        try:
            return await fb_entry.client.request(method=method, url=url, **kwargs)
        except curl_exceptions.RequestException:
            await _evict_fallback_client(loop, target, fb_entry)
            raise


async def get_bili_client() -> AsyncSession:
    """Return the per-event-loop async session (recreated when proxy changes)."""
    loop = asyncio.get_running_loop()
    proxy = request_settings.get_proxy() or None
    with _registry_lock:
        _prune_closed_loops_locked()
        entry = _loop_clients.get(loop)
    if entry is None or _is_client_closed(entry.client) or entry.proxy != proxy:
        lock = _get_loop_lock(_loop_client_locks, loop)
        async with lock:
            proxy = request_settings.get_proxy() or None
            with _registry_lock:
                _prune_closed_loops_locked()
                entry = _loop_clients.get(loop)
            if entry is None or _is_client_closed(entry.client) or entry.proxy != proxy:
                old_client = entry.client if entry is not None and not _is_client_closed(entry.client) else None
                client = _build_bili_session(proxy, loop=loop)
                with _registry_lock:
                    _loop_clients[loop] = _LoopClientEntry(client=client, proxy=proxy)
                if old_client is not None:
                    await old_client.close()
                return client
    return entry.client


async def close_bili_client(loop: asyncio.AbstractEventLoop | None = None) -> None:
    """Close and unregister the client for the current running event loop."""
    running_loop = asyncio.get_running_loop()
    target_loop = running_loop if loop is None else loop
    entry: _LoopClientEntry | None = None
    fallback_entries: dict[tuple[str, int], _FallbackClientEntry] | None = None
    with _registry_lock:
        _prune_closed_loops_locked()
        if target_loop is running_loop and not target_loop.is_closed():
            entry = _loop_clients.pop(target_loop, None)
            fallback_entries = _loop_fallback_clients.pop(target_loop, None)
            _loop_client_locks.pop(target_loop, None)
            _loop_wbi_locks.pop(target_loop, None)
            _loop_anon_sf.pop(target_loop, None)
    if entry is not None and not _is_client_closed(entry.client):
        await entry.client.close()
    if fallback_entries:
        for fb_entry in fallback_entries.values():
            if not _is_client_closed(fb_entry.client):
                await fb_entry.client.close()


# ---------------------------------------------------------------------------
# Wbi signing
# ---------------------------------------------------------------------------


async def _get_mixin_key(credential: Credential = None) -> str:
    credential = credential or Credential()
    client = await get_bili_client()
    headers = dict(HEADERS)
    cookies = credential.get_cookies()
    if not _has_usable_cookies(cookies):
        try:
            anon = await _get_anonymous_cookies()
            cookies = dict(anon)
        except Exception:
            pass
    cookie_str = _build_cookie_header(cookies)
    if cookie_str:
        headers["Cookie"] = cookie_str
    resp = await _request_with_dns_fallback(
        client,
        "GET",
        _NAV_URL,
        headers=headers,
    )
    if resp.status_code != 200:
        raise NetworkException(resp.status_code, resp.text)
    data = resp.json().get("data") or {}
    wbi_img = data.get("wbi_img") or {}

    def split(key):
        url = (wbi_img.get(key) or "").split("/")[-1].split(".")[0]
        return url

    return _mixin_from_keys(split("img_url"), split("sub_url"))


async def get_wbi_mixin_key(credential: Credential = None) -> str:
    global __wbi_mixin_key, __wbi_mixin_key_expires, __wbi_mixin_key_is_fallback
    now = time.time()
    if __wbi_mixin_key == "" or now >= __wbi_mixin_key_expires:
        wbi_lock = _get_loop_lock(_loop_wbi_locks)
        async with wbi_lock:
            now = time.time()
            if __wbi_mixin_key == "" or now >= __wbi_mixin_key_expires:
                fallback = False
                try:
                    key = await _get_mixin_key(credential)
                except Exception as exc:
                    key = ""
                    print(f"[WBI] nav failed ({exc}); using static player fallback keys")
                if len(key) != 32:
                    key = _mixin_from_keys(_FALLBACK_WBI_IMG_KEY, _FALLBACK_WBI_SUB_KEY)
                    fallback = True
                __wbi_mixin_key = key
                __wbi_mixin_key_expires = time.time() + (_WBI_FALLBACK_TTL if fallback else _WBI_KEY_TTL)
                __wbi_mixin_key_is_fallback = fallback
    return __wbi_mixin_key


def recalculate_wbi():
    global __wbi_mixin_key, __wbi_mixin_key_expires, __wbi_mixin_key_is_fallback, __wbi_risk_refresh_after
    __wbi_mixin_key = ""
    __wbi_mixin_key_expires = 0.0
    __wbi_mixin_key_is_fallback = False
    __wbi_risk_refresh_after = 0.0


async def refresh_wbi_on_risk(failed_mixin: str, credential: Credential | None = None) -> str | None:
    """Invalidate cached WBI mixin on ``-352`` (bypassing cooldown for static fallback) and return a new mixin if changed."""
    global __wbi_mixin_key, __wbi_mixin_key_expires, __wbi_mixin_key_is_fallback, __wbi_risk_refresh_after
    wbi_lock = _get_loop_lock(_loop_wbi_locks)
    async with wbi_lock:
        now_wall = time.time()
        if __wbi_mixin_key and __wbi_mixin_key != failed_mixin and now_wall < __wbi_mixin_key_expires:
            return __wbi_mixin_key
        if __wbi_mixin_key == failed_mixin:
            if not __wbi_mixin_key_is_fallback:
                now_mono = time.monotonic()
                if now_mono < __wbi_risk_refresh_after:
                    return None
                __wbi_risk_refresh_after = now_mono + _WBI_RISK_INVALIDATE_COOLDOWN
            __wbi_mixin_key = ""
            __wbi_mixin_key_expires = 0.0
            __wbi_mixin_key_is_fallback = False
    refreshed_mixin = await get_wbi_mixin_key(credential)
    if not refreshed_mixin or refreshed_mixin == failed_mixin:
        return None
    return refreshed_mixin


# ---------------------------------------------------------------------------
# bili_ticket
# ---------------------------------------------------------------------------


_DEFAULT_BILI_TICKET_TTL = 259200


def _hmac_sha256(key: str, message: str) -> str:
    return hmac.new(key.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


async def _post_web_ticket(client: Any, ts: int, headers: dict[str, str]):
    params = {
        "key_id": "ec02",
        "hexsign": _hmac_sha256("XgwSnGZ1p", f"ts{ts}"),
        "context[ts]": str(ts),
        "csrf": "",
    }
    return await _request_with_dns_fallback(
        client,
        "POST",
        _TICKET_URL,
        params=params,
        headers=headers,
    )


async def _get_bili_ticket(credential: Credential = None) -> tuple[str, int]:
    credential = credential or Credential()
    client = await get_bili_client()
    ts = int(time.time())
    headers = dict(HEADERS)
    cookie_str = _build_cookie_header(credential.get_cookies())
    if cookie_str:
        headers["Cookie"] = cookie_str
    resp = await _post_web_ticket(client, ts, headers)
    if resp.status_code != 200:
        raise NetworkException(resp.status_code, resp.text)
    try:
        payload = resp.json()
    except Exception as exc:
        raise NetworkException(resp.status_code, "JSON parsing failed") from exc
    if not isinstance(payload, dict):
        raise ResponseCodeException(-1, "API response is not a JSON object", payload)
    code = payload.get("code")
    if isinstance(code, bool) or not isinstance(code, int):
        raise ResponseCodeException(-1, "API response missing code field", payload)
    if code != 0:
        msg = payload.get("msg") or payload.get("message") or "API returned no error message"
        raise ResponseCodeException(code, msg, payload)
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ResponseCodeException(-1, "API response missing data object", payload)
    ticket = data.get("ticket")
    if not isinstance(ticket, str) or not ticket:
        raise ResponseCodeException(-1, "API response missing ticket", payload)
    ttl = coerce_int(data.get("ttl"), _DEFAULT_BILI_TICKET_TTL, min_value=1)
    return ticket, ts + ttl


async def get_bili_ticket(credential: Credential = None) -> tuple[str, int]:
    """Return (ticket, expiry_ts). Clears and regenerates when expired."""
    global __bili_ticket, __bili_ticket_expires
    if __bili_ticket == "" or time.time() > int(__bili_ticket_expires):
        __bili_ticket, __bili_ticket_expires = await _get_bili_ticket(credential)
    return __bili_ticket, __bili_ticket_expires


def refresh_bili_ticket():
    """Clear the cached bili_ticket so the next request regenerates it."""
    global __bili_ticket, __bili_ticket_expires
    __bili_ticket = ""
    __bili_ticket_expires = 0


# ---------------------------------------------------------------------------
# Anonymous cookie set (buvid3, buvid4, b_nut, b_lsid, _uuid, buvid_fp)
# ---------------------------------------------------------------------------

_anonymous_cookies: dict[str, str] = {}
_anonymous_cookies_expires: float = 0.0
_anonymous_session_expires: float = 0.0
_ANONYMOUS_COOKIE_TTL = _DEFAULT_ANONYMOUS_COOKIE_TTL
_ANON_ROTATE_COOLDOWN: float = 30.0
_anonymous_cookies_last_rotated: float = 0.0


def _generate_ephemeral_session_tokens() -> dict[str, str]:
    """Generate short-lived ephemeral session tokens (sid, b_lsid) locally without /spi."""
    return {
        "sid": "".join(random.choice("0123456789abcdefghijklmnopqrstuvwxyz") for _ in range(8)),
        "b_lsid": _generate_b_lsid(),
    }


def _generate_uuid() -> str:
    """Generate a fake UUID in Bilibili's format (XXXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX00000infoc)."""
    hex_chars = "0123456789ABCDEF"
    parts: list[str] = []
    for i in range(32):
        if i in (9, 13, 17, 21):
            parts.append("-")
        parts.append(random.choice(hex_chars))
    t = int(time.time() * 1000) % 100000
    return "".join(parts) + f"{t:05d}infoc"


def _generate_b_lsid() -> str:
    """Generate a random b_lsid cookie value."""
    hex_chars = "0123456789ABCDEF"
    rand_part = "".join(random.choice(hex_chars) for _ in range(32))
    ts_part = f"{int(time.time() * 1000):X}"
    return f"{rand_part}_{ts_part}"


async def _fetch_anonymous_cookies(now: float) -> tuple[dict[str, str], float]:
    """Build the anonymous cookie set. Runs outside the lock; never raises.

    Returns ``(cookies, expires_ts)``. Reuses the pooled client instead of
    spawning a fresh one per call.
    """
    cookies: dict[str, str] = {}
    client = await get_bili_client()

    # Step 1: Fetch buvid3/buvid4 from /x/frontend/finger/spi
    spi_ok = False
    try:
        resp = await _request_with_dns_fallback(client, "GET", _SPI_URL, headers=HEADERS)
        spi = resp.json().get("data") or {}
        cookies["buvid3"] = spi.get("b_3", "")
        cookies["buvid4"] = spi.get("b_4", "")
        spi_ok = bool(cookies["buvid3"] and cookies["buvid4"])
    except Exception:
        cookies["buvid3"] = ""
        cookies["buvid4"] = ""

    # Ensure buvid3/buvid4 are never empty strings even if /spi fails or blocks
    if not cookies.get("buvid3"):
        cookies["buvid3"] = _generate_uuid()
    if not cookies.get("buvid4"):
        cookies["buvid4"] = f"{_generate_uuid()}-infoc"

    # Step 2: Generate local cookies matching browser anonymous session defaults
    cookies["b_nut"] = str(int(now))
    cookies["_uuid"] = _generate_uuid()
    cookies["home_feed_column"] = "5"
    cookies["buvid_fp"] = "".join(random.choice("0123456789abcdef") for _ in range(32))
    cookies["LIVE_BUVID"] = f"AUTO{int(now)}{''.join(random.choice('0123456789') for _ in range(9))}"
    cookies["CURRENT_FNVAL"] = "4048"
    cookies["PVID"] = "1"
    cookies["ogv_device_support_dolby"] = "0"
    cookies["ogv_device_support_hdr"] = "0"
    cookies.update(_generate_ephemeral_session_tokens())

    # NOTE: we intentionally do NOT call GenWebTicket or send bili_ticket as a
    # cookie to Bilibili's web API. Sending it triggers Bilibili's anti-bot
    # "v_voucher" precheck, which returns empty results for wbi endpoints like
    # search. The x-bili-ticket HEADER (for CDN / DASH proxy) is managed
    # separately by shared.TicketManager via get_bili_ticket().
    device_ttl = request_settings.get_anonymous_cookie_ttl()
    expires = now + device_ttl if spi_ok else now + _SPI_RETRY_TTL
    return cookies, expires


async def rotate_anonymous_cookies() -> dict[str, str] | None:
    """Force-refresh anonymous cookies at most once per cooldown window.

    Coalesces concurrent rotations through ``_get_anon_sf()`` and returns
    the refreshed cookie dict, or ``None`` when throttled by cooldown.
    """
    now_mono = time.monotonic()
    if _anonymous_cookies_last_rotated and (now_mono - _anonymous_cookies_last_rotated) < _ANON_ROTATE_COOLDOWN:
        return None

    async def _rotate() -> dict[str, str] | None:
        global _anonymous_cookies, _anonymous_cookies_expires, _anonymous_session_expires
        global _anonymous_cookies_last_rotated
        rot_mono = time.monotonic()
        if _anonymous_cookies_last_rotated and (rot_mono - _anonymous_cookies_last_rotated) < _ANON_ROTATE_COOLDOWN:
            return None
        _anonymous_cookies = {}
        _anonymous_cookies_expires = 0.0
        _anonymous_session_expires = 0.0
        fetch_now = time.time()
        cookies, expires = await _fetch_anonymous_cookies(fetch_now)
        _anonymous_cookies = cookies
        _anonymous_cookies_expires = expires
        _anonymous_session_expires = fetch_now + request_settings.get_anonymous_session_ttl()
        _anonymous_cookies_last_rotated = time.monotonic()
        return cookies

    return await _get_anon_sf().execute("anon_cookies", _rotate)


async def _get_anonymous_cookies() -> dict[str, str]:
    """Get or generate the anonymous cookie set required by Bilibili web APIs.

    Splits cookies into device tokens (buvid3, buvid4, b_nut, _uuid, buvid_fp,
    LIVE_BUVID) cached for ``anonymous_cookie_ttl_seconds`` (or 60s on ``/spi``
    failure) and ephemeral session tokens (b_lsid, sid) rotated locally every
    ``anonymous_session_ttl_seconds`` without calling ``/spi``.
    Never includes ``bili_ticket`` (which triggers web anti-bot prechecks).
    """
    global _anonymous_cookies, _anonymous_session_expires
    now = time.time()
    if _anonymous_cookies and _anonymous_cookies_expires > now:
        if (
            _anonymous_session_expires <= now
            or not _anonymous_cookies.get("b_lsid")
            or not _anonymous_cookies.get("sid")
        ):
            refreshed = dict(_anonymous_cookies)
            refreshed.update(_generate_ephemeral_session_tokens())
            _anonymous_cookies = refreshed
            _anonymous_session_expires = now + request_settings.get_anonymous_session_ttl()
        return _anonymous_cookies

    async def _fetch() -> dict[str, str]:
        global _anonymous_cookies, _anonymous_cookies_expires, _anonymous_session_expires
        fetch_now = time.time()
        if _anonymous_cookies and _anonymous_cookies_expires > fetch_now:
            if (
                _anonymous_session_expires <= fetch_now
                or not _anonymous_cookies.get("b_lsid")
                or not _anonymous_cookies.get("sid")
            ):
                refreshed = dict(_anonymous_cookies)
                refreshed.update(_generate_ephemeral_session_tokens())
                _anonymous_cookies = refreshed
                _anonymous_session_expires = fetch_now + request_settings.get_anonymous_session_ttl()
            return _anonymous_cookies
        cookies, expires = await _fetch_anonymous_cookies(fetch_now)
        _anonymous_cookies = cookies
        _anonymous_cookies_expires = expires
        _anonymous_session_expires = fetch_now + request_settings.get_anonymous_session_ttl()
        return cookies

    return await _get_anon_sf().execute("anon_cookies", _fetch)


# ---------------------------------------------------------------------------
# Api class
# ---------------------------------------------------------------------------


_TRANSIENT_TRANSPORT_ERRORS = (curl_exceptions.Timeout, curl_exceptions.ConnectionError)
_DEFAULT_GET_RETRIES = 1
_TRANSIENT_RETRY_BACKOFF = 0.15


def _coerce_request_mapping(mapping: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not mapping:
        return out
    for k, v in mapping.items():
        if v is None:
            continue
        out[k] = int(v) if isinstance(v, bool) else v
    return out


async def _sign_wbi_url(
    parsed_url,
    params: dict[str, Any],
    credential: Credential | None = None,
) -> tuple[str, str]:
    request_params: dict[str, Any] = dict(parse_qsl(parsed_url.query, keep_blank_values=True))
    request_params.update(params)
    mixin = await get_wbi_mixin_key(credential)
    signed = _enc_wbi(request_params, mixin)
    request_url = urlunsplit(parsed_url._replace(query=encode_wbi_query(signed)))
    return request_url, mixin


def _invalidate_wbi_if_unchanged(mixin: str) -> bool:
    if __wbi_mixin_key == mixin:
        recalculate_wbi()
        return True
    return False


async def _send_with_transient_retries(
    client: AsyncSession,
    method: str,
    url: str,
    *,
    request_kwargs: dict[str, Any],
    retries_left: int,
) -> tuple[Any, int]:
    while True:
        try:
            resp = await _request_with_dns_fallback(client, method, url, **request_kwargs)
            return resp, retries_left
        except _TRANSIENT_TRANSPORT_ERRORS:
            if retries_left <= 0:
                raise
            retries_left -= 1
            await asyncio.sleep(_TRANSIENT_RETRY_BACKOFF)


async def request_raw(
    method: str,
    url: str,
    *,
    client: AsyncSession | None = None,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float | tuple[float, float] | None = None,
    retries: int = _DEFAULT_GET_RETRIES,
    quote: bool | None = None,
):
    """Execute a raw HTTP request via ``_request_with_dns_fallback`` with GET-only transient retries."""
    method_upper = method.upper()
    session = client if client is not None else await get_bili_client()
    transport_retries_left = max(0, int(retries)) if method_upper == "GET" else 0
    request_kwargs: dict[str, Any] = {
        "params": params,
        "data": data,
        "headers": headers,
        "allow_redirects": False,
    }
    if timeout is not None:
        request_kwargs["timeout"] = timeout
    if quote is not None:
        request_kwargs["quote"] = quote

    resp, _ = await _send_with_transient_retries(
        session,
        method_upper,
        url,
        request_kwargs=request_kwargs,
        retries_left=transport_retries_left,
    )
    return resp


async def request_wbi_raw(
    url: str,
    params: dict[str, Any] | None = None,
    *,
    credential: Credential | None = None,
    headers: dict[str, str] | None = None,
    client: AsyncSession | None = None,
    timeout: float | tuple[float, float] | None = None,
    retries: int = _DEFAULT_GET_RETRIES,
):
    """Execute a WBI-signed raw GET request with up to 3 attempts on JSON ``code == -403``."""
    parsed_url = urlsplit(url)
    session = client if client is not None else await get_bili_client()
    coerced_params = _coerce_request_mapping(params)

    wbi_retries = 3
    risk_retries_used = 0
    resp = None
    for attempt in range(wbi_retries):
        request_url, mixin = await _sign_wbi_url(parsed_url, coerced_params, credential)
        resp = await request_raw(
            "GET",
            request_url,
            client=session,
            headers=headers,
            timeout=timeout,
            retries=retries,
            quote=False,
        )
        ct = (resp.headers.get("content-type") or "").lower()
        if ct.startswith("application/json"):
            try:
                payload = resp.json()
            except Exception:
                payload = None
            if isinstance(payload, dict) and attempt < wbi_retries - 1:
                resp_code = payload.get("code")
                if resp_code == -403:
                    _invalidate_wbi_if_unchanged(mixin)
                    continue
                if resp_code == -352 and risk_retries_used < 1:
                    refreshed = await refresh_wbi_on_risk(mixin, credential)
                    if refreshed is not None:
                        risk_retries_used += 1
                        continue
        return resp
    return resp


class Api:
    """
    Represents a single Bilibili API request. Supports both the chained
    builder style (``Api(url, method, ...).update_params(**kw).result``) and
    the direct style used elsewhere (set ``.params`` then ``.request()``).

    Args match the ``bilibili_api`` ``Api(**)`` signature as consumed by the
    module ``API`` dicts (url, method, verify, wbi, credential, params, ...).
    """

    def __init__(
        self,
        url,
        method,
        wbi=False,
        verify=False,
        no_csrf=False,
        json_body=False,
        ignore_code=False,
        data=None,
        params=None,
        headers=None,
        credential=None,
        curl=False,
        send_cookies: bool = True,
        use_credential: bool = False,
        timeout: float | tuple[float, float] | None = None,
        retries: int = _DEFAULT_GET_RETRIES,
    ):
        self.url = url
        self.method = method.upper()
        self.wbi = wbi
        self.verify = verify
        self.no_csrf = no_csrf
        self.json_body = json_body
        self.ignore_code = ignore_code
        self.params = dict(params or {})
        self.data = dict(data or {})
        self.headers = dict(headers or {})
        self.credential = credential if credential is not None else Credential()
        # curl=True routes through the shared Chrome-impersonating client
        # (see get_bili_client). Callers then own their full ordered header
        # set, so the player-parity header injection below is skipped.
        self.curl = curl
        self.send_cookies = send_cookies
        self.use_credential = bool(use_credential)
        self.timeout = timeout
        self.retries = max(0, int(retries))

    def _effective_credential(self) -> Credential:
        """Return operator credential only when verify=True or use_credential=True."""
        return self.credential if (self.verify or self.use_credential) else Credential()

    def update_params(self, **kwargs) -> Api:
        self.params = kwargs
        return self

    def _prepare_params(self):
        return _coerce_request_mapping(self.params), _coerce_request_mapping(self.data)

    async def request(self, raw=False, byte=False):
        if self.verify:
            self.credential.raise_for_no_sessdata()
        if self.method != "GET" and not self.no_csrf:
            self.credential.raise_for_no_bili_jct()

        effective_cred = self._effective_credential()
        params, data = self._prepare_params()
        parsed_url = urlsplit(self.url) if self.wbi else None

        # Wbi signing (with -403 / -352 retry)
        wbi_retries = 3
        risk_retries_used = 0
        transport_retries_left = self.retries if self.method == "GET" else 0
        for attempt in range(wbi_retries):
            mixin = ""
            if self.wbi:
                assert parsed_url is not None
                request_url, mixin = await _sign_wbi_url(parsed_url, params, effective_cred)
                wire_params = None
            else:
                request_url = self.url
                wire_params = dict(params) if params else None

            request_data = dict(data)
            if not self.no_csrf and self.verify and self.method in ("POST", "DELETE", "PATCH"):
                request_data["csrf"] = self.credential.bili_jct
                request_data["csrf_token"] = self.credential.bili_jct

            headers = dict(HEADERS) if not self.headers else dict(self.headers)
            existing_cookie = headers.pop("Cookie", None)
            lower_cookie = headers.pop("cookie", None)
            if existing_cookie is None:
                existing_cookie = lower_cookie

            if self.send_cookies:
                anon_cookies = await _get_anonymous_cookies()
                cookie_str = _build_cookie_header(
                    anon_cookies,
                    effective_cred.get_cookies(),
                    {"opus-goback": "1"},
                    existing=existing_cookie,
                )
            else:
                cookie_str = _build_cookie_header(existing=existing_cookie)

            if cookie_str:
                headers["Cookie"] = cookie_str

            if not self.curl and (self.wbi or "/x/player/" in self.url or "/pgc/player/" in self.url):
                # Player parity: web clients attach device metadata to unified
                # requests (player_core.*.js `r0` middleware).
                headers.setdefault("x-bili-device-req-json", _DEVICE_REQ_JSON)
            json_content = None
            if self.json_body and request_data:
                json_content = request_data
                request_data = None

            client = await get_bili_client()
            request_kwargs: dict[str, Any] = {
                "params": wire_params,
                "data": request_data or None,
                "json": json_content,
                "headers": headers,
                "allow_redirects": False,
            }
            if self.wbi:
                request_kwargs["quote"] = False
            if self.timeout is not None:
                request_kwargs["timeout"] = self.timeout
            resp, transport_retries_left = await _send_with_transient_retries(
                client,
                self.method,
                request_url,
                request_kwargs=request_kwargs,
                retries_left=transport_retries_left,
            )

            if not byte:
                try:
                    return self._process_response(resp, raw)
                except ResponseCodeException as e:
                    if self.wbi and attempt < wbi_retries - 1:
                        if e.code == -403:
                            _invalidate_wbi_if_unchanged(mixin)
                            continue
                        if e.code == -352 and risk_retries_used < 1:
                            refreshed = await refresh_wbi_on_risk(mixin, effective_cred)
                            if refreshed is not None:
                                risk_retries_used += 1
                                continue
                    raise e
            else:
                return resp.content

        raise ResponseCodeException(-403, "WBI retry limit exceeded")

    def _process_response(self, resp, raw=False):
        if resp.status_code != 200:
            raise NetworkException(resp.status_code, resp.text)
        if resp.headers.get("content-length") == "0":
            return None
        try:
            resp_data = resp.json()
        except Exception as exc:
            raise NetworkException(resp.status_code, "JSON parsing failed") from exc
        if not isinstance(resp_data, dict):
            return resp_data
        if raw:
            return resp_data
        if not self.ignore_code:
            match resp_data:
                case {"code": 0}:
                    pass
                case {"code": int(code)}:
                    msg = resp_data.get("msg") or resp_data.get("message") or "API returned no error message"
                    raise ResponseCodeException(code, msg, resp_data)
                case _:
                    raise ResponseCodeException(-1, "API response missing code field", resp_data)

        match resp_data:
            case {"data": data} if data is not None:
                return data
            case {"result": result} if result is not None:
                return result
            case _:
                return resp_data

    @property
    async def result(self):
        return await self.request()
