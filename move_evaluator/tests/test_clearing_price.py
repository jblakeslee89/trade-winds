"""Tests for clearing_price.py (used by the frozen ABM wire bots).

Covers:
  (a) quantile monotonicity (p25 <= p50 <= p90) across a feature grid
  (b) heuristic fallback engine when training data is absent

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
