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
# Cross-system dispersion helper (shared by full-season and ROS blends)
# ---------------------------------------------------------------------------

def _xsys_sd_covered(cat_arrays: list[np.ndarray]) -> np.ndarray:
    """
    Cross-system SD computed only over the systems that actually cover each
    player (non-NaN values). Requires at least 2 covering systems; players
    with fewer get NaN (downstream simulation falls back to its CV floors
    when the column is absent or NaN).

    This replaces the old fillna(0) construction, which treated a player
    missing from one system as a zero projection and produced a huge fake
    SD (~0.47x the stat for a 2-of-3-coverage player).
    """
    if not cat_arrays:
        return np.array([])
    if len(cat_arrays) < 2:
        return np.full(cat_arrays[0].shape, np.nan)
    stacked = np.column_stack(cat_arrays)
    counts = np.sum(~np.isnan(stacked), axis=1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        sd = np.nanstd(stacked, axis=1, ddof=0)
    return np.where(counts >= 2, sd, np.nan)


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


def _coalesce_meta(loaded: dict[str, pd.DataFrame], weights: dict[str, float],
                   join_key: str) -> pd.DataFrame:
    """[join_key, player_name, team, position], first non-null by system weight."""
    order = sorted(loaded, key=lambda s_: weights.get(s_, 0.0), reverse=True)
    meta = None
    for system in order:
        df = loaded[system]
        cols = [c for c in ["player_name", "team", "position"] if c in df.columns]
        if not cols:
            continue
        part = df[[join_key] + cols].drop_duplicates(subset=[join_key])
        if meta is None:
            meta = part
            continue
        meta = meta.merge(part, on=join_key, how="outer", suffixes=("", "_alt"))
        for c in cols:
            if c + "_alt" in meta.columns:
                if c in meta.columns:
                    meta[c] = meta[c].where(meta[c].notna(), meta[c + "_alt"])
                else:
                    meta[c] = meta[c + "_alt"]
                meta = meta.drop(columns=[c + "_alt"])
    if meta is None:
        return pd.DataFrame(columns=[join_key])
    return meta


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

        # Collect per-system raw values for roto categories (for volatility).
        # NaN is preserved for players a system does not cover, so the SD
        # below is computed only over covering systems (no fillna-0 fake SD).
        roto_this: dict[str, np.ndarray] = {}
        for cat in _roto_bat_cats:
            if cat in cols_present:
                roto_this[cat] = pd.to_numeric(
                    sys_data[cat], errors="coerce"
                ).values
        _sys_roto_vals[system] = roto_this

    # Renormalize by per-player coverage weight so a player covered by only
    # some systems gets a true weighted mean rather than a weight-deflated sum
    # (e.g. a Steamer-only player previously got 0.35x his real stats).
    norm = np.maximum(weight_totals.values, 1e-9)
    for col in numeric_cols:
        blended[col] = blended[col].values / norm

    # --- Cross-system SD for each roto category (Signal 1) ---
    # NaN-aware: only systems covering the player contribute; players covered
    # by fewer than 2 systems get NaN (downstream falls back to CV floors).
    for cat in _roto_bat_cats:
        cat_arrays = [
            _sys_roto_vals[s][cat]
            for s in loaded if cat in _sys_roto_vals.get(s, {})
        ]
        if len(cat_arrays) >= 2:
            blended[f"_xsys_sd_{cat}"] = _xsys_sd_covered(cat_arrays)
        else:
            blended[f"_xsys_sd_{cat}"] = np.nan

    # Count of projection systems covering each player (non-NaN presence)
    n_systems_arr = np.zeros(len(blended))
    for s in loaded:
        vals = _sys_roto_vals.get(s, {})
        if vals:
            first_arr = next(iter(vals.values()))
            n_systems_arr += (~np.isnan(first_arr)).astype(float)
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

    # Attach name/team/position, coalescing across systems in weight order so
    # players missing from the top-weight system (call-ups, fringe arms that
    # only Steamer or ZiPS cover) still get a name and can be looked up.
    blended = blended.merge(_coalesce_meta(loaded, weights, join_key),
                            on=join_key, how="left")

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

        # Collect per-system raw values for roto categories (for volatility).
        # NaN is preserved for players a system does not cover, so the SD
        # below is computed only over covering systems (no fillna-0 fake SD).
        roto_this: dict[str, np.ndarray] = {}
        all_present = count_present + rate_present
        for cat in _roto_pit_cats:
            if cat in all_present:
                roto_this[cat] = pd.to_numeric(
                    sys_data[cat], errors="coerce"
                ).values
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
    # NaN-aware: only systems covering the player contribute; players covered
    # by fewer than 2 systems get NaN (downstream falls back to CV floors).
    for cat in _roto_pit_cats:
        cat_arrays = [
            _sys_roto_vals[s][cat]
            for s in loaded if cat in _sys_roto_vals.get(s, {})
        ]
        if len(cat_arrays) >= 2:
            blended[f"_xsys_sd_{cat}"] = _xsys_sd_covered(cat_arrays)
        else:
            blended[f"_xsys_sd_{cat}"] = np.nan

    # Count of projection systems covering each player (non-NaN presence)
    n_systems_arr = np.zeros(len(blended))
    for s in loaded:
        vals = _sys_roto_vals.get(s, {})
        if vals:
            first_arr = next(iter(vals.values()))
            n_systems_arr += (~np.isnan(first_arr)).astype(float)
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

    # Attach name/team/position, coalescing across systems in weight order so
    # players missing from the top-weight system (call-ups, fringe arms that
    # only Steamer or ZiPS cover) still get a name and can be looked up.
    blended = blended.merge(_coalesce_meta(loaded, weights, join_key),
                            on=join_key, how="left")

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
# PA / IP adjustment (playing-time source)
# ---------------------------------------------------------------------------
# Preseason playing time comes from the mean of ATC and Steamer PA/IP.
# The 2026 audit (audit/2026/projections) found Fangraphs Depth Charts gave
# the top 300 hitters 58 PA too many (87% realized) and top pitchers 23 IP too
# many (78% realized); using the ATC/Steamer mean cut hitter value error ~8%
# (SGP RMSE 3.97 -> 3.66) with almost no change in draft order. Depth Charts
# remains available via pt_source="depthcharts" or an explicit frame.

PT_SOURCE: str = "atc_steamer"
PT_SOURCE_SYSTEMS: tuple = ("atc", "steamer")

_BAT_COUNT_COLS = ["hr", "rbi", "r", "sb", "h", "ab", "bb", "so"]
_PIT_COUNT_COLS = ["w", "k", "sv", "hld", "bb", "er"]


def _consensus_volume(side: str, join_key: str,
                      systems: tuple = PT_SOURCE_SYSTEMS) -> pd.DataFrame:
    """Per-player mean PA (batting) or IP (pitching) across `systems`.

    Coverage-aware: a player in only one system gets that system's value.
    Returns [join_key, vol_col]; empty if no system file is available.
    """
    vol_col = "pa" if side == "batting" else "ip"
    loader = load_batting_projections if side == "batting" else load_pitching_projections
    frames = []
    for system in systems:
        df = loader(system)
        if df.empty or vol_col not in df.columns:
            continue
        df = _coerce_player_id(df)
        if join_key not in df.columns:
            continue
        sub = df[[join_key, vol_col]].drop_duplicates(subset=[join_key]).copy()
        sub[vol_col] = pd.to_numeric(sub[vol_col], errors="coerce")
        frames.append(sub)
    if not frames:
        return pd.DataFrame(columns=[join_key, vol_col])
    return (pd.concat(frames, ignore_index=True)
            .groupby(join_key, as_index=False)[vol_col].mean())


def _rescale_volume(
    df: pd.DataFrame,
    target: pd.Series,
    vol_col: str,
    count_cols: list[str],
    clip: tuple[float, float],
    ndigits: int,
) -> pd.DataFrame:
    """Scale counting stats and volume together to a target PA/IP.

    One scale factor (target / current, clipped) multiplies every counting
    stat, AB included, and the volume itself, so H/AB still equals AVG and
    PA stays consistent with the counting stats when the clip binds.
    Players without a target keep their line (scale 1.0).
    """
    base = pd.to_numeric(df[vol_col], errors="coerce")
    target = pd.to_numeric(target, errors="coerce")
    scale = (target / base.replace(0, np.nan)).clip(*clip).fillna(1.0)
    for col in count_cols:
        if col in df.columns:
            df[col] = (pd.to_numeric(df[col], errors="coerce") * scale).round(ndigits)
    new_vol = (base * scale).fillna(target).fillna(base)
    df[vol_col] = new_vol.round(0 if vol_col == "pa" else 1)
    return df


def _volume_targets(blended: pd.DataFrame, side: str,
                    depth_charts: Optional[pd.DataFrame],
                    pt_source: Optional[str]) -> Optional[pd.Series]:
    """Target PA/IP aligned to `blended`'s rows, or None to skip."""
    vol_col = "pa" if side == "batting" else "ip"
    join_key = _best_join_key(blended)
    pt_source = pt_source or PT_SOURCE
    if depth_charts is None and pt_source == "depthcharts":
        loader = load_batting_projections if side == "batting" else load_pitching_projections
        depth_charts = loader("depthcharts")
        if depth_charts.empty:
            warnings.warn(
                f"[projections] Depth Charts {side} not found; playing-time "
                "adjustment skipped.", stacklevel=3)
            return None
        depth_charts = _coerce_player_id(depth_charts)
    if depth_charts is not None:
        src = depth_charts
    else:
        src = _consensus_volume(side, join_key)
        if src.empty:
            warnings.warn(
                f"[projections] No ATC/Steamer {side} file found; playing-time "
                "adjustment skipped.", stacklevel=3)
            return None
    if vol_col not in src.columns or join_key not in src.columns:
        return None
    tgt = src[[join_key, vol_col]].drop_duplicates(subset=[join_key]).rename(
        columns={vol_col: "_target"})
    return blended[[join_key]].merge(tgt, on=join_key, how="left")["_target"].values


def apply_pa_adjustment(
    blended_batting: pd.DataFrame,
    depth_charts: Optional[pd.DataFrame] = None,
    pt_source: Optional[str] = None,
) -> pd.DataFrame:
    """
    Scale counting stats to the projected-PA source.

    Default source is the ATC/Steamer mean PA (PT_SOURCE). Pass a frame as
    `depth_charts` (any frame with the join key and `pa`) or
    pt_source="depthcharts" to use Fangraphs Depth Charts instead.

    All counting stats including AB are scaled by target / blended PA,
    clipped to [0.3, 2.0]; AVG, OBP, SLG are rates and unchanged.
    """
    if "pa" not in blended_batting.columns:
        return blended_batting
    target = _volume_targets(blended_batting, "batting", depth_charts, pt_source)
    if target is None:
        return blended_batting
    df = blended_batting.copy()
    return _rescale_volume(df, pd.Series(target, index=df.index), "pa",
                           _BAT_COUNT_COLS, (0.3, 2.0), 0)


def apply_ip_adjustment(
    blended_pitching: pd.DataFrame,
    depth_charts: Optional[pd.DataFrame] = None,
    pt_source: Optional[str] = None,
) -> pd.DataFrame:
    """
    Scale counting stats to the projected-IP source (default ATC/Steamer
    mean; see apply_pa_adjustment). ERA and WHIP are rates and unchanged.
    """
    if "ip" not in blended_pitching.columns:
        return blended_pitching
    target = _volume_targets(blended_pitching, "pitching", depth_charts, pt_source)
    if target is None:
        return blended_pitching
    df = blended_pitching.copy()
    return _rescale_volume(df, pd.Series(target, index=df.index), "ip",
                           _PIT_COUNT_COLS, (0.2, 2.0), 1)


# ---------------------------------------------------------------------------
# ROS (Rest of Season) projection blending
# ---------------------------------------------------------------------------
# ATC does not publish ROS projections. Three feeds are loaded:
#   Steamer ROS (steamerr)         true rest-of-season lines, updated daily
#   ZiPS+DC ROS (zipsdc)           full-season-shaped lines
#   Depth Charts ROS (fangraphsdc) full-season-shaped lines
#
# Rates come from Steamer alone. Until November 2026 the rates were blended
# 50 / 30 / 20. The 2026 audit scored both at three dates (Apr 27, Jul 1,
# Jul 3): Steamer alone had 2 to 4% lower player-value error for hitters and
# pitchers each time, and 6 to 14% lower error on saves (audit/2026/
# projections/tables/q3_snapshot_accuracy.md). The other two feeds stay
# loaded because their disagreement with Steamer sets the forecast's
# simulated spread (_xsys_sd_*). To go back to a blend, give them weight
# here; nothing else needs to change.

ROS_BLEND_WEIGHTS: dict[str, float] = {
    "steamer_ros":      1.00,
    "zipsdc_ros":       0.00,
    "depthcharts_ros":  0.00,
}


def _ros_rates_are_mixed() -> bool:
    """True when more than one ROS feed carries weight in the rate blend."""
    return sum(1 for w in ROS_BLEND_WEIGHTS.values() if w > 0) > 1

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

    Uses ROS_BLEND_WEIGHTS (Steamer alone since November 2026; equal weights
    over whatever is loaded if Steamer is missing).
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
    tgt = depth_charts_ros[[join_key, "pa"]].drop_duplicates(subset=[join_key])
    target = blended_batting[[join_key]].merge(tgt, on=join_key, how="left")["pa"].values
    df = blended_batting.copy()
    return _rescale_volume(df, pd.Series(target, index=df.index), "pa",
                           _BAT_COUNT_COLS, (0.3, 2.0), 0)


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
    tgt = depth_charts_ros[[join_key, "ip"]].drop_duplicates(subset=[join_key])
    target = blended_pitching[[join_key]].merge(tgt, on=join_key, how="left")["ip"].values
    df = blended_pitching.copy()
    return _rescale_volume(df, pd.Series(target, index=df.index), "ip",
                           _PIT_COUNT_COLS, (0.2, 2.0), 1)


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
    Blend: ROS_BLEND_WEIGHTS (Steamer ROS alone since November 2026).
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


def _pid_str_series(df: pd.DataFrame) -> pd.Series:
    """
    player_id as clean join strings; '' where missing/unparseable.

    Handles the dtype drift between sources: actuals CSVs carry playerid as
    int64, projection CSVs as object/str, and round-trips through floats can
    introduce a trailing '.0'.
    """
    if "player_id" not in df.columns:
        return pd.Series("", index=df.index, dtype=object)

    def _fmt(v) -> str:
        if pd.isna(v):
            return ""
        if isinstance(v, float):
            return str(int(v)) if float(v).is_integer() else str(v)
        s = str(v).strip()
        if s.endswith(".0") and s[:-2].isdigit():
            s = s[:-2]
        return "" if s.lower() in ("", "nan", "none") else s

    return df["player_id"].map(_fmt).astype(object)


def _season_join_keys(
    act: pd.DataFrame,
    ros: pd.DataFrame,
    join_key: str = "player_name",
) -> tuple[pd.Series, pd.Series]:
    """
    Join keys for the YTD+ROS season blend: Fangraphs playerid first, with
    per-row fallback to the normalized name.

    A row joins on its playerid when the id is present AND appears in the
    other frame's id set; otherwise it falls back to the cleaned name (the
    pre-fix behavior). This keeps two different players who share a name
    (the two-Luis-Garcia class) on separate rows whenever ids are available,
    while frames without ids behave exactly as before.
    """
    def _names(df: pd.DataFrame) -> pd.Series:
        if join_key in df.columns:
            return _clean_name(df[join_key])
        return pd.Series(df.index.astype(str), index=df.index)

    act_names, ros_names = _names(act), _names(ros)
    act_ids,   ros_ids   = _pid_str_series(act), _pid_str_series(ros)

    ros_idset = set(ros_ids[ros_ids != ""])
    act_idset = set(act_ids[act_ids != ""])

    act_key = np.where(
        (act_ids != "") & act_ids.isin(ros_idset),
        "id:" + act_ids, "nm:" + act_names,
    )
    ros_key = np.where(
        (ros_ids != "") & ros_ids.isin(act_idset),
        "id:" + ros_ids, "nm:" + ros_names,
    )
    return (
        pd.Series(act_key, index=act.index),
        pd.Series(ros_key, index=ros.index),
    )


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

    act  = actual_batting.copy()
    ros  = ros_batting.copy()

    # Join playerid-first (both Fangraphs frames carry playerid), falling
    # back per-row to the normalized name when ids are absent.
    act["_key"], ros["_key"] = _season_join_keys(act, ros)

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

    # Pass through cross-system dispersion columns from the ROS side (the
    # YTD portion is realized, so the ROS disagreement IS the remaining
    # uncertainty on the season line). Absent for actuals-only players.
    for c in merged.columns:
        if c.startswith("_xsys_sd_") or c == "_n_systems":
            blended[c] = merged[c]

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

    act  = actual_pitching.copy()
    ros  = ros_pitching.copy()

    # Join playerid-first (both Fangraphs frames carry playerid), falling
    # back per-row to the normalized name when ids are absent.
    act["_key"], ros["_key"] = _season_join_keys(act, ros)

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

    # Pass through cross-system dispersion columns from the ROS side (the
    # YTD portion is realized, so the ROS disagreement IS the remaining
    # uncertainty on the season line). Absent for actuals-only players.
    for c in merged.columns:
        if c.startswith("_xsys_sd_") or c == "_n_systems":
            blended[c] = merged[c]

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


def _ros_align_system(
    base: pd.DataFrame,
    system: str,
    loader,
) -> Optional[pd.DataFrame]:
    """
    Load a secondary ROS system and align its rows to the base (Steamer)
    frame's row order. Joins on player_id when both frames have good id
    coverage, else on normalized name. Returns None when unavailable.
    """
    try:
        df = loader(system)
    except Exception:
        return None
    if df is None or df.empty:
        return None

    if (
        "player_id" in base.columns and "player_id" in df.columns
        and base["player_id"].notna().mean() > 0.8
        and df["player_id"].notna().mean() > 0.8
    ):
        base_key = _pid_str_series(base)
        other_key = _pid_str_series(df)
    else:
        base_key = (
            _clean_name(base["player_name"])
            if "player_name" in base.columns
            else pd.Series(base.index.astype(str), index=base.index)
        )
        other_key = (
            _clean_name(df["player_name"])
            if "player_name" in df.columns
            else pd.Series(df.index.astype(str), index=df.index)
        )

    other = df.copy()
    other["_ros_key"] = other_key.values
    other = other.drop_duplicates(subset=["_ros_key"])
    aligned = pd.DataFrame({"_ros_key": base_key.values}).merge(
        other, on="_ros_key", how="left"
    )
    return aligned


def _blend_ros_rates(
    steamer: pd.DataFrame,
    volume_col: str,
    count_cats: list[str],
    rate_cats: list[str],
    loader,
) -> tuple[pd.DataFrame, dict[str, np.ndarray], dict[str, np.ndarray], np.ndarray]:
    """
    Shared engine for the multi-system ROS RATE blend (defect 7a fix).

    Construction:
      1. Steamer ROS is the only feed with genuine REMAINING-season playing
         time; the zipsdc/fangraphsdc "ROS" feeds return full-season-shaped
         lines (~600 PA / ~200 IP in July). Their VOLUMES are unusable, but
         their RATES are fine — that is the whole trick.
      2. Each system's line is converted to per-volume rates using its OWN
         volume (stat / PA or stat / IP); AVG/ERA/WHIP are already rates.
      3. Rates are blended with ROS_BLEND_WEIGHTS renormalized per player and
         per stat over the systems that actually cover him (same
         coverage-renorm discipline as the full-season blends).
      4. Blended rates are scaled back by Steamer's remaining volume, so the
         output stays a true rest-of-season line.

    Returns (out_frame, blended_values, coverage_counts, volume):
      - blended_values[cat]: blended stat in remaining-season units
        (counting cats scaled by Steamer volume; rate cats left as rates)
      - coverage_counts[cat]: number of systems covering each player for cat
      - volume: Steamer remaining volume array (NaN where missing/zero)

    Players covered by Steamer alone keep their exact Steamer values (the
    caller only overwrites where >= 2 systems cover, avoiding float
    round-trip drift). Cross-system dispersion (defect 7b) is computed by the
    caller from the same per-system scaled projections via _xsys_sd_covered
    (defect 7c: covering systems only, NaN below 2).
    """
    out = steamer.copy().reset_index(drop=True)
    n = len(out)
    vol_raw = pd.to_numeric(out[volume_col], errors="coerce").values.astype(float)
    vol = np.where(vol_raw > 0, vol_raw, np.nan)

    def _rates_from(df: pd.DataFrame, v: np.ndarray) -> dict[str, np.ndarray]:
        rates: dict[str, np.ndarray] = {}
        for cat in count_cats:
            if cat in df.columns:
                rates[cat] = pd.to_numeric(df[cat], errors="coerce").values / v
        for cat in rate_cats:
            if cat in df.columns:
                rates[cat] = pd.to_numeric(df[cat], errors="coerce").values
        return rates

    sys_rates: dict[str, dict[str, np.ndarray]] = {
        "steamer_ros": _rates_from(out, vol)
    }

    for system in ROS_BLEND_WEIGHTS:
        if system == "steamer_ros":
            continue
        aligned = _ros_align_system(out, system, loader)
        if aligned is None or volume_col not in aligned.columns:
            continue
        ovol_raw = pd.to_numeric(aligned[volume_col], errors="coerce").values.astype(float)
        ovol = np.where(ovol_raw > 0, ovol_raw, np.nan)
        rates = _rates_from(aligned, ovol)
        if rates:
            sys_rates[system] = rates

    blended: dict[str, np.ndarray] = {}
    counts: dict[str, np.ndarray] = {}
    per_sys_scaled: dict[str, list[np.ndarray]] = {}

    for cat in count_cats + rate_cats:
        num = np.zeros(n)
        den = np.zeros(n)
        cnt = np.zeros(n)
        scaled_arrays: list[np.ndarray] = []
        for system, rates in sys_rates.items():
            if cat not in rates:
                continue
            w = ROS_BLEND_WEIGHTS.get(system, 0.0)
            vals = rates[cat]
            mask = ~np.isnan(vals)
            num += np.where(mask, vals, 0.0) * w
            den += mask.astype(float) * w
            cnt += mask.astype(float)
            # Per-system projection in remaining-season units (for dispersion)
            scaled_arrays.append(vals * vol if cat in count_cats else vals)
        with np.errstate(invalid="ignore"):
            rate_blend = np.where(den > 0, num / np.maximum(den, 1e-12), np.nan)
        blended[cat] = rate_blend * vol if cat in count_cats else rate_blend
        counts[cat] = cnt
        per_sys_scaled[cat] = scaled_arrays

    # Cross-system dispersion in remaining-season stat units (defect 7b),
    # NaN-aware over covering systems only (defect 7c).
    for cat in count_cats + rate_cats:
        out[f"_xsys_sd_{cat}"] = _xsys_sd_covered(per_sys_scaled.get(cat, []))

    # Systems covering each player: max per-stat coverage count
    if counts:
        out["_n_systems"] = (
            np.nanmax(np.column_stack(list(counts.values())), axis=1).astype(int)
        )
    else:
        out["_n_systems"] = 1

    return out, blended, counts, vol


def _true_ros_batting() -> pd.DataFrame:
    """
    Rest-of-season batting projection for the YTD+ROS season blend and the
    in-season Monte Carlo forecast.

    Volume backbone: **Steamer ROS** — the one genuinely rest-of-season,
    injury-aware feed available via the Fangraphs API. The other "ROS" feeds
    (zipsdc, fangraphsdc) return FULL-SEASON-shaped lines, so their playing
    time is unusable; blending their volumes re-inflates the remaining season
    and double-counts YTD. Their RATES are still informative, so this
    function blends per-PA rates across all covering systems (ROS weights
    renormalized by coverage) and scales the blend to Steamer's remaining PA.
    AVG recombines from blended components (H = AVG_blend x AB_blend, with
    AB = ab_rate_blend x Steamer PA). See _blend_ros_rates for details.

    Also emits _xsys_sd_{hr,r,rbi,sb,avg} (cross-system disagreement scaled
    to Steamer remaining volume, NaN when <2 systems cover) and _n_systems.
    Falls back to the volume-based multi-system ROS blend only if Steamer
    ROS is missing entirely.
    """
    _refresh_steamer_ros_if_stale()
    try:
        steamer = load_ros_batting_projections("steamer_ros")
    except Exception as exc:
        warnings.warn(f"[projections] Steamer ROS batting unavailable: {exc}", stacklevel=2)
        steamer = None
    if steamer is None or steamer.empty or "pa" not in steamer.columns:
        return get_blended_batting_ros()

    # Keep Steamer's own remaining playing time as-is. Do NOT apply the
    # ROS PA adjustment — it rescales PA toward full-season Depth Charts,
    # which is the inflation we are trying to avoid.
    try:
        out, blended, counts, _vol = _blend_ros_rates(
            steamer,
            volume_col="pa",
            count_cats=["hr", "r", "rbi", "sb", "bb", "so", "ab"],
            rate_cats=["avg"],
            loader=load_ros_batting_projections,
        )

        def _overwrite(col: str, new_vals: np.ndarray, cond: np.ndarray):
            orig = (
                pd.to_numeric(out[col], errors="coerce").values
                if col in out.columns
                else np.full(len(out), np.nan)
            )
            out[col] = np.where(cond & ~np.isnan(new_vals), new_vals, orig)

        # With Steamer carrying all the weight there is nothing to overwrite:
        # every player keeps his exact Steamer line, and the other feeds only
        # contribute the _xsys_sd_* and _n_systems columns set above.
        if not _ros_rates_are_mixed():
            return out

        # Overwrite only where >= 2 systems cover the stat; Steamer-only
        # players keep their exact Steamer values.
        for cat in ("hr", "r", "rbi", "sb", "bb", "so", "ab"):
            _overwrite(cat, blended[cat], counts[cat] >= 2)
        _overwrite("avg", blended["avg"], counts["avg"] >= 2)

        # H recombines from blended components wherever AVG or AB moved
        if "h" in out.columns and "avg" in out.columns and "ab" in out.columns:
            moved = (counts["avg"] >= 2) | (counts["ab"] >= 2)
            h_new = (
                pd.to_numeric(out["avg"], errors="coerce").values
                * pd.to_numeric(out["ab"], errors="coerce").values
            )
            _overwrite("h", h_new, moved)

        return out
    except Exception as exc:
        warnings.warn(
            f"[projections] ROS rate blend failed ({exc}); using Steamer ROS alone.",
            stacklevel=2,
        )
        return steamer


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
    """
    Rest-of-season pitching projection: Steamer ROS remaining IP as the
    volume backbone, with per-IP RATES blended across all covering systems
    (the zipsdc/fangraphsdc "ROS" feeds are full-season-shaped, so only
    their rates are used). ERA and WHIP blend directly as rates; ER
    recombines from blended components (ER = ERA_blend x IP / 9). Emits
    _xsys_sd_{w,k,sv,era,whip} in remaining-season units plus _n_systems.
    See _true_ros_batting and _blend_ros_rates for the full construction.
    """
    _refresh_steamer_ros_if_stale()
    try:
        steamer = load_ros_pitching_projections("steamer_ros")
    except Exception as exc:
        warnings.warn(f"[projections] Steamer ROS pitching unavailable: {exc}", stacklevel=2)
        steamer = None
    if steamer is None or steamer.empty or "ip" not in steamer.columns:
        return get_blended_pitching_ros()

    try:
        out, blended, counts, _vol = _blend_ros_rates(
            steamer,
            volume_col="ip",
            count_cats=["w", "k", "sv", "hld", "bb"],
            rate_cats=["era", "whip"],
            loader=load_ros_pitching_projections,
        )

        def _overwrite(col: str, new_vals: np.ndarray, cond: np.ndarray):
            orig = (
                pd.to_numeric(out[col], errors="coerce").values
                if col in out.columns
                else np.full(len(out), np.nan)
            )
            out[col] = np.where(cond & ~np.isnan(new_vals), new_vals, orig)

        if not _ros_rates_are_mixed():
            return out

        # Overwrite only where >= 2 systems cover the stat; Steamer-only
        # players keep their exact Steamer values.
        for cat in ("w", "k", "sv", "hld", "bb"):
            _overwrite(cat, blended[cat], counts[cat] >= 2)
        for cat in ("era", "whip"):
            _overwrite(cat, blended[cat], counts[cat] >= 2)

        # ER recombines from blended components wherever ERA moved
        if "er" in out.columns and "era" in out.columns:
            ip_vals = pd.to_numeric(out["ip"], errors="coerce").values
            er_new = (
                pd.to_numeric(out["era"], errors="coerce").values * ip_vals / 9.0
            )
            _overwrite("er", er_new, counts["era"] >= 2)

        return out
    except Exception as exc:
        warnings.warn(
            f"[projections] ROS rate blend failed ({exc}); using Steamer ROS alone.",
            stacklevel=2,
        )
        return steamer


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
