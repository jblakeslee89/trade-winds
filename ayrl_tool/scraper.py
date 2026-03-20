"""
CBS Sports scraper for AYRL transaction data.
Uses cookie-based session (no API key needed).
"""

import html as _html
import http.cookiejar
import json as _json
import re
import requests
from datetime import datetime
from html.parser import HTMLParser


LOGIN_URL  = "https://www.cbssports.com/login"
BASE_URL   = "https://ayrl.baseball.cbssports.com"
TRANSACTIONS_URL = f"{BASE_URL}/transactions/all/all_but_lineup/{{year}}?print_rows=9999"

# CBS Sports product params required to route the login correctly.
_PRODUCT_ABBREV  = "mgmt"
_MASTER_PRODUCT  = "41271"
_XURL            = f"{BASE_URL}/home"

# CBS Sports uses Gigya (SAP Customer Data Cloud) for authentication.
# The HTML form POST has no effect; the real auth goes through Gigya's REST API.
_GIGYA_LOGIN_URL = "https://accounts.us1.gigya.com/accounts.login"
# CBS Sports' server-side endpoint that accepts the Gigya UID + signature and
# creates their own session cookies.
_CBS_NOTIFY_URL  = "https://www.cbssports.com/user/api/v1/session/accounts.notifyLogin"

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


def _parse_hidden_inputs(raw_html: str, form_selector: str | None = None) -> dict:
    """
    Extract hidden <input> fields from an HTML page.

    If *form_selector* is given (e.g. ``'data-id="login-form"'``), only
    hidden inputs inside that ``<form>`` are returned.  Otherwise all
    hidden inputs on the page are collected.

    Handles both quote styles (double and single) and HTML-unescapes the
    extracted values so that JSON content like {"key":"val"} is sent to
    the server correctly instead of as &quot;-encoded entities.
    """
    # Optionally narrow to a single form
    if form_selector:
        pat = rf'<form\s[^>]*{re.escape(form_selector)}[^>]*>(.*?)</form>'
        fm = re.search(pat, raw_html, re.DOTALL | re.I)
        if fm:
            raw_html = fm.group(1)

    fields: dict[str, str] = {}
    for m in re.finditer(r'<input\b[^>]*/?>',  raw_html, re.IGNORECASE):
        tag = m.group()
        if not re.search(r'\btype=["\']hidden["\']', tag, re.I):
            continue
        name_m = re.search(r'\bname=["\']([^"\']*)["\']', tag, re.I)
        if not name_m:
            continue
        # Try double-quoted value first, then single-quoted
        value_m = (re.search(r'\bvalue="([^"]*)"', tag) or
                   re.search(r"\bvalue='([^']*)'", tag))
        raw_val = value_m.group(1) if value_m else ""
        fields[name_m.group(1)] = _html.unescape(raw_val)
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
    # Negative signals: the main login form (not footer links).
    # "Forgot Password" appears in the site footer on all pages, so we
    # check for the login form input instead.
    negative = (
        'name="email"' in resp.text and 'type="password"' in resp.text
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


def session_from_browser() -> requests.Session | None:
    """
    Build an authenticated session by reading cookies from the user's
    Chrome browser.

    Tries two libraries in order:
      1. ``pycookiecheat`` (lighter, reads Chrome's cookie SQLite directly)
      2. ``browser_cookie3`` (broader browser support)

    The user must be logged into CBS Sports in Chrome.  This reads the
    cookie database directly (no credentials needed, no CAPTCHA issues).

    Returns an authenticated Session, or None if the cookies are missing
    or expired.
    """
    # Try pycookiecheat first (more reliable cookie decryption on macOS)
    try:
        from pycookiecheat import chrome_cookies
        cookies = chrome_cookies("https://ayrl.baseball.cbssports.com")
        if cookies:
            session = requests.Session()
            session.cookies.update(cookies)
            session.headers.update(_HEADERS)
            if verify_session(session):
                return session
    except Exception:
        pass

    # Fallback to browser_cookie3
    try:
        import browser_cookie3
        cj = browser_cookie3.chrome(domain_name=".cbssports.com")
        session = requests.Session()
        session.cookies = cj
        session.headers.update(_HEADERS)
        if verify_session(session):
            return session
    except Exception:
        pass

    return None


def session_from_webview() -> requests.Session | None:
    """
    Open an embedded browser window (pywebview) so the user can log into
    CBS Sports interactively.  Once the webview navigates to the league
    home page, extract the cookies and return an authenticated session.

    Uses the system WebKit engine on macOS (no Chrome/Safari dependency).
    Runs in a subprocess because both pywebview and Tkinter require the
    main thread on macOS.

    Returns an authenticated Session, or None if the user closed the
    window before completing login.
    """
    import subprocess, sys, os

    helper = os.path.join(os.path.dirname(__file__), "_webview_login.py")
    if not os.path.exists(helper):
        return None

    try:
        result = subprocess.run(
            [sys.executable, helper],
            capture_output=True, text=True, timeout=120,
        )
    except subprocess.TimeoutExpired:
        return None

    raw_cookie = result.stdout.strip()
    if not raw_cookie or result.returncode != 0:
        return None

    session = session_from_cookies(raw_cookie)
    _ensure_league_cookies(session)
    if verify_session(session):
        return session
    return None


def _gigya_auth(
    session:   requests.Session,
    page_html: str,
    username:  str,
    password:  str,
) -> bool:
    """
    Authenticate via Gigya (SAP Customer Data Cloud), which CBS Sports uses
    for all logins.  The HTML form POST no longer works; this is the correct path.

    Flow:
      A. Extract the Gigya API key embedded in the CBS Sports login page HTML.
      B. POST to accounts.us1.gigya.com/accounts.login to get a UID + signature.
      C. POST to CBS Sports' notifyLogin endpoint with those credentials so CBS
         creates its own session cookies.

    Returns True if the session is now authenticated with the league, False if
    the Gigya API key could not be found (i.e. CBS changed their page structure).
    Raises ValueError if credentials are explicitly rejected by Gigya.
    """
    # ── A: Extract Gigya API key ─────────────────────────────────────────────
    api_key: str | None = None
    for pat in [
        r'"apiKey"\s*:\s*"([^"]{20,})"',
        r"'apiKey'\s*:\s*'([^']{20,})'",
        r'\bapiKey\s*:\s*["\']([^"\']{20,})["\']',
        r'data-api-key=["\']([^"\']{20,})["\']',
    ]:
        m = re.search(pat, page_html, re.I)
        if m and len(m.group(1)) > 20:
            api_key = m.group(1)
            break

    if not api_key:
        # Couldn't find the key — CBS may have changed the page structure.
        # Caller will fall through to the cookie-paste error.
        return False

    # ── B: Call Gigya's REST accounts.login ──────────────────────────────────
    try:
        gr = requests.post(
            _GIGYA_LOGIN_URL,
            data={
                "apiKey":   api_key,
                "loginID":  username,
                "password": password,
                "format":   "json",
                "include":  "profile,data,id_token",
            },
            headers={"User-Agent": _HEADERS["User-Agent"]},
            timeout=15,
        )
        gd = gr.json()
    except Exception:
        return False

    if gd.get("statusCode") != 200:
        # statusCode 403 means credential / account problem (wrong password,
        # account disabled, etc.).  Bubble that up as a user-visible error.
        if gd.get("statusCode") == 403 or str(gd.get("errorCode", "")).startswith("4"):
            msg = gd.get("errorMessage") or "incorrect email or password"
            raise ValueError(
                f"CBS Sports login failed: {msg}.\n"
                "Please verify your email and password in Settings."
            )
        return False   # Unexpected Gigya error; fall through to cookie paste

    uid = gd.get("UID", "")
    sig = gd.get("UIDSignature", "")
    ts  = gd.get("signatureTimestamp", "")

    if not (uid and sig and ts):
        return False

    # ── C: Notify CBS Sports and exchange Gigya token for CBS session ────────
    # Also scan the page HTML for any alternate notifyLogin URL
    # (CBS may move this endpoint; prefer what they document over our hardcode).
    notify_urls: list[str] = []
    for pat in [r'"(https?://[^"]*notifyLogin[^"]*)"',
                r"'(https?://[^']*notifyLogin[^']*)'",]:
        for m in re.finditer(pat, page_html, re.I):
            u = m.group(1)
            if u not in notify_urls:
                notify_urls.append(u)
    # Always include the known-good hardcoded URL as a fallback
    if _CBS_NOTIFY_URL not in notify_urls:
        notify_urls.append(_CBS_NOTIFY_URL)

    notify_payload = {
        "UID":                uid,
        "UIDSignature":       sig,
        "signatureTimestamp": ts,
        "xurl":               _XURL,
        "product_abbrev":     _PRODUCT_ABBREV,
        "master_product":     _MASTER_PRODUCT,
    }

    for url in notify_urls[:4]:
        try:
            session.post(url, data=notify_payload,
                         allow_redirects=True, timeout=15)
            _ensure_league_cookies(session)
            test = session.get(f"{BASE_URL}/home", timeout=15)
            if _is_authenticated(test):
                return True
        except Exception:
            continue

    return False


def login(username: str, password: str,
          use_webview: bool = False) -> requests.Session:
    """Log into CBS Sports and return an authenticated session.

    Tries these approaches in order:

      1. **Chrome cookie extraction** (silent): reads CBS cookies straight
         from the user's Chrome browser.  Instant, no CAPTCHA issues.
      2. **Webview login** (if *use_webview* is True): opens an embedded
         browser window for the user to log in interactively.  Works
         with any browser/OS since it uses the system WebKit engine.
      3. **Next.js Server Action POST**: submits the login form
         programmatically.  Works when CBS does not present a CAPTCHA.
      4. **Gigya auth** (legacy, kept as harmless fallback).

    If all fail, raises ``ValueError`` with fallback instructions.
    """
    # ── 1. Try Chrome cookie extraction (most reliable, silent) ──────
    browser_session = session_from_browser()
    if browser_session is not None:
        return browser_session

    # ── 2. Webview interactive login ─────────────────────────────────
    if use_webview:
        wv_session = session_from_webview()
        if wv_session is not None:
            return wv_session

    # ── 2. Next.js Server Action POST ────────────────────────────────
    session = requests.Session()
    session.headers.update(_HEADERS)

    login_get_url = (
        f"{LOGIN_URL}"
        f"?product_abbrev={_PRODUCT_ABBREV}"
        f"&xurl={requests.utils.quote(_XURL, safe='')}"
        f"&master_product={_MASTER_PRODUCT}"
    )
    get_resp  = session.get(login_get_url, timeout=15)
    page_html = get_resp.text

    # Only extract hidden fields from the login form (there are multiple
    # forms on the page with different Server Actions).
    hidden = _parse_hidden_inputs(page_html, form_selector='data-id="login-form"')

    # Extract the Next.js Server Action ID from $ACTION_N:0.
    action_id = ""
    for key, val in list(hidden.items()):
        m = re.match(r'^\$ACTION_(\d+):0$', key)
        if m:
            try:
                data = _json.loads(val)
                if isinstance(data, dict) and "id" in data:
                    action_id = data["id"]
                    ref_key = f"$ACTION_REF_{m.group(1)}"
                    hidden[ref_key] = action_id
                    break
            except Exception:
                pass

    payload = dict(hidden)
    payload["email"]    = username
    payload["password"] = password

    multipart = {k: (None, v) for k, v in payload.items()}
    post_headers: dict[str, str] = {
        "Referer":  login_get_url,
        "Origin":   "https://www.cbssports.com",
    }
    if action_id:
        post_headers["Next-Action"] = action_id

    session.post(login_get_url, files=multipart, headers=post_headers,
                 allow_redirects=True, timeout=15)
    _ensure_league_cookies(session)

    test = session.get(f"{BASE_URL}/home", timeout=15)
    if _is_authenticated(test):
        return session

    # ── 4. Legacy Gigya fallback ─────────────────────────────────────
    if _gigya_auth(session, page_html, username, password):
        return session

    # ── All approaches exhausted ─────────────────────────────────────
    raise ValueError(
        "Login failed. CBS Sports requires CAPTCHA validation,\n"
        "which blocks automated sign-in.\n\n"
        "Click 'Log In with Browser' to sign in through a browser window."
    )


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
