# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import inspect
import re
import time
import zlib
from collections.abc import Mapping
from urllib.parse import parse_qs, quote, urlparse

from quart import Blueprint

from miku import state as shared
from miku.api.bvid import is_valid_vid
from miku.core.coercion import clamp_int
from miku.core.config import parse_bool
from miku.core.dns_cache import (
    BILIBILI_AKAMAI_HOSTS,
    UNSET_PROXY,
    is_allowed_url_host,
    is_safe_public_url,
    resolve_safe_public_ips,
)
from miku.media.cdn import (
    is_akamai_cdn_url,
    is_dead_bilivideo_host,
    is_mcdn_url,
    synthesize_bilivideo_mirrors,
)
from miku.media.stream import CdnConnectError, CdnProtocolError, CdnTimeoutError
from miku.state import TicketManager, appconf

dash_proxy_bp = Blueprint("dash_proxy", __name__)

DASH_CACHE_TTL = 1800
DASH_PGC_CTX_TTL = 21600
DASH_FETCH_TIMEOUT = 8.0

# Per-attempt deadline for reaching a DASH CDN URL (connect + request +
# response headers). Healthy edges answer in well under a second; a stalled
# edge must fail over to a backup URL instead of hanging. Kept at 5s (not
# lower): WARP SOCKS5 + TLS handshakes under load need headroom, and each
# "stalled" line below is this many seconds of pure zero-progress waste.
DASH_ATTEMPT_TIMEOUT = 5.0

# Mid-body watchdog for DASH track proxying. The handshake deadline above only
# covers connect + request + response headers; some edges answer headers in ms
# and then tarpit the body (~100 KB/s on a sick cache object), which used to
# hang until dash.js abandoned the request (bare 500s, no failover). Past
# DASH_BODY_GRACE seconds, a cumulative average under DASH_BODY_FLOOR_KBPS
# aborts the edge and retries the remaining Range on the next mirror.
# The floor sits well above tarpit speeds but far below healthy edge
# throughput, so sick mirrors fail over long before dash.js' fragment timeout
# fires (see player.js) instead of burning all of its retries on one edge.
DASH_BODY_GRACE = 3.0
DASH_BODY_FLOOR_KBPS = 100

# Playback fail-fast budgets. dash.js abandons slow fragments itself (~7s,
# proven live) and retries up to 5x with ABR downshift — so the proxy must
# fail a fragment fast instead of heroically churning mirrors for longer
# than the client waits (abandoned work + spins). Downloads keep the patient
# 8s/all-mirror budgets: no client intelligence there, the server must
# succeed.
DASH_PLAYBACK_ATTEMPT_TIMEOUT = 4.0
# Budget for *starting* further mirrors within one fragment — a time budget,
# not a mirror count. A refusing/resetting edge fails in ~100ms, so a bad
# primary no longer costs a mirror slot: the sweep walks every candidate the
# payload offers. A stalled edge spends its 4s handshake instead, and only
# the mandatory failover pair is still attempted after that — beyond them the
# sweep continues solely inside this budget, so it cannot stack timeouts past
# the client's abandonment window.
DASH_PLAYBACK_MIRROR_BUDGET = 3.0
# Always attempted regardless of the budget: after a stalled primary the
# player still deserves one real failover, and a fast second edge usually
# finishes well inside dash.js' abandonment window.
DASH_PLAYBACK_MIN_MIRRORS = 2

# Same-mirror resume budget per playback request. When the cutting mirror
# just served bytes but every remaining mirror is range-shy at the resume
# offset (certain 416), re-requesting the remainder on the SAME mirror banks
# more bytes instead of burning the slot on a doomed one. Strictly bounded:
# each resume re-handshakes, and deeper loops outlive client patience.
_SAME_MIRROR_MAX_RESUMES = 2

# Idle-stall trip for response bodies: no bytes at all for this long means a
# wedged edge (the cumulative-average watchdog above can't see pure idleness
# — a 7s stall followed by a dribble reads as merely "slow"). Shared by
# playback and downloads; both resume byte-exact, so tripping early only
# costs a handshake.
DASH_BODY_IDLE_TIMEOUT = 5.0

DASH_HEDGE_DELAY_SEC = 0.35
DASH_OVERLAP_VERIFY_BYTES = 16 * 1024
DASH_WARMUP_CACHE_MAX_BYTES = 32 * 1024 * 1024
DASH_WARMUP_TTL_SEC = 120.0
DASH_WARMUP_MAX_HEADER_BYTES = 64 * 1024
DASH_WARMUP_MAX_SEGMENT_BYTES = 4 * 1024 * 1024
DASH_WARMUP_MAX_CONCURRENT = 4

# Anti-abuse bounds for the DASH playback proxy (/proxy/dash/...).
# Every representation in generate_vod_mpd uses SegmentBase (indexRange +
# Initialization), so dash.js exclusively requests explicit bounded byte
# ranges (init, sidx, and ~4-5s subsegments). Rejecting missing/open-ended
# Range headers and spans above 32 MiB stops MPD-scraping crawlers from
# triggering simultaneous full-track downloads across all renditions.
DASH_MAX_FRAGMENT_BYTES = 32 * 1024 * 1024
DASH_MAX_CONCURRENT_PER_IP = 8
_BYTE_RANGE_RE = re.compile(r"^bytes=(\d+)-(\d*)$", re.IGNORECASE)


def _parse_byte_range(range_header: str | None) -> tuple[int, int | None] | None:
    if not range_header:
        return None
    m = _BYTE_RANGE_RE.match(str(range_header).strip())
    if not m:
        return None
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else None
    if end is not None and end < start:
        return None
    return start, end


def _parse_bounded_dash_range(
    range_header: str | None, max_span: int = DASH_MAX_FRAGMENT_BYTES
) -> tuple[int, int] | None:
    """Parse and validate a bounded ``Range: bytes=<start>-<end>`` header.

    Returns ``(start, end)`` when both offsets are explicit non-negative
    integers with ``start <= end`` and ``end - start + 1 <= max_span``,
    else ``None``.
    """
    parsed = _parse_byte_range(range_header)
    if parsed is None:
        return None
    start, end = parsed
    if end is None or (end - start + 1) > max_span:
        return None
    return start, end


# Raw CDN domains allowed through the DASH track proxy.
_ALLOWED_DASH_DOMAINS = [
    ".hdslb.com",
    ".biliimg.com",
    ".bilivideo.com",
    ".bilivideo.cn",
    ".bilibili.com",
    ".acgvideo.com",
    *BILIBILI_AKAMAI_HOSTS,
    ".mountaintoys.cn",
]


# Probed Bilibili DASH playback CDNs (2026-11-15, Range 0-262143 on signed .m4s):
_HK_TW_DASH_CDNS = (
    "cn-hk-eq-01-03.bilivideo.com",
    "cn-hk-eq-01-05.bilivideo.com",
)

_OVERSEAS_DIRECT_DASH_CDNS = (
    "upos-sz-mirrorcosov.bilivideo.com",
    "upos-sz-mirror08h.bilivideo.com",
)

_OVERSEAS_GLOBAL_DASH_CDNS = _OVERSEAS_DIRECT_DASH_CDNS

_MAINLAND_DASH_CDNS = (
    "upos-sz-mirrorali.bilivideo.com",
    "upos-sz-mirrorcos.bilivideo.com",
    "upos-sz-mirrorbos.bilivideo.com",
    "upos-sz-estgcos.bilivideo.com",
    "upos-sz-mirrorhwb.bilivideo.com",
    "upos-tf-all-tx.bilivideo.com",
    "upos-tf-all-hw.bilivideo.com",
    "cn-sdjn-fx-01-01.bilivideo.com",
    "cn-hbwh-fx-01-01.bilivideo.com",
    "cn-bj-fx-01-04.bilivideo.com",
    "cn-sccd-fx-01-01.bilivideo.com",
    "cn-fjfz-fx-01-01.bilivideo.com",
    "cn-gddg-ct-01-10.bilivideo.com",
    "cn-tj-cu-01-02.bilivideo.com",
    "cn-hbwh-cm-01-01.bilivideo.com",
    "cn-hncs-fx-01-01.bilivideo.com",
    "cn-sxxa-ct-03-02.bilivideo.com",
    "upos-sz-mirrorcoso1.bilivideo.com",
    "upos-sz-mirror08ct.bilivideo.com",
    "upos-sz-mirrorbd.bilivideo.com",
)

_TIER1_DASH_CDNS = (
    "cn-hk-eq-01-03.bilivideo.com",
    "upos-sz-mirrorcosov.bilivideo.com",
    "upos-sz-mirror08h.bilivideo.com",
    "cn-hk-eq-01-05.bilivideo.com",
)

_AUTO_TIER1_DASH_CDNS = (
    *_TIER1_DASH_CDNS,
    "upos-sz-mirrorali.bilivideo.com",
    "upos-sz-mirrorcos.bilivideo.com",
    "upos-sz-mirrorbos.bilivideo.com",
    "upos-sz-estgcos.bilivideo.com",
    "upos-sz-mirrorhwb.bilivideo.com",
    "upos-tf-all-tx.bilivideo.com",
    "cn-sdjn-fx-01-01.bilivideo.com",
    "cn-hbwh-fx-01-01.bilivideo.com",
    "cn-bj-fx-01-04.bilivideo.com",
)

_AUTO_TIER1_SET = frozenset(_AUTO_TIER1_DASH_CDNS)

_DASH_HOST_POOLS: dict[str, str] = {
    "upos-sz-mirroraliov.bilivideo.com": "ali-ov",
    "upos-sz-mirroralibstar1.bilivideo.com": "ali-ov",
    "upos-sz-mirrorcosov.bilivideo.com": "tx-eo",
    "upos-sz-mirrorcosbstar.bilivideo.com": "tx-eo",
    "upos-sz-mirrorcf1ov.bilivideo.com": "cf-ov",
    "upos-sz-mirror08h.bilivideo.com": "hw-general",
    "upos-sz-mirror08c.bilivideo.com": "hw-general",
    "upos-sz-mirror08ct.bilivideo.com": "hw-general",
    "upos-sz-mirrorhw.bilivideo.com": "hw-general",
    "upos-sz-mirrorhwo1.bilivideo.com": "hw-general",
    "upos-sz-mirrorhwb.bilivideo.com": "hw-cold",
    "upos-sz-estghw.bilivideo.com": "hw-cold",
    "upos-tf-all-hw.bilivideo.com": "hw-tf",
    "upos-sz-mirrorali.bilivideo.com": "ali-cn",
    "upos-sz-mirroralib.bilivideo.com": "ali-cn",
    "upos-sz-mirrorali02.bilivideo.com": "ali-cn",
    "upos-sz-mirroralio1.bilivideo.com": "ali-cn",
    "upos-sz-mirrorcos.bilivideo.com": "tx-cdn",
    "upos-sz-mirrorcoso1.bilivideo.com": "tx-cdn",
    "upos-sz-mirrorcosb.bilivideo.com": "tx-cold",
    "upos-sz-estgcos.bilivideo.com": "tx-cos",
    "upos-tf-all-tx.bilivideo.com": "tx-tf",
    "upos-sz-mirrorbos.bilivideo.com": "bd-bos",
    "upos-sz-mirrorbd.bilivideo.com": "bd-bos",
    "upos-sz-302kodo.bilivideo.com": "qiniu-kodo",
    "upos-hz-mirrorakam.akamaized.net": "akamai",
}


def _dash_host_pool(host: str | None) -> str:
    h = (host or "").strip().lower()
    if not h:
        return ""
    mapped = _DASH_HOST_POOLS.get(h)
    if mapped is not None:
        return mapped
    if h.endswith(".akamaized.net"):
        return "akamai"
    short = h.split(".", 1)[0]
    if short.startswith(("cn-", "ec-")):
        parts = short.split("-")
        return "-".join(parts[:4]) if len(parts) >= 4 else short
    return h


def _interleave_by_pool(urls: list[str], *, max_per_pool: int | None = None) -> list[str]:
    if len(urls) <= 1 and max_per_pool is None:
        return list(urls)
    buckets: dict[str, list[str]] = {}
    for url in urls:
        pool = _dash_host_pool(urlparse(url).hostname)
        bucket = buckets.setdefault(pool, [])
        if max_per_pool is not None and len(bucket) >= max_per_pool:
            continue
        bucket.append(url)
    ordered: list[str] = []
    idx = 0
    while True:
        added = False
        for bucket in buckets.values():
            if idx < len(bucket):
                ordered.append(bucket[idx])
                added = True
        if not added:
            break
        idx += 1
    return ordered


_DASH_CDN_PRESETS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "overseas_hk_tw": (
        _TIER1_DASH_CDNS,
        _MAINLAND_DASH_CDNS,
    ),
    "overseas": (
        _OVERSEAS_GLOBAL_DASH_CDNS,
        (*_HK_TW_DASH_CDNS, *_MAINLAND_DASH_CDNS),
    ),
    "hk_tw": (
        (
            *_HK_TW_DASH_CDNS,
            "upos-sz-mirrorcosov.bilivideo.com",
            "upos-sz-mirror08h.bilivideo.com",
        ),
        _MAINLAND_DASH_CDNS,
    ),
    "mainland": (
        _MAINLAND_DASH_CDNS,
        (*_HK_TW_DASH_CDNS, *_OVERSEAS_GLOBAL_DASH_CDNS),
    ),
    "auto": (
        _AUTO_TIER1_DASH_CDNS,
        tuple(h for h in _MAINLAND_DASH_CDNS if h not in _AUTO_TIER1_SET),
    ),
    "none": ((), ()),
}

_DASH_CDN_REGION_ALIASES: dict[str, str] = {
    "oversea_hk_tw": "overseas_hk_tw",
    "overseas+hk_tw": "overseas_hk_tw",
    "oversea+hk_tw": "overseas_hk_tw",
    "oversea": "overseas",
    "cn": "mainland",
    "off": "none",
}

# Host-locked stream memory: some playurl signatures (e.g. os=cosovbv) reject
# host-rewriting with 403. Lock a signature only when the original playurl URL
# succeeds after >= _HOST_LOCK_MIN_REWRITE_403 distinct synthesized hosts 403,
# so a single bad mirror only cools down that host.
_HOST_LOCK_TTL = 1800.0
_HOST_LOCK_MAX = 256
_HOST_LOCK_MIN_REWRITE_403 = 2
_host_locked_os: dict[str, float] = {}  # lock_key -> expire_monotonic


def _host_lock_key(url: str) -> str:
    try:
        parsed = urlparse(url)
        os_vals = parse_qs(parsed.query).get("os")
        if os_vals and os_vals[0]:
            return os_vals[0]
        return parsed.path or ""
    except Exception:
        return ""


def _is_host_lock_key_active(key: str) -> bool:
    if not key or not _host_locked_os:
        return False
    exp = _host_locked_os.get(key)
    if exp is None:
        return False
    if time.monotonic() >= exp:
        _host_locked_os.pop(key, None)
        return False
    return True


def _is_host_locked_url(url: str) -> bool:
    if not url or not _host_locked_os:
        return False
    return _is_host_lock_key_active(_host_lock_key(url))


def _note_host_locked(url: str):
    key = _host_lock_key(url)
    if not key:
        return
    now = time.monotonic()
    _host_locked_os[key] = now + _HOST_LOCK_TTL
    if len(_host_locked_os) > _HOST_LOCK_MAX:
        for k in [k for k, exp in _host_locked_os.items() if exp <= now]:
            del _host_locked_os[k]


def _normalize_cdn_region(raw: str | None) -> str:
    key = (raw or "").strip().lower().replace("-", "_").replace(" ", "")
    key = _DASH_CDN_REGION_ALIASES.get(key, key)
    return key if key in _DASH_CDN_PRESETS else "overseas_hk_tw"


def _validated_custom_cdn_mirrors(raw) -> tuple[str, ...]:
    if not raw:
        return ()
    items = raw.split(",") if isinstance(raw, str) else raw
    if not isinstance(items, (list, tuple, set)):
        return ()
    hosts: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            continue
        candidate = item.strip().lower()
        if not candidate:
            continue
        if "://" in candidate:
            try:
                candidate = (urlparse(candidate).hostname or "").lower()
            except ValueError:
                continue
        else:
            candidate = candidate.split("/", 1)[0].split(":", 1)[0]
        if not candidate or candidate in seen:
            continue
        if is_allowed_url_host(f"https://{candidate}/", _ALLOWED_DASH_DOMAINS) is None:
            continue
        seen.add(candidate)
        hosts.append(candidate)
    return tuple(hosts)


def _get_dash_conf() -> dict:
    dash_conf = appconf.get("dash") if isinstance(appconf, dict) else None
    return dash_conf if isinstance(dash_conf, dict) else {}


def _get_dash_cdn_region() -> str:
    return _normalize_cdn_region(_get_dash_conf().get("cdn_region"))


def _get_dash_cdn_config_snapshot() -> tuple[str, tuple[str, ...]]:
    dash_conf = _get_dash_conf()
    region = _normalize_cdn_region(dash_conf.get("cdn_region"))
    if region == "none":
        return region, ()
    raw = dash_conf.get("custom_cdn_mirrors")
    if not raw:
        return region, ()
    if isinstance(raw, str):
        return region, (raw,)
    if isinstance(raw, (list, tuple)):
        return region, tuple(item for item in raw if isinstance(item, str))
    if isinstance(raw, set):
        return region, tuple(sorted(item for item in raw if isinstance(item, str)))
    return region, ()


def _get_dash_hedge_delay() -> float:
    default_ms = int(DASH_HEDGE_DELAY_SEC * 1000)
    ms = clamp_int(_get_dash_conf().get("hedge_delay_ms"), default_ms, min_value=0, max_value=60_000)
    return ms / 1000.0


def _get_dash_overlap_verify_bytes() -> int:
    return clamp_int(
        _get_dash_conf().get("overlap_verify_bytes"),
        DASH_OVERLAP_VERIFY_BYTES,
        min_value=0,
        max_value=256 * 1024,
    )


def _get_dash_warmup_enabled() -> bool:
    return parse_bool(_get_dash_conf().get("warmup_enabled"), True)


def _get_dash_warmup_cache_bytes() -> int:
    default_mb = DASH_WARMUP_CACHE_MAX_BYTES // (1024 * 1024)
    mb = clamp_int(_get_dash_conf().get("warmup_cache_mb"), default_mb, min_value=0)
    return mb * 1024 * 1024


def _get_dash_warmup_max_concurrent() -> int:
    return clamp_int(
        _get_dash_conf().get("warmup_max_concurrent"),
        DASH_WARMUP_MAX_CONCURRENT,
        min_value=1,
        max_value=16,
    )


def _get_dash_cdn_tiers() -> tuple[tuple[str, ...], tuple[str, ...]]:
    dash_conf = _get_dash_conf()
    region = _normalize_cdn_region(dash_conf.get("cdn_region"))
    if region == "none":
        return (), ()
    preset_t1, preset_t2 = _DASH_CDN_PRESETS[region]
    custom = _validated_custom_cdn_mirrors(dash_conf.get("custom_cdn_mirrors"))
    if not custom:
        return preset_t1, preset_t2
    custom_set = frozenset(custom)
    tier1 = (*custom, *(h for h in preset_t1 if h not in custom_set))
    tier2 = tuple(h for h in preset_t2 if h not in custom_set)
    return tier1, tier2


def _is_tier2_dash_url(url: str, *, tier2_hosts: tuple[str, ...] | frozenset[str] | None = None) -> bool:
    tier2 = _get_dash_cdn_tiers()[1] if tier2_hosts is None else tier2_hosts
    return (urlparse(url).hostname or "").lower() in tier2


def _is_dead_dash_url(url: str) -> bool:
    return is_dead_bilivideo_host(urlparse(url).hostname)


def _synthesize_dash_mirrors(url: str) -> tuple[list[str], list[str]]:
    """Generate Tier 1 and Tier 2 mirror URLs from a rewritable bilivideo URL."""
    if not url or _is_host_locked_url(url):
        return [], []
    tier1_hosts, tier2_hosts = _get_dash_cdn_tiers()
    return (
        synthesize_bilivideo_mirrors(url, tier1_hosts),
        synthesize_bilivideo_mirrors(url, tier2_hosts),
    )


def _shard_dash_urls(urls: list[str], seed_url: str) -> list[str]:
    """Deterministically rotate Tier 1 mirrors per track path so tracks spread load
    across fast edges while staying sticky to preserve keep-alive socket reuse."""
    if len(urls) <= 1:
        return list(urls)
    path = urlparse(seed_url).path or seed_url
    idx = zlib.crc32(path.encode("utf-8")) % len(urls)
    return urls[idx:] + urls[:idx]


def _is_direct_cdn_url(url: str) -> bool:
    """Detect direct high-speed Bilibili CDN nodes (e.g. *.bilivideo.com, *.acgvideo.com)."""
    if not url or is_mcdn_url(url):
        return False
    parsed = urlparse(url)
    h = (parsed.hostname or "").lower()
    return (
        h.endswith(".bilivideo.com")
        or h.endswith(".bilivideo.cn")
        or h.endswith(".bilibili.com")
        or h.endswith(".acgvideo.com")
    )


def _is_tier1_direct_dash_url(url: str, *, region: str | None = None) -> bool:
    """Detect URLs eligible for Tier 1 direct candidate ranking."""
    if _is_direct_cdn_url(url):
        return True
    active_region = _get_dash_cdn_region() if region is None else region
    return active_region != "mainland" and is_akamai_cdn_url(url)


def _pick_stable_dash_url(primary: str | None, backups) -> str | None:
    """Prefer a direct high-speed CDN URL, then non-M-CDN (PipePipe ``pickStableStreamUrl``).

    Prefers direct Bilibili CDNs; falls back to non-M-CDN; falls back to primary.
    """
    if primary and _is_direct_cdn_url(primary):
        return primary
    for cand in backups or []:
        if isinstance(cand, str) and cand and _is_direct_cdn_url(cand):
            return cand
    if primary and not is_mcdn_url(primary):
        return primary
    for cand in backups or []:
        if isinstance(cand, str) and cand and not is_mcdn_url(cand):
            return cand
    return primary


def _is_safe_dash_url(url: str) -> bool:
    return is_allowed_url_host(url, _ALLOWED_DASH_DOMAINS) is not None


async def _is_safe_dash_url_async(url: str, *, proxy_url: object = UNSET_PROXY) -> bool:
    """Full DASH URL check: domain allowlist + private-IP DNS reject.

    Mirrors ``proxy.is_safe_proxy_url`` so the DASH track proxy, muxed
    downloads, and background jobs enforce the same SSRF bar as the
    progressive ``/proxy/video/`` path (L1). The sync
    :func:`_is_safe_dash_url` above stays as a fast pre-filter for
    candidate lists; call this before connecting/fetching.
    """
    from miku.services.network import Network

    effective_proxy = Network.get_media_proxy() if proxy_url is UNSET_PROXY else proxy_url
    return await is_safe_public_url(
        url,
        _ALLOWED_DASH_DOMAINS,
        use_dns_cache=True,
        resolve_dns=not bool(effective_proxy),
    )


async def _resolve_safe_dash_ips(
    url: str,
    *,
    proxy_url: object = UNSET_PROXY,
) -> tuple[str, tuple[str, ...]] | None:
    from miku.services.network import Network

    effective_proxy = Network.get_media_proxy() if proxy_url is UNSET_PROXY else proxy_url
    return await resolve_safe_public_ips(
        url,
        _ALLOWED_DASH_DOMAINS,
        use_dns_cache=True,
        resolve_dns=not bool(effective_proxy),
    )


# Bilibili video IDs for Content-Disposition filenames (M2). Quart route
# params allow `"`, `;`, CR/LF-encoded chars that would break out of the
# quoted filename and inject response headers (CWE-113). Validate strictly
# and sanitize defensively at emission.
def _is_valid_vid(vid: str) -> bool:
    return is_valid_vid(vid)


def _safe_vid(vid: str) -> str:
    """Strip anything outside ``[A-Za-z0-9_-]`` for safe header embedding."""
    return "".join(c for c in (vid or "") if c.isalnum() or c in ("_", "-"))[:64]


def _safe_download_filename(vid: str, idx: int, qn: int, ext: str = ".mp4") -> str:
    try:
        idx = int(idx)
    except TypeError, ValueError:
        idx = 0
    try:
        qn = int(qn)
    except TypeError, ValueError:
        qn = 0
    ext = ext if ext in (".mp4", ".mkv", ".flv", ".m4a", ".flac") else ".mp4"
    prefix = "a" if ext in (".m4a", ".flac") else "p"
    return f"{_safe_vid(vid) or 'video'}_{idx}_{prefix}{qn}{ext}"


_UNSAFE_FILENAME_CHARS_RE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]+')
_ASCII_SAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def _sanitize_download_title(title: str | None) -> str:
    if not title or not isinstance(title, str):
        return ""
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub(" ", title)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    return cleaned[:120].strip(" ._-")


def _build_content_disposition(vid: str, idx: int, qn: int, *, ext: str = ".mp4", title: str | None = None) -> str:
    ext = ext if ext in (".mp4", ".mkv", ".flv", ".m4a", ".flac") else ".mp4"
    default_ascii = _safe_download_filename(vid, idx, qn, ext=ext)
    clean_title = _sanitize_download_title(title)
    if not clean_title:
        return f'attachment; filename="{default_ascii}"'
    unicode_name = f"{clean_title}{ext}"
    ascii_stem = re.sub(r"\s+", " ", _ASCII_SAFE_CHARS_RE.sub("", clean_title)).strip(" ._-")[:100].strip(" ._-")
    if ascii_stem and any(ch.isalnum() for ch in ascii_stem):
        ascii_fallback = f"{ascii_stem}{ext}"
    else:
        ascii_fallback = default_ascii
    encoded = quote(unicode_name, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


async def _extract_ep_id(vi) -> str | None:
    """Best-effort extraction of a PGC ``ep_id`` from the video redirect URL."""
    try:
        get_info_cached = getattr(vi, "get_info_cached", None)
        if inspect.iscoroutinefunction(get_info_cached):
            info = await get_info_cached()
        else:
            info = await vi.get_info()
        redirect_url = info.get("redirect_url", "") or ""
        if redirect_url:
            m = re.search(r"ep(\d+)", redirect_url)
            if m:
                return m.group(1)
    except Exception:
        pass
    return None


_FREE_DOWNLOAD_MAX_QN = 80

# Fallback per-track download size cap (MB) when the hoster did not configure one.
_DEFAULT_MAX_DOWNLOAD_MB = 1024


def _max_download_size_mb() -> int:
    """Hoster-configured per-track download cap in MB (``[site] max_download_size_mb``)."""
    return clamp_int(appconf["site"].get("max_download_size_mb"), _DEFAULT_MAX_DOWNLOAD_MB, min_value=1)


def _max_download_track_bytes() -> int:
    """Hoster-configured per-track download cap in bytes."""
    return _max_download_size_mb() * 1024 * 1024


# Sentinel returned by _download_track_to_file when a job cancel was observed.
_DOWNLOAD_CANCELLED = -3

# Resume-with-backoff when the CDN/WARP tunnel cuts a track download mid-body
# ("Upstream connection closed prematurely", connection resets, read timeouts).
# Retries are UNBOUNDED (a download never gives up unless the user cancels);
# backoff delays plateau at the last entry (16s) so a troubled download waits
# patiently instead of hammering.
_TRACK_DOWNLOAD_RETRY_DELAYS = (2.0, 4.0, 8.0, 12.0, 16.0)
_RETRYABLE_TRACK_ERRORS = (
    CdnConnectError,
    CdnProtocolError,
    CdnTimeoutError,
    TimeoutError,
    OSError,  # covers ConnectionResetError / BrokenPipeError
)


class _JobCancelled(Exception):
    """Raised when a download job is cancelled mid-flight."""


class _TrackCut(Exception):
    """Internal control flow: connection cut mid-attempt, carries partial progress."""

    def __init__(self, total: int, file_obj, cause: Exception):
        super().__init__(str(cause))
        self.total = total
        self.file_obj = file_obj
        self.cause = cause


_CUT_ERRORS = (_TrackCut, *_RETRYABLE_TRACK_ERRORS)


async def _build_dash_cdn_headers() -> dict:
    """CDN header set for DASH track requests (proxy + download).

    Bilibili's .bilivideo.com DASH CDN returns 403 when the request carries the
    Android app User-Agent (used for the API layer) — the CDN only serves DASH
    tracks to a web-browser UA. So build on the shared CDN base (web UA +
    Referer/Origin), NOT the android get_common_headers() set.
    """
    from miku.core.fingerprints import get_cdn_headers

    headers = get_cdn_headers(referer=appconf["bili"].get("referer", "https://www.bilibili.com"))
    return await TicketManager.attach_cdn_headers(headers, shared.appcred)


_CONTENT_RANGE_RE = re.compile(r"bytes\s+(\d+)-(\d+)(?:/(\d+|\*))?")
_RANGE_NOT_SATISFIABLE_RE = re.compile(r"bytes\s+\*/(\d+)")


def _shift_dash_range(orig_range: str | None, yielded: int) -> str | None:
    """Remaining Range after ``yielded`` bytes were already sent downstream.

    Returns None when nothing was sent yet (keep the original request shape).
    The byte sequence stays contiguous across mirror switches, so the retry is
    invisible to the player: response headers were already emitted from the
    first attempt.
    """
    return _shift_dash_range_with_overlap(orig_range, yielded, 0)[0]


def _shift_dash_range_with_overlap(orig_range: str | None, yielded: int, overlap: int) -> tuple[str | None, int]:
    if not yielded:
        return None, 0
    clamped_overlap = max(0, min(overlap, yielded))
    parsed = _parse_byte_range(orig_range)
    if parsed is None:
        req_start = yielded - clamped_overlap
        return f"bytes={req_start}-", clamped_overlap
    orig_start, orig_end = parsed
    new_start = orig_start + yielded
    if orig_end is not None and new_start > orig_end:
        return None, 0
    actual_overlap = min(clamped_overlap, new_start)
    req_start = new_start - actual_overlap
    end_raw = "" if orig_end is None else str(orig_end)
    return f"bytes={req_start}-{end_raw}", actual_overlap


def _expected_resume_start(orig_range: str | None, yielded: int) -> int | None:
    """Expected Content-Range start after ``yielded`` bytes were sent.

    Returns None when the original request shape is unknown (failover keeps
    whatever the mirror returns).
    """
    parsed = _parse_byte_range(orig_range)
    if parsed is not None:
        return parsed[0] + yielded
    if not orig_range:
        return yielded
    return None


def _parse_content_range_full(cr: str | None) -> tuple[int | None, int | None, int | None]:
    """Parse ``Content-Range: bytes <start>-<end>/<total>`` into ints.

    Returns ``(start, end, total)`` with ``total`` None for ``*``/missing.
    Returns ``(None, None, None)`` when unparseable.
    """
    m = _CONTENT_RANGE_RE.match((cr or "").strip())
    if not m:
        return None, None, None
    try:
        start, end = int(m.group(1)), int(m.group(2))
    except TypeError, ValueError:
        return None, None, None
    total: int | None = None
    raw_total = m.group(3)
    if raw_total and raw_total != "*":
        try:
            total = int(raw_total)
        except TypeError, ValueError:
            total = None
    return start, end, total


def _parse_416_total(cr: str | None) -> int | None:
    """Parse ``Content-Range: bytes */<total>`` from a 416 response.

    Returns the total file size, or None when absent/unparseable. The
    generic ``_parse_content_range_full`` cannot handle the ``*/TOTAL``
    shape (no start-end span), so 416 handling needs its own parse.
    """
    m = _RANGE_NOT_SATISFIABLE_RE.match((cr or "").strip())
    if not m:
        return None
    try:
        return int(m.group(1))
    except TypeError, ValueError:
        return None


# Transport & edge health tracking: handshake stalls, connection/protocol
# errors, mid-body cuts, slow bodies, unusable responses, and 514/959 regional
# rejections. Uses strike-based escalating cooldowns (30s -> 120s -> 300s) so
# a single transient hiccup rotates within Tier 1 briefly while repeated failures
# stay out of rotation longer. Clean transfers decay strikes gradually and update
# passive EWMA throughput (bytes/sec) without extra probe traffic.
# Single worker, so a plain dict is fine.
_MIRROR_COOLDOWNS = (30.0, 120.0, 300.0)
_MIRROR_SICK_COOLDOWN = _MIRROR_COOLDOWNS[-1]
_MIRROR_403_COOLDOWN = 1800.0
_MIRROR_EWMA_ALPHA = 0.35
_MIRROR_EWMA_MIN_BYTES = 64 * 1024
_MIRROR_HEALTH_MAX = 1024
_MIRROR_TYPICAL_SEGMENT_BYTES = 512.0 * 1024
_MIRROR_UNKNOWN_LATENCY_MS = 600.0
_MIRROR_UNKNOWN_BPS = 400.0 * 1024
_MIRROR_UNKNOWN_EXPECTED_MS = (
    _MIRROR_UNKNOWN_LATENCY_MS + (_MIRROR_TYPICAL_SEGMENT_BYTES / _MIRROR_UNKNOWN_BPS) * 1000.0
)
_MIRROR_LATENCY_STALE_SEC = 90.0
_MIRROR_CALIBRATED_STALE_SEC = 1800.0
_MIRROR_THROUGHPUT_STALE_SEC = 1800.0
_MIRROR_FAILURE_PENALTY_MS = 15000.0
_MIRROR_PENALTY_DECAY_SEC = 120.0
_MIRROR_SLOW_EXPECTED_RATIO = 2.0
_mirror_health: dict[str, list] = {}
_mirror_latency: dict[str, list] = {}
_mirror_calibrated: dict[str, list] = {}
_mirror_throughput_ts: dict[str, float] = {}


def _evict_mirror_cache(
    cache: dict,
    *,
    now: float,
    stale_sec: float,
    ts_getter,
    on_evict=None,
) -> None:
    if len(cache) <= _MIRROR_HEALTH_MAX:
        return
    cutoff = now - stale_sec
    for h in [h for h, entry in cache.items() if ts_getter(entry) < cutoff]:
        del cache[h]
        if on_evict is not None:
            on_evict(h)
    if len(cache) > _MIRROR_HEALTH_MAX:
        overflow = len(cache) - _MIRROR_HEALTH_MAX
        for h, _ in sorted(cache.items(), key=lambda item: ts_getter(item[1]))[:overflow]:
            del cache[h]
            if on_evict is not None:
                on_evict(h)


def _note_mirror_calibrated(host: str | None, latency_ms: float):
    if not host or not latency_ms or latency_ms <= 0:
        return
    now = time.monotonic()
    _mirror_calibrated[host] = [float(latency_ms), now]
    _evict_mirror_cache(
        _mirror_calibrated,
        now=now,
        stale_sec=_MIRROR_CALIBRATED_STALE_SEC,
        ts_getter=lambda entry: entry[1],
    )


def _note_mirror_latency(host: str | None, latency_ms: float):
    if not host or not latency_ms or latency_ms <= 0:
        return
    now = time.monotonic()
    lat = float(latency_ms)
    l_entry = _mirror_latency.get(host)
    if l_entry is None:
        _mirror_latency[host] = [lat, now]
    else:
        l_entry[0] = l_entry[0] * (1.0 - _MIRROR_EWMA_ALPHA) + lat * _MIRROR_EWMA_ALPHA
        l_entry[1] = now
    _evict_mirror_cache(
        _mirror_latency,
        now=now,
        stale_sec=_MIRROR_LATENCY_STALE_SEC,
        ts_getter=lambda entry: entry[1],
    )


def _clear_mirror_ewma(host: str):
    entry = _mirror_health.get(host)
    if entry is None:
        return
    entry[3] = 0.0
    if entry[0] == 0:
        _mirror_health.pop(host, None)


def _note_mirror_throughput_ts(host: str, now: float):
    _mirror_throughput_ts[host] = now
    _evict_mirror_cache(
        _mirror_throughput_ts,
        now=now,
        stale_sec=_MIRROR_THROUGHPUT_STALE_SEC,
        ts_getter=lambda ts: ts,
        on_evict=_clear_mirror_ewma,
    )


def _note_mirror_ok(host: str | None, bytes_served: int = 0, elapsed_sec: float = 0.0, latency_ms: float = 0.0):
    """Decay strikes and update passive EWMA throughput and latency after a clean transfer."""
    if not host:
        return
    now = time.monotonic()
    entry = _mirror_health.get(host)
    bps = 0.0
    if bytes_served >= _MIRROR_EWMA_MIN_BYTES and elapsed_sec >= 0.01:
        bps = bytes_served / elapsed_sec
    if latency_ms and latency_ms > 0:
        _note_mirror_latency(host, latency_ms)
    if entry is None:
        if bps > 0:
            _mirror_health[host] = [0, 0.0, 0.0, bps]
            _note_mirror_throughput_ts(host, now)
        return
    if entry[0] > 0:
        entry[0] -= 1
    if entry[0] == 0:
        entry[1] = 0.0
        entry[2] = 0.0
    if bps > 0:
        entry[3] = (entry[3] * (1.0 - _MIRROR_EWMA_ALPHA) + bps * _MIRROR_EWMA_ALPHA) if entry[3] > 0 else bps
        _note_mirror_throughput_ts(host, now)
    if entry[0] == 0 and entry[3] <= 0:
        _mirror_health.pop(host, None)
        _mirror_throughput_ts.pop(host, None)


def _note_mirror_bad(host: str | None, *, cooldown: float | None = None):
    """Record a mirror failure with escalating cooldown (30s -> 120s -> 300s)."""
    if not host:
        return
    now = time.monotonic()
    entry = _mirror_health.get(host)
    if entry is None:
        strikes = 1
        dur = cooldown if cooldown is not None else _MIRROR_COOLDOWNS[0]
        _mirror_health[host] = [strikes, now + dur, now, 0.0]
    else:
        entry[0] += 1
        idx = min(entry[0] - 1, len(_MIRROR_COOLDOWNS) - 1)
        dur = cooldown if cooldown is not None else _MIRROR_COOLDOWNS[idx]
        entry[1] = max(entry[1], now + dur)
        entry[2] = now
    if len(_mirror_health) > _MIRROR_HEALTH_MAX:
        for h in [h for h, (st, until, _, ewma) in _mirror_health.items() if until <= now and st == 0 and ewma <= 0]:
            del _mirror_health[h]
            _mirror_throughput_ts.pop(h, None)
        if len(_mirror_health) > _MIRROR_HEALTH_MAX:
            for h in [h for h, (_, until, _, _) in _mirror_health.items() if until <= now]:
                del _mirror_health[h]
                _mirror_throughput_ts.pop(h, None)


def _mirror_cooldown_until(host: str) -> float:
    entry = _mirror_health.get(host)
    return entry[1] if entry is not None else 0.0


def _mirror_is_sick(host: str | None) -> bool:
    """True when a mirror is currently inside its failure cooldown window."""
    if not host:
        return False
    entry = _mirror_health.get(host)
    if entry is None or entry[0] <= 0:
        return False
    return time.monotonic() < entry[1]


def _mirror_expected_ms(host: str, *, now: float | None = None) -> float:
    entry = _mirror_health.get(host)
    l_entry = _mirror_latency.get(host)
    c_entry = _mirror_calibrated.get(host)
    if entry is None and l_entry is None and c_entry is None:
        return _MIRROR_UNKNOWN_EXPECTED_MS
    ts = time.monotonic() if now is None else now
    lat = _MIRROR_UNKNOWN_LATENCY_MS
    if l_entry is not None and l_entry[0] > 0 and (ts - l_entry[1]) <= _MIRROR_LATENCY_STALE_SEC:
        lat = float(l_entry[0])
    elif c_entry is not None and c_entry[0] > 0 and (ts - c_entry[1]) <= _MIRROR_CALIBRATED_STALE_SEC:
        lat = float(c_entry[0])
    bps = _MIRROR_UNKNOWN_BPS
    if entry is not None and entry[3] > 0:
        tp_ts = _mirror_throughput_ts.get(host)
        if tp_ts is not None and (ts - tp_ts) <= _MIRROR_THROUGHPUT_STALE_SEC:
            bps = float(entry[3])
    penalty = 0.0
    if entry is not None and entry[0] > 0 and entry[2] > 0:
        strikes = int(entry[0])
        age = max(0.0, ts - float(entry[2]))
        decay_window = _MIRROR_PENALTY_DECAY_SEC * (2 ** min(strikes - 1, 4))
        if age < decay_window:
            penalty = _MIRROR_FAILURE_PENALTY_MS * strikes * (1.0 - age / decay_window)
    return lat + (_MIRROR_TYPICAL_SEGMENT_BYTES / max(bps, 1.0)) * 1000.0 + penalty


def _is_fresh_calibrated(host: str, now: float) -> bool:
    c_entry = _mirror_calibrated.get(host)
    return c_entry is not None and c_entry[0] > 0 and (now - c_entry[1]) <= _MIRROR_CALIBRATED_STALE_SEC


def _order_urls_by_health(urls: list) -> list:
    """Healthy mirrors first (demoting slow/high-latency edges), sick mirrors last (earliest expiry first)."""
    if not urls:
        return []
    is_pairs = isinstance(urls[0], tuple)
    pairs = urls if is_pairs else [(u, urlparse(u).hostname or "") for u in urls]
    healthy, sick = [], []
    for item in pairs:
        (sick if _mirror_is_sick(item[1]) else healthy).append(item)
    sick.sort(key=lambda item: _mirror_cooldown_until(item[1]))
    if len(healthy) > 1:
        now = time.monotonic()
        scores = []
        measured_ms = []
        has_unknown = False
        for item in healthy:
            h = item[1]
            measured = h in _mirror_health or h in _mirror_latency or _is_fresh_calibrated(h, now)
            ms = _mirror_expected_ms(h, now=now) if measured else None
            scores.append((item, h, ms))
            if ms is not None:
                measured_ms.append(ms)
            else:
                has_unknown = True
        if measured_ms:
            best_ms = min(measured_ms)
            if has_unknown:
                best_ms = min(best_ms, _MIRROR_UNKNOWN_EXPECTED_MS)
            threshold = best_ms * _MIRROR_SLOW_EXPECTED_RATIO
            calibrated_fast, fast_or_unknown, slow_healthy = [], [], []
            for item, h, ms in scores:
                if ms is not None and ms > threshold:
                    slow_healthy.append((ms, item))
                elif ms is not None and _is_fresh_calibrated(h, now):
                    calibrated_fast.append(item)
                else:
                    fast_or_unknown.append(item)
            if calibrated_fast or slow_healthy:
                slow_healthy.sort(key=lambda pair: pair[0])
                healthy = calibrated_fast + fast_or_unknown + [item for _, item in slow_healthy]
    ordered = healthy + sick
    return ordered if is_pairs else [u for u, _ in ordered]


# Range-shy mirror memory: a 416 whose offset is NOT past EOF means the edge
# lacks that range (thin/cold cache on a big object — observed live: one edge
# 416s deep ranges of a 124MB audio object while reporting the full total),
# and it will 416 the same offset again. Remember the shallowest rejected
# offset per host (120s cooldown, same as sick memory) so later fragments
# try capable mirrors first instead of burning a failover slot on a doomed
# one. Offset granularity matters: shallow ranges on the same host still
# serve fine, so unlike sick-marking this never removes the mirror outright.
# Single worker, so a plain dict is fine.
_MIRROR_RANGE_SHY_COOLDOWN = 120.0
_mirror_range_shy: dict = {}  # host -> [shallowest_416_offset, last_monotonic]


def _note_mirror_range_shy(host: str | None, offset: int | None):
    """Record a mid-file 416 for ``host`` at ``offset``."""
    if not host or offset is None or offset < 0:
        return
    now = time.monotonic()
    entry = _mirror_range_shy.get(host)
    if entry is None or offset < entry[0]:
        _mirror_range_shy[host] = [offset, now]
    else:
        entry[1] = now
    if len(_mirror_range_shy) > _MIRROR_HEALTH_MAX:
        cutoff = now - _MIRROR_RANGE_SHY_COOLDOWN
        for h in [h for h, (_, last) in _mirror_range_shy.items() if last < cutoff]:
            del _mirror_range_shy[h]


def _mirror_range_shy_at(host: str | None, want: int | None) -> bool:
    """True when ``host`` recently 416'd at an offset covering ``want``."""
    if not host or want is None:
        return False
    entry = _mirror_range_shy.get(host)
    if entry is None:
        return False
    if time.monotonic() - entry[1] >= _MIRROR_RANGE_SHY_COOLDOWN:
        return False
    return want >= entry[0]


def _segment_mirror_order(candidates: list, seg_index: int) -> list:
    """Per-segment mirror order: rotate healthy Tier 1 mirrors first.

    Rotation spreads back-to-back load across fast Tier 1 edges so no single
    edge throttles; Tier 2 mainland, sick mirrors, and M-CDN stay in the tail
    for failover only.
    """
    tier1 = [u for u in candidates if not is_mcdn_url(u) and not _is_tier2_dash_url(u) and not _is_dead_dash_url(u)]
    stable = tier1 or [u for u in candidates if not is_mcdn_url(u)] or list(candidates)
    tail = [u for u in candidates if u not in stable]
    healthy = [u for u in stable if not _mirror_is_sick(urlparse(u).hostname or "")]
    sick = [u for u in stable if u not in healthy]
    if not healthy:
        return sick + tail
    healthy = _interleave_by_pool(healthy)
    rot = seg_index % len(healthy)
    return healthy[rot:] + healthy[:rot] + sick + tail


# Adaptive pacing ladder for downloads: dash.js fragment requests arrive seconds
# apart (buffer-driven), while this loop fires back-to-back at full speed —
# sustained hammering earns shed load (empty closes) and escalating per-IP
# throttling that reads as decaying speed (fast start, then clamp). Pauses let
# the punishment decay: each consecutive slow trip steps down the ladder
# (4/6/9/12/14s, holding 14s); clean fast segments reset to the base.
_DOWNLOAD_PACE_DELAYS = (2.0, 4.0, 6.0, 8.0, 10.0)
_DOWNLOAD_GOOD_BPS = 1024 * 1024


def _pace_delay(slow_streak: int) -> float:
    """Pause for the current consecutive-slow-trip count (0 = base inter-segment gap)."""
    return _DOWNLOAD_PACE_DELAYS[min(max(slow_streak, 0), len(_DOWNLOAD_PACE_DELAYS) - 1)]


# Current-speed slowdown trip: fixed 1s windows; 3 consecutive windows under
# _SLOW_WINDOW_KBPS treats the connection like a premature disconnect and
# fails over. Averages react too slowly (a collapsed edge hides behind its own
# fast start for minutes) and burst-set peaks trip healthy-hundreds speeds —
# the current window is always the truth about right now. Three strikes (not
# one) so an isolated bad second on a bursty-but-healthy edge doesn't earn a
# 10s pause. Armed only after capability is proven (a >= _SLOW_ARM_BPS window
# seen this track — uniformly slow links never trip; the absolute watchdog
# still guards true stalls), and bounded to one probe per mirror per segment,
# then patience.
_SLOW_WINDOW = 1.0
_SLOW_WINDOW_KBPS = 300
_SLOW_ARM_BPS = 1024 * 1024
_SLOW_WINDOW_STRIKES = 3
# Pause after a slow trip before reconnecting: the edge is throttling, and a
# fresh hammer lands back in the penalty box. Fixed 10s (not escalating —
# escalation lives in the inter-segment pacing ladder).
_SLOW_TRIP_PAUSE = 10.0


_NON_MEDIA_EXACT_CONTENT_TYPES = frozenset(
    {
        "application/json",
        "application/problem+json",
        "application/xml",
        "application/xhtml+xml",
        "application/javascript",
        "application/x-javascript",
        "application/ecmascript",
    }
)

_ISOBMFF_BOX_TYPES = frozenset(
    {
        b"ftyp",
        b"styp",
        b"sidx",
        b"moov",
        b"moof",
        b"mdat",
        b"free",
        b"skip",
        b"emsg",
        b"prft",
        b"pdin",
        b"meta",
        b"udta",
        b"mfra",
        b"ssix",
    }
)

_MARKUP_ERROR_PREFIXES = (
    b"<!doctype",
    b"<html",
    b"<head",
    b"<body",
    b"<title",
    b"<script",
    b"<?xml",
    b"<xml",
    b"<error",
    b"<response",
)

_DASH_SNIFF_MIN_BYTES = 64
_DASH_SNIFF_SAMPLE_BYTES = 512


def _extract_media_type(headers: Mapping | None) -> str:
    if not isinstance(headers, Mapping):
        return ""
    raw = None
    for k, v in headers.items():
        if str(k).lower() == "content-type":
            raw = v
            break
    if not raw:
        return ""
    return str(raw).split(";", 1)[0].strip().lower()


def _is_non_media_content_type(headers: Mapping | None) -> bool:
    media_type = _extract_media_type(headers)
    if not media_type:
        return False
    if media_type.startswith(("text/", "image/", "font/")):
        return True
    return media_type in _NON_MEDIA_EXACT_CONTENT_TYPES or media_type.endswith(("+xml", "+json"))


def _is_sniffable_non_media_content_type(headers: Mapping | None) -> bool:
    media_type = _extract_media_type(headers)
    if not media_type:
        return False
    if media_type.startswith("text/"):
        return True
    return media_type in _NON_MEDIA_EXACT_CONTENT_TYPES or media_type.endswith(("+xml", "+json"))


def _looks_like_isobmff_box(sample: bytes) -> bool:
    if len(sample) < 8:
        return False
    box_type = sample[4:8]
    if box_type not in _ISOBMFF_BOX_TYPES:
        return False
    box_size = int.from_bytes(sample[:4], "big")
    return box_size in (0, 1) or 8 <= box_size < 0x20000000


def _is_markup_error_payload(sample: bytes) -> bool:
    if not sample:
        return False
    stripped = sample.removeprefix(b"\xef\xbb\xbf").lstrip(b" \t\r\n")
    return stripped[:32].lower().startswith(_MARKUP_ERROR_PREFIXES)


def _is_valid_utf8_prefix(sample: bytes) -> bool:
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError as exc:
        if exc.start >= len(sample) - 3 and exc.start > 0:
            try:
                sample[: exc.start].decode("utf-8")
                return True
            except UnicodeDecodeError:
                return False
        return False


def _is_non_media_payload(sample: bytes) -> bool:
    if not sample:
        return True
    if _looks_like_isobmff_box(sample):
        return False
    if _is_markup_error_payload(sample):
        return True
    for byte in sample:
        if byte == 0x7F or (byte < 0x20 and byte not in (0x09, 0x0A, 0x0D)):
            return False
    return _is_valid_utf8_prefix(sample)
