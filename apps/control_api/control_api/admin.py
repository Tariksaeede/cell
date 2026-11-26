"""Administrator-only provisioning: accounts, MFA reset, SMS test recipients, audit trail (FR-02)."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from cbs_contracts.db import transaction
from cbs_sms.phone import mask_phone

from . import auth
from .core import ApiError, Context, Session, audit, correlation_id, get_ctx, get_db, require
from .distribution_client import DistributionUnavailable

router = APIRouter(prefix="/api/admin", tags=["admin"])


class NewUser(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    role: str = Field(pattern="^(operator|administrator)$")
    email: str | None = Field(default=None, max_length=254)        # [EN] for email codes | [TR] e-posta kodları için
    phone_e164: str | None = Field(default=None, max_length=24)    # [EN] for SMS codes | [TR] SMS kodları için


class UserPatch(BaseModel):
    disabled: bool | None = None
    role: str | None = Field(default=None, pattern="^(operator|administrator)$")
    email: str | None = Field(default=None, max_length=254)
    phone_e164: str | None = Field(default=None, max_length=24)


class MfaReset(BaseModel):
    totp_code: str = Field(min_length=6, max_length=6)   # the administrator's own current code
    reason: str = Field(min_length=5, max_length=300)    # how the user's identity was verified


class NewRecipient(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    phone_e164: str = Field(min_length=8, max_length=24)
    cell_id: str = Field(min_length=1, max_length=64)      # [EN] simulated cell | [TR] simüle hücre
    consent_confirmed: bool


def _user(db: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise ApiError(404, "user_not_found", "User does not exist")
    return row


def _guard_last_admin(db: sqlite3.Connection, user: sqlite3.Row) -> None:
    if user["role"] != "administrator" or user["disabled"]:
        return
    others = db.execute(
        "SELECT COUNT(*) FROM users WHERE role = 'administrator' AND disabled = 0 AND id != ?", (user["id"],)
    ).fetchone()[0]
    if others == 0:
        raise ApiError(409, "last_administrator", "The last active administrator cannot be disabled or demoted")


@router.get("/users")
def list_users(db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx),
               _: Session = Depends(require("users:manage"))) -> dict:
    rows = db.execute(
        "SELECT u.id, u.username, u.role, u.disabled, u.created_at, u.email, u.phone_e164,"
        " EXISTS (SELECT 1 FROM mfa_credentials m WHERE m.user_id = u.id AND m.confirmed_at IS NOT NULL) AS mfa"
        " FROM users u ORDER BY u.username"
    ).fetchall()
    users = []
    for r in rows:
        user = {**dict(r), "disabled": bool(r["disabled"]), "mfa": bool(r["mfa"])}
        user["phone_e164"] = mask_phone(r["phone_e164"]) if r["phone_e164"] else None
        users.append(user)
    return {"users": users, "mfa_method": ctx.settings.mfa_method}


@router.post("/users", status_code=201)
def create_user(body: NewUser, request: Request, db: sqlite3.Connection = Depends(get_db),
                ctx: Context = Depends(get_ctx), session: Session = Depends(require("users:manage"))) -> dict:
    with transaction(db):
        user_id = auth.create_user(db, ctx, body.username, body.password, body.role, body.email, body.phone_e164)
        audit(db, ctx, "user.create", "ok", actor=session.user_id, target=user_id,
              correlation=correlation_id(request), detail={"role": body.role})
    return {"id": user_id, "username": body.username, "role": body.role}


@router.patch("/users/{user_id}")
def patch_user(user_id: str, body: UserPatch, request: Request, db: sqlite3.Connection = Depends(get_db),
               ctx: Context = Depends(get_ctx), session: Session = Depends(require("users:manage"))) -> dict:
    with transaction(db):
        user = _user(db, user_id)
        changes: dict = {}
        if body.disabled is not None and body.disabled != bool(user["disabled"]):
            if body.disabled:
                _guard_last_admin(db, user)
            db.execute("UPDATE users SET disabled = ? WHERE id = ?", (int(body.disabled), user_id))
            changes["disabled"] = body.disabled
        if body.role is not None and body.role != user["role"]:
            if body.role != "administrator":
                _guard_last_admin(db, user)
            db.execute("UPDATE users SET role = ? WHERE id = ?", (body.role, user_id))
            changes["role"] = body.role
        if body.email is not None or body.phone_e164 is not None:
            email, phone = auth.normalize_contact(body.email if body.email is not None else user["email"],
                                                  body.phone_e164 if body.phone_e164 is not None else user["phone_e164"])
            if (email, phone) != (user["email"], user["phone_e164"]):
                db.execute("UPDATE users SET email = ?, phone_e164 = ? WHERE id = ?", (email, phone, user_id))
                # [EN] Only which fields changed is audited, never the values. [TR] Yalnızca değişen alanlar denetlenir, değerler asla.
                changes["contact"] = sorted(k for k, old, new in (("email", user["email"], email),
                                                                  ("phone", user["phone_e164"], phone)) if old != new)
        if changes:
            # [EN] Disabling, a role change or a contact change ends every existing session for that account.
            # [TR] Devre dışı bırakma, rol veya iletişim değişikliği o hesabın tüm oturumlarını sonlandırır.
            auth.revoke_user_sessions(db, ctx, user_id)
            audit(db, ctx, "user.update", "ok", actor=session.user_id, target=user_id,
                  correlation=correlation_id(request), detail=changes)
    return {"id": user_id, "changes": changes}


@router.post("/users/{user_id}/mfa-reset")
def reset_mfa(user_id: str, body: MfaReset, request: Request, db: sqlite3.Connection = Depends(get_db),
              ctx: Context = Depends(get_ctx), session: Session = Depends(require("users:manage"))) -> dict:
    """Remove a user's second factor so they must enroll again at next login.

    This is not a bypass: the account still cannot reach protected operations
    until a new TOTP enrollment has been confirmed with a correct code.
    """
    corr = correlation_id(request)
    if user_id == session.user_id:
        raise ApiError(409, "self_reset_forbidden", "Another administrator must reset your second factor")
    with transaction(db):
        _user(db, user_id)
        stepped_up = auth.verify_step_up(db, ctx, session, body.totp_code)
        if stepped_up:
            db.execute("DELETE FROM mfa_credentials WHERE user_id = ?", (user_id,))
            db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
            auth.revoke_user_sessions(db, ctx, user_id)
        audit(db, ctx, "user.mfa_reset", "ok" if stepped_up else "step_up_failed", actor=session.user_id,
              target=user_id, correlation=corr, detail={"reason": body.reason} if stepped_up else None)
    if not stepped_up:
        raise ApiError(403, "step_up_failed", "Your own current authenticator code is required")
    return {"id": user_id, "mfa": False}


@router.get("/audit")
def audit_trail(db: sqlite3.Connection = Depends(get_db), _: Session = Depends(require("audit:read"))) -> dict:
    rows = db.execute("SELECT * FROM audit_events ORDER BY id DESC LIMIT 200").fetchall()
    events = []
    for row in rows:
        event = dict(row)
        event["detail"] = json.loads(event.pop("detail_json"))
        events.append(event)
    return {"events": events}


# ---- SMS test recipients live on Computer 2; this is an authorised pass-through ----

def _relay(response):
    return JSONResponse(response.json(), status_code=response.status_code)


@router.get("/test-recipients")
def list_recipients(ctx: Context = Depends(get_ctx), _: Session = Depends(require("recipients:manage"))):
    try:
        return _relay(ctx.distribution.recipients())
    except DistributionUnavailable:
        raise ApiError(503, "distribution_unavailable", "Computer 2 is not reachable") from None


@router.post("/test-recipients")
def add_recipient(body: NewRecipient, request: Request, db: sqlite3.Connection = Depends(get_db),
                  ctx: Context = Depends(get_ctx), session: Session = Depends(require("recipients:manage"))):
    try:
        response = ctx.distribution.add_recipient(body.model_dump())
    except DistributionUnavailable:
        raise ApiError(503, "distribution_unavailable", "Computer 2 is not reachable") from None
    # The phone number itself is never written to the control-side audit trail.
    audit(db, ctx, "recipient.add", "ok" if response.status_code == 201 else "rejected", actor=session.user_id,
          correlation=correlation_id(request), detail={"cell_id": body.cell_id})
    return _relay(response)


@router.get("/sms-gateway")
def sms_gateway_check(ctx: Context = Depends(get_ctx), _: Session = Depends(require("recipients:manage"))):
    """[EN] Ask Computer 2 whether its real SMS dispatcher answers. Sends no SMS.
    [TR] Bilgisayar 2'ye gerçek SMS göndericisinin yanıt verip vermediğini sorar. SMS göndermez."""
    try:
        return _relay(ctx.distribution.sms_gateway_check())
    except DistributionUnavailable:
        raise ApiError(503, "distribution_unavailable", "Computer 2 is not reachable") from None


@router.delete("/test-recipients/{recipient_id}")
def remove_recipient(recipient_id: str, request: Request, db: sqlite3.Connection = Depends(get_db),
                     ctx: Context = Depends(get_ctx), session: Session = Depends(require("recipients:manage"))):
    try:
        response = ctx.distribution.remove_recipient(recipient_id)
    except DistributionUnavailable:
        raise ApiError(503, "distribution_unavailable", "Computer 2 is not reachable") from None
    audit(db, ctx, "recipient.remove", "ok" if response.status_code == 200 else "rejected", actor=session.user_id,
          target=recipient_id, correlation=correlation_id(request))
    return _relay(response)
