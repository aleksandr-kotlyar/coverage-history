"""CI metadata, coverage targets and report inputs shared by both layouts."""

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

SINGLE_FIELDS = ("app", "name", "report_file", "html_dir")
TARGET_FIELDS = SINGLE_FIELDS + ("job_name", "summary_file", "diff_dir", "diff_input")


def fail(message: str):
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def slugify(ref: str) -> str:
    s = ref.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s[:63]).strip("-") or "ref"


def target_html_dir(target: dict) -> Optional[Path]:
    if target.get("html_dir"):
        return Path(target["html_dir"])
    if target.get("job_name"):
        return Path(f"build/coverage_html_{target['job_name']}")


def target_summary_file(target: dict) -> Optional[Path]:
    report = target.get("report_file") or target.get("summary_file")
    if report:
        return Path(report)
    if target.get("job_name"):
        default = Path(f"build/coverage-summary_{target['job_name']}.txt")
        if default.is_file() or not target.get("diff_input"):
            return default
    if target.get("diff_input"):
        return Path(target["diff_input"])


def normalize_created_at(value: str) -> str:
    if not value:
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return value


def load_coverage_targets_from_env():
    raw = os.environ.get("COVERAGE_TARGETS", "").strip()
    warnings = []
    valid = []

    single = {key: os.environ.get("COVERAGE_" + key.upper(), "").strip() for key in SINGLE_FIELDS}
    if raw and any(single.values()):
        fail("use targets or single-report inputs, not both")
    try:
        parsed = json.loads(raw) if raw else [single]
    except json.JSONDecodeError as e:
        fail(f"COVERAGE_TARGETS is not valid JSON: {e}")

    if not isinstance(parsed, list):
        print("ERROR: COVERAGE_TARGETS must be a JSON array.", file=sys.stderr)
        return valid, warnings

    repo = (os.environ.get("GITHUB_REPOSITORY") or os.environ.get("CI_PROJECT_NAME")
            or os.environ.get("CI_PROJECT_PATH") or os.environ.get("COVERAGE_PROJECT", ""))
    seen = set()
    for i, item in enumerate(parsed):
        if not isinstance(item, dict):
            warnings.append(f"Target #{i + 1}: expected object, got {type(item).__name__}. Skipped.")
            continue
        if item.get("diff_cover_file"):
            warnings.append(f"Target #{i + 1}: diff_cover_file is no longer used. Supply HTML comparisons in diff_dir.")
        fields = {}
        for key in TARGET_FIELDS:
            value = item.get(key)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if not isinstance(value, str):
                warnings.append(f"Target #{i + 1}: field {key} must be a non-empty string. Ignored.")
                continue
            fields[key] = value.strip()
        if not any(k in fields for k in ("report_file", "html_dir", "job_name", "summary_file", "diff_input")):
            warnings.append(f"Target #{i + 1}: provide report_file or html_dir. Skipped.")
            continue
        if "report_file" in fields and ("summary_file" in fields or "diff_input" in fields):
            fail("report_file replaces summary_file and diff_input, choose one configuration")
        app = fields.get("app") or (repo.split("/")[-1] if len(parsed) == 1 else "")
        if not app or app in (".", "..") or "/" in app or "\\" in app:
            warnings.append(f"Target #{i + 1}: app must be a single directory name. Skipped.")
            continue
        if app in seen:
            fail(f"duplicate coverage app: {app}")
        seen.add(app)
        fields["app"] = app
        fields.setdefault("name", app)
        valid.append(fields)
    return valid, warnings


def read_ci_context() -> dict:
    # COVERAGE_BRANCH overrides CI_COMMIT_REF_NAME: in merge request pipelines the latter is
    # refs/merge-requests/<iid>/head, not the source branch.
    commit = os.environ.get("CI_COMMIT_SHA", "")
    project_url = os.environ.get("CI_PROJECT_URL", "")
    pipeline_id = os.environ.get("CI_PIPELINE_ID", "0")
    return {
        "project": (os.environ.get("COVERAGE_PROJECT") or os.environ.get("GITHUB_REPOSITORY")
                    or os.environ.get("CI_PROJECT_PATH") or os.environ.get("CI_PROJECT_NAME", "")),
        "service": os.environ.get("COVERAGE_SERVICE", ""),
        "commit_url": os.environ.get("CI_COMMIT_URL") or f"{project_url}/-/commit/{commit}",
        "pipeline_url": os.environ.get("CI_PIPELINE_URL") or f"{project_url}/-/pipelines/{pipeline_id}",
        "branch": os.environ.get("COVERAGE_BRANCH") or os.environ.get("CI_COMMIT_REF_NAME", "unknown"),
        "commit": commit,
        "short": os.environ.get("CI_COMMIT_SHORT_SHA", commit[:8] if commit else ""),
        "pipeline_id": pipeline_id,
        "created_at": normalize_created_at(os.environ.get("CI_PIPELINE_CREATED_AT", "")),
        "default_branch": os.environ.get("CI_DEFAULT_BRANCH", "master"),
    }
