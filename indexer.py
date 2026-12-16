#!/usr/bin/env python3
import hashlib
import html
import json
import os
import re
import shutil
import sys
from pathlib import Path
from datetime import datetime, timezone

GOLDEN_WARNING = "\033[38;5;179m"
RESET_COLOR = "\033[0m"

# COVERAGE_LAYOUT selects the output tree: "pages" is the GitLab Pages layout, "s3" is the
# object storage layout coverage/<project>/<service>/branches/<branch-key>/runs/<run-key>/.
PAGES_LAYOUT = "pages"
S3_LAYOUT = "s3"
DEFAULT_S3_PREFIX = "coverage"
TARGET_REQUIRED_FIELDS = ("app", "name", "job_name")
# Optional target fields: where the producer job left the HTML report and the summary file.
TARGET_OPTIONAL_FIELDS = ("html_dir", "summary_file")
PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
PIPELINE_ID_RE = re.compile(r"^[0-9]+$")
SHORT_SHA_RE = re.compile(r"^[0-9A-Za-z]+$")

# Client-side sorting for the tables on report pages.
TABLE_SORT_SCRIPT = """\
(function(){
  const table = document.getElementById("__TABLE_ID__");
  if (!table) return;
  const tbody = table.tBodies[0];
  const dirs = {};
  function valueFromCell(cell, type) {
    const raw = (cell.innerText || "").trim();
    if (type === "date") {
      const t = Date.parse(raw);
      return Number.isNaN(t) ? -Infinity : t;
    }
    return raw.toLowerCase();
  }
  table.querySelectorAll("th.sortable").forEach((th, idx) => {
    th.addEventListener("click", () => {
      const type = th.dataset.sortType || "string";
      dirs[idx] = dirs[idx] === "asc" ? "desc" : "asc";
      const factor = dirs[idx] === "asc" ? 1 : -1;
      const rows = Array.from(tbody.querySelectorAll("tr"));
      rows.sort((a, b) => {
        const av = valueFromCell(a.cells[idx], type);
        const bv = valueFromCell(b.cells[idx], type);
        if (av < bv) return -1 * factor;
        if (av > bv) return 1 * factor;
        return 0;
      });
      rows.forEach(r => tbody.appendChild(r));
    });
  });
})();"""

REPORT_PAGE_CSS = """body{font-family:ui-sans-serif,-apple-system,Segoe UI,Roboto,Arial;margin:24px;background:#0b1220;color:#e6edf7}
.card{max-width:1200px;margin:0 auto;border:1px solid #25314a;border-radius:14px;padding:20px;background:#111a2b}
.muted{color:#9fb0c9} a{color:#3ddc97;text-decoration:none;font-weight:700} a:hover{text-decoration:underline}
.nav{display:flex;gap:10px;flex-wrap:wrap;margin:8px 0 14px} .btn{display:inline-block;border:1px solid #25314a;border-radius:10px;padding:8px 12px;background:rgba(17,26,43,.65)}
table{width:100%;border-collapse:collapse;margin-top:14px} th,td{border-bottom:1px solid #25314a;padding:10px 8px;text-align:left} th{color:#9fb0c9;font-weight:600}
th.sortable{cursor:pointer}"""


def table_sort_script(table_id: str) -> str:
    return TABLE_SORT_SCRIPT.replace("__TABLE_ID__", table_id)


def fail(message: str):
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def slugify(ref: str) -> str:
    s = ref.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s[:63]).strip("-") or "ref"


def branch_key(raw_branch: str) -> str:
    # Raw branch names are not safe as storage paths (slashes, long names), so the path uses
    # a slug plus a short hash of the raw name that keeps distinct names distinct.
    digest = hashlib.sha1(raw_branch.encode("utf-8")).hexdigest()[:8]
    return f"{slugify(raw_branch)}-{digest}"


def target_html_dir(target: dict) -> Path:
    return Path(target.get("html_dir") or f"build/coverage_html_{target['job_name']}")


def target_summary_file(target: dict) -> Path:
    return Path(target.get("summary_file") or f"build/coverage-summary_{target['job_name']}.txt")


def parse_lines_percent(summary_file: Path):
    if not summary_file.exists():
        return None
    for line in summary_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.strip().startswith("lines"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].endswith("%"):
                try:
                    return float(parts[1].strip("%"))
                except Exception:
                    return None
    return None


def load_manifest(path: Path):
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_manifest(path: Path, rows):
    path.write_text(json.dumps(rows, ensure_ascii=True, indent=2), encoding="utf-8")


def normalize_created_at(value: str) -> str:
    if not value:
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return value


def load_coverage_targets_from_env():
    raw = os.environ.get("COVERAGE_TARGETS", "").strip()
    warnings = []
    valid = []

    if not raw:
        print("ERROR: COVERAGE_TARGETS env var is not set or empty.", file=sys.stderr)
        return valid, warnings

    try:
        parsed = json.loads(raw)
    except Exception as e:
        print(f"ERROR: COVERAGE_TARGETS is not valid JSON: {e}", file=sys.stderr)
        return valid, warnings

    if not isinstance(parsed, list):
        print("ERROR: COVERAGE_TARGETS must be a JSON array.", file=sys.stderr)
        return valid, warnings

    required = TARGET_REQUIRED_FIELDS
    for i, item in enumerate(parsed):
        if not isinstance(item, dict):
            warnings.append(f"Target #{i + 1}: expected object, got {type(item).__name__}. Skipped.")
            continue
        missing = [k for k in required if not isinstance(item.get(k), str) or not item.get(k).strip()]
        if missing:
            warnings.append(f"Target #{i + 1}: missing/empty required fields: {', '.join(missing)}. Skipped.")
            continue
        fields = {k: item[k].strip() for k in required}
        for key in TARGET_OPTIONAL_FIELDS:
            value = item.get(key)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if not isinstance(value, str):
                warnings.append(f"Target #{i + 1}: field {key} must be a non-empty string. Ignored.")
                continue
            fields[key] = value.strip()
        valid.append(fields)
    return valid, warnings


def update_with_current_run(unit: str, target: dict, branch: str, commit: str, short: str, pipeline_id: str,
                            project_url: str, reports_dir: Path, manifests_dir: Path, created_at: str):
    src = target_html_dir(target)
    if not (src / "index.html").exists():
        return

    slug = slugify(branch)
    dst = reports_dir / unit / slug / pipeline_id
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, dirs_exist_ok=True)

    cov = parse_lines_percent(target_summary_file(target))
    manifest = manifests_dir / f"{unit}.json"
    rows = load_manifest(manifest)
    rows = [r for r in rows if not (r.get("branch") == branch and r.get("pipeline_id") == pipeline_id)]
    rows.append(
        {
            "branch": branch,
            "slug": slug,
            "commit": commit,
            "short": short,
            "pipeline_id": pipeline_id,
            "pipeline_url": f"{project_url}/-/pipelines/{pipeline_id}",
            "commit_url": f"{project_url}/-/commit/{commit}",
            "created_at": created_at,
            "coverage": cov,
            "report_dir": f"{unit}/{slug}/{pipeline_id}",
        }
    )
    save_manifest(manifest, rows)


def build_models(unit: str, reports_dir: Path, manifests_dir: Path, public_dir: Path):
    manifest = manifests_dir / f"{unit}.json"
    rows = load_manifest(manifest)
    valid = []

    for r in rows:
        report_dir = r.get("report_dir")
        if not report_dir:
            old = r.get("report_url", "")
            report_dir = old[:-11] if old.endswith("/index.html") else old
            r["report_dir"] = report_dir
        if not report_dir:
            continue

        src_dir = reports_dir / report_dir
        if not (src_dir / "index.html").exists():
            continue

        dst_dir = public_dir / report_dir
        dst_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_dir, dst_dir, dirs_exist_ok=True)
        valid.append(r)

    save_manifest(manifest, valid)

    by_branch = {}
    for r in valid:
        by_branch.setdefault(r["branch"], []).append(r)

    latest_rows = []
    history_by_branch = {}
    for branch, arr in by_branch.items():
        history = annotate_history(arr)
        history_by_branch[branch] = history
        latest_rows.append(history[0])

    latest_rows.sort(key=lambda x: (x.get("coverage") is None, -(x.get("coverage") or 0.0), x.get("branch", "")))
    return latest_rows, history_by_branch


def pipeline_order(record: dict) -> int:
    value = str(record.get("pipeline_id", ""))
    return int(value) if PIPELINE_ID_RE.match(value) else -1


def annotate_history(rows):
    # Newest run first; every row reports the coverage of the previous run and the diff.
    ordered = sorted(rows, key=pipeline_order, reverse=True)
    history = []
    for i, row in enumerate(ordered):
        current = dict(row)
        prev_cov = ordered[i + 1].get("coverage") if i + 1 < len(ordered) else None
        cov = current.get("coverage")
        current["prev"] = prev_cov
        current["diff"] = None if cov is None or prev_cov is None else cov - prev_cov
        history.append(current)
    return history


def fmt_cov(v):
    return "N/A" if v is None else f"{v:.2f}%"


def fmt_diff(v):
    if v is None:
        return "N/A"
    return f"{'+' if v >= 0 else ''}{v:.2f}%"


def render_unit_page(unit_name: str, nav_targets, rows, default_branch: str):
    master_latest = next((r for r in rows if r.get("branch") == default_branch), None)
    master_cov = master_latest.get("coverage") if master_latest else None
    master_pipeline_id = master_latest.get("pipeline_id") if master_latest else None
    lines = []
    for r in rows:
        branch_slug = slugify(r["branch"])
        vs_master = None if r.get("coverage") is None or master_cov is None else r["coverage"] - master_cov
        master_cell = f"{fmt_cov(master_cov)} (#{master_pipeline_id})" if master_pipeline_id else "N/A"
        lines.append(
            "<tr>"
            f"<td><a href='./branches/{branch_slug}/index.html'>{r['branch']}</a></td>"
            f"<td>{r.get('created_at', 'N/A')}</td>"
            f"<td><a href='{r['commit_url']}'>{r['short']}</a></td>"
            f"<td><a href='{r['pipeline_url']}'>#{r['pipeline_id']}</a></td>"
            f"<td><a href='../{r['report_dir']}/index.html'>Report</a></td>"
            f"<td>{fmt_cov(r['coverage'])}</td>"
            f"<td>{fmt_cov(r['prev'])}</td>"
            f"<td>{fmt_diff(r['diff'])}</td>"
            f"<td>{master_cell}</td>"
            f"<td>{fmt_diff(vs_master)}</td>"
            "</tr>"
        )

    nav_links = ['<a class="btn" href="../">Home</a>']
    for t in nav_targets:
        nav_links.append(f'<a class="btn" href="../{t["app"]}/">{t["name"]} Coverage</a>')

    return f"""<!doctype html>
<html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>{unit_name} Coverage</title>
<style>
body{{font-family:ui-sans-serif,-apple-system,Segoe UI,Roboto,Arial;margin:24px;background:#0b1220;color:#e6edf7}}
.card{{max-width:1200px;margin:0 auto;border:1px solid #25314a;border-radius:14px;padding:20px;background:#111a2b}}
.muted{{color:#9fb0c9}} a{{color:#3ddc97;text-decoration:none;font-weight:700}} a:hover{{text-decoration:underline}}
.nav{{display:flex;gap:10px;flex-wrap:wrap;margin:8px 0 14px}} .btn{{display:inline-block;border:1px solid #25314a;border-radius:10px;padding:8px 12px;background:rgba(17,26,43,.65)}}
table{{width:100%;border-collapse:collapse;margin-top:14px}} th,td{{border-bottom:1px solid #25314a;padding:10px 8px;text-align:left}} th{{color:#9fb0c9;font-weight:600}}
th.sortable{{cursor:pointer}}
</style></head><body><div class=\"card\"><h1>{unit_name} Coverage</h1>
<div class=\"nav\">{''.join(nav_links)}</div>
<p class=\"muted\">Branches with available coverage reports. Click branch to open the collected report.</p>
<table id="summary-table"><thead><tr><th class="sortable" data-sort-type="string">Branch</th><th class="sortable" data-sort-type="date">Run Date</th><th>Commit</th><th>Pipeline</th><th>Report</th><th>Coverage</th><th>Prev</th><th>Diff</th><th>{default_branch}</th><th>Vs {default_branch}</th></tr></thead><tbody>
{''.join(lines) if lines else f'<tr><td colspan="10">No {unit_name} reports found.</td></tr>'}
</tbody></table></div>
<script>
{table_sort_script("summary-table")}
</script>
</body></html>"""


def render_branch_history_page(unit_name: str, branch: str, rows):
    lines = []
    for r in rows:
        lines.append(
            "<tr>"
            f"<td>{r.get('created_at', 'N/A')}</td>"
            f"<td><a href='{r['commit_url']}'>{r['short']}</a></td>"
            f"<td><a href='{r['pipeline_url']}'>#{r['pipeline_id']}</a></td>"
            f"<td><a href='../../../{r['report_dir']}/index.html'>Report</a></td>"
            f"<td>{fmt_cov(r['coverage'])}</td>"
            f"<td>{fmt_cov(r['prev'])}</td>"
            f"<td>{fmt_diff(r['diff'])}</td>"
            "</tr>"
        )
    return f"""<!doctype html>
<html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>{unit_name} Branch History: {branch}</title>
<style>
body{{font-family:ui-sans-serif,-apple-system,Segoe UI,Roboto,Arial;margin:24px;background:#0b1220;color:#e6edf7}}
.card{{max-width:1200px;margin:0 auto;border:1px solid #25314a;border-radius:14px;padding:20px;background:#111a2b}}
a{{color:#3ddc97;text-decoration:none;font-weight:700}} a:hover{{text-decoration:underline}}
.nav{{display:flex;gap:10px;flex-wrap:wrap;margin:8px 0 14px}} .btn{{display:inline-block;border:1px solid #25314a;border-radius:10px;padding:8px 12px;background:rgba(17,26,43,.65)}}
table{{width:100%;border-collapse:collapse;margin-top:14px}} th,td{{border-bottom:1px solid #25314a;padding:10px 8px;text-align:left}} th{{color:#9fb0c9;font-weight:600}}
th.sortable{{cursor:pointer}}
</style></head><body><div class=\"card\"><h1>{unit_name} Branch History: {branch}</h1>
<div class=\"nav\"><a class=\"btn\" href=\"../../\">Back to Summary</a></div>
<table id="history-table"><thead><tr><th class="sortable" data-sort-type="date">Run Date</th><th>Commit</th><th>Pipeline</th><th>Report</th><th>Coverage</th><th>Prev</th><th>Diff</th></tr></thead><tbody>
{''.join(lines) if lines else '<tr><td colspan="7">No branch history found.</td></tr>'}
</tbody></table></div>
<script>
{table_sort_script("history-table")}
</script>
</body></html>"""


def render_home_page(targets):
    buttons = "".join(
        f"<a class=\"btn\" href=\"{t['app']}/\">{t['name']} Coverage</a>" for t in targets
    )
    names = "/".join(t["name"] for t in targets)
    return """<!doctype html>
<html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>Coverage Home</title>
<style>
body{font-family:ui-sans-serif,-apple-system,Segoe UI,Roboto,Arial;margin:24px;background:#0b1220;color:#e6edf7}
.card{max-width:980px;margin:0 auto;border:1px solid #25314a;border-radius:14px;padding:20px;background:#111a2b}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}
.btn{display:block;text-decoration:none;color:#061018;background:#3ddc97;font-weight:700;padding:12px 14px;border-radius:10px;text-align:center}
.desc{color:#9fb0c9;margin:6px 0 14px}
</style></head><body><div class=\"card\"><h1>Coverage Home</h1>
<p class=\"desc\">Single Pages deployment with links to """ + names + """ reports.</p>
<div class=\"grid\">""" + buttons + """</div>
</div></body></html>"""


def read_ci_context() -> dict:
    # COVERAGE_BRANCH overrides CI_COMMIT_REF_NAME: in merge request pipelines the latter is
    # refs/merge-requests/<iid>/head, not the source branch.
    commit = os.environ.get("CI_COMMIT_SHA", "")
    return {
        "project_url": os.environ.get("CI_PROJECT_URL", ""),
        "branch": os.environ.get("COVERAGE_BRANCH") or os.environ.get("CI_COMMIT_REF_NAME", "unknown"),
        "commit": commit,
        "short": os.environ.get("CI_COMMIT_SHORT_SHA", commit[:8] if commit else ""),
        "pipeline_id": os.environ.get("CI_PIPELINE_ID", "0"),
        "created_at": normalize_created_at(os.environ.get("CI_PIPELINE_CREATED_AT", "")),
        "default_branch": os.environ.get("CI_DEFAULT_BRANCH", "master"),
    }


def print_target_warnings(target_warnings):
    if target_warnings:
        print(f"{GOLDEN_WARNING}WARNING: some COVERAGE_TARGETS were skipped:{RESET_COLOR}")
        for msg in target_warnings:
            print(f"{GOLDEN_WARNING}- {msg}{RESET_COLOR}")


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def read_s3_context() -> dict:
    context = {
        "project": os.environ.get("COVERAGE_PROJECT") or os.environ.get("CI_PROJECT_NAME", ""),
        "service": os.environ.get("COVERAGE_SERVICE", ""),
        "prefix": os.environ.get("COVERAGE_S3_PREFIX", DEFAULT_S3_PREFIX).strip("/"),
        "state_dir": Path(os.environ.get("COVERAGE_STATE_DIR", ".coverage-state")),
        "public_dir": Path(os.environ.get("COVERAGE_PUBLIC_DIR", "public")),
    }
    for name, hint in (
        ("project", "COVERAGE_PROJECT or CI_PROJECT_NAME"),
        ("service", "COVERAGE_SERVICE"),
        ("prefix", "COVERAGE_S3_PREFIX"),
    ):
        if not PATH_SEGMENT_RE.match(context[name]):
            fail(f"{hint} must be a storage path made of [A-Za-z0-9._-] parts, got '{context[name]}'")
    return context


def load_previous_runs(state_dir: Path) -> list:
    # Run metadata downloaded from storage before the job: manifests/runs/<run-key>.json.
    runs_dir = state_dir / "manifests" / "runs"
    records = []
    if not runs_dir.is_dir():
        return records
    for path in sorted(runs_dir.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"WARNING: skip run metadata {path}: {exc}", file=sys.stderr)
            continue
        if not isinstance(record, dict) or not record.get("run_key") or not record.get("branch"):
            print(f"WARNING: skip run metadata {path}: 'branch' and 'run_key' are required", file=sys.stderr)
            continue
        records.append(record)
    return records


def record_branch_key(record: dict) -> str:
    return record.get("branch_key") or branch_key(record["branch"])


def strip_diff(record: dict) -> dict:
    # Derived manifests get neither the diff helpers nor URLs that metadata of earlier runs
    # may still carry: the storage keeps relative paths only.
    return {
        k: v for k, v in record.items() if k not in ("prev", "diff") and not k.endswith("_url")
    }


def run_record(context: dict, ci: dict, target: dict, coverage) -> dict:
    key = branch_key(ci["branch"])
    run_key = f"{ci['pipeline_id']}-{ci['short']}"
    run_root = f"{context['prefix']}/{context['project']}/{context['service']}/branches/{key}/runs/{run_key}"
    # No URLs: the metadata is published to the storage, pipeline and commit stay identifiable
    # by their ids.
    return {
        "project": context["project"],
        "service": context["service"],
        "name": target["name"],
        "job_name": target["job_name"],
        "branch": ci["branch"],
        "branch_slug": slugify(ci["branch"]),
        "branch_key": key,
        "run_key": run_key,
        "pipeline_id": ci["pipeline_id"],
        "commit_sha": ci["commit"],
        "commit_short_sha": ci["short"],
        "created_at": ci["created_at"],
        "coverage": coverage,
        "report_path": f"{run_root}/html/index.html",
        "summary_path": f"{run_root}/coverage-summary.json",
        "run_page_path": f"{run_root}/index.html",
    }


def link_cell(href: str, text) -> str:
    return f"<td><a href='{href}'>{html.escape(str(text))}</a></td>"


def text_cell(text) -> str:
    return f"<td>{html.escape(str(text))}</td>"


def render_table_page(title: str, nav_links, intro: str, table_id: str, header: str, rows_html: str) -> str:
    nav = "".join(f'<a class="btn" href="{href}">{html.escape(label)}</a>' for label, href in nav_links)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
{REPORT_PAGE_CSS}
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


def render_service_page(name: str, rows, default_branch: str) -> str:
    default_latest = next((r for r in rows if r.get("branch") == default_branch), None)
    default_cov = default_latest.get("coverage") if default_latest else None
    default_pipeline_id = default_latest.get("pipeline_id") if default_latest else None
    lines = []
    for r in rows:
        key = r["branch_key"]
        cov = r.get("coverage")
        vs_default = None if cov is None or default_cov is None else cov - default_cov
        default_cell = f"{fmt_cov(default_cov)} (#{default_pipeline_id})" if default_pipeline_id else "N/A"
        lines.append(
            "<tr>"
            + link_cell(f"branches/{key}/index.html", r["branch"])
            + text_cell(r.get("created_at", "N/A"))
            + text_cell(r["commit_short_sha"])
            + text_cell(f"#{r['pipeline_id']}")
            + link_cell(f"branches/{key}/latest/index.html", "latest")
            + link_cell(f"branches/{key}/runs/{r['run_key']}/index.html", "run page")
            + text_cell(fmt_cov(cov))
            + text_cell(fmt_cov(r.get("prev")))
            + text_cell(fmt_diff(r.get("diff")))
            + text_cell(default_cell)
            + text_cell(fmt_diff(vs_default))
            + "</tr>"
        )
    header = (
        '<th class="sortable" data-sort-type="string">Branch</th>'
        '<th class="sortable" data-sort-type="date">Run Date</th>'
        "<th>Commit</th><th>Pipeline</th><th>Latest</th><th>Report</th>"
        "<th>Coverage</th><th>Prev</th><th>Diff</th>"
        f"<th>{html.escape(default_branch)}</th><th>Vs {html.escape(default_branch)}</th>"
    )
    body = "".join(lines) if lines else '<tr><td colspan="11">No reports found.</td></tr>'
    return render_table_page(
        f"{name} Coverage",
        [],
        "Latest coverage report per branch. Paths use branch keys, raw branch names are kept in manifests.",
        "summary-table",
        header,
        body,
    )


def render_branch_page(name: str, branch: str, rows) -> str:
    lines = []
    for r in rows:
        lines.append(
            "<tr>"
            + text_cell(r.get("created_at", "N/A"))
            + text_cell(r["commit_short_sha"])
            + text_cell(f"#{r['pipeline_id']}")
            + link_cell(f"runs/{r['run_key']}/index.html", "run page")
            + text_cell(fmt_cov(r.get("coverage")))
            + text_cell(fmt_cov(r.get("prev")))
            + text_cell(fmt_diff(r.get("diff")))
            + "</tr>"
        )
    header = (
        '<th class="sortable" data-sort-type="date">Run Date</th>'
        "<th>Commit</th><th>Pipeline</th><th>Report</th><th>Coverage</th><th>Prev</th><th>Diff</th>"
    )
    body = "".join(lines) if lines else '<tr><td colspan="7">No runs found.</td></tr>'
    return render_table_page(
        f"{name} Branch History: {branch}",
        [("Back to Summary", "../../index.html")],
        f"All published runs of branch <code>{html.escape(branch)}</code>.",
        "history-table",
        header,
        body,
    )


def render_run_page(name: str, record: dict) -> str:
    title = f"{name} Run {record['run_key']}"
    fields = (
        ("Branch", html.escape(f"{record['branch']} ({record['branch_key']})")),
        ("Pipeline", html.escape(f"#{record['pipeline_id']}")),
        ("Commit", html.escape(record["commit_short_sha"])),
        ("Created", html.escape(record["created_at"])),
        ("Lines coverage", fmt_cov(record["coverage"])),
    )
    rows = "".join(f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in fields)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
{REPORT_PAGE_CSS}
</style></head><body><div class="card"><h1>{html.escape(title)}</h1>
<div class="nav"><a class="btn" href="html/index.html">Open coverage report</a><a class="btn" href="../../index.html">Branch history</a><a class="btn" href="../../../index.html">{html.escape(name)} coverage</a></div>
<table><tbody>
{rows}
</tbody></table></div>
</body></html>"""


def render_latest_page(name: str, record: dict) -> str:
    # Storage keeps one copy of the report per run, so the stable latest link is a redirect page.
    report_href = f"../runs/{record['run_key']}/html/index.html"
    title = f"{name} latest coverage: {record['branch']}"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="0; url={report_href}">
<title>{html.escape(title)}</title></head><body>
<p>Latest coverage report of branch <code>{html.escape(record['branch'])}</code>: run {html.escape(record['run_key'])}, pipeline #{html.escape(record['pipeline_id'])}, lines {fmt_cov(record["coverage"])}.</p>
<p><a href="{report_href}">Open coverage report</a> or <a href="../runs/{record['run_key']}/index.html">the run summary</a>.</p>
</body></html>"""


def run_s3_layout(coverage_targets):
    if len(coverage_targets) != 1:
        fail(f"the s3 layout publishes exactly one coverage target per job, got {len(coverage_targets)}")
    target = coverage_targets[0]
    context = read_s3_context()
    ci = read_ci_context()
    if not PIPELINE_ID_RE.match(ci["pipeline_id"]):
        fail("CI_PIPELINE_ID must be a numeric pipeline id for the s3 layout")
    if not SHORT_SHA_RE.match(ci["short"]):
        fail("CI_COMMIT_SHORT_SHA or CI_COMMIT_SHA is required for the s3 layout")

    html_dir = target_html_dir(target)
    summary_file = target_summary_file(target)
    if not (html_dir / "index.html").exists():
        fail(f"HTML coverage report not found: {html_dir / 'index.html'}")
    if not summary_file.exists():
        fail(f"coverage summary not found: {summary_file}")
    coverage = parse_lines_percent(summary_file)
    if coverage is None:
        fail(f"cannot read the total line coverage from {summary_file}, expected a 'lines NN%' line")

    record = run_record(context, ci, target, coverage)
    key = record["branch_key"]
    run_key = record["run_key"]
    root = f"{context['prefix']}/{context['project']}/{context['service']}"
    public = context["public_dir"]

    # Immutable run data: the HTML report, the run summary and the run metadata.
    run_dir = public / "branches" / key / "runs" / run_key
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    shutil.copytree(html_dir, run_dir / "html")
    write_json(run_dir / "coverage-summary.json", record)
    (run_dir / "index.html").write_text(render_run_page(target["name"], record), encoding="utf-8")
    write_json(public / "manifests" / "runs" / f"{run_key}.json", record)

    state = context["state_dir"]
    previous = [
        r for r in load_previous_runs(state)
        if r["run_key"] != run_key
        and r.get("project") == context["project"]
        and r.get("service") == context["service"]
    ]

    # The branch page lists every known run of the branch, whatever pipeline published them.
    branch_runs = [r for r in previous if r["branch"] == ci["branch"]] + [record]
    branch_history = annotate_history(branch_runs)
    newer = [r for r in branch_history if pipeline_order(r) > pipeline_order(record)]
    (public / "branches" / key / "index.html").write_text(
        render_branch_page(target["name"], ci["branch"], branch_history), encoding="utf-8"
    )
    write_json(
        public / "manifests" / "branches" / f"{key}.json",
        {
            "project": context["project"],
            "service": context["service"],
            "default_branch": ci["default_branch"],
            "branch": ci["branch"],
            "branch_slug": record["branch_slug"],
            "branch_key": key,
            "runs": [strip_diff(r) for r in branch_history],
        },
    )

    # Everything below is derived from all known runs and rewritten on every publish.
    by_branch = {}
    for r in previous:
        by_branch.setdefault(record_branch_key(r), []).append(r)
    by_branch.setdefault(key, []).append(record)
    latest_rows = []
    branches = []
    for runs in by_branch.values():
        latest = annotate_history(runs)[0]
        latest_rows.append(latest)
        branches.append(dict(strip_diff(latest), latest_run_key=latest["run_key"]))
    latest_rows.sort(key=lambda x: (x.get("coverage") is None, -(x.get("coverage") or 0.0), x.get("branch", "")))
    branches.sort(key=lambda x: x.get("branch", ""))
    (public / "index.html").write_text(
        render_service_page(target["name"], latest_rows, ci["default_branch"]), encoding="utf-8"
    )
    write_json(
        public / "manifests" / "index.json",
        {
            "project": context["project"],
            "service": context["service"],
            "default_branch": ci["default_branch"],
            "generated_by_run": run_key,
            "branches": branches,
        },
    )

    # Last writer wins for latest/, unless a newer run of the same branch is already published.
    update_latest = not newer
    latest_dir = public / "branches" / key / "latest"
    shutil.rmtree(latest_dir, ignore_errors=True)
    if update_latest:
        latest_dir.mkdir(parents=True)
        (latest_dir / "index.html").write_text(render_latest_page(target["name"], record), encoding="utf-8")

    # Upload plan for scripts/publish_s3.sh, one "<local path> <storage key>" per line.
    # The run data goes first so that latest/ and the manifests never reference a missing report.
    plan = [
        (f"branches/{key}/runs/{run_key}/", f"{root}/branches/{key}/runs/{run_key}/"),
        (f"manifests/runs/{run_key}.json", f"{root}/manifests/runs/{run_key}.json"),
        (f"branches/{key}/index.html", f"{root}/branches/{key}/index.html"),
        (f"manifests/branches/{key}.json", f"{root}/manifests/branches/{key}.json"),
        ("index.html", f"{root}/index.html"),
        ("manifests/index.json", f"{root}/manifests/index.json"),
    ]
    if update_latest:
        plan.append((f"branches/{key}/latest/", f"{root}/branches/{key}/latest/"))

    # The job log names the pages by their storage keys, relative to the bucket: no address
    # of the storage or of the report server is printed.
    print(f"Coverage publish: branch '{ci['branch']}' is stored under branch key {key}, run key {run_key}")
    if newer:
        print(f"Coverage publish: latest/ not updated, newer run already published: {newer[0]['run_key']}")
    for local, remote in plan:
        print(f"Coverage publish: {public}/{local} -> {remote}")
    print(f"Coverage report page:  {record['run_page_path']}")
    print(f"Coverage HTML report:  {record['report_path']}")
    print(f"Coverage branch page:  {root}/branches/{key}/index.html")
    if update_latest:
        print(f"Coverage latest page:  {root}/branches/{key}/latest/index.html")
    print(f"Coverage service page: {root}/index.html")
    state.mkdir(parents=True, exist_ok=True)
    paths_file = state / "publish.paths"
    paths_file.write_text("".join(f"{public}/{local} {remote}\n" for local, remote in plan), encoding="utf-8")
    print(f"Coverage publish: upload plan is written to {paths_file}")


def run_pages_layout(coverage_targets):
    ci = read_ci_context()
    project_url = ci["project_url"]
    branch = ci["branch"]
    default_branch = ci["default_branch"]

    cache_dir = Path(".pages-cache")
    reports_dir = cache_dir / "reports"
    manifests_dir = cache_dir / "manifests"
    public_dir = Path("public")

    for p in [reports_dir, manifests_dir, *[public_dir / t["app"] for t in coverage_targets]]:
        p.mkdir(parents=True, exist_ok=True)

    for target in coverage_targets:
        update_with_current_run(
            target["app"],
            target,
            branch,
            ci["commit"],
            ci["short"],
            ci["pipeline_id"],
            project_url,
            reports_dir,
            manifests_dir,
            ci["created_at"],
        )

    latest_rows_by_app = {}
    history_by_app = {}
    for target in coverage_targets:
        latest_rows, history_by_branch = build_models(target["app"], reports_dir, manifests_dir, public_dir)
        latest_rows_by_app[target["app"]] = latest_rows
        history_by_app[target["app"]] = history_by_branch

    (public_dir / "index.html").write_text(render_home_page(coverage_targets), encoding="utf-8")
    for target in coverage_targets:
        nav_targets = [t for t in coverage_targets if t["app"] != target["app"]]
        app_dir = public_dir / target["app"]
        (app_dir / "index.html").write_text(
            render_unit_page(target["name"], nav_targets, latest_rows_by_app[target["app"]], default_branch),
            encoding="utf-8",
        )
        for branch_name, branch_rows in history_by_app[target["app"]].items():
            branch_dir = app_dir / "branches" / slugify(branch_name)
            branch_dir.mkdir(parents=True, exist_ok=True)
            (branch_dir / "index.html").write_text(
                render_branch_history_page(target["name"], branch_name, branch_rows),
                encoding="utf-8",
            )


def main():
    coverage_targets, target_warnings = load_coverage_targets_from_env()
    if not coverage_targets:
        print("ERROR: no valid coverage targets found. Job failed.", file=sys.stderr)
        raise SystemExit(1)

    layout = os.environ.get("COVERAGE_LAYOUT", PAGES_LAYOUT)
    if layout == S3_LAYOUT:
        run_s3_layout(coverage_targets)
    elif layout == PAGES_LAYOUT:
        run_pages_layout(coverage_targets)
    else:
        fail(f"unknown COVERAGE_LAYOUT '{layout}', expected '{PAGES_LAYOUT}' or '{S3_LAYOUT}'")
    print_target_warnings(target_warnings)


if __name__ == "__main__":
    main()
