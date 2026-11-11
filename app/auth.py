"""Canvas OAuth2 sign-in (the Microsoft-redirect flow).

How it works for the student:
  1. Student taps "Sign in with Canvas" in the app.
  2. They're sent to Canvas, which redirects to SDSU's Microsoft Entra
     sign-in (the same Microsoft Online redirect they use for Canvas
     itself) — password + Duo, exactly like logging into Canvas.
  3. Canvas redirects back to the app with a one-time code.
  4. The app exchanges the code for an access token (+ refresh token)
     and uses it for the same API calls the personal token uses.

What this needs that code alone can't provide:
  A Canvas Developer Key for sdsu.instructure.com — client_id,
  client_secret, and a registered redirect URI. Developer keys are created
  by the Canvas account admin (SDSU IT), not by a student account. So:
    - Beta path (works TODAY): paste a personal Canvas API token on signup.
    - SSO path (works once SDSU issues the key): set CANVAS_CLIENT_ID,
      CANVAS_CLIENT_SECRET, CANVAS_REDIRECT_URI and the /login button
      comes alive. Until then it explains exactly what's missing and
      points at the token path.
  Ask SDSU IT / the Canvas admin for a developer key for "Canvas Pulse"
  (OAuth2, redirect URI = https://<your domain>/oauth/callback).
  That request is the one admin dependency in the whole product.

Token storage: access + refresh tokens are encrypted with the same Fernet
vault as personal tokens (crypto.py). Access tokens expire; the app
refreshes them with the refresh token when a briefing build gets a 401.
"""
import os
import secrets
from urllib.parse import urlencode

import requests

CANVAS_BASE = os.environ.get("CANVAS_HOST",
                             "https://sdsu.instructure.com").rstrip("/")
# The school this deployment serves. The Microsoft redirect goes through
# the school's Canvas, so the sign-in page can name it: students sign
# in with their school Microsoft account, exactly like Canvas itself.
SCHOOL_NAME = os.environ.get("SCHOOL_NAME", "San Diego State University")
AUTH_URL = f"{CANVAS_BASE}/login/oauth2/auth"
TOKEN_URL = f"{CANVAS_BASE}/login/oauth2/token"

# In-memory OAuth states (beta scaffold). Production: store in DB/Redis
# with an expiry. State prevents cross-site request forgery on the callback.
_pending_states = set()


def get_oauth_config():
    """Returns (client_id, client_secret, redirect_uri) or None if the
    SDSU developer key hasn't been configured yet."""
    cid = os.environ.get("CANVAS_CLIENT_ID")
    secret = os.environ.get("CANVAS_CLIENT_SECRET")
    redirect = os.environ.get("CANVAS_REDIRECT_URI")
    if not (cid and secret and redirect):
        return None
    return cid, secret, redirect


def new_state():
    state = secrets.token_urlsafe(24)
    _pending_states.add(state)
    return state


def consume_state(state):
    if state in _pending_states:
        _pending_states.discard(state)
        return True
    return False


def authorization_url(state):
    cid, _, redirect = get_oauth_config()
    params = {
        "client_id": cid,
        "response_type": "code",
        "redirect_uri": redirect,
        "state": state,
    }
    return AUTH_URL + "?" + urlencode(params)


def exchange_code(code):
    """Trade the callback code for tokens. Returns the token dict
    (access_token, refresh_token, expires_in) or raises."""
    cid, secret, redirect = get_oauth_config()
    resp = requests.post(TOKEN_URL, data={
        "grant_type": "authorization_code",
        "client_id": cid,
        "client_secret": secret,
        "redirect_uri": redirect,
        "code": code,
    }, timeout=20)
    resp.raise_for_status()
    return resp.json()


def refresh_access_token(refresh_token):
    """Trade a refresh token for a new access token. Returns token dict."""
    cid, secret, _ = get_oauth_config()
    resp = requests.post(TOKEN_URL, data={
        "grant_type": "refresh_token",
        "client_id": cid,
        "client_secret": secret,
        "refresh_token": refresh_token,
    }, timeout=20)
    resp.raise_for_status()
    return resp.json()
