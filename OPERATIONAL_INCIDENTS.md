# Operational Incident Log — Portfolio Pulse

**Document type:** A log of things that went wrong during actual,
unattended *operation* of this system — not during its build. This is
deliberately a separate file from `INCIDENT_LOG.md`, which records the
six defects this project's own build-time verification work found and
fixed before anything ran unattended. Conflating the two would overclaim
what either one is: `INCIDENT_LOG.md` is "we tested this and found real
bugs before shipping it"; this file is "this ran for real, unsupervised,
and here's what happened when it did." Different claims, kept in
different files on purpose.

**Current status: four entries, from the first hosted days (25 Nov to 4 Dec 2026).** The file
was created empty, and stayed empty until the project was hosted in a
public GitHub repository (25 Nov 2026) and its scheduler had run on real
ticks. All four entries below were found by reading the scheduler's
decision log (for the last, with the committed state files), not by an alert,
and no alert fired for any of them. That is
itself a finding: `pulse_alert.py` watches for crashed, failed and
repeatedly degraded runs, and a run that pulls when it should not have is
none of those. No new alert condition has been added for it. The dashboard's
run record now shows the decision history, which makes the pattern visible
to anyone looking, not alerted on.

Each entry has a fuller build-side account in `INCIDENT_LOG.md`
(addendum parts B, D, K and M, for OP-1 to OP-4), which is where the fix and its tests are
described. Nothing was backfilled: each entry below is tied to a
timestamped decision in `pulse_run_log.jsonl`.

**What belongs here, once real operation starts:** anything `pulse_alert.py`
actually fires on during a real unattended run (a total pull failure, a
degraded run, a repeated-failure pattern), plus anything else that goes
wrong in operation that the alerting logic didn't anticipate — those are
arguably the more valuable entries, since they'd be gaps in the
*monitoring* itself, not just the pipeline. Each entry should follow
`INCIDENT_LOG.md`'s format for consistency: what happened, how it was
found (which for this file will always be "a real alert fired" or "a
real user reported it," not "caught during build-time testing"), the
fix, and whether a new test or alert condition was added to catch a
repeat.

---

## Entries

### OP-1. An early pull decided on the first observation of each repo (2026-11-25 16:06Z)

- **What happened:** four minutes after the first baseline pull, the
  scheduler decided `priority_change_detected` with all five repos listed
  as changed, and pulled again (a second pull inside the first 24 hours).
- **How it was found:** the owner read `scheduler_last_decision.json` and
  the run log after the second run. No alert fired.
- **Cause:** the first check of a repo always returns a full response, and
  the check read that as a change. See `INCIDENT_LOG.md` part B.
- **Fix and test:** a first observation now records state and reports no
  change. Regression test added.
- **Alert or monitoring change:** none.

### OP-2. A second false early pull, on a scheduled tick (2026-11-26 07:26Z)

- **What happened:** the scheduler decided `priority_change_detected` with
  all five repos changed, including `octocat/Hello-World`, whose last
  commit is from 2012, and pulled. That was the third pull inside 24
  hours; the cap of 3 stopped anything further, but the intended cadence
  of one pull a day was not met.
- **How it was found:** the owner read the decision file and noticed the
  dormant repo in the changed list. No alert fired.
- **Cause:** the commit-list ETag changed on every repo with no new
  commit visible in the pulled data. The reason the ETag changed was not
  established. See `INCIDENT_LOG.md` part D.
- **Fix and test:** the check now compares the newest commit SHA instead
  of the ETag. Regression tests added. Seven quiet ticks followed with no false changes (2026-11-26 18:04Z, 2026-11-27 06:27Z and 17:48Z, 2026-11-28 06:02Z, 2026-11-29 05:19Z, 2026-11-30 05:53Z, 2026-12-01 07:02Z).
- **Alert or monitoring change:** none. A decision-history view was added
  to the dashboard.

### OP-3. Two ticks a day instead of three, and a baseline that drifted later each day (25 Nov to 4 Dec 2026)

- **What happened:** against a `0 */8 * * *` cron, decisions were logged at
  17:48, 06:02, 16:35, 05:19, 16:42 and 05:53 UTC: two a day, 35 min to
  about 6 h after a slot, and one slot a day with no trace. The baseline
  pulls ran at 29.8h and then 24.1h. The 30 Nov pull would have skipped if
  that afternoon's tick had arrived before 16:42Z, leaving about 37h
  between pulls.
- **How it was found:** the owner's review of the run log on 30 Nov. No
  alert fired; none could, since a tick that never runs can't raise one.
- **Cause:** GitHub delays scheduled runs, most at the top of the hour; a
  strict 24h baseline turns that lateness into drift. Whether the missing
  slot was skipped by GitHub or failed before the persist step is not
  established. See `INCIDENT_LOG.md` part K.
- **Fix and test:** cron moved to minute 23; baseline due from 23h. Three
  regression tests.
- **What followed (to 13:13Z on 4 Dec):** a slot with no decision may be
  late, not dropped: the 1 Dec 07:02Z tick can only belong to the 00:23Z
  slot, 6h39m earlier, so the silent slots are an upper bound on drops. The
  cron was changed to every 3 hours on 1 Dec (committed 18:29Z). Scheduled
  ticks recorded per UTC day, with the cron change on 1 Dec at 18:29Z:

  | Day | Scheduled ticks (UTC) |
  |---|---|
  | 28 Nov | 06:02, 16:35 |
  | 29 Nov | 05:19, 16:42 |
  | 30 Nov | 05:53 |
  | 1 Dec | 07:02 |
  | 2 Dec | 16:51 |
  | 3 Dec | 19:34 |
  | 4 Dec (to 13:13Z) | 10:41 |

  From 28 Nov 00:00Z to the change the old cron had 12 slots and 6 scheduled
  ticks. After it, 22 slots (21:23Z on 1 Dec to 12:23Z on 4 Dec) produced 3,
  1h11m to 1h28m after the nearest earlier slot, none for the 12:23Z slot as
  of 13:13Z. The denser cron did not bring proportionally more ticks. The two
  readings set down beforehand, clearly more ticks or none in 48 hours, were
  neither met. No pattern and no cause is claimed. The owner chose to keep
  GitHub's schedule and run the baseline by hand meanwhile (manual pull
  2 Dec 13:58Z).
- **Alert or monitoring change:** none yet. An external check that expects a
  ping every tick is the gap this exposed; it has not been built. The dashboard
  now shows scheduled ticks recorded against ticks asked for, read at the
  latest pull. The "of 8 asked for" is the steady-state figure for a 3-hourly
  cron; a window that reaches back before the change on 1 Dec 18:29Z asked
  for fewer, so the 2 Dec 16:51Z page overstated what was asked.

### OP-4. A redundant early pull because a baseline pull left the saved commit SHAs stale (2026-12-02 16:51Z)

- **What happened:** the owner ran a baseline pull by hand at 13:58Z. At 16:51Z a
  scheduled tick decided `priority_change_detected` for `tiangolo/fastapi`
  and pulled again, 2h53m after a pull that had already read that repo's
  newest commit (made 13:48:59Z). One pull of the three allowed in 24h was
  spent on data already read.
- **How it was found:** reading the decision against the earlier pull, then
  the committed `etag_cache.json` and `pull_results.json` (commits
  `66c6f13`, `bc9324f`). No alert fired; the run succeeded.
- **Cause:** only the priority branch saved the commit SHAs the next tick
  compares against; a baseline pull did not. See `INCIDENT_LOG.md` part M.
- **Fix and test:** the baseline branch now refreshes the saved SHAs
  (`b554456`); eight tests. First observed working on 3 Dec 19:34Z, when the
  decision listed all five repos as refreshed, and on 4 Dec 10:41Z, when the
  next tick did not re-flag fastapi.
- **Alert or monitoring change:** none. A successful run that was decided
  wrongly is still not an alert condition.
