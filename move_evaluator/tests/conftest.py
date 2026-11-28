"""Keep tests away from production model files.

An earlier test run retrained the bid and clearing-price models in place and
rewrote the tracked models/*_meta.json files. Every test now sees model paths
inside a temporary folder; a model a test needs is trained there.

The evaluation logs are redirected the same way, and the in-season refresh of
year-to-date stats is switched off so no test downloads anything.
"""

import pytest


@pytest.fixture(autouse=True)
def _isolated_model_files(monkeypatch, tmp_path):
    import clearing_price
    import injury_model

    models = tmp_path / "models"
    models.mkdir()
    monkeypatch.setattr(clearing_price, "MODELS_DIR", models)
    monkeypatch.setattr(clearing_price, "MODEL_PATH", models / "clearing_price_model.pkl")
    monkeypatch.setattr(clearing_price, "META_PATH", models / "clearing_price_meta.json")
    monkeypatch.setattr(injury_model, "MODELS_DIR", models)
    monkeypatch.setattr(injury_model, "MODEL_PATH", models / "injury_risk_model.pkl")


@pytest.fixture(autouse=True)
def _isolated_logs_and_no_downloads(monkeypatch, tmp_path):
    import evaluator
    import move_value

    monkeypatch.setattr(evaluator, "EVAL_LOG", tmp_path / "move_eval_log.jsonl")
    monkeypatch.setattr(evaluator, "FAAB_SGP_LOG", tmp_path / "faab_sgp_log.jsonl")
    monkeypatch.setattr(move_value, "_refresh_actuals", lambda year, side: None)
    move_value._actuals_cache.clear()
