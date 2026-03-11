"""
CBS Sports scraper for AYRL transaction data.
Uses cookie-based session (no API key needed).
"""

import http.cookiejar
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

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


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


def _parse_hidden_inputs(html: str) -> dict:
    """Extract all hidden <input> fields from an HTML page (for CSRF tokens etc.)."""
    fields: dict[str, str] = {}
    for m in re.finditer(r'<input\b[^>]*/?>',  html, re.IGNORECASE):
        tag = m.group()
        if not re.search(r'\btype=["\']hidden["\']', tag, re.I):
            continue
        name_m  = re.search(r'\bname=["\']([^"\']*)["\']',  tag, re.I)
        value_m = re.search(r'\bvalue=["\']([^"\']*)["\']', tag, re.I)
        if name_m:
            fields[name_m.group(1)] = value_m.group(1) if value_m else ""
    return fields


def _ensure_league_cookies(session: requests.Session) -> None:
    """
    Ensure cookies set at www.cbssports.com are also sent to the
    league subdomain (ayrl.baseball.cbssports.com).

    Per RFC 2965, a cookie with domain='www.cbssports.com' (no leading dot)
    will NOT be sent to 'ayrl.baseball.cbssports.com'.  This function copies
    any such cookies and re-scopes them to '.cbssports.com' so all subdomains
    receive them.
    """
    to_add = []
    for cookie in list(session.cookies):
        dom = cookie.domain
        if not dom:
            continue
        # Only touch cookies that are scoped too narrowly
        if dom.endswith("cbssports.com") and not dom.startswith("."):
            c = http.cookiejar.Cookie(
                version=0,
                name=cookie.name,
                value=cookie.value,
                port=None,
                port_specified=False,
                domain=".cbssports.com",
                domain_specified=True,
                domain_initial_dot=True,
                path=cookie.path or "/",
                path_specified=bool(cookie.path),
                secure=cookie.secure,
                expires=cookie.expires,
                discard=cookie.discard,
                comment=cookie.comment,
                comment_url=cookie.comment_url,
                rest={},
            )
            to_add.append(c)
    for c in to_add:
        session.cookies.set_cookie(c)


def _is_authenticated(resp: requests.Response) -> bool:
    """Return True if the response looks like an authenticated league page."""
    if resp.status_code != 200:
        return False
    if "/login" in resp.url:
        return False
    text = resp.text.lower()
    # Positive signals: content only present when logged into the league
    positive = (
        "trade winds" in text
        or "transactions" in text
        or "standings"    in text
        or "my teams"     in text
        or "league home"  in text
    )
    # Negative signals: login wall
    negative = (
        "forgot password" in text
        or "create account" in text
    )
    return positive and not negative


def session_from_cookies(cookie_header: str) -> requests.Session:
    """
    Build an authenticated session from a raw Cookie header string.

    How to get this string from Chrome:
      1. Log into CBS Sports in Chrome normally.
      2. Navigate to ayrl.baseball.cbssports.com.
      3. Open DevTools (F12) -> Network tab -> click any request to the site.
      4. In Request Headers, find "Cookie: ..." and copy the full value.
      5. Paste it here (with or without the leading "Cookie: ").

    Returns an authenticated requests.Session ready to fetch transactions.
    """
    session = requests.Session()
    session.headers.update(_HEADERS)

    raw = cookie_header.strip()
    if raw.lower().startswith("cookie:"):
        raw = raw[7:].strip()

    for part in raw.split(";"):
        part = part.strip()
        if "=" in part:
            k, _, v = part.partition("=")
            k, v = k.strip(), v.strip()
            session.cookies.set(k, v, domain=".cbssports.com")

    return session


def get_session_cookies(session: requests.Session) -> dict[str, str]:
    """Return all session cookies as a plain dict (for saving to config)."""
    return {c.name: c.value for c in session.cookies}


def session_from_saved_cookies(cookies: dict[str, str]) -> requests.Session:
    """Restore a session from a cookie dict previously returned by get_session_cookies()."""
    header = "; ".join(f"{k}={v}" for k, v in cookies.items())
    return session_from_cookies(header)


def verify_session(session: requests.Session) -> bool:
    """Quick check: is this session still authenticated against the league?"""
    try:
        resp = session.get(f"{BASE_URL}/home", timeout=12)
        return _is_authenticated(resp)
    except Exception:
        return False


def login(username: str, password: str) -> requests.Session:
    """Log into CBS Sports and return an authenticated session.

    CBS Sports login flow (as of 2026):
      1. GET /login?product_abbrev=mgmt&xurl=...&master_product=41271
         to seed product-specific session cookies and collect hidden form
         fields (CSRF tokens etc.).
      2. POST /login with 'email' + 'password' + any extracted hidden fields.
         On success CBS redirects to xurl; on failure stays on /login.
      3. Fix cookie domain scoping so the league subdomain also gets the
         auth cookies (_ensure_league_cookies).
      4. Confirm by fetching the league home page.
    """
    session = requests.Session()
    session.headers.update(_HEADERS)

    # Step 1: GET the product-specific login URL to seed cookies and collect
    # any hidden form fields (CSRF tokens, nonces, etc.)
    login_get_url = (
        f"{LOGIN_URL}"
        f"?product_abbrev={_PRODUCT_ABBREV}"
        f"&xurl={requests.utils.quote(_XURL, safe='')}"
        f"&master_product={_MASTER_PRODUCT}"
    )
    get_resp = session.get(login_get_url, timeout=15)
    hidden   = _parse_hidden_inputs(get_resp.text)

    # Step 2: POST credentials + any hidden form fields.
    # Field is now 'email' (was 'userid' before 2025).
    payload = {
        "email":          username,
        "password":       password,
        "refPage":        _XURL,
        "master_product": _MASTER_PRODUCT,
        "product_abbrev": _PRODUCT_ABBREV,
        "xurl":           _XURL,
    }
    # Merge extracted hidden fields so CSRF tokens etc. are included.
    # Do this after our known keys so we don't accidentally clobber them.
    for k, v in hidden.items():
        if k not in payload:
            payload[k] = v

    session.headers.update({
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer":      login_get_url,
        "Origin":       "https://www.cbssports.com",
    })
    session.post(LOGIN_URL, data=payload, allow_redirects=True, timeout=15)

    # Step 3: Re-scope cookies so ayrl.baseball.cbssports.com also gets them
    _ensure_league_cookies(session)

    # Step 4: Verify by loading the league home page
    test = session.get(f"{BASE_URL}/home", timeout=15)
    if not _is_authenticated(test):
        text = test.text.lower()
        diag_parts = [f"status={test.status_code}", f"url={test.url}"]
        if "sign in"         in text: diag_parts.append("page says 'sign in'")
        if "/login"          in test.url: diag_parts.append("redirected to login")
        if "forgot password" in text: diag_parts.append("shows forgot-password link")
        diag = ";  ".join(diag_parts)
        raise ValueError(
            "Login failed — CBS Sports did not authenticate the session.\n\n"
            f"Diagnostic: {diag}\n\n"
            "If your password is correct, CBS Sports may now require a\n"
            "browser-based login.  Use 'Paste Browser Cookies' in Settings."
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
