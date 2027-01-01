"""
Portfolio Pulse — GitHub Status Pull
=====================================
Pulls delivery signal directly from GitHub's API for a set of tracked
repositories: no status forms, no developer self-reporting, no manual
updates. This is the "data-led, tells me" layer.

Five distinct signals per repo, all pulled directly:
  1. Whether the project is active or stale (commit activity on the
     DEFAULT BRANCH specifically, not just "something got pushed
     somewhere" — see the fix note below)
  2. Code delivery velocity (PRs merged)
  3. Whether the code functioned as expected or caught errors (CI/check
     status on the latest commit)
  4. Tickets/CRs raised and resolved (issues opened and closed in the
     tracking window)
  5. (Joined in pulse_core.py, not here) budget position

Usage:
    python3 github_status_pull.py

Auth:
    Unauthenticated calls are rate-limited to 60/hour by GitHub. This pull
    now makes 4-7 calls per repo (repo info, default-branch commit, CI
    check-runs, legacy status fallback, issue activity, and exact totals
    when a page is full and a token is set), so the
    unauthenticated ceiling covers roughly 10 repos per hour, not more.
    For real scale, 40-50 concurrent projects, set GITHUB_TOKEN to raise
    the limit to 5,000/hour:

        export GITHUB_TOKEN=ghp_xxxxxxxxxxxx

FIX IMPLEMENTED (previously a real bug, caught by verify_pull.py):
    The original version used the repo object's `pushed_at` field for
    staleness. That field reflects a push to ANY branch, so a bot branch,
    a docs branch, or a stray PR branch getting touched could make a
    genuinely stalled project look active. This version queries the
    commits endpoint scoped to the repo's actual default branch instead,
    the same signal `git log` on that branch would show, which is what
    a staleness check should actually be asking.
"""

import os
import sys
import json
import time
import requests
from datetime import datetime, timezone

import pulse_log

STALENESS_THRESHOLD_DAYS = 21  # no commit on default branch past this = stale
PR_VELOCITY_WINDOW_DAYS = 30   # window for counting merged PRs as recent delivery
TICKET_ACTIVITY_WINDOW_DAYS = 30  # window for counting issues opened/closed
# Page sizes the pull reads. None of these reads paginates, so a count read
# from a full page is a lower bound. When that happens the pull asks GitHub for
# the exact total instead (get_exact_counts); only if that fails does the lower
# bound stand, marked by the *_capped result fields.
LIST_PAGE_SIZE = 100        # open issues+PRs read, and ticket-activity read
CLOSED_PR_PAGE_SIZE = 30    # most recently updated closed PRs read

# Retry scope, deliberately narrow: only conditions where retrying can
# plausibly help. A rate-limit response is NOT in this list on purpose,
# retrying immediately against an exhausted limit wastes a call and
# cannot succeed until the window resets on GitHub's side, no amount of
# local backoff fixes that. Retrying it would be the wrong lesson to
# encode: not every failure is worth retrying, only the transient ones.
MAX_RETRIES = 3
RETRY_BACKOFF_BASE_SECONDS = 1  # 1s, 2s, 4s

# Which repositories to track lives in pulse_config.json, not in code, so a
# deployment (for example a private copy inside another organisation) points
# Pulse at its own repos by editing one data file. PULSE_CONFIG_PATH overrides
# the location. A missing or malformed config is an error, never a silent
# fall-back to some default list: a deployment that quietly tracked the wrong
# repos would report confidently about the wrong things.
CONFIG_PATH = os.environ.get(
    "PULSE_CONFIG_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "pulse_config.json"),
)


def load_tracked_repos(path=None):
    """Reads `tracked_repos` from the config file and validates it: a
    non-empty list of unique "owner/repo" strings."""
    path = path or CONFIG_PATH
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"Pulse config not found at {path}. Create it with "
            '{"tracked_repos": ["owner/repo", ...]} or set PULSE_CONFIG_PATH.'
        )
    with open(path) as f:
        config = json.load(f)
    repos = config.get("tracked_repos") if isinstance(config, dict) else None
    if not isinstance(repos, list) or not repos:
        raise ValueError(f"{path}: 'tracked_repos' must be a non-empty list.")
    for r in repos:
        if not isinstance(r, str) or r.count("/") != 1 or not all(r.split("/")):
            raise ValueError(f"{path}: {r!r} is not in 'owner/repo' form.")
    if len(set(repos)) != len(repos):
        raise ValueError(f"{path}: 'tracked_repos' lists a repository more than once.")
    return list(repos)


# The page's scope note says what the data is. The demo's wording ("five
# public open-source repositories ... not data from any company's own
# projects") is wrong for any other deployment, so a deployment can set its
# own in the same file: {"scope_note": "..."}. Absent means the demo wording.
SCOPE_NOTE_MAX_CHARS = 400


def load_scope_note(path=None):
    """Returns the optional `scope_note` from the config file, stripped, or
    None when the key is absent. A present but empty, non-string or overlong
    value is an error, not a silent fall-back to the demo wording."""
    path = path or CONFIG_PATH
    if not os.path.exists(path):
        raise FileNotFoundError(f"Pulse config not found at {path}.")
    with open(path) as f:
        config = json.load(f)
    note = config.get("scope_note") if isinstance(config, dict) else None
    if note is None:
        return None
    if not isinstance(note, str) or not note.strip():
        raise ValueError(f"{path}: 'scope_note' must be a non-empty string.")
    if len(note.strip()) > SCOPE_NOTE_MAX_CHARS:
        raise ValueError(f"{path}: 'scope_note' is over {SCOPE_NOTE_MAX_CHARS} characters.")
    return note.strip()


TRACKED_REPOS = load_tracked_repos()

API_BASE = "https://api.github.com"

# Set by main() at the start of a real run; left None when functions here
# are called directly (e.g. from unit tests), in which case log_event
# still writes a valid entry, just with run_id: null — never a reason to
# skip logging, only a reason the entry won't group with a specific run.
_CURRENT_RUN_ID = None


def _headers():
    token = os.environ.get("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _get(url, params=None):
    """Retries only on genuinely transient conditions: connection errors,
    timeouts, and 5xx server responses. A 403 rate-limit response and a
    404 are NOT retried, they are not transient, and retrying them would
    either waste a call against a limit that won't reset in time, or
    retry a request that will never succeed."""
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.get(url, headers=_headers(), params=params, timeout=15)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            last_error = e
            if attempt < MAX_RETRIES - 1:
                wait = RETRY_BACKOFF_BASE_SECONDS * (2 ** attempt)
                print(f"  ! Connection issue on {url} ({e.__class__.__name__}), "
                      f"retrying in {wait}s ({attempt + 1}/{MAX_RETRIES})...", file=sys.stderr)
                time.sleep(wait)
                continue
            print(f"  ! Connection failed on {url} after {MAX_RETRIES} attempts: {e}", file=sys.stderr)
            return None

        if resp.status_code == 403 and "rate limit" in resp.text.lower():
            print(f"  ! Rate limited on {url}. Set GITHUB_TOKEN to raise the limit. Not retrying, this won't resolve itself within a retry window.", file=sys.stderr)
            pulse_log.log_event(_CURRENT_RUN_ID, "rate_limited", url=url)
            return None
        if resp.status_code == 404:
            return None
        if 500 <= resp.status_code < 600:
            last_error = f"{resp.status_code}: {resp.text[:150]}"
            if attempt < MAX_RETRIES - 1:
                wait = RETRY_BACKOFF_BASE_SECONDS * (2 ** attempt)
                print(f"  ! Server error {resp.status_code} on {url}, "
                      f"retrying in {wait}s ({attempt + 1}/{MAX_RETRIES})...", file=sys.stderr)
                time.sleep(wait)
                continue
            print(f"  ! Server error persisted on {url} after {MAX_RETRIES} attempts: {last_error}", file=sys.stderr)
            return None
        if resp.status_code != 200:
            print(f"  ! {resp.status_code} on {url}: {resp.text[:150]}", file=sys.stderr)
            return None
        return resp.json()

    return None


def days_since(iso_timestamp):
    if not iso_timestamp:
        return None
    then = datetime.strptime(iso_timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    return (now - then).days


def get_default_branch_last_commit(owner_repo, default_branch):
    """The fix: ask specifically about the default branch, not repo.pushed_at.
    Now also validated: an unexpected response shape (a schema change, a
    partial response) is caught here and reported clearly, rather than
    raising an uncaught KeyError deep in the pull, which previously would
    have taken down the entire batch, not just this one repo."""
    commits = _get(
        f"{API_BASE}/repos/{owner_repo}/commits",
        params={"sha": default_branch, "per_page": 1},
    )
    if not commits or not isinstance(commits, list) or len(commits) == 0:
        return None, None

    commit_entry = commits[0]
    if not isinstance(commit_entry, dict):
        print(f"  ! Unexpected commit response shape for {owner_repo}: not a dict", file=sys.stderr)
        return None, None

    sha = commit_entry.get("sha")
    commit_date = commit_entry.get("commit", {}).get("committer", {}).get("date")

    if not sha or not commit_date:
        print(f"  ! Commit response for {owner_repo} missing expected fields "
              f"(sha or commit.committer.date), treating as no data rather than guessing", file=sys.stderr)
        return None, None

    return sha, commit_date
    commit_date = commits[0]["commit"]["committer"]["date"]
    return sha, commit_date


def get_ci_status(owner_repo, sha):
    """The REST reading of CI status, now the FALLBACK (see get_ci_reading).
    Checks the modern Checks API first (what GitHub Actions populates),
    falls back to the legacy combined-status API (third-party CI like
    older Travis/CircleCI setups). Returns one of:
    'success' | 'failure' | 'pending' | 'no_ci_configured'

    Two limits, both found by the first live verifier report (18 Dec 2026)
    and both the reason this is no longer the primary reading:
    it sees only the first CHECK_RUNS_PAGE_SIZE check runs (psf/requests had
    54 on its head commit; the one failing job was the 54th and was never
    read), and it counts every check run as CI, including review bots and
    scheduled housekeeping jobs (octocat/Hello-World's only check runs were
    seven Copilot review runs, which produced 'success' for a 2012 commit
    with no CI at all)."""
    if not sha:
        return "no_ci_configured"

    check_runs = _get(f"{API_BASE}/repos/{owner_repo}/commits/{sha}/check-runs",
                      params={"per_page": CHECK_RUNS_PAGE_SIZE})
    runs = (check_runs or {}).get("check_runs", [])
    if runs:
        conclusions = [r.get("conclusion") for r in runs]
        statuses = [r.get("status") for r in runs]
        if "failure" in conclusions or "timed_out" in conclusions:
            return "failure"
        if any(s in ("queued", "in_progress") for s in statuses):
            return "pending"
        return "success"

    # Fall back to the legacy combined status API
    legacy = _get(f"{API_BASE}/repos/{owner_repo}/commits/{sha}/status")
    if legacy and legacy.get("total_count", 0) > 0:
        state = legacy.get("state")  # success | failure | pending, GitHub-computed
        return state if state in ("success", "failure", "pending") else "no_ci_configured"

    return "no_ci_configured"


GRAPHQL_URL = f"{API_BASE}/graphql"

# How the pull's CI status was obtained, recorded on every row so a reader
# (and the page) can tell GitHub's own aggregate from the weaker fallback.
CI_SOURCE_ROLLUP = "graphql_rollup"
CI_SOURCE_REST = "rest_check_runs"
CHECK_RUNS_PAGE_SIZE = 100

# GitHub's combined state for ONE commit (every check run and status on it).
# Asked for by the commit the pull already read, so the status and the commit
# date describe the same commit.
CI_ROLLUP_QUERY = """
query($owner: String!, $name: String!, $oid: GitObjectID!) {
  repository(owner: $owner, name: $name) {
    object(oid: $oid) {
      ... on Commit {
        statusCheckRollup { state }
      }
    }
  }
}
"""

_ROLLUP_TO_CI = {
    "SUCCESS": "success",
    "FAILURE": "failure",
    "ERROR": "failure",
    "PENDING": "pending",
    "EXPECTED": "pending",
}


def _graphql(query, variables):
    """One GraphQL call. Returns the response's `data` dict, or None on ANY
    problem (no token, network error, non-200, GraphQL errors, bad shape).
    None is not an answer; the caller falls back and says so. GraphQL does
    not answer anonymously, so with no token no request is made at all."""
    headers = _headers()
    if "Authorization" not in headers:
        return None
    try:
        resp = requests.post(GRAPHQL_URL, json={"query": query, "variables": variables},
                             headers=headers, timeout=15)
    except requests.exceptions.RequestException as e:
        print(f"  ! GraphQL request failed ({e.__class__.__name__}), using the REST fallback.", file=sys.stderr)
        return None
    if resp.status_code != 200:
        print(f"  ! GraphQL HTTP {resp.status_code}, using the REST fallback.", file=sys.stderr)
        return None
    try:
        body = resp.json()
    except ValueError:
        return None
    if not isinstance(body, dict) or body.get("errors") or not isinstance(body.get("data"), dict):
        print("  ! GraphQL returned errors or an unexpected shape, using the REST fallback.", file=sys.stderr)
        return None
    return body["data"]


def get_ci_rollup(owner_repo, sha):
    """GitHub's own combined CI state for this commit, mapped onto the pull's
    four values, or None when it could not be read (so the caller can fall
    back). A commit with no check runs and no statuses has a null rollup,
    which is a real answer: 'no_ci_configured'."""
    if not sha or "/" not in owner_repo:
        return None
    owner, name = owner_repo.split("/", 1)
    data = _graphql(CI_ROLLUP_QUERY, {"owner": owner, "name": name, "oid": sha})
    if data is None:
        return None
    repo = data.get("repository")
    obj = repo.get("object") if isinstance(repo, dict) else None
    if not isinstance(obj, dict) or "statusCheckRollup" not in obj:
        return None  # commit not visible, or not a commit
    rollup = obj["statusCheckRollup"]
    if rollup is None:
        return "no_ci_configured"
    if not isinstance(rollup, dict):
        return None
    return _ROLLUP_TO_CI.get(rollup.get("state"))  # unknown state -> None -> fallback


def get_ci_reading(owner_repo, sha):
    """(ci_status, ci_source). GitHub's rollup when it can be read; otherwise
    the REST reading, labelled as such so the page does not claim more than
    it knows."""
    status = get_ci_rollup(owner_repo, sha)
    if status is not None:
        return status, CI_SOURCE_ROLLUP
    return get_ci_status(owner_repo, sha), CI_SOURCE_REST


# Where a count came from, recorded per figure on every row.
COUNT_SOURCE_LIST = "paged_list"
COUNT_SOURCE_TOTAL = "graphql_total"

# GitHub's own totals, for figures the paged lists could not count in full.
# The same form of query verify_pull.py has run on hosted pulls since 18 Dec
# 2026. That is also the cost: where a figure comes from here, the verifier's
# check of it is no longer independent, and its report says so.
EXACT_COUNTS_QUERY = """
query($owner: String!, $name: String!, $merged: String!, $opened: String!, $closed: String!) {
  repository(owner: $owner, name: $name) {
    openIssues: issues(states: OPEN) { totalCount }
  }
  merged: search(query: $merged, type: ISSUE, first: 1) { issueCount }
  opened: search(query: $opened, type: ISSUE, first: 1) { issueCount }
  closed: search(query: $closed, type: ISSUE, first: 1) { issueCount }
}
"""


def get_exact_counts(full_name, now=None):
    """GitHub's exact totals for one repository, or None if any of them could
    not be read. `full_name` must be the repository's CURRENT name: searches
    under an old name return 0 after a rename (INCIDENT_LOG.md Q).

    Windows match the paged reading: a merge counts while days_since() floors
    to PR_VELOCITY_WINDOW_DAYS or less, so the cut is one day further back;
    tickets use created/closed at or after now minus the window."""
    from datetime import timedelta
    if not isinstance(full_name, str) or full_name.count("/") != 1:
        return None
    now = now or datetime.now(timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    merged_cut = (now - timedelta(days=PR_VELOCITY_WINDOW_DAYS + 1)).strftime(fmt)
    ticket_cut = (now - timedelta(days=TICKET_ACTIVITY_WINDOW_DAYS)).strftime(fmt)
    owner, name = full_name.split("/")
    data = _graphql(EXACT_COUNTS_QUERY, {
        "owner": owner, "name": name,
        "merged": f"repo:{full_name} is:pr is:merged merged:>={merged_cut}",
        "opened": f"repo:{full_name} is:issue created:>={ticket_cut}",
        "closed": f"repo:{full_name} is:issue closed:>={ticket_cut}",
    })
    try:
        counts = {
            "open_issues": data["repository"]["openIssues"]["totalCount"],
            "prs_merged": data["merged"]["issueCount"],
            "tickets_opened": data["opened"]["issueCount"],
            "tickets_closed": data["closed"]["issueCount"],
        }
    except (KeyError, TypeError):
        return None
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in counts.values()):
        return None
    return counts


def resolve_count(listed, capped, totals):
    """Decides what to record for one figure (or a pair read from one page).
    `listed` and `totals` are tuples of equal length; `totals` is None when
    GitHub's totals could not be read. Returns (values, capped, source, disagrees).

    A page that was not full is already exact and is kept: it is a separate
    way of counting, which is what lets the verifier check it independently.
    A full page is a proven minimum, so a total BELOW it is wrong (a token
    that cannot search the repository gets 0, not an error). Such a total is
    not used; the labelled lower bound stands."""
    if not capped:
        return listed, False, COUNT_SOURCE_LIST, False
    if totals is None:
        return listed, True, COUNT_SOURCE_LIST, False
    if any(t < n for t, n in zip(totals, listed)):
        return listed, True, COUNT_SOURCE_LIST, True
    return totals, False, COUNT_SOURCE_TOTAL, False


def get_ticket_activity(owner_repo, window_days):
    """Issues opened and closed in the tracking window. Real, honest limits:
    - PRs are filtered out (GitHub's issues endpoint returns both).
    - `since` filters by updated_at, not created_at, so results are
      fetched as a superset and filtered precisely client-side against
      actual created_at / closed_at.
    - Single page (LIST_PAGE_SIZE items), no pagination. If that page comes
      back full, the counts are lower bounds and `capped` is True. The
      page holds issues and PRs together before PRs are filtered out, so
      a PR-heavy repository fills it with fewer than 100 issues.
    Returns (opened, closed, capped)."""
    from datetime import timedelta
    window_start = datetime.now(timezone.utc) - timedelta(days=window_days)
    window_start_iso = window_start.strftime("%Y-%m-%dT%H:%M:%SZ")

    items = _get(
        f"{API_BASE}/repos/{owner_repo}/issues",
        params={"state": "all", "since": window_start_iso, "per_page": LIST_PAGE_SIZE},
    )
    raw = items or []
    capped = len(raw) >= LIST_PAGE_SIZE
    items = [i for i in raw if "pull_request" not in i]

    opened = sum(1 for i in items if i.get("created_at", "") >= window_start_iso)
    closed = sum(1 for i in items if i.get("closed_at") and i["closed_at"] >= window_start_iso)
    return opened, closed, capped


def pull_repo_status(owner_repo):
    """Pull real delivery, code-health, and ticket signal for one repo.
    No manual input anywhere."""
    print(f"Pulling {owner_repo} ...")
    repo = _get(f"{API_BASE}/repos/{owner_repo}")
    if repo is None:
        pulse_log.log_event(_CURRENT_RUN_ID, "repo_pull_failed", repo=owner_repo,
                             reason="repo_lookup_failed")
        return None

    default_branch = repo.get("default_branch", "main")

    # THE FIX: default-branch commit date, not repo.pushed_at
    last_commit_sha, last_commit_date = get_default_branch_last_commit(owner_repo, default_branch)

    # SECOND FIX, caught the same way as the first, by actually running
    # this repeatedly under real, flaky network conditions rather than
    # trusting it because the logic looked right: if the commit lookup
    # itself failed partway through this pull (a rate limit hit here
    # specifically, not on the initial repo lookup, or a genuinely
    # commit-less repo), `last_commit_date` is None, and the old
    # `staleness_days is not None and staleness_days > THRESHOLD` check
    # silently evaluated to False in that case, reporting the project as
    # NOT stale, i.e. implying healthy, when the truth is "unknown."
    # A rate-limit hiccup could make a genuinely dead project look
    # active. Treating this as a failed pull for the repo, the same
    # honest "no data" path a 404 on the initial repo lookup already
    # takes, is the correct fix: silence should never resolve to looking
    # healthy.
    if last_commit_date is None:
        print(f"  ! Could not determine last commit for {owner_repo} (commit lookup "
              f"failed or returned no commits), treating as no data for this repo "
              f"rather than reporting a false 'active' status.", file=sys.stderr)
        pulse_log.log_event(_CURRENT_RUN_ID, "repo_pull_failed", repo=owner_repo,
                             reason="commit_lookup_failed_or_empty")
        return None

    staleness_days = days_since(last_commit_date)
    is_stale = staleness_days is not None and staleness_days > STALENESS_THRESHOLD_DAYS

    ci_status, ci_source = get_ci_reading(owner_repo, last_commit_sha)

    # GitHub quirk, same as before: /issues returns PRs too; filter on the
    # pull_request key's presence for a clean open-issue count.
    open_issues_and_prs = _get(
        f"{API_BASE}/repos/{owner_repo}/issues", params={"state": "open", "per_page": LIST_PAGE_SIZE}
    )
    open_raw = open_issues_and_prs or []
    open_issues = [i for i in open_raw if "pull_request" not in i]
    # A full page means there may be more open items than were read.
    open_issues_capped = len(open_raw) >= LIST_PAGE_SIZE

    # /pulls?state=closed returns PRs closed without merging too; only a
    # non-null merged_at means real delivery happened.
    closed_prs = _get(
        f"{API_BASE}/repos/{owner_repo}/pulls",
        params={"state": "closed", "sort": "updated", "direction": "desc", "per_page": CLOSED_PR_PAGE_SIZE},
    )
    merged_recent = 0
    prs_merged_capped = False
    if closed_prs:
        # Sorted by updated time, so the page is cut off from the old end.
        # It only hides in-window merges if even its oldest item was
        # still updated inside the window.
        oldest_age = days_since(closed_prs[-1].get("updated_at"))
        prs_merged_capped = (len(closed_prs) >= CLOSED_PR_PAGE_SIZE
                             and oldest_age is not None
                             and oldest_age <= PR_VELOCITY_WINDOW_DAYS)
        for pr in closed_prs:
            if pr.get("merged_at"):
                d = days_since(pr["merged_at"])
                if d is not None and d <= PR_VELOCITY_WINDOW_DAYS:
                    merged_recent += 1

    tickets_opened, tickets_closed, tickets_capped = get_ticket_activity(owner_repo, TICKET_ACTIVITY_WINDOW_DAYS)

    # Any page that came back full gets GitHub's exact total instead. One
    # extra request, made only when needed. `full_name` is the current name
    # even when the configured one is old.
    listed = {"open_issues": (len(open_issues),), "tickets": (tickets_opened, tickets_closed),
              "prs_merged": (merged_recent,)}
    capped = {"open_issues": open_issues_capped, "tickets": tickets_capped, "prs_merged": prs_merged_capped}
    exact = get_exact_counts(repo.get("full_name") or owner_repo) if any(capped.values()) else None
    totals = {
        "open_issues": (exact["open_issues"],),
        "tickets": (exact["tickets_opened"], exact["tickets_closed"]),
        "prs_merged": (exact["prs_merged"],),
    } if exact else {}
    final, count_sources, count_floors = {}, {}, {}
    for key, seen in listed.items():
        final[key], still_capped, count_sources[key], disagrees = resolve_count(seen, capped[key], totals.get(key))
        if count_sources[key] == COUNT_SOURCE_TOTAL:
            count_floors[key] = list(seen)  # what the page proved; the verifier checks it
        if disagrees:
            print(f"  ! GitHub's {key} total for {owner_repo} is below what its own list shows; "
                  f"keeping the lower bound.", file=sys.stderr)
            pulse_log.log_event(_CURRENT_RUN_ID, "count_total_below_list", repo=owner_repo,
                                figure=key, listed=list(seen), total=list(totals[key]))
        capped[key] = still_capped

    pulse_log.log_event(
        _CURRENT_RUN_ID, "repo_pull_succeeded", repo=owner_repo,
        stale=is_stale, ci_status=ci_status, ci_source=ci_source,
        days_since_commit=staleness_days,
        open_issues=final["open_issues"][0],
        count_sources=count_sources,
    )

    return {
        "repo": owner_repo,
        "default_branch": default_branch,
        "last_commit_date": last_commit_date,
        "days_since_last_commit": staleness_days,
        "stale": is_stale,
        "ci_status": ci_status,
        "ci_source": ci_source,
        "open_issues": final["open_issues"][0],
        "tickets_opened_recent": final["tickets"][0],
        "tickets_closed_recent": final["tickets"][1],
        "prs_merged_last_30d": final["prs_merged"][0],
        "open_issues_capped": capped["open_issues"],
        "tickets_capped": capped["tickets"],
        "prs_merged_capped": capped["prs_merged"],
        "count_sources": count_sources,
        "count_floors": count_floors,
        "open_issues_total_field_includes_prs": repo.get("open_issues_count"),
    }


def main():
    global _CURRENT_RUN_ID
    _CURRENT_RUN_ID = pulse_log.new_run_id()
    pulse_log.log_event(_CURRENT_RUN_ID, "run_started", tracked_repo_count=len(TRACKED_REPOS))

    results = []
    for r in TRACKED_REPOS:
        try:
            status = pull_repo_status(r)
        except Exception as e:
            # One malformed repo response must not take down the whole
            # batch. Report it plainly and continue, rather than let an
            # unhandled exception here silently drop every repo after
            # the one that failed, a worse outcome than one missing row.
            print(f"  ! Unexpected error pulling {r}: {e.__class__.__name__}: {e}", file=sys.stderr)
            pulse_log.log_event(_CURRENT_RUN_ID, "repo_pull_failed", repo=r,
                                 reason=f"unexpected_error: {e.__class__.__name__}: {e}")
            status = None
        if status:
            results.append(status)

    out_path = os.path.join(os.path.dirname(__file__), "pull_results.json")
    with open(out_path, "w") as f:
        json.dump(results, f, indent=2)

    pulse_log.log_event(_CURRENT_RUN_ID, "run_finished",
                         succeeded=len(results), attempted=len(TRACKED_REPOS))

    print(f"\nPulled {len(results)}/{len(TRACKED_REPOS)} repos successfully.")
    print(f"Raw results written to {out_path}")
    print(f"Structured run log: {pulse_log.LOG_PATH} (run_id={_CURRENT_RUN_ID})")
    return results


if __name__ == "__main__":
    main()
