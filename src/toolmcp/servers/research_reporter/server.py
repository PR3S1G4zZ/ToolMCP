"""MCPServer exposing web scraping, Office ingestion, comparison, draft editing, and local publishing."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any, Literal

import httpx
from mcp.server.mcpserver import MCPServer

from toolmcp.shared.compare import compare_sources
from toolmcp.shared.export import (
    apply_draft_edit,
    build_initial_draft,
    parse_markdown_to_draft,
    publish_run_report,
)
from toolmcp.shared.models import DraftDocument
from toolmcp.shared.office import ingest_office_file
from toolmcp.shared.run_store import RunStore, summarize_source
from toolmcp.shared.security import validate_read_path
from toolmcp.shared.web import scrape_web_url

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("toolmcp.research_reporter")


def _allow_private_urls() -> bool:
    return os.environ.get("TOOLMCP_ALLOW_LOCAL_URLS", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _format_draft_response(
    run_store: RunStore,
    run_id: str,
    draft: DraftDocument,
    md_path: Path,
    json_path: Path | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "draft_id": draft.draft_id,
        "version": draft.version,
        "title": draft.title,
        "markdown_path": str(md_path),
        "sections": [
            {"section_id": s.section_id, "heading": s.heading, "sources": s.sources}
            for s in draft.sections
        ],
        "markdown_preview": run_store.render_draft_markdown(draft),
    }
    if json_path is not None:
        payload["json_path"] = str(json_path)
    return payload


def create_server(
    store: RunStore | None = None,
    *,
    http_transport: httpx.BaseTransport | None = None,
) -> MCPServer:
    """Create and configure the ToolMCP Research & Office Reporter MCPServer instance."""
    run_store = store or RunStore()
    mcp = MCPServer("toolmcp-research-reporter")

    @mcp.tool()
    def start_run(name: str = "report-run", run_id: str | None = None) -> dict[str, Any]:
        """Create or resume a working run workspace for ingesting sources, comparing, drafting, and publishing."""
        manifest = run_store.create_run(name=name, run_id=run_id)
        return {
            "run_id": manifest.run_id,
            "name": manifest.name,
            "status": manifest.status,
            "run_dir": str(run_store.run_path(manifest.run_id)),
            "default_output_dir": str(run_store.default_publish_dir(manifest.run_id)),
            "sources_count": len(manifest.sources),
            "comparisons_count": len(manifest.comparisons),
            "latest_draft_version": manifest.latest_draft_version,
        }

    @mcp.tool()
    def list_runs() -> list[dict[str, Any]]:
        """List existing ToolMCP runs with their status, source counts, and draft versions."""
        return [
            {
                "run_id": m.run_id,
                "name": m.name,
                "status": m.status,
                "sources_count": len(m.sources),
                "comparisons_count": len(m.comparisons),
                "latest_draft_version": m.latest_draft_version,
                "publications_count": len(m.publications),
                "updated_at": m.updated_at,
            }
            for m in run_store.list_runs()
        ]

    @mcp.tool()
    def delete_run(run_id: str, include_output: bool = False) -> dict[str, Any]:
        """Delete a run workspace (and optionally its default output folder) to clean up old runs."""
        return run_store.delete_run(run_id, include_output=include_output)

    @mcp.tool()
    def ingest_web(
        run_id: str,
        urls: list[str],
        mode: Literal["auto", "tables", "text"] = "auto",
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Scrape one or more web URLs (HTML text, HTML tables, JSON, or plain text) into a run."""
        run_store.load_manifest(run_id)
        ingested: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        allow_private = _allow_private_urls()

        for url in urls:
            try:
                record, from_cache = scrape_web_url(
                    url,
                    store=run_store,
                    mode=mode,
                    use_cache=use_cache,
                    allow_private_network=allow_private,
                    transport=http_transport,
                )
                run_store.save_source(run_id, record)
                ingested.append(summarize_source(record, from_cache=from_cache).model_dump())
            except Exception as exc:
                logger.warning("Failed to ingest URL %s: %s", url, exc)
                errors.append({"url": url, "error": str(exc)})

        return {
            "run_id": run_id,
            "ingested_count": len(ingested),
            "error_count": len(errors),
            "sources": ingested,
            "errors": errors,
        }

    @mcp.tool()
    def ingest_office(run_id: str, paths: list[str]) -> dict[str, Any]:
        """Ingest local CSV/TSV and Microsoft Office (.xlsx, .xlsm, .docx, .pptx) files into a run."""
        run_store.load_manifest(run_id)
        allowed_roots = run_store.get_allowed_read_roots()
        ingested: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for path_str in paths:
            try:
                record = ingest_office_file(path_str, allowed_roots)
                run_store.save_source(run_id, record)
                ingested.append(summarize_source(record).model_dump())
            except Exception as exc:
                logger.warning("Failed to ingest file %s: %s", path_str, exc)
                errors.append({"path": path_str, "error": str(exc)})

        return {
            "run_id": run_id,
            "ingested_count": len(ingested),
            "error_count": len(errors),
            "sources": ingested,
            "errors": errors,
        }

    @mcp.tool()
    def inspect_source(
        run_id: str,
        source_id: str,
        table_name: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Inspect paginated table rows or textual sections for an ingested source."""
        record = run_store.load_source(run_id, source_id)
        safe_offset = max(0, offset)
        safe_limit = min(max(1, limit), 100)

        if table_name:
            table = next((t for t in record.tables if t.name == table_name), None)
            if table is None:
                available = [t.name for t in record.tables]
                raise ValueError(
                    f"Table {table_name!r} not found in source {source_id!r}. Available: {available}."
                )
            return {
                "source_id": source_id,
                "table_name": table.name,
                "headers": table.headers,
                "total_rows": table.row_count,
                "offset": safe_offset,
                "rows": table.rows[safe_offset : safe_offset + safe_limit],
            }

        return {
            "source_id": record.source_id,
            "source_type": record.source_type,
            "origin": record.origin,
            "title": record.title,
            "tables": [
                {"name": t.name, "headers": t.headers, "row_count": t.row_count}
                for t in record.tables
            ],
            "sections": [
                {"title": s.title, "level": s.level, "content": s.content}
                for s in record.sections[safe_offset : safe_offset + safe_limit]
            ],
            "total_sections": len(record.sections),
        }

    @mcp.tool()
    def link_and_compare(
        run_id: str,
        source_ids: list[str] | None = None,
        key_columns: list[str] | None = None,
        table_map: dict[str, str] | None = None,
        table_selectors: list[str] | None = None,
    ) -> dict[str, Any]:
        """Link and compare sources or specific tables (use 'source_id::table_name' in table_selectors to compare sheets within one file)."""
        if source_ids:
            sources = [run_store.load_source(run_id, sid) for sid in source_ids]
        else:
            sources = run_store.list_sources(run_id)

        result = compare_sources(
            sources,
            key_columns=key_columns,
            table_map=table_map,
            table_selectors=table_selectors,
        )
        run_store.save_comparison(run_id, result)

        return {
            "run_id": run_id,
            "comparison_id": result.comparison_id,
            "source_ids": result.source_ids,
            "key_columns": result.key_columns,
            "matched_keys_count": result.matched_keys_count,
            "only_in_source_counts": {k: len(v) for k, v in result.only_in_source.items()},
            "only_in_source_sample": {k: v[:10] for k, v in result.only_in_source.items() if v},
            "total_mismatches": len(result.mismatches),
            "mismatches_sample": [m.model_dump() for m in result.mismatches[:20]],
            "summary_notes": result.summary_notes,
        }

    @mcp.tool()
    def generate_draft(
        run_id: str,
        title: str | None = None,
        executive_note: str | None = None,
    ) -> dict[str, Any]:
        """Generate a structured, editable report draft grounded in the run's sources and comparisons."""
        manifest = run_store.load_manifest(run_id)
        sources = run_store.list_sources(run_id)
        comparisons = [
            run_store.load_comparison(run_id, cid) for cid in manifest.comparisons
        ]
        next_version = manifest.latest_draft_version + 1
        draft = build_initial_draft(
            run_id,
            sources,
            comparisons,
            title=title,
            executive_note=executive_note,
            version=next_version,
        )
        json_path, md_path = run_store.save_draft(run_id, draft)
        return _format_draft_response(run_store, run_id, draft, md_path, json_path=json_path)

    @mcp.tool()
    def edit_draft(
        run_id: str,
        action: Literal["replace", "append", "prepend", "add", "delete", "rename_title"],
        section_id: str | None = None,
        heading: str | None = None,
        body: str | None = None,
        sources: list[str] | None = None,
        after_section_id: str | None = None,
        new_title: str | None = None,
        base_version: int | None = None,
    ) -> dict[str, Any]:
        """Edit a specific section (or title) of a draft, creating a new saved version."""
        current = run_store.load_draft(run_id, version=base_version)
        updated = apply_draft_edit(
            current,
            action=action,
            section_id=section_id,
            heading=heading,
            body=body,
            sources=sources,
            after_section_id=after_section_id,
            new_title=new_title,
        )
        json_path, md_path = run_store.save_draft(run_id, updated)
        return _format_draft_response(run_store, run_id, updated, md_path, json_path=json_path)

    @mcp.tool()
    def import_draft_markdown(
        run_id: str,
        markdown_path: str | None = None,
        markdown_text: str | None = None,
    ) -> dict[str, Any]:
        """Re-import a manually edited Markdown draft file (or raw Markdown text) as a new draft version ready to publish."""
        manifest = run_store.load_manifest(run_id)
        base_draft = (
            run_store.load_draft(run_id) if manifest.latest_draft_version > 0 else None
        )

        if markdown_text is not None:
            content = markdown_text
        elif markdown_path is not None:
            safe_path = validate_read_path(markdown_path, run_store.get_allowed_read_roots())
            content = safe_path.read_text(encoding="utf-8")
        else:
            if manifest.latest_draft_version <= 0:
                raise FileNotFoundError(
                    f"No draft exists in run {run_id!r}. Pass markdown_path or markdown_text."
                )
            default_md = (
                run_store.run_path(run_id)
                / "drafts"
                / f"draft_v{manifest.latest_draft_version}.md"
            )
            content = Path(default_md).read_text(encoding="utf-8")

        next_version = manifest.latest_draft_version + 1
        updated = parse_markdown_to_draft(
            content, run_id, version=next_version, base_draft=base_draft
        )
        json_path, md_path = run_store.save_draft(run_id, updated)
        return _format_draft_response(run_store, run_id, updated, md_path, json_path=json_path)

    @mcp.tool()
    def publish_report(
        run_id: str,
        format: Literal["md", "docx", "xlsx"] = "docx",
        output_path: str | None = None,
        filename: str | None = None,
        draft_version: int | None = None,
        include_comparisons: bool = True,
    ) -> dict[str, Any]:
        """Export the approved draft and comparison tables to a local .docx, .xlsx, or .md file."""
        record = publish_run_report(
            run_store,
            run_id,
            fmt=format,
            output_path=output_path,
            filename=filename,
            draft_version=draft_version,
            include_comparisons=include_comparisons,
        )
        return {
            "run_id": run_id,
            "publish_id": record.publish_id,
            "format": record.format,
            "draft_version": record.draft_version,
            "output_path": record.output_path,
            "published_at": record.published_at,
        }

    @mcp.resource("draft://{run_id}/latest")
    def read_latest_draft(run_id: str) -> str:
        """Read the Markdown content of the latest draft in a run."""
        draft = run_store.load_draft(run_id)
        return run_store.render_draft_markdown(draft)

    @mcp.prompt()
    def research_report_workflow(goal: str = "Consolidate web and Office files") -> str:
        """Guide an MCP client through the recommended low-context research & reporting flow."""
        return (
            f"Objective: {goal}\n"
            "Follow this atomic workflow:\n"
            "1. Call start_run to create a run_id.\n"
            "2. Call ingest_web and/or ingest_office with your URLs and Office/CSV file paths.\n"
            "3. Call link_and_compare to cross-check keys, missing rows, and value mismatches.\n"
            "4. Call generate_draft to create draft v1.\n"
            "5. Review the draft with the user and apply targeted updates via edit_draft.\n"
            "6. Once approved, call publish_report (format='docx', 'xlsx', or 'md')."
        )

    return mcp


def main() -> None:
    """CLI entrypoint running the Research Reporter MCP server over stdio."""
    server = create_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
