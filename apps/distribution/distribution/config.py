"""Distribution backend configuration (Computer 2)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from cbs_contracts.envelope import decode_key


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    db_path: str
    payload_keys: dict[str, bytes]            # key_id -> AES-256 key for commands from Computer 1
    service_token: str                        # credential Computer 1 presents; distinct from every other secret
    scenarios_dir: str
    known_senders: frozenset[str] = field(default_factory=lambda: frozenset({"gtu-lab"}))
    max_clock_skew_seconds: int = 30
    worker_interval_seconds: float = 0.2
    run_worker: bool = True

    # SMS safety limits (handoff section 07). Real mode is off unless explicitly enabled.
    sms_real_enabled: bool = False
    sms_max_recipients_per_run: int = 1
    sms_max_real_sends_per_run: int = 5
    sms_max_chars: int = 320

    # Billboard: 'mock' needs no hardware; 'serial' talks to the USB controller.
    billboard_transport: str = "mock"
    billboard_port: str | None = None
    billboard_baud: int = 9600
    billboard_max_text: int = 120
    billboard_ack_timeout_seconds: float = 1.0
    media_dir: str = "media"

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        env = dict(os.environ if env is None else env)

        def require(name: str) -> str:
            value = env.get(name, "").strip()
            if not value:
                raise ConfigError(f"{name} is required")
            return value

        try:
            key = decode_key(require("CBS_PAYLOAD_KEY"))
        except ValueError as exc:
            raise ConfigError(f"invalid CBS_PAYLOAD_KEY: {exc}") from None
        token = require("CBS_SERVICE_TOKEN")
        if len(token) < 32:
            raise ConfigError("CBS_SERVICE_TOKEN must be at least 32 characters")
        transport = env.get("CBS_BILLBOARD_TRANSPORT", "mock")
        if transport not in ("mock", "serial"):
            raise ConfigError("CBS_BILLBOARD_TRANSPORT must be mock or serial")
        if transport == "serial" and not env.get("CBS_BILLBOARD_PORT"):
            raise ConfigError("CBS_BILLBOARD_PORT is required for the serial billboard transport")
        sender = env.get("CBS_SENDER", "gtu-lab")
        return cls(
            db_path=env.get("CBS_DISTRIBUTION_DB", "var/distribution.sqlite3"),
            payload_keys={env.get("CBS_PAYLOAD_KEY_ID", "k1"): key},
            service_token=token,
            scenarios_dir=env.get("CBS_SCENARIOS_DIR", "scenarios"),
            known_senders=frozenset({sender}),
            sms_real_enabled=env.get("CBS_SMS_REAL_ENABLED") == "1",
            sms_max_recipients_per_run=int(env.get("CBS_SMS_MAX_RECIPIENTS", "1")),
            sms_max_real_sends_per_run=min(5, int(env.get("CBS_SMS_MAX_REAL_SENDS", "5"))),
            billboard_transport=transport,
            billboard_port=env.get("CBS_BILLBOARD_PORT") or None,
            billboard_baud=int(env.get("CBS_BILLBOARD_BAUD", "9600")),
            media_dir=env.get("CBS_CLIENT_MEDIA_DIR", "media"),
        )
