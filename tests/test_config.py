"""Central configuration file (spec engineering rule 1).

[EN] Parameters come from YAML, secrets from the environment, and unsafe
     combinations are refused at start-up rather than discovered during a demo.
[TR] Parametreler YAML'dan, gizli bilgiler ortamdan gelir; güvensiz
     birleşimler bir gösterim sırasında değil başlangıçta reddedilir.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest
import yaml

from control_api.config import ConfigError as ControlConfigError
from control_api.config import Settings as ControlSettings
from distribution.config import ConfigError as DistributionConfigError
from distribution.config import Settings as DistributionSettings

ROOT = Path(__file__).resolve().parents[1]


def secrets_env(tmp_path: Path, config: dict) -> dict:
    path = tmp_path / "simulation.yaml"
    path.write_text(yaml.safe_dump(config))
    return {
        "CBS_CONFIG_FILE": str(path), "CBS_DISTRIBUTION_URL": "https://computer2:9443",
        "CBS_PAYLOAD_KEY": base64.b64encode(os.urandom(32)).decode(),
        "CBS_TOTP_ENC_KEY": base64.b64encode(os.urandom(32)).decode(),
        "CBS_SERVICE_TOKEN": "t" * 40, "CBS_SMS_GATEWAY_USERNAME": "sms", "CBS_SMS_GATEWAY_PASSWORD": "pw",
    }


def test_shipped_yaml_file_loads_on_both_computers(tmp_path):
    env = secrets_env(tmp_path, {})
    env["CBS_CONFIG_FILE"] = str(ROOT / "config" / "simulation.yaml")
    control, distribution = ControlSettings.from_env(env), DistributionSettings.from_env(env)
    assert control.mfa_method == "totp" and control.otp_ttl_seconds == 300
    assert distribution.sms_dispatcher == "mock" and distribution.sms_real_enabled is False
    assert len(distribution.billboard_slides) == 3 and distribution.sms_transliterate is True


def test_gateway_settings_combine_yaml_and_secret_env(tmp_path):
    env = secrets_env(tmp_path, {"sms": {"dispatcher": "android_gateway", "real_enabled": True,
                                         "max_real_sends_per_run": 50,
                                         "android_gateway": {"base_url": "http://10.0.0.7:8080", "messages_path": "/messages"}}})
    settings = DistributionSettings.from_env(env)
    assert settings.sms_dispatcher_options == {"base_url": "http://10.0.0.7:8080", "messages_path": "/messages",
                                               "username": "sms", "password": "pw", "ca_file": None}
    assert settings.sms_max_real_sends_per_run == 5                  # capped whatever the file says


def test_unknown_dispatcher_is_refused(tmp_path):
    with pytest.raises(DistributionConfigError):
        DistributionSettings.from_env(secrets_env(tmp_path, {"sms": {"dispatcher": "twitter"}}))


@pytest.mark.parametrize("auth,message", [
    ({"mfa_method": "console"}, "CBS_ALLOW_CONSOLE_OTP"),
    ({"mfa_method": "email"}, "auth.email.host"),
    ({"mfa_method": "sms"}, "real sms.dispatcher"),
    ({"mfa_method": "carrier-pigeon"}, "must be one of"),
])
def test_unsafe_or_incomplete_second_factor_settings_are_refused(tmp_path, auth, message):
    with pytest.raises(ControlConfigError, match=message):
        ControlSettings.from_env(secrets_env(tmp_path, {"auth": auth}))


def test_sms_codes_reuse_the_gateway_settings(tmp_path):
    env = secrets_env(tmp_path, {"auth": {"mfa_method": "sms"},
                                 "sms": {"dispatcher": "android_gateway", "android_gateway": {"base_url": "http://10.0.0.7:8080"}}})
    settings = ControlSettings.from_env(env)
    assert settings.otp_sms_dispatcher == "android_gateway"
    assert settings.otp_sms_options["base_url"] == "http://10.0.0.7:8080" and settings.otp_sms_options["password"] == "pw"


def test_named_config_file_must_exist(tmp_path):
    env = secrets_env(tmp_path, {})
    env["CBS_CONFIG_FILE"] = str(tmp_path / "missing.yaml")
    with pytest.raises(FileNotFoundError):
        DistributionSettings.from_env(env)
