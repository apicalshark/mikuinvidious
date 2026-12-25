# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Configuration loading and environment settings management."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import stat
import subprocess
import threading
from pathlib import Path
from time import monotonic
from typing import Any

import rtoml

from miku.core.fingerprints import DEFAULT_APP_UA

_log = logging.getLogger(__name__)
MAX_PRIVACY_FILE_BYTES = 131072
PRIVACY_STATUS_TTL_SECONDS = 10.0
_MAX_PRIVACY_STATUS_ENTRIES = 64
_privacy_cache_lock = threading.Lock()
_privacy_cache_key: tuple[str, int, int] | None = None
_privacy_cache_paragraphs: tuple[str, ...] = ()
_privacy_status_cache: dict[str, tuple[float, bool]] = {}

# Cache schema version and freshness windows
CACHE_SCHEMA_VERSION = 1
CACHE_STALE_GRACE_SECONDS = 6 * 3600

# Upstream response headers that must never reach clients
UPSTREAM_RESPONSE_BLACKLIST = frozenset(
    {
        "server",
        "alt-svc",
        "report-to",
        "timing-allow-origin",
        "access-control-allow-origin",
        "cross-origin-embedder-policy",
        "cross-origin-opener-policy",
        "cross-origin-resource-policy",
    }
)


def deep_update(base_dict: dict[str, Any], update_dict: dict[str, Any]) -> None:
    """Recursively merge update_dict into base_dict."""
    for key, value in update_dict.items():
        if isinstance(value, dict) and key in base_dict and isinstance(base_dict[key], dict):
            deep_update(base_dict[key], value)
        else:
            base_dict[key] = value


def _int_env(name: str, default: int) -> int:
    """Parse an int env var, falling back to default on missing/invalid values."""
    try:
        return int(os.environ.get(name, default))
    except TypeError, ValueError:
        return default


def _float_env(name: str, default: float) -> float:
    """Parse a finite non-negative float env var, falling back to default."""
    try:
        val = float(os.environ.get(name, default))
    except TypeError, ValueError:
        return default
    if not math.isfinite(val) or val < 0:
        return default
    return val


def parse_bool(raw: Any, default: bool = False) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    if isinstance(raw, str):
        val = raw.strip().lower()
        if not val:
            return default
        return val in {"1", "true", "yes", "on"}
    return bool(raw)


def _privacy_custom_file_setting(conf: dict[str, Any]) -> str:
    privacy_conf = conf.get("privacy") if isinstance(conf.get("privacy"), dict) else {}
    return str(privacy_conf.get("custom_file") or "").strip()


def clear_privacy_cache() -> None:
    global _privacy_cache_key, _privacy_cache_paragraphs
    with _privacy_cache_lock:
        _privacy_cache_key = None
        _privacy_cache_paragraphs = ()
        _privacy_status_cache.clear()


def _store_privacy_status(raw_path: str, enabled: bool, *, ttl: float = PRIVACY_STATUS_TTL_SECONDS) -> None:
    if not raw_path:
        return
    expires_at = monotonic() + ttl
    with _privacy_cache_lock:
        if len(_privacy_status_cache) >= _MAX_PRIVACY_STATUS_ENTRIES and raw_path not in _privacy_status_cache:
            _privacy_status_cache.clear()
        _privacy_status_cache[raw_path] = (expires_at, enabled)


def privacy_file_path(conf: dict[str, Any]) -> Path | None:
    raw = _privacy_custom_file_setting(conf)
    if not raw:
        return None
    path = Path(raw)
    try:
        return path if path.is_file() else None
    except OSError:
        return None


def _split_plain_paragraphs(raw: str | None) -> list[str]:
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    return [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]


def load_privacy_paragraphs(conf: dict[str, Any]) -> list[str]:
    global _privacy_cache_key, _privacy_cache_paragraphs

    raw_setting = _privacy_custom_file_setting(conf)
    path = privacy_file_path(conf)
    if path is None:
        _store_privacy_status(raw_setting, False)
        return []
    try:
        resolved = str(path.resolve())
        st = path.stat()
    except OSError as exc:
        _log.warning("Failed to read privacy policy file %s: %s", path, exc)
        _store_privacy_status(raw_setting, False)
        return []
    if not stat.S_ISREG(st.st_mode):
        _store_privacy_status(raw_setting, False)
        return []
    cache_key = (resolved, st.st_mtime_ns, st.st_size)
    with _privacy_cache_lock:
        if cache_key == _privacy_cache_key:
            cached = list(_privacy_cache_paragraphs)
            _privacy_status_cache[raw_setting] = (monotonic() + PRIVACY_STATUS_TTL_SECONDS, bool(cached))
            return cached
    try:
        with path.open("rb") as fh:
            raw = fh.read(MAX_PRIVACY_FILE_BYTES + 1)
    except OSError as exc:
        _log.warning("Failed to read privacy policy file %s: %s", path, exc)
        _store_privacy_status(raw_setting, False)
        return []
    if len(raw) > MAX_PRIVACY_FILE_BYTES:
        _log.warning(
            "Privacy policy file %s exceeds %d-byte limit; refusing to publish truncated policy",
            path,
            MAX_PRIVACY_FILE_BYTES,
        )
        with _privacy_cache_lock:
            _privacy_cache_key = cache_key
            _privacy_cache_paragraphs = ()
        _store_privacy_status(raw_setting, False)
        return []
    paragraphs = tuple(_split_plain_paragraphs(raw.decode("utf-8", errors="replace")))
    with _privacy_cache_lock:
        _privacy_cache_key = cache_key
        _privacy_cache_paragraphs = paragraphs
    _store_privacy_status(raw_setting, bool(paragraphs))
    return list(paragraphs)


def _refresh_privacy_enabled(raw_path: str, ttl: float) -> bool:
    enabled = bool(load_privacy_paragraphs({"privacy": {"custom_file": raw_path}}))
    _store_privacy_status(raw_path, enabled, ttl=ttl)
    return enabled


async def is_privacy_enabled_async(conf: dict[str, Any], *, ttl: float = PRIVACY_STATUS_TTL_SECONDS) -> bool:
    raw_setting = _privacy_custom_file_setting(conf)
    if not raw_setting:
        return False
    now = monotonic()
    with _privacy_cache_lock:
        entry = _privacy_status_cache.get(raw_setting)
        if entry is not None and now < entry[0]:
            return entry[1]
    return await asyncio.to_thread(_refresh_privacy_enabled, raw_setting, ttl)


async def load_privacy_paragraphs_async(conf: dict[str, Any]) -> list[str]:
    if not _privacy_custom_file_setting(conf):
        return []
    return await asyncio.to_thread(load_privacy_paragraphs, conf)


_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
)


def _env_proxy_url() -> tuple[bool, str | None]:
    present = False
    for key in _PROXY_ENV_KEYS:
        if key in os.environ:
            present = True
            val = os.environ[key].strip()
            if val:
                return True, val
    return present, None


def get_default_config() -> dict[str, Any]:
    """Build a default configuration dictionary using environment variables."""
    return {
        "site": {
            "site_name": os.environ.get("SITE_NAME", "MikuInvidious"),
            "site_url": "http://localhost:8888",
            "site_modified_source_code_url": (
                os.environ.get("SITE_MODIFIED_SOURCE_CODE_URL", "")
                if os.environ.get("SITE_MODIFIED_SOURCE_CODE_URL", "").lower() not in ["false", ""]
                else False
            ),
            "site_allow_download": os.environ.get("SITE_ALLOW_DOWNLOAD", "true").lower() == "true",
            "max_download_size_mb": _int_env("MAX_DOWNLOAD_SIZE_MB", 1024),
            "max_download_disk_mb": _int_env("MAX_DOWNLOAD_DISK_MB", 4096),
            "site_show_unsafe_error_response": (
                os.environ.get("SITE_SHOW_UNSAFE_ERROR_RESPONSE", "false").lower() == "true"
            ),
            "nyaa_bangumi": os.environ.get("NYAA_BANGUMI", "false").lower() == "true",
            "robots_policy": os.environ.get("ROBOTS_POLICY", "strict"),
        },
        "quart": {},
        "server": {
            "host": os.environ.get("SERVER_HOST", "0.0.0.0"),  # nosec B104
            "port": _int_env("SERVER_PORT", 8888),
            "secret_key": os.environ.get("QUART_SECRET_KEY"),
            "debug": os.environ.get("QUART_DEBUG", "false").lower() == "true",
            "monitor_fd": os.environ.get("MONITOR_FD", "false").lower() == "true",
            "access_log": os.environ.get("SERVER_ACCESS_LOG", "false").lower() == "true",
        },
        "display": {
            "default_theme": "modern",
            "default_locale": os.environ.get("DEFAULT_LOCALE", "zh-CN"),
            "default_accent": os.environ.get("DEFAULT_ACCENT_COLOR") or os.environ.get("DEFAULT_ACCENT", "#a85383"),
            "supported_locales": os.environ.get("SUPPORTED_LOCALES"),
        },
        "live": {
            "prefer_hls": os.environ.get("LIVE_PREFER_HLS", "false").lower() == "true",
            "cdn_route": os.environ.get("LIVE_CDN_ROUTE", "auto").strip().lower() or "auto",
        },
        "dash": {
            "cdn_region": os.environ.get("DASH_CDN_REGION", "overseas_hk_tw"),
            "custom_cdn_mirrors": [
                h.strip() for h in os.environ.get("DASH_CUSTOM_CDN_MIRRORS", "").split(",") if h.strip()
            ],
            "hedge_delay_ms": _int_env("DASH_HEDGE_DELAY_MS", 350),
            "overlap_verify_bytes": _int_env("DASH_OVERLAP_VERIFY_BYTES", 16384),
            "warmup_enabled": parse_bool(os.environ.get("DASH_WARMUP_ENABLED"), True),
            "warmup_cache_mb": _int_env("DASH_WARMUP_CACHE_MB", 32),
            "warmup_max_concurrent": _int_env("DASH_WARMUP_MAX_CONCURRENT", 4),
        },
        "credential": {
            "use_cred": parse_bool(os.environ.get("USE_CRED"), False),
            "sessdata": os.environ.get("SESSDATA"),
            "bili_jct": os.environ.get("BILI_JCT"),
            "buvid3": os.environ.get("BUVID3"),
            "buvid4": os.environ.get("BUVID4"),
            "dedeuserid": os.environ.get("DEDEUSERID"),
            "ac_time_value": os.environ.get("AC_TIME_VALUE"),
        },
        "proxy": {
            "proxy_url": _env_proxy_url()[1],
            "media_proxy_url": (os.environ.get("MEDIA_PROXY_URL") or "").strip() or None,
            "media_direct": os.environ.get("MEDIA_DIRECT", "false").strip().lower() == "true",
        },
        "render": {
            "use_pandoc": os.environ.get("USE_PANDOC", "false").lower() == "true",
            "article_allowed_formats": os.environ.get("ARTICLE_ALLOWED_FORMATS", "markdown,plain,html").split(","),
            "pandoc_max_concurrent": max(1, _int_env("PANDOC_MAX_CONCURRENT", 2)),
            "pandoc_export_cache_max_bytes": max(0, _int_env("PANDOC_EXPORT_CACHE_MAX_BYTES", 512 * 1024)),
        },
        "bili": {
            "user_agent": os.environ.get("BILI_USER_AGENT", DEFAULT_APP_UA),
            "referer": os.environ.get("BILI_REFERER", "https://www.bilibili.com"),
            "env": os.environ.get("BILI_ENV", "prod"),
            "app_key": os.environ.get("BILI_APP_KEY", "android64"),
            "ip_region": os.environ.get("BILI_IP_REGION", "CN"),
            "legal_region": os.environ.get("BILI_LEGAL_REGION", "CN"),
            "locale_enabled": os.environ.get("BILI_LOCALE_ENABLED", "true").strip().lower() == "true",
            "default_locale": os.environ.get("BILI_DEFAULT_LOCALE", "").strip(),
        },
        "redis": {
            "host": os.environ.get("REDIS_HOST", "localhost"),
            "port": _int_env("REDIS_PORT", 6379),
            "username": os.environ.get("REDIS_USERNAME"),
            "password": os.environ.get("REDIS_PASSWORD"),
            "redis_url": os.environ.get("REDIS_URL"),
            "cache_cooldown_seconds": _float_env("REDIS_CACHE_COOLDOWN_SECONDS", 3.0),
        },
        "rate_limit": {
            "enabled": os.environ.get("RATE_LIMIT_ENABLED", "false").lower() == "true",
            "backend": os.environ.get("RATE_LIMIT_BACKEND", "memory").strip().lower(),
            "trusted_proxies": os.environ.get("TRUSTED_PROXIES", "127.0.0.1/8,::1/128"),
            "limits": {
                "strict": {
                    "limit": _int_env("RATE_LIMIT_STRICT_LIMIT", 10),
                    "window": _int_env("RATE_LIMIT_STRICT_WINDOW", 60),
                },
                "normal": {
                    "limit": _int_env("RATE_LIMIT_NORMAL_LIMIT", 60),
                    "window": _int_env("RATE_LIMIT_NORMAL_WINDOW", 60),
                },
                "loose": {
                    "limit": _int_env("RATE_LIMIT_LOOSE_LIMIT", 300),
                    "window": _int_env("RATE_LIMIT_LOOSE_WINDOW", 60),
                },
                "search": {
                    "limit": _int_env("RATE_LIMIT_SEARCH_LIMIT", 20),
                    "window": _int_env("RATE_LIMIT_SEARCH_WINDOW", 60),
                },
                "proxy": {
                    "limit": _int_env("RATE_LIMIT_PROXY_LIMIT", 100),
                    "window": _int_env("RATE_LIMIT_PROXY_WINDOW", 60),
                },
                "auth": {
                    "limit": _int_env("RATE_LIMIT_AUTH_LIMIT", 5),
                    "window": _int_env("RATE_LIMIT_AUTH_WINDOW", 300),
                },
            },
        },
        "cache": {
            "space_minutes": _int_env("SPACE_CACHE_MINUTES", 5),
            "space_json_minutes": _int_env("SPACE_JSON_CACHE_MINUTES", 5),
            "video_minutes": _int_env("VIDEO_CACHE_MINUTES", 15),
            "comment_minutes": _int_env("COMMENT_CACHE_MINUTES", 5),
            "bangumi_minutes": _int_env("BANGUMI_CACHE_MINUTES", 60),
            "bangumi_index_minutes": _int_env("BANGUMI_INDEX_CACHE_MINUTES", 15),
            "author_minutes": _int_env("AUTHOR_CACHE_MINUTES", 30),
            "article_minutes": _int_env("ARTICLE_CACHE_MINUTES", 30),
            "audio_minutes": _int_env("AUDIO_CACHE_MINUTES", 30),
            "home_minutes": _int_env("HOME_CACHE_MINUTES", 30),
            "search_minutes": _int_env("SEARCH_CACHE_MINUTES", 5),
            "live_list_minutes": _int_env("LIVE_LIST_CACHE_MINUTES", 2),
            "b23_minutes": _int_env("B23_CACHE_MINUTES", 1440),
        },
        "privacy": {
            "custom_file": os.environ.get("PRIVACY_CUSTOM_FILE", "").strip(),
            "anonymous_cookie_ttl_seconds": max(60, _int_env("PRIVACY_ANONYMOUS_COOKIE_TTL_SECONDS", 3600)),
            "anonymous_session_ttl_seconds": max(30, _int_env("PRIVACY_ANONYMOUS_SESSION_TTL_SECONDS", 900)),
        },
    }


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load configuration from file and merge with environment variables."""
    conf = get_default_config()

    if config_path is not None and Path(config_path).exists():
        deep_update(conf, rtoml.load(Path(config_path)))
    elif Path("config.toml").exists():
        deep_update(conf, rtoml.load(Path("config.toml")))
    elif Path("../config.toml").exists():
        deep_update(conf, rtoml.load(Path("../config.toml")))

    if "SITE_URL" in os.environ:
        conf["site"]["site_url"] = os.environ["SITE_URL"]

    if "DEFAULT_ACCENT_COLOR" in os.environ:
        conf["display"]["default_accent"] = os.environ["DEFAULT_ACCENT_COLOR"]
    elif "DEFAULT_ACCENT" in os.environ:
        conf["display"]["default_accent"] = os.environ["DEFAULT_ACCENT"]

    if not isinstance(conf.get("bili"), dict):
        conf["bili"] = {}
    if "BILI_LOCALE_ENABLED" in os.environ:
        conf["bili"]["locale_enabled"] = os.environ["BILI_LOCALE_ENABLED"].strip().lower() == "true"
    if "BILI_DEFAULT_LOCALE" in os.environ:
        conf["bili"]["default_locale"] = os.environ["BILI_DEFAULT_LOCALE"].strip()

    if not isinstance(conf.get("credential"), dict):
        conf["credential"] = {}
    if "USE_CRED" in os.environ:
        conf["credential"]["use_cred"] = parse_bool(os.environ["USE_CRED"], False)
    else:
        conf["credential"]["use_cred"] = parse_bool(conf["credential"].get("use_cred"), False)

    if not isinstance(conf.get("privacy"), dict):
        conf["privacy"] = {}
    if "PRIVACY_CUSTOM_FILE" in os.environ:
        conf["privacy"]["custom_file"] = os.environ["PRIVACY_CUSTOM_FILE"].strip()
    if "PRIVACY_ANONYMOUS_COOKIE_TTL_SECONDS" in os.environ:
        conf["privacy"]["anonymous_cookie_ttl_seconds"] = max(
            60, _int_env("PRIVACY_ANONYMOUS_COOKIE_TTL_SECONDS", 3600)
        )
    else:
        try:
            raw_cookie_ttl = int(conf["privacy"].get("anonymous_cookie_ttl_seconds", 3600))
        except TypeError, ValueError:
            raw_cookie_ttl = 3600
        conf["privacy"]["anonymous_cookie_ttl_seconds"] = max(60, raw_cookie_ttl)
    if "PRIVACY_ANONYMOUS_SESSION_TTL_SECONDS" in os.environ:
        conf["privacy"]["anonymous_session_ttl_seconds"] = max(
            30, _int_env("PRIVACY_ANONYMOUS_SESSION_TTL_SECONDS", 900)
        )
    else:
        try:
            raw_session_ttl = int(conf["privacy"].get("anonymous_session_ttl_seconds", 900))
        except TypeError, ValueError:
            raw_session_ttl = 900
        conf["privacy"]["anonymous_session_ttl_seconds"] = max(30, raw_session_ttl)

    if not isinstance(conf.get("proxy"), dict):
        conf["proxy"] = {}
    has_env_proxy, env_proxy_url = _env_proxy_url()
    if has_env_proxy:
        conf["proxy"]["proxy_url"] = env_proxy_url
    if "MEDIA_PROXY_URL" in os.environ:
        conf["proxy"]["media_proxy_url"] = os.environ["MEDIA_PROXY_URL"].strip() or None
    if "MEDIA_DIRECT" in os.environ:
        conf["proxy"]["media_direct"] = os.environ["MEDIA_DIRECT"].strip().lower() == "true"

    if not isinstance(conf.get("dash"), dict):
        conf["dash"] = {}
    if "DASH_HEDGE_DELAY_MS" in os.environ:
        conf["dash"]["hedge_delay_ms"] = _int_env("DASH_HEDGE_DELAY_MS", 350)
    if "DASH_OVERLAP_VERIFY_BYTES" in os.environ:
        conf["dash"]["overlap_verify_bytes"] = _int_env("DASH_OVERLAP_VERIFY_BYTES", 16384)
    if "DASH_WARMUP_ENABLED" in os.environ:
        conf["dash"]["warmup_enabled"] = parse_bool(os.environ["DASH_WARMUP_ENABLED"], True)
    if "DASH_WARMUP_CACHE_MB" in os.environ:
        conf["dash"]["warmup_cache_mb"] = _int_env("DASH_WARMUP_CACHE_MB", 32)
    if "DASH_WARMUP_MAX_CONCURRENT" in os.environ:
        conf["dash"]["warmup_max_concurrent"] = _int_env("DASH_WARMUP_MAX_CONCURRENT", 4)

    if not isinstance(conf.get("redis"), dict):
        conf["redis"] = {}
    if "REDIS_CACHE_COOLDOWN_SECONDS" in os.environ:
        conf["redis"]["cache_cooldown_seconds"] = _float_env("REDIS_CACHE_COOLDOWN_SECONDS", 3.0)

    # Initialize locale allowlist
    from miku.ui.i18n import set_supported_locales

    set_supported_locales(conf["display"].get("supported_locales"))

    return conf


def compute_asset_version(root_dir: str | Path | None = None) -> str:
    """Compute short version string for static-asset ?v= cache busting."""
    env_commit = os.getenv("GIT_COMMIT", "").strip()
    if env_commit:
        v = "".join(c for c in env_commit[:16] if c.isalnum() or c in "-_")
        if v:
            return v
    env_ver = os.getenv("APP_VERSION", "").strip()
    if env_ver:
        clean_v = env_ver.split(" @ ")[0]
        v = "".join(c for c in clean_v[:16] if c.isalnum() or c in "-_")
        if v:
            return v
    if root_dir is None:
        root_dir = Path(__file__).resolve().parent.parent.parent.parent
    try:
        p = subprocess.run(
            ["git", "-C", str(root_dir), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if p.returncode == 0 and p.stdout.strip():
            v = "".join(c for c in p.stdout.strip()[:16] if c.isalnum() or c in "-_")
            if v:
                return v
    except Exception:
        pass
    try:
        latest = 0.0
        for dirpath, _, filenames in os.walk(os.path.join(str(root_dir), "static")):
            for fn in filenames:
                try:
                    latest = max(latest, os.path.getmtime(os.path.join(dirpath, fn)))
                except OSError:
                    continue
        if latest:
            return str(int(latest))
    except Exception:
        pass
    return "dev"


def compute_app_version(root_dir: str | Path | None = None) -> tuple[str, str]:
    """Compute application version and commit hash."""
    version = os.getenv("APP_VERSION", "").strip()
    commit = os.getenv("GIT_COMMIT", "").strip()

    if root_dir is None:
        root_dir = Path(__file__).resolve().parent.parent.parent.parent

    if not version or not commit:
        try:
            if not version:
                p = subprocess.run(
                    ["git", "-C", str(root_dir), "describe", "--tags", "--always", "--dirty"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                if p.returncode == 0 and p.stdout.strip():
                    version = p.stdout.strip()

                p_b = subprocess.run(
                    ["git", "-C", str(root_dir), "rev-parse", "--abbrev-ref", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                if p_b.returncode == 0:
                    branch = p_b.stdout.strip()
                    if branch and branch != "HEAD":
                        version = f"{version} @ {branch}" if version else f"@ {branch}"

            if not commit:
                p_c = subprocess.run(
                    ["git", "-C", str(root_dir), "rev-parse", "--short", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                if p_c.returncode == 0 and p_c.stdout.strip():
                    commit = p_c.stdout.strip()
        except Exception:
            pass

    if not version:
        version = "dev"
    if not commit:
        clean_v = version.split(" @ ")[0]
        if "-g" in clean_v:
            commit = clean_v.split("-g")[-1].split("-")[0]
        elif clean_v != "dev":
            commit = clean_v[:7]
        else:
            commit = ""

    return version, commit


def compute_commit_url(repo_url: str | None, commit: str) -> str:
    """Generate commit browser link according to git hosting platform."""
    if not commit or not repo_url:
        return ""
    repo = repo_url.rstrip("/")
    if "0xacab" in repo or "gitlab" in repo:
        return f"{repo}/-/commit/{commit}"
    return f"{repo}/commit/{commit}"


def cache_minutes(conf: dict[str, Any], key: str, default: int = 5) -> int:
    """Read a [cache] TTL (in minutes); invalid values fall back to default."""
    try:
        return int(conf.get("cache", {}).get(key, default))
    except TypeError, ValueError:
        return default


def downloads_allowed(conf: dict[str, Any] | None = None) -> bool:
    """Return whether downloads are enabled in [site].site_allow_download."""
    if conf is None:
        import miku.state as shared

        conf = shared.appconf
    val = (conf.get("site") or {}).get("site_allow_download", True)
    if isinstance(val, str):
        return val.strip().lower() == "true"
    return bool(val)
