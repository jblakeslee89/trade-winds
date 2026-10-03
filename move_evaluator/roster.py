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
from league_config import current_year

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BASE_DIR   = Path(__file__).parent
DATA_DIR   = BASE_DIR / "data"
ROSTER_DIR = DATA_DIR / "rosters"

CBS_BASE = "https://ayrl.baseball.cbssports.com"
TEAMS_URL = f"{CBS_BASE}/standings"

# Debug: save raw HTML for diagnosis when scraper returns incomplete data
_DEBUG_DIR = DATA_DIR / "debug_html"


# ---------------------------------------------------------------------------
# HTML helpers
# ---------------------------------------------------------------------------

def _strip_html(text: str) -> str:
    """Remove any inline HTML tags that leak through the parser."""
    return re.sub(r"<[^>]+>", "", text).strip()


# ---------------------------------------------------------------------------
# Team discovery
# ---------------------------------------------------------------------------

def _save_debug_html(filename: str, html: str):
    """Save raw HTML for diagnostic purposes when scraping returns incomplete data."""
    try:
        _DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        (_DEBUG_DIR / filename).write_text(html, encoding="utf-8")
    except Exception:
        pass


class _TeamLinkParser(HTMLParser):
    """
    Extract team IDs and names from the standings page.

    Handles both direct text links and links with nested elements:
      <a href="/teams/123">Trade Winds</a>
      <a href="/teams/123"><span>Trade Winds</span></a>
    """

    def __init__(self):
        super().__init__()
        self._in_team_link = False
        self._current_tid: Optional[int] = None
        self._current_text: list[str] = []
        self.teams: dict[str, int] = {}

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href", "")
            m = re.search(r"/teams/(\d+)", href)
            if m:
                self._in_team_link = True
                self._current_tid = int(m.group(1))
                self._current_text = []

    def handle_endtag(self, tag):
        if tag == "a" and self._in_team_link:
            name = _strip_html("".join(self._current_text)).strip()
            tid = self._current_tid
            if name and tid is not None and tid not in self.teams.values():
                # Skip navigation-like text
                skip = {"roster", "schedule", "standings", "transactions",
                        "players", "home", "overview", "team"}
                if name.lower() not in skip and len(name) > 1:
                    self.teams[name] = tid
            self._in_team_link = False
            self._current_tid = None

    def handle_data(self, data):
        if self._in_team_link:
            self._current_text.append(data)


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

    _save_debug_html("standings.html", html)

    parser = _TeamLinkParser()
    parser.feed(html)
    teams = parser.teams

    if not teams:
        # Fallback: try regex approach for simpler HTML
        for m in re.finditer(r'href=["\'](?:/teams/|/[^"\']*?/teams/)(\d+)(?:/[^"\']*)?["\'][^>]*>([^<]+)', html):
            tid   = int(m.group(1))
            tname = _strip_html(m.group(2)).strip()
            if tname and tid not in teams.values():
                teams[tname] = tid

    print(f"[roster] Found {len(teams)} teams on standings page: {list(teams.keys())}")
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

    Handles multiple CBS HTML layouts:
      - Classic table:  <td>Mike Trout OF • LAA</td>
      - Multi-cell:     <td>Mike Trout</td><td>OF</td><td>LAA</td>
      - Link-wrapped:   <td><a href="/players/123">Mike Trout</a></td>
      - Span-wrapped:   <td><span class="playerName">Mike Trout</span> OF • LAA</td>

    Also collects text from <th> cells (CBS sometimes uses <th> for player rows).
    """

    def __init__(self):
        super().__init__()
        self._in_cell = False   # inside <td> or <th>
        self._current_row: list[str] = []
        self._current_cell: list[str] = []
        self._on_il = False   # track if current row is marked as IL
        self.players: list[dict] = []
        self._rows: list[list[str]] = []
        self._depth = 0       # nesting depth tracker

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        if tag == "tr":
            self._current_row = []
            # CBS marks IR players with class containing "ir" or "il"
            cls = attr_dict.get("class", "").lower()
            self._on_il = "ir" in cls or "il" in cls or "injured" in cls
        elif tag in ("td", "th"):
            self._in_cell = True
            self._current_cell = []
            self._depth = 0
        elif tag == "br" and self._in_cell:
            self._current_cell.append(" ")
        elif self._in_cell:
            self._depth += 1

    def handle_endtag(self, tag):
        if tag == "tr":
            if self._current_row:
                self._rows.append((self._current_row[:], self._on_il))
            self._on_il = False
        elif tag in ("td", "th"):
            self._in_cell = False
            self._current_row.append("".join(self._current_cell).strip())
            self._current_cell = []
            self._depth = 0
        elif self._in_cell and self._depth > 0:
            self._depth -= 1

    def handle_data(self, data):
        if self._in_cell:
            self._current_cell.append(data)

    def handle_entityref(self, name):
        if self._in_cell:
            entities = {"amp": "&", "lt": "<", "gt": ">", "nbsp": " ", "quot": '"'}
            self._current_cell.append(entities.get(name, ""))

    def handle_charref(self, name):
        if self._in_cell:
            try:
                ch = chr(int(name[1:], 16) if name.startswith("x") else int(name))
                self._current_cell.append(ch)
            except (ValueError, OverflowError):
                pass

    def parse_players(self) -> list[dict]:
        """Convert collected rows into player dicts."""
        players = []
        _skipped = []  # for debug logging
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

                # CBS sometimes puts "Name POS • TEAM" or "Name POS TEAM"
                # in the first cell without the bullet separator.
                # Try to split out position and team from the name.
                if player_name and not _PLAYER_LINE_RE.match(player_name):
                    # Check if name ends with known position + team pattern
                    split_m = re.match(
                        r"^(.+?)\s+((?:C|1B|2B|3B|SS|LF|CF|RF|OF|DH|UT|IF|SP|RP|CL|P)(?:[,/]\w+)*)\s+([A-Z]{2,3})\s*$",
                        player_name,
                    )
                    if split_m:
                        player_name = split_m.group(1).strip()
                        position    = split_m.group(2).strip().upper()
                        mlb_team    = split_m.group(3).strip().upper()

                if position is None and len(row) > 1:
                    pos_cell = _strip_html(row[1]).strip().upper()
                    pm = _POS_RE.search(pos_cell)
                    if pm:
                        position = pm.group(0).upper()
                        # Check for multi-position: "1B,2B,OF" or "SP,RP"
                        multi = re.findall(r"\b(?:C|1B|2B|3B|SS|LF|CF|RF|OF|DH|UT|IF|SP|RP|CL|P)\b", pos_cell)
                        if len(multi) > 1:
                            position = ",".join(multi)
                if mlb_team is None and len(row) > 2:
                    team_cell = _strip_html(row[2]).strip().upper()
                    tm = _MLB_TEAM_RE.search(team_cell)
                    if tm:
                        mlb_team = tm.group(0)

            # Skip header rows and empty rows
            if not player_name:
                continue
            skip_names = {"player", "name", "pos", "team", "status", "",
                          "total", "totals", "average", "averages", "cat",
                          "fantasy points", "points", "rank"}
            if player_name.lower() in skip_names:
                _skipped.append(("skip_name", player_name))
                continue
            # Skip rows where the "player name" looks like a stat header
            if re.match(r"^[A-Z]{1,4}$", player_name):
                _skipped.append(("stat_hdr", player_name))
                continue
            # Skip pure numeric values (stat totals)
            if re.match(r"^[\d.,%+-]+$", player_name):
                _skipped.append(("numeric", player_name))
                continue

            players.append({
                "player_name": player_name,
                "position":    position or "",
                "mlb_team":    mlb_team or "",
                "on_il":       on_il,
            })

        if _skipped:
            print(f"[roster] Parser: {len(players)} players accepted, "
                  f"{len(_skipped)} rows skipped, {len(self._rows)} total rows")
        return players


def _parse_roster_report(html: str) -> list[dict]:
    """
    Parse the CBS roster-report AJAX fragment.

    Player data lives in <a class='playerLink'>Name</a> followed by
    <span class='playerPositionAndTeam'>POS • TEAM</span>, inside
    <tr class="playerRow ..."> rows.

    Uses the shared _parse_player_links() parser.
    """
    return _parse_player_links(html)


def _fetch_team_roster(session, team_id: int, team_name: str = "") -> list[dict]:
    """
    Fetch and parse the roster for one team by its CBS numeric ID.

    CBS loads roster data via AJAX into rosterReportContainer. The actual
    player data comes from /teams/roster-report/{id}/roster/, not the
    main /teams/{id}/roster page (which is just a JS shell).
    """
    # Primary: use the AJAX roster-report endpoint (has actual player data)
    ajax_url = f"{CBS_BASE}/teams/roster-report/{team_id}/roster/"
    try:
        resp = session.get(ajax_url, timeout=20)
        if resp.status_code == 200:
            players = _parse_roster_report(resp.text)
            if players:
                print(f"[roster] {team_name or team_id}: {len(players)} players "
                      f"from roster-report")
                return players
    except Exception as exc:
        print(f"[roster] roster-report failed for {team_name or team_id}: {exc}")

    # Fallback: try the old table-based parsing on the main roster page
    best_players: list[dict] = []
    for suffix in ("/roster/sortable/points", "/roster", "/roster/sortable/default"):
        url = f"{CBS_BASE}/teams/{team_id}{suffix}"
        try:
            resp = session.get(url, timeout=20)
            if resp.status_code != 200:
                continue
            parser = _RosterParser()
            parser.feed(resp.text)
            players = parser.parse_players()
            if len(players) > len(best_players):
                best_players = players
            if len(players) >= 15:
                break
        except Exception:
            continue

    if best_players:
        print(f"[roster] {team_name or team_id}: {len(best_players)} players "
              f"from table parser (fallback)")

    # Save debug HTML if we still got too few players
    if len(best_players) < 15:
        safe_name = re.sub(r"[^a-zA-Z0-9_]", "_", team_name or str(team_id))
        try:
            _save_debug_html(f"roster_{safe_name}.html", resp.text)
        except Exception:
            pass
        print(f"[roster] WARNING: only {len(best_players)} players for "
              f"{team_name or team_id}; debug HTML saved")

    return best_players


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
        players = _fetch_team_roster(session, team_id, team_name=team_name)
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

    After scraping, cross-references each player's on_il flag against the
    MLB Stats API current IL list so the persisted file reflects real
    injury status. CBS roster pages do not always expose the IL class
    reliably; this catches players the owner has not yet moved to a CBS
    IL slot.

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
        print("[roster] Live scrape returned no data; falling back to transaction replay.")
        rosters = _reconstruct_rosters_from_transactions(year)

    # Cross-check on_il against MLB Stats API current IL list.
    # Done at fetch time (not just load time) so the saved JSON is correct
    # for any consumer that reads it directly without going through load_rosters().
    rosters = _sync_il_flags(rosters, year)

    # Summary
    total = sum(len(p) for p in rosters.values())
    il_total = sum(1 for ps in rosters.values() for p in ps if p.get("on_il"))
    print(f"[roster] Final result: {len(rosters)} teams, {total} total players "
          f"({il_total} flagged on IL after MLB sync)")
    for team, players in sorted(rosters.items()):
        il_n = sum(1 for p in players if p.get("on_il"))
        print(f"[roster]   {team:25s} {len(players):2d} players  ({il_n} on IL)")

    # Warn if rosters look incomplete (should be ~12 teams, ~23 per team)
    if len(rosters) < 12:
        print(f"[roster] WARNING: expected 12 teams, got {len(rosters)}. "
              "Check data/debug_html/ for raw CBS HTML.")
    small = [t for t, p in rosters.items() if len(p) < 15]
    if small:
        print(f"[roster] WARNING: teams with <15 players: {small}. "
              "CBS HTML may have changed; check data/debug_html/")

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


def load_rosters(year: int, sync_il: bool = True) -> Optional[dict[str, list[dict]]]:
    """
    Load cached rosters from data/rosters/rosters_{year}.json.

    If sync_il is True (default), cross-references against the MLB Stats
    API current IL list and updates each player's on_il flag. This ensures
    the roster reflects real-time IL status even if the CBS scrape is stale.

    Returns None if no file exists for that year.
    """
    path = ROSTER_DIR / f"rosters_{year}.json"
    if not path.exists():
        return None
    try:
        with open(path) as f:
            rosters = json.load(f)
    except Exception:
        return None

    if sync_il:
        rosters = _sync_il_flags(rosters, year)

    return rosters


def _sync_il_flags(
    rosters: dict[str, list[dict]], year: int
) -> dict[str, list[dict]]:
    """
    Update on_il flags in roster data using the MLB Stats API current IL list.

    This catches cases where the CBS scrape is stale (e.g., a player went
    on the IL after the last roster refresh).
    """
    try:
        from data_fetcher import fetch_current_il_list
        from projections import _normalize_input_name

        il_names = fetch_current_il_list(year=year)
        if not il_names:
            return rosters

        flipped_to_il: list[str] = []
        flipped_off_il: list[str] = []
        for team, players in rosters.items():
            for player in players:
                norm = _normalize_input_name(player.get("player_name", ""))
                was_il = player.get("on_il", False)
                is_il = norm in il_names
                if is_il != was_il:
                    player["on_il"] = is_il
                    label = f"{player.get('player_name','')} ({team})"
                    if is_il:
                        flipped_to_il.append(label)
                    else:
                        flipped_off_il.append(label)

        if flipped_to_il:
            print(f"[roster] IL sync: flagged {len(flipped_to_il)} player(s) "
                  f"as on IL (CBS scrape missed): {', '.join(flipped_to_il)}")
        if flipped_off_il:
            print(f"[roster] IL sync: cleared {len(flipped_off_il)} stale IL "
                  f"flag(s): {', '.join(flipped_off_il)}")

    except Exception as e:
        # Don't break roster loading if IL sync fails
        import warnings
        warnings.warn(f"[roster] IL sync failed (non-fatal): {e}")

    return rosters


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
    # /players?status=available has full server-rendered playerLink data
    f"{CBS_BASE}/players?status=available&print_rows=9999",
    f"{CBS_BASE}/available?print_rows=9999",
    f"{CBS_BASE}/players/available?print_rows=9999",
]


def _parse_player_links(html: str) -> list[dict]:
    """
    Parse CBS pages that use <a class='playerLink'> elements.

    Works for both roster-report and available-players pages. Only
    captures links with aria-label (to skip the short-name duplicates
    CBS generates). Also skips team staff aggregates ("Giants Staff", etc.).

    Expected HTML pattern:
      <a class='playerLink' aria-label=' Name POS TEAM' href='...'>Name</a>
      <span class='playerPositionAndTeam'>POS &#149; TEAM</span>
    """
    players = []
    seen = set()  # deduplicate by player name

    # Match playerLink with aria-label followed by playerPositionAndTeam span.
    # Handle both single and double quotes in class attributes.
    for m in re.finditer(
        r"""class=['"]\s*playerLink\s*['"][^>]*aria-label=['"]\s*([^'"]+)['"][^>]*>([^<]+)</a>\s*"""
        r"""<span\s+class=['"]\s*playerPositionAndTeam\s*['"]>([^<]+)</span>""",
        html,
    ):
        name = m.group(2).strip()

        # Skip team staff entries ("Giants Staff", "Cubs Staff")
        if "Staff" in name:
            continue

        # Skip duplicates
        if name in seen:
            continue
        seen.add(name)

        # Parse position and team from the span
        pos_team = m.group(3).strip()
        pos_team = pos_team.replace("\x95", "\u2022").replace("&#149;", "\u2022")
        parts = [p.strip() for p in pos_team.split("\u2022")]
        position = parts[0] if parts else ""
        mlb_team = parts[1] if len(parts) > 1 else ""

        # IL status: check for injured class in the surrounding row
        preceding = html[max(0, m.start() - 500):m.start()]
        on_il = bool(re.search(r'class="[^"]*(?:injured|il\b|ir\b)[^"]*"', preceding, re.I))

        players.append({
            "player_name": name,
            "position":    position,
            "mlb_team":    mlb_team,
            "on_il":       on_il,
        })

    return players


def fetch_available_players(session, year: int = current_year()) -> list[dict]:
    """
    Scrape the CBS available players page for AYRL.

    Uses the /players?status=available endpoint which renders full
    playerLink elements server-side.

    Args:
        session: authenticated requests.Session (from scraper.login)
        year:    season year (for cache filename)

    Returns:
        list of player dicts: {player_name, position, mlb_team, on_il}
        Empty list on failure.
    """
    best_players: list[dict] = []

    for url in _AVAILABLE_URLS:
        try:
            resp = session.get(url, timeout=30)
            if resp.status_code != 200 or len(resp.text) < 500:
                continue

            players = _parse_player_links(resp.text)
            print(f"[available] {url} -> {len(players)} players")

            if len(players) > len(best_players):
                best_players = players

            # If we got a substantial list, stop trying
            if len(players) >= 100:
                break
        except Exception as exc:
            print(f"[available] Error fetching {url}: {exc}")
            continue

    if not best_players:
        print("[available] Could not load available players from CBS.")
        _save_debug_html("available_debug.html", resp.text if resp else "")
    else:
        print(f"[available] Final: {len(best_players)} available players")

    return best_players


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
    parser.add_argument("--year", type=int, default=current_year())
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
