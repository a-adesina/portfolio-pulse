"""
Portfolio Pulse — Markdown Report Renderer
=============================================
Renders the merged data (see pulse_core.py) as a plain markdown report:
a compact status table plus a written position for every project and for
the portfolio as a whole. One of two renderers over the same data; see
generate_dashboard.py for the visual view.

Budget: like the dashboard, this report shows no spend unless real budget
data is behind it. It loads delivery data only (no budget file), so a
deployment that tracks different repositories from the representative
budget_data.csv cannot get phantom "projects" or invented spend in its
report (INCIDENT_LOG.md U). The budget column and its note appear only when
the rows passed in actually track budget (a test or fixture path).

Usage:
    python3 generate_report.py
"""

import os
import sys
from datetime import datetime, timezone

import pulse_core


def _tracks_budget(rows):
    return any(r["budget_flag"] != "NOT TRACKED" for r in rows)


def render_markdown(rows, portfolio_position, generated_at):
    tracks_budget = _tracks_budget(rows)
    lines = []
    lines.append("# Portfolio Pulse — Status Report")
    budget_note = ("Budget data is representative (see pulse_core.py docstring)." if tracks_budget
                   else "No spend or budget figures are shown: no real budget feed is connected.")
    lines.append(f"\nGenerated {generated_at} UTC. Delivery, CI, and ticket data pulled live from "
                  f"GitHub's API. {budget_note}\n")

    lines.append("## Portfolio position\n")
    lines.append(portfolio_position + "\n")

    lines.append("## At a glance\n")
    if tracks_budget:
        lines.append("| Project | Code health | Tickets (30d) | Budget |")
        lines.append("|---|---|---|---|")
    else:
        lines.append("| Project | Code health | Tickets (30d) |")
        lines.append("|---|---|---|")
    for r in rows:
        mark = "≥" if r["tickets_capped"] else ""
        tickets = (f"{mark}{r['tickets_opened']} opened / {mark}{r['tickets_closed']} closed"
                   if r["tickets_opened"] is not None else "n/a")
        budget_cell = f" {r['budget_flag']} |" if tracks_budget else ""
        lines.append(f"| {r['repo']} | {r['code_health']} | {tickets} |{budget_cell}")

    lines.append("\n## Project positions\n")
    for r in rows:
        lines.append(f"**{r['repo']}** — {r['interpretation']}\n")

    return "\n".join(lines)


def build_report(base, generated_at=None):
    """The report for the pull results in `base`, or None when there are none.
    Delivery data only: see the module docstring on budget."""
    gh_path = os.path.join(base, "pull_results.json")
    if not os.path.exists(gh_path):
        return None
    rows = pulse_core.load_and_merge(gh_path)
    portfolio_position = pulse_core.interpret_portfolio(rows)
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    return render_markdown(rows, portfolio_position, generated_at)


def main():
    base = os.path.dirname(__file__)
    report = build_report(base)
    if report is None:
        print("No pull_results.json found. Run github_status_pull.py first.", file=sys.stderr)
        sys.exit(1)

    out_path = os.path.join(base, "status_report.md")
    with open(out_path, "w") as f:
        f.write(report)

    print(report)
    print(f"\n\nWritten to {out_path}")


if __name__ == "__main__":
    main()
