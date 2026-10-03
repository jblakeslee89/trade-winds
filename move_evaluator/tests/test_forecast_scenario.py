"""Tests for forecast_scenario.apply_roster_change.

The scenario entry point itself runs two full forecasts, so it is exercised by
hand rather than in the suite. What is tested here is the roster surgery it
depends on: a scenario that silently failed to drop anyone would score a
25-man roster against everyone else's 24 and flatter the move.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from forecast_scenario import apply_roster_change  # noqa: E402

ROSTERS = {
    "Trade Winds": ["Bobby Witt", "Curtis Mead", "Junior Caminero"],
    "Legacy": ["Cade Horton"],
}


def test_add_and_drop_applied_to_the_right_team():
    out, rep = apply_roster_change(ROSTERS, "Trade Winds",
                                   add=["Cade Smith"], drop=["Curtis Mead"])
    assert "Cade Smith" in out["Trade Winds"]
    assert "Curtis Mead" not in out["Trade Winds"]
    assert out["Legacy"] == ROSTERS["Legacy"]
    assert rep["added"] == ["Cade Smith"] and rep["dropped"] == ["Curtis Mead"]
    assert rep["roster_size_before"] == rep["roster_size_after"] == 3


def test_input_is_not_mutated():
    before = {t: list(v) for t, v in ROSTERS.items()}
    apply_roster_change(ROSTERS, "Trade Winds", add=["X"], drop=["Bobby Witt"])
    assert ROSTERS == before


def test_a_drop_that_does_not_match_is_reported_not_swallowed():
    out, rep = apply_roster_change(ROSTERS, "Trade Winds", drop=["Nobody At All"])
    assert rep["drop_not_found"] == ["Nobody At All"]
    assert len(out["Trade Winds"]) == 3


@pytest.mark.parametrize("name", ["curtis mead", "CURTIS MEAD", "Curtis  Mead"])
def test_drop_matching_ignores_case_and_spacing(name):
    _, rep = apply_roster_change(ROSTERS, "Trade Winds", drop=[name])
    assert rep["dropped"] == ["Curtis Mead"]
    assert rep["drop_not_found"] == []


def test_adding_a_player_already_rostered_is_a_no_op():
    out, rep = apply_roster_change(ROSTERS, "Trade Winds", add=["Bobby Witt"])
    assert rep["added"] == []
    assert out["Trade Winds"].count("Bobby Witt") == 1


def test_unknown_team_raises_rather_than_scoring_nothing():
    with pytest.raises(KeyError):
        apply_roster_change(ROSTERS, "Not A Team", add=["X"])
