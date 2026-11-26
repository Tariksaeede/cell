"""AUTH and AUTHZ groups (FR-01, FR-02): mandatory two-factor login and server-side permissions."""

from __future__ import annotations

import uuid

from conftest import PASSWORD, SERVICE_TOKEN

PROTECTED = [
    ("GET", "/api/alerts"), ("POST", "/api/alerts"), ("GET", "/api/runs"), ("POST", "/api/runs"),
    ("POST", "/api/runs/preview"), ("POST", "/api/runs/some-run/stop"), ("GET", "/api/runs/some-run"),
    ("GET", "/api/scenario"), ("GET", "/api/admin/users"), ("POST", "/api/admin/users"),
    ("GET", "/api/admin/test-recipients"), ("POST", "/api/admin/test-recipients"), ("GET", "/api/admin/audit"),
]


def code_of(response) -> str:
    return response.json()["error"]["code"]


def test_password_and_totp_grant_a_full_session(system):
    client = system.signed_in()
    me = client.get("/api/auth/me").json()
    assert me["state"] == "authenticated"
    assert me["user"]["role"] == "operator"
    assert client.get("/api/alerts").status_code == 200


def test_password_alone_never_reaches_protected_operations(system):
    """R-NEW-01: zero protected operations accepted before MFA completes, even when called directly."""
    system.add_user("olivia")
    client = system.password_login("olivia")
    assert client.get("/api/auth/me").json()["state"] == "mfa_enroll"
    for method, path in PROTECTED:
        response = client.request(method, path, json={}, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert response.status_code == 401, (method, path, response.text)
        assert code_of(response) == "mfa_session_required"


def test_enrolled_user_with_password_only_cannot_launch_a_run(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator)
    second_browser = system.password_login("olivia")          # password verified, TOTP not yet given
    assert second_browser.get("/api/auth/me").json()["state"] == "mfa_verify"
    response = system.launch(second_browser, alert_id, ["virtual_mobile"])
    assert response.status_code == 401 and code_of(response) == "mfa_session_required"
    assert system.rows("SELECT * FROM runs") == []


def test_enrollment_started_but_unconfirmed_unlocks_nothing(system):
    system.add_user("olivia")
    client = system.password_login("olivia")
    assert client.post("/api/auth/mfa/enroll").status_code == 200
    assert client.get("/api/alerts").status_code == 401
    # An unconfirmed credential cannot be used through the verify endpoint either.
    assert client.post("/api/auth/mfa/verify", json={"code": "000000"}).status_code == 401


def test_wrong_and_missing_code_are_rejected(system):
    system.signed_in()
    client = system.password_login("olivia")
    assert code_of(client.post("/api/auth/mfa/verify", json={"code": "000000"})) == "invalid_code"
    assert code_of(client.post("/api/auth/mfa/verify", json={})) == "invalid_code"
    assert client.get("/api/alerts").status_code == 401


def test_code_outside_the_tolerance_window_is_rejected(system):
    system.signed_in()
    system.clock.advance(minutes=5)
    client = system.password_login("olivia")
    stale = system.code("olivia", offset_steps=-3)
    assert client.post("/api/auth/mfa/verify", json={"code": stale}).status_code == 401
    adjacent = system.code("olivia", offset_steps=-1)        # one step of clock tolerance is allowed
    assert client.post("/api/auth/mfa/verify", json={"code": adjacent}).status_code == 200


def test_a_successful_code_cannot_start_another_session(system):
    system.signed_in()
    system.clock.advance(minutes=5)
    used = system.code("olivia")
    first = system.password_login("olivia")
    assert first.post("/api/auth/mfa/verify", json={"code": used}).status_code == 200
    second = system.password_login("olivia")
    assert second.post("/api/auth/mfa/verify", json={"code": used}).status_code == 401
    assert second.get("/api/alerts").status_code == 401


def test_challenge_expires_after_five_minutes(system):
    system.signed_in()
    client = system.password_login("olivia")
    system.clock.advance(minutes=5, seconds=1)
    response = client.post("/api/auth/mfa/verify", json={"code": system.code("olivia")})
    assert response.status_code == 401 and code_of(response) == "login_required"


def test_challenge_locks_after_five_wrong_codes(system):
    system.signed_in()
    system.clock.advance(minutes=5)
    client = system.password_login("olivia")
    for _ in range(4):
        assert code_of(client.post("/api/auth/mfa/verify", json={"code": "000000"})) == "invalid_code"
    assert code_of(client.post("/api/auth/mfa/verify", json={"code": "000000"})) == "challenge_locked"
    # Even the correct code is useless on a locked challenge.
    assert client.post("/api/auth/mfa/verify", json={"code": system.code("olivia")}).status_code == 401


def test_repeated_password_failures_are_throttled(system):
    system.add_user("olivia")
    client = system.browser()
    for _ in range(10):
        response = client.post("/api/auth/login", json={"username": "olivia", "password": "wrong"})
        assert response.status_code == 401
    blocked = client.post("/api/auth/login", json={"username": "olivia", "password": PASSWORD})
    assert blocked.status_code == 429


def test_unknown_user_and_wrong_password_look_the_same(system):
    system.add_user("olivia")
    client = system.browser()
    a = client.post("/api/auth/login", json={"username": "olivia", "password": "wrong"})
    b = client.post("/api/auth/login", json={"username": "nobody", "password": "wrong"})
    assert a.status_code == b.status_code == 401
    assert code_of(a) == code_of(b) == "invalid_credentials"


def test_recovery_code_works_exactly_once(system):
    client = system.signed_in()
    recovery = client.recovery_codes[0]
    first = system.password_login("olivia")
    assert first.post("/api/auth/mfa/verify", json={"recovery_code": recovery}).status_code == 200
    second = system.password_login("olivia")
    assert second.post("/api/auth/mfa/verify", json={"recovery_code": recovery}).status_code == 401


def test_logout_ends_the_session(system):
    client = system.signed_in()
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/alerts").status_code == 401


def test_session_is_rotated_and_cookies_are_hardened(system):
    system.add_user("olivia")
    client = system.browser()
    login = client.post("/api/auth/login", json={"username": "olivia", "password": PASSWORD})
    challenge_cookie = login.headers["set-cookie"]
    assert "cbs_preauth=" in challenge_cookie
    for flag in ("HttpOnly", "Secure", "SameSite=strict"):
        assert flag in challenge_cookie
    system.secrets["olivia"] = client.post("/api/auth/mfa/enroll").json()["secret"]
    preauth_token = client.cookies.get("cbs_preauth")
    confirm = client.post("/api/auth/mfa/confirm", json={"code": system.code("olivia")})
    session_cookie = [h for h in confirm.headers.get_list("set-cookie") if h.startswith("cbs_session=")][0]
    for flag in ("HttpOnly", "Secure", "SameSite=strict"):
        assert flag in session_cookie
    assert client.cookies.get("cbs_session") != preauth_token
    # The spent challenge token is worthless as a session.
    other = system.browser()
    other.cookies.set("cbs_session", preauth_token)
    assert other.get("/api/alerts").status_code == 401


def test_idle_and_absolute_session_limits(system):
    client = system.signed_in()
    system.clock.advance(minutes=29)
    assert client.get("/api/alerts").status_code == 200          # activity resets the idle timer
    system.clock.advance(minutes=31)
    assert client.get("/api/alerts").status_code == 401

    again = system.password_login("olivia")
    again.post("/api/auth/mfa/verify", json={"code": system.code("olivia")})
    for _ in range(17):                                          # stay active past eight hours
        system.clock.advance(minutes=29)
        last = again.get("/api/alerts")
    assert last.status_code == 401


def test_mutations_need_the_csrf_token(system):
    client = system.signed_in()
    token = client.headers.pop("X-CSRF-Token")
    response = client.post("/api/alerts", json=system.alert_input())
    assert response.status_code == 403 and code_of(response) == "csrf_failed"
    cross = client.post("/api/alerts", json=system.alert_input(),
                        headers={"X-CSRF-Token": token, "Origin": "https://evil.example"})
    assert cross.status_code == 403 and code_of(cross) == "origin_not_allowed"


def test_secrets_never_reach_the_audit_trail(system):
    admin = system.signed_in("ada", "administrator")
    trail = admin.get("/api/admin/audit").text
    assert PASSWORD not in trail
    assert system.secrets["ada"] not in trail
    for recovery in admin.recovery_codes:
        assert recovery not in trail


# ---- authorization ---------------------------------------------------------

def test_operator_cannot_use_administrator_endpoints(system):
    operator = system.signed_in()
    for method, path in [("GET", "/api/admin/users"), ("POST", "/api/admin/users"),
                         ("GET", "/api/admin/test-recipients"), ("POST", "/api/admin/test-recipients"),
                         ("GET", "/api/admin/audit")]:
        response = operator.request(method, path, json={
            "username": "x", "password": PASSWORD, "role": "administrator",
            "label": "x", "phone_e164": "+905550001234", "receiver_id": "PHONE-1", "consent_confirmed": True})
        assert response.status_code == 403, (method, path)
    assert system.rows("SELECT * FROM sms_recipients") == []


def test_administrator_provisions_users_and_role_change_revokes_sessions(system):
    admin = system.signed_in("ada", "administrator")
    created = admin.post("/api/admin/users", json={"username": "olivia", "password": PASSWORD, "role": "operator"})
    assert created.status_code == 201
    operator = system.enroll("olivia")
    assert operator.get("/api/alerts").status_code == 200
    assert admin.patch(f"/api/admin/users/{created.json()['id']}", json={"disabled": True}).status_code == 200
    assert operator.get("/api/alerts").status_code == 401            # existing session is dead
    assert system.browser().post("/api/auth/login",
                                 json={"username": "olivia", "password": PASSWORD}).status_code == 401


def test_mfa_reset_needs_step_up_and_forces_re_enrollment(system):
    admin = system.signed_in("ada", "administrator")
    system.add_user("olivia")
    operator = system.enroll("olivia")
    user_id = [u for u in admin.get("/api/admin/users").json()["users"] if u["username"] == "olivia"][0]["id"]
    bad = admin.post(f"/api/admin/users/{user_id}/mfa-reset",
                     json={"totp_code": "000000", "reason": "verified in person"})
    assert bad.status_code == 403
    assert operator.get("/api/alerts").status_code == 200
    system.clock.advance(seconds=60)
    ok = admin.post(f"/api/admin/users/{user_id}/mfa-reset",
                    json={"totp_code": system.code("ada"), "reason": "verified in person"})
    assert ok.status_code == 200
    assert operator.get("/api/alerts").status_code == 401
    # Reset is not a bypass: the next login is restricted until a new enrollment is confirmed.
    relogin = system.password_login("olivia")
    assert relogin.get("/api/auth/me").json()["state"] == "mfa_enroll"
    assert relogin.get("/api/alerts").status_code == 401


def test_last_administrator_cannot_be_disabled(system):
    admin = system.signed_in("ada", "administrator")
    me = admin.get("/api/auth/me").json()["user"]["id"]
    assert admin.patch(f"/api/admin/users/{me}", json={"disabled": True}).status_code == 409


def test_receiver_token_authorises_nothing_but_its_own_events(system):
    token = system.client_token("TV-1")
    headers = {"Authorization": f"Bearer {token}"}
    for method, path in [("GET", "/internal/sms-recipients"), ("POST", "/internal/sms-recipients"),
                         ("POST", "/internal/runs"), ("GET", "/internal/scenarios/campus-grid"),
                         ("POST", "/internal/targeting/preview"), ("GET", "/internal/runs/x/status")]:
        assert system.dist.request(method, path, headers=headers, json={}).status_code == 401, path
    # And it is not an operator session on Computer 1.
    browser = system.browser()
    browser.cookies.set("cbs_session", token)
    assert browser.get("/api/admin/users").status_code == 401


def test_internal_api_requires_the_service_credential(system):
    assert system.dist.get("/internal/scenarios/campus-grid").status_code == 401
    ok = system.dist.get("/internal/scenarios/campus-grid", headers={"Authorization": f"Bearer {SERVICE_TOKEN}"})
    assert ok.status_code == 200
