"""Build the S3 report tree and the ordered upload plan for publish_s3.sh."""

import hashlib
import json
import os
import re
import shutil
import subprocess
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


# Keep only the fields needed for navigation, comparisons and rebuilding the tables.
# In particular, never import URLs or object paths from old reports.
INDEX_FIELDS = (
    "branch", "branch_key", "run_key", "pipeline_id", "commit_sha", "commit_short_sha",
    "created_at", "coverage", "has_report", "has_diff_input", "diff_pipelines", "diff_bases",
    "prev", "diff", "prev_pipeline", "prev_commit", "legacy",
)


def index_record(row):
    record = {field: row[field] for field in INDEX_FIELDS if field in row}
    if (not isinstance(record.get("branch"), str) or not record["branch"]
            or record.get("branch_key") != branch_key(record["branch"])
            or not history.PIPELINE_ID_RE.fullmatch(str(record.get("pipeline_id", "")))
            or not SHORT_SHA_RE.fullmatch(record.get("commit_short_sha", ""))
            or record.get("run_key") != f"{record['pipeline_id']}-{record['commit_short_sha']}"
            or not isinstance(record.get("coverage"), (int, float))):
        fail("invalid coverage history record, refusing to overwrite the indexes")
    return record


def read_index(context, root, relative, field):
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

    _, tag, rest = page.partition(render.S3_DATA_TAG.encode())
    table = b"summary-table" if field == "branches" else b"history-table"
    if (not tag and b'id="coverage-data"' not in page and b'<table id="' + table + b'">' in page
            and page.rstrip().endswith(b"</body></html>")):
        return []  # Dashboard from before embedded history.
    payload, end, _ = rest.partition(b"</script>")
    try:
        data = json.loads(payload)
        if (not end or data["project"] != context["project"] or data["service"] != context["service"]
                or not isinstance(data[field], list) or not data[field]):
            raise ValueError
        rows = [index_record(row) for row in data[field]]
        if field == "runs" and any(f"branches/{row['branch_key']}/index.html" != relative for row in rows):
            raise ValueError
        return rows
    except (ValueError, KeyError, TypeError):
        fail(f"invalid coverage history in {relative}, refusing to overwrite the indexes")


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
        rows = read_index(context, root, f"branches/{key}/index.html", "runs")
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
            records.append(index_record(dict(row, legacy=True)))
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


def run_record(context: dict, ci: dict, target: dict, coverage) -> dict:
    key = branch_key(ci["branch"])
    run_key = f"{ci['pipeline_id']}-{ci['short']}"
    run_root = f"{context['prefix']}/{context['project']}/{context['service']}/branches/{key}/{run_key}"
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

    state = context["state_dir"]
    branch = ci["branch"]
    latest_rows = read_index(context, root, "index.html", "branches")
    migrated = {}
    if not latest_rows:
        migrated = recover_branches(context, root, legacy=latest_rows == [])
        previous = migrated.pop(branch, [])
        latest_rows = [rows[0] for rows in migrated.values()]
    else:
        previous = read_index(context, root, f"branches/{key}/index.html", "runs")
        known = next((row for row in latest_rows if row["branch"] == branch), None)
        if previous == [] or (known and not any(row["run_key"] == known["run_key"] for row in previous or [])):
            fail("missing branch history, refusing to overwrite the indexes")
        previous = previous or []
        latest_rows = [row for row in latest_rows if row["branch"] != branch]
    previous = [row for row in previous if row["run_key"] != run_key]

    # Each run has its own report, summary and optional comparisons.
    run_dir = public / "branches" / key / run_key
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    current_file = diff_reports.input_file(target)
    if not diff_reports.publish_html(target, html_dir, current_file, run_dir / "html"):
        record["report_path"] = None
        record["has_report"] = False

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

    diff_reports.publish(target, record, previous + latest_rows, ci, run_dir, current_file, restore)
    render.theme_reports(run_dir)
    write_json(run_dir / "coverage-summary.json", record)
    (run_dir / "index.html").write_text(render.s3_run(target["name"], record), encoding="utf-8")
    pipeline_base = pipeline_base_url(ci["pipeline_id"])
    branch_history = history.annotate_history([*previous, index_record(record)])
    newest = branch_history[0]
    latest_rows.append(newest)
    latest_rows.sort(key=lambda row: row["branch"])

    # Normally only the current branch changes. Upgrade all old branch pages before
    # switching the service index so subsequent jobs need only two objects.
    common = {"project": context["project"], "service": context["service"], "default_branch": ci["default_branch"]}
    branch_pages = []
    for name, rows in [*migrated.items(), (branch, branch_history)]:
        branch_id = branch_key(name)
        page = f"branches/{branch_id}/index.html"
        (public / page).parent.mkdir(parents=True, exist_ok=True)
        data = dict(common, branch=name, branch_key=branch_id, runs=rows)
        (public / page).write_text(render.s3_branch(target["name"], data, pipeline_base), encoding="utf-8")
        branch_pages.append(page)
    service = dict(common, branches=latest_rows)
    (public / "index.html").write_text(render.s3_summary(target["name"], service, pipeline_base), encoding="utf-8")

    # A late run fills a gap in history without moving the latest redirect backwards.
    update_latest = history.pipeline_order(record) >= history.pipeline_order(newest)
    latest_dir = public / "branches" / key / "latest"
    shutil.rmtree(latest_dir, ignore_errors=True)
    if update_latest:
        latest_dir.mkdir(parents=True)
        (latest_dir / "index.html").write_text(render.s3_latest(target["name"], record), encoding="utf-8")

    # Upload plan for scripts/publish_s3.sh, one "<local path> <storage key>" per line.
    # Upload reports before any index can link to them.
    paths = [f"branches/{key}/{run_key}/", *branch_pages, "index.html"]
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
