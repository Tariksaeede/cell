"""Control backend configuration (Computer 1).

[EN] Parameters come from ``config/simulation.yaml``; secrets and machine-specific
     values come from environment variables (``.env.control``). Secrets are never defaulted.
[TR] Parametreler ``config/simulation.yaml`` dosyasından; gizli bilgiler ve makineye
     özgü değerler ortam değişkenlerinden (``.env.control``) gelir. Gizli bilgiler
     için asla varsayılan değer yoktur.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from cbs_contracts.config import load_config, pick
from cbs_contracts.envelope import decode_key

MFA_METHODS = ("totp", "email", "sms", "console")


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

    # [EN] Second factor (auth.* in the YAML file). [TR] İkinci faktör (YAML'daki auth.*).
    mfa_method: str = "totp"
    otp_ttl_seconds: int = 300
    otp_resend_cooldown_seconds: int = 30
    otp_max_sends: int = 3
    allow_console_otp: bool = False
    smtp: dict = field(default_factory=dict)          # host, port, username, password, sender, starttls
    otp_sms_dispatcher: str = "mock"
    otp_sms_options: dict = field(default_factory=dict)

    # Dispatch to Computer 2.
    dispatch_attempts: int = 3
    dispatch_timeout_seconds: float = 5.0
    envelope_ttl_seconds: int = 60
    scenario_id: str = "campus-grid"
    known_senders: frozenset[str] = field(default_factory=lambda: frozenset({"gtu-lab"}))

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        env = dict(os.environ if env is None else env)
        cfg = load_config(env)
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
        sender = pick(cfg, "simulation.sender", "gtu-lab")
        method = pick(cfg, "auth.mfa_method", "totp")
        if method not in MFA_METHODS:
            raise ConfigError(f"auth.mfa_method must be one of {', '.join(MFA_METHODS)}")
        allow_console = env.get("CBS_ALLOW_CONSOLE_OTP") == "1"
        if method == "console" and not allow_console:
            raise ConfigError("auth.mfa_method 'console' prints codes in the terminal; set CBS_ALLOW_CONSOLE_OTP=1 "
                              "only on a development machine")
        smtp = dict(pick(cfg, "auth.email", {}) or {})
        smtp.update(username=env.get("CBS_SMTP_USERNAME", ""), password=env.get("CBS_SMTP_PASSWORD", ""))
        if method == "email" and not (smtp.get("host") and smtp.get("sender")):
            raise ConfigError("auth.mfa_method 'email' needs auth.email.host and auth.email.sender")
        sms_kind, sms_options = "mock", {}
        if method == "sms":
            sms_kind = pick(cfg, "sms.dispatcher", "mock")
            if sms_kind == "mock":
                raise ConfigError("auth.mfa_method 'sms' needs a real sms.dispatcher (android_gateway or gsm_modem)")
            sms_options = dict(pick(cfg, f"sms.{sms_kind}", {}) or {})
            sms_options.update(username=env.get("CBS_SMS_GATEWAY_USERNAME", ""),
                               password=env.get("CBS_SMS_GATEWAY_PASSWORD", ""),
                               ca_file=env.get("CBS_SMS_GATEWAY_CA_FILE") or None)
        return cls(
            mfa_method=method,
            otp_ttl_seconds=int(pick(cfg, "auth.otp_ttl_seconds", 300)),
            otp_resend_cooldown_seconds=int(pick(cfg, "auth.otp_resend_cooldown_seconds", 30)),
            otp_max_sends=int(pick(cfg, "auth.otp_max_sends", 3)),
            allow_console_otp=allow_console,
            smtp=smtp,
            otp_sms_dispatcher=sms_kind,
            otp_sms_options=sms_options,
            preauth_max_failures=int(pick(cfg, "auth.challenge_max_failures", 5)),
            session_idle_seconds=60 * int(pick(cfg, "auth.session_idle_minutes", 30)),
            session_absolute_seconds=3600 * int(pick(cfg, "auth.session_absolute_hours", 8)),
            dispatch_attempts=int(pick(cfg, "lan.dispatch_attempts", 3)),
            dispatch_timeout_seconds=float(pick(cfg, "lan.dispatch_timeout_seconds", 5)),
            envelope_ttl_seconds=int(pick(cfg, "lan.envelope_ttl_seconds", 60)),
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
            scenario_id=pick(cfg, "simulation.scenario_id", "campus-grid"),
            known_senders=frozenset({sender}),
        )
