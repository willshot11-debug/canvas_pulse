"""Per-user briefing times in the daily runner (v12).

The runner builds + pushes only for users whose chosen briefing
time has arrived; a user whose time hasn't come yet is reported
"not-yet" and gets nothing, and a missed slot is caught up on the
next run. Settings let a signed-in user change their time.
All against throwaway DBs with the Canvas build stubbed (conftest).
"""
import crypto
import db


def test_run_daily_builds_due_user_skips_not_yet(
        authed_client, user, stubbed_engine):
    late = db.create_or_update_user(
        "late@sdsu.edu",
        crypto.encrypt_token(crypto.get_fernet(), "dummy-token"),
        briefing_time="09:00")
    r = authed_client.post("/run-daily?at=08:30",
                           headers={"X-Cron-Secret": "test-secret-v11"})
    assert r.status_code == 200
    assert r.json()["at"] == "08:30"
    by_email = {row["user"]: row for row in r.json()["results"]}
    assert by_email["test@sdsu.edu"]["status"] == "built"
    assert by_email["late@sdsu.edu"]["status"] == "not-yet"
    assert by_email["late@sdsu.edu"]["briefing_time"] == "09:00"
    # Nothing stored for the not-yet user: no early build, no early push.
    assert db.get_briefing(late, r.json()["date"]) is None


def test_run_daily_catches_up_a_missed_slot(
        authed_client, stubbed_engine):
    early = db.create_or_update_user(
        "early@sdsu.edu",
        crypto.encrypt_token(crypto.get_fernet(), "dummy-token"),
        briefing_time="07:00")
    r = authed_client.post("/run-daily?at=08:30",
                           headers={"X-Cron-Secret": "test-secret-v11"})
    assert r.status_code == 200
    by_email = {row["user"]: row for row in r.json()["results"]}
    assert by_email["early@sdsu.edu"]["status"] == "built"
    assert db.get_briefing(early, r.json()["date"]) is not None


def test_run_daily_bad_at_is_400(authed_client):
    for bad in ("25:00", "nope", "8:30am"):
        r = authed_client.post(f"/run-daily?at={bad}",
                               headers={"X-Cron-Secret": "test-secret-v11"})
        assert r.status_code == 400
        assert r.json()["error"] == "bad-run-time"


def test_run_daily_single_digit_hour_is_accepted(
        authed_client, user, stubbed_engine):
    r = authed_client.post("/run-daily?at=8:30",
                           headers={"X-Cron-Secret": "test-secret-v11"})
    assert r.status_code == 200
    assert r.json()["at"] == "08:30"
    assert r.json()["results"][0]["status"] == "built"


def test_settings_requires_sign_in(client):
    r = client.get("/settings", follow_redirects=False)
    assert r.status_code == 303
    r = client.post("/settings", data={"briefing_time": "09:00"},
                    follow_redirects=False)
    assert r.status_code == 303


def test_settings_page_shows_current_time(authed_client, user):
    db.set_briefing_time(user, "09:00")
    r = authed_client.get("/settings")
    assert r.status_code == 200
    assert "value='09:00' selected" in r.text


def test_settings_change_persists(authed_client, user):
    r = authed_client.post("/settings", data={"briefing_time": "07:00"},
                           follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/briefing"
    assert db.get_user(user)["briefing_time"] == "07:00"


def test_settings_bad_time_is_400(authed_client, user):
    r = authed_client.post("/settings",
                           data={"briefing_time": "06:00"})
    assert r.status_code == 400
    assert db.get_user(user)["briefing_time"] == "08:30"


def test_briefing_page_links_to_settings(authed_client, stubbed_engine):
    r = authed_client.get("/briefing")
    assert r.status_code == 200
    assert "href='/settings'" in r.text
