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

import warnings
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from data_fetcher import load_projection_csv, load_ros_projection_csv

# ---------------------------------------------------------------------------
# Blend weights
# ---------------------------------------------------------------------------

BLEND_WEIGHTS: dict[str, float] = {
    "atc":     0.45,
    "steamer": 0.35,
    "zips":    0.20,
}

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
    "position":     ["Pos", "Position", "pos", "position"],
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
    "position":     ["Pos", "Position", "pos", "position"],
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


def _normalize_input_name(name: str) -> str:
    """Apply the same normalization as _clean_name to a single input string."""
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
        weights_dict: weights to use (defaults to BLEND_WEIGHTS for full-season,
                      pass ROS_BLEND_WEIGHTS for ROS mode)
    """
    if weights_dict is None:
        weights_dict = BLEND_WEIGHTS
    active = {s: weights_dict[s] for s in available_systems if s in weights_dict}
    if not active:
        raise ValueError("No valid projection systems available to blend.")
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

    blended = all_players.copy()
    # Pre-initialize count columns to 0.0
    for col in numeric_count_cols:
        blended[col] = 0.0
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

    # Compute rate stats from numerators
    with np.errstate(divide="ignore", invalid="ignore"):
        blended["era"]  = np.where(ip_weights > 0, era_numerator  / ip_weights, np.nan)
        blended["whip"] = np.where(ip_weights > 0, whip_numerator / ip_weights, np.nan)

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
    scale = (dc_pa_vals / blend_pa.replace(0, np.nan)).clip(0.3, 2.0)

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

    scale = (dc_ip_vals / blend_ip.replace(0, np.nan)).clip(0.2, 2.0)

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

    scale = (dc_pa_vals / blend_pa.replace(0, np.nan)).clip(0.3, 2.0)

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

    scale = (dc_ip_vals / blend_ip.replace(0, np.nan)).clip(0.2, 2.0)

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

    get_bat = get_blended_batting_ros if use_ros else get_blended_batting
    get_pit = get_blended_pitching_ros if use_ros else get_blended_pitching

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
