"""
Tests — pulse_core.py
========================
Pure logic, no network dependency, so these run identically every time
regardless of GitHub's rate limit. Deliberately targets boundary
conditions and priority ordering, not just the happy path, the same
"where does this actually break" discipline as the rest of this build.

Run directly:
    python3 -m unittest tests.test_pulse_core -v
Or via the aggregate runner:
    python3 run_tests.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pulse_core


def gh_row(repo="test/repo", days_since_commit=5, stale=False, ci_status="success",
           open_issues=10, tickets_opened=2, tickets_closed=2, prs_merged=3,
           default_branch="main", **extra):
    """A minimal, valid github_status_pull.py-shaped record for one repo.
    Extra keyword arguments are added to the record as given (used for the
    page-limit flags and GitHub's open-item total)."""
    rec = {
        repo: {
            "default_branch": default_branch,
            "days_since_last_commit": days_since_commit,
            "stale": stale,
            "ci_status": ci_status,
            "open_issues": open_issues,
            "tickets_opened_recent": tickets_opened,
            "tickets_closed_recent": tickets_closed,
            "prs_merged_last_30d": prs_merged,
        }
    }
    rec[repo].update(extra)
    return rec


def budget_row(repo="test/repo", planned=10000.0, spent=5000.0):
    return {repo: {"planned": planned, "spent": spent, "notes": "test"}}


class BudgetBoundaryTests(unittest.TestCase):
    """The exact edges of BUDGET_NEAR_LIMIT_PCT and the OVER/on-track line."""

    def test_exactly_at_near_limit_threshold(self):
        # 90.0% exactly should trip "near limit" (>=, not >)
        rows = pulse_core.build_rows(gh_row(), budget_row(planned=10000, spent=9000))
        self.assertEqual(rows[0]["budget_flag"], "near limit")

    def test_just_under_near_limit_threshold(self):
        rows = pulse_core.build_rows(gh_row(), budget_row(planned=10000, spent=8999))
        self.assertEqual(rows[0]["budget_flag"], "on track")

    def test_exactly_100_percent_is_on_track_not_over(self):
        # variance == 0 at exactly 100% spent; OVER requires variance > 0
        # strictly, so spending exactly the plan is "near limit", not OVER.
        rows = pulse_core.build_rows(gh_row(), budget_row(planned=10000, spent=10000))
        self.assertEqual(rows[0]["budget_flag"], "near limit")
        self.assertEqual(rows[0]["variance"], 0)

    def test_one_dollar_over_is_over(self):
        rows = pulse_core.build_rows(gh_row(), budget_row(planned=10000, spent=10000.01))
        self.assertEqual(rows[0]["budget_flag"], "OVER")

    def test_planned_zero_does_not_crash(self):
        # Real division-by-zero risk if unguarded. Must not raise, and the
        # percentage-based "near limit" branch must not fire on a zero base.
        rows = pulse_core.build_rows(gh_row(), budget_row(planned=0, spent=500))
        self.assertEqual(rows[0]["budget_flag"], "OVER")  # variance (500) > 0 still fires
        rows_zero_spend = pulse_core.build_rows(gh_row(), budget_row(planned=0, spent=0))
        self.assertEqual(rows_zero_spend[0]["budget_flag"], "on track")


class MissingDataTests(unittest.TestCase):
    """A project present in one source but not the other, a real, common
    state (budget tracked before the repo is wired up, or vice versa)."""

    def test_missing_github_data(self):
        rows = pulse_core.build_rows({}, budget_row())
        self.assertEqual(rows[0]["delivery_flag"], "NO DATA (not pulled)")
        self.assertEqual(rows[0]["code_health"], "NO DATA")
        self.assertIsNone(rows[0]["days_since_commit"])

    def test_missing_budget_data(self):
        rows = pulse_core.build_rows(gh_row(), {})
        self.assertEqual(rows[0]["budget_flag"], "NO DATA")
        self.assertIsNone(rows[0]["variance"])

    def test_missing_both_sources_entirely(self):
        rows = pulse_core.build_rows({}, {})
        self.assertEqual(rows, [])

    def test_risk_tier_unknown_when_no_data_either_side(self):
        # One repo tracked in budget only, github pull never ran for it.
        rows = pulse_core.build_rows({}, budget_row())
        self.assertEqual(rows[0]["risk_tier"], "unknown")


class CodeHealthPriorityTests(unittest.TestCase):
    """_code_health_flag has a deliberate priority order. Each test proves
    one specific priority decision rather than just the common case."""

    def test_ci_failure_overrides_active_delivery(self):
        rows = pulse_core.build_rows(
            gh_row(stale=False, ci_status="failure"), budget_row()
        )
        self.assertEqual(rows[0]["code_health"], "BROKEN")

    def test_stale_overrides_no_ci_configured(self):
        # A stale AND unmonitored project should read as STALE, the more
        # urgent state, not "ACTIVE (unmonitored)", which would understate it.
        rows = pulse_core.build_rows(
            gh_row(stale=True, ci_status="no_ci_configured"), budget_row()
        )
        self.assertEqual(rows[0]["code_health"], "STALE")

    def test_ci_failure_overrides_stale_too(self):
        # Failure is checked first in the priority order; confirm that
        # holds even when the project is ALSO stale.
        rows = pulse_core.build_rows(
            gh_row(stale=True, ci_status="failure"), budget_row()
        )
        self.assertEqual(rows[0]["code_health"], "BROKEN")

    def test_no_ci_configured_on_active_project(self):
        rows = pulse_core.build_rows(
            gh_row(stale=False, ci_status="no_ci_configured"), budget_row()
        )
        self.assertEqual(rows[0]["code_health"], "ACTIVE (unmonitored)")


class RiskTierAndInterpretationTests(unittest.TestCase):
    """The worst-of risk tier, and whether the written interpretation picks
    the right reason when multiple critical conditions are true at once."""

    def test_ci_failure_and_budget_over_simultaneously(self):
        rows = pulse_core.build_rows(
            gh_row(ci_status="failure"), budget_row(planned=1000, spent=2000)
        )
        self.assertEqual(rows[0]["risk_tier"], "critical")
        # code_health is checked before budget_flag in the verdict clause;
        # confirm the interpretation actually says so, not the other reason.
        self.assertIn("a failing build", rows[0]["interpretation"])
        self.assertNotIn("spend over plan", rows[0]["interpretation"])

    def test_budget_over_alone_gives_correct_reason(self):
        rows = pulse_core.build_rows(
            gh_row(ci_status="success"), budget_row(planned=1000, spent=2000)
        )
        self.assertEqual(rows[0]["risk_tier"], "critical")
        self.assertIn("spend over plan", rows[0]["interpretation"])

    def test_ticket_net_exactly_at_watch_threshold(self):
        rows = pulse_core.build_rows(
            gh_row(tickets_opened=10, tickets_closed=5), budget_row()  # net = 5
        )
        self.assertEqual(rows[0]["ticket_net"], 5)
        self.assertEqual(rows[0]["risk_tier"], "watch")

    def test_ticket_net_just_under_watch_threshold(self):
        rows = pulse_core.build_rows(
            gh_row(tickets_opened=9, tickets_closed=5), budget_row()  # net = 4
        )
        self.assertEqual(rows[0]["ticket_net"], 4)
        self.assertEqual(rows[0]["risk_tier"], "clear")

    def test_negative_ticket_net_reads_as_shrinking(self):
        rows = pulse_core.build_rows(
            gh_row(tickets_opened=2, tickets_closed=8), budget_row()
        )
        self.assertEqual(rows[0]["ticket_net"], -6)
        self.assertIn("shrank", rows[0]["interpretation"])


class PortfolioInterpretationTests(unittest.TestCase):

    def test_empty_portfolio_does_not_crash(self):
        summary = pulse_core.interpret_portfolio([])
        self.assertIn("0 tracked projects", summary)

    def test_all_clear_portfolio_says_no_action(self):
        rows = pulse_core.build_rows(gh_row(), budget_row())
        summary = pulse_core.interpret_portfolio(rows)
        self.assertIn("No projects currently require attention", summary)


def _rows(*specs, include_budget=False):
    gh = {}
    for kw in specs:
        gh.update(gh_row(**kw))
    return pulse_core.build_rows(gh, {}, include_budget=include_budget)


class BudgetOptionalTests(unittest.TestCase):
    """With include_budget=False, spend must play no part at all."""

    def test_budget_data_is_ignored_when_not_included(self):
        rows = pulse_core.build_rows(gh_row(), budget_row(planned=100, spent=9999), include_budget=False)
        self.assertEqual(rows[0]["budget_flag"], "NOT TRACKED")
        self.assertEqual(rows[0]["risk_tier"], "clear")

    def test_over_budget_does_not_make_a_project_critical_when_not_included(self):
        with_budget = pulse_core.build_rows(gh_row(), budget_row(planned=100, spent=9999))
        without = pulse_core.build_rows(gh_row(), budget_row(planned=100, spent=9999), include_budget=False)
        self.assertEqual(with_budget[0]["risk_tier"], "critical")
        self.assertEqual(without[0]["risk_tier"], "clear")

    def test_a_repo_only_in_the_budget_file_does_not_appear(self):
        rows = pulse_core.build_rows({}, budget_row(), include_budget=False)
        self.assertEqual(rows, [])

    def test_position_text_never_mentions_spend_or_budget(self):
        rows = _rows(dict(), dict(repo="b/b", ci_status="failure"))
        for r in rows:
            self.assertNotIn("pend", r["interpretation"])
            self.assertNotIn("udget", r["interpretation"])
        self.assertNotIn("pend", pulse_core.interpret_portfolio(rows))

    def test_default_behaviour_is_unchanged_with_budget(self):
        rows = pulse_core.build_rows(gh_row(), budget_row(planned=10000, spent=5000))
        self.assertEqual(rows[0]["budget_flag"], "on track")
        self.assertIn("Spend is on track", rows[0]["interpretation"])

    def test_load_and_merge_without_a_budget_path_tracks_no_budget(self):
        import json, tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "pull.json")
        rec = gh_row()["test/repo"]
        rec["repo"] = "test/repo"
        with open(path, "w") as f:
            json.dump([rec], f)
        rows = pulse_core.load_and_merge(path)
        self.assertEqual(rows[0]["budget_flag"], "NOT TRACKED")


class DeriveDecisionsTests(unittest.TestCase):
    def _titles(self, items):
        return [i["title"] for i in items]

    def test_failing_build_is_critical_and_cites_its_evidence(self):
        items = pulse_core.derive_decisions(_rows(dict(repo="a/a", ci_status="failure", days_since_commit=8, prs_merged=16)))
        self.assertEqual(items[0]["severity"], "critical")
        self.assertIn("a/a", items[0]["title"])
        self.assertIn("8 days", " ".join(items[0]["evidence"]))
        self.assertIn("16 PRs", " ".join(items[0]["evidence"]))
        self.assertIsNotNone(items[0]["caveat"])

    def test_critical_items_come_before_watch_and_clear(self):
        items = pulse_core.derive_decisions(_rows(
            dict(repo="ok/ok"),
            dict(repo="old/old", stale=True, days_since_commit=40),
            dict(repo="red/red", ci_status="failure"),
        ))
        self.assertEqual([i["severity"] for i in items], ["critical", "watch", "clear"])

    def test_stale_under_a_year_is_a_check_on_it_question(self):
        items = pulse_core.derive_decisions(_rows(dict(repo="q/q", stale=True, days_since_commit=40)))
        self.assertIn("gone quiet", items[0]["title"])

    def test_stale_over_a_year_is_an_archive_question(self):
        items = pulse_core.derive_decisions(_rows(dict(repo="o/o", stale=True, days_since_commit=500)))
        self.assertIn("over a year", items[0]["title"])
        self.assertIn("archive", items[0]["decision"])

    def test_year_boundary_is_exclusive(self):
        at = pulse_core.derive_decisions(_rows(dict(repo="o/o", stale=True, days_since_commit=pulse_core.STALE_ARCHIVE_CANDIDATE_DAYS)))
        over = pulse_core.derive_decisions(_rows(dict(repo="o/o", stale=True, days_since_commit=pulse_core.STALE_ARCHIVE_CANDIDATE_DAYS + 1)))
        self.assertIn("gone quiet", at[0]["title"])
        self.assertIn("over a year", over[0]["title"])

    def test_open_work_with_no_merges_needs_both_conditions(self):
        n = pulse_core.BACKLOG_NO_THROUGHPUT_OPEN_ISSUES
        both = pulse_core.derive_decisions(_rows(dict(repo="b/b", open_issues=n, prs_merged=0)))
        many_but_merging = pulse_core.derive_decisions(_rows(dict(repo="b/b", open_issues=n, prs_merged=2)))
        few_no_merges = pulse_core.derive_decisions(_rows(dict(repo="b/b", open_issues=n - 1, prs_merged=0)))
        self.assertTrue(any("no merges" in t for t in self._titles(both)))
        self.assertFalse(any("no merges" in t for t in self._titles(many_but_merging)))
        self.assertFalse(any("no merges" in t for t in self._titles(few_no_merges)))

    def test_a_project_is_not_listed_twice_for_backlog(self):
        items = pulse_core.derive_decisions(_rows(
            dict(repo="b/b", open_issues=50, prs_merged=0, tickets_opened=40, tickets_closed=1)))
        backlog_items = [i for i in items if "growing" in i["title"] or "no merges" in i["title"]]
        self.assertEqual(len(backlog_items), 1)

    def test_growing_backlog_with_merges_is_its_own_item(self):
        items = pulse_core.derive_decisions(_rows(
            dict(repo="g/g", open_issues=10, prs_merged=5, tickets_opened=20, tickets_closed=2)))
        self.assertTrue(any("growing backlog" in t for t in self._titles(items)))

    def test_all_clear_gives_a_single_no_action_item(self):
        items = pulse_core.derive_decisions(_rows(dict(repo="a/a"), dict(repo="b/b")))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["severity"], "clear")
        self.assertEqual(items[0]["decision"], "None this cycle.")

    def test_unpulled_repo_is_a_data_gap_not_a_clean_bill(self):
        rows = pulse_core.build_rows({}, {"x/x": {"planned": 1, "spent": 1, "notes": ""}})
        items = pulse_core.derive_decisions(rows)
        self.assertEqual([i["severity"] for i in items], ["unknown"])
        self.assertIn("x/x", items[0]["evidence"][0])

    def test_wording_is_plain_english_for_one_and_many(self):
        one = pulse_core.derive_decisions(_rows(dict(repo="a/a", ci_status="failure", days_since_commit=1, prs_merged=1)))
        self.assertIn("1 day since", " ".join(one[0]["evidence"]))
        self.assertIn("1 PR merged", " ".join(one[0]["evidence"]))
        many = pulse_core.derive_decisions(_rows(dict(repo="a/a", stale=True, days_since_commit=40),
                                                 dict(repo="b/b", stale=True, days_since_commit=50)))
        self.assertTrue(many[0]["title"].startswith("2 projects"))
        single = pulse_core.derive_decisions(_rows(dict(repo="a/a", stale=True, days_since_commit=40)))
        self.assertTrue(single[0]["title"].startswith("1 project "))

    def test_no_machine_style_plurals_anywhere_in_the_output(self):
        rows = _rows(dict(repo="a/a", ci_status="failure"), dict(repo="b/b", stale=True, days_since_commit=500),
                     dict(repo="c/c", open_issues=40, prs_merged=0), dict(repo="d/d"))
        text = " ".join(str(v) for i in pulse_core.derive_decisions(rows) for v in i.values())
        text += pulse_core.interpret_portfolio(rows) + " ".join(r["interpretation"] for r in rows)
        self.assertNotIn("(s)", text)

    def test_empty_portfolio_gives_no_decisions(self):
        self.assertEqual(pulse_core.derive_decisions([]), [])


class PageLimitTests(unittest.TestCase):
    """Counts come from one page of results. A count read from a full page
    is a lower bound, and the rows must say so rather than present it as exact."""

    def test_total_at_or_above_one_page_marks_open_issues_as_capped(self):
        r = _rows(dict(repo="big/big", open_issues=47, open_issues_total_field_includes_prs=7594))[0]
        self.assertTrue(r["open_issues_capped"])

    def test_total_below_one_page_is_exact(self):
        r = _rows(dict(repo="small/small", open_issues=5, open_issues_total_field_includes_prs=56))[0]
        self.assertFalse(r["open_issues_capped"])

    def test_total_of_exactly_one_page_counts_as_capped(self):
        r = _rows(dict(repo="edge/edge", open_issues=40, open_issues_total_field_includes_prs=pulse_core.LIST_PAGE_SIZE))[0]
        self.assertTrue(r["open_issues_capped"])

    def test_recorded_flag_wins_over_the_total(self):
        r = _rows(dict(repo="x/x", open_issues=3, open_issues_capped=False, open_issues_total_field_includes_prs=7594))[0]
        self.assertFalse(r["open_issues_capped"])
        r = _rows(dict(repo="y/y", open_issues=3, open_issues_capped=True))[0]
        self.assertTrue(r["open_issues_capped"])

    def test_no_total_and_no_flag_is_not_marked(self):
        self.assertFalse(_rows(dict(repo="z/z"))[0]["open_issues_capped"])

    def test_missing_ticket_and_pr_flags_are_unknown_not_false(self):
        r = _rows(dict(repo="old/pull"))[0]
        self.assertIsNone(r["tickets_capped"])
        self.assertIsNone(r["prs_merged_capped"])

    def test_recorded_ticket_and_pr_flags_are_carried_through(self):
        r = _rows(dict(repo="new/pull", tickets_capped=True, prs_merged_capped=False))[0]
        self.assertIs(r["tickets_capped"], True)
        self.assertIs(r["prs_merged_capped"], False)

    def test_page_size_constant_matches_the_pull(self):
        import github_status_pull
        self.assertEqual(pulse_core.LIST_PAGE_SIZE, github_status_pull.LIST_PAGE_SIZE)

    def test_decision_evidence_says_at_least_for_a_capped_count(self):
        items = pulse_core.derive_decisions(_rows(dict(
            repo="big/big", open_issues=47, prs_merged=0, open_issues_total_field_includes_prs=7594)))
        stuck = [i for i in items if "no merges" in i["title"]][0]
        self.assertIn("at least 47 open issues", stuck["evidence"][0])

    def test_decision_evidence_is_plain_for_an_exact_count(self):
        items = pulse_core.derive_decisions(_rows(dict(
            repo="small/small", open_issues=30, prs_merged=0, open_issues_total_field_includes_prs=40)))
        stuck = [i for i in items if "no merges" in i["title"]][0]
        self.assertNotIn("at least", stuck["evidence"][0])
        self.assertIn("30 open issues", stuck["evidence"][0])

    def test_position_statement_says_at_least_for_capped_counts(self):
        r = _rows(dict(repo="big/big", open_issues=47, tickets_opened=48, tickets_closed=14,
                       tickets_capped=True, open_issues_total_field_includes_prs=7594))[0]
        text = pulse_core.interpret_row(r)
        self.assertIn("at least 47 open in total", text)
        # Both ticket counts are floors, so no growth claim is made from them.
        self.assertIn("could not be determined", text)
        self.assertIn("at least 48 opened and at least 14 closed were read", text)
        self.assertNotIn("grew", text)


class DecisionWordingTests(unittest.TestCase):
    """The decision line must agree with the number of projects in the title:
    'each' and 'these' are wrong for a single project."""

    def _decision(self, specs, title_part):
        items = pulse_core.derive_decisions(_rows(*specs))
        return [i for i in items if title_part in i["title"]][0]["decision"]

    def test_one_archive_candidate_reads_as_singular(self):
        d = self._decision([dict(repo="a/a", stale=True, days_since_commit=500)], "over a year")
        self.assertIn("retire it", d)
        self.assertNotIn("each", d)

    def test_two_archive_candidates_read_as_plural(self):
        d = self._decision([dict(repo="a/a", stale=True, days_since_commit=500),
                            dict(repo="b/b", stale=True, days_since_commit=600)], "over a year")
        self.assertIn("each", d)

    def test_one_quiet_project_reads_as_singular(self):
        d = self._decision([dict(repo="a/a", stale=True, days_since_commit=40)], "gone quiet")
        self.assertNotIn("each", d)
        self.assertTrue(d.startswith("Confirm it is finished"))

    def test_two_quiet_projects_read_as_plural(self):
        d = self._decision([dict(repo="a/a", stale=True, days_since_commit=40),
                            dict(repo="b/b", stale=True, days_since_commit=50)], "gone quiet")
        self.assertTrue(d.startswith("For each"))

    def test_one_stuck_project_reads_as_singular(self):
        d = self._decision([dict(repo="a/a", open_issues=30, prs_merged=0)], "no merges")
        self.assertIn("for it", d)
        self.assertNotIn("these", d)

    def test_two_stuck_projects_read_as_plural(self):
        d = self._decision([dict(repo="a/a", open_issues=30, prs_merged=0),
                            dict(repo="b/b", open_issues=40, prs_merged=0)], "no merges")
        self.assertIn("for these", d)


class CappedConclusionTests(unittest.TestCase):
    """A count read from a full page is a floor. A difference of two floors,
    or a zero read from a full page, supports no conclusion, so none is drawn."""

    def _titles(self, *specs):
        return [i["title"] for i in pulse_core.derive_decisions(_rows(*specs))]

    def test_capped_tickets_have_no_net(self):
        r = _rows(dict(repo="a/a", tickets_opened=50, tickets_closed=3, tickets_capped=True))[0]
        self.assertIsNone(r["ticket_net"])

    def test_uncapped_and_unknown_tickets_still_have_a_net(self):
        r = _rows(dict(repo="a/a", tickets_opened=50, tickets_closed=3, tickets_capped=False))[0]
        self.assertEqual(r["ticket_net"], 47)
        r = _rows(dict(repo="b/b", tickets_opened=50, tickets_closed=3))[0]
        self.assertEqual(r["ticket_net"], 47)

    def test_capped_tickets_do_not_raise_the_risk_tier(self):
        r = _rows(dict(repo="a/a", tickets_opened=50, tickets_closed=0, tickets_capped=True))[0]
        self.assertEqual(r["risk_tier"], "clear")

    def test_capped_tickets_are_never_called_growing_in_the_position(self):
        text = _rows(dict(repo="a/a", tickets_opened=50, tickets_closed=0, tickets_capped=True))[0]["interpretation"]
        self.assertNotIn("grew", text)
        self.assertNotIn("shrank", text)
        self.assertNotIn("balanced", text)
        self.assertIn("could not be determined", text)

    def test_capped_tickets_are_never_a_growing_backlog_decision(self):
        titles = self._titles(dict(repo="a/a", tickets_opened=50, tickets_closed=0, tickets_capped=True))
        self.assertFalse([t for t in titles if "growing backlog" in t])

    def test_exact_tickets_are_still_a_growing_backlog_decision(self):
        titles = self._titles(dict(repo="a/a", tickets_opened=50, tickets_closed=0, tickets_capped=False))
        self.assertTrue([t for t in titles if "growing backlog" in t])

    def test_capped_zero_merges_is_not_a_no_merges_decision(self):
        titles = self._titles(dict(repo="a/a", open_issues=40, prs_merged=0, prs_merged_capped=True))
        self.assertFalse([t for t in titles if "no merges" in t])

    def test_uncapped_zero_merges_still_is(self):
        titles = self._titles(dict(repo="a/a", open_issues=40, prs_merged=0, prs_merged_capped=False))
        self.assertTrue([t for t in titles if "no merges" in t])

    def test_a_conclusion_left_open_is_stated_not_silently_dropped(self):
        items = pulse_core.derive_decisions(_rows(
            dict(repo="a/a", open_issues=40, prs_merged=0, prs_merged_capped=True, tickets_capped=True)))
        left = [i for i in items if "left open" in i["title"]][0]
        self.assertEqual(left["severity"], "unknown")
        self.assertIn("ticket flow and whether any PRs are merging", left["evidence"][0])
        self.assertIn("minimums", left["caveat"])

    def test_nothing_left_open_when_nothing_is_capped(self):
        self.assertFalse([t for t in self._titles(dict(repo="a/a", tickets_capped=False, prs_merged_capped=False))
                          if "left open" in t])

    def test_capped_merges_above_zero_leave_nothing_open(self):
        # At least 8 merged is still true, so "shipping" stands.
        self.assertFalse([t for t in self._titles(dict(repo="a/a", prs_merged=8, prs_merged_capped=True))
                          if "left open" in t])

    def test_left_open_item_wording_is_singular_for_one_project(self):
        items = pulse_core.derive_decisions(_rows(dict(repo="a/a", tickets_capped=True)))
        left = [i for i in items if "left open" in i["title"]][0]
        self.assertTrue(left["title"].startswith("1 project with"))
        self.assertIn("matter for it", left["decision"])

    def test_portfolio_headline_leaves_capped_projects_out_of_the_totals(self):
        rows = _rows(dict(repo="a/a", tickets_opened=500, tickets_closed=1, tickets_capped=True),
                     dict(repo="b/b", tickets_opened=10, tickets_closed=2, tickets_capped=False))
        text = pulse_core.interpret_portfolio(rows)
        self.assertIn("Ticket flow across the 1 project with complete ticket counts: 10 opened against 2 closed "
                      "this cycle (net +8). The backlog grew in b/b (10 opened against 2 closed).", text)
        self.assertIn("1 project is left out because its ticket counts reached the page limit: a/a", text)
        self.assertNotIn("500", text)
        self.assertNotIn("510", text)

    def test_portfolio_headline_when_every_project_is_capped(self):
        rows = _rows(dict(repo="a/a", tickets_capped=True), dict(repo="b/b", tickets_capped=True))
        text = pulse_core.interpret_portfolio(rows)
        self.assertIn("could not be determined", text)
        self.assertNotIn("growing", text)

    def test_portfolio_headline_when_nothing_is_capped(self):
        rows = _rows(dict(repo="a/a", tickets_opened=10, tickets_closed=2, tickets_capped=False),
                     dict(repo="b/b", tickets_opened=5, tickets_closed=5))
        text = pulse_core.interpret_portfolio(rows)
        self.assertIn("Ticket flow portfolio-wide: 15 opened against 7 closed this cycle (net +8). "
                      "The backlog grew in a/a (10 opened against 2 closed); no other project moved by 5 or more.", text)
        self.assertNotIn("left out", text)

    def test_the_29_nov_record_draws_no_conclusion_from_a_floor(self):
        """The first pull that recorded the page-limit flags (29 Nov 2026,
        16:42Z). The previous page said 'ticket backlog is growing
        portfolio-wide, 78 opened against 35 closed' and listed Hello-World
        under 'no merges'. Both rested on floors."""
        rows = _rows(
            dict(repo="github/gitignore", open_issues=0, tickets_opened=0, tickets_closed=0, prs_merged=19,
                 open_issues_capped=False, tickets_capped=False, prs_merged_capped=True,
                 open_issues_total_field_includes_prs=16),
            dict(repo="octocat/Hello-World", stale=True, days_since_commit=5380, open_issues=45,
                 tickets_opened=45, tickets_closed=14, prs_merged=0,
                 open_issues_capped=True, tickets_capped=True, prs_merged_capped=True,
                 open_issues_total_field_includes_prs=7597),
            dict(repo="pallets/flask", stale=True, days_since_commit=30, open_issues=1, tickets_opened=12,
                 tickets_closed=12, prs_merged=1, open_issues_capped=False, tickets_capped=False,
                 prs_merged_capped=False, open_issues_total_field_includes_prs=4),
            dict(repo="psf/requests", stale=True, days_since_commit=33, open_issues=49, tickets_opened=13,
                 tickets_closed=1, prs_merged=0, open_issues_capped=True, tickets_capped=False,
                 prs_merged_capped=False, open_issues_total_field_includes_prs=258),
            dict(repo="tiangolo/fastapi", ci_status="failure", days_since_commit=10, open_issues=1,
                 tickets_opened=8, tickets_closed=8, prs_merged=8, open_issues_capped=False,
                 tickets_capped=True, prs_merged_capped=True, open_issues_total_field_includes_prs=48),
        )
        text = pulse_core.interpret_portfolio(rows)
        self.assertNotIn("78", text)
        self.assertIn("25 opened against 13 closed", text)
        items = pulse_core.derive_decisions(rows)
        stuck = [i for i in items if "no merges" in i["title"]][0]
        self.assertEqual(stuck["repos"], ["psf/requests"])
        left = [i for i in items if "left open" in i["title"]][0]
        self.assertEqual(sorted(left["repos"]), ["octocat/Hello-World", "tiangolo/fastapi"])
        by_repo = {r["repo"]: r for r in rows}
        self.assertNotIn("grew", by_repo["octocat/Hello-World"]["interpretation"])
        self.assertNotIn("at least 0", " ".join(" ".join(i["evidence"]) for i in items))


class HeadlineNamesTheProjectsThatMovedTests(unittest.TestCase):
    """The portfolio total says how the pool netted out, not which projects
    moved. Found on 8 Dec 2026: 'Ticket backlog is growing across the 3
    projects with complete ticket counts, 20 opened against 5 closed' when
    only psf/requests grew (16 against 1); flask was 4 against 4 and
    gitignore had no activity."""

    def _text(self, *specs):
        return pulse_core.interpret_portfolio(_rows(*specs))

    def test_the_8_dec_record_names_psf_requests_alone(self):
        text = self._text(
            dict(repo="github/gitignore", open_issues=0, tickets_opened=0, tickets_closed=0, prs_merged=18,
                 open_issues_capped=False, tickets_capped=False, prs_merged_capped=True),
            dict(repo="octocat/Hello-World", stale=True, days_since_commit=5389, open_issues=44,
                 tickets_opened=34, tickets_closed=6, prs_merged=0,
                 open_issues_capped=True, tickets_capped=True, prs_merged_capped=True),
            dict(repo="pallets/flask", stale=True, days_since_commit=38, open_issues=1, tickets_opened=4,
                 tickets_closed=4, prs_merged=0, open_issues_capped=False, tickets_capped=False,
                 prs_merged_capped=False),
            dict(repo="psf/requests", days_since_commit=4, open_issues=53, tickets_opened=16,
                 tickets_closed=1, prs_merged=1, open_issues_capped=True, tickets_capped=False,
                 prs_merged_capped=False),
            dict(repo="tiangolo/fastapi", days_since_commit=2, open_issues=1, tickets_opened=9,
                 tickets_closed=9, prs_merged=16, open_issues_capped=False, tickets_capped=True,
                 prs_merged_capped=True),
        )
        self.assertIn("Ticket flow across the 3 projects with complete ticket counts: "
                      "20 opened against 5 closed this cycle (net +15). "
                      "The backlog grew in psf/requests (16 opened against 1 closed); "
                      "no other project moved by 5 or more.", text)
        self.assertNotIn("is growing", text)
        self.assertNotIn("pallets/flask (", text)
        self.assertNotIn("github/gitignore (", text)

    def test_two_projects_that_grew_are_both_named(self):
        text = self._text(dict(repo="a/a", tickets_opened=10, tickets_closed=0),
                          dict(repo="b/b", tickets_opened=7, tickets_closed=1),
                          dict(repo="c/c", tickets_opened=1, tickets_closed=1))
        self.assertIn("The backlog grew in a/a (10 opened against 0 closed) and b/b (7 opened against 1 closed); "
                      "no other project moved by 5 or more.", text)

    def test_three_names_are_joined_with_commas_and_and(self):
        text = self._text(dict(repo="a/a", tickets_opened=6, tickets_closed=0),
                          dict(repo="b/b", tickets_opened=6, tickets_closed=0),
                          dict(repo="c/c", tickets_opened=6, tickets_closed=0))
        self.assertIn("grew in a/a (6 opened against 0 closed), b/b (6 opened against 0 closed) "
                      "and c/c (6 opened against 0 closed).", text)
        self.assertNotIn("no other project", text)

    def test_a_small_net_with_no_single_mover_says_so(self):
        text = self._text(dict(repo="a/a", tickets_opened=4, tickets_closed=1),
                          dict(repo="b/b", tickets_opened=4, tickets_closed=1),
                          dict(repo="c/c", tickets_opened=4, tickets_closed=1))
        self.assertIn("12 opened against 3 closed this cycle (net +9). No single project moved by 5 or more.", text)
        self.assertNotIn("The backlog grew", text)

    def test_a_shrinking_backlog_names_the_project_that_shrank(self):
        text = self._text(dict(repo="a/a", tickets_opened=1, tickets_closed=9),
                          dict(repo="b/b", tickets_opened=3, tickets_closed=3))
        self.assertIn("4 opened against 12 closed this cycle (net -8). "
                      "The backlog shrank in a/a (1 opened against 9 closed); no other project moved by 5 or more.", text)
        self.assertNotIn("shrinking", text)

    def test_one_project_up_and_one_down_are_both_named_even_when_the_net_is_small(self):
        text = self._text(dict(repo="a/a", tickets_opened=10, tickets_closed=2),
                          dict(repo="b/b", tickets_opened=2, tickets_closed=8))
        self.assertIn("(net +2)", text)
        self.assertIn("The backlog grew in a/a (10 opened against 2 closed). "
                      "It shrank in b/b (2 opened against 8 closed).", text)

    def test_a_net_of_zero_does_not_read_as_balanced_when_projects_moved(self):
        text = self._text(dict(repo="a/a", tickets_opened=9, tickets_closed=2),
                          dict(repo="b/b", tickets_opened=2, tickets_closed=9))
        self.assertIn("(net 0)", text)
        self.assertIn("The backlog grew in a/a", text)
        self.assertIn("It shrank in b/b", text)
        self.assertNotIn("balanced", text)

    def test_quiet_portfolio(self):
        text = self._text(dict(repo="a/a", tickets_opened=2, tickets_closed=2),
                          dict(repo="b/b", tickets_opened=0, tickets_closed=0))
        self.assertIn("2 opened against 2 closed this cycle (net 0). No single project moved by 5 or more.", text)

    def test_a_single_project_that_moved_has_no_trailing_clause_about_others(self):
        text = self._text(dict(repo="a/a", tickets_opened=10, tickets_closed=1))
        self.assertIn("The backlog grew in a/a (10 opened against 1 closed).", text)
        self.assertNotIn("no other project", text)

    def test_the_threshold_is_the_one_the_decision_cards_use(self):
        t = pulse_core.TICKET_BACKLOG_GROWTH_WATCH_THRESHOLD
        at = self._text(dict(repo="a/a", tickets_opened=t, tickets_closed=0))
        below = self._text(dict(repo="a/a", tickets_opened=t - 1, tickets_closed=0))
        self.assertIn("The backlog grew in a/a", at)
        self.assertNotIn("The backlog grew", below)

    def test_projects_named_in_the_headline_are_the_ones_the_decision_cards_name(self):
        rows = _rows(
            dict(repo="a/grower", open_issues=3, tickets_opened=12, tickets_closed=1, prs_merged=4),
            # many open issues, no merges: the cards list this under 'no merges', not 'growing'
            dict(repo="b/stuck-and-growing", open_issues=40, tickets_opened=9, tickets_closed=1, prs_merged=0,
                 open_issues_capped=False, prs_merged_capped=False),
            dict(repo="c/balanced", open_issues=2, tickets_opened=4, tickets_closed=4, prs_merged=2),
            dict(repo="d/shrinking", open_issues=2, tickets_opened=0, tickets_closed=8, prs_merged=2),
        )
        text = pulse_core.interpret_portfolio(rows)
        items = pulse_core.derive_decisions(rows)
        card_repos = set()
        for i in items:
            if "growing backlog" in i["title"] or "no merges" in i["title"]:
                card_repos |= set(i["repos"])
        t = pulse_core.TICKET_BACKLOG_GROWTH_WATCH_THRESHOLD
        grew = {r["repo"] for r in rows if r["ticket_net"] is not None and r["ticket_net"] >= t}
        self.assertEqual(grew, {"a/grower", "b/stuck-and-growing"})
        # every project the headline says grew is on a card, and nothing on the
        # growing card is missing from the headline
        self.assertTrue(grew <= card_repos)
        growing_card = [i for i in items if "growing backlog" in i["title"]]
        for i in growing_card:
            self.assertTrue(set(i["repos"]) <= grew)
        grew_clause = text.split("The backlog grew in ")[1].split(". ")[0].split("; no other")[0]
        for repo in grew:
            self.assertIn(repo, grew_clause)
        for repo in ("c/balanced", "d/shrinking"):
            self.assertNotIn(repo, grew_clause)


class SingularAndPluralOpeningTests(unittest.TestCase):
    """Found on 9 Dec 2026 rendering a one-repository deployment:
    'Of 1 tracked projects, 0 are active and 1 have gone stale.'"""

    def _open(self, *specs):
        return pulse_core.interpret_portfolio(_rows(*specs)).split(" Ticket")[0]

    def test_one_active_project(self):
        self.assertTrue(self._open(dict(repo="a/a")).startswith(
            "Of 1 tracked project, 1 is active and 0 have gone stale."))

    def test_one_stale_project(self):
        self.assertTrue(self._open(dict(repo="a/a", stale=True, days_since_commit=40)).startswith(
            "Of 1 tracked project, 0 are active and 1 has gone stale."))

    def test_several_projects_keep_the_plural(self):
        text = self._open(dict(repo="a/a"), dict(repo="b/b"), dict(repo="c/c", stale=True, days_since_commit=40))
        self.assertTrue(text.startswith("Of 3 tracked projects, 2 are active and 1 has gone stale."))

    def test_the_8_dec_wording_is_unchanged(self):
        text = self._open(*[dict(repo=f"r/{i}", stale=(i < 2), days_since_commit=40 if i < 2 else 3)
                            for i in range(5)])
        self.assertTrue(text.startswith("Of 5 tracked projects, 3 are active and 2 have gone stale."))


if __name__ == "__main__":
    unittest.main(verbosity=2)
