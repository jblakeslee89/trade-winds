"""
standings_points.py — Marginal standings-points scoring core.

Extracted from strategy.py so that evaluator.py (move/trade verdicts) and
strategy.py (leverage tables, free-agent scans) share one implementation of:

  - roto point scoring (min-rank and tie-split variants)
  - active-lineup selection (top-N by SGP per side)
  - team category totals
  - marginal_points(): if MY roster changes by +adds/-drops, how do my
    projected final roto points change, holding the other teams fixed?

Scoring conventions
-------------------
Two point functions are provided:

  points_min_rank  : ties resolve in the holder's favour. This is
                     strategy.py's original behaviour, kept for
                     category_leverage / scan_free_agents where inputs are
                     continuous projections and exact ties are effectively
                     impossible. Returns an int.
  points_tie_split : the CBS/AYRL rule. Tied teams split the points at
                     stake evenly. Used by marginal_points() so the verdict
                     engine matches how the league actually scores.
                     Returns a float.

Replacement fill (the 2-for-1 problem)
--------------------------------------
AYRL rosters are exactly 14 hitters + 9 pitchers with no bench, so a trade
that sends 2 players for 1 opens a roster slot that in reality gets filled
from the wire. compute_marginal_points() therefore refills any NET
newly-opened slots (per side) with the best available free agent by SGP
before scoring. Slots that were already open before the move stay open in
both the base and the new scenario, keeping the comparison a clean marginal.
Lineups here are side-split top-N with no intra-side position slots, so
"a legal position" resolves to "the same side": an opened hitter slot takes
the best free-agent hitter, an opened pitcher slot the best free-agent
pitcher. A move that consumes a net slot (add 2, drop 1) needs no fill; the
top-N lineup rebuild absorbs it.

Caching
-------
The expensive inputs (season-forecast standings, team lineup pools, the
free-agent pool) are cached at module level, keyed on the mtimes of the
roster/standings JSON files and the projection CSVs. Evaluating one move
touches the scoring core several times (base, after, counterfactual, both
trade sides); with the cache those repeats cost sorts and sums, not a
forecast pipeline re-run.
"""

from __future__ import annotations

import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

import pandas as pd
from league_config import current_year

_ME_DIR = Path(__file__).resolve().parent
if str(_ME_DIR) not in sys.path:
    sys.path.insert(0, str(_ME_DIR))

HIT_CATS = ["hr", "rbi", "r", "sb", "avg"]
PIT_CATS = ["w", "k", "sv", "era", "whip"]
ALL_CATS = HIT_CATS + PIT_CATS
INVERSE_CATS = {"era", "whip"}
RATE_CATS = {"avg", "era", "whip"}
N_TEAMS_POINTS = 12  # best category = 12 points

DEFAULT_TEAM = "Trade Winds"


# ── Roto point scoring ──────────────────────────────────────────────────────

def points_min_rank(value: float, others: list[float], cat: str) -> int:
    """
    Standings points for `value` in `cat` against the other teams' values.
    Best = N, worst = 1. Ties resolve in the holder's favour (min-rank),
    which matches strategy.py's original scoring for continuous projected
    totals (exact ties are effectively never produced by float projections).
    """
    if cat in INVERSE_CATS:
        better = sum(1 for o in others if o < value)   # lower ERA/WHIP is better
    else:
        better = sum(1 for o in others if o > value)
    return (len(others) + 1) - better


def points_tie_split(value: float, others: list[float], cat: str) -> float:
    """
    Standings points with the CBS/AYRL tie rule: tied teams split the points
    at stake evenly. With no ties this equals points_min_rank.
    """
    if cat in INVERSE_CATS:
        better = sum(1 for o in others if o < value)
    else:
        better = sum(1 for o in others if o > value)
    ties = sum(1 for o in others if o == value)
    top = (len(others) + 1) - better
    # The tied block of (ties + 1) teams shares points top, top-1, ..., top-ties.
    return top - ties / 2.0


# ── Category totals over an active lineup ───────────────────────────────────

def cat_totals(active_hit: list[dict], active_pit: list[dict]) -> dict:
    """Team category totals from active hitter and pitcher stat lines."""
    b = {k: sum(p.get(k, 0.0) for p in active_hit) for k in ("hr", "rbi", "r", "sb", "h", "ab")}
    pt = {k: sum(p.get(k, 0.0) for p in active_pit) for k in ("w", "k", "sv", "ip", "er")}
    wip = sum(p.get("whip", 0.0) * p.get("ip", 0.0) for p in active_pit)
    return {
        "hr": b["hr"], "rbi": b["rbi"], "r": b["r"], "sb": b["sb"],
        "avg": b["h"] / b["ab"] if b["ab"] else 0.0,
        "w": pt["w"], "k": pt["k"], "sv": pt["sv"],
        "era": pt["er"] / pt["ip"] * 9 if pt["ip"] else 9.99,
        "whip": wip / pt["ip"] if pt["ip"] else 2.0,
    }


# ── Lineup / roster plumbing (moved verbatim from strategy.py) ──────────────

def active_lineup(year: int, team: str):
    """Return (hitter_lines, pitcher_lines) for the team's best active lineup,
    plus the full candidate pools, all carrying an `_sgp` score."""
    from season_forecast import load_fantasy_rosters, _match_player, _player_line
    from projections import get_season_blended_batting, get_season_blended_pitching
    from sgp_engine import load_or_compute_denominators, compute_player_sgp
    from league_config import get_league_config

    cfg = get_league_config()
    bat = get_season_blended_batting(year)
    pit = get_season_blended_pitching(year)
    den = load_or_compute_denominators()
    rosters = load_fantasy_rosters(year)

    hitters, pitchers = [], []
    for nm in rosters.get(team, []):
        row, side = _match_player(nm, bat, pit)
        if row is None:
            continue
        line = _player_line(row, side)
        try:
            line["_sgp"] = compute_player_sgp(line, den, side=side).get("total_sgp", 0.0)
        except Exception:
            line["_sgp"] = line.get("pa", 0.0) if side == "batting" else line.get("ip", 0.0)
        line["_name"] = nm
        (hitters if side == "batting" else pitchers).append(line)

    hitters.sort(key=lambda d: d["_sgp"], reverse=True)
    pitchers.sort(key=lambda d: d["_sgp"], reverse=True)
    return {
        "hitters": hitters, "pitchers": pitchers,
        "bat_n": cfg.bat_roster_spots, "pit_n": cfg.pit_roster_spots,
        "bat_df": bat, "pit_df": pit, "den": den,
    }


def rostered_names(year: int) -> set:
    """Cleaned names of every currently-rostered player (live scrape)."""
    import json
    out = set()
    p = _ME_DIR / "data" / "rosters" / f"rosters_{year}.json"
    if p.exists():
        try:
            for plist in json.loads(p.read_text()).values():
                for pl in plist:
                    nm = pl.get("player_name") if isinstance(pl, dict) else pl
                    if nm:
                        out.add(_clean_key(nm))
        except Exception:
            pass
    return out


def _clean_key(s) -> str:
    """Accent-stripped, lowercased name key for roster/pool matching."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", str(s))
                   if not unicodedata.combining(ch)).lower().strip()


# ── Pure scoring core (fully injectable; unit-testable without data files) ──

@dataclass
class MarginalResult:
    """Result of one marginal-points computation."""
    delta_pts:    float                      # sum of per-category point swings
    cat_deltas:   dict[str, float]           # cat -> new_pts - base_pts
    base_points:  dict[str, float]           # cat -> points before the move
    new_points:   dict[str, float]           # cat -> points after the move
    fill_players: list[str] = field(default_factory=list)   # wire fills used
    added:        list[str] = field(default_factory=list)   # names added to pool
    dropped:      list[str] = field(default_factory=list)   # names removed


def _line_side(line: dict) -> str:
    side = line.get("_side")
    if side:
        return side
    return "batting" if "ab" in line else "pitching"


def _top_n(pool: list[dict], n: int) -> list[dict]:
    return sorted(pool, key=lambda d: d.get("_sgp", 0.0), reverse=True)[:n]


def compute_marginal_points(
    pool_hit: Sequence[dict],
    pool_pit: Sequence[dict],
    bat_n: int,
    pit_n: int,
    others_by_cat: dict[str, list[float]],
    add_lines: Sequence[dict] = (),
    drop_names: Sequence[str] = (),
    fa_hit: Sequence[dict] = (),
    fa_pit: Sequence[dict] = (),
    replacement_fill: bool = True,
    point_fn: Callable[[float, list[float], str], float] = points_tie_split,
    anchor_totals: Optional[dict] = None,
) -> MarginalResult:
    """
    Score a roster change against fixed opponents.

    pool_hit / pool_pit : the team's full candidate pools (stat-line dicts
        carrying `_sgp` and `_name`), before the move.
    others_by_cat       : {cat: [other teams' final category values]}, held fixed.
    add_lines           : stat-line dicts for players entering the pool.
    drop_names          : names leaving the pool (matched accent/case-insensitively).
    fa_hit / fa_pit     : available free-agent stat lines used for replacement
        fill when the move opens a NET roster slot on a side.
    anchor_totals       : optional {cat: value} to use as the team's BASELINE
        category totals instead of the raw active-lineup sums. The lineup
        change is then applied as a delta on top of the anchor. Pass the
        team's own season-forecast row here so the baseline sits on the same
        scale (banked actuals + ROS) as others_by_cat; the raw lineup sums
        are per-player season blends and can drift badly for categories
        where banked production came from players no longer rostered (SV is
        the worst case). Rate categories get the rate delta added to the
        anchored rate, an approximation consistent with the rest of the
        strategy machinery.
    """
    cats = [c for c in ALL_CATS if c in others_by_cat]

    pool_hit = list(pool_hit)
    pool_pit = list(pool_pit)

    # Baseline: current best active lineup, scored against fixed opponents.
    base_tot = cat_totals(_top_n(pool_hit, bat_n), _top_n(pool_pit, pit_n))
    scored_base = dict(base_tot)
    if anchor_totals:
        for c in cats:
            if c in anchor_totals and anchor_totals[c] is not None:
                scored_base[c] = float(anchor_totals[c])
    base_pts = {c: point_fn(scored_base[c], others_by_cat[c], c) for c in cats}

    # Apply the roster delta to the pools.
    drop_keys = {_clean_key(n) for n in drop_names}
    dropped = [p.get("_name", "") for p in pool_hit + pool_pit
               if _clean_key(p.get("_name", "")) in drop_keys]
    new_hit = [p for p in pool_hit if _clean_key(p.get("_name", "")) not in drop_keys]
    new_pit = [p for p in pool_pit if _clean_key(p.get("_name", "")) not in drop_keys]

    added = []
    for line in add_lines:
        (new_hit if _line_side(line) == "batting" else new_pit).append(line)
        added.append(line.get("_name", ""))

    # Replacement fill: refill only slots this move newly opened, per side.
    fills: list[str] = []
    if replacement_fill:
        in_pool = {_clean_key(p.get("_name", "")) for p in new_hit + new_pit}
        for pool, new_pool, fa_pool, n in (
            (pool_hit, new_hit, fa_hit, bat_n),
            (pool_pit, new_pit, fa_pit, pit_n),
        ):
            base_active = min(n, len(pool))
            need = base_active - min(n, len(new_pool))
            if need <= 0:
                continue
            candidates = sorted(
                (f for f in fa_pool
                 if _clean_key(f.get("_name", "")) not in in_pool
                 and _clean_key(f.get("_name", "")) not in drop_keys),
                key=lambda d: d.get("_sgp", 0.0), reverse=True,
            )
            for f in candidates[:need]:
                new_pool.append(f)
                fills.append(f.get("_name", ""))
                in_pool.add(_clean_key(f.get("_name", "")))

    new_tot = cat_totals(_top_n(new_hit, bat_n), _top_n(new_pit, pit_n))
    scored_new = dict(new_tot)
    if anchor_totals:
        # Apply the lineup change as a delta on top of the anchored baseline.
        for c in cats:
            scored_new[c] = scored_base[c] + (new_tot[c] - base_tot[c])
    new_pts = {c: point_fn(scored_new[c], others_by_cat[c], c) for c in cats}

    cat_deltas = {c: new_pts[c] - base_pts[c] for c in cats}
    return MarginalResult(
        delta_pts    = sum(cat_deltas.values()),
        cat_deltas   = cat_deltas,
        base_points  = base_pts,
        new_points   = new_pts,
        fill_players = fills,
        added        = added,
        dropped      = dropped,
    )


# ── Module-level caches (keyed on data-file mtimes) ─────────────────────────

_forecast_cache: dict[int, tuple] = {}          # year -> (stamp, standings_df)
_pool_cache: dict[tuple, tuple] = {}            # (year, team) -> (stamp, pools)
_fa_cache: dict[int, tuple] = {}                # year -> (stamp, (fa_hit, fa_pit))


def _data_stamp(year: int) -> tuple:
    """Mtime fingerprint of every input that can change the scoring baseline."""
    parts = []
    for p in (
        _ME_DIR / "data" / "rosters" / f"rosters_{year}.json",
        _ME_DIR / "data" / "rosters" / f"fantasy_rosters_{year}.json",
        _ME_DIR / "data" / "rosters" / f"available_{year}.json",
        _ME_DIR / "data" / "league_history" / f"standings_{year}.json",
    ):
        if p.exists():
            parts.append((p.name, p.stat().st_mtime))
    proj_dir = _ME_DIR / "data" / "projections"
    if proj_dir.exists():
        for p in sorted(proj_dir.glob("*.csv")):
            parts.append((p.name, p.stat().st_mtime))
    return tuple(parts)


def invalidate_caches() -> None:
    """Clear all module-level caches (e.g. after a manual data refresh)."""
    _forecast_cache.clear()
    _pool_cache.clear()
    _fa_cache.clear()


def get_forecast_standings(year: int) -> pd.DataFrame:
    """Season-forecast standings (one row per team), cached per data stamp."""
    stamp = _data_stamp(year)
    hit = _forecast_cache.get(year)
    if hit and hit[0] == stamp:
        return hit[1]
    from season_forecast import run_season_forecast
    standings, _meta = run_season_forecast(year)
    if standings is None or standings.empty:
        raise RuntimeError("season forecast returned no standings")
    _forecast_cache[year] = (stamp, standings)
    return standings


def get_team_pools(year: int, team: str) -> dict:
    """active_lineup(year, team), cached per data stamp."""
    stamp = _data_stamp(year)
    key = (year, team)
    hit = _pool_cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    pools = active_lineup(year, team)
    if not pools["hitters"] and not pools["pitchers"]:
        raise RuntimeError(f"no roster/projection data for team '{team}'")
    _pool_cache[key] = (stamp, pools)
    return pools


def get_fa_lines(year: int) -> tuple[list[dict], list[dict]]:
    """
    Stat lines (with `_sgp`, `_name`, `position`) for every currently
    available free agent, split (hitters, pitchers), sorted by SGP descending.
    Cached per data stamp.
    """
    stamp = _data_stamp(year)
    hit = _fa_cache.get(year)
    if hit and hit[0] == stamp:
        return hit[1]

    from roster import load_available_players
    from season_forecast import _match_player, _player_line
    from projections import get_season_blended_batting, get_season_blended_pitching
    from sgp_engine import load_or_compute_denominators, compute_player_sgp

    avail = load_available_players(year) or []
    bat = get_season_blended_batting(year)
    pit = get_season_blended_pitching(year)
    den = load_or_compute_denominators()
    taken = rostered_names(year)

    fa_hit: list[dict] = []
    fa_pit: list[dict] = []
    for fa in avail:
        if fa.get("on_il"):
            continue
        name = fa.get("player_name", "")
        if not name or _clean_key(name) in taken:
            continue
        row, side = _match_player(name, bat, pit)
        if row is None:
            continue
        line = _player_line(row, side)
        try:
            line["_sgp"] = compute_player_sgp(line, den, side=side).get("total_sgp", 0.0)
        except Exception:
            line["_sgp"] = line.get("pa", 0.0) if side == "batting" else line.get("ip", 0.0)
        line["_name"] = name
        line["_side"] = side
        line["position"] = fa.get("position", "")
        (fa_hit if side == "batting" else fa_pit).append(line)

    fa_hit.sort(key=lambda d: d["_sgp"], reverse=True)
    fa_pit.sort(key=lambda d: d["_sgp"], reverse=True)
    _fa_cache[year] = (stamp, (fa_hit, fa_pit))
    return fa_hit, fa_pit


def others_by_cat(year: int, team: str,
                  standings: Optional[pd.DataFrame] = None) -> dict[str, list[float]]:
    """Fixed opponents' final category values, per category, excluding `team`."""
    if standings is None:
        standings = get_forecast_standings(year)
    if team not in set(standings["team"]):
        raise ValueError(f"team '{team}' not in forecast standings")
    return {c: [float(standings[standings.team == t][c].iloc[0])
                for t in standings.team if t != team] for c in ALL_CATS}


def team_anchor(year: int, team: str,
                standings: Optional[pd.DataFrame] = None) -> dict[str, float]:
    """
    The team's own forecast category totals (banked actuals + ROS), used to
    anchor the marginal-points baseline on the same scale as the opponents.
    """
    if standings is None:
        standings = get_forecast_standings(year)
    row = standings[standings.team == team]
    if row.empty:
        raise ValueError(f"team '{team}' not in forecast standings")
    return {c: float(row[c].iloc[0]) for c in ALL_CATS if c in row.columns}


# ── Public convenience API ──────────────────────────────────────────────────

def marginal_points(
    team: str = DEFAULT_TEAM,
    add: Optional[Sequence[str]] = None,
    drop: Optional[Sequence[str]] = None,
    year: int = current_year(),
    replacement_fill: bool = True,
    standings: Optional[pd.DataFrame] = None,
) -> dict:
    """
    Marginal projected final roto points for a roster change.

    Answers: if `team`'s roster changes by +add / -drop, how do its projected
    final standings points change, holding every other team fixed?

    Returns a dict:
        delta_pts     float, net point swing (tie-split scoring)
        cat_deltas    {cat: point swing} (zero entries omitted)
        base_points / new_points   full per-category point maps
        fill_players  wire fills used for net-opened slots
        unmatched     add names with no projection match
    """
    pools = get_team_pools(year, team)
    others = others_by_cat(year, team, standings)
    anchor = team_anchor(year, team, standings)

    from season_forecast import _match_player, _player_line
    from sgp_engine import compute_player_sgp

    add_lines: list[dict] = []
    unmatched: list[str] = []
    for name in (add or []):
        row, side = _match_player(name, pools["bat_df"], pools["pit_df"])
        if row is None:
            unmatched.append(name)
            continue
        line = _player_line(row, side)
        try:
            line["_sgp"] = compute_player_sgp(line, pools["den"], side=side).get("total_sgp", 0.0)
        except Exception:
            line["_sgp"] = line.get("pa", 0.0) if side == "batting" else line.get("ip", 0.0)
        line["_name"] = name
        line["_side"] = side
        add_lines.append(line)

    fa_hit: Sequence[dict] = ()
    fa_pit: Sequence[dict] = ()
    if replacement_fill:
        try:
            fa_hit, fa_pit = get_fa_lines(year)
        except Exception:
            pass  # no FA cache: fills are simply unavailable

    res = compute_marginal_points(
        pools["hitters"], pools["pitchers"], pools["bat_n"], pools["pit_n"],
        others, add_lines, list(drop or []), fa_hit, fa_pit,
        replacement_fill=replacement_fill, anchor_totals=anchor,
    )
    return {
        "delta_pts":    round(res.delta_pts, 2),
        "cat_deltas":   {c: round(d, 2) for c, d in res.cat_deltas.items() if d},
        "base_points":  res.base_points,
        "new_points":   res.new_points,
        "fill_players": res.fill_players,
        "added":        res.added,
        "dropped":      res.dropped,
        "unmatched":    unmatched,
    }


def best_alternative(
    team: str = DEFAULT_TEAM,
    year: int = current_year(),
    side: Optional[str] = None,
    exclude: Sequence[str] = (),
    standings: Optional[pd.DataFrame] = None,
    top_n: int = 1,
) -> list[dict]:
    """
    The wire-baseline counterfactual: rank available free agents (optionally
    restricted to one side, i.e. the same lineup slot type as the player being
    evaluated) by the marginal points a straight add would produce for `team`.

    Returns up to top_n dicts: {player, position, side, delta_pts, cat_deltas}.
    """
    pools = get_team_pools(year, team)
    others = others_by_cat(year, team, standings)
    anchor = team_anchor(year, team, standings)
    fa_hit, fa_pit = get_fa_lines(year)

    if side == "batting":
        candidates = fa_hit
    elif side == "pitching":
        candidates = fa_pit
    else:
        candidates = list(fa_hit) + list(fa_pit)

    excl = {_clean_key(n) for n in exclude}
    results = []
    for fa in candidates:
        if _clean_key(fa.get("_name", "")) in excl:
            continue
        res = compute_marginal_points(
            pools["hitters"], pools["pitchers"], pools["bat_n"], pools["pit_n"],
            others, add_lines=[fa], replacement_fill=False,
            anchor_totals=anchor,
        )
        results.append({
            "player":     fa.get("_name", ""),
            "position":   fa.get("position", ""),
            "side":       fa.get("_side", ""),
            "delta_pts":  round(res.delta_pts, 2),
            "cat_deltas": {c: round(d, 2) for c, d in res.cat_deltas.items() if d},
        })

    results.sort(key=lambda r: r["delta_pts"], reverse=True)
    return results[:top_n]
