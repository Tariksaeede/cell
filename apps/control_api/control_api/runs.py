"""Run preview, launch, stop and status (Computer 1 side of FR-07, FR-11, FR-12, FR-13)."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from cbs_contracts import CONTRACT_VERSION
from cbs_contracts.alert import AlertValidationError, validate_alert_xml
from cbs_contracts.commands import ALL_CHANNELS, RunCommand, StopCommand, command_bytes, command_digest
from cbs_contracts.db import transaction
from cbs_contracts.envelope import seal
from cbs_contracts.timeutil import to_rfc3339

from .alerts import load_alert, refresh_expiry
from .core import ApiError, Context, Session, audit, correlation_id, get_ctx, get_db, require
from .distribution_client import DistributionUnavailable

router = APIRouter(prefix="/api", tags=["runs"])


class ObservationRequest(BaseModel):
    observed_at: str = Field(max_length=40)
    note: str = Field(default="", max_length=300)


class RunRequest(BaseModel):
    alert_id: str = Field(max_length=64)
    channels: list[str] = Field(min_length=1, max_length=6)
    sms_mode: str = Field(default="mock", pattern="^(mock|real)$")
    confirm_real_sms: bool = False
    disabled_cells: list[str] = Field(default_factory=list, max_length=64)


def _reserve_nonce(db: sqlite3.Connection, ctx: Context):
    def reserve(key_id: str, nonce: bytes) -> bool:
        try:
            db.execute("INSERT INTO nonce_log (key_id, nonce, used_at) VALUES (?, ?, ?)",
                       (key_id, nonce, to_rfc3339(ctx.now())))
            return True
        except sqlite3.IntegrityError:
            return False

    return reserve


def _seal(db: sqlite3.Connection, ctx: Context, run_id: str, command) -> dict:
    s = ctx.settings
    envelope = seal(key=s.payload_key, key_id=s.payload_key_id, run_id=run_id, plaintext=command_bytes(command),
                    now=ctx.now(), ttl_seconds=s.envelope_ttl_seconds, reserve_nonce=_reserve_nonce(db, ctx))
    return envelope.model_dump()


def _valid_alert_xml(db: sqlite3.Connection, ctx: Context, alert_id: str) -> tuple[sqlite3.Row, str]:
    """Return the alert and its XML only if it is valid and unexpired right now."""
    refresh_expiry(db, ctx)
    row, version = load_alert(db, alert_id)
    if row["status"] == "expired":
        raise ApiError(409, "alert_expired", "An expired alert cannot start a run")
    if row["status"] != "valid" or version["xml"] is None:
        raise ApiError(409, "alert_not_valid", "Only a validated alert can start a run")
    try:
        validate_alert_xml(version["xml"].encode("utf-8"), now=ctx.now(), known_senders=ctx.settings.known_senders)
    except AlertValidationError as exc:
        raise ApiError(409, "alert_not_valid", "Alert no longer validates",
                       {"issues": [i.as_dict() for i in exc.issues]}) from None
    return row, version["xml"]


def _check_channels(channels: list[str]) -> tuple[str, ...]:
    unknown = sorted(set(channels) - set(ALL_CHANNELS))
    if unknown:
        raise ApiError(422, "unknown_channel", f"Unknown channel: {', '.join(unknown)}")
    return tuple(sorted(set(channels)))


def _remote_error(response) -> ApiError:
    try:
        error = response.json().get("error", {})
    except ValueError:
        error = {}
    status = response.status_code if response.status_code in (404, 409, 422) else 502
    return ApiError(status, error.get("code", "distribution_error"),
                    error.get("message", "Computer 2 rejected the request"))


def _unavailable() -> ApiError:
    return ApiError(503, "distribution_unavailable", "Computer 2 is not reachable")


@router.get("/scenario")
def scenario(ctx: Context = Depends(get_ctx), _: Session = Depends(require("scenario:read"))) -> dict:
    try:
        response = ctx.distribution.scenario(ctx.settings.scenario_id)
    except DistributionUnavailable:
        raise _unavailable() from None
    if response.status_code != 200:
        raise _remote_error(response)
    return response.json()


@router.post("/runs/preview")
def preview(body: RunRequest, db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
            _: Session = Depends(require("runs:launch"))) -> dict:
    """Side-effect-free estimate of cells, receivers and the exact SMS text for the next run."""
    channels = _check_channels(body.channels)
    _, xml = _valid_alert_xml(db, ctx, body.alert_id)
    try:
        response = ctx.distribution.preview({
            "scenario_id": ctx.settings.scenario_id, "alert_xml": xml, "selected_channels": list(channels),
            "sms_mode": body.sms_mode, "disabled_cells": sorted(set(body.disabled_cells)),
        })
    except DistributionUnavailable:
        raise _unavailable() from None
    if response.status_code != 200:
        raise _remote_error(response)
    return response.json()


def _dispatch(db: sqlite3.Connection, ctx: Context, run_id: str, command: RunCommand) -> tuple[str, dict | None, str | None]:
    """Send the run command with a bounded retry. Returns (state, remote body, reject code)."""
    s = ctx.settings
    for attempt in range(s.dispatch_attempts):
        db.execute("UPDATE dispatches SET attempts = attempts + 1 WHERE run_id = ?", (run_id,))
        try:
            # Each attempt is a fresh envelope (new message ID and nonce) for the same run ID.
            response = ctx.distribution.submit_run(_seal(db, ctx, run_id, command))
        except DistributionUnavailable:
            if attempt + 1 < s.dispatch_attempts:
                time.sleep(0.2 * (attempt + 1))
            continue
        if response.status_code in (200, 201):
            return "accepted", response.json(), None
        if response.status_code >= 500:
            continue
        try:
            code = response.json().get("error", {}).get("code", "rejected")
        except ValueError:
            code = "rejected"
        return "rejected", None, code
    return "unavailable", None, None


@router.post("/runs")
def launch(body: RunRequest, request: Request, idempotency_key: str = Header(min_length=8, max_length=64),
           db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
           session: Session = Depends(require("runs:launch"))):
    """Start a run. Repeating a request with the same Idempotency-Key retries the same run ID."""
    channels = _check_channels(body.channels)
    corr = correlation_id(request)
    if body.sms_mode == "real" and "sms" in channels and not body.confirm_real_sms:
        raise ApiError(422, "real_sms_confirmation_required", "Real SMS must be confirmed explicitly for this run")
    sms_mode = body.sms_mode if "sms" in channels else "mock"

    existing = db.execute("SELECT * FROM dispatches WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
    if existing is None:
        row, xml = _valid_alert_xml(db, ctx, body.alert_id)
        run_id = str(uuid.uuid4())
        alert_version = row["current_version"]
    else:
        run_id = existing["run_id"]
        stored = json.loads(existing["command_json"])
        xml, alert_version = stored["alert_xml"], existing["alert_version"]
        if existing["alert_id"] != body.alert_id:
            raise ApiError(409, "idempotency_conflict", "This Idempotency-Key was used for a different run")

    command = RunCommand(
        contract_version=CONTRACT_VERSION, alert_id=body.alert_id, run_id=run_id,
        scenario_id=ctx.settings.scenario_id, selected_channels=channels, sms_mode=sms_mode,
        disabled_cells=tuple(sorted(set(body.disabled_cells))), correlation_id=corr, alert_xml=xml,
    )
    digest = command_digest(command)

    if existing is not None:
        if existing["command_digest"] != digest:
            raise ApiError(409, "idempotency_conflict", "This Idempotency-Key was used with different run content")
        if existing["state"] == "accepted":
            return {"run_id": run_id, "state": "accepted", "repeated": True}
        if existing["state"] == "rejected":
            raise ApiError(409, existing["reject_code"] or "rejected", "Computer 2 rejected this run")
    else:
        with transaction(db):
            db.execute(
                "INSERT INTO dispatches (run_id, idempotency_key, alert_id, alert_version, command_digest,"
                " command_json, state, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, 'created', ?, ?)",
                (run_id, idempotency_key, body.alert_id, alert_version, digest,
                 json.dumps(command.model_dump(mode="json")), session.user_id, to_rfc3339(ctx.now())),
            )
            audit(db, ctx, "run.launch", "requested", actor=session.user_id, target=run_id, correlation=corr,
                  detail={"channels": list(channels), "sms_mode": sms_mode, "disabled_cells": list(command.disabled_cells)})
            if sms_mode == "real":
                audit(db, ctx, "sms.real_authorized", "confirmed", actor=session.user_id, target=run_id, correlation=corr)

    state, remote, reject_code = _dispatch(db, ctx, run_id, command)
    with transaction(db):
        db.execute("UPDATE dispatches SET state = ?, reject_code = ? WHERE run_id = ?", (state, reject_code, run_id))
        audit(db, ctx, "run.dispatch", state, actor=session.user_id, target=run_id, correlation=corr,
              detail={"reject_code": reject_code} if reject_code else None)
    if state == "accepted":
        return JSONResponse({"run_id": run_id, "state": "accepted", "repeated": bool(remote.get("repeated"))}, status_code=201)
    if state == "rejected":
        raise ApiError(409, reject_code or "rejected", "Computer 2 rejected this run", {"run_id": run_id})
    raise ApiError(503, "distribution_unavailable",
                   "Computer 2 is not reachable. Repeat the request with the same Idempotency-Key to retry this run.",
                   {"run_id": run_id})


@router.post("/runs/{run_id}/stop")
def stop(run_id: str, request: Request, db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
         session: Session = Depends(require("runs:stop"))) -> dict:
    if db.execute("SELECT 1 FROM dispatches WHERE run_id = ?", (run_id,)).fetchone() is None:
        raise ApiError(404, "run_not_found", "Run does not exist")
    corr = correlation_id(request)
    command = StopCommand(contract_version=CONTRACT_VERSION, run_id=run_id, correlation_id=corr)
    try:
        response = ctx.distribution.stop_run(run_id, _seal(db, ctx, run_id, command))
    except DistributionUnavailable:
        audit(db, ctx, "run.stop", "unavailable", actor=session.user_id, target=run_id, correlation=corr)
        raise _unavailable() from None
    if response.status_code != 200:
        audit(db, ctx, "run.stop", "rejected", actor=session.user_id, target=run_id, correlation=corr)
        raise _remote_error(response)
    audit(db, ctx, "run.stop", "ok", actor=session.user_id, target=run_id, correlation=corr)
    return response.json()


@router.get("/runs")
def list_runs(db: sqlite3.Connection = Depends(get_db), _: Session = Depends(require("runs:read"))) -> dict:
    rows = db.execute(
        "SELECT d.run_id, d.alert_id, a.identifier, d.state, d.reject_code, d.created_at, d.last_status_json"
        " FROM dispatches d JOIN alerts a ON a.id = d.alert_id ORDER BY d.created_at DESC LIMIT 100"
    ).fetchall()
    runs = []
    for row in rows:
        cached = json.loads(row["last_status_json"]) if row["last_status_json"] else None
        runs.append({
            "run_id": row["run_id"], "alert_id": row["alert_id"], "identifier": row["identifier"],
            "dispatch_state": row["state"], "reject_code": row["reject_code"], "created_at": row["created_at"],
            "run_state": cached["run"]["state"] if cached else None,
            "summary": cached["run"]["summary"] if cached else None,
        })
    return {"runs": runs}


@router.get("/runs/{run_id}")
def run_status(run_id: str, db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
               _: Session = Depends(require("runs:read"))) -> dict:
    """Replicated per-channel status from Computer 2, falling back to the last copy if it is unreachable."""
    row = db.execute("SELECT * FROM dispatches WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise ApiError(404, "run_not_found", "Run does not exist")
    base = {"run_id": run_id, "dispatch_state": row["state"], "reject_code": row["reject_code"],
            "alert_id": row["alert_id"]}
    if row["state"] != "accepted":
        return {**base, "status": None, "stale": False}
    try:
        response = ctx.distribution.run_status(run_id)
    except DistributionUnavailable:
        cached = json.loads(row["last_status_json"]) if row["last_status_json"] else None
        return {**base, "status": cached, "stale": True, "status_at": row["last_status_at"]}
    if response.status_code != 200:
        raise _remote_error(response)
    status = response.json()
    now = to_rfc3339(ctx.now())
    db.execute("UPDATE dispatches SET last_status_json = ?, last_status_at = ? WHERE run_id = ?",
               (json.dumps(status), now, run_id))
    return {**base, "status": status, "stale": False, "status_at": now}


@router.get("/runs/{run_id}/events")
def run_events(run_id: str, db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
               session: Session = Depends(require("runs:read"))) -> dict:
    result = run_status(run_id, db, ctx, session)
    status = result["status"] or {}
    return {"run_id": run_id, "stale": result["stale"], "events": status.get("events", [])}


@router.post("/runs/{run_id}/sms-jobs/{job_id}/observation")
def record_observation(run_id: str, job_id: str, body: ObservationRequest, request: Request,
                       db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
                       session: Session = Depends(require("runs:launch"))) -> dict:
    """[EN] Record when a person saw the real SMS on the test phone (manual evidence).
    [TR] Bir kişinin gerçek SMS'i test telefonunda ne zaman gördüğünü kaydeder (elle kanıt)."""
    corr = correlation_id(request)
    try:
        response = ctx.distribution.record_observation(run_id, job_id, body.model_dump())
    except DistributionUnavailable:
        raise _unavailable() from None
    audit(db, ctx, "sms.observation", "ok" if response.status_code == 200 else "rejected", actor=session.user_id,
          target=run_id, correlation=corr, detail={"job_id": job_id})
    if response.status_code != 200:
        raise _remote_error(response)
    return response.json()
