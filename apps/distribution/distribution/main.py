"""Distribution backend application factory (Computer 2).

[EN] HTTP API for Computer 1 (service token), WebSocket + receipts for the
     billboard/TV/radio browser clients (receiver tokens), and the client page.
[TR] Bilgisayar 1 için HTTP API (servis belirteci), tabela/TV/radyo tarayıcı
     istemcileri için WebSocket ve alındı bildirimleri (alıcı belirteçleri) ve
     istemci sayfası.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import sqlite3
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Iterator

from fastapi import Depends, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from cbs_contracts import SOFTWARE_VERSION
from cbs_contracts import commands as c
from cbs_contracts.timeutil import parse_rfc3339, to_rfc3339
from cbs_sms.dispatchers import SMSDispatcher, build_dispatcher

from .config import Settings
from .engine import Engine, Reject, Worker
from .sms import mask_phone, normalize_phone

WS_AUTH_TIMEOUT_SECONDS = 5.0


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class NewRecipient(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    phone_e164: str = Field(min_length=8, max_length=24)
    cell_id: str = Field(min_length=1, max_length=64)      # [EN] simulated cell the phone "lives" in | [TR] telefonun "bulunduğu" simüle hücre
    consent_confirmed: bool


class Observation(BaseModel):
    observed_at: str = Field(max_length=40)                 # [EN] UTC RFC 3339 | [TR] UTC RFC 3339
    note: str = Field(default="", max_length=300)


class Receipt(BaseModel):
    event_id: str = Field(min_length=8, max_length=64)
    receipt: str = Field(pattern="^(displayed|cleared)$")


def enroll_client(engine: Engine, conn: sqlite3.Connection, receiver_id: str) -> str:
    """Create a receiver credential. The token is shown once and stored only as a hash."""
    row = conn.execute("SELECT kind FROM receivers WHERE receiver_id = ?", (receiver_id,)).fetchone()
    if row is None or row["kind"] not in c.CLIENT_KINDS:
        raise Reject(422, "unknown_receiver", "Receiver must be a billboard, TV or radio in a loaded scenario")
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO client_credentials (id, receiver_id, token_hash, created_at) VALUES (?, ?, ?, ?)",
        (str(uuid.uuid4()), receiver_id, _hash(token), to_rfc3339(engine.clock())),
    )
    return token


def real_dispatcher_from(settings: Settings) -> SMSDispatcher | None:
    """[EN] The dispatcher for real runs, or None when ``sms.dispatcher`` is ``mock``.
    [TR] Gerçek çalıştırmalar için gönderici; ``sms.dispatcher`` ``mock`` ise None."""
    if settings.sms_dispatcher == "mock":
        return None
    return build_dispatcher(settings.sms_dispatcher, settings.sms_dispatcher_options)


def create_app(settings: Settings, *, engine: Engine | None = None, real_dispatcher: SMSDispatcher | None = None) -> FastAPI:
    if engine is None:
        engine = Engine(settings, real_dispatcher=real_dispatcher or real_dispatcher_from(settings))
    engine.load_scenarios()
    engine.recover()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        worker = Worker(engine) if settings.run_worker else None
        if worker:
            worker.start()
        yield
        if worker:
            worker.stop()

    app = FastAPI(title="CBS distribution API", version=SOFTWARE_VERSION, docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.engine = engine
    service_hash = _hash(settings.service_token)

    def get_db() -> Iterator[sqlite3.Connection]:
        conn = engine.connect()
        try:
            yield conn
        finally:
            conn.close()

    def bearer(request: Request) -> str:
        header = request.headers.get("authorization", "")
        return header[7:] if header.lower().startswith("bearer ") else ""

    def service_auth(request: Request) -> None:
        """Machine credential for Computer 1. Receiver tokens and operator sessions do not pass."""
        if not hmac.compare_digest(_hash(bearer(request)), service_hash):
            raise Reject(401, "service_auth_failed", "Service authentication failed")

    def receiver_for(conn: sqlite3.Connection, token: str) -> str | None:
        if not token:
            return None
        row = conn.execute(
            "SELECT receiver_id FROM client_credentials WHERE token_hash = ? AND revoked_at IS NULL", (_hash(token),)
        ).fetchone()
        return row["receiver_id"] if row else None

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        request.state.correlation_id = request.headers.get("x-correlation-id") or str(uuid.uuid4())
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    def error(request: Request, status: int, code: str, message: str, extra: dict | None = None) -> JSONResponse:
        body = {"error": {"code": code, "message": message,
                          "correlation_id": getattr(request.state, "correlation_id", None), **(extra or {})}}
        return JSONResponse(body, status_code=status)

    @app.exception_handler(Reject)
    async def on_reject(request: Request, exc: Reject):
        return error(request, exc.status, exc.code, exc.message, exc.extra)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(request: Request, exc: RequestValidationError):
        return error(request, 422, "invalid_request", "Request is not valid")

    @app.get("/health")
    def health() -> dict:
        return {"service": "distribution", "version": SOFTWARE_VERSION}

    # ---------------------------------------------------------------- internal API (Computer 1 only)

    @app.post("/internal/runs", dependencies=[Depends(service_auth)])
    async def post_run(request: Request, conn: sqlite3.Connection = Depends(get_db)):
        try:
            body = json.loads(await request.body())
        except ValueError:
            raise Reject(400, "malformed_envelope", "Body is not JSON") from None
        status, result = await run_in_threadpool(engine.accept_run, conn, body)
        return JSONResponse(result, status_code=status)

    @app.post("/internal/runs/{run_id}/stop", dependencies=[Depends(service_auth)])
    async def post_stop(run_id: str, request: Request, conn: sqlite3.Connection = Depends(get_db)):
        try:
            body = json.loads(await request.body())
        except ValueError:
            raise Reject(400, "malformed_envelope", "Body is not JSON") from None
        return await run_in_threadpool(engine.accept_stop, conn, run_id, body)

    @app.get("/internal/runs/{run_id}/status", dependencies=[Depends(service_auth)])
    def get_status(run_id: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
        status = engine.status(conn, run_id)
        if status is None:
            raise Reject(404, "run_not_found", "Run does not exist on Computer 2")
        return status

    @app.get("/internal/scenarios/{scenario_id}", dependencies=[Depends(service_auth)])
    def get_scenario(scenario_id: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
        scenario = engine.scenario(conn, scenario_id)
        if scenario is None:
            raise Reject(404, "unknown_scenario", "Scenario is not loaded on Computer 2")
        return scenario

    @app.post("/internal/targeting/preview", dependencies=[Depends(service_auth)])
    async def post_preview(request: Request, conn: sqlite3.Connection = Depends(get_db)):
        try:
            payload = json.loads(await request.body())
        except ValueError:
            raise Reject(400, "invalid_request", "Body is not JSON") from None
        return await run_in_threadpool(engine.preview, conn, payload)

    @app.get("/internal/sms-recipients", dependencies=[Depends(service_auth)])
    def list_recipients(conn: sqlite3.Connection = Depends(get_db)) -> dict:
        rows = conn.execute("SELECT * FROM sms_recipients ORDER BY rowid").fetchall()
        # Full numbers never leave Computer 2 through this listing.
        return {"recipients": [
            {"id": r["id"], "label": r["label"], "recipient": mask_phone(r["phone_e164"]),
             "cell_id": r["cell_id"], "enabled": bool(r["enabled"]), "consent_at": r["consent_at"]}
            for r in rows
        ], "real_sms_block": engine._real_sms_block(conn),
            "dispatcher": settings.sms_dispatcher, "real_enabled": settings.sms_real_enabled}

    @app.post("/internal/sms-recipients", dependencies=[Depends(service_auth)])
    def add_recipient(body: NewRecipient, conn: sqlite3.Connection = Depends(get_db)):
        if not body.consent_confirmed:
            raise Reject(422, "consent_required", "Only a consenting test recipient may be registered")
        try:
            phone = normalize_phone(body.phone_e164)
        except ValueError as exc:
            raise Reject(422, "invalid_phone", str(exc)) from None
        cell = conn.execute("SELECT 1 FROM cells WHERE cell_id = ?", (body.cell_id,)).fetchone()
        if cell is None:
            raise Reject(422, "unknown_cell", "Recipient must be mapped to a cell of a loaded scenario")
        recipient_id = str(uuid.uuid4())
        now = to_rfc3339(engine.clock())
        existing = conn.execute("SELECT id, enabled FROM sms_recipients WHERE phone_e164 = ?", (phone,)).fetchone()
        if existing is not None and existing["enabled"]:
            raise Reject(409, "recipient_exists", "That number is already registered")
        if existing is not None:
            # [EN] Re-adding a removed number re-enables it with fresh consent. [TR] Silinmiş numarayı yeniden eklemek onu yeni onayla etkinleştirir.
            recipient_id = existing["id"]
            conn.execute("UPDATE sms_recipients SET label = ?, cell_id = ?, consent_at = ?, enabled = 1 WHERE id = ?",
                         (body.label, body.cell_id, now, recipient_id))
        else:
            conn.execute(
                "INSERT INTO sms_recipients (id, label, phone_e164, cell_id, consent_at, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)", (recipient_id, body.label, phone, body.cell_id, now, now))
        return JSONResponse({"id": recipient_id, "label": body.label, "recipient": mask_phone(phone),
                             "cell_id": body.cell_id, "enabled": True}, status_code=201)

    @app.post("/internal/runs/{run_id}/sms-jobs/{job_id}/observation", dependencies=[Depends(service_auth)])
    def post_observation(run_id: str, job_id: str, body: Observation, conn: sqlite3.Connection = Depends(get_db)) -> dict:
        try:
            observed_at = parse_rfc3339(body.observed_at)
        except ValueError:
            raise Reject(422, "invalid_time", "observed_at must be a UTC RFC 3339 timestamp ending in Z") from None
        if observed_at > engine.clock() + timedelta(seconds=settings.max_clock_skew_seconds):
            raise Reject(422, "observed_in_future", "Observation time is in the future")
        return engine.record_sms_observation(conn, run_id, job_id, observed_at, body.note.strip())

    @app.get("/internal/sms-gateway/check", dependencies=[Depends(service_auth)])
    async def gateway_check() -> dict:
        """[EN] Connectivity check of the real dispatcher. Sends no SMS. [TR] Gerçek göndericinin bağlantı kontrolü. SMS göndermez."""
        if engine.real_dispatcher is None:
            return {"dispatcher": "mock", "reachable": None, "note": "sms.dispatcher is mock; real SMS is not configured"}
        return await run_in_threadpool(engine.real_dispatcher.check)

    @app.delete("/internal/sms-recipients/{recipient_id}", dependencies=[Depends(service_auth)])
    def remove_recipient(recipient_id: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
        # Disabled rather than deleted so past SMS job records keep their reference.
        cur = conn.execute("UPDATE sms_recipients SET enabled = 0 WHERE id = ? AND enabled = 1", (recipient_id,))
        if cur.rowcount != 1:
            raise Reject(404, "recipient_not_found", "No enabled recipient with that ID")
        return {"id": recipient_id, "enabled": False}

    # ---------------------------------------------------------------- enrolled clients (phone, TV, radio)

    @app.post("/clients/receipts")
    def post_receipt(body: Receipt, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
        receiver_id = receiver_for(conn, bearer(request))
        if receiver_id is None:
            raise Reject(401, "client_auth_failed", "Receiver credential is not valid")
        return engine.record_receipt(conn, receiver_id, body.event_id, body.receipt)

    def _client_events(receiver_id: str, after_id: int | None) -> tuple[int, list[dict], dict]:
        """Events for one receiver. after_id None means 'current active state only'."""
        conn = engine.connect()
        try:
            now = to_rfc3339(engine.clock())
            cursor = conn.execute("SELECT COALESCE(MAX(id), 0) FROM run_events").fetchone()[0]
            if after_id is None:
                # Reconnect: replay the active, unexpired warning only. Never queues SMS or other effects.
                rows = conn.execute(
                    "SELECT e.* FROM run_events e JOIN runs r ON r.run_id = e.run_id"
                    " WHERE e.receiver_id = ? AND e.event_type = ? AND r.state = 'running' AND r.expires_at > ?"
                    " ORDER BY e.id DESC LIMIT 1", (receiver_id, c.EV_CLIENT_SHOW, now)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM run_events WHERE receiver_id = ? AND id > ? AND event_type IN (?, ?) ORDER BY id",
                    (receiver_id, after_id, c.EV_CLIENT_SHOW, c.EV_CLIENT_CLEAR)).fetchall()
            receiver = conn.execute("SELECT kind, cell_id FROM receivers WHERE receiver_id = ?", (receiver_id,)).fetchone()
            events = []
            for r in rows:
                detail = json.loads(r["detail_json"])
                events.append({
                    "type": "event", "event_id": r["event_id"], "sequence": r["sequence"], "run_id": r["run_id"],
                    "alert_id": r["alert_id"], "channel": r["channel"], "event_type": r["event_type"],
                    "effective_at": detail.get("effective_at"), "expires_at": detail.get("expires_at"),
                    "content": detail if r["event_type"] == c.EV_CLIENT_SHOW else {},
                })
            hello = {"type": "hello", "receiver_id": receiver_id, "kind": receiver["kind"] if receiver else None,
                     "cell_id": receiver["cell_id"] if receiver else None, "server_time": now}
            if receiver and receiver["kind"] == "billboard":
                # [EN] Normal signage comes from config/simulation.yaml. [TR] Normal tabela içeriği config/simulation.yaml'dan gelir.
                hello["display"] = {"rotation_seconds": settings.billboard_rotation_seconds,
                                    "slides": list(settings.billboard_slides)}
            return cursor, events, hello
        finally:
            conn.close()

    @app.websocket("/clients/events")
    async def client_events(ws: WebSocket):
        await ws.accept()
        try:
            # The token arrives in the first message, never in the URL, so it stays out of access logs.
            first = await asyncio.wait_for(ws.receive_json(), WS_AUTH_TIMEOUT_SECONDS)
            token = first.get("token", "") if isinstance(first, dict) and first.get("type") == "auth" else ""

            def lookup() -> str | None:
                conn = engine.connect()
                try:
                    return receiver_for(conn, token)
                finally:
                    conn.close()

            receiver_id = await run_in_threadpool(lookup)
            if receiver_id is None:
                await ws.close(code=4401)
                return
            cursor, events, hello = await run_in_threadpool(_client_events, receiver_id, None)
            await ws.send_json(hello)
            while True:
                for event in events:
                    await ws.send_json(event)
                await asyncio.sleep(settings.client_event_poll_seconds)
                cursor_next, events, _ = await run_in_threadpool(_client_events, receiver_id, cursor)
                cursor = cursor_next
        except (WebSocketDisconnect, asyncio.TimeoutError, ValueError):
            return

    # Receiver client page (TV, radio, interim phone view). Same origin as the WSS endpoint.
    static_dir = Path(__file__).parent / "static"
    media_dir = Path(settings.media_dir)
    if media_dir.is_dir():
        app.mount("/client/media", StaticFiles(directory=media_dir), name="client-media")
    app.mount("/client", StaticFiles(directory=static_dir, html=True), name="client")
    return app


def app_from_env() -> FastAPI:  # uvicorn --factory distribution.main:app_from_env
    return create_app(Settings.from_env())
