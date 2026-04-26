"""Stable ID generation.

IDs are derived from (kind, file_path, qualified_name, line_start). This keeps
them human-readable AND stable across re-indexes — important so relationships
survive incremental re-runs (Req 9.2 future) and so the JSON diffs cleanly.
"""

from __future__ import annotations

import hashlib
import re

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_]+")


def _slug(s: str, max_len: int = 40) -> str:
    cleaned = _SLUG_RE.sub("_", s).strip("_").lower()
    return cleaned[:max_len] if cleaned else "anon"


def _short_hash(*parts: str, length: int = 8) -> str:
    h = hashlib.sha1("|".join(parts).encode("utf-8"), usedforsecurity=False)
    return h.hexdigest()[:length]


def file_id(relative_path: str) -> str:
    return f"file_{_slug(relative_path)}_{_short_hash(relative_path)}"


def component_id(
    kind: str,
    relative_path: str,
    qualified_name: str,
    line_start: int,
) -> str:
    return f"{kind}_{_slug(qualified_name)}_{_short_hash(relative_path, qualified_name, str(line_start))}"


def relationship_id(
    relationship_type: str,
    source_id: str,
    target_id: str,
    line: int | None = None,
) -> str:
    line_part = str(line) if line is not None else "0"
    return f"rel_{relationship_type}_{_short_hash(source_id, target_id, line_part)}"


def sql_id(relative_path: str, line_start: int, sql_text: str) -> str:
    return f"sql_{_short_hash(relative_path, str(line_start), sql_text)}"


def config_id(relative_path: str, key_path: str) -> str:
    return f"cfg_{_slug(key_path)}_{_short_hash(relative_path, key_path)}"


def test_id(relative_path: str, name: str, line_start: int) -> str:
    return f"test_{_slug(name)}_{_short_hash(relative_path, name, str(line_start))}"


def lineage_id(source: str, target: str, transformation: str = "") -> str:
    return f"lineage_{_short_hash(source, target, transformation)}"


def entry_point_id(file_path: str, kind: str) -> str:
    return f"entry_{_slug(kind)}_{_short_hash(file_path, kind)}"


def cell_id(notebook_path: str, cell_index: int) -> str:
    return f"cell_{cell_index:04d}_{_short_hash(notebook_path, str(cell_index))}"
