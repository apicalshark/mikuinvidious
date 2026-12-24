# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import re
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from miku.core.singleflight import BoundedNegativeCache, SingleflightGroup

_B23_NEG_CACHE_TTL_SECONDS = 300.0
_B23_NEG_CACHE_MAX_ENTRIES = 1024
_B23_CACHEABLE_ERROR_CODES = frozenset({"not_found", "invalid_redirect"})
SHORTLINK_DOMAINS: tuple[str, ...] = ("b23.tv", "acg.tv", "b22.top")
B23_SHORT_ID_RE = re.compile(r"^[A-Za-z0-9]{6,12}$")
_b23_sf: SingleflightGroup[dict] = SingleflightGroup()
_b23_neg_cache: BoundedNegativeCache[dict] = BoundedNegativeCache(
    max_entries=_B23_NEG_CACHE_MAX_ENTRIES,
    ttl_seconds=_B23_NEG_CACHE_TTL_SECONDS,
)


def clear_b23_caches() -> None:
    """Clear in-process singleflight and negative cache state for b23 resolution."""
    _b23_sf.clear()
    _b23_neg_cache.clear()


def _is_valid_cached_b23_ok(data) -> bool:
    if not isinstance(data, dict) or data.get("status") != "ok":
        return False
    target_url = data.get("target_url")
    if not isinstance(target_url, str) or not target_url:
        return False
    target_host = (urlparse(target_url).hostname or "").lower()
    if not _is_valid_domain(target_host, "bilibili.com"):
        return False
    return all(isinstance(data.get(field), str) for field in ("clean_url", "local_path", "type", "id"))


def _with_original(result: dict, original: str) -> dict:
    return {**result, "original": original or ""}


# Regex to find candidate URLs in text
_SHORTLINK_DOMAIN_PATTERN = "|".join(re.escape(domain) for domain in SHORTLINK_DOMAINS)
_URL_CANDIDATE_REGEX = re.compile(
    rf"(?:https?://[^\s\u4e00-\u9fa5<>\"']+|(?<![/a-zA-Z0-9@.-])(?:[a-zA-Z0-9-]+\.)*(?:{_SHORTLINK_DOMAIN_PATTERN})/[a-zA-Z0-9]+)",
    re.IGNORECASE,
)

# Trailing punctuation characters commonly found in Chinese or English share text
_TRAILING_PUNCTUATION = "。，！？、）】>\"' )],"


def _is_valid_domain(hostname: str, target_domain: str) -> bool:
    if not hostname:
        return False
    h = hostname.lower()
    return h == target_domain or h.endswith("." + target_domain)


def is_bilibili_domain(hostname: str) -> bool:
    """Return True when *hostname* is ``bilibili.com`` or a subdomain of it."""
    return _is_valid_domain(hostname, "bilibili.com")


def match_shortlink_domain(hostname: str) -> str | None:
    """Return the canonical shortlink domain if *hostname* matches a Bilibili shortlink host."""
    if not hostname:
        return None
    for domain in SHORTLINK_DOMAINS:
        if _is_valid_domain(hostname, domain):
            return domain
    return None


def is_shortlink_domain(hostname: str) -> bool:
    """Return True when *hostname* belongs to an allowlisted Bilibili shortlink domain."""
    return match_shortlink_domain(hostname) is not None


def build_local_shortlink_path(domain: str, short_id: str) -> str:
    """Build a local ``/b23/<short_id>`` path (preserving ``?host=`` for non-b23.tv domains)."""
    canonical = (domain or "b23.tv").strip().lower()
    if canonical == "b23.tv":
        return f"/b23/{short_id}"
    return f"/b23/{short_id}?host={canonical}"


def rewrite_parsed_shortlink(parsed) -> tuple[bool, str | None]:
    """Rewrite a parsed shortlink URL into a local ``/b23/<short_id>`` path.

    Returns ``(is_shortlink_host, rewritten_path)`` so callers can distinguish
    non-shortlink hosts ``(False, None)`` from invalid shortlinks ``(True, None)``.
    """
    host = (parsed.hostname or "").lower()
    short_domain = match_shortlink_domain(host)
    if not short_domain:
        return False, None
    if parsed.scheme not in ("http", "https"):
        return True, None
    path = parsed.path or ""
    if not path.startswith("/") or path.startswith("//"):
        return True, None
    short_id = path[1:].rstrip("/")
    if "/" in short_id or not B23_SHORT_ID_RE.fullmatch(short_id):
        return True, None
    rewritten = build_local_shortlink_path(short_domain, short_id)
    if parsed.fragment:
        rewritten = f"{rewritten}#{parsed.fragment}"
    return True, rewritten


def extract_b23_or_bili_url(text: str) -> str | None:
    """
    Extract a valid Bilibili shortlink (b23.tv/acg.tv/b22.top) or bilibili.com URL from plain text.
    Prevents SSRF by strictly checking hostnames against allowed domains.
    """
    if not text or not isinstance(text, str):
        return None

    matches = _URL_CANDIDATE_REGEX.findall(text)
    for raw_token in matches:
        token = raw_token.rstrip(_TRAILING_PUNCTUATION)
        if not token.startswith("http://") and not token.startswith("https://"):
            token = "https://" + token

        try:
            parsed = urlparse(token)
            hostname = parsed.hostname
            if not hostname:
                continue

            short_domain = match_shortlink_domain(hostname)
            if short_domain:
                # Normalize shortlink to https://<short_domain>/<code-or-id>
                path_parts = [p for p in parsed.path.strip("/").split("/") if p]
                if path_parts:
                    return f"https://{short_domain}/{path_parts[0]}"

            elif _is_valid_domain(hostname, "bilibili.com"):
                # Clean full Bilibili URL candidate
                return token
        except Exception:
            continue

    return None


# Functional parameter allowlists:
# Bilibili resource identities are path-based. Only video uses 'p' (part/page) and 't' (timestamp offset).
# All other query parameters across all types are tracking/analytics noise.
ALLOWED_PARAMS_BY_TYPE: dict[str, frozenset[str]] = {
    "video": frozenset({"p", "t"}),
    "search": frozenset({"q", "t", "sort", "o", "i"}),
    "space": frozenset({"i", "q", "keyword"}),
    "bangumi_ep": frozenset({"t", "listen", "ato"}),
    "bangumi_ss": frozenset({"t", "listen", "ato"}),
    "bangumi": frozenset({"type", "order", "page"}),
    "author": frozenset({"i"}),
    "live": frozenset({"i"}),
    "read": frozenset({"format"}),
    "opus": frozenset({"format"}),
}

_VIDEO_PATH_RE = re.compile(r"/video/((?:BV[a-zA-Z0-9]+)|(?:av[0-9]+))", re.IGNORECASE)
_SEARCH_PATH_RE = re.compile(r"^/search(?:/|$)", re.IGNORECASE)
_SPACE_PATH_RE = re.compile(r"^/space(?:/|$)", re.IGNORECASE)
_BANGUMI_EP_PATH_RE = re.compile(r"/bangumi/play/ep[0-9]+", re.IGNORECASE)
_BANGUMI_SS_PATH_RE = re.compile(r"/bangumi/play/ss[0-9]+", re.IGNORECASE)
_BANGUMI_PATH_RE = re.compile(r"^/bangumi(?:/|$)", re.IGNORECASE)
_AUTHOR_PATH_RE = re.compile(r"^/author(?:/|$)", re.IGNORECASE)
_LIVE_PATH_RE = re.compile(r"^/live(?:/|$)", re.IGNORECASE)
_READ_PATH_RE = re.compile(r"^/read(?:/|$)", re.IGNORECASE)
_OPUS_PATH_RE = re.compile(r"^/opus(?:/|$)", re.IGNORECASE)


def _classify_path_resource_type(path: str) -> str:
    if _VIDEO_PATH_RE.search(path):
        return "video"
    if _SEARCH_PATH_RE.match(path):
        return "search"
    if _SPACE_PATH_RE.match(path):
        return "space"
    if _BANGUMI_EP_PATH_RE.search(path):
        return "bangumi_ep"
    if _BANGUMI_SS_PATH_RE.search(path):
        return "bangumi_ss"
    if _BANGUMI_PATH_RE.match(path):
        return "bangumi"
    if _AUTHOR_PATH_RE.match(path):
        return "author"
    if _LIVE_PATH_RE.match(path):
        return "live"
    if _READ_PATH_RE.match(path):
        return "read"
    if _OPUS_PATH_RE.match(path):
        return "opus"
    return "unknown"


def strip_bilibili_tracking_params(
    query_str: str,
    *,
    resource_type: str | None = None,
    path: str | None = None,
) -> str:
    """Filter a Bilibili query string to functional allowlisted parameters only."""
    if not query_str:
        return ""
    res_type = resource_type
    if res_type is None and path:
        res_type = _classify_path_resource_type(path)
    allowed_keys = ALLOWED_PARAMS_BY_TYPE.get(res_type or "unknown", frozenset())
    if not allowed_keys:
        return ""
    query = parse_qs(query_str, keep_blank_values=False)
    clean_query = {k: query[k] for k in sorted(allowed_keys) if k in query}
    if res_type == "video" and clean_query.get("p") == ["1"]:
        clean_query.pop("p", None)
    return urlencode(clean_query, doseq=True)


def clean_bilibili_url(target_url: str) -> dict:
    """
    De-track a Bilibili target URL by stripping tracking parameters,
    and classify the resource into type, ID, and local MikuInvidious path.
    """
    if not target_url:
        return {"clean_url": "", "local_path": "", "type": "unknown", "id": ""}

    parsed = urlparse(target_url)
    hostname = (parsed.hostname or "").lower()
    path = parsed.path
    query = parse_qs(parsed.query, keep_blank_values=False)

    res_type = "unknown"
    res_id = ""
    local_path = ""
    canonical_clean_url = ""

    # 1. Video (/video/BV... or /video/av...)
    m_video = re.search(r"/video/((?:BV[a-zA-Z0-9]+)|(?:av[0-9]+))", path, re.IGNORECASE)
    if m_video:
        res_type = "video"
        raw_id = m_video.group(1)
        res_id = f"BV{raw_id[2:]}" if raw_id[:2].lower() == "bv" else f"av{raw_id[2:]}"
        canonical_clean_url = f"https://www.bilibili.com/video/{res_id}"
        p_val = query.get("p", [None])[0]
        if p_val and p_val.isascii() and p_val.isdigit() and int(p_val) > 1:
            local_path = f"/video/{res_id}:{int(p_val) - 1}"
        else:
            local_path = f"/video/{res_id}"

    # 2. Bangumi ep (/bangumi/play/ep...)
    elif m_ep := re.search(r"/bangumi/play/ep([0-9]+)", path, re.IGNORECASE):
        res_type = "bangumi_ep"
        res_id = f"ep{m_ep.group(1)}"
        canonical_clean_url = f"https://www.bilibili.com/bangumi/play/{res_id}"
        local_path = f"/bangumi/play/{res_id}"

    # 3. Bangumi ss (/bangumi/play/ss...)
    elif m_ss := re.search(r"/bangumi/play/ss([0-9]+)", path, re.IGNORECASE):
        res_type = "bangumi_ss"
        res_id = f"ss{m_ss.group(1)}"
        canonical_clean_url = f"https://www.bilibili.com/bangumi/play/{res_id}"
        local_path = f"/bangumi/play/{res_id}"

    # 4. Read cv (/read/cv... or /read/mobile/...)
    elif m_cv := re.search(r"/read/(?:mobile/)?(?:cv)?([0-9]+)", path, re.IGNORECASE):
        res_type = "read"
        res_id = f"cv{m_cv.group(1)}"
        canonical_clean_url = f"https://www.bilibili.com/read/{res_id}"
        local_path = f"/read/{res_id}"

    # 5. Opus (/opus/...)
    elif m_opus := re.search(r"/opus/([0-9]+)", path, re.IGNORECASE):
        res_type = "opus"
        res_id = f"opus{m_opus.group(1)}"
        canonical_clean_url = f"https://www.bilibili.com/opus/{m_opus.group(1)}"
        local_path = f"/opus/{m_opus.group(1)}"

    # 6. Live (live.bilibili.com/<id> or /live/<id>)
    elif (hostname == "live.bilibili.com" and (m_live := re.search(r"^/([0-9]+)", path))) or (
        m_live := re.search(r"/live/([0-9]+)", path, re.IGNORECASE)
    ):
        res_type = "live"
        res_id = m_live.group(1)
        canonical_clean_url = f"https://live.bilibili.com/{res_id}"
        local_path = f"/live/{res_id}"

    # 7. Space (space.bilibili.com/<mid> or /space/<mid>)
    elif (hostname == "space.bilibili.com" and (m_space := re.search(r"^/([0-9]+)", path))) or (
        m_space := re.search(r"/space/([0-9]+)", path, re.IGNORECASE)
    ):
        res_type = "space"
        res_id = m_space.group(1)
        canonical_clean_url = f"https://space.bilibili.com/{res_id}"
        local_path = f"/space/{res_id}"

    # 8. Audio (au and am)
    elif m_au := re.search(r"/audio/au([0-9]+)", path, re.IGNORECASE):
        res_type = "audio"
        res_id = f"au{m_au.group(1)}"
        canonical_clean_url = f"https://www.bilibili.com/audio/{res_id}"
        local_path = f"/audio/{res_id}"

    elif m_am := re.search(r"/audio/am([0-9]+)", path, re.IGNORECASE):
        res_type = "audio_list"
        res_id = f"am{m_am.group(1)}"
        canonical_clean_url = f"https://www.bilibili.com/audio/{res_id}"
        local_path = f"/audio_list/{res_id}"

    else:
        canonical_clean_url = urlunparse(
            (
                parsed.scheme or "https",
                parsed.netloc or "www.bilibili.com",
                path,
                "",
                "",
                "",
            )
        )
        local_path = "" if path.startswith(("//", "/\\")) else path

    clean_query_str = strip_bilibili_tracking_params(parsed.query, resource_type=res_type)

    # Append clean query string to canonical clean URL if present
    if clean_query_str:
        final_clean_url = f"{canonical_clean_url}?{clean_query_str}"
    else:
        final_clean_url = canonical_clean_url

    return {
        "clean_url": final_clean_url,
        "local_path": local_path,
        "type": res_type,
        "id": res_id,
    }


async def resolve_b23_target(input_text: str, client=None) -> dict:
    """
    Safely resolve a b23.tv shortlink or Bilibili URL into clean and local formats.
    Returns:
        {
            "status": "ok" | "error",
            "original": str,
            "target_url": str,
            "clean_url": str,
            "local_path": str,
            "type": str,
            "id": str,
            "error": Optional[str],
        }
    """

    def error_ret(
        err: str,
        *,
        error_code: str = "upstream_error",
        upstream_status: int | None = None,
    ) -> dict:
        return {
            "status": "error",
            "original": input_text or "",
            "target_url": "",
            "clean_url": "",
            "local_path": "",
            "type": "",
            "id": "",
            "error": err,
            "error_code": error_code,
            "upstream_status": upstream_status,
        }

    extracted = extract_b23_or_bili_url(input_text)
    if not extracted:
        return error_ret("No valid b23.tv or Bilibili URL found in input", error_code="invalid_input")

    parsed = urlparse(extracted)
    hostname = (parsed.hostname or "").lower()

    # Direct bilibili.com URL -> Clean directly without redirect hop
    if _is_valid_domain(hostname, "bilibili.com"):
        cleaned = clean_bilibili_url(extracted)
        return {
            "status": "ok",
            "original": input_text,
            "target_url": extracted,
            "clean_url": cleaned["clean_url"],
            "local_path": cleaned["local_path"],
            "type": cleaned["type"],
            "id": cleaned["id"],
            "error": None,
            "error_code": None,
            "upstream_status": None,
        }

    # Strict SSRF check for allowlisted Bilibili shortlink domains
    short_domain = match_shortlink_domain(hostname)
    if not short_domain:
        return error_ret(f"Invalid domain: {hostname}", error_code="invalid_input")

    short_id = parsed.path.strip("/")
    use_shared_cache = client is None and bool(short_id)

    async def _resolve_upstream(active_client) -> dict:
        try:
            current_url = extracted
            location = ""
            resp = None
            max_hops = 5

            for _ in range(max_hops):
                resp = await active_client.get(current_url, follow_redirects=False, timeout=10.0)
                if resp.status_code not in (301, 302, 303, 307, 308):
                    code = "not_found" if resp.status_code in (200, 404) else "upstream_error"
                    return error_ret(
                        f"Failed to resolve shortlink: HTTP {resp.status_code}",
                        error_code=code,
                        upstream_status=resp.status_code,
                    )

                location = resp.headers.get("Location") or ""
                if not location:
                    return error_ret(
                        "Redirect response missing Location header",
                        error_code="invalid_redirect",
                        upstream_status=resp.status_code,
                    )

                loc_parsed = urlparse(location)
                loc_host = (loc_parsed.hostname or "").lower()

                if loc_host:
                    if not (_is_valid_domain(loc_host, "bilibili.com") or is_shortlink_domain(loc_host)):
                        return error_ret(
                            f"Invalid or unsafe redirect destination: {loc_host}",
                            error_code="invalid_redirect",
                            upstream_status=resp.status_code,
                        )
                elif not location.startswith("/"):
                    return error_ret(
                        f"Invalid redirect destination: {location}",
                        error_code="invalid_redirect",
                        upstream_status=resp.status_code,
                    )

                if location.startswith("//"):
                    location = f"https:{location}"
                elif not loc_host and location.startswith("/"):
                    location = f"https://www.bilibili.com{location}"

                resolved_host = (urlparse(location).hostname or "").lower()
                if is_shortlink_domain(resolved_host):
                    current_url = location
                    continue
                break
            else:
                return error_ret(
                    "Too many redirects resolving b23.tv shortlink",
                    error_code="invalid_redirect",
                    upstream_status=resp.status_code if resp else None,
                )

            cleaned = clean_bilibili_url(location)
            return {
                "status": "ok",
                "original": input_text,
                "target_url": location,
                "clean_url": cleaned["clean_url"],
                "local_path": cleaned["local_path"],
                "type": cleaned["type"],
                "id": cleaned["id"],
                "error": None,
                "error_code": None,
                "upstream_status": None,
            }
        except Exception as e:
            print(f"[B23] Failed to resolve {extracted}: {type(e).__name__}: {e}")
            return error_ret("Failed to reach b23.tv. Please try again later.", error_code="network_error")

    if not use_shared_cache:
        if client is None:
            import miku.state as shared

            try:
                client = await shared.Network.get_async_client()
            except Exception as e:
                print(f"[B23] Failed to resolve {extracted}: {type(e).__name__}: {e}")
                return error_ret("Failed to reach b23.tv. Please try again later.", error_code="network_error")
        return await _resolve_upstream(client)

    import miku.state as shared

    ttl_seconds = max(0, shared.cache_minutes("b23_minutes", 1440)) * 60
    cache_scope = f"{short_domain}:{short_id}"
    cache_key = (
        f"b23:resolve:v1:{short_id}" if short_domain == "b23.tv" else f"b23:resolve:v1:{short_domain}:{short_id}"
    )

    neg = _b23_neg_cache.get(cache_scope)
    if neg is not None:
        return _with_original(neg, input_text)

    if ttl_seconds > 0:
        cached = await shared.cache_get(cache_key, ttl_seconds)
        if _is_valid_cached_b23_ok(cached):
            return _with_original(cached, input_text)

    async def _load() -> dict:
        try:
            active_client = await shared.Network.get_async_client()
        except Exception as e:
            print(f"[B23] Failed to resolve {extracted}: {type(e).__name__}: {e}")
            return error_ret("Failed to reach b23.tv. Please try again later.", error_code="network_error")
        res = await _resolve_upstream(active_client)
        if res.get("status") == "ok":
            if ttl_seconds > 0:
                to_cache = {**res, "original": ""}
                await shared.cache_set(cache_key, to_cache, ttl_seconds)
        elif res.get("error_code") in _B23_CACHEABLE_ERROR_CODES:
            _b23_neg_cache.set(cache_scope, {**res, "original": ""})
        return res

    res = await _b23_sf.do(cache_scope, _load)
    return _with_original(res, input_text)
