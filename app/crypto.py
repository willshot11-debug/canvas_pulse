"""Token vault: Canvas API tokens are encrypted at rest with Fernet.

- The key comes from CANVAS_PULSE_KEY (a Fernet key, base64). In dev, if
  unset, a key is generated once and stored in app/.secret_key — never
  commit that file, and set a real env key in production.
- Tokens are never logged. The plaintext token only exists in memory while
  a briefing is being built.
"""
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

KEY_PATH = Path(__file__).with_name(".secret_key")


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
