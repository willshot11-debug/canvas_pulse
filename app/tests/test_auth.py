"""Canvas OAuth2 + the SSO routes (v17). auth.py had zero tests and the
/login + /oauth/callback + /sso/finish routes had none either — the SSO
path was only verified by hand on Nov 11. App code untouched: the token
exchange is faked with a stubbed requests.post, never a real Canvas call.
"""
from urllib.parse import parse_qs, urlparse

import pytest
import requests

import auth

OAUTH_ENV = {
    "CANVAS_CLIENT_ID": "test-client-id",
    "CANVAS_CLIENT_SECRET": "test-client-secret",
    "CANVAS_REDIRECT_URI": "https://app.example.test/oauth/callback",
}


@pytest.fixture()
def oauth_config(monkeypatch):
    for key, value in OAUTH_ENV.items():
        monkeypatch.setenv(key, value)
    return OAUTH_ENV


@pytest.fixture()
def no_oauth_config(monkeypatch):
    for key in OAUTH_ENV:
        monkeypatch.delenv(key, raising=False)


# --- config ------------------------------------------------------------

def test_get_oauth_config_is_none_when_unconfigured(no_oauth_config):
    assert auth.get_oauth_config() is None


@pytest.mark.parametrize("missing", list(OAUTH_ENV))
def test_get_oauth_config_is_none_when_any_piece_missing(
        monkeypatch, missing):
    for key, value in OAUTH_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv(missing, raising=False)
    assert auth.get_oauth_config() is None


def test_get_oauth_config_returns_the_tuple(oauth_config):
    assert auth.get_oauth_config() == (
        "test-client-id", "test-client-secret",
        "https://app.example.test/oauth/callback")


# --- state (CSRF) ------------------------------------------------------

def test_state_is_consumed_exactly_once():
    state = auth.new_state()
    assert auth.consume_state(state) is True
    assert auth.consume_state(state) is False


def test_unknown_state_is_rejected():
    assert auth.consume_state("never-issued-state") is False


def test_states_are_unique():
    assert auth.new_state() != auth.new_state()


# --- authorization URL -------------------------------------------------

def test_authorization_url_carries_the_oauth_params(oauth_config):
    url = auth.authorization_url("state-123")
    assert url.startswith(
        "https://sdsu.instructure.com/login/oauth2/auth?")
    params = parse_qs(urlparse(url).query)
    assert params["client_id"] == ["test-client-id"]
    assert params["response_type"] == ["code"]
    assert params["redirect_uri"] == [
        "https://app.example.test/oauth/callback"]
    assert params["state"] == ["state-123"]


# --- code exchange / refresh (requests.post stubbed) -------------------

class _FakeResp:
    def __init__(self, payload, error=None):
        self._payload = payload
        self._error = error

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self._error is not None:
            raise self._error


def test_exchange_code_posts_the_authorization_grant(
        oauth_config, monkeypatch):
    seen = {}

    def fake_post(url, data, timeout):
        seen.update(url=url, data=data, timeout=timeout)
        return _FakeResp({"access_token": "tok", "refresh_token": "ref",
                          "expires_in": 3600})

    monkeypatch.setattr(auth.requests, "post", fake_post)
    tokens = auth.exchange_code("callback-code")
    assert tokens["access_token"] == "tok"
    assert seen["url"] == auth.TOKEN_URL
    assert seen["data"] == {
        "grant_type": "authorization_code",
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        "redirect_uri": "https://app.example.test/oauth/callback",
        "code": "callback-code",
    }


def test_exchange_code_raises_when_canvas_refuses(
        oauth_config, monkeypatch):
    monkeypatch.setattr(
        auth.requests, "post",
        lambda *a, **k: _FakeResp(
            {}, requests.HTTPError("400 Client Error")))
    with pytest.raises(requests.HTTPError):
        auth.exchange_code("bad-code")


def test_refresh_access_token_posts_the_refresh_grant(
        oauth_config, monkeypatch):
    seen = {}

    def fake_post(url, data, timeout):
        seen.update(url=url, data=data)
        return _FakeResp({"access_token": "new-tok", "expires_in": 3600})

    monkeypatch.setattr(auth.requests, "post", fake_post)
    tokens = auth.refresh_access_token("old-refresh-token")
    assert tokens["access_token"] == "new-tok"
    assert seen["data"] == {
        "grant_type": "refresh_token",
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        "refresh_token": "old-refresh-token",
    }


# --- routes ------------------------------------------------------------

def test_login_without_a_key_says_so_plainly(client, no_oauth_config):
    r = client.get("/login")
    assert r.status_code == 200
    assert "isn't switched on yet" in r.text
    assert "Sign up with a Canvas token" in r.text


def test_login_with_a_key_redirects_to_canvas(client, oauth_config):
    r = client.get("/login", follow_redirects=False)
    assert r.status_code == 302
    location = r.headers["location"]
    assert location.startswith(
        "https://sdsu.instructure.com/login/oauth2/auth?")
    params = parse_qs(urlparse(location).query)
    assert params["response_type"] == ["code"]
    assert params["client_id"] == ["test-client-id"]
    assert params["state"]  # a real state was issued + registered


def test_oauth_callback_with_an_error_is_400(client):
    r = client.get("/oauth/callback?error=access_denied")
    assert r.status_code == 400
    assert "Canvas sign-in failed" in r.text


def test_oauth_callback_with_an_unknown_state_is_400(client):
    r = client.get("/oauth/callback?code=x&state=never-issued")
    assert r.status_code == 400
    assert "expired" in r.text


def test_oauth_callback_exchange_failure_is_502(client, monkeypatch):
    state = auth.new_state()

    def _boom(code):
        raise requests.HTTPError("400 Bad Request")

    monkeypatch.setattr(auth, "exchange_code", _boom)
    r = client.get(f"/oauth/callback?code=x&state={state}")
    assert r.status_code == 502
    assert "wouldn't exchange the code" in r.text


def test_sso_finish_with_an_unknown_key_is_400(client):
    r = client.get("/sso/finish?key=nope")
    assert r.status_code == 400
    assert "expired" in r.text
    r2 = client.post("/sso/finish", data={
        "key": "nope", "email": "test@sdsu.edu",
        "briefing_time": "08:30"})
    assert r2.status_code == 400
    assert "expired" in r2.text
