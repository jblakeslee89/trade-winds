"""
draft_tracker.py -- Live auction state management for the AYRL draft.

Tracks all 12 teams' picks, budgets, roster composition, and best-available
players during the live revolving auction. Pure data layer with no UI code.

State is persisted to data/draft_log/draft_{year}.json on every pick so
the app can be closed and reopened without losing progress.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

import pandas as pd

from projections import _normalize_input_name

BASE_DIR = Path(__file__).parent
DRAFT_LOG_DIR = BASE_DIR / "data" / "draft_log"
DRAFT_LOG_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# AYRL team names (2026)
# ---------------------------------------------------------------------------

AYRL_TEAMS: list[str] = [
    "Big Reds Roids",
    "Bombers",
    "Boulders",
    "Gems",
    "Globetrotters",
    "Hanover Shoes",
    "Lancers",
    "Legacy",
    "OGs",
    "Stompers",
    "Trade Winds",
    "White Knights",
    "Yankees",
]

# ---------------------------------------------------------------------------
# AYRL roster requirements (Section 6 of bylaws)
# ---------------------------------------------------------------------------

DRAFT_BUDGET = 260
ROSTER_SIZE = 23
MIN_BID = 1

# Position slots each team must fill
REQUIRED_POSITIONS: dict[str, int] = {
    "C": 1,
    "1B": 1,
    "2B": 1,
    "SS": 1,
    "3B": 1,
    "OF": 5,
    "Corner": 1,   # 1B or 3B eligible
    "Middle": 1,    # 2B or SS eligible
    "DH": 2,        # any non-pitcher
    "P": 9,
}

# Which positions can fill which slots (multi-eligibility)
SLOT_ELIGIBILITY: dict[str, list[str]] = {
    "C":      ["C", "DH"],
    "1B":     ["1B", "Corner", "DH"],
    "2B":     ["2B", "Middle", "DH"],
    "SS":     ["SS", "Middle", "DH"],
    "3B":     ["3B", "Corner", "DH"],
    "OF":     ["OF", "DH"],
    "LF":     ["OF", "DH"],
    "CF":     ["OF", "DH"],
    "RF":     ["OF", "DH"],
    "DH":     ["DH"],
    "SP":     ["P"],
    "RP":     ["P"],
    "CL":     ["P"],
    "P":      ["P"],
}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class DraftPick:
    """A single draft pick."""
    pick_number: int
    player_name: str
    position: str
    team: str
    price: int
    dollar_value: float = 0.0     # pre-draft valuation
    over_under: float = 0.0       # price - dollar_value (positive = overpay)
    side: str = ""                # "batting" or "pitching"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> DraftPick:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class TeamState:
    """State of one team during the draft."""
    name: str
    budget_remaining: int = DRAFT_BUDGET
    roster: list[DraftPick] = field(default_factory=list)

    @property
    def spots_filled(self) -> int:
        return len(self.roster)

    @property
    def spots_remaining(self) -> int:
        return ROSTER_SIZE - self.spots_filled

    @property
    def max_bid(self) -> int:
        """Maximum legal bid: budget minus $1 reserved for each remaining slot."""
        if self.spots_remaining <= 1:
            return self.budget_remaining
        return self.budget_remaining - (self.spots_remaining - 1) * MIN_BID

    @property
    def positions_filled(self) -> dict[str, int]:
        """Count of players at each position."""
        counts: dict[str, int] = {}
        for pick in self.roster:
            primary = _primary_pos(pick.position)
            side = pick.side or ("pitching" if primary in ("SP", "RP", "CL", "P") else "batting")
            if side == "pitching":
                counts["P"] = counts.get("P", 0) + 1
            else:
                counts[primary] = counts.get(primary, 0) + 1
        return counts

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "budget_remaining": self.budget_remaining,
            "roster": [p.to_dict() for p in self.roster],
        }

    @classmethod
    def from_dict(cls, d: dict) -> TeamState:
        ts = cls(name=d["name"], budget_remaining=d.get("budget_remaining", DRAFT_BUDGET))
        ts.roster = [DraftPick.from_dict(p) for p in d.get("roster", [])]
        return ts


# ---------------------------------------------------------------------------
# Main tracker
# ---------------------------------------------------------------------------

class DraftTracker:
    """
    Live auction state manager.

    Usage:
        tracker = DraftTracker(year=2026, values_df=compute_draft_values())
        tracker.draft_player("Aaron Judge", "Trade Winds", 38)
        best = tracker.get_best_available(position="OF", limit=10)
        tracker.save_state()
    """

    def __init__(
        self,
        year: int = 2026,
        values_df: Optional[pd.DataFrame] = None,
        teams: Optional[list[str]] = None,
    ):
        self.year = year
        self.teams: dict[str, TeamState] = {}
        self.picks: list[DraftPick] = []

        # Initialize teams
        team_names = teams or AYRL_TEAMS
        for name in team_names:
            self.teams[name] = TeamState(name=name)

        # Player values (from draft_values.py)
        self._values_df = values_df if values_df is not None else pd.DataFrame()
        self._drafted_names: set[str] = set()

    @property
    def pick_count(self) -> int:
        return len(self.picks)

    def draft_player(
        self,
        player_name: str,
        team: str,
        price: int,
    ) -> DraftPick:
        """
        Record a draft pick. Updates team budget, roster, and available pool.

        Raises ValueError if team not found or budget exceeded.
        """
        if team not in self.teams:
            raise ValueError(f"Unknown team: {team}")

        ts = self.teams[team]
        if price > ts.max_bid:
            raise ValueError(
                f"{team} can't bid ${price}. Max bid is ${ts.max_bid} "
                f"(${ts.budget_remaining} remaining, {ts.spots_remaining} spots left)."
            )
        if ts.spots_remaining <= 0:
            raise ValueError(f"{team} roster is full ({ROSTER_SIZE} players).")

        # Look up pre-draft value (accent-normalized matching)
        dollar_value = 0.0
        position = ""
        side = ""
        norm_input = _normalize_input_name(player_name)
        if not self._values_df.empty:
            match = self._values_df[
                self._values_df["player_name"].apply(_normalize_input_name) == norm_input
            ]
            if not match.empty:
                row = match.iloc[0]
                dollar_value = float(row.get("dollar_value", 0))
                position = str(row.get("position", ""))
                side = str(row.get("side", ""))

        pick = DraftPick(
            pick_number=self.pick_count + 1,
            player_name=player_name,
            position=position,
            team=team,
            price=price,
            dollar_value=dollar_value,
            over_under=round(price - dollar_value, 1),
            side=side,
        )

        self.picks.append(pick)
        ts.roster.append(pick)
        ts.budget_remaining -= price
        self._drafted_names.add(_normalize_input_name(player_name))

        # Auto-save
        self.save_state()

        return pick

    def undo_last_pick(self) -> Optional[DraftPick]:
        """Undo the most recent pick. Returns the removed pick, or None."""
        if not self.picks:
            return None

        pick = self.picks.pop()
        ts = self.teams[pick.team]
        ts.roster = [p for p in ts.roster if p.pick_number != pick.pick_number]
        ts.budget_remaining += pick.price
        self._drafted_names.discard(_normalize_input_name(pick.player_name))

        self.save_state()
        return pick

    def get_best_available(
        self,
        position: Optional[str] = None,
        side: Optional[str] = None,
        limit: int = 50,
    ) -> pd.DataFrame:
        """
        Return undrafted players sorted by dollar value.

        Args:
            position: filter to position (e.g. "OF", "SP", "C")
            side: filter to "batting" or "pitching"
            limit: max rows to return
        """
        if self._values_df.empty:
            return pd.DataFrame()

        df = self._values_df.copy()

        # Exclude drafted players (accent-normalized)
        df = df[~df["player_name"].apply(_normalize_input_name).isin(self._drafted_names)]

        # Filter by side
        if side:
            df = df[df["side"] == side]

        # Filter by position (exact token match, not substring)
        if position:
            pos_lower = position.lower()
            df = df[df["position"].str.lower().str.split(r"[/,]").apply(
                lambda parts: pos_lower in [p.strip() for p in parts]
            )]

        # Include all eligible players (even $0 below-replacement for late-round picks)
        df = df[df["dollar_value"] >= 0]

        return df.head(limit)

    def get_team_summary(self) -> list[dict]:
        """Return summary for all teams, sorted by budget remaining."""
        summaries = []
        for ts in self.teams.values():
            summaries.append({
                "team": ts.name,
                "budget": ts.budget_remaining,
                "spots_filled": ts.spots_filled,
                "spots_remaining": ts.spots_remaining,
                "max_bid": ts.max_bid,
                "positions": ts.positions_filled,
            })
        return sorted(summaries, key=lambda x: x["budget"], reverse=True)

    def get_inflation_factor(self) -> float:
        """
        Compute the current auction inflation factor.

        inflation = remaining_dollars / projected_value_of_draftable_players

        > 1.0: room has been getting bargains; remaining players cost more.
        < 1.0: room has been overpaying; remaining players cost less.
        = 1.0: spending is on pace with projections (or no picks yet).
        """
        if self._values_df.empty or not self.picks:
            return 1.0

        remaining_dollars = sum(ts.budget_remaining for ts in self.teams.values())
        remaining_spots = sum(ts.spots_remaining for ts in self.teams.values())

        # Top N undrafted players by value, where N = remaining roster spots
        available = self._values_df[
            ~self._values_df["player_name"].apply(_normalize_input_name).isin(self._drafted_names)
        ].copy()
        available = available.nlargest(remaining_spots, "dollar_value")

        projected_value = available["dollar_value"].sum()
        if projected_value <= 0:
            return 1.0

        return remaining_dollars / projected_value

    def get_team_needs(self, team: str) -> dict[str, int]:
        """Return unfilled position slots for a team."""
        if team not in self.teams:
            return {}

        filled = self.teams[team].positions_filled
        needs: dict[str, int] = {}
        for slot, required in REQUIRED_POSITIONS.items():
            current = filled.get(slot, 0)
            if current < required:
                needs[slot] = required - current
        return needs

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save_state(self) -> Path:
        """Save current state to JSON."""
        path = DRAFT_LOG_DIR / f"draft_{self.year}.json"
        data = {
            "year": self.year,
            "picks": [p.to_dict() for p in self.picks],
            "teams": {name: ts.to_dict() for name, ts in self.teams.items()},
        }
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        return path

    def load_state(self) -> bool:
        """
        Load saved state from JSON. Returns True if loaded successfully.

        Replays picks from the saved data to reconstruct full state.
        """
        path = DRAFT_LOG_DIR / f"draft_{self.year}.json"
        if not path.exists():
            return False

        with open(path) as f:
            data = json.load(f)

        # Reset state
        for ts in self.teams.values():
            ts.budget_remaining = DRAFT_BUDGET
            ts.roster = []
        self.picks = []
        self._drafted_names = set()

        # Replay picks from saved data
        saved_picks = data.get("picks", [])
        for p_data in saved_picks:
            pick = DraftPick.from_dict(p_data)
            self.picks.append(pick)
            if pick.team in self.teams:
                ts = self.teams[pick.team]
                ts.roster.append(pick)
                ts.budget_remaining -= pick.price
            self._drafted_names.add(_normalize_input_name(pick.player_name))

        return True

    def get_team_stats(self, team: str) -> dict:
        """
        Aggregate projected stats for one team's drafted roster.

        Returns dict with keys: hr, r, rbi, sb, avg, w, k, sv, era, whip,
        total_pa, total_ip, plus per-category SGP (sgp_hr, sgp_r, etc.),
        total_sgp, total_spent, total_value, surplus.
        """
        if team not in self.teams or self._values_df.empty:
            return {}

        ts = self.teams[team]
        if not ts.roster:
            return {}

        vdf = self._values_df

        # Accumulators
        bat_stats = {"hr": 0, "r": 0, "rbi": 0, "sb": 0}
        pit_stats = {"w": 0, "k": 0, "sv": 0}
        avg_num, avg_den = 0.0, 0  # PA-weighted avg
        era_num, era_den = 0.0, 0.0  # IP-weighted era
        whip_num, whip_den = 0.0, 0.0  # IP-weighted whip
        sgp_totals: dict[str, float] = {}
        total_spent = 0
        total_value = 0.0

        for pick in ts.roster:
            total_spent += pick.price
            total_value += pick.dollar_value

            match = vdf[vdf["player_name"].apply(_normalize_input_name) == _normalize_input_name(pick.player_name)]
            if match.empty:
                continue
            row = match.iloc[0]

            # Accumulate SGP
            for cat in ("hr", "r", "rbi", "sb", "avg", "era", "whip", "w", "k", "sv"):
                col = f"sgp_{cat}"
                if col in row.index:
                    val = row.get(col, 0)
                    if val is not None and val == val:  # skip NaN
                        sgp_totals[col] = sgp_totals.get(col, 0.0) + float(val)

            if row.get("side") == "batting":
                pa = int(row.get("pa", 0) or 0)
                for cat in bat_stats:
                    bat_stats[cat] += int(row.get(cat, 0) or 0)
                player_avg = float(row.get("avg", 0) or 0)
                if pa > 0 and player_avg > 0:
                    avg_num += player_avg * pa
                    avg_den += pa

            elif row.get("side") == "pitching":
                ip = float(row.get("ip", 0) or 0)
                for cat in pit_stats:
                    pit_stats[cat] += int(row.get(cat, 0) or 0)
                player_era = float(row.get("era", 0) or 0)
                player_whip = float(row.get("whip", 0) or 0)
                if ip > 0:
                    era_num += player_era * ip
                    era_den += ip
                    whip_num += player_whip * ip
                    whip_den += ip

        result = {
            **bat_stats,
            **pit_stats,
            "avg": round(avg_num / avg_den, 3) if avg_den > 0 else 0.0,
            "era": round(era_num / era_den, 2) if era_den > 0 else 0.0,
            "whip": round(whip_num / whip_den, 3) if whip_den > 0 else 0.0,
            "total_pa": avg_den,
            "total_ip": round(era_den, 1),
            "total_sgp": sum(sgp_totals.values()),
            **sgp_totals,
            "total_spent": total_spent,
            "total_value": round(total_value, 1),
            "surplus": round(total_value - total_spent, 1),
        }
        return result

    def compute_draft_standings(self) -> list[dict]:
        """
        Project roto standings for all teams based on drafted rosters.

        Returns list of dicts sorted by total roto points (best first).
        Each dict: team, total_pts, rank_{cat} for each category, plus raw stats.
        """
        if self._values_df.empty:
            return []

        # Gather team stats
        team_stats: list[dict] = []
        for team_name in self.teams:
            stats = self.get_team_stats(team_name)
            stats["team"] = team_name
            team_stats.append(stats)

        if not team_stats:
            return []

        # Rank each category
        # Higher-is-better: hr, r, rbi, sb, avg, w, k, sv
        # Lower-is-better: era, whip
        higher_better = ["hr", "r", "rbi", "sb", "avg", "w", "k", "sv"]
        lower_better = ["era", "whip"]
        n = len(team_stats)

        for cat in higher_better:
            vals = [(i, ts.get(cat, 0)) for i, ts in enumerate(team_stats)]
            vals.sort(key=lambda x: x[1], reverse=True)
            for rank_idx, (orig_idx, _) in enumerate(vals):
                team_stats[orig_idx][f"rank_{cat}"] = n - rank_idx  # best = n pts

        for cat in lower_better:
            vals = [(i, ts.get(cat, 99.0)) for i, ts in enumerate(team_stats)]
            # Teams with 0 IP have era/whip = 0.0 which would rank first incorrectly
            # Push them to the bottom
            vals.sort(key=lambda x: (x[1] == 0, x[1]))
            for rank_idx, (orig_idx, _) in enumerate(vals):
                team_stats[orig_idx][f"rank_{cat}"] = n - rank_idx

        # Total roto points
        all_cats = higher_better + lower_better
        for ts in team_stats:
            ts["total_pts"] = sum(ts.get(f"rank_{cat}", 0) for cat in all_cats)

        team_stats.sort(key=lambda x: x["total_pts"], reverse=True)
        return team_stats

    def reset(self) -> None:
        """Clear all picks and reset to initial state."""
        for ts in self.teams.values():
            ts.budget_remaining = DRAFT_BUDGET
            ts.roster = []
        self.picks = []
        self._drafted_names = set()
        self.save_state()


def _primary_pos(position: str) -> str:
    """Extract primary position from a possibly multi-eligible string."""
    if not position:
        return ""
    return position.split("/")[0].split(",")[0].strip()


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== Draft Tracker Smoke Test ===\n")

    tracker = DraftTracker(year=2026)

    # Simulate a few picks
    tracker.draft_player("Aaron Judge", "Trade Winds", 38)
    tracker.draft_player("Tarik Skubal", "Bombers", 32)
    tracker.draft_player("Bobby Witt Jr.", "Gems", 40)

    print(f"Picks so far: {tracker.pick_count}")
    for p in tracker.picks:
        print(f"  #{p.pick_number}: {p.player_name} -> {p.team} for ${p.price}")

    print("\nTeam budgets:")
    for s in tracker.get_team_summary()[:5]:
        print(f"  {s['team']:20s}  ${s['budget']:>3d}  {s['spots_filled']}/{ROSTER_SIZE}")

    # Test undo
    undone = tracker.undo_last_pick()
    print(f"\nUndone: {undone.player_name if undone else 'nothing'}")
    print(f"Picks after undo: {tracker.pick_count}")

    # Test load/save cycle
    tracker.save_state()
    tracker2 = DraftTracker(year=2026)
    loaded = tracker2.load_state()
    print(f"\nLoaded from disk: {loaded}, picks: {tracker2.pick_count}")

    # Reset for clean state
    tracker.reset()
    print(f"After reset: {tracker.pick_count} picks")
