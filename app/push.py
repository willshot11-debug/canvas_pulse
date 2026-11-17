"""Web push delivery for Canvas Pulse (v10).

The morning push line is already built by the engine
(`engine.format_morning_report` returns `push`); the service worker
already displays whatever arrives (`static/sw.js` `push` handler).
This module is the missing middle: VAPID keys, per-user push
subscriptions, and sending the line after the daily run.

Setup (deploy-time, once — $0, no account, no card):
  1. Generate a keypair:  `.venv/bin/python -m push`
     (prints VAPID_PRIVATE_KEY / VAPID_PUBLIC_KEY / VAPID_SUBJECT)
  2. Set those three as environment variables where the app runs.
Without them, push is simply off: the subscribe button stays hidden
and the daily run skips sending. The briefing never breaks.

Privacy: a subscription is just the browser's push endpoint plus its
encryption keys — no name, email, or deadline data. The payload is
encrypted end-to-end between this server and the browser (Web Push
encryption); the push service (Google/Mozilla/Apple) only routes it
and cannot read it. Revoking Canvas access deletes the user's
subscriptions too (see `db.delete_user_token`).

Fail-soft by design: every send error is caught per subscription.
A 404/410 from the push service means the subscription is dead, so
it is pruned; anything else is counted as failed and kept for the
next morning. A push failure never fails a briefing build.
"""
import base64
import json
import os

import db

# The VAPID subject must identify the sender (a URL or mailto:). It is
# an env var on purpose — no contact address is invented here.
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "")


def _private_key_pem():
    """The VAPID private key, as a PEM string, or None."""
    pem = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    return pem or None


def public_key():
    """The VAPID public key (base64url raw point), or None.

    The browser needs this exact form for
    `pushManager.subscribe({applicationServerKey})`.
    """
    key = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    return key or None


def _vapid():
    """The VAPID signer for this server, or None when no private key
    is configured. Built from the PEM env var on each call — cheap
    (one EC key load), and it keeps the key out of module state."""
    pem = _private_key_pem()
    if not pem:
        return None
    try:
        from py_vapid import Vapid
        return Vapid.from_pem(pem.encode())
    except Exception:  # noqa: BLE001 — bad key: push off, never crash
        return None


def vapid_configured():
    """True only when all three VAPID values are set and the private
    key parses. Push stays off until the deployer generates a keypair
    and sets them."""
    return bool(_vapid() and public_key() and VAPID_SUBJECT)


def _payload(title, body):
    """The notification the service worker shows. The engine's push
    line already starts with 'Canvas Pulse: ' — the title carries
    that, so strip the prefix from the body to avoid saying it
    twice."""
    prefix = "Canvas Pulse: "
    if body.startswith(prefix):
        body = body[len(prefix):]
    return {"title": title, "body": body}


def send_to_user(user_id, title, body):
    """Send one push to every subscription of one user.

    Returns {"sent": n, "failed": n, "pruned": n}. Never raises:
    push is a best-effort morning nudge, never a reason to fail a
    briefing. When VAPID is not configured, returns all zeros.
    """
    result = {"sent": 0, "failed": 0, "pruned": 0}
    vapid = _vapid()
    if not vapid or not public_key() or not VAPID_SUBJECT:
        return result
    subs = db.list_subscriptions(user_id)
    if not subs:
        return result
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        return result  # pywebpush missing: push off, briefing unaffected
    data = json.dumps(_payload(title, body))
    claims = {"sub": VAPID_SUBJECT}
    for sub in subs:
        info = {"endpoint": sub["endpoint"],
                "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
        try:
            webpush(info, data=data,
                    vapid_private_key=vapid,
                    vapid_claims=claims,
                    timeout=10)  # a hung push service must never stall
            result["sent"] += 1
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None),
                             "status_code", None)
            if status in (404, 410):
                # Dead subscription (browser uninstalled / revoked):
                # prune it so tomorrow doesn't retry a dead endpoint.
                db.delete_subscription_by_endpoint(sub["endpoint"])
                result["pruned"] += 1
            else:
                result["failed"] += 1
        except Exception:  # noqa: BLE001 — network/encrypt errors: keep
            result["failed"] += 1
    return result


def send_morning_push(user_id, push_line):
    """Send the engine's one-line push after the daily build."""
    return send_to_user(user_id, "Canvas Pulse", push_line)


def generate_keypair():
    """Generate a fresh VAPID keypair. Returns
    (private_key_pem, public_key_base64url)."""
    from cryptography.hazmat.primitives.serialization import (
        Encoding, PublicFormat)
    from py_vapid import Vapid

    vapid = Vapid()
    vapid.generate_keys()
    private_pem = vapid.private_pem().decode()
    raw_public = vapid.public_key.public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint)
    public_b64 = base64.urlsafe_b64encode(raw_public).decode().rstrip("=")
    return private_pem, public_b64


if __name__ == "__main__":
    private_pem, public_b64 = generate_keypair()
    print("Set these three environment variables where the app runs")
    print("(never commit the private key — it lives in env only):\n")
    print("VAPID_PRIVATE_KEY='''" + private_pem.strip() + "'''")
    print("VAPID_PUBLIC_KEY=" + public_b64)
    print("VAPID_SUBJECT=mailto:you@example.com   # <-- your contact email")
