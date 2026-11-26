"""Local administration commands for Computer 2.

[EN]
    python -m distribution.cli enroll-client --receiver TV-1
        Issue a receiver token (billboard, TV or radio). Shown once.
    python -m distribution.cli sms-gateway-check
        Check that the configured SMS gateway/modem answers. Sends NO SMS.
    python -m distribution.cli sms-test --recipient <label or id>
        Send ONE real test SMS to an allowlisted recipient, after you type YES,
        then follow its status for up to a minute. For the gateway spike (G0).

[TR]
    enroll-client: alıcı belirteci üretir (tabela, TV veya radyo), bir kez gösterilir.
    sms-gateway-check: ayarlı SMS ağ geçidinin/modemin yanıt verdiğini kontrol eder. SMS GÖNDERMEZ.
    sms-test: YES yazmanızdan sonra izin listesindeki bir alıcıya TEK bir gerçek
    test SMS'i gönderir ve durumunu en fazla bir dakika izler.

Environment variables from .env.distribution must be loaded first.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

from cbs_contracts.timeutil import to_rfc3339, utcnow

from .config import ConfigError, Settings
from .engine import Engine, Reject
from .main import enroll_client, real_dispatcher_from
from .sms import mask_phone


def _engine(settings: Settings) -> Engine:
    engine = Engine(settings)
    engine.load_scenarios()
    return engine


def cmd_enroll(settings: Settings, args) -> int:
    engine = _engine(settings)
    conn = engine.connect()
    try:
        token = enroll_client(engine, conn, args.receiver)
    except Reject as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print(f"receiver: {args.receiver}")
    print(f"token (shown once): {token}")
    return 0


def cmd_check(settings: Settings, args) -> int:
    dispatcher = real_dispatcher_from(settings)
    if dispatcher is None:
        print("sms.dispatcher is 'mock' in config/simulation.yaml: no real SMS path is configured.")
        return 1
    report = dispatcher.check()
    print(json.dumps(report, indent=2))
    return 0 if report.get("reachable") else 1


def cmd_test(settings: Settings, args) -> int:
    dispatcher = real_dispatcher_from(settings)
    if dispatcher is None:
        print("sms.dispatcher is 'mock': configure android_gateway or gsm_modem first.", file=sys.stderr)
        return 1
    engine = _engine(settings)
    conn = engine.connect()
    row = conn.execute("SELECT * FROM sms_recipients WHERE enabled = 1 AND (id = ? OR label = ?)",
                       (args.recipient, args.recipient)).fetchone()
    if row is None:
        print("No enabled allowlisted recipient with that label or ID. Add one in the dashboard first.", file=sys.stderr)
        return 1
    body = f"TEST ONLY - GTU cell broadcast project SMS gateway check {utcnow():%H:%M} UTC. No action needed."
    print(f"Dispatcher : {dispatcher.name}")
    print(f"Recipient  : {row['label']} {mask_phone(row['phone_e164'])}")
    print(f"Text       : {body}")
    if input("Type YES to send ONE real SMS: ").strip() != "YES":
        print("Not sent.")
        return 1
    message_id = str(uuid.uuid4())
    started = time.monotonic()
    try:
        result = dispatcher.send(to=row["phone_e164"], body=body, idempotency_key=message_id, ttl_seconds=600)
    except Exception as exc:  # noqa: BLE001 - report every outcome
        result = None
        print(f"Outcome unknown ({type(exc).__name__}). Do NOT resend; check the gateway phone.")
    log_path = Path("var/sms_test_log.jsonl")
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(entry: dict) -> None:
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": to_rfc3339(utcnow()), "message_id": message_id,
                                     "recipient": mask_phone(row["phone_e164"]), **entry}) + "\n")

    if result is None:
        log({"state": "unknown"})
        return 2
    print(f"Submit     : {result.normalized} ({result.raw_status}) {result.error_code or ''}")
    log({"state": result.normalized, "raw": result.raw_status, "error": result.error_code})
    last = result.normalized
    while dispatcher.supports_status_query and last in ("accepted", "sent") and time.monotonic() - started < 60:
        time.sleep(3)
        answer = dispatcher.query(provider_message_id=result.provider_message_id, idempotency_key=message_id)
        if answer and answer.normalized != last:
            last = answer.normalized
            print(f"+{time.monotonic() - started:5.1f}s : {answer.normalized} ({answer.raw_status})")
            log({"state": answer.normalized, "raw": answer.raw_status, "error": answer.error_code})
    print("Now look at the recipient phone and write down when the SMS appeared. Gateway status is not proof of receipt.")
    return 0 if last in ("accepted", "sent", "delivered") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="distribution.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    enroll = sub.add_parser("enroll-client", help="issue a receiver credential")
    enroll.add_argument("--receiver", required=True)
    sub.add_parser("sms-gateway-check", help="check the SMS gateway without sending")
    test = sub.add_parser("sms-test", help="send one real test SMS to an allowlisted recipient")
    test.add_argument("--recipient", required=True, help="recipient label or ID")
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
    except (ConfigError, ValueError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    return {"enroll-client": cmd_enroll, "sms-gateway-check": cmd_check, "sms-test": cmd_test}[args.command](settings, args)


if __name__ == "__main__":
    raise SystemExit(main())
