"""Two calendar effects in move_value.py: the unit price and max bid by date, and
what a stale year-to-date file does to pace when no as-of date is passed.

When the review was written (November 27 2026) the price stepped down at 18
and 8 weeks left, so the max bid for the same edge read 4, 11, then 40. The
schedule was smoothed later that day; this script now prints the smooth one.

Run: /opt/anaconda3/bin/python3 calendar_checks.py
Read-only: prints to the terminal and writes nothing.
"""
from pathlib import Path
AUDIT = Path(__file__).resolve().parents[1]      # audit/2026
ME = AUDIT.parents[1]                            # move_evaluator
import sys
from datetime import date, timedelta
sys.path.insert(0, str(ME))
import move_value as mv
from league_config import season_dates

print("2027 season:", season_dates(2027))
print("\nMax bid for the same 0.6 SGP edge with 40 units on hand, by date:")
for d in [date(2027,4,15), date(2027,5,22), date(2027,5,24), date(2027,6,30), date(2027,7,31), date(2027,8,2), date(2027,9,1)]:
    lam = mv.sgp_per_unit(2027, d)
    print(f"  {d}  weeks left {mv.season_weeks_left(2027, d):5.1f}  SGP per unit {lam:.2f}  max bid {mv.max_bid(0.6, lam, 40)}")

print("\nPace shown when the year-to-date file is N days old (pace = YTD x remaining / elapsed, at today's date):")
start, end = season_dates(2027); L = (end - start).days
for today in [date(2027,4,20), date(2027,5,15), date(2027,7,1)]:
    e = (today - start).days / L
    for stale in (3, 7, 14):
        e0 = (today - timedelta(days=stale) - start).days / L
        print(f"  {today}  file {stale:2d} days old: {e0 / e:.0%} of true pace")
