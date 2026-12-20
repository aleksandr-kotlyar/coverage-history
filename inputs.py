"""CI metadata, coverage targets and report inputs shared by both layouts."""

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

TARGET_REQUIRED_FIELDS = ("app", "name", "job_name")
# Optional target fields: where the producer job left the HTML report and the summary file.
TARGET_OPTIONAL_FIELDS = ("html_dir", "summary_file", "diff_dir", "diff_input")


def fail(message: str):
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def slugify(ref: str) -> str:
    s = ref.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s[:63]).strip("-") or "ref"


def target_html_dir(target: dict) -> Path:
    return Path(target.get("html_dir") or f"build/coverage_html_{target['job_name']}")


def target_summary_file(target: dict) -> Path:
    return Path(target.get("summary_file") or f"build/coverage-summary_{target['job_name']}.txt")


def parse_lines_percent(summary_file: Path):
    if not summary_file.exists():
        return None
    for line in summary_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.strip().startswith("lines"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].endswith("%"):
                try:
                    return float(parts[1].strip("%"))
                except Exception:
                    return None
    return None


def normalize_created_at(value: str) -> str:
    if not value:
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return value


def load_coverage_targets_from_env():
    raw = os.environ.get("COVERAGE_TARGETS", "").strip()
    warnings = []
    valid = []

    if not raw:
        print("ERROR: COVERAGE_TARGETS env var is not set or empty.", file=sys.stderr)
        return valid, warnings

    try:
        parsed = json.loads(raw)
    except Exception as e:
        print(f"ERROR: COVERAGE_TARGETS is not valid JSON: {e}", file=sys.stderr)
        return valid, warnings

    if not isinstance(parsed, list):
        print("ERROR: COVERAGE_TARGETS must be a JSON array.", file=sys.stderr)
        return valid, warnings

    required = TARGET_REQUIRED_FIELDS
    for i, item in enumerate(parsed):
        if not isinstance(item, dict):
            warnings.append(f"Target #{i + 1}: expected object, got {type(item).__name__}. Skipped.")
            continue
        missing = [k for k in required if not isinstance(item.get(k), str) or not item.get(k).strip()]
        if missing:
            warnings.append(f"Target #{i + 1}: missing/empty required fields: {', '.join(missing)}. Skipped.")
            continue
        if item.get("diff_cover_file"):
            warnings.append(f"Target #{i + 1}: diff_cover_file is no longer used. Supply HTML comparisons in diff_dir.")
        fields = {k: item[k].strip() for k in required}
        for key in TARGET_OPTIONAL_FIELDS:
            value = item.get(key)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if not isinstance(value, str):
                warnings.append(f"Target #{i + 1}: field {key} must be a non-empty string. Ignored.")
                continue
            fields[key] = value.strip()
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
