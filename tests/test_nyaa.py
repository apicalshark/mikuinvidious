# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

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
        self.assertEqual(first.title, "[Sub] Show 01 [1080p]")
        self.assertEqual(first.url, "https://nyaa.si/view/101")
        self.assertEqual(first.torrent_url, "https://nyaa.si/download/101.torrent")
        self.assertEqual(first.magnet_url, "magnet:?xt=urn:btih:aaa")
        self.assertEqual(first.size, "1.2 GiB")
        self.assertEqual(first.timestamp, 1700000001)
        self.assertEqual(first.seeders, 1234)
        self.assertEqual(first.leechers, 56)
        self.assertEqual(first.downloads, 7890)
        self.assertTrue(first.is_trusted)
        self.assertFalse(first.is_remake)
        self.assertFalse(first.is_batch)

        second = results[1]
        self.assertEqual(second.title, "Fallback Title Text")
        self.assertFalse(second.is_trusted)
        self.assertTrue(second.is_remake)
        self.assertFalse(second.is_batch)

        third = results[2]
        self.assertFalse(third.is_trusted)
        self.assertFalse(third.is_remake)
        self.assertTrue(third.is_batch)

        fourth = results[3]
        self.assertTrue(fourth.is_trusted)
        self.assertFalse(fourth.is_remake)
        self.assertTrue(fourth.is_batch)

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
        self.assertEqual(empty_row.id, "0")
        self.assertEqual(empty_row.title, "")
        self.assertEqual(empty_row.url, "https://nyaa.si/")
        self.assertEqual(empty_row.torrent_url, "https://nyaa.si/")
        self.assertEqual(empty_row.magnet_url, "")
        self.assertEqual(empty_row.size, "")
        self.assertEqual(empty_row.timestamp, 0)
        self.assertEqual(empty_row.seeders, 0)
        self.assertEqual(empty_row.leechers, 0)
        self.assertEqual(empty_row.downloads, 0)
        self.assertFalse(empty_row.is_trusted)
        self.assertFalse(empty_row.is_remake)
        self.assertFalse(empty_row.is_batch)

        partial_row = results[1]
        self.assertEqual(partial_row.id, "205")
        self.assertEqual(partial_row.title, "Partial Row")
        self.assertEqual(partial_row.url, "https://nyaa.si/view/205")
        self.assertEqual(partial_row.torrent_url, "https://nyaa.si/")
        self.assertEqual(partial_row.magnet_url, "")
        self.assertEqual(partial_row.size, "")
        self.assertEqual(partial_row.timestamp, 0)
        self.assertEqual(partial_row.seeders, 0)
        self.assertEqual(partial_row.leechers, 0)
        self.assertEqual(partial_row.downloads, 0)

    async def test_first_page_404_returns_empty_list(self):
        client = _FakeClient({1: _FakeResponse("", status_code=404)})

        with patch.object(nyaa.Network, "get_async_client", new=AsyncMock(return_value=client)):
            results = await nyaa.search_nyaa("Missing")

        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
