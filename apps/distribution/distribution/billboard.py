r"""Billboard adapter: USB serial frames to an Arduino-class controller (FR-09).

PROPOSED frame protocol. The exact display and controller are still an open
decision, so this has only been exercised against the mock transport.

    host -> controller   !S|<ref>|<ttl_seconds>|<text>\n     show warning
    host -> controller   !C|<ref>\n                           clear, restore normal content
    controller -> host   !A|<ref>\n                           acknowledge the frame

Text is restricted to printable ASCII; ``\``, ``|`` and ``!`` are escaped as
``\\``, ``\p`` and ``\x``. The controller receives a remaining lifetime in
seconds instead of a wall-clock expiry, so it needs no real-time clock and
can clear itself even if Computer 2 crashes.

An acknowledgement proves the controller processed the frame. It does not
prove the display lit up or that anyone read it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from cbs_contracts.alert import Alert
from cbs_contracts.commands import EVIDENCE_FIRMWARE_ACK, EVIDENCE_MOCK_TRANSPORT, EVIDENCE_SERIAL_WRITE

MAX_REF = 24


class BillboardError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class BillboardText:
    text: str
    shortened: bool          # safety text was cut to fit the display
    replaced_characters: bool  # characters outside the supported set became '?'


def to_display_text(alert: Alert, max_chars: int) -> BillboardText:
    """Concise channel-specific message. Callers must preview it when shortened."""
    full = " ".join(f"TEST {alert.event}: {alert.instruction}".split())
    ascii_text = "".join(ch if 0x20 <= ord(ch) <= 0x7E else "?" for ch in full)
    replaced = ascii_text != full
    if len(ascii_text) > max_chars:
        return BillboardText(ascii_text[: max_chars - 3].rstrip() + "...", True, replaced)
    return BillboardText(ascii_text, False, replaced)


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\p").replace("!", "\\x")


def _ref(reference: str) -> str:
    cleaned = "".join(ch for ch in reference if ch.isalnum() or ch in "-_.")
    return cleaned[:MAX_REF] or "X"


def show_frame(reference: str, text: str, ttl_seconds: int) -> bytes:
    ttl = max(1, min(int(ttl_seconds), 86_400))
    return f"!S|{_ref(reference)}|{ttl}|{_escape(text)}\n".encode("ascii")


def clear_frame(reference: str) -> bytes:
    return f"!C|{_ref(reference)}\n".encode("ascii")


def ack_frame(reference: str) -> bytes:
    return f"!A|{_ref(reference)}\n".encode("ascii")


class BillboardTransport(Protocol):
    evidence_on_ack: str

    def exchange(self, frame: bytes) -> bytes | None:
        """Write one frame and return the controller's reply line, or None if none arrived."""


class MockBillboardTransport:
    """Stands in for the hardware. Records frames and acknowledges them."""

    evidence_on_ack = EVIDENCE_MOCK_TRANSPORT

    def __init__(self) -> None:
        self.frames: list[bytes] = []
        self.connected = True
        self.acknowledge = True

    def exchange(self, frame: bytes) -> bytes | None:
        if not self.connected:
            raise BillboardError("usb_disconnected")
        self.frames.append(frame)
        if not self.acknowledge:
            return None
        reference = frame.decode("ascii").rstrip("\n").split("|")[1]
        return ack_frame(reference)


class SerialBillboardTransport:
    """pyserial transport. UNTESTED against hardware until the controller is chosen."""

    evidence_on_ack = EVIDENCE_FIRMWARE_ACK

    def __init__(self, port: str, baud: int, ack_timeout: float) -> None:
        self._port, self._baud, self._timeout = port, baud, ack_timeout
        self._serial = None

    def _open(self):
        if self._serial is None or not self._serial.is_open:
            try:
                import serial  # optional dependency: pip install '.[billboard]'
            except ImportError:
                raise BillboardError("pyserial_not_installed") from None
            try:
                self._serial = serial.Serial(self._port, self._baud, timeout=self._timeout, write_timeout=self._timeout)
            except Exception:
                raise BillboardError("usb_disconnected") from None
        return self._serial

    def exchange(self, frame: bytes) -> bytes | None:
        try:
            port = self._open()
            port.reset_input_buffer()
            port.write(frame)
            port.flush()
            reply = port.readline()
        except BillboardError:
            raise
        except Exception:
            self._serial = None  # reopen on the next attempt (reconnect)
            raise BillboardError("usb_disconnected") from None
        return reply or None


@dataclass(frozen=True)
class BillboardResult:
    evidence: str


class BillboardAdapter:
    def __init__(self, transport: BillboardTransport):
        self._transport = transport

    def _send(self, frame: bytes, reference: str) -> BillboardResult:
        reply = self._transport.exchange(frame)
        if reply is None:
            # Bytes were written but nothing confirmed that the controller processed them.
            return BillboardResult(EVIDENCE_SERIAL_WRITE)
        if reply.strip() != ack_frame(reference).strip():
            raise BillboardError("controller_error")
        return BillboardResult(self._transport.evidence_on_ack)

    def show(self, reference: str, text: str, ttl_seconds: int) -> BillboardResult:
        return self._send(show_frame(reference, text, ttl_seconds), reference)

    def clear(self, reference: str) -> BillboardResult:
        return self._send(clear_frame(reference), reference)
