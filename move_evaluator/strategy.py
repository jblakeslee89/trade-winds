"""
strategy.py — Strategic insights from the season forecast.

Turns the projected final standings (season_forecast.py) into defensible,
roto-aware strategy:

  1. category_leverage(year, team)
       Per-category leverage table: projected value, standings points, the
       production needed to GAIN a point (gap up to the team one place ahead),
       and the CUSHION before losing a point (gap down to the team behind).
       Roto points are won at the margin, so these two numbers — not the raw
       totals — are what every pickup/trade decision should key on.

  2. scan_free_agents(year, team, top_n)
       Ranks currently-available players by the MARGINAL roto points they would
       add to this team: simulate adding the player to the active lineup
       (displacing the weakest same-side starter by SGP), recompute the team's
       category points against the rest of the league held fixed, and report the
       net point swing plus the per-category breakdown.

  3. strategy_report(year, team)
       Bundles the two plus a short narrative (where the cheap points are, what
       is tradeable surplus, what to protect).

The available-player pool is cross-filtered against the live roster scrape so a
just-completed add that CBS's "available" page hasn't dropped yet cannot be
recommended.

CLI:
    python3 strategy.py            # Trade Winds, full report
    python3 strategy.py "Gems" 25  # another team, top 25 pickups
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import pandas as pd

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


# ── Roto points helper ──────────────────────────────────────────────────────

def _points(value: float, others: list[float], cat: str) -> int:
    """
    Standings points for `value` in `cat` against the other teams' values.
    Best = 12, worst = 1. Ties resolve in the holder's favour (min-rank), which
    matches season_forecast's scoring for the continuous projected totals used
    here (exact ties are effectively never produced by float projections).
    """
    if cat in INVERSE_CATS:
        better = sum(1 for o in others if o < value)   # lower ERA/WHIP is better
    else:
        better = sum(1 for o in others if o > value)
    return (len(others) + 1) - better


def _fmt(value: Optional[float], cat: str) -> str:
    if value is None:
        return "—"
    return f"{value:.3f}" if cat in RATE_CATS else f"{value:.0f}"


# ── Forecast / lineup plumbing ──────────────────────────────────────────────

def _load_forecast(year: int, standings: Optional[pd.DataFrame]):
    from season_forecast import run_season_forecast
    if standings is None:
        standings, meta = run_season_forecast(year)
    else:
        meta = {}
    return standings, meta


def _active_lineup(year: int, team: str):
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


def _cat_totals(active_hit: list[dict], active_pit: list[dict]) -> dict:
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


# ── 1. Category leverage ────────────────────────────────────────────────────

def category_leverage(year: int = 2026, team: str = DEFAULT_TEAM,
                      standings: Optional[pd.DataFrame] = None) -> list[dict]:
    """
    Per-category leverage for `team`. Each row:
        cat, side, value, points, gap_up, cushion, klass
    gap_up   = production needed to pass the team one place ahead (None if 1st)
    cushion  = production margin before being passed (None if last)
    klass    = MAXED / STRONG / TARGET / PUNT / AT-RISK
    """
    standings, _ = _load_forecast(year, standings)
    if team not in set(standings["team"]):
        raise ValueError(f"team '{team}' not in forecast")

    rows = []
    for cat in ALL_CATS:
        ordered = standings.sort_values(cat, ascending=(cat in INVERSE_CATS))
        names = list(ordered["team"])
        vals = dict(zip(ordered["team"], ordered[cat]))
        v = float(vals[team])
        all_vals = [float(x) for x in vals.values()]
        spread = max(max(all_vals) - min(all_vals), 1e-9)
        pts = _points(v, [float(x) for t, x in vals.items() if t != team], cat)
        idx = names.index(team)
        gap_up = abs(vals[names[idx - 1]] - v) if idx > 0 else None
        cushion = abs(v - vals[names[idx + 1]]) if idx < len(names) - 1 else None
        # Normalize by league spread so categories are comparable.
        gap_up_norm = (gap_up / spread) if gap_up is not None else None
        cushion_norm = (cushion / spread) if cushion is not None else None

        at_risk = (cushion_norm is not None and cushion_norm <= 0.05 and pts < 12)
        if pts >= 12:
            klass = "MAXED"
        elif gap_up_norm is not None and gap_up_norm <= 0.12:
            klass = "GAINABLE"          # a point is cheap to grab here
        elif pts <= 3 and (gap_up_norm is None or gap_up_norm >= 0.30):
            klass = "PUNT"              # too far back to climb cheaply
        elif pts >= 9:
            klass = "STRONG"
        else:
            klass = "HOLD"

        rows.append({
            "cat": cat, "side": "hit" if cat in HIT_CATS else "pit",
            "value": v, "points": pts, "gap_up": gap_up, "cushion": cushion,
            "gap_up_norm": gap_up_norm, "cushion_norm": cushion_norm,
            "spread": spread, "at_risk": at_risk, "klass": klass,
        })
    return rows


# ── 2. Free-agent marginal-points scan ──────────────────────────────────────

def scan_free_agents(year: int = 2026, team: str = DEFAULT_TEAM, top_n: int = 20,
                    standings: Optional[pd.DataFrame] = None) -> list[dict]:
    """
    Rank available players by marginal roto points added to `team`.
    Each result: {player, position, side, delta_pts, cat_deltas{cat:Δpts}}.
    """
    from season_forecast import _match_player, _player_line
    from sgp_engine import compute_player_sgp
    try:
        from roster import load_available_players
        avail = load_available_players(year) or []
    except Exception:
        avail = []
    if not avail:
        return []

    standings, _ = _load_forecast(year, standings)
    lu = _active_lineup(year, team)
    bat, pit, den = lu["bat_df"], lu["pit_df"], lu["den"]
    bat_n, pit_n = lu["bat_n"], lu["pit_n"]
    full_hit, full_pit = lu["hitters"], lu["pitchers"]
    act_hit, act_pit = full_hit[:bat_n], full_pit[:pit_n]

    # League values held fixed (other 11 teams) per category.
    others = {c: [float(standings[standings.team == t][c].iloc[0])
                  for t in standings.team if t != team] for c in ALL_CATS}
    base_tot = _cat_totals(act_hit, act_pit)
    base_pts = {c: _points(base_tot[c], others[c], c) for c in ALL_CATS}

    # Safety net: exclude players already on ANY roster (CBS "available" can lag).
    rostered = _rostered_names(year)

    import unicodedata
    def _clean(s):
        return "".join(ch for ch in unicodedata.normalize("NFKD", str(s))
                       if not unicodedata.combining(ch)).lower().strip()

    results = []
    for fa in avail:
        if fa.get("on_il"):
            continue
        name = fa.get("player_name", "")
        if _clean(name) in rostered:
            continue
        row, side = _match_player(name, bat, pit)
        if row is None:
            continue
        line = _player_line(row, side)
        try:
            line["_sgp"] = compute_player_sgp(line, den, side=side).get("total_sgp", 0.0)
        except Exception:
            line["_sgp"] = line.get("pa", 0.0) if side == "batting" else line.get("ip", 0.0)

        if side == "batting":
            new_hit = sorted(full_hit + [line], key=lambda d: d["_sgp"], reverse=True)[:bat_n]
            tot = _cat_totals(new_hit, act_pit)
        else:
            new_pit = sorted(full_pit + [line], key=lambda d: d["_sgp"], reverse=True)[:pit_n]
            tot = _cat_totals(act_hit, new_pit)

        cat_deltas = {c: _points(tot[c], others[c], c) - base_pts[c] for c in ALL_CATS}
        delta = sum(cat_deltas.values())
        if delta > 0:
            results.append({
                "player": name, "position": fa.get("position", ""), "side": side,
                "delta_pts": round(delta, 1),
                "cat_deltas": {c: d for c, d in cat_deltas.items() if d != 0},
            })

    results.sort(key=lambda r: r["delta_pts"], reverse=True)
    return results[:top_n]


def _rostered_names(year: int) -> set:
    """Cleaned names of every currently-rostered player (live scrape)."""
    import json, unicodedata
    def _clean(s):
        return "".join(ch for ch in unicodedata.normalize("NFKD", str(s))
                       if not unicodedata.combining(ch)).lower().strip()
    out = set()
    p = _ME_DIR / "data" / "rosters" / f"rosters_{year}.json"
    if p.exists():
        try:
            for plist in json.loads(p.read_text()).values():
                for pl in plist:
                    nm = pl.get("player_name") if isinstance(pl, dict) else pl
                    if nm:
                        out.add(_clean(nm))
        except Exception:
            pass
    return out


# ── 3. Combined report + narrative ──────────────────────────────────────────

def strategy_report(year: int = 2026, team: str = DEFAULT_TEAM, top_n: int = 15) -> dict:
    standings, meta = _load_forecast(year, None)
    lev = category_leverage(year, team, standings=standings)
    fas = scan_free_agents(year, team, top_n=top_n, standings=standings)
    narrative = build_narrative(team, lev, fas)
    by = {r["cat"]: r for r in lev}
    return {
        "team": team, "year": year,
        "hit_points": sum(by[c]["points"] for c in HIT_CATS),
        "pit_points": sum(by[c]["points"] for c in PIT_CATS),
        "total_points": sum(r["points"] for r in lev),
        "leverage": lev, "pickups": fas,
        "narrative": narrative, "meta": meta,
    }


def build_narrative(team: str, lev: list[dict], fas: list[dict]) -> list[str]:
    by = {r["cat"]: r for r in lev}
    lines: list[str] = []

    hit_pts = sum(by[c]["points"] for c in HIT_CATS)
    pit_pts = sum(by[c]["points"] for c in PIT_CATS)
    lines.append(f"Hitting {hit_pts}/60   |   Pitching {pit_pts}/60   |   Total {hit_pts + pit_pts}/120")

    # Cheapest points to gain: every non-maxed cat ranked by normalized gap-up.
    cheap = [r for r in lev if r["gap_up_norm"] is not None and r["points"] < 12]
    cheap.sort(key=lambda r: r["gap_up_norm"])
    if cheap:
        tags = ", ".join(f"{r['cat'].upper()} (+1 ≈ {_fmt(r['gap_up'], r['cat'])})" for r in cheap[:3])
        lines.append(f"Cheapest points to gain: {tags}.")

    # Tradeable surplus: largest cushions among non-maxed cats.
    surplus = [r for r in lev if r["cushion_norm"] is not None and r["points"] <= 11]
    surplus.sort(key=lambda r: -r["cushion_norm"])
    big = [r for r in surplus if r["cushion_norm"] >= 0.20][:2]
    if big:
        tags = ", ".join(f"{r['cat'].upper()} (cushion {_fmt(r['cushion'], r['cat'])})" for r in big)
        lines.append(f"Tradeable surplus (shed without losing a point): {tags}.")

    protect = [r for r in lev if r["at_risk"]]
    protect.sort(key=lambda r: r["cushion_norm"])
    if protect:
        tags = ", ".join(f"{r['cat'].upper()} (only {_fmt(r['cushion'], r['cat'])} cushion)"
                         for r in protect[:3])
        lines.append(f"Defend (one bad stretch loses the point): {tags}.")

    punts = [r["cat"].upper() for r in lev if r["klass"] == "PUNT"]
    if punts:
        lines.append(f"Likely punts (too far to climb cheaply): {', '.join(punts)}.")

    if fas:
        bats = sum(1 for f in fas[:10] if f["side"] == "batting")
        lean = "hitting" if bats >= 5 else "pitching"
        lines.append(f"Free-agent value leans {lean}: {bats} of the top 10 pickups are bats.")
    return lines


# ── CLI ──────────────────────────────────────────────────────────────────────

def _print_report(rep: dict):
    print(f"\n=== STRATEGY: {rep['team']} ({rep['year']}) ===")
    for ln in rep["narrative"]:
        print("  " + ln)
    print("\n  CATEGORY LEVERAGE")
    print(f"  {'CAT':<5}{'Proj':>9}{'Pts':>5}{'+1 needs':>12}{'cushion':>11}   class")
    for r in rep["leverage"]:
        tag = r["klass"] + ("  ⚠defend" if r["at_risk"] else "")
        print(f"  {r['cat'].upper():<5}{_fmt(r['value'], r['cat']):>9}{r['points']:>5}"
              f"{_fmt(r['gap_up'], r['cat']):>12}{_fmt(r['cushion'], r['cat']):>11}   {tag}")
    print("\n  TOP AVAILABLE PICKUPS (marginal roto points)")
    print(f"  {'Δpts':>5}  {'Player':<24}{'Pos':<7}{'gains'}")
    for f in rep["pickups"]:
        gains = " ".join(f"{c.upper()}{d:+d}" for c, d in sorted(
            f["cat_deltas"].items(), key=lambda kv: -kv[1]))
        print(f"  {f['delta_pts']:>+5.1f}  {f['player']:<24}{f['position']:<7}{gains}")


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    team = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_TEAM
    topn = int(sys.argv[2]) if len(sys.argv) > 2 else 15
    _print_report(strategy_report(2026, team, top_n=topn))
