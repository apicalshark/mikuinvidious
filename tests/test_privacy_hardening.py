# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from miku.api.client import RequestSettings, normalize_proxy_url
from miku.app import app
from miku.core.fingerprints import CLIENT_FORWARD_HEADER_PROFILES, apply_forwarded_client_headers
from miku.media.b23_resolver import strip_bilibili_tracking_params
from miku.media.extra import article_to_html, opus_modules_to_html
from miku.media.refresher import configure_proxy_from_config
from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT / "templates"
HELPERS_JS = ROOT / "static" / "themes" / "modern" / "js" / "_helpers.js"
BANGUMI_JS = ROOT / "static" / "themes" / "modern" / "js" / "bangumi.js"
WATCH_HISTORY_JS = ROOT / "static" / "themes" / "modern" / "js" / "watch_history.js"
HISTORY_PAGE_JS = ROOT / "static" / "themes" / "modern" / "js" / "history_page.js"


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
        self.assertIn('href="https://b23.tv/ab"', cleaned_article)
        self.assertIn('href="https://b23.tv/abc123/extra"', cleaned_article)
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
