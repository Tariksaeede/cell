"""Control backend application factory (Computer 1)."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from cbs_contracts import SOFTWARE_VERSION
from cbs_contracts import db as dbutil

from . import admin, alerts, auth, runs
from .config import Settings
from .core import ApiError, Context
from .distribution_client import DistributionClient, build_http_client
from .otp import ConsoleOTPDelivery, EmailOTPDelivery, OTPDeliveryService, SmsOTPDelivery


def otp_delivery_from(settings: Settings) -> OTPDeliveryService | None:
    """[EN] Delivery service for the configured second factor; None for TOTP.
    [TR] Ayarlı ikinci faktör için teslim servisi; TOTP için None."""
    if settings.mfa_method == "email":
        smtp = settings.smtp
        return EmailOTPDelivery(host=smtp["host"], port=int(smtp.get("port", 587)), username=smtp.get("username", ""),
                                password=smtp.get("password", ""), sender=smtp["sender"],
                                starttls=bool(smtp.get("starttls", True)))
    if settings.mfa_method == "sms":
        from cbs_sms.dispatchers import build_dispatcher
        return SmsOTPDelivery(build_dispatcher(settings.otp_sms_dispatcher, settings.otp_sms_options))
    if settings.mfa_method == "console":
        return ConsoleOTPDelivery()
    return None


def create_app(settings: Settings, *, distribution: DistributionClient | None = None, clock=None,
               otp_delivery: OTPDeliveryService | None = None) -> FastAPI:
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = dbutil.connect(settings.db_path)
    dbutil.migrate(conn, "control_api")
    conn.close()

    if distribution is None:
        http = build_http_client(settings.distribution_url, settings.distribution_ca_file,
                                 settings.dispatch_timeout_seconds)
        distribution = DistributionClient(http, settings.service_token)

    # Interactive API docs are off: they are not needed on the demo LAN.
    app = FastAPI(title="CBS control API", version=SOFTWARE_VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    ctx = Context(settings=settings, distribution=distribution,
                  otp_delivery=otp_delivery if otp_delivery is not None else otp_delivery_from(settings))
    if clock is not None:
        ctx.clock = clock
    app.state.ctx = ctx

    @app.middleware("http")
    async def correlation_and_headers(request: Request, call_next):
        request.state.correlation_id = str(uuid.uuid4())
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = request.state.correlation_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def error_body(request: Request, code: str, message: str, extra: dict | None = None) -> dict:
        return {"error": {"code": code, "message": message,
                          "correlation_id": getattr(request.state, "correlation_id", None), **(extra or {})}}

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return JSONResponse(error_body(request, exc.code, exc.message, exc.extra), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Field locations and messages only; submitted values (passwords, codes) are never echoed.
        fields = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse(error_body(request, "invalid_request", "Request is not valid", {"fields": fields}),
                            status_code=422)

    @app.get("/api/health")
    def health() -> dict:
        return {"service": "control", "version": SOFTWARE_VERSION}

    app.include_router(auth.router)
    app.include_router(alerts.router)
    app.include_router(runs.router)
    app.include_router(admin.router)

    if settings.dashboard_dir and Path(settings.dashboard_dir).is_dir():
        app.mount("/", StaticFiles(directory=settings.dashboard_dir, html=True), name="dashboard")
    return app


def app_from_env() -> FastAPI:  # uvicorn --factory control_api.main:app_from_env
    return create_app(Settings.from_env())
