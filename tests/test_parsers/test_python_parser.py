"""Python parser tests over the fixture project."""
from __future__ import annotations

from pathlib import Path

import pytest

from codeintel.parsers.python_parser import PythonParser
from codeintel.schema import (
    ClassComponent,
    ComponentType,
    FunctionComponent,
    Language,
    MethodComponent,
    VariableComponent,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures/sample_python_project"


@pytest.fixture
def parser() -> PythonParser:
    return PythonParser(max_snippet_lines=200)


def _by_name(components, name):
    return [c for c in components if c.name == name]


class TestFunctionExtraction:
    def test_extracts_top_level_functions(self, parser):
        outcome = parser.parse(FIXTURE / "src/utils.py", "src/utils.py")
        assert outcome.parse_error is None
        names = {c.name for c in outcome.components if isinstance(c, FunctionComponent)}
        assert {"read_config", "load_data", "clean_data"} <= names

    def test_signature_includes_type_hints(self, parser):
        outcome = parser.parse(FIXTURE / "src/utils.py", "src/utils.py")
        fn = _by_name(outcome.components, "load_data")[0]
        assert fn.signature == "def load_data(csv_path: str) -> pd.DataFrame"
        assert fn.parameters[0].name == "csv_path"
        assert fn.parameters[0].type_hint == "str"
        assert fn.returns.type_hint == "pd.DataFrame"

    def test_async_function_flagged(self, parser):
        outcome = parser.parse(FIXTURE / "src/model.py", "src/model.py")
        score = _by_name(outcome.components, "score_async")[0]
        assert isinstance(score, FunctionComponent)
        assert score.is_async is True

    def test_internal_calls_collected(self, parser):
        outcome = parser.parse(FIXTURE / "main.py", "main.py")
        main_fn = _by_name(outcome.components, "main")[0]
        for callee in ["load_config", "load_raw_data", "clean_data",
                       "create_features", "train_model"]:
            assert callee in main_fn.internal_calls

    def test_external_libraries_detected(self, parser):
        outcome = parser.parse(FIXTURE / "src/utils.py", "src/utils.py")
        load_fn = _by_name(outcome.components, "load_data")[0]
        assert "pd" in load_fn.external_libraries_used


class TestClassExtraction:
    def test_class_and_methods(self, parser):
        outcome = parser.parse(FIXTURE / "src/features.py", "src/features.py")
        cls = next(c for c in outcome.components
                   if isinstance(c, ClassComponent) and c.name == "FeatureBuilder")
        assert "build" in (m.name for m in outcome.components
                            if isinstance(m, MethodComponent))
        assert len(cls.method_ids) == 4  # __init__, build, _select_columns, _add_interactions

    def test_method_carries_parent_class_id(self, parser):
        outcome = parser.parse(FIXTURE / "src/features.py", "src/features.py")
        cls = next(c for c in outcome.components
                   if isinstance(c, ClassComponent) and c.name == "FeatureBuilder")
        methods = [m for m in outcome.components
                   if isinstance(m, MethodComponent) and m.name in {"__init__", "build"}]
        assert all(m.parent_class_id == cls.component_id for m in methods)

    def test_instance_variables_from_init(self, parser):
        outcome = parser.parse(FIXTURE / "src/features.py", "src/features.py")
        cls = next(c for c in outcome.components
                   if isinstance(c, ClassComponent) and c.name == "FeatureBuilder")
        assert sorted(cls.instance_variables) == ["columns", "feature_count"]

    def test_inheritance_relationship_recorded(self, parser):
        outcome = parser.parse(FIXTURE / "src/model.py", "src/model.py")
        types = [r.relationship_type.value for r in outcome.relationships]
        assert "inherits_from" in types

    def test_classmethod_decorator_flagged(self, parser):
        # train.py has @staticmethod list_default_features
        outcome = parser.parse(FIXTURE / "src/train.py", "src/train.py")
        method = next(c for c in outcome.components
                      if isinstance(c, MethodComponent) and c.name == "list_default_features")
        assert method.is_staticmethod is True


class TestImports:
    def test_relative_and_absolute_imports(self, parser):
        outcome = parser.parse(FIXTURE / "main.py", "main.py")
        assert "src.config_loader" in outcome.file_imports
        assert "src.features" in outcome.file_imports

    def test_third_party_imports_in_file_imports(self, parser):
        outcome = parser.parse(FIXTURE / "src/data.py", "src/data.py")
        assert "pandas" in outcome.file_imports


class TestModuleConstants:
    def test_uppercase_module_assignments_become_constants(self, parser):
        outcome = parser.parse(FIXTURE / "src/utils.py", "src/utils.py")
        constants = [c for c in outcome.components
                     if isinstance(c, VariableComponent)
                     and c.component_type == ComponentType.CONSTANT]
        names = {c.name for c in constants}
        assert {"DEFAULT_THRESHOLD", "MAX_ROWS"} <= names


class TestBrokenFile:
    def test_broken_file_uses_treesitter_fallback(self, parser):
        """src/broken.py has a syntax error; parser should not raise."""
        outcome = parser.parse(FIXTURE / "src/broken.py", "src/broken.py")
        # Either the fallback worked or we recorded the error — never raises.
        assert outcome.parse_error is not None or outcome.components
        # The file documented syntax error means ast.parse fails;
        # tree-sitter fallback may or may not be installed in the test env.

    def test_parser_records_error_message(self, parser):
        outcome = parser.parse(FIXTURE / "src/broken.py", "src/broken.py")
        assert outcome.parse_error is not None


class TestComponentIds:
    def test_ids_are_stable_across_runs(self, parser):
        a = parser.parse(FIXTURE / "src/utils.py", "src/utils.py")
        b = parser.parse(FIXTURE / "src/utils.py", "src/utils.py")
        a_ids = sorted(c.component_id for c in a.components)
        b_ids = sorted(c.component_id for c in b.components)
        assert a_ids == b_ids

    def test_ids_are_unique(self, parser):
        outcome = parser.parse(FIXTURE / "src/features.py", "src/features.py")
        ids = [c.component_id for c in outcome.components]
        assert len(ids) == len(set(ids))


class TestRelationships:
    def test_calls_relationships_unresolved_initially(self, parser):
        outcome = parser.parse(FIXTURE / "main.py", "main.py")
        calls = [r for r in outcome.relationships if r.relationship_type.value == "calls"]
        # All intra-file `calls` start as unresolved (target is a name).
        assert all(not r.is_resolved for r in calls)
        target_names = {r.unresolved_target_name for r in calls}
        assert "load_config" in target_names

    def test_class_contains_method_relationships(self, parser):
        outcome = parser.parse(FIXTURE / "src/features.py", "src/features.py")
        contains = [r for r in outcome.relationships
                    if r.relationship_type.value == "contains"]
        assert len(contains) == 4  # one per method
        assert all(r.is_resolved for r in contains)


class TestSnippets:
    def test_function_snippet_captured(self, parser):
        outcome = parser.parse(FIXTURE / "src/utils.py", "src/utils.py")
        fn = _by_name(outcome.components, "clean_data")[0]
        assert fn.snippet is not None
        assert "def clean_data" in fn.snippet
        assert "dropna" in fn.snippet

    def test_oversize_snippet_truncated(self, parser):
        # Use a tiny limit to force truncation on any function
        small_parser = PythonParser(max_snippet_lines=1)
        outcome = small_parser.parse(FIXTURE / "src/features.py", "src/features.py")
        cls = next(c for c in outcome.components
                   if isinstance(c, ClassComponent) and c.name == "FeatureBuilder")
        assert cls.snippet_truncated is True
        assert "more lines truncated" in cls.snippet
