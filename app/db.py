"""SQLite storage for Canvas Pulse.

Tables:
  users(id, email UNIQUE, token_enc BLOB, briefing_time TEXT, window_days INT,
        created_at TEXT, name TEXT)
  briefings(id, user_id, run_date TEXT, text TEXT, items_json TEXT, created_at TEXT)
  done_items(id, user_id, item_key TEXT, done_at TEXT) — per-user check-offs

The name is the student's Canvas display name (from users/self at
sign-in) — used only to greet them by first name on their briefing.
It is never sent to the AI provider (see agent-rules.md).

One row per user; one briefing row per user per day. No Canvas data is
stored except the day's briefing output — the token is the only credential,
and it lives encrypted (see crypto.py).
"""
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DB_PATH = Path(os.environ.get(
    "CANVAS_PULSE_DB",
    str(Path(__file__).with_name("canvas_pulse.db"))))
LOCAL_TZ = ZoneInfo("America/Los_Angeles")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  token_enc BLOB NOT NULL,
  briefing_time TEXT NOT NULL DEFAULT '08:30',
  window_days INTEGER NOT NULL DEFAULT 10,
  created_at TEXT NOT NULL,
  refresh_token_enc BLOB,
  token_expires_at TEXT
);
CREATE TABLE IF NOT EXISTS briefings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  run_date TEXT NOT NULL,
  text TEXT NOT NULL,
  items_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_briefings_user_date
  ON briefings(user_id, run_date);
CREATE TABLE IF NOT EXISTS summaries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  course_id TEXT NOT NULL,
  file_id TEXT NOT NULL,
  file_updated_at TEXT,
  summary TEXT NOT NULL,
  model TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(course_id, file_id, file_updated_at)
);
CREATE INDEX IF NOT EXISTS idx_summaries_lookup
  ON summaries(course_id, file_id, file_updated_at);
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_hash ON sessions(token_hash);
CREATE TABLE IF NOT EXISTS curated (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  run_date TEXT NOT NULL,
  text TEXT NOT NULL,
  model TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(user_id, run_date)
);
CREATE TABLE IF NOT EXISTS waitlist (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  source TEXT NOT NULL DEFAULT 'upgrade-page',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS done_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  item_key TEXT NOT NULL,
  done_at TEXT NOT NULL,
  UNIQUE(user_id, item_key)
);
CREATE INDEX IF NOT EXISTS idx_done_user ON done_items(user_id);
CREATE TABLE IF NOT EXISTS push_subscriptions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  endpoint TEXT NOT NULL UNIQUE,
  p256dh TEXT NOT NULL,
  auth TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_push_user ON push_subscriptions(user_id);
"""

_MIGRATIONS = [
    "ALTER TABLE users ADD COLUMN refresh_token_enc BLOB",
    "ALTER TABLE users ADD COLUMN token_expires_at TEXT",
    "ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'free'",
    "ALTER TABLE users ADD COLUMN plan_started_at TEXT",
    "ALTER TABLE users ADD COLUMN name TEXT",
    "ALTER TABLE users ADD COLUMN preferences TEXT NOT NULL DEFAULT '{}'",
]


# --- appearance preferences (v16: futuristic redesign) ------------------
# Per-user, persisted in users.preferences (JSON), edited only on
# /settings. The whole app re-themes from one preference set via
# data-* attributes on <html> (see main.py page() + static/app.css).
PREFERENCE_DEFAULTS = {
    "theme": "dark",          # futuristic dark is the default look
    "accent": "violet",
    "density": "comfortable",
    "font_size": "standard",
    "layout": "standard",
}

PREFERENCE_CHOICES = {
    "theme": ("dark", "light", "high-contrast"),
    "accent": ("violet", "cyan", "emerald", "amber", "rose"),
    "density": ("comfortable", "compact"),
    "font_size": ("standard", "large"),
    "layout": ("standard", "focused"),
}


def normalize_preferences(raw):
    """Merge a stored/partial preference dict onto the defaults.

    Unknown keys are dropped; a value outside its allowlist falls
    back to the default for that key (never raises — a bad stored
    value must not break rendering). Non-dict input -> defaults."""
    prefs = dict(PREFERENCE_DEFAULTS)
    if isinstance(raw, dict):
        for key, choices in PREFERENCE_CHOICES.items():
            value = raw.get(key)
            if value in choices:
                prefs[key] = value
    return prefs


def get_preferences(user_id):
    """One user's appearance preferences, defaults merged in. A user
    with no stored preferences (or a corrupt row) gets the defaults."""
    conn = connect()
    row = conn.execute(
        "SELECT preferences FROM users WHERE id=?",
        (user_id,)).fetchone()
    conn.close()
    if not row:
        return dict(PREFERENCE_DEFAULTS)
    try:
        stored = json.loads(row["preferences"] or "{}")
    except (ValueError, TypeError):
        stored = {}
    return normalize_preferences(stored)


def set_preferences(user_id, prefs):
    """Store appearance preferences for one user. Only known keys
    with allowlisted values are kept; anything else raises ValueError
    and nothing is stored. Partial updates merge onto the user's
    current preferences, so a caller may pass just the changed keys.
    Callers validate first and return 400 on ValueError."""
    if not isinstance(prefs, dict):
        raise ValueError("preferences must be a dict")
    bad = [k for k in prefs
           if k not in PREFERENCE_CHOICES
           or prefs[k] not in PREFERENCE_CHOICES[k]]
    if bad:
        raise ValueError(f"invalid preferences: {', '.join(sorted(bad))}")
    merged = get_preferences(user_id)
    merged.update({k: prefs[k] for k in PREFERENCE_CHOICES if k in prefs})
    conn = connect()
    conn.execute(
        "UPDATE users SET preferences=? WHERE id=?",
        (json.dumps(merged), user_id))
    conn.commit()
    conn.close()


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for stmt in _MIGRATIONS:  # no-op once the columns exist
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            pass
    conn.commit()
    return conn


def create_or_update_user(email, token_enc, briefing_time="08:30",
                          window_days=10, refresh_token_enc=None,
                          token_expires_at=None):
    conn = connect()
    now = datetime.now(LOCAL_TZ).isoformat()
    cur = conn.execute(
        "INSERT INTO users (email, token_enc, briefing_time, window_days,"
        " created_at, refresh_token_enc, token_expires_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(email) DO UPDATE SET token_enc=excluded.token_enc,"
        " briefing_time=excluded.briefing_time,"
        " window_days=excluded.window_days,"
        " refresh_token_enc=excluded.refresh_token_enc,"
        " token_expires_at=excluded.token_expires_at",
        (email, token_enc, briefing_time, window_days, now,
         refresh_token_enc, token_expires_at),
    )
    conn.commit()
    user_id = cur.lastrowid
    if not user_id:  # update path: look it up
        user_id = conn.execute(
            "SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
    conn.close()
    return user_id


def update_tokens(user_id, token_enc, refresh_token_enc=None,
                  token_expires_at=None):
    conn = connect()
    conn.execute(
        "UPDATE users SET token_enc=?, refresh_token_enc=?,"
        " token_expires_at=? WHERE id=?",
        (token_enc, refresh_token_enc, token_expires_at, user_id))
    conn.commit()
    conn.close()


def set_name(user_id, name):
    """Store the student's Canvas display name (full name). Only set
    when a real name is given — never overwrites with a placeholder
    like 'Canvas user'. First name is derived at render time."""
    if not name or not str(name).strip() or str(name).strip() == "Canvas user":
        return
    conn = connect()
    conn.execute("UPDATE users SET name=? WHERE id=?",
                 (str(name).strip(), user_id))
    conn.commit()
    conn.close()


def set_plan(user_id, plan):
    """Flip a user's plan ('free' / 'paid'). Called by the billing
    webhook at launch; until then, only by an admin for beta testers."""
    conn = connect()
    conn.execute(
        "UPDATE users SET plan=?, plan_started_at=? WHERE id=?",
        (plan, datetime.now(LOCAL_TZ).isoformat(), user_id))
    conn.commit()
    conn.close()


def set_briefing_time(user_id, briefing_time):
    """Change a user's morning briefing time (v12). Caller validates
    the value against security.BRIEFING_TIMES first; this just stores
    it. The daily runner reads it to decide when to build + push."""
    conn = connect()
    conn.execute(
        "UPDATE users SET briefing_time=? WHERE id=?",
        (briefing_time, user_id))
    conn.commit()
    conn.close()


def add_waitlist(email, source="upgrade-page"):
    """Join the paid-tier waitlist. INSERT OR IGNORE: one row per
    email, no error on a repeat join."""
    conn = connect()
    now = datetime.now(LOCAL_TZ).isoformat()
    conn.execute(
        "INSERT OR IGNORE INTO waitlist (email, source, created_at)"
        " VALUES (?, ?, ?)",
        (email.strip().lower(), source, now))
    conn.commit()
    conn.close()


def count_waitlist():
    conn = connect()
    row = conn.execute("SELECT COUNT(*) AS n FROM waitlist").fetchone()
    conn.close()
    return row["n"]


def get_user(user_id):
    conn = connect()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_users():
    conn = connect()
    rows = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_user_token(user_id):
    """Revoke: deletes the stored token (user must re-enter to resume),
    plus their sessions and saved reports — a revoked user is logged
    out everywhere."""
    conn = connect()
    conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    conn.execute("DELETE FROM briefings WHERE user_id=?", (user_id,))
    conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.execute("DELETE FROM curated WHERE user_id=?", (user_id,))
    conn.execute("DELETE FROM done_items WHERE user_id=?", (user_id,))
    conn.execute("DELETE FROM push_subscriptions WHERE user_id=?",
                 (user_id,))
    conn.commit()
    conn.close()


# --- push subscriptions (v10: morning notification delivery) --------

def save_subscription(user_id, endpoint, p256dh, auth):
    """Store (or refresh) one browser push subscription. One row per
    endpoint: re-subscribing from the same browser updates the keys
    instead of duplicating the row."""
    conn = connect()
    now = datetime.now(LOCAL_TZ).isoformat()
    conn.execute(
        "INSERT INTO push_subscriptions (user_id, endpoint, p256dh,"
        " auth, created_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(endpoint) DO UPDATE SET user_id=excluded.user_id,"
        " p256dh=excluded.p256dh, auth=excluded.auth,"
        " created_at=excluded.created_at",
        (user_id, endpoint, p256dh, auth, now))
    conn.commit()
    conn.close()


def list_subscriptions(user_id):
    """All push subscriptions for one user (usually one — their
    phone and/or laptop)."""
    conn = connect()
    rows = conn.execute(
        "SELECT * FROM push_subscriptions WHERE user_id=?",
        (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_subscription(user_id, endpoint):
    """Remove one subscription (user turned notifications off)."""
    conn = connect()
    conn.execute(
        "DELETE FROM push_subscriptions WHERE user_id=? AND endpoint=?",
        (user_id, endpoint))
    conn.commit()
    conn.close()


def delete_subscription_by_endpoint(endpoint):
    """Prune a dead subscription (push service answered 404/410).
    Endpoint is globally unique, so no user check is needed."""
    conn = connect()
    conn.execute(
        "DELETE FROM push_subscriptions WHERE endpoint=?", (endpoint,))
    conn.commit()
    conn.close()


# --- done items (per-user check-offs on briefing cards) -----------------

def toggle_done(user_id, item_key):
    """Flip a check-off. Returns True when the item is now done."""
    conn = connect()
    row = conn.execute(
        "SELECT id FROM done_items WHERE user_id=? AND item_key=?",
        (user_id, item_key)).fetchone()
    if row:
        conn.execute(
            "DELETE FROM done_items WHERE user_id=? AND item_key=?",
            (user_id, item_key))
        done = False
    else:
        conn.execute(
            "INSERT INTO done_items (user_id, item_key, done_at)"
            " VALUES (?, ?, ?)",
            (user_id, item_key, datetime.now(LOCAL_TZ).isoformat()))
        done = True
    conn.commit()
    conn.close()
    return done


def list_done_keys(user_id):
    """Set of item_keys the user has checked off."""
    conn = connect()
    rows = conn.execute(
        "SELECT item_key FROM done_items WHERE user_id=?",
        (user_id,)).fetchall()
    conn.close()
    return {r["item_key"] for r in rows}


def briefing_dates(user_id):
    """Run dates with a saved briefing, most recent first."""
    conn = connect()
    rows = conn.execute(
        "SELECT run_date FROM briefings WHERE user_id=? ORDER BY run_date DESC",
        (user_id,)).fetchall()
    conn.close()
    return [r["run_date"] for r in rows]


def save_briefing(user_id, run_date, text, items):
    conn = connect()
    now = datetime.now(LOCAL_TZ).isoformat()
    conn.execute(
        "INSERT INTO briefings (user_id, run_date, text, items_json, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (user_id, run_date, text, json.dumps(items), now),
    )
    conn.commit()
    conn.close()


def get_briefing(user_id, run_date):
    conn = connect()
    row = conn.execute(
        "SELECT * FROM briefings WHERE user_id=? AND run_date=?",
        (user_id, run_date)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_summary(course_id, file_id, file_updated_at):
    """Cached summary for one file version, or None. The cache key
    includes the file's updated_at so a re-uploaded deck re-summarizes."""
    conn = connect()
    row = conn.execute(
        "SELECT summary FROM summaries WHERE course_id=? AND file_id=?"
        " AND file_updated_at IS ?",
        (str(course_id), str(file_id), file_updated_at)).fetchone()
    conn.close()
    return row["summary"] if row else None


def save_summary(course_id, file_id, file_updated_at, summary, model):
    conn = connect()
    now = datetime.now(LOCAL_TZ).isoformat()
    conn.execute(
        "INSERT OR REPLACE INTO summaries (course_id, file_id,"
        " file_updated_at, summary, model, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (str(course_id), str(file_id), file_updated_at, summary, model, now))
    conn.commit()
    conn.close()


def count_summaries_today():
    conn = connect()
    today = datetime.now(LOCAL_TZ).date().isoformat()
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM summaries WHERE substr(created_at, 1, 10)=?",
        (today,)).fetchone()
    conn.close()
    return row["n"]


# --- sessions (persistent login) ---------------------------------------

def create_session(user_id, token_hash, expires_at):
    conn = connect()
    now = datetime.now(LOCAL_TZ).isoformat()
    conn.execute(
        "INSERT INTO sessions (user_id, token_hash, created_at,"
        " last_seen_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, token_hash, now, now, expires_at))
    conn.commit()
    conn.close()


def get_session(token_hash):
    conn = connect()
    row = conn.execute(
        "SELECT * FROM sessions WHERE token_hash=?",
        (token_hash,)).fetchone()
    conn.close()
    return dict(row) if row else None


def touch_session(token_hash):
    conn = connect()
    conn.execute(
        "UPDATE sessions SET last_seen_at=? WHERE token_hash=?",
        (datetime.now(LOCAL_TZ).isoformat(), token_hash))
    conn.commit()
    conn.close()


def delete_session(token_hash):
    conn = connect()
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
    conn.commit()
    conn.close()


def delete_user_sessions(user_id):
    conn = connect()
    conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.commit()
    conn.close()


# --- curated morning plans (one per user per day) ----------------------

def save_curated(user_id, run_date, text, model):
    conn = connect()
    now = datetime.now(LOCAL_TZ).isoformat()
    conn.execute(
        "INSERT OR REPLACE INTO curated (user_id, run_date, text, model,"
        " created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, run_date, text, model, now))
    conn.commit()
    conn.close()


def get_curated(user_id, run_date):
    conn = connect()
    row = conn.execute(
        "SELECT text FROM curated WHERE user_id=? AND run_date=?",
        (user_id, run_date)).fetchone()
    conn.close()
    return row["text"] if row else None
