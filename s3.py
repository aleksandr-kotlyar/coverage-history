"""Build the S3 report tree and the ordered upload plan for publish_s3.sh."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import diff_reports
import history
import render
from inputs import fail, slugify, target_html_dir, target_summary_file
from line_coverage import parse_lines_percent

DEFAULT_S3_PREFIX = "coverage"
PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
SHORT_SHA_RE = re.compile(r"^[0-9A-Za-z]+$")


def branch_key(raw_branch: str) -> str:
    # Raw branch names are not safe as storage paths (slashes, long names), so the path uses
    # a slug plus a short hash of the raw name that keeps distinct names distinct.
    digest = hashlib.sha1(raw_branch.encode("utf-8")).hexdigest()[:8]
    return f"{slugify(raw_branch)}-{digest}"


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


def pipeline_base_url(pipeline_id: str) -> str:
    # Rebuild links for this project's history from the publishing job only.
    # Never copy URLs from old manifests or publish credentials and query strings.
    url = os.environ.get("CI_PIPELINE_URL", "")
    match = re.fullmatch(
        r"(https?://[\w.-]+(?::[0-9]+)?/[\w./%-]+/(?:-/pipelines|actions/runs)/)"
        + re.escape(pipeline_id) + "/?", url,
    )
    return match.group(1) if match else ""


def strip_diff(record: dict) -> dict:
    # Derived manifests get neither the diff helpers nor URLs that metadata of earlier runs
    # may still carry: the storage keeps relative paths only.
    return {
        k: v for k, v in record.items() if k not in ("prev", "diff", "prev_commit", "prev_pipeline") and not k.endswith("_url")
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
        "job_name": target.get("job_name", ""),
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


def run(coverage_targets, ci):
    if len(coverage_targets) != 1:
        fail(f"the s3 layout publishes exactly one coverage target per job, got {len(coverage_targets)}")
    target = coverage_targets[0]
    context = read_s3_context()
    if not history.PIPELINE_ID_RE.match(ci["pipeline_id"]):
        fail("CI_PIPELINE_ID must be a numeric pipeline id for the s3 layout")
    if not SHORT_SHA_RE.match(ci["short"]):
        fail("CI_COMMIT_SHORT_SHA or CI_COMMIT_SHA is required for the s3 layout")

    html_dir = target_html_dir(target)
    summary_file = target_summary_file(target)
    if not summary_file:
        fail("S3 requires a report_file with line coverage")
    if not summary_file.exists():
        fail(f"coverage summary not found: {summary_file}")
    coverage = parse_lines_percent(summary_file)
    if coverage is None:
        fail(f"cannot read the total line coverage from {summary_file}, check the report format and line counters")

    record = run_record(context, ci, target, coverage)
    key = record["branch_key"]
    run_key = record["run_key"]
    root = f"{context['prefix']}/{context['project']}/{context['service']}"
    public = context["public_dir"]

    # Immutable run data: the HTML report, the run summary and the run metadata.
    run_dir = public / "branches" / key / "runs" / run_key
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    current_file = diff_reports.input_file(target)
    if not diff_reports.publish_html(target, html_dir, current_file, run_dir / "html"):
        record["report_path"] = None
        record["has_report"] = False

    state = context["state_dir"]
    runs = [
        r for r in load_previous_runs(state)
        if r["run_key"] != run_key
        and r.get("project") == context["project"]
        and r.get("service") == context["service"]
    ]
    if current_file:
        state.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(current_file, state / "input")
        record["has_diff_input"] = True

    def restore(base, path):
        # Never use a URL or object path supplied by a previous manifest.
        base_key = base["run_key"]
        if not re.fullmatch(r"[0-9]+-[a-zA-Z0-9]+", base_key):
            return False
        endpoint = os.environ.get("COVERAGE_S3_ENDPOINT")
        bucket = os.environ.get("COVERAGE_BUCKET")
        if not endpoint or not bucket:
            return False
        source = f"s3://{bucket}/{root}/inputs/{base_key}"
        result = subprocess.run(
            ["s5cmd", "--endpoint-url", endpoint, "cp", "--sp", source, str(path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return result.returncode == 0 and path.is_file()

    diff_reports.publish(target, record, runs, ci, run_dir, current_file, restore)
    render.theme_reports(run_dir)
    write_json(run_dir / "coverage-summary.json", record)
    (run_dir / "index.html").write_text(render.s3_run(target["name"], record), encoding="utf-8")
    write_json(public / "manifests" / "runs" / f"{run_key}.json", record)
    runs.append(record)
    pipeline_base = pipeline_base_url(ci["pipeline_id"])

    # The branch page follows the raw name, even if an older run used another storage key.
    branch_history = history.annotate_history(r for r in runs if r["branch"] == ci["branch"])
    newest = branch_history[0]
    (public / "branches" / key / "index.html").write_text(
        render.s3_branch(target["name"], ci["branch"], branch_history, pipeline_base), encoding="utf-8"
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
    histories = history.branch_histories(runs, key=record_branch_key)
    latest_rows = history.latest_runs(histories)
    branches = [dict(strip_diff(row), latest_run_key=row["run_key"]) for row in latest_rows]
    branches.sort(key=lambda x: x.get("branch", ""))
    (public / "index.html").write_text(
        render.s3_summary(target["name"], latest_rows, ci["default_branch"], pipeline_base), encoding="utf-8"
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
    update_latest = history.pipeline_order(record) >= history.pipeline_order(newest)
    latest_dir = public / "branches" / key / "latest"
    shutil.rmtree(latest_dir, ignore_errors=True)
    if update_latest:
        latest_dir.mkdir(parents=True)
        (latest_dir / "index.html").write_text(render.s3_latest(target["name"], record), encoding="utf-8")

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
    if not update_latest:
        print(f"Coverage publish: latest/ not updated, newer run already published: {newest['run_key']}")
    for local, remote in plan:
        print(f"Coverage publish: {public}/{local} -> {remote}")
    print(f"Coverage report page:  {record['run_page_path']}")
    if record["report_path"]:
        print(f"Coverage HTML report:  {record['report_path']}")
    print(f"Coverage branch page:  {root}/branches/{key}/index.html")
    if update_latest:
        print(f"Coverage latest page:  {root}/branches/{key}/latest/index.html")
    print(f"Coverage service page: {root}/index.html")
    state.mkdir(parents=True, exist_ok=True)
    paths_file = state / "publish.paths"
    uploads = [f"{public}/{local} {remote}\n" for local, remote in plan]
    if current_file:
        uploads.insert(0, f"{state}/input {root}/inputs/{run_key}\n")
    paths_file.write_text("".join(uploads), encoding="utf-8")
    print(f"Coverage publish: upload plan is written to {paths_file}")
