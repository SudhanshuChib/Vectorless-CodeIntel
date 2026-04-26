"""Static HTML report.

Produces a self-contained HTML file (single page, no server required) with:
  - Project overview (stats, languages, entry points)
  - Embedded Mermaid diagrams (rendered client-side via mermaid.js CDN)
  - Searchable component tables
  - SQL artifacts table (if any)
  - Data lineage table (if any)
  - Test coverage summary

Designed as a leave-behind artifact: open in any browser, share via email.
"""

from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path

from codeintel.schema import CodeIntelligence
from codeintel.visualization import mermaid


def render_html_report(intel: CodeIntelligence) -> str:
    """Return a complete HTML document as a string."""
    # Build the components table HTML.
    comp_rows = []
    for c in intel.components[:500]:  # cap for browser performance
        summary = escape((c.summary or "")[:150])
        comp_rows.append(
            f"<tr>"
            f"<td>{escape(c.component_type.value)}</td>"
            f"<td><strong>{escape(c.name)}</strong></td>"
            f"<td>{escape(c.language.value)}</td>"
            f"<td><code>{escape(c.file_path)}:{c.line_start}</code></td>"
            f"<td>{summary}</td>"
            f"</tr>"
        )

    # SQL artifacts table.
    sql_rows = []
    for s in intel.sql_artifacts[:200]:
        sql_rows.append(
            f"<tr>"
            f"<td>{escape(s.operation.value.upper())}</td>"
            f"<td>{escape(', '.join(s.tables_read[:5]))}</td>"
            f"<td>{escape(', '.join(s.tables_written[:5]))}</td>"
            f"<td><code>{escape(s.defining_file_path)}</code></td>"
            f"<td><code>{escape((s.execution_function or ''))}</code></td>"
            f"</tr>"
        )

    # Lineage table.
    lineage_rows = []
    for e in intel.data_lineage[:200]:
        lineage_rows.append(
            f"<tr>"
            f"<td>{escape(e.source[:60])}</td>"
            f"<td>→</td>"
            f"<td>{escape(e.target[:60])}</td>"
            f"<td>{escape(e.confidence.level.value)}</td>"
            f"</tr>"
        )

    # Tests table.
    test_rows = []
    for t in intel.tests[:200]:
        test_rows.append(
            f"<tr>"
            f"<td><strong>{escape(t.name)}</strong></td>"
            f"<td>{escape(t.framework)}</td>"
            f"<td>{escape(t.file_path)}</td>"
            f"<td>{len(t.tested_component_ids)}</td>"
            f"</tr>"
        )

    # Entry points list.
    ep_items = []
    for ep in intel.entry_points[:50]:
        ep_items.append(
            f"<li><strong>{escape(ep.kind.value)}</strong> — "
            f"<code>{escape(ep.file_path)}</code>"
            f"{(' — ' + escape(ep.description)) if ep.description else ''}"
            f"</li>"
        )

    # Mermaid diagram sources.
    repo_tree_md = mermaid.repo_tree(intel)
    flow_md = mermaid.execution_flow(intel)
    lineage_md = mermaid.data_lineage(intel)
    coverage_md = mermaid.test_coverage(intel)

    # Project summary text.
    proj_summary = ""
    if intel.summaries.project.purpose:
        proj_summary = f"<p>{escape(intel.summaries.project.purpose)}</p>"

    return _HTML_TEMPLATE.format(
        title=escape(intel.project_metadata.project_name),
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        languages=", ".join(escape(l.value) for l in intel.project_metadata.primary_languages),
        n_files=len(intel.files),
        n_components=len(intel.components),
        n_relationships=len(intel.relationships),
        n_sql=len(intel.sql_artifacts),
        n_configs=len(intel.configuration_artifacts),
        n_lineage=len(intel.data_lineage),
        n_tests=len(intel.tests),
        n_entry_points=len(intel.entry_points),
        n_notebook_cells=len(intel.runtime_artifacts),
        project_summary=proj_summary,
        entry_points_html="\n".join(ep_items) or "<li><em>None detected</em></li>",
        repo_tree_diagram=repo_tree_md,
        flow_diagram=flow_md,
        lineage_diagram=lineage_md,
        coverage_diagram=coverage_md,
        component_rows="\n".join(comp_rows),
        sql_rows="\n".join(sql_rows),
        lineage_rows="\n".join(lineage_rows),
        test_rows="\n".join(test_rows),
    )


def write_html_report(intel: CodeIntelligence, output_path: Path) -> Path:
    """Render and write the report. Returns the output path."""
    html = render_html_report(intel)
    output_path.write_text(html, encoding="utf-8")
    return output_path


# A single-file template — Mermaid + minimal CSS + a tiny search filter for tables.
_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title} — Code Intelligence Report</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
          margin: 0; padding: 0; color: #222; background: #f7f8fa; }}
  header {{ background: #1f2937; color: #fff; padding: 24px 40px; }}
  header h1 {{ margin: 0 0 6px 0; }}
  header .meta {{ font-size: 0.9em; opacity: 0.85; }}
  main {{ max-width: 1200px; margin: 0 auto; padding: 24px 40px 60px; }}
  section {{ background: #fff; border-radius: 8px; padding: 24px; margin: 20px 0;
             box-shadow: 0 1px 3px rgba(0,0,0,0.06); }}
  h2 {{ margin-top: 0; border-bottom: 2px solid #e5e7eb; padding-bottom: 8px; }}
  .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
            gap: 12px; }}
  .stat {{ background: #f3f4f6; padding: 14px; border-radius: 6px; text-align: center; }}
  .stat .value {{ font-size: 1.6em; font-weight: 600; color: #1f2937; }}
  .stat .label {{ color: #6b7280; font-size: 0.85em; margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.9em; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #e5e7eb; text-align: left;
            vertical-align: top; }}
  th {{ background: #f9fafb; font-weight: 600; position: sticky; top: 0; }}
  tr:hover {{ background: #f9fafb; }}
  code {{ background: #f3f4f6; padding: 1px 5px; border-radius: 3px;
          font-size: 0.92em; }}
  ul {{ padding-left: 20px; }}
  .filter {{ width: 100%; padding: 8px; border: 1px solid #d1d5db; border-radius: 4px;
             margin-bottom: 10px; box-sizing: border-box; }}
  .table-wrap {{ max-height: 500px; overflow: auto; }}
  .mermaid-wrap {{ overflow-x: auto; padding: 10px 0; }}
  details {{ margin: 10px 0; }}
  summary {{ cursor: pointer; padding: 8px; background: #f3f4f6; border-radius: 4px; }}
</style>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
<script>
  document.addEventListener('DOMContentLoaded', function() {{
    if (window.mermaid) {{
      mermaid.initialize({{ startOnLoad: true, securityLevel: 'loose',
                            theme: 'default', maxTextSize: 200000 }});
    }}
    // Per-table search filters
    document.querySelectorAll('.filter').forEach(function(input) {{
      input.addEventListener('input', function() {{
        var q = input.value.toLowerCase();
        var table = input.nextElementSibling.querySelector('table');
        if (!table) return;
        Array.from(table.tBodies[0].rows).forEach(function(row) {{
          row.style.display = row.textContent.toLowerCase().includes(q) ? '' : 'none';
        }});
      }});
    }});
  }});
</script>
</head>
<body>
<header>
  <h1>{title}</h1>
  <div class="meta">Code Intelligence Report — generated {generated_at}</div>
</header>
<main>

<section>
  <h2>Overview</h2>
  {project_summary}
  <div class="stats">
    <div class="stat"><div class="value">{n_files}</div><div class="label">Files</div></div>
    <div class="stat"><div class="value">{n_components}</div><div class="label">Components</div></div>
    <div class="stat"><div class="value">{n_relationships}</div><div class="label">Relationships</div></div>
    <div class="stat"><div class="value">{n_entry_points}</div><div class="label">Entry points</div></div>
    <div class="stat"><div class="value">{n_sql}</div><div class="label">SQL artifacts</div></div>
    <div class="stat"><div class="value">{n_configs}</div><div class="label">Config keys</div></div>
    <div class="stat"><div class="value">{n_lineage}</div><div class="label">Lineage edges</div></div>
    <div class="stat"><div class="value">{n_tests}</div><div class="label">Tests</div></div>
    <div class="stat"><div class="value">{n_notebook_cells}</div><div class="label">Notebook cells</div></div>
  </div>
  <p style="margin-top: 16px;"><strong>Languages:</strong> {languages}</p>
</section>

<section>
  <h2>Entry Points</h2>
  <ul>{entry_points_html}</ul>
</section>

<section>
  <h2>Repository Structure</h2>
  <details><summary>Show repo tree diagram</summary>
    <div class="mermaid-wrap"><div class="mermaid">
{repo_tree_diagram}
    </div></div>
  </details>
</section>

<section>
  <h2>Execution Flow</h2>
  <p>Entry points and the components they reach.</p>
  <div class="mermaid-wrap"><div class="mermaid">
{flow_diagram}
  </div></div>
</section>

<section>
  <h2>Data Lineage</h2>
  <div class="mermaid-wrap"><div class="mermaid">
{lineage_diagram}
  </div></div>

  <h3>Lineage edges</h3>
  <input class="filter" placeholder="Filter lineage rows...">
  <div class="table-wrap"><table>
    <thead><tr><th>Source</th><th></th><th>Target</th><th>Confidence</th></tr></thead>
    <tbody>{lineage_rows}</tbody>
  </table></div>
</section>

<section>
  <h2>Test Coverage</h2>
  <div class="mermaid-wrap"><div class="mermaid">
{coverage_diagram}
  </div></div>

  <input class="filter" placeholder="Filter tests...">
  <div class="table-wrap"><table>
    <thead><tr><th>Test</th><th>Framework</th><th>File</th><th>Components covered</th></tr></thead>
    <tbody>{test_rows}</tbody>
  </table></div>
</section>

<section>
  <h2>Components</h2>
  <input class="filter" placeholder="Filter by name, type, file, or summary...">
  <div class="table-wrap"><table>
    <thead><tr><th>Type</th><th>Name</th><th>Lang</th><th>Location</th><th>Summary</th></tr></thead>
    <tbody>{component_rows}</tbody>
  </table></div>
</section>

<section>
  <h2>SQL Artifacts</h2>
  <input class="filter" placeholder="Filter SQL...">
  <div class="table-wrap"><table>
    <thead><tr><th>Operation</th><th>Reads</th><th>Writes</th><th>File</th><th>Executor</th></tr></thead>
    <tbody>{sql_rows}</tbody>
  </table></div>
</section>

</main>
</body>
</html>"""
