"""Theme controls and native HTML reports in both published layouts."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_indexer import S3_TARGET, ci_env, run_indexer, s3_env, write_report


class ThemeTest(unittest.TestCase):
    def test_published_reports_and_diffs_follow_the_dashboard(self):
        for layout in ("pages", "s3"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as root:
                self.check_layout(Path(root), layout)

    def check_layout(self, root, layout):
        target = dict(S3_TARGET, diff_dir="comparisons")
        write_report(root)
        source = root / target["html_dir"]
        original = (b'<HTML><HEAD><!-- <body> -->\r\n<meta charset="latin1">'
                    b'<script>const text = "</head>";</script><title>caf\xe9</title>'
                    b'</HEAD><BODY><a href="src/code.htm#L4">code</a></BODY></HTML>')
        (source / "index.html").write_bytes(original)
        (source / "src").mkdir()
        detail = source / "src/code.htm"
        detail.write_bytes(b'<body><pre id="L4">return 0;</pre></body>')
        detail.chmod(0o444)
        diff = root / "comparisons/10/index.html"
        diff.parent.mkdir(parents=True)
        diff.write_bytes(b"<head></head><body>diff</body>")
        site = root / "public"
        env = s3_env if layout == "s3" else ci_env
        for pipeline in ("10", "11"):
            result = run_indexer(root, env(pipeline_id=pipeline, branch="main",
                                           COVERAGE_TARGETS=json.dumps([target])))
            self.assertEqual(result.returncode, 0, result.stderr)
            if layout == "s3":
                shutil.copytree(site / "manifests/runs", root / ".coverage-state/manifests/runs",
                                dirs_exist_ok=True)

        dashboards = [site / "index.html"]
        if layout == "pages":
            site = site / target["app"]
            dashboards.append(site / "index.html")
            run = reports = site / "main/11"
            cached = root / ".pages-cache/reports" / target["app"] / "main/10/index.html"
            self.assertEqual(cached.read_bytes(), original)
            self.assertIn(b"data-coverage-report", (site / "main/10/index.html").read_bytes())
        else:
            run = next(site.glob("branches/*/runs/11-*"))
            reports = run / "html"
            dashboards.append(run / "index.html")
        dashboards.append(next(site.glob("branches/*/index.html")))
        for dashboard in dashboards:
            page = dashboard.read_text()
            self.assertIn('data-theme="light"', page)
            self.assertIn('data-theme="dark"', page)
            self.assertIn("prefers-color-scheme", page)
            self.assertIn("coverage-history.theme", page)
        for report in (reports / "index.html", reports / "src/code.htm", run / "diff/10/index.html"):
            data = report.read_bytes()
            self.assertEqual(data.count(b"<script data-coverage-report>"), 1)
            self.assertIn(b"pointer-events: none", data)
            self.assertIn(b"coverage-history.theme", data)
        published = (reports / "index.html").read_bytes()
        before, after = original.split(b"</HEAD>")
        self.assertTrue(published.startswith(before))
        self.assertTrue(published.endswith(b"</HEAD>" + after))
        self.assertEqual((source / "index.html").read_bytes(), original)
        self.assertEqual((reports / "index.css").read_bytes(), (source / "index.css").read_bytes())
        self.assertEqual(diff.read_bytes(), b"<head></head><body>diff</body>")
