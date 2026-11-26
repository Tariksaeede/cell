"""Run engine for Computer 2: intake, simulation, client fan-out, SMS outbox, expiry and recovery.

[EN] State lives in SQLite, not in memory. ``tick`` is the single worker step; it
     is safe to call repeatedly and after a restart. Reads, refreshes and client
     reconnects never create outputs or SMS jobs.
[TR] Durum bellekte değil SQLite'ta tutulur. ``tick`` tek işçi adımıdır; tekrar
     tekrar ve yeniden başlatmadan sonra çağrılması güvenlidir. Okumalar,
     sayfa yenilemeleri ve istemci yeniden bağlanmaları asla çıktı veya SMS işi
     oluşturmaz.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from pydantic import ValidationError

from cbs_contracts import CONTRACT_VERSION, SOFTWARE_VERSION
from cbs_contracts import commands as c
from cbs_contracts import db as dbutil
from cbs_contracts.alert import Alert, AlertValidationError, content_digest, parse_alert_xml, validate_alert_xml
from cbs_contracts.commands import RunCommand, StopCommand, command_digest
from cbs_contracts.db import transaction
from cbs_contracts.envelope import EnvelopeError, open_envelope, parse_envelope
from cbs_contracts.timeutil import parse_rfc3339, to_rfc3339, utcnow

from . import targeting
from .config import Settings
from .sms import MockSMSDispatcher, SendResult, SmsAmbiguousError, SMSDispatcher, mask_phone, render_sms

log = logging.getLogger("distribution")

CLIENT_CHANNELS = c.CLIENT_KINDS          # billboard, tv, radio
SMS_FAILED_STATES = ("failed", "undelivered", "unknown")


class Reject(Exception):
    """[EN] A request that must have no effect. ``code`` is safe to log and return.
    [TR] Hiçbir etkisi olmaması gereken istek. ``code`` loglanabilir ve döndürülebilir."""

    def __init__(self, status: int, code: str, message: str, extra: dict | None = None):
        super().__init__(code)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


class Engine:
    def __init__(
        self,
        settings: Settings,
        *,
        mock_dispatcher: SMSDispatcher | None = None,
        real_dispatcher: SMSDispatcher | None = None,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.settings = settings
        self.mock_dispatcher = mock_dispatcher or MockSMSDispatcher()
        self.real_dispatcher = real_dispatcher       # [EN] None = real SMS not configured | [TR] None = gerçek SMS ayarlı değil
        self.clock = clock
        self._lock = threading.RLock()
        Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = dbutil.connect(settings.db_path)
        dbutil.migrate(self._conn, "distribution")

    def connect(self) -> sqlite3.Connection:
        return dbutil.connect(self.settings.db_path)

    # ------------------------------------------------------------------ scenarios

    def load_scenarios(self) -> list[str]:
        """Import scenario documents from disk. Old runs keep their own snapshots."""
        loaded = []
        folder = Path(self.settings.scenarios_dir)
        for path in sorted(folder.glob("*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            targeting.validate_scenario(doc)
            body = json.dumps(doc, sort_keys=True)
            digest = content_digest(body.encode("utf-8"))
            with self._lock, transaction(self._conn) as conn:
                row = conn.execute("SELECT digest FROM scenarios WHERE id = ?", (doc["id"],)).fetchone()
                if row is not None and row["digest"] == digest:
                    continue
                conn.execute("DELETE FROM receivers WHERE scenario_id = ?", (doc["id"],))
                conn.execute("DELETE FROM scenarios WHERE id = ?", (doc["id"],))
                conn.execute(
                    "INSERT INTO scenarios (id, name, seed, body_json, digest, loaded_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (doc["id"], doc["name"], int(doc["seed"]), body, digest, to_rfc3339(self.clock())),
                )
                conn.executemany(
                    "INSERT INTO cells (scenario_id, cell_id, polygon_json, available) VALUES (?, ?, ?, ?)",
                    [(doc["id"], cell["id"], json.dumps(cell["polygon"]), int(cell.get("available", True)))
                     for cell in doc["cells"]],
                )
                conn.executemany(
                    "INSERT INTO receivers (scenario_id, receiver_id, kind, cell_id, x, y) VALUES (?, ?, ?, ?, ?, ?)",
                    [(doc["id"], r["id"], r["kind"], r["cell_id"],
                      *(r["position"] if r.get("position") else (None, None))) for r in doc["receivers"]],
                )
            loaded.append(doc["id"])
        return loaded

    @staticmethod
    def scenario(conn: sqlite3.Connection, scenario_id: str) -> dict | None:
        row = conn.execute("SELECT body_json FROM scenarios WHERE id = ?", (scenario_id,)).fetchone()
        return json.loads(row["body_json"]) if row else None

    # ------------------------------------------------------------------ helpers

    def _event(self, conn: sqlite3.Connection, run_id: str, alert_id: str, event_type: str, *, source: str,
               channel: str | None = None, receiver_id: str | None = None, status: str = "ok",
               error_code: str | None = None, detail: dict | None = None, duration_ms: int | None = None,
               dedupe_key: str | None = None, now: datetime) -> str | None:
        """Append a run event inside the caller's transaction. Returns None for a duplicate."""
        sequence = conn.execute(
            "SELECT COALESCE(MAX(sequence), 0) + 1 FROM run_events WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
        event_id = str(uuid.uuid4())
        try:
            conn.execute(
                "INSERT INTO run_events (event_id, run_id, sequence, alert_id, source, channel, receiver_id,"
                " event_type, at, duration_ms, status, error_code, detail_json, dedupe_key)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (event_id, run_id, sequence, alert_id, source, channel, receiver_id, event_type, to_rfc3339(now),
                 duration_ms, status, error_code, json.dumps(detail or {}, sort_keys=True), dedupe_key),
            )
        except sqlite3.IntegrityError:
            if dedupe_key is None:
                raise
            return None
        return event_id

    @staticmethod
    def _delivery(conn: sqlite3.Connection, run_id: str, channel: str, target_id: str, state: str, *,
                  evidence: str | None = None, error_code: str | None = None, now: datetime) -> None:
        stamp = to_rfc3339(now)
        done = stamp if state in ("displayed", "completed", "failed", "skipped") else None
        conn.execute(
            "INSERT INTO channel_deliveries (run_id, channel, target_id, state, evidence, error_code, attempted_at, completed_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (run_id, channel, target_id) DO UPDATE SET state = excluded.state,"
            " evidence = excluded.evidence, error_code = excluded.error_code, completed_at = excluded.completed_at",
            (run_id, channel, target_id, state, evidence, error_code, stamp, done),
        )

    def _reject_log(self, conn: sqlite3.Connection, code: str, body: object) -> None:
        """Record a rejection without storing any payload."""
        message_id = run_id = None
        if isinstance(body, dict):
            message_id = str(body.get("message_id"))[:64] if body.get("message_id") else None
            run_id = str(body.get("run_id"))[:64] if body.get("run_id") else None
        conn.execute("INSERT INTO intake_rejections (at, code, message_id, run_id) VALUES (?, ?, ?, ?)",
                     (to_rfc3339(self.clock()), code, message_id, run_id))
        log.warning("command rejected: %s", code)

    # ------------------------------------------------------------------ intake

    def _open_command(self, conn: sqlite3.Connection, body: object, model):
        """Authenticate, decrypt, check freshness and parse a command. No side effects."""
        try:
            envelope = parse_envelope(body)
            plaintext = open_envelope(envelope, keys=self.settings.payload_keys, now=self.clock(),
                                      max_clock_skew_seconds=self.settings.max_clock_skew_seconds)
        except EnvelopeError as exc:
            self._reject_log(conn, exc.code, body)
            raise Reject(400, exc.code, "Encrypted command was rejected") from None
        try:
            command = model.model_validate_json(plaintext)
        except ValidationError:
            self._reject_log(conn, "invalid_command", body)
            raise Reject(422, "invalid_command", "Command does not match the shared contract") from None
        if command.run_id != envelope.run_id:
            self._reject_log(conn, "run_id_mismatch", body)
            raise Reject(422, "run_id_mismatch", "Envelope and command disagree about the run ID")
        if command.contract_version != CONTRACT_VERSION:
            self._reject_log(conn, "unsupported_contract", body)
            raise Reject(422, "unsupported_contract", "Unsupported contract version")
        return envelope, command

    def _real_sms_block(self, conn: sqlite3.Connection) -> str | None:
        """Why real SMS cannot be used right now, or None if every precondition holds."""
        if not self.settings.sms_real_enabled:
            return "real_sms_disabled"
        if self.real_dispatcher is None:
            return "real_sms_not_configured"
        if conn.execute("SELECT COUNT(*) FROM sms_recipients WHERE enabled = 1").fetchone()[0] == 0:
            return "sms_allowlist_empty"
        return None

    def accept_run(self, conn: sqlite3.Connection, body: object) -> tuple[int, dict]:
        """Validate a run command and durably accept it exactly once."""
        envelope, command = self._open_command(conn, body, RunCommand)
        now = self.clock()
        digest = command_digest(command)

        try:
            alert = validate_alert_xml(command.alert_xml.encode("utf-8"), now=now,
                                       known_senders=self.settings.known_senders)
        except AlertValidationError as exc:
            self._reject_log(conn, "invalid_alert", body)
            raise Reject(422, "invalid_alert", "Alert failed validation on Computer 2",
                         {"issues": [i.as_dict() for i in exc.issues]}) from None
        scenario = self.scenario(conn, command.scenario_id)
        if scenario is None:
            self._reject_log(conn, "unknown_scenario", body)
            raise Reject(422, "unknown_scenario", "Scenario is not loaded on Computer 2")
        try:
            snapshot = targeting.apply_outages(scenario, command.disabled_cells)
        except targeting.ScenarioError as exc:
            self._reject_log(conn, "unknown_cell", body)
            raise Reject(422, "unknown_cell", str(exc)) from None

        with transaction(conn):
            seen = conn.execute("SELECT * FROM accepted_messages WHERE message_id = ?", (envelope.message_id,)).fetchone()
            existing = conn.execute("SELECT run_id, state, command_digest FROM runs WHERE run_id = ?",
                                    (command.run_id,)).fetchone()
            if seen is not None and (seen["digest"] != digest or seen["run_id"] != command.run_id):
                raise Reject(409, "idempotency_conflict", "Message ID was already used with different content")
            if existing is not None:
                if existing["command_digest"] != digest:
                    raise Reject(409, "idempotency_conflict", "Run ID already exists with different content")
                if seen is None:
                    conn.execute(
                        "INSERT INTO accepted_messages (message_id, run_id, kind, digest, accepted_at) VALUES (?, ?, ?, ?, ?)",
                        (envelope.message_id, command.run_id, command.kind, digest, to_rfc3339(now)),
                    )
                # A repeated identical command returns the stored outcome and creates nothing.
                return 200, {"run_id": command.run_id, "state": existing["state"], "repeated": True}

            if "sms" in command.selected_channels and command.sms_mode == "real":
                block = self._real_sms_block(conn)
                if block:
                    raise Reject(409, block, "Real SMS is not available for this run")
            if conn.execute("SELECT 1 FROM runs WHERE state IN ('accepted', 'running')").fetchone():
                raise Reject(409, "run_active", "Another run is active; stop it or wait for expiry")

            conn.execute(
                "INSERT INTO runs (run_id, alert_id, alert_identifier, alert_xml, alert_digest, scenario_id,"
                " scenario_snapshot_json, seed, channels_json, disabled_cells_json, sms_mode, command_digest,"
                " correlation_id, software_version, state, expires_at, accepted_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'accepted', ?, ?)",
                (command.run_id, command.alert_id, alert.identifier, command.alert_xml,
                 content_digest(command.alert_xml.encode("utf-8")), command.scenario_id,
                 json.dumps(snapshot, sort_keys=True), int(snapshot["seed"]),
                 json.dumps(sorted(set(command.selected_channels))), json.dumps(sorted(set(command.disabled_cells))),
                 command.sms_mode, digest, command.correlation_id, SOFTWARE_VERSION,
                 to_rfc3339(alert.expires), to_rfc3339(now)),
            )
            conn.execute(
                "INSERT INTO accepted_messages (message_id, run_id, kind, digest, accepted_at) VALUES (?, ?, ?, ?, ?)",
                (envelope.message_id, command.run_id, command.kind, digest, to_rfc3339(now)),
            )
            self._event(conn, command.run_id, command.alert_id, c.EV_RUN_ACCEPTED, source="intake", now=now,
                        detail={"correlation_id": command.correlation_id, "sms_mode": command.sms_mode})
        return 201, {"run_id": command.run_id, "state": "accepted", "repeated": False}

    def accept_stop(self, conn: sqlite3.Connection, run_id: str, body: object) -> dict:
        envelope, command = self._open_command(conn, body, StopCommand)
        if command.run_id != run_id:
            raise Reject(422, "run_id_mismatch", "Path and command disagree about the run ID")
        now = self.clock()
        digest = command_digest(command)
        with transaction(conn):
            seen = conn.execute("SELECT digest FROM accepted_messages WHERE message_id = ?", (envelope.message_id,)).fetchone()
            if seen is not None and seen["digest"] != digest:
                raise Reject(409, "idempotency_conflict", "Message ID was already used with different content")
            if conn.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone() is None:
                raise Reject(404, "run_not_found", "Run does not exist on Computer 2")
            if seen is None:
                conn.execute(
                    "INSERT INTO accepted_messages (message_id, run_id, kind, digest, accepted_at) VALUES (?, ?, ?, ?, ?)",
                    (envelope.message_id, run_id, command.kind, digest, to_rfc3339(now)),
                )
        self.finalize(run_id, "stopped")
        row = self._conn.execute("SELECT state, summary FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return {"run_id": run_id, "state": row["state"], "summary": row["summary"]}

    # ------------------------------------------------------------------ worker

    def tick(self) -> None:
        """[EN] One worker step: start runs, drain the SMS outbox, poll and reconcile, expire.
        [TR] Tek işçi adımı: çalıştırmaları başlat, SMS kuyruğunu boşalt, durum sor, süresi dolanı kapat."""
        with self._lock:
            now = self.clock()
            for row in self._conn.execute("SELECT run_id FROM runs WHERE state = 'accepted'").fetchall():
                self._start_run(row["run_id"], now)
            self._process_sms(now)
            self._poll_sms_status(now)
            self._reconcile_sms(now)
            for row in self._conn.execute(
                "SELECT run_id FROM runs WHERE state = 'running' AND expires_at <= ?", (to_rfc3339(now),)
            ).fetchall():
                self.finalize(row["run_id"], "completed")

    @staticmethod
    def client_content(alert: Alert) -> dict:
        return {
            "identifier": alert.identifier, "status": alert.status, "event": alert.event,
            "urgency": alert.urgency, "severity": alert.severity, "certainty": alert.certainty,
            "headline": alert.headline, "description": alert.description, "instruction": alert.instruction,
            "area_description": alert.area_description,
            "effective_at": to_rfc3339(alert.effective), "expires_at": to_rfc3339(alert.expires),
        }

    def _start_run(self, run_id: str, now: datetime) -> None:
        """[EN] Apply the selection rule to the run's snapshot and fan out to every selected channel.
        [TR] Seçim kuralını çalıştırmanın anlık görüntüsüne uygular ve seçili her kanala dağıtır."""
        conn = self._conn
        run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        alert = parse_alert_xml(run["alert_xml"].encode("utf-8"))
        if alert.expires <= now:
            with transaction(conn):
                conn.execute("UPDATE runs SET state = 'failed', summary = 'expired-before-start', ended_at = ?"
                             " WHERE run_id = ?", (to_rfc3339(now), run_id))
                self._event(conn, run_id, run["alert_id"], c.EV_RUN_COMPLETED, source="engine", status="failed",
                            error_code="expired_before_start", now=now)
            return
        snapshot = json.loads(run["scenario_snapshot_json"])
        channels = set(json.loads(run["channels_json"]))
        result = targeting.select(snapshot, alert.polygon)
        alert_id = run["alert_id"]

        with transaction(conn):
            conn.execute(
                "UPDATE runs SET state = 'running', started_at = ?, selected_cells_json = ?,"
                " operational_cells_json = ?, metrics_json = ? WHERE run_id = ?",
                (to_rfc3339(now), json.dumps(result.selected_cells), json.dumps(result.operational_cells),
                 json.dumps(result.metrics), run_id),
            )
            self._event(conn, run_id, alert_id, c.EV_RUN_STARTED, source="engine", now=now)
            self._event(conn, run_id, alert_id, c.EV_CELLS_SELECTED, source="targeting", now=now,
                        detail={"selected": list(result.selected_cells), "operational": list(result.operational_cells)})
            for outcome in result.receivers:
                if outcome.channel not in channels or outcome.reason == targeting.REASON_CELL_NOT_SELECTED:
                    continue
                rid, channel = outcome.receiver_id, outcome.channel
                if not outcome.eligible:
                    # [EN] Selected cell is in a simulated outage: a modeled miss, not a client failure.
                    # [TR] Seçili hücre simüle kesintide: istemci hatası değil, modellenmiş bir kaçırma.
                    self._delivery(conn, run_id, channel, rid, "skipped", error_code=outcome.reason, now=now)
                    self._event(conn, run_id, alert_id,
                                c.EV_VIRTUAL_MISSED if outcome.kind == "virtual" else c.EV_CHANNEL_SKIPPED,
                                source="simulator", channel=channel, receiver_id=rid, status="missed",
                                error_code=outcome.reason, detail={"cell_id": outcome.cell_id}, now=now)
                elif outcome.kind == "virtual":
                    self._delivery(conn, run_id, channel, rid, "completed", evidence=c.EVIDENCE_MODELED, now=now)
                    self._event(conn, run_id, alert_id, c.EV_VIRTUAL_RECEIVED, source="simulator", channel=channel,
                                receiver_id=rid, status="modeled",
                                detail={"cell_id": outcome.cell_id, "in_target": outcome.in_target}, now=now)
                else:
                    # [EN] Billboard, TV and radio browser clients: emit the event and wait for a receipt.
                    # [TR] Tabela, TV ve radyo tarayıcı istemcileri: olayı yayınla ve alındı bildirimini bekle.
                    self._delivery(conn, run_id, channel, rid, "attempted", now=now)
                    self._event(conn, run_id, alert_id, c.EV_CLIENT_SHOW, source="engine", channel=channel,
                                receiver_id=rid, status="emitted", detail=self.client_content(alert), now=now)
            if "sms" in channels:
                self._queue_sms(conn, run, alert, result, now)

    # ------------------------------------------------------------------ SMS outbox

    def _queue_sms(self, conn: sqlite3.Connection, run: sqlite3.Row, alert: Alert,
                   result: targeting.TargetingResult, now: datetime) -> None:
        """Insert at most one job per (run, recipient, channel). Called once, when the run starts.

        [EN] A recipient is eligible when the cell it is mapped to is selected AND
             operational (spec 9.2). This is a simulation rule: the phone's real
             carrier cell is unknown and irrelevant.
        [TR] Bir alıcı, bağlı olduğu hücre seçili VE çalışır durumdaysa uygundur
             (şartname 9.2). Bu bir simülasyon kuralıdır: telefonun gerçek
             operatör hücresi bilinmez ve önemsizdir.
        """
        run_id, alert_id, mode = run["run_id"], run["alert_id"], run["sms_mode"]
        operational, selected = set(result.operational_cells), set(result.selected_cells)
        recipients = conn.execute("SELECT * FROM sms_recipients WHERE enabled = 1 ORDER BY rowid").fetchall()
        for recipient in recipients:
            if recipient["cell_id"] in selected and recipient["cell_id"] not in operational:
                self._event(conn, run_id, alert_id, c.EV_CHANNEL_SKIPPED, source="sms", channel="sms",
                            status="skipped", error_code=targeting.REASON_CELL_UNAVAILABLE,
                            detail={"recipient": mask_phone(recipient["phone_e164"]), "cell_id": recipient["cell_id"]},
                            now=now)
        eligible = [r for r in recipients if r["cell_id"] in operational]
        if not eligible:
            self._event(conn, run_id, alert_id, c.EV_CHANNEL_SKIPPED, source="sms", channel="sms", status="skipped",
                        error_code="no_eligible_recipient", now=now)
            return
        limit = self.settings.sms_max_recipients_per_run
        if mode == "real":
            limit = min(limit, self.settings.sms_max_real_sends_per_run)
        body = render_sms(alert, self.settings.sms_max_chars, self.settings.sms_transliterate).body
        dispatcher = self._dispatcher_for(mode)
        for index, recipient in enumerate(eligible):
            masked = mask_phone(recipient["phone_e164"])
            if index >= limit:
                self._event(conn, run_id, alert_id, c.EV_CHANNEL_SKIPPED, source="sms", channel="sms",
                            status="skipped", error_code="recipient_limit",
                            detail={"recipient": masked, "cell_id": recipient["cell_id"]}, now=now)
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO sms_jobs (id, run_id, recipient_id, channel, mode, state, body, dispatcher,"
                " created_at, updated_at) VALUES (?, ?, ?, 'sms', ?, 'pending', ?, ?, ?, ?)",
                (str(uuid.uuid4()), run_id, recipient["id"], mode, body, dispatcher.name if dispatcher else None,
                 to_rfc3339(now), to_rfc3339(now)),
            )
            if cur.rowcount == 1:
                self._delivery(conn, run_id, "sms", recipient["id"], "pending", now=now)
                self._event(conn, run_id, alert_id, c.EV_SMS_QUEUED, source="sms", channel="sms", status="pending",
                            detail={"recipient": masked, "cell_id": recipient["cell_id"], "mode": mode}, now=now)

    def _dispatcher_for(self, mode: str) -> SMSDispatcher | None:
        return self.real_dispatcher if mode == "real" else self.mock_dispatcher

    _JOB_SELECT = (
        "SELECT j.*, r.alert_id, r.expires_at, p.phone_e164, p.enabled, p.cell_id FROM sms_jobs j"
        " JOIN runs r ON r.run_id = j.run_id JOIN sms_recipients p ON p.id = j.recipient_id"
    )

    def _process_sms(self, now: datetime) -> None:
        conn = self._conn
        jobs = conn.execute(self._JOB_SELECT + " WHERE j.state = 'pending' AND r.state = 'running'"
                            " ORDER BY j.created_at").fetchall()
        for job in jobs:
            # [EN] Persist 'submitting' before any network call so a crash can never cause a blind resend.
            # [TR] Ağ çağrısından önce 'submitting' kaydedilir; çökme asla körü körüne tekrar gönderime yol açmaz.
            claimed = conn.execute(
                "UPDATE sms_jobs SET state = 'submitting', submitted_at = ?, updated_at = ?"
                " WHERE id = ? AND state = 'pending'", (to_rfc3339(now), to_rfc3339(now), job["id"]),
            )
            if claimed.rowcount != 1:
                continue
            dispatcher = self._dispatcher_for(job["mode"])
            # [EN] The phone must not send after the warning expired. [TR] Telefon uyarı bittikten sonra göndermemeli.
            ttl = int((parse_rfc3339(job["expires_at"]) - now).total_seconds())
            if job["mode"] == "real" and (dispatcher is None or not self.settings.sms_real_enabled or not job["enabled"]):
                result = SendResult("failed", error_code="real_sms_not_permitted")
            elif ttl <= 0:
                result = SendResult("failed", error_code="alert_expired_before_submit")
            else:
                try:
                    result = dispatcher.send(to=job["phone_e164"], body=job["body"], idempotency_key=job["id"],
                                             ttl_seconds=ttl)
                except SmsAmbiguousError:
                    result = SendResult("unknown", error_code="submission_outcome_unknown")
                except Exception:  # [EN] unexpected: treat as unknown, never as failed-and-retry
                    log.exception("SMS dispatcher raised")
                    result = SendResult("unknown", error_code="dispatcher_error")
            self._apply_sms_result(job, result, "submit", now)

    _SMS_EVIDENCE = {
        "mock": ("completed", "mock_gateway"),
        "accepted": ("attempted", "gateway_accepted"),        # [EN] queued, not yet sent | [TR] sırada, henüz gönderilmedi
        "sent": ("attempted", "provider_sent"),               # [EN] left the SIM | [TR] SIM'den çıktı
        "delivered": ("completed", "provider_delivered"),     # [EN] report, not human observation | [TR] rapor, insan gözlemi değil
        "unknown": ("attempted", None),
    }

    def _apply_sms_result(self, job: sqlite3.Row, result: SendResult, action: str, now: datetime) -> None:
        state = result.normalized
        delivery, evidence = self._SMS_EVIDENCE.get(state, ("failed", None))
        with transaction(self._conn) as conn:
            conn.execute(
                "UPDATE sms_jobs SET state = ?, provider_message_id = COALESCE(?, provider_message_id),"
                " raw_status = ?, error_code = ?, updated_at = ? WHERE id = ?",
                (state, result.provider_message_id, result.raw_status, result.error_code, to_rfc3339(now), job["id"]),
            )
            conn.execute(
                "INSERT INTO sms_attempts (job_id, at, action, raw_status, normalized_status, error_code)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (job["id"], to_rfc3339(now), action, result.raw_status, state, result.error_code),
            )
            # [EN] A person's observation outranks any later provider report. [TR] Bir kişinin gözlemi sonraki sağlayıcı raporundan üstündür.
            if not job["observed_at"]:
                self._delivery(conn, job["run_id"], "sms", job["recipient_id"], delivery, evidence=evidence,
                               error_code=result.error_code, now=now)
            self._event(conn, job["run_id"], job["alert_id"], c.EV_SMS_STATUS, source="sms", channel="sms",
                        status=state, error_code=result.error_code,
                        detail={"mode": job["mode"], "action": action, "cell_id": job["cell_id"],
                                "provider_message_id": result.provider_message_id, "raw_status": result.raw_status},
                        now=now)

    def _poll_sms_status(self, now: datetime) -> None:
        """[EN] Ask the gateway how submitted real messages are progressing (sent, delivered, failed).
        [TR] Gönderilmiş gerçek mesajların durumunu (gönderildi, teslim edildi, başarısız) ağ geçidine sorar.
        Config: ``sms.status_poll_seconds``, ``sms.status_poll_window_minutes``."""
        dispatcher = self.real_dispatcher
        if dispatcher is None or not dispatcher.supports_status_query:
            return
        settings = self.settings
        due = to_rfc3339(now - timedelta(seconds=settings.sms_status_poll_seconds))
        window = to_rfc3339(now - timedelta(seconds=settings.sms_status_poll_window_seconds))
        jobs = self._conn.execute(
            self._JOB_SELECT + " WHERE j.mode = 'real' AND j.state IN ('accepted', 'sent') AND j.needs_review = 0"
            " AND j.submitted_at > ? AND (j.last_polled_at IS NULL OR j.last_polled_at <= ?)", (window, due)
        ).fetchall()
        for job in jobs:
            self._conn.execute("UPDATE sms_jobs SET last_polled_at = ? WHERE id = ?", (to_rfc3339(now), job["id"]))
            try:
                answer = dispatcher.query(provider_message_id=job["provider_message_id"], idempotency_key=job["id"])
            except Exception:
                log.exception("SMS status query raised")
                continue
            if answer is None or (answer.normalized, answer.raw_status) == (job["state"], job["raw_status"]):
                continue            # [EN] nothing new | [TR] yeni bir şey yok
            if answer.normalized == "unknown":
                continue
            self._apply_sms_result(job, answer, "poll", now)

    def _reconcile_sms(self, now: datetime) -> None:
        """[EN] Ask about jobs whose submission outcome is unknown. Never resend.
        [TR] Gönderim sonucu bilinmeyen işleri sorgular. Asla tekrar göndermez."""
        conn = self._conn
        jobs = conn.execute(self._JOB_SELECT + " WHERE j.state = 'unknown' AND j.needs_review = 0").fetchall()
        for job in jobs:
            dispatcher = self._dispatcher_for(job["mode"])
            answer = None
            if dispatcher is not None:
                try:
                    answer = dispatcher.query(provider_message_id=job["provider_message_id"], idempotency_key=job["id"])
                except Exception:
                    log.exception("SMS status query raised")
            if answer is None or answer.normalized == "unknown":
                # [EN] The gateway cannot tell us. A person has to decide; nothing is resent.
                # [TR] Ağ geçidi bilemiyor. Bir kişi karar vermeli; hiçbir şey tekrar gönderilmez.
                with transaction(conn):
                    conn.execute("UPDATE sms_jobs SET needs_review = 1, updated_at = ? WHERE id = ?",
                                 (to_rfc3339(now), job["id"]))
                    self._event(conn, job["run_id"], job["alert_id"], c.EV_SMS_STATUS, source="sms", channel="sms",
                                status="unknown", error_code="operator_review_required",
                                detail={"cell_id": job["cell_id"]}, now=now)
                continue
            self._apply_sms_result(job, answer, "reconcile", now)

    def record_sms_observation(self, conn: sqlite3.Connection, run_id: str, job_id: str, observed_at: datetime,
                               note: str) -> dict:
        """Record that a person saw a real SMS on the test phone.

        [EN] This is the strongest SMS evidence the project can produce and is
             stored separately from what the gateway reported. Mock jobs cannot
             be "observed": nothing reached a phone.
        [TR] Projenin üretebileceği en güçlü SMS kanıtıdır ve ağ geçidinin
             bildirdiğinden ayrı saklanır. Mock işler "gözlemlenemez": hiçbir
             telefona ulaşmadılar.
        """
        job = conn.execute(self._JOB_SELECT + " WHERE j.id = ? AND j.run_id = ?", (job_id, run_id)).fetchone()
        if job is None:
            raise Reject(404, "sms_job_not_found", "No such SMS job for this run")
        if job["mode"] != "real":
            raise Reject(409, "mock_sms_not_observable", "A mock SMS never reaches a phone and cannot be observed")
        if job["state"] in ("pending", "submitting", "failed", "canceled-before-submit"):
            raise Reject(409, "sms_not_submitted", "This SMS was not handed to the gateway")
        submitted = parse_rfc3339(job["submitted_at"]) if job["submitted_at"] else None
        if submitted and observed_at < submitted - timedelta(seconds=self.settings.max_clock_skew_seconds):
            raise Reject(422, "observed_before_submit", "Observation time is before the message was submitted")
        if job["observed_at"]:
            return {"job_id": job_id, "observed_at": job["observed_at"], "already_recorded": True}
        now = self.clock()
        with transaction(conn):
            conn.execute("UPDATE sms_jobs SET observed_at = ?, observation_note = ?, updated_at = ? WHERE id = ?",
                         (to_rfc3339(observed_at), note, to_rfc3339(now), job_id))
            self._delivery(conn, run_id, "sms", job["recipient_id"], "completed",
                           evidence=c.EVIDENCE_MANUAL_OBSERVATION, now=now)
            latency = int((observed_at - submitted) / timedelta(milliseconds=1)) if submitted else None
            self._event(conn, run_id, job["alert_id"], c.EV_SMS_OBSERVED, source="operator", channel="sms",
                        status="observed", duration_ms=latency,
                        detail={"observed_at": to_rfc3339(observed_at), "note": note, "cell_id": job["cell_id"]},
                        now=now)
        return {"job_id": job_id, "observed_at": to_rfc3339(observed_at), "already_recorded": False,
                "submit_to_observation_ms": latency}

    # ------------------------------------------------------------------ end of run

    def finalize(self, run_id: str, end_state: str) -> None:
        """[EN] Clear client outputs, cancel unsent SMS and close the run. Idempotent.
        [TR] İstemci çıktılarını temizler, gönderilmemiş SMS'i iptal eder ve çalıştırmayı kapatır. Tekrarlanabilir."""
        with self._lock:
            conn, now = self._conn, self.clock()
            with transaction(conn):
                run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                if run is None or run["state"] not in c.RUN_ACTIVE_STATES:
                    return
                alert_id = run["alert_id"]
                # [EN] SMS never submitted is canceled. Submitted SMS cannot be recalled.
                # [TR] Hiç gönderilmemiş SMS iptal edilir. Gönderilmiş SMS geri alınamaz.
                for job in conn.execute(
                    "SELECT j.id, j.recipient_id, p.cell_id FROM sms_jobs j JOIN sms_recipients p"
                    " ON p.id = j.recipient_id WHERE j.run_id = ? AND j.state = 'pending'", (run_id,)
                ).fetchall():
                    conn.execute("UPDATE sms_jobs SET state = 'canceled-before-submit', updated_at = ? WHERE id = ?",
                                 (to_rfc3339(now), job["id"]))
                    self._delivery(conn, run_id, "sms", job["recipient_id"], "skipped",
                                   error_code="canceled_before_submit", now=now)
                    self._event(conn, run_id, alert_id, c.EV_SMS_CANCELED, source="sms", channel="sms",
                                status="canceled-before-submit", detail={"cell_id": job["cell_id"]}, now=now)
                for delivery in conn.execute(
                    "SELECT * FROM channel_deliveries WHERE run_id = ? AND state != 'skipped'", (run_id,)
                ).fetchall():
                    if delivery["channel"] not in CLIENT_CHANNELS:
                        continue
                    self._event(conn, run_id, alert_id, c.EV_CLIENT_CLEAR, source="engine",
                                channel=delivery["channel"], receiver_id=delivery["target_id"], status="emitted",
                                detail={"reason": end_state}, now=now)
                    if delivery["state"] == "attempted":
                        # [EN] The client never confirmed display: unavailable for this run.
                        # [TR] İstemci gösterimi hiç onaylamadı: bu çalıştırma için erişilemez.
                        conn.execute("UPDATE channel_deliveries SET state = 'failed', error_code = 'no_receipt',"
                                     " completed_at = ? WHERE id = ?", (to_rfc3339(now), delivery["id"]))
                failed = conn.execute(
                    "SELECT COUNT(*) FROM channel_deliveries WHERE run_id = ? AND state = 'failed'", (run_id,)
                ).fetchone()[0]
                failed += conn.execute(
                    f"SELECT COUNT(*) FROM sms_jobs WHERE run_id = ? AND state IN ({','.join('?' * len(SMS_FAILED_STATES))})",
                    (run_id, *SMS_FAILED_STATES),
                ).fetchone()[0]
                # [EN] One failed channel never fails the whole run. [TR] Tek bir kanal hatası tüm çalıştırmayı başarısız yapmaz.
                summary = end_state if not failed or end_state == "interrupted" else f"{end_state}-with-errors"
                conn.execute("UPDATE runs SET state = ?, summary = ?, ended_at = ? WHERE run_id = ?",
                             (end_state, summary, to_rfc3339(now), run_id))
                event_type = {"completed": c.EV_RUN_COMPLETED, "stopped": c.EV_RUN_STOPPED}.get(end_state, c.EV_RUN_INTERRUPTED)
                self._event(conn, run_id, alert_id, event_type, source="engine", status=summary, now=now)

    def recover(self) -> list[str]:
        """[EN] Startup reconciliation: nothing resumes sending on its own after a restart.
        [TR] Başlangıç uzlaştırması: yeniden başlatmadan sonra hiçbir şey kendiliğinden göndermeye devam etmez."""
        with self._lock:
            conn, now = self._conn, self.clock()
            # [EN] A job caught mid-submission may or may not have reached the gateway.
            # [TR] Gönderim ortasında yakalanan bir iş ağ geçidine ulaşmış da olabilir ulaşmamış da.
            conn.execute("UPDATE sms_jobs SET state = 'unknown', error_code = 'interrupted_during_submit',"
                         " updated_at = ? WHERE state = 'submitting'", (to_rfc3339(now),))
            interrupted = [r["run_id"] for r in conn.execute(
                "SELECT run_id FROM runs WHERE state IN ('accepted', 'running')").fetchall()]
            for run_id in interrupted:
                self.finalize(run_id, "interrupted")
            return interrupted

    # ------------------------------------------------------------------ client receipts

    def record_receipt(self, conn: sqlite3.Connection, receiver_id: str, event_id: str, receipt: str) -> dict:
        """Record an application receipt. The receiver comes from the credential, never from the body."""
        event = conn.execute("SELECT * FROM run_events WHERE event_id = ?", (event_id,)).fetchone()
        if event is None or event["receiver_id"] != receiver_id:
            raise Reject(404, "event_not_found", "No such event for this receiver")
        expected = {"displayed": c.EV_CLIENT_SHOW, "cleared": c.EV_CLIENT_CLEAR}[receipt]
        if event["event_type"] != expected:
            raise Reject(422, "receipt_mismatch", "Receipt type does not match the event")
        now = self.clock()
        elapsed = int((now - parse_rfc3339(event["at"])) / timedelta(milliseconds=1))
        with transaction(conn):
            recorded = self._event(
                conn, event["run_id"], event["alert_id"],
                c.EV_CLIENT_DISPLAYED if receipt == "displayed" else c.EV_CLIENT_CLEARED,
                source="client", channel=event["channel"], receiver_id=receiver_id, status="receipt",
                duration_ms=max(elapsed, 0), detail={"for_event": event_id},
                dedupe_key=f"receipt:{event_id}:{receipt}", now=now,
            )
            if recorded is None:
                return {"recorded": False, "duplicate": True}
            if receipt == "displayed":
                # Only a delivery still waiting for its receipt can become 'displayed'.
                conn.execute(
                    "UPDATE channel_deliveries SET state = 'displayed', evidence = ?, completed_at = ?"
                    " WHERE run_id = ? AND channel = ? AND target_id = ? AND state = 'attempted'",
                    (c.EVIDENCE_APP_RECEIPT, to_rfc3339(now), event["run_id"], event["channel"], receiver_id),
                )
        return {"recorded": True, "duplicate": False}

    # ------------------------------------------------------------------ read models

    def preview(self, conn: sqlite3.Connection, payload: dict) -> dict:
        """What a run would do. Creates nothing."""
        now = self.clock()
        try:
            alert = validate_alert_xml(str(payload.get("alert_xml", "")).encode("utf-8"), now=now,
                                       known_senders=self.settings.known_senders)
        except AlertValidationError as exc:
            raise Reject(422, "invalid_alert", "Alert failed validation on Computer 2",
                         {"issues": [i.as_dict() for i in exc.issues]}) from None
        scenario = self.scenario(conn, str(payload.get("scenario_id")))
        if scenario is None:
            raise Reject(422, "unknown_scenario", "Scenario is not loaded on Computer 2")
        try:
            snapshot = targeting.apply_outages(scenario, list(payload.get("disabled_cells") or []))
        except targeting.ScenarioError as exc:
            raise Reject(422, "unknown_cell", str(exc)) from None
        channels = set(payload.get("selected_channels") or [])
        result = targeting.select(snapshot, alert.polygon)
        warnings: list[dict] = []
        by_channel: dict[str, dict] = {}
        for outcome in result.receivers:
            if outcome.channel not in channels:
                continue
            bucket = by_channel.setdefault(outcome.channel, {"eligible": [], "missed_by_outage": []})
            if outcome.eligible:
                bucket["eligible"].append(outcome.receiver_id)
            elif outcome.reason == targeting.REASON_CELL_UNAVAILABLE:
                bucket["missed_by_outage"].append(outcome.receiver_id)
        for channel in sorted(channels - {"sms"}):
            if not by_channel.get(channel, {}).get("eligible"):
                warnings.append({"channel": channel, "code": "no_eligible_receiver"})

        sms = None
        if "sms" in channels:
            mode = payload.get("sms_mode", "mock")
            rendered = render_sms(alert, self.settings.sms_max_chars, self.settings.sms_transliterate)
            operational, selected = set(result.operational_cells), set(result.selected_cells)
            recipients = []
            for r in conn.execute("SELECT * FROM sms_recipients WHERE enabled = 1 ORDER BY rowid"):
                reason = ("eligible" if r["cell_id"] in operational else
                          targeting.REASON_CELL_UNAVAILABLE if r["cell_id"] in selected else
                          targeting.REASON_CELL_NOT_SELECTED)
                recipients.append({"label": r["label"], "recipient": mask_phone(r["phone_e164"]),
                                   "cell_id": r["cell_id"], "eligible": reason == "eligible", "reason": reason})
            block = self._real_sms_block(conn) if mode == "real" else None
            dispatcher = self.real_dispatcher if mode == "real" else self.mock_dispatcher
            sms = {
                "mode": mode, "dispatcher": dispatcher.name if dispatcher else None,
                "real_available": mode != "real" or block is None, "real_unavailable_reason": block,
                "body": rendered.body, "length": rendered.length, "shortened": rendered.shortened,
                "transliterated": rendered.transliterated, "encoding": rendered.encoding.as_dict(),
                "non_gsm_characters": rendered.non_gsm_characters, "recipients": recipients,
                "max_recipients_per_run": self.settings.sms_max_recipients_per_run,
            }
            if not any(r["eligible"] for r in recipients):
                warnings.append({"channel": "sms", "code": "no_eligible_recipient"})
            if block:
                warnings.append({"channel": "sms", "code": block})
            if rendered.shortened:
                warnings.append({"channel": "sms", "code": "text_shortened"})
            if rendered.encoding.segments > 1:
                warnings.append({"channel": "sms", "code": "multi_part_sms"})
        active = conn.execute("SELECT run_id FROM runs WHERE state IN ('accepted', 'running')").fetchone()
        if active:
            warnings.append({"channel": None, "code": "run_active"})
        return {
            "alert_identifier": alert.identifier, "expires_at": to_rfc3339(alert.expires),
            **result.as_dict(), "channels": by_channel, "sms": sms, "warnings": warnings,
        }

    def status(self, conn: sqlite3.Connection, run_id: str) -> dict | None:
        run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if run is None:
            return None

        def loads(name: str):
            return json.loads(run[name]) if run[name] else None

        deliveries = [dict(r) for r in conn.execute(
            "SELECT channel, target_id, state, evidence, error_code, attempted_at, completed_at"
            " FROM channel_deliveries WHERE run_id = ? ORDER BY channel, target_id", (run_id,))]
        sms_jobs = [
            {"job_id": r["id"], "recipient": mask_phone(r["phone_e164"]), "label": r["label"], "cell_id": r["cell_id"],
             "mode": r["mode"], "dispatcher": r["dispatcher"], "state": r["state"],
             "provider_message_id": r["provider_message_id"], "raw_status": r["raw_status"],
             "error_code": r["error_code"], "needs_review": bool(r["needs_review"]), "submitted_at": r["submitted_at"],
             "observed_at": r["observed_at"], "observation_note": r["observation_note"], "updated_at": r["updated_at"]}
            for r in conn.execute(
                "SELECT j.*, p.phone_e164, p.label, p.cell_id FROM sms_jobs j JOIN sms_recipients p ON p.id = j.recipient_id"
                " WHERE j.run_id = ? ORDER BY j.created_at", (run_id,))
        ]
        events = []
        for r in conn.execute("SELECT * FROM run_events WHERE run_id = ? ORDER BY sequence LIMIT 1000", (run_id,)):
            event = {k: r[k] for k in ("event_id", "sequence", "run_id", "alert_id", "source", "channel",
                                       "receiver_id", "event_type", "at", "duration_ms", "status", "error_code")}
            detail = json.loads(r["detail_json"])
            # [EN] Warning content is already known to Computer 1; keep the event log compact.
            # [TR] Uyarı içeriği Bilgisayar 1'de zaten var; olay günlüğü kısa tutulur.
            event["detail"] = {} if r["event_type"] == c.EV_CLIENT_SHOW else detail
            events.append(event)
        by_channel: dict[str, dict[str, int]] = {}
        for d in deliveries:
            by_channel.setdefault(d["channel"], {}).setdefault(d["state"], 0)
            by_channel[d["channel"]][d["state"]] += 1
        return {
            "run": {
                "run_id": run["run_id"], "alert_id": run["alert_id"], "alert_identifier": run["alert_identifier"],
                "scenario_id": run["scenario_id"], "seed": run["seed"], "state": run["state"],
                "summary": run["summary"], "sms_mode": run["sms_mode"], "channels": loads("channels_json"),
                "disabled_cells": loads("disabled_cells_json"), "selected_cells": loads("selected_cells_json"),
                "operational_cells": loads("operational_cells_json"), "metrics": loads("metrics_json"),
                "expires_at": run["expires_at"], "accepted_at": run["accepted_at"], "started_at": run["started_at"],
                "ended_at": run["ended_at"], "software_version": run["software_version"],
            },
            "channel_counts": by_channel,
            "deliveries": deliveries,
            "sms_jobs": sms_jobs,
            "events": events,
        }


class Worker(threading.Thread):
    """[EN] Single supervised worker. An exception in one tick is logged and the loop continues.
    [TR] Tek denetimli işçi. Bir adımdaki hata loglanır ve döngü devam eder."""

    def __init__(self, engine: Engine):
        super().__init__(name="distribution-worker", daemon=True)
        self._engine = engine
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.wait(self._engine.settings.worker_interval_seconds):
            try:
                self._engine.tick()
            except Exception:
                log.exception("worker tick failed")

    def stop(self) -> None:
        self._stop_event.set()
