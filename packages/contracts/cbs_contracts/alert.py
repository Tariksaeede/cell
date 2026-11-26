"""Canonical alert model and the project (CAP-inspired, not CAP-compliant) XML.

One domain object, ``Alert``, is the source of truth. Computer 1 builds it
from operator input and serialises it; Computer 2 parses and validates the
XML again, independently, before doing anything with it.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from typing import Literal

from lxml import etree
from pydantic import BaseModel, ConfigDict
from shapely.geometry import Polygon
from shapely.validation import explain_validity

from .timeutil import parse_rfc3339, to_rfc3339

ALERT_NS = "urn:gtu:emergency-sim:alert:1"
SUPPORTED_SCHEMA_VERSIONS = ("1.0",)
SCENARIO_CRS = "LOCAL_METRES"  # project fixture label, not an EPSG code
MAX_XML_BYTES = 64 * 1024
MAX_POLYGON_POINTS = 256
MAX_COORDINATE = 1_000_000.0  # metres from the scenario origin

Status = Literal["Test", "Exercise"]
MessageType = Literal["Alert"]
Scope = Literal["Restricted"]
Urgency = Literal["Immediate", "Expected", "Future", "Past", "Unknown"]
Severity = Literal["Extreme", "Severe", "Moderate", "Minor", "Unknown"]
Certainty = Literal["Observed", "Likely", "Possible", "Unlikely", "Unknown"]

FIELD_LIMITS = {
    "event": 160,
    "headline": 160,
    "area_description": 160,
    "description": 2000,
    "instruction": 2000,
}
_SINGLE_LINE = {"event", "headline", "area_description"}


@dataclass(frozen=True)
class Issue:
    field: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "code": self.code, "message": self.message}


class AlertValidationError(Exception):
    def __init__(self, issues: list[Issue]):
        super().__init__("; ".join(f"{i.field}: {i.message}" for i in issues))
        self.issues = issues


class Alert(BaseModel):
    """Canonical warning content. Internal run context is deliberately absent."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    identifier: str
    sender: str
    sent: datetime
    schema_version: str = "1.0"
    status: Status = "Test"
    message_type: MessageType = "Alert"
    scope: Scope = "Restricted"
    event: str
    urgency: Urgency
    severity: Severity
    certainty: Certainty
    language: Literal["en"] = "en"
    headline: str
    description: str = ""
    instruction: str
    effective: datetime
    expires: datetime
    area_description: str
    crs: Literal["LOCAL_METRES"] = "LOCAL_METRES"
    polygon: tuple[tuple[float, float], ...]


# --------------------------------------------------------------------------
# Semantic validation
# --------------------------------------------------------------------------

def _text_issues(name: str, value: str, required: bool) -> list[Issue]:
    issues: list[Issue] = []
    if required and not value.strip():
        issues.append(Issue(name, "required", f"{name} must not be empty"))
    if len(value) > FIELD_LIMITS[name]:
        issues.append(Issue(name, "too_long", f"{name} exceeds {FIELD_LIMITS[name]} characters"))
    allowed_ws = "" if name in _SINGLE_LINE else "\n\t"
    for ch in value:
        if ch in allowed_ws:
            continue
        if unicodedata.category(ch) in ("Cc", "Cs", "Co", "Cn"):
            issues.append(Issue(name, "invalid_character", f"{name} contains an unsupported character"))
            break
    return issues


def polygon_issues(points: tuple[tuple[float, float], ...]) -> list[Issue]:
    if len(points) < 4:
        return [Issue("polygon", "too_few_points", "polygon needs at least 3 distinct vertices and a closing point")]
    if len(points) > MAX_POLYGON_POINTS:
        return [Issue("polygon", "too_many_points", f"polygon exceeds {MAX_POLYGON_POINTS} points")]
    for x, y in points:
        if not (abs(x) <= MAX_COORDINATE and abs(y) <= MAX_COORDINATE):  # also rejects NaN/inf
            return [Issue("polygon", "out_of_bounds", "polygon coordinate is outside the scenario bounds")]
    if points[0] != points[-1]:
        return [Issue("polygon", "not_closed", "polygon ring must end at its first point")]
    shape = Polygon(points)
    if not shape.is_valid:
        return [Issue("polygon", "invalid_geometry", explain_validity(shape))]
    if shape.area <= 0:
        return [Issue("polygon", "zero_area", "polygon has no area")]
    return []


def semantic_issues(
    alert: Alert,
    *,
    now: datetime,
    known_senders: frozenset[str] | set[str],
    require_unexpired: bool = True,
) -> list[Issue]:
    issues: list[Issue] = []
    if alert.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        issues.append(Issue("schemaVersion", "unsupported_version", f"schema version {alert.schema_version} is not supported"))
    if alert.sender not in known_senders:
        issues.append(Issue("sender", "unknown_sender", "sender is not a configured sender"))
    issues += _text_issues("event", alert.event, True)
    issues += _text_issues("headline", alert.headline, True)
    issues += _text_issues("instruction", alert.instruction, True)
    issues += _text_issues("description", alert.description, False)
    issues += _text_issues("area_description", alert.area_description, True)
    for name in ("sent", "effective", "expires"):
        if getattr(alert, name).tzinfo is None:
            issues.append(Issue(name, "naive_time", f"{name} must be a UTC timestamp"))
            return issues
    if alert.effective > alert.expires:
        issues.append(Issue("expires", "time_order", "effective must not be later than expires"))
    if require_unexpired and alert.expires <= now:
        issues.append(Issue("expires", "expired", "alert has already expired"))
    issues += polygon_issues(alert.polygon)
    return issues


# --------------------------------------------------------------------------
# XML
# --------------------------------------------------------------------------

def _fmt_coord(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def polygon_to_text(points: tuple[tuple[float, float], ...]) -> str:
    return " ".join(f"{_fmt_coord(x)},{_fmt_coord(y)}" for x, y in points)


def polygon_from_text(text: str) -> tuple[tuple[float, float], ...]:
    pairs = []
    for token in text.split(" "):
        x, y = token.split(",")
        pairs.append((float(x), float(y)))
    return tuple(pairs)


def alert_to_xml(alert: Alert) -> bytes:
    """Serialise the canonical alert. Raises ValueError for text XML cannot carry."""

    def q(tag: str) -> str:
        return f"{{{ALERT_NS}}}{tag}"

    root = etree.Element(q("alert"), nsmap={None: ALERT_NS})
    root.set("schemaVersion", alert.schema_version)

    def add(tag: str, text: str) -> None:
        etree.SubElement(root, q(tag)).text = text

    add("identifier", alert.identifier)
    add("sender", alert.sender)
    add("sent", to_rfc3339(alert.sent))
    add("status", alert.status)
    add("messageType", alert.message_type)
    add("scope", alert.scope)
    add("event", alert.event)
    add("urgency", alert.urgency)
    add("severity", alert.severity)
    add("certainty", alert.certainty)
    add("language", alert.language)
    add("headline", alert.headline)
    if alert.description:
        add("description", alert.description)
    add("instruction", alert.instruction)
    add("effective", to_rfc3339(alert.effective))
    add("expires", to_rfc3339(alert.expires))
    area = etree.SubElement(root, q("area"))
    area.set("description", alert.area_description)
    area.set("crs", alert.crs)
    poly = etree.SubElement(area, q("polygon"))
    poly.set("order", "x,y")
    poly.text = polygon_to_text(alert.polygon)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


_schema: etree.XMLSchema | None = None


def _load_schema() -> etree.XMLSchema:
    """Load the trusted XSD from inside the package. Never fetched from a network."""
    global _schema
    if _schema is None:
        xsd = resources.files("cbs_contracts").joinpath("schema/alert-1.0.xsd").read_bytes()
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        _schema = etree.XMLSchema(etree.fromstring(xsd, parser))
    return _schema


def parse_alert_xml(data: bytes) -> Alert:
    """Parse and schema-validate project alert XML. Semantic rules are separate."""
    if not isinstance(data, (bytes, bytearray)):
        raise AlertValidationError([Issue("xml", "not_bytes", "XML must be supplied as bytes")])
    if len(data) > MAX_XML_BYTES:
        raise AlertValidationError([Issue("xml", "too_large", f"XML exceeds {MAX_XML_BYTES} bytes")])
    # DTDs and entity declarations are never legitimate in this profile.
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise AlertValidationError([Issue("xml", "dtd_forbidden", "DTD and entity declarations are not allowed")])
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        remove_comments=True,
        remove_pis=True,
    )
    try:
        root = etree.fromstring(bytes(data), parser)
    except etree.XMLSyntaxError as exc:
        raise AlertValidationError([Issue("xml", "malformed", f"malformed XML: {exc.msg}")]) from None
    if root.getroottree().docinfo.doctype:
        raise AlertValidationError([Issue("xml", "dtd_forbidden", "DTD is not allowed")])
    schema = _load_schema()
    if not schema.validate(root):
        issues = [
            Issue("xml", "schema", f"line {err.line}: {err.message}")
            for err in list(schema.error_log)[:10]
        ]
        raise AlertValidationError(issues)

    def text(tag: str, default: str | None = None) -> str:
        node = root.find(f"{{{ALERT_NS}}}{tag}")
        if node is None:
            if default is None:
                raise AlertValidationError([Issue(tag, "required", f"{tag} is missing")])
            return default
        return node.text or ""

    area = root.find(f"{{{ALERT_NS}}}area")
    polygon = area.find(f"{{{ALERT_NS}}}polygon")
    try:
        return Alert(
            identifier=text("identifier"),
            sender=text("sender"),
            sent=parse_rfc3339(text("sent")),
            schema_version=root.get("schemaVersion"),
            status=text("status"),
            message_type=text("messageType"),
            scope=text("scope"),
            event=text("event"),
            urgency=text("urgency"),
            severity=text("severity"),
            certainty=text("certainty"),
            language=text("language"),
            headline=text("headline"),
            description=text("description", ""),
            instruction=text("instruction"),
            effective=parse_rfc3339(text("effective")),
            expires=parse_rfc3339(text("expires")),
            area_description=area.get("description"),
            crs=area.get("crs"),
            polygon=polygon_from_text(polygon.text or ""),
        )
    except AlertValidationError:
        raise
    except Exception as exc:  # pydantic or float conversion
        raise AlertValidationError([Issue("xml", "invalid_value", str(exc)[:200])]) from None


def validate_alert_xml(
    data: bytes,
    *,
    now: datetime,
    known_senders: frozenset[str] | set[str],
    require_unexpired: bool = True,
) -> Alert:
    """Schema validation followed by semantic validation. Raises on any issue."""
    alert = parse_alert_xml(data)
    issues = semantic_issues(alert, now=now, known_senders=known_senders, require_unexpired=require_unexpired)
    if issues:
        raise AlertValidationError(issues)
    return alert


def content_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
