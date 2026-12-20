"""Build the Pages site from CI reports and the persistent Pages cache."""

import json
import os
import shutil
import sys
from pathlib import Path

import diff_reports
import history
import render
from inputs import fail, slugify, target_html_dir, target_summary_file
from line_coverage import parse_lines_percent


def load_manifest(path: Path):
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_manifest(path: Path, rows):
    path.write_text(json.dumps(rows, ensure_ascii=True, indent=2), encoding="utf-8")


def update_with_current_run(target: dict, ci: dict, reports_dir: Path, manifests_dir: Path):
    unit = target["app"]
    branch = ci["branch"]
    pipeline_id = ci["pipeline_id"]
    src = target_html_dir(target)
    summary = target_summary_file(target)
    cov = parse_lines_percent(summary) if summary else None
    if cov is None and summary and (summary.is_file() or target.get("summary_file") or target.get("report_file")):
        print(f"WARNING: cannot read the total line coverage from {summary}", file=sys.stderr)
    has_html = src and (src / "index.html").is_file()
    if not has_html and cov is None:
        if os.environ.get("COVERAGE_REQUIRE_REPORT") == "true":
            fail(f"HTML coverage report not found: {src / 'index.html'}" if src else "no readable coverage report")
        return

    slug = slugify(branch)
    dst = reports_dir / unit / slug / pipeline_id
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True, exist_ok=True)
    current_file = diff_reports.input_file(target)
    diff_reports.publish_html(target, src, current_file, dst)

    manifest = manifests_dir / f"{unit}.json"
    rows = load_manifest(manifest)
    rows = [r for r in rows if not (r.get("branch") == branch and r.get("pipeline_id") == pipeline_id)]
    rows.append(
        {
            "branch": branch,
            "slug": slug,
            "commit": ci["commit"],
            "short": ci["short"],
            "pipeline_id": pipeline_id,
            "pipeline_url": ci["pipeline_url"],
            "commit_url": ci["commit_url"],
            "created_at": ci["created_at"],
            "coverage": cov,
            "report_dir": f"{unit}/{slug}/{pipeline_id}",
        }
    )
    # Input files belong to the CI cache, never to the public Pages tree.
    inputs = reports_dir.parent / "inputs" / unit
    if current_file and history.PIPELINE_ID_RE.fullmatch(pipeline_id):
        inputs.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(current_file, inputs / pipeline_id)
        rows[-1]["has_diff_input"] = True

    def restore(base, path):
        cached = inputs / str(base["pipeline_id"])
        if not cached.is_file() or cached.is_symlink():
            return False
        shutil.copyfile(cached, path)
        return True

    diff_reports.publish(target, rows[-1], rows, ci, dst, current_file, restore)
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
        r.pop("has_report", None)
        if not (src_dir / "index.html").is_file():
            if r.get("coverage") is None:
                continue
            r["has_report"] = False
        for key, pattern in (("diff_pipelines", "diff/{}/index.html"), ("diff_bases", "diff-cover-{}.html")):
            if key in r:
                r[key] = [base for base in r[key] if (src_dir / pattern.format(base)).is_file()]

        if src_dir.is_dir():
            shutil.copytree(src_dir, public_dir / report_dir, dirs_exist_ok=True)
            render.theme_reports(public_dir / report_dir)
        valid.append(r)

    save_manifest(manifest, valid)

    histories = dict(history.branch_histories(valid))
    # Older Pages manifests can lack a slug. Use the same path for the link and the page.
    for branch, runs in histories.items():
        runs[0]["slug"] = slugify(branch)
    return history.latest_runs(histories.items()), histories


def run(coverage_targets, ci):
    default_branch = ci["default_branch"]

    cache_dir = Path(".pages-cache")
    reports_dir = cache_dir / "reports"
    manifests_dir = cache_dir / "manifests"
    public_dir = Path(os.environ.get("COVERAGE_PUBLIC_DIR", "public"))

    for p in [reports_dir, manifests_dir, *[public_dir / t["app"] for t in coverage_targets]]:
        p.mkdir(parents=True, exist_ok=True)

    for target in coverage_targets:
        update_with_current_run(target, ci, reports_dir, manifests_dir)

    latest_rows_by_app = {}
    history_by_app = {}
    for target in coverage_targets:
        latest_rows, history_by_branch = build_models(target["app"], reports_dir, manifests_dir, public_dir)
        latest_rows_by_app[target["app"]] = latest_rows
        history_by_app[target["app"]] = history_by_branch

    (public_dir / "index.html").write_text(render.pages_home(coverage_targets), encoding="utf-8")
    for target in coverage_targets:
        nav_targets = [t for t in coverage_targets if t["app"] != target["app"]]
        app_dir = public_dir / target["app"]
        (app_dir / "index.html").write_text(
            render.pages_summary(target["name"], nav_targets, latest_rows_by_app[target["app"]], default_branch),
            encoding="utf-8",
        )
        for branch_name, branch_rows in history_by_app[target["app"]].items():
            branch_dir = app_dir / "branches" / branch_rows[0]["slug"]
            branch_dir.mkdir(parents=True, exist_ok=True)
            (branch_dir / "index.html").write_text(
                render.pages_branch(target["name"], branch_name, branch_rows),
                encoding="utf-8",
            )
