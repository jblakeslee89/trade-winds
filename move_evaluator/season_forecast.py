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
from league_config import current_year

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

# ── Input guards (2026 forecast audit, audit/2026/forecast/FINDINGS.md) ──────
# The 3 Aug 2026 snapshot ran on an empty Bombers roster scrape: the team's
# line came out AVG 0.000 / ERA 9.99 / WHIP 2.0 and every other team's
# category ranks were distorted. A real AYRL roster carries 23+ players, so a
# team with fewer matched players than this is a bad scrape, and the run
# raises ForecastInputError instead of scoring it.
MIN_MATCHED_PLAYERS = 20

# Input date checks. The standings scrape and the Steamer ROS file must come
# from about the same day (a stale ROS file double-counts days already banked,
# which fits the 1 to 3% league-wide overcount seen all of 2026), and neither
# may be older than INPUT_MAX_AGE_HOURS during the season.
INPUT_MAX_SKEW_HOURS = 24.0
INPUT_MAX_AGE_HOURS = 48.0
# The in-season mode may not silently fall back to the legacy full-season
# blend once this many days of the season have been played.
OPENING_WEEK_DAYS = 7
PROJECTION_DIR = DATA_DIR / "projections"
STEAMER_ROS_GLOB = "steamer_ros_*.csv"

# Rest-of-season bias corrections, applied to the ROS share only (banked
# actuals are never scaled). 2026 realized / projected rest of season from
# Jul 4: HR 0.97, RBI 0.95, R 0.98, SB 0.93, SV 1.17 (closers change hands,
# so rostered saves were under-projected). Rounded to a common 0.96 for the
# hitting counting stats. Recheck mid-2027; set ROS_BIAS_CORRECTION_ENABLED
# False (or pass ros_bias_correction=False) to disable.
ROS_BIAS_CORRECTION = {"hr": 0.96, "r": 0.96, "rbi": 0.96, "sb": 0.93, "sv": 1.15}
ROS_BIAS_CORRECTION_ENABLED = True

# The Monte Carlo's 80% intervals held only 3 to 5 of 12 final scores in
# 2026; real errors were about 2.2x the simulated spread (the simulation sees
# luck within fixed rosters, never trades, pickups or closer changes). The
# reported p10/p90 are therefore stretched by this factor around the
# simulated mean; the unstretched values are kept as p10_pts_raw/p90_pts_raw.
# P(1st) and the other finish probabilities are left as simulated and are
# still overconfident.
SIM_BAND_INFLATION = 2.2


class ForecastInputError(RuntimeError):
    """The forecast's inputs are broken (empty roster scrape, missing
    category actuals in season, unmatched team names). Raised instead of
    producing a quietly corrupt table."""


def _now() -> datetime:
    """Current time; a seam so tests can pin the clock."""
    return datetime.now()

# ── Monte Carlo noise model (simulate_forecast_standings) ────────────────────
# Per-player dispersion comes from the cross-system SD columns the projection
# blend writes (_xsys_sd_{cat}, projections.py ~336-378). Two caveats drive
# the constants below:
#   1. The ROS feed used in ytd+ros mode is Steamer-only and carries NO
#      _xsys_sd_* columns, so a CV-floor fallback is needed. The fallback CVs
#      are tuned to the register of the observed cross-system disagreement for
#      full-time players (roughly 4-8% on counting stats, ~0.003 on AVG,
#      ~0.10 on ERA, ~0.02 on WHIP).
#   2. _xsys_sd_* is computed with fillna(0), so a player missing from one
#      system shows a huge fake SD (a zero mixed into the stack gives
#      SD ~ 0.47x the stat). SDs above the caps below are treated as coverage
#      contamination, not genuine disagreement, and fall back to the CV floor.
# Team-level variance = sum of per-player variances (players are treated as
# independent; this understates correlated shocks like park/team effects but
# is the right first-order model for cross-system disagreement noise). The
# league-level correlated shock is handled separately by the _SIM_FACTOR_*
# league-offense factor below.
_SIM_CV_FLOOR      = 0.08    # fallback CV per player, counting stats
_SIM_SD_MIN_COUNT  = 0.25    # absolute per-player SD floor when the stat > 0
_SIM_XSYS_CAP_CV   = 0.40    # xsys SD above 40% of the stat = contamination
_SIM_AVG_SD_FLOOR  = 0.004   # fallback per-player SD of AVG
_SIM_AVG_SD_CAP    = 0.030
_SIM_ERA_SD_FLOOR  = 0.12    # fallback per-player SD of ERA
_SIM_ERA_SD_CAP    = 0.80
_SIM_WHIP_SD_FLOOR = 0.025   # fallback per-player SD of WHIP
_SIM_WHIP_SD_CAP   = 0.15
_SIM_IP_CV         = 0.06    # playing-time noise on IP (no xsys signal exists)
# Team-level fallbacks, used only when a stat line carries no _var_*
# diagnostics at all (hand-built team dicts). Set near player-CV / sqrt(n)
# for a typical active lineup.
_SIM_TEAM_CV_COUNT = 0.03
_SIM_TEAM_AVG_SD   = 0.0015
_SIM_TEAM_ERA_SD   = 0.05
_SIM_TEAM_WHIP_SD  = 0.010
_SIM_TEAM_IP_CV    = 0.02
# Outcome-luck variance: even a perfectly correct projection is only the MEAN
# of a random process. Counting stats over a part-season are approximately
# Poisson (var ~= mean, inflated slightly for clumpiness); hits are binomial
# in AB. This irreducible variance is added ON TOP of the projection-
# uncertainty terms above, and it dominates them: a 13-HR ROS projection has
# sqrt(13) ~= 3.6 HR of pure luck SD vs ~1 HR of system disagreement. In
# ytd+ros mode the dispersion is computed on the ROS line only, so banked
# stats correctly carry zero luck.
_SIM_LUCK_OVERDISP = 1.1     # counting stats are slightly clumpier than Poisson
_SIM_LUCK_ENABLED  = True
# League-offense factor: one CORRELATED run-environment shock per draw, shared
# by all teams. The independent noise above washes out at team scale
# (12 lineups of independent players), which understates the one shock a roto
# league cannot diversify away: the league-wide run environment (ball
# composition, rule changes, weather regimes). Because roto scoring is
# relative, a uniform surge would cancel within a category IF every team had
# identical exposure; teams differ in (a) how much of their season is still
# unbanked and (b) whether their remaining value is hitting- or
# pitching-tilted, so the factor moves hitting-heavy teams UP and
# pitching-heavy teams DOWN in the same draw (and vice versa when it sags).
# Calibration (judgment constants, not fitted):
#   BASE_SIGMA 0.04 -- year-to-year MLB runs/game swings run ~3-5% SD in the
#     modern era (2019 juiced ball +11% runs vs 2018; 2022 deadened ball -7%
#     vs 2021 are the tails). 4% is a central full-season prior.
#   Shrinkage -- by mid-season most of the year's run environment is observed
#     (ball batch, rule effects), so the REMAINING uncertainty shrinks
#     roughly linearly: sigma_f = BASE_SIGMA * (1 - elapsed_fraction),
#     floored at 0.01 (park/weather residue never fully resolves).
#   Betas -- per-category elasticity to a run-environment shock f. HR is the
#     most elastic stat (2019: HR +21% when runs rose +11%, roughly 2x; 1.5
#     is a conservative multiplier). R and RBI move ~1:1 with scoring by
#     construction. SB is roughly orthogonal. League AVG moves only a few
#     points per environment shift (H beta 0.3). ER tracks runs ~1:1; WHIP's
#     numerator (baserunners) moves less than scoring because HR and
#     sequencing convert a fixed baserunner pool into more runs (0.4). K rate
#     is uncorrelated with run environment to first order; W and SV are
#     near-zero-sum game outcomes, so both get 0.
_SIM_FACTOR_ENABLED     = True   # module-level kill switch (ablation)
_SIM_FACTOR_BASE_SIGMA  = 0.04   # full-season SD of the run-environment factor
_SIM_FACTOR_SIGMA_FLOOR = 0.01   # residual uncertainty even late in the year
_SIM_FACTOR_BETAS = {
    # batting counting stats
    "hr": 1.5, "r": 1.0, "rbi": 1.0, "sb": 0.0,
    # rate-stat numerators (denominators AB / IP are volume, not environment)
    "h": 0.3, "er": 1.0, "whipnum": 0.4,
    # pitching counting stats
    "k": 0.0, "w": 0.0, "sv": 0.0,
}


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
    flat = nfkd.encode("ascii", errors="ignore").decode("ascii").lower().strip()
    # Collapse internal whitespace runs: Fangraphs occasionally double-spaces
    # a name ("Hao-Yu  Lee") and the CBS side never does.
    return " ".join(flat.split())


def _strip_cbs_qualifiers(name: str) -> str:
    """Strip CBS parenthetical qualifiers and clean for matching.

    CBS adds "(Batter)" / "(Pitcher)" for dual-entity players like Ohtani,
    and sometimes strips suffixes like "Jr.", "Sr.", "II", "III".
    """
    import re
    return re.sub(r"\s*\(.*?\)\s*$", "", name).strip()


# ── Alias map (data/player_aliases.json) ─────────────────────────────────────

ALIAS_PATH = DATA_DIR / "player_aliases.json"
_ALIAS_CACHE: Optional[tuple[Optional[float], dict[str, str]]] = None


def load_player_aliases() -> dict[str, str]:
    """
    Load the CBS-to-Fangraphs alias map from data/player_aliases.json.

    File format: a flat JSON object mapping the CBS roster name exactly as
    scraped (the "(Batter)"/"(Pitcher)" qualifier may be omitted) to the
    player_name used in the Fangraphs projection frames, e.g.

        {"Mike Soroka": "Michael Soroka",
         "J.J. Bleday": "JJ Bleday"}

    Keys starting with "_" are treated as comments and ignored. Lookup is
    case- and accent-insensitive on both sides (keys are normalized through
    _clean_name here; the value is normalized at match time). The map is
    consulted BEFORE any name matching, so it can also redirect a name that
    would otherwise match the wrong player. Cached by file mtime, so edits
    are picked up without restarting the dashboard.

    Returns {cleaned_cbs_name: fangraphs_player_name}; empty if the file is
    missing or unreadable.
    """
    global _ALIAS_CACHE
    try:
        mtime = ALIAS_PATH.stat().st_mtime
    except OSError:
        mtime = None
    if _ALIAS_CACHE is not None and _ALIAS_CACHE[0] == mtime:
        return _ALIAS_CACHE[1]

    aliases: dict[str, str] = {}
    if mtime is not None:
        try:
            raw = json.loads(ALIAS_PATH.read_text())
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, str) and not k.startswith("_"):
                    aliases[_clean_name(_strip_cbs_qualifiers(k))] = v
        except Exception as exc:
            warnings.warn(f"[forecast] Failed to read {ALIAS_PATH.name}: {exc}",
                          stacklevel=2)
    _ALIAS_CACHE = (mtime, aliases)
    return aliases


# ── Precomputed cleaned-name keys per projection frame ───────────────────────
# _match_player used to recompute df["player_name"].apply(_clean_name) for
# every roster player (~350 players x 2 frames of ~5k rows); this cache
# computes the keys once per frame and adds an O(1) exact-match index.

_MATCH_INDEX_CACHE: dict[int, tuple] = {}
_MATCH_INDEX_CACHE_MAX = 8


def _frame_match_index(df: pd.DataFrame) -> tuple[pd.Series, dict[str, list]]:
    """
    Return (keys, exact_index) for a projection frame, cached per frame:
      keys        -- Series of _clean_name(player_name), aligned to df.index
      exact_index -- {cleaned_name: [df index labels]} for O(1) exact lookup
    """
    ent = _MATCH_INDEX_CACHE.get(id(df))
    if ent is not None and ent[0] is df and len(ent[1]) == len(df):
        return ent[1], ent[2]

    keys = df["player_name"].map(_clean_name)
    exact_index: dict[str, list] = {}
    for lbl, k in keys.items():
        exact_index.setdefault(k, []).append(lbl)

    if len(_MATCH_INDEX_CACHE) >= _MATCH_INDEX_CACHE_MAX:
        _MATCH_INDEX_CACHE.clear()
    # Holding a reference to df prevents id() reuse from aliasing the cache.
    _MATCH_INDEX_CACHE[id(df)] = (df, keys, exact_index)
    return keys, exact_index


# ── Duplicate-name disambiguation ────────────────────────────────────────────

# CBS team abbreviation -> Fangraphs abbreviation (only the ones that differ).
_CBS_TO_FG_TEAM = {
    "SD": "SDP", "TB": "TBR", "SF": "SFG", "KC": "KCR",
    "WAS": "WSN", "WSH": "WSN", "CWS": "CHW", "AZ": "ARI",
}


def _team_hint_match(proj_team, hint_team: str) -> bool:
    """True when a projection row's MLB team matches the CBS team hint."""
    if proj_team is None or not hint_team:
        return False
    p = str(proj_team).upper().strip()
    h = str(hint_team).upper().strip()
    h = _CBS_TO_FG_TEAM.get(h, h)
    if not p or not h:
        return False
    return p == h or (len(h) >= 2 and p.startswith(h)) or (len(p) >= 2 and h.startswith(p))


def _disambiguate_exact(
    df: pd.DataFrame,
    labels: list,
    side: str,
    display_name: str,
    mlb_team: Optional[str] = None,
) -> dict:
    """
    Pick deterministically among multiple projection rows that share the same
    cleaned name (true duplicates like the two Luis Garcias or the two Max
    Muncys).

    Policy:
      1. If a CBS mlb_team hint is available and it isolates exactly one row,
         use that row (silent -- this is a positive identification).
      2. Otherwise take the highest projected PA (batting) / IP (pitching)
         among the remaining candidates and WARN, naming the ambiguity. The
         volume tie-break favors the established major leaguer over the
         same-named prospect, which is right far more often than a coin flip,
         but it is still a guess -- hence the warning.
    """
    sub = df.loc[labels]

    if mlb_team and "team" in sub.columns:
        mask = sub["team"].map(lambda t: _team_hint_match(t, mlb_team))
        if int(mask.sum()) == 1:
            return sub[mask].iloc[0].to_dict()
        if int(mask.sum()) > 1:
            sub = sub[mask]

    vol_col = "pa" if side == "batting" else "ip"
    if vol_col in sub.columns:
        vols = pd.to_numeric(sub[vol_col], errors="coerce").fillna(0.0)
    else:
        vols = pd.Series(0.0, index=sub.index)
    pick = vols.idxmax()

    cands = "; ".join(
        f"{r.get('player_name')} ({r.get('team', '?')}, "
        f"{vols.get(i, 0.0):.0f} {vol_col.upper()})"
        for i, r in sub.iterrows()
    )
    chosen = df.loc[pick]
    warnings.warn(
        f"[forecast] Ambiguous player name '{display_name}' matches "
        f"{len(sub)} {side} projection rows [{cands}]; using "
        f"{chosen.get('player_name')} ({chosen.get('team', '?')}) by highest "
        f"{vol_col.upper()}. Disambiguate via the CBS team hint or "
        f"data/player_aliases.json if this is wrong.",
        stacklevel=2,
    )
    return chosen.to_dict()


def _match_player(
    name: str,
    batting_df: pd.DataFrame,
    pitching_df: pd.DataFrame,
    position: Optional[str] = None,
    mlb_team: Optional[str] = None,
) -> tuple[Optional[dict], str]:
    """
    Find a player's projected season stats in batting or pitching DataFrame.

    Handles CBS name quirks:
      - "(Batter)" / "(Pitcher)" qualifiers (Ohtani dual entity)
      - Stripped suffixes like "Jr." (Bobby Witt vs Bobby Witt Jr.)
      - Renames/nicknames via data/player_aliases.json (consulted first;
        see load_player_aliases for the file format)

    Match sequence:
      0. Alias map redirect (CBS name -> Fangraphs name)
      1. Exact cleaned-name match, both frames in search order. Multiple rows
         sharing the name are disambiguated deterministically (CBS mlb_team
         hint, then highest PA/IP with a warning -- see _disambiguate_exact).
      2. Substring fallback, accepted only when UNIQUE within the first frame
         that has any candidate. Multiple candidates mean the name is
         ambiguous and the player is reported unmatched instead of silently
         taking the first row.

    Search order: pitching first for a "(Pitcher)" qualifier or a
    pitcher-only CBS position hint ("P", "SP", "RP"); batting first otherwise.

    Args:
        position: optional CBS position string (e.g. "2B,OF", "P") used to
                  pick the frame search order.
        mlb_team: optional CBS MLB team abbreviation used to disambiguate
                  duplicate names.

    Returns:
        (row_dict, side) where side is 'batting' or 'pitching', or (None, '')
    """
    raw_lower = name.lower()
    bare_name = _strip_cbs_qualifiers(name)
    key = _clean_name(bare_name)

    # Alias map first: it can both rescue an unmatched name and redirect one
    # that would otherwise hit the wrong player.
    alias_target = load_player_aliases().get(key)
    if alias_target:
        key = _clean_name(alias_target)

    # Choose search order from the CBS qualifier, then the position hint.
    pos_tokens = [t.strip().upper() for t in str(position or "").split(",") if t.strip()]
    pitcher_hint = bool(pos_tokens) and all(t in ("P", "SP", "RP") for t in pos_tokens)
    if "(pitcher)" in raw_lower or ("(batter)" not in raw_lower and pitcher_hint):
        search_order = ((pitching_df, "pitching"), (batting_df, "batting"))
    else:
        search_order = ((batting_df, "batting"), (pitching_df, "pitching"))

    frames = [(df, side) for df, side in search_order
              if not df.empty and "player_name" in df.columns]

    # Tier 1: exact cleaned-name match (checked in both frames before any
    # fuzzy tier, so an exact hit in the second frame beats a substring hit
    # in the first).
    for df, side in frames:
        _, exact_index = _frame_match_index(df)
        labels = exact_index.get(key)
        if labels:
            if len(labels) == 1:
                return df.loc[labels[0]].to_dict(), side
            return _disambiguate_exact(df, labels, side, name, mlb_team), side

    # Tier 2: substring fallback, unique matches only.
    if key:
        import re
        pat = re.escape(key)
        for df, side in frames:
            keys, _ = _frame_match_index(df)
            fwd = list(df.index[keys.str.contains(pat, na=False)])
            rev = [lbl for lbl, pk in keys.items() if pk and pk in key]
            cands = list(dict.fromkeys(fwd + rev))
            if not cands:
                continue
            if len(cands) == 1:
                return df.loc[cands[0]].to_dict(), side
            names = ", ".join(
                f"{df.loc[lbl].get('player_name')} ({df.loc[lbl].get('team', '?')})"
                for lbl in cands[:6]
            ) + ("..." if len(cands) > 6 else "")
            warnings.warn(
                f"[forecast] '{name}' has {len(cands)} partial {side} matches "
                f"[{names}]; treating as UNMATCHED rather than guessing. "
                f"Add the correct mapping to data/player_aliases.json.",
                stacklevel=2,
            )
            return None, ""

    return None, ""


def _side_hint(name: str, position: Optional[str] = None) -> str:
    """Best guess at a player's side for unmatched-player reporting."""
    raw_lower = str(name).lower()
    if "(pitcher)" in raw_lower:
        return "pitching"
    if "(batter)" in raw_lower:
        return "batting"
    pos_tokens = [t.strip().upper() for t in str(position or "").split(",") if t.strip()]
    if pos_tokens:
        if all(t in ("P", "SP", "RP") for t in pos_tokens):
            return "pitching"
        return "batting"
    return "unknown"


def load_roster_hints(year: int) -> dict[tuple[str, str], dict]:
    """
    Position/MLB-team hints from the live CBS roster scrape
    (rosters_{year}.json), keyed by (fantasy_team, cleaned player name).

    The fantasy_rosters file only keeps names, but the scrape also carries
    each player's CBS position and MLB team; _match_player uses those to pick
    the right frame and to disambiguate duplicate names (the two Max Muncys
    are rostered on DIFFERENT fantasy teams, so the key includes the team).
    Returns {} when no scrape exists.
    """
    sp = scrape_roster_path(year)
    if not sp.exists():
        return {}
    try:
        scrape = json.loads(sp.read_text())
    except Exception:
        return {}

    hints: dict[tuple[str, str], dict] = {}
    for team, players in scrape.items():
        if not isinstance(players, list):
            continue
        for p in players:
            if not isinstance(p, dict):
                continue
            nm = p.get("player_name") or p.get("name")
            if not nm:
                continue
            hints[(team, _clean_name(_strip_cbs_qualifiers(nm)))] = {
                "position": p.get("position"),
                "mlb_team": p.get("mlb_team"),
            }
    return hints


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


def _xsys_sd(row, cat: str) -> float:
    """Cross-system SD for a category from the blended projection row (NaN if absent)."""
    v = row.get(f"_xsys_sd_{cat}")
    try:
        f = float(v)
        return f if np.isfinite(f) else np.nan
    except (TypeError, ValueError):
        return np.nan


def _player_dispersion(row: dict, line: dict, side: str) -> dict:
    """
    Per-player projection-noise variances for the Monte Carlo simulation.

    Counting stats get a variance directly. Rate stats are perturbed through
    their COMPONENT NUMERATORS so team AVG/ERA/WHIP stay internally
    consistent, so the rate SDs are converted to numerator SDs here:
        SD(H)        = SD(AVG)  * AB
        SD(ER)       = SD(ERA)  * IP / 9
        SD(WHIP*IP)  = SD(WHIP) * IP
    IP itself gets playing-time noise (there is no cross-system SD for IP).

    Source per category: the blend's cross-system SD (_xsys_sd_{cat}) treated
    as a LOWER BOUND on uncertainty, never a replacement for the calibrated
    floor. Projection systems share inputs and methods, so their agreement
    understates true outcome variance; disagreement above the floor widens
    the noise, agreement below it does not narrow it.
    Returns {"var": {stat: variance}, "used_xsys": bool}.
    """
    var: dict[str, float] = {}
    used_xsys = False

    def _sd_count(cat: str, val: float) -> float:
        nonlocal used_xsys
        floor_sd = max(_SIM_CV_FLOOR * val, _SIM_SD_MIN_COUNT)
        xs = _xsys_sd(row, cat)
        if val > 0 and 0.0 < xs <= _SIM_XSYS_CAP_CV * val:
            used_xsys = True
            return max(xs, floor_sd)
        if val > 0:
            return floor_sd
        return 0.0

    def _sd_rate(cat: str, cap: float, floor: float) -> float:
        nonlocal used_xsys
        xs = _xsys_sd(row, cat)
        if 0.0 < xs <= cap:
            used_xsys = True
            return max(xs, floor)
        return floor

    def _luck(mean: float) -> float:
        # Poisson-scale irreducible outcome variance, slightly overdispersed.
        if not _SIM_LUCK_ENABLED or not np.isfinite(mean) or mean <= 0:
            return 0.0
        return _SIM_LUCK_OVERDISP * mean

    if side == "batting":
        for cat in ("hr", "rbi", "r", "sb"):
            v = line.get(cat, 0.0)
            var[cat] = _sd_count(cat, v) ** 2 + _luck(v)
        ab = line.get("ab", 0.0)
        sd_avg = _sd_rate("avg", _SIM_AVG_SD_CAP, _SIM_AVG_SD_FLOOR) if ab > 0 else 0.0
        var["h"] = (sd_avg * ab) ** 2
        if _SIM_LUCK_ENABLED and ab > 0:
            p = line.get("avg", 0.0)
            if np.isfinite(p) and 0.0 < p < 1.0:
                var["h"] += ab * p * (1.0 - p)   # binomial luck on hits
    else:
        for cat in ("w", "k", "sv"):
            v = line.get(cat, 0.0)
            var[cat] = _sd_count(cat, v) ** 2 + _luck(v)
        ip = line.get("ip", 0.0)
        sd_era  = _sd_rate("era",  _SIM_ERA_SD_CAP,  _SIM_ERA_SD_FLOOR)  if ip > 0 else 0.0
        sd_whip = _sd_rate("whip", _SIM_WHIP_SD_CAP, _SIM_WHIP_SD_FLOOR) if ip > 0 else 0.0
        er_mean   = line.get("era", 0.0) * ip / 9.0 if ip > 0 else 0.0
        whip_mean = line.get("whip", 0.0) * ip if ip > 0 else 0.0
        var["er"]      = (sd_era * ip / 9.0) ** 2 + _luck(er_mean)
        var["whipnum"] = (sd_whip * ip) ** 2 + _luck(whip_mean)
        var["ip"]      = (_SIM_IP_CV * ip) ** 2

    return {"var": var, "used_xsys": used_xsys}


# Replacement-level fallback rates (used only when the free-agent pool cannot
# be computed): roughly 80% of league-average production per AB / per IP.
_REPL_DEFAULT_BAT = {"h": 0.238, "hr": 0.025, "rbi": 0.095, "r": 0.105, "sb": 0.010}
_REPL_DEFAULT_PIT = {"w": 0.050, "k": 0.900, "er": 0.500, "whipnum": 1.350, "sv": 0.0}
# Best-available FA pool size used for the replacement rates: one full active
# lineup's worth per side, i.e. the depth a real injury replacement comes from.
_REPL_POOL_BAT = 14
_REPL_POOL_PIT = 9

# ── Bench-aware injury backfill (simulate_forecast_standings) ────────────────
# The agent-based simulation (abm.py) showed that WHO fills an injured slot
# matters: it plays each team's actual bench and found the static forecast's
# uniform league-replacement backfill flatters thin-bench teams (Trade Winds'
# adversarial P(1st) came out far below the static number, with the gap
# attributed almost entirely to bench-depth realism). The static forecast now
# backfills each simulated injury from the injured team's OWN bench (its
# rostered players outside the active lineup that build_team_stat_lines
# selects), while anchoring the healthy branch at the league-average bench
# rate so relative bench quality moves the means without changing the league
# total. See simulate_forecast_standings for the exact treatment.
_SIM_BENCH_AWARE_ENABLED = True   # module-level kill switch (bench_aware param gates per call)
_BENCH_SHIFT_CAP_FRAC    = 0.03   # cap |EL*(R_team - R_bar)| at 3% of C per category
_BENCH_MAX_OPTIONS_BAT   = 5      # best bench options averaged per side (by SGP)
_BENCH_MAX_OPTIONS_PIT   = 5


def _bench_side_rates(bench: list[dict], side: str, n_keep: int) -> Optional[dict]:
    """
    Per-AB / per-IP production rates of a team's best bench options on one
    side (`bench` must already be SGP-sorted, best first; the top `n_keep`
    with positive volume are aggregated). Rates are component sums divided by
    the AB / IP sums, mirroring compute_replacement_rates. Saves are 0 by the
    same convention as the FA rates: an injury replacement, bench or wire,
    almost never inherits a closer role.

    Returns None when the side has no bench volume (caller falls back to the
    league FA replacement rates, i.e. the pre-bench-aware behavior).
    """
    vol_key = "ab" if side == "batting" else "ip"
    pool = [p for p in bench[:n_keep]
            if float(p.get(vol_key, 0.0) or 0.0) > 0.0]
    if side == "batting":
        ab_sum = sum(float(p.get("ab", 0.0) or 0.0) for p in pool)
        if ab_sum <= 0:
            return None
        return {c: round(sum(float(p.get(c, 0.0) or 0.0) for p in pool) / ab_sum, 5)
                for c in ("h", "hr", "rbi", "r", "sb")}
    ip_sum = sum(float(p.get("ip", 0.0) or 0.0) for p in pool)
    if ip_sum <= 0:
        return None
    return {
        "w":       round(sum(float(p.get("w",  0.0) or 0.0) for p in pool) / ip_sum, 5),
        "k":       round(sum(float(p.get("k",  0.0) or 0.0) for p in pool) / ip_sum, 5),
        "er":      round(sum(float(p.get("er", 0.0) or 0.0) for p in pool) / ip_sum, 5),
        "whipnum": round(sum(float(p.get("whip", 0.0) or 0.0)
                             * float(p.get("ip", 0.0) or 0.0) for p in pool) / ip_sum, 5),
        "sv":      0.0,
    }


def compute_replacement_rates(
    rosters:      dict[str, list[str]],
    batting_df:   pd.DataFrame,
    pitching_df:  pd.DataFrame,
    denominators: Optional[dict] = None,
    n_bat:        int = _REPL_POOL_BAT,
    n_pit:        int = _REPL_POOL_PIT,
) -> dict:
    """
    Per-AB / per-IP replacement rates from the best UNROSTERED players in the
    projection pool (the free agents an injured star's slot would actually be
    filled from). The top `n_bat` hitters and `n_pit` pitchers by SGP are
    aggregated; rates are their component sums divided by their AB / IP sums.
    Saves are deliberately 0: a waiver replacement almost never inherits a
    closer role. Rostered players are excluded by normalized exact-name match
    against the CBS rosters; the rare name mismatch leaves a rostered player
    in the pool and nudges the rates slightly upward, a second-order effect.

    Returns {"bat": {h, hr, rbi, r, sb per AB}, "pit": {w, k, er, whipnum
    per IP, sv=0}}; falls back to _REPL_DEFAULT_* when a side has no pool.
    """
    rostered = set()
    for players in rosters.values():
        for nm in players:
            rostered.add(_clean_name(_strip_cbs_qualifiers(nm)))

    try:
        from sgp_engine import compute_player_sgp
    except Exception:
        compute_player_sgp = None

    def _pool(df: pd.DataFrame, side: str, n_keep: int) -> list[dict]:
        if df.empty or "player_name" not in df.columns:
            return []
        keys, _ = _frame_match_index(df)
        cands = []
        for idx, row in df.iterrows():
            if keys.get(idx, "") in rostered:
                continue
            line = _player_line(row, side)
            vol = line.get("ab", 0.0) if side == "batting" else line.get("ip", 0.0)
            if vol <= 0:
                continue
            if compute_player_sgp is not None:
                try:
                    line["_sgp"] = compute_player_sgp(
                        line, denominators, side=side).get("total_sgp", 0.0)
                except Exception:
                    line["_sgp"] = vol
            else:
                line["_sgp"] = vol
            cands.append(line)
        cands.sort(key=lambda d: d["_sgp"], reverse=True)
        return cands[:n_keep]

    out = {"bat": dict(_REPL_DEFAULT_BAT), "pit": dict(_REPL_DEFAULT_PIT)}

    bat_pool = _pool(batting_df, "batting", n_bat)
    ab_sum = sum(p.get("ab", 0.0) for p in bat_pool)
    if ab_sum > 0:
        out["bat"] = {c: round(sum(p.get(c, 0.0) for p in bat_pool) / ab_sum, 5)
                      for c in ("h", "hr", "rbi", "r", "sb")}

    pit_pool = _pool(pitching_df, "pitching", n_pit)
    ip_sum = sum(p.get("ip", 0.0) for p in pit_pool)
    if ip_sum > 0:
        out["pit"] = {
            "w":       round(sum(p.get("w", 0.0) for p in pit_pool) / ip_sum, 5),
            "k":       round(sum(p.get("k", 0.0) for p in pit_pool) / ip_sum, 5),
            "er":      round(sum(p.get("er", 0.0) for p in pit_pool) / ip_sum, 5),
            "whipnum": round(sum(p.get("whip", 0.0) * p.get("ip", 0.0)
                                 for p in pit_pool) / ip_sum, 5),
            "sv":      0.0,
        }
    return out


def build_team_stat_lines(
    rosters:        dict[str, list[str]],
    batting_df:     pd.DataFrame,
    pitching_df:    pd.DataFrame,
    bat_spots:      Optional[int] = None,
    pit_spots:      Optional[int] = None,
    denominators:   Optional[dict] = None,
    include_injuries:       bool = True,
    injury_window_fraction: Optional[float] = None,
    injury_comp_share:      float = 1.0,
    roster_hints:  Optional[dict[tuple[str, str], dict]] = None,
    unmatched_out: Optional[list[tuple[str, str, str]]] = None,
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

    Injury layer inputs (include_injuries=True): each active player also gets
    a real-outcome IL probability (injury_model.il_probability, grounded in
    2021-2026 MLB IL history) scaled to `injury_window_fraction` of a season
    (default: the calendar remaining-season fraction). Per-player category
    components x `injury_comp_share` (1.0 when the input lines are already
    ROS-only; the remaining-season share when they are full-season lines) are
    stored under the team's `_inj_players` key, together with `_inj_repl`
    (free-agent replacement rates, see compute_replacement_rates),
    `_inj_bench` (the team's OWN bench backfill rates, see _bench_side_rates;
    sides with no bench volume fall back to the FA rates) and
    `_inj_mf_q` (missed-fraction quantile grids). simulate_forecast_standings
    consumes these; the deterministic table ignores them.

    Matching hints and diagnostics:
      roster_hints  -- optional {(fantasy_team, cleaned player name):
                       {"position", "mlb_team"}} map (see load_roster_hints);
                       used to pick the frame search order and to
                       disambiguate duplicate names.
      unmatched_out -- optional list; every player that could not be matched
                       to a projection row is appended as a
                       (fantasy_team, player_name, side_hint) triple so
                       callers can surface the undercount instead of relying
                       on the console warning.

    Returns {team_name: {stat: value, ...}}; missing players are warned once
    and reported through unmatched_out.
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

    # ── Injury-layer setup (shared across teams) ─────────────────────────
    _il_prob = None
    repl_rates = None
    if include_injuries:
        if injury_window_fraction is None:
            injury_window_fraction = max(
                1.0 - _season_elapsed_fraction(datetime.now().year), 0.02)
        try:
            from injury_model import il_probability as _il_prob
            repl_rates = compute_replacement_rates(
                rosters, batting_df, pitching_df, denominators)
        except Exception as exc:
            warnings.warn(f"[forecast] Injury layer unavailable ({exc}); "
                          "simulation will run without it.", stacklevel=2)
            _il_prob = None

    team_stats: dict[str, dict] = {}
    unmatched: list[tuple[str, str, str]] = []
    roster_hints = roster_hints or {}

    for team, players in rosters.items():
        hitters: list[dict] = []
        pitchers: list[dict] = []

        for player_name in players:
            hint = roster_hints.get(
                (team, _clean_name(_strip_cbs_qualifiers(player_name)))) or {}
            row, side = _match_player(
                player_name, batting_df, pitching_df,
                position=hint.get("position"), mlb_team=hint.get("mlb_team"),
            )
            if row is None:
                unmatched.append(
                    (team, player_name, _side_hint(player_name, hint.get("position"))))
                continue
            line = _player_line(row, side)
            line["_name"] = player_name
            line["_side"] = side
            line["_disp"] = _player_dispersion(row, line, side)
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

        # Aggregate per-player projection-noise variances (independence
        # assumption: team variance = sum of player variances).
        var_keys = ("hr", "rbi", "r", "sb", "h", "w", "k", "sv",
                    "er", "whipnum", "ip")
        tvar = {k: 0.0 for k in var_keys}
        n_xsys = 0
        for p in active_bat + active_pit:
            disp = p.get("_disp") or {}
            for k, v in (disp.get("var") or {}).items():
                tvar[k] += float(v)
            if disp.get("used_xsys"):
                n_xsys += 1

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
            # Roster coverage: players on the roster vs players matched to a
            # projection row (see validate_team_lines / MIN_MATCHED_PLAYERS).
            "_n_rostered": len(players),
            "_n_matched": len(hitters) + len(pitchers),
        }
        # Simulation dispersion diagnostics (see simulate_forecast_standings)
        team_stats[team].update(
            {f"_var_{k}": round(v, 4) for k, v in tvar.items()}
        )
        team_stats[team]["_disp_n_xsys"]    = n_xsys
        team_stats[team]["_disp_n_players"] = len(active_bat) + len(active_pit)

        # ── Injury-layer inputs (see docstring) ──────────────────────────
        if _il_prob is not None:
            inj_list: list[dict] = []
            mf_grids: dict[str, list] = {}
            basis = None
            share = float(injury_comp_share)
            for p in active_bat + active_pit:
                side = p.get("_side", "batting")
                try:
                    info = _il_prob(p.get("_name", ""), side=side,
                                    window_fraction=injury_window_fraction)
                except Exception:
                    continue
                grp = info["pos_group"]
                mf  = info["missed_frac_dist"]
                mf_grids.setdefault(grp, list(mf["quantiles"]))
                basis = basis or info["basis"]
                entry = {
                    "p":       round(float(info["p_event_ros"]), 4),
                    "grp":     grp,
                    "mf_mean": round(float(mf["mean"]), 4),
                    "side":    "bat" if side == "batting" else "pit",
                }
                if side == "batting":
                    for c in ("hr", "rbi", "r", "sb", "h", "ab"):
                        entry[c] = round(float(p.get(c, 0.0)) * share, 3)
                else:
                    entry["w"]  = round(float(p.get("w",  0.0)) * share, 3)
                    entry["k"]  = round(float(p.get("k",  0.0)) * share, 3)
                    entry["sv"] = round(float(p.get("sv", 0.0)) * share, 3)
                    entry["ip"] = round(float(p.get("ip", 0.0)) * share, 3)
                    entry["er"] = round(float(p.get("er", 0.0)) * share, 3)
                    entry["whipnum"] = round(
                        float(p.get("whip", 0.0)) * float(p.get("ip", 0.0)) * share, 3)
                inj_list.append(entry)
            team_stats[team]["_inj_players"] = inj_list
            team_stats[team]["_inj_repl"]    = repl_rates
            team_stats[team]["_inj_mf_q"]    = mf_grids
            team_stats[team]["_inj_basis"]   = basis

            # Per-team BENCH backfill rates: the players this roster would
            # actually plug in when an active player goes down (rostered but
            # outside the SGP-selected active lineup). A side with no bench
            # volume falls back to the league FA replacement rates, which is
            # exactly the pre-bench-aware behavior for that side. Consumed by
            # simulate_forecast_standings when bench_aware is on.
            fa = repl_rates or {"bat": dict(_REPL_DEFAULT_BAT),
                                "pit": dict(_REPL_DEFAULT_PIT)}
            bench_bat = hitters[bat_spots:]
            bench_pit = pitchers[pit_spots:]
            rb_team = _bench_side_rates(bench_bat, "batting", _BENCH_MAX_OPTIONS_BAT)
            rp_team = _bench_side_rates(bench_pit, "pitching", _BENCH_MAX_OPTIONS_PIT)
            team_stats[team]["_inj_bench"] = {
                "bat":         rb_team if rb_team is not None else dict(fa.get("bat") or _REPL_DEFAULT_BAT),
                "pit":         rp_team if rp_team is not None else dict(fa.get("pit") or _REPL_DEFAULT_PIT),
                "bat_source":  "bench" if rb_team is not None else "fa_fallback",
                "pit_source":  "bench" if rp_team is not None else "fa_fallback",
                "n_bench_bat": len(bench_bat),
                "n_bench_pit": len(bench_pit),
            }

    if unmatched:
        warnings.warn(
            f"[forecast] {len(unmatched)} players not found in projections: "
            + ", ".join(f"{p} ({t})" for t, p, _ in unmatched[:10])
            + ("..." if len(unmatched) > 10 else ""),
            stacklevel=2,
        )
    if unmatched_out is not None:
        unmatched_out.extend(unmatched)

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
ALL_CATS = ["hr", "rbi", "r", "sb", "avg", "w", "k", "sv", "era", "whip"]

def _season_elapsed_fraction(year: int, today=None) -> float:
    """Fraction of the MLB regular season already played (0..1, calendar-based).

    The season window comes from league_config (season_start / season_end).
    """
    from league_config import season_fraction_elapsed
    return season_fraction_elapsed(year, today)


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
        if tot_ab <= 0 or tot_ip <= 0:
            # The old sentinel path (AVG 0.000 / ERA 9.99 / WHIP 2.0) is what
            # corrupted every team's ranks in the 3 Aug 2026 snapshot.
            raise ForecastInputError(
                f"Team '{team}' has an empty rest-of-season line "
                f"(AB {ros_ab:.0f}, IP {ros_ip:.0f}); cannot rebuild AVG/ERA/WHIP. "
                "Check the roster scrape and the ROS projection files.")
        avg  = (act_h + ros_h) / tot_ab
        era  = 9.0 * (act_er + ros_er) / tot_ip
        whip = (act_whip_ip + ros_whip_ip) / tot_ip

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
            # Diagnostics / rate-stat components (act + ros totals)
            "_ip": round(tot_ip, 1), "_ab": round(tot_ab, 1),
            "_h": round(act_h + ros_h, 1),
            "_er": round(act_er + ros_er, 1),
            "_whip_ip": round(act_whip_ip + ros_whip_ip, 1),
            "_act_ab_est": round(act_ab, 1), "_act_ip_est": round(act_ip, 1),
            "_n_hit": ros.get("_n_hit"), "_n_pit": ros.get("_n_pit"),
            "_n_rostered": ros.get("_n_rostered"),
            "_n_matched": ros.get("_n_matched"),
            # ROS share of each category (banked = total - ROS). The
            # league-offense factor in simulate_forecast_standings scales
            # only this share; banked stats are immune, the same discipline
            # as every other noise source.
            "_ros_hr":      round(float(ros.get("hr",  0.0)), 1),
            "_ros_rbi":     round(float(ros.get("rbi", 0.0)), 1),
            "_ros_r":       round(float(ros.get("r",   0.0)), 1),
            "_ros_sb":      round(float(ros.get("sb",  0.0)), 1),
            "_ros_w":       round(float(ros.get("w",   0.0)), 1),
            "_ros_k":       round(float(ros.get("k",   0.0)), 1),
            "_ros_sv":      round(float(ros.get("sv",  0.0)), 1),
            "_ros_h":       round(ros_h, 1),
            "_ros_er":      round(ros_er, 1),
            "_ros_whipnum": round(ros_whip_ip, 1),
            # Elapsed season fraction: shrinks the factor's sigma_f.
            "_elapsed_frac": round(f, 4),
        }
        # Simulation dispersion: only the ROS share of the season is
        # uncertain, so the ROS-line variances pass through unchanged and the
        # banked actual portion contributes zero variance. This is what makes
        # late-season forecasts visibly tighter than April ones. The injury-
        # layer inputs (_inj_*) pass through the same way: they describe the
        # ROS share only, so banked stats are immune to simulated injuries.
        for k, v in ros.items():
            if k.startswith(("_var_", "_disp_", "_inj_")):
                combined[team][k] = v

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
# Monte Carlo standings simulation
# ---------------------------------------------------------------------------

_SIM_COUNT_CATS = ["hr", "rbi", "r", "sb", "w", "k", "sv"]


def simulate_forecast_standings(
    team_stats: dict[str, dict],
    n_draws: int = 1000,
    seed: int = 42,
    return_draws: bool = False,
    deterministic: Optional[pd.DataFrame] = None,
    injuries: bool = True,
    factor_noise: bool = True,
    bench_aware: bool = True,
    band_inflation: Optional[float] = None,
) -> tuple[pd.DataFrame, dict]:
    """
    Monte Carlo uncertainty on the deterministic forecast: re-run the roto
    standings `n_draws` times, perturbing each team's category totals by the
    aggregated projection noise, and report finish-probability summaries.

    Noise model (see the _SIM_* constants for sources and calibration):
      - Counting stats: team total ~ Normal(mean, sqrt(_var_{cat})), variance
        summed over active-roster players (independence assumption).
      - Rate stats stay internally consistent by perturbing components:
        AVG = H'/AB (AB fixed), ERA = 9*ER'/IP', WHIP = (WHIP*IP)'/IP'.
        IP carries playing-time noise, which also lets the league-wide
        qualifying minimums (Midgets' Rule) flip per draw.
      - In ytd+ros mode the _var_* diagnostics cover only the ROS share, so
        the banked portion of the season is never perturbed.
      - Teams with no _var_* diagnostics at all fall back to team-level CV
        floors (_SIM_TEAM_*), so hand-built stat lines still simulate.

    Injury layer (injuries=True, active when the stat lines carry
    _inj_players from build_team_stat_lines):
      - Per draw, per rostered player: Bernoulli(p_event_ros) decides whether
        the player has an IL event; if so a missed fraction is sampled from
        the empirical missed-fraction quantile grid for the player's position
        group (real 2021-2026 IL outcomes via il_panel.py).
      - The player's ROS components are reduced by the missed fraction and
        the missed share is backfilled at the injured TEAM'S OWN bench rates
        when bench_aware is on (see below), otherwise at the league free-
        agent replacement level (_inj_repl per-AB / per-IP rates; saves
        backfill at 0 either way). IP and AB are backfilled one-for-one, so
        playing-time volume is unchanged.
      - MEAN ANCHORING (healthy-branch upscaling): projection means already
        embed average durability, so naively subtracting sampled injury time
        would double-count it and drag the center down. Instead the healthy
        branch of each player-component is scaled by
            k = (C - EL*R_bar) / (C * (1 - EL)),  EL = p * E[missed_frac],
        where R_bar is the LEAGUE-AVERAGE backfill rate (see the bench layer
        below; with bench_aware off, R_bar is simply the league FA rate R and
        the formula reduces to the original k = (C - EL*R)/(C(1-EL)), which
        makes E[(1-L)*C*k + L*R] = C exactly). Expected team-category totals
        match the deterministic forecast up to the bench-quality term below,
        and the layer otherwise only reshapes the distribution (wider bands,
        left skew, lower P(1st) for teams whose lead rides on fragile stars).
        The anchoring is exact except for components with a zero projection
        or below-replacement players (k clamped at 0), both negligible at
        team scale. A player with p = 1 and missed fraction 1 has no healthy
        branch and therefore contributes exactly the backfill in every draw.

    Bench-aware backfill (bench_aware=True and _SIM_BENCH_AWARE_ENABLED, and
    at least one stat line carries `_inj_bench` from build_team_stat_lines):
      - MOTIVATION: the agent-based simulation (abm.py) plays each team's
        ACTUAL bench when players go down and found this matters a lot: the
        uniform league-replacement backfill flatters thin-bench teams, and
        the ABM attributed nearly all of its adversarial-vs-static P(1st)
        gap for Trade Winds (the league's thinnest bench) to bench-depth
        realism rather than opponent behavior. This layer ports that realism
        into the static forecast with a principled mean treatment.
      - RATES: each team's per-AB / per-IP bench backfill rate per category
        comes from its own rostered players outside the active lineup
        (_inj_bench, computed by build_team_stat_lines over the best
        _BENCH_MAX_OPTIONS_* bench options per side). A team whose bench is
        empty or missing a side falls back to the league FA rate for that
        side, exactly the old behavior.
      - MEAN TREATMENT: league-level calibration is kept but RELATIVE bench
        quality matters. Per component, the league-average backfill rate
        R_bar is the injury-exposure-weighted mean of the team rates
        (weights EL_p * AB_p or EL_p * IP_p per at-risk player, which is the
        weighting that preserves the league total exactly). The healthy
        branch anchors at R_bar:
            k = (C - EL*R_bar) / (C * (1 - EL)),
        while the injured share backfills at the team's own rate R_team, so
            E[team total] = C + EL*(R_team - R_bar).
        Thin-bench teams pay, deep-bench teams gain, the league total is
        preserved, and a league of identical benches (or all-fallback
        benches) reproduces the uniform behavior: R_team = R_bar for every
        player, so E = C everywhere. When NO stat line carries bench rates
        the code path is bit-for-bit identical to the pre-bench simulation.
      - CAP: the expected mean shift is capped for sanity at
        _BENCH_SHIFT_CAP_FRAC of the team's projected category total C:
        |sum_players EL*(R_team - R_bar)| <= cap per team-category. When the
        raw shift exceeds the cap, each player's effective backfill rate is
        shrunk toward R_bar by the common factor that lands the team exactly
        on the cap (recorded in metadata["bench_backfill"]["cap_events"]).
      - KILL SWITCH: bench_aware=False (or _SIM_BENCH_AWARE_ENABLED=False)
        restores the uniform league-replacement path bit-for-bit; the bench
        computation consumes no rng either way.
      - KNOWN LIMIT (empirical, July 2026): the FA fallback for an EMPTY
        bench side is generous. The FA rates average the best unrostered
        players, and on the 2026 rosters they beat every team's actual
        bench, so a team with no bench pitchers at all (Trade Winds) scores
        a small positive bench effect rather than the penalty the ABM
        assigns it. The ABM's penalty for an empty bench is an AVAILABILITY
        effect, weeks of zero production until a budget-constrained FAAB bid
        wins against eleven competitors, and this layer's instant-backfill
        assumption cannot express that regardless of the rate used. Wire
        latency and budget competition remain ABM-only; read the two models
        accordingly.
      - metadata["bench_backfill"] records the mode that ran, the per-team
        expected shift per component (raw category units), and an `effect`
        table: bench_pts_effect = expected roto-point swing from each team's
        bench quality (the deterministic table rescored along the shift
        direction, least-squares slope over a grid like the factor-exposure
        report, so rank-flip staircases average out).

    League-offense factor (factor_noise=True and _SIM_FACTOR_ENABLED):
      - Per draw, ONE shared shock f ~ N(0, sigma_f) is sampled for the whole
        league, where sigma_f = _SIM_FACTOR_BASE_SIGMA * (1 - elapsed
        fraction), floored at _SIM_FACTOR_SIGMA_FLOOR (see the constants
        block for the calibration reasoning). The elapsed fraction is read
        from the `_elapsed_frac` diagnostic written by combine_actual_and_ros
        (0.0 when absent, i.e. full-season mode carries the full-season
        sigma).
      - Each affected component's ROS share is scaled by (1 + beta_cat * f)
        with the per-category elasticities in _SIM_FACTOR_BETAS; the banked
        share (total - `_ros_*`, zero banked when `_ros_*` is absent) is
        immune, the same discipline as all other noise. The scaling is
        applied to the noisy ROS share AFTER the independent and injury
        draws, so it composes with them rather than replacing them.
      - Mean anchoring is automatic: E[f] = 0 and the scaling is linear in
        f, so expected category totals are unchanged; the factor only adds
        CORRELATED spread that hitting-tilted and pitching-tilted teams
        experience with opposite sign.
      - metadata["factor_noise"] reports sigma_f, the betas, and a per-team
        exposure table: offense_beta_pts = expected roto-point swing from a
        +1 SD offense shock (the deterministic table rescored over a
        quantile grid of f; least-squares slope scaled to 1 SD, see the
        inline comment). Positive = hitting-tilted.

    The AYRL qualifying minimums are applied PER DRAW on that draw's league
    totals: ERA/WHIP points void in draws where simulated league IP < 900
    (AB is not perturbed, so the REHAB Rule is constant across draws).
    Ranking uses the same tie-splitting as the deterministic path (average
    rank per category); final-standings ties split by stat-line order.

    Args:
      deterministic: optional compute_forecast_standings DataFrame; when
                     given, det_rank is taken from its proj_rank column for
                     exact continuity. Otherwise det_rank is recomputed from
                     the (rounded) category means, which matches the
                     deterministic table except on exact total-point ties.
      injuries:      set False to disable the injury layer (the base
                     projection-noise simulation is unchanged either way).
      factor_noise:  set False to disable the league-offense factor
                     (ablation kill switch; the factor draw happens after
                     every other rng consumption, so turning it off
                     reproduces the factor-free stream exactly).
      bench_aware:   set False to backfill every simulated injury at the
                     uniform league FA replacement rate (the pre-bench
                     behavior; see the bench-aware section above). ANDed
                     with the _SIM_BENCH_AWARE_ENABLED module switch.

    Returns (summary_df, metadata):
      summary_df: team, det_rank, exp_pts, p10_pts, p90_pts,
                  p10_pts_raw, p90_pts_raw, p_first, p_top3, p_bottom3,
                  mean_rank. p10_pts/p90_pts are the simulated percentiles
                  stretched by `band_inflation` (default SIM_BAND_INFLATION)
                  around exp_pts; the *_raw columns are the unstretched
                  simulation. Pass band_inflation=1.0 for the raw band.
      metadata:   n_draws, seed, noise_source ("xsys_sd" when any player
                  dispersion came from the cross-system SDs, otherwise
                  "cv_floor_fallback"), void probabilities, timing,
                  injury_model {enabled, basis, mean_anchoring, avg_p_event,
                  n_players}, factor_noise {enabled, sigma_f, betas,
                  exposure}, and bench_backfill {enabled, mode, cap_frac,
                  shift, cap_events, effect}.
    """
    import time as _time
    t0 = _time.perf_counter()

    teams = list(team_stats.keys())
    n = len(teams)
    if n == 0:
        return pd.DataFrame(), {"n_draws": n_draws, "seed": seed,
                                "noise_source": "cv_floor_fallback",
                                "error": "no teams"}

    def _get(t: str, key: str, default: float = np.nan) -> float:
        v = team_stats[t].get(key)
        try:
            f = float(v)
            return f if np.isfinite(f) else default
        except (TypeError, ValueError):
            return default

    def _vec(key: str, default: float = np.nan) -> np.ndarray:
        return np.array([_get(t, key, default) for t in teams], dtype=float)

    has_any_var = any(
        any(k.startswith("_var_") for k in s) for s in team_stats.values()
    )
    n_xsys_players  = int(sum(_get(t, "_disp_n_xsys", 0.0) or 0.0 for t in teams))
    n_disp_players  = int(sum(_get(t, "_disp_n_players", 0.0) or 0.0 for t in teams))
    noise_source = "xsys_sd" if (has_any_var and n_xsys_players > 0) else "cv_floor_fallback"

    def _sd(var_key: str, fallback: np.ndarray) -> np.ndarray:
        """Team SD per category: sqrt(_var_*) when present, else the fallback."""
        out = np.empty(n)
        for i, t in enumerate(teams):
            v = team_stats[t].get(var_key)
            if v is not None and np.isfinite(_get(t, var_key)):
                out[i] = np.sqrt(max(_get(t, var_key), 0.0))
            else:
                out[i] = fallback[i]
        return out

    # ── Means, components, and SDs ────────────────────────────────────────
    means = {c: _vec(c) for c in _SIM_COUNT_CATS + ["avg", "era", "whip"]}
    ab = _vec("_ab")
    ip = _vec("_ip")
    # Rate-stat component numerators; reconstructed from the rates when the
    # stat line does not carry them explicitly.
    h       = _vec("_h")
    er      = _vec("_er")
    whipnum = _vec("_whip_ip")
    h       = np.where(np.isfinite(h),       h,       means["avg"]  * ab)
    er      = np.where(np.isfinite(er),      er,      means["era"]  * ip / 9.0)
    whipnum = np.where(np.isfinite(whipnum), whipnum, means["whip"] * ip)

    sd_cnt  = {c: _sd(f"_var_{c}", _SIM_TEAM_CV_COUNT * np.abs(np.nan_to_num(means[c])))
               for c in _SIM_COUNT_CATS}
    ab_safe = np.nan_to_num(ab)
    ip_safe = np.nan_to_num(ip)
    sd_h    = _sd("_var_h",       _SIM_TEAM_AVG_SD * ab_safe)
    sd_er   = _sd("_var_er",      _SIM_TEAM_ERA_SD * ip_safe / 9.0)
    sd_wnum = _sd("_var_whipnum", _SIM_TEAM_WHIP_SD * ip_safe)
    sd_ip   = _sd("_var_ip",      _SIM_TEAM_IP_CV * ip_safe)

    # ── Vectorized draws: (n_draws, n_teams) per quantity ────────────────
    rng = np.random.default_rng(seed)

    def _draw(mean: np.ndarray, sd: np.ndarray) -> np.ndarray:
        z = rng.standard_normal((n_draws, n))
        return np.maximum(mean[None, :] + sd[None, :] * z, 0.0)

    vals: dict[str, np.ndarray] = {}
    for c in _SIM_COUNT_CATS:
        vals[c] = _draw(np.nan_to_num(means[c]), sd_cnt[c])
        vals[c] = np.where(np.isfinite(means[c])[None, :], vals[c], np.nan)

    # Rate-stat component draws (rates themselves are formed after the
    # injury shocks below so the components stay internally consistent).
    h_ok = np.isfinite(h) & np.isfinite(ab) & (ab > 0)
    h_draws = _draw(np.where(h_ok, h, 0.0), np.where(h_ok, sd_h, 0.0))

    # IP: playing-time noise, shared by ERA and WHIP denominators and by the
    # per-draw Midgets' Rule check. Injuries do not perturb IP: the missed
    # share is backfilled one-for-one at replacement level.
    ip_ok = np.isfinite(ip) & (ip > 0)
    ip_draws = _draw(np.where(ip_ok, ip, 0.0), np.where(ip_ok, sd_ip, 0.0))
    ip_denom = np.maximum(ip_draws, 1e-9)

    er_ok = np.isfinite(er) & ip_ok
    er_draws = _draw(np.where(er_ok, er, 0.0), np.where(er_ok, sd_er, 0.0))

    wn_ok = np.isfinite(whipnum) & ip_ok
    wn_draws = _draw(np.where(wn_ok, whipnum, 0.0), np.where(wn_ok, sd_wnum, 0.0))

    # ── Injury layer (see docstring: sampling, backfill, mean anchoring) ──
    # Bench-aware backfill state (consumes no rng; see the docstring).
    bench_on = bool(bench_aware and _SIM_BENCH_AWARE_ENABLED)
    n_bench_teams = sum(1 for t in teams
                        if isinstance(team_stats[t].get("_inj_bench"), dict))
    use_bench = False                        # set True inside the injury block
    bench_shift: dict[str, np.ndarray] = {}  # per-component expected mean shift
    cap_events: list[dict] = []

    inj_players: list[tuple[int, dict]] = []
    if injuries:
        for i, t in enumerate(teams):
            for p in (team_stats[t].get("_inj_players") or []):
                try:
                    if float(p.get("p", 0.0)) > 0.0:
                        inj_players.append((i, p))
                except (TypeError, ValueError):
                    continue
    inj_meta: dict = {
        "enabled":        bool(inj_players),
        "requested":      bool(injuries),
        "basis":          next((team_stats[t].get("_inj_basis") for t in teams
                                if team_stats[t].get("_inj_basis")), None),
        "mean_anchoring": "healthy_branch_upscale",
        "n_players":      len(inj_players),
        "avg_p_event":    None,
    }
    if inj_players:
        n_p   = len(inj_players)
        tidx  = np.array([i for i, _ in inj_players])
        p_arr = np.clip(np.array([float(p.get("p", 0.0)) for _, p in inj_players]),
                        0.0, 1.0)
        mf_mean = np.array([float(p.get("mf_mean", 0.35)) for _, p in inj_players])
        grps    = [str(p.get("grp", "all")) for _, p in inj_players]
        inj_meta["avg_p_event"] = round(float(p_arr.mean()), 4)
        inj_meta["avg_missed_frac_given_event"] = round(float(mf_mean.mean()), 4)

        grids: dict[str, np.ndarray] = {}
        for t in teams:
            for g, q in (team_stats[t].get("_inj_mf_q") or {}).items():
                if g not in grids and q:
                    grids[g] = np.asarray(q, dtype=float)

        # Event and missed-fraction draws (players x draws, vectorized).
        event = rng.random((n_draws, n_p)) < p_arr[None, :]
        u = rng.random((n_draws, n_p))
        frac = np.empty((n_draws, n_p))
        for g in set(grps):
            cols = np.array([gg == g for gg in grps])
            grid = grids.get(g)
            if grid is None or grid.size < 2:
                frac[:, cols] = mf_mean[cols][None, :]
            else:
                frac[:, cols] = np.interp(
                    u[:, cols], np.linspace(0.0, 1.0, grid.size), grid)
        loss = np.where(event, frac, 0.0)                 # L in the docstring
        el = np.clip(p_arr * mf_mean, 0.0, 1.0 - 1e-6)    # E[L] per player

        repl = next((team_stats[t].get("_inj_repl") for t in teams
                     if team_stats[t].get("_inj_repl")), None) or {}
        rb = repl.get("bat") or _REPL_DEFAULT_BAT
        rp = repl.get("pit") or _REPL_DEFAULT_PIT
        ab_p = np.array([float(p.get("ab", 0.0) or 0.0) for _, p in inj_players])
        ip_p = np.array([float(p.get("ip", 0.0) or 0.0) for _, p in inj_players])

        member = np.zeros((n_p, n))
        member[np.arange(n_p), tidx] = 1.0

        # ── Bench-aware backfill setup (see docstring) ────────────────────
        use_bench = bench_on and n_bench_teams > 0
        inj_meta["bench_aware"] = use_bench

        def _rate_arr(comp: str, side_key: str) -> np.ndarray:
            """Per-at-risk-player backfill RATE (per AB / per IP): the
            player's own team's bench rate when bench-aware, else the league
            FA rate. Missing entries fall back to the FA rate."""
            league = float((rb if side_key == "bat" else rp).get(comp, 0.0) or 0.0)
            if not use_bench:
                return np.full(n_p, league)
            out = np.empty(n_p)
            for j, (i, _) in enumerate(inj_players):
                side_rates = (team_stats[teams[i]].get("_inj_bench")
                              or {}).get(side_key) or {}
                v = side_rates.get(comp)
                try:
                    fv = float(v)
                    out[j] = fv if np.isfinite(fv) else league
                except (TypeError, ValueError):
                    out[j] = league
            return out

        # Team totals per component: the C the mean-shift cap is relative to.
        comp_totals = {c: np.nan_to_num(means[c]) for c in _SIM_COUNT_CATS}
        comp_totals["h"]       = np.where(h_ok,  h,       0.0)
        comp_totals["er"]      = np.where(er_ok, er,      0.0)
        comp_totals["whipnum"] = np.where(wn_ok, whipnum, 0.0)

        def _shock(comp: str, side_key: str) -> np.ndarray:
            """(n_draws, n_teams) injury shock for one component.

            Anchors the healthy branch at the league-average backfill rate
            R_bar and backfills at the team's own (possibly capped) rate, so
            E[team total] = C + EL*(R_team - R_bar); with bench-aware off,
            R_team = R_bar = the league FA rate and E[team total] = C.
            """
            c_arr = np.array([float(p.get(comp, 0.0) or 0.0)
                              for _, p in inj_players])
            vol = ab_p if side_key == "bat" else ip_p
            league = float((rb if side_key == "bat" else rp).get(comp, 0.0) or 0.0)
            rate_team = _rate_arr(comp, side_key)
            # Exposure-weighted league-average rate (preserves league total).
            # Identical rates short-circuit exactly, so a uniform-bench (or
            # bench-off) league reproduces the old arithmetic bit-for-bit.
            w = el * vol
            if not use_bench or np.all(rate_team == rate_team[0]):
                rate_bar = float(rate_team[0]) if n_p else league
            elif float(w.sum()) > 0.0:
                rate_bar = float((w * rate_team).sum() / w.sum())
            else:
                rate_bar = league
            r_bar  = rate_bar * vol
            r_team = rate_team * vol
            # Mean-shift cap: |sum_j el*(r_team - r_bar)| per team-category
            # is capped at _BENCH_SHIFT_CAP_FRAC of the team total; shrink
            # every team player's rate toward R_bar by a common factor.
            shift_raw = (el * (r_team - r_bar)) @ member
            cap = _BENCH_SHIFT_CAP_FRAC * np.abs(comp_totals[comp])
            scale_t = np.where(np.abs(shift_raw) > cap,
                               cap / np.maximum(np.abs(shift_raw), 1e-12), 1.0)
            r_eff = r_bar + scale_t[tidx] * (r_team - r_bar)
            bench_shift[comp] = (el * (r_eff - r_bar)) @ member
            if use_bench:
                for ti in np.where(scale_t < 1.0)[0]:
                    cap_events.append({
                        "team": teams[ti], "component": comp,
                        "raw_shift":    round(float(shift_raw[ti]), 3),
                        "capped_shift": round(float(bench_shift[comp][ti]), 3),
                    })
            k_fac = np.where(
                c_arr > 1e-9,
                (c_arr - el * r_bar) / np.maximum(c_arr * (1.0 - el), 1e-12),
                1.0,
            )
            k_fac = np.maximum(k_fac, 0.0)   # below-replacement clamp
            x = (1.0 - loss) * (c_arr * k_fac)[None, :] + loss * r_eff[None, :]
            return (x - c_arr[None, :]) @ member

        for c in ("hr", "rbi", "r", "sb", "w", "k", "sv"):
            vals[c] = np.maximum(vals[c] + _shock(c, "bat" if c in
                                                  ("hr", "rbi", "r", "sb") else "pit"), 0.0)
        h_draws  = np.maximum(h_draws  + _shock("h",       "bat"), 0.0)
        er_draws = np.maximum(er_draws + _shock("er",      "pit"), 0.0)
        wn_draws = np.maximum(wn_draws + _shock("whipnum", "pit"), 0.0)

    # ── League-offense factor (see docstring / constants block) ──────────
    # ROS share per component: the `_ros_*` diagnostics from
    # combine_actual_and_ros when present, else the full mean (full-season
    # mode: nothing is banked). Clipped into [0, total] for safety.
    def _ros_vec(key: str, full: np.ndarray) -> np.ndarray:
        full_safe = np.nan_to_num(full)
        out = np.empty(n)
        for i, t in enumerate(teams):
            v = _get(t, f"_ros_{key}")
            out[i] = v if np.isfinite(v) else full_safe[i]
        return np.clip(out, 0.0, full_safe)

    season_frac = max(
        [f for f in (_get(t, "_elapsed_frac") for t in teams)
         if np.isfinite(f)] + [0.0]
    )
    sigma_f = max(_SIM_FACTOR_BASE_SIGMA * (1.0 - min(max(season_frac, 0.0), 1.0)),
                  _SIM_FACTOR_SIGMA_FLOOR)
    factor_on = bool(factor_noise and _SIM_FACTOR_ENABLED)

    ros_share = {c: _ros_vec(c, np.nan_to_num(means[c])) for c in _SIM_COUNT_CATS}
    ros_share["h"]       = _ros_vec("h",       np.where(h_ok,  h,       0.0))
    ros_share["er"]      = _ros_vec("er",      np.where(er_ok, er,      0.0))
    ros_share["whipnum"] = _ros_vec("whipnum", np.where(wn_ok, whipnum, 0.0))

    if factor_on:
        # Drawn LAST so factor_noise=False leaves the rng stream (and thus
        # every other draw) bit-identical to the factor-free simulation.
        f_shock = rng.standard_normal(n_draws) * sigma_f    # (n_draws,)

        def _apply_factor(mat: np.ndarray, total: np.ndarray,
                          comp: str) -> np.ndarray:
            """Scale the noisy ROS share of `mat` by (1 + beta * f)."""
            beta = _SIM_FACTOR_BETAS.get(comp, 0.0)
            if beta == 0.0:
                return mat
            banked = (np.nan_to_num(total) - ros_share[comp])[None, :]
            scale = 1.0 + beta * f_shock[:, None]
            return np.maximum(banked + (mat - banked) * scale, 0.0)

        for c in _SIM_COUNT_CATS:
            vals[c] = _apply_factor(vals[c], means[c], c)
        h_draws  = _apply_factor(h_draws,  np.where(h_ok,  h,       0.0), "h")
        er_draws = _apply_factor(er_draws, np.where(er_ok, er,      0.0), "er")
        wn_draws = _apply_factor(wn_draws, np.where(wn_ok, whipnum, 0.0), "whipnum")

    # ── Rate stats from (possibly injury-shocked) components ─────────────
    vals["avg"] = np.where(
        h_ok[None, :], h_draws / np.where(h_ok, ab, 1.0)[None, :],
        np.tile(means["avg"], (n_draws, 1)),
    )
    vals["era"] = np.where(
        er_ok[None, :], 9.0 * er_draws / ip_denom,
        np.tile(means["era"], (n_draws, 1)),
    )
    vals["whip"] = np.where(
        wn_ok[None, :], wn_draws / ip_denom,
        np.tile(means["whip"], (n_draws, 1)),
    )

    # ── Scoring (same rules as compute_forecast_standings) ───────────────
    from scipy.stats import rankdata

    all_cats = BATTING_CATS + PITCHING_CATS

    # Per-draw qualifying minimums, league-wide (mirrors
    # check_qualifying_minimums: missing volume is unknown, never zero).
    has_ab = any("_ab" in s for s in team_stats.values())
    has_ip = any("_ip" in s for s in team_stats.values())
    league_ab = float(np.nansum(np.where(np.isfinite(ab), ab, 0.0)))
    void_avg = bool(has_ab and league_ab < AB_MINIMUM)
    league_ip_draws = np.where(ip_ok[None, :], ip_draws, 0.0).sum(axis=1)
    void_ip_mask = (league_ip_draws < IP_MINIMUM) if has_ip else np.zeros(n_draws, bool)

    def _points(mat: np.ndarray, cat: str, void_mask=None, voided=False) -> np.ndarray:
        """Roto points per draw: rank 1..n_valid, ties averaged (CBS rule)."""
        pts = np.zeros_like(mat)
        valid = np.isfinite(mat).all(axis=0)
        if valid.any() and not voided:
            sub = mat[:, valid]
            sub = -sub if cat in INVERSE_CATS else sub
            pts[:, valid] = rankdata(sub, method="average", axis=1)
        if void_mask is not None:
            pts[void_mask, :] = 0.0
        return pts

    total = np.zeros((n_draws, n))
    for cat in all_cats:
        if cat in ("era", "whip"):
            total += _points(vals[cat], cat, void_mask=void_ip_mask)
        elif cat == "avg":
            total += _points(vals[cat], cat, voided=void_avg)
        else:
            total += _points(vals[cat], cat)

    # Final standings per draw: rank 1 = most points. Stable argsort splits
    # exact total-point ties by stat-line order (matches the deterministic
    # table's stable ordering).
    order = np.argsort(-total, axis=1, kind="stable")
    ranks = np.empty_like(order)
    np.put_along_axis(ranks, order, np.arange(1, n + 1)[None, :].repeat(n_draws, 0), axis=1)

    # ── Deterministic reference rank ──────────────────────────────────────
    # Prefer the caller's compute_forecast_standings table for exact
    # continuity; otherwise recompute a zero-noise pass over the same
    # (rounded) category means the deterministic path ranks.
    det_rank = None
    if deterministic is not None and not deterministic.empty \
            and {"team", "proj_rank"} <= set(deterministic.columns):
        by_team = dict(zip(deterministic["team"], deterministic["proj_rank"]))
        if all(t in by_team for t in teams):
            det_rank = np.array([int(by_team[t]) for t in teams])
    if det_rank is None:
        det_vals = {cat: means[cat][None, :] for cat in all_cats}
        det_void_ip = np.array(
            [has_ip and float(np.where(ip_ok, ip, 0.0).sum()) < IP_MINIMUM]
        )
        det_total = np.zeros((1, n))
        for cat in all_cats:
            if cat in ("era", "whip"):
                det_total += _points(det_vals[cat], cat, void_mask=det_void_ip)
            elif cat == "avg":
                det_total += _points(det_vals[cat], cat, voided=void_avg)
            else:
                det_total += _points(det_vals[cat], cat)
        det_order = np.argsort(-det_total[0], kind="stable")
        det_rank = np.empty(n, dtype=int)
        det_rank[det_order] = np.arange(1, n + 1)

    # ── Factor exposure report ────────────────────────────────────────────
    # Each team's net sensitivity to a +1 SD league-offense shock, in
    # expected roto points. Positive = hitting-tilted (gains when offense
    # surges); negative = pitching-tilted. The naive probe (rescore the
    # deterministic table at f = +/-sigma_f, half the difference) is too
    # coarse: roto points move in discrete rank flips, and at mid-season
    # sigma a 1 SD shock often crosses no flip threshold, reporting a
    # degenerate all-zero table. So the probe is generalized: score the
    # deterministic table on an evenly spaced quantile grid of f and take
    # the least-squares slope of points on f, scaled to +1 SD. This equals
    # the half-difference when the response is locally linear and correctly
    # averages the staircase when it is not; being deterministic, it carries
    # no Monte Carlo error.
    exp_void_ip = np.array(
        [bool(has_ip and float(np.where(ip_ok, ip, 0.0).sum()) < IP_MINIMUM)]
    )

    def _det_total_shifted(add: dict) -> np.ndarray:
        """Deterministic total points with additive per-component shifts
        (values are scalars or (n_teams,) arrays; missing keys shift 0)."""
        dv: dict[str, np.ndarray] = {}
        for c in _SIM_COUNT_CATS:
            dv[c] = (means[c] + add.get(c, 0.0))[None, :]
        h_s  = np.where(h_ok,  h,  0.0) + add.get("h", 0.0)
        er_s = np.where(er_ok, er, 0.0) + add.get("er", 0.0)
        wn_s = np.where(wn_ok, whipnum, 0.0) + add.get("whipnum", 0.0)
        dv["avg"]  = np.where(h_ok,  h_s / np.where(h_ok, ab, 1.0),
                              means["avg"])[None, :]
        dv["era"]  = np.where(er_ok, 9.0 * er_s / np.where(ip_ok, ip, 1e-9),
                              means["era"])[None, :]
        dv["whip"] = np.where(wn_ok, wn_s / np.where(ip_ok, ip, 1e-9),
                              means["whip"])[None, :]
        tot = np.zeros((1, n))
        for cat in all_cats:
            if cat in ("era", "whip"):
                tot += _points(dv[cat], cat, void_mask=exp_void_ip)
            elif cat == "avg":
                tot += _points(dv[cat], cat, voided=void_avg)
            else:
                tot += _points(dv[cat], cat)
        return tot[0]

    def _det_total_at(s: float) -> np.ndarray:
        return _det_total_shifted({
            c: ros_share[c] * _SIM_FACTOR_BETAS.get(c, 0.0) * s
            for c in list(_SIM_COUNT_CATS) + ["h", "er", "whipnum"]
        })

    from scipy.stats import norm as _norm
    _EXPOSURE_GRID_K = 33
    f_grid = sigma_f * _norm.ppf((np.arange(_EXPOSURE_GRID_K) + 0.5)
                                 / _EXPOSURE_GRID_K)
    pts_grid = np.stack([_det_total_at(g) for g in f_grid])   # (K, n_teams)
    slope = (f_grid[:, None] * pts_grid).sum(axis=0) / float((f_grid ** 2).sum())
    exposure_pts = slope * sigma_f            # expected pts per +1 SD shock
    exposure = sorted(
        ({"team": t, "offense_beta_pts": round(float(x), 2) + 0.0}
         for t, x in zip(teams, exposure_pts)),
        key=lambda d: -d["offense_beta_pts"],
    )

    # ── Bench-effect report ───────────────────────────────────────────────
    # Each team's expected roto-point swing from its bench quality: the
    # deterministic table rescored along the bench mean-shift direction
    # (means + s * shift for s on an even grid, least-squares slope scaled
    # to s = 1, the actual shift). Same staircase-averaging trick as the
    # factor-exposure report; deterministic, so no Monte Carlo error.
    bench_effect_pts = np.zeros(n)
    if use_bench and any(np.any(v != 0.0) for v in bench_shift.values()):
        _BENCH_GRID_K = 21
        s_grid = np.linspace(-1.0, 1.0, _BENCH_GRID_K)
        pts_grid = np.stack([
            _det_total_shifted({c: v * s for c, v in bench_shift.items()})
            for s in s_grid
        ])                                        # (K, n_teams)
        bench_effect_pts = ((s_grid[:, None] * pts_grid).sum(axis=0)
                            / float((s_grid ** 2).sum()))
    bench_effect = sorted(
        ({"team": t, "bench_pts_effect": round(float(x), 2) + 0.0}
         for t, x in zip(teams, bench_effect_pts)),
        key=lambda d: -d["bench_pts_effect"],
    )
    bench_meta = {
        "enabled":       use_bench,
        "requested":     bool(bench_aware),
        "module_switch": _SIM_BENCH_AWARE_ENABLED,
        "mode":          "bench_aware" if use_bench else "uniform_replacement",
        "cap_frac":      _BENCH_SHIFT_CAP_FRAC,
        "n_teams_with_bench_rates": n_bench_teams,
        "cap_events":    cap_events,
        # Expected mean shift per team per component, raw category units
        # (h/er/whipnum are the AVG/ERA/WHIP numerators).
        "shift": {t: {c: round(float(v[i]), 3) for c, v in bench_shift.items()
                      if abs(float(v[i])) > 5e-4}
                  for i, t in enumerate(teams)} if use_bench else {},
        "effect": bench_effect,
    }

    # Reported band = simulated band stretched by SIM_BAND_INFLATION around
    # the simulated mean (2026 errors ran about 2.2x the simulated spread).
    k_band = SIM_BAND_INFLATION if band_inflation is None else float(band_inflation)
    exp_raw = total.mean(axis=0)
    p10_raw = np.percentile(total, 10, axis=0)
    p90_raw = np.percentile(total, 90, axis=0)
    summary = pd.DataFrame({
        "team":      teams,
        "det_rank":  det_rank,
        "exp_pts":   exp_raw.round(1),
        "p10_pts":   (exp_raw - k_band * (exp_raw - p10_raw)).round(1),
        "p90_pts":   (exp_raw + k_band * (p90_raw - exp_raw)).round(1),
        "p10_pts_raw": p10_raw.round(1),
        "p90_pts_raw": p90_raw.round(1),
        "p_first":   (ranks == 1).mean(axis=0).round(4),
        "p_top3":    (ranks <= 3).mean(axis=0).round(4),
        "p_bottom3": (ranks >= n - 2).mean(axis=0).round(4),
        "mean_rank": ranks.mean(axis=0).round(2),
    }).sort_values("det_rank").reset_index(drop=True)

    metadata = {
        "n_draws":            n_draws,
        "seed":               seed,
        "noise_source":       noise_source,
        "n_teams":            n,
        "players_with_xsys":  n_xsys_players,
        "players_total":      n_disp_players,
        "p_void_era_whip":    round(float(void_ip_mask.mean()), 4),
        "p_void_avg":         1.0 if void_avg else 0.0,
        "injury_model":       inj_meta,
        "factor_noise": {
            "enabled":         factor_on,
            "requested":       bool(factor_noise),
            "sigma_f":         round(float(sigma_f), 4),
            "base_sigma":      _SIM_FACTOR_BASE_SIGMA,
            "sigma_floor":     _SIM_FACTOR_SIGMA_FLOOR,
            "season_fraction": round(float(season_frac), 4),
            "betas":           dict(_SIM_FACTOR_BETAS),
            "exposure":        exposure,
        },
        "bench_backfill":     bench_meta,
        "band_inflation":     k_band,
        "elapsed_seconds":    round(_time.perf_counter() - t0, 3),
    }
    if return_draws:
        metadata["category_draws"] = vals
        metadata["total_points_draws"] = total
        metadata["rank_draws"] = ranks

    return summary, metadata


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Input guards: roster coverage, input dates, ROS bias, current standings
# ---------------------------------------------------------------------------

def validate_team_lines(team_stats: dict[str, dict],
                        rosters: dict[str, list[str]],
                        min_matched: int = MIN_MATCHED_PLAYERS,
                        check_empty: bool = True) -> dict[str, int]:
    """
    Raise ForecastInputError when any team's line cannot be trusted.

    A team fails when it is missing from `team_stats`, has fewer than
    `min_matched` roster players matched to a projection row, or (with
    `check_empty`) has zero projected AB or IP. Returns {team: n_matched}
    for the metadata when everything passes.
    """
    problems: list[str] = []
    counts: dict[str, int] = {}
    for team, players in rosters.items():
        line = team_stats.get(team)
        if line is None:
            problems.append(f"{team}: no stat line built")
            continue
        n = line.get("_n_matched")
        n = int(n) if n is not None else len(players)
        counts[team] = n
        if n < min_matched:
            problems.append(f"{team}: {n} of {len(players)} roster players matched "
                            f"(minimum {min_matched})")
        if check_empty:
            ab = float(line.get("_ab", 0.0) or 0.0)
            ip = float(line.get("_ip", 0.0) or 0.0)
            if ab <= 0 or ip <= 0:
                problems.append(f"{team}: empty projected line (AB {ab:.0f}, IP {ip:.0f})")
    if problems:
        raise ForecastInputError(
            "Forecast inputs look broken, refusing to score them: "
            + "; ".join(problems)
            + ". Re-run the roster scrape (Data Refresh) and try again.")
    return counts


def apply_ros_bias_correction(ros_team_stats: dict[str, dict],
                              factors: Optional[dict[str, float]] = None
                              ) -> dict[str, dict]:
    """
    Scale rest-of-season counting stats by the 2026 realized/projected ratios
    (ROS_BIAS_CORRECTION). Use on ROS-only lines, before they are combined
    with banked actuals, so banked stats are never touched.

    The category total, its simulation variance (scaled by factor squared)
    and the per-player injury-layer components move together, so the
    Monte Carlo sees a consistent line. Returns a new dict.
    """
    factors = dict(ROS_BIAS_CORRECTION if factors is None else factors)
    out: dict[str, dict] = {}
    for team, line in ros_team_stats.items():
        new = dict(line)
        for cat, f in factors.items():
            if cat in new and isinstance(new[cat], (int, float)):
                new[cat] = round(float(new[cat]) * f, 1)
            vk = f"_var_{cat}"
            if vk in new and isinstance(new[vk], (int, float)):
                new[vk] = round(float(new[vk]) * f * f, 4)
        inj = new.get("_inj_players")
        if isinstance(inj, list):
            new["_inj_players"] = [
                {k: (round(float(v) * factors[k], 3) if k in factors
                     and isinstance(v, (int, float)) else v)
                 for k, v in p.items()}
                for p in inj
            ]
        out[team] = new
    return out


_STANDINGS_TIME_KEYS = ("scraped_at", "captured_at", "generated_at", "as_of", "timestamp")


def standings_scraped_at(year: int) -> tuple[Optional[datetime], str]:
    """
    When the standings file was scraped: (datetime, source).

    Source is the JSON key the time came from, "mtime" when the file carries
    no timestamp (files written before scraped_at was added), or "missing".
    """
    path = HISTORY_DIR / f"standings_{year}.json"
    if not path.exists():
        return None, "missing"
    try:
        doc = json.loads(path.read_text())
    except Exception:
        doc = {}
    for key in _STANDINGS_TIME_KEYS:
        v = doc.get(key) if isinstance(doc, dict) else None
        if v:
            try:
                ts = datetime.fromisoformat(str(v))
                return (ts.replace(tzinfo=None) if ts.tzinfo else ts), key
            except ValueError:
                continue
    try:
        return datetime.fromtimestamp(path.stat().st_mtime), "mtime"
    except OSError:
        return None, "missing"


def steamer_ros_time() -> Optional[datetime]:
    """Modification time of the OLDEST Steamer ROS projection file, or None."""
    files = sorted(PROJECTION_DIR.glob(STEAMER_ROS_GLOB))
    times = []
    for f in files:
        try:
            times.append(f.stat().st_mtime)
        except OSError:
            continue
    return datetime.fromtimestamp(min(times)) if times else None


def _in_season(year: int, day) -> bool:
    from league_config import season_dates
    start, end = season_dates(year)
    return start <= day <= end


def check_input_dates(year: int,
                      standings_time: Optional[datetime],
                      steamer_time: Optional[datetime],
                      now: Optional[datetime] = None) -> dict:
    """
    Compare the standings scrape time and the Steamer ROS file time.

    During the season a warning is added when the two differ by more than
    INPUT_MAX_SKEW_HOURS, when either is older than INPUT_MAX_AGE_HOURS, or
    when either is missing; `ok` is False whenever there is a warning.
    Outside the season (before Opening Day or after the last day) the ages
    are recorded but nothing is flagged.
    """
    now = now or _now()

    def _hours(a: Optional[datetime], b: Optional[datetime]) -> Optional[float]:
        if a is None or b is None:
            return None
        return round(abs((a - b).total_seconds()) / 3600.0, 1)

    st_age = _hours(now, standings_time)
    ros_age = _hours(now, steamer_time)
    skew = _hours(standings_time, steamer_time)
    in_season = _in_season(year, now.date())

    warns: list[str] = []
    if in_season:
        if standings_time is None:
            warns.append("standings scrape time unknown (file missing)")
        elif st_age > INPUT_MAX_AGE_HOURS:
            warns.append(f"standings scrape is {st_age:.0f}h old "
                         f"(limit {INPUT_MAX_AGE_HOURS:.0f}h)")
        if steamer_time is None:
            warns.append("Steamer ROS projection file missing")
        elif ros_age > INPUT_MAX_AGE_HOURS:
            warns.append(f"Steamer ROS file is {ros_age:.0f}h old "
                         f"(limit {INPUT_MAX_AGE_HOURS:.0f}h)")
        if skew is not None and skew > INPUT_MAX_SKEW_HOURS:
            warns.append(f"standings scrape and Steamer ROS file are {skew:.0f}h apart "
                         f"(limit {INPUT_MAX_SKEW_HOURS:.0f}h); banked and projected "
                         "days may overlap or leave a gap")

    return {
        "standings_scraped_at": standings_time.isoformat(timespec="seconds") if standings_time else None,
        "steamer_ros_at":       steamer_time.isoformat(timespec="seconds") if steamer_time else None,
        "standings_age_hours":  st_age,
        "steamer_ros_age_hours": ros_age,
        "skew_hours":           skew,
        "in_season":            in_season,
        "warnings":             warns,
        "ok":                   not warns,
    }


def load_current_standings(year: int) -> dict[str, dict]:
    """Current standings points as {team: {"rank", "points"}} from the saved file."""
    path = HISTORY_DIR / f"standings_{year}.json"
    try:
        doc = json.loads(path.read_text())
    except Exception:
        return {}
    by_team = doc.get("by_team") or {}
    if by_team:
        return {str(t): {"rank": v.get("rank"), "points": v.get("points")}
                for t, v in by_team.items() if isinstance(v, dict)}
    return {str(r["team"]): {"rank": r.get("rank"), "points": r.get("total_pts")}
            for r in doc.get("standings", []) if isinstance(r, dict) and "team" in r}


def standings_band_metadata(current: dict[str, dict],
                            remaining_fraction: float) -> dict:
    """Empirical 80% band around each team's current points (forecast_quality)."""
    from forecast_quality import empirical_band, empirical_band_halfwidth
    hw = empirical_band_halfwidth(remaining_fraction)
    teams = {}
    for team, v in current.items():
        pts = v.get("points")
        if pts is None:
            continue
        lo, hi = empirical_band(float(pts), remaining_fraction)
        teams[team] = {"rank": v.get("rank"), "points": float(pts),
                       "low": lo, "high": hi}
    return {
        "remaining_fraction": round(float(remaining_fraction), 4),
        "half_width": round(hw, 1),
        "coverage": 0.80,
        "source": "2026 empirical fit, RMSE = 17.9 x remaining^0.64",
        "teams": teams,
    }


# ---------------------------------------------------------------------------
# Quality layer: league drift, accuracy grade, stability band, integrity
# ---------------------------------------------------------------------------

def _apply_rival_drift(team_stats: dict[str, dict], year: int,
                       exclude: Optional[str] = None) -> tuple[dict, dict]:
    """
    Move every team except `exclude` forward by the measured league drift.

    A scenario that changes our roster and freezes the other eleven overstates
    the gain in any category the league is still buying. See league_drift.py
    for what is measured and why only significant categories are applied.
    """
    try:
        from league_drift import apply_drift, estimate_drift, weeks_remaining
        drift = estimate_drift(year)
        wks = weeks_remaining(year)
        targets = [t for t in team_stats if t != exclude] if exclude else list(team_stats)
        adjusted, applied = apply_drift(team_stats, wks, teams=targets,
                                        drift=drift, year=year)
        cats = applied.get("applied") or {}
        print(f"[forecast] Rival drift applied over {applied['weeks']} week(s) to "
              f"{applied['n_teams_moved']} team(s): "
              + (", ".join(f"{c.upper()} {v:+g}" for c, v in cats.items()) or "nothing significant"))
        return adjusted, applied
    except Exception as exc:
        warnings.warn(f"[forecast] Rival drift unavailable ({exc}); "
                      "scoring against frozen rosters.", stacklevel=2)
        return team_stats, {"error": str(exc)}


def _quality_metadata(year: int, standings: pd.DataFrame) -> dict:
    """
    Accuracy grade, week-to-week stability band, league drift and an integrity
    check on this run. Never raises: a missing quality layer must not take the
    forecast down with it.
    """
    out: dict = {}
    try:
        from forecast_quality import (check_team_stats, current_grade,
                                      grade_headline, projected_range,
                                      stability_headline, weekly_stability)

        grade = current_grade(year)
        out["accuracy"] = grade
        out["accuracy_headline"] = grade_headline(grade, year)

        stab = weekly_stability(year)
        out["stability"] = stab
        out["stability_headline"] = stability_headline(stab, year)

        # The range a brief should quote for each team, instead of a decimal.
        if stab.get("available") and not standings.empty:
            out["projected_ranges"] = {
                str(r["team"]): projected_range(float(r["total_points"]), stab, year)
                for _, r in standings.iterrows()
            }

        rows = {str(r["team"]): {c: r[c] for c in ALL_CATS if c in r}
                for _, r in standings.iterrows()} if not standings.empty else {}
        out["integrity"] = check_team_stats(rows)
    except Exception as exc:
        out["quality_error"] = str(exc)

    try:
        from league_drift import drift_headline, estimate_drift
        d = estimate_drift(year)
        out["league_drift"] = {c: v for c, v in d.items() if c != "_meta"}
        out["league_drift_meta"] = d.get("_meta", {})
        out["league_drift_headline"] = drift_headline(d, year)
    except Exception as exc:
        out["league_drift_error"] = str(exc)

    return out


def run_season_forecast(
    year: int,
    force_actuals: bool = False,
    injuries: bool = True,
    factor_noise: bool = True,
    bench_aware: bool = True,
    rosters_override: Optional[dict[str, list[str]]] = None,
    rival_drift: bool = False,
    drift_exclude: Optional[str] = None,
    snapshot_note: Optional[str] = None,
    ros_bias_correction: Optional[bool] = None,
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
                             preseason (and after the season ends) when
                             category actuals are missing. From the end of
                             opening week to the last day of the season the
                             fallback is refused and ForecastInputError is
                             raised instead.

    Input guards (2026 audit):
      - Any team with fewer than MIN_MATCHED_PLAYERS matched roster players,
        or (through the last day of the season) zero projected AB or IP,
        raises ForecastInputError rather than scoring a sentinel line.
      - The standings scrape time and the Steamer ROS file time land in
        metadata["input_dates"]; in season a skew over INPUT_MAX_SKEW_HOURS
        or an age over INPUT_MAX_AGE_HOURS adds warnings and sets ok False.
        The season-elapsed fraction is measured at the standings scrape.
      - In ytd+ros mode the ROS share is scaled by ROS_BIAS_CORRECTION
        (switch: ros_bias_correction / ROS_BIAS_CORRECTION_ENABLED).
      - metadata["empirical_band"] carries the current standings and the
        empirical 80% band (forecast_quality.empirical_band), the headline
        the dashboard leads with.

    Args (beyond the noise switches):
        rosters_override: use these rosters instead of the saved ones. This is
            how a scenario ("what if we added X and dropped Y") is scored
            without duplicating the pipeline.
        rival_drift: move the other teams' rest-of-season lines forward by the
            measured league drift (see league_drift.py), so a scenario is not
            scored against eleven frozen rosters. Off for the plain forecast,
            which reports the drift as a diagnostic instead of applying it.
        drift_exclude: the team whose roster change is already explicit; drift
            is applied to everyone else. Ignored unless rival_drift is on.
        ros_bias_correction: None uses ROS_BIAS_CORRECTION_ENABLED; True or
            False forces the rest-of-season bias correction on or off.
        snapshot_note: when set, the run is saved to data/forecast_snapshots/
            before returning, and metadata["snapshot"] carries the path. Any
            forecast quoted in a brief should pass this.

    Returns:
        (standings_df, metadata_dict)
        standings_df: one row per team, sorted by projected rank
        metadata_dict: data freshness, unmatched counts, mode, accuracy grade,
            week-to-week stability band, league drift, integrity check.
    """
    import sys
    if str(_ME_DIR) not in sys.path:
        sys.path.insert(0, str(_ME_DIR))

    from sgp_engine import load_or_compute_denominators

    rosters = rosters_override if rosters_override is not None else load_fantasy_rosters(year)
    if not rosters:
        return pd.DataFrame(), {"error": "No roster file found."}

    print(f"[forecast] Loaded {len(rosters)} team rosters ({sum(len(v) for v in rosters.values())} total players)")

    mode        = "full_season_blend"
    _drift_applied: dict = {}
    team_stats  = None
    batting_df  = pd.DataFrame()
    pitching_df = pd.DataFrame()
    roster_hints = load_roster_hints(year)
    unmatched: list[tuple[str, str, str]] = []
    use_bias = (ROS_BIAS_CORRECTION_ENABLED if ros_bias_correction is None
                else bool(ros_bias_correction))
    bias_applied: dict = {}

    # --- Input dates: season elapsed is measured at the standings scrape ---
    now = _now()
    st_time, st_source = standings_scraped_at(year)
    input_dates = check_input_dates(year, st_time, steamer_ros_time(), now=now)
    input_dates["standings_time_source"] = st_source
    as_of = st_time.date() if st_time is not None else now.date()
    frac = _season_elapsed_fraction(year, as_of)
    for w in input_dates["warnings"]:
        warnings.warn(f"[forecast] INPUT DATES: {w}", stacklevel=2)

    # In season (after opening week) the legacy blend is no longer a safe
    # stand-in: it ignores banked category totals, so a silent switch to it
    # produced a different and worse forecast without anyone noticing.
    from league_config import season_dates
    _start, _end = season_dates(year)
    today = now.date()
    fallback_allowed = not ((today - _start).days >= OPENING_WEEK_DAYS and today <= _end)
    check_empty = today <= _end   # an exhausted ROS file after the season is expected

    # --- Preferred mode: rebase on actual team category totals -------------
    actual_cats = load_actual_team_categories(year)
    if not actual_cats and not fallback_allowed:
        raise ForecastInputError(
            f"No category actuals in standings_{year}.json; the in-season forecast "
            "needs them (refusing to fall back to the full-season blend). "
            "Re-run the standings scrape.")
    if actual_cats:
        try:
            from projections import _true_ros_batting, _true_ros_pitching
            print("[forecast] Actual category standings found; building ROS projections...")
            batting_df  = _true_ros_batting()
            pitching_df = _true_ros_pitching()
            print("[forecast] Aggregating active-roster ROS stat lines...")
            # ROS lines: the whole line is at risk (comp share 1.0) over the
            # remaining-season window.
            unmatched.clear()
            ros_team = build_team_stat_lines(
                rosters, batting_df, pitching_df,
                include_injuries=injuries,
                injury_window_fraction=max(1.0 - frac, 0.02),
                injury_comp_share=1.0,
                roster_hints=roster_hints,
                unmatched_out=unmatched,
            )
            validate_team_lines(ros_team, rosters, check_empty=check_empty)
            if use_bias:
                ros_team = apply_ros_bias_correction(ros_team)
                bias_applied = dict(ROS_BIAS_CORRECTION)
            if rival_drift:
                ros_team, _drift_applied = _apply_rival_drift(
                    ros_team, year, exclude=drift_exclude)
            combined = combine_actual_and_ros(actual_cats, ros_team, frac)
            if combined is not None:
                team_stats = combined
                mode = "ytd+ros"
            elif not fallback_allowed:
                raise ForecastInputError(
                    "A roster team name did not match the category standings; "
                    "refusing to fall back to the full-season blend in season. "
                    "Check the team names in the roster scrape and standings file.")
            else:
                print("[forecast] Could not match all teams to actual standings; "
                      "falling back to full-season blend.")
                bias_applied = {}
        except ForecastInputError:
            raise
        except Exception as exc:
            if not fallback_allowed:
                raise ForecastInputError(
                    f"In-season YTD+ROS rebase failed ({exc}); refusing to fall "
                    "back to the full-season blend.") from exc
            warnings.warn(f"[forecast] YTD+ROS rebase failed ({exc}); "
                          "falling back to full-season blend.", stacklevel=2)
            bias_applied = {}

    # --- Fallback mode: per-player full-season blend (preseason) ------------
    if team_stats is None:
        from projections import get_season_blended_batting, get_season_blended_pitching
        print("[forecast] Building projected season batting stats...")
        batting_df  = get_season_blended_batting(year=year,  force_actuals=force_actuals)
        print("[forecast] Building projected season pitching stats...")
        pitching_df = get_season_blended_pitching(year=year, force_actuals=force_actuals)
        print("[forecast] Aggregating team stat lines...")
        # Full-season lines: only the remaining-season share of each player's
        # stats is exposed to a new injury, so comp share = window fraction.
        _remaining = max(1.0 - _season_elapsed_fraction(year), 0.02)
        unmatched.clear()
        team_stats  = build_team_stat_lines(
            rosters, batting_df, pitching_df,
            include_injuries=injuries,
            injury_window_fraction=_remaining,
            injury_comp_share=_remaining,
            roster_hints=roster_hints,
            unmatched_out=unmatched,
        )
        validate_team_lines(team_stats, rosters, check_empty=check_empty)
        if rival_drift:
            team_stats, _drift_applied = _apply_rival_drift(
                team_stats, year, exclude=drift_exclude)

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
        # (fantasy_team, player_name, side_hint) triples for roster players
        # with no projection row; their stats are missing from team totals.
        "unmatched_players": list(unmatched),
        "batting_source":  str(batting_df["_source"].iloc[0]) if (not batting_df.empty and "_source" in batting_df.columns) else "pre-season projections",
        "standings_file_age_hours":       _age_hours(HISTORY_DIR / f"standings_{year}.json"),
        "actuals_batting_age_hours":      _age_hours(DATA_DIR / "actuals" / f"batting_{year}.csv"),
        "actuals_pitching_age_hours":     _age_hours(DATA_DIR / "actuals" / f"pitching_{year}.csv"),
    }
    if mode == "ytd+ros":
        # Measured at the standings scrape date, the moment the banked
        # totals describe, not at the moment the forecast happens to run.
        metadata["season_elapsed_fraction"] = round(frac, 3)
    metadata["as_of"] = as_of.isoformat()
    metadata["input_dates"] = input_dates
    metadata["roster_counts"] = {
        t: {"rostered": len(rosters.get(t, [])),
            "matched": (team_stats.get(t) or {}).get("_n_matched")}
        for t in rosters
    }
    metadata["ros_bias_correction"] = {
        "enabled": bool(bias_applied), "factors": bias_applied,
    }
    # Standings first: the current points and an honest empirical band are
    # the headline; the model forecast is the secondary column.
    try:
        current = load_current_standings(year)
        if current:
            metadata["current_standings"] = current
            metadata["empirical_band"] = standings_band_metadata(
                current, 1.0 - _season_elapsed_fraction(year, as_of))
    except Exception as exc:
        metadata["empirical_band_error"] = str(exc)

    # AYRL qualifying minimums (Midgets' Rule / REHAB Rule) status
    metadata["minimums"] = check_qualifying_minimums(team_stats)

    # Monte Carlo uncertainty on the deterministic table. The deterministic
    # standings above are unchanged; the simulation summary rides along in
    # metadata["simulation"] (with its own n_draws/seed/noise_source keys).
    try:
        sim_table, sim_meta = simulate_forecast_standings(
            team_stats, n_draws=1000, seed=42, deterministic=standings,
            injuries=injuries, factor_noise=factor_noise,
            bench_aware=bench_aware,
        )
        sim_meta["table"] = sim_table
        metadata["simulation"] = sim_meta
        _inj = sim_meta.get("injury_model") or {}
        _fac = sim_meta.get("factor_noise") or {}
        _ben = sim_meta.get("bench_backfill") or {}
        print(f"[forecast] Simulated {sim_meta['n_draws']} seasons in "
              f"{sim_meta['elapsed_seconds']}s (noise: {sim_meta['noise_source']}, "
              f"injuries: {'on' if _inj.get('enabled') else 'off'}"
              + (f", avg p_event {_inj.get('avg_p_event')}" if _inj.get("enabled") else "")
              + f", offense factor: "
              + (f"on, sigma {_fac.get('sigma_f')}" if _fac.get("enabled") else "off")
              + f", bench backfill: {_ben.get('mode', 'uniform_replacement')}"
              + ")")
    except Exception as exc:
        warnings.warn(f"[forecast] Standings simulation failed: {exc}", stacklevel=2)
        metadata["simulation"] = {"error": str(exc)}

    # Fix 1/2/3: what the league is doing, how accurate we have been, and how
    # wide the band around a projected finish really is.
    metadata["scenario"] = {
        "rosters_overridden": rosters_override is not None,
        "rival_drift": bool(rival_drift),
        "drift_exclude": drift_exclude,
        "drift_applied": _drift_applied,
    }
    metadata.update(_quality_metadata(year, standings))

    integ = metadata.get("integrity") or {}
    if integ and not integ.get("ok"):
        warnings.warn(
            "[forecast] INTEGRITY: corrupt team line(s) in this run: "
            + ", ".join(integ.get("corrupt_teams", []))
            + ". Category ranks for every other team are distorted; do not "
              "quote this run.", stacklevel=2)

    if metadata.get("accuracy_headline"):
        print("[forecast] " + metadata["accuracy_headline"])
    if metadata.get("stability_headline"):
        print("[forecast] " + metadata["stability_headline"])
    if metadata.get("league_drift_headline"):
        print("[forecast] " + metadata["league_drift_headline"])

    # Fix 4: anything quoted in a brief leaves a reproducible record behind.
    if snapshot_note is not None:
        try:
            from forecast_snapshot import snapshot_from_run
            path = snapshot_from_run(year, standings, metadata, note=snapshot_note,
                                     rosters=rosters)
            metadata["snapshot"] = str(path)
            print(f"[forecast] Snapshot saved: {path}")
        except Exception as exc:
            warnings.warn(f"[forecast] Snapshot failed: {exc}", stacklevel=2)
            metadata["snapshot_error"] = str(exc)

    return standings, metadata


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    year = current_year()
    force = False
    injuries = True
    factor = True
    bench = True
    for arg in sys.argv[1:]:
        if arg == "--refresh":
            force = True
        elif arg == "--no-injuries":
            injuries = False
        elif arg == "--no-factor":
            factor = False
        elif arg == "--no-bench":
            bench = False
        elif arg.isdigit():
            year = int(arg)

    standings, meta = run_season_forecast(year=year, force_actuals=force,
                                          injuries=injuries,
                                          factor_noise=factor,
                                          bench_aware=bench)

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

    sim = meta.get("simulation") or {}
    sim_table = sim.get("table")
    if sim_table is not None and not sim_table.empty:
        print()
        print(f"Simulation ({sim.get('n_draws')} draws, seed {sim.get('seed')}, "
              f"noise: {sim.get('noise_source')}, {sim.get('elapsed_seconds')}s):")
        print(sim_table.to_string(index=False))

    _ben = sim.get("bench_backfill") or {}
    if _ben.get("enabled"):
        print()
        print(f"Bench backfill effect (mode: {_ben.get('mode')}, "
              f"cap {int(_ben.get('cap_frac', 0) * 100)}% of category total, "
              f"{len(_ben.get('cap_events') or [])} cap events):")
        for row in _ben.get("effect") or []:
            print(f"  {row['team']:<24} {row['bench_pts_effect']:+.2f} pts")
