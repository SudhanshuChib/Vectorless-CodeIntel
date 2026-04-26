"""Parser base class.

Each language parser produces a `ParseOutcome` containing components,
relationships, and any artifacts (SQL, notebook cells, etc.) extracted from
ONE file. Cross-file resolution happens later in extractors, not here.

Parsers must never raise on malformed input — they record the error in the
outcome and return whatever partial result they could extract (Req 9.7).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from codeintel.schema.artifacts import (
    ConfigurationArtifact,
    NotebookCell,
    SQLArtifact,
    TestArtifact,
)
from codeintel.schema.components import Component
from codeintel.schema.relationships import Relationship


@dataclass
class ParseOutcome:
    """All artifacts a parser produced for a single file."""

    components: list[Component] = field(default_factory=list)
    relationships: list[Relationship] = field(default_factory=list)
    sql_artifacts: list[SQLArtifact] = field(default_factory=list)
    config_artifacts: list[ConfigurationArtifact] = field(default_factory=list)
    notebook_cells: list[NotebookCell] = field(default_factory=list)
    tests: list[TestArtifact] = field(default_factory=list)
    file_imports: list[str] = field(default_factory=list)
    parse_error: str | None = None
    line_count: int | None = None


class BaseParser(ABC):
    """ABC for language parsers."""

    name: str = "base"

    @abstractmethod
    def parse(self, file_path: Path, relative_path: str) -> ParseOutcome:
        """Parse one file and return everything we extracted from it."""
