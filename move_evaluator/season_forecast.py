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

# ── AYRL qualifying minimums (bylaws Section 8) ───────────────────────────────
# "Midgets' Rule": ERA/WHIP points are awarded only if the league collectively
# reaches 900 IP. "REHAB Rule": AVG points require 4,200 AB across all teams.
# Per the bylaws the thresholds are LEAGUE-WIDE, not per-team: a shortfall
# voids the category's points for everyone; individual team stats below these
# numbers are never penalized.
IP_MINIMUM = 900.0     # Midgets' Rule (ERA, WHIP)
AB_MINIMUM = 4200.0    # REHAB Rule (AVG)
MINIMUM_AT_RISK_MARGIN = 0.05   # "threshold watch" band: within 5% above


def check_qualifying_minimums(team_stats: dict[str, dict]) -> dict:
    """
    Evaluate the AYRL qualifying minimums against projected full-season
    volumes (the `_ab` / `_ip` diagnostics on each team's stat line).

    Bylaws text (Section 8, Qualifying Minimums):
      - ERA and WHIP: minimum 900 IP across all teams in the league for
        category points to be awarded (the "Midgets' Rule" -- if the league
        does not collectively reach 900 IP, ERA/WHIP points are not counted).
      - AVG: minimum 4,200 AB across all teams (the "REHAB Rule").
      - Individual team stats below these thresholds are not penalized;
        the threshold is league-wide.

    Returns a dict:
      ip_minimum / ab_minimum     -- the bylaws thresholds
      rule_scope                  -- always "league"
      league_proj_ip / league_proj_ab -- summed projected volumes
      voided_categories           -- categories whose points are not counted
                                     ('era'/'whip' and/or 'avg')
      league_at_risk              -- league totals below a threshold or within
                                     MINIMUM_AT_RISK_MARGIN above it
      teams_at_risk               -- informational only (never penalized):
                                     teams whose own projected volume is below
                                     a threshold number or within 5% above it
    """
    # Volume diagnostics may be absent on older / hand-built stat lines; a
    # missing volume is UNKNOWN, not zero -- the rule is only evaluated when
    # the data is present.
    has_ab = any("_ab" in s for s in team_stats.values())
    has_ip = any("_ip" in s for s in team_stats.values())
    league_ab = sum(float(s.get("_ab") or 0.0) for s in team_stats.values())
    league_ip = sum(float(s.get("_ip") or 0.0) for s in team_stats.values())

    voided: list[str] = []
    if has_ip and league_ip < IP_MINIMUM:
        voided += ["era", "whip"]
    if has_ab and league_ab < AB_MINIMUM:
        voided.append("avg")

    def _watch(value: float, minimum: float) -> bool:
        return value < minimum * (1.0 + MINIMUM_AT_RISK_MARGIN)

    def _entry(scope: str, stat: str, projected: float, minimum: float,
               team: Optional[str] = None) -> dict:
        e = {
            "scope":     scope,
            "stat":      stat,                      # "IP" or "AB"
            "rule":      "Midgets" if stat == "IP" else "REHAB",
            "projected": round(projected, 1),
            "minimum":   minimum,
            "below":     projected < minimum,
        }
        if team is not None:
            e["team"] = team
        return e

    league_at_risk: list[dict] = []
    if has_ip and _watch(league_ip, IP_MINIMUM):
        league_at_risk.append(_entry("league", "IP", league_ip, IP_MINIMUM))
    if has_ab and _watch(league_ab, AB_MINIMUM):
        league_at_risk.append(_entry("league", "AB", league_ab, AB_MINIMUM))

    teams_at_risk: list[dict] = []
    for team, s in team_stats.items():
        if "_ip" in s and _watch(float(s.get("_ip") or 0.0), IP_MINIMUM):
            teams_at_risk.append(
                _entry("team", "IP", float(s.get("_ip") or 0.0), IP_MINIMUM, team))
        if "_ab" in s and _watch(float(s.get("_ab") or 0.0), AB_MINIMUM):
            teams_at_risk.append(
                _entry("team", "AB", float(s.get("_ab") or 0.0), AB_MINIMUM, team))

    return {
        "ip_minimum":        IP_MINIMUM,
        "ab_minimum":        AB_MINIMUM,
        "rule_scope":        "league",
        "league_proj_ip":    round(league_ip, 1),
        "league_proj_ab":    round(league_ab, 1),
        "voided_categories": voided,
        "league_at_risk":    league_at_risk,
        "teams_at_risk":     teams_at_risk,
    }


# ---------------------------------------------------------------------------
# Roster I/O
# ---------------------------------------------------------------------------

def roster_path(year: int) -> Path:
    return ROSTER_DIR / f"fantasy_rosters_{year}.json"


def scrape_roster_path(year: int) -> Path:
    """Path to the live CBS roster scrape written by roster.save_rosters()."""
    return ROSTER_DIR / f"rosters_{year}.json"


def sync_fantasy_rosters_from_scrape(year: int) -> dict[str, list[str]]:
    """
    Rebuild fantasy_rosters_{year}.json from the live CBS scrape
    (rosters_{year}.json), converting {team: [player dict]} into
    {team: [player_name]}. Returns the name-list map (empty if no scrape).

    Keeps the forecast in lockstep with the roster scraper so it never runs on
    stale lineups. All rostered players are included (IL players too — the team
    still owns them; rest-of-season projections handle playing time).
    """
    sp = scrape_roster_path(year)
    if not sp.exists():
        return {}
    try:
        scrape = json.loads(sp.read_text())
    except Exception as exc:
        warnings.warn(f"[forecast] Failed to read scrape {sp}: {exc}", stacklevel=2)
        return {}

    name_map: dict[str, list[str]] = {}
    for team, players in scrape.items():
        names: list[str] = []
        for p in players:
            if isinstance(p, str):
                nm = p
            elif isinstance(p, dict):
                nm = p.get("player_name") or p.get("name")
            else:
                nm = None
            if nm:
                names.append(nm)
        name_map[team] = names

    if name_map:
        save_fantasy_rosters(year, name_map)
    return name_map


def load_fantasy_rosters(year: int) -> dict[str, list[str]]:
    """
    Load fantasy team rosters as {team_name: [player_name, ...]}.

    Source priority:
      1. The live CBS scrape (rosters_{year}.json) when it is present and at
         least as fresh as the cached fantasy_rosters file — rebuilt on the fly
         so the forecast always reflects current rosters.
      2. The cached fantasy_rosters_{year}.json (manual/older snapshot).
    Returns an empty dict if neither exists.
    """
    path  = roster_path(year)
    scrape = scrape_roster_path(year)

    # Prefer the live scrape when it is newer than the cached fantasy file
    # (or when no cache exists yet).
    if scrape.exists():
        scrape_newer = (not path.exists()) or (
            scrape.stat().st_mtime >= path.stat().st_mtime
        )
        if scrape_newer:
            synced = sync_fantasy_rosters_from_scrape(year)
            if synced:
                return synced

    if not path.exists():
        warnings.warn(
            f"[forecast] No roster data found (neither {scrape.name} nor "
            f"{path.name}). Run 'Update CBS Data' or 'Save Rosters' first.",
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


def _strip_cbs_qualifiers(name: str) -> str:
    """Strip CBS parenthetical qualifiers and clean for matching.

    CBS adds "(Batter)" / "(Pitcher)" for dual-entity players like Ohtani,
    and sometimes strips suffixes like "Jr.", "Sr.", "II", "III".
    """
    import re
    return re.sub(r"\s*\(.*?\)\s*$", "", name).strip()


def _match_player(
    name: str,
    batting_df: pd.DataFrame,
    pitching_df: pd.DataFrame,
) -> tuple[Optional[dict], str]:
    """
    Find a player's projected season stats in batting or pitching DataFrame.

    Handles CBS name quirks:
      - "(Batter)" / "(Pitcher)" qualifiers (Ohtani dual entity)
      - Stripped suffixes like "Jr." (Bobby Witt vs Bobby Witt Jr.)

    For "(Batter)" qualifier, search batting first; for "(Pitcher)", pitching first.

    Returns:
        (row_dict, side) where side is 'batting' or 'pitching', or (None, '')
    """
    raw_lower = name.lower()
    bare_name = _strip_cbs_qualifiers(name)
    key = _clean_name(bare_name)

    # Choose search order based on CBS qualifier
    if "(pitcher)" in raw_lower:
        search_order = ((pitching_df, "pitching"), (batting_df, "batting"))
    else:
        search_order = ((batting_df, "batting"), (pitching_df, "pitching"))

    for df, side in search_order:
        if df.empty or "player_name" not in df.columns:
            continue
        df_keys = df["player_name"].apply(_clean_name)
        # Exact match
        exact = df[df_keys == key]
        if not exact.empty:
            return exact.iloc[0].to_dict(), side
        # Partial: projection name contains our search key
        partial = df[df_keys.str.contains(key, na=False)]
        if not partial.empty:
            return partial.iloc[0].to_dict(), side
        # Reverse partial: our key contains projection name
        for idx, proj_key in df_keys.items():
            if proj_key and proj_key in key:
                return df.loc[idx].to_dict(), side
    return None, ""


# ---------------------------------------------------------------------------
# Team-level stat aggregation
# ---------------------------------------------------------------------------

def _player_line(row, side: str) -> dict:
    """Extract a clean numeric stat dict from a matched projection row."""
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
        return {"hr": _v("hr"), "rbi": _v("rbi"), "r": _v("r"), "sb": _v("sb"),
                "h": _v("h"), "ab": _v("ab"), "pa": _v("pa"), "avg": _v("avg")}
    return {"w": _v("w"), "k": _v("k"), "sv": _v("sv"), "ip": _v("ip"),
            "er": _v("er"), "whip": _v("whip"), "era": _v("era")}


def build_team_stat_lines(
    rosters:        dict[str, list[str]],
    batting_df:     pd.DataFrame,
    pitching_df:    pd.DataFrame,
    bat_spots:      Optional[int] = None,
    pit_spots:      Optional[int] = None,
    denominators:   Optional[dict] = None,
) -> dict[str, dict]:
    """
    Aggregate projected season stats per fantasy team over each team's best
    *active lineup*, not its entire roster.

    A roto team only scores a fixed active lineup (AYRL: 14 hitters + 9
    pitchers). Summing every rostered player would let bench/IL depth inflate
    the counting categories, so a 36-man roster would out-project a 27-man one
    regardless of talent. To avoid that bias we rank each team's players by
    league-calibrated SGP (which correctly weights saves, ERA, WHIP, and
    playing time) and keep only the top `bat_spots` hitters and `pit_spots`
    pitchers before summing.

    Rate stats are recomputed from the selected players' components:
        AVG  = sum(H) / sum(AB)
        ERA  = sum(ER) / sum(IP) * 9
        WHIP = sum(WHIP * IP) / sum(IP)

    Returns {team_name: {stat: value, ...}}; missing players are warned once.
    """
    # Active-lineup caps from league config (override via args for testing).
    if bat_spots is None or pit_spots is None:
        try:
            from league_config import get_league_config
            cfg = get_league_config()
            bat_spots = bat_spots if bat_spots is not None else cfg.bat_roster_spots
            pit_spots = pit_spots if pit_spots is not None else cfg.pit_roster_spots
        except Exception:
            bat_spots = bat_spots or 14
            pit_spots = pit_spots or 9

    if denominators is None:
        try:
            from sgp_engine import load_or_compute_denominators
            denominators = load_or_compute_denominators()
        except Exception:
            denominators = None

    from sgp_engine import compute_player_sgp

    team_stats: dict[str, dict] = {}
    unmatched: list[str] = []

    for team, players in rosters.items():
        hitters: list[dict] = []
        pitchers: list[dict] = []

        for player_name in players:
            row, side = _match_player(player_name, batting_df, pitching_df)
            if row is None:
                unmatched.append(f"{player_name} ({team})")
                continue
            line = _player_line(row, side)
            try:
                line["_sgp"] = compute_player_sgp(line, denominators, side=side).get("total_sgp", 0.0)
            except Exception:
                # Fallback value proxy: playing time keeps full-timers over scrubs.
                line["_sgp"] = line.get("pa", 0.0) if side == "batting" else line.get("ip", 0.0)
            (hitters if side == "batting" else pitchers).append(line)

        # Keep each team's best active lineup only.
        hitters.sort(key=lambda d: d["_sgp"], reverse=True)
        pitchers.sort(key=lambda d: d["_sgp"], reverse=True)
        active_bat = hitters[:bat_spots]
        active_pit = pitchers[:pit_spots]

        bat = {k: sum(p.get(k, 0.0) for p in active_bat)
               for k in ("hr", "rbi", "r", "sb", "h", "ab", "pa")}
        pit = {k: sum(p.get(k, 0.0) for p in active_pit)
               for k in ("w", "k", "sv", "ip", "er")}
        whip_ip_sum = sum(p.get("whip", 0.0) * p.get("ip", 0.0) for p in active_pit)

        avg  = bat["h"] / bat["ab"] if bat["ab"] > 0 else 0.0
        era  = pit["er"] / pit["ip"] * 9 if pit["ip"] > 0 else 9.99
        whip = whip_ip_sum / pit["ip"] if pit["ip"] > 0 else 2.0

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
            # Diagnostics / rate-stat components (used by combine_actual_and_ros)
            "_ip": round(pit["ip"], 1), "_ab": round(bat["ab"], 1),
            "_pa": round(bat["pa"], 1),
            "_h": round(bat["h"], 1), "_er": round(pit["er"], 1),
            "_whip_ip": round(whip_ip_sum, 1),
            "_n_hit": len(active_bat), "_n_pit": len(active_pit),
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
# Actual team category totals (live standings scrape) + YTD+ROS combination
# ---------------------------------------------------------------------------

HISTORY_DIR = DATA_DIR / "league_history"

# CBS standings category key -> internal category name
_CBS_TO_INTERNAL = {
    "BA": "avg", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb",
    "ERA": "era", "WHIP": "whip", "W": "w", "K": "k", "S": "sv",
}

# Approximate MLB regular-season window (used only to estimate the elapsed
# fraction of the season for the AB/IP reconstruction below).
_SEASON_START = (3, 26)   # (month, day)
_SEASON_END   = (9, 27)


def _season_elapsed_fraction(year: int, today=None) -> float:
    """Fraction of the MLB regular season already played (0..1, calendar-based)."""
    from datetime import date
    today = today or date.today()
    start = date(year, *_SEASON_START)
    end   = date(year, *_SEASON_END)
    total = (end - start).days
    if total <= 0:
        return 0.0
    frac = (today - start).days / total
    return min(max(frac, 0.0), 1.0)


def load_actual_team_categories(year: int) -> Optional[dict]:
    """
    Load each team's ACTUAL category values to date from the live standings
    snapshot (data/league_history/standings_{year}.json, `categories` key,
    written by scrape_standings.save_live_standings).

    Returns {team_name: {internal_cat: value}} for teams with all 10
    categories present, or None if the file / categories are missing.
    """
    path = HISTORY_DIR / f"standings_{year}.json"
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text())
    except Exception:
        return None

    cats = doc.get("categories") or {}
    out: dict[str, dict] = {}
    for cbs_key, rows in cats.items():
        internal = _CBS_TO_INTERNAL.get(cbs_key)
        if internal is None:
            continue
        for r in rows:
            if isinstance(r, (list, tuple)) and len(r) >= 2:
                t, v = r[0], r[1]
            elif isinstance(r, dict):
                t, v = r.get("team"), r.get("value")
            else:
                continue
            try:
                out.setdefault(str(t), {})[internal] = float(v)
            except (TypeError, ValueError):
                continue

    complete = {t: s for t, s in out.items() if len(s) == 10}
    return complete or None


def combine_actual_and_ros(
    actual_cats:      dict[str, dict],
    ros_team_stats:   dict[str, dict],
    elapsed_fraction: float,
) -> Optional[dict[str, dict]]:
    """
    Rebase the forecast on actual team totals:
        team_final[cat] = actual_total_to_date[cat] + active-roster ROS projection[cat]

    Counting stats add directly. Rate stats combine via components:
        AVG  = (act_H  + ros_H)  / (act_AB + ros_AB)
        ERA  = 9*(act_ER + ros_ER) / (act_IP + ros_IP)
        WHIP = (act_WHIP*act_IP + ros_WHIP*ros_IP) / (act_IP + ros_IP)

    APPROXIMATION: CBS's standings breakdown reports team AVG/ERA/WHIP as
    rates only (no team AB or IP), so the actual denominators are
    reconstructed from each team's own ROS totals scaled by the elapsed
    season fraction f:
        act_AB ~= ros_AB * f/(1-f),   act_IP ~= ros_IP * f/(1-f)
    and the numerators follow exactly (act_H = act_AVG*act_AB, etc.).
    The error only shifts the actual-vs-ROS blend WEIGHT slightly (a
    second-order effect); the category values themselves are exact.

    Team-name matching between the CBS standings and the CBS roster scrape is
    exact after case/whitespace normalisation. Returns None if any ROS team
    has no actual-category counterpart (callers should fall back to the
    full-season-blend mode).
    """
    f = min(max(elapsed_fraction, 0.02), 0.95)
    ratio = f / (1.0 - f)

    norm_actual = {_clean_name(t): s for t, s in actual_cats.items()}

    combined: dict[str, dict] = {}
    for team, ros in ros_team_stats.items():
        act = norm_actual.get(_clean_name(team))
        if act is None:
            warnings.warn(
                f"[forecast] Team '{team}' not found in actual category standings; "
                "cannot rebase forecast on actuals.",
                stacklevel=2,
            )
            return None

        ros_ab      = float(ros.get("_ab", 0.0))
        ros_ip      = float(ros.get("_ip", 0.0))
        ros_h       = float(ros.get("_h", 0.0))
        ros_er      = float(ros.get("_er", 0.0))
        ros_whip_ip = float(ros.get("_whip_ip", 0.0))

        # Reconstructed actual denominators (see APPROXIMATION note above)
        act_ab = ros_ab * ratio
        act_ip = ros_ip * ratio
        act_h       = act["avg"] * act_ab
        act_er      = act["era"] * act_ip / 9.0
        act_whip_ip = act["whip"] * act_ip

        tot_ab = act_ab + ros_ab
        tot_ip = act_ip + ros_ip
        avg  = (act_h + ros_h) / tot_ab if tot_ab > 0 else 0.0
        era  = 9.0 * (act_er + ros_er) / tot_ip if tot_ip > 0 else 9.99
        whip = (act_whip_ip + ros_whip_ip) / tot_ip if tot_ip > 0 else 2.0

        combined[team] = {
            "hr":  round(act["hr"]  + ros.get("hr",  0.0), 1),
            "rbi": round(act["rbi"] + ros.get("rbi", 0.0), 1),
            "r":   round(act["r"]   + ros.get("r",   0.0), 1),
            "sb":  round(act["sb"]  + ros.get("sb",  0.0), 1),
            "avg": round(avg, 4),
            "w":   round(act["w"]   + ros.get("w",   0.0), 1),
            "k":   round(act["k"]   + ros.get("k",   0.0), 1),
            "sv":  round(act["sv"]  + ros.get("sv",  0.0), 1),
            "era": round(era, 3),
            "whip": round(whip, 3),
            # Diagnostics
            "_ip": round(tot_ip, 1), "_ab": round(tot_ab, 1),
            "_act_ab_est": round(act_ab, 1), "_act_ip_est": round(act_ip, 1),
            "_n_hit": ros.get("_n_hit"), "_n_pit": ros.get("_n_pit"),
        }

    return combined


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

    AYRL qualifying minimums (see check_qualifying_minimums): if the league's
    projected full-season volume falls below 900 IP (Midgets' Rule) or
    4,200 AB (REHAB Rule), the affected category's points are not counted --
    every team gets 0 in it. The thresholds are league-wide; a single team
    below them is not penalized, so non-voided categories still conserve the
    full 1..N point pool (adjusted for ties).

    Returns:
        DataFrame sorted by total_sgp desc (projected rank 1 = best):
          team, proj_rank, total_sgp,
          hr_rank, rbi_rank, r_rank, sb_rank, avg_rank,
          era_rank, whip_rank, w_rank, k_rank, sv_rank,
          hr, rbi, r, sb, avg, era, whip, w, k, sv,
          proj_ab, proj_ip, below_ab_min, below_ip_min (informational flags)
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

    # Roto points: best stat = N points, worst = 1 point (N = number of teams).
    # Rank ascending: rank 1 = worst stat value; convert to points = rank.
    # For inverse cats (ERA/WHIP): lowest value is best, so rank descending
    # gives rank 1 to worst (highest ERA), then points = rank.
    all_cats = BATTING_CATS + PITCHING_CATS
    rank_df  = pd.DataFrame(index=df.index)

    for cat in all_cats:
        if cat not in df.columns:
            rank_df[f"{cat}_rank"] = np.nan
            continue
        vals = pd.to_numeric(df[cat], errors="coerce")
        # method="average": CBS splits roto points on ties (two teams tied for
        # 11th/12th each get 11.5), so total points per category is conserved.
        if cat in INVERSE_CATS:
            # Lower ERA/WHIP is better -> rank descending so worst (highest) = 1 pt
            rank_df[f"{cat}_rank"] = vals.rank(method="average", ascending=False)
        else:
            # Higher is better -> rank ascending so worst (lowest) = 1 pt
            rank_df[f"{cat}_rank"] = vals.rank(method="average", ascending=True)

    # AYRL qualifying minimums: a league-wide shortfall voids the category
    # (points not counted for anyone). Individual teams are never penalized.
    minimums = check_qualifying_minimums(team_stats)
    for cat in minimums["voided_categories"]:
        col = f"{cat}_rank"
        if col in rank_df.columns:
            rank_df[col] = 0.0

    # Total points = sum of category points (higher = better standing)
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

    # Per-team projected volumes + informational threshold flags (the bylaws
    # thresholds are league-wide, so these flags never affect scoring).
    # Missing volume data is NaN (unknown), never flagged.
    def _vol(t, key):
        v = team_stats[t].get(key)
        return round(float(v), 1) if v is not None else np.nan
    result["proj_ab"] = result["team"].map(lambda t: _vol(t, "_ab"))
    result["proj_ip"] = result["team"].map(lambda t: _vol(t, "_ip"))
    result["below_ab_min"] = result["proj_ab"] < AB_MINIMUM
    result["below_ip_min"] = result["proj_ip"] < IP_MINIMUM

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

    Modes (recorded in metadata["mode"]):
      - "ytd+ros":           team_final[cat] = actual team category total to
                             date (live standings scrape) + sum of active-
                             roster ROS projections. Requires a categories
                             snapshot in standings_{year}.json.
      - "full_season_blend": legacy fallback -- sums each current roster
                             player's full-season (YTD+ROS) line. Used
                             preseason or when category actuals are missing.

    Returns:
        (standings_df, metadata_dict)
        standings_df: one row per team, sorted by projected rank
        metadata_dict: data freshness, unmatched counts, mode, etc.
    """
    import sys
    if str(_ME_DIR) not in sys.path:
        sys.path.insert(0, str(_ME_DIR))

    from sgp_engine import load_or_compute_denominators

    rosters = load_fantasy_rosters(year)
    if not rosters:
        return pd.DataFrame(), {"error": "No roster file found."}

    print(f"[forecast] Loaded {len(rosters)} team rosters ({sum(len(v) for v in rosters.values())} total players)")

    mode        = "full_season_blend"
    team_stats  = None
    batting_df  = pd.DataFrame()
    pitching_df = pd.DataFrame()

    # --- Preferred mode: rebase on actual team category totals -------------
    actual_cats = load_actual_team_categories(year)
    if actual_cats:
        try:
            from projections import _true_ros_batting, _true_ros_pitching
            print("[forecast] Actual category standings found; building ROS projections...")
            batting_df  = _true_ros_batting()
            pitching_df = _true_ros_pitching()
            print("[forecast] Aggregating active-roster ROS stat lines...")
            ros_team = build_team_stat_lines(rosters, batting_df, pitching_df)
            frac     = _season_elapsed_fraction(year)
            combined = combine_actual_and_ros(actual_cats, ros_team, frac)
            if combined is not None:
                team_stats = combined
                mode = "ytd+ros"
            else:
                print("[forecast] Could not match all teams to actual standings; "
                      "falling back to full-season blend.")
        except Exception as exc:
            warnings.warn(f"[forecast] YTD+ROS rebase failed ({exc}); "
                          "falling back to full-season blend.", stacklevel=2)

    # --- Fallback mode: per-player full-season blend ------------------------
    if team_stats is None:
        from projections import get_season_blended_batting, get_season_blended_pitching
        print("[forecast] Building projected season batting stats...")
        batting_df  = get_season_blended_batting(year=year,  force_actuals=force_actuals)
        print("[forecast] Building projected season pitching stats...")
        pitching_df = get_season_blended_pitching(year=year, force_actuals=force_actuals)
        print("[forecast] Aggregating team stat lines...")
        team_stats  = build_team_stat_lines(rosters, batting_df, pitching_df)

    print(f"[forecast] Computing forecast standings (mode: {mode})...")
    denoms = load_or_compute_denominators()
    standings = compute_forecast_standings(team_stats, denoms)

    def _age_hours(path: Path):
        try:
            import time as _time
            return round((_time.time() - path.stat().st_mtime) / 3600.0, 1)
        except OSError:
            return None

    metadata = {
        "year":            year,
        "mode":            mode,
        "n_teams":         len(rosters),
        "batting_players": len(batting_df) if not batting_df.empty else 0,
        "pitching_players": len(pitching_df) if not pitching_df.empty else 0,
        "generated_at":    datetime.now().isoformat(timespec="seconds"),
        "batting_source":  str(batting_df["_source"].iloc[0]) if (not batting_df.empty and "_source" in batting_df.columns) else "pre-season projections",
        "standings_file_age_hours":       _age_hours(HISTORY_DIR / f"standings_{year}.json"),
        "actuals_batting_age_hours":      _age_hours(DATA_DIR / "actuals" / f"batting_{year}.csv"),
        "actuals_pitching_age_hours":     _age_hours(DATA_DIR / "actuals" / f"pitching_{year}.csv"),
    }
    if mode == "ytd+ros":
        metadata["season_elapsed_fraction"] = round(_season_elapsed_fraction(year), 3)

    # AYRL qualifying minimums (Midgets' Rule / REHAB Rule) status
    metadata["minimums"] = check_qualifying_minimums(team_stats)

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
