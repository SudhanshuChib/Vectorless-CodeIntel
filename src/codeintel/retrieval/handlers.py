"""Retrieval handlers.

Each handler takes the parsed JSON intelligence document plus the classified
query, and returns a list of result records. Results are deterministic —
same input, same output, every time.

Result records use a uniform shape:
  {
    "kind": "<result-type>",      # for the synthesizer to format appropriately
    "score": <float>,              # rough relevance, 0..1
    "data": {...},                 # the actual JSON slice
    "citation": {                   # source pointer for the answer
        "file_path": "...",
        "line_start": <int>,
        "component_id": "...",     # optional
    }
  }
"""

from __future__ import annotations

from typing import Any

from codeintel.retrieval.query_router import ClassifiedQuery, QueryCategory
from codeintel.schema import CodeIntelligence

# Maximum results per handler — keeps the LLM context small.
_MAX_RESULTS = 12


def retrieve(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """Dispatch to the right handler. Always returns a list (possibly empty)."""
    cat = query.category
    if cat == QueryCategory.LOCATION:
        return _handle_location(intel, query)
    if cat == QueryCategory.DEPENDENCY:
        return _handle_dependency(intel, query)
    if cat == QueryCategory.LINEAGE:
        return _handle_lineage(intel, query)
    if cat == QueryCategory.CONFIG:
        return _handle_config(intel, query)
    if cat == QueryCategory.TEST:
        return _handle_test(intel, query)
    if cat == QueryCategory.SQL:
        return _handle_sql(intel, query)
    if cat == QueryCategory.ENTRY:
        return _handle_entry(intel, query)
    if cat == QueryCategory.STRUCTURE:
        return _handle_structure(intel, query)
    if cat == QueryCategory.SUMMARY:
        return _handle_summary(intel, query)
    return _handle_generic(intel, query)


# ---------------------------------------------------------------- handlers


def _handle_location(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """Find component definitions by name."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    for c in intel.components:
        if not _matches_any_term(c.name.lower(), terms):
            continue
        results.append({
            "kind": "component_location",
            "score": _score_match(c.name.lower(), terms),
            "data": {
                "name": c.name,
                "type": c.component_type.value,
                "language": c.language.value,
                "signature": c.signature,
                "summary": c.summary,
                "snippet": (c.snippet or "")[:500],
            },
            "citation": {
                "file_path": c.file_path,
                "line_start": c.line_start,
                "line_end": c.line_end,
                "component_id": c.component_id,
            },
        })
    return _top_n(results)


def _handle_dependency(
    intel: CodeIntelligence, query: ClassifiedQuery
) -> list[dict[str, Any]]:
    """Find what calls/depends on a component, or what it calls."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    comp_by_id = {c.component_id: c for c in intel.components}

    # Match components whose name matches the term.
    matched_comps = [c for c in intel.components if _matches_any_term(c.name.lower(), terms)]
    matched_ids = {c.component_id for c in matched_comps}

    direction_keywords = query.raw_question.lower()
    show_callers = "caller" in direction_keywords or "who calls" in direction_keywords \
        or "what calls" in direction_keywords or "uses" in direction_keywords
    show_callees = "what does" in direction_keywords or "depend" in direction_keywords \
        or "calls" in direction_keywords and not show_callers

    if not show_callers and not show_callees:
        # Default: show both directions.
        show_callers = show_callees = True

    for rel in intel.relationships:
        if rel.relationship_type.value not in {"calls", "uses_variable", "depends_on", "imports"}:
            continue
        if rel.target_id in matched_ids and show_callers:
            src = comp_by_id.get(rel.source_id)
            tgt = comp_by_id.get(rel.target_id)
            if src and tgt:
                results.append({
                    "kind": "dependency_caller",
                    "score": 0.9 if rel.is_resolved else 0.6,
                    "data": {
                        "caller": src.name,
                        "caller_type": src.component_type.value,
                        "callee": tgt.name,
                        "relationship": rel.relationship_type.value,
                        "resolved": rel.is_resolved,
                    },
                    "citation": {
                        "file_path": src.file_path,
                        "line_start": src.line_start,
                        "component_id": src.component_id,
                    },
                })
        if rel.source_id in matched_ids and show_callees:
            src = comp_by_id.get(rel.source_id)
            tgt = comp_by_id.get(rel.target_id)
            if src:
                tgt_name = tgt.name if tgt else (rel.unresolved_target_name or rel.target_id)
                results.append({
                    "kind": "dependency_callee",
                    "score": 0.9 if rel.is_resolved else 0.6,
                    "data": {
                        "caller": src.name,
                        "callee": tgt_name,
                        "relationship": rel.relationship_type.value,
                        "resolved": rel.is_resolved,
                    },
                    "citation": {
                        "file_path": src.file_path,
                        "line_start": src.line_start,
                        "component_id": src.component_id,
                    },
                })
    return _top_n(results)


def _handle_lineage(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """Find lineage edges that mention any term."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    for edge in intel.data_lineage:
        s = edge.source.lower()
        t = edge.target.lower()
        if not terms or any(term in s or term in t for term in terms):
            results.append({
                "kind": "lineage_edge",
                "score": 1.0 if any(term == s or term == t for term in terms) else 0.7,
                "data": {
                    "source": edge.source,
                    "target": edge.target,
                    "transformation_component_id": edge.transformation_component_id,
                    "description": edge.description,
                    "confidence": edge.confidence.level.value,
                },
                "citation": {
                    "file_path": edge.evidence.file_path if edge.evidence else None,
                    "line_start": edge.evidence.line_start if edge.evidence else None,
                },
            })
    return _top_n(results)


def _handle_config(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """Find config keys matching terms."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    for cfg in intel.configuration_artifacts:
        key_lower = cfg.key_path.lower()
        if not terms or any(term in key_lower for term in terms):
            results.append({
                "kind": "config_key",
                "score": 1.0 if any(term == key_lower.split(".")[-1] for term in terms) else 0.7,
                "data": {
                    "key_path": cfg.key_path,
                    "value": cfg.value if not cfg.is_sensitive else "***MASKED***",
                    "is_sensitive": cfg.is_sensitive,
                },
                "citation": {
                    "file_path": cfg.file_path,
                    "line_start": cfg.line_start,
                },
            })
    return _top_n(results)


def _handle_test(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """Find tests covering specific components."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    comp_by_id = {c.component_id: c for c in intel.components}

    for test in intel.tests:
        # Match if the test name or any covered component matches.
        matched = False
        if not terms:
            matched = True
        elif any(term in test.name.lower() for term in terms):
            matched = True
        else:
            for cid in test.tested_component_ids:
                comp = comp_by_id.get(cid)
                if comp and any(term in comp.name.lower() for term in terms):
                    matched = True
                    break
        if not matched:
            continue
        covered_names = [
            comp_by_id[cid].name
            for cid in test.tested_component_ids if cid in comp_by_id
        ]
        results.append({
            "kind": "test_coverage",
            "score": 0.9,
            "data": {
                "test_name": test.name,
                "framework": test.framework,
                "covers": covered_names,
            },
            "citation": {
                "file_path": test.file_path,
                "line_start": test.line_start,
                "component_id": test.test_id,
            },
        })
    return _top_n(results)


def _handle_sql(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """Find SQL artifacts mentioning any term, or all if no terms."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    for s in intel.sql_artifacts:
        haystack = (
            s.sql_text.lower()
            + " " + " ".join(s.tables_read).lower()
            + " " + " ".join(s.tables_written).lower()
            + " " + (s.execution_function or "").lower()
        )
        if not terms or any(term in haystack for term in terms):
            results.append({
                "kind": "sql_artifact",
                "score": 1.0 if any(
                    term in s.tables_read or term in s.tables_written for term in terms
                ) else 0.7,
                "data": {
                    "operation": s.operation.value,
                    "tables_read": s.tables_read,
                    "tables_written": s.tables_written,
                    "execution_function": s.execution_function,
                    "sql_text": s.sql_text[:500],
                },
                "citation": {
                    "file_path": s.defining_file_path,
                    "line_start": s.line_start,
                    "component_id": s.defining_component_id,
                },
            })
    return _top_n(results)


def _handle_entry(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """Return entry points; filter by terms if any."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    for ep in intel.entry_points:
        haystack = (ep.kind.value + " " + ep.file_path + " " + (ep.description or "")).lower()
        if not terms or any(term in haystack for term in terms):
            results.append({
                "kind": "entry_point",
                "score": 0.9,
                "data": {
                    "kind": ep.kind.value,
                    "description": ep.description,
                    "component_id": ep.component_id,
                },
                "citation": {
                    "file_path": ep.file_path,
                },
            })
    return _top_n(results)


def _handle_structure(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """High-level structure view: project metadata + top folders + summary."""
    return [{
        "kind": "structure_overview",
        "score": 1.0,
        "data": {
            "project_name": intel.project_metadata.project_name,
            "languages": [l.value for l in intel.project_metadata.primary_languages],
            "n_files": len(intel.files),
            "n_components": len(intel.components),
            "n_entry_points": len(intel.entry_points),
            "major_modules": intel.summaries.project.major_modules,
            "project_type": intel.summaries.project.project_type,
            "purpose": intel.summaries.project.purpose,
        },
        "citation": {"file_path": intel.project_metadata.root_path},
    }]


def _handle_summary(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """If a term names a component, return its summary; otherwise the project summary."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    for c in intel.components:
        if _matches_any_term(c.name.lower(), terms):
            results.append({
                "kind": "component_summary",
                "score": _score_match(c.name.lower(), terms),
                "data": {
                    "name": c.name,
                    "type": c.component_type.value,
                    "summary": c.summary or "(no summary available)",
                    "signature": c.signature,
                },
                "citation": {
                    "file_path": c.file_path,
                    "line_start": c.line_start,
                    "component_id": c.component_id,
                },
            })

    if not results:
        # Fall back to project-level summary.
        results.append({
            "kind": "project_summary",
            "score": 0.5,
            "data": {
                "purpose": intel.summaries.project.purpose,
                "project_type": intel.summaries.project.project_type,
                "major_modules": intel.summaries.project.major_modules,
            },
            "citation": {"file_path": intel.project_metadata.root_path},
        })
    return _top_n(results)


def _handle_generic(intel: CodeIntelligence, query: ClassifiedQuery) -> list[dict[str, Any]]:
    """Broad search across components, files, SQL, configs, lineage."""
    results = []
    terms = [t.lower() for t in query.target_terms]
    if not terms:
        return _handle_structure(intel, query)

    # Components
    for c in intel.components:
        haystack = (c.name + " " + (c.summary or "")).lower()
        if any(term in haystack for term in terms):
            results.append({
                "kind": "component",
                "score": _score_match(c.name.lower(), terms),
                "data": {
                    "name": c.name,
                    "type": c.component_type.value,
                    "summary": c.summary,
                },
                "citation": {
                    "file_path": c.file_path,
                    "line_start": c.line_start,
                    "component_id": c.component_id,
                },
            })
    # Files (less weight)
    for f in intel.files:
        if any(term in f.relative_path.lower() for term in terms):
            results.append({
                "kind": "file",
                "score": 0.5,
                "data": {"path": f.relative_path, "type": f.file_type.value},
                "citation": {"file_path": f.relative_path},
            })
    return _top_n(results)


# ----------------------------------------------------------- helpers


def _matches_any_term(text: str, terms: list[str]) -> bool:
    """True if `text` (lower) contains any of `terms` (lower)."""
    if not terms:
        return False
    return any(term in text for term in terms)


def _score_match(text: str, terms: list[str]) -> float:
    """Rough scoring: exact match = 1.0, substring = 0.7."""
    for term in terms:
        if term == text:
            return 1.0
    for term in terms:
        if term in text:
            return 0.75
    return 0.5


def _top_n(results: list[dict[str, Any]], n: int = _MAX_RESULTS) -> list[dict[str, Any]]:
    """Sort by score descending and cap."""
    return sorted(results, key=lambda r: -r.get("score", 0))[:n]
