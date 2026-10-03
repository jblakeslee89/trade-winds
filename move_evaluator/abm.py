"""
FROZEN (2026 audit, audit/2026/forecast/FINDINGS.md): the ABM matched the
static forecast on point error and gave the eventual champion lower title
odds. It is kept for research only: it is not run on the weekly path and its
title odds are not shown in the forecast tab. Run it by hand, and label any
output as experimental.

abm.py: Phases 1-3 agent-based simulation core (Trade Winds ABM).

Implements docs/ABM_PLAN.md sections 3, 5, 6, 7. Weekly Monday ticks from the
next Monday through the end of the regular season (Sep 27): stat accrual with
noise + injuries, wire refresh (returns + a crude call-up stream), a blind
first-price FAAB auction with the league tie rule (lower standings wins), and
a Phase 3 weekly trade round (off by default; `trades=True` enables it):
bots propose 1-for-1 / 2-for-1 offers to the counterparty whose category
needs best complement theirs, and the counterparty accepts only if its own
marginal standings-points gain clears a threshold. League trade deadline per
the bylaws (General Rule 12): midnight August 31, no veto stage.

Outputs
-------
- Adversarial P(1st)/P(top3)/expected points per team, next to a static
  Monte Carlo forecast built from the SAME inputs (season_forecast.
  simulate_forecast_standings on the ABM's team stat lines), so the
  adversarial-vs-static gap is apples to apples.
- THREAT LIST for the current week: each plausible (opponent, free agent)
  pairing is force-injected at week 0 and compared to the unforced baseline
  with common random numbers; ranked by damage to Trade Winds P(1st).
- FAAB OPTION-VALUE CURVE: Trade Winds' budget is perturbed +/-10 units at
  several sim weeks (paired CRN rollouts); value per unit is the two-sided
  finite difference on P(1st) and expected points.
- ABLATION: an all-PassiveBot league is compared to the static forecast.

Simplifications relative to the season Monte Carlo (documented per plan §3.2)
-----------------------------------------------------------------------------
1. Weekly production = player ROS line / weeks_remaining, with:
   - a PERSISTENT per-rollout projection-error draw per player-component
     (SD = the season forecast's calibrated floors; cross-system SDs are
     dropped — the ROS feed rarely carries them and the floors dominate), and
   - per-week outcome luck (overdispersed-Poisson variance, mean/W per week,
     so summed weekly luck variance equals the season sim's luck variance).
   Weekly draws are NOT clipped at zero (only final totals are), so expected
   totals are preserved exactly.
2. Injuries: per-week hazard p_week = 1-(1-p_event_ros)^(1/W) from
   injury_model.il_probability; an injured player misses
   round(missed_frac * W) weeks (missed_frac from the same empirical
   position-group quantile grids the season sim uses) and produces nothing
   while OUT. Healthy production is mean-anchored with the season sim's
   healthy-branch upscaling factor k = (C - EL*R)/(C(1-EL)) so that, with
   bots picking up ~replacement-level wire players for the missed weeks,
   expected totals still match the projection means.
3. Wire composition: the initial wire is the real CBS available list matched
   to true-ROS projections. The call-up stream is crude (plan §7 accepts
   this): Poisson(SYN_CALLUP_RATE) new entrants per week, each cloned with
   jitter from a random upper-tercile wire player. SYN_CALLUP_RATE is set to
   ~20% of the observed 2021-2026 league add rate (15.2 adds/week), i.e. the
   share of adds that are genuinely new mid-season entrants vs churn.
4. Clearing prices: quantile model (clearing_price) evaluated in batch with a
   PSEUDO-ADP proxy — the player's SGP percentile within the full ROS pool
   mapped onto the 1-300 ADP scale — because contemporaneous NFBC ADP is not
   available for most wire players. is_closer is left 0 (matches history).
5. Bots evaluate candidates against PROJECTION means (not the rollout's true
   latent talent), which is what real managers see.
6. Marginal-points caching: candidate evaluation is vectorized per
   (team, week) over the shared candidate list instead of memoized per
   (team, player) — same effect (no repeated per-pair scoring), simpler.

Concurrency note: another agent is editing season_forecast.py; this module
imports only STABLE PUBLIC functions from it (load_fantasy_rosters,
load_roster_hints, load_actual_team_categories, load_player_aliases,
simulate_forecast_standings). Small private helpers it needs are copied here
with provenance comments instead of imported or edited.

CLI
---
  /opt/anaconda3/bin/python3 abm.py                 # full report
  /opt/anaconda3/bin/python3 abm.py --quick         # smaller N everywhere
  /opt/anaconda3/bin/python3 abm.py --rollouts 400 --threat-k 100 --seed 7
  /opt/anaconda3/bin/python3 abm.py --trade-map     # current-week trade market
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import warnings
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional, Sequence

import numpy as np
import pandas as pd
from league_config import current_year

_ME_DIR = Path(__file__).resolve().parent
if str(_ME_DIR) not in sys.path:
    sys.path.insert(0, str(_ME_DIR))

# ── Category / component layout ─────────────────────────────────────────────

# Component columns tracked per player and per team-bank (order matters).
COMPS = ("hr", "rbi", "r", "sb", "h", "ab", "w", "k", "sv", "ip", "er", "whipnum")
CI = {c: i for i, c in enumerate(COMPS)}
N_COMP = len(COMPS)

CATS = ("hr", "rbi", "r", "sb", "avg", "w", "k", "sv", "era", "whip")
INVERSE_CATS = {"era", "whip"}
_INV_MASK = np.array([c in INVERSE_CATS for c in CATS])

BAT_COUNT = ("hr", "rbi", "r", "sb")
PIT_COUNT = ("w", "k", "sv")
COUNT_COMPS = BAT_COUNT + PIT_COUNT

# AYRL qualifying minimums (provenance: season_forecast.IP_MINIMUM/AB_MINIMUM,
# bylaws Section 8; league-wide thresholds).
IP_MINIMUM = 900.0
AB_MINIMUM = 4200.0

# Noise constants (provenance: season_forecast._SIM_* module constants;
# copied because they are private there and that module is under concurrent
# edit — values as of 2026-07-04).
_CV_FLOOR = 0.08        # persistent projection-error CV, counting stats
_SD_MIN_COUNT = 0.25    # absolute per-player SD floor when the stat > 0
_AVG_SD_FLOOR = 0.004   # per-player SD of AVG
_ERA_SD_FLOOR = 0.12    # per-player SD of ERA
_WHIP_SD_FLOOR = 0.025  # per-player SD of WHIP
_IP_CV = 0.06           # playing-time noise on IP
_LUCK_OVERDISP = 1.1    # counting stats slightly clumpier than Poisson


# Call-up stream: ~20% of the observed 2021-2026 league-wide add rate
# (15.2 adds/week across data/league_history/transactions_*.json) is treated
# as genuinely NEW wire entrants; the rest is churn of existing wire players.
SYN_CALLUP_RATE = 3.0        # expected new entrants per week (league-wide)
SYN_MAX_PER_WEEK = 6         # fixed rng consumption per week (CRN alignment)

# Bot knobs
N_CAND_BAT = 16              # shared candidate list size per side
N_CAND_PIT = 12
GREEDY_MIN_DELTA = 0.15      # minimum marginal points to bother bidding
BID_MIN = 1                  # league units are integers; min meaningful bid
DESPERATION_SCALE = 30.0     # points behind leader that saturates desperation

# Phase 2 policy knobs (plan §3.3 Variance-Seeker, §3.4 Trade Winds menu)
VS_SPREAD_WEIGHT = 3.0       # variance-seeker: points-equivalent bonus per unit
                             # of relative outcome spread at pressure 1.0
VS_DELTA_TOLERANCE = 0.25    # mean-points loss a desperate trailer will accept
                             # for a high-spread gamble
VMIN_SPREAD_WEIGHT = 3.0     # variance-min: penalty per unit of relative spread
DEAD_CAT_REACH = 0.5         # a category is "mathematically dead" for a trailer
                             # when the gap to the next team exceeds this
                             # fraction of the league range times the remaining
                             # season fraction (crude, per plan §3.3)
DEFEND_MIN_DAMAGE = 0.12     # projected-points damage worth preempting
DEFEND_N_RIVALS = 5          # nearest rivals scanned by the Defend policy
RESERVE_FRAC = 0.35          # pace_reserve: share of the starting budget held
RESERVE_RELEASE_WEEKS = 5    # ...until this many sim weeks remain

# Phase 3 trade knobs (plan §3.2 step 4, §1.6)
#
# Deadline provenance: 2026 AYRL bylaws, General Rule 12 (ayrl_bylaws_2026.md
# "Trades" section, verbatim from the scanned PDF): "Trading of players and
# units (see Section 18) is permissible from Draft Day until midnight on
# August 31st, at a cost of $5 per player per AYRL team." The same rule says
# trades "are not subject to review", so there is NO veto stage to simulate,
# and "All trades are effective on the date posted", so a traded player
# produces for his new team in the same tick.
TRADE_DEADLINE = (8, 31)     # last calendar day trades are legal (inclusive)
TRADE_ACCEPT_PTS = 0.75      # marginal standings points a side must gain to
                             # say yes (the plan §3.2 acceptance threshold)
TRADE_CLEAR_PTS = 1.5        # "clearly positive" bar for conservative sides
                             # (VarianceMin / Defend accept a spread-INCREASING
                             # trade only above this)
VS_TRADE_TOLERANCE = 1.0     # max mean-points loss a desperate trailer eats
                             # for a spread-increasing consolidation (bounded)
TRADE_FREED_SLOT_SPREAD = 0.5  # a 2-for-1 frees a roster slot that gets
                             # refilled with a typical high-spread wire flyer;
                             # this is that flyer's assumed relative spread
                             # (upper range of _rel_spread for call-ups)
TRADE_PROPOSE_PROB = 0.5     # weekly per-team chance of working the phones.
                             # Calibrated to the observed league rate: the
                             # 2021-2026 transaction logs show 161 distinct
                             # trades over ~127 season-weeks inside the trade
                             # window = 1.26 trades/week league-wide (2025:
                             # 1.20/wk, 2026 to date: 0.69/wk). With the
                             # acceptance gates, 0.5 yields ~0.97 simulated
                             # trades/week in the fitted world (measured
                             # 2026-07-06): between the 2026 pace and the
                             # 5-year average, within the plan's 2x band.
                             # The rate saturates in the propose prob (one
                             # trade per team per week), so pushing to the
                             # 5-year average costs ~15% more runtime for
                             # 0.2 trades/week; not worth it.
N_SHOP = 3                   # shoppable / complementary players per side
SURPLUS_PTS_MARGIN = 2.5     # cat points >= T - margin  -> tradeable surplus
NEED_PTS_FRAC = 0.5          # cat points <= frac * T    -> need
TRADE_SCREEN_SLACK = 0.75    # screen keeps combos within this of the
                             # acceptance bar before the exact evaluation
TRADE_EXACT_TOP = 2          # combos per partner that get the exact eval
TRADE_PARTNERS_SCANNED = 2   # complementary partners a proposer considers

DEFAULT_TEAM = "Trade Winds"
CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"

# CBS -> Fangraphs team abbreviations (provenance: season_forecast.
# _CBS_TO_FG_TEAM; copied, private there).
_CBS_TO_FG_TEAM = {
    "SD": "SDP", "TB": "TBR", "SF": "SFG", "KC": "KCR",
    "WAS": "WSN", "WSH": "WSN", "CWS": "CHW", "AZ": "ARI",
}


# ── Small copied helpers (provenance comments inline) ───────────────────────

def _clean_key(s) -> str:
    """Accent-stripped lowercase name key with whitespace runs collapsed
    (provenance: season_forecast._clean_name semantics)."""
    flat = "".join(ch for ch in unicodedata.normalize("NFKD", str(s))
                   if not unicodedata.combining(ch)).lower().strip()
    return " ".join(flat.split())


def _strip_qualifiers(name: str) -> str:
    """Strip CBS '(Batter)'/'(Pitcher)' qualifiers (provenance:
    season_forecast._strip_cbs_qualifiers)."""
    return re.sub(r"\s*\(.*?\)\s*$", "", str(name)).strip()


def _season_elapsed_fraction(year: int, today: Optional[date] = None) -> float:
    """Calendar fraction of the season already played (provenance:
    season_forecast._season_elapsed_fraction; copied — private there)."""
    from league_config import season_fraction_elapsed
    return season_fraction_elapsed(year, today)


def sim_week_dates(today: Optional[date] = None, year: int = current_year()) -> list[date]:
    """Monday tick dates strictly after `today` through the season end."""
    from league_config import season_dates
    today = today or date.today()
    end = season_dates(year)[1]
    d = today + timedelta(days=(7 - today.weekday()) % 7 or 7)  # next Monday
    out = []
    while d <= end:
        out.append(d)
        d += timedelta(days=7)
    return out


def _calendar_week_of_season(d: date, year: int) -> int:
    """1-based MLB season week of a date (for the clearing-price model)."""
    from league_config import season_dates
    start = season_dates(year)[0]
    return int(np.clip((d - start).days // 7 + 1, 1, 26))


# ── Roto scoring (tie-split, matches standings_points.points_tie_split) ─────

def roto_points_matrix(cat_vals: np.ndarray,
                       void_era_whip: bool = False,
                       void_avg: bool = False) -> np.ndarray:
    """
    Tie-split roto points for every team. cat_vals is (n_teams, 10) in CATS
    order. Returns (n_teams, 10) points (best = n_teams). Voided categories
    score 0 for everyone (league-wide qualifying-minimum rule).
    """
    from scipy.stats import rankdata
    T, K = cat_vals.shape
    pts = np.zeros((T, K))
    for j, c in enumerate(CATS):
        if (void_era_whip and c in ("era", "whip")) or (void_avg and c == "avg"):
            continue
        v = cat_vals[:, j]
        pts[:, j] = rankdata(-v if c in INVERSE_CATS else v, method="average")
    return pts


def points_vs_others_by_cat(vals: np.ndarray, others: np.ndarray) -> np.ndarray:
    """
    Tie-split points BY CATEGORY for M hypothetical stat lines of ONE team
    against fixed opponents. vals (M, 10), others (n_others, 10). Returns
    (M, 10). Same rule as standings_points.points_tie_split.
    """
    v = vals[:, None, :]                     # (M, 1, 10)
    o = others[None, :, :]                   # (1, n_others, 10)
    better = np.where(_INV_MASK[None, None, :], o < v, o > v).sum(axis=1)
    ties = (o == v).sum(axis=1)
    top = (others.shape[0] + 1) - better
    return top - ties / 2.0                  # (M, 10)


def points_vs_others(vals: np.ndarray, others: np.ndarray) -> np.ndarray:
    """Tie-split point TOTALS; see points_vs_others_by_cat."""
    return points_vs_others_by_cat(vals, others).sum(axis=1)


def comps_to_cats(comp: np.ndarray) -> np.ndarray:
    """(T, N_COMP) component totals -> (T, 10) category values in CATS order."""
    comp = np.atleast_2d(comp)
    ab = np.maximum(comp[:, CI["ab"]], 1e-9)
    ip = np.maximum(comp[:, CI["ip"]], 1e-9)
    out = np.empty((comp.shape[0], len(CATS)))
    out[:, 0] = comp[:, CI["hr"]]
    out[:, 1] = comp[:, CI["rbi"]]
    out[:, 2] = comp[:, CI["r"]]
    out[:, 3] = comp[:, CI["sb"]]
    out[:, 4] = comp[:, CI["h"]] / ab
    out[:, 5] = comp[:, CI["w"]]
    out[:, 6] = comp[:, CI["k"]]
    out[:, 7] = comp[:, CI["sv"]]
    out[:, 8] = 9.0 * comp[:, CI["er"]] / ip
    out[:, 9] = comp[:, CI["whipnum"]] / ip
    return out


# ── Blind first-price auction (pure, unit-testable) ─────────────────────────

def resolve_blind_auction(
    bids: Sequence[tuple[int, int, int]],
    standings_points_by_team: np.ndarray,
) -> list[tuple[int, int, int]]:
    """
    Resolve one waiver run as a blind first-price auction.

    bids: (team_idx, player_idx, amount) triples. Highest amount per player
    wins; ties go to the team lower in the CURRENT standings (fewer projected
    roto points — the AYRL rule). Returns winning (team, player, amount)
    triples, deterministic order (by player index).
    """
    by_player: dict[int, list[tuple[int, int]]] = {}
    for team, player, amt in bids:
        if amt >= BID_MIN:
            by_player.setdefault(player, []).append((team, amt))
    winners = []
    for player in sorted(by_player):
        entries = by_player[player]
        best_amt = max(a for _, a in entries)
        tied = [t for t, a in entries if a == best_amt]
        # Lower standings (fewer points) wins the tie; break exact point
        # ties by team index for determinism.
        win_team = min(tied, key=lambda t: (standings_points_by_team[t], t))
        winners.append((win_team, player, best_amt))
    return winners


# ── Inputs ──────────────────────────────────────────────────────────────────

@dataclass
class SimInputs:
    """Immutable shared state for all rollouts (built once from real data)."""
    year: int
    today: date
    teams: list[str]
    my_team: int                     # index of Trade Winds
    week_dates: list[date]           # Monday ticks
    W: int                           # number of sim weeks
    remaining_frac: float            # 1 - elapsed calendar fraction

    # Player universe (real players first, then `syn_capacity` empty slots)
    n_real: int
    names: list[str]
    side: np.ndarray                 # 0 = bat, 1 = pit
    sgp: np.ndarray
    stats: np.ndarray                # (n, N_COMP) ROS-from-today totals
    k_anchor: np.ndarray             # (n, N_COMP) healthy-branch upscaling
    p_event: np.ndarray              # ROS-window IL probability
    p_week: np.ndarray               # weekly hazard
    mf_mean: np.ndarray
    mf_grid_id: np.ndarray           # index into mf_grids
    mf_grids: list[np.ndarray]
    grp_of: list[str]                # position group per player ("B"/"P"/"C")
    prices: np.ndarray               # (n, W, 3) p25/p50/p90 clearing prices

    init_owner: np.ndarray           # team idx or -1 (wire); -9 dead slot
    init_budgets: np.ndarray         # int units per team
    base_size: np.ndarray            # (12, 2) roster slots per team per side
    banked0: np.ndarray              # (12, N_COMP) actual-to-date components
    repl_rates: dict                 # {"bat": {...per AB}, "pit": {...per IP}}
    bat_spots: int
    pit_spots: int
    syn_capacity: int
    syn_template_pool: np.ndarray    # wire idx eligible as call-up templates
    unmatched: list[tuple[str, str]] # (team, name) with no projection row
    build_notes: dict = field(default_factory=dict)


def _extract_line(row: dict, side: str) -> Optional[np.ndarray]:
    """ROS component vector from a projection row (mirrors
    season_forecast._player_line, adapted to the COMPS layout)."""
    def _v(key, default=0.0):
        v = row.get(key)
        try:
            f = float(v)
            return f if np.isfinite(f) else default
        except (TypeError, ValueError):
            return default

    x = np.zeros(N_COMP)
    if side == "bat":
        ab = _v("ab")
        if ab <= 0:
            return None
        h = _v("h")
        if h <= 0 and _v("avg") > 0:
            h = _v("avg") * ab
        x[CI["hr"]], x[CI["rbi"]], x[CI["r"]], x[CI["sb"]] = (
            _v("hr"), _v("rbi"), _v("r"), _v("sb"))
        x[CI["h"]], x[CI["ab"]] = h, ab
    else:
        ip = _v("ip")
        if ip <= 0:
            return None
        er = _v("er")
        if er <= 0 and _v("era") > 0:
            er = _v("era") * ip / 9.0
        whip = _v("whip")
        if whip <= 0:
            bb, hits = _v("bb"), _v("H")
            whip = (bb + hits) / ip if ip > 0 else 0.0
        x[CI["w"]], x[CI["k"]], x[CI["sv"]] = _v("w"), _v("k"), _v("sv")
        x[CI["ip"]], x[CI["er"]], x[CI["whipnum"]] = ip, er, whip * ip
    return x


def _sgp_line_from_comps(x: np.ndarray, side: str) -> dict:
    """Stat dict for sgp_engine.compute_player_sgp from a component vector."""
    if side == "bat":
        ab = max(x[CI["ab"]], 1e-9)
        return {"hr": x[CI["hr"]], "rbi": x[CI["rbi"]], "r": x[CI["r"]],
                "sb": x[CI["sb"]], "h": x[CI["h"]], "ab": x[CI["ab"]],
                "pa": x[CI["ab"]] * 1.12, "avg": x[CI["h"]] / ab}
    ip = max(x[CI["ip"]], 1e-9)
    return {"w": x[CI["w"]], "k": x[CI["k"]], "sv": x[CI["sv"]],
            "ip": x[CI["ip"]], "er": x[CI["er"]],
            "era": 9.0 * x[CI["er"]] / ip, "whip": x[CI["whipnum"]] / ip}


_NAME_SUFFIXES = (" jr.", " jr", " sr.", " sr", " ii", " iii", " iv", " v")


def _strip_suffix(key: str) -> str:
    for suf in _NAME_SUFFIXES:
        if key.endswith(suf):
            return key[: -len(suf)].strip()
    return key


def _frame_exact_index(df: pd.DataFrame) -> dict[str, list]:
    keys = df["player_name"].map(_clean_key)
    idx: dict[str, list] = {}
    for lbl, k in keys.items():
        idx.setdefault(k, []).append(lbl)
    # Suffix-stripped aliases (CBS drops "Jr."/"II": Bobby Witt -> Bobby
    # Witt Jr.), only where the stripped key is not itself a player name.
    for lbl, k in keys.items():
        bare = _strip_suffix(k)
        if bare != k and bare not in idx:
            idx.setdefault(bare, []).append(lbl)
    return idx


def _match_row(name: str, hint: dict, bat_df, pit_df, bat_idx, pit_idx,
               aliases: dict[str, str]):
    """
    Compact exact-name matcher (behavioral subset of the private
    season_forecast._match_player: alias redirect, qualifier/position frame
    order, duplicate disambiguation by CBS team hint then highest volume; no
    substring fallback — unmatched players are excluded and counted).
    """
    raw = str(name).lower()
    key = _clean_key(_strip_qualifiers(name))
    alias = aliases.get(key)
    if alias:
        key = _clean_key(alias)

    pos = str((hint or {}).get("position") or "")
    toks = [t.strip().upper() for t in pos.split(",") if t.strip()]
    pit_first = "(pitcher)" in raw or (
        "(batter)" not in raw and bool(toks)
        and all(t in ("P", "SP", "RP") for t in toks))
    order = ((pit_df, pit_idx, "pit"), (bat_df, bat_idx, "bat")) if pit_first \
        else ((bat_df, bat_idx, "bat"), (pit_df, pit_idx, "pit"))

    for df, idx, side in order:
        labels = idx.get(key) or idx.get(_strip_suffix(key))
        if not labels:
            continue
        if len(labels) == 1:
            return df.loc[labels[0]].to_dict(), side
        sub = df.loc[labels]
        mlb = str((hint or {}).get("mlb_team") or "").upper().strip()
        if mlb and "team" in sub.columns:
            fg = _CBS_TO_FG_TEAM.get(mlb, mlb)
            mask = sub["team"].astype(str).str.upper().str.startswith(fg[:2])
            if int(mask.sum()) == 1:
                return sub[mask].iloc[0].to_dict(), side
            if int(mask.sum()) > 1:
                sub = sub[mask]
        vol = "pa" if side == "bat" else "ip"
        vols = pd.to_numeric(sub.get(vol), errors="coerce").fillna(0.0)
        return sub.loc[vols.idxmax()].to_dict(), side
    return None, ""


def _load_budgets(teams: list[str]) -> np.ndarray:
    """Real current FAAB budgets from ~/.ayrl_tool_config.json (READ-ONLY)."""
    doc = json.loads(CONFIG_PATH.read_text())
    balances = doc.get("balances") or {}
    norm = {_clean_key(k): v for k, v in balances.items()}
    out = np.zeros(len(teams), dtype=int)
    for i, t in enumerate(teams):
        ent = norm.get(_clean_key(t))
        if ent is None:
            raise RuntimeError(f"No FAAB balance for team '{t}' in {CONFIG_PATH}")
        out[i] = int(float(ent.get("units", 0)))
    return out


def build_sim_inputs(
    year: int = current_year(),
    today: Optional[date] = None,
    n_wire: int = 150,
    syn_capacity: int = 48,
    verbose: bool = True,
) -> SimInputs:
    """Assemble the immutable simulation inputs from the real data files."""
    t0 = time.perf_counter()
    today = today or date.today()

    from season_forecast import (load_fantasy_rosters, load_roster_hints,
                                 load_actual_team_categories,
                                 load_player_aliases)
    from projections import _true_ros_batting, _true_ros_pitching
    # NOTE: _true_ros_* are private but projections.py is NOT under
    # concurrent edit; they are the exact ROS feed the ytd+ros forecast uses
    # and re-deriving them here would duplicate ~200 lines.
    from sgp_engine import load_or_compute_denominators, compute_player_sgp
    from roster import load_available_players
    from injury_model import il_probability
    from league_config import get_league_config

    cfg = get_league_config(year)
    rosters = load_fantasy_rosters(year)
    if not rosters:
        raise RuntimeError("No roster data (run the CBS roster scrape first)")
    teams = sorted(rosters.keys())
    if DEFAULT_TEAM not in teams:
        raise RuntimeError(f"'{DEFAULT_TEAM}' not in rosters")
    hints = load_roster_hints(year)
    aliases = load_player_aliases()

    bat_df = _true_ros_batting()
    pit_df = _true_ros_pitching()
    bat_idx = _frame_exact_index(bat_df)
    pit_idx = _frame_exact_index(pit_df)
    den = load_or_compute_denominators()

    week_dates = sim_week_dates(today, year)
    if not week_dates:
        raise RuntimeError("No sim weeks remain before the season end")
    W = len(week_dates)
    frac = _season_elapsed_fraction(year, today)
    remaining_frac = max(1.0 - frac, 0.02)

    # ── Player universe: rostered players first ──────────────────────────
    names: list[str] = []
    side_l: list[int] = []
    stats_l: list[np.ndarray] = []
    sgp_l: list[float] = []
    owner_l: list[int] = []
    uid_seen: dict[tuple, int] = {}
    unmatched: list[tuple[str, str]] = []

    def _add_player(row: dict, side: str, display: str, owner: int) -> Optional[int]:
        uid = (side, row.get("player_name"), str(row.get("team")))
        if uid in uid_seen:
            return None
        x = _extract_line(row, side)
        if x is None:
            return None
        try:
            s = compute_player_sgp(_sgp_line_from_comps(x, side), den,
                                   side="batting" if side == "bat" else "pitching"
                                   ).get("total_sgp", 0.0)
        except Exception:
            s = x[CI["ab"]] / 100.0 if side == "bat" else x[CI["ip"]] / 20.0
        i = len(names)
        uid_seen[uid] = i
        names.append(display)
        side_l.append(0 if side == "bat" else 1)
        stats_l.append(x)
        sgp_l.append(float(s))
        owner_l.append(owner)
        return i

    for ti, team in enumerate(teams):
        for nm in rosters[team]:
            hint = hints.get((team, _clean_key(_strip_qualifiers(nm)))) or {}
            row, side = _match_row(nm, hint, bat_df, pit_df, bat_idx, pit_idx,
                                   aliases)
            if row is None:
                unmatched.append((team, nm))
                continue
            _add_player(row, side, nm, ti)

    n_rostered = len(names)

    # ── Wire: real CBS available list matched to ROS values ──────────────
    # The CBS "available" cache can carry rostered players; filter on the
    # rostered-name set (mirrors standings_points.get_fa_lines) and on the
    # league's eligible MLB franchises.
    taken = {_clean_key(_strip_qualifiers(nm))
             for plist in rosters.values() for nm in plist}
    eligible = set(cfg.eligible_mlb_teams)
    avail = load_available_players(year) or []
    scored = []
    for fa in avail:
        if fa.get("on_il"):
            continue
        nm = fa.get("player_name", "")
        if not nm or _clean_key(_strip_qualifiers(nm)) in taken:
            continue
        row, side = _match_row(nm, fa, bat_df, pit_df, bat_idx, pit_idx, aliases)
        if row is None:
            continue
        if str(row.get("team", "")) and str(row.get("team")) not in eligible:
            continue
        x = _extract_line(row, side)
        if x is None:
            continue
        try:
            s = compute_player_sgp(_sgp_line_from_comps(x, side), den,
                                   side="batting" if side == "bat" else "pitching"
                                   ).get("total_sgp", 0.0)
        except Exception:
            s = 0.0
        scored.append((float(s), row, side, nm))
    scored.sort(key=lambda t: t[0], reverse=True)
    added_wire = 0
    for s, row, side, nm in scored:
        if added_wire >= n_wire:
            break
        if _add_player(row, side, nm, -1) is not None:
            added_wire += 1

    n_real = len(names)
    n_total = n_real + syn_capacity

    side_a = np.array(side_l + [0] * syn_capacity, dtype=np.int8)
    sgp_a = np.array(sgp_l + [0.0] * syn_capacity)
    stats_a = np.vstack(stats_l + [np.zeros(N_COMP)] * syn_capacity)
    owner0 = np.array(owner_l + [-9] * syn_capacity, dtype=np.int16)
    names_a = names + [f"Call-up #{j+1}" for j in range(syn_capacity)]

    # ── Injury hazards (real players only; synthetics inherit template) ──
    p_event = np.zeros(n_total)
    mf_mean = np.full(n_total, 0.35)
    grp_of = ["B"] * n_total
    grids: dict[str, np.ndarray] = {}
    for i in range(n_real):
        sd = "batting" if side_a[i] == 0 else "pitching"
        try:
            info = il_probability(names_a[i], side=sd,
                                  window_fraction=remaining_frac)
            p_event[i] = float(info["p_event_ros"])
            mf_mean[i] = float(info["missed_frac_dist"]["mean"])
            grp_of[i] = str(info["pos_group"])
            if grp_of[i] not in grids:
                grids[grp_of[i]] = np.asarray(
                    info["missed_frac_dist"]["quantiles"], dtype=float)
        except Exception:
            p_event[i] = 0.15
    p_event = np.clip(p_event, 0.0, 0.95)
    p_week = 1.0 - (1.0 - p_event) ** (1.0 / W)
    grid_names = sorted(grids) or ["B"]
    mf_grids = [grids.get(g, np.linspace(0.05, 0.8, 21)) for g in grid_names]
    grid_id = np.array([grid_names.index(g) if g in grid_names else 0
                        for g in grp_of], dtype=np.int8)

    # ── Replacement rates from the wire (mirrors the POLICY of
    #    season_forecast.compute_replacement_rates: best unrostered players,
    #    one lineup's depth per side, saves at 0) ────────────────────────
    wire_mask0 = owner0 == -1
    def _side_top(is_pit: int, k: int) -> np.ndarray:
        idx = np.where(wire_mask0 & (side_a == is_pit))[0]
        return idx[np.argsort(-sgp_a[idx])][:k]
    top_b = _side_top(0, cfg.bat_roster_spots)
    top_p = _side_top(1, cfg.pit_roster_spots)
    ab_sum = max(stats_a[top_b, CI["ab"]].sum(), 1e-9)
    ip_sum = max(stats_a[top_p, CI["ip"]].sum(), 1e-9)
    repl_rates = {
        "bat": {c: float(stats_a[top_b, CI[c]].sum() / ab_sum)
                for c in ("h", "hr", "rbi", "r", "sb")},
        "pit": {"w": float(stats_a[top_p, CI["w"]].sum() / ip_sum),
                "k": float(stats_a[top_p, CI["k"]].sum() / ip_sum),
                "er": float(stats_a[top_p, CI["er"]].sum() / ip_sum),
                "whipnum": float(stats_a[top_p, CI["whipnum"]].sum() / ip_sum),
                "sv": 0.0},
    }

    # ── Mean anchoring k = (C - EL*R) / (C * (1 - EL)) per component
    #    (provenance: season_forecast.simulate_forecast_standings _shock;
    #    volumes AB/IP anchor at 1 — replacement backfills volume 1:1) ────
    el = np.clip(p_event * mf_mean, 0.0, 1.0 - 1e-6)
    k_anchor = np.ones((n_total, N_COMP))
    for c in ("hr", "rbi", "r", "sb", "h"):
        r = repl_rates["bat"].get(c, 0.0) * stats_a[:, CI["ab"]]
        cvec = stats_a[:, CI[c]]
        with np.errstate(divide="ignore", invalid="ignore"):
            k = (cvec - el * r) / np.maximum(cvec * (1.0 - el), 1e-12)
        k_anchor[:, CI[c]] = np.where(cvec > 1e-9, np.maximum(k, 0.0), 1.0)
    for c in ("w", "k", "sv", "er", "whipnum"):
        r = repl_rates["pit"].get(c, 0.0) * stats_a[:, CI["ip"]]
        cvec = stats_a[:, CI[c]]
        with np.errstate(divide="ignore", invalid="ignore"):
            k = (cvec - el * r) / np.maximum(cvec * (1.0 - el), 1e-12)
        k_anchor[:, CI[c]] = np.where(cvec > 1e-9, np.maximum(k, 0.0), 1.0)

    # ── Banked actual components (live standings scrape) ─────────────────
    # Denominator reconstruction copied from the public
    # season_forecast.combine_actual_and_ros approximation:
    #   act_AB ~= ros_AB * f/(1-f)  (CBS reports team rates, not volumes).
    actual = load_actual_team_categories(year)
    if not actual:
        raise RuntimeError("No actual category standings "
                           "(data/league_history/standings_%d.json)" % year)
    norm_actual = {_clean_key(t): v for t, v in actual.items()}
    f = min(max(frac, 0.02), 0.95)
    ratio = f / (1.0 - f)
    banked0 = np.zeros((len(teams), N_COMP))
    for ti, team in enumerate(teams):
        act = norm_actual.get(_clean_key(team))
        if act is None:
            raise RuntimeError(f"Team '{team}' missing from actual standings")
        own = np.where(owner0 == ti)[0]
        bat_i = own[side_a[own] == 0]
        pit_i = own[side_a[own] == 1]
        bat_i = bat_i[np.argsort(-sgp_a[bat_i])][:cfg.bat_roster_spots]
        pit_i = pit_i[np.argsort(-sgp_a[pit_i])][:cfg.pit_roster_spots]
        ros_ab = stats_a[bat_i, CI["ab"]].sum()
        ros_ip = stats_a[pit_i, CI["ip"]].sum()
        act_ab = ros_ab * ratio
        act_ip = ros_ip * ratio
        banked0[ti, CI["hr"]] = act["hr"]
        banked0[ti, CI["rbi"]] = act["rbi"]
        banked0[ti, CI["r"]] = act["r"]
        banked0[ti, CI["sb"]] = act["sb"]
        banked0[ti, CI["h"]] = act["avg"] * act_ab
        banked0[ti, CI["ab"]] = act_ab
        banked0[ti, CI["w"]] = act["w"]
        banked0[ti, CI["k"]] = act["k"]
        banked0[ti, CI["sv"]] = act["sv"]
        banked0[ti, CI["ip"]] = act_ip
        banked0[ti, CI["er"]] = act["era"] * act_ip / 9.0
        banked0[ti, CI["whipnum"]] = act["whip"] * act_ip

    budgets = _load_budgets(teams)

    # Base roster size per team per side (the legal size; an OUT player
    # grants a temporary IL slot on his side — plan §3.2 "IL moves free
    # roster slots" — and returns trim the roster back to this size).
    base_size = np.zeros((len(teams), 2), dtype=np.int16)
    for ti in range(len(teams)):
        own = np.where(owner0 == ti)[0]
        base_size[ti, 0] = int((side_a[own] == 0).sum())
        base_size[ti, 1] = int((side_a[own] == 1).sum())

    # ── Clearing prices (batch; pseudo-ADP from SGP percentile) ──────────
    prices = _build_price_table(sgp_a, side_a, week_dates, year, n_real)

    # Synthetic call-up templates: upper tercile of the initial wire by SGP.
    wire_idx = np.where(wire_mask0)[0]
    wire_sorted = wire_idx[np.argsort(-sgp_a[wire_idx])]
    syn_pool = wire_sorted[:max(len(wire_sorted) // 3, 5)]

    inputs = SimInputs(
        year=year, today=today, teams=teams,
        my_team=teams.index(DEFAULT_TEAM),
        week_dates=week_dates, W=W, remaining_frac=remaining_frac,
        n_real=n_real, names=names_a, side=side_a, sgp=sgp_a, stats=stats_a,
        k_anchor=k_anchor, p_event=p_event, p_week=p_week, mf_mean=mf_mean,
        mf_grid_id=grid_id, mf_grids=mf_grids, grp_of=grp_of, prices=prices,
        init_owner=owner0, init_budgets=budgets, base_size=base_size,
        banked0=banked0,
        repl_rates=repl_rates,
        bat_spots=cfg.bat_roster_spots, pit_spots=cfg.pit_roster_spots,
        syn_capacity=syn_capacity, syn_template_pool=syn_pool,
        unmatched=unmatched,
        build_notes={
            "elapsed_fraction": round(frac, 3),
            "n_rostered_matched": n_rostered,
            "n_wire": int(wire_mask0.sum()),
            "n_unmatched": len(unmatched),
            "build_seconds": round(time.perf_counter() - t0, 1),
        },
    )
    if verbose:
        b = inputs.build_notes
        print(f"[abm] Inputs built in {b['build_seconds']}s: "
              f"{len(teams)} teams, {n_rostered} rostered matched "
              f"({len(unmatched)} unmatched), {b['n_wire']} wire players, "
              f"{W} weeks remaining (first tick {week_dates[0]}).")
    return inputs


def _build_price_table(sgp: np.ndarray, side: np.ndarray,
                       week_dates: list[date], year: int,
                       n_real: int) -> np.ndarray:
    """
    (n, W, 3) clearing-price quantiles per player per sim week.

    Batch-evaluates the clearing_price quantile models on a feature matrix
    with the same semantics as clearing_price._build_feature_matrix
    (provenance; copied because batch prediction is not exposed publicly).
    Player quality enters through a pseudo-ADP: SGP percentile within the
    full ROS pool mapped to the 1-300 ADP scale (documented simplification).
    """
    from clearing_price import get_clearing_price_model, FEATURE_COLS, QUANTILES
    from bid_history import BID_MIN as _BMIN, BID_MAX as _BMAX

    n = len(sgp)
    W = len(week_dates)
    order = np.argsort(np.argsort(sgp[:n_real]))          # rank 0..n_real-1
    pct = np.zeros(n)
    pct[:n_real] = order / max(n_real - 1, 1)             # 1.0 = best SGP
    pseudo_adp = np.clip(300.0 * (1.0 - pct), 1.0, 300.0)
    adp_score = 1.0 - (np.clip(pseudo_adp, 1, 300) - 1) / 299.0

    weeks = np.array([_calendar_week_of_season(d, year) for d in week_dates],
                     dtype=float)
    model = get_clearing_price_model()
    out = np.zeros((n, W, 3))
    rows = pd.DataFrame({
        "week": np.repeat(weeks[None, :], n, axis=0).ravel(),
        "adp_score": np.repeat(adp_score, W),
        "pos_SP": np.repeat((side == 1).astype(int), W),
        "pos_RP": 0,
        "is_closer": 0,
        "is_recent": 1,
    })[list(FEATURE_COLS)]
    if model.models is not None:
        for qi, qname in enumerate(("p25", "p50", "p90")):
            out[:, :, qi] = model.models[qname].predict(rows).reshape(n, W)
    else:  # heuristic fallback (rare: untrained model)
        for qi, base in enumerate((2.0, 3.0, 12.0)):
            mult = {0: 4.0, 1: 20.0, 2: 60.0}[qi]
            out[:, :, qi] = (base + mult * np.repeat(adp_score, W).reshape(n, W))
    out = np.clip(out, _BMIN, _BMAX)
    out.sort(axis=2)                                      # enforce p25<=p50<=p90
    return out


# ── Mutable per-rollout state ────────────────────────────────────────────────

class SimState:
    """Mutable rollout state (plan §3.1 SimState)."""

    __slots__ = ("owner", "out_weeks", "budgets", "banked", "week", "rng",
                 "spent", "adds", "eff", "mean_w", "sd_w", "alive", "syn_next",
                 "immune", "trade_rng", "n_trades", "trades_by_week")

    def __init__(self, inputs: SimInputs, seed: int):
        # Phase 3: trade randomness lives on its OWN seeded stream so the
        # main rng path is identical with trades on or off (CRN pairing;
        # trades-off reproduces the Phase 1/2 rollouts bit-for-bit).
        self.trade_rng = np.random.default_rng((seed, 0x54524144))  # "TRAD"
        self.n_trades = 0
        self.trades_by_week = np.zeros(inputs.W, dtype=np.int16)
        self.owner = inputs.init_owner.copy()
        self.out_weeks = np.zeros(len(inputs.names), dtype=np.int16)
        # One IL event per player per remaining season (matches the static
        # forecast's single-Bernoulli injury model).
        self.immune = np.zeros(len(inputs.names), dtype=bool)
        self.budgets = inputs.init_budgets.astype(np.int64).copy()
        self.banked = inputs.banked0.copy()
        self.week = 0
        self.rng = np.random.default_rng(seed)
        self.spent = np.zeros(len(inputs.teams))
        self.adds = 0
        self.alive = inputs.init_owner > -9
        self.syn_next = inputs.n_real
        # Per-rollout latent talent: persistent projection error on top of
        # the anchored means (see module docstring, simplification 1).
        n = len(inputs.names)
        zp = self.rng.standard_normal((n, N_COMP))
        self.eff = _effective_stats(inputs.stats, inputs.k_anchor, zp)
        self.mean_w, self.sd_w = _weekly_moments(self.eff, inputs.W)


def _effective_stats(stats: np.ndarray, k_anchor: np.ndarray,
                     z: np.ndarray) -> np.ndarray:
    """Anchored means + persistent projection error, per player-component."""
    eff = stats * k_anchor
    sd = np.zeros_like(stats)
    for c in COUNT_COMPS:
        v = stats[:, CI[c]]
        sd[:, CI[c]] = np.where(v > 0, np.maximum(_CV_FLOOR * v, _SD_MIN_COUNT), 0.0)
    ab = stats[:, CI["ab"]]
    ip = stats[:, CI["ip"]]
    sd[:, CI["h"]] = _AVG_SD_FLOOR * ab
    sd[:, CI["er"]] = _ERA_SD_FLOOR * ip / 9.0
    sd[:, CI["whipnum"]] = _WHIP_SD_FLOOR * ip
    sd[:, CI["ip"]] = _IP_CV * ip
    # AB carries no projection noise (matches the season MC, which never
    # perturbs AB).
    sd[:, CI["ab"]] = 0.0
    eff = eff + sd * z
    eff = np.maximum(eff, 0.0)
    eff[:, CI["h"]] = np.minimum(eff[:, CI["h"]], eff[:, CI["ab"]])
    return eff


def _weekly_moments(eff: np.ndarray, W: int) -> tuple[np.ndarray, np.ndarray]:
    """Weekly mean and luck SD per player-component from effective ROS totals."""
    mean_w = eff / W
    var_w = np.zeros_like(eff)
    for c in COUNT_COMPS + ("er", "whipnum"):
        var_w[:, CI[c]] = _LUCK_OVERDISP * np.maximum(mean_w[:, CI[c]], 0.0)
    ab_w = mean_w[:, CI["ab"]]
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.where(eff[:, CI["ab"]] > 0,
                     eff[:, CI["h"]] / np.maximum(eff[:, CI["ab"]], 1e-9), 0.0)
    p = np.clip(p, 0.0, 1.0)
    var_w[:, CI["h"]] += ab_w * p * (1.0 - p)      # binomial luck on hits
    # IP noise is PERSISTENT only (drawn once in _effective_stats, matching
    # the season MC's single season-level IP draw); no weekly IP luck.
    return mean_w, np.sqrt(var_w)


# ── Roster mechanics ────────────────────────────────────────────────────────

def _active_indices(inputs: SimInputs, st: SimState, team: int) -> np.ndarray:
    """Healthy active lineup: top bat_spots/pit_spots by SGP among healthy owned."""
    own = np.where((st.owner == team) & (st.out_weeks == 0))[0]
    if own.size == 0:
        return own
    bats = own[inputs.side[own] == 0]
    pits = own[inputs.side[own] == 1]
    bats = bats[np.argsort(-inputs.sgp[bats])][:inputs.bat_spots]
    pits = pits[np.argsort(-inputs.sgp[pits])][:inputs.pit_spots]
    return np.concatenate([bats, pits])


def _worst_drop(inputs: SimInputs, st: SimState, team: int, side: int,
                protect: Sequence[int] = ()) -> Optional[int]:
    """Worst same-side owned player by remaining ROS value (OUT time discounts)."""
    own = np.where((st.owner == team) & (inputs.side == side))[0]
    own = np.array([i for i in own if i not in protect])
    if own.size == 0:
        return None
    rem = max(inputs.W - st.week, 1)
    healthy_frac = np.clip(rem - st.out_weeks[own], 0, rem) / rem
    value = inputs.sgp[own] * (0.25 + 0.75 * healthy_frac)
    return int(own[np.argmin(value)])


def _allowed_size(inputs: SimInputs, st: SimState, team: int, side: int) -> int:
    """Legal same-side roster size right now: base slots plus one temporary
    IL slot per currently-OUT player on that side (plan §3.2)."""
    n_out = int(((st.owner == team) & (inputs.side == side)
                 & (st.out_weeks > 0)).sum())
    return int(inputs.base_size[team, side]) + n_out


def _side_count(inputs: SimInputs, st: SimState, team: int, side: int) -> int:
    return int(((st.owner == team) & (inputs.side == side)).sum())


def _execute_add(inputs: SimInputs, st: SimState, team: int, player: int,
                 price: int) -> bool:
    """Add `player` to `team` for `price`. Requires a same-side drop unless
    an OUT player has freed a temporary IL slot on that side."""
    if st.owner[player] != -1 or price > st.budgets[team]:
        return False
    side = int(inputs.side[player])
    if _side_count(inputs, st, team, side) >= _allowed_size(inputs, st, team, side):
        drop = _worst_drop(inputs, st, team, side, protect=(player,))
        if drop is None:
            return False
        st.owner[drop] = -1
    st.owner[player] = team
    st.budgets[team] -= price
    st.spent[team] += price
    st.adds += 1
    return True


def _trim_returns(inputs: SimInputs, st: SimState) -> None:
    """After OUT clocks tick down, trim any roster side back to its legal
    size (drop worst by remaining value) — the IL slot closes on return."""
    for t in range(len(inputs.teams)):
        for s in (0, 1):
            while _side_count(inputs, st, t, s) > _allowed_size(inputs, st, t, s):
                drop = _worst_drop(inputs, st, t, s)
                if drop is None:
                    break
                st.owner[drop] = -1


# ── Projected finals (decision-time view, projection means) ────────────────

def project_finals(inputs: SimInputs, st: SimState) -> np.ndarray:
    """
    (n_teams, N_COMP) expected FINAL component totals: banked so far plus
    each owned active player's remaining healthy weeks at his mean weekly
    rate (projection means, not the rollout's latent talent — bots see what
    real managers see).
    """
    proj = st.banked.copy()
    rem = inputs.W - st.week
    if rem <= 0:
        return proj
    # Projected active lineup per side: top SGP among ALL owned (OUT players
    # return, so they stay lineup-eligible and count their healthy tail).
    # Fully vectorized per side (this is the sweep's hot path).
    for t in range(len(inputs.teams)):
        own = np.where(st.owner == t)[0]
        if own.size == 0:
            continue
        for s, spots in ((0, inputs.bat_spots), (1, inputs.pit_spots)):
            sel = own[inputs.side[own] == s]
            if sel.size == 0:
                continue
            sel = sel[np.argsort(-inputs.sgp[sel])][:spots]
            hw = np.clip(rem - st.out_weeks[sel], 0, rem).astype(float)
            sel = sel[hw > 0]
            if sel.size == 0:
                continue
            proj[t] += ((inputs.stats[sel] * inputs.k_anchor[sel])
                        * (hw[hw > 0] / inputs.W)[:, None]).sum(axis=0)
    return proj


# ── Phase 2 pure helpers (spread, pressure, dead categories) ────────────────

def _rel_spread(stats: np.ndarray) -> np.ndarray:
    """
    Relative outcome spread per player under the sim's own noise model:
    for each nonzero component, sqrt(projection-error SD^2 + season luck
    variance) divided by the component mean, averaged across that player's
    nonzero components. Low-volume players (call-ups, speculative closers)
    score high because the SD floors and the Poisson-luck term dominate
    small totals. Returns (n,) in roughly [0.05, 1.5].
    """
    stats = np.atleast_2d(stats)
    n = stats.shape[0]
    rel = np.full((n, N_COMP), np.nan)
    for c in COUNT_COMPS:
        v = stats[:, CI[c]]
        sd_proj = np.maximum(_CV_FLOOR * v, _SD_MIN_COUNT)
        tot = np.sqrt(sd_proj ** 2 + _LUCK_OVERDISP * np.maximum(v, 0.0))
        rel[:, CI[c]] = np.where(v > 1e-9, tot / np.maximum(v, 1e-9), np.nan)
    ab = stats[:, CI["ab"]]
    ip = stats[:, CI["ip"]]
    h = stats[:, CI["h"]]
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.clip(np.where(ab > 0, h / np.maximum(ab, 1e-9), 0.0), 0.0, 1.0)
        tot_h = np.sqrt((_AVG_SD_FLOOR * ab) ** 2 + ab * p * (1.0 - p))
        rel[:, CI["h"]] = np.where(h > 1e-9, tot_h / np.maximum(h, 1e-9), np.nan)
        er = stats[:, CI["er"]]
        tot_er = np.sqrt((_ERA_SD_FLOOR * ip / 9.0) ** 2
                         + _LUCK_OVERDISP * np.maximum(er, 0.0))
        rel[:, CI["er"]] = np.where(er > 1e-9, tot_er / np.maximum(er, 1e-9),
                                    np.nan)
        wn = stats[:, CI["whipnum"]]
        tot_wn = np.sqrt((_WHIP_SD_FLOOR * ip) ** 2
                         + _LUCK_OVERDISP * np.maximum(wn, 0.0))
        rel[:, CI["whipnum"]] = np.where(wn > 1e-9,
                                         tot_wn / np.maximum(wn, 1e-9), np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        out = np.nanmean(rel, axis=1)
    return np.clip(np.nan_to_num(out, nan=0.0), 0.0, 1.5)


def _pressure(pts: np.ndarray, team: int, week: int, W: int,
              scale: float = DESPERATION_SCALE) -> float:
    """
    Signed desperation for one team: positive when trailing (gap to the
    leader), negative when leading (margin over 2nd place). Grows as weeks
    remaining shrink (a 15-point gap in week 20 is more desperate than the
    same gap in week 12). Clipped to [-1.5, 1.5].
    """
    pts = np.asarray(pts, dtype=float)
    others = np.delete(pts, team)
    gap = float(others.max() - pts[team])
    rem = max(W - week, 1)
    time_mult = float(np.sqrt(W / rem))
    return float(np.clip(gap / scale * time_mult, -1.5, 1.5))


def _dead_categories(proj_cats: np.ndarray, team: int, rem_frac: float,
                     reach_mult: float = DEAD_CAT_REACH) -> np.ndarray:
    """
    Boolean (10,) mask of categories where `team` is mathematically dead for
    GAINING points: the gap to the nearest team above exceeds a crude
    reachability bound (reach_mult x remaining-season fraction x league
    range in that category). Categories the team already leads are never
    marked dead (they can still be defended).
    """
    dead = np.zeros(len(CATS), dtype=bool)
    for j, c in enumerate(CATS):
        v = proj_cats[:, j]
        mine = v[team]
        rng_ = float(v.max() - v.min())
        if rng_ <= 0:
            continue
        better = (v < mine) if c in INVERSE_CATS else (v > mine)
        better[team] = False
        if not better.any():
            continue
        gap_next = float(np.abs(v[better] - mine).min())
        dead[j] = gap_next > reach_mult * rem_frac * rng_
    return dead


# ── Bot policies (plan §3.3) ─────────────────────────────────────────────────

class BotPolicy:
    name = "base"
    # Phase 3: whether this manager works the trade phones at all. Teams
    # with trades=False neither propose nor accept (plan §3.2 step 4 runs
    # for "non-passive" teams only).
    trades = True

    def propose_bids(self, inputs: SimInputs, st: SimState, team: int,
                     ctx: dict) -> list[tuple[int, int]]:
        """Return [(player_idx, bid_amount)] with at most 2 entries."""
        raise NotImplementedError

    def trade_accept(self, delta: float, spread_gain: float,
                     pressure: float) -> bool:
        """Phase 3 acceptance gate: say yes iff this side's own marginal
        standings-points gain clears the documented threshold. `spread_gain`
        is the swap's team-outcome-spread change (see _swap_spread_gain);
        the base manager ignores it."""
        return delta >= TRADE_ACCEPT_PTS


def _conservative_trade_accept(delta: float, spread_gain: float) -> bool:
    """Shared VarianceMin / Defend (lead-protecting) gate: accept only
    variance-reducing trades that clear the bar, or trades so clearly
    positive that the extra spread is worth carrying."""
    return ((delta >= TRADE_ACCEPT_PTS and spread_gain <= 0.0)
            or delta >= TRADE_CLEAR_PTS)


class PassiveBot(BotPolicy):
    """Bids only to replace a rostered player who is OUT (plan §3.3).
    Passive managers do not work trades either."""
    name = "passive"
    trades = False

    def propose_bids(self, inputs, st, team, ctx):
        out_own = np.where((st.owner == team) & (st.out_weeks > 0))[0]
        if out_own.size == 0 or st.budgets[team] < BID_MIN:
            return []
        # Cover up to two OUT players, most valuable first. Teams spread
        # deterministically across the top candidates (team-index offset)
        # so twelve passive bots do not all collide on the same FA.
        order = out_own[np.argsort(-inputs.sgp[out_own])][:2]
        bids: list[tuple[int, int]] = []
        left = int(st.budgets[team])
        for hurt in order:
            side = int(inputs.side[hurt])
            cands = ctx["cand_bat"] if side == 0 else ctx["cand_pit"]
            cands = [c for c in cands if all(c != b[0] for b in bids)]
            if not cands or left < BID_MIN:
                continue
            pick = int(cands[min(team % 3, len(cands) - 1)])
            bid = int(np.clip(round(inputs.prices[pick, st.week, 0]),
                              BID_MIN, left))
            bids.append((pick, bid))
            left -= bid
        return bids


def _replacement_bid(inputs, st, team, ctx,
                     bids: list[tuple[int, int]]) -> None:
    """Append a passive-style injury-replacement bid (at the p25 clearing
    price) when a rostered player is OUT and a bid slot remains. Shared by
    the greedy family and the Defend policy; mutates `bids` in place."""
    out_own = np.where((st.owner == team) & (st.out_weeks > 0))[0]
    if out_own.size == 0 or len(bids) >= 2:
        return
    s = int(inputs.side[out_own[np.argmax(inputs.sgp[out_own])]])
    cands = ctx["cand_bat"] if s == 0 else ctx["cand_pit"]
    cands = [c for c in cands if all(c != b[0] for b in bids)]
    if not cands:
        return
    left = st.budgets[team] - sum(a for _, a in bids)
    if left < BID_MIN:
        return
    c = int(cands[0])
    amt = int(np.clip(round(inputs.prices[c, st.week, 0]), BID_MIN, left))
    bids.append((c, amt))


def _candidate_deltas_by_cat(inputs, st, team, ctx, side, cands,
                             base_by_cat, others):
    """(len(cands), 10) marginal points by category if `team` adds each
    candidate (candidate replaces the team's worst same-side player unless an
    OUT player has freed a temporary IL slot). Returns None when no legal
    drop exists. Also returns the (len(cands), N_COMP) new component rows."""
    rem_after = inputs.W - st.week
    rem = max(rem_after, 1)
    if _side_count(inputs, st, team, side) < _allowed_size(inputs, st, team,
                                                           side):
        drop_contrib = np.zeros(N_COMP)      # free IL slot: no drop cost
    else:
        drop = _worst_drop(inputs, st, team, side)
        if drop is None:
            return None, None
        drop_healthy = float(np.clip(rem - st.out_weeks[drop], 0, rem))
        drop_contrib = (inputs.stats[drop] * inputs.k_anchor[drop]
                        * min(drop_healthy, rem_after) / inputs.W)
    cand_contrib = (inputs.stats[cands] * inputs.k_anchor[cands]
                    * (rem_after / inputs.W))
    new_comp = (ctx["proj_comp"][team][None, :] + cand_contrib
                - drop_contrib[None, :])
    d_by_cat = (points_vs_others_by_cat(comps_to_cats(new_comp), others)
                - base_by_cat[None, :])
    return d_by_cat, new_comp


class GreedyPointsBot(BotPolicy):
    """
    Weekly: bid on the FA with the highest marginal standings points for this
    team (candidate replaces the team's worst same-side player), bid =
    clearing p50 scaled by desperation (points behind the leader) and budget
    fraction, capped by the remaining budget. Adds a small passive
    replacement bid when a rostered player is OUT. (plan §3.3 Greedy-Points)

    Phase 2 subclass hooks: _score (target choice), _accept (bid gate),
    _desperation (bid sizing), _max_spend (pacing cap on the main bid).
    """
    name = "greedy"

    def __init__(self, min_delta: float = GREEDY_MIN_DELTA,
                 aggression: float = 1.0):
        self.min_delta = min_delta
        self.aggression = aggression

    # ── Subclass hooks ────────────────────────────────────────────────────
    def _max_spend(self, inputs, st, team) -> int:
        """Cap on this week's MAIN bid (pacing subclasses hold reserves).
        The injury-replacement bid is exempt: real managers cover injuries
        regardless of their pacing plan."""
        return int(st.budgets[team])

    def _score(self, d_by_cat, cands, inputs, st, team, ctx) -> np.ndarray:
        """Target-choice score per candidate; the base bot scores pure mean
        marginal points."""
        return d_by_cat.sum(axis=1)

    def _accept(self, score: float, delta: float) -> bool:
        return delta >= self.min_delta

    def _desperation(self, inputs, st, team, ctx) -> float:
        pts = ctx["pts"]
        return float(np.clip((pts.max() - pts[team]) / DESPERATION_SCALE,
                             0.0, 1.0))

    # ── Shared bidding logic ──────────────────────────────────────────────
    def propose_bids(self, inputs, st, team, ctx):
        if st.budgets[team] < BID_MIN:
            return []
        proj = ctx["proj_cats"]                      # (T, 10) category values
        others = np.delete(proj, team, axis=0)
        rem_after = inputs.W - st.week   # pickup plays from THIS week (Monday run)
        if rem_after <= 0:
            return []

        base_by_cat = points_vs_others_by_cat(proj[team][None, :], others)[0]
        best_player, best_delta, best_score = -1, 0.0, -np.inf
        for s, cands in ((0, ctx["cand_bat"]), (1, ctx["cand_pit"])):
            if cands.size == 0:
                continue
            d_by_cat, _ = _candidate_deltas_by_cat(inputs, st, team, ctx, s,
                                                   cands, base_by_cat, others)
            if d_by_cat is None:
                continue
            scores = self._score(d_by_cat, cands, inputs, st, team, ctx)
            j = int(np.argmax(scores))
            if scores[j] > best_score:
                best_score = float(scores[j])
                best_delta = float(d_by_cat[j].sum())
                best_player = int(cands[j])

        bids: list[tuple[int, int]] = []
        cap = min(int(st.budgets[team]), self._max_spend(inputs, st, team))
        if (best_player >= 0 and cap >= BID_MIN
                and self._accept(best_score, best_delta)):
            desperation = self._desperation(inputs, st, team, ctx)
            budget_frac = st.budgets[team] / 100.0
            p50 = inputs.prices[best_player, st.week, 1]
            raw = p50 * (0.8 + 0.8 * desperation) * (0.6 + 0.8 * budget_frac)
            raw *= self.aggression
            bid = int(np.clip(round(raw), BID_MIN, cap))
            bids.append((best_player, bid))

        # Injury replacement (passive-style second bid) if someone is OUT.
        _replacement_bid(inputs, st, team, ctx, bids)
        return bids


class VarianceSeekerBot(GreedyPointsBot):
    """
    Trailer behavior (plan §3.3 Variance-Seeker): the deeper a team trails
    and the fewer weeks remain, the more it overweights high-spread targets
    (call-ups, speculative closers: high relative outcome spread under the
    sim's own noise model) and ignores gains in categories where it is
    mathematically dead. When leading, the same signed pressure makes it
    prefer LOW-spread targets. Bid sizing uses the same pressure.
    """
    name = "variance"

    def __init__(self, min_delta: float = GREEDY_MIN_DELTA,
                 aggression: float = 1.0,
                 spread_weight: float = VS_SPREAD_WEIGHT):
        super().__init__(min_delta, aggression)
        self.spread_weight = spread_weight

    def _score(self, d_by_cat, cands, inputs, st, team, ctx):
        pr = _pressure(ctx["pts"], team, st.week, inputs.W)
        d = d_by_cat
        if pr > 0:
            # ctx is rebuilt every tick, so a per-tick memo is safe; several
            # variance bots share the scan across their two sides.
            cache = ctx.setdefault("_dead_cache", {})
            dead = cache.get(team)
            if dead is None:
                rem_frac = max(inputs.W - st.week, 1) / inputs.W
                dead = _dead_categories(ctx["proj_cats"], team, rem_frac)
                cache[team] = dead
            if dead.any():
                d = d.copy()
                # no credit for gains in dead categories (losses still count)
                d[:, dead] = np.minimum(d[:, dead], 0.0)
        spread = ctx.get("spread")
        bonus = (self.spread_weight * pr * spread[cands]
                 if spread is not None else 0.0)
        return d.sum(axis=1) + bonus

    def _accept(self, score, delta):
        # A desperate trailer takes a small mean-points hit for a gamble;
        # the score (spread-adjusted) still has to clear the usual bar.
        return score >= self.min_delta and delta >= -VS_DELTA_TOLERANCE

    def _desperation(self, inputs, st, team, ctx):
        return float(np.clip(_pressure(ctx["pts"], team, st.week, inputs.W),
                             0.0, 1.0))

    def trade_accept(self, delta, spread_gain, pressure):
        # A desperate trailer accepts a mean-losing but spread-increasing
        # consolidation, scaled by its pressure term and bounded by
        # VS_TRADE_TOLERANCE (Phase 3 spec). When leading, the base rule.
        if pressure > 0:
            score = delta + VS_SPREAD_WEIGHT * min(pressure, 1.0) * spread_gain
            return score >= TRADE_ACCEPT_PTS and delta >= -VS_TRADE_TOLERANCE
        return super().trade_accept(delta, spread_gain, pressure)


class VarianceMinBot(GreedyPointsBot):
    """
    Trade Winds 'VarianceMin' policy (plan §3.4): prefer low-spread,
    high-floor targets, and spend BID_MIN on cheap bench depth at the
    thinnest side (the Phase 1 ablation showed bench depth is what the
    static forecast misprices, so $1 depth bids are the cheapest insurance).
    """
    name = "var_min"

    def __init__(self, min_delta: float = GREEDY_MIN_DELTA,
                 aggression: float = 1.0,
                 spread_weight: float = VMIN_SPREAD_WEIGHT):
        super().__init__(min_delta, aggression)
        self.spread_weight = spread_weight

    def _score(self, d_by_cat, cands, inputs, st, team, ctx):
        spread = ctx.get("spread")
        pen = (self.spread_weight * spread[cands]
               if spread is not None else 0.0)
        return d_by_cat.sum(axis=1) - pen

    def propose_bids(self, inputs, st, team, ctx):
        bids = super().propose_bids(inputs, st, team, ctx)
        if len(bids) >= 2:
            return bids
        left = int(st.budgets[team]) - sum(a for _, a in bids)
        if left < BID_MIN:
            return bids
        # Thinnest side: fewest healthy owned players beyond the active spots.
        surplus = []
        for s, spots in ((0, inputs.bat_spots), (1, inputs.pit_spots)):
            healthy = int(((st.owner == team) & (inputs.side == s)
                           & (st.out_weeks == 0)).sum())
            surplus.append(healthy - spots)
        s = int(np.argmin(surplus))
        cands = ctx["cand_bat"] if s == 0 else ctx["cand_pit"]
        cands = [int(c) for c in cands if all(c != b[0] for b in bids)]
        if not cands:
            return bids
        spread = ctx.get("spread")
        pick = (min(cands, key=lambda c: spread[c]) if spread is not None
                else cands[0])
        bids.append((pick, BID_MIN))
        return bids

    def trade_accept(self, delta, spread_gain, pressure):
        return _conservative_trade_accept(delta, spread_gain)


class PacedGreedyBot(GreedyPointsBot):
    """
    Greedy targeting with a FAAB spend-down schedule (plan §3.4 pacing
    variants; with schedule='linear' this is also the plan §3.3 Budget-Pacer
    opponent class). The schedule caps the MAIN bid so the budget never
    falls below a glidepath floor; injury replacements are exempt.

      linear:  floor decays linearly to 0 at the season end
      front:   floor decays quadratically (spend early while the wire is rich)
      reserve: hold RESERVE_FRAC of the starting budget until
               RESERVE_RELEASE_WEEKS remain, then spend freely
    """

    def __init__(self, schedule: str = "linear",
                 min_delta: float = GREEDY_MIN_DELTA,
                 aggression: float = 1.0):
        super().__init__(min_delta, aggression)
        if schedule not in ("linear", "front", "reserve"):
            raise ValueError(f"unknown pacing schedule: {schedule!r}")
        self.schedule = schedule
        self.name = f"pace_{schedule}"

    def _max_spend(self, inputs, st, team):
        b0 = int(inputs.init_budgets[team])
        rem_next = max(inputs.W - st.week - 1, 0)
        if self.schedule == "linear":
            floor = b0 * rem_next / inputs.W
        elif self.schedule == "front":
            floor = b0 * (rem_next / inputs.W) ** 2
        else:  # reserve
            floor = (RESERVE_FRAC * b0
                     if (inputs.W - st.week) > RESERVE_RELEASE_WEEKS else 0.0)
        return max(int(st.budgets[team] - np.ceil(floor)), 0)


class NoTradesGreedyBot(GreedyPointsBot):
    """Trade Winds 'no_trades' variant (Phase 3): standard greedy wire
    behavior but never proposes or accepts a trade; prices what never
    answering the phone costs."""
    name = "no_trades"
    trades = False


def _top_threat_scan(inputs, st, team, ctx,
                     n_rivals: int = DEFEND_N_RIVALS
                     ) -> Optional[tuple[float, int, int]]:
    """
    Cheap deterministic scan for the single rival wire move that hurts
    `team` most this week: for each of the nearest rivals by projected
    points, find that rival's best marginal-points target (the move a greedy
    rival would actually make) and measure the damage to `team`'s projected
    tie-split points. Returns (damage, rival_idx, player_idx) or None.
    """
    cats = ctx["proj_cats"]
    pts = ctx["pts"]
    T = len(inputs.teams)
    others_ix = np.array([t for t in range(T) if t != team])
    others = cats[others_ix]
    base_my = points_vs_others(cats[team][None, :], others)[0]
    rivals = sorted((t for t in range(T) if t != team),
                    key=lambda t: abs(float(pts[t] - pts[team])))[:n_rivals]
    best: Optional[tuple[float, int, int]] = None
    for t in rivals:
        t_others = np.delete(cats, t, axis=0)
        t_base = points_vs_others_by_cat(cats[t][None, :], t_others)[0]
        t_best: Optional[tuple[float, int, np.ndarray]] = None
        for s, cands in ((0, ctx["cand_bat"]), (1, ctx["cand_pit"])):
            if cands.size == 0:
                continue
            d_by_cat, new_comp = _candidate_deltas_by_cat(
                inputs, st, t, ctx, s, cands, t_base, t_others)
            if d_by_cat is None:
                continue
            gains = d_by_cat.sum(axis=1)
            j = int(np.argmax(gains))
            if t_best is None or gains[j] > t_best[0]:
                t_best = (float(gains[j]), int(cands[j]), new_comp[j])
        if t_best is None or t_best[0] < GREEDY_MIN_DELTA:
            continue     # the rival has no move worth making
        new_others = others.copy()
        row = int(np.where(others_ix == t)[0][0])
        new_others[row] = comps_to_cats(t_best[2][None, :])[0]
        damage = float(base_my
                       - points_vs_others(cats[team][None, :], new_others)[0])
        if best is None or damage > best[0]:
            best = (damage, t, t_best[1])
    return best


class DefendBot(BotPolicy):
    """
    Trade Winds 'Defend' policy (plan §3.4): each week, find the rival wire
    move that would hurt this team most (deterministic scan of the nearest
    rivals' best targets) and preempt it at one unit above the p90 clearing
    price, if affordable. Preemption is allowed at negative standalone EV
    (plan §1.4). Otherwise sits, except for injury replacement.
    """
    name = "defend"

    def __init__(self, min_damage: float = DEFEND_MIN_DAMAGE,
                 n_rivals: int = DEFEND_N_RIVALS):
        self.min_damage = min_damage
        self.n_rivals = n_rivals

    def propose_bids(self, inputs, st, team, ctx):
        if st.budgets[team] < BID_MIN or inputs.W - st.week <= 0:
            return []
        bids: list[tuple[int, int]] = []
        best = _top_threat_scan(inputs, st, team, ctx, self.n_rivals)
        if best is not None and best[0] >= self.min_damage:
            cand = best[2]
            bid = int(np.ceil(inputs.prices[cand, st.week, 2])) + 1
            if BID_MIN <= bid <= st.budgets[team]:   # preempt only if affordable
                bids.append((cand, bid))
        _replacement_bid(inputs, st, team, ctx, bids)
        return bids

    def trade_accept(self, delta, spread_gain, pressure):
        # Defend is a lead-protecting policy: same conservative gate as
        # VarianceMin (Phase 3 spec: "VarianceMin/lead policies accept only
        # variance-reducing or clearly positive trades").
        return _conservative_trade_accept(delta, spread_gain)


# ── Phase 3: the trade round (plan §3.2 step 4, §1.6) ───────────────────────

def trade_deadline_date(year: int) -> date:
    """Last calendar day trades are legal, inclusive (bylaws General Rule
    12: 'permissible from Draft Day until midnight on August 31st')."""
    return date(year, *TRADE_DEADLINE)


# Categories used for surplus/need MATCHING when constructing offers:
# counting categories only, where 'this player carries this category' is
# well defined by his stat line. Rate categories (avg/era/whip) still count
# fully in the acceptance evaluation (a proposed pitcher swap shows its ERA
# and WHIP effect in the exact marginal-points delta); they just do not
# drive partner/player selection.
_SHOP_CAT_IX = tuple(CATS.index(c) for c in COUNT_COMPS)
_CAT_COMP = {c: c for c in COUNT_COMPS}


@dataclass
class TradeOffer:
    proposer: int
    partner: int
    give: tuple[int, ...]        # player idx leaving the proposer
    get: tuple[int, ...]         # player idx leaving the partner
    delta_proposer: float        # exact marginal points (joint recompute)
    delta_partner: float
    give_cats: tuple[str, ...]   # partner needs the proposer's surplus fills
    get_cats: tuple[str, ...]    # proposer needs the partner's surplus fills


def _surplus_need(pts_by_cat: np.ndarray, team: int
                  ) -> tuple[np.ndarray, np.ndarray]:
    """(surplus_mask, need_mask) over CATS from per-category tie-split
    points vs the field (plan machinery: roto_points_matrix rows)."""
    T = pts_by_cat.shape[0]
    pts = pts_by_cat[team]
    return pts >= T - SURPLUS_PTS_MARGIN, pts <= NEED_PTS_FRAC * T


def _tradeable(inputs: SimInputs, st: SimState, team: int) -> np.ndarray:
    """Healthy owned players (OUT players are neither shopped nor asked
    for; real deadline deals for IL bats exist but are out of scope)."""
    return np.where((st.owner == team) & (st.out_weeks == 0))[0]


def _top_contributors(inputs: SimInputs, st: SimState, team: int,
                      cat_ix: Sequence[int], k: int = N_SHOP) -> list[int]:
    """Up to k of the team's biggest remaining-season contributors in the
    given (counting) categories: the shoppable / complementary shortlist."""
    own = _tradeable(inputs, st, team)
    if own.size == 0:
        return []
    vals = inputs.stats[own] * inputs.k_anchor[own]
    picks: list[int] = []
    for j in cat_ix:
        col = CI[_CAT_COMP[CATS[j]]]
        col_vals = vals[:, col]
        for o in np.argsort(-col_vals)[:2]:
            if col_vals[o] <= 0:
                break
            i = int(own[o])
            if i not in picks:
                picks.append(i)
    return picks[:k]


def _proj_comp_for_roster(inputs: SimInputs, st: SimState, team: int,
                          own: np.ndarray) -> np.ndarray:
    """Projected FINAL components for `team` owning exactly `own`: a full
    lineup re-run (top SGP per side among all owned, healthy-week
    weighting); the same rule project_finals applies per team."""
    proj = st.banked[team].copy()
    rem = inputs.W - st.week
    if rem <= 0 or own.size == 0:
        return proj
    for s, spots in ((0, inputs.bat_spots), (1, inputs.pit_spots)):
        sel = own[inputs.side[own] == s]
        if sel.size == 0:
            continue
        sel = sel[np.argsort(-inputs.sgp[sel])][:spots]
        hw = np.clip(rem - st.out_weeks[sel], 0, rem).astype(float)
        sel = sel[hw > 0]
        if sel.size == 0:
            continue
        proj += ((inputs.stats[sel] * inputs.k_anchor[sel])
                 * (hw[hw > 0] / inputs.W)[:, None]).sum(axis=0)
    return proj


def _eval_swap(inputs: SimInputs, st: SimState, ctx: dict, a: int, b: int,
               give: Sequence[int], get: Sequence[int]
               ) -> tuple[float, float, np.ndarray, np.ndarray]:
    """
    Exact both-sides evaluation of a swap: both lineups re-run, and each
    side's delta measured against a field that includes the OTHER side's
    new line (strengthening your trade partner costs you points too).
    Returns (delta_a, delta_b, cats_a, cats_b).
    """
    give = np.asarray(give, dtype=int)
    get = np.asarray(get, dtype=int)
    own_a = np.where(st.owner == a)[0]
    own_b = np.where(st.owner == b)[0]
    new_a = np.concatenate([own_a[~np.isin(own_a, give)], get])
    new_b = np.concatenate([own_b[~np.isin(own_b, get)], give])
    cats_a = comps_to_cats(_proj_comp_for_roster(inputs, st, a, new_a))[0]
    cats_b = comps_to_cats(_proj_comp_for_roster(inputs, st, b, new_b))[0]
    cats = ctx["proj_cats"]

    oa = np.delete(cats, a, axis=0)
    na = oa.copy()
    na[b - (1 if b > a else 0)] = cats_b
    delta_a = (points_vs_others(cats_a[None, :], na)[0]
               - points_vs_others(cats[a][None, :], oa)[0])

    ob = np.delete(cats, b, axis=0)
    nb = ob.copy()
    nb[a - (1 if a > b else 0)] = cats_a
    delta_b = (points_vs_others(cats_b[None, :], nb)[0]
               - points_vs_others(cats[b][None, :], ob)[0])
    return float(delta_a), float(delta_b), cats_a, cats_b


def _swap_spread_gain(spread: np.ndarray, out_ids: Sequence[int],
                      in_ids: Sequence[int]) -> float:
    """
    Team outcome-spread change for the side shipping `out_ids` and receiving
    `in_ids`. Per-player relative spreads (ctx['spread']) plus a freed-slot
    term: an uneven swap that shrinks the roster frees a slot the manager
    refills with a typical high-spread wire flyer, which is exactly how a
    2-for-1 consolidation raises a trailer's outcome spread even when the
    incoming star is individually steady.
    """
    return (float(spread[list(in_ids)].sum() - spread[list(out_ids)].sum())
            + (len(out_ids) - len(in_ids)) * TRADE_FREED_SLOT_SPREAD)


def _candidate_offers(inputs: SimInputs, st: SimState, pts_by_cat: np.ndarray,
                      a: int, b: int
                      ) -> tuple[list[tuple[tuple[int, ...], tuple[int, ...]]],
                                 tuple[str, ...], tuple[str, ...]]:
    """
    Structured candidate swaps from proposer `a` to partner `b`: my
    surplus-category player for your surplus-category player where each
    side's need matches the other's surplus (mirrors the roster_advisor
    shop-targets logic). Shapes: 1-for-1 over the top-N_SHOP cross-product
    plus one 2-for-1 each way. Hard-capped by construction.
    """
    sa, na = _surplus_need(pts_by_cat, a)
    sb, nb = _surplus_need(pts_by_cat, b)
    give_cats = [j for j in _SHOP_CAT_IX if sa[j] and nb[j]]
    get_cats = [j for j in _SHOP_CAT_IX if sb[j] and na[j]]
    if not give_cats or not get_cats:
        return [], (), ()
    gives = _top_contributors(inputs, st, a, give_cats)
    gets = _top_contributors(inputs, st, b, get_cats)
    if not gives or not gets:
        return [], (), ()
    combos: list[tuple[tuple[int, ...], tuple[int, ...]]] = [
        ((gi,), (gj,)) for gi in gives for gj in gets]
    if len(gives) >= 2:                       # consolidation: give 2, get 1
        combos.append(((gives[0], gives[1]), (gets[0],)))
    if len(gets) >= 2:                        # expansion: give 1, get 2
        combos.append(((gives[0],), (gets[0], gets[1])))
    return (combos, tuple(CATS[j] for j in give_cats),
            tuple(CATS[j] for j in get_cats))


def _screen_offers(inputs: SimInputs, st: SimState, ctx: dict, a: int, b: int,
                   combos: Sequence[tuple]) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized approximate deltas for all combos (straight contribution
    swap, no lineup re-run, partner change not cross-applied). Used only to
    rank; survivors get the exact _eval_swap."""
    scale = max(inputs.W - st.week, 0) / inputs.W
    contrib = inputs.stats * inputs.k_anchor
    cats = ctx["proj_cats"]
    oa = np.delete(cats, a, axis=0)
    ob = np.delete(cats, b, axis=0)
    base_a = points_vs_others(cats[a][None, :], oa)[0]
    base_b = points_vs_others(cats[b][None, :], ob)[0]
    rows_a = np.empty((len(combos), N_COMP))
    rows_b = np.empty((len(combos), N_COMP))
    for m, (give, get) in enumerate(combos):
        dg = contrib[list(give)].sum(axis=0) * scale
        dr = contrib[list(get)].sum(axis=0) * scale
        rows_a[m] = ctx["proj_comp"][a] - dg + dr
        rows_b[m] = ctx["proj_comp"][b] - dr + dg
    da = points_vs_others(comps_to_cats(rows_a), oa) - base_a
    db = points_vs_others(comps_to_cats(rows_b), ob) - base_b
    return da, db


def _best_offer(inputs: SimInputs, st: SimState,
                policies: Sequence[BotPolicy], ctx: dict,
                pts_by_cat: np.ndarray, proposer: int,
                exclude: np.ndarray) -> Optional[TradeOffer]:
    """
    The proposer's best mutually-acceptable offer this week, or None.
    Deterministic (no rng): partner choice scans the TRADE_PARTNERS_SCANNED
    counterparties whose needs best complement the proposer's surplus (and
    vice versa); candidates are screened vectorized and only the top
    TRADE_EXACT_TOP get the exact both-sides evaluation and the two
    policies' trade_accept gates.
    """
    T = len(inputs.teams)
    sa, na = _surplus_need(pts_by_cat, proposer)
    scored: list[tuple[int, int]] = []
    for p in range(T):
        if p == proposer or exclude[p] or not policies[p].trades:
            continue
        sp, np_ = _surplus_need(pts_by_cat, p)
        fwd = sum(1 for j in _SHOP_CAT_IX if sa[j] and np_[j])
        back = sum(1 for j in _SHOP_CAT_IX if sp[j] and na[j])
        if fwd >= 1 and back >= 1:
            scored.append((fwd + back, p))
    scored.sort(key=lambda s: (-s[0], s[1]))
    spread = ctx["spread"]
    pr_prop = _pressure(ctx["pts"], proposer, st.week, inputs.W)
    for _, p in scored[:TRADE_PARTNERS_SCANNED]:
        combos, gcats, rcats = _candidate_offers(inputs, st, pts_by_cat,
                                                 proposer, p)
        if not combos:
            continue
        da, db = _screen_offers(inputs, st, ctx, proposer, p, combos)
        order = np.argsort(-np.minimum(da, db))
        pr_part = _pressure(ctx["pts"], p, st.week, inputs.W)
        for m in order[:TRADE_EXACT_TOP]:
            if min(da[m], db[m]) < TRADE_ACCEPT_PTS - TRADE_SCREEN_SLACK:
                break
            give, get = combos[m]
            d_a, d_b, _, _ = _eval_swap(inputs, st, ctx, proposer, p,
                                        give, get)
            sg_a = _swap_spread_gain(spread, give, get)
            sg_b = _swap_spread_gain(spread, get, give)
            if not policies[proposer].trade_accept(d_a, sg_a, pr_prop):
                continue
            if not policies[p].trade_accept(d_b, sg_b, pr_part):
                continue
            return TradeOffer(proposer, p, tuple(int(i) for i in give),
                              tuple(int(i) for i in get), d_a, d_b,
                              gcats, rcats)
    return None


def _apply_swap(inputs: SimInputs, st: SimState, a: int, b: int,
                give: Sequence[int], get: Sequence[int]) -> None:
    """Move the players and restore roster legality: an uneven swap can push
    a side over its legal size, in which case the worst same-side player is
    dropped to the wire (the bylaws' 'internal moves' requirement, resolved
    the same way a waiver add resolves it). A side left UNDER its base size
    simply fields fewer players until the bidding round backfills."""
    for i in give:
        st.owner[i] = b
    for i in get:
        st.owner[i] = a
    for t in (a, b):
        for s in (0, 1):
            while _side_count(inputs, st, t, s) > _allowed_size(inputs, st,
                                                                t, s):
                drop = _worst_drop(inputs, st, t, s)
                if drop is None:
                    break
                st.owner[drop] = -1


def _trade_round(inputs: SimInputs, st: SimState,
                 policies: Sequence[BotPolicy], ctx: dict) -> None:
    """
    One weekly trade round (plan §3.2 step 4). Enforces the league deadline
    (bylaws General Rule 12: no trades after midnight August 31; the August
    31 Monday tick is the last legal one). Each non-passive team works the
    phones with probability TRADE_PROPOSE_PROB (the dampener calibrated to
    the observed ~1.26 trades/week); a team completes at most one trade per
    week.

    RNG DISCIPLINE: all randomness here comes from st.trade_rng, a separate
    seeded stream. The main st.rng path is untouched, so trades-off runs
    reproduce Phase 2 bit-for-bit and CRN pairing survives trades-on. The
    per-week trade_rng consumption is fixed-size (one uniform per team plus
    one permutation) so trades-on cells stay paired across policies too.
    """
    if inputs.week_dates[st.week] > trade_deadline_date(inputs.year):
        return
    T = len(inputs.teams)
    rng = st.trade_rng
    u = rng.random(T)
    order = rng.permutation(T)
    pts_by_cat = roto_points_matrix(ctx["proj_cats"])
    exclude = np.zeros(T, dtype=bool)
    for t in order:
        t = int(t)
        if exclude[t] or not policies[t].trades or u[t] >= TRADE_PROPOSE_PROB:
            continue
        offer = _best_offer(inputs, st, policies, ctx, pts_by_cat, t, exclude)
        if offer is None:
            continue
        _apply_swap(inputs, st, offer.proposer, offer.partner,
                    offer.give, offer.get)
        exclude[offer.proposer] = exclude[offer.partner] = True
        st.n_trades += 1
        st.trades_by_week[st.week] += 1
        # Patch the shared per-tick view so the bidding round (and any
        # further proposer this week) sees the post-trade rosters.
        for team in (offer.proposer, offer.partner):
            own = np.where(st.owner == team)[0]
            ctx["proj_comp"][team] = _proj_comp_for_roster(inputs, st,
                                                           team, own)
        ctx["proj_cats"] = comps_to_cats(ctx["proj_comp"])
        pts_by_cat = roto_points_matrix(ctx["proj_cats"])
        ctx["pts"] = pts_by_cat.sum(axis=1)
        ctx.pop("_dead_cache", None)


# ── The weekly tick + rollout ────────────────────────────────────────────────

def _tick(inputs: SimInputs, st: SimState, policies: Sequence[BotPolicy],
          budget_bumps: Optional[dict] = None,
          callup_rate: float = SYN_CALLUP_RATE,
          trades: bool = False) -> None:
    """One Monday tick: injuries -> wire refresh -> trades -> bidding ->
    accrual.

    Bidding precedes accrual because the real Monday waiver run resolves
    before that week's games: a replacement added Monday plays that week.
    (The plan lists accrual first; the reorder only changes WHEN within the
    tick the pickup starts producing, and matches the league cadence.)
    The Phase 3 trade round runs just before bidding rather than after it
    (plan §3.2 lists it fourth): both act on the same Monday decision view,
    trades are effective on the posting date per the bylaws, and running
    trades first lets the round reuse (and patch) the tick's projection
    context instead of rebuilding it.

    RNG consumption is FIXED-SIZE each week (draws cover the whole player
    universe and a constant synthetic-slot count) so paired rollouts with
    the same seed stay aligned under forced moves / budget perturbations
    (common random numbers). The call-up count comes from one uniform draw
    pushed through the Poisson inverse CDF, so worlds that differ only in
    callup_rate stay CRN-paired too (Phase 2 opponent-world ensembles)."""
    rng = st.rng
    n = len(inputs.names)
    w = st.week

    if budget_bumps:
        for team, delta in budget_bumps.get(w, {}).items():
            st.budgets[team] = max(int(st.budgets[team]) + int(delta), 0)

    # 1) Injury draws (whole universe, fixed size)
    u_inj = rng.random(n)
    u_mf = rng.random(n)
    newly_out = ((st.out_weeks == 0) & st.alive & ~st.immune
                 & (u_inj < inputs.p_week))
    if newly_out.any():
        idx = np.where(newly_out)[0]
        st.immune[idx] = True
        for gi in range(len(inputs.mf_grids)):
            sel = idx[inputs.mf_grid_id[idx] == gi]
            if sel.size == 0:
                continue
            grid = inputs.mf_grids[gi]
            frac = np.interp(u_mf[sel], np.linspace(0, 1, grid.size), grid)
            st.out_weeks[sel] = np.clip(np.round(frac * inputs.W), 1,
                                        inputs.W).astype(np.int16)

    # 2) Wire refresh: spawn call-ups (fixed rng consumption; inverse-CDF
    #    Poisson keeps CRN pairing across worlds with different rates)
    from scipy.stats import poisson as _poisson
    u_call = rng.random()
    n_new = (min(int(_poisson.ppf(u_call, callup_rate)), SYN_MAX_PER_WEEK)
             if callup_rate > 0 else 0)
    tmpl = rng.integers(0, len(inputs.syn_template_pool), SYN_MAX_PER_WEEK)
    jit = rng.uniform(0.65, 1.15, SYN_MAX_PER_WEEK)
    for j in range(n_new):
        if st.syn_next >= n:
            break
        slot = st.syn_next
        src = int(inputs.syn_template_pool[tmpl[j]])
        _spawn_callup(inputs, st, slot, src, float(jit[j]))
        st.syn_next += 1

    # 3) Bidding round (blind first-price; tie to lower standings)
    proj_comp = project_finals(inputs, st)
    proj_cats = comps_to_cats(proj_comp)
    pts = roto_points_matrix(proj_cats).sum(axis=1)
    ctx = {
        "proj_comp": proj_comp,
        "proj_cats": proj_cats,
        "pts": pts,
        "cand_bat": _wire_candidates(inputs, st, 0, N_CAND_BAT),
        "cand_pit": _wire_candidates(inputs, st, 1, N_CAND_PIT),
        # Relative outcome spread per player (Phase 2 variance-aware bots);
        # recomputed per tick because synthetic call-up slots get stats
        # written at spawn time.
        "spread": _rel_spread(inputs.stats),
    }
    if trades:
        _trade_round(inputs, st, policies, ctx)
        pts = ctx["pts"]                 # patched if a trade executed
    all_bids: list[tuple[int, int, int]] = []
    for t, pol in enumerate(policies):
        team_bids = pol.propose_bids(inputs, st, t, ctx)[:2]
        total = sum(a for _, a in team_bids)
        if total > st.budgets[t]:      # enforce budget across the pair
            team_bids = team_bids[:1]
            if team_bids and team_bids[0][1] > st.budgets[t]:
                team_bids = []
        for p, a in team_bids:
            all_bids.append((t, p, a))
    for team, player, amt in resolve_blind_auction(all_bids, pts):
        _execute_add(inputs, st, team, player, amt)

    # 4) Stat accrual for healthy active players (fixed-size luck draws)
    z = rng.standard_normal((n, N_COMP))
    act_all: list[np.ndarray] = []
    team_of: list[int] = []
    for t in range(len(inputs.teams)):
        act = _active_indices(inputs, st, t)
        act_all.append(act)
        team_of.extend([t] * act.size)
    if act_all:
        idx = np.concatenate(act_all).astype(int)
        if idx.size:
            contrib = st.mean_w[idx] + st.sd_w[idx] * z[idx]
            np.add.at(st.banked, np.array(team_of), contrib)

    # 5) OUT clocks tick down; returns close their temporary IL slots.
    st.out_weeks[st.out_weeks > 0] -= 1
    _trim_returns(inputs, st)

    st.week += 1


def _wire_candidates(inputs: SimInputs, st: SimState, side: int,
                     k: int) -> np.ndarray:
    """Top-k healthy wire players by SGP for one side (shared per tick)."""
    idx = np.where((st.owner == -1) & st.alive & (st.out_weeks == 0)
                   & (inputs.side == side))[0]
    if idx.size == 0:
        return idx
    return idx[np.argsort(-inputs.sgp[idx])][:k]


def _spawn_callup(inputs: SimInputs, st: SimState, slot: int, src: int,
                  jitter: float) -> None:
    """Activate a synthetic call-up: clone a template wire player with jitter.

    Mutates the SHARED-shape per-rollout arrays only (eff/mean/sd live on the
    state; sgp/side/stats/prices for synthetic slots are per-rollout copies
    written into the slot columns of the inputs arrays is avoided — instead
    the state keeps its own view)."""
    # Per-rollout writable copies are made lazily on first spawn.
    if not hasattr(st, "_own_arrays"):
        pass
    # side/sgp/stats/prices for the slot: copy the template (inputs arrays
    # are shared across rollouts, so keep slot data on the STATE).
    inputs.side[slot] = inputs.side[src]          # slots are only ever written
    inputs.sgp[slot] = inputs.sgp[src] * jitter   # once per rollout; every
    inputs.stats[slot] = inputs.stats[src] * jitter   # rollout overwrites them
    inputs.k_anchor[slot] = inputs.k_anchor[src]      # before reading (spawn
    inputs.p_week[slot] = inputs.p_week[src]          # happens before any use)
    inputs.mf_grid_id[slot] = inputs.mf_grid_id[src]
    inputs.prices[slot] = inputs.prices[src] * max(jitter, 0.5)
    st.alive[slot] = True
    st.owner[slot] = -1
    st.out_weeks[slot] = 0
    st.eff[slot] = inputs.stats[slot] * inputs.k_anchor[slot]
    st.mean_w[slot] = st.eff[slot] / inputs.W
    # luck sd for the new line
    m, s = _weekly_moments(st.eff[slot][None, :], inputs.W)
    st.sd_w[slot] = s[0]


def final_points(inputs: SimInputs, st: SimState) -> np.ndarray:
    """Final tie-split roto point totals for one finished rollout."""
    comp = np.maximum(st.banked, 0.0)
    comp[:, CI["h"]] = np.minimum(comp[:, CI["h"]], comp[:, CI["ab"]])
    cats = comps_to_cats(comp)
    league_ip = comp[:, CI["ip"]].sum()
    league_ab = comp[:, CI["ab"]].sum()
    pts = roto_points_matrix(cats,
                             void_era_whip=league_ip < IP_MINIMUM,
                             void_avg=league_ab < AB_MINIMUM)
    return pts.sum(axis=1)


def run_rollout(
    inputs: SimInputs,
    policies: Sequence[BotPolicy],
    seed: int,
    forced_moves: Sequence[tuple[int, int, int]] = (),
    budget_bumps: Optional[dict] = None,
    callup_rate: float = SYN_CALLUP_RATE,
    trades: bool = False,
    forced_trades: Sequence[tuple[int, Sequence[int], int,
                                  Sequence[int]]] = (),
) -> dict:
    """
    One full-season rollout. forced_moves: (team, player, price) executed
    before week 0 (used by the threat list). budget_bumps:
    {week_idx: {team_idx: delta_units}} applied at that week's tick start.
    callup_rate: expected synthetic call-ups per week (Phase 2 worlds vary it).
    trades: run the Phase 3 weekly trade round (off by default; the main rng
    stream is identical either way). forced_trades: (team_a, give_a_ids,
    team_b, give_b_ids) swaps executed before week 0 (Ken Brief evaluation).
    Returns {"points": (T,), "spent": (T,), "budgets": (T,), "adds": int,
    "trades": int, "trades_by_week": (W,)}.
    """
    st = SimState(inputs, seed)
    for team, player, price in forced_moves:
        price = int(min(price, st.budgets[team]))
        _execute_add(inputs, st, team, player, price)
    for a, give, b, get in forced_trades:
        _apply_swap(inputs, st, int(a), int(b),
                    tuple(int(i) for i in give), tuple(int(i) for i in get))
    for _ in range(inputs.W):
        _tick(inputs, st, policies, budget_bumps, callup_rate, trades)
    return {"points": final_points(inputs, st), "spent": st.spent.copy(),
            "budgets": st.budgets.copy(), "adds": st.adds,
            "trades": st.n_trades, "trades_by_week": st.trades_by_week.copy()}


# ── Rollout batches and summaries ────────────────────────────────────────────

@dataclass
class RolloutSummary:
    teams: list[str]
    n_rollouts: int
    p_first: np.ndarray
    p_top3: np.ndarray
    exp_pts: np.ndarray
    mean_rank: np.ndarray
    mean_spend: np.ndarray
    mean_adds_per_week: float
    elapsed_seconds: float
    points: Optional[np.ndarray] = None      # (n_rollouts, T) final points
    first: Optional[np.ndarray] = None       # (n_rollouts, T) 1[finished 1st]
    # Phase 3 (zero when trades are off)
    mean_trades_per_week: float = 0.0        # league-wide, per ELIGIBLE week
    trades_by_week: Optional[np.ndarray] = None  # (W,) mean per rollout

    def as_frame(self) -> pd.DataFrame:
        return pd.DataFrame({
            "team": self.teams,
            "p_first": np.round(self.p_first, 4),
            "p_top3": np.round(self.p_top3, 4),
            "exp_pts": np.round(self.exp_pts, 1),
            "mean_rank": np.round(self.mean_rank, 2),
            "mean_spend": np.round(self.mean_spend, 1),
        }).sort_values("exp_pts", ascending=False).reset_index(drop=True)


def run_rollouts(
    inputs: SimInputs,
    policies: Optional[Sequence[BotPolicy]] = None,
    n_rollouts: int = 400,
    seed: int = 42,
    forced_moves: Sequence[tuple[int, int, int]] = (),
    budget_bumps: Optional[dict] = None,
    callup_rate: float = SYN_CALLUP_RATE,
    trades: bool = False,
    forced_trades: Sequence[tuple[int, Sequence[int], int,
                                  Sequence[int]]] = (),
) -> RolloutSummary:
    """Run N seeded rollouts (seed+i per rollout: CRN-pairable) and summarize."""
    t0 = time.perf_counter()
    if policies is None:
        policies = [GreedyPointsBot() for _ in inputs.teams]
    T = len(inputs.teams)
    pts = np.zeros((n_rollouts, T))
    spend = np.zeros((n_rollouts, T))
    adds = 0
    n_trades = 0
    tbw = np.zeros(inputs.W)
    for i in range(n_rollouts):
        r = run_rollout(inputs, policies, seed + i, forced_moves, budget_bumps,
                        callup_rate, trades, forced_trades)
        pts[i] = r["points"]
        spend[i] = r["spent"]
        adds += r["adds"]
        n_trades += r["trades"]
        tbw += r["trades_by_week"]
    order = np.argsort(-pts, axis=1, kind="stable")
    ranks = np.empty_like(order)
    np.put_along_axis(ranks, order,
                      np.arange(1, T + 1)[None, :].repeat(n_rollouts, 0), axis=1)
    first = (ranks == 1).astype(float)
    deadline = trade_deadline_date(inputs.year)
    n_eligible = sum(1 for d in inputs.week_dates if d <= deadline)
    return RolloutSummary(
        teams=list(inputs.teams), n_rollouts=n_rollouts,
        p_first=first.mean(axis=0),
        p_top3=(ranks <= 3).mean(axis=0),
        exp_pts=pts.mean(axis=0),
        mean_rank=ranks.mean(axis=0),
        mean_spend=spend.mean(axis=0),
        mean_adds_per_week=adds / max(n_rollouts * inputs.W, 1),
        elapsed_seconds=round(time.perf_counter() - t0, 1),
        points=pts, first=first,
        mean_trades_per_week=n_trades / max(n_rollouts * n_eligible, 1),
        trades_by_week=tbw / max(n_rollouts, 1),
    )


# ── Static forecast from the SAME inputs (ablation target) ──────────────────

def build_static_team_stats(inputs: SimInputs) -> dict[str, dict]:
    """
    Team stat lines for season_forecast.simulate_forecast_standings, built
    from the ABM's own inputs: banked actuals + full-ROS active lineups, with
    variance diagnostics matching the ABM noise model and the same injury
    layer inputs. This is the like-for-like static forecast the ablation and
    the adversarial-vs-static comparison use.
    """
    team_stats: dict[str, dict] = {}
    grid_map = {g: inputs.mf_grids[gi].tolist()
                for gi, g in enumerate(sorted(set(inputs.grp_of[:inputs.n_real])))}
    for ti, team in enumerate(inputs.teams):
        own = np.where(inputs.init_owner == ti)[0]
        rows = []
        for s, spots in ((0, inputs.bat_spots), (1, inputs.pit_spots)):
            sel = own[inputs.side[own] == s]
            rows.extend(sel[np.argsort(-inputs.sgp[sel])][:spots].tolist())
        act = np.array(rows, dtype=int)
        comp = inputs.banked0[ti] + inputs.stats[act].sum(axis=0)
        cats = comps_to_cats(comp[None, :])[0]
        d = {c: float(cats[j]) for j, c in enumerate(CATS)}
        d["_ab"] = float(comp[CI["ab"]])
        d["_ip"] = float(comp[CI["ip"]])
        d["_h"] = float(comp[CI["h"]])
        d["_er"] = float(comp[CI["er"]])
        d["_whip_ip"] = float(comp[CI["whipnum"]])

        # Variance diagnostics per the ABM noise model (see _effective_stats
        # + _weekly_moments; summed weekly luck = season luck).
        var = {k: 0.0 for k in ("hr", "rbi", "r", "sb", "h", "w", "k", "sv",
                                "er", "whipnum", "ip")}
        for i in act:
            x = inputs.stats[i]
            for c in COUNT_COMPS:
                v = x[CI[c]]
                if v > 0:
                    var[c] += max(_CV_FLOOR * v, _SD_MIN_COUNT) ** 2 \
                        + _LUCK_OVERDISP * v
            ab, ip = x[CI["ab"]], x[CI["ip"]]
            if ab > 0:
                p = min(max(x[CI["h"]] / ab, 0.0), 1.0)
                var["h"] += (_AVG_SD_FLOOR * ab) ** 2 + ab * p * (1 - p)
            if ip > 0:
                var["er"] += (_ERA_SD_FLOOR * ip / 9.0) ** 2 \
                    + _LUCK_OVERDISP * x[CI["er"]]
                var["whipnum"] += (_WHIP_SD_FLOOR * ip) ** 2 \
                    + _LUCK_OVERDISP * x[CI["whipnum"]]
                var["ip"] += (_IP_CV * ip) ** 2
        d.update({f"_var_{k}": v for k, v in var.items()})

        # Injury layer inputs (same schema build_team_stat_lines emits).
        inj = []
        for i in act:
            if inputs.p_event[i] <= 0:
                continue
            x = inputs.stats[i]
            e = {"p": float(inputs.p_event[i]), "grp": inputs.grp_of[i],
                 "mf_mean": float(inputs.mf_mean[i]),
                 "side": "bat" if inputs.side[i] == 0 else "pit"}
            if inputs.side[i] == 0:
                for c in ("hr", "rbi", "r", "sb", "h", "ab"):
                    e[c] = float(x[CI[c]])
            else:
                for c in ("w", "k", "sv", "ip", "er", "whipnum"):
                    e[c] = float(x[CI[c]])
            inj.append(e)
        d["_inj_players"] = inj
        d["_inj_repl"] = inputs.repl_rates
        d["_inj_mf_q"] = grid_map
        d["_inj_basis"] = "abm_inputs"
        team_stats[team] = d
    return team_stats


def static_forecast(inputs: SimInputs, n_draws: int = 3000,
                    seed: int = 42) -> pd.DataFrame:
    """Static Monte Carlo forecast (no agents) on the ABM's own team lines."""
    from season_forecast import simulate_forecast_standings
    team_stats = build_static_team_stats(inputs)
    table, _meta = simulate_forecast_standings(team_stats, n_draws=n_draws,
                                               seed=seed, injuries=True)
    return table


# ── Threat list (plan §1.4) ─────────────────────────────────────────────────

def _rank_team_targets(inputs: SimInputs, st: SimState, team: int,
                       top_k: int = 2) -> list[int]:
    """Deterministic pre-pass: a team's best wire targets by marginal points."""
    proj_comp = project_finals(inputs, st)
    proj_cats = comps_to_cats(proj_comp)
    others = np.delete(proj_cats, team, axis=0)
    base = points_vs_others(proj_cats[team][None, :], others)[0]
    out: list[tuple[float, int]] = []
    for s, k in ((0, N_CAND_BAT), (1, N_CAND_PIT)):
        cands = _wire_candidates(inputs, st, s, k)
        if cands.size == 0:
            continue
        drop = _worst_drop(inputs, st, team, s)
        if drop is None:
            continue
        drop_contrib = inputs.stats[drop] * inputs.k_anchor[drop]
        cand_contrib = inputs.stats[cands] * inputs.k_anchor[cands]
        new_comp = proj_comp[team][None, :] + cand_contrib - drop_contrib[None, :]
        deltas = points_vs_others(comps_to_cats(new_comp), others) - base
        for j, c in enumerate(cands):
            out.append((float(deltas[j]), int(c)))
    out.sort(reverse=True)
    return [c for _, c in out[:top_k]]


@dataclass
class ThreatEntry:
    team: str
    player: str
    damage_p_first: float      # baseline P(1st) - forced P(1st), Trade Winds
    damage_p_first_se: float   # paired (CRN) Monte Carlo standard error
    damage_exp_pts: float
    damage_exp_pts_se: float
    preempt_bid_p90: int
    their_gain_pts: float


def threat_list(inputs: SimInputs, k_rollouts: int = 100, seed: int = 42,
                top_n: int = 10, targets_per_team: int = 2,
                policies: Optional[Sequence[BotPolicy]] = None,
                verbose: bool = False) -> list[ThreatEntry]:
    """
    Current-week threat list: force each plausible (opponent, FA) move before
    week 0 and measure the damage to Trade Winds P(1st) over paired CRN
    rollouts vs the unforced baseline.
    """
    if policies is None:
        policies = [GreedyPointsBot() for _ in inputs.teams]
    me = inputs.my_team
    st0 = SimState(inputs, seed)     # pristine state for the target pre-pass

    pairings: list[tuple[int, int]] = []
    for t in range(len(inputs.teams)):
        if t == me:
            continue
        for p in _rank_team_targets(inputs, st0, t, targets_per_team):
            if (t, p) not in pairings:
                pairings.append((t, p))

    base = run_rollouts(inputs, policies, k_rollouts, seed)
    base_p1 = base.p_first[me]
    base_pts = base.exp_pts

    entries: list[ThreatEntry] = []
    for t, p in pairings:
        price = int(round(inputs.prices[p, 0, 1]))
        forced = run_rollouts(inputs, policies, k_rollouts, seed,
                              forced_moves=[(t, p, price)])
        d_first = base.first[:, me] - forced.first[:, me]     # paired (CRN)
        d_pts = base.points[:, me] - forced.points[:, me]
        entries.append(ThreatEntry(
            team=inputs.teams[t],
            player=inputs.names[p],
            damage_p_first=float(d_first.mean()),
            damage_p_first_se=float(d_first.std(ddof=1) / np.sqrt(k_rollouts)),
            damage_exp_pts=float(d_pts.mean()),
            damage_exp_pts_se=float(d_pts.std(ddof=1) / np.sqrt(k_rollouts)),
            preempt_bid_p90=int(np.ceil(inputs.prices[p, 0, 2])),
            their_gain_pts=float(forced.exp_pts[t] - base_pts[t]),
        ))
        if verbose:
            e = entries[-1]
            print(f"[abm]   threat {e.team} + {e.player}: "
                  f"dP1={e.damage_p_first:+.3f}")
    # Rank by P(1st) damage, expected-points damage as the tiebreak signal
    # (lower-variance under CRN, so it orders the noise-level entries).
    entries.sort(key=lambda e: (e.damage_p_first, e.damage_exp_pts),
                 reverse=True)
    return entries[:top_n]


# ── FAAB option-value curve (plan §1.5) ─────────────────────────────────────

@dataclass
class OptionValuePoint:
    week_idx: int
    week_date: date
    value_p_first_per_unit: float
    value_p_first_se: float
    value_exp_pts_per_unit: float
    value_exp_pts_se: float


def option_value_curve(inputs: SimInputs, k_rollouts: int = 100,
                       seed: int = 42, weeks: Optional[Sequence[int]] = None,
                       delta: int = 10,
                       policies: Optional[Sequence[BotPolicy]] = None
                       ) -> list[OptionValuePoint]:
    """
    Value of one FAAB unit to Trade Winds by week, from paired CRN rollouts
    with the budget perturbed +/-delta at each probe week (two-sided finite
    difference; chosen over the regression-across-rollouts estimator because
    the endogenous budget path confounds that regression).
    """
    if policies is None:
        policies = [GreedyPointsBot() for _ in inputs.teams]
    if weeks is None:
        step = max(inputs.W // 4, 1)
        weeks = list(range(0, inputs.W, step))[:4]
    me = inputs.my_team
    out = []
    for w in weeks:
        plus = run_rollouts(inputs, policies, k_rollouts, seed,
                            budget_bumps={w: {me: +delta}})
        minus = run_rollouts(inputs, policies, k_rollouts, seed,
                             budget_bumps={w: {me: -delta}})
        d_first = (plus.first[:, me] - minus.first[:, me]) / (2 * delta)
        d_pts = (plus.points[:, me] - minus.points[:, me]) / (2 * delta)
        out.append(OptionValuePoint(
            week_idx=w, week_date=inputs.week_dates[w],
            value_p_first_per_unit=float(d_first.mean()),
            value_p_first_se=float(d_first.std(ddof=1) / np.sqrt(k_rollouts)),
            value_exp_pts_per_unit=float(d_pts.mean()),
            value_exp_pts_se=float(d_pts.std(ddof=1) / np.sqrt(k_rollouts)),
        ))
    return out


# ── Phase 3: trade market map (plan §1.6, "which rival pairings hurt us") ──

@dataclass
class MarketOffer:
    partner: str
    partner_idx: int
    we_give: tuple[str, ...]
    we_get: tuple[str, ...]
    give_ids: tuple[int, ...]
    get_ids: tuple[int, ...]
    my_gain: float               # OUR marginal points (joint recompute)
    partner_gain: float          # the partner's gain (both numbers needed to
                                 # know the offer is realistic)
    their_need: tuple[str, ...]  # categories our players fill for them
    our_need: tuple[str, ...]    # categories their players fill for us


@dataclass
class RivalTrade:
    team_a: str
    team_b: str
    a_gives: tuple[str, ...]
    b_gives: tuple[str, ...]
    a_gain: float
    b_gain: float
    my_damage: float             # Trade Winds points delta (negative hurts)


def _bystander_delta(ctx: dict, me: int, a: int, b: int,
                     cats_a: np.ndarray, cats_b: np.ndarray) -> float:
    """My tie-split points change when teams a and b swap (their two
    category rows move; mine does not)."""
    cats = ctx["proj_cats"]
    new = cats.copy()
    new[a] = cats_a
    new[b] = cats_b
    return float(points_vs_others(cats[me][None, :],
                                  np.delete(new, me, axis=0))[0]
                 - points_vs_others(cats[me][None, :],
                                    np.delete(cats, me, axis=0))[0])


def trade_market_map(inputs: SimInputs, policies: Sequence[BotPolicy],
                     top_our: int = 10, top_rival: int = 5
                     ) -> tuple[list[MarketOffer], list[RivalTrade]]:
    """
    Deterministic current-week trade market from the REAL rosters (week-0
    projection view; no simulation noise). Returns:

    - our offers: the top mutually-acceptable (partner, we-give, we-get)
      swaps ranked by OUR marginal points. "Mutually acceptable" = the
      partner's fitted policy says yes to its own gain AND our gain is
      positive. Both shapes both directions (we consolidate or expand).
    - rival-rival trades: for each rival pairing, the best swap BOTH rivals
      would accept, ranked by how much it costs us (plan §1.6: which rival
      pairings hurt us most).
    """
    me = inputs.my_team
    T = len(inputs.teams)
    st = SimState(inputs, 0)
    proj_comp = project_finals(inputs, st)
    proj_cats = comps_to_cats(proj_comp)
    ctx = {"proj_comp": proj_comp, "proj_cats": proj_cats,
           "pts": roto_points_matrix(proj_cats).sum(axis=1),
           "spread": _rel_spread(inputs.stats)}
    pts_by_cat = roto_points_matrix(proj_cats)
    pressures = [_pressure(ctx["pts"], t, 0, inputs.W) for t in range(T)]
    spread = ctx["spread"]

    def _pair_evals(a: int, b: int):
        """All candidate swaps a->b with exact both-sides deltas."""
        combos, gcats, rcats = _candidate_offers(inputs, st, pts_by_cat, a, b)
        for give, get in combos:
            d_a, d_b, cats_a, cats_b = _eval_swap(inputs, st, ctx, a, b,
                                                  give, get)
            yield give, get, d_a, d_b, cats_a, cats_b, gcats, rcats

    ours: list[MarketOffer] = []
    seen: set = set()
    for p in range(T):
        if p == me or not policies[p].trades:
            continue
        for a, b in ((me, p), (p, me)):
            for give, get, d_a, d_b, _, _, gcats, rcats in _pair_evals(a, b):
                if a == me:
                    my_give, my_get, dm, dp = give, get, d_a, d_b
                    need_theirs, need_ours = gcats, rcats
                else:
                    my_give, my_get, dm, dp = get, give, d_b, d_a
                    need_theirs, need_ours = rcats, gcats
                key = (p, tuple(sorted(my_give)), tuple(sorted(my_get)))
                if key in seen:
                    continue
                seen.add(key)
                if dm <= 0:
                    continue
                sg_p = _swap_spread_gain(spread, my_get, my_give)
                if not policies[p].trade_accept(dp, sg_p, pressures[p]):
                    continue
                ours.append(MarketOffer(
                    partner=inputs.teams[p], partner_idx=p,
                    we_give=tuple(inputs.names[i] for i in my_give),
                    we_get=tuple(inputs.names[i] for i in my_get),
                    give_ids=tuple(int(i) for i in my_give),
                    get_ids=tuple(int(i) for i in my_get),
                    my_gain=dm, partner_gain=dp,
                    their_need=need_theirs, our_need=need_ours))
    ours.sort(key=lambda o: -o.my_gain)

    rivals: list[RivalTrade] = []
    for a in range(T):
        for b in range(a + 1, T):
            if me in (a, b):
                continue
            if not (policies[a].trades and policies[b].trades):
                continue
            best: Optional[RivalTrade] = None
            for A, B in ((a, b), (b, a)):
                for give, get, d_a, d_b, cats_a, cats_b, _, _ in \
                        _pair_evals(A, B):
                    sg_a = _swap_spread_gain(spread, give, get)
                    sg_b = _swap_spread_gain(spread, get, give)
                    if not (policies[A].trade_accept(d_a, sg_a, pressures[A])
                            and policies[B].trade_accept(d_b, sg_b,
                                                         pressures[B])):
                        continue
                    dmg = _bystander_delta(ctx, me, A, B, cats_a, cats_b)
                    if best is None or dmg < best.my_damage:
                        best = RivalTrade(
                            team_a=inputs.teams[A], team_b=inputs.teams[B],
                            a_gives=tuple(inputs.names[i] for i in give),
                            b_gives=tuple(inputs.names[i] for i in get),
                            a_gain=d_a, b_gain=d_b, my_damage=dmg)
            if best is not None:
                rivals.append(best)
    rivals.sort(key=lambda r: r.my_damage)
    return ours[:top_our], rivals[:top_rival]


# ── Ablation check (plan §6.2) ──────────────────────────────────────────────

def _no_injury_inputs(inputs: SimInputs) -> SimInputs:
    """Copy of the inputs with the injury layer switched off (hazards and
    mean anchoring both zeroed) for the machinery-only ablation."""
    import dataclasses
    return dataclasses.replace(
        inputs,
        p_event=np.zeros_like(inputs.p_event),
        p_week=np.zeros_like(inputs.p_week),
        k_anchor=np.ones_like(inputs.k_anchor),
    )


def ablation_check(inputs: SimInputs, n_rollouts: int = 300,
                   n_static_draws: int = 3000, seed: int = 42,
                   injuries: bool = True) -> dict:
    """
    All-PassiveBot league vs the static forecast on the same inputs. Returns
    per-team P(1st) and expected points from both, plus max discrepancies.

    injuries=False runs the machinery-only comparison (no hazards, no
    anchoring): the two should agree tightly, since with no injuries the
    passive league never transacts and the ABM's accrual noise model equals
    the static variance model by construction. injuries=True additionally
    exposes a REAL modeling difference: the static forecast backfills every
    team's missed time at uniform replacement rates, while the ABM plays
    each team's actual bench and wire pickups — deep-bench teams outperform
    their static line, thin-bench teams (Trade Winds) undershoot it. Expect
    a looser match there and read the gap as bench-depth pricing, not noise.
    """
    if not injuries:
        inputs = _no_injury_inputs(inputs)
    passive = [PassiveBot() for _ in inputs.teams]
    abm = run_rollouts(inputs, passive, n_rollouts, seed)
    static = static_forecast(inputs, n_draws=n_static_draws, seed=seed)
    st_by_team = static.set_index("team")
    p1_static = np.array([st_by_team.loc[t, "p_first"] for t in inputs.teams])
    pts_static = np.array([st_by_team.loc[t, "exp_pts"] for t in inputs.teams])
    return {
        "teams": list(inputs.teams),
        "abm_p_first": abm.p_first,
        "static_p_first": p1_static,
        "abm_exp_pts": abm.exp_pts,
        "static_exp_pts": pts_static,
        "max_abs_p_first_diff": float(np.abs(abm.p_first - p1_static).max()),
        "max_abs_exp_pts_diff": float(np.abs(abm.exp_pts - pts_static).max()),
        "n_rollouts": n_rollouts,
        "n_static_draws": n_static_draws,
    }


# ── CLI report ──────────────────────────────────────────────────────────────

def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Trade Winds ABM (Phase 1 report, Phase 2 --sweep, "
                    "Phase 3 --trade-map; the sweep runs trades on)")
    ap.add_argument("--rollouts", type=int, default=400)
    ap.add_argument("--threat-k", type=int, default=100)
    ap.add_argument("--option-k", type=int, default=100)
    ap.add_argument("--ablation-n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--quick", action="store_true",
                    help="small N everywhere (smoke run)")
    ap.add_argument("--sweep", action="store_true",
                    help="Phase 2: opponent-world ensemble sweep over the "
                         "Trade Winds policy menu (regret table, sensitivity "
                         "tornado, Ken Brief) instead of the Phase 1 report")
    ap.add_argument("--fast", action="store_true",
                    help="with --sweep: fewer worlds/rollouts for weekly use")
    ap.add_argument("--worlds", type=int, default=None,
                    help="with --sweep: number of opponent worlds")
    ap.add_argument("--sweep-rollouts", type=int, default=None,
                    help="with --sweep: rollouts per (policy, world) cell")
    ap.add_argument("--refit-opponents", action="store_true",
                    help="with --sweep: refit data/abm_opponents.json from "
                         "history, overwriting manual edits")
    ap.add_argument("--trade-map", action="store_true",
                    help="Phase 3: print the current-week trade market map "
                         "(real rosters, deterministic) and exit")
    args = ap.parse_args(argv)
    if args.quick:
        args.rollouts, args.threat_k = 120, 40
        args.option_k, args.ablation_n = 40, 120

    if args.trade_map:
        import abm_ensemble
        return abm_ensemble.trade_map_report(seed=args.seed)

    if args.sweep:
        import abm_ensemble
        return abm_ensemble.run_sweep_report(
            n_worlds=args.worlds, n_rollouts=args.sweep_rollouts,
            seed=args.seed, fast=args.fast, refit=args.refit_opponents)

    warnings.filterwarnings("ignore")
    t_all = time.perf_counter()
    inputs = build_sim_inputs()
    me = inputs.my_team

    print(f"\n=== Adversarial forecast ({args.rollouts} rollouts, "
          f"all GreedyPointsBot, seed {args.seed}) ===")
    adv = run_rollouts(inputs, None, args.rollouts, args.seed)
    passive = run_rollouts(inputs, [PassiveBot() for _ in inputs.teams],
                           args.rollouts, args.seed)
    static = static_forecast(inputs, seed=args.seed)
    st_ix = static.set_index("team")
    cmp_df = adv.as_frame()
    p_ix = {t: i for i, t in enumerate(inputs.teams)}
    cmp_df["passive_p_first"] = cmp_df["team"].map(
        lambda t: round(float(passive.p_first[p_ix[t]]), 4))
    cmp_df["static_p_first"] = cmp_df["team"].map(
        lambda t: float(st_ix.loc[t, "p_first"]))
    cmp_df["static_exp_pts"] = cmp_df["team"].map(
        lambda t: float(st_ix.loc[t, "exp_pts"]))
    cmp_df["p_first_gap"] = (cmp_df["p_first"] - cmp_df["static_p_first"]).round(4)
    print(cmp_df.to_string(index=False))
    me_name = inputs.teams[me]
    row = cmp_df.set_index("team").loc[me_name]
    print(f"[abm] {adv.n_rollouts} rollouts in {adv.elapsed_seconds}s "
          f"({adv.mean_adds_per_week:.1f} adds/week simulated; "
          f"real league history: ~15/week)")
    print(f"[abm] {me_name} P(1st) decomposition: static {row['static_p_first']:.3f}"
          f" -> passive-league ABM {row['passive_p_first']:.3f}"
          f" (injury/bench realism) -> adversarial {row['p_first']:.3f}"
          f" (opponent adaptation "
          f"{row['p_first'] - row['passive_p_first']:+.3f}).")

    print(f"\n=== Threat list (K={args.threat_k} CRN rollouts per pairing) ===")
    threats = threat_list(inputs, args.threat_k, args.seed)
    for i, e in enumerate(threats, 1):
        print(f"{i:2d}. {e.team:15s} + {e.player:22s} "
              f"dP(1st)={e.damage_p_first:+.3f}+-{e.damage_p_first_se:.3f}  "
              f"dExpPts={e.damage_exp_pts:+.2f}+-{e.damage_exp_pts_se:.2f}  "
              f"preempt<= {e.preempt_bid_p90}u  their gain {e.their_gain_pts:+.2f} pts")
    print("[abm] Damage differences inside their error bars are noise; "
          "treat entries as a watch list, not a strict ranking.")

    print(f"\n=== FAAB option-value curve (K={args.option_k}, +/-10 units) ===")
    curve = option_value_curve(inputs, args.option_k, args.seed)
    for pt in curve:
        print(f"  week {pt.week_idx + 1:2d} ({pt.week_date}): "
              f"P(1st)/unit = {pt.value_p_first_per_unit:+.4f}"
              f"+-{pt.value_p_first_se:.4f}, "
              f"expPts/unit = {pt.value_exp_pts_per_unit:+.3f}"
              f"+-{pt.value_exp_pts_se:.3f}")

    print(f"\n=== Ablation A: machinery only (no injuries), all-PassiveBot "
          f"vs static (N={args.ablation_n}) ===")
    ab0 = ablation_check(inputs, args.ablation_n, seed=args.seed,
                         injuries=False)
    print(f"  max |dP(1st)| = {ab0['max_abs_p_first_diff']:.3f}, "
          f"max |dExpPts| = {ab0['max_abs_exp_pts_diff']:.1f} "
          f"(should be within Monte Carlo noise)")

    print(f"\n=== Ablation B: injuries on, all-PassiveBot vs static "
          f"(N={args.ablation_n}) ===")
    ab = ablation_check(inputs, args.ablation_n, seed=args.seed)
    for i, t in enumerate(ab["teams"]):
        print(f"  {t:15s} P1 abm {ab['abm_p_first'][i]:.3f} vs "
              f"static {ab['static_p_first'][i]:.3f} | expPts "
              f"{ab['abm_exp_pts'][i]:6.1f} vs {ab['static_exp_pts'][i]:6.1f}")
    print(f"  max |dP(1st)| = {ab['max_abs_p_first_diff']:.3f}, "
          f"max |dExpPts| = {ab['max_abs_exp_pts_diff']:.1f}")
    print("  (Residual gap = bench-depth pricing: the static forecast "
          "backfills injuries at uniform\n   replacement rates; the ABM "
          "plays each team's actual bench and wire pickups.)")

    print(f"\n[abm] Total wall time: {time.perf_counter() - t_all:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
