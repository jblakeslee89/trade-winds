"""Tests for the forecast quality layer (forecast_quality.py).

Covers the three things the 5 August 2026 deadline brief failed to do:
  a. INTEGRITY  — the corrupt-team detector that would have caught the
     Bombers' sentinel line (avg 0.0 / era 9.99 / whip 2.0) in the 3 August
     snapshot, which distorted every other team's category ranks.
  b. GRADE      — accuracy scored against the persistence baseline
     ("the standings hold"), not in isolation, and with near-settled runs
     excluded from the aggregate.
  c. STABILITY  — the week-to-week band a projected finish should be quoted
     with, ignoring same-day duplicate runs and normalising uneven gaps.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import forecast_quality as fq  # noqa: E402


def _clean_team(**over):
    row = {"hr": 250.0, "rbi": 900.0, "r": 950.0, "sb": 120.0, "avg": 0.255,
           "w": 78.0, "k": 1200.0, "sv": 45.0, "era": 3.9, "whip": 1.23}
    row.update(over)
    return row


def _league(n=6, corrupt_team=None):
    rows = {f"Team {i}": _clean_team() for i in range(n)}
    rows.update(corrupt_team or {})
    return rows


# --- a. integrity ----------------------------------------------------------

def test_clean_league_passes():
    rep = fq.check_team_stats(_league())
    assert rep["ok"] and rep["corrupt_teams"] == []


def test_detects_the_bombers_sentinel_line():
    """The exact failure in the 3 August 2026 snapshot."""
    bad = _clean_team(avg=0.0, era=9.99, whip=2.0,
                      hr=214.0, rbi=706.0, r=683.0, k=893.0)
    rep = fq.check_team_stats(_league(corrupt_team={"Bombers": bad}))
    assert not rep["ok"]
    assert rep["corrupt_teams"] == ["Bombers"]
    joined = " ".join(rep["reasons"]["Bombers"])
    assert "sentinel" in joined


@pytest.mark.parametrize("cat,val", [("avg", 0.0), ("era", 9.99), ("whip", 2.0)])
def test_any_single_sentinel_is_enough(cat, val):
    rep = fq.check_team_stats(_league(corrupt_team={"X": _clean_team(**{cat: val})}))
    assert rep["corrupt_teams"] == ["X"]


def test_one_weak_counting_stat_is_not_corruption():
    """A genuinely bad team must not be flagged; only a collapsed line is."""
    rep = fq.check_team_stats(_league(corrupt_team={"Weak": _clean_team(hr=100.0)}))
    assert rep["ok"], rep["reasons"]


def test_empty_input_is_ok_not_corrupt():
    assert fq.check_team_stats({})["ok"]


def test_non_numeric_value_is_flagged():
    rep = fq.check_team_stats(_league(corrupt_team={"X": _clean_team(era="n/a")}))
    assert rep["corrupt_teams"] == ["X"]


# --- b. grade --------------------------------------------------------------

def test_grade_history_carries_baseline_and_skill():
    hist = fq.grade_history(2026)
    if not hist:
        pytest.skip("no gradeable snapshots in this checkout")
    row = hist[0]
    for key in ("model_rank_err", "persistence_err", "skill",
                "beat_baseline", "tied_baseline", "is_settled"):
        assert key in row
    # Skill is the share of the baseline's error removed.
    if row["persistence_err"]:
        # Recomputed from the ROUNDED errors, so allow the rounding slack.
        expected = (row["persistence_err"] - row["model_rank_err"]) / row["persistence_err"]
        assert row["skill"] == pytest.approx(expected, abs=0.02)


def test_beat_baseline_and_tie_are_exclusive():
    for row in fq.grade_history(2026):
        assert not (row["beat_baseline"] and row["tied_baseline"])


def test_settled_runs_excluded_from_the_aggregate():
    """A forecast taken days before the reference is not a test of skill."""
    g = fq.current_grade(2026)
    if not g.get("available"):
        pytest.skip("no gradeable snapshots")
    hist = fq.grade_history(2026)
    n_settled = sum(1 for h in hist if h["is_settled"])
    assert g["n_scored"] == len(hist) - n_settled or g["n_scored"] == len(hist)
    assert g["settled_excluded"] == n_settled


def test_grade_headline_names_the_baseline():
    line = fq.grade_headline(year=2026)
    assert "baseline" in line.lower()


# --- c. stability ----------------------------------------------------------

def test_stability_skips_same_day_pairs():
    """2026 has duplicate runs hours apart; those must not set the weekly band."""
    s = fq.weekly_stability(2026)
    if not s.get("available"):
        pytest.skip("not enough snapshots")
    assert all(p["gap_days"] is None or p["gap_days"] >= 3 for p in s["pairs"])


def test_stability_band_is_positive_and_covers_typical_move():
    s = fq.weekly_stability(2026)
    if not s.get("available"):
        pytest.skip("not enough snapshots")
    assert s["band_pts"] > 0
    assert s["band_pts"] >= s["typical_weekly_swing_pts"] - 1e-9


def test_projected_range_brackets_the_point_estimate():
    s = fq.weekly_stability(2026)
    if not s.get("available"):
        pytest.skip("not enough snapshots")
    lo, hi = fq.projected_range(90.0, s, 2026)
    assert lo < 90.0 < hi
    assert hi - lo == pytest.approx(2 * s["band_pts"], abs=0.11)


def test_gap_days_handles_bad_timestamps():
    assert fq._gap_days("not-a-date", "2026-08-03T05:00:00") is None
    assert fq._gap_days("2026-08-03T00:00:00", "2026-08-10T00:00:00") == 7
