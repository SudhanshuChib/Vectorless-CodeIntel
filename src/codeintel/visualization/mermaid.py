"""Mermaid diagram generators (Phase 5).

Mermaid renders inside Markdown via fenced ```mermaid blocks. We produce
strings (the diagram source) — callers decide whether to embed in MD,
write to a file, or render via a JS library.

Diagrams produced:
  - repo_tree(intel)       — folder/file hierarchy as a Mermaid graph
  - execution_flow(intel)  — entry points -> components they call
  - data_lineage(intel)    — sources, transformations, targets
  - test_coverage(intel)   — tests -> components under test

All functions return a complete Mermaid source string. Long names are
truncated and special characters escaped to keep the diagram parsable.
"""

from __future__ import annotations

import re

from codeintel.schema import CodeIntelligence

# Maximum nodes/edges per diagram to keep them readable.
_MAX_TREE_NODES = 200
_MAX_FLOW_EDGES = 150
_MAX_LINEAGE_EDGES = 100
_MAX_COVERAGE_EDGES = 150


def repo_tree(intel: CodeIntelligence, max_depth: int = 5) -> str:
    """Render the repository folder/file structure as a Mermaid graph."""
    lines = ["graph TD"]
    root_label = _safe_label(intel.project_metadata.project_name or "root")
    root_id = "n0"
    lines.append(f'    {root_id}["{root_label}"]')

    counter = [1]  # mutable; closure-friendly

    def emit(parent_id: str, tree: dict, depth: int) -> None:
        if depth > max_depth:
            return
        if counter[0] > _MAX_TREE_NODES:
            return
        for name, value in sorted(tree.items()):
            if counter[0] > _MAX_TREE_NODES:
                lines.append(f'    {parent_id} -.->|"...truncated..."| nMORE["..."]')
                return
            node_id = f"n{counter[0]}"
            counter[0] += 1
            label = _safe_label(name)
            if isinstance(value, dict) and "file_id" not in value:
                # Folder
                lines.append(f'    {node_id}["📁 {label}"]')
                lines.append(f"    {parent_id} --> {node_id}")
                emit(node_id, value, depth + 1)
            else:
                # File leaf
                ftype = value.get("file_type", "file") if isinstance(value, dict) else "file"
                emoji = _file_emoji(ftype)
                lines.append(f'    {node_id}["{emoji} {label}"]')
                lines.append(f"    {parent_id} --> {node_id}")

    emit(root_id, intel.repository_structure.tree, 1)
    return "\n".join(lines)


def execution_flow(intel: CodeIntelligence) -> str:
    """Entry points and the components they reach (1-2 hops)."""
    lines = ["graph LR"]

    if not intel.entry_points:
        lines.append('    empty["No entry points detected"]')
        return "\n".join(lines)

    # Build a map: component_id -> component (for lookups)
    comp_by_id = {c.component_id: c for c in intel.components}

    # Build outgoing call edges: source_id -> [target_ids] (resolved only)
    out_edges: dict[str, list[str]] = {}
    for rel in intel.relationships:
        if rel.relationship_type.value == "calls" and rel.is_resolved:
            out_edges.setdefault(rel.source_id, []).append(rel.target_id)

    rendered_nodes: set[str] = set()
    edge_count = 0

    def render_node(node_id: str, label: str, kind: str = "comp") -> None:
        if node_id in rendered_nodes:
            return
        rendered_nodes.add(node_id)
        safe = _safe_label(label)
        if kind == "entry":
            lines.append(f'    {_safe_id(node_id)}(("🚀 {safe}"))')
        else:
            lines.append(f'    {_safe_id(node_id)}["{safe}"]')

    for ep in intel.entry_points[:30]:  # cap entry points shown
        ep_id = ep.entry_point_id
        ep_label = f"{ep.kind.value}: {ep.file_path.split('/')[-1]}"
        render_node(ep_id, ep_label, kind="entry")

        # If the entry point is anchored to a component, add that link first.
        if ep.component_id and ep.component_id in comp_by_id:
            tgt = comp_by_id[ep.component_id]
            render_node(tgt.component_id, tgt.name)
            lines.append(f"    {_safe_id(ep_id)} --> {_safe_id(tgt.component_id)}")
            edge_count += 1

            # One hop further: things this component calls.
            for callee_id in out_edges.get(tgt.component_id, [])[:8]:
                if edge_count >= _MAX_FLOW_EDGES:
                    break
                callee = comp_by_id.get(callee_id)
                if callee is None:
                    continue
                render_node(callee.component_id, callee.name)
                lines.append(
                    f"    {_safe_id(tgt.component_id)} --> {_safe_id(callee.component_id)}"
                )
                edge_count += 1

        if edge_count >= _MAX_FLOW_EDGES:
            lines.append(f'    truncation["...{_MAX_FLOW_EDGES}+ edges, truncated..."]')
            break

    return "\n".join(lines)


def data_lineage(intel: CodeIntelligence) -> str:
    """Render data lineage edges as a left-to-right Mermaid graph."""
    lines = ["graph LR"]

    if not intel.data_lineage:
        lines.append('    empty["No data lineage detected"]')
        return "\n".join(lines)

    rendered_nodes: set[str] = set()
    comp_by_id = {c.component_id: c for c in intel.components}

    def render_node(name: str, kind: str) -> str:
        node_id = _safe_id(f"ln_{name}")
        if node_id in rendered_nodes:
            return node_id
        rendered_nodes.add(node_id)
        safe = _safe_label(name)
        if kind == "table":
            lines.append(f'    {node_id}[("🗄️ {safe}")]')
        elif kind == "transform":
            lines.append(f'    {node_id}["⚙️ {safe}"]')
        else:
            lines.append(f'    {node_id}["📄 {safe}"]')
        return node_id

    for edge in intel.data_lineage[:_MAX_LINEAGE_EDGES]:
        src_kind = "transform" if edge.source.startswith(("fn_", "mtd_")) else _path_kind(edge.source)
        tgt_kind = "transform" if edge.target.startswith(("fn_", "mtd_")) else _path_kind(edge.target)

        # If the edge has a transformation component, render an intermediate node.
        if edge.transformation_component_id and edge.transformation_component_id in comp_by_id:
            tcomp = comp_by_id[edge.transformation_component_id]
            mid_id = render_node(f"{tcomp.name}()", "transform")
            src_id = render_node(edge.source, src_kind)
            tgt_id = render_node(edge.target, tgt_kind)
            # Avoid double-rendering when src or tgt IS the transformation.
            if src_id != mid_id:
                lines.append(f"    {src_id} --> {mid_id}")
            if tgt_id != mid_id:
                lines.append(f"    {mid_id} --> {tgt_id}")
        else:
            src_id = render_node(edge.source, src_kind)
            tgt_id = render_node(edge.target, tgt_kind)
            lines.append(f"    {src_id} --> {tgt_id}")

    if len(intel.data_lineage) > _MAX_LINEAGE_EDGES:
        lines.append(
            f'    truncation["...{len(intel.data_lineage) - _MAX_LINEAGE_EDGES} '
            f'more edges truncated..."]'
        )
    return "\n".join(lines)


def test_coverage(intel: CodeIntelligence) -> str:
    """Tests on the left, components-under-test on the right."""
    lines = ["graph LR"]

    if not intel.tests:
        lines.append('    empty["No tests linked"]')
        return "\n".join(lines)

    comp_by_id = {c.component_id: c for c in intel.components}
    rendered_nodes: set[str] = set()
    edge_count = 0

    def render(node_id: str, label: str, kind: str) -> None:
        if node_id in rendered_nodes:
            return
        rendered_nodes.add(node_id)
        safe = _safe_label(label)
        if kind == "test":
            lines.append(f'    {_safe_id(node_id)}[/"🧪 {safe}"/]')
        else:
            lines.append(f'    {_safe_id(node_id)}["{safe}"]')

    untested = []
    tested_ids: set[str] = set()

    for test in intel.tests:
        render(test.test_id, test.name, "test")
        for cid in test.tested_component_ids:
            if edge_count >= _MAX_COVERAGE_EDGES:
                break
            comp = comp_by_id.get(cid)
            if comp is None:
                continue
            render(comp.component_id, comp.name, "comp")
            lines.append(f"    {_safe_id(test.test_id)} -.-> {_safe_id(comp.component_id)}")
            edge_count += 1
            tested_ids.add(comp.component_id)
        if edge_count >= _MAX_COVERAGE_EDGES:
            break

    # Add a small "uncovered" cluster for visibility.
    for c in intel.components[:30]:
        if c.component_id in tested_ids:
            continue
        if c.component_type.value not in {"function", "method"}:
            continue
        untested.append(c)
    if untested:
        lines.append('    subgraph untested["⚠️  Uncovered"]')
        for c in untested[:10]:
            lines.append(f'        {_safe_id(c.component_id)}["{_safe_label(c.name)}"]')
        lines.append("    end")

    return "\n".join(lines)


# =========================================================================
# Helpers
# =========================================================================

_NODE_ID_RE = re.compile(r"[^a-zA-Z0-9_]+")

# Characters that break Mermaid label parsing inside `["..."]`.
# This list is comprehensive — Mermaid v10 is finicky about anything that
# overlaps its own syntax.  We replace each with a visually-similar but safe
# substitute so the label still reads naturally.
_LABEL_REPLACEMENTS = {
    '"': "'",     # double quote breaks the surrounding ["..."] wrapper
    "\\": "/",    # backslash is an escape char in Mermaid strings
    "\n": " ",
    "\r": " ",
    "\t": " ",
    "(": "[",     # Mermaid uses (...) as round-node shape — replace with [
    ")": "]",
    "[": " ",     # Mermaid uses [...] as rect node — strip from labels
    "]": " ",
    "{": " ",     # Mermaid uses {...} as rhombus node
    "}": " ",
    "|": " ",     # Mermaid uses | as edge-label delimiter
    "<": " ",     # angle brackets — Mermaid sometimes parses as HTML
    ">": " ",
    "`": "'",     # backtick — used for code spans in some Mermaid contexts
    "#": " ",     # # starts a comment in Mermaid
    ";": " ",     # ; is a statement separator
    "&": "+",     # HTML entity start
}


def _safe_id(raw: str) -> str:
    """Mermaid node IDs must be alphanumeric/underscore."""
    cleaned = _NODE_ID_RE.sub("_", raw)
    if not cleaned or cleaned[0].isdigit():
        cleaned = "n_" + cleaned
    return cleaned[:60]


def _safe_label(raw: str, max_len: int = 50) -> str:
    """Strip characters Mermaid can't handle inside quoted labels.

    Mermaid v10 fails on parentheses, square brackets, pipes, angle brackets,
    quotes, backticks, hashes, semicolons, and several others — many of these
    overlap with its node-shape and edge-label syntax. We replace each with a
    visually-similar but safe substitute, then truncate.
    """
    if raw is None:
        return ""
    s = str(raw)
    for bad, good in _LABEL_REPLACEMENTS.items():
        s = s.replace(bad, good)
    # Collapse runs of whitespace introduced by the replacements above.
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[: max_len - 3] + "..."
    return s


def _file_emoji(file_type: str) -> str:
    """Emoji prefix for a file type in the repo tree."""
    return {
        "python": "🐍",
        "test_python": "🧪",
        "r": "📊",
        "test_r": "🧪",
        "jupyter": "📓",
        "rmarkdown": "📑",
        "sql": "🗃️",
        "yaml": "⚙️",
        "json": "⚙️",
        "toml": "⚙️",
        "ini": "⚙️",
        "env": "🔐",
        "markdown": "📝",
    }.get(file_type, "📄")


def _path_kind(name: str) -> str:
    """Best-effort kind for a lineage endpoint string."""
    if name.startswith("<var:"):
        return "var"
    if "/" in name or name.endswith((".csv", ".parquet", ".json", ".xlsx", ".rds")):
        return "file"
    if "." in name and len(name.split(".")) <= 3:
        # Heuristic: looks like db.schema.table
        return "table"
    return "file"