"""Artifact models — files, SQL, configs, data lineage, tests, entry points.

These cover Sections 8.1, 8.2, 8.5, 8.6, 8.7, 8.8, 8.10, 8.11, 10.1.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from codeintel.schema.confidence import Confidence, Evidence


class FileType(str, Enum):
    """File classification per Req 8.2.1."""

    PYTHON = "python"
    R = "r"
    JUPYTER = "jupyter"
    R_MARKDOWN = "rmarkdown"
    SQL = "sql"
    YAML = "yaml"
    JSON = "json"
    TOML = "toml"
    INI = "ini"
    ENV = "env"
    MARKDOWN = "markdown"
    TEST_PYTHON = "test_python"
    TEST_R = "test_r"
    OTHER = "other"


class FileRecord(BaseModel):
    """Metadata for one file in the repo."""

    model_config = ConfigDict(extra="forbid")

    file_id: str
    relative_path: str
    file_name: str
    extension: str
    file_type: FileType
    size_bytes: int = Field(..., ge=0)
    last_modified: datetime | None = None
    line_count: int | None = Field(default=None, ge=0)
    parsed: bool = False
    parse_error: str | None = None

    # Enriched (populated post-parse)
    summary: str | None = None
    component_ids: list[str] = Field(default_factory=list)
    imports: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class SQLOperation(str, Enum):
    SELECT = "select"
    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"
    CREATE = "create"
    DROP = "drop"
    MERGE = "merge"
    UNKNOWN = "unknown"


class SQLArtifact(BaseModel):
    """A SQL query — embedded in code or standalone .sql file (Req 8.6)."""

    model_config = ConfigDict(extra="forbid")

    sql_id: str
    sql_text: str
    is_embedded: bool = Field(
        ..., description="True if extracted from a Python/R string; False if .sql file."
    )
    defining_file_path: str
    defining_component_id: str | None = None
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    execution_function: str | None = Field(
        default=None,
        description="The function the SQL was passed to, e.g. spark.sql, dbGetQuery.",
    )

    # Parsed via sqlglot
    operation: SQLOperation = SQLOperation.UNKNOWN
    tables_read: list[str] = Field(default_factory=list)
    tables_written: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    joins: list[str] = Field(default_factory=list)
    filters: list[str] = Field(default_factory=list)
    aggregations: list[str] = Field(default_factory=list)
    output_table: str | None = None

    parse_error: str | None = None
    confidence: Confidence


class ConfigurationArtifact(BaseModel):
    """A single config key-value entry (Req 8.7.1, 8.7.2)."""

    model_config = ConfigDict(extra="forbid")

    config_id: str
    file_path: str
    key_path: str = Field(..., description="Dotted nested-key path, e.g. model.threshold.")
    value: str | int | float | bool | None | list[Any] | dict[str, Any] = None
    is_sensitive: bool = Field(
        default=False, description="True if the value was masked due to a sensitive key match."
    )
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)


class DataLineageEdge(BaseModel):
    """One step in a data lineage chain (Req 8.10.3)."""

    model_config = ConfigDict(extra="forbid")

    lineage_id: str
    source: str = Field(..., description="Source data artifact (table, file, etc.).")
    target: str = Field(..., description="Output artifact.")
    transformation_component_id: str | None = Field(
        default=None,
        description="component_id of the function/SQL that performs the transformation.",
    )
    description: str | None = None
    evidence: Evidence | None = None
    confidence: Confidence


class TestArtifact(BaseModel):
    """A test file or test function (Req 8.11.1)."""

    model_config = ConfigDict(extra="forbid")

    test_id: str
    name: str
    file_path: str
    framework: Literal["pytest", "unittest", "testthat", "doctest", "unknown"] = "unknown"
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    tested_component_ids: list[str] = Field(default_factory=list)


class EntryPointKind(str, Enum):
    """Section 8.8 entry-point signals."""

    PYTHON_MAIN = "python_main"            # if __name__ == "__main__"
    PYTHON_MAIN_FUNCTION = "python_main_function"
    PYTHON_CLI = "python_cli"               # argparse/click/typer
    FLASK_APP = "flask_app"
    FASTAPI_APP = "fastapi_app"
    STREAMLIT_APP = "streamlit_app"
    AIRFLOW_DAG = "airflow_dag"
    PREFECT_FLOW = "prefect_flow"
    DATABRICKS_NOTEBOOK = "databricks_notebook"
    R_MAIN_SCRIPT = "r_main_script"
    R_MARKDOWN_RENDER = "r_markdown_render"
    SHINY_APP = "shiny_app"
    R_SOURCE_ORCHESTRATOR = "r_source_orchestrator"
    UNKNOWN = "unknown"


class EntryPoint(BaseModel):
    """A likely starting point for execution (Req 8.8)."""

    model_config = ConfigDict(extra="forbid")

    entry_point_id: str
    file_path: str
    kind: EntryPointKind
    component_id: str | None = Field(
        default=None,
        description="The function/app component this entry point invokes, when known.",
    )
    description: str | None = None
    confidence: Confidence


class NotebookCell(BaseModel):
    """A single cell in a Jupyter or R Markdown notebook (Req 8.5)."""

    model_config = ConfigDict(extra="forbid")

    cell_id: str
    notebook_path: str
    cell_index: int = Field(..., ge=0, description="Position in the file (storage order).")
    cell_type: Literal["code", "markdown", "raw"]
    language: str | None = Field(
        default=None, description="Cell-level language: python, r, sql, md, etc."
    )
    source: str
    execution_count: int | None = Field(
        default=None,
        description="Stored separately so we don't conflate execution order with storage order.",
    )
    magics: list[str] = Field(default_factory=list)
    component_ids: list[str] = Field(
        default_factory=list,
        description="Components defined inside this cell.",
    )
