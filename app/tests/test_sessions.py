"""Persistent login (v17). The sign-in layer had zero dedicated tests:
the cookie round-trip, tamper rejection, expiry pruning, logout, and
the cookie flags were only exercised indirectly via the authed_client
fixture. App code untouched — these tests cover sessions.py as-is.
"""
import types
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import Response

import crypto
import db
import sessions

LOCAL_TZ = ZoneInfo("America/Los_Angeles")


def _request(cookie=None):
    cookies = {}
    if cookie is not None:
        cookies[sessions.COOKIE_NAME] = cookie
    return types.SimpleNamespace(cookies=cookies)


def _row(user_id):
    conn = db.connect()
    row = conn.execute(
        "SELECT * FROM sessions WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def test_create_then_resolve_round_trip(user):
    cookie = sessions.create_session(user)
    assert isinstance(cookie, str) and cookie
    assert sessions.get_user_id(_request(cookie)) == user


def test_no_cookie_is_anonymous():
    assert sessions.get_user_id(_request()) is None


def test_tampered_cookie_is_rejected(user):
    cookie = sessions.create_session(user)
    # Tamper mid-string: the LAST base64 char can carry unused padding
    # bits, so flipping it sometimes decodes to the same signature
    # (flaky). A mid-string flip always invalidates the signature.
    i = len(cookie) // 2
    tampered = (cookie[:i] + ("a" if cookie[i] != "a" else "b")
                + cookie[i + 1:])
    assert sessions.get_user_id(_request(tampered)) is None


def test_valid_signature_without_a_db_row_is_rejected(user):
    cookie = sessions.create_session(user)
    conn = db.connect()
    conn.execute("DELETE FROM sessions WHERE user_id=?", (user,))
    conn.commit()
    conn.close()
    assert sessions.get_user_id(_request(cookie)) is None


def test_expired_row_is_rejected_and_pruned(user):
    cookie = sessions.create_session(user)
    past = (datetime.now(LOCAL_TZ) - timedelta(days=1)).isoformat()
    conn = db.connect()
    conn.execute("UPDATE sessions SET expires_at=? WHERE user_id=?",
                 (past, user))
    conn.commit()
    conn.close()
    assert sessions.get_user_id(_request(cookie)) is None
    assert _row(user) is None  # pruned, not left to linger


def test_resolving_touches_last_seen(user):
    cookie = sessions.create_session(user)
    conn = db.connect()
    conn.execute(
        "UPDATE sessions SET last_seen_at=? WHERE user_id=?",
        ("2020-01-01T00:00:00-08:00", user))
    conn.commit()
    conn.close()
    assert sessions.get_user_id(_request(cookie)) == user
    assert _row(user)["last_seen_at"] > "2020-01-01T00:00:00-08:00"


def test_destroy_session_logs_out(user):
    cookie = sessions.create_session(user)
    assert sessions.get_user_id(_request(cookie)) == user
    sessions.destroy_session(_request(cookie))
    assert _row(user) is None
    assert sessions.get_user_id(_request(cookie)) is None


def test_destroy_session_without_a_cookie_is_a_noop():
    sessions.destroy_session(_request())  # no raise


def test_destroy_session_with_a_bad_cookie_is_a_noop(user):
    sessions.create_session(user)
    sessions.destroy_session(_request("not-a-real-cookie"))
    assert _row(user) is not None  # untouched


def test_destroy_user_sessions_logs_out_everywhere(user):
    c1 = sessions.create_session(user)
    c2 = sessions.create_session(user)
    sessions.destroy_user_sessions(user)
    assert sessions.get_user_id(_request(c1)) is None
    assert sessions.get_user_id(_request(c2)) is None
    assert _row(user) is None


def test_destroy_user_sessions_leaves_other_users_alone(user):
    other = db.create_or_update_user(
        "other@sdsu.edu",
        crypto.encrypt_token(crypto.get_fernet(), "dummy-token"))
    mine = sessions.create_session(user)
    theirs = sessions.create_session(other)
    sessions.destroy_user_sessions(user)
    assert sessions.get_user_id(_request(mine)) is None
    assert sessions.get_user_id(_request(theirs)) == other


def test_session_cookie_flags(user):
    resp = Response()
    sessions.set_session_cookie(resp, "cookie-value")
    header = resp.headers["set-cookie"].lower()
    assert "cp_session=cookie-value" in header
    assert "httponly" in header
    assert "samesite=lax" in header
    assert "max-age=2592000" in header  # 30 days
    assert "path=/" in header
    assert "secure" not in header  # local dev default


def test_session_cookie_secure_when_env_says_so(user, monkeypatch):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "1")
    resp = Response()
    sessions.set_session_cookie(resp, "cookie-value")
    assert "secure" in resp.headers["set-cookie"].lower()


def test_clear_session_cookie_expires_it():
    resp = Response()
    sessions.clear_session_cookie(resp)
    header = resp.headers["set-cookie"].lower()
    assert "cp_session" in header
    assert "max-age=0" in header
