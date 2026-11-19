"""db.py storage (v11). One row per user, encrypted token at rest,
revoke deletes everything, summaries keyed by file version.
"""
from datetime import datetime, timedelta

from zoneinfo import ZoneInfo

import crypto
import db

FERNET = crypto.get_fernet()

LOCAL_TZ = ZoneInfo("America/Los_Angeles")


def test_create_user_then_get_it(user):
    row = db.get_user(user)
    assert row["email"] == "test@sdsu.edu"
    assert row["briefing_time"] == "08:30"
    assert row["window_days"] == 10
    # The stored token is encrypted, never plaintext.
    assert row["token_enc"] != b"dummy-token"
    assert crypto.decrypt_token(FERNET, row["token_enc"]) == "dummy-token"


def test_create_same_email_updates_instead_of_duplicating(user):
    again = db.create_or_update_user(
        "test@sdsu.edu", crypto.encrypt_token(FERNET, "new-token"))
    assert again == user
    assert crypto.decrypt_token(
        FERNET, db.get_user(user)["token_enc"]) == "new-token"
    assert len(db.list_users()) == 1


def test_set_name_and_plan(user):
    db.set_name(user, "Will")
    db.set_plan(user, "paid")
    row = db.get_user(user)
    assert row["name"] == "Will"
    assert row["plan"] == "paid"


def test_waitlist_counts_each_email_once():
    db.add_waitlist("a@sdsu.edu")
    db.add_waitlist("a@sdsu.edu")  # repeat join: INSERT OR IGNORE
    db.add_waitlist("b@sdsu.edu", source="other")
    assert db.count_waitlist() == 2


def test_subscriptions_upsert_per_endpoint(user):
    db.save_subscription(user, "https://example.invalid/push/1", "k1", "a1")
    db.save_subscription(user, "https://example.invalid/push/1", "k2", "a2")
    subs = db.list_subscriptions(user)
    assert len(subs) == 1
    assert subs[0]["p256dh"] == "k2"  # re-subscribe refreshes the keys
    db.save_subscription(user, "https://example.invalid/push/2", "k", "a")
    assert len(db.list_subscriptions(user)) == 2
    db.delete_subscription(user, "https://example.invalid/push/1")
    assert [s["endpoint"] for s in db.list_subscriptions(user)] == [
        "https://example.invalid/push/2"]


def test_revoke_deletes_user_and_subscriptions(user):
    db.save_subscription(user, "https://example.invalid/push/9", "k", "a")
    db.save_briefing(user, "2026-11-17", "text", [])
    db.delete_user_token(user)
    assert db.get_user(user) is None
    assert db.list_subscriptions(user) == []
    assert db.get_briefing(user, "2026-11-17") is None


def test_done_toggle_round_trip(user):
    assert db.toggle_done(user, "ECON381|PS2") is True
    assert "ECON381|PS2" in db.list_done_keys(user)
    assert db.toggle_done(user, "ECON381|PS2") is False
    assert db.list_done_keys(user) == set()


def test_briefing_save_and_get(user):
    assert db.get_briefing(user, "2026-11-17") is None
    items = [{"title": "Problem Set #2", "due": "2026-11-17"}]
    db.save_briefing(user, "2026-11-17", "TEST BRIEFING", items)
    saved = db.get_briefing(user, "2026-11-17")
    assert saved["text"] == "TEST BRIEFING"
    assert saved["items_json"].find("Problem Set #2") >= 0
    assert db.briefing_dates(user) == ["2026-11-17"]


def test_summary_cache_keyed_by_file_version(user):
    assert db.get_summary("101", "55", "2026-11-01") is None
    db.save_summary("101", "55", "2026-11-01", "Week 1 notes", "gemini")
    assert db.get_summary("101", "55", "2026-11-01") == "Week 1 notes"
    # A re-uploaded deck (new updated_at) is a cache miss by design.
    assert db.get_summary("101", "55", "2026-11-16") is None
    assert db.count_summaries_today() >= 1


def test_session_row_round_trip(user):
    expires = (datetime.now(LOCAL_TZ) + timedelta(days=30)).isoformat()
    db.create_session(user, "hash-abc", expires)
    row = db.get_session("hash-abc")
    assert row["user_id"] == user
    db.touch_session("hash-abc")
    db.delete_session("hash-abc")
    assert db.get_session("hash-abc") is None
