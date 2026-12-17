"""Tests for web scraping and Microsoft Office / CSV extractors."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import httpx
import openpyxl
import pytest
from docx import Document
from pptx import Presentation

from toolmcp.shared.office import ingest_office_file
from toolmcp.shared.run_store import RunStore
from toolmcp.shared.security import SecurityError
from toolmcp.shared.web import scrape_web_url


def test_scrape_web_html_tables_and_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "toolmcp.shared.security._default_dns_resolver",
        lambda host, port: ["93.184.216.34"],
    )
    calls = {"count": 0}
    html = """
    <html>
      <head><title>Catalogo Web</title></head>
      <body>
        <script>console.log("ignore me")</script>
        <main>
          <h1>Lista de Precios</h1>
          <p>Actualizado hoy.</p>
          <ul><li>Item A</li><li>Item B</li></ul>
          <table>
            <caption>Productos</caption>
            <tr><th>SKU</th><th>Producto</th><th>Precio</th></tr>
            <tr><td>A1</td><td>Teclado</td><td>50</td></tr>
            <tr><td>B2</td><td>Mouse</td><td>25.5</td></tr>
          </table>
        </main>
      </body>
    </html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=html,
        )

    store = RunStore(tmp_path)
    transport = httpx.MockTransport(handler)
    rec1, cached1 = scrape_web_url("https://example.com/prices", store=store, transport=transport)
    assert cached1 is False
    assert calls["count"] == 1
    assert rec1.title == "Catalogo Web"
    assert len(rec1.tables) == 1
    assert rec1.tables[0].name == "Productos"
    assert rec1.tables[0].row_count == 2
    assert rec1.tables[0].rows[0] == {"SKU": "A1", "Producto": "Teclado", "Precio": "50"}
    assert all("ignore me" not in s.content for s in rec1.sections)

    # Second call hits local cache
    rec2, cached2 = scrape_web_url("https://example.com/prices", store=store, transport=transport)
    assert cached2 is True
    assert calls["count"] == 1
    assert rec2.content_hash == rec1.content_hash


def test_scrape_web_blocks_redirect_ssrf(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "toolmcp.shared.security._default_dns_resolver",
        lambda host, port: ["93.184.216.34"],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"location": "http://127.0.0.1:8080/internal"},
        )

    transport = httpx.MockTransport(handler)
    with pytest.raises(SecurityError):
        scrape_web_url("https://example.com/redirect", transport=transport)


def test_scrape_web_json_records(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "toolmcp.shared.security._default_dns_resolver",
        lambda host, port: ["93.184.216.34"],
    )
    payload = [{"sku": "A1", "stock": 10}, {"sku": "B2", "stock": 0}]
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            headers={"content-type": "application/json"},
            text=json.dumps(payload),
        )
    )
    rec, _ = scrape_web_url("https://api.example.com/items", transport=transport, use_cache=False)
    assert len(rec.tables) == 1
    assert rec.tables[0].headers == ["sku", "stock"]
    assert rec.tables[0].row_count == 2


def test_ingest_office_formats(tmp_path: Path) -> None:
    # 1. CSV with semicolon and Latin-1 characters
    csv_path = tmp_path / "ventas.csv"
    csv_path.write_bytes("SKU;Nombre;Precio\nA1;Ratón;25\nB2;Cámara;120\n".encode("cp1252"))
    csv_rec = ingest_office_file(str(csv_path), [tmp_path])
    assert csv_rec.source_type == "csv"
    assert csv_rec.tables[0].row_count == 2
    assert csv_rec.tables[0].rows[0]["Nombre"] == "Ratón"

    # 2. XLSX with leading empty row and ISO date normalization
    xlsx_path = tmp_path / "inventario.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Inventario"
    ws.append([None, None, None, None])
    ws.append(["SKU", "Producto", "Precio", "Fecha"])
    ws.append(["A1", "Teclado", 50.0, date(2026, 5, 1)])
    ws.append(["C3", "Monitor", 300, datetime(2026, 5, 2, 10, 30)])
    wb.save(xlsx_path)
    wb.close()

    xlsx_rec = ingest_office_file(str(xlsx_path), [tmp_path])
    assert xlsx_rec.source_type == "xlsx"
    assert xlsx_rec.tables[0].name == "Inventario"
    assert xlsx_rec.tables[0].row_count == 2
    assert xlsx_rec.tables[0].rows[0]["Precio"] == 50.0
    assert xlsx_rec.tables[0].rows[0]["Fecha"] == "2026-05-01"
    assert xlsx_rec.tables[0].rows[1]["Fecha"] == "2026-05-02T10:30:00"

    # 3. DOCX with heading, paragraph, and table
    docx_path = tmp_path / "notas.docx"
    doc = Document()
    doc.add_heading("Resumen Q4", level=1)
    doc.add_paragraph("Las ventas crecieron 15% frente al trimestre anterior.")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.rows[0].cells[0].text = "SKU"
    tbl.rows[0].cells[1].text = "Estado"
    tbl.rows[1].cells[0].text = "A1"
    tbl.rows[1].cells[1].text = "Activo"
    doc.save(str(docx_path))

    docx_rec = ingest_office_file(str(docx_path), [tmp_path])
    assert docx_rec.source_type == "docx"
    assert docx_rec.sections[0].title == "Resumen Q4"
    assert "15%" in docx_rec.sections[0].content
    assert docx_rec.tables[0].rows[0] == {"SKU": "A1", "Estado": "Activo"}

    # 4. PPTX with slide text and notes
    pptx_path = tmp_path / "deck.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Plan Comercial"
    slide.placeholders[1].text = "Expandir catálogo web"
    slide.notes_slide.notes_text_frame.text = "Revisar precios de A1"
    prs.save(str(pptx_path))

    pptx_rec = ingest_office_file(str(pptx_path), [tmp_path])
    assert pptx_rec.source_type == "pptx"
    assert "Expandir catálogo web" in pptx_rec.sections[0].content
    assert "[Notes] Revisar precios de A1" in pptx_rec.sections[0].content

    # 5. Legacy extension gives actionable error
    legacy = tmp_path / "old.xls"
    legacy.write_bytes(b"legacy")
    with pytest.raises(ValueError, match="Legacy binary format"):
        ingest_office_file(str(legacy), [tmp_path])


def test_scrape_web_blocks_oversized_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "toolmcp.shared.security._default_dns_resolver",
        lambda host, port: ["93.184.216.34"],
    )
    monkeypatch.setattr("toolmcp.shared.web.DEFAULT_MAX_RESPONSE_BYTES", 64)

    # Case 1: oversized Content-Length header
    t1 = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            headers={"content-type": "text/plain", "content-length": "256"},
            stream=httpx.ByteStream(b"ok"),
        )
    )
    with pytest.raises(SecurityError, match="exceeds"):
        scrape_web_url("https://example.com/big-header", transport=t1, use_cache=False)

    # Case 2: chunked response exceeding byte cap without Content-Length
    t2 = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            text="X" * 128,
        )
    )
    with pytest.raises(SecurityError, match="exceeds"):
        scrape_web_url("https://example.com/big-body", transport=t2, use_cache=False)
