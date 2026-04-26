# Examples & Recipes

## CLI workflow

### 1. Index a codebase

```bash
codeintel index path/to/your/project
# → writes code_intelligence.json to current dir
```

### 2. Get a quick overview

```bash
codeintel info code_intelligence.json
```

```
┌─────────────────────────────────────────┐
│ Indexed: my-project                     │
├──────────────────┬──────────────────────┤
│ Output           │ code_intelligence.json│
│ Languages        │ python, r            │
│ Files scanned    │ 47                   │
│ Files parsed     │ 42                   │
│ Components       │ 156                  │
│ Relationships    │ 612                  │
│ Entry points     │ 3 (flask_app, ...)   │
│ SQL artifacts    │ 8                    │
│ Config keys      │ 23                   │
│ Lineage edges    │ 14                   │
│ Tests linked     │ 22                   │
└──────────────────┴──────────────────────┘
```

### 3. Ask questions

```bash
# Deterministic — no LLM needed, no API key
codeintel ask code_intelligence.json "Where is the data loader defined?"

# With LLM synthesis
export OPENAI_API_KEY=sk-...
codeintel ask code_intelligence.json "What does load_data do?" --llm

# Use Anthropic instead
export ANTHROPIC_API_KEY=sk-ant-...
codeintel ask code_intelligence.json "Explain the model pipeline" \
    --llm --llm-provider anthropic

# Use local Ollama (no API key needed; needs `ollama serve` running)
codeintel ask code_intelligence.json "What are the entry points?" \
    --llm --llm-provider ollama
```

### 4. Generate a static HTML report

```bash
codeintel report code_intelligence.json -o team_report.html
# Open team_report.html in a browser. No server needed.
```

### 5. Launch the interactive UI

```bash
codeintel ui code_intelligence.json
# Opens at http://localhost:8501
```

## Programmatic usage

### Index a project from Python

```python
from pathlib import Path
from codeintel.config import load_config
from codeintel.indexer import Indexer

config = load_config(None)  # default config
config["llm"]["enabled"] = True  # enable summaries

indexer = Indexer(config)
intel = indexer.run(Path("path/to/project"))

# `intel` is a Pydantic model — full type safety.
print(f"Found {len(intel.components)} components")
for entry_point in intel.entry_points:
    print(f"  Entry: {entry_point.kind.value} @ {entry_point.file_path}")

# Save it.
Path("out.json").write_text(intel.model_dump_json(indent=2))
```

### Ask a question programmatically

```python
from codeintel.retrieval import answer_question
from codeintel.summarizer.llm_provider import get_provider
from codeintel.config import load_config
from codeintel.schema import CodeIntelligence
from pathlib import Path

intel = CodeIntelligence.model_validate_json(
    Path("code_intelligence.json").read_text()
)

config = load_config(None)
config["llm"]["enabled"] = True
llm = get_provider(config)

answer = answer_question(intel, "Where is the model trained?", llm=llm)
print(answer.text)
for cite in answer.citations:
    print(f"  -> {cite.get('file_path')}:{cite.get('line_start')}")
```

### Generate diagrams

```python
from codeintel.visualization import mermaid, write_html_report, component_graph_html

# Mermaid (returns source as a string)
print(mermaid.execution_flow(intel))
print(mermaid.data_lineage(intel))

# HTML report (single file, no server)
write_html_report(intel, Path("report.html"))

# Interactive PyVis graph
component_graph_html(intel, output_path=Path("graph.html"))
```

## Configuration recipes

### Custom ignore patterns

`my_config.yaml`:
```yaml
scanner:
  ignore_patterns:
    - "vendor/"
    - "*.generated.py"
    - "fixtures/large_data/"
```

```bash
codeintel index . --config my_config.yaml
```

### Stricter call resolution

`my_config.yaml`:
```yaml
extraction:
  call_resolution_mode: "strict"  # default; only resolve when import path matches
# OR
  call_resolution_mode: "lenient"  # also resolve unique basename matches globally
```

### Add custom sensitive-key patterns

`my_config.yaml`:
```yaml
parsers:
  config:
    sensitive_key_patterns:
      - "password"
      - "secret"
      - "internal_token"   # add custom patterns
      - "stripe"
```

### Switch LLM provider

```yaml
llm:
  provider: "ollama"
  enabled: true
  ollama:
    model: "llama3.2"
    host: "http://localhost:11434"
```

## Common questions

### Why are some components shown as `is_resolved: false`?

When a function calls something Claude can't pin down to a specific
component (e.g. an external library function or a dynamically-resolved
name), the relationship is recorded with `is_resolved: false` and the raw
name in `unresolved_target_name`. The retrieval layer treats unresolved
edges as hints, not facts.

To improve resolution, set `extraction.call_resolution_mode: "lenient"` in
your config — Claude will then accept globally-unique basename matches.

### Why is `data_lineage` short or empty?

Lineage requires either:
- A literal string argument to a known I/O function (e.g. `pd.read_csv("a.csv")`)
- A SQL artifact with both `tables_read` AND `tables_written`

Variable arguments (`pd.read_csv(path)`) produce edges with confidence
`medium` and a `<var:path>` placeholder rather than missing edges entirely.

### Can I run this on a private codebase without sending data to OpenAI?

Yes:
1. Use `--llm-provider ollama` for local-only summarization, OR
2. Skip `--llm` entirely. The system runs end-to-end on rule-based
   summaries with no API calls.

The JSON layer, retrieval, visualizations, and Streamlit UI all work
without any LLM. The LLM only makes summaries and Q&A answers more fluent.
