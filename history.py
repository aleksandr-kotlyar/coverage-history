"""Coverage calculations shared by the Pages and S3 dashboards."""

import hashlib
import json
import re
from operator import itemgetter

from inputs import fail, slugify

DATA_TAG = '<script type="application/json" id="coverage-data">'
PIPELINE_ID_RE = re.compile(r"^[0-9]+$")
SHORT_SHA_RE = re.compile(r"^[0-9A-Za-z]+$")


def branch_key(raw_branch: str) -> str:
    # Raw branch names are not safe as storage paths (slashes, long names), so the path uses
    # a slug plus a short hash of the raw name that keeps distinct names distinct.
    digest = hashlib.sha1(raw_branch.encode("utf-8")).hexdigest()[:8]
    return f"{slugify(raw_branch)}-{digest}"


def run_key(pipeline, short):
    # Local Pages builds may have only a pipeline ID.
    return f"{pipeline}-{short}" if short else str(pipeline)


def run_record(ci: dict, coverage) -> dict:
    return {
        "branch": ci["branch"],
        "branch_key": branch_key(ci["branch"]),
        "run_key": run_key(ci["pipeline_id"], ci["short"]),
        "pipeline_id": ci["pipeline_id"],
        "commit_sha": ci["commit"],
        "commit_short_sha": ci["short"],
        "created_at": ci["created_at"],
        "coverage": coverage,
    }


# Keep only the fields needed for navigation, comparisons and rebuilding the tables.
# Pages keeps its CI links. S3 never imports URLs or paths from old reports.
INDEX_FIELDS = (
    "branch", "branch_key", "run_key", "pipeline_id", "commit_sha", "commit_short_sha",
    "created_at", "coverage", "has_report", "has_diff_input", "diff_pipelines", "diff_bases",
    "prev", "diff", "prev_pipeline", "prev_commit",
)


def index_record(row, *, pages=False):
    fields = INDEX_FIELDS + (("commit_url", "pipeline_url", "pages_legacy") if pages else ("legacy",))
    record = {field: row[field] for field in fields if field in row}
    branch = record.get("branch")
    short = record.get("commit_short_sha")
    coverage = record.get("coverage")
    if (not isinstance(branch, str) or not branch or record.get("branch_key") != branch_key(branch)
            or not PIPELINE_ID_RE.fullmatch(str(record.get("pipeline_id", "")))
            or not isinstance(short, str) or not (SHORT_SHA_RE.fullmatch(short) or (pages and not short))
            or record.get("run_key") != run_key(record["pipeline_id"], short)
            or "coverage" not in record
            or not (isinstance(coverage, (int, float)) or (pages and coverage is None))):
        fail("invalid coverage history record, refusing to overwrite the indexes")
    return record


def read_index(page, relative, identity):
    """Check the dashboard identity and each run before replacing cached history."""
    field = "branches" if relative == "index.html" else "runs"
    pages = "app" in identity
    _, tag, rest = page.partition(DATA_TAG.encode())
    payload, end, _ = rest.partition(b"</script>")
    try:
        data = json.loads(payload)
        if not tag or not end or any(data[k] != v for k, v in identity.items()):
            raise ValueError
        allow_empty = pages and field == "branches"
        if not isinstance(data[field], list) or (not data[field] and not allow_empty):
            raise ValueError
        rows = [index_record(row, pages=pages) for row in data[field]]
        if field == "runs":
            if (relative != f"branches/{data['branch_key']}/index.html"
                    or any(row["branch"] != data["branch"] or row["branch_key"] != data["branch_key"] for row in rows)):
                raise ValueError
        return rows
    except (ValueError, KeyError, TypeError):
        fail(f"invalid coverage history in {relative}, refusing to overwrite the indexes")


def run_path(row):
    if row.get("pages_legacy"):
        return f"{slugify(row['branch'])}/{row['pipeline_id']}"
    prefix = "runs/" if row.get("legacy") else ""
    return f"branches/{row['branch_key']}/{prefix}{row['run_key']}"


def report_path(row, run_dir):
    return run_dir if row.get("pages_legacy") else f"{run_dir}/html"


def pipeline_order(record: dict) -> int:
    value = str(record.get("pipeline_id", ""))
    return int(value) if PIPELINE_ID_RE.match(value) else -1


def commit_sha(record):
    sha = record.get("commit_sha") or record.get("commit")
    return sha if isinstance(sha, str) else ""


def coverage_diff(current, baseline):
    return None if current is None or baseline is None else current - baseline


def annotate_history(rows):
    """Return copies ordered by descending pipeline ID, with each run's previous coverage."""
    ordered = sorted(rows, key=pipeline_order, reverse=True)
    history = []
    for i, row in enumerate(ordered):
        previous = ordered[i + 1] if i + 1 < len(ordered) else {}
        prev = previous.get("coverage")
        entry = dict(row, prev=prev, diff=coverage_diff(row.get("coverage"), prev))
        if row.get("diff_bases"):
            entry["prev_commit"] = commit_sha(previous)
        if row.get("diff_pipelines"):
            entry["prev_pipeline"] = str(previous.get("pipeline_id", ""))
        history.append(entry)
    return history


def branch_histories(rows, key=itemgetter("branch")):
    """Yield one history at a time so callers can retain just the latest run."""
    groups = {}
    for row in rows:
        groups.setdefault(key(row), []).append(row)
    for branch, runs in groups.items():
        yield branch, annotate_history(runs)


def latest_runs(histories):
    return [runs[0] for _, runs in histories]


def compare_with_default(rows, default_branch):
    """Rank branches by coverage and compare them with the latest default branch run."""
    ranked = sorted(rows, key=lambda r: (r.get("coverage") is None, -(r.get("coverage") or 0), r["branch"]))
    default = next((r for r in ranked if r["branch"] == default_branch), {})
    baseline = default.get("coverage")
    return default, [(r, coverage_diff(r.get("coverage"), baseline)) for r in ranked]
