"""Tests for draft_tracker.py — (name, side) drafted-state keying.

Two-way players (e.g. Ohtani) exist as TWO separate draftable entities:
the hitter and the pitcher, which can be bought by different teams.
"""

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import draft_tracker  # noqa: E402
from draft_tracker import (  # noqa: E402
    AmbiguousSideError,
    DraftPick,
    DraftTracker,
)

TEST_YEAR = 9977


@pytest.fixture(autouse=True)
def _isolate_draft_log(tmp_path, monkeypatch):
    """Redirect draft-log persistence to a temp dir so tests never touch
    the real data/draft_log/ files."""
    monkeypatch.setattr(draft_tracker, "DRAFT_LOG_DIR", tmp_path)
    yield tmp_path


def _values_df() -> pd.DataFrame:
    """Small synthetic values pool: one two-way player + normal players."""
    rows = [
        {
            "player_name": "Shohei Ohtani", "position": "DH", "side": "batting",
            "dollar_value": 45.0, "total_sgp": 12.0,
            "pa": 650, "hr": 45, "r": 110, "rbi": 100, "sb": 20, "avg": 0.290,
        },
        {
            "player_name": "Shohei Ohtani", "position": "SP", "side": "pitching",
            "dollar_value": 30.0, "total_sgp": 9.0,
            "ip": 130.0, "w": 10, "k": 160, "sv": 0, "era": 3.10, "whip": 1.05,
        },
        {
            "player_name": "Aaron Judge", "position": "OF", "side": "batting",
            "dollar_value": 42.0, "total_sgp": 11.0,
            "pa": 640, "hr": 50, "r": 115, "rbi": 105, "sb": 8, "avg": 0.295,
        },
        {
            "player_name": "Tarik Skubal", "position": "SP", "side": "pitching",
            "dollar_value": 38.0, "total_sgp": 10.0,
            "ip": 195.0, "w": 15, "k": 230, "sv": 0, "era": 2.60, "whip": 0.95,
        },
    ]
    return pd.DataFrame(rows)


def _tracker() -> DraftTracker:
    return DraftTracker(year=TEST_YEAR, values_df=_values_df())


# ── (a) Both halves can be drafted, to different teams ─────────────────────

def test_draft_both_ohtani_sides_to_different_teams():
    tracker = _tracker()
    hit = tracker.draft_player("Shohei Ohtani", "Trade Winds", 40, side="batting")
    pit = tracker.draft_player("Shohei Ohtani", "Bombers", 25, side="pitching")

    assert hit.side == "batting"
    assert hit.dollar_value == 45.0
    assert pit.side == "pitching"
    assert pit.dollar_value == 30.0
    assert tracker.teams["Trade Winds"].budget_remaining == 220
    assert tracker.teams["Bombers"].budget_remaining == 235


def test_second_side_auto_resolves_without_explicit_side():
    """Once one side is taken, drafting by name alone picks the other side."""
    tracker = _tracker()
    tracker.draft_player("Shohei Ohtani", "Trade Winds", 40, side="batting")
    pit = tracker.draft_player("Shohei Ohtani", "Bombers", 25)
    assert pit.side == "pitching"


def test_ambiguous_side_raises_with_sides_listed():
    """Both sides undrafted + no side specified -> AmbiguousSideError."""
    tracker = _tracker()
    with pytest.raises(AmbiguousSideError) as exc_info:
        tracker.draft_player("Shohei Ohtani", "Trade Winds", 40)
    assert sorted(exc_info.value.sides) == ["batting", "pitching"]
    # Nothing was recorded
    assert tracker.pick_count == 0
    assert tracker.teams["Trade Winds"].budget_remaining == 260


# ── (b) Same side twice fails ──────────────────────────────────────────────

def test_drafting_same_side_twice_fails():
    tracker = _tracker()
    tracker.draft_player("Shohei Ohtani", "Trade Winds", 40, side="batting")
    with pytest.raises(ValueError, match="already been drafted"):
        tracker.draft_player("Shohei Ohtani", "Bombers", 30, side="batting")


def test_drafting_normal_player_twice_fails():
    tracker = _tracker()
    tracker.draft_player("Aaron Judge", "Trade Winds", 38)
    with pytest.raises(ValueError, match="already been drafted"):
        tracker.draft_player("Aaron Judge", "Bombers", 30)


def test_both_sides_drafted_then_name_fails():
    tracker = _tracker()
    tracker.draft_player("Shohei Ohtani", "Trade Winds", 40, side="batting")
    tracker.draft_player("Shohei Ohtani", "Bombers", 25, side="pitching")
    with pytest.raises(ValueError, match="already been drafted"):
        tracker.draft_player("Shohei Ohtani", "Gems", 10)


# ── (c) Best available keeps the undrafted side ────────────────────────────

def test_best_available_shows_undrafted_side_only():
    tracker = _tracker()
    tracker.draft_player("Shohei Ohtani", "Trade Winds", 40, side="batting")

    avail = tracker.get_best_available(limit=50)
    ohtani = avail[avail["player_name"] == "Shohei Ohtani"]
    assert len(ohtani) == 1
    assert ohtani.iloc[0]["side"] == "pitching"

    # Drafting the pitching side removes the name entirely
    tracker.draft_player("Shohei Ohtani", "Bombers", 25, side="pitching")
    avail = tracker.get_best_available(limit=50)
    assert avail[avail["player_name"] == "Shohei Ohtani"].empty
    # Normal undrafted players still present
    assert not avail[avail["player_name"] == "Aaron Judge"].empty


def test_undo_restores_only_that_side():
    tracker = _tracker()
    tracker.draft_player("Shohei Ohtani", "Trade Winds", 40, side="batting")
    tracker.draft_player("Shohei Ohtani", "Bombers", 25, side="pitching")

    undone = tracker.undo_last_pick()
    assert undone.side == "pitching"
    avail = tracker.get_best_available(limit=50)
    ohtani = avail[avail["player_name"] == "Shohei Ohtani"]
    assert list(ohtani["side"]) == ["pitching"]


# ── (d) save/load round-trips sides ────────────────────────────────────────

def test_save_load_round_trips_sides():
    tracker = _tracker()
    tracker.draft_player("Shohei Ohtani", "Trade Winds", 40, side="batting")
    tracker.draft_player("Tarik Skubal", "Bombers", 35)
    tracker.save_state()

    tracker2 = DraftTracker(year=TEST_YEAR, values_df=_values_df())
    assert tracker2.load_state()
    assert tracker2.pick_count == 2
    assert tracker2.picks[0].side == "batting"
    assert tracker2.picks[1].side == "pitching"
    assert tracker2.teams["Trade Winds"].budget_remaining == 220

    # Batting side is taken; pitching side still draftable
    with pytest.raises(ValueError, match="already been drafted"):
        tracker2.draft_player("Shohei Ohtani", "Gems", 20, side="batting")
    pick = tracker2.draft_player("Shohei Ohtani", "Gems", 20)
    assert pick.side == "pitching"


# ── (e) Legacy pick dicts without side still load ──────────────────────────

def test_load_legacy_pick_without_side(tmp_path):
    """Pre-fix schema: pick dicts with no 'side' key. Side is inferred from
    the position string; position-less picks claim all sides."""
    legacy = {
        "year": TEST_YEAR,
        "picks": [
            {
                # No "side" key at all; position implies batting
                "pick_number": 1, "player_name": "Aaron Judge", "position": "OF",
                "team": "Trade Winds", "price": 38,
                "dollar_value": 42.0, "over_under": -4.0,
            },
            {
                # No "side", no position: claims all sides (old behavior)
                "pick_number": 2, "player_name": "Shohei Ohtani", "position": "",
                "team": "Bombers", "price": 55,
                "dollar_value": 45.0, "over_under": 10.0,
            },
        ],
    }
    (tmp_path / f"draft_{TEST_YEAR}.json").write_text(json.dumps(legacy))

    tracker = DraftTracker(year=TEST_YEAR, values_df=_values_df())
    assert tracker.load_state()
    assert tracker.pick_count == 2
    assert tracker.picks[0].side == "batting"   # inferred from "OF"
    assert tracker.picks[1].side == ""           # unknown: claims all sides

    # Judge is drafted; the side-less Ohtani pick blocks BOTH sides
    with pytest.raises(ValueError, match="already been drafted"):
        tracker.draft_player("Aaron Judge", "Gems", 10)
    with pytest.raises(ValueError, match="already been drafted"):
        tracker.draft_player("Shohei Ohtani", "Gems", 10, side="batting")
    with pytest.raises(ValueError, match="already been drafted"):
        tracker.draft_player("Shohei Ohtani", "Gems", 10, side="pitching")

    # And best-available hides both Ohtani rows (old behavior preserved)
    avail = tracker.get_best_available(limit=50)
    assert avail[avail["player_name"] == "Shohei Ohtani"].empty


def test_legacy_pitcher_position_infers_pitching_side(tmp_path):
    legacy = {
        "year": TEST_YEAR,
        "picks": [
            {
                "pick_number": 1, "player_name": "Shohei Ohtani", "position": "SP",
                "team": "Bombers", "price": 25,
                "dollar_value": 30.0, "over_under": -5.0,
            },
        ],
    }
    (tmp_path / f"draft_{TEST_YEAR}.json").write_text(json.dumps(legacy))

    tracker = DraftTracker(year=TEST_YEAR, values_df=_values_df())
    assert tracker.load_state()
    assert tracker.picks[0].side == "pitching"
    # Batting side is still available
    pick = tracker.draft_player("Shohei Ohtani", "Trade Winds", 40)
    assert pick.side == "batting"


def test_draft_pick_from_dict_ignores_missing_side():
    pick = DraftPick.from_dict({
        "pick_number": 1, "player_name": "Aaron Judge", "position": "OF",
        "team": "Trade Winds", "price": 38,
    })
    assert pick.side == ""


# ── Side threading in stats and value refresh ──────────────────────────────

def test_get_team_stats_uses_correct_side():
    tracker = _tracker()
    tracker.draft_player("Shohei Ohtani", "Bombers", 25, side="pitching")
    stats = tracker.get_team_stats("Bombers")
    # Pitching-side numbers, not batting-side
    assert stats["k"] == 160
    assert stats["w"] == 10
    assert stats["hr"] == 0
    assert stats["total_pa"] == 0
    assert stats["total_ip"] == 130.0


def test_update_values_preserves_pick_side():
    tracker = _tracker()
    tracker.draft_player("Shohei Ohtani", "Bombers", 25, side="pitching")

    new_values = _values_df()
    new_values.loc[new_values["side"] == "pitching", "dollar_value"] = 33.0
    tracker.update_values(new_values)

    pick = tracker.picks[0]
    assert pick.side == "pitching"
    assert pick.dollar_value == 33.0
    assert pick.over_under == -8.0
