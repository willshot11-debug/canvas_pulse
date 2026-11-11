"""Gemini slide summaries — ONE server-side free key, cache-first.

Why one key, not one per user:
  - Gemini's free tier (2.5 Flash, ~1,000-1,500 requests/day, no card,
    no expiry) is per Google Cloud project. Creating accounts/keys per
    user to multiply free quota is quota circumvention and gets keys
    banned. One key, used honestly, is the legitimate path.
  - The cache makes one key enough: a summary is computed once per
    (course_id, file_id, file version) and served to every student in
    that course. LLM calls scale with NEW FILES, not users. 100 courses
    x 2 new decks/week = ~200 calls/week — a fraction of the free tier.

Privacy note: Google may use free-tier data to improve its models.
Course slides are generally fine for this, but say so on the privacy
page and never send anything sensitive (grades, names, IDs) to Gemini.

Behavior:
  - No GEMINI_API_KEY set -> returns None; the extractive study guide
    (study.py) is the fallback, so the report never breaks.
  - Cache hit -> returns the stored summary, $0, no API call.
  - Daily cap (GEMINI_DAILY_CAP, default 1000) -> stops calling before
    the free tier does; fallback takes over.
  - Any API error (bad key, 429, timeout) -> logs nothing sensitive,
    returns None; the report degrades gracefully to key points.

Setup (2 minutes, free): aistudio.google.com -> Get API key -> set
GEMINI_API_KEY in the environment. No billing, no card.
"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from db import get_summary as db_get_summary
from db import save_summary as db_save_summary
from db import count_summaries_today

MODEL = "gemini-2.5-flash"
API_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
LOCAL_TZ = ZoneInfo("America/Los_Angeles")
DEFAULT_DAILY_CAP = 1000
MAX_TEXT_CHARS = 12000

SUMMARY_PROMPT = """You are turning a professor's lecture slides into a plain-English study sheet for an undergraduate.

Rules:
- Only use what is in the slides. Never invent a definition, number, or example.
- Lead with the 3-5 ideas that matter most, in plain English.
- Name formulas exactly as written, with what each symbol means.
- End with one line: "Check the deck for:" + the slide/page numbers behind the trickiest claim.
- Keep it under 250 words. No hype, no motivational filler.

Slides:
{text}
"""


def get_key():
    return os.environ.get("GEMINI_API_KEY")


def daily_cap():
    try:
        return int(os.environ.get("GEMINI_DAILY_CAP", DEFAULT_DAILY_CAP))
    except ValueError:
        return DEFAULT_DAILY_CAP


def _call_gemini(api_key, text):
    """One REST call with the slide-summary prompt. Returns text or None."""
    return gemini_generate(
        api_key, SUMMARY_PROMPT.format(text=text[:MAX_TEXT_CHARS]))


def gemini_generate(api_key, prompt, timeout=60):
    """Generic one-shot Gemini call. Returns the response text, or None
    on any failure (bad key, 429, timeout, empty reply). Never raises,
    never logs the prompt — callers must not put tokens, names, emails,
    or IDs in the prompt (see agent-rules.md rule 6)."""
    try:
        resp = requests.post(
            API_URL,
            params={"key": api_key},
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts") or []
        text_out = "".join(p.get("text", "") for p in parts).strip()
        return text_out or None
    except requests.RequestException:
        return None


def summarize_file(course_id, file_id, updated_at, full_text):
    """Cache-first summary for one course file.

    Returns the summary string, or None (caller falls back to the
    extractive key points). Never raises.
    """
    if not full_text or not full_text.strip():
        return None
    cached = db_get_summary(course_id, file_id, updated_at)
    if cached:
        return cached
    api_key = get_key()
    if not api_key:
        return None
    if count_summaries_today() >= daily_cap():
        return None
    summary = _call_gemini(api_key, full_text)
    if summary:
        db_save_summary(course_id, file_id, updated_at, summary, MODEL)
    return summary
