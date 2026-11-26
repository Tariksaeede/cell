"""Real-SMS path end to end, with an imitation gateway phone instead of a real one (R-NEW-02).

[EN] Dashboard request -> Computer 1 -> encrypted command -> Computer 2 outbox ->
     AndroidGatewayDispatcher -> HTTP -> fake phone. Only the phone is imitated.
[TR] Panel isteği -> Bilgisayar 1 -> şifreli komut -> Bilgisayar 2 giden kutusu ->
     AndroidGatewayDispatcher -> HTTP -> sahte telefon. Yalnızca telefon taklittir.
"""

from __future__ import annotations

from cbs_sms.dispatchers import AndroidGatewayDispatcher
from fake_phone import FakeGatewayPhone

SMS = ["virtual_mobile", "sms"]


def real_system(make_system, **overrides):
    phone = FakeGatewayPhone()
    dispatcher = AndroidGatewayDispatcher(base_url="http://192.168.1.50:8080", username="sms",
                                          password="secret-pass", transport=phone.transport())
    system = make_system(real_dispatcher=dispatcher, sms_real_enabled=True, **overrides)
    return system, phone


def start_real(system, operator, **extra) -> str:
    response = system.launch(operator, system.make_alert(operator, **extra.pop("alert", {})), SMS,
                             sms_mode="real", confirm_real_sms=True, **extra)
    assert response.status_code == 201, response.text
    system.engine.tick()
    return response.json()["run_id"]


def job(system, operator, run_id) -> dict:
    (only,) = system.status(operator, run_id)["sms_jobs"]
    return only


def test_real_run_reaches_the_gateway_with_ttl_and_progresses_by_polling(make_system):
    system, phone = real_system(make_system)
    operator = system.signed_in()
    system.add_recipient()
    run_id = start_real(system, operator)

    (message,) = phone.messages.values()
    assert message["body"]["phoneNumbers"] == ["+905550001234"]
    assert message["body"]["ttl"] == 600                     # the phone will not send after expiry
    assert message["body"]["textMessage"]["text"].startswith("TEST ONLY")
    current = job(system, operator, run_id)
    assert (current["state"], current["dispatcher"], current["raw_status"]) == ("accepted", "android_gateway", "Pending")

    phone.set_state(current["job_id"], "Sent")
    system.clock.advance(seconds=2)
    system.engine.tick()
    assert job(system, operator, run_id)["state"] == "accepted"          # not polled again before 5 s

    system.clock.advance(seconds=4)
    system.engine.tick()
    assert job(system, operator, run_id)["state"] == "sent"
    phone.set_state(current["job_id"], "Delivered")
    system.clock.advance(seconds=6)
    system.engine.tick()
    final = system.status(operator, run_id)
    assert final["sms_jobs"][0]["state"] == "delivered"
    sms_delivery = [d for d in final["deliveries"] if d["channel"] == "sms"][0]
    assert (sms_delivery["state"], sms_delivery["evidence"]) == ("completed", "provider_delivered")
    actions = [r["action"] for r in system.rows("SELECT action FROM sms_attempts ORDER BY id")]
    assert actions == ["submit", "poll", "poll"]
    assert len(phone.messages) == 1


def test_polling_stops_after_the_window(make_system):
    system, phone = real_system(make_system)
    operator = system.signed_in()
    system.add_recipient()
    run_id = start_real(system, operator, alert={"valid_minutes": 60})
    system.clock.advance(minutes=16)
    requests_before = len(phone.requests)
    system.engine.tick()
    assert len(phone.requests) == requests_before
    assert job(system, operator, run_id)["state"] == "accepted"


def test_status_polling_continues_after_the_run_is_stopped(make_system):
    system, phone = real_system(make_system)
    operator = system.signed_in()
    system.add_recipient()
    run_id = start_real(system, operator)
    operator.post(f"/api/runs/{run_id}/stop")
    phone.set_state(job(system, operator, run_id)["job_id"], "Delivered")
    system.clock.advance(seconds=6)
    system.engine.tick()
    assert job(system, operator, run_id)["state"] == "delivered"        # a submitted SMS stays observable


def test_lost_answer_is_reconciled_from_the_phone_without_resending(make_system):
    system, phone = real_system(make_system)
    operator = system.signed_in()
    system.add_recipient()
    phone.drop_response_after_accept = True
    run_id = start_real(system, operator)
    phone.drop_response_after_accept = False
    system.engine.tick()
    current = job(system, operator, run_id)
    assert current["state"] == "accepted" and len(phone.messages) == 1
    states = [r["normalized_status"] for r in system.rows("SELECT normalized_status FROM sms_attempts ORDER BY id")]
    assert states == ["unknown", "accepted"]


def test_gateway_offline_fails_safely_and_other_channels_continue(make_system):
    import httpx

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    dispatcher = AndroidGatewayDispatcher(base_url="http://192.168.1.50:8080", username="u", password="p",
                                          transport=httpx.MockTransport(refuse))
    system = make_system(real_dispatcher=dispatcher, sms_real_enabled=True)
    operator = system.signed_in()
    system.add_recipient()
    run_id = start_real(system, operator)
    status = system.status(operator, run_id)
    assert (status["sms_jobs"][0]["state"], status["sms_jobs"][0]["error_code"]) == ("failed", "gateway_unreachable")
    assert any(d["channel"] == "virtual_mobile" and d["state"] == "completed" for d in status["deliveries"])
    for _ in range(3):
        system.engine.tick()
    assert len(system.rows("SELECT * FROM sms_attempts")) == 1           # failure is not retried automatically


def test_manual_observation_is_recorded_as_separate_evidence(make_system):
    system, phone = real_system(make_system)
    operator = system.signed_in()
    system.add_recipient()
    run_id = start_real(system, operator)
    job_id = job(system, operator, run_id)["job_id"]
    seen = operator.post(f"/api/runs/{run_id}/sms-jobs/{job_id}/observation",
                         json={"observed_at": "2026-11-10T10:00:07Z", "note": "Seen on Burak's phone"})
    assert seen.status_code == 200, seen.text
    assert seen.json()["submit_to_observation_ms"] == 7000
    phone.set_state(job_id, "Delivered")
    system.clock.advance(seconds=6)
    system.engine.tick()
    status = system.status(operator, run_id)
    sms_delivery = [d for d in status["deliveries"] if d["channel"] == "sms"][0]
    assert sms_delivery["evidence"] == "manual_observation"                 # not overwritten by the later report
    assert status["sms_jobs"][0]["state"] == "delivered"
    assert status["sms_jobs"][0]["observed_at"] == "2026-11-10T10:00:07Z"
    again = operator.post(f"/api/runs/{run_id}/sms-jobs/{job_id}/observation",
                          json={"observed_at": "2026-11-10T10:00:09Z"})
    assert again.json()["already_recorded"] is True


def test_observation_rules(system):
    operator = system.signed_in()
    system.add_recipient()
    run_id = system.launch(operator, system.make_alert(operator), SMS).json()["run_id"]
    system.engine.tick()
    job_id = job(system, operator, run_id)["job_id"]
    mock = operator.post(f"/api/runs/{run_id}/sms-jobs/{job_id}/observation", json={"observed_at": "2026-11-10T10:00:05Z"})
    assert mock.status_code == 409 and mock.json()["error"]["code"] == "mock_sms_not_observable"
    future = operator.post(f"/api/runs/{run_id}/sms-jobs/{job_id}/observation", json={"observed_at": "2026-11-10T11:00:00Z"})
    assert future.json()["error"]["code"] == "observed_in_future"


def test_turkish_text_is_transliterated_and_the_preview_says_so(make_system):
    system, phone = real_system(make_system)
    operator = system.signed_in()
    system.add_recipient()
    alert_id = system.make_alert(operator, instruction="Kıyıdan uzaklaşın, yüksek bölgelere çıkın.")
    preview = operator.post("/api/runs/preview", json={"alert_id": alert_id, "channels": SMS, "sms_mode": "real"}).json()
    assert preview["sms"]["transliterated"] is True and preview["sms"]["encoding"]["encoding"] == "GSM-7"
    assert "Kiyidan uzaklasin, yüksek bölgelere cikin." in preview["sms"]["body"]
    assert preview["sms"]["dispatcher"] == "android_gateway" and preview["sms"]["real_available"] is True


def test_transliteration_can_be_switched_off(make_system):
    system = make_system(sms_transliterate=False)
    operator = system.signed_in()
    system.add_recipient()
    alert_id = system.make_alert(operator, instruction="Kıyıdan uzaklaşın.")
    sms = operator.post("/api/runs/preview", json={"alert_id": alert_id, "channels": SMS}).json()["sms"]
    assert "Kıyıdan uzaklaşın." in sms["body"] and sms["encoding"]["encoding"] == "UCS-2"


def test_recipient_in_an_outage_cell_is_skipped_with_a_reason(system):
    operator = system.signed_in()
    system.add_recipient(cell_id="C2")
    run_id = system.launch(operator, system.make_alert(operator), SMS, disabled_cells=["C2"]).json()["run_id"]
    system.engine.tick()
    reasons = [e["error_code"] for e in system.status(operator, run_id)["events"] if e["channel"] == "sms"]
    assert reasons == ["cell_unavailable", "no_eligible_recipient"]


def test_recipients_follow_their_mapped_cells(system):
    operator = system.signed_in()
    system.add_recipient("+905550001111", cell_id="C1", label="Outside")
    system.add_recipient("+905550002222", cell_id="C6", label="Inside")
    run_id = system.launch(operator, system.make_alert(operator), SMS).json()["run_id"]       # C2, C3, C5, C6
    system.engine.tick()
    (sent,) = system.mock_sms.sent.values()
    assert sent["to"] == "+905550002222"
    assert job(system, operator, run_id)["cell_id"] == "C6"


def test_admin_gateway_check_sends_nothing(make_system):
    system, phone = real_system(make_system)
    admin = system.signed_in("ada", "administrator")
    report = admin.get("/api/admin/sms-gateway").json()
    assert report["reachable"] is True and report["credentials_accepted"] is True and phone.messages == {}
    operator = system.signed_in("olivia")
    assert operator.get("/api/admin/sms-gateway").status_code == 403
