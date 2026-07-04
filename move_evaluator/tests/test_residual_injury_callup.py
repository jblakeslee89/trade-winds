"""
Tests for the July 2026 methodology fixes:

  DEFECT 6 — Injury double-discount. Projections already embed
  league-average durability; pa_confidence now applies only a RESIDUAL
  discount for risk beyond the league baseline, capped at ~10%.

  DEFECT 8 — Call-up misdetection. evaluator._is_prospect_callup requires
  BOTH market interest (NFBC ADP < 300) AND the absence of an established
  MLB track record (low YTD PA/IP, age <= 26 when known), instead of the
  old ADP-only rule.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pa_confidence import (
    _INJURY_DISCOUNT_CAP,
    _injury_discount_fallback,
    assess_batter_confidence,
    assess_pitcher_confidence,
    residual_injury_discount,
)


BASELINE = 0.43  # league-average full-season P(IL event); pinned for determinism


# ---------------------------------------------------------------------------
# DEFECT 6a — clean-history player gets ~zero discount
# ---------------------------------------------------------------------------

class TestResidualDiscountCleanHistory:
    def test_at_or_below_baseline_no_discount(self):
        # Clean history: p_event at or below the league-average expectation
        # that projections already price in -> no additional haircut.
        for p_event in (0.20, 0.35, 0.43):
            mult = residual_injury_discount(
                p_event, 0.38, p_baseline_season=BASELINE
            )
            assert mult == 1.0

    def test_clean_batter_keeps_full_pa(self):
        il_prob = {
            "p_event_ros": 0.35,
            "missed_frac_dist": {"quantiles": [], "mean": 0.32},
        }
        conf = assess_batter_confidence(
            600, injury_risk_score=3.4, position="CF", il_prob=il_prob
        )
        assert conf.adjusted_pa == 600
        assert not any("discount" in f.lower() for f in conf.factors)

    def test_missing_inputs_no_discount(self):
        # Never guess a haircut when the IL-probability inputs are absent.
        assert residual_injury_discount(None, 0.38) == 1.0
        assert residual_injury_discount(0.65, None) == 1.0


# ---------------------------------------------------------------------------
# DEFECT 6b — multi-stint player: small, capped, and below the old formula
# ---------------------------------------------------------------------------

class TestResidualDiscountMultiStint:
    def test_two_stint_pitcher_single_digit_discount(self):
        # Two-stint pitcher: panel bucket P|2 gives p_event ~0.55-0.65 vs the
        # 0.43 baseline; pitcher missed-fraction mean ~0.43.
        mult = residual_injury_discount(0.65, 0.43, p_baseline_season=BASELINE)
        haircut = 1.0 - mult
        # Bounded by the cap
        assert haircut <= _INJURY_DISCOUNT_CAP + 1e-9
        # Nonzero but single-digit percent
        assert 0.0 < haircut < 0.10 or haircut == pytest.approx(
            min(_INJURY_DISCOUNT_CAP, (0.65 - BASELINE) * 0.43)
        )
        # Exact residual formula
        assert haircut == pytest.approx(
            min(_INJURY_DISCOUNT_CAP, (0.65 - BASELINE) * 0.43)
        )
        # Much smaller than the old flat formula gave a high-risk player
        # (risk 7-8 -> 22%, risk 9-10 -> 35%)
        assert haircut < 0.22

    def test_extreme_risk_hits_cap(self):
        # p_event at the model clamp ceiling with a long expected miss:
        # the discount saturates at the cap instead of running to 35%.
        mult = residual_injury_discount(0.90, 0.43, p_baseline_season=BASELINE)
        assert mult == pytest.approx(1.0 - _INJURY_DISCOUNT_CAP)

    def test_window_scaling_consistent(self):
        # The baseline rescales with the same constant-hazard identity as
        # p_event: at a half-season window, baseline = 1 - (1 - 0.43) ** 0.5.
        w = 0.5
        p_base_w = 1.0 - (1.0 - BASELINE) ** w
        p_event_w = p_base_w + 0.10
        mult = residual_injury_discount(
            p_event_w, 0.40, window_fraction=w, p_baseline_season=BASELINE
        )
        assert (1.0 - mult) == pytest.approx(0.10 * 0.40)

    def test_multi_stint_pitcher_ip_adjustment(self):
        il_prob = {
            "p_event_ros": 0.65,
            "missed_frac_dist": {"quantiles": [], "mean": 0.43},
        }
        conf = assess_pitcher_confidence(
            180.0, gs=30, g=31, injury_risk_score=7.2,
            position="SP", il_prob=il_prob,
        )
        expected = 180.0 * (1.0 - min(_INJURY_DISCOUNT_CAP, (0.65 - BASELINE) * 0.43))
        # Baseline may be the artifact rate (0.4312) rather than 0.43;
        # allow a small tolerance.
        assert conf.adjusted_ip == pytest.approx(expected, abs=0.5)
        # Old formula at risk 7.2 would have cut 22% -> 140.4 IP
        assert conf.adjusted_ip > 180.0 * 0.78

    def test_fallback_residual_on_risk_score(self):
        # Without il_prob the assessor uses the risk-score fallback:
        # only the excess above league-average risk (~4) discounts.
        assert _injury_discount_fallback(3.4) == 1.0
        assert _injury_discount_fallback(4.0) == 1.0
        assert _injury_discount_fallback(6.0) == pytest.approx(0.97)
        assert _injury_discount_fallback(10.0) == pytest.approx(0.91)
        # Old formula for risk 7.8 was 0.78 (22%); fallback stays single-digit
        assert _injury_discount_fallback(7.8) > 0.90


# ---------------------------------------------------------------------------
# DEFECT 8 — call-up detection
# ---------------------------------------------------------------------------

class TestProspectCallupDetection:
    YEAR = 1999  # synthetic cache year; never collides with real data

    def _patch(self, mapping):
        import evaluator
        evaluator._actuals_pt_cache[self.YEAR] = mapping

    def teardown_method(self, method):
        import evaluator
        evaluator._actuals_pt_cache.pop(self.YEAR, None)

    def test_veteran_with_ytd_pa_not_callup(self):
        from evaluator import _is_prospect_callup, _normalize_input_name
        self._patch({
            _normalize_input_name("Vet Hitter"): {"pa": 300.0, "ip": 0.0, "age": 31.0},
        })
        assert _is_prospect_callup("Vet Hitter", 150.0, year=self.YEAR) is False

    def test_young_player_with_10_pa_is_callup(self):
        from evaluator import _is_prospect_callup, _normalize_input_name
        self._patch({
            _normalize_input_name("Hot Prospect"): {"pa": 10.0, "ip": 0.0, "age": 22.0},
        })
        assert _is_prospect_callup("Hot Prospect", 150.0, year=self.YEAR) is True

    def test_unlisted_player_unknown_age_is_callup(self):
        # A true call-up has no actuals row at all (0 PA/IP) and is often
        # absent from the IL panel index (unknown age): still a call-up.
        from evaluator import _is_prospect_callup
        self._patch({})
        assert _is_prospect_callup("Zz Nonexistent Rookieface", 120.0,
                                   year=self.YEAR) is True

    def test_old_low_pt_veteran_not_callup(self):
        # Injured/dropped veteran: low YTD volume but age > 26.
        from evaluator import _is_prospect_callup, _normalize_input_name
        self._patch({
            _normalize_input_name("Old Timer"): {"pa": 40.0, "ip": 0.0, "age": 33.0},
        })
        assert _is_prospect_callup("Old Timer", 150.0, year=self.YEAR) is False

    def test_veteran_pitcher_with_ip_not_callup(self):
        from evaluator import _is_prospect_callup, _normalize_input_name
        self._patch({
            _normalize_input_name("Vet Arm"): {"pa": 0.0, "ip": 85.0, "age": 29.0},
        })
        assert _is_prospect_callup("Vet Arm", 200.0, year=self.YEAR) is False

    def test_high_adp_never_callup(self):
        from evaluator import _is_prospect_callup
        self._patch({})
        assert _is_prospect_callup("Anyone", 450.0, year=self.YEAR) is False
        assert _is_prospect_callup("Anyone", None, year=self.YEAR) is False

    def test_missing_actuals_falls_back_to_adp_rule(self):
        # None in the cache = neither actuals file readable -> old ADP-only rule.
        from evaluator import _is_prospect_callup
        self._patch(None)
        assert _is_prospect_callup("Somebody", 150.0, year=self.YEAR) is True
        assert _is_prospect_callup("Somebody", 350.0, year=self.YEAR) is False

    def test_real_actuals_loader_reads_disk(self):
        # Integration: the 2026 actuals exist in this repo; the loader must
        # return a populated mapping with pa/ip/age keys.
        from evaluator import _load_current_actuals_pt
        pt = _load_current_actuals_pt(2026)
        assert pt is not None and len(pt) > 100
        sample = next(iter(pt.values()))
        assert set(sample.keys()) == {"pa", "ip", "age"}
