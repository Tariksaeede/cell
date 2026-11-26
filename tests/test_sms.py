"""SMS group (FR-11, FR-13): R-NEW-02 SMS during simulations, with safe defaults.

Every test here uses the mock gateway or an in-memory stand-in for a real
provider. No test can send a real SMS.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from cbs_sms.dispatchers import MockSMSDispatcher, SendResult, SmsAmbiguousError
from distribution.sms import mask_phone, normalize_phone, render_sms
from tests_helpers import FakeRealGateway

SMS = ["virtual_mobile", "sms"]


def jobs(system) -> list[dict]:
    return system.rows("SELECT * FROM sms_jobs ORDER BY created_at")


def start(system, operator, **launch) -> str:
    alert_id = launch.pop("alert_id", None) or system.make_alert(operator)
    response = system.launch(operator, alert_id, launch.pop("channels", SMS), **launch)
    assert response.status_code == 201, response.text
    system.engine.tick()
    return response.json()["run_id"]


# ---- mock mode ---------------------------------------------------------------

def test_mock_run_sends_the_expected_text_to_the_eligible_recipient(system):
    operator = system.signed_in()
    recipient_id = system.add_recipient("+905550001234")
    run_id = start(system, operator)
    status = system.status(operator, run_id)

    (job,) = status["sms_jobs"]
    assert job["state"] == "mock" and job["mode"] == "mock"
    assert job["recipient"] == "+90********34"                      # masked everywhere outside Computer 2's table
    (sent,) = system.mock_sms.sent.values()
    assert sent["to"] == "+905550001234"
    identifier = status["run"]["alert_identifier"]
    assert sent["body"] == (
        "TEST ONLY Flood exercise - Synthetic sector A.\n"
        f"Move to the designated safe area. Ref {identifier}.\n"
        "Valid until 10:10 UTC. Classroom simulation."
    )
    assert "<alert" not in sent["body"] and "xmlns" not in sent["body"]
    delivery = [d for d in status["deliveries"] if d["channel"] == "sms"][0]
    assert (delivery["target_id"], delivery["state"], delivery["evidence"]) == (recipient_id, "completed", "mock_gateway")
    assert "+905550001234" not in str(status)                         # full number never reaches Computer 1


def test_preview_shows_the_exact_text_that_is_then_sent(system):
    operator = system.signed_in()
    system.add_recipient()
    alert_id = system.make_alert(operator)
    preview = operator.post("/api/runs/preview", json={"alert_id": alert_id, "channels": SMS}).json()["sms"]
    assert preview["recipients"] == [{"label": "Team phone", "recipient": "+90********34",
                                      "cell_id": "C2", "eligible": True, "reason": "eligible"}]
    assert preview["encoding"]["encoding"] == "GSM-7" and preview["encoding"]["segments"] == 1
    start(system, operator, alert_id=alert_id)
    assert jobs(system)[0]["body"] == preview["body"] and preview["length"] == len(preview["body"])


def test_recipient_whose_simulated_cell_is_not_selected_gets_no_sms(system):
    operator = system.signed_in()
    system.add_recipient()
    alert_id = system.make_alert(operator, polygon=system.box(210, 10, 290, 90))     # GEO-01: C3 only; phone is in C2
    run_id = start(system, operator, alert_id=alert_id)
    assert jobs(system) == [] and system.mock_sms.sent == {}
    events = system.status(operator, run_id)["events"]
    assert [e["error_code"] for e in events if e["channel"] == "sms"] == ["no_eligible_recipient"]


def test_recipient_in_a_cell_outage_gets_no_sms(system):
    operator = system.signed_in()
    system.add_recipient()
    start(system, operator, disabled_cells=["C2"])
    assert jobs(system) == [] and system.mock_sms.sent == {}


def test_no_sms_when_the_channel_is_not_selected(system):
    operator = system.signed_in()
    system.add_recipient()
    start(system, operator, channels=["virtual_mobile", "billboard"])
    assert jobs(system) == []


def test_recipient_limit_is_one_per_run_by_default(system):
    operator = system.signed_in()
    system.add_recipient("+905550001234")
    system.add_recipient("+905550005678")
    run_id = start(system, operator)
    assert len(jobs(system)) == 1 and len(system.mock_sms.sent) == 1
    skipped = [e for e in system.status(operator, run_id)["events"] if e["error_code"] == "recipient_limit"]
    assert len(skipped) == 1 and skipped[0]["detail"]["recipient"] == "+90********78"


def test_removed_recipient_is_not_messaged(system):
    operator = system.signed_in()
    admin = system.signed_in("ada", "administrator")
    recipient_id = system.add_recipient()
    assert admin.delete(f"/api/admin/test-recipients/{recipient_id}").status_code == 200
    start(system, operator)
    assert jobs(system) == []


def test_recipient_registration_requires_consent_valid_number_and_a_phone_receiver(system):
    admin = system.signed_in("ada", "administrator")
    base = {"label": "Team phone", "phone_e164": "+90 555 000 12 34", "cell_id": "C2", "consent_confirmed": True}
    for change, code in [({"consent_confirmed": False}, "consent_required"), ({"phone_e164": "05550001234"}, "invalid_phone"),
                         ({"cell_id": "C99"}, "unknown_cell")]:
        response = admin.post("/api/admin/test-recipients", json={**base, **change})
        assert response.status_code == 422 and response.json()["error"]["code"] == code
    created = admin.post("/api/admin/test-recipients", json=base)
    assert created.status_code == 201 and created.json()["recipient"] == "+90********34"
    listed = admin.get("/api/admin/test-recipients").json()
    assert "+905550001234" not in str(listed) and listed["real_sms_block"] == "real_sms_disabled"
    assert "+905550001234" not in admin.get("/api/admin/audit").text


# ---- exactly one logical job ------------------------------------------------------

def test_repeats_refreshes_reconnects_and_receipts_leave_exactly_one_job(system):
    operator = system.signed_in()
    system.add_recipient()
    alert_id = system.make_alert(operator)
    key = str(uuid.uuid4())
    run_id = system.launch(operator, alert_id, SMS + ["tv"], key=key).json()["run_id"]
    system.engine.tick()
    token = system.client_token("TV-1")
    for _ in range(3):
        assert system.launch(operator, alert_id, SMS + ["tv"], key=key).status_code == 200    # repeated HTTP submission
        operator.get(f"/api/runs/{run_id}")                                                    # page refresh
        operator.get(f"/api/runs/{run_id}/events")
        with system.dist.websocket_connect("/clients/events") as ws:                           # client reconnect
            ws.send_json({"type": "auth", "token": token})
            ws.receive_json()
            event = ws.receive_json()
        system.dist.post("/clients/receipts", headers={"Authorization": f"Bearer {token}"},
                         json={"event_id": event["event_id"], "receipt": "displayed"})         # repeated receipt
        system.engine.tick()
    assert len(jobs(system)) == 1 and len(system.mock_sms.sent) == 1
    assert len(system.rows("SELECT * FROM sms_attempts")) == 1


def test_database_refuses_a_second_job_for_the_same_run_recipient_and_channel(system):
    import sqlite3

    import pytest

    operator = system.signed_in()
    system.add_recipient()
    start(system, operator)
    job = jobs(system)[0]
    conn = system.engine.connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO sms_jobs (id, run_id, recipient_id, channel, mode, state, body, created_at, updated_at)"
            " VALUES ('dup', ?, ?, 'sms', 'mock', 'pending', 'x', 'now', 'now')", (job["run_id"], job["recipient_id"]))


def test_a_new_intentional_run_creates_a_new_job(system):
    operator = system.signed_in()
    system.add_recipient()
    alert_id = system.make_alert(operator)
    first = start(system, operator, alert_id=alert_id)
    operator.post(f"/api/runs/{first}/stop")
    second = start(system, operator, alert_id=alert_id)
    assert [j["run_id"] for j in jobs(system)] == [first, second] and len(system.mock_sms.sent) == 2


# ---- failure handling ---------------------------------------------------------------

def test_provider_error_is_recorded_and_does_not_block_other_channels(system):
    operator = system.signed_in()
    system.add_recipient()
    system.mock_sms.behaviour = "fail"
    run_id = start(system, operator, channels=["virtual_mobile", "billboard", "sms"])
    status = system.status(operator, run_id)
    assert status["run"]["state"] == "running"
    assert status["sms_jobs"][0]["state"] == "failed" and status["sms_jobs"][0]["error_code"] == "mock_provider_error"
    states = {(d["channel"], d["state"]) for d in status["deliveries"]}
    assert ("billboard", "attempted") in states and ("virtual_mobile", "completed") in states and ("sms", "failed") in states
    for _ in range(3):
        system.engine.tick()
    assert len(system.rows("SELECT * FROM sms_attempts")) == 1         # a failed job is not retried by itself
    operator.post(f"/api/runs/{run_id}/stop")
    assert system.status(operator, run_id)["run"]["summary"] == "stopped-with-errors"


def test_ambiguous_timeout_becomes_unknown_and_is_reconciled_not_resent(system):
    operator = system.signed_in()
    system.add_recipient()
    system.mock_sms.behaviour = "timeout_after"                         # provider got it; we never saw the answer
    run_id = start(system, operator)
    system.mock_sms.behaviour = "ok"
    for _ in range(3):
        system.engine.tick()
    assert len(system.mock_sms.sent) == 1                               # never submitted twice
    attempts = system.rows("SELECT action, normalized_status FROM sms_attempts ORDER BY id")
    assert attempts == [{"action": "submit", "normalized_status": "unknown"},
                        {"action": "reconcile", "normalized_status": "mock"}]
    assert system.status(operator, run_id)["sms_jobs"][0]["state"] == "mock"


def test_unknown_outcome_the_provider_cannot_resolve_waits_for_operator_review(make_system):
    gateway = FakeRealGateway(send=SmsAmbiguousError("timeout"), can_query=False)
    system = make_system(real_dispatcher=gateway, sms_real_enabled=True)
    operator = system.signed_in()
    system.add_recipient()
    run_id = start(system, operator, sms_mode="real", confirm_real_sms=True)
    for _ in range(4):
        system.engine.tick()
    (job,) = system.status(operator, run_id)["sms_jobs"]
    assert job["state"] == "unknown" and job["needs_review"] is True
    assert gateway.send_calls == 1                                      # no automatic resend, ever


def test_job_interrupted_mid_submission_is_unknown_after_restart(system):
    operator = system.signed_in()
    system.add_recipient()
    run_id = system.launch(operator, system.make_alert(operator), SMS).json()["run_id"]
    system.engine._start_run(run_id, system.clock.now)
    conn = system.engine.connect()
    conn.execute("UPDATE sms_jobs SET state = 'submitting'")             # crash between claim and provider answer
    system.engine.recover()
    system.engine.tick()
    assert jobs(system)[0]["state"] in ("unknown", "failed")              # reconciled; the mock reports 'not submitted'
    assert system.mock_sms.sent == {}                                     # and nothing was (re)sent


def test_stop_and_expiry_cancel_unsent_sms(system):
    operator = system.signed_in()
    system.add_recipient()
    alert_id = system.make_alert(operator)
    stopped = system.launch(operator, alert_id, SMS).json()["run_id"]
    system.engine._start_run(stopped, system.clock.now)                  # queued, not yet submitted
    operator.post(f"/api/runs/{stopped}/stop")
    expired = system.launch(operator, alert_id, SMS).json()["run_id"]
    system.engine._start_run(expired, system.clock.now)
    system.clock.advance(minutes=11)
    system.engine.finalize(expired, "completed")
    system.engine.tick()
    assert [j["state"] for j in jobs(system)] == ["canceled-before-submit", "canceled-before-submit"]
    assert system.mock_sms.sent == {}
    events = [e["event_type"] for e in system.status(operator, stopped)["events"]]
    assert "sms.canceled" in events


def test_submitted_sms_stays_observable_after_stop(system):
    operator = system.signed_in()
    system.add_recipient()
    run_id = start(system, operator)
    operator.post(f"/api/runs/{run_id}/stop")
    assert system.status(operator, run_id)["sms_jobs"][0]["state"] == "mock"        # not rewritten to 'canceled'


# ---- real mode guards ---------------------------------------------------------------

def test_real_mode_is_refused_by_default(system):
    operator = system.signed_in()
    system.add_recipient()
    alert_id = system.make_alert(operator)
    unconfirmed = system.launch(operator, alert_id, SMS, sms_mode="real")
    assert unconfirmed.status_code == 422 and unconfirmed.json()["error"]["code"] == "real_sms_confirmation_required"
    confirmed = system.launch(operator, alert_id, SMS, sms_mode="real", confirm_real_sms=True)
    assert confirmed.status_code == 409 and confirmed.json()["error"]["code"] == "real_sms_disabled"
    assert system.rows("SELECT * FROM runs") == [] and jobs(system) == []


def test_real_mode_needs_a_configured_provider_and_an_allowlist(make_system):
    system = make_system(sms_real_enabled=True)                          # enabled, but no provider adapter
    operator = system.signed_in()
    alert_id = system.make_alert(operator)
    system.add_recipient()
    response = system.launch(operator, alert_id, SMS, sms_mode="real", confirm_real_sms=True)
    assert response.json()["error"]["code"] == "real_sms_not_configured"
    preview = operator.post("/api/runs/preview", json={"alert_id": alert_id, "channels": SMS, "sms_mode": "real"}).json()
    assert preview["sms"]["real_available"] is False
    assert preview["sms"]["real_unavailable_reason"] == "real_sms_not_configured"


def test_real_mode_with_empty_allowlist_is_refused(make_system):
    system = make_system(real_dispatcher=FakeRealGateway(), sms_real_enabled=True)
    operator = system.signed_in()
    response = system.launch(operator, system.make_alert(operator), SMS, sms_mode="real", confirm_real_sms=True)
    assert response.status_code == 409 and response.json()["error"]["code"] == "sms_allowlist_empty"


def test_confirmed_real_run_submits_once_and_reports_provider_status_separately(make_system):
    gateway = FakeRealGateway(send=SendResult("accepted", provider_message_id="SM123", raw_status="queued"))
    system = make_system(real_dispatcher=gateway, sms_real_enabled=True)
    operator = system.signed_in()
    system.add_recipient()
    run_id = start(system, operator, sms_mode="real", confirm_real_sms=True)
    for _ in range(3):
        system.engine.tick()
    status = system.status(operator, run_id)
    (job,) = status["sms_jobs"]
    assert (job["mode"], job["state"], job["provider_message_id"], job["raw_status"]) == ("real", "accepted", "SM123", "queued")
    assert gateway.send_calls == 1 and system.mock_sms.sent == {}
    assert gateway.messages[0]["body"].startswith("TEST ONLY")
    # Provider acceptance is not delivery: the channel stays 'attempted'.
    delivery = [d for d in status["deliveries"] if d["channel"] == "sms"][0]
    assert (delivery["state"], delivery["evidence"]) == ("attempted", "gateway_accepted")
    import sqlite3
    audit = sqlite3.connect(system.control_settings.db_path).execute(
        "SELECT COUNT(*) FROM audit_events WHERE action = 'sms.real_authorized' AND target = ?", (run_id,)).fetchone()[0]
    assert audit == 1


def test_real_mode_is_ignored_when_sms_channel_is_not_selected(system):
    operator = system.signed_in()
    response = system.launch(operator, system.make_alert(operator), ["virtual_mobile"], sms_mode="real", confirm_real_sms=True)
    assert response.status_code == 201
    assert system.rows("SELECT sms_mode FROM runs") == [{"sms_mode": "mock"}]


# ---- rendering ------------------------------------------------------------------------

def test_long_instruction_is_shortened_and_flagged_and_keeps_the_test_prefix(system):
    from cbs_contracts.alert import Alert
    now = datetime(2026, 11, 10, 10, 0, tzinfo=timezone.utc)
    alert = Alert(identifier="TEST-001", sender="gtu-lab", sent=now, event="Flood exercise", urgency="Immediate",
                  severity="Severe", certainty="Observed", headline="h", instruction="Leave the building. " * 60,
                  effective=now, expires=now.replace(minute=10), area_description="Synthetic sector A",
                  polygon=((0, 0), (1, 0), (1, 1), (0, 0)))
    rendered = render_sms(alert, 320)
    assert rendered.shortened and rendered.length <= 320
    assert rendered.body.startswith("TEST ONLY") and "Ref TEST-001." in rendered.body and "10:10 UTC" in rendered.body


def test_phone_normalisation_and_masking():
    assert normalize_phone("+90 (555) 000-12.34") == "+905550001234"
    assert mask_phone("+905550001234") == "+90********34"
    for bad in ("05550001234", "+0123456789", "+90555", "not a number", ""):
        try:
            normalize_phone(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_mock_gateway_is_idempotent_per_key():
    gateway = MockSMSDispatcher()
    a = gateway.send(to="+905550001234", body="x", idempotency_key="job-1")
    b = gateway.send(to="+905550001234", body="x", idempotency_key="job-1")
    assert a == b and len(gateway.sent) == 1 and gateway.is_real is False
