"""
Tests for the likely-to-bid threshold used by assess_opponent_impact.

The threshold is the market clearing p25 when the clearing-price model
supplies one, with a legacy 3.0-unit floor as the fallback.
"""

from evaluator import _bid_threshold_from_clearing


def test_uses_clearing_p25_when_present():
    clearing = {"p25": 4.2, "p50": 8.0, "p90": 20.0, "engine": "quantile_gbm"}
    assert _bid_threshold_from_clearing(clearing) == 4.2


def test_fallback_when_clearing_missing():
    assert _bid_threshold_from_clearing(None) == 3.0


def test_fallback_when_clearing_empty():
    assert _bid_threshold_from_clearing({}) == 3.0


def test_fallback_when_p25_absent():
    assert _bid_threshold_from_clearing({"p50": 8.0}) == 3.0


def test_fallback_when_p25_zero_or_invalid():
    assert _bid_threshold_from_clearing({"p25": 0}) == 3.0
    assert _bid_threshold_from_clearing({"p25": None}) == 3.0
    assert _bid_threshold_from_clearing({"p25": "bad"}) == 3.0
