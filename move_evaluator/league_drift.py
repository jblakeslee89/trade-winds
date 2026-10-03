"""
league_drift.py — the other eleven teams do not stand still.

THE BUG THIS FIXES
------------------
Every scenario the model has ever scored changed OUR roster and left the
other eleven exactly as found. Under that assumption a deadline add looks
like free points, because nobody else is shopping.

They are. The 5 August 2026 brief priced a closer at "three to four rungs"
on that basis. Trade Winds added 9.5 projected saves over the following five
weeks and climbed exactly zero rungs, because Legacy added 18.4 and the Roids
7.1 over the same window. Saves was the only category in which the league as
a whole moved meaningfully; every other category drifted by roughly nothing,
which is why the same mistake did not show up in wins or home runs.

WHAT IT MEASURES
----------------
Between consecutive saved forecasts, how much did a team's PROJECTED FINAL
total move in each category? If a roster performed exactly as projected and
nobody added anybody, that number would be zero. What is left is the combined
effect of rivals working the wire and of projections being revised, which is
precisely the force a frozen-roster scenario ignores.

The estimate is a median of per-pair medians: each snapshot pair contributes
one number per category (the median team's weekly move), and the league rate
is the median across pairs. Pooling raw (team, pair) observations instead
would let a single pathological run set the rate, which matters because not
every jump between two runs is the league moving. Between 28 June and 4 July
2026 every team's projected runs leapt by 53 a week; that was the 3-4 July
model changes (outcome-luck variance, multi-system ROS blend), not twelve
managers signing hitters. Taking the median across pairs discards it.

Snapshots failing `forecast_quality.snapshot_integrity` are dropped first.

Drift is also regime-dependent, so the estimate uses a trailing WINDOW of
pairs by default rather than the whole season. Saves drifted about +0.5 a
week through the deadline and roughly zero in June; a September scenario
should be scored against the deadline rate it faces, not a season average.

HOW TO USE IT
-------------
    drift = estimate_drift(2026)
    ros   = apply_drift(ros_team_stats, weeks_remaining=3,
                        teams=[t for t in ros_team_stats if t != "Trade Winds"],
                        drift=drift)

`apply_drift` adjusts the REST-OF-SEASON lines, which is where a future
signing actually lands, so the correction flows through
`combine_actual_and_ros` and the Monte Carlo untouched.

CLI:
    python3 league_drift.py            # show the measured league drift
    python3 league_drift.py 2026 --weeks 3
"""

from __future__ import annotations

import copy
import statistics as _st
import sys
from pathlib import Path
from typing import Iterable, Optional

_ME_DIR = Path(__file__).resolve().parent
if str(_ME_DIR) not in sys.path:
    sys.path.insert(0, str(_ME_DIR))

from forecast_quality import _gap_days, clean_snapshots  # noqa: E402
from forecast_snapshot import ALL_CATS  # noqa: E402
from league_config import current_year

COUNTING_CATS = ["hr", "rbi", "r", "sb", "w", "k", "sv"]
RATE_CATS     = ["avg", "era", "whip"]

# Pairs closer together than this carry too little real movement to inform a
# weekly rate (2026 has several same-day duplicate runs).
_MIN_GAP_DAYS = 3

# Below this many snapshot PAIRS the median is not worth trusting; the
# category falls back to zero drift (the old frozen-league behaviour).
_MIN_PAIRS = 4

# Trailing pairs used by default. Roughly two months of weekly runs: long
# enough to be stable, short enough to reflect the current market.
_DEFAULT_WINDOW = 8

# Converts a median absolute deviation into a standard error of the median:
# sd ~= 1.4826*MAD, and SE(median) ~= 1.253*sd/sqrt(n).
_MAD_TO_SE = 1.4826 * 1.2533


# ---------------------------------------------------------------------------
# Measure
# ---------------------------------------------------------------------------

def _pair_medians(year: int, min_gap_days: int) -> list[dict]:
    """One row per usable snapshot pair: the median team's weekly move per category."""
    snaps, rejected = clean_snapshots(year)
    rows = []
    for a, b in zip(snaps, snaps[1:]):
        gap = _gap_days(a.get("captured_at"), b.get("captured_at"))
        if gap is None or gap < min_gap_days:
            continue
        ca = {p["team"]: p.get("cats", {}) for p in a.get("projected_standings", [])}
        cb = {p["team"]: p.get("cats", {}) for p in b.get("projected_standings", [])}
        shared = [t for t in ca if t in cb]
        if not shared:
            continue
        weeks = gap / 7.0
        row = {"from": (a.get("captured_at") or "")[:10],
               "to": (b.get("captured_at") or "")[:10],
               "gap_days": gap, "n_teams": len(shared), "cats": {}}
        for cat in ALL_CATS:
            vals = [(float(cb[t][cat]) - float(ca[t][cat])) / weeks
                    for t in shared
                    if isinstance(ca[t].get(cat), (int, float))
                    and isinstance(cb[t].get(cat), (int, float))]
            if vals:
                row["cats"][cat] = _st.median(vals)
        rows.append(row)
    rows_meta = {"n_snapshots_used": len(snaps), "n_snapshots_rejected": len(rejected)}
    for r in rows:
        r["_snapmeta"] = rows_meta
    return rows


def estimate_drift(year: int = current_year(),
                   min_gap_days: int = _MIN_GAP_DAYS,
                   window: Optional[int] = _DEFAULT_WINDOW) -> dict:
    """
    Per-category, per-week drift in a team's projected final total.

    Args:
        window: use only the trailing N snapshot pairs (None = whole season).

    Returns {cat: {"per_week", "spread", "n_pairs", "trusted"}} plus "_meta".
    A category with too few pairs reports per_week 0.0 and trusted False, so
    callers degrade to frozen-league behaviour rather than acting on a rate
    built from two data points.
    """
    all_rows = _pair_medians(year, min_gap_days)
    rows = all_rows[-window:] if window else all_rows
    snapmeta = all_rows[0]["_snapmeta"] if all_rows else {
        "n_snapshots_used": 0, "n_snapshots_rejected": 0}

    out: dict[str, dict] = {}
    for cat in ALL_CATS:
        vals = [r["cats"][cat] for r in rows if cat in r["cats"]]
        n = len(vals)
        if n < _MIN_PAIRS:
            out[cat] = {"per_week": 0.0, "spread": 0.0, "std_err": 0.0,
                        "n_pairs": n, "significant": False, "trusted": False}
            continue
        med = _st.median(vals)
        mad = _st.median([abs(v - med) for v in vals])
        # A drift smaller than its own standard error is week-to-week wobble,
        # not the league moving. Applying it would add noise to every
        # scenario, so it is reported and then ignored.
        se = _MAD_TO_SE * mad / (n ** 0.5) if mad > 0 else 0.0
        significant = abs(med) > se
        out[cat] = {"per_week": round(med, 5), "spread": round(mad, 5),
                    "std_err": round(se, 5), "n_pairs": n,
                    "significant": significant, "trusted": significant}

    out["_meta"] = {
        "year": year,
        "window": window,
        "n_pairs": len(rows),
        "n_pairs_available": len(all_rows),
        "pairs": [{"from": r["from"], "to": r["to"], "gap_days": r["gap_days"]} for r in rows],
        "min_pairs_required": _MIN_PAIRS,
        **snapmeta,
    }
    return out


def weeks_remaining(year: int = current_year(), today=None) -> float:
    """Whole-ish weeks left in the regular season, floored at zero."""
    from datetime import date
    today = today or date.today()
    from league_config import season_dates
    end = season_dates(year)[1]
    return max((end - today).days, 0) / 7.0


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

def apply_drift(ros_team_stats: dict[str, dict],
                weeks: float,
                teams: Optional[Iterable[str]] = None,
                drift: Optional[dict] = None,
                year: int = current_year()) -> tuple[dict[str, dict], dict]:
    """
    Move the named teams' rest-of-season lines forward by the measured league
    drift, so a scenario is scored against a league that also keeps shopping.

    Args:
        ros_team_stats: output of `season_forecast.build_team_stat_lines`.
        weeks:          how many weeks of drift to apply (see `weeks_remaining`).
        teams:          which teams to move; default every team. When testing
                        one of OUR moves, pass the other eleven, because our
                        side of the change is already explicit in the roster.
        drift:          output of `estimate_drift`; measured on demand if None.

    Returns (adjusted_copy, applied_meta). The input is not mutated.

    Rate categories are shifted through their components (_h/_ab, _er/_ip,
    _whip_ip/_ip) rather than by overwriting the rate, so that
    `combine_actual_and_ros` and the Monte Carlo still see a consistent line.
    """
    d = drift if drift is not None else estimate_drift(year)
    targets = set(teams) if teams is not None else set(ros_team_stats)
    adjusted = copy.deepcopy(ros_team_stats)
    applied: dict[str, float] = {}

    if weeks <= 0:
        return adjusted, {"weeks": 0.0, "teams": sorted(targets), "applied": {},
                          "note": "season over; no drift applied"}

    for cat in COUNTING_CATS:
        info = d.get(cat) or {}
        if not info.get("trusted"):
            continue
        delta = float(info["per_week"]) * weeks
        if delta == 0.0:
            continue
        applied[cat] = round(delta, 3)
        for team in targets:
            row = adjusted.get(team)
            if row is not None and isinstance(row.get(cat), (int, float)):
                # A category total can be dragged negative by a negative drift
                # on a thin team; clamp at zero the way the sim clamps totals.
                row[cat] = max(0.0, float(row[cat]) + delta)

    for cat in RATE_CATS:
        info = d.get(cat) or {}
        if not info.get("trusted"):
            continue
        delta = float(info["per_week"]) * weeks
        if delta == 0.0:
            continue
        applied[cat] = round(delta, 5)
        for team in targets:
            row = adjusted.get(team)
            if row is None or not isinstance(row.get(cat), (int, float)):
                continue
            new_rate = float(row[cat]) + delta
            if cat == "avg":
                new_rate = max(0.0, new_rate)
                ab = float(row.get("_ab", 0.0))
                row["avg"] = new_rate
                if ab:
                    row["_h"] = new_rate * ab
            elif cat == "era":
                new_rate = max(0.0, new_rate)
                ip = float(row.get("_ip", 0.0))
                row["era"] = new_rate
                if ip:
                    row["_er"] = new_rate * ip / 9.0
            elif cat == "whip":
                new_rate = max(0.0, new_rate)
                ip = float(row.get("_ip", 0.0))
                row["whip"] = new_rate
                if ip:
                    row["_whip_ip"] = new_rate * ip

    return adjusted, {
        "weeks": round(weeks, 2),
        "n_teams_moved": len(targets),
        "teams": sorted(targets),
        "applied": applied,
        "untrusted_cats": sorted(c for c in ALL_CATS
                                 if not (d.get(c) or {}).get("trusted")),
        "window": d.get("_meta", {}).get("window"),
        "source": d.get("_meta", {}),
    }


def drift_headline(drift: Optional[dict] = None, year: int = current_year()) -> str:
    """One line for a brief: which categories the league is actually moving in."""
    d = drift or estimate_drift(year)
    movers = [(c, v["per_week"]) for c, v in d.items()
              if c != "_meta" and v.get("trusted") and abs(v["per_week"]) >= 0.15
              and c in COUNTING_CATS]  # rate cats move too little to quote
    if not movers:
        return ("League drift: no category is moving fast enough to change a "
                "scenario. Frozen-roster scoring is safe this week.")
    movers.sort(key=lambda kv: -abs(kv[1]))
    parts = ", ".join(f"{c.upper()} {v:+.2f}/wk" for c, v in movers[:4])
    return (f"League drift: rival projections are still climbing in {parts}. "
            f"A scenario that freezes them overstates gains in those categories.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    yr = next((int(a) for a in sys.argv[1:] if a.isdigit()), current_year())
    wk = weeks_remaining(yr)
    if "--weeks" in sys.argv:
        wk = float(sys.argv[sys.argv.index("--weeks") + 1])

    d = estimate_drift(yr)
    meta = d["_meta"]
    print(f"League drift, {yr}: window = last {meta['n_pairs']} of "
          f"{meta['n_pairs_available']} snapshot pair(s), "
          f"{meta['n_snapshots_rejected']} run(s) rejected as corrupt")
    print(f"  ({meta['pairs'][0]['from']} -> {meta['pairs'][-1]['to']})" if meta["pairs"] else "")
    print(f"{'cat':<7}{'per week':>11}{'std err':>10}"
          f"{'x ' + format(wk, '.1f') + ' wks':>13}{'pairs':>7}  applied")
    for cat in ALL_CATS:
        v = d[cat]
        shown = v["per_week"] * wk if v["trusted"] else 0.0
        print(f"{cat:<7}{v['per_week']:>11.4f}{v.get('std_err', 0):>10.4f}"
              f"{shown:>13.3f}{v['n_pairs']:>7}  "
              f"{'yes' if v['trusted'] else 'no (within noise)'}")
    season = estimate_drift(yr, window=None)
    print(f"\n(whole-season rate for comparison: "
          + ", ".join(f"{c.upper()} {season[c]['per_week']:+.2f}"
                      for c in ("r", "rbi", "sv", "k", "w")) + ")")
    print()
    print(drift_headline(d, yr))
