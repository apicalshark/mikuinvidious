# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Dummy catalog of backend UI strings for gettext extraction.

Views pass English literals as ``status``/``desc``/``suggest``/``message``/``error``
kwargs; :func:`shared.render_template_with_theme` translates them at the
render choke point via ``gettext_msg``. This module is never imported —
it exists so ``pybabel extract`` picks these msgids up into ``messages.pot``.
Upstream/dynamic strings (video titles, ``f"Backend error: {e.msg}"``) are
intentionally absent: ``gettext_msg`` returns unknown msgids unchanged.
"""

_ = lambda s: s  # noqa: E731


def _backend_strings():
    _strings = [  # noqa: F841
        _("Article does not exist or parse error"),
        _("Article not found"),
        _("Audio mode load failed"),
        _("Backend server sent an invalid response"),
        _("Bad request"),
        _("Bangumi load failed"),
        _("Bilibili returned empty result (-404)"),
        _("Failed to export article"),
        _("Failed to fetch the live list. Please try again later."),
        _("Failed to fetch this user's profile. Please try again later."),
        _("Failed to load bangumi info. Please check your network or try again later."),
        _("Failed to load the live room. Please check your network or try again later."),
        _("Failed to reach b23.tv. Please try again later."),
        _("Failed to resolve the redirect target."),
        _("Failed to resolve the short link."),
        _("Failed to resolve the short link. Please check your network connection or proxy settings."),
        _("Failed to resolve URL"),
        _("Internal server error. Please try again later or contact the administrator."),
        _("Invalid article ID"),
        _("Invalid format"),
        _("Invalid opus ID"),
        _("Invalid request parameters. Please check and try again."),
        _("Invalid user ID."),
        _("Live list load failed"),
        _("Live load failed"),
        _("Missing or invalid 'url' parameter"),
        _("Network error"),
        _("No search keyword provided."),
        _("No songs found"),
        _("No valid b23.tv or Bilibili URL found in input"),
        _("Not found"),
        _("Page not found (404)"),
        _("Parse error"),
        _("Playlist empty"),
        _("Please check the URL."),
        _("Please check the article URL and try again."),
        _("Please check the author URL and try again."),
        _("Please check the opus URL and try again."),
        _("Please check the space URL and try again."),
        _("Please check your network connection or proxy settings."),
        _("Please check your network or try again later."),
        _("Please check your request and try again."),
        _("Please enter a search keyword and try again."),
        _("Please provide a Bilibili or b23.tv link"),
        _("Please try refreshing the page, or check the server network connection."),
        _("Redirect response missing Location header"),
        _("Resolution error"),
        _("Search failed"),
        _("Server error"),
        _("Space load failed"),
        _("The article you requested most likely does not exist. Please check your request."),
        _("The requested page could not be found."),
        _("The requested page does not exist."),
        _("The requested resource does not exist."),
        _(
            "The video/article you requested most likely does not exist. "
            "Please check your request. If you believe this is a site issue, "
            "please contact the administrator."
        ),
        _(
            "This content is usually unavailable in your region or has been removed by Bilibili. "
            "Please try again later."
        ),
        _("This content may be region-restricted or removed."),
        _("This video may have been deleted, is under review, or is region-restricted."),
        _("Too many redirects resolving b23.tv shortlink"),
        _("Unsupported export format"),
        _("Upstream server rejected or failed the request."),
        _("Upstream server timed out while processing the request. Please try again shortly."),
        _("Upstream timeout (504)"),
        _("User not found"),
        _("Video load failed"),
    ]
