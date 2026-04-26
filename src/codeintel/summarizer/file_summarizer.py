"""File-level summarization.

Produces a 2-3 sentence summary for each file based on its components.
"""

from __future__ import annotations

from codeintel.schema import Component, FileRecord
from codeintel.summarizer.llm_provider import LLMProvider, NoOpProvider
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


def summarize_file(
    file_record: FileRecord,
    all_components: list[Component],
    llm: LLMProvider,
    temperature: float = 0.1,
    max_tokens: int = 200,
) -> str:
    """Generate a 2-3 sentence summary for a file.

    If LLM is NoOp, falls back to a rule-based summary.
    """
    if isinstance(llm, NoOpProvider):
        return _rule_based_file_summary(file_record, all_components)

    # Gather components belonging to this file
    file_components = [c for c in all_components if c.component_id in file_record.component_ids]

    if not file_components:
        return f"File '{file_record.relative_path}' contains no extracted components."

    prompt = _build_file_prompt(file_record, file_components)
    summary = llm.generate(prompt, max_tokens=max_tokens, temperature=temperature)
    return summary.strip()


def _build_file_prompt(file_record: FileRecord, components: list[Component]) -> str:
    """Construct the LLM prompt for file summarization."""
    comp_list = "\n".join(
        f"  - {c.component_type.value}: {c.name} (line {c.line_start})"
        for c in components[:10]  # top 10 to avoid token bloat
    )
    if len(components) > 10:
        comp_list += f"\n  ... and {len(components) - 10} more"

    return f"""Summarize this file in 2-3 sentences.

File: {file_record.relative_path}
Type: {file_record.file_type.value}
Lines: {file_record.line_count or 'unknown'}
Components ({len(components)}):
{comp_list}

Provide a concise summary describing what this file does:"""


def _rule_based_file_summary(file_record: FileRecord, all_components: list[Component]) -> str:
    """Fallback: simple component count and type listing."""
    file_components = [c for c in all_components if c.component_id in file_record.component_ids]

    if not file_components:
        return f"File '{file_record.relative_path}' ({file_record.file_type.value}) contains no components."

    # Count by type
    from collections import Counter
    type_counts = Counter(c.component_type.value for c in file_components)
    type_str = ", ".join(f"{count} {kind}(s)" for kind, count in type_counts.items())

    return (
        f"File '{file_record.relative_path}' ({file_record.file_type.value}, "
        f"{file_record.line_count or '?'} lines) defines {type_str}."
    )
