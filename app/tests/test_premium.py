"""Premium gating tests (v19).

Covers app/features.py (the paid-tier kill switch + plan helpers) and
app/premium.py (the dormant paid pipeline + locked preview card), plus
the /upgrade waitlist page and the locked card on /briefing, through
the real app. Tests only: features.py and premium.py are untouched,
so no behavior changes — and no pricing, gate, or briefing-engine
rule is changed either.

Note on the kill switch: features.PREMIUM_ENABLED is read from the
environment at import time and defaults to off. Tests flip it with
monkeypatch (restored after each test); the suite never enables the
paid tier for real.
"""
import pytest

import db
import features
import premium

PAID_USER = {"plan": "paid"}
FREE_USER = {"plan": "free"}


# ---------------------------------------------------------------- features
@pytest.mark.parametrize("user,expected", [
    (None, "free"),                 # no user at all
    ({}, "free"),                   # user row with no plan set
    ({"plan": ""}, "free"),         # empty plan string
    ({"plan": "free"}, "free"),
    ({"plan": "paid"}, "paid"),
])
def test_plan_of_defaults_to_free(user, expected):
    assert features.plan_of(user) == expected


@pytest.mark.parametrize("user,expected", [
    (PAID_USER, True),
    (FREE_USER, False),
    (None, False),
    ({}, False),
])
def test_is_paid(user, expected):
    assert features.is_paid(user) is expected


def test_paid_features_are_the_four_dormant_names():
    assert features.PAID_FEATURES == {
        "slide_ai", "ask_slides", "practice", "whats_new"}


def test_price_is_fifteen_per_semester():
    assert features.PRICE == "$15/semester"


@pytest.mark.parametrize("name", sorted(features.PAID_FEATURES))
def test_has_feature_on_only_when_switch_on_and_user_pays(
        monkeypatch, name):
    """All three legs of the gate: unknown names never pass, and a
    known name needs BOTH the kill switch on AND a paid plan."""
    assert features.has_feature(PAID_USER, "not_a_feature") is False
    monkeypatch.setattr(features, "PREMIUM_ENABLED", False)
    assert features.has_feature(PAID_USER, name) is False
    monkeypatch.setattr(features, "PREMIUM_ENABLED", True)
    assert features.has_feature(FREE_USER, name) is False
    assert features.has_feature(None, name) is False
    assert features.has_feature(PAID_USER, name) is True


def test_has_feature_unknown_name_false_even_with_switch_on(
        monkeypatch):
    monkeypatch.setattr(features, "PREMIUM_ENABLED", True)
    assert features.has_feature(PAID_USER, "slide_ai_plus") is False
    assert features.has_feature(PAID_USER, "") is False


# ---------------------------------------------------------------- premium
def test_features_catalog_has_four_entries_with_copy():
    assert set(premium.FEATURES) == features.PAID_FEATURES
    for name, f in premium.FEATURES.items():
        assert f["title"] and isinstance(f["title"], str)
        assert f["blurb"] and isinstance(f["blurb"], str)


def test_locked_card_lists_every_feature_and_the_price():
    html = premium.locked_card_html()
    for f in premium.FEATURES.values():
        assert f["title"] in html
    assert features.PRICE in html
    assert "href='/upgrade'" in html
    assert "Go deeper" in html


def test_locked_card_makes_no_exam_promise():
    """The upsell copy must never claim exam relevance (agent-rules
    #3/#5): the practice blurb explicitly disclaims prediction."""
    html = premium.locked_card_html()
    assert "never a prediction of what's on the exam" in html


@pytest.mark.parametrize("fn,kwargs", [
    (premium.ingest_course_files, {"session": None, "course_id": 1,
                                   "course_name": "ECON360"}),
    (premium.answer_from_slides, {"user": PAID_USER,
                                  "question": "What is DiD?"}),
    (premium.practice_questions, {"user": PAID_USER, "course_id": 1}),
])
def test_dormant_pipeline_functions_refuse_to_run(fn, kwargs):
    """Gate 2 hasn't happened: every paid pipeline refuses, even for
    a paid user, so the code can ship without ever firing."""
    with pytest.raises(RuntimeError, match="is off"):
        fn(**kwargs)


# ---------------------------------------------------------------- /upgrade
def test_upgrade_page_anonymous_shows_waitlist(client):
    r = client.get("/upgrade")
    assert r.status_code == 200
    assert "Join the waitlist" in r.text
    assert features.PRICE in r.text
    assert "No charge today" in r.text
    for f in premium.FEATURES.values():
        assert f["title"] in r.text


def test_upgrade_page_free_user_gets_waitlist_not_paid_page(
        authed_client, user):
    r = authed_client.get("/upgrade")
    assert r.status_code == 200
    assert "Join the waitlist" in r.text
    assert "You're on the paid tier" not in r.text
    assert db.get_user(user)["email"] in r.text  # prefilled


def test_upgrade_page_paid_user_sees_paid_confirmation(
        authed_client, user):
    db.set_plan(user, "paid")
    r = authed_client.get("/upgrade")
    assert r.status_code == 200
    assert "You're on the paid tier" in r.text
    assert "Join the waitlist" not in r.text


def test_upgrade_join_valid_email_lands_on_waitlist(client):
    r = client.post("/upgrade", data={"email": "test@sdsu.edu"})
    assert r.status_code == 200
    assert "You're on the waitlist" in r.text
    assert db.count_waitlist() == 1


def test_upgrade_join_invalid_email_is_rejected(client):
    r = client.post("/upgrade", data={"email": "not-an-email"})
    assert r.status_code == 400
    assert "doesn't look right" in r.text
    assert db.count_waitlist() == 0


def test_upgrade_join_same_email_twice_counts_once(client):
    client.post("/upgrade", data={"email": "test@sdsu.edu"})
    r = client.post("/upgrade", data={"email": "test@sdsu.edu"})
    assert r.status_code == 200
    assert db.count_waitlist() == 1  # INSERT OR IGNORE, one row


# ------------------------------------------------- locked card on /briefing
def test_briefing_shows_locked_card_for_free_user(
        authed_client, stubbed_engine):
    r = authed_client.get("/briefing")
    assert r.status_code == 200
    assert "Go deeper — paid tier" in r.text
    assert "href='/upgrade'" in r.text


def test_briefing_shows_locked_card_for_paid_user_while_switch_off(
        authed_client, user, stubbed_engine, monkeypatch):
    """The kill switch dominates: even a paid plan sees the locked
    card until PREMIUM_ENABLED is flipped at Gate 2."""
    db.set_plan(user, "paid")
    monkeypatch.setattr(features, "PREMIUM_ENABLED", False)
    r = authed_client.get("/briefing")
    assert r.status_code == 200
    assert "Go deeper — paid tier" in r.text


def test_briefing_hides_locked_card_when_switch_on_and_paid(
        authed_client, user, stubbed_engine, monkeypatch):
    db.set_plan(user, "paid")
    monkeypatch.setattr(features, "PREMIUM_ENABLED", True)
    r = authed_client.get("/briefing")
    assert r.status_code == 200
    assert "Go deeper — paid tier" not in r.text
