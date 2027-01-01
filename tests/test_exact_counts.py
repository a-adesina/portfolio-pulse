"""Tests: exact counts where a page came back full
===================================================
GitHub's answers here are fakes. These tests cover when a total is asked for,
when it is used, when it is refused, and how the verifier labels it. They
cannot show that GitHub accepts the query; only a hosted pull shows that."""

import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import generate_dashboard
import github_status_pull as gsp
import pulse_core
import verify_pull


def _iso(days_ago=0):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _data(open_issues=177, merged=41, opened=130, closed=90):
    return {"repository": {"openIssues": {"totalCount": open_issues}},
            "merged": {"issueCount": merged}, "opened": {"issueCount": opened},
            "closed": {"issueCount": closed}}


ISSUE = {"created_at": _iso(1), "closed_at": None}


def _pull(open_n=100, tickets_n=0, prs_n=0, data=None, full_name="a/b"):
    """One pull of a/b. Returns (row, GraphQL variables of each totals request, logged events)."""
    asked, events = [], []

    def fake_get(url, params=None):
        if url.endswith("/repos/a/b"):
            return {"default_branch": "main", "full_name": full_name, "open_issues_count": open_n}
        if url.endswith("/issues"):
            return [dict(ISSUE)] * (open_n if params.get("state") == "open" else tickets_n)
        if url.endswith("/pulls"):
            return [{"merged_at": _iso(1), "updated_at": _iso(1)}] * prs_n
        return None

    def fake_graphql(query, variables):
        if query is gsp.EXACT_COUNTS_QUERY:
            asked.append(variables)
            return data
        return None

    with patch.object(gsp, "_get", side_effect=fake_get), \
         patch.object(gsp, "get_default_branch_last_commit", return_value=("sha1", _iso(2))), \
         patch.object(gsp, "_graphql", side_effect=fake_graphql), \
         patch.object(gsp, "get_ci_status", return_value="success"), \
         patch.object(gsp.pulse_log, "log_event", side_effect=lambda *a, **k: events.append((a[1], k))):
        return gsp.pull_repo_status("a/b"), asked, events


class PullTests(unittest.TestCase):
    def test_a_full_page_is_replaced_by_the_exact_total(self):
        r, _, _ = _pull(data=_data())
        self.assertEqual((r["open_issues"], r["open_issues_capped"]), (177, False))
        self.assertEqual(r["count_sources"]["open_issues"], gsp.COUNT_SOURCE_TOTAL)
        self.assertEqual(r["count_floors"], {"open_issues": [100]})

    def test_all_figures_are_replaced_when_all_pages_are_full(self):
        r, asked, _ = _pull(tickets_n=100, prs_n=30, data=_data())
        self.assertEqual((r["tickets_opened_recent"], r["tickets_closed_recent"], r["prs_merged_last_30d"]),
                         (130, 90, 41))
        self.assertFalse(r["tickets_capped"] or r["prs_merged_capped"])
        self.assertEqual(len(asked), 1)

    def test_a_page_that_was_not_full_keeps_its_own_count(self):
        # Kept on purpose: it is what the verifier can still check independently.
        r, _, _ = _pull(tickets_n=5, data=_data())
        self.assertEqual(r["tickets_opened_recent"], 5)
        self.assertEqual(r["count_sources"]["tickets"], gsp.COUNT_SOURCE_LIST)
        self.assertNotIn("tickets", r["count_floors"])

    def test_no_request_is_made_when_nothing_is_capped(self):
        self.assertEqual(_pull(open_n=12, data=_data())[1], [])

    def test_a_failed_total_leaves_the_labelled_lower_bound(self):
        r, _, _ = _pull(data=None)
        self.assertEqual((r["open_issues"], r["open_issues_capped"]), (100, True))
        self.assertEqual(r["count_sources"]["open_issues"], gsp.COUNT_SOURCE_LIST)

    def test_a_total_below_the_page_is_refused_and_logged(self):
        # A token that cannot search a private repository gets 0, not an error.
        r, _, events = _pull(tickets_n=100, data=_data(opened=0, closed=0))
        self.assertEqual((r["tickets_opened_recent"], r["tickets_capped"]), (100, True))
        self.assertEqual(r["open_issues"], 177)
        logged = [k for name, k in events if name == "count_total_below_list"]
        self.assertEqual([(k["figure"], k["listed"], k["total"]) for k in logged], [("tickets", [100, 0], [0, 0])])

    def test_searches_use_the_current_name_after_a_rename(self):
        _, asked, _ = _pull(data=_data(), full_name="new/name")
        self.assertEqual((asked[0]["owner"], asked[0]["name"]), ("new", "name"))
        for key in ("merged", "opened", "closed"):
            self.assertIn("repo:new/name ", asked[0][key])


class ExactCountsTests(unittest.TestCase):
    def _get(self, data):
        with patch.object(gsp, "_graphql", return_value=data):
            return gsp.get_exact_counts("a/b")

    def test_bad_answers_are_none_never_zero(self):
        for bad in (None, {}, {**_data(), "repository": None}, _data(merged=None), _data(opened="9"),
                    _data(closed=-1), _data(open_issues=True)):
            with self.subTest(bad):
                self.assertIsNone(self._get(bad))

    def test_windows_are_the_same_as_the_verifiers(self):
        now = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
        seen = []
        with patch.object(gsp, "_graphql", side_effect=lambda q, v: seen.append(v)):
            gsp.get_exact_counts("a/b", now=now)

        def post(url, json=None, **_):
            seen.append(json["variables"])
            raise verify_pull.requests.exceptions.ConnectionError("stop here")
        with self.assertRaises(RuntimeError):
            verify_pull._figures_once("a/b", "tok", now=now, post=post)
        self.assertEqual(seen[0], seen[1])


class DownstreamTests(unittest.TestCase):
    def test_an_exact_total_is_shown_without_a_floor_mark(self):
        r, _, _ = _pull(data=_data(open_issues=6292))
        rows = pulse_core.build_rows({"a/b": r}, {}, include_budget=False)
        self.assertFalse(rows[0]["open_issues_capped"])
        self.assertEqual(generate_dashboard._fmt_num(rows[0]["open_issues"], rows[0]["open_issues_capped"]), "6,292")
        self.assertEqual(generate_dashboard.render_cap_notes(rows), "")

    def test_exact_tickets_have_a_net_again(self):
        r, _, _ = _pull(tickets_n=100, data=_data(opened=130, closed=90))
        self.assertEqual(pulse_core.build_rows({"a/b": r}, {}, include_budget=False)[0]["ticket_net"], 40)


class VerifierTests(unittest.TestCase):
    def _section(self, open_issues=177, floor=100, independent=177):
        r = {"repo": "a/b", "ci_status": "success", "open_issues": open_issues, "open_issues_capped": False,
             "prs_merged_last_30d": 4, "prs_merged_capped": False, "tickets_opened_recent": 2,
             "tickets_closed_recent": 1, "tickets_capped": False,
             "count_sources": {"open_issues": gsp.COUNT_SOURCE_TOTAL, "tickets": gsp.COUNT_SOURCE_LIST,
                               "prs_merged": gsp.COUNT_SOURCE_LIST},
             "count_floors": {"open_issues": [floor]}}
        figures = {"head": None, "rollup": "SUCCESS", "open_issues": independent, "prs_merged": 4,
                   "tickets_opened": 2, "tickets_closed": 1, "current_name": None}
        with patch.object(verify_pull, "independent_figures", return_value=figures):
            return verify_pull.figures_section([r], "tok")

    def test_a_total_checked_against_a_total_is_labelled_not_independent(self):
        lines, summary, counts = self._section()
        self.assertIn("| a/b | Open issues | 177 | 177 | match (same source) |", lines)
        self.assertIn("| a/b | PRs merged, 30d | 4 | 4 | match |", lines)
        self.assertIn("1 of the counts come from the same GitHub total", summary)
        self.assertEqual(counts, {"ok": 5, "diverged": 0, "not_checked": 0})

    def test_a_different_total_diverges(self):
        self.assertEqual(self._section(independent=170)[2]["diverged"], 1)

    def test_a_page_that_showed_more_than_the_total_diverges(self):
        self.assertEqual(self._section(floor=200)[2]["diverged"], 1)


class PinnedVersionTests(unittest.TestCase):
    def test_every_requirement_is_an_exact_version(self):
        with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as f:
            reqs = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        self.assertEqual(sorted(re.split(r"[=<>]", r)[0] for r in reqs), ["anthropic", "mcp", "requests"])
        for r in reqs:
            self.assertRegex(r, r"^[a-z]+==\d+\.\d+\.\d+$")


if __name__ == "__main__":
    unittest.main()
