"""
calibrate_weights.py — Post-season projection accuracy auditor and weight optimizer.

Compares each projection system's pre-season forecasts against actual final
stats for a completed season, then recommends optimal blend weights for the
following year.

Usage
-----
  # Archive the current pre-season projections (run each March before the season):
  python calibrate_weights.py --archive 2026

  # After the 2026 season ends, compute errors and optimal weights:
  python calibrate_weights.py 2026

  # Dry-run: show errors without writing weight files:
  python calibrate_weights.py 2026 --dry-run

  # Split weights by player type (recommended once you have 2+ years of data):
  python calibrate_weights.py 2026 --split-by-type

How it works
------------
1. Loads actual Fangraphs season stats for {year} via pybaseball.
2. Loads pre-season projection CSVs archived at:
       data/projections/archive/{year}/{system}_{side}.csv
   These must have been saved with --archive BEFORE the season started.
3. Matches players by name (normalized) or player_id.
4. For each stat (HR, RBI, R, SB, W, K, SV, ERA, WHIP), computes:
   - MAE  (mean absolute error) per system
   - RMSE (root mean squared error) per system
   - Bias (mean signed error: positive = over-projected)
   Rate stats (AVG, ERA, WHIP) are weighted by actual playing time (PA/IP).
5. Computes optimal blend weights via inverse-MAE weighting across all stats,
   with each stat's MAE normalized by its SGP denominator
   (data/league_history/sgp_denominators.json) so errors are compared in
   standings-gain units. Optionally computes separate weights for SP, RP,
   and batters.
6. Saves results to:
   - data/calibration/weights_{year}.json  (for projections.py to load)
   - data/calibration/errors_{year}.json   (full error report)

Weight file format (weights_{year}.json)
-----------------------------------------
{
  "year": 2026,
  "method": "inverse_mae",
  "weights": {"atc": 0.42, "steamer": 0.36, "zips": 0.22},
  "weights_by_type": {
    "batter": {"atc": 0.44, "steamer": 0.34, "zips": 0.22},
    "sp":     {"atc": 0.38, "steamer": 0.42, "zips": 0.20},
    "rp":     {"atc": 0.35, "steamer": 0.45, "zips": 0.20}
  },
  "n_players_compared": 412,
  "generated_at": "2026-11-15T14:32:01"
}

projections.py reads this file if present and uses those weights in place of
the hardcoded BLEND_WEIGHTS dict.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import warnings
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

# ── Ensure move_evaluator package is on the path ──────────────────────────────
_ME_DIR = Path(__file__).parent
if str(_ME_DIR) not in sys.path:
    sys.path.insert(0, str(_ME_DIR))

from data_fetcher import (
    PROJ_DIR,
    fetch_fangraphs_batting_actuals,
    fetch_fangraphs_pitching_actuals,
)

CALIBRATION_DIR = _ME_DIR / "data" / "calibration"
ARCHIVE_DIR     = PROJ_DIR / "archive"
CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)

# ── Stats to evaluate per side ────────────────────────────────────────────────

BATTING_EVAL_STATS  = ["hr", "rbi", "r", "sb", "avg"]
PITCHING_EVAL_STATS = ["w", "k", "sv", "era", "whip"]

# Higher-weight stats matter more to AYRL 5x5 standings; used in combined error.
BATTING_STAT_WEIGHTS  = {"hr": 1.5, "rbi": 1.5, "r": 1.0, "sb": 1.2, "avg": 0.8}
PITCHING_STAT_WEIGHTS = {"w": 1.0,  "k":   1.5, "sv": 1.2, "era": 1.5, "whip": 1.3}

# Rate stats are weighted by actual playing time when computing errors, so a
# 12-IP reliever's ERA miss doesn't count the same as a 200-IP ace's.
RATE_STAT_PT_COL = {"avg": "pa", "era": "ip", "whip": "ip"}

# ── SGP denominators (converts raw stat error into standings-gain units) ─────

_SGP_DENOM_PATH = _ME_DIR / "data" / "league_history" / "sgp_denominators.json"

# AYRL 5x5 category -> key in sgp_denominators.json. The names match 1:1 today;
# the map is kept explicit so a rename on either side fails loudly here.
SGP_DENOM_KEYS = {
    "hr": "hr", "rbi": "rbi", "r": "r", "sb": "sb", "avg": "avg",
    "w": "w", "k": "k", "sv": "sv", "era": "era", "whip": "whip",
}


def load_sgp_denominators(path: Path = _SGP_DENOM_PATH) -> Optional[dict[str, float]]:
    """
    Load per-category SGP denominators from data/league_history/.

    A denominator is the mean stat gap between adjacent AYRL standings
    positions (e.g. avg 0.0021, k 42.09), so MAE / denominator expresses a
    system's error in standings points rather than raw stat units.

    Returns {canonical_stat: denominator} or None if the file is missing or
    unreadable (callers then fall back to raw-MAE weighting).
    """
    try:
        doc = json.loads(Path(path).read_text())
        raw = doc.get("denominators", {})
        out: dict[str, float] = {}
        for stat, key in SGP_DENOM_KEYS.items():
            v = raw.get(key)
            if v is not None and float(v) > 0:
                out[stat] = float(v)
        return out or None
    except Exception:
        return None

# Full-season projection systems we evaluate
FULL_SEASON_SYSTEMS = ["atc", "steamer", "zips"]

# Column name normalization (mirrors projections.py but standalone)
_BAT_COL_ALIASES: dict[str, list[str]] = {
    "player_name": ["Name", "name", "PlayerName"],
    "player_id":   ["playerid", "PlayerId"],
    "team":        ["Team", "team"],
    "pa":          ["PA", "pa"],
    "hr":          ["HR", "hr"],
    "rbi":         ["RBI", "rbi"],
    "r":           ["R", "r"],
    "sb":          ["SB", "sb"],
    "avg":         ["AVG", "avg", "BA"],
    "position":    ["Pos", "Position", "pos"],
}

_PIT_COL_ALIASES: dict[str, list[str]] = {
    "player_name": ["Name", "name", "PlayerName"],
    "player_id":   ["playerid", "PlayerId"],
    "team":        ["Team", "team"],
    "ip":          ["IP", "ip"],
    "era":         ["ERA", "era"],
    "whip":        ["WHIP", "whip"],
    "w":           ["W", "w"],
    "k":           ["SO", "K"],
    "sv":          ["SV", "sv"],
    "position":    ["Pos", "Position", "pos"],
    "gs":          ["GS", "gs"],
}


def _normalize_cols(df: pd.DataFrame, aliases: dict) -> pd.DataFrame:
    rename: dict[str, str] = {}
    for canonical, variants in aliases.items():
        for v in variants:
            if v in df.columns and canonical not in df.columns:
                rename[v] = canonical
                break
    return df.rename(columns=rename)


def _clean_name(s: pd.Series) -> pd.Series:
    return (
        s.astype(str).str.lower().str.strip()
        .str.normalize("NFKD")
        .str.encode("ascii", errors="ignore").str.decode("ascii")
    )


# ---------------------------------------------------------------------------
# Archiving current projections
# ---------------------------------------------------------------------------

def archive_projections(year: int) -> None:
    """
    Copy current data/projections/*.csv to data/projections/archive/{year}/.

    Run this each March BEFORE the season starts so calibrate_weights can
    compare end-of-season actuals against these pre-season forecasts.
    """
    dest = ARCHIVE_DIR / str(year)
    dest.mkdir(parents=True, exist_ok=True)

    copied = 0
    skipped = 0
    for src in PROJ_DIR.glob("*.csv"):
        # Don't copy ROS files or previously-archived files
        if "ros" in src.stem.lower() or "archive" in str(src):
            continue
        dst = dest / src.name
        if dst.exists():
            print(f"  [skip] {src.name} already archived")
            skipped += 1
        else:
            shutil.copy2(src, dst)
            print(f"  [copy] {src.name}")
            copied += 1

    print(f"\nArchived {copied} files to {dest}/ ({skipped} already existed).")
    if copied == 0 and skipped == 0:
        print("  No CSV files found in data/projections/ — did you import them first?")


# ---------------------------------------------------------------------------
# Loading archived projections
# ---------------------------------------------------------------------------

def load_archived_projections(
    year: int,
    system: str,
    side: str,
    aliases: dict,
) -> pd.DataFrame:
    """Load a single archived projection CSV and normalize columns."""
    arch_dir = ARCHIVE_DIR / str(year)
    if not arch_dir.exists():
        return pd.DataFrame()

    side_char = "batting" if side == "batting" else "pitching"
    filename  = f"{system}_{side_char}.csv"
    path      = arch_dir / filename

    if not path.exists():
        return pd.DataFrame()

    df = pd.read_csv(path)
    df = _normalize_cols(df, aliases)
    df["_system"] = system
    return df


# ---------------------------------------------------------------------------
# Error computation
# ---------------------------------------------------------------------------

def _error_mask(
    predicted: np.ndarray,
    actual: np.ndarray,
    weights: Optional[np.ndarray] = None,
) -> Optional[np.ndarray]:
    """Shared finite-value mask; returns None when fewer than 5 comparable rows."""
    mask = np.isfinite(predicted) & np.isfinite(actual)
    if weights is not None:
        mask &= np.isfinite(weights) & (weights > 0)
    if mask.sum() < 5:
        return None
    return mask


def _mae(
    predicted: np.ndarray,
    actual: np.ndarray,
    weights: Optional[np.ndarray] = None,
) -> float:
    mask = _error_mask(predicted, actual, weights)
    if mask is None:
        return np.nan
    err = np.abs(predicted[mask] - actual[mask])
    if weights is None:
        return float(err.mean())
    return float(np.average(err, weights=weights[mask]))


def _rmse(
    predicted: np.ndarray,
    actual: np.ndarray,
    weights: Optional[np.ndarray] = None,
) -> float:
    mask = _error_mask(predicted, actual, weights)
    if mask is None:
        return np.nan
    sq = (predicted[mask] - actual[mask]) ** 2
    if weights is None:
        return float(np.sqrt(sq.mean()))
    return float(np.sqrt(np.average(sq, weights=weights[mask])))


def _bias(
    predicted: np.ndarray,
    actual: np.ndarray,
    weights: Optional[np.ndarray] = None,
) -> float:
    mask = _error_mask(predicted, actual, weights)
    if mask is None:
        return np.nan
    err = predicted[mask] - actual[mask]
    if weights is None:
        return float(err.mean())
    return float(np.average(err, weights=weights[mask]))


def compute_system_errors(
    projected: pd.DataFrame,
    actuals: pd.DataFrame,
    eval_stats: list[str],
    join_key: str = "player_name",
) -> dict[str, dict[str, float]]:
    """
    Compute per-stat errors for one projection system vs actuals.

    Counting-stat errors are unweighted per-player means. Rate-stat errors
    (AVG, ERA, WHIP; see RATE_STAT_PT_COL) are weighted by actual playing
    time (PA or IP), so low-usage players don't distort rate accuracy.

    Returns:
        {stat: {"mae": float, "rmse": float, "bias": float, "n": int}}
    """
    if projected.empty or actuals.empty:
        return {}

    # Name-normalize for joining
    proj = projected.copy()
    act  = actuals.copy()

    if join_key == "player_name":
        proj["_key"] = _clean_name(proj["player_name"])
        act["_key"]  = _clean_name(act["player_name"])
    else:
        proj["_key"] = proj[join_key].astype(str).str.strip()
        act["_key"]  = act[join_key].astype(str).str.strip()

    # Merge: keep only players present in both datasets
    merged = proj.merge(act, on="_key", how="inner", suffixes=("_proj", "_act"))
    if merged.empty:
        return {}

    errors: dict[str, dict[str, float]] = {}
    for stat in eval_stats:
        pcol = f"{stat}_proj" if f"{stat}_proj" in merged.columns else stat
        acol = f"{stat}_act"  if f"{stat}_act"  in merged.columns else stat

        # If same name after merge (no collision), fallback
        if pcol not in merged.columns:
            pcol = stat
        if acol not in merged.columns:
            acol = stat
        if pcol not in merged.columns or acol not in merged.columns:
            continue
        if pcol == acol:
            continue

        p_vals = pd.to_numeric(merged[pcol], errors="coerce").values
        a_vals = pd.to_numeric(merged[acol], errors="coerce").values
        n      = int(np.isfinite(p_vals).sum())

        # Playing-time weights for rate stats: prefer actual PA/IP, fall back
        # to the unsuffixed or projected column if actuals lack it.
        pt_weights: Optional[np.ndarray] = None
        pt_col = RATE_STAT_PT_COL.get(stat)
        if pt_col is not None:
            for cand in (f"{pt_col}_act", pt_col, f"{pt_col}_proj"):
                if cand in merged.columns:
                    pt_weights = pd.to_numeric(merged[cand], errors="coerce").values
                    break

        errors[stat] = {
            "mae":  _mae(p_vals, a_vals, pt_weights),
            "rmse": _rmse(p_vals, a_vals, pt_weights),
            "bias": _bias(p_vals, a_vals, pt_weights),
            "n":    n,
        }

    return errors


# ---------------------------------------------------------------------------
# Weight computation — inverse-MAE method
# ---------------------------------------------------------------------------

def compute_optimal_weights(
    system_errors: dict[str, dict[str, dict[str, float]]],
    eval_stats: list[str],
    stat_weights: dict[str, float],
    sgp_denominators: Optional[dict[str, float]] = None,
) -> dict[str, float]:
    """
    Compute optimal blend weights via inverse composite error across all stats.

    For each system, compute a composite error score:
      composite_error = sum(stat_weight * MAE_stat / sgp_denom_stat) / sum(stat_weights)

    Dividing each stat's MAE by its SGP denominator (the mean stat gap between
    adjacent AYRL standings positions, from data/league_history/
    sgp_denominators.json) expresses every error in standings-gain units, so
    an AVG miss and a K miss with equal standings cost contribute equally.
    Without normalization, high-magnitude stats (K MAE ~ 20) swamp
    low-magnitude ones (AVG MAE ~ 0.02).

    Then weight inversely: w_system = (1 / composite_err) / sum(1 / composite_errs)

    Args:
        system_errors:    {system: {stat: {"mae": ..., "rmse": ..., ...}}}
        eval_stats:       stats to include in composite
        stat_weights:     per-stat importance multipliers
        sgp_denominators: {stat: denominator} from load_sgp_denominators().
                          When provided, stats without a denominator entry
                          (non-roto stats) are dropped from the composite.
                          When None, falls back to raw weighted MAE (legacy
                          behaviour, scale-dominated; avoid for real runs).

    Returns:
        {system: normalized_weight}
    """
    composite: dict[str, float] = {}
    for system, stat_errs in system_errors.items():
        total_w = 0.0
        weighted_mae = 0.0
        for stat in eval_stats:
            if stat not in stat_errs:
                continue
            mae = stat_errs[stat].get("mae")
            if mae is None or not np.isfinite(mae):
                continue
            if sgp_denominators is not None:
                denom = sgp_denominators.get(stat)
                if denom is None or denom <= 0:
                    # Not a roto category (no standings value); drop it.
                    continue
                mae = mae / denom
            sw = stat_weights.get(stat, 1.0)
            weighted_mae += sw * mae
            total_w      += sw
        if total_w > 0:
            composite[system] = weighted_mae / total_w
        else:
            composite[system] = np.nan

    # Only use systems with valid composite errors
    valid = {s: e for s, e in composite.items() if np.isfinite(e) and e > 0}
    if not valid:
        # Fall back to equal weights
        n = len(system_errors)
        return {s: round(1.0 / n, 4) for s in system_errors}

    inv = {s: 1.0 / e for s, e in valid.items()}
    total_inv = sum(inv.values())
    return {s: round(w / total_inv, 4) for s, w in inv.items()}


# ---------------------------------------------------------------------------
# Player type classification
# ---------------------------------------------------------------------------

def _classify_player_type(position: str) -> str:
    """Return 'sp', 'rp', or 'batter' from a position string."""
    if not position:
        return "batter"
    pos = str(position).strip().upper().split("/")[0]
    if pos in {"SP", "P"}:
        return "sp"
    if pos in {"RP"}:
        return "rp"
    return "batter"


# ---------------------------------------------------------------------------
# Main calibration routine
# ---------------------------------------------------------------------------

def run_calibration(
    year: int,
    split_by_type: bool = False,
    dry_run: bool = False,
    force_fetch: bool = False,
) -> dict:
    """
    Run full calibration for a completed season.

    Args:
        year:          season to evaluate (must have archived projections)
        split_by_type: compute separate weights for SP, RP, batters
        dry_run:       compute errors but do not write weight files
        force_fetch:   re-download actuals even if cached

    Returns:
        Full results dict (also saved to data/calibration/).

    Known limitation (survivorship bias):
        Actuals are fetched with min_pa=50 / min_ip=10, and errors are computed
        only on players present in BOTH the projections and the actuals. Players
        who busted out entirely (injury, demotion, release) never reach the
        thresholds and are silently excluded, so a system that over-projects
        fragile players is scored only on its survivors and looks more accurate
        than it is. Fixing this requires scoring missing players against a
        zero/replacement-level actual line; deliberately not attempted here.
    """
    print(f"\n=== Trade Winds Projection Calibration: {year} ===\n")

    # ── Check archives exist ──────────────────────────────────────────────
    arch_dir = ARCHIVE_DIR / str(year)
    if not arch_dir.exists():
        print(
            f"ERROR: No archived projections found for {year}.\n"
            f"  Expected: {arch_dir}/\n"
            f"  Run 'python calibrate_weights.py --archive {year+1}' before next season."
        )
        sys.exit(1)

    # ── Fetch actuals ─────────────────────────────────────────────────────
    print("Loading actual stats...")
    bat_actuals = fetch_fangraphs_batting_actuals(year=year, min_pa=50, force=force_fetch)
    pit_actuals = fetch_fangraphs_pitching_actuals(year=year, min_ip=10.0, force=force_fetch)

    if bat_actuals.empty and pit_actuals.empty:
        print(
            f"ERROR: No actual stats found for {year}. "
            "Season may not have completed, or pybaseball returned no data."
        )
        sys.exit(1)

    print(f"  Batting actuals: {len(bat_actuals)} players")
    print(f"  Pitching actuals: {len(pit_actuals)} players")

    # ── Load archived projections per system ──────────────────────────────
    batting_projs:  dict[str, pd.DataFrame] = {}
    pitching_projs: dict[str, pd.DataFrame] = {}

    for system in FULL_SEASON_SYSTEMS:
        bp = load_archived_projections(year, system, "batting",  _BAT_COL_ALIASES)
        pp = load_archived_projections(year, system, "pitching", _PIT_COL_ALIASES)
        if not bp.empty:
            batting_projs[system]  = bp
        if not pp.empty:
            pitching_projs[system] = pp

    if not batting_projs and not pitching_projs:
        print(
            f"ERROR: No archived projection CSVs found for {year} in {arch_dir}/.\n"
            "Expected files like: atc_batting.csv, steamer_batting.csv, ..."
        )
        sys.exit(1)

    print(f"\nArchived systems (batting):  {list(batting_projs.keys())}")
    print(f"Archived systems (pitching): {list(pitching_projs.keys())}")

    # ── Compute per-system errors ─────────────────────────────────────────
    print("\n--- Batting errors (MAE) ---")
    bat_errors:  dict[str, dict] = {}
    for system, proj_df in batting_projs.items():
        errs = compute_system_errors(
            proj_df, bat_actuals, BATTING_EVAL_STATS
        )
        bat_errors[system] = errs
        if errs:
            parts = [
                f"{stat}: {errs[stat]['mae']:.3f} (bias {errs[stat]['bias']:+.3f}, n={errs[stat]['n']})"
                for stat in BATTING_EVAL_STATS if stat in errs
            ]
            print(f"  {system:10s}: " + "  |  ".join(parts))
        else:
            print(f"  {system:10s}: no matchable players")

    print("\n--- Pitching errors (MAE) ---")
    pit_errors: dict[str, dict] = {}
    for system, proj_df in pitching_projs.items():
        errs = compute_system_errors(
            proj_df, pit_actuals, PITCHING_EVAL_STATS
        )
        pit_errors[system] = errs
        if errs:
            parts = [
                f"{stat}: {errs[stat]['mae']:.3f} (bias {errs[stat]['bias']:+.3f}, n={errs[stat]['n']})"
                for stat in PITCHING_EVAL_STATS if stat in errs
            ]
            print(f"  {system:10s}: " + "  |  ".join(parts))
        else:
            print(f"  {system:10s}: no matchable players")

    # ── Compute optimal weights ───────────────────────────────────────────
    print("\n--- Optimal weights ---")

    sgp_denoms = load_sgp_denominators()
    if sgp_denoms is None:
        print(
            f"  WARNING: {_SGP_DENOM_PATH.name} not found or unreadable; "
            "falling back to raw-MAE weighting (scale-dominated)."
        )
    else:
        print(f"  Normalizing errors by SGP denominators ({len(sgp_denoms)} categories).")

    combined_errors: dict[str, dict] = {}
    for system in FULL_SEASON_SYSTEMS:
        combined_errors[system] = {
            **bat_errors.get(system, {}),
            **pit_errors.get(system, {}),
        }
    all_stats   = BATTING_EVAL_STATS + PITCHING_EVAL_STATS
    all_weights = {**BATTING_STAT_WEIGHTS, **PITCHING_STAT_WEIGHTS}

    optimal_weights = compute_optimal_weights(
        combined_errors, all_stats, all_weights, sgp_denominators=sgp_denoms
    )
    print(f"  Optimal weights: {optimal_weights}")
    print(f"  (Current defaults: atc=0.45, steamer=0.35, zips=0.20)")

    # ── Per-type weights (optional) ───────────────────────────────────────
    weights_by_type: dict[str, dict[str, float]] = {}
    if split_by_type and not bat_actuals.empty:
        for ptype in ("sp", "rp", "batter"):
            # Filter pitching actuals to SP/RP
            if ptype in ("sp", "rp"):
                if pit_actuals.empty or "position" not in pit_actuals.columns:
                    continue
                act_sub = pit_actuals[
                    pit_actuals["position"].apply(
                        lambda p: _classify_player_type(str(p)) == ptype
                    )
                ]
                type_errs: dict[str, dict] = {}
                for system, proj_df in pitching_projs.items():
                    errs = compute_system_errors(
                        proj_df, act_sub, PITCHING_EVAL_STATS
                    )
                    type_errs[system] = errs
                weights_by_type[ptype] = compute_optimal_weights(
                    type_errs, PITCHING_EVAL_STATS, PITCHING_STAT_WEIGHTS,
                    sgp_denominators=sgp_denoms,
                )
            else:
                type_errs = {}
                for system, proj_df in batting_projs.items():
                    errs = compute_system_errors(
                        proj_df, bat_actuals, BATTING_EVAL_STATS
                    )
                    type_errs[system] = errs
                weights_by_type[ptype] = compute_optimal_weights(
                    type_errs, BATTING_EVAL_STATS, BATTING_STAT_WEIGHTS,
                    sgp_denominators=sgp_denoms,
                )

        print(f"\n  Per-type weights:")
        for ptype, tw in weights_by_type.items():
            print(f"    {ptype:8s}: {tw}")

    # ── Build results dict ────────────────────────────────────────────────
    # Sample size = the largest per-stat "n" across every system and stat
    # (players matched between projections and actuals). The old code read
    # only the first system's first stat, which under- or misreported it.
    def _max_players_compared(errors_by_system: dict[str, dict]) -> int:
        return max(
            (
                stat_err.get("n", 0)
                for errs in errors_by_system.values()
                for stat_err in errs.values()
            ),
            default=0,
        )

    n_bat_compared = _max_players_compared(bat_errors)
    n_pit_compared = _max_players_compared(pit_errors)

    results = {
        "year":                 year,
        "method":               "inverse_sgp_mae" if sgp_denoms else "inverse_mae",
        "weights":              optimal_weights,
        "weights_by_type":      weights_by_type or None,
        "n_batters_compared":   n_bat_compared,
        "n_pitchers_compared":  n_pit_compared,
        "batting_errors":       bat_errors,
        "pitching_errors":      pit_errors,
        "generated_at":         datetime.now().isoformat(timespec="seconds"),
    }

    # ── Save ──────────────────────────────────────────────────────────────
    if dry_run:
        print("\n[dry-run] Not writing files.")
    else:
        weight_path = CALIBRATION_DIR / f"weights_{year}.json"
        error_path  = CALIBRATION_DIR / f"errors_{year}.json"

        weight_doc = {
            k: v for k, v in results.items()
            if k not in ("batting_errors", "pitching_errors")
        }
        weight_path.write_text(json.dumps(weight_doc, indent=2))
        error_path.write_text(json.dumps(results, indent=2, default=str))

        print(f"\nSaved weight file: {weight_path}")
        print(f"Saved error file:  {error_path}")
        print(
            "\nTo use these weights, set BLEND_WEIGHTS in projections.py or "
            "call load_calibrated_weights() which reads this file automatically."
        )

    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Trade Winds projection calibration tool.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Usage")[0].strip(),
    )
    p.add_argument(
        "year",
        nargs="?",
        type=int,
        help="Season year to calibrate (e.g. 2025). Omit when using --archive.",
    )
    p.add_argument(
        "--archive",
        type=int,
        metavar="YEAR",
        help="Archive current projection CSVs for YEAR (run before season starts).",
    )
    p.add_argument(
        "--split-by-type",
        action="store_true",
        default=False,
        help="Also compute separate weights for SP, RP, and batters.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Compute errors and weights but do not write any files.",
    )
    p.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Re-download actual stats even if cached.",
    )
    return p.parse_args()


if __name__ == "__main__":
    args = _parse_args()

    if args.archive:
        print(f"\nArchiving current projections for {args.archive}...")
        archive_projections(args.archive)
    elif args.year:
        run_calibration(
            year          = args.year,
            split_by_type = args.split_by_type,
            dry_run       = args.dry_run,
            force_fetch   = args.force,
        )
    else:
        print("Usage: python calibrate_weights.py <year>")
        print("       python calibrate_weights.py --archive <year>")
        print("       python calibrate_weights.py --help")
        sys.exit(1)
