"""
sgp_engine.py — Standings Gain Points engine calibrated to AYRL.

Standings Gain Points (SGP) converts raw projected stats into estimated
standings points gained/lost in your specific league. A stolen base is
worth more in a league where SB totals are tight between teams than in
a league where everyone piles them up.

How it works:
  1. Load AYRL final standings from a prior season (manually entered or
     scraped from CBS — see standings_input below).
  2. For each of the 10 5x5 categories, calculate the average difference
     in that stat between adjacent standings positions.
  3. That "one-point gap" is the SGP denominator for the category.
  4. A player's projected contribution in a category divided by the
     denominator gives their SGP for that category.
  5. Sum across all 10 categories = total projected standings points.

This is fundamentally different from generic dollar-value systems because
it uses YOUR LEAGUE'S actual distribution, not a 12-team MLB average.

AYRL 5x5 categories:
  Batting:  AVG, HR, RBI, R, SB
  Pitching: ERA, WHIP, W, K, SV

Scoring note:
  ERA and WHIP are "lower is better" categories. SGP for those categories
  is negated so that a lower ERA always produces a positive SGP contribution.

Data input:
  - `data/league_history/standings_{year}.json` — manually entered or
    auto-populated from CBS standings page (see load_standings() below).
  - Falls back to league-average MLB estimates if no history is available yet.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

# Optional: per-year league config (n_teams, eligible teams, budget).
# Graceful fallback to module-level constants when not available.
try:
    from league_config import get_league_config as _get_league_config
    _HAS_LEAGUE_CONFIG = True
except ImportError:
    _HAS_LEAGUE_CONFIG = False
    _get_league_config = None  # type: ignore[assignment]

BASE_DIR      = Path(__file__).parent
HISTORY_DIR   = BASE_DIR / "data" / "league_history"
HISTORY_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# 5x5 category definitions
# ---------------------------------------------------------------------------

BATTING_CATS  = ["avg", "hr", "rbi", "r", "sb"]
PITCHING_CATS = ["era", "whip", "w", "k", "sv"]

# Categories where lower is better (contributes positively when low)
INVERSE_CATS  = {"era", "whip"}

# ---------------------------------------------------------------------------
# Fallback SGP denominators
# These are reasonable estimates for a competitive 12-team 5x5 roto league.
# They will be replaced by AYRL-calibrated values once you enter standings data.
# ---------------------------------------------------------------------------

_FALLBACK_SGP_DENOMINATORS: dict[str, float] = {
    # Batting
    "avg":  0.0025,   # ~2.5 points of AVG separates adjacent teams
    "hr":   8.0,      # ~8 HR separates adjacent teams
    "rbi":  14.0,     # ~14 RBI
    "r":    14.0,     # ~14 R
    "sb":   7.0,      # ~7 SB
    # Pitching
    "era":  0.15,     # ~0.15 ERA
    "whip": 0.025,    # ~0.025 WHIP
    "w":    3.0,      # ~3 wins
    "k":    35.0,     # ~35 strikeouts
    "sv":   5.0,      # ~5 saves
}

# Generic market SGP denominators for a standard competitive 12-team 5x5 roto league.
# These represent the "market" calibration used by most commercial tools and the
# broader fantasy baseball community (Patton SGP methodology, community consensus).
# They differ from AYRL's denominators in ways that reveal structural league-specific
# edges: where AYRL's competitive environment undervalues or overvalues a player
# relative to the generic market.
#
# Source: community-consensus 12-team mixed roto benchmarks (Patton 1989 updated
# through modern analyses; Schwartz/Benson et al. SGP calibrations).
# Counting stat denominators tend higher than AYRL's, reflecting deeper typical
# player pools; ERA/WHIP denominators larger than AYRL's tight pitching standings.
GENERIC_MARKET_DENOMINATORS: dict[str, float] = {
    # Batting — generic 12-team competitive mixed league
    "avg":  0.0025,  # 2.5 points AVG (similar to AYRL)
    "hr":   13.0,    # 13 HR per rank step (market pools larger than AYRL's)
    "rbi":  22.0,    # 22 RBI
    "r":    20.0,    # 20 R
    "sb":   11.0,    # 11 SB (speed more diluted in deeper-pool leagues)
    # Pitching — generic 12-team competitive mixed league
    "era":  0.15,    # 0.15 ERA (AYRL pitching standings are tighter than typical)
    "whip": 0.025,   # 0.025 WHIP (same — AYRL gap is only 0.018)
    "w":    3.0,     # 3 wins (similar to AYRL)
    "k":    40.0,    # 40 K
    "sv":   7.5,     # 7.5 saves
}

# ---------------------------------------------------------------------------
# Representative full-season team totals (AB, IP) for rate-stat weighting
# ---------------------------------------------------------------------------
# Canonical values live in league_config.py (TEAM_AB_FULL / TEAM_IP_FULL)
# with full provenance notes; these are last-resort fallbacks for when that
# import fails. AYRL standings history carries no team AB/IP, so the values
# are roster-arithmetic estimates, not league-calibrated.

_TEAM_AB_FULL_FALLBACK = 7000.0
_TEAM_IP_FULL_FALLBACK = 1290.0

# Approximate league AB/PA ratio, used only when a projection row is missing
# AB and the AVG marginal must fall back to PA (see compute_player_sgp).
_AB_PER_PA_FALLBACK = 0.90

# Cache so team totals are resolved once per process, not per SGP call.
_team_totals_cache: dict[str, float] = {}


def _get_team_totals() -> tuple[float, float]:
    """
    Return (team_ab_full, team_ip_full): representative full-season team
    AB and IP totals used to weight rate-stat marginals.

    Resolved from league_config (TEAM_AB_FULL / TEAM_IP_FULL) on first use
    and cached for the life of the process. A deadband rounds each value to
    the nearest 10 so tiny recalibrations don't churn every downstream SGP
    and unit value.
    """
    if _team_totals_cache:
        return _team_totals_cache["ab"], _team_totals_cache["ip"]

    ab, ip = _TEAM_AB_FULL_FALLBACK, _TEAM_IP_FULL_FALLBACK
    try:
        from league_config import TEAM_AB_FULL, TEAM_IP_FULL
        ab, ip = float(TEAM_AB_FULL), float(TEAM_IP_FULL)
    except ImportError:
        pass

    # Deadband: round to the nearest 10
    ab = round(ab / 10.0) * 10.0
    ip = round(ip / 10.0) * 10.0

    _team_totals_cache["ab"] = ab
    _team_totals_cache["ip"] = ip
    return ab, ip


# Map CBS Sports category abbreviations -> internal engine names
_CBS_CAT_MAP: dict[str, str] = {
    "BA": "avg", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb",
    "ERA": "era", "WHIP": "whip", "W": "w", "K": "k", "S": "sv",
}

# ---------------------------------------------------------------------------
# Standings data format
# ---------------------------------------------------------------------------
# Expected structure for data/league_history/standings_{year}.json:
#
# {
#   "year": 2024,
#   "teams": [
#     {
#       "team": "Trade Winds",
#       "rank": 1,
#       "batting": {"avg": 0.278, "hr": 215, "rbi": 820, "r": 830, "sb": 98},
#       "pitching": {"era": 3.52, "whip": 1.18, "w": 82, "k": 1340, "sv": 52}
#     },
#     ...
#   ]
# }
#
# Each team's category totals are the season-end accumulated values for
# each of the 10 categories. Sort by rank (1 = best overall).


def load_standings(year: int) -> Optional[dict]:
    """Load AYRL standings from JSON. Returns None if not found."""
    path = HISTORY_DIR / f"standings_{year}.json"
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def save_standings(year: int, data: dict) -> None:
    """Save AYRL standings data to JSON."""
    path = HISTORY_DIR / f"standings_{year}.json"
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
    print(f"[sgp] Standings saved: {path}")


def standings_template(year: int = 2024, n_teams: int = 12) -> dict:
    """
    Return an empty standings template you can fill in and save.
    Print it and paste your league's final standings into it.
    """
    return {
        "year": year,
        "teams": [
            {
                "team": f"Team {i+1}",
                "rank": i + 1,
                "batting":  {"avg": 0.0, "hr": 0, "rbi": 0, "r": 0, "sb": 0},
                "pitching": {"era": 0.0, "whip": 0.0, "w": 0, "k": 0, "sv": 0},
            }
            for i in range(n_teams)
        ],
    }


# ---------------------------------------------------------------------------
# SGP denominator calibration
# ---------------------------------------------------------------------------

# Denominator method (2026 audit, audit/2026/valuation T1_1-T1_3):
#   "sd_gap" (default): per category and season, the SD of team totals times
#     the expected gap between adjacent order statistics in a league of the
#     target size (E[range of n normals] / (n - 1); 0.296 SD for 12 teams),
#     averaged over seasons. Uses every team, not just the two extremes, and
#     corrects for 13- and 15-team seasons having smaller gaps.
#   "adjacent": the original mean adjacent-pair difference.
# DENOM_FIRST_YEAR drops 2021-22: the 2023 rule changes moved steals into a
# new regime (SD-based gap 6.4 before vs 11.0 after).
DENOM_METHOD: str = "sd_gap"
DENOM_FIRST_YEAR: int = 2023

# Expected range of n iid standard normals (the d2 control-chart constant).
_D2 = {8: 2.847, 9: 2.970, 10: 3.078, 11: 3.173, 12: 3.258, 13: 3.336,
       14: 3.407, 15: 3.472, 16: 3.532}


def _season_category_values(data: dict) -> dict[str, list[float]]:
    """{internal_cat: [team values]} from a CBS-format standings dict."""
    out: dict[str, list[float]] = {}
    for cbs_name, rows in (data.get("categories") or {}).items():
        internal = _CBS_CAT_MAP.get(cbs_name)
        if internal is None:
            continue
        vals = []
        for r in rows:
            v = r[1] if isinstance(r, (list, tuple)) else r.get("value")
            if v is not None:
                vals.append(float(v))
        out[internal] = vals
    return out


def calibrate_sgp_denominators_sd_gap(
    standings_years: list[int],
    target_teams: Optional[int] = None,
) -> dict[str, float]:
    """SD-based SGP denominators scaled to a `target_teams` league.

    For each season and category: SD(team totals, ddof=1) x d2(target)/(target-1).
    Seasons are averaged with equal weight. Categories with fewer than two
    seasons of data fall back to the adjacent-pair method's answer.
    """
    if target_teams is None:
        from league_config import get_league_config, current_year
        target_teams = get_league_config(current_year()).n_teams
    gap = _D2.get(target_teams, 3.258) / (target_teams - 1)
    per_cat: dict[str, list[float]] = {c: [] for c in BATTING_CATS + PITCHING_CATS}
    for year in standings_years:
        data = load_standings(year)
        if not data or "categories" not in data:
            continue
        for cat, vals in _season_category_values(data).items():
            if len(vals) >= 6:
                per_cat[cat].append(float(np.std(vals, ddof=1)) * gap)
    fallback = calibrate_sgp_denominators(standings_years)
    return {cat: (float(np.mean(v)) if len(v) >= 2 else fallback[cat])
            for cat, v in per_cat.items()}


def calibrate_sgp_denominators(standings_years: list[int]) -> dict[str, float]:
    """
    Compute SGP denominators from one or more years of AYRL standings data
    (the original "adjacent" method; see calibrate_sgp_denominators_sd_gap).

    For each category, the denominator is the average stat difference between
    adjacent standings positions (averaged across all adjacent pairs and all years).

    Supports two standings JSON formats:
      - New (scraped from CBS): has a "categories" dict with CBS-style keys
        (BA, HR, R, RBI, SB, ERA, WHIP, K, S, W), each a list of [team, value] pairs
        sorted best-first.
      - Old (manually entered): has a "teams" list with "batting"/"pitching" sub-dicts.

    Uses multi-year averaging where available; falls back to fallback values
    for any category with insufficient data.

    Args:
        standings_years: list of years to include (e.g., [2022, 2023, 2024])

    Returns:
        dict mapping category name -> SGP denominator
    """
    all_diffs: dict[str, list[float]] = {cat: [] for cat in BATTING_CATS + PITCHING_CATS}

    for year in standings_years:
        data = load_standings(year)
        if data is None:
            continue

        # --- New format: "categories" dict with CBS-style keys ---
        if "categories" in data:
            cats_data = data["categories"]
            for cbs_name, rows in cats_data.items():
                internal = _CBS_CAT_MAP.get(cbs_name)
                if internal is None:
                    continue
                # rows is a list of [team, value] or {"team":..,"value":..} dicts
                vals = []
                for r in rows:
                    v = r[1] if isinstance(r, (list, tuple)) else r.get("value")
                    if v is not None:
                        vals.append(float(v))
                # Already sorted best-first; compute adjacent differences
                for i in range(len(vals) - 1):
                    diff = abs(vals[i] - vals[i + 1])
                    if diff > 0:
                        all_diffs[internal].append(diff)
            continue

        # --- Old format: "teams" list with batting/pitching sub-dicts ---
        if "teams" not in data:
            continue
        teams = sorted(data["teams"], key=lambda t: t["rank"])
        n = len(teams)
        if n < 2:
            continue
        for i in range(n - 1):
            t1 = teams[i]
            t2 = teams[i + 1]
            for cat in BATTING_CATS:
                v1 = t1.get("batting", {}).get(cat)
                v2 = t2.get("batting", {}).get(cat)
                if v1 is not None and v2 is not None:
                    diff = abs(float(v1) - float(v2))
                    if diff > 0:
                        all_diffs[cat].append(diff)
            for cat in PITCHING_CATS:
                v1 = t1.get("pitching", {}).get(cat)
                v2 = t2.get("pitching", {}).get(cat)
                if v1 is not None and v2 is not None:
                    diff = abs(float(v1) - float(v2))
                    if diff > 0:
                        all_diffs[cat].append(diff)

    denominators: dict[str, float] = {}
    for cat in BATTING_CATS + PITCHING_CATS:
        diffs = all_diffs[cat]
        if len(diffs) >= 5:  # enough data to trust the calibration
            denominators[cat] = float(np.mean(diffs))
        else:
            denominators[cat] = _FALLBACK_SGP_DENOMINATORS[cat]
            if diffs:
                warnings.warn(
                    f"[sgp] Insufficient data for '{cat}' ({len(diffs)} pairs); "
                    "using fallback denominator. Add more standings years.",
                    stacklevel=2,
                )

    return denominators


def load_or_compute_denominators(
    years: Optional[list[int]] = None,
    cache: bool = True,
) -> dict[str, float]:
    """
    Load cached SGP denominators or compute them fresh from standings data.

    Cached at data/league_history/sgp_denominators.json.
    Call with cache=False to force recomputation.

    The cache file may be in one of two formats:
      - New (scraped): {"denominators": {"BA": ..., "HR": ...}, "source_years": [...]}
      - Old (calibrated): {"avg": ..., "hr": ...}
    Both are handled transparently.
    """
    cache_path = HISTORY_DIR / "sgp_denominators.json"

    if years is None:
        years = sorted(
            int(p.stem.split("_")[1]) for p in HISTORY_DIR.glob("standings_*.json")
            if p.stem.split("_")[1].isdigit()
            and int(p.stem.split("_")[1]) >= DENOM_FIRST_YEAR
        )
        # Fall back to every season if the post-rule-change window is empty.
        if not years:
            years = sorted(
                int(p.stem.split("_")[1]) for p in HISTORY_DIR.glob("standings_*.json")
                if p.stem.split("_")[1].isdigit()
            )

    # The cache is only valid for the method and seasons it was built from;
    # a new season of standings (or a method change) rebuilds it, so the
    # file can no longer go stale the way the 2021-25 cache did.
    if cache and cache_path.exists():
        with open(cache_path) as f:
            raw = json.load(f)
        if (raw.get("method") == DENOM_METHOD
                and raw.get("source_years") == list(years)
                and "denominators" in raw):
            sub = raw["denominators"]
            denoms = {}
            for name, val in sub.items():
                if val is None:
                    continue
                internal = name if name in (BATTING_CATS + PITCHING_CATS) else _CBS_CAT_MAP.get(name)
                if internal:
                    denoms[internal] = float(val)
            for cat in BATTING_CATS + PITCHING_CATS:
                if cat not in denoms:
                    denoms[cat] = _FALLBACK_SGP_DENOMINATORS[cat]
            return denoms

    if not years:
        warnings.warn(
            "[sgp] No AYRL standings data found. Using fallback SGP denominators. "
            "Enter standings data via standings_template() and save_standings() "
            "for AYRL-calibrated values.",
            stacklevel=2,
        )
        return _FALLBACK_SGP_DENOMINATORS.copy()

    if DENOM_METHOD == "sd_gap":
        denoms = calibrate_sgp_denominators_sd_gap(list(years))
        note = ("SD of team totals per season x expected adjacent gap for a "
                "12-team league (d2/(n-1)), averaged over seasons from "
                f"{DENOM_FIRST_YEAR} on. See sgp_engine.DENOM_METHOD.")
    else:
        denoms = calibrate_sgp_denominators(list(years))
        note = "Mean absolute stat diff between adjacent standings positions."

    if cache:
        with open(cache_path, "w") as f:
            json.dump({"denominators": {k: round(v, 5) for k, v in denoms.items()},
                       "source_years": list(years),
                       "method": DENOM_METHOD,
                       "notes": note}, f, indent=2)
        print(f"[sgp] SGP denominators saved: {cache_path}")

    return denoms


# ---------------------------------------------------------------------------
# Core SGP calculation
# ---------------------------------------------------------------------------

def compute_player_sgp(
    player_stats: dict,
    denominators: Optional[dict[str, float]] = None,
    side: str = "auto",
) -> dict[str, float]:
    """
    Compute SGP for a single player given their projected stats.

    Args:
        player_stats: dict with projected stat values (from projections.py)
        denominators: SGP denominators (from load_or_compute_denominators).
                      Loaded automatically if None.
        side: 'batting', 'pitching', or 'auto' (infers from available stats)

    Returns:
        dict with per-category SGP and a 'total_sgp' key.
    """
    if denominators is None:
        denominators = load_or_compute_denominators()

    # Normalize side aliases: 'bat'/'batting', 'pit'/'pitching'
    if side in ("bat", "batting"):
        side = "batting"
    elif side in ("pit", "pitching"):
        side = "pitching"
    else:
        # auto: infer from which category keys are present
        has_batting  = any(k in player_stats for k in ["hr", "rbi", "r", "sb", "avg"])
        has_pitching = any(k in player_stats for k in ["era", "whip", "w", "k", "sv"])
        if has_pitching and not has_batting:
            side = "pitching"
        else:
            side = "batting"

    cats = BATTING_CATS if side == "batting" else PITCHING_CATS
    sgp_vals: dict[str, float] = {}

    for cat in cats:
        raw = player_stats.get(cat)
        if raw is None or pd.isna(raw):
            sgp_vals[cat] = 0.0
            continue

        denom = denominators.get(cat, _FALLBACK_SGP_DENOMINATORS.get(cat, 1.0))
        if denom == 0:
            sgp_vals[cat] = 0.0
            continue

        val = float(raw)

        if cat == "avg":
            # AVG is a rate stat computed per AB, so the marginal team-BA
            # impact must be AB-weighted:
            #   (player_BA - league_BA) * AB / TEAM_AB_FULL
            # then divide by the BA denominator (a team-level BA shift).
            # Weighting by PA instead would overcredit walk-heavy hitters
            # (walks never touch the AVG numerator or denominator).
            # Fallback: if a row genuinely lacks AB, approximate it as
            # PA * _AB_PER_PA_FALLBACK (league-typical AB/PA) rather than
            # raw PA, to avoid reintroducing that bias.
            ab = float(player_stats.get("ab", 0) or 0)
            if ab <= 0:
                pa = float(player_stats.get("pa", 0) or 0)
                ab = pa * _AB_PER_PA_FALLBACK
            if ab <= 0:
                sgp_vals[cat] = 0.0
                continue
            league_ba = get_rate_baseline("avg")
            team_ab_full, _ = _get_team_totals()
            marginal = (val - league_ba) * ab / team_ab_full
            sgp_vals[cat] = round(marginal / denom, 3)

        elif cat in INVERSE_CATS:
            # ERA / WHIP: lower is better.
            # SGP = IP-weighted marginal improvement over league average, / denom.
            # TEAM_IP_FULL (league_config) is the representative full-season
            # team IP total. Weighting by IP prevents a 20-IP guy from looking
            # as valuable as a 200-IP ace just because his rate stat is
            # equally good.
            ip = float(player_stats.get("ip", 0) or 0)
            league_rate = get_rate_baseline(cat)
            _, team_ip_full = _get_team_totals()
            if ip > 0:
                marginal = (league_rate - val) * ip / team_ip_full
                sgp_vals[cat] = round(marginal / denom, 3)
            else:
                # No IP info: zero out rather than produce misleading number
                sgp_vals[cat] = 0.0

        else:
            # Counting stats (HR, R, RBI, SB, W, K, SV): raw value / denom
            sgp_vals[cat] = round(val / denom, 3)

    sgp_vals["total_sgp"] = round(sum(v for v in sgp_vals.values()), 3)
    sgp_vals["_side"] = side
    return sgp_vals


def compute_batting_sgp_delta(
    player_in: dict,
    player_out: dict,
    denominators: Optional[dict[str, float]] = None,
) -> dict[str, float]:
    """
    Compute the SGP delta for a roster swap: adding player_in and dropping player_out.

    Returns per-category delta and a 'total_sgp_delta' key.
    Positive values mean the move improves your standing.
    """
    if denominators is None:
        denominators = load_or_compute_denominators()

    sgp_in  = compute_player_sgp(player_in,  denominators, side="batting")
    sgp_out = compute_player_sgp(player_out, denominators, side="batting")

    delta: dict[str, float] = {}
    for cat in BATTING_CATS:
        delta[cat] = round(sgp_in.get(cat, 0.0) - sgp_out.get(cat, 0.0), 3)

    delta["total_sgp_delta"] = round(sum(delta[c] for c in BATTING_CATS), 3)
    delta["sgp_in"]  = sgp_in["total_sgp"]
    delta["sgp_out"] = sgp_out["total_sgp"]
    return delta


def compute_pitching_sgp_delta(
    player_in: dict,
    player_out: dict,
    denominators: Optional[dict[str, float]] = None,
) -> dict[str, float]:
    """
    Compute the SGP delta for a pitching roster swap.
    """
    if denominators is None:
        denominators = load_or_compute_denominators()

    sgp_in  = compute_player_sgp(player_in,  denominators, side="pitching")
    sgp_out = compute_player_sgp(player_out, denominators, side="pitching")

    delta: dict[str, float] = {}
    for cat in PITCHING_CATS:
        delta[cat] = round(sgp_in.get(cat, 0.0) - sgp_out.get(cat, 0.0), 3)

    delta["total_sgp_delta"] = round(sum(delta[c] for c in PITCHING_CATS), 3)
    delta["sgp_in"]  = sgp_in["total_sgp"]
    delta["sgp_out"] = sgp_out["total_sgp"]
    return delta


# ---------------------------------------------------------------------------
# Unit value conversion
# ---------------------------------------------------------------------------
# Converts total SGP into AYRL unit value.
#
# The logic: each season, 12 teams * 100 units = 1,200 total units are bid.
# The total SGP available in a 12-team 5x5 league is approximately
# (12 teams * 12 points per category * 10 categories) = 1,440 SGP
# distributed among all players.
#
# Replacement level: the worst starter at each position has SGP close to 0.
# Above-replacement SGP gets dollars; replacement-level players go for $1 minimum.
#
# This is the standard "SGP-to-dollar" conversion used in fantasy baseball.

# ---------------------------------------------------------------------------
# Module-level fallback constants
# ---------------------------------------------------------------------------
# These are used when no year is specified or league_config is unavailable.
# Prefer get_league_config(year) for year-specific calculations.
# See league_config.py for per-year values (n_teams changes year to year).
TOTAL_UNITS      = 1_200   # 12 teams * 100 units (fallback; use cfg.total_budget)
ROSTER_SPOTS     = 23      # approximate roster size per team in AYRL
N_TEAMS          = 12      # fallback; use get_league_config(year).n_teams
REPLACEMENT_SGP  = 0.0     # SGP of the worst starter worth drafting
MIN_UNIT_VALUE   = 1       # floor: every non-negative SGP player is worth >= 1 unit

# Budget split between batting and pitching pools.
# ~67% of bids go to hitters and ~33% to pitchers in most roto leagues.
# This keeps batters and pitchers on the same unit-value scale despite the
# SGP magnitude difference caused by IP-weighting of ERA/WHIP.
BAT_BUDGET_FRAC  = 0.67
PIT_BUDGET_FRAC  = 0.33

# Roster spot split (approximate; use cfg.bat_roster_spots / cfg.pit_roster_spots)
BAT_ROSTER_SPOTS = 14   # ~14 active hitter slots per team (C,1B,2B,3B,SS,CI,MI,5OF,DH,DH)
PIT_ROSTER_SPOTS = 9    # ~9 active pitcher slots per team

# ---------------------------------------------------------------------------
# League-average reference values for rate stats (AVG, ERA, WHIP)
#
# AVG, ERA, WHIP are not counting stats: a player's contribution depends
# on how they compare to the average player at that position. These values
# are computed dynamically from the top-N rostered-level projection pool
# (see _compute_rate_baselines) but sensible AYRL-calibrated defaults are
# provided here as fallbacks.
# ---------------------------------------------------------------------------

# Fallback constants (updated from 2021-2025 AYRL historical midpoints)
_FALLBACK_LEAGUE_AVG_BA   = 0.251   # PA-weighted avg among top 276 hitters
_FALLBACK_LEAGUE_AVG_ERA  = 3.90    # IP-weighted avg among top 120 pitchers
_FALLBACK_LEAGUE_AVG_WHIP = 1.225   # IP-weighted avg among top 120 pitchers

# Cache for dynamically computed baselines
_rate_baseline_cache: dict[str, float] = {}


def invalidate_rate_baseline_cache() -> None:
    """
    Clear the cached rate baselines so they are recomputed on next access.

    Call this after refreshing projection data (e.g., after importing new
    Fangraphs CSVs) to ensure ERA/WHIP/AVG rate baselines reflect the latest
    projections. Mirrors invalidate_bid_model_cache() in bid_model.py.
    """
    global _rate_baseline_cache
    _rate_baseline_cache = {}


def _compute_rate_baselines(
    batting_df: Optional[pd.DataFrame] = None,
    pitching_df: Optional[pd.DataFrame] = None,
    n_batters: Optional[int] = None,
    n_pitchers: Optional[int] = None,
) -> dict[str, float]:
    """
    Compute PA/IP-weighted league-average BA, ERA, WHIP from the top-N
    rostered-level players in the projection pool.

    Results are cached in _rate_baseline_cache after the first call.
    Pass batting_df / pitching_df to avoid redundant I/O.
    n_batters/n_pitchers default to cfg.bat_spots_total / cfg.pit_spots_total
    when league_config is available, else BAT_ROSTER_SPOTS * N_TEAMS /
    PIT_ROSTER_SPOTS * N_TEAMS.
    """
    global _rate_baseline_cache
    if _rate_baseline_cache:
        return _rate_baseline_cache

    # Resolve defaults from league config if available
    if n_batters is None or n_pitchers is None:
        if _HAS_LEAGUE_CONFIG and _get_league_config is not None:
            try:
                cfg = _get_league_config()
                if n_batters is None:
                    n_batters = cfg.bat_spots_total
                if n_pitchers is None:
                    n_pitchers = cfg.pit_spots_total
            except Exception:
                pass
        if n_batters is None:
            # Hitter slots only (ROSTER_SPOTS includes pitcher slots)
            n_batters = BAT_ROSTER_SPOTS * N_TEAMS
        if n_pitchers is None:
            n_pitchers = PIT_ROSTER_SPOTS * N_TEAMS

    try:
        if batting_df is None or pitching_df is None:
            from projections import get_blended_batting, get_blended_pitching
            if batting_df is None:
                batting_df = get_blended_batting()
            if pitching_df is None:
                pitching_df = get_blended_pitching()

        baselines: dict[str, float] = {}

        # BA: PA-weighted average among top-N batters by projected PA
        bat = batting_df[batting_df.get("pa", pd.Series(dtype=float)).fillna(0) >= 100] \
            if "pa" in batting_df.columns else batting_df
        if not bat.empty and "avg" in bat.columns and "pa" in bat.columns:
            top_bat = bat.nlargest(n_batters, "pa")
            total_pa = top_bat["pa"].sum()
            if total_pa > 0:
                baselines["avg"] = float((top_bat["avg"] * top_bat["pa"]).sum() / total_pa)

        # ERA / WHIP: IP-weighted average among top-N pitchers by projected IP
        pit = pitching_df[pitching_df.get("ip", pd.Series(dtype=float)).fillna(0) >= 20] \
            if "ip" in pitching_df.columns else pitching_df
        if not pit.empty and "ip" in pit.columns:
            top_pit = pit.nlargest(n_pitchers, "ip")
            total_ip = top_pit["ip"].sum()
            if total_ip > 0:
                if "era" in top_pit.columns:
                    baselines["era"] = float((top_pit["era"] * top_pit["ip"]).sum() / total_ip)
                if "whip" in top_pit.columns:
                    baselines["whip"] = float((top_pit["whip"] * top_pit["ip"]).sum() / total_ip)

        _rate_baseline_cache = baselines
        return baselines

    except Exception:
        return {}


def get_rate_baseline(stat: str) -> float:
    """Return the league-average reference for a rate stat (avg, era, whip)."""
    baselines = _compute_rate_baselines()
    defaults = {
        "avg":  _FALLBACK_LEAGUE_AVG_BA,
        "era":  _FALLBACK_LEAGUE_AVG_ERA,
        "whip": _FALLBACK_LEAGUE_AVG_WHIP,
    }
    return baselines.get(stat, defaults.get(stat, 0.0))


def sgp_to_units(
    total_sgp: float,
    all_player_sgp: list[float],
    budget_units: int = TOTAL_UNITS,
    n_roster_spots: int = ROSTER_SPOTS * N_TEAMS,
) -> float:
    """
    Convert a player's total SGP into an AYRL unit value.

    Uses the standard "pool of dollars distributed proportionally above replacement"
    methodology.

    Args:
        total_sgp:       the player's blended total SGP
        all_player_sgp:  list of SGP for all projected players (to find replacement level)
        budget_units:    total units available across all teams (default 1200)
        n_roster_spots:  total roster spots across all teams

    Returns:
        Estimated unit value (float, floored at 1 for positive-SGP players).
    """
    if not all_player_sgp:
        return MIN_UNIT_VALUE

    # Replacement level: the (n_roster_spots+1)th best player
    sorted_sgp = sorted(all_player_sgp, reverse=True)
    replacement_idx = min(n_roster_spots, len(sorted_sgp) - 1)
    replacement_level = sorted_sgp[replacement_idx]

    above_replacement = total_sgp - replacement_level
    if above_replacement <= 0:
        return 0.0  # below replacement = $0 bid value

    # Total above-replacement SGP in the draft pool
    pool_sgp = sum(max(0.0, s - replacement_level) for s in all_player_sgp)
    if pool_sgp == 0:
        return MIN_UNIT_VALUE

    # Allocate budget proportionally
    raw_value = (above_replacement / pool_sgp) * budget_units
    return max(MIN_UNIT_VALUE, round(raw_value, 1))


def compute_all_unit_values(
    batting_df: pd.DataFrame,
    pitching_df: pd.DataFrame,
    denominators: Optional[dict[str, float]] = None,
    year: Optional[int] = None,
) -> pd.DataFrame:
    """
    Compute SGP and unit values for all players in the projection DataFrames.

    Args:
        batting_df:   blended batting projections (from projections.py)
        pitching_df:  blended pitching projections
        denominators: SGP denominators (loaded automatically if None)
        year:         season year used to look up league config (n_teams,
                      eligible MLB teams, budget split). When provided,
                      players on excluded MLB teams are removed from the
                      replacement-level pool before unit values are computed.
                      When None, falls back to module-level constants.

    Returns a combined DataFrame with columns:
      player_name, player_id, side, total_sgp, unit_value,
      + per-category SGP columns
    """
    if denominators is None:
        denominators = load_or_compute_denominators()

    # Resolve league config for n_teams, eligible teams, and budget
    cfg = None
    if year is not None and _HAS_LEAGUE_CONFIG and _get_league_config is not None:
        try:
            cfg = _get_league_config(year)
        except Exception:
            pass

    # Filter projection pools to eligible MLB teams only.
    # This ensures replacement level reflects the actual AYRL player universe.
    # Individual player lookups (already-rostered ineligible-team players) still
    # work because they bypass this function and call compute_player_sgp directly.
    if cfg is not None and cfg.eligible_mlb_teams:
        team_col_bat = next(
            (c for c in batting_df.columns if c.lower() == "team"), None
        )
        if team_col_bat:
            batting_df = batting_df[
                batting_df[team_col_bat].isin(cfg.eligible_mlb_teams)
            ]
        team_col_pit = next(
            (c for c in pitching_df.columns if c.lower() == "team"), None
        )
        if team_col_pit:
            pitching_df = pitching_df[
                pitching_df[team_col_pit].isin(cfg.eligible_mlb_teams)
            ]

    rows = []

    for _, row in batting_df.iterrows():
        sgp = compute_player_sgp(row.to_dict(), denominators, side="batting")
        rows.append({
            "player_name": row.get("player_name"),
            "player_id":   row.get("player_id"),
            "side":        "batting",
            "total_sgp":   sgp["total_sgp"],
            **{f"sgp_{c}": sgp.get(c, 0.0) for c in BATTING_CATS},
        })

    for _, row in pitching_df.iterrows():
        sgp = compute_player_sgp(row.to_dict(), denominators, side="pitching")
        rows.append({
            "player_name": row.get("player_name"),
            "player_id":   row.get("player_id"),
            "side":        "pitching",
            "total_sgp":   sgp["total_sgp"],
            **{f"sgp_{c}": sgp.get(c, 0.0) for c in PITCHING_CATS},
        })

    df = pd.DataFrame(rows)

    # Resolve per-year budget and roster spots from config, or fall back to
    # module-level constants.
    if cfg is not None:
        bat_budget = cfg.bat_budget
        pit_budget = cfg.pit_budget
        bat_spots  = cfg.bat_spots_total
        pit_spots  = cfg.pit_spots_total
    else:
        # Fallback: module-level constants (12-team defaults)
        bat_budget = int(round(TOTAL_UNITS * BAT_BUDGET_FRAC))
        pit_budget = int(round(TOTAL_UNITS * PIT_BUDGET_FRAC))
        bat_spots  = BAT_ROSTER_SPOTS * N_TEAMS
        pit_spots  = PIT_ROSTER_SPOTS * N_TEAMS

    # Compute unit values with separate batting / pitching pools.
    #
    # Batters and pitchers sit on very different SGP scales: counting stats
    # accumulate linearly (HR / denom), while ERA and WHIP are IP-weighted
    # marginals that are inherently much smaller in magnitude. A unified pool
    # would let batters crowd out all the pitchers. Instead we allocate a fixed
    # fraction of the total budget to each side, then run independent
    # replacement-level calculations within each pool.
    bat_mask = df["side"] == "batting"
    pit_mask = df["side"] == "pitching"

    bat_sgp_list = df.loc[bat_mask, "total_sgp"].dropna().tolist()
    pit_sgp_list = df.loc[pit_mask, "total_sgp"].dropna().tolist()

    df["unit_value"] = 0.0
    df.loc[bat_mask, "unit_value"] = df.loc[bat_mask, "total_sgp"].apply(
        lambda s: sgp_to_units(s, bat_sgp_list, budget_units=bat_budget, n_roster_spots=bat_spots)
        if pd.notna(s) else 0.0
    )
    df.loc[pit_mask, "unit_value"] = df.loc[pit_mask, "total_sgp"].apply(
        lambda s: sgp_to_units(s, pit_sgp_list, budget_units=pit_budget, n_roster_spots=pit_spots)
        if pd.notna(s) else 0.0
    )

    return df.sort_values("unit_value", ascending=False).reset_index(drop=True)


# ---------------------------------------------------------------------------
# CLI — diagnostic
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from projections import get_blended_batting, get_blended_pitching

    print("\n=== Trade Winds SGP Engine Diagnostic ===\n")

    denoms = load_or_compute_denominators()
    print("SGP denominators (per-category one-point gap):")
    for cat, val in denoms.items():
        print(f"  {cat:6s}: {val}")

    batting  = get_blended_batting()
    pitching = get_blended_pitching()

    if not batting.empty and not pitching.empty:
        print(f"\nComputing unit values for {len(batting)} batters, {len(pitching)} pitchers...")
        values = compute_all_unit_values(batting, pitching, denoms)
        print(f"\nTop 20 by unit value:\n")
        print(
            values[["player_name", "side", "total_sgp", "unit_value"]]
            .head(20)
            .to_string(index=False)
        )
    else:
        print("\nNo projection data loaded. Import CSVs from Fangraphs first.")
        print("\nTo enter AYRL standings and calibrate SGP denominators:")
        print("  template = standings_template(2024)")
        print("  # ... fill in your league's final standings ...")
        print("  save_standings(2024, template)")
        print("  denoms = load_or_compute_denominators(years=[2024], cache=False)")
