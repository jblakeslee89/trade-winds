"""
FROZEN (2026 audit, audit/2026/forecast/FINDINGS.md): the ABM matched the
static forecast on point error and gave the eventual champion lower title
odds. It is kept for research only: it is not run on the weekly path and its
title odds are not shown in the forecast tab. Run it by hand, and label any
output as experimental.

abm_ensemble.py: Phase 2 of the ABM plan (docs/ABM_PLAN.md sections 3.3
per-team assignment, 3.4 Trade Winds policy menu, 5 robust strategy, 7
robustness-over-ensembles, 8 Ken Brief).

Four layers, in dependency order:

1. OPPONENT FITTING. Crude per-real-team behavior estimates from
   data/league_history/transactions_2021-2026.json: adds per week, mean and
   max winning bid, call-up appetite (share of adds that were first-ever
   league appearances after week 5), early-vs-late spend tilt. Each team maps
   to a (policy class, aggression scalar) with a designated alternate class.
   The fit is written to data/abm_opponents.json in a human-editable format;
   THE FILE WINS over refitting (plan §9: Kenneth's league knowledge beats
   any fitting). Delete the file or pass refit=True to refit.

2. OPPONENT-WORLD ENSEMBLE. W worlds sampled around the fitted (or
   hand-edited) assignment: per-team aggression jittered lognormally,
   borderline teams flipped to their alternate policy class, and the
   synthetic call-up stream rate varied. World 0 is always the unjittered
   fitted world. Rollout seeds are shared across worlds and policies (CRN);
   the call-up count uses an inverse-CDF draw so rate changes stay paired.

3. THE SWEEP. For each (Trade Winds policy x world), N CRN-paired rollouts.
   Product: the REGRET TABLE (per policy: mean P(1st), worst-world P(1st),
   mean/max regret vs the best policy in each world, share of worlds within
   Monte Carlo noise of the best) and a SENSITIVITY TORNADO (which world
   parameters move Trade Winds' P(1st) most, from a world-level regression).
   Recommendation rule: smallest worst-case regret, ties to higher mean
   P(1st) (plan §5: robustness is the defensible product).

4. KEN BRIEF. The §8.1-compliant plain-English draft: action verb + number +
   deadline, one reason in league terms, a confidence phrase from the fixed
   ladder, natural frequencies, one "Do NOT" line, no banned vocabulary.
   Phase 3 adds an optional Trade desk paragraph ("Offer X to [team] for Y;
   they need saves, we need steals"), emitted only when a robust offer
   exists.

5. PHASE 3 TRADES. The sweep runs with the weekly trade round ON (abm.py
   _trade_round; deadline midnight Aug 31 per bylaws General Rule 12) and
   the Trade Winds menu gains a "no_trades" variant. The report adds a
   CRN-paired trades-on/off comparison per policy (fitted world), deadline
   dynamics vs the real league's pattern, and the current-week trade market
   map (top offers for us + the rival pairings that hurt us most).

CLI
---
  /opt/anaconda3/bin/python3 abm_ensemble.py                # full sweep
  /opt/anaconda3/bin/python3 abm_ensemble.py --fast         # weekly-use size
  /opt/anaconda3/bin/python3 abm.py --sweep [--fast]        # same, via abm
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
import pandas as pd

_ME_DIR = Path(__file__).resolve().parent
if str(_ME_DIR) not in sys.path:
    sys.path.insert(0, str(_ME_DIR))

import abm

DEFAULT_OPP_PATH = _ME_DIR / "data" / "abm_opponents.json"

# Fitting knobs
SEASON_WEEKS = 26
CALLUP_MIN_WEEK = 5          # adds before this week are draft-leftover churn
EARLY_LATE_SPLIT_WEEK = 13   # first-half / second-half spend boundary
YEAR_WEIGHTS = {2026: 2.0, 2025: 2.0, 2024: 1.5}   # older seasons weight 1.0

# Classification thresholds (crude on purpose; plan §3.3 accepts crude
# fitting because the world ensemble below covers the error)
PASSIVE_MAX_ADDS_PW = 0.45
VARIANCE_MIN_CALLUP = 0.28
PACER_MAX_EARLY_SHARE = 0.45
GREEDY_ALT_CALLUP = 0.18
AGGRESSION_CLIP = (0.4, 2.2)

# World-sampling knobs
AGGR_SIGMA = 0.30            # lognormal sd of the per-team aggression jitter
FLIP_PROB = 0.25             # chance a team runs its alternate policy class
CALLUP_MULT_RANGE = (0.5, 1.8)   # log-uniform call-up stream multiplier

# Sweep sizes. Measured 2026-07-06 (Phase 3): ~60 ms per trades-on rollout
# in the fitted world (~38 ms with trades off; the trade round is ~40% of
# the tick). The defaults put the full 8-policy product at ~17,600 rollouts
# plus the trades-off arm and the forced-offer check, ~19 minutes; --fast
# is the weekly setting (~5.5 minutes). Rollouts per cell trade against the
# per-cell Monte Carlo SE, printed with the regret table.
DEFAULT_WORLDS, DEFAULT_ROLLOUTS = 20, 110
FAST_WORLDS, FAST_ROLLOUTS = 10, 60

NOISE_Z = 1.96               # "within noise of the best" cutoff (paired SE)

# Trade Winds policy menu (plan §3.4; Phase 3 adds the trade dimension:
# accumulate/pace_* accept at the standard threshold, var_min and defend
# accept only variance-reducing or clearly positive trades, hold never
# trades (PassiveBot), and no_trades prices "we never answer the phone")
TW_POLICY_BUILDERS = {
    "hold": lambda: abm.PassiveBot(),
    "defend": lambda: abm.DefendBot(),
    "accumulate": lambda: abm.GreedyPointsBot(),
    "no_trades": lambda: abm.NoTradesGreedyBot(),
    "var_min": lambda: abm.VarianceMinBot(),
    "pace_linear": lambda: abm.PacedGreedyBot("linear"),
    "pace_front": lambda: abm.PacedGreedyBot("front"),
    "pace_reserve": lambda: abm.PacedGreedyBot("reserve"),
}

# Ken Brief plain-league category names (rule 8.1.2: league terms only)
_CAT_PLAIN = {"hr": "homers", "rbi": "RBI", "r": "runs", "sb": "steals",
              "avg": "average", "w": "wins", "k": "strikeouts",
              "sv": "saves", "era": "ERA", "whip": "WHIP"}

# Opponent policy classes (plan §3.3)
OPPONENT_BUILDERS = {
    "greedy": lambda a: abm.GreedyPointsBot(aggression=a),
    "pacer": lambda a: abm.PacedGreedyBot("linear", aggression=a),
    "variance": lambda a: abm.VarianceSeekerBot(aggression=a),
    "passive": lambda a: abm.PassiveBot(),
}

_ALT_OF = {"passive": "pacer", "pacer": "greedy",
           "variance": "greedy", "greedy": "pacer"}


# ── 1. Opponent fitting ─────────────────────────────────────────────────────

def _parse_dt(v):
    if isinstance(v, datetime):
        return v
    try:
        return datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def fit_opponents(years: Optional[list[int]] = None,
                  teams: Optional[Sequence[str]] = None) -> dict:
    """
    Fit per-real-team behavior from the saved CBS transaction history.
    Returns the full document (readme, league means, per-team entries).
    Teams named in `teams` but absent from history get a neutral default
    entry (policy greedy, aggression 1.0) with a note.
    """
    from bid_history import load_raw_transactions, week_of_season

    raw = load_raw_transactions(years=years)
    if not raw:
        raise RuntimeError("No transaction history found under "
                           "data/league_history/")

    # Pass 1: first league appearance of every player name (any action type),
    # for the call-up (low-track-record) proxy.
    first_seen: dict[str, tuple] = {}
    events = []
    for tx in raw:
        yr = tx.get("year")
        dt = _parse_dt(tx.get("date_dt"))
        if yr is None or dt is None:
            continue
        for p in tx.get("players", []):
            key = abm._clean_key(p.get("player_name", ""))
            if not key:
                continue
            stamp = (yr, dt)
            if key not in first_seen or stamp < first_seen[key]:
                first_seen[key] = stamp
            events.append((yr, dt, tx.get("team", ""), key,
                           p.get("action_type"), p.get("units_bid")))

    # Weeks observed per season (2026 is partial): the max season week among
    # that year's transactions.
    weeks_obs: dict[int, int] = {}
    for yr, dt, *_ in events:
        wk = week_of_season(dt.month, dt.day, year=yr)
        weeks_obs[yr] = max(weeks_obs.get(yr, 1), wk)

    # Pass 2: per (team, year) add behavior.
    per_ty: dict[tuple, dict] = {}
    for yr, dt, team, key, action, bid in events:
        if action != "Add" or not team:
            continue
        wk = week_of_season(dt.month, dt.day, year=yr)
        rec = per_ty.setdefault((team, yr), {
            "adds": 0, "fresh": 0, "bids": [], "early_spend": 0.0,
            "total_spend": 0.0})
        rec["adds"] += 1
        if first_seen.get(key) == (yr, dt) and wk >= CALLUP_MIN_WEEK:
            rec["fresh"] += 1
        b = bid or 0
        if b >= 1:
            rec["bids"].append(float(b))
            rec["total_spend"] += float(b)
            if wk <= EARLY_LATE_SPLIT_WEEK:
                rec["early_spend"] += float(b)

    # Aggregate per team across seasons with recency weights.
    hist_teams = sorted({t for t, _ in per_ty})
    agg: dict[str, dict] = {}
    for team in hist_teams:
        w_sum = adds_pw = n_adds = n_fresh = 0.0
        bid_sum = bid_n = early = total = 0.0
        max_bid, n_seasons = 0.0, 0
        for (t, yr), rec in per_ty.items():
            if t != team:
                continue
            w = YEAR_WEIGHTS.get(yr, 1.0)
            n_seasons += 1
            w_sum += w
            adds_pw += w * rec["adds"] / max(weeks_obs.get(yr, 1), 1)
            n_adds += w * rec["adds"]
            n_fresh += w * rec["fresh"]
            bid_sum += w * sum(rec["bids"])
            bid_n += w * len(rec["bids"])
            early += w * rec["early_spend"]
            total += w * rec["total_spend"]
            if rec["bids"]:
                max_bid = max(max_bid, max(rec["bids"]))
        agg[team] = {
            "adds_per_week": adds_pw / max(w_sum, 1e-9),
            "mean_bid": bid_sum / max(bid_n, 1e-9),
            "max_bid": max_bid,
            "callup_share": n_fresh / max(n_adds, 1e-9),
            "early_spend_share": early / total if total > 0 else 0.5,
            "seasons_observed": n_seasons,
        }

    league_adds = float(np.mean([a["adds_per_week"] for a in agg.values()]))
    league_bid = float(np.mean([a["mean_bid"] for a in agg.values()]))

    def _classify(a: dict) -> tuple[str, str]:
        if a["adds_per_week"] < PASSIVE_MAX_ADDS_PW:
            return "passive", _ALT_OF["passive"]
        if a["callup_share"] >= VARIANCE_MIN_CALLUP:
            return "variance", _ALT_OF["variance"]
        if a["early_spend_share"] <= PACER_MAX_EARLY_SHARE:
            return "pacer", _ALT_OF["pacer"]
        alt = "variance" if a["callup_share"] >= GREEDY_ALT_CALLUP else "pacer"
        return "greedy", alt

    want = list(teams) if teams else hist_teams
    entries: dict[str, dict] = {}
    for team in want:
        a = agg.get(team)
        if a is None:
            entries[team] = {
                "policy": "greedy", "alt_policy": "pacer", "aggression": 1.0,
                "adds_per_week": round(league_adds, 2),
                "mean_bid": round(league_bid, 1), "max_bid": 0,
                "callup_share": 0.2, "early_spend_share": 0.5,
                "seasons_observed": 0,
                "note": "no transaction history under this name; defaulted",
            }
            continue
        pol, alt = _classify(a)
        aggression = float(np.clip(
            0.6 * a["mean_bid"] / max(league_bid, 1e-9)
            + 0.4 * a["adds_per_week"] / max(league_adds, 1e-9),
            *AGGRESSION_CLIP))
        entries[team] = {
            "policy": pol, "alt_policy": alt,
            "aggression": round(aggression, 2),
            "adds_per_week": round(a["adds_per_week"], 2),
            "mean_bid": round(a["mean_bid"], 1),
            "max_bid": int(a["max_bid"]),
            "callup_share": round(a["callup_share"], 3),
            "early_spend_share": round(a["early_spend_share"], 3),
            "seasons_observed": a["seasons_observed"],
            "note": "",
        }

    return {
        "_readme": {
            "purpose": ("Per-team opponent behavior for the ABM policy sweep "
                        "(abm_ensemble.py). EDIT FREELY: this file wins over "
                        "refitting, per the plan's preference for league "
                        "knowledge over fitted parameters. It is only "
                        "rewritten if deleted, or with --refit-opponents."),
            "policy": ("Bot class the team runs. One of: greedy (chases the "
                       "best marginal-points add weekly), pacer (greedy but "
                       "holds budget on a linear glidepath), variance "
                       "(overweights boom-or-bust targets when trailing, "
                       "punts dead categories), passive (bids only to "
                       "replace injuries)."),
            "alt_policy": ("Second-best class; the world ensemble flips the "
                           "team here in a share of sampled worlds."),
            "aggression": ("Bid-size multiplier around 1.0 (0.4 to 2.2). "
                           "Higher = pays more for the same player."),
            "adds_per_week": "Fitted adds per season week (recency-weighted).",
            "mean_bid": "Mean winning bid in units, bids of 1+ only.",
            "max_bid": "Largest winning bid observed.",
            "callup_share": ("Share of adds that were the player's first "
                             "league appearance after week "
                             f"{CALLUP_MIN_WEEK} (call-up appetite)."),
            "early_spend_share": ("Share of FAAB spent in weeks 1-"
                                  f"{EARLY_LATE_SPLIT_WEEK}; low = saves "
                                  "money for the stretch run."),
            "seasons_observed": "Seasons of history behind the fit.",
            "note": "Free text; put your reasoning here when you override.",
        },
        "fitted_at": date.today().isoformat(),
        "fitted_from_years": sorted({yr for yr, *_ in events}),
        "league_means": {"adds_per_week": round(league_adds, 2),
                         "mean_bid": round(league_bid, 1)},
        "teams": entries,
    }


def observed_trade_stats(years: Optional[list[int]] = None) -> dict:
    """
    Distinct trade events per week from the saved CBS transaction logs
    (Phase 3 calibration + face-validity target). A trade posts as one
    transaction per side at the same timestamp, so distinct (year,
    timestamp) pairs with a 'Trade' action are counted as one event.
    Weeks are measured over each season's trade window (season start to
    the bylaws' Aug 31 deadline; the current season is capped at today).
    """
    from bid_history import load_raw_transactions

    raw = load_raw_transactions(years=years)
    stamps: set[tuple[int, datetime]] = set()
    for tx in raw:
        if not any(p.get("action_type") == "Trade"
                   for p in tx.get("players", [])):
            continue
        yr, dt = tx.get("year"), _parse_dt(tx.get("date_dt"))
        if yr is not None and dt is not None:
            stamps.add((int(yr), dt))
    per_year: dict[int, list[datetime]] = {}
    for yr, dt in stamps:
        per_year.setdefault(yr, []).append(dt)

    total_trades, total_weeks, late = 0, 0.0, 0
    rates: dict[int, float] = {}
    for yr, dts in sorted(per_year.items()):
        from league_config import season_dates
        start = season_dates(yr)[0]
        end = min(abm.trade_deadline_date(yr), date.today())
        weeks = max((end - start).days / 7.0, 1.0)
        rates[yr] = round(len(dts) / weeks, 2)
        total_trades += len(dts)
        total_weeks += weeks
        cutoff = abm.trade_deadline_date(yr) - timedelta(days=13)
        late += sum(1 for dt in dts if dt.date() >= cutoff)
    return {
        "trades_per_week": total_trades / max(total_weeks, 1.0),
        "late_two_week_share": late / max(total_trades, 1),
        "n_trades": total_trades,
        "rate_by_year": rates,
    }


def load_or_fit_opponents(path: Optional[Path] = None,
                          teams: Optional[Sequence[str]] = None,
                          refit: bool = False,
                          verbose: bool = True) -> dict:
    """Read data/abm_opponents.json if present (the human-edited file wins);
    otherwise fit fresh from history and write it."""
    path = Path(path) if path else DEFAULT_OPP_PATH
    if path.exists() and not refit:
        doc = json.loads(path.read_text())
        if isinstance(doc, dict) and doc.get("teams"):
            if verbose:
                print(f"[ensemble] Opponent profiles from {path.name} "
                      f"(fitted {doc.get('fitted_at', '?')}; edit the file "
                      f"to override).")
            return doc
    doc = fit_opponents(teams=teams)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2))
    if verbose:
        print(f"[ensemble] Fitted opponent profiles from history and wrote "
              f"{path.name}.")
    return doc


# ── 2. Opponent-world ensemble ──────────────────────────────────────────────

@dataclass
class World:
    idx: int
    policy_by_team: dict[str, str]
    aggression_by_team: dict[str, float]
    callup_rate: float
    meta: dict = field(default_factory=dict)


def sample_worlds(opp_doc: dict, teams: Sequence[str], n_worlds: int,
                  seed: int, my_team: str = abm.DEFAULT_TEAM,
                  aggr_sigma: float = AGGR_SIGMA,
                  flip_prob: float = FLIP_PROB,
                  base_callup: float = abm.SYN_CALLUP_RATE) -> list[World]:
    """
    Sample opponent worlds around the fitted assignment. World 0 is the
    unjittered fitted world (anchor). Jitters: per-team lognormal aggression
    (mean-1), alternate-class flips, and a log-uniform call-up rate
    multiplier. Deterministic in `seed`.
    """
    rng = np.random.default_rng(seed)
    entries = opp_doc.get("teams", {})
    lo, hi = CALLUP_MULT_RANGE
    worlds = []
    for w in range(n_worlds):
        pol, agg, logjs, n_flips = {}, {}, [], 0
        for t in teams:
            ent = entries.get(t, {})
            base_pol = ent.get("policy", "greedy")
            a0 = float(ent.get("aggression", 1.0))
            if w == 0:
                pol[t], agg[t] = base_pol, a0
                continue
            lj = rng.normal(-0.5 * aggr_sigma ** 2, aggr_sigma)
            flip = rng.random() < flip_prob
            if t == my_team:      # Trade Winds runs the swept policy instead
                pol[t], agg[t] = base_pol, a0
                continue
            logjs.append(lj)
            agg[t] = float(np.clip(a0 * np.exp(lj), *AGGRESSION_CLIP))
            if flip:
                n_flips += 1
                pol[t] = ent.get("alt_policy", _ALT_OF.get(base_pol, "greedy"))
            else:
                pol[t] = base_pol
        if w == 0:
            rate = base_callup
        else:
            rate = base_callup * float(np.exp(
                rng.uniform(np.log(lo), np.log(hi))))
        worlds.append(World(
            idx=w, policy_by_team=pol, aggression_by_team=agg,
            callup_rate=rate,
            meta={"mean_log_aggr": float(np.mean(logjs)) if logjs else 0.0,
                  "callup_rate": rate, "n_flips": n_flips},
        ))
    return worlds


def build_policies(inputs: "abm.SimInputs", world: World,
                   tw_policy: str) -> list["abm.BotPolicy"]:
    """Instantiate the 12 bot policies for one (world, TW policy) cell."""
    out = []
    for i, t in enumerate(inputs.teams):
        if i == inputs.my_team:
            out.append(TW_POLICY_BUILDERS[tw_policy]())
        else:
            out.append(OPPONENT_BUILDERS[world.policy_by_team[t]](
                world.aggression_by_team[t]))
    return out


# ── 3. The sweep, regret table, tornado ─────────────────────────────────────

@dataclass
class SweepResult:
    policy_names: list[str]
    worlds: list[World]
    first: np.ndarray        # (P, W, R) 1[Trade Winds finished 1st]
    pts: np.ndarray          # (P, W, R) Trade Winds final roto points
    n_rollouts: int
    seed: int
    elapsed_seconds: float
    trades: bool = False
    trades_by_week: Optional[np.ndarray] = None  # (W_sim,) mean per rollout


def run_sweep(inputs: "abm.SimInputs", worlds: Sequence[World],
              policy_names: Optional[Sequence[str]] = None,
              n_rollouts: int = DEFAULT_ROLLOUTS, seed: int = 42,
              trades: bool = True, verbose: bool = True) -> SweepResult:
    """
    The (TW policy x world x rollout) product. Rollout i uses seed+i in
    EVERY cell (CRN pairing), so per-world policy differences and per-policy
    world differences are paired comparisons. Phase 3: the weekly trade
    round is ON by default (trade rng is a separate stream, so cells remain
    CRN-paired with and without it).
    """
    policy_names = list(policy_names or TW_POLICY_BUILDERS)
    me = inputs.my_team
    P, Wn, R = len(policy_names), len(worlds), n_rollouts
    first = np.zeros((P, Wn, R))
    pts = np.zeros((P, Wn, R))
    tbw = np.zeros(inputs.W)
    t0 = time.perf_counter()
    for wi, world in enumerate(worlds):
        for pi, pname in enumerate(policy_names):
            pols = build_policies(inputs, world, pname)
            for r in range(R):
                res = abm.run_rollout(inputs, pols, seed + r,
                                      callup_rate=world.callup_rate,
                                      trades=trades)
                p = res["points"]
                first[pi, wi, r] = 1.0 if p[me] >= p.max() - 1e-9 else 0.0
                pts[pi, wi, r] = p[me]
                tbw += res["trades_by_week"]
        if verbose:
            done = (wi + 1) * P * R
            total = Wn * P * R
            el = time.perf_counter() - t0
            print(f"[ensemble]   world {wi + 1:2d}/{Wn} done "
                  f"({done}/{total} rollouts, {el:.0f}s elapsed, "
                  f"~{el / (wi + 1) * (Wn - wi - 1):.0f}s left)")
    return SweepResult(policy_names=policy_names, worlds=list(worlds),
                       first=first, pts=pts, n_rollouts=R, seed=seed,
                       elapsed_seconds=round(time.perf_counter() - t0, 1),
                       trades=trades, trades_by_week=tbw / max(P * Wn * R, 1))


def regret_summary(first: np.ndarray, policy_names: Sequence[str],
                   z: float = NOISE_Z) -> tuple[pd.DataFrame, str, dict]:
    """
    The robustness product (plan §5). first: (P, W, R) win indicators.
    Returns (table, recommended_policy, extras). Per policy:
      mean_p1            mean P(1st) across worlds
      worst_p1           worst-world P(1st)
      mean_regret        mean of [best-in-world P(1st) minus this policy's]
      max_regret         the worst such shortfall over worlds
      frac_within_noise  share of worlds where the shortfall is within
                         z paired standard errors of the world's best policy
    Recommendation: smallest max_regret, ties to higher mean_p1.
    """
    first = np.asarray(first, dtype=float)
    P, Wn, R = first.shape
    p1 = first.mean(axis=2)                      # (P, W)
    best_ix = p1.argmax(axis=0)
    best = p1.max(axis=0)
    regret = best[None, :] - p1
    within = np.zeros((P, Wn), dtype=bool)
    for w in range(Wn):
        b = int(best_ix[w])
        for p in range(P):
            d = first[b, w] - first[p, w]        # paired (CRN) differences
            se = float(d.std(ddof=1) / np.sqrt(R)) if R > 1 else 0.0
            within[p, w] = regret[p, w] <= z * se + 1e-12
    table = pd.DataFrame({
        "policy": list(policy_names),
        "mean_p1": p1.mean(axis=1),
        "worst_p1": p1.min(axis=1),
        "mean_regret": regret.mean(axis=1),
        "max_regret": regret.max(axis=1),
        "frac_within_noise": within.mean(axis=1),
    })
    order = sorted(range(P), key=lambda p: (table["max_regret"][p],
                                            -table["mean_p1"][p]))
    recommended = str(table["policy"][order[0]])
    extras = {"p1": p1, "regret": regret, "within": within,
              "best_ix": best_ix}
    return table, recommended, extras


def sensitivity_tornado(worlds: Sequence[World],
                        y: np.ndarray) -> list[dict]:
    """
    Which world parameters move Trade Winds' P(1st) most: a world-level OLS
    of y (per-world P(1st) for one policy) on the sampled world parameters.
    Reported swing = coefficient x (p90 - p10 of the parameter across the
    sampled worlds), i.e. the P(1st) movement across the plausible range.
    Sorted by |swing| descending.
    """
    params = [("opponent aggression (mean log jitter)", "mean_log_aggr"),
              ("call-up stream rate", "callup_rate"),
              ("policy-class flips (count)", "n_flips")]
    y = np.asarray(y, dtype=float)
    cols, names = [], []
    for label, key in params:
        x = np.array([w.meta.get(key, 0.0) for w in worlds], dtype=float)
        if x.std() > 1e-12:
            cols.append(x)
            names.append(label)
    if not cols or len(y) < len(cols) + 2:
        return []
    X = np.column_stack([np.ones_like(y)] + cols)
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    out = []
    for i, label in enumerate(names):
        x = cols[i]
        swing = float(beta[i + 1] * (np.percentile(x, 90)
                                     - np.percentile(x, 10)))
        out.append({"param": label, "coef": float(beta[i + 1]),
                    "swing_p1": swing})
    out.sort(key=lambda d: abs(d["swing_p1"]), reverse=True)
    return out


# ── 4. Ken Brief (plan §8) ──────────────────────────────────────────────────

_CONFIDENCE_LADDER = (
    (0.85, "near lock"),
    (0.65, "solid bet"),
    (0.45, "coin flip"),
    (0.0, "long shot, cheap insurance"),
)

# One line per policy: ACTION VERB + number + deadline (rule 8.1.1). The
# {num}/{budget}/{player}/{bid} slots are filled from live data.
_DO_LINES = {
    "hold": "Hold all {budget} units Monday; bid only if an injury forces "
            "a move.",
    "defend": "Bid {bid} on {player} Monday; {rival} wants him and blocking "
              "now is cheaper than chasing later.",
    "accumulate": "Bid {bid} on {player} Monday; he is the best add on the "
                  "wire and our lineup has room.",
    "no_trades": "Bid {bid} on {player} Monday and let every trade call go "
                 "to voicemail; the wire is the better market for us right "
                 "now.",
    "var_min": "Put 1 unit on {player} Monday for bench cover; thin spots "
               "are where injuries cost us standings places.",
    "pace_linear": "Spend at most {num} units a week from now to the finish; "
                   "spread the budget across every remaining Monday.",
    "pace_front": "Spend {num} of our {budget} units by August 1; the wire "
                  "is richer now than it will be in September.",
    "pace_reserve": "Hold {num} units until September 1, then spend freely; "
                    "the stretch run is where a bid still swings places.",
}

_DONT_LINES = {
    "hold": "Do NOT sit out the wire entirely; the teams behind us are "
            "still buying and standing still hands them the gap.",
    "defend": "Do NOT burn units blocking rival bids this week; the block "
              "costs more than the move it stops.",
    "accumulate": "Do NOT chase every shiny add; that pace empties the "
                  "budget before September.",
    "no_trades": "Do NOT take the trade calls this week; every offer on "
                 "the table costs us more points than it returns.",
    "var_min": "Do NOT spread units on bench depth this week; it buys "
               "nothing where we sit.",
    "pace_linear": "Do NOT drip the budget out evenly; the weeks that "
                   "matter come in bunches.",
    "pace_front": "Do NOT spend down the budget now; September help goes "
                  "cheap only to teams that still have money.",
    "pace_reserve": "Do NOT hoard units into September; the players worth "
                    "buying are gone by then.",
}


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def _natural_frequency(p: float) -> str:
    """Rule 8.1.4: probabilities as natural frequencies."""
    if p < 0.05:
        return "in fewer than 1 of 20 ways the rest of the season plays out"
    n = max(1, min(9, int(round(p * 10))))
    return f"in {n} of 10 ways the rest of the season plays out"


def _confidence_phrase(frac_within: float) -> str:
    for cut, phrase in _CONFIDENCE_LADDER:
        if frac_within >= cut:
            return phrase
    return "long shot, cheap insurance"


def _plain_cats(cats: Sequence[str]) -> str:
    """Category names in league terms (rule 8.1.2), at most two."""
    return " and ".join(_CAT_PLAIN.get(c, c) for c in list(cats)[:2])


def ken_brief(recommended: str, table: pd.DataFrame, budget: int,
              standings_line: str, week_of: str,
              worst_policy: str, threat: Optional[dict] = None,
              tw_target: Optional[dict] = None,
              fragile_condition: Optional[str] = None,
              trade_offer: Optional[dict] = None) -> str:
    """
    Draft the §8.1-compliant weekly brief. All inputs are plain values so
    the composer is unit-testable without simulation machinery.

    threat: {"rival": str, "player": str, "bid": int} or None.
    tw_target: {"player": str, "bid": int} or None.
    fragile_condition: plain-language condition when the recommendation is
    NOT robust (rule 8.1.5); None means it held up across the sampled
    opponent behaviors.
    trade_offer: Phase 3 Trade desk paragraph, only passed when a robust
    offer exists: {"partner": str, "give": [names], "get": [names],
    "their_need": str, "our_need": str, "p_win": float}. Rendered per the
    §8.1 template ("Offer X to [team] for Y; they need saves, we need
    steals") with the worth-it share as a natural frequency (rule 8.1.4).
    """
    row = table.set_index("policy").loc[recommended]
    p1 = float(row["mean_p1"])
    frac = float(row["frac_within_noise"])

    fills = {
        "budget": budget,
        "num": max(int(round(budget * (abm.RESERVE_FRAC
                                       if recommended == "pace_reserve"
                                       else 0.5))), 1),
        "player": (tw_target or {}).get("player", "the top wire target"),
        "bid": (tw_target or {}).get("bid", max(budget // 3, 1)),
        "rival": (threat or {}).get("rival", "a rival"),
    }
    if recommended == "defend" and threat:
        fills["player"] = threat["player"]
        fills["bid"] = min(threat["bid"], budget)
    do_line = _DO_LINES[recommended].format(**fills)

    if fragile_condition:
        robust_line = f"Only worth it if {fragile_condition}; skip otherwise."
    else:
        robust_line = ("This helps whether the league gets aggressive or "
                       "sits on its hands.")

    lines = [
        f"Subject: Trade Winds week of {week_of}",
        "",
        f"Where we stand: {standings_line} We finish first "
        f"{_natural_frequency(p1)}.",
        "",
        "Do this Monday:",
        f"1. {do_line} {robust_line} [{_confidence_phrase(frac)}]",
        "",
        _DONT_LINES.get(worst_policy, _DONT_LINES["accumulate"]),
    ]
    if threat:
        bid_cap = min(int(threat["bid"]), budget)
        lines += [
            "",
            f"Watching: {threat['rival']}. If they get {threat['player']}, "
            f"it costs us ground we cannot buy back later. Worth outbidding "
            f"up to {bid_cap}.",
        ]
    if trade_offer:
        give = " and ".join(trade_offer["give"])
        get = " and ".join(trade_offer["get"])
        lines += [
            "",
            f"Trade desk: Offer {give} to {trade_offer['partner']} for "
            f"{get}; they need {trade_offer['their_need']}, we need "
            f"{trade_offer['our_need']}; worth it "
            f"{_natural_frequency(trade_offer['p_win'])}.",
        ]
    hold_n = fills["num"] if recommended.startswith("pace") else budget // 2
    lines += [
        "",
        f"Budget check: we have {budget} left; plan says hold "
        f"{max(hold_n, 1)} for September.",
    ]
    return "\n".join(lines)


# ── CLI report ──────────────────────────────────────────────────────────────

def _current_standings_line(inputs: "abm.SimInputs") -> str:
    """One plain sentence: projected rank and gap, from the deterministic
    week-0 projection (the same view the bots act on)."""
    st = abm.SimState(inputs, 0)
    cats = abm.comps_to_cats(abm.project_finals(inputs, st))
    pts = abm.roto_points_matrix(cats).sum(axis=1)
    me = inputs.my_team
    rank = int((pts > pts[me]).sum()) + 1
    if rank == 1:
        others = np.delete(pts, me)
        margin = pts[me] - others.max()
        rival = inputs.teams[int(np.argsort(-pts)[1])]
        return (f"1st by our numbers, {margin:.0f} points clear of {rival}.")
    leader = inputs.teams[int(np.argmax(pts))]
    return (f"{_ordinal(rank)} by our numbers, "
            f"{pts.max() - pts[me]:.0f} points behind {leader}.")


def _weekly_top_threat(inputs: "abm.SimInputs") -> Optional[dict]:
    """Deterministic top threat for the brief's Watching paragraph."""
    st = abm.SimState(inputs, 0)
    proj_comp = abm.project_finals(inputs, st)
    proj_cats = abm.comps_to_cats(proj_comp)
    ctx = {
        "proj_comp": proj_comp, "proj_cats": proj_cats,
        "pts": abm.roto_points_matrix(proj_cats).sum(axis=1),
        "cand_bat": abm._wire_candidates(inputs, st, 0, abm.N_CAND_BAT),
        "cand_pit": abm._wire_candidates(inputs, st, 1, abm.N_CAND_PIT),
        "spread": abm._rel_spread(inputs.stats),
    }
    best = abm._top_threat_scan(inputs, st, inputs.my_team, ctx)
    if best is None or best[0] < abm.DEFEND_MIN_DAMAGE:
        return None
    damage, rival, player = best
    return {"rival": inputs.teams[rival], "player": inputs.names[player],
            "bid": int(np.ceil(inputs.prices[player, 0, 2])) + 1,
            "damage": damage}


def _tw_top_target(inputs: "abm.SimInputs") -> Optional[dict]:
    """Trade Winds' own best wire add (deterministic pre-pass)."""
    st = abm.SimState(inputs, 0)
    targets = abm._rank_team_targets(inputs, st, inputs.my_team, top_k=1)
    if not targets:
        return None
    p = targets[0]
    return {"player": inputs.names[p],
            "bid": int(max(round(inputs.prices[p, 0, 1]), abm.BID_MIN))}


def _fragile_condition(tornado_rows: list[dict]) -> Optional[str]:
    """Plain-language condition for a non-robust recommendation, from the
    tornado's dominant parameter (rule 8.1.5)."""
    if not tornado_rows:
        return "the league behaves the way it has so far this year"
    top = tornado_rows[0]
    label, swing = top["param"], top["swing_p1"]
    if "aggression" in label:
        return ("the league keeps spending hard" if swing > 0
                else "the league sits on its money")
    if "call-up" in label:
        return ("the call-up wave keeps coming" if swing > 0
                else "the call-up wave dries up")
    return ("several managers change how they play" if swing > 0
            else "the league keeps playing the way it has")


# ── Phase 3 report pieces ───────────────────────────────────────────────────

def _world0_policies(inputs: "abm.SimInputs", opp_doc: dict,
                     tw_policy: str = "accumulate") -> list["abm.BotPolicy"]:
    """The unjittered fitted world's 12 policies (market-map counterparties)."""
    world0 = sample_worlds(opp_doc, inputs.teams, 1, seed=0)[0]
    return build_policies(inputs, world0, tw_policy)


def _print_trade_map(inputs: "abm.SimInputs", ours, rivals) -> None:
    print("\n=== TRADE MARKET MAP (current week, real rosters, "
          "deterministic projection view) ===")
    if ours:
        print("Top offers for us (partner accepts per its fitted policy; "
              "ranked by OUR projected points):")
        for i, o in enumerate(ours, 1):
            print(f"{i:2d}. {o.partner:15s} give {' + '.join(o.we_give):42s} "
                  f"get {' + '.join(o.we_get):42s} "
                  f"us {o.my_gain:+.2f} / them {o.partner_gain:+.2f} pts "
                  f"(they need {','.join(o.their_need) or '?'}; "
                  f"we need {','.join(o.our_need) or '?'})")
    else:
        print("No mutually-acceptable offer for us this week.")
    if rivals:
        print("\nRival-rival trades that would hurt us most "
              "(both sides accept):")
        for i, r in enumerate(rivals, 1):
            print(f"{i:2d}. {r.team_a} -> {r.team_b}: "
                  f"{' + '.join(r.a_gives)} for {' + '.join(r.b_gives)}  "
                  f"[{r.team_a} {r.a_gain:+.2f}, {r.team_b} {r.b_gain:+.2f}, "
                  f"us {r.my_damage:+.2f} pts]")
    else:
        print("\nNo mutually-acceptable rival-rival trade found this week.")


def trade_map_report(seed: int = 42, inputs: Optional["abm.SimInputs"] = None,
                     opp_doc: Optional[dict] = None) -> int:
    """Standalone CLI product: the current-week trade market map."""
    warnings.filterwarnings("ignore")
    if inputs is None:
        inputs = abm.build_sim_inputs()
    if opp_doc is None:
        opp_doc = load_or_fit_opponents(teams=inputs.teams)
    ours, rivals = abm.trade_market_map(inputs,
                                        _world0_policies(inputs, opp_doc))
    _print_trade_map(inputs, ours, rivals)
    return 0


def run_sweep_report(n_worlds: Optional[int] = None,
                     n_rollouts: Optional[int] = None, seed: int = 42,
                     fast: bool = False, refit: bool = False,
                     policies: Optional[Sequence[str]] = None) -> int:
    """Build inputs, fit/load opponents, sample worlds, run the sweep, and
    print the regret table, tornado, and the draft Ken Brief."""
    warnings.filterwarnings("ignore")
    t_all = time.perf_counter()
    n_worlds = n_worlds or (FAST_WORLDS if fast else DEFAULT_WORLDS)
    n_rollouts = n_rollouts or (FAST_ROLLOUTS if fast else DEFAULT_ROLLOUTS)

    inputs = abm.build_sim_inputs()
    opp_doc = load_or_fit_opponents(teams=inputs.teams, refit=refit)

    print("\n=== Fitted opponent assignment (edit data/abm_opponents.json "
          "to override) ===")
    hdr = (f"{'team':16s} {'policy':9s} {'alt':9s} {'aggr':>5s} "
           f"{'adds/wk':>7s} {'meanbid':>7s} {'maxbid':>6s} "
           f"{'callup%':>7s} {'early%':>6s}")
    print(hdr)
    for t in inputs.teams:
        e = opp_doc["teams"].get(t, {})
        tag = " (us; runs the swept policy)" if t == abm.DEFAULT_TEAM else ""
        print(f"{t:16s} {e.get('policy', '?'):9s} "
              f"{e.get('alt_policy', '?'):9s} "
              f"{e.get('aggression', 1.0):5.2f} "
              f"{e.get('adds_per_week', 0):7.2f} "
              f"{e.get('mean_bid', 0):7.1f} {e.get('max_bid', 0):6d} "
              f"{100 * e.get('callup_share', 0):6.1f}% "
              f"{100 * e.get('early_spend_share', 0):5.1f}%{tag}")

    worlds = sample_worlds(opp_doc, inputs.teams, n_worlds, seed)
    policy_names = list(policies or TW_POLICY_BUILDERS)
    print(f"\n=== Sweep: {len(policy_names)} policies x {n_worlds} worlds "
          f"x {n_rollouts} rollouts (seed {seed}, CRN-paired) ===")
    res = run_sweep(inputs, worlds, policy_names, n_rollouts, seed)

    table, recommended, extras = regret_summary(res.first, res.policy_names)
    print(f"\n=== REGRET TABLE (Trade Winds P(1st) across "
          f"{n_worlds} opponent worlds) ===")
    show = table.copy()
    for c in ("mean_p1", "worst_p1", "mean_regret", "max_regret",
              "frac_within_noise"):
        show[c] = show[c].round(3)
    print(show.sort_values(["max_regret", "mean_p1"],
                           ascending=[True, False]).to_string(index=False))
    mc_se = float(np.sqrt(0.25 / n_rollouts))
    print(f"[ensemble] Per-cell Monte Carlo SE <= {mc_se:.3f}; regret "
          f"differences inside ~{2 * mc_se:.3f} are noise (plan §7).")
    print(f"[ensemble] Recommended: {recommended} (smallest worst-case "
          f"regret; ties broken by mean P(1st)).")

    rec_ix = res.policy_names.index(recommended)
    tornado_rows = sensitivity_tornado(worlds, extras["p1"][rec_ix])
    print("\n=== SENSITIVITY TORNADO (world-level regression, "
          f"policy = {recommended}) ===")
    if tornado_rows:
        for r in tornado_rows:
            bar = "#" * max(int(round(abs(r["swing_p1"]) * 200)), 1)
            print(f"  {r['param']:42s} swing {r['swing_p1']:+.3f} P(1st) "
                  f"{bar}")
        print("  (swing = P(1st) movement across the parameter's sampled "
              "p10-p90 range)")
    else:
        print("  (too few varied worlds for a regression)")

    # ── Phase 3: trades on vs off (fitted world 0, CRN-paired per policy).
    # The sweep's world-0 cells ARE the trades-on arm; only the trades-off
    # arm needs fresh rollouts (same seeds).
    me = inputs.my_team
    world0 = worlds[0]
    print(f"\n=== TRADES ON vs OFF (fitted world, {n_rollouts} CRN-paired "
          f"rollouts per policy) ===")
    print(f"{'policy':13s} {'P1 on':>7s} {'P1 off':>7s} {'diff':>7s} "
          f"{'+-se':>6s}")
    for pi, pname in enumerate(res.policy_names):
        pols = build_policies(inputs, world0, pname)
        off = abm.run_rollouts(inputs, pols, n_rollouts, seed,
                               callup_rate=world0.callup_rate, trades=False)
        d = res.first[pi, 0] - off.first[:, me]
        se = float(d.std(ddof=1) / np.sqrt(n_rollouts)) if n_rollouts > 1 \
            else 0.0
        print(f"{pname:13s} {res.first[pi, 0].mean():7.3f} "
              f"{off.p_first[me]:7.3f} {d.mean():+7.3f} {se:6.3f}")

    # ── Phase 3: deadline dynamics + rate face-validity (plan §6) ────────
    tbw = res.trades_by_week
    deadline = abm.trade_deadline_date(inputs.year)
    elig = [i for i, dte in enumerate(inputs.week_dates) if dte <= deadline]
    sim_rate = float(tbw[elig].sum() / max(len(elig), 1))
    late_share = (float(tbw[elig[-2:]].sum() / tbw.sum())
                  if len(elig) >= 2 and tbw.sum() > 0 else 0.0)
    try:
        obs = observed_trade_stats()
    except Exception:
        obs = None
    print(f"\n=== DEADLINE DYNAMICS (deadline {deadline}, bylaws General "
          f"Rule 12: trades stop at midnight Aug 31) ===")
    print(f"  simulated: {sim_rate:.2f} trades/week league-wide; "
          f"{100 * late_share:.0f}% of trade activity in the final two "
          f"pre-deadline weeks; 0 after the deadline by construction")
    if obs:
        print(f"  observed 2021-2026: {obs['trades_per_week']:.2f} "
              f"trades/week ({obs['n_trades']} trades; by year "
              f"{obs['rate_by_year']}); {100 * obs['late_two_week_share']:.0f}% "
              f"in the final two pre-deadline weeks")

    # ── Phase 3: current-week trade market map + robust-offer check ─────
    map_policies = _world0_policies(inputs, opp_doc)
    ours, rivals = abm.trade_market_map(inputs, map_policies)
    _print_trade_map(inputs, ours, rivals)

    trade_offer = None
    if ours:
        top = ours[0]
        rec_ix = res.policy_names.index(recommended)
        pols_rec = build_policies(inputs, world0, recommended)
        forced = abm.run_rollouts(
            inputs, pols_rec, n_rollouts, seed,
            callup_rate=world0.callup_rate, trades=True,
            forced_trades=[(me, top.give_ids, top.partner_idx, top.get_ids)])
        d = forced.points[:, me] - res.pts[rec_ix, 0]      # CRN-paired
        p_win = float((d > 0).mean() + 0.5 * (d == 0).mean())
        print(f"\n[ensemble] Top offer forced at week 0: Trade Winds ends "
              f"ahead in {p_win:.0%} of paired rollouts "
              f"(robust-offer bar: 60%).")
        if p_win >= 0.60:
            trade_offer = {
                "partner": top.partner,
                "give": list(top.we_give), "get": list(top.we_get),
                "their_need": _plain_cats(top.their_need),
                "our_need": _plain_cats(top.our_need),
                "p_win": p_win,
            }

    row = table.set_index("policy").loc[recommended]
    robust = float(row["frac_within_noise"]) >= 0.70
    worst_policy = str(table.sort_values(
        ["max_regret", "mean_p1"], ascending=[False, True])
        .iloc[0]["policy"])
    if worst_policy == recommended and len(table) > 1:
        worst_policy = str(table.sort_values(
            ["max_regret", "mean_p1"], ascending=[False, True])
            .iloc[1]["policy"])
    brief = ken_brief(
        recommended=recommended, table=table,
        budget=int(inputs.init_budgets[inputs.my_team]),
        standings_line=_current_standings_line(inputs),
        week_of=inputs.week_dates[0].strftime("%B %d"),
        worst_policy=worst_policy,
        threat=_weekly_top_threat(inputs),
        tw_target=_tw_top_target(inputs),
        fragile_condition=None if robust
        else _fragile_condition(tornado_rows),
        trade_offer=trade_offer,
    )
    print("\n=== KEN BRIEF (draft) ===\n")
    print(brief)

    print(f"\n[ensemble] Sweep {res.elapsed_seconds:.0f}s; total wall time "
          f"{time.perf_counter() - t_all:.0f}s "
          f"({len(policy_names) * n_worlds * n_rollouts} rollouts).")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Trade Winds ABM Phase 2: opponent-world ensemble sweep")
    ap.add_argument("--worlds", type=int, default=None)
    ap.add_argument("--rollouts", type=int, default=None)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--fast", action="store_true",
                    help=f"weekly-use size ({FAST_WORLDS} worlds x "
                         f"{FAST_ROLLOUTS} rollouts)")
    ap.add_argument("--refit-opponents", action="store_true",
                    help="refit data/abm_opponents.json from history, "
                         "overwriting manual edits")
    args = ap.parse_args(argv)
    return run_sweep_report(n_worlds=args.worlds, n_rollouts=args.rollouts,
                            seed=args.seed, fast=args.fast,
                            refit=args.refit_opponents)


if __name__ == "__main__":
    sys.exit(main())
