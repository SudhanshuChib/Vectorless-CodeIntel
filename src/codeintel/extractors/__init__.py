"""Cross-file extractors run after all parsers (Section 8.9, 8.10, 8.11)."""

from codeintel.extractors.embedded_sql_extractor import EmbeddedSQLExtractor
from codeintel.extractors.entry_point_detector import EntryPointDetector
from codeintel.extractors.lineage_builder import LineageBuilder
from codeintel.extractors.relationship_extractor import RelationshipExtractor
from codeintel.extractors.test_linker import TestLinker

__all__ = [
    "EmbeddedSQLExtractor",
    "EntryPointDetector",
    "LineageBuilder",
    "RelationshipExtractor",
    "TestLinker",
]
