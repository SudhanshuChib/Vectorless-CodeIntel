# Contributing

Thanks for considering a contribution. This document covers the project layout,
development workflow, and conventions.

## Setup

```bash
git clone <repo>
cd vectorless-codeintel
python -m venv .venv
source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev,llm-openai]"
```

## Running tests

Two layers of tests:

```bash
# Layer 1: stdlib-only smoke tests (fast, no extra deps)
python scripts/run_all_smoke_tests.py

# Layer 2: full pytest suite (needs all dependencies installed)
pytest -v
```

The smoke tests are the contract: every PR should keep them passing. The full
suite catches integration issues against the fixture projects.

## Code style

```bash
# Format and lint
ruff check --fix src/ tests/
ruff format src/ tests/

# Type-check
mypy src/codeintel/schema/
```

## Project layout

See `README.md` for the full layout. Key conventions:

- **Schema is the contract.** Everything that produces or consumes the JSON
  goes through `src/codeintel/schema/`. Don't bypass Pydantic models.
- **Parsers never raise.** A bad file produces a `ParseOutcome` with
  `parse_error` set. The pipeline must keep going (Req 9.7).
- **Confidence everywhere.** Inferred facts (cross-file calls, lineage edges,
  test links) carry a `Confidence` object. Default to `medium` when in doubt.
- **No vector embeddings.** This is the core property of the system.
  Retrieval must remain deterministic. LLMs are used only at the synthesis
  step, not for retrieval.
- **Stable IDs.** Re-indexing the same code must produce the same component
  IDs. Use `src/codeintel/utils/ids.py`.

## Adding a new parser

1. Add a `FileType` enum value in `src/codeintel/schema/artifacts.py`
2. Update `src/codeintel/scanner/file_classifier.py` to detect the new file type
3. Implement the parser in `src/codeintel/parsers/<lang>_parser.py` extending
   `BaseParser`. Return a `ParseOutcome`.
4. Register it in `Indexer._build_parsers()`
5. Write a smoke test that exercises the helpers without needing the full
   dependency tree
6. Add fixture files to `tests/fixtures/`
7. Add an end-to-end test in `tests/test_e2e.py`

## Adding a new query category

1. Add the category to `QueryCategory` in `src/codeintel/retrieval/query_router.py`
2. Add a regex pattern to `_PATTERNS` (order matters — first match wins)
3. Implement a handler in `src/codeintel/retrieval/handlers.py`
4. Wire it up in `retrieve()` dispatch
5. Add a `_format_kind()` clause in the synthesizer for deterministic output
6. Add a smoke test case for classification + a result-formatting case

## Releasing

1. Bump the version in `src/codeintel/__init__.py` and `pyproject.toml`
2. Update `README.md` status section if needed
3. Tag the commit: `git tag v0.x.y && git push --tags`
4. CI runs the full suite on push

## Reporting bugs

Please include:
- The command you ran
- The error message (full traceback if any)
- A minimal reproducible example
- Your platform (Windows/Mac/Linux + Python version)
