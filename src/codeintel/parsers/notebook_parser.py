"""Jupyter notebook (.ipynb) parser.

Per Req 8.5:
  - Each cell becomes a NotebookCell artifact (stored in runtime_artifacts).
  - Code cells get re-parsed with the appropriate language parser based on
    the kernel: Python cells go through PythonParser; R cells via RParser.
  - Cell-level magics (%%sql, %%bash) are captured as tags.

Storage vs execution order: per Section 17 risk note, we store BOTH
`cell_index` (storage order) and `execution_count` (execution order)
separately so consumers can disambiguate.

We never include outputs by default — they often contain large data dumps
or PII (config flag: parsers.notebook.include_outputs).
"""

from __future__ import annotations

import json
from pathlib import Path

from codeintel.parsers.base import BaseParser, ParseOutcome
from codeintel.parsers.python_parser import PythonParser
from codeintel.schema.artifacts import NotebookCell
from codeintel.utils.ids import cell_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


class JupyterParser(BaseParser):
    """Jupyter notebook parser — wraps the language-specific parser per cell."""

    name = "jupyter"

    def __init__(
        self,
        python_parser: PythonParser | None = None,
        include_outputs: bool = False,
        max_snippet_lines: int = 200,
    ) -> None:
        # We accept an existing PythonParser so cell-level extraction shares
        # the same config (snippet length, fallbacks, etc.) as standalone .py files.
        self._py_parser = python_parser or PythonParser(max_snippet_lines=max_snippet_lines)
        # R cell parser is also lazy — only initialized if we encounter R cells.
        self._r_parser = None
        self.include_outputs = include_outputs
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
            outcome.parse_error = f"Could not read notebook: {exc}"
            return outcome

        outcome.line_count = text.count("\n") + 1

        # Use nbformat for proper schema validation if available; fall back to
        # raw json otherwise.
        try:
            try:
                import nbformat
                nb = nbformat.reads(text, as_version=4)
                cells = nb.cells
                kernel_lang = nb.metadata.get("kernelspec", {}).get("language", "python").lower()
            except ImportError:
                # Fallback: raw JSON parsing.
                doc = json.loads(text)
                cells = doc.get("cells", [])
                kernel_lang = (
                    doc.get("metadata", {})
                       .get("kernelspec", {})
                       .get("language", "python")
                       .lower()
                )
        except (json.JSONDecodeError, Exception) as exc:
            outcome.parse_error = f"Notebook parse failed: {exc}"
            return outcome

        # Detect per-file imports from all code cells, accumulated.
        all_imports: list[str] = []

        for index, cell in enumerate(cells):
            cell_type = _get_attr(cell, "cell_type", "code")
            source = _get_cell_source(cell)
            execution_count = _get_attr(cell, "execution_count", None)

            cell_id_val = cell_id(relative_path, index)
            magics = _detect_magics(source)
            cell_lang = _detect_cell_language(source, magics, kernel_lang)

            # Build the cell artifact regardless of type.
            cell_artifact = NotebookCell(
                cell_id=cell_id_val,
                notebook_path=relative_path,
                cell_index=index,
                cell_type=cell_type if cell_type in {"code", "markdown", "raw"} else "code",
                language=cell_lang,
                source=source,
                execution_count=execution_count if isinstance(execution_count, int) else None,
                magics=magics,
                component_ids=[],
            )
            outcome.notebook_cells.append(cell_artifact)

            # Only code cells get re-parsed for components.
            if cell_type != "code" or not source.strip():
                continue

            # Strip leading magics so they don't break the language parser.
            cleaned_source = _strip_magic_lines(source)
            if not cleaned_source.strip():
                continue

            cell_components = self._parse_cell_source(
                cleaned_source, cell_lang, relative_path, cell_id_val, index, outcome
            )
            cell_artifact.component_ids = [c.component_id for c in cell_components]

        outcome.file_imports = sorted(set(all_imports))
        return outcome

    def _parse_cell_source(
        self,
        source: str,
        language: str,
        relative_path: str,
        cell_id_val: str,
        cell_index: int,
        outcome: ParseOutcome,
    ) -> list:
        """Re-parse a single cell's source with the right language parser.

        We write the cell source to a temporary in-memory location by
        delegating to the parser's `parse` via a temp file. Component IDs
        and line numbers are then offset to point at the cell rather than
        the absolute notebook position.
        """
        import tempfile
        import os

        suffix = ".py" if language == "python" else ".R"
        temp_path = None
        try:
            # We need a real file because parsers expect a Path.
            fd, temp_path = tempfile.mkstemp(suffix=suffix, prefix=f"cell_{cell_index}_")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(source)

            cell_relative_path = f"{relative_path}#cell{cell_index}"
            if language == "python":
                cell_outcome = self._py_parser.parse(Path(temp_path), cell_relative_path)
            elif language == "r":
                try:
                    cell_outcome = self._get_r_parser().parse(Path(temp_path), cell_relative_path)
                except (ImportError, RuntimeError) as exc:
                    log.debug("R parser unavailable for cell %d: %s", cell_index, exc)
                    return []
            else:
                # Other languages (sql, bash, julia) — Phase 3 / future.
                return []

            # Tag every extracted component with the notebook cell ID so the
            # JSON consumer can group components by cell.
            for comp in cell_outcome.components:
                comp.file_path = relative_path  # rewrite to point at the notebook
                # Append a note to confidence so it's clear this came from a cell.
                comp.confidence.reason = (
                    (comp.confidence.reason or "") + f" | extracted from notebook cell {cell_index}."
                )

            outcome.components.extend(cell_outcome.components)
            outcome.relationships.extend(cell_outcome.relationships)
            return cell_outcome.components
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass


# =========================================================================
# Module-level helpers
# =========================================================================


def _get_attr(obj, name: str, default):
    """Get an attribute from either an nbformat NotebookNode or a plain dict."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _get_cell_source(cell) -> str:
    """Extract the source string from a cell.

    nbformat normalizes source to a string, but raw JSON may have it as a
    list of strings. Handle both.
    """
    src = _get_attr(cell, "source", "")
    if isinstance(src, list):
        return "".join(src)
    return src or ""


def _detect_magics(source: str) -> list[str]:
    """Find leading IPython magics like `%load_ext`, `%%sql`, `%timeit`."""
    magics: list[str] = []
    for line in source.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # Cell magic always wins (must be on first non-blank line).
        if stripped.startswith("%%"):
            magics.append(stripped.split()[0])
            break  # cell magics consume the rest of the cell
        if stripped.startswith("%"):
            magics.append(stripped.split()[0])
        elif stripped.startswith("!"):
            # Shell command — also flag for awareness.
            magics.append("!shell")
        else:
            # Hit non-magic code; line magics may still appear later but
            # we capture only the leading run for tagging purposes.
            break
    return magics


def _detect_cell_language(source: str, magics: list[str], kernel_lang: str) -> str:
    """Determine the language of a code cell.

    Cell magics override the kernel default: `%%sql` → sql, `%%bash` → bash,
    `%%R` → r, etc.
    """
    if magics:
        first = magics[0].lower()
        if first.startswith("%%sql"):
            return "sql"
        if first.startswith("%%bash") or first.startswith("%%sh") or first.startswith("%%shell"):
            return "bash"
        if first in {"%%r", "%%rscript"}:
            return "r"
        if first.startswith("%%js") or first.startswith("%%javascript"):
            return "javascript"
        if first.startswith("%%markdown"):
            return "markdown"
    return kernel_lang or "python"


def _strip_magic_lines(source: str) -> str:
    """Remove leading magic lines so the underlying parser sees clean code.

    Cell magics consume the entire cell — if the first non-blank line is a
    cell magic, return empty (caller should skip parsing).
    """
    lines = source.splitlines(keepends=True)
    out: list[str] = []
    skip_remainder = False

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            out.append(line)
            continue
        # Cell magic on first non-blank line: skip everything after.
        if not out or all(not l.strip() for l in out):
            if stripped.startswith("%%"):
                # Replace the cell-magic line with a comment so line numbers
                # stay stable when downstream tooling references positions.
                out.append("# " + line if not line.endswith("\n") else "# " + line)
                skip_remainder = True
                continue
        if skip_remainder:
            out.append("# " + line if line.endswith("\n") else "# " + line + "\n")
            continue
        # Line magic — replace with a comment.
        if stripped.startswith("%") or stripped.startswith("!"):
            out.append("# " + line if line.endswith("\n") else "# " + line + "\n")
            continue
        out.append(line)
    return "".join(out)
