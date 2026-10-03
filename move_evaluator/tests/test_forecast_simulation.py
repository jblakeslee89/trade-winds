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

League-offense factor (correlated run-environment shock):
  f. factor_noise=False reproduces the pre-factor simulation exactly
     (golden values captured before the factor was added).
  g. Means are preserved with the factor on (E[f] = 0, linear scaling).
  h. An all-hitting team and an all-pitching team show negatively correlated
     point outcomes across draws; homogeneous exposure cancels in ranks.
  i. The exposure report signs match the roster tilts.
  j. sigma_f shrinks with the elapsed season fraction, down to the floor.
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
    # passes through combine_actual_and_ros, so nothing perturbs. Banked
    # stats are expressed twice: zero _var_* (no independent noise) and zero
    # _ros_* (immune to the league-offense factor; without the keys a line
    # counts as fully unbanked and the factor would scale it).
    for key in _VAR_KEYS:
        teams["Team 2"][key] = 0.0
    for key in ("hr", "rbi", "r", "sb", "w", "k", "sv",
                "h", "er", "whipnum"):
        teams["Team 2"][f"_ros_{key}"] = 0.0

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


# ---------------------------------------------------------------------------
# f. Factor off reproduces the pre-factor simulation exactly
# ---------------------------------------------------------------------------

# Full summary of simulate_forecast_standings(_synthetic_league(4, var=50.0),
# n_draws=500, seed=42), captured on the code BEFORE the league-offense
# factor existed. factor_noise=False must reproduce it bit-for-bit (the
# factor draw consumes rng only when enabled, after all other draws).
_GOLDEN_PRE_FACTOR = [
    {"team": "Team 4", "det_rank": 1, "exp_pts": 38.5, "p10_pts": 37.0,
     "p90_pts": 40.0, "p_first": 1.0, "p_top3": 1.0, "p_bottom3": 0.0,
     "mean_rank": 1.0},
    {"team": "Team 3", "det_rank": 2, "exp_pts": 29.7, "p10_pts": 28.0,
     "p90_pts": 32.0, "p_first": 0.0, "p_top3": 1.0, "p_bottom3": 1.0,
     "mean_rank": 2.0},
    {"team": "Team 2", "det_rank": 3, "exp_pts": 20.5, "p10_pts": 19.0,
     "p90_pts": 23.0, "p_first": 0.0, "p_top3": 1.0, "p_bottom3": 1.0,
     "mean_rank": 3.0},
    {"team": "Team 1", "det_rank": 4, "exp_pts": 11.3, "p10_pts": 10.0,
     "p90_pts": 13.0, "p_first": 0.0, "p_top3": 0.0, "p_bottom3": 1.0,
     "mean_rank": 4.0},
]


def test_factor_off_reproduces_pre_factor_golden():
    teams = _synthetic_league(4, var=50.0)
    # band_inflation=1.0 reports the raw simulated band, as the golden did;
    # the *_raw columns were added later and duplicate it at k=1.
    sim, meta = sf.simulate_forecast_standings(
        teams, n_draws=500, seed=42, factor_noise=False, band_inflation=1.0)
    assert (sim["p10_pts"] == sim["p10_pts_raw"]).all()
    assert (sim["p90_pts"] == sim["p90_pts_raw"]).all()
    golden = pd.DataFrame(_GOLDEN_PRE_FACTOR)
    pd.testing.assert_frame_equal(
        sim.drop(columns=["p10_pts_raw", "p90_pts_raw"]), golden, check_dtype=False)
    assert meta["factor_noise"]["enabled"] is False
    assert meta["factor_noise"]["requested"] is False


# ---------------------------------------------------------------------------
# g. Means preserved with the factor on
# ---------------------------------------------------------------------------

def _tilted_league():
    """Four teams: one all-hitting, one all-pitching, two fully banked.

    Every team is placed within one factor-SD of its neighbors in the
    factor-elastic categories so a run-environment shock flips ranks, all
    _var_* are zero so the shared factor is the ONLY randomness, and the
    `_ros_*` diagnostics encode the tilts (missing _ros_* would default to
    a fully unbanked season).
    """
    bat_ros = {"hr", "rbi", "r", "sb", "h"}
    pit_ros = {"w", "k", "sv", "er", "whipnum"}
    all_ros = bat_ros | pit_ros

    def _with_ros(line, ros_keys):
        comp = {"hr": line["hr"], "rbi": line["rbi"], "r": line["r"],
                "sb": line["sb"], "h": line["_h"], "w": line["w"],
                "k": line["k"], "sv": line["sv"], "er": line["_er"],
                "whipnum": line["_whip_ip"]}
        for k in all_ros:
            line[f"_ros_{k}"] = comp[k] if k in ros_keys else 0.0
        return line

    return {
        "Bats":  _with_ros(_team_line(hr=200.0, r=840.0, rbi=800.0, h=1560.0,
                                      er=549.0, whip_ip=1625.0), bat_ros),
        "Arms":  _with_ros(_team_line(hr=195.0, r=830.0, rbi=790.0, h=1551.0,
                                      er=539.0, whip_ip=1612.0), pit_ros),
        "Wall1": _with_ros(_team_line(hr=205.0, r=855.0, rbi=815.0, h=1569.0,
                                      er=544.0, whip_ip=1618.0), set()),
        "Wall2": _with_ros(_team_line(hr=198.0, r=825.0, rbi=785.0, h=1554.0,
                                      er=554.0, whip_ip=1632.0), set()),
    }


def test_factor_preserves_means():
    # Substantial variance AND heterogeneous ROS shares, so the factor is
    # live; the category-draw means must still match the projected means.
    teams = _synthetic_league(4, var=200.0)
    for i, line in enumerate(teams.values()):
        share = 0.25 * (i + 1)   # heterogeneous banked fractions
        for k in ("hr", "rbi", "r", "sb", "w", "k", "sv"):
            line[f"_ros_{k}"] = line[k] * share
        line["_ros_h"] = line["_h"] * share
        line["_ros_er"] = line["_er"] * share
        line["_ros_whipnum"] = line["_whip_ip"] * share

    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=8000, seed=17, return_draws=True, factor_noise=True)
    assert meta["factor_noise"]["enabled"] is True
    draws = meta["category_draws"]
    for i, (t, line) in enumerate(teams.items()):
        for cat in ALL_CATS:
            got = float(np.nanmean(draws[cat][:, i]))
            assert got == pytest.approx(line[cat], rel=0.02), \
                f"{t} {cat}: draw mean {got} vs projection {line[cat]}"


# ---------------------------------------------------------------------------
# h. Hitting-tilted vs pitching-tilted teams anti-correlate under the factor
# ---------------------------------------------------------------------------

def test_hitting_and_pitching_tilts_anticorrelate():
    teams = _tilted_league()
    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=2000, seed=9, return_draws=True, factor_noise=True)
    total = meta["total_points_draws"]
    names = list(teams.keys())
    pts_bats = total[:, names.index("Bats")]
    pts_arms = total[:, names.index("Arms")]

    # The factor actually moves both tilted teams...
    assert np.ptp(pts_bats) > 0
    assert np.ptp(pts_arms) > 0
    # ...in opposite directions (shared f is the only noise source here).
    corr = float(np.corrcoef(pts_bats, pts_arms)[0, 1])
    assert corr < -0.5, f"expected strong anti-correlation, got {corr}"

    # Kill switch: with the factor off there is no randomness left at all.
    _, meta_off = sf.simulate_forecast_standings(
        teams, n_draws=200, seed=9, return_draws=True, factor_noise=False)
    total_off = meta_off["total_points_draws"]
    assert np.ptp(total_off, axis=0).max() == pytest.approx(0.0)


def test_homogeneous_exposure_cancels_in_ranks():
    # No _ros_* keys: every team is fully unbanked, so the factor scales all
    # teams identically within each category and ranks never move. exp_pts
    # must match the factor-off run and the exposure report must be all zero.
    teams = _synthetic_league(4, var=0.0)
    sim_on, meta_on = sf.simulate_forecast_standings(
        teams, n_draws=300, seed=4, factor_noise=True)
    sim_off, _ = sf.simulate_forecast_standings(
        teams, n_draws=300, seed=4, factor_noise=False)
    pd.testing.assert_frame_equal(sim_on, sim_off)
    for row in meta_on["factor_noise"]["exposure"]:
        assert row["offense_beta_pts"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# i. Exposure report signs match the roster tilts
# ---------------------------------------------------------------------------

def test_exposure_report_signs():
    teams = _tilted_league()
    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=100, seed=2, factor_noise=True)
    exposure = {row["team"]: row["offense_beta_pts"]
                for row in meta["factor_noise"]["exposure"]}
    assert set(exposure) == set(teams)
    assert exposure["Bats"] > 0, "all-hitting team must gain from a surge"
    assert exposure["Arms"] < 0, "all-pitching team must lose from a surge"
    # The report is sorted hitting-tilted first.
    vals = [row["offense_beta_pts"] for row in meta["factor_noise"]["exposure"]]
    assert vals == sorted(vals, reverse=True)


# ---------------------------------------------------------------------------
# j. sigma_f shrinks with the elapsed season fraction
# ---------------------------------------------------------------------------

def test_sigma_shrinks_with_season_fraction():
    def _sigma_at(frac):
        teams = _synthetic_league(4, var=0.0)
        if frac is not None:
            for line in teams.values():
                line["_elapsed_frac"] = frac
        _, meta = sf.simulate_forecast_standings(teams, n_draws=10, seed=1)
        return meta["factor_noise"]["sigma_f"]

    assert _sigma_at(None) == pytest.approx(sf._SIM_FACTOR_BASE_SIGMA)
    assert _sigma_at(0.0) == pytest.approx(sf._SIM_FACTOR_BASE_SIGMA)
    assert _sigma_at(0.5) == pytest.approx(0.5 * sf._SIM_FACTOR_BASE_SIGMA)
    # Late season hits the floor rather than shrinking to zero.
    assert _sigma_at(0.95) == pytest.approx(sf._SIM_FACTOR_SIGMA_FLOOR)
    assert _sigma_at(1.0) == pytest.approx(sf._SIM_FACTOR_SIGMA_FLOOR)


def test_combine_actual_and_ros_writes_ros_shares():
    ros = {"Team A": _team_line()}
    actual = {"Team A": {
        "hr": 100.0, "rbi": 400.0, "r": 420.0, "sb": 60.0, "avg": 0.260,
        "w": 40.0, "k": 600.0, "sv": 30.0, "era": 3.80, "whip": 1.25,
    }}
    combined = sf.combine_actual_and_ros(actual, ros, elapsed_fraction=0.5)
    line = combined["Team A"]
    assert line["_elapsed_frac"] == pytest.approx(0.5)
    for k in ("hr", "rbi", "r", "sb", "w", "k", "sv"):
        assert line[f"_ros_{k}"] == pytest.approx(ros["Team A"][k])
        # Banked share is what the actuals contributed.
        assert line[k] == pytest.approx(actual["Team A"][k] + ros["Team A"][k])
    assert line["_ros_h"] == pytest.approx(ros["Team A"]["_h"])
    assert line["_ros_er"] == pytest.approx(ros["Team A"]["_er"])
    assert line["_ros_whipnum"] == pytest.approx(ros["Team A"]["_whip_ip"])
