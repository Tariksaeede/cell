"""SMS dispatcher adapters and GSM-7 analysis (FR-11, R-NEW-02).

[EN] The Android gateway adapter is exercised over real HTTP requests against
     an imitation of the app's documented API; the GSM modem adapter against a
     scripted serial port. Neither touches a phone network.
[TR] Android ağ geçidi bağdaştırıcısı, uygulamanın belgelenmiş API'sinin
     taklidine gerçek HTTP istekleriyle; GSM modem bağdaştırıcısı ise senaryolu
     bir seri porta karşı test edilir. Hiçbiri telefon ağına dokunmaz.
"""

from __future__ import annotations

import json

import httpx
import pytest

from cbs_sms.dispatchers import (
    AndroidGatewayDispatcher, GsmModemDispatcher, SmsAmbiguousError, build_dispatcher,
)
from cbs_sms.gsm7 import analyse, to_ascii, transliterate_tr
from fake_phone import FakeGatewayPhone

KEY = "6f1c2a7e-0000-4000-8000-000000000001"


def gateway(phone: FakeGatewayPhone, **kwargs) -> AndroidGatewayDispatcher:
    return AndroidGatewayDispatcher(base_url="http://192.168.1.50:8080", username="sms", password="secret-pass",
                                    transport=phone.transport(), **kwargs)


# ---- Android gateway ------------------------------------------------------------

def test_send_uses_documented_fields_our_id_ttl_and_basic_auth():
    phone = FakeGatewayPhone()
    result = gateway(phone).send(to="+905550001234", body="TEST ONLY hello", idempotency_key=KEY, ttl_seconds=590)
    assert (result.normalized, result.provider_message_id, result.raw_status) == ("accepted", KEY, "Pending")
    request = phone.requests[-1]
    assert request.method == "POST" and request.url.path == "/message"
    assert json.loads(request.content) == {
        "id": KEY, "phoneNumbers": ["+905550001234"], "withDeliveryReport": True,
        "textMessage": {"text": "TEST ONLY hello"}, "ttl": 590,
    }


def test_status_progress_is_mapped_and_failure_reason_kept():
    phone = FakeGatewayPhone()
    dispatcher = gateway(phone)
    dispatcher.send(to="+905550001234", body="x", idempotency_key=KEY)
    for raw, expected in [("Processed", "accepted"), ("Sent", "sent"), ("Delivered", "delivered")]:
        phone.set_state(KEY, raw)
        answer = dispatcher.query(provider_message_id=KEY, idempotency_key=KEY)
        assert (answer.normalized, answer.raw_status) == (expected, raw)
    phone.set_state(KEY, "Failed", error="RESULT_ERROR_NO_SERVICE")
    failed = dispatcher.query(provider_message_id=KEY, idempotency_key=KEY)
    assert (failed.normalized, failed.error_code) == ("failed", "gateway_failed")
    assert "RESULT_ERROR_NO_SERVICE" in failed.raw_status


def test_repeated_id_is_not_sent_twice():
    phone = FakeGatewayPhone()
    dispatcher = gateway(phone)
    dispatcher.send(to="+905550001234", body="x", idempotency_key=KEY)
    phone.set_state(KEY, "Sent")
    again = dispatcher.send(to="+905550001234", body="x", idempotency_key=KEY)
    assert again.normalized == "sent" and len(phone.messages) == 1          # 409 -> state lookup, no new message


def test_lost_answer_after_the_phone_queued_it_is_ambiguous_and_then_reconcilable():
    phone = FakeGatewayPhone()
    phone.drop_response_after_accept = True
    dispatcher = gateway(phone)
    with pytest.raises(SmsAmbiguousError):
        dispatcher.send(to="+905550001234", body="x", idempotency_key=KEY)
    assert dispatcher.query(provider_message_id=None, idempotency_key=KEY).normalized == "accepted"


def test_unknown_id_means_never_queued():
    answer = gateway(FakeGatewayPhone()).query(provider_message_id=None, idempotency_key=KEY)
    assert (answer.normalized, answer.error_code) == ("failed", "not_submitted")


@pytest.mark.parametrize("status,code", [(400, "gateway_rejected"), (503, "gateway_queue_full")])
def test_rejections_that_definitely_did_not_send(status, code):
    phone = FakeGatewayPhone()
    phone.next_send_status = status
    result = gateway(phone).send(to="+905550001234", body="x", idempotency_key=KEY)
    assert (result.normalized, result.error_code) == ("failed", code)


def test_wrong_password_is_reported_as_auth_failure():
    phone = FakeGatewayPhone(password="other")
    result = gateway(phone).send(to="+905550001234", body="x", idempotency_key=KEY)
    assert (result.normalized, result.error_code) == ("failed", "gateway_auth_failed")


def test_server_error_is_ambiguous_not_failed():
    phone = FakeGatewayPhone()
    phone.next_send_status = 500
    with pytest.raises(SmsAmbiguousError):
        gateway(phone).send(to="+905550001234", body="x", idempotency_key=KEY)


def test_unreachable_phone_is_a_safe_failure():
    def refuse(request):
        raise httpx.ConnectError("connection refused", request=request)

    dispatcher = AndroidGatewayDispatcher(base_url="http://192.168.1.50:8080", username="u", password="p",
                                          transport=httpx.MockTransport(refuse))
    result = dispatcher.send(to="+905550001234", body="x", idempotency_key=KEY)
    assert (result.normalized, result.error_code) == ("failed", "gateway_unreachable")
    assert dispatcher.check()["reachable"] is False


def test_configurable_path_and_legacy_payload():
    phone = FakeGatewayPhone(path="/messages")
    dispatcher = gateway(phone, messages_path="messages", payload_style="legacy", sim_number=2)
    dispatcher.send(to="+905550001234", body="hello", idempotency_key=KEY)
    sent = json.loads(phone.requests[-1].content)
    assert phone.requests[-1].url.path == "/messages"
    assert sent["message"] == "hello" and "textMessage" not in sent and sent["simNumber"] == 2


def test_check_reports_health_and_credentials_without_sending():
    phone = FakeGatewayPhone()
    report = gateway(phone).check()
    assert report["reachable"] is True and report["health"] == "pass" and report["credentials_accepted"] is True
    assert phone.messages == {}
    bad = AndroidGatewayDispatcher(base_url="http://x:8080", username="sms", password="nope",
                                   transport=phone.transport()).check()
    assert bad["credentials_accepted"] is False


def test_factory_requires_gateway_credentials():
    with pytest.raises(ValueError):
        build_dispatcher("android_gateway", {"base_url": "http://x:8080", "username": "", "password": ""})
    with pytest.raises(ValueError):
        build_dispatcher("carrier_pigeon", {})


# ---- GSM modem ------------------------------------------------------------------

class ScriptedSerial:
    """Answers each written line according to a script; records everything written."""

    def __init__(self, replies: dict[bytes, bytes]):
        self.replies, self.written, self._pending = replies, [], b""

    def write(self, data: bytes) -> None:
        self.written.append(data)
        for prefix, reply in self.replies.items():
            if data.startswith(prefix):
                self._pending += reply
                return

    def read(self, size: int) -> bytes:
        chunk, self._pending = self._pending[:size], self._pending[size:]
        return chunk

    def close(self) -> None:
        pass


OK = {b"AT\r": b"\r\nOK\r\n", b"AT+CMGF=1": b"\r\nOK\r\n", b'AT+CSCS="IRA"': b"\r\nOK\r\n",
      b"AT+CMGS": b"\r\n> ", b"TEST": b"\r\n+CMGS: 42\r\n\r\nOK\r\n"}


def modem(replies: dict) -> tuple[GsmModemDispatcher, ScriptedSerial]:
    port = ScriptedSerial(replies)
    return GsmModemDispatcher(port="/dev/null", serial_factory=lambda: port), port


def test_modem_sends_one_ascii_sms():
    dispatcher, port = modem(OK)
    dispatcher._timeout = 0.2
    result = dispatcher.send(to="+905550001234", body="TEST ONLY Güvenli alana geçin", idempotency_key=KEY)
    assert (result.normalized, result.provider_message_id) == ("sent", "modem-42")
    assert port.written[3] == b'AT+CMGS="+905550001234"\r'
    assert port.written[4] == b"TEST ONLY Guvenli alana gecin\x1a"


def test_modem_error_before_submit_is_a_safe_failure():
    dispatcher, _ = modem({**OK, b"AT+CMGF=1": b"\r\nERROR\r\n"})
    dispatcher._timeout = 0.2
    assert dispatcher.send(to="+905550001234", body="TEST", idempotency_key=KEY).error_code == "modem_error"


def test_modem_silence_after_submit_is_ambiguous():
    replies = dict(OK)
    replies[b"TEST"] = b""
    dispatcher, _ = modem(replies)
    dispatcher._timeout = 0.2
    with pytest.raises(SmsAmbiguousError):
        dispatcher.send(to="+905550001234", body="TEST", idempotency_key=KEY)


def test_modem_refuses_multi_part_text():
    dispatcher, port = modem(OK)
    assert dispatcher.send(to="+905550001234", body="x" * 161, idempotency_key=KEY).error_code == "too_long_for_modem"
    assert port.written == []
    assert dispatcher.query(provider_message_id="modem-1", idempotency_key=KEY) is None


# ---- GSM-7 / UCS-2 ----------------------------------------------------------------

def test_segment_counts():
    assert analyse("a" * 160).as_dict() == {"encoding": "GSM-7", "units": 160, "segments": 1, "per_segment": 160,
                                            "non_gsm_characters": []}
    assert analyse("a" * 161).segments == 2 and analyse("a" * 306).segments == 2 and analyse("a" * 307).segments == 3
    assert analyse("€" * 80).units == 160 and analyse("€" * 81).segments == 2          # extension chars cost two


def test_one_turkish_letter_switches_to_ucs2():
    text = "Deprem: binalardan uzaklaşın"
    info = analyse(text)
    assert info.encoding == "UCS-2" and info.non_gsm_characters == ("ı", "ş")
    assert analyse("ş" * 70).segments == 1 and analyse("ş" * 71).segments == 2


def test_transliteration_keeps_gsm7_letters_and_replaces_the_rest():
    assert transliterate_tr("ĞğŞşİıÇçÖöÜü") == "GgSsIiÇcÖöÜü"
    assert transliterate_tr("Işığı açın, güvenli bölgeye geçin") == "Isigi acin, güvenli bölgeye gecin"
    assert analyse(transliterate_tr("Işığı açın, güvenli bölgeye geçin")).encoding == "GSM-7"
    assert to_ascii("Güvenli bölge") == "Guvenli bolge"
