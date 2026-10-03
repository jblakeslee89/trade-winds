"""
faab_scraper.py — Scrape public FAAB data from Fangraphs and NFBC sources.

Pulls two types of data:
  1. NFBC Average Winning Bids (AWB) — actual clearing prices from 1,400+
     high-stakes leagues. Published Monday on Fangraphs "FAAB Frenzy" column.
  2. Expert FAAB recommendations — published pre-Sunday by Fangraphs,
     Pitcher List, and Fantasy Analyst (Substack).

All dollar amounts are from NFBC's $1,000 budget and get converted to
AYRL's 100-unit scale via budget percentage.

Data is cached as JSON in data/faab_market/:
  - nfbc_awb_{week}.json     — actual AWB results per week
  - expert_recs_{week}.json  — expert recommendations per week
  - faab_market_latest.json  — merged latest data for all players

Public API:
    results = scrape_nfbc_awb()           -> list[AWBRecord]
    load_market_data(player_name)         -> MarketData or None
    refresh_faab_market()                 -> saves to cache
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).parent
FAAB_DIR = BASE_DIR / "data" / "faab_market"

NFBC_BUDGET = 1000
AYRL_BUDGET = 100

# Fangraphs FAAB column URLs follow a pattern. We scan the category page
# to find the latest articles.
_FG_FAAB_CATEGORY = "https://fantasy.fangraphs.com/category/faab/"
_FG_BASE = "https://fantasy.fangraphs.com"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
}


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class AWBRecord:
    """A single NFBC Average Winning Bid record."""
    player_name: str
    team: str
    position: str
    awb_dollars: float       # NFBC $ amount (out of $1,000)
    awb_pct: float           # as % of NFBC budget
    ayrl_equivalent: float   # projected AYRL units (awb_pct * 100)
    week: int
    year: int
    source: str = "nfbc_oc"  # "nfbc_oc", "tout_wars", "expert_rec"
    n_transactions: Optional[int] = None


@dataclass
class MarketData:
    """Aggregated market data for a single player."""
    player_name: str
    nfbc_awb_pct: Optional[float] = None     # latest AWB as % of budget
    ayrl_equivalent: Optional[float] = None   # AWB converted to AYRL units
    expert_rec_pct: Optional[float] = None    # expert recommendation as %
    week: Optional[int] = None
    sources: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Fangraphs article scraper
# ---------------------------------------------------------------------------

def _get_soup(url: str) -> Optional[BeautifulSoup]:
    """Fetch a URL and return a BeautifulSoup object."""
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=20)
        if resp.status_code != 200:
            print(f"[faab_scraper] HTTP {resp.status_code} for {url}")
            return None
        return BeautifulSoup(resp.text, "html.parser")
    except Exception as e:
        print(f"[faab_scraper] Error fetching {url}: {e}")
        return None


def _find_faab_articles() -> list[dict]:
    """
    Scan the Fangraphs FAAB category page for recent articles.

    Returns list of {title, url, date_str} dicts.
    """
    soup = _get_soup(_FG_FAAB_CATEGORY)
    if soup is None:
        return []

    articles = []
    # Fangraphs lists articles in <article> or <div class="post-*"> blocks
    for link in soup.find_all("a", href=True):
        href = link["href"]
        text = link.get_text(strip=True)
        if not text:
            continue
        # Match FAAB-related articles
        if any(kw in text.lower() for kw in ["faab", "waiver wire", "big kid adds"]):
            url = href if href.startswith("http") else _FG_BASE + href
            articles.append({"title": text, "url": url})

    # Deduplicate by URL
    seen = set()
    unique = []
    for a in articles:
        if a["url"] not in seen:
            seen.add(a["url"])
            unique.append(a)

    return unique[:10]  # latest 10


def _parse_awb_table(soup: BeautifulSoup) -> list[AWBRecord]:
    """
    Parse NFBC AWB tables from a Fangraphs FAAB article.

    The tables typically have columns like:
    Player | Team | Pos | AWB | % Added | etc.

    AWB values are dollar amounts (e.g., "$173").
    """
    records: list[AWBRecord] = []

    # Determine week from article title or URL
    title_el = soup.find("h1") or soup.find("h2")
    title = title_el.get_text(strip=True) if title_el else ""
    week = _extract_week(title)
    year = date.today().year

    # Find all HTML tables
    tables = soup.find_all("table")

    for table in tables:
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue

        # Try to identify column headers
        header_row = rows[0]
        headers = [th.get_text(strip=True).lower() for th in header_row.find_all(["th", "td"])]

        # Look for AWB/bid column
        awb_col = None
        player_col = None
        team_col = None
        pos_col = None
        txn_col = None

        for i, h in enumerate(headers):
            if any(kw in h for kw in ["awb", "avg", "bid", "winning"]):
                awb_col = i
            elif any(kw in h for kw in ["player", "name"]):
                player_col = i
            elif h in ("team", "tm"):
                team_col = i
            elif h in ("pos", "position"):
                pos_col = i
            elif any(kw in h for kw in ["txn", "trans", "#", "count"]):
                txn_col = i

        if awb_col is None:
            # Try to find dollar values in any column
            for row in rows[1:3]:
                cells = row.find_all(["td", "th"])
                for i, cell in enumerate(cells):
                    txt = cell.get_text(strip=True)
                    if re.match(r"^\$?\d+", txt) and i > 0:
                        awb_col = i
                        break
                if awb_col is not None:
                    break

        if awb_col is None:
            continue

        # Default player_col to 0 if not found
        if player_col is None:
            player_col = 0

        # Parse data rows
        for row in rows[1:]:
            cells = row.find_all(["td", "th"])
            if len(cells) <= awb_col:
                continue

            player = cells[player_col].get_text(strip=True) if player_col < len(cells) else ""
            if not player or player.lower() in ("player", "name", "total"):
                continue

            # Parse AWB dollar amount
            awb_text = cells[awb_col].get_text(strip=True)
            awb_dollars = _parse_dollar(awb_text)
            if awb_dollars is None or awb_dollars <= 0:
                continue

            team = cells[team_col].get_text(strip=True) if team_col and team_col < len(cells) else ""
            pos = cells[pos_col].get_text(strip=True) if pos_col and pos_col < len(cells) else ""

            n_txn = None
            if txn_col and txn_col < len(cells):
                try:
                    n_txn = int(re.sub(r"[^\d]", "", cells[txn_col].get_text(strip=True)))
                except (ValueError, TypeError):
                    pass

            awb_pct = awb_dollars / NFBC_BUDGET * 100
            ayrl_eq = awb_pct  # 1% of $1000 = 1 unit of 100

            records.append(AWBRecord(
                player_name=player,
                team=team,
                position=pos,
                awb_dollars=awb_dollars,
                awb_pct=round(awb_pct, 2),
                ayrl_equivalent=round(ayrl_eq, 1),
                week=week,
                year=year,
                n_transactions=n_txn,
            ))

    return records


def _parse_dollar(text: str) -> Optional[float]:
    """Parse a dollar string like '$173' or '173' into a float."""
    m = re.search(r"\$?\s*(\d+(?:\.\d+)?)", text.replace(",", ""))
    if m:
        return float(m.group(1))
    return None


def _extract_week(title: str) -> int:
    """Extract week number from an article title like 'FAAB Frenzy Week 3'."""
    m = re.search(r"[Ww]eek\s*(\d+)", title)
    if m:
        return int(m.group(1))
    # Preseason
    if "preseason" in title.lower():
        return 0
    return 0


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def scrape_nfbc_awb(force: bool = False) -> list[AWBRecord]:
    """
    Scrape the latest NFBC AWB data from Fangraphs FAAB articles.

    Finds recent FAAB articles, parses AWB tables, and caches results.
    Returns all AWB records found across articles.
    """
    FAAB_DIR.mkdir(parents=True, exist_ok=True)

    # Check cache (refresh at most once per day)
    today = date.today().isoformat()
    cache_path = FAAB_DIR / f"nfbc_awb_{today}.json"
    if cache_path.exists() and not force:
        print(f"[faab_scraper] Loading cached AWB data: {cache_path}")
        with open(cache_path) as f:
            data = json.load(f)
        return [AWBRecord(**r) for r in data]

    print("[faab_scraper] Scanning Fangraphs for FAAB articles...")
    articles = _find_faab_articles()
    print(f"[faab_scraper] Found {len(articles)} FAAB articles")

    all_records: list[AWBRecord] = []

    for article in articles:
        # Only parse articles likely to have AWB tables
        title_lower = article["title"].lower()
        if not any(kw in title_lower for kw in ["frenzy", "big kid", "faab"]):
            continue

        print(f"[faab_scraper] Parsing: {article['title']}")
        soup = _get_soup(article["url"])
        if soup is None:
            continue

        records = _parse_awb_table(soup)
        if records:
            print(f"[faab_scraper]   -> {len(records)} AWB records")
            all_records.extend(records)

    # Cache results
    if all_records:
        with open(cache_path, "w") as f:
            json.dump([asdict(r) for r in all_records], f, indent=2)
        print(f"[faab_scraper] Cached {len(all_records)} records to {cache_path}")

    # Also update the merged latest file
    _update_latest(all_records)

    return all_records


def _update_latest(records: list[AWBRecord]) -> None:
    """Merge new AWB records into the latest market data file."""
    FAAB_DIR.mkdir(parents=True, exist_ok=True)
    latest_path = FAAB_DIR / "faab_market_latest.json"

    # Load existing
    existing: dict[str, dict] = {}
    if latest_path.exists():
        with open(latest_path) as f:
            existing = json.load(f)

    # Merge: newest data wins per player
    for r in records:
        key = r.player_name.lower().strip()
        prev = existing.get(key, {})
        prev_week = prev.get("week", 0) or 0

        if r.week >= prev_week:
            existing[key] = {
                "player_name": r.player_name,
                "nfbc_awb_pct": r.awb_pct,
                "ayrl_equivalent": r.ayrl_equivalent,
                "awb_dollars": r.awb_dollars,
                "week": r.week,
                "year": r.year,
                "source": r.source,
                "n_transactions": r.n_transactions,
            }

    with open(latest_path, "w") as f:
        json.dump(existing, f, indent=2)
    print(f"[faab_scraper] Updated {latest_path} ({len(existing)} players)")


# NFBC prices older than this (in NFBC weeks behind the newest week on file)
# are ignored: the cache keeps every player's last price all season, so a
# week-2 price could otherwise feed a September decision (2026 audit: 549 of
# 722 entries were 4+ weeks stale).
MARKET_MAX_AGE_WEEKS = 2


def load_market_data(player_name: str,
                     max_age_weeks: int = MARKET_MAX_AGE_WEEKS) -> Optional[MarketData]:
    """
    Latest NFBC FAAB market price for a player, or None.

    Exact (case- and accent-insensitive) name match only, and only when the
    price is from the newest season on file and within `max_age_weeks` of
    the newest NFBC week.
    """
    latest_path = FAAB_DIR / "faab_market_latest.json"
    if not latest_path.exists():
        return None

    with open(latest_path) as f:
        data = json.load(f)
    if not data:
        return None

    from projections import _normalize_input_name
    by_norm = {_normalize_input_name(k): v for k, v in data.items()}
    entry = by_norm.get(_normalize_input_name(player_name))
    if entry is None:
        return None

    newest_year = max((v.get("year") or 0) for v in data.values())
    newest_week = max((v.get("week") or 0) for v in data.values()
                      if (v.get("year") or 0) == newest_year)
    if (entry.get("year") or 0) != newest_year:
        return None
    if newest_week - (entry.get("week") or 0) > max_age_weeks:
        return None

    return MarketData(
        player_name=entry["player_name"],
        nfbc_awb_pct=entry.get("nfbc_awb_pct"),
        ayrl_equivalent=entry.get("ayrl_equivalent"),
        week=entry.get("week"),
        sources=[entry.get("source", "unknown")],
    )


def refresh_faab_market(force: bool = False) -> int:
    """
    Full refresh: scrape all sources and update the cache.

    Returns the number of records found.
    """
    records = scrape_nfbc_awb(force=force)
    print(f"[faab_scraper] Total market records: {len(records)}")
    return len(records)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    force = "--force" in sys.argv
    records = scrape_nfbc_awb(force=force)

    if not records:
        print("\nNo AWB data found. Articles may be paywalled or not yet published.")
        sys.exit(0)

    print(f"\n{'='*65}")
    print(f"NFBC Average Winning Bids ({len(records)} players)")
    print(f"{'='*65}")
    print(f"{'Player':<25s} {'Pos':<5s} {'AWB':>6s} {'%Bud':>6s} {'AYRL':>6s}")
    print(f"{'-'*25} {'-'*5} {'-'*6} {'-'*6} {'-'*6}")

    records.sort(key=lambda r: -r.awb_dollars)
    for r in records[:25]:
        print(f"{r.player_name:<25s} {r.position:<5s} "
              f"${r.awb_dollars:>5.0f} {r.awb_pct:>5.1f}% {r.ayrl_equivalent:>5.1f}u")

    # Check for Griffin
    print()
    for name in ["Konnor Griffin", "konnor griffin"]:
        md = load_market_data(name)
        if md:
            print(f"Griffin market data: {md.ayrl_equivalent:.1f} AYRL units "
                  f"({md.nfbc_awb_pct:.1f}% of NFBC budget)")
        else:
            print(f"No market data for '{name}' yet (he debuts Friday)")
