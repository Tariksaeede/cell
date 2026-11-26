"""Distribution backend application factory (Computer 2)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import sqlite3
import uuid
from contextlib import asynccontextmanager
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
from cbs_contracts.timeutil import to_rfc3339

from .billboard import BillboardAdapter, MockBillboardTransport, SerialBillboardTransport
from .config import Settings
from .engine import Engine, Reject, Worker
from .sms import SmsGateway, mask_phone, normalize_phone

WS_AUTH_TIMEOUT_SECONDS = 5.0
WS_POLL_SECONDS = 0.2


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class NewRecipient(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    phone_e164: str = Field(min_length=8, max_length=24)
    receiver_id: str = Field(min_length=1, max_length=64)
    consent_confirmed: bool


class Receipt(BaseModel):
    event_id: str = Field(min_length=8, max_length=64)
    receipt: str = Field(pattern="^(displayed|cleared)$")


def enroll_client(engine: Engine, conn: sqlite3.Connection, receiver_id: str) -> str:
    """Create a receiver credential. The token is shown once and stored only as a hash."""
    row = conn.execute("SELECT kind FROM receivers WHERE receiver_id = ?", (receiver_id,)).fetchone()
    if row is None or row["kind"] not in ("phone", "tv", "radio"):
        raise Reject(422, "unknown_receiver", "Receiver must be a phone, TV or radio in a loaded scenario")
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO client_credentials (id, receiver_id, token_hash, created_at) VALUES (?, ?, ?, ?)",
        (str(uuid.uuid4()), receiver_id, _hash(token), to_rfc3339(engine.clock())),
    )
    return token


def create_app(settings: Settings, *, engine: Engine | None = None, real_gateway: SmsGateway | None = None) -> FastAPI:
    if engine is None:
        if settings.billboard_transport == "serial":
            transport = SerialBillboardTransport(settings.billboard_port, settings.billboard_baud,
                                                 settings.billboard_ack_timeout_seconds)
        else:
            transport = MockBillboardTransport()
        engine = Engine(settings, billboard=BillboardAdapter(transport), real_gateway=real_gateway)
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
             "receiver_id": r["receiver_id"], "enabled": bool(r["enabled"]), "consent_at": r["consent_at"]}
            for r in rows
        ], "real_sms_block": engine._real_sms_block(conn)}

    @app.post("/internal/sms-recipients", dependencies=[Depends(service_auth)])
    def add_recipient(body: NewRecipient, conn: sqlite3.Connection = Depends(get_db)):
        if not body.consent_confirmed:
            raise Reject(422, "consent_required", "Only a consenting test recipient may be registered")
        try:
            phone = normalize_phone(body.phone_e164)
        except ValueError as exc:
            raise Reject(422, "invalid_phone", str(exc)) from None
        receiver = conn.execute("SELECT kind FROM receivers WHERE receiver_id = ?", (body.receiver_id,)).fetchone()
        if receiver is None or receiver["kind"] != "phone":
            raise Reject(422, "unknown_receiver", "Recipient must be linked to a phone receiver in the scenario")
        recipient_id = str(uuid.uuid4())
        now = to_rfc3339(engine.clock())
        try:
            conn.execute(
                "INSERT INTO sms_recipients (id, label, phone_e164, receiver_id, consent_at, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)", (recipient_id, body.label, phone, body.receiver_id, now, now))
        except sqlite3.IntegrityError:
            raise Reject(409, "recipient_exists", "That number is already registered") from None
        return JSONResponse({"id": recipient_id, "label": body.label, "recipient": mask_phone(phone),
                             "receiver_id": body.receiver_id, "enabled": True}, status_code=201)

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
                await asyncio.sleep(WS_POLL_SECONDS)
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
