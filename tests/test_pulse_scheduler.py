"""
Tests — pulse_scheduler.py
==============================
Deterministic tests over hand-built timestamps and a stubbed change-check
function, same discipline as test_pulse_alert.py: reliably reproducing
"exactly 3 pulls landed in the last 24h" or "GitHub actually returned a
changed ETag" against anything real isn't practical, so the run history
and the network call are both built/mocked by hand here.

Run directly:
    python3 -m unittest tests.test_pulse_scheduler -v
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pulse_scheduler


def write_log(run_started_timestamps):
    """One run_started line per timestamp given (ISO8601 Z strings)."""
    f = tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False)
    for i, ts in enumerate(run_started_timestamps):
        f.write(json.dumps({
            "ts": ts, "run_id": f"r{i}", "event": "run_started", "repo": None,
            "tracked_repo_count": 5,
        }) + "\n")
    f.close()
    return f.name


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)


class DecideTests(unittest.TestCase):

    def setUp(self):
        self._log_path = None
        self._etag_path = None

    def tearDown(self):
        for p in (self._log_path, self._etag_path):
            if p and os.path.exists(p):
                os.remove(p)

    def _decide(self, timestamps, **kwargs):
        self._log_path = write_log([iso(t) for t in timestamps])
        self._etag_path = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        os.remove(self._etag_path)  # start with no cache file, like a fresh checkout
        return pulse_scheduler.decide(
            now=NOW, log_path=self._log_path, etag_cache_path=self._etag_path, **kwargs
        )

    def test_no_history_is_baseline_due(self):
        should_pull, reason, detail = self._decide([])
        self.assertTrue(should_pull)
        self.assertEqual(reason, "baseline_due")
        self.assertIsNone(detail["last_pull_at"])

    def test_last_pull_over_24h_ago_is_baseline_due(self):
        should_pull, reason, detail = self._decide([NOW - timedelta(hours=25)])
        self.assertTrue(should_pull)
        self.assertEqual(reason, "baseline_due")

    def test_last_pull_exactly_at_boundary_is_baseline_due(self):
        should_pull, reason, _ = self._decide([NOW - timedelta(hours=24)])
        self.assertTrue(should_pull)
        self.assertEqual(reason, "baseline_due")

    def test_tick_inside_the_grace_hour_takes_the_baseline_pull(self):
        # The 28 Nov tick landed at 16:35Z, 7 minutes short of 24h after a
        # pull at 16:42Z the day before would have been. Under a strict 24h
        # rule it skips and the next pull waits for the following tick.
        should_pull, reason, detail = self._decide([NOW - timedelta(hours=23, minutes=53)])
        self.assertTrue(should_pull)
        self.assertEqual(reason, "baseline_due")
        self.assertIn("allowing for late ticks", detail["reason_detail"])

    def test_tick_before_the_grace_hour_is_not_due(self):
        should_pull, reason, _ = self._decide([NOW - timedelta(hours=22, minutes=59)])
        self.assertFalse(should_pull)
        self.assertEqual(reason, "not_due")

    def test_grace_never_overrides_the_cap(self):
        # Three pulls in the trailing 24h: the cap still wins, grace or not.
        should_pull, reason, _ = self._decide([
            NOW - timedelta(hours=23, minutes=30),
            NOW - timedelta(hours=10),
            NOW - timedelta(hours=5),
        ])
        self.assertFalse(should_pull)
        self.assertEqual(reason, "cap_reached")

    def test_recent_pull_no_repos_checked_is_not_due(self):
        should_pull, reason, _ = self._decide([NOW - timedelta(hours=2)])
        self.assertFalse(should_pull)
        self.assertEqual(reason, "not_due")

    def test_recent_pull_no_change_detected_is_not_due(self):
        should_pull, reason, detail = self._decide(
            [NOW - timedelta(hours=2)],
            repos=["a/b", "c/d"],
            change_check_fn=lambda repo, cache: False,
        )
        self.assertFalse(should_pull)
        self.assertEqual(reason, "not_due")

    def test_not_due_message_states_the_real_threshold(self):
        # The due point is 23h (24h baseline less 1h grace). The message used
        # to say "< 24h baseline", which a tick at 23.5h would contradict.
        should_pull, reason, detail = self._decide(
            [NOW - timedelta(hours=9)],
            repos=["a/b"],
            change_check_fn=lambda repo, cache: False,
        )
        self.assertEqual(reason, "not_due")
        due = pulse_scheduler.BASELINE_INTERVAL_HOURS - pulse_scheduler.BASELINE_GRACE_HOURS
        self.assertIn(f"< {due}h", detail["reason_detail"])
        self.assertNotIn(f"< {pulse_scheduler.BASELINE_INTERVAL_HOURS}h baseline", detail["reason_detail"])

    def test_priority_message_states_the_real_threshold(self):
        should_pull, reason, detail = self._decide(
            [NOW - timedelta(hours=2)],
            repos=["a/b"],
            change_check_fn=lambda repo, cache: True,
        )
        self.assertEqual(reason, "priority_change_detected")
        due = pulse_scheduler.BASELINE_INTERVAL_HOURS - pulse_scheduler.BASELINE_GRACE_HOURS
        self.assertIn(f"< {due}h", detail["reason_detail"])

    def test_just_under_and_at_the_due_point(self):
        due = pulse_scheduler.BASELINE_INTERVAL_HOURS - pulse_scheduler.BASELINE_GRACE_HOURS
        under = self._decide([NOW - timedelta(hours=due, minutes=-1)], repos=["a/b"],
                             change_check_fn=lambda repo, cache: False)
        self.assertEqual(under[1], "not_due")
        at = self._decide([NOW - timedelta(hours=due)], repos=["a/b"],
                          change_check_fn=lambda repo, cache: False)
        self.assertEqual(at[1], "baseline_due")

    # --- the change cache is refreshed when the baseline pull is taken ---

    @staticmethod
    def _sha_check(sha_for):
        """A change check built on the real comparison, with the fetch stubbed."""
        return lambda repo, cache: pulse_scheduler.check_repo_changed(
            repo, cache, get_fn=lambda r: (200, sha_for[r]))

    def _cache(self):
        with open(self._etag_path) as f:
            return json.load(f)

    def test_baseline_pull_refreshes_the_saved_commit_shas(self):
        self._log_path = write_log([iso(NOW - timedelta(hours=30))])
        self._etag_path = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        with open(self._etag_path, "w") as f:
            json.dump({"sha:a/b": "old"}, f)
        should_pull, reason, detail = pulse_scheduler.decide(
            now=NOW, log_path=self._log_path, etag_cache_path=self._etag_path,
            repos=["a/b"], change_check_fn=self._sha_check({"a/b": "new"}))
        self.assertEqual(reason, "baseline_due")
        self.assertEqual(self._cache()["sha:a/b"], "new")
        self.assertEqual(detail["change_cache_refreshed"], ["a/b"])

    def test_a_commit_the_baseline_pull_already_read_is_not_flagged_next_tick(self):
        # The 2 Dec 2026 case: a commit landed, a baseline pull read it, and
        # the next tick flagged it as new and pulled again.
        self._log_path = write_log([iso(NOW - timedelta(hours=40))])
        self._etag_path = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        with open(self._etag_path, "w") as f:
            json.dump({"sha:a/b": "old"}, f)
        check = self._sha_check({"a/b": "new"})
        first = pulse_scheduler.decide(now=NOW, log_path=self._log_path,
                                       etag_cache_path=self._etag_path, repos=["a/b"], change_check_fn=check)
        self.assertEqual(first[1], "baseline_due")
        os.remove(self._log_path)
        self._log_path = write_log([iso(NOW - timedelta(hours=40)), iso(NOW)])  # the pull ran
        second = pulse_scheduler.decide(now=NOW + timedelta(hours=3), log_path=self._log_path,
                                        etag_cache_path=self._etag_path, repos=["a/b"], change_check_fn=check)
        self.assertEqual(second[1], "not_due")
        self.assertEqual(second[2]["changed_repos"], [])

    def test_a_commit_after_the_baseline_check_is_still_caught(self):
        self._log_path = write_log([iso(NOW - timedelta(hours=40))])
        self._etag_path = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        with open(self._etag_path, "w") as f:
            json.dump({"sha:a/b": "old"}, f)
        pulse_scheduler.decide(now=NOW, log_path=self._log_path, etag_cache_path=self._etag_path,
                               repos=["a/b"], change_check_fn=self._sha_check({"a/b": "new"}))
        os.remove(self._log_path)
        self._log_path = write_log([iso(NOW - timedelta(hours=40)), iso(NOW)])
        later = pulse_scheduler.decide(now=NOW + timedelta(hours=3), log_path=self._log_path,
                                       etag_cache_path=self._etag_path, repos=["a/b"],
                                       change_check_fn=self._sha_check({"a/b": "newer"}))
        self.assertEqual(later[1], "priority_change_detected")
        self.assertEqual(later[2]["changed_repos"], ["a/b"])

    def test_baseline_ignores_what_the_refresh_found_changed(self):
        # The refresh is bookkeeping: it never changes why a pull is happening.
        should_pull, reason, detail = self._decide(
            [NOW - timedelta(hours=30)], repos=["a/b"], change_check_fn=lambda repo, cache: True)
        self.assertEqual(reason, "baseline_due")
        self.assertNotIn("changed_repos", detail)

    def test_an_unknown_check_at_baseline_leaves_the_cache_alone(self):
        self._log_path = write_log([iso(NOW - timedelta(hours=30))])
        self._etag_path = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        with open(self._etag_path, "w") as f:
            json.dump({"sha:a/b": "old"}, f)
        failing = lambda repo, cache: pulse_scheduler.check_repo_changed(repo, cache, get_fn=lambda r: (500, None))
        should_pull, reason, detail = pulse_scheduler.decide(
            now=NOW, log_path=self._log_path, etag_cache_path=self._etag_path,
            repos=["a/b"], change_check_fn=failing)
        self.assertEqual(reason, "baseline_due")
        self.assertEqual(self._cache()["sha:a/b"], "old")
        self.assertEqual(detail["change_cache_refreshed"], [])

    def test_a_failing_refresh_never_stops_the_baseline_pull(self):
        def boom(repo, cache):
            raise RuntimeError("network down")
        should_pull, reason, detail = self._decide(
            [NOW - timedelta(hours=30)], repos=["a/b"], change_check_fn=boom)
        self.assertTrue(should_pull)
        self.assertEqual(reason, "baseline_due")
        self.assertEqual(detail["change_cache_refreshed"], [])

    def test_a_pull_blocked_by_the_cap_does_not_refresh_the_cache(self):
        # If the cap stops the pull, the change must stay flagged for a later tick.
        calls = []
        times = [NOW - timedelta(hours=h) for h in (1, 3, 5)]
        should_pull, reason, detail = self._decide(
            times, repos=["a/b"], change_check_fn=lambda repo, cache: calls.append(repo))
        self.assertEqual(reason, "cap_reached")
        self.assertEqual(calls, [])
        self.assertNotIn("change_cache_refreshed", detail)

    def test_no_repos_means_no_refresh(self):
        should_pull, reason, detail = self._decide([NOW - timedelta(hours=30)])
        self.assertEqual(reason, "baseline_due")
        self.assertNotIn("change_cache_refreshed", detail)

    def test_recent_pull_with_change_is_priority_trigger(self):
        should_pull, reason, detail = self._decide(
            [NOW - timedelta(hours=2)],
            repos=["a/b", "c/d"],
            change_check_fn=lambda repo, cache: repo == "a/b",
        )
        self.assertTrue(should_pull)
        self.assertEqual(reason, "priority_change_detected")
        self.assertEqual(detail["changed_repos"], ["a/b"])
        self.assertEqual(detail["unknown_repos"], [])

    def test_unknown_change_result_never_triggers_a_pull(self):
        # A blocked/failed conditional check must never be mistaken for a
        # change — it can only ever fall back to the 24h baseline.
        should_pull, reason, detail = self._decide(
            [NOW - timedelta(hours=2)],
            repos=["a/b", "c/d"],
            change_check_fn=lambda repo, cache: None,
        )
        self.assertFalse(should_pull)
        self.assertEqual(reason, "not_due")
        self.assertEqual(sorted(detail["unknown_repos"]), ["a/b", "c/d"])

    def test_cap_reached_blocks_baseline_and_priority_both(self):
        # 3 pulls inside the trailing 24h window (even though the most
        # recent is still recent, well under the baseline on its own) —
        # the cap must win even against a confirmed detected change.
        timestamps = [NOW - timedelta(hours=20), NOW - timedelta(hours=10), NOW - timedelta(hours=1)]
        should_pull, reason, detail = self._decide(
            timestamps,
            repos=["a/b"],
            change_check_fn=lambda repo, cache: True,  # would otherwise trigger
        )
        self.assertFalse(should_pull)
        self.assertEqual(reason, "cap_reached")
        self.assertEqual(detail["pulls_in_last_24h"], 3)

    def test_cap_counts_only_the_trailing_window_not_all_history(self):
        # One pull 30h ago (outside the 24h window) plus two inside it —
        # only the two inside count toward the cap, so one more is allowed.
        timestamps = [NOW - timedelta(hours=30), NOW - timedelta(hours=10), NOW - timedelta(hours=1)]
        should_pull, reason, detail = self._decide(timestamps)
        self.assertEqual(detail["pulls_in_last_24h"], 2)
        self.assertFalse(should_pull)  # most recent pull was 1h ago, baseline not due, no repos checked
        self.assertEqual(reason, "not_due")

    def test_failed_pulls_still_count_toward_the_cap(self):
        # run_started is logged unconditionally, whether or not the pull
        # went on to succeed — a failed attempt still spent quota.
        timestamps = [NOW - timedelta(hours=20), NOW - timedelta(hours=10), NOW - timedelta(hours=1)]
        _, reason, detail = self._decide(timestamps)
        self.assertEqual(reason, "cap_reached")


class LoadRunStartedTimesTests(unittest.TestCase):

    def test_ignores_non_run_started_events(self):
        path = write_log([])
        with open(path, "a") as f:
            f.write(json.dumps({"ts": iso(NOW), "run_id": "r1", "event": "run_finished", "repo": None}) + "\n")
        try:
            self.assertEqual(pulse_scheduler._load_run_started_times(path), [])
        finally:
            os.remove(path)

    def test_skips_malformed_lines(self):
        path = write_log([iso(NOW)])
        with open(path, "a") as f:
            f.write("not valid json\n")
        try:
            times = pulse_scheduler._load_run_started_times(path)
            self.assertEqual(len(times), 1)
        finally:
            os.remove(path)

    def test_missing_log_file_is_empty_not_fatal(self):
        self.assertEqual(pulse_scheduler._load_run_started_times("/nonexistent/path.jsonl"), [])

    def test_results_are_sorted(self):
        path = write_log([iso(NOW), iso(NOW - timedelta(hours=5)), iso(NOW - timedelta(hours=1))])
        try:
            times = pulse_scheduler._load_run_started_times(path)
            self.assertEqual(times, sorted(times))
        finally:
            os.remove(path)


class CheckRepoChangedTests(unittest.TestCase):
    """The commit-SHA comparison, with the network call itself stubbed."""

    @staticmethod
    def _get(status, sha):
        return lambda repo: (status, sha)

    def test_same_sha_as_last_tick_is_not_changed(self):
        cache = {"sha:a/b": "abc123"}
        self.assertFalse(pulse_scheduler.check_repo_changed("a/b", cache, get_fn=self._get(200, "abc123")))
        self.assertEqual(cache["sha:a/b"], "abc123")

    def test_different_sha_is_changed_and_updates_cache(self):
        cache = {"sha:a/b": "old-sha"}
        self.assertTrue(pulse_scheduler.check_repo_changed("a/b", cache, get_fn=self._get(200, "new-sha")))
        self.assertEqual(cache["sha:a/b"], "new-sha")

    def test_first_observation_records_sha_and_is_not_a_change(self):
        cache = {}
        self.assertFalse(pulse_scheduler.check_repo_changed("a/b", cache, get_fn=self._get(200, "abc123")))
        self.assertEqual(cache["sha:a/b"], "abc123")

    def test_change_is_reported_once_then_quiet(self):
        cache = {}
        results = [pulse_scheduler.check_repo_changed("a/b", cache, get_fn=self._get(200, sha))
                   for sha in ("v1", "v2", "v2")]
        self.assertEqual(results, [False, True, False])

    def test_values_saved_under_earlier_schemes_are_ignored(self):
        # Bare repo-name keys (repo-record ETags) and `commits:` keys
        # (commit-list ETags) must never be compared against a SHA; a repo
        # with only those entries counts as a first observation.
        cache = {"a/b": "W/\"legacy\"", "commits:a/b": "W/\"etag\""}
        self.assertFalse(pulse_scheduler.check_repo_changed("a/b", cache, get_fn=self._get(200, "abc123")))
        self.assertEqual(cache["sha:a/b"], "abc123")

    def test_etag_churn_with_same_commit_is_not_a_change(self):
        # Regression for the hosted tick at 2026-11-26T07:26Z: the ETag
        # changed on every repo with no new commit. The check never sees
        # or sends an ETag now; only the SHA decides.
        cache = {"sha:octocat/Hello-World": "sha-of-a-long-dormant-repo"}
        result = pulse_scheduler.check_repo_changed(
            "octocat/Hello-World", cache, get_fn=self._get(200, "sha-of-a-long-dormant-repo"))
        self.assertFalse(result)

    def test_failed_request_is_unknown_and_leaves_cache_alone(self):
        cache = {"sha:a/b": "abc123"}
        self.assertIsNone(pulse_scheduler.check_repo_changed("a/b", cache, get_fn=self._get(None, None)))
        self.assertEqual(cache["sha:a/b"], "abc123")

    def test_unexpected_status_is_unknown_not_changed(self):
        self.assertIsNone(pulse_scheduler.check_repo_changed("a/b", {}, get_fn=self._get(500, None)))

    def test_ok_status_without_a_sha_is_unknown(self):
        self.assertIsNone(pulse_scheduler.check_repo_changed("a/b", {}, get_fn=self._get(200, None)))


class FetchLatestShaTests(unittest.TestCase):
    """The HTTP wrapper, with requests.get stubbed."""

    class _Resp:
        def __init__(self, status, body=None, bad_json=False):
            self.status_code, self._body, self._bad = status, body, bad_json

        def json(self):
            if self._bad:
                raise ValueError("not json")
            return self._body

    def _run(self, resp=None, exc=None):
        def fake_get(*a, **k):
            if exc:
                raise exc
            return resp
        with mock.patch.object(pulse_scheduler.requests, "get", fake_get):
            return pulse_scheduler._fetch_latest_sha("a/b")

    def test_reads_sha_from_first_commit(self):
        self.assertEqual(self._run(self._Resp(200, [{"sha": "abc"}, {"sha": "def"}])), (200, "abc"))

    def test_empty_list_is_unknown(self):
        self.assertEqual(self._run(self._Resp(200, [])), (None, None))

    def test_malformed_body_is_unknown(self):
        self.assertEqual(self._run(self._Resp(200, bad_json=True)), (None, None))
        self.assertEqual(self._run(self._Resp(200, [{"no_sha": 1}])), (None, None))

    def test_http_error_status_is_passed_through(self):
        self.assertEqual(self._run(self._Resp(409)), (409, None))

    def test_network_error_is_unknown(self):
        import requests
        self.assertEqual(self._run(exc=requests.exceptions.ConnectionError("x")), (None, None))


class TriggerTests(unittest.TestCase):
    def test_reads_the_github_event_name(self):
        with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule"}):
            self.assertEqual(pulse_scheduler._trigger(), "schedule")

    def test_manual_dispatch_is_distinguishable_from_schedule(self):
        with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch"}):
            self.assertEqual(pulse_scheduler._trigger(), "workflow_dispatch")

    def test_defaults_to_local_outside_actions(self):
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_EVENT_NAME"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(pulse_scheduler._trigger(), "local")

    def test_main_writes_the_trigger_into_the_decision(self):
        tmp = tempfile.mkdtemp()
        decision_path = os.path.join(tmp, "d.json")
        logged = {}
        fake_detail = {"checked_at": "2026-11-27T00:00:00Z", "pulls_in_last_24h": 0, "cap": 3}
        with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule"}), \
             mock.patch.object(pulse_scheduler, "decide", lambda **k: (False, "not_due", dict(fake_detail))), \
             mock.patch.object(pulse_scheduler, "DECISION_PATH", decision_path), \
             mock.patch.object(pulse_scheduler.pulse_log, "log_event",
                               lambda run_id, event, **kw: logged.update(kw)):
            pulse_scheduler.main()
        self.assertEqual(logged.get("trigger"), "schedule")
        with open(decision_path) as f:
            self.assertEqual(json.load(f)["trigger"], "schedule")


if __name__ == "__main__":
    unittest.main()
