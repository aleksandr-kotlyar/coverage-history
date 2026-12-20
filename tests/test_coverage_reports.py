"""Line totals from native coverage artifacts, independent of file extension."""

import json
import tempfile
import unittest
from pathlib import Path

from test_indexer import ci_env, read_json, run_indexer, s3_env
from line_coverage import parse_lines_percent


class CoverageReportsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "artifact"

    def read(self, report):
        self.path.write_text(report if isinstance(report, str) else json.dumps(report), encoding="utf-8")
        return parse_lines_percent(self.path)

    def test_lcov_combines_test_cases_and_weights_by_lines(self):
        self.assertEqual(self.read(
            "TN:first\nSF:a.c\nDA:1,0\nDA:2,2,checksum\nLF:2\nLH:1\nend_of_record\n"
            "TN:second\nSF:a.c\nDA:1,1\nDA:2,0\nend_of_record\n"
            "SF:b.c\nLF:8\nLH:5\nBRF:20\nBRH:0\nend_of_record\n"
        ), 70)

    def test_cobertura_prefers_counts_to_rounded_rate(self):
        self.assertEqual(self.read('<coverage lines-valid="3" lines-covered="2" line-rate="0.67"/>'), 66.67)
        self.assertEqual(self.read('<coverage line-rate="0.125" branch-rate="1"/>'), 12.5)

    def test_jacoco_uses_only_top_level_line_counter(self):
        self.assertEqual(self.read(
            '<!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd">'
            '<report><package><counter type="LINE" covered="1" missed="0"/></package>'
            '<counter type="BRANCH" covered="8" missed="0"/>'
            '<counter type="LINE" covered="3" missed="1"/></report>'
        ), 75)

    def test_json_uses_line_counts(self):
        reports = [
            {"totals": {"covered_lines": 2, "num_statements": 3, "percent_covered": 40}},
            {"total": {"lines": {"total": 3, "covered": 2, "pct": 66.66}}},
            {"line_total": 3, "line_covered": 2, "line_percent": 66.7},
            {"gcovr/format_version": "0.15", "files": [{"lines": [
                {"count": 2}, {"count": 0}, {"count": 1}, {"count": 1, "gcovr/excluded": True},
            ]}]},
            {"type": "llvm.coverage.json.export", "data": [
                {"totals": {"lines": {"count": 1, "covered": 1}}},
                {"totals": {"lines": {"count": 2, "covered": 1}}},
            ]},
            {"summary": {"coveredlines": 2, "coverablelines": 3, "totallines": 19}},
        ]
        for report in reports:
            with self.subTest(report=report):
                self.assertEqual(self.read(report), 66.67)

    def test_istanbul_counts_multiple_statements_on_one_line_once(self):
        statements = {str(i): {"start": {"line": line}} for i, line in enumerate([1, 1, 2])}
        data = {"app.js": {"statementMap": statements, "s": {"0": 0, "1": 1, "2": 0}}}
        self.assertEqual(self.read(data), 50)

    def test_reportgenerator_xml_counts_coverable_lines(self):
        self.assertEqual(self.read(
            "<CoverageReport><Summary><Coveredlines>1</Coveredlines><Coverablelines>4</Coverablelines>"
            "<Totallines>9</Totallines></Summary></CoverageReport>"
        ), 25)

    def test_invalid_or_empty_inputs_do_not_produce_fake_coverage(self):
        for report in ("", "lines NaN%", "lines -1%", "lines 101%", "<coverage", "{",
                       "<coverage line-rate='3'/>", "<report/>", "SF:a\nDA:1,1\n",
                       {"line_total": 2, "line_covered": 3}, {"line_total": 0, "line_covered": 0},
                       {"totals": {"covered_lines": -1, "num_statements": 5}}, {"branches": 1}):
            with self.subTest(report=report):
                self.assertIsNone(self.read(report))
        self.assertEqual(self.read("lines 0%"), 0)
        self.assertEqual(self.read({"line_covered": 0, "line_total": 2}), 0)

    def test_pages_accept_multiple_formats_without_html_or_manual_summary(self):
        self.path.write_text("SF:a\nLF:8\nLH:5\nend_of_record\n")
        (self.root / "another").write_text('<coverage line-rate="0.25"/>')
        targets = [
            dict(app="a", name="A", job_name="one", diff_input="artifact"),
            dict(app="b", name="B", job_name="two", summary_file="another", diff_input="artifact"),
        ]
        result = run_indexer(self.root, ci_env(COVERAGE_TARGETS=json.dumps(targets)))
        self.assertEqual(result.returncode, 0, result.stderr)
        for app, percent in (("a", "62.50%"), ("b", "25.00%")):
            page = (self.root / f"public/{app}/index.html").read_text()
            self.assertIn(f"<td>{percent}</td>", page)

    def test_s3_reads_diff_input_and_keeps_legacy_summary_priority(self):
        self.path.write_text('{"totals":{"covered_lines":6,"num_statements":7}}')
        target = dict(app="shop", name="Shop", job_name="unit", diff_input="artifact")
        env = s3_env(COVERAGE_TARGETS=json.dumps([target]))
        for expected in (85.71, 0):
            result = run_indexer(self.root, env)
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = read_json(self.root / "public/manifests/index.json")
            self.assertEqual(manifest["branches"][0]["coverage"], expected)
            if expected:
                (self.root / "build").mkdir()
                (self.root / "build/coverage-summary_unit.txt").write_text("lines 0%")
