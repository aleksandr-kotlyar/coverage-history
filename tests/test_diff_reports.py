"""Navigation to producer-owned HTML on Pages and S3."""

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from test_indexer import S3_TARGET, ci_env, run_indexer, s3_env, write_report


class ReportLinksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.diffs = self.root / "comparisons"

    def publish(self, layout, pipeline, branch, coverage, html=True):
        target = dict(S3_TARGET, diff_dir="comparisons")
        shutil.rmtree(self.root / "build", ignore_errors=True)
        write_report(self.root, f"{coverage}%")
        if not html:
            shutil.rmtree(self.root / target["html_dir"])
        env = s3_env if layout == "s3" else ci_env
        result = run_indexer(self.root, env(pipeline_id=str(pipeline), branch=branch,
                                             COVERAGE_TARGETS=json.dumps([target])))
        self.assertEqual(result.returncode, 0, result.stderr)
        site = self.root / "public"
        if layout == "s3":
            shutil.copytree(site / "manifests/runs", self.root / ".coverage-state/manifests/runs",
                            dirs_exist_ok=True)
            return site
        return site / target["app"]

    def compare(self, layout):
        # Even two runs of the same commit can have different test results.
        self.publish(layout, 1, "master", 90)
        self.publish(layout, 2, "topic", 70)
        for base in ("1", "2", "999"):
            report = self.diffs / base
            report.mkdir(parents=True)
            (report / "index.html").write_text(f"against {base}")
            (report / "style.css").write_text("body{}")
        site = self.publish(layout, 3, "topic", 80)
        branch = next(site.glob("branches/topic*/index.html"))
        for page, bases in ((site / "index.html", ["2", "1"]), (branch, ["2"])):
            text = page.read_text()
            self.assertNotIn("<th>Report</th>", text)
            self.assertIn(">80.00%</a>", text)
            links = re.findall(r'href="([^"]+/diff/(\d+)/index.html)"', text)
            self.assertEqual([base for _, base in links], bases)
            for href, base in links:
                report = page.parent / href
                self.assertEqual(report.read_text(), f"against {base}")
                self.assertTrue(report.with_name("style.css").is_file())
        self.assertFalse(list(site.rglob("diff/999")))
        self.publish(layout, 4, "master", 95)
        summary = (site / "index.html").read_text()
        topic = next(row for row in summary.split("</tr>") if ">topic</a>" in row)
        self.assertNotIn("/diff/1/", topic)
        self.assertIn("/diff/2/", topic)
        self.assertIn(">-15.00%</td>", topic)

    def test_s3_reports(self):
        self.compare("s3")

    def test_pages_reports(self):
        self.compare("pages")

    def test_pages_link_each_percentage_to_its_own_run(self):
        self.publish("pages", 2, "topic", 70)
        site = self.publish("pages", 3, "topic", 80)
        summary = (site / "index.html").read_text()
        history = (site / "branches/topic/index.html").read_text()
        self.assertIn("href='../dsp/topic/3/index.html'>80.00%</a>", summary)
        self.assertIn("href='../../../dsp/topic/3/index.html'>80.00%</a>", history)
        self.assertIn("href='../../../dsp/topic/2/index.html'>70.00%</a>", history)
        self.assertIn("<td>+10.00%</td>", summary)

    def test_comparison_without_full_report_and_missing_cached_page(self):
        self.publish("pages", 1, "master", 90)
        report = self.diffs / "1"
        report.mkdir(parents=True)
        (report / "index.html").write_text("against master")
        site = self.publish("pages", 2, "topic", 80, html=False)
        summary = (site / "index.html").read_text()
        self.assertIn("<td>80.00%</td>", summary)
        self.assertIn('/diff/1/index.html"', summary)
        (self.root / ".pages-cache/reports/dsp/topic/2/diff/1/index.html").unlink()
        self.publish("pages", 3, "other", 60)
        summary = (site / "index.html").read_text()
        self.assertIn("<td>-10.00%</td>", summary)
        self.assertNotIn("topic/2/diff/", summary)

    def test_incomplete_comparison_stays_plain(self):
        self.publish("s3", 1, "topic", 70)
        (self.diffs / "1").mkdir(parents=True)
        site = self.publish("s3", 2, "topic", 80)
        page = (site / "index.html").read_text()
        self.assertIn("<td>+10.00%</td>", page)
        self.assertNotIn("/diff/", page)

    def test_existing_pages_comparisons_survive_upgrade(self):
        self.publish("pages", 1, "master", 90)
        site = self.publish("pages", 2, "topic", 80)
        cache = self.root / ".pages-cache"
        manifest = cache / "manifests/dsp.json"
        rows = json.loads(manifest.read_text())
        sha = rows[0]["commit"]
        rows[1]["diff_bases"] = [sha]
        manifest.write_text(json.dumps(rows))
        old = f"diff-cover-{sha}.html"
        (cache / "reports/dsp/topic/2" / old).write_text("legacy")
        self.publish("pages", 3, "other", 60)
        self.assertIn(f"topic/2/{old}", (site / "index.html").read_text())
        self.assertEqual((site / "topic/2" / old).read_text(), "legacy")
