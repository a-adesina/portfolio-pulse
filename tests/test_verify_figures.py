"""Tests for the CI status and count checks in verify_pull.py.

All GitHub responses here are fakes. These tests cover the comparison rules
and the failure handling. They cannot show that the GraphQL query is
accepted by GitHub; that is only learned on a real run."""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import github_status_pull as gsp
import verify_pull

NOW = datetime(2026, 12, 8, 4, 30, 0, tzinfo=timezone.utc)


def graphql_body(rollup="SUCCESS", open_issues=1, merged=16, opened=9, closed=9, oid="a" * 40):
    return {"data": {
        "repository": {
            "openIssues": {"totalCount": open_issues},
            "defaultBranchRef": {"target": {
                "oid": oid,
                "statusCheckRollup": None if rollup is None else {"state": rollup},
            }},
        },
        "merged": {"issueCount": merged},
        "opened": {"issueCount": opened},
        "closed": {"issueCount": closed},
    }}


def fake_post(body=None, status=200, exc=None):
    post = MagicMock()
    if exc is not None:
        post.side_effect = exc
        return post
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body
    post.return_value = resp
    return post


def row(repo="tiangolo/fastapi", ci="success", open_issues=1, open_cap=False, merged=16,
        merged_cap=False, opened=9, closed=9, tickets_cap=False):
    return {"repo": repo, "ci_status": ci, "open_issues": open_issues,
            "open_issues_capped": open_cap, "prs_merged_last_30d": merged,
            "prs_merged_capped": merged_cap, "tickets_opened_recent": opened,
            "tickets_closed_recent": closed, "tickets_capped": tickets_cap}


class CompareCITests(unittest.TestCase):
    def test_matching_states(self):
        self.assertEqual(verify_pull.compare_ci("success", "SUCCESS"), ("success", "match"))
        self.assertEqual(verify_pull.compare_ci("failure", "FAILURE")[1], "match")
        self.assertEqual(verify_pull.compare_ci("failure", "ERROR")[1], "match")
        self.assertEqual(verify_pull.compare_ci("no_ci_configured", None)[1], "match")

    def test_recorded_success_where_github_has_no_checks_diverges(self):
        # The case the page's Hello-World line raised: a pulled 'success'
        # that GitHub's own rollup does not support.
        self.assertEqual(verify_pull.compare_ci("success", None),
                         ("no_ci_configured", "DIVERGES"))

    def test_recorded_success_where_github_says_failure_diverges(self):
        self.assertEqual(verify_pull.compare_ci("success", "FAILURE")[1], "DIVERGES")

    def test_pending_on_either_side_is_not_compared(self):
        self.assertEqual(verify_pull.compare_ci("pending", "SUCCESS")[1], "not compared (pending)")
        self.assertEqual(verify_pull.compare_ci("success", "PENDING")[1], "not compared (pending)")
        self.assertEqual(verify_pull.compare_ci("success", "EXPECTED")[1], "not compared (pending)")

    def test_an_unknown_state_is_a_divergence_not_a_match(self):
        mapped, result = verify_pull.compare_ci("success", "SOMETHING_NEW")
        self.assertEqual(mapped, "unmapped:SOMETHING_NEW")
        self.assertEqual(result, "DIVERGES")


class CompareCountTests(unittest.TestCase):
    def test_uncapped_must_be_equal(self):
        self.assertEqual(verify_pull.compare_count(4, False, 4), "match")
        self.assertEqual(verify_pull.compare_count(4, False, 5), "DIVERGES")
        self.assertEqual(verify_pull.compare_count(5, False, 4), "DIVERGES")

    def test_capped_is_a_lower_bound(self):
        self.assertEqual(verify_pull.compare_count(53, True, 214), "consistent (lower bound)")
        self.assertEqual(verify_pull.compare_count(53, True, 53), "consistent (lower bound)")

    def test_capped_figure_above_the_true_total_diverges(self):
        self.assertEqual(verify_pull.compare_count(60, True, 53), "DIVERGES")

    def test_a_missing_recorded_value_is_not_a_match(self):
        self.assertEqual(verify_pull.compare_count(None, False, 3), "not recorded")


class IndependentFiguresTests(unittest.TestCase):
    def test_parses_a_good_answer(self):
        post = fake_post(graphql_body(rollup="FAILURE", open_issues=7, merged=3, opened=2, closed=1))
        out = verify_pull.independent_figures("pallets/flask", "tok", now=NOW, post=post)
        self.assertEqual(out["rollup"], "FAILURE")
        self.assertEqual((out["open_issues"], out["prs_merged"], out["tickets_opened"],
                          out["tickets_closed"]), (7, 3, 2, 1))
        self.assertEqual(out["head"], "a" * 40)

    def test_windows_match_the_pulls_own(self):
        post = fake_post(graphql_body())
        verify_pull.independent_figures("pallets/flask", "tok", now=NOW, post=post)
        v = post.call_args.kwargs["json"]["variables"]
        # The pull counts a merge while days_since(merged_at) <= 30, and
        # days_since floors, so a merge counts while younger than 31 days.
        self.assertIn("merged:>=2026-11-07T04:30:00Z", v["merged"])
        self.assertIn("is:pr is:merged", v["merged"])
        # Tickets: created_at / closed_at >= now - 30 days.
        self.assertIn("created:>=2026-11-08T04:30:00Z", v["opened"])
        self.assertIn("closed:>=2026-11-08T04:30:00Z", v["closed"])
        self.assertIn("is:issue", v["opened"])
        self.assertIn("repo:pallets/flask", v["opened"])

    def test_the_verifier_uses_the_same_window_constants_as_the_pull(self):
        self.assertIs(verify_pull.PR_VELOCITY_WINDOW_DAYS, gsp.PR_VELOCITY_WINDOW_DAYS)
        self.assertIs(verify_pull.TICKET_ACTIVITY_WINDOW_DAYS, gsp.TICKET_ACTIVITY_WINDOW_DAYS)

    def test_token_travels_in_the_header_only(self):
        post = fake_post(graphql_body())
        verify_pull.independent_figures("a/b", "secret-token", now=NOW, post=post)
        self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "bearer secret-token"})
        self.assertNotIn("secret-token", str(post.call_args.kwargs["json"]))

    def test_no_token_is_an_error_and_makes_no_request(self):
        post = fake_post(graphql_body())
        with self.assertRaises(RuntimeError) as cm:
            verify_pull.independent_figures("a/b", None, now=NOW, post=post)
        self.assertIn("token", str(cm.exception))
        post.assert_not_called()

    def test_failures_raise_with_a_short_reason(self):
        import requests
        cases = [
            (fake_post({}, status=502), "HTTP 502"),
            (fake_post({"errors": [{"message": "Field 'x' doesn't exist"}]}), "GraphQL error"),
            (fake_post({"data": {"repository": None}}), "not visible"),
            (fake_post({"data": {}}), "unexpected"),
            (fake_post(exc=requests.exceptions.ConnectionError("boom")), "request failed"),
        ]
        for post, expected in cases:
            with self.subTest(expected=expected):
                with self.assertRaises(RuntimeError) as cm:
                    verify_pull.independent_figures("a/b", "tok", now=NOW, post=post)
                self.assertIn(expected, str(cm.exception))

    def test_a_response_that_is_not_json_is_an_error(self):
        resp = MagicMock(status_code=200)
        resp.json.side_effect = ValueError("no json")
        with self.assertRaises(RuntimeError):
            verify_pull.independent_figures("a/b", "tok", now=NOW, post=MagicMock(return_value=resp))


class FiguresSectionTests(unittest.TestCase):
    def test_all_matching(self):
        post = fake_post(graphql_body())
        lines, summary, counts = verify_pull.figures_section([row()], "tok", now=NOW, post=post)
        self.assertEqual(counts, {"ok": 5, "diverged": 0, "not_checked": 0})
        self.assertIn("All CI status and count checks match", summary)

    def test_one_divergence_is_named_and_counted(self):
        post = fake_post(graphql_body(open_issues=4))
        lines, summary, counts = verify_pull.figures_section([row(open_issues=1)], "tok", now=NOW, post=post)
        self.assertEqual(counts["diverged"], 1)
        self.assertIn("1 of the CI and count checks diverged", summary)
        self.assertTrue(any("Open issues" in l and "DIVERGES" in l for l in lines))

    def test_capped_rows_show_the_independent_total(self):
        post = fake_post(graphql_body(open_issues=214))
        lines, _, counts = verify_pull.figures_section(
            [row(repo="psf/requests", open_issues=53, open_cap=True)], "tok", now=NOW, post=post)
        line = next(l for l in lines if "Open issues" in l)
        self.assertIn("≥53", line)
        self.assertIn("214", line)
        self.assertIn("consistent (lower bound)", line)

    def test_no_token_is_never_reported_as_a_match(self):
        lines, summary, counts = verify_pull.figures_section([row(), row(repo="a/b")], None, now=NOW)
        self.assertEqual(counts["ok"], 0)
        self.assertEqual(counts["not_checked"], 10)
        self.assertNotIn("All CI status and count checks match", summary)
        self.assertIn("not a match", summary)
        self.assertIn("token", summary)

    def test_a_failure_for_one_repo_does_not_hide_the_others(self):
        def post(url, json=None, headers=None, timeout=None):
            if json["variables"]["name"] == "broken":
                resp = MagicMock(status_code=502)
                return resp
            resp = MagicMock(status_code=200)
            resp.json.return_value = graphql_body()
            return resp
        _, summary, counts = verify_pull.figures_section(
            [row(), row(repo="x/broken")], "tok", now=NOW, post=post)
        self.assertEqual(counts["ok"], 5)
        self.assertEqual(counts["not_checked"], 5)
        self.assertIn("could not be made", summary)
        self.assertNotIn("All CI status and count checks match", summary)

    def test_hello_world_case_a_recorded_success_with_no_github_checks(self):
        post = fake_post(graphql_body(rollup=None, open_issues=44, merged=0, opened=34, closed=6))
        lines, _, counts = verify_pull.figures_section(
            [row(repo="octocat/Hello-World", ci="success", open_issues=44, open_cap=True,
                 merged=0, merged_cap=True, opened=34, closed=6, tickets_cap=True)],
            "tok", now=NOW, post=post)
        ci_line = next(l for l in lines if l.startswith("| octocat/Hello-World | CI status"))
        self.assertIn("no_ci_configured", ci_line)
        self.assertIn("DIVERGES", ci_line)
        self.assertEqual(counts["diverged"], 1)


class MainReportTests(unittest.TestCase):
    def _run_main(self, results, token, post_body=None):
        """Runs verify_pull.main() against a temporary pull_results.json with
        the git clone and the network both replaced. Returns the report."""
        import json
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "pull_results.json")
            with open(src, "w") as f:
                json.dump([dict(r, days_since_last_commit=2, last_commit_date="2026-12-06T00:00:00Z")
                           for r in results], f)
            env = {k: v for k, v in os.environ.items()
                   if k not in ("GITHUB_TOKEN", "PULSE_VERIFY_API_TOKEN")}
            if token:
                env["PULSE_VERIFY_API_TOKEN"] = token
            post = fake_post(post_body if post_body is not None else {})
            with patch.object(verify_pull, "PULL_RESULTS_PATH", src), \
                 patch.object(verify_pull, "__file__", os.path.join(tmp, "verify_pull.py")), \
                 patch.object(verify_pull, "git_last_commit_date", return_value="2026-12-06T00:00:00+00:00"), \
                 patch.object(verify_pull, "days_since", return_value=2), \
                 patch.dict(os.environ, env, clear=True), \
                 patch("verify_pull.requests.post", post):
                verify_pull.main()
            self.last_post = post
            with open(os.path.join(tmp, "verification_report.md")) as f:
                return f.read()

    def test_report_has_both_sections_and_the_date_verdict_is_unchanged(self):
        report = self._run_main([row()], "tok", graphql_body())
        self.assertIn("All repos match an independent git-based check.", report)
        self.assertIn("## CI status and counts", report)
        self.assertIn("All CI status and count checks match", report)

    def test_report_says_the_figures_were_not_checked_without_a_token(self):
        report = self._run_main([row()], None)
        self.assertIn("All repos match an independent git-based check.", report)
        self.assertIn("were not checked", report)
        self.assertNotIn("All CI status and count checks match", report)
        self.last_post.assert_not_called()

    def test_a_divergence_is_reported_and_main_still_returns(self):
        report = self._run_main([row(open_issues=1)], "tok", graphql_body(open_issues=9))
        self.assertIn("1 of the CI and count checks diverged", report)

    def test_the_intro_no_longer_claims_zero_api_calls_for_everything(self):
        report = self._run_main([row()], "tok", graphql_body())
        self.assertIn("Last-commit dates:", report)
        self.assertIn("GraphQL", report)

    def test_github_token_is_used_when_no_dedicated_token_is_set(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "pull_results.json")
            with open(src, "w") as f:
                json.dump([dict(row(), days_since_last_commit=2, last_commit_date="2026-12-06T00:00:00Z")], f)
            post = fake_post(graphql_body())
            env = {"GITHUB_TOKEN": "fallback-token"}
            with patch.object(verify_pull, "PULL_RESULTS_PATH", src), \
                 patch.object(verify_pull, "__file__", os.path.join(tmp, "verify_pull.py")), \
                 patch.object(verify_pull, "git_last_commit_date", return_value="2026-12-06T00:00:00+00:00"), \
                 patch.object(verify_pull, "days_since", return_value=2), \
                 patch.dict(os.environ, env, clear=True), \
                 patch("verify_pull.requests.post", post):
                verify_pull.main()
        self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "bearer fallback-token"})


class RenamedRepositoryTests(unittest.TestCase):
    """The first live report showed all-zero search counts for
    tiangolo/fastapi, which now lives at fastapi/fastapi, while the lookups on
    the same query (CI, open issues) matched. The verifier now asks GitHub for
    the current name and, if it differs, runs the query again under it."""

    @staticmethod
    def _resp(body):
        r = MagicMock()
        r.status_code = 200
        r.json.return_value = body
        return r

    @staticmethod
    def _body(name, merged, opened, closed):
        b = graphql_body(merged=merged, opened=opened, closed=closed)
        b["data"]["repository"]["nameWithOwner"] = name
        return b

    def _two_step(self):
        return MagicMock(side_effect=[
            self._resp(self._body("fastapi/fastapi", 0, 0, 0)),      # old name: searches find nothing
            self._resp(self._body("fastapi/fastapi", 25, 3, 3)),     # current name: real counts
        ])

    def test_a_different_current_name_reruns_the_searches_under_it(self):
        post = self._two_step()
        got = verify_pull.independent_figures("tiangolo/fastapi", "tok", now=NOW, post=post)
        self.assertEqual(post.call_count, 2)
        first_vars = post.call_args_list[0].kwargs["json"]["variables"]
        second_vars = post.call_args_list[1].kwargs["json"]["variables"]
        self.assertIn("repo:tiangolo/fastapi ", first_vars["merged"])
        self.assertIn("repo:fastapi/fastapi ", second_vars["merged"])
        self.assertEqual((second_vars["owner"], second_vars["name"]), ("fastapi", "fastapi"))
        self.assertEqual((got["prs_merged"], got["tickets_opened"], got["tickets_closed"]), (25, 3, 3))
        self.assertEqual(got["current_name"], "fastapi/fastapi")
        self.assertNotIn("canonical_name", got)

    def test_the_token_is_only_ever_in_the_header_on_both_calls(self):
        post = self._two_step()
        verify_pull.independent_figures("tiangolo/fastapi", "tok", now=NOW, post=post)
        for call in post.call_args_list:
            self.assertEqual(call.kwargs["headers"], {"Authorization": "bearer tok"})
            self.assertNotIn("tok", str(call.kwargs["json"]))

    def test_the_same_name_in_another_case_is_not_a_rename(self):
        body = self._body("octocat/hello-world", 0, 5, 1)
        post = fake_post(body)
        got = verify_pull.independent_figures("octocat/Hello-World", "tok", now=NOW, post=post)
        self.assertEqual(post.call_count, 1)
        self.assertIsNone(got["current_name"])

    def test_no_name_in_the_answer_is_not_a_rename(self):
        post = fake_post(graphql_body())          # the older shape, no nameWithOwner
        got = verify_pull.independent_figures("a/b", "tok", now=NOW, post=post)
        self.assertEqual(post.call_count, 1)
        self.assertIsNone(got["current_name"])

    def test_a_failure_on_the_second_call_is_not_checked_not_a_match(self):
        post = MagicMock(side_effect=[self._resp(self._body("fastapi/fastapi", 0, 0, 0)),
                                      self._resp({"errors": [{"message": "boom"}]})])
        lines, summary, counts = verify_pull.figures_section([row("tiangolo/fastapi")], "tok", now=NOW, post=post)
        self.assertEqual(counts["not_checked"], 5)
        self.assertIn("not checked", "\n".join(lines))

    def test_the_report_says_the_counts_were_searched_under_the_current_name(self):
        lines, summary, counts = verify_pull.figures_section(
            [row("tiangolo/fastapi", merged=25, merged_cap=True, opened=3, closed=3, tickets_cap=True)],
            "tok", now=NOW, post=self._two_step())
        text = "\n".join(lines)
        self.assertIn("| tiangolo/fastapi | repository name | tiangolo/fastapi | fastapi/fastapi | "
                      "renamed or moved: counts searched under the current name |", text)
        # The three search rows now compare against the real counts: lower bounds, consistent.
        self.assertIn("| tiangolo/fastapi | PRs merged, 30d | ≥25 | 25 | consistent (lower bound) |", text)
        self.assertEqual(counts["diverged"], 0)

    def test_if_zeros_persist_under_the_current_name_the_divergence_still_shows(self):
        # The rename would then not be the explanation, and the report must not hide that.
        post = MagicMock(side_effect=[self._resp(self._body("fastapi/fastapi", 0, 0, 0)),
                                      self._resp(self._body("fastapi/fastapi", 0, 0, 0))])
        lines, summary, counts = verify_pull.figures_section(
            [row("tiangolo/fastapi", merged=25, merged_cap=True, opened=3, closed=3, tickets_cap=True)],
            "tok", now=NOW, post=post)
        self.assertEqual(counts["diverged"], 3)
        self.assertIn("diverged", summary)


if __name__ == "__main__":
    unittest.main()
