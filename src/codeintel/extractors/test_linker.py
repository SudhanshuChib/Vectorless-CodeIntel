"""Test linker (Req 8.11).

After parsing, walks test files and links each test function/method to the
production components it covers, using:

  1. Naming convention:
     test_foo            -> covers component named foo
     test_Foo_bar        -> covers Foo.bar
     TestFoo.test_bar    -> covers Foo.bar
     test-clean-data.R   -> covers clean_data / clean.data

  2. Body inspection:
     If the test imports/calls a component by name, that's also a covered link.

Produces:
  - TestArtifact records (one per test function/method)
  - Relationship records of type TESTS, source=test_id, target=component_id

Failures are silent — naming is heuristic and we'd rather miss links than
emit wrong ones.
"""

from __future__ import annotations

import re

from codeintel.schema.artifacts import FileRecord, TestArtifact
from codeintel.schema.components import (
    ClassComponent,
    Component,
    FunctionComponent,
    MethodComponent,
)
from codeintel.schema.confidence import Confidence, Evidence
from codeintel.schema.relationships import Relationship, RelationshipType
from codeintel.utils.ids import relationship_id, test_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)

# Characters between component-name segments in a test name, e.g.
# `test_clean_data` -> `clean_data` or `clean.data`.
_NAME_SEPARATORS = re.compile(r"[_.-]")


class TestLinker:
    """Link test functions to the production components they cover."""

    def link(
        self,
        components: list[Component],
        files: list[FileRecord],
    ) -> tuple[list[TestArtifact], list[Relationship]]:
        # Index production components (anything in a non-test file) by name.
        prod_by_name: dict[str, list[str]] = {}
        prod_classes: dict[str, str] = {}  # class name -> id
        test_files = {f.relative_path for f in files
                      if f.file_type.value in {"test_python", "test_r"}}

        for c in components:
            if c.file_path in test_files:
                continue
            prod_by_name.setdefault(c.name, []).append(c.component_id)
            if isinstance(c, ClassComponent):
                prod_classes[c.name] = c.component_id

        # Walk components in test files; treat each test_* function/method as
        # a TestArtifact.
        tests: list[TestArtifact] = []
        relationships: list[Relationship] = []

        for c in components:
            if c.file_path not in test_files:
                continue
            if not isinstance(c, (FunctionComponent, MethodComponent)):
                continue
            if not _is_test_name(c.name):
                continue

            framework = _detect_framework(c, files)
            t = TestArtifact(
                test_id=test_id(c.file_path, c.name, c.line_start),
                name=c.name,
                file_path=c.file_path,
                framework=framework,
                line_start=c.line_start,
                line_end=c.line_end,
                tested_component_ids=[],
            )

            # Resolve component(s) under test by name + body inspection.
            covered_ids = _resolve_covered_components(
                c, prod_by_name, prod_classes
            )
            t.tested_component_ids = covered_ids
            tests.append(t)

            for tgt_id in covered_ids:
                relationships.append(
                    Relationship(
                        relationship_id=relationship_id(
                            RelationshipType.TESTS.value, t.test_id, tgt_id, c.line_start
                        ),
                        source_id=t.test_id,
                        target_id=tgt_id,
                        relationship_type=RelationshipType.TESTS,
                        description=f"Test {c.name} covers component {tgt_id}.",
                        evidence=Evidence(
                            file_path=c.file_path,
                            line_start=c.line_start,
                            line_end=c.line_end,
                        ),
                        confidence=Confidence.medium(
                            "Inferred from test name + body call patterns."
                        ),
                    )
                )

        return tests, relationships


# =========================================================================
# Module-level helpers
# =========================================================================


def _is_test_name(name: str) -> bool:
    """True if a function name looks like a test."""
    lower = name.lower()
    return lower.startswith("test_") or lower.startswith("test-") or lower == "test"


def _detect_framework(comp, files: list[FileRecord]) -> str:
    """Guess the test framework from imports/decorators."""
    # If method decorators look like @pytest.fixture, parametrize, etc.
    decos = getattr(comp, "decorators", []) or []
    for dec in decos:
        head = dec.split("(")[0]
        if "pytest" in head:
            return "pytest"
        if "unittest" in head:
            return "unittest"

    # Methods inside a unittest.TestCase subclass — we don't have base class
    # info on every method, but if the parent class component has a base
    # like TestCase, we'd want to record it. For v1 we leave that as future
    # work and rely on the file-path heuristic below.

    if isinstance(comp, MethodComponent):
        # `parent_class_id` is opaque here (we don't have the class object),
        # so we rely on naming + file content.
        return "unittest"

    # Look at the file's imports if we can.
    file_record = next((f for f in files if f.relative_path == comp.file_path), None)
    if file_record:
        imports = set(file_record.imports or [])
        if "pytest" in imports:
            return "pytest"
        if "unittest" in imports:
            return "unittest"
        if "testthat" in imports:
            return "testthat"

    if comp.file_path.lower().endswith(".r"):
        return "testthat"

    return "pytest"  # most common default in Python land


def _resolve_covered_components(
    test_comp: FunctionComponent | MethodComponent,
    prod_by_name: dict[str, list[str]],
    prod_classes: dict[str, str],
) -> list[str]:
    """Two-pass resolution: name-pattern + body-call lookup."""
    covered: list[str] = []
    seen: set[str] = set()

    # 1. Name-pattern resolution.
    candidates = _candidate_names_from_test_name(test_comp.name)
    for cand in candidates:
        for pid in prod_by_name.get(cand, []):
            if pid not in seen:
                seen.add(pid)
                covered.append(pid)

    # 1b. If the test is a method like TestClean.test_data, also try class-
    # qualified lookups via parent class name (extracted from parent_class_id
    # if present).
    if isinstance(test_comp, MethodComponent):
        # parent_class_id has form `cls_TestSomething_<hash>`. Pull the slug.
        parts = test_comp.parent_class_id.split("_")
        if len(parts) >= 2:
            class_slug = parts[1]
            if class_slug.lower().startswith("test"):
                # `TestFoo` -> `Foo`
                derived = class_slug[4:]
                if derived and derived in prod_classes:
                    pid = prod_classes[derived]
                    if pid not in seen:
                        seen.add(pid)
                        covered.append(pid)

    # 2. Body inspection: if the test calls a name we know is a production
    # component, record that too. This catches cases where naming is
    # imperfect (e.g. `test_main_pipeline_runs` actually calls `run_etl`).
    for callee in (test_comp.internal_calls or []):
        bare = callee.split(".")[-1]
        for pid in prod_by_name.get(bare, []):
            if pid not in seen:
                seen.add(pid)
                covered.append(pid)

    return covered


def _candidate_names_from_test_name(test_name: str) -> list[str]:
    """Generate plausible production names from a test name.

    test_clean_data         -> [clean_data, clean.data]
    test_compute_v2         -> [compute_v2, compute.v2]
    test-clean-data         -> [clean-data, clean_data, clean.data]
    test                    -> []
    """
    # Strip leading "test_" or "test-".
    if test_name.lower().startswith("test_"):
        rest = test_name[5:]
    elif test_name.lower().startswith("test-"):
        rest = test_name[5:]
    elif test_name.lower() == "test":
        return []
    else:
        return []

    if not rest:
        return []

    candidates: list[str] = [rest]
    # Replace separators to generate alternatives.
    if "_" in rest or "-" in rest:
        candidates.append(rest.replace("-", "_"))
        candidates.append(rest.replace("_", "."))
        candidates.append(rest.replace("-", "."))

    # Dedupe while preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for c in candidates:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out
