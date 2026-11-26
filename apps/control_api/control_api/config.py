"""Control backend configuration. Values come from the environment; secrets are never defaulted."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from cbs_contracts.envelope import decode_key


class ConfigError(Exception):
    pass


def _require(env: dict, name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is required")
    return value


@dataclass(frozen=True)
class Settings:
    db_path: str
    totp_enc_key: bytes               # protects TOTP secrets at rest
    payload_key: bytes                # AES-256-GCM key for commands to Computer 2
    payload_key_id: str
    service_token: str                # authenticates Computer 1 to Computer 2
    distribution_url: str
    distribution_ca_file: str | None = None
    sender: str = "gtu-lab"
    issuer: str = "GTU Emergency Sim"
    allowed_origins: tuple[str, ...] = ()
    cookie_secure: bool = True
    dashboard_dir: str | None = None

    # Proposed, configurable authentication policy (handoff section 06).
    preauth_ttl_seconds: int = 300
    preauth_max_failures: int = 5
    session_idle_seconds: int = 30 * 60
    session_absolute_seconds: int = 8 * 60 * 60
    totp_step_seconds: int = 30
    totp_tolerance_steps: int = 1
    throttle_window_seconds: int = 15 * 60
    throttle_account_limit: int = 10
    throttle_source_limit: int = 30
    min_password_length: int = 12
    recovery_code_count: int = 8

    # Dispatch to Computer 2.
    dispatch_attempts: int = 3
    dispatch_timeout_seconds: float = 5.0
    envelope_ttl_seconds: int = 60
    scenario_id: str = "campus-grid"
    known_senders: frozenset[str] = field(default_factory=lambda: frozenset({"gtu-lab"}))

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        env = dict(os.environ if env is None else env)
        url = _require(env, "CBS_DISTRIBUTION_URL").rstrip("/")
        insecure = env.get("CBS_DEV_INSECURE_HTTP") == "1"
        if not url.startswith("https://") and not insecure:
            raise ConfigError("CBS_DISTRIBUTION_URL must use https (set CBS_DEV_INSECURE_HTTP=1 only on a single development machine)")
        try:
            totp_key = decode_key(_require(env, "CBS_TOTP_ENC_KEY"))
            payload_key = decode_key(_require(env, "CBS_PAYLOAD_KEY"))
        except ValueError as exc:
            raise ConfigError(f"invalid key: {exc}") from None
        if totp_key == payload_key:
            raise ConfigError("CBS_TOTP_ENC_KEY and CBS_PAYLOAD_KEY must be different keys")
        token = _require(env, "CBS_SERVICE_TOKEN")
        if len(token) < 32:
            raise ConfigError("CBS_SERVICE_TOKEN must be at least 32 characters")
        sender = env.get("CBS_SENDER", "gtu-lab")
        return cls(
            db_path=env.get("CBS_CONTROL_DB", "var/control.sqlite3"),
            totp_enc_key=totp_key,
            payload_key=payload_key,
            payload_key_id=env.get("CBS_PAYLOAD_KEY_ID", "k1"),
            service_token=token,
            distribution_url=url,
            distribution_ca_file=env.get("CBS_DISTRIBUTION_CA_FILE") or None,
            sender=sender,
            allowed_origins=tuple(o.strip() for o in env.get("CBS_ALLOWED_ORIGINS", "").split(",") if o.strip()),
            cookie_secure=not insecure,
            dashboard_dir=env.get("CBS_DASHBOARD_DIR") or None,
            scenario_id=env.get("CBS_SCENARIO_ID", "campus-grid"),
            known_senders=frozenset({sender}),
        )
