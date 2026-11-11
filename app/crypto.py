"""Token vault: Canvas API tokens are encrypted at rest with Fernet.

- The key comes from CANVAS_PULSE_KEY (a Fernet key, base64). In dev, if
  unset, a key is generated once and stored in app/.secret_key — never
  commit that file, and set a real env key in production.
- Tokens are never logged. The plaintext token only exists in memory while
  a briefing is being built.
"""
import base64
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

KEY_PATH = Path(__file__).with_name(".secret_key")


def get_vault_key_bytes():
    """The raw 32-byte vault key, from the same source as get_fernet().

    Used to derive separate keys (e.g. the session-signing key) so
    there is one secret to manage. Never logged or exposed."""
    key = os.environ.get("CANVAS_PULSE_KEY")
    if key:
        return base64.urlsafe_b64decode(key.encode())
    if KEY_PATH.exists():
        return base64.urlsafe_b64decode(KEY_PATH.read_bytes().strip())
    get_fernet()  # generates + stores the dev key file
    return base64.urlsafe_b64decode(KEY_PATH.read_bytes().strip())


def get_fernet():
    key = os.environ.get("CANVAS_PULSE_KEY")
    if key:
        return Fernet(key.encode())
    if KEY_PATH.exists():
        return Fernet(KEY_PATH.read_bytes().strip())
    fresh = Fernet.generate_key()
    KEY_PATH.write_bytes(fresh)
    return Fernet(fresh)


def encrypt_token(fernet, token: str) -> bytes:
    return fernet.encrypt(token.encode())


def decrypt_token(fernet, blob: bytes) -> str:
    try:
        return fernet.decrypt(blob).decode()
    except InvalidToken as exc:
        raise ValueError("Stored token could not be decrypted — key changed?")
