"""Tests for the bench-aware injury backfill in simulate_forecast_standings.

The static forecast backfills each simulated injury from the injured team's
OWN bench (per-team rates in `_inj_bench`), anchoring the healthy branch at
the league-average backfill rate R_bar so that
    E[team total] = C + EL*(R_team - R_bar)
per category. Covers:
  a. Uniform benches (every team's bench rates equal the league FA rates)
     reproduce the old uniform-replacement behavior bit-for-bit under the
     same seed; so does a league with no bench rates at all.
  b. The E = C + EL*(R_team - R_bar) identity on a synthetic two-team league
     with known benches: the thin-bench team's expected points drop, the
     deep-bench team's rise, and the league total is preserved.
  c. Kill switch: bench_aware=False (and the module constant) restores the
     uniform path.
  d. The mean-shift cap engages: a team's expected shift per category never
     exceeds _BENCH_SHIFT_CAP_FRAC of its projected total, and cap events
     are recorded in the metadata.
  e. _bench_side_rates unit behavior (rates, n_keep, empty-side fallback).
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

# Constant missed-fraction grid: with p_event = 1 the loss is exactly 0.5 in
# every draw, so EL = loss = 0.5 and the draws are DETERMINISTIC. That turns
# the E = C + EL*(R_team - R_bar) identity into an exact per-draw equality.
_HALF_GRID = [0.5] * 21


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


def _attach_injuries(teams, inj_by_team, mf_grid):
    grid = list(mf_grid)
    mf_mean = float(np.mean(grid))
    for tname, line in teams.items():
        entries = inj_by_team.get(tname, [])
        for e in entries:
            e["mf_mean"] = mf_mean
        line["_inj_players"] = entries
        line["_inj_repl"] = _REPL
        line["_inj_mf_q"] = {"B": grid, "P": grid}
        line["_inj_basis"] = "model"
    return teams


def _attach_bench(teams, bench_by_team):
    for tname, rates in bench_by_team.items():
        teams[tname]["_inj_bench"] = {
            "bat": dict(rates["bat"]), "pit": dict(rates["pit"]),
            "bat_source": "bench", "pit_source": "bench",
            "n_bench_bat": 2, "n_bench_pit": 2,
        }
    return teams


def _two_team_league(bench_deep, bench_thin, mf_grid=_HALF_GRID,
                     p_event=1.0):
    """Two IDENTICAL stat lines with identical injury exposure; only the
    bench rates differ, so any expectation gap is pure bench quality."""
    teams = {"Deep": _team_line(var=0.0), "Thin": _team_line(var=0.0)}
    inj = {t: [_hitter(p_event), _pitcher(p_event)] for t in teams}
    _attach_injuries(teams, inj, mf_grid)
    _attach_bench(teams, {"Deep": bench_deep, "Thin": bench_thin})
    return teams


_BENCH_DEEP = {
    "bat": {"h": 0.28, "hr": 0.03, "rbi": 0.11, "r": 0.12, "sb": 0.014},
    "pit": {"w": 0.06, "k": 1.00, "er": 0.45, "whipnum": 1.25, "sv": 0.0},
}
_BENCH_THIN = {
    "bat": {"h": 0.20, "hr": 0.01, "rbi": 0.07, "r": 0.08, "sb": 0.006},
    "pit": {"w": 0.04, "k": 0.80, "er": 0.55, "whipnum": 1.45, "sv": 0.0},
}


# ---------------------------------------------------------------------------
# a. Uniform benches reproduce the old behavior bit-for-bit
# ---------------------------------------------------------------------------

def _uniform_bench_league():
    teams = _synthetic_league(4, var=50.0)
    inj = {t: [_hitter(0.4), _pitcher(0.5)] for t in teams}
    _attach_injuries(teams, inj, mf_grid=[round(x, 4)
                                          for x in np.linspace(0.05, 0.95, 21)])
    # Every team's bench rates are EXACTLY the league FA rates.
    _attach_bench(teams, {t: _REPL for t in teams})
    return teams


def test_uniform_benches_reproduce_uniform_path_bit_for_bit():
    sim_bench, meta_bench = sf.simulate_forecast_standings(
        _uniform_bench_league(), n_draws=800, seed=42, return_draws=True,
        bench_aware=True)
    sim_unif, meta_unif = sf.simulate_forecast_standings(
        _uniform_bench_league(), n_draws=800, seed=42, return_draws=True,
        bench_aware=False)

    assert meta_bench["bench_backfill"]["enabled"] is True
    assert meta_bench["bench_backfill"]["mode"] == "bench_aware"
    assert meta_unif["bench_backfill"]["enabled"] is False
    assert meta_unif["bench_backfill"]["mode"] == "uniform_replacement"

    pd.testing.assert_frame_equal(sim_bench, sim_unif)
    for cat in ALL_CATS:
        assert np.array_equal(meta_bench["category_draws"][cat],
                              meta_unif["category_draws"][cat]), cat
    # Uniform benches also mean zero expected shift and zero point effect.
    assert meta_bench["bench_backfill"]["shift"] == {t: {} for t in
                                                     _uniform_bench_league()}
    for row in meta_bench["bench_backfill"]["effect"]:
        assert row["bench_pts_effect"] == pytest.approx(0.0)


def test_no_bench_rates_at_all_is_the_uniform_path():
    def _league():
        teams = _synthetic_league(4, var=50.0)
        inj = {t: [_hitter(0.4), _pitcher(0.5)] for t in teams}
        return _attach_injuries(teams, inj,
                                mf_grid=[round(x, 4) for x in
                                         np.linspace(0.05, 0.95, 21)])

    sim_on, meta_on = sf.simulate_forecast_standings(
        _league(), n_draws=500, seed=11, bench_aware=True)
    sim_off, _ = sf.simulate_forecast_standings(
        _league(), n_draws=500, seed=11, bench_aware=False)
    assert meta_on["bench_backfill"]["enabled"] is False
    assert meta_on["bench_backfill"]["n_teams_with_bench_rates"] == 0
    pd.testing.assert_frame_equal(sim_on, sim_off)


# ---------------------------------------------------------------------------
# b. E = C + EL*(R_team - R_bar) identity on a known two-team league
# ---------------------------------------------------------------------------

def test_mean_identity_thin_pays_deep_gains():
    teams = _two_team_league(_BENCH_DEEP, _BENCH_THIN)
    sim, meta = sf.simulate_forecast_standings(
        teams, n_draws=400, seed=3, return_draws=True,
        factor_noise=False, bench_aware=True)
    assert meta["bench_backfill"]["enabled"] is True
    draws = meta["category_draws"]

    # EL = p * mf_mean = 1.0 * 0.5; identical exposure on both teams means
    # R_bar is the simple average of the two team rates per component.
    el = 0.5
    hit, pit = _hitter(1.0), _pitcher(1.0)

    def _shift(team_rates, other_rates, comp, vol):
        r_bar = 0.5 * (team_rates[comp] + other_rates[comp])
        return el * (team_rates[comp] - r_bar) * vol

    for i, (tname, mine, other) in enumerate(
            [("Deep", _BENCH_DEEP, _BENCH_THIN),
             ("Thin", _BENCH_THIN, _BENCH_DEEP)]):
        line = teams[tname]
        exp = {
            c: line[c] + _shift(mine["bat"], other["bat"], c, hit["ab"])
            for c in ("hr", "rbi", "r", "sb")
        }
        exp.update({
            c: line[c] + _shift(mine["pit"], other["pit"], c, pit["ip"])
            for c in ("w", "k", "sv")
        })
        exp["avg"] = (line["_h"]
                      + _shift(mine["bat"], other["bat"], "h", hit["ab"])
                      ) / line["_ab"]
        exp["era"] = 9.0 * (line["_er"]
                            + _shift(mine["pit"], other["pit"], "er", pit["ip"])
                            ) / line["_ip"]
        exp["whip"] = (line["_whip_ip"]
                       + _shift(mine["pit"], other["pit"], "whipnum", pit["ip"])
                       ) / line["_ip"]
        for cat in ALL_CATS:
            col = draws[cat][:, i]
            # p_event = 1 and a constant missed fraction make every draw
            # deterministic, so the identity holds exactly per draw.
            assert np.ptp(col) == pytest.approx(0.0, abs=1e-9), (tname, cat)
            assert col[0] == pytest.approx(exp[cat], rel=1e-9), (tname, cat)

    # League totals preserved per category (deep's gain = thin's loss).
    for cat in ("hr", "rbi", "r", "sb", "w", "k", "sv"):
        tot = draws[cat][0, :].sum()
        want = teams["Deep"][cat] + teams["Thin"][cat]
        assert tot == pytest.approx(want, rel=1e-9), cat

    # Thin pays, deep gains: identical projections, so all movement in the
    # standings is bench quality.
    pts = dict(zip(sim["team"], sim["exp_pts"]))
    assert pts["Deep"] > pts["Thin"]
    effect = {r["team"]: r["bench_pts_effect"]
              for r in meta["bench_backfill"]["effect"]}
    assert effect["Deep"] > 0
    assert effect["Thin"] < 0
    # The shift table records the expected raw category shifts.
    shift = meta["bench_backfill"]["shift"]
    assert shift["Deep"]["hr"] > 0 > shift["Thin"]["hr"]
    assert shift["Deep"]["er"] < 0 < shift["Thin"]["er"]


# ---------------------------------------------------------------------------
# c. Kill switch restores the uniform path
# ---------------------------------------------------------------------------

def test_kill_switch_param_restores_uniform_path():
    teams = _two_team_league(_BENCH_DEEP, _BENCH_THIN)
    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=200, seed=3, return_draws=True,
        factor_noise=False, bench_aware=False)
    assert meta["bench_backfill"]["enabled"] is False
    assert meta["bench_backfill"]["requested"] is False
    draws = meta["category_draws"]
    # Uniform anchoring and backfill at the same league rate cancel exactly:
    # every (deterministic) draw equals the projection C for both teams.
    for i, tname in enumerate(teams):
        for cat in ALL_CATS:
            col = draws[cat][:, i]
            assert np.ptp(col) == pytest.approx(0.0, abs=1e-9)
            assert col[0] == pytest.approx(teams[tname][cat], rel=1e-9), \
                (tname, cat)


def test_kill_switch_module_constant(monkeypatch):
    monkeypatch.setattr(sf, "_SIM_BENCH_AWARE_ENABLED", False)
    teams = _two_team_league(_BENCH_DEEP, _BENCH_THIN)
    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=100, seed=3, factor_noise=False, bench_aware=True)
    assert meta["bench_backfill"]["enabled"] is False
    assert meta["bench_backfill"]["requested"] is True
    assert meta["bench_backfill"]["module_switch"] is False
    assert meta["bench_backfill"]["mode"] == "uniform_replacement"


# ---------------------------------------------------------------------------
# d. The mean-shift cap engages
# ---------------------------------------------------------------------------

def test_cap_engages_on_extreme_bench_gap():
    # A hot bench HR rate (0.06/AB) against a thin one (0.01/AB): R_bar is
    # 0.035, so the raw shift is 0.5*(0.06-0.035)*560 = 7.0 HR, above the cap
    # of 3% of a 200-HR projection (6.0 HR). The capped draw must land
    # exactly at C * (1 + cap) and the event must be recorded. (The rate is
    # kept below the injured player's own rate so the below-replacement
    # k-clamp stays out of the way; the clamp is a separate, documented
    # approximation.)
    bench_hot = {
        "bat": dict(_BENCH_DEEP["bat"], hr=0.06),
        "pit": dict(_BENCH_DEEP["pit"]),
    }
    teams = _two_team_league(bench_hot, _BENCH_THIN)
    _, meta = sf.simulate_forecast_standings(
        teams, n_draws=200, seed=3, return_draws=True,
        factor_noise=False, bench_aware=True)
    draws = meta["category_draws"]
    cap = sf._BENCH_SHIFT_CAP_FRAC

    c_hr = teams["Deep"]["hr"]
    got = draws["hr"][0, 0] - c_hr
    assert got == pytest.approx(cap * c_hr, rel=1e-9)

    events = meta["bench_backfill"]["cap_events"]
    assert any(e["team"] == "Deep" and e["component"] == "hr" for e in events)
    ev = next(e for e in events if e["team"] == "Deep" and e["component"] == "hr")
    assert abs(ev["raw_shift"]) > abs(ev["capped_shift"])
    assert ev["capped_shift"] == pytest.approx(cap * c_hr, abs=2e-3)

    # Every recorded shift respects the cap.
    for tname, comps in meta["bench_backfill"]["shift"].items():
        for comp, val in comps.items():
            totals = {**{c: teams[tname][c] for c in
                         ("hr", "rbi", "r", "sb", "w", "k", "sv")},
                      "h": teams[tname]["_h"], "er": teams[tname]["_er"],
                      "whipnum": teams[tname]["_whip_ip"]}
            assert abs(val) <= cap * totals[comp] + 1e-6, (tname, comp)


# ---------------------------------------------------------------------------
# e. _bench_side_rates unit behavior
# ---------------------------------------------------------------------------

def test_bench_side_rates_batting():
    bench = [
        {"h": 50.0, "hr": 5.0, "rbi": 20.0, "r": 25.0, "sb": 2.0, "ab": 200.0},
        {"h": 30.0, "hr": 3.0, "rbi": 12.0, "r": 15.0, "sb": 1.0, "ab": 100.0},
    ]
    rates = sf._bench_side_rates(bench, "batting", n_keep=5)
    assert rates["h"] == pytest.approx(80.0 / 300.0, abs=1e-5)
    assert rates["hr"] == pytest.approx(8.0 / 300.0, abs=1e-5)
    assert set(rates) == {"h", "hr", "rbi", "r", "sb"}


def test_bench_side_rates_pitching_and_sv_zero():
    bench = [
        {"w": 4.0, "k": 60.0, "er": 30.0, "whip": 1.30, "ip": 60.0, "sv": 12.0},
    ]
    rates = sf._bench_side_rates(bench, "pitching", n_keep=5)
    assert rates["k"] == pytest.approx(1.0, abs=1e-5)
    assert rates["er"] == pytest.approx(0.5, abs=1e-5)
    assert rates["whipnum"] == pytest.approx(1.30, abs=1e-5)
    # Saves never transfer to a replacement, bench or wire.
    assert rates["sv"] == 0.0


def test_bench_side_rates_empty_or_zero_volume_is_none():
    assert sf._bench_side_rates([], "batting", n_keep=5) is None
    assert sf._bench_side_rates([{"h": 10.0, "ab": 0.0}], "batting", 5) is None
    assert sf._bench_side_rates([], "pitching", n_keep=5) is None


def test_bench_side_rates_respects_n_keep():
    bench = [
        {"h": 60.0, "hr": 6.0, "rbi": 24.0, "r": 30.0, "sb": 3.0, "ab": 200.0},
        {"h": 10.0, "hr": 0.0, "rbi": 2.0, "r": 3.0, "sb": 0.0, "ab": 100.0},
    ]
    rates = sf._bench_side_rates(bench, "batting", n_keep=1)
    assert rates["h"] == pytest.approx(0.30, abs=1e-5)
