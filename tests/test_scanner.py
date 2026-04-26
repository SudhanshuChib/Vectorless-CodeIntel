"""Tests for the repository scanner and file classifier."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from codeintel.scanner import (
    RepositoryScanner,
    ScanResult,
    build_repository_structure,
    classify,
)
from codeintel.scanner.repo_scanner import build_repository_structure as _build_struct
from codeintel.schema import FileType
from codeintel.utils.ignore import IgnoreMatcher

FIXTURE = Path(__file__).resolve().parent / "fixtures/sample_python_project"


class TestScanner:
    def test_walks_fixture_project(self):
        ignore = IgnoreMatcher(["__pycache__/", "*.pyc"])
        scanner = RepositoryScanner(ignore, max_file_bytes=10_000_000)
        results = list(scanner.scan(FIXTURE))
        rels = sorted(r.relative_path for r in results)
        assert "main.py" in rels
        assert "src/utils.py" in rels
        assert "tests/test_utils.py" in rels
        assert all("__pycache__" not in r for r in rels)

    def test_oversize_files_skipped(self, tmp_path: Path):
        # 1 MB file
        big = tmp_path / "big.py"
        big.write_text("x = 1\n" * 200_000)
        small = tmp_path / "small.py"
        small.write_text("y = 1\n")
        ignore = IgnoreMatcher([])
        scanner = RepositoryScanner(ignore, max_file_bytes=1000)
        rels = sorted(r.relative_path for r in scanner.scan(tmp_path))
        assert "small.py" in rels
        assert "big.py" not in rels

    def test_invalid_root_raises(self, tmp_path: Path):
        bad = tmp_path / "does_not_exist"
        ignore = IgnoreMatcher([])
        scanner = RepositoryScanner(ignore, max_file_bytes=1000)
        with pytest.raises(ValueError):
            list(scanner.scan(bad))

    def test_directory_pruning(self, tmp_path: Path):
        # Putting a file under .venv/ should NOT be visited.
        (tmp_path / ".venv").mkdir()
        (tmp_path / ".venv" / "x.py").write_text("# ignored\n")
        (tmp_path / "kept.py").write_text("# kept\n")
        ignore = IgnoreMatcher([".venv/"])
        scanner = RepositoryScanner(ignore, max_file_bytes=10_000)
        rels = sorted(r.relative_path for r in scanner.scan(tmp_path))
        assert rels == ["kept.py"]


class TestClassifier:
    def _make_scan(self, name: str, rel: str = None) -> ScanResult:
        from datetime import datetime, timezone
        rel = rel or name
        return ScanResult(
            absolute_path=Path("/tmp") / name,
            relative_path=rel,
            file_name=name,
            extension=Path(name).suffix.lower(),
            size_bytes=10,
            last_modified=datetime.now(timezone.utc),
        )

    def test_python_file(self):
        assert classify(self._make_scan("util.py")) == FileType.PYTHON

    def test_python_test_by_prefix(self):
        assert classify(self._make_scan("test_x.py")) == FileType.TEST_PYTHON

    def test_python_test_by_suffix(self):
        assert classify(self._make_scan("foo_test.py")) == FileType.TEST_PYTHON

    def test_python_test_by_directory(self):
        assert classify(self._make_scan("regular.py", "tests/regular.py")) == FileType.TEST_PYTHON

    def test_r_file(self):
        s = self._make_scan("clean.R")
        # Path("clean.R").suffix is ".R"; classifier lowercases.
        s2 = ScanResult(
            absolute_path=s.absolute_path,
            relative_path=s.relative_path,
            file_name=s.file_name,
            extension=".r",  # already lowercased by scanner
            size_bytes=s.size_bytes,
            last_modified=s.last_modified,
        )
        assert classify(s2) == FileType.R

    def test_r_test_testthat(self):
        s = self._make_scan("test-clean.R", "tests/testthat/test-clean.R")
        s2 = ScanResult(
            absolute_path=s.absolute_path,
            relative_path=s.relative_path,
            file_name=s.file_name,
            extension=".r",
            size_bytes=s.size_bytes,
            last_modified=s.last_modified,
        )
        assert classify(s2) == FileType.TEST_R

    def test_yaml(self):
        assert classify(self._make_scan("config.yaml")) == FileType.YAML
        assert classify(self._make_scan("config.yml")) == FileType.YAML

    def test_env_file(self):
        s = self._make_scan(".env")
        # .env has no suffix per Path semantics
        s2 = ScanResult(
            absolute_path=s.absolute_path,
            relative_path=s.relative_path,
            file_name=".env",
            extension="",
            size_bytes=s.size_bytes,
            last_modified=s.last_modified,
        )
        assert classify(s2) == FileType.ENV

    def test_unknown_extension(self):
        assert classify(self._make_scan("readme.foobar")) == FileType.OTHER


class TestRepoStructure:
    def test_nested_tree_built_correctly(self, tmp_path: Path):
        files = [
            ("main.py", FileType.PYTHON, 100, "file_main"),
            ("src/data.py", FileType.PYTHON, 200, "file_data"),
            ("src/utils/helpers.py", FileType.PYTHON, 50, "file_helpers"),
        ]
        struct = _build_struct(tmp_path, files)
        assert "main.py" in struct.tree
        assert struct.tree["main.py"]["file_id"] == "file_main"
        assert "src" in struct.tree
        assert "data.py" in struct.tree["src"]
        assert "utils" in struct.tree["src"]
        assert "helpers.py" in struct.tree["src"]["utils"]
