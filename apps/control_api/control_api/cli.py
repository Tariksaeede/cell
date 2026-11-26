"""One-time local setup commands for Computer 1.

    python -m control_api.cli create-admin --username <name>

There is no public sign-up. The first administrator is created here, on the
machine itself; everyone else is provisioned by an administrator in the
dashboard. The new account still has to enroll TOTP at its first login.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from cbs_contracts import db as dbutil
from cbs_contracts.db import transaction

from . import auth
from .config import ConfigError, Settings
from .core import ApiError, Context, audit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="control_api.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-admin", help="create an administrator account")
    create.add_argument("--username", required=True)
    args = parser.parse_args(argv)

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    ctx = Context(settings=settings, distribution=None)
    conn = dbutil.connect(settings.db_path)
    dbutil.migrate(conn, "control_api")

    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        print("passwords do not match", file=sys.stderr)
        return 1
    try:
        with transaction(conn):
            user_id = auth.create_user(conn, ctx, args.username, password, "administrator")
            audit(conn, ctx, "user.create", "ok", target=user_id, detail={"role": "administrator", "via": "cli"})
    except ApiError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print(f"administrator '{args.username}' created; TOTP enrollment happens at first login")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
