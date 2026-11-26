"""Stand-ins used only by tests."""

from __future__ import annotations

from distribution.sms import SendResult


class FakeRealGateway:
    """In-memory object that plays the role of a real provider. It contacts nothing."""

    name = "fake-real"
    is_real = True
    supports_idempotency = False

    def __init__(self, send=None, can_query: bool = True):
        self._send = send or SendResult("accepted", provider_message_id="SM1", raw_status="queued")
        self._can_query = can_query
        self.send_calls = 0
        self.messages: list[dict] = []

    def send(self, *, to: str, body: str, idempotency_key: str) -> SendResult:
        self.send_calls += 1
        self.messages.append({"to": to, "body": body, "key": idempotency_key})
        if isinstance(self._send, Exception):
            raise self._send
        return self._send

    def query(self, *, provider_message_id, idempotency_key) -> SendResult | None:
        if not self._can_query or isinstance(self._send, Exception):
            return None
        return self._send
