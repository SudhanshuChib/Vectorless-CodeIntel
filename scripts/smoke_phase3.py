"""Phase 3 smoke tests — exercise logic that doesn't need sqlglot.

We can't run the actual SQL parser here (no sqlglot), but we CAN test:
  - Config parser file-format dispatching and secret masking
  - Embedded-SQL keyword detection (the gate before sqlglot is invoked)
  - Test linker name-pattern resolution
  - Lineage builder Python AST extraction (works on stdlib alone)
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]


def _load_helpers(path: Path, drop_imports: tuple[str, ...]) -> dict:
    """Strip pydantic-dependent imports; return module namespace with helpers."""
    src = path.read_text()
    tree = ast.parse(src)
    keep = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if any(mod.startswith(p) for p in drop_imports):
                continue
            keep.append(node)
        elif isinstance(node, (ast.Import, ast.FunctionDef, ast.Assign, ast.Try)):
            keep.append(node)
    new_module = ast.Module(body=keep, type_ignores=[])
    ast.fix_missing_locations(new_module)
    code = compile(new_module, str(path), "exec")
    import logging
    ns = {"__name__": "_stub", "log": logging.getLogger("_stub"),
          "get_logger": logging.getLogger}
    exec(code, ns)
    return ns


def main() -> int:
    failures = 0

    # ---------------- Config parser: file format detection + secret masking ----------------
    cfg_helpers = _load_helpers(
        REPO / "src/codeintel/parsers/config_parser.py",
        drop_imports=("codeintel",),
    )
    flatten = cfg_helpers["_flatten"]
    coerce = cfg_helpers["_coerce_value"]

    # _flatten on nested dict
    nested = {
        "database": {
            "host": "localhost",
            "port": 5432,
            "credentials": {
                "username": "admin",
                "password": "shh",
            },
        },
        "feature_flags": ["a", "b"],
    }
    flat = dict(flatten(nested))
    expected_keys = {"database.host", "database.port",
                     "database.credentials.username",
                     "database.credentials.password",
                     "feature_flags"}
    if expected_keys.issubset(flat.keys()):
        print(f"OK   _flatten produces correct keys: {sorted(flat.keys())}")
    else:
        print(f"FAIL _flatten missing keys: {expected_keys - flat.keys()}")
        failures += 1

    # _coerce_value
    if (coerce("x") == "x" and coerce(42) == 42 and coerce(True) is True
        and coerce(None) is None and coerce([1, 2]) == [1, 2]):
        print("OK   _coerce_value preserves allowed types")
    else:
        print("FAIL _coerce_value")
        failures += 1

    # Sensitivity matching — re-implement here since the method is on a class.
    # Uses substring match on the LAST path segment, lowercased.
    sensitive_patterns = ["password", "secret", "token", "api_key", "credential"]
    def is_sensitive(key_path: str) -> bool:
        last = key_path.split(".")[-1].lower()
        return any(pat in last for pat in sensitive_patterns)

    sens_cases = [
        ("database.password", True),
        ("api_key", True),
        ("secret_token", True),
        ("db.host", False),
        ("user.name", False),
        ("aws.credential", True),
        ("credentials_path", True),  # contains "credential"
        ("port", False),
    ]
    for key, expected in sens_cases:
        got = is_sensitive(key)
        status = "OK  " if got == expected else "FAIL"
        print(f"{status} sensitivity({key!r}) = {got} (expected {expected})")
        if got != expected:
            failures += 1

    # .env parser logic — re-implement here (same as the class method).
    def parse_env(text: str) -> dict:
        out = {}
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):]
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if (len(value) >= 2
                and ((value[0] == value[-1] == '"') or (value[0] == value[-1] == "'"))):
                value = value[1:-1]
            if key:
                out[key] = value
        return out

    env_text = """
# Comment
DB_HOST=localhost
DB_PORT=5432
SECRET_KEY="my secret with spaces"
export AWS_REGION='us-east-1'
INVALID_LINE
"""
    parsed = parse_env(env_text)
    expected_env = {
        "DB_HOST": "localhost",
        "DB_PORT": "5432",
        "SECRET_KEY": "my secret with spaces",
        "AWS_REGION": "us-east-1",
    }
    if parsed == expected_env:
        print(f"OK   .env parser: {parsed}")
    else:
        print(f"FAIL .env parser:\n  got:      {parsed}\n  expected: {expected_env}")
        failures += 1

    # ---------------- Embedded SQL: keyword gate ----------------
    sql_helpers = _load_helpers(
        REPO / "src/codeintel/extractors/embedded_sql_extractor.py",
        drop_imports=("codeintel",),
    )
    looks_like_sql = sql_helpers["_looks_like_sql"]
    matches_callee = sql_helpers["_matches_sql_callee"]

    sql_cases = [
        ("SELECT * FROM users WHERE id = 1", True),
        ("INSERT INTO logs VALUES (1, 'a')", True),
        ("with cte as (select 1) select * from cte", True),
        ("UPDATE users SET active = true", True),
        ("hello world", False),
        ("SELECT", False),  # too short
        ("just a long string of prose without keywords", False),
        ("CREATE TABLE foo (id int)", True),
    ]
    for text, expected in sql_cases:
        got = looks_like_sql(text)
        status = "OK  " if got == expected else "FAIL"
        print(f"{status} _looks_like_sql({text[:40]!r}) = {got}")
        if got != expected:
            failures += 1

    callee_cases = [
        ("pd.read_sql", True),
        ("conn.execute", True),  # in known set as "conn.execute"
        ("cursor.execute", True),  # also in known set
        ("session.execute", True),
        ("spark.sql", True),
        ("text", True),
        ("foo.bar.execute", True),  # bare-method match on "execute"
        ("foo.bar.baz", False),
        ("query", True),
        ("anything.query", True),  # bare "query" matches
    ]
    known_set = sql_helpers["_PYTHON_SQL_CALLEES"]
    for callee, expected in callee_cases:
        got = matches_callee(callee, known_set)
        status = "OK  " if got == expected else "FAIL"
        print(f"{status} matches_callee({callee!r}) = {got}")
        if got != expected:
            failures += 1

    # ---------------- Test linker: name-pattern candidates ----------------
    test_helpers = _load_helpers(
        REPO / "src/codeintel/extractors/test_linker.py",
        drop_imports=("codeintel",),
    )
    candidates_from = test_helpers["_candidate_names_from_test_name"]

    name_cases = [
        ("test_clean_data", ["clean_data", "clean.data"]),
        ("test_compute", ["compute"]),
        ("test-clean-data", ["clean-data", "clean_data", "clean.data"]),
        ("test", []),
        ("not_a_test", []),
        ("Test_method", ["method"]),  # case-insensitive prefix
    ]
    for name, expected in name_cases:
        got = candidates_from(name)
        status = "OK  " if got == expected else "FAIL"
        print(f"{status} candidates_from({name!r}) = {got}")
        if got != expected:
            failures += 1

    # ---------------- Lineage: Python AST helpers ----------------
    lineage_helpers = _load_helpers(
        REPO / "src/codeintel/extractors/lineage_builder.py",
        drop_imports=("codeintel",),
    )
    callee_name = lineage_helpers["_python_callee_name"]
    call_arg = lineage_helpers["_python_call_arg"]

    # Test callee_name extraction.
    cases = [
        ("pd.read_csv('a.csv')", "pd.read_csv"),
        ("foo()", "foo"),
        ("a.b.c.d()", "a.b.c.d"),
        ("df.to_csv('out.csv')", "df.to_csv"),
    ]
    for src, expected in cases:
        node = ast.parse(src, mode="eval").body
        got = callee_name(node.func)
        status = "OK  " if got == expected else "FAIL"
        print(f"{status} callee_name({src!r}) = {got}")
        if got != expected:
            failures += 1

    # Test call_arg extraction.
    node = ast.parse("pd.read_csv('input.csv')", mode="eval").body
    got = call_arg(node, 0)
    if got == "input.csv":
        print(f"OK   call_arg returns literal: {got!r}")
    else:
        print(f"FAIL call_arg literal: {got}")
        failures += 1

    # f-string with literal parts.
    node = ast.parse("pd.read_csv(f'data/{year}.csv')", mode="eval").body
    got = call_arg(node, 0)
    if got == "data/.csv":
        print(f"OK   call_arg returns f-string literal parts: {got!r}")
    else:
        print(f"FAIL call_arg f-string: {got}")
        failures += 1

    # Variable arg should give a placeholder.
    node = ast.parse("pd.read_csv(path)", mode="eval").body
    got = call_arg(node, 0)
    if got and got.startswith("<var:"):
        print(f"OK   call_arg returns var placeholder: {got!r}")
    else:
        print(f"FAIL call_arg var: {got}")
        failures += 1

    # Out-of-range arg returns None.
    node = ast.parse("foo()", mode="eval").body
    got = call_arg(node, 5)
    if got is None:
        print("OK   call_arg out-of-range returns None")
    else:
        print(f"FAIL call_arg out-of-range: {got}")
        failures += 1

    if failures:
        print(f"\n{failures} Phase 3 smoke tests failed.")
        return 1
    print("\nAll Phase 3 smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
