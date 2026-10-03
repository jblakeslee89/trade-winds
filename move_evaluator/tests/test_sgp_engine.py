"""Tests for sgp_engine.py methodology fixes (July 2026 review).

Covers three defects:
  1. The AVG marginal was PA-weighted; batting average is a per-AB stat, so
     walk-heavy hitters got ~10% too much AVG credit. Now AB-weighted, with
     a documented PA-based fallback (PA * league AB/PA) when AB is missing.
  2. team_ab_full / team_ip_full were hardcoded inline (5500 / 1440). Now
     resolved from league_config (TEAM_AB_FULL / TEAM_IP_FULL), cached at
     first use, with a round-to-nearest-10 deadband.
  3. The league_config-import-failure fallback pool for rate baselines used
     ROSTER_SPOTS * N_TEAMS (276) hitters, counting pitcher slots as hitters.
     Now BAT_ROSTER_SPOTS * N_TEAMS / PIT_ROSTER_SPOTS * N_TEAMS.
"""

import sys
from pathlib import Path

import pandas as pd
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sgp_engine  # noqa: E402


DENOMS = sgp_engine._FALLBACK_SGP_DENOMINATORS

# Pin rate baselines so tests don't depend on live projection files
BASELINES = {"avg": 0.251, "era": 3.90, "whip": 1.225}


@pytest.fixture
def pinned_baselines():
    """Pin the rate-baseline cache to known values, restore afterwards."""
    saved = dict(sgp_engine._rate_baseline_cache)
    sgp_engine._rate_baseline_cache = dict(BASELINES)
    yield
    sgp_engine._rate_baseline_cache = saved


# ---------------------------------------------------------------------------
# Defect 1: AVG marginal is AB-weighted, not PA-weighted
# ---------------------------------------------------------------------------

def test_avg_marginal_uses_ab_not_pa(pinned_baselines):
    """Identical AVG and PA but more AB => larger AVG impact (above baseline)."""
    free_swinger = {"avg": 0.300, "pa": 600, "ab": 570,
                    "hr": 0, "rbi": 0, "r": 0, "sb": 0}
    walk_heavy = {"avg": 0.300, "pa": 600, "ab": 480,
                  "hr": 0, "rbi": 0, "r": 0, "sb": 0}

    sgp_fs = sgp_engine.compute_player_sgp(free_swinger, DENOMS, side="batting")
    sgp_wh = sgp_engine.compute_player_sgp(walk_heavy, DENOMS, side="batting")

    assert sgp_fs["avg"] > 0
    assert sgp_wh["avg"] > 0
    # More AB at the same above-baseline AVG moves team BA more
    assert sgp_fs["avg"] > sgp_wh["avg"]
    # And proportionally: the ratio should track the AB ratio (570/480)
    assert sgp_fs["avg"] / sgp_wh["avg"] == pytest.approx(570 / 480, rel=0.02)


def test_avg_marginal_below_baseline_more_ab_hurts_more(pinned_baselines):
    """Below the baseline, more AB means a MORE negative AVG impact."""
    heavy_ab = {"avg": 0.220, "pa": 600, "ab": 570}
    light_ab = {"avg": 0.220, "pa": 600, "ab": 480}

    sgp_heavy = sgp_engine.compute_player_sgp(heavy_ab, DENOMS, side="batting")
    sgp_light = sgp_engine.compute_player_sgp(light_ab, DENOMS, side="batting")

    assert sgp_heavy["avg"] < sgp_light["avg"] < 0


def test_avg_marginal_pa_fallback_when_ab_missing(pinned_baselines):
    """Rows missing AB fall back to PA * _AB_PER_PA_FALLBACK, not raw PA."""
    no_ab = {"avg": 0.300, "pa": 600}
    with_equivalent_ab = {
        "avg": 0.300, "pa": 600,
        "ab": 600 * sgp_engine._AB_PER_PA_FALLBACK,
    }

    sgp_no_ab = sgp_engine.compute_player_sgp(no_ab, DENOMS, side="batting")
    sgp_equiv = sgp_engine.compute_player_sgp(with_equivalent_ab, DENOMS, side="batting")

    assert sgp_no_ab["avg"] == pytest.approx(sgp_equiv["avg"], abs=0.002)
    # No AB and no PA: zero out
    sgp_nothing = sgp_engine.compute_player_sgp({"avg": 0.300}, DENOMS, side="batting")
    assert sgp_nothing["avg"] == 0.0


# ---------------------------------------------------------------------------
# Defect 2: team AB / IP totals come from league_config, cached, deadbanded
# ---------------------------------------------------------------------------

def test_team_totals_are_sane():
    ab, ip = sgp_engine._get_team_totals()
    # Plausible range: per-team AB and IP backed out of AYRL category totals
    # (2026 audit, audit/2026/valuation T1_6): AB 6,455-7,975, IP 966-1,473.
    assert 6400 < ab < 8000
    assert 950 < ip < 1500
    # Deadband: rounded to the nearest 10
    assert ab % 10 == 0
    assert ip % 10 == 0


def test_team_totals_match_league_config():
    from league_config import TEAM_AB_FULL, TEAM_IP_FULL
    ab, ip = sgp_engine._get_team_totals()
    assert ab == round(TEAM_AB_FULL / 10.0) * 10.0
    assert ip == round(TEAM_IP_FULL / 10.0) * 10.0


def test_team_totals_cached():
    ab1, ip1 = sgp_engine._get_team_totals()
    assert sgp_engine._team_totals_cache  # populated after first call
    ab2, ip2 = sgp_engine._get_team_totals()
    assert (ab1, ip1) == (ab2, ip2)


# ---------------------------------------------------------------------------
# Defect 3: rate-baseline fallback pool sizes (hitter slots only)
# ---------------------------------------------------------------------------

def test_fallback_pool_split_math():
    """Fallback pool sizes must reflect the hitter/pitcher roster split."""
    assert sgp_engine.BAT_ROSTER_SPOTS + sgp_engine.PIT_ROSTER_SPOTS \
        == sgp_engine.ROSTER_SPOTS
    assert sgp_engine.BAT_ROSTER_SPOTS * sgp_engine.N_TEAMS == 168
    assert sgp_engine.PIT_ROSTER_SPOTS * sgp_engine.N_TEAMS == 108


def test_fallback_pool_sizes_used_without_league_config(monkeypatch):
    """With league_config unavailable, baselines use the 168/108 pools.

    Synthetic pools: the top 168 hitters by PA all hit .300 and the top 108
    pitchers by IP all post a 3.00 ERA; everyone past those cutoffs is much
    worse. If the old buggy pool sizes (276 hitters / 120 pitchers) were
    still in play, the tail players would drag the baselines away from the
    top-group values.
    """
    monkeypatch.setattr(sgp_engine, "_HAS_LEAGUE_CONFIG", False)
    saved = dict(sgp_engine._rate_baseline_cache)
    sgp_engine._rate_baseline_cache = {}
    try:
        n_top_bat, n_tail_bat = 168, 150
        bat = pd.DataFrame({
            "pa":  [600.0] * n_top_bat + [150.0] * n_tail_bat,
            "avg": [0.300] * n_top_bat + [0.200] * n_tail_bat,
        })
        n_top_pit, n_tail_pit = 108, 100
        pit = pd.DataFrame({
            "ip":   [180.0] * n_top_pit + [30.0] * n_tail_pit,
            "era":  [3.00] * n_top_pit + [5.00] * n_tail_pit,
            "whip": [1.10] * n_top_pit + [1.50] * n_tail_pit,
        })

        baselines = sgp_engine._compute_rate_baselines(
            batting_df=bat, pitching_df=pit
        )
        assert baselines["avg"] == pytest.approx(0.300)
        assert baselines["era"] == pytest.approx(3.00)
        assert baselines["whip"] == pytest.approx(1.10)
    finally:
        sgp_engine._rate_baseline_cache = saved
