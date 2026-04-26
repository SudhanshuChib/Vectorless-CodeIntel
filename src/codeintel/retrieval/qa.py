"""High-level Q&A entry point.

The full pipeline:
  1. Classify the user's question (deterministic, no LLM).
  2. Run the matching handler against the JSON intelligence (deterministic).
  3. Synthesize the answer (LLM if enabled, deterministic templates otherwise).

This is what `codeintel ask` and the Streamlit UI both call.
"""

from __future__ import annotations

from typing import Any

from codeintel.retrieval.handlers import retrieve
from codeintel.retrieval.query_router import classify
from codeintel.retrieval.synthesizer import Answer, synthesize
from codeintel.schema import CodeIntelligence
from codeintel.summarizer.llm_provider import LLMProvider, NoOpProvider


def answer_question(
    intel: CodeIntelligence,
    question: str,
    llm: LLMProvider | None = None,
    max_tokens: int = 600,
    temperature: float = 0.1,
) -> Answer:
    """Answer a question against an indexed JSON intelligence document."""
    if llm is None:
        llm = NoOpProvider()
    classified = classify(question)
    results = retrieve(intel, classified)
    return synthesize(
        question=question,
        classified=classified,
        results=results,
        llm=llm,
        max_tokens=max_tokens,
        temperature=temperature,
    )


def retrieve_only(
    intel: CodeIntelligence, question: str
) -> tuple[str, list[dict[str, Any]]]:
    """Run classification + retrieval, return (category, results) without synthesis.

    Used by the Streamlit UI to display structured results before any LLM
    summarization.
    """
    classified = classify(question)
    results = retrieve(intel, classified)
    return classified.category.value, results
