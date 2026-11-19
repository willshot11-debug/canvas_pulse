"""ask.py Q&A (v11). Rule lookups are deterministic; graded work is
always declined; nothing is ever predicted about an exam.
"""
from datetime import datetime

from zoneinfo import ZoneInfo

import ask
import engine
from briefing import DEMO_ITEMS, DEMO_NOW

LOCAL_TZ = ZoneInfo("America/Los_Angeles")


def _demo_data(now=None):
    now = now or DEMO_NOW
    items = [{**it, "kind": "assignment", "source": "canvas",
              "course": it.get("course", "ECON")} for it in DEMO_ITEMS]
    items = sorted(items, key=lambda it: engine.parse_dt(it["due_at"]))
    return {"items": items, "syllabus": [], "flags": [], "guides": [],
            "events": [], "plan": engine.plan_day(items, now)}


def test_graded_work_is_declined_with_a_slide_pointer():
    answer, _ = ask._rule_answer(
        _demo_data(), "Solve problem set 2 question 3", DEMO_NOW)
    assert answer.startswith("I can't work through graded problems")


def test_graded_work_declined_for_fill_in_the_blank():
    answer, _ = ask._rule_answer(
        _demo_data(), "Fill in the blank for lecture 24", DEMO_NOW)
    assert "I can't work through graded problems" in answer


def test_what_first_names_the_number_one_item():
    result = ask.answer_demo_question("What should I do first today?")
    assert result["answer"].startswith("First: ")
    assert result["sources"], "rule answers cite their source item"


def test_whats_due_this_week_lists_real_items():
    result = ask.answer_demo_question("What's due this week?")
    assert "Due this week:" in result["answer"]
    assert "ECON" in result["answer"]


def test_when_is_x_due_names_the_item():
    first = sorted(DEMO_ITEMS, key=lambda it: it["due_at"])[0]
    result = ask.answer_demo_question(
        f"When is {first['name']} due?")
    assert first["name"] in result["answer"]


def test_unknown_item_says_so_plainly():
    result = ask.answer_demo_question("When is the underwater basket "
                                      "weaving final due?")
    assert "I don't see anything called" in result["answer"]


def test_exam_prediction_question_gets_no_prediction():
    result = ask.answer_demo_question("What will be on the exam?")
    # Falls through to the honest fallback: no invented exam content.
    assert "Try asking what's due this week" in result["answer"]
    assert "will be on" not in result["answer"]


def test_empty_question_prompts_for_a_real_one():
    # The demo path has no live-data prompt; it falls back to the
    # honest pointer toward questions the sample data can answer.
    result = ask.answer_demo_question("   ")
    assert "Try asking what's due this week" in result["answer"]


def test_first_with_nothing_due_says_clear():
    data = {"items": [], "syllabus": [], "flags": [], "guides": [],
            "events": [], "plan": {"order": []}}
    answer, _ = ask._rule_answer(
        data, "What should I do first today?",
        datetime(2026, 11, 17, 8, 30, tzinfo=LOCAL_TZ))
    assert "Nothing is due" in answer
