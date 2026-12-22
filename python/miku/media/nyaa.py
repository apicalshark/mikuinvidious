# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from miku.state import Network


class NyaaResult:
    def __init__(self, **kwargs):
        self.id = kwargs.get("id")
        self.category = kwargs.get("category")
        self.title = kwargs.get("title")
        self.url = kwargs.get("url")
        self.torrent_url = kwargs.get("torrent_url")
        self.magnet_url = kwargs.get("magnet_url")
        self.size = kwargs.get("size")
        self.timestamp = kwargs.get("timestamp")
        self.seeders = kwargs.get("seeders")
        self.leechers = kwargs.get("leechers")
        self.downloads = kwargs.get("downloads")
        self.is_trusted = kwargs.get("is_trusted", False)
        self.is_remake = kwargs.get("is_remake", False)
        self.is_batch = kwargs.get("is_batch", False)

    def to_dict(self):
        return vars(self)


def _to_int(value) -> int:
    """Best-effort int() for scraped table cells. Upstream text may be
    empty, dashed, or comma-grouped ("1,234"); never raise."""
    try:
        return int(str(value if value is not None else 0).replace(",", "").strip() or 0)
    except TypeError, ValueError:
        return 0


async def search_nyaa(query: str, trusted_only: bool = True, max_pages: int = 7) -> list[NyaaResult]:
    """
    Search nyaa.si with automatic page detection and parallel fetching.
    """

    base_url = "https://nyaa.si/"
    client = await Network.get_async_client()

    async def fetch_html(page_num):
        params = {"f": "2" if trusted_only else "0", "c": "1_3", "q": query}
        if page_num > 1:
            params["p"] = page_num

        try:
            resp = await client.get(
                base_url,
                params=params,
                headers={
                    "Referer": "https://nyaa.si/",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,webp,image/apng,*/*;q=0.8",
                },
                timeout=15.0,
            )
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.text
        except Exception as e:
            print(f"[Nyaa] Page {page_num} fetch error: {e}")
            return None

    # 1. Fetch the first page to detect the total page count
    first_page_html = await fetch_html(1)
    if not first_page_html:
        return []

    doc_first = BeautifulSoup(first_page_html, "lxml")

    # Parse the total page count
    # Nyaa's paginator usually lives in <ul class="pagination">
    # Find the last button that is numeric (not "»")
    total_pages = 1
    page_nums = []
    for p in doc_first.select("ul.pagination li a"):
        txt = p.get_text().strip()
        if txt.isdigit():
            page_nums.append(int(txt))
    if page_nums:
        total_pages = max(page_nums)

    # Cap the page count to avoid overloading Nyaa or getting IP-banned
    target_pages = min(total_pages, max_pages)

    # 2. Fetch any remaining pages concurrently
    pages_content = [first_page_html]
    if target_pages > 1:
        remaining_pages = await asyncio.gather(*(fetch_html(p) for p in range(2, target_pages + 1)))
        pages_content.extend([html for html in remaining_pages if html])

    all_results = []
    for html in pages_content:
        doc = BeautifulSoup(html, "lxml")
        for row_node in doc.select("table.torrent-list tbody tr"):
            row_classes = row_node.get("class") or []
            is_trusted = "success" in row_classes
            is_remake = "danger" in row_classes
            is_batch = "warning" in row_classes

            title_link = row_node.select_one("td:nth-child(2) a:last-child")
            title = (title_link.get("title") or title_link.get_text()) if title_link else ""
            detail_path = title_link.get("href") if title_link else None
            item_id = detail_path.split("/")[-1] if detail_path else "0"

            download_td = row_node.select_one("td:nth-child(3)")
            torrent_link = download_td.select_one('a[href$=".torrent"]') if download_td else None
            magnet_link = download_td.select_one('a[href^="magnet:"]') if download_td else None
            torrent_url = urljoin(base_url, (torrent_link.get("href") if torrent_link else None) or "")
            magnet_url = (magnet_link.get("href") if magnet_link else None) or ""

            size_td = row_node.select_one("td:nth-child(4)")
            timestamp_td = row_node.select_one("td:nth-child(5)")
            seeders_td = row_node.select_one("td:nth-child(6)")
            leechers_td = row_node.select_one("td:nth-child(7)")
            downloads_td = row_node.select_one("td:nth-child(8)")

            all_results.append(
                NyaaResult(
                    id=item_id,
                    title=title,
                    url=urljoin(base_url, detail_path or ""),
                    torrent_url=torrent_url,
                    magnet_url=magnet_url,
                    size=size_td.get_text().strip() if size_td else "",
                    timestamp=_to_int(timestamp_td.get("data-timestamp") if timestamp_td else None),
                    seeders=_to_int(seeders_td.get_text() if seeders_td else None),
                    leechers=_to_int(leechers_td.get_text() if leechers_td else None),
                    downloads=_to_int(downloads_td.get_text() if downloads_td else None),
                    is_trusted=is_trusted,
                    is_remake=is_remake,
                    is_batch=is_batch,
                )
            )

    # Deduplicate by ID
    unique_results = []
    seen_ids = set()
    for res in all_results:
        if res.id not in seen_ids:
            unique_results.append(res)
            seen_ids.add(res.id)

    return unique_results
