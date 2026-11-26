"""AES-256-GCM envelope for Computer 1 -> Computer 2 commands.

The envelope gives confidentiality and integrity for one command. It does not
replace TLS, service authentication, operator login, or replay tracking: the
receiver must additionally check freshness and record ``message_id``.

Associated data is the JSON array
``[version, key_id, message_id, run_id, sent_at, expires_at]`` serialised with
no whitespace and ASCII escapes. Both peers build it with ``associated_data``.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import uuid
from datetime import datetime, timedelta
from typing import Callable, Literal, Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, ValidationError

from .timeutil import parse_rfc3339, to_rfc3339

ENVELOPE_VERSION = "1"
KEY_BYTES = 32
NONCE_BYTES = 12
TAG_BYTES = 16
MAX_CIPHERTEXT_B64 = 200_000
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class EnvelopeError(Exception):
    """Rejected envelope. ``code`` is safe to log and return; it holds no secrets."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal["1"]
    key_id: str
    message_id: str
    run_id: str
    sent_at: str
    expires_at: str
    nonce: str
    ciphertext: str  # ciphertext followed by the full 16-byte GCM tag, Base64


def associated_data(version: str, key_id: str, message_id: str, run_id: str, sent_at: str, expires_at: str) -> bytes:
    return json.dumps(
        [version, key_id, message_id, run_id, sent_at, expires_at],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def decode_key(value: str) -> bytes:
    """Decode a Base64 key from configuration and enforce the AES-256 length."""
    try:
        key = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("key is not valid Base64") from None
    if len(key) != KEY_BYTES:
        raise ValueError("key must be exactly 32 bytes")
    return key


def generate_key_b64() -> str:
    return base64.b64encode(AESGCM.generate_key(bit_length=256)).decode("ascii")


def seal(
    *,
    key: bytes,
    key_id: str,
    run_id: str,
    plaintext: bytes,
    now: datetime,
    ttl_seconds: int = 60,
    reserve_nonce: Callable[[str, bytes], bool] | None = None,
) -> Envelope:
    """Encrypt one command.

    ``reserve_nonce(key_id, nonce)`` must durably record the nonce and return
    False if it was already used under this key; a fresh one is then drawn.
    """
    if len(key) != KEY_BYTES:
        raise ValueError("key must be exactly 32 bytes")
    if not _ID.match(key_id) or not _ID.match(run_id):
        raise ValueError("key_id and run_id must be simple identifiers")
    for _ in range(8):
        nonce = os.urandom(NONCE_BYTES)
        if reserve_nonce is None or reserve_nonce(key_id, nonce):
            break
    else:  # pragma: no cover - would need eight random 96-bit collisions
        raise RuntimeError("could not reserve a unique nonce")
    message_id = str(uuid.uuid4())
    sent_at = to_rfc3339(now)
    expires_at = to_rfc3339(now + timedelta(seconds=ttl_seconds))
    aad = associated_data(ENVELOPE_VERSION, key_id, message_id, run_id, sent_at, expires_at)
    sealed = AESGCM(key).encrypt(nonce, plaintext, aad)
    return Envelope(
        version=ENVELOPE_VERSION,
        key_id=key_id,
        message_id=message_id,
        run_id=run_id,
        sent_at=sent_at,
        expires_at=expires_at,
        nonce=base64.b64encode(nonce).decode("ascii"),
        ciphertext=base64.b64encode(sealed).decode("ascii"),
    )


def parse_envelope(data: object) -> Envelope:
    try:
        env = Envelope.model_validate(data)
    except ValidationError:
        raise EnvelopeError("malformed_envelope") from None
    if not (_ID.match(env.key_id) and _ID.match(env.message_id) and _ID.match(env.run_id)):
        raise EnvelopeError("malformed_envelope")
    if len(env.ciphertext) > MAX_CIPHERTEXT_B64:
        raise EnvelopeError("envelope_too_large")
    return env


def open_envelope(
    env: Envelope,
    *,
    keys: Mapping[str, bytes],
    now: datetime,
    max_clock_skew_seconds: int = 30,
) -> bytes:
    """Authenticate, decrypt and check freshness. Returns the plaintext."""
    key = keys.get(env.key_id)
    if key is None:
        raise EnvelopeError("unknown_key")
    try:
        nonce = base64.b64decode(env.nonce, validate=True)
        sealed = base64.b64decode(env.ciphertext, validate=True)
        sent_at = parse_rfc3339(env.sent_at)
        expires_at = parse_rfc3339(env.expires_at)
    except (binascii.Error, ValueError):
        raise EnvelopeError("malformed_envelope") from None
    if len(nonce) != NONCE_BYTES or len(sealed) < TAG_BYTES:
        raise EnvelopeError("malformed_envelope")
    aad = associated_data(env.version, env.key_id, env.message_id, env.run_id, env.sent_at, env.expires_at)
    try:
        plaintext = AESGCM(key).decrypt(nonce, sealed, aad)
    except InvalidTag:
        raise EnvelopeError("authentication_failed") from None
    # Freshness is checked only after authentication, so the timestamps are trusted.
    skew = timedelta(seconds=max_clock_skew_seconds)
    if sent_at > now + skew:
        raise EnvelopeError("sent_in_future")
    if expires_at <= now - skew or expires_at <= sent_at:
        raise EnvelopeError("stale_envelope")
    return plaintext
