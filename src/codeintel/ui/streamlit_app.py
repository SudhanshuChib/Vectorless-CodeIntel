"""Streamlit UI for the Code Intelligence layer.

Run via:
  codeintel ui code_intelligence.json

The UI loads a single JSON file produced by `codeintel index` and offers:
  - Overview: project stats, summary, entry points
  - File Explorer: tree of files with their components
  - Components: filterable list with snippets
  - Q&A: vectorless retrieval with optional LLM synthesis
  - Visualizations: Mermaid + PyVis interactive graph

This file is launched indirectly via `streamlit run`. We accept the JSON
path through Streamlit's query params or environment variable so the launch
command stays simple.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import streamlit as st

from codeintel.retrieval import answer_question, retrieve_only
from codeintel.schema import CodeIntelligence
from codeintel.summarizer.llm_provider import NoOpProvider, get_provider
from codeintel.visualization import mermaid


# =============================================================================
# Page setup
# =============================================================================


st.set_page_config(
    page_title="Code Intelligence",
    page_icon="🧭",
    layout="wide",
    initial_sidebar_state="expanded",
)


# =============================================================================
# Helpers
# =============================================================================


@st.cache_data(show_spinner="Loading code intelligence...")
def load_intel(path: str) -> dict:
    """Load and return the raw JSON dict (cached). We keep it as a dict to
    avoid re-validating with Pydantic on every reload — the Streamlit UI
    only reads, never writes."""
    text = Path(path).read_text(encoding="utf-8")
    return json.loads(text)


@st.cache_resource(show_spinner=False)
def load_intel_pydantic(path: str) -> CodeIntelligence:
    """Pydantic-validated version. Used for the Q&A path which expects the
    typed model."""
    text = Path(path).read_text(encoding="utf-8")
    return CodeIntelligence.model_validate_json(text)


def find_intel_path() -> str | None:
    """Resolve the JSON path from query params, env var, or sidebar input."""
    qp = st.query_params.get("intel")
    if qp:
        return qp
    env = os.environ.get("CODEINTEL_JSON")
    if env:
        return env
    return None


def _render_mermaid(source: str) -> None:
    """Render a Mermaid diagram string in Streamlit using mermaid.js CDN.

    The Mermaid library is finicky — if a diagram has characters in labels
    that overlap its syntax, it errors out with a 'Syntax error in text'
    message. We harden against this by:
      1. HTML-escaping content so chars like < and & don't get re-interpreted
         by the iframe before mermaid.js parses them.
      2. Showing the Mermaid source under a collapsed expander so users can
         inspect / copy it if rendering fails.
    """
    from html import escape

    # The diagram source goes inside a <pre class="mermaid"> block. We escape
    # only the chars that browsers would otherwise interpret as HTML — the
    # mermaid library handles & and < itself for its own internal escaping.
    escaped = escape(source, quote=False)
    html = f"""
    <pre class="mermaid">
{escaped}
    </pre>
    <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
    <script>
      mermaid.initialize({{
        startOnLoad: true,
        securityLevel: 'loose',
        theme: 'default',
        maxTextSize: 200000
      }});
    </script>
    """
    st.components.v1.html(html, height=600, scrolling=True)
    with st.expander("Show Mermaid source (useful if the diagram fails to render)"):
        st.code(source, language="text")


# =============================================================================
# Sidebar — load JSON + LLM toggle
# =============================================================================


with st.sidebar:
    st.title("🧭 Code Intelligence")

    default_path = find_intel_path() or "code_intelligence.json"
    json_path = st.text_input("JSON path", value=default_path)

    if not Path(json_path).is_file():
        st.error(f"File not found: {json_path}")
        st.stop()

    intel_dict = load_intel(json_path)

    # LLM toggle
    st.divider()
    use_llm = st.toggle(
        "LLM synthesis for Q&A",
        value=False,
        help="If enabled, the Q&A tab uses your configured LLM to compose answers. "
             "Otherwise, returns structured deterministic results.",
    )
    if use_llm:
        st.caption("Provider read from `config/default.yaml` and env var.")

    st.divider()
    proj = intel_dict["project_metadata"]
    st.metric("Project", proj["project_name"])
    st.caption(f"Indexed at: {proj['indexed_at']}")
    st.caption(f"Languages: {', '.join(proj.get('primary_languages') or [])}")


# =============================================================================
# Main tabs
# =============================================================================


tabs = st.tabs([
    "📊 Overview",
    "📁 Files",
    "🧩 Components",
    "💬 Q&A",
    "🗺️ Visualizations",
    "📋 SQL & Lineage",
])


# ---------------- Overview ----------------
with tabs[0]:
    st.header("Project Overview")

    proj_summary = intel_dict.get("summaries", {}).get("project", {})
    if proj_summary.get("purpose"):
        st.info(proj_summary["purpose"])

    cols = st.columns(5)
    cols[0].metric("Files", len(intel_dict.get("files", [])))
    cols[1].metric("Components", len(intel_dict.get("components", [])))
    cols[2].metric("Relationships", len(intel_dict.get("relationships", [])))
    cols[3].metric("Entry points", len(intel_dict.get("entry_points", [])))
    cols[4].metric("Tests", len(intel_dict.get("tests", [])))

    cols2 = st.columns(5)
    cols2[0].metric("SQL artifacts", len(intel_dict.get("sql_artifacts", [])))
    cols2[1].metric("Config keys", len(intel_dict.get("configuration_artifacts", [])))
    cols2[2].metric("Lineage edges", len(intel_dict.get("data_lineage", [])))
    cols2[3].metric("Notebook cells", len(intel_dict.get("runtime_artifacts", [])))
    cols2[4].metric("Parse errors",
                    len(intel_dict.get("index_metadata", {}).get("parsing_errors", [])))

    st.divider()
    st.subheader("Entry points")
    eps = intel_dict.get("entry_points", [])
    if not eps:
        st.caption("No entry points detected.")
    for ep in eps[:50]:
        st.markdown(
            f"- **{ep['kind']}** — `{ep['file_path']}` "
            f"{'— ' + ep.get('description', '') if ep.get('description') else ''}"
        )

    if proj_summary.get("major_modules"):
        st.divider()
        st.subheader("Major modules")
        st.write(", ".join(proj_summary["major_modules"]))

# ---------------- Files ----------------
with tabs[1]:
    st.header("File Explorer")
    files = intel_dict.get("files", [])
    file_filter = st.text_input("Filter by path or type", value="")
    file_filter_lc = file_filter.lower()

    rows = []
    for f in files:
        if file_filter_lc and (
            file_filter_lc not in f["relative_path"].lower()
            and file_filter_lc not in f["file_type"]
        ):
            continue
        rows.append({
            "path": f["relative_path"],
            "type": f["file_type"],
            "size": f["size_bytes"],
            "lines": f.get("line_count") or 0,
            "components": len(f.get("component_ids") or []),
            "parsed": "✅" if f.get("parsed") else "—",
            "summary": (f.get("summary") or "")[:120],
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)

# ---------------- Components ----------------
with tabs[2]:
    st.header("Components")
    components = intel_dict.get("components", [])

    col_a, col_b = st.columns([2, 1])
    with col_a:
        comp_filter = st.text_input("Filter by name, file, or summary", value="")
    with col_b:
        types = sorted({c["component_type"] for c in components})
        type_filter = st.multiselect("Component type", options=types, default=types)

    flt = comp_filter.lower()
    filtered = [
        c for c in components
        if c["component_type"] in type_filter
        and (not flt
             or flt in c["name"].lower()
             or flt in c["file_path"].lower()
             or flt in (c.get("summary") or "").lower())
    ]

    st.caption(f"{len(filtered)} of {len(components)} components")

    # Show a compact table first.
    rows = []
    for c in filtered[:300]:
        rows.append({
            "name": c["name"],
            "type": c["component_type"],
            "lang": c["language"],
            "location": f"{c['file_path']}:{c['line_start']}",
            "summary": (c.get("summary") or "")[:120],
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)

    if len(filtered) > 300:
        st.warning(f"Showing first 300 of {len(filtered)}. Refine the filter to see more.")

    # Detail expander for a selected component.
    name_options = [c["name"] for c in filtered[:300]]
    if name_options:
        selected = st.selectbox("Inspect a component", options=[""] + name_options)
        if selected:
            comp = next(c for c in filtered if c["name"] == selected)
            st.markdown(f"### {comp['name']}  *({comp['component_type']})*")
            st.markdown(f"**Location:** `{comp['file_path']}:{comp['line_start']}`")
            if comp.get("signature"):
                st.code(comp["signature"], language=comp["language"])
            if comp.get("summary"):
                st.markdown(f"**Summary:** {comp['summary']}")
            if comp.get("docstring"):
                st.markdown(f"**Docstring:** {comp['docstring']}")
            if comp.get("snippet"):
                st.markdown("**Snippet:**")
                st.code(comp["snippet"], language=comp["language"])
            if comp.get("internal_calls"):
                st.markdown(f"**Calls:** {', '.join(comp['internal_calls'][:20])}")
            if comp.get("external_libraries_used"):
                st.markdown(f"**Libraries:** {', '.join(comp['external_libraries_used'])}")

# ---------------- Q&A ----------------
with tabs[3]:
    st.header("Ask a Question")
    st.caption(
        "Vectorless retrieval — your question is classified, the JSON is "
        "queried deterministically, and the answer is returned with citations."
    )

    examples = [
        "Where is the main function?",
        "What does load_data do?",
        "What calls clean_data?",
        "Show me the data lineage for raw_data.csv",
        "What config keys are used?",
        "What tests cover the model?",
        "What SQL queries touch the users table?",
        "How do I run this?",
        "Give me a structure overview.",
    ]
    with st.expander("Example questions"):
        for ex in examples:
            st.markdown(f"- {ex}")

    question = st.text_input(
        "Your question",
        placeholder="e.g. Where is the data loader defined?",
    )

    if question:
        try:
            intel_pyd = load_intel_pydantic(json_path)
        except Exception as exc:
            st.error(f"Could not load JSON as a typed model: {exc}")
            st.stop()

        # Always run deterministic retrieval first, surface those results.
        category, results = retrieve_only(intel_pyd, question)
        st.markdown(f"**Category:** `{category}`  •  **Results:** {len(results)}")

        if not results:
            st.warning("No matches found. Try different terms.")
        else:
            # Build the LLM provider on demand.
            if use_llm:
                # Read config from default + env. We import here to avoid
                # cycles at module load.
                from codeintel.config import load_config
                try:
                    cfg = load_config(None)
                    cfg["llm"]["enabled"] = True
                    llm = get_provider(cfg)
                except Exception as exc:
                    st.error(f"Could not init LLM: {exc}")
                    llm = NoOpProvider()
            else:
                llm = NoOpProvider()

            with st.spinner("Synthesizing answer..."):
                answer = answer_question(intel_pyd, question, llm=llm)

            st.markdown("### Answer")
            mode_badge = "🤖 LLM" if answer.used_llm else "📋 Deterministic"
            st.caption(f"Mode: {mode_badge}")
            st.write(answer.text)

            if answer.citations:
                with st.expander(f"Citations ({len(answer.citations)})"):
                    for cite in answer.citations[:30]:
                        path = cite.get("file_path") or "?"
                        line = cite.get("line_start")
                        loc = f"{path}:{line}" if line else path
                        st.markdown(f"- `{loc}`")

            with st.expander("Raw retrieval results (JSON)"):
                st.json(results)

# ---------------- Visualizations ----------------
with tabs[4]:
    st.header("Visualizations")

    # Mermaid via streamlit_mermaid if available; fall back to embedded HTML.
    diagrams_to_show = st.multiselect(
        "Pick diagrams to render",
        options=["Repository tree", "Execution flow", "Data lineage", "Test coverage"],
        default=["Execution flow", "Data lineage"],
    )

    intel_pyd = load_intel_pydantic(json_path)

    if "Repository tree" in diagrams_to_show:
        st.subheader("Repository tree")
        _render_mermaid(mermaid.repo_tree(intel_pyd))
    if "Execution flow" in diagrams_to_show:
        st.subheader("Execution flow")
        _render_mermaid(mermaid.execution_flow(intel_pyd))
    if "Data lineage" in diagrams_to_show:
        st.subheader("Data lineage")
        _render_mermaid(mermaid.data_lineage(intel_pyd))
    if "Test coverage" in diagrams_to_show:
        st.subheader("Test coverage")
        _render_mermaid(mermaid.test_coverage(intel_pyd))

    st.divider()
    st.subheader("Interactive component graph (PyVis)")
    if st.button("Generate interactive graph"):
        try:
            from codeintel.visualization import component_graph_html
            with st.spinner("Rendering graph..."):
                html = component_graph_html(intel_pyd, output_path=None,
                                            height_px=700, max_nodes=200)
            st.components.v1.html(html, height=720, scrolling=True)
        except ImportError as exc:
            st.error(f"{exc}")

# ---------------- SQL & Lineage ----------------
with tabs[5]:
    st.header("SQL & Data Lineage")

    sql_artifacts = intel_dict.get("sql_artifacts", [])
    if sql_artifacts:
        st.subheader(f"SQL Artifacts ({len(sql_artifacts)})")
        sql_filter = st.text_input("Filter SQL", value="", key="sql_filter")
        rows = []
        for s in sql_artifacts:
            haystack = (
                (s.get("sql_text") or "")
                + " " + " ".join(s.get("tables_read") or [])
                + " " + " ".join(s.get("tables_written") or [])
            ).lower()
            if sql_filter and sql_filter.lower() not in haystack:
                continue
            rows.append({
                "operation": s["operation"],
                "tables_read": ", ".join(s.get("tables_read") or []),
                "tables_written": ", ".join(s.get("tables_written") or []),
                "executor": s.get("execution_function"),
                "file": s["defining_file_path"],
            })
        st.dataframe(rows[:200], use_container_width=True, hide_index=True)
    else:
        st.caption("No SQL artifacts in this index.")

    st.divider()
    lineage = intel_dict.get("data_lineage", [])
    if lineage:
        st.subheader(f"Lineage edges ({len(lineage)})")
        rows = []
        for e in lineage[:200]:
            rows.append({
                "source": e["source"],
                "→": "→",
                "target": e["target"],
                "confidence": e["confidence"]["level"],
                "description": (e.get("description") or "")[:100],
            })
        st.dataframe(rows, use_container_width=True, hide_index=True)
    else:
        st.caption("No lineage edges in this index.")