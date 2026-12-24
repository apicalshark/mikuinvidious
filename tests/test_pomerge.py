# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for semantic POT extraction drift checks in tools/pomerge.py."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import pomerge  # noqa: E402


def _make_pot(entries: str, pot_creation_date: str = "2026-01-01 00:00+0000") -> str:
    return (
        'msgid ""\n'
        'msgstr ""\n'
        f'"POT-Creation-Date: {pot_creation_date}\\n"\n'
        '"MIME-Version: 1.0\\n"\n'
        '"Content-Type: text/plain; charset=utf-8\\n"\n'
        '"Content-Transfer-Encoding: 8bit\\n"\n'
        "\n"
        f"{entries.strip()}\n"
    )


class TestPotSemanticComparison(unittest.TestCase):
    def _compare(self, committed_text: str, extracted_text: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            committed = tmp_dir / "committed.pot"
            extracted = tmp_dir / "extracted.pot"
            committed.write_text(committed_text, encoding="utf-8")
            extracted.write_text(extracted_text, encoding="utf-8")
            return pomerge.compare_pot_files(committed, extracted)

    def test_identical_entries_have_no_drift(self):
        body = (
            "#: python/miku/views/home.py:10\n"
            'msgid "Hello"\n'
            'msgstr ""\n'
            "\n"
            "#: static/themes/modern/js/comments.js:75\n"
            "#, python-format\n"
            'msgid "%(count)s reply"\n'
            'msgid_plural "%(count)s replies"\n'
            'msgstr[0] ""\n'
            'msgstr[1] ""\n'
        )
        pot = _make_pot(body)
        self.assertEqual(self._compare(pot, pot), [])

    def test_ignores_line_number_shifts_and_pot_creation_date(self):
        committed = _make_pot(
            "#: templates/themes/modern/base.html:12\n"
            'msgid "Home"\n'
            'msgstr ""\n'
            "\n"
            "#: static/themes/modern/js/comments.js:75\n"
            "#, python-format\n"
            'msgid "%(count)s reply"\n'
            'msgid_plural "%(count)s replies"\n'
            'msgstr[0] ""\n'
            'msgstr[1] ""\n',
            pot_creation_date="2026-01-01 00:00+0000",
        )
        extracted = _make_pot(
            "#: templates/themes/modern/base.html:99\n"
            "#: python/miku/views/home.py:42\n"
            'msgid "Home"\n'
            'msgstr ""\n'
            "\n"
            "#: static/themes/modern/js/comments.js:120\n"
            "#, python-format\n"
            'msgid "%(count)s reply"\n'
            'msgid_plural "%(count)s replies"\n'
            'msgstr[0] ""\n'
            'msgstr[1] ""\n',
            pot_creation_date="2026-12-23 12:34+0000",
        )
        self.assertEqual(self._compare(committed, extracted), [])

    def test_detects_added_msgid(self):
        committed = _make_pot('#: python/a.py:1\nmsgid "Home"\nmsgstr ""\n')
        extracted = _make_pot(
            '#: python/a.py:1\nmsgid "Home"\nmsgstr ""\n\n#: python/a.py:2\nmsgid "New label"\nmsgstr ""\n'
        )
        errors = self._compare(committed, extracted)
        self.assertTrue(any("New label" in err for err in errors), errors)

    def test_detects_removed_msgid(self):
        committed = _make_pot(
            '#: python/a.py:1\nmsgid "Home"\nmsgstr ""\n\n#: python/a.py:2\nmsgid "Old label"\nmsgstr ""\n'
        )
        extracted = _make_pot('#: python/a.py:1\nmsgid "Home"\nmsgstr ""\n')
        errors = self._compare(committed, extracted)
        self.assertTrue(any("Old label" in err for err in errors), errors)

    def test_detects_changed_msgid_plural(self):
        committed = _make_pot(
            '#: python/a.py:1\nmsgid "%(count)s item"\nmsgid_plural "%(count)s items"\nmsgstr[0] ""\nmsgstr[1] ""\n'
        )
        extracted = _make_pot(
            "#: python/a.py:1\n"
            'msgid "%(count)s item"\n'
            'msgid_plural "%(count)s total items"\n'
            'msgstr[0] ""\n'
            'msgstr[1] ""\n'
        )
        errors = self._compare(committed, extracted)
        self.assertTrue(any("%(count)s item" in err and "msgid_plural" in err for err in errors), errors)

    def test_detects_changed_flags(self):
        committed = _make_pot('#: python/a.py:1\nmsgid "Hello %(name)s"\nmsgstr ""\n')
        extracted = _make_pot('#: python/a.py:1\n#, python-format\nmsgid "Hello %(name)s"\nmsgstr ""\n')
        errors = self._compare(committed, extracted)
        self.assertTrue(any("Hello %(name)s" in err and "flag" in err for err in errors), errors)


class TestPotExtractionDriftCheck(unittest.TestCase):
    def test_repo_pot_has_no_semantic_drift(self):
        self.assertEqual(pomerge.check_pot_drift(), [])

    def test_babel_cfg_extracts_js_plural_comments_js_75(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_pot = Path(tmp) / "extracted.pot"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "babel.messages.frontend",
                    "extract",
                    "-F",
                    str(ROOT / "babel.cfg"),
                    "-o",
                    str(out_pot),
                    "static/themes/modern/js",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            text = out_pot.read_text(encoding="utf-8")
            self.assertRegex(text, r"static/themes/modern/js/comments\.js:\d+")
            self.assertIn('msgid_plural "%(count)s replies"', text)

    def test_check_pot_drift_cleans_up_temp_file_on_extraction_error(self):
        created_paths: list[Path] = []
        real_mkstemp = tempfile.mkstemp

        def tracking_mkstemp(*args, **kwargs):
            fd, name = real_mkstemp(*args, **kwargs)
            created_paths.append(Path(name))
            return fd, name

        failed = subprocess.CompletedProcess(args=["pybabel"], returncode=2, stdout="", stderr="boom")
        with (
            patch.object(pomerge.tempfile, "mkstemp", side_effect=tracking_mkstemp),
            patch.object(pomerge.subprocess, "run", return_value=failed),
        ):
            errors = pomerge.check_pot_drift()

        self.assertEqual(len(created_paths), 1)
        self.assertFalse(created_paths[0].exists())
        self.assertTrue(any("boom" in err for err in errors), errors)


if __name__ == "__main__":
    unittest.main()
