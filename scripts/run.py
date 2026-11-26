"""Start one backend with its environment file.

    python scripts/run.py control        # Computer 1, reads .env.control
    python scripts/run.py distribution   # Computer 2, reads .env.distribution

Both serve HTTPS (and WSS) only. Values already present in the process
environment take precedence over the file.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
APPS = {
    "control": ("control_api.main:app_from_env", ".env.control"),
    "distribution": ("distribution.main:app_from_env", ".env.distribution"),
}


def load_env(path: Path) -> None:
    if not path.exists():
        sys.exit(f"{path.name} not found. Run: python scripts/gen_secrets.py")
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip())


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in APPS:
        sys.exit(__doc__)
    target, env_file = APPS[sys.argv[1]]
    os.chdir(ROOT)
    load_env(ROOT / env_file)
    cert, key = os.environ.get("CBS_TLS_CERT"), os.environ.get("CBS_TLS_KEY")
    if not (cert and key and Path(cert).exists() and Path(key).exists()):
        sys.exit("TLS certificate or key not found. Run: python scripts/dev_certs.py")
    uvicorn.run(target, factory=True, host=os.environ.get("CBS_HOST", "127.0.0.1"),
                port=int(os.environ["CBS_PORT"]), ssl_certfile=cert, ssl_keyfile=key, log_level="info")


if __name__ == "__main__":
    main()
