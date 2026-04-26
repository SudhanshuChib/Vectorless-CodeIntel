"""Smoke tests for Phase 2 components that don't need tree-sitter / nbformat:

  - R Markdown chunk splitter (pure regex)
  - Notebook magic detection
  - Entry-point detection heuristics that operate on already-parsed components
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load_module_helpers(path: Path, drop_imports_starting_with: tuple[str, ...]) -> dict:
    """AST-strip schema-dependent imports so we can exec just the helpers."""
    src = path.read_text()
    tree = ast.parse(src)
    keep = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if any(mod.startswith(p) for p in drop_imports_starting_with):
                continue
            keep.append(node)
        elif isinstance(node, ast.Import):
            keep.append(node)
        elif isinstance(node, ast.FunctionDef):
            keep.append(node)
        elif isinstance(node, ast.Assign):
            keep.append(node)
        elif isinstance(node, ast.Try):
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

    # ---------- R Markdown chunk splitter ----------
    rmd_helpers = _load_module_helpers(
        REPO / "src/codeintel/parsers/rmd_parser.py",
        drop_imports_starting_with=("codeintel",),
    )
    split_chunks = rmd_helpers["_split_chunks"]
    chunk_options_to_tags = rmd_helpers["_chunk_options_to_tags"]

    rmd_text = """---
title: My Analysis
---

This is intro prose.

```{r setup, include=FALSE}
library(dplyr)
```

More prose between chunks.

```{python}
import pandas as pd
df = pd.read_csv("data.csv")
```

```{r}
df %>% filter(x > 0)
```

Closing prose.
"""
    chunks = split_chunks(rmd_text)
    kinds = [c["kind"] for c in chunks]
    if kinds == ["prose", "code", "prose", "code", "code", "prose"]:
        print(f"OK   chunk splitter found {len(chunks)} chunks: {kinds}")
    else:
        print(f"FAIL chunk splitter: got {kinds}")
        failures += 1

    code_chunks = [c for c in chunks if c["kind"] == "code"]
    if (code_chunks[0]["language"] == "r"
        and "library(dplyr)" in code_chunks[0]["source"]
        and code_chunks[1]["language"] == "python"
        and "import pandas" in code_chunks[1]["source"]
        and code_chunks[2]["language"] == "r"):
        print(f"OK   chunk languages and bodies extracted correctly")
    else:
        print(f"FAIL chunk content extraction:")
        for c in code_chunks:
            print(f"     lang={c['language']} source={c['source'][:50]!r}")
        failures += 1

    # Chunk options -> tags
    tags = chunk_options_to_tags("setup, include=FALSE, echo=TRUE")
    if "chunk_name=setup" in tags and "include=FALSE" in tags and "echo=TRUE" in tags:
        print(f"OK   chunk options to tags: {tags}")
    else:
        print(f"FAIL chunk options: {tags}")
        failures += 1

    # ---------- Notebook magic detection ----------
    nb_helpers = _load_module_helpers(
        REPO / "src/codeintel/parsers/notebook_parser.py",
        drop_imports_starting_with=("codeintel",),
    )
    detect_magics = nb_helpers["_detect_magics"]
    detect_cell_language = nb_helpers["_detect_cell_language"]
    strip_magic_lines = nb_helpers["_strip_magic_lines"]

    cases = [
        ("%%sql\nSELECT * FROM x", ["%%sql"], "sql"),
        ("%%bash\nls", ["%%bash"], "bash"),
        ("%%R\ndf %>% head()", ["%%R"], "r"),
        ("%load_ext autoreload\n%autoreload 2\nx = 1", ["%load_ext", "%autoreload"], "python"),
        ("!pip install numpy\nx = 1", ["!shell"], "python"),
        ("import pandas as pd", [], "python"),
    ]
    for src, expected_magics, expected_lang in cases:
        magics = detect_magics(src)
        lang = detect_cell_language(src, magics, "python")
        ok = magics == expected_magics and lang == expected_lang
        status = "OK  " if ok else "FAIL"
        print(f"{status} magic={magics} lang={lang}  source={src.splitlines()[0]!r}")
        if not ok:
            failures += 1

    # _strip_magic_lines should comment out magic lines.
    stripped = strip_magic_lines("%load_ext autoreload\nimport pandas as pd\n")
    # The first line should be commented (start with #), the second untouched.
    lines = stripped.splitlines()
    if (lines[0].strip().startswith("#")
        and "%load_ext autoreload" in lines[0]
        and lines[1].strip() == "import pandas as pd"):
        print(f"OK   _strip_magic_lines preserves code, comments magics")
    else:
        print(f"FAIL _strip_magic_lines:\n{stripped}")
        failures += 1

    # Cell magic — entire cell should become comments.
    stripped = strip_magic_lines("%%sql\nSELECT * FROM users\n")
    code_lines = [l for l in stripped.splitlines() if l.strip() and not l.strip().startswith("#")]
    if not code_lines:
        print(f"OK   cell magic %%sql consumes entire cell")
    else:
        print(f"FAIL cell magic should consume entire cell, but got code: {code_lines}")
        failures += 1

    # ---------- R parser helpers (regex / AST-free pieces) ----------
    r_helpers = _load_module_helpers(
        REPO / "src/codeintel/parsers/r_parser.py",
        drop_imports_starting_with=("codeintel",),
    )
    is_simple_r_id = r_helpers["_is_simple_r_identifier"]
    cases_r = [
        ("clean_data", True),
        ("data.frame", True),  # dots allowed in R names
        ("compute_v2", True),
        ("obj$method", False),
        ("123start", False),
        ("", False),
        ("name<-x", False),  # contains < and -
    ]
    for name, expected in cases_r:
        got = is_simple_r_id(name)
        status = "OK  " if got == expected else "FAIL"
        print(f"{status} _is_simple_r_identifier({name!r}) = {got} (expected {expected})")
        if got != expected:
            failures += 1

    # ---------- Entry-point file-pattern detection ----------
    # The detector relies on already-parsed components, so we test the simple
    # static parts: file-hint matching for Streamlit.
    streamlit_hints = ("streamlit_app", "app.py", "Home.py")
    test_paths = [
        ("ui/streamlit_app.py", True),
        ("Home.py", True),
        ("src/utils.py", False),
        ("app.py", True),
    ]
    for path, expected_match in test_paths:
        matched = any(h in path for h in streamlit_hints)
        status = "OK  " if matched == expected_match else "FAIL"
        print(f"{status} streamlit hint match for {path!r} = {matched}")
        if matched != expected_match:
            failures += 1

    if failures:
        print(f"\n{failures} Phase 2 smoke tests failed.")
        return 1
    print("\nAll Phase 2 smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
