"""Coverage calculations shared by the Pages and S3 dashboards."""

import re
from operator import itemgetter

PIPELINE_ID_RE = re.compile(r"^[0-9]+$")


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
