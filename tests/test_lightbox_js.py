# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import unittest
from pathlib import Path

from node_test_helpers import DOM_MOCK_PATH, assert_node_script

ROOT = Path(__file__).resolve().parent.parent
LIGHTBOX_JS = ROOT / "static" / "themes" / "modern" / "js" / "lightbox.js"


class LightboxReopenInertJsTests(unittest.TestCase):
    def test_reentrant_open_preserves_inert_siblings_and_previous_focus(self):
        script = f"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const {{ MockEl, createMockElement }} = require({str(DOM_MOCK_PATH)!r});

const source = fs.readFileSync({str(LIGHTBOX_JS)!r}, "utf8");

const doc = new globalThis.EventTarget();
doc.readyState = "complete";
doc.body = new MockEl("body");
doc.documentElement = new MockEl("html");
doc.activeElement = doc.body;
doc.createElement = (tag) => {{
  const el = createMockElement(tag);
  el.focus = () => {{
    doc.activeElement = el;
  }};
  return el;
}};
doc.getElementById = (id) => doc.body.querySelector("#" + id);
doc.querySelector = (sel) => doc.body.querySelector(sel);
doc.querySelectorAll = (sel) => doc.body.querySelectorAll(sel);

const header = doc.createElement("header");
const main = doc.createElement("main");
const preInert = doc.createElement("aside");
preInert.inert = true;
const invokerBtn = doc.createElement("button");
main.appendChild(invokerBtn);
doc.body.appendChild(header);
doc.body.appendChild(main);
doc.body.appendChild(preInert);

let registerCalls = 0;
let unregisterCalls = 0;
const win = new globalThis.EventTarget();
win.innerWidth = 1280;
win.innerHeight = 720;
win.I18n = {{ t: (k) => k }};
win.helpers = {{
  registerOverlay: () => {{ registerCalls += 1; }},
  unregisterOverlay: () => {{ unregisterCalls += 1; }},
}};

const sandbox = {{
  window: win,
  document: doc,
  console,
  Event: globalThis.Event,
  CustomEvent: globalThis.CustomEvent,
  Number,
  Boolean,
  String,
  Array,
  Math,
  setTimeout,
  clearTimeout,
  requestAnimationFrame: (cb) => {{ cb(0); return 1; }},
  cancelAnimationFrame: () => {{}},
}};
sandbox.globalThis = sandbox;
vm.runInNewContext(source, sandbox);

const lb = win.MikuLightbox;
assert.ok(lb);

// Single open / close
invokerBtn.focus();
lb.open([{{ src: "/img/1.jpg", alt: "One" }}], 0, invokerBtn);
assert.strictEqual(lb.isOpen(), true);
assert.strictEqual(header.inert, true);
assert.strictEqual(main.inert, true);
assert.strictEqual(preInert.inert, true);
assert.strictEqual(registerCalls, 1);

lb.close();
assert.strictEqual(lb.isOpen(), false);
assert.strictEqual(header.inert, false);
assert.strictEqual(main.inert, false);
assert.strictEqual(preInert.inert, true);
assert.strictEqual(doc.activeElement, invokerBtn);
assert.strictEqual(unregisterCalls, 1);

// Re-entrant open -> open -> close with dynamically added sibling
registerCalls = 0;
unregisterCalls = 0;
invokerBtn.focus();
lb.open([{{ src: "/img/1.jpg", alt: "One" }}], 0, invokerBtn);
const dynamicSibling = doc.createElement("div");
doc.body.appendChild(dynamicSibling);
assert.strictEqual(Boolean(dynamicSibling.inert), false);

lb.open([{{ src: "/img/2.jpg", alt: "Two" }}], 0);
assert.strictEqual(lb.isOpen(), true);
assert.strictEqual(registerCalls, 1);
assert.strictEqual(header.inert, true);
assert.strictEqual(main.inert, true);
assert.strictEqual(dynamicSibling.inert, true);

// Empty items call while open must not clobber state
lb.open([]);
assert.strictEqual(lb.isOpen(), true);

lb.close();
assert.strictEqual(lb.isOpen(), false);
assert.strictEqual(header.inert, false);
assert.strictEqual(main.inert, false);
assert.strictEqual(dynamicSibling.inert, false);
assert.strictEqual(preInert.inert, true);
assert.strictEqual(doc.activeElement, invokerBtn);
assert.strictEqual(unregisterCalls, 1);
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
