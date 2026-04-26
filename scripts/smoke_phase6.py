"""Phase 6 smoke tests — verify the fixture projects are well-formed.

These check structural properties without needing pydantic / sqlglot:
  - Python fixtures parse cleanly with stdlib ast
  - R fixtures contain expected function-definition patterns
  - SQL files parse cleanly (text-level checks)
  - Config files parse with PyYAML / json / configparser
  - .ipynb is valid JSON with the expected nbformat structure
  - .Rmd contains code chunks with the expected language tags
"""
from __future__ import annotations

import ast
import configparser
import json
import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests/fixtures"
PY_FIXTURE = FIXTURES / "sample_python_project"
R_FIXTURE = FIXTURES / "sample_r_project"
MIXED_FIXTURE = FIXTURES / "sample_mixed_project"


def main() -> int:
    failures = 0

    # ---------------- Python fixture ----------------
    py_files = list(PY_FIXTURE.rglob("*.py"))
    if len(py_files) >= 5:
        print(f"OK   sample_python_project has {len(py_files)} .py files")
    else:
        print(f"FAIL sample_python_project: only {len(py_files)} .py files")
        failures += 1

    # All non-broken Python files should parse.
    for py in py_files:
        if "broken" in py.name:
            continue
        try:
            ast.parse(py.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            print(f"FAIL {py.relative_to(PY_FIXTURE)} has syntax error: {exc}")
            failures += 1
    if failures == 0:
        print(f"OK   all non-broken Python fixtures parse with stdlib ast")

    # broken.py SHOULD fail to parse — that's its purpose.
    broken = PY_FIXTURE / "src/broken.py"
    if broken.is_file():
        try:
            ast.parse(broken.read_text(encoding="utf-8"))
            print(f"FAIL broken.py parsed cleanly — it's supposed to be broken")
            failures += 1
        except SyntaxError:
            print(f"OK   broken.py raises SyntaxError as expected")
    else:
        print("FAIL broken.py is missing")
        failures += 1

    # ---------------- R fixture ----------------
    r_files = list(R_FIXTURE.rglob("*.R"))
    if len(r_files) >= 4:  # main.R + utils.R + model.R + test-utils.R
        print(f"OK   sample_r_project has {len(r_files)} .R files")
    else:
        print(f"FAIL sample_r_project: only {len(r_files)} .R files")
        failures += 1

    # Check for function-definition patterns.
    fn_def_re = re.compile(r"\b\w+\s*<-\s*function\s*\(")
    total_fns = 0
    for rf in r_files:
        text = rf.read_text(encoding="utf-8")
        matches = fn_def_re.findall(text)
        total_fns += len(matches)
    if total_fns >= 5:
        print(f"OK   R fixtures contain {total_fns} function definitions")
    else:
        print(f"FAIL too few R function definitions: {total_fns}")
        failures += 1

    # library() calls
    lib_re = re.compile(r"\blibrary\s*\(\s*(\w+)")
    libs = set()
    for rf in r_files:
        text = rf.read_text(encoding="utf-8")
        for m in lib_re.finditer(text):
            libs.add(m.group(1))
    if "dplyr" in libs and "DBI" in libs:
        print(f"OK   R fixtures import expected libraries: {sorted(libs)}")
    else:
        print(f"FAIL R fixtures missing expected libraries: {sorted(libs)}")
        failures += 1

    # testthat file present
    test_dir = R_FIXTURE / "tests/testthat"
    test_files = list(test_dir.glob("test-*.R")) if test_dir.is_dir() else []
    if test_files:
        print(f"OK   testthat directory present with {len(test_files)} test files")
    else:
        print("FAIL no testthat tests found")
        failures += 1

    # ---------------- Mixed fixture ----------------
    # Python files
    mixed_py = list(MIXED_FIXTURE.rglob("*.py"))
    if len(mixed_py) >= 3:
        print(f"OK   sample_mixed_project has {len(mixed_py)} .py files")
    else:
        print(f"FAIL mixed: only {len(mixed_py)} .py files")
        failures += 1
    for py in mixed_py:
        try:
            ast.parse(py.read_text(encoding="utf-8"))
        except SyntaxError as e:
            print(f"FAIL {py.relative_to(MIXED_FIXTURE)} syntax: {e}")
            failures += 1

    # SQL file
    sql_files = list((MIXED_FIXTURE / "sql").glob("*.sql")) if (MIXED_FIXTURE / "sql").is_dir() else []
    if sql_files:
        text = sql_files[0].read_text(encoding="utf-8")
        if "CREATE TABLE" in text.upper() and "INSERT INTO" in text.upper():
            print(f"OK   mixed/sql has expected statements")
        else:
            print(f"FAIL sql file missing expected statements")
            failures += 1
    else:
        print("FAIL no SQL file in mixed fixture")
        failures += 1

    # YAML config
    yaml_path = MIXED_FIXTURE / "configs/pipeline.yaml"
    if yaml_path.is_file():
        try:
            data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            keys = set(data.keys()) if isinstance(data, dict) else set()
            if "database" in keys and "features" in keys:
                print(f"OK   pipeline.yaml has expected top-level keys: {sorted(keys)}")
            else:
                print(f"FAIL pipeline.yaml keys: {sorted(keys)}")
                failures += 1
        except yaml.YAMLError as e:
            print(f"FAIL pipeline.yaml not valid YAML: {e}")
            failures += 1
    else:
        print("FAIL pipeline.yaml missing")
        failures += 1

    # .env
    env_path = MIXED_FIXTURE / ".env.example"
    if env_path.is_file():
        text = env_path.read_text(encoding="utf-8")
        if "DB_PASSWORD" in text and "SLACK_TOKEN" in text:
            print("OK   .env.example contains sensitive-looking keys (for masking test)")
        else:
            print("FAIL .env.example missing expected keys")
            failures += 1

    # Notebook is valid JSON with cells
    nb_path = MIXED_FIXTURE / "notebooks/exploration.ipynb"
    if nb_path.is_file():
        try:
            doc = json.loads(nb_path.read_text(encoding="utf-8"))
            if doc.get("nbformat") and len(doc.get("cells", [])) >= 2:
                cell_types = [c.get("cell_type") for c in doc["cells"]]
                print(f"OK   exploration.ipynb has cells: {cell_types}")
            else:
                print("FAIL .ipynb structure invalid")
                failures += 1
        except json.JSONDecodeError as e:
            print(f"FAIL .ipynb not valid JSON: {e}")
            failures += 1
    else:
        print("FAIL exploration.ipynb missing")
        failures += 1

    # .Rmd has code chunks
    rmd_path = MIXED_FIXTURE / "notebooks/weekly_report.Rmd"
    if rmd_path.is_file():
        text = rmd_path.read_text(encoding="utf-8")
        chunks = re.findall(r"```\{(\w+)", text)
        if len(chunks) >= 2:
            print(f"OK   weekly_report.Rmd has {len(chunks)} chunks: {chunks}")
        else:
            print(f"FAIL weekly_report.Rmd has too few chunks: {chunks}")
            failures += 1
    else:
        print("FAIL weekly_report.Rmd missing")
        failures += 1

    # ---------------- CI config exists ----------------
    ci_path = REPO / ".github/workflows/ci.yml"
    if ci_path.is_file():
        try:
            ci = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
            jobs = ci.get("jobs", {})
            if "smoke-tests" in jobs and "full-tests" in jobs:
                print(f"OK   CI config has smoke-tests and full-tests jobs")
            else:
                print(f"FAIL CI jobs: {list(jobs.keys())}")
                failures += 1
        except yaml.YAMLError as e:
            print(f"FAIL CI YAML invalid: {e}")
            failures += 1
    else:
        print("FAIL no CI config")
        failures += 1

    # ---------------- Docs exist ----------------
    for doc in ["README.md", "CONTRIBUTING.md", "EXAMPLES.md"]:
        if (REPO / doc).is_file():
            print(f"OK   {doc} exists")
        else:
            print(f"FAIL {doc} missing")
            failures += 1

    if failures:
        print(f"\n{failures} Phase 6 smoke tests failed.")
        return 1
    print("\nAll Phase 6 smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
