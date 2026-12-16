import unittest

import history


class HistoryTest(unittest.TestCase):
    def test_previous_run_belongs_to_the_same_branch(self):
        """A late publication fills a gap in history without taking over the latest run.

        Steps
        1. Publish pipeline 10 before 9, with another branch in between.
        Expected result: pipeline 10 compares with 9 and the original metadata stays intact.
        """
        rows = [
            {"branch": "topic", "pipeline_id": "10", "coverage": 75},
            {"branch": "main", "pipeline_id": "11", "coverage": 90},
            {"branch": "topic", "pipeline_id": "9", "coverage": 80},
        ]
        latest = history.latest_runs(history.branch_histories(rows))

        self.assertEqual(latest, [dict(rows[0], prev=80, diff=-5), dict(rows[1], prev=None, diff=None)])
        self.assertTrue(all("prev" not in row and "diff" not in row for row in rows))

    def test_zero_coverage_is_a_valid_baseline(self):
        """Unknown coverage sorts last and has no delta.

        Steps
        1. Compare tied branches and a missing measurement with a zero baseline.
        Expected result: ties sort by name and only measured branches have a delta.
        """
        rows = [
            {"branch": "unknown", "coverage": None},
            {"branch": "main", "coverage": 0},
            {"branch": "b", "coverage": 70},
            {"branch": "a", "coverage": 70},
        ]
        default, comparisons = history.compare_with_default(rows, "main")

        self.assertEqual(default, rows[1])
        self.assertEqual([(r["branch"], diff) for r, diff in comparisons],
                         [("a", 70), ("b", 70), ("main", 0), ("unknown", None)])
