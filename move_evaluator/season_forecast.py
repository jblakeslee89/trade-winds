"""
season_forecast.py — Projected end-of-season standings for AYRL.

Blends real-world YTD stats with ROS projections to estimate where each
fantasy team will finish at the end of the season.

Pipeline
--------
1. Load fantasy team rosters (data/rosters/fantasy_rosters_{year}.json)
2. Load projected season totals per player:
     actual_ytd_stats + ros_projected_remaining
   (from projections.get_season_blended_batting/pitching)
3. Aggregate to team-level stat totals:
     counting stats summed; ERA/WHIP/AVG recomputed from components
4. Run the SGP engine on each team's aggregated stats to score relative
   standings position per category
5. Sort by total SGP to get projected final rank 1-12

Roster file format (fantasy_rosters_{year}.json)
-------------------------------------------------
{
  "year": 2026,
  "as_of": "2026-05-15",
  "rosters": {
    "Trade Winds":      ["Aaron Judge", "Freddie Freeman", "Mason Miller", ...],
    "Bombers":          ["Shohei Ohtani", "Manny Machado", ...],
    ...
  }
}

This file can be:
  - Populated manually in JSON (fastest way to get started)
  - Auto-populated from the CBS roster scraper (roster.py)
  - Updated via the "Save Rosters" button in the Standings Forecast tab

CLI
---
  python season_forecast.py            # current year, read from cache
  python season_forecast.py 2026       # specify year
  python season_forecast.py --refresh  # force-refresh actuals
"""

from __future__ import annotations

import json
import warnings
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

_ME_DIR   = Path(__file__).parent
DATA_DIR  = _ME_DIR / "data"
ROSTER_DIR = DATA_DIR / "rosters"
ROSTER_DIR.mkdir(parents=True, exist_ok=True)

# ── 5x5 category definitions ──────────────────────────────────────────────────

BATTING_CATS  = ["hr", "rbi", "r", "sb", "avg"]
PITCHING_CATS = ["era", "whip", "w", "k", "sv"]
INVERSE_CATS  = {"era", "whip"}   # lower is better


# ---------------------------------------------------------------------------
# Roster I/O
# ---------------------------------------------------------------------------

def roster_path(year: int) -> Path:
    return ROSTER_DIR / f"fantasy_rosters_{year}.json"


def load_fantasy_rosters(year: int) -> dict[str, list[str]]:
    """
    Load fantasy team rosters from data/rosters/fantasy_rosters_{year}.json.

    Returns:
        {team_name: [player_name, ...]}
        Empty dict if the file doesn't exist.
    """
    path = roster_path(year)
    if not path.exists():
        warnings.warn(
            f"[forecast] No roster file found: {path}\n"
            "  Create data/rosters/fantasy_rosters_{year}.json or use the "
            "'Save Rosters' button in the Standings Forecast tab.",
            stacklevel=2,
        )
        return {}
    try:
        doc = json.loads(path.read_text())
        return doc.get("rosters", {})
    except Exception as exc:
        warnings.warn(f"[forecast] Failed to load roster file: {exc}", stacklevel=2)
        return {}


def save_fantasy_rosters(year: int, rosters: dict[str, list[str]]) -> None:
    """Save roster map to data/rosters/fantasy_rosters_{year}.json."""
    doc = {
        "year":    year,
        "as_of":   datetime.now().date().isoformat(),
        "rosters": rosters,
    }
    roster_path(year).write_text(json.dumps(doc, indent=2))


def list_roster_players(rosters: dict[str, list[str]]) -> list[str]:
    """Return a flat list of all player names across all teams."""
    out = []
    for players in rosters.values():
        out.extend(players)
    return out


# ---------------------------------------------------------------------------
# Name matching helper
# ---------------------------------------------------------------------------

def _clean_name(s: str) -> str:
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", str(s))
    return nfkd.encode("ascii", errors="ignore").decode("ascii").lower().strip()


def _match_player(
    name: str,
    batting_df: pd.DataFrame,
    pitching_df: pd.DataFrame,
) -> tuple[Optional[dict], str]:
    """
    Find a player's projected season stats in batting or pitching DataFrame.

    Returns:
        (row_dict, side) where side is 'batting' or 'pitching', or (None, '')
    """
    key = _clean_name(name)
    for df, side in ((batting_df, "batting"), (pitching_df, "pitching")):
        if df.empty or "player_name" not in df.columns:
            continue
        df_keys = df["player_name"].apply(_clean_name)
        # Exact match first
        exact = df[df_keys == key]
        if not exact.empty:
            return exact.iloc[0].to_dict(), side
        # Partial match fallback
        partial = df[df_keys.str.contains(key, na=False)]
        if not partial.empty:
            return partial.iloc[0].to_dict(), side
    return None, ""


# ---------------------------------------------------------------------------
# Team-level stat aggregation
# ---------------------------------------------------------------------------

def build_team_stat_lines(
    rosters:     dict[str, list[str]],
    batting_df:  pd.DataFrame,
    pitching_df: pd.DataFrame,
) -> dict[str, dict]:
    """
    Aggregate projected season stats per fantasy team.

    For each team:
      - Summing counting stats across all players
      - Recomputing rate stats from components:
          AVG = total_H / total_AB
          ERA = total_ER / total_IP * 9
          WHIP = (actual_WHIP * IP summed) / total_IP  (approximation)

    Returns:
        {team_name: {stat: value, ...}}
        Missing players are skipped with a warning.
    """
    team_stats: dict[str, dict] = {}
    unmatched: list[str] = []

    for team, players in rosters.items():
        # Accumulators
        bat: dict[str, float] = {
            "hr": 0.0, "rbi": 0.0, "r": 0.0, "sb": 0.0,
            "h": 0.0, "ab": 0.0, "pa": 0.0,
        }
        pit: dict[str, float] = {
            "w": 0.0, "k": 0.0, "sv": 0.0,
            "ip": 0.0, "er": 0.0, "whip_ip_sum": 0.0,
        }

        for player_name in players:
            row, side = _match_player(player_name, batting_df, pitching_df)
            if row is None:
                unmatched.append(f"{player_name} ({team})")
                continue

            def _v(key: str, default: float = 0.0) -> float:
                v = row.get(key)
                if v is None:
                    return default
                try:
                    f = float(v)
                    return f if np.isfinite(f) else default
                except (TypeError, ValueError):
                    return default

            if side == "batting":
                bat["hr"]  += _v("hr")
                bat["rbi"] += _v("rbi")
                bat["r"]   += _v("r")
                bat["sb"]  += _v("sb")
                bat["h"]   += _v("h")
                bat["ab"]  += _v("ab")
                bat["pa"]  += _v("pa")
            else:
                pit["w"]   += _v("w")
                pit["k"]   += _v("k")
                pit["sv"]  += _v("sv")
                pit["ip"]  += _v("ip")
                pit["er"]  += _v("er")
                ip = _v("ip")
                pit["whip_ip_sum"] += _v("whip") * ip

        # Rate stats
        avg  = bat["h"] / bat["ab"] if bat["ab"] > 0 else 0.0
        era  = pit["er"] / pit["ip"] * 9 if pit["ip"] > 0 else 9.99
        whip = pit["whip_ip_sum"] / pit["ip"] if pit["ip"] > 0 else 2.0

        team_stats[team] = {
            "hr":  round(bat["hr"],  1),
            "rbi": round(bat["rbi"], 1),
            "r":   round(bat["r"],   1),
            "sb":  round(bat["sb"],  1),
            "avg": round(avg, 4),
            "w":   round(pit["w"],   1),
            "k":   round(pit["k"],   1),
            "sv":  round(pit["sv"],  1),
            "era": round(era, 3),
            "whip": round(whip, 3),
            # Carry raw components for diagnostics
            "_ip": pit["ip"], "_ab": bat["ab"], "_pa": bat["pa"],
        }

    if unmatched:
        warnings.warn(
            f"[forecast] {len(unmatched)} players not found in projections: "
            + ", ".join(unmatched[:10])
            + ("..." if len(unmatched) > 10 else ""),
            stacklevel=2,
        )

    return team_stats


# ---------------------------------------------------------------------------
# SGP-based standings computation
# ---------------------------------------------------------------------------

def compute_forecast_standings(
    team_stats: dict[str, dict],
    sgp_denominators: dict[str, float],
) -> pd.DataFrame:
    """
    Score each team's projected season stat totals using SGP denominators.

    Each category is ranked 1-N (12 teams). The SGP framework converts
    absolute stats to standings points: better stat = more points.

    For INVERSE_CATS (ERA, WHIP), lower is better (rank 1 = worst ERA).

    Returns:
        DataFrame sorted by total_sgp desc (projected rank 1 = best):
          team, proj_rank, total_sgp,
          hr_rank, rbi_rank, r_rank, sb_rank, avg_rank,
          era_rank, whip_rank, w_rank, k_rank, sv_rank,
          hr, rbi, r, sb, avg, era, whip, w, k, sv
    """
    if not team_stats:
        return pd.DataFrame()

    teams = list(team_stats.keys())
    n     = len(teams)

    rows = []
    for team in teams:
        row = {"team": team}
        row.update({k: v for k, v in team_stats[team].items() if not k.startswith("_")})
        rows.append(row)
    df = pd.DataFrame(rows).set_index("team")

    # Rank each category (method='min': ties get the same rank)
    all_cats = BATTING_CATS + PITCHING_CATS
    rank_df  = pd.DataFrame(index=df.index)

    for cat in all_cats:
        if cat not in df.columns:
            rank_df[f"{cat}_rank"] = np.nan
            continue
        vals = pd.to_numeric(df[cat], errors="coerce")
        if cat in INVERSE_CATS:
            # Lower ERA/WHIP is better; rank ascending so rank 1 = most points
            rank_df[f"{cat}_rank"] = vals.rank(method="min", ascending=True).astype(int)
        else:
            rank_df[f"{cat}_rank"] = vals.rank(method="min", ascending=False).astype(int)

    # Total points = sum of category ranks (higher = better standing)
    rank_cols = [f"{c}_rank" for c in all_cats if f"{c}_rank" in rank_df.columns]
    rank_df["total_points"] = rank_df[rank_cols].sum(axis=1)

    # Compute total SGP from the denominators (for consistency with the rest of the tool)
    sgp_df = pd.DataFrame(index=df.index)
    for cat in all_cats:
        if cat not in df.columns:
            continue
        denom = sgp_denominators.get(cat)
        if not denom or denom == 0:
            continue
        vals = pd.to_numeric(df[cat], errors="coerce")
        if cat in INVERSE_CATS:
            # For ERA/WHIP: lower is better; invert so more SGP is better
            sgp_df[f"{cat}_sgp"] = -vals / denom
        else:
            sgp_df[f"{cat}_sgp"] = vals / denom

    sgp_cols = [c for c in sgp_df.columns if c.endswith("_sgp")]
    rank_df["total_sgp"] = sgp_df[sgp_cols].sum(axis=1).round(2) if sgp_cols else 0.0

    # Projected rank: sorted by total_points (roto standings)
    result = pd.concat([df[all_cats], rank_df], axis=1).reset_index()
    result = result.sort_values("total_points", ascending=False).reset_index(drop=True)
    result.insert(0, "proj_rank", range(1, len(result) + 1))
    result = result.rename(columns={"index": "team"})

    return result


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def run_season_forecast(
    year: int,
    force_actuals: bool = False,
) -> tuple[pd.DataFrame, dict]:
    """
    Run the full season forecast pipeline.

    Returns:
        (standings_df, metadata_dict)
        standings_df: one row per team, sorted by projected rank
        metadata_dict: data freshness, unmatched counts, etc.
    """
    import sys
    if str(_ME_DIR) not in sys.path:
        sys.path.insert(0, str(_ME_DIR))

    from projections import get_season_blended_batting, get_season_blended_pitching
    from sgp_engine  import load_or_compute_denominators

    rosters = load_fantasy_rosters(year)
    if not rosters:
        return pd.DataFrame(), {"error": "No roster file found."}

    print(f"[forecast] Loaded {len(rosters)} team rosters ({sum(len(v) for v in rosters.values())} total players)")
    print("[forecast] Building projected season batting stats...")
    batting_df  = get_season_blended_batting(year=year,  force_actuals=force_actuals)
    print("[forecast] Building projected season pitching stats...")
    pitching_df = get_season_blended_pitching(year=year, force_actuals=force_actuals)

    print("[forecast] Aggregating team stat lines...")
    team_stats  = build_team_stat_lines(rosters, batting_df, pitching_df)

    print("[forecast] Computing forecast standings...")
    denoms = load_or_compute_denominators()
    standings = compute_forecast_standings(team_stats, denoms)

    metadata = {
        "year":            year,
        "n_teams":         len(rosters),
        "batting_players": len(batting_df) if not batting_df.empty else 0,
        "pitching_players": len(pitching_df) if not pitching_df.empty else 0,
        "generated_at":    datetime.now().isoformat(timespec="seconds"),
        "batting_source":  str(batting_df.get("_source", pd.Series()).iloc[0]) if not batting_df.empty else "none",
    }

    return standings, metadata


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    year = 2026
    force = False
    for arg in sys.argv[1:]:
        if arg == "--refresh":
            force = True
        elif arg.isdigit():
            year = int(arg)

    standings, meta = run_season_forecast(year=year, force_actuals=force)

    if standings.empty:
        print(f"[forecast] No forecast generated: {meta.get('error', 'unknown error')}")
        sys.exit(1)

    print(f"\n=== AYRL {year} Season Forecast ===")
    print(f"Generated: {meta['generated_at']}")
    print()

    display_cols = [
        "proj_rank", "team", "total_points", "total_sgp",
        "hr_rank", "rbi_rank", "r_rank", "sb_rank", "avg_rank",
        "era_rank", "whip_rank", "w_rank", "k_rank", "sv_rank",
    ]
    display_cols = [c for c in display_cols if c in standings.columns]
    print(standings[display_cols].to_string(index=False))
    print()
    print("Category stats (projected season totals):")
    stat_cols = ["team"] + [c for c in (BATTING_CATS + PITCHING_CATS) if c in standings.columns]
    print(standings[stat_cols].to_string(index=False))
