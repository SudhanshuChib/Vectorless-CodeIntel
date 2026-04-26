"""R Markdown (.Rmd) parser.

R Markdown files mix narrative prose with fenced code chunks like:

    ```{r chunk-name, echo=FALSE}
    library(dplyr)
    df %>% filter(x > 0)
    ```

    ```{python}
    import pandas as pd
    df = pd.read_csv("...")
    ```

Per Req 8.5, each chunk becomes a NotebookCell artifact (we reuse the same
schema as Jupyter), and code chunks are re-parsed with the appropriate
language parser. The text between chunks is captured as markdown cells.
"""

from __future__ import annotations

import re
from pathlib import Path

from codeintel.parsers.base import BaseParser, ParseOutcome
from codeintel.parsers.python_parser import PythonParser
from codeintel.schema.artifacts import NotebookCell
from codeintel.utils.ids import cell_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


# Match a code chunk header: ```{lang chunk-name, opt=val, ...}
# Captures (language, chunk_options_string).
_CHUNK_OPEN_RE = re.compile(
    r"^[ \t]*```\s*\{\s*([a-zA-Z][a-zA-Z0-9_-]*)\s*([^}]*)\}\s*$",
    re.MULTILINE,
)

# Match a chunk closing fence.
_CHUNK_CLOSE_RE = re.compile(r"^[ \t]*```\s*$", re.MULTILINE)


class RMarkdownParser(BaseParser):
    """R Markdown parser. Splits on code chunks and recurses per language."""

    name = "rmarkdown"

    def __init__(
        self,
        python_parser: PythonParser | None = None,
        max_snippet_lines: int = 200,
    ) -> None:
        self._py_parser = python_parser or PythonParser(max_snippet_lines=max_snippet_lines)
        self._r_parser = None
        self.max_snippet_lines = max_snippet_lines

    def _get_r_parser(self):
        if self._r_parser is None:
            from codeintel.parsers.r_parser import RParser
            self._r_parser = RParser(max_snippet_lines=self.max_snippet_lines)
        return self._r_parser

    def parse(self, file_path: Path, relative_path: str) -> ParseOutcome:
        outcome = ParseOutcome()
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            outcome.parse_error = f"Could not read R Markdown file: {exc}"
            return outcome

        outcome.line_count = text.count("\n") + 1

        # Split the document into prose / chunks. We track line numbers so
        # extracted components point back to the right line in the .Rmd.
        chunks = _split_chunks(text)

        for cell_index, chunk in enumerate(chunks):
            chunk_id = cell_id(relative_path, cell_index)

            if chunk["kind"] == "prose":
                outcome.notebook_cells.append(
                    NotebookCell(
                        cell_id=chunk_id,
                        notebook_path=relative_path,
                        cell_index=cell_index,
                        cell_type="markdown",
                        language="markdown",
                        source=chunk["source"],
                        magics=[],
                        component_ids=[],
                    )
                )
                continue

            # It's a code chunk.
            cell = NotebookCell(
                cell_id=chunk_id,
                notebook_path=relative_path,
                cell_index=cell_index,
                cell_type="code",
                language=chunk["language"].lower(),
                source=chunk["source"],
                magics=_chunk_options_to_tags(chunk["options"]),
                component_ids=[],
            )
            outcome.notebook_cells.append(cell)

            comps = self._parse_chunk_source(
                chunk["source"], chunk["language"], relative_path, cell_index, outcome
            )
            cell.component_ids = [c.component_id for c in comps]

        return outcome

    def _parse_chunk_source(
        self,
        source: str,
        language: str,
        relative_path: str,
        cell_index: int,
        outcome: ParseOutcome,
    ) -> list:
        """Re-parse a chunk's source with the right language parser."""
        if not source.strip():
            return []

        import os
        import tempfile

        lang = language.lower()
        if lang in {"r", "rscript"}:
            try:
                parser = self._get_r_parser()
                suffix = ".R"
            except (ImportError, RuntimeError) as exc:
                log.debug("R parser unavailable for chunk %d: %s", cell_index, exc)
                return []
        elif lang in {"python", "py"}:
            parser = self._py_parser
            suffix = ".py"
        else:
            # sql, bash, julia, etc. — Phase 3+
            return []

        chunk_relative_path = f"{relative_path}#chunk{cell_index}"
        temp_path = None
        try:
            fd, temp_path = tempfile.mkstemp(suffix=suffix, prefix=f"chunk_{cell_index}_")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(source)
            chunk_outcome = parser.parse(Path(temp_path), chunk_relative_path)
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

        # Tag components with the .Rmd path and a chunk-origin note.
        for comp in chunk_outcome.components:
            comp.file_path = relative_path
            comp.confidence.reason = (
                (comp.confidence.reason or "")
                + f" | extracted from R Markdown chunk {cell_index}."
            )

        outcome.components.extend(chunk_outcome.components)
        outcome.relationships.extend(chunk_outcome.relationships)
        return chunk_outcome.components


# =========================================================================
# Module-level helpers
# =========================================================================


def _split_chunks(text: str) -> list[dict]:
    """Split an .Rmd file into a sequence of {prose | code-chunk} blocks.

    Returns a list of dicts:
      {kind: "prose", source: str}
      {kind: "code",  language: str, options: str, source: str}
    """
    out: list[dict] = []
    pos = 0
    for m in _CHUNK_OPEN_RE.finditer(text):
        # Anything before this open fence is prose.
        if m.start() > pos:
            prose = text[pos:m.start()]
            if prose.strip():
                out.append({"kind": "prose", "source": prose})

        language = m.group(1)
        options = m.group(2).strip()

        # Find the matching closing fence after this open fence.
        body_start = m.end() + 1  # skip the newline after the fence
        close_match = _CHUNK_CLOSE_RE.search(text, body_start)
        if close_match is None:
            # Unclosed chunk — capture to EOF and stop.
            out.append(
                {
                    "kind": "code",
                    "language": language,
                    "options": options,
                    "source": text[body_start:],
                }
            )
            pos = len(text)
            break

        body = text[body_start:close_match.start()]
        # Trim a single trailing newline that's part of the fence boundary.
        if body.endswith("\n"):
            body = body[:-1]

        out.append(
            {
                "kind": "code",
                "language": language,
                "options": options,
                "source": body,
            }
        )
        pos = close_match.end()

    # Any trailing prose.
    if pos < len(text):
        rest = text[pos:]
        if rest.strip():
            out.append({"kind": "prose", "source": rest})

    return out


def _chunk_options_to_tags(options: str) -> list[str]:
    """Convert a chunk options string ('echo=FALSE, eval=TRUE') into a tag list.

    These show up in the NotebookCell.magics field so users can filter by
    chunk attributes (e.g. find all `eval=FALSE` chunks).
    """
    if not options:
        return []
    tags: list[str] = []
    # Drop the chunk name if present (first comma-separated token without `=`)
    parts = [p.strip() for p in options.split(",")]
    for i, part in enumerate(parts):
        if not part:
            continue
        if i == 0 and "=" not in part:
            tags.append(f"chunk_name={part}")
        else:
            tags.append(part)
    return tags
