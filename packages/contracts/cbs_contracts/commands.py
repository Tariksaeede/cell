"""Commands, channel names, state vocabularies and event types shared by both backends."""

from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# [EN] Output channels (spec section 7). There is no mobile app: phones are reached by SMS.
# [TR] Çıkış kanalları (şartname bölüm 7). Mobil uygulama yok: telefonlara SMS ile ulaşılır.
Channel = Literal["virtual_mobile", "billboard", "tv", "radio", "sms"]
ALL_CHANNELS: tuple[str, ...] = ("virtual_mobile", "billboard", "tv", "radio", "sms")
SmsMode = Literal["mock", "real"]

# [EN] Receiver kind -> channel that reaches it. SMS recipients are separate records mapped to a cell.
# [TR] Alıcı türü -> ona ulaşan kanal. SMS alıcıları bir hücreye bağlı ayrı kayıtlardır.
RECEIVER_CHANNEL = {
    "virtual": "virtual_mobile",
    "billboard": "billboard",
    "tv": "tv",
    "radio": "radio",
}
CLIENT_KINDS = ("billboard", "tv", "radio")    # [EN] browser clients | [TR] tarayıcı istemcileri

# Independent state machines (handoff section 05).
ALERT_STATES = ("draft", "valid", "rejected", "expired")
RUN_STATES = ("created", "accepted", "running", "completed", "stopped", "failed", "interrupted")
RUN_ACTIVE_STATES = ("accepted", "running")
DELIVERY_STATES = ("pending", "attempted", "displayed", "completed", "failed", "skipped")
SMS_STATES = (
    "mock", "pending", "submitting", "accepted", "sent", "delivered",
    "failed", "undelivered", "unknown", "canceled-before-submit",
)

# What a delivery record actually proves.
EVIDENCE_MODELED = "modeled"                  # simulator decision only
EVIDENCE_APP_RECEIPT = "app_receipt"          # client application reported display
EVIDENCE_MANUAL_OBSERVATION = "manual_observation"  # a person saw the SMS on the phone

# Event vocabulary.
EV_RUN_ACCEPTED = "run.accepted"
EV_RUN_STARTED = "run.started"
EV_RUN_COMPLETED = "run.completed"
EV_RUN_STOPPED = "run.stopped"
EV_RUN_INTERRUPTED = "run.interrupted"
EV_CELLS_SELECTED = "targeting.cells_selected"
EV_VIRTUAL_RECEIVED = "virtual.received"
EV_VIRTUAL_MISSED = "virtual.missed"
EV_CLIENT_SHOW = "client.show"
EV_CLIENT_CLEAR = "client.clear"
EV_CLIENT_DISPLAYED = "client.displayed"
EV_CLIENT_CLEARED = "client.cleared"
EV_CHANNEL_SKIPPED = "channel.skipped"
EV_SMS_QUEUED = "sms.queued"
EV_SMS_STATUS = "sms.status"
EV_SMS_CANCELED = "sms.canceled"
EV_SMS_OBSERVED = "sms.observed"


class RunCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["run.start"] = "run.start"
    contract_version: str
    alert_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    scenario_id: str = Field(min_length=1, max_length=64)
    selected_channels: tuple[Channel, ...] = Field(min_length=1, max_length=5)
    sms_mode: SmsMode
    disabled_cells: tuple[str, ...] = Field(default=(), max_length=64)
    correlation_id: str = Field(min_length=1, max_length=64)
    alert_xml: str = Field(max_length=64 * 1024)


class StopCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["run.stop"] = "run.stop"
    contract_version: str
    run_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    correlation_id: str = Field(min_length=1, max_length=64)


def command_bytes(command: BaseModel) -> bytes:
    """Deterministic serialisation used as envelope plaintext."""
    return json.dumps(command.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode("utf-8")


def command_digest(command: BaseModel) -> str:
    """Digest of everything that determines a command's effect.

    ``correlation_id`` only traces one HTTP attempt, so a retry of the same run
    keeps the same digest while any change of content produces a different one.
    """
    data = command.model_dump(mode="json")
    data.pop("correlation_id", None)
    if "selected_channels" in data:
        data["selected_channels"] = sorted(set(data["selected_channels"]))
    if "disabled_cells" in data:
        data["disabled_cells"] = sorted(set(data["disabled_cells"]))
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
