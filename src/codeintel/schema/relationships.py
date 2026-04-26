"""Relationship model.

Per Section 8.9, relationships are directed edges between any two
components or artifacts. Each carries evidence and a confidence score so
downstream consumers can filter by certainty (Req 8.9.2, 8.9.3).
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from codeintel.schema.confidence import Confidence, Evidence


class RelationshipType(str, Enum):
    """The relationship vocabulary listed in Req 8.9.1."""

    DEFINES = "defines"
    CONTAINS = "contains"
    IMPORTS = "imports"
    CALLS = "calls"
    INHERITS_FROM = "inherits_from"
    INSTANTIATES = "instantiates"
    USES_VARIABLE = "uses_variable"
    SETS_VARIABLE = "sets_variable"
    READS_FROM = "reads_from"
    WRITES_TO = "writes_to"
    DEPENDS_ON = "depends_on"
    DEPENDS_ON_OUTPUT_OF = "depends_on_output_of"
    USES_CONFIG_KEY = "uses_config_key"
    EXECUTES_SQL = "executes_sql"
    TESTS = "tests"
    VALIDATES = "validates"
    GENERATES = "generates"
    RENDERS = "renders"
    SCHEDULED_BY = "scheduled_by"
    TRIGGERED_BY = "triggered_by"


class Relationship(BaseModel):
    """A directed edge in the code intelligence graph."""

    model_config = ConfigDict(extra="forbid")

    relationship_id: str
    source_id: str = Field(..., description="component_id, file_id, or artifact id of source.")
    target_id: str = Field(..., description="ID of target. May be unresolved (see is_resolved).")
    relationship_type: RelationshipType
    description: str | None = None
    evidence: Evidence | None = None
    confidence: Confidence

    # --- Resolution metadata ---
    is_resolved: bool = Field(
        default=True,
        description="False when target_id refers to an unresolved name "
        "(e.g. cross-file call we couldn't pin down). UI/retrieval should "
        "treat unresolved edges as hints rather than facts.",
    )
    unresolved_target_name: str | None = Field(
        default=None,
        description="If unresolved, the raw name we tried to resolve.",
    )
