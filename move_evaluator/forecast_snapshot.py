"""
forecast_snapshot.py — record-keeping for forecast calibration.

The season forecast is only trustworthy if we can eventually check it against
what actually happened. This module captures a dated snapshot of:

  - the projected FINAL standings (rank, points, per-category values) for all
    teams, straight from season_forecast,
  - the ACTUAL standings at snapshot time (passed in by the caller — the live
    CBS standings page is JS-rendered, so we don't parse it here),
  - optional notes / trades so we can attribute later movement.

Over the season these accumulate. At season end, feed the final standings to
`calibration_report()` to measure how well each snapshot's projection predicted
the finish (rank correlation + mean rank error). That error history is the raw
material for a future correction layer — the "does the model learn?" piece.

Nothing here changes the forecast; it only observes it.

CLI:
    python3 forecast_snapshot.py list
    python3 forecast_snapshot.py calibrate
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional
from league_config import current_year

_ME_DIR = Path(__file__).resolve().parent
if str(_ME_DIR) not in sys.path:
    sys.path.insert(0, str(_ME_DIR))

SNAPSHOT_DIR = _ME_DIR / "data" / "forecast_snapshots"
SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)

ALL_CATS = ["hr", "rbi", "r", "sb", "avg", "w", "k", "sv", "era", "whip"]


def _live_actual_standings(year: int) -> Optional[dict]:
    """Live CBS standings as {team: {rank, points}}, or None."""
    try:
        from scrape_standings import get_current_standings
        live = get_current_standings(year)
        if live.get("by_team"):
            return {t: {"rank": v["rank"], "points": v["points"]}
                    for t, v in live["by_team"].items()}
    except Exception:
        pass
    # Fall back to the saved standings file rather than recording nothing:
    # a snapshot with no reference ranking can never be graded.
    try:
        doc = json.loads(
            (_ME_DIR / "data" / "league_history" / f"standings_{year}.json").read_text())
        return {r["team"]: {"rank": r["rank"], "points": r.get("total_pts")}
                for r in doc.get("standings", [])}
    except Exception:
        return None


def snapshot_from_run(year: int,
                      standings,
                      metadata: dict,
                      note: str = "",
                      actual_standings: Optional[dict] = None,
                      trades: Optional[list[dict]] = None,
                      timestamp: Optional[str] = None) -> Path:
    """
    Save a snapshot from a forecast that has ALREADY been computed.

    `take_snapshot` re-runs the forecast, which means the file it saves is not
    the run the caller is holding: two runs minutes apart can differ, and the
    5 August 2026 brief ended up with no saved snapshot at all. This function
    records exactly the run that was used, plus the quality metadata it was
    graded with, so a brief is reproducible from its own file.
    """
    ts = timestamp or datetime.now().isoformat(timespec="seconds")
    if actual_standings is None:
        actual_standings = _live_actual_standings(year)

    projected = [{
        "team": r["team"],
        "proj_rank": int(r["proj_rank"]),
        "proj_points": float(r["total_points"]),
        "cats": {c: float(r[c]) for c in ALL_CATS if c in r},
    } for _, r in standings.iterrows()]

    doc = {
        "year": year,
        "captured_at": ts,
        "note": note,
        "trades": trades or [],
        "blend_source": metadata.get("batting_source", "?"),
        "projected_standings": projected,
        "actual_standings": actual_standings or {},
        # Provenance: what this run knew about itself when it was quoted.
        "run": {
            "mode":             metadata.get("mode"),
            "generated_at":     metadata.get("generated_at"),
            "scenario":         metadata.get("scenario"),
            "integrity":        metadata.get("integrity"),
            "accuracy":         metadata.get("accuracy"),
            "stability":        metadata.get("stability"),
            "league_drift":     metadata.get("league_drift"),
            "season_elapsed_fraction": metadata.get("season_elapsed_fraction"),
        },
    }
    return _write_snapshot(doc, year, ts)


def _write_snapshot(doc: dict, year: int, ts: str) -> Path:
    """Write a snapshot document, suffixing rather than clobbering same-day runs."""
    date_tag = ts[:10]
    out = SNAPSHOT_DIR / f"forecast_{year}_{date_tag}.json"
    n = 1
    while out.exists():
        n += 1
        out = SNAPSHOT_DIR / f"forecast_{year}_{date_tag}_{n}.json"
    out.write_text(json.dumps(doc, indent=2))
    return out


def take_snapshot(
    year: int = current_year(),
    actual_standings: Optional[dict] = None,
    note: str = "",
    trades: Optional[list[dict]] = None,
    timestamp: Optional[str] = None,
) -> Path:
    """
    Capture the current forecast (and optional actual standings / context) to a
    dated JSON file under data/forecast_snapshots/.

    Args:
        year:             season
        actual_standings: {team: {"rank": int, "points": float}} as of now.
                          Optional but strongly recommended — it's what we
                          calibrate against.
        note:             free-text context (e.g. "after Buxton/Sánchez trade").
        trades:           list of {acquired_by, player, from_team} dicts.
        timestamp:        ISO string; defaults to now.

    Returns the path written.
    """
    from season_forecast import run_season_forecast

    # Auto-capture live actual standings if the caller didn't supply them.
    if actual_standings is None:
        actual_standings = _live_actual_standings(year)

    standings, meta = run_season_forecast(year)
    ts = timestamp or datetime.now().isoformat(timespec="seconds")

    projected = []
    for _, r in standings.iterrows():
        projected.append({
            "team": r["team"],
            "proj_rank": int(r["proj_rank"]),
            "proj_points": float(r["total_points"]),
            "cats": {c: float(r[c]) for c in ALL_CATS if c in r},
        })

    doc = {
        "year": year,
        "captured_at": ts,
        "note": note,
        "trades": trades or [],
        "blend_source": meta.get("batting_source", "?"),
        "projected_standings": projected,
        "actual_standings": actual_standings or {},
    }

    return _write_snapshot(doc, year, ts)


def load_snapshots(year: int = current_year()) -> list[dict]:
    """All snapshots for a year, oldest first."""
    snaps = []
    for p in sorted(SNAPSHOT_DIR.glob(f"forecast_{year}_*.json")):
        try:
            snaps.append(json.loads(p.read_text()))
        except Exception:
            pass
    snaps.sort(key=lambda d: d.get("captured_at", ""))
    return snaps


def _rank_corr(rank_a: dict, rank_b: dict) -> Optional[float]:
    """Pearson corr of two {team: rank} maps over their shared teams."""
    teams = [t for t in rank_a if t in rank_b]
    if len(teams) < 3:
        return None
    import statistics as st
    a = [rank_a[t] for t in teams]
    b = [rank_b[t] for t in teams]
    sa, sb = st.pstdev(a), st.pstdev(b)
    if sa == 0 or sb == 0:
        return None
    ma, mb = st.mean(a), st.mean(b)
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b)) / len(teams)
    return cov / (sa * sb)


def calibration_report(year: int = current_year(), final_standings: Optional[dict] = None) -> dict:
    """
    Score each snapshot's projection against a reference ranking.

    Reference = `final_standings` (end of season) if provided, else each
    snapshot's own actual_standings (a running "is it tracking now?" check).

    final_standings / actual_standings: {team: {"rank": int, ...}}.

    Returns {snapshots: [{captured_at, n_teams, rank_corr, mean_abs_rank_err, note}], ...}.
    """
    out = {"year": year, "reference": "final" if final_standings else "actual_at_time", "snapshots": []}
    for snap in load_snapshots(year):
        proj_rank = {p["team"]: p["proj_rank"] for p in snap["projected_standings"]}
        ref = final_standings or {t: v for t, v in snap.get("actual_standings", {}).items()}
        ref_rank = {t: v["rank"] for t, v in ref.items() if isinstance(v, dict) and "rank" in v}
        corr = _rank_corr(proj_rank, ref_rank)
        teams = [t for t in proj_rank if t in ref_rank]
        mae = (sum(abs(proj_rank[t] - ref_rank[t]) for t in teams) / len(teams)) if teams else None
        out["snapshots"].append({
            "captured_at": snap.get("captured_at"),
            "note": snap.get("note", ""),
            "n_teams": len(teams),
            "rank_corr": round(corr, 3) if corr is not None else None,
            "mean_abs_rank_err": round(mae, 2) if mae is not None else None,
        })
    return out


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        for s in load_snapshots(current_year()):
            print(f"{s['captured_at']}  {len(s['projected_standings'])} teams  "
                  f"actual={'yes' if s.get('actual_standings') else 'no'}  "
                  f"note={s.get('note','')!r}")
    elif cmd == "calibrate":
        rep = calibration_report(current_year())
        print(f"Reference: {rep['reference']}")
        for s in rep["snapshots"]:
            print(f"  {s['captured_at']}  corr={s['rank_corr']}  "
                  f"mean|Δrank|={s['mean_abs_rank_err']}  ({s['note']})")
