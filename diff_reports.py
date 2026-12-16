"""Optional changed-line coverage for the current checkout."""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import history


def comparison_bases(rows, current, default_branch):
    order = history.pipeline_order
    branch = current["branch"]
    previous = (r for r in rows if r["branch"] == branch and order(r) < order(current))
    yield max(previous, key=order, default={})
    if branch != default_branch:
        default = (r for r in rows if r["branch"] == default_branch)
        yield max(default, key=order, default={})


def run_tool(*args):
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return None


def generate(target, current, rows, default_branch, destination):
    source = target.get("diff_cover_file")
    if not source or current.get("coverage") is None:
        return
    if not Path(source).is_file() or not shutil.which("diff-cover") or not shutil.which("git"):
        print("WARNING: diff coverage skipped. Check diff_cover_file, diff-cover and git.", file=sys.stderr)
        return

    head = history.commit_sha(current)
    bases = {
        history.commit_sha(r) for r in comparison_bases(rows, current, default_branch)
        if r.get("coverage") is not None
    }
    bases.discard(head)
    if not bases:
        return
    checkout = run_tool("git", "rev-parse", "HEAD")
    if not checkout or checkout.strip() != head.encode():
        print("WARNING: diff coverage skipped. Check out the reported commit.", file=sys.stderr)
        return

    for base in sorted(bases):
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base):
            continue
        # Compare the two measured commits, excluding changes made by the job.
        with TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.html"
            result = run_tool(
                "diff-cover", str(Path(source).resolve()), f"--compare-branch={base}",
                "--diff-range-notation=..", "--ignore-staged", "--ignore-unstaged",
                "--show-covered", "--format", f"html:{report}", "--quiet",
            )
            if result is None or not report.is_file() or not report.stat().st_size:
                print(f"WARNING: diff-cover failed against {base[:8]}. Check the report and Git history.", file=sys.stderr)
                continue
            shutil.copyfile(report, destination / f"diff-cover-{base}.html")
            current.setdefault("diff_bases", []).append(base)
