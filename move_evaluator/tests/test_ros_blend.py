"""Tests for the ROS rate blend, cross-system dispersion, and playerid joins.

Covers three defects fixed in projections.py:
  7a. The ROS path rode Steamer ROS alone because the zipsdc/fangraphsdc
      "ROS" feeds return full-season-shaped lines. Fix: blend per-PA/per-IP
      RATES across systems (coverage-renormalized ROS weights) and scale by
      Steamer's remaining volume.
  7b. ROS frames carried no _xsys_sd_{cat} columns, so the Monte Carlo
      forecast ran entirely on CV-floor fallback in-season. Fix: emit them
      in remaining-season stat units, plus _n_systems.
  7c. The full-season _xsys_sd_* used fillna(0) across systems, giving
      players missing from one system a huge fake SD. Fix: SD over covering
      systems only, NaN below 2.
Plus: the YTD+ROS season blend now joins actuals to ROS playerid-first with
name fallback (kills two-Luis-Garcia misattribution).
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
# Synthetic ROS system data
# ---------------------------------------------------------------------------
# Steamer carries genuine remaining-season volume (300 PA / 80 IP).
# zipsdc carries a full-season-shaped line (600 PA / 160 IP) whose volume
# must be ignored but whose rates must contribute.

STEAMER_BAT = pd.DataFrame(
    {
        "player_id":   ["1", "2"],
        "player_name": ["Two Sys", "Steamer Only"],
        "team":        ["NYY", "BOS"],
        "pa":  [300.0, 250.0],
        "ab":  [270.0, 230.0],
        "h":   [72.9, 62.1],
        "hr":  [12.0, 8.0],
        "r":   [45.0, 30.0],
        "rbi": [39.0, 28.0],
        "sb":  [6.0, 3.0],
        "bb":  [30.0, 20.0],
        "so":  [60.0, 55.0],
        "avg": [0.270, 0.270],
    }
)

ZIPSDC_BAT = pd.DataFrame(
    {
        "player_id":   ["1"],
        "player_name": ["Two Sys"],
        "team":        ["NYY"],
        "pa":  [600.0],   # full-season shaped: volume must NOT be used
        "ab":  [540.0],
        "h":   [156.6],
        "hr":  [36.0],
        "r":   [96.0],
        "rbi": [84.0],
        "sb":  [18.0],
        "bb":  [66.0],
        "so":  [126.0],
        "avg": [0.290],
    }
)

STEAMER_PIT = pd.DataFrame(
    {
        "player_id":   ["1", "2"],
        "player_name": ["Two Sys P", "Steamer Only P"],
        "team":        ["LAD", "SD"],
        "ip":   [80.0, 60.0],
        "w":    [5.0, 4.0],
        "k":    [90.0, 55.0],
        "sv":   [0.0, 0.0],
        "hld":  [0.0, 0.0],
        "bb":   [24.0, 20.0],
        "er":   [32.0, 26.0],
        "era":  [3.60, 3.90],
        "whip": [1.20, 1.30],
    }
)

ZIPSDC_PIT = pd.DataFrame(
    {
        "player_id":   ["1"],
        "player_name": ["Two Sys P"],
        "team":        ["LAD"],
        "ip":   [160.0],  # full-season shaped
        "w":    [12.0],
        "k":    [200.0],
        "sv":   [0.0],
        "hld":  [0.0],
        "bb":   [40.0],
        "er":   [53.3],
        "era":  [3.00],
        "whip": [1.00],
    }
)


def _mk_bat_loader(mapping):
    return lambda system: mapping.get(system, pd.DataFrame()).copy()


# The machinery for mixing rates across feeds is tested with the weights the
# tool used through October 2026. The shipped weights are Steamer alone (see
# test_default_ros_weights_keep_steamer_lines below).
MIXED_ROS_WEIGHTS = {"steamer_ros": 0.50, "zipsdc_ros": 0.30, "depthcharts_ros": 0.20}


@pytest.fixture
def ros_bat(monkeypatch):
    monkeypatch.setattr(projections, "ROS_BLEND_WEIGHTS", MIXED_ROS_WEIGHTS)
    monkeypatch.setattr(projections, "_refresh_steamer_ros_if_stale", lambda *a, **k: None)
    monkeypatch.setattr(
        projections, "load_ros_batting_projections",
        _mk_bat_loader({"steamer_ros": STEAMER_BAT, "zipsdc_ros": ZIPSDC_BAT}),
    )
    return projections._true_ros_batting()


@pytest.fixture
def ros_pit(monkeypatch):
    monkeypatch.setattr(projections, "ROS_BLEND_WEIGHTS", MIXED_ROS_WEIGHTS)
    monkeypatch.setattr(projections, "_refresh_steamer_ros_if_stale", lambda *a, **k: None)
    monkeypatch.setattr(
        projections, "load_ros_pitching_projections",
        _mk_bat_loader({"steamer_ros": STEAMER_PIT, "zipsdc_ros": ZIPSDC_PIT}),
    )
    return projections._true_ros_pitching()


def _row(df, player_id):
    rows = df[df["player_id"] == player_id]
    assert len(rows) == 1
    return rows.iloc[0]


# ---------------------------------------------------------------------------
# (a) Two-system coverage: coverage-weighted RATE blend at Steamer volume
# ---------------------------------------------------------------------------
# ROS weights: steamer_ros 0.50, zipsdc_ros 0.30 -> renormalized 0.625/0.375.

def test_ros_batting_rate_blend_at_steamer_volume(ros_bat):
    row = _row(ros_bat, "1")
    # hr rates: steamer 12/300 = 0.04; zipsdc 36/600 = 0.06
    # blended rate = 0.625*0.04 + 0.375*0.06 = 0.0475 -> 14.25 at 300 PA
    assert row["hr"] == pytest.approx(14.25, abs=1e-9)
    # Volume backbone is Steamer's remaining PA, NOT the full-season 600
    assert row["pa"] == pytest.approx(300.0)
    # avg blends as a rate: 0.625*0.270 + 0.375*0.290 = 0.2775
    assert row["avg"] == pytest.approx(0.2775, abs=1e-9)
    # ab rate is 0.9 in both systems -> ab stays 270
    assert row["ab"] == pytest.approx(270.0, abs=1e-9)
    # h recombines from blended components: 0.2775 * 270 = 74.925
    assert row["h"] == pytest.approx(74.925, abs=1e-6)
    assert row["_n_systems"] == 2


def test_ros_pitching_rate_blend_at_steamer_volume(ros_pit):
    row = _row(ros_pit, "1")
    # k rates: steamer 90/80 = 1.125; zipsdc 200/160 = 1.25
    # blended = 0.625*1.125 + 0.375*1.25 = 1.171875 -> 93.75 at 80 IP
    assert row["k"] == pytest.approx(93.75, abs=1e-9)
    assert row["ip"] == pytest.approx(80.0)
    # era blends as a rate: 0.625*3.60 + 0.375*3.00 = 3.375
    assert row["era"] == pytest.approx(3.375, abs=1e-9)
    # whip: 0.625*1.20 + 0.375*1.00 = 1.125
    assert row["whip"] == pytest.approx(1.125, abs=1e-9)
    # er recombines from blended components: 3.375 * 80 / 9 = 30.0
    assert row["er"] == pytest.approx(30.0, abs=1e-6)
    assert row["_n_systems"] == 2


# ---------------------------------------------------------------------------
# (b) Single-system coverage returns exact Steamer values
# ---------------------------------------------------------------------------

def test_ros_batting_single_system_exact_steamer(ros_bat):
    row = _row(ros_bat, "2")
    for col in ("pa", "ab", "h", "hr", "r", "rbi", "sb", "bb", "so", "avg"):
        assert row[col] == STEAMER_BAT.loc[1, col], col
    assert row["_n_systems"] == 1


def test_ros_pitching_single_system_exact_steamer(ros_pit):
    row = _row(ros_pit, "2")
    for col in ("ip", "w", "k", "sv", "bb", "er", "era", "whip"):
        assert row[col] == STEAMER_PIT.loc[1, col], col
    assert row["_n_systems"] == 1


def test_ros_batting_steamer_alone_when_no_other_system(monkeypatch):
    monkeypatch.setattr(projections, "_refresh_steamer_ros_if_stale", lambda *a, **k: None)
    monkeypatch.setattr(
        projections, "load_ros_batting_projections",
        _mk_bat_loader({"steamer_ros": STEAMER_BAT}),
    )
    out = projections._true_ros_batting()
    row = _row(out, "1")
    assert row["hr"] == 12.0
    assert row["pa"] == 300.0
    assert np.isnan(row["_xsys_sd_hr"])


# ---------------------------------------------------------------------------
# (c) Full-season xsys SD: covering systems only, NaN below 2
# ---------------------------------------------------------------------------

def _fs_bat_df(players, names, pa, hr, avg):
    return pd.DataFrame(
        {
            "player_id": players, "player_name": names,
            "team": ["NYY"] * len(players),
            "pa": pa, "hr": hr, "avg": avg,
        }
    )


def test_full_season_xsys_sd_uses_only_covering_systems(monkeypatch):
    # Player 1: covered by all three. Player 2: atc + steamer only.
    # Player 3: steamer only.
    systems = {
        "atc": _fs_bat_df(["1", "2"], ["All Sys", "Two Sys"],
                          pa=[600, 550], hr=[30, 20], avg=[0.300, 0.280]),
        "steamer": _fs_bat_df(["1", "2", "3"], ["All Sys", "Two Sys", "One Sys"],
                              pa=[600, 550, 400], hr=[20, 24, 10],
                              avg=[0.280, 0.270, 0.250]),
        "zips": _fs_bat_df(["1"], ["All Sys"], pa=[600], hr=[40], avg=[0.250]),
    }
    monkeypatch.setattr(
        projections, "load_batting_projections",
        lambda system: systems.get(system, pd.DataFrame()).copy(),
    )
    blended = projections.blend_batting()

    # 3-system player: population SD of (30, 20, 40)
    row1 = _row(blended, "1")
    assert row1["_xsys_sd_hr"] == pytest.approx(np.std([30, 20, 40]), abs=1e-9)
    assert row1["_n_systems"] == 3

    # 2-of-3 player: SD over ONLY the two covering systems (20, 24) = 2.0.
    # Pre-fix, the fillna(0) construction stacked (20, 24, 0) -> SD 10.6.
    row2 = _row(blended, "2")
    assert row2["_xsys_sd_hr"] == pytest.approx(2.0, abs=1e-9)
    assert row2["_n_systems"] == 2

    # 1-system player: NaN (downstream falls back to CV floors)
    row3 = _row(blended, "3")
    assert np.isnan(row3["_xsys_sd_hr"])
    assert np.isnan(row3["_xsys_sd_avg"])
    assert row3["_n_systems"] == 1


def test_full_season_pitching_xsys_sd_covering_only(monkeypatch):
    def _fs_pit(players, names, ip, w, k, era, whip):
        return pd.DataFrame(
            {
                "player_id": players, "player_name": names,
                "team": ["LAD"] * len(players),
                "ip": ip, "w": w, "k": k, "era": era, "whip": whip,
            }
        )

    systems = {
        "atc": _fs_pit(["1"], ["Two Sys P"], ip=[180.0], w=[12], k=[200],
                       era=[3.50], whip=[1.10]),
        "steamer": _fs_pit(["1", "2"], ["Two Sys P", "One Sys P"],
                           ip=[180.0, 60.0], w=[10, 4], k=[190, 60],
                           era=[3.70, 4.20], whip=[1.20, 1.35]),
        "zips": _fs_pit([], [], ip=[], w=[], k=[], era=[], whip=[]),
    }
    monkeypatch.setattr(
        projections, "load_pitching_projections",
        lambda system: systems.get(system, pd.DataFrame()).copy(),
    )
    blended = projections.blend_pitching()

    row1 = _row(blended, "1")
    assert row1["_xsys_sd_k"] == pytest.approx(np.std([200, 190]), abs=1e-9)
    assert row1["_xsys_sd_era"] == pytest.approx(np.std([3.50, 3.70]), abs=1e-9)

    row2 = _row(blended, "2")
    assert np.isnan(row2["_xsys_sd_k"])
    assert np.isnan(row2["_xsys_sd_era"])


# ---------------------------------------------------------------------------
# (d) ROS frames carry _xsys_sd_ columns in remaining-season units
# ---------------------------------------------------------------------------

def test_ros_dispersion_columns_in_remaining_season_units(ros_bat):
    for cat in ("hr", "r", "rbi", "sb", "avg"):
        assert f"_xsys_sd_{cat}" in ros_bat.columns
    row = _row(ros_bat, "1")
    # Per-system hr projections at Steamer volume: 0.04*300=12, 0.06*300=18.
    # Population SD of (12, 18) = 3.0 -- remaining-season stat units.
    assert row["_xsys_sd_hr"] == pytest.approx(3.0, abs=1e-9)
    # avg is a rate: SD of (0.270, 0.290) = 0.010
    assert row["_xsys_sd_avg"] == pytest.approx(0.010, abs=1e-9)
    # Steamer-only player: NaN, not a fake zero-contaminated SD
    row2 = _row(ros_bat, "2")
    assert np.isnan(row2["_xsys_sd_hr"])


def test_ros_pitching_dispersion_columns(ros_pit):
    for cat in ("w", "k", "sv", "era", "whip"):
        assert f"_xsys_sd_{cat}" in ros_pit.columns
    row = _row(ros_pit, "1")
    # k at Steamer volume: 1.125*80=90 vs 1.25*80=100 -> SD 5.0
    assert row["_xsys_sd_k"] == pytest.approx(5.0, abs=1e-9)
    # era is a rate: SD of (3.60, 3.00) = 0.30
    assert row["_xsys_sd_era"] == pytest.approx(0.30, abs=1e-9)
    row2 = _row(ros_pit, "2")
    assert np.isnan(row2["_xsys_sd_k"])


# ---------------------------------------------------------------------------
# (e) Season blend joins playerid-first, name fallback preserved
# ---------------------------------------------------------------------------

def test_season_blend_playerid_first_disambiguates_shared_name():
    # Two different players named Luis Garcia, distinguishable only by id.
    actuals = pd.DataFrame(
        {
            "player_id":   ["111", "222"],
            "player_name": ["Luis Garcia", "Luis Garcia"],
            "team":        ["WSN", "HOU"],
            "pa":  [350, 100], "ab": [320, 90], "h": [96, 18],
            "hr":  [10, 2], "rbi": [45, 8], "r": [50, 9], "sb": [12, 0],
            "bb":  [25, 8], "so": [60, 25], "avg": [0.300, 0.200],
        }
    )
    ros = pd.DataFrame(
        {
            "player_id":   ["222", "111"],  # reversed order on purpose
            "player_name": ["Luis Garcia", "Luis Garcia"],
            "team":        ["HOU", "WSN"],
            "pa":  [150, 300], "ab": [135, 275], "h": [27, 82],
            "hr":  [3, 8], "rbi": [12, 40], "r": [14, 45], "sb": [1, 10],
            "bb":  [12, 22], "so": [38, 50], "avg": [0.200, 0.298],
        }
    )
    out = projections.get_season_batting_blend(actuals, ros)
    # Exactly two rows survive: no cross-product fan-out from the shared name
    assert len(out) == 2
    # The WSN Garcia (id 111): 10 + 8 HR; the HOU Garcia (id 222): 2 + 3 HR.
    hr_by_team = dict(zip(out["team"], out["hr"]))
    assert hr_by_team["WSN"] == 18
    assert hr_by_team["HOU"] == 5


def test_season_blend_name_fallback_when_ids_absent():
    actuals = pd.DataFrame(
        {
            "player_name": ["Jose Ramirez"],
            "team": ["CLE"],
            "pa": [400], "ab": [360], "h": [108], "hr": [20],
            "rbi": [60], "r": [65], "sb": [15], "bb": [35], "so": [55],
            "avg": [0.300],
        }
    )
    ros = pd.DataFrame(
        {
            "player_name": ["José Ramírez"],  # accents: _clean_name handles
            "team": ["CLE"],
            "pa": [280], "ab": [250], "h": [70], "hr": [12],
            "rbi": [40], "r": [42], "sb": [10], "bb": [26], "so": [40],
            "avg": [0.280],
        }
    )
    out = projections.get_season_batting_blend(actuals, ros)
    assert len(out) == 1
    assert out.iloc[0]["hr"] == 32
    assert out.iloc[0]["pa"] == 680


def test_season_blend_id_in_one_frame_only_falls_back_to_name():
    # Actuals carry ids, ROS does not: rows must still pair up by name.
    actuals = pd.DataFrame(
        {
            "player_id": ["111"],
            "player_name": ["Solo Player"],
            "team": ["SEA"],
            "pa": [300], "ab": [270], "h": [81], "hr": [15],
            "rbi": [45], "r": [40], "sb": [5], "bb": [25], "so": [70],
            "avg": [0.300],
        }
    )
    ros = pd.DataFrame(
        {
            "player_name": ["Solo Player"],
            "team": ["SEA"],
            "pa": [200], "ab": [180], "h": [50], "hr": [9],
            "rbi": [30], "r": [28], "sb": [4], "bb": [18], "so": [45],
            "avg": [0.278],
        }
    )
    out = projections.get_season_batting_blend(actuals, ros)
    assert len(out) == 1
    assert out.iloc[0]["hr"] == 24


def test_season_pitching_blend_playerid_first():
    actuals = pd.DataFrame(
        {
            "player_id": ["10", "20"],
            "player_name": ["Same Name", "Same Name"],
            "team": ["NYM", "ATL"],
            "ip": [90.0, 30.0], "w": [7, 1], "k": [100, 25], "sv": [0, 0],
            "bb": [25, 15], "er": [35, 18], "g": [15, 12], "gs": [15, 0],
            "era": [3.50, 5.40], "whip": [1.15, 1.55],
        }
    )
    ros = pd.DataFrame(
        {
            "player_id": ["20", "10"],
            "player_name": ["Same Name", "Same Name"],
            "team": ["ATL", "NYM"],
            "ip": [40.0, 80.0], "w": [2, 6], "k": [30, 90], "sv": [0, 0],
            "bb": [16, 22], "er": [22, 30], "g": [14, 13], "gs": [0, 13],
            "era": [4.95, 3.38], "whip": [1.50, 1.12],
        }
    )
    out = projections.get_season_pitching_blend(actuals, ros)
    assert len(out) == 2
    k_by_team = dict(zip(out["team"], out["k"]))
    assert k_by_team["NYM"] == pytest.approx(190.0)
    assert k_by_team["ATL"] == pytest.approx(55.0)


# ---------------------------------------------------------------------------
# Season blend passes ROS dispersion columns through
# ---------------------------------------------------------------------------

def test_season_blend_passes_through_xsys_columns():
    actuals = pd.DataFrame(
        {
            "player_id": ["1"], "player_name": ["Two Sys"], "team": ["NYY"],
            "pa": [350], "ab": [320], "h": [96], "hr": [14], "rbi": [50],
            "r": [55], "sb": [8], "bb": [30], "so": [70], "avg": [0.300],
        }
    )
    ros = pd.DataFrame(
        {
            "player_id": ["1"], "player_name": ["Two Sys"], "team": ["NYY"],
            "pa": [300], "ab": [270], "h": [75], "hr": [12], "rbi": [40],
            "r": [45], "sb": [6], "bb": [28], "so": [60], "avg": [0.278],
            "_xsys_sd_hr": [3.0], "_xsys_sd_avg": [0.010], "_n_systems": [2],
        }
    )
    out = projections.get_season_batting_blend(actuals, ros)
    assert out.iloc[0]["_xsys_sd_hr"] == pytest.approx(3.0)
    assert out.iloc[0]["_n_systems"] == 2


# ---------------------------------------------------------------------------
# Shipped weights: Steamer alone for the line, all feeds for the spread
# ---------------------------------------------------------------------------

def test_default_ros_weights_keep_steamer_lines(monkeypatch):
    assert projections.ROS_BLEND_WEIGHTS["steamer_ros"] == 1.0
    assert not projections._ros_rates_are_mixed()
    monkeypatch.setattr(projections, "_refresh_steamer_ros_if_stale", lambda *a, **k: None)
    monkeypatch.setattr(
        projections, "load_ros_batting_projections",
        _mk_bat_loader({"steamer_ros": STEAMER_BAT, "zipsdc_ros": ZIPSDC_BAT}),
    )
    monkeypatch.setattr(
        projections, "load_ros_pitching_projections",
        _mk_bat_loader({"steamer_ros": STEAMER_PIT, "zipsdc_ros": ZIPSDC_PIT}),
    )
    bat = _row(projections._true_ros_batting(), "1")
    for col in ("pa", "ab", "h", "hr", "r", "rbi", "sb", "avg"):
        assert bat[col] == STEAMER_BAT.loc[0, col], col
    # The second feed still counts toward coverage and the simulated spread.
    assert bat["_n_systems"] == 2 and bat["_xsys_sd_hr"] > 0
    pit = _row(projections._true_ros_pitching(), "1")
    for col in ("ip", "w", "k", "sv", "er", "era", "whip"):
        assert pit[col] == STEAMER_PIT.loc[0, col], col
    assert pit["_n_systems"] == 2 and pit["_xsys_sd_k"] > 0
