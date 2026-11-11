"""Persistent login — "saved like a normal app".

How it works:
  - On sign-in (token or SSO), the server creates a random session
    token, stores only its SHA-256 hash in the DB (sessions table),
    and sets a signed, HttpOnly cookie (`cp_session`) holding the raw
    token. The cookie lives 30 days, so the student stays signed in
    across visits — no re-login every morning.
  - Every request that needs a user reads the cookie, verifies the
    signature, and looks up the hash. A stolen DB row is useless
    without the raw token; a forged cookie fails the signature.
  - Logout (or token revoke) deletes the session row. The cookie
    becomes a dead key.

The signing key is derived from the same Fernet vault key (crypto.py),
so there is one secret to manage and sessions survive restarts.
Set SESSION_COOKIE_SECURE=1 in production (HTTPS) so the cookie is
only sent over TLS; it stays off for local development.
"""
import hashlib
import os
import secrets
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from itsdangerous import BadSignature, TimestampSigner

import crypto
import db

COOKIE_NAME = "cp_session"
SESSION_DAYS = 30
LOCAL_TZ = ZoneInfo("America/Los_Angeles")


def _signer():
    key = hashlib.sha256(
        crypto.get_vault_key_bytes() + b"canvas-pulse-session").digest()
    return TimestampSigner(key, salt="canvas-pulse-session")


def _cookie_secure():
    return os.environ.get("SESSION_COOKIE_SECURE", "") == "1"


def create_session(user_id):
    """Create a session row and return the signed cookie value."""
    raw = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    expires = (datetime.now(LOCAL_TZ) + timedelta(days=SESSION_DAYS))
    db.create_session(user_id, token_hash, expires.isoformat())
    return _signer().sign(raw).decode()


def get_user_id(request):
    """Return the signed-in user's id from the cookie, or None."""
    raw_cookie = request.cookies.get(COOKIE_NAME)
    if not raw_cookie:
        return None
    try:
        raw = _signer().unsign(
            raw_cookie, max_age=SESSION_DAYS * 86400).decode()
    except BadSignature:
        return None
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    row = db.get_session(token_hash)
    if not row:
        return None
    if row["expires_at"] < datetime.now(LOCAL_TZ).isoformat():
        db.delete_session(token_hash)
        return None
    db.touch_session(token_hash)
    return row["user_id"]


def destroy_session(request):
    """Delete the session row behind this request's cookie (logout)."""
    raw_cookie = request.cookies.get(COOKIE_NAME)
    if not raw_cookie:
        return
    try:
        raw = _signer().unsign(raw_cookie).decode()
    except BadSignature:
        return
    db.delete_session(hashlib.sha256(raw.encode()).hexdigest())


def destroy_user_sessions(user_id):
    db.delete_user_sessions(user_id)


def set_session_cookie(response, cookie_value):
    response.set_cookie(
        COOKIE_NAME, cookie_value,
        max_age=SESSION_DAYS * 86400,
        httponly=True, samesite="lax", secure=_cookie_secure(),
        path="/",
    )


def clear_session_cookie(response):
    response.delete_cookie(COOKIE_NAME, path="/")
