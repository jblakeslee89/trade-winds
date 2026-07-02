"""Tests for clearing_price.py and its faab_forecast/bid_model consumers.

Covers:
  (a) quantile monotonicity (p25 <= p50 <= p90) across a feature grid
  (b) heuristic fallback engine when training data is absent
  (c) faab_forecast range consistency with the quantile model
  (d) season-grouped CV coverage within sanity bands on real data
  (e) per-team bid rescale consistency with the clearing p50
"""

import sys
import warnings
from pathlib import Path

import pandas as pd
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clearing_price import (  # noqa: E402
    ClearingPriceModel,
    MIN_TRAIN_ROWS,
    get_clearing_price_model,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real_model():
    """The clearing-price model trained on real league history.

    Loads the persisted pickle (training from history if missing).
    Skips dependent tests if no real data is available on this machine.
    """
    model = get_clearing_price_model()
    if model.models is None:
        pytest.skip("No trained clearing-price model (no league history on disk)")
    return model


FEATURE_GRID = [
    dict(nfbc_adp=adp, position_tier=tier, is_closer=cl, week=wk)
    for adp in (None, 5.0, 50.0, 150.0, 188.0, 300.0, 500.0)
    for tier in ("SP", "RP", "OF", "MI", "UT")
    for cl in (0, 1)
    for wk in (1, 14, 26)
]


# ---------------------------------------------------------------------------
# (a) Quantile monotonicity
# ---------------------------------------------------------------------------

def test_quantile_monotonicity_real_model(real_model):
    for kw in FEATURE_GRID:
        out = real_model.predict(**kw)
        assert out["p25"] <= out["p50"] <= out["p90"], f"crossed quantiles for {kw}: {out}"
        assert 1.0 <= out["p25"] and out["p90"] <= 100.0, f"out of bid range for {kw}: {out}"


def test_quantile_monotonicity_heuristic():
    model = ClearingPriceModel.heuristic_placeholder()
    for kw in FEATURE_GRID:
        out = model.predict(**kw)
        assert out["p25"] <= out["p50"] <= out["p90"], f"crossed quantiles for {kw}: {out}"
        assert 1.0 <= out["p25"] and out["p90"] <= 100.0


# ---------------------------------------------------------------------------
# (b) Fallback engine when training data is absent
# ---------------------------------------------------------------------------

def test_heuristic_engine_when_untrained():
    model = ClearingPriceModel.heuristic_placeholder()
    out = model.predict(nfbc_adp=100.0, position_tier="OF", week=10)
    assert out["engine"] == "heuristic"
    assert out["n_train"] == 0


def test_train_on_empty_frame_returns_heuristic():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = ClearingPriceModel.train_and_save(pd.DataFrame())
    assert model.models is None
    assert model.predict()["engine"] == "heuristic"


def test_train_below_min_rows_returns_heuristic():
    df = pd.DataFrame({
        "units_bid":     [3] * (MIN_TRAIN_ROWS - 1),
        "year":          [2026] * (MIN_TRAIN_ROWS - 1),
        "week":          [10] * (MIN_TRAIN_ROWS - 1),
        "position_tier": ["SP"] * (MIN_TRAIN_ROWS - 1),
        "is_closer":     [0] * (MIN_TRAIN_ROWS - 1),
        "nfbc_adp":      [None] * (MIN_TRAIN_ROWS - 1),
    })
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = ClearingPriceModel.train_and_save(df)
    assert model.models is None


def test_trained_engine_reports_quantile_gbm(real_model):
    out = real_model.predict(nfbc_adp=188.0, position_tier="MI", week=14)
    assert out["engine"] == "quantile_gbm"
    assert out["n_train"] >= MIN_TRAIN_ROWS


# ---------------------------------------------------------------------------
# (c) faab_forecast range consistency with the quantile model
# ---------------------------------------------------------------------------

FORECAST_CASES = [
    dict(player_name="Generic SP Streamer", unit_value=4.0, nfbc_adp=450.0,
         position="SP", is_call_up=False, is_closer=False, month=7, week=14),
    dict(player_name="Elite Closer", unit_value=12.0, nfbc_adp=120.0,
         position="RP", is_call_up=False, is_closer=True, month=7, week=14),
    dict(player_name="Hyped Prospect", unit_value=8.0, nfbc_adp=188.0,
         position="SS", is_call_up=True, is_closer=False, month=7, week=14),
    dict(player_name="No Signal Guy", unit_value=0.0, nfbc_adp=None,
         position="", is_call_up=False, is_closer=False, month=5, week=6),
]


def test_faab_forecast_brackets_headline():
    """p25/p90 (the reported range) must bracket the projected bid."""
    from faab_forecast import faab_forecast
    for kw in FORECAST_CASES:
        fc = faab_forecast(**kw)
        assert fc.bid_range_low <= fc.projected_bid <= fc.bid_range_high, (
            f"{kw['player_name']}: range {fc.bid_range_low}-{fc.bid_range_high} "
            f"does not bracket headline {fc.projected_bid}"
        )
        # Clearing quantiles are exposed and monotone
        assert fc.clearing_p25 <= fc.clearing_p50 <= fc.clearing_p90
        # Headline is the clearing median (rounded)
        assert fc.projected_bid == round(fc.clearing_p50)
        assert fc.engine in ("quantile_gbm", "heuristic")


def test_faab_forecast_preserves_consumer_fields():
    """evaluator.py reads these fields; they must survive the redesign."""
    from faab_forecast import faab_forecast
    fc = faab_forecast(**FORECAST_CASES[2])
    for attr in ("projected_bid", "bid_range_low", "bid_range_high", "confidence",
                 "pct_of_budget", "nfbc_adp", "unit_value", "demand_score",
                 "value_score", "comps", "reasoning"):
        assert hasattr(fc, attr), f"FAABForecast lost field {attr}"
    assert fc.confidence in ("High", "Moderate", "Low")
    for c in fc.comps:
        assert hasattr(c, "player") and hasattr(c, "units_bid")


def test_comps_are_context_only_for_scrubs():
    """A no-demand streamer should not be shown 90-unit elite comps."""
    from faab_forecast import faab_forecast
    fc = faab_forecast(player_name="Waiver Fodder", unit_value=1.0, nfbc_adp=None,
                       position="SP", is_call_up=False, is_closer=False,
                       month=6, week=10)
    assert fc.comps == []


# ---------------------------------------------------------------------------
# (d) CV coverage sanity bands on real data
# ---------------------------------------------------------------------------

def test_cv_coverage_within_sanity_bands(real_model):
    cov = real_model.coverage
    assert cov, "trained model carries no CV metrics"
    p90 = cov["p90"]["coverage"]
    p50 = cov["p50"]["coverage"]
    p25 = cov["p25"]["coverage"]
    assert 0.80 <= p90 <= 0.97, f"p90 coverage {p90} outside [0.80, 0.97]"
    assert 0.35 <= p50 <= 0.65, f"p50 coverage {p50} outside [0.35, 0.65]"
    assert 0.10 <= p25 <= 0.45, f"p25 coverage {p25} outside [0.10, 0.45]"
    for name in ("p25", "p50", "p90"):
        assert cov[name]["pinball"] > 0


def test_prediction_returns_coverage_dict(real_model):
    out = real_model.predict(nfbc_adp=50.0, position_tier="OF", week=12)
    assert "coverage" in out and "p90" in out["coverage"]


# ---------------------------------------------------------------------------
# (e) Per-team bids rescaled to the clearing price
# ---------------------------------------------------------------------------

def test_predict_all_teams_max_matches_clearing_p50(real_model):
    from bid_model import get_bid_model
    bm = get_bid_model()
    if bm.model is None:
        pytest.skip("No trained per-team bid model on disk")

    teams = [{"team": t, "units_remaining": 80} for t in bm.teams[:4]]
    pf = {"nfbc_adp": 188.0, "position_tier": "MI", "is_closer": 0,
          "month": 7, "week": 14, "unit_value_estimate": 8.0}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        det = bm.predict_all_teams_detailed(teams, pf)

    clearing = det["clearing"]
    assert clearing is not None
    bids = [i["predicted_bid"] for i in det["teams"].values()]
    # Max across (uncapped-by-budget) teams should sit at the clearing p50
    assert max(bids) == pytest.approx(min(max(clearing["p50"], 1.0), 80.0), abs=0.01)

    # Flat API returns the same numbers with the legacy shape
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        flat = bm.predict_all_teams(teams, pf)
    assert set(flat) == set(det["teams"])
    for t in flat:
        assert flat[t] == pytest.approx(det["teams"][t]["predicted_bid"])


def test_predict_all_teams_flags_broke_teams(real_model):
    from bid_model import get_bid_model
    bm = get_bid_model()
    if bm.model is None:
        pytest.skip("No trained per-team bid model on disk")

    teams = [
        {"team": bm.teams[0], "units_remaining": 80},
        {"team": bm.teams[1], "units_remaining": 1},
    ]
    pf = {"nfbc_adp": 50.0, "position_tier": "OF", "is_closer": 0,
          "month": 8, "week": 20, "unit_value_estimate": 20.0}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        det = bm.predict_all_teams_detailed(teams, pf)
    p50 = det["clearing"]["p50"]
    rich = det["teams"][bm.teams[0]]
    broke = det["teams"][bm.teams[1]]
    assert rich["can_afford_p50"] == (80 >= p50)
    assert broke["can_afford_p50"] == (1 >= p50)
    # Budget cap still enforced after rescale
    assert broke["predicted_bid"] <= 1.0
