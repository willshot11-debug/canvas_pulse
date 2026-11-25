"""Tests for curate.py — the Gemini morning-plan curation (v15).

Curate is the words-only layer: the rules engine (engine.py) supplies
every fact and Gemini only writes the plan in plain language around
them. Until v15 it had zero coverage — a regression in the facts
block, the cache, or the cap would have silently sent wrong facts to
the LLM, burned free-tier calls, or dropped the section. These tests
pin the facts rendering and the cache-first flow with a stubbed
Gemini call — no network, no Gemini key, no Canvas calls.
"""
import curate
from db import get_curated


# ---------------------------------------------------------------- helpers

def _order_item(course="ECON381", name="Problem Set #2",
                due="2026-11-17T17:00:00-08:00", points=20, source=None):
    item = {"course": course, "name": name, "due_at": due,
            "points": points}
    if source is not None:
        item["source"] = source
    return item


def _report(**overrides):
    report = {
        "plan": {"order": [_order_item()], "crunch": False},
        "events": [],
        "syllabus_items": [],
        "flags": [],
        "items": [_order_item()],
        "guides": [],
    }
    report.update(overrides)
    return report


def _set_key(monkeypatch, value="test-key"):
    monkeypatch.setattr(curate, "get_key", lambda: value)


def _stub_gemini(monkeypatch, reply="Start ECON381 Problem Set #2 first."):
    calls = {}

    def fake(api_key, prompt):
        calls["api_key"] = api_key
        calls["prompt"] = prompt
        calls["n"] = calls.get("n", 0) + 1
        return reply

    monkeypatch.setattr(curate, "gemini_generate", fake)
    return calls


# ------------------------------------------------------------ _facts_block

def test_facts_block_empty_report_is_just_today():
    block = curate._facts_block(_report(plan={}, items=[]), "2026-11-23")
    assert block == "Today: 2026-11-23"


def test_facts_block_order_item_rendered_with_source_default():
    block = curate._facts_block(_report(), "2026-11-23")
    assert "Rule-based order (earliest due, ties by points):" in block
    assert "ECON381: Problem Set #2 — due 2026-11-17T17:00:00-08:00" in block
    assert "20 pts (source: canvas)" in block


def test_facts_block_order_item_keeps_explicit_source():
    item = _order_item(source="syllabus")
    block = curate._facts_block(
        _report(plan={"order": [item]}, items=[item]), "2026-11-23")
    assert "(source: syllabus)" in block


def test_facts_block_crunch_line_only_when_crunch():
    assert "Crunch day" in curate._facts_block(
        _report(plan={"order": [_order_item()], "crunch": True}),
        "2026-11-23")
    assert "Crunch day" not in curate._facts_block(_report(), "2026-11-23")


def test_facts_block_events_rendered():
    block = curate._facts_block(_report(events=[
        {"title": "ECON381", "start_at": "14:00", "location": "HT 183"}]),
        "2026-11-23")
    assert "Classes today:" in block
    assert "ECON381 14:00 HT 183" in block


def test_facts_block_syllabus_items_labeled_unconfirmed():
    block = curate._facts_block(_report(syllabus_items=[
        {"course": "ECON330", "label": "Final project",
         "date": "2026-11-23"}]), "2026-11-23")
    assert "Dates from the syllabus (UNCONFIRMED — label them so):" in block
    assert "ECON330: Final project — 2026-11-23 (from syllabus — confirm)" in block


def test_facts_block_flags_rendered_as_warnings():
    block = curate._facts_block(_report(flags=[
        "Canvas lists only a 5:00 PM due time, no sitting time."]),
        "2026-11-23")
    assert "Open warnings (repeat these, do not hide them):" in block
    assert "no sitting time" in block


def test_facts_block_extra_items_capped_at_six():
    order = [_order_item()]
    extras = [_order_item(course=f"C{i}", name=f"Task {i}",
                          due=f"2026-11-{18 + i}T12:00:00-08:00", points=i)
              for i in range(7)]
    block = curate._facts_block(
        _report(plan={"order": order}, items=order + extras), "2026-11-23")
    assert "Also in the next 10 days:" in block
    assert "Task 0" in block and "Task 5" in block
    assert "Task 6" not in block  # 7th extra is cut off


def test_facts_block_guide_summary_truncated_to_400():
    block = curate._facts_block(_report(guides=[
        {"course": "ECON441", "file": "L26.pdf", "summary": "S" * 500}]),
        "2026-11-23")
    assert "Study material (newest slides per course):" in block
    assert "ECON441: L26.pdf" in block
    assert "S" * 400 in block
    assert "S" * 401 not in block


def test_facts_block_guide_points_joined_first_three():
    block = curate._facts_block(_report(guides=[
        {"course": "ECON381", "file": "L26.pdf",
         "points": ["a", "b", "c", "d"]}]), "2026-11-23")
    assert "Key points: a; b; c" in block
    assert "; d" not in block


# --------------------------------------------------- curate_morning_report

def test_cache_hit_returns_cached_without_api_call(monkeypatch, user):
    from db import save_curated

    save_curated(user, "2026-11-23", "Cached plan.", "gemini-2.5-flash")
    calls = _stub_gemini(monkeypatch)
    out = curate.curate_morning_report(user, _report(), "2026-11-23")
    assert out == "Cached plan."
    assert "n" not in calls


def test_no_key_returns_none_without_api_call(monkeypatch, user):
    monkeypatch.setattr(curate, "get_key", lambda: None)
    calls = _stub_gemini(monkeypatch)
    assert curate.curate_morning_report(user, _report(), "2026-11-23") is None
    assert "n" not in calls
    assert get_curated(user, "2026-11-23") is None


def test_cap_reached_returns_none_without_api_call(monkeypatch, user):
    _set_key(monkeypatch)
    monkeypatch.delenv("GEMINI_DAILY_CAP", raising=False)
    monkeypatch.setattr(curate, "count_summaries_today", lambda: 1000)
    calls = _stub_gemini(monkeypatch)
    assert curate.curate_morning_report(user, _report(), "2026-11-23") is None
    assert "n" not in calls


def test_success_returns_stripped_text_and_saves_it(monkeypatch, user):
    _set_key(monkeypatch)
    calls = _stub_gemini(monkeypatch, "  Start ECON381 first.  ")
    out = curate.curate_morning_report(user, _report(), "2026-11-23")
    assert out == "Start ECON381 first."
    assert calls["n"] == 1
    assert calls["api_key"] == "test-key"
    assert get_curated(user, "2026-11-23") == "Start ECON381 first."


def test_success_prompt_carries_facts_and_rules_not_identity(
        monkeypatch, user):
    _set_key(monkeypatch)
    calls = _stub_gemini(monkeypatch)
    curate.curate_morning_report(user, _report(), "2026-11-23")
    prompt = calls["prompt"]
    assert "VERIFIED FACTS" in prompt
    assert "ECON381" in prompt and "Problem Set #2" in prompt
    assert "2026-11-17" in prompt
    # The agent rules ride along so Gemini writes words, never facts.
    assert "Facts come only from Canvas" in prompt
    assert "first because it's due" in prompt
    # Rule 6: no names, emails, or IDs go to the AI provider.
    assert "test@sdsu.edu" not in prompt
    assert "dummy-token" not in prompt


def test_api_failure_returns_none_and_saves_nothing(monkeypatch, user):
    _set_key(monkeypatch)
    monkeypatch.setattr(curate, "gemini_generate", lambda *a: None)
    assert curate.curate_morning_report(user, _report(), "2026-11-23") is None
    assert get_curated(user, "2026-11-23") is None


def test_second_call_same_day_uses_cache(monkeypatch, user):
    _set_key(monkeypatch)
    calls = _stub_gemini(monkeypatch)
    first = curate.curate_morning_report(user, _report(), "2026-11-23")
    second = curate.curate_morning_report(user, _report(), "2026-11-23")
    assert first == second == "Start ECON381 Problem Set #2 first."
    assert calls["n"] == 1  # one Gemini call per (user, day)
