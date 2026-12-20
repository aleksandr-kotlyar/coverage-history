"""Standalone HTML pages for GitLab Pages and S3 coverage reports."""

import html
import re
from datetime import datetime, timezone
from pathlib import Path

import history

ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def read_asset(name: str) -> str:
    return (ASSETS_DIR / name).read_text(encoding="utf-8").rstrip("\n")


TABLE_SORT_SCRIPT = read_asset("table-sort.js")
HOME_PAGE_CSS = read_asset("home.css")
REPORT_PAGE_CSS = read_asset("style.css")
# Keep the original Pages history HTML byte-for-byte, including its smaller stylesheet.
PAGES_HISTORY_CSS = re.sub(r"\.muted\s*\{[^}]*\} *", "", REPORT_PAGE_CSS, count=1)


def table_sort_script(table_id: str) -> str:
    return TABLE_SORT_SCRIPT.replace("__TABLE_ID__", table_id)


def fmt_cov(v):
    return "N/A" if v is None else f"{v:.2f}%"


def fmt_diff(v):
    if v is None:
        return "N/A"
    return f"{'+' if v >= 0 else ''}{v:.2f}%"


def fmt_default_run(row):
    pipeline_id = row.get("pipeline_id")
    return f"{fmt_cov(row.get('coverage'))} (#{pipeline_id})" if pipeline_id else "N/A"


def coverage_cell(report_dir, row):
    value = fmt_cov(row.get("coverage"))
    if not row.get("has_report", True):
        return text_cell(value)
    return link_cell(f"{html.escape(report_dir)}/index.html", value, css_class="coverage")


def diff_cell(row, report_dir, value, default=None, *, highlight=False):
    base = history.commit_sha(default) if default is not None else row.get("prev_commit")
    pipeline = str(default.get("pipeline_id", "")) if default is not None else row.get("prev_pipeline")
    text = fmt_diff(value)
    path = None
    if pipeline and pipeline in row.get("diff_pipelines", []):
        path = f"diff/{pipeline}/index.html"
    elif base and base in row.get("diff_bases", []):
        # Older runs already published a standalone diff-cover page.
        path = f"diff-cover-{base}.html"
    if path and value is not None:
        href = html.escape(f"{report_dir}/{path}")
        text = f'<a class="coverage" href="{href}" title="Compare coverage">{text}</a>'
    attr = ' class="below-default"' if highlight and value is not None and value < 0 else ""
    return f"<td{attr}>{text}</td>"


def pages_summary(unit_name: str, nav_targets, rows, default_branch: str):
    default, comparisons = history.compare_with_default(rows, default_branch)
    default_cell = fmt_default_run(default)
    lines = []
    for r, vs_default in comparisons:
        report_dir = f"../{r['report_dir']}"
        lines.append(
            "<tr>"
            f"<td><a href='./branches/{r['slug']}/index.html'>{r['branch']}</a></td>"
            f"<td>{r.get('created_at', 'N/A')}</td>"
            f"<td><a href='{r['commit_url']}'>{r['short']}</a></td>"
            f"<td><a href='{r['pipeline_url']}'>#{r['pipeline_id']}</a></td>"
            f"{coverage_cell(report_dir, r)}"
            f"<td>{fmt_cov(r['prev'])}</td>"
            f"{diff_cell(r, report_dir, r['diff'])}"
            f"<td>{default_cell}</td>"
            f"{diff_cell(r, report_dir, vs_default, default)}"
            "</tr>"
        )

    nav_links = ['<a class="btn" href="../">Home</a>']
    for t in nav_targets:
        nav_links.append(f'<a class="btn" href="../{t["app"]}/">{t["name"]} Coverage</a>')

    return f"""<!doctype html>
<html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>{unit_name} Coverage</title>
<style>
{REPORT_PAGE_CSS}
</style></head><body><div class=\"card\"><h1>{unit_name} Coverage</h1>
<div class=\"nav\">{''.join(nav_links)}</div>
<p class=\"muted\">Select a branch for its history or a coverage percentage for the full report.</p>
<table id="summary-table"><thead><tr><th class="sortable" data-sort-type="string">Branch</th><th class="sortable" data-sort-type="date">Run Date</th><th>Commit</th><th>Pipeline</th><th>Coverage</th><th>Prev</th><th>Diff</th><th>{default_branch}</th><th>Vs {default_branch}</th></tr></thead><tbody>
{''.join(lines) if lines else f'<tr><td colspan="9">No {unit_name} reports found.</td></tr>'}
</tbody></table></div>
<script>
{table_sort_script("summary-table")}
</script>
</body></html>"""


def pages_branch(unit_name: str, branch: str, rows):
    lines = []
    for r in rows:
        report_dir = f"../../../{r['report_dir']}"
        lines.append(
            "<tr>"
            f"<td>{r.get('created_at', 'N/A')}</td>"
            f"<td><a href='{r['commit_url']}'>{r['short']}</a></td>"
            f"<td><a href='{r['pipeline_url']}'>#{r['pipeline_id']}</a></td>"
            f"{coverage_cell(report_dir, r)}"
            f"<td>{fmt_cov(r['prev'])}</td>"
            f"{diff_cell(r, report_dir, r['diff'])}"
            "</tr>"
        )
    return f"""<!doctype html>
<html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>{unit_name} Branch History: {branch}</title>
<style>
{PAGES_HISTORY_CSS}
</style></head><body><div class=\"card\"><h1>{unit_name} Branch History: {branch}</h1>
<div class=\"nav\"><a class=\"btn\" href=\"../../\">Back to Summary</a></div>
<table id="history-table"><thead><tr><th class="sortable" data-sort-type="date">Run Date</th><th>Commit</th><th>Pipeline</th><th>Coverage</th><th>Prev</th><th>Diff</th></tr></thead><tbody>
{''.join(lines) if lines else '<tr><td colspan="6">No branch history found.</td></tr>'}
</tbody></table></div>
<script>
{table_sort_script("history-table")}
</script>
</body></html>"""


def pages_home(targets):
    buttons = "".join(
        f"<a class=\"btn\" href=\"{t['app']}/\">{t['name']} Coverage</a>" for t in targets
    )
    names = "/".join(t["name"] for t in targets)
    return f"""<!doctype html>
<html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>Coverage Home</title>
<style>
{HOME_PAGE_CSS}
</style></head><body><div class=\"card\"><h1>Coverage Home</h1>
<p class=\"desc\">Single Pages deployment with links to {names} reports.</p>
<div class=\"grid\">{buttons}</div>
</div></body></html>"""


def link_cell(href: str, text, css_class: str = "") -> str:
    attr = f" class='{css_class}'" if css_class else ""
    return f"<td><a{attr} href='{href}'>{html.escape(str(text))}</a></td>"


def text_cell(text) -> str:
    return f"<td>{html.escape(str(text))}</td>"


def fmt_run_date(value) -> str:
    if not isinstance(value, str):
        return "N/A"
    try:
        created = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return "N/A"
    if created.tzinfo is not None:
        created = created.astimezone(timezone.utc)
    return created.strftime("%Y-%m-%d %H:%M:%S")


def render_table_page(title: str, nav_links, intro: str, table_id: str, header: str, rows_html: str) -> str:
    nav = "".join(f'<a class="btn" href="{href}">{html.escape(label)}</a>' for label, href in nav_links)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
{REPORT_PAGE_CSS}
{read_asset("s3.css")}
</style></head><body><div class="card"><h1>{html.escape(title)}</h1>
<div class="nav">{nav}</div>
<p class="muted">{intro}</p>
<table id="{table_id}"><thead><tr>{header}</tr></thead><tbody>
{rows_html}
</tbody></table></div>
<script>
{table_sort_script(table_id)}
</script>
</body></html>"""


def s3_run_cells(row, run_dir: str, pipeline_base: str) -> str:
    pipeline_id = str(row["pipeline_id"])
    label = f"#{pipeline_id}"
    pipeline = text_cell(label)
    if pipeline_base and history.PIPELINE_ID_RE.fullmatch(pipeline_id):
        pipeline = link_cell(pipeline_base + pipeline_id, label)
    return (
        text_cell(fmt_run_date(row.get("created_at")))
        + text_cell(row["commit_short_sha"])
        + pipeline
        + coverage_cell(f"{run_dir}/html", row)
        + text_cell(fmt_cov(row.get("prev")))
        + diff_cell(row, run_dir, row.get("diff"))
    )


def s3_summary(name: str, rows, default_branch: str, pipeline_base: str) -> str:
    default, comparisons = history.compare_with_default(rows, default_branch)
    default_cell = fmt_default_run(default)
    lines = []
    for r, vs_default in comparisons:
        branch_dir = f"branches/{r['branch_key']}"
        run_dir = f"{branch_dir}/runs/{r['run_key']}"
        lines.append(
            "<tr>"
            + link_cell(f"{branch_dir}/index.html", r["branch"])
            + s3_run_cells(r, run_dir, pipeline_base)
            + text_cell(default_cell)
            + diff_cell(r, run_dir, vs_default, default, highlight=True)
            + "</tr>"
        )
    header = (
        '<th class="sortable" data-sort-type="string">Branch</th>'
        '<th class="sortable" data-sort-type="string">Run Date (UTC)</th>'
        "<th>Commit</th><th>Pipeline</th>"
        "<th>Coverage</th><th>Prev</th><th>Diff</th>"
        f"<th>{html.escape(default_branch)}</th><th>Vs {html.escape(default_branch)}</th>"
    )
    body = "".join(lines) if lines else '<tr><td colspan="9">No reports found.</td></tr>'
    return render_table_page(
        f"{name} Coverage",
        [],
        "Latest pipeline per branch. Select a branch for its history or a coverage percentage for the HTML report.",
        "summary-table",
        header,
        body,
    )


def s3_branch(name: str, branch: str, rows, pipeline_base: str) -> str:
    nav = [("Back to Summary", "../../index.html")]
    if rows and rows[0].get("report_path"):
        nav.append(("Latest report", "latest/index.html"))
    lines = ["<tr>" + s3_run_cells(r, f"runs/{r['run_key']}", pipeline_base) + "</tr>" for r in rows]
    header = (
        '<th class="sortable" data-sort-type="string">Run Date (UTC)</th>'
        "<th>Commit</th><th>Pipeline</th><th>Coverage</th><th>Prev</th><th>Diff</th>"
    )
    body = "".join(lines) if lines else '<tr><td colspan="6">No runs found.</td></tr>'
    return render_table_page(
        f"{name} Branch History: {branch}",
        nav,
        "Select a coverage percentage for the HTML report.",
        "history-table",
        header,
        body,
    )


def s3_run(name: str, record: dict) -> str:
    title = f"{name} Run {record['run_key']}"
    report = '<a class="btn" href="html/index.html">Open coverage report</a>' if record["report_path"] else ""
    fields = (
        ("Branch", html.escape(f"{record['branch']} ({record['branch_key']})")),
        ("Pipeline", html.escape(f"#{record['pipeline_id']}")),
        ("Commit", html.escape(record["commit_short_sha"])),
        ("Created (UTC)", fmt_run_date(record.get("created_at"))),
        ("Lines coverage", fmt_cov(record["coverage"])),
    )
    rows = "".join(f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in fields)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
{REPORT_PAGE_CSS}
</style></head><body><div class="card"><h1>{html.escape(title)}</h1>
<div class="nav">{report}<a class="btn" href="../../index.html">Branch history</a><a class="btn" href="../../../../index.html">{html.escape(name)} coverage</a></div>
<table><tbody>
{rows}
</tbody></table></div>
</body></html>"""


def s3_latest(name: str, record: dict) -> str:
    # Storage keeps one copy of the report per run, so the stable latest link is a redirect page.
    # A summary-only run must not leave the previous report at the stable URL.
    report_href = f"../runs/{record['run_key']}/html/index.html" if record["report_path"] else "../index.html"
    label = "Open coverage report" if record["report_path"] else "Branch history"
    title = f"{name} latest coverage: {record['branch']}"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="0; url={report_href}">
<title>{html.escape(title)}</title></head><body>
<p>Latest coverage report of branch <code>{html.escape(record['branch'])}</code>: run {html.escape(record['run_key'])}, pipeline #{html.escape(record['pipeline_id'])}, lines {fmt_cov(record["coverage"])}.</p>
<p><a href="{report_href}">{label}</a>.</p>
</body></html>"""
