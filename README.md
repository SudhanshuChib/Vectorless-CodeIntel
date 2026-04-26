# codeintel — Vectorless RAG for R/Python Code Intelligence

A code intelligence platform that parses Python and R codebases (with notebooks,
SQL, and config), produces a standardized JSON knowledge layer, and supports
deterministic question answering, visualization, and onboarding without
relying on vector embeddings. 

---

## Status

**Work in progress: Testing the application evaluate what all features work as expected.

What works today:

- Repository scanner with gitignore-style filtering and directory pruning
- File classifier covering Python, R, notebooks, SQL, configs, tests, markdown
- Pydantic v2 schema for the entire JSON knowledge layer (Section 10)
- Python parser (`ast` primary, tree-sitter fallback)
- R parser (tree-sitter-r) — functions, library/require imports, internal calls
- Jupyter notebook parser — cells, magics, per-cell language dispatch
- R Markdown parser — chunk extraction with chunk options
- SQL parser (sqlglot) — operations, tables read/written, columns, joins, CTEs across dialects
- Embedded SQL extractor — finds SQL strings in `pd.read_sql`, `spark.sql`, `cursor.execute`, `dbGetQuery`, etc.
- Config parser — YAML / JSON / TOML / INI / .env with secret masking
- Cross-file relationship resolution (strict + lenient modes)
- File-level `defines`, `contains`, `imports` edges
- Entry-point detection across Python (Flask/FastAPI/Airflow/Prefect/Streamlit/CLI), R (Shiny, source orchestrators, scripts), notebooks
- Data lineage builder
- Test linker
- LLM-based summarization (OpenAI / Anthropic / Ollama / rule-based fallback)
- Vectorless Q&A — 10-category query router, deterministic retrieval handlers, LLM synthesis with citations
- Visualizations — Mermaid diagrams (repo tree, exec flow, lineage, test coverage), PyVis interactive component graph, single-file static HTML report
- Streamlit UI — overview, file explorer, components inspector, Q&A box, embedded diagrams, SQL & lineage tables
- CLI: `codeintel index`, `info`, `ask`, `ui`, `report`
- Stable, deterministic component IDs
- Three fixture projects (Python-only, R-only, mixed Python+R+SQL+notebook+Rmd)
- End-to-end pytest suite + 8 stdlib-only smoke-test suites
- GitHub Actions CI on Python 3.10/3.11/3.12

---

## Quickstart

```bash
# Install in development mode (requires pip + network)
pip install -e ".[dev,llm-openai]" # if using open ai
pip install -e ".[dev,llm-ollama]" # if using Ollama
pip install -e ".[dev,llm-anthropic]" # if using anthropic

# Index a codebase (rule-based summaries by default)
codeintel index path/to/your/project --output code_intel.json

# Index with LLM-based summaries
export OPENAI_API_KEY=sk-...
codeintel index path/to/your/project --llm

codeintel index path/to/your/project --llm --llm-provider ollama # if using Ollama


# Print summary stats for a generated JSON
codeintel info code_intel.json

# Ask a question (deterministic by default)
codeintel ask code_intel.json "Where is the data loader defined?"

# Ask with LLM synthesis
codeintel ask code_intel.json "What does load_data do?" --llm

# Generate a static HTML report (no server, just open in browser)
codeintel report code_intel.json -o report.html

# Launch the Streamlit UI
#codeintel ui code_intel.json
codeintel ui code_intelligence.json
```

### LLM Summarization

When `--llm` is set, every component, file, and the project itself gets a
natural-language summary written into the JSON's `summary` fields and
`summaries` block. Without `--llm`, rule-based one-liners are still produced
(no API calls, no API key required).

Provider selection priority:
1. `--llm-provider` CLI flag (highest)
2. `llm.provider` in your config YAML
3. `openai` (default in `config/default.yaml`)

API keys come from environment variables, never config files:

| Provider | Environment variable |
|---|---|
| OpenAI | `OPENAI_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` |
| Ollama | None (uses `host: http://localhost:11434` from config) |

If the LLM call fails for any component, that component falls back to a
rule-based summary; the pipeline never crashes on summarization errors.

---

## Architecture

```
Codebase Folder
      |
      v
RepositoryScanner   <-- ignore patterns, max-size, directory pruning
      |
      v
FileClassifier      <-- extension + naming-convention rules
      |
      v
Language Parsers    <-- python (ast + tree-sitter fallback), R, notebooks (Phase 2)
      |
      v
RelationshipExtractor  <-- cross-file resolution: calls, inheritance, imports
      |
      v
JSON Code Intelligence Layer  (Pydantic-validated, Section 10 schema)
      |
      +--> Visualization (Phase 5: Mermaid + PyVis)
      +--> Vectorless Retrieval (Phase 4: deterministic + LLM synthesis)
      +--> Streamlit UI (Phase 5)
```

The JSON layer is the single source of truth. Visualization, retrieval,
reports, and LLM-based summaries all consume it; nothing parses code twice.

---

## Project layout

```
codeintel/
├── pyproject.toml
├── config/default.yaml          # ignore patterns, LLM, parser flags
├── src/codeintel/
│   ├── cli.py                   # typer CLI: index / info / ask / ui
│   ├── config.py                # default + user yaml merge
│   ├── indexer.py               # the orchestrator
│   ├── schema/                  # Pydantic v2 — the contract
│   │   ├── confidence.py        # Confidence + Evidence (Req 8.9.3)
│   │   ├── components.py        # Function/Class/Method/Variable
│   │   ├── relationships.py     # 21 relationship types from Req 8.9.1
│   │   ├── artifacts.py         # files, SQL, configs, lineage, tests, entry points
│   │   └── project.py           # CodeIntelligence root + IndexMetadata
│   ├── scanner/                 # walker + classifier
│   ├── parsers/                 # python_parser.py (Phase 1); R/SQL/etc. Phase 2+
│   ├── extractors/              # cross-file relationship resolution
│   ├── utils/                   # IDs, ignore matching, logging
│   ├── summarizer/              # Phase 4 stub
│   ├── retrieval/               # Phase 4 stub
│   ├── visualization/           # Phase 5 stub
│   └── ui/                      # Phase 5 stub
├── scripts/                     # stdlib-only smoke tests (no pip needed)
└── tests/
    ├── fixtures/sample_python_project/    # mini project for parser tests
    ├── test_schema.py
    ├── test_ids.py
    ├── test_scanner.py
    └── test_parsers/test_python_parser.py
```

---

## Configuration

`config/default.yaml` ships with sensible defaults. Override any subset via:

```bash
codeintel index path/to/project --config my_overrides.yaml
```

Key knobs:

- **`scanner.ignore_patterns`** — gitignore-style; combined with project's `.gitignore`
- **`scanner.max_file_bytes`** — files larger than this are recorded but skipped
- **`parsers.python.use_treesitter_fallback`** — fall back to tree-sitter when `ast.parse` fails
- **`extraction.call_resolution_mode`** — `strict` (default) or `lenient` for cross-file calls
- **`storage.source_storage_mode`** — `hybrid` (default): refs for files, snippets for components
- **`storage.max_snippet_lines`** — truncate longer snippets with a marker
- **`llm.provider`** — `openai` (default), `anthropic`, `ollama`, or `none`
- **`llm.enabled`** — `false` by default; opt in explicitly
- **`config_parser.sensitive_key_patterns`** — substrings that trigger value masking

API keys come from environment variables, never from config files.

---

## Confidence model

Every inferred fact carries a `Confidence` object with one of three levels:

| Level | When |
|---|---|
| `high` | Directly extracted from syntax (e.g. function defined in this file) |
| `medium` | Inferred from static patterns (e.g. an unresolved call name) |
| `low` | Weak signal (e.g. tree-sitter fallback on a broken file) |

Cross-file relationships start `is_resolved=False` until the relationship
extractor can pin them to a real `component_id`. The retrieval layer can
filter by confidence, so validators can choose to see only high-confidence
edges.

---

## Snippet & traceability policy

- **Files**: stored as references (`file_path`, `line_count`, etc.) — no body
- **Functions / Classes / Methods / SQL artifacts**: stored with snippets up
  to `storage.max_snippet_lines` lines, truncated with a marker
- **Every component preserves**: `file_path`, `line_start`, `line_end`,
  `component_id`, plus an `Evidence` block on each relationship

This is the "hybrid" decision from the planning phase (Section 20).

---

## Testing

### Without pip / offline (stdlib + pathspec only)

Three smoke-test scripts exercise the algorithmic core without needing the
full dependency tree:

```bash
python3 scripts/run_all_smoke_tests.py
```

Covers: Python parser logic, cross-file relationship resolution, scanner
walk + classifier.

### Full pytest suite (in a real environment)

```bash
pip install -e ".[dev]"
pytest -v
```

Covers: schema round-trips and validation, ID stability, scanner ignore
behavior, every Python-parser feature against the fixture project.

---

## Sample fixture

`tests/fixtures/sample_python_project/` contains a small ETL-style codebase
designed to exercise every parser feature: top-level functions, classes
with methods, instance variables from `__init__`, async functions,
inheritance, decorators, module constants, multiple import shapes, a
deliberately-broken file (`src/broken.py`) for the tree-sitter fallback,
and tests/.

---


