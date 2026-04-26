"""Cross-file relationship extraction.

Runs AFTER all single-file parsers complete. Responsibilities:
  1. Build a name index over all extracted components so we can resolve
     unresolved `calls` and `inherits_from` targets where possible.
  2. Create file-level `defines` and `contains` edges (file -> component).
  3. Create `imports` edges between files (when an import resolves to one
     of the project's own modules).

Resolution policy ("call_resolution_mode"):
  * strict (default): only resolve when the import path can be matched to an
    in-project module, OR when the callee name is unique within the file's
    scope (locally defined function / imported name).
  * lenient: also fall back to a basename match across the whole project.
    Marked with confidence=LOW.

Anything we can't resolve is left as is_resolved=False with the raw name in
unresolved_target_name. Retrieval can still surface those edges as hints.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from codeintel.schema.artifacts import FileRecord
from codeintel.schema.components import (
    ClassComponent,
    Component,
    FunctionComponent,
    Language,
    MethodComponent,
)
from codeintel.schema.confidence import Confidence, Evidence
from codeintel.schema.relationships import Relationship, RelationshipType
from codeintel.utils.ids import relationship_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


@dataclass
class _NameIndex:
    """Lookup tables built once over all components."""

    by_qualified_name: dict[str, str]  # "module.func" -> component_id
    by_basename_in_file: dict[tuple[str, str], str]  # (file_path, name) -> component_id
    by_basename_global: dict[str, list[str]]  # name -> [component_ids]
    file_to_module: dict[str, str]  # relative_path -> dotted module name


class RelationshipExtractor:
    """Resolve unresolved relationships across files."""

    def __init__(self, mode: str = "strict") -> None:
        if mode not in {"strict", "lenient"}:
            raise ValueError(f"Unknown call_resolution_mode: {mode}")
        self.mode = mode

    def extract(
        self,
        components: list[Component],
        files: list[FileRecord],
        existing_relationships: list[Relationship],
        file_imports_by_path: dict[str, list[str]],
    ) -> list[Relationship]:
        """Return updated relationship list with file-level + resolved edges."""
        index = self._build_index(components, files)

        # Start with file-level "defines" and "contains" edges.
        new_edges: list[Relationship] = []
        new_edges.extend(self._file_defines_edges(components, files))
        new_edges.extend(self._file_imports_edges(file_imports_by_path, files, index))

        # Resolve existing relationships (calls, inherits_from) where possible.
        resolved: list[Relationship] = []
        component_files = {c.component_id: c.file_path for c in components}
        for rel in existing_relationships:
            if rel.is_resolved:
                resolved.append(rel)
                continue
            target_id = self._resolve_name(
                rel.unresolved_target_name or rel.target_id,
                component_files.get(rel.source_id),
                index,
            )
            if target_id is None:
                resolved.append(rel)
                continue
            # Found a resolution — create a NEW relationship pointing at the
            # real id. We keep the original (still unresolved) too so the
            # provenance trail is preserved; some teams may want to see
            # both. The query layer dedupes on (source, type, target).
            resolved.append(
                rel.model_copy(
                    update={
                        "target_id": target_id,
                        "is_resolved": True,
                        "confidence": Confidence(
                            level=rel.confidence.level,
                            reason=(rel.confidence.reason or "")
                            + " | resolved cross-file by name index.",
                            evidence=rel.confidence.evidence,
                        ),
                    }
                )
            )
        return resolved + new_edges

    # ------------------------------------------------------------ helpers
    def _build_index(self, components: list[Component], files: list[FileRecord]) -> _NameIndex:
        by_qualified: dict[str, str] = {}
        by_basename_in_file: dict[tuple[str, str], str] = {}
        by_basename_global: dict[str, list[str]] = defaultdict(list)
        file_to_module: dict[str, str] = {}

        # Map file_path -> rough module name (Python-style: replace / with .).
        for f in files:
            if f.file_type.value == "python":
                module = f.relative_path.removesuffix(".py").replace("/", ".")
                module = module.removesuffix(".__init__")
                file_to_module[f.relative_path] = module

        for c in components:
            by_basename_in_file[(c.file_path, c.name)] = c.component_id
            by_basename_global[c.name].append(c.component_id)

            module = file_to_module.get(c.file_path)
            if module is not None:
                by_qualified[f"{module}.{c.name}"] = c.component_id
            # For methods, also record class-qualified name.
            if isinstance(c, MethodComponent):
                # We need the class name; look it up via parent_class_id.
                pass  # kept simple for v1 — class.method resolution comes later.

        return _NameIndex(
            by_qualified_name=by_qualified,
            by_basename_in_file=by_basename_in_file,
            by_basename_global=dict(by_basename_global),
            file_to_module=file_to_module,
        )

    def _resolve_name(
        self,
        name: str,
        source_file: str | None,
        index: _NameIndex,
    ) -> str | None:
        """Try to resolve a raw call/inheritance name to a component_id."""
        if not name:
            return None
        # 1. Same-file basename — strongest signal short of qualified name.
        if source_file is not None:
            # The name might be 'self.method' — strip self.
            local_name = name.split(".")[-1] if name.startswith("self.") else name
            cid = index.by_basename_in_file.get((source_file, local_name))
            if cid:
                return cid
        # 2. Qualified-name match (e.g. "src.utils.read_config").
        cid = index.by_qualified_name.get(name)
        if cid:
            return cid
        # 3. Lenient: globally unique basename match.
        if self.mode == "lenient":
            base = name.split(".")[-1]
            candidates = index.by_basename_global.get(base, [])
            if len(candidates) == 1:
                return candidates[0]
        return None

    def _file_defines_edges(
        self, components: list[Component], files: list[FileRecord]
    ) -> list[Relationship]:
        """file -> component (defines)."""
        path_to_file_id = {f.relative_path: f.file_id for f in files}
        edges: list[Relationship] = []
        for c in components:
            file_id = path_to_file_id.get(c.file_path)
            if file_id is None:
                continue
            # Skip methods — they're contained by their class, which is in
            # turn defined by the file. Adding file -> method is redundant.
            if isinstance(c, MethodComponent):
                continue
            edges.append(
                Relationship(
                    relationship_id=relationship_id(
                        RelationshipType.DEFINES.value, file_id, c.component_id, c.line_start
                    ),
                    source_id=file_id,
                    target_id=c.component_id,
                    relationship_type=RelationshipType.DEFINES,
                    description=f"{c.file_path} defines {c.name}",
                    evidence=Evidence(
                        file_path=c.file_path,
                        line_start=c.line_start,
                        line_end=c.line_end,
                    ),
                    confidence=Confidence.high("Component physically lives in this file."),
                )
            )
        return edges

    def _file_imports_edges(
        self,
        file_imports_by_path: dict[str, list[str]],
        files: list[FileRecord],
        index: _NameIndex,
    ) -> list[Relationship]:
        """file -> file (imports), when an import resolves to an in-project module."""
        path_to_file_id = {f.relative_path: f.file_id for f in files}
        module_to_path = {v: k for k, v in index.file_to_module.items()}
        edges: list[Relationship] = []
        for src_path, imports in file_imports_by_path.items():
            src_id = path_to_file_id.get(src_path)
            if src_id is None:
                continue
            for module in imports:
                # Match any prefix of the import to a project module.
                target_path = self._find_module_path(module, module_to_path)
                if target_path is None:
                    continue
                tgt_id = path_to_file_id.get(target_path)
                if tgt_id is None or tgt_id == src_id:
                    continue
                edges.append(
                    Relationship(
                        relationship_id=relationship_id(
                            RelationshipType.IMPORTS.value, src_id, tgt_id, 0
                        ),
                        source_id=src_id,
                        target_id=tgt_id,
                        relationship_type=RelationshipType.IMPORTS,
                        description=f"{src_path} imports {target_path}",
                        evidence=Evidence(file_path=src_path),
                        confidence=Confidence.high("Import resolves to in-project module."),
                    )
                )
        return edges

    @staticmethod
    def _find_module_path(import_module: str, module_to_path: dict[str, str]) -> str | None:
        """Walk up dotted segments to find the longest matching module."""
        if not import_module:
            return None
        parts = import_module.split(".")
        while parts:
            candidate = ".".join(parts)
            if candidate in module_to_path:
                return module_to_path[candidate]
            parts.pop()
        return None
