"""
roster_advisor.py — Roster-pressure advisor for Trade Winds.

When you are forced to shed players (you are over the roster limit, or a
mandatory cut is due) the naive move is to drop your lowest-value player for
nothing. Often a better move exists: one of the pieces you would cut still has
trade value, so you can SELL it for a need instead of dropping it for zero.

This module makes that decision systematic. Given a team and how many cuts you
owe, it:
  1. Values every player on the roster (true-ROS SGP + market unit value).
  2. Ranks the cut candidates from least valuable up.
  3. Tags each candidate DROP (replacement-level, no trade value) or SHOP
     (has trade value, sell before you drop).
  4. For SHOP candidates, names the trade partners whose projected category
     needs match what that player provides, and reminds you which of YOUR OWN
     categories to ask for in return.

All valuation uses the true rest-of-season feed (Steamer ROS only), the same
feed the season forecast and the patched trade evaluator use.

Public API:
  roster_pressure_report(team, year, drop_pitchers, drop_hitters) -> dict
  print_report(report) -> None

CLI:
  python3 roster_advisor.py "Trade Winds" --pit 1
  python3 roster_advisor.py "Trade Winds" --pit 1 --bat 1
  python3 roster_advisor.py "Trade Winds"            # just shows weakest links
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Optional

import pandas as pd

import projections
from sgp_engine import (
    compute_all_unit_values,
    compute_player_sgp,
    load_or_compute_denominators,
)
from league_config import get_league_config
from league_config import current_year

DATA_DIR = Path(__file__).resolve().parent / "data"
SCRAPE_ROSTER = DATA_DIR / "rosters" / "rosters_{year}.json"

MY_TEAM = "Trade Winds"

# A cut candidate with at least this much market value is worth shopping
# rather than dropping for nothing. Calibrated to the true-ROS unit scale:
# replacement-level arms grade ~0, mid-rotation/bench pieces ~2+.
SHOP_THRESHOLD_UNITS = 2.0

# A team "needs" a category if its projected points there are at or below this
# (12 = category win, 1 = last). Bottom third of the league.
NEED_POINTS_MAX = 4

BAT_CATS = ["hr", "rbi", "r", "sb", "avg"]
PIT_CATS = ["w", "k", "sv", "era", "whip"]
# Rate stats where a LOWER number is better; strength is judged by SGP sign,
# so this is only used for human-readable labelling.
RATE_CATS = {"avg", "era", "whip"}


# ---------------------------------------------------------------------------
# Name normalisation + matching
# ---------------------------------------------------------------------------

def _norm(s: str) -> str:
    """Accent-strip, lowercase, drop punctuation; reconcile Louie/Louis."""
    if not isinstance(s, str):
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = s.lower().replace(".", "").replace("'", "").strip()
    return s.replace("louie", "louis")


def _match_row(name: str, df: pd.DataFrame, key: str = "__n") -> Optional[dict]:
    """Exact normalised match, then a forgiving contains-match fallback."""
    n = _norm(name)
    hit = df[df[key] == n]
    if not hit.empty:
        return hit.iloc[0].to_dict()
    # contains either direction (handles "Bobby Witt" vs "Bobby Witt Jr.")
    mask = df[key].str.contains(n, na=False) | df[key].apply(lambda x: x in n if x else False)
    hit = df[mask]
    if not hit.empty:
        return hit.iloc[0].to_dict()
    # nickname fallback: same last name + same first initial
    # (handles "Nate Lowe" vs "Nathaniel Lowe", "Mike" vs "Michael").
    parts = n.split()
    if len(parts) >= 2:
        first_i, last = parts[0][:1], parts[-1]
        def _li(x: str) -> bool:
            xp = x.split()
            return len(xp) >= 2 and xp[-1] == last and xp[0][:1] == first_i
        hit = df[df[key].apply(_li)]
        if not hit.empty:
            # disambiguate by playing time when present (most PA / IP wins)
            for col in ("pa", "ip"):
                if col in hit.columns:
                    hit = hit.sort_values(col, ascending=False)
                    break
            return hit.iloc[0].to_dict()
    return None


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def _load_roster(team: str, year: int) -> list[dict]:
    fp = Path(str(SCRAPE_ROSTER).format(year=year))
    rosters = json.loads(fp.read_text())
    if team not in rosters:
        raise KeyError(f"{team!r} not in {fp.name}. Teams: {list(rosters)}")
    return rosters[team]


def _value_tables(year: int):
    """Return (unit_table, batting_df, pitching_df, denominators), all on the
    true rest-of-season feed and indexed by a normalised-name column."""
    den = load_or_compute_denominators()
    bat = projections._true_ros_batting().copy()
    pit = projections._true_ros_pitching().copy()
    bat.columns = [c.lower() for c in bat.columns]
    pit.columns = [c.lower() for c in pit.columns]
    bat["__n"] = bat["player_name"].map(_norm)
    pit["__n"] = pit["player_name"].map(_norm)
    units = compute_all_unit_values(
        projections._true_ros_batting(), projections._true_ros_pitching(), den, year=year
    )
    units["__n"] = units["player_name"].map(_norm)
    return units, bat, pit, den


def _is_pitcher(roster_entry: dict) -> bool:
    return "P" in str(roster_entry.get("position", "")).split(",")


# ---------------------------------------------------------------------------
# Per-player valuation
# ---------------------------------------------------------------------------

def _value_player(entry: dict, units, bat, pit, den) -> dict:
    name = entry["player_name"]
    side = "pitching" if _is_pitcher(entry) else "batting"
    src = pit if side == "pitching" else bat
    row = _match_row(name, src)
    sgp_by_cat: dict[str, float] = {}
    total_sgp = 0.0
    if row is not None:
        sgp = compute_player_sgp(row, den, side=side)
        sgp_by_cat = {k: v for k, v in sgp.items() if isinstance(v, (int, float)) and k != "total_sgp"}
        total_sgp = sum(sgp_by_cat.values())
    urow = _match_row(name, units)
    unit_value = float(urow["unit_value"]) if urow and "unit_value" in urow else 0.0
    return {
        "name": name,
        "side": side,
        "on_il": bool(entry.get("on_il", False)),
        "position": entry.get("position", ""),
        "mlb_team": entry.get("mlb_team", ""),
        "sgp": round(total_sgp, 2),
        "units": round(unit_value, 1),
        "sgp_by_cat": sgp_by_cat,
        "matched": row is not None,
    }


def _strength_cats(pv: dict, top: int = 3) -> list[str]:
    """The categories this player most helps (positive SGP), best first."""
    cats = BAT_CATS if pv["side"] == "batting" else PIT_CATS
    scored = [(c, pv["sgp_by_cat"].get(c, 0.0)) for c in cats]
    scored = [(c, v) for c, v in scored if v > 0.05]
    scored.sort(key=lambda x: -x[1])
    return [c for c, _ in scored[:top]]


# ---------------------------------------------------------------------------
# League-wide category needs (from the season forecast)
# ---------------------------------------------------------------------------

def _team_category_points(year: int) -> dict[str, dict[str, float]]:
    """team -> {category: projected points (12 = best)} from the ROS forecast."""
    import season_forecast as sf
    df, _ = sf.run_season_forecast(year)
    out: dict[str, dict[str, float]] = {}
    for _, r in df.iterrows():
        out[r["team"]] = {c: float(r.get(f"{c}_rank", 0)) for c in BAT_CATS + PIT_CATS}
    return out


def _shop_targets(strengths: list[str], my_team: str,
                  team_points: dict[str, dict[str, float]]) -> list[dict]:
    """Teams whose projected needs intersect this player's strengths."""
    targets = []
    for team, pts in team_points.items():
        if team == my_team:
            continue
        matched = [c for c in strengths if pts.get(c, 12) <= NEED_POINTS_MAX]
        if matched:
            # deficit weight = how badly they need it (lower points = more)
            deficit = sum(NEED_POINTS_MAX + 1 - pts[c] for c in matched)
            targets.append({"team": team, "needs": matched, "deficit": deficit})
    targets.sort(key=lambda t: -t["deficit"])
    return targets


def _my_weak_cats(my_team: str, team_points: dict[str, dict[str, float]]) -> list[str]:
    pts = team_points.get(my_team, {})
    weak = [(c, p) for c, p in pts.items() if p <= NEED_POINTS_MAX]
    weak.sort(key=lambda x: x[1])
    return [c for c, _ in weak]


# ---------------------------------------------------------------------------
# Main report
# ---------------------------------------------------------------------------

def roster_pressure_report(
    team: str = MY_TEAM,
    year: int = current_year(),
    drop_pitchers: int = 0,
    drop_hitters: int = 0,
) -> dict:
    """
    Build a roster-pressure recommendation.

    Args:
      team:          which fantasy team to advise.
      year:          season.
      drop_pitchers: how many pitchers you must shed (0 = just show the pack).
      drop_hitters:  how many hitters you must shed.

    Returns a dict with per-side cut candidates, each tagged DROP or SHOP, and
    shop targets for the SHOP ones.
    """
    roster = _load_roster(team, year)
    units, bat, pit, den = _value_tables(year)
    valued = [_value_player(e, units, bat, pit, den) for e in roster]

    cfg = get_league_config(year)
    active = {
        "pitching": [p for p in valued if p["side"] == "pitching" and not p["on_il"]],
        "batting":  [p for p in valued if p["side"] == "batting" and not p["on_il"]],
    }
    spots = {"pitching": cfg.pit_roster_spots, "batting": cfg.bat_roster_spots}

    team_points = _team_category_points(year)
    my_weak = _my_weak_cats(team, team_points)

    # In "cut" mode (a drop count was given) show exactly that many candidates.
    # In "survey" mode (no forced cut) show the bottom few of each side as a
    # weakest-links preview. Either way, IL players are excluded — you stash
    # them, you don't burn a cut on a player not taking an active slot.
    SURVEY_DEPTH = 4

    def _candidates(side: str, n: int) -> list[dict]:
        pool = sorted(active[side], key=lambda p: (p["units"], p["sgp"]))
        limit = n if n > 0 else min(SURVEY_DEPTH, len(pool))
        out = []
        for p in pool[:limit]:
            shop = p["units"] >= SHOP_THRESHOLD_UNITS
            strengths = _strength_cats(p) if shop else []
            out.append({
                **p,
                "action": "SHOP" if shop else "DROP",
                "strengths": strengths,
                "shop_targets": _shop_targets(strengths, team, team_points) if shop else [],
            })
        return out

    report = {
        "team": team,
        "year": year,
        "mode": "cut" if (drop_pitchers or drop_hitters) else "survey",
        "drop_pitchers": drop_pitchers,
        "drop_hitters": drop_hitters,
        "my_weak_cats": my_weak,
        "active_counts": {s: len(active[s]) for s in active},
        "active_spots": spots,
        "surplus": {s: len(active[s]) - spots[s] for s in active},
        "pitcher_candidates": _candidates("pitching", drop_pitchers),
        "hitter_candidates": _candidates("batting", drop_hitters),
    }
    return report


# ---------------------------------------------------------------------------
# Pretty printer
# ---------------------------------------------------------------------------

def _cat_label(c: str) -> str:
    return c.upper()


def print_report(rep: dict) -> None:
    t = rep["team"]
    print("=" * 64)
    print(f"  ROSTER-PRESSURE ADVISOR — {t} ({rep['year']})")
    print("=" * 64)
    sur = rep["surplus"]
    print(f"  Active hitters: {rep['active_counts']['batting']}/{rep['active_spots']['batting']} "
          f"(surplus {sur['batting']:+d})   "
          f"Active pitchers: {rep['active_counts']['pitching']}/{rep['active_spots']['pitching']} "
          f"(surplus {sur['pitching']:+d})")
    if rep["my_weak_cats"]:
        print(f"  Your weakest categories (ask for these in any return): "
              f"{', '.join(_cat_label(c) for c in rep['my_weak_cats'])}")
    print()

    survey = rep["mode"] == "survey"
    for side_key, label, n in (
        ("pitcher_candidates", "PITCHERS", rep["drop_pitchers"]),
        ("hitter_candidates", "HITTERS", rep["drop_hitters"]),
    ):
        cands = rep[side_key]
        # In cut mode, only show the side(s) you are actually shedding from.
        if not cands or (not survey and n == 0):
            continue
        header = f"  {label} — " + (f"shed {n}" if n else "weakest active links (no forced cut specified)")
        print(header)
        print("  " + "-" * 60)
        for i, c in enumerate(cands, 1):
            tag = c["action"]
            print(f"  {i}. {c['name']:18} {c['units']:>4.1f}u  SGP {c['sgp']:>+5.2f}   [{tag}]")
            if tag == "SHOP":
                strs = ", ".join(_cat_label(s) for s in c["strengths"]) or "—"
                print(f"        gives: {strs}")
                if c["shop_targets"]:
                    for tgt in c["shop_targets"][:3]:
                        needs = ", ".join(_cat_label(x) for x in tgt["needs"])
                        print(f"        → {tgt['team']:16} needs {needs}")
                else:
                    print(f"        → no clean category fit; shop on overall value")
        print()

    # Bottom line — only aggregates the side(s) you are actually shedding from.
    drops, shops = [], []
    cut_sides = []
    if rep["drop_pitchers"]:
        cut_sides += rep["pitcher_candidates"]
    if rep["drop_hitters"]:
        cut_sides += rep["hitter_candidates"]
    for c in cut_sides:
        (shops if c["action"] == "SHOP" else drops).append(c["name"])
    if rep["drop_pitchers"] or rep["drop_hitters"]:
        print("  BOTTOM LINE")
        print("  " + "-" * 60)
        if shops:
            print(f"  Shop before dropping: {', '.join(shops)}")
            print(f"    (these carry trade value — selling beats cutting for zero)")
        if drops:
            print(f"  Safe to drop for nothing: {', '.join(drops)}")
            print(f"    (replacement-level; reconstitute from the wire if needed)")
    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    args = sys.argv[1:]
    team = MY_TEAM
    pit = bat = 0
    i = 0
    pos = []
    while i < len(args):
        a = args[i]
        if a in ("--pit", "-p"):
            pit = int(args[i + 1]); i += 2
        elif a in ("--bat", "-b"):
            bat = int(args[i + 1]); i += 2
        else:
            pos.append(a); i += 1
    if pos:
        team = " ".join(pos)

    rep = roster_pressure_report(team=team, drop_pitchers=pit, drop_hitters=bat)
    print_report(rep)
