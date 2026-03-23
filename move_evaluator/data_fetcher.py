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

import pandas as pd
import requests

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
    year: int = 2025,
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
    year: int = 2025,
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
    chunks_by_year: dict[int, list[tuple[str, str]]] = {
        2024: [
            ("2024-03-20", "2024-05-01"),
            ("2024-05-01", "2024-07-01"),
            ("2024-07-01", "2024-09-01"),
            ("2024-09-01", "2024-10-01"),
        ],
        2025: [
            ("2025-03-27", "2025-05-15"),
            ("2025-05-15", "2025-07-15"),
            ("2025-07-15", "2025-09-01"),
            ("2025-09-01", "2025-10-01"),
        ],
    }
    chunks = chunks_by_year.get(year, [])
    if not chunks:
        warnings.warn(
            f"[batting_order] No date chunks defined for {year}. "
            "Add them to batting_order_history() in data_fetcher.py.",
            stacklevel=2,
        )
        return pd.DataFrame()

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
    year: int = 2025,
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


def fetch_current_il_list(year: int = 2026) -> set[str]:
    """
    Fetch the current MLB injured list from the MLB Stats API.

    Returns a set of normalized player names (lowercase, stripped) for players
    currently on the IL. Uses a 4-hour cache to avoid repeated API calls.

    Free endpoint, no authentication required.
    """
    import time
    from projections import _normalize_input_name

    cache_path = IL_DIR / f"current_il_{year}.json"

    # Check cache TTL (4 hours)
    if cache_path.exists():
        age_hours = (time.time() - cache_path.stat().st_mtime) / 3600
        if age_hours < 4.0:
            try:
                with open(cache_path) as f:
                    names = json.load(f)
                return set(names)
            except Exception:
                pass

    print("[current_il] Fetching current IL from MLB Stats API...")

    # The injuries endpoint is not available on all API versions.
    # Use the 40-man roster approach: fetch all teams and check roster status.
    # Simpler approach: use the people/search with IL status filter.
    # Most reliable: /injuries endpoint when available, fall back to
    # parsing transactions for recent IL placements without activations.
    il_names: set[str] = set()

    try:
        # Try the injuries endpoint first (available in some API versions)
        resp = requests.get(
            f"{_MLB_API_BASE}/injuries",
            params={"sportId": 1},
            timeout=20,
        )
        if resp.status_code == 200:
            data = resp.json()
            for record in data.get("injuries", data.get("people", [])):
                person = record.get("person", record)
                name = person.get("fullName", "")
                if name:
                    il_names.add(_normalize_input_name(name))
    except Exception:
        pass

    # Fallback: scan recent transactions for IL placements without activations
    if not il_names:
        try:
            from datetime import datetime, timedelta
            end = datetime.now().strftime("%Y-%m-%d")
            start = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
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
                    name = _normalize_input_name(
                        person.get("fullName", "")
                    )
                    if not name:
                        continue
                    # Match: "placed ... on the 60-day injured list" etc.
                    if "placed" in desc and ("injured list" in desc or "disabled list" in desc):
                        placed.add(name)
                    elif "activated" in desc or "reinstated" in desc:
                        activated.add(name)
                il_names = placed - activated
        except Exception as e:
            warnings.warn(f"[current_il] Transaction fallback failed: {e}")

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


def fetch_fangraphs_batting_actuals(
    year: int = 2025,
    min_pa: int = 50,
    force: bool = False,
) -> pd.DataFrame:
    """
    Fetch Fangraphs batting stats for a full season (or YTD for the current year).

    Uses pybaseball.batting_stats(year, qual=min_pa). Results cached at
    data/actuals/batting_{year}.csv.

    Args:
        year:   season year (e.g. 2025)
        min_pa: minimum PA qualifier to include (default 50 — keeps part-timers
                for better calibration coverage)
        force:  re-download even if cache exists

    Returns:
        Normalized DataFrame with canonical column names.
    """
    cache_path = ACTUALS_DIR / f"batting_{year}.csv"

    if cache_path.exists() and not force:
        print(f"[actuals] Loading cached batting actuals: {cache_path}")
        df = pd.read_csv(cache_path)
        return _normalize_actuals_cols(df, _BATTING_ACTUALS_ALIASES)

    try:
        import pybaseball
        pybaseball.cache.enable()
    except ImportError:
        raise ImportError("pybaseball is not installed. Run: pip install pybaseball")

    print(f"[actuals] Fetching {year} Fangraphs batting stats (min PA={min_pa})...")
    try:
        df = pybaseball.batting_stats(year, qual=min_pa)
    except Exception as exc:
        warnings.warn(f"[actuals] batting_stats({year}) failed: {exc}", stacklevel=2)
        return pd.DataFrame()

    if df is None or df.empty:
        warnings.warn(
            f"[actuals] No batting data returned for {year}. "
            "Season may not have started yet.",
            stacklevel=2,
        )
        return pd.DataFrame()

    df["_year"] = year
    df.to_csv(cache_path, index=False)
    print(f"[actuals] Saved {len(df)} batters to {cache_path}")
    return _normalize_actuals_cols(df, _BATTING_ACTUALS_ALIASES)


def fetch_fangraphs_pitching_actuals(
    year: int = 2025,
    min_ip: float = 10.0,
    force: bool = False,
) -> pd.DataFrame:
    """
    Fetch Fangraphs pitching stats for a full season (or YTD for the current year).

    Uses pybaseball.pitching_stats(year, qual=min_ip). Results cached at
    data/actuals/pitching_{year}.csv.

    Args:
        year:   season year
        min_ip: minimum IP qualifier (default 10 — keeps relievers)
        force:  re-download even if cache exists

    Returns:
        Normalized DataFrame with canonical column names.
    """
    cache_path = ACTUALS_DIR / f"pitching_{year}.csv"

    if cache_path.exists() and not force:
        print(f"[actuals] Loading cached pitching actuals: {cache_path}")
        df = pd.read_csv(cache_path)
        return _normalize_actuals_cols(df, _PITCHING_ACTUALS_ALIASES)

    try:
        import pybaseball
        pybaseball.cache.enable()
    except ImportError:
        raise ImportError("pybaseball is not installed. Run: pip install pybaseball")

    print(f"[actuals] Fetching {year} Fangraphs pitching stats (min IP={min_ip})...")
    try:
        df = pybaseball.pitching_stats(year, qual=min_ip)
    except Exception as exc:
        warnings.warn(f"[actuals] pitching_stats({year}) failed: {exc}", stacklevel=2)
        return pd.DataFrame()

    if df is None or df.empty:
        warnings.warn(
            f"[actuals] No pitching data returned for {year}.",
            stacklevel=2,
        )
        return pd.DataFrame()

    df["_year"] = year
    df.to_csv(cache_path, index=False)
    print(f"[actuals] Saved {len(df)} pitchers to {cache_path}")
    return _normalize_actuals_cols(df, _PITCHING_ACTUALS_ALIASES)


# ---------------------------------------------------------------------------
# 4. NFBC ADP — lightweight scrape
# ---------------------------------------------------------------------------
# NFBC ADP page: https://nfc.shgn.com/adp/baseball
# The table is rendered HTML and can be fetched without authentication.
# This is for private, non-commercial use only.

_NFBC_ADP_URL = "https://nfc.shgn.com/adp/baseball"


def fetch_nfbc_adp(force: bool = False) -> pd.DataFrame:
    """
    Scrape NFBC ADP from nfc.shgn.com/adp/baseball.

    Cached at data/nfbc_adp/nfbc_adp_{YYYY-MM-DD}.csv.
    One snapshot per calendar day; subsequent calls return the cached version.

    Private use only — do not redistribute the data.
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

    try:
        resp = requests.get(_NFBC_ADP_URL, headers=headers, timeout=20)
        resp.raise_for_status()
    except Exception as e:
        warnings.warn(
            f"[nfbc_adp] Fetch failed: {e}. "
            "You can manually download the ADP CSV from nfc.shgn.com/adp/baseball "
            f"and save it as {cache_path}",
            stacklevel=2,
        )
        return pd.DataFrame()

    # pandas read_html can parse tables from raw HTML
    try:
        tables = pd.read_html(resp.text)
    except Exception as e:
        warnings.warn(
            f"[nfbc_adp] Could not parse ADP table from HTML: {e}",
            stacklevel=2,
        )
        return pd.DataFrame()

    # The ADP table is typically the largest table on the page
    if not tables:
        warnings.warn("[nfbc_adp] No tables found on the NFBC ADP page.", stacklevel=2)
        return pd.DataFrame()

    def _normalize_cols(t: pd.DataFrame) -> list[str]:
        return [str(c).strip().lower().replace(" ", "_") for c in t.columns]

    # First pass: try the largest table
    df = max(tables, key=len).copy()
    df.columns = _normalize_cols(df)

    # Validate: the NFBC ADP table must have an 'adp' column.
    # If the largest table doesn't, scan remaining tables by descending size.
    if "adp" not in df.columns:
        for candidate in sorted(tables, key=len, reverse=True)[1:]:
            cand_cols = _normalize_cols(candidate)
            if "adp" in cand_cols:
                df = candidate.copy()
                df.columns = cand_cols
                break
        else:
            warnings.warn(
                "[nfbc_adp] No table with an 'adp' column found. "
                f"Largest table had columns: {list(df.columns)}",
                stacklevel=2,
            )
            return pd.DataFrame()

    df["_fetched"] = today

    df.to_csv(cache_path, index=False)
    print(f"[nfbc_adp] Saved {len(df)} players to {cache_path}")
    return df


# ---------------------------------------------------------------------------
# 5. Convenience: refresh all on-demand sources
# ---------------------------------------------------------------------------

def refresh_all(year: int = 2025, force: bool = False) -> dict[str, str]:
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

    return status


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    year = int(sys.argv[1]) if len(sys.argv) > 1 else 2025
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
