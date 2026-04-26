"""Entry-point detection (Req 8.8).

Runs after parsing and before final JSON assembly. Detects likely program
entry points by looking at:

  Python:
    - `if __name__ == "__main__":` blocks
    - Functions decorated with framework decorators
      (@app.route for Flask, @app.get/@app.post for FastAPI,
       @dag for Airflow, @flow for Prefect)
    - Streamlit imports + top-level st.* calls
    - argparse / click / typer usage at module scope

  R:
    - shinyApp() / runApp() / fluidPage() calls
    - source("script.R") orchestrators
    - top-level statements without a wrapping function (analytical scripts)

  Notebooks:
    - Top-level cells in a .ipynb / .Rmd are implicitly entry points

Returns a list of EntryPoint records that the indexer slots into the JSON.
"""

from __future__ import annotations

from pathlib import Path

from codeintel.schema.artifacts import EntryPoint, EntryPointKind, FileRecord
from codeintel.schema.components import Component, FunctionComponent
from codeintel.schema.confidence import Confidence
from codeintel.utils.ids import entry_point_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


# Decorators that mark a function as an entry point.
_FLASK_DECORATORS = {"app.route", "app.get", "app.post", "app.put", "app.delete", "blueprint.route"}
_FASTAPI_DECORATORS = {"app.get", "app.post", "app.put", "app.delete", "app.patch",
                       "router.get", "router.post", "router.put", "router.delete"}
_AIRFLOW_DECORATORS = {"dag", "task"}
_PREFECT_DECORATORS = {"flow", "task"}

# Files to flag as Streamlit apps based on name conventions.
_STREAMLIT_FILE_HINTS = ("streamlit_app", "app.py", "Home.py", "🏠")


class EntryPointDetector:
    """Find likely entry points across the parsed files and components."""

    def detect(
        self,
        files: list[FileRecord],
        components: list[Component],
        scan_root: Path | None = None,
    ) -> list[EntryPoint]:
        out: list[EntryPoint] = []
        comp_by_id = {c.component_id: c for c in components}
        comps_by_path: dict[str, list[Component]] = {}
        for c in components:
            comps_by_path.setdefault(c.file_path, []).append(c)

        for frec in files:
            if not frec.parsed:
                continue
            try:
                if frec.file_type.value in {"python", "test_python"}:
                    self._detect_python_entries(
                        frec, comps_by_path.get(frec.relative_path, []), scan_root, out
                    )
                elif frec.file_type.value == "r":
                    self._detect_r_entries(
                        frec, comps_by_path.get(frec.relative_path, []), scan_root, out
                    )
                elif frec.file_type.value == "jupyter":
                    out.append(
                        EntryPoint(
                            entry_point_id=entry_point_id(
                                frec.relative_path, EntryPointKind.DATABRICKS_NOTEBOOK.value
                            ),
                            file_path=frec.relative_path,
                            kind=EntryPointKind.DATABRICKS_NOTEBOOK,
                            description="Jupyter notebook — top-level cells are implicit entry points.",
                            confidence=Confidence.high("File is .ipynb."),
                        )
                    )
                elif frec.file_type.value == "rmarkdown":
                    out.append(
                        EntryPoint(
                            entry_point_id=entry_point_id(
                                frec.relative_path, EntryPointKind.R_MARKDOWN_RENDER.value
                            ),
                            file_path=frec.relative_path,
                            kind=EntryPointKind.R_MARKDOWN_RENDER,
                            description="R Markdown document — rendered via knitr/rmarkdown.",
                            confidence=Confidence.high("File is .Rmd."),
                        )
                    )
            except Exception as exc:
                log.warning("Entry-point detection failed for %s: %s", frec.relative_path, exc)

        return out

    # ----------------------------------------------------------------- Python

    def _detect_python_entries(
        self,
        frec: FileRecord,
        components: list[Component],
        scan_root: Path | None,
        out: list[EntryPoint],
    ) -> None:
        """Inspect a Python file for entry-point signals.

        Reads the file source to detect `if __name__ == "__main__":` because
        that block doesn't appear as a parsed component. Decorator-based
        signals come from already-extracted components.
        """
        # 1. Decorator-based: scan FunctionComponents for marker decorators.
        for comp in components:
            if not isinstance(comp, FunctionComponent):
                continue
            for dec in comp.decorators:
                # Decorator strings include the call expression, e.g. 'app.route("/x")'
                # or 'dag(schedule="@daily")'. We match the head before any "(".
                head = dec.split("(")[0].strip()
                if head in _FLASK_DECORATORS:
                    out.append(_make_entry(
                        frec, comp.component_id, EntryPointKind.FLASK_APP,
                        f"Flask handler {comp.name} ({dec})",
                    ))
                elif head in _FASTAPI_DECORATORS:
                    out.append(_make_entry(
                        frec, comp.component_id, EntryPointKind.FASTAPI_APP,
                        f"FastAPI handler {comp.name} ({dec})",
                    ))
                elif head in _AIRFLOW_DECORATORS:
                    out.append(_make_entry(
                        frec, comp.component_id, EntryPointKind.AIRFLOW_DAG,
                        f"Airflow {head} {comp.name}",
                    ))
                elif head in _PREFECT_DECORATORS:
                    out.append(_make_entry(
                        frec, comp.component_id, EntryPointKind.PREFECT_FLOW,
                        f"Prefect {head} {comp.name}",
                    ))

        # 2. `if __name__ == "__main__":` block — check the file source.
        if scan_root is not None:
            full_path = scan_root / frec.relative_path
            try:
                src = full_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                src = ""
        else:
            src = ""

        if 'if __name__ == "__main__"' in src or "if __name__ == '__main__'" in src:
            # Try to associate it with a `main` function if one exists.
            main_comp = next(
                (c for c in components if isinstance(c, FunctionComponent) and c.name == "main"),
                None,
            )
            kind = EntryPointKind.PYTHON_MAIN_FUNCTION if main_comp else EntryPointKind.PYTHON_MAIN
            out.append(_make_entry(
                frec,
                main_comp.component_id if main_comp else None,
                kind,
                "Python script with __main__ guard.",
            ))

        # 3. Streamlit detection — file-level hint.
        for hint in _STREAMLIT_FILE_HINTS:
            if hint in frec.relative_path:
                if "streamlit" in (frec.imports or []):
                    out.append(_make_entry(
                        frec, None, EntryPointKind.STREAMLIT_APP,
                        f"Streamlit app at {frec.relative_path}.",
                    ))
                    break

        # 4. CLI detection — argparse/click/typer imported.
        cli_libs = {"argparse", "click", "typer"}
        if cli_libs & set(frec.imports or []):
            out.append(_make_entry(
                frec, None, EntryPointKind.PYTHON_CLI,
                f"CLI app — uses {', '.join(cli_libs & set(frec.imports))}.",
            ))

    # ---------------------------------------------------------------------- R

    def _detect_r_entries(
        self,
        frec: FileRecord,
        components: list[Component],
        scan_root: Path | None,
        out: list[EntryPoint],
    ) -> None:
        """Detect R entry points by inspecting the file source and component calls."""
        if scan_root is None:
            return
        full_path = scan_root / frec.relative_path
        try:
            src = full_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return

        # Shiny app: shinyApp(...) or runApp(...) or fluidPage(...) at top level.
        if any(marker in src for marker in ("shinyApp(", "runApp(", "fluidPage(")):
            out.append(_make_entry(
                frec, None, EntryPointKind.SHINY_APP,
                "Shiny app — uses shinyApp/runApp/fluidPage.",
            ))

        # Source orchestrator: file calls source(...) repeatedly.
        if src.count("source(") >= 2:
            out.append(_make_entry(
                frec, None, EntryPointKind.R_SOURCE_ORCHESTRATOR,
                "R orchestrator — sources multiple scripts.",
            ))

        # Generic R script main: top-level statements outside any function.
        # Heuristic: file has any top-level component AND non-function code.
        # If the only components are functions and they don't appear to be called,
        # it's a library file, not a main script.
        functions = [c for c in components if isinstance(c, FunctionComponent)]
        non_blank_lines = [l for l in src.splitlines() if l.strip() and not l.strip().startswith("#")]
        # If there are more non-blank lines than the sum of function bodies,
        # there's top-level code — treat as a runnable script.
        fn_lines = sum((c.line_end - c.line_start + 1) for c in functions)
        if len(non_blank_lines) > fn_lines + 5:
            # Don't flag if we already detected Shiny / orchestrator.
            already = any(ep.file_path == frec.relative_path for ep in out)
            if not already:
                out.append(_make_entry(
                    frec, None, EntryPointKind.R_MAIN_SCRIPT,
                    "R analytical script with top-level statements.",
                ))


def _make_entry(
    frec: FileRecord,
    component_id_value: str | None,
    kind: EntryPointKind,
    description: str,
) -> EntryPoint:
    return EntryPoint(
        entry_point_id=entry_point_id(frec.relative_path, kind.value),
        file_path=frec.relative_path,
        kind=kind,
        component_id=component_id_value,
        description=description,
        confidence=Confidence.high(description),
    )
