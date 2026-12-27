"""Full LCOV reports and comparisons with local Git history and a stand-in for genhtml."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_indexer import ci_env, run_indexer, SHORT_SHA
from history import branch_key


class GenhtmlTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.tool = self.root / "genhtml"
        self.tool.write_text("""#!/bin/sh
set -eu
if [ "$2" = --title ]; then
    test "$4" = -o
    test -z "${AWS_SECRET_ACCESS_KEY:-}"
    cp "$1" "$5/index.html"
    echo css > "$5/style.css"
    exit 0
fi
test "$2" = --baseline-file
test "$6" = -o
cat "$3" "$1" > "$7/index.html"
if [ "$#" -gt 7 ]; then
    test "$8" = --diff-file
    test -s "$9"
    cat "$9" >> "$7/index.html"
fi
""")
        self.tool.chmod(0o755)
        self.report = self.root / "artifact"

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self, source):
        (self.root / "code.py").write_text(source)
        self.git("add", "code.py")
        self.git("-c", "commit.gpgSign=false", "commit", "-qm", "test")
        return self.git("rev-parse", "HEAD")

    def publish(self, pipeline, branch, sha, hits, **extra):
        self.report.write_text(f"TN:{pipeline}\nSF:code.py\nDA:1,{hits}\nend_of_record\n")
        env = ci_env(str(pipeline), branch, COVERAGE_APP="app", COVERAGE_REPORT_FILE="artifact",
                     PATH=f"{self.root}:{os.environ['PATH']}", **extra)
        env["CI_COMMIT_SHA"] = sha
        result = run_indexer(self.root, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.root / f"public/app/branches/{branch_key(branch)}/{pipeline}-{SHORT_SHA}/diff"

    def test_first_lcov_report_is_clickable_on_pages_and_s3(self):
        sha = self.commit("x = 1\n")
        for layout in ("pages", "s3"):
            with self.subTest(layout=layout):
                self.publish(1, "master", sha, 1, COVERAGE_LAYOUT=layout,
                             COVERAGE_SERVICE="unit", AWS_SECRET_ACCESS_KEY="private")
                site = self.root / ("public/app" if layout == "pages" else "public")
                page = (site / "index.html").read_text()
                link = page.split("class='coverage' href='")[1].split("'")[0]
                self.assertEqual((site / link).read_text(), self.report.read_text())
                self.assertTrue((site / link).with_name("style.css").is_file())
                self.assertNotIn("/diff/", page)

    def test_supplied_html_wins_and_comparisons_still_run(self):
        sha = self.commit("x = 1\n")
        self.publish(1, "master", sha, 0)
        (self.root / "custom").mkdir()
        (self.root / "custom/index.html").write_text("original")
        diff = self.publish(2, "master", sha, 1, COVERAGE_HTML_DIR="custom")
        self.assertEqual((diff.parent / "html/index.html").read_text(), "original")
        self.assertTrue((diff / "1/index.html").is_file())

    def test_selects_both_baselines_and_omits_empty_patch(self):
        self.publish(1, "master", self.commit("x = 1\n"), 0)
        sha = self.commit("x = 2\n")
        self.publish(2, "topic", sha, 0)
        diff = self.publish(3, "topic", sha, 1)
        previous = (diff / "2/index.html").read_text()
        master = (diff / "1/index.html").read_text()
        self.assertTrue(previous.startswith("TN:2\n"))
        self.assertTrue(previous.endswith(self.report.read_text()))
        self.assertTrue(master.startswith("TN:1\n"))
        self.assertIn("--- code.py\n+++ code.py", master)
        self.assertIn("+x = 2", master)

    def test_missing_commit_and_failed_tool_leave_numeric_deltas(self):
        self.publish(1, "master", "a" * 40, 0)
        sha = self.commit("x = 1\n")
        self.assertFalse(self.publish(2, "topic", sha, 0).exists())
        self.tool.write_text('#!/bin/sh\necho partial > "${7:-$5}/index.html"\nexit 1\n')
        diff = self.publish(3, "topic", sha, 1)
        self.assertFalse(diff.exists())
        self.assertFalse((diff.parent / "html/index.html").exists())
        page = (self.root / "public/app/index.html").read_text()
        self.assertIn("+100.00%", page)
        self.assertNotIn("/diff/", page)

    def test_custom_script_overrides_genhtml(self):
        sha = self.commit("x = 1\n")
        self.publish(1, "master", sha, 0)
        tool = self.root / "custom"
        tool.write_text('#!/bin/sh\necho custom > "$COVERAGE_DIFF_DIR/index.html"\n')
        tool.chmod(0o755)
        diff = self.publish(2, "topic", sha, 1, COVERAGE_DIFF_SCRIPT="./custom")
        self.assertEqual((diff / "1/index.html").read_text(), "custom\n")

    def test_no_genhtml_keeps_only_metrics(self):
        self.tool.unlink()
        (self.root / "git").symlink_to(shutil.which("git"))
        env = ci_env(COVERAGE_APP="app", COVERAGE_REPORT_FILE="artifact", PATH=str(self.root))
        self.report.write_text("SF:code.py\nDA:1,1\nend_of_record\n")
        result = run_indexer(self.root, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / ".pages-cache/inputs").exists())
        self.assertIn("100.00%", (self.root / "public/app/index.html").read_text())

    def test_untracked_files_are_not_embedded_in_html(self):
        sha = self.commit("x = 1\n")
        self.publish(1, "master", sha, 0)
        self.git("rm", "--cached", "code.py")
        diff = self.publish(2, "topic", sha, 1)
        self.assertFalse(diff.exists())
        self.assertFalse((diff.parent / "html/index.html").exists())
