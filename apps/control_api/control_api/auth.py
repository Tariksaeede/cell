"""Password + TOTP login (FR-01).

Flow: password -> short-lived restricted challenge -> TOTP (or recovery code)
-> rotated full session. Only the full session unlocks protected APIs.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from datetime import timedelta

import segno
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from cbs_contracts.db import transaction
from cbs_contracts.timeutil import to_rfc3339

from . import security
from .core import (
    PREAUTH_COOKIE, SESSION_COOKIE, ApiError, Context, Session, audit, correlation_id,
    full_session, get_ctx, get_db, load_session, preauth_session,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class CodeBody(BaseModel):
    code: str | None = Field(default=None, max_length=12)
    recovery_code: str | None = Field(default=None, max_length=40)


# ---- helpers ---------------------------------------------------------------

def _source(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _throttled(db: sqlite3.Connection, ctx: Context, key: str, limit: int) -> bool:
    since = to_rfc3339(ctx.now() - timedelta(seconds=ctx.settings.throttle_window_seconds))
    count = db.execute("SELECT COUNT(*) FROM auth_attempts WHERE scope_key = ? AND at > ?", (key, since)).fetchone()[0]
    return count >= limit


def _check_throttle(db: sqlite3.Connection, ctx: Context, username: str, source: str) -> None:
    s = ctx.settings
    if _throttled(db, ctx, f"acct:{username.lower()}", s.throttle_account_limit) or _throttled(
        db, ctx, f"src:{source}", s.throttle_source_limit
    ):
        raise ApiError(429, "too_many_attempts", "Too many failed attempts. Try again later.")


def _record_failure(db: sqlite3.Connection, ctx: Context, username: str, source: str) -> None:
    now = to_rfc3339(ctx.now())
    db.executemany(
        "INSERT INTO auth_attempts (scope_key, at) VALUES (?, ?)",
        [(f"acct:{username.lower()}", now), (f"src:{source}", now)],
    )


def _set_cookie(response: Response, ctx: Context, name: str, token: str, max_age: int) -> None:
    response.set_cookie(
        name, token, max_age=max_age, path="/", httponly=True, samesite="strict", secure=ctx.settings.cookie_secure
    )


def _clear_cookie(response: Response, ctx: Context, name: str) -> None:
    response.delete_cookie(name, path="/", httponly=True, samesite="strict", secure=ctx.settings.cookie_secure)


def _create_session(db: sqlite3.Connection, ctx: Context, user_id: str, kind: str) -> tuple[str, str]:
    token, csrf = security.new_token(), security.new_token()
    now = ctx.now()
    ttl = ctx.settings.preauth_ttl_seconds if kind == "preauth" else ctx.settings.session_absolute_seconds
    db.execute(
        "INSERT INTO sessions (token_hash, user_id, kind, csrf_token, created_at, last_seen_at, expires_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (security.hash_token(token), user_id, kind, csrf, to_rfc3339(now), to_rfc3339(now),
         to_rfc3339(now + timedelta(seconds=ttl))),
    )
    return token, csrf


def revoke_user_sessions(db: sqlite3.Connection, ctx: Context, user_id: str) -> None:
    db.execute(
        "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
        (to_rfc3339(ctx.now()), user_id),
    )


def _promote(db: sqlite3.Connection, ctx: Context, challenge: Session, response: Response) -> dict:
    """Retire the challenge and issue a brand-new full session (session rotation)."""
    db.execute("UPDATE sessions SET revoked_at = ? WHERE token_hash = ?", (to_rfc3339(ctx.now()), challenge.token_hash))
    token, csrf = _create_session(db, ctx, challenge.user_id, "full")
    _clear_cookie(response, ctx, PREAUTH_COOKIE)
    _set_cookie(response, ctx, SESSION_COOKIE, token, ctx.settings.session_absolute_seconds)
    return {"csrf_token": csrf, "user": _user_view(challenge, full=True)}


def _user_view(session: Session, *, full: bool) -> dict:
    return {
        "id": session.user_id,
        "username": session.username,
        "role": session.role,
        "permissions": sorted(session.permissions) if full else [],
    }


def _mfa_failure(db: sqlite3.Connection, ctx: Context, challenge: Session, request: Request, action: str) -> ApiError:
    """Count a wrong code against the challenge; revoke the challenge at the limit."""
    _record_failure(db, ctx, challenge.username, _source(request))
    db.execute("UPDATE sessions SET failed_attempts = failed_attempts + 1 WHERE token_hash = ?", (challenge.token_hash,))
    failures = db.execute("SELECT failed_attempts FROM sessions WHERE token_hash = ?", (challenge.token_hash,)).fetchone()[0]
    locked = failures >= ctx.settings.preauth_max_failures
    if locked:
        db.execute("UPDATE sessions SET revoked_at = ? WHERE token_hash = ?", (to_rfc3339(ctx.now()), challenge.token_hash))
    audit(db, ctx, action, "challenge_locked" if locked else "invalid_code", actor=challenge.user_id,
          correlation=correlation_id(request))
    if locked:
        return ApiError(401, "challenge_locked", "Too many wrong codes. Sign in again.")
    return ApiError(401, "invalid_code", "The code is not valid")


def _accept_totp(db: sqlite3.Connection, ctx: Context, user_id: str, code: str, *, confirmed: bool) -> bool:
    """Check a TOTP code and atomically burn its time step so it cannot be reused."""
    row = db.execute("SELECT * FROM mfa_credentials WHERE user_id = ?", (user_id,)).fetchone()
    if row is None or (row["confirmed_at"] is not None) != confirmed:
        return False
    s = ctx.settings
    secret = security.decrypt_totp_secret(s.totp_enc_key, user_id, row["secret_encrypted"])
    step = security.matching_totp_step(secret, code, ctx.now().timestamp(), s.totp_step_seconds, s.totp_tolerance_steps)
    if step is None:
        return False
    cur = db.execute(
        "UPDATE mfa_credentials SET last_accepted_step = ? WHERE user_id = ? AND last_accepted_step < ?",
        (step, user_id, step),
    )
    return cur.rowcount == 1


def verify_step_up(db: sqlite3.Connection, ctx: Context, session: Session, code: str) -> bool:
    """Fresh TOTP check for a sensitive administrator action."""
    return _accept_totp(db, ctx, session.user_id, code, confirmed=True)


# ---- endpoints -------------------------------------------------------------

@router.post("/login")
def login(body: LoginBody, request: Request, response: Response,
          db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    source = _source(request)
    _check_throttle(db, ctx, body.username, source)
    user = db.execute("SELECT * FROM users WHERE username = ?", (body.username,)).fetchone()
    ok = security.verify_password(user["password_hash"] if user else None, body.password)
    if not ok or user["disabled"]:
        _record_failure(db, ctx, body.username, source)
        audit(db, ctx, "auth.login", "failed", actor=user["id"] if user else None, correlation=correlation_id(request))
        raise ApiError(401, "invalid_credentials", "Username or password is not valid")
    with transaction(db):
        # A new password login supersedes any earlier unfinished challenge.
        db.execute(
            "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND kind = 'preauth' AND revoked_at IS NULL",
            (to_rfc3339(ctx.now()), user["id"]),
        )
        token, _ = _create_session(db, ctx, user["id"], "preauth")
        audit(db, ctx, "auth.login", "password_ok", actor=user["id"], correlation=correlation_id(request))
    enrolled = db.execute(
        "SELECT 1 FROM mfa_credentials WHERE user_id = ? AND confirmed_at IS NOT NULL", (user["id"],)
    ).fetchone()
    _clear_cookie(response, ctx, SESSION_COOKIE)
    _set_cookie(response, ctx, PREAUTH_COOKIE, token, ctx.settings.preauth_ttl_seconds)
    return {"next": "mfa_verify" if enrolled else "mfa_enroll"}


@router.post("/mfa/enroll")
def mfa_enroll(request: Request, challenge: Session = Depends(preauth_session),
               db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    with transaction(db):
        existing = db.execute("SELECT confirmed_at FROM mfa_credentials WHERE user_id = ?", (challenge.user_id,)).fetchone()
        if existing is not None and existing["confirmed_at"] is not None:
            raise ApiError(409, "already_enrolled", "Two-factor authentication is already enrolled")
        secret = security.new_totp_secret()
        db.execute("DELETE FROM mfa_credentials WHERE user_id = ?", (challenge.user_id,))
        db.execute(
            "INSERT INTO mfa_credentials (user_id, secret_encrypted, created_at) VALUES (?, ?, ?)",
            (challenge.user_id, security.encrypt_totp_secret(ctx.settings.totp_enc_key, challenge.user_id, secret),
             to_rfc3339(ctx.now())),
        )
        audit(db, ctx, "auth.mfa_enroll", "started", actor=challenge.user_id, correlation=correlation_id(request))
    uri = security.provisioning_uri(secret, challenge.username, ctx.settings.issuer)
    qr_svg = segno.make(uri, error="m").svg_inline(scale=5, border=2)
    return {"otpauth_uri": uri, "secret": secret, "qr_svg": qr_svg}


@router.post("/mfa/confirm")
def mfa_confirm(body: CodeBody, request: Request, response: Response,
                challenge: Session = Depends(preauth_session),
                db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    with transaction(db):
        accepted = _accept_totp(db, ctx, challenge.user_id, body.code or "", confirmed=False)
        if accepted:
            db.execute("UPDATE mfa_credentials SET confirmed_at = ? WHERE user_id = ?",
                       (to_rfc3339(ctx.now()), challenge.user_id))
            codes = [security.new_recovery_code() for _ in range(ctx.settings.recovery_code_count)]
            db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (challenge.user_id,))
            db.executemany("INSERT INTO recovery_codes (user_id, code_hash) VALUES (?, ?)",
                           [(challenge.user_id, security.hash_recovery_code(c)) for c in codes])
            result = _promote(db, ctx, challenge, response)
            audit(db, ctx, "auth.mfa_enroll", "confirmed", actor=challenge.user_id, correlation=correlation_id(request))
            return {**result, "recovery_codes": codes}
        error = _mfa_failure(db, ctx, challenge, request, "auth.mfa_enroll")
    raise error


@router.post("/mfa/verify")
def mfa_verify(body: CodeBody, request: Request, response: Response,
               challenge: Session = Depends(preauth_session),
               db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    _check_throttle(db, ctx, challenge.username, _source(request))
    with transaction(db):
        method = "totp"
        if body.recovery_code:
            method = "recovery_code"
            cur = db.execute(
                "UPDATE recovery_codes SET used_at = ? WHERE user_id = ? AND code_hash = ? AND used_at IS NULL"
                " AND EXISTS (SELECT 1 FROM mfa_credentials m WHERE m.user_id = ? AND m.confirmed_at IS NOT NULL)",
                (to_rfc3339(ctx.now()), challenge.user_id, security.hash_recovery_code(body.recovery_code),
                 challenge.user_id),
            )
            accepted = cur.rowcount == 1
        else:
            accepted = _accept_totp(db, ctx, challenge.user_id, body.code or "", confirmed=True)
        if accepted:
            result = _promote(db, ctx, challenge, response)
            audit(db, ctx, "auth.mfa_verify", "ok", actor=challenge.user_id, correlation=correlation_id(request),
                  detail={"method": method})
            return result
        error = _mfa_failure(db, ctx, challenge, request, "auth.mfa_verify")
    raise error


@router.post("/logout")
def logout(request: Request, response: Response,
           db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    # Logging out needs no CSRF token: the worst a forged request can do is end a session.
    now = to_rfc3339(ctx.now())
    for cookie in (SESSION_COOKIE, PREAUTH_COOKIE):
        token = request.cookies.get(cookie)
        if token:
            db.execute("UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                       (now, security.hash_token(token)))
        _clear_cookie(response, ctx, cookie)
    return {"ok": True}


@router.get("/me")
def me(request: Request, db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    session = load_session(db, ctx, request.cookies.get(SESSION_COOKIE), "full")
    if session is not None:
        return {"state": "authenticated", "csrf_token": session.csrf_token, "user": _user_view(session, full=True)}
    challenge = load_session(db, ctx, request.cookies.get(PREAUTH_COOKIE), "preauth")
    if challenge is not None:
        enrolled = db.execute("SELECT 1 FROM mfa_credentials WHERE user_id = ? AND confirmed_at IS NOT NULL",
                              (challenge.user_id,)).fetchone()
        return {"state": "mfa_verify" if enrolled else "mfa_enroll", "user": _user_view(challenge, full=False)}
    raise ApiError(401, "login_required", "Not signed in")


# ---- provisioning (used by the CLI and the admin router) ---------------------

def create_user(db: sqlite3.Connection, ctx: Context, username: str, password: str, role: str) -> str:
    if role not in ("operator", "administrator"):
        raise ApiError(422, "invalid_role", "Role must be operator or administrator")
    if len(password) < ctx.settings.min_password_length:
        raise ApiError(422, "weak_password", f"Password must be at least {ctx.settings.min_password_length} characters")
    if not (1 <= len(username) <= 64) or not all(ch.isalnum() or ch in "._-" for ch in username):
        raise ApiError(422, "invalid_username", "Username may contain letters, digits, dot, underscore and hyphen")
    user_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO users (id, username, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, username, security.hash_password(password), role, to_rfc3339(ctx.now())),
        )
    except sqlite3.IntegrityError:
        raise ApiError(409, "username_taken", "That username already exists") from None
    return user_id


def generate_password() -> str:
    return secrets.token_urlsafe(18)
