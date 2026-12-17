"""Tests for cross-source comparison, draft editing, and local publishing."""

from __future__ import annotations

from pathlib import Path

import openpyxl
from docx import Document

from toolmcp.shared.compare import compare_sources
from toolmcp.shared.export import (
    apply_draft_edit,
    build_initial_draft,
    parse_markdown_to_draft,
    publish_run_report,
)
from toolmcp.shared.models import SectionData, SourceRecord, TableData
from toolmcp.shared.run_store import RunStore


def _make_sample_sources() -> list[SourceRecord]:
    web_src = SourceRecord(
        source_id="web_1",
        source_type="web",
        origin="https://example.com/catalog",
        title="Web Catalog",
        content_hash="h1",
        tables=[
            TableData(
                name="Productos",
                headers=["SKU", "Producto", "Precio"],
                rows=[
                    {"SKU": "A1", "Producto": "Teclado", "Precio": "50"},
                    {"SKU": "B2", "Producto": "Mouse", "Precio": "30"},
                    {"SKU": "W9", "Producto": "Webcam", "Precio": "80"},
                ],
                row_count=3,
            )
        ],
        sections=[SectionData(title="Intro", content="Precios publicados en tienda web.", level=1)],
    )
    excel_src = SourceRecord(
        source_id="xlsx_1",
        source_type="xlsx",
        origin="C:/data/erp.xlsx",
        title="erp.xlsx",
        content_hash="h2",
        tables=[
            TableData(
                name="ERP",
                headers=["sku ", "Producto", "Precio"],
                rows=[
                    {"sku ": "A1", "Producto": "Teclado", "Precio": 50.0},
                    {"sku ": "B2", "Producto": "Mouse", "Precio": 25.0},
                    {"sku ": "E7", "Producto": "Monitor", "Precio": 250.0},
                ],
                row_count=3,
            )
        ],
    )
    return [web_src, excel_src]


def test_compare_draft_edit_and_publish(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    manifest = store.create_run(name="Auditoria Precios", run_id="run_test1")
    sources = _make_sample_sources()
    for s in sources:
        store.save_source(manifest.run_id, s)

    cmp_res = compare_sources(sources)
    store.save_comparison(manifest.run_id, cmp_res)

    assert cmp_res.key_columns == ["SKU"]
    assert cmp_res.matched_keys_count == 2  # A1 and B2
    assert cmp_res.only_in_source["web_1"] == ["W9"]
    assert cmp_res.only_in_source["xlsx_1"] == ["E7"]
    # A1 (50 vs 50.0) should match numerically; B2 (30 vs 25.0) is a mismatch
    assert len(cmp_res.mismatches) == 1
    assert cmp_res.mismatches[0].key_value == "B2"
    assert cmp_res.mismatches[0].column == "Precio"

    # Build v1 draft
    draft_v1 = build_initial_draft(manifest.run_id, sources, [cmp_res])
    _, md_v1 = store.save_draft(manifest.run_id, draft_v1)
    assert md_v1.exists()
    assert "B2" in md_v1.read_text(encoding="utf-8")

    # Apply targeted edits -> v2, v3, v4
    draft_v2 = apply_draft_edit(
        draft_v1,
        action="replace",
        section_id="conclusions",
        body="Se confirma usar el precio del ERP ($25) para B2.",
    )
    draft_v3 = apply_draft_edit(
        draft_v2,
        action="add",
        section_id="approvals",
        heading="Aprobación",
        body="Aprobado por Gerencia.",
        after_section_id="conclusions",
    )
    draft_v4 = apply_draft_edit(
        draft_v3,
        action="rename_title",
        new_title="Auditoría Final Web vs ERP",
    )
    store.save_draft(manifest.run_id, draft_v4)
    loaded_latest = store.load_draft(manifest.run_id)
    assert loaded_latest.version == 4
    assert loaded_latest.title == "Auditoría Final Web vs ERP"
    assert any(s.section_id == "approvals" for s in loaded_latest.sections)

    # Publish to .md, .docx, and .xlsx
    pub_md = publish_run_report(store, manifest.run_id, fmt="md")
    pub_docx = publish_run_report(store, manifest.run_id, fmt="docx")
    pub_xlsx = publish_run_report(store, manifest.run_id, fmt="xlsx")

    md_text = Path(pub_md.output_path).read_text(encoding="utf-8")
    assert "Auditoría Final Web vs ERP" in md_text
    assert "Matriz Comparativa" in md_text

    docx_doc = Document(pub_docx.output_path)
    docx_text = "\n".join(p.text for p in docx_doc.paragraphs)
    assert "Auditoría Final Web vs ERP" in docx_text
    assert "Aprobado por Gerencia." in docx_text
    assert len(docx_doc.tables) == 1

    wb = openpyxl.load_workbook(pub_xlsx.output_path)
    assert "Borrador" in wb.sheetnames
    assert "Fuentes" in wb.sheetnames
    assert "Comparacion_1" in wb.sheetnames
    assert "Discrepancias_1" in wb.sheetnames
    wb.close()

    final_manifest = store.load_manifest(manifest.run_id)
    assert final_manifest.status == "published"
    assert len(final_manifest.publications) == 3


def test_compare_textual_fallback() -> None:
    s1 = SourceRecord(
        source_id="web_doc",
        source_type="web",
        origin="https://example.com/blog",
        title="Blog",
        content_hash="a",
        sections=[SectionData(title="Resumen", content="Automatizacion reportes ventas microsoft excel", level=1)],
    )
    s2 = SourceRecord(
        source_id="word_doc",
        source_type="docx",
        origin="C:/docs/nota.docx",
        title="nota.docx",
        content_hash="b",
        sections=[SectionData(title="Notas", content="Consolidacion reportes microsoft ventas mensuales", level=1)],
    )
    res = compare_sources([s1, s2])
    assert res.key_columns == ["shared_terms"]
    assert res.matched_keys_count >= 2
    assert any(r["term"] == "microsoft" for r in res.merged_rows)


def test_compare_two_sheets_same_workbook_and_reimport_markdown(tmp_path: Path) -> None:
    multi_sheet = SourceRecord(
        source_id="xlsx_multi",
        source_type="xlsx",
        origin="C:/data/mensual.xlsx",
        title="mensual.xlsx",
        content_hash="m1",
        tables=[
            TableData(
                name="Enero",
                headers=["SKU", "Precio"],
                rows=[{"SKU": "A1", "Precio": 100}, {"SKU": "A2", "Precio": 200}],
                row_count=2,
            ),
            TableData(
                name="Febrero",
                headers=["SKU", "Precio"],
                rows=[{"SKU": "A1", "Precio": 100}, {"SKU": "A2", "Precio": 220}],
                row_count=2,
            ),
        ],
    )
    cmp_sheets = compare_sources(
        [multi_sheet],
        table_selectors=["xlsx_multi::Enero", "xlsx_multi::Febrero"],
    )
    assert cmp_sheets.source_ids == ["xlsx_multi::Enero", "xlsx_multi::Febrero"]
    assert len(cmp_sheets.mismatches) == 1
    assert cmp_sheets.mismatches[0].key_value == "A2"

    store = RunStore(tmp_path)
    store.create_run("Manual Edit Test", run_id="run_md")
    draft_v1 = build_initial_draft("run_md", [multi_sheet], [cmp_sheets])
    _, md_path = store.save_draft("run_md", draft_v1)

    edited_md = (
        md_path.read_text(encoding="utf-8").replace(
            "Revisar las discrepancias señaladas arriba",
            "Confirmado incremento del 10% en Febrero",
        )
        + "\n## Firma Final\nRevisado por Finanzas.\n"
    )
    draft_v2 = parse_markdown_to_draft(
        edited_md, "run_md", version=2, base_draft=draft_v1
    )
    assert draft_v2.version == 2
    assert any(
        "Confirmado incremento del 10% en Febrero" in s.body for s in draft_v2.sections
    )
    assert any(s.heading == "Firma Final" for s in draft_v2.sections)
