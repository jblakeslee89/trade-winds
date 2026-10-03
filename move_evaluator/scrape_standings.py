"""
CBS Sports AYRL Standings Scraper
Fetches historical standings (2021-2025) and saves per-year JSON files
to data/league_history/standings_{year}.json.

Usage:
    python3 scrape_standings.py

The CBS Sports AYRL standings pages are accessible without authentication.
"""

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from league_config import current_year

BASE_URL = "https://ayrl.baseball.cbssports.com"
LEAGUE_HISTORY_DIR = Path(__file__).parent / "data" / "league_history"
CATEGORIES = ["BA", "HR", "R", "RBI", "SB", "ERA", "WHIP", "K", "S", "W"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": BASE_URL,
}


def parse_standings_page(html: str, year: int) -> dict:
    """Parse the /standings/overall/{year} HTML page."""
    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")

    if len(tables) < 4:
        raise ValueError(f"Expected at least 4 tables, got {len(tables)}")

    # --- Overall standings: table[1] ---
    overall_table = tables[1]
    standings = []
    rows = overall_table.find_all("tr")
    for row in rows[1:]:  # skip header
        cells = [td.get_text(strip=True) for td in row.find_all(["th", "td"])]
        if len(cells) >= 5:
            try:
                standings.append({
                    "rank": int(cells[0]) if cells[0].isdigit() else cells[0],
                    "team": cells[1],
                    "batting_pts": float(cells[2]),
                    "pitching_pts": float(cells[3]),
                    "total_pts": float(cells[4]),
                })
            except (ValueError, IndexError):
                continue

    # --- Category breakdown: inner tables inside tables[3] ---
    big_table = tables[3]
    inner_tables = big_table.find_all("table")
    categories = {}

    for inner in inner_tables[1:]:  # skip index 0 (outer wrapper)
        inner_rows = inner.find_all("tr")
        header_idx = -1
        cat_name = None

        for ri, row in enumerate(inner_rows):
            cells = [c.get_text(strip=True) for c in row.find_all(["th", "td"])]
            if "Pts" in cells and "Dif" in cells:
                header_idx = ri
                # Category name is the 2nd cell after "Team"
                cat_name = cells[1] if len(cells) > 1 else None
                break

        if header_idx == -1 or not cat_name:
            continue

        cat_rows = []
        for row in inner_rows[header_idx + 1:]:
            cells = [c.get_text(strip=True) for c in row.find_all(["th", "td"])]
            if len(cells) >= 3:
                try:
                    cat_rows.append({
                        "team": cells[0],
                        "value": float(cells[1]),
                        "pts": float(cells[2]),
                    })
                except (ValueError, IndexError):
                    continue

        if cat_rows:
            categories[cat_name] = cat_rows

    return {
        "year": year,
        "num_teams": len(standings),
        "standings": standings,
        "categories": categories,
    }


def fetch_year(session: requests.Session, year: int) -> dict:
    url = f"{BASE_URL}/standings/overall/{year}"
    print(f"  Fetching {url} ...", end=" ", flush=True)
    resp = session.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    data = parse_standings_page(resp.text, year)
    print(f"OK ({data['num_teams']} teams, winner: {data['standings'][0]['team']} "
          f"{data['standings'][0]['total_pts']}pts)")
    return data


def parse_live_category_breakdown(soup) -> dict:
    """
    Parse the per-category breakdown tables ("Batting Breakdown" /
    "Pitching Breakdown") on the live standings page.

    The live page renders each breakdown as a leaf table containing repeated
    sections:
        Team | <CAT> | Pts | Dif      (header row)
        <team> | <value> | <pts> | <dif>   (one row per team)

    Returns {cat_name: [[team, value], ...]} sorted best-first (page order),
    matching the schema of the historical standings_{year}.json files that
    standings_context consumes. Empty dict if no breakdown tables found.
    """
    categories: dict[str, list] = {}
    known_cats = set(CATEGORIES)

    for table in soup.find_all("table"):
        if table.find("table") is not None:
            continue  # skip wrapper tables; only parse leaf tables
        current_cat = None
        for tr in table.find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            if len(cells) >= 4 and cells[0] == "Team" and "Pts" in cells and "Dif" in cells:
                cat = cells[1]
                current_cat = cat if cat in known_cats else None
                if current_cat and current_cat not in categories:
                    categories[current_cat] = []
                continue
            if current_cat is None or len(cells) < 3:
                continue
            team = cells[0].strip()
            try:
                value = float(cells[1].replace(",", ""))
            except (ValueError, AttributeError):
                continue
            if team:
                categories[current_cat].append([team, value])

    # Drop any category that came back empty
    return {k: v for k, v in categories.items() if v}


def parse_live_standings(html: str) -> dict:
    """
    Parse the CURRENT-season overall standings page.

    The live page renders the overall grid as a server-side table with header
    "Rank | Team | Batting | Pitching | Total | Dif | Behind" (the archived-year
    parser in parse_standings_page does not match this markup). Robust to
    multi-word team names and ties.

    Returns:
        {
          "standings":  [ {rank, team, batting_pts, pitching_pts, total_pts}, ... ],
          "by_team":    { team: {rank, points, batting_pts, pitching_pts} },
          "num_teams":  int,
          "categories": { cat: [[team, value], ...] }  (best-first; may be {}),
        }
        Empty standings list if the overall table can't be found.
    """
    soup = BeautifulSoup(html, "html.parser")

    def _num(s: str):
        try:
            return float(s.replace(",", "").strip())
        except (ValueError, AttributeError):
            return None

    overall = None
    for table in soup.find_all("table"):
        head = " ".join(table.get_text(" ", strip=True).split()[:6]).lower()
        if "rank" in head and "team" in head and "total" in head:
            overall = table
            break
    if overall is None:
        return {"standings": [], "by_team": {}, "num_teams": 0, "categories": {}}

    rows = []
    for tr in overall.find_all("tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
        if len(cells) < 5:
            continue
        rank = cells[0].strip()
        if not rank.isdigit():
            continue  # header / spacer row
        # Cells: rank, team, batting, pitching, total, [dif, behind]
        team = cells[1].strip()
        batting = _num(cells[2])
        pitching = _num(cells[3])
        total = _num(cells[4])
        if not team or total is None:
            continue
        rows.append({
            "rank": int(rank), "team": team,
            "batting_pts": batting, "pitching_pts": pitching,
            "total_pts": total,
        })

    by_team = {r["team"]: {"rank": r["rank"], "points": r["total_pts"],
                           "batting_pts": r["batting_pts"], "pitching_pts": r["pitching_pts"]}
               for r in rows}
    categories = parse_live_category_breakdown(soup)
    return {"standings": rows, "by_team": by_team, "num_teams": len(rows),
            "categories": categories}


def fetch_live_standings(session: requests.Session, year: int) -> dict:
    """Fetch + parse the current-season overall standings using an authenticated
    session (the live page requires login). Returns parse_live_standings()'s dict."""
    url = f"{BASE_URL}/standings/overall/{year}"
    resp = session.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return parse_live_standings(resp.text)


def save_live_standings(parsed: dict, year: int) -> Path:
    """
    Persist current standings to data/league_history/standings_{year}.json
    in the SAME schema as the historical files (year / num_teams / standings /
    categories), plus the live-only by_team convenience map, so
    standings_context and the SGP engine can consume the current season
    unchanged.

    If the live parse produced no per-category breakdown, any `categories`
    key already present in the file is PRESERVED (stale categories beat no
    categories) and a loud warning is printed.
    """
    LEAGUE_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    out = LEAGUE_HISTORY_DIR / f"standings_{year}.json"

    doc = {
        "year":       year,
        "num_teams":  parsed.get("num_teams", 0),
        "standings":  parsed.get("standings", []),
        "by_team":    parsed.get("by_team", {}),
        "categories": parsed.get("categories") or {},
        # When the scrape ran. The season forecast measures the elapsed
        # season and checks input dates against this (file mtime otherwise).
        "scraped_at": datetime.now().isoformat(timespec="seconds"),
    }

    if not doc["categories"] and out.exists():
        try:
            old = json.loads(out.read_text())
            old_cats = old.get("categories") or {}
            if old_cats:
                doc["categories"] = old_cats
                print(f"[standings] WARNING: live category breakdown parse came back "
                      f"empty for {year}; preserving the previous categories snapshot "
                      f"in {out.name} (values may be stale).")
        except Exception as exc:
            print(f"[standings] WARNING: could not read existing {out.name} to "
                  f"preserve categories: {exc}")
    if not doc["categories"]:
        print(f"[standings] WARNING: standings_{year}.json written WITHOUT a "
              f"'categories' key -- standings-context and the YTD+ROS forecast "
              f"will be unavailable until a category scrape succeeds.")

    out.write_text(json.dumps(doc, indent=2))
    return out


def get_current_standings(year: int = current_year()) -> dict:
    """
    Convenience: read CBS cookies from the user's browser, fetch + parse the
    live overall standings, and cache them. Returns parse_live_standings()'s
    dict (empty standings on any failure). Used by forecast_snapshot.
    """
    try:
        import sys as _sys
        _ayrl = str(Path(__file__).resolve().parent.parent / "ayrl_tool")
        if _ayrl not in _sys.path:
            _sys.path.insert(0, _ayrl)
        from scraper import session_from_browser
        sess = session_from_browser()
        if not sess:
            return {"standings": [], "by_team": {}, "num_teams": 0}
        parsed = fetch_live_standings(sess, year)
        if parsed.get("num_teams"):
            save_live_standings(parsed, year)
        return parsed
    except Exception as exc:
        print(f"[standings] live fetch failed: {exc}")
        return {"standings": [], "by_team": {}, "num_teams": 0}


def compute_sgp_denominators(all_years: dict) -> dict:
    """
    DEPRECATED -- do not use to write sgp_denominators.json.

    This function uses a cruder method (first-to-last spread / n-1) and is
    kept only for reference. Use sgp_engine.calibrate_sgp_denominators() and
    sgp_engine.load_or_compute_denominators() instead -- they compute the
    average of ALL adjacent-pair differences, which is more robust.

    The current data/league_history/sgp_denominators.json was produced by
    sgp_engine.calibrate_sgp_denominators() and must not be overwritten by
    this function.
    """
    cat_spreads = {cat: [] for cat in CATEGORIES}

    for year, data in all_years.items():
        cats = data["categories"]
        for cat in CATEGORIES:
            if cat not in cats:
                continue
            rows = cats[cat]
            if len(rows) < 2:
                continue
            values = [r["value"] for r in rows]
            # For ERA and WHIP: lower is better (rows already sorted best-first)
            if cat in ("ERA", "WHIP"):
                spread = values[-1] - values[0]  # positive: last minus first
            else:
                spread = values[0] - values[-1]  # positive: first minus last
            n = len(rows)
            per_place = spread / (n - 1)
            cat_spreads[cat].append(per_place)

    denominators = {}
    for cat, spreads in cat_spreads.items():
        if spreads:
            denominators[cat] = round(sum(spreads) / len(spreads), 4)
        else:
            denominators[cat] = None

    return denominators


def main():
    years = list(range(2021, current_year()))
    LEAGUE_HISTORY_DIR.mkdir(parents=True, exist_ok=True)

    session = requests.Session()
    all_years = {}

    print("Scraping AYRL historical standings from CBS Sports...")
    for year in years:
        try:
            data = fetch_year(session, year)
            all_years[year] = data

            out_path = LEAGUE_HISTORY_DIR / f"standings_{year}.json"
            with open(out_path, "w") as f:
                json.dump(data, f, indent=2)
            print(f"  Saved -> {out_path}")

            time.sleep(0.4)  # be polite
        except Exception as e:
            print(f"  ERROR fetching {year}: {e}")

    # SGP denominators are intentionally NOT recomputed here.
    # This script's compute_sgp_denominators() uses a cruder first-to-last spread
    # method and would overwrite the better calibration in sgp_denominators.json.
    #
    # To recalibrate SGP denominators from the standings data just saved, run:
    #   python3 sgp_engine.py
    # or call sgp_engine.load_or_compute_denominators(cache=False) from Python.
    # That uses the average of ALL adjacent-pair differences (more robust).


if __name__ == "__main__":
    main()
