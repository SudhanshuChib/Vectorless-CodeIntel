"""Tests for the stable ID generators."""
from __future__ import annotations

from codeintel.utils import ids


class TestIdStability:
    def test_file_id_deterministic(self):
        assert ids.file_id("src/x.py") == ids.file_id("src/x.py")
        assert ids.file_id("src/x.py") != ids.file_id("src/y.py")

    def test_component_id_includes_kind_and_name(self):
        cid = ids.component_id("fn", "src/x.py", "compute", 10)
        assert cid.startswith("fn_compute_")

    def test_component_id_changes_with_line(self):
        # Two functions with the same name at different lines must differ.
        a = ids.component_id("fn", "src/x.py", "f", 10)
        b = ids.component_id("fn", "src/x.py", "f", 20)
        assert a != b

    def test_relationship_id_changes_with_line(self):
        a = ids.relationship_id("calls", "fn_a", "fn_b", 1)
        b = ids.relationship_id("calls", "fn_a", "fn_b", 2)
        assert a != b


class TestIdSlugSafety:
    def test_handles_special_chars(self):
        # Dotted/qualified names must still produce valid IDs.
        cid = ids.component_id("fn", "pkg/sub/mod.py", "Cls.method", 1)
        assert cid.replace("_", "").isalnum()

    def test_long_names_truncated(self):
        cid = ids.component_id("fn", "x.py", "really_" * 50, 1)
        # The slug portion is bounded; total length stays reasonable.
        assert len(cid) < 100

    def test_anonymous_name_handled(self):
        # All-special-char name should not produce an empty slug.
        cid = ids.component_id("fn", "x.py", "@@@", 1)
        assert "anon" in cid
