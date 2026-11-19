"""Engine rules (v11). These pin down agent-rules.md in code:

- #1 is earliest due, ties by most points — never "what matters".
- Syllabus dates are labeled "from your syllabus — confirm".
- Exam sitting times are never guessed; a missing one is a flag.
- Bare calendar dates with no deadline language are ignored.
"""
from datetime import datetime, timedelta

from zoneinfo import ZoneInfo

import engine

LOCAL_TZ = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 17, 8, 30, tzinfo=LOCAL_TZ)  # Tue Nov 17, 2026


def _item(name, due, points, course="ECON381", kind="assignment"):
    return {"name": name, "due_at": due, "points": points,
            "course": course, "kind": kind}


def test_pick_number_one_earliest_due_wins():
    items = [
        _item("Problem Set #2", "2026-11-19T17:00:00Z", 100),
        _item("Fill-in #24", "2026-11-17T17:00:00Z", 1),
    ]
    assert engine.pick_number_one(items)["name"] == "Fill-in #24"


def test_pick_number_one_tie_goes_to_most_points():
    items = [
        _item("Quiz", "2026-11-18T12:00:00Z", 5),
        _item("Problem Set", "2026-11-18T12:00:00Z", 20),
    ]
    assert engine.pick_number_one(items)["name"] == "Problem Set"


def test_fmt_day():
    assert engine.fmt_day(NOW, NOW) == "Today"
    assert engine.fmt_day(NOW + timedelta(days=1), NOW) == "Tomorrow"
    assert engine.fmt_day(NOW + timedelta(days=3), NOW) == "Fri Nov 20"


def test_parse_dt():
    dt = engine.parse_dt("2026-11-19T17:00:00Z")
    assert dt.hour == 9  # 17:00 UTC == 09:00 PST
    assert dt.tzinfo is not None
    assert engine.parse_dt("") is None
    assert engine.parse_dt(None) is None


def test_strip_html():
    assert engine.strip_html("<p>Hello <b>World</b></p>").strip() == \
        "Hello World"
    assert "<" not in engine.strip_html("<p>x</p>")


def test_normalize_date_rejects_impossible_dates():
    assert engine._normalize_date(2, 30, None, NOW) is None


def test_normalize_date_rolls_long_past_dates_to_next_year():
    dt = engine._normalize_date(1, 5, None,
                                datetime(2026, 12, 15, tzinfo=LOCAL_TZ))
    assert dt.year == 2027 and dt.month == 1 and dt.day == 5


def test_extract_dated_items_labels_and_dedupes():
    # Sentences are spaced so the +10-char tail after each date cannot
    # catch the next item's wording (see _label_for's nearest-wins rule).
    text = ("Problem Set #2 due Nov 17. The course meets on Tuesdays "
            "and Thursdays at 12:30 PM in LSS 246. Midterm Exam — Nov 19. "
            "Midterm Exam — Nov 19.")
    found = engine.extract_dated_items(text, "syllabus_body", NOW)
    assert {(f["label"], f["date"].day) for f in found} == {
        ("Exam", 19), ("Problem Set", 17)}
    assert all(f["source"] == "syllabus_body" for f in found)


def test_extract_dated_items_ignores_bare_calendar_noise():
    text = "Week 12: Nov 16 – Nov 20. Office hours Nov 18."
    assert engine.extract_dated_items(text, "syllabus_body", NOW) == []


def test_extract_dated_items_mdy_format():
    found = engine.extract_dated_items(
        "Problem Set #2 is due 11/17", "syllabus_body", NOW)
    assert len(found) == 1
    assert found[0]["label"] == "Problem Set"
    assert (found[0]["date"].month, found[0]["date"].day) == (11, 17)


def test_format_briefing_empty():
    out = engine.format_briefing([], [], [], NOW, 10)
    assert "Nothing due in the next 10 days" in out["text"]
    assert out["push"] == "Canvas Pulse: nothing due — you're clear."
    assert out["items"] == []


def test_format_briefing_number_one_and_syllabus_label():
    items = [
        _item("Problem Set #2", "2026-11-17T17:00:00Z", 20),
        _item("Research Paper", "2026-11-19T23:59:00Z", 100,
              course="ECON441"),
    ]
    syllabus = [{"label": "Exam", "date": datetime(2026, 11, 19, 12, 30,
                                                   tzinfo=LOCAL_TZ),
                 "context": "Exam 2 Nov 19", "source": "syllabus_body",
                 "course": "ECON441"}]
    out = engine.format_briefing(items, syllabus, [], NOW, 10)
    assert "#1 UP NEXT: ECON381 — Problem Set #2" in out["text"]
    assert ("Dates Canvas doesn't list (from your syllabus — confirm):"
            in out["text"])
    assert "ECON441 — Exam" in out["text"]
    assert out["push"].startswith(
        "Canvas Pulse: 2 due in 10d. #1: ECON381 Problem Set #2")


def test_format_briefing_flags_are_shown_not_hidden():
    flag = ("ECON441 — Exam 2: Canvas lists only a 5:00 PM due time, "
            "no sitting time. Ask the professor.")
    out = engine.format_briefing([], [], [flag], NOW, 10)
    assert "Flags:" in out["text"]
    assert flag in out["text"]
    assert "5:00 PM" in out["text"]


def test_plan_day_orders_earliest_first_and_flags_crunch():
    day = "2026-11-17T17:00:00Z"
    items = [
        _item("Fill-in #24", day, 0.5),
        _item("Problem Set #2", day, 20),
        _item("ECON360 Project", day, 100, course="ECON360",
              kind="assignment"),
    ]
    plan = engine.plan_day(items, NOW)
    # Same due time: ties break by most points, so the project leads.
    assert [it["name"] for it in plan["order"]] == [
        "ECON360 Project", "Problem Set #2", "Fill-in #24"]
    assert len(plan["crunch"]) == 1
    crunch = plan["crunch"][0]
    assert crunch["count"] == 3 and crunch["points"] == 120.5
    # Biggest real work gets the early-start nudge, never the 0.5-pt
    # fill-in.
    assert "ECON360 Project" in (crunch["nudge"] or "")
    assert "Fill-in" not in (crunch["nudge"] or "")


def test_plan_day_no_crunch_on_light_day():
    items = [_item("Fill-in #24", "2026-11-17T17:00:00Z", 0.5)]
    assert engine.plan_day(items, NOW)["crunch"] == []
