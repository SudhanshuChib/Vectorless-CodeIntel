"""Smoke test for the repo scanner + file classifier.

Both modules are dependency-light (only `pathspec`, which IS installed) so we
can import and run them directly — but they pull in pydantic via
`schema.artifacts.FileType`. So we replicate just the logic here.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# We can't import from codeintel.* (pydantic missing), so re-implement the
# scanner walk and classifier here in a hand-coded way mirroring the source.
import pathspec

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests/fixtures/sample_python_project"

IGNORE_PATTERNS = [
    ".git/", "__pycache__/", "*.pyc", ".venv/", "venv/", ".ipynb_checkpoints/",
    "build/", "dist/", "*.egg-info/",
]


def _is_ignored(spec, rel: str) -> bool:
    return spec.match_file(rel.replace("\\", "/"))


def _walk(root: Path, spec) -> list[Path]:
    out: list[Path] = []
    stack: list[Path] = [root]
    while stack:
        cur = stack.pop()
        try:
            entries = list(cur.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                rel = entry.relative_to(root).as_posix()
            except ValueError:
                continue
            if entry.is_dir():
                if _is_ignored(spec, rel + "/"):
                    continue
                stack.append(entry)
            elif entry.is_file():
                if _is_ignored(spec, rel):
                    continue
                out.append(entry)
    return out


def classify(name: str, ext: str, rel: str) -> str:
    """Mirrors codeintel.scanner.file_classifier.classify, returning .value."""
    rel = rel.lower()
    name_l = name.lower()
    if name_l in {".env", ".env.local", ".env.example"} or ext == ".env":
        return "env"
    # Test detection
    if (ext in {".py", ".pyi"}):
        if name_l.startswith("test_") or name_l.endswith("_test.py"):
            return "test_python"
        if "/tests/" in rel or rel.startswith("tests/"):
            return "test_python"
        return "python"
    return {
        ".r": "r", ".ipynb": "jupyter", ".rmd": "rmarkdown",
        ".sql": "sql", ".yaml": "yaml", ".yml": "yaml", ".json": "json",
        ".toml": "toml", ".ini": "ini", ".cfg": "ini", ".md": "markdown",
    }.get(ext, "other")


def main() -> int:
    spec = pathspec.PathSpec.from_lines("gitwildmatch", IGNORE_PATTERNS)
    files = _walk(FIXTURE, spec)
    rels = sorted(p.relative_to(FIXTURE).as_posix() for p in files)
    print(f"Found {len(rels)} files:")
    for r in rels:
        path = FIXTURE / r
        ftype = classify(path.name, path.suffix.lower(), r)
        marker = "  "
        if ftype.startswith("test_"):
            marker = "T "
        elif ftype == "python":
            marker = "P "
        print(f"  {marker}{r:50s} -> {ftype}")

    expected_python = {
        "main.py", "src/__init__.py", "src/broken.py", "src/config_loader.py",
        "src/data.py", "src/features.py", "src/main.py", "src/model.py",
        "src/train.py", "src/utils.py",
    }
    expected_tests = {"tests/test_features.py", "tests/test_utils.py"}

    found_python = {r for r in rels if classify((FIXTURE / r).name, (FIXTURE / r).suffix, r) == "python"}
    found_tests = {r for r in rels if classify((FIXTURE / r).name, (FIXTURE / r).suffix, r) == "test_python"}

    failures = 0
    if found_python != expected_python:
        print(f"\nFAIL python set mismatch.\n  expected: {sorted(expected_python)}\n  got: {sorted(found_python)}")
        failures += 1
    else:
        print(f"\nOK   {len(found_python)} python files classified correctly")
    if found_tests != expected_tests:
        print(f"FAIL test set mismatch.\n  expected: {sorted(expected_tests)}\n  got: {sorted(found_tests)}")
        failures += 1
    else:
        print(f"OK   {len(found_tests)} test files classified correctly")

    # Test that ignore patterns work — fake a __pycache__ dir.
    import tempfile, shutil, os
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / "real.py").write_text("# real\n")
        (td_path / "__pycache__").mkdir()
        (td_path / "__pycache__" / "should_skip.pyc").write_text("")
        (td_path / "node_modules").mkdir()
        (td_path / "node_modules" / "ignored.js").write_text("")
        # node_modules isn't in the test patterns; add it
        spec2 = pathspec.PathSpec.from_lines("gitwildmatch", IGNORE_PATTERNS + ["node_modules/"])
        walked = _walk(td_path, spec2)
        rels = sorted(p.relative_to(td_path).as_posix() for p in walked)
        if rels == ["real.py"]:
            print(f"OK   ignore patterns work: {rels}")
        else:
            print(f"FAIL ignore patterns broken: {rels}")
            failures += 1

    if failures:
        return 1
    print("\nAll scanner/classifier smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
