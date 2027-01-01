"""
Portfolio Pulse — Pull Verification
======================================
Answers a specific, practical question: how do you confirm the pulled
delivery data is actually correct, without gambling on a live demo
working in the room?

This script cross-checks each repo's recorded last-commit signal against
an INDEPENDENT source, a commit-only `git clone` (latest commit object,
no files) directly against github.com's git protocol, not api.github.com's REST endpoint. That distinction
matters twice over: it's a different rate-limit pool entirely (git clone
isn't subject to the same 60-requests-per-hour unauthenticated cap that
github_status_pull.py can hit, which has happened twice during this
build), and it's a genuinely different code path reading the same
underlying fact, which is what makes it a real check rather than the
same call run twice.

WHAT THIS VERIFIER'S ROLE ACTUALLY WAS, AND WHAT IT IS NOW:
The first time this ran, it caught a real bug: the primary pull was using
the repo's `pushed_at` field, which reflects a push to ANY branch, not the
default branch specifically. That's now fixed, github_status_pull.py
queries the commits endpoint scoped to the actual default branch, the
same signal `git log` reads here. That means this verifier now checks the
SAME fact via two independent methods (REST API vs. git protocol), so a
tight match is the expected normal case, not a coincidence. A divergence
found now would mean something different and rarer than before, API
propagation lag, a caching quirk, or a genuine new bug, not the
wrong-field class of error already fixed.

The intended workflow is NOT "run this live in an interview either."
Run it once, ahead of time, save verification_report.md, and that saved
report is the evidence. Showing a saved, dated verification report is a
stronger claim than a live demo anyway: a live demo only proves it worked
once, in that moment, with a favorable network. A saved report you can
walk through line by line, including where it caught a real discrepancy,
proves you verified it and know what "wrong" would have looked like.

CI STATUS AND COUNTS (added 8 Dec 2026):
The last-commit check above says nothing about the other recorded figures.
This verifier now also re-derives CI status, open issues, tickets opened
and closed in the window, and PRs merged in the window, with one GraphQL
query per repository. That is a different endpoint and a different way of
counting from the REST pulls: exact totals (`totalCount`, search
`issueCount`) instead of one capped page of 100 or 30 items filtered
client-side, and GitHub's own check-and-status rollup instead of the
pull's own mapping of check runs. It tests how the pull counts and maps
GitHub's data. It does not test GitHub's data itself, since both paths read
the same backend. Rules:
  - A recorded count that was NOT capped must equal the independent count.
  - A recorded count the pull took from GitHub's own total (count_sources
    says graphql_total; used since Jan 2027 where a page came back full) is
    compared with a total from the same source. That checks the plumbing, not
    the count, and is labelled "match (same source)". One independent
    relation is left and is checked: the number of items the pull actually
    saw on its page (count_floors) must not exceed the total.
  - A recorded count that WAS capped is a lower bound: it must not exceed
    the independent count. The report shows the independent total, so it
    also shows how much the page limit hid.
  - A CI status that either side calls pending is not compared.
  - Any failure to get the independent figures (no token, HTTP error,
    GraphQL error, unexpected shape) is reported as "not checked" with the
    reason. It is never reported as a match.
  - The pull and this check run minutes apart in the same job, so a repo
    that changed in between can differ by a small amount. A divergence is a
    reason to look, not proof of a pull bug.
GraphQL needs a token, unlike the git clone. It is read from
PULSE_VERIFY_API_TOKEN, else GITHUB_TOKEN. The git clone still uses
GITHUB_TOKEN only.

Usage:
    python3 verify_pull.py
    (reads pull_results.json in the same directory; point PULL_RESULTS_PATH
    at a saved snapshot instead if you want to verify an older pull)
"""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import requests

# Only the two window lengths (so both ask the same question over the same
# period) and the name of a count source are shared with the pull. None of the
# pull's counting logic is reused.
from github_status_pull import (COUNT_SOURCE_TOTAL, PR_VELOCITY_WINDOW_DAYS,
                                TICKET_ACTIVITY_WINDOW_DAYS)

# Point this at any saved pull_results.json snapshot to verify it after
# the fact, not just the most recent live pull.
PULL_RESULTS_PATH = os.path.join(os.path.dirname(__file__), "pull_results.json")

# A day-level match, not exact-timestamp equality, is the right bar here.
# See the note on pushed_at vs. default-branch commit date below.
MATCH_TOLERANCE_DAYS = 1


def days_since(iso_ts):
    dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - dt).days


def _git_auth_env(token):
    """Environment for an authenticated clone of a private repository.

    The token goes into git's config through GIT_CONFIG_COUNT/KEY/VALUE
    environment variables, as an Authorization header scoped to github.com.
    It is never put in the clone URL or on the command line, so it can't
    show up in a process listing, in git's error messages or in the
    verification report. Works for GitHub App installation tokens and
    personal access tokens alike ("x-access-token" is GitHub's username
    for token auth over HTTPS)."""
    env = dict(os.environ)
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        # Append after any GIT_CONFIG_* entries already in the environment
        # (proxies and CI images set their own) rather than overwriting
        # entry 0. Found by running: the first version replaced them.
        try:
            n = int(env.get("GIT_CONFIG_COUNT", "0"))
        except ValueError:
            n = 0
        env.update({
            "GIT_CONFIG_COUNT": str(n + 1),
            f"GIT_CONFIG_KEY_{n}": "http.https://github.com/.extraheader",
            f"GIT_CONFIG_VALUE_{n}": f"AUTHORIZATION: basic {basic}",
        })
    env["GIT_TERMINAL_PROMPT"] = "0"  # fail instead of hanging on a password prompt
    return env


# Commit-only clone: --filter=tree:0 with --no-checkout downloads the single
# latest commit object and nothing else. No file trees, no file contents,
# no working copy. That is all `git log -1` needs, and it means the verifier
# never holds a copy of the tracked code, even briefly. Tested against
# pallets/flask on 30 Nov 2026: one object fetched, zero files, same commit
# date as the API.
CLONE_ARGS = ["clone", "--quiet", "--depth", "1", "--single-branch",
              "--filter=tree:0", "--no-checkout"]


def git_last_commit_date(owner_repo, run=subprocess.run):
    """Clone the default branch's latest commit (no files) and read its date.
    Zero calls to api.github.com: this talks to github.com's git protocol
    directly, a separate code path and a separate rate-limit pool. Uses
    GITHUB_TOKEN when set, so private repositories work."""
    url = f"https://github.com/{owner_repo}.git"
    tmp = tempfile.mkdtemp(prefix="pulse_verify_")
    env = _git_auth_env(os.environ.get("GITHUB_TOKEN"))
    try:
        try:
            run(["git", *CLONE_ARGS, url, tmp],
                check=True, capture_output=True, text=True, timeout=30, env=env)
        except subprocess.CalledProcessError as e:
            # Surface git's own reason (auth rejected, repo not found...)
            # instead of a bare exit code. git never echoes the auth header,
            # so the token can't appear here.
            reason = (e.stderr or "").strip().splitlines()
            raise RuntimeError(
                f"git clone of {owner_repo} failed: {reason[-1] if reason else f'exit {e.returncode}'}"
            ) from None
        result = run(["git", "-C", tmp, "log", "-1", "--format=%cI"],
                     check=True, capture_output=True, text=True, env=env)
        return result.stdout.strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

GRAPHQL_URL = "https://api.github.com/graphql"

FIGURES_QUERY = """
query($owner: String!, $name: String!, $merged: String!, $opened: String!, $closed: String!) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    openIssues: issues(states: OPEN) { totalCount }
    defaultBranchRef {
      target {
        ... on Commit {
          oid
          statusCheckRollup { state }
        }
      }
    }
  }
  merged: search(query: $merged, type: ISSUE, first: 1) { issueCount }
  opened: search(query: $opened, type: ISSUE, first: 1) { issueCount }
  closed: search(query: $closed, type: ISSUE, first: 1) { issueCount }
}
"""

# GitHub's rollup states mapped onto the pull's four CI values. A repo with
# no checks and no statuses has a null rollup.
ROLLUP_TO_PULSE = {
    "SUCCESS": "success",
    "FAILURE": "failure",
    "ERROR": "failure",
    "PENDING": "pending",
    "EXPECTED": "pending",
    None: "no_ci_configured",
}


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _figures_once(owner_repo, token, now=None, post=None):
    """One GraphQL query for one repository name. Raises RuntimeError, with a
    short reason, on anything other than a well-formed answer.

    Windows match the pull's own: it counts a merge as recent when
    days_since(merged_at) <= PR_VELOCITY_WINDOW_DAYS, and days_since floors,
    so a merge counts while it is younger than window+1 days. Tickets use
    created_at / closed_at >= now - window."""
    if not token:
        raise RuntimeError("no API token set (PULSE_VERIFY_API_TOKEN or GITHUB_TOKEN); "
                           "the GraphQL API does not answer anonymously")
    now = now or datetime.now(timezone.utc)
    post = post or requests.post  # looked up at call time so tests can replace it
    owner, name = owner_repo.split("/", 1)
    merged_cut = _iso(now - timedelta(days=PR_VELOCITY_WINDOW_DAYS + 1))
    ticket_cut = _iso(now - timedelta(days=TICKET_ACTIVITY_WINDOW_DAYS))
    variables = {
        "owner": owner, "name": name,
        "merged": f"repo:{owner_repo} is:pr is:merged merged:>={merged_cut}",
        "opened": f"repo:{owner_repo} is:issue created:>={ticket_cut}",
        "closed": f"repo:{owner_repo} is:issue closed:>={ticket_cut}",
    }
    try:
        resp = post(GRAPHQL_URL, json={"query": FIGURES_QUERY, "variables": variables},
                    headers={"Authorization": f"bearer {token}"}, timeout=30)
    except requests.exceptions.RequestException as e:
        raise RuntimeError(f"GraphQL request failed: {type(e).__name__}") from None
    if resp.status_code != 200:
        raise RuntimeError(f"GraphQL HTTP {resp.status_code}")
    try:
        body = resp.json()
    except ValueError:
        raise RuntimeError("GraphQL response was not JSON") from None
    if body.get("errors"):
        msg = str(body["errors"][0].get("message", "unknown"))[:150]
        raise RuntimeError(f"GraphQL error: {msg}")
    try:
        data = body["data"]
        repo = data["repository"]
        if repo is None:
            raise RuntimeError("repository not visible to this token")
        head = (repo.get("defaultBranchRef") or {}).get("target") or {}
        return {
            "canonical_name": repo.get("nameWithOwner"),
            "head": head.get("oid"),
            "rollup": (head.get("statusCheckRollup") or {}).get("state"),
            "open_issues": int(repo["openIssues"]["totalCount"]),
            "prs_merged": int(data["merged"]["issueCount"]),
            "tickets_opened": int(data["opened"]["issueCount"]),
            "tickets_closed": int(data["closed"]["issueCount"]),
        }
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("unexpected GraphQL response shape") from None


def independent_figures(owner_repo, token, now=None, post=None):
    """The independent figures for one tracked repository.

    A repository that has been renamed or moved to another owner keeps
    working under its old name for lookups (GitHub redirects them), but the
    first live report (18 Dec 2026) showed every search count as 0 for
    tiangolo/fastapi, which now lives at fastapi/fastapi, while the lookups
    on the same query matched. So when GitHub reports a current name that
    differs from the configured one, the query is run again under the
    current name and that answer is used, with `current_name` set so the
    report can say so. If the names agree, nothing changes. If the zeros
    persist under the current name, the rename was not the cause."""
    first = _figures_once(owner_repo, token, now=now, post=post)
    current = first.pop("canonical_name", None)
    if isinstance(current, str) and current.count("/") == 1 and current.lower() != owner_repo.lower():
        second = _figures_once(current, token, now=now, post=post)
        second.pop("canonical_name", None)
        second["current_name"] = current
        return second
    first["current_name"] = None
    return first


def compare_ci(recorded, rollup):
    """Returns (independent value as shown, result). Pending on either side
    is not compared: it is a moment in time, not a disagreement."""
    mapped = ROLLUP_TO_PULSE.get(rollup, f"unmapped:{rollup}")
    if recorded == "pending" or mapped == "pending":
        return mapped, "not compared (pending)"
    return mapped, "match" if recorded == mapped else "DIVERGES"


def compare_count(recorded, capped, independent):
    """A recorded count that was not capped must equal the independent one.
    A capped one is a lower bound and must not exceed it."""
    if recorded is None:
        return "not recorded"
    if capped:
        return "consistent (lower bound)" if recorded <= independent else "DIVERGES"
    return "match" if recorded == independent else "DIVERGES"


def compare_total(recorded, floor, independent):
    """A count the pull took from GitHub's own total. Equality only shows the
    plumbing works, so it is labelled. `floor` is what the pull's page proved,
    the one part read a different way."""
    if recorded != independent or (floor is not None and floor > independent):
        return "DIVERGES"
    return "match (same source)"


def figures_section(results, token, now=None, post=None):
    """Builds the report lines for the CI and count checks. Returns
    (lines, summary, counts) where counts is {"ok", "diverged", "not_checked"}."""
    lines = [
        "",
        "## CI status and counts",
        "",
        "Independent figures from one GraphQL query per repo (exact totals and "
        "search counts, not the paged lists the pull reads). Uncapped recorded "
        "counts must match exactly; capped ones are lower bounds and must not "
        "exceed the independent total. \"Same source\" marks a count the pull "
        "itself took from GitHub's total because its page was full: that row "
        "checks the plumbing, and that the items seen on the page do not exceed "
        "the total, not the count independently. The pull and this check run minutes "
        "apart, so a repo that changed in between can differ slightly.",
        "",
        "| Repo | Figure | Recorded | Independent | Result |",
        "|---|---|---|---|---|",
    ]
    counts = {"ok": 0, "diverged": 0, "not_checked": 0}
    reasons = []
    for r in results:
        repo = r["repo"]
        try:
            ind = independent_figures(repo, token, now=now, post=post)
        except Exception as e:
            lines.append(f"| {repo} | all | — | not checked: {e} | not checked |")
            counts["not_checked"] += 5
            reasons.append(str(e))
            continue

        def mark(n, cap):
            return "—" if n is None else (f"≥{n}" if cap else str(n))

        ci_ind, ci_res = compare_ci(r.get("ci_status"), ind["rollup"])
        rows = [("CI status", str(r.get("ci_status")), ci_ind, ci_res)]
        sources, floors = r.get("count_sources") or {}, r.get("count_floors") or {}
        for label, key, rec_key, cap_key, group, i in (
            ("Open issues", "open_issues", "open_issues", "open_issues_capped", "open_issues", 0),
            ("PRs merged, 30d", "prs_merged", "prs_merged_last_30d", "prs_merged_capped", "prs_merged", 0),
            ("Tickets opened, 30d", "tickets_opened", "tickets_opened_recent", "tickets_capped", "tickets", 0),
            ("Tickets closed, 30d", "tickets_closed", "tickets_closed_recent", "tickets_capped", "tickets", 1),
        ):
            rec, cap = r.get(rec_key), bool(r.get(cap_key))
            if sources.get(group) == COUNT_SOURCE_TOTAL:
                floor = floors[group][i] if group in floors else None
                res = compare_total(rec, floor, ind[key])
            else:
                res = compare_count(rec, cap, ind[key])
            rows.append((label, mark(rec, cap), str(ind[key]), res))
        for label, rec, indep, res in rows:
            lines.append(f"| {repo} | {label} | {rec} | {indep} | {res} |")
            if res == "DIVERGES":
                counts["diverged"] += 1
            elif res.startswith("not "):
                counts["not_checked"] += 1
            else:
                counts["ok"] += 1
        if ind.get("current_name"):
            lines.append(f"| {repo} | repository name | {repo} | {ind['current_name']} | "
                         "renamed or moved: counts searched under the current name |")
        if ind.get("head"):
            lines.append(f"| {repo} | head commit checked | — | {ind['head'][:7]} | — |")

    if counts["diverged"]:
        summary = (f"**{counts['diverged']} of the CI and count checks diverged.** Look at the "
                   "rows marked DIVERGES before treating it as a pull error: a change between the "
                   "pull and this check can explain a small difference.")
    elif counts["not_checked"] and not counts["ok"]:
        summary = ("**CI status and counts were not checked** (" + "; ".join(sorted(set(reasons))) + "). "
                   "This is not a match, only the absence of a check.")
    elif counts["not_checked"]:
        summary = (f"**No CI or count check diverged, but {counts['not_checked']} could not be made.** "
                   "See the rows marked not checked or not compared.")
    else:
        summary = "**All CI status and count checks match, or are consistent lower bounds.**"
    same = sum(line.endswith("| match (same source) |") for line in lines)
    if same:
        summary += f" {same} of the counts come from the same GitHub total as the check, so they are not independently verified."
    return lines, summary, counts


def main():
    if not os.path.exists(PULL_RESULTS_PATH):
        print(f"No pull results found at {PULL_RESULTS_PATH}.", file=sys.stderr)
        print("Run github_status_pull.py first, or point PULL_RESULTS_PATH at a saved snapshot.", file=sys.stderr)
        sys.exit(1)

    with open(PULL_RESULTS_PATH) as f:
        results = json.load(f)

    lines = [
        "# Pull Verification Report",
        "",
        f"Run {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC. "
        "Last-commit dates: independent check via a commit-only `git clone` "
        "(latest commit, no files), zero GitHub API calls, so it works even "
        "when api.github.com's rate limit is exhausted. CI status and counts: "
        "a separate GraphQL check, below, which does need the API and a token. "
        "Both read GitHub's own data; they test how the pull reads and counts it.",
        "",
        "Post-fix status: the primary pull now reads the same default-branch "
        "commit signal this verifier checks, via a different code path (REST "
        "API vs. git protocol). A tight match is the expected normal case. A "
        "divergence here now points to something new, API propagation lag, "
        "a caching quirk, or a genuine bug, worth investigating on its own "
        "terms rather than assumed benign.",
        "",
        "| Repo | Recorded last_commit_date | Recorded days | git log last commit | git log days | Result |",
        "|---|---|---|---|---|---|",
    ]

    all_match = True
    for r in results:
        repo = r["repo"]
        recorded_push = r.get("last_commit_date")
        recorded_days = r.get("days_since_last_commit")
        print(f"Checking {repo} via commit-only git clone (no API call, no files)...")
        try:
            git_date = git_last_commit_date(repo)
            git_days = days_since(git_date)
        except Exception as e:
            lines.append(f"| {repo} | {recorded_push} | {recorded_days} | ERROR: {e} | — | error |")
            all_match = False
            continue

        match = isinstance(recorded_days, int) and abs(git_days - recorded_days) <= MATCH_TOLERANCE_DAYS
        all_match = all_match and match
        lines.append(
            f"| {repo} | {recorded_push} | {recorded_days} | {git_date} | {git_days} | "
            f"{'match' if match else 'DIVERGES'} |"
        )

    lines.append("")
    lines.append(
        "**All repos match an independent git-based check.**" if all_match
        else "**At least one repo diverged from the independent check.** "
        "See the divergence note above before treating this as a pull error, "
        "then investigate the specific repo if the gap isn't explained by it."
    )

    token = os.environ.get("PULSE_VERIFY_API_TOKEN") or os.environ.get("GITHUB_TOKEN")
    fig_lines, fig_summary, _ = figures_section(results, token)
    lines.extend(fig_lines)
    lines.append("")
    lines.append(fig_summary)

    report = "\n".join(lines)
    out_path = os.path.join(os.path.dirname(__file__), "verification_report.md")
    with open(out_path, "w") as f:
        f.write(report)

    print("\n" + report)
    print(f"\n\nWritten to {out_path}")


if __name__ == "__main__":
    main()
