"""AUTH group, email/SMS one-time codes (FR-01, R-NEW-01, spec section 4.1).

[EN] The same password -> challenge -> second factor -> session rules as the
     TOTP tests, but the second factor is a code sent by email or SMS. A
     capturing delivery service stands in for the mail server / gateway phone.
[TR] TOTP testleriyle aynı parola -> sınama -> ikinci faktör -> oturum kuralları;
     ancak ikinci faktör e-posta veya SMS ile gönderilen bir koddur. Posta
     sunucusu / ağ geçidi telefonu yerine yakalayan bir teslim servisi kullanılır.
"""

from __future__ import annotations

import pytest

from conftest import PASSWORD, System
from control_api import otp as otp_module
from control_api.otp import OTPDeliveryError, SmsOTPDelivery
from fake_phone import FakeGatewayPhone


class CapturingDelivery:
    def __init__(self, channel: str):
        self.channel = channel
        self.sent: list[tuple[str, str]] = []
        self.fail = False

    def deliver(self, *, destination: str, code: str, ttl_minutes: int) -> None:
        if self.fail:
            raise OTPDeliveryError("SMTPConnectError")
        self.sent.append((destination, code))

    @property
    def last_code(self) -> str:
        return self.sent[-1][1]


@pytest.fixture(params=["sms", "email"])
def otp_system(request, tmp_path):
    delivery = CapturingDelivery(request.param)
    system = System(tmp_path, control_overrides={"mfa_method": request.param}, otp_delivery=delivery)
    system.delivery = delivery
    return system


def add(system, username="olivia", role="operator"):
    from cbs_contracts import db as dbutil
    from control_api import auth as control_auth
    from control_api.core import Context

    ctx = Context(settings=system.control_settings, distribution=None, clock=system.clock)
    conn = dbutil.connect(system.control_settings.db_path)
    control_auth.create_user(conn, ctx, username, PASSWORD, role, email=f"{username}@example.edu",
                             phone="+905550009988")
    conn.close()


def login(system, username="olivia"):
    client = system.browser()
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    return client, response


def test_code_is_sent_to_the_account_contact_and_completes_login(otp_system):
    add(otp_system)
    client, response = login(otp_system)
    body = response.json()
    assert response.status_code == 200 and body["next"] == "otp_verify"
    if body["channel"] == "sms":
        assert otp_system.delivery.sent[0][0] == "+905550009988" and body["destination"] == "+90********88"
    else:
        assert otp_system.delivery.sent[0][0] == "olivia@example.edu" and body["destination"] == "o***@e***.edu"
    assert client.get("/api/auth/me").json()["state"] == "otp_verify"
    assert client.get("/api/alerts").status_code == 401                      # password alone unlocks nothing
    verified = client.post("/api/auth/otp/verify", json={"code": otp_system.delivery.last_code})
    assert verified.status_code == 200
    client.headers["X-CSRF-Token"] = verified.json()["csrf_token"]
    assert client.get("/api/alerts").status_code == 200


def test_code_is_single_use_and_bound_to_its_own_challenge(otp_system):
    add(otp_system)
    first, _ = login(otp_system)
    code = otp_system.delivery.last_code
    assert first.post("/api/auth/otp/verify", json={"code": code}).status_code == 200
    second, _ = login(otp_system)
    assert second.post("/api/auth/otp/verify", json={"code": code}).status_code == 401 or \
        otp_system.delivery.last_code == code                                 # 1 in a million: same random code


def test_wrong_codes_lock_the_challenge(otp_system):
    add(otp_system)
    client, _ = login(otp_system)
    wrong = "000000" if otp_system.delivery.last_code != "000000" else "111111"
    for _ in range(4):
        assert client.post("/api/auth/otp/verify", json={"code": wrong}).json()["error"]["code"] == "invalid_code"
    assert client.post("/api/auth/otp/verify", json={"code": wrong}).json()["error"]["code"] == "challenge_locked"
    assert client.post("/api/auth/otp/verify", json={"code": otp_system.delivery.last_code}).status_code == 401


def test_code_expires(otp_system):
    add(otp_system)
    client, _ = login(otp_system)
    otp_system.clock.advance(minutes=5, seconds=1)
    assert client.post("/api/auth/otp/verify", json={"code": otp_system.delivery.last_code}).status_code == 401


def test_resend_has_a_cooldown_a_limit_and_replaces_the_old_code(otp_system):
    add(otp_system)
    client, _ = login(otp_system)
    old = otp_system.delivery.last_code
    too_soon = client.post("/api/auth/otp/resend")
    assert too_soon.status_code == 429 and too_soon.json()["error"]["code"] == "otp_resend_too_soon"
    otp_system.clock.advance(seconds=31)
    assert client.post("/api/auth/otp/resend").status_code == 200
    new = otp_system.delivery.last_code
    if new != old:
        assert client.post("/api/auth/otp/verify", json={"code": old}).status_code == 401
    otp_system.clock.advance(seconds=31)
    assert client.post("/api/auth/otp/resend").status_code == 200              # third and last code
    otp_system.clock.advance(seconds=31)
    assert client.post("/api/auth/otp/resend").json()["error"]["code"] == "otp_resend_limit"
    assert len(otp_system.delivery.sent) == 3
    assert client.post("/api/auth/otp/verify", json={"code": otp_system.delivery.last_code}).status_code == 200


def test_delivery_failure_revokes_the_challenge(otp_system):
    add(otp_system)
    otp_system.delivery.fail = True
    client, response = login(otp_system)
    assert response.status_code == 503 and response.json()["error"]["code"] == "otp_delivery_failed"
    assert client.post("/api/auth/otp/verify", json={"code": "123456"}).status_code == 401


def test_missing_contact_is_refused_after_the_password(tmp_path):
    system = System(tmp_path, control_overrides={"mfa_method": "sms"}, otp_delivery=CapturingDelivery("sms"))
    from cbs_contracts import db as dbutil
    conn = dbutil.connect(system.control_settings.db_path)
    conn.execute("INSERT INTO users (id, username, password_hash, role, created_at) VALUES"
                 " ('u1', 'nophone', (SELECT 'x'), 'operator', '2026-11-10T10:00:00Z')")
    from control_api import security
    conn.execute("UPDATE users SET password_hash = ? WHERE id = 'u1'", (security.hash_password(PASSWORD),))
    conn.close()
    client, response = login(system, "nophone")
    assert response.status_code == 409 and response.json()["error"]["code"] == "mfa_contact_missing"


def test_authenticator_endpoints_are_closed_in_code_mode(otp_system):
    add(otp_system)
    client, _ = login(otp_system)
    for path in ("/api/auth/mfa/enroll", "/api/auth/mfa/confirm", "/api/auth/mfa/verify"):
        assert client.post(path, json={"code": "123456"}).json()["error"]["code"] == "mfa_method_mismatch"


def test_codes_never_reach_the_audit_trail_or_the_database(otp_system):
    add(otp_system, "ada", "administrator")
    client, _ = login(otp_system, "ada")
    code = otp_system.delivery.last_code
    verified = client.post("/api/auth/otp/verify", json={"code": code})
    client.headers["X-CSRF-Token"] = verified.json()["csrf_token"]
    import sqlite3
    raw = sqlite3.connect(otp_system.control_settings.db_path).iterdump()
    assert all(f"'{code}'" not in line for line in raw)
    assert code not in client.get("/api/admin/audit").text


def test_admin_requires_the_contact_for_the_active_method(otp_system):
    add(otp_system, "ada", "administrator")
    client, _ = login(otp_system, "ada")
    client.headers["X-CSRF-Token"] = client.post("/api/auth/otp/verify",
                                                 json={"code": otp_system.delivery.last_code}).json()["csrf_token"]
    missing = client.post("/api/admin/users", json={"username": "bob", "password": PASSWORD, "role": "operator"})
    assert missing.status_code == 422 and missing.json()["error"]["code"].endswith("_required")
    ok = client.post("/api/admin/users", json={"username": "bob", "password": PASSWORD, "role": "operator",
                                               "email": "bob@example.edu", "phone_e164": "+90 555 000 77 66"})
    assert ok.status_code == 201
    listed = {u["username"]: u for u in client.get("/api/admin/users").json()["users"]}
    assert listed["bob"]["phone_e164"] == "+90********66"
    bob_session, _ = login(otp_system, "bob")
    bob_session.post("/api/auth/otp/verify", json={"code": otp_system.delivery.last_code})
    assert bob_session.get("/api/alerts").status_code == 200
    changed = client.patch(f"/api/admin/users/{listed['bob']['id']}", json={"phone_e164": "+905550001111"})
    assert changed.json()["changes"] == {"contact": ["phone"]}
    assert bob_session.get("/api/alerts").status_code == 401                   # contact change ends sessions


def test_sms_codes_travel_through_the_gateway_dispatcher():
    from cbs_sms.dispatchers import AndroidGatewayDispatcher
    import json as _json
    phone = FakeGatewayPhone()
    delivery = SmsOTPDelivery(AndroidGatewayDispatcher(base_url="http://x:8080", username="sms",
                                                       password="secret-pass", transport=phone.transport()))
    delivery.deliver(destination="+905550009988", code="482913", ttl_minutes=5)
    (message,) = phone.messages.values()
    text = message["body"]["textMessage"]["text"]
    assert "482913" in text and message["body"]["ttl"] == 300 and text.isascii()
    phone.next_send_status = 503
    with pytest.raises(OTPDeliveryError):
        delivery.deliver(destination="+905550009988", code="111111", ttl_minutes=5)


def test_email_message_is_built_and_sent_over_starttls(monkeypatch):
    calls = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls["server"] = (host, port)
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def starttls(self, context):
            calls["starttls"] = True
        def login(self, user, password):
            calls["login"] = user
        def send_message(self, message):
            calls["to"], calls["body"] = message["To"], message.get_content()

    monkeypatch.setattr(otp_module.smtplib, "SMTP", FakeSMTP)
    otp_module.EmailOTPDelivery(host="smtp.example.edu", port=587, username="sim@example.edu", password="app-pass",
                                sender="Sim <sim@example.edu>").deliver(destination="ada@example.edu", code="246810",
                                                                       ttl_minutes=5)
    assert calls["server"] == ("smtp.example.edu", 587) and calls["starttls"] and calls["login"] == "sim@example.edu"
    assert calls["to"] == "ada@example.edu" and "246810" in calls["body"]


def test_mask_email():
    assert otp_module.mask_email("tarik.saeede@gtu.edu.tr") == "t***@g***.tr"
