# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Application factory for MikuInvidious."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import pydantic_core
from quart import Quart, g, has_app_context, has_request_context, request, session
from quart.json.provider import JSONProvider
from quart.sessions import SecureCookieSessionInterface
from quart.templating import _default_template_ctx_processor
from werkzeug.exceptions import RequestEntityTooLarge

from miku.core.config import load_config


class PydanticCoreJSONProvider(JSONProvider):
    """JSON provider backed by pydantic-core."""

    @staticmethod
    def _fallback(obj: Any) -> Any:
        if isinstance(obj, Decimal):
            return str(obj)
        if hasattr(obj, "__html__"):
            return str(obj.__html__())
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

    def dumps(self, obj: Any, **kwargs: Any) -> str:
        fallback = kwargs.get("fallback") or kwargs.get("default") or self._fallback
        indent = kwargs.get("indent")
        ensure_ascii = kwargs.get("ensure_ascii", False)
        return pydantic_core.to_json(
            obj,
            indent=indent if isinstance(indent, int) and not isinstance(indent, bool) else None,
            ensure_ascii=bool(ensure_ascii),
            inf_nan_mode="null",
            fallback=fallback,
        ).decode("utf-8")

    def loads(self, s: str | bytes, **kwargs: Any) -> Any:
        return pydantic_core.from_json(s)


def _sanitize_forwarded_prefix(raw: str) -> str | None:
    if not raw or not raw.startswith("/") or raw.startswith("//"):
        return None
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        return None
    if any(ch in raw for ch in ("?", "#", "\\")):
        return None
    normalized = raw.rstrip("/")
    if not normalized:
        return None
    if ".." in normalized.split("/"):
        return None
    return normalized


class _TrustedProxySchemeMiddleware:
    def __init__(self, asgi_app) -> None:
        self._asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self._asgi_app(scope, receive, send)

        client = scope.get("client")
        peer_ip = client[0] if isinstance(client, (tuple, list)) and client else None
        if isinstance(peer_ip, str) and peer_ip:
            from miku.core.rate_limit import _peer_is_trusted_proxy

            if _peer_is_trusted_proxy(peer_ip):
                proto: str | None = None
                prefix_raw: str | None = None
                for name, value in scope.get("headers", ()):
                    lname = name.lower()
                    if lname == b"x-forwarded-proto":
                        for token in value.decode("latin-1").split(","):
                            candidate = token.strip().lower()
                            if candidate:
                                proto = candidate
                    elif lname == b"x-forwarded-prefix":
                        for token in value.decode("latin-1").split(","):
                            candidate = token.strip()
                            if candidate:
                                prefix_raw = candidate
                updates: dict[str, Any] = {}
                if proto in ("http", "https"):
                    updates["scheme"] = proto
                prefix = _sanitize_forwarded_prefix(prefix_raw) if prefix_raw is not None else None
                if prefix:
                    updates["root_path"] = prefix
                    path = scope.get("path", "/")
                    if path == prefix:
                        updates["path"] = f"{prefix}/"
                    elif not path.startswith(f"{prefix}/"):
                        updates["path"] = f"{prefix}{path}" if path.startswith("/") else f"{prefix}/{path}"
                if updates:
                    scope = {**scope, **updates}

        return await self._asgi_app(scope, receive, send)


_BODYLESS_HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class _BodySizeLimitMiddleware:
    def __init__(self, asgi_app, app: Quart) -> None:
        self._asgi_app = asgi_app
        self._app = app

    @staticmethod
    async def _send_413(send) -> None:
        body = b"413 Request Entity Too Large"
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self._asgi_app(scope, receive, send)

        max_bytes = self._app.config.get("MAX_CONTENT_LENGTH")
        if not max_bytes or max_bytes <= 0:
            return await self._asgi_app(scope, receive, send)

        has_body_header = False
        for name, value in scope.get("headers", ()):
            lname = name.lower()
            if lname == b"content-length":
                has_body_header = True
                try:
                    if int(value) > max_bytes:
                        await self._send_413(send)
                        return None
                except ValueError:
                    pass
            elif lname == b"transfer-encoding":
                has_body_header = True

        if not has_body_header and scope.get("method") in _BODYLESS_HTTP_METHODS:
            return await self._asgi_app(scope, receive, send)

        received = 0
        response_started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise RequestEntityTooLarge()
            return message

        async def tracked_send(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self._asgi_app(scope, limited_receive, tracked_send)
        except* RequestEntityTooLarge:
            if not response_started:
                await self._send_413(send)


async def _lazy_session_template_ctx_processor() -> dict[str, Any]:
    context: dict[str, Any] = {}
    if has_app_context():
        context["g"] = g
    if has_request_context():
        context["request"] = request
        context["session"] = session
    return context


class _MikuQuart(Quart):
    async def process_response(self, ctx, response):
        names = [*ctx.request.blueprints, None]

        for function in ctx._after_request_functions:
            response = await self.ensure_async(function)(response)

        for name in names:
            for function in reversed(self.after_request_funcs[name]):
                response = await self.ensure_async(function)(response)

        session_ = ctx._session
        if session_ is not None and not self.session_interface.is_null_session(session_):
            await self.ensure_async(self.session_interface.save_session)(self, session_, response)
        return response


def create_app(config: dict[str, Any] | None = None) -> Quart:
    """Create and configure a Quart application instance."""
    appconf = config or load_config()
    if config is not None:
        from miku.ui.i18n import set_supported_locales

        set_supported_locales(appconf.get("display", {}).get("supported_locales"))

    root_dir = Path(__file__).resolve().parent.parent.parent.parent
    template_folder = str(root_dir / "templates")
    static_folder = str(root_dir / "static")

    app = _MikuQuart(
        "miku",
        template_folder=template_folder,
        static_folder=static_folder,
    )
    app.template_context_processors[None] = [
        _lazy_session_template_ctx_processor if proc is _default_template_ctx_processor else proc
        for proc in app.template_context_processors[None]
    ]

    app.debug = appconf.get("server", {}).get("debug", False)
    app.json = PydanticCoreJSONProvider(app)
    quart_conf = appconf.get("quart", {})
    app.config.from_mapping(quart_conf)
    if "RESPONSE_TIMEOUT" not in quart_conf:
        app.config["RESPONSE_TIMEOUT"] = 10800
    if "BODY_TIMEOUT" not in quart_conf:
        app.config["BODY_TIMEOUT"] = 30
    if "MAX_CONTENT_LENGTH" not in quart_conf:
        app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024
    configured_secret = appconf.get("server", {}).get("secret_key")
    if not configured_secret and not app.debug:
        print(
            "[Security] Warning: server.secret_key / QUART_SECRET_KEY is unset; "
            "generating an ephemeral key (CSRF sessions will reset on restart)."
        )
    app.secret_key = configured_secret or os.urandom(32).hex()

    app.session_interface = SecureCookieSessionInterface()
    if "SESSION_COOKIE_HTTPONLY" not in quart_conf:
        app.config["SESSION_COOKIE_HTTPONLY"] = True
    if "SESSION_COOKIE_SAMESITE" not in quart_conf:
        app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    if "SESSION_COOKIE_SECURE" not in quart_conf:
        site_url = str(appconf.get("site", {}).get("site_url", "")).lower()
        app.config["SESSION_COOKIE_SECURE"] = site_url.startswith("https://")

    app.asgi_app = _BodySizeLimitMiddleware(app.asgi_app, app)
    app.asgi_app = _TrustedProxySchemeMiddleware(app.asgi_app)

    return app
