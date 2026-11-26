"""Request plumbing shared by the control routers: context, errors, sessions, permissions, audit."""

from __future__ import annotations

import hmac
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Iterator

from fastapi import Depends, Request

from cbs_contracts import db as dbutil
from cbs_contracts.timeutil import parse_rfc3339, to_rfc3339, utcnow

from .config import Settings
from .security import hash_token

SESSION_COOKIE = "cbs_session"
PREAUTH_COOKIE = "cbs_preauth"

PERMISSIONS = {
    "operator": frozenset({"alerts:read", "alerts:write", "runs:read", "runs:launch", "runs:stop", "scenario:read"}),
    "administrator": frozenset({
        "alerts:read", "alerts:write", "runs:read", "runs:launch", "runs:stop", "scenario:read",
        "users:manage", "recipients:manage", "audit:read",
    }),
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: dict | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}


@dataclass
class Context:
    settings: Settings
    distribution: object                       # control_api.distribution_client.DistributionClient
    clock: Callable[[], datetime] = utcnow
    otp_delivery: object = None                # control_api.otp.OTPDeliveryService, None with TOTP

    def connect(self) -> sqlite3.Connection:
        return dbutil.connect(self.settings.db_path)

    def now(self) -> datetime:
        return self.clock()


def get_ctx(request: Request) -> Context:
    return request.app.state.ctx


def get_db(ctx: Context = Depends(get_ctx)) -> Iterator[sqlite3.Connection]:
    conn = ctx.connect()
    try:
        yield conn
    finally:
        conn.close()


def correlation_id(request: Request) -> str:
    return request.state.correlation_id


def audit(
    db: sqlite3.Connection,
    ctx: Context,
    action: str,
    outcome: str,
    *,
    actor: str | None = None,
    target: str | None = None,
    correlation: str | None = None,
    detail: dict | None = None,
) -> None:
    """Record an outcome. Callers must never pass passwords, codes, seeds or tokens."""
    db.execute(
        "INSERT INTO audit_events (at, actor_user_id, action, target, outcome, correlation_id, detail_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (to_rfc3339(ctx.now()), actor, action, target, outcome, correlation, json.dumps(detail or {}, sort_keys=True)),
    )


# ---- Sessions --------------------------------------------------------------

@dataclass(frozen=True)
class Session:
    token_hash: str
    kind: str
    user_id: str
    username: str
    role: str
    csrf_token: str

    @property
    def permissions(self) -> frozenset[str]:
        return PERMISSIONS[self.role]


def load_session(db: sqlite3.Connection, ctx: Context, token: str | None, kind: str) -> Session | None:
    """Return a live session of exactly the requested kind, or None."""
    if not token:
        return None
    row = db.execute(
        "SELECT s.*, u.username, u.role, u.disabled FROM sessions s JOIN users u ON u.id = s.user_id"
        " WHERE s.token_hash = ?",
        (hash_token(token),),
    ).fetchone()
    if row is None or row["kind"] != kind or row["revoked_at"] is not None or row["disabled"]:
        return None
    now = ctx.now()
    if parse_rfc3339(row["expires_at"]) <= now:
        return None
    if kind == "full":
        idle_limit = parse_rfc3339(row["last_seen_at"]) + timedelta(seconds=ctx.settings.session_idle_seconds)
        if idle_limit <= now:
            return None
        db.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (to_rfc3339(now), row["token_hash"]))
    return Session(row["token_hash"], row["kind"], row["user_id"], row["username"], row["role"], row["csrf_token"])


def _check_origin(request: Request, ctx: Context) -> None:
    origin = request.headers.get("origin")
    if origin is None:
        return
    own = f"{request.url.scheme}://{request.headers.get('host', '')}"
    if origin != own and origin not in ctx.settings.allowed_origins:
        raise ApiError(403, "origin_not_allowed", "Request origin is not allowed")


def preauth_session(request: Request, db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> Session:
    _check_origin(request, ctx)
    session = load_session(db, ctx, request.cookies.get(PREAUTH_COOKIE), "preauth")
    if session is None:
        raise ApiError(401, "login_required", "Sign in with your password first")
    return session


def full_session(request: Request, db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> Session:
    """The only gate to protected operations: a session issued after MFA succeeded.

    A pre-authentication challenge cookie is never consulted here, so a
    password-only login cannot reach any endpoint that depends on this.
    """
    session = load_session(db, ctx, request.cookies.get(SESSION_COOKIE), "full")
    if session is None:
        raise ApiError(401, "mfa_session_required", "A session with completed two-factor authentication is required")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        _check_origin(request, ctx)
        supplied = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(supplied, session.csrf_token):
            raise ApiError(403, "csrf_failed", "Missing or invalid CSRF token")
    return session


def require(permission: str) -> Callable[..., Session]:
    def dependency(session: Session = Depends(full_session)) -> Session:
        if permission not in session.permissions:
            raise ApiError(403, "forbidden", "Your role does not permit this operation")
        return session

    return dependency
