"""Data lineage builder.

Per Req 8.10, walks parsed components and SQL artifacts to infer data flow:
  source artifact -> transformation component -> output artifact

Sources of evidence:
  1. Python read/write patterns: pd.read_csv(...), df.to_csv(...),
     spark.read.parquet(...), open(..., 'w'), etc.
  2. R read/write patterns: read_csv, write_csv, readRDS, saveRDS,
     read.csv, write.csv.
  3. SQL artifacts: tables_read -> the SQL component -> tables_written.

Each inferred edge is a DataLineageEdge with confidence:
  - HIGH when the source/target is a literal string we extracted directly.
  - MEDIUM when we got it via a known function pattern but the argument was
    a variable (we record the variable name as a placeholder).
  - LOW when only one half of the edge is known.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from codeintel.schema.artifacts import DataLineageEdge, SQLArtifact
from codeintel.schema.components import Component, FunctionComponent, MethodComponent
from codeintel.schema.confidence import Confidence, Evidence
from codeintel.utils.ids import lineage_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)

# Python read/write callables and their (kind, arg_position).
# kind: "read" or "write"; arg_position: 0-indexed, or "self.name" for method-based.
_PYTHON_DATA_PATTERNS: dict[str, tuple[str, int]] = {
    # pandas reads
    "pd.read_csv": ("read", 0),
    "pd.read_parquet": ("read", 0),
    "pd.read_excel": ("read", 0),
    "pd.read_json": ("read", 0),
    "pd.read_feather": ("read", 0),
    "pd.read_pickle": ("read", 0),
    "pd.read_hdf": ("read", 0),
    "pd.read_orc": ("read", 0),
    "pandas.read_csv": ("read", 0),
    "pandas.read_parquet": ("read", 0),
    # pandas writes (method calls — first arg is path)
    "to_csv": ("write", 0),
    "to_parquet": ("write", 0),
    "to_excel": ("write", 0),
    "to_json": ("write", 0),
    "to_feather": ("write", 0),
    "to_pickle": ("write", 0),
    "to_hdf": ("write", 0),
    "to_orc": ("write", 0),
    # numpy
    "np.load": ("read", 0),
    "np.save": ("write", 0),
    "np.savez": ("write", 0),
    "numpy.load": ("read", 0),
    "numpy.save": ("write", 0),
    # spark reads
    "spark.read.csv": ("read", 0),
    "spark.read.parquet": ("read", 0),
    "spark.read.json": ("read", 0),
    "spark.read.orc": ("read", 0),
    "spark.read.delta": ("read", 0),
    "spark.read.format.load": ("read", 0),
    # joblib / pickle
    "joblib.load": ("read", 0),
    "joblib.dump": ("write", 1),  # joblib.dump(obj, path)
    "pickle.load": ("read", 0),
    # plain open()
    "open": ("auto", 0),  # "auto" — mode arg determines read vs write
}

# R read/write functions.
_R_READ_FUNCS = {
    "read.csv", "read_csv", "read.table", "read_table", "read.delim",
    "read_delim", "read.tsv", "read_tsv",
    "read_excel", "read.xlsx", "readRDS", "read_rds",
    "fread",  # data.table
    "readLines",
    "read_parquet", "read_feather",
}
_R_WRITE_FUNCS = {
    "write.csv", "write_csv", "write.table", "write_table",
    "write_excel", "write.xlsx", "saveRDS", "save_rds",
    "fwrite",
    "writeLines",
    "write_parquet", "write_feather",
}

# Regex for R: callee(<first_arg>, "literal_path") or callee("literal_path")
# Matches: write_csv(df, "out.csv") and read_csv("in.csv").
_R_DATA_CALL_RE = re.compile(
    r"\b(?P<func>[a-zA-Z._][a-zA-Z0-9._]*)\s*\(\s*"
    r"(?:[^,\"'()]+\s*,\s*)?"        # optional first arg
    r"(?P<quote>[\"'])(?P<path>[^\"']{2,200})(?P=quote)"
)


class LineageBuilder:
    """Build a list of DataLineageEdge records from components and SQL."""

    def __init__(self, scan_root: Path | None = None) -> None:
        self.scan_root = scan_root

    def build(
        self,
        components: list[Component],
        sql_artifacts: list[SQLArtifact],
    ) -> list[DataLineageEdge]:
        edges: list[DataLineageEdge] = []

        # 1. Per-component scans for Python and R files.
        for comp in components:
            if not isinstance(comp, (FunctionComponent, MethodComponent)):
                continue
            if not comp.snippet:
                continue
            if comp.language.value == "python":
                edges.extend(self._lineage_from_python_component(comp))
            elif comp.language.value == "r":
                edges.extend(self._lineage_from_r_component(comp))

        # 2. SQL artifacts: every (table_read -> sql -> table_written) becomes
        #    one or more edges.
        for sql in sql_artifacts:
            if not sql.tables_written or not sql.tables_read:
                continue
            for src_table in sql.tables_read:
                for tgt_table in sql.tables_written:
                    edges.append(
                        DataLineageEdge(
                            lineage_id=lineage_id(src_table, tgt_table, sql.sql_id),
                            source=src_table,
                            target=tgt_table,
                            transformation_component_id=sql.defining_component_id,
                            description=(
                                f"SQL {sql.operation.value.upper()} reads {src_table}, "
                                f"writes {tgt_table}."
                            ),
                            evidence=Evidence(
                                file_path=sql.defining_file_path,
                                line_start=sql.line_start,
                                snippet=sql.sql_text[:200],
                            ),
                            confidence=Confidence.high(
                                f"Extracted from sqlglot AST for {sql.operation.value} statement."
                            ),
                        )
                    )

        # Dedupe by (source, target, transformation_component_id).
        return _dedupe_edges(edges)

    # -------------------------------------------------------------- Python
    def _lineage_from_python_component(
        self, comp: FunctionComponent | MethodComponent
    ) -> list[DataLineageEdge]:
        edges: list[DataLineageEdge] = []
        snippet = comp.snippet or ""
        # Parse the snippet body. We need to wrap it because the snippet may
        # start with `def foo(...)` already; ast can handle that.
        try:
            tree = ast.parse(snippet)
        except SyntaxError:
            return edges  # snippet may have been truncated mid-statement

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            callee = _python_callee_name(node.func)
            if callee is None:
                continue
            # Try full name first, then bare method name.
            for key in (callee, callee.split(".")[-1]):
                if key in _PYTHON_DATA_PATTERNS:
                    kind, arg_pos = _PYTHON_DATA_PATTERNS[key]
                    arg_value = _python_call_arg(node, arg_pos)
                    if arg_value is None:
                        break
                    edges.extend(
                        _make_python_lineage_edge(
                            comp, callee, kind, arg_value, node, snippet
                        )
                    )
                    break
        return edges

    # -------------------------------------------------------------- R
    def _lineage_from_r_component(
        self, comp: FunctionComponent | MethodComponent
    ) -> list[DataLineageEdge]:
        edges: list[DataLineageEdge] = []
        snippet = comp.snippet or ""
        for match in _R_DATA_CALL_RE.finditer(snippet):
            func = match.group("func")
            path = match.group("path")
            # Strip namespace prefix (e.g. "readr::read_csv" -> "read_csv")
            bare = func.split("::")[-1]
            if bare in _R_READ_FUNCS:
                edges.append(
                    DataLineageEdge(
                        lineage_id=lineage_id(path, comp.component_id, "r_read"),
                        source=path,
                        target=comp.component_id,
                        transformation_component_id=comp.component_id,
                        description=f"{comp.name} reads from {path} via {func}.",
                        evidence=Evidence(
                            file_path=comp.file_path,
                            line_start=comp.line_start,
                            snippet=match.group(0),
                        ),
                        confidence=Confidence.high(
                            f"Direct call to {func} with literal path."
                        ),
                    )
                )
            elif bare in _R_WRITE_FUNCS:
                edges.append(
                    DataLineageEdge(
                        lineage_id=lineage_id(comp.component_id, path, "r_write"),
                        source=comp.component_id,
                        target=path,
                        transformation_component_id=comp.component_id,
                        description=f"{comp.name} writes to {path} via {func}.",
                        evidence=Evidence(
                            file_path=comp.file_path,
                            line_start=comp.line_start,
                            snippet=match.group(0),
                        ),
                        confidence=Confidence.high(
                            f"Direct call to {func} with literal path."
                        ),
                    )
                )
        return edges


# =========================================================================
# Module-level helpers
# =========================================================================


def _python_callee_name(func_node) -> str | None:
    """Same as in the embedded SQL extractor — kept duplicated to avoid coupling."""
    if isinstance(func_node, ast.Name):
        return func_node.id
    if isinstance(func_node, ast.Attribute):
        parts: list[str] = [func_node.attr]
        cur = func_node.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            return ".".join(reversed(parts))
    return None


def _python_call_arg(call_node: ast.Call, position: int) -> str | None:
    """Return the literal string value of the call's `position`-th argument."""
    if position < 0 or position >= len(call_node.args):
        return None
    arg = call_node.args[position]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    if isinstance(arg, ast.JoinedStr):
        # f-string with mixed literal/interpolated parts — return literal segments.
        literal_parts = [
            v.value for v in arg.values
            if isinstance(v, ast.Constant) and isinstance(v.value, str)
        ]
        return "".join(literal_parts) if literal_parts else None
    if isinstance(arg, ast.Name):
        # Variable reference — return the name as a placeholder so the lineage
        # consumer knows there's a flow but not where to.
        return f"<var:{arg.id}>"
    return None


def _make_python_lineage_edge(
    comp: FunctionComponent | MethodComponent,
    callee: str,
    kind: str,
    arg_value: str,
    node: ast.Call,
    snippet: str,
) -> list[DataLineageEdge]:
    """Build 0 or 1 lineage edge for a Python read/write call."""
    if kind == "auto":
        # `open()` — examine the second argument for mode.
        mode = _python_call_arg(node, 1) or "r"
        if "w" in mode or "a" in mode or "x" in mode:
            kind = "write"
        else:
            kind = "read"

    is_var = arg_value.startswith("<var:")
    confidence = (
        Confidence.medium(
            f"Argument was a variable reference ({arg_value}); path not statically known."
        )
        if is_var
        else Confidence.high(f"Direct call to {callee} with literal path.")
    )

    if kind == "read":
        return [
            DataLineageEdge(
                lineage_id=lineage_id(arg_value, comp.component_id, "py_read"),
                source=arg_value,
                target=comp.component_id,
                transformation_component_id=comp.component_id,
                description=f"{comp.name} reads from {arg_value} via {callee}.",
                evidence=Evidence(
                    file_path=comp.file_path,
                    line_start=comp.line_start,
                    snippet=callee,
                ),
                confidence=confidence,
            )
        ]
    elif kind == "write":
        return [
            DataLineageEdge(
                lineage_id=lineage_id(comp.component_id, arg_value, "py_write"),
                source=comp.component_id,
                target=arg_value,
                transformation_component_id=comp.component_id,
                description=f"{comp.name} writes to {arg_value} via {callee}.",
                evidence=Evidence(
                    file_path=comp.file_path,
                    line_start=comp.line_start,
                    snippet=callee,
                ),
                confidence=confidence,
            )
        ]
    return []


def _dedupe_edges(edges: list[DataLineageEdge]) -> list[DataLineageEdge]:
    """Remove duplicates on (source, target, transformation_component_id)."""
    seen: set[tuple[str, str, str | None]] = set()
    out: list[DataLineageEdge] = []
    for e in edges:
        key = (e.source, e.target, e.transformation_component_id)
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out
