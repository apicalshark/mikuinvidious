# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Centralized safe error catalog and HTML/JSON error response helpers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import pydantic_core
from quart import Response, has_request_context

import miku.state as shared
from miku.ui.i18n import get_translator
from miku.ui.renderer import detect_locale, render_template_with_theme


@dataclass(frozen=True, slots=True)
class ErrorTemplate:
    status: str
    desc: str
    suggest: str | None = None


ERROR_CATALOG: dict[str, ErrorTemplate] = {
    "upstream_not_found": ErrorTemplate(
        status="Content unavailable",
        desc="This content is unavailable or could not be found.",
        suggest=("Please check the link and try again. If the content was removed, it may no longer be accessible."),
    ),
    "upstream_response": ErrorTemplate(
        status="Could not load content",
        desc="Bilibili could not complete this request right now.",
        suggest="Please wait a moment and try again.",
    ),
    "upstream_network": ErrorTemplate(
        status="Connection problem",
        desc="Could not connect to Bilibili right now.",
        suggest="Please check your connection or try again in a moment.",
    ),
    "upstream_timeout": ErrorTemplate(
        status="Request timed out",
        desc="Bilibili took too long to respond.",
        suggest="Please try again in a moment.",
    ),
    "video_unavailable": ErrorTemplate(
        status="Video unavailable",
        desc="This video could not be found or is no longer available.",
        suggest=(
            "It may have been removed, set to private, or restricted in your region. "
            "Please check the link or try again later."
        ),
    ),
    "video_load_failed": ErrorTemplate(
        status="Video load failed",
        desc="Could not load this video right now.",
        suggest="Please try refreshing the page or try again in a moment.",
    ),
    "space_invalid_user": ErrorTemplate(
        status="Creator not found",
        desc="Invalid creator ID.",
    ),
    "space_feed_unavailable": ErrorTemplate(
        status="Could not load creator feed",
        desc="Could not load this creator's uploads right now. Please try again later.",
    ),
    "article_invalid_link": ErrorTemplate(
        status="Article not found",
        desc="This article link is not valid.",
        suggest="Please check the link and try again.",
    ),
    "article_unavailable": ErrorTemplate(
        status="Article not found",
        desc="This article is unavailable or could not be displayed.",
        suggest="It may have been removed or the link may be incorrect. Please check the link and try again.",
    ),
    "article_load_failed": ErrorTemplate(
        status="Could not load article",
        desc="Could not load this article right now.",
        suggest="Please try again in a moment.",
    ),
    "article_export_invalid_format": ErrorTemplate(
        status="Invalid format",
        desc="Unsupported export format",
        suggest=None,
    ),
    "article_export_failed": ErrorTemplate(
        status="Export failed",
        desc="Could not export this article right now.",
        suggest="Please try again in a moment.",
    ),
}


def show_unsafe_error_response() -> bool:
    return bool((shared.appconf.get("site") or {}).get("site_show_unsafe_error_response", False))


def _format_detail(detail: BaseException | str | None) -> str:
    if detail is None:
        return ""
    if isinstance(detail, BaseException):
        return str(detail) or type(detail).__name__
    return str(detail)


def _log_error_detail(
    template_key: str,
    http_status: int,
    raw_detail: str,
    log_context: str | None = None,
) -> None:
    if not raw_detail:
        return
    tag = log_context or "Error"
    print(f"[{tag}] {template_key} ({http_status}): {raw_detail}")


def _translate_message(message: str) -> str:
    if not message:
        return ""
    if not has_request_context():
        return message
    locale = detect_locale()
    return get_translator(locale).gettext(message)


async def render_error_page(
    template_key: str,
    *,
    http_status: int = 500,
    detail: BaseException | str | None = None,
    unsafe_desc: str | None = None,
    log_context: str | None = None,
    suggest: str | None = None,
    render_fn: Callable[..., Awaitable[str]] | None = None,
) -> tuple[str, int]:
    tmpl = ERROR_CATALOG[template_key]
    raw_detail = _format_detail(detail)
    _log_error_detail(template_key, http_status, raw_detail, log_context)

    show_unsafe = show_unsafe_error_response()
    if show_unsafe and raw_detail:
        status_text = raw_detail
        desc_text = unsafe_desc if unsafe_desc is not None else raw_detail
    else:
        status_text = tmpl.status
        desc_text = unsafe_desc if (show_unsafe and unsafe_desc is not None) else tmpl.desc

    suggest_text = suggest if suggest is not None else tmpl.suggest
    renderer: Callable[..., Awaitable[Any]] = render_fn or render_template_with_theme
    html = await renderer(
        "error.html",
        status=status_text,
        desc=desc_text,
        suggest=suggest_text,
    )
    return html, http_status


def json_error_response(
    template_key: str,
    *,
    http_status: int = 500,
    detail: BaseException | str | None = None,
    log_context: str | None = None,
) -> Response:
    tmpl = ERROR_CATALOG[template_key]
    raw_detail = _format_detail(detail)
    _log_error_detail(template_key, http_status, raw_detail, log_context)

    if show_unsafe_error_response() and raw_detail:
        message = raw_detail
    else:
        message = _translate_message(tmpl.desc)

    return Response(
        pydantic_core.to_json({"error": message}),
        status=http_status,
        content_type="application/json",
    )
