"""Eval suite for the Canvas Pulse briefing engine (v20).

Golden-dataset evaluation: synthetic Canvas states in
``app/tests/evals/*.json`` are fed through the REAL engine
(``pick_number_one`` / ``plan_day`` / ``format_briefing`` /
``build_user_briefing`` / ``fetch_open_assignments``) and asserted
against the expected #1 pick, ordering, crunch warnings, and flags.

Why this exists: the briefing rules are the product (agent-rules.md) —
a wrong #1 or a missed crunch day costs a grade. The eval suite pins
the tricky behavior (same-day clusters, tie-breaks, crunch
thresholds, the exam sitting-time flag) so a future engine change
that alters any of them fails loudly instead of silently shipping.

The engine is NEVER changed to make an eval pass. If a case fails
and the engine is behaving per agent-rules.md, the case is wrong and
gets fixed here. If the engine is genuinely wrong, the fix is a
separate, reviewed change — recorded in evals/README.md.

Run: ``cd app && .venv/bin/python -m pytest tests/test_eval_suite.py -q``
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import engine

EVALS_DIR = Path(__file__).resolve().parent / "evals"


def _load(name):
    with open(EVALS_DIR / name) as f:
        return json.load(f)["cases"]


GOLDEN_CASES = _load("golden_cases.json")
FETCH_CASES = _load("fetch_cases.json")
E2E_CASES = _load("e2e_cases.json")


def _dt(value):
    return datetime.fromisoformat(value)


def _item(raw):
    return {"name": raw["name"], "course": raw.get("course"),
            "due_at": raw["due_at"], "points": raw.get("points"),
            "kind": raw.get("kind", "assignment")}


def _check_crunch(actual, expected):
    assert len(actual) == len(expected), (
        f"crunch days: got {[str(c['date']) for c in actual]}, "
        f"expected {[e['date'] for e in expected]}")
    for act, exp in zip(actual, expected):
        assert str(act["date"]) == exp["date"]
        assert act["count"] == exp["count"], exp["date"]
        assert abs(act["points"] - exp["points"]) < 1e-9, exp["date"]
        assert act["biggest"]["name"] == exp["biggest"], exp["date"]
        if "nudge_contains" in exp:
            assert act["nudge"] is not None, exp["date"]
            assert exp["nudge_contains"] in act["nudge"], exp["date"]
        else:
            assert act["nudge"] is None, exp["date"]


# ------------------------------------------------------------ golden cases

@pytest.mark.parametrize(
    "case", GOLDEN_CASES, ids=[c["id"] for c in GOLDEN_CASES])
def test_golden_case(case):
    now = _dt(case["now"])
    window = case["window_days"]
    items = [_item(raw) for raw in case["items"]]
    expected = case["expected"]

    if items:
        assert engine.pick_number_one(items)["name"] == expected["number_one"]
    else:
        assert expected["number_one"] is None

    plan = engine.plan_day(items, now)
    assert [it["name"] for it in plan["order"]] == expected["order"]
    assert sorted(it["name"] for it in plan["today"]) == sorted(expected["today"])
    _check_crunch(plan["crunch"], expected["crunch"])

    syllabus = []
    for raw in case.get("syllabus_items", []):
        syllabus.append({**raw, "date": _dt(raw["date"])})
    out = engine.format_briefing(items, syllabus, [], now, window)
    for fragment in expected.get("briefing_contains", []):
        assert fragment in out["text"], fragment
    for fragment in expected.get("push_contains", []):
        assert fragment in out["push"], fragment


# ------------------------------------------------------------ fetch cases

class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.links = {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class _FakeSession:
    """Stand-in for requests.Session: returns canned Canvas JSON."""

    def __init__(self, assignments):
        self._assignments = assignments

    def get(self, url, params=None, timeout=None):
        return _FakeResponse(self._assignments)


@pytest.mark.parametrize(
    "case", FETCH_CASES, ids=[c["id"] for c in FETCH_CASES])
def test_fetch_filters(case):
    now = _dt(case["now"])
    horizon = now + timedelta(days=case["window_days"])
    session = _FakeSession(case["assignments"])
    kept = engine.fetch_open_assignments(
        session, case["course_id"], now, horizon)
    assert [it["name"] for it in kept] == case["expected"]["kept"]
    for it in kept:
        assert it["source"] == case["expected"]["source"]
        assert it["kind"] == case["expected"]["kinds"][it["name"]]
        assert it["course"] is None  # filled in by the caller


# ------------------------------------------------------------ end-to-end

@pytest.mark.parametrize(
    "case", E2E_CASES, ids=[c["id"] for c in E2E_CASES])
def test_e2e_case(case, monkeypatch):
    now = _dt(case["now"])
    by_course = {int(k): [_item({**raw, "course": None}) for raw in v]
                 for k, v in case["assignments"].items()}

    monkeypatch.setattr(engine, "fetch_courses",
                        lambda session: case["courses"])
    monkeypatch.setattr(
        engine, "fetch_open_assignments",
        lambda session, course_id, now_, horizon: list(by_course[course_id]))
    monkeypatch.setattr(engine, "syllabus_fallback",
                        lambda session, course, now_: ([], []))

    out = engine.build_user_briefing(
        "dummy-token", window_days=case["window_days"], now=now)
    assert [it["name"] for it in out["items"]] == case["expected"]["items"]
    for fragment in case["expected"]["text_contains"]:
        assert fragment in out["text"], fragment
    for fragment in case["expected"]["push_contains"]:
        assert fragment in out["push"], fragment


# ------------------------------------------------------------ dataset guard

def test_golden_dataset_is_valid():
    seen = set()
    for case in GOLDEN_CASES + FETCH_CASES + E2E_CASES:
        assert case["id"] not in seen, f"duplicate case id: {case['id']}"
        seen.add(case["id"])
        assert case["name"] and case["description"]
        for raw in case.get("items", []):
            assert raw["name"] and raw["due_at"]
            _dt(raw["due_at"])  # must parse
