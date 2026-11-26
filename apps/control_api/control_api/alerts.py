"""Manual warning entry, project XML generation/validation and alert history (FR-03, FR-04)."""

from __future__ import annotations

import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import get_args

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from cbs_contracts.alert import (
    Alert, AlertValidationError, Certainty, Issue, Severity, Status, Urgency, alert_to_xml, content_digest,
    semantic_issues, validate_alert_xml,
)
from cbs_contracts.db import transaction
from cbs_contracts.timeutil import parse_rfc3339, to_rfc3339

from .core import ApiError, Context, Session, audit, correlation_id, get_ctx, get_db, require

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


class AlertInput(BaseModel):
    """Operator form data. Deliberately loose: detailed rules produce field-level issues."""

    status: str = Field(default="Test", max_length=20)
    event: str = Field(max_length=4000)
    urgency: str = Field(max_length=20)
    severity: str = Field(max_length=20)
    certainty: str = Field(max_length=20)
    headline: str = Field(max_length=4000)
    description: str = Field(default="", max_length=8000)
    instruction: str = Field(max_length=8000)
    effective: str | None = Field(default=None, max_length=40)
    expires: str | None = Field(default=None, max_length=40)
    valid_minutes: int | None = Field(default=None, ge=1, le=24 * 60)
    area_description: str = Field(max_length=4000)
    polygon: list[tuple[float, float]] = Field(max_length=1024)


def build_alert(data: AlertInput, *, identifier: str, sender: str, now: datetime) -> tuple[Alert | None, list[Issue]]:
    """Map form input to the canonical alert, collecting field-level issues."""
    issues: list[Issue] = []
    now = now.replace(microsecond=0)

    def when(name: str, value: str | None, default: datetime | None) -> datetime | None:
        if value is None:
            return default
        try:
            return parse_rfc3339(value)
        except ValueError:
            issues.append(Issue(name, "invalid_time", f"{name} must be a UTC RFC 3339 timestamp ending in Z"))
            return None

    effective = when("effective", data.effective, now)
    default_expiry = (effective or now) + timedelta(minutes=data.valid_minutes) if data.valid_minutes else None
    expires = when("expires", data.expires, default_expiry)
    if expires is None and not any(i.field == "expires" for i in issues):
        issues.append(Issue("expires", "required", "expires or valid_minutes is required"))
    # Report every bad field in one pass so the operator can fix the form in one go.
    for name in ("event", "headline", "instruction", "area_description"):
        if not getattr(data, name).strip():
            issues.append(Issue(name, "required", f"{name} must not be empty"))
    for name, allowed in (("status", get_args(Status)), ("urgency", get_args(Urgency)),
                          ("severity", get_args(Severity)), ("certainty", get_args(Certainty))):
        if getattr(data, name) not in allowed:
            issues.append(Issue(name, "invalid_value", f"{name} must be one of: {', '.join(allowed)}"))
    if issues:
        return None, issues
    try:
        alert = Alert(
            identifier=identifier, sender=sender, sent=now, status=data.status, event=data.event.strip(),
            urgency=data.urgency, severity=data.severity, certainty=data.certainty,
            headline=data.headline.strip(), description=data.description.strip(),
            instruction=data.instruction.strip(), effective=effective, expires=expires,
            area_description=data.area_description.strip(), polygon=tuple(data.polygon),
        )
    except ValidationError as exc:
        for err in exc.errors():
            field = str(err["loc"][0]) if err["loc"] else "alert"
            issues.append(Issue(field, "invalid_value", err["msg"]))
        return None, issues
    return alert, issues


def generate_validated_xml(alert: Alert, *, now: datetime, known_senders: frozenset[str]) -> tuple[bytes | None, list[Issue]]:
    """Semantic check, serialise, then validate the produced XML exactly as Computer 2 will."""
    issues = semantic_issues(alert, now=now, known_senders=known_senders)
    if issues:
        return None, issues
    try:
        xml = alert_to_xml(alert)
    except ValueError as exc:
        return None, [Issue("xml", "unserialisable", str(exc)[:200])]
    try:
        validate_alert_xml(xml, now=now, known_senders=known_senders)
    except AlertValidationError as exc:
        return None, exc.issues
    return xml, []


def _summary(row: sqlite3.Row, version: sqlite3.Row) -> dict:
    data = json.loads(version["input_json"])
    return {
        "id": row["id"],
        "identifier": row["identifier"],
        "status": row["status"],
        "version": row["current_version"],
        "created_at": row["created_at"],
        "event": data.get("event"),
        "severity": data.get("severity"),
        "headline": data.get("headline"),
        "expires": data.get("resolved_expires"),
        "issues": json.loads(version["issues_json"]),
    }


def refresh_expiry(db: sqlite3.Connection, ctx: Context) -> None:
    """Move valid alerts whose expiry has passed to the expired state."""
    now = ctx.now()
    for row in db.execute(
        "SELECT a.id, v.input_json FROM alerts a JOIN alert_versions v"
        " ON v.alert_id = a.id AND v.version = a.current_version WHERE a.status = 'valid'"
    ).fetchall():
        expires = json.loads(row["input_json"]).get("resolved_expires")
        if expires and parse_rfc3339(expires) <= now:
            db.execute("UPDATE alerts SET status = 'expired' WHERE id = ? AND status = 'valid'", (row["id"],))


def load_alert(db: sqlite3.Connection, alert_id: str) -> tuple[sqlite3.Row, sqlite3.Row]:
    row = db.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
    if row is None:
        raise ApiError(404, "alert_not_found", "Alert does not exist")
    version = db.execute(
        "SELECT * FROM alert_versions WHERE alert_id = ? AND version = ?", (alert_id, row["current_version"])
    ).fetchone()
    return row, version


@router.get("")
def list_alerts(db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
                _: Session = Depends(require("alerts:read"))) -> dict:
    refresh_expiry(db, ctx)
    rows = db.execute("SELECT * FROM alerts ORDER BY created_at DESC LIMIT 200").fetchall()
    return {"alerts": [_summary(*load_alert(db, r["id"])) for r in rows]}


@router.post("")
def create_alert(body: AlertInput, request: Request, db: sqlite3.Connection = Depends(get_db),
                 ctx: Context = Depends(get_ctx), session: Session = Depends(require("alerts:write"))):
    now = ctx.now()
    identifier = f"TEST-{now:%Y%m%d}-{secrets.token_hex(3).upper()}"
    alert, issues = build_alert(body, identifier=identifier, sender=ctx.settings.sender, now=now)
    xml: bytes | None = None
    if alert is not None:
        xml, issues = generate_validated_xml(alert, now=now, known_senders=ctx.settings.known_senders)
    stored_input = body.model_dump()
    stored_input["resolved_expires"] = to_rfc3339(alert.expires) if alert else None
    alert_id = str(uuid.uuid4())
    status = "valid" if xml is not None else "rejected"
    with transaction(db):
        db.execute(
            "INSERT INTO alerts (id, identifier, status, current_version, created_by, created_at) VALUES (?, ?, ?, 1, ?, ?)",
            (alert_id, identifier, status, session.user_id, to_rfc3339(now)),
        )
        db.execute(
            "INSERT INTO alert_versions (alert_id, version, input_json, xml, xml_digest, issues_json, created_at)"
            " VALUES (?, 1, ?, ?, ?, ?, ?)",
            (alert_id, json.dumps(stored_input), xml.decode("utf-8") if xml else None,
             content_digest(xml) if xml else None, json.dumps([i.as_dict() for i in issues]), to_rfc3339(now)),
        )
        audit(db, ctx, "alert.create", status, actor=session.user_id, target=alert_id,
              correlation=correlation_id(request), detail={"issue_codes": sorted({i.code for i in issues})})
    payload = {"id": alert_id, "identifier": identifier, "status": status, "issues": [i.as_dict() for i in issues]}
    return JSONResponse(payload, status_code=201 if status == "valid" else 422)


@router.get("/{alert_id}")
def get_alert(alert_id: str, db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
              _: Session = Depends(require("alerts:read"))) -> dict:
    refresh_expiry(db, ctx)
    row, version = load_alert(db, alert_id)
    return {**_summary(row, version), "input": json.loads(version["input_json"]), "xml": version["xml"],
            "xml_digest": version["xml_digest"]}


@router.post("/{alert_id}/validate")
def revalidate(alert_id: str, request: Request, db: sqlite3.Connection = Depends(get_db),
               ctx: Context = Depends(get_ctx), session: Session = Depends(require("alerts:write"))) -> dict:
    """Re-run schema and semantic validation on the stored XML against the current time."""
    row, version = load_alert(db, alert_id)
    if version["xml"] is None:
        return {"id": alert_id, "status": row["status"], "issues": json.loads(version["issues_json"])}
    issues: list[Issue] = []
    try:
        validate_alert_xml(version["xml"].encode("utf-8"), now=ctx.now(), known_senders=ctx.settings.known_senders)
    except AlertValidationError as exc:
        issues = exc.issues
    if not issues:
        status = "valid"
    elif all(i.code == "expired" for i in issues):
        status = "expired"
    else:
        status = "rejected"
    with transaction(db):
        db.execute("UPDATE alerts SET status = ? WHERE id = ?", (status, alert_id))
        audit(db, ctx, "alert.validate", status, actor=session.user_id, target=alert_id,
              correlation=correlation_id(request))
    return {"id": alert_id, "status": status, "issues": [i.as_dict() for i in issues]}
