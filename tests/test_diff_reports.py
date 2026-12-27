"""Navigation to producer-owned HTML on Pages and S3."""

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from test_indexer import seed_state, legacy_pages_row, SHORT_SHA, S3_TARGET, ci_env, run_indexer, s3_env, write_report


class ReportLinksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.diffs = self.root / "comparisons"

    def publish(self, layout, pipeline, branch, coverage, html=True, script=None):
        target = dict(S3_TARGET, diff_dir="comparisons")
        if script:
            target["diff_input"] = "run.info"
            (self.root / "run.info").write_text(f"data-{pipeline}")
        shutil.rmtree(self.root / "build", ignore_errors=True)
        write_report(self.root, f"{coverage}%")
        if not html:
            shutil.rmtree(self.root / target["html_dir"])
        env = s3_env if layout == "s3" else ci_env
        result = run_indexer(self.root, env(
            pipeline_id=str(pipeline), branch=branch, COVERAGE_TARGETS=json.dumps([target]),
            COVERAGE_DIFF_SCRIPT=script or "", COVERAGE_PROJECT="sample-project",
        ))
        self.assertEqual(result.returncode, 0, result.stderr)
        site = self.root / "public"
        if layout == "s3":
            seed_state(self.root, self.root)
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

        report = self.diffs / "4/index.html"
        report.parent.mkdir()
        report.write_text("against 4")
        self.publish(layout, 5, "topic", 80)
        summary = (site / "index.html").read_text()
        topic = next(row for row in summary.split("</tr>") if ">topic</a>" in row)
        links = re.findall(r'href="([^"]+/diff/(\d+)/index.html)"', topic)
        self.assertEqual([base for _, base in links], ["4"])
        self.assertIn(">-15.00%</a>", topic)
        self.assertEqual((site / links[0][0]).read_text(), "against 4")

    def test_s3_reports(self):
        self.compare("s3")

    def test_pages_reports(self):
        self.compare("pages")

    def test_tool_receives_two_exact_inputs_and_ci_context(self):
        tool = self.root / "compare"
        tool.write_text("""#!/bin/sh
set -eu
test "$(cat "$COVERAGE_CURRENT_FILE")" = "data-$COVERAGE_PIPELINE_ID"
test "$(cat "$COVERAGE_BASE_FILE")" = "data-$COVERAGE_BASE_PIPELINE_ID"
echo "$COVERAGE_PROJECT $COVERAGE_APP $COVERAGE_BRANCH $COVERAGE_BASE_BRANCH" > "$COVERAGE_DIFF_DIR/index.html"
""")
        tool.chmod(0o755)
        branch = "feature/a & b"
        self.publish("pages", 1, "master", 90, script=tool)
        self.publish("pages", 2, branch, 70, script=tool)
        site = self.publish("pages", 3, branch, 80, script=tool)
        for pipeline, base in ((1, "master"), (2, branch)):
            path = next(site.glob(f"branches/feature-a-b-*/3-{SHORT_SHA}/diff/{pipeline}/index.html"))
            self.assertEqual(path.read_text().strip(), f"sample-project dsp {branch} {base}")
        self.assertFalse(any(b"data-3" in p.read_bytes() for p in site.rglob("*") if p.is_file()))

    def test_prebuilt_wins_and_failed_script_cannot_publish_partial_html(self):
        self.publish("pages", 1, "master", 90, script="./missing")
        self.publish("pages", 2, "topic", 70, script="./missing")
        page = self.diffs / "1/index.html"
        page.parent.mkdir(parents=True)
        page.write_text("prebuilt")
        tool = self.root / "compare"
        tool.write_text('#!/bin/sh\necho partial > "$COVERAGE_DIFF_DIR/index.html"\nexit 1\n')
        tool.chmod(0o755)
        site = self.publish("pages", 3, "topic", 80, script=tool)
        run = next(site.glob(f"branches/topic-*/3-{SHORT_SHA}"))
        self.assertEqual((run / "diff/1/index.html").read_text(), "prebuilt")
        self.assertFalse((run / "diff/2").exists())
        self.assertIn("<td>+10.00%</td>", (site / "index.html").read_text())

    def test_pages_link_each_percentage_to_its_own_run(self):
        self.publish("pages", 2, "topic", 70)
        site = self.publish("pages", 3, "topic", 80)
        summary = (site / "index.html").read_text()
        branch = next(site.glob("branches/topic-*/index.html"))
        history = branch.read_text()
        self.assertIn(f"href='branches/{branch.parent.name}/3-{SHORT_SHA}/html/index.html'>80.00%</a>", summary)
        self.assertIn(f"href='3-{SHORT_SHA}/html/index.html'>80.00%</a>", history)
        self.assertIn(f"href='2-{SHORT_SHA}/html/index.html'>70.00%</a>", history)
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
        next(self.root.glob(".pages-cache/reports/dsp/branches/topic-*/2-*/diff/1/index.html")).unlink()
        self.publish("pages", 3, "other", 60)
        summary = (site / "index.html").read_text()
        self.assertIn('<td class="below-default">-10.00%</td>', summary)
        self.assertNotIn(f"2-{SHORT_SHA}/diff/", summary)

    def test_incomplete_comparison_stays_plain(self):
        self.publish("s3", 1, "topic", 70)
        (self.diffs / "1").mkdir(parents=True)
        site = self.publish("s3", 2, "topic", 80)
        page = (site / "index.html").read_text()
        self.assertIn("<td>+10.00%</td>", page)
        self.assertNotIn("/diff/", page)

    def test_existing_pages_comparisons_survive_upgrade(self):
        cache = self.root / ".pages-cache"
        manifest = cache / "manifests/dsp.json"
        manifest.parent.mkdir(parents=True)
        rows = [legacy_pages_row("dsp", "master", "1", 90), legacy_pages_row("dsp", "topic", "2", 80)]
        for row in rows:
            report = cache / "reports" / row["report_dir"]
            report.mkdir(parents=True)
            (report / "index.html").write_text("original")
        sha = rows[0]["commit"]
        rows[1]["diff_bases"] = [sha]
        manifest.write_text(json.dumps(rows))
        old = f"diff-cover-{sha}.html"
        (cache / "reports/dsp/topic/2" / old).write_text("legacy")
        site = self.publish("pages", 3, "other", 60)
        self.assertIn(f"topic/2/{old}", (site / "index.html").read_text())
        self.assertEqual((site / "topic/2" / old).read_text(), "legacy")
