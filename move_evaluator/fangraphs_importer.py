"""
fangraphs_importer.py — Fangraphs projection CSV downloader.

Import modes:

  1. Cookie-based Python fetch (primary, used by "Import from Fangraphs" button)
     Reads non-HttpOnly cookies from the active Chrome session via JS (fg_uuid,
     fg_is_member) and passes them to a Python requests.Session. The Fangraphs
     projection API only requires these visible cookies for membership access.
     Run standalone:  python3 fangraphs_importer.py --cookies fg_uuid=... fg_is_member=true

  2. Claude-driven JS fetch (used when Claude is running this import directly)
     Claude executes fetch() inside the live Chrome tab via the MCP tool,
     which carries the full session cookie jar automatically.
     Triggered by Claude when user says "refresh Fangraphs projections".

No credentials are stored anywhere in this codebase.

API endpoint discovered by watching the Export Data network request:
  https://www.fangraphs.com/api/projections
    ?type={atc|steamer|zips|fangraphsdc}
    &stats={bat|pit}
    &pos=all&team=0&players=0&lg=all&download=1
Returns JSON (array of player objects). We convert to CSV locally.
"""

from __future__ import annotations

import csv
import io
import json
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Projection file definitions
# ---------------------------------------------------------------------------

BASE_DIR  = Path(__file__).parent
PROJ_DIR  = BASE_DIR / "data" / "projections"
PROJ_DIR.mkdir(parents=True, exist_ok=True)

# (fangraphs_type, fangraphs_stats_param, local_filename)
PROJECTION_TARGETS: list[tuple[str, str, str]] = [
    ("atc",          "bat", "atc_batting.csv"),
    ("atc",          "pit", "atc_pitching.csv"),
    ("steamer",      "bat", "steamer_batting.csv"),
    ("steamer",      "pit", "steamer_pitching.csv"),
    ("zips",         "bat", "zips_batting.csv"),
    ("zips",         "pit", "zips_pitching.csv"),
    ("fangraphsdc",  "bat", "depthcharts_batting.csv"),
    ("fangraphsdc",  "pit", "depthcharts_pitching.csv"),
]

# ROS projection targets.
# ATC does not publish ROS projections, so we use three systems:
#   steamerr   = Steamer ROS (best in-season updating system)
#   zipsdc     = ZiPS + Depth Charts playing time (already blended by FG)
#   fangraphsdc = Depth Charts ROS (used as playing-time PA/IP source)
ROS_PROJECTION_TARGETS: list[tuple[str, str, str]] = [
    ("steamerr",    "bat", "steamer_ros_batting.csv"),
    ("steamerr",    "pit", "steamer_ros_pitching.csv"),
    ("zipsdc",      "bat", "zipsdc_ros_batting.csv"),
    ("zipsdc",      "pit", "zipsdc_ros_pitching.csv"),
    ("fangraphsdc", "bat", "depthcharts_ros_batting.csv"),
    ("fangraphsdc", "pit", "depthcharts_ros_pitching.csv"),
]

FG_API_BASE = "https://www.fangraphs.com/api/projections"


def build_api_url(fg_type: str, stats: str) -> str:
    """
    Build the Fangraphs projection export URL for a given system and side.

    Args:
        fg_type: Fangraphs projection type param (e.g. 'atc', 'steamer', 'zips', 'fangraphsdc')
        stats:   'bat' or 'pit'
    """
    ts = int(time.time() * 1000)   # cache-buster, mirrors what the FG export button sends
    return (
        f"{FG_API_BASE}"
        f"?type={fg_type}&stats={stats}&pos=all&team=0&players=0&lg=all"
        f"&z={ts}&download=1"
    )


# ---------------------------------------------------------------------------
# JavaScript payload
# The fetch runs inside the Chrome tab so it carries the session cookie.
# Returns the raw CSV text (or an error string starting with "ERROR:").
# ---------------------------------------------------------------------------

_FETCH_JS = """
(async () => {{
  try {{
    const resp = await fetch("{url}", {{
      method: "GET",
      credentials: "include",
      headers: {{ "Accept": "text/csv,*/*" }}
    }});
    if (!resp.ok) return "ERROR: HTTP " + resp.status + " " + resp.statusText;
    const text = await resp.text();
    // Sanity check: valid CSV should start with a letter (column header)
    if (!text || text.length < 50) return "ERROR: Empty response";
    return text;
  }} catch(e) {{
    return "ERROR: " + e.toString();
  }}
}})()
"""


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass
class ImportResult:
    filename:    str
    fg_type:     str
    stats_side:  str
    success:     bool
    rows:        int        # number of data rows written (0 on failure)
    error:       str        # empty string on success
    path:        Path


# ---------------------------------------------------------------------------
# Core import function
# Called by Claude (not by a plain Python runtime) because it needs MCP tools.
# ---------------------------------------------------------------------------

def save_csv_text(csv_text: str, dest_path: Path) -> int:
    """
    Validate and write CSV text to dest_path.

    Returns the number of data rows written (excluding header).
    Raises ValueError if the text doesn't look like valid CSV.
    """
    # Strip BOM if present
    csv_text = csv_text.lstrip("\ufeff").strip()

    reader = csv.reader(io.StringIO(csv_text))
    rows = list(reader)

    if len(rows) < 2:
        raise ValueError(f"CSV has fewer than 2 rows — likely not a valid export ({len(rows)} rows)")

    # Write atomically: write to temp then rename
    tmp = dest_path.with_suffix(".tmp")
    tmp.write_text(csv_text, encoding="utf-8")
    tmp.rename(dest_path)

    return len(rows) - 1   # subtract header row


def describe_targets() -> list[dict]:
    """
    Return a list of dicts describing all full-season projection targets.
    Used by the UI to show progress labels before the import starts.
    """
    return [
        {
            "fg_type":   fg_type,
            "stats":     stats,
            "filename":  filename,
            "url":       build_api_url(fg_type, stats),
            "dest":      str(PROJ_DIR / filename),
            "exists":    (PROJ_DIR / filename).exists(),
        }
        for fg_type, stats, filename in PROJECTION_TARGETS
    ]


def describe_ros_targets() -> list[dict]:
    """
    Return a list of dicts describing all ROS projection targets.
    Used by the UI to show progress labels before the ROS import starts.
    """
    return [
        {
            "fg_type":   fg_type,
            "stats":     stats,
            "filename":  filename,
            "url":       build_api_url(fg_type, stats),
            "dest":      str(PROJ_DIR / filename),
            "exists":    (PROJ_DIR / filename).exists(),
        }
        for fg_type, stats, filename in ROS_PROJECTION_TARGETS
    ]


def check_login_status_js() -> str:
    """
    Return JavaScript that checks whether the user is logged into Fangraphs.
    Returns 'logged_in' or 'logged_out'.
    Claude should run this in the Chrome tab before starting the import.
    """
    return """
    (() => {
      // Fangraphs shows username in the nav when logged in
      const userEl = document.querySelector('.fg-user-nav, [class*="user"], .account-name');
      const bodyText = document.body?.innerText || '';
      if (userEl || bodyText.includes('ayrl') || bodyText.includes('Log Out')) {
        return 'logged_in';
      }
      return 'logged_out';
    })()
    """


def fetch_js_for(fg_type: str, stats: str) -> str:
    """
    Return the JavaScript string that fetches one CSV via the browser session.
    Claude executes this using the javascript_tool MCP call.
    """
    url = build_api_url(fg_type, stats)
    return _FETCH_JS.format(url=url)


def process_fetch_result(
    csv_text: str,
    fg_type: str,
    stats: str,
    filename: str,
) -> ImportResult:
    """
    Process the raw string returned by the browser fetch JS and save the file.

    Args:
        csv_text: raw string returned by javascript_tool (CSV or "ERROR: ...")
        fg_type:  fangraphs type param
        stats:    'bat' or 'pit'
        filename: destination filename (e.g. 'atc_batting.csv')

    Returns:
        ImportResult with success/failure details.
    """
    dest = PROJ_DIR / filename

    if csv_text.startswith("ERROR:"):
        return ImportResult(
            filename   = filename,
            fg_type    = fg_type,
            stats_side = stats,
            success    = False,
            rows       = 0,
            error      = csv_text,
            path       = dest,
        )

    try:
        n_rows = save_csv_text(csv_text, dest)
        return ImportResult(
            filename   = filename,
            fg_type    = fg_type,
            stats_side = stats,
            success    = True,
            rows       = n_rows,
            error      = "",
            path       = dest,
        )
    except Exception as exc:
        return ImportResult(
            filename   = filename,
            fg_type    = fg_type,
            stats_side = stats,
            success    = False,
            rows       = 0,
            error      = f"Save failed: {exc}",
            path       = dest,
        )


def format_results_summary(results: list[ImportResult]) -> str:
    """Format a list of ImportResult objects into a human-readable summary."""
    lines = ["Fangraphs Import Summary", "=" * 40]
    ok    = [r for r in results if r.success]
    fail  = [r for r in results if not r.success]

    for r in results:
        if r.success:
            lines.append(f"  [OK] {r.filename:35s} {r.rows:4d} players")
        else:
            lines.append(f"  [!!] {r.filename:35s} FAILED: {r.error}")

    lines.append("")
    lines.append(f"  {len(ok)}/{len(results)} files imported successfully.")
    if fail:
        lines.append(f"  {len(fail)} failed. Check that you are logged into fangraphs.com.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# JSON -> CSV conversion (API returns JSON, not CSV)
# ---------------------------------------------------------------------------

def json_to_csv(data: list[dict]) -> str:
    """Convert a Fangraphs JSON projection array to CSV text."""
    if not data:
        raise ValueError("Empty data list")
    keys = list(data[0].keys())
    rows = [",".join(keys)]
    for row in data:
        cells = []
        for k in keys:
            v = row.get(k)
            if v is None:
                cells.append("")
            else:
                s = str(v)
                if "," in s or '"' in s or "\n" in s:
                    s = '"' + s.replace('"', '""') + '"'
                cells.append(s)
        rows.append(",".join(cells))
    return "\n".join(rows)


# ---------------------------------------------------------------------------
# Mode 1: browser_cookie3 — fully automated Python import
# ---------------------------------------------------------------------------

def run_import(
    cookies: dict | None = None,
    verbose: bool = True,
) -> list[ImportResult]:
    """
    Fetch all 8 projection files using Fangraphs session cookies.

    Args:
        cookies: dict of cookie name->value from the active Chrome session.
                 At minimum needs 'fg_uuid' and 'fg_is_member'='true'.
                 When called from the app, these are read from Chrome via JS.
                 When called standalone, pass via --cookies flag or env vars.
        verbose: print progress to stdout.

    Returns a list of ImportResult, one per file.
    """
    try:
        import requests
    except ImportError as e:
        raise ImportError(f"Missing dependency: {e}. Run: pip install requests")

    if not cookies:
        raise ValueError(
            "No cookies provided. Run from the app UI or pass cookies dict. "
            "See fangraphs_importer.py module docstring for details."
        )

    session = requests.Session()
    session.cookies.update(cookies)
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Referer":  "https://www.fangraphs.com/",
        "Accept":   "application/json",
    })

    results: list[ImportResult] = []

    for fg_type, stats, filename in PROJECTION_TARGETS:
        dest = PROJ_DIR / filename
        url  = build_api_url(fg_type, stats)

        if verbose:
            print(f"  Fetching {filename}...", end=" ", flush=True)

        try:
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
            data = resp.json()

            if not isinstance(data, list) or not data:
                raise ValueError(f"Unexpected response format (got {type(data).__name__})")

            csv_text = json_to_csv(data)
            n_rows   = save_csv_text(csv_text, dest)

            results.append(ImportResult(
                filename   = filename,
                fg_type    = fg_type,
                stats_side = stats,
                success    = True,
                rows       = n_rows,
                error      = "",
                path       = dest,
            ))
            if verbose:
                print(f"{n_rows} players")

        except Exception as exc:
            results.append(ImportResult(
                filename   = filename,
                fg_type    = fg_type,
                stats_side = stats,
                success    = False,
                rows       = 0,
                error      = str(exc),
                path       = dest,
            ))
            if verbose:
                print(f"FAILED: {exc}")

        time.sleep(0.3)  # polite

    return results


# ---------------------------------------------------------------------------
# Mode 2: Claude-driven JS — fetch_js_for / process_fetch_result
# (used when running inside Claude Code with Chrome MCP active)
# The JS returns JSON text; process_fetch_result handles conversion.
# ---------------------------------------------------------------------------

def process_fetch_result(
    json_or_error: str,
    fg_type: str,
    stats: str,
    filename: str,
) -> ImportResult:
    """
    Process the raw string returned by the browser fetch JS and save the file.

    The JS returns JSON (array of player objects). This function converts
    it to CSV and writes it to data/projections/.

    Args:
        json_or_error: raw string from javascript_tool (JSON array or "ERROR:...")
        fg_type:  fangraphs type param
        stats:    'bat' or 'pit'
        filename: destination filename

    Returns:
        ImportResult with success/failure details.
    """
    dest = PROJ_DIR / filename

    if json_or_error.startswith("ERROR:"):
        return ImportResult(
            filename   = filename,
            fg_type    = fg_type,
            stats_side = stats,
            success    = False,
            rows       = 0,
            error      = json_or_error,
            path       = dest,
        )

    try:
        # Response is JSON array
        data = json.loads(json_or_error)
        csv_text = json_to_csv(data)
        n_rows   = save_csv_text(csv_text, dest)
        return ImportResult(
            filename   = filename,
            fg_type    = fg_type,
            stats_side = stats,
            success    = True,
            rows       = n_rows,
            error      = "",
            path       = dest,
        )
    except Exception as exc:
        return ImportResult(
            filename   = filename,
            fg_type    = fg_type,
            stats_side = stats,
            success    = False,
            rows       = 0,
            error      = f"Save failed: {exc}",
            path       = dest,
        )


# ---------------------------------------------------------------------------
# Standalone entry point
# Usage: python3 fangraphs_importer.py [--status] [--cookies fg_uuid=XXX fg_is_member=true]
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    print("\n=== Fangraphs Projection Importer ===\n")

    if "--status" in sys.argv:
        for t in describe_targets():
            exists = "EXISTS" if t["exists"] else "MISSING"
            print(f"  [{exists:7s}] {t['filename']}")
        sys.exit(0)

    # Parse --cookies key=value key=value ...
    cookies: dict[str, str] = {}
    if "--cookies" in sys.argv:
        idx = sys.argv.index("--cookies")
        for arg in sys.argv[idx + 1:]:
            if "=" in arg:
                k, v = arg.split("=", 1)
                cookies[k] = v

    if not cookies:
        print("Usage: python3 fangraphs_importer.py --cookies fg_uuid=<UUID> fg_is_member=true")
        print("\nTo get your fg_uuid: open Chrome on fangraphs.com, open DevTools (F12),")
        print("go to Application > Cookies > fangraphs.com, copy the fg_uuid value.")
        sys.exit(1)

    print(f"Using cookies: {list(cookies.keys())}")
    print("Fetching all 8 projection files from Fangraphs...\n")
    try:
        results = run_import(cookies=cookies, verbose=True)
    except Exception as e:
        print(f"\nImport failed: {e}")
        sys.exit(1)

    print()
    print(format_results_summary(results))
    ok = sum(1 for r in results if r.success)
    sys.exit(0 if ok == len(results) else 1)
