"""
Tests: the MCP server does not join the budget file
====================================================
INCIDENT_LOG.md U: the status report named projects nobody tracks, with
invented spend, because it joined budget_data.csv (representative demo data).
The report and the dashboard were fixed on 1 Jan 2027; the MCP server, which
an agent queries, still made the same join. These tests pin that it no
longer does, so an agent cannot be handed phantom projects or spend as
verified facts.

They call the tool functions directly against a temporary pull_results.json,
so they neither touch the repository's real files nor need a model.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mcp_server
import pulse_core


def _gh(repo, **kw):
    base = dict(repo=repo, default_branch="main", last_commit_date="2026-11-20T00:00:00Z",
                days_since_last_commit=5, stale=False, ci_status="success", open_issues=3,
                tickets_opened_recent=2, tickets_closed_recent=2, prs_merged_last_30d=4)
    base.update(kw)
    return base


class McpServerIgnoresBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pull = os.path.join(self.tmp.name, "pull_results.json")
        with open(self.pull, "w") as f:
            json.dump([_gh("only/tracked")], f)
        # A budget file that names other repositories, as the trial's copy of
        # the demo file did. It sits next to the pull results and must not be read.
        self.budget = os.path.join(self.tmp.name, "budget_data.csv")
        with open(self.budget, "w") as f:
            f.write("repo,planned_budget_usd,spent_to_date_usd,notes\n"
                    "demo/one,85000,71000,REPRESENTATIVE DATA - demo only\n"
                    "demo/two,60000,61500,REPRESENTATIVE DATA - demo only\n"
                    "only/tracked,10000,2500,REPRESENTATIVE DATA - demo only\n")
        p = mock.patch.object(mcp_server, "PULL_RESULTS_PATH", self.pull)
        p.start()
        self.addCleanup(p.stop)

    def test_list_projects_has_only_the_tracked_repo(self):
        rows = mcp_server.list_projects()
        self.assertEqual([r["repo"] for r in rows], ["only/tracked"])

    def test_budget_flag_is_not_tracked_even_when_a_budget_file_names_the_repo(self):
        rows = mcp_server.list_projects()
        self.assertEqual(rows[0]["budget_flag"], "NOT TRACKED")

    def test_the_budget_loader_is_never_called(self):
        with mock.patch.object(pulse_core, "load_budget_data",
                               side_effect=AssertionError("budget file was read")):
            mcp_server.list_projects()
            mcp_server.get_project_status("only/tracked")
            mcp_server.get_portfolio_summary()

    def test_does_not_depend_on_a_budget_file_existing(self):
        # The server used to raise when budget_data.csv was missing, which is
        # why deleting the file failed three agent-eval tests. Simulate that.
        with mock.patch.object(pulse_core, "load_budget_data",
                               side_effect=FileNotFoundError("no budget_data.csv")):
            self.assertEqual(len(mcp_server.list_projects()), 1)

    def test_project_status_carries_no_spend_figure(self):
        status = mcp_server.get_project_status("only/tracked")
        self.assertEqual(status["budget_flag"], "NOT TRACKED")
        self.assertNotIn("$", json.dumps(status))
        self.assertNotIn("Spend", json.dumps(status))

    def test_a_budget_only_repo_is_reported_as_not_tracked(self):
        out = mcp_server.get_project_status("demo/one")
        self.assertIn("error", out)
        self.assertEqual(out["known_repos"], ["only/tracked"])

    def test_portfolio_summary_counts_one_project_and_names_no_spend(self):
        out = mcp_server.get_portfolio_summary()
        self.assertEqual(out["project_count"], 1)
        self.assertNotIn("$", out["position"])
        self.assertNotIn("Aggregate spend", out["position"])

    def test_tool_descriptions_do_not_promise_budget_data(self):
        self.assertNotIn("budget position", mcp_server.get_project_status.__doc__)
        self.assertIn("NOT TRACKED", mcp_server.list_projects.__doc__)


if __name__ == "__main__":
    unittest.main()
