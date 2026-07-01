"""Tests for bid_history.py — season-scoped FAAB budget replay."""

import sys
from datetime import datetime
from pathlib import Path

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bid_history import _units_remaining_at_date  # noqa: E402


def _txn(team: str, when: datetime, year: int, bid: int) -> dict:
    return {
        "team": team,
        "year": year,
        "date_dt": when.isoformat(),
        "players": [
            {"action_type": "Add", "player_name": f"Player {bid}", "units_bid": bid}
        ],
    }


def test_budget_resets_at_season_boundary():
    """A 2026 bid must not be charged for 2025 spending."""
    team = "Trade Winds"
    txns = [
        # 2025 season: team spends 60 + 35 = 95 units
        _txn(team, datetime(2025, 5, 1), 2025, 60),
        _txn(team, datetime(2025, 7, 15), 2025, 35),
        # 2026 season: team spends 10 units before the bid in question
        _txn(team, datetime(2026, 4, 20), 2026, 10),
    ]

    # Without season scoping this would be 100 - 95 - 10 = 0 (collapsed).
    remaining_2026 = _units_remaining_at_date(
        team, datetime(2026, 6, 1), txns, year=2026
    )
    assert remaining_2026 == 90, (
        f"2026 budget should only reflect 2026 spending (100 - 10 = 90), "
        f"got {remaining_2026}"
    )

    # A 2025 replay likewise only counts 2025 spending before its date
    remaining_2025 = _units_remaining_at_date(
        team, datetime(2025, 8, 1), txns, year=2025
    )
    assert remaining_2025 == 5  # 100 - 60 - 35


def test_replay_ignores_other_teams():
    txns = [
        _txn("Rival", datetime(2026, 4, 10), 2026, 50),
        _txn("Trade Winds", datetime(2026, 4, 20), 2026, 20),
    ]
    remaining = _units_remaining_at_date(
        "Trade Winds", datetime(2026, 5, 1), txns, year=2026
    )
    assert remaining == 80


def test_replay_only_counts_prior_transactions():
    team = "Trade Winds"
    txns = [
        _txn(team, datetime(2026, 4, 20), 2026, 10),
        _txn(team, datetime(2026, 7, 1), 2026, 40),  # after the query date
    ]
    remaining = _units_remaining_at_date(team, datetime(2026, 6, 1), txns, year=2026)
    assert remaining == 90


def test_missing_date_returns_none():
    assert _units_remaining_at_date("Trade Winds", None, [], year=2026) is None
