"""Publish comparisons produced by the coverage job, keyed by baseline pipeline."""

import shutil
from pathlib import Path

import history


def comparison_bases(rows, current, default_branch):
    order = history.pipeline_order
    branch = current["branch"]
    previous = (r for r in rows if r["branch"] == branch and order(r) < order(current))
    yield max(previous, key=order, default={})
    if branch != default_branch:
        default = (r for r in rows if r["branch"] == default_branch)
        yield max(default, key=order, default={})


def publish(target, current, rows, default_branch, destination):
    if not target.get("diff_dir") or current.get("coverage") is None:
        return
    for base in comparison_bases(rows, current, default_branch):
        pipeline = str(base.get("pipeline_id", ""))
        if base.get("coverage") is None or not history.PIPELINE_ID_RE.fullmatch(pipeline):
            continue
        source = Path(target["diff_dir"]) / pipeline
        if (source / "index.html").is_file():
            shutil.copytree(source, destination / "diff" / pipeline)
            current.setdefault("diff_pipelines", []).append(pipeline)
