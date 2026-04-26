"""Repository scanning and file classification (Section 8.1, 8.2)."""

from codeintel.scanner.file_classifier import classify
from codeintel.scanner.repo_scanner import (
    RepositoryScanner,
    ScanResult,
    build_repository_structure,
)

__all__ = ["RepositoryScanner", "ScanResult", "build_repository_structure", "classify"]
