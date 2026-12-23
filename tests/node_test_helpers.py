import shutil
import subprocess
import unittest
from collections.abc import Mapping
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
DOM_MOCK_PATH = TESTS_DIR / "js" / "dom_mock.js"


def find_node() -> str | None:
    return shutil.which("node") or shutil.which("nodejs")


def require_node() -> str:
    node_bin = find_node()
    if not node_bin:
        raise unittest.SkipTest("node executable not found")
    return node_bin


def run_node_script(
    script: str,
    *args: str,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    node_bin = require_node()
    return subprocess.run(
        [node_bin, "-e", script, *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
        env=env,
        timeout=timeout,
    )


def assert_node_script(
    test_case: unittest.TestCase,
    script: str,
    *args: str,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = run_node_script(script, *args, cwd=cwd, env=env, timeout=timeout)
    test_case.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
    return proc
