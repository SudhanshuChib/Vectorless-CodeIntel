"""Phase 5 smoke tests — exercise pure-Python logic that doesn't need
streamlit / pyvis / pydantic to run.

We can verify:
  - Query router classification correctness
  - Mermaid helper functions (label escaping, node IDs, file emoji)
  - Deterministic synthesizer formatting
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load_helpers(path: Path, drop_imports: tuple[str, ...]) -> dict:
    """Strip pydantic/etc-dependent imports and exec just the helpers."""
    src = path.read_text()
    tree = ast.parse(src)
    keep = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if any(mod.startswith(p) for p in drop_imports):
                continue
            keep.append(node)
        elif isinstance(node, (ast.Import, ast.FunctionDef, ast.Assign,
                                ast.Try, ast.ClassDef, ast.AnnAssign)):
            keep.append(node)
    new_module = ast.Module(body=keep, type_ignores=[])
    ast.fix_missing_locations(new_module)
    code = compile(new_module, str(path), "exec")
    import logging
    import types
    # Use a unique module name per file so the registration doesn't conflict
    # across multiple loads of different files.
    mod_name = "_stub_" + path.stem
    stub_module = types.ModuleType(mod_name)
    stub_module.__dict__["log"] = logging.getLogger(mod_name)
    stub_module.__dict__["get_logger"] = logging.getLogger
    sys.modules[mod_name] = stub_module
    ns = stub_module.__dict__
    ns["__name__"] = mod_name
    exec(code, ns)
    return ns


def main() -> int:
    failures = 0

    # -------------------- Query router --------------------
    qr_helpers = _load_helpers(
        REPO / "src/codeintel/retrieval/query_router.py",
        drop_imports=("codeintel",),
    )
    classify = qr_helpers["classify"]
    QueryCategory = qr_helpers["QueryCategory"]

    cases = [
        ("Where is the main function?", "location"),
        ("What calls clean_data?", "dependency"),
        ("Show me the data lineage for raw_data.csv", "lineage"),
        ("What config keys are used by load_config?", "config"),
        ("What tests cover the model?", "test"),
        ("Show me SQL queries that touch users", "sql"),
        ("How do I run this?", "entry"),
        ("Give me a structure overview", "structure"),
        ("What does compute_metrics do?", "summary"),
        ("Hello world", "generic"),
    ]
    for q, expected_cat in cases:
        result = classify(q)
        got = result.category.value
        status = "OK  " if got == expected_cat else "FAIL"
        print(f"{status} classify({q!r:50s}) -> {got}")
        if got != expected_cat:
            failures += 1

    # Term extraction
    res = classify("Where is the load_data function defined?")
    if "load_data" in res.target_terms:
        print(f"OK   target term extraction: {res.target_terms}")
    else:
        print(f"FAIL target term extraction: {res.target_terms}")
        failures += 1

    # Quoted term preserved
    res = classify('Find "MyClass.my_method" in the codebase')
    if "MyClass.my_method" in res.target_terms:
        print(f"OK   quoted term preserved: {res.target_terms}")
    else:
        print(f"FAIL quoted term: {res.target_terms}")
        failures += 1

    # Stop words filtered out
    res = classify("Where is the find class file located?")
    bad = [t for t in res.target_terms if t.lower() in
           {"where", "is", "the", "find", "class", "file"}]
    if not bad:
        print(f"OK   stop words filtered, kept: {res.target_terms}")
    else:
        print(f"FAIL stop words leaked through: {bad}")
        failures += 1

    # -------------------- Mermaid helpers --------------------
    merm_helpers = _load_helpers(
        REPO / "src/codeintel/visualization/mermaid.py",
        drop_imports=("codeintel",),
    )
    safe_id = merm_helpers["_safe_id"]
    safe_label = merm_helpers["_safe_label"]
    file_emoji = merm_helpers["_file_emoji"]

    id_cases = [
        ("hello world", "hello_world"),
        ("foo.bar:baz", "foo_bar_baz"),
        ("123abc", "n_123abc"),
        ("only_underscores", "only_underscores"),
    ]
    for raw, expected in id_cases:
        got = safe_id(raw)
        status = "OK  " if got == expected else "FAIL"
        print(f"{status} _safe_id({raw!r:25s}) = {got}")
        if got != expected:
            failures += 1

    label_cases = [
        ('hello "world"', "hello  world "),  # quotes -> spaces
        ("with\nnewline", "with newline"),
        ("a" * 60, "a" * 47 + "..."),  # truncated at 50 with ellipsis
    ]
    for raw, expected in label_cases:
        got = safe_label(raw)
        status = "OK  " if got == expected else "FAIL"
        print(f"{status} _safe_label(input len {len(raw)}) -> len {len(got)}")
        if got != expected:
            failures += 1

    if file_emoji("python") == "🐍" and file_emoji("r") == "📊" and file_emoji("unknown_x") == "📄":
        print("OK   _file_emoji handles known + unknown types")
    else:
        print("FAIL _file_emoji")
        failures += 1

    # -------------------- Synthesizer formatting --------------------
    syn_helpers = _load_helpers(
        REPO / "src/codeintel/retrieval/synthesizer.py",
        drop_imports=("codeintel",),
    )
    format_kind = syn_helpers["_format_kind"]
    format_citation = syn_helpers["_format_citation"]
    shrink = syn_helpers["_shrink_for_prompt"]

    # Citation formatting
    cite = {"file_path": "src/x.py", "line_start": 42}
    out = format_citation(cite)
    if "src/x.py:42" in out:
        print(f"OK   citation formatting: {out!r}")
    else:
        print(f"FAIL citation: {out!r}")
        failures += 1

    out_empty = format_citation({})
    if out_empty == "":
        print("OK   empty citation returns ''")
    else:
        print(f"FAIL empty citation: {out_empty!r}")
        failures += 1

    # Component location formatting
    out = format_kind("component_location", {
        "type": "function", "name": "compute", "signature": "def compute(x: int)"
    })
    if "compute" in out and "function" in out:
        print(f"OK   component_location format: {out}")
    else:
        print(f"FAIL component_location: {out}")
        failures += 1

    # Lineage edge formatting
    out = format_kind("lineage_edge", {
        "source": "users.csv", "target": "fn_load_users", "confidence": "high"
    })
    if "users.csv" in out and "fn_load_users" in out and "[high]" in out:
        print(f"OK   lineage_edge format: {out}")
    else:
        print(f"FAIL lineage_edge: {out}")
        failures += 1

    # SQL artifact formatting
    out = format_kind("sql_artifact", {
        "operation": "select",
        "execution_function": "pd.read_sql",
        "tables_read": ["users"],
        "tables_written": [],
    })
    if "SELECT" in out and "pd.read_sql" in out and "users" in out:
        print(f"OK   sql_artifact format: {out}")
    else:
        print(f"FAIL sql_artifact: {out}")
        failures += 1

    # Config key with masking
    out = format_kind("config_key", {
        "key_path": "db.password", "value": "***MASKED***", "is_sensitive": True
    })
    if "db.password" in out and "***MASKED***" in out:
        print(f"OK   sensitive config formatted with mask: {out}")
    else:
        print(f"FAIL sensitive config: {out}")
        failures += 1

    # Shrink long string
    long_data = {"text": "x" * 1000, "short": "ok"}
    shrunk = shrink(long_data)
    if len(shrunk["text"]) <= 410 and shrunk["short"] == "ok":
        print(f"OK   _shrink_for_prompt truncates long strings ({len(shrunk['text'])} chars)")
    else:
        print(f"FAIL shrink: text len {len(shrunk['text'])}")
        failures += 1

    # -------------------- Handlers' helpers --------------------
    h_helpers = _load_helpers(
        REPO / "src/codeintel/retrieval/handlers.py",
        drop_imports=("codeintel",),
    )
    matches_any = h_helpers["_matches_any_term"]
    score_match = h_helpers["_score_match"]
    top_n = h_helpers["_top_n"]

    if matches_any("clean_data", ["clean"]) is True:
        print("OK   _matches_any_term substring hit")
    else:
        print("FAIL _matches_any_term substring")
        failures += 1

    if matches_any("foo", ["bar"]) is False:
        print("OK   _matches_any_term miss")
    else:
        print("FAIL _matches_any_term should miss")
        failures += 1

    if score_match("compute", ["compute"]) == 1.0:
        print("OK   exact match scores 1.0")
    else:
        print("FAIL exact match score")
        failures += 1

    if score_match("compute_metrics", ["compute"]) == 0.75:
        print("OK   substring match scores 0.75")
    else:
        print("FAIL substring match score")
        failures += 1

    # _top_n sorts by score desc and caps
    items = [{"score": 0.5}, {"score": 0.9}, {"score": 0.7}]
    sorted_items = top_n(items, n=2)
    if sorted_items[0]["score"] == 0.9 and len(sorted_items) == 2:
        print("OK   _top_n sorts and caps")
    else:
        print(f"FAIL _top_n: {sorted_items}")
        failures += 1

    if failures:
        print(f"\n{failures} Phase 5 smoke tests failed.")
        return 1
    print("\nAll Phase 5 smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
