"""
league_config.py -- Per-year AYRL league configuration.

Centralizes facts that change from season to season:
  - Number of AYRL fantasy teams
  - Eligible / excluded MLB franchises
  - Budget and roster slot constants

Public API:
  get_league_config(year)  -> LeagueConfig
  current_year()           -> int  (current or most recent configured year)

Usage:
  from league_config import get_league_config
  cfg = get_league_config(2026)
  n_teams = cfg.n_teams
  eligible = cfg.eligible_mlb_teams  # frozenset of Fangraphs abbreviations

Design notes:
  - All MLB team abbreviations use Fangraphs conventions, which may differ from
    CBS Sports or Baseball Reference (e.g. WSN not WSH, CHW not CWS).
  - Athletics moved from Oakland (OAK) to Sacramento/Las Vegas; Fangraphs uses
    ATH starting with the 2025 season. Configs before 2025 use OAK.
  - When a year is not explicitly configured, get_league_config() falls back to
    the most recent year's config with a warning.
  - Source of truth for 2026: "2026 AYRL Clean Bylaws.pdf" Section 4.
    All prior years are best-available approximations -- update when bylaws change.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Optional


# ---------------------------------------------------------------------------
# Data class
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LeagueConfig:
    """Immutable per-year AYRL league configuration."""
    year:               int
    n_teams:            int               # Number of AYRL fantasy teams
    total_units:        int               # FAAB units per team (before season)
    bat_roster_spots:   int               # Active hitter slots per team
    pit_roster_spots:   int               # Active pitcher slots per team
    bat_budget_frac:    float             # Fraction of total units for batters
    pit_budget_frac:    float             # Fraction of total units for pitchers
    eligible_mlb_teams: frozenset         # Fangraphs abbreviations of eligible teams
    excluded_mlb_teams: frozenset         # Fangraphs abbreviations of excluded teams
    notes:              str = ""

    @property
    def total_budget(self) -> int:
        """Total units in the entire league auction pool (n_teams * total_units)."""
        return self.n_teams * self.total_units

    @property
    def bat_budget(self) -> int:
        """Units allocated to the batting pool."""
        return int(round(self.total_budget * self.bat_budget_frac))

    @property
    def pit_budget(self) -> int:
        """Units allocated to the pitching pool."""
        return int(round(self.total_budget * self.pit_budget_frac))

    @property
    def bat_spots_total(self) -> int:
        """Total batting roster spots across the whole league."""
        return self.bat_roster_spots * self.n_teams

    @property
    def pit_spots_total(self) -> int:
        """Total pitching roster spots across the whole league."""
        return self.pit_roster_spots * self.n_teams

    @property
    def roster_spots_total(self) -> int:
        """Total roster spots across the whole league."""
        return (self.bat_roster_spots + self.pit_roster_spots) * self.n_teams


# ---------------------------------------------------------------------------
# Representative full-season team totals (AB, IP)
# ---------------------------------------------------------------------------
# Used by sgp_engine.py to weight rate-stat (AVG, ERA, WHIP) marginals:
# a player's rate contribution is scaled by his AB (or IP) share of a full
# AYRL team's season total.
#
# Provenance: the AYRL standings history (data/league_history/
# standings_2021.json .. standings_2025.json) records only the 10 roto
# category values per team -- no team AB or IP -- so these CANNOT be
# calibrated from league history. They are roster-arithmetic estimates:
#   TEAM_AB_FULL: 14 active hitter slots * ~395 effective AB per slot ~ 5500
#   TEAM_IP_FULL:  9 active pitcher slots * ~160 IP per slot          ~ 1440
# Cross-check (2026 blended projections, eligible-team pool): counting the
# top 14*12 hitters at full projected AB gives ~6640 AB/team and the top
# 9*12 pitchers ~1370 IP/team; those are zero-downtime upper bounds, so the
# constants below (which allow for injuries, bench churn, and part-timers)
# sit plausibly beneath/near them. League minimum thresholds (4200 AB REHAB
# Rule, 900 IP Midgets Rule) bound them from below.
#
# How to update: if the CBS standings scrape ever exposes team AB/IP, set
# these to the multi-year mean per-team value (divide each season's total by
# that season's own num_teams -- 2024/2025 had 13 teams) rounded to the
# nearest 10, and note the source years here.
TEAM_AB_FULL: int = 5500
TEAM_IP_FULL: int = 1440


# ---------------------------------------------------------------------------
# 2026 eligible teams (confirmed from bylaws Section 4)
# ---------------------------------------------------------------------------
# 22 eligible franchises; 8 excluded (Angels, Cardinals, Guardians, Rockies,
# Nationals, Marlins, White Sox, Rangers).

_ELIGIBLE_2026: frozenset = frozenset({
    "HOU",  # Astros
    "ATH",  # Athletics (Sacramento/Las Vegas)
    "TOR",  # Blue Jays
    "ATL",  # Braves
    "MIL",  # Brewers
    "CHC",  # Cubs
    "ARI",  # Diamondbacks
    "LAD",  # Dodgers
    "SFG",  # Giants
    "SEA",  # Mariners
    "NYM",  # Mets
    "BAL",  # Orioles
    "SDP",  # Padres
    "PHI",  # Phillies
    "PIT",  # Pirates
    "TBR",  # Rays
    "CIN",  # Reds
    "BOS",  # Red Sox
    "KCR",  # Royals
    "DET",  # Tigers
    "MIN",  # Twins
    "NYY",  # Yankees
})

_EXCLUDED_2026: frozenset = frozenset({
    "LAA",  # Angels
    "STL",  # Cardinals
    "CLE",  # Guardians
    "COL",  # Rockies
    "WSN",  # Nationals (Fangraphs uses WSN, not WSH)
    "MIA",  # Marlins
    "CHW",  # White Sox (Fangraphs uses CHW, not CWS)
    "TEX",  # Rangers
})

# 2025 -- same excluded teams as 2026 (best approximation; Athletics now ATH).
# n_teams assumed 12 (same as 2026); update if different.
_ELIGIBLE_2025: frozenset = _ELIGIBLE_2026  # ATH is correct for 2025+
_EXCLUDED_2025: frozenset = _EXCLUDED_2026

# 2024 -- 13 teams confirmed from standings data.
# Athletics were still OAK in 2024. Otherwise same exclusion list assumed.
_ELIGIBLE_2024: frozenset = frozenset(
    (_ELIGIBLE_2026 - {"ATH"}) | {"OAK"}
)
_EXCLUDED_2024: frozenset = _EXCLUDED_2026  # assumed same; verify if needed

# 2023 -- n_teams assumed 12; same exclusions assumed. Athletics = OAK.
_ELIGIBLE_2023: frozenset = _ELIGIBLE_2024
_EXCLUDED_2023: frozenset = _EXCLUDED_2026

# 2022 -- same assumptions.
_ELIGIBLE_2022: frozenset = _ELIGIBLE_2024
_EXCLUDED_2022: frozenset = _EXCLUDED_2026

# 2021 -- same assumptions.
_ELIGIBLE_2021: frozenset = _ELIGIBLE_2024
_EXCLUDED_2021: frozenset = _EXCLUDED_2026


# ---------------------------------------------------------------------------
# Configuration registry
# ---------------------------------------------------------------------------

_CONFIGS: dict[int, LeagueConfig] = {

    2026: LeagueConfig(
        year               = 2026,
        n_teams            = 12,
        total_units        = 100,
        bat_roster_spots   = 14,
        pit_roster_spots   = 9,
        bat_budget_frac    = 0.67,
        pit_budget_frac    = 0.33,
        eligible_mlb_teams = _ELIGIBLE_2026,
        excluded_mlb_teams = _EXCLUDED_2026,
        notes              = "Confirmed from 2026 AYRL Clean Bylaws.pdf Section 4.",
    ),

    2025: LeagueConfig(
        year               = 2025,
        n_teams            = 13,
        total_units        = 100,
        bat_roster_spots   = 14,
        pit_roster_spots   = 9,
        bat_budget_frac    = 0.67,
        pit_budget_frac    = 0.33,
        eligible_mlb_teams = _ELIGIBLE_2025,
        excluded_mlb_teams = _EXCLUDED_2025,
        notes              = "n_teams=13 confirmed from standings_2025.json (includes White Knights, "
                             "who left after 2025). Excluded teams assumed same as 2026.",
    ),

    2024: LeagueConfig(
        year               = 2024,
        n_teams            = 13,
        total_units        = 100,
        bat_roster_spots   = 14,
        pit_roster_spots   = 9,
        bat_budget_frac    = 0.67,
        pit_budget_frac    = 0.33,
        eligible_mlb_teams = _ELIGIBLE_2024,
        excluded_mlb_teams = _EXCLUDED_2024,
        notes              = "n_teams=13 confirmed from standings_2024.json. Athletics = OAK. "
                             "Excluded teams assumed same as 2026; verify against 2024 bylaws.",
    ),

    2023: LeagueConfig(
        year               = 2023,
        n_teams            = 12,
        total_units        = 100,
        bat_roster_spots   = 14,
        pit_roster_spots   = 9,
        bat_budget_frac    = 0.67,
        pit_budget_frac    = 0.33,
        eligible_mlb_teams = _ELIGIBLE_2023,
        excluded_mlb_teams = _EXCLUDED_2023,
        notes              = "n_teams assumed 12; excluded teams assumed same as 2026. "
                             "Athletics = OAK. Update from bylaws if needed.",
    ),

    2022: LeagueConfig(
        year               = 2022,
        n_teams            = 12,
        total_units        = 100,
        bat_roster_spots   = 14,
        pit_roster_spots   = 9,
        bat_budget_frac    = 0.67,
        pit_budget_frac    = 0.33,
        eligible_mlb_teams = _ELIGIBLE_2022,
        excluded_mlb_teams = _EXCLUDED_2022,
        notes              = "n_teams assumed 12; excluded teams assumed same as 2026. "
                             "Athletics = OAK. Update from bylaws if needed.",
    ),

    2021: LeagueConfig(
        year               = 2021,
        n_teams            = 12,
        total_units        = 100,
        bat_roster_spots   = 14,
        pit_roster_spots   = 9,
        bat_budget_frac    = 0.67,
        pit_budget_frac    = 0.33,
        eligible_mlb_teams = _ELIGIBLE_2021,
        excluded_mlb_teams = _EXCLUDED_2021,
        notes              = "n_teams assumed 12; excluded teams assumed same as 2026. "
                             "Athletics = OAK. Update from bylaws if needed.",
    ),
}

# Year of most recent confirmed config (update when new bylaws arrive)
_LATEST_CONFIRMED_YEAR: int = 2026


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_league_config(year: Optional[int] = None) -> LeagueConfig:
    """
    Return the LeagueConfig for the given year.

    Args:
        year: season year (e.g. 2026). If None, returns the most recent
              configured year.

    Returns:
        LeagueConfig for that year. If the exact year is not in the registry,
        falls back to the most recent year with a warning.
    """
    if year is None:
        return _CONFIGS[_LATEST_CONFIRMED_YEAR]

    if year in _CONFIGS:
        return _CONFIGS[year]

    # Fall back to nearest available year
    available = sorted(_CONFIGS.keys())
    if year > max(available):
        fallback = max(available)
    elif year < min(available):
        fallback = min(available)
    else:
        # Find closest
        fallback = min(available, key=lambda y: abs(y - year))

    warnings.warn(
        f"[league_config] No configuration found for {year}. "
        f"Falling back to {fallback}. Add a {year} entry to league_config.py "
        "when bylaws for that season are available.",
        stacklevel=2,
    )
    return _CONFIGS[fallback]


def current_year() -> int:
    """Return the most recent configured year."""
    return _LATEST_CONFIRMED_YEAR


def list_configured_years() -> list[int]:
    """Return sorted list of all years with explicit configurations."""
    return sorted(_CONFIGS.keys())


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("AYRL League Configurations\n")
    print(f"{'Year':>6}  {'Teams':>5}  {'Units':>6}  {'Bat$':>5}  {'Pit$':>5}  "
          f"{'BatSpots':>9}  {'PitSpots':>9}  {'Eligible MLB':>14}")
    print("-" * 90)
    for yr in list_configured_years():
        cfg = get_league_config(yr)
        print(
            f"  {yr:>4}  {cfg.n_teams:>5}  {cfg.total_units:>6}  "
            f"{cfg.bat_budget:>5}  {cfg.pit_budget:>5}  "
            f"{cfg.bat_spots_total:>9}  {cfg.pit_spots_total:>9}  "
            f"{len(cfg.eligible_mlb_teams):>14}"
        )

    print("\n2026 eligible teams:")
    cfg26 = get_league_config(2026)
    print("  " + ", ".join(sorted(cfg26.eligible_mlb_teams)))
    print("\n2026 excluded teams:")
    print("  " + ", ".join(sorted(cfg26.excluded_mlb_teams)))
    print(f"\nNotes: {cfg26.notes}")
