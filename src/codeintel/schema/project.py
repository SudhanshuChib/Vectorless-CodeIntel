"""Top-level project models.

`CodeIntelligence` is the root JSON object — the exact shape mandated by
Section 10. It must contain every section listed there, even if empty.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from codeintel.schema.artifacts import (
    ConfigurationArtifact,
    DataLineageEdge,
    EntryPoint,
    FileRecord,
    NotebookCell,
    SQLArtifact,
    TestArtifact,
)
from codeintel.schema.components import Component, Language
from codeintel.schema.relationships import Relationship


class ProjectMetadata(BaseModel):
    """Top-level project info (part of Section 10 root)."""

    model_config = ConfigDict(extra="forbid")

    project_name: str
    root_path: str = Field(..., description="Absolute path used when indexing.")
    primary_languages: list[Language] = Field(default_factory=list)
    frameworks_detected: list[str] = Field(default_factory=list)
    indexed_at: datetime = Field(default_factory=datetime.utcnow)
    indexer_version: str = "0.1.0"


class RepositoryStructure(BaseModel):
    """Hierarchical folder/file map (Req 8.1.2)."""

    model_config = ConfigDict(extra="forbid")

    root: str
    tree: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Nested dict where keys are folder/file names. Folders map to a dict; "
            "files map to a small leaf dict with file_id, file_type, size_bytes."
        ),
    )


class ProjectSummary(BaseModel):
    """Project-level summary (Req 8.13.3)."""

    model_config = ConfigDict(extra="forbid")

    purpose: str | None = None
    project_type: str | None = None
    major_modules: list[str] = Field(default_factory=list)
    execution_flow: str | None = None
    data_flow: str | None = None
    important_outputs: list[str] = Field(default_factory=list)
    risks_and_limitations: list[str] = Field(default_factory=list)


class SummariesBlock(BaseModel):
    """Container for all summary levels (Req 8.13)."""

    model_config = ConfigDict(extra="forbid")

    project: ProjectSummary = Field(default_factory=ProjectSummary)
    file_summaries: dict[str, str] = Field(
        default_factory=dict, description="Map of file_id -> summary."
    )
    component_summaries: dict[str, str] = Field(
        default_factory=dict, description="Map of component_id -> summary."
    )


class ParsingError(BaseModel):
    """A non-fatal parse failure (Req 9.7)."""

    model_config = ConfigDict(extra="forbid")

    file_path: str
    error: str
    parser: str


class IndexMetadata(BaseModel):
    """Indexer-side metadata (Req 9.7 errors live here)."""

    model_config = ConfigDict(extra="forbid")

    started_at: datetime
    finished_at: datetime | None = None
    files_scanned: int = 0
    files_parsed: int = 0
    files_skipped: int = 0
    components_extracted: int = 0
    relationships_extracted: int = 0
    parsing_errors: list[ParsingError] = Field(default_factory=list)
    config_used: dict[str, Any] = Field(default_factory=dict)


class CodeIntelligence(BaseModel):
    """The root JSON document. The shape is dictated by Section 10."""

    model_config = ConfigDict(extra="forbid")

    project_metadata: ProjectMetadata
    repository_structure: RepositoryStructure
    entry_points: list[EntryPoint] = Field(default_factory=list)
    files: list[FileRecord] = Field(default_factory=list)
    components: list[Component] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)
    data_lineage: list[DataLineageEdge] = Field(default_factory=list)
    sql_artifacts: list[SQLArtifact] = Field(default_factory=list)
    configuration_artifacts: list[ConfigurationArtifact] = Field(default_factory=list)
    runtime_artifacts: list[NotebookCell] = Field(
        default_factory=list,
        description="Notebook cells live here (Section 10 'runtime_artifacts').",
    )
    tests: list[TestArtifact] = Field(default_factory=list)
    summaries: SummariesBlock = Field(default_factory=SummariesBlock)
    index_metadata: IndexMetadata
