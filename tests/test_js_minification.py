import gzip
import pathlib
import re
import unittest

from node_test_helpers import assert_node_script

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC_JS_DIR = ROOT / "static" / "themes" / "modern" / "js"
DIST_JS_DIR = ROOT / "static" / "themes" / "modern" / "dist" / "js"
MODERN_TEMPLATES_DIR = ROOT / "templates" / "themes" / "modern"

LICENSE_HEADER_RE = re.compile(r"^/\*\s*@license\s+magnet:[^\n]*AGPL-3\.0\s*\*/")
LICENSE_FOOTER = "/* @license-end */"
UNMINIFIED_SCRIPT_RE = re.compile(r'src="/static/themes/modern/js/[^"]+\.js')
MINIFIED_SCRIPT_RE = re.compile(
    r"""(?:(?:src|data-download-script|data-player-ui-panels-src|data-player-ui-menus-src)="|'data-share-script-src':\s*')/static/themes/modern/dist/js/([a-zA-Z0-9_]+)\.min\.js\?v=(?:\{\{\s*asset_version\s*\}\}"|'\s*~\s*asset_version)"""
)

BROWSE_SCRIPTS = ("m3_theme.js", "_helpers.js", "themes.js")
VOD_WATCH_SCRIPTS = BROWSE_SCRIPTS + (
    "subscriptions.js",
    "watch_history.js",
    "player_ui.js",
    "player.js",
    "download.js",
    "share.js",
    "comments.js",
)


class JsMinificationTests(unittest.TestCase):
    def test_every_source_script_has_valid_minified_output(self):
        source_files = sorted(SRC_JS_DIR.glob("*.js"))
        self.assertGreater(len(source_files), 0)
        self.assertTrue(DIST_JS_DIR.is_dir(), f"Missing output directory: {DIST_JS_DIR}")

        expected_dist_names = {f"{src.stem}.min.js" for src in source_files}
        actual_dist_names = {p.name for p in DIST_JS_DIR.iterdir()}
        self.assertEqual(actual_dist_names, expected_dist_names)

        for src in source_files:
            dist = DIST_JS_DIR / f"{src.stem}.min.js"
            self.assertTrue(dist.is_file(), f"Missing minified output: {dist}")
            self.assertFalse(
                (DIST_JS_DIR / f"{dist.name}.map").exists(),
                f"Source map must not be committed: {dist.name}.map",
            )

            src_bytes = src.stat().st_size
            dist_bytes = dist.stat().st_size
            self.assertLess(
                dist_bytes,
                src_bytes,
                f"{dist.name} ({dist_bytes} B) should be smaller than {src.name} ({src_bytes} B)",
            )

            text = dist.read_text(encoding="utf-8")
            self.assertRegex(
                text,
                LICENSE_HEADER_RE,
                f"{dist.name} must start with an AGPL-3.0 @license magnet: header",
            )
            self.assertTrue(
                text.rstrip().endswith(LICENSE_FOOTER),
                f"{dist.name} must end with {LICENSE_FOOTER}",
            )

    def test_watch_and_browse_payload_reduction_meets_target(self):
        for label, scripts in (
            ("browse page", BROWSE_SCRIPTS),
            ("VOD watch page", VOD_WATCH_SCRIPTS),
        ):
            src_total = sum((SRC_JS_DIR / name).stat().st_size for name in scripts)
            dist_total = sum((DIST_JS_DIR / f"{pathlib.Path(name).stem}.min.js").stat().st_size for name in scripts)
            reduction = (src_total - dist_total) / src_total
            self.assertGreaterEqual(
                reduction,
                0.40,
                f"{label} JS reduction was {reduction:.1%} ({src_total} -> {dist_total} B), expected >= 40%",
            )

    def test_modern_templates_load_minified_scripts_with_asset_version(self):
        dist_stems = {p.name.removesuffix(".min.js") for p in DIST_JS_DIR.glob("*.min.js")}
        referenced_stems = set()

        for tpl in sorted(MODERN_TEMPLATES_DIR.rglob("*.html")):
            content = tpl.read_text(encoding="utf-8")
            self.assertIsNone(
                UNMINIFIED_SCRIPT_RE.search(content),
                f"{tpl.relative_to(ROOT)} still references an unminified first-party script",
            )
            for match in MINIFIED_SCRIPT_RE.finditer(content):
                stem = match.group(1)
                referenced_stems.add(stem)
                self.assertIn(
                    stem,
                    dist_stems,
                    f"{tpl.relative_to(ROOT)} references unknown minified script: {stem}.min.js",
                )

        self.assertEqual(referenced_stems, dist_stems)

    def test_minified_scripts_parse_as_classic_scripts_in_node(self):
        check_script = f"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const dir = {str(DIST_JS_DIR)!r};
for (const name of fs.readdirSync(dir).sort()) {{
  const code = fs.readFileSync(path.join(dir, name), "utf8");
  new vm.Script(code, {{ filename: name }});
}}
"""
        assert_node_script(self, check_script)

    def test_player_ui_bundle_split_and_gzip_budget(self):
        player_ui_dist = DIST_JS_DIR / "player_ui.min.js"
        panels_dist = DIST_JS_DIR / "player_ui_panels.min.js"
        menus_dist = DIST_JS_DIR / "player_ui_menus.min.js"
        for dist in (player_ui_dist, panels_dist, menus_dist):
            self.assertTrue(dist.is_file(), f"Missing split bundle: {dist}")

        gz_bytes = len(gzip.compress(player_ui_dist.read_bytes(), compresslevel=9))
        budget_bytes = int(31.36 * 1024)
        self.assertLess(
            gz_bytes,
            budget_bytes,
            f"player_ui.min.js gzipped size {gz_bytes} B ({gz_bytes / 1024:.2f} KiB) exceeds 31.36 KiB budget",
        )

        video_html = (MODERN_TEMPLATES_DIR / "video.html").read_text(encoding="utf-8")
        self.assertIn('id="miku-player-ui-script"', video_html)
        self.assertIn(
            'data-player-ui-panels-src="/static/themes/modern/dist/js/player_ui_panels.min.js?v={{ asset_version }}"',
            video_html,
        )
        self.assertIn(
            'data-player-ui-menus-src="/static/themes/modern/dist/js/player_ui_menus.min.js?v={{ asset_version }}"',
            video_html,
        )


if __name__ == "__main__":
    unittest.main()
