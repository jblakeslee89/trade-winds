"""
move_value.py -- In-season move value and FAAB pricing (2026 audit rework).

What changed and why (audit/2026/decisions, audit/2026/economics,
audit/2026/decisions/swap_rule):

  * Swap value blends the rest-of-season projection with the player's
    current pace; the pace weight grows with the player's sample and tops
    out at 0.75. On 781 league swaps from 2021 to 2026 (audit/2026/
    six_season), a projection alone got the direction of a swap right 51%
    of the time (rank correlation 0.04 with the result), a blend capped at
    0.5 got 55% and 0.12, and one capped at 0.75 got 57% and 0.15. None of
    them beats the base rate: 56% of swaps came out ahead whatever the tool
    said. A positive reading from the 0.75 blend was right 64% of the time
    and a negative one 54%, so the evaluator reports a negative swap as
    "Not confirmed" and never as a loss. The 2026-only figures first quoted
    here (61%, 72%, 46%) came from 119 swaps and an older scoring; see
    audit/2026/decisions/swap_rule/backtest.py for those.

  * A FAAB unit is priced in SGP, and its price falls through the season:
    0.15 with 18+ weeks left, sliding to a floor of 0.02, so the max bid
    changes a little each day and stays finite. Across 1,296 paid adds from
    2021 to 2026 the average early unit bought 0.065 SGP above a free
    pickup, well under 0.15. The 0.15 is kept because it is about what a
    unit bought in a small early bid (1 to 4 units: 0.22), and because lowering
    it alone would raise every early max bid, which the record argues
    against. Bid size mattered more than the calendar: bids of 1 to 4 units
    returned 0.14 SGP per unit and bids of 5 or more 0.023, at any point in
    the season. The evaluator shows that record beside the price. The old
    draft-style unit value (1 unit ~ 0.8 SGP of full-season value) was about
    10x too generous and ignored the calendar. The max bid for a player is
    his rest-of-season SGP above the best free alternative divided by that
    price, capped at the units on hand. Before June the edge estimate
    itself is weak (for 2026 paid adds before June 1 it had no relationship
    with what the player produced), so the evaluator leads with the record
    of past winning bids until then.

  * The bid display is a reference table of past winning bids (median,
    p75, p90 and comparable adds). No model beat "the typical winning bid
    is 2 to 3 units" on any test year, and none saw the big bids coming.

  * Closer roles move projected saves directly: listed closers averaged 11
    saves after July 4 2026, first-in-line relievers 1.9, second-in-line 1.0.

Public API:
  season_weeks_left(year, today)            -> float
  sgp_per_unit(year, today)                 -> float (lambda)
  early_season(year, today)                 -> bool (edge estimates are weak)
  pace_weight(side, sample)                 -> float in [0, PACE_WEIGHT_MAX]
  ytd_line(name, side, year)                -> dict or None
  ytd_asof(year, side)                      -> date the YTD file runs to
  ytd_age_days(year, side, today)           -> days since the YTD file was fetched
  pace_ros_line(ytd, side, year, today, asof) -> dict
  blend_sgp(ros_line, pace_line, w, side, denoms) -> {cat: sgp, "total_sgp": x}
  apply_closer_role(line, role, remaining)  -> dict
  max_bid(excess_sgp, lam, units_left)      -> int
  bid_reference(position, month, year)      -> dict
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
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

# SGP bought per FAAB unit, by weeks of season left. 2026 alone: 0.166 per
# unit with 18+ weeks left (90% CI 0.093-0.253), -0.006 with fewer (CI
# -0.038-0.026). Six seasons (audit/2026/six_season, 1,296 paid adds): 0.065
# with 18+ weeks left (0.025-0.114), 0.059 at 12 to 18, 0.018 at 6 to 12,
# 0.029 under 6. Half of the 2026 early figure traced to one comparison group
# of four pitchers.
#
# The first anchor stays at 0.15 on purpose. The max bid is the edge divided
# by this price, so 0.065 would raise every early max bid 2.3 times, and
# larger early bids have returned little (0.024 per unit for bids of 5 or
# more, against 0.22 for bids of 1 to 4). Read 0.15 as what a unit buys in a
# small early bid. Lower it only together with a shrink of the early edge
# estimate. Six seasons fit the later anchors at 0.031 and 0.019, inside the
# intervals of the values below.
#
# The schedule is a set of anchor points joined by straight lines. Until
# November 2026 it was three steps (0.15 with 18+ weeks left, 0.05 with 8 to
# 18, 0 after), which priced the same 0.6 SGP edge at 4 units on May 22, 11
# on May 24 and the whole balance from August 2. The anchors keep the October
# levels at the middle of each step; the floor keeps the max bid finite. The
# floor sits just under the upper end of the late-season interval (0.026).
LAMBDA_SCHEDULE: list[tuple[float, float]] = [   # (weeks left, SGP per unit)
    (18.0, 0.15),
    (13.0, 0.05),
    (4.0, 0.02),
]
LAMBDA_FLOOR = 0.02

# With this many weeks left or more, the tool's estimate of a pickup's edge is
# too weak to lead with: across 110 paid adds before June 1 2026 it had a 0.03
# correlation with what the player produced (0.52 for adds from June 1 on).
EARLY_SEASON_WEEKS = 17.0

# How the swap verdict did on 683 scored league swaps from 2021 to 2026, with
# the pace cap below (audit/2026/six_season: key_numbers.json,
# three_figures_by_season_pace_075). Quoted beside the verdict so a reading is
# taken for what it is worth. Refit when PACE_WEIGHT_MAX changes.
SWAP_RECORD_SPAN = "2021 to 2026"
SWAP_BASE_RATE = 0.56          # share of swaps where the added player was better (0.53-0.59)
SWAP_GAIN_HIT_RATE = 0.64      # a positive reading (+0.3 SGP or more) was right (0.59-0.69)
SWAP_NEGATIVE_HIT_RATE = 0.54  # a negative reading (-0.3 or less) was right (0.47-0.60)

# What a FAAB unit returned by size of bid, 2021 to 2026, in SGP above a free
# pickup (audit/2026/six_season, faab_small_vs_large). Bids of 5 or more held
# 77% of all units spent and bought no more extra production per player
# (0.30 SGP against 0.29); only bids of 20 or more bought clearly better
# players, at about 35 units each.
SMALL_BID_MAX = 4
SMALL_BID_RETURN = 0.14        # per unit, bids of 1 to 4 (0.07-0.23)
LARGE_BID_RETURN = 0.023       # per unit, bids of 5 or more (0.006-0.042)

# Pace blend: weight on current pace = PACE_WEIGHT_MAX * min(1, sample / full).
# Raised from 0.5 to 0.75 in November 2026. On 781 swaps from six seasons,
# 0.75 beat 0.5 by 0.030 in rank correlation (90% CI 0.007-0.052) and 2 points
# on direction, and the one check with the tool's own 2026 projections peaked
# at 0.75 (0.27 against 0.20). Ranking single pickups is unchanged (0.231
# against 0.234). Fitting chose 1.0 every time, but the earlier seasons were
# scored with a projection frozen at Opening Day, which credits pace with
# what Steamer's daily file already knows; 0.3 was clearly worse than 0.5.
PACE_WEIGHT_MAX = 0.75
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
    """What one FAAB unit buys right now, in SGP above a free pickup.

    Straight-line interpolation between the LAMBDA_SCHEDULE anchors: flat at
    the first anchor's value before it, flat at LAMBDA_FLOOR after the last.
    """
    wl = season_weeks_left(year, today)
    pts = sorted(LAMBDA_SCHEDULE, reverse=True)          # most weeks left first
    if wl >= pts[0][0]:
        return max(LAMBDA_FLOOR, pts[0][1])
    for (w_hi, lam_hi), (w_lo, lam_lo) in zip(pts, pts[1:]):
        if wl >= w_lo:
            t = (wl - w_lo) / (w_hi - w_lo)
            return max(LAMBDA_FLOOR, lam_lo + t * (lam_hi - lam_lo))
    return max(LAMBDA_FLOOR, pts[-1][1])


def early_season(year: Optional[int] = None, today: Optional[date] = None) -> bool:
    """True while the season is young enough that the tool's estimate of a
    pickup's edge should not lead (roughly through the end of May)."""
    year = year or current_year()
    today = today or date.today()
    start, _end = season_dates(year)
    return today >= start and season_weeks_left(year, today) >= EARLY_SEASON_WEEKS


def in_season(year: Optional[int] = None, today: Optional[date] = None) -> bool:
    year = year or current_year()
    today = today or date.today()
    start, end = season_dates(year)
    return start <= today <= end


# ---------------------------------------------------------------------------
# Current pace
# ---------------------------------------------------------------------------

def _ip_from_fg(v) -> float:
    """Innings as true decimals, whichever way the file wrote them.

    Fangraphs prints thirds as .1 and .2; data_fetcher converts those to
    .333 and .667 before it saves. Either form is accepted here. (Until
    November 2026 this assumed .1/.2 and read the saved 79.667 as 81.33.)
    """
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        return 0.0
    if v != v:                                           # NaN
        return 0.0
    whole = int(v)
    frac = v - whole
    if 0.05 < frac < 0.15 or 0.30 < frac < 0.37:
        return whole + 1.0 / 3.0
    if 0.15 <= frac < 0.25 or 0.63 < frac < 0.70:
        return whole + 2.0 / 3.0
    return float(whole) if frac < 0.05 else v


def _num(v) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if v != v else v


# (year, side) -> (file modification time, index, date the stats run to)
_actuals_cache: dict[tuple[int, str], tuple[float, dict, Optional[date]]] = {}


def _actuals_path(year: int, side: str) -> Path:
    return ACTUALS_DIR / f"{'batting' if side == 'batting' else 'pitching'}_{year}.csv"


def _refresh_actuals(year: int, side: str) -> None:
    """In season, bring the year-to-date file up to date with every player in
    it (no PA or IP minimum). Out of season the file on disk is left alone.
    A failed download keeps the old file; ytd_age_days reports how old it is.
    """
    if not in_season(year):
        return
    try:
        import data_fetcher as _df
        if getattr(_df, "ACTUALS_DIR", None) != ACTUALS_DIR:
            return                                       # paths redirected (tests)
        if side == "batting":
            _df.fetch_fangraphs_batting_actuals(year=year, min_pa=0)
        else:
            _df.fetch_fangraphs_pitching_actuals(year=year, min_ip=0)
    except Exception:
        pass


def _file_asof(path: Path, year: int) -> Optional[date]:
    """Last day covered by the stats file: the day before it was fetched,
    kept inside the season window."""
    fetched: Optional[datetime] = None
    try:
        head = pd.read_csv(path, nrows=1)
        if "_fetched_at" in head.columns and len(head):
            fetched = datetime.fromisoformat(str(head["_fetched_at"].iloc[0]))
    except Exception:
        fetched = None
    if fetched is None:
        try:
            fetched = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            return None
    start, end = season_dates(year)
    return min(max(fetched.date() - timedelta(days=1), start), end)


def _actuals_index(year: int, side: str) -> dict:
    """{normalized name: season-to-date counting line}, reloaded whenever the
    file on disk changes (the dashboard stays open for days)."""
    key = (year, side)
    _refresh_actuals(year, side)
    fname = _actuals_path(year, side)
    try:
        mtime = fname.stat().st_mtime
    except OSError:
        _actuals_cache.pop(key, None)
        return {}
    cached = _actuals_cache.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    from projections import _normalize_input_name
    idx: dict = {}
    try:
        cols = (["PlayerName", "Name", "PA", "AB", "H", "HR", "R", "RBI", "SB"] if side == "batting"
                else ["PlayerName", "Name", "IP", "W", "SO", "SV", "ER", "H", "BB"])
        df = pd.read_csv(fname, usecols=lambda c: c in cols)
        name_col = "PlayerName" if "PlayerName" in df.columns else "Name"
        for r in df.to_dict("records"):
            n = _normalize_input_name(str(r.get(name_col, "") or ""))
            if not n:
                continue
            if side == "batting":
                idx[n] = {"pa": _num(r.get("PA")), "ab": _num(r.get("AB")), "h": _num(r.get("H")),
                          "hr": _num(r.get("HR")), "r": _num(r.get("R")), "rbi": _num(r.get("RBI")),
                          "sb": _num(r.get("SB"))}
            else:
                idx[n] = {"ip": _ip_from_fg(r.get("IP")), "w": _num(r.get("W")), "k": _num(r.get("SO")),
                          "sv": _num(r.get("SV")), "er": _num(r.get("ER")),
                          "h_allowed": _num(r.get("H")), "bb": _num(r.get("BB"))}
    except Exception:
        idx = {}
    _actuals_cache[key] = (mtime, idx, _file_asof(fname, year))
    return idx


def ytd_asof(year: Optional[int] = None, side: str = "batting") -> Optional[date]:
    """The last day the year-to-date file covers, or None when there is no file."""
    year = year or current_year()
    _actuals_index(year, side)
    cached = _actuals_cache.get((year, side))
    return cached[2] if cached else None


def ytd_age_days(year: Optional[int] = None, side: str = "batting",
                 today: Optional[date] = None) -> Optional[int]:
    """Days between the last day the year-to-date file covers and yesterday
    (0 = current). None when there is no file."""
    asof = ytd_asof(year, side)
    if asof is None:
        return None
    today = today or date.today()
    _start, end = season_dates(year or current_year())
    return max(0, (min(today - timedelta(days=1), end) - asof).days)


def ytd_line(name: str, side: str, year: Optional[int] = None) -> Optional[dict]:
    """Season-to-date counting line from data/actuals, or None if absent."""
    from projections import _normalize_input_name
    year = year or current_year()
    return _actuals_index(year, side).get(_normalize_input_name(name))


def pace_ros_line(ytd: Optional[dict], side: str, year: Optional[int] = None,
                  today: Optional[date] = None, asof: Optional[date] = None) -> dict:
    """Season-to-date stats carried forward at the same pace for the rest of
    the season (volume included, so a benched or injured player paces low).

    `asof` is the last day the stats cover (ytd_asof). The pace is measured
    over the season played up to that day and applied to what is left from
    `today`, so a stats file a week old no longer understates everyone's
    pace. Without it the stats are taken as current through today.
    """
    keys = _BAT_COUNT if side == "batting" else _PIT_COUNT
    if not ytd:
        return {k: 0.0 for k in keys} | _rates({}, side)
    played = season_fraction_elapsed(year, asof + timedelta(days=1)) if asof else \
        season_fraction_elapsed(year, today)
    if played <= 0:
        return {k: 0.0 for k in keys} | _rates({}, side)
    f = (1.0 - season_fraction_elapsed(year, today)) / played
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
    """Largest bid worth making: excess SGP over the free alternative / lambda,
    capped at the units on hand.

    The price never goes below LAMBDA_FLOOR, so the answer always scales
    with the size of the edge. (It used to return the whole balance for any
    positive edge once the price reached zero in August.)
    """
    cap = int(units_left) if units_left is not None else 100
    if excess_sgp <= 0:
        return 0
    lam = max(float(lam or 0.0), LAMBDA_FLOOR)
    return int(max(0, min(cap, np.floor(excess_sgp / lam + 1e-9))))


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
