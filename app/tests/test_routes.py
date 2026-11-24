"""HTTP routes (v11). Smoke + auth gates + the daily runner, all
against throwaway DBs with the Canvas build stubbed (conftest).
No real Canvas calls, no network.
"""
import os

import db


def test_home_signed_out_shows_signup(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Canvas Pulse" in r.text


def test_demo_renders_sample_report(client):
    r = client.get("/demo")
    assert r.status_code == 200
    assert "sample Fall 2026" in r.text
    assert "Push line:" in r.text


def test_privacy_page(client):
    r = client.get("/privacy")
    assert r.status_code == 200


def test_security_headers_on_every_response(client):
    r = client.get("/")
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_briefing_signed_out_redirects_to_signup(client):
    r = client.get("/briefing", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/"


def test_briefing_signed_in_builds_and_shows_push_card(
        authed_client, stubbed_engine):
    r = authed_client.get("/briefing")
    assert r.status_code == 200
    assert "TEST BRIEFING" in r.text
    assert "id='push-card'" in r.text
    assert "/static/push.js" in r.text


def test_ask_page_signed_out_uses_sample_data(client):
    r = client.get("/ask")
    assert r.status_code == 200
    assert "sample Fall 2026 data" in r.text


def test_ask_post_graded_question_is_declined(client):
    r = client.post("/ask", data={
        "question": "Solve problem set 2 question 3"})
    assert r.status_code == 200
    # HTML-escaped in the page; match the stable half of the sentence.
    assert "work through graded problems" in r.text


def test_ask_post_what_first_answers_from_sample_data(client):
    r = client.post("/ask", data={
        "question": "What should I do first today?"})
    assert r.status_code == 200
    assert "First:" in r.text
    assert "Fill-in #22" in r.text


def test_vapid_public_key_matches_test_key(client):
    r = client.get("/vapid-public-key")
    assert r.status_code == 200
    assert r.json()["public_key"] == os.environ["VAPID_PUBLIC_KEY"]


def test_push_subscribe_requires_sign_in(client):
    r = client.post("/push/subscribe", json={
        "endpoint": "https://example.invalid/push/1",
        "keys": {"p256dh": "x", "auth": "y"}})
    assert r.status_code == 401


def test_push_subscribe_bad_body_is_400(authed_client):
    r = authed_client.post("/push/subscribe", json={
        "endpoint": "http://not-https/x"})
    assert r.status_code == 400


def test_push_subscribe_then_unsubscribe(authed_client, user):
    sub = {"endpoint": "https://example.invalid/push/1",
           "keys": {"p256dh": "x", "auth": "y"}}
    r = authed_client.post("/push/subscribe", json=sub)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert len(db.list_subscriptions(user)) == 1
    r = authed_client.post("/push/unsubscribe", json={
        "endpoint": "https://example.invalid/push/1"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert db.list_subscriptions(user) == []


def test_run_daily_requires_the_cron_secret(client):
    r = client.post("/run-daily")
    assert r.status_code == 401


def test_run_daily_builds_then_reports_already_built(
        authed_client, user, stubbed_engine):
    # ?at=08:30 matches the fixture user's briefing time (v12: the
    # runner only builds users whose time has arrived).
    r = authed_client.post("/run-daily?at=08:30",
                           headers={"X-Cron-Secret": "test-secret-v11"})
    assert r.status_code == 200
    result = r.json()["results"][0]
    assert result["status"] == "built"
    assert result["push"] == {"sent": 0, "failed": 0, "pruned": 0}
    assert db.get_briefing(user, r.json()["date"]) is not None
    r2 = authed_client.post("/run-daily?at=08:30",
                            headers={"X-Cron-Secret": "test-secret-v11"})
    assert r2.json()["results"][0]["status"] == "already-built"


def test_done_requires_sign_in(client):
    r = client.post("/done", data={"item_key": "ECON381|PS2"})
    assert r.status_code == 403


def test_done_toggle_is_session_scoped(authed_client, user):
    r = authed_client.post("/done", data={"item_key": "ECON381|PS2"},
                           follow_redirects=False)
    assert r.status_code == 303
    assert "ECON381|PS2" in db.list_done_keys(user)
    # Another user's id in the form is refused, not honored.
    r = authed_client.post("/done", data={
        "item_key": "ECON381|PS2", "user_id": str(user + 999)},
        follow_redirects=False)
    assert r.status_code == 403


def test_logout_clears_the_session(authed_client, user):
    r = authed_client.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    # After logout the briefing page redirects to signup: the session
    # row is gone, so the cookie is a dead key.
    r2 = authed_client.get("/briefing", follow_redirects=False)
    assert r2.status_code == 303
