# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Dummy catalog of backend UI strings for gettext extraction.

Views pass English literals as ``status``/``desc``/``suggest``/``message``/``error``
kwargs; :func:`shared.render_template_with_theme` translates them at the
render choke point via ``get_translator(locale).gettext``. This module is never imported —
it exists so ``pybabel extract`` picks these msgids up into ``messages.pot``.
Upstream/dynamic strings (video titles, ``f"Backend error: {e.msg}"``) are
intentionally absent: ``get_translator(locale).gettext`` returns unknown msgids unchanged.
"""

_ = lambda s: s  # noqa: E731


def _backend_strings():
    _strings = [  # noqa: F841
        _("Access denied"),
        _("An upstream server returned an invalid response."),
        _("Article not found"),
        _("Audio mode load failed"),
        _("Backend server sent an invalid response"),
        _("Bad gateway"),
        _("Bad request"),
        _("Bangumi load failed"),
        _("Bilibili could not complete this request right now."),
        _("Bilibili took too long to respond."),
        _("Check your permissions or return to the home page."),
        _("Connection problem"),
        _("Content unavailable"),
        _("Could not connect to Bilibili right now."),
        _("Could not export this article right now."),
        _("Could not load article"),
        _("Could not load content"),
        _("Could not load creator feed"),
        _("Could not load this article right now."),
        _("Could not load this creator's uploads right now. Please try again later."),
        _("Could not load this video right now."),
        _("Creator not found"),
        _("Export failed"),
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
        _("Invalid creator ID."),
        _("Invalid format"),
        _("Invalid request parameters. Please check and try again."),
        _("Invalid user ID."),
        _("It may have been removed or the link may be incorrect. Please check the link and try again."),
        _(
            "It may have been removed, set to private, or restricted in your region. "
            "Please check the link or try again later."
        ),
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
        _("Please check the author URL and try again."),
        _("Please check the link and try again."),
        _("Please check the link and try again. If the content was removed, it may no longer be accessible."),
        _("Please check the space URL and try again."),
        _("Please check the URL."),
        _("Please check your connection or try again in a moment."),
        _("Please check your network connection or proxy settings."),
        _("Please check your network or try again later."),
        _("Please check your request and try again."),
        _("Please enter a search keyword and try again."),
        _("Please provide a Bilibili or b23.tv link"),
        _("Please try again in a moment."),
        _("Please try refreshing the page or try again in a moment."),
        _("Please wait a moment and try again."),
        _("Redirect response missing Location header"),
        _("Request error"),
        _("Request timed out"),
        _("Resolution error"),
        _("Search failed"),
        _("Server error"),
        _("Service unavailable"),
        _("Space load failed"),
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
        _("This article is unavailable or could not be displayed."),
        _("This article link is not valid."),
        _(
            "This content is usually unavailable in your region or has been removed by Bilibili. "
            "Please try again later."
        ),
        _("This content is unavailable or could not be found."),
        _("This content may be region-restricted or removed."),
        _("This HTTP method is not supported for the requested URL."),
        _("This video could not be found or is no longer available."),
        _("Too many redirects resolving b23.tv shortlink"),
        _("Too many requests"),
        _("Unsupported export format"),
        _("User not found"),
        _("Video load failed"),
        _("Video unavailable"),
        _("You do not have permission to access this resource."),
        _("You have sent too many requests in a short period of time."),
    ]
