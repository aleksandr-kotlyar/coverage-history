"""Publish full HTML reports and comparisons from coverage artifacts."""

import html
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import history
from inputs import target_html_dir


def comparison_bases(rows, current, default_branch):
    order = history.pipeline_order
    branch = current["branch"]
    previous = (r for r in rows if r["branch"] == branch and order(r) < order(current))
    yield max(previous, key=order, default={})
    if branch != default_branch:
        default = (r for r in rows if r["branch"] == default_branch)
        yield max(default, key=order, default={})


def lcov_sources(path):
    # genhtml embeds source text in its output. Only use paths inside the checkout.
    root = Path.cwd()
    files = set()
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                if not files and line.lstrip().startswith(("<", "{", "lines ")):
                    return set()
                if line.startswith("SF:"):
                    source = Path(line[3:].strip()).resolve().relative_to(root)
                    if not source.parts or ".git" in source.parts:
                        return set()
                    files.add(str(source))
    except (OSError, ValueError, RuntimeError):
        return set()
    return files


def input_file(target):
    source = target.get("diff_input") or target.get("report_file")
    if not source:
        return
    path = Path(source)
    if not path.is_file():
        print("WARNING: comparison input not found, skipping generation", file=sys.stderr)
        return
    if target.get("diff_input") or os.environ.get("COVERAGE_DIFF_SCRIPT"):
        return path.resolve()
    if shutil.which("genhtml") and shutil.which("git") and lcov_sources(path):
        return path.resolve()


def tool_env():
    return {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}


def check_sources(current, env):
    # Never embed untracked CI artifacts or credentials named by an input file.
    tracked = subprocess.check_output(["git", "ls-files", "-z"], env=env)
    if not current.issubset(os.fsdecode(tracked).split("\0")):
        raise ValueError("LCOV sources must be tracked in this checkout")


def publish_html(target, source, current_file, destination):
    if source and (source / "index.html").is_file():
        shutil.copytree(source, destination, dirs_exist_ok=True)
        return True
    if target.get("html_dir") or not target.get("report_file") or not current_file:
        return False
    # Custom comparison scripts can also supply XML or JSON as current_file.
    sources = lcov_sources(current_file)
    if not sources or not shutil.which("genhtml") or not shutil.which("git"):
        return False

    env = tool_env()
    with TemporaryDirectory() as tmp:
        output = Path(tmp)
        try:
            check_sources(sources, env)
            subprocess.run(["genhtml", current_file, "--title", html.escape(target["name"]), "-o", output],
                           env=env, check=True)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            print(f"WARNING: full HTML report generation failed: {exc}", file=sys.stderr)
            return False
        if not (output / "index.html").is_file():
            return False
        shutil.copytree(output, destination, dirs_exist_ok=True)
        return True


def genhtml_command(env, name, current_file, base_file, output):
    commits = (env["COVERAGE_BASE_SHA"], env["COVERAGE_COMMIT_SHA"])
    if not all(re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", sha) for sha in commits):
        raise ValueError("missing or invalid commit SHA")
    current, previous = lcov_sources(current_file), lcov_sources(base_file)
    if not current or not previous:
        raise ValueError("expected LCOV for both runs with source paths in this checkout")
    check_sources(current, env)

    patch = output.parent / "changes.patch"
    git = ["git", "--literal-pathspecs", "diff", "--no-prefix", "--no-color", "--no-ext-diff",
           "--no-textconv", *commits, "--", *sorted(current | previous)]
    with patch.open("wb") as stream:
        subprocess.run(git, env=env, stdout=stream, check=True)
    title = (f"{name} #{env['COVERAGE_PIPELINE_ID']} vs "
             f"{env['COVERAGE_BASE_BRANCH']} #{env['COVERAGE_BASE_PIPELINE_ID']}")
    command = ["genhtml", current_file, "--baseline-file", base_file, "--title", html.escape(title), "-o", output]
    # genhtml rejects an empty patch. Tests alone can still change coverage.
    if patch.stat().st_size:
        command.extend(["--diff-file", patch])
    return command


def generate(script, target, ci, base, current_file, base_file, output):
    # Only the workflow chooses the executable. CI and manifest values are data, never shell code.
    env = tool_env()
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
        command = [script] if script else genhtml_command(env, target["name"], current_file, base_file, output)
        subprocess.run(command, env=env, check=True)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"WARNING: comparison against #{base['pipeline_id']} failed: {exc}", file=sys.stderr)
        return False
    return (output / "index.html").is_file()


def publish_run(target, current, rows, ci, destination, input_path, restore):
    """Build the same report tree for Pages and S3. Keep raw inputs outside the site."""
    if destination.exists():
        shutil.rmtree(destination)
    current_file = input_file(target)
    current["has_report"] = publish_html(target, target_html_dir(target), current_file, destination / "html")
    if current_file:
        input_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(current_file, input_path)
        current["has_diff_input"] = True

    script = os.environ.get("COVERAGE_DIFF_SCRIPT")
    can_generate = current_file and (script or target.get("report_file"))
    if current.get("coverage") is None or not (target.get("diff_dir") or can_generate):
        return
    for base in comparison_bases(rows, current, ci["default_branch"]):
        pipeline = str(base.get("pipeline_id", ""))
        if base.get("coverage") is None or not history.PIPELINE_ID_RE.fullmatch(pipeline):
            continue
        source = Path(target["diff_dir"]) / pipeline if target.get("diff_dir") else None
        dest = destination / "diff" / pipeline
        if source and (source / "index.html").is_file():
            shutil.copytree(source, dest)
        elif can_generate and base.get("has_diff_input"):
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
