# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
BANGUMI_JS = ROOT / "static" / "themes" / "modern" / "js" / "bangumi.js"


class BangumiNyaaLoaderJsTests(unittest.TestCase):
    def test_load_nyaa_handles_partial_malformed_and_valid_payloads(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement }} = require({str(DOM_MOCK_PATH)!r});

const source = fs.readFileSync({str(BANGUMI_JS)!r}, "utf8");

async function runCase(payload) {{
  const doc = new globalThis.EventTarget();
  doc.readyState = "complete";
  doc.body = new MockEl("body");
  doc.documentElement = new MockEl("html");
  doc.createElement = (tag) => {{
    const el = createMockElement(tag);
    el.replaceChildren = (...nodes) => {{
      el.children = [];
      el.innerHTML = "";
      nodes.forEach((n) => {{
        if (n) el.appendChild(n);
      }});
    }};
    return el;
  }};
  doc.createTextNode = (text) => ({{ nodeType: 3, textContent: String(text) }});
  doc.getElementById = (id) => doc.body.querySelector("#" + id);
  doc.querySelector = (sel) => doc.body.querySelector(sel);
  doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

  const section = doc.createElement("section");
  section.id = "nyaa-section";
  const sidebar = doc.createElement("div");
  sidebar.id = "nyaa-sidebar-container";
  sidebar.dataset.nyaaSsid = "12345";
  const searchBtn = doc.createElement("button");
  searchBtn.id = "nyaa-search-btn";
  section.appendChild(sidebar);
  section.appendChild(searchBtn);
  doc.body.appendChild(section);

  for (const epNum of ["1", "2"]) {{
    const card = doc.createElement("div");
    card.setAttribute("data-ep-card", "");
    card.setAttribute("data-ep-is-main", "1");
    card.setAttribute("data-ep-title", epNum);
    const toggle = doc.createElement("button");
    toggle.setAttribute("data-ep-drawer-toggle", "");
    toggle.classList.add("hidden");
    const badge = doc.createElement("span");
    badge.className = "ep-nyaa-container hidden";
    const drawer = doc.createElement("div");
    drawer.setAttribute("data-ep-drawer-panel", "");
    drawer.classList.add("hidden");
    const content = doc.createElement("div");
    content.className = "ep-torrents-content";
    drawer.appendChild(content);
    card.appendChild(toggle);
    card.appendChild(badge);
    card.appendChild(drawer);
    doc.body.appendChild(card);
  }}

  const errors = [];
  const win = new globalThis.EventTarget();
  win.I18n = {{ t: (k) => k }};
  win.helpers = {{}};

  const sandbox = {{
    window: win,
    document: doc,
    I18n: win.I18n,
    console: {{ error: (...args) => errors.push(args.join(" ")), log() {{}}, warn() {{}} }},
    Event: globalThis.Event,
    CustomEvent: globalThis.CustomEvent,
    URL,
    URLSearchParams,
    encodeURIComponent,
    setTimeout,
    clearTimeout,
    fetch: () => Promise.resolve({{ ok: true, status: 200, json: () => Promise.resolve(payload) }}),
  }};
  sandbox.globalThis = sandbox;
  vm.runInNewContext(source, sandbox);

  doc.dispatchEvent(new globalThis.Event("DOMContentLoaded"));
  searchBtn.dispatchEvent(new globalThis.Event("click"));
  await new Promise((resolve) => setTimeout(resolve, 25));

  return {{ doc, sidebar, errors }};
}}

(async () => {{
  const sampleTorrent = {{
    title: "Ep 1 1080p",
    magnet: "magnet:?xt=urn:btih:abcdef",
    seeders: 12,
    leechers: 3,
    size: "450 MiB",
  }};

  const r1 = await runCase({{ ep_torrents: {{ "1": [sampleTorrent] }} }});
  assert.strictEqual(r1.errors.length, 0);
  assert.strictEqual(r1.sidebar.innerHTML, "");
  assert.strictEqual(r1.sidebar.children.length, 0);
  const ep1Card = r1.doc.querySelector('[data-ep-card][data-ep-title="1"]');
  assert.strictEqual(ep1Card.querySelector(".ep-nyaa-container").textContent, "1");
  assert.strictEqual(ep1Card.querySelector("[data-ep-drawer-panel]").classList.contains("hidden"), false);

  const r2 = await runCase({{
    sidebar_html: "<div class='ok-sidebar'>Sidebar</div>",
    ep_torrents: {{ "1": null, "2": [sampleTorrent] }},
  }});
  assert.strictEqual(r2.errors.length, 0);
  assert.strictEqual(r2.sidebar.innerHTML, "<div class='ok-sidebar'>Sidebar</div>");
  const ep2Card = r2.doc.querySelector('[data-ep-card][data-ep-title="2"]');
  assert.strictEqual(ep2Card.querySelector(".ep-nyaa-container").textContent, "1");

  const r3 = await runCase({{
    sidebar_html: "<div>OK</div>",
    ep_torrents: {{ "1": [null, "bad", [1, 2], sampleTorrent] }},
  }});
  assert.strictEqual(r3.errors.length, 0);
  const ep3Card = r3.doc.querySelector('[data-ep-card][data-ep-title="1"]');
  assert.strictEqual(ep3Card.querySelector(".ep-nyaa-container").textContent, "1");
  const links = ep3Card.querySelectorAll("a");
  assert.strictEqual(links.length, 1);
  assert.strictEqual(links[0].getAttribute("href"), sampleTorrent.magnet);

  const r4 = await runCase({{ ep_torrents: {{ "1": null, "2": [] }} }});
  assert.strictEqual(r4.errors.length, 0);
  assert.ok(r4.sidebar.children.length > 0);
  assert.ok(r4.sidebar.querySelector("button"));

  const r5 = await runCase({{
    sidebar_html: "<div>Full</div>",
    ep_torrents: {{ "1": [sampleTorrent], "2": [sampleTorrent, sampleTorrent] }},
  }});
  assert.strictEqual(r5.errors.length, 0);
  assert.strictEqual(r5.sidebar.innerHTML, "<div>Full</div>");
  assert.strictEqual(
    r5.doc
      .querySelector('[data-ep-card][data-ep-title="2"]')
      .querySelector(".ep-nyaa-container").textContent,
    "2"
  );
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
