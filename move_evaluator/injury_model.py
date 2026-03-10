"""
injury_model.py — Phase 2 injury risk scoring for Trade Winds Move Evaluator.

Replaces the simple IL-stint rule table in evaluator.py with a structured
feature-engineering + GradientBoosting model that accounts for:
  - IL stint history (count + recency)
  - Player position risk category
  - Projected workload (PA for hitters, IP for pitchers)
  - Age (older players carry higher soft-tissue injury risk)
  - Pitcher role (SP carry more workload risk than RP)

The model is trained on synthetically constructed injury profiles derived
from well-established baseball injury epidemiology patterns:
  - Pitchers injured more than hitters (especially SP)
  - Catchers most injury-prone position
  - Age 30+ carries elevated risk
  - High IP pitchers have fatigue-related injury risk
  - Players with 2+ prior IL stints have elevated repeat risk

Model is persisted to models/injury_risk_model.pkl. If the .pkl is missing,
InjuryRiskModel.load() trains and saves it automatically.

Output: risk_score on 0-10 scale (0 = negligible, 10 = near-certain IL)
  0-2:  Low risk
  3-4:  Moderate risk
  5-6:  Elevated risk
  7-8:  High risk
  9-10: Severe risk (multi-stint, high workload, advanced age)
"""

from __future__ import annotations

import pickle
import warnings
from pathlib import Path
from typing import Optional

import numpy as np

BASE_DIR   = Path(__file__).parent
MODELS_DIR = BASE_DIR / "models"
MODEL_PATH = MODELS_DIR / "injury_risk_model.pkl"

MODELS_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Position risk categories
# Derived from published injury rate research (Posner et al., AJSM; Conte et al.)
# ---------------------------------------------------------------------------

#  1 = baseline (SS, 2B, CF outfield)
#  2 = moderate (LF, RF, 3B)
#  3 = elevated (1B, DH, RP)
#  4 = high (SP — workload-driven)
#  5 = highest (C — repetitive stress, collisions)

POSITION_RISK: dict[str, int] = {
    # Catchers
    "C":   5,
    # Pitchers
    "SP":  4,
    "P":   4,   # pitcher without known role
    "RP":  3,
    "CL":  3,
    # Corner infield / DH
    "1B":  3,
    "DH":  3,
    # Outfield corners
    "LF":  2,
    "RF":  2,
    # Middle infield / CF
    "3B":  2,
    "SS":  1,
    "2B":  1,
    "CF":  1,
    # Multi-position / unknown
    "OF":  2,
    "IF":  1,
    "UT":  2,
}

_DEFAULT_POSITION_RISK = 2  # unknown position gets moderate


def _position_risk_score(position: Optional[str]) -> int:
    """Return integer position risk tier (1-5) for a given position string."""
    if not position:
        return _DEFAULT_POSITION_RISK
    pos = str(position).strip().upper()
    # Handle slash positions like "SS/2B" or "LF/RF"
    parts = [p.strip() for p in pos.replace("-", "/").split("/")]
    risks = [POSITION_RISK.get(p, _DEFAULT_POSITION_RISK) for p in parts]
    return max(risks)


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------

def build_features(
    il_stints:    int,
    days_since_last_il: int,        # 999 if never on IL
    position:     Optional[str],
    projected_pa: Optional[int],    # None for pitchers
    projected_ip: Optional[float],  # None for batters
    age:          Optional[int],    # None if unknown
    is_pitcher:   bool,
) -> np.ndarray:
    """
    Convert raw player attributes into a fixed-length feature vector.

    Features (in order):
      0  il_stints          -- career IL stints (capped at 6)
      1  recent_il          -- 1 if any IL stint in past 12 months
      2  pos_risk           -- position risk tier (1-5)
      3  age_factor         -- continuous: 0 at 25, scales up with age
      4  workload           -- normalized workload (PA/650 for hitters, IP/200 for pitchers)
      5  is_sp              -- 1 if starting pitcher
      6  is_catcher         -- 1 if catcher
      7  stints_x_workload  -- interaction: high-stint + high-workload = compounding risk
      8  stints_x_age       -- interaction: older repeat-injury players
    """
    pos = str(position or "").strip().upper()

    # Feature 0: IL stints (capped)
    stints_f = float(min(il_stints, 6))

    # Feature 1: Recent IL (proxy: treat days_since < 365 as "recent")
    recent_f = 1.0 if days_since_last_il < 365 else 0.0

    # Feature 2: Position risk tier
    pos_risk_f = float(_position_risk_score(position))

    # Feature 3: Age factor (0 at age 25, increases linearly)
    if age is not None and age > 0:
        age_f = max(0.0, float(age - 25)) / 10.0   # 0 at 25, 0.5 at 30, 1.0 at 35
    else:
        age_f = 0.2   # unknown age: assume mid-career moderate

    # Feature 4: Workload
    if is_pitcher and projected_ip is not None and projected_ip > 0:
        workload_f = min(float(projected_ip) / 200.0, 1.5)
    elif not is_pitcher and projected_pa is not None and projected_pa > 0:
        workload_f = min(float(projected_pa) / 650.0, 1.5)
    else:
        workload_f = 0.5  # unknown workload: assume average

    # Feature 5: Is SP
    is_sp_f = 1.0 if pos in ("SP", "P") else 0.0
    if is_pitcher and pos not in POSITION_RISK:
        is_sp_f = 0.5  # unknown pitcher role, partial credit

    # Feature 6: Is catcher
    is_c_f = 1.0 if pos == "C" else 0.0

    # Feature 7: Interaction: stints x workload
    stints_x_wl = stints_f * workload_f

    # Feature 8: Interaction: stints x age
    stints_x_age = stints_f * age_f

    return np.array([
        stints_f,
        recent_f,
        pos_risk_f,
        age_f,
        workload_f,
        is_sp_f,
        is_c_f,
        stints_x_wl,
        stints_x_age,
    ], dtype=np.float32)


FEATURE_NAMES = [
    "il_stints",
    "recent_il",
    "pos_risk",
    "age_factor",
    "workload",
    "is_sp",
    "is_catcher",
    "stints_x_workload",
    "stints_x_age",
]


# ---------------------------------------------------------------------------
# Synthetic training data generation
# ---------------------------------------------------------------------------

def _generate_training_data(seed: int = 42) -> tuple[np.ndarray, np.ndarray]:
    """
    Generate synthetic player injury risk profiles for training.

    Risk ground truth is assigned using the epidemiological patterns:
      - 0 stints, young, low-risk position, low workload -> score ~1
      - 1 stint, average age, moderate position, avg workload -> score ~3-4
      - 2 stints, 30+, SP, high IP -> score ~6-7
      - 3+ stints, old, catcher -> score ~8-9

    Returns (X, y) where y is a 0-10 float risk score.
    """
    rng = np.random.default_rng(seed)
    n   = 3000

    # Sample realistic player attribute distributions
    stints       = rng.choice([0, 0, 0, 1, 1, 2, 2, 3, 4, 5], size=n)
    recent_il    = (rng.random(n) < 0.3 * np.minimum(stints, 1)).astype(float)
    pos_risk     = rng.choice([1, 1, 2, 2, 3, 3, 4, 5], size=n)
    age          = rng.normal(28, 4, size=n).clip(21, 42)
    age_f        = (age - 25).clip(0) / 10.0
    is_sp        = (pos_risk == 4).astype(float) * rng.binomial(1, 0.7, size=n)
    is_c         = (pos_risk == 5).astype(float)

    # Workload: SPs get 100-220 IP; hitters get 300-680 PA
    ip  = np.where(is_sp > 0, rng.uniform(100, 220, n), 0.0)
    pa  = np.where(is_sp == 0, rng.uniform(200, 680, n), 0.0)
    workload = np.where(
        is_sp > 0,
        (ip / 200.0).clip(0, 1.5),
        (pa / 650.0).clip(0, 1.5),
    )

    # Ground truth risk score (0-10)
    # Base from stints
    base = np.select(
        [stints == 0, stints == 1, stints == 2, stints == 3],
        [1.0, 3.0, 5.5, 7.0],
        default=8.5,
    )
    # Modifiers
    score = (
        base
        + 0.7 * recent_il           # recent IL adds ~0.7
        + 0.4 * (pos_risk - 2)      # each position tier adds 0.4
        + 0.8 * age_f               # 0.8 pt per 10 years over 25
        + 0.5 * workload * is_sp    # SP high-IP risk (moderate)
        + 0.4 * is_c                # catcher bump
        + 0.3 * stints * workload   # compounding: repeat injury + high workload
        + rng.normal(0, 0.4, n)     # measurement noise
    ).clip(0, 10)

    # Build feature matrix
    stints_x_wl  = stints.astype(float) * workload
    stints_x_age = stints.astype(float) * age_f

    X = np.column_stack([
        stints.astype(float),
        recent_il,
        pos_risk.astype(float),
        age_f,
        workload,
        is_sp,
        is_c,
        stints_x_wl,
        stints_x_age,
    ])

    return X.astype(np.float32), score.astype(np.float32)


# ---------------------------------------------------------------------------
# Model training + persistence
# ---------------------------------------------------------------------------

def train_injury_model() -> object:
    """
    Train a GradientBoosting regressor on synthetic injury risk data.
    Saves the trained model to models/injury_risk_model.pkl.

    Returns the trained estimator.
    """
    try:
        from sklearn.ensemble import GradientBoostingRegressor
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError:
        raise ImportError(
            "scikit-learn is required for Phase 2 injury model training. "
            "Run: pip install scikit-learn"
        )

    print("[injury_model] Generating synthetic training data...")
    X, y = _generate_training_data(seed=42)

    print(f"[injury_model] Training GradientBoosting regressor ({len(X)} samples)...")

    model = Pipeline([
        ("scaler", StandardScaler()),
        ("gbr", GradientBoostingRegressor(
            n_estimators=200,
            max_depth=4,
            learning_rate=0.08,
            subsample=0.8,
            min_samples_leaf=10,
            random_state=42,
        )),
    ])

    model.fit(X, y)

    # Save
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(MODEL_PATH, "wb") as f:
        pickle.dump(model, f)

    print(f"[injury_model] Model saved to {MODEL_PATH}")
    return model


def _load_or_train() -> object:
    """Load model from .pkl if it exists; otherwise train and save it."""
    if MODEL_PATH.exists():
        try:
            with open(MODEL_PATH, "rb") as f:
                return pickle.load(f)
        except Exception as e:
            warnings.warn(
                f"[injury_model] Could not load {MODEL_PATH}: {e}. Re-training...",
                stacklevel=3,
            )
    return train_injury_model()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class InjuryRiskModel:
    """
    Phase 2 injury risk scorer.

    Usage:
        model = InjuryRiskModel.load()
        score, label = model.score(
            il_stints=2, days_since_last_il=90,
            position="SP", projected_ip=180.0, age=31,
        )
    """

    def __init__(self, estimator: object) -> None:
        self._est = estimator

    @classmethod
    def load(cls) -> "InjuryRiskModel":
        """Load (or train) the model and return an InjuryRiskModel instance."""
        return cls(_load_or_train())

    def score(
        self,
        il_stints:           int,
        days_since_last_il:  int = 999,
        position:            Optional[str] = None,
        projected_pa:        Optional[int] = None,
        projected_ip:        Optional[float] = None,
        age:                 Optional[int] = None,
    ) -> tuple[float, str]:
        """
        Compute injury risk score for a player.

        Args:
            il_stints:           career IL stints in recent history
            days_since_last_il:  days since most recent IL stint (999 = never)
            position:            player position string (e.g. "SP", "C", "SS")
            projected_pa:        projected plate appearances (None for pitchers)
            projected_ip:        projected innings pitched (None for hitters)
            age:                 player age in years

        Returns:
            (risk_score, label) where:
              risk_score: float 0-10
              label:      "Low" | "Moderate" | "Elevated" | "High" | "Severe"
        """
        pos_str = str(position or "").strip().upper()
        is_pitcher = (
            projected_ip is not None and projected_ip > 0
        ) or pos_str in ("SP", "RP", "CL", "P")

        features = build_features(
            il_stints           = il_stints,
            days_since_last_il  = days_since_last_il,
            position            = position,
            projected_pa        = projected_pa,
            projected_ip        = projected_ip,
            age                 = age,
            is_pitcher          = is_pitcher,
        )

        raw = float(self._est.predict(features.reshape(1, -1))[0])
        risk_score = float(np.clip(raw, 0.0, 10.0))

        if risk_score < 2.5:
            label = "Low"
        elif risk_score < 4.5:
            label = "Moderate"
        elif risk_score < 6.5:
            label = "Elevated"
        elif risk_score < 9.0:
            label = "High"
        else:
            label = "Severe"

        return round(risk_score, 1), label


# ---------------------------------------------------------------------------
# IL history integration
# ---------------------------------------------------------------------------

def _days_since_last_il(il_summary_row: Optional[object]) -> int:
    """
    Extract days since most recent IL stint from an il_summary DataFrame row.

    Returns 999 (no recent history) if date is unavailable.
    """
    if il_summary_row is None:
        return 999
    import datetime
    try:
        raw = getattr(il_summary_row, "most_recent_il", None)
        if raw is None or str(raw) == "nan":
            return 999
        dt = pd.to_datetime(str(raw), errors="coerce")
        if pd.isna(dt):
            return 999
        today = datetime.date.today()
        return max(0, (today - dt.date()).days)
    except Exception:
        return 999


# Lazy import guard for pandas
try:
    import pandas as pd
except ImportError:
    pd = None  # type: ignore


def score_from_il_summary(
    model:       "InjuryRiskModel",
    player_name: str,
    il_summary:  object,  # pd.DataFrame
    position:    Optional[str] = None,
    projected_pa: Optional[int] = None,
    projected_ip: Optional[float] = None,
    age:         Optional[int] = None,
) -> tuple[float, str, int]:
    """
    Compute injury risk score using IL summary DataFrame.

    This is the primary integration point for evaluator.py.

    Returns:
        (risk_score, risk_label, il_stints)
    """
    il_stints = 0
    days_since = 999

    if il_summary is not None and pd is not None and not il_summary.empty:
        from projections import _normalize_input_name
        name_lower = _normalize_input_name(player_name)
        match = il_summary[
            il_summary["player_name"].astype(str)
            .str.lower().str.strip()
            .str.normalize("NFKD")
            .str.encode("ascii", errors="ignore")
            .str.decode("ascii")
            == name_lower
        ]
        if not match.empty:
            row = match.iloc[0]
            il_stints  = int(row.get("il_stints", 0))
            days_since = _days_since_last_il(row)

    risk_score, risk_label = model.score(
        il_stints          = il_stints,
        days_since_last_il = days_since,
        position           = position,
        projected_pa       = projected_pa,
        projected_ip       = projected_ip,
        age                = age,
    )

    return risk_score, risk_label, il_stints


# ---------------------------------------------------------------------------
# CLI: train or test the model
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    if "--train" in sys.argv:
        train_injury_model()
        print("Training complete.")
        sys.exit(0)

    # Otherwise: run a quick smoke test
    print("=== Injury Risk Model Smoke Test ===\n")
    m = InjuryRiskModel.load()

    test_cases = [
        # (description, il_stints, days, position, pa, ip, age)
        ("Young shortstop, no IL history",           0, 999, "SS",  600, None, 24),
        ("Average outfielder, 1 stint",              1, 400, "LF",  520, None, 28),
        ("Veteran SP, 2 stints, 200 IP",             2,  90, "SP",  None, 200, 32),
        ("Aging catcher, 3 stints",                  3, 180, "C",   380, None, 33),
        ("Elite SP, no IL history, high workload",   0, 999, "SP",  None, 220, 27),
        ("Old DH, 4 stints, recent IL",              4,  45, "DH",  500, None, 38),
        ("Young RP, 1 stint",                        1, 300, "RP",  None,  70, 25),
    ]

    for desc, stints, days, pos, pa, ip, age in test_cases:
        score, label = m.score(stints, days, pos, pa, ip, age)
        print(f"  {desc:<50s}  {score:.1f}/10  [{label}]")

    print()
