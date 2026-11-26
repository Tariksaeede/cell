"""Security primitives for the control backend.

Everything here delegates to maintained libraries: Argon2id (argon2-cffi),
TOTP (pyotp, RFC 6238), AES-256-GCM (cryptography) and ``secrets``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_hasher = PasswordHasher()  # Argon2id with the library's current defaults
_DUMMY_HASH = _hasher.hash("not-a-real-password-used-for-timing")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Verify a password. An unknown user still costs one Argon2 verification."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Tokens are 256-bit random values, so a plain SHA-256 is a sufficient lookup hash."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---- TOTP ------------------------------------------------------------------

def new_totp_secret() -> str:
    return pyotp.random_base32(32)  # 160 bits


def provisioning_uri(secret: str, username: str, issuer: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer)


def matching_totp_step(secret: str, code: str, now_epoch: float, step_seconds: int, tolerance: int) -> int | None:
    """Return the time step whose code matches, or None.

    The caller must then atomically require ``step > last_accepted_step`` so a
    code can never be accepted twice.
    """
    if not (isinstance(code, str) and len(code) == 6 and code.isdigit()):
        return None
    totp = pyotp.TOTP(secret, digits=6, interval=step_seconds)
    current = int(now_epoch // step_seconds)
    matched: int | None = None
    for step in range(current - tolerance, current + tolerance + 1):
        if hmac.compare_digest(totp.at(step * step_seconds), code):
            matched = step if matched is None else max(matched, step)
    return matched


def encrypt_totp_secret(key: bytes, user_id: str, secret: str) -> str:
    nonce = os.urandom(12)
    sealed = AESGCM(key).encrypt(nonce, secret.encode("ascii"), user_id.encode("utf-8"))
    return base64.b64encode(nonce + sealed).decode("ascii")


def decrypt_totp_secret(key: bytes, user_id: str, stored: str) -> str:
    raw = base64.b64decode(stored)
    try:
        return AESGCM(key).decrypt(raw[:12], raw[12:], user_id.encode("utf-8")).decode("ascii")
    except InvalidTag:
        raise ValueError("stored TOTP secret could not be decrypted with the configured key") from None


# ---- Recovery codes --------------------------------------------------------

_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no look-alike characters


def new_recovery_code() -> str:
    raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(16))  # 80 bits
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def hash_recovery_code(code: str) -> str:
    return hashlib.sha256(("recovery:" + normalize_recovery_code(code)).encode("utf-8")).hexdigest()
