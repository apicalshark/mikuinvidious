# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import io
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import AsyncMock, patch

from miku.api.client import RequestSettings, normalize_proxy_url
from miku.app import app
from miku.core.fingerprints import CLIENT_FORWARD_HEADER_PROFILES, apply_forwarded_client_headers
from miku.media.b23_resolver import strip_bilibili_tracking_params
from miku.media.extra import article_to_html, opus_modules_to_html
from miku.media.refresher import configure_proxy_from_config
from miku.state import appconf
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


class TestAccessLogsAndDebugGating(unittest.IsolatedAsyncioTestCase):
    def test_caddyfile_example_disables_default_access_log(self):
        lines = (ROOT / "Caddyfile.example").read_text(encoding="utf-8").splitlines()
        active_lines = [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]
        self.assertFalse(
            any(line == "log" or line.startswith("log ") or line.startswith("log{") for line in active_lines),
            "Caddyfile.example must not enable access logging by default",
        )

    async def test_bangumi_and_live_views_gate_query_and_room_logs_behind_debug(self):
        client = app.test_client()
        stdout_buf = io.StringIO()

        fake_live_cached = {
            "vinfo": {
                "bvid": "54321",
                "title": "Test Live",
                "pic": "",
                "desc": "",
                "pubdate": 0,
                "owner": {"mid": 1, "name": "Host", "face": ""},
                "stat": {"view": 10, "like": 0, "coin": 0, "favorite": 0, "share": 0},
            },
            "supported_src": [{"quality": 10000, "new_description": "Original"}],
            "live_format": "flv",
        }

        with (
            redirect_stdout(stdout_buf),
            patch.dict(appconf["site"], {"nyaa_bangumi": True}),
            patch("miku.state.cache_get", new=AsyncMock(return_value=None)),
            patch("miku.state.cache_set", new=AsyncMock(return_value=None)),
            patch(
                "miku.views.bangumi.bangumi.Bangumi.get_meta",
                new=AsyncMock(return_value={"media": {"title": "Secret Anime"}}),
            ),
            patch("miku.views.bangumi.search_nyaa", new=AsyncMock(return_value=[])),
            patch("miku.views.live.cache_get", new=AsyncMock(return_value=fake_live_cached)),
        ):
            with self.assertLogs("miku.views.bangumi", level="DEBUG") as bgm_logs:
                await client.get("/bangumi/api/nyaa/12345")
            await client.get("/live/54321")

        captured = stdout_buf.getvalue()
        self.assertNotIn("[Bangumi] Search Query", captured)
        self.assertNotIn("[Live] Cached room", captured)
        self.assertNotIn("[Live] Default room", captured)
        self.assertTrue(any("DEBUG:miku.views.bangumi:" in line for line in bgm_logs.output))

        live_src = (ROOT / "python" / "miku" / "views" / "live.py").read_text(encoding="utf-8")
        self.assertIn('logger.debug("[Live] Default room', live_src)
        self.assertIn('logger.debug("[Live] Cached room', live_src)
        self.assertNotIn('print(f"[Live] Default room', live_src)
        self.assertNotIn('print(f"[Live] Cached room', live_src)


class TestSocks5RemoteDnsDefault(unittest.TestCase):
    def test_normalize_proxy_url_upgrades_socks5_and_preserves_others(self):
        cases = (
            ("socks5://127.0.0.1:1080", "socks5h://127.0.0.1:1080"),
            ("SOCKS5://user:pass@proxy.internal:1080", "socks5h://user:pass@proxy.internal:1080"),
            ("socks5://[::1]:1080", "socks5h://[::1]:1080"),
            ("socks5h://127.0.0.1:1080", "socks5h://127.0.0.1:1080"),
            ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
            ("https://proxy.example:8443", "https://proxy.example:8443"),
            ("socks4://127.0.0.1:1080", "socks4://127.0.0.1:1080"),
            ("", None),
            ("   ", None),
            (None, None),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_proxy_url(raw), expected)

    def test_request_settings_and_refresher_normalize_socks5(self):
        rs = RequestSettings()
        rs.set_proxy("socks5://user:pass@127.0.0.1:1080")
        self.assertEqual(rs.get_proxy(), "socks5h://user:pass@127.0.0.1:1080")

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.toml"
            cfg.write_text('[proxy]\nproxy_url = "socks5://127.0.0.1:1080"\n', encoding="utf-8")
            with patch("miku.services.network.configure_bilibili_api_proxy") as mock_cfg:
                resolved = configure_proxy_from_config(cfg)
                self.assertEqual(resolved, "socks5h://127.0.0.1:1080")
                mock_cfg.assert_called_once_with("socks5h://127.0.0.1:1080")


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
            '<a href="https://example.org/page?utm_source=keep">ext</a></p>'
            "</div>"
        )
        cleaned_article = article_to_html(raw_html)
        self.assertIn('href="/video/BV1xx411c7mD:1#reply"', cleaned_article)
        self.assertIn('href="/blackboard/topic.html#top"', cleaned_article)
        self.assertNotIn("spm_id_from", cleaned_article)
        self.assertNotIn("vd_source", cleaned_article)
        self.assertIn("https://b23.tv/abc123?foo=bar", cleaned_article)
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
                                    }
                                ]
                            },
                        }
                    ]
                },
            }
        ]
        cleaned_opus = opus_modules_to_html(modules)
        self.assertIn('href="/video/BV1xx411c7mD?t=12#sec"', cleaned_opus)
        self.assertNotIn("spm_id_from", cleaned_opus)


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
