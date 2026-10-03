"""
forecast_quality.py — how good is the forecast, and how much should we round it?

`empirical_band` gives the honest 80% range for a team's final points around
its CURRENT standings total, fitted on 2026 errors. The dashboard leads with
it; the model forecast is a secondary column.

Three further jobs, all of them things the 5 August 2026 deadline brief should have
done and did not:

1. GRADE (`current_grade`). Score the saved snapshots against a reference
   ranking AND against the naive baseline "today's standings will hold".
   A forecast that cannot beat persistence has no skill worth acting on, so
   the grade is reported as a skill score, not just a raw correlation. The
   August brief advertised a 0.91 correlation measured in May; the live grade
   that week was 0.69 and its skill against persistence was negative.

2. STABILITY (`weekly_stability`). Measure how much a team's projected finish
   actually moves week to week. That spread, not the Monte Carlo's p10/p90,
   is the honest error bar on a single run's projected finish: the simulation
   only reports sampling noise *within* one set of inputs, while the inputs
   themselves move every week.

3. INTEGRITY (`snapshot_integrity`, `check_team_stats`). Detect runs where a
   team's line came out corrupt. In the 3 August 2026 snapshot the Bombers
   carried avg 0.0, era 9.99 and whip 2.0 (sentinel values for "this team has
   no rest-of-season projection"), which silently distorted the category
   ranks of all eleven other teams in that run.

Nothing here changes a forecast. It observes, grades and flags.

CLI:
    python3 forecast_quality.py grade
    python3 forecast_quality.py stability
    python3 forecast_quality.py integrity
"""

from __future__ import annotations

import math
import statistics as _st
import sys
from pathlib import Path
from typing import Optional

_ME_DIR = Path(__file__).resolve().parent
if str(_ME_DIR) not in sys.path:
    sys.path.insert(0, str(_ME_DIR))

from datetime import datetime as _dt  # noqa: E402

from forecast_snapshot import ALL_CATS, load_snapshots  # noqa: E402
from league_config import current_year

# A snapshot taken fewer than this many days before the reference standings is
# being graded on a nearly settled question; it is listed but never averaged.
SETTLED_DAYS = 14

# Sentinel values written when a team has no usable rest-of-season line.
# A real AYRL team never posts these, so their presence means the run is bad.
_SENTINELS = {
    "avg":  lambda v: v <= 0.05,
    "era":  lambda v: v >= 9.0,
    "whip": lambda v: v >= 1.9,
}
# A team line this far below the league median in a counting category is
# implausible for a 23-man roster and usually means missing ROS.
_COUNTING_FLOOR_RATIO = 0.55


# ---------------------------------------------------------------------------
# 0. Empirical band around the current standings
# ---------------------------------------------------------------------------

# Fitted on the 2026 season (audit/2026/forecast, run_audit.py): the error of
# "final points = current points" had RMSE = 17.9 * remaining_fraction ** 0.64
# roto points per team. An 80% two-sided band is +/-1.28 RMSE. That gives
# about +/-15 at mid-season, +/-10.6 with 30% left and +/-5.2 with 10% left.
# The Monte Carlo's own band at Jul 4 was about +/-6.3, which is why the
# dashboard leads with this band instead. One season, 12 teams: refit after
# 2027.
EMPIRICAL_RMSE_SCALE = 17.9
EMPIRICAL_RMSE_EXPONENT = 0.64
EMPIRICAL_BAND_Z80 = 1.28


def empirical_band_halfwidth(remaining_fraction: float) -> float:
    """80% half-width, in roto points, for a team's final total.

    `remaining_fraction` is the share of the regular season still to play
    (clamped to [0, 1]). Zero remaining means the standings are final.
    """
    try:
        r = float(remaining_fraction)
    except (TypeError, ValueError):
        r = 1.0
    r = min(max(r, 0.0), 1.0)
    return EMPIRICAL_BAND_Z80 * EMPIRICAL_RMSE_SCALE * r ** EMPIRICAL_RMSE_EXPONENT


def empirical_band(current_points: float,
                   remaining_fraction: float) -> tuple[float, float]:
    """(low, high) 80% range for a team's final points around its current total."""
    hw = empirical_band_halfwidth(remaining_fraction)
    p = float(current_points)
    return (round(p - hw, 1), round(p + hw, 1))


# ---------------------------------------------------------------------------
# 3. Integrity
# ---------------------------------------------------------------------------

def check_team_stats(rows: dict[str, dict]) -> dict:
    """
    Flag corrupt team lines in a set of projected category totals.

    Args:
        rows: {team: {cat: value}} — accepts either a snapshot's `cats` dicts
              or a forecast standings row.

    Returns {"ok": bool, "corrupt_teams": [...], "reasons": {team: [str]}}.
    """
    reasons: dict[str, list[str]] = {}
    if not rows:
        return {"ok": True, "corrupt_teams": [], "reasons": {}, "n_teams": 0}

    for cat, is_bad in _SENTINELS.items():
        for team, cats in rows.items():
            v = cats.get(cat)
            if v is None:
                continue
            try:
                if is_bad(float(v)):
                    reasons.setdefault(team, []).append(f"{cat}={v} (sentinel)")
            except (TypeError, ValueError):
                reasons.setdefault(team, []).append(f"{cat}={v!r} (not numeric)")

    # Counting-stat collapse: a team far under the league median in several
    # categories at once has lost its rest-of-season contribution.
    for cat in ("hr", "rbi", "r", "k"):
        vals = [float(c[cat]) for c in rows.values()
                if isinstance(c.get(cat), (int, float))]
        if len(vals) < 4:
            continue
        med = _st.median(vals)
        if med <= 0:
            continue
        for team, cats in rows.items():
            v = cats.get(cat)
            if isinstance(v, (int, float)) and float(v) < med * _COUNTING_FLOOR_RATIO:
                reasons.setdefault(team, []).append(
                    f"{cat}={v:.0f} vs league median {med:.0f}")

    # One low counting stat is a bad team; three or a sentinel is a bad run.
    corrupt = [t for t, rs in reasons.items()
               if len(rs) >= 3 or any("sentinel" in r or "not numeric" in r for r in rs)]
    return {
        "ok": not corrupt,
        "corrupt_teams": sorted(corrupt),
        "reasons": {t: reasons[t] for t in corrupt},
        "n_teams": len(rows),
    }


def snapshot_integrity(snap: dict) -> dict:
    """Run `check_team_stats` over one saved snapshot's projected standings."""
    rows = {p["team"]: p.get("cats", {}) for p in snap.get("projected_standings", [])}
    out = check_team_stats(rows)
    out["captured_at"] = snap.get("captured_at")
    return out


def clean_snapshots(year: int = current_year()) -> tuple[list[dict], list[dict]]:
    """Split saved snapshots into (usable, rejected-for-corruption)."""
    good, bad = [], []
    for snap in load_snapshots(year):
        (good if snapshot_integrity(snap)["ok"] else bad).append(snap)
    return good, bad


# ---------------------------------------------------------------------------
# 1. Grade
# ---------------------------------------------------------------------------

def _rank_corr(a: dict, b: dict) -> Optional[float]:
    ks = [k for k in a if k in b]
    n = len(ks)
    if n < 3:
        return None
    ia = {k: i for i, k in enumerate(sorted(ks, key=lambda k: a[k]))}
    ib = {k: i for i, k in enumerate(sorted(ks, key=lambda k: b[k]))}
    return 1 - 6 * sum((ia[k] - ib[k]) ** 2 for k in ks) / (n * (n * n - 1))


def _mean_abs_rank_err(a: dict, b: dict) -> Optional[float]:
    ks = [k for k in a if k in b]
    return (sum(abs(a[k] - b[k]) for k in ks) / len(ks)) if ks else None


def _reference_ranks(year: int, final_standings: Optional[dict]) -> dict:
    """Ranking to grade against: supplied finals, else the live standings."""
    if final_standings:
        return {t: v["rank"] for t, v in final_standings.items()
                if isinstance(v, dict) and "rank" in v}
    try:
        import json
        p = _ME_DIR / "data" / "league_history" / f"standings_{year}.json"
        doc = json.loads(p.read_text())
        return {r["team"]: r["rank"] for r in doc.get("standings", [])}
    except Exception:
        return {}


def grade_history(year: int = current_year(),
                  final_standings: Optional[dict] = None,
                  skip_corrupt: bool = True) -> list[dict]:
    """
    Grade every saved snapshot against the reference ranking, next to the
    persistence baseline (the standings as they stood when the snapshot was
    taken). `skill` > 0 means the model beat "assume the table holds".

    Grading against the LIVE standings rather than final ones flatters recent
    snapshots, because a forecast made yesterday is being graded on a question
    whose answer is nearly settled. Use `final_standings` at season end for the
    clean read; `is_settled` marks rows where the reference is close in time.
    """
    ref = _reference_ranks(year, final_standings)
    if not ref:
        return []
    snaps = clean_snapshots(year)[0] if skip_corrupt else load_snapshots(year)
    ref_date = None if final_standings else _dt.now().isoformat(timespec="seconds")

    out = []
    for snap in snaps:
        model = {p["team"]: p["proj_rank"] for p in snap.get("projected_standings", [])}
        actual = snap.get("actual_standings") or {}
        persist = {t: v["rank"] for t, v in actual.items()
                   if isinstance(v, dict) and "rank" in v}
        if not model or not persist:
            continue
        m_err = _mean_abs_rank_err(model, ref)
        p_err = _mean_abs_rank_err(persist, ref)
        if m_err is None or p_err is None:
            continue
        gap = _gap_days(snap.get("captured_at"), ref_date) if ref_date else None
        out.append({
            "captured_at":       snap.get("captured_at"),
            "note":              snap.get("note", ""),
            # A run taken days before the reference is graded on a question
            # already answered; it tells us nothing about forecasting skill.
            "days_before_ref":   gap,
            "is_settled":        (gap is not None and gap < SETTLED_DAYS),
            "model_rank_corr":   round(_rank_corr(model, ref) or 0.0, 3),
            "model_rank_err":    round(m_err, 2),
            "persistence_err":   round(p_err, 2),
            # Skill: fraction of the baseline's error the model removed.
            # 0 = no better than the table; 1 = perfect; negative = worse.
            "skill":             round((p_err - m_err) / p_err, 3) if p_err else None,
            "beat_baseline":     m_err < p_err - 1e-9,
            "tied_baseline":     abs(m_err - p_err) <= 1e-9,
        })
    return out


def current_grade(year: int = current_year(),
                  final_standings: Optional[dict] = None,
                  recent_n: int = 4) -> dict:
    """
    The headline the cover of a brief should carry.

    Returns the latest snapshot's grade, the season-to-date record against the
    persistence baseline, and whether the most recent run is an outlier by the
    season's own standards (which is what nobody checked on 5 August 2026).
    """
    hist = grade_history(year, final_standings=final_standings)
    if not hist:
        return {"year": year, "available": False,
                "reason": "no gradeable snapshots (need projected + actual standings)"}

    # Grade only on runs far enough from the reference to be a real test.
    scored = [h for h in hist if not h["is_settled"]] or hist
    errs = [h["model_rank_err"] for h in scored]
    latest = hist[-1]
    recent = scored[-recent_n:] if len(scored) >= recent_n else scored
    wins = sum(1 for h in scored if h["beat_baseline"])
    ties = sum(1 for h in scored if h["tied_baseline"])

    med = _st.median(errs)
    ranked = sorted(errs)
    p80 = ranked[min(len(ranked) - 1, int(0.8 * len(ranked)))]
    skills = [h["skill"] for h in scored if h["skill"] is not None]

    return {
        "year": year,
        "available": True,
        "reference": "final" if final_standings else "live_standings",
        "n_snapshots": len(hist),
        "n_scored": len(scored),
        "settled_excluded": len(hist) - len(scored),
        "latest": latest,
        "season_mean_rank_err": round(_st.mean(errs), 2),
        "season_median_rank_err": round(med, 2),
        "season_mean_skill": round(_st.mean(skills), 3) if skills else None,
        "recent_mean_rank_err": round(_st.mean(h["model_rank_err"] for h in recent), 2),
        "beat_baseline_weeks": wins,
        "tied_baseline_weeks": ties,
        "has_skill": wins > (len(scored) - ties) / 2,
        "latest_is_outlier": (not latest["is_settled"]) and latest["model_rank_err"] > p80,
        "outlier_threshold": round(p80, 2),
    }


def grade_headline(grade: Optional[dict] = None, year: int = current_year()) -> str:
    """One line, meant to be printed on any brief or dashboard that quotes a forecast."""
    g = grade or current_grade(year)
    if not g.get("available"):
        return "Forecast accuracy: not yet gradeable."
    n = g["n_scored"]
    verdict = ("beats the 'standings hold' baseline"
               if g["has_skill"] else
               "has NOT beaten the 'standings hold' baseline")
    line = (f"Forecast accuracy: typically off by {g['season_median_rank_err']} places per team "
            f"across {n} graded run(s); {verdict} "
            f"({g['beat_baseline_weeks']} win(s), {g['tied_baseline_weeks']} tie(s)).")
    lat = g["latest"]
    if lat["is_settled"]:
        line += ("  The newest run is too recent to grade; the numbers above are "
                 "the record it inherits.")
    elif g["latest_is_outlier"]:
        line += (f"  WARNING: this run is off by {lat['model_rank_err']}, worse than "
                 f"{g['outlier_threshold']} for 80% of the season. Treat it with caution.")
    else:
        line += f"  This run is off by {lat['model_rank_err']}."
    return line


# ---------------------------------------------------------------------------
# 2. Stability
# ---------------------------------------------------------------------------

def _gap_days(a: Optional[str], b: Optional[str]) -> Optional[int]:
    """Whole days between two ISO timestamps, or None if either is unparseable."""
    from datetime import datetime as _dt
    try:
        return (_dt.fromisoformat(b) - _dt.fromisoformat(a)).days
    except Exception:
        return None


def weekly_stability(year: int = current_year(), recent_n: int = 4,
                     min_gap_days: int = 3) -> dict:
    """
    How far a team's projected finish typically moves between consecutive runs.

    This is the error bar that matters when quoting a projected finish. The
    Monte Carlo p10/p90 answers "given these inputs, how do the dice fall";
    this answers "how much do the inputs themselves move by next week", which
    in 2026 was the larger of the two around the trade deadline.

    Pairs closer together than `min_gap_days` are skipped: several 2026 dates
    carry two runs hours apart, and those near-zero deltas would understate
    how much a real week moves the forecast.
    """
    snaps = clean_snapshots(year)[0]
    if len(snaps) < 2:
        return {"year": year, "available": False, "n_pairs": 0}

    pair_means, per_pair = [], []
    for a, b in zip(snaps, snaps[1:]):
        gap = _gap_days(a.get("captured_at"), b.get("captured_at"))
        if gap is not None and gap < min_gap_days:
            continue
        pa = {p["team"]: p["proj_points"] for p in a.get("projected_standings", [])}
        pb = {p["team"]: p["proj_points"] for p in b.get("projected_standings", [])}
        deltas = [abs(pb[t] - pa[t]) for t in pa if t in pb]
        if not deltas:
            continue
        raw = _st.mean(deltas)
        # Express every gap as a 7-day-equivalent move. Snapshots are not
        # evenly spaced (a rejected corrupt run leaves a 13-day hole), and a
        # projection wanders roughly as a random walk, so a fortnight's drift
        # is about sqrt(2) of a week's, not twice it.
        scaled = raw * ((7.0 / gap) ** 0.5) if gap and gap > 0 else raw
        pair_means.append(scaled)
        per_pair.append({
            "from": (a.get("captured_at") or "")[:10],
            "to":   (b.get("captured_at") or "")[:10],
            "gap_days": gap,
            "mean_abs_delta_pts": round(raw, 2),
            "weekly_equiv_pts":   round(scaled, 2),
            "max_abs_delta_pts":  round(max(deltas), 2),
        })
    if not pair_means:
        return {"year": year, "available": False, "n_pairs": 0}

    recent = pair_means[-recent_n:]
    typical = _st.median(pair_means)
    return {
        "year": year,
        "available": True,
        "n_pairs": len(pair_means),
        # Median is the honest "typical week"; the mean is dragged by deadline weeks.
        "typical_weekly_swing_pts": round(typical, 2),
        "recent_weekly_swing_pts":  round(_st.mean(recent), 2),
        "worst_weekly_swing_pts":   round(max(pair_means), 2),
        # Band half-width to quote around a projected finish. Uses the recent
        # regime when it is noisier than usual, so deadline weeks widen the band.
        # Round up so the quoted band never falls below the typical swing.
        "band_pts": math.ceil(max(typical, _st.mean(recent)) * 10 - 1e-9) / 10,
        "pairs": per_pair,
    }


def projected_range(points: float,
                    stability: Optional[dict] = None,
                    year: int = current_year()) -> tuple[float, float]:
    """Turn a projected point total into the range a brief should actually quote."""
    s = stability or weekly_stability(year)
    band = s.get("band_pts", 0.0) if s.get("available") else 0.0
    return (round(points - band, 1), round(points + band, 1))


def stability_headline(stability: Optional[dict] = None, year: int = current_year()) -> str:
    s = stability or weekly_stability(year)
    if not s.get("available"):
        return "Forecast stability: not enough snapshots yet."
    return (f"Forecast stability: a team's projected finish moves about "
            f"{s['typical_weekly_swing_pts']} points in a typical week "
            f"({s['recent_weekly_swing_pts']} recently, worst {s['worst_weekly_swing_pts']}). "
            f"Quote projected points as +/-{s['band_pts']}.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "grade"
    yr = next((int(a) for a in sys.argv[2:] if a.isdigit()), current_year())

    if cmd == "grade":
        g = current_grade(yr)
        print(grade_headline(g, yr))
        print()
        if g.get("available"):
            print(f"{'week':<22}{'model err':>10}{'baseline':>10}{'skill':>8}  winner")
            for h in grade_history(yr):
                w = ('model' if h['beat_baseline']
                     else 'tie' if h['tied_baseline'] else 'standings')
                if h["is_settled"]:
                    w += "  (too recent to count)"
                print(f"{(h['captured_at'] or '')[:16]:<22}"
                      f"{h['model_rank_err']:>10.2f}{h['persistence_err']:>10.2f}"
                      f"{(h['skill'] if h['skill'] is not None else 0):>8.2f}  {w}")
            print(f"\nGraded on {g['n_scored']} run(s); {g['settled_excluded']} excluded as "
                  f"too recent to be a real test.")
            print(f"Season mean skill vs baseline: {g['season_mean_skill']:+.3f} "
                  f"({'has skill' if g['has_skill'] else 'NO demonstrated skill'})")

    elif cmd == "stability":
        s = weekly_stability(yr)
        print(stability_headline(s, yr))
        if s.get("available"):
            print()
            for p in s["pairs"]:
                print(f"  {p['from']} -> {p['to']}  ({str(p['gap_days'])+'d':>4})  "
                      f"mean {p['mean_abs_delta_pts']:>5.2f}   "
                      f"7d-equiv {p['weekly_equiv_pts']:>5.2f}   "
                      f"max {p['max_abs_delta_pts']:>5.2f}")

    elif cmd == "integrity":
        good, bad = clean_snapshots(yr)
        print(f"{len(good)} clean snapshot(s), {len(bad)} rejected")
        for snap in bad:
            rep = snapshot_integrity(snap)
            print(f"  {rep['captured_at']}  corrupt: {', '.join(rep['corrupt_teams'])}")
            for t, rs in rep["reasons"].items():
                print(f"      {t}: {'; '.join(rs)}")
    else:
        print(__doc__)
