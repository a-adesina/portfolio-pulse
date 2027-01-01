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


class NoPhantomBudgetTests(unittest.TestCase):
    """INCIDENT_LOG.md U. The trial deployment tracked one repository but
    shipped the demo's budget_data.csv (five other repositories). The report
    joined the file, so status_report.md said "Of 6 tracked projects" and
    gave invented spend positions for five repositories nobody tracked,
    while the dashboard correctly showed one. The report now takes the same
    delivery-only path as the dashboard."""

    DEMO_BUDGET = (
        "repo,planned_budget_usd,spent_to_date_usd,notes\n"
        "demo/one,85000,71000,REPRESENTATIVE DATA - demo only\n"
        "demo/two,60000,61500,REPRESENTATIVE DATA - demo only\n"
        "demo/three,40000,39000,REPRESENTATIVE DATA - demo only\n"
    )

    def _report_for(self, records, budget_csv):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as base:
            with open(os.path.join(base, "pull_results.json"), "w") as f:
                json.dump(records, f)
            if budget_csv is not None:
                with open(os.path.join(base, "budget_data.csv"), "w") as f:
                    f.write(budget_csv)
            return generate_report.build_report(base, generated_at="2027-01-01 00:00")

    def test_budget_file_naming_other_repos_adds_no_projects(self):
        out = self._report_for([_gh("a/tracked")], self.DEMO_BUDGET)
        self.assertIn("Of 1 tracked project", out)
        for phantom in ("demo/one", "demo/two", "demo/three"):
            self.assertNotIn(phantom, out)

    def test_no_spend_or_budget_figures_without_a_budget_feed(self):
        out = self._report_for([_gh("a/tracked")], self.DEMO_BUDGET)
        self.assertNotIn("$", out)
        self.assertNotIn("Aggregate spend", out)
        self.assertNotIn("| Budget |", out)
        self.assertNotIn("representative", out.lower())
        self.assertIn("No spend or budget figures are shown", out)
        self.assertIn("| Project | Code health | Tickets (30d) |\n|---|---|---|", out)

    def test_even_a_budget_file_naming_the_tracked_repo_is_not_joined(self):
        csv_text = self.DEMO_BUDGET + "a/tracked,1000,5000,REPRESENTATIVE DATA - demo only\n"
        out = self._report_for([_gh("a/tracked")], csv_text)
        self.assertNotIn("OVER", out)
        self.assertNotIn("spend", out.lower().replace("no spend or budget figures", ""))

    def test_missing_pull_results_returns_none(self):
        import tempfile
        with tempfile.TemporaryDirectory() as base:
            self.assertIsNone(generate_report.build_report(base))

    def test_rows_that_do_track_budget_keep_the_column_and_the_note(self):
        rows = pulse_core.build_rows({"a/a": _gh("a/a")}, {"a/a": {"planned": 100, "spent": 150}})
        out = generate_report.render_markdown(rows, pulse_core.interpret_portfolio(rows), "2027-01-01 00:00")
        self.assertIn("| Project | Code health | Tickets (30d) | Budget |", out)
        self.assertIn("Budget data is representative", out)
        self.assertIn("OVER", out)
