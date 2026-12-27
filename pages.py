"""Rebuild the complete Pages site from the dashboards and reports in the CI cache."""

import json
import os
import shutil
import sys
from pathlib import Path

import diff_reports
import history
import render
from inputs import fail, target_html_dir, target_summary_file
from line_coverage import parse_lines_percent


def legacy_rows(manifest):
    """Import the old Pages cache once. Derive report paths from the run, never from a URL."""
    try:
        rows = json.loads(manifest.read_bytes())
        if not isinstance(rows, list):
            raise ValueError
        records = []
        for row in rows:
            ci = dict(row, commit=row.get("commit", ""), created_at=row.get("created_at", ""))
            record = history.run_record(ci, row["coverage"])
            record.update(pages_legacy=True, commit_url=row["commit_url"], pipeline_url=row["pipeline_url"])
            for field in ("diff_bases", "diff_pipelines", "has_diff_input"):
                if field in row:
                    record[field] = row[field]
            records.append(history.index_record(record, pages=True))
        return records
    except (ValueError, KeyError, TypeError, AttributeError):
        fail(f"invalid Pages history in {manifest}, refusing to overwrite the cache")


def read_history(unit, indexes, manifest):
    summary = indexes / "index.html"
    if not summary.exists() and manifest.is_file():
        return legacy_rows(manifest)
    if not indexes.exists():
        return []

    # The whole site is rebuilt on every deploy, so read every cached branch.
    # A missing summary can be regenerated, a missing known branch cannot.
    identity = {"app": unit}
    rows = []
    for path in sorted(indexes.glob("branches/*/index.html")):
        relative = path.relative_to(indexes).as_posix()
        rows.extend(history.read_index(path.read_bytes(), relative, identity))
    if summary.is_file():
        latest = history.read_index(summary.read_bytes(), "index.html", identity)
        known = {(r["branch"], r["run_key"]) for r in rows}
        if any((r["branch"], r["run_key"]) not in known for r in latest):
            fail(f"missing branch history for {unit}, refusing to overwrite the cache")
    elif not rows:
        fail(f"missing Pages history for {unit}, refusing to overwrite the cache")
    return rows


def update_with_current_run(target, ci, rows, reports, inputs):
    src = target_html_dir(target)
    summary = target_summary_file(target)
    cov = parse_lines_percent(summary) if summary else None
    if cov is None and summary and (summary.is_file() or target.get("summary_file") or target.get("report_file")):
        print(f"WARNING: cannot read the total line coverage from {summary}", file=sys.stderr)
    if cov is None and not (src and (src / "index.html").is_file()):
        if os.environ.get("COVERAGE_REQUIRE_REPORT") == "true":
            fail(f"HTML coverage report not found: {src / 'index.html'}" if src else "no readable coverage report")
        return rows

    record = history.run_record(ci, cov)
    record.update(commit_url=ci["commit_url"], pipeline_url=ci["pipeline_url"])
    record = history.index_record(record, pages=True)
    previous = [r for r in rows if r["branch"] != record["branch"] or r["run_key"] != record["run_key"]]

    def restore(base, path):
        cached = inputs / (str(base["pipeline_id"]) if base.get("pages_legacy") else base["run_key"])
        if not cached.is_file() or cached.is_symlink():
            return False
        shutil.copyfile(cached, path)
        return True

    diff_reports.publish_run(target, record, previous, ci, reports / history.run_path(record),
                             inputs / record["run_key"], restore)
    return [*previous, record]


def publish_reports(rows, reports, public):
    for row in rows:
        relative = history.run_path(row)
        src = reports / relative
        row["has_report"] = (reports / history.report_path(row, relative) / "index.html").is_file()
        for key, pattern in (("diff_pipelines", "diff/{}/index.html"), ("diff_bases", "diff-cover-{}.html")):
            if key in row:
                row[key] = [base for base in row[key] if (src / pattern.format(base)).is_file()]
        if src.is_dir():
            shutil.copytree(src, public / relative, dirs_exist_ok=True)
            render.theme_reports(public / relative)
        yield row


def run(coverage_targets, ci):
    cache = Path(".pages-cache")
    public = Path(os.environ.get("COVERAGE_PUBLIC_DIR", "public"))
    public.mkdir(parents=True, exist_ok=True)
    (public / "index.html").write_text(render.pages_home(coverage_targets), encoding="utf-8")

    for target in coverage_targets:
        unit = target["app"]
        app = public / unit
        app.mkdir(exist_ok=True)
        indexes = cache / "indexes" / unit
        manifest = cache / "manifests" / f"{unit}.json"
        reports = cache / "reports" / unit
        rows = read_history(unit, indexes, manifest)
        rows = update_with_current_run(target, ci, rows, reports, cache / "inputs" / unit)
        histories = dict(history.branch_histories(publish_reports(rows, reports, app)))
        latest = history.latest_runs(histories.items())
        common = {"app": unit, "default_branch": ci["default_branch"]}
        nav = [("Home", "../")]
        nav.extend((f"{t['name']} Coverage", f"../{t['app']}/") for t in coverage_targets if t["app"] != unit)
        paths = render.write_indexes(app, target["name"], common, histories, latest, nav=nav)
        for row in latest:
            directory = app / "branches" / row["branch_key"] / "latest"
            directory.mkdir(exist_ok=True)
            (directory / "index.html").write_text(render.latest(target["name"], row), encoding="utf-8")

        # Cache the published dashboards themselves. Raw comparison inputs stay private.
        for path in paths:
            (indexes / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(app / path, indexes / path)
        manifest.unlink(missing_ok=True)
