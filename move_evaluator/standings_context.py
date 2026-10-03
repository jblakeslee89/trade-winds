"""
standings_context.py - Current AYRL standings lookups.

Loads a season's standings snapshot and reports where a team sits in each
category (rank, value, gaps to the neighbors). Used by team_profile and the
data refresh tab.

The "position impact" display that used to live here (a third way of scoring
a move's standings effect, next to raw SGP and standings_points) was removed
after the 2026 audit; standings_points.marginal_points is the one standings
calculation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

BASE_DIR    = Path(__file__).parent
HISTORY_DIR = BASE_DIR / "data" / "league_history"

from league_config import MY_TEAM  # noqa: E402,F401

# CBS Sports -> internal category name map (must match sgp_engine._CBS_CAT_MAP)
_CBS_TO_INTERNAL: dict[str, str] = {
    "BA": "avg", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb",
    "ERA": "era", "WHIP": "whip", "W": "w", "K": "k", "S": "sv",
}
_INTERNAL_TO_CBS: dict[str, str] = {v: k for k, v in _CBS_TO_INTERNAL.items()}

# Lower is better for these categories
INVERSE_CATS = {"era", "whip"}

# Rate stats that need special handling (not simple additive)
RATE_CATS = {"avg", "era", "whip"}



# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class CategoryPosition:
    """A team's current standing in one category."""
    category:      str
    current_rank:  int           # 1 = best
    current_value: float
    gap_to_above:  Optional[float]   # stat gap to the team one rank better (None if rank 1)
    gap_to_below:  Optional[float]   # stat gap to the team one rank worse (None if last)
    above_team:    Optional[str]
    below_team:    Optional[str]
    n_teams:       int
    is_rate_stat:  bool


# ---------------------------------------------------------------------------
# Standings loading
# ---------------------------------------------------------------------------

def load_current_standings(year: int) -> Optional[dict]:
    """Load AYRL standings JSON for a given year. Returns None if not found."""
    path = HISTORY_DIR / f"standings_{year}.json"
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def _get_category_rows(standings: dict, category: str) -> Optional[list]:
    """
    Extract the sorted [team, value] list for a category from the standings dict.

    The standings JSON uses CBS-style keys (BA, HR, S ...). We accept both
    internal names (avg, hr, sv ...) and CBS keys.

    Returns a list of [team_name, value] pairs sorted best-first, or None.
    """
    cats = standings.get("categories", {})
    # Try CBS key first
    cbs_key = _INTERNAL_TO_CBS.get(category, category.upper())
    rows = cats.get(cbs_key) or cats.get(category)
    if rows is None:
        return None
    # Normalise to list of [team, value]
    result = []
    for r in rows:
        if isinstance(r, (list, tuple)) and len(r) >= 2:
            result.append([str(r[0]), float(r[1])])
        elif isinstance(r, dict):
            t = r.get("team") or r.get("Team")
            v = r.get("value") or r.get("Value") or r.get("pts") or r.get("val")
            if t is not None and v is not None:
                result.append([str(t), float(v)])
    return result if result else None


# ---------------------------------------------------------------------------
# Position lookup
# ---------------------------------------------------------------------------

def get_category_position(
    team: str,
    category: str,
    standings: dict,
) -> Optional[CategoryPosition]:
    """
    Return the team's current position in a single category.

    Args:
        team:      team name (e.g. "Trade Winds")
        category:  internal category name (e.g. "avg", "hr", "sv")
        standings: loaded standings dict

    Returns:
        CategoryPosition, or None if data is unavailable.
    """
    rows = _get_category_rows(standings, category)
    if rows is None:
        return None

    n = len(rows)
    team_lower = team.lower().strip()
    team_idx = None
    team_val = None

    for i, (t, v) in enumerate(rows):
        if t.lower().strip() == team_lower:
            team_idx = i
            team_val = v
            break

    if team_idx is None:
        return None

    rank = team_idx + 1  # 1-indexed, rows already sorted best-first

    # Gap to above (team at rank-1)
    if team_idx > 0:
        above_team  = rows[team_idx - 1][0]
        above_val   = rows[team_idx - 1][1]
        gap_above   = abs(above_val - team_val)
    else:
        above_team  = None
        gap_above   = None

    # Gap to below (team at rank+1)
    if team_idx < n - 1:
        below_team  = rows[team_idx + 1][0]
        below_val   = rows[team_idx + 1][1]
        gap_below   = abs(team_val - below_val)
    else:
        below_team  = None
        gap_below   = None

    return CategoryPosition(
        category      = category,
        current_rank  = rank,
        current_value = team_val,
        gap_to_above  = gap_above,
        gap_to_below  = gap_below,
        above_team    = above_team,
        below_team    = below_team,
        n_teams       = n,
        is_rate_stat  = category in RATE_CATS,
    )


# ---------------------------------------------------------------------------
# Rank estimation helpers
# ---------------------------------------------------------------------------
