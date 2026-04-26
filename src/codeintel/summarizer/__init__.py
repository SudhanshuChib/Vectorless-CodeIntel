"""Summarization (Phase 4).

The summarizer pulls completed JSON slices and produces component-, file-, and
project-level summaries via a configurable LLM provider (OpenAI / Anthropic /
Ollama / no-op). All summaries are stored in `summaries.*` and on each
component's `summary` field, never replacing raw extracted facts.
"""

from codeintel.summarizer.component_summarizer import summarize_component
from codeintel.summarizer.file_summarizer import summarize_file
from codeintel.summarizer.llm_provider import LLMProvider, get_provider
from codeintel.summarizer.project_summarizer import summarize_project

__all__ = [
    "LLMProvider",
    "get_provider",
    "summarize_component",
    "summarize_file",
    "summarize_project",
]
