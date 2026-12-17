"""Editable draft management and local report exporters (.md, .docx, .xlsx)."""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Literal

import openpyxl
from docx import Document
from openpyxl.styles import Font, PatternFill

from toolmcp.shared.models import (
    ComparisonResult,
    DraftDocument,
    DraftSection,
    PublishRecord,
    SourceRecord,
    utc_now_iso,
)
from toolmcp.shared.run_store import RunStore
from toolmcp.shared.security import validate_safe_id, validate_write_path

STATUS_FILLS = {
    "match": PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid"),
    "mismatch": PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid"),
    "missing_in_some": PatternFill(
        start_color="FFF2CC", end_color="FFF2CC", fill_type="solid"
    ),
    "missing_and_mismatch": PatternFill(
        start_color="F8CBAD", end_color="F8CBAD", fill_type="solid"
    ),
}
HEADER_FILL = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")


def build_initial_draft(
    run_id: str,
    sources: list[SourceRecord],
    comparisons: list[ComparisonResult],
    *,
    title: str | None = None,
    executive_note: str | None = None,
    version: int = 1,
) -> DraftDocument:
    """Create a structured, source-cited editable DraftDocument from run artifacts."""
    sections: list[DraftSection] = []
    all_source_ids = [s.source_id for s in sources]

    # 1. Executive Summary
    summary_lines = []
    if executive_note and executive_note.strip():
        summary_lines.append(executive_note.strip())
    summary_lines.append(
        f"Este borrador consolida **{len(sources)} fuente(s)** y **{len(comparisons)} comparación(es)** dentro de `{run_id}`."
    )
    for cmp_res in comparisons:
        for note in cmp_res.summary_notes[:3]:
            summary_lines.append(f"- {note}")

    sections.append(
        DraftSection(
            section_id="exec_summary",
            heading="Resumen Ejecutivo",
            body="\n".join(summary_lines),
            sources=all_source_ids,
        )
    )

    # 2. Sources catalog
    src_lines = []
    for src in sources:
        table_info = ", ".join(f"{t.name} ({t.row_count} filas)" for t in src.tables) or "sin tablas"
        src_lines.append(
            f"- **`{src.source_id}`** ({src.source_type}): *{src.title}* — `{src.origin}` | Tablas: {table_info} | Secciones texto: {len(src.sections)}"
        )
    sections.append(
        DraftSection(
            section_id="sources_overview",
            heading="Fuentes Analizadas",
            body="\n".join(src_lines) if src_lines else "No se ingresaron fuentes aún.",
            sources=all_source_ids,
        )
    )

    # 3. Comparison findings
    for idx, cmp_res in enumerate(comparisons, start=1):
        lines = [f"- **{note}**" for note in cmp_res.summary_notes]
        if cmp_res.mismatches:
            lines.append("")
            lines.append("### Principales discrepancias detectadas")
            for mm in cmp_res.mismatches[:25]:
                vals = ", ".join(f"`{k}`={v!r}" for k, v in mm.values_by_source.items())
                lines.append(f"- Clave **{mm.key_value}** · columna `{mm.column}`: {vals}")
            if len(cmp_res.mismatches) > 25:
                lines.append(f"- ... y {len(cmp_res.mismatches) - 25} discrepancia(s) adicional(es).")
        sections.append(
            DraftSection(
                section_id=f"comparison_{idx}",
                heading=f"Resultados de Comparación ({cmp_res.comparison_id})",
                body="\n".join(lines),
                sources=cmp_res.source_ids,
            )
        )

    # 4. Textual highlights
    highlight_lines: list[str] = []
    for src in sources:
        if not src.sections:
            continue
        snippet = " ".join(s.content for s in src.sections[:3]).strip()
        if len(snippet) > 350:
            snippet = snippet[:347] + "..."
        highlight_lines.append(f"### {src.title} (`{src.source_id}`)\n{snippet}")
    if highlight_lines:
        sections.append(
            DraftSection(
                section_id="textual_highlights",
                heading="Extractos Clave de Documentos y Web",
                body="\n\n".join(highlight_lines),
                sources=[s.source_id for s in sources if s.sections],
            )
        )

    # 5. Conclusions / editable section
    sections.append(
        DraftSection(
            section_id="conclusions",
            heading="Conclusiones y Próximos Pasos",
            body="- Revisar las discrepancias señaladas arriba y confirmar la fuente autoritativa.\n- Editar esta sección antes de publicar la versión final.",
            sources=all_source_ids,
        )
    )

    return DraftDocument(
        draft_id=f"draft_{uuid.uuid4().hex[:8]}",
        version=version,
        title=title.strip() if title and title.strip() else f"Reporte Consolidado — {run_id}",
        sections=sections,
        comparison_ids=[c.comparison_id for c in comparisons],
    )


def apply_draft_edit(
    current: DraftDocument,
    *,
    action: Literal["replace", "append", "prepend", "add", "delete", "rename_title"],
    section_id: str | None = None,
    heading: str | None = None,
    body: str | None = None,
    sources: list[str] | None = None,
    after_section_id: str | None = None,
    new_title: str | None = None,
) -> DraftDocument:
    """Apply a section-level edit and return a new incremented DraftDocument version."""
    updated_sections = [s.model_copy(deep=True) for s in current.sections]
    title = current.title

    if action == "rename_title":
        if not new_title or not new_title.strip():
            raise ValueError("new_title is required when action='rename_title'.")
        title = new_title.strip()
    elif action == "add":
        sid = validate_safe_id(section_id or f"sec_{uuid.uuid4().hex[:6]}", "section_id")
        if any(s.section_id == sid for s in updated_sections):
            raise ValueError(f"Section {sid!r} already exists.")
        if not heading or body is None:
            raise ValueError("heading and body are required when action='add'.")
        new_sec = DraftSection(
            section_id=sid,
            heading=heading.strip(),
            body=body.strip(),
            sources=sources or [],
        )
        if after_section_id:
            idx = next(
                (i for i, s in enumerate(updated_sections) if s.section_id == after_section_id),
                None,
            )
            if idx is None:
                raise ValueError(f"after_section_id {after_section_id!r} not found.")
            updated_sections.insert(idx + 1, new_sec)
        else:
            updated_sections.append(new_sec)
    else:
        if not section_id:
            raise ValueError(f"section_id is required for action={action!r}.")
        idx = next(
            (i for i, s in enumerate(updated_sections) if s.section_id == section_id),
            None,
        )
        if idx is None:
            available = ", ".join(s.section_id for s in updated_sections)
            raise ValueError(f"Section {section_id!r} not found. Available: [{available}].")
        target = updated_sections[idx]
        if action == "delete":
            updated_sections.pop(idx)
        elif action == "replace":
            if heading is not None:
                target.heading = heading.strip()
            if body is not None:
                target.body = body.strip()
            if sources is not None:
                target.sources = sources
        elif action == "append":
            if body is None:
                raise ValueError("body is required when action='append'.")
            target.body = f"{target.body.rstrip()}\n\n{body.strip()}".strip()
        elif action == "prepend":
            if body is None:
                raise ValueError("body is required when action='prepend'.")
            target.body = f"{body.strip()}\n\n{target.body.lstrip()}".strip()
        else:
            raise ValueError(f"Unsupported edit action {action!r}.")

    return DraftDocument(
        draft_id=current.draft_id,
        version=current.version + 1,
        title=title,
        created_at=current.created_at,
        updated_at=utc_now_iso(),
        sections=updated_sections,
        comparison_ids=list(current.comparison_ids),
    )


_H2_PATTERN = re.compile(r"^##\s+(.+?)(?:\s*<!--\s*id:([a-zA-Z0-9_-]+)\s*-->)?\s*$")
_DRAFT_META_PATTERN = re.compile(r"^_Draft v\d+\s+—\s+updated\s+.*_$")
_SOURCES_LINE_PATTERN = re.compile(r"^_Sources:\s*(.+?)_\s*$")


def _slugify_section_id(heading: str, used: set[str], fallback_idx: int) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", heading.lower()).strip("_")[:48]
    base = slug or f"sec_{fallback_idx}"
    candidate = base
    counter = 2
    while candidate in used:
        candidate = f"{base[:42]}_{counter}"
        counter += 1
    used.add(candidate)
    return candidate


def parse_markdown_to_draft(
    markdown_text: str,
    run_id: str,
    *,
    version: int,
    base_draft: DraftDocument | None = None,
) -> DraftDocument:
    """Parse a manually edited Markdown draft back into a versioned DraftDocument."""
    lines = markdown_text.splitlines()
    title = base_draft.title if base_draft else f"Reporte Consolidado — {run_id}"
    sections: list[DraftSection] = []
    used_ids: set[str] = set()

    current_heading: str | None = None
    current_id: str | None = None
    current_lines: list[str] = []
    saw_title = False

    def flush_section() -> None:
        if current_heading is None:
            return
        body_lines = list(current_lines)
        sources: list[str] = []
        # Strip optional _Sources: ..._ header line inside section
        while body_lines and not body_lines[0].strip():
            body_lines.pop(0)
        if body_lines:
            src_match = _SOURCES_LINE_PATTERN.match(body_lines[0].strip())
            if src_match:
                sources = [s.strip() for s in src_match.group(1).split(",") if s.strip()]
                body_lines.pop(0)
        body_text = "\n".join(body_lines).strip()
        sid = (
            current_id
            if current_id and current_id not in used_ids
            else _slugify_section_id(current_heading, used_ids, len(sections) + 1)
        )
        used_ids.add(sid)
        sections.append(
            DraftSection(
                section_id=sid,
                heading=current_heading.strip(),
                body=body_text,
                sources=sources,
            )
        )

    for line in lines:
        stripped = line.strip()
        if not saw_title and current_heading is None and stripped.startswith("# "):
            title = stripped[2:].strip() or title
            saw_title = True
            continue
        if current_heading is None and _DRAFT_META_PATTERN.match(stripped):
            continue
        h2_match = _H2_PATTERN.match(line)
        if h2_match:
            flush_section()
            current_heading = h2_match.group(1).strip()
            current_id = h2_match.group(2)
            current_lines = []
        elif current_heading is not None:
            current_lines.append(line)
        elif stripped:
            # Content placed before the first ## heading becomes an intro section
            current_heading = "Introducción"
            current_id = "intro"
            current_lines = [line]

    flush_section()

    if not sections:
        raise ValueError("No sections found in Markdown draft (expected at least one '## Heading').")

    return DraftDocument(
        draft_id=base_draft.draft_id if base_draft else f"draft_{uuid.uuid4().hex[:8]}",
        version=version,
        title=title,
        created_at=base_draft.created_at if base_draft else utc_now_iso(),
        updated_at=utc_now_iso(),
        sections=sections,
        comparison_ids=list(base_draft.comparison_ids) if base_draft else [],
    )


def _export_markdown(
    output_path: Path,
    draft: DraftDocument,
    comparisons: list[ComparisonResult],
) -> None:
    lines = [
        f"# {draft.title}",
        "",
        f"_Versión publicada: v{draft.version} | Generado: {utc_now_iso()}_",
        "",
    ]
    for sec in draft.sections:
        lines.append(f"## {sec.heading}")
        if sec.sources:
            lines.append(f"> Fuentes: {', '.join(sec.sources)}")
            lines.append("")
        lines.append(sec.body.strip())
        lines.append("")

    for cmp_res in comparisons:
        if not cmp_res.merged_rows:
            continue
        lines.append(f"## Matriz Comparativa ({cmp_res.comparison_id})")
        lines.append("")
        headers = cmp_res.merged_headers
        lines.append("| " + " | ".join(headers) + " |")
        lines.append("| " + " | ".join("---" for _ in headers) + " |")
        for row in cmp_res.merged_rows[:100]:
            cells = [str(row.get(h, "")).replace("|", "\\|").replace("\n", " ") for h in headers]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")

    output_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _export_docx(
    output_path: Path,
    draft: DraftDocument,
    comparisons: list[ComparisonResult],
) -> None:
    doc = Document()
    doc.add_heading(draft.title, level=0)
    meta = doc.add_paragraph(f"Versión v{draft.version} · Generado: {utc_now_iso()}")
    if meta.runs:
        meta.runs[0].italic = True

    for sec in draft.sections:
        doc.add_heading(sec.heading, level=1)
        if sec.sources:
            src_para = doc.add_paragraph(f"Fuentes: {', '.join(sec.sources)}")
            if src_para.runs:
                src_para.runs[0].italic = True
        for block in sec.body.splitlines():
            stripped = block.strip()
            if not stripped:
                continue
            if stripped.startswith("### "):
                doc.add_heading(stripped[4:].strip(), level=2)
            elif stripped.startswith("- "):
                doc.add_paragraph(stripped[2:].strip(), style="List Bullet")
            else:
                doc.add_paragraph(stripped)

    for cmp_res in comparisons:
        if not cmp_res.merged_rows:
            continue
        doc.add_heading(f"Matriz Comparativa ({cmp_res.comparison_id})", level=1)
        headers = cmp_res.merged_headers
        rows_slice = cmp_res.merged_rows[:150]
        table = doc.add_table(rows=1 + len(rows_slice), cols=len(headers))
        table.style = "Table Grid"
        for c_idx, h in enumerate(headers):
            cell = table.rows[0].cells[c_idx]
            cell.text = h
            for para in cell.paragraphs:
                for run in para.runs:
                    run.bold = True
        for r_idx, row_data in enumerate(rows_slice, start=1):
            for c_idx, h in enumerate(headers):
                table.rows[r_idx].cells[c_idx].text = str(row_data.get(h, ""))

    doc.save(str(output_path))


def _auto_fit_worksheet(ws: openpyxl.worksheet.worksheet.Worksheet) -> None:
    for column_cells in ws.columns:
        max_len = 0
        col_letter = openpyxl.utils.get_column_letter(column_cells[0].column)
        for cell in column_cells:
            val_str = str(cell.value or "")
            longest_line = max((len(line) for line in val_str.splitlines()), default=0)
            if longest_line > max_len:
                max_len = longest_line
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 55)


def _export_xlsx(
    output_path: Path,
    draft: DraftDocument,
    sources: list[SourceRecord],
    comparisons: list[ComparisonResult],
) -> None:
    wb = openpyxl.Workbook()
    bold_font = Font(bold=True)

    # Sheet 1: Draft sections
    ws_draft = wb.active
    ws_draft.title = "Borrador"
    ws_draft.append(["Título", draft.title, "Versión", f"v{draft.version}"])
    ws_draft.append([])
    ws_draft.append(["Section ID", "Sección", "Fuentes", "Contenido"])
    for cell in ws_draft[3]:
        cell.font = bold_font
        cell.fill = HEADER_FILL
    for sec in draft.sections:
        ws_draft.append([sec.section_id, sec.heading, ", ".join(sec.sources), sec.body])
    _auto_fit_worksheet(ws_draft)

    # Sheet 2: Sources catalog
    ws_src = wb.create_sheet("Fuentes")
    ws_src.append(["source_id", "tipo", "título", "origen", "tablas", "secciones", "fecha"])
    for cell in ws_src[1]:
        cell.font = bold_font
        cell.fill = HEADER_FILL
    for src in sources:
        ws_src.append(
            [
                src.source_id,
                src.source_type,
                src.title,
                src.origin,
                len(src.tables),
                len(src.sections),
                src.fetched_at,
            ]
        )
    _auto_fit_worksheet(ws_src)

    # Sheet(s) 3+: Comparisons & mismatches
    for idx, cmp_res in enumerate(comparisons, start=1):
        if cmp_res.merged_rows:
            ws_cmp = wb.create_sheet(f"Comparacion_{idx}"[:31])
            ws_cmp.append(cmp_res.merged_headers)
            for cell in ws_cmp[1]:
                cell.font = bold_font
                cell.fill = HEADER_FILL
            status_col_idx = (
                cmp_res.merged_headers.index("_status") + 1
                if "_status" in cmp_res.merged_headers
                else None
            )
            for row_idx, row_data in enumerate(cmp_res.merged_rows, start=2):
                ws_cmp.append([row_data.get(h, "") for h in cmp_res.merged_headers])
                if status_col_idx:
                    status_val = str(row_data.get("_status", ""))
                    if status_val in STATUS_FILLS:
                        ws_cmp.cell(row=row_idx, column=status_col_idx).fill = STATUS_FILLS[
                            status_val
                        ]
            _auto_fit_worksheet(ws_cmp)

        if cmp_res.mismatches:
            ws_diff = wb.create_sheet(f"Discrepancias_{idx}"[:31])
            src_cols = cmp_res.source_ids
            ws_diff.append(["Clave", "Columna"] + src_cols)
            for cell in ws_diff[1]:
                cell.font = bold_font
                cell.fill = HEADER_FILL
            for mm in cmp_res.mismatches:
                ws_diff.append(
                    [mm.key_value, mm.column]
                    + [mm.values_by_source.get(sid, "") for sid in src_cols]
                )
            _auto_fit_worksheet(ws_diff)

    wb.save(str(output_path))


def publish_run_report(
    store: RunStore,
    run_id: str,
    *,
    fmt: Literal["md", "docx", "xlsx"] = "docx",
    output_path: str | None = None,
    filename: str | None = None,
    draft_version: int | None = None,
    include_comparisons: bool = True,
) -> PublishRecord:
    """Export the drafted report (and comparison matrices) to a local file."""
    if fmt not in {"md", "docx", "xlsx"}:
        raise ValueError(f"Unsupported publish format {fmt!r}. Choose 'md', 'docx', or 'xlsx'.")

    manifest = store.load_manifest(run_id)
    draft = store.load_draft(run_id, version=draft_version)
    sources = store.list_sources(run_id)
    comparisons = (
        [store.load_comparison(run_id, cid) for cid in manifest.comparisons]
        if include_comparisons
        else []
    )

    if output_path:
        target = validate_write_path(output_path, store.get_allowed_write_roots())
        if target.suffix.lower() != f".{fmt}":
            target = target.with_suffix(f".{fmt}")
    else:
        default_dir = store.default_publish_dir(run_id)
        stem = filename.strip() if filename and filename.strip() else f"report_v{draft.version}"
        stem = Path(stem).stem
        target = validate_write_path(
            str(default_dir / f"{stem}.{fmt}"),
            store.get_allowed_write_roots(),
        )

    target.parent.mkdir(parents=True, exist_ok=True)

    if fmt == "md":
        _export_markdown(target, draft, comparisons)
    elif fmt == "docx":
        _export_docx(target, draft, comparisons)
    elif fmt == "xlsx":
        _export_xlsx(target, draft, sources, comparisons)

    record = PublishRecord(
        publish_id=f"pub_{uuid.uuid4().hex[:8]}",
        format=fmt,
        output_path=str(target),
        draft_version=draft.version,
    )
    store.record_publication(run_id, record)
    return record
