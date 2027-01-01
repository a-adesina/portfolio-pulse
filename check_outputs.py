"""
Portfolio Pulse — Output consistency check
===========================================
A pull can succeed and still publish a wrong report. INCIDENT_LOG.md U is the
example: a private deployment's status report said "Of 6 tracked projects"
and "Aggregate spend is under plan by $29,800" while the deployment tracked
one repository, every step of the run had succeeded, and nothing alerted.
Every other check in this project watches the pull. This one reads what was
published and compares it with what was pulled.

It reads three files from the run and nothing else:
  - pull_results.json   what was pulled: the set of tracked repositories
  - status_report.md    what the report says about them
  - dashboard.html      what the dashboard shows about them

and reports a problem when:
  1. the report's "At a glance" table or its project positions name a
     repository that is not in pull_results.json, or leave one out;
  2. the report says "Of N tracked projects" and N is not the number pulled;
  3. the dashboard's project table or project positions name a repository
     that is not in pull_results.json, or leave one out;
  4. either output carries a dollar figure, an "Aggregate spend" sentence or
     a Budget column. No real budget feed is connected to this project, so
     any such figure is representative demo data presented as a fact. When a
     real budget feed is connected, rule 4 is the one to change.

It does not re-derive the report. It parses the published text, so a fault in
the code that generated the report cannot also hide itself here.

Exit status is 1 when there is any problem. In the workflow this turns the
run red, which GitHub reports to the repository owner by email, and the
state-persisting and artifact-upload steps still run because they are
`if: always()`.

Usage:
    python3 check_outputs.py
"""

import html
import json
import os
import re
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

_MONEY = re.compile(r"\$\s?\d")
_OF_N = re.compile(r"\bOf (\d+) tracked projects?\b")
_GLANCE_ROW = re.compile(r"^\|\s*([^|\s]+/[^|\s]+)\s*\|", re.MULTILINE)
_POSITION = re.compile(r"^\*\*([^*\s]+/[^*\s]+)\*\*\s+—", re.MULTILINE)
_HTML_REPO_CELL = re.compile(r'<td class="repo">\s*([^<]+?)\s*</td>')
_HTML_POSITION = re.compile(r'<div class="position-repo">\s*([^<]+?)\s*</div>')


def _read(base, name):
    path = os.path.join(base, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


def _tracked(base):
    text = _read(base, "pull_results.json")
    if text is None:
        return None
    data = json.loads(text)
    if isinstance(data, dict):
        return sorted(data)
    return sorted(r["repo"] for r in data)


def _glance_section(md):
    start = md.find("## At a glance")
    if start == -1:
        return ""
    end = md.find("\n## ", start + 1)
    return md[start:end if end != -1 else len(md)]


def _compare(label, found, tracked):
    """Problems for one list of repository names against the tracked set."""
    problems = []
    extra = sorted(set(found) - set(tracked))
    missing = sorted(set(tracked) - set(found))
    if extra:
        problems.append(f"{label} names {len(extra)} not in pull_results.json: {', '.join(extra)}")
    if missing:
        problems.append(f"{label} leaves out {len(missing)} that were pulled: {', '.join(missing)}")
    return problems


def check_outputs(base=BASE_DIR):
    """Return a list of problem strings; empty means the outputs agree."""
    tracked = _tracked(base)
    if tracked is None:
        return ["pull_results.json is missing, so the outputs cannot be checked against it"]
    problems = []

    report = _read(base, "status_report.md")
    if report is None:
        problems.append("status_report.md is missing")
    else:
        problems += _compare("status_report.md 'At a glance' table",
                             _GLANCE_ROW.findall(_glance_section(report)), tracked)
        problems += _compare("status_report.md project positions", _POSITION.findall(report), tracked)
        m = _OF_N.search(report)
        if m and int(m.group(1)) != len(tracked):
            problems.append(f"status_report.md says 'Of {m.group(1)} tracked projects' "
                            f"but {len(tracked)} were pulled")
        if _MONEY.search(report) or "Aggregate spend" in report or "| Budget |" in report:
            problems.append("status_report.md carries spend or budget figures, but no real budget "
                            "feed is connected")

    dash = _read(base, "dashboard.html")
    if dash is None:
        problems.append("dashboard.html is missing")
    else:
        cells = [html.unescape(x) for x in _HTML_REPO_CELL.findall(dash)]
        positions = [html.unescape(x) for x in _HTML_POSITION.findall(dash)]
        problems += _compare("dashboard.html project table", cells, tracked)
        problems += _compare("dashboard.html project positions", positions, tracked)
        if _MONEY.search(dash):
            problems.append("dashboard.html carries a dollar figure, but no real budget feed is connected")

    return problems


def main(base=BASE_DIR):
    problems = check_outputs(base)
    if not problems:
        tracked = _tracked(base)
        print(f"Output check: OK. The report and the dashboard name the {len(tracked)} "
              f"project(s) in pull_results.json, and show no spend.")
        return 0
    lines = ["Output check: FAILED. The published outputs disagree with what was pulled."]
    lines += [f"  - {p}" for p in problems]
    print("\n".join(lines))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### Output check failed\n\n" + "\n".join(f"- {p}" for p in problems) + "\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
