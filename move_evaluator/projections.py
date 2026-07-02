"""
projections.py — Projection blending + PA adjustment for Trade Winds Move Evaluator.

Blends ATC (45%), Steamer (35%), and ZiPS (20%) into a single consensus projection
for each player. Weights reflect historical accuracy rankings from FantasyPros
multi-year accuracy studies (ATC consistently #1, Steamer #2, ZiPS useful for
young/extreme-profile players).

After blending, projected counting stats are scaled to realistic PA/IP using
Fangraphs Depth Charts projected playing time.

5x5 roto categories tracked:
  Hitters:  AVG, HR, RBI, R, SB
  Pitchers: ERA, WHIP, W, K, SV

Column name normalization handles the varying column headers Fangraphs uses
across different projection system CSV exports.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from data_fetcher import load_projection_csv, load_ros_projection_csv

_CALIBRATION_DIR = Path(__file__).parent / "data" / "calibration"

# ---------------------------------------------------------------------------
# Blend weights
# ---------------------------------------------------------------------------

# Default pre-season weights (FantasyPros multi-year accuracy study baseline).
# These are overridden at runtime by load_calibrated_weights() if a calibration
# file exists in data/calibration/weights_{year}.json.
BLEND_WEIGHTS: dict[str, float] = {
    "atc":     0.45,
    "steamer": 0.35,
    "zips":    0.20,
}


# Calibration files we have already announced (log the notice once per file
# per process, not once per blend call).
_calibration_notice_shown: set[str] = set()


def load_calibrated_weights(year: Optional[int] = None) -> dict[str, float]:
    """
    Load calibrated blend weights from data/calibration/weights_{year}.json.

    Falls back gracefully to BLEND_WEIGHTS if no calibration file exists.
    When year is None, loads the most recent calibration file available.

    Weights are validated and renormalized before returning; missing systems
    in the calibration file receive zero weight (they are excluded from the blend).
    """
    if year is not None:
        candidates = [_CALIBRATION_DIR / f"weights_{year}.json"]
    else:
        candidates = sorted(
            _CALIBRATION_DIR.glob("weights_*.json"), reverse=True
        )

    for path in candidates:
        if not path.exists():
            continue
        try:
            doc  = json.loads(path.read_text())
            wts  = doc.get("weights", {})
            # Only keep systems that appear in BLEND_WEIGHTS (guards against
            # stale calibration files referencing systems we no longer use)
            valid = {s: float(w) for s, w in wts.items() if s in BLEND_WEIGHTS and w > 0}
            if not valid:
                continue
            total = sum(valid.values())
            norm  = {s: round(w / total, 4) for s, w in valid.items()}
            if str(path) not in _calibration_notice_shown:
                print(f"[projections] Using calibrated blend weights from {path.name}: {norm}")
                _calibration_notice_shown.add(str(path))
            return norm
        except Exception:
            continue

    return BLEND_WEIGHTS.copy()

# Minimum weight threshold — if a system is missing, redistribute its weight
# proportionally among the remaining systems rather than crashing.
_MIN_WEIGHT_FOR_REDISTRIBUTION = 0.05

# ---------------------------------------------------------------------------
# Column name aliases
# Fangraphs exports vary slightly by system. Map all known variants to
# our canonical column names.
# ---------------------------------------------------------------------------

_BATTING_COL_ALIASES: dict[str, list[str]] = {
    # Canonical     Fangraphs variants
    "player_name":  ["Name", "name", "PlayerName", "player_name"],
    "player_id":    ["playerid", "PlayerId", "player_id", "mlbid", "MLBID"],
    "team":         ["Team", "team"],
    "position":     ["minpos", "Pos", "Position", "pos", "position"],
    "pa":           ["PA", "pa"],
    "ab":           ["AB", "ab"],
    "avg":          ["AVG", "avg", "BA", "ba"],
    "hr":           ["HR", "hr"],
    "rbi":          ["RBI", "rbi"],
    "r":            ["R", "r"],
    "sb":           ["SB", "sb"],
    "h":            ["H", "h"],
    "bb":           ["BB", "bb"],
    "so":           ["SO", "K", "so", "k"],
    "obp":          ["OBP", "obp"],
    "slg":          ["SLG", "slg"],
    "ops":          ["OPS", "ops"],
}

_PITCHING_COL_ALIASES: dict[str, list[str]] = {
    "player_name":  ["Name", "name", "PlayerName", "player_name"],
    "player_id":    ["playerid", "PlayerId", "player_id", "mlbid", "MLBID"],
    "team":         ["Team", "team"],
    "position":     ["minpos", "Pos", "Position", "pos", "position"],
    "ip":           ["IP", "ip"],
    "era":          ["ERA", "era"],
    "whip":         ["WHIP", "whip"],
    "w":            ["W", "w"],
    "k":            ["SO", "K", "so", "k"],
    "sv":           ["SV", "sv"],
    "hld":          ["HLD", "hld", "H", "holds"],  # H is hits for batters, but HLD for pitchers
    "bb":           ["BB", "bb"],
    "er":           ["ER", "er"],
    "g":            ["G", "g"],
    "gs":           ["GS", "gs"],
}


def _normalize_columns(df: pd.DataFrame, alias_map: dict[str, list[str]]) -> pd.DataFrame:
    """Rename columns to canonical names based on the alias map."""
    rename: dict[str, str] = {}
    for canonical, variants in alias_map.items():
        for variant in variants:
            if variant in df.columns and canonical not in df.columns:
                rename[variant] = canonical
                break
    return df.rename(columns=rename)


# ---------------------------------------------------------------------------
# Loading and normalizing individual projection systems
# ---------------------------------------------------------------------------

def load_batting_projections(system: str) -> pd.DataFrame:
    """Load and normalize a batting projection CSV for one system."""
    df = load_projection_csv(system, "batting")
    if df.empty:
        return df
    df = _normalize_columns(df, _BATTING_COL_ALIASES)
    df["_system"] = system
    return df


def load_pitching_projections(system: str) -> pd.DataFrame:
    """Load and normalize a pitching projection CSV for one system."""
    df = load_projection_csv(system, "pitching")
    if df.empty:
        return df
    df = _normalize_columns(df, _PITCHING_COL_ALIASES)
    df["_system"] = system
    return df


# ---------------------------------------------------------------------------
# Player identity matching
# ---------------------------------------------------------------------------

def _best_join_key(df: pd.DataFrame) -> str:
    """Pick the best column to join on: player_id if present, else player_name."""
    if "player_id" in df.columns and df["player_id"].notna().mean() > 0.8:
        return "player_id"
    return "player_name"


def _coerce_player_id(df: pd.DataFrame) -> pd.DataFrame:
    """Coerce player_id to string for consistent joining."""
    if "player_id" in df.columns:
        df = df.copy()
        df["player_id"] = df["player_id"].astype(str).str.strip()
    return df


def _clean_name(s: pd.Series) -> pd.Series:
    """Lowercase, strip whitespace, remove accents for fuzzy matching."""
    return (
        s.astype(str)
        .str.lower()
        .str.strip()
        .str.normalize("NFKD")
        .str.encode("ascii", errors="ignore")
        .str.decode("ascii")
    )


def _normalize_input_name(name) -> str:
    """Apply the same normalization as _clean_name to a single input string."""
    if not isinstance(name, str):
        return ""
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", name)
    ascii_name = nfkd.encode("ascii", errors="ignore").decode("ascii")
    return ascii_name.lower().strip()


# ---------------------------------------------------------------------------
# Core blending logic
# ---------------------------------------------------------------------------

def _active_weights(
    available_systems: list[str],
    weights_dict: Optional[dict[str, float]] = None,
) -> dict[str, float]:
    """
    Return blend weights for only the available systems, redistributing
    any missing system's weight proportionally.

    Args:
        available_systems: list of system names that have data loaded
        weights_dict: weights to use. When None (full-season mode), calibrated
                      weights from data/calibration/weights_{year}.json are used
                      if present, else BLEND_WEIGHTS. ROS blends pass
                      ROS_BLEND_WEIGHTS explicitly and are never calibrated
                      (the calibration file only covers full-season systems).
    """
    if weights_dict is None:
        # Full-season blend: prefer calibrated weights when a calibration file
        # exists; load_calibrated_weights() falls back to BLEND_WEIGHTS itself.
        # Zero-fill any default system the calibration file excluded so the
        # blend loop can still index it (it contributes nothing to the blend).
        weights_dict = {**{s: 0.0 for s in BLEND_WEIGHTS}, **load_calibrated_weights()}
    active = {s: weights_dict[s] for s in available_systems if s in weights_dict}
    if not active:
        raise ValueError("No valid projection systems available to blend.")
    total = sum(active.values())
    if total <= 0:
        # Every available system was excluded by the calibration file;
        # fall back to the hardcoded defaults rather than divide by zero.
        active = {s: BLEND_WEIGHTS.get(s, 1.0) for s in available_systems}
        total = sum(active.values())
    return {s: w / total for s, w in active.items()}


def blend_batting(
    systems: Optional[list[str]] = None,
) -> pd.DataFrame:
    """
    Load and blend batting projections across systems.

    Args:
        systems: list of system names to include. Defaults to all three
                 (atc, steamer, zips). Missing files are skipped with a warning
                 and their weight is redistributed.

    Returns:
        DataFrame with one row per player, blended 5x5 category projections,
        and a 'coverage' column listing which systems contributed.
    """
    if systems is None:
        systems = list(BLEND_WEIGHTS.keys())

    loaded: dict[str, pd.DataFrame] = {}
    for system in systems:
        df = load_batting_projections(system)
        if not df.empty:
            loaded[system] = _coerce_player_id(df)
        else:
            warnings.warn(
                f"[projections] Batting data for '{system}' is unavailable; "
                "its weight will be redistributed.",
                stacklevel=2,
            )

    if not loaded:
        warnings.warn(
            "[projections] No batting projection files found. "
            "Import CSVs from Fangraphs into data/projections/.",
            stacklevel=2,
        )
        return pd.DataFrame()

    weights = _active_weights(list(loaded.keys()))

    # Determine join key from first available system
    first_df = next(iter(loaded.values()))
    join_key = _best_join_key(first_df)

    # Build a unified player universe from the union of all player IDs/names
    all_players = (
        pd.concat(
            [df[[join_key]].drop_duplicates() for df in loaded.values()],
            ignore_index=True,
        )
        .drop_duplicates()
        .reset_index(drop=True)
    )

    # Numeric columns to blend
    numeric_cols = ["pa", "hr", "rbi", "r", "sb", "avg", "h", "ab", "bb", "so", "obp", "slg"]

    # Roto categories for cross-system volatility computation
    _roto_bat_cats = ["hr", "r", "rbi", "sb", "avg"]
    _sys_roto_vals: dict[str, dict[str, np.ndarray]] = {}

    # Weighted sum — accumulate into blended, merging each system against
    # all_players (not the growing blended frame) to avoid _x/_y suffix collisions.
    blended = all_players.copy()
    # Pre-initialize numeric columns to 0.0
    for col in numeric_cols:
        blended[col] = 0.0
    weight_totals = pd.Series(0.0, index=blended.index)

    for system, df in loaded.items():
        w = weights[system]
        # Keep only columns that exist in this system
        cols_present = [c for c in numeric_cols if c in df.columns]
        # Merge the system data onto the player universe (not onto blended)
        sys_data = all_players.merge(
            df[[join_key] + cols_present].drop_duplicates(subset=[join_key]),
            on=join_key,
            how="left",
        )
        for col in cols_present:
            vals = pd.to_numeric(sys_data[col], errors="coerce").fillna(0)
            vals = vals.values  # numpy array, index-independent
            blended[col] = blended[col].values + vals * w
        # Track coverage weight for non-null players
        if cols_present:
            coverage_mask = sys_data[cols_present[0]].notna().values
            weight_totals = pd.Series(
                weight_totals.values + coverage_mask.astype(float) * w,
                index=blended.index,
            )

        # Collect per-system raw values for roto categories (for volatility)
        roto_this: dict[str, np.ndarray] = {}
        for cat in _roto_bat_cats:
            if cat in cols_present:
                roto_this[cat] = pd.to_numeric(
                    sys_data[cat], errors="coerce"
                ).fillna(0).values
        _sys_roto_vals[system] = roto_this

    # Renormalize by per-player coverage weight so a player covered by only
    # some systems gets a true weighted mean rather than a weight-deflated sum
    # (e.g. a Steamer-only player previously got 0.35x his real stats).
    norm = np.maximum(weight_totals.values, 1e-9)
    for col in numeric_cols:
        blended[col] = blended[col].values / norm

    # --- Cross-system SD for each roto category (Signal 1) ---
    n_sys = len(loaded)
    if n_sys >= 2:
        for cat in _roto_bat_cats:
            cat_arrays = [
                _sys_roto_vals[s][cat]
                for s in loaded if cat in _sys_roto_vals.get(s, {})
            ]
            if len(cat_arrays) >= 2:
                stacked = np.column_stack(cat_arrays)
                blended[f"_xsys_sd_{cat}"] = np.std(stacked, axis=1, ddof=0)
            else:
                blended[f"_xsys_sd_{cat}"] = 0.0
    else:
        for cat in _roto_bat_cats:
            blended[f"_xsys_sd_{cat}"] = 0.0

    # Count of projection systems covering each player
    n_systems_arr = np.zeros(len(blended))
    for s in loaded:
        vals = _sys_roto_vals.get(s, {})
        if vals:
            first_arr = next(iter(vals.values()))
            n_systems_arr += (first_arr != 0).astype(float)
    blended["_n_systems"] = n_systems_arr.astype(int)

    # --- Steamer prediction interval width (Signal 2) ---
    if "steamer" in loaded:
        steamer_df = loaded["steamer"]
        if "q90" in steamer_df.columns and "q10" in steamer_df.columns:
            qi_cols = steamer_df[[join_key, "q90", "q10"]].drop_duplicates(
                subset=[join_key]
            )
            blended = blended.merge(qi_cols, on=join_key, how="left")
            blended["_steamer_spread"] = (
                pd.to_numeric(blended["q90"], errors="coerce")
                - pd.to_numeric(blended["q10"], errors="coerce")
            ).abs()
            blended = blended.drop(columns=["q90", "q10"], errors="ignore")
        else:
            blended["_steamer_spread"] = np.nan
    else:
        blended["_steamer_spread"] = np.nan

    # --- ATC skew passthrough (for positive-skew flag) ---
    if "atc" in loaded:
        atc_df = loaded["atc"]
        if "InterSK" in atc_df.columns:
            sk = atc_df[[join_key, "InterSK"]].drop_duplicates(subset=[join_key])
            blended = blended.merge(sk, on=join_key, how="left")
            blended.rename(columns={"InterSK": "_atc_skew"}, inplace=True)
        else:
            blended["_atc_skew"] = np.nan
    else:
        blended["_atc_skew"] = np.nan

    # Attach player name and metadata from the highest-weight available system
    primary_system = max(weights, key=weights.get)
    primary = loaded[primary_system]
    meta_cols = [c for c in ["player_name", "team", "position"] if c in primary.columns]
    blended = blended.merge(
        primary[[join_key] + meta_cols].drop_duplicates(subset=[join_key]),
        on=join_key,
        how="left",
    )

    blended["_coverage_weight"] = weight_totals
    blended["_systems"] = ",".join(loaded.keys())

    # Round counting stats to integers, rate stats to 3 decimal places
    for col in ["hr", "rbi", "r", "sb", "h", "ab", "pa", "bb", "so"]:
        if col in blended.columns:
            blended[col] = blended[col].round(0).astype("Int64")
    for col in ["avg", "obp", "slg"]:
        if col in blended.columns:
            blended[col] = blended[col].round(3)

    return blended


def blend_pitching(
    systems: Optional[list[str]] = None,
) -> pd.DataFrame:
    """
    Load and blend pitching projections across systems.

    Returns:
        DataFrame with one row per pitcher, blended 5x5 category projections.
    """
    if systems is None:
        systems = list(BLEND_WEIGHTS.keys())

    loaded: dict[str, pd.DataFrame] = {}
    for system in systems:
        df = load_pitching_projections(system)
        if not df.empty:
            loaded[system] = _coerce_player_id(df)
        else:
            warnings.warn(
                f"[projections] Pitching data for '{system}' is unavailable; "
                "its weight will be redistributed.",
                stacklevel=2,
            )

    if not loaded:
        warnings.warn(
            "[projections] No pitching projection files found.",
            stacklevel=2,
        )
        return pd.DataFrame()

    weights = _active_weights(list(loaded.keys()))
    first_df = next(iter(loaded.values()))
    join_key = _best_join_key(first_df)

    all_players = (
        pd.concat(
            [df[[join_key]].drop_duplicates() for df in loaded.values()],
            ignore_index=True,
        )
        .drop_duplicates()
        .reset_index(drop=True)
    )

    # ERA and WHIP are rate stats: weighted average weighted by IP contribution
    numeric_count_cols = ["ip", "w", "k", "sv", "hld", "bb", "er", "g", "gs"]
    numeric_rate_cols  = ["era", "whip"]

    # Roto categories for cross-system volatility computation
    _roto_pit_cats = ["w", "k", "sv", "era", "whip"]
    _sys_roto_vals: dict[str, dict[str, np.ndarray]] = {}

    blended = all_players.copy()
    # Pre-initialize count columns to 0.0
    for col in numeric_count_cols:
        blended[col] = 0.0
    weight_totals = pd.Series(0.0, index=blended.index)
    ip_weights = pd.Series(0.0, index=blended.index)
    era_numerator  = pd.Series(0.0, index=blended.index)
    whip_numerator = pd.Series(0.0, index=blended.index)

    for system, df in loaded.items():
        w = weights[system]
        count_present = [c for c in numeric_count_cols if c in df.columns]
        rate_present  = [c for c in numeric_rate_cols  if c in df.columns]
        # Always merge against all_players to avoid _x/_y suffix collisions
        sys_data = all_players.merge(
            df[[join_key] + count_present + rate_present]
            .drop_duplicates(subset=[join_key]),
            on=join_key,
            how="left",
        )
        for col in count_present:
            vals = pd.to_numeric(sys_data[col], errors="coerce").fillna(0).values
            blended[col] = blended[col].values + vals * w
        # Track coverage weight for non-null players
        if count_present:
            coverage_mask = sys_data[count_present[0]].notna().values
            weight_totals = pd.Series(
                weight_totals.values + coverage_mask.astype(float) * w,
                index=blended.index,
            )

        # IP-weighted ERA and WHIP
        ip_vals = pd.to_numeric(sys_data["ip"], errors="coerce").fillna(0).values if "ip" in sys_data.columns else 0.0
        ip_weights = ip_weights.values + ip_vals * w
        ip_weights = pd.Series(ip_weights, index=blended.index)
        if "era" in sys_data.columns:
            era_vals = pd.to_numeric(sys_data["era"], errors="coerce").fillna(0).values
            era_numerator = era_numerator.values + era_vals * ip_vals * w
            era_numerator = pd.Series(era_numerator, index=blended.index)
        if "whip" in sys_data.columns:
            whip_vals = pd.to_numeric(sys_data["whip"], errors="coerce").fillna(0).values
            whip_numerator = whip_numerator.values + whip_vals * ip_vals * w
            whip_numerator = pd.Series(whip_numerator, index=blended.index)

        # Collect per-system raw values for roto categories (for volatility)
        roto_this: dict[str, np.ndarray] = {}
        all_present = count_present + rate_present
        for cat in _roto_pit_cats:
            if cat in all_present:
                roto_this[cat] = pd.to_numeric(
                    sys_data[cat], errors="coerce"
                ).fillna(0).values
        _sys_roto_vals[system] = roto_this

    # Renormalize count stats by per-player coverage weight so a player covered
    # by only some systems gets a true weighted mean rather than a
    # weight-deflated sum. ERA/WHIP need no renormalization: they are computed
    # below as era_numerator / ip_weights, where the blend weight cancels.
    norm = np.maximum(weight_totals.values, 1e-9)
    for col in numeric_count_cols:
        blended[col] = blended[col].values / norm

    # Compute rate stats from numerators
    with np.errstate(divide="ignore", invalid="ignore"):
        blended["era"]  = np.where(ip_weights > 0, era_numerator  / ip_weights, np.nan)
        blended["whip"] = np.where(ip_weights > 0, whip_numerator / ip_weights, np.nan)

    # --- Cross-system SD for each roto category (Signal 1) ---
    n_sys = len(loaded)
    if n_sys >= 2:
        for cat in _roto_pit_cats:
            cat_arrays = [
                _sys_roto_vals[s][cat]
                for s in loaded if cat in _sys_roto_vals.get(s, {})
            ]
            if len(cat_arrays) >= 2:
                stacked = np.column_stack(cat_arrays)
                blended[f"_xsys_sd_{cat}"] = np.std(stacked, axis=1, ddof=0)
            else:
                blended[f"_xsys_sd_{cat}"] = 0.0
    else:
        for cat in _roto_pit_cats:
            blended[f"_xsys_sd_{cat}"] = 0.0

    # Count of projection systems covering each player
    n_systems_arr = np.zeros(len(blended))
    for s in loaded:
        vals = _sys_roto_vals.get(s, {})
        if vals:
            first_arr = next(iter(vals.values()))
            n_systems_arr += (first_arr != 0).astype(float)
    blended["_n_systems"] = n_systems_arr.astype(int)

    # --- Steamer prediction interval width (Signal 2) ---
    if "steamer" in loaded:
        steamer_df = loaded["steamer"]
        if "q90" in steamer_df.columns and "q10" in steamer_df.columns:
            qi_cols = steamer_df[[join_key, "q90", "q10"]].drop_duplicates(
                subset=[join_key]
            )
            blended = blended.merge(qi_cols, on=join_key, how="left")
            blended["_steamer_spread"] = (
                pd.to_numeric(blended["q10"], errors="coerce")
                - pd.to_numeric(blended["q90"], errors="coerce")
            ).abs()
            blended = blended.drop(columns=["q90", "q10"], errors="ignore")
        else:
            blended["_steamer_spread"] = np.nan
    else:
        blended["_steamer_spread"] = np.nan

    # --- ATC skew passthrough (for positive-skew flag) ---
    if "atc" in loaded:
        atc_df = loaded["atc"]
        if "InterSK" in atc_df.columns:
            sk = atc_df[[join_key, "InterSK"]].drop_duplicates(subset=[join_key])
            blended = blended.merge(sk, on=join_key, how="left")
            blended.rename(columns={"InterSK": "_atc_skew"}, inplace=True)
        else:
            blended["_atc_skew"] = np.nan
    else:
        blended["_atc_skew"] = np.nan

    # Attach metadata
    primary_system = max(weights, key=weights.get)
    primary = loaded[primary_system]
    meta_cols = [c for c in ["player_name", "team", "position"] if c in primary.columns]
    blended = blended.merge(
        primary[[join_key] + meta_cols].drop_duplicates(subset=[join_key]),
        on=join_key,
        how="left",
    )

    # Round
    for col in ["ip", "w", "k", "sv", "hld", "g", "gs"]:
        if col in blended.columns:
            blended[col] = blended[col].round(1)
    for col in ["era", "whip"]:
        if col in blended.columns:
            blended[col] = blended[col].round(2)

    blended["_systems"] = ",".join(loaded.keys())
    return blended


# ---------------------------------------------------------------------------
# PA / IP adjustment using Fangraphs Depth Charts
# ---------------------------------------------------------------------------

def apply_pa_adjustment(
    blended_batting: pd.DataFrame,
    depth_charts: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Scale counting stats to Depth Charts projected PA.

    If Depth Charts projections aren't imported yet, this is a no-op and
    the raw blended projections are returned unchanged with a warning.

    Scaling logic:
      If a player is projected for X PA in the blend but Y PA in Depth Charts,
      all counting stats (HR, RBI, R, SB, H, BB, SO) are scaled by Y / X.
      AVG, OBP, SLG are rate stats and are not scaled.
    """
    if depth_charts is None:
        depth_charts = load_batting_projections("depthcharts")

    if depth_charts.empty:
        warnings.warn(
            "[projections] Depth Charts not found; PA adjustment skipped. "
            "Import data/projections/depthcharts_batting.csv for accurate playing time.",
            stacklevel=2,
        )
        return blended_batting

    if "pa" not in depth_charts.columns or "pa" not in blended_batting.columns:
        return blended_batting

    join_key = _best_join_key(blended_batting)
    dc_pa = depth_charts[[join_key, "pa"]].rename(columns={"pa": "dc_pa"}).drop_duplicates(subset=[join_key])
    df = blended_batting.merge(dc_pa, on=join_key, how="left")

    blend_pa = pd.to_numeric(df["pa"], errors="coerce")
    dc_pa_vals = pd.to_numeric(df["dc_pa"], errors="coerce")

    # Scale factor: Depth Charts PA / blended PA
    # Clip to [0.3, 2.0] to prevent extreme adjustments for very new/injury-returning players
    # Players missing from Depth Charts get scale 1.0 (leave stats untouched)
    # instead of NaN, which would wipe out their counting stats.
    scale = (dc_pa_vals / blend_pa.replace(0, np.nan)).clip(0.3, 2.0).fillna(1.0)

    count_cols = ["hr", "rbi", "r", "sb", "h", "bb", "so"]
    for col in count_cols:
        if col in df.columns:
            df[col] = (pd.to_numeric(df[col], errors="coerce") * scale).round(0)

    # Use Depth Charts PA as the authoritative projected PA
    df["pa"] = dc_pa_vals.fillna(blend_pa)
    df = df.drop(columns=["dc_pa"])

    return df


def apply_ip_adjustment(
    blended_pitching: pd.DataFrame,
    depth_charts: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Scale counting stats to Depth Charts projected IP.
    ERA and WHIP are rate stats and are not scaled.
    """
    if depth_charts is None:
        depth_charts = load_pitching_projections("depthcharts")

    if depth_charts.empty:
        warnings.warn(
            "[projections] Depth Charts pitching not found; IP adjustment skipped.",
            stacklevel=2,
        )
        return blended_pitching

    if "ip" not in depth_charts.columns or "ip" not in blended_pitching.columns:
        return blended_pitching

    join_key = _best_join_key(blended_pitching)
    dc_ip = depth_charts[[join_key, "ip"]].rename(columns={"ip": "dc_ip"}).drop_duplicates(subset=[join_key])
    df = blended_pitching.merge(dc_ip, on=join_key, how="left")

    blend_ip  = pd.to_numeric(df["ip"], errors="coerce")
    dc_ip_vals = pd.to_numeric(df["dc_ip"], errors="coerce")

    # Players missing from Depth Charts get scale 1.0 (leave stats untouched)
    # instead of NaN, which would wipe out their counting stats.
    scale = (dc_ip_vals / blend_ip.replace(0, np.nan)).clip(0.2, 2.0).fillna(1.0)

    count_cols = ["w", "k", "sv", "hld", "bb", "er"]
    for col in count_cols:
        if col in df.columns:
            df[col] = (pd.to_numeric(df[col], errors="coerce") * scale).round(1)

    df["ip"] = dc_ip_vals.fillna(blend_ip)
    df = df.drop(columns=["dc_ip"])
    return df


# ---------------------------------------------------------------------------
# ROS (Rest of Season) projection blending
# ---------------------------------------------------------------------------
# ATC does not publish ROS projections. We use three systems:
#   Steamer ROS (steamerr)      50% — best in-season updating
#   ZiPS+DC ROS (zipsdc)        30% — ZiPS with Depth Charts playing time
#   Depth Charts ROS (fangraphsdc) 20% — playing-time PA/IP source

ROS_BLEND_WEIGHTS: dict[str, float] = {
    "steamer_ros":      0.50,
    "zipsdc_ros":       0.30,
    "depthcharts_ros":  0.20,
}

# The season blend (get_season_blended_*) relies on Steamer ROS being current.
# Auto-refresh it from Fangraphs when the file is older than this many hours so
# the forecast does not silently rot back toward stale (near-full-season) ROS.
ROS_MAX_AGE_HOURS = 48


def _refresh_steamer_ros_if_stale(max_age_hours: float = ROS_MAX_AGE_HOURS) -> None:
    """
    Re-import Steamer ROS batting+pitching from the Fangraphs API when the
    cached files are older than max_age_hours. Best-effort and silent on
    failure (the forecast still runs on the existing files).
    """
    import time as _time
    try:
        from fangraphs_importer import (
            build_api_url, json_to_csv, save_csv_text, PROJ_DIR,
        )
    except Exception:
        return

    targets = [("steamerr", "bat", "steamer_ros_batting.csv"),
               ("steamerr", "pit", "steamer_ros_pitching.csv")]
    # Only refresh if at least one file is missing or stale.
    stale = False
    for _, _, fn in targets:
        p = PROJ_DIR / fn
        if (not p.exists()) or ((_time.time() - p.stat().st_mtime) / 3600.0 >= max_age_hours):
            stale = True
            break
    if not stale:
        return

    try:
        import json as _json, requests as _requests
        from pathlib import Path as _Path
        cfg = _json.loads((_Path.home() / ".ayrl_tool_config.json").read_text())
        uuid = cfg.get("fg_uuid", "")
        if not uuid:
            return
        sess = _requests.Session()
        sess.cookies.update({"fg_uuid": uuid, "fg_is_member": "true"})
        sess.headers.update({
            "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/122.0.0.0 Safari/537.36"),
            "Referer": "https://www.fangraphs.com/", "Accept": "application/json",
        })
        for fg_type, stats, fn in targets:
            resp = sess.get(build_api_url(fg_type, stats), timeout=30)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list) and data:
                txt = json_to_csv(data) if isinstance(data[0], dict) else resp.text
                save_csv_text(txt, PROJ_DIR / fn)
    except Exception as exc:
        warnings.warn(f"[projections] Steamer ROS auto-refresh failed: {exc}", stacklevel=2)


def load_ros_batting_projections(system: str) -> pd.DataFrame:
    """Load and normalize a ROS batting projection CSV."""
    df = load_ros_projection_csv(system, "batting")
    if df.empty:
        return df
    df = _normalize_columns(df, _BATTING_COL_ALIASES)
    df["_system"] = system
    return df


def load_ros_pitching_projections(system: str) -> pd.DataFrame:
    """Load and normalize a ROS pitching projection CSV."""
    df = load_ros_projection_csv(system, "pitching")
    if df.empty:
        return df
    df = _normalize_columns(df, _PITCHING_COL_ALIASES)
    df["_system"] = system
    return df


def blend_batting_ros(
    systems: Optional[list[str]] = None,
) -> pd.DataFrame:
    """
    Load and blend ROS batting projections.

    Uses ROS_BLEND_WEIGHTS (Steamer 50%, ZiPS+DC 30%, Depth Charts 20%).
    Behaviour is identical to blend_batting() but loads ROS files.
    """
    if systems is None:
        systems = list(ROS_BLEND_WEIGHTS.keys())

    loaded: dict[str, pd.DataFrame] = {}
    for system in systems:
        df = load_ros_batting_projections(system)
        if not df.empty:
            loaded[system] = _coerce_player_id(df)
        else:
            warnings.warn(
                f"[projections] ROS batting data for '{system}' is unavailable; "
                "its weight will be redistributed. Import ROS files from Fangraphs.",
                stacklevel=2,
            )

    if not loaded:
        warnings.warn(
            "[projections] No ROS batting projection files found. "
            "Use 'Import ROS from Fangraphs' in the Data Refresh tab.",
            stacklevel=2,
        )
        return pd.DataFrame()

    weights = _active_weights(list(loaded.keys()), ROS_BLEND_WEIGHTS)

    first_df = next(iter(loaded.values()))
    join_key = _best_join_key(first_df)

    all_players = (
        pd.concat(
            [df[[join_key]].drop_duplicates() for df in loaded.values()],
            ignore_index=True,
        )
        .drop_duplicates()
        .reset_index(drop=True)
    )

    numeric_cols = ["pa", "hr", "rbi", "r", "sb", "avg", "h", "ab", "bb", "so", "obp", "slg"]

    blended = all_players.copy()
    for col in numeric_cols:
        blended[col] = 0.0
    weight_totals = pd.Series(0.0, index=blended.index)

    for system, df in loaded.items():
        w = weights[system]
        cols_present = [c for c in numeric_cols if c in df.columns]
        sys_data = all_players.merge(
            df[[join_key] + cols_present].drop_duplicates(subset=[join_key]),
            on=join_key,
            how="left",
        )
        for col in cols_present:
            vals = pd.to_numeric(sys_data[col], errors="coerce").fillna(0).values
            blended[col] = blended[col].values + vals * w
        if cols_present:
            coverage_mask = sys_data[cols_present[0]].notna().values
            weight_totals = pd.Series(
                weight_totals.values + coverage_mask.astype(float) * w,
                index=blended.index,
            )

    # Renormalize by per-player coverage weight so a player covered by only
    # some systems gets a true weighted mean rather than a weight-deflated sum.
    norm = np.maximum(weight_totals.values, 1e-9)
    for col in numeric_cols:
        blended[col] = blended[col].values / norm

    primary_system = max(weights, key=weights.get)
    primary = loaded[primary_system]
    meta_cols = [c for c in ["player_name", "team", "position"] if c in primary.columns]
    blended = blended.merge(
        primary[[join_key] + meta_cols].drop_duplicates(subset=[join_key]),
        on=join_key,
        how="left",
    )

    blended["_coverage_weight"] = weight_totals
    blended["_systems"] = ",".join(loaded.keys())

    for col in ["hr", "rbi", "r", "sb", "h", "ab", "pa", "bb", "so"]:
        if col in blended.columns:
            blended[col] = blended[col].round(0).astype("Int64")
    for col in ["avg", "obp", "slg"]:
        if col in blended.columns:
            blended[col] = blended[col].round(3)

    return blended


def blend_pitching_ros(
    systems: Optional[list[str]] = None,
) -> pd.DataFrame:
    """
    Load and blend ROS pitching projections.
    Behaviour is identical to blend_pitching() but loads ROS files.
    """
    if systems is None:
        systems = list(ROS_BLEND_WEIGHTS.keys())

    loaded: dict[str, pd.DataFrame] = {}
    for system in systems:
        df = load_ros_pitching_projections(system)
        if not df.empty:
            loaded[system] = _coerce_player_id(df)
        else:
            warnings.warn(
                f"[projections] ROS pitching data for '{system}' is unavailable; "
                "its weight will be redistributed.",
                stacklevel=2,
            )

    if not loaded:
        warnings.warn(
            "[projections] No ROS pitching projection files found.",
            stacklevel=2,
        )
        return pd.DataFrame()

    weights = _active_weights(list(loaded.keys()), ROS_BLEND_WEIGHTS)
    first_df = next(iter(loaded.values()))
    join_key = _best_join_key(first_df)

    all_players = (
        pd.concat(
            [df[[join_key]].drop_duplicates() for df in loaded.values()],
            ignore_index=True,
        )
        .drop_duplicates()
        .reset_index(drop=True)
    )

    numeric_count_cols = ["ip", "w", "k", "sv", "hld", "bb", "er", "g", "gs"]
    numeric_rate_cols  = ["era", "whip"]

    blended = all_players.copy()
    for col in numeric_count_cols:
        blended[col] = 0.0
    weight_totals  = pd.Series(0.0, index=blended.index)
    ip_weights     = pd.Series(0.0, index=blended.index)
    era_numerator  = pd.Series(0.0, index=blended.index)
    whip_numerator = pd.Series(0.0, index=blended.index)

    for system, df in loaded.items():
        w = weights[system]
        count_present = [c for c in numeric_count_cols if c in df.columns]
        rate_present  = [c for c in numeric_rate_cols  if c in df.columns]
        sys_data = all_players.merge(
            df[[join_key] + count_present + rate_present]
            .drop_duplicates(subset=[join_key]),
            on=join_key,
            how="left",
        )
        for col in count_present:
            vals = pd.to_numeric(sys_data[col], errors="coerce").fillna(0).values
            blended[col] = blended[col].values + vals * w
        # Track coverage weight for non-null players
        if count_present:
            coverage_mask = sys_data[count_present[0]].notna().values
            weight_totals = pd.Series(
                weight_totals.values + coverage_mask.astype(float) * w,
                index=blended.index,
            )

        ip_vals = pd.to_numeric(sys_data["ip"], errors="coerce").fillna(0).values if "ip" in sys_data.columns else 0.0
        ip_weights = ip_weights.values + ip_vals * w
        ip_weights = pd.Series(ip_weights, index=blended.index)
        if "era" in sys_data.columns:
            era_vals = pd.to_numeric(sys_data["era"], errors="coerce").fillna(0).values
            era_numerator = era_numerator.values + era_vals * ip_vals * w
            era_numerator = pd.Series(era_numerator, index=blended.index)
        if "whip" in sys_data.columns:
            whip_vals = pd.to_numeric(sys_data["whip"], errors="coerce").fillna(0).values
            whip_numerator = whip_numerator.values + whip_vals * ip_vals * w
            whip_numerator = pd.Series(whip_numerator, index=blended.index)

    # Renormalize count stats by per-player coverage weight so a player covered
    # by only some systems gets a true weighted mean rather than a
    # weight-deflated sum. ERA/WHIP need no renormalization: they are computed
    # below as era_numerator / ip_weights, where the blend weight cancels.
    norm = np.maximum(weight_totals.values, 1e-9)
    for col in numeric_count_cols:
        blended[col] = blended[col].values / norm

    with np.errstate(divide="ignore", invalid="ignore"):
        blended["era"]  = np.where(ip_weights > 0, era_numerator  / ip_weights, np.nan)
        blended["whip"] = np.where(ip_weights > 0, whip_numerator / ip_weights, np.nan)

    primary_system = max(weights, key=weights.get)
    primary = loaded[primary_system]
    meta_cols = [c for c in ["player_name", "team", "position"] if c in primary.columns]
    blended = blended.merge(
        primary[[join_key] + meta_cols].drop_duplicates(subset=[join_key]),
        on=join_key,
        how="left",
    )

    for col in ["ip", "w", "k", "sv", "hld", "g", "gs"]:
        if col in blended.columns:
            blended[col] = blended[col].round(1)
    for col in ["era", "whip"]:
        if col in blended.columns:
            blended[col] = blended[col].round(2)

    blended["_systems"] = ",".join(loaded.keys())
    return blended


def apply_pa_adjustment_ros(
    blended_batting: pd.DataFrame,
    depth_charts_ros: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Scale ROS counting stats to Depth Charts ROS projected PA.
    Mirrors apply_pa_adjustment() but uses the ROS Depth Charts file.
    """
    if depth_charts_ros is None:
        depth_charts_ros = load_ros_batting_projections("depthcharts_ros")

    if depth_charts_ros.empty:
        warnings.warn(
            "[projections] Depth Charts ROS not found; PA adjustment skipped.",
            stacklevel=2,
        )
        return blended_batting

    if "pa" not in depth_charts_ros.columns or "pa" not in blended_batting.columns:
        return blended_batting

    join_key = _best_join_key(blended_batting)
    dc_pa = depth_charts_ros[[join_key, "pa"]].rename(columns={"pa": "dc_pa"}).drop_duplicates(subset=[join_key])
    df = blended_batting.merge(dc_pa, on=join_key, how="left")

    blend_pa   = pd.to_numeric(df["pa"], errors="coerce")
    dc_pa_vals = pd.to_numeric(df["dc_pa"], errors="coerce")

    # Players missing from Depth Charts get scale 1.0 (leave stats untouched)
    # instead of NaN, which would wipe out their counting stats.
    scale = (dc_pa_vals / blend_pa.replace(0, np.nan)).clip(0.3, 2.0).fillna(1.0)

    count_cols = ["hr", "rbi", "r", "sb", "h", "bb", "so"]
    for col in count_cols:
        if col in df.columns:
            df[col] = (pd.to_numeric(df[col], errors="coerce") * scale).round(0)

    df["pa"] = dc_pa_vals.fillna(blend_pa)
    df = df.drop(columns=["dc_pa"])
    return df


def apply_ip_adjustment_ros(
    blended_pitching: pd.DataFrame,
    depth_charts_ros: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Scale ROS counting stats to Depth Charts ROS projected IP.
    Mirrors apply_ip_adjustment() but uses the ROS Depth Charts file.
    """
    if depth_charts_ros is None:
        depth_charts_ros = load_ros_pitching_projections("depthcharts_ros")

    if depth_charts_ros.empty:
        warnings.warn(
            "[projections] Depth Charts ROS pitching not found; IP adjustment skipped.",
            stacklevel=2,
        )
        return blended_pitching

    if "ip" not in depth_charts_ros.columns or "ip" not in blended_pitching.columns:
        return blended_pitching

    join_key = _best_join_key(blended_pitching)
    dc_ip = depth_charts_ros[[join_key, "ip"]].rename(columns={"ip": "dc_ip"}).drop_duplicates(subset=[join_key])
    df = blended_pitching.merge(dc_ip, on=join_key, how="left")

    blend_ip   = pd.to_numeric(df["ip"], errors="coerce")
    dc_ip_vals = pd.to_numeric(df["dc_ip"], errors="coerce")

    # Players missing from Depth Charts get scale 1.0 (leave stats untouched)
    # instead of NaN, which would wipe out their counting stats.
    scale = (dc_ip_vals / blend_ip.replace(0, np.nan)).clip(0.2, 2.0).fillna(1.0)

    count_cols = ["w", "k", "sv", "hld", "bb", "er"]
    for col in count_cols:
        if col in df.columns:
            df[col] = (pd.to_numeric(df[col], errors="coerce") * scale).round(1)

    df["ip"] = dc_ip_vals.fillna(blend_ip)
    df = df.drop(columns=["dc_ip"])
    return df


# ---------------------------------------------------------------------------
# Public convenience functions
# ---------------------------------------------------------------------------

def get_blended_batting(pa_adjust: bool = True) -> pd.DataFrame:
    """
    Return PA-adjusted blended batting projections.
    This is the primary entry point for the evaluator.
    """
    df = blend_batting()
    if pa_adjust and not df.empty:
        df = apply_pa_adjustment(df)
    return df


def get_blended_pitching(ip_adjust: bool = True) -> pd.DataFrame:
    """
    Return IP-adjusted blended pitching projections.
    This is the primary entry point for the evaluator.
    """
    df = blend_pitching()
    if ip_adjust and not df.empty:
        df = apply_ip_adjustment(df)
    return df


def get_blended_batting_ros(pa_adjust: bool = True) -> pd.DataFrame:
    """
    Return PA-adjusted blended ROS batting projections.
    Blend: Steamer ROS 50%, ZiPS+DC 30%, Depth Charts ROS 20%.
    Falls back to get_blended_batting() if no ROS files are present.
    """
    df = blend_batting_ros()
    if df.empty:
        warnings.warn(
            "[projections] ROS batting files not found; falling back to full-season projections.",
            stacklevel=2,
        )
        return get_blended_batting(pa_adjust=pa_adjust)
    if pa_adjust:
        df = apply_pa_adjustment_ros(df)
    return df


def get_blended_pitching_ros(ip_adjust: bool = True) -> pd.DataFrame:
    """
    Return IP-adjusted blended ROS pitching projections.
    Falls back to get_blended_pitching() if no ROS files are present.
    """
    df = blend_pitching_ros()
    if df.empty:
        warnings.warn(
            "[projections] ROS pitching files not found; falling back to full-season projections.",
            stacklevel=2,
        )
        return get_blended_pitching(ip_adjust=ip_adjust)
    if ip_adjust:
        df = apply_ip_adjustment_ros(df)
    return df


def get_player_projection(
    player_name: str,
    side: str = "auto",
    use_ros: bool = False,
) -> Optional[dict]:
    """
    Look up blended projections for a single player by name.

    Args:
        player_name: full player name (case-insensitive)
        side: 'batting', 'pitching', or 'auto' (tries batting first)
        use_ros: if True, use ROS blended projections instead of full-season

    Returns:
        dict of projected stats, or None if player not found.
    """
    # Normalize the input name the same way _clean_name normalizes the DataFrame:
    # strip accents, lowercase, strip whitespace. This makes "José Ramírez" and
    # "Jose Ramirez" resolve to the same lookup key.
    name_lower = _normalize_input_name(player_name)

    # ROS lookups use the TRUE rest-of-season feed (Steamer ROS only). The
    # multi-system "ROS" blend re-inflates remaining playing time toward a full
    # season for established players, which distorts mid-season SGP and trade
    # value. _true_ros_* fall back to the blend if Steamer ROS is missing.
    get_bat = _true_ros_batting if use_ros else get_blended_batting
    get_pit = _true_ros_pitching if use_ros else get_blended_pitching

    if side in ("batting", "auto"):
        df = get_bat()
        if not df.empty and "player_name" in df.columns:
            match = df[_clean_name(df["player_name"]) == name_lower]
            if not match.empty:
                return match.iloc[0].to_dict()

    if side in ("pitching", "auto"):
        df = get_pit()
        if not df.empty and "player_name" in df.columns:
            match = df[_clean_name(df["player_name"]) == name_lower]
            if not match.empty:
                return match.iloc[0].to_dict()

    # Fuzzy fallback: partial name match
    if side in ("batting", "auto"):
        df = get_bat()
        if not df.empty and "player_name" in df.columns:
            mask = _clean_name(df["player_name"]).str.contains(name_lower, na=False)
            if mask.any():
                return df[mask].iloc[0].to_dict()

    if side in ("pitching", "auto"):
        df = get_pit()
        if not df.empty and "player_name" in df.columns:
            mask = _clean_name(df["player_name"]).str.contains(name_lower, na=False)
            if mask.any():
                return df[mask].iloc[0].to_dict()

    return None


# ---------------------------------------------------------------------------
# Mid-season blending: actual YTD stats + ROS projected remaining stats
# ---------------------------------------------------------------------------
#
# The conceptually correct way to project a player's final season line
# once the season has started is:
#
#   projected_season_total = actual_ytd_stats + ros_projected_remaining_stats
#
# This is cleaner than a fraction-weighted blend because:
#   - Different players have different sample sizes; we don't need a global
#     "season fraction" — the ROS projection already accounts for remaining games.
#   - Rate stats (ERA, WHIP, AVG) are re-derived from their components after
#     combining actual and projected counting totals.
#
# Usage example (mid-season):
#   from data_fetcher import fetch_fangraphs_batting_actuals
#   from projections import get_season_batting_blend
#
#   ytd_batting = fetch_fangraphs_batting_actuals(year=2026)
#   ros_batting = get_blended_batting_ros()
#   season_proj = get_season_batting_blend(ytd_batting, ros_batting)
#
# The result is a player-level DataFrame of projected FULL SEASON totals,
# ready to pass into the SGP engine for standings forecasting.


def _col_to_float(df: pd.DataFrame, col: str) -> pd.Series:
    if col in df.columns:
        return pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    return pd.Series(0.0, index=df.index)


def get_season_batting_blend(
    actual_batting: Optional[pd.DataFrame],
    ros_batting: Optional[pd.DataFrame],
) -> pd.DataFrame:
    """
    Combine YTD actual batting stats with ROS projected stats to get a
    projected full-season line for each player.

    Logic:
      - For counting stats: season_total = actual_ytd + ros_projected
      - For AVG: recomputed from (actual_H + ros_H) / (actual_AB + ros_AB)
      - Players in actuals but not ROS: use actuals only (season mostly done)
      - Players in ROS but not actuals: use ROS only (hasn't played yet)

    Args:
        actual_batting:  YTD Fangraphs batting stats (from fetch_fangraphs_batting_actuals)
        ros_batting:     ROS blended batting projections (from get_blended_batting_ros)

    Returns:
        DataFrame with projected season totals; columns include player_name,
        team, position, pa, hr, rbi, r, sb, avg, h, ab.
    """
    if actual_batting is None or actual_batting.empty:
        return ros_batting if ros_batting is not None else pd.DataFrame()
    if ros_batting is None or ros_batting.empty:
        return actual_batting

    join_key = "player_name"
    act  = actual_batting.copy()
    ros  = ros_batting.copy()

    # Normalize name for join
    act["_key"] = _clean_name(act[join_key]) if join_key in act.columns else act.index.astype(str)
    ros["_key"] = _clean_name(ros[join_key]) if join_key in ros.columns else ros.index.astype(str)

    # Outer merge: keep all players from either source
    merged = act.merge(ros, on="_key", how="outer", suffixes=("_act", "_ros"))

    count_cols = ["hr", "rbi", "r", "sb", "h", "ab", "pa", "bb", "so"]
    blended = pd.DataFrame()
    blended["_key"] = merged["_key"]

    # Player name and metadata — prefer actual, fall back to ROS
    for meta in ("player_name", "team", "position"):
        act_col = f"{meta}_act"
        ros_col = f"{meta}_ros"
        if act_col in merged.columns and ros_col in merged.columns:
            blended[meta] = merged[act_col].combine_first(merged[ros_col])
        elif act_col in merged.columns:
            blended[meta] = merged[act_col]
        elif ros_col in merged.columns:
            blended[meta] = merged[ros_col]

    # Sum counting stats
    for col in count_cols:
        act_vals = _col_to_float(merged, f"{col}_act")
        ros_vals = _col_to_float(merged, f"{col}_ros")
        blended[col] = (act_vals + ros_vals).round(0).astype("Int64")

    # Recompute AVG from combined H / AB
    h_total  = _col_to_float(merged, "h_act")  + _col_to_float(merged, "h_ros")
    ab_total = _col_to_float(merged, "ab_act") + _col_to_float(merged, "ab_ros")
    with np.errstate(divide="ignore", invalid="ignore"):
        blended["avg"] = np.where(ab_total > 0, (h_total / ab_total).round(3), np.nan)

    blended["_source"] = "actual+ros"
    return blended.drop(columns=["_key"])


def get_season_pitching_blend(
    actual_pitching: Optional[pd.DataFrame],
    ros_pitching: Optional[pd.DataFrame],
) -> pd.DataFrame:
    """
    Combine YTD actual pitching stats with ROS projected stats to get a
    projected full-season line for each pitcher.

    Logic:
      - Counting stats: season_total = actual_ytd + ros_projected
      - ERA:  recomputed from (actual_ER + ros_ER) / (actual_IP + ros_IP) * 9
      - WHIP: recomputed from ((actual_H+BB) + (ros_H+BB)) / (actual_IP + ros_IP)
              (approximated using projected WHIP * projected IP for ros component)

    Args:
        actual_pitching: YTD Fangraphs pitching stats
        ros_pitching:    ROS blended pitching projections

    Returns:
        DataFrame with projected season totals; includes ip, w, k, sv, era, whip.
    """
    if actual_pitching is None or actual_pitching.empty:
        return ros_pitching if ros_pitching is not None else pd.DataFrame()
    if ros_pitching is None or ros_pitching.empty:
        return actual_pitching

    join_key = "player_name"
    act  = actual_pitching.copy()
    ros  = ros_pitching.copy()

    act["_key"] = _clean_name(act[join_key]) if join_key in act.columns else act.index.astype(str)
    ros["_key"] = _clean_name(ros[join_key]) if join_key in ros.columns else ros.index.astype(str)

    merged = act.merge(ros, on="_key", how="outer", suffixes=("_act", "_ros"))

    blended = pd.DataFrame()
    blended["_key"] = merged["_key"]

    for meta in ("player_name", "team", "position"):
        act_col, ros_col = f"{meta}_act", f"{meta}_ros"
        if act_col in merged.columns and ros_col in merged.columns:
            blended[meta] = merged[act_col].combine_first(merged[ros_col])
        elif act_col in merged.columns:
            blended[meta] = merged[act_col]
        elif ros_col in merged.columns:
            blended[meta] = merged[ros_col]

    # Counting stats
    count_cols = ["ip", "w", "k", "sv", "bb", "er", "g", "gs"]
    for col in count_cols:
        act_vals = _col_to_float(merged, f"{col}_act")
        ros_vals = _col_to_float(merged, f"{col}_ros")
        blended[col] = (act_vals + ros_vals).round(1)

    # ERA: sum ER / sum IP * 9
    er_total  = _col_to_float(merged, "er_act") + _col_to_float(merged, "er_ros")
    ip_total  = _col_to_float(merged, "ip_act") + _col_to_float(merged, "ip_ros")
    with np.errstate(divide="ignore", invalid="ignore"):
        blended["era"] = np.where(ip_total > 0, (er_total / ip_total * 9).round(2), np.nan)

    # WHIP: approximate from actual WHIP*IP + projected WHIP*IP
    act_ip   = _col_to_float(merged, "ip_act")
    ros_ip   = _col_to_float(merged, "ip_ros")
    act_whip = _col_to_float(merged, "whip_act") if "whip_act" in merged.columns else pd.Series(0.0, index=merged.index)
    ros_whip = _col_to_float(merged, "whip_ros") if "whip_ros" in merged.columns else pd.Series(0.0, index=merged.index)
    whip_num = act_whip * act_ip + ros_whip * ros_ip
    with np.errstate(divide="ignore", invalid="ignore"):
        blended["whip"] = np.where(ip_total > 0, (whip_num / ip_total).round(3), np.nan)

    blended["_source"] = "actual+ros"
    return blended.drop(columns=["_key"])


def get_season_blended_batting(year: Optional[int] = None, force_actuals: bool = False) -> pd.DataFrame:
    """
    High-level entry point for mid-season batting projections.

    Fetches YTD actuals (if the season has started) and ROS projections,
    then blends them into projected season totals. Falls back to pre-season
    projections if no actuals exist or pybaseball is not installed.

    Args:
        year:           season year (defaults to current year from data files)
        force_actuals:  re-download YTD stats even if cached
    """
    import datetime as _dt
    yr = year or _dt.date.today().year

    actuals = pd.DataFrame()
    try:
        from data_fetcher import fetch_fangraphs_batting_actuals
        actuals = fetch_fangraphs_batting_actuals(year=yr, force=force_actuals)
    except ImportError:
        pass  # pybaseball not installed; fall through to pre-season
    except Exception as exc:
        warnings.warn(f"[projections] Failed to fetch batting actuals: {exc}", stacklevel=2)

    if actuals.empty:
        # Pre-season or fetch failed; use pre-season projections
        return get_blended_batting()

    ros = _true_ros_batting()
    return get_season_batting_blend(actuals, ros)


def _true_ros_batting() -> pd.DataFrame:
    """
    Rest-of-season batting projection for the YTD+ROS season blend.

    Uses **Steamer ROS only**: it is the one genuinely rest-of-season,
    injury-aware system available via the Fangraphs API. The other "ROS"
    feeds (zipsdc, fangraphsdc) actually return full-season lines, so blending
    them in re-inflates remaining playing time to a full season and makes the
    season blend double-count YTD. Falls back to the multi-system ROS blend
    only if Steamer ROS is missing.
    """
    _refresh_steamer_ros_if_stale()
    try:
        steamer = load_ros_batting_projections("steamer_ros")
        # Return Steamer's own remaining playing time as-is. Do NOT apply the
        # ROS PA adjustment — it rescales PA toward full-season Depth Charts,
        # which is the inflation we are trying to avoid.
        if steamer is not None and not steamer.empty and "pa" in steamer.columns:
            return steamer
    except Exception as exc:
        warnings.warn(f"[projections] Steamer ROS batting unavailable: {exc}", stacklevel=2)
    return get_blended_batting_ros()


def get_season_blended_pitching(year: Optional[int] = None, force_actuals: bool = False) -> pd.DataFrame:
    """
    High-level entry point for mid-season pitching projections.

    Fetches YTD actuals and ROS projections, blends into projected season totals.
    Falls back to pre-season projections if no actuals exist or pybaseball
    is not installed.
    """
    import datetime as _dt
    yr = year or _dt.date.today().year

    actuals = pd.DataFrame()
    try:
        from data_fetcher import fetch_fangraphs_pitching_actuals
        actuals = fetch_fangraphs_pitching_actuals(year=yr, force=force_actuals)
    except ImportError:
        pass  # pybaseball not installed; fall through to pre-season
    except Exception as exc:
        warnings.warn(f"[projections] Failed to fetch pitching actuals: {exc}", stacklevel=2)

    if actuals.empty:
        return get_blended_pitching()

    ros = _true_ros_pitching()
    return get_season_pitching_blend(actuals, ros)


def _true_ros_pitching() -> pd.DataFrame:
    """Rest-of-season pitching projection (Steamer ROS only). See
    _true_ros_batting for why the other 'ROS' feeds are excluded."""
    _refresh_steamer_ros_if_stale()
    try:
        steamer = load_ros_pitching_projections("steamer_ros")
        if steamer is not None and not steamer.empty and "ip" in steamer.columns:
            return steamer
    except Exception as exc:
        warnings.warn(f"[projections] Steamer ROS pitching unavailable: {exc}", stacklevel=2)
    return get_blended_pitching_ros()


# ---------------------------------------------------------------------------
# CLI — quick diagnostic
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    print("\n=== Trade Winds Projections Diagnostic ===\n")

    batting = get_blended_batting()
    pitching = get_blended_pitching()

    if not batting.empty:
        print(f"Batting projections loaded: {len(batting)} players")
        print(f"  Systems: {batting['_systems'].iloc[0]}")
        print(f"  Sample columns: {list(batting.columns[:10])}")
        print(batting[["player_name", "pa", "hr", "rbi", "r", "sb", "avg"]].head(10).to_string(index=False))
    else:
        print("No batting projections loaded. Check data/projections/ for missing CSVs.")

    print()

    if not pitching.empty:
        print(f"Pitching projections loaded: {len(pitching)} players")
        print(pitching[["player_name", "ip", "w", "k", "sv", "era", "whip"]].head(10).to_string(index=False))
    else:
        print("No pitching projections loaded. Check data/projections/ for missing CSVs.")

    # Test single-player lookup if name passed as arg
    if len(sys.argv) > 1:
        name = " ".join(sys.argv[1:])
        print(f"\nLooking up: {name}")
        result = get_player_projection(name)
        if result:
            print({k: v for k, v in result.items() if not k.startswith("_")})
        else:
            print(f"Player not found: {name}")
