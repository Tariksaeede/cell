"""Geographic cell selection and evaluation metrics (FR-05, FR-06; handoff sections 08 and 17).

Pure functions over a scenario document: no database, clock or I/O. All
coordinates are in the scenario's local metric CRS, so areas are in square
metres without any projection step.

Baseline rule: a cell is selected when its coverage polygon intersects the
target polygon. Intersection includes boundary touching (shapely
``intersects``). An unavailable cell stays in the selected geometric set but
contributes no operational reception.

Cost: C polygon-intersection tests plus R membership checks, O(C * P + R),
where P is the cost of one intersection for the fixed polygon complexity.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from cbs_contracts.commands import RECEIVER_CHANNEL

REASON_ELIGIBLE = "eligible"
REASON_CELL_UNAVAILABLE = "cell_unavailable"     # selected cell is in outage: missed under the model
REASON_CELL_NOT_SELECTED = "cell_not_selected"   # not targeted at all


class ScenarioError(Exception):
    pass


@dataclass(frozen=True)
class ReceiverOutcome:
    receiver_id: str
    kind: str
    channel: str
    cell_id: str
    eligible: bool
    reason: str
    in_target: bool | None     # None when the receiver has no synthetic position

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass(frozen=True)
class TargetingResult:
    selected_cells: tuple[str, ...]        # geometric set
    operational_cells: tuple[str, ...]     # selected and available
    receivers: tuple[ReceiverOutcome, ...]
    metrics: dict = field(default_factory=dict)

    def eligible_ids(self) -> set[str]:
        return {r.receiver_id for r in self.receivers if r.eligible}

    def as_dict(self) -> dict:
        return {
            "selected_cells": list(self.selected_cells),
            "operational_cells": list(self.operational_cells),
            "receivers": [r.as_dict() for r in self.receivers],
            "metrics": self.metrics,
        }


def validate_scenario(doc: dict) -> None:
    """Structural checks for a scenario document. Raises ScenarioError."""
    for key in ("id", "name", "crs", "seed", "cells", "receivers"):
        if key not in doc:
            raise ScenarioError(f"scenario is missing '{key}'")
    if doc["crs"] != "LOCAL_METRES":
        raise ScenarioError("only the LOCAL_METRES scenario CRS is supported")
    cell_ids: set[str] = set()
    for cell in doc["cells"]:
        if cell["id"] in cell_ids:
            raise ScenarioError(f"duplicate cell {cell['id']}")
        cell_ids.add(cell["id"])
        shape = Polygon(cell["polygon"])
        if not shape.is_valid or shape.area <= 0:
            raise ScenarioError(f"cell {cell['id']} has an invalid polygon")
        if not isinstance(cell.get("available", True), bool):
            raise ScenarioError(f"cell {cell['id']} availability must be true or false")
    receiver_ids: set[str] = set()
    for receiver in doc["receivers"]:
        if receiver["id"] in receiver_ids:
            raise ScenarioError(f"duplicate receiver {receiver['id']}")
        receiver_ids.add(receiver["id"])
        if receiver["kind"] not in RECEIVER_CHANNEL:
            raise ScenarioError(f"receiver {receiver['id']} has unknown kind {receiver['kind']}")
        if receiver["cell_id"] not in cell_ids:
            raise ScenarioError(f"receiver {receiver['id']} references unknown cell {receiver['cell_id']}")


def apply_outages(doc: dict, disabled_cells: tuple[str, ...] | list[str]) -> dict:
    """Return a copy of the scenario with the given cells marked unavailable."""
    known = {c["id"] for c in doc["cells"]}
    unknown = sorted(set(disabled_cells) - known)
    if unknown:
        raise ScenarioError(f"unknown cell in outage list: {', '.join(unknown)}")
    disabled = set(disabled_cells)
    return {
        **doc,
        "cells": [{**c, "available": c.get("available", True) and c["id"] not in disabled} for c in doc["cells"]],
    }


def _ratio(numerator: float, denominator: float) -> float | None:
    """None means not applicable (zero denominator)."""
    return None if denominator <= 0 else round(numerator / denominator, 6)


def select(scenario: dict, target_points: tuple[tuple[float, float], ...] | list) -> TargetingResult:
    """Apply the baseline rule to an immutable scenario snapshot."""
    target = Polygon(target_points)
    shapes = {c["id"]: Polygon(c["polygon"]) for c in scenario["cells"]}
    available = {c["id"]: c.get("available", True) for c in scenario["cells"]}

    selected = tuple(sorted(cid for cid, shape in shapes.items() if shape.intersects(target)))
    operational = tuple(cid for cid in selected if available[cid])
    selected_set, operational_set = set(selected), set(operational)

    outcomes: list[ReceiverOutcome] = []
    for receiver in sorted(scenario["receivers"], key=lambda r: r["id"]):
        cell = receiver["cell_id"]
        if cell in operational_set:
            reason = REASON_ELIGIBLE
        elif cell in selected_set:
            reason = REASON_CELL_UNAVAILABLE
        else:
            reason = REASON_CELL_NOT_SELECTED
        position = receiver.get("position")
        # covers() is true inside or on the boundary of the target.
        in_target = None if position is None else bool(target.covers(Point(position)))
        outcomes.append(ReceiverOutcome(
            receiver_id=receiver["id"], kind=receiver["kind"], channel=RECEIVER_CHANNEL[receiver["kind"]],
            cell_id=cell, eligible=reason == REASON_ELIGIBLE, reason=reason, in_target=in_target,
        ))

    # Area metrics use the union of operational cells so overlaps are not double counted.
    union = unary_union([shapes[c] for c in operational]) if operational else Polygon()
    outside_area = union.difference(target).area
    intended = [o for o in outcomes if o.in_target]
    reached = [o for o in intended if o.eligible]
    metrics = {
        "target_area_m2": round(target.area, 3),
        "operational_union_area_m2": round(union.area, 3),
        "target_area_coverage": _ratio(union.intersection(target).area, target.area),
        "outside_target_area_m2": round(outside_area, 3),
        "outside_target_fraction": _ratio(outside_area, union.area),
        "intended_receivers": len(intended),
        "reached_intended_receivers": len(reached),
        "receiver_reach": _ratio(len(reached), len(intended)),
        # Cell membership drives delivery; position only defines the intended audience.
        "outside_target_receptions": sorted(o.receiver_id for o in outcomes if o.eligible and o.in_target is False),
        "eligible_without_position": sorted(o.receiver_id for o in outcomes if o.eligible and o.in_target is None),
        "missed_by_outage": sorted(o.receiver_id for o in outcomes if o.reason == REASON_CELL_UNAVAILABLE),
    }
    return TargetingResult(selected, operational, tuple(outcomes), metrics)
