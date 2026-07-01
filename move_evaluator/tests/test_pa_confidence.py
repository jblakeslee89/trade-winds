"""
Tests for pa_confidence.py season_fraction_remaining scaling.

Covers:
  1. Full-season behavior is unchanged when season_fraction_remaining is
     left at its default (1.0).
  2. With fraction 0.5, a partial-season projection (e.g. 280 PA / 90 IP)
     tiers the same as the doubled full-season projection does at 1.0.
"""

import sys
from pathlib import Path

import pytest

# Make move_evaluator importable when running pytest from anywhere
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pa_confidence import (
    assess_batter_confidence,
    assess_pitcher_confidence,
    assess_playing_time,
)


# ---------------------------------------------------------------------------
# 1. Full-season behavior unchanged with default fraction
# ---------------------------------------------------------------------------

class TestFullSeasonUnchanged:
    def test_batter_default_matches_explicit_full_fraction(self):
        base = assess_batter_confidence(600, injury_risk_score=2.0, position="CF")
        expl = assess_batter_confidence(
            600, injury_risk_score=2.0, position="CF",
            season_fraction_remaining=1.0,
        )
        assert base.as_dict == expl.as_dict

    def test_pitcher_default_matches_explicit_full_fraction(self):
        base = assess_pitcher_confidence(
            200.0, gs=32, g=33, injury_risk_score=1.5, position="SP"
        )
        expl = assess_pitcher_confidence(
            200.0, gs=32, g=33, injury_risk_score=1.5, position="SP",
            season_fraction_remaining=1.0,
        )
        assert base.as_dict == expl.as_dict

    def test_batter_full_season_tiers_unchanged(self):
        # Known full-season behavior: 600 PA everyday, 220 PA bench risk
        everyday = assess_batter_confidence(600, injury_risk_score=2.0)
        bench    = assess_batter_confidence(220, injury_risk_score=2.0)
        assert any("Everyday player" in f for f in everyday.factors)
        assert any("Bench/platoon risk" in f for f in bench.factors)

    def test_pitcher_full_season_tiers_unchanged(self):
        ace    = assess_pitcher_confidence(200.0, gs=32, g=33, position="SP")
        fringe = assess_pitcher_confidence(38.0, gs=2, g=60, position="RP")
        assert any("SP workload" in f for f in ace.factors)
        assert any("Fringe RP" in f for f in fringe.factors)


# ---------------------------------------------------------------------------
# 2. Scaled thresholds: fraction 0.5 tiers like doubled volume at 1.0
# ---------------------------------------------------------------------------

class TestScaledThresholds:
    def test_batter_280_pa_at_half_matches_560_pa_full(self):
        half = assess_batter_confidence(
            280, injury_risk_score=2.0, position="CF",
            season_fraction_remaining=0.5,
        )
        full = assess_batter_confidence(
            560, injury_risk_score=2.0, position="CF",
        )
        assert half.confidence_tier == full.confidence_tier
        assert half.confidence_score == full.confidence_score
        # Both should be recognized as everyday players, not bench risks
        assert any("Everyday player" in f for f in half.factors)
        assert not any("Bench/platoon risk" in f for f in half.factors)

    def test_pitcher_90_ip_at_half_matches_180_ip_full(self):
        half = assess_pitcher_confidence(
            90.0, gs=16, g=16, injury_risk_score=1.5, position="SP",
            season_fraction_remaining=0.5,
        )
        full = assess_pitcher_confidence(
            180.0, gs=32, g=32, injury_risk_score=1.5, position="SP",
        )
        assert half.confidence_tier == full.confidence_tier
        assert half.confidence_score == full.confidence_score
        # The July ace must not read as a limited role
        assert not any("Limited SP role" in f for f in half.factors)
        assert any("SP workload" in f for f in half.factors)

    def test_reliever_thresholds_scale(self):
        # 35 IP remaining at half-season = 70 IP full-season pace (high-leverage)
        half = assess_pitcher_confidence(
            35.0, gs=0, g=33, injury_risk_score=3.0, position="CL",
            season_fraction_remaining=0.5,
        )
        full = assess_pitcher_confidence(
            70.0, gs=0, g=66, injury_risk_score=3.0, position="CL",
        )
        assert half.confidence_tier == full.confidence_tier
        assert half.confidence_score == full.confidence_score
        assert any("High-leverage RP" in f for f in half.factors)

    def test_router_passes_fraction_through(self):
        via_router = assess_playing_time(
            side="batting", projected_pa=280, injury_risk_score=2.0,
            position="CF", season_fraction_remaining=0.5,
        )
        direct = assess_batter_confidence(
            280, injury_risk_score=2.0, position="CF",
            season_fraction_remaining=0.5,
        )
        assert via_router.as_dict == direct.as_dict

    def test_fraction_clamped_at_floor(self):
        # A pathological fraction of 0 must not zero out every threshold check
        # (clamped to 0.05); the call should still succeed and return a result.
        res = assess_batter_confidence(
            100, injury_risk_score=2.0, season_fraction_remaining=0.0
        )
        assert res.confidence_tier in ("High", "Moderate", "Low", "Speculative")

    def test_ratio_factors_not_scaled(self):
        # The DC-vs-blend gap is a ratio and must behave identically at any
        # fraction: 200 DC PA vs 280 blend PA is a 0.71 ratio either way.
        half = assess_batter_confidence(
            280, depth_charts_pa=200, injury_risk_score=2.0,
            season_fraction_remaining=0.5,
        )
        assert any("well below blend" in f for f in half.factors)


# ---------------------------------------------------------------------------
# 3. evaluator._season_fraction_remaining
# ---------------------------------------------------------------------------

class TestSeasonFraction:
    def test_fraction_bounds_and_midpoint(self):
        from datetime import date
        from evaluator import _season_fraction_remaining

        # Before the season: full season remaining
        assert _season_fraction_remaining(today=date(2026, 3, 1)) == 1.0
        # After the season: clamped to floor
        assert _season_fraction_remaining(today=date(2026, 10, 15)) == 0.05
        # Rough midpoint (~Jun 26): about half remaining
        mid = _season_fraction_remaining(today=date(2026, 6, 26))
        assert 0.45 <= mid <= 0.55
