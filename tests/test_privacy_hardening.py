# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import http.cookiejar
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import miku.state as shared
from miku.api.client import RequestSettings, normalize_proxy_url
from miku.app import app
from miku.core.fingerprints import CLIENT_FORWARD_HEADER_PROFILES, apply_forwarded_client_headers
from miku.media.b23_resolver import strip_bilibili_tracking_params
from miku.media.extra import article_to_html, opus_modules_to_html
from miku.media.refresher import configure_proxy_from_config
from miku.services.network import Network, close_global_client
from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT / "templates"
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
BANGUMI_JS = ROOT / "static" / "themes" / "modern" / "js" / "bangumi.js"
WATCH_HISTORY_JS = ROOT / "static" / "themes" / "modern" / "js" / "watch_history.js"
HISTORY_PAGE_JS = ROOT / "static" / "themes" / "modern" / "js" / "history_page.js"
READER_JS = ROOT / "static" / "themes" / "modern" / "js" / "reader.js"
PLAYER_UI_MENUS_JS = ROOT / "static" / "themes" / "modern" / "js" / "player_ui_menus.js"
SHARE_JS = ROOT / "static" / "themes" / "modern" / "js" / "share.js"


class TestProxyClientHeaderForwarding(unittest.TestCase):
    def test_apply_forwarded_client_headers_profiles_strip_identity_and_session_headers(self):
        client_headers = {
            "Range": "bytes=0-1023",
            "If-Range": '"etag-abc"',
            "If-Modified-Since": "Wed, 21 Oct 2015 07:28:00 GMT",
            "If-None-Match": '"v1"',
            "X-Playback-Session-Id": "session-123",
            "Cookie": "SESSDATA=secret; lang=en",
            "Authorization": "Bearer secret",
            "User-Agent": "CustomBrowser/9.9",
            "X-Forwarded-For": "203.0.113.5",
            "Accept-Language": "de-DE,de;q=0.9",
            "Referer": "https://private.example/secret",
            "Sec-CH-UA": '"Chromium";v="120"',
        }
        forbidden = (
            "x-playback-session-id",
            "cookie",
            "authorization",
            "user-agent",
            "x-forwarded-for",
            "accept-language",
            "referer",
            "sec-ch-ua",
        )

        for profile_name, allowed in CLIENT_FORWARD_HEADER_PROFILES.items():
            with self.subTest(profile=profile_name):
                upstream = {"Host": "cdn.bilivideo.com"}
                apply_forwarded_client_headers(upstream, client_headers, profile_name)
                for h in forbidden:
                    self.assertNotIn(h, upstream)

                for h in ("range", "if-range", "if-modified-since", "if-none-match"):
                    if h in allowed:
                        self.assertIn(h, upstream)
                    else:
                        self.assertNotIn(h, upstream)

    def test_apply_forwarded_client_headers_unknown_profile_raises(self):
        with self.assertRaises(ValueError):
            apply_forwarded_client_headers({}, {}, "unknown_profile")


class TestNoReferrerAndExternalLinks(unittest.IsolatedAsyncioTestCase):
    async def test_referrer_policy_header_and_meta_tag(self):
        client = app.test_client()
        resp = await client.get("/licenses")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Referrer-Policy"), "no-referrer")
        html = await resp.get_data(as_text=True)
        self.assertIn('<meta name="referrer" content="no-referrer" />', html)

    def test_templates_no_legacy_meta_never_and_external_links_hardened(self):
        external_anchor_re = re.compile(r"<a\b[^>]*\bhref\s*=\s*\"https?://[^\"]+\"[^>]*>", re.IGNORECASE)
        for tpl in sorted(TEMPLATES_DIR.rglob("*.html")):
            content = tpl.read_text(encoding="utf-8")
            self.assertNotIn(
                'content="never"',
                content,
                f"Legacy meta referrer=never found in {tpl.relative_to(ROOT)}",
            )
            for match in external_anchor_re.finditer(content):
                tag = match.group(0)
                self.assertIn(
                    "noopener",
                    tag,
                    f"External link missing noopener in {tpl.relative_to(ROOT)}: {tag}",
                )
                self.assertIn(
                    "noreferrer",
                    tag,
                    f"External link missing noreferrer in {tpl.relative_to(ROOT)}: {tag}",
                )

    def test_licenses_uses_https_and_caddyfiles_use_no_referrer(self):
        licenses = (TEMPLATES_DIR / "themes" / "modern" / "licenses.html").read_text(encoding="utf-8")
        self.assertNotIn('href="http://', licenses)
        self.assertNotIn("djlint:off H022", licenses)

        for rel_path in ("Caddyfile.example", "example/docker/Caddyfile.prod.example"):
            text = (ROOT / rel_path).read_text(encoding="utf-8")
            self.assertIn('Referrer-Policy "no-referrer"', text, rel_path)


class TestNyaaOptInAndOnDemand(unittest.TestCase):
    def test_nyaa_bangumi_defaults_false_in_sample_and_compose(self):
        sample = (ROOT / "config.toml.sample").read_text(encoding="utf-8")
        self.assertRegex(sample, r"(?m)^nyaa_bangumi\s*=\s*false\b")

        compose = (ROOT / "compose.yml").read_text(encoding="utf-8")
        self.assertIn("NYAA_BANGUMI=false", compose)

    def test_bangumi_js_loads_nyaa_only_on_click_and_supports_retry(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const container = new MockEl("div");
container.id = "nyaa-sidebar-container";
container.dataset = {{ nyaaSsid: "12345" }};
container.replaceChildren = function (...nodes) {{
  this.children = [];
  for (const n of nodes) this.appendChild(n);
}};

const searchBtn = new MockEl("button");
searchBtn.id = "nyaa-search-btn";
const loadingState = new MockEl("div");
loadingState.id = "nyaa-loading-state";
loadingState.classList.add("hidden");
loadingState.cloneNode = function () {{
  const c = new MockEl("div");
  c.classList.add("hidden");
  c.cloneNode = loadingState.cloneNode;
  return c;
}};

const byId = {{
  "nyaa-sidebar-container": container,
  "nyaa-search-btn": searchBtn,
  "nyaa-loading-state": loadingState,
}};

const doc = new EventTarget();
doc.readyState = "loading";
doc.getElementById = (id) => byId[id] || null;
doc.createElement = (tag) => new MockEl(tag);
doc.querySelector = () => null;
doc.querySelectorAll = () => [];

let fetchCalls = 0;
let resolveFirst = null;
const fetchedUrls = [];
globalThis.fetch = (url) => {{
  fetchCalls += 1;
  fetchedUrls.push(url);
  if (fetchCalls === 1) {{
    return new Promise((resolve) => {{ resolveFirst = resolve; }});
  }}
  return Promise.resolve({{
    ok: true,
    json: async () => ({{ sidebar_html: '<div class="nyaa-item">Result 1</div>', ep_torrents: {{}} }}),
  }});
}};

globalThis.document = doc;
globalThis.window = {{
  I18n: {{ t: (s) => s }},
  helpers: {{ announce: () => {{}} }},
}};
globalThis.I18n = globalThis.window.I18n;

eval(fs.readFileSync({str(BANGUMI_JS)!r}, "utf8"));

(async () => {{
  doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(fetchCalls, 0, "Nyaa must NOT auto-fetch on DOMContentLoaded");

  // First click starts fetch; second click while in-flight is ignored
  searchBtn.dispatchEvent(new Event("click"));
  searchBtn.dispatchEvent(new Event("click"));
  assert.strictEqual(fetchCalls, 1, "Duplicate clicks while in-flight must not trigger extra fetches");
  assert.strictEqual(fetchedUrls[0], "/bangumi/api/nyaa/12345");
  assert.strictEqual(searchBtn.disabled, true);

  // Fail first fetch -> renders alert with Retry button
  resolveFirst({{ ok: false, status: 502 }});
  await new Promise((r) => setTimeout(r, 15));
  const alertEl = container.children.find((c) => c.getAttribute("role") === "alert");
  assert.ok(alertEl, "Expected accessible role=alert on fetch failure");
  const retryBtn = alertEl.children.find((c) => c.tagName === "BUTTON");
  assert.ok(retryBtn, "Expected Retry button in error alert");

  // Retry succeeds
  retryBtn.dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(fetchCalls, 2);
  assert.ok(container.innerHTML.includes("Result 1"));
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)


class TestSocks5RemoteDnsDefault(unittest.TestCase):
    def test_normalize_proxy_url_upgrades_socks5_and_preserves_others(self):
        cases = (
            ("socks5://127.0.0.1:1080", "socks5h://127.0.0.1:1080"),
            ("SOCKS5://user:pass@proxy.internal:1080", "socks5h://user:pass@proxy.internal:1080"),
            ("socks5://[::1]:1080", "socks5h://[::1]:1080"),
            ("socks5h://127.0.0.1:1080", "socks5h://127.0.0.1:1080"),
            ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
            ("https://proxy.example:8443", "https://proxy.example:8443"),
            ("socks4://127.0.0.1:1080", "socks4a://127.0.0.1:1080"),
            ("SOCKS4://uid@proxy.internal:1080", "socks4a://uid@proxy.internal:1080"),
            ("socks4a://127.0.0.1:1080", "socks4a://127.0.0.1:1080"),
            ("", None),
            ("   ", None),
            (None, None),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_proxy_url(raw), expected)

    def test_request_settings_and_refresher_normalize_socks5(self):
        rs = RequestSettings()
        prev_proxy = rs.get_proxy()
        try:
            rs.set_proxy("socks5://user:pass@127.0.0.1:1080")
            self.assertEqual(rs.get_proxy(), "socks5h://user:pass@127.0.0.1:1080")

            rs.set_proxy("socks4://uid@127.0.0.1:1080")
            self.assertEqual(rs.get_proxy(), "socks4a://uid@127.0.0.1:1080")

            with tempfile.TemporaryDirectory() as tmpdir:
                cfg = Path(tmpdir) / "config.toml"
                cfg.write_text('[proxy]\nproxy_url = "socks5://127.0.0.1:1080"\n', encoding="utf-8")
                with patch("miku.services.network.configure_bilibili_api_proxy") as mock_cfg:
                    resolved = configure_proxy_from_config(cfg)
                    self.assertEqual(resolved, "socks5h://127.0.0.1:1080")
                    mock_cfg.assert_called_once_with("socks5h://127.0.0.1:1080")
        finally:
            rs.set_proxy(prev_proxy)


class TestSharedBilibiliUrlCleaning(unittest.IsolatedAsyncioTestCase):
    def test_strip_bilibili_tracking_params_keeps_functional_and_drops_tracking(self):
        cleaned = strip_bilibili_tracking_params(
            "p=2&t=45&spm_id_from=333.999.0.0&vd_source=deadbeef&buvid=xyz&utm_source=app",
            resource_type="video",
        )
        self.assertEqual(cleaned, "p=2&t=45")

    async def test_bili_locale_redirect_strips_tracking_params(self):
        client = app.test_client()
        resp = await client.get("/en/video/BV1xx411c7mD?p=2&t=30&spm_id_from=333.999&vd_source=abc")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/video/BV1xx411c7mD?p=2&t=30")

        resp_search = await client.get("/en/search?q=miku&spm_id_from=333.1&vd_source=abc")
        self.assertEqual(resp_search.status_code, 302)
        self.assertEqual(resp_search.headers.get("Location"), "/search?q=miku")

        resp_unknown = await client.get("/en/blackboard/promo?q=miku&spm_id_from=333.1")
        self.assertEqual(resp_unknown.status_code, 302)
        self.assertEqual(resp_unknown.headers.get("Location"), "/blackboard/promo")

    async def test_search_fallback_cleans_unresolvable_bilibili_url(self):
        client = app.test_client()
        raw_url = "https://www.bilibili.com/blackboard/activity-xyz.html?spm_id_from=333.1&vd_source=abc"
        fake_res = {"status": "error", "local_path": ""}
        search_mock = AsyncMock(return_value={"result": [], "numPages": 0, "numResults": 0})
        with (
            patch("miku.views.home.resolve_b23_target", new=AsyncMock(return_value=fake_res)),
            patch("miku.views.home.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.views.home.cache_set", new=AsyncMock(return_value=None)),
            patch("miku.views.home.search.search_by_type", new=search_mock),
        ):
            resp = await client.get(f"/search?q={raw_url}")
        self.assertEqual(resp.status_code, 200)
        search_mock.assert_awaited_once()
        searched_keyword = search_mock.await_args.kwargs.get("keyword") or search_mock.await_args.args[0]
        self.assertEqual(searched_keyword, "https://www.bilibili.com/blackboard/activity-xyz.html")

    def test_article_and_opus_html_strip_bilibili_tracking_params_and_preserve_fragments(self):
        raw_html = (
            '<div id="read-article-holder">'
            '<p><a href="https://www.bilibili.com/video/BV1xx411c7mD?p=2&amp;spm_id_from=333.1&amp;vd_source=xyz#reply">vid</a>'
            '<a href="https://www.bilibili.com/blackboard/topic.html?spm_id_from=333.1&amp;vd_source=xyz#top">topic</a>'
            '<a href="https://b23.tv/abc123?foo=bar">short</a>'
            '<a href="https://sub.b23.tv/AbC12345/?spm_id_from=1#frag">subshort</a>'
            '<a href="https://acg.tv/u12345?spm_id_from=1">acgshort</a>'
            '<a href="https://b22.top/XyZ789#part">b22short</a>'
            '<a href="https://b23.tv/ab">too-short</a>'
            '<a href="https://b23.tv/abc123/extra">multi-seg</a>'
            '<a href="https://evilb23.tv/abc123">lookalike</a>'
            '<a href="https://example.org/page?utm_source=keep">ext</a></p>'
            "</div>"
        )
        cleaned_article = article_to_html(raw_html)
        self.assertIn('href="/video/BV1xx411c7mD:1#reply"', cleaned_article)
        self.assertIn('href="/blackboard/topic.html#top"', cleaned_article)
        self.assertNotIn("spm_id_from", cleaned_article)
        self.assertNotIn("vd_source", cleaned_article)
        self.assertIn('href="/b23/abc123"', cleaned_article)
        self.assertIn('href="/b23/AbC12345#frag"', cleaned_article)
        self.assertIn('href="/b23/u12345?host=acg.tv"', cleaned_article)
        self.assertIn('href="/b23/XyZ789?host=b22.top#part"', cleaned_article)
        self.assertNotIn("https://b23.tv/abc123?foo=bar", cleaned_article)
        self.assertNotIn("https://b23.tv/ab", cleaned_article)
        self.assertNotIn("https://b23.tv/abc123/extra", cleaned_article)
        self.assertIn("too-short", cleaned_article)
        self.assertIn("multi-seg", cleaned_article)
        self.assertIn('href="https://evilb23.tv/abc123"', cleaned_article)
        self.assertIn("https://example.org/page?utm_source=keep", cleaned_article)

        modules = [
            {
                "module_type": "MODULE_TYPE_CONTENT",
                "module_content": {
                    "paragraphs": [
                        {
                            "para_type": 1,
                            "text": {
                                "nodes": [
                                    {
                                        "type": "TEXT_NODE_TYPE_RICH",
                                        "rich": {
                                            "type": "RICH_TEXT_NODE_TYPE_WEB",
                                            "text": "Watch",
                                            "jump_url": "https://www.bilibili.com/video/BV1xx411c7mD?t=12&spm_id_from=333.9#sec",
                                        },
                                    },
                                    {
                                        "type": "TEXT_NODE_TYPE_RICH",
                                        "rich": {
                                            "type": "RICH_TEXT_NODE_TYPE_WEB",
                                            "text": "Short",
                                            "jump_url": "https://b23.tv/XyZ987654?share_source=copy_web#part2",
                                        },
                                    },
                                ]
                            },
                        }
                    ]
                },
            }
        ]
        cleaned_opus = opus_modules_to_html(modules)
        self.assertIn('href="/video/BV1xx411c7mD?t=12#sec"', cleaned_opus)
        self.assertIn('href="/b23/XyZ987654#part2"', cleaned_opus)
        self.assertNotIn("spm_id_from", cleaned_opus)
        self.assertNotIn("share_source", cleaned_opus)

    def test_article_and_opus_fail_closed_on_unrecognized_shortlinks(self):
        from miku.media.extra import _rewrite_bilibili_link

        unrecognized = (
            "https://b23.tv/ab?spm_id_from=333.1&vd_source=track1",
            "https://b23.tv/abc123/extra?share_source=copy_web",
            "https://acg.tv/a/b/c?spm_id_from=333.2",
            "https://b22.top/toolong123456789?vd_source=track2",
            "https://sub.b23.tv/?utm_source=app",
        )
        for url in unrecognized:
            with self.subTest(unrecognized_url=url):
                self.assertIsNone(_rewrite_bilibili_link(url))

        # Valid shortlinks, bilibili.com rewrites, and third-party URLs still work
        self.assertEqual(_rewrite_bilibili_link("https://b23.tv/AbC12345?spm_id_from=1"), "/b23/AbC12345")
        self.assertEqual(
            _rewrite_bilibili_link("https://example.org/page?utm_source=keep"),
            "https://example.org/page?utm_source=keep",
        )

        raw_article = (
            '<div id="read-article-holder">'
            "<p>"
            '<a href="https://b23.tv/ab?spm_id_from=333.1"><strong>Bold</strong> <em>label</em></a> '
            '<a href="https://acg.tv/a/b?vd_source=xyz">acg-bad</a> '
            '<a href="https://b22.top/toolong123456789?share_source=copy">b22-bad</a> '
            '<a href="https://b23.tv/ab?spm_id_from=empty"></a>'
            '<a href="https://b23.tv/Valid999?spm_id_from=1">valid-short</a>'
            "</p>"
            "</div>"
        )
        cleaned_article = article_to_html(raw_article)
        self.assertIn("<strong>Bold</strong> <em>label</em>", cleaned_article)
        self.assertIn("acg-bad", cleaned_article)
        self.assertIn("b22-bad", cleaned_article)
        self.assertIn('href="/b23/Valid999"', cleaned_article)
        for leaked in ("b23.tv", "acg.tv", "b22.top", "spm_id_from", "vd_source", "share_source"):
            self.assertNotIn(leaked, cleaned_article)
        # Only the valid shortlink anchor remains
        self.assertEqual(cleaned_article.count("<a "), 1)

        opus_modules = [
            {
                "module_type": "MODULE_TYPE_CONTENT",
                "module_content": {
                    "paragraphs": [
                        {
                            "para_type": 1,
                            "text": {
                                "nodes": [
                                    {
                                        "type": "TEXT_NODE_TYPE_RICH",
                                        "rich": {
                                            "type": "RICH_TEXT_NODE_TYPE_WEB",
                                            "text": "BadRich",
                                            "jump_url": "https://acg.tv/x/y?spm_id_from=333.9",
                                        },
                                    },
                                    {
                                        "type": "TEXT_NODE_TYPE_HYPERLINK",
                                        "word": {
                                            "words": "BadHyperlink",
                                            "style": {"bold": True},
                                        },
                                        "link": {
                                            "url": "https://b22.top/ab?vd_source=secret",
                                        },
                                    },
                                    {
                                        "type": "TEXT_NODE_TYPE_HYPERLINK",
                                        "word": {
                                            "words": "GoodHyperlink",
                                        },
                                        "link": {
                                            "url": "https://b23.tv/Good1234?spm_id_from=333.9",
                                        },
                                    },
                                ]
                            },
                        }
                    ]
                },
            }
        ]
        cleaned_opus = opus_modules_to_html(opus_modules)
        self.assertIn("BadRich", cleaned_opus)
        self.assertIn("<strong>BadHyperlink</strong>", cleaned_opus)
        self.assertIn('href="/b23/Good1234"', cleaned_opus)
        self.assertIn(">GoodHyperlink</a>", cleaned_opus)
        for leaked in ("acg.tv", "b22.top", "spm_id_from", "vd_source"):
            self.assertNotIn(leaked, cleaned_opus)
        self.assertEqual(cleaned_opus.count("<a "), 1)

    def test_rewrite_bilibili_link_normalizes_leading_slashes_and_backslashes(self):
        from miku.media.extra import _rewrite_bilibili_link

        cases = [
            ("https://www.bilibili.com//evil.com/path?spm_id_from=1#frag", "/evil.com/path#frag"),
            ("https://www.bilibili.com///evil.com/path", "/evil.com/path"),
            ("https://www.bilibili.com/\\evil.com/path?spm_id_from=1", "/evil.com/path"),
            ("https://www.bilibili.com//", "/"),
            ("https://www.bilibili.com/\\", "/"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(_rewrite_bilibili_link(raw), expected)

        article_html = article_to_html(
            '<div id="read-article-holder">'
            '<p><a href="https://www.bilibili.com//evil.com/path?spm_id_from=1">dbl</a>'
            '<a href="https://www.bilibili.com/\\evil.com/bs">bs</a></p>'
            "</div>"
        )
        self.assertIn('href="/evil.com/path"', article_html)
        self.assertIn('href="/evil.com/bs"', article_html)
        self.assertNotIn('href="//evil.com', article_html)

        opus_html = opus_modules_to_html(
            [
                {
                    "module_type": "MODULE_TYPE_CONTENT",
                    "module_content": {
                        "paragraphs": [
                            {
                                "para_type": 1,
                                "text": {
                                    "nodes": [
                                        {
                                            "type": "TEXT_NODE_TYPE_RICH",
                                            "rich": {
                                                "type": "RICH_TEXT_NODE_TYPE_WEB",
                                                "text": "Dbl",
                                                "jump_url": "https://www.bilibili.com//evil.com/opus?spm_id_from=1",
                                            },
                                        }
                                    ]
                                },
                            }
                        ]
                    },
                }
            ]
        )
        self.assertIn('href="/evil.com/opus"', opus_html)
        self.assertNotIn('href="//evil.com', opus_html)

    def test_media_proxy_header_profiles_strip_conditional_headers(self):
        from miku.core.fingerprints import CLIENT_FORWARD_HEADER_PROFILES, apply_forwarded_client_headers

        self.assertEqual(CLIENT_FORWARD_HEADER_PROFILES["dash_track"], frozenset())
        self.assertEqual(CLIENT_FORWARD_HEADER_PROFILES["progressive_vod"], frozenset({"range", "if-range"}))

        incoming = {
            "Range": "bytes=0-10",
            "If-Range": '"tag"',
            "If-None-Match": '"etag-1"',
            "If-Modified-Since": "Wed, 21 Oct 2015 07:28:00 GMT",
        }
        dash_out = apply_forwarded_client_headers({}, incoming, "dash_track")
        self.assertEqual(dash_out, {})
        vod_out = apply_forwarded_client_headers({}, incoming, "progressive_vod")
        self.assertEqual(vod_out, {"range": "bytes=0-10", "if-range": '"tag"'})

    async def test_centralized_cache_isolation_and_vary_policy(self):
        client = app.test_client()

        # 1. HTML pages receive private, no-store and Vary: Cookie, Accept-Language
        for path in ("/licenses", "/preferences", "/history"):
            with self.subTest(html_path=path):
                resp = await client.get(path)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.get("Cache-Control"), "private, no-store")
                vary_tokens = [
                    t.strip().lower() for h in resp.headers.getlist("Vary") for t in h.split(",") if t.strip()
                ]
                self.assertIn("cookie", vary_tokens)
                self.assertIn("accept-language", vary_tokens)
                self.assertEqual(len(vary_tokens), len(set(vary_tokens)))

        # 2. Set-Cookie responses (via ?lang= or POST /set_lang) enforce private, no-store + Vary
        resp_lang_query = await client.get("/licenses?lang=ja")
        self.assertEqual(resp_lang_query.status_code, 200)
        self.assertTrue(any("lang=ja" in c for c in resp_lang_query.headers.getlist("Set-Cookie")))
        self.assertEqual(resp_lang_query.headers.get("Cache-Control"), "private, no-store")
        vary_q = [t.strip().lower() for h in resp_lang_query.headers.getlist("Vary") for t in h.split(",") if t.strip()]
        self.assertIn("cookie", vary_q)
        self.assertIn("accept-language", vary_q)

        resp_set_lang = await client.post("/set_lang", headers={"Sec-Fetch-Site": "same-origin"}, form={"lang": "en"})
        self.assertEqual(resp_set_lang.status_code, 302)
        self.assertEqual(resp_set_lang.headers.get("Cache-Control"), "private, no-store")
        vary_post = [
            t.strip().lower() for h in resp_set_lang.headers.getlist("Vary") for t in h.split(",") if t.strip()
        ]
        self.assertIn("cookie", vary_post)
        self.assertIn("accept-language", vary_post)

        # 3. Static routes preserve explicit Cache-Control without adding Vary: Cookie
        for static_path in ("/static/favicon.svg", "/site.webmanifest", "/favicon.ico"):
            with self.subTest(static_path=static_path):
                resp = await client.get(static_path)
                self.assertEqual(resp.status_code, 200)
                self.assertNotEqual(resp.headers.get("Cache-Control"), "private, no-store")
                vary_tokens = [
                    t.strip().lower() for h in resp.headers.getlist("Vary") for t in h.split(",") if t.strip()
                ]
                self.assertNotIn("cookie", vary_tokens)

        # 4. Vary token merging is case-insensitive and avoids duplicates
        from miku.app import apply_cache_isolation_headers
        from quart import Response as QuartResponse

        async with app.test_request_context("/licenses"):
            r = QuartResponse("<html>ok</html>", content_type="text/html; charset=utf-8")
            r.headers["Vary"] = "accept-language, Accept-Encoding"
            r = await apply_cache_isolation_headers(r)
            self.assertEqual(r.headers.get("Cache-Control"), "private, no-store")
            self.assertEqual(r.headers.get("Vary"), "accept-language, Accept-Encoding, Cookie")

        # 5. Media proxy responses with explicit Cache-Control are preserved without Vary: Cookie
        async with app.test_request_context("/dash/test/0/video/80/7/sig"):
            r_media = QuartResponse(b"chunk", status=206, content_type="video/mp4")
            r_media.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            r_media = await apply_cache_isolation_headers(r_media)
            self.assertEqual(r_media.headers.get("Cache-Control"), "public, max-age=31536000, immutable")
            self.assertNotIn("Vary", r_media.headers)


class TestWatchHistoryOptInPage(unittest.TestCase):
    def test_history_page_shows_opt_in_button_when_disabled_and_empty(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

const elements = {{
  "history-grid": new MockEl("div"),
  "history-empty-state": new MockEl("div"),
  "history-empty-title": new MockEl("h2"),
  "history-empty-desc": new MockEl("p"),
  "history-enable-btn": new MockEl("button"),
  "history-retention-notice": new MockEl("span"),
  "history-tab-count": new MockEl("span"),
}};
elements["history-enable-btn"].classList.add("hidden");

const lsMap = new Map();
const doc = new EventTarget();
doc.getElementById = (id) => elements[id] || null;
doc.createElement = (tag) => new MockEl(tag);
doc.createDocumentFragment = () => ({{ children: [], appendChild(c) {{ this.children.push(c); return c; }} }});
doc.title = "";
globalThis.document = doc;
globalThis.window = {{
  localStorage: {{
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  }},
  location: {{ search: "", hash: "", pathname: "/history" }},
  history: {{ replaceState() {{}} }},
  addEventListener() {{}},
}};
globalThis.localStorage = globalThis.window.localStorage;
globalThis.indexedDB = {{
  open() {{
    const db = {{
      objectStoreNames: {{ contains: () => true }},
      transaction() {{
        const store = {{
          getAll() {{
            const req = {{ onsuccess: null, result: [] }};
            queueMicrotask(() => req.onsuccess && req.onsuccess());
            return req;
          }},
        }};
        const tx = {{ oncomplete: null, objectStore: () => store }};
        queueMicrotask(() => queueMicrotask(() => tx.oncomplete && tx.oncomplete()));
        return tx;
      }},
    }};
    const req = {{ result: db, onsuccess: null }};
    queueMicrotask(() => req.onsuccess && req.onsuccess());
    return req;
  }},
}};

eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
globalThis.helpers = globalThis.window.helpers;
globalThis.I18n = globalThis.window.I18n;
eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));
eval(fs.readFileSync({str(HISTORY_PAGE_JS)!r}, "utf8"));

(async () => {{
  const H = window.MikuWatchHistory;
  assert.strictEqual(H.isEnabled(), false);
  assert.strictEqual(H.getRetention(), "30d");

  doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 25));

  assert.strictEqual(elements["history-enable-btn"].classList.contains("hidden"), false);
  assert.strictEqual(elements["history-empty-title"].textContent, "Watch history is off");

  elements["history-enable-btn"].dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 15));

  assert.strictEqual(H.isEnabled(), true);
  assert.strictEqual(elements["history-enable-btn"].classList.contains("hidden"), true);
  assert.strictEqual(elements["history-empty-title"].textContent, "No watch history");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)

    def test_history_page_skips_indexeddb_when_disabled_and_defers_on_subscriptions_tab(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

function runHistoryEnv({{ search = "", hasDatabasesApi = true, existingDbs = [], initialLs = {{}} }} = {{}}) {{
  const tabHistory = new MockEl("button");
  tabHistory.dataset = {{ libraryTab: "history" }};
  const tabSubs = new MockEl("button");
  tabSubs.dataset = {{ libraryTab: "subscriptions" }};
  const elements = {{
    "library-tablist": new MockEl("div"),
    "tab-history": tabHistory,
    "tab-subscriptions": tabSubs,
    "panel-history": new MockEl("div"),
    "panel-subscriptions": new MockEl("div"),
    "history-grid": new MockEl("div"),
    "history-empty-state": new MockEl("div"),
    "history-empty-title": new MockEl("h2"),
    "history-empty-desc": new MockEl("p"),
    "history-enable-btn": new MockEl("button"),
    "history-retention-notice": new MockEl("span"),
    "history-tab-count": new MockEl("span"),
    "history-import-btn": new MockEl("button"),
    "history-import-input": new MockEl("input"),
  }};
  elements["history-enable-btn"].classList.add("hidden");

  const lsMap = new Map(Object.entries(initialLs));
  let idbOpenCalls = 0;
  const storedEntries = [];

  const doc = new EventTarget();
  doc.getElementById = (id) => elements[id] || null;
  doc.createElement = (tag) => new MockEl(tag);
  doc.createDocumentFragment = () => ({{ children: [], appendChild(c) {{ this.children.push(c); return c; }} }});
  doc.title = "";

  const win = {{
    localStorage: {{
      getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
      setItem: (k, v) => lsMap.set(k, String(v)),
      removeItem: (k) => lsMap.delete(k),
    }},
    location: {{ search, hash: "", pathname: "/history" }},
    history: {{ replaceState() {{}} }},
    addEventListener() {{}},
  }};

  const idb = {{
    open() {{
      idbOpenCalls += 1;
      const db = {{
        objectStoreNames: {{ contains: () => true }},
        transaction() {{
          const store = {{
            getAll() {{
              const req = {{ onsuccess: null, result: storedEntries.slice() }};
              queueMicrotask(() => req.onsuccess && req.onsuccess());
              return req;
            }},
            put(entry) {{
              storedEntries.push(entry);
            }},
            clear() {{
              storedEntries.length = 0;
            }},
          }};
          const tx = {{ oncomplete: null, objectStore: () => store }};
          queueMicrotask(() => queueMicrotask(() => tx.oncomplete && tx.oncomplete()));
          return tx;
        }},
      }};
      const req = {{ result: db, onsuccess: null }};
      queueMicrotask(() => req.onsuccess && req.onsuccess());
      return req;
    }},
  }};
  if (hasDatabasesApi) {{
    idb.databases = async () => existingDbs.slice();
  }}

  globalThis.document = doc;
  globalThis.window = win;
  globalThis.localStorage = win.localStorage;
  globalThis.indexedDB = idb;

  eval(fs.readFileSync({str(HELPERS_JS)!r}, "utf8"));
  eval(fs.readFileSync({str(HELPERS_JS.with_name("scroll_paginator.js"))!r}, "utf8"));
  globalThis.helpers = globalThis.window.helpers;
  globalThis.I18n = globalThis.window.I18n;
  eval(fs.readFileSync({str(WATCH_HISTORY_JS)!r}, "utf8"));
  eval(fs.readFileSync({str(HISTORY_PAGE_JS)!r}, "utf8"));

  return {{ elements, lsMap, getOpenCalls: () => idbOpenCalls, doc, H: window.MikuWatchHistory }};
}}

(async () => {{
  // 1. Disabled & no existing DB -> indexedDB.open is NEVER called on load
  const e1 = runHistoryEnv({{ hasDatabasesApi: true, existingDbs: [] }});
  e1.doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 30));
  assert.strictEqual(e1.getOpenCalls(), 0, "Must not open IndexedDB when disabled and no DB exists");
  assert.strictEqual(e1.elements["history-enable-btn"].classList.contains("hidden"), false);

  // Clicking enable opens DB and loads entries
  e1.elements["history-enable-btn"].dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(e1.getOpenCalls() >= 1, "Enabling watch history should load entries");

  // saveProgress writes marker; clearAll removes marker
  await e1.H.saveProgress({{ vid: "BV1xx411c7mD", title: "Test", position: 10, duration: 100 }});
  assert.strictEqual(e1.lsMap.get("miku_watch_history_has_db"), "1");
  await e1.H.clearAll();
  assert.strictEqual(e1.lsMap.has("miku_watch_history_has_db"), false);

  // 2. ?tab=subscriptions defers loadEntries even when enabled until history tab is clicked
  const e2 = runHistoryEnv({{ search: "?tab=subscriptions", initialLs: {{ miku_watch_history_enabled: "1" }} }});
  e2.doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 30));
  assert.strictEqual(e2.getOpenCalls(), 0, "Must defer IndexedDB open when landing on subscriptions tab");
  e2.elements["tab-history"].dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(e2.getOpenCalls() >= 1, "Switching to history tab should trigger loadEntries");

  // 3. Fallback when indexedDB.databases() is unavailable uses localStorage marker
  const e3 = runHistoryEnv({{ hasDatabasesApi: false }});
  assert.strictEqual(await e3.H.hasExistingDb(), false);
  e3.doc.dispatchEvent(new Event("DOMContentLoaded"));
  await new Promise((r) => setTimeout(r, 30));
  assert.strictEqual(e3.getOpenCalls(), 0);

  // Importing while disabled forces reload and sets marker
  const importInput = e3.elements["history-import-input"];
  importInput.files = [{{ text: async () => JSON.stringify({{ version: 1, entries: [{{ vid: "BV1imp123456", title: "Imp", position: 5, duration: 60 }}] }}) }}];
  importInput.dispatchEvent(new Event("change"));
  await new Promise((r) => setTimeout(r, 40));
  assert.strictEqual(e3.lsMap.get("miku_watch_history_has_db"), "1");
  assert.ok(e3.getOpenCalls() >= 1, "Importing JSON while disabled must open DB and reload entries");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)


class TestPrivacyHeaders(unittest.IsolatedAsyncioTestCase):
    async def test_app_emits_privacy_headers_and_dns_prefetch_meta(self):
        from miku.app import add_security_headers
        from quart import Response as QuartResponse

        client = app.test_client()
        resp = await client.get("/licenses")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-DNS-Prefetch-Control"), "off")
        self.assertEqual(resp.headers.get("Cross-Origin-Resource-Policy"), "same-origin")
        pp = resp.headers.get("Permissions-Policy", "")
        for directive in (
            "accelerometer=()",
            "browsing-topics=()",
            "camera=()",
            "geolocation=()",
            "gyroscope=()",
            "magnetometer=()",
            "microphone=()",
            "payment=()",
            "usb=()",
        ):
            self.assertIn(directive, pp)

        html = await resp.get_data(as_text=True)
        self.assertIn('<meta http-equiv="x-dns-prefetch-control" content="off" />', html)

        # Responses with Access-Control-Allow-Origin: * get Cross-Origin-Resource-Policy: cross-origin
        async with app.test_request_context("/api/test"):
            r_cors = QuartResponse("ok", content_type="application/json")
            r_cors.headers["Access-Control-Allow-Origin"] = "*"
            r_cors = await add_security_headers(r_cors)
            self.assertEqual(r_cors.headers.get("Cross-Origin-Resource-Policy"), "cross-origin")

    def test_caddyfiles_emit_matching_privacy_headers(self):
        for rel_path in ("Caddyfile.example", "example/docker/Caddyfile.prod.example"):
            text = (ROOT / rel_path).read_text(encoding="utf-8")
            self.assertIn('X-DNS-Prefetch-Control "off"', text, rel_path)
            self.assertIn("browsing-topics=()", text, rel_path)
            self.assertIn("accelerometer=()", text, rel_path)
            self.assertIn('Cross-Origin-Resource-Policy "same-origin"', text, rel_path)
            self.assertIn('Referrer-Policy "no-referrer"', text, rel_path)


class TestReaderPassiveStorageHardening(unittest.TestCase):
    def test_reader_js_does_not_write_localstorage_on_passive_load_and_persists_on_change(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

function runReaderEnv(initialStorage) {{
  const lsMap = new Map(Object.entries(initialStorage || {{}}));
  const setCalls = [];
  const callbacks = {{}};

  const article = new MockEl("article");
  article.id = "main-article";
  article.offsetHeight = 1000;
  article.getBoundingClientRect = () => ({{ top: 0 }});

  const fontDropdown = new MockEl("div");
  fontDropdown.id = "reader-font-size";
  const widthDropdown = new MockEl("div");
  widthDropdown.id = "reader-line-width";

  const byId = {{
    "main-article": article,
    "reader-font-size": fontDropdown,
    "reader-line-width": widthDropdown,
  }};

  const doc = new EventTarget();
  doc.getElementById = (id) => byId[id] || null;
  doc.querySelector = () => null;
  doc.querySelectorAll = () => [];
  doc.createElement = (tag) => new MockEl(tag);

  const win = {{
    innerHeight: 800,
    localStorage: {{
      getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
      setItem: (k, v) => {{
        setCalls.push([k, String(v)]);
        lsMap.set(k, String(v));
      }},
      removeItem: (k) => lsMap.delete(k),
    }},
    addEventListener() {{}},
    requestAnimationFrame(cb) {{ cb(); }},
    helpers: {{
      announce() {{}},
      initM3Dropdown({{ dropdown, onChange }}) {{
        callbacks[dropdown.id] = onChange;
        return {{
          setValue() {{}},
        }};
      }},
    }},
    I18n: {{ t: (s) => s }},
  }};

  globalThis.document = doc;
  globalThis.window = win;
  globalThis.localStorage = win.localStorage;
  globalThis.I18n = win.I18n;

  eval(fs.readFileSync({str(READER_JS)!r}, "utf8"));
  doc.dispatchEvent(new Event("DOMContentLoaded"));

  return {{ article, lsMap, setCalls, callbacks }};
}}

// 1. Passive load with empty localStorage writes zero keys and applies default classes
const e1 = runReaderEnv({{}});
assert.strictEqual(e1.setCalls.length, 0, "Passive load must not call localStorage.setItem");
assert.strictEqual(e1.lsMap.size, 0, "Passive load must leave localStorage empty");
assert.strictEqual(e1.article.classList.contains("prose-lg"), true);
assert.strictEqual(e1.article.classList.contains("max-w-2xl"), true);

// 2. Explicit dropdown onChange persists selection (even with extra initM3Dropdown args)
e1.callbacks["reader-font-size"]("xl", "xl", {{}});
e1.callbacks["reader-line-width"]("wide", "wide", {{}});
assert.deepStrictEqual(e1.setCalls, [
  ["miku_reader_font_size", "xl"],
  ["miku_reader_line_width", "wide"],
]);
assert.strictEqual(e1.article.classList.contains("prose-xl"), true);
assert.strictEqual(e1.article.classList.contains("max-w-4xl"), true);

// 3. Passive load with saved preferences hydrates classes without rewriting localStorage
const e2 = runReaderEnv({{
  miku_reader_font_size: "sm",
  miku_reader_line_width: "narrow",
}});
assert.strictEqual(e2.setCalls.length, 0, "Hydrating saved prefs must not call localStorage.setItem");
assert.strictEqual(e2.article.classList.contains("prose-sm"), true);
assert.strictEqual(e2.article.classList.contains("max-w-xl"), true);
"""
        assert_node_script(self, script)

    def test_helpers_storage_performs_zero_writes_on_passive_load(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const code = fs.readFileSync({str(HELPERS_JS)!r}, "utf8");

function runLoad(throwOnAccess) {{
  const calls = {{ get: 0, set: 0, remove: 0, cookieSet: 0, info: 0 }};
  const ls = {{
    getItem() {{
      calls.get += 1;
      if (throwOnAccess) throw new Error("SecurityError");
      return null;
    }},
    setItem() {{
      calls.set += 1;
      if (throwOnAccess) throw new Error("SecurityError");
    }},
    removeItem() {{
      calls.remove += 1;
      if (throwOnAccess) throw new Error("SecurityError");
    }},
  }};
  const doc = {{
    get cookie() {{ return ""; }},
    set cookie(_v) {{ calls.cookieSet += 1; }},
  }};
  const ctx = {{
    window: {{}},
    document: doc,
    location: {{ protocol: "https:" }},
    localStorage: ls,
    console: {{
      info() {{ calls.info += 1; }},
      warn() {{}},
      error() {{}},
    }},
    setTimeout,
    clearTimeout,
  }};
  ctx.globalThis = ctx;
  vm.runInNewContext(code, ctx);
  return calls;
}}

for (const throwOnAccess of [false, true]) {{
  const calls = runLoad(throwOnAccess);
  assert.strictEqual(calls.set, 0, "helpers.storage must not write to localStorage on passive load");
  assert.strictEqual(calls.remove, 0, "helpers.storage must not remove from localStorage on passive load");
  assert.strictEqual(calls.get, 0, "helpers.storage must not read localStorage on passive load");
  assert.strictEqual(calls.cookieSet, 0, "helpers.storage must not write cookies on passive load");
  assert.strictEqual(calls.info, 0, "helpers.storage must not log console.info on passive load");
}}
"""
        assert_node_script(self, script)


class TestPlayerContextMenuUrlCleaning(unittest.TestCase):
    def test_context_menu_copies_canonical_urls_without_tracking_params(self):
        script = f"""
const fs = require("fs");
const assert = require("assert");
const {{ EventTarget }} = globalThis;
const {{ MockEl }} = require({str(DOM_MOCK_PATH)!r});

async function runCopyCase({{
  href,
  origin = "https://miku.example",
  pathname,
  vid = "",
  idx = 0,
  isLive = false,
  isAudio = false,
  isProgressiveAudio = false,
  epId = "",
  currentTime = 42.7,
  withShareLoaded = false,
  withTime = false,
}}) {{
  const copied = [];
  const doc = new EventTarget();
  doc.createElement = (tag) => new MockEl(tag);
  doc.querySelector = () => null;
  doc.querySelectorAll = () => [];
  doc.getElementById = () => null;
  doc.body = new MockEl("body");

  const win = {{
    location: {{
      href: href || origin + pathname + "?spm_id_from=333.999.0.0&vd_source=deadbeef&buvid=xyz&utm_source=app",
      origin,
      pathname,
    }},
    current_vid: vid,
    idx,
    is_live: isLive,
    is_audio: isAudio,
    is_progressive_audio: isProgressiveAudio,
    ep_id: epId,
    helpers: {{
      copyToClipboard: async (text) => {{
        copied.push(text);
        return true;
      }},
      formatDuration: () => "00:42",
      bindModalDialog: () => {{}},
    }},
    I18n: {{ t: (s) => s }},
    addEventListener() {{}},
  }};

  globalThis.document = doc;
  globalThis.window = win;
  globalThis.I18n = win.I18n;
  globalThis.navigator = {{}};

  if (withShareLoaded) {{
    eval(fs.readFileSync({str(SHARE_JS)!r}, "utf8"));
  }}
  eval(fs.readFileSync({str(PLAYER_UI_MENUS_JS)!r}, "utf8"));

  const root = new MockEl("div");
  root.getBoundingClientRect = () => ({{ left: 0, top: 0, width: 800, height: 450 }});
  const contextMenuEl = new MockEl("div");
  contextMenuEl.getBoundingClientRect = () => ({{ width: 200, height: 200 }});
  const video = {{ currentTime, loop: false }};

  const ctrl = win.MikuPlayerUIMenus.createContextMenuController({{
    root,
    video,
    contextMenuEl,
    isLive,
    isAudio,
    MENU_ICONS: {{ loop: "", check: "", copy: "", image: "", download: "" }},
    clamp: (v, lo, hi) => Math.min(hi, Math.max(lo, v)),
    toggleLoop: () => {{}},
    toggleStats: () => {{}},
    showHud: () => {{}},
    isSettingsOpen: () => false,
    closeSettings: () => {{}},
    isCaptionsOpen: () => false,
    closeCaptions: () => {{}},
    isChaptersOpen: () => false,
    closeChapters: () => {{}},
  }});

  ctrl.open(20, 20);
  const action = withTime ? "copy-url-time" : "copy-url";
  const btn = contextMenuEl.children.find((el) => el.dataset && el.dataset.contextAction === action);
  assert.ok(btn, "Expected context menu button for action " + action);
  btn.dispatchEvent(new Event("click"));
  await new Promise((r) => setTimeout(r, 5));
  return copied[0];
}}

(async () => {{
  for (const withShareLoaded of [false, true]) {{
    // 1. Standard video with tracking params stripped
    assert.strictEqual(
      await runCopyCase({{
        pathname: "/video/BV1xx411c7mD",
        vid: "BV1xx411c7mD",
        withShareLoaded,
        withTime: false,
      }}),
      "https://miku.example/video/BV1xx411c7mD"
    );

    // 2. Multi-page video with timestamp
    assert.strictEqual(
      await runCopyCase({{
        pathname: "/video/BV1xx411c7mD:2",
        vid: "BV1xx411c7mD",
        idx: 2,
        currentTime: 95.9,
        withShareLoaded,
        withTime: true,
      }}),
      "https://miku.example/video/BV1xx411c7mD:2?t=95"
    );

    // 3. Non-progressive audio mode preserves listen=1 and strips tracking params
    assert.strictEqual(
      await runCopyCase({{
        pathname: "/video/BV1xx411c7mD",
        vid: "BV1xx411c7mD",
        isAudio: true,
        isProgressiveAudio: false,
        currentTime: 30,
        withShareLoaded,
        withTime: true,
      }}),
      "https://miku.example/video/BV1xx411c7mD?listen=1&t=30"
    );

    // 4. Progressive audio single track & audio list
    assert.strictEqual(
      await runCopyCase({{
        pathname: "/audio/au12345",
        vid: "au12345",
        isAudio: true,
        isProgressiveAudio: true,
        withShareLoaded,
        withTime: false,
      }}),
      "https://miku.example/audio/au12345"
    );
    assert.strictEqual(
      await runCopyCase({{
        pathname: "/audio_list/am98765:3",
        vid: "am98765",
        idx: 3,
        isAudio: true,
        isProgressiveAudio: true,
        currentTime: 18,
        withShareLoaded,
        withTime: true,
      }}),
      "https://miku.example/audio_list/am98765:3?t=18"
    );

    // 5. Bangumi episode
    assert.strictEqual(
      await runCopyCase({{
        pathname: "/bangumi/play/ep1001",
        vid: "BV1xx411c7mD",
        epId: "1001",
        currentTime: 61,
        withShareLoaded,
        withTime: true,
      }}),
      "https://miku.example/bangumi/play/ep1001?t=61"
    );

    // 6. Live room strips tracking params
    assert.strictEqual(
      await runCopyCase({{
        pathname: "/live/21144080",
        vid: "21144080",
        isLive: true,
        withShareLoaded,
        withTime: false,
      }}),
      "https://miku.example/live/21144080"
    );

    // 7. Empty IDs fall back to origin + pathname with empty query
    assert.strictEqual(
      await runCopyCase({{
        pathname: "/video/BV1fallback",
        vid: "",
        epId: "",
        withShareLoaded,
        withTime: false,
      }}),
      "https://miku.example/video/BV1fallback"
    );
  }}
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)


class TestSharedHttpClientDiscardCookies(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._orig_proxy_url = Network._proxy_url
        self._orig_media_proxy_url = Network._media_proxy_url
        await close_global_client()

    async def asyncTearDown(self) -> None:
        await close_global_client()
        Network._proxy_url = self._orig_proxy_url
        Network._media_proxy_url = self._orig_media_proxy_url

    async def test_shared_clients_discard_upstream_set_cookie_and_allow_explicit_cookie_header(self) -> None:
        getters = (
            ("async", Network.get_async_client),
            ("media", Network.get_media_async_client),
            ("image", Network.get_image_client),
        )

        with patch.dict(shared.appconf, {"proxy": {}}, clear=False):
            Network._proxy_url = None
            Network._media_proxy_url = None

            for label, getter in getters:
                with self.subTest(client=label):
                    received_cookies: list[str | None] = []

                    def handler(
                        request: httpx.Request,
                        captured: list[str | None] = received_cookies,
                    ) -> httpx.Response:
                        captured.append(request.headers.get("cookie"))
                        if request.url.path == "/set-200":
                            return httpx.Response(
                                200,
                                headers=[
                                    ("Set-Cookie", "buvid3=track-200; Domain=.bilibili.com; Path=/"),
                                    ("Set-Cookie", "b_nut=1700000000; Path=/"),
                                ],
                                text="ok",
                            )
                        if request.url.path == "/set-302":
                            return httpx.Response(
                                302,
                                headers=[
                                    ("Location", "https://api.bilibili.com/target"),
                                    ("Set-Cookie", "SESSDATA=track-302; Path=/; HttpOnly"),
                                ],
                            )
                        return httpx.Response(200, text="ok")

                    client = await getter()
                    original_transport = client._transport
                    client._transport = httpx.MockTransport(handler)
                    try:
                        resp_200 = await client.get("https://api.bilibili.com/set-200")
                        self.assertEqual(resp_200.status_code, 200)
                        self.assertEqual(len(client.cookies.jar), 0)

                        resp_302 = await client.get("https://api.bilibili.com/set-302")
                        self.assertEqual(resp_302.status_code, 302)
                        self.assertEqual(len(client.cookies.jar), 0)

                        # Subsequent request must not replay any upstream Set-Cookie values
                        resp_after = await client.get("https://api.bilibili.com/check")
                        self.assertEqual(resp_after.status_code, 200)
                        self.assertEqual(received_cookies, [None, None, None])

                        # Explicit per-request Cookie header must still transmit properly
                        resp_explicit = await client.get(
                            "https://api.bilibili.com/explicit",
                            headers={"Cookie": "buvid3=explicit-1; b_nut=explicit-2"},
                        )
                        self.assertEqual(resp_explicit.status_code, 200)
                        self.assertEqual(received_cookies[-1], "buvid3=explicit-1; b_nut=explicit-2")
                        self.assertEqual(len(client.cookies.jar), 0)

                        # Follow-up request without explicit Cookie header must remain clean
                        resp_clean = await client.get("https://api.bilibili.com/clean")
                        self.assertEqual(resp_clean.status_code, 200)
                        self.assertIsNone(received_cookies[-1])
                    finally:
                        client._transport = original_transport

    async def test_recreated_clients_after_close_and_proxy_reconfig_get_fresh_discard_jars(self) -> None:
        with (
            patch.dict(shared.appconf, {"proxy": {}}, clear=False),
            patch("miku.services.network.configure_bilibili_api_proxy"),
        ):
            Network._proxy_url = None
            Network._media_proxy_url = None

            c_api_1 = await Network.get_async_client()
            c_media_1 = await Network.get_media_async_client()
            c_image_1 = await Network.get_image_client()

            jars_1 = (c_api_1.cookies.jar, c_media_1.cookies.jar, c_image_1.cookies.jar)
            self.assertEqual(len({id(j) for j in jars_1}), 3)
            for jar in jars_1:
                self.assertIsInstance(jar._policy, http.cookiejar.DefaultCookiePolicy)
                self.assertEqual(jar._policy._allowed_domains, ())

            # Recreate after close_global_client()
            await close_global_client()
            c_api_2 = await Network.get_async_client()
            c_media_2 = await Network.get_media_async_client()
            c_image_2 = await Network.get_image_client()

            jars_2 = (c_api_2.cookies.jar, c_media_2.cookies.jar, c_image_2.cookies.jar)
            for old_jar, new_jar in zip(jars_1, jars_2, strict=True):
                self.assertIsNot(old_jar, new_jar)
                self.assertIsInstance(new_jar._policy, http.cookiejar.DefaultCookiePolicy)
                self.assertEqual(new_jar._policy._allowed_domains, ())

            # Recreate after proxy reconfiguration
            Network.set_proxy("http://127.0.0.1:18080")
            Network.set_media_proxy("http://127.0.0.1:18081")
            c_api_3 = await Network.get_async_client()
            c_media_3 = await Network.get_media_async_client()
            c_image_3 = await Network.get_image_client()

            jars_3 = (c_api_3.cookies.jar, c_media_3.cookies.jar, c_image_3.cookies.jar)
            for old_jar, new_jar in zip(jars_2, jars_3, strict=True):
                self.assertIsNot(old_jar, new_jar)
                self.assertIsInstance(new_jar._policy, http.cookiejar.DefaultCookiePolicy)
                self.assertEqual(new_jar._policy._allowed_domains, ())
