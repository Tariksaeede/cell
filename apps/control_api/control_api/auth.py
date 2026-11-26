"""Two-factor login (FR-01, R-NEW-01, spec section 4.1).

[EN] Flow: password -> short-lived restricted challenge -> second factor ->
     rotated full session. Only the full session unlocks protected APIs.
     The second factor is set by ``auth.mfa_method``:
       * ``email`` / ``sms`` / ``console``: a six-digit one-time code is sent
         (``/api/auth/otp/verify``, ``/api/auth/otp/resend``);
       * ``totp``: an authenticator app enrolled at first login
         (``/api/auth/mfa/enroll``, ``/confirm``, ``/verify``, recovery codes).
[TR] Akış: parola -> kısa ömürlü kısıtlı sınama -> ikinci faktör -> yenilenmiş
     tam oturum. Korumalı API'leri yalnızca tam oturum açar. İkinci faktör
     ``auth.mfa_method`` ile seçilir: ``email`` / ``sms`` / ``console`` ile altı
     haneli tek kullanımlık kod gönderilir; ``totp`` ile ilk girişte kaydedilen
     doğrulayıcı uygulama kullanılır.
"""

from __future__ import annotations

import hmac
import secrets
import sqlite3
import uuid
from datetime import timedelta

import segno
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from cbs_contracts.db import transaction
from cbs_contracts.timeutil import parse_rfc3339, to_rfc3339

from cbs_sms.phone import mask_phone, normalize_phone

from . import otp, security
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


class OtpBody(BaseModel):
    code: str = Field(max_length=12)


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


def _require_totp(ctx: Context) -> None:
    if ctx.settings.mfa_method != "totp":
        raise ApiError(409, "mfa_method_mismatch", "This system uses one-time codes by "
                       f"{ctx.settings.mfa_method}, not an authenticator app")


def _otp_key(ctx: Context) -> bytes:
    return security.hash_token("otp-hmac:" + ctx.settings.totp_enc_key.hex()).encode("ascii")


def _otp_destination(ctx: Context, user: sqlite3.Row) -> tuple[str, str]:
    """[EN] (full destination, masked destination) for the configured channel.
    [TR] Ayarlı kanal için (tam hedef, maskeli hedef)."""
    method = ctx.settings.mfa_method
    if method == "email":
        if not user["email"]:
            raise ApiError(409, "mfa_contact_missing", "No email address is set for this account. Ask an administrator.")
        return user["email"], otp.mask_email(user["email"])
    if method == "sms":
        if not user["phone_e164"]:
            raise ApiError(409, "mfa_contact_missing", "No phone number is set for this account. Ask an administrator.")
        return user["phone_e164"], mask_phone(user["phone_e164"])
    return user["username"], "server console"


def _issue_otp(db: sqlite3.Connection, ctx: Context, token_hash: str, user: sqlite3.Row, request: Request) -> dict:
    """Generate, store (hashed) and send a fresh code for one challenge. Replaces any earlier code.

    [EN] The hash is written before sending, so a crash never leaves a code that
         was sent but cannot be checked. A delivery failure revokes the challenge.
    [TR] Özet gönderimden önce yazılır; böylece bir çökme, gönderilmiş ama
         doğrulanamayan bir kod bırakmaz. Teslim hatası sınamayı iptal eder.
    """
    destination, masked = _otp_destination(ctx, user)
    code = otp.new_code()
    now = ctx.now()
    db.execute(
        "UPDATE sessions SET otp_hash = ?, otp_expires_at = ?, otp_sent_count = otp_sent_count + 1,"
        " otp_last_sent_at = ?, otp_channel = ?, otp_destination = ? WHERE token_hash = ?",
        (otp.code_hash(_otp_key(ctx), token_hash, code), to_rfc3339(now + timedelta(seconds=ctx.settings.otp_ttl_seconds)),
         to_rfc3339(now), ctx.settings.mfa_method, masked, token_hash),
    )
    try:
        ctx.otp_delivery.deliver(destination=destination, code=code,
                                 ttl_minutes=max(1, ctx.settings.otp_ttl_seconds // 60))
    except otp.OTPDeliveryError as exc:
        db.execute("UPDATE sessions SET revoked_at = ? WHERE token_hash = ?", (to_rfc3339(now), token_hash))
        audit(db, ctx, "auth.otp_send", "delivery_failed", actor=user["id"], correlation=correlation_id(request),
              detail={"channel": ctx.settings.mfa_method, "reason": str(exc)[:60]})
        raise ApiError(503, "otp_delivery_failed",
                       f"The login code could not be sent by {ctx.settings.mfa_method}. Try again or ask an administrator.")
    audit(db, ctx, "auth.otp_send", "sent", actor=user["id"], correlation=correlation_id(request),
          detail={"channel": ctx.settings.mfa_method})
    return {"channel": ctx.settings.mfa_method, "destination": masked,
            "expires_in_seconds": ctx.settings.otp_ttl_seconds,
            "resend_after_seconds": ctx.settings.otp_resend_cooldown_seconds}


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
    _clear_cookie(response, ctx, SESSION_COOKIE)
    if ctx.settings.mfa_method != "totp":
        try:
            sent = _issue_otp(db, ctx, security.hash_token(token), user, request)
        except ApiError:
            db.execute("UPDATE sessions SET revoked_at = ? WHERE token_hash = ?",
                       (to_rfc3339(ctx.now()), security.hash_token(token)))
            raise
        _set_cookie(response, ctx, PREAUTH_COOKIE, token, ctx.settings.preauth_ttl_seconds)
        return {"next": "otp_verify", **sent}
    enrolled = db.execute(
        "SELECT 1 FROM mfa_credentials WHERE user_id = ? AND confirmed_at IS NOT NULL", (user["id"],)
    ).fetchone()
    _set_cookie(response, ctx, PREAUTH_COOKIE, token, ctx.settings.preauth_ttl_seconds)
    return {"next": "mfa_verify" if enrolled else "mfa_enroll"}


@router.post("/otp/verify")
def otp_verify(body: OtpBody, request: Request, response: Response,
               challenge: Session = Depends(preauth_session),
               db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    """[EN] Check the emailed/texted code. Single use; counts toward the challenge's failure limit.
    [TR] E-posta/SMS ile gelen kodu doğrular. Tek kullanımlık; sınamanın hata sınırına sayılır."""
    if ctx.settings.mfa_method == "totp":
        raise ApiError(409, "mfa_method_mismatch", "This system uses an authenticator app")
    _check_throttle(db, ctx, challenge.username, _source(request))
    with transaction(db):
        row = db.execute("SELECT otp_hash, otp_expires_at FROM sessions WHERE token_hash = ?",
                         (challenge.token_hash,)).fetchone()
        if row["otp_hash"] is None or parse_rfc3339(row["otp_expires_at"]) <= ctx.now():
            raise ApiError(401, "otp_expired", "The code has expired. Ask for a new one.")
        supplied = otp.code_hash(_otp_key(ctx), challenge.token_hash, body.code.strip())
        if hmac.compare_digest(supplied, row["otp_hash"]):
            db.execute("UPDATE sessions SET otp_hash = NULL WHERE token_hash = ?", (challenge.token_hash,))
            result = _promote(db, ctx, challenge, response)
            audit(db, ctx, "auth.mfa_verify", "ok", actor=challenge.user_id, correlation=correlation_id(request),
                  detail={"method": ctx.settings.mfa_method})
            return result
        error = _mfa_failure(db, ctx, challenge, request, "auth.mfa_verify")
    raise error


@router.post("/otp/resend")
def otp_resend(request: Request, challenge: Session = Depends(preauth_session),
               db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    """[EN] Send a new code (the old one stops working). Rate limited per challenge.
    [TR] Yeni kod gönderir (eskisi geçersiz olur). Sınama başına sınırlıdır."""
    if ctx.settings.mfa_method == "totp":
        raise ApiError(409, "mfa_method_mismatch", "This system uses an authenticator app")
    row = db.execute("SELECT otp_sent_count, otp_last_sent_at FROM sessions WHERE token_hash = ?",
                     (challenge.token_hash,)).fetchone()
    if row["otp_sent_count"] >= ctx.settings.otp_max_sends:
        raise ApiError(429, "otp_resend_limit", "No more codes for this sign-in. Start again with your password.")
    if row["otp_last_sent_at"]:
        wait = ctx.settings.otp_resend_cooldown_seconds - (ctx.now() - parse_rfc3339(row["otp_last_sent_at"])).total_seconds()
        if wait > 0:
            raise ApiError(429, "otp_resend_too_soon", f"Wait {int(wait) + 1} seconds before asking for a new code",
                           {"retry_after_seconds": int(wait) + 1})
    user = db.execute("SELECT * FROM users WHERE id = ?", (challenge.user_id,)).fetchone()
    return _issue_otp(db, ctx, challenge.token_hash, user, request)


@router.post("/mfa/enroll")
def mfa_enroll(request: Request, challenge: Session = Depends(preauth_session),
               db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    _require_totp(ctx)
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
    qr_svg = segno.make(uri, error="l").svg_inline(scale=8, border=4, dark="#000", light="#fff")
    return {"otpauth_uri": uri, "secret": secret, "qr_svg": qr_svg}


@router.post("/mfa/confirm")
def mfa_confirm(body: CodeBody, request: Request, response: Response,
                challenge: Session = Depends(preauth_session),
                db: sqlite3.Connection = Depends(get_db), ctx: Context = Depends(get_ctx)) -> dict:
    _require_totp(ctx)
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
    _require_totp(ctx)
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
    if challenge is not None and ctx.settings.mfa_method != "totp":
        row = db.execute("SELECT otp_channel, otp_destination FROM sessions WHERE token_hash = ?",
                         (challenge.token_hash,)).fetchone()
        return {"state": "otp_verify", "user": _user_view(challenge, full=False),
                "channel": row["otp_channel"], "destination": row["otp_destination"]}
    if challenge is not None:
        enrolled = db.execute("SELECT 1 FROM mfa_credentials WHERE user_id = ? AND confirmed_at IS NOT NULL",
                              (challenge.user_id,)).fetchone()
        return {"state": "mfa_verify" if enrolled else "mfa_enroll", "user": _user_view(challenge, full=False)}
    raise ApiError(401, "login_required", "Not signed in")


# ---- provisioning (used by the CLI and the admin router) ---------------------

def normalize_contact(email: str | None, phone: str | None) -> tuple[str | None, str | None]:
    """[EN] Validate optional contact details. [TR] İsteğe bağlı iletişim bilgilerini doğrular."""
    email = (email or "").strip() or None
    if email and (len(email) > 254 or "@" not in email[1:-1] or " " in email):
        raise ApiError(422, "invalid_email", "Email address is not valid")
    phone = (phone or "").strip() or None
    if phone:
        try:
            phone = normalize_phone(phone)
        except ValueError as exc:
            raise ApiError(422, "invalid_phone", str(exc)) from None
    return email, phone


def create_user(db: sqlite3.Connection, ctx: Context, username: str, password: str, role: str,
                email: str | None = None, phone: str | None = None) -> str:
    if role not in ("operator", "administrator"):
        raise ApiError(422, "invalid_role", "Role must be operator or administrator")
    if len(password) < ctx.settings.min_password_length:
        raise ApiError(422, "weak_password", f"Password must be at least {ctx.settings.min_password_length} characters")
    if not (1 <= len(username) <= 64) or not all(ch.isalnum() or ch in "._-" for ch in username):
        raise ApiError(422, "invalid_username", "Username may contain letters, digits, dot, underscore and hyphen")
    email, phone = normalize_contact(email, phone)
    if ctx.settings.mfa_method == "email" and not email:
        raise ApiError(422, "email_required", "An email address is required: login codes are sent by email")
    if ctx.settings.mfa_method == "sms" and not phone:
        raise ApiError(422, "phone_required", "A phone number is required: login codes are sent by SMS")
    user_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO users (id, username, password_hash, role, created_at, email, phone_e164)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, username, security.hash_password(password), role, to_rfc3339(ctx.now()), email, phone),
        )
    except sqlite3.IntegrityError:
        raise ApiError(409, "username_taken", "That username already exists") from None
    return user_id


def generate_password() -> str:
    return secrets.token_urlsafe(18)
