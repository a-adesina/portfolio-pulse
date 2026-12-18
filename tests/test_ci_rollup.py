"""CI status: GitHub's own rollup for the exact commit is the primary reading;
the REST reading is a labelled fallback.

Why this exists. The first live verifier report (18 Dec 2026) disagreed with
the pull on two repos. psf/requests: the pull recorded 'success' because it
read 30 of 54 check runs, and the one failing job was the 54th. octocat/
Hello-World: the pull recorded 'success' from seven Copilot review-bot runs on
a 2012 commit with no CI. The rollup gets both right, so these tests pin the
two real shapes as well as the mechanics.

Nothing here touches the network: every GraphQL call goes through a patched
requests.post or a patched _graphql, and the environment token is controlled.
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import generate_dashboard
import github_status_pull as gsp
import pulse_core
import pulse_log
from test_dashboard_render import _gh, _render

SHA = "76dfda3dbbe33933fa68700320ad889a3b97aa6a"


def _read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _answer(rollup="__none__", obj="__commit__", repo="__repo__", status=200, body=None):
    """A requests.post response for the rollup query."""
    resp = MagicMock(status_code=status)
    if body is not None:
        resp.json.return_value = body
        return resp
    if repo == "__repo__":
        if obj == "__commit__":
            o = {"statusCheckRollup": None if rollup == "__none__" else {"state": rollup}}
        else:
            o = obj
        repo = {"object": o}
    resp.json.return_value = {"data": {"repository": repo}}
    return resp


class RollupMappingTests(unittest.TestCase):
    def setUp(self):
        p = patch.dict(os.environ, {"GITHUB_TOKEN": "tok"})
        p.start()
        self.addCleanup(p.stop)

    def _read(self, **kw):
        with patch("github_status_pull.requests.post", return_value=_answer(**kw)) as post:
            return gsp.get_ci_rollup("psf/requests", SHA), post

    def test_each_github_state_maps_to_the_pulls_vocabulary(self):
        for state, want in (("SUCCESS", "success"), ("FAILURE", "failure"), ("ERROR", "failure"),
                            ("PENDING", "pending"), ("EXPECTED", "pending")):
            with self.subTest(state=state):
                self.assertEqual(self._read(rollup=state)[0], want)

    def test_a_null_rollup_is_a_real_answer_no_ci(self):
        # A commit with no check runs and no statuses: GitHub says null.
        self.assertEqual(self._read()[0], "no_ci_configured")

    def test_an_unknown_state_is_not_guessed(self):
        self.assertIsNone(self._read(rollup="SOMETHING_NEW")[0])

    def test_commit_not_found_or_not_a_commit_is_unusable_not_no_ci(self):
        self.assertIsNone(self._read(obj=None)[0])        # object(oid:) found nothing
        self.assertIsNone(self._read(obj={})[0])           # found, but not a Commit
        self.assertIsNone(self._read(repo=None)[0])        # repository not visible

    def test_the_query_names_the_exact_commit_and_the_token_is_only_in_the_header(self):
        _, post = self._read(rollup="SUCCESS")
        (url,), kwargs = post.call_args
        self.assertEqual(url, "https://api.github.com/graphql")
        self.assertEqual(kwargs["json"]["variables"], {"owner": "psf", "name": "requests", "oid": SHA})
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer tok")
        self.assertNotIn("tok", str(kwargs["json"]))


class RollupFailureModesTests(unittest.TestCase):
    """Every way the call can go wrong must come back as None, never as a
    status, so the reading falls back and says so."""

    def setUp(self):
        p = patch.dict(os.environ, {"GITHUB_TOKEN": "tok"})
        p.start()
        self.addCleanup(p.stop)

    def test_no_token_makes_no_request_at_all(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch("github_status_pull.requests.post") as post:
            self.assertIsNone(gsp.get_ci_rollup("psf/requests", SHA))
        post.assert_not_called()

    def test_no_sha_makes_no_request(self):
        with patch("github_status_pull.requests.post") as post:
            self.assertIsNone(gsp.get_ci_rollup("psf/requests", None))
        post.assert_not_called()

    def test_http_error_graphql_errors_bad_json_and_network_error_are_all_none(self):
        bad_json = MagicMock(status_code=200)
        bad_json.json.side_effect = ValueError("not json")
        cases = {
            "http 403": _answer(status=403),
            "graphql errors": _answer(body={"errors": [{"message": "nope"}], "data": None}),
            "no data": _answer(body={}),
            "data not a dict": _answer(body={"data": []}),
            "body not a dict": _answer(body=[1, 2]),
            "not json": bad_json,
        }
        for label, resp in cases.items():
            with self.subTest(case=label), patch("github_status_pull.requests.post", return_value=resp):
                self.assertIsNone(gsp.get_ci_rollup("psf/requests", SHA))
        import requests
        with patch("github_status_pull.requests.post", side_effect=requests.exceptions.ConnectionError("x")):
            self.assertIsNone(gsp.get_ci_rollup("psf/requests", SHA))


class ReadingTests(unittest.TestCase):
    def test_a_usable_rollup_wins_and_the_rest_reading_is_not_consulted(self):
        with patch.object(gsp, "get_ci_rollup", return_value="failure"), \
             patch.object(gsp, "get_ci_status", side_effect=AssertionError("must not be called")):
            self.assertEqual(gsp.get_ci_reading("a/b", SHA), ("failure", gsp.CI_SOURCE_ROLLUP))

    def test_an_unusable_rollup_falls_back_and_says_so(self):
        with patch.object(gsp, "get_ci_rollup", return_value=None), \
             patch.object(gsp, "get_ci_status", return_value="success"):
            self.assertEqual(gsp.get_ci_reading("a/b", SHA), ("success", gsp.CI_SOURCE_REST))

    def test_the_rest_reading_asks_for_a_full_page_of_check_runs(self):
        seen = {}

        def fake_get(url, params=None):
            if "check-runs" in url:
                seen["params"] = params
                return {"check_runs": []}
            return {"total_count": 0}
        with patch.object(gsp, "_get", side_effect=fake_get):
            gsp.get_ci_status("a/b", SHA)
        self.assertEqual(seen["params"], {"per_page": gsp.CHECK_RUNS_PAGE_SIZE})
        self.assertEqual(gsp.CHECK_RUNS_PAGE_SIZE, 100)


class TheTwoRealCasesTests(unittest.TestCase):
    """The shapes the first live verifier report exposed."""

    def setUp(self):
        p = patch.dict(os.environ, {"GITHUB_TOKEN": "tok"})
        p.start()
        self.addCleanup(p.stop)

    def test_requests_one_failing_job_beyond_the_first_page(self):
        # REST: the first 30 of 54 runs, all success (what the pull used to read).
        first_page = {"total_count": 54, "check_runs": [
            {"status": "completed", "conclusion": "success"} for _ in range(30)]}

        def fake_get(url, params=None):
            return first_page if "check-runs" in url else {"total_count": 0, "state": "pending"}
        with patch.object(gsp, "_get", side_effect=fake_get):
            self.assertEqual(gsp.get_ci_status("psf/requests", SHA), "success")  # the old, wrong answer
        # GitHub's rollup sees the failing 54th job.
        with patch("github_status_pull.requests.post", return_value=_answer(rollup="FAILURE")), \
             patch.object(gsp, "_get", side_effect=fake_get):
            self.assertEqual(gsp.get_ci_reading("psf/requests", SHA), ("failure", gsp.CI_SOURCE_ROLLUP))

    def test_hello_world_review_bot_runs_are_not_ci(self):
        bots = {"total_count": 7, "check_runs": [
            {"name": "copilot-pull-request-reviewer", "status": "completed", "conclusion": "success"}
            for _ in range(7)]}

        def fake_get(url, params=None):
            return bots if "check-runs" in url else {"total_count": 0, "state": "pending"}
        with patch.object(gsp, "_get", side_effect=fake_get):
            self.assertEqual(gsp.get_ci_status("octocat/Hello-World", SHA), "success")  # the old, wrong answer
        with patch("github_status_pull.requests.post", return_value=_answer()), \
             patch.object(gsp, "_get", side_effect=fake_get):
            self.assertEqual(gsp.get_ci_reading("octocat/Hello-World", SHA),
                             ("no_ci_configured", gsp.CI_SOURCE_ROLLUP))


class RecordTests(unittest.TestCase):
    def setUp(self):
        # pull_repo_status logs an event per repo. Without this redirect the
        # two pulling tests below appended fake "a/b" events to the real,
        # committed pulse_run_log.jsonl (found on 18 Dec by comparing the log
        # before and after a clean run of the suite).
        self._real_log = pulse_log.LOG_PATH
        self._real_bytes = _read_bytes(self._real_log)
        self._tmp = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False)
        self._tmp.close()
        pulse_log.LOG_PATH = self._tmp.name

    def tearDown(self):
        pulse_log.LOG_PATH = self._real_log
        os.unlink(self._tmp.name)
        self.assertEqual(_read_bytes(self._real_log), self._real_bytes,
                         "a test in RecordTests changed the real run log")

    def _pull(self, reading):
        def fake_get(url, params=None):
            if url.endswith("/repos/a/b"):
                return {"default_branch": "main", "open_issues_count": 0}
            if url.endswith("/issues") or url.endswith("/pulls"):
                return []
            return None
        with patch.object(gsp, "_get", side_effect=fake_get), \
             patch.object(gsp, "get_default_branch_last_commit",
                          return_value=("sha1", "2026-12-01T00:00:00Z")), \
             patch.object(gsp, "get_ci_reading", return_value=reading):
            return gsp.pull_repo_status("a/b")

    def test_the_record_carries_the_source_next_to_the_status(self):
        r = self._pull(("failure", gsp.CI_SOURCE_ROLLUP))
        self.assertEqual((r["ci_status"], r["ci_source"]), ("failure", gsp.CI_SOURCE_ROLLUP))
        r = self._pull(("success", gsp.CI_SOURCE_REST))
        self.assertEqual((r["ci_status"], r["ci_source"]), ("success", gsp.CI_SOURCE_REST))

    def test_the_row_the_page_is_built_from_carries_it_too(self):
        rows = pulse_core.build_rows({"a/a": _gh("a/a", ci_source=gsp.CI_SOURCE_ROLLUP)}, {}, include_budget=False)
        self.assertEqual(rows[0]["ci_source"], gsp.CI_SOURCE_ROLLUP)

    def test_a_repo_that_was_not_pulled_has_no_source(self):
        rows = pulse_core.build_rows({}, {"a/a": {"planned": 1, "spent": 1}}, include_budget=True)
        self.assertIsNone(rows[0]["ci_source"])


class PageTests(unittest.TestCase):
    def test_a_rollup_reading_gets_the_definition_and_no_fallback_warning(self):
        out = _render([_gh("a/a", ci_source=gsp.CI_SOURCE_ROLLUP)])
        self.assertIn("GitHub's own combined state", out)
        self.assertNotIn("fallback reading", out)

    def test_a_fallback_reading_is_named_and_escaped(self):
        out = _render([_gh("a/a", ci_source=gsp.CI_SOURCE_ROLLUP),
                       _gh("b/<b>", ci_source=gsp.CI_SOURCE_REST)])
        self.assertIn("fallback reading", out)
        self.assertIn("b/&lt;b&gt;", out)
        self.assertNotIn("b/<b>", out)

    def test_an_older_record_without_the_field_makes_no_claim_either_way(self):
        out = _render([_gh("a/a")])
        self.assertNotIn("GitHub's own combined state", out)
        self.assertNotIn("fallback reading", out)


if __name__ == "__main__":
    unittest.main()
