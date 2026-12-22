import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_RUN_TESTS_PATH = Path(__file__).resolve().parent.parent / "tools" / "run_tests.py"
_SPEC = importlib.util.spec_from_file_location("run_tests_tool", _RUN_TESTS_PATH)
assert _SPEC is not None and _SPEC.loader is not None
run_tests = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(run_tests)


class RunTestsToolTests(unittest.TestCase):
    def _write_temp_module(self, tmp_dir: str, name: str, source: str) -> str:
        Path(tmp_dir, f"{name}.py").write_text(source, encoding="utf-8")
        return name

    def test_run_module_batch_returns_counts_and_skips(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            mod_name = self._write_temp_module(
                tmp_dir,
                "tmp_runner_sample_skip",
                (
                    "import unittest\n"
                    "class SampleTests(unittest.TestCase):\n"
                    "    def test_ok(self):\n"
                    "        self.assertTrue(True)\n"
                    "    @unittest.skip('missing tool')\n"
                    "    def test_skipped(self):\n"
                    "        pass\n"
                ),
            )
            sys.path.insert(0, tmp_dir)
            try:
                ok, output, tests_run, skipped = run_tests._run_module_batch([mod_name])
            finally:
                sys.path.remove(tmp_dir)
                sys.modules.pop(mod_name, None)

        self.assertTrue(ok)
        self.assertEqual(output, "")
        self.assertEqual(tests_run, 2)
        self.assertEqual(skipped, [(f"{mod_name}.SampleTests.test_skipped", "missing tool")])

    def test_main_prints_summary_and_skips_with_and_without_fail_on_skip(self):
        batch_result = (True, "", 5, [("test_audio_cache.AudioCacheTests.test_a", "redis-server required")])
        with patch.object(run_tests, "_run_module_batch", return_value=batch_result):
            stdout_default = io.StringIO()
            stderr_default = io.StringIO()
            with contextlib.redirect_stdout(stdout_default), contextlib.redirect_stderr(stderr_default):
                code_default = run_tests.main(["test_audio_cache"])

            stdout_strict = io.StringIO()
            stderr_strict = io.StringIO()
            with contextlib.redirect_stdout(stdout_strict), contextlib.redirect_stderr(stderr_strict):
                code_strict = run_tests.main(["--fail-on-skip", "test_audio_cache"])

        self.assertEqual(code_default, 0)
        self.assertIn(
            "SKIPPED: test_audio_cache.AudioCacheTests.test_a (redis-server required)", stdout_default.getvalue()
        )
        self.assertIn("Ran 5 tests (1 skipped)", stdout_default.getvalue())
        self.assertEqual(stderr_default.getvalue(), "")

        self.assertEqual(code_strict, 1)
        self.assertIn(
            "SKIPPED: test_audio_cache.AudioCacheTests.test_a (redis-server required)", stdout_strict.getvalue()
        )
        self.assertIn("Ran 5 tests (1 skipped)", stdout_strict.getvalue())
        self.assertIn("--fail-on-skip", stderr_strict.getvalue())

    def test_main_fail_on_skip_passes_when_zero_skips(self):
        batch_result = (True, "", 3, [])
        with patch.object(run_tests, "_run_module_batch", return_value=batch_result):
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                code = run_tests.main(["--fail-on-skip", "test_bvid"])

        self.assertEqual(code, 0)
        self.assertEqual(stdout_buf.getvalue().strip(), "Ran 3 tests (0 skipped)")
        self.assertEqual(stderr_buf.getvalue(), "")

    def test_report_results_prints_summary_on_failure_and_aggregates_batches(self):
        results = [
            (True, "", 4, [("test_mod.Case.test_skip_1", "reason 1")]),
            (False, "FAIL: test_mod2.Case.test_bad\n", 6, [("test_mod2.Case.test_skip_2", "reason 2")]),
        ]
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            code = run_tests._report_results(results, fail_on_skip=False)

        self.assertEqual(code, 1)
        self.assertIn("FAIL: test_mod2.Case.test_bad", stderr_buf.getvalue())
        self.assertIn("SKIPPED: test_mod.Case.test_skip_1 (reason 1)", stdout_buf.getvalue())
        self.assertIn("SKIPPED: test_mod2.Case.test_skip_2 (reason 2)", stdout_buf.getvalue())
        self.assertIn("Ran 10 tests (2 skipped)", stdout_buf.getvalue())
