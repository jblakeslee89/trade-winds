"""
forecast_scenario.py — price a roster change against a league that also moves.

The 5 August 2026 brief scored each candidate move by rebuilding the league
forecast with our roster changed and the other eleven left exactly as found.
That is what made a closer look like three or four free rungs in saves. It
was not: the whole league was shopping the same deadline, and the nine and a
half saves we added bought nothing.

`score_scenario` is the entry point that was missing. It runs the forecast
twice from the same inputs, once as-is and once with the roster change, and
applies the measured league drift (league_drift.py) to the other eleven teams
in both runs so the comparison is like for like.

    from forecast_scenario import score_scenario
    res = score_scenario(2026, "Trade Winds",
                         add=["Emmanuel Clase"], drop=["Curtis Mead"])
    print(res["summary"])

Set `rival_drift=False` to reproduce the old frozen-league number; the
difference between the two is the size of the bias the brief was carrying.

CLI:
    python3 forecast_scenario.py --team "Trade Winds" --add "X" --drop "Y"
    python3 forecast_scenario.py --team "Trade Winds" --add "X" --no-drift
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterable, Optional
from league_config import current_year

_ME_DIR = Path(__file__).resolve().parent
if str(_ME_DIR) not in sys.path:
    sys.path.insert(0, str(_ME_DIR))


def _norm(s: str) -> str:
    return " ".join(str(s).lower().replace(".", "").replace("'", "").split())


def apply_roster_change(rosters: dict[str, list[str]],
                        team: str,
                        add: Iterable[str] = (),
                        drop: Iterable[str] = ()) -> tuple[dict, dict]:
    """
    Return a copy of `rosters` with `add`/`drop` applied to `team`.

    Reports every name it could not drop rather than silently ignoring it: a
    scenario that quietly failed to drop anyone scores a 24-man roster and
    flatters the move.
    """
    import copy
    out = copy.deepcopy(rosters)
    if team not in out:
        raise KeyError(f"No such team in rosters: {team!r}. Have: {sorted(out)}")

    roster = list(out[team])
    dropped, missing = [], []
    for name in drop:
        hit = next((p for p in roster if _norm(p) == _norm(name)), None)
        if hit is None:
            missing.append(name)
        else:
            roster.remove(hit)
            dropped.append(hit)

    added = [a for a in add if _norm(a) not in {_norm(p) for p in roster}]
    roster.extend(added)
    out[team] = roster
    return out, {"team": team, "added": added, "dropped": dropped,
                 "drop_not_found": missing,
                 "roster_size_before": len(rosters[team]),
                 "roster_size_after": len(roster)}


def _team_row(df, team: str) -> dict:
    m = df[df["team"] == team]
    return m.iloc[0].to_dict() if len(m) else {}


def _odds(meta: dict, team: str) -> dict:
    """Title odds for `team`. The sim table is a DataFrame; older runs stored a list."""
    table = (meta.get("simulation") or {}).get("table")
    if table is None:
        rows = []
    elif hasattr(table, "to_dict"):
        rows = table.to_dict("records")
    else:
        rows = list(table)
    row = next((r for r in rows if r.get("team") == team), {})
    return {"p_first": row.get("p_first"), "p_top3": row.get("p_top3"),
            "exp_pts": row.get("exp_pts"), "mean_rank": row.get("mean_rank")}


def score_scenario(year: int,
                   team: str,
                   add: Iterable[str] = (),
                   drop: Iterable[str] = (),
                   rival_drift: bool = True,
                   snapshot_note: Optional[str] = None,
                   **forecast_kwargs) -> dict:
    """
    Score a roster change: projected points and title odds, before and after.

    rival_drift=True (the default) moves the other eleven teams forward by the
    measured league drift in BOTH runs, so the delta is the value of our move
    against a league that keeps improving. False reproduces the old
    frozen-league scoring.
    """
    from season_forecast import load_fantasy_rosters, run_season_forecast

    add, drop = list(add), list(drop)
    base_rosters = load_fantasy_rosters(year)
    if not base_rosters:
        return {"error": "No roster file found."}
    new_rosters, change = apply_roster_change(base_rosters, team, add, drop)

    common = dict(rosters_override=None, rival_drift=rival_drift,
                  drift_exclude=team if rival_drift else None, **forecast_kwargs)

    before_df, before_meta = run_season_forecast(
        year, **{**common, "rosters_override": base_rosters})
    after_df, after_meta = run_season_forecast(
        year, **{**common, "rosters_override": new_rosters,
                 "snapshot_note": snapshot_note})

    b_row, a_row = _team_row(before_df, team), _team_row(after_df, team)
    b_odds, a_odds = _odds(before_meta, team), _odds(after_meta, team)

    def _d(a, b):
        return round(a - b, 4) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None

    d_pts = _d(a_row.get("total_points"), b_row.get("total_points"))
    d_p1 = _d(a_odds.get("p_first"), b_odds.get("p_first"))

    # The simulation's own sampling error on P(1st). Two independent runs of
    # n draws each: SE ~= sqrt(2 * p(1-p)/n). A delta inside this is a tie.
    n = ((after_meta.get("simulation") or {}).get("n_draws")) or 1000
    p = b_odds.get("p_first")
    se = round((2 * p * (1 - p) / n) ** 0.5, 4) if isinstance(p, (int, float)) else None
    decisive = (d_p1 is not None and se is not None and abs(d_p1) > 2 * se)

    stab = (after_meta.get("stability") or {})
    band = stab.get("band_pts")

    lines = [
        f"{team}: add {', '.join(add) or '(none)'} / drop {', '.join(drop) or '(none)'}",
        f"  projected points   {b_row.get('total_points')} -> {a_row.get('total_points')}"
        + (f"   ({d_pts:+.1f})" if d_pts is not None else ""),
        f"  P(1st)             {b_odds.get('p_first')} -> {a_odds.get('p_first')}"
        + (f"   ({d_p1:+.3f}, +/-{se:.3f})" if d_p1 is not None and se else ""),
        f"  verdict            " + (
            "moves the odds" if decisive else
            "inside simulation noise; treat as no change"),
    ]
    if band:
        lines.append(f"  note               week-to-week swing is +/-{band} pts; a gain "
                     f"smaller than that will not be visible next week")
    if rival_drift:
        applied = ((after_meta.get("scenario") or {}).get("drift_applied") or {}).get("applied") or {}
        lines.append("  rival drift        " + (
            ", ".join(f"{c.upper()} {v:+g}" for c, v in applied.items())
            or "nothing significant this week"))
    else:
        lines.append("  rival drift        OFF (frozen-league scoring; overstates deadline adds)")
    if change["drop_not_found"]:
        lines.append(f"  WARNING            could not drop: {', '.join(change['drop_not_found'])}")

    return {
        "team": team, "add": add, "drop": drop,
        "change": change,
        "rival_drift": rival_drift,
        "before": {"points": b_row.get("total_points"), "rank": b_row.get("proj_rank"), **b_odds},
        "after":  {"points": a_row.get("total_points"), "rank": a_row.get("proj_rank"), **a_odds},
        "delta_points": d_pts,
        "delta_p_first": d_p1,
        "p_first_std_err": se,
        "decisive": decisive,
        "stability_band_pts": band,
        "snapshot": after_meta.get("snapshot"),
        "summary": "\n".join(lines),
    }


def compare_drift_assumption(year: int, team: str,
                             add: Iterable[str] = (),
                             drop: Iterable[str] = ()) -> dict:
    """
    Score the same move both ways. The gap is the frozen-league bias, i.e. how
    much the old method would have overstated this particular add.
    """
    on = score_scenario(year, team, add, drop, rival_drift=True)
    off = score_scenario(year, team, add, drop, rival_drift=False)
    bias = None
    if isinstance(on.get("delta_points"), (int, float)) and isinstance(off.get("delta_points"), (int, float)):
        bias = round(off["delta_points"] - on["delta_points"], 2)
    return {"with_drift": on, "frozen_league": off, "overstatement_pts": bias}


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    args = sys.argv[1:]

    def _multi(flag):
        out, i = [], 0
        while flag in args[i:]:
            j = args.index(flag, i)
            if j + 1 < len(args):
                out.append(args[j + 1])
            i = j + 1
        return out

    year = next((int(a) for a in args if a.isdigit() and len(a) == 4), current_year())
    team = args[args.index("--team") + 1] if "--team" in args else "Trade Winds"
    res = score_scenario(year, team, add=_multi("--add"), drop=_multi("--drop"),
                         rival_drift="--no-drift" not in args)
    print()
    print(res.get("summary") or res.get("error"))
