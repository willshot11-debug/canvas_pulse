"""Security layer tests (v18).

Covers app/security.py directly — the validators, the sliding-window
rate limiter, the cron-secret gate — plus the headers middleware's
Origin check and HSTS behavior through the real app. Tests only:
security.py itself is untouched, so no behavior changes.

Note on the shared limiter: the app keeps one process-global
RateLimiter, so the rate_limited tests swap in a fresh limiter with
monkeypatch (restored after each test) instead of spending the real
one's budget. Route-level /ask calls here stay far under the 20/hour
per-IP budget (the suite makes 2 elsewhere).
"""
import time
from types import SimpleNamespace

import pytest
import security
from fastapi.testclient import TestClient


def _req(headers=None, host="203.0.113.9"):
    """A minimal stand-in for a Starlette request (headers + client)."""
    return SimpleNamespace(headers=headers or {},
                           client=SimpleNamespace(host=host))


# ---------------------------------------------------------------- validators
@pytest.mark.parametrize("email,expected", [
    ("test@sdsu.edu", True),
    ("a@b.co", True),
    ("  test@sdsu.edu  ", True),  # surrounding whitespace is stripped
    ("no-at-sign", False),
    ("a@b", False),               # no dot in the domain
    ("a@.co", False),             # nothing before the domain dot
    ("@b.co", False),             # nothing before the @
    ("a b@c.co", False),          # spaces are not allowed
    ("", False),
    (None, False),
])
def test_valid_email(email, expected):
    assert security.valid_email(email) is expected


@pytest.mark.parametrize("value,expected", [
    ("07:00", True),
    ("08:00", True),
    ("08:30", True),
    ("09:00", True),
    ("08:15", False),   # not on the allowlist
    ("7:00", False),    # needs the leading zero
    ("", False),
    (None, False),
])
def test_valid_briefing_time(value, expected):
    assert security.valid_briefing_time(value) is expected


# -------------------------------------------------------------- rate limiter
def test_rate_limiter_allows_up_to_budget():
    limiter = security.RateLimiter()
    assert limiter.allow("k", 3, 60) is True
    assert limiter.allow("k", 3, 60) is True
    assert limiter.allow("k", 3, 60) is True
    assert limiter.allow("k", 3, 60) is False


def test_rate_limiter_keys_are_independent():
    limiter = security.RateLimiter()
    assert limiter.allow("a", 1, 60) is True
    assert limiter.allow("a", 1, 60) is False
    assert limiter.allow("b", 1, 60) is True


def test_rate_limiter_window_expires():
    limiter = security.RateLimiter()
    assert limiter.allow("k", 1, 0.2) is True
    assert limiter.allow("k", 1, 0.2) is False
    time.sleep(0.25)
    assert limiter.allow("k", 1, 0.2) is True


def test_rate_limiter_prunes_expired_entries():
    limiter = security.RateLimiter()
    assert limiter.allow("k", 2, 0.2) is True
    assert limiter.allow("k", 2, 0.2) is True
    time.sleep(0.25)
    # Both old entries are pruned, so the full budget is back.
    assert limiter.allow("k", 2, 0.2) is True
    assert limiter.allow("k", 2, 0.2) is True
    assert limiter.allow("k", 2, 0.2) is False


def test_limits_table_has_sane_budgets():
    for scope, (max_requests, window) in security.LIMITS.items():
        assert isinstance(max_requests, int) and max_requests > 0, scope
        assert isinstance(window, int) and window > 0, scope


# ------------------------------------------------------- client ip + scoping
def test_client_ip_prefers_first_forwarded_for():
    req = _req({"x-forwarded-for": "1.2.3.4, 5.6.7.8"})
    assert security.client_ip(req) == "1.2.3.4"


def test_client_ip_strips_forwarded_for_whitespace():
    req = _req({"x-forwarded-for": "  1.2.3.4  "})
    assert security.client_ip(req) == "1.2.3.4"


def test_client_ip_falls_back_to_peer():
    assert security.client_ip(_req(host="203.0.113.9")) == "203.0.113.9"


def test_client_ip_unknown_when_no_client():
    req = SimpleNamespace(headers={}, client=None)
    assert security.client_ip(req) == "unknown"


def test_rate_limited_exhausts_scope_budget(monkeypatch):
    monkeypatch.setattr(security, "LIMITER", security.RateLimiter())
    req = _req()
    for _ in range(10):  # the signup budget is 10/hour
        assert security.rate_limited(req, "signup") is False
    assert security.rate_limited(req, "signup") is True


def test_rate_limited_is_per_ip(monkeypatch):
    monkeypatch.setattr(security, "LIMITER", security.RateLimiter())
    for _ in range(10):
        assert security.rate_limited(
            _req(host="1.1.1.1"), "signup") is False
    assert security.rate_limited(_req(host="1.1.1.1"), "signup") is True
    assert security.rate_limited(_req(host="2.2.2.2"), "signup") is False


# ------------------------------------------------------------- cron-secret gate
def test_cron_authorized_with_secret(monkeypatch):
    monkeypatch.setattr(security, "CRON_SECRET", "s3cret")
    assert security.cron_authorized(
        _req({"x-cron-secret": "s3cret"})) is True
    assert security.cron_authorized(
        _req({"x-cron-secret": "wrong"})) is False
    assert security.cron_authorized(_req()) is False


def test_cron_authorized_without_secret_allows_localhost(monkeypatch):
    monkeypatch.setattr(security, "CRON_SECRET", "")
    assert security.cron_authorized(_req(host="127.0.0.1")) is True
    assert security.cron_authorized(_req(host="::1")) is True
    assert security.cron_authorized(_req(host="testclient")) is True
    assert security.cron_authorized(_req(host="203.0.113.9")) is False


# ------------------------------------------------- headers middleware (app)
def test_security_headers_complete_set_on_get(client):
    r = client.get("/")
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["permissions-policy"] == (
        "camera=(), microphone=(), geolocation=()")
    csp = r.headers["content-security-policy"]
    for directive in ("default-src 'self'",
                      "object-src 'none'",
                      "base-uri 'self'",
                      "form-action 'self'"):
        assert directive in csp


def test_security_headers_present_on_post_responses(client):
    r = client.post("/ask", data={
        "question": "What should I do first today?"})
    assert r.status_code == 200
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_no_hsts_on_plain_http(client):
    r = client.get("/")
    assert "strict-transport-security" not in r.headers


def test_hsts_on_https():
    import main

    https_client = TestClient(main.app, base_url="https://testserver")
    r = https_client.get("/")
    assert r.headers["strict-transport-security"] == (
        "max-age=63072000; includeSubDomains")


def test_cross_site_post_is_refused(client):
    r = client.post("/ask", data={
        "question": "What should I do first today?"},
        headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 403
    assert "Cross-site POST" in r.text


def test_same_origin_post_passes(client):
    r = client.post("/ask", data={
        "question": "What should I do first today?"},
        headers={"Origin": "http://testserver"})
    assert r.status_code == 200


def test_post_without_origin_passes(client):
    r = client.post("/ask", data={
        "question": "What should I do first today?"})
    assert r.status_code == 200
