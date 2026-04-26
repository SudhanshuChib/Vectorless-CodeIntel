"""Command-line interface for codeintel.

Commands:
  codeintel index <path>     Index a codebase, write JSON.
  codeintel info <json>      Print summary stats for an existing JSON.
  codeintel ui <json>        Launch the Streamlit UI (Phase 5; placeholder).
  codeintel ask <json> <q>   Ask a question (Phase 4; placeholder).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from codeintel.config import load_config
from codeintel.indexer import Indexer
from codeintel.utils.logging import setup_logging

app = typer.Typer(
    add_completion=False,
    help="Vectorless RAG for R/Python codebase understanding.",
    no_args_is_help=True,
)
console = Console()


@app.command("index")
def index_cmd(
    path: Annotated[Path, typer.Argument(help="Project root folder.")],
    project_name: Annotated[
        str | None, typer.Option("--name", help="Override project name.")
    ] = None,
    config_path: Annotated[
        Path | None, typer.Option("--config", help="Path to user config YAML.")
    ] = None,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Where to write the JSON.")
    ] = None,
    llm: Annotated[
        bool, typer.Option("--llm", help="Enable LLM-based summaries (requires API key).")
    ] = False,
    llm_provider: Annotated[
        str | None,
        typer.Option(
            "--llm-provider",
            help="Override LLM provider: openai, anthropic, ollama, or none.",
        ),
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Verbose logging.")] = False,
) -> None:
    """Index a codebase and write the JSON knowledge layer."""
    setup_logging(verbose=verbose)

    if not path.exists() or not path.is_dir():
        console.print(f"[red]Path does not exist or is not a directory:[/red] {path}")
        raise typer.Exit(code=2)

    config = load_config(config_path)
    # Apply CLI overrides on top of the merged config.
    if llm:
        config["llm"]["enabled"] = True
    if llm_provider:
        valid = {"openai", "anthropic", "ollama", "none"}
        if llm_provider not in valid:
            console.print(f"[red]Invalid --llm-provider:[/red] {llm_provider} (must be one of {valid})")
            raise typer.Exit(code=2)
        config["llm"]["provider"] = llm_provider
        if llm_provider != "none":
            config["llm"]["enabled"] = True

    indexer = Indexer(config)
    intel = indexer.run(path.resolve(), project_name=project_name)

    out = output or Path(config["output"]["json_path"])
    indent = config["output"]["indent"]

    # Pydantic does the validation on dump; mode='json' coerces datetimes to ISO strings.
    json_text = intel.model_dump_json(indent=indent)
    out.write_text(json_text, encoding="utf-8")

    console.print()
    _print_summary(intel, out)


@app.command("info")
def info_cmd(
    json_path: Annotated[Path, typer.Argument(help="Path to a code_intelligence.json")],
) -> None:
    """Print summary stats for a previously-generated JSON."""
    from codeintel.schema import CodeIntelligence

    if not json_path.is_file():
        console.print(f"[red]File not found:[/red] {json_path}")
        raise typer.Exit(code=2)
    intel = CodeIntelligence.model_validate_json(json_path.read_text(encoding="utf-8"))
    _print_summary(intel, json_path)


@app.command("ask")
def ask_cmd(
    json_path: Annotated[Path, typer.Argument(help="Path to a code_intelligence.json")],
    question: Annotated[str, typer.Argument(help="Your question about the codebase.")],
    llm: Annotated[
        bool, typer.Option("--llm", help="Enable LLM synthesis (otherwise deterministic).")
    ] = False,
    llm_provider: Annotated[
        str | None,
        typer.Option(
            "--llm-provider",
            help="Override LLM provider: openai, anthropic, ollama, or none.",
        ),
    ] = None,
    config_path: Annotated[
        Path | None, typer.Option("--config", help="Path to a user config YAML.")
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    """Ask a question about the indexed codebase."""
    setup_logging(verbose=verbose)

    if not json_path.is_file():
        console.print(f"[red]File not found:[/red] {json_path}")
        raise typer.Exit(code=2)

    from codeintel.retrieval import answer_question
    from codeintel.schema import CodeIntelligence
    from codeintel.summarizer.llm_provider import NoOpProvider, get_provider

    intel = CodeIntelligence.model_validate_json(
        json_path.read_text(encoding="utf-8")
    )

    cfg = load_config(config_path)
    if llm:
        cfg["llm"]["enabled"] = True
    if llm_provider:
        cfg["llm"]["provider"] = llm_provider
        if llm_provider != "none":
            cfg["llm"]["enabled"] = True

    try:
        provider = get_provider(cfg)
    except (ValueError, ImportError) as exc:
        console.print(f"[yellow]Falling back to deterministic mode: {exc}[/yellow]")
        provider = NoOpProvider()

    answer = answer_question(intel, question, llm=provider)

    console.print()
    console.print(f"[dim]Category: {answer.category}  •  Mode: "
                  f"{'LLM' if answer.used_llm else 'deterministic'}[/dim]")
    console.print()
    console.print(answer.text)
    if answer.citations:
        console.print()
        console.print("[bold]Citations:[/bold]")
        for cite in answer.citations[:20]:
            path = cite.get("file_path") or "?"
            line = cite.get("line_start")
            loc = f"{path}:{line}" if line else path
            console.print(f"  • {loc}")


@app.command("ui")
def ui_cmd(
    json_path: Annotated[Path, typer.Argument(help="Path to a code_intelligence.json")],
    port: Annotated[int, typer.Option("--port", help="Port to bind.")] = 8501,
) -> None:
    """Launch the Streamlit UI."""
    if not json_path.is_file():
        console.print(f"[red]File not found:[/red] {json_path}")
        raise typer.Exit(code=2)

    import os
    import subprocess
    import sys

    # The Streamlit script needs to find the JSON path. We pass it via env var.
    env = os.environ.copy()
    env["CODEINTEL_JSON"] = str(json_path.resolve())

    # Locate the streamlit_app.py inside our package.
    import codeintel
    pkg_dir = Path(codeintel.__file__).resolve().parent
    app_path = pkg_dir / "ui" / "streamlit_app.py"

    if not app_path.is_file():
        console.print(f"[red]Streamlit app not found at:[/red] {app_path}")
        raise typer.Exit(code=2)

    console.print(f"[green]Launching Streamlit UI[/green] on port {port}...")
    console.print(f"  JSON: {json_path}")
    console.print(f"  Open: http://localhost:{port}")
    console.print()

    try:
        subprocess.run(
            [sys.executable, "-m", "streamlit", "run", str(app_path),
             "--server.port", str(port),
             "--server.headless", "true"],
            env=env,
            check=False,
        )
    except FileNotFoundError:
        console.print(
            "[red]Streamlit not installed.[/red] Run: pip install streamlit"
        )
        raise typer.Exit(code=2)


@app.command("report")
def report_cmd(
    json_path: Annotated[Path, typer.Argument(help="Path to a code_intelligence.json")],
    output: Annotated[
        Path, typer.Option("--output", "-o", help="HTML report path.")
    ] = Path("code_intel_report.html"),
) -> None:
    """Generate a static HTML report from the JSON."""
    if not json_path.is_file():
        console.print(f"[red]File not found:[/red] {json_path}")
        raise typer.Exit(code=2)

    from codeintel.schema import CodeIntelligence
    from codeintel.visualization import write_html_report

    intel = CodeIntelligence.model_validate_json(
        json_path.read_text(encoding="utf-8")
    )
    out_path = write_html_report(intel, output)
    console.print(f"[green]Report written to:[/green] {out_path}")


def _print_summary(intel, out_path: Path) -> None:
    """Pretty-print indexing results."""
    from codeintel.schema import CodeIntelligence  # for typing only

    assert isinstance(intel, CodeIntelligence)
    meta = intel.index_metadata
    proj = intel.project_metadata

    t = Table(title=f"Indexed: {proj.project_name}", show_header=False)
    t.add_column("k", style="bold cyan")
    t.add_column("v")
    t.add_row("Output", str(out_path))
    t.add_row("Languages", ", ".join(l.value for l in proj.primary_languages) or "—")
    t.add_row("Files scanned", str(meta.files_scanned))
    t.add_row("Files parsed", str(meta.files_parsed))
    t.add_row("Files skipped", str(meta.files_skipped))
    t.add_row("Components", str(meta.components_extracted))
    t.add_row("Relationships", str(meta.relationships_extracted))
    if intel.entry_points:
        kinds = {ep.kind.value for ep in intel.entry_points}
        t.add_row(
            "Entry points",
            f"{len(intel.entry_points)} ({', '.join(sorted(kinds))[:60]})",
        )
    if intel.runtime_artifacts:
        t.add_row("Notebook cells", str(len(intel.runtime_artifacts)))
    if intel.sql_artifacts:
        t.add_row("SQL artifacts", str(len(intel.sql_artifacts)))
    if intel.configuration_artifacts:
        t.add_row("Config keys", str(len(intel.configuration_artifacts)))
    if intel.data_lineage:
        t.add_row("Lineage edges", str(len(intel.data_lineage)))
    if intel.tests:
        t.add_row("Tests linked", str(len(intel.tests)))
    if meta.parsing_errors:
        t.add_row("Parse errors", f"[yellow]{len(meta.parsing_errors)}[/yellow]")
    n_comp_summaries = len(intel.summaries.component_summaries)
    n_file_summaries = len(intel.summaries.file_summaries)
    if n_comp_summaries or n_file_summaries:
        t.add_row(
            "Summaries",
            f"{n_comp_summaries} components, {n_file_summaries} files",
        )
    console.print(t)


if __name__ == "__main__":
    app()
