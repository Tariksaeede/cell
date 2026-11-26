"""Generate fresh local secrets for both computers.

    python scripts/gen_secrets.py --computer1-host 192.168.1.10 --computer2-host 192.168.1.11

Writes .env.control (Computer 1) and .env.distribution (Computer 2). Both files
are git-ignored. Copy .env.distribution to Computer 2 out of band (USB stick),
never through the repository or chat. Three independent secrets are created:

  * CBS_PAYLOAD_KEY    AES-256-GCM key for commands (shared by both computers)
  * CBS_SERVICE_TOKEN  service authentication (shared by both computers)
  * CBS_TOTP_ENC_KEY   protects TOTP secrets at rest (Computer 1 only)
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def key() -> str:
    return base64.b64encode(os.urandom(32)).decode("ascii")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--computer1-host", default="localhost")
    parser.add_argument("--computer2-host", default="localhost")
    parser.add_argument("--force", action="store_true", help="overwrite existing files (invalidates enrolled TOTP secrets)")
    args = parser.parse_args()
    control, distribution = ROOT / ".env.control", ROOT / ".env.distribution"
    if (control.exists() or distribution.exists()) and not args.force:
        print("refusing to overwrite existing .env files; pass --force if you really mean it", file=sys.stderr)
        return 1
    payload_key, service_token = key(), secrets.token_urlsafe(48)
    control.write_text(
        "# Computer 1 (control). Generated locally; never commit or share.\n"
        "CBS_HOST=0.0.0.0\nCBS_PORT=8443\n"
        "CBS_TLS_CERT=certs/computer1.crt\nCBS_TLS_KEY=certs/computer1.key\n"
        "CBS_CONTROL_DB=var/control.sqlite3\n"
        f"CBS_DISTRIBUTION_URL=https://{args.computer2_host}:9443\n"
        "CBS_DISTRIBUTION_CA_FILE=certs/ca.crt\n"
        "CBS_DASHBOARD_DIR=apps/dashboard/dist\n"
        "CBS_PAYLOAD_KEY_ID=k1\n"
        f"CBS_PAYLOAD_KEY={payload_key}\n"
        f"CBS_SERVICE_TOKEN={service_token}\n"
        f"CBS_TOTP_ENC_KEY={key()}\n"
        "# [EN] Only if auth.mfa_method is email / sms in config/simulation.yaml. [TR] Yalnızca mfa_method email / sms ise.\n"
        "CBS_SMTP_USERNAME=\nCBS_SMTP_PASSWORD=\n"
        "CBS_SMS_GATEWAY_USERNAME=\nCBS_SMS_GATEWAY_PASSWORD=\n"
    )
    distribution.write_text(
        "# Computer 2 (distribution). Generated locally; never commit or share.\n"
        "CBS_HOST=0.0.0.0\nCBS_PORT=9443\n"
        "CBS_TLS_CERT=certs/computer2.crt\nCBS_TLS_KEY=certs/computer2.key\n"
        "CBS_DISTRIBUTION_DB=var/distribution.sqlite3\n"
        "CBS_SCENARIOS_DIR=scenarios\n"
        "CBS_PAYLOAD_KEY_ID=k1\n"
        f"CBS_PAYLOAD_KEY={payload_key}\n"
        f"CBS_SERVICE_TOKEN={service_token}\n"
        "# [EN] Credentials shown in the SMS Gateway app under Local Server. Real SMS itself is switched\n"
        "#      on in config/simulation.yaml (sms.dispatcher, sms.real_enabled).\n"
        "# [TR] SMS Gateway uygulamasında Local Server altında görünen kimlik bilgileri. Gerçek SMS\n"
        "#      config/simulation.yaml içinde açılır (sms.dispatcher, sms.real_enabled).\n"
        "CBS_SMS_GATEWAY_USERNAME=\nCBS_SMS_GATEWAY_PASSWORD=\n"
    )
    for path in (control, distribution):
        os.chmod(path, 0o600)
        print(f"wrote {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
