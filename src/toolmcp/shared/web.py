"""Resilient static web scraper with HTML table extraction, redirect SSRF checks, and caching."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup, Tag

from toolmcp.shared.models import SectionData, SourceRecord, TableData, utc_now_iso
from toolmcp.shared.run_store import RunStore
from toolmcp.shared.security import SecurityError, validate_public_url

MAX_REDIRECTS = 5
DEFAULT_MAX_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MB


def normalize_headers(raw_headers: list[str]) -> list[str]:
    """Produce non-empty, unique column names while preserving order."""
    seen: dict[str, int] = {}
    result: list[str] = []
    for idx, raw in enumerate(raw_headers, start=1):
        base = re.sub(r"\s+", " ", raw).strip() or f"col_{idx}"
        count = seen.get(base, 0) + 1
        seen[base] = count
        result.append(base if count == 1 else f"{base}_{count}")
    return result


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _extract_html_tables(soup: BeautifulSoup) -> list[TableData]:
    tables: list[TableData] = []
    for idx, table_tag in enumerate(soup.find_all("table"), start=1):
        if not isinstance(table_tag, Tag):
            continue
        rows_raw: list[tuple[list[str], bool]] = []
        for tr in table_tag.find_all("tr"):
            cells = tr.find_all(["th", "td"])
            values = [_clean_text(c.get_text(" ", strip=True)) for c in cells]
            if any(values):
                is_header = all(c.name == "th" for c in cells) and len(cells) > 0
                rows_raw.append((values, is_header))

        if not rows_raw:
            continue

        # Prefer explicit <th> header row, or use first row when table has >= 2 rows
        if rows_raw[0][1] or len(rows_raw) > 1:
            raw_headers = rows_raw[0][0]
            data_rows = [r[0] for r in rows_raw[1:]]
        else:
            raw_headers = [f"col_{i}" for i in range(1, len(rows_raw[0][0]) + 1)]
            data_rows = [rows_raw[0][0]]

        max_cols = max([len(raw_headers)] + [len(r) for r in data_rows])
        padded_headers = raw_headers + [f"col_{i}" for i in range(len(raw_headers) + 1, max_cols + 1)]
        headers = normalize_headers(padded_headers)

        dict_rows: list[dict[str, Any]] = []
        for row in data_rows:
            padded = row + [""] * (max_cols - len(row))
            dict_rows.append(dict(zip(headers, padded[:max_cols], strict=True)))

        caption_tag = table_tag.find("caption")
        table_name = _clean_text(caption_tag.get_text(" ", strip=True)) if caption_tag else ""
        if not table_name:
            table_name = f"web_table_{idx}"

        tables.append(
            TableData(
                name=table_name,
                headers=headers,
                rows=dict_rows,
                row_count=len(dict_rows),
            )
        )
    return tables


def _extract_html_sections(soup: BeautifulSoup) -> list[SectionData]:
    for noise in soup(["script", "style", "noscript", "svg", "iframe"]):
        noise.decompose()

    root = soup.find("main") or soup.find("article") or soup.body or soup
    sections: list[SectionData] = []
    current_title = "Overview"
    current_level = 1
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(line for line in buffer if line).strip()
        if text:
            sections.append(
                SectionData(title=current_title, content=text, level=current_level)
            )
        buffer.clear()

    for elem in root.find_all(["h1", "h2", "h3", "h4", "p", "li", "blockquote", "pre"]):
        tag_name = elem.name or ""
        text = _clean_text(elem.get_text(" ", strip=True))
        if not text:
            continue
        if tag_name in {"h1", "h2", "h3", "h4"}:
            flush()
            current_title = text
            current_level = int(tag_name[1])
        else:
            if tag_name == "li":
                buffer.append(f"- {text}")
            else:
                buffer.append(text)

    flush()
    return sections


def _fetch_with_safe_redirects(
    url: str,
    *,
    timeout: float,
    allow_private_network: bool,
    transport: httpx.BaseTransport | None,
) -> httpx.Response:
    current_url = validate_public_url(url, allow_private_network=allow_private_network)
    client_kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": False,
        "headers": {
            "User-Agent": "ToolMCP-ResearchReporter/0.1",
            "Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9",
        },
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    with httpx.Client(**client_kwargs) as client:
        for _ in range(MAX_REDIRECTS + 1):
            with client.stream("GET", current_url) as response:
                if response.is_redirect and "location" in response.headers:
                    next_url = urljoin(current_url, response.headers["location"])
                    current_url = validate_public_url(
                        next_url, allow_private_network=allow_private_network
                    )
                    continue

                response.raise_for_status()
                content_length = response.headers.get("content-length")
                if content_length:
                    try:
                        declared_bytes = int(content_length)
                    except ValueError:
                        declared_bytes = None
                    if (
                        declared_bytes is not None
                        and declared_bytes > DEFAULT_MAX_RESPONSE_BYTES
                    ):
                        raise SecurityError(
                            f"Response from {current_url} declares {declared_bytes} bytes, which exceeds {DEFAULT_MAX_RESPONSE_BYTES} bytes."
                        )

                buffer = bytearray()
                for chunk in response.iter_bytes():
                    if len(buffer) + len(chunk) > DEFAULT_MAX_RESPONSE_BYTES:
                        raise SecurityError(
                            f"Response from {current_url} exceeds {DEFAULT_MAX_RESPONSE_BYTES} bytes."
                        )
                    buffer.extend(chunk)

                return httpx.Response(
                    status_code=response.status_code,
                    headers=response.headers,
                    content=bytes(buffer),
                    request=response.request,
                )

    raise SecurityError(f"Exceeded maximum redirects ({MAX_REDIRECTS}) for URL {url!r}.")


def _parse_json_payload(body_text: str, final_url: str) -> tuple[str, list[TableData], list[SectionData]]:
    data = json.loads(body_text)
    tables: list[TableData] = []
    sections: list[SectionData] = []
    if isinstance(data, list) and data and all(isinstance(item, dict) for item in data):
        raw_headers: list[str] = []
        for item in data:
            for k in item.keys():
                key_str = str(k)
                if key_str not in raw_headers:
                    raw_headers.append(key_str)
        rows = [{h: item.get(h, "") for h in raw_headers} for item in data]
        tables.append(
            TableData(
                name="json_records",
                headers=raw_headers,
                rows=rows,
                row_count=len(rows),
            )
        )
    else:
        sections.append(
            SectionData(
                title="JSON Payload",
                content=json.dumps(data, ensure_ascii=False, indent=2)[:12000],
                level=1,
            )
        )
    return f"JSON: {final_url}", tables, sections


def scrape_web_url(
    url: str,
    store: RunStore | None = None,
    *,
    source_id: str | None = None,
    mode: str = "auto",
    use_cache: bool = True,
    cache_ttl_seconds: int = 3600,
    timeout: float = 20.0,
    allow_private_network: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> tuple[SourceRecord, bool]:
    """Fetch and parse a web page (HTML text, HTML tables, JSON, or plain text).

    Returns (SourceRecord, from_cache).
    """
    if mode not in {"auto", "tables", "text"}:
        raise ValueError(f"Invalid scrape mode {mode!r}: expected 'auto', 'tables', or 'text'.")

    safe_url = validate_public_url(url, allow_private_network=allow_private_network)

    if store is not None and use_cache:
        cached = store.get_cached_web(safe_url, max_age_seconds=cache_ttl_seconds)
        if cached is not None:
            record = SourceRecord(
                source_id=source_id or f"web_{uuid.uuid4().hex[:8]}",
                source_type="web",
                origin=cached.get("origin", safe_url),
                title=cached.get("title", safe_url),
                fetched_at=cached.get("fetched_at", utc_now_iso()),
                content_hash=cached["content_hash"],
                tables=[TableData.model_validate(t) for t in cached.get("tables", [])],
                sections=[SectionData.model_validate(s) for s in cached.get("sections", [])],
                metadata=cached.get("metadata", {}),
            )
            return record, True

    response = _fetch_with_safe_redirects(
        safe_url,
        timeout=timeout,
        allow_private_network=allow_private_network,
        transport=transport,
    )
    final_url = str(response.url)
    content_type = response.headers.get("content-type", "").lower()
    raw_text = response.text
    digest = hashlib.sha256(response.content).hexdigest()[:16]

    tables: list[TableData] = []
    sections: list[SectionData] = []
    title = final_url

    if "application/json" in content_type:
        title, tables, sections = _parse_json_payload(raw_text, final_url)
    elif "text/plain" in content_type:
        sections = [SectionData(title="Plain Text", content=raw_text.strip(), level=1)]
    else:
        soup = BeautifulSoup(raw_text, "html.parser")
        title_tag = soup.find("title")
        if title_tag and title_tag.get_text(strip=True):
            title = _clean_text(title_tag.get_text(" ", strip=True))
        if mode in {"auto", "tables"}:
            tables = _extract_html_tables(soup)
        if mode in {"auto", "text"}:
            sections = _extract_html_sections(soup)

    record = SourceRecord(
        source_id=source_id or f"web_{uuid.uuid4().hex[:8]}",
        source_type="web",
        origin=final_url,
        title=title,
        content_hash=digest,
        tables=tables,
        sections=sections,
        metadata={
            "status_code": response.status_code,
            "content_type": content_type,
            "requested_url": safe_url,
            "mode": mode,
        },
    )

    if store is not None:
        store.set_cached_web(
            safe_url,
            {
                "origin": record.origin,
                "title": record.title,
                "fetched_at": record.fetched_at,
                "content_hash": record.content_hash,
                "tables": [t.model_dump() for t in record.tables],
                "sections": [s.model_dump() for s in record.sections],
                "metadata": record.metadata,
            },
        )

    return record, False
