"""GEO group (FR-05, FR-06): six fixed scenarios with independently written expected results."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from distribution import targeting

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = json.loads((ROOT / "scenarios" / "campus-grid.json").read_text())
FIXTURES = json.loads((ROOT / "scenarios" / "fixtures" / "geo-fixtures.json").read_text())["fixtures"]


def run_fixture(fixture: dict) -> targeting.TargetingResult:
    snapshot = targeting.apply_outages(SCENARIO, fixture["disabled_cells"])
    return targeting.select(snapshot, fixture["target"])


def test_scenario_document_is_valid():
    targeting.validate_scenario(SCENARIO)
    assert len([r for r in SCENARIO["receivers"] if r["kind"] == "virtual"]) == 10


@pytest.mark.parametrize("fixture", FIXTURES, ids=[f["id"] for f in FIXTURES])
def test_fixed_scenario_matches_expected_sets_and_metrics(fixture):
    result, expected = run_fixture(fixture), fixture["expected"]
    assert list(result.selected_cells) == expected["selected_cells"]
    assert list(result.operational_cells) == expected["operational_cells"]
    assert sorted(result.eligible_ids()) == expected["eligible_receivers"]
    assert result.metrics["missed_by_outage"] == expected["missed_by_outage"]
    assert result.metrics["outside_target_receptions"] == expected["outside_target_receptions"]
    phones = sorted(r.receiver_id for r in result.receivers if r.kind == "phone" and r.eligible)
    assert phones == expected["sms_eligible_receivers"]
    for metric in ("target_area_coverage", "outside_target_fraction", "receiver_reach"):
        assert result.metrics[metric] == pytest.approx(expected[metric]) if expected[metric] is not None \
            else result.metrics[metric] is None, metric
    for receiver in expected.get("must_receive", []):
        assert receiver in result.eligible_ids()
    for receiver in expected.get("must_not_receive", []):
        assert receiver not in result.eligible_ids()


def test_six_scenarios_are_present():
    assert [f["id"] for f in FIXTURES] == [f"GEO-0{i}" for i in range(1, 7)]


def test_boundary_touching_counts_as_intersection():
    """Documented convention: a target that only touches a cell edge or corner selects that cell."""
    edge = targeting.select(SCENARIO, [[300, 20], [350, 20], [350, 80], [300, 80], [300, 20]])
    corner = targeting.select(SCENARIO, [[300, 200], [320, 200], [320, 220], [300, 220], [300, 200]])
    assert edge.selected_cells == ("C3",)
    assert corner.selected_cells == ("C6",)


def test_outage_keeps_geometric_set_and_changes_only_operational_results():
    normal, outage = run_fixture(FIXTURES[1]), run_fixture(FIXTURES[4])     # same target, C2 disabled
    assert normal.selected_cells == outage.selected_cells
    assert set(outage.operational_cells) == set(normal.operational_cells) - {"C2"}
    assert outage.metrics["receiver_reach"] < normal.metrics["receiver_reach"]


def test_overlapping_cells_are_not_double_counted():
    # C1, C2, C4, C5 tile 0..200 x 0..200 and micro cell C7 lies entirely inside them.
    result = targeting.select(SCENARIO, [[90, 90], [110, 90], [110, 110], [90, 110], [90, 90]])
    assert result.selected_cells == ("C1", "C2", "C4", "C5", "C7")
    assert result.metrics["operational_union_area_m2"] == pytest.approx(40_000)


def test_receiver_served_by_micro_cell_follows_its_serving_cell_not_its_position():
    # VM-08 stands inside C5's area but is served by C7, which this target does not touch.
    result = targeting.select(SCENARIO, [[150, 150], [190, 150], [190, 190], [150, 190], [150, 150]])
    assert result.selected_cells == ("C5",)
    assert "VM-08" not in result.eligible_ids() and "VM-07" in result.eligible_ids()


def test_unknown_outage_cell_is_an_error():
    with pytest.raises(targeting.ScenarioError):
        targeting.apply_outages(SCENARIO, ["C99"])


def test_selection_is_deterministic():
    first, second = run_fixture(FIXTURES[1]), run_fixture(FIXTURES[1])
    assert first.as_dict() == second.as_dict()
