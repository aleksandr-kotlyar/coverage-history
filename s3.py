"""Build the S3 report tree and the ordered upload plan for publish_s3.sh."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import diff_reports
import history
import render
from inputs import fail, target_summary_file
from line_coverage import parse_lines_percent

DEFAULT_S3_PREFIX = "coverage"
PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")


def read_s3_context(project: str) -> dict:
    context = {
        "project": project,
        "service": os.environ.get("COVERAGE_SERVICE", ""),
        "prefix": os.environ.get("COVERAGE_S3_PREFIX", DEFAULT_S3_PREFIX).strip("/"),
        "state_dir": Path(os.environ.get("COVERAGE_STATE_DIR", ".coverage-state")),
        "public_dir": Path(os.environ.get("COVERAGE_PUBLIC_DIR", "public")),
    }
    for name, hint in (
        ("project", "COVERAGE_PROJECT, GITHUB_REPOSITORY, CI_PROJECT_PATH or CI_PROJECT_NAME"),
        ("service", "COVERAGE_SERVICE"),
        ("prefix", "COVERAGE_S3_PREFIX"),
    ):
        if not PATH_SEGMENT_RE.match(context[name]):
            fail(f"{hint} must be a storage path made of [A-Za-z0-9._-] parts, got '{context[name]}'")
    return context


def read_index(context, root, relative):
    """Return rows, None for a missing object, or [] for a pre-migration page."""
    endpoint = os.environ.get("COVERAGE_S3_ENDPOINT")
    if endpoint:
        source = f"s3://{os.environ['COVERAGE_BUCKET']}/{root}/{relative}"
        result = subprocess.run(["s5cmd", "--endpoint-url", endpoint, "cat", source], capture_output=True)
        if result.returncode:
            if f"given object {source} not found".encode() in result.stderr:
                return None
            fail(f"cannot download {relative}, s5cmd exit code {result.returncode}")
        page = result.stdout
    else:
        path = context["state_dir"] / relative
        if not path.is_file():
            return None
        page = path.read_bytes()

    table = b"summary-table" if relative == "index.html" else b"history-table"
    if (b'id="coverage-data"' not in page and b'<table id="' + table + b'">' in page
            and page.rstrip().endswith(b"</body></html>")):
        return []  # Dashboard from before embedded history.
    return history.read_index(page, relative, {"project": context["project"], "service": context["service"]})


def recover_branches(context, root, legacy):
    """Bootstrap a service, recover a missing dashboard or resume an interrupted migration."""
    endpoint = os.environ.get("COVERAGE_S3_ENDPOINT")
    if endpoint:
        prefix = f"s3://{os.environ['COVERAGE_BUCKET']}/{root}/branches/"
        result = subprocess.run(["s5cmd", "--endpoint-url", endpoint, "--json", "ls", prefix], capture_output=True)
        if result.returncode:
            if b"no object found" in result.stderr:
                if legacy:
                    return legacy_histories(context, root)
                print("No previous run metadata, this is the first published run of the service.")
                return {}
            fail(f"cannot list branches, s5cmd exit code {result.returncode}")
        try:
            keys = {json.loads(line)["key"].removeprefix(prefix).split("/")[0] for line in result.stdout.splitlines()}
        except (ValueError, KeyError, TypeError):
            fail("cannot read the branch listing")
    else:
        keys = {path.parent.name for path in context["state_dir"].glob("branches/*/index.html")}
        legacy = legacy or (not keys and (context["state_dir"] / "manifests/runs").is_dir())

    branches = {}
    for key in sorted(keys):
        if not re.fullmatch(r"[a-z0-9-]+-[0-9a-f]{8}", key):
            fail("invalid branch key in storage")
        rows = read_index(context, root, f"branches/{key}/index.html")
        if rows is None:
            continue  # An interrupted initial upload may have only the report.
        if rows:
            branches[rows[0]["branch"]] = rows
        else:
            legacy = True
    # A previous attempt may already have published this branch before the
    # service page failed. Its embedded history takes precedence over old files.
    if legacy:
        return {**legacy_histories(context, root), **branches}
    return branches


def legacy_histories(context, root):
    """Import the old per-run records once, before the first embedded service index."""
    directory = context["state_dir"] / "manifests" / "runs"
    endpoint = os.environ.get("COVERAGE_S3_ENDPOINT")
    if endpoint:
        cmd = ["s5cmd", "--endpoint-url", endpoint]
        source = f"s3://{os.environ['COVERAGE_BUCKET']}/{root}/manifests/runs/"
        directory.mkdir(parents=True, exist_ok=True)
        result = subprocess.run([*cmd, "cp", "--sp", source + "*", f"{directory}/"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode:
            fail(f"cannot download legacy history, s5cmd exit code {result.returncode}")
        print("Downloaded legacy history for migration.")

    records = []
    for path in directory.glob("*.json"):
        try:
            row = json.loads(path.read_bytes())
            if row["project"] != context["project"] or row["service"] != context["service"]:
                continue
            records.append(history.index_record(dict(row, legacy=True)))
        except (ValueError, KeyError, TypeError):
            fail("invalid legacy coverage history, refusing to overwrite the indexes")
    if not records:
        fail("missing legacy history, refusing to overwrite the indexes")
    return dict(history.branch_histories(records))


def pipeline_base_url(pipeline_id: str) -> str:
    # Rebuild links for this project's history from the publishing job only.
    # Never copy URLs from old manifests or publish credentials and query strings.
    url = os.environ.get("CI_PIPELINE_URL", "")
    match = re.fullmatch(
        r"(https?://[\w.-]+(?::[0-9]+)?/[\w./%-]+/(?:-/pipelines|actions/runs)/)"
        + re.escape(pipeline_id) + "/?", url,
    )
    return match.group(1) if match else ""


def run(coverage_targets, ci):
    if len(coverage_targets) != 1:
        fail(f"the s3 layout publishes exactly one coverage target per job, got {len(coverage_targets)}")
    target = coverage_targets[0]
    context = read_s3_context(ci["project"])
    if not history.PIPELINE_ID_RE.match(ci["pipeline_id"]):
        fail("CI_PIPELINE_ID must be a numeric pipeline id for the s3 layout")
    if not history.SHORT_SHA_RE.fullmatch(ci["short"]):
        fail("CI_COMMIT_SHORT_SHA or CI_COMMIT_SHA is required for the s3 layout")

    summary_file = target_summary_file(target)
    if not summary_file:
        fail("S3 requires a report_file with line coverage")
    if not summary_file.exists():
        fail(f"coverage summary not found: {summary_file}")
    coverage = parse_lines_percent(summary_file)
    if coverage is None:
        fail(f"cannot read the total line coverage from {summary_file}, check the report format and line counters")

    record = history.run_record(ci, coverage)
    key = record["branch_key"]
    run_key = record["run_key"]
    root = f"{context['prefix']}/{context['project']}/{context['service']}"
    public = context["public_dir"]

    state = context["state_dir"]
    branch = ci["branch"]
    latest_rows = read_index(context, root, "index.html")
    migrated = {}
    if not latest_rows:
        migrated = recover_branches(context, root, legacy=latest_rows == [])
        previous = migrated.pop(branch, [])
        latest_rows = [rows[0] for rows in migrated.values()]
    else:
        previous = read_index(context, root, f"branches/{key}/index.html")
        known = next((row for row in latest_rows if row["branch"] == branch), None)
        if previous == [] or (known and not any(row["run_key"] == known["run_key"] for row in previous or [])):
            fail("missing branch history, refusing to overwrite the indexes")
        previous = previous or []
        latest_rows = [row for row in latest_rows if row["branch"] != branch]
    previous = [row for row in previous if row["run_key"] != run_key]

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

    run_path = history.run_path(record)
    run_dir = public / run_path
    diff_reports.publish_run(target, record, previous + latest_rows, ci, run_dir, state / "input", restore)
    pipeline_base = pipeline_base_url(ci["pipeline_id"])
    branch_history = history.annotate_history([*previous, history.index_record(record)])
    newest = branch_history[0]
    latest_rows.append(newest)

    # Normally only the current branch changes. Upgrade all old branch pages before
    # switching the service index so subsequent jobs need only two objects.
    common = {"project": context["project"], "service": context["service"], "default_branch": ci["default_branch"]}
    migrated[branch] = branch_history
    paths = render.write_indexes(public, target["name"], common, migrated, latest_rows, pipeline_base)

    # A late run fills a gap in history without moving the latest redirect backwards.
    update_latest = history.pipeline_order(record) >= history.pipeline_order(newest)
    latest_dir = public / "branches" / key / "latest"
    shutil.rmtree(latest_dir, ignore_errors=True)
    if update_latest:
        latest_dir.mkdir(parents=True)
        (latest_dir / "index.html").write_text(render.latest(target["name"], record), encoding="utf-8")

    # Upload plan for scripts/publish_s3.sh, one "<local path> <storage key>" per line.
    # Upload reports before any index can link to them.
    if run_dir.is_dir():
        render.theme_reports(run_dir)
        paths.insert(0, f"{run_path}/")
    plan = [(path, f"{root}/{path}") for path in paths]
    if update_latest:
        plan.append((f"branches/{key}/latest/", f"{root}/branches/{key}/latest/"))

    # The job log names the pages by their storage keys, relative to the bucket: no address
    # of the storage or of the report server is printed.
    print(f"Coverage publish: branch '{ci['branch']}' is stored under branch key {key}, run key {run_key}")
    if not update_latest:
        print(f"Coverage publish: latest/ not updated, newer run already published: {newest['run_key']}")
    for local, remote in plan:
        print(f"Coverage publish: {public}/{local} -> {remote}")
    if record["has_report"]:
        print(f"Coverage HTML report:  {root}/{run_path}/html/index.html")
    print(f"Coverage branch page:  {root}/branches/{key}/index.html")
    if update_latest:
        print(f"Coverage latest page:  {root}/branches/{key}/latest/index.html")
    print(f"Coverage service page: {root}/index.html")
    state.mkdir(parents=True, exist_ok=True)
    paths_file = state / "publish.paths"
    uploads = [f"{public}/{local} {remote}\n" for local, remote in plan]
    if record.get("has_diff_input"):
        uploads.insert(0, f"{state}/input {root}/inputs/{run_key}\n")
    paths_file.write_text("".join(uploads), encoding="utf-8")
    print(f"Coverage publish: upload plan is written to {paths_file}")
