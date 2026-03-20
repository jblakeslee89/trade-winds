"""
roster.py -- CBS Sports roster scraper for Phase 4A (roster audit).

Fetches the active roster for every AYRL team and caches it to
data/rosters/rosters_{year}.json.

Each team's roster is a list of player dicts:
  {
    "player_name": "Mike Trout",
    "position":    "OF",
    "mlb_team":    "LAA",
    "on_il":       False,
  }

The scraper reuses the authenticated requests.Session from
ayrl_tool/scraper.py (same CBS login flow).

CBS roster URL pattern:
  https://ayrl.baseball.cbssports.com/teams/{team_id}/roster/sortable/points
We first fetch the standings page to discover team IDs, then scrape each
team's roster page.

Public API:
  fetch_all_rosters(session, year) -> dict[str, list[dict]]
  load_rosters(year)               -> dict[str, list[dict]] | None
  save_rosters(rosters, year)      -> Path
  get_roster(team, year)           -> list[dict]
"""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser  # used by _RosterParser
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BASE_DIR   = Path(__file__).parent
DATA_DIR   = BASE_DIR / "data"
ROSTER_DIR = DATA_DIR / "rosters"

CBS_BASE = "https://ayrl.baseball.cbssports.com"
TEAMS_URL = f"{CBS_BASE}/standings"


# ---------------------------------------------------------------------------
# HTML helpers
# ---------------------------------------------------------------------------

def _strip_html(text: str) -> str:
    """Remove any inline HTML tags that leak through the parser."""
    return re.sub(r"<[^>]+>", "", text).strip()


# ---------------------------------------------------------------------------
# Team discovery
# ---------------------------------------------------------------------------

def _fetch_team_ids(session) -> dict[str, int]:
    """
    Scrape the AYRL standings page to discover team names and their numeric IDs.

    CBS uses URLs like /teams/123/roster/... so we extract the ID from
    team profile links on the standings page.

    Returns:
        dict mapping team_name -> team_id (int)
    """
    try:
        resp = session.get(TEAMS_URL, timeout=20)
        resp.raise_for_status()
        html = resp.text
    except Exception as exc:
        raise RuntimeError(f"Could not load standings page: {exc}") from exc

    # Extract team links: href="/teams/123" or "/teams/123/..."
    teams: dict[str, int] = {}
    # Pattern: href="/teams/{id}" with team name as link text
    # Also try: href="/teams/{id}/roster"
    for m in re.finditer(r'href=["\'](?:/teams/|/[^"\']*?/teams/)(\d+)(?:/[^"\']*)?["\'][^>]*>([^<]+)', html):
        tid   = int(m.group(1))
        tname = _strip_html(m.group(2)).strip()
        if tname and tid not in teams.values():
            teams[tname] = tid

    return teams


# ---------------------------------------------------------------------------
# Roster page parser
# ---------------------------------------------------------------------------

_POS_RE = re.compile(
    r"\b(C|1B|2B|3B|SS|LF|CF|RF|OF|DH|UT|IF|SP|RP|CL|P)\b",
    re.IGNORECASE,
)

_MLB_TEAM_RE = re.compile(r"\b([A-Z]{2,3})\b")

# CBS roster page "Player Name POS • TEAM" or "Player Name POS MLB-TEAM"
_PLAYER_LINE_RE = re.compile(
    r"^(.+?)\s+([\w,/]+)\s+[•·\-]\s*([A-Z]{2,3})\s*$"
)


class _RosterParser(HTMLParser):
    """
    Parses a CBS roster page.

    Each player row typically looks like one of:
      <td>Mike Trout OF • LAA</td>
      <td>Mike Trout</td><td>OF</td><td>LAA</td>
    We capture both formats.
    """

    def __init__(self):
        super().__init__()
        self._in_td = False
        self._current_row: list[str] = []
        self._current_cell: list[str] = []
        self._on_il = False   # track if current row is marked as IL
        self.players: list[dict] = []
        self._rows: list[list[str]] = []

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        if tag == "tr":
            self._current_row = []
            # CBS marks IR players with class containing "ir" or "il"
            cls = attr_dict.get("class", "").lower()
            self._on_il = "ir" in cls or "il" in cls
        elif tag == "td":
            self._in_td = True
            self._current_cell = []
        elif tag == "br" and self._in_td:
            self._current_cell.append(" ")

    def handle_endtag(self, tag):
        if tag == "tr":
            if self._current_row:
                self._rows.append((self._current_row[:], self._on_il))
            self._on_il = False
        elif tag == "td":
            self._in_td = False
            self._current_row.append("".join(self._current_cell).strip())
            self._current_cell = []

    def handle_data(self, data):
        if self._in_td:
            self._current_cell.append(data)

    def handle_entityref(self, name):
        if self._in_td:
            entities = {"amp": "&", "lt": "<", "gt": ">", "nbsp": " ", "quot": '"'}
            self._current_cell.append(entities.get(name, ""))

    def handle_charref(self, name):
        if self._in_td:
            try:
                ch = chr(int(name[1:], 16) if name.startswith("x") else int(name))
                self._current_cell.append(ch)
            except (ValueError, OverflowError):
                pass

    def parse_players(self) -> list[dict]:
        """Convert collected rows into player dicts."""
        players = []
        for row, on_il in self._rows:
            if not row:
                continue

            player_name = None
            position    = None
            mlb_team    = None

            # Try combined "Name POS • TEAM" in first cell
            first = _strip_html(row[0]).strip() if row else ""
            m = _PLAYER_LINE_RE.match(first)
            if m:
                player_name = m.group(1).strip()
                position    = m.group(2).strip().upper()
                mlb_team    = m.group(3).strip().upper()
            else:
                # Multi-cell format: [Name, POS, MLB_TEAM, ...]
                # or [Name, "POS • TEAM"] etc.
                if row:
                    player_name = _strip_html(row[0]).strip()
                if len(row) > 1:
                    pos_cell = _strip_html(row[1]).strip().upper()
                    pm = _POS_RE.search(pos_cell)
                    if pm:
                        position = pm.group(0).upper()
                if len(row) > 2:
                    team_cell = _strip_html(row[2]).strip().upper()
                    tm = _MLB_TEAM_RE.search(team_cell)
                    if tm:
                        mlb_team = tm.group(0)

            # Skip header rows and empty rows
            if not player_name:
                continue
            skip_names = {"player", "name", "pos", "team", "status", ""}
            if player_name.lower() in skip_names:
                continue
            # Skip rows where the "player name" looks like a stat header
            if re.match(r"^[A-Z]{1,4}$", player_name):
                continue

            players.append({
                "player_name": player_name,
                "position":    position or "",
                "mlb_team":    mlb_team or "",
                "on_il":       on_il,
            })

        return players


def _fetch_team_roster(session, team_id: int) -> list[dict]:
    """
    Fetch and parse the roster for one team by its CBS numeric ID.

    Tries both /roster/sortable/points and /roster/sortable/default
    as fallbacks.
    """
    for suffix in ("/roster/sortable/points", "/roster", "/roster/sortable/default"):
        url = f"{CBS_BASE}/teams/{team_id}{suffix}"
        try:
            resp = session.get(url, timeout=20)
            if resp.status_code != 200:
                continue
            parser = _RosterParser()
            parser.feed(resp.text)
            players = parser.parse_players()
            if players:
                return players
        except Exception:
            continue

    return []


# ---------------------------------------------------------------------------
# Alternative: scrape from team list page (no individual team IDs needed)
# ---------------------------------------------------------------------------

def _fetch_rosters_from_standings(session) -> dict[str, list[dict]]:
    """
    Parse the standings page for team links, then fetch each team's roster.

    Returns dict: team_name -> list of player dicts.
    """
    team_ids = _fetch_team_ids(session)
    if not team_ids:
        return {}

    rosters: dict[str, list[dict]] = {}
    for team_name, team_id in sorted(team_ids.items()):
        players = _fetch_team_roster(session, team_id)
        if players:
            rosters[team_name] = players

    return rosters


# ---------------------------------------------------------------------------
# Fallback: transactions-based roster reconstruction
# ---------------------------------------------------------------------------

def _reconstruct_rosters_from_transactions(year: int) -> dict[str, list[dict]]:
    """
    Reconstruct approximate rosters by replaying the saved transaction history.

    This is a fallback when the CBS roster pages are inaccessible or return
    no data. It replays Add/Drop/IL/Trade moves from the stored JSON and
    returns the approximate current roster state for each team.

    The result is less accurate than a live scrape (does not reflect late
    breaking transactions not yet saved), but useful for offline testing and
    as a graceful degradation path.

    Returns:
        dict team_name -> list of {player_name, position, mlb_team, on_il}
    """
    try:
        sys.path.insert(0, str(BASE_DIR))
        from bid_history import load_raw_transactions
        txns = load_raw_transactions(years=[year])
    except Exception:
        return {}

    if not txns:
        return {}

    # Track each team's active roster as a dict keyed by player_name
    rosters: dict[str, dict[str, dict]] = {}

    # Sort by date so we replay in chronological order.
    # Transactions with unparseable or missing dates sort to the front (datetime.min).
    from datetime import datetime as _dt
    _DT_MIN = _dt.min  # sentinel for undatable transactions

    def _dt_key(tx):
        dt = tx.get("date_dt")
        if isinstance(dt, str):
            try:
                return _dt.fromisoformat(dt)
            except ValueError:
                return _DT_MIN
        if isinstance(dt, _dt):
            return dt
        return _DT_MIN

    for tx in sorted(txns, key=_dt_key):
        team = tx.get("team", "")
        if not team:
            continue
        if team not in rosters:
            rosters[team] = {}

        for p in tx.get("players", []):
            name   = p.get("player_name", "")
            pos    = p.get("position", "")
            mteam  = p.get("mlb_team", "")
            action = p.get("action_type", "")

            if not name:
                continue

            if action == "Add":
                rosters[team][name] = {
                    "player_name": name,
                    "position":    pos,
                    "mlb_team":    mteam,
                    "on_il":       False,
                }
            elif action == "Drop":
                rosters[team].pop(name, None)
            elif action == "IL":
                # Player moved to IL slot (stays on roster)
                if name in rosters[team]:
                    rosters[team][name]["on_il"] = True
            elif action == "Activated":
                if name in rosters[team]:
                    rosters[team][name]["on_il"] = False
            elif action == "Trade":
                # Player arrives via trade from p.get("traded_from")
                rosters[team][name] = {
                    "player_name": name,
                    "position":    pos,
                    "mlb_team":    mteam,
                    "on_il":       False,
                }
                # Remove from the trading-away team if known
                from_team = p.get("traded_from", "")
                if from_team and from_team in rosters:
                    rosters[from_team].pop(name, None)

    return {team: list(players.values()) for team, players in rosters.items() if players}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def fetch_all_rosters(session, year: int) -> dict[str, list[dict]]:
    """
    Fetch live rosters for all AYRL teams from CBS Sports.

    Args:
        session: authenticated requests.Session (from ayrl_tool/scraper.py login())
        year:    current season year (used for caching only)

    Returns:
        dict: team_name (str) -> list of player dicts
              Each player dict: {player_name, position, mlb_team, on_il}

    Raises:
        RuntimeError if the standings page cannot be loaded.
    """
    rosters = _fetch_rosters_from_standings(session)

    # Fallback to transaction replay if live scrape returned nothing
    if not rosters:
        rosters = _reconstruct_rosters_from_transactions(year)

    return rosters


def save_rosters(rosters: dict[str, list[dict]], year: int) -> Path:
    """
    Persist rosters to data/rosters/rosters_{year}.json.

    Args:
        rosters: dict from fetch_all_rosters()
        year:    season year (used in filename)

    Returns:
        Path to the saved file.
    """
    ROSTER_DIR.mkdir(parents=True, exist_ok=True)
    out = ROSTER_DIR / f"rosters_{year}.json"
    with open(out, "w") as f:
        json.dump(rosters, f, indent=2)
    return out


def load_rosters(year: int) -> Optional[dict[str, list[dict]]]:
    """
    Load cached rosters from data/rosters/rosters_{year}.json.

    Returns None if no file exists for that year.
    """
    path = ROSTER_DIR / f"rosters_{year}.json"
    if not path.exists():
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def get_roster(team: str, year: int) -> list[dict]:
    """
    Return the cached roster for a single team.

    Args:
        team: team name (exact match, case-insensitive)
        year: season year

    Returns:
        List of player dicts, or [] if no data available.
    """
    rosters = load_rosters(year)
    if not rosters:
        return []
    team_lower = team.lower().strip()
    for name, players in rosters.items():
        if name.lower().strip() == team_lower:
            return players
    return []


# ---------------------------------------------------------------------------
# CBS available / free-agent players
# ---------------------------------------------------------------------------

_AVAILABLE_URLS = [
    f"{CBS_BASE}/players/available?print_rows=9999",
    f"{CBS_BASE}/available?print_rows=9999",
    f"{CBS_BASE}/players?status=available&print_rows=9999",
]


def fetch_available_players(session, year: int = 2026) -> list[dict]:
    """
    Scrape the CBS available players page for AYRL.

    Tries multiple URL patterns (CBS has changed their URL scheme over
    the years). Reuses the same HTMLParser approach as the roster scraper.

    Args:
        session: authenticated requests.Session (from scraper.login)
        year:    season year (for cache filename)

    Returns:
        list of player dicts: {player_name, position, mlb_team, on_il}
        Empty list on failure.
    """
    html = None

    for url in _AVAILABLE_URLS:
        try:
            resp = session.get(url, timeout=30)
            if resp.status_code == 200 and len(resp.text) > 500:
                html = resp.text
                print(f"[available] Loaded available players from {url}")
                break
        except Exception:
            continue

    if html is None:
        print("[available] Could not load available players page from CBS.")
        return []

    parser = _RosterParser()
    parser.feed(html)
    players = parser.parse_players()

    print(f"[available] Parsed {len(players)} available players")
    return players


def save_available_players(players: list[dict], year: int) -> Path:
    """Cache available players to data/rosters/available_{year}.json."""
    ROSTER_DIR.mkdir(parents=True, exist_ok=True)
    out = ROSTER_DIR / f"available_{year}.json"
    with open(out, "w") as f:
        json.dump(players, f, indent=2)
    print(f"[available] Saved {len(players)} players to {out}")
    return out


def load_available_players(year: int) -> Optional[list[dict]]:
    """Load cached available players. Returns None if no cache exists."""
    path = ROSTER_DIR / f"available_{year}.json"
    if not path.exists():
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Fetch AYRL rosters from CBS Sports")
    parser.add_argument("--year", type=int, default=2025)
    parser.add_argument(
        "--offline", action="store_true",
        help="Reconstruct rosters from saved transaction history (no CBS login required)"
    )
    args = parser.parse_args()

    if args.offline:
        print(f"Reconstructing rosters from {args.year} transaction history...")
        rosters = _reconstruct_rosters_from_transactions(args.year)
    else:
        # Requires credentials from ~/.ayrl_tool_config.json
        import json as _json
        config_path = Path.home() / ".ayrl_tool_config.json"
        if not config_path.exists():
            print("No ~/.ayrl_tool_config.json found. Run the AYRL tool first to save credentials.")
            sys.exit(1)

        with open(config_path) as cf:
            cfg = _json.load(cf)
        username = cfg.get("username", "")
        password = cfg.get("password", "")
        if not username or not password:
            print("No credentials in config. Run the AYRL tool to save them.")
            sys.exit(1)

        # Add ayrl_tool to path for the scraper
        ayrl_dir = str(BASE_DIR.parent / "ayrl_tool")
        if ayrl_dir not in sys.path:
            sys.path.insert(0, ayrl_dir)
        from scraper import login
        print("Logging into CBS Sports...")
        session = login(username, password)
        print("Fetching rosters...")
        rosters = fetch_all_rosters(session, args.year)

    if not rosters:
        print("No roster data found.")
        sys.exit(1)

    out_path = save_rosters(rosters, args.year)
    print(f"Saved to {out_path}")
    print(f"\nTeams found: {len(rosters)}")
    for team, players in sorted(rosters.items()):
        il_count = sum(1 for p in players if p.get("on_il"))
        print(f"  {team:30s} {len(players):2d} players  ({il_count} on IL)")
