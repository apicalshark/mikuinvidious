# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Regression tests for Tailwind v4 hidden + inline* utility conflicts."""

import pathlib
import unittest

from node_test_helpers import assert_node_script

ROOT = pathlib.Path(__file__).resolve().parent.parent
CHECK_CSS_JS = ROOT / "tools" / "check-css.js"


class CssHiddenUtilitiesTests(unittest.TestCase):
    def test_detector_flags_hidden_paired_with_inline_utilities_and_allows_responsive(self):
        script = f"""
const assert = require("assert");
const {{ findHiddenInlineConflicts, checkHiddenInlineConflicts }} = require({str(CHECK_CSS_JS)!r});

// Positive cases: unprefixed hidden paired with inline / inline-block / inline-flex
assert.strictEqual(
  findHiddenInlineConflicts('<button class="hidden inline-flex items-center">x</button>', "a.html").length,
  1
);
assert.strictEqual(
  findHiddenInlineConflicts('<span class="inline-block hidden">x</span>', "a.html").length,
  1
);
assert.strictEqual(
  findHiddenInlineConflicts('<span class="hidden inline">x</span>', "a.html").length,
  1
);
assert.strictEqual(
  findHiddenInlineConflicts(
    '<div class="{{{{ \\'\\' if label else \\'hidden \\' }}}}inline-flex">x</div>',
    "a.html"
  ).length,
  1
);
assert.strictEqual(
  findHiddenInlineConflicts('btn.className = "hidden absolute inline-flex h-10";', "a.js").length,
  1
);

// Negative cases: responsive variants and mutually exclusive Jinja branches
assert.strictEqual(
  findHiddenInlineConflicts('<div class="hidden md:flex">x</div>', "a.html").length,
  0
);
assert.strictEqual(
  findHiddenInlineConflicts('<button class="hidden lg:inline-flex">x</button>', "a.html").length,
  0
);
assert.strictEqual(
  findHiddenInlineConflicts('<button class="hidden @max-lg:inline-flex">x</button>', "a.html").length,
  0
);
assert.strictEqual(
  findHiddenInlineConflicts('<button class="md:hidden inline-flex">x</button>', "a.html").length,
  0
);
assert.strictEqual(
  findHiddenInlineConflicts('<button hidden class="inline-flex items-center">x</button>', "a.html").length,
  0
);
assert.strictEqual(
  findHiddenInlineConflicts(
    '<span class="{{ \\'inline-flex text-sm\\' if is_audio else \\'hidden @max-lg:inline-flex\\' }}">x</span>',
    "a.html"
  ).length,
  0
);

// Repository itself must have zero conflicts
const repoConflicts = checkHiddenInlineConflicts({str(ROOT)!r});
assert.deepStrictEqual(repoConflicts, [], "Found hidden + inline* conflicts: " + JSON.stringify(repoConflicts));
"""
        assert_node_script(self, script)


if __name__ == "__main__":
    unittest.main()
