"""Tests for the projection-weight calibration loop.

Covers:
  1. projections._active_weights falls back to BLEND_WEIGHTS when no
     calibration file exists (data/calibration/ empty or absent).
  2. When a weights_{year}.json file exists, the full-season blend actually
     uses the calibrated weights (the weighted mean shifts accordingly).
  3. calibrate_weights.compute_optimal_weights normalizes each stat's MAE
     by its SGP denominator, so a standings-costly AVG miss outranks an
     equally raw-large but standings-cheap K miss.
  4. Rate-stat errors are weighted by playing time (a low-IP reliever's
     ERA miss counts less than a high-IP starter's).
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import calibrate_weights  # noqa: E402
import projections  # noqa: E402


# ---------------------------------------------------------------------------
# Synthetic full-season batting systems (same shape as test_blend_renorm)
# ---------------------------------------------------------------------------

def _bat_df(pa, hr, avg):
    return pd.DataFrame(
        {
            "player_id": ["1"],
            "player_name": ["Toy Player"],
            "team": ["NYY"],
            "pa": pa,
            "hr": hr,
            "avg": avg,
        }
    )


BAT_SYSTEMS = {
    "atc":     _bat_df(pa=[600], hr=[30], avg=[0.300]),
    "steamer": _bat_df(pa=[600], hr=[20], avg=[0.280]),
    "zips":    _bat_df(pa=[600], hr=[40], avg=[0.250]),
}


@pytest.fixture
def toy_batting(monkeypatch):
    monkeypatch.setattr(
        projections, "load_batting_projections",
        lambda system: BAT_SYSTEMS.get(system, pd.DataFrame()).copy(),
    )


# ---------------------------------------------------------------------------
# (a) No calibration file -> defaults
# ---------------------------------------------------------------------------

def test_active_weights_defaults_without_calibration_file(monkeypatch, tmp_path):
    monkeypatch.setattr(projections, "_CALIBRATION_DIR", tmp_path / "calibration")
    weights = projections._active_weights(["atc", "steamer", "zips"])
    assert weights == pytest.approx(projections.BLEND_WEIGHTS)


def test_active_weights_redistribution_unchanged_without_file(monkeypatch, tmp_path):
    monkeypatch.setattr(projections, "_CALIBRATION_DIR", tmp_path / "calibration")
    weights = projections._active_weights(["atc", "steamer"])
    # zips's 0.20 redistributed proportionally: 0.45/0.80 and 0.35/0.80
    assert weights["atc"] == pytest.approx(0.5625)
    assert weights["steamer"] == pytest.approx(0.4375)


def test_blend_uses_defaults_without_calibration_file(monkeypatch, tmp_path, toy_batting):
    monkeypatch.setattr(projections, "_CALIBRATION_DIR", tmp_path / "calibration")
    row = projections.blend_batting().iloc[0]
    # Default weighted mean: 0.45*0.300 + 0.35*0.280 + 0.20*0.250 = 0.283
    assert row["avg"] == pytest.approx(0.283, abs=1e-9)
    assert row["hr"] == 28  # 28.5 rounds banker's-style to 28


# ---------------------------------------------------------------------------
# (b) Calibration file present -> blend uses calibrated weights
# ---------------------------------------------------------------------------

def _write_weights_file(cal_dir: Path, weights: dict, year: int = 2025) -> Path:
    cal_dir.mkdir(parents=True, exist_ok=True)
    path = cal_dir / f"weights_{year}.json"
    path.write_text(json.dumps({"year": year, "weights": weights}))
    return path


def test_load_calibrated_weights_reads_file(monkeypatch, tmp_path):
    cal_dir = tmp_path / "calibration"
    _write_weights_file(cal_dir, {"atc": 0.2, "steamer": 0.2, "zips": 0.6})
    monkeypatch.setattr(projections, "_CALIBRATION_DIR", cal_dir)
    weights = projections.load_calibrated_weights()
    assert weights == pytest.approx({"atc": 0.2, "steamer": 0.2, "zips": 0.6})


def test_blend_uses_calibrated_weights(monkeypatch, tmp_path, toy_batting):
    cal_dir = tmp_path / "calibration"
    _write_weights_file(cal_dir, {"atc": 0.2, "steamer": 0.2, "zips": 0.6})
    monkeypatch.setattr(projections, "_CALIBRATION_DIR", cal_dir)

    row = projections.blend_batting().iloc[0]
    # Calibrated weighted mean: 0.2*0.300 + 0.2*0.280 + 0.6*0.250 = 0.266
    assert row["avg"] == pytest.approx(0.266, abs=1e-9)
    # hr: 0.2*30 + 0.2*20 + 0.6*40 = 34
    assert row["hr"] == 34


def test_ros_blend_ignores_calibration(monkeypatch, tmp_path):
    """ROS blends pass ROS_BLEND_WEIGHTS explicitly; calibration must not leak in."""
    cal_dir = tmp_path / "calibration"
    _write_weights_file(cal_dir, {"atc": 0.2, "steamer": 0.2, "zips": 0.6})
    monkeypatch.setattr(projections, "_CALIBRATION_DIR", cal_dir)
    weights = projections._active_weights(
        list(projections.ROS_BLEND_WEIGHTS.keys()), projections.ROS_BLEND_WEIGHTS
    )
    assert weights == pytest.approx(projections.ROS_BLEND_WEIGHTS)


# ---------------------------------------------------------------------------
# (c) SGP-normalized loss ranks a big AVG miss worse than a raw-big K miss
# ---------------------------------------------------------------------------

# Real AYRL denominators (data/league_history/sgp_denominators.json)
_DENOMS = {"avg": 0.0021, "k": 42.0909}

# sysA: tiny raw AVG error that is huge in standings terms (0.010/0.0021 = 4.76
#       standings points), plus a small K error (10/42.1 = 0.24).
# sysB: negligible AVG error (0.002/0.0021 = 0.95) but a raw-large K error
#       (30/42.1 = 0.71).
# Raw MAE composite: sysA = 5.005 < sysB = 15.001 -> raw ranking prefers sysA.
# SGP composite:     sysA = 2.50  > sysB = 0.83   -> normalized prefers sysB.
_SYSTEM_ERRORS = {
    "sysA": {"avg": {"mae": 0.010}, "k": {"mae": 10.0}},
    "sysB": {"avg": {"mae": 0.002}, "k": {"mae": 30.0}},
}
_EVAL_STATS = ["avg", "k"]
_STAT_WEIGHTS = {"avg": 1.0, "k": 1.0}


def test_raw_mae_ranking_is_scale_dominated():
    weights = calibrate_weights.compute_optimal_weights(
        _SYSTEM_ERRORS, _EVAL_STATS, _STAT_WEIGHTS, sgp_denominators=None
    )
    assert weights["sysA"] > weights["sysB"]


def test_sgp_normalized_ranking_flips():
    weights = calibrate_weights.compute_optimal_weights(
        _SYSTEM_ERRORS, _EVAL_STATS, _STAT_WEIGHTS, sgp_denominators=_DENOMS
    )
    assert weights["sysB"] > weights["sysA"]


def test_non_category_stats_dropped_when_normalizing():
    errors = {
        "sysA": {"avg": {"mae": 0.002}, "ops": {"mae": 999.0}},
        "sysB": {"avg": {"mae": 0.004}},
    }
    weights = calibrate_weights.compute_optimal_weights(
        errors, ["avg", "ops"], {"avg": 1.0, "ops": 1.0},
        sgp_denominators={"avg": 0.0021},
    )
    # ops has no denominator so it must not poison sysA's composite:
    # sysA (avg MAE 0.002) should still beat sysB (avg MAE 0.004).
    assert weights["sysA"] > weights["sysB"]


def test_load_sgp_denominators_real_file():
    denoms = calibrate_weights.load_sgp_denominators()
    assert denoms is not None
    for stat in calibrate_weights.BATTING_EVAL_STATS + calibrate_weights.PITCHING_EVAL_STATS:
        assert stat in denoms and denoms[stat] > 0


def test_load_sgp_denominators_missing_file(tmp_path):
    assert calibrate_weights.load_sgp_denominators(tmp_path / "nope.json") is None


# ---------------------------------------------------------------------------
# (d) Rate-stat errors weighted by playing time
# ---------------------------------------------------------------------------

def test_rate_stat_error_is_ip_weighted():
    n = 6
    proj = pd.DataFrame(
        {
            "player_name": [f"P{i}" for i in range(n)],
            "era": [3.00] * (n - 1) + [3.00],
            "ip": [180.0] * n,
        }
    )
    act = pd.DataFrame(
        {
            "player_name": [f"P{i}" for i in range(n)],
            # First 5 pitchers: heavy workload, ERA missed by 0.50.
            # Last pitcher: 12 IP mop-up guy, ERA missed by 6.00.
            "era": [3.50] * (n - 1) + [9.00],
            "ip": [200.0] * (n - 1) + [12.0],
        }
    )
    errs = calibrate_weights.compute_system_errors(proj, act, ["era"])
    weighted = errs["era"]["mae"]
    unweighted_mean = (0.50 * (n - 1) + 6.00) / n  # = 1.417
    # IP-weighted MAE: (0.50*200*5 + 6.00*12) / (200*5 + 12) = 0.5652
    expected = (0.50 * 200 * (n - 1) + 6.00 * 12) / (200 * (n - 1) + 12)
    assert weighted == pytest.approx(expected, abs=1e-6)
    assert weighted < unweighted_mean


def test_counting_stat_error_stays_unweighted():
    n = 6
    proj = pd.DataFrame(
        {
            "player_name": [f"P{i}" for i in range(n)],
            "k": [150.0] * n,
            "ip": [180.0] * n,
        }
    )
    act = pd.DataFrame(
        {
            "player_name": [f"P{i}" for i in range(n)],
            "k": [160.0] * n,
            "ip": [200.0] * (n - 1) + [12.0],
        }
    )
    errs = calibrate_weights.compute_system_errors(proj, act, ["k"])
    assert errs["k"]["mae"] == pytest.approx(10.0)
