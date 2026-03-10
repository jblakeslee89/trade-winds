"""
CBS Sports scraper for AYRL transaction data.
Uses cookie-based session (no API key needed).
"""

import re
import requests
from datetime import datetime
from html.parser import HTMLParser


LOGIN_URL  = "https://www.cbssports.com/login"
BASE_URL   = "https://ayrl.baseball.cbssports.com"
TRANSACTIONS_URL = f"{BASE_URL}/transactions/all/all_but_lineup/{{year}}?print_rows=9999"

# CBS Sports now requires these product params to route the login correctly.
# Without them the POST is accepted but never redirects to the league page.
_PRODUCT_ABBREV  = "mgmt"
_MASTER_PRODUCT  = "41271"
_XURL            = f"{BASE_URL}/home"


class TransactionTableParser(HTMLParser):
    """Minimal HTML parser to extract transaction table rows."""

    def __init__(self):
        super().__init__()
        self._in_table = False
        self._in_td = False
        self._td_depth = 0
        self._current_row = []
        self._current_cell = []
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._current_row = []
        elif tag == "td":
            self._in_td = True
            self._current_cell = []
        elif tag == "br" and self._in_td:
            self._current_cell.append("\n")

    def handle_endtag(self, tag):
        if tag == "tr":
            if self._current_row:
                self.rows.append(self._current_row[:])
        elif tag == "td":
            self._in_td = False
            cell_text = "".join(self._current_cell).strip()
            self._current_row.append(cell_text)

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
                if name.startswith("x"):
                    self._current_cell.append(chr(int(name[1:], 16)))
                else:
                    self._current_cell.append(chr(int(name)))
            except (ValueError, OverflowError):
                pass


def login(username: str, password: str) -> requests.Session:
    """Log into CBS Sports and return an authenticated session.

    CBS Sports login flow (as of 2026):
      1. GET /login?product_abbrev=mgmt&xurl=...&master_product=41271
         to seed product-specific session cookies.
      2. POST /login with 'email' + 'password' (field was 'userid' before).
         On success CBS redirects to xurl; on failure stays on /login.
      3. Confirm by fetching the league home page.
    """
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })

    # Step 1: GET the product-specific login URL to seed cookies/state
    login_get_url = (
        f"{LOGIN_URL}"
        f"?product_abbrev={_PRODUCT_ABBREV}"
        f"&xurl={requests.utils.quote(_XURL, safe='')}"
        f"&master_product={_MASTER_PRODUCT}"
    )
    session.get(login_get_url, timeout=15)

    # Step 2: POST credentials. Field is now 'email', not 'userid'.
    payload = {
        "email":          username,
        "password":       password,
        "refPage":        _XURL,
        "master_product": _MASTER_PRODUCT,
        "product_abbrev": _PRODUCT_ABBREV,
        "xurl":           _XURL,
    }
    session.headers.update({
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer":      login_get_url,
        "Origin":       "https://www.cbssports.com",
    })
    session.post(LOGIN_URL, data=payload, allow_redirects=True, timeout=15)

    # Step 3: Verify by loading the league home page
    test = session.get(f"{BASE_URL}/home", timeout=15)
    if "sign in" in test.text.lower() and "trade winds" not in test.text.lower():
        raise ValueError(
            "Login failed — please check your CBS Sports email and password."
        )

    return session


def fetch_transactions(session: requests.Session, year: int = 2025) -> str:
    """Fetch the full transaction page HTML for the given year."""
    url = TRANSACTIONS_URL.format(year=year)
    resp = session.get(url, timeout=30)
    resp.raise_for_status()
    return resp.text


def _parse_cost(cost_str: str) -> float:
    """Parse '$25.00' -> 25.0"""
    cost_str = cost_str.strip().replace("$", "").replace(",", "")
    try:
        return float(cost_str)
    except ValueError:
        return 0.0


def _parse_player_line(line: str) -> dict | None:
    """
    Parse a single player line like:
      'Kyle Finnegan P • DET - Dropped'
      'Tyler Wells P • BAL - Signed for $0.00'
      'Adley Rutschman C • BAL - Moved to IR'
      'Carson Williams SS • TB - Traded from Trade Winds'
    Returns dict with player_name, position, team_abbr, action, units_bid (if applicable).
    """
    line = line.strip()
    if not line:
        return None

    # Match pattern: "Player Name POS • TEAM - Action"
    pattern = r"^(.+?)\s+([\w,]+)\s+[•·]\s+(\w+)\s+[-–]\s+(.+)$"
    m = re.match(pattern, line)
    if not m:
        return None

    player_name = m.group(1).strip()
    position = m.group(2).strip()
    mlb_team = m.group(3).strip()
    action_str = m.group(4).strip()

    units_bid = None
    action_type = None

    if action_str == "Dropped":
        action_type = "Drop"
    elif action_str == "Moved to IR":
        action_type = "IL"
    elif action_str == "Activated":
        action_type = "Activated"
    elif action_str == "Sent to Minors":
        action_type = "Minors"
    elif action_str.startswith("Signed for"):
        action_type = "Add"
        bid_match = re.search(r"\$(\d+(?:\.\d+)?)", action_str)
        units_bid = int(float(bid_match.group(1))) if bid_match else 0
    elif action_str.startswith("Traded from"):
        action_type = "Trade"
        traded_from = action_str.replace("Traded from", "").strip()
        return {
            "player_name": player_name,
            "position": position,
            "mlb_team": mlb_team,
            "action_type": action_type,
            "traded_from": traded_from,
            "units_bid": None,
        }
    else:
        action_type = action_str

    return {
        "player_name": player_name,
        "position": position,
        "mlb_team": mlb_team,
        "action_type": action_type,
        "units_bid": units_bid,
    }


def parse_transactions(html: str) -> list[dict]:
    """
    Parse the transactions page HTML and return a list of transaction dicts.
    Each dict has:
      date, date_dt, team, players (list of player dicts), effective, cost
    """
    parser = TransactionTableParser()
    parser.feed(html)

    transactions = []
    for row in parser.rows:
        # Skip header rows and footer rows
        if len(row) < 4:
            continue
        if row[0].strip().upper() in ("DATE", "", "RED = TRANSACTION PERFORMED BY COMMISSIONER"):
            continue
        if "PAGES:" in row[0] or "No Transactions" in row[0]:
            continue

        date_str = row[0].strip()
        team = row[1].strip()
        players_raw = row[2].strip()
        effective_str = row[3].strip() if len(row) > 3 else ""
        cost_str = row[4].strip() if len(row) > 4 else "$0.00"

        if not team or not date_str:
            continue

        # Parse date
        date_dt = None
        for fmt in ("%m/%d/%y %I:%M %p ET", "%m/%d/%y"):
            try:
                clean = date_str.replace(" ET", "").strip()
                date_dt = datetime.strptime(clean, fmt)
                break
            except ValueError:
                continue

        # Parse each player line
        player_lines = [l.strip() for l in players_raw.split("\n") if l.strip()]
        parsed_players = []
        for line in player_lines:
            p = _parse_player_line(line)
            if p:
                parsed_players.append(p)

        cost = _parse_cost(cost_str)

        if parsed_players:
            transactions.append({
                "date_str": date_str,
                "date_dt": date_dt,
                "team": team,
                "players": parsed_players,
                "effective_str": effective_str,
                "cost": cost,
            })

    return transactions


def filter_by_date_range(
    transactions: list[dict],
    start: datetime,
    end: datetime,
) -> list[dict]:
    """Return only transactions where effective date is within [start, end]."""
    result = []
    for t in transactions:
        dt = t.get("date_dt")
        if dt and start <= dt <= end:
            result.append(t)
    return result


def get_all_teams(transactions: list[dict]) -> list[str]:
    """Return sorted list of unique team names from transactions."""
    teams = sorted(set(t["team"] for t in transactions))
    return teams
