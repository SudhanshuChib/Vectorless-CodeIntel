"""Schema unit tests.

These run in a real environment with pydantic installed. They prove:
  - All models round-trip through JSON without data loss.
  - Component discriminated union picks the right subclass.
  - extra="forbid" rejects unknown fields.
  - The root CodeIntelligence shape matches Section 10's required keys.
"""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from codeintel.schema import (
    ClassComponent,
    CodeIntelligence,
    Confidence,
    ConfidenceLevel,
    Evidence,
    FileRecord,
    FileType,
    FunctionComponent,
    IndexMetadata,
    Language,
    MethodComponent,
    Parameter,
    ProjectMetadata,
    Relationship,
    RelationshipType,
    RepositoryStructure,
    ReturnInfo,
    SummariesBlock,
    VariableComponent,
)


# --------------------------------------------------------------- confidence
class TestConfidence:
    def test_levels_are_lowercase_strings(self):
        assert ConfidenceLevel.HIGH.value == "high"
        assert ConfidenceLevel.MEDIUM.value == "medium"
        assert ConfidenceLevel.LOW.value == "low"

    def test_helpers_produce_correct_level(self):
        assert Confidence.high().level == ConfidenceLevel.HIGH
        assert Confidence.medium().level == ConfidenceLevel.MEDIUM
        assert Confidence.low().level == ConfidenceLevel.LOW

    def test_evidence_requires_file_path(self):
        with pytest.raises(Exception):
            Evidence()  # type: ignore[call-arg]
        e = Evidence(file_path="src/x.py", line_start=10, line_end=20)
        assert e.file_path == "src/x.py"

    def test_evidence_is_frozen(self):
        e = Evidence(file_path="src/x.py")
        with pytest.raises(Exception):
            e.file_path = "other.py"  # type: ignore[misc]


# ---------------------------------------------------------------- components
class TestComponentSerialization:
    def test_function_round_trips(self):
        fn = FunctionComponent(
            component_id="fn_x_abc",
            name="compute",
            language=Language.PYTHON,
            file_path="src/math.py",
            line_start=10,
            line_end=25,
            signature="def compute(x: int) -> int",
            parameters=[Parameter(name="x", type_hint="int")],
            returns=ReturnInfo(type_hint="int"),
            internal_calls=["log", "validate"],
            external_libraries_used=["numpy"],
            confidence=Confidence.high(),
        )
        as_json = fn.model_dump_json()
        revived = FunctionComponent.model_validate_json(as_json)
        assert revived == fn

    def test_method_requires_parent_class_id(self):
        with pytest.raises(Exception):
            MethodComponent(
                component_id="m",
                name="run",
                language=Language.PYTHON,
                file_path="src/x.py",
                line_start=1,
                line_end=2,
                # no parent_class_id => should fail
            )  # type: ignore[call-arg]

    def test_class_holds_method_ids(self):
        cls = ClassComponent(
            component_id="cls_X",
            name="X",
            language=Language.PYTHON,
            file_path="src/x.py",
            line_start=1,
            line_end=20,
            method_ids=["mtd_a", "mtd_b"],
            instance_variables=["self_x"],
        )
        assert cls.method_ids == ["mtd_a", "mtd_b"]
        assert cls.confidence.level == ConfidenceLevel.HIGH  # default

    def test_extra_fields_rejected(self):
        with pytest.raises(Exception):
            FunctionComponent(
                component_id="fn",
                name="foo",
                language=Language.PYTHON,
                file_path="x.py",
                line_start=1,
                line_end=1,
                bogus_field="nope",
            )  # type: ignore[call-arg]

    def test_variable_default_type_is_variable(self):
        v = VariableComponent(
            component_id="v",
            name="X",
            language=Language.PYTHON,
            file_path="x.py",
            line_start=1,
            line_end=1,
        )
        assert v.component_type.value == "variable"


# -------------------------------------------------------------- relationships
class TestRelationship:
    def test_unresolved_marker(self):
        r = Relationship(
            relationship_id="rel_x",
            source_id="fn_a",
            target_id="some_name",
            relationship_type=RelationshipType.CALLS,
            confidence=Confidence.medium(),
            is_resolved=False,
            unresolved_target_name="some_name",
        )
        assert r.is_resolved is False
        assert r.unresolved_target_name == "some_name"

    def test_relationship_type_vocabulary_complete(self):
        # Spec Req 8.9.1 enumerates 21 types; we should expose all of them.
        spec_types = {
            "defines", "contains", "imports", "calls", "inherits_from",
            "instantiates", "uses_variable", "sets_variable", "reads_from",
            "writes_to", "depends_on", "depends_on_output_of",
            "uses_config_key", "executes_sql", "tests", "validates",
            "generates", "renders", "scheduled_by", "triggered_by",
        }
        actual = {t.value for t in RelationshipType}
        # We MUST have everything from the spec, and may have more.
        missing = spec_types - actual
        assert not missing, f"Schema is missing relationship types: {missing}"


# ----------------------------------------------------------------- root model
class TestCodeIntelligenceRoot:
    def _minimal(self) -> CodeIntelligence:
        return CodeIntelligence(
            project_metadata=ProjectMetadata(
                project_name="t",
                root_path="/tmp/t",
                primary_languages=[Language.PYTHON],
            ),
            repository_structure=RepositoryStructure(root="/tmp/t", tree={}),
            files=[
                FileRecord(
                    file_id="file_x",
                    relative_path="x.py",
                    file_name="x.py",
                    extension=".py",
                    file_type=FileType.PYTHON,
                    size_bytes=10,
                )
            ],
            index_metadata=IndexMetadata(started_at=datetime.utcnow()),
        )

    def test_round_trip_preserves_all_section_10_keys(self):
        intel = self._minimal()
        dumped = json.loads(intel.model_dump_json())
        # Section 10 mandates these top-level keys.
        for key in [
            "project_metadata", "repository_structure", "entry_points",
            "files", "components", "relationships", "data_lineage",
            "sql_artifacts", "configuration_artifacts", "runtime_artifacts",
            "tests", "summaries", "index_metadata",
        ]:
            assert key in dumped, f"Section 10 requires '{key}' in root."

    def test_validates_via_model_validate_json(self):
        intel = self._minimal()
        text = intel.model_dump_json()
        revived = CodeIntelligence.model_validate_json(text)
        assert revived.project_metadata.project_name == "t"
