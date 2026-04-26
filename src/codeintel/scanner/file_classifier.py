"""File classifier.

Maps a `ScanResult` to a `FileType`, applying the test-file naming conventions
called out in Req 8.2.1 (test_*.py, *_test.py, tests/, R testthat).
"""

from __future__ import annotations

from codeintel.scanner.repo_scanner import ScanResult
from codeintel.schema.artifacts import FileType

_BY_EXTENSION: dict[str, FileType] = {
    ".py": FileType.PYTHON,
    ".pyi": FileType.PYTHON,
    ".r": FileType.R,
    ".ipynb": FileType.JUPYTER,
    ".rmd": FileType.R_MARKDOWN,
    ".sql": FileType.SQL,
    ".yaml": FileType.YAML,
    ".yml": FileType.YAML,
    ".json": FileType.JSON,
    ".toml": FileType.TOML,
    ".ini": FileType.INI,
    ".cfg": FileType.INI,
    ".env": FileType.ENV,
    ".md": FileType.MARKDOWN,
}

# Filenames (lowercase) that should always be treated as ENV files.
_ENV_NAMES = {".env", ".env.local", ".env.example", ".env.dev", ".env.prod"}


def classify(scan: ScanResult) -> FileType:
    """Return the FileType for a scanned file.

    Test detection precedes language detection so that a file at
    `tests/test_x.py` is classified TEST_PYTHON, not PYTHON.
    """
    rel = scan.relative_path.lower().replace("\\", "/")
    name = scan.file_name.lower()

    # Env files often have no extension or use special names.
    if name in _ENV_NAMES or scan.extension == ".env":
        return FileType.ENV

    # Test detection — Req 8.2.1.
    if _looks_like_python_test(name, rel):
        return FileType.TEST_PYTHON
    if _looks_like_r_test(name, rel):
        return FileType.TEST_R

    return _BY_EXTENSION.get(scan.extension, FileType.OTHER)


def _looks_like_python_test(name: str, rel: str) -> bool:
    if not (name.endswith(".py") or name.endswith(".pyi")):
        return False
    if name.startswith("test_") or name.endswith("_test.py"):
        return True
    return "/tests/" in rel or rel.startswith("tests/")


def _looks_like_r_test(name: str, rel: str) -> bool:
    if name.endswith(".r"):
        # testthat convention: tests/testthat/test-*.R
        if "tests/testthat/" in rel and name.startswith("test-"):
            return True
        if name.startswith("test_") or name.startswith("test-"):
            return True
    return False
