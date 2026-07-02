"""Tests for the AYRL qualifying minimums in the season forecast.

Bylaws (Section 8, Qualifying Minimums):
  - ERA and WHIP: minimum 900 IP across all teams in the league for category
    points to be awarded (the "Midgets' Rule" -- if the league does not
    collectively reach 900 IP, ERA/WHIP points are not counted).
  - AVG: minimum 4,200 AB across all teams (the "REHAB Rule").
  - Individual team stats below these thresholds are NOT penalized; the
    threshold is league-wide.

Covers:
  1. A single team under 900 IP is not penalized when the league total
     clears the threshold (bylaws treatment) and points conserve.
  2. A league that collectively misses a threshold has that category's
     points voided for every team; other categories still conserve.
  3. A compliant league is scored unchanged (no voids, full conservation).
  4. At-risk detection flags totals below a threshold or within 5% above it.
"""

import sys
from pathlib import Path

import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import season_forecast as sf              # noqa: E402


ALL_CATS = sf.BATTING_CATS + sf.PITCHING_CATS
DENOMS = {c: 1.0 for c in ALL_CATS}


def _team_line(ab=6000.0, ip=1300.0, avg=0.260, era=3.80, whip=1.25,
               hr=200.0, rbi=800.0, r=850.0, sb=120.0,
               w=80.0, k=1200.0, sv=60.0):
    return {
        "hr": hr, "rbi": rbi, "r": r, "sb": sb, "avg": avg,
        "w": w, "k": k, "sv": sv, "era": era, "whip": whip,
        "_ab": ab, "_ip": ip,
    }


def _synthetic_league(n=4, **overrides):
    """n teams with slightly staggered stats so every category ranks cleanly."""
    teams = {}
    for i in range(n):
        teams[f"Team {i + 1}"] = _team_line(
            avg=0.250 + 0.005 * i, era=4.20 - 0.10 * i, whip=1.35 - 0.02 * i,
            hr=180.0 + 10 * i, rbi=750.0 + 20 * i, r=800.0 + 20 * i,
            sb=100.0 + 10 * i, w=70.0 + 4 * i, k=1100.0 + 40 * i,
            sv=40.0 + 8 * i,
        )
    for team, kw in overrides.items():
        teams[team].update(kw)
    return teams


def _conserved_total(n):
    return n * (n + 1) / 2


# ---------------------------------------------------------------------------
# 1. One team under 900 IP, league total fine: not penalized (bylaws)
# ---------------------------------------------------------------------------

def test_single_team_under_ip_minimum_not_penalized():
    teams = _synthetic_league(4)
    # Team 4 has the best ERA/WHIP but only 500 IP; league total is well
    # over 900, so per the bylaws Team 4 keeps its full category points.
    teams["Team 4"]["_ip"] = 500.0

    df = sf.compute_forecast_standings(teams, DENOMS)
    n = len(df)

    t4 = df[df["team"] == "Team 4"].iloc[0]
    assert t4["era_rank"] == n    # best ERA still earns top points
    assert t4["whip_rank"] == n
    assert bool(t4["below_ip_min"]) is True   # flagged, but informational
    assert t4["proj_ip"] == 500.0

    # No category voided; every category conserves the full point pool.
    for cat in ALL_CATS:
        assert df[f"{cat}_rank"].sum() == pytest.approx(_conserved_total(n))

    mins = sf.check_qualifying_minimums(teams)
    assert mins["voided_categories"] == []
    assert mins["league_proj_ip"] >= sf.IP_MINIMUM


# ---------------------------------------------------------------------------
# 2. League collectively under the minimums: category points voided
# ---------------------------------------------------------------------------

def test_league_under_ip_minimum_voids_era_whip():
    teams = _synthetic_league(4)
    for line in teams.values():
        line["_ip"] = 200.0     # league total 800 < 900

    df = sf.compute_forecast_standings(teams, DENOMS)
    n = len(df)

    # ERA/WHIP points are not counted for anyone.
    assert df["era_rank"].sum() == 0.0
    assert df["whip_rank"].sum() == 0.0
    # Remaining categories still conserve the full pool.
    for cat in ALL_CATS:
        if cat in ("era", "whip"):
            continue
        assert df[f"{cat}_rank"].sum() == pytest.approx(_conserved_total(n))
    # Totals reflect only the 8 counted categories.
    assert df["total_points"].sum() == pytest.approx(8 * _conserved_total(n))

    mins = sf.check_qualifying_minimums(teams)
    assert mins["voided_categories"] == ["era", "whip"]
    assert any(e["scope"] == "league" and e["stat"] == "IP" and e["below"]
               for e in mins["league_at_risk"])


def test_league_under_ab_minimum_voids_avg():
    teams = _synthetic_league(4)
    for line in teams.values():
        line["_ab"] = 1000.0    # league total 4000 < 4200

    df = sf.compute_forecast_standings(teams, DENOMS)
    n = len(df)

    assert df["avg_rank"].sum() == 0.0
    for cat in ALL_CATS:
        if cat == "avg":
            continue
        assert df[f"{cat}_rank"].sum() == pytest.approx(_conserved_total(n))

    mins = sf.check_qualifying_minimums(teams)
    assert mins["voided_categories"] == ["avg"]


# ---------------------------------------------------------------------------
# 3. Compliant league unchanged
# ---------------------------------------------------------------------------

def test_compliant_league_unchanged():
    teams = _synthetic_league(4)
    df = sf.compute_forecast_standings(teams, DENOMS)
    n = len(df)

    for cat in ALL_CATS:
        assert df[f"{cat}_rank"].sum() == pytest.approx(_conserved_total(n))
    assert df["total_points"].sum() == pytest.approx(10 * _conserved_total(n))
    assert not df["below_ab_min"].any()
    assert not df["below_ip_min"].any()

    mins = sf.check_qualifying_minimums(teams)
    assert mins["voided_categories"] == []
    assert mins["league_at_risk"] == []
    assert mins["teams_at_risk"] == []


# ---------------------------------------------------------------------------
# 4. At-risk detection (within 5% above a threshold, or below it)
# ---------------------------------------------------------------------------

def test_at_risk_detection_within_five_percent():
    teams = _synthetic_league(4)
    teams["Team 2"]["_ip"] = 920.0     # within 5% above 900 -> watch, not below
    teams["Team 3"]["_ab"] = 4080.0    # below 4200 -> watch, below=True

    mins = sf.check_qualifying_minimums(teams)
    assert mins["voided_categories"] == []   # league totals still clear

    ip_entries = [e for e in mins["teams_at_risk"]
                  if e["team"] == "Team 2" and e["stat"] == "IP"]
    assert len(ip_entries) == 1
    assert ip_entries[0]["below"] is False
    assert ip_entries[0]["rule"] == "Midgets"

    ab_entries = [e for e in mins["teams_at_risk"]
                  if e["team"] == "Team 3" and e["stat"] == "AB"]
    assert len(ab_entries) == 1
    assert ab_entries[0]["below"] is True
    assert ab_entries[0]["rule"] == "REHAB"

    # Comfortably-clear teams are not flagged.
    assert not any(e["team"] == "Team 1" for e in mins["teams_at_risk"])


def test_at_risk_detection_league_scope():
    teams = _synthetic_league(4)
    for line in teams.values():
        line["_ip"] = 230.0     # league total 920: within 5% above 900

    mins = sf.check_qualifying_minimums(teams)
    assert mins["voided_categories"] == []   # still above the minimum
    league_ip = [e for e in mins["league_at_risk"] if e["stat"] == "IP"]
    assert len(league_ip) == 1
    assert league_ip[0]["below"] is False
    assert league_ip[0]["projected"] == pytest.approx(920.0)
