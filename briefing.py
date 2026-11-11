#!/usr/bin/env python3
"""
Canvas Pulse v1 — the morning briefing engine.

What it does (and nothing more, on purpose):
  Pulls the student's Canvas courses + assignments via the Canvas API,
  keeps only what's due in the next 10 days and not yet submitted,
  and prints one phone-readable briefing: what's due, grouped by day,
  with a single #1 task to knock out first.

Why v1 is this narrow (critique-driven):
  - The briefing IS the product. Slide summaries and memory refresh are
    v2 features, gated on v1 retention, not bundled promises.
  - No exam-date guessing: only real due_at values from Canvas are shown.
    If Canvas has no date, the item is not in the briefing.
  - Token handling: the Canvas API token is read from the CANVAS_TOKEN
    environment variable only. It is never printed, logged, or written
    to disk. Canvas tokens carry full account permissions, so treat the
    token like a password.

Usage:
  export CANVAS_TOKEN='<token from Canvas > Account > Settings > Approved Integrations > New Access Token>'
  python3 briefing.py                 # live briefing
  python3 briefing.py --demo          # briefing from sample data (no token needed)
  python3 briefing.py --days 7        # change the look-ahead window

Token setup (60-second guide for the user):
  Canvas > Account (left sidebar) > Settings > scroll to "Approved
  Integrations" > "+ New Access Token" > Purpose: "Canvas Pulse" >
  leave Expires blank > Generate Token > copy it once.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

try:
    import requests
except ImportError:  # pragma: no cover
    print("Missing dependency: pip install requests", file=sys.stderr)
    sys.exit(1)

CANVAS_BASE = "https://sdsu.instructure.com/api/v1"
LOCAL_TZ = ZoneInfo("America/Los_Angeles")
DEFAULT_WINDOW_DAYS = 10

# --- Demo data: the user's own real upcoming deadlines as of Wed Nov 11, 2026.
# Used only with --demo so the briefing format can be seen without a token.
DEMO_NOW = datetime(2026, 11, 11, 8, 30, tzinfo=LOCAL_TZ)
DEMO_ITEMS = [
    {"course": "ECON381", "name": "Fill-in #22", "due_at": "2026-11-12T15:30:00-08:00",
     "points": 0.15, "url": "https://sdsu.instructure.com/courses/209608/assignments"},
    {"course": "ECON441", "name": "Fill-in #23", "due_at": "2026-11-12T17:00:00-08:00",
     "points": 0.5, "url": "https://sdsu.instructure.com/courses/205700/assignments"},
    {"course": "ECON381", "name": "Fill-in #23", "due_at": "2026-11-17T15:30:00-08:00",
     "points": 0.15, "url": "https://sdsu.instructure.com/courses/209608/assignments"},
    {"course": "ECON381", "name": "Problem Set #2", "due_at": "2026-11-17T23:59:00-08:00",
     "points": None, "url": "https://sdsu.instructure.com/courses/209608/assignments"},
    {"course": "ECON441", "name": "Fill-in #24", "due_at": "2026-11-17T17:00:00-08:00",
     "points": 0.5, "url": "https://sdsu.instructure.com/courses/205700/assignments"},
    {"course": "ECON441", "name": "Problem Set #4", "due_at": "2026-11-17T23:59:00-08:00",
     "points": None, "url": "https://sdsu.instructure.com/courses/205700/assignments"},
    {"course": "ECON441", "name": "Research Paper II", "due_at": "2026-11-17T23:59:00-08:00",
     "points": None, "url": "https://sdsu.instructure.com/courses/205700/assignments"},
    {"course": "ECON321", "name": "Smartwork Ch. 20", "due_at": "2026-11-23T23:59:00-08:00",
     "points": 16, "url": "https://sdsu.instructure.com/courses/205408/assignments"},
    {"course": "ECON330", "name": "Final Project (Project 3)", "due_at": "2026-11-23T23:59:00-08:00",
     "points": 100, "url": "https://sdsu.instructure.com/courses/203230/assignments"},
    {"course": "ECON360", "name": "M4 Challenge: Chile's Copper Paradox",
     "due_at": "2026-11-24T23:59:00-08:00",
     "points": 5, "url": "https://sdsu.instructure.com/courses/203236/assignments"},
]


def parse_dt(value):
    """Parse an ISO timestamp into a LOCAL_TZ-aware datetime, or None."""
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ)


def get_paginated(session, url, params=None):
    """Follow Canvas Link-header pagination; return all items."""
    items, params = [], dict(params or {})
    params.setdefault("per_page", 100)
    while url:
        resp = session.get(url, params=params)
        resp.raise_for_status()
        items.extend(resp.json())
        # After the first page the 'next' URL already carries its params.
        params = {}
        url = resp.links.get("next", {}).get("url")
    return items


def fetch_live_items(session, window_days):
    """Pull courses + assignments from Canvas; return briefing items."""
    now = datetime.now(LOCAL_TZ)
    horizon = now + timedelta(days=window_days)
    courses = get_paginated(
        session, f"{CANVAS_BASE}/courses",
        {"enrollment_state": "active", "enrollment_type": "student",
         "include": ["total_scores"]},
    )
    items = []
    for course in courses:
        if course.get("access_restricted_by_date"):
            continue
        assigns = get_paginated(
            session, f"{CANVAS_BASE}/courses/{course['id']}/assignments",
            {"include": ["submission"]},
        )
        for a in assigns:
            due = parse_dt(a.get("due_at"))
            if not due or due < now or due > horizon:
                continue
            sub = a.get("submission") or {}
            # Drop anything already submitted — the briefing is only open work.
            if sub.get("workflow_state") in ("submitted", "graded", "pending_review"):
                continue
            items.append({
                "course": course.get("name") or course.get("course_code") or "Canvas",
                "name": a.get("name"),
                "due_at": a.get("due_at"),
                "points": a.get("points_possible"),
                "url": a.get("html_url"),
            })
    return items, now


def pick_number_one(items):
    """#1 task = earliest due; ties broken by most points."""
    def key(it):
        due = parse_dt(it["due_at"])
        pts = it["points"] if isinstance(it["points"], (int, float)) else 0
        return (due, -pts)
    return min(items, key=key)


def fmt_day(dt, now):
    if dt.date() == now.date():
        return "Today"
    if dt.date() == (now + timedelta(days=1)).date():
        return "Tomorrow"
    return dt.strftime("%a %b %d")


def build_briefing(items, now, window_days):
    """Render the briefing as plain text. Returns (text, push_line)."""
    items = sorted(items, key=lambda it: parse_dt(it["due_at"]))
    header = f"CANVAS PULSE — {now.strftime('%a %b %d, %-I:%M %p')}"
    if not items:
        body = "Nothing due in the next %d days. You're clear." % window_days
        return header + "\n\n" + body, "Canvas Pulse: nothing due — you're clear."
    top = pick_number_one(items)
    top_due = parse_dt(top["due_at"])
    lines = [header, "",
             f"{len(items)} thing(s) due in the next {window_days} days.",
             "",
             f"#1 UP NEXT: {top['course']} — {top['name']} "
             f"(due {fmt_day(top_due, now)} {top_due.strftime('%-I:%M %p')})",
             ""]
    # Group by due day.
    grouped = {}
    for it in items:
        due = parse_dt(it["due_at"])
        grouped.setdefault(due.date(), []).append(it)
    for day in sorted(grouped):
        day_items = sorted(grouped[day], key=lambda it: parse_dt(it["due_at"]))
        first = parse_dt(day_items[0]["due_at"])
        label = fmt_day(first, now)
        # fmt_day already includes the date except for Today/Tomorrow.
        header = f"{label} {first.strftime('%b %d')}:" if label in ("Today", "Tomorrow") else f"{label}:"
        lines.append(header)
        for it in day_items:
            due = parse_dt(it["due_at"])
            pts = f" · {it['points']} pts" if isinstance(it["points"], (int, float)) else ""
            lines.append(f"  • {it['course']} — {it['name']} · "
                         f"{due.strftime('%-I:%M %p')}{pts}")
        lines.append("")
    push = (f"Canvas Pulse: {len(items)} due in {window_days}d. "
            f"#1: {top['course']} {top['name']} — {fmt_day(top_due, now)} "
            f"{top_due.strftime('%-I:%M %p')}")
    return "\n".join(lines).rstrip(), push


def main():
    ap = argparse.ArgumentParser(description="Canvas Pulse v1 — morning briefing")
    ap.add_argument("--demo", action="store_true",
                    help="use sample data instead of the live Canvas API")
    ap.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS,
                    help="look-ahead window in days (default 10)")
    ap.add_argument("--json", action="store_true",
                    help="also print the briefing items as JSON")
    args = ap.parse_args()

    if args.demo:
        items, now = list(DEMO_ITEMS), DEMO_NOW
    else:
        token = os.environ.get("CANVAS_TOKEN")
        if not token:
            print("CANVAS_TOKEN is not set. Run with --demo to preview, or:\n"
                  "  export CANVAS_TOKEN='<your Canvas API token>'\n"
                  "  python3 briefing.py", file=sys.stderr)
            sys.exit(2)
        session = requests.Session()
        session.headers.update({"Authorization": f"Bearer {token}"})
        try:
            items, now = fetch_live_items(session, args.days)
        except requests.HTTPError as exc:
            print(f"Canvas API error: {exc} — check the token and network.",
                  file=sys.stderr)
            sys.exit(1)

    text, push = build_briefing(items, now, args.days)
    print(text)
    print("\n--- push line ---")
    print(push)
    if args.json:
        print("\n--- items ---")
        print(json.dumps(items, indent=2))


if __name__ == "__main__":
    main()
