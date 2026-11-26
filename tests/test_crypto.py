"""CRYPTO group (FR-07, FR-13): AES-256-GCM envelope, tamper rejection, replay and idempotency."""

from __future__ import annotations

import base64
import os
import uuid
from datetime import timedelta

import pytest

from cbs_contracts import CONTRACT_VERSION
from cbs_contracts.alert import Alert, alert_to_xml
from cbs_contracts.commands import RunCommand, command_bytes, command_digest
from cbs_contracts.envelope import Envelope, EnvelopeError, associated_data, open_envelope, seal
from conftest import SERVICE_TOKEN

AUTH = {"Authorization": f"Bearer {SERVICE_TOKEN}"}


def command(system, run_id: str | None = None, **overrides) -> RunCommand:
    now = system.clock.now
    alert = Alert(
        identifier="TEST-CRYPTO", sender="gtu-lab", sent=now, event="Flood exercise", urgency="Immediate",
        severity="Severe", certainty="Observed", headline="TEST Flood warning",
        instruction="Move to the designated safe area.", effective=now, expires=now + timedelta(minutes=10),
        area_description="Synthetic sector A",
        polygon=((150.0, 50.0), (250.0, 50.0), (250.0, 150.0), (150.0, 150.0), (150.0, 50.0)),
    )
    fields = dict(
        contract_version=CONTRACT_VERSION, alert_id="alert-1", run_id=run_id or str(uuid.uuid4()),
        scenario_id="campus-grid", selected_channels=("virtual_mobile",), sms_mode="mock",
        correlation_id=str(uuid.uuid4()), alert_xml=alert_to_xml(alert).decode(),
    )
    fields.update(overrides)
    return RunCommand(**fields)


def sealed(system, cmd: RunCommand, key: bytes | None = None, key_id: str = "k1", now=None) -> dict:
    return seal(key=key or system.payload_key, key_id=key_id, run_id=cmd.run_id, plaintext=command_bytes(cmd),
                now=now or system.clock.now).model_dump()


def post(system, envelope: dict):
    return system.dist.post("/internal/runs", headers=AUTH, json=envelope)


def assert_no_effects(system):
    assert system.rows("SELECT * FROM runs") == []
    assert system.rows("SELECT * FROM sms_jobs") == []
    assert system.rows("SELECT * FROM run_events") == []
    assert system.transport.frames == []


def flip(b64: str, index: int) -> str:
    raw = bytearray(base64.b64decode(b64))
    raw[index] ^= 0x01
    return base64.b64encode(bytes(raw)).decode()


def test_valid_envelope_is_accepted_once(system):
    cmd = command(system)
    response = post(system, sealed(system, cmd))
    assert response.status_code == 201 and response.json() == {"run_id": cmd.run_id, "state": "accepted", "repeated": False}
    assert len(system.rows("SELECT * FROM runs")) == 1


def test_envelope_uses_a_fresh_nonce_and_the_full_tag(system):
    cmd = command(system)
    a, b = sealed(system, cmd), sealed(system, cmd)
    assert a["nonce"] != b["nonce"] and a["message_id"] != b["message_id"]
    assert len(base64.b64decode(a["nonce"])) == 12
    assert len(base64.b64decode(a["ciphertext"])) == len(command_bytes(cmd)) + 16
    assert b"alert_xml" not in base64.b64decode(a["ciphertext"])


@pytest.mark.parametrize("field,index", [("ciphertext", 0), ("ciphertext", -1), ("nonce", 0)])
def test_modified_ciphertext_tag_or_nonce_is_rejected(system, field, index):
    envelope = sealed(system, command(system))
    envelope[field] = flip(envelope[field], index)
    response = post(system, envelope)
    assert response.status_code == 400 and response.json()["error"]["code"] == "authentication_failed"
    assert_no_effects(system)


@pytest.mark.parametrize("field,value", [
    ("run_id", "another-run"), ("message_id", str(uuid.uuid4())),
    ("sent_at", "2026-11-10T09:59:59Z"), ("expires_at", "2026-11-10T23:00:00Z"),
])
def test_modified_associated_data_is_rejected(system, field, value):
    envelope = sealed(system, command(system))
    envelope[field] = value
    response = post(system, envelope)
    assert response.status_code == 400 and response.json()["error"]["code"] == "authentication_failed"
    assert_no_effects(system)


def test_wrong_key_and_unknown_key_id_are_rejected(system):
    wrong = post(system, sealed(system, command(system), key=os.urandom(32)))
    assert wrong.json()["error"]["code"] == "authentication_failed"
    unknown = post(system, sealed(system, command(system), key_id="k9"))
    assert unknown.json()["error"]["code"] == "unknown_key"
    assert_no_effects(system)
    assert [r["code"] for r in system.rows("SELECT code FROM intake_rejections")] == ["authentication_failed", "unknown_key"]


def test_stale_and_future_envelopes_are_rejected(system):
    cmd = command(system)
    old = sealed(system, cmd, now=system.clock.now - timedelta(minutes=5))
    assert post(system, old).json()["error"]["code"] == "stale_envelope"
    future = sealed(system, cmd, now=system.clock.now + timedelta(minutes=5))
    assert post(system, future).json()["error"]["code"] == "sent_in_future"
    assert_no_effects(system)


def test_captured_envelope_replayed_later_is_rejected(system):
    """GCM alone does not stop replay; freshness and the accepted-message record do."""
    cmd = command(system)
    envelope = sealed(system, cmd)
    assert post(system, envelope).status_code == 201
    system.engine.tick()
    events_before = len(system.rows("SELECT * FROM run_events"))
    system.clock.advance(minutes=3)
    assert post(system, envelope).json()["error"]["code"] == "stale_envelope"
    assert len(system.rows("SELECT * FROM run_events")) == events_before


def test_duplicate_message_returns_stored_outcome_without_new_effects(system):
    cmd = command(system)
    envelope = sealed(system, cmd)
    assert post(system, envelope).status_code == 201
    system.engine.tick()
    before = len(system.rows("SELECT * FROM run_events"))
    repeat = post(system, envelope)
    assert repeat.status_code == 200 and repeat.json()["repeated"] is True
    retry = post(system, sealed(system, cmd))                  # same run, re-encrypted
    assert retry.status_code == 200 and retry.json()["repeated"] is True
    system.engine.tick()
    assert len(system.rows("SELECT * FROM runs")) == 1
    assert len(system.rows("SELECT * FROM run_events")) == before


def test_same_run_id_with_different_content_is_a_conflict(system):
    first = command(system)
    assert post(system, sealed(system, first)).status_code == 201
    different = command(system, run_id=first.run_id, selected_channels=("virtual_mobile", "billboard"))
    response = post(system, sealed(system, different))
    assert response.status_code == 409 and response.json()["error"]["code"] == "idempotency_conflict"
    stored = system.rows("SELECT channels_json FROM runs")[0]
    assert stored["channels_json"] == '["virtual_mobile"]'      # the original run was not mutated


def test_command_digest_ignores_correlation_id_only(system):
    a = command(system, run_id="r1")
    assert command_digest(a) == command_digest(a.model_copy(update={"correlation_id": "other"}))
    assert command_digest(a) != command_digest(a.model_copy(update={"sms_mode": "real"}))
    assert command_digest(a) != command_digest(a.model_copy(update={"disabled_cells": ("C2",)}))


def test_run_id_inside_and_outside_the_ciphertext_must_agree(system):
    cmd = command(system)
    envelope = seal(key=system.payload_key, key_id="k1", run_id="other-run", plaintext=command_bytes(cmd),
                    now=system.clock.now).model_dump()
    response = post(system, envelope)
    assert response.status_code == 422 and response.json()["error"]["code"] == "run_id_mismatch"
    assert_no_effects(system)


def test_invalid_alert_inside_a_valid_envelope_has_no_effect(system):
    bad = command(system, alert_xml="<alert xmlns='urn:gtu:emergency-sim:alert:1' schemaVersion='1.0'/>")
    response = post(system, sealed(system, bad))
    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_alert"
    assert_no_effects(system)


def test_both_peers_build_identical_associated_data(system):
    envelope = Envelope(**sealed(system, command(system)))
    expected = ('["1","k1","%s","%s","%s","%s"]' % (envelope.message_id, envelope.run_id, envelope.sent_at,
                                                    envelope.expires_at)).encode()
    assert associated_data("1", "k1", envelope.message_id, envelope.run_id, envelope.sent_at,
                           envelope.expires_at) == expected


def test_nonce_reservation_redraws_on_collision(system):
    calls = []

    def reserve(key_id, nonce):
        calls.append(nonce)
        return len(calls) > 1          # pretend the first nonce was already used

    envelope = seal(key=system.payload_key, key_id="k1", run_id="r1", plaintext=b"{}", now=system.clock.now,
                    reserve_nonce=reserve)
    assert len(calls) == 2 and base64.b64decode(envelope.nonce) == calls[1]


def test_open_envelope_rejects_short_key_material():
    with pytest.raises(ValueError):
        seal(key=b"short", key_id="k1", run_id="r1", plaintext=b"{}", now=None)
    with pytest.raises(EnvelopeError):
        open_envelope(Envelope(version="1", key_id="k1", message_id="m", run_id="r", sent_at="x", expires_at="y",
                               nonce="AAAA", ciphertext="AAAA"), keys={"k1": os.urandom(32)}, now=None)


def test_control_side_logs_every_nonce(system):
    operator = system.signed_in()
    alert_id = system.make_alert(operator)
    assert system.launch(operator, alert_id, ["virtual_mobile"]).status_code == 201
    import sqlite3
    conn = sqlite3.connect(system.control_settings.db_path)
    assert conn.execute("SELECT COUNT(*) FROM nonce_log WHERE key_id = 'k1'").fetchone()[0] == 1
