"""Tests for coverage-indexer: python3 -m unittest discover -s tests -v

Every test works on synthetic reports in a temporary directory, without network or storage.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
with mock.patch.object(sys, "path", [str(REPO_ROOT), *sys.path]):
    import history
    import inputs
    import s3

INDEXER = REPO_ROOT / "indexer.py"
GITHUB_SCRIPT = REPO_ROOT / "scripts" / "github.sh"
PUBLISH_SCRIPT = REPO_ROOT / "scripts" / "publish_s3.sh"
TEMPLATE = REPO_ROOT / "ci" / "s3-publish.gitlab-ci.yml"

BRANCH = "feature/ABC-123/add-auth"
# sha1("feature/ABC-123/add-auth") starts with 2332b1c5, verified with `printf %s ... | sha1sum`.
BRANCH_KEY = "feature-abc-123-add-auth-2332b1c5"
SHA = "a1b2c3d4e5f67890123456789abcdef01234567"
SHORT_SHA = "a1b2c3d4"
PIPELINE_ID = "482991"
RUN_KEY = f"{PIPELINE_ID}-{SHORT_SHA}"
# Synthetic values that a job must keep to itself. They share one token, so the token showing
# up anywhere means that one of the values leaked.
LEAK = "leak-7f3a"
PROJECT = "sample-project"
SERVICE_ROOT = f"coverage/{PROJECT}/dsp"
BUCKET = f"bucket-{LEAK}"
STORAGE_HOST = f"storage.{LEAK}.example"
GITLAB_URL = f"https://gitlab.{LEAK}.example/perf/{PROJECT}"
REPORT_BASE_URL = f"https://reports.{LEAK}.example"
FOREIGN_URL = f"https://foreign.{LEAK}.example/report"
REGION = "region-one"
OTHER_REGION = "region-two"
S3_TARGET = {
    "app": "dsp",
    "name": "DSP",
    "job_name": "dsp_unit_coverage",
    "html_dir": "build/coverage_html_dsp",
    "summary_file": "build/coverage-summary_dsp.txt",
}
PAGES_TARGETS = json.dumps(
    [
        {"app": "app-a", "name": "APP A", "job_name": "unit_tests_a"},
        {"app": "app-b", "name": "APP B", "job_name": "unit_tests_b"},
    ]
)
PAGES_BRANCH = "feature/x & y"

S5CMD_STUB = """\
#!/bin/sh
# Test double for s5cmd 2.3.0. Logs every call and emulates "cat", "ls" and "cp" over a local
# directory with the behaviour of the real CLI: an empty prefix is reported with code 1
# and "no object found", an API failure with code 1. Every error line also names the keys
# and a foreign address, as an unhappy storage could: none of it may reach the job log.
echo "$*" >> "$S5CMD_STUB_LOG"
[ -f "$S5CMD_STUB_ENV" ] || printf 'access_len=%s secret_len=%s region=%s\\n' "${#AWS_ACCESS_KEY_ID}" "${#AWS_SECRET_ACCESS_KEY}" "${AWS_REGION:-}" > "$S5CMD_STUB_ENV"
[ "$1" = "--endpoint-url" ] && shift 2
[ "$1" = "--json" ] && shift
command_name="$1"
shift
case "$command_name" in
  cat)
    key=$(printf %s "$1" | sed "s|^s3://[^/]*/||")
    if [ ! -f "$S5CMD_STUB_BUCKET/$key" ]; then
      echo "ERROR: given object $1 not found" >&2
      exit 1
    fi
    cat "$S5CMD_STUB_BUCKET/$key"
    ;;
  ls)
    if [ -n "${S5CMD_STUB_FAIL_LS:-}" ]; then
      echo "ERROR \\"ls $1\\": AccessDenied: $AWS_ACCESS_KEY_ID $AWS_SECRET_ACCESS_KEY __FOREIGN_URL__ status code: 403, request id: , host id:" >&2
      exit 1
    fi
    prefix=$(printf %s "$1" | sed "s|^s3://[^/]*/||")
    objects=$(find "$S5CMD_STUB_BUCKET/$prefix" -type f 2>/dev/null | sed "s|^$S5CMD_STUB_BUCKET/|s3://stub/|")
    if [ -z "$objects" ]; then
      echo "ERROR \\"ls $1\\": no object found" >&2
      exit 1
    fi
    printf '%s\\n' "$objects"
    ;;
  cp)
    [ "$1" = "--sp" ] && shift
    case " ${S5CMD_STUB_FAIL_UPLOAD_OF:-} " in
      *" $1 "*) echo "ERROR \\"cp $1 $2\\": AccessDenied: $AWS_ACCESS_KEY_ID $AWS_SECRET_ACCESS_KEY __FOREIGN_URL__ status code: 403, request id: , host id:" >&2; exit 1 ;;
    esac
    case "$1" in
      s3://*)
        if [ -n "${S5CMD_STUB_FAIL_DOWNLOAD:-}" ]; then
          echo "ERROR \\"cp $1 $2\\": AccessDenied: $AWS_ACCESS_KEY_ID $AWS_SECRET_ACCESS_KEY __FOREIGN_URL__ status code: 403, request id: , host id:" >&2
          exit 1
        fi
        src=$(printf %s "$1" | sed "s|^s3://[^/]*/||")
        src="${src%/*}"
        if [ ! -d "$S5CMD_STUB_BUCKET/$src" ]; then
          echo "ERROR \\"cp $1 $2\\": no object found" >&2
          exit 1
        fi
        cp -R "$S5CMD_STUB_BUCKET/$src/." "$2"
        echo "cp $1 $2"
        ;;
      *)
        echo "cp $1 $2"
        ;;
    esac
    ;;
  *)
    echo "unexpected s5cmd call: $command_name" >&2
    exit 2
    ;;
esac
""".replace("__FOREIGN_URL__", FOREIGN_URL)

def clean_env():
    return {k: v for k, v in os.environ.items() if not k.startswith(("CI_", "COVERAGE_", "GITHUB_"))}


def ci_env(pipeline_id=PIPELINE_ID, branch=BRANCH, **extra):
    env = dict(extra)
    env.update(
        {
            "CI_PROJECT_URL": GITLAB_URL,
            "CI_PROJECT_NAME": PROJECT,
            "CI_COMMIT_REF_NAME": branch,
            "CI_COMMIT_SHA": SHA,
            "CI_COMMIT_SHORT_SHA": SHORT_SHA,
            "CI_PIPELINE_ID": pipeline_id,
            "CI_PIPELINE_CREATED_AT": "2026-05-14T15:42:48+03:00",
            "CI_DEFAULT_BRANCH": "master",
        }
    )
    return env


def s3_env(**overrides):
    env = {
        "COVERAGE_LAYOUT": "s3",
        "COVERAGE_PROJECT": PROJECT,
        "COVERAGE_SERVICE": "dsp",
        "COVERAGE_STATE_DIR": ".coverage-state",
        "COVERAGE_TARGETS": json.dumps([S3_TARGET]),
    }
    env.update(ci_env(**overrides))
    return env


def github_env(workspace, layout):
    return {
        "GITHUB_ACTION_PATH": str(REPO_ROOT / "actions" / layout),
        "GITHUB_OUTPUT": str(workspace / "outputs"),
        "RUNNER_TEMP": str(workspace),
        "GITHUB_SERVER_URL": "https://github.example",
        "GITHUB_REPOSITORY": "team/shop",
        "GITHUB_RUN_ID": PIPELINE_ID,
        "GITHUB_REF_NAME": "42/merge",
        "GITHUB_HEAD_REF": "feature/express",
        "CI_COMMIT_SHA": SHA,
        "CI_DEFAULT_BRANCH": "main",
        "COVERAGE_LAYOUT": layout,
        "COVERAGE_TARGETS": json.dumps([S3_TARGET]),
    }


def write_report(workspace, lines="84.32%"):
    html_dir = workspace / S3_TARGET["html_dir"]
    html_dir.mkdir(parents=True)
    (html_dir / "index.html").write_text("<html><body>coverage</body></html>\n", encoding="utf-8")
    (html_dir / "index.css").write_text("body{}\n", encoding="utf-8")
    summary = workspace / S3_TARGET["summary_file"]
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(f"lines {lines}\n", encoding="utf-8")


def make_workspace(base, name, lines="84.32%"):
    workspace = base / name
    workspace.mkdir()
    write_report(workspace, lines)
    return workspace


def run_indexer(workspace, env):
    return subprocess.run(
        [sys.executable, str(INDEXER)],
        cwd=workspace,
        env={**clean_env(), **env},
        capture_output=True,
        text=True,
        check=False,
    )


def publish_run(base, name, lines="84.32%", **ci_overrides):
    workspace = make_workspace(base, name, lines)
    result = run_indexer(workspace, s3_env(**ci_overrides))
    if result.returncode != 0:
        raise AssertionError(f"setup run failed in {name}: {result.stderr}")
    return workspace


def seed_state(workspace, published_workspace):
    """Keep only the service dashboard and branch indexes between publications."""
    site = published_workspace / "public"
    state = workspace / ".coverage-state"
    for page in [site / "index.html", *site.glob("branches/*/index.html")]:
        target = state / page.relative_to(site)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(page, target)


def embedded_data(page):
    return json.loads(page.split('<script type="application/json" id="coverage-data">')[1].split('</script>')[0])


def read_index(path):
    return embedded_data(path.read_text(encoding="utf-8"))


def legacy_pages_row(app, branch, pipeline, coverage):
    return {
        "branch": branch, "pipeline_id": pipeline, "commit": SHA, "short": SHORT_SHA,
        "pipeline_url": f"https://gitlab.example/team/app/-/pipelines/{pipeline}",
        "commit_url": f"https://gitlab.example/team/app/-/commit/{SHA}",
        "created_at": "2026-05-14T15:42:48+03:00", "coverage": coverage,
        "report_dir": f"{app}/{inputs.slugify(branch)}/{pipeline}",
    }


def legacy_manifest(pipeline_id, branch=BRANCH, coverage=84.32):
    """A pre-dashboard manifests/runs/*.json record, independent of today's output."""
    return {
        "project": PROJECT, "service": "dsp", "branch": branch, "branch_key": history.branch_key(branch),
        "pipeline_id": pipeline_id, "run_key": f"{pipeline_id}-{SHORT_SHA}",
        "commit_sha": SHA, "commit_short_sha": SHORT_SHA, "coverage": coverage,
        "created_at": "2026-05-14T15:42:48+03:00",
    }


def read_lines(path):
    return Path(path).read_text(encoding="utf-8").splitlines()


def read_plan(workspace):
    return read_lines(workspace / ".coverage-state" / "publish.paths")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class WorkspaceTestCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="coverage-indexer-test-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)


class BranchKeyTest(unittest.TestCase):
    def test_key_is_slug_plus_short_digest_of_raw_name(self):
        """branch_key() makes a storage-safe key out of a raw branch name.

        Steps
        1. Call branch_key() for a branch with slashes and upper case letters.
        Expected result: lower case slug, then 8 hex characters of sha1 of the raw name.
        """
        key = history.branch_key("feature/ABC-123/add-auth")

        self.assertEqual(key, BRANCH_KEY)

    def test_names_with_the_same_slug_get_different_keys(self):
        """Branch names that differ only by a separator get different storage keys.

        Steps
        1. Call branch_key() for feature/foo, feature-foo and feature_foo.
        Expected result: three distinct keys, none of them equal to another.
        """
        slash = history.branch_key("feature/foo")
        dash = history.branch_key("feature-foo")
        underscore = history.branch_key("feature_foo")

        self.assertNotEqual(slash, dash)
        self.assertNotEqual(slash, underscore)
        self.assertNotEqual(dash, underscore)


class CoverageTargetsTest(unittest.TestCase):
    def test_default_report_locations_follow_job_name(self):
        """A target without optional paths reads the documented default artifacts.

        Steps
        1. Ask the path helpers for a target with the required fields only.
        Expected result: html_dir and summary_file are not set, the helpers point to build/.
        """
        target = {"app": "dsp", "name": "DSP", "job_name": "dsp_unit_coverage"}

        self.assertEqual(str(inputs.target_html_dir(target)), "build/coverage_html_dsp_unit_coverage")
        self.assertEqual(str(inputs.target_summary_file(target)), "build/coverage-summary_dsp_unit_coverage.txt")

    def test_optional_report_locations_override_defaults(self):
        """A target may point to its own HTML report and summary file.

        Steps
        1. Load COVERAGE_TARGETS with html_dir and summary_file.
        Expected result: the helpers return the paths from the target.
        """
        with mock.patch.dict(os.environ, {"COVERAGE_TARGETS": json.dumps([S3_TARGET])}, clear=True):
            targets, warnings = inputs.load_coverage_targets_from_env()

        self.assertEqual(warnings, [])
        self.assertEqual(str(inputs.target_html_dir(targets[0])), "build/coverage_html_dsp")
        self.assertEqual(str(inputs.target_summary_file(targets[0])), "build/coverage-summary_dsp.txt")

    def test_non_string_optional_field_is_ignored_with_warning(self):
        """A malformed optional path does not drop the whole target.

        Steps
        1. Load COVERAGE_TARGETS where html_dir is a number.
        Expected result: the target stays valid without html_dir and a warning names the field.
        """
        raw = json.dumps([{"app": "dsp", "name": "DSP", "job_name": "dsp_unit_coverage", "html_dir": 3}])
        with mock.patch.dict(os.environ, {"COVERAGE_TARGETS": raw}, clear=True):
            targets, warnings = inputs.load_coverage_targets_from_env()

        self.assertEqual(targets[0]["job_name"], "dsp_unit_coverage")
        self.assertNotIn("html_dir", targets[0])
        self.assertEqual(warnings, ["Target #1: field html_dir must be a non-empty string. Ignored."])


class PagesLayoutTest(WorkspaceTestCase):
    def test_github_pages_uses_the_pr_branch_and_github_links(self):
        """A PR preview links to the source commit and workflow run.

        Steps
        1. Build a site with a merge ref and a source branch.
        Expected result: the isolated site uses the source branch and GitHub URLs.
        """
        workspace = make_workspace(self.base, "job")
        env = {**clean_env(), **github_env(workspace, "pages")}
        result = subprocess.run(["sh", GITHUB_SCRIPT], cwd=workspace, env=env, capture_output=True, text=True)

        self.assertEqual(result.returncode, 0, result.stderr)
        site = Path((workspace / "outputs").read_text().strip().split("=", 1)[1])
        self.assertNotEqual(site, workspace / "public")
        summary = (site / S3_TARGET["app"] / "index.html").read_text()
        self.assertIn("feature/express", summary)
        self.assertNotIn("42/merge", summary)
        self.assertIn(f"https://github.example/team/shop/commit/{SHA}", summary)
        self.assertIn(f"https://github.example/team/shop/actions/runs/{PIPELINE_ID}", summary)

    def test_github_pages_stops_before_upload_if_a_report_is_missing(self):
        """A missing report must not replace the site with an empty dashboard.

        Steps
        1. Run the Pages adapter in a workspace without reports.
        Expected result: generation fails and the action emits no site path.
        """
        env = {**clean_env(), **github_env(self.base, "pages")}
        result = subprocess.run(["sh", GITHUB_SCRIPT], cwd=self.base, env=env, capture_output=True, text=True)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HTML coverage report not found", result.stderr)
        self.assertFalse((self.base / "outputs").exists())

    def write_pages_fixture(self):
        workspace = self.base / "pages"
        html_a = workspace / "build" / "coverage_html_unit_tests_a"
        (html_a / "sub").mkdir(parents=True)
        (html_a / "index.html").write_text("<html><body>a & b</body></html>\n", encoding="utf-8")
        (html_a / "index.css").write_text("body{}\n", encoding="utf-8")
        (html_a / "sub" / "file.html").write_text("<html>file</html>\n", encoding="utf-8")
        html_b = workspace / "build" / "coverage_html_unit_tests_b"
        html_b.mkdir(parents=True)
        (html_b / "index.html").write_text("<html><body>B</body></html>\n", encoding="utf-8")
        (workspace / "build" / "coverage-summary_unit_tests_a.txt").write_text("lines 84.32%\n", encoding="utf-8")
        (workspace / "build" / "coverage-summary_unit_tests_b.txt").write_text("lines 71.00%\n", encoding="utf-8")
        return workspace

    def run_pages_twice(self, workspace):
        env = ci_env(
            branch=PAGES_BRANCH,
            CI_COMMIT_SHA="0123456789abcdef0123456789abcdef01234567",
            CI_COMMIT_SHORT_SHA="01234567",
            COVERAGE_TARGETS=PAGES_TARGETS,
        )
        first = run_indexer(workspace, env)
        second = run_indexer(workspace, {})
        return first, second

    def test_pages_match_reference_output(self):
        """Without COVERAGE_LAYOUT the GitLab Pages layout is the default.

        Steps
        1. Run two pipelines of one branch for two coverage targets, the second one with a
        changed coverage of app-a.
        Expected result: the public dashboards and cached history match, including sort controls.
        """
        workspace = self.write_pages_fixture()
        env = ci_env(branch=PAGES_BRANCH, COVERAGE_TARGETS=PAGES_TARGETS)
        env["CI_PROJECT_URL"] = "https://gitlab.example/perf/dsp"
        env["CI_PIPELINE_ID"] = "100"
        env["CI_COMMIT_SHA"] = "0123456789abcdef0123456789abcdef01234567"
        env["CI_COMMIT_SHORT_SHA"] = "01234567"

        first = run_indexer(workspace, env)
        (workspace / "build" / "coverage-summary_unit_tests_a.txt").write_text("lines 86.14%\n", encoding="utf-8")
        second = run_indexer(workspace, {**env, "CI_PIPELINE_ID": "101", "CI_PIPELINE_CREATED_AT": "2026-05-15T10:00:00+03:00"})

        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(sha256(workspace / "public" / "index.html"), "8df9f17910e7f927d1bed4ea07bc2ab7b88b9aa8ceaec8fcebaff875c4a7feb3")
        key = history.branch_key(PAGES_BRANCH)
        for app, values in (("app-a", [86.14, 84.32]), ("app-b", [71.0, 71.0])):
            site = workspace / "public" / app
            cache = workspace / ".pages-cache/indexes" / app
            for page in ("index.html", f"branches/{key}/index.html"):
                self.assertEqual((site / page).read_bytes(), (cache / page).read_bytes())
                self.assertIn('class="sortable"', (site / page).read_text())
            rows = read_index(site / "branches" / key / "index.html")["runs"]
            self.assertEqual([r["pipeline_id"] for r in rows], ["101", "100"])
            self.assertEqual([r["coverage"] for r in rows], values)
            self.assertEqual(read_index(site / "index.html")["branches"], [rows[0]])
            self.assertIn("feature/x &amp; y", (site / "index.html").read_text())
            self.assertIn("2026-05-15 07:00:00", (site / "index.html").read_text())
        self.assertFalse((workspace / ".pages-cache/manifests").exists())

    def test_pages_imports_old_cache_without_slug_and_keeps_old_report_links(self):
        workspace = self.write_pages_fixture()
        cache = workspace / ".pages-cache"
        manifest = cache / "manifests/app-a.json"
        manifest.parent.mkdir(parents=True)
        old = legacy_pages_row("app-a", PAGES_BRANCH, "100", 85)
        report = cache / "reports" / old["report_dir"] / "index.html"
        report.parent.mkdir(parents=True)
        report.write_text("original HTML")
        old["report_url"] = old.pop("report_dir") + "/index.html"
        manifest.write_text(json.dumps([old]))

        for pipeline in ("101", "102"):
            result = run_indexer(workspace, ci_env(pipeline, "master", COVERAGE_TARGETS=PAGES_TARGETS))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(manifest.exists())
            app = workspace / "public/app-a"
            link = f"branches/{history.branch_key(PAGES_BRANCH)}/index.html"
            self.assertIn(f"href='{link}'>feature/x &amp; y</a>", (app / "index.html").read_text())
            self.assertIn("href='../../feature-x-y/100/index.html'", (app / link).read_text())
            self.assertEqual((app / "feature-x-y/100/index.html").read_text(), "original HTML")
            self.assertIn("../../../feature-x-y/100/index.html", (app / link).with_name("latest").joinpath("index.html").read_text())
            shutil.rmtree(workspace / "public")

    def test_pages_uses_cached_comparison_input_across_migration(self):
        workspace = self.write_pages_fixture()
        cache = workspace / ".pages-cache"
        old = legacy_pages_row("app-a", "master", "100", 72)
        old["has_diff_input"] = True
        (cache / "manifests").mkdir(parents=True)
        (cache / "manifests/app-a.json").write_text(json.dumps([old]))
        (cache / "inputs/app-a").mkdir(parents=True)
        (cache / "inputs/app-a/100").write_text("previous input")
        tool = workspace / "compare"
        tool.write_text('#!/bin/sh\ncat "$COVERAGE_BASE_FILE" > "$COVERAGE_DIFF_DIR/index.html"\n')
        tool.chmod(0o755)
        env = ci_env("101", "master", COVERAGE_APP="app-a", COVERAGE_DIFF_SCRIPT="./compare",
                     COVERAGE_REPORT_FILE="build/coverage-summary_unit_tests_a.txt")
        result = run_indexer(workspace, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        site = workspace / "public"
        comparison = next(site.glob("app-a/branches/master-*/101-*/diff/100/index.html"))
        self.assertEqual(comparison.read_text(), "previous input")
        self.assertTrue((cache / "inputs/app-a" / f"101-{SHORT_SHA}").is_file())
        self.assertFalse(list(site.rglob("inputs")))

    def test_pages_separates_colliding_slugs_and_keeps_latest_on_late_runs_and_retries(self):
        workspace = self.write_pages_fixture()
        for pipeline, branch in (("20", "feature/foo"), ("21", "feature-foo"), ("10", "feature/foo"),
                                 ("10", "feature/foo"), ("22", "feature/</script><script>unexpected()")):
            result = run_indexer(workspace, ci_env(pipeline, branch, COVERAGE_TARGETS=PAGES_TARGETS))
            self.assertEqual(result.returncode, 0, result.stderr)
        app = workspace / "public/app-a"
        summary = (app / "index.html").read_text()
        self.assertNotIn("<script>unexpected()", summary)
        self.assertEqual(len(embedded_data(summary)["branches"]), 3)
        for key, ids in (("feature-foo-87171ad4", ["20", "10"]), ("feature-foo-e9b27ac9", ["21"])):
            self.assertIn(f"href='branches/{key}/index.html'", summary)
            root = app / "branches" / key
            rows = read_index(root / "index.html")["runs"]
            self.assertEqual([row["pipeline_id"] for row in rows], ids)
            self.assertIn(f"../{ids[0]}-{SHORT_SHA}/html/index.html", (root / "latest/index.html").read_text())

    def test_pages_and_s3_agree_on_history_and_links(self):
        pages = make_workspace(self.base, "pages")
        storage = make_workspace(self.base, "storage")
        for pipeline, branch, percent in [("1", "master", 80), ("2", BRANCH, 70),
                                          ("3", BRANCH, 74), ("4", "master", 83)]:
            for workspace, env in [(pages, ci_env(pipeline, branch, COVERAGE_TARGETS=json.dumps([S3_TARGET]))),
                                   (storage, s3_env(pipeline_id=pipeline, branch=branch))]:
                (workspace / S3_TARGET["summary_file"]).write_text(f"lines {percent}%")
                result = run_indexer(workspace, env)
                self.assertEqual(result.returncode, 0, result.stderr)
            seed_state(storage, storage)

        app = pages / "public/dsp"
        bucket = storage / "public"
        for path, field in [("index.html", "branches"), (f"branches/{BRANCH_KEY}/index.html", "runs")]:
            rows = read_index(app / path)[field]
            for row in rows:
                self.assertIn("pipeline_url", row)
                self.assertIn("commit_url", row)
                del row["pipeline_url"], row["commit_url"]
            self.assertEqual(rows, read_index(bucket / path)[field])
        self.assertIn('<td class="below-default">-9.00%</td>', (app / "index.html").read_text())
        latest = f"branches/{BRANCH_KEY}/latest/index.html"
        self.assertEqual((app / latest).read_bytes(), (bucket / latest).read_bytes())

    def test_pages_rejects_broken_cache_before_updating_it(self):
        workspace = self.write_pages_fixture()
        cache = workspace / ".pages-cache"
        manifest = cache / "manifests/app-a.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("[{")
        env = ci_env("101", "master", COVERAGE_TARGETS=PAGES_TARGETS)
        self.assertNotEqual(run_indexer(workspace, env).returncode, 0)
        self.assertEqual(manifest.read_text(), "[{")
        manifest.unlink()
        self.assertEqual(run_indexer(workspace, env).returncode, 0)
        indexes = cache / "indexes/app-a"
        summary = indexes / "index.html"
        branch = next(indexes.glob("branches/*/index.html"))
        for path, broken in ((summary, b"<html>"), (branch, b"<html>"), (branch, None)):
            original = path.read_bytes()
            if broken is None:
                path.unlink()
            else:
                path.write_bytes(broken)
            before = {p: p.read_bytes() for p in cache.rglob("*") if p.is_file()}
            result = run_indexer(workspace, dict(env, CI_PIPELINE_ID="102"))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("refusing to overwrite", result.stderr)
            self.assertEqual({p: p.read_bytes() for p in cache.rglob("*") if p.is_file()}, before)
            path.write_bytes(original)

        summary.unlink()
        result = run_indexer(workspace, dict(env, CI_PIPELINE_ID="102"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["pipeline_id"] for r in read_index(branch)["runs"]], ["102", "101"])
        self.assertEqual(read_index(summary)["branches"][0]["pipeline_id"], "102")

    def test_pages_layout_reads_the_report_from_custom_paths(self):
        """A target with html_dir and summary_file works in the GitLab Pages layout too.

        Steps
        1. Run the indexer for a target whose report lives outside build/coverage_html_<job_name>.
        Expected result: the copied report is part of the pages output.
        """
        workspace = self.base / "pages-custom"
        (workspace / "reports" / "coverage" / "html").mkdir(parents=True)
        (workspace / "reports" / "coverage" / "html" / "index.html").write_text("<html>custom report</html>\n", encoding="utf-8")
        (workspace / "reports" / "coverage" / "summary.txt").write_text("lines 42.50%\n", encoding="utf-8")
        target = {"app": "dsp", "name": "DSP", "job_name": "dsp_unit_coverage", "html_dir": "reports/coverage/html", "summary_file": "reports/coverage/summary.txt"}

        result = run_indexer(workspace, ci_env(COVERAGE_TARGETS=json.dumps([target])))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("<html>custom report</html>", (workspace / "public/dsp/branches" / BRANCH_KEY / RUN_KEY / "html/index.html").read_text(encoding="utf-8"))
        self.assertIn('"coverage": 42.5', (workspace / ".pages-cache/indexes/dsp/index.html").read_text(encoding="utf-8"))


class S3LayoutTest(WorkspaceTestCase):
    def test_missing_optional_coverage_file_keeps_the_normal_report(self):
        workspace = make_workspace(self.base, "missing-diff")
        targets = json.dumps([dict(S3_TARGET, diff_dir="missing")])
        result = run_indexer(workspace, s3_env(COVERAGE_TARGETS=targets))

        self.assertEqual(result.returncode, 0, result.stderr)
        summary = (workspace / "public/index.html").read_text()
        self.assertIn(f"{RUN_KEY}/html/index.html", summary)
        self.assertNotIn("diff-cover-", summary)

    def test_first_run_stores_only_the_report_under_the_run_key(self):
        workspace = publish_run(self.base, "first")
        public = workspace / "public"
        run_dir = public / "branches" / BRANCH_KEY / RUN_KEY

        self.assertTrue((public / "index.html").is_file())
        self.assertTrue((public / "branches" / BRANCH_KEY / "index.html").is_file())
        self.assertTrue((public / "branches" / BRANCH_KEY / "latest" / "index.html").is_file())
        self.assertEqual(list(run_dir.iterdir()), [run_dir / "html"])
        self.assertTrue((run_dir / "html" / "index.html").is_file())
        self.assertTrue((run_dir / "html" / "index.css").is_file())
        self.assertFalse((public / "manifests").exists())
        self.assertFalse((run_dir.parent / "runs").exists())

    def test_branch_index_keeps_run_metadata_without_separate_files(self):
        workspace = publish_run(self.base, "run")
        data = read_index(workspace / "public/branches" / BRANCH_KEY / "index.html")
        self.assertEqual(data["project"], PROJECT)
        self.assertEqual(data["service"], "dsp")
        record = data["runs"][0]
        self.assertEqual(record["branch"], BRANCH)
        self.assertEqual(record["branch_key"], BRANCH_KEY)
        self.assertEqual(record["pipeline_id"], PIPELINE_ID)
        self.assertEqual(record["commit_sha"], SHA)
        self.assertEqual(record["commit_short_sha"], SHORT_SHA)
        self.assertEqual(record["created_at"], "2026-05-14T15:42:48+03:00")
        self.assertEqual(record["coverage"], 84.32)
        self.assertEqual(record["run_key"], RUN_KEY)
        self.assertTrue(record["has_report"])
        self.assertFalse({"summary_path", "run_page_path", "report_path"} & record.keys())
        self.assertNotIn("pipeline_url", record)
        self.assertNotIn("commit_url", record)
        self.assertNotIn(LEAK, json.dumps(record))

    def test_branch_and_service_indexes_describe_the_run(self):
        """The service index and the branch index list the run with its raw branch name.

        Steps
        1. Run the indexer once.
        2. Read the JSON embedded in the branch and service dashboards.
        Expected result: both indexes name the raw branch and the run.
        """
        workspace = publish_run(self.base, "run")
        public = workspace / "public"

        branch = read_index(public / "branches" / BRANCH_KEY / "index.html")
        service = read_index(public / "index.html")

        self.assertEqual(branch["branch"], BRANCH)
        self.assertEqual(branch["branch_key"], BRANCH_KEY)
        self.assertEqual(len(branch["runs"]), 1)
        self.assertEqual(branch["runs"][0]["run_key"], RUN_KEY)
        self.assertEqual(branch["runs"][0]["commit_short_sha"], SHORT_SHA)
        self.assertEqual(service["project"], PROJECT)
        self.assertEqual(service["service"], "dsp")
        self.assertEqual(service["default_branch"], "master")
        self.assertEqual(len(service["branches"]), 1)
        self.assertEqual(service["branches"][0]["branch"], BRANCH)
        self.assertEqual(service["branches"][0]["run_key"], RUN_KEY)
        self.assertEqual(service["branches"][0]["coverage"], 84.32)

    def test_upload_plan_starts_with_the_run_data_and_ends_with_latest(self):
        """The upload plan is consumed line by line by scripts/publish_s3.sh.

        Steps
        1. Run the indexer once.
        2. Read .coverage-state/publish.paths.
        Expected result: 4 lines "<local path> <storage key>"; the run directory is first,
        latest/ is last, so latest never points to a report that was not uploaded.
        """
        workspace = publish_run(self.base, "run")

        lines = read_plan(workspace)

        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0], f"public/branches/{BRANCH_KEY}/{RUN_KEY}/ {SERVICE_ROOT}/branches/{BRANCH_KEY}/{RUN_KEY}/")
        self.assertEqual(lines[1], f"public/branches/{BRANCH_KEY}/index.html {SERVICE_ROOT}/branches/{BRANCH_KEY}/index.html")
        self.assertEqual(lines[2], f"public/index.html {SERVICE_ROOT}/index.html")
        self.assertEqual(lines[3], f"public/branches/{BRANCH_KEY}/latest/ {SERVICE_ROOT}/branches/{BRANCH_KEY}/latest/")

    def test_template_and_publish_script_never_delete_objects(self):
        """Publication only adds or replaces objects of its own run.

        Steps
        1. Read ci/s3-publish.gitlab-ci.yml and scripts/publish_s3.sh.
        Expected result: neither contains a delete flag or a deleting s5cmd subcommand.
        """
        template = TEMPLATE.read_text(encoding="utf-8")
        script = PUBLISH_SCRIPT.read_text(encoding="utf-8")

        self.assertNotIn("--delete", template)
        self.assertNotIn("--delete", script)
        self.assertNotIn("s5cmd sync", script)
        self.assertNotIn("s5cmd rm", script)
        self.assertNotIn(" s5 sync ", script)
        self.assertNotIn(" s5 rm ", script)

    def test_same_commit_in_another_pipeline_gets_its_own_run_directory(self):
        """run-key is <pipeline-id>-<short-sha>, so a commit run twice is stored twice.

        Steps
        1. Publish run 482991.
        2. Start workspace with its metadata and publish the same commit as pipeline 482992.
        Expected result: 482992-a1b2c3d4 exists and the branch index lists both runs,
        newest first.
        """
        first = publish_run(self.base, "first")
        second = make_workspace(self.base, "second")
        seed_state(second, first)

        result = run_indexer(second, s3_env(pipeline_id="482992"))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((second / "public" / "branches" / BRANCH_KEY / "482992-a1b2c3d4/html/index.html").is_file())
        branch = read_index(second / "public" / "branches" / BRANCH_KEY / "index.html")
        self.assertEqual([run["run_key"] for run in branch["runs"]], ["482992-a1b2c3d4", RUN_KEY])

    def test_repeated_run_of_the_same_pipeline_keeps_one_run(self):
        """A retried job of the same pipeline rewrites its own run instead of adding a copy.

        Steps
        1. Publish run 482991.
        2. Run the same pipeline again with the published metadata already in the state.
        Expected result: the branch index still lists exactly one run.
        """
        workspace = publish_run(self.base, "rerun")
        seed_state(workspace, workspace)

        result = run_indexer(workspace, s3_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        branch = read_index(workspace / "public" / "branches" / BRANCH_KEY / "index.html")
        self.assertEqual(len(branch["runs"]), 1)
        self.assertEqual(branch["runs"][0]["run_key"], RUN_KEY)

    def test_older_pipeline_does_not_take_over_latest(self):
        """An older pipeline that finishes after a newer one leaves latest/ alone.

        Steps
        1. Publish run 482992.
        2. Start a workspace with its metadata and publish pipeline 482991 of the same branch.
        Expected result: no latest page is rendered, the plan has no latest line, the branch
        page still lists both runs.
        """
        newer = publish_run(self.base, "newer", pipeline_id="482992")
        older = make_workspace(self.base, "older")
        seed_state(older, newer)

        result = run_indexer(older, s3_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((older / "public" / "branches" / BRANCH_KEY / "latest").exists())
        self.assertEqual(len(read_plan(older)), 3)
        self.assertNotIn(f"public/branches/{BRANCH_KEY}/latest/", "\n".join(read_plan(older)))
        branch = read_index(older / "public" / "branches" / BRANCH_KEY / "index.html")
        self.assertEqual([run["run_key"] for run in branch["runs"]], ["482992-a1b2c3d4", RUN_KEY])
        self.assertIn("latest/ not updated, newer run already published: 482992-a1b2c3d4", result.stdout)

    def test_latest_page_opens_the_newest_run(self):
        """The stable latest link of a branch redirects to the report of its newest run.

        Steps
        1. Publish run 482991 with 84.32%.
        2. Publish run 482992 with 86.14% knowing the first run.
        Expected result: latest/index.html redirects to 482992-a1b2c3d4 and the service
        page shows the previous value and the diff.
        """
        older = publish_run(self.base, "older")
        newer = make_workspace(self.base, "newer", lines="86.14%")
        seed_state(newer, older)

        base = "https://github.example/team/shop/actions/runs/"
        result = run_indexer(newer, s3_env(pipeline_id="482992", CI_PIPELINE_URL=base + "482992"))

        self.assertEqual(result.returncode, 0, result.stderr)
        latest = (newer / "public" / "branches" / BRANCH_KEY / "latest" / "index.html").read_text(encoding="utf-8")
        self.assertIn('content="0; url=../482992-a1b2c3d4/html/index.html"', latest)
        service_page = (newer / "public" / "index.html").read_text(encoding="utf-8")
        self.assertIn(
            f"href='branches/{BRANCH_KEY}/482992-{SHORT_SHA}/html/index.html'>86.14%</a></td>"
            "<td>84.32%</td><td>+1.82%</td>", service_page,
        )
        history = (newer / "public" / "branches" / BRANCH_KEY / "index.html").read_text(encoding="utf-8")
        for pipeline, coverage in ((PIPELINE_ID, "84.32%"), ("482992", "86.14%")):
            key = f"{pipeline}-{SHORT_SHA}"
            self.assertIn(f"href='{base}{pipeline}'>#{pipeline}</a>", history)
            self.assertNotIn(f"href='{key}/index.html'", history)
            self.assertIn(f"href='{key}/html/index.html'>{coverage}</a>", history)
        self.assertIn(f"href='{base}482992'>#482992</a>", service_page)

    def test_gitlab_pipeline_links_are_only_in_dashboard_and_history(self):
        url = f"https://gitlab.example:8443/group/subgroup/shop/-/pipelines/{PIPELINE_ID}"
        workspace = make_workspace(self.base, "pipeline")
        result = run_indexer(workspace, s3_env(CI_PIPELINE_URL=url))
        self.assertEqual(result.returncode, 0, result.stderr)
        public = workspace / "public"
        for directory in (public, public / "branches" / BRANCH_KEY):
            page = (directory / "index.html").read_text(encoding="utf-8")
            self.assertIn(f"href='{url}'>#{PIPELINE_ID}</a>", page)
            self.assertNotIn(f"{RUN_KEY}/index.html", page)
        for path in public.rglob("*.json"):
            self.assertNotIn("gitlab.example", path.read_text(encoding="utf-8"))
        self.assertNotIn("gitlab.example", result.stdout + result.stderr)

    def test_invalid_pipeline_urls_leave_the_id_as_text(self):
        for url in ("https://user:pass@gitlab.example/shop/-/pipelines/42",
                    "https://gitlab.example/shop/-/pipelines/42?token=secret",
                    "https://github.example/team/shop/actions/runs/43",
                    "javascript:alert(42)"):
            with self.subTest(url=url), mock.patch.dict(os.environ, CI_PIPELINE_URL=url):
                self.assertEqual(s3.pipeline_base_url("42"), "")

    def test_runs_of_other_branches_stay_in_the_service_index(self):
        """The service index keeps branches published by other pipelines.

        Steps
        1. Publish master as pipeline 482990 with 90.00%.
        2. Publish the feature branch as pipeline 482991 knowing the master run.
        Expected result: both branches are in the service index sorted by name and the
        service page compares the feature branch with master.
        """
        master = publish_run(self.base, "master", lines="90.00%", pipeline_id="482990", branch="master")
        feature = make_workspace(self.base, "feature")
        seed_state(feature, master)

        result = run_indexer(feature, s3_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        service = read_index(feature / "public/index.html")
        self.assertEqual([entry["branch"] for entry in service["branches"]], [BRANCH, "master"])
        self.assertEqual(service["branches"][0]["run_key"], RUN_KEY)
        self.assertEqual(service["branches"][1]["run_key"], "482990-a1b2c3d4")
        service_page = (feature / "public" / "index.html").read_text(encoding="utf-8")
        self.assertIn('<td>90.00% (#482990)</td><td class="below-default">-5.68%</td>', service_page)
        self.assertEqual(service_page.count('class="below-default"'), 1)

    def test_s3_pages_show_run_time_in_utc(self):
        public = publish_run(self.base, "run") / "public"
        branch = public / "branches" / BRANCH_KEY
        for directory in (public, branch):
            page = (directory / "index.html").read_text(encoding="utf-8")
            self.assertIn("(UTC)</th>", page)
            self.assertIn("<td>2026-05-14 12:42:48</td>", page)

    def test_pages_link_to_each_other_with_relative_paths(self):
        """Both dashboards link directly to the HTML report."""
        workspace = publish_run(self.base, "run")
        public = workspace / "public"

        service_page = (public / "index.html").read_text(encoding="utf-8")
        branch_page = (public / "branches" / BRANCH_KEY / "index.html").read_text(encoding="utf-8")

        self.assertIn(f"href='branches/{BRANCH_KEY}/index.html'>{BRANCH}</a>", service_page)
        self.assertIn(f"<td>#{PIPELINE_ID}</td>", service_page)
        self.assertIn(f"href='branches/{BRANCH_KEY}/{RUN_KEY}/html/index.html'>84.32%</a>", service_page)
        self.assertNotIn("/latest/", service_page)
        self.assertNotIn("<th>Latest</th>", service_page)
        for page in (service_page, branch_page):
            self.assertIn("<a class='coverage' href=", page)
            self.assertNotIn('class="below-default"', page)
            self.assertNotIn("<th>Report</th>", page)
            self.assertNotIn(">run page</a>", page)
        self.assertIn('href="latest/index.html">Latest report</a>', branch_page)
        self.assertIn(f"<td>#{PIPELINE_ID}</td>", branch_page)
        self.assertIn('href="../../index.html"', branch_page)
        self.assertIn(f"href='{RUN_KEY}/html/index.html'>84.32%</a>", branch_page)

    def test_merge_request_pipeline_publishes_under_the_source_branch(self):
        """COVERAGE_BRANCH names the branch when CI_COMMIT_REF_NAME is a merge request ref.

        Steps
        1. Run the indexer with CI_COMMIT_REF_NAME=refs/merge-requests/42/head and
        COVERAGE_BRANCH set to the source branch.
        Expected result: the run is stored under the key of the source branch.
        """
        workspace = publish_run(self.base, "mr", CI_COMMIT_REF_NAME="refs/merge-requests/42/head", COVERAGE_BRANCH=BRANCH)

        record = read_index(workspace / "public/branches" / BRANCH_KEY / "index.html")["runs"][0]

        self.assertEqual(record["branch"], BRANCH)
        self.assertEqual(record["branch_key"], BRANCH_KEY)

    def test_branch_name_is_escaped_in_pages(self):
        """A branch name with HTML special characters is shown as text, not markup.

        Steps
        1. Publish a branch named feature/x & y.
        2. Read the service page and the run metadata.
        Expected result: the page contains the escaped ampersand, the metadata the raw name.
        """
        workspace = publish_run(self.base, "amp", branch="feature/x & y")

        service_page = (workspace / "public" / "index.html").read_text(encoding="utf-8")
        record = embedded_data(service_page)["branches"][0]

        self.assertIn(">feature/x &amp; y</a>", service_page)
        self.assertEqual(record["branch"], "feature/x & y")

    def test_embedded_data_round_trips_a_closing_script_tag(self):
        branch = "feature/</script><script>unexpected()</script>"
        first = publish_run(self.base, "first", branch=branch)
        page = (first / "public/index.html").read_text()
        self.assertNotIn("<script>unexpected()", page)
        self.assertEqual(embedded_data(page)["branches"][0]["branch"], branch)
        second = make_workspace(self.base, "second")
        seed_state(second, first)
        result = run_indexer(second, s3_env(branch=branch, pipeline_id="482992"))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = read_index(second / "public/branches" / history.branch_key(branch) / "index.html")["runs"]
        self.assertEqual([row["branch"] for row in rows], [branch, branch])

    def test_pages_and_log_carry_no_url(self):
        """Nothing published and nothing printed names the code host or the report server.

        Steps
        1. Run the indexer with a CI_PROJECT_URL and a COVERAGE_REPORT_BASE_URL that are
        synthetic markers.
        2. Read the pages, the embedded history, the upload plan and the job log.
        Expected result: no marker in any of them, pipeline and commit shown as text, the
        log naming the pages by their storage keys.
        """
        workspace = make_workspace(self.base, "no-url")

        result = run_indexer(workspace, s3_env(COVERAGE_REPORT_BASE_URL=REPORT_BASE_URL))

        self.assertEqual(result.returncode, 0, result.stderr)
        public = workspace / "public"
        service_page = (public / "index.html").read_text(encoding="utf-8")
        branch_page = (public / "branches" / BRANCH_KEY / "index.html").read_text(encoding="utf-8")
        branch_manifest = json.dumps(embedded_data(branch_page))
        service_manifest = json.dumps(embedded_data(service_page))
        plan = "\n".join(read_plan(workspace))
        log = result.stdout + result.stderr
        self.assertNotIn(LEAK, service_page)
        self.assertNotIn(LEAK, branch_page)
        self.assertNotIn(LEAK, (public / "branches" / BRANCH_KEY / "latest/index.html").read_text())
        self.assertNotIn(LEAK, branch_manifest)
        self.assertNotIn(LEAK, service_manifest)
        self.assertNotIn(LEAK, plan)
        self.assertNotIn(LEAK, log)
        self.assertIn(f"<td>{SHORT_SHA}</td>", service_page)
        self.assertIn(f"<td>#{PIPELINE_ID}</td>", service_page)
        self.assertIn(f"<td>#{PIPELINE_ID}</td>", branch_page)
        self.assertNotIn("Coverage report page:", log)
        self.assertIn(f"Coverage HTML report:  {SERVICE_ROOT}/branches/{BRANCH_KEY}/{RUN_KEY}/html/index.html", log)
        self.assertIn(f"Coverage service page: {SERVICE_ROOT}/index.html", log)

    def test_urls_of_earlier_run_metadata_are_not_published(self):
        """Metadata of an earlier run that still carries URLs is published without them.

        Steps
        1. Download metadata of an earlier run whose records name a pipeline URL and a
        commit URL.
        2. Run the indexer.
        Expected result: the branch index, the service index and the pages carry the
        earlier run without its URLs.
        """
        legacy = legacy_manifest("482990")
        legacy["pipeline_url"] = f"{GITLAB_URL}/-/pipelines/482990"
        legacy["commit_url"] = f"{GITLAB_URL}/-/commit/{SHA}"
        workspace = make_workspace(self.base, "legacy")
        directory = workspace / ".coverage-state/manifests/runs"
        directory.mkdir(parents=True)
        legacy_path = directory / "482990-a1b2c3d4.json"
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")

        result = run_indexer(workspace, s3_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(LEAK in legacy_path.read_text(encoding="utf-8"), True)
        page = (workspace / "public" / "branches" / BRANCH_KEY / "index.html").read_text()
        self.assertIn("href='runs/482990-a1b2c3d4/html/index.html'", page)
        self.assertNotIn(LEAK, (workspace / "public" / "index.html").read_text(encoding="utf-8"))
        self.assertNotIn(LEAK, (workspace / "public" / "branches" / BRANCH_KEY / "index.html").read_text(encoding="utf-8"))

    def test_summary_only_run_has_no_links_to_missing_html(self):
        workspace = make_workspace(self.base, "no-html")
        shutil.rmtree(workspace / S3_TARGET["html_dir"])
        result = run_indexer(workspace, s3_env())
        self.assertEqual(result.returncode, 0, result.stderr)
        public = workspace / "public"
        branch = public / "branches" / BRANCH_KEY
        self.assertFalse((branch / RUN_KEY).exists())
        self.assertFalse(read_index(branch / "index.html")["runs"][0]["has_report"])
        self.assertNotIn(RUN_KEY, "\n".join(read_plan(workspace)))
        self.assertNotIn("Coverage HTML report:", result.stdout)
        for page in [public, branch, branch / "latest"]:
            html = (page / "index.html").read_text()
            self.assertIn("84.32%", html)
            self.assertNotIn("html/index.html", html)
            self.assertNotIn("Latest report", html)
            self.assertNotIn("Open coverage report", html)

    def test_diff_without_full_html_still_uploads_before_the_indexes(self):
        previous = publish_run(self.base, "previous", pipeline_id="482990")
        workspace = make_workspace(self.base, "diff-only")
        seed_state(workspace, previous)
        shutil.rmtree(workspace / S3_TARGET["html_dir"])
        diff = workspace / "comparisons/482990"
        diff.mkdir(parents=True)
        (diff / "index.html").write_text("comparison")
        targets = json.dumps([dict(S3_TARGET, diff_dir="comparisons")])
        result = run_indexer(workspace, s3_env(COVERAGE_TARGETS=targets))
        self.assertEqual(result.returncode, 0, result.stderr)
        run = f"branches/{BRANCH_KEY}/{RUN_KEY}"
        self.assertEqual(read_plan(workspace)[0], f"public/{run}/ {SERVICE_ROOT}/{run}/")
        self.assertTrue((workspace / "public" / run / "diff/482990/index.html").is_file())
        self.assertIn(f"{run}/diff/482990/index.html", (workspace / "public/index.html").read_text())

    def test_summary_without_lines_percent_fails_the_job(self):
        """A summary file in another format fails instead of publishing a run without coverage.

        Steps
        1. Run the indexer with a gcovr TOTAL line instead of "lines NN%".
        Expected result: exit code 1 and an error naming the summary file.
        """
        workspace = make_workspace(self.base, "bad-summary", lines="TOTAL 10 5 50%")

        result = run_indexer(workspace, s3_env())

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: cannot read the total line coverage from build/coverage-summary_dsp.txt", result.stderr)

    def test_several_targets_are_rejected(self):
        """The s3 layout publishes one service per job.

        Steps
        1. Run the indexer with two coverage targets.
        Expected result: exit code 1 and an error about the number of targets.
        """
        workspace = make_workspace(self.base, "two-targets")
        env = s3_env(COVERAGE_TARGETS=json.dumps([S3_TARGET, {**S3_TARGET, "app": "other"}]))

        result = run_indexer(workspace, env)

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: the s3 layout publishes exactly one coverage target per job, got 2", result.stderr)


class PublishScriptTest(WorkspaceTestCase):
    def test_github_rejects_invalid_destination_or_missing_s3_inputs_before_publish(self):
        for destination, bucket, config, error in [
            ("other", BUCKET, self.S3CFG, "destination must be pages or s3"),
            ("s3", "", self.S3CFG, "bucket is required"),
            ("s3", BUCKET, "", "s3cfg is required"),
        ]:
            with self.subTest(destination=destination, error=error):
                env = self.publish_env(COVERAGE_BUCKET=bucket)
                env.update(github_env(self.workspace, destination))
                result = subprocess.run(["sh", GITHUB_SCRIPT], cwd=self.workspace, env=env, input=config,
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertNotIn(LEAK, result.stdout + result.stderr)
                self.assertFalse(self.log.exists())

    def test_github_s3_removes_credentials_even_when_upload_fails(self):
        """The GitHub adapter limits the s3cfg file to the lifetime of the publisher.

        Steps
        1. Run the adapter against a storage stub that rejects the listing.
        Expected result: the job fails without exposing or retaining the credentials.
        """
        env = self.publish_env(S5CMD_STUB_FAIL_LS="1")
        env.update(github_env(self.workspace, "s3"))
        result = subprocess.run(["sh", GITHUB_SCRIPT], cwd=self.workspace, env=env, input=self.S3CFG,
                                capture_output=True, text=True)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot list", result.stderr)
        self.assertNotIn(LEAK, result.stdout + result.stderr)
        self.assertNotIn("abc=def/ghi=", result.stdout + result.stderr)
        self.assertEqual(list(self.workspace.glob("coverage-s3cfg.*")), [])

    S5CMD_FLAGS = f"--endpoint-url https://{STORAGE_HOST}"
    INDEX_CALL = f"{S5CMD_FLAGS} cat s3://{BUCKET}/{SERVICE_ROOT}/index.html"
    BRANCH_LIST = f"{S5CMD_FLAGS} --json ls s3://{BUCKET}/{SERVICE_ROOT}/branches/"
    RUNS_URL = f"s3://{BUCKET}/{SERVICE_ROOT}/manifests/runs"
    PLAN_LINE = "Coverage publish: upload plan is written to "
    # The keys of the synthetic s3cfg: a secret with "=", the endpoint and the region.
    S3CFG = (
        "access_key = TESTKEY123\nsecret_key = abc=def/ghi=\n"
        f"host_base = {STORAGE_HOST}\nuse_https = True\nbucket_location = {REGION}\n"
    )

    def setUp(self):
        super().setUp()
        self.workspace = make_workspace(self.base, "job")
        self.bucket = self.base / "bucket"
        self.log = self.base / "s5cmd.log"
        self.stub_env = self.base / "stub-env"
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "s5cmd").write_text(S5CMD_STUB, encoding="utf-8")
        (bin_dir / "s5cmd").chmod(0o755)
        self.s3cfg = self.base / "s3cfg"
        self.s3cfg.write_text(self.S3CFG, encoding="utf-8")

    def publish_env(self, **extra):
        env = {
            **clean_env(),
            **ci_env(),
            "PATH": f"{self.base / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.base / "home"),
            "S5CMD_STUB_LOG": str(self.log),
            "S5CMD_STUB_ENV": str(self.stub_env),
            "S5CMD_STUB_BUCKET": str(self.bucket),
            "COVERAGE_BUCKET": BUCKET,
            "COVERAGE_LAYOUT": "s3",
            "COVERAGE_SERVICE": "dsp",
            "COVERAGE_S3_PREFIX": "coverage",
            "COVERAGE_INDEXER_DIR": str(REPO_ROOT),
            "COVERAGE_S3CFG": str(self.s3cfg),
            "COVERAGE_TARGETS": json.dumps([S3_TARGET]),
        }
        env.update(extra)
        return env

    def run_publish(self, env):
        return subprocess.run(["sh", str(PUBLISH_SCRIPT)], cwd=self.workspace, env=env, capture_output=True, text=True, check=False)

    def s5cmd_calls(self):
        return self.log.read_text(encoding="utf-8").splitlines()

    def upload_calls(self):
        return [call for call in self.s5cmd_calls() if call.startswith(f"{self.S5CMD_FLAGS} cp --sp public/")]

    def plan_path(self, result):
        lines = [line for line in result.stdout.splitlines() if line.startswith(self.PLAN_LINE)]
        self.assertEqual(len(lines), 1, result.stdout)
        return Path(lines[0][len(self.PLAN_LINE):])

    def put_legacy_run(self, pipeline_id):
        row = legacy_manifest(pipeline_id)
        objects = self.bucket / SERVICE_ROOT / "manifests" / "runs"
        objects.mkdir(parents=True)
        (self.bucket / SERVICE_ROOT / "index.html").write_text('<table id="summary-table"></table></body></html>')
        (objects / f"{row['run_key']}.json").write_text(json.dumps(row))

    def test_previous_runs_are_downloaded_before_indexing(self):
        """publish_s3.sh reads the metadata of earlier runs and hands it to the indexer.

        Steps
        1. Store a legacy run in the fake bucket.
        2. Run publish_s3.sh.
        Expected result: s5cmd downloads manifests/runs/ during migration, the indexer sees the old
        run.
        """
        self.put_legacy_run("482990")

        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Downloaded legacy history", result.stdout)
        self.assertEqual(self.s5cmd_calls()[0], self.INDEX_CALL)
        self.assertEqual(self.s5cmd_calls()[2], f"{self.S5CMD_FLAGS} cp --sp {self.RUNS_URL}/* {self.plan_path(result).parent}/manifests/runs/")
        self.assertTrue((self.plan_path(result).parent / "manifests" / "runs" / "482990-a1b2c3d4.json").is_file())
        branch = read_index(self.workspace / "public" / "branches" / BRANCH_KEY / "index.html")
        self.assertEqual([run["run_key"] for run in branch["runs"]], [RUN_KEY, "482990-a1b2c3d4"])

    def test_first_run_is_recognized_by_the_listing_message(self):
        """An empty prefix is reported by s5cmd with exit code 1 and "no object found".

        Steps
        1. Run publish_s3.sh against an empty fake bucket.
        Expected result: the message is recognized as first run, nothing is downloaded
        and the uploads of a 4 line plan follow.
        """
        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.s5cmd_calls()[1], self.BRANCH_LIST)
        self.assertFalse(any("/manifests/" in call for call in self.s5cmd_calls()))
        self.assertIn("No previous run metadata", result.stdout)
        self.assertEqual(len(read_lines(self.plan_path(result))), 4)
        self.assertEqual(len(self.upload_calls()), 4)

    def test_job_log_names_neither_bucket_nor_endpoint(self):
        """A successful job prints what it does without the bucket, the endpoint or the keys.

        Steps
        1. Run publish_s3.sh while every line s5cmd prints names the bucket.
        2. Read the output of the job and the upload plan.
        Expected result: exit code 0, the output names the operation and "ok" for every
        upload, and no marker of the bucket, the endpoint or the keys is in the output, in
        the plan or in a file of the state directory.
        """
        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout + result.stderr
        self.assertNotIn("failed", output)
        self.assertIn(f"Upload {SERVICE_ROOT}/branches/{BRANCH_KEY}/{RUN_KEY}/: ok", output)
        self.assertIn("Upload finished.", output)
        self.assertNotIn(LEAK, output)
        self.assertNotIn("TESTKEY123", output)
        self.assertNotIn("abc=def/ghi=", output)
        self.assertNotIn(LEAK, self.plan_path(result).read_text(encoding="utf-8"))
        self.assertEqual(sorted(path.name for path in self.plan_path(result).parent.iterdir()), ["publish.paths"])
        self.assertEqual(len(self.upload_calls()), 4)

    def test_failed_listing_stops_the_job_before_anything_is_published(self):
        """A failed listing is not mistaken for the first run, and the message stays unseen.

        Steps
        1. Run publish_s3.sh while the listing fails with an API error.
        Expected result: exit code 1, the log names the failed listing with the exit code
        and the stop of the job, no marker and no key, no download, no upload and no plan,
        so the published history and latest stay untouched.
        """
        result = self.run_publish(self.publish_env(S5CMD_STUB_FAIL_LS="1"))

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: cannot list branches, s5cmd exit code 1", result.stderr)
        self.assertNotIn(LEAK, result.stdout)
        self.assertNotIn(LEAK, result.stderr)
        self.assertNotIn("TESTKEY123", result.stderr)
        self.assertNotIn("abc=def/ghi=", result.stderr)
        self.assertEqual(self.s5cmd_calls(), [self.INDEX_CALL, self.BRANCH_LIST])
        self.assertNotIn(self.PLAN_LINE, result.stdout)
        self.assertFalse((self.workspace / "public").exists())

    def test_keys_and_a_foreign_url_in_an_s5cmd_error_never_reach_the_job_log(self):
        """The job log shows the operation and the exit code of s5cmd, never its output.

        Steps
        1. Check that the test double of s5cmd really prints the access key, the secret key
        and a foreign address in its error text.
        2. Run publish_s3.sh while that error is the answer to the listing.
        Expected result: exit code 1, the log names the failed listing with the exit code,
        and none of the three values is in stdout or in stderr.
        """
        stub_env = self.publish_env(S5CMD_STUB_FAIL_LS="1", AWS_ACCESS_KEY_ID="TESTKEY123", AWS_SECRET_ACCESS_KEY="abc=def/ghi=")
        stub = subprocess.run(
            [str(self.base / "bin" / "s5cmd"), "--endpoint-url", f"https://{STORAGE_HOST}", "ls", f"{self.RUNS_URL}/"],
            cwd=self.workspace, env=stub_env, capture_output=True, text=True, check=False,
        )
        self.assertIn("TESTKEY123", stub.stderr)
        self.assertIn("abc=def/ghi=", stub.stderr)
        self.assertIn(FOREIGN_URL, stub.stderr)

        result = self.run_publish(self.publish_env(S5CMD_STUB_FAIL_LS="1"))

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: cannot list branches, s5cmd exit code 1", result.stderr)
        self.assertNotIn("TESTKEY123", result.stdout)
        self.assertNotIn("TESTKEY123", result.stderr)
        self.assertNotIn("abc=def/ghi=", result.stdout)
        self.assertNotIn("abc=def/ghi=", result.stderr)
        self.assertNotIn(FOREIGN_URL, result.stdout)
        self.assertNotIn(FOREIGN_URL, result.stderr)

    def test_failed_download_stops_the_job_before_anything_is_published(self):
        """A refused download of the earlier metadata stops the job before the indexer runs.

        Steps
        1. Store a legacy run in the fake bucket.
        2. Run publish_s3.sh while the download fails with an API error.
        Expected result: exit code 1, the log names the failed download with the exit code,
        no marker and no key, no plan and no upload.
        """
        self.put_legacy_run("482990")

        result = self.run_publish(self.publish_env(S5CMD_STUB_FAIL_DOWNLOAD="1"))

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: cannot download legacy history, s5cmd exit code 1", result.stderr)
        self.assertNotIn(LEAK, result.stdout)
        self.assertNotIn(LEAK, result.stderr)
        self.assertNotIn("TESTKEY123", result.stderr)
        self.assertNotIn("abc=def/ghi=", result.stderr)
        self.assertNotIn(self.PLAN_LINE, result.stdout)
        self.assertEqual(self.upload_calls(), [])

    def test_s3cfg_keys_map_to_aws_credentials_without_leaking(self):
        """The s3cfg File variable is converted to the credentials and endpoint s5cmd needs.

        Steps
        1. Run publish_s3.sh with an s3cfg whose secret key contains "=".
        Expected result: s5cmd sees the complete key of 12 characters, the region from
        bucket_location and the endpoint from host_base; the key values never appear in
        output or logs.
        """
        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stub_env.read_text(encoding="utf-8").strip(), f"access_len=10 secret_len=12 region={REGION}")
        self.assertEqual(self.s5cmd_calls()[0], self.INDEX_CALL)
        written = result.stdout + result.stderr + self.log.read_text(encoding="utf-8")
        self.assertNotIn("TESTKEY123", written)
        self.assertNotIn("abc=def/ghi=", written)

    def test_region_comes_from_coverage_s3_region(self):
        """COVERAGE_S3_REGION overrides the region of the s3cfg file.

        Steps
        1. Run publish_s3.sh with COVERAGE_S3_REGION.
        Expected result: s5cmd runs with this region in AWS_REGION.
        """
        result = self.run_publish(self.publish_env(COVERAGE_S3_REGION=OTHER_REGION))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"region={OTHER_REGION}", self.stub_env.read_text(encoding="utf-8"))

    def test_region_is_left_to_s5cmd_when_no_source_names_it(self):
        """Without COVERAGE_S3_REGION and bucket_location the script names no region.

        Steps
        1. Run publish_s3.sh with an s3cfg without bucket_location.
        Expected result: s5cmd runs with an empty AWS_REGION and asks the storage itself.
        """
        self.s3cfg.write_text(
            f"access_key = TESTKEY123\nsecret_key = abc=def/ghi=\nhost_base = {STORAGE_HOST}\nuse_https = True\n",
            encoding="utf-8",
        )

        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stub_env.read_text(encoding="utf-8").strip(), "access_len=10 secret_len=12 region=")

    def test_missing_s3cfg_fails_before_any_storage_call(self):
        """publish_s3.sh refuses to run without credentials.

        Steps
        1. Run publish_s3.sh with an empty COVERAGE_S3CFG.
        Expected result: exit code 1, an error about COVERAGE_S3CFG, no s5cmd call, no plan.
        """
        result = self.run_publish(self.publish_env(COVERAGE_S3CFG=""))

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: COVERAGE_S3CFG is not set", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertNotIn(self.PLAN_LINE, result.stdout)

    def test_missing_bucket_fails_before_any_storage_call(self):
        """publish_s3.sh refuses to run without the bucket variable.

        Steps
        1. Run publish_s3.sh with an empty COVERAGE_BUCKET.
        Expected result: exit code 1, an error naming the variable, no s5cmd call.
        """
        result = self.run_publish(self.publish_env(COVERAGE_BUCKET=""))

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: COVERAGE_BUCKET is not set", result.stderr)
        self.assertFalse(self.log.exists())

    def test_uploads_follow_the_plan_and_latest_goes_last(self):
        """The plan is uploaded line by line with cp only.

        Steps
        1. Run publish_s3.sh.
        2. Read the s5cmd calls that upload workspace paths.
        Expected result: one cp per plan line in the same order, the run directory first and
        latest/ last, no sync and no rm.
        """
        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        uploads = self.upload_calls()
        self.assertEqual(len(uploads), 4)
        self.assertEqual(uploads[0], f"{self.S5CMD_FLAGS} cp --sp public/branches/{BRANCH_KEY}/{RUN_KEY}/ s3://{BUCKET}/{SERVICE_ROOT}/branches/{BRANCH_KEY}/{RUN_KEY}/")
        self.assertEqual(uploads[1], f"{self.S5CMD_FLAGS} cp --sp public/branches/{BRANCH_KEY}/index.html s3://{BUCKET}/{SERVICE_ROOT}/branches/{BRANCH_KEY}/index.html")
        self.assertEqual(uploads[2], f"{self.S5CMD_FLAGS} cp --sp public/index.html s3://{BUCKET}/{SERVICE_ROOT}/index.html")
        self.assertEqual(uploads[3], f"{self.S5CMD_FLAGS} cp --sp public/branches/{BRANCH_KEY}/latest/ s3://{BUCKET}/{SERVICE_ROOT}/branches/{BRANCH_KEY}/latest/")
        self.assertEqual([call for call in self.s5cmd_calls() if " sync " in call or " rm " in call], [])

    def test_failed_upload_stops_the_job_before_latest(self):
        """latest/ is uploaded only after the run itself reached the storage.

        Steps
        1. Run publish_s3.sh while the upload of the branch index fails.
        Expected result: exit code 1, the log names the failed upload with the exit code,
        no marker, no key and no foreign address, only the run directory was uploaded
        before, no upload of the service dashboard or latest/.
        """
        result = self.run_publish(self.publish_env(S5CMD_STUB_FAIL_UPLOAD_OF=f"public/branches/{BRANCH_KEY}/index.html"))

        self.assertEqual(result.returncode, 1)
        self.assertIn(f"Upload {SERVICE_ROOT}/branches/{BRANCH_KEY}/index.html: failed, s5cmd exit code 1", result.stderr)
        self.assertIn("ERROR: the upload failed, nothing after this plan line is published", result.stderr)
        self.assertNotIn(LEAK, result.stdout)
        self.assertNotIn(LEAK, result.stderr)
        self.assertNotIn("TESTKEY123", result.stderr)
        self.assertNotIn("abc=def/ghi=", result.stderr)
        self.assertNotIn(FOREIGN_URL, result.stderr)
        self.assertEqual(len(self.upload_calls()), 2)
        self.assertTrue(self.upload_calls()[0].startswith(f"{self.S5CMD_FLAGS} cp --sp public/branches/{BRANCH_KEY}/{RUN_KEY}/ s3://{BUCKET}/"))
        self.assertEqual(self.upload_calls()[1], f"{self.S5CMD_FLAGS} cp --sp public/branches/{BRANCH_KEY}/index.html s3://{BUCKET}/{SERVICE_ROOT}/branches/{BRANCH_KEY}/index.html")
        self.assertEqual([call for call in self.s5cmd_calls() if "/latest/" in call], [])

    def test_state_is_kept_outside_of_the_workspace(self):
        """The job keeps its state in a fresh temporary directory, not in the workspace.

        Steps
        1. Run publish_s3.sh.
        Expected result: the plan lives outside the job workspace and the workspace has no
        state directory, so files of a previous job are never read and nothing in the
        workspace is deleted.
        """
        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.plan_path(result).is_relative_to(self.workspace))
        self.assertFalse((self.workspace / ".coverage-state").exists())

    def test_state_left_by_a_previous_job_in_the_workspace_is_ignored(self):
        """Files of another job in the workspace do not change the result.

        Steps
        1. Leave metadata of a newer run of the same branch and an old plan in the workspace.
        2. Run publish_s3.sh.
        Expected result: the stale files are still there and unused, the plan is written
        from scratch with latest/ at the end and the branch index knows this run only.
        """
        newer = publish_run(self.base, "newer", pipeline_id="999999")
        seed_state(self.workspace, newer)
        (self.workspace / ".coverage-state" / "publish.paths").write_text("stale/ stale\n", encoding="utf-8")

        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(read_index(self.workspace / ".coverage-state/index.html")["branches"][0]["pipeline_id"], "999999")
        self.assertEqual(read_lines(self.plan_path(result))[-1], f"public/branches/{BRANCH_KEY}/latest/ {SERVICE_ROOT}/branches/{BRANCH_KEY}/latest/")
        branch = read_index(self.workspace / "public" / "branches" / BRANCH_KEY / "index.html")
        self.assertEqual([run["run_key"] for run in branch["runs"]], [RUN_KEY])

    def test_storage_path_includes_parent_groups_for_reads_and_writes(self):
        project = f"team/backend/{PROJECT}"
        result = self.run_publish(self.publish_env(CI_PROJECT_PATH=project))

        self.assertEqual(result.returncode, 0, result.stderr)
        root = f"s3://{BUCKET}/coverage/{project}/dsp/"
        self.assertEqual(self.s5cmd_calls()[0], f"{self.S5CMD_FLAGS} cat {root}index.html")
        self.assertEqual(len(self.upload_calls()), 4)
        for operation in self.s5cmd_calls():
            self.assertIn(root, operation)
        self.assertEqual(read_index(self.workspace / "public/index.html")["project"], project)

    def test_storage_path_falls_back_to_name_without_ci_project_path(self):
        result = self.run_publish(self.publish_env())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.s5cmd_calls()[1], self.BRANCH_LIST)
        self.assertEqual(read_lines(self.plan_path(result))[0], f"public/branches/{BRANCH_KEY}/{RUN_KEY}/ {SERVICE_ROOT}/branches/{BRANCH_KEY}/{RUN_KEY}/")
        self.assertEqual(len(self.upload_calls()), 4)

    def test_storage_path_follows_coverage_project_when_the_job_sets_it(self):
        """COVERAGE_PROJECT replaces the project segment of the storage path.

        Steps
        1. Run publish_s3.sh with COVERAGE_PROJECT=perf.
        Expected result: exit code 0, s5cmd lists the branches of coverage/perf/dsp/ and the
        run directory and latest/ are uploaded under coverage/perf/dsp/ too.
        """
        result = self.run_publish(self.publish_env(CI_PROJECT_PATH=f"team/{PROJECT}", COVERAGE_PROJECT="perf"))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.s5cmd_calls()[1], f"{self.S5CMD_FLAGS} --json ls s3://{BUCKET}/coverage/perf/dsp/branches/")
        self.assertEqual(self.upload_calls()[0], f"{self.S5CMD_FLAGS} cp --sp public/branches/{BRANCH_KEY}/{RUN_KEY}/ s3://{BUCKET}/coverage/perf/dsp/branches/{BRANCH_KEY}/{RUN_KEY}/")
        self.assertEqual(self.upload_calls()[-1], f"{self.S5CMD_FLAGS} cp --sp public/branches/{BRANCH_KEY}/latest/ s3://{BUCKET}/coverage/perf/dsp/branches/{BRANCH_KEY}/latest/")


class ComponentImageTest(WorkspaceTestCase):
    def test_components_default_to_the_matching_image_and_allow_overrides(self):
        for name in ("pages", "s3"):
            template = (REPO_ROOT / "templates" / f"{name}.yml").read_text()
            with self.subTest(component=name):
                self.assertIn("component: [sha]", template)
                self.assertIn("default: registry.gitlab.com/aleksandr-kotlyar/coverage-history:$COVERAGE_HISTORY_SHA", template)
                self.assertIn("COVERAGE_HISTORY_SHA: $[[ component.sha ]]", template)
                self.assertIn("image: $[[ inputs.image ]]", template)

    def test_publishers_do_not_download_code_or_require_api_credentials(self):
        for path in (TEMPLATE, REPO_ROOT / "templates/pages.yml", REPO_ROOT / "templates/s3.yml"):
            for value in ("indexer-project", "COVERAGE_INDEXER_REF", "CI_JOB_TOKEN", "CI_API_V4_URL", "curl"):
                self.assertNotIn(value, path.read_text(), path)

    def test_pages_uses_installed_command_and_isolates_the_site(self):
        template = (REPO_ROOT / "templates/pages.yml").read_text()
        script = template.split("  script:\n    - |\n")[1].split("  pages:\n")[0]
        workspace = make_workspace(self.base, "job")
        (workspace / "public").mkdir()
        (workspace / "public/unrelated").touch()
        (self.base / "coverage-pages-indexer").symlink_to(INDEXER)
        env = {**clean_env(), **ci_env(branch="refs/merge-requests/1/head"),
               "PATH": f"{self.base}:{os.environ['PATH']}", "CI_MERGE_REQUEST_SOURCE_BRANCH_NAME": BRANCH,
               "COVERAGE_LAYOUT": "pages", "COVERAGE_TARGETS": json.dumps([S3_TARGET])}
        result = subprocess.run(["sh", "-c", script], cwd=workspace, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        site = workspace / ".coverage-site"
        self.assertIn(BRANCH, (site / "dsp/index.html").read_text())
        self.assertFalse((site / "unrelated").exists())
        self.assertTrue((workspace / "public/unrelated").exists())

    def test_s3_bundled_script_checks_credentials_before_publishing(self):
        script = TEMPLATE.read_text().split("  script:\n    - ")[1]
        env = {**clean_env(), "COVERAGE_INDEXER_DIR": str(REPO_ROOT)}
        result = subprocess.run(["sh", "-c", script], cwd=self.base, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "ERROR: COVERAGE_BUCKET is not set")
        self.assertFalse((self.base / "public").exists())


if __name__ == "__main__":
    unittest.main()
