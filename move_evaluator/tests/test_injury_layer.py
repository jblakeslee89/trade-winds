"""Tests for the injury-aware layer of the Monte Carlo standings simulation.

Covers:
  a. Mean anchoring: with the injury layer on and UNIFORM benches (no
     per-team bench rates, so every team backfills at the same league
     replacement rate), expected team-category totals across draws match the
     deterministic forecast within 0.5%. With heterogeneous benches the
     expectation is E = C + EL*(R_team - R_bar) instead; that identity is
     covered in test_bench_backfill.py.
  b. Shape change: the injury layer widens the p10-p90 total-points band and
     skews the distribution left for a team with high-risk stars.
  c. Certain injury: a player with p_event = 1 and missed fraction 1
     contributes exactly the replacement backfill in every draw.
  d. Determinism under seed with the injury layer active.
  e. Probability-model sanity: calibration deciles are monotone-ish and
     il_probability outputs live in [0.02, 0.90].
  f. Deterministic reproduction: zero noise AND injuries disabled reproduces
     the deterministic ranks even when injury inputs are present.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import season_forecast as sf              # noqa: E402


ALL_CATS = sf.BATTING_CATS + sf.PITCHING_CATS

_VAR_KEYS = ("_var_hr", "_var_rbi", "_var_r", "_var_sb", "_var_h",
             "_var_w", "_var_k", "_var_sv", "_var_er", "_var_whipnum",
             "_var_ip")

_REPL = {
    "bat": {"h": 0.24, "hr": 0.02, "rbi": 0.09, "r": 0.10, "sb": 0.01},
    "pit": {"w": 0.05, "k": 0.90, "er": 0.50, "whipnum": 1.35, "sv": 0.0},
}

_MF_GRID = [round(x, 4) for x in np.linspace(0.05, 0.95, 21)]


def _team_line(ab=6000.0, ip=1300.0, h=1560.0, er=549.0, whip_ip=1625.0,
               hr=200.0, rbi=800.0, r=850.0, sb=120.0,
               w=80.0, k=1200.0, sv=60.0, var=0.0):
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
    teams = {}
    for i in range(n):
        teams[f"Team {i + 1}"] = _team_line(
            h=1500.0 + 30 * i, er=620.0 - 20 * i, whip_ip=1690.0 - 25 * i,
            hr=180.0 + 10 * i, rbi=750.0 + 20 * i, r=800.0 + 20 * i,
            sb=100.0 + 10 * i, w=70.0 + 4 * i, k=1100.0 + 40 * i,
            sv=40.0 + 8 * i, var=var,
        )
    return teams


def _hitter(p, hr=35.0, rbi=100.0, r=95.0, sb=15.0, h=160.0, ab=560.0,
            mf_mean=0.5, grp="B"):
    return {"p": p, "grp": grp, "mf_mean": mf_mean, "side": "bat",
            "hr": hr, "rbi": rbi, "r": r, "sb": sb, "h": h, "ab": ab}


def _pitcher(p, w=12.0, k=200.0, sv=0.0, er=70.0, whipnum=216.0, ip=180.0,
             mf_mean=0.5, grp="P"):
    return {"p": p, "grp": grp, "mf_mean": mf_mean, "side": "pit",
            "w": w, "k": k, "sv": sv, "er": er, "whipnum": whipnum, "ip": ip}


def _attach_injuries(teams, inj_by_team, mf_grid=None):
    grid = list(mf_grid) if mf_grid is not None else list(_MF_GRID)
    mf_mean = float(np.mean(grid))
    for tname, line in teams.items():
        entries = inj_by_team.get(tname, [])
        for e in entries:
            e["mf_mean"] = mf_mean
        line["_inj_players"] = entries
        line["_inj_repl"] = _REPL
        line["_inj_mf_q"] = {"B": grid, "P": grid, "C": grid}
        line["_inj_basis"] = "model"
    return teams


# ---------------------------------------------------------------------------
# a. Mean anchoring (uniform benches)
# ---------------------------------------------------------------------------

def test_mean_anchoring_matches_deterministic_when_benches_uniform():
    # No _inj_bench on any line: every team falls back to the same league
    # replacement rate (uniform benches), so E[category total] = C exactly.
    # Heterogeneous benches shift the means by design; see
    # test_bench_backfill.py for the E = C + EL*(R_team - R_bar) identity.
    teams = _synthetic_league(4, var=0.0)   # zero projection noise isolates injuries
    inj = {
        t: [_hitter(0.35), _hitter(0.20, hr=20.0, rbi=70.0, r=60.0, sb=25.0,
                                   h=140.0, ab=520.0),
            _pitcher(0.45)]
        for t in teams
    }
    _attach_injuries(teams, inj)

    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=6000, seed=17, return_draws=True)
    assert meta["injury_model"]["enabled"] is True
    assert meta["bench_backfill"]["enabled"] is False
    assert meta["bench_backfill"]["mode"] == "uniform_replacement"
    draws = meta["category_draws"]

    for i, (tname, line) in enumerate(teams.items()):
        for cat in ALL_CATS:
            det = float(line[cat])
            sim_mean = float(np.nanmean(draws[cat][:, i]))
            assert sim_mean == pytest.approx(det, rel=0.005), \
                f"{tname} {cat}: sim mean {sim_mean} vs deterministic {det}"


# ---------------------------------------------------------------------------
# b. Wider band + left skew for a team with high-risk stars
# ---------------------------------------------------------------------------

def test_injury_layer_widens_band_and_skews_left():
    def _league():
        teams = _synthetic_league(4, var=60.0)
        # Team 3 (mid-pack) carries three fragile stars with heavy downside.
        heavy_grid = [round(x, 4) for x in np.linspace(0.3, 1.0, 21)]
        inj = {"Team 3": [
            _hitter(0.5, hr=45.0, rbi=120.0, r=110.0, sb=30.0, h=175.0, ab=580.0),
            _hitter(0.5, hr=40.0, rbi=110.0, r=100.0, sb=20.0, h=165.0, ab=560.0),
            _pitcher(0.5, w=16.0, k=230.0, er=60.0, whipnum=200.0, ip=190.0),
        ]}
        _attach_injuries(teams, inj, mf_grid=heavy_grid)
        return teams

    idx = 2   # Team 3
    _, meta_on = sf.simulate_forecast_standings(
        _league(), n_draws=4000, seed=23, return_draws=True, injuries=True)
    _, meta_off = sf.simulate_forecast_standings(
        _league(), n_draws=4000, seed=23, return_draws=True, injuries=False)

    pts_on  = meta_on["total_points_draws"][:, idx]
    pts_off = meta_off["total_points_draws"][:, idx]

    band_on  = np.percentile(pts_on, 90) - np.percentile(pts_on, 10)
    band_off = np.percentile(pts_off, 90) - np.percentile(pts_off, 10)
    assert band_on > band_off, (band_on, band_off)

    # Task-level check: p50 - p10 > p90 - p50 for the high-risk team.
    p10, p50, p90 = np.percentile(pts_on, [10, 50, 90])
    assert (p50 - p10) > (p90 - p50), "high-risk team should have a longer left tail"

    # Roto points are integers, so decile gaps tie easily; the third moment
    # separates the shapes cleanly: injuries push skewness clearly negative.
    from scipy.stats import skew
    assert skew(pts_on) < skew(pts_off) - 0.05, (skew(pts_on), skew(pts_off))


# ---------------------------------------------------------------------------
# c. Certain injury -> exact replacement backfill in every draw
# ---------------------------------------------------------------------------

def test_certain_injury_contributes_exact_replacement_backfill():
    teams = _synthetic_league(2, var=0.0)
    star_h = _hitter(1.0, hr=40.0, rbi=100.0, r=90.0, sb=20.0, h=150.0, ab=550.0)
    star_p = _pitcher(1.0, w=12.0, k=200.0, sv=8.0, er=70.0, whipnum=216.0, ip=180.0)
    ones = [1.0] * 21
    _attach_injuries(teams, {"Team 1": [star_h, star_p]}, mf_grid=ones)

    line = teams["Team 1"]
    # factor_noise off: this test isolates the injury layer, and the
    # league-offense factor would otherwise perturb the (fully unbanked)
    # synthetic lines and break the constant-draws assertion.
    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=400, seed=5, return_draws=True, factor_noise=False)
    draws = meta["category_draws"]

    rb, rp = _REPL["bat"], _REPL["pit"]
    expected = {
        "hr":  line["hr"]  - star_h["hr"]  + rb["hr"]  * star_h["ab"],
        "rbi": line["rbi"] - star_h["rbi"] + rb["rbi"] * star_h["ab"],
        "r":   line["r"]   - star_h["r"]   + rb["r"]   * star_h["ab"],
        "sb":  line["sb"]  - star_h["sb"]  + rb["sb"]  * star_h["ab"],
        "w":   line["w"]   - star_p["w"]   + rp["w"]   * star_p["ip"],
        "k":   line["k"]   - star_p["k"]   + rp["k"]   * star_p["ip"],
        "sv":  line["sv"]  - star_p["sv"]  + rp["sv"]  * star_p["ip"],
        "avg": (line["_h"] - star_h["h"] + rb["h"] * star_h["ab"]) / line["_ab"],
        "era": 9.0 * (line["_er"] - star_p["er"] + rp["er"] * star_p["ip"]) / line["_ip"],
        "whip": (line["_whip_ip"] - star_p["whipnum"]
                 + rp["whipnum"] * star_p["ip"]) / line["_ip"],
    }
    for cat, want in expected.items():
        col = draws[cat][:, 0]
        assert np.ptp(col) == pytest.approx(0.0, abs=1e-9), f"{cat} varied"
        assert col[0] == pytest.approx(want, rel=1e-9), f"{cat}: {col[0]} != {want}"

    # The uninjured team is untouched (zero noise, no injuries).
    for cat in ALL_CATS:
        col = draws[cat][:, 1]
        assert np.ptp(col) == pytest.approx(0.0, abs=1e-9)
        assert col[0] == pytest.approx(teams["Team 2"][cat], rel=1e-9)


# ---------------------------------------------------------------------------
# d. Determinism under seed
# ---------------------------------------------------------------------------

def test_seed_determinism_with_injuries():
    def _league():
        teams = _synthetic_league(4, var=50.0)
        inj = {t: [_hitter(0.3), _pitcher(0.4)] for t in teams}
        return _attach_injuries(teams, inj)

    sim1, _ = sf.simulate_forecast_standings(_league(), n_draws=500, seed=42)
    sim2, _ = sf.simulate_forecast_standings(_league(), n_draws=500, seed=42)
    pd.testing.assert_frame_equal(sim1, sim2)

    sim3, _ = sf.simulate_forecast_standings(_league(), n_draws=500, seed=43)
    assert not sim1[["exp_pts", "p_first", "p_top3"]].equals(
        sim3[["exp_pts", "p_first", "p_top3"]])


# ---------------------------------------------------------------------------
# e. Probability-model sanity (real-outcome artifact)
# ---------------------------------------------------------------------------

def test_il_probability_sane_and_calibrated():
    import il_panel
    art = il_panel.load_artifact()
    if art is None:
        pytest.skip("IL event model artifact not trained on this machine")

    from injury_model import il_probability

    profiles = [
        ("Bobby Witt Jr.",   "batting",  0.48),
        ("Aaron Judge",      "batting",  0.48),
        ("Jacob deGrom",     "pitching", 0.48),
        ("Salvador Perez",   "batting",  1.00),
        ("Totally Unknown Player", "batting", 0.10),
        ("Totally Unknown Player", "pitching", 1.00),
    ]
    for name, side, w in profiles:
        r = il_probability(name, side=side, window_fraction=w)
        assert 0.02 <= r["p_event_ros"] <= 0.90, (name, r["p_event_ros"])
        q = r["missed_frac_dist"]["quantiles"]
        assert len(q) >= 2 and all(0.0 <= x <= 1.0 for x in q)
        assert q == sorted(q)
        assert r["basis"] in ("model", "bucket_rates")

    # A longer window can never lower the probability.
    lo = il_probability("Aaron Judge", side="batting", window_fraction=0.2)
    hi = il_probability("Aaron Judge", side="batting", window_fraction=1.0)
    assert hi["p_event_ros"] >= lo["p_event_ros"]

    # Calibration deciles are monotone-ish: observed rate clearly rises from
    # the bottom third to the top third, and pred/obs track each other.
    calib = art["cv"]["calibration"]
    obs = [c["obs"] for c in calib]
    pred = [c["pred"] for c in calib]
    third = max(len(obs) // 3, 1)
    assert np.mean(obs[-third:]) > np.mean(obs[:third])
    assert np.corrcoef(pred, obs)[0, 1] > 0.6


# ---------------------------------------------------------------------------
# f. Zero noise + injuries off reproduces the deterministic ranks
# ---------------------------------------------------------------------------

def test_zero_noise_injuries_off_reproduces_deterministic():
    teams = _synthetic_league(4, var=0.0)
    inj = {t: [_hitter(0.5), _pitcher(0.5)] for t in teams}
    _attach_injuries(teams, inj)

    denoms = {c: 1.0 for c in ALL_CATS}
    det = sf.compute_forecast_standings(teams, denoms)
    sim, meta = sf.simulate_forecast_standings(
        teams, n_draws=200, seed=7, injuries=False)

    assert meta["injury_model"]["enabled"] is False
    assert meta["injury_model"]["requested"] is False

    det_rank_by_team = dict(zip(det["team"], det["proj_rank"]))
    for _, row in sim.iterrows():
        assert row["det_rank"] == det_rank_by_team[row["team"]]
        assert row["mean_rank"] == pytest.approx(row["det_rank"])
        assert row["p_first"] == (1.0 if row["det_rank"] == 1 else 0.0)
        assert row["p10_pts"] == row["p90_pts"] == row["exp_pts"]
