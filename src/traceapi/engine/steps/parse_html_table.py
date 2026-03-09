"""HTML table parse step — extract tabular data from HTML using CSS selectors."""

from __future__ import annotations

import re
from typing import Any


def _extract_tables_simple(html: str, selector: str | None = None) -> list[list[dict[str, str]]]:
    """Extract HTML tables into list of rows (list of dicts).

    Uses regex-based extraction. For production, BeautifulSoup/lxml is recommended.
    """
    if selector:
        sel = re.escape(selector.lstrip("#."))
        pattern = rf'<table[^>]*(?:id|class)\s*=\s*["\'][^"\']*{sel}[^"\']*["\'][^>]*>(.*?)</table>'
        table_blocks = re.findall(pattern, html, re.DOTALL | re.IGNORECASE)
        if not table_blocks:
            pattern = r"<table[^>]*>(.*?)</table>"
            table_blocks = re.findall(pattern, html, re.DOTALL | re.IGNORECASE)
    else:
        pattern = r"<table[^>]*>(.*?)</table>"
        table_blocks = re.findall(pattern, html, re.DOTALL | re.IGNORECASE)

    results = []
    for table_html in table_blocks:
        rows = _parse_table_block(table_html)
        if rows:
            results.append(rows)
    return results


def _parse_table_block(table_html: str) -> list[dict[str, str]]:
    """Parse a single <table> block into rows."""
    header_match = re.findall(r"<th[^>]*>(.*?)</th>", table_html, re.DOTALL | re.IGNORECASE)
    headers = [_strip_tags(h).strip() for h in header_match]

    tr_blocks = re.findall(r"<tr[^>]*>(.*?)</tr>", table_html, re.DOTALL | re.IGNORECASE)

    rows: list[dict[str, str]] = []
    for tr in tr_blocks:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.DOTALL | re.IGNORECASE)
        if not cells:
            continue
        cell_values = [_strip_tags(c).strip() for c in cells]
        if headers and len(cell_values) == len(headers):
            rows.append(dict(zip(headers, cell_values)))
        else:
            rows.append({f"col_{i}": v for i, v in enumerate(cell_values)})
    return rows


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text)


def execute_parse_html_table(
    raw_bytes: bytes,
    selector: str | None = None,
    row_key: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Parse HTML and extract table data."""
    html = raw_bytes.decode("utf-8", errors="replace")
    tables = _extract_tables_simple(html, selector)

    if not tables:
        return []

    # Flatten: return first table's rows (most common use case)
    rows = tables[0]
    return rows
