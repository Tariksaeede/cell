"""Distribution backend configuration (Computer 2).

[EN] Parameters come from ``config/simulation.yaml``; secrets and machine-specific
     paths come from environment variables (``.env.distribution``).
[TR] Parametreler ``config/simulation.yaml`` dosyasından; gizli bilgiler ve makineye
     özgü yollar ortam değişkenlerinden (``.env.distribution``) gelir.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from cbs_contracts.config import load_config, pick
from cbs_contracts.envelope import decode_key


class ConfigError(Exception):
    pass


DEFAULT_SLIDES = (
    {"title": "Normal signage", "text": "No active warning"},
)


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
    client_event_poll_seconds: float = 0.2
    media_dir: str = "media"

    # [EN] Software billboard (browser client). [TR] Yazılım tabelası (tarayıcı istemcisi).
    billboard_rotation_seconds: int = 6
    billboard_slides: tuple[dict, ...] = DEFAULT_SLIDES

    # [EN] SMS safety limits; real mode is off unless explicitly enabled.
    # [TR] SMS güvenlik sınırları; gerçek kip açıkça etkinleştirilmedikçe kapalıdır.
    sms_dispatcher: str = "mock"
    sms_dispatcher_options: dict = field(default_factory=dict)
    sms_real_enabled: bool = False
    sms_max_recipients_per_run: int = 1
    sms_max_real_sends_per_run: int = 5
    sms_max_chars: int = 320
    sms_transliterate: bool = True
    sms_status_poll_seconds: int = 5
    sms_status_poll_window_seconds: int = 15 * 60

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        env = dict(os.environ if env is None else env)
        cfg = load_config(env)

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

        dispatcher = pick(cfg, "sms.dispatcher", "mock")
        options: dict = {}
        if dispatcher == "android_gateway":
            options = dict(pick(cfg, "sms.android_gateway", {}) or {})
            options["username"] = env.get("CBS_SMS_GATEWAY_USERNAME", "")
            options["password"] = env.get("CBS_SMS_GATEWAY_PASSWORD", "")
            options["ca_file"] = env.get("CBS_SMS_GATEWAY_CA_FILE") or None
        elif dispatcher == "gsm_modem":
            options = dict(pick(cfg, "sms.gsm_modem", {}) or {})
        elif dispatcher != "mock":
            raise ConfigError("sms.dispatcher must be mock, android_gateway or gsm_modem")

        sender = pick(cfg, "simulation.sender", "gtu-lab")
        slides = tuple(pick(cfg, "clients.billboard.slides", list(DEFAULT_SLIDES)) or DEFAULT_SLIDES)
        return cls(
            db_path=env.get("CBS_DISTRIBUTION_DB", "var/distribution.sqlite3"),
            payload_keys={env.get("CBS_PAYLOAD_KEY_ID", "k1"): key},
            service_token=token,
            scenarios_dir=env.get("CBS_SCENARIOS_DIR", "scenarios"),
            known_senders=frozenset({sender}),
            max_clock_skew_seconds=int(pick(cfg, "lan.clock_skew_seconds", 30)),
            client_event_poll_seconds=float(pick(cfg, "clients.event_poll_seconds", 0.2)),
            media_dir=env.get("CBS_CLIENT_MEDIA_DIR", "media"),
            billboard_rotation_seconds=int(pick(cfg, "clients.billboard.rotation_seconds", 6)),
            billboard_slides=slides,
            sms_dispatcher=dispatcher,
            sms_dispatcher_options=options,
            sms_real_enabled=bool(pick(cfg, "sms.real_enabled", False)),
            sms_max_recipients_per_run=int(pick(cfg, "sms.max_recipients_per_run", 1)),
            # [EN] Never more than five real messages per run, whatever the file says.
            # [TR] Dosyada ne yazarsa yazsın, çalıştırma başına en fazla beş gerçek mesaj.
            sms_max_real_sends_per_run=min(5, int(pick(cfg, "sms.max_real_sends_per_run", 5))),
            sms_max_chars=int(pick(cfg, "sms.max_chars", 320)),
            sms_transliterate=bool(pick(cfg, "sms.transliterate", True)),
            sms_status_poll_seconds=int(pick(cfg, "sms.status_poll_seconds", 5)),
            sms_status_poll_window_seconds=60 * int(pick(cfg, "sms.status_poll_window_minutes", 15)),
        )
