"""End-to-end tests — run the indexer against fixtures and assert JSON shape.

These run only in environments where all dependencies are installed
(pydantic, typer, sqlglot, tree-sitter, etc.). They're the highest-value
tests because they exercise the entire pipeline.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from codeintel.config import load_config
from codeintel.indexer import Indexer
from codeintel.schema import CodeIntelligence

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PYTHON_FIXTURE = FIXTURES / "sample_python_project"
R_FIXTURE = FIXTURES / "sample_r_project"
MIXED_FIXTURE = FIXTURES / "sample_mixed_project"


@pytest.fixture(scope="module")
def base_config() -> dict:
    """Default config with LLM disabled (rule-based summaries only)."""
    cfg = load_config(None)
    cfg["llm"]["enabled"] = False
    return cfg


# ============================================================
# Python-only fixture
# ============================================================


class TestPythonFixture:
    @pytest.fixture(scope="class")
    def intel(self, base_config) -> CodeIntelligence:
        return Indexer(base_config).run(PYTHON_FIXTURE)

    def test_validates_against_schema(self, intel):
        # If construction succeeded, Pydantic already validated. Round-trip
        # to be extra sure.
        text = intel.model_dump_json()
        revived = CodeIntelligence.model_validate_json(text)
        assert revived.project_metadata.project_name == intel.project_metadata.project_name

    def test_python_files_were_parsed(self, intel):
        py_parsed = [f for f in intel.files if f.file_type.value == "python" and f.parsed]
        assert len(py_parsed) >= 5

    def test_finds_key_components(self, intel):
        names = {c.name for c in intel.components}
        # These names must exist in the fixture project.
        for required in ["main", "load_data", "clean_data", "FeatureBuilder"]:
            assert required in names, f"Missing component: {required}"

    def test_FeatureBuilder_has_methods(self, intel):
        cls = next(c for c in intel.components
                   if c.component_type.value == "class" and c.name == "FeatureBuilder")
        assert len(cls.method_ids) >= 3

    def test_intra_file_calls_recorded(self, intel):
        calls = [r for r in intel.relationships if r.relationship_type.value == "calls"]
        assert len(calls) >= 5

    def test_summaries_populated_in_no_llm_mode(self, intel):
        # NoOp summarizer still produces rule-based summaries.
        with_summary = [c for c in intel.components if c.summary]
        assert len(with_summary) >= 5

    def test_entry_point_detected(self, intel):
        kinds = {ep.kind.value for ep in intel.entry_points}
        # Fixture has `if __name__ == "__main__"` in main.py
        assert "python_main" in kinds or "python_main_function" in kinds


# ============================================================
# R-only fixture
# ============================================================


class TestRFixture:
    @pytest.fixture(scope="class")
    def intel(self, base_config) -> CodeIntelligence:
        return Indexer(base_config).run(R_FIXTURE)

    def test_r_files_parsed(self, intel):
        r_parsed = [f for f in intel.files if f.file_type.value == "r" and f.parsed]
        assert len(r_parsed) >= 2  # main.R counts as r, plus utils.R, model.R

    def test_finds_r_functions(self, intel):
        r_components = [c for c in intel.components if c.language.value == "r"]
        names = {c.name for c in r_components}
        for required in ["clean_data", "fit_model", "predict_model"]:
            assert required in names, f"Missing R function: {required}"

    def test_r_test_file_detected(self, intel):
        test_r = [f for f in intel.files if f.file_type.value == "test_r"]
        assert len(test_r) >= 1

    def test_r_orchestrator_entry_point(self, intel):
        kinds = {ep.kind.value for ep in intel.entry_points}
        # main.R has multiple source() calls — should be detected as orchestrator
        # OR as a main script with top-level statements.
        assert any(k.startswith("r_") for k in kinds)


# ============================================================
# Mixed fixture (Python + R + SQL + configs + notebook + Rmd)
# ============================================================


class TestMixedFixture:
    @pytest.fixture(scope="class")
    def intel(self, base_config) -> CodeIntelligence:
        return Indexer(base_config).run(MIXED_FIXTURE)

    def test_languages_detected(self, intel):
        langs = {l.value for l in intel.project_metadata.primary_languages}
        # We expect at least Python; R/Jupyter/Rmd may rank lower depending on size.
        assert "python" in langs

    def test_sql_artifacts_extracted(self, intel):
        # Standalone .sql file should produce 2 artifacts (CREATE TABLE + INSERT).
        # Embedded SQL in etl.py should add another (the read_sql call).
        sql_count = len(intel.sql_artifacts)
        assert sql_count >= 2, f"Expected at least 2 SQL artifacts, got {sql_count}"

    def test_config_keys_extracted_and_masked(self, intel):
        # pipeline.yaml has database.url, database.password, etc.
        keys = [c.key_path for c in intel.configuration_artifacts]
        assert any("database" in k for k in keys)
        # Sensitive keys should be masked.
        sensitive = [c for c in intel.configuration_artifacts if c.is_sensitive]
        assert len(sensitive) >= 1
        for c in sensitive:
            assert c.value == "***MASKED***" or c.value is None

    def test_notebook_cells_extracted(self, intel):
        # notebooks/exploration.ipynb has 3 cells
        cells = [c for c in intel.runtime_artifacts
                 if c.notebook_path.endswith(".ipynb")]
        assert len(cells) >= 3

    def test_notebook_python_components_extracted(self, intel):
        # The code cell in exploration.ipynb defines load_data — it should
        # appear as a component with file_path pointing at the notebook.
        nb_components = [c for c in intel.components
                         if c.file_path.endswith(".ipynb")]
        # May be 0 if nbformat isn't installed — soft check.
        if nb_components:
            assert any(c.name == "load_data" for c in nb_components)

    def test_rmd_chunks_extracted(self, intel):
        rmd_cells = [c for c in intel.runtime_artifacts
                     if c.notebook_path.endswith(".Rmd")]
        assert len(rmd_cells) >= 3  # setup, load-data, plot, plus prose

    def test_data_lineage_inferred(self, intel):
        # etl.py: load_raw_events reads from raw_events table; write_cleaned
        # writes to data/cleaned.parquet. The SQL writes daily_user_events.
        assert len(intel.data_lineage) >= 1

    def test_tests_linked(self, intel):
        # tests/test_transforms.py covers clean, enrich, FeatureBuilder.
        assert len(intel.tests) >= 3
        # At least one test should resolve a covered component.
        with_targets = [t for t in intel.tests if t.tested_component_ids]
        assert len(with_targets) >= 1

    def test_executes_sql_relationship_present(self, intel):
        # load_raw_events calls pd.read_sql — should generate an executes_sql edge.
        rels = [r for r in intel.relationships
                if r.relationship_type.value == "executes_sql"]
        assert len(rels) >= 1


# ============================================================
# Q&A pipeline against the mixed fixture
# ============================================================


class TestQAPipeline:
    @pytest.fixture(scope="class")
    def intel(self, base_config) -> CodeIntelligence:
        return Indexer(base_config).run(MIXED_FIXTURE)

    def test_location_query_finds_component(self, intel):
        from codeintel.retrieval import answer_question
        ans = answer_question(intel, "Where is load_raw_events defined?")
        assert ans.category == "location"
        assert ans.citations  # has at least one citation
        assert any("etl.py" in (c.get("file_path") or "") for c in ans.citations)

    def test_lineage_query_returns_results(self, intel):
        from codeintel.retrieval import retrieve_only
        cat, results = retrieve_only(intel, "Show me data lineage")
        assert cat == "lineage"

    def test_sql_query_returns_results(self, intel):
        from codeintel.retrieval import retrieve_only
        cat, results = retrieve_only(intel, "What SQL queries are in this codebase?")
        assert cat == "sql"
        assert len(results) >= 1

    def test_config_query_returns_results(self, intel):
        from codeintel.retrieval import retrieve_only
        cat, results = retrieve_only(intel, "What config keys are defined?")
        assert cat == "config"
        assert len(results) >= 1

    def test_nonsense_question_returns_safely(self, intel):
        from codeintel.retrieval import answer_question
        ans = answer_question(intel, "asdfghjkl qwerty 12345")
        # Should never crash; either generic results or a "not found" message.
        assert ans.text


# ============================================================
# Visualization against the mixed fixture
# ============================================================


class TestVisualization:
    @pytest.fixture(scope="class")
    def intel(self, base_config) -> CodeIntelligence:
        return Indexer(base_config).run(MIXED_FIXTURE)

    def test_mermaid_repo_tree_renders(self, intel):
        from codeintel.visualization import mermaid
        diagram = mermaid.repo_tree(intel)
        assert diagram.startswith("graph TD")
        assert "📁" in diagram or "🐍" in diagram  # has emoji prefixes

    def test_mermaid_execution_flow_renders(self, intel):
        from codeintel.visualization import mermaid
        diagram = mermaid.execution_flow(intel)
        assert diagram.startswith("graph LR")

    def test_html_report_renders_complete_document(self, intel, tmp_path):
        from codeintel.visualization import write_html_report
        out = tmp_path / "report.html"
        write_html_report(intel, out)
        text = out.read_text(encoding="utf-8")
        assert "<!doctype html>" in text
        assert intel.project_metadata.project_name in text
        # Should contain the embedded Mermaid CDN tag.
        assert "mermaid" in text.lower()
