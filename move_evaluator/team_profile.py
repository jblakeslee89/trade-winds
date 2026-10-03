"""
team_profile.py -- Per-team roster SGP profiling for Phase 4A.

For each AYRL team, evaluates the current roster (from roster.py) against
the league standings and identifies categorical weaknesses. The weakness
strings are used by evaluator.py to populate OpponentImpact.roster_need.

Public API:
  build_all_profiles(year, rosters, standings) -> dict[str, TeamProfile]
  get_team_profile(team, year)                 -> TeamProfile | None
  save_profiles(profiles, year)                -> Path
  load_profiles(year)                          -> dict[str, TeamProfile] | None
  roster_need_str(profile, player_in_side)     -> str

Design notes:
  - SGP computation uses sgp_engine.compute_player_sgp() (same as evaluator.py)
  - Projections are fetched via projections.get_player_projection() for each
    rostered player. Players with no projection are skipped (typical for
    bench depth/backups).
  - "Weak category" = team ranks in the bottom third of the league in that
    category AND the pickup player would contribute meaningfully (SGP > 0).
  - The profile is cached to data/rosters/profiles_{year}.json and is
    invalidated automatically when rosters.json is newer than profiles.json.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from sgp_engine import (
    BATTING_CATS,
    PITCHING_CATS,
    load_or_compute_denominators,
    compute_player_sgp,
)
from standings_context import (
    get_category_position,
    MY_TEAM,
)
from league_config import current_year

# Optional: per-year league config for dynamic n_teams default
try:
    from league_config import get_league_config as _get_league_config
    _HAS_LEAGUE_CONFIG = True
except ImportError:
    _HAS_LEAGUE_CONFIG = False
    _get_league_config = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BASE_DIR    = Path(__file__).parent
ROSTER_DIR  = BASE_DIR / "data" / "rosters"
ROSTER_DIR.mkdir(parents=True, exist_ok=True)

# Fallback n_teams used only when no standings data and league_config unavailable.
# Prefer get_league_config(year).n_teams (see _build_team_profile).
_N_TEAMS_FALLBACK = 12


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class CategoryStrength:
    """A team's strength/weakness in one scoring category."""
    category:    str           # internal name: "avg", "hr", etc.
    rank:        int           # 1 = best in league
    n_teams:     int           # total teams in standings
    sgp_total:   float         # estimated total team SGP in this category
    is_weak:     bool          # rank > n_teams * 2/3  (bottom third)
    is_strong:   bool          # rank <= N_TEAMS // 4  (top quarter)


@dataclass
class TeamProfile:
    """Aggregated profile of one AYRL team's roster strengths/weaknesses."""
    team_name:     str
    year:          int
    n_players:     int                                  # rostered players evaluated
    n_no_proj:     int                                  # players with no projection
    categories:    dict[str, CategoryStrength] = field(default_factory=dict)
    weak_batting:  list[str] = field(default_factory=list)   # weak batting cats
    weak_pitching: list[str] = field(default_factory=list)   # weak pitching cats
    top_needs:     list[str] = field(default_factory=list)   # ordered: weakest first

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "TeamProfile":
        cats = {
            k: CategoryStrength(**v) if isinstance(v, dict) else v
            for k, v in d.get("categories", {}).items()
        }
        return cls(
            team_name     = d["team_name"],
            year          = d["year"],
            n_players     = d.get("n_players", 0),
            n_no_proj     = d.get("n_no_proj", 0),
            categories    = cats,
            weak_batting  = d.get("weak_batting", []),
            weak_pitching = d.get("weak_pitching", []),
            top_needs     = d.get("top_needs", []),
        )


# ---------------------------------------------------------------------------
# Roster SGP aggregation
# ---------------------------------------------------------------------------

def _aggregate_roster_sgp(
    players: list[dict],
    denominators: dict[str, float],
) -> dict[str, float]:
    """
    Sum the projected SGP across all rostered players for each category.

    Uses projections.get_player_projection() for each player; skips those
    with no available projection (no-shows in ATC/Steamer/ZiPS).

    Returns:
        dict: category -> total_sgp  (batting and pitching combined)
        Also returns a "_n_players" and "_n_no_proj" count.
    """
    try:
        from projections import get_player_projection
    except ImportError:
        return {}

    total_sgp: dict[str, float] = {c: 0.0 for c in BATTING_CATS + PITCHING_CATS}
    n_players  = 0
    n_no_proj  = 0

    for p in players:
        name   = p.get("player_name", "")
        on_il  = p.get("on_il", False)
        if not name:
            continue

        # Skip IL players for SGP aggregation (they contribute nothing while hurt)
        if on_il:
            n_no_proj += 1
            continue

        try:
            proj = get_player_projection(name)
        except Exception:
            proj = None

        if not proj:
            n_no_proj += 1
            continue

        # Determine side from projection keys
        has_batting  = any(k in proj for k in ("hr", "rbi", "r", "sb", "avg"))
        has_pitching = any(k in proj for k in ("era", "whip", "w", "k", "sv"))
        side = "pitching" if (has_pitching and not has_batting) else "batting"

        try:
            sgp = compute_player_sgp(proj, denominators=denominators, side=side)
        except Exception:
            n_no_proj += 1
            continue

        for cat in (BATTING_CATS if side == "batting" else PITCHING_CATS):
            total_sgp[cat] = total_sgp.get(cat, 0.0) + sgp.get(cat, 0.0)

        n_players += 1

    total_sgp["_n_players"] = float(n_players)
    total_sgp["_n_proj"]    = float(n_players)
    total_sgp["_n_no_proj"] = float(n_no_proj)
    return total_sgp


# ---------------------------------------------------------------------------
# Profile builder
# ---------------------------------------------------------------------------

def _build_team_profile(
    team_name: str,
    year: int,
    players: list[dict],
    standings: Optional[dict],
    denominators: dict[str, float],
) -> TeamProfile:
    """Build a TeamProfile for one team."""
    sgp_totals = _aggregate_roster_sgp(players, denominators)
    n_players  = int(sgp_totals.pop("_n_players", 0))
    sgp_totals.pop("_n_proj", None)
    n_no_proj  = int(sgp_totals.pop("_n_no_proj", 0))

    categories: dict[str, CategoryStrength] = {}
    weak_batting:  list[str] = []
    weak_pitching: list[str] = []

    all_cats = BATTING_CATS + PITCHING_CATS

    # Resolve default n_teams from league config when no standings are available.
    # Standings override this when present (pos.n_teams reflects the actual count).
    _default_n_teams = _N_TEAMS_FALLBACK
    if _HAS_LEAGUE_CONFIG and _get_league_config is not None:
        try:
            _default_n_teams = _get_league_config(year).n_teams
        except Exception:
            pass

    for cat in all_cats:
        rank    = 0
        n_teams = _default_n_teams

        if standings:
            pos = get_category_position(team_name, cat, standings)
            if pos:
                rank    = pos.current_rank
                n_teams = pos.n_teams  # authoritative: from actual standings data

        # Compute thresholds dynamically from the actual n_teams this year.
        # "weak" = bottom third; "strong" = top quarter.
        weak_threshold   = int(n_teams * 2 / 3)
        strong_threshold = max(1, n_teams // 4)

        is_weak   = rank > weak_threshold   if rank > 0 else False
        is_strong = rank <= strong_threshold if rank > 0 else False

        cs = CategoryStrength(
            category  = cat,
            rank      = rank,
            n_teams   = n_teams,
            sgp_total = round(sgp_totals.get(cat, 0.0), 3),
            is_weak   = is_weak,
            is_strong = is_strong,
        )
        categories[cat] = cs

        if is_weak:
            if cat in BATTING_CATS:
                weak_batting.append(cat)
            else:
                weak_pitching.append(cat)

    # Order weak categories by rank (worst first)
    def _sort_key(cat: str) -> int:
        cs = categories.get(cat)
        return -(cs.rank if cs else 0)  # most negative = worst (highest rank number)

    weak_batting.sort(key=_sort_key)
    weak_pitching.sort(key=_sort_key)

    top_needs = weak_batting[:3] + weak_pitching[:3]

    return TeamProfile(
        team_name     = team_name,
        year          = year,
        n_players     = n_players,
        n_no_proj     = n_no_proj,
        categories    = categories,
        weak_batting  = weak_batting,
        weak_pitching = weak_pitching,
        top_needs     = top_needs,
    )


def build_all_profiles(
    year: int,
    rosters: dict[str, list[dict]],
    standings: Optional[dict] = None,
) -> dict[str, "TeamProfile"]:
    """
    Build TeamProfile objects for every team in the roster dict.

    Args:
        year:      season year
        rosters:   team_name -> list[player dicts] (from roster.load_rosters())
        standings: loaded standings dict (from standings_context.load_current_standings())
                   or None (profiles will have rank=0 for all categories)

    Returns:
        dict: team_name -> TeamProfile
    """
    denominators = load_or_compute_denominators()
    profiles: dict[str, TeamProfile] = {}

    for team_name, players in rosters.items():
        profile = _build_team_profile(
            team_name   = team_name,
            year        = year,
            players     = players,
            standings   = standings,
            denominators = denominators,
        )
        profiles[team_name] = profile

    return profiles


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def save_profiles(profiles: dict[str, "TeamProfile"], year: int) -> Path:
    """
    Save profiles to data/rosters/profiles_{year}.json.

    Returns:
        Path to the saved file.
    """
    ROSTER_DIR.mkdir(parents=True, exist_ok=True)
    out = ROSTER_DIR / f"profiles_{year}.json"
    data = {name: p.to_dict() for name, p in profiles.items()}
    with open(out, "w") as f:
        json.dump(data, f, indent=2)
    return out


def load_profiles(year: int) -> Optional[dict[str, "TeamProfile"]]:
    """
    Load cached profiles from data/rosters/profiles_{year}.json.

    Returns None if the file does not exist. Also returns None (invalidate)
    if rosters_{year}.json is newer than profiles_{year}.json (stale cache).
    """
    profiles_path = ROSTER_DIR / f"profiles_{year}.json"
    rosters_path  = ROSTER_DIR / f"rosters_{year}.json"

    if not profiles_path.exists():
        return None

    # Invalidate if the roster data is newer than the profiles
    if rosters_path.exists():
        if rosters_path.stat().st_mtime > profiles_path.stat().st_mtime:
            return None

    try:
        with open(profiles_path) as f:
            raw = json.load(f)
        return {name: TeamProfile.from_dict(d) for name, d in raw.items()}
    except Exception:
        return None


def get_team_profile(team: str, year: int) -> Optional["TeamProfile"]:
    """
    Return the cached TeamProfile for a single team.

    Args:
        team: team name (case-insensitive exact match)
        year: season year

    Returns:
        TeamProfile or None if no data is available.
    """
    profiles = load_profiles(year)
    if not profiles:
        return None
    team_lower = team.lower().strip()
    for name, profile in profiles.items():
        if name.lower().strip() == team_lower:
            return profile
    return None


# ---------------------------------------------------------------------------
# Roster need string builder
# ---------------------------------------------------------------------------

# Human-readable label per internal category name
_CAT_LABEL: dict[str, str] = {
    "avg": "AVG", "hr": "HR", "rbi": "RBI", "r": "R", "sb": "SB",
    "era": "ERA", "whip": "WHIP", "w": "W", "k": "K", "sv": "SV",
}

def roster_need_str(
    profile: Optional["TeamProfile"],
    player_in_side: str,
    max_cats: int = 2,
) -> str:
    """
    Build a human-readable roster need string from a team's profile.

    Args:
        profile:        TeamProfile for the opponent team (None = fallback)
        player_in_side: "batting" or "pitching" (the side of the player being
                        picked up, to focus on relevant categories)
        max_cats:       max number of weak categories to mention (default 2)

    Returns:
        A short string like "weak in SB, HR (rank 10, 8)" or
        "weak in ERA (rank 9)" or "needs SP depth" or "balanced roster".
    """
    if profile is None:
        # Graceful fallback when no profile exists
        return f"{'OF/1B' if player_in_side == 'batting' else 'SP/RP'} depth"

    # Pick the relevant weak categories based on the player's side
    if player_in_side == "batting":
        weak_cats = profile.weak_batting[:max_cats]
    else:
        weak_cats = profile.weak_pitching[:max_cats]

    if not weak_cats:
        # No specific weakness on this side; check the other side to mention overall balance
        other_weak = (
            profile.weak_pitching if player_in_side == "batting" else profile.weak_batting
        )
        if not other_weak:
            return "balanced roster"
        # They are weak on the OTHER side; for this player it's less relevant
        return f"{'OF/1B' if player_in_side == 'batting' else 'SP/RP'} depth (not primary need)"

    parts = []
    for cat in weak_cats:
        cs = profile.categories.get(cat)
        rank_str = f"rank {cs.rank}" if cs and cs.rank > 0 else ""
        label = _CAT_LABEL.get(cat, cat.upper())
        if rank_str:
            parts.append(f"{label} ({rank_str})")
        else:
            parts.append(label)

    return "weak in " + ", ".join(parts)


# ---------------------------------------------------------------------------
# Convenience: build or load profiles (used by evaluator.py)
# ---------------------------------------------------------------------------

def get_or_build_profiles(year: int) -> Optional[dict[str, "TeamProfile"]]:
    """
    Load cached profiles if fresh; returns None if no roster data is available.

    Does NOT attempt a live CBS scrape (that requires user-triggered refresh).
    """
    profiles = load_profiles(year)
    if profiles is not None:
        return profiles

    # Try to build from cached rosters + standings
    from roster import load_rosters
    rosters = load_rosters(year)
    if not rosters:
        return None

    try:
        from standings_context import load_current_standings
        standings = load_current_standings(year)
    except Exception:
        standings = None

    profiles = build_all_profiles(year, rosters, standings)
    if profiles:
        save_profiles(profiles, year)
    return profiles if profiles else None


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build AYRL team SGP profiles")
    parser.add_argument("--year", type=int, default=current_year())
    parser.add_argument("--rebuild", action="store_true",
                        help="Force rebuild even if cache exists")
    args = parser.parse_args()

    if args.rebuild:
        from roster import load_rosters
        rosters = load_rosters(args.year)
        if not rosters:
            print(f"No roster data found for {args.year}. Run roster.py first.")
            raise SystemExit(1)

        from standings_context import load_current_standings
        standings = load_current_standings(args.year)
        profiles = build_all_profiles(args.year, rosters, standings)
        out = save_profiles(profiles, args.year)
        print(f"Profiles saved to {out}")
    else:
        profiles = get_or_build_profiles(args.year)
        if not profiles:
            print(f"No roster data for {args.year}. Run 'python3 roster.py --year {args.year}' first.")
            raise SystemExit(1)

    print(f"\nTeam profiles for {args.year}:")
    print(f"{'Team':30s}  {'Players':>7}  {'No proj':>7}  Weak batting  Weak pitching")
    print("-" * 80)
    for name, p in sorted(profiles.items()):
        wb = ", ".join(_CAT_LABEL.get(c, c) for c in p.weak_batting) or "none"
        wp = ", ".join(_CAT_LABEL.get(c, c) for c in p.weak_pitching) or "none"
        print(f"  {name:28s}  {p.n_players:>7}  {p.n_no_proj:>7}  {wb:14s}  {wp}")

    print()
    my_profile = profiles.get(MY_TEAM)
    if my_profile:
        print(f"\n{MY_TEAM} detailed category ranks:")
        for cat in BATTING_CATS + PITCHING_CATS:
            cs = my_profile.categories.get(cat)
            if cs:
                flag = " [WEAK]" if cs.is_weak else (" [STRONG]" if cs.is_strong else "")
                print(f"  {_CAT_LABEL.get(cat, cat):6s}  rank {cs.rank:2d}/{cs.n_teams}  "
                      f"SGP {cs.sgp_total:+.2f}{flag}")
