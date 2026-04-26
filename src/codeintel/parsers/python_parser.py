"""Python parser.

Strategy:
  1. Try stdlib `ast.parse`. This is fast and gives us full semantic info.
  2. On `SyntaxError`, fall back to tree-sitter-python for a best-effort
     extraction. This is the "ast + tree-sitter fallback" decision from the
     planning phase.

What we extract per Req 8.3.1 - 8.3.4:
  - Imports (stdlib / third-party / internal — categorization happens in the
    relationship extractor where we know the project's package names).
  - Functions: name, signature, params, type hints, return hint, docstring,
    decorators, line range, snippet, intra-file calls, libraries used.
  - Classes: name, bases, decorators, docstring, methods, attributes.
  - Methods: same as functions, plus parent_class_id and method-kind flags
    (classmethod / staticmethod / property).
  - Module-level constants: ALL_CAPS assignments at module scope.

What we do NOT do here:
  - Cross-file call resolution. We record raw call names; the
    `relationship_extractor` resolves them once all files are parsed.
  - SQL extraction from string literals. Handled by `sql_parser` over the
    full file text after this parser runs.
"""

from __future__ import annotations

import ast
from pathlib import Path

from codeintel.parsers.base import BaseParser, ParseOutcome
from codeintel.schema.components import (
    ClassComponent,
    Component,
    ComponentType,
    FunctionComponent,
    Language,
    MethodComponent,
    Parameter,
    ReturnInfo,
    VariableComponent,
)
from codeintel.schema.confidence import Confidence, Evidence
from codeintel.schema.relationships import Relationship, RelationshipType
from codeintel.utils.ids import component_id, relationship_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)

# Python stdlib modules — pulled from `sys.stdlib_module_names` on 3.10+.
# We populate lazily so the import doesn't crash older interpreters.
try:
    import sys

    _STDLIB_NAMES = set(sys.stdlib_module_names)
except AttributeError:  # pragma: no cover
    _STDLIB_NAMES = set()


class PythonParser(BaseParser):
    """AST-first Python parser with a tree-sitter fallback for broken files."""

    name = "python"

    def __init__(
        self,
        max_snippet_lines: int = 200,
        capture_module_constants: bool = True,
        max_nesting_depth: int = 5,
        use_treesitter_fallback: bool = True,
    ) -> None:
        self.max_snippet_lines = max_snippet_lines
        self.capture_module_constants = capture_module_constants
        self.max_nesting_depth = max_nesting_depth
        self.use_treesitter_fallback = use_treesitter_fallback

    # ------------------------------------------------------------------ public
    def parse(self, file_path: Path, relative_path: str) -> ParseOutcome:
        outcome = ParseOutcome()
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            outcome.parse_error = f"Could not read file: {exc}"
            return outcome

        outcome.line_count = source.count("\n") + 1

        try:
            tree = ast.parse(source, filename=str(file_path))
        except SyntaxError as exc:
            log.debug("ast.parse failed for %s: %s", relative_path, exc)
            if self.use_treesitter_fallback:
                self._fallback_treesitter(source, relative_path, outcome)
                if outcome.parse_error is None:
                    outcome.parse_error = f"ast.parse failed: {exc}; tree-sitter fallback succeeded"
            else:
                outcome.parse_error = f"ast.parse failed: {exc}"
            return outcome

        self._walk_module(tree, source, relative_path, outcome)
        return outcome

    # ----------------------------------------------------------------- ast walk
    def _walk_module(
        self,
        tree: ast.Module,
        source: str,
        relative_path: str,
        outcome: ParseOutcome,
    ) -> None:
        # Imports first — they're useful as `external_libraries_used` evidence
        # for the components we'll extract next.
        imports = _collect_imports(tree)
        outcome.file_imports = sorted({i["module"] for i in imports if i["module"]})

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._handle_function(node, source, relative_path, outcome, parent_class_id=None)
            elif isinstance(node, ast.ClassDef):
                self._handle_class(node, source, relative_path, outcome)
            elif self.capture_module_constants and isinstance(node, (ast.Assign, ast.AnnAssign)):
                self._handle_module_assignment(node, source, relative_path, outcome)

    # --------------------------------------------------------------- functions
    def _handle_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        source: str,
        relative_path: str,
        outcome: ParseOutcome,
        parent_class_id: str | None,
    ) -> None:
        line_start = node.lineno
        line_end = node.end_lineno or node.lineno
        snippet, truncated = _snippet(source, line_start, line_end, self.max_snippet_lines)
        signature = _function_signature(node)
        params = _extract_parameters(node)
        returns = ReturnInfo(type_hint=_unparse(node.returns) if node.returns else None)
        docstring = ast.get_docstring(node)
        decorators = [_unparse(d) for d in node.decorator_list]
        is_async = isinstance(node, ast.AsyncFunctionDef)
        calls, libs = _collect_calls_and_libs(node, outcome.file_imports)

        if parent_class_id is None:
            cid = component_id("fn", relative_path, node.name, line_start)
            comp: Component = FunctionComponent(
                component_id=cid,
                name=node.name,
                language=Language.PYTHON,
                file_path=relative_path,
                line_start=line_start,
                line_end=line_end,
                signature=signature,
                snippet=snippet,
                snippet_truncated=truncated,
                parameters=params,
                returns=returns,
                docstring=docstring,
                is_async=is_async,
                decorators=decorators,
                internal_calls=calls,
                external_libraries_used=libs,
                confidence=Confidence.high("Extracted directly from ast.FunctionDef."),
            )
        else:
            cid = component_id("mtd", relative_path, node.name, line_start)
            comp = MethodComponent(
                component_id=cid,
                name=node.name,
                language=Language.PYTHON,
                file_path=relative_path,
                line_start=line_start,
                line_end=line_end,
                signature=signature,
                snippet=snippet,
                snippet_truncated=truncated,
                parameters=params,
                returns=returns,
                docstring=docstring,
                is_async=is_async,
                decorators=decorators,
                parent_class_id=parent_class_id,
                is_classmethod=any(d == "classmethod" for d in decorators),
                is_staticmethod=any(d == "staticmethod" for d in decorators),
                is_property=any(d == "property" for d in decorators),
                internal_calls=calls,
                external_libraries_used=libs,
                confidence=Confidence.high("Extracted directly from ast.FunctionDef inside ClassDef."),
            )
        outcome.components.append(comp)

        # `defines` relationship: file (treated as a synthetic source) -> component.
        # We use the component_id as both end of the chain initially; the
        # extractor pass adds the file-level "defines" edge once file_ids exist.

        # Intra-file `calls` relationships. Targets are unresolved names; we
        # mark them is_resolved=False until the cross-file linker can pin them.
        for callee in calls:
            outcome.relationships.append(
                Relationship(
                    relationship_id=relationship_id(
                        RelationshipType.CALLS.value, cid, callee, line_start
                    ),
                    source_id=cid,
                    target_id=callee,  # placeholder: name, not id
                    relationship_type=RelationshipType.CALLS,
                    description=f"{node.name} calls {callee}",
                    evidence=Evidence(
                        file_path=relative_path,
                        line_start=line_start,
                        line_end=line_end,
                    ),
                    confidence=Confidence.medium("Static call name; cross-file target not yet resolved."),
                    is_resolved=False,
                    unresolved_target_name=callee,
                )
            )

    # ----------------------------------------------------------------- classes
    def _handle_class(
        self,
        node: ast.ClassDef,
        source: str,
        relative_path: str,
        outcome: ParseOutcome,
    ) -> None:
        line_start = node.lineno
        line_end = node.end_lineno or node.lineno
        snippet, truncated = _snippet(source, line_start, line_end, self.max_snippet_lines)
        bases = [_unparse(b) for b in node.bases]
        decorators = [_unparse(d) for d in node.decorator_list]
        docstring = ast.get_docstring(node)
        cid = component_id("cls", relative_path, node.name, line_start)

        # First pass: pull class-level variable names (for `class_variables`)
        # and walk methods.
        class_vars: list[str] = []
        instance_vars: list[str] = []
        method_ids: list[str] = []
        for child in node.body:
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # The method handler appends to outcome.components; we capture
                # its id by recomputing it here (cheap and deterministic).
                m_id = component_id("mtd", relative_path, child.name, child.lineno)
                method_ids.append(m_id)
                self._handle_function(child, source, relative_path, outcome, parent_class_id=cid)
                if child.name == "__init__":
                    instance_vars.extend(_self_attribute_assignments(child))
            elif isinstance(child, (ast.Assign, ast.AnnAssign)):
                for tgt in _assign_targets(child):
                    class_vars.append(tgt)

        comp = ClassComponent(
            component_id=cid,
            name=node.name,
            language=Language.PYTHON,
            file_path=relative_path,
            line_start=line_start,
            line_end=line_end,
            signature=f"class {node.name}({', '.join(bases)})" if bases else f"class {node.name}",
            snippet=snippet,
            snippet_truncated=truncated,
            base_classes=bases,
            docstring=docstring,
            decorators=decorators,
            method_ids=method_ids,
            class_variables=class_vars,
            instance_variables=instance_vars,
            confidence=Confidence.high("Extracted directly from ast.ClassDef."),
        )
        outcome.components.append(comp)

        # Inheritance relationships — unresolved (base name, not id).
        for base in bases:
            outcome.relationships.append(
                Relationship(
                    relationship_id=relationship_id(
                        RelationshipType.INHERITS_FROM.value, cid, base, line_start
                    ),
                    source_id=cid,
                    target_id=base,
                    relationship_type=RelationshipType.INHERITS_FROM,
                    description=f"{node.name} inherits from {base}",
                    evidence=Evidence(
                        file_path=relative_path, line_start=line_start, line_end=line_start
                    ),
                    confidence=Confidence.medium("Base class name; cross-file id not resolved."),
                    is_resolved=False,
                    unresolved_target_name=base,
                )
            )

        # `contains` relationships: class -> each method id (resolved).
        for m_id in method_ids:
            outcome.relationships.append(
                Relationship(
                    relationship_id=relationship_id(
                        RelationshipType.CONTAINS.value, cid, m_id, line_start
                    ),
                    source_id=cid,
                    target_id=m_id,
                    relationship_type=RelationshipType.CONTAINS,
                    description=f"{node.name} contains method {m_id}",
                    evidence=Evidence(
                        file_path=relative_path, line_start=line_start, line_end=line_end
                    ),
                    confidence=Confidence.high("Class body owns this method per AST."),
                )
            )

    # ----------------------------------------------------- module-level vars
    def _handle_module_assignment(
        self,
        node: ast.Assign | ast.AnnAssign,
        source: str,
        relative_path: str,
        outcome: ParseOutcome,
    ) -> None:
        for name in _assign_targets(node):
            if not (name.isupper() and name.replace("_", "").isalnum()):
                # Only treat ALL_CAPS as constants. Other module-level names
                # are too noisy at this stage.
                continue
            line_start = node.lineno
            line_end = node.end_lineno or node.lineno
            value_repr = None
            value_node = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
            if value_node is not None:
                try:
                    literal = ast.literal_eval(value_node)
                except (ValueError, SyntaxError):
                    literal = None
                if literal is not None:
                    value_repr = repr(literal)
                    if len(value_repr) > 200:
                        value_repr = value_repr[:200] + "..."
            cid = component_id("var", relative_path, name, line_start)
            outcome.components.append(
                VariableComponent(
                    component_id=cid,
                    name=name,
                    component_type=ComponentType.CONSTANT,
                    language=Language.PYTHON,
                    file_path=relative_path,
                    line_start=line_start,
                    line_end=line_end,
                    inferred_value=value_repr,
                    inferred_type=type(literal).__name__ if value_repr else None,
                    scope="module",
                    confidence=Confidence.high("ALL_CAPS module-level assignment."),
                )
            )

    # ------------------------------------------------------ tree-sitter path
    def _fallback_treesitter(
        self, source: str, relative_path: str, outcome: ParseOutcome
    ) -> None:
        """Best-effort extraction when ast can't parse the file at all.

        We only pull function/class names and line ranges. No call analysis,
        no params — those need a clean AST.
        """
        try:
            from tree_sitter_languages import get_parser  # local import: optional dep
        except ImportError:
            log.debug("tree-sitter-languages not installed; skipping fallback.")
            return
        try:
            parser = get_parser("python")
            tree = parser.parse(source.encode("utf-8"))
        except Exception as exc:  # pragma: no cover
            log.debug("tree-sitter parse failed for %s: %s", relative_path, exc)
            return

        cursor = tree.walk()
        # Iterative DFS over the tree-sitter tree. We stop descending into
        # function bodies because our fallback doesn't analyze them.
        def visit(node):
            t = node.type
            if t == "function_definition":
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = name_node.text.decode("utf-8")
                    line_start = node.start_point[0] + 1
                    line_end = node.end_point[0] + 1
                    snippet, truncated = _snippet(source, line_start, line_end, self.max_snippet_lines)
                    cid = component_id("fn", relative_path, name, line_start)
                    outcome.components.append(
                        FunctionComponent(
                            component_id=cid,
                            name=name,
                            language=Language.PYTHON,
                            file_path=relative_path,
                            line_start=line_start,
                            line_end=line_end,
                            snippet=snippet,
                            snippet_truncated=truncated,
                            confidence=Confidence.low(
                                "Tree-sitter fallback (file had syntax errors); body not analyzed."
                            ),
                        )
                    )
                return  # do not descend into the body
            if t == "class_definition":
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = name_node.text.decode("utf-8")
                    line_start = node.start_point[0] + 1
                    line_end = node.end_point[0] + 1
                    snippet, truncated = _snippet(source, line_start, line_end, self.max_snippet_lines)
                    cid = component_id("cls", relative_path, name, line_start)
                    outcome.components.append(
                        ClassComponent(
                            component_id=cid,
                            name=name,
                            language=Language.PYTHON,
                            file_path=relative_path,
                            line_start=line_start,
                            line_end=line_end,
                            snippet=snippet,
                            snippet_truncated=truncated,
                            confidence=Confidence.low(
                                "Tree-sitter fallback (file had syntax errors); methods not analyzed."
                            ),
                        )
                    )
            for child in node.children:
                visit(child)

        visit(cursor.node)


# =========================================================================
# Module-level helpers (kept out of the class to make them easy to unit-test)
# =========================================================================


def _unparse(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover
        return ""


def _snippet(
    source: str, line_start: int, line_end: int, max_lines: int
) -> tuple[str, bool]:
    lines = source.splitlines()
    chunk = lines[line_start - 1 : line_end]
    truncated = False
    if len(chunk) > max_lines:
        chunk = chunk[:max_lines]
        chunk.append(f"# ... {line_end - line_start - max_lines} more lines truncated ...")
        truncated = True
    return "\n".join(chunk), truncated


def _function_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args_src = _unparse(node.args)
    returns_src = f" -> {_unparse(node.returns)}" if node.returns else ""
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    return f"{prefix}{node.name}({args_src}){returns_src}"


def _extract_parameters(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[Parameter]:
    """Map an ast.arguments node into our Parameter list, preserving kind."""
    params: list[Parameter] = []
    args = node.args
    # Build a map of arg_name -> default_string for positional and kw-only.
    pos_defaults = args.defaults
    kw_defaults = args.kw_defaults
    pos_args_with_defaults: dict[str, str] = {}
    if pos_defaults:
        offset = len(args.args) + len(args.posonlyargs) - len(pos_defaults)
        all_pos = list(args.posonlyargs) + list(args.args)
        for i, default in enumerate(pos_defaults):
            target = all_pos[offset + i]
            pos_args_with_defaults[target.arg] = _unparse(default)

    for a in args.posonlyargs:
        params.append(
            Parameter(
                name=a.arg,
                type_hint=_unparse(a.annotation) if a.annotation else None,
                default=pos_args_with_defaults.get(a.arg),
                kind="positional_only",
            )
        )
    for a in args.args:
        params.append(
            Parameter(
                name=a.arg,
                type_hint=_unparse(a.annotation) if a.annotation else None,
                default=pos_args_with_defaults.get(a.arg),
                kind="positional",
            )
        )
    if args.vararg:
        params.append(
            Parameter(
                name=args.vararg.arg,
                type_hint=_unparse(args.vararg.annotation) if args.vararg.annotation else None,
                kind="var_positional",
            )
        )
    for a, d in zip(args.kwonlyargs, kw_defaults, strict=False):
        params.append(
            Parameter(
                name=a.arg,
                type_hint=_unparse(a.annotation) if a.annotation else None,
                default=_unparse(d) if d else None,
                kind="keyword_only",
            )
        )
    if args.kwarg:
        params.append(
            Parameter(
                name=args.kwarg.arg,
                type_hint=_unparse(args.kwarg.annotation) if args.kwarg.annotation else None,
                kind="var_keyword",
            )
        )
    return params


def _assign_targets(node: ast.Assign | ast.AnnAssign) -> list[str]:
    """Return the names assigned by an Assign/AnnAssign at module/class scope."""
    targets: list[str] = []
    if isinstance(node, ast.AnnAssign):
        if isinstance(node.target, ast.Name):
            targets.append(node.target.id)
    else:
        for t in node.targets:
            if isinstance(t, ast.Name):
                targets.append(t.id)
            elif isinstance(t, (ast.Tuple, ast.List)):
                for elt in t.elts:
                    if isinstance(elt, ast.Name):
                        targets.append(elt.id)
    return targets


def _self_attribute_assignments(func: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Find `self.x = ...` assignments inside __init__ to populate instance_variables."""
    out: list[str] = []
    for node in ast.walk(func):
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if (
                    isinstance(tgt, ast.Attribute)
                    and isinstance(tgt.value, ast.Name)
                    and tgt.value.id == "self"
                ):
                    out.append(tgt.attr)
    return sorted(set(out))


def _collect_imports(tree: ast.Module) -> list[dict]:
    """Pull all top-level imports from a module."""
    out: list[dict] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                out.append(
                    {
                        "kind": "import",
                        "module": alias.name,
                        "name": alias.name,
                        "alias": alias.asname,
                        "line": node.lineno,
                    }
                )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                out.append(
                    {
                        "kind": "from",
                        "module": mod,
                        "name": alias.name,
                        "alias": alias.asname,
                        "line": node.lineno,
                        "level": node.level,  # for relative imports
                    }
                )
    return out


def _collect_calls_and_libs(
    func: ast.FunctionDef | ast.AsyncFunctionDef, file_imports: list[str]
) -> tuple[list[str], list[str]]:
    """Walk a function body to collect call names and any library mentions.

    Returns (calls, libs) where:
      - calls: ordered, deduped list of callee names as written (e.g.
        'pd.read_csv', 'helper', 'self.method').
      - libs: subset of file_imports whose top-level module appears in the body.
    """
    calls_seen: dict[str, None] = {}
    used_libs: dict[str, None] = {}
    top_level_imports = {imp.split(".")[0] for imp in file_imports if imp}

    for node in ast.walk(func):
        if isinstance(node, ast.Call):
            name = _call_name(node.func)
            if name:
                calls_seen.setdefault(name, None)
                root = name.split(".")[0]
                if root in top_level_imports:
                    used_libs.setdefault(root, None)
        elif isinstance(node, ast.Attribute):
            # `pd.DataFrame` access without a call still counts as library use.
            root = _attribute_root(node)
            if root in top_level_imports:
                used_libs.setdefault(root, None)

    return list(calls_seen.keys()), list(used_libs.keys())


def _call_name(node: ast.AST) -> str | None:
    """Return a dotted name for `Name`, `Attribute`, or None for complex calls."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parts: list[str] = [node.attr]
        cur: ast.AST = node.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            return ".".join(reversed(parts))
        return None
    return None


def _attribute_root(node: ast.Attribute) -> str | None:
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        cur = cur.value
    if isinstance(cur, ast.Name):
        return cur.id
    return None


def is_stdlib_module(module_name: str) -> bool:
    """Used by the relationship extractor to categorize imports."""
    if not module_name:
        return False
    return module_name.split(".")[0] in _STDLIB_NAMES
