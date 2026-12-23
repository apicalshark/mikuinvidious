# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
from urllib.parse import urljoin

from lxml import etree
from lxml import html as lxml_html

from miku.state import Network

_NYAA_PARSE_CONCURRENCY = 2
_nyaa_parse_semaphore = asyncio.Semaphore(_NYAA_PARSE_CONCURRENCY)
_PAGINATION_LINKS_XPATH = etree.XPath(
    "descendant-or-self::ul[contains(concat(' ', normalize-space(@class), ' '), ' pagination ')]//li//a"
)
_TORRENT_ROWS_XPATH = etree.XPath(
    "descendant-or-self::table[contains(concat(' ', normalize-space(@class), ' '), ' torrent-list ')]//tbody//tr"
)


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


def _to_int(value) -> int:
    """Best-effort int() for scraped table cells. Upstream text may be
    empty, dashed, or comma-grouped ("1,234"); never raise."""
    try:
        return int(str(value if value is not None else 0).replace(",", "").strip() or 0)
    except TypeError, ValueError:
        return 0


def _parse_html_document(raw_html: str):
    if not raw_html or not raw_html.strip():
        return None
    try:
        return lxml_html.fromstring(raw_html)
    except ValueError, etree.ParserError:
        return None


def _extract_total_pages(doc) -> int:
    page_nums = []
    for link in _PAGINATION_LINKS_XPATH(doc):
        txt = link.text_content().strip()
        if txt.isdigit():
            page_nums.append(int(txt))
    return max(page_nums) if page_nums else 1


def _extract_results(doc, base_url: str) -> list[NyaaResult]:
    results: list[NyaaResult] = []
    for row_node in _TORRENT_ROWS_XPATH(doc):
        row_classes = (row_node.get("class") or "").split()
        is_trusted = "success" in row_classes
        is_remake = "danger" in row_classes
        is_batch = "warning" in row_classes

        cells = [child for child in row_node if child.tag == "td"]

        title_td = cells[1] if len(cells) > 1 else None
        title_link = None
        if title_td is not None:
            title_links = title_td.findall(".//a")
            if title_links:
                title_link = title_links[-1]

        title = (title_link.get("title") or title_link.text_content()) if title_link is not None else ""
        detail_path = title_link.get("href") if title_link is not None else None
        item_id = detail_path.split("/")[-1] if detail_path else "0"

        download_td = cells[2] if len(cells) > 2 else None
        torrent_href = ""
        magnet_url = ""
        if download_td is not None:
            for link in download_td.iter("a"):
                href = link.get("href") or ""
                if not torrent_href and href.endswith(".torrent"):
                    torrent_href = href
                if not magnet_url and href.startswith("magnet:"):
                    magnet_url = href
                if torrent_href and magnet_url:
                    break
        torrent_url = urljoin(base_url, torrent_href)

        size_td = cells[3] if len(cells) > 3 else None
        timestamp_td = cells[4] if len(cells) > 4 else None
        seeders_td = cells[5] if len(cells) > 5 else None
        leechers_td = cells[6] if len(cells) > 6 else None
        downloads_td = cells[7] if len(cells) > 7 else None

        results.append(
            NyaaResult(
                id=item_id,
                title=title,
                url=urljoin(base_url, detail_path or ""),
                torrent_url=torrent_url,
                magnet_url=magnet_url,
                size=size_td.text_content().strip() if size_td is not None else "",
                timestamp=_to_int(timestamp_td.get("data-timestamp") if timestamp_td is not None else None),
                seeders=_to_int(seeders_td.text_content() if seeders_td is not None else None),
                leechers=_to_int(leechers_td.text_content() if leechers_td is not None else None),
                downloads=_to_int(downloads_td.text_content() if downloads_td is not None else None),
                is_trusted=is_trusted,
                is_remake=is_remake,
                is_batch=is_batch,
            )
        )
    return results


def _parse_first_page(raw_html: str, base_url: str) -> tuple[int, list[NyaaResult]]:
    doc = _parse_html_document(raw_html)
    if doc is None:
        return 1, []
    return _extract_total_pages(doc), _extract_results(doc, base_url)


def _parse_pages(pages_html: list[str], base_url: str) -> list[NyaaResult]:
    results: list[NyaaResult] = []
    for raw_html in pages_html:
        doc = _parse_html_document(raw_html)
        if doc is not None:
            results.extend(_extract_results(doc, base_url))
    return results


async def _run_nyaa_parse(fn, *args):
    async with _nyaa_parse_semaphore:
        return await asyncio.to_thread(fn, *args)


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

    first_page_html = await fetch_html(1)
    if not first_page_html:
        return []

    total_pages, all_results = await _run_nyaa_parse(_parse_first_page, first_page_html, base_url)
    target_pages = min(total_pages, max_pages)

    if target_pages > 1:
        remaining_pages = await asyncio.gather(*(fetch_html(p) for p in range(2, target_pages + 1)))
        remaining_html = [html for html in remaining_pages if html]
        if remaining_html:
            all_results.extend(await _run_nyaa_parse(_parse_pages, remaining_html, base_url))

    unique_results = []
    seen_ids = set()
    for res in all_results:
        if res.id not in seen_ids:
            unique_results.append(res)
            seen_ids.add(res.id)

    return unique_results
