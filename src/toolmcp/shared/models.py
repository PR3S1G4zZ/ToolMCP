"""Canonical Pydantic data models shared across ingestion, comparison, drafting, and export."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TableData(BaseModel):
    """Normalized rectangular table extracted from web HTML or Office files."""

    name: str
    headers: list[str]
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0


class SectionData(BaseModel):
    """Normalized textual section extracted from HTML, Word, or PowerPoint."""

    title: str
    content: str
    level: int = 1


class SourceRecord(BaseModel):
    """Full normalized representation of an ingested web page or file."""

    source_id: str
    source_type: Literal["web", "xlsx", "csv", "docx", "pptx"]
    origin: str
    title: str
    fetched_at: str = Field(default_factory=utc_now_iso)
    content_hash: str
    tables: list[TableData] = Field(default_factory=list)
    sections: list[SectionData] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TablePreview(BaseModel):
    """Lightweight schema and sample preview of a table for LLM consumption."""

    name: str
    headers: list[str]
    row_count: int
    sample_rows: list[dict[str, Any]] = Field(default_factory=list)


class SourceSummary(BaseModel):
    """Compact summary returned to MCP clients to avoid bloating context windows."""

    source_id: str
    source_type: Literal["web", "xlsx", "csv", "docx", "pptx"]
    origin: str
    title: str
    fetched_at: str
    from_cache: bool = False
    tables: list[TablePreview] = Field(default_factory=list)
    section_count: int = 0
    text_preview: str = ""


class ComparisonMismatch(BaseModel):
    """A single field-level discrepancy across compared sources for a given key."""

    key_value: str
    column: str
    values_by_source: dict[str, Any]


class ComparisonResult(BaseModel):
    """Structured cross-source comparison and linkage result."""

    comparison_id: str
    created_at: str = Field(default_factory=utc_now_iso)
    source_ids: list[str]
    key_columns: list[str] = Field(default_factory=list)
    matched_keys_count: int = 0
    only_in_source: dict[str, list[str]] = Field(default_factory=dict)
    mismatches: list[ComparisonMismatch] = Field(default_factory=list)
    summary_notes: list[str] = Field(default_factory=list)
    merged_headers: list[str] = Field(default_factory=list)
    merged_rows: list[dict[str, Any]] = Field(default_factory=list)


class DraftSection(BaseModel):
    """An independently editable section in a report draft."""

    section_id: str
    heading: str
    body: str
    sources: list[str] = Field(default_factory=list)


class DraftDocument(BaseModel):
    """Versioned report draft containing editable sections and source lineage."""

    draft_id: str
    version: int
    title: str
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    sections: list[DraftSection] = Field(default_factory=list)
    comparison_ids: list[str] = Field(default_factory=list)


class PublishRecord(BaseModel):
    """Audit record for a locally exported report."""

    publish_id: str
    published_at: str = Field(default_factory=utc_now_iso)
    format: Literal["md", "docx", "xlsx"]
    output_path: str
    draft_version: int


class RunManifest(BaseModel):
    """Top-level metadata tracking the lifecycle of a ToolMCP run."""

    run_id: str
    name: str
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    status: Literal["created", "ingested", "compared", "drafted", "published"] = "created"
    sources: list[str] = Field(default_factory=list)
    comparisons: list[str] = Field(default_factory=list)
    latest_draft_version: int = 0
    publications: list[PublishRecord] = Field(default_factory=list)
