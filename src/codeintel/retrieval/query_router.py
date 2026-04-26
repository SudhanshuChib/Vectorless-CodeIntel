"""Question classifier / router.

Maps a free-form question to one of the retrieval categories from Section 8.14
of the spec. Each category has a dedicated handler that returns structured
JSON slices (no embeddings, no fuzzy matching).

Categories:
  - location:    "where is X defined", "find function Y"
  - dependency:  "what calls X", "what does X depend on"
  - lineage:     "where does table T come from", "data flow for X"
  - config:      "where is config key K used", "what reads from .env"
  - test:        "is X tested", "what tests cover Y"
  - sql:         "what queries touch table T", "show me SQL that..."
  - entry:       "how do I run this", "what's the entry point"
  - structure:   "what's in this codebase", "show me the modules"
  - summary:     "what does X do", "explain Y"
  - generic:     anything else (falls through to broad search)

Classification is purely keyword/regex-based. We deliberately don't use an
LLM here — that would defeat the "vectorless" property and add latency.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class QueryCategory(str, Enum):
    LOCATION = "location"
    DEPENDENCY = "dependency"
    LINEAGE = "lineage"
    CONFIG = "config"
    TEST = "test"
    SQL = "sql"
    ENTRY = "entry"
    STRUCTURE = "structure"
    SUMMARY = "summary"
    GENERIC = "generic"


@dataclass
class ClassifiedQuery:
    """The result of classifying a user question."""

    category: QueryCategory
    target_terms: list[str]  # extracted terms (component names, table names, etc.)
    raw_question: str


# Pattern → category mapping. Patterns are tried in order; first match wins.
# Each tuple is (regex, category).
_PATTERNS: list[tuple[re.Pattern, QueryCategory]] = [
    # Lineage (most specific — needs to fire before "where")
    (re.compile(r"\b(lineage|data\s+flow|where\s+does.*come\s+from|"
                r"what\s+writes\s+to|what\s+reads\s+from)\b", re.I),
     QueryCategory.LINEAGE),
    # SQL
    (re.compile(r"\b(sql|query|queries|select|insert|update|delete\s+from)\b", re.I),
     QueryCategory.SQL),
    # Tests
    (re.compile(r"\b(test|tested|coverage|tests?\s+cover)\b", re.I), QueryCategory.TEST),
    # Config
    (re.compile(r"\b(config|configuration|setting|env\s+var|environment\s+variable|"
                r"yaml|toml|\.env)\b", re.I),
     QueryCategory.CONFIG),
    # Entry points — must NOT match "where is the main function" (that's location).
    (re.compile(r"\b(how\s+do\s+I\s+run|how\s+to\s+run|entry\s+point|"
                r"start\s+(the\s+)?app|what\s+runs|how\s+is\s+this\s+run)\b", re.I),
     QueryCategory.ENTRY),
    # Dependencies / call graph
    (re.compile(r"\b(calls?|callers?|depend|dependency|dependencies|uses?|imports?|"
                r"who\s+(calls|uses)|what\s+calls)\b", re.I),
     QueryCategory.DEPENDENCY),
    # Location queries
    (re.compile(r"\b(where\s+is|where\s+are|find\s+(the|all)?|locate|defined?\s+at)\b", re.I),
     QueryCategory.LOCATION),
    # Structure / overview
    (re.compile(r"\b(structure|overview|what.+(in\s+this|codebase|project)|modules?|"
                r"organization)\b", re.I),
     QueryCategory.STRUCTURE),
    # Summary / explain — last because it's broad
    (re.compile(r"\b(what\s+does|what\s+is\s+the.*(purpose|role)|explain|"
                r"describe|summarize|what.s\s+the\s+goal)\b", re.I),
     QueryCategory.SUMMARY),
]


# Heuristic: extract token-like words (variable/function/table names) from the question.
# We skip common stop-words. Quoted strings are pulled out whole.
_QUOTED_RE = re.compile(r"['\"]([^'\"]+)['\"]")
_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_./-]{2,}")
_STOPWORDS = {
    "the", "what", "where", "when", "how", "why", "does", "is", "are",
    "do", "can", "could", "should", "would", "this", "that", "these", "those",
    "all", "any", "for", "from", "with", "have", "has", "and", "or", "but",
    "function", "method", "class", "module", "file", "code", "codebase",
    "find", "show", "tell", "give", "list", "explain", "describe", "summarize",
    "who", "which", "test", "tested", "calls", "called", "uses", "used",
    "config", "configuration", "lineage", "queries", "query", "sql",
    "depend", "dependency", "dependencies", "import", "imports",
    "structure", "overview", "modules", "organization",
    "main", "entry", "point", "run", "running", "start", "app",
    "purpose", "role", "goal",
    "yaml", "toml", "env",
    "data", "flow", "comes",
    "writes", "reads",
    "where", "located", "defined",
}


def classify(question: str) -> ClassifiedQuery:
    """Classify a user question and pull out target terms."""
    q = question.strip()
    if not q:
        return ClassifiedQuery(QueryCategory.GENERIC, [], q)

    # Match category by pattern; first hit wins.
    category = QueryCategory.GENERIC
    for pattern, cat in _PATTERNS:
        if pattern.search(q):
            category = cat
            break

    # Pull terms.
    target_terms: list[str] = []
    seen: set[str] = set()
    for match in _QUOTED_RE.finditer(q):
        term = match.group(1).strip()
        if term and term.lower() not in seen:
            seen.add(term.lower())
            target_terms.append(term)
    for match in _TOKEN_RE.finditer(q):
        term = match.group(0)
        # Keep dotted/path-like tokens whole (e.g. pd.read_csv, src.utils).
        if term.lower() in _STOPWORDS:
            continue
        if term.lower() in seen:
            continue
        seen.add(term.lower())
        target_terms.append(term)

    return ClassifiedQuery(category=category, target_terms=target_terms, raw_question=q)
