"""One-time login codes delivered by email or SMS (spec section 4.1, OTPDeliveryService).

[EN] After the password is verified, Computer 1 generates a random six-digit
     code, stores only its keyed hash on the restricted login challenge, and
     hands the code to the configured delivery service. The code is never
     logged or stored in plaintext. Which service is used is set by
     ``auth.mfa_method`` in ``config/simulation.yaml``.
[TR] Parola doğrulandıktan sonra Bilgisayar 1 rastgele altı haneli bir kod
     üretir, kısıtlı giriş sınamasında yalnızca anahtarlı özetini saklar ve
     kodu ayarlı teslim servisine verir. Kod asla loglanmaz veya düz metin
     olarak saklanmaz. Hangi servisin kullanılacağı ``config/simulation.yaml``
     içindeki ``auth.mfa_method`` ile belirlenir.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import smtplib
import ssl
import sys
from email.message import EmailMessage
from typing import Protocol

from cbs_sms.dispatchers import SMSDispatcher, SmsAmbiguousError

log = logging.getLogger("control.otp")


class OTPDeliveryError(Exception):
    """[EN] The code could not be handed to the delivery channel. [TR] Kod teslim kanalına verilemedi."""


class OTPDeliveryService(Protocol):
    channel: str     # "email" | "sms" | "console"

    def deliver(self, *, destination: str, code: str, ttl_minutes: int) -> None:
        """[EN] Send the code or raise OTPDeliveryError. [TR] Kodu gönderir ya da OTPDeliveryError fırlatır."""


def new_code() -> str:
    """[EN] Six random digits from the OS CSPRNG. [TR] İşletim sistemi CSPRNG'sinden altı rastgele hane."""
    return f"{secrets.randbelow(1_000_000):06d}"


def code_hash(key: bytes, challenge_token_hash: str, code: str) -> str:
    """[EN] Keyed hash bound to one challenge, so a leaked database row cannot be replayed elsewhere.
    [TR] Tek bir sınamaya bağlı anahtarlı özet; sızan bir veritabanı satırı başka yerde kullanılamaz."""
    return hmac.new(key, f"{challenge_token_hash}:{code}".encode("ascii"), hashlib.sha256).hexdigest()


def mask_email(address: str) -> str:
    local, _, domain = address.partition("@")
    return f"{local[:1]}***@{domain[:1]}***" + (domain[domain.rfind('.'):] if "." in domain else "")


def message_text(code: str, ttl_minutes: int) -> str:
    # [EN] Plain ASCII so the SMS stays one GSM-7 segment. [TR] SMS tek GSM-7 parçası kalsın diye düz ASCII.
    return (f"GTU Emergency Sim login code: {code} (valid {ttl_minutes} min). Do not share it.\n"
            f"Giris kodunuz: {code} ({ttl_minutes} dk gecerli). Kimseyle paylasmayin.")


class EmailOTPDelivery:
    """[EN] SMTP with STARTTLS (e.g. Gmail with an app password). Needs Internet on Computer 1.
    [TR] STARTTLS ile SMTP (örn. uygulama parolalı Gmail). Bilgisayar 1'de İnternet gerekir."""

    channel = "email"

    def __init__(self, *, host: str, port: int, username: str, password: str, sender: str,
                 starttls: bool = True, timeout: float = 10.0) -> None:
        self._host, self._port, self._username, self._password = host, port, username, password
        self._sender, self._starttls, self._timeout = sender, starttls, timeout

    def deliver(self, *, destination: str, code: str, ttl_minutes: int) -> None:
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = destination
        message["Subject"] = "Login code / Giriş kodu - GTU Emergency Sim"
        message.set_content(message_text(code, ttl_minutes))
        try:
            with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as smtp:
                if self._starttls:
                    smtp.starttls(context=ssl.create_default_context())
                if self._username:
                    smtp.login(self._username, self._password)
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            raise OTPDeliveryError(type(exc).__name__) from None


class SmsOTPDelivery:
    """[EN] Sends the code through an SMSDispatcher, typically the same gateway phone used for alerts.
    [TR] Kodu bir SMSDispatcher üzerinden, genellikle uyarılar için kullanılan aynı ağ geçidi telefonuyla gönderir."""

    channel = "sms"

    def __init__(self, dispatcher: SMSDispatcher) -> None:
        self._dispatcher = dispatcher

    def deliver(self, *, destination: str, code: str, ttl_minutes: int) -> None:
        try:
            result = self._dispatcher.send(to=destination, body=message_text(code, ttl_minutes),
                                           idempotency_key=secrets.token_hex(16), ttl_seconds=ttl_minutes * 60)
        except SmsAmbiguousError:
            # [EN] It may arrive; the user can ask for a new code after the cooldown.
            # [TR] Ulaşabilir; kullanıcı bekleme süresinden sonra yeni kod isteyebilir.
            log.warning("OTP SMS submission outcome unknown")
            return
        if result.normalized not in ("accepted", "sent", "delivered", "mock"):
            raise OTPDeliveryError(result.error_code or result.normalized)


class ConsoleOTPDelivery:
    """[EN] DEVELOPMENT ONLY: prints the code in the Computer 1 terminal. Refused unless explicitly allowed.
    [TR] YALNIZCA GELİŞTİRME: kodu Bilgisayar 1 terminaline yazar. Açıkça izin verilmedikçe reddedilir."""

    channel = "console"

    def deliver(self, *, destination: str, code: str, ttl_minutes: int) -> None:
        print(f"\n*** DEVELOPMENT LOGIN CODE for {destination}: {code} (valid {ttl_minutes} min) ***\n",
              file=sys.stderr, flush=True)
