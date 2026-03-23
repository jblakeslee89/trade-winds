"""
closer_monkey.py -- Closer Monkey scraper and closer role intelligence.

Scrapes two pages from closermonkey.com:
  1. Depth Chart: per-team closer hierarchy (closer, 1st-in-line, 2nd-in-line)
  2. Rankings: ranked list of top relievers for saves + sleepers + injury stashes

Data is cached locally with a configurable TTL (default 12 hours).

Usage:
    from closer_monkey import get_closer_data, get_closer_role
    data = get_closer_data()             # fetches/caches automatically
    role = get_closer_role("Edwin Diaz") # -> CloserRole(rank=2, role="Closer", ...)
"""

from __future__ import annotations

import json
import re
import time
import warnings
from dataclasses import dataclass, asdict
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

import requests

from projections import _normalize_input_name

BASE_DIR = Path(__file__).parent
CACHE_DIR = BASE_DIR / "data" / "closer_monkey"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

DEPTH_CHART_CACHE = CACHE_DIR / "depth_chart.json"
RANKINGS_CACHE = CACHE_DIR / "rankings.json"
CACHE_TTL_HOURS = 12

# ── Closer Monkey URLs ───────────────────────────────────────────────────────
# The depth chart URL follows a pattern: /test/YYYY/MM/DD/updated-closer-depth-chart/
# The rankings URL: /test/YYYY/MM/DD/updated-closer-monkey-rankings-M-DD-YYYY/
# We find the latest by scraping the homepage for article links.

HOMEPAGE_URL = "https://closermonkey.com"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

# ── Team abbreviation mapping (Closer Monkey -> Fangraphs) ──────────────────
# Closer Monkey uses some shorter abbreviations than Fangraphs.
_CM_TO_FG: dict[str, str] = {
    "KC":  "KCR",
    "SD":  "SDP",
    "SF":  "SFG",
    "TB":  "TBR",
    "WAS": "WSN",
    "CWS": "CHW",  # in case they switch to CWS
}

def _normalize_team(cm_abbrev: str) -> str:
    """Convert a Closer Monkey team abbreviation to Fangraphs convention."""
    return _CM_TO_FG.get(cm_abbrev, cm_abbrev)


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class TeamCloserDepth:
    """Closer depth chart for one MLB team."""
    team: str               # team abbreviation (e.g. "NYY")
    closer: str             # current closer
    first_in_line: str      # next up if closer loses job
    second_in_line: str     # third option
    committee: bool = False # True if closer-by-committee situation

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> TeamCloserDepth:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class CloserRole:
    """A player's closer role information from Closer Monkey."""
    player_name: str
    rank: int = 0              # overall ranking (1 = top closer, 0 = unranked)
    role: str = ""             # "Closer", "1st in Line", "2nd in Line", "Sleeper", "IL Stash"
    team: str = ""             # team abbreviation
    committee: bool = False    # team runs a committee
    notes: str = ""            # any status notes (e.g. "Opening season on injured list")

    def to_dict(self) -> dict:
        return asdict(self)


# ── Homepage scraper (find latest article URLs) ──────────────────────────────

class _LinkParser(HTMLParser):
    """Extract article links from the Closer Monkey homepage."""
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []  # (url, text)
        self._current_href = ""
        self._capture = False
        self._text = ""

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href", "")
            if "/test/" in href or "closermonkey.com" in href:
                self._current_href = href
                self._capture = True
                self._text = ""

    def handle_data(self, data):
        if self._capture:
            self._text += data

    def handle_endtag(self, tag):
        if tag == "a" and self._capture:
            self._capture = False
            if self._current_href and self._text.strip():
                self.links.append((self._current_href, self._text.strip()))


def _find_latest_urls() -> tuple[str | None, str | None]:
    """
    Scrape the homepage to find the latest depth chart and rankings URLs.
    Returns (depth_chart_url, rankings_url).
    """
    try:
        resp = requests.get(HOMEPAGE_URL, headers={"User-Agent": USER_AGENT}, timeout=15)
        resp.raise_for_status()
    except Exception as e:
        warnings.warn(f"[closer_monkey] Failed to fetch homepage: {e}")
        return None, None

    parser = _LinkParser()
    parser.feed(resp.text)

    depth_url = None
    rankings_url = None

    for url, text in parser.links:
        text_lower = text.lower()
        if "depth chart" in text_lower and depth_url is None:
            depth_url = url
        if "ranking" in text_lower and rankings_url is None:
            rankings_url = url

    return depth_url, rankings_url


# ── Depth Chart parser ────────────────────────────────────────────────────────

class _TableParser(HTMLParser):
    """Parse HTML tables from a Closer Monkey article."""
    def __init__(self):
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._current_row: list[str] = []
        self._current_cell = ""
        self._current_table: list[list[str]] = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._in_table = True
            self._current_table = []
        elif tag == "tr" and self._in_table:
            self._in_row = True
            self._current_row = []
        elif tag in ("td", "th") and self._in_row:
            self._in_cell = True
            self._current_cell = ""

    def handle_data(self, data):
        if self._in_cell:
            self._current_cell += data

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._current_row.append(self._current_cell.strip())
        elif tag == "tr" and self._in_row:
            self._in_row = False
            if self._current_row:
                self._current_table.append(self._current_row)
        elif tag == "table" and self._in_table:
            self._in_table = False
            if self._current_table:
                self.tables.append(self._current_table)


def _parse_depth_chart(html: str) -> list[TeamCloserDepth]:
    """Parse the depth chart page into TeamCloserDepth objects."""
    parser = _TableParser()
    parser.feed(html)

    results: list[TeamCloserDepth] = []

    for table in parser.tables:
        for row in table:
            if not row or len(row) < 4:
                continue

            # The table has AL + NL side by side: 10 columns per row.
            # Columns: Team, Closer, 1st, 2nd, Updated, Team, Closer, 1st, 2nd, Updated
            # Process in chunks of 5
            chunks = []
            for i in range(0, len(row), 5):
                chunk = row[i:i+5]
                if len(chunk) >= 4:
                    chunks.append(chunk)

            # If no 5-col chunks found, treat whole row as one team (4 cols)
            if not chunks:
                chunks = [row[:4]]

            for chunk in chunks:
                team = chunk[0].strip()
                closer = chunk[1].strip()
                first = chunk[2].strip() if len(chunk) > 2 else ""
                second = chunk[3].strip() if len(chunk) > 3 else ""

                # Skip headers, division labels, empty rows, cookie table
                if not team or len(team) > 5 or team.lower() in (
                    "al east", "al central", "al west",
                    "nl east", "nl central", "nl west",
                    "updated", "team", "", "cookie",
                ):
                    continue
                if closer.lower() in ("closer", "duration"):
                    continue

                # Detect committee situations
                committee = False
                for cell in chunk:
                    if "*" in cell or "committee" in cell.lower():
                        committee = True
                        break

                # Clean asterisks (can appear leading or trailing)
                team = team.strip("*").strip()
                closer = closer.strip("*").strip()
                first = first.strip("*").strip()
                second = second.strip("*").strip()

                results.append(TeamCloserDepth(
                    team=_normalize_team(team),
                    closer=closer,
                    first_in_line=first,
                    second_in_line=second,
                    committee=committee,
                ))

    return results


# ── Rankings parser ───────────────────────────────────────────────────────────

def _parse_rankings(html: str) -> tuple[list[dict], list[dict], list[dict]]:
    """
    Parse the rankings page.
    Returns (ranked_closers, sleepers, injury_stashes).
    Each is a list of dicts with keys: rank, name, notes.
    """
    # Try table-based parsing first
    parser = _TableParser()
    parser.feed(html)

    ranked: list[dict] = []
    sleepers: list[dict] = []
    stashes: list[dict] = []

    # Parse ranked table
    for table in parser.tables:
        for row in table:
            if not row or len(row) < 2:
                continue
            # Try to extract rank + name
            rank_str = row[0].strip().rstrip(".")
            name = row[1].strip() if len(row) > 1 else ""
            notes = row[2].strip() if len(row) > 2 else ""

            if not name or rank_str.lower() in ("rank", "#", ""):
                continue

            try:
                rank = int(rank_str)
            except ValueError:
                continue

            ranked.append({"rank": rank, "name": name, "notes": notes})

    # Also try to find sleepers/stashes via text patterns in the HTML
    # These are often in list format, not tables
    sleeper_section = False
    stash_section = False

    # Simple line-based parsing for non-table sections
    for line in html.split("\n"):
        line_lower = line.lower()
        if "sleeper" in line_lower and "save" in line_lower:
            sleeper_section = True
            stash_section = False
            continue
        if "injury" in line_lower and "stash" in line_lower:
            stash_section = True
            sleeper_section = False
            continue
        if any(x in line_lower for x in ["<h2", "<h3", "ranking"]) and (sleeper_section or stash_section):
            sleeper_section = False
            stash_section = False
            continue

        # Extract player names from list items
        if sleeper_section or stash_section:
            # Look for <li> content or plain text with player names
            name_match = re.search(r">([A-Z][a-z]+ [A-Z][A-Za-z'.]+(?:\s+Jr\.?)?)", line)
            if not name_match:
                # Try stripping tags
                clean = re.sub(r"<[^>]+>", "", line).strip()
                if clean and len(clean) > 3 and not clean.startswith("<"):
                    # Check if it looks like "Name (TEAM)" or just "Name"
                    parts = re.match(r"^([A-Z].+?)(?:\s*\((\w+)\))?$", clean)
                    if parts:
                        name = parts.group(1).strip()
                        if len(name) > 3 and " " in name:
                            entry = {"name": name, "notes": ""}
                            if sleeper_section:
                                sleepers.append(entry)
                            else:
                                stashes.append(entry)
            else:
                name = name_match.group(1).strip()
                entry = {"name": name, "notes": ""}
                if sleeper_section:
                    sleepers.append(entry)
                else:
                    stashes.append(entry)

    return ranked, sleepers, stashes


# ── Main fetch + cache logic ─────────────────────────────────────────────────

def fetch_closer_data(force: bool = False) -> dict:
    """
    Fetch closer depth chart and rankings from Closer Monkey.
    Returns a dict with keys:
        depth_chart: list of TeamCloserDepth dicts
        rankings: list of {rank, name, notes}
        sleepers: list of {name, notes}
        injury_stashes: list of {name, notes}
        fetched_at: ISO timestamp
        depth_chart_url: str
        rankings_url: str
    """
    # Check cache
    if not force and DEPTH_CHART_CACHE.exists():
        age_hours = (time.time() - DEPTH_CHART_CACHE.stat().st_mtime) / 3600
        if age_hours < CACHE_TTL_HOURS:
            try:
                with open(DEPTH_CHART_CACHE) as f:
                    cached = json.load(f)
                return cached
            except Exception:
                pass

    print("[closer_monkey] Fetching latest data from closermonkey.com...")

    depth_url, rankings_url = _find_latest_urls()
    headers = {"User-Agent": USER_AGENT}

    result: dict = {
        "depth_chart": [],
        "rankings": [],
        "sleepers": [],
        "injury_stashes": [],
        "fetched_at": "",
        "depth_chart_url": depth_url or "",
        "rankings_url": rankings_url or "",
    }

    # Fetch depth chart
    if depth_url:
        try:
            resp = requests.get(depth_url, headers=headers, timeout=15)
            resp.raise_for_status()
            depth_list = _parse_depth_chart(resp.text)
            result["depth_chart"] = [d.to_dict() for d in depth_list]
            print(f"[closer_monkey] Depth chart: {len(depth_list)} teams parsed.")
        except Exception as e:
            warnings.warn(f"[closer_monkey] Depth chart fetch failed: {e}")

    # Fetch rankings
    if rankings_url:
        try:
            resp = requests.get(rankings_url, headers=headers, timeout=15)
            resp.raise_for_status()
            ranked, sleepers, stashes = _parse_rankings(resp.text)
            result["rankings"] = ranked
            result["sleepers"] = sleepers
            result["injury_stashes"] = stashes
            print(
                f"[closer_monkey] Rankings: {len(ranked)} ranked, "
                f"{len(sleepers)} sleepers, {len(stashes)} stashes."
            )
        except Exception as e:
            warnings.warn(f"[closer_monkey] Rankings fetch failed: {e}")

    from datetime import datetime
    result["fetched_at"] = datetime.now().isoformat()

    # Only cache if we got real data (avoid caching empty results for 12 hours)
    has_data = bool(result["depth_chart"] or result["rankings"])
    if has_data:
        try:
            with open(DEPTH_CHART_CACHE, "w") as f:
                json.dump(result, f, indent=2)
        except Exception:
            pass
    else:
        warnings.warn("[closer_monkey] No data fetched. Results will not be cached.")

    return result


def get_closer_data(force: bool = False) -> dict:
    """
    Get closer data (cached or fresh). Primary entry point.
    """
    return fetch_closer_data(force=force)


# ── Player lookup ─────────────────────────────────────────────────────────────

def _build_player_index(
    data: dict,
    eligible_teams: frozenset | set | None = None,
) -> dict[str, CloserRole]:
    """
    Build a normalized-name -> CloserRole lookup from closer data.

    Args:
        eligible_teams: if provided, only include players whose team is in this
                        set (Fangraphs abbreviations). Pass league_config
                        eligible_mlb_teams to filter to AYRL-eligible teams.
    """
    index: dict[str, CloserRole] = {}

    # From depth chart
    for entry in data.get("depth_chart", []):
        team = _normalize_team(entry.get("team", ""))
        # Normalize again here in case we're reading from an older cache
        # that predates the _parse_depth_chart normalization
        if eligible_teams and team not in eligible_teams:
            continue
        committee = entry.get("committee", False)

        for field, role_label in [
            ("closer", "Closer"),
            ("first_in_line", "1st in Line"),
            ("second_in_line", "2nd in Line"),
        ]:
            name = entry.get(field, "")
            if not name:
                continue
            norm = _normalize_input_name(name)
            if norm and norm not in index:
                index[norm] = CloserRole(
                    player_name=name,
                    role=role_label,
                    team=team,
                    committee=committee,
                )

    # From rankings (add rank, update existing entries)
    # Build a last-name lookup for depth chart entries that may only have
    # last names (e.g. "Jax" from depth chart, "Griffin Jax" from rankings)
    # or first-initial + last name (e.g. "E Diaz", "T Scott")
    _last_name_index: dict[str, str] = {}
    for norm_key, role_obj in index.items():
        parts = norm_key.split()
        if len(parts) == 1:
            # Single-word name from depth chart; index by that word
            _last_name_index[parts[0]] = norm_key
        elif len(parts) == 2 and len(parts[0]) == 1:
            # First-initial + last name (e.g. "e diaz"); index by last name
            # but only if that last name isn't already claimed
            if parts[1] not in _last_name_index:
                _last_name_index[parts[1]] = norm_key

    for r in data.get("rankings", []):
        name = r.get("name", "")
        norm = _normalize_input_name(name)
        if not norm:
            continue
        if norm in index:
            index[norm].rank = r.get("rank", 0)
            index[norm].notes = r.get("notes", "")
        else:
            # Check if a depth chart entry exists under just the last name
            last_name = norm.split()[-1] if " " in norm else ""
            if last_name and last_name in _last_name_index:
                # Merge: copy depth chart role info to the full-name entry,
                # and add rank from rankings
                old_key = _last_name_index[last_name]
                existing = index[old_key]
                index[norm] = CloserRole(
                    player_name=name,
                    rank=r.get("rank", 0),
                    role=existing.role,
                    team=existing.team,
                    committee=existing.committee,
                    notes=r.get("notes", ""),
                )
                # Also update the original short-name entry with the rank
                existing.rank = r.get("rank", 0)
                existing.notes = r.get("notes", "")
            else:
                index[norm] = CloserRole(
                    player_name=name,
                    rank=r.get("rank", 0),
                    role="Ranked",
                    notes=r.get("notes", ""),
                )

    # From sleepers
    for s in data.get("sleepers", []):
        name = s.get("name", "")
        norm = _normalize_input_name(name)
        if norm and norm not in index:
            index[norm] = CloserRole(
                player_name=name,
                role="Sleeper",
                notes=s.get("notes", ""),
            )

    # From injury stashes (filter out junk entries)
    _JUNK_WORDS = {"top", "relievers", "league", "american", "national", "thanks",
                   "statistical", "credits", "projections", "courtesy", "march",
                   "cookie", "sold"}
    for s in data.get("injury_stashes", []):
        name = s.get("name", "")
        # Skip entries that are clearly not player names
        if any(w in name.lower() for w in _JUNK_WORDS):
            continue
        norm = _normalize_input_name(name)
        if norm and norm not in index:
            index[norm] = CloserRole(
                player_name=name,
                role="IL Stash",
                notes=s.get("notes", ""),
            )

    return index


# Module-level caches for the player index
_player_index: dict[str, CloserRole] | None = None
_player_index_eligible: frozenset | set | None = None  # tracks which filter was used


def get_closer_role(
    player_name: str,
    eligible_teams: frozenset | set | None = None,
) -> CloserRole | None:
    """
    Look up a player's closer role from Closer Monkey data.
    Returns None if the player has no closer role.
    Uses cached data (fetches if needed).

    Args:
        eligible_teams: if provided, only returns roles for players on
                        eligible teams (Fangraphs abbreviations).
    """
    global _player_index, _player_index_eligible

    if _player_index is None or _player_index_eligible != eligible_teams:
        data = get_closer_data()
        _player_index = _build_player_index(data, eligible_teams=eligible_teams)
        _player_index_eligible = eligible_teams

    norm = _normalize_input_name(player_name)
    return _player_index.get(norm)


def invalidate_closer_cache():
    """Clear the module-level player index so next call re-fetches."""
    global _player_index, _player_index_eligible
    _player_index = None
    _player_index_eligible = None


def get_all_closer_roles(
    eligible_teams: frozenset | set | None = None,
) -> dict[str, CloserRole]:
    """
    Return the full normalized-name -> CloserRole index.

    Args:
        eligible_teams: if provided, only include players from these teams
                        (Fangraphs abbreviations). Pass
                        get_league_config(year).eligible_mlb_teams to filter
                        to AYRL-eligible teams only.
    """
    global _player_index, _player_index_eligible

    if _player_index is None or _player_index_eligible != eligible_teams:
        data = get_closer_data()
        _player_index = _build_player_index(data, eligible_teams=eligible_teams)
        _player_index_eligible = eligible_teams

    return _player_index


# ── CLI ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    data = fetch_closer_data(force=True)

    print("\n=== CLOSER DEPTH CHART ===\n")
    for entry in data["depth_chart"]:
        comm = " (committee)" if entry.get("committee") else ""
        print(
            f"  {entry['team']:4s}  "
            f"{entry['closer']:20s}  "
            f"{entry['first_in_line']:20s}  "
            f"{entry['second_in_line']}{comm}"
        )

    print(f"\n=== TOP CLOSERS ({len(data['rankings'])}) ===\n")
    for r in data["rankings"][:20]:
        notes = f"  ({r['notes']})" if r.get("notes") else ""
        print(f"  {r['rank']:>2d}. {r['name']}{notes}")

    if data["sleepers"]:
        print(f"\n=== SLEEPERS ({len(data['sleepers'])}) ===")
        for s in data["sleepers"]:
            print(f"  - {s['name']}")

    if data["injury_stashes"]:
        print(f"\n=== INJURY STASHES ({len(data['injury_stashes'])}) ===")
        for s in data["injury_stashes"]:
            print(f"  - {s['name']}")

    # Test lookup
    print("\n=== SAMPLE LOOKUPS ===\n")
    for name in ["Edwin Diaz", "Tanner Scott", "Garrett Whitlock", "Random Player"]:
        role = get_closer_role(name)
        if role:
            print(f"  {name}: rank={role.rank}, role={role.role}, team={role.team}")
        else:
            print(f"  {name}: no closer role")
