"""Repository scanner.

Walks a project root, applying gitignore-style filters, and yields one
`ScanResult` per surviving file. Also produces a hierarchical
`RepositoryStructure` tree (Req 8.1.2).

Failures on individual files (permission, missing) are logged but never abort
the walk (Req 9.7).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from codeintel.schema.artifacts import FileType
from codeintel.schema.project import RepositoryStructure
from codeintel.utils.ignore import IgnoreMatcher
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class ScanResult:
    """Per-file outcome of the scan."""

    absolute_path: Path
    relative_path: str
    file_name: str
    extension: str
    size_bytes: int
    last_modified: datetime | None


class RepositoryScanner:
    """Walk a directory and yield surviving files."""

    def __init__(
        self,
        ignore_matcher: IgnoreMatcher,
        max_file_bytes: int,
    ) -> None:
        self._ignore = ignore_matcher
        self._max_file_bytes = max_file_bytes

    def scan(self, root: Path) -> Iterator[ScanResult]:
        if not root.is_dir():
            raise ValueError(f"Root path is not a directory: {root}")
        root = root.resolve()
        for path in self._walk(root):
            try:
                rel = path.relative_to(root).as_posix()
            except ValueError:
                continue
            if self._ignore.is_ignored(rel):
                continue
            try:
                stat = path.stat()
            except OSError as exc:
                log.warning("Could not stat %s: %s", rel, exc)
                continue
            if stat.st_size > self._max_file_bytes:
                log.info(
                    "Skipping oversized file (%d bytes > %d): %s",
                    stat.st_size,
                    self._max_file_bytes,
                    rel,
                )
                continue
            yield ScanResult(
                absolute_path=path,
                relative_path=rel,
                file_name=path.name,
                extension=path.suffix.lower(),
                size_bytes=stat.st_size,
                last_modified=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
            )

    def _walk(self, root: Path) -> Iterator[Path]:
        """Depth-first walk that prunes ignored *directories* early.

        Pruning at the directory level matters for performance — a venv with
        thousands of files should never be visited at all.
        """
        stack: list[Path] = [root]
        while stack:
            current = stack.pop()
            try:
                entries = list(current.iterdir())
            except (OSError, PermissionError) as exc:
                log.warning("Cannot list %s: %s", current, exc)
                continue
            for entry in entries:
                # Test directory ignores with a trailing slash so patterns
                # like ".venv/" work as expected.
                try:
                    rel = entry.relative_to(root).as_posix()
                except ValueError:
                    continue
                if entry.is_dir():
                    if self._ignore.is_ignored(rel + "/"):
                        continue
                    stack.append(entry)
                elif entry.is_file():
                    yield entry


def build_repository_structure(
    root: Path,
    files: list[tuple[str, FileType, int, str]],
) -> RepositoryStructure:
    """Build the nested-dict tree (Req 8.1.2) from a list of (rel_path, type, size, file_id)."""
    tree: dict = {}
    for rel_path, file_type, size_bytes, fid in files:
        parts = rel_path.split("/")
        cursor = tree
        for part in parts[:-1]:
            cursor = cursor.setdefault(part, {})
        cursor[parts[-1]] = {
            "file_id": fid,
            "file_type": file_type.value,
            "size_bytes": size_bytes,
        }
    return RepositoryStructure(root=str(root), tree=tree)
