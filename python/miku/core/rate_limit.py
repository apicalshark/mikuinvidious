# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import ipaddress
import time
from collections import OrderedDict, deque
from functools import lru_cache, wraps

from quart import Response, request

from miku.state import appconf, appredis


@lru_cache(maxsize=8)
def _parse_trusted_networks(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for token in raw.split(","):
        item = token.strip()
        if not item:
            continue
        try:
            net = ipaddress.ip_network(item, strict=False)
            if isinstance(net, ipaddress.IPv6Network) and net.network_address.ipv4_mapped is not None:
                net = ipaddress.IPv4Network((net.network_address.ipv4_mapped, net.prefixlen - 96))
            nets.append(net)
        except ValueError:
            print("[RateLimit] Ignoring invalid TRUSTED_PROXIES entry")
    return tuple(nets)


def _trusted_networks() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    raw = (appconf.get("rate_limit") or {}).get("trusted_proxies") or ""
    return _parse_trusted_networks(raw)


def _normalize_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        addr = ipaddress.ip_address(raw.strip())
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _peer_is_trusted_proxy(peer: str) -> bool:
    addr = _normalize_ip(peer)
    if addr is None:
        return False
    return any(addr in net for net in _trusted_networks() if addr.version == net.version)


def get_client_ip(req=None) -> str:
    req = req or request
    peer = req.remote_addr or ""
    if _peer_is_trusted_proxy(peer):
        nets = _trusted_networks()
        raw_xff_headers = (
            req.headers.getlist("X-Forwarded-For")
            if hasattr(req.headers, "getlist")
            else [req.headers.get("X-Forwarded-For", "")]
        )
        xff_tokens: list[str] = []
        for header_val in raw_xff_headers:
            if header_val:
                xff_tokens.extend(header_val.split(","))

        last_trusted: str | None = None
        for token in reversed(xff_tokens):
            stripped = token.strip()
            if not stripped:
                continue
            addr = _normalize_ip(stripped)
            if addr is None:
                # Stop at malformed entries so spoofed leftmost values are never trusted.
                break
            if any(addr in net for net in nets if addr.version == net.version):
                last_trusted = str(addr)
                continue
            return str(addr)

        if last_trusted is not None:
            return last_trusted

        x_real_ip = _normalize_ip(req.headers.get("X-Real-IP", ""))
        if x_real_ip is not None:
            return str(x_real_ip)

    addr = _normalize_ip(peer)
    return str(addr) if addr is not None else "127.0.0.1"


def is_request_secure(req=None) -> bool:
    req = req or request
    if getattr(req, "is_secure", False):
        return True
    peer = req.remote_addr or ""
    if not _peer_is_trusted_proxy(peer):
        return False
    raw_proto_headers = (
        req.headers.getlist("X-Forwarded-Proto")
        if hasattr(req.headers, "getlist")
        else [req.headers.get("X-Forwarded-Proto", "")]
    )
    proto_tokens: list[str] = []
    for header_val in raw_proto_headers:
        if header_val:
            proto_tokens.extend(header_val.split(","))
    for token in reversed(proto_tokens):
        stripped = token.strip()
        if stripped:
            return stripped.lower() == "https"
    return False


def ip_family_key(family: str):
    """Build a shared per-client bucket for all paths in a route family."""

    async def key(req):
        return f"{get_client_ip(req)}:{family}"

    return key


class RateLimiter:
    """Sliding window rate limiter with bounded in-memory storage and Redis cooldown."""

    _FALLBACK_MAX_KEYS = 8192
    _REDIS_COOLDOWN = 30.0

    def __init__(
        self,
        redis_client=None,
        prefix="ratelimit:",
        fallback_max_keys: int = _FALLBACK_MAX_KEYS,
        redis_cooldown: float = _REDIS_COOLDOWN,
    ):
        self.redis = redis_client
        self.prefix = prefix
        self._fallback_max_keys = max(1, fallback_max_keys)
        self._fallback_buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._redis_cooldown = max(0.0, float(redis_cooldown))
        self._redis_until = 0.0

    def _use_redis(self) -> bool:
        if self.redis is None:
            return False
        return self._redis_until <= 0.0 or time.monotonic() >= self._redis_until

    def _trip_redis_cooldown(self, exc: Exception, context: str = "") -> None:
        self._redis_until = time.monotonic() + self._redis_cooldown
        cooldown_s = int(self._redis_cooldown)
        if context:
            print(
                f"[RateLimit] Redis error in {context}: {type(exc).__name__}. Using in-memory fallback for {cooldown_s}s."
            )
        else:
            print(f"[RateLimit] Redis error: {type(exc).__name__}. Using in-memory fallback for {cooldown_s}s.")

    def _fallback_is_allowed(self, key: str, limit: int, window: int) -> tuple[bool, dict]:
        now_f = time.time()
        now = int(now_f)
        if limit <= 0:
            reset_time = now + window
            return False, {
                "remaining": 0,
                "reset": reset_time,
                "limit": limit,
                "retry_after": max(window, 1),
            }
        cutoff = now_f - window
        bucket = self._fallback_buckets.get(key)
        if bucket is None:
            bucket = deque()
            self._fallback_buckets[key] = bucket
        else:
            self._fallback_buckets.move_to_end(key)
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            reset_time = int(bucket[0]) + window if bucket else now + window
            return False, {
                "remaining": 0,
                "reset": reset_time,
                "limit": limit,
                "retry_after": max(reset_time - now, 1),
            }
        bucket.append(now_f)
        while len(self._fallback_buckets) > self._fallback_max_keys:
            self._fallback_buckets.popitem(last=False)
        return True, {"remaining": limit - len(bucket), "reset": now + window, "limit": limit}

    def _fallback_usage(self, key: str, window: int) -> int:
        bucket = self._fallback_buckets.get(key)
        if not bucket:
            return 0
        cutoff = time.time() - window
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            self._fallback_buckets.pop(key, None)
            return 0
        return len(bucket)

    async def is_allowed(self, key: str, limit: int, window: int) -> tuple[bool, dict]:
        """
        Check if request is allowed under rate limit.
        Returns (allowed, info_dict) where info_dict has 'remaining', 'reset', 'limit'.
        """
        if not self._use_redis():
            return self._fallback_is_allowed(key, limit, window)

        now = int(time.time())
        window_start = now - window
        redis_key = f"{self.prefix}{key}"
        member = f"{now}:{time.time_ns()}"

        try:
            # Use Redis sorted set for sliding window - atomic pipeline
            pipe = self.redis.pipeline()
            # Add current request first
            pipe.zadd(redis_key, {member: now})
            # Remove old entries
            pipe.zremrangebyscore(redis_key, 0, window_start)
            # Count current requests
            pipe.zcard(redis_key)
            # Set expiry
            pipe.expire(redis_key, window + 1)
            results = await pipe.execute()

            current_count = results[2]

            if current_count > limit:
                # Remove the blocked request to prevent permanent lockout
                try:
                    await self.redis.zrem(redis_key, member)
                except Exception:
                    pass
                # Get oldest entry to calculate reset time
                try:
                    oldest = await self.redis.zrange(redis_key, 0, 0, withscores=True)
                    reset_time = int(oldest[0][1]) + window if oldest else now + window
                except Exception:
                    reset_time = now + window
                return False, {
                    "remaining": 0,
                    "reset": reset_time,
                    "limit": limit,
                    "retry_after": max(reset_time - now, 1),
                }

            return True, {"remaining": limit - current_count, "reset": now + window, "limit": limit}
        except Exception as e:
            self._trip_redis_cooldown(e)
            return self._fallback_is_allowed(key, limit, window)

    async def get_current_usage(self, key: str, window: int) -> int:
        """Get current request count for a key."""
        if not self._use_redis():
            return self._fallback_usage(key, window)

        now = int(time.time())
        window_start = now - window
        redis_key = f"{self.prefix}{key}"
        try:
            await self.redis.zremrangebyscore(redis_key, 0, window_start)
            count = await self.redis.zcard(redis_key)
            return count
        except Exception as e:
            self._trip_redis_cooldown(e, context="get_current_usage")
            return self._fallback_usage(key, window)


# Global rate limiter instance
_rate_limiter: RateLimiter = None


def get_rate_limiter() -> RateLimiter:
    global _rate_limiter
    if _rate_limiter is None:
        backend = ((appconf.get("rate_limit") or {}).get("backend") or "memory").strip().lower()
        _rate_limiter = RateLimiter(appredis if backend == "redis" else None)
    return _rate_limiter


_DEFAULT_RATE_LIMITS: dict[str, dict[str, int]] = {
    "strict": {"limit": 10, "window": 60},
    "normal": {"limit": 60, "window": 60},
    "loose": {"limit": 300, "window": 60},
    "search": {"limit": 20, "window": 60},
    "proxy": {"limit": 100, "window": 60},
    "auth": {"limit": 5, "window": 300},
}


def _positive_int(value, default: int) -> int:
    try:
        parsed = int(value)
    except TypeError, ValueError, OverflowError:
        return default
    return parsed if parsed > 0 else default


def resolve_rate_limit(profile: str | None, default_limit: int, default_window: int) -> tuple[int, int]:
    """Resolve effective (limit, window) for a profile from appconf, falling back to defaults."""
    if not profile:
        return default_limit, default_window
    limits_conf = (appconf.get("rate_limit") or {}).get("limits") or {}
    entry = limits_conf.get(profile) if isinstance(limits_conf, dict) else None
    if not isinstance(entry, dict):
        return default_limit, default_window
    return (
        _positive_int(entry.get("limit"), default_limit),
        _positive_int(entry.get("window"), default_window),
    )


def rate_limit(
    limit: int = 60,
    window: int = 60,
    key_func=None,
    exempt_when=None,
    profile: str | None = None,
):
    """
    Rate limiting decorator for Quart routes.

    Args:
        limit: Maximum requests allowed in the window
        window: Time window in seconds
        key_func: Function to generate rate limit key from request (default: IP-based)
        exempt_when: Callable that returns True to exempt from rate limiting
        profile: Optional named rate limit profile in appconf["rate_limit"]["limits"]
    """

    def decorator(f):
        @wraps(f)
        async def wrapped(*args, **kwargs):
            if not appconf["rate_limit"]["enabled"]:
                return await f(*args, **kwargs)

            # Check exemption
            if exempt_when and await exempt_when(request):
                return await f(*args, **kwargs)

            eff_limit, eff_window = resolve_rate_limit(profile, limit, window)

            # Generate rate limit key
            if key_func:
                key = await key_func(request)
            else:
                rule = getattr(request, "url_rule", None)
                route_key = rule.rule if rule is not None else request.path
                key = f"{get_client_ip(request)}:{route_key}"

            try:
                limiter = get_rate_limiter()
                allowed, info = await limiter.is_allowed(key, eff_limit, eff_window)
            except Exception as e:
                print(f"[RateLimit] Unexpected error checking rate limit: {type(e).__name__}: {e}. Failing open.")
                allowed = True
                info = {"remaining": eff_limit, "reset": int(time.time()) + eff_window, "limit": eff_limit}

            # Add rate limit headers
            from quart import g

            g.rate_limit_info = info

            if not allowed:
                retry_after = info.get("retry_after", 1)
                resp = Response(f"Rate limit exceeded. Try again in {retry_after} seconds.", status=429)
                resp.headers["Retry-After"] = str(max(retry_after, 0))
                return resp

            return await f(*args, **kwargs)

        return wrapped

    return decorator


async def add_rate_limit_headers(response):
    """Add rate limit headers to response."""
    if not appconf["rate_limit"]["enabled"]:
        return response
    from quart import g

    if hasattr(g, "rate_limit_info"):
        info = g.rate_limit_info
        response.headers["X-RateLimit-Limit"] = str(info["limit"])
        response.headers["X-RateLimit-Remaining"] = str(info["remaining"])
        response.headers["X-RateLimit-Reset"] = str(info["reset"])
    return response


# Predefined rate limit configs for different endpoint types
RATE_LIMITS = {
    name: {
        "profile": name,
        "limit": resolve_rate_limit(name, defaults["limit"], defaults["window"])[0],
        "window": resolve_rate_limit(name, defaults["limit"], defaults["window"])[1],
    }
    for name, defaults in _DEFAULT_RATE_LIMITS.items()
}
