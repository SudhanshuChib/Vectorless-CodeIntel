"""Pydantic schema for the code intelligence layer.

This package is the single source of truth for the JSON output. Every parser,
extractor, and serialization step must produce/consume these models. JSON is
emitted only via `CodeIntelligence.model_dump_json(...)` to guarantee schema
compliance (Req 8.12.1 - 8.12.3, Section 10).
"""

from codeintel.schema.confidence import Confidence, ConfidenceLevel, Evidence
from codeintel.schema.components import (
    ClassComponent,
    Component,
    ComponentType,
    FunctionComponent,
    Language,
    MethodComponent,
    Parameter,
    ReturnInfo,
    VariableComponent,
)
from codeintel.schema.relationships import Relationship, RelationshipType
from codeintel.schema.artifacts import (
    ConfigurationArtifact,
    DataLineageEdge,
    EntryPoint,
    EntryPointKind,
    FileRecord,
    FileType,
    NotebookCell,
    SQLArtifact,
    SQLOperation,
    TestArtifact,
)
from codeintel.schema.project import (
    CodeIntelligence,
    IndexMetadata,
    ParsingError,
    ProjectMetadata,
    ProjectSummary,
    RepositoryStructure,
    SummariesBlock,
)

__all__ = [
    # confidence
    "Confidence",
    "ConfidenceLevel",
    "Evidence",
    # components
    "ClassComponent",
    "Component",
    "ComponentType",
    "FunctionComponent",
    "Language",
    "MethodComponent",
    "Parameter",
    "ReturnInfo",
    "VariableComponent",
    # relationships
    "Relationship",
    "RelationshipType",
    # artifacts
    "ConfigurationArtifact",
    "DataLineageEdge",
    "EntryPoint",
    "EntryPointKind",
    "FileRecord",
    "FileType",
    "NotebookCell",
    "SQLArtifact",
    "SQLOperation",
    "TestArtifact",
    # project
    "CodeIntelligence",
    "IndexMetadata",
    "ParsingError",
    "ProjectMetadata",
    "ProjectSummary",
    "RepositoryStructure",
    "SummariesBlock",
]
