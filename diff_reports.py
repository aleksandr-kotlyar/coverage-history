"""Publish prebuilt comparisons or run a tool selected by the CI workflow."""

import os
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


def input_file(target):
    source = target.get("diff_input")
    if os.environ.get("COVERAGE_DIFF_SCRIPT") and target.get("report_file"):
        source = target["report_file"]
    if source:
        path = Path(source)
        if path.is_file():
            return path.resolve()
        print("WARNING: comparison input not found, skipping generation", file=sys.stderr)


def generate(script, target, ci, base, current_file, base_file, output):
    # Only the workflow chooses the executable. CI and manifest values are data, never shell code.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}
    env.update(
        COVERAGE_PROJECT=ci["project"], COVERAGE_SERVICE=ci["service"] or target["app"],
        COVERAGE_APP=target["app"], COVERAGE_BRANCH=ci["branch"],
        COVERAGE_DEFAULT_BRANCH=ci["default_branch"], COVERAGE_PIPELINE_ID=ci["pipeline_id"],
        COVERAGE_COMMIT_SHA=ci["commit"], COVERAGE_BASE_BRANCH=base["branch"],
        COVERAGE_BASE_PIPELINE_ID=str(base["pipeline_id"]), COVERAGE_BASE_SHA=history.commit_sha(base),
        COVERAGE_CURRENT_FILE=str(current_file), COVERAGE_BASE_FILE=str(base_file),
        COVERAGE_DIFF_DIR=str(output),
    )
    output.mkdir()
    try:
        subprocess.run([script], env=env, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"WARNING: comparison against #{base['pipeline_id']} failed: {exc}", file=sys.stderr)
        return False
    return (output / "index.html").is_file()


def publish(target, current, rows, ci, destination, current_file, restore):
    script = os.environ.get("COVERAGE_DIFF_SCRIPT")
    if current.get("coverage") is None or not (target.get("diff_dir") or (script and current_file)):
        return
    for base in comparison_bases(rows, current, ci["default_branch"]):
        pipeline = str(base.get("pipeline_id", ""))
        if base.get("coverage") is None or not history.PIPELINE_ID_RE.fullmatch(pipeline):
            continue
        source = Path(target["diff_dir"]) / pipeline if target.get("diff_dir") else None
        dest = destination / "diff" / pipeline
        if source and (source / "index.html").is_file():
            shutil.copytree(source, dest)
        elif script and current_file and base.get("has_diff_input"):
            with TemporaryDirectory() as tmp:
                baseline = Path(tmp) / ("base" + current_file.suffix)
                output = Path(tmp) / "html"
                if not restore(base, baseline):
                    print(f"WARNING: comparison input missing for #{pipeline}", file=sys.stderr)
                    continue
                if not generate(script, target, ci, base, current_file, baseline, output):
                    continue
                shutil.copytree(output, dest)
        else:
            continue
        current.setdefault("diff_pipelines", []).append(pipeline)
