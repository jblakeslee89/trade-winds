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

Every snapshot also records the simulation summary (widened p10/p90,
P(1st)), the empirical band around current standings, input ages, roster
counts and the mode, and archives a dated copy of the roster scrape under
data/rosters/archive/.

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
ROSTER_DIR = _ME_DIR / "data" / "rosters"
ROSTER_ARCHIVE_DIR = ROSTER_DIR / "archive"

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


class SnapshotSkipped(RuntimeError):
    """An unattended snapshot was refused because its inputs are not
    trustworthy (stale or mismatched input dates, corrupt team lines)."""


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def archive_roster_scrape(year: int, date_tag: str,
                          rosters: Optional[dict] = None) -> Optional[Path]:
    """
    Keep a dated copy of the roster scrape the snapshot was built on.

    Rosters are gitignored and the 2026 audit had to rebuild them from the
    transaction log. Copies data/rosters/rosters_<year>.json to
    data/rosters/archive/rosters_<year>_<date>.json; when no scrape exists
    the `rosters` name map the run used is written instead. Returns the path
    written, or None when there is nothing to archive.
    """
    src = ROSTER_DIR / f"rosters_{year}.json"
    if src.exists():
        payload = src.read_text()
    elif rosters:
        payload = json.dumps({"source": "forecast name map", "rosters": rosters}, indent=2)
    else:
        return None
    ROSTER_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    out = ROSTER_ARCHIVE_DIR / f"rosters_{year}_{date_tag}.json"
    out.write_text(payload)
    return out


def snapshot_from_run(year: int,
                      standings,
                      metadata: dict,
                      note: str = "",
                      actual_standings: Optional[dict] = None,
                      trades: Optional[list[dict]] = None,
                      timestamp: Optional[str] = None,
                      rosters: Optional[dict] = None,
                      archive_rosters: bool = True) -> Path:
    """
    Save a snapshot from a forecast that has ALREADY been computed.

    `take_snapshot` used to re-run the forecast and save its own copy, which
    meant the file was not the run the caller was holding: two runs minutes
    apart can differ, and the 5 August 2026 brief ended up with no saved
    snapshot at all. This function records exactly the run that was used,
    plus the quality metadata it was graded with, so a brief is reproducible
    from its own file.

    Per team it stores the model's expected points, the simulation's
    widened p10/p90 (and the raw ones), P(1st) and P(Top3) when the
    simulation ran, the current points with the empirical 80% band, and the
    roster counts. The run block stores the mode, the input ages and the
    bias / band settings. A dated copy of the roster scrape is archived
    alongside (see archive_roster_scrape).
    """
    ts = timestamp or datetime.now().isoformat(timespec="seconds")
    if actual_standings is None:
        actual_standings = _live_actual_standings(year)

    sim = metadata.get("simulation") or {}
    sim_table = sim.get("table")
    sim_by_team: dict = {}
    if sim_table is not None and hasattr(sim_table, "iterrows"):
        for _, s in sim_table.iterrows():
            sim_by_team[str(s.get("team", "")).strip()] = s
    band = (metadata.get("empirical_band") or {}).get("teams") or {}
    counts = metadata.get("roster_counts") or {}

    projected = []
    for _, r in standings.iterrows():
        team = str(r["team"])
        entry = {
            "team": team,
            "proj_rank": int(r["proj_rank"]),
            "proj_points": float(r["total_points"]),
            "cats": {c: float(r[c]) for c in ALL_CATS if c in r},
        }
        s = sim_by_team.get(team.strip())
        if s is not None:
            entry["sim"] = {k: _num(s.get(k)) for k in
                            ("exp_pts", "p10_pts", "p90_pts", "p10_pts_raw",
                             "p90_pts_raw", "p_first", "p_top3", "mean_rank")
                            if k in s}
        b = band.get(team)
        if b:
            entry["current_points"] = b.get("points")
            entry["current_rank"] = b.get("rank")
            entry["band_80"] = [b.get("low"), b.get("high")]
        if team in counts:
            entry["roster_count"] = counts[team]
        projected.append(entry)

    inputs = metadata.get("input_dates") or {}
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
            "as_of":            metadata.get("as_of"),
            "scenario":         metadata.get("scenario"),
            "integrity":        metadata.get("integrity"),
            "accuracy":         metadata.get("accuracy"),
            "stability":        metadata.get("stability"),
            "league_drift":     metadata.get("league_drift"),
            "season_elapsed_fraction": metadata.get("season_elapsed_fraction"),
            "input_dates":      inputs,
            "standings_age_hours":   inputs.get("standings_age_hours"),
            "steamer_ros_age_hours": inputs.get("steamer_ros_age_hours"),
            "roster_counts":    counts,
            "unmatched_players": metadata.get("unmatched_players"),
            "empirical_band": {k: v for k, v in (metadata.get("empirical_band") or {}).items()
                               if k != "teams"},
            "ros_bias_correction": metadata.get("ros_bias_correction"),
            "simulation_ran":   bool(sim_by_team),
            "sim_band_inflation": sim.get("band_inflation"),
            "simulation_error": sim.get("error"),
        },
    }
    path = _write_snapshot(doc, year, ts)
    if archive_rosters:
        try:
            arch = archive_roster_scrape(year, ts[:10], rosters)
            if arch is not None:
                doc["roster_archive"] = str(arch)
                path.write_text(json.dumps(doc, indent=2))
        except Exception as exc:
            print(f"[snapshot] WARNING: roster archive failed: {exc}")
    return path


def _write_snapshot(doc: dict, year: int, ts: str) -> Path:
    """Write a snapshot document, suffixing rather than clobbering same-day runs."""
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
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
    require_fresh_inputs: bool = True,
) -> Path:
    """
    Run the forecast and save it to a dated JSON file under
    data/forecast_snapshots/ (via snapshot_from_run, so the saved file is the
    full record: simulation, empirical band, input ages, roster counts).

    This is the unattended path (the weekly run calls it). It refuses to
    save a run it cannot vouch for:
      - season_forecast.ForecastInputError propagates (empty roster scrape,
        missing category actuals in season, unmatched team names);
      - SnapshotSkipped is raised when `require_fresh_inputs` and the input
        date check failed (stale or mismatched standings / Steamer ROS), or
        when the integrity check found a corrupt team line.
    Callers that must not crash should catch both and log.

    Args:
        year:             season
        actual_standings: {team: {"rank": int, "points": float}} as of now.
                          Defaults to the live standings.
        note:             free-text context (e.g. "after Buxton/Sánchez trade").
        trades:           list of {acquired_by, player, from_team} dicts.
        timestamp:        ISO string; defaults to now.

    Returns the path written.
    """
    from season_forecast import load_fantasy_rosters, run_season_forecast

    standings, meta = run_season_forecast(year)
    if standings is None or standings.empty:
        raise SnapshotSkipped(f"forecast produced no table ({meta.get('error', 'unknown')})")

    inputs = meta.get("input_dates") or {}
    if require_fresh_inputs and inputs and not inputs.get("ok", True):
        raise SnapshotSkipped("input dates failed: " + "; ".join(inputs.get("warnings", [])))
    integ = meta.get("integrity") or {}
    if integ and not integ.get("ok", True):
        raise SnapshotSkipped("corrupt team line(s): "
                              + ", ".join(integ.get("corrupt_teams", [])))

    try:
        rosters = load_fantasy_rosters(year)
    except Exception:
        rosters = None
    return snapshot_from_run(year, standings, meta, note=note,
                             actual_standings=actual_standings,
                             trades=trades, timestamp=timestamp,
                             rosters=rosters)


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
