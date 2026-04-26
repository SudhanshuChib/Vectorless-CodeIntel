"""SQL parser using sqlglot.

Two responsibilities:
  1. Parse standalone .sql files end-to-end.
  2. Extract embedded SQL from Python/R string literals (called by the
     embedded-SQL extractor pass after Python/R parsing completes).

Per Req 8.6, we extract:
  - Operation type (SELECT / INSERT / UPDATE / DELETE / CREATE / DROP / MERGE)
  - Tables read and written
  - Columns referenced
  - Joins
  - Filters (WHERE clauses)
  - Aggregations (GROUP BY, aggregate functions)
  - Output table for INSERT/UPDATE/CREATE TABLE AS

Dialect inference: when the config says "auto", we try a small list of common
dialects in order. The first one that parses without error wins.
"""

from __future__ import annotations

from pathlib import Path

from codeintel.parsers.base import BaseParser, ParseOutcome
from codeintel.schema.artifacts import SQLArtifact, SQLOperation
from codeintel.schema.confidence import Confidence
from codeintel.utils.ids import sql_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)

# Dialects sqlglot tries when config dialect is "auto", in priority order.
_AUTO_DIALECTS = ["", "postgres", "mysql", "snowflake", "bigquery", "spark", "tsql", "oracle"]

# Map sqlglot expression class names to our SQLOperation enum.
_OP_MAP = {
    "Select": SQLOperation.SELECT,
    "Insert": SQLOperation.INSERT,
    "Update": SQLOperation.UPDATE,
    "Delete": SQLOperation.DELETE,
    "Create": SQLOperation.CREATE,
    "Drop": SQLOperation.DROP,
    "Merge": SQLOperation.MERGE,
}


class SQLParser(BaseParser):
    """Parser for standalone .sql files."""

    name = "sql"

    def __init__(self, dialect: str = "auto") -> None:
        self.dialect = dialect

    def parse(self, file_path: Path, relative_path: str) -> ParseOutcome:
        outcome = ParseOutcome()
        try:
            sql_text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            outcome.parse_error = f"Could not read SQL file: {exc}"
            return outcome

        outcome.line_count = sql_text.count("\n") + 1

        # Files may contain multiple statements. sqlglot's parse() splits on `;`.
        artifacts = parse_sql_text(
            sql_text=sql_text,
            file_path=relative_path,
            line_offset=0,
            dialect=self.dialect,
            is_embedded=False,
        )
        outcome.sql_artifacts.extend(artifacts)
        return outcome


# =========================================================================
# Public helpers — also called by the embedded-SQL extractor.
# =========================================================================


def parse_sql_text(
    sql_text: str,
    file_path: str,
    line_offset: int = 0,
    dialect: str = "auto",
    is_embedded: bool = False,
    defining_component_id: str | None = None,
    execution_function: str | None = None,
) -> list[SQLArtifact]:
    """Parse a SQL string (one or more statements) into SQLArtifact records.

    Returns an empty list (with parse_error set on each artifact attempted)
    if sqlglot can't parse the text. Never raises.
    """
    try:
        import sqlglot
        from sqlglot import expressions as exp
    except ImportError:
        log.warning("sqlglot not installed — skipping SQL extraction.")
        return []

    if not sql_text or not sql_text.strip():
        return []

    # Try dialects in order until one works. We attempt the user-configured
    # dialect first; if "auto", we walk the list.
    dialects_to_try = [dialect] if dialect and dialect != "auto" else _AUTO_DIALECTS
    parsed_statements = None
    used_dialect = None
    last_error = None

    for d in dialects_to_try:
        try:
            parsed_statements = sqlglot.parse(sql_text, dialect=d or None)
            used_dialect = d or "default"
            break
        except Exception as exc:
            last_error = exc
            continue

    if parsed_statements is None:
        # Couldn't parse in any dialect — return ONE artifact with the error
        # so the failure is visible in the JSON.
        return [
            SQLArtifact(
                sql_id=sql_id(file_path, line_offset + 1, sql_text),
                sql_text=sql_text[:5000],  # cap raw text size
                is_embedded=is_embedded,
                defining_file_path=file_path,
                defining_component_id=defining_component_id,
                line_start=line_offset + 1 if line_offset >= 0 else None,
                execution_function=execution_function,
                operation=SQLOperation.UNKNOWN,
                parse_error=f"sqlglot could not parse: {last_error}",
                confidence=Confidence.low(
                    f"sqlglot rejected this SQL across all attempted dialects."
                ),
            )
        ]

    artifacts: list[SQLArtifact] = []
    for i, stmt in enumerate(parsed_statements):
        if stmt is None:
            continue
        try:
            artifact = _expression_to_artifact(
                stmt,
                file_path=file_path,
                line_offset=line_offset,
                statement_index=i,
                used_dialect=used_dialect,
                is_embedded=is_embedded,
                defining_component_id=defining_component_id,
                execution_function=execution_function,
                exp_module=exp,
            )
            artifacts.append(artifact)
        except Exception as exc:  # one bad statement shouldn't kill the rest
            log.debug("Statement %d analysis failed in %s: %s", i, file_path, exc)
            artifacts.append(
                SQLArtifact(
                    sql_id=sql_id(file_path, line_offset + i + 1, str(stmt)),
                    sql_text=str(stmt)[:5000],
                    is_embedded=is_embedded,
                    defining_file_path=file_path,
                    defining_component_id=defining_component_id,
                    line_start=line_offset + 1 if line_offset >= 0 else None,
                    execution_function=execution_function,
                    operation=SQLOperation.UNKNOWN,
                    parse_error=f"Analysis failed: {exc}",
                    confidence=Confidence.low("Could not analyze statement structure."),
                )
            )

    return artifacts


def _expression_to_artifact(
    stmt,
    file_path: str,
    line_offset: int,
    statement_index: int,
    used_dialect: str,
    is_embedded: bool,
    defining_component_id: str | None,
    execution_function: str | None,
    exp_module,
) -> SQLArtifact:
    """Convert one sqlglot Expression into our SQLArtifact schema."""
    sql_text = str(stmt)
    operation = _classify_operation(stmt)

    tables_read = _find_read_tables(stmt, exp_module, operation)
    tables_written = _find_written_tables(stmt, exp_module, operation)
    columns = _find_columns(stmt, exp_module)
    joins = _find_joins(stmt, exp_module)
    filters = _find_filters(stmt, exp_module)
    aggregations = _find_aggregations(stmt, exp_module)
    output_table = tables_written[0] if tables_written else None

    confidence_reason = (
        f"Parsed by sqlglot ({used_dialect} dialect); "
        f"{len(tables_read)} read / {len(tables_written)} written, "
        f"{len(columns)} columns."
    )

    return SQLArtifact(
        sql_id=sql_id(file_path, line_offset + statement_index + 1, sql_text),
        sql_text=sql_text[:5000],
        is_embedded=is_embedded,
        defining_file_path=file_path,
        defining_component_id=defining_component_id,
        line_start=line_offset + 1 if line_offset >= 0 else None,
        execution_function=execution_function,
        operation=operation,
        tables_read=tables_read,
        tables_written=tables_written,
        columns=columns,
        joins=joins,
        filters=filters,
        aggregations=aggregations,
        output_table=output_table,
        confidence=Confidence.high(confidence_reason),
    )


def _classify_operation(stmt) -> SQLOperation:
    """Map a top-level sqlglot expression to our enum."""
    cls_name = type(stmt).__name__
    return _OP_MAP.get(cls_name, SQLOperation.UNKNOWN)


def _find_read_tables(stmt, exp, operation: SQLOperation) -> list[str]:
    """Find tables this statement READS from (FROM, JOIN, USING)."""
    tables: list[str] = []
    seen: set[str] = set()
    for table in stmt.find_all(exp.Table):
        # If we're inside a CREATE TABLE / INSERT / DELETE / UPDATE target,
        # the first table reference is the WRITE target — skip those for "read".
        if _is_write_target(table, stmt, exp, operation):
            continue
        name = _qualified_table_name(table)
        if name and name not in seen:
            seen.add(name)
            tables.append(name)
    return tables


def _find_written_tables(stmt, exp, operation: SQLOperation) -> list[str]:
    """Find tables this statement WRITES to."""
    if operation == SQLOperation.UNKNOWN:
        return []
    tables: list[str] = []
    seen: set[str] = set()
    if operation == SQLOperation.INSERT:
        # INSERT INTO target ...
        target = stmt.this if hasattr(stmt, "this") else None
        if target is not None:
            for table in target.find_all(exp.Table) if hasattr(target, "find_all") else []:
                name = _qualified_table_name(table)
                if name and name not in seen:
                    seen.add(name)
                    tables.append(name)
            # Direct target reference
            if isinstance(target, exp.Table):
                name = _qualified_table_name(target)
                if name and name not in seen:
                    seen.add(name)
                    tables.append(name)
    elif operation == SQLOperation.UPDATE:
        # UPDATE target SET ...
        target = stmt.this if hasattr(stmt, "this") else None
        if isinstance(target, exp.Table):
            name = _qualified_table_name(target)
            if name and name not in seen:
                seen.add(name)
                tables.append(name)
    elif operation == SQLOperation.DELETE:
        # DELETE FROM target — the target is in `this`.
        target = stmt.this if hasattr(stmt, "this") else None
        if isinstance(target, exp.Table):
            name = _qualified_table_name(target)
            if name and name not in seen:
                seen.add(name)
                tables.append(name)
    elif operation == SQLOperation.CREATE:
        # CREATE TABLE x ... or CREATE TABLE x AS SELECT ...
        target = stmt.this if hasattr(stmt, "this") else None
        if target is not None:
            # CREATE wraps a Schema or Table
            for table in (
                target.find_all(exp.Table) if hasattr(target, "find_all") else []
            ):
                name = _qualified_table_name(table)
                if name and name not in seen:
                    seen.add(name)
                    tables.append(name)
                    break  # the CREATE target is the FIRST table found
    elif operation == SQLOperation.MERGE:
        target = stmt.this if hasattr(stmt, "this") else None
        if isinstance(target, exp.Table):
            name = _qualified_table_name(target)
            if name and name not in seen:
                seen.add(name)
                tables.append(name)
    return tables


def _is_write_target(table_node, stmt, exp, operation: SQLOperation) -> bool:
    """Check if a Table node is the WRITE target of the statement."""
    if operation in {SQLOperation.SELECT, SQLOperation.UNKNOWN}:
        return False
    # Walk up the parent chain. If we hit Insert/Update/Delete/Create before
    # any other table-bearing construct, this Table is the write target.
    parent = table_node.parent
    write_parent_types = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Merge)
    while parent is not None:
        if isinstance(parent, write_parent_types):
            # Confirm we're on the `this` (target) side, not a SELECT subquery.
            if getattr(parent, "this", None) is table_node:
                return True
            # Also check if we're a child of the schema/identifier inside `this`.
            top = parent.this
            if top is not None and hasattr(top, "find_all"):
                if table_node in list(top.find_all(exp.Table)):
                    return True
            return False
        parent = parent.parent
    return False


def _qualified_table_name(table_node) -> str | None:
    """Return 'db.schema.table' or 'schema.table' or 'table'."""
    name = table_node.name if hasattr(table_node, "name") else None
    if not name:
        return None
    parts: list[str] = []
    db = getattr(table_node, "db", None)
    catalog = getattr(table_node, "catalog", None)
    if catalog:
        parts.append(str(catalog))
    if db:
        parts.append(str(db))
    parts.append(str(name))
    return ".".join(p for p in parts if p)


def _find_columns(stmt, exp) -> list[str]:
    """Find referenced columns. Deduped, capped at 100."""
    cols: list[str] = []
    seen: set[str] = set()
    for col in stmt.find_all(exp.Column):
        name = col.name if hasattr(col, "name") else None
        if not name or name == "*":
            continue
        # Build qualified column name when table prefix is present.
        table = getattr(col, "table", None)
        qualified = f"{table}.{name}" if table else name
        if qualified not in seen:
            seen.add(qualified)
            cols.append(qualified)
        if len(cols) >= 100:
            break
    return cols


def _find_joins(stmt, exp) -> list[str]:
    """Each join becomes a string like 'INNER JOIN orders ON o.id = u.id'."""
    joins: list[str] = []
    for join in stmt.find_all(exp.Join):
        try:
            joins.append(str(join).strip())
        except Exception:
            continue
        if len(joins) >= 50:
            break
    return joins


def _find_filters(stmt, exp) -> list[str]:
    """Top-level WHERE clauses captured as their SQL text."""
    filters: list[str] = []
    for where in stmt.find_all(exp.Where):
        try:
            text = str(where.this) if where.this else str(where)
            filters.append(text.strip())
        except Exception:
            continue
        if len(filters) >= 50:
            break
    return filters


def _find_aggregations(stmt, exp) -> list[str]:
    """GROUP BY columns + aggregate function calls."""
    aggs: list[str] = []
    seen: set[str] = set()
    # GROUP BY entries
    for group in stmt.find_all(exp.Group):
        for child in group.expressions:
            try:
                text = str(child).strip()
                if text and text not in seen:
                    seen.add(text)
                    aggs.append(f"GROUP BY {text}")
            except Exception:
                continue
    # Aggregate function calls (COUNT, SUM, AVG, MIN, MAX, etc.)
    agg_classes = (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max)
    for agg in stmt.find_all(*agg_classes):
        try:
            text = str(agg).strip()
            if text and text not in seen:
                seen.add(text)
                aggs.append(text)
        except Exception:
            continue
        if len(aggs) >= 50:
            break
    return aggs
