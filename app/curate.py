"""AI curation of the morning report — words, never facts.

The division of labor (from the product critique):
  - The RULES ENGINE (engine.py) supplies every fact: what is due,
    when, how many points, which course, what the syllabus says, what
    is flagged. Facts are verified against Canvas/syllabus, never
    invented.
  - GEMINI only writes the plan in plain language around those facts:
    why #1 is #1 (due date + points — and it says that's the basis),
    what to do first today, what can wait. It receives the facts as
    input and is forbidden from adding any.
  - No key / cap / error -> returns None and the rule-based plan
    (already in the report) stands. The report never breaks.

Cache: one curated plan per (user, day), stored in db.curated — the
morning cron and the page share it, so the student sees the same plan
all day and the key is called once.
"""
import os
from pathlib import Path

from db import get_curated as db_get_curated
from db import save_curated as db_save_curated
from summarize import MODEL, daily_cap, gemini_generate, get_key
from summarize import count_summaries_today

RULES = (Path(__file__).with_name("agent-rules.md").read_text())

CURATE_PROMPT = """You are the morning curator for Canvas Pulse, a briefing
app for one undergraduate. Below are the VERIFIED FACTS for today, from
the student's own Canvas and syllabus. Write the "Your plan" section.

{rules}

VERIFIED FACTS (use only these — do not add dates, assignments, rooms,
or point values):
{ facts }

Write 3-6 short sentences, plain English:
- Start with the #1 task and say WHY it is #1 — only because of its due
  date and point value, and say that plainly ("first because it's due
  Thursday and worth 100 points").
- Then the order for the rest of today, in one breath.
- One line on what can wait until tomorrow.
- End with at most one short encouraging line. No hype, no "you've got
  this" filler.
- If a flag says a date is unconfirmed or a sitting time is missing,
  repeat that warning in your own words — never smooth it over.
- Keep it under 150 words.
"""


def _facts_block(report, today_str):
    lines = [f"Today: {today_str}"]
    plan = report.get("plan") or {}
    order = plan.get("order") or []
    if order:
        lines.append("Rule-based order (earliest due, ties by points):")
        for it in order:
            lines.append(
                f"  - {it.get('course')}: {it.get('name')} — due "
                f"{it.get('due_at')} — {it.get('points')} pts "
                f"(source: {it.get('source', 'canvas')})")
    if plan.get("crunch"):
        lines.append("Crunch day: 3+ items or 100+ points land today.")
    events = report.get("events") or []
    if events:
        lines.append("Classes today:")
        for ev in events:
            lines.append(
                f"  - {ev.get('title')} {ev.get('start_at', '')} "
                f"{ev.get('location', '')}")
    syllabus = report.get("syllabus_items") or []
    if syllabus:
        lines.append("Dates from the syllabus (UNCONFIRMED — label them so):")
        for si in syllabus:
            lines.append(
                f"  - {si.get('course')}: {si.get('label')} — "
                f"{si.get('date')} (from syllabus — confirm)")
    flags = report.get("flags") or []
    if flags:
        lines.append("Open warnings (repeat these, do not hide them):")
        for f in flags:
            lines.append(f"  - {f}")
    items = report.get("items") or []
    extra = [it for it in items
             if it not in order][:6]
    if extra:
        lines.append("Also in the next 10 days:")
        for it in extra:
            lines.append(
                f"  - {it.get('course')}: {it.get('name')} — due "
                f"{it.get('due_at')} — {it.get('points')} pts")
    guides = report.get("guides") or []
    if guides:
        lines.append("Study material (newest slides per course):")
        for g in guides:
            lines.append(f"  - {g.get('course')}: {g.get('file')}")
            if g.get("summary"):
                lines.append(f"    Summary: {g['summary'][:400]}")
            elif g.get("points"):
                lines.append("    Key points: " + "; ".join(g["points"][:3]))
    return "\n".join(lines)


def curate_morning_report(user_id, report, today_str):
    """Return the curated plan text for (user, day), cached. None if
    no Gemini key, cap reached, or the call fails — the caller falls
    back to the rule-based plan already in the report."""
    cached = db_get_curated(user_id, today_str)
    if cached:
        return cached
    api_key = get_key()
    if not api_key:
        return None
    if count_summaries_today() >= daily_cap():
        return None
    facts = _facts_block(report, today_str)
    text = gemini_generate(
        api_key, CURATE_PROMPT.format(rules=RULES, facts=facts))
    if not text:
        return None
    text = text.strip()
    db_save_curated(user_id, today_str, text, MODEL)
    return text
