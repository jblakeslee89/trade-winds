"""
bid_model.py — Phase 3: AYRL opponent bid prediction model.

Trains a GradientBoostingRegressor on historical AYRL Add transactions
(loaded via bid_history.py) to predict how many units a given team would
bid on a given player.

Features:
  - units_remaining   team's remaining budget at bid time (normalized 0-1)
  - nfbc_adp          overall market rank (lower = better player)
  - nfbc_ownership    % of high-stakes teams rostering this player
  - position_tier_*   one-hot: C / CI / MI / OF / SP / RP / DH / UT
  - is_closer         binary: 1 if closer role
  - month             calendar month (1-12; proxy for season desperation)
  - week              week of season (1-26; bid aggression rises late)
  - team_*            one-hot team encoding (learns per-team tendencies)

Target: units_bid (integer, clipped to the 1-100 league bid range)

The model is persisted to models/bid_model.pkl.  If the file is missing OR
the training set is too small (< 30 rows), the model falls back to a
simple heuristic: 40% of the player's estimated unit value, capped at the
team's remaining units.

Public API:
    model = BidModel.load()           # trains if pkl missing
    pred  = model.predict(team, features_dict)   -> float (predicted units)
    BidModel.train_and_save(df)       # force retrain from a DataFrame
"""

from __future__ import annotations

import pickle
import warnings
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

# BID_MIN / BID_MAX are canonical in bid_history.py; import from there so
# both files always agree on the valid bid range.
from bid_history import BID_MIN, BID_MAX

BASE_DIR   = Path(__file__).parent
MODELS_DIR = BASE_DIR / "models"
MODEL_PATH = MODELS_DIR / "bid_model.pkl"
META_PATH  = MODELS_DIR / "bid_model_meta.json"

# Minimum training rows required to trust the model over the heuristic
MIN_TRAIN_ROWS = 30


# ---------------------------------------------------------------------------
# Feature engineering
# ---------------------------------------------------------------------------

_POSITION_TIERS = ["C", "CI", "MI", "OF", "SP", "RP", "DH", "UT"]


def _build_feature_matrix(df: pd.DataFrame, teams: list[str]) -> pd.DataFrame:
    """
    Convert a raw bid DataFrame (from bid_history.build_bid_training_frame)
    into a numeric feature matrix ready for sklearn.

    All missing values are imputed with column medians / mode so the model
    always receives a complete row.
    """
    X = pd.DataFrame(index=df.index)

    # --- Budget feature (fraction of starting budget remaining) ---------------
    units_rem = pd.to_numeric(df.get("units_remaining", pd.Series(dtype=float)), errors="coerce")
    X["budget_fraction"] = (units_rem / 100.0).clip(0.0, 1.0).fillna(0.5)

    # --- NFBC ADP (lower rank = better player; invert and normalize) ----------
    adp = pd.to_numeric(df.get("nfbc_adp", pd.Series(dtype=float)), errors="coerce")
    # Map ADP 1-300 to 1.0-0.0 (missing -> 0.1, treat as low-priority pickup)
    X["adp_score"] = (1.0 - (adp.clip(1, 300) - 1) / 299).fillna(0.1)

    # --- NFBC ownership % (0-100) ---------------------------------------------
    own = pd.to_numeric(df.get("nfbc_ownership", pd.Series(dtype=float)), errors="coerce")
    X["ownership_pct"] = (own / 100.0).clip(0.0, 1.0).fillna(0.1)

    # --- Position tier one-hot ------------------------------------------------
    tier_col = df.get("position_tier", pd.Series("UT", index=df.index))
    for tier in _POSITION_TIERS:
        X[f"pos_{tier}"] = (tier_col == tier).astype(int)

    # --- Closer flag ----------------------------------------------------------
    X["is_closer"] = pd.to_numeric(
        df.get("is_closer", pd.Series(0, index=df.index)), errors="coerce"
    ).fillna(0).astype(int)

    # --- Season timing (month 1-12, week 1-26) --------------------------------
    month = pd.to_numeric(df.get("month", pd.Series(dtype=float)), errors="coerce")
    X["month_norm"] = (month.clip(1, 12) / 12.0).fillna(0.5)

    week = pd.to_numeric(df.get("week", pd.Series(dtype=float)), errors="coerce")
    X["week_norm"] = (week.clip(1, 26) / 26.0).fillna(0.5)

    # --- Team one-hot (learned per-team bidding tendencies) -------------------
    team_col = df.get("team", pd.Series("", index=df.index))
    for team in teams:
        safe = team.replace(" ", "_").replace("-", "_")
        X[f"team_{safe}"] = (team_col == team).astype(int)

    return X


def _build_single_feature_row(
    team: str,
    all_teams: list[str],
    units_remaining: Optional[int] = None,
    nfbc_adp: Optional[float] = None,
    nfbc_ownership: Optional[float] = None,
    position_tier: str = "UT",
    is_closer: int = 0,
    month: Optional[int] = None,
    week: Optional[int] = None,
) -> pd.DataFrame:
    """Build a single-row DataFrame for prediction (mirrors _build_feature_matrix)."""
    row: dict = {}

    row["budget_fraction"] = (
        float(units_remaining) / 100.0 if units_remaining is not None else 0.5
    )
    row["budget_fraction"] = float(np.clip(row["budget_fraction"], 0.0, 1.0))

    row["adp_score"] = (
        float(np.clip(1.0 - (nfbc_adp - 1) / 299, 0.0, 1.0))
        if nfbc_adp is not None
        else 0.1
    )

    row["ownership_pct"] = (
        float(np.clip(nfbc_ownership / 100.0, 0.0, 1.0))
        if nfbc_ownership is not None
        else 0.1
    )

    for tier in _POSITION_TIERS:
        row[f"pos_{tier}"] = int(position_tier == tier)

    row["is_closer"] = int(is_closer)

    row["month_norm"] = float(np.clip(month / 12.0, 0.0, 1.0)) if month is not None else 0.5
    row["week_norm"]  = float(np.clip(week  / 26.0, 0.0, 1.0)) if week  is not None else 0.5

    for t in all_teams:
        safe = t.replace(" ", "_").replace("-", "_")
        row[f"team_{safe}"] = int(t == team)

    return pd.DataFrame([row])


# ---------------------------------------------------------------------------
# Model class
# ---------------------------------------------------------------------------

class BidModel:
    """
    Gradient Boosting bid predictor for AYRL opponent auction behavior.

    Attributes:
        model:      trained sklearn GradientBoostingRegressor
        teams:      list of team names seen at training time (for one-hot encoding)
        n_train:    number of training rows used
        feature_cols: ordered list of feature column names
    """

    def __init__(
        self,
        model,
        teams: list[str],
        n_train: int,
        feature_cols: list[str],
    ):
        self.model        = model
        self.teams        = teams
        self.n_train      = n_train
        self.feature_cols = feature_cols

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self, path: Optional[Path] = None) -> None:
        path = path or MODEL_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f)

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "BidModel":
        """
        Load persisted model, or train from scratch if missing / stale.
        Returns a BidModel instance (which may be a heuristic-only fallback
        if insufficient historical data exists).
        """
        path = path or MODEL_PATH
        if path.exists():
            try:
                with open(path, "rb") as f:
                    obj = pickle.load(f)
                if isinstance(obj, cls):
                    return obj
            except Exception as e:
                warnings.warn(f"[bid_model] Failed to load {path}: {e}. Retraining.")

        # Try to train from CBS history
        try:
            from bid_history import build_bid_training_frame
            df = build_bid_training_frame()
            if not df.empty and len(df) >= MIN_TRAIN_ROWS:
                return cls.train_and_save(df, path=path)
        except Exception as e:
            warnings.warn(f"[bid_model] Could not build training data: {e}.")

        # Return a heuristic-only placeholder
        return cls._heuristic_placeholder()

    @classmethod
    def _heuristic_placeholder(cls) -> "BidModel":
        """
        Returns a BidModel whose .model is None; predict() will use the
        rule-based heuristic instead.
        """
        return cls(model=None, teams=[], n_train=0, feature_cols=[])

    # ------------------------------------------------------------------
    # Training
    # ------------------------------------------------------------------

    @classmethod
    def train_and_save(
        cls,
        df: pd.DataFrame,
        path: Optional[Path] = None,
    ) -> "BidModel":
        """
        Train a GradientBoostingRegressor on df and persist to path.

        Args:
            df:   output of bid_history.build_bid_training_frame()
            path: where to save the pickle

        Returns:
            Trained BidModel instance.
        """
        path = path or MODEL_PATH
        from sklearn.ensemble import GradientBoostingRegressor
        from sklearn.model_selection import GroupKFold, cross_val_score

        # Clamp target to the valid league bid range (1 to the full 100-unit
        # budget; bids above 100 are rejected upstream in bid_history.py)
        y = df["units_bid"].clip(BID_MIN, BID_MAX).values

        teams = sorted(df["team"].dropna().unique().tolist())
        X = _build_feature_matrix(df, teams)
        feature_cols = list(X.columns)
        X_arr = X.values

        model = GradientBoostingRegressor(
            n_estimators   = 200,
            max_depth      = 4,
            learning_rate  = 0.08,
            subsample      = 0.8,
            min_samples_leaf = 3,
            random_state   = 42,
        )
        model.fit(X_arr, y)

        # Quick CV score for diagnostics (non-fatal if it fails).
        # Group folds by season so repeated players/teams within a season
        # never straddle train and test (random k-fold leaks and flatters MAE).
        cv_mae: Optional[float] = None
        cv_desc = ""
        try:
            groups = (
                pd.to_numeric(df.get("year", pd.Series(index=df.index)), errors="coerce")
                .fillna(-1).astype(int).values
            )
            n_groups = len(set(groups))
            if n_groups >= 2:
                n_folds = min(5, n_groups)
                cv_desc = f"GroupKFold({n_folds}) by season"
                scores = cross_val_score(
                    model, X_arr, y,
                    cv=GroupKFold(n_splits=n_folds), groups=groups,
                    scoring="neg_mean_absolute_error",
                )
            else:
                # Single season on disk: fall back to plain k-fold
                n_folds = max(2, min(5, len(df) // 10))
                cv_desc = f"KFold({n_folds})"
                scores = cross_val_score(model, X_arr, y, cv=n_folds,
                                         scoring="neg_mean_absolute_error")
            mae     = -scores.mean()
            cv_mae  = round(float(mae), 3)
            median_bid = float(np.median(y))
            rel_err = mae / median_bid * 100 if median_bid > 0 else float("nan")
            print(
                f"[bid_model] Trained on {len(df)} rows  |  "
                f"CV MAE ({cv_desc}): {mae:.2f} units ({rel_err:.0f}% of median bid)  |  "
                f"{len(teams)} teams"
            )
        except Exception:
            print(f"[bid_model] Trained on {len(df)} rows  |  {len(teams)} teams")

        instance = cls(model=model, teams=teams, n_train=len(df), feature_cols=feature_cols)
        instance.save(path)

        # Version metadata beside the pickle (human-readable provenance)
        try:
            import json as _json
            from datetime import datetime as _dt, timezone as _tz
            import sklearn as _sk
            meta = {
                "trained_at":      _dt.now(_tz.utc).isoformat(timespec="seconds"),
                "n_rows":          len(df),
                "sklearn_version": _sk.__version__,
                "features":        feature_cols,
                "teams":           teams,
                "cv":              {"mae": cv_mae, "scheme": cv_desc},
            }
            meta_path = META_PATH if path == MODEL_PATH else path.with_suffix(".meta.json")
            with open(meta_path, "w") as f:
                _json.dump(meta, f, indent=2)
        except Exception as e:
            warnings.warn(f"[bid_model] Could not write metadata: {e}")

        # Keep the market clearing-price model in lockstep: the existing
        # retrain entrypoints (CLI --retrain, app_eval CBS refresh) all
        # funnel through here, so retraining the per-team model also
        # retrains the clearing-price quantile model from the same frame.
        try:
            from clearing_price import ClearingPriceModel, invalidate_clearing_price_cache
            ClearingPriceModel.train_and_save(df)
            invalidate_clearing_price_cache()
        except Exception as e:
            warnings.warn(f"[bid_model] Clearing-price retrain failed (non-fatal): {e}")

        return instance

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------

    def predict(
        self,
        team: str,
        units_remaining: Optional[int] = None,
        nfbc_adp: Optional[float] = None,
        nfbc_ownership: Optional[float] = None,
        position_tier: str = "UT",
        is_closer: int = 0,
        month: Optional[int] = None,
        week: Optional[int] = None,
        unit_value_estimate: Optional[float] = None,
    ) -> float:
        """
        Predict how many units 'team' would bid on a player described by the
        given features.

        Falls back to a heuristic if:
          - model is None (not enough training data)
          - team was not seen at training time
          - prediction is out of range

        Heuristic: 40% of unit_value_estimate, capped at units_remaining.

        Returns:
            Predicted bid as a float (round for display).
        """
        # Heuristic fallback function
        def _heuristic() -> float:
            base = float(unit_value_estimate) * 0.40 if unit_value_estimate else 5.0
            cap  = float(units_remaining) if units_remaining is not None else 100.0
            return float(np.clip(base, BID_MIN, min(cap, BID_MAX)))

        if self.model is None or self.n_train < MIN_TRAIN_ROWS:
            return _heuristic()

        # If team is unknown to the model, use heuristic (avoids all-zero team row).
        # This happens when a new team joins after the last model retrain.
        if team not in self.teams:
            warnings.warn(
                f"[bid_model] Team '{team}' was not seen during training "
                f"(known teams: {self.teams}). Using heuristic bid estimate. "
                "Retrain the model with updated CBS history to include this team.",
                stacklevel=2,
            )
            return _heuristic()

        try:
            X_row = _build_single_feature_row(
                team            = team,
                all_teams       = self.teams,
                units_remaining = units_remaining,
                nfbc_adp        = nfbc_adp,
                nfbc_ownership  = nfbc_ownership,
                position_tier   = position_tier,
                is_closer       = is_closer,
                month           = month,
                week            = week,
            )

            # Align columns to training order (add missing cols as 0)
            for col in self.feature_cols:
                if col not in X_row.columns:
                    X_row[col] = 0
            X_row = X_row[self.feature_cols]

            pred = float(self.model.predict(X_row.values)[0])
            # Clip to valid range and to team's budget
            cap = float(units_remaining) if units_remaining is not None else BID_MAX
            return float(np.clip(pred, BID_MIN, min(cap, BID_MAX)))

        except Exception as e:
            warnings.warn(f"[bid_model] predict() failed for team '{team}': {e}. Using heuristic.")
            return _heuristic()

    # ------------------------------------------------------------------
    # Batch prediction (for evaluator: predict all teams at once)
    # ------------------------------------------------------------------

    def predict_all_teams(
        self,
        teams_features: list[dict],
        player_features: dict,
    ) -> dict[str, float]:
        """
        Predict bids for multiple teams simultaneously.

        The per-team GBM answers WHO is likely to bid (relative
        aggressiveness given budgets and tendencies); the market-level
        clearing-price model (clearing_price.py) answers what the player
        actually clears at.  To keep the two consistent on screen, the
        per-team predictions are proportionally rescaled so the maximum
        across teams equals the clearing-price p50, then re-capped at
        each team's remaining budget.

        Args:
            teams_features: list of dicts, one per team, with keys:
                team, units_remaining
            player_features: dict with keys:
                nfbc_adp, nfbc_ownership, position_tier, is_closer,
                month, week, unit_value_estimate

        Returns:
            dict mapping team_name -> predicted_bid (float)
        """
        detailed = self.predict_all_teams_detailed(teams_features, player_features)
        return {team: info["predicted_bid"] for team, info in detailed["teams"].items()}

    def predict_all_teams_detailed(
        self,
        teams_features: list[dict],
        player_features: dict,
    ) -> dict:
        """
        Rich variant of predict_all_teams for consumers that want the
        clearing-price context and affordability flags.

        Returns:
            {
              "teams": {
                team_name: {
                  "predicted_bid":   float,  # rescaled to clearing p50
                  "raw_bid":         float,  # per-team GBM output pre-rescale
                  "units_remaining": Optional[int],
                  "can_afford_p50":  bool,   # budget covers the market p50
                },
                ...
              },
              "clearing": Optional[dict],  # predict_clearing_price() output
            }
        """
        raw: dict[str, float] = {}
        budgets: dict[str, Optional[int]] = {}
        for tf in teams_features:
            team = tf.get("team", "")
            budgets[team] = tf.get("units_remaining")
            raw[team] = self.predict(
                team             = team,
                units_remaining  = tf.get("units_remaining"),
                nfbc_adp         = player_features.get("nfbc_adp"),
                nfbc_ownership   = player_features.get("nfbc_ownership"),
                position_tier    = player_features.get("position_tier", "UT"),
                is_closer        = player_features.get("is_closer", 0),
                month            = player_features.get("month"),
                week             = player_features.get("week"),
                unit_value_estimate = player_features.get("unit_value_estimate"),
            )

        # --- Market-consistency rescale ---
        # Proportional: scale = p50 / max(raw), so the most aggressive
        # team lands on the market clearing median and relative team
        # ordering is preserved.  Documented approximation: teams below
        # the max shrink by the same factor.
        clearing = None
        scaled = dict(raw)
        try:
            from clearing_price import get_clearing_price_model
            clearing = get_clearing_price_model().predict(
                nfbc_adp      = player_features.get("nfbc_adp"),
                position_tier = player_features.get("position_tier", "UT"),
                is_closer     = player_features.get("is_closer", 0),
                week          = player_features.get("week"),
            )
            max_raw = max(raw.values()) if raw else 0.0
            p50 = clearing["p50"]
            if max_raw > 0 and p50 > 0:
                scale = p50 / max_raw
                scaled = {t: v * scale for t, v in raw.items()}
        except Exception as e:
            warnings.warn(
                f"[bid_model] Clearing-price rescale unavailable: {e}. "
                "Returning unscaled per-team bids."
            )

        teams_out: dict[str, dict] = {}
        p50 = clearing["p50"] if clearing else None
        for team, val in scaled.items():
            cap = float(budgets[team]) if budgets[team] is not None else BID_MAX
            bid = float(np.clip(val, BID_MIN, min(cap, BID_MAX)))
            teams_out[team] = {
                "predicted_bid":   bid,
                "raw_bid":         float(raw[team]),
                "units_remaining": budgets[team],
                "can_afford_p50":  (
                    True if p50 is None or budgets[team] is None
                    else float(budgets[team]) >= p50
                ),
            }
        return {"teams": teams_out, "clearing": clearing}

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------

    def feature_importances(self) -> Optional[pd.DataFrame]:
        """Return a DataFrame of feature importances, sorted descending."""
        if self.model is None or not hasattr(self.model, "feature_importances_"):
            return None
        imp = self.model.feature_importances_
        return (
            pd.DataFrame({"feature": self.feature_cols, "importance": imp})
            .sort_values("importance", ascending=False)
            .reset_index(drop=True)
        )


# ---------------------------------------------------------------------------
# Lazy singleton (mirrors _get_injury_model pattern in evaluator.py)
# ---------------------------------------------------------------------------

_bid_model_cache: Optional[BidModel] = None


def get_bid_model() -> BidModel:
    """Return a (cached) BidModel, loading/training on first call."""
    global _bid_model_cache
    if _bid_model_cache is None:
        _bid_model_cache = BidModel.load()
    return _bid_model_cache


def invalidate_bid_model_cache() -> None:
    """Force reload on next get_bid_model() call (call after retraining)."""
    global _bid_model_cache
    _bid_model_cache = None


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    # Import through the module namespace so pickles reference
    # bid_model.BidModel rather than __main__.BidModel.
    import bid_model as _bm

    if "--retrain" in sys.argv:
        from bid_history import build_bid_training_frame
        print("Building training data from CBS history...")
        df = build_bid_training_frame()
        if df.empty:
            print("No data available. Fetch CBS transaction history first.")
        else:
            model = _bm.BidModel.train_and_save(df)
            print("\nFeature importances:")
            fi = model.feature_importances()
            if fi is not None:
                print(fi.head(15).to_string(index=False))
    else:
        print("Loading bid model (training if needed)...")
        model = _bm.get_bid_model()
        print(f"Model type:   {'GBM (trained)' if model.model is not None else 'Heuristic fallback'}")
        print(f"Training rows: {model.n_train}")
        if model.teams:
            print(f"Teams known:  {', '.join(model.teams)}")

        # Sample predictions
        print("\nSample predictions (Trade Winds bidding on a top OF):")
        test_cases = [
            {"team": "Trade Winds", "units_remaining": 55, "nfbc_adp": 15.0,
             "nfbc_ownership": 95.0, "position_tier": "OF", "unit_value_estimate": 28.0},
            {"team": "Trade Winds", "units_remaining": 55, "nfbc_adp": 120.0,
             "nfbc_ownership": 45.0, "position_tier": "SP", "unit_value_estimate": 10.0},
        ]
        for tc in test_cases:
            t = tc.pop("team")
            ur = tc.pop("units_remaining")
            uv = tc.pop("unit_value_estimate")
            pred = model.predict(team=t, units_remaining=ur,
                                 unit_value_estimate=uv, **tc)
            print(f"  {t} | ADP {tc.get('nfbc_adp')} | {tc.get('position_tier')} "
                  f"| {ur} units left  ->  predicted bid: {pred:.1f} units")
