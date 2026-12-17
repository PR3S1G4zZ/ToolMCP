"""Persistent per-run workspace management for ToolMCP servers."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from toolmcp.shared.models import (
    ComparisonResult,
    DraftDocument,
    PublishRecord,
    RunManifest,
    SourceRecord,
    SourceSummary,
    TablePreview,
    utc_now_iso,
)
from toolmcp.shared.security import parse_allowed_dirs, validate_safe_id


def summarize_source(record: SourceRecord, from_cache: bool = False) -> SourceSummary:
    """Create a context-efficient summary of a full SourceRecord."""
    previews = [
        TablePreview(
            name=t.name,
            headers=t.headers,
            row_count=t.row_count,
            sample_rows=t.rows[:3],
        )
        for t in record.tables
    ]
    combined_text = "\n".join(
        f"{s.title}: {s.content}" if s.title else s.content for s in record.sections
    ).strip()
    if len(combined_text) > 400:
        combined_text = combined_text[:397] + "..."
    return SourceSummary(
        source_id=record.source_id,
        source_type=record.source_type,
        origin=record.origin,
        title=record.title,
        fetched_at=record.fetched_at,
        from_cache=from_cache,
        tables=previews,
        section_count=len(record.sections),
        text_preview=combined_text,
    )


class RunStore:
    """Stores run manifests, normalized sources, comparisons, drafts, and exports on disk."""

    def __init__(self, base_dir: Path | None = None) -> None:
        env_dir = os.environ.get("TOOLMCP_DATA_DIR", "").strip()
        root = base_dir or (Path(env_dir) if env_dir else Path.cwd())
        self.base_dir = root.expanduser().resolve(strict=False)
        self.runs_dir = self.base_dir / "runs"
        self.output_dir = self.base_dir / "output"
        self.cache_dir = self.runs_dir / "_web_cache"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def get_allowed_read_roots(self) -> list[Path]:
        """Return directories allowed for reading local input files."""
        defaults = [
            self.base_dir,
            Path.cwd().resolve(strict=False),
            Path.home() / "Documents",
            Path.home() / "Desktop",
            Path.home() / "Downloads",
        ]
        return parse_allowed_dirs("TOOLMCP_ALLOWED_DIRS", defaults=defaults)

    def get_allowed_write_roots(self) -> list[Path]:
        """Return directories allowed for publishing output reports."""
        defaults = [
            self.output_dir,
            self.base_dir,
            Path.home() / "Documents",
            Path.home() / "Desktop",
            Path.home() / "Downloads",
        ]
        return parse_allowed_dirs("TOOLMCP_OUTPUT_DIRS", defaults=defaults)

    def run_path(self, run_id: str) -> Path:
        """Return validated directory path for a given run_id."""
        safe_id = validate_safe_id(run_id, "run_id")
        return self.runs_dir / safe_id

    def create_run(self, name: str = "report-run", run_id: str | None = None) -> RunManifest:
        """Initialize a new run workspace and manifest."""
        resolved_id = (
            validate_safe_id(run_id, "run_id")
            if run_id
            else f"run_{uuid.uuid4().hex[:10]}"
        )
        run_dir = self.run_path(resolved_id)
        if run_dir.exists():
            return self.load_manifest(resolved_id)
        for sub in ("sources", "comparisons", "drafts"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        manifest = RunManifest(run_id=resolved_id, name=name.strip() or "report-run")
        self.save_manifest(manifest)
        return manifest

    def list_runs(self) -> list[RunManifest]:
        """List all runs sorted by most recently updated."""
        manifests: list[RunManifest] = []
        if not self.runs_dir.exists():
            return manifests
        for child in self.runs_dir.iterdir():
            if not child.is_dir() or child.name.startswith("_"):
                continue
            manifest_file = child / "manifest.json"
            if manifest_file.exists():
                manifests.append(
                    RunManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))
                )
        return sorted(manifests, key=lambda m: m.updated_at, reverse=True)

    def load_manifest(self, run_id: str) -> RunManifest:
        """Load manifest for an existing run."""
        manifest_file = self.run_path(run_id) / "manifest.json"
        if not manifest_file.exists():
            raise FileNotFoundError(f"Run {run_id!r} does not exist.")
        return RunManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))

    def save_manifest(self, manifest: RunManifest) -> None:
        """Persist updated manifest timestamp and fields."""
        manifest.updated_at = utc_now_iso()
        manifest_file = self.run_path(manifest.run_id) / "manifest.json"
        manifest_file.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    def delete_run(self, run_id: str, *, include_output: bool = False) -> dict[str, Any]:
        """Delete a run workspace directory (and optionally its default output folder)."""
        run_dir = self.run_path(run_id)
        if not run_dir.exists():
            raise FileNotFoundError(f"Run {run_id!r} does not exist.")
        shutil.rmtree(run_dir)

        deleted_output = False
        if include_output:
            safe_id = validate_safe_id(run_id, "run_id")
            out_dir = self.output_dir / safe_id
            if out_dir.exists():
                shutil.rmtree(out_dir)
                deleted_output = True

        return {
            "run_id": run_id,
            "deleted_run_dir": str(run_dir),
            "deleted_output": deleted_output,
        }

    def save_source(self, run_id: str, record: SourceRecord) -> None:
        """Save a normalized SourceRecord to the run and register it in the manifest."""
        validate_safe_id(record.source_id, "source_id")
        manifest = self.load_manifest(run_id)
        source_file = self.run_path(run_id) / "sources" / f"{record.source_id}.json"
        source_file.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        if record.source_id not in manifest.sources:
            manifest.sources.append(record.source_id)
        if manifest.status == "created":
            manifest.status = "ingested"
        self.save_manifest(manifest)

    def load_source(self, run_id: str, source_id: str) -> SourceRecord:
        """Load a SourceRecord by ID from a run."""
        validate_safe_id(source_id, "source_id")
        source_file = self.run_path(run_id) / "sources" / f"{source_id}.json"
        if not source_file.exists():
            raise FileNotFoundError(f"Source {source_id!r} not found in run {run_id!r}.")
        return SourceRecord.model_validate_json(source_file.read_text(encoding="utf-8"))

    def list_sources(self, run_id: str) -> list[SourceRecord]:
        """Load all sources stored in a run."""
        manifest = self.load_manifest(run_id)
        return [self.load_source(run_id, sid) for sid in manifest.sources]

    def save_comparison(self, run_id: str, result: ComparisonResult) -> None:
        """Persist a cross-source ComparisonResult."""
        validate_safe_id(result.comparison_id, "comparison_id")
        manifest = self.load_manifest(run_id)
        comp_file = (
            self.run_path(run_id) / "comparisons" / f"{result.comparison_id}.json"
        )
        comp_file.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        if result.comparison_id not in manifest.comparisons:
            manifest.comparisons.append(result.comparison_id)
        if manifest.status in {"created", "ingested"}:
            manifest.status = "compared"
        self.save_manifest(manifest)

    def load_comparison(self, run_id: str, comparison_id: str) -> ComparisonResult:
        """Load a ComparisonResult by ID."""
        validate_safe_id(comparison_id, "comparison_id")
        comp_file = (
            self.run_path(run_id) / "comparisons" / f"{comparison_id}.json"
        )
        if not comp_file.exists():
            raise FileNotFoundError(
                f"Comparison {comparison_id!r} not found in run {run_id!r}."
            )
        return ComparisonResult.model_validate_json(comp_file.read_text(encoding="utf-8"))

    def render_draft_markdown(self, draft: DraftDocument) -> str:
        """Render a DraftDocument to clean human-editable Markdown."""
        lines = [f"# {draft.title}", "", f"_Draft v{draft.version} — updated {draft.updated_at}_", ""]
        for sec in draft.sections:
            lines.append(f"## {sec.heading} <!-- id:{sec.section_id} -->")
            if sec.sources:
                lines.append(f"_Sources: {', '.join(sec.sources)}_")
            lines.append("")
            lines.append(sec.body.strip())
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def save_draft(self, run_id: str, draft: DraftDocument) -> tuple[Path, Path]:
        """Persist draft JSON and Markdown files for a specific version."""
        manifest = self.load_manifest(run_id)
        drafts_dir = self.run_path(run_id) / "drafts"
        json_path = drafts_dir / f"draft_v{draft.version}.json"
        md_path = drafts_dir / f"draft_v{draft.version}.md"
        json_path.write_text(draft.model_dump_json(indent=2), encoding="utf-8")
        md_path.write_text(self.render_draft_markdown(draft), encoding="utf-8")
        manifest.latest_draft_version = max(manifest.latest_draft_version, draft.version)
        if manifest.status in {"created", "ingested", "compared"}:
            manifest.status = "drafted"
        self.save_manifest(manifest)
        return json_path, md_path

    def load_draft(self, run_id: str, version: int | None = None) -> DraftDocument:
        """Load the latest or a specific draft version from a run."""
        manifest = self.load_manifest(run_id)
        target_version = version or manifest.latest_draft_version
        if target_version <= 0:
            raise FileNotFoundError(f"No draft exists yet in run {run_id!r}.")
        json_path = self.run_path(run_id) / "drafts" / f"draft_v{target_version}.json"
        if not json_path.exists():
            raise FileNotFoundError(
                f"Draft v{target_version} not found in run {run_id!r}."
            )
        return DraftDocument.model_validate_json(json_path.read_text(encoding="utf-8"))

    def record_publication(self, run_id: str, record: PublishRecord) -> None:
        """Record an exported report in the run manifest."""
        manifest = self.load_manifest(run_id)
        manifest.publications.append(record)
        manifest.status = "published"
        self.save_manifest(manifest)

    def default_publish_dir(self, run_id: str) -> Path:
        """Return and ensure default local output directory for a run."""
        validate_safe_id(run_id, "run_id")
        target = self.output_dir / run_id
        target.mkdir(parents=True, exist_ok=True)
        return target

    # --- Web cache helpers ---
    def _web_cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        return self.cache_dir / f"web_{digest}.json"

    def get_cached_web(self, url: str, max_age_seconds: int = 3600) -> dict[str, Any] | None:
        """Return cached web scrape payload if present and fresh."""
        path = self._web_cache_path(url)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        cached_ts = float(payload.get("cached_epoch", 0))
        import time

        if (time.time() - cached_ts) > max_age_seconds:
            return None
        return payload

    def set_cached_web(self, url: str, payload: dict[str, Any]) -> None:
        """Store web scrape payload in local cache."""
        import time

        path = self._web_cache_path(url)
        enriched = {**payload, "cached_epoch": time.time()}
        path.write_text(json.dumps(enriched, ensure_ascii=False, indent=2), encoding="utf-8")
