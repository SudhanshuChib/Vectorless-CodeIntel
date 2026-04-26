"""Answer synthesizer.

Takes the retrieval results (deterministic JSON slices) and produces a
final natural-language answer. Two modes:

  - LLM mode: send the question + retrieved slices to the configured LLM
    provider, with strict instructions to only use what's in the slices and
    cite file:line for every claim.
  - Deterministic mode (no LLM, or LLM disabled): build a structured plain-
    text answer from the slices using rule-based templates.

The synthesizer never invents facts. The LLM is given JSON slices and told
to refuse if the answer isn't in them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from codeintel.retrieval.query_router import ClassifiedQuery
from codeintel.summarizer.llm_provider import LLMProvider, NoOpProvider


@dataclass
class Answer:
    """The final response to a user question."""

    text: str
    citations: list[dict[str, Any]]
    category: str
    used_llm: bool


_SYSTEM_INSTRUCTIONS = """You are a code intelligence assistant. You answer
questions about a codebase using ONLY the JSON evidence provided. Never
invent facts. If the evidence doesn't contain the answer, say so clearly.

For every factual claim, cite the source as `file_path:line_start`. Use the
`citation` field of each evidence record. Keep your answer concise and direct.
Do not output JSON, code blocks, or markdown formatting unless the user asked
for code. Use plain text or short paragraphs.
"""


def synthesize(
    question: str,
    classified: ClassifiedQuery,
    results: list[dict[str, Any]],
    llm: LLMProvider,
    max_tokens: int = 600,
    temperature: float = 0.1,
) -> Answer:
    """Compose the final answer from retrieval results."""
    citations = [r["citation"] for r in results if r.get("citation")]
    used_llm = not isinstance(llm, NoOpProvider)

    # If retrieval found nothing, return a clear "not found" — never call LLM
    # with empty evidence (it would hallucinate).
    if not results:
        return Answer(
            text=(
                f"I couldn't find any matching {classified.category.value} "
                f"information for that question. Try rephrasing, or check that "
                f"the names you used appear in the codebase."
            ),
            citations=[],
            category=classified.category.value,
            used_llm=False,
        )

    if not used_llm:
        return Answer(
            text=_deterministic_answer(classified, results),
            citations=citations,
            category=classified.category.value,
            used_llm=False,
        )

    # LLM mode — build a compact prompt and call.
    prompt = _build_llm_prompt(question, classified, results)
    try:
        text = llm.generate(prompt, max_tokens=max_tokens, temperature=temperature)
    except Exception as exc:
        # On any LLM failure, fall back to deterministic mode.
        return Answer(
            text=(
                f"[LLM unavailable: {exc}]\n\n"
                + _deterministic_answer(classified, results)
            ),
            citations=citations,
            category=classified.category.value,
            used_llm=False,
        )
    return Answer(
        text=text.strip(),
        citations=citations,
        category=classified.category.value,
        used_llm=True,
    )


# =========================================================================
# LLM prompt construction
# =========================================================================


def _build_llm_prompt(
    question: str, classified: ClassifiedQuery, results: list[dict[str, Any]]
) -> str:
    """Build a self-contained prompt: instructions + question + evidence."""
    # Each result becomes a small, compact JSON block. We strip large fields
    # like full snippets where possible to save tokens.
    compact = []
    for i, r in enumerate(results, start=1):
        compact.append({
            "evidence_id": i,
            "kind": r.get("kind"),
            "score": round(r.get("score", 0), 2),
            "data": _shrink_for_prompt(r.get("data", {})),
            "citation": r.get("citation", {}),
        })

    return (
        f"{_SYSTEM_INSTRUCTIONS}\n\n"
        f"User's question (classified as `{classified.category.value}`):\n"
        f"  {question}\n\n"
        f"JSON evidence (use ONLY this to answer):\n"
        f"{json.dumps(compact, indent=2)[:8000]}\n\n"
        f"Answer the question using only the evidence above. "
        f"Cite each fact as `file_path:line_start`. If the evidence is "
        f"insufficient, say so clearly. Plain text only — no markdown."
    )


def _shrink_for_prompt(data: dict[str, Any]) -> dict[str, Any]:
    """Truncate verbose fields to keep prompt tokens reasonable."""
    out = {}
    for k, v in data.items():
        if isinstance(v, str) and len(v) > 400:
            out[k] = v[:400] + "..."
        else:
            out[k] = v
    return out


# =========================================================================
# Deterministic-mode answers
# =========================================================================


def _deterministic_answer(
    classified: ClassifiedQuery, results: list[dict[str, Any]]
) -> str:
    """Build a plain-text answer from results without an LLM."""
    lines: list[str] = []
    cat = classified.category.value

    # Heading line.
    lines.append(f"Found {len(results)} result(s) for your {cat} question.")
    lines.append("")

    for i, r in enumerate(results, start=1):
        kind = r.get("kind", "result")
        data = r.get("data", {})
        cite = r.get("citation", {})
        cite_str = _format_citation(cite)
        lines.append(f"{i}. {_format_kind(kind, data)}{cite_str}")

    lines.append("")
    lines.append("(Enable LLM mode for a synthesized natural-language answer.)")
    return "\n".join(lines)


def _format_kind(kind: str, data: dict[str, Any]) -> str:
    """Per-kind one-line summary."""
    if kind == "component_location":
        sig = data.get("signature") or data.get("name", "")
        return f"{data.get('type', 'component')}: {sig}"
    if kind == "dependency_caller":
        resolved = "" if data.get("resolved") else " (unresolved)"
        return f"{data['caller']} {data['relationship']} {data['callee']}{resolved}"
    if kind == "dependency_callee":
        resolved = "" if data.get("resolved") else " (unresolved)"
        return f"{data['caller']} {data['relationship']} {data['callee']}{resolved}"
    if kind == "lineage_edge":
        return (
            f"{data.get('source')} → {data.get('target')} "
            f"[{data.get('confidence')}]"
        )
    if kind == "config_key":
        if data.get("is_sensitive"):
            return f"{data['key_path']} = ***MASKED***"
        return f"{data['key_path']} = {data.get('value')}"
    if kind == "test_coverage":
        covers = ", ".join(data.get("covers", []))
        return f"Test {data['test_name']} ({data.get('framework')}) covers: {covers or '(none resolved)'}"
    if kind == "sql_artifact":
        return (
            f"{data.get('operation', '?').upper()} via {data.get('execution_function')}"
            f" — reads {data.get('tables_read')}, writes {data.get('tables_written')}"
        )
    if kind == "entry_point":
        return f"{data.get('kind')}: {data.get('description', '')}"
    if kind == "structure_overview":
        langs = ", ".join(data.get("languages", []))
        return (
            f"{data.get('project_name')} — {data.get('project_type', 'unknown')} "
            f"in {langs}, {data.get('n_files')} files, "
            f"{data.get('n_components')} components, "
            f"{data.get('n_entry_points')} entry points."
        )
    if kind == "component_summary":
        return f"{data.get('type')}: {data.get('name')} — {data.get('summary')}"
    if kind == "project_summary":
        return data.get("purpose") or "(no project summary available)"
    if kind == "component":
        return f"{data.get('type')}: {data.get('name')}"
    if kind == "file":
        return f"file ({data.get('type')}): {data.get('path')}"
    return str(data)


def _format_citation(cite: dict[str, Any]) -> str:
    """Inline citation appended to a result line."""
    if not cite:
        return ""
    path = cite.get("file_path")
    line = cite.get("line_start")
    if path and line:
        return f"  →  {path}:{line}"
    if path:
        return f"  →  {path}"
    return ""
