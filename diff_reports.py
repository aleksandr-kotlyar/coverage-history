"""Optional changed-line coverage for the current checkout."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import diff_render
import history


def comparison_bases(rows, current, default_branch):
    order = history.pipeline_order
    branch = current["branch"]
    previous = (r for r in rows if r["branch"] == branch and order(r) < order(current))
    yield "previous", max(previous, key=order, default={})
    if branch != default_branch:
        default = (r for r in rows if r["branch"] == default_branch)
        yield default_branch, max(default, key=order, default={})


def run_tool(*args):
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return None


def source_lines(path):
    # Read only committed content. Never open a path from the coverage input on disk.
    blob = run_tool("git", "cat-file", "blob", f"HEAD:{path}")
    return blob.decode("utf-8", errors="replace").splitlines() if blob else []


def measure(source, base):
    with TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        result = run_tool(
            "diff-cover", str(Path(source).resolve()), f"--compare-branch={base}",
            "--diff-range-notation=..", "--ignore-staged", "--ignore-unstaged",
            "--show-covered", "--format", f"json:{report}", "--quiet",
        )
        if result is not None and report.is_file():
            return json.loads(report.read_bytes())


def generate(target, current, rows, default_branch, destination):
    source = target.get("diff_cover_file")
    if not source or current.get("coverage") is None:
        return
    if not Path(source).is_file():
        print("WARNING: diff coverage skipped. Check diff_cover_file.", file=sys.stderr)
        return
    if not shutil.which("diff-cover") or not shutil.which("git"):
        return

    head = history.commit_sha(current)
    bases = {}
    for label, row in comparison_bases(rows, current, default_branch):
        sha = history.commit_sha(row)
        if row.get("coverage") is None or sha == head or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
            continue
        bases[sha] = f"{label} #{row['pipeline_id']}"
    if not bases:
        return
    checkout = run_tool("git", "rev-parse", "HEAD")
    if not checkout or checkout.strip() != head.encode():
        print("WARNING: diff coverage skipped. Check out the reported commit.", file=sys.stderr)
        return

    # Only offer comparisons that were generated for this run.
    reports = {}
    for base in bases:
        data = measure(source, base)
        if data:
            reports[base] = data
        else:
            print(f"WARNING: diff-cover failed against {base[:8]}. Check the report and Git history.", file=sys.stderr)
    labels = {sha: bases[sha] for sha in reports}
    for base, data in reports.items():
        page = diff_render.report(current, target["name"], labels, base, data, source_lines)
        (destination / f"diff-cover-{base}.html").write_text(page, encoding="utf-8")
        current.setdefault("diff_bases", []).append(base)
