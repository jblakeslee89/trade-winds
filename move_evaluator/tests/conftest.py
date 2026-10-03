"""Keep tests away from production model files.

An earlier test run retrained the bid and clearing-price models in place and
rewrote the tracked models/*_meta.json files. Every test now sees model paths
inside a temporary folder; a model a test needs is trained there.
"""

import pytest


@pytest.fixture(autouse=True)
def _isolated_model_files(monkeypatch, tmp_path):
    import bid_model
    import clearing_price
    import injury_model

    models = tmp_path / "models"
    models.mkdir()
    monkeypatch.setattr(bid_model, "MODELS_DIR", models)
    monkeypatch.setattr(bid_model, "MODEL_PATH", models / "bid_model.pkl")
    monkeypatch.setattr(bid_model, "META_PATH", models / "bid_model_meta.json")
    monkeypatch.setattr(clearing_price, "MODELS_DIR", models)
    monkeypatch.setattr(clearing_price, "MODEL_PATH", models / "clearing_price_model.pkl")
    monkeypatch.setattr(clearing_price, "META_PATH", models / "clearing_price_meta.json")
    monkeypatch.setattr(injury_model, "MODELS_DIR", models)
    monkeypatch.setattr(injury_model, "MODEL_PATH", models / "injury_risk_model.pkl")
