"""Tests for the Monte Carlo standings simulation (simulate_forecast_standings).

Covers:
  a. Zero-noise simulation reproduces the deterministic ranks exactly
     (P(rank = deterministic rank) = 1 for every team).
  b. Two teams with equal means and symmetric noise each win ~50% of draws.
  c. Seed reproducibility: same seed identical, different seed differs.
  d. Banked portion not perturbed: a team whose ROS share is zero (all _var_*
     diagnostics zero) has constant category totals across draws.
  e. Per-draw qualifying-minimums voiding: when the simulated league IP
     straddles the 900 IP Midgets' Rule threshold, ERA/WHIP points are voided
     in some draws and counted in others (and the expected point pool shrinks
     by exactly the voided share).
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import season_forecast as sf              # noqa: E402


ALL_CATS = sf.BATTING_CATS + sf.PITCHING_CATS
DENOMS = {c: 1.0 for c in ALL_CATS}

_VAR_KEYS = ("_var_hr", "_var_rbi", "_var_r", "_var_sb", "_var_h",
             "_var_w", "_var_k", "_var_sv", "_var_er", "_var_whipnum",
             "_var_ip")


def _team_line(ab=6000.0, ip=1300.0, h=1560.0, er=549.0, whip_ip=1625.0,
               hr=200.0, rbi=800.0, r=850.0, sb=120.0,
               w=80.0, k=1200.0, sv=60.0, var=0.0):
    """A team stat line with exactly consistent rate components."""
    line = {
        "hr": hr, "rbi": rbi, "r": r, "sb": sb, "avg": h / ab,
        "w": w, "k": k, "sv": sv,
        "era": 9.0 * er / ip, "whip": whip_ip / ip,
        "_ab": ab, "_ip": ip, "_h": h, "_er": er, "_whip_ip": whip_ip,
    }
    for key in _VAR_KEYS:
        line[key] = var
    return line


def _synthetic_league(n=4, var=0.0):
    """n teams with staggered stats so every category ranks cleanly."""
    teams = {}
    for i in range(n):
        teams[f"Team {i + 1}"] = _team_line(
            h=1500.0 + 30 * i, er=620.0 - 20 * i, whip_ip=1690.0 - 25 * i,
            hr=180.0 + 10 * i, rbi=750.0 + 20 * i, r=800.0 + 20 * i,
            sb=100.0 + 10 * i, w=70.0 + 4 * i, k=1100.0 + 40 * i,
            sv=40.0 + 8 * i, var=var,
        )
    return teams


# ---------------------------------------------------------------------------
# a. Zero noise reproduces the deterministic ranks exactly
# ---------------------------------------------------------------------------

def test_zero_noise_reproduces_deterministic_ranks():
    teams = _synthetic_league(4, var=0.0)
    det = sf.compute_forecast_standings(teams, DENOMS)
    sim, meta = sf.simulate_forecast_standings(teams, n_draws=200, seed=7)

    det_rank_by_team = dict(zip(det["team"], det["proj_rank"]))
    for _, row in sim.iterrows():
        assert row["det_rank"] == det_rank_by_team[row["team"]]
        # Every draw lands on the deterministic rank.
        assert row["mean_rank"] == pytest.approx(row["det_rank"])
        assert row["p_first"] == (1.0 if row["det_rank"] == 1 else 0.0)
        assert row["p_top3"] == (1.0 if row["det_rank"] <= 3 else 0.0)
        assert row["p_bottom3"] == (1.0 if row["det_rank"] >= 2 else 0.0)
        # Point totals are constant across draws.
        assert row["p10_pts"] == row["p90_pts"] == row["exp_pts"]

    # Expected totals match the deterministic point totals per team.
    det_pts_by_team = dict(zip(det["team"], det["total_points"]))
    for _, row in sim.iterrows():
        assert row["exp_pts"] == pytest.approx(det_pts_by_team[row["team"]])


# ---------------------------------------------------------------------------
# b. Equal means + symmetric noise -> ~50/50 finish odds
# ---------------------------------------------------------------------------

def test_symmetric_noise_splits_evenly():
    a = _team_line(var=0.0)
    b = _team_line(var=0.0)
    a["_var_hr"] = b["_var_hr"] = 100.0   # identical symmetric HR noise
    teams = {"A": a, "B": b}

    sim, _ = sf.simulate_forecast_standings(teams, n_draws=4000, seed=3)
    p_first = dict(zip(sim["team"], sim["p_first"]))
    assert p_first["A"] == pytest.approx(0.5, abs=0.04)
    assert p_first["B"] == pytest.approx(0.5, abs=0.04)
    assert p_first["A"] + p_first["B"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# c. Seed reproducibility
# ---------------------------------------------------------------------------

def test_seed_reproducibility():
    teams = _synthetic_league(4, var=50.0)
    sim1, _ = sf.simulate_forecast_standings(teams, n_draws=500, seed=42)
    sim2, _ = sf.simulate_forecast_standings(teams, n_draws=500, seed=42)
    pd.testing.assert_frame_equal(sim1, sim2)

    sim3, _ = sf.simulate_forecast_standings(teams, n_draws=500, seed=43)
    assert not sim1[["exp_pts", "p_first", "p_top3"]].equals(
        sim3[["exp_pts", "p_first", "p_top3"]]
    )


# ---------------------------------------------------------------------------
# d. Banked portion not perturbed (ytd+ros with zero ROS share)
# ---------------------------------------------------------------------------

def test_zero_ros_share_team_is_constant_across_draws():
    teams = _synthetic_league(4, var=200.0)
    # Team 2's season is fully banked: zero ROS share means zero variance
    # passes through combine_actual_and_ros, so nothing perturbs.
    for key in _VAR_KEYS:
        teams["Team 2"][key] = 0.0

    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=300, seed=11, return_draws=True
    )
    draws = meta["category_draws"]
    idx = list(teams.keys()).index("Team 2")
    noisy_idx = list(teams.keys()).index("Team 3")

    for cat in ALL_CATS:
        col = draws[cat][:, idx]
        assert np.ptp(col) == pytest.approx(0.0), f"{cat} varied for banked team"
        assert col[0] == pytest.approx(teams["Team 2"][cat], rel=1e-9)
    # Sanity: a team with variance actually varies.
    assert np.ptp(draws["hr"][:, noisy_idx]) > 0


# ---------------------------------------------------------------------------
# e. Per-draw qualifying-minimums voiding (Midgets' Rule)
# ---------------------------------------------------------------------------

def _ip_league(mean_ip, ip_var):
    """4 teams whose league IP is centered near the 900 IP threshold."""
    teams = _synthetic_league(4, var=0.0)
    for line in teams.values():
        line["_ip"] = mean_ip
        # Keep the rate components consistent with the shrunk IP.
        line["_er"] = line["era"] * mean_ip / 9.0
        line["_whip_ip"] = line["whip"] * mean_ip
        line["_var_ip"] = ip_var
    return teams


def test_per_draw_voiding_straddles_threshold():
    # League IP ~ Normal(904, sd 18): draws land on both sides of 900.
    teams = _ip_league(mean_ip=226.0, ip_var=81.0)
    sim, meta = sf.simulate_forecast_standings(teams, n_draws=2000, seed=5)

    p_void = meta["p_void_era_whip"]
    assert 0.05 < p_void < 0.95

    # In voided draws ERA and WHIP award nothing, so the expected league
    # point pool is 10 conserved categories minus the voided share of 2.
    n = len(teams)
    conserved = n * (n + 1) / 2
    expected_pool = conserved * (10.0 - 2.0 * p_void)
    assert sim["exp_pts"].sum() == pytest.approx(expected_pool, rel=0.02)


def test_voiding_always_and_never():
    # League IP far below 900 with negligible noise: voids in every draw.
    always = _ip_league(mean_ip=200.0, ip_var=1.0)
    sim_a, meta_a = sf.simulate_forecast_standings(always, n_draws=300, seed=5)
    assert meta_a["p_void_era_whip"] == 1.0
    n = len(always)
    conserved = n * (n + 1) / 2
    assert sim_a["exp_pts"].sum() == pytest.approx(8 * conserved)

    # League IP comfortably above 900: never voids.
    never = _ip_league(mean_ip=1300.0, ip_var=81.0)
    _, meta_n = sf.simulate_forecast_standings(never, n_draws=300, seed=5)
    assert meta_n["p_void_era_whip"] == 0.0


def test_avg_voiding_constant_across_draws():
    teams = _synthetic_league(4, var=0.0)
    for line in teams.values():
        line["_ab"] = 1000.0    # league 4000 < 4200: REHAB Rule voids AVG
    sim, meta = sf.simulate_forecast_standings(teams, n_draws=200, seed=5)
    assert meta["p_void_avg"] == 1.0
    n = len(teams)
    conserved = n * (n + 1) / 2
    assert sim["exp_pts"].sum() == pytest.approx(9 * conserved)
