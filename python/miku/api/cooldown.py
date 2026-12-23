# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Process-local risk-control cooldown tracking with single-flight half-open probes."""

from __future__ import annotations

import hashlib
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

SURFACE_ACC_INFO = "/x/space/wbi/acc/info"
SURFACE_ARC_SEARCH = "/x/space/wbi/arc/search"
SURFACE_APP_CURSOR = "/x/v2/space/archive/cursor"
SURFACE_REPLY_WBI_MAIN = "/x/v2/reply/wbi/main"

DEFAULT_BASE_COOLDOWN = 60.0
DEFAULT_MAX_COOLDOWN = 900.0
DEFAULT_JITTER_MIN = 0.85
DEFAULT_JITTER_MAX = 1.0
DEFAULT_MAX_ENTRIES = 256


def credential_scope_key(credential) -> str:
    """Derive a non-secret scope key distinguishing anonymous vs authenticated credentials."""
    if credential is None:
        return "anon"
    sessdata = getattr(credential, "sessdata", None) or ""
    dedeuserid = getattr(credential, "dedeuserid", None) or ""
    bili_jct = getattr(credential, "bili_jct", None) or ""
    proxy = getattr(credential, "proxy", None) or ""
    if not (sessdata or dedeuserid or bili_jct or proxy):
        return "anon"
    material = f"{sessdata}\x00{dedeuserid}\x00{bili_jct}\x00{proxy}".encode()
    digest = hashlib.sha256(material).hexdigest()[:16]
    return f"auth:{digest}"


@dataclass
class _CooldownState:
    failures: int = 0
    cooldown_until: float = 0.0
    probe_in_flight: bool = False
    updated_at: float = 0.0


class CooldownLease:
    """Lease representing an allowed primary-endpoint call or half-open probe."""

    __slots__ = ("_tracker", "_key", "is_probe", "_finalized")

    def __init__(self, tracker: RiskCooldownTracker, key: tuple[str, str], *, is_probe: bool) -> None:
        self._tracker = tracker
        self._key = key
        self.is_probe = is_probe
        self._finalized = False

    def record_success(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        self._tracker._record_success(self._key)

    def record_failure(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        self._tracker._record_failure(self._key, is_probe=self.is_probe)

    def release(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        if self.is_probe:
            self._tracker._release_probe(self._key)


class RiskCooldownTracker:
    """Process-local cooldown tracker keyed by (surface, credential_scope)."""

    def __init__(
        self,
        *,
        base_cooldown: float = DEFAULT_BASE_COOLDOWN,
        max_cooldown: float = DEFAULT_MAX_COOLDOWN,
        jitter_min: float = DEFAULT_JITTER_MIN,
        jitter_max: float = DEFAULT_JITTER_MAX,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
        rng: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._base_cooldown = base_cooldown
        self._max_cooldown = max_cooldown
        self._jitter_min = jitter_min
        self._jitter_max = jitter_max
        self._max_entries = max_entries
        self._clock = clock
        self._rng = rng
        self._states: dict[tuple[str, str], _CooldownState] = {}
        self._lock = threading.Lock()

    def acquire(self, surface: str, credential=None) -> CooldownLease | None:
        """Return a lease if the surface may be called, or None to bypass to fallback."""
        key = (surface, credential_scope_key(credential))
        now = self._clock()
        with self._lock:
            state = self._states.get(key)
            if state is None:
                return CooldownLease(self, key, is_probe=False)
            if now < state.cooldown_until:
                return None
            if state.probe_in_flight:
                return None
            state.probe_in_flight = True
            state.updated_at = now
            return CooldownLease(self, key, is_probe=True)

    def record_failure(self, surface: str, credential=None, *, is_probe: bool = False) -> None:
        """Directly record a risk-control failure for (surface, credential)."""
        key = (surface, credential_scope_key(credential))
        self._record_failure(key, is_probe=is_probe)

    def is_cooling_down(self, surface: str, credential=None) -> bool:
        """Return True when (surface, credential) is currently within its cooldown window."""
        key = (surface, credential_scope_key(credential))
        now = self._clock()
        with self._lock:
            state = self._states.get(key)
            return state is not None and now < state.cooldown_until

    def reset(self) -> None:
        """Clear all tracked cooldown states."""
        with self._lock:
            self._states.clear()

    def _compute_duration(self, failures: int) -> float:
        raw = min(self._base_cooldown * (2 ** max(failures - 1, 0)), self._max_cooldown)
        jitter = self._rng(self._jitter_min, self._jitter_max)
        return max(0.0, min(raw * jitter, self._max_cooldown))

    def _evict_locked(self, now: float) -> None:
        expired = [k for k, st in self._states.items() if now >= st.cooldown_until and not st.probe_in_flight]
        for k in expired:
            self._states.pop(k, None)
        if len(self._states) < self._max_entries:
            return
        candidates = [k for k, st in self._states.items() if not st.probe_in_flight] or list(self._states)
        oldest = min(candidates, key=lambda k: self._states[k].updated_at)
        self._states.pop(oldest, None)

    def _record_success(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._states.pop(key, None)

    def _record_failure(self, key: tuple[str, str], *, is_probe: bool) -> None:
        now = self._clock()
        with self._lock:
            state = self._states.get(key)
            if state is None:
                if len(self._states) >= self._max_entries:
                    self._evict_locked(now)
                state = _CooldownState()
                self._states[key] = state
                state.failures = 1
                state.cooldown_until = now + self._compute_duration(state.failures)
                state.probe_in_flight = False
                state.updated_at = now
                return
            if not is_probe and now < state.cooldown_until:
                return
            state.failures += 1
            state.cooldown_until = now + self._compute_duration(state.failures)
            state.probe_in_flight = False
            state.updated_at = now

    def _release_probe(self, key: tuple[str, str]) -> None:
        with self._lock:
            state = self._states.get(key)
            if state is not None:
                state.probe_in_flight = False
