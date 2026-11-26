"""SMS character encoding, segment counting and Turkish transliteration.

[EN] An SMS is sent either in GSM-7 (160 characters per single message, 153
     per part of a multi-part message) or, as soon as one character is outside
     the GSM-7 alphabet, in UCS-2 (70 / 67). Turkish letters ğ, ş, ı, İ and ç
     are NOT in the GSM-7 basic alphabet, so one of them halves the capacity.
     ``transliterate_tr`` replaces them with their closest Latin letter so the
     message stays in GSM-7. Counts are an estimate: the phone or modem makes
     the final decision (some can use the Turkish national shift table).

[TR] Bir SMS ya GSM-7 ile (tek mesajda 160, çok parçalı mesajın her parçasında
     153 karakter) ya da GSM-7 alfabesinin dışında tek bir karakter bile varsa
     UCS-2 ile (70 / 67) gönderilir. Türkçe ğ, ş, ı, İ ve ç harfleri GSM-7 temel
     alfabesinde YOKTUR; bunlardan biri kapasiteyi yarıya indirir.
     ``transliterate_tr`` bu harfleri en yakın Latin harfiyle değiştirerek
     mesajı GSM-7'de tutar. Sayılar tahminidir: son kararı telefon veya modem
     verir (bazıları Türkçe ulusal kaydırma tablosunu kullanabilir).
     Ayar anahtarı / config key: ``sms.transliterate``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# [EN] GSM 03.38 basic alphabet. [TR] GSM 03.38 temel alfabesi.
GSM7_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
# [EN] Extension table: each of these costs two septets (escape + char).
# [TR] Uzantı tablosu: bunların her biri iki septet tutar (kaçış + karakter).
GSM7_EXTENSION = frozenset("^{}\\[~]|€\f")

_TR_MAP = str.maketrans({
    "ğ": "g", "Ğ": "G", "ş": "s", "Ş": "S", "ı": "i", "İ": "I", "ç": "c",
    "â": "a", "Â": "A", "î": "i", "Î": "I", "û": "u", "Û": "U",
    "‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", " ": " ",
})
# [EN] Stricter mapping to plain ASCII, used for modems in ASCII text mode.
# [TR] Düz ASCII'ye daha katı dönüşüm; ASCII metin kipindeki modemler için.
_ASCII_MAP = str.maketrans({"ö": "o", "Ö": "O", "ü": "u", "Ü": "U", "Ç": "C", "é": "e", "É": "E"})


@dataclass(frozen=True)
class SmsEncoding:
    encoding: str            # "GSM-7" | "UCS-2"
    units: int               # septets (GSM-7) or UTF-16 code units (UCS-2)
    segments: int
    per_segment: int         # capacity of each segment for this message
    non_gsm_characters: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"encoding": self.encoding, "units": self.units, "segments": self.segments,
                "per_segment": self.per_segment, "non_gsm_characters": list(self.non_gsm_characters)}


def transliterate_tr(text: str) -> str:
    """[EN] Replace Turkish letters that would force UCS-2. ö, ü and Ç are GSM-7 and are kept.
    [TR] UCS-2'ye zorlayacak Türkçe harfleri değiştirir. ö, ü ve Ç GSM-7'dedir, korunur.
    """
    return text.translate(_TR_MAP)


def to_ascii(text: str) -> str:
    """[EN] Printable ASCII only; anything left over becomes '?'.
    [TR] Yalnızca yazdırılabilir ASCII; kalan her şey '?' olur.
    """
    text = transliterate_tr(text).translate(_ASCII_MAP)
    return "".join(ch if (0x20 <= ord(ch) <= 0x7E or ch == "\n") else "?" for ch in text)


def analyse(text: str) -> SmsEncoding:
    """[EN] Estimate encoding and number of SMS parts. [TR] Kodlamayı ve SMS parça sayısını tahmin eder."""
    outside = tuple(sorted({ch for ch in text if ch not in GSM7_BASIC and ch not in GSM7_EXTENSION}))
    if not outside:
        septets = sum(2 if ch in GSM7_EXTENSION else 1 for ch in text)
        if septets <= 160:
            return SmsEncoding("GSM-7", septets, 1 if septets else 0, 160, ())
        return SmsEncoding("GSM-7", septets, math.ceil(septets / 153), 153, ())
    # [EN] UCS-2 counts UTF-16 code units: an emoji takes two. [TR] UCS-2 UTF-16 birimlerini sayar: emoji iki birimdir.
    units = len(text.encode("utf-16-le")) // 2
    if units <= 70:
        return SmsEncoding("UCS-2", units, 1, 70, outside)
    return SmsEncoding("UCS-2", units, math.ceil(units / 67), 67, outside)
