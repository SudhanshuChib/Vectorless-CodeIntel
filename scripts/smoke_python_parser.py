"""Smoke test exercising the Python parser's core logic using only stdlib.

This bypasses the pydantic-dependent schema imports — we directly load the
parser's AST helper functions and run them on the fixture project. This
proves the parsing logic is correct; full-pipeline tests run in environments
that have pydantic installed.
"""
from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests/fixtures/sample_python_project"
PARSER_PATH = REPO / "src/codeintel/parsers/python_parser.py"


def load_module_without_imports(path: Path):
    """Load a module file but stub out unresolved package imports.

    We parse the file to AST, drop ImportFrom nodes for `codeintel.*`, and
    only keep module-level helper function defs / try-blocks / simple
    assignments. The class definitions reference Pydantic types, so we
    deliberately exclude them — only the standalone helpers are needed.
    """
    src = path.read_text()
    tree = ast.parse(src)
    keep: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod.startswith("codeintel"):
                continue  # drop schema/utils imports we can't resolve
            keep.append(node)
        elif isinstance(node, ast.Import):
            keep.append(node)
        elif isinstance(node, ast.FunctionDef):
            keep.append(node)
        elif isinstance(node, ast.Try):
            keep.append(node)
        elif isinstance(node, ast.Assign):
            # Keep simple assignments (e.g. `_STDLIB_NAMES = ...`)
            keep.append(node)
        # Skip ClassDef and everything else.
    new_module = ast.Module(body=keep, type_ignores=[])
    ast.fix_missing_locations(new_module)
    code = compile(new_module, str(path), "exec")
    ns: dict = {"__name__": "_parser_stub"}
    # Stub `log` and `get_logger` since we excluded those imports.
    import logging
    from types import SimpleNamespace

    ns["log"] = logging.getLogger("_parser_stub")
    ns["get_logger"] = logging.getLogger

    # Stub the Pydantic types the helpers instantiate. We use a callable that
    # returns SimpleNamespace so attribute access (e.g. .name) still works.
    def _stub(**kwargs):
        return SimpleNamespace(**kwargs)

    ns["Parameter"] = _stub
    ns["ReturnInfo"] = _stub
    exec(code, ns)
    return ns


def main() -> int:
    ns = load_module_without_imports(PARSER_PATH)

    # Test 1: signature/parameter extraction on data.py::clean_data.
    src = (FIXTURE / "src/data.py").read_text()
    tree = ast.parse(src)
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "clean_data")
    sig = ns["_function_signature"](func)
    assert sig == "def clean_data(df: pd.DataFrame) -> pd.DataFrame", f"sig: {sig}"
    params = ns["_extract_parameters"](func)
    assert len(params) == 1
    assert params[0].name == "df" and params[0].type_hint == "pd.DataFrame"
    print(f"OK  signature/params: {sig}")

    # Test 2: imports collection on main.py.
    src = (FIXTURE / "main.py").read_text()
    tree = ast.parse(src)
    imports = ns["_collect_imports"](tree)
    modules = sorted({i["module"] for i in imports})
    assert "src.config_loader" in modules
    assert "src.features" in modules
    print(f"OK  imports: {modules}")

    # Test 3: call extraction inside main().
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    file_imports = sorted({i["module"] for i in imports if i["module"]})
    calls, libs = ns["_collect_calls_and_libs"](func, file_imports)
    print(f"OK  calls inside main(): {calls}")
    assert "load_config" in calls
    assert "clean_data" in calls
    assert "create_features" in calls
    assert "train_model" in calls
    assert "load_raw_data" in calls
    assert "print" in calls

    # Test 4: class with methods — features.py::FeatureBuilder.
    src = (FIXTURE / "src/features.py").read_text()
    tree = ast.parse(src)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "FeatureBuilder")
    method_names = [c.name for c in cls.body if isinstance(c, ast.FunctionDef)]
    assert method_names == ["__init__", "build", "_select_columns", "_add_interactions"], method_names
    print(f"OK  class methods: {method_names}")

    # Test 5: instance variable detection from __init__.
    init = next(c for c in cls.body if isinstance(c, ast.FunctionDef) and c.name == "__init__")
    instance_vars = ns["_self_attribute_assignments"](init)
    assert sorted(instance_vars) == ["columns", "feature_count"], instance_vars
    print(f"OK  instance vars: {instance_vars}")

    # Test 6: snippet extraction with truncation.
    snippet, truncated = ns["_snippet"]("a\nb\nc\nd\ne\nf\n", 1, 6, max_lines=3)
    lines = snippet.splitlines()
    assert truncated is True
    assert lines[0] == "a"
    assert "more lines truncated" in lines[-1]
    print(f"OK  snippet truncation: {len(lines)} lines, truncated={truncated}")

    # Test 7: assign target extraction.
    src = "X = 1\nY: int = 2\nA, B = 3, 4\n"
    tree = ast.parse(src)
    targets_per_stmt = [ns["_assign_targets"](n) for n in tree.body]
    assert targets_per_stmt == [["X"], ["Y"], ["A", "B"]], targets_per_stmt
    print(f"OK  assign targets: {targets_per_stmt}")

    # Test 8: broken file should raise SyntaxError on ast.parse (caller's responsibility).
    broken_src = (FIXTURE / "src/broken.py").read_text()
    try:
        ast.parse(broken_src)
    except SyntaxError as e:
        print(f"OK  broken.py raises SyntaxError as expected: line {e.lineno}")
    else:
        print("FAIL  broken.py should have raised SyntaxError")
        return 1

    # Test 9: call name unparsing.
    expr = ast.parse("pd.read_csv(x).head(5)", mode="eval").body
    # That's a call on a call; the outer call's func is .head — name should be "<chain>.head".
    name = ns["_call_name"](expr.func)
    print(f"OK  chained call name (best-effort): {name!r}")

    expr = ast.parse("self.method()", mode="eval").body
    assert ns["_call_name"](expr.func) == "self.method"
    print("OK  self.method call name")

    expr = ast.parse("foo()", mode="eval").body
    assert ns["_call_name"](expr.func) == "foo"
    print("OK  bare name call")

    print("\nAll Python parser logic smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
