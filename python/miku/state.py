# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared application state and runtime configuration.

This module provides the central runtime state for configuration,
client pools, caching, and template rendering.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence

from quart import render_template, request

if "unittest" not in sys.modules and "pytest" not in sys.modules:
    from miku.core.logging import configure_logging

    configure_logging()

from miku.api.client import get_bili_ticket, request_settings
from miku.core.app import create_app
from miku.core.config import (
    CACHE_SCHEMA_VERSION,
    CACHE_STALE_GRACE_SECONDS,
    UPSTREAM_RESPONSE_BLACKLIST,
    _int_env,
    compute_app_version,
    compute_asset_version,
    deep_update,
    load_config,
)
from miku.core.config import (
    cache_minutes as _cache_minutes,
)
from miku.core.config import (
    downloads_allowed as _downloads_allowed,
)
from miku.core.fingerprints import get_app_headers
from miku.services.cache import (
    cache_get as _svc_cache_get,
)
from miku.services.cache import (
    cache_get_stale as _svc_cache_get_stale,
)
from miku.services.cache import (
    cache_mget as _svc_cache_mget,
)
from miku.services.cache import (
    cache_mset as _svc_cache_mset,
)
from miku.services.cache import (
    cache_set as _svc_cache_set,
)
from miku.services.cache import safe_json_loads
from miku.services.credential import decrypt_if_encrypted, init_credentials
from miku.services.network import (
    Network,
    close_global_client,
    configure_bilibili_api_proxy,
    image_limiter,
)
from miku.services.redis import (
    REDIS_RETRY,
    REDIS_SOCKET_TIMEOUT,
    create_redis_client,
)
from miku.services.ticket import TicketManager
from miku.ui.renderer import (
    detect_locale,
    detect_theme,
    render_template_with_theme,
)

# 1. Load runtime configuration
appconf = load_config()


def cache_minutes(key: str, default: int = 5) -> int:
    """Read a [cache] TTL (in minutes); invalid values fall back to default."""
    return _cache_minutes(appconf, key, default)


def downloads_allowed(conf: dict | None = None) -> bool:
    """Return whether downloads are enabled in [site].site_allow_download."""
    return _downloads_allowed(appconf if conf is None else conf)


def get_common_headers(bili_conf):
    """Get common headers for Bilibili API requests from config."""
    return get_app_headers(bili_conf)


# 2. Version and asset resolution
ASSET_VERSION = compute_asset_version()
APP_VERSION, GIT_COMMIT = compute_app_version()

# 3. Fast-fail Redis client
appredis = create_redis_client(appconf)


async def cache_get(key: str, max_age_seconds: float):
    """Return the cached payload dict if fresh, else None."""
    return await _svc_cache_get(appredis, key, max_age_seconds)


async def cache_get_stale(key: str, max_age_seconds: float, stale_window_seconds: float = CACHE_STALE_GRACE_SECONDS):
    """Return (payload, is_stale) for fresh-or-expired entries."""
    return await _svc_cache_get_stale(appredis, key, max_age_seconds, stale_window_seconds)


async def cache_mget(keys: Sequence[str], max_age_seconds: float):
    """Return fresh cached payload dicts for keys in a single Redis MGET call."""
    return await _svc_cache_mget(appredis, keys, max_age_seconds)


async def cache_mset(items: Mapping[str, dict], ttl_seconds: int):
    """Store multiple payload dicts in one Redis pipeline; failures are silent."""
    await _svc_cache_mset(appredis, items, ttl_seconds)


async def cache_set(key: str, payload: dict, ttl_seconds: int):
    """Store a payload dict with a fetched_at stamp; failures are silent."""
    await _svc_cache_set(appredis, key, payload, ttl_seconds)


# 4. Credentials initialization
appcred = init_credentials(appconf)

# 5. Quart application setup
app = create_app(appconf)

# 6. Configure global proxy and anonymous cookie TTLs for bilibili_api
configure_bilibili_api_proxy(Network.get_proxy())
_privacy_conf = appconf.get("privacy") if isinstance(appconf.get("privacy"), dict) else {}
request_settings.set_anonymous_cookie_ttl(_privacy_conf.get("anonymous_cookie_ttl_seconds", 3600))
request_settings.set_anonymous_session_ttl(_privacy_conf.get("anonymous_session_ttl_seconds", 900))

__all__ = [
    "APP_VERSION",
    "ASSET_VERSION",
    "CACHE_SCHEMA_VERSION",
    "CACHE_STALE_GRACE_SECONDS",
    "GIT_COMMIT",
    "Network",
    "REDIS_RETRY",
    "REDIS_SOCKET_TIMEOUT",
    "TicketManager",
    "UPSTREAM_RESPONSE_BLACKLIST",
    "_int_env",
    "app",
    "appconf",
    "appcred",
    "appredis",
    "cache_get",
    "cache_get_stale",
    "cache_mget",
    "cache_minutes",
    "cache_mset",
    "cache_set",
    "close_global_client",
    "decrypt_if_encrypted",
    "deep_update",
    "detect_locale",
    "detect_theme",
    "downloads_allowed",
    "get_bili_ticket",
    "get_common_headers",
    "image_limiter",
    "render_template",
    "render_template_with_theme",
    "request",
    "safe_json_loads",
]
