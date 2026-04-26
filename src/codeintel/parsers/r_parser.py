"""R parser via tree-sitter-r.

Strategy:
  1. Parse source with tree-sitter-r (pure-Python install, no R needed).
  2. Walk the syntax tree extracting function definitions, library/require
     calls, common data operations.

What we extract per Req 8.4:
  - Functions: name, signature, parameters, line range, snippet.
    Detected from `name <- function(args) { ... }` and
    `name = function(args) ...` patterns.
  - Library imports: library(pkg), require(pkg), requireNamespace("pkg").
  - Internal calls: function calls inside function bodies.
  - External libraries used: cross-referenced against imports.

What we do NOT do here:
  - Cross-file resolution of `source("other.R")` (Phase 3).
  - Deep semantic understanding of dplyr verb chains (Phase 3 lineage).
  - S4/R6 class extraction (rare in analytics codebases; can extend later).
"""

from __future__ import annotations

from pathlib import Path

from codeintel.parsers.base import BaseParser, ParseOutcome
from codeintel.schema.components import (
    FunctionComponent,
    Language,
    Parameter,
    ReturnInfo,
)
from codeintel.schema.confidence import Confidence, Evidence
from codeintel.schema.relationships import Relationship, RelationshipType
from codeintel.utils.ids import component_id, relationship_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


class RParser(BaseParser):
    """R language parser using tree-sitter-r."""

    name = "r"

    def __init__(
        self,
        max_snippet_lines: int = 200,
        extract_pipe_chains: bool = True,
    ) -> None:
        self.max_snippet_lines = max_snippet_lines
        self.extract_pipe_chains = extract_pipe_chains
        self._parser = None  # lazy init

    def _get_parser(self):
        """Lazy-load tree-sitter-r so the import only fails when this parser runs."""
        if self._parser is None:
            try:
                from tree_sitter_languages import get_parser
                self._parser = get_parser("r")
            except ImportError as exc:
                raise ImportError(
                    "tree-sitter-languages not installed. Run: pip install tree-sitter-languages"
                ) from exc
            except Exception as exc:
                raise RuntimeError(f"Could not initialize tree-sitter-r: {exc}") from exc
        return self._parser

    def parse(self, file_path: Path, relative_path: str) -> ParseOutcome:
        outcome = ParseOutcome()
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            outcome.parse_error = f"Could not read file: {exc}"
            return outcome

        outcome.line_count = source.count("\n") + 1
        source_bytes = source.encode("utf-8")

        try:
            parser = self._get_parser()
            tree = parser.parse(source_bytes)
        except Exception as exc:
            outcome.parse_error = f"tree-sitter-r failed: {exc}"
            return outcome

        # Phase 1: collect imports across the whole file (used as context for
        # later function-body analysis).
        file_imports = _collect_r_imports(tree.root_node, source_bytes)
        outcome.file_imports = sorted(set(file_imports))

        # Phase 2: walk top-level looking for function definitions.
        for node in tree.root_node.children:
            self._handle_top_level(node, source, source_bytes, relative_path, outcome)

        return outcome

    # --------------------------------------------------------------- helpers

    def _handle_top_level(
        self,
        node,
        source: str,
        source_bytes: bytes,
        relative_path: str,
        outcome: ParseOutcome,
    ) -> None:
        """A top-level node: could be an assignment that creates a function."""
        # Two patterns produce a function:
        #   name <- function(args) ...
        #   name = function(args) ...
        # In tree-sitter-r both are represented as a binary_operator (or
        # left_assignment) node whose RHS is a function_definition.

        fn_info = _extract_function_assignment(node, source_bytes)
        if fn_info is None:
            return

        name, fn_node = fn_info
        line_start = fn_node.start_point[0] + 1
        line_end = fn_node.end_point[0] + 1
        snippet, truncated = _snippet(source, line_start, line_end, self.max_snippet_lines)
        params = _extract_r_parameters(fn_node, source_bytes)
        signature = _r_signature(name, params)
        calls, libs = _collect_r_calls_and_libs(fn_node, source_bytes, outcome.file_imports)

        cid = component_id("fn", relative_path, name, line_start)
        outcome.components.append(
            FunctionComponent(
                component_id=cid,
                name=name,
                language=Language.R,
                file_path=relative_path,
                line_start=line_start,
                line_end=line_end,
                signature=signature,
                snippet=snippet,
                snippet_truncated=truncated,
                parameters=params,
                returns=ReturnInfo(),
                internal_calls=calls,
                external_libraries_used=libs,
                confidence=Confidence.high("Extracted from tree-sitter-r function_definition."),
            )
        )

        # Intra-file calls: like Python, names are unresolved at this stage.
        for callee in calls:
            outcome.relationships.append(
                Relationship(
                    relationship_id=relationship_id(
                        RelationshipType.CALLS.value, cid, callee, line_start
                    ),
                    source_id=cid,
                    target_id=callee,
                    relationship_type=RelationshipType.CALLS,
                    description=f"{name} calls {callee}",
                    evidence=Evidence(
                        file_path=relative_path,
                        line_start=line_start,
                        line_end=line_end,
                    ),
                    confidence=Confidence.medium(
                        "Static call name; cross-file target not yet resolved."
                    ),
                    is_resolved=False,
                    unresolved_target_name=callee,
                )
            )


# =========================================================================
# Module-level helpers
# =========================================================================

# tree-sitter-r node types we care about (subset; the actual grammar is large).
# See: https://github.com/r-lib/tree-sitter-r/blob/main/grammar.js
_FUNC_DEF_TYPES = {"function_definition"}
_ASSIGNMENT_TYPES = {"left_assignment", "equals_assignment", "binary_operator"}
_CALL_TYPES = {"call", "function_call"}


def _node_text(node, source_bytes: bytes) -> str:
    """Decode a tree-sitter node back to its source text."""
    return source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _extract_function_assignment(node, source_bytes: bytes) -> tuple[str, object] | None:
    """If `node` is `name <- function(...)` or `name = function(...)`, return
    (name, function_node). Otherwise None.
    """
    # tree-sitter-r typically wraps `<-` or `=` assignments in a
    # left_assignment / equals_assignment / binary_operator node.
    if node.type not in _ASSIGNMENT_TYPES:
        return None

    # Look for an assignment operator child and a function_definition on RHS.
    lhs = None
    rhs = None
    op_seen = False
    for child in node.children:
        text = _node_text(child, source_bytes).strip()
        if text in {"<-", "<<-", "="}:
            op_seen = True
            continue
        if not op_seen:
            lhs = child
        else:
            rhs = child

    if rhs is None:
        return None
    if rhs.type not in _FUNC_DEF_TYPES:
        return None
    if lhs is None:
        return None

    # The LHS should be an identifier — the function name. If it's something
    # complex (like `obj$method`), we skip — that's S3/S4 method assignment
    # which we don't model in v1.
    name = _node_text(lhs, source_bytes).strip()
    if not name or not _is_simple_r_identifier(name):
        return None

    return name, rhs


def _is_simple_r_identifier(s: str) -> bool:
    """True if s is a plain R name (letters, digits, dots, underscores, no $/@/etc)."""
    if not s:
        return False
    if any(c in s for c in "$@()[]{}<>,;"):
        return False
    # R allows dots in names (e.g. data.frame), but the LHS of `<-` should
    # still be a single token.
    return all(c.isalnum() or c in "._" for c in s) and not s[0].isdigit()


def _extract_r_parameters(fn_node, source_bytes: bytes) -> list[Parameter]:
    """Pull parameters from an R function_definition node.

    Grammar shape (approximate):
      function_definition
        ├─ "function"
        ├─ formal_parameters / parameters
        │    ├─ parameter
        │    │    ├─ name (identifier)
        │    │    └─ default? (any expression)
        │    └─ ...
        └─ body
    """
    params: list[Parameter] = []
    # Find the parameters child.
    params_node = None
    for child in fn_node.children:
        if child.type in {"formal_parameters", "parameters"}:
            params_node = child
            break
    if params_node is None:
        return params

    for param in params_node.children:
        if param.type not in {"parameter", "formal_parameter"}:
            continue
        name = None
        default = None
        for sub in param.children:
            if sub.type == "identifier" and name is None:
                name = _node_text(sub, source_bytes).strip()
            elif _node_text(sub, source_bytes).strip() == "=":
                continue
            elif name is not None and default is None and sub.type not in {",", "("}:
                # Anything after the `=` is the default expression.
                default = _node_text(sub, source_bytes).strip()
        if name:
            # Special-case `...` (R's variadic).
            kind = "var_positional" if name == "..." else "positional"
            params.append(Parameter(name=name, default=default, kind=kind))
    return params


def _r_signature(name: str, params: list[Parameter]) -> str:
    """Build a human-readable signature for display."""
    parts = []
    for p in params:
        if p.default is not None:
            parts.append(f"{p.name} = {p.default}")
        else:
            parts.append(p.name)
    return f"{name} <- function({', '.join(parts)})"


def _collect_r_imports(root, source_bytes: bytes) -> list[str]:
    """Walk the whole tree finding library() / require() / requireNamespace() calls."""
    imports: list[str] = []
    _walk_for_imports(root, source_bytes, imports)
    return imports


def _walk_for_imports(node, source_bytes: bytes, imports: list[str]) -> None:
    if node.type in _CALL_TYPES:
        # Inspect the call's function name and first argument.
        func_name = _call_function_name(node, source_bytes)
        if func_name in {"library", "require", "requireNamespace"}:
            arg = _first_call_argument_text(node, source_bytes)
            if arg:
                # library(dplyr) -> arg is "dplyr"; library("dplyr") -> "\"dplyr\"".
                pkg = arg.strip().strip('"').strip("'")
                if pkg:
                    imports.append(pkg)
    for child in node.children:
        _walk_for_imports(child, source_bytes, imports)


def _call_function_name(call_node, source_bytes: bytes) -> str | None:
    """Extract the called function's name from a call node."""
    # In tree-sitter-r, a `call` node typically has a `function`/`name` child.
    for child in call_node.children:
        if child.type == "identifier":
            return _node_text(child, source_bytes).strip()
        if child.type in {"namespace_get", "namespace_get_internal", "dollar"}:
            # pkg::fn or pkg:::fn or x$y — capture full qualified name
            return _node_text(child, source_bytes).strip()
    # Fallback: take the first non-paren child as the function expression.
    for child in call_node.children:
        if child.type not in {"(", ")"}:
            text = _node_text(child, source_bytes).strip()
            if text:
                return text.split("(")[0]  # strip any trailing arg list
    return None


def _first_call_argument_text(call_node, source_bytes: bytes) -> str | None:
    """Return the text of the first positional argument in a call."""
    args_node = None
    for child in call_node.children:
        if child.type in {"arguments", "argument_list"}:
            args_node = child
            break
    if args_node is None:
        # Newer tree-sitter-r versions may flatten args directly into the call.
        in_parens = False
        for child in call_node.children:
            if _node_text(child, source_bytes).strip() == "(":
                in_parens = True
                continue
            if in_parens and child.type not in {")", ","}:
                return _node_text(child, source_bytes).strip()
        return None

    for child in args_node.children:
        if child.type in {",", "(", ")"}:
            continue
        text = _node_text(child, source_bytes).strip()
        if text:
            return text
    return None


def _collect_r_calls_and_libs(
    fn_node, source_bytes: bytes, file_imports: list[str]
) -> tuple[list[str], list[str]]:
    """Walk a function body collecting call names and used libraries.

    Returns (calls, libs) similar to the Python parser:
      - calls: ordered, deduped list of callee names (e.g. 'mean', 'dplyr::filter')
      - libs: subset of file_imports whose name appears in the body
    """
    calls_seen: dict[str, None] = {}
    used_libs: dict[str, None] = {}
    imports_set = set(file_imports)

    def visit(n):
        if n.type in _CALL_TYPES:
            name = _call_function_name(n, source_bytes)
            if name and _is_simple_r_identifier(name.split("::")[0]):
                calls_seen.setdefault(name, None)
                # If the call is qualified (pkg::fn), record the package.
                if "::" in name:
                    pkg = name.split("::")[0]
                    if pkg in imports_set:
                        used_libs.setdefault(pkg, None)
        # Identifier reference like `dplyr` (without ::) — also a hint.
        if n.type == "identifier":
            text = _node_text(n, source_bytes).strip()
            if text in imports_set:
                used_libs.setdefault(text, None)
        for child in n.children:
            visit(child)

    # Find the body of the function and walk it.
    body = None
    for child in fn_node.children:
        if child.type in {"brace_list", "block", "body"} or (
            child.type not in {"function", "formal_parameters", "parameters", "(", ")"}
            and child == fn_node.children[-1]
        ):
            body = child
            break
    if body is not None:
        visit(body)
    else:
        visit(fn_node)

    return list(calls_seen.keys()), list(used_libs.keys())


def _snippet(
    source: str, line_start: int, line_end: int, max_lines: int
) -> tuple[str, bool]:
    """Same snippet/truncation logic as the Python parser (kept duplicated to
    avoid coupling parsers; a future refactor could extract this)."""
    lines = source.splitlines()
    chunk = lines[line_start - 1:line_end]
    truncated = False
    if len(chunk) > max_lines:
        chunk = chunk[:max_lines]
        chunk.append(f"# ... {line_end - line_start - max_lines} more lines truncated ...")
        truncated = True
    return "\n".join(chunk), truncated
