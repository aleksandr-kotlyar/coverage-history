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


@unittest.skipUnless(shutil.which("git"), "requires git")
class DiffWorkspace(unittest.TestCase):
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

    def publish(self, layout, pipeline, branch, coverage, **overrides):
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
        env.update(overrides)
        subprocess.run([sys.executable, INDEXER], env=env, cwd=self.root, check=True, stdout=subprocess.DEVNULL)
        if layout == "s3":
            shutil.copytree(self.root / "public/manifests/runs", self.root / ".coverage-state/manifests/runs",
                            dirs_exist_ok=True)
        return sha


class WithoutDiffCoverTest(DiffWorkspace):
    def check_layout(self, layout):
        # Keep Git and the LCOV file available, even when the runner has diff-cover installed.
        tools = self.root / "bin"
        tools.mkdir()
        (tools / "git").symlink_to(shutil.which("git"))
        for pipeline, branch, coverage in [(1, "main", 90), (2, "topic", 70), (3, "topic", 80)]:
            self.publish(layout, pipeline, branch, coverage, PATH=str(tools),
                         CI_PIPELINE_URL=f"https://gitlab.example/shop/-/pipelines/{pipeline}")

        root = self.root / ("public/shop" if layout == "pages" else "public")
        summary = (root / "index.html").read_text()
        branch = next(root.glob("branches/topic*/index.html")).read_text()
        self.assertIn(">topic</a>", summary)
        self.assertRegex(summary, r'<td(?: class="below-default")?>-10\.00%</td>')
        for page in (summary, branch):
            self.assertIn("<td>+10.00%</td>", page)
            self.assertNotIn("diff-cover-", page)
            self.assertIn("https://gitlab.example/shop/-/pipelines/3", page)
            self.assertNotIn("<th>Report</th>", page)
            self.assertIn(">80.00%</a>", page)
        if layout == "pages":
            self.assertIn("href='../shop/topic/3/index.html'>80.00%</a>", summary)
            self.assertIn("href='../../../shop/topic/3/index.html'>80.00%</a>", branch)
            self.assertIn("href='../../../shop/topic/2/index.html'>70.00%</a>", branch)
        self.assertFalse(list(root.rglob("diff-cover-*.html")))

    def test_s3_without_diff_cover(self):
        self.check_layout("s3")

    def test_pages_without_diff_cover(self):
        self.check_layout("pages")


@unittest.skipUnless(shutil.which("diff-cover"), "requires diff-cover")
class DiffReportsTest(DiffWorkspace):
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
                path = page.parent / link
                report = path.read_text()
                percent = 0 if base == prev else 50
                self.assertRegex(report, rf"<strong>{percent}(?:\.0)?%</strong>")
                self.assertIn(f'diff-cover-{base}.html" title="{base}" aria-current="page"', report)
                self.assertIn("vs previous #2", report)
                self.assertIn("vs main #1", report)
                self.assertIn('href="#file-0-L3" class="bad"', report)
                self.assertIn('class="row miss" id="file-0-L3"', report)
                self.assertEqual('class="row hit" id="file-0-L2"' in report, base == main)
                links_back = re.findall(r'<a href="([^"]+)"', report.split("</nav>")[0])
                self.assertEqual([(path.parent / href).resolve() for href in links_back],
                                 [(root / "index.html").resolve(), branch.resolve()])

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

    def test_multiple_files_have_distinct_anchors_and_escaped_code(self):
        main = self.publish("s3", 1, "main", 90)
        (self.root / "a&b.py").write_text('name = "<script>"\nnext = 2\n')
        self.git("add", "a&b.py")
        with (self.root / "lcov.info").open("a") as summary:
            summary.write("SF:a&b.py\nDA:1,1\nDA:2,0\nend_of_record\n")
        self.publish("s3", 2, "topic", 70)
        report = next((self.root / "public").rglob(f"diff-cover-{main}.html")).read_text()
        self.assertIn("a&amp;b.py", report)
        self.assertIn("&lt;script&gt;", report)
        self.assertIn('class="row miss" id="file-0-L2"', report)
        self.assertIn('class="row hit" id="file-1-L2"', report)
        self.assertIn("Fully covered", report)
        self.assertNotIn("vs previous", report)

    def test_unavailable_baseline_does_not_break_other_comparisons(self):
        self.publish("s3", 1, "main", 90)
        prev = self.publish("s3", 2, "topic", 70)
        manifest = next((self.root / ".coverage-state/manifests/runs").glob("1-*.json"))
        record = json.loads(manifest.read_text())
        record["commit_sha"] = "f" * 40
        manifest.write_text(json.dumps(record))
        self.publish("s3", 3, "topic", 80)
        summary = (self.root / "public/index.html").read_text()
        self.assertIn(f"diff-cover-{prev}.html", summary)
        self.assertNotIn(f"diff-cover-{record['commit_sha']}.html", summary)
        report = next((self.root / "public").rglob(f"diff-cover-{prev}.html")).read_text()
        self.assertNotIn("vs main", report)
