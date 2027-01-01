"""
Tests: the output consistency check
====================================
INCIDENT_LOG.md U: a run succeeded and published a report that named
projects nobody tracks, with invented spend. check_outputs.py reads the
published report and dashboard and compares them with pull_results.json.
These tests build the outputs with the project's own renderers, including the
old behaviour that caused U, and pin what the check says about each.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_outputs
import generate_dashboard
import generate_report
import pulse_core
import pulse_health

NOW = datetime(2026, 11, 27, 12, 0, 0, tzinfo=timezone.utc)


def _gh(repo, **kw):
    base = dict(repo=repo, default_branch="main", last_commit_date="2026-11-20T00:00:00Z",
                days_since_last_commit=5, stale=False, ci_status="success", open_issues=3,
                tickets_opened_recent=2, tickets_closed_recent=2, prs_merged_last_30d=4)
    base.update(kw)
    return base


def _dashboard(rows):
    health = pulse_health.summarize([], NOW, {})
    return generate_dashboard.render_dashboard(
        rows, pulse_core.interpret_portfolio(rows), pulse_core.derive_decisions(rows),
        health, "2026-11-27 12:00", "Demo scope note.")


def _report(rows):
    return generate_report.render_markdown(rows, pulse_core.interpret_portfolio(rows), "2026-11-27 12:00")


class _Outputs(unittest.TestCase):
    """A temp directory holding a pull and the outputs rendered from it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(text)

    def publish(self, records, report_rows=None, dashboard_rows=None):
        """Write pull_results.json and render both outputs. report_rows and
        dashboard_rows default to the honest rows for the pull."""
        self.write("pull_results.json", json.dumps(records))
        honest = pulse_core.build_rows({r["repo"]: r for r in records}, {}, include_budget=False)
        self.write("status_report.md", _report(report_rows or honest))
        self.write("dashboard.html", _dashboard(dashboard_rows or honest))


class HonestOutputsPassTests(_Outputs):
    def test_one_repo_passes(self):
        self.publish([_gh("a/a")])
        self.assertEqual(check_outputs.check_outputs(self.dir), [])

    def test_several_repos_pass(self):
        self.publish([_gh("a/a"), _gh("b/b", ci_status="failure"), _gh("c/c", stale=True, days_since_last_commit=40)])
        self.assertEqual(check_outputs.check_outputs(self.dir), [])

    def test_capped_counts_and_unknown_ci_still_pass(self):
        self.publish([_gh("a/a", tickets_opened_recent=45, tickets_closed_recent=14, tickets_capped=True),
                      _gh("b/b", ci_status="no_ci_configured")])
        self.assertEqual(check_outputs.check_outputs(self.dir), [])

    def test_main_returns_zero_and_says_ok(self):
        self.publish([_gh("a/a")])
        with mock.patch("builtins.print") as p:
            self.assertEqual(check_outputs.main(self.dir), 0)
        self.assertIn("OK", p.call_args[0][0])


class ReplayOfIncidentUTests(_Outputs):
    """The exact failure: one tracked repo, a budget file naming five demo repos,
    the report built the old way (joined to the budget file)."""

    def setUp(self):
        super().setUp()
        records = [_gh("a/a")]
        budget = os.path.join(self.dir, "budget.csv")
        with open(budget, "w") as f:
            f.write("repo,planned_budget_usd,spent_to_date_usd,notes\n"
                    + "".join(f"demo/{n},{50000 + n * 1000},{40000 + n * 9000},REPRESENTATIVE DATA - demo only\n"
                              for n in range(1, 6)))
        self.write("pull_results.json", json.dumps(records))
        self.pull = os.path.join(self.dir, "pull_results.json")
        self.phantom_rows = pulse_core.load_and_merge(self.pull, budget)
        self.honest_rows = pulse_core.load_and_merge(self.pull)
        self.write("status_report.md", _report(self.phantom_rows))
        self.write("dashboard.html", _dashboard(self.honest_rows))

    def test_the_old_report_really_was_wrong(self):
        # Guards the replay itself: if the phantom rows ever stop appearing,
        # these tests would pass for the wrong reason.
        self.assertEqual(len(self.phantom_rows), 6)
        self.assertIn("Of 6 tracked projects", _report(self.phantom_rows))

    def test_phantom_projects_are_named(self):
        problems = check_outputs.check_outputs(self.dir)
        joined = "\n".join(problems)
        self.assertIn("demo/1", joined)
        self.assertIn("'At a glance' table names 5 not in pull_results.json", joined)
        self.assertIn("project positions names 5 not in pull_results.json", joined)

    def test_the_project_count_is_flagged(self):
        problems = check_outputs.check_outputs(self.dir)
        self.assertTrue(any("'Of 6 tracked projects' but 1 were pulled" in p for p in problems), problems)

    def test_the_spend_is_flagged(self):
        problems = check_outputs.check_outputs(self.dir)
        self.assertTrue(any("spend or budget figures" in p for p in problems), problems)

    def test_main_returns_one_and_lists_the_problems(self):
        with mock.patch("builtins.print") as p:
            self.assertEqual(check_outputs.main(self.dir), 1)
        out = p.call_args[0][0]
        self.assertIn("FAILED", out)
        self.assertIn("demo/1", out)

    def test_the_honest_report_for_the_same_pull_passes(self):
        self.write("status_report.md", _report(self.honest_rows))
        self.assertEqual(check_outputs.check_outputs(self.dir), [])


class OtherFailuresTests(_Outputs):
    def test_a_repo_left_out_of_the_report_is_flagged(self):
        records = [_gh("a/a"), _gh("b/b")]
        only_a = pulse_core.build_rows({"a/a": records[0]}, {}, include_budget=False)
        self.publish(records, report_rows=only_a)
        problems = check_outputs.check_outputs(self.dir)
        self.assertTrue(any("leaves out 1 that were pulled: b/b" in p for p in problems), problems)

    def test_a_repo_left_out_of_the_dashboard_is_flagged(self):
        records = [_gh("a/a"), _gh("b/b")]
        only_a = pulse_core.build_rows({"a/a": records[0]}, {}, include_budget=False)
        self.publish(records, dashboard_rows=only_a)
        problems = check_outputs.check_outputs(self.dir)
        self.assertTrue(any("dashboard.html" in p and "b/b" in p for p in problems), problems)

    def test_an_extra_repo_on_the_dashboard_is_flagged(self):
        records = [_gh("a/a")]
        both = pulse_core.build_rows({"a/a": _gh("a/a"), "x/x": _gh("x/x")}, {}, include_budget=False)
        self.publish(records, dashboard_rows=both)
        problems = check_outputs.check_outputs(self.dir)
        self.assertTrue(any("dashboard.html" in p and "x/x" in p for p in problems), problems)

    def test_a_dollar_figure_on_the_dashboard_is_flagged(self):
        self.publish([_gh("a/a")])
        path = os.path.join(self.dir, "dashboard.html")
        with open(path, encoding="utf-8") as f:
            page = f.read()
        self.write("dashboard.html", page.replace("</body>", "<p>Spend is over plan by $1,500.</p></body>"))
        problems = check_outputs.check_outputs(self.dir)
        self.assertTrue(any("dashboard.html carries a dollar figure" in p for p in problems), problems)

    def test_a_dollar_figure_alone_in_the_report_is_flagged(self):
        # No "Aggregate spend" sentence and no Budget column: only the figure.
        self.publish([_gh("a/a")])
        path = os.path.join(self.dir, "status_report.md")
        with open(path, encoding="utf-8") as f:
            report = f.read()
        self.assertNotIn("Aggregate spend", report)
        self.write("status_report.md", report + "\nSpend is over plan by $1,500.\n")
        problems = check_outputs.check_outputs(self.dir)
        self.assertEqual(len(problems), 1)
        self.assertIn("spend or budget figures", problems[0])

    def test_a_wrong_count_alone_is_flagged(self):
        self.publish([_gh("a/a"), _gh("b/b")])
        path = os.path.join(self.dir, "status_report.md")
        with open(path, encoding="utf-8") as f:
            report = f.read()
        self.assertIn("Of 2 tracked projects", report)
        self.write("status_report.md", report.replace("Of 2 tracked projects", "Of 3 tracked projects"))
        problems = check_outputs.check_outputs(self.dir)
        self.assertEqual(len(problems), 1)
        self.assertIn("'Of 3 tracked projects' but 2 were pulled", problems[0])

    def test_missing_files_are_reported_not_crashed_on(self):
        self.publish([_gh("a/a")])
        os.remove(os.path.join(self.dir, "status_report.md"))
        os.remove(os.path.join(self.dir, "dashboard.html"))
        problems = check_outputs.check_outputs(self.dir)
        self.assertEqual(problems, ["status_report.md is missing", "dashboard.html is missing"])

    def test_missing_pull_results_is_reported(self):
        problems = check_outputs.check_outputs(self.dir)
        self.assertEqual(len(problems), 1)
        self.assertIn("pull_results.json is missing", problems[0])

    def test_failure_is_written_to_the_github_step_summary(self):
        self.publish([_gh("a/a")])
        self.write("status_report.md", "# nothing\n")
        summary = os.path.join(self.dir, "summary.md")
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": summary}), mock.patch("builtins.print"):
            self.assertEqual(check_outputs.main(self.dir), 1)
        with open(summary, encoding="utf-8") as f:
            self.assertIn("Output check failed", f.read())


class WorkflowWiringTests(unittest.TestCase):
    """The check only protects anything if the scheduled job runs it."""

    def setUp(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            ".github", "workflows", "tests.yml")
        with open(path, encoding="utf-8") as f:
            self.workflow = f.read()

    def test_the_unattended_job_runs_the_check(self):
        self.assertIn("python3 check_outputs.py", self.workflow)

    def test_the_check_runs_before_state_is_persisted(self):
        self.assertLess(self.workflow.index("python3 check_outputs.py"),
                        self.workflow.index("Persist scheduler state for the next tick"))

    def test_the_check_is_gated_on_a_real_pull(self):
        i = self.workflow.index("python3 check_outputs.py")
        step = self.workflow[self.workflow.rfind("- name:", 0, i):i]
        self.assertIn("steps.check.outputs.should_pull == 'true'", step)


if __name__ == "__main__":
    unittest.main()
