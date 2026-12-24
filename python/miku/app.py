# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import inspect
import os
import secrets
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import curl_cffi.requests.exceptions as curl_exceptions
import httpx
from quart import Response, abort, g, jsonify, redirect, request, send_from_directory

import miku.dash.download_job  # noqa: F401
import miku.dash.mpd  # noqa: F401
import miku.dash.stream  # noqa: F401
import miku.media.res as res  # noqa: F401
import miku.ui.filters as filters  # noqa: F401
import miku.views.audio  # noqa: F401
import miku.views.home  # noqa: F401
import miku.views.live  # noqa: F401
import miku.views.space  # noqa: F401
import miku.views.video  # noqa: F401
from miku.api import exceptions
from miku.core.config import downloads_allowed
from miku.core.csrf import csrf_protect
from miku.core.rate_limit import RATE_LIMITS, add_rate_limit_headers, get_client_ip, rate_limit
from miku.core.url_signing import sign_download_ticket
from miku.dash.common import _is_valid_vid, dash_proxy_bp
from miku.media.b23_resolver import B23_SHORT_ID_RE, SHORTLINK_DOMAINS, resolve_b23_target
from miku.media.proxy import proxy_bp
from miku.state import (
    app,
    appconf,
    close_global_client,
    render_template_with_theme,
)
from miku.views.bangumi import bangumi_bp
from miku.views.home import render_b23_error_response


async def monitor_fd():
    while True:
        try:
            # Count open file descriptors via /proc/self/fd (Linux specific)
            if os.path.exists("/proc/self/fd"):
                fd_count = len(os.listdir("/proc/self/fd"))
                print(f"[Monitor] Open FDs: {fd_count}", flush=True)
        except Exception as e:
            print(f"[Monitor] Error monitoring FDs: {e}", flush=True)
        await asyncio.sleep(60)  # Check every 60 seconds


@app.before_serving
async def start_background_tasks():
    from miku.core.logging import configure_logging
    from miku.dash.download_job import cleanup_orphaned_download_dirs

    configure_logging(debug=app.debug)
    loop = asyncio.get_running_loop()
    loop.set_task_factory(asyncio.eager_task_factory)
    await cleanup_orphaned_download_dirs()
    if appconf["server"]["monitor_fd"]:
        app.add_background_task(monitor_fd)


@app.after_serving
async def shutdown_cleanup():
    import miku.state as shared
    from miku.api.client import close_bili_client
    from miku.core import dns_cache
    from miku.dash.download_job import shutdown_download_jobs
    from miku.dash.stream import playback_pool
    from miku.dash.warmup import dash_warmup_cache
    from miku.media.image_cache import image_cache
    from miku.media.proxy import close_pic_proxy, hls_keepalive_pool, progressive_keepalive_pool

    steps: list[tuple[str, Any]] = [
        ("close_pic_proxy", close_pic_proxy),
        ("hls_keepalive_pool.close_all", hls_keepalive_pool.close_all),
        ("progressive_keepalive_pool.close_all", progressive_keepalive_pool.close_all),
        ("close_global_client", close_global_client),
        ("close_bili_client", close_bili_client),
        ("dash_warmup_cache.close", dash_warmup_cache.close),
        ("playback_pool.close_all", playback_pool.close_all),
        ("shutdown_download_jobs", shutdown_download_jobs),
        ("image_cache.close", image_cache.close),
        ("dns_cache.clear_cache", dns_cache.clear_cache),
    ]
    if shared.appredis is not None:
        steps.append(("appredis.aclose", shared.appredis.aclose))

    for name, fn in steps:
        try:
            res_val = fn()
            if inspect.isawaitable(res_val):
                await res_val
        except Exception as exc:
            print(f"[Shutdown] {name} failed: {exc}")


def get_csp_nonce() -> str:
    """Return the request-scoped CSP nonce, generating it lazily on first access."""
    nonce = getattr(g, "csp_nonce", "")
    if not nonce:
        nonce = secrets.token_urlsafe(16)
        g.csp_nonce = nonce
    return nonce


@app.before_request
async def setup_request():
    """Validate explicit ?lang= query overrides when present."""
    raw_lang = request.args.get("lang")
    if raw_lang:
        from miku.ui.i18n import normalize_supported

        query_lang = normalize_supported(raw_lang)
        if query_lang:
            g.locale = query_lang
        g.set_lang_cookie = query_lang if query_lang and query_lang != request.cookies.get("lang") else None
    else:
        g.set_lang_cookie = None


@app.context_processor
def inject_csp_nonce():
    """Make CSP nonce and locale available to all templates."""
    from miku.ui.i18n import locale_choices

    locale = getattr(g, "locale", None)
    if not locale:
        from miku.state import detect_locale

        locale = detect_locale()

    return {
        "csp_nonce": get_csp_nonce(),
        "locale": locale,
        # Language menus render from the configured allowlist, not a hardcoded list.
        "locale_choices": locale_choices(),
    }


def _merge_vary_headers(response, tokens: tuple[str, ...]) -> None:
    """Case-insensitively merge Vary header tokens without duplicating existing ones."""
    existing: list[str] = []
    seen: set[str] = set()
    for header_val in response.headers.getlist("Vary"):
        for part in header_val.split(","):
            token = part.strip()
            if not token:
                continue
            low = token.lower()
            if low not in seen:
                seen.add(low)
                existing.append(token)
    for token in tokens:
        low = token.lower()
        if low not in seen:
            seen.add(low)
            existing.append(token)
    if existing:
        response.headers["Vary"] = ", ".join(existing)


# Quart executes @app.after_request hooks in reverse registration order (LIFO),
# so registering this hook before set_lang_cookie ensures it runs after
# set_lang_cookie and add_security_headers.
@app.after_request
async def apply_cache_isolation_headers(response):
    has_set_cookie = bool(response.headers.getlist("Set-Cookie"))
    has_csp_nonce = bool(getattr(g, "csp_nonce", ""))
    content_type = (
        (response.content_type or response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
    )
    is_html = content_type == "text/html"
    has_explicit_cache_control = "Cache-Control" in response.headers

    if has_set_cookie or has_csp_nonce or (is_html and not has_explicit_cache_control):
        response.headers["Cache-Control"] = "private, no-store"

    if has_set_cookie or (is_html and (not has_explicit_cache_control or has_csp_nonce)):
        _merge_vary_headers(response, ("Cookie", "Accept-Language"))

    return response


@app.after_request
async def set_lang_cookie(response):
    lang = getattr(g, "set_lang_cookie", None)
    if lang:
        response.set_cookie("lang", lang, path="/", max_age=3600 * 24 * 30, samesite="Lax", secure=request.is_secure)
    return response


@app.after_request
async def add_security_headers(response):
    # Add rate limit headers
    response = await add_rate_limit_headers(response)
    # Add security headers
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-DNS-Prefetch-Control"] = "off"
    response.headers["Permissions-Policy"] = (
        "accelerometer=(), browsing-topics=(), camera=(), geolocation=(), "
        "gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()"
    )
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if "Cross-Origin-Resource-Policy" not in response.headers:
        acao = (response.headers.get("Access-Control-Allow-Origin") or "").strip()
        response.headers["Cross-Origin-Resource-Policy"] = "cross-origin" if acao == "*" else "same-origin"
    if request.is_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"

    # Skip CSP for AJAX/fragment requests (they have different nonces)
    # These are requests made via fetch/XHR that return HTML fragments
    is_ajax = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.headers.get("Sec-Fetch-Mode") == "fetch"
        or request.headers.get("HX-Request") == "true"
        or request.path.startswith("/api/component/")
    )

    # Add CSP header with nonce (skip for AJAX fragment requests)
    if not is_ajax and "Content-Security-Policy" not in response.headers:
        csp_nonce = getattr(g, "csp_nonce", "")
        if csp_nonce:
            csp = (
                "default-src 'self'; "
                f"script-src 'self' 'nonce-{csp_nonce}'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; "
                "media-src 'self' blob:; "
                "font-src 'self' data:; "
                "connect-src 'self' blob:; "
                "worker-src 'self' blob:; "
                "object-src 'none'; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "form-action 'self';"
            )
            response.headers["Content-Security-Policy"] = csp
    return response


app.register_blueprint(proxy_bp)
app.register_blueprint(dash_proxy_bp)
app.register_blueprint(bangumi_bp)

##########################################
# APIs
##########################################


@app.route("/set_lang", methods=["POST"])
@csrf_protect()
@rate_limit(**RATE_LIMITS["normal"])
async def set_lang_api():
    """Persist UI locale choice (server-set cookie, mirrored client-side on reload)."""
    from miku.ui.i18n import normalize_supported

    form = await request.form
    raw = form.get("lang") or request.args.get("lang") or ""
    lang = normalize_supported(raw)
    if lang is None:
        return Response("Unsupported language", status=400)
    raw_referer = request.headers.get("Referer") or ""
    redirect_to = "/preferences"
    if (
        raw_referer
        and not raw_referer[0].isspace()
        and not raw_referer.startswith("//")
        and not any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw_referer)
    ):
        try:
            parsed = urlparse(raw_referer)
        except ValueError:
            parsed = None
        if parsed is not None:
            path = parsed.path
            if (
                (not parsed.scheme or parsed.scheme in ("http", "https"))
                and (not parsed.netloc or parsed.netloc == request.host)
                and path.startswith("/")
                and not path.startswith("//")
                and "\\" not in path
            ):
                q = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k != "lang"]
                clean_query = urlencode(q)
                redirect_to = urlunparse(parsed._replace(scheme="", netloc="", path=path, query=clean_query))
    resp = redirect(redirect_to)
    resp.set_cookie("lang", lang, path="/", max_age=3600 * 24 * 30, samesite="Lax", secure=request.is_secure)
    return resp


##########################################
# Additional features
##########################################


@app.route("/b23/<b32tvid>")
@rate_limit(**RATE_LIMITS["normal"])
async def b32tv_redirect(b32tvid):
    if not B23_SHORT_ID_RE.match(b32tvid):
        abort(404)

    host = (request.args.get("host") or "b23.tv").strip().lower()
    if host not in SHORTLINK_DOMAINS:
        abort(404)

    try:
        res = await resolve_b23_target(f"https://{host}/{b32tvid}")
    except Exception as e:
        print(f"[Redirect] Error redirecting {host}/{b32tvid}: {e}")
        return await render_template_with_theme(
            "error.html",
            status="Network error",
            desc="Failed to resolve the short link. Please check your network connection or proxy settings.",
            suggest="Please check your network connection or proxy settings.",
        ), 500

    if res.get("status") == "ok" and res.get("local_path"):
        return redirect(res["local_path"])

    return await render_b23_error_response(res)


@app.route("/download", methods=["POST"])
@csrf_protect()
@rate_limit(**RATE_LIMITS["strict"])
async def dl_redirect():
    if not downloads_allowed(appconf):
        return Response("Forbidden: downloads are disabled on this instance", status=403)
    form = await request.form
    bvid = form.get("id")
    cvid = form.get("cvid")
    qual = form.get("qual") or "0"
    is_xhr = request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in request.headers.get(
        "Accept", ""
    )

    import re
    from urllib.parse import urlencode

    if not cvid or not (cvid.isascii() and cvid.isdigit()):
        return Response("Invalid page index", status=400)

    audio_id_match = re.fullmatch(r"(?:au|am)?([0-9]{1,20})", bvid) if bvid else None
    if audio_id_match and int(audio_id_match.group(1)) > 0:
        direct_url = f"/proxy/video/{bvid}_{cvid}_0?dl=1"
        return jsonify({"direct_url": direct_url}) if is_xhr else redirect(direct_url, code=302)

    if not _is_valid_vid(bvid):
        return Response("Invalid video ID", status=400)
    if not (qual.isascii() and qual.isdigit()):
        return Response("Invalid quality", status=400)

    mode = form.get("mode") or ("audio" if qual == "0" else "video")
    if mode not in ("video", "audio", "video_only"):
        return Response("Invalid download mode", status=400)

    def _opt_int(field: str) -> int | None:
        raw = form.get(field)
        if raw and raw.isascii() and raw.isdigit():
            return int(raw)
        return None

    v_cid = _opt_int("v_cid")
    a_qn = _opt_int("a_qn")
    a_cid = _opt_int("a_cid")
    raw_title = (form.get("title") or "").strip()[:160]

    if is_xhr:
        from miku.dash.download_job import DownloadCapacityError, create_download_job

        try:
            job_id = await create_download_job(
                bvid,
                int(cvid),
                int(qual),
                client_ip=get_client_ip(request),
                mode=mode,
                video_cid=v_cid,
                audio_qn=a_qn,
                audio_cid=a_cid,
                title=raw_title or None,
            )
        except DownloadCapacityError as exc:
            return jsonify({"error": str(exc)}), 429
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 403
        return jsonify({"job_id": job_id})

    exp, sig = sign_download_ticket(
        bvid,
        int(cvid),
        int(qual),
        mode=mode,
        v_cid=v_cid,
        a_qn=a_qn,
        a_cid=a_cid,
        title=raw_title or None,
    )
    query = {"mode": mode}
    if v_cid is not None:
        query["v_cid"] = v_cid
    if a_qn is not None:
        query["a_qn"] = a_qn
    if a_cid is not None:
        query["a_cid"] = a_cid
    if raw_title:
        query["title"] = raw_title
    query["exp"] = exp
    query["sig"] = sig
    return redirect(f"/proxy/download/{bvid}/{cvid}/{qual}?{urlencode(query)}", code=302)


##########################################
# Misc
##########################################


@app.route("/favicon.ico")
async def favicon():
    return await send_from_directory(app.static_folder, "favicon.ico")


@app.route("/site.webmanifest")
async def webmanifest():
    return await send_from_directory(
        app.static_folder, "site.webmanifest", mimetype="application/manifest+json", cache_timeout=86400
    )


@app.route("/history")
async def history_view():
    tab = "subscriptions" if request.args.get("tab") == "subscriptions" else "history"
    return await render_template_with_theme("history.html", active_tab=tab)


@app.route("/preferences")
async def pref_view():
    from miku.core.bili_locale import BILIBILI_LOCALES, get_default_bili_locale, is_bili_locale_enabled

    default_live_backend = "High compatibility (HLS)" if appconf["live"]["prefer_hls"] else "Low latency (FLV)"
    return await render_template_with_theme(
        "pref.html",
        default_live_backend=default_live_backend,
        bili_locales=BILIBILI_LOCALES,
        bili_locale_enabled=is_bili_locale_enabled(),
        default_bili_locale=get_default_bili_locale(),
    )


@app.route("/robots.txt")
async def robots_txt():
    policy = appconf["site"].get("robots_policy") or "strict"

    # Only allow 'strict' or 'relaxed' policies
    if policy not in ("strict", "relaxed"):
        policy = "strict"

    return await send_from_directory(os.path.join(app.root_path, "../static/rules"), f"robots_{policy}.txt")


##########################################
# Error handling
##########################################


def _is_media_proxy_path(path: str | None) -> bool:
    p = path or ""
    return p.startswith(("/proxy/", "/dash/", "/video/dash/")) or p in ("/proxy", "/dash")


@app.errorhandler(exceptions.ArgsException)
async def args_exception_view(e):
    if _is_media_proxy_path(request.path):
        return Response(
            "400 Bad Request",
            status=400,
            content_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )
    return await render_template_with_theme(
        "error.html", status="Bad request", desc="Invalid request parameters. Please check and try again."
    ), 400


_RESPONSE_CODE_HTTP_STATUS: dict[int, int] = {
    -400: 400,
    -401: 401,
    -403: 403,
    -101: 403,
    -111: 403,
    87005: 403,
    87007: 403,
    87008: 403,
    -404: 404,
    62002: 404,
    62004: 404,
    62012: 404,
    -509: 429,
    -799: 429,
    -429: 429,
    429: 429,
    -352: 503,
    -412: 503,
    412: 503,
    -503: 503,
    503: 503,
    -500: 502,
    500: 502,
    -502: 502,
    502: 502,
    -504: 502,
    504: 502,
}

_NETWORK_CODE_HTTP_STATUS: dict[int, int] = {
    400: 400,
    401: 401,
    403: 403,
    404: 404,
    412: 503,
    429: 429,
    503: 503,
}


def _map_response_code_to_http_status(code: Any) -> int:
    if isinstance(code, bool) or not isinstance(code, int):
        return 502
    return _RESPONSE_CODE_HTTP_STATUS.get(code, 502)


def _map_network_code_to_http_status(code: Any) -> int:
    if isinstance(code, bool) or not isinstance(code, int):
        return 502
    return _NETWORK_CODE_HTTP_STATUS.get(code, 502)


async def _render_upstream_error(
    http_status: int,
    raw_msg: str,
    *,
    template_key: str,
    plain_status: str,
    unsafe_desc: str,
    log_context: str,
):
    from miku.ui.errors import json_error_response, render_error_page

    path = request.path or ""
    if _is_media_proxy_path(path):
        return Response(
            plain_status,
            status=http_status,
            content_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )
    if (
        path == "/api"
        or (path.startswith("/api/") and not path.startswith("/api/component/"))
        or request.accept_mimetypes["application/json"] > request.accept_mimetypes["text/html"]
    ):
        return json_error_response(
            template_key,
            http_status=http_status,
            detail=raw_msg,
            log_context=log_context,
        )
    return await render_error_page(
        template_key,
        http_status=http_status,
        detail=raw_msg,
        unsafe_desc=unsafe_desc,
        log_context=log_context,
        render_fn=render_template_with_theme,
    )


@app.errorhandler(exceptions.ResponseCodeException)
async def resp_exception_view(e):
    code = getattr(e, "code", None)
    http_status = _map_response_code_to_http_status(code)
    template_key = "upstream_not_found" if code in (-404, 62002, 62004, 62012) else "upstream_response"
    raw_msg = str(getattr(e, "msg", "") or "")
    return await _render_upstream_error(
        http_status,
        raw_msg,
        template_key=template_key,
        plain_status=f"Upstream error ({http_status})",
        unsafe_desc=f"Backend error: {raw_msg}" if raw_msg else "Backend error.",
        log_context="ResponseCode",
    )


@app.errorhandler(exceptions.NetworkException)
async def network_exception_view(e):
    http_status = _map_network_code_to_http_status(getattr(e, "code", None))
    raw_msg = str(getattr(e, "msg", "") or "")
    return await _render_upstream_error(
        http_status,
        raw_msg,
        template_key="upstream_network",
        plain_status=f"Upstream network error ({http_status})",
        unsafe_desc=f"Upstream network error: {raw_msg}" if raw_msg else "Upstream network request failed.",
        log_context="Network",
    )


@app.errorhandler(curl_exceptions.DNSError)
@app.errorhandler(curl_exceptions.ConnectionError)
@app.errorhandler(httpx.NetworkError)
async def upstream_network_view(e):
    raw_msg = str(e or "")
    return await _render_upstream_error(
        502,
        raw_msg,
        template_key="upstream_network",
        plain_status="Upstream network error (502)",
        unsafe_desc=f"Upstream network error: {raw_msg}" if raw_msg else "Upstream network request failed.",
        log_context="Network",
    )


@app.errorhandler(curl_exceptions.Timeout)
@app.errorhandler(httpx.TimeoutException)
@app.errorhandler(TimeoutError)
async def upstream_timeout_view(e):
    raw_msg = str(e or "")
    return await _render_upstream_error(
        504,
        raw_msg,
        template_key="upstream_timeout",
        plain_status="Upstream timeout (504)",
        unsafe_desc=f"Upstream timeout: {raw_msg}" if raw_msg else "Upstream request timed out.",
        log_context="Timeout",
    )


_SAFE_HTTP_ERROR_HEADERS = frozenset({"allow", "retry-after", "www-authenticate"})

_HTTP_ERROR_MESSAGES: dict[int, tuple[str, str, str]] = {
    400: (
        "Bad request",
        "The request could not be processed because it is malformed or invalid.",
        "Please check the URL or your request parameters and try again.",
    ),
    403: (
        "Access denied",
        "You do not have permission to access this resource.",
        "Check your permissions or return to the home page.",
    ),
    404: (
        "Not found",
        "The requested page could not be found.",
        "Please check the URL.",
    ),
    405: (
        "Method not allowed",
        "This HTTP method is not supported for the requested URL.",
        "Go back and retry using a supported action or link.",
    ),
    429: (
        "Too many requests",
        "You have sent too many requests in a short period of time.",
        "Please wait a moment and try again.",
    ),
    502: (
        "Bad gateway",
        "An upstream server returned an invalid response.",
        "Please try again in a moment.",
    ),
    503: (
        "Service unavailable",
        "The service is temporarily unavailable or under heavy load.",
        "Please wait a moment and try again.",
    ),
}


def _http_error_copy(status_code: int) -> tuple[str, str, str]:
    mapped = _HTTP_ERROR_MESSAGES.get(status_code)
    if mapped is not None:
        return mapped
    if 400 <= status_code < 500:
        return (
            "Request error",
            "The request could not be completed.",
            "Please check your request and try again.",
        )
    return (
        "Server error",
        "Internal server error. Please try again later or contact the administrator.",
        "Please try again in a moment.",
    )


def _http_reason_phrase(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "Error"


def _extract_safe_http_headers(exc: Any) -> dict[str, str]:
    raw_headers = exc.get_headers() if hasattr(exc, "get_headers") else ()
    preserved: dict[str, str] = {}
    for key, value in raw_headers:
        if key.lower() in _SAFE_HTTP_ERROR_HEADERS:
            preserved[key] = value
    return preserved


def _is_ajax_fragment_request() -> bool:
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.headers.get("Sec-Fetch-Mode") == "fetch"
        or request.headers.get("HX-Request") == "true"
    )


async def _render_http_error(
    status_code: int,
    *,
    status: str | None = None,
    desc: str | None = None,
    suggest: str | None = None,
    headers: dict[str, str] | None = None,
    unsafe_detail: str = "",
):
    default_status, default_desc, default_suggest = _http_error_copy(status_code)
    safe_status = status if status is not None else default_status
    safe_desc = desc if desc is not None else default_desc
    safe_suggest = suggest if suggest is not None else default_suggest
    extra_headers = dict(headers) if headers else {}

    show_unsafe = bool((appconf.get("site") or {}).get("site_show_unsafe_error_response", False))
    detail = unsafe_detail.strip() if show_unsafe and unsafe_detail else ""

    path = request.path or ""
    if (
        path == "/api"
        or path.startswith("/api/")
        or request.accept_mimetypes["application/json"] > request.accept_mimetypes["text/html"]
    ):
        payload: dict[str, str] = {"error": safe_status}
        if detail:
            payload["detail"] = detail
        resp = jsonify(payload)
        for key, value in extra_headers.items():
            resp.headers[key] = value
        return resp, status_code

    plain_body = f"{status_code} {_http_reason_phrase(status_code)}"
    if detail:
        plain_body = f"{plain_body}: {detail}"

    if _is_media_proxy_path(path) or path.startswith("/static/") or path == "/static" or _is_ajax_fragment_request():
        plain_headers = {**extra_headers, "Cache-Control": "no-store"}
        return Response(
            plain_body,
            status=status_code,
            content_type="text/plain; charset=utf-8",
            headers=plain_headers,
        )

    rendered_desc = detail if detail else safe_desc
    try:
        html = await render_template_with_theme(
            "error.html",
            status=safe_status,
            desc=rendered_desc,
            suggest=safe_suggest,
        )
    except Exception:
        try:
            html = await render_template_with_theme(
                "error.html",
                theme="modern",
                status=safe_status,
                desc=rendered_desc,
                suggest=safe_suggest,
            )
        except Exception:
            return Response(
                plain_body,
                status=status_code,
                content_type="text/plain; charset=utf-8",
                headers=extra_headers,
            )

    if extra_headers:
        return html, status_code, extra_headers
    return html, status_code


@app.errorhandler(404)
async def not_found_view(e):
    return await _render_http_error(
        404,
        headers=_extract_safe_http_headers(e),
        unsafe_detail=str(getattr(e, "description", "") or ""),
    )


@app.errorhandler(Exception)
async def general_exception_view(e):
    from werkzeug.exceptions import HTTPException

    if isinstance(e, HTTPException):
        status_code = int(e.code or 500)
        return await _render_http_error(
            status_code,
            headers=_extract_safe_http_headers(e),
            unsafe_detail=str(e.description or ""),
        )

    import traceback

    error_msg = f"{type(e).__name__}: {e}"
    traceback.print_exc()
    print(f"[ERROR] {error_msg}")
    return await _render_http_error(500, unsafe_detail=error_msg)
