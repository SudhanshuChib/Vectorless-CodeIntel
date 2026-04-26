"""Confidence and evidence models.

Every inferred fact (relationships, summaries, lineage edges, cross-file calls)
must carry a Confidence object. Directly extracted syntactic facts use HIGH;
static-pattern inferences use MEDIUM; weak heuristics use LOW.

Per Req 8.9.3 and Section 17 (risk: false lineage / dynamic code).
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class ConfidenceLevel(str, Enum):
    """Three-level scale required by Req 8.9.3."""

    HIGH = "high"      # directly extracted from syntax
    MEDIUM = "medium"  # inferred from static code patterns
    LOW = "low"        # uncertain or weak signal


class Evidence(BaseModel):
    """Pointer back to the source that supports a fact (Req 8.9.2, 9.3).

    At minimum a file_path is required; line numbers and snippets strengthen
    the evidence. `extra` carries parser-specific context (e.g. notebook cell
    id, sqlglot AST node type).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    file_path: str = Field(..., description="Repo-relative path to the source file.")
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    snippet: str | None = Field(
        default=None,
        description="Short code excerpt that supports the fact. Truncated.",
    )
    notebook_cell_id: str | None = None
    extra: dict[str, str] = Field(default_factory=dict)


class Confidence(BaseModel):
    """A confidence level plus optional reasoning and evidence."""

    model_config = ConfigDict(extra="forbid")

    level: ConfidenceLevel
    reason: str | None = Field(
        default=None,
        description="Short human-readable explanation of why this level was assigned.",
    )
    evidence: list[Evidence] = Field(default_factory=list)

    @classmethod
    def high(cls, reason: str | None = None, evidence: list[Evidence] | None = None) -> Confidence:
        return cls(level=ConfidenceLevel.HIGH, reason=reason, evidence=evidence or [])

    @classmethod
    def medium(cls, reason: str | None = None, evidence: list[Evidence] | None = None) -> Confidence:
        return cls(level=ConfidenceLevel.MEDIUM, reason=reason, evidence=evidence or [])

    @classmethod
    def low(cls, reason: str | None = None, evidence: list[Evidence] | None = None) -> Confidence:
        return cls(level=ConfidenceLevel.LOW, reason=reason, evidence=evidence or [])
