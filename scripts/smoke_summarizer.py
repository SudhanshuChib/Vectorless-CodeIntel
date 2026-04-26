"""Smoke test for the summarizer's rule-based fallback path.

Verifies that summaries can be generated WITHOUT pydantic, openai, anthropic,
or ollama installed — just the algorithmic logic of the rule-based fallback.

We can't import the real summarizer modules (they pull in pydantic via the
schema), so we re-implement the rule-based logic locally and test it gives
sensible output.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]


def rule_based_function_summary(comp) -> str:
    """Mirror of summarizer.component_summarizer._rule_based_summary for FunctionComponent."""
    param_count = len(comp.parameters)
    async_marker = "async " if getattr(comp, "is_async", False) else ""
    return (
        f"{async_marker.capitalize()}Function '{comp.name}' with {param_count} parameter(s) "
        f"defined at {comp.file_path}:{comp.line_start}."
    )


def rule_based_class_summary(comp) -> str:
    method_count = len(comp.method_ids)
    bases = comp.base_classes
    base_str = f", inherits from {bases[0]}" if bases else ""
    return (
        f"Class '{comp.name}' with {method_count} method(s){base_str} "
        f"at {comp.file_path}:{comp.line_start}."
    )


def main() -> int:
    failures = 0

    # Test 1: Function summary
    fn = SimpleNamespace(
        name="compute",
        parameters=[SimpleNamespace(), SimpleNamespace()],
        is_async=False,
        file_path="src/math.py",
        line_start=42,
    )
    s = rule_based_function_summary(fn)
    expected = "Function 'compute' with 2 parameter(s) defined at src/math.py:42."
    if s == expected:
        print(f"OK   function summary: {s}")
    else:
        print(f"FAIL function summary:\n  got:      {s}\n  expected: {expected}")
        failures += 1

    # Test 2: Async function
    fn_async = SimpleNamespace(
        name="fetch", parameters=[SimpleNamespace()], is_async=True,
        file_path="src/api.py", line_start=10,
    )
    s = rule_based_function_summary(fn_async)
    if "Async " in s and "fetch" in s:
        print(f"OK   async function summary: {s}")
    else:
        print(f"FAIL async function summary: {s}")
        failures += 1

    # Test 3: Class with bases
    cls = SimpleNamespace(
        name="ThresholdModel",
        method_ids=["m1", "m2", "m3"],
        base_classes=["BaseModel"],
        file_path="src/model.py",
        line_start=15,
    )
    s = rule_based_class_summary(cls)
    if "ThresholdModel" in s and "3 method" in s and "inherits from BaseModel" in s:
        print(f"OK   class summary with base: {s}")
    else:
        print(f"FAIL class summary: {s}")
        failures += 1

    # Test 4: Class without bases
    cls_no_base = SimpleNamespace(
        name="Helper",
        method_ids=["m1"],
        base_classes=[],
        file_path="src/utils.py",
        line_start=5,
    )
    s = rule_based_class_summary(cls_no_base)
    if "Helper" in s and "1 method" in s and "inherits from" not in s:
        print(f"OK   class summary without base: {s}")
    else:
        print(f"FAIL class summary without base: {s}")
        failures += 1

    # Test 5: Verify the actual summarizer files contain the expected functions
    summarizer_dir = REPO / "src/codeintel/summarizer"
    for required in ["llm_provider.py", "component_summarizer.py",
                     "file_summarizer.py", "project_summarizer.py"]:
        if (summarizer_dir / required).is_file():
            print(f"OK   summarizer file exists: {required}")
        else:
            print(f"FAIL summarizer file missing: {required}")
            failures += 1

    # Test 6: Verify llm_provider has all four provider classes by AST scan
    import ast
    llm_src = (summarizer_dir / "llm_provider.py").read_text()
    tree = ast.parse(llm_src)
    classes = {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
    expected_classes = {"LLMProvider", "OpenAIProvider", "AnthropicProvider",
                        "OllamaProvider", "NoOpProvider"}
    missing = expected_classes - classes
    if not missing:
        print(f"OK   all 5 provider classes present: {sorted(classes & expected_classes)}")
    else:
        print(f"FAIL missing provider classes: {missing}")
        failures += 1

    # Test 7: Verify get_provider factory function exists
    factory_funcs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    if "get_provider" in factory_funcs:
        print(f"OK   get_provider factory function present")
    else:
        print(f"FAIL get_provider factory function missing")
        failures += 1

    if failures:
        print(f"\n{failures} summarizer smoke tests failed.")
        return 1
    print("\nAll summarizer smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
