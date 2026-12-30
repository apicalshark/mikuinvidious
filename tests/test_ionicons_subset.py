# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import subset_ionicons  # noqa: E402


class TestIoniconsSubset(unittest.TestCase):
    def _copy_fixture(self, tmp_root: Path) -> None:
        for rel in (
            "templates/themes/modern",
            "static/themes/modern/js",
        ):
            shutil.copytree(ROOT / rel, tmp_root / rel)
        for rel in (
            "templates/macros.html",
            "static/themes/modern/css/ionicons-subset.css",
            "static/themes/modern/css/main.css",
            "static/themes/modern/fonts/ionicons.woff2",
        ):
            dest = tmp_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, dest)

    def test_repo_ionicons_subset_is_valid(self):
        errors = subset_ionicons.check_subset(ROOT)
        self.assertEqual(errors, [])

    def test_check_fails_when_unsubsetted_icon_added_to_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            self._copy_fixture(tmp_root)
            home = tmp_root / "templates" / "themes" / "modern" / "home.html"
            home.write_text(
                home.read_text(encoding="utf-8") + '\n<i class="icon ion-ios-rocket"></i>\n',
                encoding="utf-8",
            )
            errors = subset_ionicons.check_subset(tmp_root)
            self.assertTrue(any("ion-ios-rocket" in err for err in errors), errors)

    def test_check_fails_when_unsubsetted_icon_added_to_js(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            self._copy_fixture(tmp_root)
            js_file = tmp_root / "static" / "themes" / "modern" / "js" / "themes.js"
            js_file.write_text(
                js_file.read_text(encoding="utf-8") + '\nconst unusedIcon = "icon ion-md-rocket";\n',
                encoding="utf-8",
            )
            errors = subset_ionicons.check_subset(tmp_root)
            self.assertTrue(any("ion-md-rocket" in err for err in errors), errors)

    def test_check_fails_when_ionicons_min_css_readded_to_base_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            self._copy_fixture(tmp_root)
            base = tmp_root / "templates" / "themes" / "modern" / "base.html"
            base.write_text(
                base.read_text(encoding="utf-8").replace(
                    "</head>",
                    '<link rel="stylesheet" href="/static/themes/modern/css/ionicons.min.css" /></head>',
                ),
                encoding="utf-8",
            )
            errors = subset_ionicons.check_subset(tmp_root)
            self.assertTrue(any("base.html still references ionicons.min.css" in err for err in errors), errors)

    def test_check_fails_when_legacy_font_file_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            self._copy_fixture(tmp_root)
            (tmp_root / "static" / "themes" / "modern" / "fonts" / "ionicons.ttf").write_bytes(b"fake")
            errors = subset_ionicons.check_subset(tmp_root)
            self.assertTrue(any("ionicons.ttf" in err for err in errors), errors)

    def test_check_fails_when_main_css_missing_font_display_swap(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            self._copy_fixture(tmp_root)
            main_css = tmp_root / "static" / "themes" / "modern" / "css" / "main.css"
            main_css.write_text(
                main_css.read_text(encoding="utf-8").replace("font-display:swap", ""),
                encoding="utf-8",
            )
            errors = subset_ionicons.check_subset(tmp_root)
            self.assertTrue(any("font-display: swap" in err for err in errors), errors)

    def test_package_json_pins_ionicons_v4(self):
        pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        version = pkg.get("devDependencies", {}).get("ionicons", "")
        self.assertTrue(version.startswith("4."), f"Expected ionicons 4.x pin, got {version!r}")

    def test_check_fails_when_installed_ionicons_missing_v4_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            self._copy_fixture(tmp_root)
            (tmp_root / "node_modules" / "ionicons" / "dist").mkdir(parents=True)
            errors = subset_ionicons.check_subset(tmp_root)
            self.assertTrue(any("ionicons.min.css" in err for err in errors), errors)
            self.assertTrue(any("ionicons.woff2" in err for err in errors), errors)


if __name__ == "__main__":
    unittest.main()
