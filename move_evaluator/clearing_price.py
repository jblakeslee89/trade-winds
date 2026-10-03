"""
clearing_price.py — Market clearing-price model for AYRL FAAB adds.

The observed data (bid_history.build_bid_training_frame) is a set of
WINNING bids: each row is the price at which the market actually cleared
for one player on one waiver run.  So instead of predicting a single
point estimate, this module models the DISTRIBUTION of the clearing
price directly with three quantile gradient-boosting regressors
(alpha = 0.25 / 0.50 / 0.90).

Feature set (compact and honest at n ~ 1,200):
  week        week of season 1-26 (bid aggression drifts over the year)
  adp_score   NFBC ADP mapped to 0-1 quality score (1.0 = pick #1).
              Contemporaneous-only, so it is NaN for 2021-2025 rows;
              HistGradientBoosting handles NaN natively (missing values
              are routed down their own branch, which doubles as a
              "no market signal" indicator).
  pos_SP      1 if the player is a starting pitcher tier
  pos_RP      1 if reliever tier
  is_closer   1 if listed as CL/CLOSER.  NOTE: constant 0 in current
              history (CBS lists closers as RP), so the trees ignore it
              today; it activates automatically if future scrapes carry
              the CL tag.
  is_recent   1 for 2025+ seasons (market-regime indicator)

Deliberately EXCLUDED:
  - team one-hots: teams matter for WHO wins, not what it clears at
  - nfbc_ownership: present on 0 of ~1,200 historical rows
  - is_call_up: historical rows carry no call-up label, so the flag
    cannot be learned

Since the 2026 audit this model is used only by the frozen ABM wire bots;
the move screen shows move_value.bid_reference instead.

Evaluation: season-grouped CV (GroupKFold by year) reporting pinball
loss per quantile and empirical coverage (fraction of held-out winning
bids at or under each predicted quantile; targets 0.25 / 0.50 / 0.90).

Public API:
    predict_clearing_price(nfbc_adp=..., position_tier=..., ...) -> dict
        {"p25": float, "p50": float, "p90": float,
         "n_train": int, "engine": "quantile_gbm" | "heuristic",
         "coverage": {...from CV...}}
    ClearingPriceModel.train_and_save(df)   # retrain from a bid frame
    get_clearing_price_model()              # cached singleton
"""

from __future__ import annotations

import json
import pickle
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from bid_history import BID_MIN, BID_MAX

BASE_DIR   = Path(__file__).parent
MODELS_DIR = BASE_DIR / "models"
MODEL_PATH = MODELS_DIR / "clearing_price_model.pkl"
META_PATH  = MODELS_DIR / "clearing_price_meta.json"

# Quantiles of the winning-bid distribution we model.
QUANTILES: dict[str, float] = {"p25": 0.25, "p50": 0.50, "p90": 0.90}

FEATURE_COLS = ["week", "adp_score", "pos_SP", "pos_RP", "is_closer", "is_recent"]

# Minimum rows to trust the quantile model over the heuristic prior.
MIN_TRAIN_ROWS = 100

# Recent-market regime cutoff (2025+ treated as the current market).
RECENT_SEASON_CUTOFF = 2025

# Marginal quantiles of AYRL winning bids 2021-2026 (used by the
# heuristic fallback as a base prior; see build_bid_training_frame).
_MARGINAL_PRIOR = {"p25": 2.0, "p50": 3.0, "p90": 12.0}


# ---------------------------------------------------------------------------
# Feature engineering
# ---------------------------------------------------------------------------

def _adp_to_score(adp) -> float:
    """Map NFBC ADP (1-300+) to a 0-1 quality score; NaN stays NaN."""
    adp = pd.to_numeric(pd.Series([adp]), errors="coerce").iloc[0]
    if pd.isna(adp) or adp <= 0:
        return float("nan")
    return float(np.clip(1.0 - (np.clip(adp, 1, 300) - 1) / 299, 0.0, 1.0))


def _build_feature_matrix(df: pd.DataFrame) -> pd.DataFrame:
    """Build the compact market feature matrix from a bid_history frame."""
    X = pd.DataFrame(index=df.index)

    week = pd.to_numeric(df.get("week", pd.Series(dtype=float)), errors="coerce")
    X["week"] = week.clip(1, 26)  # NaN allowed (HGB native missing support)

    adp = pd.to_numeric(df.get("nfbc_adp", pd.Series(dtype=float)), errors="coerce")
    X["adp_score"] = 1.0 - (adp.clip(1, 300) - 1) / 299  # NaN preserved

    tier = df.get("position_tier", pd.Series("UT", index=df.index))
    X["pos_SP"] = (tier == "SP").astype(int)
    X["pos_RP"] = (tier == "RP").astype(int)

    X["is_closer"] = (
        pd.to_numeric(df.get("is_closer", pd.Series(0, index=df.index)), errors="coerce")
        .fillna(0).astype(int)
    )

    year = pd.to_numeric(df.get("year", pd.Series(dtype=float)), errors="coerce")
    X["is_recent"] = (year >= RECENT_SEASON_CUTOFF).fillna(False).astype(int)

    return X[FEATURE_COLS]


def _build_single_row(
    nfbc_adp: Optional[float] = None,
    position_tier: str = "UT",
    is_closer: int = 0,
    week: Optional[int] = None,
    year: Optional[int] = None,
) -> pd.DataFrame:
    """One prediction row, mirroring _build_feature_matrix."""
    if year is None:
        year = datetime.now().year
    row = {
        "week":      float(np.clip(week, 1, 26)) if week is not None else float("nan"),
        "adp_score": _adp_to_score(nfbc_adp),
        "pos_SP":    int(position_tier == "SP"),
        "pos_RP":    int(position_tier == "RP"),
        "is_closer": int(bool(is_closer)),
        "is_recent": int(year >= RECENT_SEASON_CUTOFF),
    }
    return pd.DataFrame([row])[FEATURE_COLS]


# ---------------------------------------------------------------------------
# Heuristic fallback prior
# ---------------------------------------------------------------------------

def _heuristic_quantiles(
    nfbc_adp: Optional[float] = None,
    is_closer: int = 0,
) -> dict[str, float]:
    """
    Crude prior used when the quantile model cannot train.

    Starts from the 2021-2026 marginal quantiles of winning bids
    (p25=2, p50=3, p90=12) and widens with ADP-implied demand:
    a top-of-draft player (adp_score ~ 1.0) prices near the historical
    elite-add range, an unranked player stays at the marginal prior.
    """
    score = _adp_to_score(nfbc_adp)
    demand = 0.0 if np.isnan(score) else score
    q = {
        "p25": _MARGINAL_PRIOR["p25"] + 4.0 * demand,
        "p50": _MARGINAL_PRIOR["p50"] + 20.0 * demand,
        "p90": _MARGINAL_PRIOR["p90"] + 60.0 * demand,
    }
    if is_closer:
        # SV scarcity premium (AYRL history: closer runs spark bid wars)
        q = {k: v * 1.25 for k, v in q.items()}
    return q


# ---------------------------------------------------------------------------
# Model class
# ---------------------------------------------------------------------------

class ClearingPriceModel:
    """Three-quantile HistGradientBoosting model of AYRL clearing prices."""

    def __init__(
        self,
        models: Optional[dict],       # {"p25": fitted, "p50": ..., "p90": ...} or None
        n_train: int,
        coverage: Optional[dict] = None,
        trained_at: Optional[str] = None,
    ):
        self.models     = models
        self.n_train    = n_train
        self.coverage   = coverage or {}
        self.trained_at = trained_at

    # -- persistence --------------------------------------------------

    def save(self, path: Optional[Path] = None) -> None:
        path = path or MODEL_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f)
        # Version metadata beside the pickle (human-readable provenance)
        try:
            import sklearn
            meta = {
                "trained_at":      self.trained_at,
                "n_rows":          self.n_train,
                "sklearn_version": sklearn.__version__,
                "features":        FEATURE_COLS,
                "quantiles":       QUANTILES,
                "cv":              self.coverage,
            }
            meta_path = META_PATH if path == MODEL_PATH else path.with_suffix(".meta.json")
            with open(meta_path, "w") as f:
                json.dump(meta, f, indent=2)
        except Exception as e:  # metadata is best-effort
            warnings.warn(f"[clearing_price] Could not write metadata: {e}")

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "ClearingPriceModel":
        """Load persisted model, training from history if missing."""
        path = path or MODEL_PATH
        if path.exists():
            try:
                with open(path, "rb") as f:
                    obj = pickle.load(f)
                if isinstance(obj, cls):
                    return obj
            except Exception as e:
                warnings.warn(f"[clearing_price] Failed to load {path}: {e}. Retraining.")

        try:
            from bid_history import build_bid_training_frame
            df = build_bid_training_frame()
            if not df.empty and len(df) >= MIN_TRAIN_ROWS:
                return cls.train_and_save(df, path=path)
        except Exception as e:
            warnings.warn(f"[clearing_price] Could not build training data: {e}.")

        return cls.heuristic_placeholder()

    @classmethod
    def heuristic_placeholder(cls) -> "ClearingPriceModel":
        """Model that answers from the heuristic prior only."""
        return cls(models=None, n_train=0)

    # -- training ------------------------------------------------------

    @classmethod
    def train_and_save(
        cls,
        df: pd.DataFrame,
        path: Optional[Path] = None,
    ) -> "ClearingPriceModel":
        """
        Fit the three quantile models on a bid_history frame, run
        season-grouped CV (pinball loss + empirical coverage per
        quantile), and persist model + metadata.
        """
        path = path or MODEL_PATH
        if df is None or df.empty or len(df) < MIN_TRAIN_ROWS:
            n = 0 if df is None else len(df)
            warnings.warn(
                f"[clearing_price] Only {n} rows (need {MIN_TRAIN_ROWS}+); "
                "keeping heuristic fallback."
            )
            return cls.heuristic_placeholder()

        from sklearn.ensemble import HistGradientBoostingRegressor
        from sklearn.metrics import mean_pinball_loss
        from sklearn.model_selection import GroupKFold

        y = df["units_bid"].clip(BID_MIN, BID_MAX).astype(float).values
        X = _build_feature_matrix(df)

        def _make(q: float) -> HistGradientBoostingRegressor:
            return HistGradientBoostingRegressor(
                loss             = "quantile",
                quantile         = q,
                max_iter         = 200,
                max_depth        = 3,
                learning_rate    = 0.06,
                min_samples_leaf = 20,
                l2_regularization = 1.0,
                random_state     = 42,
            )

        # --- Season-grouped CV: pinball loss + coverage per quantile ---
        cv_metrics: dict[str, dict] = {}
        try:
            groups = (
                pd.to_numeric(df.get("year", pd.Series(index=df.index)), errors="coerce")
                .fillna(-1).astype(int).values
            )
            n_groups = len(set(groups))
            if n_groups >= 2:
                n_folds = min(5, n_groups)
                cv_desc = f"GroupKFold({n_folds}) by season"
                preds = {name: np.full(len(y), np.nan) for name in QUANTILES}
                for tr_idx, te_idx in GroupKFold(n_splits=n_folds).split(X, y, groups):
                    for name, q in QUANTILES.items():
                        m = _make(q)
                        m.fit(X.iloc[tr_idx], y[tr_idx])
                        preds[name][te_idx] = m.predict(X.iloc[te_idx])
                for name, q in QUANTILES.items():
                    p = np.clip(preds[name], BID_MIN, BID_MAX)
                    cv_metrics[name] = {
                        "pinball":  round(float(mean_pinball_loss(y, p, alpha=q)), 3),
                        "coverage": round(float(np.mean(y <= p)), 3),
                        "target":   q,
                    }
                cv_metrics["cv"] = cv_desc
        except Exception as e:
            warnings.warn(f"[clearing_price] CV failed (non-fatal): {e}")

        # --- Final fit on all rows ---
        models = {}
        for name, q in QUANTILES.items():
            m = _make(q)
            m.fit(X, y)
            models[name] = m

        instance = cls(
            models     = models,
            n_train    = len(df),
            coverage   = cv_metrics,
            trained_at = datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        instance.save(path)

        if cv_metrics:
            parts = [
                f"{name}: pinball {cv_metrics[name]['pinball']}, "
                f"cov {cv_metrics[name]['coverage']:.2f}/{q:.2f}"
                for name, q in QUANTILES.items() if name in cv_metrics
            ]
            print(
                f"[clearing_price] Trained on {len(df)} rows | "
                f"{cv_metrics.get('cv', '')} | " + " | ".join(parts)
            )
        else:
            print(f"[clearing_price] Trained on {len(df)} rows (no CV metrics)")

        return instance

    # -- inference -----------------------------------------------------

    def predict(
        self,
        nfbc_adp: Optional[float] = None,
        position_tier: str = "UT",
        is_closer: int = 0,
        week: Optional[int] = None,
        year: Optional[int] = None,
    ) -> dict:
        """
        Predict the clearing-price distribution for one player.

        Returns:
            {"p25": float, "p50": float, "p90": float,
             "n_train": int, "engine": "quantile_gbm" | "heuristic",
             "coverage": {...season-grouped CV metrics...}}
        """
        engine = "quantile_gbm"
        if self.models is None or self.n_train < MIN_TRAIN_ROWS:
            q = _heuristic_quantiles(nfbc_adp=nfbc_adp, is_closer=is_closer)
            engine = "heuristic"
        else:
            try:
                row = _build_single_row(
                    nfbc_adp=nfbc_adp, position_tier=position_tier,
                    is_closer=is_closer, week=week, year=year,
                )
                q = {name: float(m.predict(row)[0]) for name, m in self.models.items()}
            except Exception as e:
                warnings.warn(f"[clearing_price] predict failed: {e}. Using heuristic.")
                q = _heuristic_quantiles(nfbc_adp=nfbc_adp, is_closer=is_closer)
                engine = "heuristic"

        # Clip to the legal bid range, then enforce p25 <= p50 <= p90 by
        # sorting (quantile GBMs can cross; sorting is the standard guard).
        vals = sorted(float(np.clip(v, BID_MIN, BID_MAX)) for v in
                      (q["p25"], q["p50"], q["p90"]))
        return {
            "p25":      vals[0],
            "p50":      vals[1],
            "p90":      vals[2],
            "n_train":  self.n_train,
            "engine":   engine,
            "coverage": dict(self.coverage),
        }


# ---------------------------------------------------------------------------
# Cached singleton + convenience API
# ---------------------------------------------------------------------------

_clearing_cache: Optional[ClearingPriceModel] = None


def get_clearing_price_model() -> ClearingPriceModel:
    """Return a cached ClearingPriceModel, loading/training on first call."""
    global _clearing_cache
    if _clearing_cache is None:
        _clearing_cache = ClearingPriceModel.load()
    return _clearing_cache


def invalidate_clearing_price_cache() -> None:
    """Force reload on next get_clearing_price_model() (after retraining)."""
    global _clearing_cache
    _clearing_cache = None


def predict_clearing_price(
    nfbc_adp: Optional[float] = None,
    position_tier: str = "UT",
    is_closer: int = 0,
    week: Optional[int] = None,
    year: Optional[int] = None,
) -> dict:
    """
    Convenience wrapper: predict the AYRL clearing-price distribution
    for a player using the cached model (heuristic fallback if the model
    cannot train).  See ClearingPriceModel.predict for the return shape.
    """
    return get_clearing_price_model().predict(
        nfbc_adp=nfbc_adp, position_tier=position_tier,
        is_closer=is_closer, week=week, year=year,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    # Import through the module namespace so the pickle references
    # clearing_price.ClearingPriceModel, not __main__.ClearingPriceModel
    # (a __main__-pickled model cannot be loaded by importers).
    import clearing_price as _cp

    if "--retrain" in sys.argv:
        from bid_history import build_bid_training_frame
        print("Building training data from CBS history...")
        df = build_bid_training_frame()
        model = _cp.ClearingPriceModel.train_and_save(df)
    else:
        model = _cp.get_clearing_price_model()

    print(f"\nEngine:  {'quantile_gbm' if model.models else 'heuristic'}")
    print(f"Rows:    {model.n_train}")
    if model.coverage:
        print(f"CV:      {json.dumps(model.coverage, indent=2)}")

    print("\nExample clearing prices:")
    cases = [
        ("Median-quality add (no ADP, SP, wk 14)",
         dict(position_tier="SP", week=14)),
        ("Elite closer (ADP 120, RP/CL, wk 14)",
         dict(nfbc_adp=120.0, position_tier="RP", is_closer=1, week=14)),
        ("Hyped call-up (ADP 188, MI, wk 14)",
         dict(nfbc_adp=188.0, position_tier="MI", week=14)),
    ]
    for label, kw in cases:
        out = model.predict(**kw)
        print(f"  {label:45s} p25={out['p25']:.1f}  p50={out['p50']:.1f}  p90={out['p90']:.1f}")
