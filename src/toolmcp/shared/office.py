"""Extractors for CSV and Microsoft Office documents (.xlsx, .xlsm, .docx, .pptx)."""

from __future__ import annotations

import csv
import hashlib
import io
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Literal

import openpyxl
from docx import Document
from pptx import Presentation

from toolmcp.shared.models import SectionData, SourceRecord, TableData
from toolmcp.shared.security import validate_read_path
from toolmcp.shared.web import normalize_headers

LEGACY_OFFICE_EXTENSIONS = {".xls", ".doc", ".ppt"}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _decode_text_bytes(raw: bytes) -> tuple[str, str]:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _clean_cell(val: Any) -> Any:
    if val is None:
        return ""
    if isinstance(val, datetime):
        if val.hour == 0 and val.minute == 0 and val.second == 0 and val.microsecond == 0:
            return val.date().isoformat()
        return val.isoformat(timespec="seconds")
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, (int, float, bool)):
        return val
    return str(val).strip()


def _rows_to_table(name: str, matrix: list[list[Any]]) -> TableData | None:
    non_empty_rows = [
        [_clean_cell(c) for c in row]
        for row in matrix
        if any(_clean_cell(c) != "" for c in row)
    ]
    if not non_empty_rows:
        return None

    raw_header = [str(v) for v in non_empty_rows[0]]
    data_rows = non_empty_rows[1:]
    max_cols = max([len(raw_header)] + [len(r) for r in data_rows])
    padded_header = raw_header + [
        f"col_{i}" for i in range(len(raw_header) + 1, max_cols + 1)
    ]
    headers = normalize_headers(padded_header)

    dict_rows: list[dict[str, Any]] = []
    for row in data_rows:
        padded = row + [""] * (max_cols - len(row))
        dict_rows.append(dict(zip(headers, padded[:max_cols], strict=True)))

    return TableData(
        name=name,
        headers=headers,
        rows=dict_rows,
        row_count=len(dict_rows),
    )


def _read_csv_file(path: Path) -> tuple[list[TableData], list[SectionData], dict[str, Any]]:
    raw_bytes = path.read_bytes()
    text, encoding = _decode_text_bytes(raw_bytes)
    if not text.strip():
        return [], [], {"encoding": encoding, "delimiter": ","}

    sample = text[:8192]
    default_delim = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ";" if sample.count(";") > sample.count(",") else default_delim

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    matrix = list(reader)
    table = _rows_to_table(path.stem, matrix)
    tables = [table] if table is not None else []
    return tables, [], {"encoding": encoding, "delimiter": delimiter}


def _read_excel_file(path: Path) -> tuple[list[TableData], list[SectionData], dict[str, Any]]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    tables: list[TableData] = []
    sheet_names = list(wb.sheetnames)
    try:
        for sheet_name in sheet_names:
            ws = wb[sheet_name]
            matrix = [list(row) for row in ws.iter_rows(values_only=True)]
            table = _rows_to_table(sheet_name, matrix)
            if table is not None:
                tables.append(table)
    finally:
        wb.close()
    return tables, [], {"sheet_names": sheet_names}


def _read_docx_file(path: Path) -> tuple[list[TableData], list[SectionData], dict[str, Any]]:
    doc = Document(str(path))
    sections: list[SectionData] = []
    current_title = path.stem
    current_level = 1
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(line for line in buffer if line).strip()
        if text:
            sections.append(
                SectionData(title=current_title, content=text, level=current_level)
            )
        buffer.clear()

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style_name = (para.style.name if para.style else "") or ""
        if style_name.lower().startswith("heading"):
            flush()
            current_title = text
            suffix = "".join(ch for ch in style_name if ch.isdigit())
            current_level = int(suffix) if suffix else 1
        else:
            buffer.append(text)
    flush()

    tables: list[TableData] = []
    for idx, tbl in enumerate(doc.tables, start=1):
        matrix = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
        parsed = _rows_to_table(f"docx_table_{idx}", matrix)
        if parsed is not None:
            tables.append(parsed)

    return tables, sections, {"paragraph_count": len(doc.paragraphs), "table_count": len(tables)}


def _read_pptx_file(path: Path) -> tuple[list[TableData], list[SectionData], dict[str, Any]]:
    prs = Presentation(str(path))
    sections: list[SectionData] = []
    tables: list[TableData] = []

    for slide_idx, slide in enumerate(prs.slides, start=1):
        slide_title = (
            slide.shapes.title.text.strip()
            if slide.shapes.title and slide.shapes.title.text
            else f"Slide {slide_idx}"
        )
        lines: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    txt = para.text.strip()
                    if txt and txt != slide_title:
                        lines.append(txt)
            if shape.has_table:
                matrix = [
                    [cell.text.strip() for cell in row.cells]
                    for row in shape.table.rows
                ]
                parsed = _rows_to_table(f"slide_{slide_idx}_table_{len(tables) + 1}", matrix)
                if parsed is not None:
                    tables.append(parsed)

        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"[Notes] {notes}")

        content = "\n".join(lines).strip()
        if content:
            sections.append(
                SectionData(title=f"Slide {slide_idx}: {slide_title}", content=content, level=1)
            )

    return tables, sections, {"slide_count": len(prs.slides), "table_count": len(tables)}


ReaderFn = Callable[[Path], tuple[list[TableData], list[SectionData], dict[str, Any]]]

OFFICE_READERS: dict[
    str, tuple[Literal["xlsx", "csv", "docx", "pptx"], ReaderFn]
] = {
    ".csv": ("csv", _read_csv_file),
    ".tsv": ("csv", _read_csv_file),
    ".xlsx": ("xlsx", _read_excel_file),
    ".xlsm": ("xlsx", _read_excel_file),
    ".docx": ("docx", _read_docx_file),
    ".pptx": ("pptx", _read_pptx_file),
}


def ingest_office_file(
    path_str: str,
    allowed_roots: Iterable[Path],
    *,
    source_id: str | None = None,
) -> SourceRecord:
    """Validate and extract tables and textual sections from a local Office/CSV file."""
    path = validate_read_path(path_str, allowed_roots)
    ext = path.suffix.lower()

    if ext in LEGACY_OFFICE_EXTENSIONS:
        raise ValueError(
            f"Legacy binary format {ext!r} is not supported directly. "
            "Please convert it to .xlsx, .docx, or .pptx."
        )
    if ext not in OFFICE_READERS:
        supported = ", ".join(sorted(OFFICE_READERS.keys()))
        raise ValueError(
            f"Unsupported file extension {ext!r} for {path.name}. Supported: {supported}."
        )

    source_type, reader_fn = OFFICE_READERS[ext]
    tables, sections, metadata = reader_fn(path)
    metadata["file_size_bytes"] = path.stat().st_size
    metadata["extension"] = ext

    return SourceRecord(
        source_id=source_id or f"{source_type}_{uuid.uuid4().hex[:8]}",
        source_type=source_type,
        origin=str(path),
        title=path.name,
        content_hash=_sha256_file(path),
        tables=tables,
        sections=sections,
        metadata=metadata,
    )
