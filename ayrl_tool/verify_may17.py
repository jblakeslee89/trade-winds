"""
Verify the corrected fee_calculator.py against Ken's May 17 PDF annotations.

Reconstructs the 14 May 18 batch transactions from the generated spreadsheet,
backs out the starting balances implied by Ken's corrected ending balances,
sets has_paid_25 flags for teams with prior $25 transactions in 2026, and
runs build_team_summary. Output should match the PDF column-for-column.
"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fee_calculator import build_team_summary

# Ken's corrected ending balances from the PDF (May 17 audit).
KEN_ENDING = {
    "Big Reds Roids": 460.0,
    "Bombers":         95.0,
    "Boulders":        70.0,
    "Gems":            85.0,
    "Globetrotters":   95.0,
    "Hanover Shoes":  515.0,
    "Lancers":         55.0,
    "Legacy":         140.0,
    "OGs":            120.0,
    "Stompers":         0.0,
    "Trade Winds":     15.0,
    "Yankees":         70.0,
}

# Reconstructed May 18 batch (from the spreadsheet rows + the PDF).
MAY18 = datetime(2026, 5, 18, 2, 25)
BATCH = [
    {"team": "Bombers", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Cal Raleigh", "action_type": "IL", "units_bid": None},
        {"player_name": "Adrian Del Castillo", "action_type": "Add", "units_bid": 0}]},
    {"team": "Bombers", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Trevor Story", "action_type": "IL", "units_bid": None},
        {"player_name": "Gavin Sheets", "action_type": "Add", "units_bid": 3}]},
    {"team": "Bombers", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Victor Robles", "action_type": "Add", "units_bid": 0}]},
    {"team": "Boulders", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Dylan Beavers", "action_type": "IL", "units_bid": None},
        {"player_name": "Austin Martin", "action_type": "Add", "units_bid": 5}]},
    {"team": "Gems", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Brady Singer", "action_type": "Drop", "units_bid": None},
        {"player_name": "Trevor McDonald", "action_type": "Add", "units_bid": 3}]},
    {"team": "Globetrotters", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Griffin Canning", "action_type": "Drop", "units_bid": None},
        {"player_name": "Lucas Giolito", "action_type": "Add", "units_bid": 2}]},
    {"team": "Hanover Shoes", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Graham Ashcraft", "action_type": "Drop", "units_bid": None},
        {"player_name": "Juan Morillo", "action_type": "Add", "units_bid": 0}]},
    {"team": "Lancers", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Heliot Ramos", "action_type": "IL", "units_bid": None},
        {"player_name": "Colt Emerson", "action_type": "Add", "units_bid": 8}]},
    {"team": "Legacy", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Clay Holmes", "action_type": "IL", "units_bid": None},
        {"player_name": "Eduardo Rodriguez", "action_type": "Add", "units_bid": 2}]},
    {"team": "OGs", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Ryan O'Hearn", "action_type": "IL", "units_bid": None},
        {"player_name": "Henry Bolte", "action_type": "Add", "units_bid": 16}]},
    {"team": "OGs", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Brendan Donovan", "action_type": "IL", "units_bid": None},
        {"player_name": "A.J. Ewing", "action_type": "Add", "units_bid": 25}]},
    {"team": "Stompers", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Max Fried", "action_type": "IL", "units_bid": None},
        {"player_name": "J.T. Ginn", "action_type": "Add", "units_bid": 3}]},
    {"team": "Stompers", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Caleb Durbin", "action_type": "Drop", "units_bid": None},
        {"player_name": "Leody Taveras", "action_type": "Add", "units_bid": 1}]},
    {"team": "Stompers", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Jameson Taillon", "action_type": "Drop", "units_bid": None},
        {"player_name": "Bryan King", "action_type": "Add", "units_bid": 3}]},
    {"team": "Trade Winds", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Jose Caballero", "action_type": "IL", "units_bid": None},
        {"player_name": "Ernie Clement", "action_type": "Add", "units_bid": 0}]},
    {"team": "Trade Winds", "date_str": "5/18/26 2:25 AM ET", "date_dt": MAY18, "players": [
        {"player_name": "Denzel Clarke", "action_type": "Add", "units_bid": 0}]},
]

# Starting balances (May 10 ending, with Ken's $10 Bombers and $5 Gems
# carryover corrections applied). All teams that have transacted in 2026
# have already paid $25 via a Drop or earlier ILPU, so has_paid_25=True.
STARTING = {
    "Big Reds Roids": {"units":  65, "deposit": 460.0, "has_paid_25": True},
    "Bombers":        {"units":  20, "deposit": 110.0, "has_paid_25": True},
    "Boulders":       {"units":  35, "deposit":  75.0, "has_paid_25": True},
    "Gems":           {"units":  85, "deposit": 110.0, "has_paid_25": True},
    "Globetrotters":  {"units":  88, "deposit": 120.0, "has_paid_25": True},
    "Hanover Shoes":  {"units":   9, "deposit": 540.0, "has_paid_25": True},
    "Lancers":        {"units":  51, "deposit":  60.0, "has_paid_25": True},
    "Legacy":         {"units":  95, "deposit": 145.0, "has_paid_25": True},
    "OGs":            {"units":  97, "deposit": 130.0, "has_paid_25": True},
    "Stompers":       {"units":  93, "deposit":  55.0, "has_paid_25": True},
    "Trade Winds":    {"units":   9, "deposit":  25.0, "has_paid_25": True},
    "Yankees":        {"units":  11, "deposit":  70.0, "has_paid_25": True},
}


def main():
    rows, finals = build_team_summary(BATCH, STARTING)

    print(f"{'Team':16} {'Move':6} {'Drop':22} -> {'Acquired':22} "
          f"{'Bid':>4} {'Units':>6} {'Cost':>5} {'Dep':>6}")
    print("-" * 95)
    for r in rows:
        print(f"{r['team']:16} {r['move_type']:6} "
              f"{r.get('player_dropped','')[:22]:22} -> "
              f"{r.get('player_acquired','')[:22]:22} "
              f"{r.get('units_bid',0):>4} {r['units_left']:>6} "
              f"${r['deposit_cost']:>4.0f} ${r['deposit_left']:>5.0f}")

    print()
    print(f"{'Team':16} {'Got':>8} {'Expected':>10}   Diff")
    print("-" * 50)
    ok = True
    for team, expected in KEN_ENDING.items():
        got = finals.get(team, {}).get("deposit", 0)
        diff = got - expected
        marker = "OK" if abs(diff) < 0.01 else "FAIL"
        if marker == "FAIL":
            ok = False
        print(f"{team:16} ${got:>7.0f} ${expected:>9.0f}   {diff:+.0f} {marker}")
    print()
    print("ALL MATCH" if ok else "MISMATCH(ES) FOUND")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
