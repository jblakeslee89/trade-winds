"""
faab_forecast.py — Market FAAB bid forecast for AYRL.

The headline number and range come from the clearing-price quantile
model (clearing_price.py), which models the distribution of actual AYRL
winning bids 2021-2026 directly:

    projected_bid   = clearing p50 (median clearing price)
    bid_range_low   = clearing p25
    bid_range_high  = clearing p90

Live NFBC AWB market data, when available for the player, is blended
into the headline (70% market / 30% model) because it is an actual
observed clearing price in a comparable market.

The historical comps table is DISPLAYED CONTEXT ONLY ("similar past
adds went for N units"); it no longer moves the forecast numbers.  For
elite call-ups the comps are the only honest view of the extreme tail
(Skenes 90, Griffin 85): the trained features cannot identify hype
weeks, so those weeks show up as low-confidence forecasts with loud
comps rather than as a hand-tuned multiplier.

Public API:
    forecast = faab_forecast(player_name, ...)
    -> FAABForecast(projected_bid, bid_range_low/high, confidence,
                    clearing_p25/p50/p90, engine, comps, ...)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional
from league_config import current_year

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
    # Clearing-price model outputs (new; additive, do not remove fields above)
    clearing_p25: float = 0.0
    clearing_p50: float = 0.0
    clearing_p90: float = 0.0
    engine: str = ""            # "quantile_gbm" | "heuristic"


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
      1. The clearing-price quantile model (clearing_price.py), trained
         on ~1,200 actual AYRL winning bids 2021-2026 — this produces
         the headline p50 and the p25-p90 range.
      2. Live NFBC AWB market data when available (70/30 blend into the
         headline; the range shifts with it).
      3. Historical comps, shown for context only.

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
        try:
            from bid_history import week_of_season
            week = week_of_season(today.month, today.day, year=today.year)
        except Exception:
            week = max(1, min(26, (month - 3) * 4 + today.day // 7))

    # --- Display-only component scores (kept for UI continuity) ---
    demand = _adp_demand_score(nfbc_adp)
    value = _unit_value_score(unit_value)

    # --- Clearing-price distribution: the headline number and range ---
    from bid_history import _position_tier as _pos_tier
    from clearing_price import predict_clearing_price
    clearing = predict_clearing_price(
        nfbc_adp      = nfbc_adp,
        position_tier = _pos_tier(position),
        is_closer     = int(bool(is_closer)),
        week          = week,
    )
    p25, p50, p90 = clearing["p25"], clearing["p50"], clearing["p90"]
    engine = clearing["engine"]

    # --- Live NFBC AWB market blend ---
    # An actual NFBC clearing price for this player is the strongest
    # available signal; blend it into the headline (70% market / 30%
    # model) and shift the whole range by the same ratio so the p25/p90
    # bracket still holds.
    nfbc_market = _lookup_nfbc_market(player_name)
    nfbc_source = None
    if nfbc_market is not None:
        nfbc_ayrl_eq = getattr(nfbc_market, "ayrl_equivalent", None) or 0.0
        if nfbc_ayrl_eq > 0 and p50 > 0:
            nfbc_source = nfbc_market
            blended_p50 = 0.70 * nfbc_ayrl_eq + 0.30 * p50
            ratio = blended_p50 / p50
            p25, p50, p90 = (
                max(1.0, min(AYRL_BUDGET, v * ratio)) for v in (p25, p50, p90)
            )

    # Monotonicity guard after any blending
    p25, p50, p90 = sorted((p25, p50, p90))

    projected_bid = int(round(p50))
    bid_low  = max(1, int(math.floor(p25)))
    bid_high = min(AYRL_BUDGET, max(projected_bid, int(math.ceil(p90))))

    # --- Confidence ---
    has_adp = nfbc_adp is not None and nfbc_adp > 0
    has_uv = unit_value > 0
    unmodeled_hype = is_call_up and has_adp and nfbc_adp < 250
    if nfbc_source is not None:
        confidence = "High"          # actual market clearing price observed
    elif engine != "quantile_gbm" or unmodeled_hype:
        # Heuristic engine, or an elite call-up: history (Skenes 90,
        # Griffin 85) shows hype weeks blow past the modeled p90, and
        # the training data carries no call-up label to condition on.
        confidence = "Low"
    elif has_adp or has_uv:
        confidence = "Moderate"
    else:
        confidence = "Low"

    # --- Find comparable historical adds (displayed context ONLY) ---
    comps = _find_comps(nfbc_adp, unit_value, is_call_up, position)

    # --- Build reasoning ---
    reasons = []
    if nfbc_source is not None:
        awb_pct = getattr(nfbc_source, "nfbc_awb_pct", None) or 0
        reasons.append(
            f"NFBC AWB {awb_pct:.1f}% of budget (week {getattr(nfbc_source, 'week', '?')})"
        )
    reasons.append(
        f"clearing-price model ({engine}, n={clearing['n_train']}): "
        f"p25 {p25:.0f} / p50 {p50:.0f} / p90 {p90:.0f}"
    )
    if has_adp:
        reasons.append(f"NFBC ADP {nfbc_adp:.0f} (from 1,400+ drafts)")
    if has_uv:
        reasons.append(f"unit value {unit_value:.1f}")
    if unmodeled_hype:
        reasons.append(
            "elite call-up: league history shows hype auctions clear far "
            "above the modeled p90 (see comps); treat the range as a floor"
        )
    if is_closer:
        reasons.append("closer role (SV scarcity)")
    if comps:
        comp_str = ", ".join(f"{c.player} ({c.units_bid}u)" for c in comps[:3])
        reasons.append(f"similar past adds: {comp_str}")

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
        clearing_p25=round(p25, 1),
        clearing_p50=round(p50, 1),
        clearing_p90=round(p90, 1),
        engine=engine,
    )


def _find_comps(
    nfbc_adp: Optional[float],
    unit_value: float,
    is_call_up: bool,
    position: str,
) -> list[WaiverComp]:
    """Find the 3 most comparable historical AYRL adds.

    The comps table only contains elite adds (12-90 units), so it is
    meaningful context only for high-demand players: call-ups, or
    players with an ADP inside the ~300 draft-relevant range.  For
    ordinary streamers/scrubs, showing Skenes-90u as a "comp" is
    misleading, so return no comps.
    """
    if not is_call_up and (nfbc_adp is None or nfbc_adp >= 300):
        return []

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
    year: int = current_year(),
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
