# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import threading
import time
import unittest
from unittest.mock import AsyncMock, patch

from miku.media import nyaa


class _FakeResponse:
    def __init__(self, text: str, status_code: int = 200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeClient:
    def __init__(self, pages: dict[int, _FakeResponse]):
        self.pages = pages
        self.calls: list[dict] = []

    async def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": headers, "timeout": timeout})
        page_num = int((params or {}).get("p", 1))
        return self.pages.get(page_num, _FakeResponse("", status_code=404))


class TestSearchNyaa(unittest.IsolatedAsyncioTestCase):
    async def test_pagination_flags_and_deduplication(self):
        page1_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr class="success">
                <td>Cat</td>
                <td>
                  <a href="/view/101#comments" class="comments">3</a>
                  <a href="/view/101" title="[Sub] Show 01 [1080p]">Truncated</a>
                </td>
                <td>
                  <a href="/download/101.torrent">DL</a>
                  <a href="magnet:?xt=urn:btih:aaa">Magnet</a>
                </td>
                <td> 1.2 GiB </td>
                <td data-timestamp="1700000001">2023-11-14</td>
                <td>1,234</td>
                <td>56</td>
                <td>7,890</td>
              </tr>
              <tr class="danger">
                <td>Cat</td>
                <td>
                  <a href="/view/102">Fallback Title Text</a>
                </td>
                <td>
                  <a href="/download/102.torrent">DL</a>
                  <a href="magnet:?xt=urn:btih:bbb">Magnet</a>
                </td>
                <td>500 MiB</td>
                <td data-timestamp="1700000002">2023-11-14</td>
                <td>10</td>
                <td>2</td>
                <td>30</td>
              </tr>
            </tbody>
          </table>
          <ul class="pagination">
            <li><a href="?p=1">&laquo;</a></li>
            <li><a href="?p=1">1</a></li>
            <li><a href="?p=2">2</a></li>
            <li><a href="?p=5">5</a></li>
            <li><a href="?p=2">&raquo;</a></li>
          </ul>
        </body></html>
        """
        page2_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr class="default">
                <td>Cat</td>
                <td><a href="/view/101" title="Duplicate Row">Duplicate Row</a></td>
                <td>
                  <a href="/download/101.torrent">DL</a>
                  <a href="magnet:?xt=urn:btih:aaa">Magnet</a>
                </td>
                <td>1.2 GiB</td>
                <td data-timestamp="1700000001">2023-11-14</td>
                <td>1</td>
                <td>0</td>
                <td>1</td>
              </tr>
              <tr class="warning">
                <td>Cat</td>
                <td><a href="/view/103" title="[Sub] Show Batch">Batch</a></td>
                <td>
                  <a href="/download/103.torrent">DL</a>
                  <a href="magnet:?xt=urn:btih:ccc">Magnet</a>
                </td>
                <td>12.4 GiB</td>
                <td data-timestamp="1700000003">2023-11-14</td>
                <td>42</td>
                <td>5</td>
                <td>999</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """
        page3_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr class="success warning">
                <td>Cat</td>
                <td><a href="/view/104" title="[Sub] Show S2">S2</a></td>
                <td>
                  <a href="/download/104.torrent">DL</a>
                  <a href="magnet:?xt=urn:btih:ddd">Magnet</a>
                </td>
                <td>800 MiB</td>
                <td data-timestamp="1700000004">2023-11-14</td>
                <td>7</td>
                <td>1</td>
                <td>25</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """

        client = _FakeClient(
            {
                1: _FakeResponse(page1_html),
                2: _FakeResponse(page2_html),
                3: _FakeResponse(page3_html),
            }
        )

        with patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client)):
            results = await nyaa.search_nyaa("Show", trusted_only=True, max_pages=3)

        fetched_pages = [c["params"].get("p", 1) for c in client.calls]
        self.assertEqual(fetched_pages, [1, 2, 3])
        self.assertEqual([r.id for r in results], ["101", "102", "103", "104"])

        first = results[0]
        self.assertEqual(
            first,
            nyaa.NyaaResult(
                id="101",
                title="[Sub] Show 01 [1080p]",
                magnet_url="magnet:?xt=urn:btih:aaa",
                size="1.2 GiB",
                seeders=1234,
                leechers=56,
            ),
        )
        for removed in (
            "category",
            "url",
            "torrent_url",
            "timestamp",
            "downloads",
            "is_trusted",
            "is_remake",
            "is_batch",
        ):
            self.assertFalse(hasattr(first, removed))

        second = results[1]
        self.assertEqual(second.title, "Fallback Title Text")
        self.assertEqual(second.magnet_url, "magnet:?xt=urn:btih:bbb")
        self.assertEqual(second.size, "500 MiB")
        self.assertEqual(second.seeders, 10)
        self.assertEqual(second.leechers, 2)

        third = results[2]
        self.assertEqual(third.title, "[Sub] Show Batch")
        self.assertEqual(third.seeders, 42)
        self.assertEqual(third.leechers, 5)

        fourth = results[3]
        self.assertEqual(fourth.title, "[Sub] Show S2")
        self.assertEqual(fourth.seeders, 7)
        self.assertEqual(fourth.leechers, 1)

    async def test_missing_optional_cells_default_safely(self):
        malformed_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr>
                <td>Cat</td>
                <td></td>
              </tr>
              <tr>
                <td>Cat</td>
                <td><a href="/view/205" title="Partial Row">Partial</a></td>
                <td><span>No links</span></td>
                <td></td>
                <td>no-timestamp</td>
                <td>-</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """
        client = _FakeClient({1: _FakeResponse(malformed_html)})

        with patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client)):
            results = await nyaa.search_nyaa("Partial", trusted_only=False)

        self.assertEqual(len(results), 2)

        empty_row = results[0]
        self.assertEqual(
            empty_row,
            nyaa.NyaaResult(id="0", title="", magnet_url="", size="", seeders=0, leechers=0),
        )

        partial_row = results[1]
        self.assertEqual(
            partial_row,
            nyaa.NyaaResult(id="205", title="Partial Row", magnet_url="", size="", seeders=0, leechers=0),
        )

    async def test_first_page_404_returns_empty_list(self):
        client = _FakeClient({1: _FakeResponse("", status_code=404)})

        with patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client)):
            results = await nyaa.search_nyaa("Missing")

        self.assertEqual(results, [])

    async def test_page_one_is_parsed_once(self):
        page1_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr class="success">
                <td>Cat</td>
                <td><a href="/view/301" title="Page 1 Row">Row 1</a></td>
                <td>
                  <a href="/download/301.torrent">DL</a>
                  <a href="magnet:?xt=urn:btih:301">Magnet</a>
                </td>
                <td>1.0 GiB</td>
                <td data-timestamp="1700000301">2023-11-14</td>
                <td>12</td>
                <td>1</td>
                <td>50</td>
              </tr>
            </tbody>
          </table>
          <ul class="pagination">
            <li><a href="?p=1">1</a></li>
            <li><a href="?p=2">2</a></li>
            <li><a href="?p=3">3</a></li>
          </ul>
        </body></html>
        """
        page2_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr>
                <td>Cat</td>
                <td><a href="/view/302" title="Page 2 Row">Row 2</a></td>
                <td></td>
                <td>2.0 GiB</td>
                <td data-timestamp="1700000302">2023-11-14</td>
                <td>5</td>
                <td>0</td>
                <td>10</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """
        page3_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr>
                <td>Cat</td>
                <td><a href="/view/303" title="Page 3 Row">Row 3</a></td>
                <td></td>
                <td>3.0 GiB</td>
                <td data-timestamp="1700000303">2023-11-14</td>
                <td>8</td>
                <td>2</td>
                <td>20</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """
        client = _FakeClient(
            {
                1: _FakeResponse(page1_html),
                2: _FakeResponse(page2_html),
                3: _FakeResponse(page3_html),
            }
        )

        with (
            patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client)),
            patch.object(nyaa.lxml_html, "fromstring", wraps=nyaa.lxml_html.fromstring) as mock_fromstring,
        ):
            results = await nyaa.search_nyaa("Show", max_pages=3)

        self.assertEqual([r.id for r in results], ["301", "302", "303"])
        self.assertEqual(mock_fromstring.call_count, 3)

    async def test_empty_whitespace_and_malformed_html_return_empty_safely(self):
        for bad_html in (
            "   \n\t  ",
            '<?xml version="1.0" encoding="utf-8"?><html></html>',
            "<!-- comment only -->",
        ):
            client = _FakeClient({1: _FakeResponse(bad_html)})
            with patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client)):
                results = await nyaa.search_nyaa("Malformed")
            self.assertEqual(results, [])

        page1_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr>
                <td>Cat</td>
                <td><a href="/view/401" title="Valid Row">Valid</a></td>
              </tr>
            </tbody>
          </table>
          <ul class="pagination">
            <li><a href="?p=1">1</a></li>
            <li><a href="?p=2">2</a></li>
            <li><a href="?p=3">3</a></li>
          </ul>
        </body></html>
        """
        client = _FakeClient(
            {
                1: _FakeResponse(page1_html),
                2: _FakeResponse("   "),
                3: _FakeResponse('<?xml version="1.0" encoding="utf-8"?><html></html>'),
            }
        )
        with patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client)):
            results = await nyaa.search_nyaa("PartialBad", max_pages=3)

        self.assertEqual([r.id for r in results], ["401"])

    async def test_parsing_offloads_and_yields_to_concurrent_tasks(self):
        page1_html = """
        <html><body>
          <table class="torrent-list">
            <tbody>
              <tr>
                <td>Cat</td>
                <td><a href="/view/501" title="Threaded Row">Threaded</a></td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """
        client = _FakeClient({1: _FakeResponse(page1_html)})
        loop_thread_id = threading.get_ident()
        parse_thread_ids: list[int] = []
        parse_started = threading.Event()
        allow_finish = threading.Event()
        released_by_concurrent_task = False
        real_fromstring = nyaa.lxml_html.fromstring

        def blocking_fromstring(raw_html):
            nonlocal released_by_concurrent_task
            parse_thread_ids.append(threading.get_ident())
            parse_started.set()
            released_by_concurrent_task = allow_finish.wait(timeout=2.0)
            return real_fromstring(raw_html)

        async def concurrent_task():
            while not parse_started.is_set():
                await asyncio.sleep(0.005)
            allow_finish.set()
            return "ran"

        with (
            patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client)),
            patch.object(nyaa.lxml_html, "fromstring", side_effect=blocking_fromstring),
        ):
            results, task_result = await asyncio.gather(nyaa.search_nyaa("Threaded"), concurrent_task())

        self.assertEqual(task_result, "ran")
        self.assertTrue(released_by_concurrent_task)
        self.assertEqual(len(parse_thread_ids), 1)
        self.assertNotEqual(parse_thread_ids[0], loop_thread_id)
        self.assertEqual([r.id for r in results], ["501"])

    async def test_parse_concurrency_bounded_by_semaphore(self):
        lock = threading.Lock()
        active = 0
        max_active = 0

        def slow_parse():
            nonlocal active, max_active
            with lock:
                active += 1
                if active > max_active:
                    max_active = active
            time.sleep(0.03)
            with lock:
                active -= 1
            return True

        results = await asyncio.gather(*(nyaa._run_nyaa_parse(slow_parse) for _ in range(4)))
        self.assertEqual(results, [True, True, True, True])
        self.assertLessEqual(max_active, nyaa._NYAA_PARSE_CONCURRENCY)
        self.assertEqual(nyaa._NYAA_PARSE_CONCURRENCY, 2)

    async def test_raise_on_error_distinguishes_valid_empty_from_failures(self):
        valid_empty_html = "<html><body><div class='container'><h3>No results found</h3></div></body></html>"
        client_empty = _FakeClient({1: _FakeResponse(valid_empty_html)})
        with patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client_empty)):
            results = await nyaa.search_nyaa("NothingHere", raise_on_error=True)
        self.assertEqual(results, [])

        for status_code, body in (
            (500, "Internal Server Error"),
            (404, ""),
            (200, "   \n "),
            (200, '<?xml version="1.0" encoding="utf-8"?><html></html>'),
        ):
            client_err = _FakeClient({1: _FakeResponse(body, status_code=status_code)})
            with (
                patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client_err)),
                self.assertRaises(nyaa.NyaaFetchError),
            ):
                await nyaa.search_nyaa("Broken", raise_on_error=True)


if __name__ == "__main__":
    unittest.main()
