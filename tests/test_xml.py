"""XML group (FR-03, FR-04): 20 valid and 20 invalid alerts; every expected decision must match."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from cbs_contracts.alert import (
    ALERT_NS, MAX_XML_BYTES, Alert, AlertValidationError, alert_to_xml, parse_alert_xml, semantic_issues,
    validate_alert_xml,
)

NOW = datetime(2026, 11, 10, 10, 0, 0, tzinfo=timezone.utc)
SENDERS = frozenset({"gtu-lab"})
SQUARE = ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0), (0.0, 0.0))


def alert(**overrides) -> Alert:
    base = dict(
        identifier="TEST-001", sender="gtu-lab", sent=NOW, event="Flood exercise", urgency="Immediate",
        severity="Severe", certainty="Observed", headline="TEST Flood warning",
        description="Classroom simulation only.", instruction="Move to the designated safe area.",
        effective=NOW, expires=NOW + timedelta(minutes=10), area_description="Synthetic sector A", polygon=SQUARE,
    )
    base.update(overrides)
    return Alert(**base)


def validate(xml: bytes) -> Alert:
    return validate_alert_xml(xml, now=NOW, known_senders=SENDERS)


VALID = {
    "baseline": {},
    "status_exercise": {"status": "Exercise"},
    "urgency_expected": {"urgency": "Expected"},
    "urgency_future": {"urgency": "Future"},
    "urgency_past": {"urgency": "Past"},
    "urgency_unknown": {"urgency": "Unknown"},
    "severity_extreme": {"severity": "Extreme"},
    "severity_moderate": {"severity": "Moderate"},
    "severity_minor": {"severity": "Minor"},
    "certainty_likely": {"certainty": "Likely"},
    "certainty_possible": {"certainty": "Possible"},
    "certainty_unlikely": {"certainty": "Unlikely"},
    "no_description": {"description": ""},
    "headline_at_limit": {"headline": "H" * 160},
    "instruction_at_limit": {"instruction": "I" * 2000},
    "unicode_text": {"headline": "TEST Sel uyarısı – tatbikat", "instruction": "Güvenli alana geçin."},
    "markup_characters_escaped": {"instruction": "Use exits A & B <north> \"now\"."},
    "triangle": {"polygon": ((0.0, 0.0), (50.0, 0.0), (25.0, 40.0), (0.0, 0.0))},
    "decimal_and_negative_coordinates": {"polygon": ((-10.5, -2.25), (40.125, -2.25), (40.125, 30.0), (-10.5, 30.0), (-10.5, -2.25))},
    "effective_equals_expires_boundary": {"effective": NOW + timedelta(minutes=10)},
}


@pytest.mark.parametrize("name", sorted(VALID))
def test_valid_alert_round_trips(name):
    original = alert(**VALID[name])
    parsed = validate(alert_to_xml(original))
    assert parsed == original          # identifier and content survive generation and independent parsing


def replace_once(xml: bytes, old: str, new: str) -> bytes:
    text = xml.decode("utf-8")
    assert old in text, old
    return text.replace(old, new, 1).encode("utf-8")


BASE = alert_to_xml(alert())

INVALID_XML = {
    "malformed_xml": (BASE[:-5], "malformed"),
    "wrong_namespace": (replace_once(BASE, ALERT_NS, "urn:oasis:names:tc:emergency:cap:1.2"), "schema"),
    "missing_instruction": (replace_once(BASE, "<instruction>Move to the designated safe area.</instruction>", ""), "schema"),
    "missing_identifier": (replace_once(BASE, "<identifier>TEST-001</identifier>", ""), "schema"),
    "status_actual_not_allowed": (replace_once(BASE, "<status>Test</status>", "<status>Actual</status>"), "schema"),
    "message_type_cancel_unsupported": (replace_once(BASE, "<messageType>Alert</messageType>", "<messageType>Cancel</messageType>"), "schema"),
    "severity_not_enumerated": (replace_once(BASE, "<severity>Severe</severity>", "<severity>Catastrophic</severity>"), "schema"),
    "timestamp_without_utc_marker": (replace_once(BASE, "<sent>2026-11-10T10:00:00Z</sent>", "<sent>2026-11-10T10:00:00</sent>"), "schema"),
    "polygon_not_numeric": (replace_once(BASE, "0,0 100,0", "a,b 100,0"), "schema"),
    "polygon_too_few_points": (replace_once(BASE, "0,0 100,0 100,100 0,100 0,0", "0,0 100,0 0,0"), "schema"),
    "polygon_missing_order": (replace_once(BASE, ' order="x,y"', ""), "schema"),
    "unexpected_element": (replace_once(BASE, "<area ", "<runId>abc</runId><area "), "schema"),
    "headline_too_long": (alert_to_xml(alert(headline="H" * 161)), "schema"),
    "doctype_entity_expansion": (replace_once(BASE, "<alert ", '<!DOCTYPE alert [<!ENTITY x "boom">]><alert '), "dtd_forbidden"),
    "oversized_payload": (BASE + b" " * MAX_XML_BYTES, "too_large"),
    "unsupported_schema_version": (replace_once(BASE, 'schemaVersion="1.0"', 'schemaVersion="2.0"'), "unsupported_version"),
    "unknown_sender": (alert_to_xml(alert(sender="someone-else")), "unknown_sender"),
    "already_expired": (alert_to_xml(alert(effective=NOW - timedelta(hours=1), expires=NOW - timedelta(seconds=1))), "expired"),
    "effective_after_expires": (alert_to_xml(alert(effective=NOW + timedelta(minutes=20))), "time_order"),
    "self_intersecting_polygon": (alert_to_xml(alert(polygon=((0.0, 0.0), (100.0, 100.0), (100.0, 0.0), (0.0, 100.0), (0.0, 0.0)))), "invalid_geometry"),
}


@pytest.mark.parametrize("name", sorted(INVALID_XML))
def test_invalid_alert_is_rejected_with_the_expected_reason(name):
    xml, expected_code = INVALID_XML[name]
    with pytest.raises(AlertValidationError) as caught:
        validate(xml)
    assert expected_code in {issue.code for issue in caught.value.issues}


def test_corpus_has_twenty_valid_and_twenty_invalid_cases():
    assert len(VALID) == 20 and len(INVALID_XML) == 20


def test_external_entity_is_never_resolved(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    xml = replace_once(BASE, "<alert ", f'<!DOCTYPE alert [<!ENTITY x SYSTEM "file://{secret}">]><alert ')
    xml = replace_once(xml, "TEST Flood warning", "&x;")
    with pytest.raises(AlertValidationError) as caught:
        parse_alert_xml(xml)
    assert "TOP-SECRET" not in str(caught.value)


def test_unclosed_ring_and_out_of_bounds_coordinates_are_semantic_errors():
    open_ring = alert(polygon=((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)))
    far_away = alert(polygon=((0.0, 0.0), (2e6, 0.0), (2e6, 100.0), (0.0, 100.0), (0.0, 0.0)))
    assert {i.code for i in semantic_issues(open_ring, now=NOW, known_senders=SENDERS)} == {"not_closed"}
    assert {i.code for i in semantic_issues(far_away, now=NOW, known_senders=SENDERS)} == {"out_of_bounds"}


def test_document_is_not_in_the_official_cap_namespace():
    assert b"urn:oasis:names:tc:emergency:cap" not in BASE
    assert ALERT_NS.encode() in BASE


def test_handoff_example_fixture_validates_before_its_expiry():
    xml = b"""<alert xmlns="urn:gtu:emergency-sim:alert:1" schemaVersion="1.0">
      <identifier>TEST-001</identifier><sender>gtu-lab</sender><sent>2026-11-10T10:00:00Z</sent>
      <status>Test</status><messageType>Alert</messageType><scope>Restricted</scope>
      <event>Flood exercise</event><urgency>Immediate</urgency><severity>Severe</severity>
      <certainty>Observed</certainty><language>en</language><headline>TEST Flood warning</headline>
      <description>Classroom simulation only.</description>
      <instruction>Move to the designated safe area.</instruction>
      <effective>2026-11-10T10:00:00Z</effective><expires>2026-11-10T10:10:00Z</expires>
      <area description="Synthetic sector A" crs="LOCAL_METRES">
        <polygon order="x,y">0,0 100,0 100,100 0,100 0,0</polygon></area></alert>"""
    assert validate(xml).identifier == "TEST-001"
    with pytest.raises(AlertValidationError):   # the same fixture must be rejected for a new run after expiry
        validate_alert_xml(xml, now=NOW + timedelta(minutes=11), known_senders=SENDERS)
