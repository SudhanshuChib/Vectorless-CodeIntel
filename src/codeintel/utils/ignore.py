"""Gitignore-style path matching.

Uses `pathspec` so we get the same semantics users already know from .gitignore.
Patterns from the config's `scanner.ignore_patterns` are combined with any
patterns we discover from a `.gitignore` at the project root.
"""

from __future__ import annotations

from pathlib import Path

import pathspec


class IgnoreMatcher:
    """Match repo-relative paths against a set of gitignore-style patterns."""

    def __init__(self, patterns: list[str]) -> None:
        self._spec = pathspec.PathSpec.from_lines("gitwildmatch", patterns)

    @classmethod
    def from_config_and_root(
        cls,
        patterns: list[str],
        project_root: Path,
        respect_gitignore: bool = True,
    ) -> IgnoreMatcher:
        all_patterns = list(patterns)
        if respect_gitignore:
            gi = project_root / ".gitignore"
            if gi.is_file():
                try:
                    all_patterns.extend(
                        line.strip()
                        for line in gi.read_text(encoding="utf-8", errors="ignore").splitlines()
                        if line.strip() and not line.lstrip().startswith("#")
                    )
                except OSError:
                    pass
        return cls(all_patterns)

    def is_ignored(self, relative_path: str) -> bool:
        # Normalize separators for pathspec.
        return self._spec.match_file(relative_path.replace("\\", "/"))
