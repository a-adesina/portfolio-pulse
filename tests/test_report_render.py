"""
Tests: markdown status report
=============================
The markdown report is built in CI beside the dashboard. It must mark counts
that are lower bounds, the same as the dashboard does.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import generate_report
import pulse_core


def _gh(repo, **kw):
    base = dict(repo=repo, default_branch="main", last_commit_date="2026-11-20T00:00:00Z",
                days_since_last_commit=5, stale=False, ci_status="success", open_issues=3,
                tickets_opened_recent=2, tickets_closed_recent=2, prs_merged_last_30d=4)
    base.update(kw)
    return base


def _report(*records):
    rows = pulse_core.build_rows({r["repo"]: r for r in records}, {}, include_budget=False)
    return generate_report.render_markdown(rows, pulse_core.interpret_portfolio(rows), "2026-11-29 16:42")


class ReportMarkingTests(unittest.TestCase):
    def test_capped_ticket_counts_are_marked_in_the_table(self):
        out = _report(_gh("a/a", tickets_opened_recent=45, tickets_closed_recent=14, tickets_capped=True))
        self.assertIn("≥45 opened / ≥14 closed", out)

    def test_exact_ticket_counts_are_not_marked(self):
        out = _report(_gh("a/a", tickets_opened_recent=12, tickets_closed_recent=12, tickets_capped=False))
        self.assertIn("| 12 opened / 12 closed |", out)
        self.assertNotIn("≥", out)

    def test_unknown_flag_is_not_marked(self):
        self.assertNotIn("≥", _report(_gh("a/a")))

    def test_capped_position_and_headline_draw_no_growth_claim(self):
        out = _report(_gh("a/a", tickets_opened_recent=60, tickets_closed_recent=1, tickets_capped=True))
        self.assertNotIn("grew", out)
        self.assertIn("could not be determined", out)


if __name__ == "__main__":
    unittest.main()
