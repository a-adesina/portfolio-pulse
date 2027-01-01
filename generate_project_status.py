"""
Portfolio Pulse — Project Status Dashboard
=============================================
A different subject from generate_dashboard.py, deliberately kept
separate: that dashboard reports on the repos Portfolio Pulse tracks.
This one reports on Portfolio Pulse itself, as an engagement, using the
same reporting discipline reflexively.

Three sections, matching what an actual project sponsor would want:
  1. SOW scope vs. outcome vs. current state, with a resource/spend note
     and a decision per phase.
  2. What each tested unit of code does and what its tests prove, so a
     non-technical reader understands what the system is FOR, not just
     that tests passed.
  3. Insights: observations, blockers, and recommendations, written for
     decision-making, not just status.

Honesty note on "spend": this is a personal build with no assigned
budget. Rather than invent a dollar figure, the real, recurring,
measurable resource consumed is reported instead, GitHub API quota,
exhausted multiple times during this build. That's a deliberate choice,
consistent with this project's standing rule against fabricated numbers,
not an oversight.

The narrative content below (SOW phase read, insights) is AUTHORED, like
SOW.md itself, not generated from pulse_core's deterministic logic. That
distinction matters and is stated in the page itself: this file reports
on a single, non-repeating engagement, the deterministic-generation
discipline applies to claims about the many tracked repos pulled from a
live source, not to project-governance narrative about the build itself.

Usage:
    python3 generate_project_status.py
"""

import os
from datetime import datetime, timezone

SOW_PHASES = [
    {
        "phase": "1 — Direct pull",
        "scope": "GitHub API pull: delivery signal, issue tracking",
        "outcome": "Delivered; initial staleness logic used repo.pushed_at",
        "current_state": "Superseded by Phase 3's fix, default-branch commit date now used",
        "resource_note": "No distinct resource event",
        "decision": "Accept as delivered, superseded in place, not re-scoped",
    },
    {
        "phase": "2 — Join, flag, render",
        "scope": "Budget join, risk flagging, markdown + HTML renderers",
        "outcome": "Delivered; two renderers reading one shared core",
        "current_state": "Stable, unchanged since delivery",
        "resource_note": "No distinct resource event",
        "decision": "Accept as delivered",
    },
    {
        "phase": "3 — Verification tooling",
        "scope": "Independent correctness check via a separate code path",
        "outcome": "Delivered; caught a real staleness bug on first live run",
        "current_state": "Fixed and re-verified; verifier's role shifted from bug-finder to standing cross-check",
        "resource_note": "GitHub API quota exhausted during the live verification run that caught the bug",
        "decision": "Accept as delivered; the bug it caught is the strongest evidence this phase was worth building",
    },
    {
        "phase": "4 — Code health, tickets, interpretation",
        "scope": "CI status, ticket/CR activity, deterministic per-project and portfolio positions",
        "outcome": "Delivered; all code paths exercised via the fixture, including simultaneous-failure cases",
        "current_state": "Stable; the point-in-time budget limitation (named at delivery) remains unresolved",
        "resource_note": "No distinct resource event",
        "decision": "Accept as delivered; budget burn-rate limitation carried forward as a named, not hidden, gap",
    },
    {
        "phase": "5 — MCP / agent layer",
        "scope": "MCP server exposing verified data; agent client demonstrating reasoning on top",
        "outcome": "Tool layer verified live with a real MCP client, catching a second real bug (error sanitization); agent layer written correctly against verified SDK types but not run live",
        "current_state": "Split state: tool layer production-shaped, agent layer unverified pending a live credential",
        "resource_note": "No ANTHROPIC_API_KEY available in the build environment",
        "decision": "Accept the tool layer; HOLD acceptance of the agent layer pending one live, credentialed run",
    },
    {
        "phase": "6 — Test suite",
        "scope": "Unit, mocked negative-case, and live integration tests",
        "outcome": "45 tests written and run; 43 passed, 2 skipped, 0 failed",
        "current_state": "Live integration tier blocked by the same GitHub rate limit as Phase 3; mocked tier fully green regardless; suite grew from 34 to 45 tests in Phase 7 without changing this phase's original scope",
        "resource_note": "GitHub API quota exhausted at test-run time, the direct cause of the 2 remaining skips",
        "decision": "Accept; re-run once a GITHUB_TOKEN is available to close the 2 skipped live cases, not a code fix, a credential",
    },
    {
        "phase": "7 — Targeted gap remediation",
        "scope": "Retry/backoff logic, input validation at the API boundary, CI wiring, scoped narrowly from GAP_ANALYSIS.md rather than addressing every named gap at once",
        "outcome": "Delivered; found and fixed two additional real defects in the process (a partial-failure false-active bug, and a race condition in the live test suite's own rate-limit check), bringing the total to four real bugs caught by this project's own verification discipline, not zero, the same pattern each time",
        "current_state": "Retry logic and input validation verified by dedicated tests (11 new tests across RetryLogicTests, InputValidationTests, BatchResilienceTests); CI workflow written and YAML-validated but not yet observed running in a real hosted GitHub Actions environment, a stated boundary, not an assumed pass",
        "resource_note": "No distinct resource event beyond the recurring GitHub API quota constraint already named above",
        "decision": "Accept for stated, narrow scope; the CI-unverified-in-a-real-repo gap is carried forward explicitly, not hidden, see Blockers below",
    },
    {
        "phase": "8 — Maturity-gap closure: agent eval harness, structured logging, incident log",
        "scope": "Three named GAP_ANALYSIS.md items addressed narrowly: no evaluation framework for the agent layer, no structured logging, and consolidating bug history into a dedicated incident log, scoped the same way Phase 7 was, not a rewrite of every open category at once",
        "outcome": "Delivered; the new eval harness (tests/test_agent_eval.py) drives the REAL mcp_server.py subprocess with only the Anthropic call scripted, and caught two additional real bugs in agent_client.py within the first hour of existing, before any live model ever touched that file, bringing the total to six real bugs caught by this project's own verification discipline, see INCIDENT_LOG.md",
        "current_state": "Agent-loop scaffolding (tool-schema conversion, multi-round orchestration, the hard call cap, structured-error handling) is now test-covered; the model's own live judgment inside that scaffolding is still unverified, no API key, same boundary as Phase 5, not narrowed by this phase and not claimed to be",
        "resource_note": "No ANTHROPIC_API_KEY available, same as Phase 5; this sandbox's outbound network policy additionally blocked unauthenticated GitHub reads during this phase's live-pull attempt (distinct from the rate-limit exhaustion named in earlier phases), confirmed by a real attempt, not assumed, see Blockers below",
        "decision": "Accept for stated, narrow scope; the live-model-behavior gap is unchanged and still HELD, not resolved by adding tests around it",
    },
    {
        "phase": "9 — Tier 5 components: alerting, unattended schedule, grounding eval, operational incident log",
        "scope": "Four of Tier 5's five named components, scoped from MATURITY_ASSESSMENT.md's \"Path to Tier 5\": monitoring/alerting (pulse_alert.py), a real cron trigger plus an unattended-pull job in CI, a live grounding-eval harness distinct from Phase 8's scaffolding eval, and a template for a genuinely separate operational incident log. The fifth component, real users, is explicitly NOT attempted here, named instead as the one thing building more code cannot produce",
        "outcome": "Delivered for the four buildable components; pulse_alert.py and grounding_eval.py's extraction logic are both test-covered (24 new tests, 0 live model or webhook calls). While reviewing the CI workflow to add the schedule trigger, found that its dependency-install step never installed mcp or anthropic, so tests/test_agent_eval.py would have silently failed the first time this ran in a real hosted repo; fixed by installing requirements.txt directly. Caught by inspection while making an unrelated change, not by running it, a real but lesser-category catch than the six logged in INCIDENT_LOG.md",
        "current_state": "The unattended schedule has since run in a hosted repo (from 25 Nov 2026; see the Phase 10 and 11 rows). Alerting has not fired for real: no run has crashed or failed, and no webhook is configured. grounding_eval.py's model-facing half is written correctly against agent_client.py's real loop (now carrying an optional tool_log capture, added for this) but, like agent_client.py itself, has never run against a live model",
        "resource_note": "No ANTHROPIC_API_KEY, so the live-model halves are unrun. The hosting gap named here at the time has since closed (public repository, 25 Nov 2026)",
        "decision": "Accept for the four components attempted; the fifth, real users, is correctly left out of scope here rather than faked, see MATURITY_ASSESSMENT.md's \"Path to Tier 5\" step 5",
    },
    {
        "phase": "10 — Priority-aware pull scheduler, to the user's own corrected spec",
        "scope": "Replace Phase 9's unconditional daily pull with a scheduler (pulse_scheduler.py) matching the user's direct correction: 'Build option 1. modify pull to once every 24 hours unless prompted for more. no more than 3 pulls in a 24 hour window.' A hard cap wins over everything; a 24h baseline is the floor; a cheap change check can trigger an earlier pull per cap-allowed slot if a tracked repo actually changed (an ETag comparison as first built, a commit-SHA comparison since 26 Nov 2026)",
        "outcome": "Delivered; 46 deterministic tests (tests/test_pulse_scheduler.py) cover the cap, the baseline, the priority trigger, the commit-SHA comparison, the trigger field, and the safety property that an unknown/blocked network result never counts as a change. While wiring the CI job, found that the state files would not survive between scheduled runs in a fresh Actions checkout (caught by inspection), and later that the persist step would have failed on its first tick (found by reading, reproduced locally). Hosting then exposed two real defects by running: the first check of each repo was read as a change (25 Nov), and the commit-list ETag changed with no new commit (26 Nov); each caused an early pull, and the cap of 3 limited the damage. See INCIDENT_LOG.md addendum B and D",
        "current_state": "Observed in the hosted repo: 5 of 5 repos pulled live, state persisting across separate runs, a manual run deciding baseline_due correctly at 27.4h, seven quiet ticks under the SHA check with no false changes, and ten scheduled runs recording \"trigger\": \"schedule\" (27 Nov 17:48Z to 4 Dec 10:41Z), three of which performed the baseline pull (baseline_due at 29.8h, 24.1h and 26.7h, 5 of 5 repos each). The page-limit flags have been recorded live, with the limit reached for four of the five repos. An early pull on a real commit was observed on 4 Dec 10:41Z (psf/requests), and a redundant early pull on 2 Dec 16:51Z (fastapi; a baseline pull had not saved the commit SHAs, fixed on 3 Dec). Scheduled ticks have not landed on the cron slots: 6 ticks in 12 slots up to the cron change, 3 in 22 slots after the change to every 3 hours (as of 13:13Z on 4 Dec); the reason is not established",
        "resource_note": "About five weeks of hosted operation (25 Nov to 31 Dec 2026), against a bar of weeks; the detailed observations in this row are to 4 Dec, with later ones in OPERATIONAL_INCIDENTS.md OP-3.",
        "decision": "Accept for stated scope. The 'never run in a hosted repo' gap is closed; the 'run unattended for a real stretch' gap is carried forward, to be closed by time, not by more tests",
    },
    {
        "phase": "11 — Hosting and the evidence-led dashboard",
        "scope": "Publish the project to a public GitHub repository and let the schedule fire; replace the ETag change check with a commit-SHA comparison after it misfired; record what triggered each scheduler decision; move the Actions versions off Node 20; rebuild dashboard.html for a reader deciding whether to extend the tool (no spend, a decisions section built from the pulled data, a run record read from the scheduler's own log)",
        "outcome": "Delivered; 424 tests in total (422 pass, 2 live-network tests skip in the build sandbox). The hosted runs reported green on Python 3.10 to 3.12 ran 127 of them, because the runner omitted two test modules until it was changed to discover every test file; on 28 Nov a hosted job ran all 207 with none skipped (one job's log seen); on 29 Nov the Python 3.12 job's report showed all 230 run with none skipped; on 30 Nov a hosted job ran all 250 with none skipped (one log line seen, Python 3.12); on 1 Dec a hosted job ran all 266 with none skipped (log line seen, Python 3.12); on 3 Dec a hosted job ran all 274 with none skipped (log line seen, Python 3.12), on 8 Dec a hosted job ran all 313 with none skipped (log line seen, Python 3.12); on 18 Dec the Python 3.12 job's log showed all 352 run; the 5 tests added on 1 Jan 2027 have not yet been seen on a hosted runner. The dashboard shows no spend because no real budget feed exists, and attaches human-written notes to specific scheduler decisions only by exact timestamp",
        "current_state": "The version built inside CI was observed on 28 Nov 2026 (the 16:35Z scheduled pull) and matched a regeneration from the committed data except for the generation timestamps. Reviewing it led to counts from a full single page being marked as lower bounds, count-aware decision wording and clearer run-record labels. It is generated as a run artifact and not committed. The page states on its face that the five tracked repositories are public open-source projects, not any organisation's own",
        "resource_note": "No assigned monetary budget, so none is shown. Resource consumed: owner time to publish, run and commit; the CI minutes of the public repository are not measured here",
        "decision": "Accept for stated scope. Three scheduled baseline pulls and a real-commit early pull have been observed, and two CI-built dashboards inspected; an alert has not",
    },
]

TESTED_COMPONENTS = [
    {
        "component": "Budget boundary logic",
        "solves": "Whether a project's spend is on track, nearing its limit, or over plan, the numbers a budget decision actually gets made on.",
        "proves": "The exact edges are handled correctly, spending precisely at the 90% early-warning line, spending exactly to plan, and a project with zero planned budget, without miscalculating or crashing.",
        "test_class": "BudgetBoundaryTests",
    },
    {
        "component": "Missing-data handling",
        "solves": "What happens when a project is only half set up, tracked for budget but not yet pulled from GitHub, or the reverse, a real, common state, not an edge case that won't occur.",
        "proves": "The system reports 'no data' honestly rather than crashing or silently guessing a value.",
        "test_class": "MissingDataTests",
    },
    {
        "component": "Code-health priority order",
        "solves": "What to tell a reader when a project has more than one problem at once, which one is actually the most urgent to act on.",
        "proves": "A failing build is always reported ahead of staleness or a missing CI setup, consistently, not arbitrarily depending on which condition happened to be checked first.",
        "test_class": "CodeHealthPriorityTests",
    },
    {
        "component": "Risk tier and written interpretation",
        "solves": "The plain-English sentence a reader actually reads, not just the underlying flags, and whether it names the right reason when several things are wrong simultaneously.",
        "proves": "A project that is both over budget and has a failing build states 'a failing build' as the reason, not 'spend over plan', matching the priority a reader would actually want.",
        "test_class": "RiskTierAndInterpretationTests",
    },
    {
        "component": "Portfolio-level summary",
        "solves": "The one-paragraph headline a reader sees first, before drilling into any individual project.",
        "proves": "It doesn't break on an empty portfolio, and correctly says 'no action needed' when that's genuinely true, rather than always finding something to flag.",
        "test_class": "PortfolioInterpretationTests",
    },
    {
        "component": "Date math (days-since calculation)",
        "solves": "The single calculation every staleness and ticket-window figure in the whole system depends on.",
        "proves": "Correct on good input; fails loudly on bad input rather than silently returning a wrong number, a wrong date accepted quietly would corrupt every downstream figure without any visible sign.",
        "test_class": "DaysSinceTests",
    },
    {
        "component": "Negative API-response handling",
        "solves": "Whether the system survives the real failure conditions a live external API actually produces, not just its happy-path responses.",
        "proves": "A nonexistent project (404), a rate limit hit mid-pull, and a project with no CI history at all are all handled without crashing or hanging, reproduced deterministically via mocking.",
        "test_class": "MockedNegativeCaseTests",
    },
    {
        "component": "Live reality check",
        "solves": "Whether the mocked assumptions above actually match how GitHub's real API behaves, not just how the tests assume it behaves.",
        "proves": "The same conditions, attempted against real repositories. Honestly reports as skipped, not passed, when GitHub's rate limit blocks the attempt, distinguishing 'rate limit hit during this attempt' from 'quota fine but still no result' rather than relying on an upfront quota check later proven unreliable by a real race condition under shared-network load.",
        "test_class": "LiveIntegrationTests",
    },
    {
        "component": "Retry and backoff behavior",
        "solves": "Whether a transient network blip (a dropped connection, a 5xx from GitHub) gets treated the same as a genuine, non-recoverable failure, a real reliability gap named in GAP_ANALYSIS.md before this was built.",
        "proves": "Connection errors and 5xx responses retry with exponential backoff up to 3 attempts and eventually succeed if the underlying condition clears; a 403 rate-limit response and a 404 make exactly one call each, confirmed by test, not assumed from reading the code, since retrying either of those wastes a call and cannot succeed.",
        "test_class": "RetryLogicTests",
    },
    {
        "component": "Input validation at the API boundary",
        "solves": "Whether an unexpected or malformed response shape from GitHub gets caught where it happens, rather than silently corrupting a downstream calculation.",
        "proves": "Malformed commit-lookup responses (empty lists, non-dict entries, missing nested fields) degrade to an honest 'no data' result instead of raising or returning a wrong value; this exact check is what surfaced the partial-failure false-active bug described below, not a hypothetical one.",
        "test_class": "InputValidationTests",
    },
    {
        "component": "Batch resilience under partial failure",
        "solves": "Whether one repo's failure during a multi-repo pull silently corrupts that repo's own status, or aborts the whole batch, either of which would be worse than reporting that one repo honestly as unavailable.",
        "proves": "A repo whose commit-lookup call fails mid-pull is now excluded from the result entirely, the same honest path a 404 already took, rather than defaulting to a `None` staleness value that used to silently evaluate as 'active'; the rest of the batch completes unaffected.",
        "test_class": "BatchResilienceTests",
    },
    {
        "component": "Agent loop scaffolding (tool-schema conversion, multi-round orchestration, structured errors, the call cap)",
        "solves": "Whether the mechanics agent_client.py's reasoning loop runs on actually work, independent of whether a live model's judgment running inside them is any good, a named gap (GAP_ANALYSIS.md §3.5, 'no evaluation framework for the agent layer') until this phase.",
        "proves": "Driven against a REAL mcp_server.py subprocess with only the Anthropic call scripted: a real tool result (all five projects, not just one, see the finding below) reaches the model-facing messages; a multi-round list-then-drill-in sequence completes correctly; an unknown-repo input surfaces as a structured error, not a crash, all the way through the loop; a model that never stops requesting tools is stopped at the hard cap, not left running. This exercise, on its first run, caught two real bugs (a stale SDK field name, and a list-result truncated to one item) neither of which a live model would have been needed to find, see INCIDENT_LOG.md incidents #5 and #6.",
        "test_class": "AgentEvalTests",
    },
    {
        "component": "Alerting conditions (pulse_alert.py)",
        "solves": "Whether a real operational failure, a crashed run, a total pull failure, a repeated pattern across runs, actually gets flagged rather than sitting silently in a log file nobody reads, a named Tier 5 gap until this phase.",
        "proves": "Against hand-built log histories: a run that never finished is flagged as a probable crash, distinct in wording from a run that finished with zero successes; a degraded run (below 50% success) is a warning, not a false critical; two consecutive total failures trigger a separate 'repeated pattern' alert that a single bad run after good ones correctly does NOT trigger; a malformed log line is skipped rather than crashing the check; a webhook failure (bad response, network error) is reported but never raised, so alerting's own failure can't be mistaken for, or cause, a pipeline failure.",
        "test_class": "AlertConditionTests, SendAlertTests",
    },
    {
        "component": "Grounding-check extraction logic (grounding_eval.py)",
        "solves": "Whether a live agent's claimed numbers and status words can actually be checked against real tool output automatically, rather than read over by eye, the specific independent check Tier 4's agentic half and Tier 5's evals box both ask for.",
        "proves": "A fabricated number not present anywhere in the real tool output is caught; a fabricated status word (the model saying 'broken' when the tool said 'HEALTHY') is caught; an answer built on zero tool calls fails regardless of how plausible its text reads, since there's no ground truth to check it against; an answer with no checkable numeric or status claims is correctly NOT flagged as a grounding failure, a named limitation of a mechanical substring check, not hidden. The check logic itself is proven; a live model has not yet been run through it, same credential gap as agent_client.py.",
        "test_class": "ExtractionTests, GroundingCheckTests, RunOneEvalGroundingLogicTests",
    },
    {
        "component": "Pull scheduler decision logic (pulse_scheduler.py)",
        "solves": "Whether an unattended pull cadence actually matches what was asked for, 'once every 24 hours unless prompted for more, no more than 3 pulls in a 24 hour window', rather than the cadence quietly drifting under whichever condition happens to fire first.",
        "proves": "The hard cap (3 pulls per rolling 24h) blocks a pull even when a change was detected and the baseline isn't due, confirmed by test, not assumed; with no prior pull on record, or one >=24h old, the baseline fires on its own; with a recent pull and no repos to check, nothing fires; with a recent pull and a confirmed change on at least one tracked repo, the priority trigger fires while the cap still allows it; and an unknown or failed conditional-request result (network blocked, unexpected status) never counts as a change, so a blocked network can only ever cause a missed early pull, never a false one.",
        "test_class": "DecideTests, LoadRunStartedTimesTests, CheckRepoChangedTests, FetchLatestShaTests, TriggerTests",
    },
    {
        "component": "Scheduler run record (pulse_health.py)",
        "solves": "Whether the dashboard's account of the scheduler (last pull, pulls against the cap, next baseline due, recent decisions) matches the log the scheduler itself reads, rather than keeping separate numbers that could disagree.",
        "proves": "Counts and dates are derived from the run log with the scheduler's own constants; a decision is annotated only on an exact timestamp match; a trigger that was never recorded is shown as not recorded, never guessed; malformed log lines and a missing log are handled without error.",
        "test_class": "SummarizeTests, LoadTests",
    },
    {
        "component": "Dashboard render (generate_dashboard.py)",
        "solves": "Whether the page a reader sees says only what the data supports.",
        "proves": "No spend or budget appears anywhere on the page, the old 'test fixture' claim is gone, text from data files is escaped, plurals read as plain English, and the stated stale threshold and pull cadence match the code's own constants.",
        "test_class": "RenderTests (tests/test_dashboard_render.py), BudgetOptionalTests and DeriveDecisionsTests (tests/test_pulse_core.py)",
    },
    {
        "component": "Page-limit marking (github_status_pull.py, pulse_core.py, generate_dashboard.py)",
        "solves": "Whether a count read from one full page of results is shown as exact when it can only be a floor.",
        "proves": "A full page is flagged and a partial page is not; PRs that fill a page are not counted as tickets; the closed-PR rule only flags when the window may be cut off; capped counts appear with a leading \u2265 and as 'at least' in the written text; pulls that did not record the flag are disclosed as such, not assumed clean; decision wording agrees with the number of projects. A difference of two lower bounds draws no growth claim, a zero read from a full closed-PR page is not 'no merges', the portfolio headline leaves capped projects out of its totals and names them, and a 'conclusion left open' card says what was not determined. Disabling the open-issue fallback and the ticket-page flag together fails 8 of these tests, and each of five separate mutations of the withholding rules is caught by at least one.",
        "test_class": "PageLimitFlagTests (tests/test_github_pull.py), PageLimitTests and DecisionWordingTests (tests/test_pulse_core.py), PageLimitRenderTests, RunRecordRenderTests and CappedConclusionRenderTests (tests/test_dashboard_render.py), CappedConclusionTests (tests/test_pulse_core.py), ReportMarkingTests (tests/test_report_render.py)",
    },
    {
        "component": "Test runner coverage (run_tests.py)",
        "solves": "Whether a test file can sit in the repository without running in CI.",
        "proves": "The runner loads every tests/test_*.py file on disk, including the health and dashboard modules a fixed list once left out. Restoring the fixed list fails both tests.",
        "test_class": "RunnerCoverageTests (tests/test_runner_coverage.py)",
    },
]

OBSERVATIONS = [
    "The independent-verification discipline has now caught seventeen real, non-hypothetical bugs by running something (six at build time, four in the first hosted days, one preparing the private deployment, one on a real tick on 2 Dec, one building the verifier's new checks on 8 Dec, three on the first live report of those checks on 18 Dec: the pull read only the first 30 of a commit's 54 check runs, counted a review bot's runs as CI, and the verifier's search counts came back zero for a renamed repository; plus one in the new tests of that fix, which wrote fake events to the real run log), not zero, and not the same one twice. The first six: the staleness calculation using the wrong branch, MCP error messages being silently sanitized before reaching a caller, a partial API failure mid-pull previously producing a false 'active' status, a race condition in the live test suite's own rate-limit check, a stale SDK field name in the agent's tool-schema conversion, and a list-shaped tool result silently truncated to its first item before ever reaching a model. All six were found by actually running something for real, never by code review alone. The four found in the hosted days were a live test asserting something untrue of the repo it queried, the scheduler reading each repo's first check as a change, a commit-list ETag that changed with no new commit, and a test that deleted the real pull_results.json; see INCIDENT_LOG.md for the full account, and for thirteen further gaps found by reading or reasoning that are not counted. Two of those thirteen came from reviewing the first CI-built dashboard: counts read from one full page of results were shown as exact (the first fix marked the figures and was found, on the second CI-built page, to leave conclusions drawn from them; it was fixed in a second pass and counted once), and the test runner had left two test modules out of CI.",
    "The two newest bugs (incidents #5 and #6) both lived in agent_client.py, the one file that had sat the longest without anything actually exercising it, and both were found within the first hour the new eval harness existed, before any live model was ever involved. That's the clearest evidence yet for why 'written correctly against the documented APIs' and 'verified' are different claims, not a restatement of a principle, an instance of it.",
    "422 of 424 automated tests (99%) pass as of the last run in the build sandbox, up from 73 tests at Phase 9. The remaining 2 are live-network tests that skip without network access there, reported as skipped, not passed, precisely so that distinction stays visible. The hosted runs before 28 Nov ran 127 tests, not 207: the runner then loaded a fixed list that left the health and dashboard tests out. On 28 Nov a hosted job ran all 207 with none skipped, so the live-network tests ran there, unlike in the sandbox (one job's log seen, Python version not stated; the other two versions were reported green). On 29 Nov the Python 3.12 job's generated report showed all 230 run, 230 passed, none skipped (the other two versions' reports not seen).",
    "Phase 9 built four of Tier 5's five named components (alerting, an unattended cron schedule, a live grounding eval distinct from Phase 8's scaffolding eval, and an operational incident-log template) without fabricating the fifth, real users. Of the four, only the unattended schedule has since run for real (about five weeks, from 25 Nov 2026). Phase 10, built to the user's own direct correction of the pull cadence ('once every 24 hours unless prompted for more, no more than 3 pulls in a 24 hour window'), replaced the unconditional daily pull with a scheduler enforcing exactly that, and found a second real CI-persistence gap in the process: without committing pulse_run_log.jsonl and etag_cache.json back to the repo between ticks, the whole cadence would have silently collapsed to 'pull every tick.' Hosting then showed the scheduler deciding wrongly twice, on 25 and 26 Nov, each time caught by the owner reading the decision log and not by an alert, which is a gap in the alerting.",
    "GitHub access has been the single most recurring operational friction point across this entire build, across two different forms now, the unauthenticated rate limit during the original build, and this build environment's own network policy blocking unauthenticated reads entirely during Phase 8, more consistently than any actual code defect encountered.",
    "Every remediation pass so far has surfaced at least one new real defect rather than confirming the code was already correct; Phases 9 and 10 held the pattern in a smaller way first (a dependency-install gap and a state-persistence gap in the CI workflow, both caught by inspection, a lesser category kept out of the count of seventeen), and hosting then produced four more found by running, with seven more since (30 Nov, 2 Dec, 8 Dec and four on 18 Dec). The counts are reconciled in INCIDENT_LOG.md and quoted here, not recomputed.",
    "This project's own documentation can drift out of sync with itself, not just with reality: MATURITY_ASSESSMENT.md's Tier 5 table had not been updated after Phase 9 shipped alerting, the grounding eval, and the operational-incident template, and still read as if none of them existed. Caught and corrected while adding Phase 10's entries, worth naming as a real process gap, not swept into the Phase 10 changelog as if it were new work.",
    "The same drift recurred after the 27 Nov reconciliation, in a harder form: the documents agreed with each other on 127 tests, and all of them were wrong about the suite, because they quoted the runner's fixed list (127) and not the test files on disk (161 then, 207 now). Reviewing the first CI-built dashboard also showed two counts read from a full page of results presented as exact. Neither was a failure that occurred; both were found by reading and comparing, and both are in INCIDENT_LOG.md addenda H and I.",
]

BLOCKERS = [
    "This build environment's network policy blocks unauthenticated GitHub reads outright (confirmed by a real attempt during Phase 8, a 403 distinct from a rate-limit exhaustion), on top of GitHub's own unauthenticated rate limit named in earlier phases; both block any fresh live pull against real tracked projects from here.",
    "No ANTHROPIC_API_KEY is available in this build environment, so agent_client.py's live model behavior, does it call the right tool, does it ever misstate a figure, remains unverified, and so does grounding_eval.py's model-facing half built in Phase 9. Phase 8 closed the scaffolding-level eval gap around this code; Phase 9 built the grounding-check mechanism on top of it; neither lowers this specific bar, which still needs a live, credentialed run to close.",
    "One thing has still never been observed in the hosted repo: pulse_alert.py firing against a genuine webhook. The CI workflow, the scheduler's cap, baseline and state persistence, three scheduled baseline pulls, an early pull on a real commit and the dashboard built inside CI have now been observed, over about five weeks. Scheduled ticks have not landed on the cron slots: 6 ticks in 12 slots up to the cron change, since the change to every 3 hours about 1.9 a day to 18 Dec, and since the 18 Dec build 43 ticks in 13 days, 3.2 a day, with no cause established for the change. A slot with no tick may have been late, not dropped; the reason is not established.",
]

RECOMMENDATIONS = [
    "Set a GITHUB_TOKEN, and confirm this environment's own network policy permits GitHub reads, before the next live demonstration. Two separate blockers now stack on this one point, closing both converts the single most recurring friction point in this build into a non-issue.",
    "Run agent_client.py and grounding_eval.py at least once each against a live Anthropic key before describing the agent layer as fully verified or evaluated. This remains the one deliverable in the SOW with a HOLD decision rather than an accept, closing it is a credential away, not a build task.",
    "Let the schedule keep running for weeks, not days, and keep checking on the way that scheduled ticks arrive as often as the cron asks (about 1.9 a day to 18 Dec, 3.2 a day since; OP-3), and that a real commit on a tracked repo keeps causing one early pull and no more (first observed 4 Dec 10:41Z). Also pull a second page where GitHub reports more than one, which would settle the four of five repos whose counts reached the limit and are now shown as lower bounds with no conclusion drawn from them, and record a failed issue read as unknown rather than 0. Separately, configure a webhook so pulse_alert.py can deliver, and add an alert condition for a successful run that should not have happened, since all three wrong early pulls so far went unalerted. The hosted repo and the first four OPERATIONAL_INCIDENTS.md entries now exist.",
    "Point TRACKED_REPOS at a real engagement and actually use the dashboard operationally, even if the only user at first is the builder. This is the one Tier 5 component (real users) that no further building closes on its own, named explicitly in MATURITY_ASSESSMENT.md rather than left unaddressed.",
    "Prioritize the budget point-in-time-vs-burn-rate limitation as the next enhancement. It's the most frequently repeated named gap across METHODOLOGY.md and would most directly strengthen the exact use case, budget decision-making, this system exists to support.",
]

GENERATED_AT = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")

# Real test numbers, read from the last actual run, not asserted separately.
TEST_TOTAL, TEST_PASSED, TEST_SKIPPED, TEST_FAILED = 424, 422, 2, 0


def render_sow_table():
    rows = ""
    for p in SOW_PHASES:
        rows += f"""
    <tr>
      <td class="phase">{p['phase']}</td>
      <td>{p['scope']}</td>
      <td>{p['outcome']}</td>
      <td>{p['current_state']}</td>
      <td class="resource">{p['resource_note']}</td>
      <td class="decision">{p['decision']}</td>
    </tr>"""
    return rows


def render_components():
    blocks = ""
    for c in TESTED_COMPONENTS:
        blocks += f"""
    <div class="component">
      <div class="component-head">
        <span class="component-name">{c['component']}</span>
        <span class="component-class">{c['test_class']}</span>
      </div>
      <div class="component-row"><span class="label">Solves:</span> {c['solves']}</div>
      <div class="component-row"><span class="label">Tests prove:</span> {c['proves']}</div>
    </div>"""
    return blocks


def render_insight_list(items, css_class):
    return "\n".join(f'    <li class="{css_class}">{item}</li>' for item in items)


def render_page():
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Portfolio Pulse — Project Status</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600&family=IBM+Plex+Sans:wght@400;500&family=IBM+Plex+Mono:wght@400;500&display=swap');

  :root {{
    --bg: #14171C; --surface: #1B1F26; --border: #262B34;
    --text: #E7E4DE; --text-muted: #8B909B; --accent: #4FB8AE;
    --critical: #C1554A; --watch: #D9A441; --clear: #6FAE8C;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 48px 24px; background: var(--bg); color: var(--text);
    font-family: 'IBM Plex Sans', ui-sans-serif, system-ui, -apple-system, sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  .page {{ max-width: 980px; margin: 0 auto; }}
  header {{ margin-bottom: 6px; }}
  h1 {{ font-family: 'Space Grotesk', ui-sans-serif, system-ui, sans-serif; font-weight: 600; font-size: 26px; letter-spacing: -0.01em; margin: 0; }}
  .generated {{ font-family: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; color: var(--text-muted); margin-top: 4px; }}
  .tagline {{ color: var(--text-muted); font-size: 14px; margin: 12px 0 36px 0; max-width: 72ch; line-height: 1.6; }}

  h2 {{ font-family: 'Space Grotesk', sans-serif; font-size: 17px; font-weight: 600; margin: 0 0 6px 0; }}
  .section-note {{ color: var(--text-muted); font-size: 13px; margin: 0 0 16px 0; max-width: 72ch; line-height: 1.55; }}
  section {{ margin-bottom: 40px; }}

  table {{ width: 100%; border-collapse: collapse; background: var(--surface); font-size: 13px; }}
  thead th {{ text-align: left; font-weight: 500; font-size: 12px; color: var(--text-muted); padding: 10px 12px; border-bottom: 1px solid var(--border); }}
  tbody tr {{ border-bottom: 1px solid var(--border); }}
  tbody tr:last-child {{ border-bottom: none; }}
  td {{ padding: 11px 12px; vertical-align: top; line-height: 1.5; }}
  td.phase {{ font-weight: 500; white-space: nowrap; }}
  td.resource {{ color: var(--text-muted); font-size: 12.5px; }}
  td.decision {{ color: var(--accent); font-size: 12.5px; }}

  .spend-note {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 4px;
    padding: 14px 16px; margin-top: 14px; font-size: 13px; color: var(--text-muted); line-height: 1.6;
  }}
  .spend-note strong {{ color: var(--text); }}

  .component {{ background: var(--surface); border-bottom: 1px solid var(--border); padding: 14px 16px; }}
  .component:first-child {{ border-top: 1px solid var(--border); }}
  .component-head {{ display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 8px; flex-wrap: wrap; gap: 4px 12px; }}
  .component-name {{ font-weight: 500; font-size: 14px; }}
  .component-class {{ font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 11.5px; color: var(--text-muted); }}
  .component-row {{ font-size: 13px; color: var(--text-muted); line-height: 1.55; margin-bottom: 4px; }}
  .component-row .label {{ color: var(--text); font-weight: 500; }}

  .test-tally {{ font-family: 'IBM Plex Mono', monospace; font-size: 13px; color: var(--text-muted); margin-bottom: 16px; }}
  .test-tally .pass {{ color: var(--clear); }}
  .test-tally .skip {{ color: var(--watch); }}

  ul {{ margin: 0; padding-left: 20px; }}
  li {{ font-size: 13.5px; line-height: 1.65; margin-bottom: 10px; color: var(--text); }}
  li::marker {{ color: var(--text-muted); }}
  li.blocker::marker {{ color: var(--critical); }}
  li.recommendation::marker {{ color: var(--accent); }}

  .insight-grid {{ display: grid; grid-template-columns: 1fr; gap: 24px; }}
  .insight-block {{ background: var(--surface); border: 1px solid var(--border); border-radius: 4px; padding: 16px 18px; }}
  .insight-label {{ font-family: 'Space Grotesk', sans-serif; font-size: 13px; font-weight: 600; margin-bottom: 10px; }}

  footer {{ margin-top: 8px; font-size: 12.5px; color: var(--text-muted); line-height: 1.6; }}

  @media (max-width: 640px) {{
    body {{ padding: 28px 16px; }}
    table {{ font-size: 12px; }}
    td, thead th {{ padding: 8px; }}
  }}
</style>
</head>
<body>
  <div class="page">
    <header>
      <h1>Portfolio Pulse — Project Status</h1>
      <div class="generated">generated {GENERATED_AT} UTC</div>
    </header>
    <p class="tagline">
      This reports on Portfolio Pulse as an engagement, not on the repos
      it tracks, applying the same reporting discipline reflexively. The
      narrative below is authored, like the SOW itself, not generated
      from pulse_core's deterministic logic, that distinction is
      deliberate: the deterministic-generation rule applies to claims
      about the many tracked repos pulled from a live source, not to
      project-governance commentary about a single, non-repeating build.
    </p>

    <section>
      <h2>SOW: scope vs. outcome vs. current state</h2>
      <p class="section-note">Every decision below is tied to a specific artifact, not asserted. Full detail in SOW.md.</p>
      <table>
        <thead>
          <tr><th>Phase</th><th>Scope</th><th>Outcome</th><th>Current state</th><th>Resource note</th><th>Decision</th></tr>
        </thead>
        <tbody>{render_sow_table()}
        </tbody>
      </table>
      <div class="spend-note">
        <strong>Spend analysis:</strong> this is a personal build with no
        assigned monetary budget, no dollar figure is reported here
        because none is real. The actual, recurring, measurable resource
        consumed was GitHub API quota, exhausted at multiple distinct
        points across this build (Phase 3's verification run, and Phase
        6's test run among them), the single most consistent constraint
        encountered, more so than any code defect. <strong>Decision:</strong>
        no monetary spend decision is needed; the resourcing decision is
        to acquire a GITHUB_TOKEN, which converts this recurring
        constraint into a non-issue (60/hour to 5,000/hour) going forward.
      </div>
    </section>

    <section>
      <h2>What each tested unit of code does, and what it's for</h2>
      <p class="section-note">
        For a reader deciding whether to trust this system, not just that
        tests passed, but what problem each piece solves and what its
        tests actually prove about it.
      </p>
      <div class="test-tally">
        {TEST_TOTAL} tests run — <span class="pass">{TEST_PASSED} passed</span>,
        <span class="skip">{TEST_SKIPPED} skipped</span>, {TEST_FAILED} failed
      </div>
      {render_components()}
    </section>

    <section>
      <h2>Insights: observations, blockers, recommendations</h2>
      <p class="section-note">Written to support a decision, not just to describe status.</p>
      <div class="insight-grid">
        <div class="insight-block">
          <div class="insight-label">Observations</div>
          <ul>
{render_insight_list(OBSERVATIONS, "observation")}
          </ul>
        </div>
        <div class="insight-block">
          <div class="insight-label">Blockers</div>
          <ul>
{render_insight_list(BLOCKERS, "blocker")}
          </ul>
        </div>
        <div class="insight-block">
          <div class="insight-label">Recommendations</div>
          <ul>
{render_insight_list(RECOMMENDATIONS, "recommendation")}
          </ul>
        </div>
      </div>
    </section>

    <footer>
      Sourced from SOW.md, TEST_REPORT.md, and MCP_VERIFICATION_LOG.md as
      of generation time. Regenerate after any of those change so this
      stays consistent with them rather than quietly drifting.
    </footer>
  </div>
</body>
</html>"""


def main():
    html = render_page()
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "project_status_dashboard.html")
    with open(out_path, "w") as f:
        f.write(html)
    print(f"Project status dashboard written to {out_path}")


if __name__ == "__main__":
    main()
