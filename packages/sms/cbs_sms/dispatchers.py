"""SMSDispatcher interface and its concrete adapters.

[EN] Every dispatcher answers two questions: "send this text to this number"
     and "what happened to the message I sent earlier?". Callers never infer
     delivery from an HTTP success. Results are normalised to:

         mock        recorded locally, nothing left the machine
         accepted    the gateway/modem took the message (queued)
         sent        the phone network accepted it from the SIM
         delivered   a delivery report came back (still not proof a person read it)
         failed      definitely not sent (or the network rejected it)
         unknown     we cannot tell whether it was sent: never resend blindly

     ``SmsAmbiguousError`` means "the request may or may not have reached the
     gateway". The outbox then marks the job ``unknown`` and asks ``query``.

[TR] Her gönderici iki soruyu yanıtlar: "bu metni bu numaraya gönder" ve
     "daha önce gönderdiğim mesaja ne oldu?". Bir HTTP başarısından asla
     teslimat sonucu çıkarılmaz. Sonuçlar yukarıdaki durumlara normalize edilir
     (mock: yerel kayıt, accepted: ağ geçidi sıraya aldı, sent: operatör ağı
     SIM'den kabul etti, delivered: teslim raporu geldi ama birinin okuduğunu
     kanıtlamaz, failed: kesinlikle gönderilmedi, unknown: gönderilip
     gönderilmediği bilinmiyor, körü körüne tekrar gönderilmez).
     ``SmsAmbiguousError`` "istek ağ geçidine ulaşmış da olabilir ulaşmamış da"
     anlamına gelir. Giden kutusu işi ``unknown`` yapar ve ``query`` ile sorar.

     Ayar anahtarları / config keys: ``sms.dispatcher`` and ``sms.android_gateway.*``,
     ``sms.gsm_modem.*`` in ``config/simulation.yaml``; secrets in ``.env``.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Protocol

import httpx

from .gsm7 import to_ascii

log = logging.getLogger("cbs_sms")


class SmsAmbiguousError(Exception):
    """[EN] Submission outcome cannot be determined. [TR] Gönderim sonucu belirlenemiyor."""


@dataclass(frozen=True)
class SendResult:
    normalized: str
    provider_message_id: str | None = None
    raw_status: str | None = None
    error_code: str | None = None


class SMSDispatcher(Protocol):
    name: str
    is_real: bool                  # [EN] reaches a real phone network / [TR] gerçek telefon ağına ulaşır
    supports_status_query: bool    # [EN] query() can report progress / [TR] query() ilerleme bildirebilir

    def send(self, *, to: str, body: str, idempotency_key: str, ttl_seconds: int | None = None) -> SendResult:
        """[EN] Submit one message. Raise SmsAmbiguousError if the outcome is unknown.
        [TR] Tek mesaj gönderir. Sonuç bilinmiyorsa SmsAmbiguousError fırlatır."""

    def query(self, *, provider_message_id: str | None, idempotency_key: str) -> SendResult | None:
        """[EN] Look up an earlier message. None = the dispatcher cannot tell.
        [TR] Önceki bir mesajı sorgular. None = gönderici bunu bilemez."""

    def check(self) -> dict:
        """[EN] Connectivity check that sends nothing. [TR] Hiçbir şey göndermeyen bağlantı kontrolü."""


# ----------------------------------------------------------------------------- mock

class MockSMSDispatcher:
    """[EN] Development and test dispatcher. Never touches a network or a phone.
    [TR] Geliştirme ve test göndericisi. Hiçbir ağa veya telefona dokunmaz."""

    name = "mock"
    is_real = False
    supports_status_query = True

    def __init__(self) -> None:
        self.sent: dict[str, dict] = {}          # idempotency_key -> message
        self.behaviour = "ok"                    # ok | fail | timeout_before | timeout_after

    def send(self, *, to: str, body: str, idempotency_key: str, ttl_seconds: int | None = None) -> SendResult:
        if self.behaviour == "fail":
            return SendResult("failed", raw_status="mock-rejected", error_code="mock_provider_error")
        if self.behaviour == "timeout_before":
            raise SmsAmbiguousError("mock timeout; message was not recorded")
        if idempotency_key not in self.sent:
            self.sent[idempotency_key] = {"to": to, "body": body, "id": f"MOCK-{len(self.sent) + 1:04d}",
                                          "ttl_seconds": ttl_seconds}
        if self.behaviour == "timeout_after":
            raise SmsAmbiguousError("mock timeout; message was recorded")
        return SendResult("mock", provider_message_id=self.sent[idempotency_key]["id"], raw_status="mock-recorded")

    def query(self, *, provider_message_id: str | None, idempotency_key: str) -> SendResult | None:
        message = self.sent.get(idempotency_key)
        if message is None:
            return SendResult("failed", raw_status="mock-not-found", error_code="not_submitted")
        return SendResult("mock", provider_message_id=message["id"], raw_status="mock-recorded")

    def check(self) -> dict:
        return {"dispatcher": self.name, "reachable": True, "note": "mock: nothing is sent"}


# ----------------------------------------------------------------------------- Android phone gateway

# [EN] States reported by SMS Gateway for Android (ProcessingState in its OpenAPI file).
# [TR] SMS Gateway for Android uygulamasının bildirdiği durumlar (OpenAPI dosyasındaki ProcessingState).
_GATEWAY_STATES = {
    "Pending": "accepted",     # [EN] queued on the phone / [TR] telefonda sırada
    "Processed": "accepted",   # [EN] received by the device / [TR] cihaz tarafından alındı
    "Sent": "sent",
    "Delivered": "delivered",
    "Failed": "failed",
    "Cancelling": "failed",
    "Cancelled": "failed",
}


class AndroidGatewayDispatcher:
    """Sends SMS through an Android phone running "SMS Gateway for Android" in Local Server mode.

    [EN] The app (open source, Apache-2.0, https://github.com/capcom6/android-sms-gateway)
         exposes an HTTP API on the phone, by default ``http://<phone-ip>:8080``,
         protected with the username and password shown in the app. The phone
         sends each SMS from its own SIM, so no SMS provider account is needed.
         We supply our own message ``id`` (the outbox job ID) so a status lookup
         after a timeout finds the same message, and a ``ttl`` so a message
         stuck in the phone's queue is not sent after the warning has expired.

         The README documents ``POST /message``; the OpenAPI file in the app
         documents ``POST /messages``. The path is therefore configurable
         (``sms.android_gateway.messages_path``); confirm it on the phone's own
         ``/docs`` page before the first real send.

    [TR] Uygulama (açık kaynak, Apache-2.0) telefonda varsayılan olarak
         ``http://<telefon-ip>:8080`` adresinde, uygulamada gösterilen kullanıcı
         adı ve parolayla korunan bir HTTP API açar. Telefon her SMS'i kendi SIM
         kartından gönderir; bu yüzden SMS sağlayıcı hesabına gerek yoktur.
         Mesaj ``id``'sini kendimiz veririz (giden kutusu iş kimliği), böylece
         zaman aşımından sonra durum sorgusu aynı mesajı bulur; ``ttl`` sayesinde
         telefonun kuyruğunda bekleyen bir mesaj uyarı sona erdikten sonra
         gönderilmez. README ``POST /message``, uygulamadaki OpenAPI dosyası
         ``POST /messages`` yazıyor; yol bu yüzden ayarlanabilir. İlk gerçek
         gönderimden önce telefonun ``/docs`` sayfasından doğrulayın.
    """

    name = "android_gateway"
    is_real = True
    supports_status_query = True

    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        password: str,
        messages_path: str = "/message",
        payload_style: str = "text_message",   # text_message | legacy
        sim_number: int | None = None,
        timeout_seconds: float = 8.0,
        ca_file: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if payload_style not in ("text_message", "legacy"):
            raise ValueError("payload_style must be text_message or legacy")
        self._path = "/" + messages_path.strip("/")
        self._payload_style = payload_style
        self._sim_number = sim_number
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"), auth=(username, password), timeout=timeout_seconds,
            verify=ca_file if ca_file else True, transport=transport,
        )

    @staticmethod
    def _result(body: object, fallback_id: str) -> SendResult:
        """[EN] Map the gateway's message state to our states. [TR] Ağ geçidi durumunu bizim durumlarımıza çevirir."""
        if not isinstance(body, dict):
            return SendResult("accepted", provider_message_id=fallback_id, raw_status="accepted-no-body")
        recipients = body.get("recipients") or []
        recipient = recipients[0] if recipients and isinstance(recipients[0], dict) else {}
        raw = str(recipient.get("state") or body.get("state") or "")
        normalized = _GATEWAY_STATES.get(raw, "unknown")
        error = recipient.get("error")
        error_code = None
        if normalized == "failed":
            error_code = "cancelled_on_gateway" if raw.startswith("Cancel") else "gateway_failed"
        elif normalized == "unknown":
            error_code = "unrecognised_gateway_state"
        return SendResult(normalized, provider_message_id=str(body.get("id") or fallback_id),
                          raw_status=(f"{raw}: {error}"[:120] if error else raw) or None, error_code=error_code)

    def send(self, *, to: str, body: str, idempotency_key: str, ttl_seconds: int | None = None) -> SendResult:
        payload: dict = {"id": idempotency_key, "phoneNumbers": [to], "withDeliveryReport": True}
        if self._payload_style == "legacy":
            payload["message"] = body
        else:
            payload["textMessage"] = {"text": body}
        if ttl_seconds is not None:
            payload["ttl"] = max(5, int(ttl_seconds))      # [EN] gateway minimum is 5 s / [TR] en az 5 sn
        if self._sim_number:
            payload["simNumber"] = self._sim_number
        try:
            response = self._http.post(self._path, json=payload)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # [EN] No connection was made, so nothing reached the phone. Safe to call it failed.
            # [TR] Bağlantı kurulamadı, telefona hiçbir şey ulaşmadı. Başarısız saymak güvenli.
            return SendResult("failed", error_code="gateway_unreachable")
        except httpx.TransportError as exc:
            # [EN] The request may have been delivered before the connection broke.
            # [TR] Bağlantı kopmadan önce istek ulaşmış olabilir.
            raise SmsAmbiguousError(type(exc).__name__) from None
        status = response.status_code
        if status in (200, 201, 202):
            try:
                return self._result(response.json(), idempotency_key)
            except ValueError:
                return SendResult("accepted", provider_message_id=idempotency_key, raw_status=f"http-{status}")
        if status == 409:
            # [EN] A message with this ID already exists: it was submitted earlier. Ask for its state.
            # [TR] Bu kimlikte mesaj zaten var: daha önce gönderilmiş. Durumunu sor.
            existing = self.query(provider_message_id=idempotency_key, idempotency_key=idempotency_key)
            if existing is None:
                raise SmsAmbiguousError("duplicate id but state unavailable")
            return existing
        if status in (401, 403):
            return SendResult("failed", raw_status=f"http-{status}", error_code="gateway_auth_failed")
        if status in (400, 404, 422):
            return SendResult("failed", raw_status=f"http-{status}", error_code="gateway_rejected")
        if status == 503:
            return SendResult("failed", raw_status="http-503", error_code="gateway_queue_full")
        raise SmsAmbiguousError(f"http-{status}")

    def query(self, *, provider_message_id: str | None, idempotency_key: str) -> SendResult | None:
        message_id = provider_message_id or idempotency_key
        try:
            response = self._http.get(f"{self._path}/{message_id}")
        except httpx.TransportError:
            return None
        if response.status_code == 404:
            # [EN] The phone has no such message: it was never queued. [TR] Telefonda böyle bir mesaj yok: hiç sıraya alınmadı.
            return SendResult("failed", raw_status="http-404", error_code="not_submitted")
        if response.status_code != 200:
            return None
        try:
            return self._result(response.json(), message_id)
        except ValueError:
            return None

    def check(self) -> dict:
        """[EN] Health + credential check. Sends no SMS. [TR] Sağlık ve kimlik kontrolü. SMS göndermez."""
        report: dict = {"dispatcher": self.name, "base_url": str(self._http.base_url), "messages_path": self._path}
        try:
            health = self._http.get("/health")
            report["health_http"] = health.status_code
            try:
                report["health"] = health.json().get("status")
            except ValueError:
                report["health"] = None
            probe = self._http.get(f"{self._path}/{uuid.uuid4()}")
            report["auth_probe_http"] = probe.status_code
            report["credentials_accepted"] = probe.status_code not in (401, 403)
            report["reachable"] = True
        except httpx.TransportError as exc:
            report.update(reachable=False, error=type(exc).__name__)
        return report


# ----------------------------------------------------------------------------- USB GSM modem

class GsmModemDispatcher:
    """Sends SMS with AT commands through a USB GSM modem (text mode).

    [EN] UNTESTED ON HARDWARE. Deliberately minimal: one SMS of at most 160
         plain ASCII characters, no delivery reports, so ``query`` cannot tell
         what happened and an ``unknown`` job needs a person to check the phone.
    [TR] DONANIMDA TEST EDİLMEDİ. Bilerek sade tutuldu: en fazla 160 düz ASCII
         karakterlik tek SMS, teslim raporu yok; bu yüzden ``query`` sonucu
         bilemez ve ``unknown`` bir iş için birinin telefona bakması gerekir.
    """

    name = "gsm_modem"
    is_real = True
    supports_status_query = False

    def __init__(self, *, port: str, baud: int = 115200, timeout_seconds: float = 10.0,
                 serial_factory: Callable[..., object] | None = None) -> None:
        self._port, self._baud, self._timeout = port, baud, timeout_seconds
        self._factory = serial_factory

    def _open(self):
        if self._factory is not None:
            return self._factory()
        try:
            import serial  # pip install '.[modem]'
        except ImportError:
            raise RuntimeError("pyserial is not installed") from None
        return serial.Serial(self._port, self._baud, timeout=1, write_timeout=self._timeout)

    def _read_until(self, port, tokens: tuple[bytes, ...]) -> bytes:
        buffer = b""
        deadline = time.monotonic() + self._timeout
        while time.monotonic() < deadline:
            chunk = port.read(64)
            if chunk:
                buffer += chunk
                if any(token in buffer for token in tokens):
                    return buffer
        return buffer

    def _command(self, port, command: str) -> bool:
        port.write(command.encode("ascii") + b"\r")
        return b"OK" in self._read_until(port, (b"OK", b"ERROR"))

    def send(self, *, to: str, body: str, idempotency_key: str, ttl_seconds: int | None = None) -> SendResult:
        text = to_ascii(body)
        if len(text) > 160:
            return SendResult("failed", error_code="too_long_for_modem")
        try:
            port = self._open()
        except Exception:
            return SendResult("failed", error_code="modem_unavailable")
        try:
            # [EN] Everything before Ctrl-Z can fail safely: nothing has been sent yet.
            # [TR] Ctrl-Z'den önceki her adım güvenle başarısız olabilir: henüz hiçbir şey gönderilmedi.
            for command in ("AT", "AT+CMGF=1", 'AT+CSCS="IRA"'):
                if not self._command(port, command):
                    return SendResult("failed", raw_status=command, error_code="modem_error")
            port.write(f'AT+CMGS="{to}"\r'.encode("ascii"))
            if b">" not in self._read_until(port, (b">", b"ERROR")):
                return SendResult("failed", raw_status="no prompt", error_code="modem_error")
            port.write(text.encode("ascii") + b"\x1a")
            reply = self._read_until(port, (b"OK", b"ERROR"))
        except Exception as exc:
            raise SmsAmbiguousError(type(exc).__name__) from None
        finally:
            try:
                port.close()
            except Exception:
                pass
        if b"+CMGS:" in reply and b"OK" in reply:
            reference = reply.split(b"+CMGS:")[1].split()[0].decode("ascii", "replace")
            return SendResult("sent", provider_message_id=f"modem-{reference}", raw_status="+CMGS")
        if b"ERROR" in reply:
            return SendResult("failed", raw_status=reply.strip()[-40:].decode("ascii", "replace"), error_code="modem_error")
        # [EN] Text was handed over but no answer came back. [TR] Metin verildi ama yanıt gelmedi.
        raise SmsAmbiguousError("no response after submit")

    def query(self, *, provider_message_id: str | None, idempotency_key: str) -> SendResult | None:
        return None

    def check(self) -> dict:
        try:
            port = self._open()
        except Exception as exc:
            return {"dispatcher": self.name, "reachable": False, "error": str(exc)[:80]}
        try:
            ok = self._command(port, "AT")
            registered = None
            port.write(b"AT+CREG?\r")
            reply = self._read_until(port, (b"OK", b"ERROR"))
            if b"+CREG:" in reply:
                status = reply.split(b"+CREG:")[1].split(b",")[-1][:1]
                registered = status in (b"1", b"5")   # home network or roaming
            return {"dispatcher": self.name, "reachable": ok, "network_registered": registered}
        finally:
            port.close()


# ----------------------------------------------------------------------------- factory

def build_dispatcher(kind: str, options: dict) -> SMSDispatcher:
    """[EN] Create the configured real dispatcher. ``mock`` is always available separately.
    [TR] Ayarlanan gerçek göndericiyi oluşturur. ``mock`` her zaman ayrıca vardır."""
    if kind == "mock":
        return MockSMSDispatcher()
    if kind == "android_gateway":
        missing = [k for k in ("base_url", "username", "password") if not options.get(k)]
        if missing:
            raise ValueError(f"android_gateway needs: {', '.join(missing)}")
        return AndroidGatewayDispatcher(
            base_url=options["base_url"], username=options["username"], password=options["password"],
            messages_path=options.get("messages_path", "/message"),
            payload_style=options.get("payload_style", "text_message"),
            sim_number=options.get("sim_number"), timeout_seconds=float(options.get("timeout_seconds", 8.0)),
            ca_file=options.get("ca_file"),
        )
    if kind == "gsm_modem":
        if not options.get("port"):
            raise ValueError("gsm_modem needs: port")
        return GsmModemDispatcher(port=options["port"], baud=int(options.get("baud", 115200)))
    raise ValueError(f"unknown SMS dispatcher '{kind}'")
