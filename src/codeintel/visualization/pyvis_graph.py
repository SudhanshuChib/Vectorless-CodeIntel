"""PyVis interactive graph generation.

PyVis produces standalone HTML files with a vis.js-rendered network — users
can drag, zoom, and click nodes. We use it for the component graph (which
gets too dense for Mermaid quickly).

The function returns the HTML as a string OR writes to disk. PyVis is an
optional dependency; if not installed, callers get a clear error.
"""

from __future__ import annotations

from pathlib import Path

from codeintel.schema import CodeIntelligence
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


def component_graph_html(
    intel: CodeIntelligence,
    output_path: Path | None = None,
    height_px: int = 800,
    physics: bool = True,
    max_nodes: int = 300,
) -> str | Path:
    """Render the component call graph as an interactive HTML file.

    Args:
        intel: the code intelligence document.
        output_path: if provided, write the HTML to this path and return it.
                     If None, return the HTML string.
        height_px: canvas height in pixels.
        physics: whether to enable the force-directed layout simulation.
        max_nodes: cap to keep the page responsive on large repos.
    """
    try:
        from pyvis.network import Network
    except ImportError as exc:
        raise ImportError(
            "pyvis not installed. Run: pip install pyvis"
        ) from exc

    net = Network(
        height=f"{height_px}px",
        width="100%",
        bgcolor="#ffffff",
        font_color="#333333",
        directed=True,
        notebook=False,
        cdn_resources="remote",
    )

    # Configure physics — gentle defaults that avoid jitter.
    if physics:
        net.barnes_hut(
            gravity=-3000,
            central_gravity=0.2,
            spring_length=120,
            spring_strength=0.05,
            damping=0.4,
        )
    else:
        net.toggle_physics(False)

    # 1. Add nodes for each component.
    comp_by_id = {c.component_id: c for c in intel.components}

    # Sort components by relationship-incidence so we keep the most-connected
    # ones when we have to truncate.
    incidence: dict[str, int] = {}
    for rel in intel.relationships:
        incidence[rel.source_id] = incidence.get(rel.source_id, 0) + 1
        incidence[rel.target_id] = incidence.get(rel.target_id, 0) + 1

    sorted_comps = sorted(
        intel.components,
        key=lambda c: -incidence.get(c.component_id, 0),
    )[:max_nodes]
    kept_ids = {c.component_id for c in sorted_comps}

    for comp in sorted_comps:
        kind = comp.component_type.value
        title = (
            f"<b>{comp.name}</b><br>"
            f"Type: {kind}<br>"
            f"File: {comp.file_path}:{comp.line_start}<br>"
            f"Language: {comp.language.value}"
        )
        if comp.summary:
            # Escape angle brackets to keep the tooltip safe.
            safe_summary = (
                str(comp.summary)
                .replace("<", "&lt;")
                .replace(">", "&gt;")
            )
            title += f"<br><br><i>{safe_summary[:300]}</i>"

        net.add_node(
            comp.component_id,
            label=comp.name[:30],
            title=title,
            color=_color_for_kind(kind),
            shape=_shape_for_kind(kind),
            size=15 + min(40, incidence.get(comp.component_id, 0) * 2),
        )

    # 2. Add edges for resolved relationships within kept nodes.
    edge_kinds_styles = {
        "calls": {"color": "#888", "dashes": False, "width": 1.5},
        "inherits_from": {"color": "#9b59b6", "dashes": False, "width": 2},
        "contains": {"color": "#3498db", "dashes": True, "width": 1},
        "tests": {"color": "#27ae60", "dashes": True, "width": 1},
        "executes_sql": {"color": "#e67e22", "dashes": False, "width": 1.5},
    }
    edge_count = 0
    for rel in intel.relationships:
        if rel.source_id not in kept_ids or rel.target_id not in kept_ids:
            continue
        if not rel.is_resolved:
            continue
        style = edge_kinds_styles.get(
            rel.relationship_type.value,
            {"color": "#aaa", "dashes": False, "width": 1},
        )
        net.add_edge(
            rel.source_id,
            rel.target_id,
            title=f"{rel.relationship_type.value} ({rel.confidence.level.value})",
            color=style["color"],
            dashes=style["dashes"],
            width=style["width"],
            arrows="to",
        )
        edge_count += 1

    log.info("PyVis graph: %d nodes, %d edges.", len(sorted_comps), edge_count)

    # 3. Output.
    if output_path is not None:
        # PyVis's save_graph writes to disk and returns the path.
        net.save_graph(str(output_path))
        return output_path
    return net.generate_html()


def _color_for_kind(kind: str) -> str:
    return {
        "function": "#3498db",
        "method": "#5dade2",
        "class": "#e74c3c",
        "variable": "#95a5a6",
        "constant": "#7f8c8d",
        "test": "#27ae60",
        "sql_query": "#e67e22",
        "config_key": "#f39c12",
        "notebook_cell": "#9b59b6",
        "app": "#16a085",
    }.get(kind, "#bdc3c7")


def _shape_for_kind(kind: str) -> str:
    return {
        "class": "diamond",
        "method": "ellipse",
        "function": "ellipse",
        "variable": "box",
        "constant": "box",
        "test": "triangle",
        "sql_query": "database",
        "config_key": "hexagon",
        "notebook_cell": "star",
    }.get(kind, "ellipse")
