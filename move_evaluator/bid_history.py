"""
bid_history.py — CBS transaction history loader and feature extractor for Phase 3.

Loads AYRL transaction records scraped by ayrl_tool/scraper.py (stored as JSON
in data/league_history/), filters to Add/ILPU transactions that have a non-zero
bid, and returns a training DataFrame with:

  team            - AYRL team name
  player_name     - player acquired
  position        - player position (from CBS scrape)
  mlb_team        - MLB team abbreviation
  units_bid       - units the team paid (our training target)
  year            - season year
  week            - approximate week-of-season (1-26)
  units_remaining - team's remaining budget at time of bid (feature)
  nfbc_adp        - NFBC ADP at time of season (static per year, best available)
  nfbc_ownership  - NFBC ownership % (static per year)
  position_tier   - coarse position bucket: C/MI/CI/OF/SP/RP
  is_closer       - 1 if position == CL/CLOSER
  month           - calendar month (proxy for roster desperation)

The model (bid_model.py) trains on this frame, one row per Add transaction.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import pandas as pd

# League bid range (shared with bid_model.py)
BID_MIN: int = 1
BID_MAX: int = 80

BASE_DIR     = Path(__file__).parent
DATA_DIR     = BASE_DIR / "data"
HISTORY_DIR  = DATA_DIR / "league_history"
NFBC_DIR     = DATA_DIR / "nfbc_adp"

# ---------------------------------------------------------------------------
# Position tier mapping
# ---------------------------------------------------------------------------

_POSITION_TIER: dict[str, str] = {
    "C":  "C",
    "1B": "CI", "3B": "CI",
    "2B": "MI", "SS": "MI",
    "LF": "OF", "CF": "OF", "RF": "OF", "OF": "OF",
    "DH": "DH", "UT": "UT", "IF": "CI",
    "SP": "SP", "P": "SP",
    "RP": "RP", "CL": "RP",
}


def _position_tier(pos: str) -> str:
    pos = str(pos or "").strip().upper()
    # Handle slash-positions (e.g. "SS/2B") — use first valid
    for part in re.split(r"[/,\-]", pos):
        t = _POSITION_TIER.get(part.strip())
        if t:
            return t
    return "UT"


def _is_closer(pos: str) -> int:
    pos = str(pos or "").strip().upper()
    return 1 if pos in ("CL", "CLOSER") else 0


# ---------------------------------------------------------------------------
# NFBC lookup helper
# ---------------------------------------------------------------------------

def _load_nfbc_for_year(year: int) -> pd.DataFrame:
    """Load the most recent NFBC ADP snapshot (not year-specific — best available)."""
    files = sorted(NFBC_DIR.glob("nfbc_adp_*.csv"), reverse=True)
    if not files:
        return pd.DataFrame()
    try:
        return pd.read_csv(files[0])
    except Exception:
        return pd.DataFrame()


def _lookup_nfbc(
    player_name: str,
    nfbc_df: pd.DataFrame,
) -> tuple[Optional[float], Optional[float]]:
    """Return (adp, ownership_pct) or (None, None).

    Uses accent-normalized matching so "Jose Ramirez" matches "José Ramírez".
    """
    if nfbc_df.empty:
        return None, None

    try:
        from projections import _normalize_input_name
        norm_input = _normalize_input_name(player_name)
    except ImportError:
        norm_input = player_name.lower().strip()

    name_col = next(
        (c for c in nfbc_df.columns if "name" in c.lower() or "player" in c.lower()),
        None,
    )
    if name_col is None:
        return None, None

    try:
        from projections import _normalize_input_name as _norm
        match = nfbc_df[nfbc_df[name_col].apply(_norm) == norm_input]
    except ImportError:
        match = nfbc_df[nfbc_df[name_col].astype(str).str.lower().str.strip() == norm_input]
    if match.empty:
        name_lower = player_name.lower().strip()
        match = nfbc_df[
            nfbc_df[name_col].astype(str).str.lower().str.contains(
                re.escape(name_lower), na=False
            )
        ]
    if match.empty:
        return None, None

    row = match.iloc[0]
    adp_col = next((c for c in nfbc_df.columns if "adp" in c.lower()), None)
    own_col = next(
        (c for c in nfbc_df.columns if "own" in c.lower() or "%" in c.lower()), None
    )
    adp = float(row[adp_col]) if adp_col and pd.notna(row.get(adp_col)) else None
    own = (
        float(str(row[own_col]).replace("%", ""))
        if own_col and pd.notna(row.get(own_col))
        else None
    )
    return adp, own


# ---------------------------------------------------------------------------
# Transaction file loader
# ---------------------------------------------------------------------------

def _list_history_files() -> list[Path]:
    """Return sorted list of all JSON files in data/league_history/."""
    if not HISTORY_DIR.exists():
        return []
    return sorted(HISTORY_DIR.glob("transactions_*.json"))


def load_raw_transactions(years: Optional[list[int]] = None) -> list[dict]:
    """
    Load and merge raw transaction dicts from all saved JSON snapshots.

    Each JSON file is expected to be a list of transaction dicts as produced
    by ayrl_tool/scraper.py's parse_transactions(), with one extra top-level
    key 'year' injected at save time by save_transactions().

    Args:
        years: if given, restrict to those seasons (e.g. [2023, 2024])

    Returns:
        flat list of raw transaction dicts (each has 'team', 'players', 'date_str', etc.)
    """
    files = _list_history_files()
    all_txns: list[dict] = []

    for fpath in files:
        # Infer year from filename: transactions_2024.json
        year_match = re.search(r"(\d{4})", fpath.stem)
        file_year = int(year_match.group(1)) if year_match else None
        if years and file_year not in years:
            continue

        try:
            with open(fpath) as f:
                data = json.load(f)
        except Exception:
            continue

        # data may be a list of txn dicts, or a dict with a 'transactions' key
        if isinstance(data, list):
            txns = data
        elif isinstance(data, dict):
            txns = data.get("transactions", [])
        else:
            continue

        for tx in txns:
            if file_year is not None and "year" not in tx:
                tx = dict(tx)
                tx["year"] = file_year
            all_txns.append(tx)

    return all_txns


def save_transactions(transactions: list[dict], year: int) -> Path:
    """
    Persist a list of transaction dicts (from ayrl_tool/scraper.py) to
    data/league_history/transactions_{year}.json.

    Called from app_eval.py when the user refreshes CBS history.
    """
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    out = HISTORY_DIR / f"transactions_{year}.json"

    # Stamp each record with the year (so load_raw_transactions knows)
    stamped = []
    for tx in transactions:
        t = dict(tx)
        t["year"] = year
        # date_dt is a datetime; JSON can't serialize it natively
        if hasattr(t.get("date_dt"), "isoformat"):
            t["date_dt"] = t["date_dt"].isoformat()
        stamped.append(t)

    with open(out, "w") as f:
        json.dump(stamped, f, indent=2)

    return out


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------

def week_of_season(month: int, day: int, year: Optional[int] = None) -> int:
    """
    MLB season week (1-26), using actual calendar arithmetic.

    Opening Day is assumed to be April 1 of the given year (close enough
    for the AYRL auction season which runs April-September).  Uses exact
    day counts rather than the 30-days-per-month approximation, so late-
    season (August-October) weeks are accurate.

    Args:
        month: calendar month (1-12)
        day:   calendar day (1-31)
        year:  4-digit year; if None, uses a leap-year-neutral sentinel (2024)

    Returns:
        Week number 1-26 (clamped so preseason = 1, postseason = 26).
    """
    from datetime import date as _date_cls
    _year = year if year is not None else 2024  # 2024 is a leap year, safe sentinel
    try:
        opening_day = _date_cls(_year, 4, 1)
        txn_date    = _date_cls(_year, month, day)
    except ValueError:
        # Malformed month/day (e.g. Feb 30) — return preseason sentinel
        return 1
    days = (txn_date - opening_day).days
    if days < 0:
        return 1   # preseason
    return max(1, min(26, days // 7 + 1))


def _units_remaining_at_date(
    team: str,
    date_dt,
    all_transactions: list[dict],
    starting_units: int = 100,
) -> Optional[int]:
    """
    Compute a team's remaining units at the moment of a given transaction,
    by replaying all Add transactions for that team that occurred BEFORE the
    given date.

    This is an approximation because we don't have per-bid starting balances
    in historical data; we assume everyone starts at 100 and accumulate bids.

    Returns None if date_dt is missing.
    """
    if date_dt is None:
        return None

    # Parse date_dt back to datetime if it arrived as a string
    from datetime import datetime
    if isinstance(date_dt, str):
        try:
            date_dt = datetime.fromisoformat(date_dt)
        except ValueError:
            return None

    units_spent = 0
    for tx in all_transactions:
        if tx.get("team") != team:
            continue
        tx_dt = tx.get("date_dt")
        if isinstance(tx_dt, str):
            try:
                tx_dt = datetime.fromisoformat(tx_dt)
            except ValueError:
                continue
        if tx_dt is None or tx_dt >= date_dt:
            continue
        for player in tx.get("players", []):
            if player.get("action_type") == "Add":
                bid = player.get("units_bid") or 0
                units_spent += bid

    return max(0, starting_units - units_spent)


def build_bid_training_frame(
    years: Optional[list[int]] = None,
    min_bid: int = 1,
) -> pd.DataFrame:
    """
    Build a training DataFrame from historical CBS transaction data.

    Filters to Add transactions with units_bid >= min_bid (skips $0 waiver
    claims which have no bid signal and would bias the model toward 0).

    Each row represents one auction win (team successfully signed a player
    at a given bid price), with features for the bid model to learn from.

    Args:
        years:    restrict to specific seasons; None = all available
        min_bid:  minimum bid to include (default 1; $0 pickups excluded)

    Returns:
        DataFrame with columns:
          team, player_name, position, mlb_team, units_bid, year, month, week,
          units_remaining, nfbc_adp, nfbc_ownership, position_tier, is_closer
    """
    raw = load_raw_transactions(years=years)
    if not raw:
        return pd.DataFrame()

    # Load NFBC snapshot once (only the most recent file exists; no per-year files)
    nfbc_df = _load_nfbc_for_year(0)  # year arg unused; loads latest file

    rows = []
    for tx in raw:
        year = tx.get("year")
        date_dt = tx.get("date_dt")
        team = tx.get("team", "")

        # Parse date_dt for month/week derivation
        from datetime import datetime
        if isinstance(date_dt, str):
            try:
                date_dt = datetime.fromisoformat(date_dt)
            except ValueError:
                date_dt = None

        month = date_dt.month if date_dt else None
        week  = week_of_season(date_dt.month, date_dt.day, year=year) if date_dt else None

        for player in tx.get("players", []):
            if player.get("action_type") != "Add":
                continue
            bid = player.get("units_bid") or 0
            if bid < min_bid:
                continue
            # Reject bids above the league maximum (data quality guard)
            if bid > BID_MAX:
                continue

            pos = player.get("position", "")
            pname = player.get("player_name", "")

            nfbc_adp, nfbc_own = _lookup_nfbc(pname, nfbc_df)

            # Units remaining at time of this bid (approximate replay)
            units_rem = _units_remaining_at_date(team, date_dt, raw)

            rows.append({
                "team":            team,
                "player_name":     pname,
                "position":        pos,
                "mlb_team":        player.get("mlb_team", ""),
                "units_bid":       int(bid),
                "year":            year,
                "month":           month,
                "week":            week,
                "units_remaining": units_rem,
                "nfbc_adp":        nfbc_adp,
                "nfbc_ownership":  nfbc_own,
                "position_tier":   _position_tier(pos),
                "is_closer":       _is_closer(pos),
            })

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)

    # Coerce numerics cleanly
    for col in ("units_bid", "year", "month", "week", "units_remaining",
                "nfbc_adp", "nfbc_ownership", "is_closer"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    return df.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Summary helpers (for debugging / UI display)
# ---------------------------------------------------------------------------

def bid_summary_by_team(df: pd.DataFrame) -> pd.DataFrame:
    """
    Return a per-team bid summary: count, mean bid, max bid, median bid.
    Useful for eyeballing model training data quality.
    """
    if df.empty:
        return pd.DataFrame()
    return (
        df.groupby("team")["units_bid"]
        .agg(count="count", mean="mean", median="median", max="max")
        .round(1)
        .sort_values("mean", ascending=False)
        .reset_index()
    )


def bid_summary_by_position(df: pd.DataFrame) -> pd.DataFrame:
    """Return a per-position-tier bid summary."""
    if df.empty:
        return pd.DataFrame()
    return (
        df.groupby("position_tier")["units_bid"]
        .agg(count="count", mean="mean", median="median", max="max")
        .round(1)
        .sort_values("mean", ascending=False)
        .reset_index()
    )


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("Loading CBS transaction history...")
    df = build_bid_training_frame()

    if df.empty:
        print(
            "No historical bid data found.\n"
            f"Expected JSON files in: {HISTORY_DIR}\n"
            "Use 'Refresh CBS History' in the app to fetch and save transaction data,\n"
            "or run ayrl_tool/scraper.py and call bid_history.save_transactions()."
        )
    else:
        print(f"\nTraining rows: {len(df)}")
        print(f"Years:         {sorted(df['year'].dropna().astype(int).unique().tolist())}")
        print(f"Teams:         {df['team'].nunique()}")
        print(f"Bid range:     {df['units_bid'].min()} - {df['units_bid'].max()} units")
        print(f"\nBy team:")
        print(bid_summary_by_team(df).to_string(index=False))
        print(f"\nBy position tier:")
        print(bid_summary_by_position(df).to_string(index=False))
