"""Paid tier — AI through the files. SHIPPED DORMANT.

Free tells you what's due. Paid teaches you what's in the slides:
full slide ingestion per course, slide-grounded Q&A with citations,
practice questions from your decks, and what's-new across weeks.

Nothing in this module runs until features.has_feature(user, name)
is True, which needs PREMIUM_ENABLED=1 AND plan='paid' (see
features.py). The pipeline functions below are the build list for
Gate 2 — they deliberately refuse to run until the tier is on, so
the paid code can ship now without ever firing.

Cost note: summaries are cached per (course_id, file_id, file
version) in db.summaries, so the AI calls scale with NEW FILES, not
users. One summary serves every student in the course.
"""
import features

FEATURES = {
    "slide_ai": {
        "title": "AI through all your slides",
        "blurb": "Every deck in every course, read and summarized — not "
                 "just the newest one.",
    },
    "ask_slides": {
        "title": "Ask about the slides",
        "blurb": "Concept questions answered from your actual decks, "
                 "with slide and page citations.",
    },
    "practice": {
        "title": "Practice questions",
        "blurb": "Questions generated from your slides, so you can test "
                 "yourself before the real thing. Practice from your "
                 "slides — never a prediction of what's on the exam.",
    },
    "whats_new": {
        "title": "What's new in your courses",
        "blurb": "What this week's decks added, and how topics connect "
                 "across weeks.",
    },
}


def locked_card_html():
    """The upsell card free users see on their briefing. Plain copy,
    no exam promises, no dark patterns — one link to /upgrade."""
    items = "".join(
        f"<li><b>{f['title']}</b> — {f['blurb']}</li>"
        for f in FEATURES.values())
    return (
        "<h2>Go deeper — paid tier</h2>"
        "<p class='note'>Free tells you what's due. Paid teaches you "
        "what's in the slides.</p>"
        f"<ul>{items}</ul>"
        f"<p><b>{features.PRICE}</b> when it launches. "
        "<a href='/upgrade'>Join the waitlist →</a></p>")


def _locked(name):
    raise RuntimeError(
        f"Premium feature '{name}' is off — flip PREMIUM_ENABLED at "
        "Gate 2 and set the user's plan to 'paid'.")


def ingest_course_files(session, course_id, course_name):
    """Gate 2: read EVERY file in a course into the per-course
    knowledge base (summaries cached per file version)."""
    _locked("slide_ai")


def answer_from_slides(user, question):
    """Gate 2: concept Q&A grounded in the student's slide summaries,
    with slide/page citations. Planning/date questions stay free
    (see ask.py) — this is for the content itself."""
    _locked("ask_slides")


def practice_questions(user, course_id):
    """Gate 2: practice questions generated from one course's slide
    summaries. Study aid only — never exam predictions."""
    _locked("practice")
