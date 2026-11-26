"""Local administration commands for Computer 2.

    python -m distribution.cli enroll-client --receiver TV-1

Prints a receiver token once. Give it to that client only; it authorises
event subscription and receipts for that receiver and nothing else.
"""

from __future__ import annotations

import argparse
import sys

from .billboard import BillboardAdapter, MockBillboardTransport
from .config import ConfigError, Settings
from .engine import Engine, Reject
from .main import enroll_client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="distribution.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    enroll = sub.add_parser("enroll-client", help="issue a receiver credential")
    enroll.add_argument("--receiver", required=True)
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    engine = Engine(settings, billboard=BillboardAdapter(MockBillboardTransport()))
    engine.load_scenarios()
    conn = engine.connect()
    try:
        token = enroll_client(engine, conn, args.receiver)
    except Reject as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print(f"receiver: {args.receiver}")
    print(f"token (shown once): {token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
