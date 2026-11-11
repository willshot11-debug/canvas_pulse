"""Ask about your week — Q&A grounded in the student's own Canvas data.

How it answers, in order:
  1. RULE-BASED lookups for the questions that are really lookups
     (what's due today/tomorrow/this week, when is X due, what should
     I do first, what classes today, what's worth the most points).
     Deterministic, no LLM risk — a date answer must never depend on
     a model's mood.
  2. GEMINI for open planning questions ("how should I plan my week",
     "what should I focus on") — fed the same verified facts, bound
     by agent-rules.md. No key / error -> falls through to (3).
  3. A generic next-10-days list, so the page always answers
     something true.

Hard limits (agent-rules.md rules 1, 3, 5):
  - Only the student's own data. If it isn't in the data, say so.
  - No exam predictions, no "what will be on the test".
  - No solving graded work. A question asking for a problem-set,
    quiz, or exam answer is declined, with a pointer to the relevant
    slide summary instead.
"""
import re
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import engine
from summarize import gemini_generate, get_key

RULES = (Path(__file__).with_name("agent-rules.md").read_text())
LOCAL_TZ = ZoneInfo("America/Los_Angeles")
WINDOW_DAYS = 14
MAX_CONTEXT_CHARS = 8000

ASK_PROMPT = """You answer planning questions for one undergraduate, using
ONLY the verified facts below from their own Canvas and syllabus.

{rules}

VERIFIED FACTS:
{context}

QUESTION: {question}

Answer in 2-5 short sentences, plain English. Name the assignment or
class every fact comes from. If the answer is not in the facts, say
exactly that — "I don't see that in your Canvas" — and say where to
check (the course page, the syllabus, or the professor). Never invent
a date, a room, or a point value. Never predict exam content.
"""


def _load(token, now):
    """Pull the student's data once: assignments, syllabus dates,
    classes, flags, and guide titles. Returns a dict of lists."""
    session = engine.make_session(token)
    horizon = now + timedelta(days=WINDOW_DAYS)
    courses = engine.fetch_courses(session)
    items, syllabus_items, flags, guides = [], [], [], []
    for course in courses:
        cname = course.get("name") or course.get("course_code") or "Canvas"
        cis = engine.fetch_open_assignments(session, course["id"], now, horizon)
        for it in cis:
            it["course"] = cname
        items.extend(cis)
        s_items, s_notes = engine.syllabus_fallback(session, course, now)
        for si in s_items:
            if si["date"] < now or si["date"] > horizon + timedelta(days=1):
                continue
            syllabus_items.append({**si, "course": cname})
        for n in s_notes:
            flags.append(f"{cname}: {n}")
        try:
            import study as study_mod
            for g in study_mod.recent_study_guides(
                    session, course["id"], cname, max_files=1):
                guides.append({
                    "course": cname, "file": g.get("file"),
                    "points": (g.get("points") or [])[:3],
                    "summary": (g.get("summary") or "")[:300],
                })
        except Exception:
            pass
    items = sorted(items, key=lambda it: engine.parse_dt(it["due_at"]))
    events = engine.fetch_calendar_events(session, now, horizon)
    plan = engine.plan_day(items, now)
    return {"items": items, "syllabus": syllabus_items, "flags": flags,
            "guides": guides, "events": events, "plan": plan}


def _fmt_item(it):
    due = engine.parse_dt(it["due_at"])
    return (f"{it.get('course')}: {it.get('name')} — due "
            f"{due.strftime('%a %b %d, %-I:%M %p')} — "
            f"{it.get('points')} pts (from Canvas)")


def _fmt_syllabus(si):
    return (f"{si.get('course')}: {si.get('label')} — "
            f"{si['date'].strftime('%a %b %d')} (from syllabus — confirm)")


def _context_text(data, now):
    lines = [f"Today is {now.strftime('%A, %B %d, %Y')}."]
    if data["items"]:
        lines.append("Open assignments (next 14 days):")
        lines += ["  - " + _fmt_item(it) for it in data["items"][:25]]
    if data["syllabus"]:
        lines.append("Dates from syllabi (unconfirmed):")
        lines += ["  - " + _fmt_syllabus(si) for si in data["syllabus"][:15]]
    if data["events"]:
        lines.append("Classes on the calendar:")
        for ev in data["events"][:15]:
            lines.append(f"  - {ev.get('title')} {ev.get('start_at', '')} "
                         f"{ev.get('location', '')}")
    if data["flags"]:
        lines.append("Warnings:")
        lines += ["  - " + f for f in data["flags"][:10]]
    if data["guides"]:
        lines.append("Study guides (newest slides per course):")
        for g in data["guides"]:
            lines.append(f"  - {g['course']}: {g['file']}")
            if g.get("summary"):
                lines.append(f"    {g['summary']}")
            elif g.get("points"):
                lines.append("    " + "; ".join(g["points"]))
    return "\n".join(lines)[:MAX_CONTEXT_CHARS]


_GRADED_RE = re.compile(
    r"(solve|answer).{0,40}(problem set|homework|quiz|exam|question \d|fill in)"
    r"|fill in the blank|do my (homework|problem set|assignment)"
    r"|what('s| is) the answer to", re.I)


def _rule_answer(data, question, now):
    """Deterministic answers for lookup questions. Returns
    (answer, sources) or None if this isn't a lookup question."""
    q = question.lower().strip()
    today = now.date()
    tomorrow = today + timedelta(days=1)

    def due_on(day):
        return [it for it in data["items"]
                if engine.parse_dt(it["due_at"]).date() == day]

    def due_within(days):
        end = today + timedelta(days=days)
        return [it for it in data["items"]
                if today <= engine.parse_dt(it["due_at"]).date() <= end]

    if _GRADED_RE.search(q):
        guide = data["guides"][0] if data["guides"] else None
        hint = (f" Your {guide['course']} slides ({guide['file']}) cover "
                f"this topic — start there." if guide else "")
        return ("I can't work through graded problems — that's your work "
                f"to do.{hint}", [])

    if "class" in q and ("today" in q or "tomorrow" in q):
        day = today if "today" in q else tomorrow
        evs = [e for e in data["events"]
               if engine.parse_dt(e["start_at"]).date() == day]
        if not evs:
            return (f"No classes on the calendar for "
                    f"{'today' if day == today else 'tomorrow'}.", [])
        lines = [f"{e.get('title')} — "
                 f"{engine.parse_dt(e['start_at']).strftime('%-I:%M %p')} "
                 f"{e.get('location', '')}".strip() for e in evs]
        return (f"{'Today' if day == today else 'Tomorrow'}: " +
                "; ".join(lines) + ".", [])

    if any(w in q for w in ("first", "#1", "number one", "start with",
                            "where do i start", "what should i do")):
        order = (data["plan"] or {}).get("order") or []
        if not order:
            return ("Nothing is due in the next 10 days — you're clear.",
                    [])
        top = order[0]
        src = [_fmt_item(top)]
        why = (f"it's due "
               f"{engine.parse_dt(top['due_at']).strftime('%A %b %d')} and "
               f"worth {top.get('points')} points")
        rest = "; ".join(_fmt_item(it) for it in order[1:3])
        ans = f"First: {top.get('course')} — {top.get('name')}, because {why}."
        if rest:
            ans += f" Then: {rest}."
        return (ans, src)

    if "most points" in q or "biggest" in q or "worth the most" in q:
        if not data["items"]:
            return ("Nothing is due in the next 14 days.", [])
        top = max(data["items"], key=lambda it: it.get("points") or 0)
        return (f"Your biggest item is {_fmt_item(top)}.", [_fmt_item(top)])

    if "due today" in q or "due tonight" in q:
        its = due_on(today)
        if not its:
            return ("Nothing due today.", [])
        return ("Due today: " + "; ".join(_fmt_item(it) for it in its) + ".",
                [_fmt_item(it) for it in its])

    if "due tomorrow" in q:
        its = due_on(tomorrow)
        if not its:
            return ("Nothing due tomorrow.", [])
        return ("Due tomorrow: " + "; ".join(_fmt_item(it) for it in its) + ".",
                [_fmt_item(it) for it in its])

    if "due this week" in q or "what's due" in q or "what is due" in q:
        its = due_within(7)
        if not its:
            return ("Nothing due this week.", [])
        return ("Due this week: " + "; ".join(_fmt_item(it) for it in its) + ".",
                [_fmt_item(it) for it in its])

    m = re.search(r"when is (.+?) (due|happening|on)\b", q)
    if m:
        name = m.group(1).strip()
        hits = [it for it in data["items"]
                if name in (it.get("name") or "").lower()
                or name in (it.get("course") or "").lower()]
        if hits:
            return ("; ".join(_fmt_item(it) for it in hits) + ".",
                    [_fmt_item(it) for it in hits])
        hits = [si for si in data["syllabus"]
                if name in (si.get("label") or "").lower()
                or name in (si.get("course") or "").lower()]
        if hits:
            return ("; ".join(_fmt_syllabus(si) for si in hits) +
                    " — from the syllabus, so confirm it.", [])
        return (f"I don't see anything called '{name}' in your Canvas "
                "or syllabus. Check the course page.", [])
    return None


def answer_question(token, question, now=None):
    """Answer one question from the student's live Canvas data."""
    now = now or datetime.now(LOCAL_TZ)
    question = (question or "").strip()[:500]
    if not question:
        return {"answer": "Ask me something about your week — what's due, "
                          "what to do first, or when something is due.",
                "sources": []}
    data = _load(token, now)
    ruled = _rule_answer(data, question, now)
    if ruled:
        return {"answer": ruled[0], "sources": ruled[1]}
    api_key = get_key()
    if api_key:
        text = gemini_generate(
            api_key, ASK_PROMPT.format(
                rules=RULES, context=_context_text(data, now),
                question=question))
        if text:
            srcs = [_fmt_item(it) for it in data["items"][:5]]
            return {"answer": text.strip(), "sources": srcs}
    # No key, or the call failed: a true list beats a guessed answer.
    its = [it for it in data["items"]
           if engine.parse_dt(it["due_at"]).date()
           <= (now.date() + timedelta(days=10))][:8]
    if its:
        return {"answer": ("Here's what's coming up in the next 10 days: " +
                           "; ".join(_fmt_item(it) for it in its) + "."),
                "sources": [_fmt_item(it) for it in its]}
    return {"answer": "Nothing is due in the next 10 days — you're clear.",
            "sources": []}


def answer_demo_question(question, now=None):
    """Same Q&A, answered from the sample Fall 2026 data (no sign-in)."""
    import sys as _sys
    from pathlib import Path as _Path
    _sys.path.insert(0, str(_Path(__file__).parent.parent))
    from briefing import DEMO_ITEMS, DEMO_NOW
    now = now or DEMO_NOW
    items = [{**it, "kind": "assignment", "source": "canvas",
              "course": it.get("course", "ECON")}
             for it in DEMO_ITEMS]
    items = sorted(items, key=lambda it: engine.parse_dt(it["due_at"]))
    data = {"items": items, "syllabus": [], "flags": [],
            "guides": [], "events": [], "plan": engine.plan_day(items, now)}
    ruled = _rule_answer(data, (question or "").strip(), now)
    if ruled:
        return {"answer": ruled[0], "sources": ruled[1]}
    return {"answer": ("Try asking what's due this week, or what to do "
                       "first — those run on the sample data. Your own "
                       "questions need a sign-in, so I can read your "
                       "Canvas."),
            "sources": []}
