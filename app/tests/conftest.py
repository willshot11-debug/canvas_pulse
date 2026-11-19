"""Shared fixtures for the Canvas Pulse test suite (v11).

Runs entirely offline against throwaway SQLite files: no Canvas calls,
no real tokens, no network. Environment is set BEFORE importing the app
because db / push / security read these values at import time.
"""
import base64
import os
import sys
import tempfile
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = APP_DIR.parent

# --- env first: db, push and security read these at import time --------
_tmp = tempfile.NamedTemporaryFile(prefix="cp-test-", suffix=".db",
                                  delete=False)
_tmp.close()
os.environ["CANVAS_PULSE_DB"] = _tmp.name
os.environ["CRON_SECRET"] = "test-secret-v11"
os.environ["VAPID_SUBJECT"] = "mailto:test@example.com"

sys.path.insert(0, str(APP_DIR))
sys.path.insert(0, str(REPO_DIR))

# Throwaway VAPID keypair for this process only (never persisted).
from py_vapid import Vapid
from cryptography.hazmat.primitives.serialization import (
    Encoding, PublicFormat)

_vapid = Vapid()
_vapid.generate_keys()
os.environ["VAPID_PRIVATE_KEY"] = _vapid.private_pem().decode()
os.environ["VAPID_PUBLIC_KEY"] = base64.urlsafe_b64encode(
    _vapid.public_key.public_bytes(Encoding.X962,
                                   PublicFormat.UncompressedPoint)
).decode().rstrip("=")

import pytest  # noqa: E402

import crypto  # noqa: E402
import db  # noqa: E402
import sessions  # noqa: E402

FERNET = crypto.get_fernet()


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    """Every test gets its own empty database; the real one is untouched."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    yield


@pytest.fixture()
def user():
    """One test user with a dummy (encrypted) Canvas token."""
    return db.create_or_update_user(
        "test@sdsu.edu", crypto.encrypt_token(FERNET, "dummy-token"))


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    import main

    return TestClient(main.app)


@pytest.fixture()
def authed_client(client, user):
    """TestClient with a signed-in session cookie for `user`."""
    cookie = sessions.create_session(user)
    client.cookies.set(sessions.COOKIE_NAME, cookie)
    return client


@pytest.fixture()
def stubbed_engine(monkeypatch):
    """Stub the Canvas-dependent build so route tests never hit Canvas.

    Mirrors the v10 push test's stub: a fixed one-item report. Curate is
    stubbed too (no Gemini key in tests).
    """
    import main

    monkeypatch.setattr(
        main.engine, "build_morning_report",
        lambda token, window_days=10, plan="free": {
            "text": "TEST BRIEFING\n#1: ECON381 Problem Set #2 (Tue)",
            "push": ("Canvas Pulse: 2 due in 10d. "
                     "#1: ECON381 Problem Set #2 (Tue)"),
            "items": [{"title": "ECON381 Problem Set #2",
                       "due": "2026-11-17", "points": 20,
                       "course": "ECON381", "kind": "assignment",
                       "source": "canvas"}],
        })
    monkeypatch.setattr(main.curate, "curate_morning_report",
                        lambda *a: None)
