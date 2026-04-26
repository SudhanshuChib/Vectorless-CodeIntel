"""Embedded SQL extraction.

Scans Python and R sources for SQL strings passed to known execution
functions, and feeds them through sqlglot to populate `sql_artifacts`.

Detection strategy (Python):
  - Walk the AST looking for ast.Call nodes
  - Match the call name against known SQL-executing functions
    (pd.read_sql, spark.sql, conn.execute, cursor.execute, sqlalchemy
     text(), etc.)
  - The first string-literal argument is the SQL text

Detection strategy (R):
  - Read the file source
  - Find calls to dbGetQuery / dbSendQuery / dbExecute / sqldf / tbl(con, sql())
  - Capture the second argument (after connection)

We use a heuristic: any string of length > 20 that contains both a SQL
keyword (SELECT, INSERT, UPDATE, DELETE, CREATE, MERGE, FROM, WHERE) AND
either FROM, INTO, or SET is treated as a candidate. sqlglot decides whether
it's actually parseable.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from codeintel.parsers.sql_parser import parse_sql_text
from codeintel.schema.artifacts import SQLArtifact
from codeintel.schema.confidence import Confidence, Evidence
from codeintel.schema.relationships import Relationship, RelationshipType
from codeintel.utils.ids import relationship_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)

# Python functions that commonly take SQL strings as arguments.
# Mapped: callable name -> (1-indexed arg position of the SQL string)
# We accept multiple shapes; positions aren't strict.
_PYTHON_SQL_CALLEES = {
    # pandas
    "pd.read_sql", "pd.read_sql_query", "pd.read_sql_table",
    "pandas.read_sql", "pandas.read_sql_query", "pandas.read_sql_table",
    # SQLAlchemy
    "text", "sa.text", "sqlalchemy.text",
    # cursor / connection
    "execute", "executemany", "executescript",
    "cursor.execute", "cursor.executemany",
    "conn.execute", "connection.execute", "session.execute",
    # Spark
    "spark.sql", "sqlContext.sql", "sqlctx.sql",
    # ibis / duckdb / similar
    "duckdb.sql", "duckdb.query",
    "ibis.sql",
    # Snowflake / BigQuery / Databricks
    "client.query", "bigquery_client.query",
    "snowflake.execute_string",
    # Generic
    "query", "run_query",
}

# R functions that take SQL strings.
_R_SQL_CALLEES = {
    "dbGetQuery", "dbSendQuery", "dbSendStatement", "dbExecute",
    "sqldf", "sql", "tbl",  # tbl(con, sql("SELECT..."))
}

# Heuristic: a string must contain at least one of these keywords to be a
# SQL candidate.
_SQL_KEYWORDS_RE = re.compile(
    r"\b(SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|CREATE\s+(TABLE|VIEW|INDEX|"
    r"OR\s+REPLACE)|DROP\s+(TABLE|VIEW)|MERGE\s+INTO|WITH\s+\w+\s+AS)\b",
    re.IGNORECASE,
)


class EmbeddedSQLExtractor:
    """Scan parsed Python and R files for embedded SQL."""

    def __init__(self, dialect: str = "auto") -> None:
        self.dialect = dialect

    def extract_from_python(
        self,
        file_path: Path,
        relative_path: str,
        component_id_by_line: dict[int, str],
    ) -> tuple[list[SQLArtifact], list[Relationship]]:
        """Walk a Python AST looking for SQL strings passed to executor calls.

        component_id_by_line maps function line_start -> component_id so we
        can attribute each embedded SQL to its containing function.
        """
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return [], []
        try:
            tree = ast.parse(source, filename=str(file_path))
        except SyntaxError:
            return [], []  # parser already recorded the error

        artifacts: list[SQLArtifact] = []
        relationships: list[Relationship] = []

        for call_node in ast.walk(tree):
            if not isinstance(call_node, ast.Call):
                continue
            callee = _python_call_name(call_node.func)
            if callee is None:
                continue
            if not _matches_sql_callee(callee, _PYTHON_SQL_CALLEES):
                continue

            # Find the first argument that's a string literal.
            sql_text = _first_string_literal_arg(call_node)
            if sql_text is None or not _looks_like_sql(sql_text):
                continue

            line_start = call_node.lineno
            owner_component = _find_owner_component(line_start, component_id_by_line)

            sql_artifacts = parse_sql_text(
                sql_text=sql_text,
                file_path=relative_path,
                line_offset=line_start - 1,
                dialect=self.dialect,
                is_embedded=True,
                defining_component_id=owner_component,
                execution_function=callee,
            )

            for art in sql_artifacts:
                artifacts.append(art)
                if owner_component:
                    relationships.append(
                        Relationship(
                            relationship_id=relationship_id(
                                RelationshipType.EXECUTES_SQL.value,
                                owner_component,
                                art.sql_id,
                                line_start,
                            ),
                            source_id=owner_component,
                            target_id=art.sql_id,
                            relationship_type=RelationshipType.EXECUTES_SQL,
                            description=f"{callee}() executes SQL at line {line_start}",
                            evidence=Evidence(
                                file_path=relative_path,
                                line_start=line_start,
                                snippet=sql_text[:200],
                            ),
                            confidence=Confidence.high(
                                f"Direct call to {callee} with literal SQL string."
                            ),
                        )
                    )

        return artifacts, relationships

    def extract_from_r(
        self,
        file_path: Path,
        relative_path: str,
        component_id_by_line: dict[int, str],
    ) -> tuple[list[SQLArtifact], list[Relationship]]:
        """Best-effort regex scan for SQL strings in R sources.

        R doesn't give us a clean AST without tree-sitter walking, so we use
        a regex that catches the common shape:
          dbGetQuery(con, "SELECT ...")
          dbExecute(con, "INSERT ...")
        """
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return [], []

        artifacts: list[SQLArtifact] = []
        relationships: list[Relationship] = []

        # Pattern: callee(arg1, "SQL...") or callee(arg1, 'SQL...')
        # The string capture is non-greedy with optional escaped quotes.
        callees_alt = "|".join(re.escape(c) for c in _R_SQL_CALLEES)
        pattern = re.compile(
            rf"\b({callees_alt})\s*\(\s*[^,]+\s*,\s*([\"'])(.*?)\2",
            re.DOTALL,
        )

        for match in pattern.finditer(source):
            callee = match.group(1)
            sql_text = match.group(3)
            if not _looks_like_sql(sql_text):
                continue

            # Compute line number from offset.
            line_start = source[: match.start()].count("\n") + 1
            owner_component = _find_owner_component(line_start, component_id_by_line)

            sql_artifacts = parse_sql_text(
                sql_text=sql_text,
                file_path=relative_path,
                line_offset=line_start - 1,
                dialect=self.dialect,
                is_embedded=True,
                defining_component_id=owner_component,
                execution_function=callee,
            )

            for art in sql_artifacts:
                artifacts.append(art)
                if owner_component:
                    relationships.append(
                        Relationship(
                            relationship_id=relationship_id(
                                RelationshipType.EXECUTES_SQL.value,
                                owner_component,
                                art.sql_id,
                                line_start,
                            ),
                            source_id=owner_component,
                            target_id=art.sql_id,
                            relationship_type=RelationshipType.EXECUTES_SQL,
                            description=f"{callee}() executes SQL at line {line_start}",
                            evidence=Evidence(
                                file_path=relative_path,
                                line_start=line_start,
                                snippet=sql_text[:200],
                            ),
                            confidence=Confidence.medium(
                                f"Regex match on {callee} call with string literal."
                            ),
                        )
                    )

        return artifacts, relationships


# =========================================================================
# Module-level helpers
# =========================================================================


def _python_call_name(func_node) -> str | None:
    """Return a dotted name for the called function, or None."""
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


def _matches_sql_callee(callee: str, known: set[str]) -> bool:
    """A callee matches if its full name OR its bare method matches."""
    if callee in known:
        return True
    # Match bare-method form: "x.execute" -> "execute"
    if "." in callee:
        last = callee.split(".")[-1]
        if last in known:
            return True
    return False


def _first_string_literal_arg(call_node: ast.Call) -> str | None:
    """Return the first string-literal argument of a Call, or None."""
    for arg in call_node.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
        # Triple-quoted multi-line string also lands here as ast.Constant.
        # ast.JoinedStr (f-strings) — try to extract the literal portions.
        if isinstance(arg, ast.JoinedStr):
            literal_parts = [
                part.value for part in arg.values
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            ]
            if literal_parts:
                return "".join(literal_parts)
    return None


def _looks_like_sql(text: str) -> bool:
    """Heuristic gate before invoking sqlglot."""
    if not text or len(text) < 20:
        return False
    if not _SQL_KEYWORDS_RE.search(text):
        return False
    return True


def _find_owner_component(line: int, component_id_by_line: dict[int, str]) -> str | None:
    """Find the component (function/method) that owns this line.

    component_id_by_line maps each function's first line to its id; we pick
    the largest start_line <= line, since nested helpers come after their
    parent in walk order but a function body still belongs to the outer one.

    For now we use a simple heuristic: pick the closest function whose start
    line is <= the SQL line. A future improvement would track end_line too.
    """
    if not component_id_by_line:
        return None
    candidates = [start for start in component_id_by_line if start <= line]
    if not candidates:
        return None
    best = max(candidates)
    return component_id_by_line[best]
