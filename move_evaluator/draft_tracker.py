"""
draft_tracker.py -- Live auction state management for the AYRL draft.

Tracks all 12 teams' picks, budgets, roster composition, and best-available
players during the live revolving auction. Pure data layer with no UI code.

State is persisted to data/draft_log/draft_{year}.json on every pick so
the app can be closed and reopened without losing progress. Saves are atomic
(temp file then rename) and the previous state is kept as draft_{year}.json.bak.

Recording the full auction (the 2026 log captured 12 of 276 picks):
  - one non-bidding recorder enters every lot as it closes;
  - progress() shows "X of 276 recorded"; reconcile() lists any team not at
    23 players or over budget and any pick for a team not in this year's
    league_config, to check against the commissioner's sheet before the room
    breaks up;
  - export_csv() writes data/draft_log/draft_{year}.csv (position, team,
    price, player_name, side), the file price calibration reads.
"""

from __future__ import annotations

import csv
import json
import os
import shutil
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

import pandas as pd

from league_config import current_year, fantasy_teams, get_league_config
from projections import _normalize_input_name

BASE_DIR = Path(__file__).parent
DRAFT_LOG_DIR = BASE_DIR / "data" / "draft_log"
DRAFT_LOG_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# AYRL teams and roster requirements (Section 6 of bylaws)
# ---------------------------------------------------------------------------
# Team names and the auction budget come from league_config for the current
# season, so the tracker needs no edit at rollover.

AYRL_TEAMS: list[str] = list(fantasy_teams(current_year()))

DRAFT_BUDGET = get_league_config(current_year()).draft_budget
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


# Position tokens that indicate the pitching side of a two-way player
_PITCHING_POSITIONS = {"SP", "RP", "CL", "P"}


class AmbiguousSideError(ValueError):
    """
    Raised when a two-way player (e.g. Ohtani) is drafted without specifying
    which side, and more than one side is still undrafted. The UI should
    catch this and prompt the user to pick a side.
    """

    def __init__(self, player_name: str, sides: list[str]):
        self.player_name = player_name
        self.sides = sides
        super().__init__(
            f"{player_name} has multiple undrafted entries "
            f"({', '.join(sides)}). Specify which side is being drafted."
        )


def _infer_side_from_position(position: str) -> str:
    """Infer 'batting'/'pitching' from a position string, or '' if unknown."""
    primary = _primary_pos(position).upper()
    if not primary:
        return ""
    return "pitching" if primary in _PITCHING_POSITIONS else "batting"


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
        """
        Count of players filling each roster slot, using SLOT_ELIGIBILITY.

        Assigns each player to their most specific open slot first (e.g. "SS"
        before "Middle" before "DH"), so the counts reflect a realistic roster
        build rather than just primary positions.
        """
        # Track how many of each slot are filled
        filled: dict[str, int] = {slot: 0 for slot in REQUIRED_POSITIONS}

        # Process pitchers first (simple: all go to "P"), then hitters
        hitters = []
        for pick in self.roster:
            primary = _primary_pos(pick.position)
            side = pick.side or ("pitching" if primary in ("SP", "RP", "CL", "P") else "batting")
            if side == "pitching":
                filled["P"] = filled.get("P", 0) + 1
            else:
                hitters.append(primary)

        # Assign hitters to slots using eligibility, most specific first.
        # Slot priority: named position > Corner/Middle > DH
        _SLOT_PRIORITY = ["C", "1B", "2B", "SS", "3B", "OF", "Corner", "Middle", "DH"]
        for pos in hitters:
            eligible_slots = SLOT_ELIGIBILITY.get(pos, ["DH"])
            assigned = False
            for slot in _SLOT_PRIORITY:
                if slot in eligible_slots and filled.get(slot, 0) < REQUIRED_POSITIONS.get(slot, 0):
                    filled[slot] = filled.get(slot, 0) + 1
                    assigned = True
                    break
            if not assigned:
                # Overflow: count as DH even if DH is full (team is over-rostered)
                filled["DH"] = filled.get("DH", 0) + 1

        return filled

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
        tracker = DraftTracker(values_df=compute_draft_values())
        tracker.draft_player("Aaron Judge", "Trade Winds", 38)
        best = tracker.get_best_available(position="OF", limit=10)
        tracker.save_state()
    """

    def __init__(
        self,
        year: Optional[int] = None,
        values_df: Optional[pd.DataFrame] = None,
        teams: Optional[list[str]] = None,
        log_dir: Optional[Path] = None,
    ):
        self.year = year or current_year()
        self.log_dir = Path(log_dir) if log_dir else DRAFT_LOG_DIR
        self.teams: dict[str, TeamState] = {}
        self.picks: list[DraftPick] = []

        # Initialize teams
        team_names = teams or list(fantasy_teams(self.year))
        for name in team_names:
            self.teams[name] = TeamState(name=name)

        # Player values (from draft_values.py)
        self._values_df = values_df if values_df is not None else pd.DataFrame()
        # Drafted state keyed on (normalized_name -> set of drafted sides).
        # A side of "" (unknown) claims ALL sides of that name, which
        # preserves name-only behavior for normal players / legacy picks.
        self._drafted_sides: dict[str, set[str]] = {}

        # Pre-compute normalized names for O(1) lookups
        if not self._values_df.empty and "player_name" in self._values_df.columns:
            self._values_df["_norm_name"] = self._values_df["player_name"].apply(
                _normalize_input_name
            )

    @property
    def pick_count(self) -> int:
        return len(self.picks)

    # ------------------------------------------------------------------
    # Drafted-state helpers (keyed on normalized name + side)
    # ------------------------------------------------------------------

    def _register_drafted(self, norm_name: str, side: str) -> None:
        self._drafted_sides.setdefault(norm_name, set()).add(side or "")

    def _unregister_drafted(self, norm_name: str, side: str) -> None:
        sides = self._drafted_sides.get(norm_name)
        if sides is None:
            return
        sides.discard(side or "")
        if not sides:
            del self._drafted_sides[norm_name]

    def _is_drafted(self, norm_name: str, side: str = "") -> bool:
        """
        True if this (name, side) is already taken. A side-less pick ("")
        claims all sides; a side-less query is blocked by any drafted side.
        """
        sides = self._drafted_sides.get(norm_name)
        if not sides:
            return False
        if "" in sides or not side:
            return True
        return side in sides

    def _match_values(self, norm_name: str) -> pd.DataFrame:
        """All value rows for a normalized name (two rows for two-way players)."""
        if self._values_df.empty:
            return pd.DataFrame()
        if "_norm_name" in self._values_df.columns:
            return self._values_df[self._values_df["_norm_name"] == norm_name]
        return self._values_df[
            self._values_df["player_name"].apply(_normalize_input_name) == norm_name
        ]

    def _undrafted_mask(self, df: pd.DataFrame) -> pd.Series:
        """Boolean mask of rows whose (name, side) has not been drafted."""
        if "_norm_name" in df.columns:
            norms = df["_norm_name"]
        else:
            norms = df["player_name"].apply(_normalize_input_name)
        if "side" in df.columns:
            sides = df["side"].astype(str)
        else:
            sides = pd.Series("", index=df.index)
        return pd.Series(
            [not self._is_drafted(n, s) for n, s in zip(norms, sides)],
            index=df.index,
        )

    def draft_player(
        self,
        player_name: str,
        team: str,
        price: int,
        side: Optional[str] = None,
    ) -> DraftPick:
        """
        Record a draft pick. Updates team budget, roster, and available pool.

        Args:
            side: "batting" or "pitching". Only needed for two-way players
                (e.g. Ohtani) when both sides are still undrafted; raises
                AmbiguousSideError in that case so the UI can prompt.

        Raises ValueError if team not found or budget exceeded.
        """
        if team not in self.teams:
            raise ValueError(f"Unknown team: {team}")
        if price < MIN_BID:
            raise ValueError(f"Minimum bid is ${MIN_BID}.")
        norm_input = _normalize_input_name(player_name)

        # Look up value rows and resolve which side is being drafted
        match = self._match_values(norm_input)
        if match.empty:
            # Player not in values pool: fall back to name-only tracking
            resolved_side = side or ""
            if self._is_drafted(norm_input, resolved_side):
                raise ValueError(f"{player_name} has already been drafted.")
        else:
            avail_sides = list(dict.fromkeys(str(s) for s in match["side"]))
            if side:
                if side not in avail_sides:
                    raise ValueError(
                        f"{player_name} has no '{side}' entry "
                        f"(available: {', '.join(avail_sides)})."
                    )
                resolved_side = side
            elif len(avail_sides) == 1:
                resolved_side = avail_sides[0]
            else:
                # Two-way player, no side given: use the only undrafted side,
                # or ask the UI to disambiguate.
                undrafted = [
                    s for s in avail_sides if not self._is_drafted(norm_input, s)
                ]
                if len(undrafted) == 1:
                    resolved_side = undrafted[0]
                elif not undrafted:
                    raise ValueError(
                        f"{player_name} has already been drafted (all sides)."
                    )
                else:
                    raise AmbiguousSideError(player_name, undrafted)
            if self._is_drafted(norm_input, resolved_side):
                raise ValueError(
                    f"{player_name} ({resolved_side}) has already been drafted."
                )
            match = match[match["side"].astype(str) == resolved_side]

        ts = self.teams[team]
        if price > ts.max_bid:
            raise ValueError(
                f"{team} can't bid ${price}. Max bid is ${ts.max_bid} "
                f"(${ts.budget_remaining} remaining, {ts.spots_remaining} spots left)."
            )
        if ts.spots_remaining <= 0:
            raise ValueError(f"{team} roster is full ({ROSTER_SIZE} players).")

        # Pull pre-draft value from the resolved side's row
        dollar_value = 0.0
        position = ""
        if not match.empty:
            row = match.iloc[0]
            dollar_value = float(row.get("dollar_value", 0))
            position = str(row.get("position", ""))
            resolved_side = str(row.get("side", resolved_side))

        pick = DraftPick(
            pick_number=self.pick_count + 1,
            player_name=player_name,
            position=position,
            team=team,
            price=price,
            dollar_value=dollar_value,
            over_under=round(price - dollar_value, 1),
            side=resolved_side,
        )

        self.picks.append(pick)
        ts.roster.append(pick)
        ts.budget_remaining -= price
        self._register_drafted(norm_input, resolved_side)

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
        self._unregister_drafted(_normalize_input_name(pick.player_name), pick.side)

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

        # Exclude drafted (name, side) combinations (accent-normalized), so
        # the undrafted half of a two-way player stays available
        df = df[self._undrafted_mask(df)]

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
        available = self._values_df[self._undrafted_mask(self._values_df)].copy()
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

    @property
    def state_path(self) -> Path:
        return self.log_dir / f"draft_{self.year}.json"

    def save_state(self) -> Path:
        """Save current state to JSON atomically, keeping one backup."""
        path = self.state_path
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "year": self.year,
            "picks": [p.to_dict() for p in self.picks],
            "teams": {name: ts.to_dict() for name, ts in self.teams.items()},
        }
        tmp = path.with_suffix(".json.tmp")
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            shutil.copy2(path, path.with_suffix(".json.bak"))
        os.replace(tmp, path)
        return path

    # ------------------------------------------------------------------
    # Recording completeness
    # ------------------------------------------------------------------

    @property
    def total_slots(self) -> int:
        return ROSTER_SIZE * len(self.teams)

    def progress(self) -> str:
        """Short progress line, e.g. '137 of 276 recorded'."""
        return f"{self.pick_count} of {self.total_slots} recorded"

    def reconcile(self) -> list[str]:
        """Problems to resolve against the commissioner's sheet (empty = clean)."""
        problems: list[str] = []
        for name, ts in self.teams.items():
            spent = DRAFT_BUDGET - ts.budget_remaining
            if ts.spots_filled != ROSTER_SIZE:
                problems.append(f"{name}: {ts.spots_filled} of {ROSTER_SIZE} players recorded")
            if spent > DRAFT_BUDGET:
                problems.append(f"{name}: spent ${spent}, over the ${DRAFT_BUDGET} budget")
        unknown = sorted({p.team for p in self.picks if p.team not in self.teams})
        for team in unknown:
            problems.append(f"Picks recorded for '{team}', which is not a {self.year} team")
        unvalued = [p.player_name for p in self.picks if not p.position]
        if unvalued:
            problems.append(f"{len(unvalued)} picks not matched to the value list "
                            f"(check spelling): {', '.join(unvalued[:8])}")
        return problems

    def export_csv(self, path: Optional[Path] = None) -> Path:
        """Write draft_{year}.csv: position, team, price, player_name, side."""
        path = Path(path) if path else self.log_dir / f"draft_{self.year}.csv"
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["position", "team", "price", "player_name", "side"])
            for p in self.picks:
                pos = "P" if p.side == "pitching" else _primary_pos(p.position) or p.position
                w.writerow([pos, p.team, p.price, p.player_name, p.side])
        return path

    def load_state(self) -> bool:
        """
        Load saved state from JSON. Returns True if loaded successfully.

        Replays picks from the saved data to reconstruct full state.
        """
        path = self.state_path
        if not path.exists():
            return False

        with open(path) as f:
            data = json.load(f)

        # Reset state
        for ts in self.teams.values():
            ts.budget_remaining = DRAFT_BUDGET
            ts.roster = []
        self.picks = []
        self._drafted_sides = {}

        # Replay picks from saved data
        saved_picks = data.get("picks", [])
        for p_data in saved_picks:
            pick = DraftPick.from_dict(p_data)
            # Legacy picks may lack a side: infer from position if possible.
            # A pick that stays side-less ("") claims all sides of the name.
            if not pick.side:
                pick.side = _infer_side_from_position(pick.position)
            self.picks.append(pick)
            if pick.team in self.teams:
                ts = self.teams[pick.team]
                ts.roster.append(pick)
                ts.budget_remaining -= pick.price
            self._register_drafted(_normalize_input_name(pick.player_name), pick.side)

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

            norm = _normalize_input_name(pick.player_name)
            match = self._match_values(norm)
            if pick.side and not match.empty and "side" in match.columns:
                side_match = match[match["side"].astype(str) == pick.side]
                if not side_match.empty:
                    match = side_match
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
            _assign_roto_points(vals, team_stats, cat, n)

        for cat in lower_better:
            # Teams with 0 IP (no pitchers drafted) get a high sentinel so they
            # sort to the bottom. This covers both empty rosters (get() defaults
            # to 99.0) and rosters with only batters (era/whip = 0.0, total_ip = 0).
            _SENTINEL = 99.0
            vals = []
            for i, ts in enumerate(team_stats):
                ip = ts.get("total_ip", 0)
                if ip == 0:
                    vals.append((i, _SENTINEL))
                else:
                    vals.append((i, ts.get(cat, _SENTINEL)))
            vals.sort(key=lambda x: x[1])
            _assign_roto_points(vals, team_stats, cat, n)

        # Total roto points
        all_cats = higher_better + lower_better
        for ts in team_stats:
            ts["total_pts"] = sum(ts.get(f"rank_{cat}", 0) for cat in all_cats)

        team_stats.sort(key=lambda x: x["total_pts"], reverse=True)
        return team_stats

    def update_values(self, new_values_df: pd.DataFrame) -> None:
        """
        Swap in a fresh values DataFrame (e.g. after re-importing projections)
        while preserving all draft state (picks, budgets, rosters).

        Re-populates dollar_value/over_under for existing picks using the
        new valuations.
        """
        self._values_df = new_values_df
        if not new_values_df.empty and "player_name" in new_values_df.columns:
            self._values_df["_norm_name"] = new_values_df["player_name"].apply(
                _normalize_input_name
            )

        # Re-populate dollar_value for existing picks
        for pick in self.picks:
            norm = _normalize_input_name(pick.player_name)
            match = self._match_values(norm)
            if pick.side and not match.empty and "side" in match.columns:
                side_match = match[match["side"].astype(str) == pick.side]
                if side_match.empty:
                    # Values no longer carry this side; leave the pick as-is
                    continue
                match = side_match
            if not match.empty:
                row = match.iloc[0]
                pick.dollar_value = float(row.get("dollar_value", 0))
                pick.over_under = round(pick.price - pick.dollar_value, 1)
                pick.position = str(row.get("position", pick.position or ""))
                pick.side = str(row.get("side", pick.side or ""))

    def compute_live_calibration(self, min_picks: int = 15) -> dict | None:
        """
        Fit a live calibration curve from the current draft's actual prices
        vs. model dollar values. Blends with historical calibration as the
        draft progresses.

        Returns dict with keys 'batting' and 'pitching', each containing
        (slope, intercept) tuples. Returns None if fewer than min_picks
        picks have been made.
        """
        import numpy as np

        if len(self.picks) < min_picks or self._values_df.empty:
            return None

        # Build arrays per side from picks with model values > 0
        data: dict[str, tuple[list, list]] = {
            "batting": ([], []),
            "pitching": ([], []),
        }
        for pick in self.picks:
            side = pick.side or ""
            if side not in data:
                continue
            if pick.dollar_value > 0:
                data[side][0].append(pick.dollar_value)  # x: model value
                data[side][1].append(pick.price)          # y: actual price

        result = {}
        for side in ("batting", "pitching"):
            xs, ys = data[side]
            if len(xs) >= 8:
                x = np.array(xs)
                y = np.array(ys)
                coeffs = np.polyfit(x, y, 1)
                result[side] = (float(coeffs[0]), float(coeffs[1]))
            else:
                result[side] = None  # insufficient data for this side

        return result if any(v is not None for v in result.values()) else None

    def get_live_forecast(
        self,
        dollar_value: float,
        side: str,
        base_forecast: float,
        inflation: float,
    ) -> float:
        """
        Compute a live forecast price for a player, blending:
          - Historical forecast (from draft_values.py calibration)
          - Live recalibration (from this draft's actual prices)
          - Current inflation factor

        As more picks accumulate, the live calibration gets more weight.
        """
        live_cal = self.compute_live_calibration()

        if live_cal is None or live_cal.get(side) is None:
            # Not enough picks yet: use base forecast * inflation
            return base_forecast * inflation

        slope, intercept = live_cal[side]
        live_pred = slope * dollar_value + intercept

        # Blend: weight shifts from historical toward live as picks grow
        n = len(self.picks)
        # At 15 picks: 30% live / 70% historical
        # At 50 picks: 60% live / 40% historical
        # At 100+ picks: 80% live / 20% historical
        live_weight = min(0.80, 0.30 + (n - 15) * 0.01)
        hist_weight = 1.0 - live_weight

        # Historical forecast gets inflation adjustment; live regression already
        # reflects actual room prices (which embed inflation), so no adjustment.
        blended = hist_weight * (base_forecast * inflation) + live_weight * live_pred
        return max(1.0, blended)

    def reset(self) -> None:
        """Clear all picks and reset to initial state."""
        for ts in self.teams.values():
            ts.budget_remaining = DRAFT_BUDGET
            ts.roster = []
        self.picks = []
        self._drafted_sides = {}
        self.save_state()


def _primary_pos(position: str) -> str:
    """Extract primary position from a possibly multi-eligible string."""
    if not position:
        return ""
    return position.split("/")[0].split(",")[0].strip()


def _assign_roto_points(
    sorted_vals: list[tuple[int, float]],
    team_stats: list[dict],
    cat: str,
    n: int,
) -> None:
    """
    Assign roto points for one category, splitting points for ties.

    In roto scoring, if two teams are tied for 8th-9th, each gets 8.5 points.
    If three teams tie for 7th-8th-9th, each gets 8.0 points.
    """
    i = 0
    while i < len(sorted_vals):
        # Find all teams tied at this value
        j = i + 1
        while j < len(sorted_vals) and sorted_vals[j][1] == sorted_vals[i][1]:
            j += 1
        # Positions i..j-1 are tied. Average their rank points.
        # Position 0 gets n points, position 1 gets n-1, etc.
        avg_pts = sum(n - k for k in range(i, j)) / (j - i)
        for k in range(i, j):
            orig_idx = sorted_vals[k][0]
            team_stats[orig_idx][f"rank_{cat}"] = avg_pts
        i = j


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== Draft Tracker Smoke Test ===\n")

    # Use a throwaway folder: an earlier version of this smoke test wrote to
    # and then reset the real draft_2026.json.
    import tempfile
    _tmp = Path(tempfile.mkdtemp())
    tracker = DraftTracker(log_dir=_tmp)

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
    tracker2 = DraftTracker(log_dir=_tmp)
    loaded = tracker2.load_state()
    print(f"\nLoaded from disk: {loaded}, picks: {tracker2.pick_count}")

    # Reset for clean state
    tracker.reset()
    print(f"After reset: {tracker.pick_count} picks  ({tracker.progress()})")
