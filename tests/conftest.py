"""Shared test wiring: both backends in-process, joined by the real HTTP contract.

Computer 1's distribution client is pointed at Computer 2's ASGI app, so every
test exercises the same envelopes, service authentication and status API that
the two machines use on the LAN. SMS is always the mock gateway.
"""

from __future__ import annotations

import base64
import os
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pyotp
import pytest
from fastapi.testclient import TestClient

from cbs_contracts import db as dbutil
from control_api import auth as control_auth
from control_api.config import Settings as ControlSettings
from control_api.core import Context
from control_api.distribution_client import DistributionClient
from control_api.main import create_app as create_control_app
from distribution.billboard import BillboardAdapter, MockBillboardTransport
from distribution.config import Settings as DistributionSettings
from distribution.engine import Engine
from distribution.main import create_app as create_distribution_app, enroll_client
from distribution.sms import MockSmsGateway

ROOT = Path(__file__).resolve().parents[1]
SERVICE_TOKEN = "test-service-token-" + "x" * 24
PASSWORD = "correct horse battery staple"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 10, 10, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


class System:
    """Everything a test needs, plus small helpers that keep tests readable."""

    def __init__(self, tmp_path: Path, real_gateway=None, **dist_overrides):
        self.clock = FakeClock()
        self.payload_key = os.urandom(32)
        self.transport = MockBillboardTransport()
        self.mock_sms = MockSmsGateway()
        self.dist_settings = DistributionSettings(
            db_path=str(tmp_path / "distribution.sqlite3"), payload_keys={"k1": self.payload_key},
            service_token=SERVICE_TOKEN, scenarios_dir=str(ROOT / "scenarios"), run_worker=False, **dist_overrides,
        )
        self.engine = Engine(self.dist_settings, billboard=BillboardAdapter(self.transport),
                             mock_gateway=self.mock_sms, real_gateway=real_gateway, clock=self.clock)
        self.dist_app = create_distribution_app(self.dist_settings, engine=self.engine)
        self.dist = TestClient(self.dist_app)
        self.transport.frames.clear()      # drop the idle 'clear' frame sent at startup
        self.control_settings = ControlSettings(
            db_path=str(tmp_path / "control.sqlite3"), totp_enc_key=os.urandom(32), payload_key=self.payload_key,
            payload_key_id="k1", service_token=SERVICE_TOKEN, distribution_url="https://computer2.test",
            dispatch_attempts=2,
        )
        self.distribution_client = DistributionClient(self.dist, SERVICE_TOKEN)
        self.control_app = create_control_app(self.control_settings, distribution=self.distribution_client,
                                              clock=self.clock)
        self.secrets: dict[str, str] = {}

    # ---- accounts -------------------------------------------------------

    def browser(self) -> TestClient:
        """A fresh cookie jar, i.e. a separate browser."""
        return TestClient(self.control_app, base_url="https://testserver")

    def add_user(self, username: str, role: str = "operator") -> None:
        ctx = Context(settings=self.control_settings, distribution=None, clock=self.clock)
        conn = dbutil.connect(self.control_settings.db_path)
        control_auth.create_user(conn, ctx, username, PASSWORD, role)
        conn.close()

    def code(self, username: str, offset_steps: int = 0) -> str:
        return pyotp.TOTP(self.secrets[username]).at(self.clock.now.timestamp() + 30 * offset_steps)

    def password_login(self, username: str, client: TestClient | None = None) -> TestClient:
        client = client or self.browser()
        response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
        assert response.status_code == 200, response.text
        return client

    def enroll(self, username: str) -> TestClient:
        """Password login, TOTP enrollment and confirmation. Returns a fully signed-in browser."""
        client = self.password_login(username)
        enrollment = client.post("/api/auth/mfa/enroll").json()
        self.secrets[username] = enrollment["secret"]
        confirmed = client.post("/api/auth/mfa/confirm", json={"code": self.code(username)})
        assert confirmed.status_code == 200, confirmed.text
        client.headers["X-CSRF-Token"] = confirmed.json()["csrf_token"]
        client.recovery_codes = confirmed.json()["recovery_codes"]
        return client

    def signed_in(self, username: str = "olivia", role: str = "operator") -> TestClient:
        self.add_user(username, role)
        return self.enroll(username)

    # ---- alerts and runs ------------------------------------------------

    @staticmethod
    def box(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]

    def alert_input(self, **overrides) -> dict:
        data = {
            "event": "Flood exercise", "urgency": "Immediate", "severity": "Severe", "certainty": "Observed",
            "headline": "TEST Flood warning", "description": "Classroom simulation only.",
            "instruction": "Move to the designated safe area.", "valid_minutes": 10,
            "area_description": "Synthetic sector A", "polygon": self.box(150, 50, 250, 150),
        }
        data.update(overrides)
        return data

    def make_alert(self, client: TestClient, **overrides) -> str:
        response = client.post("/api/alerts", json=self.alert_input(**overrides))
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def launch(self, client: TestClient, alert_id: str, channels: list[str], *, key: str | None = None, **extra):
        body = {"alert_id": alert_id, "channels": channels, **extra}
        return client.post("/api/runs", json=body, headers={"Idempotency-Key": key or str(uuid.uuid4())})

    def add_recipient(self, phone: str = "+905550001234", receiver_id: str = "PHONE-1") -> str:
        response = self.dist.post(
            "/internal/sms-recipients", headers={"Authorization": f"Bearer {SERVICE_TOKEN}"},
            json={"label": "Team phone", "phone_e164": phone, "receiver_id": receiver_id, "consent_confirmed": True})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def client_token(self, receiver_id: str) -> str:
        conn = self.engine.connect()
        try:
            return enroll_client(self.engine, conn, receiver_id)
        finally:
            conn.close()

    def rows(self, sql: str, *params) -> list[dict]:
        conn = self.engine.connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()

    def status(self, client: TestClient, run_id: str) -> dict:
        response = client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200, response.text
        return response.json()["status"]


@pytest.fixture
def system(tmp_path) -> System:
    return System(tmp_path)


@pytest.fixture
def make_system(tmp_path):
    def factory(real_gateway=None, **dist_overrides) -> System:
        return System(tmp_path, real_gateway=real_gateway, **dist_overrides)

    return factory
