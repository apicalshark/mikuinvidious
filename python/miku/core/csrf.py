# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

from functools import wraps
from urllib.parse import urlsplit

from quart import Response, request

_SAFE_FETCH_SITES = frozenset({"same-origin"})
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _normalize_origin(scheme: str, host: str) -> tuple[str, str] | None:
    scheme_clean = (scheme or "").strip().lower()
    if scheme_clean not in ("http", "https"):
        return None
    host_clean = (host or "").strip().lower()
    if not host_clean:
        return None
    try:
        parsed = urlsplit(f"{scheme_clean}://{host_clean}")
        port = parsed.port
    except ValueError:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return None
    default_port = 443 if scheme_clean == "https" else 80
    effective_port = port if port is not None else default_port
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    return scheme_clean, f"{hostname}:{effective_port}"


def _parse_header_origin(header_value: str) -> tuple[str, str] | None:
    raw = (header_value or "").strip()
    if not raw or raw.lower() == "null":
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw):
        return None
    try:
        parsed = urlsplit(raw)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if not parsed.scheme or not parsed.netloc:
        return None
    return _normalize_origin(parsed.scheme, parsed.netloc)


def is_same_origin_request() -> bool:
    """Verify request originates from the same origin via Fetch Metadata or Origin/Referer."""
    sec_fetch_site = request.headers.get("Sec-Fetch-Site")
    if sec_fetch_site is not None:
        return sec_fetch_site.strip().lower() in _SAFE_FETCH_SITES

    expected_scheme = "https" if request.is_secure else "http"
    expected_origin = _normalize_origin(expected_scheme, request.host)
    if expected_origin is None:
        return False

    origin_header = request.headers.get("Origin")
    if origin_header is not None:
        parsed_origin = _parse_header_origin(origin_header)
        return parsed_origin is not None and parsed_origin == expected_origin

    referer_header = request.headers.get("Referer")
    if referer_header is not None:
        parsed_referer = _parse_header_origin(referer_header)
        return parsed_referer is not None and parsed_referer == expected_origin

    return False


def csrf_protect():
    """Decorator to protect mutating endpoints with stateless same-origin verification."""

    def decorator(f):
        @wraps(f)
        async def wrapped(*args, **kwargs):
            if request.method in _MUTATING_METHODS and not is_same_origin_request():
                return Response("Cross-site request forbidden", status=403)
            return await f(*args, **kwargs)

        return wrapped

    return decorator
