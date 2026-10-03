"""
move_value.py -- In-season move value and FAAB pricing (2026 audit rework).

What changed and why (audit/2026/decisions, audit/2026/economics,
audit/2026/decisions/swap_rule):

  * Swap value blends the rest-of-season projection with the player's
    current pace. On 145 league swaps in 2026, projection-only verdicts got
    the direction of a swap right 48% of the time (Spearman 0.06 with the
    realized result); a 50/50 projection/pace blend reached Spearman 0.26
    (0.39 before June). Projections still rank pickups better on their own,
    so the pace weight grows with the player's sample and tops out at 0.5.

  * A FAAB unit is priced in SGP, and its price falls through the season.
    Realized 2026 return per unit, above a free pickup: 0.17 SGP with 18+
    weeks left, about 0.05 in June and July, about 0 from August. The old
    draft-style unit value (1 unit ~ 0.8 SGP of full-season value) was about
    10x too generous and ignored the calendar. The max bid for a player is
    his rest-of-season SGP above the best free alternative divided by that
    price, capped at the units on hand.

  * The bid display is a reference table of past winning bids (median,
    p75, p90 and comparable adds). No model beat "the typical winning bid
    is 2 to 3 units" on any test year, and none saw the big bids coming.

  * Closer roles move projected saves directly: listed closers averaged 11
    saves after July 4 2026, first-in-line relievers 1.9, second-in-line 1.0.

Public API:
  season_weeks_left(year, today)            -> float
  sgp_per_unit(year, today)                 -> float (lambda)
  pace_weight(side, sample)                 -> float in [0, PACE_WEIGHT_MAX]
  ytd_line(name, side, year)                -> dict or None
  pace_ros_line(ytd, year, today)           -> dict
  blend_sgp(ros_line, pace_line, w, side, denoms) -> {cat: sgp, "total_sgp": x}
  apply_closer_role(line, role, remaining)  -> dict
  max_bid(excess_sgp, lam, units_left)      -> int
  bid_reference(position, month, year)      -> dict
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from statistics import median
from typing import Optional

import numpy as np
import pandas as pd

from league_config import current_year, season_dates, season_fraction_elapsed

BASE_DIR = Path(__file__).parent
ACTUALS_DIR = BASE_DIR / "data" / "actuals"

# ---------------------------------------------------------------------------
# Constants (refit each October from audit/<year>/economics and decisions)
# ---------------------------------------------------------------------------

# SGP bought per FAAB unit, by weeks of season left. 2026: 0.166 per unit with
# 18+ weeks left (90% CI 0.093-0.253), -0.006 with fewer (CI -0.038-0.026);
# by month 0.14-0.18 through May, about 0.05 across June-July, 0.00 in August.
LAMBDA_SCHEDULE: list[tuple[float, float]] = [   # (min weeks left, SGP per unit)
    (18.0, 0.15),
    (8.0, 0.05),
    (0.0, 0.0),
]

# Pace blend: weight on current pace = PACE_WEIGHT_MAX * min(1, sample / full).
PACE_WEIGHT_MAX = 0.5
PACE_FULL_SAMPLE = {"batting": 100.0, "pitching": 30.0}   # PA, IP

# Expected full-season saves by Closer Monkey role (2026, Jul 4 on, scaled
# from 45% of a season left: closer 11.0, first in line 1.9, second 1.0).
ROLE_SAVES_FULL_SEASON = {"Closer": 24.0, "1st in Line": 4.2, "2nd in Line": 2.2}

_BAT_COUNT = ("pa", "ab", "h", "hr", "r", "rbi", "sb")
_PIT_COUNT = ("ip", "w", "k", "sv", "er", "h_allowed", "bb")


# ---------------------------------------------------------------------------
# Calendar and unit price
# ---------------------------------------------------------------------------

def season_weeks_left(year: Optional[int] = None, today: Optional[date] = None) -> float:
    year = year or current_year()
    today = today or date.today()
    start, end = season_dates(year)
    if today < start:
        return (end - start).days / 7.0
    return max(0.0, (end - today).days / 7.0)


def sgp_per_unit(year: Optional[int] = None, today: Optional[date] = None) -> float:
    """What one FAAB unit buys right now, in SGP above a free pickup."""
    wl = season_weeks_left(year, today)
    for min_weeks, lam in LAMBDA_SCHEDULE:
        if wl >= min_weeks:
            return lam
    return 0.0


def in_season(year: Optional[int] = None, today: Optional[date] = None) -> bool:
    year = year or current_year()
    today = today or date.today()
    start, end = season_dates(year)
    return start <= today <= end


# ---------------------------------------------------------------------------
# Current pace
# ---------------------------------------------------------------------------

def _ip_from_fg(v) -> float:
    """Fangraphs innings use .1/.2 for thirds."""
    v = float(v or 0)
    whole = int(v)
    return whole + round((v - whole) * 10) / 3.0


_actuals_cache: dict[tuple[int, str], dict] = {}


def _actuals_index(year: int, side: str) -> dict:
    key = (year, side)
    if key in _actuals_cache:
        return _actuals_cache[key]
    from projections import _normalize_input_name
    fname = ACTUALS_DIR / f"{'batting' if side == 'batting' else 'pitching'}_{year}.csv"
    idx: dict = {}
    try:
        cols = (["PlayerName", "PA", "AB", "H", "HR", "R", "RBI", "SB"] if side == "batting"
                else ["PlayerName", "IP", "W", "SO", "SV", "ER", "H", "BB"])
        df = pd.read_csv(fname, usecols=lambda c: c in cols)
        for _, r in df.iterrows():
            n = _normalize_input_name(str(r.get("PlayerName", "")))
            if not n:
                continue
            if side == "batting":
                idx[n] = {"pa": float(r.PA or 0), "ab": float(r.AB or 0), "h": float(r.H or 0),
                          "hr": float(r.HR or 0), "r": float(r.R or 0), "rbi": float(r.RBI or 0),
                          "sb": float(r.SB or 0)}
            else:
                idx[n] = {"ip": _ip_from_fg(r.IP), "w": float(r.W or 0), "k": float(r.SO or 0),
                          "sv": float(r.SV or 0), "er": float(r.ER or 0),
                          "h_allowed": float(r.H or 0), "bb": float(r.BB or 0)}
    except Exception:
        idx = {}
    _actuals_cache[key] = idx
    return idx


def ytd_line(name: str, side: str, year: Optional[int] = None) -> Optional[dict]:
    """Season-to-date counting line from data/actuals, or None if absent."""
    from projections import _normalize_input_name
    year = year or current_year()
    return _actuals_index(year, side).get(_normalize_input_name(name))


def pace_ros_line(ytd: Optional[dict], side: str, year: Optional[int] = None,
                  today: Optional[date] = None) -> dict:
    """Season-to-date stats carried forward at the same pace for the rest of
    the season (volume included, so a benched or injured player paces low)."""
    keys = _BAT_COUNT if side == "batting" else _PIT_COUNT
    if not ytd:
        return {k: 0.0 for k in keys} | _rates({}, side)
    elapsed = season_fraction_elapsed(year, today)
    if elapsed <= 0:
        return {k: 0.0 for k in keys} | _rates({}, side)
    f = (1.0 - elapsed) / elapsed
    line = {k: float(ytd.get(k, 0.0)) * f for k in keys}
    return line | _rates(line, side)


def _rates(line: dict, side: str) -> dict:
    if side == "batting":
        ab = line.get("ab", 0.0)
        return {"avg": (line.get("h", 0.0) / ab) if ab else 0.0}
    ip = line.get("ip", 0.0)
    if not ip:
        return {"era": 0.0, "whip": 0.0}
    return {"era": 9.0 * line.get("er", 0.0) / ip,
            "whip": (line.get("h_allowed", 0.0) + line.get("bb", 0.0)) / ip}


def pace_weight(side: str, sample: float) -> float:
    full = PACE_FULL_SAMPLE.get(side, 100.0)
    return PACE_WEIGHT_MAX * float(np.clip((sample or 0.0) / full, 0.0, 1.0))


def blend_sgp(ros_line: dict, pace_line: Optional[dict], w: float, side: str,
              denoms: dict) -> dict:
    """Per-category SGP of the projection, blended with pace SGP at weight w."""
    from sgp_engine import BATTING_CATS, PITCHING_CATS, compute_player_sgp
    cats = BATTING_CATS if side == "batting" else PITCHING_CATS
    ros = compute_player_sgp(ros_line, denoms, side=side)
    if pace_line is None or w <= 0:
        out = {c: float(ros.get(c, 0.0)) for c in cats}
    else:
        pace = compute_player_sgp(pace_line, denoms, side=side)
        out = {c: (1 - w) * float(ros.get(c, 0.0)) + w * float(pace.get(c, 0.0)) for c in cats}
    out["total_sgp"] = sum(out[c] for c in cats)
    return out


# ---------------------------------------------------------------------------
# Closer roles
# ---------------------------------------------------------------------------

def apply_closer_role(line: dict, role: str, remaining_frac: float,
                      committee: bool = False) -> dict:
    """Pull projected saves toward what the role has delivered.

    Listed closers move halfway toward the role average when projected below
    it (halved again in a committee); handcuffs get at least the small
    expected inheritance. Other relievers are unchanged.
    """
    expect = ROLE_SAVES_FULL_SEASON.get(role)
    if expect is None or "sv" not in line:
        return line
    target = expect * max(0.0, min(1.0, remaining_frac))
    sv = float(line.get("sv") or 0.0)
    out = dict(line)
    if role == "Closer":
        if committee:
            target *= 0.5
        if sv < target:
            out["sv"] = sv + 0.5 * (target - sv)
    else:
        out["sv"] = max(sv, target)
    return out


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------

def max_bid(excess_sgp: float, lam: float, units_left: Optional[int]) -> int:
    """Largest bid worth making: excess SGP over the free alternative / lambda.

    When units have no remaining value (lambda 0), any positive edge
    justifies spending; the cap is the units on hand.
    """
    cap = int(units_left) if units_left is not None else 100
    if excess_sgp <= 0:
        return 0
    if lam <= 0:
        return cap
    return int(max(0, min(cap, np.floor(excess_sgp / lam))))


# ---------------------------------------------------------------------------
# Bid reference (replaces the bid models in the display)
# ---------------------------------------------------------------------------

def bid_reference(position: str = "", month: Optional[int] = None,
                  year: Optional[int] = None, n_comps: int = 5) -> dict:
    """Past AYRL winning bids for context: league-wide and same-slot.

    Returns {"n", "free_share", "median", "p75", "p90", "slot", "slot_n",
    "slot_median", "slot_p90", "comps": [(player, units, season, month)]}.
    Uses adds in the same month +/- 1 across all seasons on disk; the bid
    distribution is over paid adds, free_share is the share won at 0.
    """
    from bid_history import _position_tier, load_raw_transactions
    month = month or date.today().month
    tier = _position_tier(position)
    rows = []
    for tx in load_raw_transactions():
        try:
            m = int(str(tx.get("date_dt", ""))[5:7])
        except ValueError:
            continue
        for p in tx.get("players", []):
            if p.get("action_type") != "Add" or p.get("units_bid") is None:
                continue
            rows.append((p.get("player_name", ""), int(p["units_bid"]), tx.get("year"),
                         m, _position_tier(p.get("position", ""))))
    near = [r for r in rows if abs(r[3] - month) <= 1] or rows
    free_share = (sum(1 for r in near if r[1] == 0) / len(near)) if near else 0.0
    near = [r for r in near if r[1] > 0]          # paid adds describe the market
    bids = sorted(r[1] for r in near)
    slot = [r for r in near if r[4] == tier]
    slot_bids = sorted(r[1] for r in slot)

    def q(xs, p):
        return float(np.percentile(xs, p)) if xs else 0.0

    comps = sorted(slot, key=lambda r: (-r[1], -(r[2] or 0)))[:n_comps]
    return {
        "n": len(bids), "free_share": round(free_share, 2),
        "median": float(median(bids)) if bids else 0.0,
        "p75": q(bids, 75), "p90": q(bids, 90),
        "slot": tier, "slot_n": len(slot_bids),
        "slot_median": float(median(slot_bids)) if slot_bids else 0.0,
        "slot_p90": q(slot_bids, 90),
        "comps": [(r[0], r[1], r[2], r[3]) for r in comps],
    }
