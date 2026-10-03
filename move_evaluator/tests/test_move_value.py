"""move_value.py and the evaluator rework from the 2026 audit.

Unit price falls through the season; pace weight grows with sample; pace
lines carry volume forward; closer roles move saves; max bid divides the edge
over the free alternative by the unit price; the bid reference describes paid
adds; the evaluator headline reads from the blended SGP delta.
"""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import evaluator
import move_value as M


def test_unit_price_falls_through_season():
    assert M.sgp_per_unit(2027, date(2027, 4, 10)) == 0.15
    assert M.sgp_per_unit(2027, date(2027, 7, 1)) == 0.05
    assert M.sgp_per_unit(2027, date(2027, 8, 20)) == 0.0
    assert M.sgp_per_unit(2027, date(2027, 2, 1)) == 0.15      # pre-season


def test_in_season_window():
    assert not M.in_season(2027, date(2027, 3, 24))
    assert M.in_season(2027, date(2027, 3, 25))
    assert M.in_season(2027, date(2027, 9, 26))
    assert not M.in_season(2027, date(2027, 9, 27))


def test_pace_weight_grows_with_sample():
    assert M.pace_weight("batting", 0) == 0.0
    assert M.pace_weight("batting", 50) == pytest.approx(0.25)
    assert M.pace_weight("batting", 400) == M.PACE_WEIGHT_MAX
    assert M.pace_weight("pitching", 15) == pytest.approx(0.25)


def test_pace_line_carries_volume_forward():
    ytd = {"pa": 300, "ab": 270, "h": 81, "hr": 15, "r": 40, "rbi": 45, "sb": 5}
    mid = date(2027, 6, 25)        # about half the season played
    line = M.pace_ros_line(ytd, "batting", 2027, mid)
    frac = (1 - M.season_fraction_elapsed(2027, mid)) / M.season_fraction_elapsed(2027, mid)
    assert line["hr"] == pytest.approx(15 * frac)
    assert line["avg"] == pytest.approx(0.300)
    assert M.pace_ros_line(None, "batting", 2027, mid)["hr"] == 0.0


def test_closer_role_moves_saves():
    line = {"sv": 4.0, "ip": 30}
    up = M.apply_closer_role(line, "Closer", 0.5)            # target 12
    assert up["sv"] == pytest.approx(8.0)                     # halfway
    comm = M.apply_closer_role(line, "Closer", 0.5, committee=True)
    assert comm["sv"] == pytest.approx(5.0)                   # target 6, halfway
    hc = M.apply_closer_role({"sv": 0.0}, "1st in Line", 0.5)
    assert hc["sv"] == pytest.approx(2.1)
    assert M.apply_closer_role({"sv": 0.0}, "Ranked", 0.5)["sv"] == 0.0


def test_max_bid():
    assert M.max_bid(1.5, 0.15, 50) == 10
    assert M.max_bid(1.5, 0.15, 6) == 6                       # capped at units on hand
    assert M.max_bid(-0.2, 0.15, 50) == 0                     # free alternative is better
    assert M.max_bid(0.4, 0.0, 12) == 12                      # units worthless: spend
    assert M.max_bid(0.0, 0.0, 12) == 0


def test_bid_reference_shape():
    ref = M.bid_reference("SP", 7)
    assert ref["n"] > 0 and ref["median"] >= 1
    assert 0.0 <= ref["free_share"] <= 1.0
    assert ref["p90"] >= ref["p75"] >= ref["median"]
    assert all(u > 0 for _n, u, _y, _m in ref["comps"])


def test_blend_sgp_weights_pace():
    den = {"hr": 9.0, "r": 18.5, "rbi": 19.0, "sb": 11.0, "avg": 0.0019}
    ros = {"pa": 300, "ab": 270, "h": 75, "hr": 15, "r": 40, "rbi": 40, "sb": 5, "avg": 0.278}
    pace = {"pa": 300, "ab": 270, "h": 75, "hr": 0, "r": 40, "rbi": 40, "sb": 5, "avg": 0.278}
    full = M.blend_sgp(ros, None, 0.0, "batting", den)
    half = M.blend_sgp(ros, pace, 0.5, "batting", den)
    assert half["hr"] == pytest.approx(full["hr"] / 2, rel=1e-6)


def test_sgp_verdict_bands():
    assert evaluator._sgp_verdict(1.2) == "Clear gain"
    assert evaluator._sgp_verdict(0.5) == "Small gain"
    assert evaluator._sgp_verdict(0.1) == "Toss-up"
    assert evaluator._sgp_verdict(-0.5) == "Small loss"
    assert evaluator._sgp_verdict(-1.5) == "Clear loss"


def test_first_in_line_premium_reduced():
    assert evaluator._CLOSER_ROLE_ADJUSTMENTS["1st in Line"] == 0.5


def test_use_ros_defaults_to_season(monkeypatch):
    monkeypatch.setattr(M, "in_season", lambda year=None, today=None: True)
    assert evaluator._resolve_use_ros(None, 2027) is True
    assert evaluator._resolve_use_ros(False, 2027) is False


def test_opponents_ranked_by_units_without_model():
    p = evaluator.PlayerEval(name="X", side="batting", total_sgp=1.0, unit_value=1.0)
    balances = {"A": {"units": 40}, "B": {"units": 2}, "C": {"units": 15}}
    out = evaluator.assess_opponent_impact(
        p, team_balances=balances, active_teams=list(balances),
        bid_ref={"slot_median": 4})
    assert [o.team_name for o in out] == ["A", "C", "B"]
    assert [o.likely_to_bid for o in out] == [True, True, False]
    assert all(o.estimated_bid is None for o in out)
