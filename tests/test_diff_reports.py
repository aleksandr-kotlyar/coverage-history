"""Exercise the optional CLI with local commits and synthetic coverage."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INDEXER = Path(__file__).resolve().parents[1] / "indexer.py"


@unittest.skipUnless(shutil.which("diff-cover") and shutil.which("git"), "requires diff-cover and git")
class DiffReportsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q")
        (self.root / "html").mkdir()
        (self.root / "html/index.html").write_text("Report")
        (self.root / "lcov.info").write_text("SF:shop.py\nDA:1,1\nDA:2,1\nDA:3,0\nend_of_record\n")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgSign=false", *args],
            cwd=self.root, text=True,
        ).strip()

    def publish(self, layout, pipeline, branch, coverage):
        (self.root / "shop.py").write_text("".join(f"x = {i}\n" for i in range(pipeline)))
        self.git("add", "shop.py")
        self.git("commit", "-qm", str(pipeline))
        sha = self.git("rev-parse", "HEAD")
        (self.root / "summary.txt").write_text(f"lines {coverage}%")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CI_", "COVERAGE_"))}
        env.update(CI_COMMIT_SHA=sha, CI_PIPELINE_ID=str(pipeline), CI_DEFAULT_BRANCH="main",
                   COVERAGE_LAYOUT=layout, COVERAGE_PROJECT="shop", COVERAGE_SERVICE="unit",
                   COVERAGE_BRANCH=branch, COVERAGE_TARGETS=json.dumps([{
                       "app": "shop", "name": "Shop", "job_name": "unit", "html_dir": "html",
                       "summary_file": "summary.txt", "diff_cover_file": "lcov.info",
                   }]))
        subprocess.run([sys.executable, INDEXER], env=env, cwd=self.root, check=True, stdout=subprocess.DEVNULL)
        if layout == "s3":
            shutil.copytree(self.root / "public/manifests/runs", self.root / ".coverage-state/manifests/runs",
                            dirs_exist_ok=True)
        return sha

    def check_layout(self, layout):
        main = self.publish(layout, 1, "main", 90)
        prev = self.publish(layout, 2, "topic", 70)
        self.publish(layout, 3, "topic", 80)
        root = self.root / ("public/shop" if layout == "pages" else "public")
        branch = next(root.glob("branches/topic*/index.html"))
        for page, bases in ((root / "index.html", [prev, main]), (branch, [prev])):
            links = re.findall(r'href="([^"]*diff-cover-[^"]+\.html)"', page.read_text())
            self.assertEqual([Path(link).name for link in links], [f"diff-cover-{sha}.html" for sha in bases])
            for link, base in zip(links, bases):
                report = (page.parent / link).read_text()
                percent = 0 if base == prev else 50
                self.assertRegex(report, rf"<b>Coverage</b>: {percent}(?:\.0)?%")

        self.publish(layout, 4, "main", 95)
        summary = (root / "index.html").read_text()
        topic = next(row for row in summary.split("</tr>") if ">topic</a>" in row)
        self.assertNotIn(f"diff-cover-{main}.html", topic)
        self.assertIn(f"diff-cover-{prev}.html", topic)
        self.assertIn(">-15.00%</td>", topic)

    def test_s3_reports(self):
        self.check_layout("s3")

    def test_pages_reports(self):
        self.check_layout("pages")

    def test_unavailable_baseline_does_not_break_other_comparisons(self):
        self.publish("s3", 1, "main", 90)
        manifest = next((self.root / ".coverage-state/manifests/runs").glob("*.json"))
        record = json.loads(manifest.read_text())
        record["commit_sha"] = "f" * 40
        manifest.write_text(json.dumps(record))
        prev = self.publish("s3", 2, "topic", 70)
        self.publish("s3", 3, "topic", 80)
        summary = (self.root / "public/index.html").read_text()
        self.assertIn(f"diff-cover-{prev}.html", summary)
        self.assertNotIn(f"diff-cover-{record['commit_sha']}.html", summary)
