# Copyright (c) 2023-2026 MikuInvidious Team
# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
from dataclasses import dataclass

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


class NyaaFetchError(RuntimeError):
    """Raised when Nyaa page-1 fetch or HTML parse fails with raise_on_error=True."""


@dataclass
class NyaaResult:
    id: str = "0"
    title: str = ""
    magnet_url: str = ""
    size: str = ""
    seeders: int = 0
    leechers: int = 0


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


def _extract_results(doc) -> list[NyaaResult]:
    results: list[NyaaResult] = []
    for row_node in _TORRENT_ROWS_XPATH(doc):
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
        magnet_url = ""
        if download_td is not None:
            for link in download_td.iter("a"):
                href = link.get("href") or ""
                if href.startswith("magnet:"):
                    magnet_url = href
                    break

        size_td = cells[3] if len(cells) > 3 else None
        seeders_td = cells[5] if len(cells) > 5 else None
        leechers_td = cells[6] if len(cells) > 6 else None

        results.append(
            NyaaResult(
                id=item_id,
                title=title,
                magnet_url=magnet_url,
                size=size_td.text_content().strip() if size_td is not None else "",
                seeders=_to_int(seeders_td.text_content() if seeders_td is not None else None),
                leechers=_to_int(leechers_td.text_content() if leechers_td is not None else None),
            )
        )
    return results


def _parse_first_page(raw_html: str, *, raise_on_error: bool = False) -> tuple[int, list[NyaaResult]]:
    doc = _parse_html_document(raw_html)
    if doc is None:
        if raise_on_error:
            raise NyaaFetchError("Nyaa page 1 returned empty or unparseable HTML")
        return 1, []
    return _extract_total_pages(doc), _extract_results(doc)


def _parse_pages(pages_html: list[str]) -> list[NyaaResult]:
    results: list[NyaaResult] = []
    for raw_html in pages_html:
        doc = _parse_html_document(raw_html)
        if doc is not None:
            results.extend(_extract_results(doc))
    return results


async def _run_nyaa_parse(fn, *args, **kwargs):
    async with _nyaa_parse_semaphore:
        return await asyncio.to_thread(fn, *args, **kwargs)


async def search_nyaa(
    query: str,
    trusted_only: bool = True,
    max_pages: int = 7,
    raise_on_error: bool = False,
) -> list[NyaaResult]:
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
                if raise_on_error and page_num == 1:
                    raise NyaaFetchError("Nyaa page 1 returned HTTP 404")
                return None
            resp.raise_for_status()
            return resp.text
        except NyaaFetchError:
            raise
        except Exception as e:
            print(f"[Nyaa] Page {page_num} fetch error: {e}")
            if raise_on_error and page_num == 1:
                raise NyaaFetchError(f"Nyaa page 1 fetch error: {e}") from e
            return None

    first_page_html = await fetch_html(1)
    if not first_page_html:
        if raise_on_error:
            raise NyaaFetchError("Nyaa page 1 returned empty response")
        return []

    total_pages, all_results = await _run_nyaa_parse(
        _parse_first_page,
        first_page_html,
        raise_on_error=raise_on_error,
    )
    target_pages = min(total_pages, max_pages)

    if target_pages > 1:
        remaining_pages = await asyncio.gather(*(fetch_html(p) for p in range(2, target_pages + 1)))
        remaining_html = [html for html in remaining_pages if html]
        if remaining_html:
            all_results.extend(await _run_nyaa_parse(_parse_pages, remaining_html))

    unique_results = []
    seen_ids = set()
    for res in all_results:
        if res.id not in seen_ids:
            unique_results.append(res)
            seen_ids.add(res.id)

    return unique_results
