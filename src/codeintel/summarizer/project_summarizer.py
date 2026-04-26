"""Project-level summarization.

Produces a high-level summary of the entire codebase: purpose, languages,
major modules, execution flow, data flow, outputs, and risks.

This populates the `summaries.project` block in the JSON (Req 8.13.3).
"""

from __future__ import annotations

from codeintel.schema import (
    CodeIntelligence,
    EntryPoint,
    ProjectSummary,
)
from codeintel.summarizer.llm_provider import LLMProvider, NoOpProvider
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


def summarize_project(
    intel: CodeIntelligence,
    llm: LLMProvider,
    temperature: float = 0.1,
    max_tokens: int = 800,
) -> ProjectSummary:
    """Generate a project-level summary.

    If LLM is NoOp, falls back to a rule-based summary.
    """
    if isinstance(llm, NoOpProvider):
        return _rule_based_project_summary(intel)

    prompt = _build_project_prompt(intel)
    response = llm.generate(prompt, max_tokens=max_tokens, temperature=temperature)

    # Parse the LLM's response into the ProjectSummary fields.
    # Ideally the LLM returns structured output; for now we just stuff it
    # into `purpose` and let the other fields stay empty. A future improvement
    # would be to use function calling / structured output from OpenAI/Anthropic.
    return ProjectSummary(
        purpose=response.strip(),
        project_type=_infer_project_type(intel),
        major_modules=_extract_major_modules(intel),
    )


def _build_project_prompt(intel: CodeIntelligence) -> str:
    """Construct the LLM prompt for project summarization."""
    meta = intel.project_metadata
    langs = ", ".join(lang.value for lang in meta.primary_languages)
    file_count = len(intel.files)
    component_count = len(intel.components)

    entry_points_str = "none detected"
    if intel.entry_points:
        entry_points_str = "\n".join(
            f"  - {ep.kind.value}: {ep.file_path}" for ep in intel.entry_points[:5]
        )

    # Top file names as a hint
    top_files = [f.relative_path for f in intel.files[:10]]
    files_str = "\n".join(f"  - {f}" for f in top_files)
    if len(intel.files) > 10:
        files_str += f"\n  ... and {len(intel.files) - 10} more"

    return f"""Summarize this codebase in 3-5 sentences.

Project: {meta.project_name}
Languages: {langs}
Files: {file_count}
Components: {component_count} (functions, classes, methods)

Entry points:
{entry_points_str}

Key files:
{files_str}

Provide a high-level summary covering:
1. What this project does (purpose)
2. Major modules or subsystems
3. Execution flow (how it runs)
4. Data flow (inputs/outputs)
5. Any notable risks or limitations

Summary:"""


def _rule_based_project_summary(intel: CodeIntelligence) -> ProjectSummary:
    """Fallback: simple stats-based summary."""
    meta = intel.project_metadata
    langs = ", ".join(lang.value for lang in meta.primary_languages)
    file_count = len(intel.files)
    component_count = len(intel.components)

    purpose = (
        f"Project '{meta.project_name}' is a {langs} codebase with "
        f"{file_count} files and {component_count} components (functions, classes, methods). "
    )

    if intel.entry_points:
        ep_kinds = {ep.kind.value for ep in intel.entry_points}
        purpose += f"Entry points detected: {', '.join(ep_kinds)}. "

    purpose += "Enable LLM-based summarization for a richer description."

    return ProjectSummary(
        purpose=purpose,
        project_type=_infer_project_type(intel),
        major_modules=_extract_major_modules(intel),
    )


def _infer_project_type(intel: CodeIntelligence) -> str:
    """Heuristic: guess the project type from entry points and file patterns."""
    entry_kinds = {ep.kind.value for ep in intel.entry_points}

    if "flask_app" in entry_kinds or "fastapi_app" in entry_kinds:
        return "web_service"
    if "streamlit_app" in entry_kinds or "shiny_app" in entry_kinds:
        return "dashboard"
    if "airflow_dag" in entry_kinds or "prefect_flow" in entry_kinds:
        return "data_pipeline"
    if "databricks_notebook" in entry_kinds:
        return "notebook_workflow"
    if any("test" in f.relative_path for f in intel.files):
        return "library_or_tool"

    # Default
    return "application"


def _extract_major_modules(intel: CodeIntelligence) -> list[str]:
    """Heuristic: top-level folders that contain many files."""
    from collections import Counter

    paths = [f.relative_path for f in intel.files]
    top_dirs = [p.split("/")[0] if "/" in p else p.split("\\")[0] for p in paths]
    counts = Counter(top_dirs)

    # Return top 5 by file count, excluding common noise
    noise = {"tests", "__pycache__", ".venv", "venv", "node_modules", "dist", "build"}
    return [
        d for d, _ in counts.most_common(10)
        if d not in noise
    ][:5]
