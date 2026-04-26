"""Vectorless retrieval and Q&A (Phase 5).

A deterministic query router classifies the user's question into a category
(location / dependency / lineage / config / tests / sql / entry / structure
/ summary), runs the matching handler to fetch JSON slices, then an LLM
synthesizer composes the final natural-language answer with citations.
"""

from codeintel.retrieval.handlers import retrieve
from codeintel.retrieval.qa import answer_question, retrieve_only
from codeintel.retrieval.query_router import (
    ClassifiedQuery,
    QueryCategory,
    classify,
)
from codeintel.retrieval.synthesizer import Answer, synthesize

__all__ = [
    "Answer",
    "ClassifiedQuery",
    "QueryCategory",
    "answer_question",
    "classify",
    "retrieve",
    "retrieve_only",
    "synthesize",
]
