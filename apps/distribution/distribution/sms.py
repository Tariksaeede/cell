"""Provider-independent SMS gateway interface, mock gateway and message rendering (FR-11).

Provider accepted, carrier sent, provider-reported delivered and manually
observed receipt are four different facts. Nothing in this module infers one
from another, and nothing infers delivery from an HTTP success.

No real provider has been selected yet, so there is deliberately no
``RealSmsGateway`` implementation in this file. Add one behind the
``SmsGateway`` protocol after the provider is chosen and its trial/paid
conditions are confirmed for the destination number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from cbs_contracts.alert import Alert

E164 = re.compile(r"^\+[1-9]\d{7,14}$")
TEST_PREFIX = "TEST ONLY"


class SmsAmbiguousError(Exception):
    """The request may or may not have reached the provider (e.g. timeout after sending).

    The job must become ``unknown`` and be reconciled; it must never be blindly resent.
    """


@dataclass(frozen=True)
class SendResult:
    normalized: str                 # mock | accepted | sent | delivered | failed | undelivered
    provider_message_id: str | None = None
    raw_status: str | None = None
    error_code: str | None = None


class SmsGateway(Protocol):
    name: str
    is_real: bool
    supports_idempotency: bool

    def send(self, *, to: str, body: str, idempotency_key: str) -> SendResult:
        """Submit one message. Raise SmsAmbiguousError if submission cannot be determined."""

    def query(self, *, provider_message_id: str | None, idempotency_key: str) -> SendResult | None:
        """Look up a previously submitted message. None means the provider cannot tell."""


class MockSmsGateway:
    """Development and test gateway. It never contacts a network and never reaches a phone."""

    name = "mock"
    is_real = False
    supports_idempotency = True

    def __init__(self) -> None:
        self.sent: dict[str, dict] = {}          # idempotency_key -> message
        self.behaviour = "ok"                    # ok | fail | timeout_before | timeout_after

    def send(self, *, to: str, body: str, idempotency_key: str) -> SendResult:
        if self.behaviour == "fail":
            return SendResult("failed", raw_status="mock-rejected", error_code="mock_provider_error")
        if self.behaviour == "timeout_before":
            raise SmsAmbiguousError("mock timeout; message was not recorded")
        if idempotency_key not in self.sent:
            self.sent[idempotency_key] = {"to": to, "body": body, "id": f"MOCK-{len(self.sent) + 1:04d}"}
        if self.behaviour == "timeout_after":
            raise SmsAmbiguousError("mock timeout; message was recorded")
        return SendResult("mock", provider_message_id=self.sent[idempotency_key]["id"], raw_status="mock-recorded")

    def query(self, *, provider_message_id: str | None, idempotency_key: str) -> SendResult | None:
        message = self.sent.get(idempotency_key)
        if message is None:
            return SendResult("failed", raw_status="mock-not-found", error_code="not_submitted")
        return SendResult("mock", provider_message_id=message["id"], raw_status="mock-recorded")


def normalize_phone(value: str) -> str:
    """Strip spacing and require international E.164 format."""
    cleaned = re.sub(r"[\s().-]", "", value or "")
    if not E164.match(cleaned):
        raise ValueError("phone number must be in international format, for example +905551234567")
    return cleaned


def mask_phone(phone: str) -> str:
    """Routine UI and log form: country prefix and last two digits only."""
    return phone[:3] + "*" * max(len(phone) - 5, 0) + phone[-2:]


@dataclass(frozen=True)
class RenderedSms:
    body: str
    length: int
    shortened: bool
    non_gsm_characters: bool


_GSM_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
    "abcdefghijklmnopqrstuvwxyzäöñüà"
)


def render_sms(alert: Alert, max_chars: int) -> RenderedSms:
    """Build the exact text that will be sent. Never raw XML, never key material.

    Segment count is provider- and encoding-dependent and is not promised here.
    """
    valid_until = alert.expires.astimezone(timezone.utc).strftime("%H:%M")

    def compose(instruction: str) -> str:
        return (
            f"{TEST_PREFIX} {alert.event} - {alert.area_description}.\n"
            f"{instruction} Ref {alert.identifier}.\n"
            f"Valid until {valid_until} UTC. Classroom simulation."
        )

    instruction = " ".join(alert.instruction.split())
    body = compose(instruction)
    shortened = False
    if len(body) > max_chars:
        shortened = True
        room = max_chars - len(compose("")) - 3
        body = compose(instruction[: max(room, 0)].rstrip() + "...")
        if len(body) > max_chars:  # event/area alone exceed the limit
            body = body[: max_chars - 3] + "..."
    return RenderedSms(body, len(body), shortened, any(ch not in _GSM_BASIC for ch in body))


def utc_hhmm(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%H:%M")
