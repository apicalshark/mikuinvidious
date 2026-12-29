import argparse
import contextlib
import io
import os
import sys
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / "tests"
sys.path.insert(0, str(ROOT / "python"))


def _configure_env() -> None:
    os.environ.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
    os.environ.setdefault("no_proxy", "localhost,127.0.0.1,::1")
    py_dir = str(ROOT / "python")
    existing = os.environ.get("PYTHONPATH", "")
    parts = [p for p in existing.split(os.pathsep) if p]
    if py_dir not in parts:
        os.environ["PYTHONPATH"] = os.pathsep.join([py_dir, *parts])
    if py_dir not in sys.path:
        sys.path.insert(0, py_dir)
    tests_str = str(TESTS_DIR)
    if tests_str not in sys.path:
        sys.path.insert(0, tests_str)


class _IsolatedTestResult(unittest.TextTestResult):
    def startTest(self, test) -> None:
        cache_mod = sys.modules.get("miku.services.cache")
        if cache_mod is not None and hasattr(cache_mod, "_breakers"):
            cache_mod._breakers.clear()
        super().startTest(test)


_ALLOWED_TEST_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_offline_test_host(url: str) -> bool:
    host = (urlparse(str(url)).hostname or "").lower()
    return not host or host in _ALLOWED_TEST_HOSTS or host.endswith(".invalid")


def _install_offline_http_guard() -> None:
    try:
        import curl_cffi.requests
    except ImportError:
        curl_cffi = None
    else:
        orig_request = curl_cffi.requests.AsyncSession.request
        if not getattr(orig_request, "_miku_offline_guarded", False):

            async def _guarded_request(self, method, url, *args, **kwargs):
                if not _is_offline_test_host(url):
                    raise AssertionError(f"Offline test guard blocked external HTTP request: {method} {url}")
                return await orig_request(self, method, url, *args, **kwargs)

            _guarded_request._miku_offline_guarded = True  # type: ignore[attr-defined]
            curl_cffi.requests.AsyncSession.request = _guarded_request

    import asyncio

    orig_open_connection = asyncio.open_connection
    if not getattr(orig_open_connection, "_miku_offline_guarded", False):

        async def _guarded_open_connection(host=None, port=None, *args, **kwargs):
            host_str = (str(host) if host is not None else "").lower().strip("[]")
            if host_str and host_str not in _ALLOWED_TEST_HOSTS and not host_str.endswith(".invalid"):
                raise AssertionError(f"Offline test guard blocked external TCP connection: {host}:{port}")
            return await orig_open_connection(host, port, *args, **kwargs)

        _guarded_open_connection._miku_offline_guarded = True  # type: ignore[attr-defined]
        asyncio.open_connection = _guarded_open_connection


def _run_module_batch(module_names: list[str]) -> tuple[bool, str, int, list[tuple[str, str]]]:
    _configure_env()
    _install_offline_http_guard()

    import_buf = io.StringIO()
    with contextlib.redirect_stdout(import_buf), contextlib.redirect_stderr(import_buf):
        loader = unittest.TestLoader()
        suite = unittest.TestSuite()
        for name in module_names:
            suite.addTests(loader.loadTestsFromName(name))

    runner_buf = io.StringIO()
    runner = unittest.TextTestRunner(stream=runner_buf, verbosity=0, buffer=True, resultclass=_IsolatedTestResult)
    result = runner.run(suite)
    skipped = [(test.id() if hasattr(test, "id") else str(test), reason) for test, reason in result.skipped]
    if not result.wasSuccessful():
        return False, runner_buf.getvalue(), result.testsRun, skipped
    return True, "", result.testsRun, skipped


def _report_results(
    results: list[tuple[bool, str, int, list[tuple[str, str]]]],
    *,
    fail_on_skip: bool,
) -> int:
    all_ok = True
    failed_outputs: list[str] = []
    total_run = 0
    skipped_tests: list[tuple[str, str]] = []

    for ok, output, tests_run, skipped in results:
        if not ok:
            all_ok = False
            if output:
                failed_outputs.append(output)
        total_run += tests_run
        skipped_tests.extend(skipped)

    if failed_outputs:
        sys.stderr.write("\n".join(failed_outputs))

    for test_id, reason in skipped_tests:
        print(f"SKIPPED: {test_id} ({reason})")

    print(f"Ran {total_run} tests ({len(skipped_tests)} skipped)")

    if not all_ok:
        return 1
    if fail_on_skip and skipped_tests:
        sys.stderr.write(f"ERROR: {len(skipped_tests)} test(s) skipped with --fail-on-skip\n")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    os.environ.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
    os.environ.setdefault("no_proxy", "localhost,127.0.0.1,::1")

    parser = argparse.ArgumentParser()
    parser.add_argument("--fail-on-skip", action="store_true")
    parser.add_argument("targets", nargs="*")
    args = parser.parse_args(argv)

    if args.targets:
        return _report_results([_run_module_batch(args.targets)], fail_on_skip=args.fail_on_skip)

    modules = sorted(p.stem for p in TESTS_DIR.glob("test_*.py"))
    workers = min(os.cpu_count() or 4, len(modules))
    if workers <= 1:
        return _report_results([_run_module_batch(modules)], fail_on_skip=args.fail_on_skip)

    buckets: list[list[str]] = [[] for _ in range(workers)]
    for idx, mod in enumerate(modules):
        buckets[idx % workers].append(mod)

    with ProcessPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_run_module_batch, buckets))

    return _report_results(results, fail_on_skip=args.fail_on_skip)


if __name__ == "__main__":
    raise SystemExit(main())
