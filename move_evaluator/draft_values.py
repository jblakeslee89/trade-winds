"""
draft_values.py -- Auction dollar value engine for the AYRL draft.

Converts blended projections into draft auction dollar values using the
existing SGP infrastructure. The draft uses a $260 budget per team (distinct
from the 100-unit FAAB budget for in-season pickups).

Methodology (standard roto auction valuation):
  1. Load blended projections and compute per-player SGP.
  2. Determine replacement level per pool (hitters / pitchers).
  3. Compute above-replacement SGP for each player.
  4. Allocate dollars proportionally within each pool.
  5. Apply positional scarcity adjustment for thin positions (C).
  6. Incorporate Phase 2 injury risk discount.

The cheat sheet can be exported to .xlsx for printing on draft day.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from league_config import get_league_config
from projections import get_blended_batting, get_blended_pitching, _normalize_input_name
from sgp_engine import (
    BATTING_CATS,
    GENERIC_MARKET_DENOMINATORS,
    PITCHING_CATS,
    compute_player_sgp,
    load_or_compute_denominators,
)

BASE_DIR = Path(__file__).parent
DRAFT_LOG_DIR = BASE_DIR / "data" / "draft_log"

# ---------------------------------------------------------------------------
# Draft-specific constants
# ---------------------------------------------------------------------------

DRAFT_BUDGET_PER_TEAM = 260   # $260 per team at the auction
MIN_BID = 1                   # $1 minimum bid per player

# Budget split between batting and pitching pools (standard roto convention)
DEFAULT_HITTING_PCT = 0.67
DEFAULT_PITCHING_PCT = 0.33

# AYRL roster composition (Section 6 of bylaws)
HITTER_SPOTS_PER_TEAM = 14    # C,1B,2B,3B,SS,5xOF,Corner,Middle,2xDH
PITCHER_SPOTS_PER_TEAM = 9    # 9 pitchers

# Positional scarcity multipliers. Thin positions get a premium because
# demand outstrips supply at the top. Catchers are the classic example:
# 12 teams need a catcher but only ~8 have above-average projected value.
POSITION_SCARCITY = {
    "C":  1.15,   # +15% -- thinnest position
    "SS": 1.05,   # +5%  -- thin historically, improving recently
    "2B": 1.02,
    "3B": 1.00,
    "1B": 0.98,   # deepest infield spot
    "OF": 1.00,
    "DH": 0.95,   # anyone can DH; cheapest to fill
}

# Map Fangraphs position strings to scarcity keys
_POS_MAP = {
    "C": "C", "1B": "1B", "2B": "2B", "3B": "3B", "SS": "SS",
    "LF": "OF", "CF": "OF", "RF": "OF", "OF": "OF",
    "DH": "DH", "UT": "DH",
    # Pitchers don't get scarcity adjustment
    "SP": None, "RP": None, "CL": None, "P": None,
}


# ---------------------------------------------------------------------------
# Core valuation
# ---------------------------------------------------------------------------

def compute_draft_values(
    year: int = 2026,
    hitting_pct: float = DEFAULT_HITTING_PCT,
    apply_scarcity: bool = True,
) -> pd.DataFrame:
    """
    Compute auction dollar values for all projected players.

    Returns a DataFrame with columns:
        player_name, player_id, team, position, side,
        pa (or ip), key stat columns, total_sgp, sgp_* columns,
        raw_dollar, dollar_value, injury_risk_score, injury_risk_label,
        pa_confidence_score, pa_confidence_tier
    """
    cfg = get_league_config(year)
    n_teams = cfg.n_teams
    denoms = load_or_compute_denominators()

    # Load projections
    batting_df = get_blended_batting()
    pitching_df = get_blended_pitching()

    if batting_df.empty or pitching_df.empty:
        warnings.warn(
            "[draft_values] Missing projection data. Import from Fangraphs first.",
            stacklevel=2,
        )
        return pd.DataFrame()

    # Filter to eligible MLB teams
    if cfg.eligible_mlb_teams:
        for col in ("team", "Team"):
            if col in batting_df.columns:
                batting_df = batting_df[batting_df[col].isin(cfg.eligible_mlb_teams)]
                break
        for col in ("team", "Team"):
            if col in pitching_df.columns:
                pitching_df = pitching_df[pitching_df[col].isin(cfg.eligible_mlb_teams)]
                break

    # Compute SGP for every player
    bat_rows = _compute_sgp_rows(batting_df, denoms, "batting")
    pit_rows = _compute_sgp_rows(pitching_df, denoms, "pitching")

    # Budget pools
    total_pool = DRAFT_BUDGET_PER_TEAM * n_teams
    hit_pool = total_pool * hitting_pct
    pit_pool = total_pool * (1.0 - hitting_pct)

    hitter_spots = HITTER_SPOTS_PER_TEAM * n_teams
    pitcher_spots = PITCHER_SPOTS_PER_TEAM * n_teams

    # Assign dollar values within each pool
    bat_df = _assign_dollars(bat_rows, hit_pool, hitter_spots)
    pit_df = _assign_dollars(pit_rows, pit_pool, pitcher_spots)

    # Positional scarcity adjustment (hitters only)
    if apply_scarcity:
        bat_df["dollar_value"] = bat_df.apply(_apply_scarcity, axis=1)

    # Volatility adjustment (per-pool, before combining)
    bat_df = _compute_volatility_adjustment(bat_df, denoms)
    pit_df = _compute_volatility_adjustment(pit_df, denoms)

    # Combine
    df = pd.concat([bat_df, pit_df], ignore_index=True)

    # Phase 2: injury risk + PA/IP confidence (informational columns)
    df = _add_injury_info(df)

    # Market values: same pipeline with generic denominators (reveals AYRL edges)
    df = _add_market_values(df, batting_df, pitching_df, hit_pool, pit_pool,
                            hitter_spots, pitcher_spots)

    # Forecast value: calibrated to historical AYRL draft prices
    df = _add_forecast_values(df)

    # Round dollar values
    df["dollar_value"] = df["dollar_value"].round(0).astype(int)
    df["raw_dollar"] = df["raw_dollar"].round(1)
    df["market_value"] = df["market_value"].round(0).astype(int)
    df["forecast_value"] = df["forecast_value"].round(0).astype(int)

    # Sort by dollar value descending
    df = df.sort_values("dollar_value", ascending=False).reset_index(drop=True)
    df.index = df.index + 1  # 1-indexed rank
    df.index.name = "rank"

    return df


def _compute_sgp_rows(
    proj_df: pd.DataFrame,
    denoms: dict[str, float],
    side: str,
) -> pd.DataFrame:
    """Compute SGP for each player in a projection DataFrame."""
    cats = BATTING_CATS if side == "batting" else PITCHING_CATS
    rows = []

    for _, row in proj_df.iterrows():
        sgp = compute_player_sgp(row.to_dict(), denoms, side=side)

        # Derive position
        pos = str(row.get("position", "") or "")
        if side == "pitching" and (not pos or pos == "nan"):
            # Derive SP/RP from starts vs appearances
            gs = float(row.get("gs", 0) or 0)
            g = float(row.get("g", 0) or 0)
            sv = float(row.get("sv", 0) or 0)
            if g > 0 and gs / g >= 0.5:
                pos = "SP"
            elif sv >= 5:
                pos = "CL"
            else:
                pos = "RP"

        entry = {
            "player_name": row.get("player_name", ""),
            "player_id": row.get("player_id", ""),
            "team": row.get("team", ""),
            "position": pos,
            "side": side,
            "total_sgp": sgp["total_sgp"],
        }

        # Per-category SGP
        for cat in cats:
            entry[f"sgp_{cat}"] = sgp.get(cat, 0.0)

        # Key projected stats
        if side == "batting":
            for col in ("pa", "avg", "hr", "rbi", "r", "sb"):
                entry[col] = row.get(col, 0)
        else:
            for col in ("ip", "era", "whip", "w", "k", "sv", "gs", "g"):
                entry[col] = row.get(col, 0)

        # Pass through volatility columns from projections blending
        for vol_col in (
            "_xsys_sd_hr", "_xsys_sd_r", "_xsys_sd_rbi", "_xsys_sd_sb", "_xsys_sd_avg",
            "_xsys_sd_w", "_xsys_sd_k", "_xsys_sd_sv", "_xsys_sd_era", "_xsys_sd_whip",
            "_steamer_spread", "_atc_skew", "_n_systems",
        ):
            if vol_col in row.index:
                entry[vol_col] = row.get(vol_col)

        rows.append(entry)

    return pd.DataFrame(rows)


def _assign_dollars(
    df: pd.DataFrame,
    pool_dollars: float,
    n_roster_spots: int,
) -> pd.DataFrame:
    """
    Assign dollar values using above-replacement SGP allocation.

    Each rostered player gets at least $1. The remaining dollars are
    distributed proportionally to above-replacement SGP.
    """
    if df.empty:
        df["raw_dollar"] = 0.0
        df["dollar_value"] = 0.0
        return df

    # Sort by SGP descending
    df = df.sort_values("total_sgp", ascending=False).reset_index(drop=True)

    # Replacement level: the (n+1)th player
    repl_idx = min(n_roster_spots, len(df) - 1)
    replacement_sgp = df.iloc[repl_idx]["total_sgp"] if repl_idx < len(df) else 0.0

    # Above-replacement SGP
    df["above_repl"] = (df["total_sgp"] - replacement_sgp).clip(lower=0.0)
    total_above_repl = df["above_repl"].sum()

    # Discretionary dollars (total pool minus $1 per roster spot)
    discretionary = pool_dollars - (n_roster_spots * MIN_BID)
    if discretionary < 0:
        discretionary = 0

    # Allocate
    if total_above_repl > 0:
        df["raw_dollar"] = MIN_BID + (df["above_repl"] / total_above_repl) * discretionary
    else:
        df["raw_dollar"] = MIN_BID

    # Sub-replacement players get $0 (they wouldn't be drafted)
    df.loc[df["above_repl"] <= 0, "raw_dollar"] = 0.0

    df["dollar_value"] = df["raw_dollar"]
    df = df.drop(columns=["above_repl"])

    return df


def _apply_scarcity(row: pd.Series) -> float:
    """Apply positional scarcity multiplier to a hitter's dollar value."""
    if row.get("side") != "batting":
        return row["dollar_value"]

    pos = str(row.get("position", "")).strip()
    # Take primary position (first listed if multi-eligible)
    primary = pos.split("/")[0].split(",")[0].strip()
    scarcity_key = _POS_MAP.get(primary)

    if scarcity_key and scarcity_key in POSITION_SCARCITY:
        return row["dollar_value"] * POSITION_SCARCITY[scarcity_key]
    return row["dollar_value"]


def _compute_volatility_adjustment(
    df: pd.DataFrame,
    denoms: dict[str, float],
) -> pd.DataFrame:
    """
    Apply volatility-adjusted dollar value discount and add consensus grade.

    Three signals combined:
      1. Cross-system SD (inter-system disagreement, normalized to SGP units)
      2. Steamer prediction interval width (within-model outcome variance)
      3. Tier-dependent adjustment curve (expensive players discounted more)

    Adds columns:
      - consensus_grade: A/B/C/D letter (A = high consensus, low disagreement)
      - _positive_skew_flag: True if one system is much more optimistic

    Modifies: dollar_value (applies modest discount for volatile expensive players)
    """
    if df.empty or "dollar_value" not in df.columns:
        df["consensus_grade"] = ""
        df["_positive_skew_flag"] = False
        return df

    # Determine which roto cats are present (batting vs pitching)
    side = df["side"].iloc[0] if "side" in df.columns else "batting"
    if side == "batting":
        roto_cats = ["hr", "r", "rbi", "sb", "avg"]
    else:
        roto_cats = ["w", "k", "sv", "era", "whip"]

    # --- Signal 1: Cross-system disagreement in SGP units ---
    sgp_sds = []
    for cat in roto_cats:
        col = f"_xsys_sd_{cat}"
        if col in df.columns:
            d = denoms.get(cat, 1.0)
            if d > 0:
                sgp_sds.append(pd.to_numeric(df[col], errors="coerce").fillna(0).values / d)
    if sgp_sds:
        cross_sys_sgp_sd = np.mean(sgp_sds, axis=0)
    else:
        cross_sys_sgp_sd = np.zeros(len(df))

    # Percentile-rank within this pool (0-1)
    cross_sd_series = pd.Series(cross_sys_sgp_sd, index=df.index)
    signal1 = cross_sd_series.rank(pct=True).fillna(0.5)

    # --- Signal 2: Steamer prediction interval ---
    if "_steamer_spread" in df.columns:
        spread = pd.to_numeric(df["_steamer_spread"], errors="coerce")
        signal2 = spread.rank(pct=True).fillna(0.5)
    else:
        signal2 = pd.Series(0.5, index=df.index)

    # --- Composite volatility score ---
    composite = signal1 * 0.60 + signal2 * 0.40

    # Coverage penalty: fewer systems = more uncertainty
    if "_n_systems" in df.columns:
        n_sys = pd.to_numeric(df["_n_systems"], errors="coerce").fillna(1)
        coverage_penalty = np.where(n_sys <= 1, 0.15, np.where(n_sys <= 2, 0.05, 0.0))
        composite = (composite + coverage_penalty).clip(0, 1)

    # --- Consensus grade (quartile-based) ---
    def _grade(v: float) -> str:
        if v <= 0.25:
            return "A"
        elif v <= 0.50:
            return "B"
        elif v <= 0.75:
            return "C"
        return "D"

    df["consensus_grade"] = composite.apply(_grade)

    # --- Positive skew flag ---
    if "_atc_skew" in df.columns:
        df["_positive_skew_flag"] = pd.to_numeric(
            df["_atc_skew"], errors="coerce"
        ).fillna(0) > 0.8
    else:
        df["_positive_skew_flag"] = False

    # --- Tier-dependent discount ---
    raw_val = df["dollar_value"].copy()

    def _tier_mult(val: float) -> float:
        if val >= 25.0:
            return 1.0
        elif val >= 15.0:
            return 0.5 + 0.5 * (val - 15.0) / 10.0
        elif val >= 5.0:
            return 0.5 * (val - 5.0) / 10.0
        return 0.0

    MAX_DISCOUNT_RATE = 0.12
    tier_mult = raw_val.apply(_tier_mult)
    discount = tier_mult * composite * MAX_DISCOUNT_RATE * raw_val
    df["dollar_value"] = (raw_val - discount).clip(lower=0)

    # --- Clean up internal volatility columns ---
    drop_cols = [c for c in df.columns if c.startswith("_xsys_sd_")]
    drop_cols += ["_steamer_spread", "_atc_skew", "_n_systems"]
    df = df.drop(columns=[c for c in drop_cols if c in df.columns], errors="ignore")

    return df


def _load_nfbc_adp() -> pd.DataFrame:
    """Load the most recent NFBC ADP snapshot from the cache directory."""
    nfbc_dir = BASE_DIR / "data" / "nfbc_adp"
    files = sorted(nfbc_dir.glob("nfbc_adp_*.csv"), reverse=True)
    if not files:
        return pd.DataFrame()
    try:
        return pd.read_csv(files[0])
    except Exception:
        return pd.DataFrame()


def _add_market_values(
    df: pd.DataFrame,
    batting_df: pd.DataFrame,
    pitching_df: pd.DataFrame,
    hit_pool: float,
    pit_pool: float,
    hitter_spots: int,
    pitcher_spots: int,
) -> pd.DataFrame:
    """
    Compute market consensus dollar values and merge as 'market_value'.

    Primary method: use NFBC ADP rankings (aggregated from hundreds of
    high-stakes drafts) as the player ordering, then distribute AYRL's
    auction dollars across that ordering. This gives "what the market
    thinks each player is worth, priced in AYRL dollars."

    Fallback: if no NFBC ADP data is available, falls back to the generic-
    market SGP calculation using consensus denominators.
    """
    nfbc_df = _load_nfbc_adp()

    if not nfbc_df.empty:
        df = _market_values_from_nfbc(df, nfbc_df, hit_pool, pit_pool,
                                       hitter_spots, pitcher_spots)
    else:
        warnings.warn(
            "[market_values] No NFBC ADP data found. Falling back to "
            "generic-market SGP calculation. Run `fetch_nfbc_adp()` to "
            "get market consensus data.",
            stacklevel=2,
        )
        df = _market_values_from_generic_sgp(df, batting_df, pitching_df,
                                              hit_pool, pit_pool,
                                              hitter_spots, pitcher_spots)
    return df


def _market_values_from_nfbc(
    df: pd.DataFrame,
    nfbc_df: pd.DataFrame,
    hit_pool: float,
    pit_pool: float,
    hitter_spots: int,
    pitcher_spots: int,
) -> pd.DataFrame:
    """
    Convert NFBC ADP rankings into AYRL-calibrated auction dollars.

    The market provides the ranking (who is better than whom). AYRL's
    league parameters provide the pricing (budget, roster size, pool split).

    Algorithm:
      1. Match each player in our projections to their NFBC ADP rank.
      2. Split into hitter and pitcher pools (using our projection sides).
      3. Within each pool, rank by ADP (lower ADP = better).
      4. Set replacement level at the (N+1)th player, where N = total
         roster spots in that pool across all teams.
      5. Distribute the pool's dollars proportionally to above-replacement
         ADP rank distance, so ADP #1 gets the most and replacement-level
         players get $1.
    """
    # Identify the name and ADP columns in the NFBC data
    name_col = next(
        (c for c in nfbc_df.columns if "name" in c.lower() or "player" in c.lower()),
        None,
    )
    adp_col = next((c for c in nfbc_df.columns if "adp" in c.lower()), None)

    if name_col is None or adp_col is None:
        warnings.warn(
            "[market_values] NFBC data missing name/adp columns. "
            f"Found columns: {list(nfbc_df.columns)}. Falling back to generic SGP.",
            stacklevel=2,
        )
        df["market_value"] = 0.0
        return df

    # Build a normalized-name -> ADP lookup from NFBC.
    # Keep the best (lowest) ADP for duplicate names. NFBC lists multiple
    # players with the same name (e.g., two "Julio Rodriguez" entries);
    # our projections refer to the major-league starter, who has the best ADP.
    nfbc_lookup: dict[str, float] = {}
    for _, row in nfbc_df.iterrows():
        name = row.get(name_col)
        adp = row.get(adp_col)
        if pd.notna(name) and pd.notna(adp):
            try:
                norm = _normalize_input_name(str(name))
                adp_val = float(adp)
                if norm not in nfbc_lookup or adp_val < nfbc_lookup[norm]:
                    nfbc_lookup[norm] = adp_val
            except (ValueError, TypeError):
                continue

    # Match each player in our values DataFrame to their NFBC ADP
    df["_nfbc_adp"] = df["player_name"].apply(
        lambda n: nfbc_lookup.get(_normalize_input_name(n), np.nan)
    )

    matched = df["_nfbc_adp"].notna().sum()
    total = len(df[df["total_sgp"] > 0])  # only count players with real projections
    if matched > 0:
        print(f"[market_values] Matched {matched}/{total} projected players to NFBC ADP")

    # Handle two-way players (e.g. Ohtani). In NFBC, two-way players are
    # drafted as a single combined entity. In AYRL, they are split into
    # separate hitter and pitcher rows that can be owned by different teams.
    # We split their ADP using the standard hitting/pitching budget ratio
    # (67/33), which approximates how much of their combined draft cost
    # is attributable to each side.
    #
    # For the hitter row, we create a synthetic ADP as if only the hitting
    # portion of their value existed: ADP * (1 / hitting_share).
    # For the pitcher row: ADP * (1 / pitching_share).
    # This pushes both rows down from the combined ADP, reflecting that
    # neither half alone would go as high as the combined player.
    two_way_names = (
        df[df["_nfbc_adp"].notna()]
        .groupby("player_name")
        .filter(lambda g: g["side"].nunique() > 1)["player_name"]
        .unique()
    )
    if len(two_way_names) > 0:
        for name in two_way_names:
            name_mask = df["player_name"] == name
            combined_adp = df.loc[name_mask, "_nfbc_adp"].iloc[0]
            # Hitter gets 67% of the value -> appears at a worse (higher) ADP
            # reflecting that the hitting half alone wouldn't draft as high
            hit_mask = name_mask & (df["side"] == "batting")
            pit_mask = name_mask & (df["side"] == "pitching")
            df.loc[hit_mask, "_nfbc_adp"] = combined_adp / DEFAULT_HITTING_PCT
            df.loc[pit_mask, "_nfbc_adp"] = combined_adp / DEFAULT_PITCHING_PCT
            print(
                f"[market_values] Two-way split for {name}: "
                f"ADP {combined_adp:.1f} -> hit {combined_adp/DEFAULT_HITTING_PCT:.1f}, "
                f"pit {combined_adp/DEFAULT_PITCHING_PCT:.1f}"
            )

    # Initialize market_value column
    df["market_value"] = 0.0

    # Split into pools and assign dollars using ADP rank order
    for side, pool_dollars, n_spots in [
        ("batting", hit_pool, hitter_spots),
        ("pitching", pit_pool, pitcher_spots),
    ]:
        mask = df["side"] == side
        side_df = df.loc[mask].copy()

        # Players with NFBC ADP: rank by ADP (ascending = better)
        # Players without: rank after all ADP players by their SGP (as tiebreaker)
        has_adp = side_df["_nfbc_adp"].notna()
        max_adp = side_df.loc[has_adp, "_nfbc_adp"].max() if has_adp.any() else 500.0

        # Give unmatched players a synthetic ADP just below the worst matched player,
        # ordered by their SGP so the best unmatched player ranks first among them
        side_df["_sort_adp"] = side_df["_nfbc_adp"].copy()
        if (~has_adp).any():
            unmatched_idx = (
                side_df.loc[~has_adp]
                .sort_values("total_sgp", ascending=False)
                .index
            )
            synthetic_start = max_adp + 1 if pd.notna(max_adp) else 500.0
            synthetic_adps = np.arange(
                synthetic_start, synthetic_start + len(unmatched_idx), dtype=float
            )
            for idx, syn_adp in zip(unmatched_idx, synthetic_adps):
                side_df.at[idx, "_sort_adp"] = syn_adp

        # Sort by ADP (ascending: best player first), keeping original index
        side_df = side_df.sort_values("_sort_adp")

        # Replacement level: the (N+1)th player in the pool
        repl_idx = min(n_spots, len(side_df) - 1)
        repl_adp = side_df.iloc[repl_idx]["_sort_adp"] if repl_idx < len(side_df) else max_adp + 100

        # Convert ADP to a value score using log-inverse transformation.
        # Raw ADP distance is roughly linear, which produces compressed
        # dollar values (top player ~$22). Real auction prices are convex:
        # the #1 player is worth far more than 2x the #50 player.
        #
        # We use log(replacement_ADP / player_ADP) as the value score.
        # This gives ADP #1 (1.2) a score of ~log(270/1.2) = 5.4
        # and ADP #50 (54) a score of ~log(270/54) = 1.6
        # producing the top-heavy distribution that matches real auctions.
        side_df["_above_repl"] = np.log(
            repl_adp / side_df["_sort_adp"].clip(lower=0.5)
        ).clip(lower=0.0)
        total_above_repl = side_df["_above_repl"].sum()

        # Discretionary dollars (pool minus $1 per roster spot)
        discretionary = pool_dollars - (n_spots * MIN_BID)
        if discretionary < 0:
            discretionary = 0

        # Allocate dollars proportionally
        if total_above_repl > 0:
            side_df["_mkt_dollar"] = MIN_BID + (
                side_df["_above_repl"] / total_above_repl
            ) * discretionary
        else:
            side_df["_mkt_dollar"] = MIN_BID

        # Sub-replacement players get $0
        side_df.loc[side_df["_above_repl"] <= 0, "_mkt_dollar"] = 0.0

        # Write back to main df using index alignment
        df.loc[side_df.index, "market_value"] = side_df["_mkt_dollar"]

    # Clean up temp columns
    df = df.drop(columns=["_nfbc_adp", "_sort_adp", "_above_repl", "_mkt_dollar"],
                 errors="ignore")
    return df


def _market_values_from_generic_sgp(
    df: pd.DataFrame,
    batting_df: pd.DataFrame,
    pitching_df: pd.DataFrame,
    hit_pool: float,
    pit_pool: float,
    hitter_spots: int,
    pitcher_spots: int,
) -> pd.DataFrame:
    """
    Fallback: compute market values using generic-market SGP denominators.
    Used when NFBC ADP data is not available.
    """
    mkt_bat = _compute_sgp_rows(batting_df, GENERIC_MARKET_DENOMINATORS, "batting")
    mkt_pit = _compute_sgp_rows(pitching_df, GENERIC_MARKET_DENOMINATORS, "pitching")

    mkt_bat = _assign_dollars(mkt_bat, hit_pool, hitter_spots)
    mkt_pit = _assign_dollars(mkt_pit, pit_pool, pitcher_spots)

    mkt_combined = pd.concat([mkt_bat, mkt_pit], ignore_index=True)

    mkt_lookup = dict(zip(
        zip(mkt_combined["player_name"].str.lower(), mkt_combined["side"]),
        mkt_combined["dollar_value"],
    ))

    df["market_value"] = [
        mkt_lookup.get((n, s), 0.0)
        for n, s in zip(df["player_name"].str.lower(), df["side"])
    ]
    return df


def _add_injury_info(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add Phase 2 injury risk and PA/IP confidence as informational columns.

    Dollar values are NOT reduced; the projections already account for
    expected playing time. Injury info helps the drafter make judgment calls.
    """
    try:
        from injury_model import InjuryRiskModel
        from pa_confidence import assess_playing_time
    except ImportError:
        df["injury_risk_score"] = np.nan
        df["injury_risk_label"] = ""
        df["pa_confidence_score"] = np.nan
        df["pa_confidence_tier"] = ""
        return df

    model = InjuryRiskModel.load()
    scores = []
    labels = []
    conf_scores = []
    conf_tiers = []

    for _, row in df.iterrows():
        side = row["side"]
        pos = str(row.get("position", ""))

        risk_score, risk_label = model.score(
            il_stints=0,
            position=pos,
            projected_pa=int(row.get("pa", 0) or 0) if side == "batting" else None,
            projected_ip=float(row.get("ip", 0) or 0) if side == "pitching" else None,
        )
        scores.append(risk_score)
        labels.append(risk_label)

        conf = assess_playing_time(
            side=side,
            projected_pa=int(row.get("pa", 0) or 0) if side == "batting" else None,
            projected_ip=float(row.get("ip", 0) or 0) if side == "pitching" else None,
            gs=int(row.get("gs", 0) or 0) if side == "pitching" else None,
            g=int(row.get("g", 0) or 0) if side == "pitching" else None,
            injury_risk_score=risk_score,
            position=pos,
        )
        conf_scores.append(conf.confidence_score)
        conf_tiers.append(conf.confidence_tier)

    df["injury_risk_score"] = scores
    df["injury_risk_label"] = labels
    df["pa_confidence_score"] = conf_scores
    df["pa_confidence_tier"] = conf_tiers

    return df


# ---------------------------------------------------------------------------
# Forecast value: calibrated to historical AYRL auction prices
# ---------------------------------------------------------------------------

def _load_draft_history() -> pd.DataFrame:
    """
    Load all historical draft CSVs from data/draft_log/draft_YYYY.csv.

    Returns a DataFrame with columns: position, team, price, player_name, side.
    Empty DataFrame if no history exists.
    """
    csvs = sorted(DRAFT_LOG_DIR.glob("draft_*.csv"))
    if not csvs:
        return pd.DataFrame()

    frames = []
    for path in csvs:
        try:
            df = pd.read_csv(path)
            if {"position", "team", "price", "player_name"}.issubset(df.columns):
                df["side"] = df["position"].apply(
                    lambda p: "pitching" if p == "P" else "batting"
                )
                year_str = path.stem.replace("draft_", "")
                df["draft_year"] = int(year_str) if year_str.isdigit() else 0
                frames.append(df)
        except Exception:
            continue

    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _fit_calibration(
    history: pd.DataFrame,
    model_df: pd.DataFrame,
) -> dict:
    """
    Fit linear calibration curves (per side) mapping model dollar_value
    to actual AYRL draft prices.

    Returns dict with keys 'batting' and 'pitching', each containing
    (slope, intercept) tuples. Falls back to (1.0, 0.0) if insufficient data.
    """
    model_df = model_df.copy()
    model_df["_name_lower"] = model_df["player_name"].str.lower().str.strip()
    history = history.copy()
    history["_name_lower"] = history["player_name"].str.lower().str.strip()

    merged = history.merge(
        model_df[["_name_lower", "side", "dollar_value"]],
        on=["_name_lower", "side"],
        how="inner",
    )

    # Only use players the model values above $0 (model-$0 players are
    # below replacement and their draft prices reflect factors the model
    # can't capture, like keeper league dynamics or name recognition).
    merged = merged[merged["dollar_value"] > 0]

    result = {}
    for side in ("batting", "pitching"):
        sub = merged[merged["side"] == side]
        if len(sub) >= 15:
            x = sub["dollar_value"].values
            y = sub["price"].values
            coeffs = np.polyfit(x, y, 1)
            result[side] = (float(coeffs[0]), float(coeffs[1]))
        else:
            result[side] = (1.0, 0.0)

    return result


def _add_forecast_values(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add 'forecast_value' column: what each player is likely to cost at the
    AYRL auction, calibrated from historical draft prices.

    The forecast uses a per-side linear calibration fitted on all available
    draft_YYYY.csv files matched against the current model values. If no
    historical data exists, forecast_value equals dollar_value.
    """
    history = _load_draft_history()

    if history.empty:
        df["forecast_value"] = df["dollar_value"].copy()
        return df

    calibration = _fit_calibration(history, df)

    forecasts = []
    for _, row in df.iterrows():
        side = row.get("side", "batting")
        slope, intercept = calibration.get(side, (1.0, 0.0))
        model_val = float(row.get("dollar_value", 0))

        if model_val <= 0:
            # Sub-replacement: forecast at $1 floor (min bid)
            forecasts.append(1.0)
        else:
            forecast = slope * model_val + intercept
            # Floor at $1, cap at budget
            forecasts.append(max(1.0, min(forecast, DRAFT_BUDGET_PER_TEAM)))

    df["forecast_value"] = forecasts
    return df


# ---------------------------------------------------------------------------
# Excel cheat sheet export
# ---------------------------------------------------------------------------

def export_cheat_sheet(
    df: pd.DataFrame,
    path: Optional[str | Path] = None,
    year: int = 2026,
) -> Path:
    """
    Export draft values to a formatted .xlsx file with Hitters and Pitchers sheets.

    Args:
        df: DataFrame from compute_draft_values()
        path: output file path (default: data/draft_log/cheat_sheet_{year}.xlsx)
        year: season year (for default filename)

    Returns:
        Path to the created file.
    """
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    if path is None:
        out_dir = BASE_DIR / "data" / "draft_log"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"cheat_sheet_{year}.xlsx"
    path = Path(path)

    hitters = df[df["side"] == "batting"].copy()
    pitchers = df[df["side"] == "pitching"].copy()

    # Column selections
    hit_cols = [
        "player_name", "consensus_grade", "position", "team",
        "dollar_value", "market_value", "forecast_value",
        "pa", "avg", "hr", "rbi", "r", "sb",
        "total_sgp", "injury_risk_label", "pa_confidence_tier",
    ]
    pit_cols = [
        "player_name", "consensus_grade", "position", "team",
        "dollar_value", "market_value", "forecast_value",
        "ip", "era", "whip", "w", "k", "sv",
        "total_sgp", "injury_risk_label", "pa_confidence_tier",
    ]

    hit_headers = [
        "Player", "Gr", "Pos", "Team", "$Value", "Mkt$", "$Forecast",
        "PA", "AVG", "HR", "RBI", "R", "SB",
        "SGP", "Injury", "Confidence",
    ]
    pit_headers = [
        "Player", "Gr", "Pos", "Team", "$Value", "Mkt$", "$Forecast",
        "IP", "ERA", "WHIP", "W", "K", "SV",
        "SGP", "Injury", "Confidence",
    ]

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        # Write hitters
        _write_sheet(
            writer, hitters, hit_cols, hit_headers,
            sheet_name="Hitters", title=f"AYRL {year} Draft - Hitters",
        )
        # Write pitchers
        _write_sheet(
            writer, pitchers, pit_cols, pit_headers,
            sheet_name="Pitchers", title=f"AYRL {year} Draft - Pitchers",
        )

    return path


def _write_sheet(
    writer: pd.ExcelWriter,
    df: pd.DataFrame,
    cols: list[str],
    headers: list[str],
    sheet_name: str,
    title: str,
) -> None:
    """Write a formatted sheet to the Excel workbook."""
    from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    # Prepare data
    available = [c for c in cols if c in df.columns]
    out = df[available].copy()
    out.columns = headers[:len(available)]

    # Reset index to get rank column
    out = out.reset_index(drop=True)
    out.index = out.index + 1
    out.insert(0, "Rk", out.index)

    out.to_excel(writer, sheet_name=sheet_name, index=False, startrow=1)

    ws = writer.sheets[sheet_name]

    # Title row
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(out.columns))
    title_cell = ws.cell(row=1, column=1, value=title)
    title_cell.font = Font(name="Helvetica", size=14, bold=True)
    title_cell.alignment = Alignment(horizontal="center")

    # Header formatting
    header_fill = PatternFill(start_color="1B3A5C", end_color="1B3A5C", fill_type="solid")
    header_font = Font(name="Helvetica", size=10, bold=True, color="FFFFFF")
    for col_idx in range(1, len(out.columns) + 1):
        cell = ws.cell(row=2, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    # Data formatting with alternating rows
    light_fill = PatternFill(start_color="F2F6FA", end_color="F2F6FA", fill_type="solid")
    data_font = Font(name="Helvetica", size=10)
    thin_border = Border(
        bottom=Side(style="thin", color="E0E0E0"),
    )

    for row_idx in range(3, ws.max_row + 1):
        for col_idx in range(1, len(out.columns) + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.font = data_font
            cell.border = thin_border
            if (row_idx - 3) % 2 == 1:
                cell.fill = light_fill

    # Column widths
    col_widths = {"Rk": 5, "Player": 22, "Gr": 4, "Pos": 7, "Team": 6, "$Value": 8, "$Forecast": 9}
    for col_idx, header in enumerate(out.columns, 1):
        width = col_widths.get(header, 9)
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    # Freeze header rows
    ws.freeze_panes = "A3"

    # Print settings
    ws.print_title_rows = "1:2"
    ws.sheet_properties.pageSetUpPr = ws.sheet_properties.pageSetUpPr or \
        type(ws.sheet_properties.pageSetUpPr)()
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("\n=== AYRL 2026 Draft Auction Values ===\n")

    df = compute_draft_values(year=2026)
    if df.empty:
        print("No projection data available. Import from Fangraphs first.")
    else:
        hitters = df[df["side"] == "batting"]
        pitchers = df[df["side"] == "pitching"]

        total_dollars = df["dollar_value"].sum()
        print(f"Total auction pool: ${total_dollars:.0f}  "
              f"(target: ${DRAFT_BUDGET_PER_TEAM * 12})")
        print(f"Hitters: {len(hitters)} valued, "
              f"Pitchers: {len(pitchers)} valued\n")

        print("Top 25 Hitters:")
        print(hitters[["player_name", "position", "team", "dollar_value",
                        "forecast_value",
                        "pa", "avg", "hr", "rbi", "r", "sb", "total_sgp"]]
              .head(25).to_string())

        print("\nTop 25 Pitchers:")
        print(pitchers[["player_name", "position", "team", "dollar_value",
                         "forecast_value",
                         "ip", "era", "whip", "w", "k", "sv", "total_sgp"]]
              .head(25).to_string())

        # Export cheat sheet
        out = export_cheat_sheet(df, year=2026)
        print(f"\nCheat sheet exported to: {out}")
