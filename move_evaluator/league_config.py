"""
league_config.py -- Per-year AYRL league configuration.

Centralizes facts that change from season to season:
  - Number of AYRL fantasy teams
  - Eligible / excluded MLB franchises
  - Budget and roster slot constants
  - MLB regular-season calendar and draft date
  - The AYRL fantasy team names

Season rollover checklist (do this each winter, before the draft):
  1. Add a LeagueConfig for the new year (copy the prior year).
  2. Set season_start / season_end from the published MLB schedule and
     draft_date from the bylaws (last Saturday in March).
  3. Update fantasy_teams if any AYRL team joined, left, or was renamed.
  4. Update eligible/excluded MLB teams from the new bylaws; set confirmed=True.
  Everything else (default years, season windows, the weekly email cutoff)
  reads from here, so no other file needs a year edited.

Public API:
  get_league_config(year)       -> LeagueConfig
  current_year(today=None)      -> int  (latest configured year <= today's year)
  season_dates(year)            -> (opening_day, last_day) as datetime.date
  season_fraction_elapsed(year, today=None)    -> float in [0, 1]
  season_fraction_remaining(year, today=None)  -> float in [0, 1]
  fantasy_teams(year)           -> tuple of AYRL team names
  MY_TEAM                       -> "Trade Winds"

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
from datetime import date
from typing import Optional


# The user's own AYRL team. Single source for every module's default.
MY_TEAM: str = "Trade Winds"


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
    season_start:       Optional[date] = None   # MLB traditional Opening Day
    season_end:         Optional[date] = None   # last day of the MLB regular season
    draft_date:         Optional[date] = None   # AYRL auction day
    draft_budget:       int = 260               # auction dollars per team
    fantasy_teams:      tuple = ()              # AYRL team names that season
    confirmed:          bool = True             # False until that year's bylaws arrive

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
# Provenance: the CBS standings record only the 10 category values per team
# (no AB or IP), so these are estimated from category totals. The 2026 audit
# (audit/2026/valuation T1_6) backed out each team's AB from its hits-based
# AVG and counting totals and its IP from K, W, ERA and WHIP: AB ran 6,455 to
# 7,975 per team (about 7,000 typical) and IP 966 to 1,473 (about 1,290
# typical). The earlier roster-arithmetic constants (5,500 AB, 1,440 IP)
# overweighted AVG by about 28% and underweighted ERA/WHIP by about 10%.
# League minimum thresholds (4200 AB REHAB Rule, 900 IP Midgets Rule) bound
# them from below.
#
# How to update: if a CBS scrape ever exposes team AB/IP, set these to the
# multi-year mean per-team value, rounded to the nearest 10.
TEAM_AB_FULL: int = 7000
TEAM_IP_FULL: int = 1290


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

# AYRL fantasy teams. 2025 had 13 (White Knights left after 2025).
_TEAMS_2026: tuple = (
    "Big Reds Roids", "Bombers", "Boulders", "Gems", "Globetrotters",
    "Hanover Shoes", "Lancers", "Legacy", "OGs", "Stompers",
    "Trade Winds", "Yankees",
)
_TEAMS_2025: tuple = tuple(sorted(_TEAMS_2026 + ("White Knights",)))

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

    2027: LeagueConfig(
        year               = 2027,
        n_teams            = 12,
        total_units        = 100,
        bat_roster_spots   = 14,
        pit_roster_spots   = 9,
        bat_budget_frac    = 0.67,
        pit_budget_frac    = 0.33,
        eligible_mlb_teams = _ELIGIBLE_2026,
        excluded_mlb_teams = _EXCLUDED_2026,
        notes              = "PROVISIONAL: copied from 2026 until the 2027 bylaws arrive. "
                             "MLB dates from the published 2027 schedule (Netflix opener "
                             "Mar 24; traditional Opening Day Mar 25; ends Sep 26). The CBA "
                             "expires Dec 1, 2026; revisit dates if a work stoppage shifts them.",
        season_start       = date(2027, 3, 25),
        season_end         = date(2027, 9, 26),
        draft_date         = date(2027, 3, 27),
        fantasy_teams      = _TEAMS_2026,
        confirmed          = False,
    ),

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
        season_start       = date(2026, 3, 26),
        season_end         = date(2026, 9, 27),
        draft_date         = date(2026, 3, 28),
        fantasy_teams      = _TEAMS_2026,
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
        season_start       = date(2025, 3, 27),
        season_end         = date(2025, 9, 28),
        fantasy_teams      = _TEAMS_2025,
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
        season_start       = date(2024, 3, 28),
        season_end         = date(2024, 9, 29),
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
        season_start       = date(2023, 3, 30),
        season_end         = date(2023, 10, 1),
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
        season_start       = date(2022, 4, 7),
        season_end         = date(2022, 10, 5),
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
        season_start       = date(2021, 4, 1),
        season_end         = date(2021, 10, 3),
    ),
}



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
        return _CONFIGS[current_year()]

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


def current_year(today: Optional[date] = None) -> int:
    """
    The AYRL season the tool should work on: the latest configured year that
    is not after today's calendar year.

    October to December this is the season just finished (useful for review);
    from January 1 it is the upcoming season (draft prep). If the calendar
    year has no config yet, the latest configured year is returned, so a
    missing entry degrades to last season rather than crashing.
    """
    today = today or date.today()
    eligible = [y for y in _CONFIGS if y <= today.year]
    return max(eligible) if eligible else min(_CONFIGS)


def season_dates(year: Optional[int] = None) -> tuple[date, date]:
    """(Opening Day, last regular-season day) for the year.

    Years without explicit dates fall back to the typical Mar 26 to Sep 27
    window, the constants the forecast and evaluator used before 2027.
    """
    year = year or current_year()
    cfg = _CONFIGS.get(year)
    start = cfg.season_start if cfg and cfg.season_start else date(year, 3, 26)
    end = cfg.season_end if cfg and cfg.season_end else date(year, 9, 27)
    return start, end


def season_fraction_elapsed(year: Optional[int] = None,
                            today: Optional[date] = None) -> float:
    """Calendar fraction of the regular season already played, in [0, 1]."""
    start, end = season_dates(year)
    today = today or date.today()
    total = (end - start).days
    if total <= 0:
        return 0.0
    return min(max((today - start).days / total, 0.0), 1.0)


def season_fraction_remaining(year: Optional[int] = None,
                              today: Optional[date] = None) -> float:
    """Calendar fraction of the regular season still to play, in [0, 1]."""
    return 1.0 - season_fraction_elapsed(year, today)


def fantasy_teams(year: Optional[int] = None) -> tuple:
    """AYRL team names for the year (falls back to the nearest year that has them)."""
    year = year or current_year()
    if year in _CONFIGS and _CONFIGS[year].fantasy_teams:
        return _CONFIGS[year].fantasy_teams
    with_teams = [y for y in _CONFIGS if _CONFIGS[y].fantasy_teams]
    nearest = min(with_teams, key=lambda y: (abs(y - year), -y))
    return _CONFIGS[nearest].fantasy_teams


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

    yr = current_year()
    print(f"\nCurrent year: {yr}  season {season_dates(yr)[0]} to {season_dates(yr)[1]}")
    print(f"\n{yr} eligible teams:")
    cfg26 = get_league_config(yr)
    print("  " + ", ".join(sorted(cfg26.eligible_mlb_teams)))
    print(f"\n{yr} excluded teams:")
    print("  " + ", ".join(sorted(cfg26.excluded_mlb_teams)))
    print(f"\nNotes: {cfg26.notes}")
