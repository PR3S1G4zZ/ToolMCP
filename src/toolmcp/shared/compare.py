"""Deterministic cross-source linker and comparison engine."""

from __future__ import annotations

import math
import re
import unicodedata
import uuid
from collections import Counter
from typing import Any

from toolmcp.shared.models import (
    ComparisonMismatch,
    ComparisonResult,
    SourceRecord,
    TableData,
)

PRIORITY_KEY_TOKENS = (
    "id",
    "sku",
    "codigo",
    "code",
    "clave",
    "key",
    "email",
    "correo",
    "rfc",
    "nit",
    "dni",
    "nombre",
    "name",
    "producto",
    "product",
    "cliente",
    "client",
    "fecha",
    "date",
)

STOPWORDS = {
    "para", "como", "esta", "este", "esto", "entre", "sobre", "desde", "hasta",
    "with", "from", "that", "this", "have", "been", "were", "their", "about",
    "which", "when", "where", "there", "these", "those", "into", "also", "more",
    "los", "las", "una", "uno", "unos", "unas", "con", "por", "del", "que", "the", "and",
}


def normalize_token(value: str) -> str:
    """Normalize header or identifier strings for fuzzy column matching."""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", ascii_only.lower()).strip("_")
    return cleaned


def _values_equal(a: Any, b: Any) -> bool:
    str_a = "" if a is None else str(a).strip()
    str_b = "" if b is None else str(b).strip()
    if str_a == str_b:
        return True
    if str_a == "" or str_b == "":
        return str_a == str_b

    num_a = _try_parse_number(a)
    num_b = _try_parse_number(b)
    if num_a is not None and num_b is not None:
        return math.isclose(num_a, num_b, rel_tol=1e-9, abs_tol=1e-9)
    return False


def _try_parse_number(val: Any) -> float | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else None
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "")
        if not cleaned:
            return None
        try:
            num = float(cleaned)
            return num if math.isfinite(num) else None
        except ValueError:
            return None
    return None


def _select_tables(
    sources: list[SourceRecord],
    table_map: dict[str, str] | None = None,
    table_selectors: list[str] | None = None,
) -> list[tuple[str, SourceRecord, TableData]]:
    """Select tables to compare, supporting multiple tables from the same source."""
    raw_selected: list[tuple[SourceRecord, TableData]] = []

    if table_selectors:
        by_id = {s.source_id: s for s in sources}
        for sel in table_selectors:
            if "::" in sel:
                sid, tbl_name = sel.split("::", 1)
            else:
                sid, tbl_name = sel, ""
            src = by_id.get(sid)
            if src is None:
                raise ValueError(f"Source {sid!r} referenced in table_selectors was not provided.")
            if not src.tables:
                raise ValueError(f"Source {sid!r} has no tables.")
            if tbl_name:
                match = next((t for t in src.tables if t.name == tbl_name), None)
                if match is None:
                    available = ", ".join(t.name for t in src.tables)
                    raise ValueError(
                        f"Table {tbl_name!r} not found in source {sid!r}. Available: [{available}]."
                    )
                raw_selected.append((src, match))
            else:
                best = max(src.tables, key=lambda t: (t.row_count, len(t.headers)))
                raw_selected.append((src, best))
    else:
        table_map = table_map or {}
        for src in sources:
            if not src.tables:
                continue
            wanted = table_map.get(src.source_id)
            if wanted:
                match = next((t for t in src.tables if t.name == wanted), None)
                if match is None:
                    available = ", ".join(t.name for t in src.tables)
                    raise ValueError(
                        f"Table {wanted!r} not found in source {src.source_id!r}. Available: [{available}]."
                    )
                raw_selected.append((src, match))
            else:
                best = max(src.tables, key=lambda t: (t.row_count, len(t.headers)))
                raw_selected.append((src, best))

    counts = Counter(src.source_id for src, _ in raw_selected)
    seen_labels: Counter[str] = Counter()
    result: list[tuple[str, SourceRecord, TableData]] = []
    for src, tbl in raw_selected:
        base_label = (
            f"{src.source_id}::{tbl.name}" if counts[src.source_id] > 1 else src.source_id
        )
        seen_labels[base_label] += 1
        label = (
            base_label
            if seen_labels[base_label] == 1
            else f"{base_label}#{seen_labels[base_label]}"
        )
        result.append((label, src, tbl))
    return result


def _resolve_header_map(headers: list[str]) -> dict[str, str]:
    """Map normalized header -> original header name (first occurrence wins)."""
    mapping: dict[str, str] = {}
    for h in headers:
        norm = normalize_token(h)
        if norm and norm not in mapping:
            mapping[norm] = h
    return mapping


def _detect_key_columns(
    header_maps: list[dict[str, str]],
    requested_keys: list[str] | None,
) -> list[str]:
    common_norms = set(header_maps[0].keys())
    for hm in header_maps[1:]:
        common_norms &= set(hm.keys())

    if requested_keys:
        resolved: list[str] = []
        for rk in requested_keys:
            norm_rk = normalize_token(rk)
            if norm_rk not in common_norms:
                raise ValueError(
                    f"Requested key column {rk!r} is not shared across all compared tables."
                )
            resolved.append(norm_rk)
        return resolved

    if not common_norms:
        return []

    for token in PRIORITY_KEY_TOKENS:
        for norm in sorted(common_norms):
            if norm == token or norm.endswith(f"_{token}") or norm.startswith(f"{token}_"):
                return [norm]

    # Fall back to first shared column in the first table's order
    for norm in header_maps[0].keys():
        if norm in common_norms:
            return [norm]
    return []


def _compare_text_only_sources(
    sources: list[SourceRecord],
    comparison_id: str,
) -> ComparisonResult:
    """Fallback linkage when fewer than two sources have tabular data."""
    tokens_by_source: dict[str, set[str]] = {}
    for src in sources:
        combined = " ".join(f"{s.title} {s.content}" for s in src.sections)
        words = [
            w
            for w in re.findall(r"[a-zA-Z0-9áéíóúñÁÉÍÓÚÑ_-]{4,}", combined.lower())
            if w not in STOPWORDS
        ]
        top_terms = {term for term, _ in Counter(words).most_common(40)}
        tokens_by_source[src.source_id] = top_terms

    all_terms = set().union(*tokens_by_source.values()) if tokens_by_source else set()
    shared_terms = (
        sorted(set.intersection(*tokens_by_source.values()))
        if len(tokens_by_source) >= 2
        else sorted(all_terms)
    )
    only_in = {
        sid: sorted(terms - set(shared_terms))[:15]
        for sid, terms in tokens_by_source.items()
    }

    notes = [
        f"Compared {len(sources)} sources via textual term overlap (fewer than 2 tabular sources available).",
        f"Found {len(shared_terms)} shared key terms across all sources: {', '.join(shared_terms[:10]) or 'none'}.",
    ]
    return ComparisonResult(
        comparison_id=comparison_id,
        source_ids=[s.source_id for s in sources],
        key_columns=["shared_terms"],
        matched_keys_count=len(shared_terms),
        only_in_source=only_in,
        mismatches=[],
        summary_notes=notes,
        merged_headers=["term", "presence"],
        merged_rows=[{"term": t, "presence": "all_sources"} for t in shared_terms[:50]],
    )


def compare_sources(
    sources: list[SourceRecord],
    *,
    key_columns: list[str] | None = None,
    table_map: dict[str, str] | None = None,
    table_selectors: list[str] | None = None,
    comparison_id: str | None = None,
) -> ComparisonResult:
    """Link and compare multiple sources/tables by shared key columns or textual overlap."""
    if len(sources) < 2 and not (table_selectors and len(table_selectors) >= 2):
        raise ValueError("At least 2 sources (or 2 table_selectors) are required to run a comparison.")

    comp_id = comparison_id or f"cmp_{uuid.uuid4().hex[:8]}"
    selected = _select_tables(sources, table_map=table_map, table_selectors=table_selectors)
    if len(selected) < 2:
        if len(sources) < 2:
            raise ValueError("Fewer than 2 tables found to compare within the selected source.")
        return _compare_text_only_sources(sources, comp_id)

    header_maps = [_resolve_header_map(tbl.headers) for _, _, tbl in selected]
    norm_keys = _detect_key_columns(header_maps, key_columns)
    if not norm_keys:
        if len(sources) < 2:
            raise ValueError("No shared key columns found across the selected tables.")
        return _compare_text_only_sources(sources, comp_id)

    common_norms = set(header_maps[0].keys())
    for hm in header_maps[1:]:
        common_norms &= set(hm.keys())
    compare_norms = [n for n in header_maps[0].keys() if n in common_norms and n not in norm_keys]

    # Index rows by composite normalized key
    indexed: dict[str, dict[str, tuple[str, dict[str, Any]]]] = {}
    display_keys: dict[str, str] = {}
    duplicate_warnings: list[str] = []

    for (entry_id, _src, tbl), hmap in zip(selected, header_maps, strict=True):
        src_index: dict[str, tuple[str, dict[str, Any]]] = {}
        for row in tbl.rows:
            key_parts = [str(row.get(hmap[nk], "")).strip() for nk in norm_keys]
            if not any(key_parts):
                continue
            norm_key_val = "|".join(p.casefold() for p in key_parts)
            disp_key_val = " | ".join(key_parts)
            if norm_key_val in src_index:
                duplicate_warnings.append(
                    f"Duplicate key {disp_key_val!r} in {entry_id!r} (using last row)."
                )
            src_index[norm_key_val] = (disp_key_val, row)
            display_keys.setdefault(norm_key_val, disp_key_val)
        indexed[entry_id] = src_index

    all_norm_keys = sorted(set().union(*(idx.keys() for idx in indexed.values())))
    entry_ids_compared = [entry_id for entry_id, _, _ in selected]

    only_in_source: dict[str, list[str]] = {eid: [] for eid in entry_ids_compared}
    mismatches: list[ComparisonMismatch] = []
    merged_rows: list[dict[str, Any]] = []
    matched_keys_count = 0

    key_display_label = " + ".join(header_maps[0][nk] for nk in norm_keys)
    merged_headers = [key_display_label, "_status"]
    for entry_id, _, _ in selected:
        for cn in compare_norms:
            col_label = header_maps[0][cn]
            merged_headers.append(f"{entry_id}:{col_label}")

    hmap_by_eid = {entry_id: hmap for (entry_id, _, _), hmap in zip(selected, header_maps, strict=True)}

    for nkey in all_norm_keys:
        disp_key = display_keys[nkey]
        present_in = [eid for eid in entry_ids_compared if nkey in indexed[eid]]
        missing_in = [eid for eid in entry_ids_compared if nkey not in indexed[eid]]

        row_mismatches = 0
        merged_row: dict[str, Any] = {key_display_label: disp_key}

        for entry_id, _, _ in selected:
            entry = indexed[entry_id].get(nkey)
            hmap = hmap_by_eid[entry_id]
            for cn in compare_norms:
                col_label = header_maps[0][cn]
                val = entry[1].get(hmap[cn], "") if entry else ""
                merged_row[f"{entry_id}:{col_label}"] = val

        if missing_in:
            for eid in present_in:
                only_in_source[eid].append(disp_key)
        else:
            matched_keys_count += 1

        if len(present_in) >= 2:
            for cn in compare_norms:
                col_label = header_maps[0][cn]
                values_by_src = {
                    eid: indexed[eid][nkey][1].get(hmap_by_eid[eid][cn], "")
                    for eid in present_in
                }
                vals = list(values_by_src.values())
                if any(not _values_equal(vals[0], v) for v in vals[1:]):
                    row_mismatches += 1
                    mismatches.append(
                        ComparisonMismatch(
                            key_value=disp_key,
                            column=col_label,
                            values_by_source=values_by_src,
                        )
                    )

        if missing_in and row_mismatches > 0:
            merged_row["_status"] = "missing_and_mismatch"
        elif missing_in:
            merged_row["_status"] = "missing_in_some"
        elif row_mismatches > 0:
            merged_row["_status"] = "mismatch"
        else:
            merged_row["_status"] = "match"

        merged_rows.append(merged_row)

    notes = [
        f"Compared {len(selected)} tables ({', '.join(entry_ids_compared)}) using key [{key_display_label}].",
        f"Total unique keys: {len(all_norm_keys)}; present in all targets: {matched_keys_count}.",
        f"Field-level mismatches detected: {len(mismatches)}.",
    ]
    for eid, keys in only_in_source.items():
        if keys:
            notes.append(f"Keys present in {eid} but missing in other target(s): {len(keys)}.")
    notes.extend(duplicate_warnings[:5])

    return ComparisonResult(
        comparison_id=comp_id,
        source_ids=entry_ids_compared,
        key_columns=[header_maps[0][nk] for nk in norm_keys],
        matched_keys_count=matched_keys_count,
        only_in_source=only_in_source,
        mismatches=mismatches,
        summary_notes=notes,
        merged_headers=merged_headers,
        merged_rows=merged_rows,
    )
