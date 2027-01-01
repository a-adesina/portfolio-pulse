# Incident Log — Portfolio Pulse

**Document type:** A single, append-only record of every real defect this
project's own verification work has actually found and fixed. Not a
changelog of features, not a list of hypothetical risks (those live in
`GAP_ANALYSIS.md`) — only things that were genuinely wrong, caught by
running something for real, not by reading the code and trusting it.
Items found by reading or reasoning instead are kept in the addendum,
labelled as such, and are not counted with the rest.

**Why this exists as its own file:** the same six incidents below were
previously scattered across `METHODOLOGY.md`, `MCP_VERIFICATION_LOG.md`,
and `GAP_ANALYSIS.md` §6, each told in the context of whatever document
happened to be nearby when the bug was found. Consolidating them here
makes two things checkable at a glance that were previously only true if
you read three documents and added it up yourself: *how many* real
defects this build has actually produced, and that every one of them got
a permanent regression test, not just a fix.

**Format:** newest first within each entry's own numbering is NOT used —
entries are numbered in the order they were found, oldest first, so the
numbering is a stable reference other documents can point to ("see
incident #6") without renumbering later.

---

## Incident #1 — `pushed_at` staleness miscalculation

- **Found:** during the original build, by running `verify_pull.py` (an
  independently-written second code path) against the primary pull and
  comparing results, not by code review.
- **What was wrong:** staleness was computed from the repo object's
  `pushed_at` field, which reflects a push to *any* branch. A bot branch,
  a docs branch, or a stray PR branch getting touched could make a
  genuinely stalled project look active.
- **Fix:** query the commits endpoint scoped to the repo's actual default
  branch (`get_default_branch_last_commit`), the same signal `git log` on
  that branch would show.
- **Regression test:** staleness is now computed exclusively from the
  default-branch commit lookup; `tests/test_github_pull.py`'s
  `CommitLookupTests` class covers the shape and content of that lookup.
- **Full account:** `METHODOLOGY.md`.

## Incident #2 — MCP error-message sanitization

- **Found:** during the original build, by connecting a real `mcp`
  `ClientSession` to `mcp_server.py` and calling every tool, including
  with a deliberately invalid input.
- **What was wrong:** `get_project_status` raised a `ValueError` with a
  specific, useful message (which repos ARE valid) on an unknown repo.
  MCP's default exception handling sanitizes error details before they
  reach the client, for legitimate security reasons, so the real message
  never arrived — the agent saw only a generic "Error executing tool"
  string, useless for recovery.
- **Fix:** an unknown repo is an expected, foreseeable input, not an
  exception-worthy bug, so it's returned as a normal structured value
  (`{"error": ..., "known_repos": [...]}`) instead of raised.
- **Regression test:** `tests/test_agent_eval.py`'s
  `test_unknown_repo_surfaces_structured_error_not_a_crash` re-runs this
  exact scenario through the full agent loop, not just a direct tool
  call, added when the eval harness was built (see incidents #5 and #6
  below, found by that same harness).
- **Full account:** `MCP_VERIFICATION_LOG.md`.

## Incident #3 — partial-failure false "active" status

- **Found:** during the Phase 7 gap-remediation pass, while adding input
  validation, by running the pull repeatedly under real (flaky) network
  conditions rather than trusting the validation logic because it read
  correctly.
- **What was wrong:** when the commit-lookup call failed partway through
  a pull (a rate limit hit at exactly that point, distinct from the
  initial repo call succeeding), `last_commit_date` came back `None`, and
  the old staleness check (`staleness_days is not None and
  staleness_days > THRESHOLD`) silently evaluated to `False` — reporting
  a project with no actual data as falsely "active." A rate-limit hiccup
  could make a genuinely dead project look healthy.
- **Fix:** a failed commit lookup now returns no result for that repo at
  all, the same honest "no data" path a 404 already took, rather than a
  result that looks fine but rests on nothing.
- **Regression test:**
  `test_partial_failure_on_commit_lookup_does_not_report_false_active` in
  `tests/test_github_pull.py`.
- **Full account:** `GAP_ANALYSIS.md` §6.

## Incident #4 — live test suite's own rate-limit race condition

- **Found:** during the same Phase 7 pass, running the live integration
  tests repeatedly rather than once.
- **What was wrong:** an earlier version checked GitHub's rate-limit
  quota once, upfront, and skipped the live tests if it was too low.
  Running it repeatedly proved that check unreliable — the quota changed
  in the seconds between the check and the actual pull, because this
  environment's shared IP is under enough concurrent external load for
  that race to be real, not theoretical.
- **Fix:** check the quota *after* the attempt and diagnose a `None`
  result against quota at that point, rather than predicting from a stale
  reading taken moments earlier.
- **Regression test:** the live integration tests themselves now follow
  this pattern; there is no separate unit test for a race condition in a
  live-network test, which would itself require faking network timing,
  correctly judged not worth the complexity here.
- **Full account:** `GAP_ANALYSIS.md` §6.

## Incident #5 — `agent_client.py` read a field name the installed SDK doesn't expose

- **Found:** October 2026, within seconds of actually running
  `tests/test_agent_eval.py` for the first time — the new eval harness's
  very first real exercise of the agent loop against a real
  `mcp_server.py` subprocess.
- **What was wrong:** the MCP-to-Claude tool-schema conversion read
  `t.inputSchema` (camelCase) off each tool definition. The installed
  `mcp` SDK (`mcp==2.3.0`, satisfying this project's own `requirements.txt`
  pin of `mcp>=2.0`) exposes this as `input_schema` (snake_case) — confirmed
  directly against `Tool.model_fields`, not assumed. `MCP_VERIFICATION_LOG.md`
  genuinely had confirmed `inputSchema` during the original build's
  verification run; the wire protocol's JSON field is camelCase, but the
  Python SDK's own attribute name for it isn't guaranteed to stay that way
  release to release, and apparently didn't.
- **Why this matters precisely:** this means the "written correctly
  against the documented SDK APIs" claim in `agent_client.py`'s own
  docstring and `SOW.md` §5 was true when written and had quietly gone
  stale by the time of this check — not a fabrication, a real instance of
  why "written correctly" and "verified to still work" are different
  claims, the exact distinction this project has insisted on everywhere
  else. This is precisely the kind of drift an unrun, unverified code
  path accumulates silently, and precisely why closing the eval-harness
  gap mattered even without a live model.
- **Fix:** read `t.input_schema`, with an explanatory comment at the call
  site naming the exact SDK version this was checked against and why it
  changed.
- **Regression test:** every test in `tests/test_agent_eval.py` exercises
  this line, since every test drives the real `list_tools()` →
  tool-schema-conversion path.

## Incident #6 — `list_projects()` results silently truncated to one project

- **Found:** October 2026, immediately after fixing incident #5, while
  getting the eval harness's first assertions to pass.
- **What was wrong:** `list_projects()` returns a Python list of five
  project rows. The installed `mcp` SDK serializes a list return value as
  one `TextContent` block *per list item*, not one block holding a JSON
  array of all five. The tool-result handling in `agent_client.py` read
  only `result.content[0].text`, silently discarding content blocks 1
  through 4 — meaning a live agent asking "what's the state of things?"
  (the exact example question in this file's own docstring) would have
  seen exactly one of five tracked projects, with no error, no warning,
  and no way to know data was missing.
- **Why this is the most consequential of the six:** this is the only one
  of the six incidents that would have produced a confidently wrong
  answer rather than a crash or an honest failure. Everything else in
  this project's design philosophy is built around "silence should never
  resolve to looking healthy" (incident #3's own words) — this bug was
  exactly that failure mode, just in the one layer (`agent_client.py`)
  that had never been run before this harness existed.
- **Fix:** join every content block's text (newline-separated) instead of
  reading only the first. Claude reads tool results as plain text, not
  parsed JSON, so several JSON objects in sequence is a correct, readable
  result, not a malformed one.
- **Regression test:**
  `test_single_tool_call_then_final_answer` in `tests/test_agent_eval.py`
  explicitly asserts all five fixture repos are present in what reaches
  the model, by name, not just that *a* result arrived.

---

## Addendum: found by the first hosted days (lettered, not renumbered into the six)

Lettered rather than numbered, because "incident #5" and "incident #6"
are cited by number in other documents and renumbering would break those
references. The counts are reconciled here, and every other document
uses these figures:

| How it was found | Items | Count |
|---|---|---|
| By running something, before the project was hosted | #1 to #6 | 6 |
| By running something, in the first hosted days (25 to 27 Nov 2026) | A, B, D, F | 4 |
| By running something, preparing the private deployment (30 Nov 2026) | J | 1 |
| By running something, on a real scheduled tick (2 Dec 2026) | M | 1 |
| By running something, building the verifier's CI and count checks (8 Dec 2026) | N | 1 |
| By running something, on the first live report of those checks (18 Dec 2026) | Q, R, S | 3 |
| By running the suite in a clone of the hosted repository, verifying the 18 Dec build (18 Dec 2026) | T | 1 |
| **Total found by running** | | **17** |
| By reading or reasoning, not by the failure occurring (kept apart, not counted above) | C, E, G, H, I, K, L, O, P, U here; the install-step and state-persistence gaps in `SOW.md` criteria 9 and 10 | 12 |

Part A is a test-suite defect. Parts B and D are defects in
`pulse_scheduler.py` that a hosted run exposed. Part C is a design flaw
found by reasoning. Part E is a workflow defect found by reading and
reproduced locally. Part G is a test-diagnostic defect found by reading
the helper after a report misstated its own cause. Part H is a data-presentation defect found by reading the first CI-built dashboard against the code and the stored pull record, and found incomplete after the first fix when the second CI-built dashboard was read. Part I is a test-runner defect found by comparing what the runner loaded with the test files on disk. Parts A and F are test-suite defects. Part K is a scheduler design flaw found by reading the run log, and part L a wording defect found by reading the page and the scheduler's messages against the rule. Part M is a scheduler defect found on a real tick: a commit that a baseline pull had already read was flagged again. Part N is a test-isolation defect in the verifier's new tests, found the first time they ran. Part O is a headline wording defect found by reading the 8 Dec page, and part P a singular-versus-plural defect in its opening sentence, found by reading a one-repository page on 9 Dec. Part U is a report that named projects nobody tracks, found by reading a second deployment's status report on 1 Jan 2027, the same kind of find as P. Part T is a defect in two of the new tests from the 18 Dec build, found by running the suite on a fresh copy of the hosted repository and comparing its state files afterwards. Parts R and S are two defects in how the pull read CI status, found by the verifier's first live report on 18 Dec and then explained from the raw responses; part Q is a third divergence on that report, counted from 1 Jan 2027 once the next hosted report showed its cause to be a renamed repository (shown by before and after, not by seeing the old name fail again; see the entry). Each of A, B, D, F, M, N, Q, R, S, T and U has a permanent regression test (for A, a corrected test); for Q the seven tests cover the handling, and the cause rests on the hosted report.

### A. The live CI test (test-suite defect)

- **Found:** the first push to a real GitHub repository. The `Tests`
  workflow failed on all three Python versions (3.10, 3.11, 3.12) with
  the same single failure; the other 91 tests passed on each.
- **What was wrong:** `test_live_repo_with_no_ci_configured` asserted that
  `octocat/Hello-World` has no CI, so `ci_status` should be
  `no_ci_configured`. The runner got `success`. That claim was about a
  third-party repo this project does not control, and nothing pinned it:
  in this build's recorded runs the live tests that need a result were
  skipped (a rate limit, then this sandbox's network policy), so the
  assertion was not being exercised. The product code behaved correctly, since `get_ci_status` reports any
  check run or commit status GitHub returns for the latest commit.
- **Fix:** replaced it with `test_live_repo_returns_a_valid_ci_status`,
  which asserts the real response falls inside the documented status
  vocabulary. The specific "no CI configured" outcome stays covered by
  the mocked tests, where the inputs are controlled.
- **Why it's worth recording:** the live tier was designed to check "the
  mocked assumptions match reality." This is that tier doing its job. It
  also shows the cost of a test that skips whenever its precondition
  isn't met: the suite reported green while one of its three live
  assertions was wrong.
- **Also learned, same run:** the other two live tests
  (`test_live_dormant_repo_is_stale`,
  `test_live_nonexistent_repo_returns_none`) executed on the runner and
  passed. This was the first run recorded in this project in which all
  three live tests executed with none skipped.

### B. A first observation read as a change (scheduler defect, observed live)

- **Found:** two manual runs of the hosted `unattended-pull` job, four
  minutes apart. Run #3 (checked at 16:02:31Z) decided `baseline_due` and
  pulled 5/5 repos. Run #4 (16:06:28Z) decided
  `priority_change_detected`, listing **all five** tracked repos as
  changed, with the detail "only 0.1h since the last pull". Five repos
  cannot all change in four minutes.
- **What was wrong:** with no saved ETag, GitHub has nothing to compare
  against and must answer 200 whether or not anything changed.
  `check_repo_changed` returned True for that 200, so the first check of
  every repo always read as a change and triggered an extra pull right
  after the baseline pull.
- **Fix:** a first observation now records the ETag and returns False; a
  change can only be reported against a prior ETag. Regression tests:
  `test_first_observation_records_etag_and_is_not_a_change` and
  `test_second_check_after_first_observation_detects_a_real_change`.
- **What the same run proved:** run #4 read run #3's saved log
  (`pulls_in_last_24h: 1`, `last_pull_at: 2026-11-25T16:02:31Z`), so
  state persisting between separate hosted runs works as designed.
- **Cost of the bug:** one extra pull, within the cap of 3 per 24h. Two
  pulls are on record for 2026-11-25.

### C. The watched resource was too noisy (scheduler design flaw, reasoned, not observed)

- **Found:** by rereading the check after run #4, not by watching it fail.
- **What was wrong:** the change check watched the plain repo record
  (`GET /repos/{owner}/{repo}`), whose ETag flips on star counts, issue
  counts and descriptions as well as code. On busy repos that is many
  times a day, so priority pulls would have fired on nearly every tick up
  to the cap of 3 a day, against a requested cadence of 1 a day unless the
  author updates the code. The earlier "safe by construction" wording
  covered correctness (a false positive never produces a wrong answer) and
  missed that it defeated the cadence.
- **Fix:** watch `GET /repos/{owner}/{repo}/commits?per_page=1` instead
  (the default branch's commit list), and prefix cache keys with
  `commits:` so ETags saved under the old scheme are never compared
  against the new resource.
- **Not yet verified live:** that GitHub answers 304 on that endpoint
  when nothing has changed. The per-tick decision log records which repos
  were seen as changed, so the first quiet ticks will show it.

### D. The commit-list ETag changed with no new commit (scheduler defect, observed live)

- **Found:** the first two scheduled ticks of the hosted repo. Tick 1
  (checked 2026-11-25T23:57Z) decided `not_due`. That was the first
  observation of the `commits:` keys, so it carried no information about
  whether GitHub answers 304. Tick 2 (2026-11-26T07:26Z) decided
  `priority_change_detected` and listed **all five** repos as changed,
  including `octocat/Hello-World`, a repo the pull itself reports as
  5,377 days since its last commit. The extra pull was the third in the
  trailing 24h (16:02Z, 16:06Z, 07:26Z), so the cap of 3 is what stopped
  any further pulls; the intended cadence of one a day was not met.
- **Evidence:** the stored ETag for every `commits:` key differs between
  the persist commits after tick 1 and tick 2 (`etag_cache.json`). The
  `last_commit_date` recorded by the pulls at 2026-11-25T16:06Z and
  2026-11-26T07:26Z is identical for all five repos; only the
  days-since count moved by one.
- **What was wrong:** the check treated "ETag differs" as "something
  landed on the default branch". The ETag differed with no change visible
  in the recorded data.
- **Cause: not established.** Candidates, all unverified: the ETag varies
  with the credential (each Actions run uses a different `GITHUB_TOKEN`);
  the endpoint does not honour the conditional request; some other
  response detail changes. I could not probe the endpoint from the build
  sandbox (its proxy returns 403 for api.github.com), so none of these
  was tested.
- **Fix:** stop depending on the ETag. Each tick fetches the newest commit
  and compares its SHA with the SHA saved last tick (`sha:` cache keys;
  earlier keys ignored, so each repo has one first observation). This
  removes the unexplained variable rather than explaining it. Regression
  tests: `test_etag_churn_with_same_commit_is_not_a_change`,
  `test_change_is_reported_once_then_quiet`,
  `test_values_saved_under_earlier_schemes_are_ignored`, plus
  `FetchLatestShaTests` for the HTTP wrapper.
- **Not yet verified live:** that the SHA version reports "no change" on a
  quiet tick. Unit tests pin the logic; only a hosted tick shows it holds
  against GitHub.
- **What the same ticks proved:** state persisted across separate
  scheduled runs (tick 2 read tick 1's saved cache), the persist step
  committed on each tick, and the hard cap was in force with three pulls
  in the window.
- **Unreconciled:** the `checked_at` values (23:57Z, 07:26Z) fall before the
  `0 */8 * * *` slots at 00:00Z and 08:00Z by roughly 3 and 34 minutes.
  Not explained here.

---

### E. The persist step would have failed on its first tick (workflow defect, found by reading, fixed before it ran)

- **Found:** reading the `Persist scheduler state` step before the first
  scheduled tick. It ran `git add` on all four state files in one command.
  On a first tick some of them do not exist yet (`etag_cache.json` is
  created by the scheduler's first priority check, `pull_results.json`
  only by a pull). `git add` with any missing path exits 128 and stages
  nothing, so the state would not have been saved.
- **How it was confirmed:** reproduced in a scratch repository. That
  reproduces git's behaviour; it is not an observation of the hosted
  workflow failing, because the fix went in before the first hosted tick.
- **Fix:** a loop that stages only the files that exist, tested under
  `set -e`.
- **Not counted among those found by running:** found by reading, then reproduced, not by
  the failure happening.

### F. A test deleted the real `pull_results.json` (test-suite defect)

- **Found:** 27 Nov 2026, running the full suite in a clone of the hosted
  repository while updating the documentation. `git status` afterwards
  showed `pull_results.json`, a committed file, as deleted.
- **What was wrong:** `test_one_repo_raising_does_not_abort_the_batch`
  calls the real `main()`, which writes `pull_results.json`, and its
  cleanup then removed that path unconditionally. In any working copy that
  held a real pull, running the suite overwrote it with test data and then
  deleted it. `tests/test_agent_eval.py` already did this safely (it moves
  an existing file aside); this test did not.
- **Reach:** local runs only. The hosted test job starts from a fresh
  checkout and the unattended job does not run the tests, so no hosted
  state was affected. Whether the owner's own working copy was hit is not
  known.
- **Fix:** the test now moves any existing file aside and restores it
  byte for byte, and asserts that it did. In the hosted test job the
  committed file is present, so that assertion runs there too.
- **Verified:** the full suite run in a clone holding the file leaves it
  unchanged; before the fix the same run left it deleted.

### G. A skip message claimed a rate limit when the quota could not be read (test-diagnostic defect, found by reading)

- **Found:** 27 Nov 2026, in the regenerated `TEST_REPORT.md` for the
  build sandbox, which said two live tests were skipped because "GitHub
  API rate limit was exhausted ... (0 remaining, confirmed immediately
  after)". This sandbox is known to block GitHub reads, so the claim
  looked wrong, and the helper's code confirmed it.
- **What was wrong:** `_current_rate_remaining` returned 0 when the request
  failed, and also when the answer had no `rate` block (an error body from
  a proxy or block page), so "could not read the quota" was reported as
  "quota exhausted". The test report then stated a cause that was not
  established.
- **Not established:** what the rate-limit endpoint actually returned in
  the sandbox. The fix does not depend on it.
- **Fix:** an unreadable quota now returns `None` and skips with a message
  saying the quota could not be read; 0 is reported only when GitHub says
  0. Tests cover a failed request, an answer with no `rate` block, a
  non-JSON answer, a genuinely exhausted quota (still reported as
  exhausted) and a healthy quota with a `None` result (still a failure).
- **Not counted among those found by running:** the wrong wording was found by reading the
  helper after seeing the report; it did not cause a wrong test result.

### H. Counts read from one page of results were shown as exact (data-presentation defect, found by reading)

- **Found:** 28 Nov 2026, reviewing the first CI-built dashboard (the 16:35Z
  scheduled pull) against the code and the stored `pull_results.json`.
- **What was wrong:** the pull reads one page per list with no pagination:
  100 open issues and PRs, 100 ticket records, and the 30 most recently
  updated closed PRs. PRs are filtered out after the page is read, so a
  PR-heavy repository fills the page with fewer than 100 issues. The
  dashboard presented these counts as exact and said "Nothing is
  estimated". The stored record shows two repositories where the open-item
  page was certainly full: GitHub's own open-item total, which includes PRs,
  was 7,594 for `octocat/Hello-World` and 258 for `psf/requests`, against
  open-issue counts of 47 and 49 on the page. Those two figures, and the
  "2 projects with open work and no merges" decision built on them, were
  floors shown as exact numbers.
- **Not established:** the true number of open issues on either repository.
  The GitHub API is not reachable from the build sandbox, so none of this
  could be re-checked against GitHub. Whether the ticket-activity and
  merged-PR counts in the 28 Nov pull were capped is also unknown, because
  that pull did not record it.
- **Fix:** the pull now records `open_issues_capped`, `tickets_capped` and
  `prs_merged_capped`. For earlier pulls, open-issue capping is derived from
  GitHub's open-item total at or above one page. A capped count is shown
  with a leading **≥** in the table and as "at least" in the written
  positions and decisions, and the limits panel states the page limit and,
  where the flags were not recorded, says so. Pagination was not added: the
  count is marked as a floor, not fetched exactly. (Since 1 Jan 2027 the exact
  total is fetched instead; see "Changes of 1 Jan 2027" below.)
- **Regression tests:** `tests/test_github_pull.py` `PageLimitFlagTests`
  (a full page, a partial page, PRs filling the page, the closed-PR window
  rule), `tests/test_pulse_core.py` `PageLimitTests`, and
  `tests/test_dashboard_render.py` `PageLimitRenderTests`. Disabling the
  open-issue fallback and the ticket-page flag together fails 8 of them.
- **Follow-up, 29 Nov 2026 (the first fix was incomplete).** The 16:42Z
  scheduled pull was the first to record the flags, and they showed the
  limit reached for four of the five repositories (Hello-World: open
  issues, tickets and merged PRs; fastapi: tickets and merged PRs;
  gitignore: merged PRs; requests: open issues; flask: none). Reading that
  CI-built page showed the first fix had marked the figures but left the
  conclusions drawn from them. A difference of two lower bounds can have
  either sign, yet the page said "ticket backlog grew" for Hello-World,
  "ticket backlog is growing portfolio-wide, 78 opened against 35 closed"
  summed capped counts, and Hello-World was listed under "no merges" on a
  zero read from a full page of closed PRs ("at least 0 PRs merged"). The
  markdown status report built in the same run also printed the ticket
  counts unmarked. The 28 Nov counts for fastapi and gitignore cannot be
  assumed exact either, because that pull did not record the flags.
  My regression tests for the first fix checked that marks appeared, not
  that conclusions were withheld; that was the gap.
- **Second fix:** when ticket counts are capped there is no ticket net and
  no growth claim, in the position text, the decisions or the risk tier. A
  zero from a full closed-PR page is not "no merges". The portfolio
  headline sums only the projects with complete ticket counts and names the
  ones left out. A "conclusion left open" decision card says what was not
  determined and why. The markdown report marks capped counts with **≥**.
  `CappedConclusionTests`, `CappedConclusionRenderTests` and
  `tests/test_report_render.py` cover it; five separate mutations of these
  rules are each caught by at least one test.
- **Classification:** one defect fixed in two passes (counts that are lower
  bounds treated as exact), so the count stays one, not two.
- **Still open, found in the same reading, not fixed:** a failed issue or
  ticket read (`_get` returns `None`) is recorded as 0, not as unknown,
  because the code treats `None` as an empty list. A rate-limited pull
  could therefore show 0 open issues.
- **Not counted among those found by running:** found by reading, not by a failure occurring.

### I. The test runner left two test modules out of CI (test-runner defect, found by reading, reproduced by comparing counts)

- **Found:** 28 Nov 2026, while adding tests. On the pushed head,
  `python3 -m unittest discover` ran 161 tests and `run_tests.py` ran 127.
- **What was wrong:** `run_tests.py` loaded a fixed list of six modules.
  `tests/test_pulse_health.py` (19 tests then) and
  `tests/test_dashboard_render.py` (15) were not in it. CI runs
  `python3 run_tests.py`, so those 34 tests had never run in CI, and the
  "127" quoted in `TEST_REPORT.md`, `SOW.md`, `README.md` and the status
  page counted only the six modules. The 27 Nov documentation reconciliation
  repeated that 127 without comparing it with the suite on disk, so the
  documents were consistent with each other and wrong about the suite.
- **Not established:** whether those modules would have failed under CI.
  They passed through discovery in the build sandbox. After the fix they ran
  in a hosted job on 28 Nov and passed (207 run, none skipped, in the one job log seen; the other two Python versions were reported green). The Python 3.12 job's generated test report of 29 Nov (18:12Z) shows all 230 run, 230 passed, none skipped.
- **Fix:** `run_tests.py` now discovers every `tests/test_*.py`.
  `tests/test_runner_coverage.py` fails if the runner would skip a test
  file on disk (checked: restoring the fixed list fails both of its tests).
- **Not counted among those found by running:** nothing failed, and no wrong result was
  produced; tests simply did not run where the project said they did.

### J. The verifier's login overwrote git settings already in the environment (verifier defect, found by running, fixed before commit)

- **Context:** on 30 Nov 2026 `verify_pull.py` was changed for private
  repositories: a commit-only clone (`--filter=tree:0 --no-checkout`, no
  files) that logs in with `GITHUB_TOKEN` through `GIT_CONFIG_*`
  environment variables, so the token never appears on the command line.
- **What happened:** the first version wrote its header as entry 0 and set
  `GIT_CONFIG_COUNT=1`. Any `GIT_CONFIG_*` entries already in the
  environment (proxies and CI images set their own: the build sandbox had
  three) were overwritten or dropped.
- **How it was found:** by running the new test suite in the build sandbox,
  where the no-token test found entry 0 already present.
- **Fix:** the header is appended after any existing entries.
  Regression test: `test_existing_git_config_entries_are_kept`.
- **Found in the same run, not counted:** with a token github.com rejects,
  even a public clone fails ("could not read Username"). Kept as a loud
  error row, never retried without the token, so a broken credential can't
  hide (`test_rejected_token_fails_loudly_rather_than_falling_back`). For
  the same reason the workflow passes the verifier a token only when a
  GitHub App is configured; the public demo clones anonymously, as before.
  Clone failures now report git's own reason instead of "exit status 128".

### K. A strict 24h baseline drifts later each day, and one cron slot a day left no trace (scheduler design flaw, found by reading the run log)

- **What was seen (25 to 30 Nov 2026):** scheduled ticks at 17:48, 06:02,
  16:35, 05:19, 16:42 and 05:53 UTC against a `0 */8 * * *` cron: two a
  day, 35 min to about 6 h after a slot, and one slot a day with no
  decision in the log. Whether that slot was skipped by GitHub or failed
  before the persist step is not established (the Actions history would
  show it).
- **Why it matters:** the baseline needed a full 24h. Each pull landed a
  little later than the one before (29.8h, then 24.1h), and a tick even a
  few minutes short of 24h skips, pushing the pull to the next tick that
  arrives: up to about 37h between pulls.
- **How it was found:** reading `pulse_run_log.jsonl` in a review on
  30 Nov. No alert fired; none could, since a tick that never runs can't
  raise one.
- **Fix:** the cron moved to minute 23 (GitHub delays top-of-hour
  schedules most), and the baseline is due from 23h (`BASELINE_GRACE_HOURS
  = 1`). The cap of 3 per rolling 24h is unchanged. Tests:
  `test_tick_inside_the_grace_hour_takes_the_baseline_pull`,
  `test_tick_before_the_grace_hour_is_not_due`,
  `test_grace_never_overrides_the_cap`.
- **Still open:** nothing outside the job checks that ticks are arriving.
  A dead-man's check (an external monitor expecting a ping every tick) is
  the remedy; not built.
- **Follow-up, 1 to 4 Dec 2026:** a tick cannot be tied to a slot. The
  1 Dec 07:02Z tick can only belong to the 00:23Z slot of the old cron,
  which makes it 6h39m late, so a slot with no decision may have been
  late, not skipped, and the count of silent slots is an upper bound on
  drops. The cron was changed to `23 */3 * * *` (committed 1 Dec
  18:29Z). From the 21:23Z slot on 1 Dec to the 12:23Z slot on 4 Dec there
  were 22 slots; as of 13:13Z on 4 Dec three scheduled ticks had been
  recorded (2 Dec 16:51Z, 3 Dec 19:34Z, 4 Dec 10:41Z), 1h11m to 1h28m after
  the nearest earlier slot, and none for the 12:23Z slot. In the 3.8 days
  from 28 Nov 00:00Z to the cron change, the old cron had 12 slots and 6
  scheduled ticks. The denser cron did not produce proportionally more
  ticks. The cause is not established. See `OPERATIONAL_INCIDENTS.md` OP-3.
- **Not counted among those found by running:** reasoned from the log; no
  pull was actually missed.

---

### L. The page and the scheduler's messages said 24h while the baseline was due at 23h (wording defect, found by reading)

- **What was seen (1 Dec 2026):** since the 30 Nov change the baseline is
  due 23 hours after the last pull (24h less a 1h grace). The decision
  messages for `not_due` and priority pulls, and the dashboard's cadence
  line, still said 24h, so a pull at 23.5h would have read as breaking the
  stated rule.
- **Why it matters:** the decisions themselves were right; the stated
  threshold was not the real one. A reader checking a decision against the
  page would have found a mismatch.
- **How it was found:** reading the messages and the page against
  `baseline_due_after()`.
- **Fix:** one function, `_baseline_wording()`, supplies the threshold text
  ("23h, the 24h baseline less 1h grace for late ticks"), and the page
  says the baseline is due 23 hours after the last pull. Tests:
  `test_not_due_message_states_the_real_threshold`,
  `test_priority_message_states_the_real_threshold`,
  `test_cadence_statement_agrees_with_the_due_time_shown`.
- **Not counted among those found by running:** nothing was decided wrongly.

---

### M. A baseline pull did not refresh the saved commit SHAs, so the next tick flagged a commit it had already read (scheduler defect, found by running)

- **What was seen (2 Dec 2026):** a manual baseline pull at 13:58Z read
  fastapi's newest commit (made at 13:48:59Z that day). The saved SHA in
  `etag_cache.json` stayed at the old value (`05e6df7`). The scheduled tick
  at 16:51Z, 2h53m later, saw a different SHA, decided
  `priority_change_detected` for fastapi and pulled again. The pull was
  redundant: its data had already been read. It used one of the three
  pulls allowed in 24h. The saved SHA only then moved to `0f7b6fd`.
- **Why:** only the priority branch saved the cache. A baseline pull, scheduled
  or manual, read the data without updating what the next tick compares
  against, so any repo that committed between two baseline pulls was
  flagged once more at the next tick. The cap bounds the cost; it does not
  prevent it.
- **How it was found:** reading the 16:51Z decision against the 13:58Z
  pull, then confirmed in the committed `etag_cache.json` and
  `pull_results.json` of commits `66c6f13` and `bc9324f`. No alert fired:
  the run succeeded.
- **Fix (`b554456`, 3 Dec):** the baseline branch now runs the change checks
  and saves the cache before it returns (`_run_change_checks`). A pull
  blocked by the cap does not refresh, so a change stays flagged for a
  later tick. A failed refresh is recorded (`change_cache_refreshed: []`)
  and never blocks the pull. Eight tests, among them
  `test_baseline_pull_refreshes_the_saved_commit_shas`,
  `test_a_commit_the_baseline_pull_already_read_is_not_flagged_next_tick`,
  `test_a_commit_after_the_baseline_check_is_still_caught` and
  `test_a_pull_blocked_by_the_cap_does_not_refresh_the_cache`.
- **Observed after the fix:** the 3 Dec 19:34:14Z baseline decision listed
  all five repos in `change_cache_refreshed`, and fastapi's saved SHA moved
  to `8e36534` in that run. At 10:41Z on 4 Dec the next tick flagged only
  `psf/requests` (a new commit of 3 Dec 22:56Z) and did not re-flag fastapi,
  whose 3 Dec 16:55Z commit the baseline pull had read. One observation
  each, not a track record.
- **Still open:** a successful run that was decided wrongly raises no alert
  (`OPERATIONAL_INCIDENTS.md` OP-4).

---

### N. The verifier's new tests made real network calls (test-isolation defect in new code, found by running)

- **What was seen (8 Dec 2026):** the first run of
  `tests/test_verify_figures.py` failed three of its tests, and the report
  text produced inside one of them read "not checked: GraphQL HTTP 403". The
  tests replaced `requests.post` with a fake, but `independent_figures()` and
  `figures_section()` took `post=requests.post` as a default argument, which
  Python evaluates once, when the module is imported. The replacement never
  reached them, so the tests sent real requests to api.github.com, and the
  build sandbox's proxy answered 403.
- **Why it matters:** a test that reaches the network fails offline, is
  slow, and on a hosted runner could send a real request carrying whatever
  token the job has. Here it also made the tests look as if they were
  exercising comparison logic when they were exercising a refusal.
- **How it was found:** running the new tests before anything was committed.
  It never reached the repository.
- **Fix:** the functions default `post=None` and look up `requests.post` when
  they run. The report tests now clear the token variables and patch
  `verify_pull.requests.post`; they assert results that only the fake can
  produce, so a patch that fails to apply makes them fail. Tests include
  `MainReportTests` (all five) and the no-token case, which asserts the fake
  was never called.
- **Counted by the same rule as J:** found by running, fixed before commit.

---

### O. The portfolio headline said the backlog was growing across three projects when one had grown (wording defect, found by reading)

- **What was seen (8 Dec 2026, on the 04:27Z page):** "Ticket backlog is
  growing across the 3 projects with complete ticket counts, 20 opened against
  5 closed." The totals were right (0+4+16 opened, 0+4+1 closed). Only
  `psf/requests` grew (16 against 1); `pallets/flask` was 4 against 4 and
  `github/gitignore` had no activity. The decision cards on the same page said
  "1 project with a growing backlog". The old sentence also read "balanced"
  for a +10 and a -10 project that netted to zero.
- **Why:** the headline applied a direction to the net of the pool, and said
  "across the N projects" using the number of projects summed, not the number
  that moved.
- **How it was found:** reading the page against the decision cards. No
  figure was wrong and nothing was decided on it.
- **Fix:** the ticket sentence now states the total and the net, then names
  the projects whose net reaches the decision cards' threshold
  (`TICKET_BACKLOG_GROWTH_WATCH_THRESHOLD`, 5), or says that none did. "Grew"
  and "shrank" are listed separately, and a net of zero no longer reads as
  balanced when projects moved in opposite directions. Tests:
  `HeadlineNamesTheProjectsThatMovedTests` (11, among them the 8 Dec record,
  the offsetting cases and the consistency check against the decision cards)
  and `HeadlineOnThePageTests`. Two tests that pinned the old wording were
  rewritten.
- **Not counted among those found by running:** nothing failed.

---

### P. The headline opened "Of 1 tracked projects, 0 are active and 1 have gone stale" (wording defect, found by reading)

- **What was seen (9 Dec 2026):** rendering the page for a one-repository
  deployment, from a synthetic record built only to exercise the rendering
  (not live data). The opening sentence used the plural unconditionally. The
  demo has five projects, so it never showed.
- **Why it matters:** the first sentence a reader of a single-repository
  deployment sees was ungrammatical. Wording only; no figure was wrong.
- **How it was found:** reading the rendered page while preparing a
  single-repository copy.
- **Fix:** the count noun, "is"/"are" and "has"/"have" now follow the
  numbers. Tests: `SingularAndPluralOpeningTests` (4), including that the
  5-project wording of 8 Dec is unchanged.
- **Not counted among those found by running:** nothing failed.

---

### Q. The verifier's search counts came back as zero for a repository that has been renamed (verifier defect, observed on a real run; cause shown on 1 Jan 2027 by before and after)

- **What was seen (18 Dec 2026):** the first live report of the verifier's CI and
  count checks (the run that pulled at 00:42Z). For `tiangolo/fastapi` the
  independent merged-PR, tickets-opened and tickets-closed counts were all 0,
  against the pull's at least 25, at least 3 and at least 3: three DIVERGES.
  On the same query CI status and open issues matched, and for the other four
  repositories the search counts matched exactly.
- **Likely cause (shown on 1 Jan 2027, see the hosted evidence below):** the repository now lives at `fastapi/fastapi`.
  `git ls-remote` returns the same head commit (`be15411…`) under both names,
  GitHub's `fastapi` organisation page lists `fastapi/fastapi`, and the
  repository's own history has a commit renaming its links from `tiangolo/fastapi`
  to `fastapi/fastapi`. A lookup by the old name is redirected; the `repo:`
  filter in a search is not known to be, and zero results fit that. The
  redirect and the search behaviour were not observed directly.
- **The pull's side of it:** the pull read at least 25 merged PRs. Git shows 35
  commits on `main`'s own line in the 14-day window, which is consistent
  with that. It is a plausibility check, not a count of PRs, so it shows the
  verifier's 0 is the doubtful side without proving the pull's figure.
- **Hosted evidence, 19 Dec 05:22Z (report read on 1 Jan 2027):** the first main-repo
  pull after the fix was deployed on 18 Dec (commit `72035de`); the scheduler
  logged `baseline_due`, 28.7h after the 18 Dec 00:42Z pull, and no pull ran in
  between. Its verification report carries the new line "repository name:
  tiangolo/fastapi, fastapi/fastapi, renamed or moved: counts searched under the
  current name". The three figures that were 0 on 18 Dec read: merged PRs, 30d,
  independent 87 against the pull's at least 22; tickets opened, independent 11
  against at least 3; tickets closed, independent 11 against at least 3, each
  shown as a consistent lower bound. Across the whole report, 25 figure rows:
  17 match, 8 are consistent lower bounds, none diverge. Head commit checked
  `be15411`, the same as under both names on 18 Dec.
- **What this shows, and what it does not:** the one input changed between the
  18 Dec and the 19 Dec report is the repository name the searches use, and
  the three zeros became non-zero figures consistent with the pull. That fits a
  rename as the cause and is why Q is counted, found by running. It is a
  before-and-after, not a repeat observation: the verifier no longer searches
  under the old name, so the old name returning zero was not seen a second time,
  and the sandbox cannot reach api.github.com to try it. Counted on that basis
  by the owner's decision of 1 Jan 2027.
- **Fix (built and deployed 18 Dec):** the query now asks for the
  repository's current name. If it differs from the configured one, the
  searches are run again under the current name, and the report adds a line
  saying so. If the zeros persist under the current name, the divergence still
  shows, so the next hosted report settles the cause either way. Seven tests
  (`RenamedRepositoryTests`), among them the persisting-zeros case and a
  failure on the second call being "not checked", not a match.
- **Why it matters beyond the demo:** a renamed or transferred repository is
  ordinary in a real organisation, and the verifier would have reported it as a
  pull error every cycle.
- **Not counted among those found by running:** the divergence was observed, but
  its cause is not shown. It is counted once a hosted report shows the counts
  under the current name.

---

### R. The pull's CI status read only the first 30 check runs, so a failing job was missed (data defect, found by running)

- **What was seen (18 Dec 2026):** the same report. For `psf/requests` the pull
  recorded CI `success`; GitHub's combined state for the same commit
  was `failure`. The page said "The latest
  commit passed its checks."
- **Cause, shown from the raw responses:** the commit has 54 check runs. The
  pull's request named no page size, so GitHub returned its default of 30,
  all `success`. The one failing run, `urllib3 1.x`, a job of the
  3 Dec 22:56Z push, was the 54th of 54 and was never read. The legacy status
  endpoint returned no statuses. Two other explanations offered when the
  divergence first appeared (only `failure` and `timed_out` counting as
  failing, and legacy statuses being ignored) were checked against the saved
  responses and do not apply here.
- **Why it matters:** the commit had a red job and the page said it passed. Of
  the 30 runs the pull read, 15 were a daily `action` job, 7 were Dependabot
  and 6 were jobs of the push itself, so on a commit that stays at the head,
  recurring jobs can crowd the push's own jobs out of the first page.
- **Duration, not established:** only the 18 Dec 00:42Z report was read. The
  nine other hosted pulls since 9 Dec were not, so how long `psf/requests`
  has been recorded as passing is not known.
- **How it was found:** the verifier's first live run, then GitHub's REST
  responses for the two commits (check runs and statuses for each) and a
  100-per-page listing of the `psf/requests` check runs, downloaded by the
  owner and read on 18 Dec.
- **Hosted evidence (read on 1 Jan 2027, from the committed run log):** every
  one of the 110 repo pulls from 18 Dec 15:00Z to 31 Dec 23:41Z used the rollup
  (`graphql_rollup`); none fell back. `psf/requests` is recorded `failure` from
  the 19 Dec 05:22Z pull to the 26 Dec 01:15Z pull (the old reading had said
  `success`) and `success` from the 26 Dec 21:57Z pull, whose newest commit is
  from 26 Dec 21:35Z. The recorded `failure` is GitHub's own rollup and agrees
  with the 18 Dec raw responses; the change back to `success` was not checked
  independently.
- **Fix (built and deployed 18 Dec, commit `72035de`):** the pull now
  asks GitHub for the combined state of the exact commit it just read
  (`statusCheckRollup`, through GraphQL), which covers every check run and
  status on it. Each record carries `ci_source` (`graphql_rollup` or
  `rest_check_runs`). When the rollup cannot be read (no token, an error, a
  commit not shown) the old REST reading is the fallback, now with a page size
  of 100, labelled as such; the page names any repository that used it. A
  second path through the same data (the verifier) still reads the rollup, so
  for CI status that check now tests the pull's plumbing and mapping rather
  than an independent definition.
- **Tests:** `tests/test_ci_rollup.py` (19), including the two real shapes
  (`test_requests_one_failing_job_beyond_the_first_page`), the token being sent
  only in a header, no request when there is no token, every failure mode
  falling back and saying so, and a whole-suite run with a token set in the
  environment showing that no test other than the three deliberate live ones
  reaches the network (the trap of defect N).
- **Counted by the same rule as J and M:** found by running.

---

### S. Review-bot check runs were counted as CI (data defect, found by running)

- **What was seen (18 Dec 2026):** the same report. For `octocat/Hello-World`
  the pull recorded CI `success`; GitHub's combined
  state for it is none (`no_ci_configured`). The page said the latest commit
  passed its checks. The open item "Hello-World's recorded `success` is
  unverified" is closed: it was wrong as a statement about CI.
- **Cause, shown from the raw responses:** the commit has 7 check runs, all named
  `copilot-pull-request-reviewer`, all `success`, dated 25 Jun to 8 Dec 2026,
  and no legacy statuses. The pull treated any check run as CI. GitHub's
  rollup does not include them (it is null). Why it leaves them out is not
  known, and that every non-CI run is left out of the rollup is not shown: only
  this case was seen.
- **Why it matters:** a position line on the page rested on an AI review bot.
- **Hosted evidence (read on 1 Jan 2027):** `octocat/Hello-World` is recorded
  `no_ci_configured` on all 22 pulls since the build.
- **Fix:** the same as R; the rollup is the primary reading. Test:
  `test_hello_world_review_bot_runs_are_not_ci`, which also pins the old wrong
  answer so the difference is on record.
- **Counted by the same rule as J and M:** found by running.

---

### T. Two new tests wrote fake events to the real run log (test defect, found by running)

- **What was seen (18 Dec 2026):** while verifying the update before delivery, the
  full suite was run on a fresh copy of the demo repository and its four state
  files were compared with the originals. `pulse_run_log.jsonl` had gained two
  lines: `repo_pull_succeeded` events for a repository called `a/b`, one with
  `ci_source` `graphql_rollup` and one with `rest_check_runs`.
- **Cause:** `RecordTests` in `tests/test_ci_rollup.py`, written in that build,
  calls `pull_repo_status`, which logs an event per repository. Unlike
  `tests/test_github_pull.py`, it did not point `pulse_log.LOG_PATH` at a
  throwaway file. The same class of defect as F (a test touching real state).
- **Reach:** none outside the sandbox. It was found before the update was
  delivered, so it never ran in the demo repository.
- **Fix and test:** `RecordTests` now redirects the log in `setUp`, and `tearDown`
  fails the test if the real log's bytes changed. A rerun of the whole suite on
  a fresh copy left the four state files byte-identical to the originals. The
  guard covers `RecordTests` only: a new test elsewhere that pulls needs its
  own redirect.
- **A slip in the delivery, recorded:** the 18 Dec update was built before this
  entry and the reconciled counts (16) were written, so the repository's
  documents said fifteen and had no entry T until the 1 Jan 2027 update.
- **Counted by the same rule as F and N:** found by running.

---

### U. The status report named projects nobody tracks, with invented spend (report defect, found by reading)

- **What was seen (31 Dec 2026, read on 1 Jan 2027):** the private single-repository
  trial deployment, tracking one repository. Its `status_report.md` (the 31 Dec
  23:43Z pull) said "Of 6 tracked projects", "Aggregate spend is under plan by
  $29,800", and listed five repositories the trial does not track with code health
  `NO DATA` and budget flags, two of them `OVER` ("needs immediate attention,
  spend over plan"). The same run's `dashboard.html` correctly showed one
  tracked project.
- **Cause:** `pulse_core.build_rows` takes the union of the pulled repositories and
  the repositories in the budget file. `generate_report.py` always joined
  `budget_data.csv`; the trial's starter carried over the demo's copy, naming
  five demo repositories. The starter assembly was my error. The dashboard loads
  delivery data only, so it was unaffected. In the demo repository every budget
  row matches a pulled repository, which is why this never showed there.
- **Duration, not established:** only the 31 Dec report was read. The starter
  carried the file from the start, so earlier reports of the trial (from its
  first run on 18 Dec 14:46Z) probably had the same fault.
- **Second site, `mcp_server.py` (fixed 1 Jan 2027, after the report):** the MCP
  server also joined `budget_data.csv`. It feeds no published output, but an agent
  querying it would have been handed the same phantom projects and the demo's
  spend as verified facts (in the demo repository, `get_portfolio_summary` would
  have returned "Aggregate spend is under plan by $29,800", computed on the 19 Dec pull). It also raised when the
  file was missing, which is why deleting the file failed three tests in
  `tests/test_agent_eval.py` (checked on 1 Jan 2027). The server now loads
  delivery data only, `budget_flag` reads `NOT TRACKED`, the tool descriptions
  and the agent's system prompt no longer promise budget data, and the file can
  stay or go. This completes the fix for U; it is not counted as a further defect.
- **Fix (1 Jan 2027):** `generate_report.py` now loads delivery data only, as the
  dashboard does, and leaves out the Budget column and the "representative" note
  unless the rows it is given really track budget (`build_report(base)` is the
  new entry point). Five tests (`NoPhantomBudgetTests`). Checked against the
  old code: one tracked repository plus a three-repository budget file gave "Of 4
  tracked", the three phantom names, "Aggregate spend" and a Budget column.
- **Detection added (1 Jan 2027):** nothing alerted, because the run succeeded.
  `check_outputs.py`, a step in the scheduled job, now compares the published
  `status_report.md` and `dashboard.html` with `pull_results.json` and fails the
  run when they name a repository that was not pulled, leave one out, give a
  project count that is not the number pulled, or carry any dollar figure. It
  parses the published text, so a fault in the generating code cannot also hide
  itself there. Replayed against U's own input (one tracked repository, a budget
  file naming five demo repositories, the report built the old way), it names the
  five phantom projects, the wrong count and the spend. Run against the real 19 Dec
  `status_report.md` from the demo repository, it flags the report's spend lines
  ("Spend is over plan by $1,500" for `pallets/flask`), which is the same defect
  appearing in the demo's own output; the dashboard from that run passed. 22 tests
  (`tests/test_check_outputs.py`); six deliberate breakages of its comparison, count
  and dollar-figure rules each made at least one test fail. Built and tested in the sandbox; it has not yet run on a
  hosted tick.
- **Counted by the same rule as P:** found by reading an output, so counted among
  those found by reading, not among those found by running.
- **Document slips corrected in the same pass, not counted (as the 18 Dec delivery
  slip was not):** `SOW.md` criterion 12 said "twelve found by reading" and listed
  eleven (U was missing from the list); the status dashboard text said "Two of those
  eleven" after the count became twelve.

### V. The live eval would have passed an answer that was empty or cut off (eval defect, found by reading, fixed before its first run)

- **What was wrong:** `grounding_eval.py` fails an answer when a number or status
  word in it is missing from the tool output. An empty answer, or one cut off part
  way, contains nothing unsupported, so once a tool had been called it was marked
  grounded. So was the loop's own "did not reach a final answer" message.
- **Why it mattered now:** the agent allowed 1,024 output tokens per turn. Thinking
  counts towards that limit and current Opus models always think, so a cut-off
  answer was a real possibility on the first live run, and it would have counted
  as a PASS in the one result that could support a tier claim.
- **A second gap, same function:** one API error (a bad key, no credit) would have
  stopped the whole eval before any report was written.
- **How it was found:** by reading the code before giving the owner instructions to
  run it, on 1 Jan 2027. No live run had happened, so no result was affected.
- **Fix:** the loop reports why it ended; the eval fails an answer that is empty,
  unfinished or out of rounds, and records an error as that question's failure and
  carries on. The limit is 8,192 tokens. The raw results file now keeps each tool
  output, which is needed to judge whether a FAIL is a fabrication.
- **Regression tests:** `UnfinishedAnswerTests` and `test_the_loop_reports_why_it_ended`.
- **Counted** among those found by reading.

### Changes of 1 Jan 2027 that are not defects

- **Exact counts (finishes the follow-up named in H).** Where a page comes back full,
  the pull now takes GitHub's own total. A page that was not full keeps its own
  count. A total below what the page showed is refused and logged, and the lower
  bound stands. Built against fakes; not yet run on a hosted pull.
- **Exact package versions.** `requirements.txt` now pins `requests`, `mcp` and
  `anthropic`. `mcp` is 2.3.0, not the newest 2.4.1, because 2.4.1 cannot be
  installed on Python 3.10, which the tests cover. With a version range, 3.10
  would install an older `mcp` than 3.11 and 3.12 did.

---

## What this log is, and isn't

Seventeen real defects across this build, its first hosted days, the
private-deployment preparation, the first scheduled ticks after it and the
verifier's CI and count checks (six before hosting, four in the first
hosted days, one on 30 Nov, one on 2 Dec, one on 8 Dec, four on 18 Dec), zero
of them hypothetical, each closed with a fix and a permanent regression
test (R and S are confirmed on hosted runs; Q's cause was shown by before and
after on the 19 Dec report; T was fixed before delivery).
Thirteen further gaps found by reading or reasoning are
recorded separately and not counted. This is not evidence
that the system is now defect-free — `GAP_ANALYSIS.md` names a long list
of things that have never been exercised at all (concurrency, real
scale, a live model actually calling these tools, a real alert firing). It is
evidence of a discipline: every time a piece of this system was actually
run for the first time, under real conditions, something was found — and
the response each time was a fix plus a test that makes the same mistake
structurally harder to reintroduce, not a patch and a hope. Incidents #5
and #6 are the clearest illustration of why that discipline matters:
both lived in the one layer (`agent_client.py`) that had sat untested
the longest, and both were found the first hour anything actually
exercised it.
