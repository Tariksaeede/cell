"""Phone number normalisation and masking.

[EN] Numbers are stored only in international E.164 form (``+905551234567``)
     and shown masked everywhere outside the table that stores them.
[TR] Numaralar yalnızca uluslararası E.164 biçiminde (``+905551234567``)
     saklanır ve saklandıkları tablo dışında her yerde maskelenmiş gösterilir.
"""

from __future__ import annotations

import re

E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_phone(value: str) -> str:
    """[EN] Remove spacing/punctuation and require E.164. Raises ValueError.
    [TR] Boşluk ve noktalama işaretlerini kaldırır, E.164 zorunludur. Hatalıysa ValueError.
    """
    cleaned = re.sub(r"[\s().-]", "", value or "")
    if not E164.match(cleaned):
        raise ValueError("phone number must be in international format, for example +905551234567")
    return cleaned


def mask_phone(phone: str) -> str:
    """[EN] Country prefix and last two digits only, e.g. ``+90********34``.
    [TR] Yalnızca ülke öneki ve son iki hane gösterilir, örn. ``+90********34``.
    """
    return phone[:3] + "*" * max(len(phone) - 5, 0) + phone[-2:]
