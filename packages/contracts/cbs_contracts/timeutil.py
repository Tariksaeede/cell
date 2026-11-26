"""UTC RFC 3339 timestamps. Every stored or exchanged time uses this one format."""

from __future__ import annotations

import re
from datetime import datetime, timezone

_RFC3339_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_rfc3339(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("naive datetime is not allowed")
    dt = dt.astimezone(timezone.utc)
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_rfc3339(value: str) -> datetime:
    """Parse a UTC timestamp. Only the explicit ``Z`` form is accepted."""
    if not isinstance(value, str) or not _RFC3339_Z.match(value):
        raise ValueError("timestamp must be UTC RFC 3339 ending in Z")
    return datetime.fromisoformat(value[:-1] + "+00:00")
