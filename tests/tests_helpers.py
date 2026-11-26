"""Stand-ins used only by tests."""

from __future__ import annotations

from cbs_sms.dispatchers import SendResult


class FakeRealGateway:
    """In-memory object that plays the role of a real dispatcher. It contacts nothing."""

    name = "fake-real"
    is_real = True
    supports_status_query = True

    def __init__(self, send=None, can_query: bool = True):
        self._send = send or SendResult("accepted", provider_message_id="SM1", raw_status="queued")
        self._can_query = can_query
        self.send_calls = 0
        self.query_calls = 0
        self.messages: list[dict] = []
        self.later: list[SendResult] = []      # successive answers to query()

    def send(self, *, to: str, body: str, idempotency_key: str, ttl_seconds=None) -> SendResult:
        self.send_calls += 1
        self.messages.append({"to": to, "body": body, "key": idempotency_key, "ttl_seconds": ttl_seconds})
        if isinstance(self._send, Exception):
            raise self._send
        return self._send

    def query(self, *, provider_message_id, idempotency_key) -> SendResult | None:
        self.query_calls += 1
        if not self._can_query or isinstance(self._send, Exception):
            return None
        if self.later:
            return self.later.pop(0) if len(self.later) > 1 else self.later[0]
        return self._send

    def check(self) -> dict:
        return {"dispatcher": self.name, "reachable": True}
