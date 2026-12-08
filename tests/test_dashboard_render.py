"""
Tests — generate_dashboard.py
===============================
Renders from in-memory rows and a synthetic log, then checks the HTML for
the things that would embarrass the page in front of a reader: stale claims,
invented spend, unescaped text, machine-style plurals.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import generate_dashboard
import pulse_core
import pulse_health

NOW = datetime(2026, 11, 27, 12, 0, 0, tzinfo=timezone.utc)


def _gh(repo, **kw):
    base = dict(repo=repo, default_branch="main", last_commit_date="2026-11-20T00:00:00Z",
                days_since_last_commit=5, stale=False, ci_status="success", open_issues=3,
                tickets_opened_recent=2, tickets_closed_recent=2, prs_merged_last_30d=4)
    base.update(kw)
    return base


def _render(gh_records, events=None, annotations=None, note="Demo scope note."):
    rows = pulse_core.build_rows({r["repo"]: r for r in gh_records}, {}, include_budget=False)
    health = pulse_health.summarize(events or [], NOW, annotations or {})
    return generate_dashboard.render_dashboard(
        rows, pulse_core.interpret_portfolio(rows), pulse_core.derive_decisions(rows),
        health, "2026-11-27 12:00", note)


class RenderTests(unittest.TestCase):
    def test_no_spend_or_budget_anywhere_on_the_page(self):
        out = _render([_gh("a/a"), _gh("b/b", ci_status="failure")])
        self.assertNotIn("$", out)
        self.assertNotIn("Spend", out)
        self.assertNotIn("Budget", out)

    def test_no_stale_fixture_claim(self):
        out = _render([_gh("a/a")])
        self.assertNotIn("test fixture", out)
        self.assertNotIn("not a full live pull", out)

    def test_scope_note_is_shown(self):
        self.assertIn("Demo scope note.", _render([_gh("a/a")]))

    def test_table_has_the_six_expected_columns(self):
        out = _render([_gh("a/a")])
        for col in ("Project", "Code health", "Last commit", "Open issues", "Tickets, 30d", "PRs merged, 30d"):
            self.assertIn(f">{col}<", out)

    def test_ticket_flow_is_shown_per_repo(self):
        out = _render([_gh("a/a", tickets_opened_recent=14, tickets_closed_recent=1)])
        self.assertIn("14↑ / 1↓", out)

    def test_decisions_section_and_evidence_are_present(self):
        out = _render([_gh("a/a", ci_status="failure")])
        self.assertIn("Decisions this data supports", out)
        self.assertIn("Failing build on a/a", out)

    def test_no_machine_style_plurals(self):
        out = _render([_gh("a/a", ci_status="failure"), _gh("b/b", stale=True, days_since_last_commit=40)])
        self.assertNotIn("(s)", out)

    def test_run_record_shows_trigger_when_recorded_and_says_so_when_not(self):
        ev = [
            {"ts": "2026-11-27T06:00:00Z", "event": "scheduler_decision", "reason": "not_due", "should_pull": False, "trigger": "schedule"},
            {"ts": "2026-11-27T10:00:00Z", "event": "scheduler_decision", "reason": "not_due", "should_pull": False},
        ]
        out = _render([_gh("a/a")], ev)
        self.assertIn("scheduled", out)
        self.assertIn("trigger not recorded", out)

    def test_annotated_decision_is_flagged_and_its_note_shown(self):
        ev = [{"ts": "2026-11-26T07:26:47Z", "event": "scheduler_decision", "reason": "priority_change_detected", "should_pull": True}]
        out = _render([_gh("a/a")], ev, {"2026-11-26T07:26:47Z": "Explained in the incident log."})
        self.assertIn("chip-flag", out)
        self.assertIn("Explained in the incident log.", out)

    def test_unannotated_early_pull_is_not_flagged(self):
        ev = [{"ts": "2026-11-27T07:00:00Z", "event": "scheduler_decision", "reason": "priority_change_detected", "should_pull": True}]
        out = _render([_gh("a/a")], ev)
        self.assertNotIn('class="chip chip-flag"', out)

    def test_text_from_data_files_is_escaped(self):
        ev = [{"ts": "2026-11-26T07:26:47Z", "event": "scheduler_decision", "reason": "not_due", "should_pull": False}]
        out = _render([_gh("a/a")], ev, {"2026-11-26T07:26:47Z": "<script>alert(1)</script>"})
        self.assertNotIn("<script>alert(1)</script>", out)
        self.assertIn("&lt;script&gt;", out)

    def test_empty_log_renders_without_error(self):
        out = _render([_gh("a/a")], [])
        self.assertIn("No decisions on record.", out)

    def test_stale_threshold_shown_is_the_real_one(self):
        import github_status_pull
        out = _render([_gh("a/a")])
        self.assertIn(f"more than {github_status_pull.STALENESS_THRESHOLD_DAYS} days", out)

    def test_cadence_statement_matches_scheduler_constants(self):
        import pulse_scheduler
        out = _render([_gh("a/a")])
        self.assertIn(f"never more than {pulse_scheduler.MAX_PULLS_PER_WINDOW} in any rolling {pulse_scheduler.ROLLING_WINDOW_HOURS} hours", out)

    def test_cadence_statement_agrees_with_the_due_time_shown(self):
        # The page used to say "every 24 hours" while showing a next-baseline
        # time 23h after the last pull.
        import pulse_scheduler
        out = _render([_gh("a/a")])
        due = int(pulse_scheduler.baseline_due_after().total_seconds() // 3600)
        self.assertIn(f"about every {pulse_scheduler.BASELINE_INTERVAL_HOURS} hours", out)
        self.assertIn(f"due {due} hours after the last pull", out)
        self.assertNotIn(f"baseline pull every {pulse_scheduler.BASELINE_INTERVAL_HOURS} hours", out)

    def test_main_runs_end_to_end_without_a_budget_file(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "pull_results.json"), "w") as f:
            json.dump([_gh("a/a")], f)
        with unittest.mock.patch.object(generate_dashboard, "__file__", os.path.join(d, "generate_dashboard.py")), \
             unittest.mock.patch.object(generate_dashboard.pulse_log, "LOG_PATH", os.path.join(d, "none.jsonl")):
            generate_dashboard.main()
        with open(os.path.join(d, "dashboard.html")) as f:
            self.assertIn("a/a", f.read())


import unittest.mock  # noqa: E402

class PageLimitRenderTests(unittest.TestCase):
    def test_capped_open_issues_are_marked_with_a_floor_sign(self):
        out = _render([_gh("big/big", open_issues=47, open_issues_total_field_includes_prs=7594)])
        self.assertIn("≥47", out)

    def test_exact_open_issues_are_not_marked(self):
        out = _render([_gh("small/small", open_issues=5, open_issues_total_field_includes_prs=56)])
        self.assertNotIn("≥5<", out)

    def test_capped_tickets_and_prs_are_marked_when_the_pull_recorded_it(self):
        out = _render([_gh("big/big", tickets_opened_recent=48, tickets_closed_recent=14,
                           tickets_capped=True, prs_merged_capped=True, prs_merged_last_30d=30)])
        self.assertIn("≥48↑ / ≥14↓", out)
        self.assertIn("≥30<", out)

    def test_limits_panel_names_the_repos_shown_as_lower_bounds(self):
        out = _render([_gh("big/big", open_issues=47, open_issues_total_field_includes_prs=7594)])
        self.assertIn("Shown with ≥ this cycle", out)
        self.assertIn("open issues for big/big", out)

    def test_limits_panel_always_states_the_page_limit(self):
        out = _render([_gh("a/a")])
        self.assertIn("one page of results", out)
        self.assertIn("lower bounds", out)

    def test_unrecorded_flags_are_disclosed_not_assumed_clean(self):
        out = _render([_gh("a/a")])
        self.assertIn("was not recorded for this pull", out)

    def test_recorded_flags_remove_the_unrecorded_disclosure(self):
        out = _render([_gh("a/a", tickets_capped=False, prs_merged_capped=False)])
        self.assertNotIn("was not recorded for this pull", out)
        self.assertNotIn("Shown with ≥ this cycle", out)


class RunRecordRenderTests(unittest.TestCase):
    def _events(self, trigger=None):
        e = {"ts": "2026-11-27T10:49:22Z", "event": "scheduler_decision", "reason": "baseline_due", "should_pull": True}
        if trigger:
            e["trigger"] = trigger
        return [e, {"ts": "2026-11-27T10:49:22Z", "event": "run_started"}]

    def test_pull_count_is_labelled_as_including_the_latest_pull(self):
        out = _render([_gh("a/a")], events=self._events())
        self.assertIn("counted including the latest pull", out)

    def test_untriggered_entries_get_an_explanatory_note(self):
        out = _render([_gh("a/a")], events=self._events())
        self.assertIn("Entries without a trigger label were recorded before", out)

    def test_no_trigger_note_when_every_entry_has_one(self):
        out = _render([_gh("a/a")], events=self._events(trigger="schedule"))
        self.assertNotIn("Entries without a trigger label", out)

    def test_info_annotation_is_shown_but_not_flagged(self):
        ann = {"2026-11-27T10:49:22Z": {"text": "Started manually by the owner.", "kind": "info"}}
        out = _render([_gh("a/a")], events=self._events(), annotations=ann)
        self.assertIn("Started manually by the owner.", out)
        self.assertNotIn('class="chip chip-flag"', out)

    def test_defect_annotation_is_flagged(self):
        ann = {"2026-11-27T10:49:22Z": "Early pull caused by a defect."}
        out = _render([_gh("a/a")], events=self._events(), annotations=ann)
        self.assertIn('class="chip chip-flag"', out)


class TickRecordRenderTests(unittest.TestCase):
    def _ev(self, *triggers):
        return [{"ts": f"2026-11-27T{h:02d}:00:00Z", "event": "scheduler_decision",
                 "reason": "not_due", "should_pull": False, **({"trigger": t} if t else {})}
                for h, t in zip((3, 6, 9), triggers)]

    def test_scheduled_ticks_are_shown_against_the_number_asked_for(self):
        out = _render([_gh("a/a")], events=self._ev("schedule", "schedule", "schedule"))
        self.assertIn("Scheduled ticks in last 24h", out)
        self.assertIn("3 of 8 asked for", out)

    def test_longest_gap_is_shown(self):
        out = _render([_gh("a/a")], events=self._ev("schedule", "schedule", "schedule"))
        self.assertIn("longest gap between decisions 3h", out)

    def test_manual_and_unlabelled_decisions_are_named_not_counted_as_scheduled(self):
        out = _render([_gh("a/a")], events=self._ev("workflow_dispatch", None, "schedule"))
        self.assertIn("1 of 8 asked for", out)
        self.assertIn("1 manual or other", out)
        self.assertIn("1 without a trigger label", out)

    def test_a_shortfall_is_not_called_a_failure(self):
        out = _render([_gh("a/a")], events=self._ev("schedule"))
        self.assertIn("means ticks are missing, not that any failed", out)

    def test_empty_log_still_renders_the_fact(self):
        out = _render([_gh("a/a")])
        self.assertIn("0 of 8 asked for", out)


class CappedConclusionRenderTests(unittest.TestCase):
    def test_capped_tickets_do_not_produce_a_growth_claim_on_the_page(self):
        out = _render([_gh("a/a", tickets_opened_recent=60, tickets_closed_recent=1, tickets_capped=True,
                           prs_merged_capped=False)])
        self.assertNotIn("backlog grew", out)
        self.assertNotIn("backlog is growing", out)
        self.assertNotIn("with a growing backlog", out)
        self.assertIn("could not be determined", out)

    def test_conclusion_left_open_is_shown_as_a_decision_card(self):
        out = _render([_gh("a/a", tickets_capped=True, prs_merged_capped=False)])
        self.assertIn("1 project with a conclusion left open", out)
        self.assertIn("The figures shown are minimums.", out)

    def test_no_such_card_when_nothing_is_capped(self):
        out = _render([_gh("a/a", tickets_capped=False, prs_merged_capped=False)])
        self.assertNotIn("conclusion left open", out)


class HeadlineOnThePageTests(unittest.TestCase):
    def test_the_page_names_the_project_that_grew_not_the_pool(self):
        out = _render([_gh("a/a", tickets_opened_recent=0, tickets_closed_recent=0),
                       _gh("b/b", tickets_opened_recent=4, tickets_closed_recent=4),
                       _gh("c/c", tickets_opened_recent=16, tickets_closed_recent=1)])
        self.assertIn("The backlog grew in c/c (16 opened against 1 closed); no other project moved by 5 or more.", out)
        self.assertNotIn("Ticket backlog is growing", out)


if __name__ == "__main__":
    unittest.main()
