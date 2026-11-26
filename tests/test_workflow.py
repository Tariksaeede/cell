"""WORKFLOW, CLIENT and BILLBOARD groups (FR-03 to FR-13): the two-computer path end to end."""

from __future__ import annotations

import uuid

import pytest

from conftest import SERVICE_TOKEN

ALL_LOCAL = ["virtual_mobile", "billboard", "tv", "radio"]


def deliveries(status: dict) -> dict:
    return {(d["channel"], d["target_id"]): d for d in status["deliveries"]}


def event_types(status: dict) -> list[str]:
    return [e["event_type"] for e in status["events"]]


def connect(system, receiver_id: str):
    """Open an authenticated receiver WebSocket and return (socket context, token, hello)."""
    token = system.client_token(receiver_id)
    socket = system.dist.websocket_connect("/clients/events")
    ws = socket.__enter__()
    ws.send_json({"type": "auth", "token": token})
    return socket, ws, token, ws.receive_json()


def receipt(system, token: str, event_id: str, kind: str = "displayed"):
    return system.dist.post("/clients/receipts", headers={"Authorization": f"Bearer {token}"},
                            json={"event_id": event_id, "receipt": kind})


# ---- end to end --------------------------------------------------------------

def test_valid_run_reaches_every_selected_local_channel(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator)                     # GEO-02 target: C2, C3, C5, C6
    socket, tv, tv_token, hello = connect(system, "TV-1")
    assert hello == {"type": "hello", "receiver_id": "TV-1", "kind": "tv", "cell_id": "C2",
                     "server_time": "2026-11-10T10:00:00Z"}

    launched = system.launch(operator, alert_id, ALL_LOCAL)
    assert launched.status_code == 201
    run_id = launched.json()["run_id"]
    system.engine.tick()

    status = system.status(operator, run_id)
    assert status["run"]["state"] == "running"
    assert status["run"]["selected_cells"] == ["C2", "C3", "C5", "C6"]
    assert status["run"]["operational_cells"] == ["C2", "C3", "C5", "C6"]
    by_target = deliveries(status)
    # Virtual receivers: modeled reception, clearly labelled as such.
    for receiver in ("VM-03", "VM-04", "VM-05", "VM-07", "VM-09"):
        assert by_target[("virtual_mobile", receiver)]["state"] == "completed"
        assert by_target[("virtual_mobile", receiver)]["evidence"] == "modeled"
    for receiver in ("VM-01", "VM-02", "VM-06", "VM-08", "VM-10"):
        assert ("virtual_mobile", receiver) not in by_target
    # A validated alert is not 'displayed' until a receiver says so.
    assert by_target[("tv", "TV-1")]["state"] == "attempted"
    assert by_target[("billboard", "BILLBOARD-1")]["state"] == "attempted"

    event = tv.receive_json()
    assert event["event_type"] == "client.show" and event["run_id"] == run_id and event["alert_id"] == alert_id
    assert event["content"]["event"] == "Flood exercise"
    assert event["content"]["instruction"] == "Move to the designated safe area."
    assert event["expires_at"] == "2026-11-10T10:10:00Z"
    assert receipt(system, tv_token, event["event_id"]).json() == {"recorded": True, "duplicate": False}
    assert deliveries(system.status(operator, run_id))[("tv", "TV-1")] | {"attempted_at": 0, "completed_at": 0} == {
        "channel": "tv", "target_id": "TV-1", "state": "displayed", "evidence": "app_receipt", "error_code": None,
        "attempted_at": 0, "completed_at": 0}

    # Expiry restores normal content on every local output.
    system.clock.advance(minutes=10, seconds=1)
    system.engine.tick()
    cleared = tv.receive_json()
    assert cleared["event_type"] == "client.clear" and cleared["run_id"] == run_id
    socket.__exit__(None, None, None)
    final = system.status(operator, run_id)
    # Billboard and radio never connected: reported per channel, and the run is not 'failed'.
    assert final["run"]["state"] == "completed" and final["run"]["summary"] == "completed-with-errors"
    assert deliveries(final)[("radio", "RADIO-1")]["error_code"] == "no_receipt"
    assert deliveries(final)[("billboard", "BILLBOARD-1")]["state"] == "failed"
    assert deliveries(final)[("tv", "TV-1")]["state"] == "displayed"


def test_run_with_only_confirmed_channels_completes_cleanly(system):
    operator = system.signed_in()
    run_id = system.launch(operator, system.make_alert(operator), ["virtual_mobile"]).json()["run_id"]
    system.engine.tick()
    system.clock.advance(minutes=11)
    system.engine.tick()
    run = system.status(operator, run_id)["run"]
    assert (run["state"], run["summary"]) == ("completed", "completed")


def test_invalid_alert_creates_no_run_and_no_side_effects(system):
    operator = system.signed_in()
    rejected = operator.post("/api/alerts", json=system.alert_input(instruction="", severity="Enormous"))
    assert rejected.status_code == 422
    body = rejected.json()
    assert body["status"] == "rejected"
    assert {"instruction", "severity"} <= {i["field"] for i in body["issues"]}
    launch = system.launch(operator, body["id"], ALL_LOCAL + ["sms"])
    assert launch.status_code == 409 and launch.json()["error"]["code"] == "alert_not_valid"
    system.engine.tick()
    assert system.rows("SELECT * FROM runs") == [] and system.rows("SELECT * FROM sms_jobs") == []
    listed = operator.get("/api/alerts").json()["alerts"]
    assert [a["status"] for a in listed] == ["rejected"]            # rejected attempts stay in history


def test_expired_alert_cannot_start_a_new_run(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator, valid_minutes=1)
    system.clock.advance(minutes=2)
    response = system.launch(operator, alert_id, ["virtual_mobile"])
    assert response.status_code == 409 and response.json()["error"]["code"] == "alert_expired"
    assert operator.get(f"/api/alerts/{alert_id}").json()["status"] == "expired"
    assert system.rows("SELECT * FROM runs") == []


def test_local_stop_restores_outputs(system):
    operator = system.signed_in()
    run_id = system.launch(operator, system.make_alert(operator), ALL_LOCAL).json()["run_id"]
    system.engine.tick()
    stopped = operator.post(f"/api/runs/{run_id}/stop")
    assert stopped.status_code == 200 and stopped.json()["state"] == "stopped"
    status = system.status(operator, run_id)
    assert status["run"]["state"] == "stopped"
    assert event_types(status).count("client.clear") == 3          # billboard, TV and radio
    # Stopping twice, or after the end, changes nothing.
    again = operator.post(f"/api/runs/{run_id}/stop")
    assert again.status_code == 200
    assert len(system.status(operator, run_id)["events"]) == len(status["events"])


def test_only_one_run_is_active_and_the_same_alert_can_run_again_with_a_new_id(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator)
    first = system.launch(operator, alert_id, ["virtual_mobile"]).json()["run_id"]
    busy = system.launch(operator, alert_id, ["virtual_mobile"])
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "run_active"
    operator.post(f"/api/runs/{first}/stop")
    second = system.launch(operator, alert_id, ["virtual_mobile"])
    assert second.status_code == 201 and second.json()["run_id"] != first


def test_repeated_submission_with_the_same_key_is_one_run(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator)
    key = str(uuid.uuid4())
    first = system.launch(operator, alert_id, ["virtual_mobile"], key=key)
    system.engine.tick()
    events = len(system.rows("SELECT * FROM run_events"))
    second = system.launch(operator, alert_id, ["virtual_mobile"], key=key)
    assert second.status_code == 200 and second.json() == {"run_id": first.json()["run_id"], "state": "accepted", "repeated": True}
    conflict = system.launch(operator, alert_id, ["virtual_mobile", "billboard"], key=key)
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_conflict"
    system.engine.tick()
    assert len(system.rows("SELECT * FROM runs")) == 1
    assert len(system.rows("SELECT * FROM run_events")) == events


def test_outage_repeat_changes_reach_but_not_the_geometric_set(system):
    """Demo step 4: disable one selected cell and repeat as a new run."""
    operator = system.signed_in()
    alert_id = system.make_alert(operator)
    normal_id = system.launch(operator, alert_id, ALL_LOCAL).json()["run_id"]
    system.engine.tick()
    operator.post(f"/api/runs/{normal_id}/stop")
    outage_id = system.launch(operator, alert_id, ALL_LOCAL, disabled_cells=["C2"]).json()["run_id"]
    system.engine.tick()
    normal, outage = system.status(operator, normal_id), system.status(operator, outage_id)
    assert outage_id != normal_id
    assert outage["run"]["selected_cells"] == normal["run"]["selected_cells"]
    assert outage["run"]["operational_cells"] == ["C3", "C5", "C6"]
    assert normal["run"]["metrics"]["receiver_reach"] == 1.0 and outage["run"]["metrics"]["receiver_reach"] == 0.5
    missed = deliveries(outage)
    assert missed[("virtual_mobile", "VM-04")]["state"] == "skipped"
    assert missed[("virtual_mobile", "VM-04")]["error_code"] == "cell_unavailable"
    # A simulated outage is recorded differently from a disconnected client.
    assert missed[("tv", "TV-1")]["error_code"] == "cell_unavailable"
    assert missed[("billboard", "BILLBOARD-1")]["state"] == "skipped"
    assert "client.show" not in event_types(outage)                                     # nothing shown during the outage run
    # The scenario snapshot stored with each run is what produced its result.
    snapshots = {r["run_id"]: r["disabled_cells_json"] for r in system.rows("SELECT run_id, disabled_cells_json FROM runs")}
    assert snapshots == {normal_id: "[]", outage_id: '["C2"]'}


def test_preview_estimates_without_side_effects(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator)
    preview = operator.post("/api/runs/preview", json={"alert_id": alert_id, "channels": ALL_LOCAL + ["sms"],
                                                       "disabled_cells": ["C3"]})
    assert preview.status_code == 200
    body = preview.json()
    assert body["selected_cells"] == ["C2", "C3", "C5", "C6"] and body["operational_cells"] == ["C2", "C5", "C6"]
    assert body["channels"]["virtual_mobile"]["missed_by_outage"] == ["VM-05"]
    assert body["sms"]["mode"] == "mock" and body["sms"]["body"].startswith("TEST ONLY")
    assert {"channel": "sms", "code": "no_eligible_recipient"} in body["warnings"]
    assert system.rows("SELECT * FROM runs") == [] and system.rows("SELECT * FROM run_events") == []


def test_computer_two_unreachable_is_explicit_and_retry_keeps_the_run_id(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator)
    real_submit = system.distribution_client.submit_run
    from control_api.distribution_client import DistributionUnavailable

    def offline(envelope):
        raise DistributionUnavailable("ConnectError")

    system.distribution_client.submit_run = offline
    key = str(uuid.uuid4())
    down = system.launch(operator, alert_id, ["virtual_mobile"], key=key)
    assert down.status_code == 503 and down.json()["error"]["code"] == "distribution_unavailable"
    run_id = down.json()["error"]["run_id"]
    assert operator.get(f"/api/runs/{run_id}").json()["dispatch_state"] == "unavailable"
    system.distribution_client.submit_run = real_submit
    retry = system.launch(operator, alert_id, ["virtual_mobile"], key=key)
    assert retry.status_code == 201 and retry.json()["run_id"] == run_id
    assert len(system.rows("SELECT * FROM runs")) == 1


def test_backend_restart_interrupts_the_live_run_and_restores_idle_outputs(system):
    operator = system.signed_in()
    system.add_recipient()
    run_id = system.launch(operator, system.make_alert(operator), ALL_LOCAL + ["sms"]).json()["run_id"]
    system.engine._start_run(run_id, system.clock.now)            # started, SMS queued, worker not yet run
    assert [j["state"] for j in system.rows("SELECT state FROM sms_jobs")] == ["pending"]

    assert system.engine.recover() == [run_id]                    # what startup does
    status = system.status(operator, run_id)
    assert (status["run"]["state"], status["run"]["summary"]) == ("interrupted", "interrupted")
    assert [j["state"] for j in status["sms_jobs"]] == ["canceled-before-submit"]
    assert event_types(status).count("client.clear") == 3
    system.engine.tick()
    assert system.mock_sms.sent == {}                             # sending did not resume by itself
    assert system.launch(operator, system.make_alert(operator), ["virtual_mobile"]).status_code == 201


# ---- clients -------------------------------------------------------------------

def test_client_outside_the_selected_cells_receives_nothing(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator, polygon=system.box(210, 10, 290, 90))       # GEO-01: C3 only
    socket, tv, _, _ = connect(system, "TV-1")
    run_id = system.launch(operator, alert_id, ALL_LOCAL).json()["run_id"]
    system.engine.tick()
    status = system.status(operator, run_id)
    assert ("tv", "TV-1") not in deliveries(status)
    assert "client.show" not in event_types(status)
    socket.__exit__(None, None, None)


def test_reconnect_replays_active_state_without_new_side_effects(system):
    operator = system.signed_in()
    system.add_recipient()
    run_id = system.launch(operator, system.make_alert(operator), ALL_LOCAL + ["sms"]).json()["run_id"]
    system.engine.tick()
    jobs_before = system.rows("SELECT id, state FROM sms_jobs")
    events_before = len(system.rows("SELECT * FROM run_events"))

    shown = []
    for _ in range(3):                                            # connect late, then reconnect twice
        socket, ws, token, _ = connect(system, "RADIO-1")
        shown.append(ws.receive_json())
        socket.__exit__(None, None, None)
    assert len({e["event_id"] for e in shown}) == 1 and shown[0]["run_id"] == run_id
    system.engine.tick()
    assert system.rows("SELECT id, state FROM sms_jobs") == jobs_before
    assert len(system.rows("SELECT * FROM run_events")) == events_before
    assert len(system.mock_sms.sent) == 1

    # Repeated receipts are recorded once.
    assert receipt(system, token, shown[0]["event_id"]).json()["recorded"] is True
    assert receipt(system, token, shown[0]["event_id"]).json() == {"recorded": False, "duplicate": True}
    assert len(system.rows("SELECT * FROM run_events")) == events_before + 1


def test_reconnect_after_expiry_shows_nothing(system):
    operator = system.signed_in()
    system.launch(operator, system.make_alert(operator), ALL_LOCAL)
    system.engine.tick()
    system.clock.advance(minutes=11)                              # expired, but the worker has not ticked yet
    socket, ws, _, hello = connect(system, "TV-1")
    assert hello["type"] == "hello"
    system.engine.tick()
    assert ws.receive_json()["event_type"] == "client.clear"       # only the clear arrives, never the stale show
    socket.__exit__(None, None, None)


def test_receiver_cannot_acknowledge_another_receivers_event(system):
    operator = system.signed_in()
    system.launch(operator, system.make_alert(operator), ALL_LOCAL)
    system.engine.tick()
    tv_event = system.rows("SELECT event_id FROM run_events WHERE receiver_id = 'TV-1' AND event_type = 'client.show'")[0]
    radio_token = system.client_token("RADIO-1")
    assert receipt(system, radio_token, tv_event["event_id"]).status_code == 404
    assert receipt(system, "not-a-token", tv_event["event_id"]).status_code == 401
    assert system.rows("SELECT state FROM channel_deliveries WHERE target_id = 'TV-1'") == [{"state": "attempted"}]


def test_websocket_rejects_a_bad_token(system):
    with system.dist.websocket_connect("/clients/events") as ws:
        ws.send_json({"type": "auth", "token": SERVICE_TOKEN})     # the service token is not a receiver token
        with pytest.raises(Exception):
            ws.receive_json()


# ---- software billboard ------------------------------------------------------------

def test_billboard_client_gets_signage_config_and_the_full_warning(system):
    operator = system.signed_in()
    socket, board, token, hello = connect(system, "BILLBOARD-1")
    assert hello["kind"] == "billboard" and hello["display"]["rotation_seconds"] == 6
    assert len(hello["display"]["slides"]) >= 1
    run_id = system.launch(operator, system.make_alert(operator), ["billboard"]).json()["run_id"]
    system.engine.tick()
    event = board.receive_json()
    assert event["event_type"] == "client.show" and event["content"]["headline"] == "TEST Flood warning"
    assert event["content"]["instruction"] == "Move to the designated safe area."
    assert receipt(system, token, event["event_id"]).json()["recorded"] is True
    board_delivery = deliveries(system.status(operator, run_id))[("billboard", "BILLBOARD-1")]
    assert (board_delivery["state"], board_delivery["evidence"]) == ("displayed", "app_receipt")
    operator.post(f"/api/runs/{run_id}/stop")
    assert board.receive_json()["event_type"] == "client.clear"
    socket.__exit__(None, None, None)


def test_only_browser_client_receivers_can_be_enrolled(system):
    import pytest as _pytest
    from distribution.engine import Reject
    for receiver in ("BILLBOARD-1", "TV-1", "RADIO-1"):
        assert len(system.client_token(receiver)) > 30
    for receiver in ("VM-01", "PHONE-1", "nobody"):
        with _pytest.raises(Reject):
            system.client_token(receiver)


def test_billboard_outside_selected_cells_shows_nothing(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator, polygon=system.box(210, 10, 290, 90))     # C3 only; billboard is in C2
    run_id = system.launch(operator, alert_id, ["billboard"]).json()["run_id"]
    system.engine.tick()
    assert ("billboard", "BILLBOARD-1") not in deliveries(system.status(operator, run_id))
