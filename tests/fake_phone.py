"""[EN] In-memory imitation of the "SMS Gateway for Android" local API, built from its
OpenAPI file. It lets tests exercise the real HTTP adapter without a phone.
[TR] "SMS Gateway for Android" yerel API'sinin OpenAPI dosyasına göre yapılmış bellek
içi taklidi. Testlerin gerçek HTTP bağdaştırıcısını telefon olmadan çalıştırmasını sağlar.
"""

from __future__ import annotations

import base64
import json

import httpx


class FakeGatewayPhone:
    def __init__(self, username: str = "sms", password: str = "secret-pass", path: str = "/message"):
        self.auth = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
        self.path = path
        self.messages: dict[str, dict] = {}
        self.requests: list[httpx.Request] = []
        self.next_send_status: int | None = None       # force an HTTP status for the next POST
        self.drop_response_after_accept = False        # simulate a timeout after the phone queued it

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def set_state(self, message_id: str, state: str, error: str | None = None) -> None:
        message = self.messages[message_id]
        message["state"] = state
        message["recipients"][0]["state"] = state
        if error:
            message["recipients"][0]["error"] = error

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "pass", "version": "fake"})
        if request.headers.get("authorization") != self.auth:
            return httpx.Response(401, json={"message": "unauthorized"})
        if request.method == "POST" and request.url.path == self.path:
            if self.next_send_status is not None:
                status, self.next_send_status = self.next_send_status, None
                return httpx.Response(status, json={"message": "forced"})
            body = json.loads(request.content)
            message_id = body.get("id")
            if message_id in self.messages:
                return httpx.Response(409, json={"message": "Message with the same ID already exists"})
            message = {"id": message_id, "state": "Pending", "body": body,
                       "recipients": [{"phoneNumber": n, "state": "Pending"} for n in body["phoneNumbers"]]}
            self.messages[message_id] = message
            if self.drop_response_after_accept:
                raise httpx.ReadTimeout("phone accepted but the answer was lost", request=request)
            return httpx.Response(202, json={k: message[k] for k in ("id", "state", "recipients")})
        if request.method == "GET" and request.url.path.startswith(self.path + "/"):
            message = self.messages.get(request.url.path.rsplit("/", 1)[1])
            if message is None:
                return httpx.Response(404, json={"message": "not found"})
            return httpx.Response(200, json={k: message[k] for k in ("id", "state", "recipients")})
        return httpx.Response(404, json={"message": "no route"})
