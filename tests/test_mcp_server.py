"""End-to-end MCP tool, resource, prompt, and stdio subprocess tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from toolmcp.servers._template.server import create_server as create_template_server
from toolmcp.servers.research_reporter.server import create_server
from toolmcp.shared.run_store import RunStore


def _parse_tool_result(result: Any) -> dict[str, Any] | list[Any]:
    """Normalize MCPServer.call_tool CallToolResult into Python dict/list."""
    if hasattr(result, "is_error") and result.is_error:
        raise AssertionError(f"Tool returned error: {result.content}")
    if hasattr(result, "structured_content") and result.structured_content is not None:
        sc = result.structured_content
        if isinstance(sc, dict) and set(sc.keys()) == {"result"}:
            return sc["result"]
        return sc
    if hasattr(result, "content") and result.content:
        first = result.content[0]
        if hasattr(first, "text"):
            return json.loads(first.text)
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict):
        if "result" in result[1]:
            return result[1]["result"]
        return result[1]
    if isinstance(result, list) and result:
        first = result[0]
        if hasattr(first, "text"):
            return json.loads(first.text)
    if isinstance(result, (dict, list)):
        return result
    raise AssertionError(f"Unexpected call_tool return format: {type(result)!r} -> {result!r}")


@pytest.mark.asyncio
async def test_mcp_server_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "toolmcp.shared.security._default_dns_resolver",
        lambda host, port: ["93.184.216.34"],
    )

    # Create sample Office files inside tmp_path
    input_dir = tmp_path / "inputs"
    input_dir.mkdir()
    xlsx_path = input_dir / "erp.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Items"
    ws.append(["SKU", "Stock", "Precio"])
    ws.append(["SKU-1", 10, 100])
    ws.append(["SKU-2", 5, 45])
    wb.save(xlsx_path)
    wb.close()

    csv_path = input_dir / "extra.csv"
    csv_path.write_text("SKU,Stock,Precio\nSKU-1,10,100\nSKU-3,8,70\n", encoding="utf-8")

    html = """
    <html><head><title>Web Store</title></head>
    <body>
      <h1>Tienda Online</h1>
      <p>Catálogo oficial vigente.</p>
      <table>
        <tr><th>SKU</th><th>Stock</th><th>Precio</th></tr>
        <tr><td>SKU-1</td><td>10</td><td>100</td></tr>
        <tr><td>SKU-2</td><td>5</td><td>60</td></tr>
      </table>
    </body></html>
    """
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200, headers={"content-type": "text/html"}, text=html
        )
    )

    store = RunStore(tmp_path)
    mcp = create_server(store=store, http_transport=transport)

    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert {
        "start_run",
        "list_runs",
        "ingest_web",
        "ingest_office",
        "inspect_source",
        "link_and_compare",
        "generate_draft",
        "edit_draft",
        "import_draft_markdown",
        "delete_run",
        "publish_report",
    }.issubset(tool_names)

    # 1. Start run
    run_info = _parse_tool_result(
        await mcp.call_tool("start_run", {"name": "E2E Report", "run_id": "run_e2e"})
    )
    assert isinstance(run_info, dict)
    assert run_info["run_id"] == "run_e2e"

    # 2. Ingest web & office
    web_res = _parse_tool_result(
        await mcp.call_tool(
            "ingest_web",
            {"run_id": "run_e2e", "urls": ["https://example.com/store"]},
        )
    )
    assert isinstance(web_res, dict)
    assert web_res["ingested_count"] == 1
    web_sid = web_res["sources"][0]["source_id"]

    off_res = _parse_tool_result(
        await mcp.call_tool(
            "ingest_office",
            {"run_id": "run_e2e", "paths": [str(xlsx_path), str(csv_path)]},
        )
    )
    assert isinstance(off_res, dict)
    assert off_res["ingested_count"] == 2

    # 3. Inspect web source table
    insp = _parse_tool_result(
        await mcp.call_tool(
            "inspect_source",
            {"run_id": "run_e2e", "source_id": web_sid, "table_name": "web_table_1"},
        )
    )
    assert isinstance(insp, dict)
    assert insp["total_rows"] == 2

    # 4. Link and compare all sources
    cmp_out = _parse_tool_result(
        await mcp.call_tool("link_and_compare", {"run_id": "run_e2e"})
    )
    assert isinstance(cmp_out, dict)
    assert cmp_out["total_mismatches"] == 1  # SKU-2 Precio 60 vs 45

    # 5. Generate draft and edit section
    draft_out = _parse_tool_result(
        await mcp.call_tool(
            "generate_draft",
            {"run_id": "run_e2e", "title": "Reporte E2E"},
        )
    )
    assert isinstance(draft_out, dict)
    assert draft_out["version"] == 1

    edit_out = _parse_tool_result(
        await mcp.call_tool(
            "edit_draft",
            {
                "run_id": "run_e2e",
                "action": "append",
                "section_id": "conclusions",
                "body": "Validado en pruebas automáticas.",
            },
        )
    )
    assert isinstance(edit_out, dict)
    assert edit_out["version"] == 2

    # 5b. Simulate manual Markdown edit and re-import as v3
    edited_md = Path(edit_out["markdown_path"]).read_text(encoding="utf-8")
    edited_md += "\n## Nota Adicional\nEditado manualmente en el archivo Markdown.\n"
    import_out = _parse_tool_result(
        await mcp.call_tool(
            "import_draft_markdown",
            {"run_id": "run_e2e", "markdown_text": edited_md},
        )
    )
    assert isinstance(import_out, dict)
    assert import_out["version"] == 3
    assert any(s["heading"] == "Nota Adicional" for s in import_out["sections"])

    # 6. Read resource & prompt
    resource_res = list(await mcp.read_resource("draft://run_e2e/latest"))
    assert "Validado en pruebas automáticas." in str(resource_res[0].content)

    prompt_res = await mcp.get_prompt("research_report_workflow", {"goal": "Audit prices"})
    assert prompt_res.messages

    # 7. Publish to .xlsx and .docx
    pub_xlsx = _parse_tool_result(
        await mcp.call_tool(
            "publish_report",
            {"run_id": "run_e2e", "format": "xlsx", "filename": "final_audit"},
        )
    )
    assert isinstance(pub_xlsx, dict)
    assert Path(pub_xlsx["output_path"]).exists()

    runs_list = _parse_tool_result(await mcp.call_tool("list_runs", {}))
    assert isinstance(runs_list, list)
    assert runs_list[0]["status"] == "published"

    del_out = _parse_tool_result(
        await mcp.call_tool("delete_run", {"run_id": "run_e2e", "include_output": True})
    )
    assert isinstance(del_out, dict)
    assert del_out["deleted_output"] is True
    assert not Path(pub_xlsx["output_path"]).exists()


@pytest.mark.asyncio
async def test_template_server_health(tmp_path: Path) -> None:
    tmpl = create_template_server(store=RunStore(tmp_path))
    res = _parse_tool_result(await tmpl.call_tool("health_check", {}))
    assert isinstance(res, dict)
    assert res["status"] == "ok"


@pytest.mark.asyncio
async def test_mcp_stdio_subprocess_handshake(tmp_path: Path) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "toolmcp.servers.research_reporter"],
        env={"TOOLMCP_DATA_DIR": str(tmp_path)},
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init_res = await session.initialize()
            assert init_res.server_info.name == "toolmcp-research-reporter"

            tools_res = await session.list_tools()
            names = {t.name for t in tools_res.tools}
            assert "start_run" in names
            assert "publish_report" in names

            call_res = await session.call_tool(
                "start_run", {"name": "Stdio Test", "run_id": "run_stdio"}
            )
            parsed = _parse_tool_result(call_res)
            assert isinstance(parsed, dict)
            assert parsed["run_id"] == "run_stdio"
