"""
data_fetcher.py — On-demand data refresh for Trade Winds Move Evaluator.

Handles four data sources:
  1. Fangraphs projections   — manual CSV import (no automated scrape; ToS)
  2. Baseball Savant/Statcast — pybaseball, free API
  3. MLB Stats API            — IL history + roster transactions, free
  4. NFBC ADP                 — lightweight HTML scrape, private use only

All data is cached locally under data/ as CSV or JSON files.
Call refresh_all() to update everything on-demand, or call individual
fetch_* functions for targeted refreshes.
"""

from __future__ import annotations

import json
import os
import time
import warnings
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd
import requests
from league_config import current_year

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BASE_DIR     = Path(__file__).parent
DATA_DIR     = BASE_DIR / "data"
PROJ_DIR     = DATA_DIR / "projections"
STATCAST_DIR = DATA_DIR / "statcast"
IL_DIR       = DATA_DIR / "il_history"
NFBC_DIR     = DATA_DIR / "nfbc_adp"
ACTUALS_DIR  = DATA_DIR / "actuals"       # real-world season stat lines (Fangraphs via pybaseball)

for _d in (PROJ_DIR, STATCAST_DIR, IL_DIR, NFBC_DIR, ACTUALS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# 1. Fangraphs projections — manual import
# ---------------------------------------------------------------------------
# These CSVs come from your Fangraphs membership ($80/yr).
# Download them from fangraphs.com/projections and drop them here.
# Expected filenames (case-insensitive):
#   projections/atc_batting.csv     projections/atc_pitching.csv
#   projections/steamer_batting.csv projections/steamer_pitching.csv
#   projections/zips_batting.csv    projections/zips_pitching.csv
#   projections/depthcharts_batting.csv   (for projected PA)
#   projections/depthcharts_pitching.csv  (for projected IP)

PROJ_FILES = {
    "atc":         ("atc_batting.csv",          "atc_pitching.csv"),
    "steamer":     ("steamer_batting.csv",       "steamer_pitching.csv"),
    "zips":        ("zips_batting.csv",          "zips_pitching.csv"),
    "depthcharts": ("depthcharts_batting.csv",   "depthcharts_pitching.csv"),
}

# ROS projection files (Steamer ROS, ZiPS+DC, Depth Charts ROS)
# ATC does not publish ROS projections, so we use a three-system blend instead.
ROS_PROJ_FILES = {
    "steamer_ros":     ("steamer_ros_batting.csv",      "steamer_ros_pitching.csv"),
    "zipsdc_ros":      ("zipsdc_ros_batting.csv",       "zipsdc_ros_pitching.csv"),
    "depthcharts_ros": ("depthcharts_ros_batting.csv",  "depthcharts_ros_pitching.csv"),
}


def load_projection_csv(system: str, side: str) -> pd.DataFrame:
    """
    Load a Fangraphs projection CSV.

    Args:
        system: one of 'atc', 'steamer', 'zips', 'depthcharts'
        side:   'batting' or 'pitching'

    Returns:
        DataFrame, or empty DataFrame with a warning if file not found.
    """
    idx = 0 if side == "batting" else 1
    filename = PROJ_FILES[system][idx]
    path = PROJ_DIR / filename

    if not path.exists():
        warnings.warn(
            f"Projection file not found: {path}\n"
            f"Download from fangraphs.com/projections (members only) and "
            f"save as data/projections/{filename}",
            stacklevel=2,
        )
        return pd.DataFrame()

    df = pd.read_csv(path)
    df["_source"] = system
    df["_side"]   = side
    return df


def load_ros_projection_csv(system: str, side: str) -> pd.DataFrame:
    """
    Load a Fangraphs ROS projection CSV.

    Args:
        system: one of 'steamer_ros', 'zipsdc_ros', 'depthcharts_ros'
        side:   'batting' or 'pitching'

    Returns:
        DataFrame, or empty DataFrame with a warning if file not found.
    """
    if system not in ROS_PROJ_FILES:
        warnings.warn(
            f"Unknown ROS system '{system}'. Expected one of: {list(ROS_PROJ_FILES)}",
            stacklevel=2,
        )
        return pd.DataFrame()

    idx = 0 if side == "batting" else 1
    filename = ROS_PROJ_FILES[system][idx]
    path = PROJ_DIR / filename

    if not path.exists():
        warnings.warn(
            f"ROS projection file not found: {path}\n"
            "Use 'Import ROS from Fangraphs' in the Data Refresh tab.",
            stacklevel=2,
        )
        return pd.DataFrame()

    df = pd.read_csv(path)
    df["_source"] = system
    df["_side"]   = side
    return df


def list_missing_projections() -> list[str]:
    """Return a list of full-season projection files that have not yet been imported."""
    missing = []
    for system, (bat_file, pit_file) in PROJ_FILES.items():
        for f in (bat_file, pit_file):
            if not (PROJ_DIR / f).exists():
                missing.append(f)
    return missing


def list_missing_ros_projections() -> list[str]:
    """Return a list of ROS projection files that have not yet been imported."""
    missing = []
    for system, (bat_file, pit_file) in ROS_PROJ_FILES.items():
        for f in (bat_file, pit_file):
            if not (PROJ_DIR / f).exists():
                missing.append(f)
    return missing


# ---------------------------------------------------------------------------
# 2. Baseball Savant / Statcast via pybaseball
# ---------------------------------------------------------------------------

def fetch_statcast_season(
    year: int = current_year(),
    force: bool = False,
) -> pd.DataFrame:
    """
    Pull season-level Statcast batting leaderboard for sprint speed, barrel%,
    xBA, xSLG, and batting order position.

    Results are cached at data/statcast/statcast_{year}.csv.
    Set force=True to re-download even if the cache exists.

    pybaseball pulls from Baseball Savant (free, no auth required).
    """
    cache_path = STATCAST_DIR / f"statcast_{year}.csv"

    if cache_path.exists() and not force:
        print(f"[statcast] Loading cached data: {cache_path}")
        return pd.read_csv(cache_path)

    try:
        import pybaseball
        pybaseball.cache.enable()
    except ImportError:
        raise ImportError(
            "pybaseball is not installed. Run: pip install pybaseball"
        )

    print(f"[statcast] Fetching {year} batting leaderboard from Baseball Savant...")

    # Statcast batting leaderboard: min 10 batted ball events (BBE) to capture part-time players
    df = pybaseball.statcast_batter_exitvelo_barrels(year, minBBE=10)

    # Also pull sprint speed (separate endpoint)
    try:
        sprint = pybaseball.statcast_sprint_speed(year, min_opp=5)
        sprint = sprint[["player_id", "sprint_speed"]].rename(
            columns={"player_id": "batter"}
        )
        df = df.merge(sprint, on="batter", how="left")
    except Exception as e:
        warnings.warn(f"[statcast] Sprint speed fetch failed: {e}", stacklevel=2)

    df["_year"] = year
    df.to_csv(cache_path, index=False)
    print(f"[statcast] Saved {len(df)} rows to {cache_path}")
    return df


def fetch_batting_order_history(
    year: int = current_year(),
    force: bool = False,
) -> pd.DataFrame:
    """
    Pull batting order frequency by player from Baseball Savant.

    Computes each player's average batting order position and how often
    they bat in each slot (vs LHP / vs RHP) using Statcast pitch data.

    This is the most accurate source for historical lineup slot data.
    Results cached at data/statcast/batting_order_{year}.csv.

    Note: pulls the full season in quarterly chunks to stay under pybaseball's
    25k-row limit per call. Takes 1-3 minutes on first run.
    """
    cache_path = STATCAST_DIR / f"batting_order_{year}.csv"

    if cache_path.exists() and not force:
        print(f"[batting_order] Loading cached data: {cache_path}")
        return pd.read_csv(cache_path)

    try:
        import pybaseball
        pybaseball.cache.enable()
    except ImportError:
        raise ImportError(
            "pybaseball is not installed. Run: pip install pybaseball"
        )

    # Pull in quarterly chunks to stay under row limits
    # Four chunks spanning the regular season (from league_config), padded a
    # few days each side so opening series and the last weekend are kept.
    from datetime import timedelta as _td
    from league_config import season_dates
    _start, _end = season_dates(year)
    _start, _end = _start - _td(days=7), _end + _td(days=4)
    _step = (_end - _start) / 4
    _edges = [_start + _step * i for i in range(4)] + [_end]
    chunks = [(_edges[i].strftime("%Y-%m-%d"), _edges[i + 1].strftime("%Y-%m-%d"))
              for i in range(4)]

    frames = []
    for start, end in chunks:
        print(f"[batting_order] Pulling {start} to {end}...")
        try:
            chunk = pybaseball.statcast(start_dt=start, end_dt=end)
            if chunk is not None and not chunk.empty:
                frames.append(
                    chunk[["batter", "bat_score", "bat_order",
                           "p_throws", "game_date"]].dropna(subset=["bat_order"])
                )
            time.sleep(2)  # be polite to Baseball Savant
        except Exception as e:
            warnings.warn(
                f"[batting_order] Chunk {start}-{end} failed: {e}",
                stacklevel=2,
            )

    if not frames:
        return pd.DataFrame()

    raw = pd.concat(frames, ignore_index=True)

    # Aggregate to player-level averages
    summary = (
        raw.groupby("batter")
        .agg(
            avg_bat_order=("bat_order", "mean"),
            games_batting=("game_date", "nunique"),
            pct_vs_lhp=("p_throws", lambda x: (x == "L").mean()),
        )
        .reset_index()
    )

    summary["_year"] = year
    summary.to_csv(cache_path, index=False)
    print(f"[batting_order] Saved {len(summary)} players to {cache_path}")
    return summary


# ---------------------------------------------------------------------------
# 3. MLB Stats API — IL history + roster transactions
# ---------------------------------------------------------------------------

_MLB_API_BASE = "https://statsapi.mlb.com/api/v1"
_TRANSACTION_TYPE_IL = {"DL", "IL", "Placed"}   # strings that indicate IL moves


def fetch_il_history(
    year: int = current_year(),
    force: bool = False,
) -> pd.DataFrame:
    """
    Pull IL placement and activation transactions from the MLB Stats API.

    Results cached at data/il_history/il_{year}.csv.
    Free endpoint, no authentication required.
    """
    cache_path = IL_DIR / f"il_{year}.csv"

    if cache_path.exists() and not force:
        print(f"[il_history] Loading cached data: {cache_path}")
        return pd.read_csv(cache_path)

    print(f"[il_history] Fetching {year} IL transactions from MLB Stats API...")

    # Fetch all transactions for the season
    start_date = f"{year}-03-01"
    end_date   = f"{year}-11-30"
    url = (
        f"{_MLB_API_BASE}/transactions"
        f"?sportId=1&startDate={start_date}&endDate={end_date}&limit=5000"
    )

    try:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        warnings.warn(
            f"[il_history] MLB Stats API request failed: {e}",
            stacklevel=2,
        )
        return pd.DataFrame()

    transactions = data.get("transactions", [])
    rows = []
    for tx in transactions:
        tx_type = tx.get("typeDesc", "") or tx.get("type", {}).get("description", "")
        player  = tx.get("person", {})
        date_str = tx.get("date", "")
        description = tx.get("description", "")

        rows.append({
            "player_id":   player.get("id"),
            "player_name": player.get("fullName"),
            "date":        date_str,
            "type":        tx_type,
            "description": description,
            "team":        tx.get("toTeam", {}).get("abbreviation", ""),
        })

    df = pd.DataFrame(rows)
    df["_year"] = year
    df.to_csv(cache_path, index=False)
    print(f"[il_history] Saved {len(df)} transactions to {cache_path}")
    return df


# Status codes returned by /teams/{id}/roster that indicate the IL.
# D7 / D10 / D15 / D60 are 7/10/15/60-day injury list designations.
# IL15 / IL10 / IL60 / IL7 are alternate spellings; include all variants.
# Restricted, suspended, paternity, and bereavement lists are intentionally
# excluded -- they are not IL but the player is also not active.
_IL_STATUS_CODES = {
    "D7", "D10", "D15", "D60",
    "IL7", "IL10", "IL15", "IL60",
}

# Status codes that mean "rostered but not currently in MLB" -- player is on
# the 40-man but optioned to the minors, restricted, suspended, etc. Used
# only to flag players who are unavailable for fantasy purposes; not stored
# in the IL list itself.
_INACTIVE_NON_IL_CODES = {
    "MIN",   # minor leagues
    "RST",   # restricted list
    "SU",    # suspended
    "BRV",   # bereavement leave
    "PL",    # paternity list
    "DES",   # designated for assignment
}


def fetch_current_il_list(year: int = current_year(), force: bool = False) -> set[str]:
    """
    Fetch the current MLB injured list from the MLB Stats API.

    Returns a set of normalized player names (lowercase, stripped) for players
    currently on the IL. Uses a 4-hour cache to avoid repeated API calls.

    Primary method: scan every MLB team's roster (rosterType=fullRoster) and
    keep any player whose status.code is an IL designation (D7/D10/D15/D60).
    This is authoritative because MLB tags the status directly per player.

    Fallback: scan the recent /transactions feed for "placed on IL" minus
    "activated/reinstated" within a 30-day window. This is less reliable
    because IL placements predating the window are missed (e.g. early-season
    IL trips that have not yet ended), but it captures very recent moves
    that may not have propagated to the team roster endpoint yet.

    Free endpoint, no authentication required.
    """
    import time
    from projections import _normalize_input_name

    cache_path = IL_DIR / f"current_il_{year}.json"

    # Check cache TTL (4 hours)
    if not force and cache_path.exists():
        age_hours = (time.time() - cache_path.stat().st_mtime) / 3600
        if age_hours < 4.0:
            try:
                with open(cache_path) as f:
                    names = json.load(f)
                return set(names)
            except Exception:
                pass

    print("[current_il] Fetching current IL from MLB Stats API...")

    il_names: set[str] = set()

    # ---- Primary: per-team roster scan (status codes are authoritative) ----
    try:
        teams_resp = requests.get(
            f"{_MLB_API_BASE}/teams",
            params={"sportId": 1, "activeStatus": "Y"},
            timeout=30,
        )
        teams_resp.raise_for_status()
        team_ids = [t.get("id") for t in teams_resp.json().get("teams", []) if t.get("id")]

        for tid in team_ids:
            try:
                r = requests.get(
                    f"{_MLB_API_BASE}/teams/{tid}/roster",
                    params={"rosterType": "fullRoster"},
                    timeout=20,
                )
                if r.status_code != 200:
                    continue
                for entry in r.json().get("roster", []):
                    status = entry.get("status", {}) or {}
                    code = status.get("code", "")
                    if code in _IL_STATUS_CODES:
                        full = entry.get("person", {}).get("fullName", "")
                        norm = _normalize_input_name(full)
                        if norm:
                            il_names.add(norm)
            except Exception:
                continue
        print(f"[current_il]   roster-scan found {len(il_names)} IL players across {len(team_ids)} teams")
    except Exception as e:
        warnings.warn(f"[current_il] Team-roster scan failed: {e}")

    # ---- Fallback / supplement: recent transaction feed (catches very ----
    # recent moves not yet reflected in roster data)
    try:
        from datetime import datetime, timedelta
        end = datetime.now().strftime("%Y-%m-%d")
        start = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
        resp = requests.get(
            f"{_MLB_API_BASE}/transactions",
            params={
                "sportId": 1,
                "startDate": start,
                "endDate": end,
                "limit": 5000,
            },
            timeout=30,
        )
        if resp.status_code == 200:
            placed: set[str] = set()
            activated: set[str] = set()
            for tx in resp.json().get("transactions", []):
                desc = (tx.get("description", "") or "").lower()
                person = tx.get("person", {})
                name = _normalize_input_name(person.get("fullName", ""))
                if not name:
                    continue
                if "placed" in desc and ("injured list" in desc or "disabled list" in desc):
                    placed.add(name)
                elif "activated" in desc or "reinstated" in desc:
                    activated.add(name)
            extra = (placed - activated) - il_names
            if extra:
                print(f"[current_il]   transaction-feed added {len(extra)} recent IL moves")
                il_names |= (placed - activated)
    except Exception as e:
        warnings.warn(f"[current_il] Transaction supplement failed: {e}")

    # Cache result
    IL_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with open(cache_path, "w") as f:
            json.dump(sorted(il_names), f)
        print(f"[current_il] Cached {len(il_names)} IL players to {cache_path}")
    except Exception:
        pass

    return il_names


def compute_il_summary(df_il: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregate raw IL transactions into a per-player summary:
      - Number of IL stints
      - Total days missed (approximate, based on placement/activation pairs)
      - Most recent IL date
      - Most recent IL type from description
    """
    if df_il.empty:
        return pd.DataFrame()

    # Filter to IL placements only
    placements = df_il[
        df_il["type"].str.contains("Placed|IL|DL", case=False, na=False)
    ].copy()

    summary = (
        placements.groupby(["player_id", "player_name"])
        .agg(
            il_stints=("date", "count"),
            most_recent_il=("date", "max"),
        )
        .reset_index()
    )

    return summary


# ---------------------------------------------------------------------------
# 3b. Fangraphs actual season stats via pybaseball
# ---------------------------------------------------------------------------
# These are real-world stats for calibrating projection weights after a season
# and for mid-season "actual YTD + ROS" blending.
# pybaseball.batting_stats(year) / pitching_stats(year) pull from Fangraphs
# leaderboards (free endpoint, no auth). Works for both in-progress and
# completed seasons; in-progress returns stats through yesterday.

_BATTING_ACTUALS_ALIASES = {
    "player_name": ["Name", "name"],
    "player_id":   ["playerid", "PlayerId"],
    "team":        ["Team", "team"],
    "pa":          ["PA", "pa"],
    "ab":          ["AB", "ab"],
    "hr":          ["HR", "hr"],
    "rbi":         ["RBI", "rbi"],
    "r":           ["R", "r"],
    "sb":          ["SB", "sb"],
    "avg":         ["AVG", "avg", "BA"],
    "h":           ["H", "h"],
    "bb":          ["BB", "bb"],
    "so":          ["SO", "K"],
}

_PITCHING_ACTUALS_ALIASES = {
    "player_name": ["Name", "name"],
    "player_id":   ["playerid", "PlayerId"],
    "team":        ["Team", "team"],
    "ip":          ["IP", "ip"],
    "era":         ["ERA", "era"],
    "whip":        ["WHIP", "whip"],
    "w":           ["W", "w"],
    "k":           ["SO", "K"],
    "sv":          ["SV", "sv"],
    "er":          ["ER", "er"],
    "bb":          ["BB", "bb"],
    "g":           ["G", "g"],
    "gs":          ["GS", "gs"],
}


def _normalize_actuals_cols(
    df: pd.DataFrame, aliases: dict[str, list[str]]
) -> pd.DataFrame:
    rename: dict[str, str] = {}
    for canonical, variants in aliases.items():
        for v in variants:
            if v in df.columns and canonical not in df.columns:
                rename[v] = canonical
                break
    return df.rename(columns=rename)


# ---------------------------------------------------------------------------
# Fangraphs leaders API (modern JSON endpoint)
# ---------------------------------------------------------------------------
# pybaseball 2.2.7 scrapes the retired ``leaders-legacy.aspx`` page, which now
# returns HTTP 403. The modern JSON API at /api/leaders/major-league/data is the
# same family of endpoint the projection importer already uses successfully, so
# we fetch YTD actuals there directly and keep pybaseball only as a fallback.

import re as _re

_FG_LEADERS_URL = "https://www.fangraphs.com/api/leaders/major-league/data"
_FG_CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"

# Auto-refresh YTD actuals when the cache is older than this many hours, so the
# season forecast stays current without forcing a slow re-fetch on every view.
ACTUALS_MAX_AGE_HOURS = 18


def _cache_is_fresh(path: Path, max_age_hours: float = ACTUALS_MAX_AGE_HOURS) -> bool:
    """True if the cache file exists and is younger than max_age_hours."""
    if not path.exists():
        return False
    try:
        age_h = (time.time() - path.stat().st_mtime) / 3600.0
        return age_h < max_age_hours
    except OSError:
        return False


def _fg_cookies() -> dict[str, str]:
    """Best-effort Fangraphs member cookie from the shared tool config."""
    try:
        uuid = json.loads(_FG_CONFIG_PATH.read_text()).get("fg_uuid", "")
        if uuid:
            return {"fg_uuid": uuid, "fg_is_member": "true"}
    except Exception:
        pass
    return {}


def _strip_html(val) -> str:
    """FG API wraps Name/Team in <a> tags; return the inner text."""
    if not isinstance(val, str):
        return val
    return _re.sub(r"<[^>]+>", "", val).strip()


def _ip_notation_to_decimal(ip):
    """Convert Fangraphs IP notation (79.1 = 79 1/3, 79.2 = 79 2/3) to true
    decimal innings so summed IP and ER/IP-derived ERA/WHIP are correct."""
    try:
        ip = float(ip)
    except (TypeError, ValueError):
        return ip
    whole = int(ip)
    frac = round(ip - whole, 1)
    if frac == 0.1:
        return round(whole + 1 / 3, 3)
    if frac == 0.2:
        return round(whole + 2 / 3, 3)
    return ip


def fetch_fg_leaders_actuals(stats: str, year: int, qual) -> pd.DataFrame:
    """
    Fetch YTD real-world stat lines from the Fangraphs leaders JSON API.

    Args:
        stats: "bat" or "pit"
        year:  season
        qual:  qualifier (min PA for bat, min IP for pit; 0 = all)

    Returns a DataFrame using Fangraphs' raw column names (Name, Team, PA, HR,
    ...) so it flows through ``_normalize_actuals_cols`` exactly like the old
    pybaseball output. Returns an empty frame on any failure.
    """
    params = {
        "pos": "all", "stats": stats, "lg": "all", "qual": str(qual),
        "season": str(year), "season1": str(year), "month": "0", "team": "0",
        "pageitems": "100000", "pagenum": "1", "ind": "0", "rost": "0",
        "players": "0", "type": "8",
    }
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.fangraphs.com/",
        "Accept": "application/json",
    }
    try:
        sess = requests.Session()
        sess.cookies.update(_fg_cookies())
        resp = sess.get(_FG_LEADERS_URL, params=params, headers=headers, timeout=30)
        resp.raise_for_status()
        payload = resp.json()
    except Exception as exc:
        warnings.warn(f"[actuals] FG leaders API ({stats}) failed: {exc}", stacklevel=2)
        return pd.DataFrame()

    rows = payload.get("data", payload) if isinstance(payload, dict) else payload
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    # Prefer the clean PlayerName field; otherwise strip HTML from Name.
    if "PlayerName" in df.columns:
        df["Name"] = df["PlayerName"]
    elif "Name" in df.columns:
        df["Name"] = df["Name"].map(_strip_html)
    if "Team" in df.columns:
        df["Team"] = df["Team"].map(_strip_html)
    if stats == "pit" and "IP" in df.columns:
        df["IP"] = df["IP"].map(_ip_notation_to_decimal)
    return df


# Qualifier the cache files carried before November 2026, when the fetch
# itself applied the minimum. Files written since then hold every player and
# record `_qual` = 0; the minimum is applied when the file is read.
_LEGACY_ACTUALS_QUAL = {"bat": 50.0, "pit": 10.0}


def _actuals_cache_meta(path: Path, stats: str) -> tuple[float, Optional[datetime]]:
    """(qualifier the cached file was fetched with, when it was fetched).

    Reads the `_qual` and `_fetched_at` columns written by `_fetch_actuals`;
    files without them fall back to the legacy qualifier and the file's
    modification time.
    """
    qual = _LEGACY_ACTUALS_QUAL[stats]
    fetched: Optional[datetime] = None
    try:
        head = pd.read_csv(path, nrows=1)
        if "_qual" in head.columns and len(head):
            qual = float(head["_qual"].iloc[0])
        if "_fetched_at" in head.columns and len(head):
            fetched = datetime.fromisoformat(str(head["_fetched_at"].iloc[0]))
    except Exception:
        pass
    if fetched is None:
        try:
            fetched = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            fetched = None
    return qual, fetched


def actuals_fetched_at(year: int, stats: str) -> Optional[datetime]:
    """When the cached year-to-date file for `stats` ("bat" or "pit") was
    fetched, or None when there is no file. The stats in it run through the
    day before."""
    path = ACTUALS_DIR / f"{'batting' if stats == 'bat' else 'pitching'}_{year}.csv"
    if not path.exists():
        return None
    return _actuals_cache_meta(path, stats)[1]


def _actuals_cache_usable(path: Path, year: int, stats: str, min_qual: float) -> bool:
    """The cache can answer this request: it exists, it covers players down
    to `min_qual`, and it is either recent or final (fetched after the
    season's last day, so nothing more will change)."""
    if not path.exists():
        return False
    qual, fetched = _actuals_cache_meta(path, stats)
    if qual > float(min_qual):
        return False
    if fetched is None:
        return False
    try:
        from league_config import season_dates
        if fetched.date() > season_dates(year)[1]:
            return True
    except Exception:
        pass
    return (datetime.now() - fetched).total_seconds() / 3600.0 < ACTUALS_MAX_AGE_HOURS


def _apply_actuals_min(df: pd.DataFrame, col: str, min_qual: float) -> pd.DataFrame:
    if not min_qual or col not in df.columns:
        return df
    return df[pd.to_numeric(df[col], errors="coerce").fillna(0) >= float(min_qual)]


def _fetch_actuals(stats: str, year: int, min_qual: float, force: bool) -> pd.DataFrame:
    """Shared engine for the batting and pitching year-to-date fetches.

    The download always asks Fangraphs for every player (qualifier 0) and the
    cache keeps them all; `min_qual` is applied to what is returned. Before
    November 2026 the minimum was applied at download, so the move evaluator's
    pace blend never saw a call-up or an April reliever (audit/2026/
    POST_FIX_REVIEW.md).
    """
    side = "batting" if stats == "bat" else "pitching"
    vol_col = "PA" if stats == "bat" else "IP"
    aliases = _BATTING_ACTUALS_ALIASES if stats == "bat" else _PITCHING_ACTUALS_ALIASES
    cache_path = ACTUALS_DIR / f"{side}_{year}.csv"

    def _ret(df: pd.DataFrame) -> pd.DataFrame:
        return _normalize_actuals_cols(_apply_actuals_min(df, vol_col, min_qual), aliases)

    if not force and _actuals_cache_usable(cache_path, year, stats, min_qual):
        print(f"[actuals] Loading cached {side} actuals: {cache_path}")
        return _ret(pd.read_csv(cache_path))

    # Primary source: modern Fangraphs leaders JSON API.
    print(f"[actuals] Fetching {year} Fangraphs {side} stats (all players)...")
    df = fetch_fg_leaders_actuals(stats, year, qual=0)

    # Fallback: pybaseball (scrapes the retired leaders-legacy page; may 403).
    if df is None or df.empty:
        try:
            import pybaseball
            pybaseball.cache.enable()
            df = (pybaseball.batting_stats(year, qual=0) if stats == "bat"
                  else pybaseball.pitching_stats(year, qual=0))
            if stats == "pit" and df is not None and "IP" in df.columns:
                df["IP"] = df["IP"].map(_ip_notation_to_decimal)
        except ImportError:
            warnings.warn("[actuals] pybaseball not installed; FG API returned nothing.", stacklevel=3)
        except Exception as exc:
            warnings.warn(f"[actuals] {side}_stats({year}) fallback failed: {exc}", stacklevel=3)

    if df is None or df.empty:
        # Last resort: a stale cache beats falling back to preseason projections.
        if cache_path.exists():
            warnings.warn(f"[actuals] Re-fetch failed; using stale {side} cache.", stacklevel=3)
            return _ret(pd.read_csv(cache_path))
        warnings.warn(
            f"[actuals] No {side} data returned for {year}. "
            "Season may not have started yet.",
            stacklevel=3,
        )
        return pd.DataFrame()

    df["_year"] = year
    df["_qual"] = 0
    df["_fetched_at"] = datetime.now().isoformat(timespec="seconds")
    df.to_csv(cache_path, index=False)
    print(f"[actuals] Saved {len(df)} {'batters' if stats == 'bat' else 'pitchers'} to {cache_path}")
    return _ret(df)


def fetch_fangraphs_batting_actuals(
    year: int = current_year(),
    min_pa: int = 50,
    force: bool = False,
) -> pd.DataFrame:
    """
    Fangraphs batting stats for a full season (or YTD for the current year),
    cached at data/actuals/batting_{year}.csv.

    Args:
        year:   season year (e.g. 2025)
        min_pa: minimum PA to include in what is returned (default 50 keeps
                part-timers for calibration; pass 0 for every player). The
                cache itself always holds every player.
        force:  re-download even if the cache is usable

    Returns:
        Normalized DataFrame with canonical column names.
    """
    return _fetch_actuals("bat", year, min_pa, force)


def fetch_fangraphs_pitching_actuals(
    year: int = current_year(),
    min_ip: float = 10.0,
    force: bool = False,
) -> pd.DataFrame:
    """
    Fangraphs pitching stats for a full season (or YTD for the current year),
    cached at data/actuals/pitching_{year}.csv. IP is stored as true decimal
    innings (79.333, not Fangraphs' 79.1).

    Args:
        year:   season year
        min_ip: minimum IP to include in what is returned (default 10 keeps
                relievers; pass 0 for every pitcher)
        force:  re-download even if the cache is usable

    Returns:
        Normalized DataFrame with canonical column names.
    """
    return _fetch_actuals("pit", year, min_ip, force)


# ---------------------------------------------------------------------------
# 4. NFBC ADP — lightweight scrape
# ---------------------------------------------------------------------------
# NFBC ADP page: https://nfc.shgn.com/adp/baseball
# The table is rendered HTML and can be fetched without authentication.
# This is for private, non-commercial use only.

_NFBC_ADP_URL = "https://nfc.shgn.com/adp/baseball"


def fetch_nfbc_adp(force: bool = False) -> pd.DataFrame:
    """
    Fetch NFBC ADP from nfc.shgn.com/adp/baseball.

    The ADP table is loaded dynamically via a POST to /adp.data.php,
    which returns HTML table rows. We parse those into a DataFrame with
    columns: player, team, position, adp, min_pick, max_pick, n_picks.

    Cached at data/nfbc_adp/nfbc_adp_{YYYY-MM-DD}.csv.
    One snapshot per calendar day; subsequent calls return the cached version.

    The ADP data aggregates across all NFBC high-stakes drafts (typically
    1,000+ drafts by mid-season), representing revealed market consensus
    from serious fantasy players with real money at stake.

    Private use only; do not redistribute the data.
    """
    today = datetime.today().strftime("%Y-%m-%d")
    cache_path = NFBC_DIR / f"nfbc_adp_{today}.csv"

    if cache_path.exists() and not force:
        print(f"[nfbc_adp] Loading today's cached ADP: {cache_path}")
        return pd.read_csv(cache_path)

    print("[nfbc_adp] Fetching NFBC ADP from nfc.shgn.com...")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    }

    _NFBC_DATA_URL = "https://nfc.shgn.com/adp.data.php"

    try:
        # Establish a session (NFBC may set cookies on the page load)
        session = requests.Session()
        session.headers.update(headers)
        session.get(_NFBC_ADP_URL, timeout=20)

        # POST to the data endpoint to get the dynamically loaded table rows
        resp = session.post(
            _NFBC_DATA_URL,
            data={
                "sport": "baseball",
                "num_teams": "0",      # all team sizes
                "draft_type": "0",     # all draft types
                "position": "",        # all positions
                "league_teams": "0",   # all leagues
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
            timeout=30,
        )
        resp.raise_for_status()
    except Exception as e:
        warnings.warn(
            f"[nfbc_adp] Fetch failed: {e}. "
            "You can manually download the ADP CSV from nfc.shgn.com/adp/baseball "
            f"and save it as {cache_path}",
            stacklevel=2,
        )
        return pd.DataFrame()

    if not resp.text.strip():
        warnings.warn("[nfbc_adp] Empty response from NFBC data endpoint.", stacklevel=2)
        return pd.DataFrame()

    # The response is raw <tr> elements. Wrap in a table with headers to parse.
    import re
    from io import StringIO

    header = (
        "<thead><tr>"
        "<th>rk</th><th>player</th><th>team</th><th>position</th>"
        "<th>adp</th><th>min</th><th>max</th><th>diff</th>"
        "<th>n_picks</th><th>lg_team</th><th>pick</th>"
        "</tr></thead>"
    )
    html = f"<table>{header}<tbody>{resp.text}</tbody></table>"

    # Strip percentage values from colspan/width attrs that break pandas parser
    html = re.sub(r"(colspan|rowspan|width)\s*=\s*[\"']?\d+%[\"']?", "", html)

    try:
        tables = pd.read_html(StringIO(html))
    except Exception as e:
        warnings.warn(f"[nfbc_adp] Could not parse ADP table: {e}", stacklevel=2)
        return pd.DataFrame()

    if not tables or tables[0].empty:
        warnings.warn("[nfbc_adp] Parsed table is empty.", stacklevel=2)
        return pd.DataFrame()

    df = tables[0]
    df.columns = ["rk", "player", "team", "position", "adp",
                   "min_pick", "max_pick", "diff", "n_picks", "lg_team", "pick"]

    # Clean up: keep useful columns, coerce types
    df = df[["player", "team", "position", "adp", "min_pick", "max_pick", "n_picks"]].copy()
    df["adp"] = pd.to_numeric(df["adp"], errors="coerce")
    df["n_picks"] = pd.to_numeric(df["n_picks"], errors="coerce")
    df = df.dropna(subset=["player", "adp"])

    df["_fetched"] = today

    n_drafts = int(df["n_picks"].max()) if df["n_picks"].notna().any() else "unknown"
    df.to_csv(cache_path, index=False)
    print(f"[nfbc_adp] Saved {len(df)} players to {cache_path} (from ~{n_drafts} drafts)")
    return df


# ---------------------------------------------------------------------------
# 5. Convenience: refresh all on-demand sources
# ---------------------------------------------------------------------------

def refresh_all(year: int = current_year(), force: bool = False) -> dict[str, str]:
    """
    Refresh all on-demand data sources (Statcast, IL history, NFBC ADP).
    Fangraphs projections are manually imported — this function will report
    which projection files are missing.

    Returns a status dict: {source: "ok" | "skipped" | "error: ..."}
    """
    status: dict[str, str] = {}

    # Fangraphs full-season projection files (manual import)
    missing = list_missing_projections()
    if missing:
        status["fangraphs_projections"] = (
            f"MISSING {len(missing)} file(s): {', '.join(missing)}"
        )
    else:
        status["fangraphs_projections"] = "ok (all files present)"

    # Fangraphs ROS projection files (manual import)
    missing_ros = list_missing_ros_projections()
    if missing_ros:
        status["fangraphs_ros_projections"] = (
            f"MISSING {len(missing_ros)} file(s): {', '.join(missing_ros)}"
        )
    else:
        status["fangraphs_ros_projections"] = "ok (all ROS files present)"

    # Statcast
    try:
        fetch_statcast_season(year=year, force=force)
        status["statcast"] = "ok"
    except Exception as e:
        status["statcast"] = f"error: {e}"

    # Batting order history
    try:
        fetch_batting_order_history(year=year, force=force)
        status["batting_order"] = "ok"
    except Exception as e:
        status["batting_order"] = f"error: {e}"

    # IL history
    try:
        fetch_il_history(year=year, force=force)
        status["il_history"] = "ok"
    except Exception as e:
        status["il_history"] = f"error: {e}"

    # NFBC ADP
    try:
        fetch_nfbc_adp(force=force)
        status["nfbc_adp"] = "ok"
    except Exception as e:
        status["nfbc_adp"] = f"error: {e}"

    # NFBC FAAB market (AWB clearing prices from Fangraphs)
    try:
        from faab_scraper import refresh_faab_market
        n = refresh_faab_market(force=force)
        status["faab_market"] = f"ok ({n} records)"
    except Exception as e:
        status["faab_market"] = f"error: {e}"

    return status


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    year = int(sys.argv[1]) if len(sys.argv) > 1 else current_year()
    force = "--force" in sys.argv

    print(f"\n=== Trade Winds Move Evaluator: Data Refresh ({year}) ===\n")
    results = refresh_all(year=year, force=force)

    print("\n--- Refresh Summary ---")
    for source, result in results.items():
        icon = "OK" if result.startswith("ok") else ("!!" if "MISSING" in result else "XX")
        print(f"  [{icon}] {source}: {result}")

    missing = list_missing_projections()
    if missing:
        print("\n--- Action Required: Import Fangraphs Projections ---")
        print("Go to fangraphs.com/projections (members only) and download:")
        for f in missing:
            print(f"  -> Save as: data/projections/{f}")
