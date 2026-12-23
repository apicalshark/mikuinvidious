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
        _("Access denied"),
        _("An upstream server returned an invalid response."),
        _("Article does not exist or parse error"),
        _("Article not found"),
        _("Audio mode load failed"),
        _("Backend server sent an invalid response"),
        _("Bad gateway"),
        _("Bad request"),
        _("Bangumi load failed"),
        _("Bilibili returned empty result (-404)"),
        _("Check your permissions or return to the home page."),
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
        _("Go back and retry using a supported action or link."),
        _("Internal server error. Please try again later or contact the administrator."),
        _("Invalid article ID"),
        _("Invalid format"),
        _("Invalid opus ID"),
        _("Invalid request parameters. Please check and try again."),
        _("Invalid user ID."),
        _("Live list load failed"),
        _("Live load failed"),
        _("Method not allowed"),
        _("Missing or invalid 'url' parameter"),
        _("Network error"),
        _("No search keyword provided."),
        _("No songs found"),
        _("No valid b23.tv or Bilibili URL found in input"),
        _("Not found"),
        _("Page not found (404)"),
        _("Parse error"),
        _("Playlist empty"),
        _("Please check the URL or your request parameters and try again."),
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
        _("Please try again in a moment."),
        _("Please try refreshing the page, or check the server network connection."),
        _("Please wait a moment and try again."),
        _("Redirect response missing Location header"),
        _("Request error"),
        _("Resolution error"),
        _("Search failed"),
        _("Server error"),
        _("Service unavailable"),
        _("Space load failed"),
        _("The article you requested most likely does not exist. Please check your request."),
        _("The request could not be completed."),
        _("The request could not be processed because it is malformed or invalid."),
        _("The requested page could not be found."),
        _("The requested page does not exist."),
        _("The requested resource does not exist."),
        _("The service is temporarily unavailable or under heavy load."),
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
        _("This HTTP method is not supported for the requested URL."),
        _("This video may have been deleted, is under review, or is region-restricted."),
        _("Too many redirects resolving b23.tv shortlink"),
        _("Too many requests"),
        _("Unsupported export format"),
        _("Upstream server rejected or failed the request."),
        _("Upstream server timed out while processing the request. Please try again shortly."),
        _("Upstream timeout (504)"),
        _("User not found"),
        _("Video load failed"),
        _("You do not have permission to access this resource."),
        _("You have sent too many requests in a short period of time."),
    ]
