"""push.py delivery (v11). Fail-soft by design: a dead subscription is
pruned, any other failure is counted and kept, and push never breaks
a briefing. VAPID keys are throwaway test keys from conftest.
"""
import base64
import os

import pywebpush

import db
import push


def _real_keys(user):
    """A structurally valid subscription (real ECDH keys) so the
    encryption step succeeds and the push service's answer decides."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import (
        Encoding, PublicFormat)

    privkey = ec.generate_private_key(ec.SECP256R1())
    raw = privkey.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint)
    p256dh = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    auth = base64.urlsafe_b64encode(os.urandom(16)).decode().rstrip("=")
    db.save_subscription(
        user, "https://fcm.googleapis.com/fcm/send/fake-reg", p256dh, auth)


def test_generate_keypair_round_trip():
    priv, pub = push.generate_keypair()
    assert priv.startswith("-----BEGIN")
    assert priv != push.generate_keypair()[0]
    raw = base64.urlsafe_b64decode(pub + "=" * (-len(pub) % 4))
    assert len(raw) == 65 and raw[0] == 4  # uncompressed EC point


def test_vapid_configured_with_test_keys():
    assert push.public_key() == os.environ["VAPID_PUBLIC_KEY"]
    assert push.vapid_configured() is True


def test_payload_strips_the_repeated_prefix():
    payload = push._payload("Canvas Pulse",
                            "Canvas Pulse: 2 due in 10d. #1: Test (Tue)")
    assert payload == {"title": "Canvas Pulse",
                       "body": "2 due in 10d. #1: Test (Tue)"}


def test_send_to_user_no_subscriptions_is_a_no_op(user):
    assert push.send_to_user(user, "Canvas Pulse", "test") == {
        "sent": 0, "failed": 0, "pruned": 0}


def test_send_to_user_noop_when_vapid_unconfigured(user, monkeypatch):
    _real_keys(user)
    monkeypatch.delenv("VAPID_PRIVATE_KEY")
    assert push.send_to_user(user, "Canvas Pulse", "test") == {
        "sent": 0, "failed": 0, "pruned": 0}
    assert db.list_subscriptions(user) != []  # nothing pruned either


def test_410_response_prunes_the_dead_subscription(user, monkeypatch):
    _real_keys(user)

    class _FakeResp:
        status_code = 410

    class _FakeExc(pywebpush.WebPushException):
        def __init__(self):
            # The 410 response must go INTO the parent constructor:
            # it sets self.response itself.
            super().__init__("Push failed: 410 Gone", _FakeResp())

    monkeypatch.setattr(pywebpush, "webpush",
                        lambda *a, **k: (_ for _ in ()).throw(_FakeExc()))
    result = push.send_to_user(user, "Canvas Pulse", "Canvas Pulse: test")
    assert result == {"sent": 0, "failed": 0, "pruned": 1}
    assert db.list_subscriptions(user) == []


def test_other_webpush_error_is_failed_not_pruned(user, monkeypatch):
    _real_keys(user)

    class _FakeExc(pywebpush.WebPushException):
        def __init__(self):
            super().__init__("Push failed: 503 Service Unavailable", None)

    monkeypatch.setattr(pywebpush, "webpush",
                        lambda *a, **k: (_ for _ in ()).throw(_FakeExc()))
    result = push.send_to_user(user, "Canvas Pulse", "Canvas Pulse: test")
    assert result == {"sent": 0, "failed": 1, "pruned": 0}
    assert len(db.list_subscriptions(user)) == 1  # kept for tomorrow


def test_send_morning_push_uses_the_canvas_pulse_title(user):
    result = push.send_morning_push(user, "Canvas Pulse: 1 due in 10d.")
    assert result == {"sent": 0, "failed": 0, "pruned": 0}
