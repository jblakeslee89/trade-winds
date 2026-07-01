"""
faab_forecast.py — Market-calibrated FAAB bid forecast for AYRL.

Uses public market signals (NFBC ADP, projection-based unit values) and
AYRL historical bid patterns to project what a player will command on
the AYRL waiver wire.

The key insight: NFBC ADP reveals consensus demand from 1,400+ high-
stakes drafters.  A player whose ADP is well inside the draft range but
who is available on waivers (prospect call-up, post-injury return, etc.)
will draw aggressive FAAB bids proportional to the gap between their
perceived talent (ADP) and their availability.

Public API:
    forecast = faab_forecast(player_name, ...)
    -> FAABForecast(projected_bid, confidence, comps, ...)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).parent

# AYRL uses a 100-unit FAAB budget per team.
AYRL_BUDGET = 100

# NFBC uses $1,000 FAAB per team in the Online Championship.
NFBC_BUDGET = 1000

# ---------------------------------------------------------------------------
# Historical AYRL waiver comps (from 2025 transactions).
# Top prospect / impact adds and what they actually went for.
# Used to anchor the model and provide context to the user.
# ---------------------------------------------------------------------------

@dataclass
class WaiverComp:
    """A historical comparable waiver acquisition."""
    player: str
    year: int
    units_bid: int
    context: str  # why they were added (prospect call-up, injury return, etc.)
    nfbc_adp: Optional[float] = None


# Curated comps from 2024-2025 AYRL transactions (top bids).
_HISTORICAL_COMPS: list[WaiverComp] = [
    # 2024 AYRL
    WaiverComp("Paul Skenes", 2024, 90, "elite prospect call-up (SP), #1 overall pick"),
    WaiverComp("Jackson Holliday", 2024, 50, "top prospect call-up (IF), #1 overall prospect"),
    WaiverComp("Jack Flaherty", 2024, 67, "injury return, elite arm"),
    WaiverComp("Jordan Montgomery", 2024, 51, "elite arm, delayed signing"),
    WaiverComp("Rece Hinds", 2024, 36, "power prospect call-up (IF/OF)"),
    WaiverComp("Erick Fedde", 2024, 35, "breakout starter"),
    WaiverComp("Brooks Lee", 2024, 23, "top prospect call-up (SS)"),
    WaiverComp("Kumar Rocker", 2024, 12, "pitching prospect call-up"),
    # 2025 AYRL
    WaiverComp("JP Sears", 2025, 56, "breakout starter, early-season add"),
    WaiverComp("Roman Anthony", 2025, 41, "top prospect call-up (OF)"),
    WaiverComp("Chase Burns", 2025, 40, "top prospect call-up (SP)"),
    WaiverComp("Blake Snell", 2025, 37, "elite arm, delayed signing"),
    WaiverComp("Jacob Misiorowski", 2025, 33, "high-upside pitching prospect"),
    WaiverComp("Noelvi Marte", 2025, 31, "top prospect call-up (IF)"),
    WaiverComp("Chandler Simpson", 2025, 27, "speed specialist call-up"),
    WaiverComp("Connelly Early", 2025, 26, "pitching prospect call-up"),
    WaiverComp("Parker Messick", 2025, 26, "pitching prospect call-up"),
    WaiverComp("Brandon Woodruff", 2025, 25, "injury return, elite arm"),
    WaiverComp("Marcelo Mayer", 2025, 24, "top prospect call-up (SS)"),
    WaiverComp("Samuel Basallo", 2025, 23, "top prospect call-up (C)"),
    WaiverComp("Jordan Lawlar", 2025, 20, "top prospect call-up (SS)"),
    WaiverComp("Coby Mayo", 2025, 17, "top prospect call-up (3B)"),
    # 2026 AYRL
    WaiverComp("Konnor Griffin", 2026, 85,
               "#1 overall prospect call-up (SS), 9 of 12 teams bid, "
               "2nd place bid $67, median bid $40",
               nfbc_adp=188.26),
]


# ---------------------------------------------------------------------------
# ADP-based demand curve
# ---------------------------------------------------------------------------

def _adp_demand_score(nfbc_adp: Optional[float], n_teams: int = 12) -> float:
    """
    Convert NFBC ADP to a 0-1 demand score.

    In a 12-team, 23-roster league (276 total picks), a player with ADP
    well inside the draft range who is on waivers represents enormous
    pent-up demand. The curve is steeper for ADP < 200 (drafted in most
    formats) and flattens for ADP > 400 (widely available).

    Returns:
        0.0 = no demand signal, 1.0 = maximum demand
    """
    if nfbc_adp is None or nfbc_adp <= 0:
        return 0.0

    roster_spots = n_teams * 23  # 276 in AYRL

    if nfbc_adp <= roster_spots * 0.5:
        # ADP in first half of draft: very high demand (0.85-1.0)
        return 1.0 - 0.15 * (nfbc_adp / (roster_spots * 0.5))
    elif nfbc_adp <= roster_spots:
        # ADP in second half of draft: high demand (0.5-0.85)
        frac = (nfbc_adp - roster_spots * 0.5) / (roster_spots * 0.5)
        return 0.85 - 0.35 * frac
    elif nfbc_adp <= roster_spots * 2:
        # ADP just outside draft range: moderate demand (0.15-0.5)
        frac = (nfbc_adp - roster_spots) / roster_spots
        return 0.5 - 0.35 * frac
    else:
        # ADP far outside: low demand (0-0.15)
        frac = min(1.0, (nfbc_adp - roster_spots * 2) / roster_spots)
        return 0.15 * (1.0 - frac)


def _unit_value_score(unit_value: float) -> float:
    """
    Convert AYRL unit value to a 0-1 value score.

    The unit value scale in AYRL runs roughly 0-15, with elite players
    at 12-15 and solid starters at 4-8.
    """
    if unit_value <= 0:
        return 0.0
    # Sigmoid-ish mapping: UV of 8 -> ~0.5, UV of 15 -> ~0.9
    return min(1.0, 1.0 - math.exp(-unit_value / 8.0))


# ---------------------------------------------------------------------------
# Timing multiplier: bids escalate as the season progresses
# ---------------------------------------------------------------------------

def _timing_multiplier(month: int, week: int) -> float:
    """
    Season timing affects bid aggressiveness.

    Early season (April): managers are patient, bids moderate.
    Mid-season (June-July): contenders get aggressive.
    Late season (Aug-Sept): desperation bids if in contention.

    Returns a multiplier around 1.0 (0.8 to 1.4).
    """
    if month <= 4:
        return 0.9   # early patience
    elif month <= 6:
        return 1.0   # baseline
    elif month <= 7:
        return 1.15  # trade deadline urgency
    elif month <= 8:
        return 1.25  # stretch run
    else:
        return 1.1   # September (less urgent, expanded rosters)


# ---------------------------------------------------------------------------
# Prospect hype multiplier
# ---------------------------------------------------------------------------

def _prospect_hype_multiplier(
    nfbc_adp: Optional[float],
    is_call_up: bool = False,
) -> float:
    """
    Prospect call-ups command a premium over their raw value.

    The hype premium is largest for consensus top prospects (low ADP)
    making their debut. AYRL history shows these go for 20-55 units.

    Returns a multiplier (1.0 to 1.5).
    """
    if not is_call_up:
        return 1.0

    if nfbc_adp is None:
        return 1.15  # generic call-up bump

    if nfbc_adp < 150:
        return 1.5   # elite prospect (top 150 ADP while still in minors)
    elif nfbc_adp < 200:
        # 2026 calibration: Griffin (ADP 188) went for 85 units.
        # The old 1.35x multiplier produced 36; actual was 85.
        # ADP 150-200 prospects available on restricted-pool FAAB
        # trigger league-wide bidding wars (9/12 teams bid on Griffin).
        return 1.45  # strong prospect, auction-heat zone
    elif nfbc_adp < 250:
        return 1.35  # strong prospect
    elif nfbc_adp < 400:
        return 1.2   # mid-tier prospect
    else:
        return 1.1   # fringe prospect


# ---------------------------------------------------------------------------
# Core forecast
# ---------------------------------------------------------------------------

@dataclass
class FAABForecast:
    """Result of a FAAB bid forecast."""
    player_name: str
    projected_bid: int          # units (1-100 scale, AYRL)
    bid_range_low: int          # conservative estimate
    bid_range_high: int         # aggressive estimate
    confidence: str             # "High", "Moderate", "Low"
    pct_of_budget: float        # projected_bid as % of 100-unit budget
    nfbc_adp: Optional[float]
    unit_value: float
    demand_score: float         # 0-1 ADP-based demand
    value_score: float          # 0-1 unit-value-based
    comps: list[WaiverComp] = field(default_factory=list)
    reasoning: str = ""


def faab_forecast(
    player_name: str,
    unit_value: float = 0.0,
    nfbc_adp: Optional[float] = None,
    position: str = "",
    is_call_up: bool = False,
    is_closer: bool = False,
    month: Optional[int] = None,
    week: Optional[int] = None,
) -> FAABForecast:
    """
    Project an AYRL FAAB bid for a player based on market signals.

    Combines:
      1. NFBC ADP demand curve (how valued is this player across 1,400+
         competitive drafts?)
      2. Projection-based unit value (what is the player actually worth
         in AYRL's roto categories?)
      3. Timing and hype multipliers (call-ups, closers, season phase)
      4. AYRL historical calibration (what did similar players go for?)

    Args:
        player_name:  player's name
        unit_value:   AYRL unit value from SGP engine
        nfbc_adp:     NFBC ADP (lower = more demand)
        position:     position string (e.g. "SS", "SP", "RP")
        is_call_up:   True if this is a prospect promotion
        is_closer:    True if player has closer role
        month:        current month (1-12)
        week:         week of season (1-26)

    Returns:
        FAABForecast with projected bid, range, comps, and reasoning.
    """
    today = date.today()
    if month is None:
        month = today.month
    if week is None:
        # Approximate week: (month - 3) * 4 + day/7
        week = max(1, min(26, (month - 3) * 4 + today.day // 7))

    # --- Check for live NFBC AWB data first ---
    # If this player has an actual NFBC clearing price, use the budget
    # percentage directly (most reliable signal available).
    nfbc_market = _lookup_nfbc_market(player_name)

    # --- Component scores ---
    demand = _adp_demand_score(nfbc_adp)
    value = _unit_value_score(unit_value)
    timing = _timing_multiplier(month, week)
    hype = _prospect_hype_multiplier(nfbc_adp, is_call_up)

    # Closer premium: closers in AYRL are scarce (SV is a thin category)
    closer_mult = 1.25 if is_closer else 1.0

    # --- Combine into a raw bid score ---
    # Weighted blend: ADP demand is the strongest signal (competitive
    # leagues react to the same information), unit value anchors to
    # actual production.
    raw_score = (0.55 * demand + 0.45 * value)

    # Apply multipliers
    adjusted_score = raw_score * timing * hype * closer_mult

    # --- Map score to AYRL units via Platt-calibrated sigmoid ---
    # Fit against 187 matched 2025 AYRL adds with NFBC ADP.
    #
    # We use a log-space Platt sigmoid: the raw model outputs a score
    # in [0, 1], and we map it through a sigmoid in log-bid space,
    # then exponentiate.  This handles the extreme right skew in AYRL
    # bids (median 3, max 56).
    #
    # Parameters fit via scipy.optimize.curve_fit on 2025 data:
    #   log(bid) = L_log / (1 + exp(-(a * score + b)))
    #   a = 3.05, b = -1.08, L_log = 2.39
    #
    # This gives the calibrated baseline bid (what a player with this
    # demand score actually went for historically).  The sigmoid MAE
    # on 2025 data is 4.6 units vs. 19.5 for the old linear mapping.
    #
    # IMPORTANT LIMITATION: Among high-demand players (score > 0.5),
    # ADP explains almost none of the bid variance (Spearman r = 0.04,
    # p = 0.81).  The biggest bids are driven by league-specific factors
    # (roster needs, budget positions, hype timing) that ADP cannot
    # capture.  The range reflects this irreducible uncertainty.
    _PLATT_A = 3.05
    _PLATT_B = -1.08
    _PLATT_L = 2.39  # log-space ceiling

    log_bid = _PLATT_L / (1.0 + math.exp(-(_PLATT_A * adjusted_score + _PLATT_B)))
    projected_units = math.exp(log_bid)

    # Floor at 1, cap at budget
    projected_units = max(1.0, min(AYRL_BUDGET, projected_units))

    # --- NFBC market data override ---
    # If we have an actual NFBC clearing price, blend it with the model.
    # The NFBC AWB (as % of budget) transfers directly to AYRL's 100-unit
    # scale because both leagues react to the same public information.
    nfbc_source = None
    if nfbc_market is not None:
        nfbc_ayrl_eq = nfbc_market.ayrl_equivalent or 0.0
        if nfbc_ayrl_eq > 0:
            nfbc_source = nfbc_market
            # Blend: 70% NFBC market, 30% model (model still useful for
            # AYRL-specific factors like roster depth and budget positions)
            projected_units = 0.70 * nfbc_ayrl_eq + 0.30 * projected_units
            projected_units = max(1.0, min(AYRL_BUDGET, projected_units))

    # --- Confidence and range ---
    # The range comes from empirical residual variance in 2025 AYRL
    # bids, stratified by demand tier.
    #
    # High-demand tier (score > 0.5): ADP has near-zero predictive
    # power for bid magnitude, so the range must be wide.  The actual
    # bids for players with demand > 0.5 ranged from 1 to 56 units
    # (mean 12.1, std 12.1, CV ~ 1.0).
    #
    # Low-demand tier (score <= 0.5): tighter clustering around small
    # bids (mean 4.8, std 4.4, CV ~ 0.9).
    #
    # We report the range honestly: for high-demand adds, the range
    # spans the historical comp distribution rather than a narrow band.
    has_adp = nfbc_adp is not None and nfbc_adp > 0
    has_uv = unit_value > 0

    if nfbc_source is not None:
        confidence_signal = "market"  # strongest signal
    elif has_adp and has_uv:
        confidence_signal = "both"
    elif has_adp or has_uv:
        confidence_signal = "one"
    else:
        confidence_signal = "none"

    if nfbc_source is not None:
        # NFBC market data available: tighter range around the market price
        # The CV across NFBC-to-AYRL transfer is ~0.38 (from 2025 calibration)
        cv = 0.38
        bid_low = max(1, round(projected_units * (1 - cv)))
        bid_high = min(AYRL_BUDGET, round(projected_units * (1 + cv)))
        confidence = "High"
    elif adjusted_score > 0.5:
        # High-demand: the sigmoid baseline underestimates because it's
        # fit to the full population (mostly 1-5 unit bids).  For these
        # players, the comp distribution is more informative.
        comps_list = _find_comps(nfbc_adp, unit_value, is_call_up, position)
        if comps_list:
            comp_bids = sorted([c.units_bid for c in comps_list])
            # Point estimate: median comp, floored by sigmoid baseline
            comp_median = comp_bids[len(comp_bids) // 2]
            projected_units = max(projected_units, float(comp_median))
            bid_low = max(1, min(comp_bids) - 5)
            # 2026 lesson: Griffin cleared at 85 with 9/12 teams bidding.
            # For elite prospects (ADP < 200, call-up), the ceiling is
            # effectively the budget. Widen range to reflect auction dynamics.
            if is_call_up and nfbc_adp is not None and nfbc_adp < 200:
                bid_high = min(AYRL_BUDGET, max(comp_bids) + 5)
            else:
                bid_high = min(AYRL_BUDGET, max(comp_bids) + 10)
        else:
            bid_low = max(1, round(projected_units * 0.5))
            bid_high = min(AYRL_BUDGET, round(projected_units * 2.5))
        confidence = "Moderate" if confidence_signal == "both" else "Low"
    else:
        # Low-demand: tighter range from empirical CV
        cv = 0.6 if confidence_signal == "both" else 0.8
        bid_low = max(1, round(projected_units * (1 - cv)))
        bid_high = min(AYRL_BUDGET, round(projected_units * (1 + cv)))
        confidence = "Moderate" if confidence_signal != "none" else "Low"

    projected_bid = round(projected_units)

    # --- Find comparable historical adds ---
    comps = _find_comps(nfbc_adp, unit_value, is_call_up, position)

    # --- Build reasoning ---
    reasons = []
    if nfbc_source is not None:
        awb_pct = nfbc_source.nfbc_awb_pct or 0
        reasons.append(
            f"NFBC AWB {awb_pct:.1f}% of budget (week {nfbc_source.week})"
        )
    if has_adp:
        reasons.append(f"NFBC ADP {nfbc_adp:.0f} (from 1,400+ drafts)")
    if has_uv:
        reasons.append(f"unit value {unit_value:.1f}")
    if is_call_up:
        reasons.append("prospect call-up premium")
    if is_closer:
        reasons.append("closer scarcity premium")
    if timing != 1.0:
        direction = "early-season patience" if timing < 1.0 else "mid/late-season urgency"
        reasons.append(direction)
    if comps:
        comp_str = ", ".join(f"{c.player} ({c.units_bid}u)" for c in comps[:3])
        reasons.append(f"comps: {comp_str}")

    reasoning = "; ".join(reasons)

    return FAABForecast(
        player_name=player_name,
        projected_bid=projected_bid,
        bid_range_low=bid_low,
        bid_range_high=bid_high,
        confidence=confidence,
        pct_of_budget=round(projected_bid / AYRL_BUDGET * 100, 1),
        nfbc_adp=nfbc_adp,
        unit_value=unit_value,
        demand_score=round(demand, 3),
        value_score=round(value, 3),
        comps=comps,
        reasoning=reasoning,
    )


def _find_comps(
    nfbc_adp: Optional[float],
    unit_value: float,
    is_call_up: bool,
    position: str,
) -> list[WaiverComp]:
    """Find the 3 most comparable historical AYRL adds."""
    scored: list[tuple[float, WaiverComp]] = []

    for comp in _HISTORICAL_COMPS:
        score = 0.0
        # Prefer same type (call-up vs not)
        if is_call_up and "call-up" in comp.context:
            score += 2.0
        elif is_call_up and "prospect" in comp.context:
            score += 1.5

        # Prefer similar bid range (proxy for similar demand level)
        if nfbc_adp is not None and comp.nfbc_adp is not None:
            adp_diff = abs(nfbc_adp - comp.nfbc_adp)
            score += max(0, 3.0 - adp_diff / 100.0)

        # Position similarity
        pos_upper = position.upper()
        if pos_upper in ("SS", "2B", "3B") and "IF" in comp.context:
            score += 1.0
        elif pos_upper in ("OF",) and "OF" in comp.context:
            score += 1.0
        elif pos_upper in ("SP", "P") and ("SP" in comp.context or "starter" in comp.context or "pitching" in comp.context or "arm" in comp.context):
            score += 1.0

        scored.append((score, comp))

    scored.sort(key=lambda x: -x[0])
    return [comp for _, comp in scored[:3]]


# ---------------------------------------------------------------------------
# Convenience: forecast from player name using live data
# ---------------------------------------------------------------------------

def forecast_player(
    player_name: str,
    year: int = 2026,
    is_call_up: bool = False,
    is_closer: bool = False,
) -> FAABForecast:
    """
    Full-pipeline forecast: look up projections, NFBC ADP, unit value,
    and produce a FAAB bid forecast.
    """
    import pandas as pd
    from projections import get_player_projection, _normalize_input_name
    from sgp_engine import (
        compute_all_unit_values,
        compute_player_sgp,
        load_or_compute_denominators,
    )
    from projections import get_blended_batting, get_blended_pitching

    # Get projection
    proj = get_player_projection(player_name) or {}
    position = proj.get("position", "")

    # Get unit value
    denoms = load_or_compute_denominators()
    bat_df = get_blended_batting()
    pit_df = get_blended_pitching()
    all_uv = compute_all_unit_values(bat_df, pit_df, denoms, year=year)

    uv_lookup = {}
    for _, row in all_uv.iterrows():
        nm = _normalize_input_name(str(row.get("player_name", "")))
        uv_lookup[nm] = row.get("unit_value", 0.0)

    norm_name = _normalize_input_name(
        proj.get("player_name", player_name) if proj else player_name
    )
    unit_value = uv_lookup.get(norm_name, 0.0)

    # Get NFBC ADP
    nfbc_adp = _lookup_nfbc_adp(player_name)

    return faab_forecast(
        player_name=proj.get("player_name", player_name),
        unit_value=unit_value,
        nfbc_adp=nfbc_adp,
        position=position,
        is_call_up=is_call_up,
        is_closer=is_closer,
    )


def _lookup_nfbc_market(player_name: str) -> Optional[object]:
    """Look up NFBC AWB market data for a player via faab_scraper."""
    try:
        from faab_scraper import load_market_data
        return load_market_data(player_name)
    except ImportError:
        return None
    except Exception:
        return None


def _lookup_nfbc_adp(player_name: str) -> Optional[float]:
    """Look up a player's NFBC ADP from the most recent cached file."""
    import glob
    nfbc_dir = BASE_DIR / "data" / "nfbc_adp"
    files = sorted(glob.glob(str(nfbc_dir / "nfbc_adp_*.csv")), reverse=True)
    if not files:
        return None

    import csv
    with open(files[0]) as f:
        reader = csv.DictReader(f)
        target = player_name.lower().strip()
        for row in reader:
            if row.get("player", "").lower().strip() == target:
                try:
                    return float(row["adp"])
                except (ValueError, KeyError):
                    return None
    return None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        name = " ".join(sys.argv[1:])
        is_callup = "--callup" in sys.argv
        if is_callup:
            name = name.replace("--callup", "").strip()
        result = forecast_player(name, is_call_up=is_callup)
    else:
        # Default: Konnor Griffin
        result = forecast_player("Konnor Griffin", is_call_up=True)

    print(f"\n{'='*60}")
    print(f"FAAB Forecast: {result.player_name}")
    print(f"{'='*60}")
    print(f"Projected bid:   {result.projected_bid} units ({result.pct_of_budget}% of budget)")
    print(f"Bid range:       {result.bid_range_low}-{result.bid_range_high} units")
    print(f"Confidence:      {result.confidence}")
    print(f"")
    print(f"NFBC ADP:        {result.nfbc_adp or 'N/A'}")
    print(f"Unit value:      {result.unit_value:.1f}")
    print(f"Demand score:    {result.demand_score}")
    print(f"Value score:     {result.value_score}")
    print(f"")
    print(f"Reasoning:       {result.reasoning}")
    if result.comps:
        print(f"\nComparables:")
        for c in result.comps:
            print(f"  {c.player:25s}  {c.units_bid:2d} units  ({c.context})")
    print()
