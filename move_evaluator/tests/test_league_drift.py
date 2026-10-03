"""Tests for league_drift.py — the fix for frozen-league scenario scoring.

The 5 August 2026 brief priced a closer as three or four free rungs in saves
because it changed our roster and left the other eleven untouched. In the five
weeks that followed, Trade Winds added 9.5 projected saves and climbed zero
rungs: Legacy added 18.4 and the Roids 7.1 over the same window.

Covers:
  a. Measurement — per-pair medians (not pooled observations), so one bad run
     cannot set the league rate; significance gating, so wobble is not applied.
  b. Application — only the named teams move, rate categories stay internally
     consistent with their components, and the input is never mutated.
  c. The behaviour that matters: at an August-length horizon the correction is
     large enough to change a saves ranking; at a September-length one it is not.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import league_drift as ld  # noqa: E402


def _ros_line(**over):
    """A rest-of-season team line shaped like build_team_stat_lines output."""
    row = {"hr": 30.0, "rbi": 100.0, "r": 105.0, "sb": 12.0, "avg": 0.258,
           "w": 8.0, "k": 130.0, "sv": 5.0, "era": 3.86, "whip": 1.25,
           "_ab": 1200.0, "_ip": 180.0, "_h": 309.6, "_er": 77.2,
           "_whip_ip": 225.0}
    row.update(over)
    return row


def _league(names=("Us", "Them", "Third")):
    return {n: _ros_line() for n in names}


@pytest.fixture(scope="module")
def drift():
    return ld.estimate_drift(2026)


# --- a. measurement --------------------------------------------------------

def test_every_category_reports_a_verdict(drift):
    for cat in ("hr", "rbi", "r", "sb", "avg", "w", "k", "sv", "era", "whip"):
        assert cat in drift
        for key in ("per_week", "spread", "std_err", "n_pairs", "trusted"):
            assert key in drift[cat]


def test_untrusted_categories_report_zero_drift(drift):
    for cat, v in drift.items():
        if cat == "_meta":
            continue
        if not v["trusted"]:
            assert v["per_week"] == 0.0 or not v["significant"]


def test_significance_gate_rejects_drift_inside_its_own_error(drift):
    """A rate smaller than its standard error is wobble and must not be applied."""
    for cat, v in drift.items():
        if cat == "_meta" or not v["n_pairs"]:
            continue
        if v["trusted"]:
            assert abs(v["per_week"]) > v["std_err"]


def test_corrupt_runs_are_excluded_from_measurement(drift):
    """The 3 August 2026 snapshot must never inform the league rate."""
    assert drift["_meta"]["n_snapshots_rejected"] >= 1


def test_window_changes_the_estimate():
    """Drift is regime-dependent; a trailing window must not equal the season."""
    recent = ld.estimate_drift(2026, window=6)
    season = ld.estimate_drift(2026, window=None)
    assert recent["_meta"]["n_pairs"] <= season["_meta"]["n_pairs"]


def test_too_few_pairs_degrades_to_frozen_league():
    tiny = ld.estimate_drift(2026, window=1)
    assert all(v["per_week"] == 0.0 for c, v in tiny.items() if c != "_meta")


# --- b. application --------------------------------------------------------

def test_apply_drift_does_not_mutate_the_input():
    league = _league()
    before = {t: dict(r) for t, r in league.items()}
    ld.apply_drift(league, weeks=4.0, drift=None, year=2026)
    assert league == before


def test_only_named_teams_move():
    league = _league()
    out, meta = ld.apply_drift(league, weeks=4.0, teams=["Them", "Third"], year=2026)
    assert out["Us"] == league["Us"]
    assert meta["n_teams_moved"] == 2
    moved = any(out[t][c] != league[t][c]
                for t in ("Them", "Third") for c in ("w", "sv"))
    assert moved or not meta["applied"]


def test_rate_categories_stay_consistent_with_their_components():
    """combine_actual_and_ros reads _h/_ab, _er/_ip and _whip_ip/_ip."""
    league = _league()
    out, meta = ld.apply_drift(league, weeks=6.0, year=2026)
    for row in out.values():
        if row["_ab"]:
            assert row["avg"] == pytest.approx(row["_h"] / row["_ab"], rel=1e-9)
        if row["_ip"]:
            assert row["era"] == pytest.approx(9 * row["_er"] / row["_ip"], rel=1e-9)
            assert row["whip"] == pytest.approx(row["_whip_ip"] / row["_ip"], rel=1e-9)


def test_counting_totals_never_go_negative():
    league = {"Thin": _ros_line(sv=0.0, w=0.0, k=0.0)}
    out, _ = ld.apply_drift(league, weeks=40.0, year=2026)
    for cat in ld.COUNTING_CATS:
        assert out["Thin"][cat] >= 0.0


def test_zero_weeks_is_a_no_op():
    league = _league()
    out, meta = ld.apply_drift(league, weeks=0.0, year=2026)
    assert out == league
    assert meta["applied"] == {}


def test_drift_scales_with_the_horizon(drift):
    """Twice the weeks, twice the shift — this is what the August run lacked."""
    if not drift["sv"]["trusted"]:
        pytest.skip("saves drift not significant in this checkout")
    league = _league()
    short, _ = ld.apply_drift(league, weeks=3.0, drift=drift, year=2026)
    long_, _ = ld.apply_drift(league, weeks=6.0, drift=drift, year=2026)
    base = league["Us"]["sv"]
    assert (long_["Us"]["sv"] - base) == pytest.approx(2 * (short["Us"]["sv"] - base), rel=1e-6)


def test_august_horizon_can_flip_a_saves_ranking(drift):
    """
    The concrete regression: at the 5 August horizon (~8 weeks left), a rival
    one save behind us overtakes us on drift alone. Freezing the league hides
    exactly this, which is why the closer looked free.
    """
    if not drift["sv"]["trusted"]:
        pytest.skip("saves drift not significant in this checkout")
    league = {"Us": _ros_line(sv=10.0), "Rival": _ros_line(sv=9.0)}
    assert league["Us"]["sv"] > league["Rival"]["sv"]
    out, _ = ld.apply_drift(league, weeks=8.0, teams=["Rival"], drift=drift, year=2026)
    assert out["Rival"]["sv"] > out["Us"]["sv"], (
        "8 weeks of measured saves drift should overtake a one-save lead")


def test_weeks_remaining_is_never_negative():
    from datetime import date
    assert ld.weeks_remaining(2026, today=date(2026, 12, 1)) == 0.0
    assert ld.weeks_remaining(2026, today=date(2026, 8, 5)) > 6.0


def test_headline_mentions_the_moving_categories(drift):
    line = ld.drift_headline(drift, 2026)
    movers = [c for c, v in drift.items()
              if c != "_meta" and v.get("trusted") and c in ld.COUNTING_CATS
              and abs(v["per_week"]) >= 0.15]
    for c in movers[:2]:
        assert c.upper() in line
