"""Alert SMS text rendering (FR-11).

[EN] Builds the exact text that is previewed and then sent. Real SMS always
     starts with ``TEST ONLY`` whatever the alert's CAP status: this is a
     classroom simulation and the text must never be mistaken for a real
     public warning. Dispatchers live in the shared ``cbs_sms`` package.
[TR] Önizlenen ve ardından gönderilen metnin tam halini oluşturur. Gerçek SMS,
     uyarının CAP durumu ne olursa olsun her zaman ``TEST ONLY`` ile başlar:
     bu bir sınıf simülasyonudur ve metin gerçek bir kamu uyarısıyla asla
     karıştırılmamalıdır. Göndericiler ortak ``cbs_sms`` paketindedir.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone

from cbs_contracts.alert import Alert
from cbs_sms.dispatchers import MockSMSDispatcher, SendResult, SmsAmbiguousError, SMSDispatcher  # noqa: F401
from cbs_sms.gsm7 import SmsEncoding, analyse, transliterate_tr
from cbs_sms.phone import mask_phone, normalize_phone  # noqa: F401

TEST_PREFIX = "TEST ONLY"


@dataclass(frozen=True)
class RenderedSms:
    body: str
    length: int
    shortened: bool
    transliterated: bool
    encoding: SmsEncoding

    @property
    def non_gsm_characters(self) -> bool:
        return self.encoding.encoding != "GSM-7"


def render_sms(alert: Alert, max_chars: int, transliterate: bool = True) -> RenderedSms:
    """[EN] Compose, optionally transliterate, and shorten the instruction to fit ``max_chars``.
    [TR] Metni oluşturur, isteğe bağlı harf dönüşümü yapar ve talimatı ``max_chars``'a sığacak şekilde kısaltır.
    Config: ``sms.max_chars``, ``sms.transliterate``.
    """
    valid_until = alert.expires.astimezone(timezone.utc).strftime("%H:%M")

    def raw(instruction: str) -> str:
        return (
            f"{TEST_PREFIX} {alert.event} - {alert.area_description}.\n"
            f"{instruction} Ref {alert.identifier}.\n"
            f"Valid until {valid_until} UTC. Classroom simulation."
        )

    def compose(instruction: str) -> str:
        return transliterate_tr(raw(instruction)) if transliterate else raw(instruction)

    instruction = " ".join(alert.instruction.split())
    body = compose(instruction)
    shortened = False
    if len(body) > max_chars:
        shortened = True
        room = max_chars - len(compose("")) - 3
        body = compose(instruction[: max(room, 0)].rstrip() + "...")
        if len(body) > max_chars:  # [EN] event/area alone exceed the limit | [TR] olay/alan tek başına sınırı aşıyor
            body = body[: max_chars - 3] + "..."
    transliterated = transliterate and transliterate_tr(raw(instruction)) != raw(instruction)
    return RenderedSms(body, len(body), shortened, transliterated, analyse(body))
