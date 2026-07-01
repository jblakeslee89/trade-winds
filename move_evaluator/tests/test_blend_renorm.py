"""Tests for projection blend coverage renormalization and NaN-scale fixes.

Covers two defects fixed in projections.py:
  1. Blended stats were accumulated as sum(weight * value) but never divided
     by the per-player coverage weight, so a player covered by only one
     system got weight-scaled (deflated) stats.
  2. apply_pa_adjustment / apply_ip_adjustment produced scale = NaN for
     players missing from Depth Charts, wiping out their counting stats.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import projections  # noqa: E402


# ---------------------------------------------------------------------------
# Synthetic system data
# ---------------------------------------------------------------------------
# Player 1 is covered by all systems; player 2 by steamer only.

def _bat_df(pa, hr, avg, players=("1",), names=("Full Coverage",)):
    return pd.DataFrame(
        {
            "player_id": list(players),
            "player_name": list(names),
            "team": ["NYY"] * len(players),
            "pa": pa,
            "hr": hr,
            "avg": avg,
        }
    )


BAT_SYSTEMS = {
    "atc":     _bat_df(pa=[600], hr=[30], avg=[0.300]),
    "steamer": _bat_df(
        pa=[600, 500], hr=[20, 15], avg=[0.280, 0.260],
        players=("1", "2"), names=("Full Coverage", "Steamer Only"),
    ),
    "zips":    _bat_df(pa=[600], hr=[40], avg=[0.250]),
}


def _pit_df(ip, w, k, era, whip, players=("1",), names=("Full Coverage",)):
    return pd.DataFrame(
        {
            "player_id": list(players),
            "player_name": list(names),
            "team": ["LAD"] * len(players),
            "ip": ip,
            "w": w,
            "k": k,
            "era": era,
            "whip": whip,
        }
    )


PIT_SYSTEMS = {
    "atc":     _pit_df(ip=[180.0], w=[12], k=[200], era=[3.50], whip=[1.10]),
    "steamer": _pit_df(
        ip=[180.0, 150.0], w=[12, 9], k=[200, 160],
        era=[3.50, 4.00], whip=[1.10, 1.25],
        players=("1", "2"), names=("Full Coverage", "Steamer Only"),
    ),
    "zips":    _pit_df(ip=[180.0], w=[12], k=[200], era=[3.50], whip=[1.10]),
}


@pytest.fixture
def bat_blend(monkeypatch):
    monkeypatch.setattr(
        projections, "load_batting_projections",
        lambda system: BAT_SYSTEMS.get(system, pd.DataFrame()).copy(),
    )
    return projections.blend_batting()


@pytest.fixture
def pit_blend(monkeypatch):
    monkeypatch.setattr(
        projections, "load_pitching_projections",
        lambda system: PIT_SYSTEMS.get(system, pd.DataFrame()).copy(),
    )
    return projections.blend_pitching()


def _row(df, player_id):
    rows = df[df["player_id"] == player_id]
    assert len(rows) == 1
    return rows.iloc[0]


# ---------------------------------------------------------------------------
# (a) Full coverage blends to the weighted mean
# ---------------------------------------------------------------------------

def test_full_coverage_batting_is_weighted_mean(bat_blend):
    row = _row(bat_blend, "1")
    # hr: 0.45*30 + 0.35*20 + 0.20*40 = 28.5 -> rounds to 28
    assert row["hr"] == 28
    # avg: 0.45*0.300 + 0.35*0.280 + 0.20*0.250 = 0.283
    assert row["avg"] == pytest.approx(0.283, abs=1e-9)
    assert row["pa"] == 600
    assert row["_coverage_weight"] == pytest.approx(1.0)


def test_full_coverage_pitching_is_weighted_mean(pit_blend):
    row = _row(pit_blend, "1")
    assert row["ip"] == pytest.approx(180.0)
    assert row["w"] == pytest.approx(12.0)
    assert row["k"] == pytest.approx(200.0)
    assert row["era"] == pytest.approx(3.50)
    assert row["whip"] == pytest.approx(1.10)


# ---------------------------------------------------------------------------
# (b) Single-system coverage yields that system's values, not weight-scaled
# ---------------------------------------------------------------------------

def test_single_system_batting_not_deflated(bat_blend):
    row = _row(bat_blend, "2")
    # Before the fix these came back as 0.35 * value (pa=175, hr=5, avg=0.091)
    assert row["pa"] == 500
    assert row["hr"] == 15
    assert row["avg"] == pytest.approx(0.260, abs=1e-9)
    assert row["_coverage_weight"] == pytest.approx(0.35)


def test_single_system_pitching_not_deflated(pit_blend):
    row = _row(pit_blend, "2")
    # Before the fix: ip=52.5, w=3.15, k=56. ERA/WHIP were already correct
    # because they are computed as IP-weighted ratios where the weight cancels.
    assert row["ip"] == pytest.approx(150.0)
    assert row["w"] == pytest.approx(9.0)
    assert row["k"] == pytest.approx(160.0)
    assert row["era"] == pytest.approx(4.00)
    assert row["whip"] == pytest.approx(1.25)


def test_single_system_ros_batting_not_deflated(monkeypatch):
    ros_systems = {
        "steamer_ros": _bat_df(
            pa=[300], hr=[12], avg=[0.270],
            players=("9",), names=("Ros Steamer Only",),
        ),
        "zipsdc_ros": _bat_df(pa=[280], hr=[10], avg=[0.250]),
        "depthcharts_ros": _bat_df(pa=[290], hr=[11], avg=[0.260]),
    }
    monkeypatch.setattr(
        projections, "load_ros_batting_projections",
        lambda system: ros_systems.get(system, pd.DataFrame()).copy(),
    )
    blended = projections.blend_batting_ros()
    row = _row(blended, "9")
    # Steamer ROS weight is 0.50; before the fix pa came back as 150.
    assert row["pa"] == 300
    assert row["hr"] == 12
    assert row["avg"] == pytest.approx(0.270, abs=1e-9)


def test_single_system_ros_pitching_not_deflated(monkeypatch):
    ros_systems = {
        "steamer_ros": _pit_df(
            ip=[80.0], w=[6], k=[90], era=[3.80], whip=[1.20],
            players=("9",), names=("Ros Steamer Only",),
        ),
        "zipsdc_ros": _pit_df(ip=[75.0], w=[5], k=[85], era=[3.90], whip=[1.22]),
        "depthcharts_ros": _pit_df(ip=[78.0], w=[5], k=[88], era=[3.85], whip=[1.21]),
    }
    monkeypatch.setattr(
        projections, "load_ros_pitching_projections",
        lambda system: ros_systems.get(system, pd.DataFrame()).copy(),
    )
    blended = projections.blend_pitching_ros()
    row = _row(blended, "9")
    assert row["ip"] == pytest.approx(80.0)
    assert row["w"] == pytest.approx(6.0)
    assert row["k"] == pytest.approx(90.0)
    assert row["era"] == pytest.approx(3.80)
    assert row["whip"] == pytest.approx(1.20)


# ---------------------------------------------------------------------------
# (c) Players absent from Depth Charts keep their counting stats (scale 1.0)
# ---------------------------------------------------------------------------

def test_pa_adjustment_missing_from_depth_charts_is_noop():
    blended = pd.DataFrame(
        {
            "player_id": ["1", "2"],
            "player_name": ["In DC", "Not In DC"],
            "pa": [600, 500],
            "hr": [30, 20],
            "rbi": [90, 70],
            "r": [95, 75],
            "sb": [10, 8],
            "h": [160, 130],
            "bb": [60, 45],
            "so": [120, 110],
            "avg": [0.290, 0.270],
        }
    )
    depth_charts = pd.DataFrame({"player_id": ["1"], "pa": [660]})
    out = projections.apply_pa_adjustment(blended, depth_charts=depth_charts)

    in_dc = _row(out, "1")
    assert in_dc["pa"] == 660
    assert in_dc["hr"] == pytest.approx(33)  # 30 * 660/600

    not_in_dc = _row(out, "2")
    # Before the fix these were all NaN (scale = NaN wiped them out).
    assert not_in_dc["pa"] == 500
    for col in ["hr", "rbi", "r", "sb", "h", "bb", "so"]:
        assert not pd.isna(not_in_dc[col]), f"{col} was wiped out"
    assert not_in_dc["hr"] == pytest.approx(20)
    assert not_in_dc["so"] == pytest.approx(110)


def test_ip_adjustment_missing_from_depth_charts_is_noop():
    blended = pd.DataFrame(
        {
            "player_id": ["1", "2"],
            "player_name": ["In DC", "Not In DC"],
            "ip": [180.0, 150.0],
            "w": [12.0, 9.0],
            "k": [200.0, 160.0],
            "sv": [0.0, 0.0],
            "bb": [50.0, 40.0],
            "er": [70.0, 65.0],
            "era": [3.50, 3.90],
            "whip": [1.10, 1.25],
        }
    )
    depth_charts = pd.DataFrame({"player_id": ["1"], "ip": [90.0]})
    out = projections.apply_ip_adjustment(blended, depth_charts=depth_charts)

    in_dc = _row(out, "1")
    assert in_dc["ip"] == pytest.approx(90.0)
    assert in_dc["k"] == pytest.approx(100.0)  # 200 * 90/180

    not_in_dc = _row(out, "2")
    assert not_in_dc["ip"] == pytest.approx(150.0)
    for col in ["w", "k", "sv", "bb", "er"]:
        assert not pd.isna(not_in_dc[col]), f"{col} was wiped out"
    assert not_in_dc["k"] == pytest.approx(160.0)


def test_pa_adjustment_ros_missing_from_depth_charts_is_noop():
    blended = pd.DataFrame(
        {
            "player_id": ["2"],
            "player_name": ["Not In DC"],
            "pa": [250],
            "hr": [10],
            "rbi": [35],
            "r": [38],
            "sb": [4],
            "h": [65],
            "bb": [22],
            "so": [55],
        }
    )
    depth_charts = pd.DataFrame({"player_id": ["1"], "pa": [280]})
    out = projections.apply_pa_adjustment_ros(blended, depth_charts_ros=depth_charts)
    row = _row(out, "2")
    assert row["pa"] == 250
    assert row["hr"] == pytest.approx(10)


def test_ip_adjustment_ros_missing_from_depth_charts_is_noop():
    blended = pd.DataFrame(
        {
            "player_id": ["2"],
            "player_name": ["Not In DC"],
            "ip": [70.0],
            "w": [4.0],
            "k": [75.0],
            "sv": [0.0],
            "bb": [20.0],
            "er": [30.0],
        }
    )
    depth_charts = pd.DataFrame({"player_id": ["1"], "ip": [80.0]})
    out = projections.apply_ip_adjustment_ros(blended, depth_charts_ros=depth_charts)
    row = _row(out, "2")
    assert row["ip"] == pytest.approx(70.0)
    assert row["k"] == pytest.approx(75.0)
