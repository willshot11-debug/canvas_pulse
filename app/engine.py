"""
Canvas Pulse engine — per-user briefing pipeline.

This is the "do what Muse does" layer: for ONE user (one Canvas token),
it runs the same checks the assistant runs by hand each morning:

  1. Canvas API: active courses -> assignments due in the next N days,
     dropping anything already submitted. These dates are Canvas-verified.
  2. Syllabus fallback: when a date is NOT in Canvas (the classic case is
     an exam sitting time — Canvas shows only a 5:00 PM due time), read the
     syllabus: first the course's syllabus_body, then the syllabus file in
     the course's Files folder (PDF text extraction). Dates found this way
     are labeled "from syllabus — confirm", never presented as verified.
  3. Unresolved flags: an exam/midterm whose sitting time appears nowhere
     is flagged openly instead of guessed.

Personalization model (how it's curated for every user):
  - One user record = one encrypted Canvas token + preferences
    (briefing time, look-ahead window). Nothing about user A is ever used
    for user B's briefing.
  - Every morning the runner calls build_user_briefing(token, prefs) per
    user: THEIR courses, THEIR assignments, THEIR syllabus dates, THEIR
    #1 task. Two students never get the same briefing.
  - The only thing ever shared across users (v2) is a cached summary of a
    course file, keyed by (course_id, file version) — and even then the
    briefing assembled around it is still per-user.

Security: tokens arrive here already decrypted by the app layer (crypto.py)
and are never logged, never written to disk, and only sent to Canvas over
HTTPS with a Bearer header.
"""
import io
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

import requests
from pypdf import PdfReader

CANVAS_BASE = "https://sdsu.instructure.com/api/v1"
LOCAL_TZ = ZoneInfo("America/Los_Angeles")
DEFAULT_WINDOW_DAYS = 10

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
MONTH_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:\s*,?\s*(\d{4}))?",
    re.IGNORECASE,
)
MDY_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
# Words that tell us WHAT the date belongs to.
LABEL_RES = [
    (re.compile(r"final\s+exam", re.I), "Final Exam"),
    (re.compile(r"midterm|exam\s*2|exam\s*1|exam\s*3", re.I), "Exam"),
    (re.compile(r"quiz", re.I), "Quiz"),
    (re.compile(r"problem\s*set|ps\s*#?\s*\d", re.I), "Problem Set"),
    (re.compile(r"project", re.I), "Project"),
    (re.compile(r"paper|essay", re.I), "Paper"),
    (re.compile(r"homework|hw\s*#?\s*\d", re.I), "Homework"),
]


# ---------------------------------------------------------------- Canvas API

def make_session(token):
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {token}"})
    return s


def verify_token(session):
    """Lightweight check: returns (ok, display_name_or_error)."""
    try:
        r = session.get(f"{CANVAS_BASE}/users/self", timeout=15)
        if r.status_code == 200:
            return True, r.json().get("name") or "Canvas user"
        return False, f"Canvas said {r.status_code} — token rejected or expired."
    except requests.RequestException as exc:
        return False, f"Could not reach Canvas: {exc}"


def get_paginated(session, url, params=None):
    items, params = [], dict(params or {})
    params.setdefault("per_page", 100)
    while url:
        resp = session.get(url, params=params, timeout=30)
        resp.raise_for_status()
        items.extend(resp.json())
        params = {}
        url = resp.links.get("next", {}).get("url")
    return items


def parse_dt(value):
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ)


def fetch_courses(session):
    courses = get_paginated(
        session, f"{CANVAS_BASE}/courses",
        {"enrollment_state": "active", "enrollment_type": "student"},
    )
    return [c for c in courses if not c.get("access_restricted_by_date")]


def fetch_open_assignments(session, course_id, now, horizon):
    assigns = get_paginated(
        session, f"{CANVAS_BASE}/courses/{course_id}/assignments",
        {"include": ["submission"]},
    )
    out = []
    for a in assigns:
        due = parse_dt(a.get("due_at"))
        if not due or due < now or due > horizon:
            continue
        sub = a.get("submission") or {}
        if sub.get("workflow_state") in ("submitted", "graded", "pending_review"):
            continue
        out.append({
            "course": None,  # filled in by caller
            "name": a.get("name"),
            "due_at": a.get("due_at"),
            "points": a.get("points_possible"),
            "url": a.get("html_url"),
            "kind": "exam" if re.search(r"exam|midterm", a.get("name") or "", re.I)
                    else "assignment",
            "source": "canvas",
        })
    return out


# ------------------------------------------------------- Syllabus fallback

class _TextStripper(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def text(self):
        return " ".join(p.strip() for p in self.parts if p.strip())


def strip_html(html):
    p = _TextStripper()
    p.feed(html or "")
    return p.text()


def syllabus_body_text(course):
    """Syllabus text embedded in the course object (syllabus_body HTML)."""
    return strip_html(course.get("syllabus_body") or "")


def syllabus_file_text(session, course_id):
    """Find a syllabus file in the course Files folder and extract its text.

    Searches Files for a filename containing 'syllabus'; downloads the first
    PDF match and extracts text with pypdf. Returns (text, filename) or
    ("", None). Non-PDF syllabus files are skipped — the body fallback
    above usually covers those.
    """
    try:
        files = get_paginated(
            session, f"{CANVAS_BASE}/courses/{course_id}/files",
            {"search_term": "syllabus", "per_page": 20},
        )
    except requests.HTTPError:
        return "", None
    for f in files:
        name = (f.get("display_name") or "").lower()
        if "syllabus" not in name:
            continue
        url = f.get("url")
        if not url or not name.endswith(".pdf"):
            continue
        try:
            r = session.get(url, timeout=30)
            r.raise_for_status()
            reader = PdfReader(io.BytesIO(r.content))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
            return text, f.get("display_name")
        except Exception:
            continue
    return "", None


def _label_for(context):
    """Label from the keyword NEAREST the date (largest match start).

    A wide lookback window can contain the previous item's wording
    ("Final Exam — Dec 17 ... Problem Set due Nov 17"), so first-match
    logic mislabels. Nearest wins.
    """
    best = None  # (start, label)
    for rx, label in LABEL_RES:
        for m in rx.finditer(context):
            if best is None or m.start() > best[0]:
                best = (m.start(), label)
    return best[1] if best else "Date"


def _normalize_date(month, day, year, now):
    y = int(year) if year else now.year
    if len(str(y)) == 2:
        y += 2000
    try:
        dt = datetime(y, month, day, tzinfo=LOCAL_TZ)
    except ValueError:
        return None
    # No year given and the date is long past: assume next year.
    if not year and (now - dt).days > 60:
        try:
            dt = datetime(y + 1, month, day, tzinfo=LOCAL_TZ)
        except ValueError:
            return None
    return dt


def extract_dated_items(text, source, now):
    """Pull (label, date, context) triples out of syllabus text.

    Returns a list of dicts. Every item is flagged source='syllabus' so the
    briefing can label it 'from syllabus — confirm'. Duplicates collapse
    on (label, date).
    """
    found, seen = [], set()
    flat = re.sub(r"\s+", " ", text or "")
    for m in list(MONTH_RE.finditer(flat)) + list(MDY_RE.finditer(flat)):
        if m.re is MONTH_RE:
            month = MONTHS[m.group(1).lower().rstrip(".")]
            day, year = int(m.group(2)), m.group(3)
        else:
            month, day, year = int(m.group(1)), int(m.group(2)), m.group(3)
        dt = _normalize_date(month, day, year, now)
        if not dt:
            continue
        start = max(0, m.start() - 60)
        context = flat[start:m.end() + 10].strip()
        label = _label_for(context)
        # Skip bare calendar noise: a date with no label and no nearby
        # deadline/exam language is probably a schedule listing, not a due.
        if label == "Date" and not re.search(
                r"due|deadline|exam|quiz|project|assignment|paper|midterm|final",
                context, re.I):
            continue
        key = (label, dt.date())
        if key in seen:
            continue
        seen.add(key)
        found.append({
            "label": label,
            "date": dt,
            "context": context,
            "source": source,  # 'syllabus_body' or 'syllabus_file:<name>'
        })
    return found


def syllabus_fallback(session, course, now):
    """Dates Canvas doesn't list, from the syllabus. Returns (items, notes).

    notes: human-readable caveats, e.g. 'syllabus says exams are in class
    during class time — no sitting time stated'.
    """
    items, notes = [], []
    body = syllabus_body_text(course)
    if body:
        items += extract_dated_items(body, "syllabus_body", now)
    if not items:
        text, fname = syllabus_file_text(session, course["id"])
        if text:
            items += extract_dated_items(text, f"syllabus_file:{fname}", now)
    blob = body or ""
    if re.search(r"in class and during class time|administered in class",
                 blob, re.I):
        notes.append("Syllabus says exams are given in class during class "
                     "time — no sitting time stated anywhere.")
    return items, notes


# ------------------------------------------------------------- Briefing build

def pick_number_one(items):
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


def build_user_briefing(token, window_days=DEFAULT_WINDOW_DAYS, now=None):
    """Full per-user pipeline. Returns dict with text, push line, items,
    syllabus items, and flags. Raises requests.HTTPError on Canvas errors.
    """
    session = make_session(token)
    now = now or datetime.now(LOCAL_TZ)
    horizon = now + timedelta(days=window_days)
    courses = fetch_courses(session)

    items, syllabus_items, flags = [], [], []
    for course in courses:
        cname = course.get("name") or course.get("course_code") or "Canvas"
        course_items = fetch_open_assignments(session, course["id"], now, horizon)
        for it in course_items:
            it["course"] = cname
        items.extend(course_items)

        # Syllabus fallback runs per course — that's the point: an exam
        # sitting time missing from Canvas may still be in the syllabus.
        s_items, s_notes = syllabus_fallback(session, course, now)
        for si in s_items:
            # Only surface syllabus dates inside the window that Canvas
            # doesn't already cover as an assignment on the same day.
            if si["date"] < now or si["date"] > horizon + timedelta(days=1):
                continue
            if any(parse_dt(it["due_at"]).date() == si["date"].date()
                   and si["label"].lower() in (it["name"] or "").lower()
                   for it in course_items):
                continue
            syllabus_items.append({**si, "course": cname})
        for n in s_notes:
            flags.append(f"{cname}: {n}")

    # Flag exams whose sitting time is nowhere: an exam assignment exists
    # with only a due time, and the syllabus gave no time either.
    for it in items:
        if it["kind"] == "exam":
            due = parse_dt(it["due_at"])
            covered = any(si["course"] == it["course"]
                          and si["date"].date() == due.date()
                          for si in syllabus_items)
            if not covered:
                flags.append(
                    f"{it['course']} — {it['name']}: Canvas lists only a "
                    f"{due.strftime('%-I:%M %p')} due time, no sitting time. "
                    f"Ask the professor.")

    items = sorted(items, key=lambda it: parse_dt(it["due_at"]))
    syllabus_items = sorted(syllabus_items, key=lambda si: si["date"])
    return format_briefing(items, syllabus_items, flags, now, window_days)


def format_briefing(items, syllabus_items, flags, now, window_days):
    """Render briefing text + push line from already-fetched items.
    Shared by the live pipeline and the --demo path so both look identical.
    """
    header = f"CANVAS PULSE — {now.strftime('%a %b %d, %-I:%M %p')}"
    lines = [header, ""]
    if not items and not syllabus_items:
        lines.append(f"Nothing due in the next {window_days} days. You're clear.")
        if flags:
            # A flag is never dropped just because nothing is due: an
            # exam with no sitting time anywhere is exactly the thing
            # the student must hear about on a clear day.
            lines.append("")
            lines.append("Flags:")
            for fl in flags:
                lines.append(f"  ! {fl}")
        text = "\n".join(lines)
        return {"text": text, "push": "Canvas Pulse: nothing due — you're clear.",
                "items": [], "syllabus_items": [], "flags": flags}
    if items:
        top = pick_number_one(items)
        top_due = parse_dt(top["due_at"])
        lines += [f"{len(items)} thing(s) due in the next {window_days} days.", "",
                  f"#1 UP NEXT: {top['course']} — {top['name']} "
                  f"(due {fmt_day(top_due, now)} {top_due.strftime('%-I:%M %p')})",
                  ""]
        grouped = {}
        for it in items:
            grouped.setdefault(parse_dt(it["due_at"]).date(), []).append(it)
        for day in sorted(grouped):
            day_items = sorted(grouped[day], key=lambda it: parse_dt(it["due_at"]))
            first = parse_dt(day_items[0]["due_at"])
            label = fmt_day(first, now)
            head = (f"{label} {first.strftime('%b %d')}:"
                    if label in ("Today", "Tomorrow") else f"{label}:")
            lines.append(head)
            for it in day_items:
                due = parse_dt(it["due_at"])
                pts = (f" · {it['points']} pts"
                       if isinstance(it["points"], (int, float)) else "")
                lines.append(f"  • {it['course']} — {it['name']} · "
                             f"{due.strftime('%-I:%M %p')}{pts}")
            lines.append("")
    if syllabus_items:
        lines.append("Dates Canvas doesn't list (from your syllabus — confirm):")
        for si in syllabus_items:
            lines.append(f"  • {si['course']} — {si['label']} · "
                         f"{si['date'].strftime('%a %b %d')}")
        lines.append("")
    if flags:
        lines.append("Flags:")
        for fl in flags:
            lines.append(f"  ! {fl}")
        lines.append("")
    text = "\n".join(lines).rstrip()
    if items:
        top = pick_number_one(items)
        top_due = parse_dt(top["due_at"])
        push = (f"Canvas Pulse: {len(items)} due in {window_days}d. "
                f"#1: {top['course']} {top['name']} — "
                f"{fmt_day(top_due, now)} {top_due.strftime('%-I:%M %p')}")
    else:
        push = "Canvas Pulse: check your syllabus dates — nothing on Canvas."
    return {"text": text, "push": push, "items": items,
            "syllabus_items": syllabus_items, "flags": flags}


# ------------------------------------------------- Morning report (v1.1)

def fetch_calendar_events(session, start, end):
    """Course calendar events (not assignment due dates — those come from
    the assignments pull). Returns [{title, start_at, end_at, location}]."""
    try:
        events = get_paginated(
            session, f"{CANVAS_BASE}/calendar_events",
            {"type": "event", "all_events": "true",
             "start_date": start.isoformat(), "end_date": end.isoformat()},
        )
    except Exception:
        return []
    out = []
    for e in events:
        s = parse_dt(e.get("start_at"))
        if not s:
            continue
        out.append({
            "title": e.get("title"),
            "start_at": e.get("start_at"),
            "end_at": e.get("end_at"),
            "location": e.get("location_name"),
        })
    return sorted(out, key=lambda ev: parse_dt(ev["start_at"]))


def plan_day(items, now):
    """Today's plan: what's due today, the suggested order, and crunch
    warnings. Rule-based, no guessing:
      - Order = earliest due first, ties by most points.
      - A day with 3+ items or 100+ points is a crunch day: the biggest
        item gets a 'start it today' nudge two days early.
    Returns {today, order, crunch}.
    """
    today = [it for it in items if parse_dt(it["due_at"]).date() == now.date()]
    order = sorted(items, key=lambda it: (parse_dt(it["due_at"]),
                   -(it["points"] if isinstance(it["points"], (int, float)) else 0)))
    by_day = {}
    for it in items:
        by_day.setdefault(parse_dt(it["due_at"]).date(), []).append(it)
    crunch = []
    for day, day_items in sorted(by_day.items()):
        pts = sum(it["points"] for it in day_items
                  if isinstance(it["points"], (int, float)))
        if len(day_items) >= 3 or pts >= 100:
            # "Biggest" = real work first (project/paper/problem set/exam),
            # then most points. A 0.5-pt fill-in is never the thing to
            # start early — the problem set behind it is.
            def _weight(it):
                big = 1 if re.search(
                    r"project|paper|problem set|exam|midterm",
                    it["name"] or "", re.I) else 0
                p = it["points"] if isinstance(it["points"], (int, float)) else 0
                return (big, p)
            biggest = max(day_items, key=_weight)
            days_out = (day - now.date()).days
            big_pts = (biggest["points"]
                       if isinstance(biggest["points"], (int, float)) else 0)
            # Nudge when the crunch is near (<=7 days) or the big item is
            # heavy (>=50 pts) — a 100-pt project deserves an early start
            # even two weeks out.
            nudge = None
            if days_out <= 7 or big_pts >= 50:
                nudge = (f"Start {biggest['course']} {biggest['name']} "
                         f"today — {len(day_items)} things land "
                         f"{'that day' if days_out <= 1 else 'in ' + str(days_out) + ' days'}.")
            crunch.append({
                "date": day, "count": len(day_items), "points": pts,
                "biggest": biggest, "nudge": nudge,
            })
    return {"today": today, "order": order[:3], "crunch": crunch}


def build_morning_report(token, window_days=DEFAULT_WINDOW_DAYS, now=None,
                         plan="free"):
    """The full morning report: briefing + look-ahead schedule + day plan
    + study guides. One call per user per morning.

    plan: 'free' (default) or 'paid'. Today the plan changes nothing —
    the hook is here so the paid tier can plug full slide ingestion
    (premium.py) into this pipeline at Gate 2 without restructuring
    the free path.
    """
    session = make_session(token)
    now = now or datetime.now(LOCAL_TZ)
    horizon = now + timedelta(days=window_days)
    courses = fetch_courses(session)

    items, syllabus_items, flags = [], [], []
    guides = []
    for course in courses:
        cname = course.get("name") or course.get("course_code") or "Canvas"
        course_items = fetch_open_assignments(session, course["id"], now, horizon)
        for it in course_items:
            it["course"] = cname
        items.extend(course_items)
        s_items, s_notes = syllabus_fallback(session, course, now)
        for si in s_items:
            if si["date"] < now or si["date"] > horizon + timedelta(days=1):
                continue
            if any(parse_dt(it["due_at"]).date() == si["date"].date()
                   and si["label"].lower() in (it["name"] or "").lower()
                   for it in course_items):
                continue
            syllabus_items.append({**si, "course": cname})
        for n in s_notes:
            flags.append(f"{cname}: {n}")
        # Study guides: newest files per course (lazy import — study.py
        # imports this module for the Canvas helpers).
        try:
            import study as study_mod
            import summarize as summarize_mod
            course_guides = study_mod.recent_study_guides(
                session, course["id"], cname, max_files=1)
            for g in course_guides:
                # One Gemini call per file version, cached + shared across
                # every student in the course. No key / cap / error ->
                # None, and the key-points guide below still shows.
                g["summary"] = summarize_mod.summarize_file(
                    course["id"], g.get("file_id"), g.get("updated_at"),
                    g.get("full_text") or "")
                g.pop("full_text", None)  # don't carry raw deck text onward
            guides.extend(course_guides)
        except Exception:
            pass

    for it in items:
        if it["kind"] == "exam":
            due = parse_dt(it["due_at"])
            covered = any(si["course"] == it["course"]
                          and si["date"].date() == due.date()
                          for si in syllabus_items)
            if not covered:
                flags.append(
                    f"{it['course']} — {it['name']}: Canvas lists only a "
                    f"{due.strftime('%-I:%M %p')} due time, no sitting time. "
                    f"Ask the professor.")

    items = sorted(items, key=lambda it: parse_dt(it["due_at"]))
    syllabus_items = sorted(syllabus_items, key=lambda si: si["date"])
    events = fetch_calendar_events(session, now, horizon)
    plan = plan_day(items, now)
    text, push = format_morning_report(
        items, syllabus_items, flags, events, guides, plan, now, window_days)
    return {"text": text, "push": push, "items": items,
            "syllabus_items": syllabus_items, "flags": flags,
            "events": events, "guides": guides, "plan": plan}


def format_morning_report(items, syllabus_items, flags, events, guides,
                          plan, now, window_days):
    """Render the full morning report. Shared by live + demo paths."""
    lines = [f"CANVAS PULSE — {now.strftime('%a %b %d, %-I:%M %p')}", ""]
    # --- Today: schedule + due today
    today_events = [e for e in events
                    if parse_dt(e["start_at"]).date() == now.date()]
    lines.append("TODAY:")
    if today_events:
        for e in today_events:
            s = parse_dt(e["start_at"])
            loc = f" · {e['location']}" if e.get("location") else ""
            lines.append(f"  • {s.strftime('%-I:%M %p')} — {e['title']}{loc}")
    else:
        lines.append("  • No classes or events on your Canvas calendar.")
    for it in plan["today"]:
        due = parse_dt(it["due_at"])
        lines.append(f"  • DUE TODAY: {it['course']} — {it['name']} · "
                     f"{due.strftime('%-I:%M %p')}")
    lines.append("")
    # --- Your plan
    if plan["order"]:
        top = plan["order"][0]
        top_due = parse_dt(top["due_at"])
        lines.append(f"YOUR PLAN — #1: {top['course']} — {top['name']} "
                     f"(due {fmt_day(top_due, now)} "
                     f"{top_due.strftime('%-I:%M %p')})")
        if len(plan["order"]) > 1:
            lines.append("Then:")
            for it in plan["order"][1:]:
                due = parse_dt(it["due_at"])
                lines.append(f"  • {it['course']} — {it['name']} · "
                             f"{fmt_day(due, now)} {due.strftime('%-I:%M %p')}")
        lines.append("")
    for c in plan["crunch"]:
        pts_txt = f" ({c['points']:g} pts)" if c["points"] >= 10 else ""
        lines.append(f"! Crunch day {c['date'].strftime('%a %b %d')}: "
                     f"{c['count']} things due{pts_txt}.")
        if c["nudge"]:
            lines.append(f"  → {c['nudge']}")
        lines.append("")
    # --- Looking ahead
    lines.append(f"LOOKING AHEAD ({window_days} days):")
    grouped = {}
    for it in items:
        grouped.setdefault(parse_dt(it["due_at"]).date(), []).append(it)
    if not grouped:
        lines.append("  • Nothing due. You're clear.")
    for day in sorted(grouped):
        day_items = sorted(grouped[day], key=lambda it: parse_dt(it["due_at"]))
        first = parse_dt(day_items[0]["due_at"])
        label = fmt_day(first, now)
        head = (f"{label} {first.strftime('%b %d')}:"
                if label in ("Today", "Tomorrow") else f"{label}:")
        lines.append(head)
        for it in day_items:
            due = parse_dt(it["due_at"])
            pts = (f" · {it['points']} pts"
                   if isinstance(it["points"], (int, float)) else "")
            lines.append(f"  • {it['course']} — {it['name']} · "
                         f"{due.strftime('%-I:%M %p')}{pts}")
    lines.append("")
    # --- Study guides
    if guides:
        lines.append("STUDY GUIDES (from your newest slides):")
        for g in guides:
            lines.append(f"  {g['course']} — {g['file']}:")
            if g.get("summary"):
                lines.append(f"    AI summary: {g['summary']}")
            lines.append("    Key points from the deck:")
            for p in g["points"]:
                lines.append(f"    • {p}")
        lines.append("")
    # --- Syllabus dates + flags
    if syllabus_items:
        lines.append("Dates Canvas doesn't list (from your syllabus — confirm):")
        for si in syllabus_items:
            lines.append(f"  • {si['course']} — {si['label']} · "
                         f"{si['date'].strftime('%a %b %d')}")
        lines.append("")
    if flags:
        lines.append("Flags:")
        for fl in flags:
            lines.append(f"  ! {fl}")
        lines.append("")
    text = "\n".join(lines).rstrip()
    if items:
        top = pick_number_one(items)
        top_due = parse_dt(top["due_at"])
        push = (f"Canvas Pulse: {len(items)} due in {window_days}d. "
                f"#1: {top['course']} {top['name']} — "
                f"{fmt_day(top_due, now)} {top_due.strftime('%-I:%M %p')}")
    else:
        push = "Canvas Pulse: check your syllabus dates — nothing on Canvas."
    return text, push
